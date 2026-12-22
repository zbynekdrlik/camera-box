"""The event load's preflight (owner 18.12.2026, PP): a load generator that cannot reach its target must stop
the run within the start's settle time, naming what it could not reach.

Live: the PP full-load check of 18.12.2026 19:18 ran its phone and shading loops against an address the
stream box cannot reach. The loops' session leaders lived, so the start's check passed; the run graded ten
minutes and only the stop's totals showed `bytes=0` and `preview_errors=185`. The phone loop now needs a
picture within 3 s and the shading loop the first camera's preview, else it exits and the start fails.
"""
import os
import socket
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import test_e2e_production_load_1569 as base  # noqa: E402  (its helpers and fakes, not its tests)
from test_e2e_production_load_1569 import panel  # noqa: E402,F401  (the fake hub + panel fixture)


def _closed_url():
    """A port nothing listens on: bound, read, closed without listen()."""
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return f"http://127.0.0.1:{port}"


def test_the_phones_stop_at_once_when_the_hub_gives_no_picture():
    url = _closed_url() + "/interkom.mjpeg"
    r = subprocess.run(["bash", str(base.PHONES), "2", "60", url], capture_output=True, text=True, timeout=20)
    assert r.returncode == 3, r.stdout + r.stderr
    assert f"preflight: phones: {url} gave no picture in 3 s" in r.stderr, r.stderr
    assert "phones: viewer" not in r.stdout, r.stdout + r.stderr


def test_the_shading_loop_stops_at_once_when_the_panel_serves_no_preview():
    panel = _closed_url()
    r = subprocess.run(["bash", str(base.SHADING), "60", panel, "cam1", "cam3"], capture_output=True, text=True,
                       timeout=20)
    assert r.returncode == 3, r.stdout + r.stderr
    assert f"preflight: shading: {panel} serves no preview of cam1" in r.stderr, r.stderr


