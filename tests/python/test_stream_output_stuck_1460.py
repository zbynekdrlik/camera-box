"""The read-only look at a stream OBS (scripts/stream_output_stuck_probe.py): which scene is on air and whether
the output is active. audio-mixer-alert-watchdog.sh asks it whether a production runs (issue 1460); the page for
a stuck output itself is dcontroller's since 28.12.2026 (issue 1642).
"""
import importlib.util
import os
import pathlib
import subprocess
import sys
import types

_REPO = pathlib.Path(__file__).resolve().parents[2]
_PROBE = _REPO / "scripts" / "stream_output_stuck_probe.py"


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# --- the probe's printed lines (no network) -------------------------------------------------------

def _load_probe():
    """The probe with a stub `websocket` module when websocket-client is missing on this runner, so
    the test always runs (never a skip): format_lines needs no socket."""
    saved = sys.modules.get("websocket")
    if saved is None:
        try:
            import websocket  # noqa: F401
        except ImportError:
            stub = types.ModuleType("websocket")
            stub.create_connection = lambda *a, **k: None
            stub.WebSocketTimeoutException = type("WebSocketTimeoutException", (Exception,), {})
            sys.modules["websocket"] = stub
    sys.path.insert(0, str(_PROBE.parent))
    try:
        return _load("stream_output_stuck_probe_1460", _PROBE)
    finally:
        sys.path.remove(str(_PROBE.parent))


def test_probe_prints_the_two_scenes_and_every_fact_twice():
    probe = _load_probe()
    s0 = {"active": "1", "render": "10", "frames": "20", "bytes": "30", "reconnecting": "0"}
    s1 = {"active": "", "render": "", "frames": "25", "bytes": "40", "reconnecting": "0"}
    said = dict(x.split("=", 1) for x in probe.format_lines(("PRO", "Development"), s0, s1, 3.0, 2))
    assert (said["scene0"], said["scene1"], said["active0"], said["active1"]) == ("PRO", "Development", "1", "")
    assert (said["frames0"], said["frames1"], said["render1"], said["timeouts"]) == ("20", "25", "", "2")


def test_probe_tells_a_hang_from_an_absence():
    probe = _load_probe()
    assert probe.is_timeout(TimeoutError("no answer"))
    assert probe.is_timeout(probe.obs_phase2.WebSocketTimeoutException("no frame"))
    assert not probe.is_timeout(ConnectionRefusedError("refused"))
    assert not probe.is_timeout(RuntimeError("GetStats failed: {}"))
    assert not probe.is_timeout(ConnectionResetError("closed"))


def test_probe_refuses_a_closed_port_as_absent_rc1(tmp_path):
    import socket as _s
    sock = _s.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()  # nothing listens there: refused
    r = subprocess.run([sys.executable, str(_PROBE), "127.0.0.1", str(port), "--window-s", "0"],
                       capture_output=True, text=True, timeout=30)
    # CI installs websocket-client (ci.yml python-tests); its absence is a FAIL here, never a skip
    assert "missing dep" not in r.stderr, r.stderr
    assert r.returncode == 1, (r.returncode, r.stderr)
    assert "absent" in r.stderr


def test_probe_reads_a_silent_listener_as_hung_rc2(tmp_path):
    import socket as _s
    srv = _s.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)  # accepts the TCP connect (backlog) but never speaks
    try:
        port = srv.getsockname()[1]
        env = dict(os.environ)
        r = subprocess.run([sys.executable, str(_PROBE), "127.0.0.1", str(port), "--window-s", "0"],
                           capture_output=True, text=True, timeout=60, env=env)
    finally:
        srv.close()
    # CI installs websocket-client (ci.yml python-tests); its absence is a FAIL here, never a skip
    assert "missing dep" not in r.stderr, r.stderr
    assert r.returncode == 2, (r.returncode, r.stderr)
    assert "hung" in r.stderr


def test_probe_sends_only_read_requests():
    text = _PROBE.read_text()
    for banned in ("SetCurrentProgramScene", "SetCurrentPreviewScene", "StartStream", "StopStream",
                   "StartRecord", "StopRecord", "SetInputSettings"):
        assert banned not in text, banned
    assert "obs_phase2._rpc" in text and "obs_phase2._conn" in text
