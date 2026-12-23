#!/usr/bin/python3 -IB
"""strih_recordings_guard (issue 1565): the reads and the one delete scripts/strih-recordings-keep.sh
cannot do safely in bash. Run by that script only.

  open-check DIR                          is any regular file directly in DIR open in ANY process?
  delete DIR NAME DEV:INO SIZE MTIME DEADLINE
                                          unlink DIR/NAME, only if it is exactly that file and unused, and
                                          only until DEADLINE (whole seconds of the boot clock)
  obs-state                               what the local OBS does: idle | recording | streaming | replay-buffer
  obs-record-dir DIR                      0 only when the running OBS records into exactly DIR
  vs-state                                what the vswitcher here does: idle | recording | off (it does not run)
  vs-record-dir DIR                       0 only when the running vswitcher records into exactly DIR
  import-check                            the OBS client can be imported here (nothing is connected)

Exit: 0 free / deleted / answered, 3 a file is open or the deadline has passed, 1 not proven (nothing
deleted), 2 usage.

HOW "NOBODY HAS IT OPEN" IS PROVEN. This runs as the recordings' owner, not as root, so it cannot read
another user's /proc/<pid>/fd, and "nothing seen there" would prove nothing. It asks the kernel: a WRITE
LEASE (fcntl F_SETLEASE, F_WRLCK) is granted on a file only when no other open of it exists, read or
write, descriptor or mapping, whatever user, container or kernel service made it. It needs no privilege
on a file we own. Only EAGAIN means "refused because it is in use"; every other error is "not proven".
Counting READERS is a kernel build option (CONFIG_IMA or CONFIG_FILE_LOCKING in Linux 6.8 and 6.17).
So every check first opens the file a second time itself: the lease must then be REFUSED. A kernel that
grants it counts nothing, and the run stops.

WHILE THE LEASE IS HELD nobody can open the file: an open waits until it is released. `delete` does the
whole proof TWICE, each time from scratch: self-test, lease, the identity of the leased file and of the
name, and F_GETLEASE (a waiting open shows there). The second one ends in the unlink, with its lease
held. Twice, because a writer that happens to be there only during the first self-test would cause the
refusal that the self-test takes as proof. unlink is one atomic call: a kill before it leaves the file
whole, a kill after it leaves it gone, and the kernel drops the lease.

A PAUSED OR SUSPENDED RUN (Ctrl-Z, SIGSTOP, a suspended box) must not delete on old answers. The script
gives each turn a deadline on CLOCK_BOOTTIME, which also runs while the box is suspended (/proc/uptime is
the same clock). It is checked first, and again after the last proof, right before the unlink. The
limit is below the kernel's lease-break time (45 s by default), after which an open that waits for our
lease gets the file. NOT covered: a pause between that last check and the unlink, two calls in a row. If
it lasts longer than the lease-break time, a process that opened the file meanwhile loses its name.
"""
import errno
import fcntl
import json
import os
import re
import signal
import stat
import sys
import time
import urllib.request

OBS_PORT = 4455           # the no-auth server setup-strih step 7 seeds, as every on-box tool dials it
VS_URL = "http://127.0.0.1:8780/api/v1/state"   # vswitcher, issue 1656
VS_RECORDER = "vswitcher-media"                # its part that writes the recordings
REQUEST_TIMEOUT_S = 5
MAX_TURN_S = 30           # = SRK_MAX_TURN_S of the script: no deadline may be further ahead than this


class Unproven(Exception):
    """A check could not prove its answer: stop, delete nothing."""


class InUse(Exception):
    """A process has a file open."""


class Late(Exception):
    """The turn took too long: its answers are old."""


def _boottime():
    return time.clock_gettime(time.CLOCK_BOOTTIME)


def _check_deadline(deadline):
    if not re.fullmatch("[0-9]{1,12}", deadline):
        raise Unproven("the deadline reads %r" % deadline)
    left = int(deadline) - _boottime()
    if left > MAX_TURN_S:
        raise Unproven("the deadline is %.1f s ahead, and at most %d s are allowed" % (left, MAX_TURN_S))
    if left < 0:
        raise Late("this run was paused or too slow: the deadline passed %.1f s ago" % -left)


def _open(dirfd, name):
    # O_NONBLOCK: never wait for another process's lease, or on a fifo that just took the name
    return os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=dirfd)


def _take_lease(fd):
    """True = this process holds the write lease on fd; False = another open of the file exists."""
    signal.signal(signal.SIGIO, signal.SIG_IGN)   # a waiting open signals the holder; the default kills
    try:
        fcntl.fcntl(fd, fcntl.F_SETLEASE, fcntl.F_WRLCK)
        return True
    except OSError as e:
        if e.errno == errno.EAGAIN:
            return False
        raise Unproven("no lease can be taken (%s)" % e) from e