def test_a_reachable_hub_and_panel_pass_the_preflight(panel):
    r = subprocess.run(["bash", str(base.PHONES), "1", "2", f"{panel}/interkom.mjpeg"], capture_output=True,
                       text=True, timeout=30)
    assert r.returncode == 0 and "preflight: phones:" in r.stderr and "answers (" in r.stderr, r.stderr
    r = subprocess.run(["bash", str(base.SHADING), "2", panel, "cam1"], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0 and "preflight: shading:" in r.stderr and "serves previews" in r.stderr, r.stderr


def _start(tmp_path, **urls):
    env, probe_dir, cam, st, out = base._rig(tmp_path)
    env.update(urls)
    r = base._bash(base.CALLER, str(base.CAMSET), str(base.LIB), str(out), str(probe_dir), env=env)
    stop = base._bash('set -euo pipefail\n. "$1"\n. "$2"\ne2e_production_load_stop "$3"\n', str(base.CAMSET),
                      str(base.LIB), str(out), env=env)
    assert stop.returncode == 0, stop.stdout + stop.stderr
    return r


def test_the_start_fails_by_name_when_the_phone_load_reaches_nothing(tmp_path):
    url = _closed_url() + "/interkom.mjpeg"
    r = _start(tmp_path, E2E_LOAD_MJPEG_URL=url)
    assert "START-FAILED" in r.stdout, r.stdout + r.stderr
    assert f"down phones preflight: phones: {url} gave no picture" in r.stdout, r.stdout + r.stderr
    assert "the event load is NOT running" in r.stderr, r.stderr


def test_the_start_fails_by_name_when_the_shading_load_reaches_nothing(tmp_path):
    panel = _closed_url()
    r = _start(tmp_path, E2E_LOAD_PANEL_URL=panel)
    assert "START-FAILED" in r.stdout, r.stdout + r.stderr
    assert f"down shading preflight: shading: {panel} serves no preview" in r.stdout, r.stdout + r.stderr


def test_the_start_names_the_urls_it_loads(tmp_path):
    r = _start(tmp_path)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "phones on " in r.stdout and "/interkom.mjpeg" in r.stdout and "panel " in r.stdout, r.stdout + r.stderr


def test_the_urls_default_to_the_strih_address_given_to_the_start():
    lib = base.LIB.read_text()
    assert 'mjpeg="${E2E_LOAD_MJPEG_URL:-http://${strih}:8790/interkom.mjpeg}"' in lib
    assert 'panel="${E2E_LOAD_PANEL_URL:-http://${strih}:8770}"' in lib
    assert os.access(base.PHONES, os.R_OK)


class _Endless(base._Panel):
    """The real hub: its MJPEG stream does not end while it has frames."""

    def do_GET(self):
        if self.path != "/interkom.mjpeg":
            return super().do_GET()
        self.send_response(200)
        self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=f")
        self.end_headers()
        try:
            while True:
                self.wfile.write(b"--f\r\nContent-Type: image/jpeg\r\n\r\n" + b"x" * 1000 + b"\r\n")
                self.wfile.flush()
                base.time.sleep(0.1)
        except (BrokenPipeError, ConnectionResetError):
            pass


def test_a_stop_counts_the_bytes_of_an_endless_stream():
    """PP 18.12.2026 19:30: the phones pulled the live hub for ten minutes and the stop reported
    connections=0 bytes=0, because one pull spanned the whole window and was counted only on return."""
    srv = base.http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Endless)
    base.threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        p = subprocess.Popen(["bash", str(base.PHONES), "1", "120",
                              f"http://127.0.0.1:{srv.server_address[1]}/interkom.mjpeg"],
                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, start_new_session=True)
        base.time.sleep(12)
        os.killpg(p.pid, base.signal.SIGTERM)
        out, _ = p.communicate(timeout=20)
    finally:
        srv.shutdown()
        srv.server_close()
    line = next(l for l in out.splitlines() if l.startswith("phones: viewer 1"))
    assert int(line.split("connections=")[1].split()[0]) >= 1, line
    assert int(line.split("bytes=")[1]) > 10000, line


STUBBORN = "trap '' TERM; echo \"phones: viewer 1 connections=1 bytes=1\"; while :; do sleep 0.2; done"


def test_the_stop_kills_a_loop_that_outlives_its_term(tmp_path):
    """dcontroller#259 (18.12.2026): under heavy parallel load a phone loop now and then outlived the stop's
    TERM. The stop waits up to 10 s for each load's group to end, then kills what is left, so no load ever
    outlives the stop (the rig test's clean-up)."""
    env, probe_dir, cam, st, out = base._rig(tmp_path)
    leader = subprocess.Popen(["setsid", "bash", "-c", STUBBORN], stdout=open(st / "e2e-load-phones.log", "w"),
                              stderr=subprocess.DEVNULL)
    base.time.sleep(0.5)
    sid = int(subprocess.run(["ps", "-o", "sid=", "-p", str(leader.pid)], capture_output=True, text=True).stdout)
    (st / "e2e-load-phones.pid").write_text(f"{sid}\n")
    (out / "e2e-load.state").write_text("stream 127.0.0.8\n")
    try:
        t0 = base.time.monotonic()
        r = base._bash('set -euo pipefail\n. "$1"\n. "$2"\ne2e_production_load_stop "$3"\necho DONE\n',
                       str(base.CAMSET), str(base.LIB), str(out), env=env, timeout=60)
        took = base.time.monotonic() - t0
        assert r.returncode == 0 and "DONE" in r.stdout, r.stdout + r.stderr
        leader.wait(timeout=5)
        assert not base._alive(sid), "the stubborn phone loop outlived the stop"
        assert took < 25, took
        assert "phones: viewer 1 connections=1 bytes=1" in (out / "e2e-load.txt").read_text()
    finally:
        if leader.poll() is None:
            os.killpg(sid, base.signal.SIGKILL)
            leader.wait()
