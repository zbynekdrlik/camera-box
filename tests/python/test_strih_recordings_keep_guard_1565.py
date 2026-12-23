"""issue 1565 part 2: scripts/strih_recordings_guard.py, the kernel half of the keep-last-two rule.

  * `open-check` / `delete` prove "no process has it open" with a write lease (fcntl F_SETLEASE): the
    kernel grants it only when nobody else has the file open, whatever user, so nothing depends on
    reading another user's /proc. The "other user" here is a process made non-dumpable: its
    /proc/<pid>/fd is as unreadable to us as another user's (asserted, or the test proves nothing).
  * `obs-state` reads the OBS websocket with the house client (obs_phase2). The server here is a real
    obs-websocket 5 handshake on a local ephemeral port, never a real OBS.
"""
import errno
import fcntl
import functools
import importlib.util
import json
import os
import pathlib
import shutil
import subprocess
import sys
import threading
import time

import pytest

REPO = pathlib.Path(__file__).resolve().parents[2]
GUARD = REPO / "scripts" / "strih_recordings_guard.py"
NAME = "2026-11-01 09-58-00.mkv"
GIB = 1 << 30


@functools.lru_cache(maxsize=1)   # one module, so one Unproven class
def _module():
    spec = importlib.util.spec_from_file_location("strih_recordings_guard_1565", GUARD)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def run(*args):
    return subprocess.run(["/usr/bin/python3", "-I", "-B", str(GUARD), *[str(a) for a in args]],
                          capture_output=True, text=True, timeout=60)


def make(d, name=NAME, size=GIB):
    p = d / name
    with open(p, "wb") as f:
        f.truncate(size)
    return p


def ident(p):
    st = os.lstat(p)
    return ["%d:%d" % (st.st_dev, st.st_ino), st.st_size, "%d.%09d0" % divmod(st.st_mtime_ns, 10 ** 9)]


def soon(seconds=30):
    """A deadline like the script's: a whole second of the clock that also runs while the box is suspended.
    Never below 0: the guard reads a negative deadline as malformed (rc 1, see the odd deadlines), and a
    machine booted less than |seconds| ago (a CI runner) would give one for a deadline long passed."""
    return str(max(0, int(time.clock_gettime(time.CLOCK_BOOTTIME)) + seconds))


def delete(p, i=None, deadline=None):
    return run("delete", p.parent, p.name, *(i or ident(p)), deadline or soon())


HOLDER = r'''
import ctypes, mmap, os, sys
how, path = sys.argv[1:]
fd = os.open(path, os.O_WRONLY if how == "write" else os.O_RDONLY)
if how == "mmap":
    keep = mmap.mmap(fd, 4096, prot=mmap.PROT_READ)
    os.close(fd)
assert ctypes.CDLL(None).prctl(4, 0, 0, 0, 0) == 0   # PR_SET_DUMPABLE 0
print("ready", flush=True)
sys.stdin.read()
'''


class Holder:
    """A process that has PATH open and whose /proc/<pid>/fd this user cannot read."""

    def __init__(self, how, path):
        self.p = subprocess.Popen([sys.executable, "-c", HOLDER, how, str(path)],
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)

    def __enter__(self):
        assert self.p.stdout.readline() == "ready\n"
        with pytest.raises(PermissionError):
            os.listdir("/proc/%d/fd" % self.p.pid)
        return self

    def __exit__(self, *_):
        self.p.communicate("")


# --- open-check ------------------------------------------------------------------------------------------

def test_a_directory_nobody_uses_is_free(tmp_path):
    make(tmp_path)
    make(tmp_path, "small file.mkv", 10)
    (tmp_path / "-rf").write_text("x")
    (tmp_path / "a\nb").write_text("x")
    (tmp_path / ".hidden").write_text("")
    (tmp_path / "sub").mkdir()
    os.symlink("/dev/null", tmp_path / "link")
    os.mkfifo(tmp_path / "fifo")   # must not be opened: that would hang
    r = run("open-check", tmp_path)
    assert (r.returncode, r.stdout) == (0, "free\n"), r.stderr


