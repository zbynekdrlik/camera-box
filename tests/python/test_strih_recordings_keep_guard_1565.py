"""issue 1565 part 2: scripts/strih_recordings_guard.py, the kernel half of the keep-last-two rule.

  * `open-check` / `delete` prove "no process has it open" with a write lease (fcntl F_SETLEASE): the
    kernel grants it only when nobody else has the file open, whatever user, so nothing depends on
    reading another user's /proc. The "other user" here is a process made non-dumpable: its
    /proc/<pid>/fd is as unreadable to us as another user's (asserted, or the test proves nothing).
  * `obs-state` reads the OBS websocket with the house client (obs_phase2). The server here is a real
    obs-websocket 5 handshake on a local ephemeral port, never a real OBS.
"""
import errno
import functools
import importlib.util
import json
import os
import pathlib
import subprocess
import sys
import threading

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
    return subprocess.run(["/usr/bin/python3", "-I", str(GUARD), *[str(a) for a in args]],
                          capture_output=True, text=True, timeout=60)


def make(d, name=NAME, size=GIB):
    p = d / name
    with open(p, "wb") as f:
        f.truncate(size)
    return p


def ident(p):
    st = os.lstat(p)
    return ["%d:%d" % (st.st_dev, st.st_ino), st.st_size, "%d.%09d0" % divmod(st.st_mtime_ns, 10 ** 9)]


def delete(p, i=None):
    return run("delete", p.parent, p.name, *(i or ident(p)))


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
    r = run("delete", tmp_path, NAME, *planned)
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
    r = run("delete", d, name, *ident(tmp_path / "x"))
    assert r.returncode == 1
    assert (tmp_path / "x").exists() and (d / "sub" / "x").exists()


@pytest.mark.parametrize("bad", [["", "1", "1.0000000000"], ["1:1", "x", "1.0000000000"], ["1:1", "1", "now"]])
def test_an_unreadable_identity_is_refused(tmp_path, bad):
    p = make(tmp_path)
    assert run("delete", tmp_path, NAME, *bad).returncode == 1 and p.exists()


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
    guard.delete(str(tmp_path), NAME, *[str(x) for x in ident(p)])
    assert seen == [NAME] and not p.exists()


def test_bad_usage_is_rc_2_and_touches_nothing(tmp_path):
    p = make(tmp_path)
    for args in ([], ["delete"], ["delete", tmp_path, NAME], ["open-check"], ["wipe", tmp_path], ["obs-state", "x"]):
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


def _state(answers, auth=False):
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
    assert set(obs.asked) <= {"GetRecordStatus", "GetStreamStatus"}   # read-only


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
