"""issue 1553 (remoteos-mcp issue 174): no remoteos upgrade starts on a box whose OBS streams or records.

The check runs for real, against a small websocket server that speaks obs-websocket's four messages.
"""
import base64
import hashlib
import json
import os
import socket
import struct
import subprocess
import threading
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
BASE = REPO / "scripts" / "lib" / "obs-box-baseline.sh"
VERIFY = REPO / "scripts" / "lib" / "obs-box-baseline-verify.sh"


def _bash(body, *args, env=None):
    return subprocess.run(["bash", "-c", 'set -euo pipefail\nfail() { echo "$*" >&2; return 1; }\n. "$0"\n' + body, str(BASE), *args],
                          capture_output=True, text=True, timeout=60, env=env)


def _recv(c):
    head = c.recv(2)
    n = head[1] & 127
    if n == 126:
        n = struct.unpack(">H", c.recv(2))[0]
    mask = c.recv(4)
    data = b""
    while len(data) < n:
        data += c.recv(n - len(data))
    return json.loads(bytes(b ^ mask[i % 4] for i, b in enumerate(data)))


def _send(c, obj):
    b = json.dumps(obj).encode()
    c.sendall(b"\x81" + (bytes([len(b)]) if len(b) < 126 else b"\x7e" + struct.pack(">H", len(b))) + b)


def _obs(stream, record, auth=False):
    s = socket.create_server(("127.0.0.1", 0))

    def serve():
        c, _ = s.accept()
        req = b""
        while b"\r\n\r\n" not in req:
            req += c.recv(4096)
        key = [ln.split(b": ")[1] for ln in req.split(b"\r\n") if ln.lower().startswith(b"sec-websocket-key")][0]
        acc = base64.b64encode(hashlib.sha1(key + b"258EAFA5-E914-47DA-95CA-C5AB0DC85B11").digest())
        c.sendall(b"HTTP/1.1 101 x\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: " + acc + b"\r\n\r\n")
        _send(c, {"op": 0, "d": dict({"rpcVersion": 1}, **({"authentication": {}} if auth else {}))})
        try:
            while True:
                m = _recv(c)
                if m["op"] == 1:
                    _send(c, {"op": 2, "d": {}})
                else:
                    on = {"GetStreamStatus": stream, "GetRecordStatus": record}[m["d"]["requestType"]]
                    _send(c, {"op": 7, "d": {"responseData": {"outputActive": on}}})
        except (IndexError, OSError, ValueError):
            c.close()

    threading.Thread(target=serve, daemon=True).start()
    return "ws://127.0.0.1:%d" % s.getsockname()[1]


def _check(tmp_path, url, obs_runs=True):
    r = _bash("obs_box_updater_gate_check_text")
    assert r.returncode == 0, r.stderr
    p = tmp_path / "check"
    p.write_text(r.stdout)
    stub = tmp_path / "bin"
    stub.mkdir()
    (stub / "pgrep").write_text("#!/bin/bash\nexit %d\n" % (0 if obs_runs else 1))
    (stub / "pgrep").chmod(0o755)
    return subprocess.run(["python3", str(p)], capture_output=True, text=True, timeout=30,
                          env=dict(os.environ, PATH="%s:%s" % (stub, os.environ["PATH"]), OBS_NOT_LIVE_URL=url))


@pytest.mark.parametrize("stream, record, rc", [(False, False, 0), (True, False, 1), (False, True, 1), (None, False, 1)])
def test_only_an_obs_without_an_active_output_lets_the_updater_run(tmp_path, stream, record, rc):
    r = _check(tmp_path, _obs(stream, record))
    assert r.returncode == rc, r.stdout + r.stderr


def test_a_running_obs_that_cannot_be_asked_counts_as_live(tmp_path):
    r = _check(tmp_path, "ws://127.0.0.1:1")
    assert r.returncode == 1 and "cannot be asked" in r.stdout


def test_an_obs_with_a_password_counts_as_live(tmp_path):
    r = _check(tmp_path, _obs(False, False, auth=True))
    assert r.returncode == 1 and "password" in r.stdout


def test_without_obs_the_updater_runs(tmp_path):
    assert _check(tmp_path, "ws://127.0.0.1:1", obs_runs=False).returncode == 0


def test_the_item_writes_both_files_and_reloads(tmp_path):
    stub = tmp_path / "bin"
    stub.mkdir()
    (stub / "systemctl").write_text('#!/bin/bash\necho "$*" >> "%s"\n' % (tmp_path / "calls"))
    (stub / "systemctl").chmod(0o755)
    me = subprocess.run(["stat", "-c", "%U:%G", str(tmp_path)], capture_output=True, text=True).stdout.strip()
    check, dropin = tmp_path / "sbin" / "c", tmp_path / "u.service.d" / "90.conf"
    r = _bash('obs_box_updater_gate "$@"', str(check), str(dropin), me,
              env=dict(os.environ, PATH="%s:%s" % (stub, os.environ["PATH"])))
    assert r.returncode == 0, r.stdout + r.stderr
    assert check.stat().st_mode & 0o777 == 0o755
    assert dropin.read_text().splitlines()[-2:] == ["[Service]", "ExecCondition=/usr/local/sbin/obs-box-not-live"]
    assert (tmp_path / "calls").read_text() == "daemon-reload\n"


@pytest.mark.parametrize("value, want", [("1", "OK"), ("0", "FAIL"), ("", "FAIL")])
def test_the_grader_row(value, want):
    r = subprocess.run(["bash", "-c", '. "$0"\nobs_box_baseline_verdict <<<"$1"', str(VERIFY),
                        "gather_done=1\nupdater_gate=%s\n" % value], capture_output=True, text=True, timeout=60)
    rows = [ln.split("|") for ln in r.stdout.splitlines() if ln.startswith("updater-gate|")]
    assert len(rows) == 1 and rows[0][1] == want, r.stdout


def test_both_setups_install_it():
    for name in ("setup-strih.sh", "setup-imag.sh"):
        assert (REPO / "scripts" / name).read_text().count("obs_box_updater_gate || fail") == 1, name