@pytest.mark.parametrize("how", ["read", "write", "mmap"])
@pytest.mark.parametrize("name", [NAME, "E2E small.mkv", ".hidden", "a\nb"])
def test_any_open_file_is_found_without_reading_the_other_process(tmp_path, how, name):
    make(tmp_path, "other.mkv", 10)
    p = make(tmp_path, name, 8192)
    with Holder(how, p):
        r = run("open-check", tmp_path)
        assert r.returncode == 3, (r.stdout, r.stderr)
        assert "open" in r.stderr and repr(name) in r.stderr
    assert run("open-check", tmp_path).returncode == 0


def test_a_file_that_cannot_be_checked_stops_the_run(tmp_path):
    p = make(tmp_path, "theirs.mkv", 10)
    p.chmod(0)
    r = run("open-check", tmp_path)
    assert r.returncode == 1 and "theirs.mkv" in r.stderr, (r.returncode, r.stderr)


def test_a_missing_or_symlinked_directory_stops_the_run(tmp_path):
    d = tmp_path / "real"
    d.mkdir()
    os.symlink(d, tmp_path / "link")
    for bad in (tmp_path / "none", tmp_path / "link"):
        assert run("open-check", bad).returncode == 1


def test_a_kernel_that_does_not_count_readers_proves_nothing(tmp_path, monkeypatch):
    # the lease is granted although we hold a second descriptor ourselves: a "free" would mean nothing
    guard = _module()
    make(tmp_path)
    monkeypatch.setattr(guard.fcntl, "fcntl", lambda *a: 0)
    with pytest.raises(guard.Unproven, match="does not count"):
        guard.open_check(str(tmp_path))


def test_a_filesystem_without_leases_proves_nothing(tmp_path, monkeypatch):
    guard = _module()
    make(tmp_path)

    def no_leases(*_a):
        raise OSError(errno.EINVAL, "Invalid argument")
    monkeypatch.setattr(guard.fcntl, "fcntl", no_leases)
    with pytest.raises(guard.Unproven, match="lease"):
        guard.open_check(str(tmp_path))


class FakeLease:
    """fcntl replaced: each F_SETLEASE/F_WRLCK takes the next answer ("grant" or an errno, the last one
    repeats); everything else succeeds, and F_GETLEASE reads a held write lease."""

    def __init__(self, *answers):
        self.answers, self.asked = list(answers), 0

    def __call__(self, fd, cmd, arg=0):
        if cmd == fcntl.F_GETLEASE:
            return fcntl.F_WRLCK
        if cmd == fcntl.F_SETLEASE and arg == fcntl.F_WRLCK:
            self.asked += 1
            a = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
            if a != "grant":
                raise OSError(a, os.strerror(a))
        return 0


OTHER_ERRNOS = [errno.EACCES, errno.EPERM, errno.EINVAL, errno.ENOMEM, errno.ENOTTY, errno.EBUSY, errno.EINTR]


@pytest.mark.parametrize("code", OTHER_ERRNOS)
@pytest.mark.parametrize("before", [[], [errno.EAGAIN]])
def test_only_eagain_ever_means_in_use_and_nothing_else_means_free(tmp_path, monkeypatch, code, before):
    """As the answer of the self-test, and as the answer of the real question after a good self-test."""
    guard = _module()
    p = make(tmp_path)
    for call in (lambda: guard.open_check(str(tmp_path)),
                 lambda: guard.delete(str(tmp_path), NAME, *[str(x) for x in ident(p)], soon())):
        monkeypatch.setattr(guard.fcntl, "fcntl", FakeLease(*before, code))
        with pytest.raises(guard.Unproven, match="lease"):
            call()
        assert p.exists()


def test_eagain_is_never_read_as_free(tmp_path, monkeypatch):
    guard = _module()
    p = make(tmp_path)
    for call in (lambda: guard.open_check(str(tmp_path)),
                 lambda: guard.delete(str(tmp_path), NAME, *[str(x) for x in ident(p)], soon())):
        fake = FakeLease(errno.EAGAIN)
        monkeypatch.setattr(guard.fcntl, "fcntl", fake)
        with pytest.raises(guard.InUse):
            call()
        assert fake.asked == 2 and p.exists()     # the self-test, then the real question


def test_a_brief_writer_cannot_fake_the_self_test_before_a_delete(tmp_path, monkeypatch):
    """A kernel that counts no readers, and a writer that is there only during the first self-test."""
    guard = _module()
    p = make(tmp_path)
    fake = FakeLease(errno.EAGAIN, "grant")
    monkeypatch.setattr(guard.fcntl, "fcntl", fake)
    with pytest.raises(guard.Unproven, match="does not count"):
        guard.delete(str(tmp_path), NAME, *[str(x) for x in ident(p)], soon())
    assert p.exists() and fake.asked == 3         # self-test, lease, and the repeated self-test