def _drop_lease(fd):
    fcntl.fcntl(fd, fcntl.F_SETLEASE, fcntl.F_UNLCK)


def _lease_if_unused(dirfd, name):
    """-> an fd of the regular file NAME with the write lease HELD. InUse when anybody has it open."""
    fd = second = -1
    try:
        fd = _open(dirfd, name)
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise Unproven("%r is not a regular file any more" % name)
        second = _open(dirfd, name)
        st2 = os.fstat(second)
        if (st.st_dev, st.st_ino) != (st2.st_dev, st2.st_ino):
            raise Unproven("%r was replaced during the check" % name)
        if _take_lease(fd):
            raise Unproven("this kernel does not count the readers of a file, so no check can prove %r unused" % name)
        os.close(second)
        second = -1
        if not _take_lease(fd):
            raise InUse("%r is open in another process" % name)
        held, fd = fd, -1
        return held
    except BlockingIOError as e:
        raise InUse("%r is leased by another process" % name) from e
    except OSError as e:
        raise Unproven("cannot check %r: %s" % (name, e)) from e
    finally:
        for f in (second, fd):
            if f != -1:
                os.close(f)


def _open_dir(path):
    try:
        return os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    except OSError as e:
        raise Unproven("cannot open the directory %r: %s" % (path, e)) from e


def open_check(path):
    """Every regular file directly in PATH, hidden ones included, one at a time. InUse on the first open one."""
    dirfd = _open_dir(path)
    try:
        for name in sorted(os.listdir(dirfd)):
            if stat.S_ISREG(os.stat(name, dir_fd=dirfd, follow_symlinks=False).st_mode):
                fd = _lease_if_unused(dirfd, name)
                _drop_lease(fd)
                os.close(fd)
    except OSError as e:
        raise Unproven("the directory %r changed during the check: %s" % (path, e)) from e
    finally:
        os.close(dirfd)


def _identity(st):
    """The record format of the script's listing (find's %D:%i, %s, %T@)."""
    return ("%d:%d" % (st.st_dev, st.st_ino), "%d" % st.st_size, "%d.%09d0" % divmod(st.st_mtime_ns, 10 ** 9))


def _proven_lease(dirfd, name, want):
    """-> an fd with the write lease held on NAME, which is exactly the planned file and unused."""
    fd = _lease_if_unused(dirfd, name)
    try:
        leased = _identity(os.fstat(fd))
        if leased != want:
            raise Unproven("the leased %r changed since the plan (planned %s, now %s)" % (name, want, leased))
        st = os.stat(name, dir_fd=dirfd, follow_symlinks=False)
        if not stat.S_ISREG(st.st_mode) or _identity(st) != want:
            raise Unproven("the name %r changed since the plan (planned %s, now %s)" % (name, want, _identity(st)))
        if fcntl.fcntl(fd, fcntl.F_GETLEASE) != fcntl.F_WRLCK:
            raise InUse("%r is being opened by another process" % name)
        held, fd = fd, -1
        return held
    finally:
        if fd != -1:
            os.close(fd)


def delete(path, name, ident, size, mtime, deadline):
    """Unlink PATH/NAME while its lease is held, only if it is still the planned file and in time."""
    _check_deadline(deadline)
    if not name or name in (".", "..") or "/" in name:
        raise Unproven("%r is not a name in the directory" % name)
    want = (ident, size, mtime)
    dirfd = _open_dir(path)
    try:
        os.close(_proven_lease(dirfd, name, want))   # the first proof; closing drops its lease
        fd = _proven_lease(dirfd, name, want)        # the second one, from scratch
        try:
            _check_deadline(deadline)                # nothing may come between this and the unlink
            os.unlink(name, dir_fd=dirfd)
        finally:
            os.close(fd)
    except OSError as e:
        raise Unproven("%r could not be deleted: %s" % (name, e)) from e
    finally:
        os.close(dirfd)


def _flag(data, key, default=None, who="OBS"):
    v = data.get(key, default) if isinstance(data, dict) else None
    if not isinstance(v, bool):
        raise Unproven("%s answered %s=%r, not true or false" % (who, key, v))
    return v


def _client():
    """The house obs-websocket client, installed next to this file."""
    here = os.path.dirname(os.path.abspath(__file__))
    if here not in sys.path:
        sys.path.append(here)   # -I drops the script's own directory; last, so it shadows nothing
    try:
        import obs_phase2
    except (Exception, SystemExit) as e:   # obs_phase2 exits when websocket-client is missing
        raise Unproven("the OBS client cannot be imported: %s" % e) from e
    return obs_phase2


