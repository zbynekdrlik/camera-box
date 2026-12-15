"""issue 1404 Task 2 -- the rig-lease server's read-only file route on dev1 (:8890).

`scripts/rig-lease-server.py` serves one file from its SERVE dir (`scripts/rig_serve_files.py`;
never the lease dir, whose mere existence means held=true):
  GET/HEAD /rig-qpsk-markers.csv  -> cam2's QPSK marker log, text/csv, X-Mirror-Age-S, 404 absent
while `/rig-lease.json`, `/healthz` and the 404 stay byte-identical to the pre-change server
(golden bytes captured from it at 9e06ea0b3). The program-audio verdict is served only by the
sampler's own endpoint on strih-snv (test_program_audio_http_1404.py).

A REAL ThreadingHTTPServer on an ephemeral 127.0.0.1 port (never a mock), the harness of
test_rig_lease_server_1277.py.
"""
from __future__ import annotations

import http.client
import importlib.util
import json
import os
import pathlib
import socket
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone

_ROOT = pathlib.Path(__file__).resolve().parents[2]
_SCRIPTS = _ROOT / "scripts"
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))

import rig_serve_files as rsf  # noqa: E402


def _load_server_module():
    spec = importlib.util.spec_from_file_location("rig_lease_server_1404", _SCRIPTS / "rig-lease-server.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


srv_mod = _load_server_module()

MARKERS_CSV = (
    b"# qpsk-params sr=48000 carrier=442 c=1 q=2 vr=60/1\n"
    b"index,frame_id,emit_ts_ns\n"
    b"39,39,1791277986683585749\n"
    b"21,2174485,1791314226995587253\n"
)


class _Server:
    def __init__(self, lease_dir, serve_dir=None, use_kw=True):
        if use_kw:
            self.server = srv_mod.make_server("127.0.0.1", 0, str(lease_dir), 5400, serve_dir=serve_dir)
        else:
            self.server = srv_mod.make_server("127.0.0.1", 0, str(lease_dir), 5400)
        self.host, self.port = self.server.server_address
        self._thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def __enter__(self):
        self._thread.start()
        return self

    def __exit__(self, *exc):
        self.server.shutdown()
        self.server.server_close()
        self._thread.join(timeout=5)

    def request(self, method, path):
        conn = http.client.HTTPConnection(self.host, self.port, timeout=5)
        try:
            conn.request(method, path)
            resp = conn.getresponse()
            return resp.status, dict(resp.getheaders()), resp.read()
        finally:
            conn.close()

    def raw(self, method, path):
        """(status line, header lines in wire order without Date, body) -- byte-level view."""
        s = socket.create_connection((self.host, self.port), timeout=5)
        try:
            s.sendall(f"{method} {path} HTTP/1.1\r\nHost: x\r\nConnection: close\r\n\r\n".encode())
            data = b""
            while True:
                chunk = s.recv(65536)
                if not chunk:
                    break
                data += chunk
        finally:
            s.close()
        head, _, body = data.partition(b"\r\n\r\n")
        lines = head.decode().split("\r\n")
        return lines[0], [ln for ln in lines[1:] if not ln.startswith("Date:")], body


def _serve_dir(tmp_path):
    d = tmp_path / "serve"
    d.mkdir(mode=0o700)
    return d


# ---------------------------------------------------------------------------------------------
# /rig-qpsk-markers.csv
# ---------------------------------------------------------------------------------------------


def test_markers_route_is_404_while_the_mirror_is_absent(tmp_path):
    with _Server(tmp_path / "lease", str(_serve_dir(tmp_path))) as s:
        status, _h, _b = s.request("GET", "/rig-qpsk-markers.csv")
        hstatus, _h2, hbody = s.request("HEAD", "/rig-qpsk-markers.csv")
    assert status == 404
    assert hstatus == 404 and hbody == b""


def test_markers_route_serves_the_exact_bytes_with_the_mirror_age(tmp_path):
    serve = _serve_dir(tmp_path)
    f = serve / rsf.MARKERS_NAME
    f.write_bytes(MARKERS_CSV)
    past = time.time() - 37
    os.utime(f, (past, past))
    with _Server(tmp_path / "lease", str(serve)) as s:
        status, headers, body = s.request("GET", "/rig-qpsk-markers.csv?t=1")
    assert status == 200
    assert body == MARKERS_CSV
    assert headers["Content-Type"] == "text/csv"
    assert headers["Cache-Control"] == "no-store"
    assert headers["Content-Length"] == str(len(MARKERS_CSV))
    age = int(headers["X-Mirror-Age-S"])
    assert 36 <= age <= 40


def test_markers_head_carries_the_headers_and_no_body(tmp_path):
    serve = _serve_dir(tmp_path)
    (serve / rsf.MARKERS_NAME).write_bytes(MARKERS_CSV)
    with _Server(tmp_path / "lease", str(serve)) as s:
        status, headers, body = s.request("HEAD", "/rig-qpsk-markers.csv")
    assert status == 200
    assert body == b""
    assert headers["Content-Type"] == "text/csv"
    assert headers["Content-Length"] == str(len(MARKERS_CSV))
    assert "X-Mirror-Age-S" in headers


def test_markers_route_never_reads_the_lease_dir(tmp_path):
    """The lease dir's existence IS held=true, so a mirrored file there would fake a held lease."""
    lease = tmp_path / "lease"
    with _Server(lease, str(_serve_dir(tmp_path))) as s:
        status, _h, _b = s.request("GET", "/rig-qpsk-markers.csv")
        _s2, _h2, lease_body = s.request("GET", "/rig-lease.json")
    assert status == 404
    assert json.loads(lease_body)["held"] is False
    assert not lease.exists()


def test_an_unreadable_markers_file_is_a_404_never_a_dropped_connection(tmp_path):
    serve = _serve_dir(tmp_path)
    (serve / rsf.MARKERS_NAME).mkdir()  # a directory where the file should be: open() raises
    with _Server(tmp_path / "lease", str(serve)) as s:
        status, _h, _b = s.request("GET", "/rig-qpsk-markers.csv")
    assert status == 404


def test_a_markers_file_another_account_could_plant_is_never_served(tmp_path, monkeypatch):
    """issue 1603 (dcontroller#259 step 2): the serve dir is shared with the other lease account, so
    ownership alone no longer decides. A file of another account is served only from a dir no outsider
    can write (rig_lease_trust, test_rig_lease_shared_dir_1603.py); a file anyone may write, or one
    seen from another uid in a plain temp dir, is never served."""
    f = tmp_path / rsf.MARKERS_NAME
    f.write_bytes(MARKERS_CSV)
    assert rsf.read_mirror(str(f), time.time()) is not None
    real = os.geteuid()
    monkeypatch.setattr(os, "geteuid", lambda: real + 1)
    assert rsf.read_mirror(str(f), time.time()) is None, "another account's file in a dir nobody shared"
    monkeypatch.setattr(os, "geteuid", lambda: real)
    os.chmod(f, 0o666)
    assert rsf.read_mirror(str(f), time.time()) is None, "a world-writable file"


def test_a_symlinked_markers_file_is_a_404_never_its_target(tmp_path):
    """issue 1603: a `rig-qpsk-markers.csv -> <this account's token>` link planted in a serve dir the
    other account can write must never hand the target to the LAN."""
    serve = _serve_dir(tmp_path)
    secret = tmp_path / "rig-lease-token"
    secret.write_text("not-a-real-token\n")
    os.chmod(secret, 0o600)
    os.symlink(secret, serve / rsf.MARKERS_NAME)
    with _Server(tmp_path / "lease", str(serve)) as s:
        status, _h, body = s.request("GET", "/rig-qpsk-markers.csv")
    assert status == 404
    assert b"not-a-real-token" not in body


# ---------------------------------------------------------------------------------------------
# the serve dir
# ---------------------------------------------------------------------------------------------


def test_default_serve_dir_is_in_the_shared_lease_parent(monkeypatch):
    """issue 1603 (dcontroller#259 step 2): the account's runtime dir is 0700, so the other lease
    account could not read the mirrored file there; the serve dir sits beside the lockdir in
    /var/lib/rig-lease (the units name the tmpfs twin /run/rig-lease/serve)."""
    monkeypatch.delenv(rsf.SERVE_DIR_ENV, raising=False)
    monkeypatch.setenv("XDG_RUNTIME_DIR", "/run/user/4242")
    assert rsf.default_serve_dir() == "/var/lib/rig-lease/serve"


def test_default_serve_dir_is_not_inside_the_default_lease_dir(monkeypatch):
    monkeypatch.delenv(rsf.SERVE_DIR_ENV, raising=False)
    monkeypatch.delenv("RIG_LEASE_DIR", raising=False)
    serve = pathlib.PurePosixPath(rsf.default_serve_dir())
    lease = pathlib.PurePosixPath(srv_mod._default_lease_dir())
    assert serve != lease
    assert lease not in serve.parents


def test_serve_dir_env_override(monkeypatch, tmp_path):
    monkeypatch.setenv(rsf.SERVE_DIR_ENV, str(tmp_path))
    assert rsf.default_serve_dir() == str(tmp_path)


def test_one_lease_dir_default_for_the_server_and_the_writers(monkeypatch):
    """An EMPTY RIG_LEASE_DIR means the default everywhere, as in scripts/lib/rig-lease.sh's
    `${RIG_LEASE_DIR:-/var/lib/rig-lease/lock}` -- never a cwd-relative empty path."""
    monkeypatch.setenv("RIG_LEASE_DIR", "")
    assert srv_mod._default_lease_dir() == rsf.DEFAULT_LEASE_DIR == "/var/lib/rig-lease/lock"
    assert rsf.default_lease_dir() == "/var/lib/rig-lease/lock"


def test_serve_dir_problem_refuses_the_lease_dir_and_anything_inside_it(tmp_path):
    lease = tmp_path / "rig-lease"
    assert rsf.serve_dir_problem(str(lease), str(lease))
    assert rsf.serve_dir_problem(str(lease / "serve"), str(lease))
    assert rsf.serve_dir_problem(str(tmp_path / "rig-lease-serve"), str(lease)) is None


def test_serve_dir_problem_refuses_a_dir_others_can_write(tmp_path):
    d = tmp_path / "shared"
    d.mkdir()
    os.chmod(d, 0o777)
    assert "writable" in rsf.serve_dir_problem(str(d), str(tmp_path / "rig-lease"))
    os.chmod(d, 0o700)
    assert rsf.serve_dir_problem(str(d), str(tmp_path / "rig-lease")) is None


def test_ensure_serve_dir_creates_a_private_dir(tmp_path):
    d = tmp_path / "a" / "rig-lease-serve"
    rsf.ensure_serve_dir(str(d), str(tmp_path / "rig-lease"))
    assert d.is_dir()
    assert (d.stat().st_mode & 0o077) == 0


def test_server_main_refuses_a_serve_dir_inside_the_lease_dir(tmp_path):
    """A bounded subprocess: if the refusal ever regresses, the server starts serving and the test
    fails on the timeout instead of hanging the suite."""
    lease = tmp_path / "rig-lease"
    r = subprocess.run(
        [sys.executable, str(_SCRIPTS / "rig-lease-server.py"), "--bind", "127.0.0.1", "--port", "0",
         "--lease-dir", str(lease), "--serve-dir", str(lease / "serve")],
        capture_output=True, text=True, timeout=20,
    )
    assert r.returncode == 2
    assert "held=true" in r.stderr
    assert not lease.exists()


def test_main_wires_the_serve_dir_flag():
    src = (_SCRIPTS / "rig-lease-server.py").read_text(encoding="utf-8")
    assert "--serve-dir" in src
    assert "rsf.default_serve_dir()" in src


# ---------------------------------------------------------------------------------------------
# /rig-lease.json, /healthz and the 404 stay byte-identical to the pre-change server
# ---------------------------------------------------------------------------------------------

# Captured from scripts/rig-lease-server.py at 9e06ea0b3 (before issue 1404), free lease dir;
# the Date header is dropped and the lease body's "now" is masked.
#
# issue 1450 changed the /rig-lease.json body ON PURPOSE: the box-scoped view APPENDS
# `lease_model`, `resources` and `groups` after the v1 keys. The v1 part is the 9e06ea0b3 capture,
# unchanged, and stays the body's prefix (test_the_v1_body_is_still_the_prefix_1450): restreamer's
# reader keys on `schema == 1` and the v1 fields, and fails OPEN on anything else.
# issue 1580 appended, the same way: the holder's `reason` / `declared_hold_s` / `overdue` after
# `lease_model`, and the line (`queue`, `bookings`, `asks`) at the end; the v1 prefix is unchanged.
_V1_FREE_BODY = (b'{"schema": 1, "now": "<now>", "held": false, "holder": null, "heartbeat_age_s": null, '
                 b'"stale": null, "expected_release_at": null, "ttl_s": null}')
_FREE_ATOM = (b'{"held": false, "via": null, "holder": null, "declared": null, "heartbeat_age_s": null, '
              b'"stale": null, "expected_release_at": null, "ttl_s": null}')
_ATOMS_1450 = (b"snv-cams", b"strih-snv", b"stream-snv", b"imag", b"resolume-snv", b"pp-cams", b"strih-pp",
               b"stream-pp", b"resolume-pp")
_FREE_BODY = (_V1_FREE_BODY[:-1]
              + b', "lease_model": 2, "reason": null, "declared_hold_s": null, "overdue": null, "resources": {'
              + b", ".join(b'"' + a + b'": ' + _FREE_ATOM for a in _ATOMS_1450)
              + b'}, "groups": {'
              b'"snv-video": ["snv-cams", "strih-snv", "stream-snv", "imag"], '
              b'"snv": ["snv-cams", "strih-snv", "stream-snv", "imag", "resolume-snv"], '
              b'"pp-video": ["pp-cams", "strih-pp", "stream-pp"], '
              b'"pp": ["pp-cams", "strih-pp", "stream-pp", "resolume-pp"], '
              b'"all": ["snv-cams", "strih-snv", "stream-snv", "imag", "resolume-snv", "pp-cams", "strih-pp", '
              b'"stream-pp", "resolume-pp"]}, "queue": [], "bookings": [], "asks": []}')
_GOLDEN = {
    ("GET", "/healthz"): ("HTTP/1.0 200 OK", ["Server: rig-lease-server/1277 ", "Content-Type: text/plain",
                                              "Content-Length: 2"], b"ok"),
    ("HEAD", "/healthz"): ("HTTP/1.0 200 OK", ["Server: rig-lease-server/1277 ", "Content-Type: text/plain",
                                               "Content-Length: 2"], b""),
    ("GET", "/rig-lease.json"): (
        "HTTP/1.0 200 OK",
        ["Server: rig-lease-server/1277 ", "Content-Type: application/json", "Cache-Control: no-store",
         "Content-Length: 2115"],
        _FREE_BODY),
    ("HEAD", "/rig-lease.json"): (
        "HTTP/1.0 200 OK",
        ["Server: rig-lease-server/1277 ", "Content-Type: application/json", "Cache-Control: no-store",
         "Content-Length: 2115"], b""),
    ("GET", "/nope"): ("HTTP/1.0 404 Not Found", ["Server: rig-lease-server/1277 ", "Content-Type: text/plain",
                                                  "Content-Length: 0"], b""),
    ("HEAD", "/nope"): ("HTTP/1.0 404 Not Found", ["Server: rig-lease-server/1277 ", "Content-Type: text/plain",
                                                   "Content-Length: 0"], b""),
}


def _mask_now(path, body):
    if path == "/rig-lease.json" and body:
        j = json.loads(body)
        assert len(j["now"]) == len("2026-10-06T22:21:44Z")
        j["now"] = "<now>"
        return json.dumps(j).encode()
    return body


def test_existing_routes_match_the_pre_change_golden_bytes(tmp_path):
    serve = _serve_dir(tmp_path)
    (serve / rsf.MARKERS_NAME).write_bytes(MARKERS_CSV)
    with _Server(tmp_path / "lease-absent", use_kw=False) as old_shape, \
            _Server(tmp_path / "lease-absent", str(serve)) as with_serve:
        for srv in (old_shape, with_serve):
            for (method, path), (status, headers, body) in _GOLDEN.items():
                got_status, got_headers, got_body = srv.raw(method, path)
                assert got_status == status, (method, path)
                assert got_headers == headers, (method, path)
                assert _mask_now(path, got_body) == body, (method, path)


def test_the_v1_body_is_still_the_prefix_1450(tmp_path):
    """issue 1450: the box-scoped keys are APPENDED -- the served bytes up to the v1 `ttl_s` are
    the pre-1404 capture, so a consumer reading the v1 keys sees exactly what it saw before."""
    with _Server(tmp_path / "lease-absent") as s:
        _status, _headers, body = s.raw("GET", "/rig-lease.json")
    assert _mask_now("/rig-lease.json", body).startswith(_V1_FREE_BODY[:-1] + b", ")


def test_the_markers_route_is_404_when_no_serve_dir_is_configured(tmp_path):
    with _Server(tmp_path / "lease", use_kw=False) as s:
        assert s.request("GET", "/rig-qpsk-markers.csv")[0] == 404


def test_post_to_the_markers_route_is_never_a_write(tmp_path):
    serve = _serve_dir(tmp_path)
    with _Server(tmp_path / "lease", str(serve)) as s:
        status, _h, _b = s.request("POST", "/rig-qpsk-markers.csv")
    # issue 1432: the lease server has do_POST for its /rig-lease/* write routes only; every other
    # POST path is a plain 404 that never reads the body or writes anything.
    assert status == 404
    assert list(serve.iterdir()) == []


# ---------------------------------------------------------------------------------------------
# /program-audio.json is no dev1 route (issue 1404, 8.10.2026): the consumers read the sampler's
# own endpoint on strih-snv, so the dev1 server answers its plain 404 even with a valid payload
# sitting in its serve dir (a stale file there must never read as a live verdict)
# ---------------------------------------------------------------------------------------------


def test_the_dev1_server_no_longer_serves_program_audio(tmp_path):
    serve = _serve_dir(tmp_path)
    payload = {"schema": 1, "ts_utc": rsf.format_ts_utc(datetime.now(timezone.utc)), "age_s": 0.0,
               "verdict": "MEASUREMENT", "marker_chain": 7, "markers_decoded": 9}
    (serve / "program-audio.json").write_text(json.dumps(payload), encoding="utf-8")
    (serve / rsf.MARKERS_NAME).write_bytes(MARKERS_CSV)  # the serve dir IS wired: the CSV answers
    not_found = _GOLDEN[("GET", "/nope")]
    head_not_found = _GOLDEN[("HEAD", "/nope")]
    with _Server(tmp_path / "lease", str(serve)) as s:
        assert s.raw("GET", "/program-audio.json") == not_found
        assert s.raw("GET", "/program-audio.json?t=1") == not_found
        assert s.raw("HEAD", "/program-audio.json") == head_not_found
        assert s.request("GET", "/rig-lease.json")[0] == 200  # the lease route stays
        assert s.request("GET", "/rig-qpsk-markers.csv")[:3:2] == (200, MARKERS_CSV)