def test_a_delete_proves_everything_twice(tmp_path, monkeypatch):
    guard = _module()
    p = make(tmp_path)
    fake = FakeLease(errno.EAGAIN, "grant", errno.EAGAIN, "grant")
    monkeypatch.setattr(guard.fcntl, "fcntl", fake)
    guard.delete(str(tmp_path), NAME, *[str(x) for x in ident(p)], soon())
    assert fake.asked == 4 and not p.exists()


# --- delete ----------------------------------------------------------------------------------------------

@pytest.mark.parametrize("name", [NAME, "-rf", "*", "a b", "a\nb"])
def test_the_unchanged_unused_file_and_only_it_is_deleted(tmp_path, name):
    p = make(tmp_path, name)
    other = make(tmp_path, "2026-11-02 09-58-00.mkv")
    r = delete(p)
    assert r.returncode == 0, r.stderr
    assert not p.exists() and other.exists()


@pytest.mark.parametrize("how", ["read", "write", "mmap"])
def test_an_open_file_is_never_deleted(tmp_path, how):
    p = make(tmp_path)
    with Holder(how, p):
        r = delete(p)
        assert r.returncode == 3, (r.stdout, r.stderr)
    assert p.exists()


def test_a_replaced_grown_or_touched_file_is_never_deleted(tmp_path):
    p = make(tmp_path)
    planned = ident(p)

    p.rename(tmp_path / "moved")
    make(tmp_path)
    os.utime(p, ns=(os.lstat(tmp_path / "moved").st_mtime_ns,) * 2)
    assert ident(p)[1:] == planned[1:]          # only the inode differs
    assert delete(p, planned).returncode == 1 and p.exists()

    planned = ident(p)
    mtime = os.lstat(p).st_mtime_ns
    with open(p, "r+b") as f:
        f.truncate(GIB + 1)
    os.utime(p, ns=(mtime, mtime))              # only the size differs
    r = delete(p, planned)
    assert r.returncode == 1 and "changed" in r.stderr and p.exists()

    planned = ident(p)
    os.utime(p, ns=(mtime, mtime + 1000))       # only the mtime differs, by a microsecond
    assert delete(p, planned).returncode == 1 and p.exists()


def test_a_symlink_is_never_followed_or_deleted(tmp_path):
    target = make(tmp_path, "target")
    planned = ident(target)
    link = tmp_path / NAME
    os.symlink(target, link)
    r = run("delete", tmp_path, NAME, *planned, soon())
    assert r.returncode == 1, r.stderr
    assert link.is_symlink() and target.exists()


def test_anything_but_a_regular_file_is_never_deleted(tmp_path):
    d = tmp_path / NAME
    d.mkdir()
    assert delete(d).returncode == 1 and d.is_dir()
    f = tmp_path / "fifo"
    os.mkfifo(f)
    assert delete(f).returncode == 1 and f.exists()


@pytest.mark.parametrize("name", ["", ".", "..", "../x", "sub/x", "/etc/passwd"])
def test_a_name_that_leaves_the_directory_is_refused(tmp_path, name):
    d = tmp_path / "rec"
    (d / "sub").mkdir(parents=True)
    for p in (tmp_path / "x", d / "sub" / "x"):
        make(p.parent, "x", 10)
    r = run("delete", d, name, *ident(tmp_path / "x"), soon())
    assert r.returncode == 1
    assert (tmp_path / "x").exists() and (d / "sub" / "x").exists()


@pytest.mark.parametrize("bad", [["", "1", "1.0000000000"], ["1:1", "x", "1.0000000000"], ["1:1", "1", "now"]])
def test_an_unreadable_identity_is_refused(tmp_path, bad):
    p = make(tmp_path)
    assert run("delete", tmp_path, NAME, *bad, soon()).returncode == 1 and p.exists()