def _ask_obs(port, *requests):
    """-> the answers of the local OBS to these read requests, in order."""
    client = _client()
    try:
        ws = client._conn("127.0.0.1", port=port)
        try:
            return [client._rpc(ws, r, timeout_s=REQUEST_TIMEOUT_S) for r in requests]
        finally:
            ws.close()
    except (Exception, SystemExit) as e:
        raise Unproven("the OBS websocket on port %d cannot be read: %s" % (port, e)) from e


def obs_state(port=OBS_PORT):
    """idle | recording | streaming | replay-buffer. Anything but three clear answers is Unproven.

    The replay buffer is read from the output list: GetReplayBufferStatus fails the same way for "not set
    up" and for a real error, while the list names every output that exists, with its state."""
    rec, stream, listed = _ask_obs(port, "GetRecordStatus", "GetStreamStatus", "GetOutputList")
    if _flag(rec, "outputActive") or _flag(rec, "outputPaused", False):
        return "recording"
    if _flag(stream, "outputActive") or _flag(stream, "outputReconnecting", False):
        return "streaming"
    outputs = listed.get("outputs") if isinstance(listed, dict) else None
    if not isinstance(outputs, list):
        raise Unproven("OBS answered no output list")
    replay = False
    for o in outputs:
        active = _flag(o, "outputActive")
        if not isinstance(o.get("outputKind"), str):
            raise Unproven("OBS listed an output without a kind")
        replay = replay or (active and o["outputKind"] == "replay_buffer")
    return "replay-buffer" if replay else "idle"


def obs_record_dir(want, port=OBS_PORT):
    """Unproven unless the running OBS records into exactly WANT (a trailing / doesn't matter)."""
    (answer,) = _ask_obs(port, "GetRecordDirectory")
    live = answer.get("recordDirectory") if isinstance(answer, dict) else None
    if not isinstance(live, str) or not want or live.rstrip("/") != want:
        raise Unproven("the running OBS records into %r, the profile says %r" % (live, want))


def _vs_recorders(proc="/proc"):
    """-> the command line of every running recorder of vswitcher, of any user."""
    found = []
    for pid in os.listdir(proc):
        if not pid.isdigit():
            continue
        try:
            with open(os.path.join(proc, pid, "comm"), "rb") as f:
                if f.read().strip() != VS_RECORDER.encode():
                    continue
            with open(os.path.join(proc, pid, "cmdline"), "rb") as f:
                found.append(os.fsdecode(f.read()).split("\0")[:-1])
        except (FileNotFoundError, ProcessLookupError):
            continue                             # it ended meanwhile
        except OSError as e:
            raise Unproven("process %s cannot be read: %s" % (pid, e)) from e
    return found


def vs_state(url=VS_URL, proc="/proc"):
    """idle | recording | off. "off" is said only when no recorder of vswitcher runs."""
    n = len(_vs_recorders(proc))
    if n == 0:
        return "off"
    if n > 1:
        raise Unproven("%d recorders of vswitcher run, and only one can answer" % n)
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(url, timeout=REQUEST_TIMEOUT_S) as r:
            state = json.load(r)
    except (OSError, ValueError) as e:
        raise Unproven("vswitcher cannot be read at %s: %s" % (url, e)) from e
    cameras = state.get("cameraRecordings") if isinstance(state, dict) else None
    if not isinstance(cameras, dict):
        raise Unproven("vswitcher answered no list of the cameras that are recorded")
    active = [_flag(r, "active", who="vswitcher") for r in (state.get("recording"), *cameras.values())]
    return "recording" if any(active) else "idle"


def vs_record_dir(want, proc="/proc"):
    """Unproven unless the one recorder of vswitcher was started with the folder WANT, its last argument."""
    dirs = [c[-1] if len(c) > 1 else "" for c in _vs_recorders(proc)]
    if len(dirs) != 1 or not want or dirs[0].rstrip("/") != want:
        raise Unproven("the running vswitcher records into %r, the profile says %r" % (dirs, want))


def main(argv):
    try:
        if len(argv) == 2 and argv[0] == "open-check":
            open_check(argv[1])
            print("free")
        elif len(argv) == 7 and argv[0] == "delete":
            delete(*argv[1:])
        elif argv == ["obs-state"]:
            print(obs_state())
        elif len(argv) == 2 and argv[0] == "obs-record-dir":
            obs_record_dir(argv[1])
            print("same")
        elif argv == ["vs-state"]:
            print(vs_state())
        elif len(argv) == 2 and argv[0] == "vs-record-dir":
            vs_record_dir(argv[1])
            print("same")
        elif argv == ["import-check"]:
            _client()
            print("ok")
        else:
            print(__doc__, file=sys.stderr)
            return 2
    except InUse as e:
        print("IN USE: %s" % e, file=sys.stderr)
        return 3
    except Late as e:
        print("TOO LATE: %s" % e, file=sys.stderr)
        return 3
    except Unproven as e:
        print("NOT PROVEN: %s" % e, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