def test_the_file_is_still_leased_when_it_is_unlinked(tmp_path, monkeypatch):
    """Nothing can open the file between the check and the delete: a writer that tries blocks."""
    guard = _module()
    p = make(tmp_path)
    seen = []
    real = os.unlink

    def unlink(name, *, dir_fd=None):
        with pytest.raises(BlockingIOError):
            os.open(name, os.O_WRONLY | os.O_NONBLOCK, dir_fd=dir_fd)
        seen.append(name)
        real(name, dir_fd=dir_fd)
    monkeypatch.setattr(guard.os, "unlink", unlink)
    guard.delete(str(tmp_path), NAME, *[str(x) for x in ident(p)], soon())
    assert seen == [NAME] and not p.exists()


# --- the turn's time limit: a run that was paused or suspended deletes nothing ------------------------------

@pytest.mark.parametrize("deadline,rc", [(-1, 3), (-100000, 3), (33, 1), (100000, 1)])
def test_a_deadline_that_has_passed_or_is_too_far_ahead_deletes_nothing(tmp_path, deadline, rc):
    p = make(tmp_path)
    r = delete(p, deadline=soon(deadline))
    assert r.returncode == rc and p.exists(), r.stderr
    assert ("paused or too slow" if rc == 3 else "deadline") in r.stderr
    assert delete(p).returncode == 0 and not p.exists()


@pytest.mark.parametrize("bad", ["", "x", "-5", "1e9", "1.5", "+30", " 30", "nan", "٣", "9" * 13])
def test_an_odd_deadline_deletes_nothing(tmp_path, bad):
    p = make(tmp_path)
    r = run("delete", tmp_path, NAME, *ident(p), bad)
    assert r.returncode == 1 and "deadline" in r.stderr and p.exists(), r.stderr


@pytest.mark.parametrize("now,ok", [(969.999, False), (970.0, True), (1000.0, True), (1000.001, False)])
def test_the_limits_of_the_deadline_to_the_fraction(tmp_path, monkeypatch, now, ok):
    guard = _module()
    p = make(tmp_path)
    monkeypatch.setattr(guard, "_boottime", lambda: now)
    if ok:
        guard.delete(str(tmp_path), NAME, *[str(x) for x in ident(p)], "1000")
    else:
        with pytest.raises((guard.Late, guard.Unproven)):
            guard.delete(str(tmp_path), NAME, *[str(x) for x in ident(p)], "1000")
    assert p.exists() != ok


def test_a_pause_after_the_last_proof_is_noticed_right_before_the_unlink(tmp_path, monkeypatch):
    """Every proof has passed, then the time jumps: only the check next to the unlink can see it."""
    guard = _module()
    p = make(tmp_path)
    clock = [980.0]
    monkeypatch.setattr(guard, "_boottime", lambda: clock[0])
    proven, real = [], guard._proven_lease

    def proof(dirfd, name, want):
        fd = real(dirfd, name, want)
        proven.append(name)
        if len(proven) == 2:
            clock[0] = 1000.5
        return fd
    monkeypatch.setattr(guard, "_proven_lease", proof)
    with pytest.raises(guard.Late):
        guard.delete(str(tmp_path), NAME, *[str(x) for x in ident(p)], "1000")
    assert proven == [NAME, NAME] and p.exists()
    with open(p, "r+b"):        # its lease is gone
        pass


def test_a_passed_deadline_is_noticed_before_any_lease_is_taken(tmp_path, monkeypatch):
    guard = _module()
    p = make(tmp_path)
    monkeypatch.setattr(guard, "_lease_if_unused", lambda *a: pytest.fail("took a lease"))
    with pytest.raises(guard.Late):
        guard.delete(str(tmp_path), NAME, *[str(x) for x in ident(p)], soon(-1))


def test_the_clock_runs_while_the_box_is_suspended_and_is_the_scripts_own():
    """/proc/uptime (what the script reads) is CLOCK_BOOTTIME, never CLOCK_MONOTONIC."""
    guard = _module()
    low = time.clock_gettime(time.CLOCK_BOOTTIME)
    got = guard._boottime()
    up = float(pathlib.Path("/proc/uptime").read_text().split()[0])
    assert low <= got <= time.clock_gettime(time.CLOCK_BOOTTIME)
    assert abs(up - got) < 5
    assert "time.clock_gettime(time.CLOCK_BOOTTIME)" in GUARD.read_text()
    limit = "MAX_TURN_S = 30 "
    assert limit in GUARD.read_text() and "\nSRK_MAX_TURN_S=30 " in (REPO / "scripts" / "strih-recordings-keep.sh").read_text()


def _around_lease(monkeypatch, guard, turn, before=lambda: None, after=lambda fd: None):
    """Run BEFORE / AFTER around the real lease call number TURN (1 = the first proof, 2 = the last)."""
    real, calls = guard._lease_if_unused, []

    def wrapped(dirfd, name):
        calls.append(name)
        if len(calls) == turn:
            before()
        fd = real(dirfd, name)
        if len(calls) == turn:
            after(fd)
        return fd
    monkeypatch.setattr(guard, "_lease_if_unused", wrapped)
    return calls


def _twin(d, name, like):
    """Another file with the same size and mtime: only its inode differs."""
    q = make(d, name, like.stat().st_size)
    st = like.stat()
    os.utime(q, ns=(st.st_mtime_ns, st.st_mtime_ns))
    return q


@pytest.mark.parametrize("turn", [1, 2])
def test_the_name_is_checked_after_the_lease(tmp_path, monkeypatch, turn):
    """The leased file IS the planned one; only the name was given to another file after the lease."""
    guard = _module()
    p = make(tmp_path)
    want = [str(x) for x in ident(p)]
    twin = _twin(tmp_path, "twin", p)

    def swap(_fd):
        p.rename(tmp_path / "planned")
        twin.rename(p)
    calls = _around_lease(monkeypatch, guard, turn, after=swap)
    with pytest.raises(guard.Unproven, match="changed since the plan"):
        guard.delete(str(tmp_path), NAME, *want, soon())
    assert len(calls) == turn
    assert p.exists() and (tmp_path / "planned").exists()


@pytest.mark.parametrize("turn", [1, 2])
def test_the_leased_file_itself_is_checked(tmp_path, monkeypatch, turn):
    """The name IS the planned file again when it is checked; only the lease is on another file, so
    nothing proves the planned one unused."""
    guard = _module()
    p = make(tmp_path)
    want = [str(x) for x in ident(p)]
    twin = _twin(tmp_path, "twin", p)

    def swap():
        p.rename(tmp_path / "planned")
        twin.rename(p)

    def back(_fd):
        p.rename(twin)
        (tmp_path / "planned").rename(p)
    calls = _around_lease(monkeypatch, guard, turn, before=swap, after=back)
    with pytest.raises(guard.Unproven, match="changed since the plan"):
        guard.delete(str(tmp_path), NAME, *want, soon())
    assert len(calls) == turn
    assert [str(x) for x in ident(p)] == want and twin.exists()


OPENER = r'''
import os, sys
fd = os.open(sys.argv[2], os.O_WRONLY if sys.argv[1] == "write" else os.O_RDONLY)
print("opened", flush=True)
sys.stdin.read()
'''


@pytest.mark.parametrize("how", ["read", "write"])
@pytest.mark.parametrize("turn", [1, 2])
def test_an_open_that_waits_for_the_lease_is_noticed(tmp_path, monkeypatch, how, turn):
    """Another process starts to open the file after the lease and before F_GETLEASE. Its open waits, so
    the file's identity is untouched: only F_GETLEASE shows it."""
    guard = _module()
    p = make(tmp_path)
    want = [str(x) for x in ident(p)]
    child = []

    def start(fd):
        child.append(subprocess.Popen([sys.executable, "-c", OPENER, how, str(p)],
                                      stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True))
        deadline = time.time() + 20
        while fcntl.fcntl(fd, fcntl.F_GETLEASE) == fcntl.F_WRLCK and time.time() < deadline:
            time.sleep(0.01)
        assert fcntl.fcntl(fd, fcntl.F_GETLEASE) != fcntl.F_WRLCK
    _around_lease(monkeypatch, guard, turn, after=start)
    try:
        with pytest.raises(guard.InUse, match="being opened"):
            guard.delete(str(tmp_path), NAME, *want, soon())
        assert p.exists()
        assert child[0].stdout.readline() == "opened\n"     # the lease is gone, its open went through
    finally:
        child[0].communicate("")


def test_bad_usage_is_rc_2_and_touches_nothing(tmp_path):
    p = make(tmp_path)
    for args in ([], ["delete"], ["delete", tmp_path, NAME], ["delete", tmp_path, NAME, *ident(p)], ["open-check"], ["wipe", tmp_path], ["obs-state", "x"],
                 ["obs-record-dir"], ["import-check", "x"]):
        assert run(*args).returncode == 2, args
    assert p.exists()


# --- obs-state -------------------------------------------------------------------------------------------

class FakeObs:
    """One obs-websocket 5 session on an ephemeral local port. ANSWERS: request -> responseData, or None
    for a failed request; a request not listed closes the connection."""

    def __init__(self, answers, auth=False):
        import base64
        import hashlib
        import socket
        self.answers, self.auth, self.asked = answers, auth, []
        self.sock = socket.create_server(("127.0.0.1", 0))
        self.port = self.sock.getsockname()[1]
        self._accept = lambda key: base64.b64encode(hashlib.sha1(
            (key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest()).decode()
        self.t = threading.Thread(target=self._serve, daemon=True)
        self.t.start()

    def _send(self, c, obj):
        b = json.dumps(obj).encode()
        assert len(b) < 65536
        c.sendall(b"\x81" + (bytes([len(b)]) if len(b) < 126 else b"\x7e" + len(b).to_bytes(2, "big")) + b)

    def _recv(self, f):
        head = f.read(2)
        if len(head) < 2 or head[0] & 15 != 1:
            return None
        n = head[1] & 127
        if n == 126:
            n = int.from_bytes(f.read(2), "big")
        mask = f.read(4)
        return json.loads(bytes(x ^ mask[i % 4] for i, x in enumerate(f.read(n))))

    def _serve(self):
        c, _ = self.sock.accept()
        with c, c.makefile("rb") as f:
            key = ""
            while True:
                line = f.readline().decode().strip()
                if not line:
                    break
                if line.lower().startswith("sec-websocket-key:"):
                    key = line.split(":", 1)[1].strip()
            c.sendall(("HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                       "Sec-WebSocket-Accept: %s\r\n\r\n" % self._accept(key)).encode())
            hello = {"rpcVersion": 1}
            if self.auth:
                hello["authentication"] = {"challenge": "c", "salt": "s"}
            self._send(c, {"op": 0, "d": hello})
            if self._recv(f) is None or self.auth:
                return   # a wrong password: obs-websocket closes the connection
            self._send(c, {"op": 2, "d": {"negotiatedRpcVersion": 1}})
            while True:
                m = self._recv(f)
                if m is None:
                    return
                kind = m["d"]["requestType"]
                self.asked.append(kind)
                if kind not in self.answers:
                    return
                data = self.answers[kind]
                self._send(c, {"op": 7, "d": {
                    "requestType": kind, "requestId": m["d"]["requestId"], "responseData": data,
                    "requestStatus": {"result": data is not None, "code": 100 if data is not None else 207}}})


IDLE = {"outputActive": False, "outputPaused": False}
OFF = {"outputActive": False}


def _outputs(*pairs):
    return {"outputs": [{"outputName": "x", "outputKind": k, "outputActive": a} for k, a in pairs]}


# what a strih box lists: the NDI output is always active and is no recording
USUAL = _outputs(("ndi_output", True), ("ffmpeg_muxer", False), ("replay_buffer", False))


def _state(answers, auth=False):
    answers = dict({"GetOutputList": USUAL}, **answers)
    obs = FakeObs(answers, auth)
    guard = _module()
    try:
        return guard.obs_state(obs.port), obs
    finally:
        obs.sock.close()


@pytest.mark.parametrize("rec,stream,want", [
    (IDLE, {"outputActive": False}, "idle"),
    ({"outputActive": True}, {"outputActive": False}, "recording"),
    (IDLE, {"outputActive": True}, "streaming"),
    ({"outputActive": False, "outputPaused": True}, {"outputActive": False}, "recording"),
    (IDLE, {"outputActive": False, "outputReconnecting": True}, "streaming"),
])
def test_the_obs_state_is_read_from_both_outputs(rec, stream, want):
    got, obs = _state({"GetRecordStatus": rec, "GetStreamStatus": stream})
    assert got == want
    assert set(obs.asked) <= {"GetRecordStatus", "GetStreamStatus", "GetOutputList"}   # read-only


def test_an_active_replay_buffer_is_not_idle_and_one_that_is_not_set_up_is():
    both = {"GetRecordStatus": IDLE, "GetStreamStatus": OFF}
    assert _state(dict(both, GetOutputList=_outputs(("ndi_output", True), ("replay_buffer", True))))[0] == "replay-buffer"
    # first, in the middle, and one of two: never only the last output decides
    for outputs in ((("replay_buffer", True), ("ndi_output", True)), (("replay_buffer", True), ("replay_buffer", False)),
                    (("x", False), ("replay_buffer", True), ("ffmpeg_muxer", False))):
        assert _state(dict(both, GetOutputList=_outputs(*outputs)))[0] == "replay-buffer", outputs
    assert _state(dict(both, GetOutputList=_outputs(("ndi_output", True))))[0] == "idle"
    assert _state(dict(both, GetOutputList=_outputs()))[0] == "idle"


@pytest.mark.parametrize("answer", [
    None, {}, [], {"outputs": None}, {"outputs": {}}, {"outputs": ["replay_buffer"]},
    {"outputs": [{"outputKind": "replay_buffer"}]},
    {"outputs": [{"outputKind": "replay_buffer", "outputActive": 0}]},
    {"outputs": [{"outputActive": False}]},
    {"outputs": [{"outputKind": None, "outputActive": False}]},
])
def test_an_unreadable_output_list_is_never_idle(answer):
    guard = _module()
    with pytest.raises(guard.Unproven):
        _state({"GetRecordStatus": IDLE, "GetStreamStatus": OFF, "GetOutputList": answer})


def _record_dir(answer, want):
    obs = FakeObs({"GetRecordDirectory": answer})
    try:
        return _module().obs_record_dir(want, obs.port)
    finally:
        obs.sock.close()


def test_the_live_record_directory_must_be_the_resolved_one():
    for live in ("/srv/_REC", "/srv/_REC/", "/srv/_REC//"):
        _record_dir({"recordDirectory": live}, "/srv/_REC")
    guard = _module()
    for live in ("/srv/_REC2", "/srv", "/home/newlevel", "/srv/_rec", "/srv/./_REC", "", "/", None, 5):
        with pytest.raises(guard.Unproven, match="record"):
            _record_dir({"recordDirectory": live}, "/srv/_REC")
    for answer in (None, {}, []):
        with pytest.raises(guard.Unproven):
            _record_dir(answer, "/srv/_REC")


def test_import_check_imports_the_client_next_to_it_without_connecting(tmp_path):
    """Exactly what setup and verify run: the installed guard, python3 -I, no connection."""
    shutil.copy(GUARD, tmp_path / "strih_recordings_guard.py")

    def check(client):
        (tmp_path / "obs_phase2.py").write_text(client)
        return subprocess.run([sys.executable, "-I", "-B", str(tmp_path / "strih_recordings_guard.py"), "import-check"],
                              capture_output=True, text=True, timeout=60)
    used = "def _conn(*a, **k):\n    raise SystemExit('connected')\n"
    r = check(used)
    assert (r.returncode, r.stdout) == (0, "ok\n"), r.stderr
    for broken in ("import sys\nsys.exit('missing dep: pip install websocket-client')\n", "import no_such_module_1565\n", "1/0\n"):
        r = check(broken)
        assert r.returncode == 1 and "NOT PROVEN" in r.stderr and r.stdout == "", r
    assert not (tmp_path / "__pycache__").exists()


def test_import_check_with_the_real_client_agrees_with_this_python():
    has = subprocess.run([sys.executable, "-I", "-c", "import websocket"], capture_output=True).returncode == 0
    r = subprocess.run([sys.executable, "-I", "-B", str(GUARD), "import-check"], capture_output=True, text=True, timeout=60)
    assert r.returncode == (0 if has else 1), r.stderr


@pytest.mark.parametrize("rec,stream", [
    (None, {"outputActive": False}),
    (IDLE, None),
    ({}, {"outputActive": False}),
    (IDLE, {}),
    ({"outputActive": 0}, {"outputActive": False}),
    ({"outputActive": "false"}, {"outputActive": False}),
    (IDLE, {"outputActive": None}),
    ([], {"outputActive": False}),
])
def test_an_unreadable_status_is_never_idle(rec, stream):
    guard = _module()
    with pytest.raises(guard.Unproven):
        _state({"GetRecordStatus": rec, "GetStreamStatus": stream})


def test_a_closed_connection_a_password_or_no_server_is_never_idle():
    for answers, auth in (({}, False), ({"GetRecordStatus": IDLE}, False), ({}, True)):
        with pytest.raises(Exception) as e:
            _state(answers, auth)
        assert type(e.value).__name__ == "Unproven", e.value
    import socket
    s = socket.create_server(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    guard = _module()
    with pytest.raises(guard.Unproven):
        guard.obs_state(port)


def test_a_missing_house_client_is_never_idle(monkeypatch):
    guard = _module()
    monkeypatch.setitem(sys.modules, "obs_phase2", None)
    with pytest.raises(guard.Unproven):
        guard.obs_state(1)


def test_the_command_line_dials_only_the_local_box_without_a_password():
    text = GUARD.read_text()
    assert "environ" not in text and "getenv" not in text
    assert '"127.0.0.1"' in text and "OBS_PORT = 4455" in text
    assert text.count("_conn(") == 1 and "password" not in text.split("_conn(")[1].splitlines()[0]


# --- vswitcher (issue 1656) --------------------------------------------------------------------------------

REC_OFF = {"active": False}


def _proc(root, *cmds):
    """A /proc with one shell and these recorders of vswitcher."""
    for pid, (comm, argv) in enumerate([("bash", ["bash"]), *(("vswitcher-media", c) for c in cmds)], 100):
        d = root / "proc" / str(pid)
        d.mkdir(parents=True)
        (d / "comm").write_text(comm + "\n")
        (d / "cmdline").write_text("".join(a + "\0" for a in argv))
    (root / "proc" / "uptime").write_text("1 1")
    return str(root / "proc")


def _vs(root, body, status=200, recorders=(["vswitcher-media", "/srv/_REC"],)):
    import http.server

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(status)
            self.end_headers()
            self.wfile.write(body if isinstance(body, bytes) else json.dumps(body).encode())

        def log_message(self, *a):
            pass

    srv = http.server.HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        return _module().vs_state("http://127.0.0.1:%d/" % srv.server_port, _proc(root, *recorders))
    finally:
        srv.shutdown()
        srv.server_close()


@pytest.mark.parametrize("program,cameras,want", [
    (REC_OFF, {}, "idle"), (REC_OFF, {"cam2": REC_OFF}, "idle"), ({"active": True}, {}, "recording"),
    (REC_OFF, {"cam2": REC_OFF, "cam3": {"active": True}}, "recording")])
def test_vswitcher_is_idle_only_when_neither_the_program_nor_a_camera_is_recorded(tmp_path, program, cameras, want):
    assert _vs(tmp_path, {"recording": program, "cameraRecordings": cameras}) == want


@pytest.mark.parametrize("body,status", [
    (b"", 200), (b"<html>", 200), ([], 200), ({}, 200), ({"recording": REC_OFF}, 200), ({"cameraRecordings": {}}, 200),
    ({"recording": {}, "cameraRecordings": {}}, 200), ({"recording": REC_OFF, "cameraRecordings": {"cam2": {}}}, 200),
    ({"recording": {"active": 0}, "cameraRecordings": {}}, 200),
    ({"recording": REC_OFF, "cameraRecordings": {}}, 503)])
def test_an_unclear_answer_of_vswitcher_is_never_idle(tmp_path, body, status):
    with pytest.raises(Exception) as e:
        _vs(tmp_path, body, status)
    assert type(e.value).__name__ == "Unproven"


def test_a_vswitcher_that_does_not_run_is_off_and_two_recorders_prove_nothing(tmp_path):
    guard = _module()
    assert guard.vs_state("http://127.0.0.1:1/", _proc(tmp_path / "none")) == "off"
    two = _proc(tmp_path / "two", ["m", "/srv/_REC"], ["m", "/srv/_REC"])
    for call in (lambda: guard.vs_state("http://127.0.0.1:1/", two), lambda: guard.vs_record_dir("/srv/_REC", two)):
        with pytest.raises(guard.Unproven):
            call()


@pytest.mark.parametrize("argv,same", [
    (["m", "--dante", "x", "/srv/_REC"], True), (["m", "/srv/_REC/"], True), (["m", "/srv/other"], False),
    (["m"], False), (["m", "/srv/_REC", "--x"], False)])
def test_the_folder_is_the_one_the_running_recorder_was_started_with(tmp_path, argv, same):
    guard, proc = _module(), _proc(tmp_path, argv)
    if same:
        guard.vs_record_dir("/srv/_REC", proc)
    else:
        with pytest.raises(guard.Unproven):
            guard.vs_record_dir("/srv/_REC", proc)
