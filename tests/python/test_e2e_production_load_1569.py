"""Issue 1569: the full-path E2E runs under the event's load (scripts/lib/e2e-production-load.sh).

The plan is pure; the two loops run for real against a fake panel / hub; the start + stop run for real
under the caller's `set -euo pipefail` with a fake `sshpass` that executes the box-side text locally
(ssh -> `bash -s`, scp -> a copy), so every pidfile, session leader and kill is the real one."""

import http.server
import json
import os
import signal
import subprocess
import threading
import time
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
LIB = REPO / "scripts" / "lib" / "e2e-production-load.sh"
CAMSET = REPO / "scripts" / "camera-set.sh"
PHONES = REPO / "scripts" / "e2e-load" / "phones.sh"
SHADING = REPO / "scripts" / "e2e-load" / "shading.sh"
E2E = REPO / "scripts" / "recording-e2e.sh"


def _bash(script, *args, env=None, timeout=60):
    return subprocess.run(["bash", "-c", script, "harness", *args], capture_output=True, text=True,
                          timeout=timeout, env=env or dict(os.environ))


def _plan(cams, displays=""):
    return _bash('set -euo pipefail\n. "$1"\ne2e_load_plan "$2" "$3"\n', str(LIB), cams, displays)


# --- the plan ----------------------------------------------------------------------------------

def test_two_monitors_by_default_and_every_other_cameraman_on_a_phone():
    r = _plan("cam1 cam3 cam4 cam6 cam7")
    assert r.returncode == 0, r.stderr
    assert r.stdout == "displays=cam1 cam3\nphones=3\n"


def test_six_cameras_give_four_phones():
    assert _plan("cam1 cam3 cam4 cam5 cam6 cam7").stdout == "displays=cam1 cam3\nphones=4\n"


def test_named_monitors_are_honoured_and_never_counted_twice():
    assert _plan("cam1 cam3 cam4 cam6 cam7", "cam4 cam7 cam4").stdout == "displays=cam4 cam7\nphones=3\n"


def test_a_monitor_on_a_camera_outside_the_run_is_refused_by_name():
    r = _plan("cam1 cam3", "cam5")
    assert r.returncode == 1 and "cam5" in r.stderr and r.stdout == ""


def test_no_camera_is_refused():
    assert _plan("").returncode == 1


# --- the loops, run for real -------------------------------------------------------------------

class _Server(http.server.ThreadingHTTPServer):
    # the default of 5 waiting connections made most of 150 phones connect seconds later, past their 3 s preflight
    request_queue_size = 512


class _Panel(http.server.BaseHTTPRequestHandler):
    puts = []
    # The shape bkshading's GET /api/cameras really serves (read on strih-snv + strih-pp 19.12.2026):
    # the relay's last read sits under `state.params`, there is no top-level `params` (dcontroller#259).
    cameras = [
        {"id": "cam1", "control": "ok", "tally": None, "state": {"params": {"kelvin": 5600}}},
        {"id": "cam3", "control": "ok", "tally": "pgm", "state": {"params": {"kelvin": 4300}}},
        {"id": "cam5", "control": "no-camera-link", "tally": None, "state": {"params": {}}},
    ]

    def log_message(self, *a):
        pass

    def _send(self, body, ctype="application/json"):
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/api/cameras":
            self._send(json.dumps({"cameras": self.cameras}).encode())
        elif self.path.endswith("/preview.jpg"):
            self._send(b"\xff\xd8jpeg\xff\xd9", "image/jpeg")
        elif self.path == "/interkom.mjpeg":
            self.send_response(200)
            self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=f")
            self.end_headers()
            try:
                for _ in range(10):
                    self.wfile.write(b"--f\r\nContent-Type: image/jpeg\r\n\r\n" + b"x" * 1000 + b"\r\n")
                    self.wfile.flush()
                    time.sleep(0.1)
            except (BrokenPipeError, ConnectionResetError):
                pass
        else:
            self.send_error(404)

    def do_POST(self):
        self._send(b"{}")

    def do_PUT(self):
        n = int(self.headers.get("Content-Length", 0))
        type(self).puts.append((self.path, json.loads(self.rfile.read(n))))
        self._send(b"{}")


@pytest.fixture()
def panel():
    _Panel.puts = []
    srv = _Server(("127.0.0.1", 0), _Panel)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()
    srv.server_close()


def test_the_phones_pull_the_mjpeg_and_report_per_viewer(panel):
    r = subprocess.run(["bash", str(PHONES), "2", "3", f"{panel}/interkom.mjpeg"], capture_output=True,
                       text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    lines = sorted(r.stdout.splitlines())
    assert [l.split()[2] for l in lines] == ["1", "2"], r.stdout
    for l in lines:
        assert int(l.split("bytes=")[1]) > 1000, l


def test_stefan_rewrites_the_current_kelvin_and_skips_a_camera_on_program(panel):
    r = subprocess.run(["bash", str(SHADING), "5", panel, "cam1", "cam3"], capture_output=True, text=True,
                       timeout=30)
    assert r.returncode == 0, r.stderr
    assert _Panel.puts, r.stdout
    assert all(p == ("/api/cameras/cam1/params", {"kelvin": 5600}) for p in _Panel.puts), _Panel.puts
    rep = dict(kv.split("=") for kv in r.stdout.split("shading: ")[1].split())
    assert int(rep["previews"]) > 0 and rep["preview_errors"] == "0"
    assert int(rep["steps"]) >= 1 and int(rep["skipped"]) >= 1 and rep["step_errors"] == "0"


def test_every_camera_that_got_no_step_is_named_with_its_reason(panel):
    r = subprocess.run(["bash", str(SHADING), "6", panel, "cam1", "cam3", "cam5"], capture_output=True,
                       text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    lines = r.stdout.splitlines()
    assert "shading: no step on cam3: on program" in lines, r.stdout
    assert "shading: no step on cam5: no-camera-link" in lines, r.stdout
    assert not any(l.startswith("shading: no step on cam1") for l in lines), r.stdout
    assert all(p == ("/api/cameras/cam1/params", {"kelvin": 5600}) for p in _Panel.puts), _Panel.puts


def test_a_stop_before_the_end_still_reports(panel, tmp_path):
    p = subprocess.Popen(["bash", str(SHADING), "60", panel, "cam1"], stdout=subprocess.PIPE, text=True,
                         start_new_session=True)
    time.sleep(1.5)
    os.killpg(p.pid, signal.SIGTERM)
    out, _ = p.communicate(timeout=15)
    assert out.startswith("shading: previews="), out


def test_the_phones_end_on_a_stop_that_signals_twice(panel):
    """The stop kills the group and `timeout` passes the TERM on to the same group once more. On bash 5.3
    (the stream box, the CI runner) a `wait` inside the script's trap then span at full CPU until the time
    limit and filled its log: 60 of 400 stops (CI runs 49752598393 and 49757483811). 150 stops at one
    moment hung 5 to 30 of them in each of 6 laps."""
    procs = []
    try:
        for _ in range(150):
            procs.append(subprocess.Popen(["timeout", "180", "bash", str(PHONES), "1", "120", f"{panel}/interkom.mjpeg"],
                                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
                                          start_new_session=True))
        # past the 3 s preflight, into the viewers: each one's curl runs only after its trap is set
        ready, pulling = time.monotonic() + 60, set()  # a viewer rests 1 s between two pulls: once is enough
        while time.monotonic() < ready:
            ps = subprocess.run(["ps", "-eo", "pgid=,args="], capture_output=True, text=True, check=True).stdout
            pulling |= {int(l.split()[0]) for l in ps.splitlines() if "curl -s -m " in l and " -m 3 " not in l}
            if all(p.pid in pulling for p in procs):
                break
            time.sleep(0.2)
        assert all(p.pid in pulling for p in procs), "a viewer never pulled the stream"
        for p in procs:
            os.killpg(p.pid, signal.SIGTERM)
        end = time.monotonic() + 20
        while any(p.poll() is None for p in procs) and time.monotonic() < end:
            time.sleep(0.1)
        hung = [p.pid for p in procs if p.poll() is None]
        assert hung == [], f"{len(hung)} of {len(procs)} phone loads survived the stop"
        assert all("phones: viewer 1 connections=" in p.communicate(timeout=5)[0] for p in procs)
    finally:
        for p in procs:
            if p.poll() is None:
                os.killpg(p.pid, signal.SIGKILL)
                p.wait()


# --- start + stop, run for real with a fake sshpass ----------------------------------------------

FAKE_SSHPASS = r"""#!/usr/bin/env bash
set -euo pipefail
[ "$1" = -e ] && [ -n "${SSHPASS:-}" ] || { echo "fake sshpass: no SSHPASS" >&2; exit 90; }
shift
tool="$1"; shift
echo "$tool $SSHPASS" >> "$FAKE_LOG"
while [ "$#" -gt 0 ]; do case "$1" in -o) shift 2 ;; -q) shift ;; *) break ;; esac; done
if [ "$tool" = ssh ]; then
  shift  # the destination
  exec "$@"
fi
# the fake cameras share one directory: a plain cp over the program the first one runs is "Text file busy"
cp --remove-destination "$1" "${2#*:}"
"""

FAKE_PROBE = r"""#!/usr/bin/env bash
echo "connected to '$1' -- measuring ${2}s..."
while true; do echo "5s window: 300 frames = 60.00 fps"; sleep 1; done
"""


def _served():
    """A fake hub + panel for the stream-box loops (their preflight needs a picture and a preview)."""
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Panel)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return f"http://127.0.0.1:{srv.server_address[1]}"


def _rig(tmp_path, probe=FAKE_PROBE):
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    (bin_ / "sshpass").write_text(FAKE_SSHPASS)
    (bin_ / "sshpass").chmod(0o755)
    probe_dir = tmp_path / "probe"
    probe_dir.mkdir()
    (probe_dir / "ndi-recv-probe").write_text(probe)
    (probe_dir / "ndi-recv-probe").chmod(0o755)
    cam, st, out = tmp_path / "cam", tmp_path / "stream", tmp_path / "out"
    for d in (cam, st, out):
        d.mkdir()
    env = dict(os.environ, PATH=f"{bin_}:{os.environ['PATH']}", FAKE_LOG=str(tmp_path / "ssh.log"),
               E2E_LOAD_CAM_DIR=str(cam), E2E_LOAD_STREAM_DIR=str(st), E2E_LOAD_SETTLE_S="2",
               CAMERA_ACTIVE_SET="cam1 cam3 cam4", CAM_PW="campw", STREAM_PW="streampw", STREAM_USER="nl")
    served = _served()
    env.update(E2E_LOAD_PANEL_URL=served, E2E_LOAD_MJPEG_URL=f"{served}/interkom.mjpeg")
    env["E2E_LOAD_VIDEO_URL"] = f"{served}/none/{{cam}}"  # no camera page: never the machine's own :8896
    env.pop("E2E_PRODUCTION_LOAD", None)
    env.pop("E2E_LOAD_DISPLAY_CAMS", None)
    return env, probe_dir, cam, st, out


CALLER = r"""set -euo pipefail
. "$1"
. "$2"
CAMERA_NAME=cam1 CAMERA_IP=10.77.9.61
if ! e2e_production_load_start "$3" 127.0.0.9 127.0.0.8 "$4" 120; then echo "START-FAILED"; exit 1; fi
echo "SOURCE $CAMERA_NAME $CAMERA_IP"
"""


def _pid(path):
    return int(path.read_text().strip())


def _alive(pid):
    """Running. A killed process whose parent has not reaped it yet (state Z) has ended: kill -0 alone
    still finds it."""
    try:
        stat = Path(f"/proc/{pid}/stat").read_text()
    except (FileNotFoundError, ProcessLookupError):
        return False
    return stat.rsplit(")", 1)[1].split()[0] != "Z"


def _still_alive_after(pids, secs):
    """The pids that have not ended SECS after now. They write their summary on the SIGTERM, which takes
    longer than a fixed half second on a loaded runner (CI run 49752598393)."""
    end = time.monotonic() + secs
    while (left := [p for p in pids if _alive(p)]) and time.monotonic() < end:
        time.sleep(0.1)
    return left


def test_start_runs_every_generator_and_stop_ends_them(tmp_path):
    env, probe_dir, cam, st, out = _rig(tmp_path)
    r = _bash(CALLER, str(CAMSET), str(LIB), str(out), str(probe_dir), env=env)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "SOURCE cam1 10.77.9.61" in r.stdout, "the run's source camera identity must stay untouched"
    assert "cambox monitors on cam1 cam3 ('STRIH-SNV (interkom)')" in r.stdout, r.stdout
    assert "1 phone(s)" in r.stdout and "ok: the event load runs" in r.stdout, r.stdout
    pids = [_pid(cam / "e2e-load-display.pid"), _pid(st / "e2e-load-phones.pid"), _pid(st / "e2e-load-shading.pid")]
    assert all(_alive(p) for p in pids), pids
    log = (tmp_path / "ssh.log").read_text().split("\n")
    assert "ssh campw" in log and "ssh streampw" in log and "scp campw" in log, log
    assert (out / "e2e-load.state").read_text().splitlines() == [
        "cam cam1 10.77.9.61", "cam cam3 10.77.9.63", "stream 127.0.0.8"]
    stop = _bash('set -euo pipefail\n. "$1"\n. "$2"\ne2e_production_load_stop "$3"\ne2e_production_load_stop "$3"\necho DONE\n',
                 str(CAMSET), str(LIB), str(out), env=env)
    assert stop.returncode == 0 and stop.stdout.rstrip().endswith("DONE"), stop.stdout + stop.stderr
    assert _still_alive_after(pids, 15) == [], pids
    rep = (out / "e2e-load.txt").read_text()
    assert "cam1 monitor: 5s window" in rep and "shading: previews=" in rep and "phones: viewer 1" in rep, rep
    assert not (cam / "ndi-recv-probe").exists() and not (out / "e2e-load.state").exists()


# The stop signals the whole group, and `timeout` hands its own signal on: the program gets TERM twice. The second one
# must not start the rows again (main run 51813029234: phone=1 twice).
FAKE_PHONE = r"""#!/usr/bin/env bash
echo "$*" > "$PHONE_ARGS"
trap 'trap "" TERM; for k in 1 2 3; do echo "phone=$k pictures=90 skipped=0 reconnects=0"; done; exit 0' TERM
while true; do sleep 0.2; done
"""


def test_the_phone_program_takes_the_place_of_the_mjpeg_viewers_1656(tmp_path):
    env, probe_dir, cam, st, out = _rig(tmp_path)
    phone = tmp_path / "intercom-phone"
    phone.write_text(FAKE_PHONE)
    phone.chmod(0o755)
    env.update(E2E_LOAD_PHONE_BIN=str(phone), E2E_LOAD_PHONES="3", PHONE_ARGS=str(tmp_path / "args"),
               E2E_LOAD_MJPEG_URL="http://127.0.0.1:1/none")  # a hub that has no MJPEG any more
    r = _bash(CALLER, str(CAMSET), str(LIB), str(out), str(probe_dir), env=env)
    stop = _bash('set -euo pipefail\n. "$1"\n. "$2"\ne2e_production_load_stop "$3"\n', str(CAMSET), str(LIB), str(out), env=env)
    assert r.returncode == 0 and "3 phone(s) in the call of the hub" in r.stdout, r.stdout + r.stderr
    assert (tmp_path / "args").read_text().split() == ["--hub", "http://127.0.0.9:8790", "--phones", "3", "--seconds", "120"]
    assert stop.returncode == 0 and not (st / "e2e-load-phone").exists()
    rep = (out / "e2e-load.txt").read_text()
    assert [x.split()[0] for x in rep.splitlines() if x.startswith("phone=")] == ["phone=1", "phone=2", "phone=3"], rep


def test_a_monitor_receiver_that_never_connects_fails_the_start(tmp_path):
    env, probe_dir, cam, st, out = _rig(tmp_path, probe="#!/usr/bin/env bash\necho 'no NDI source found'\nexit 1\n")
    r = _bash(CALLER, str(CAMSET), str(LIB), str(out), str(probe_dir), env=env)
    try:
        assert r.returncode == 1 and "START-FAILED" in r.stdout, r.stdout + r.stderr
        assert "the event load is NOT running" in r.stderr, r.stderr
        assert "cam1 monitor: down display" in r.stdout, r.stdout
    finally:
        _bash('. "$1"\n. "$2"\ne2e_production_load_stop "$3"\n', str(CAMSET), str(LIB), str(out), env=env)


def test_a_missing_probe_binary_fails_before_touching_a_box(tmp_path):
    env, probe_dir, cam, st, out = _rig(tmp_path)
    (probe_dir / "ndi-recv-probe").unlink()
    r = _bash(CALLER, str(CAMSET), str(LIB), str(out), str(probe_dir), env=env)
    assert r.returncode == 1 and "no ndi-recv-probe" in r.stderr, r.stdout + r.stderr
    assert not (tmp_path / "ssh.log").exists()


def test_the_load_off_switch_is_a_loud_line_and_touches_nothing(tmp_path):
    env, probe_dir, cam, st, out = _rig(tmp_path)
    env["E2E_PRODUCTION_LOAD"] = "0"
    r = _bash(CALLER, str(CAMSET), str(LIB), str(out), str(probe_dir), env=env)
    assert r.returncode == 0 and "does NOT model the event load" in r.stdout, r.stdout + r.stderr
    assert not (tmp_path / "ssh.log").exists() and not (out / "e2e-load.state").exists()


def test_stop_without_a_start_is_a_no_op(tmp_path):
    r = _bash('set -euo pipefail\n. "$1"\ne2e_production_load_stop "$2"\ne2e_production_load_stop ""\necho DONE\n',
              str(LIB), str(tmp_path))
    assert r.returncode == 0 and r.stdout == "DONE\n", r.stdout + r.stderr


# --- a camera whose own monitor shows the intercom (issue 1651) ----------------------------------

class _Cam(http.server.BaseHTTPRequestHandler):
    """:8896/video.json of the cameras: cam3's own monitor receives, at 30 pictures a second when `runs`."""
    runs = True
    t0 = time.monotonic()

    def log_message(self, *a):
        pass

    def do_GET(self):
        own = self.path.endswith("cam3")
        frames = 1000 + (int((time.monotonic() - self.t0) * 30) if self.runs else 0)
        body = json.dumps({"display": {"state": "receiving" if own else "off",
                                       "frames_presented": frames if own else 0}}).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def _cam_pages(env, runs=True):
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), type("C", (_Cam,), {"runs": runs}))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    env["E2E_LOAD_VIDEO_URL"] = f"http://127.0.0.1:{srv.server_address[1]}/{{cam}}"


def _stop(env, out):
    return _bash('set -euo pipefail\n. "$1"\n. "$2"\ne2e_production_load_stop "$3"\n', str(CAMSET), str(LIB), str(out), env=env)


def test_a_camera_whose_own_monitor_receives_gets_no_second_receiver(tmp_path):
    env, probe_dir, cam, st, out = _rig(tmp_path)
    _cam_pages(env)
    r = _bash(CALLER, str(CAMSET), str(LIB), str(out), str(probe_dir), env=env)
    try:
        assert r.returncode == 0, r.stdout + r.stderr
        state = (out / "e2e-load.state").read_text().splitlines()
        assert [ln.split()[:3] for ln in state] == [
            ["own", "cam3", "10.77.9.63"], ["cam", "cam1", "10.77.9.61"], ["stream", "127.0.0.8"]], state
        assert "cam3 monitor: ok own" in r.stdout and "1 phone(s)" in r.stdout, r.stdout
    finally:
        _stop(env, out)
    rep = (out / "e2e-load.txt").read_text()
    own = next(ln for ln in rep.splitlines() if ln.startswith("cam3 monitor: its own"))
    assert 25 < float(own.split(" fps")[0].split()[-1]) < 35, own


def test_a_named_monitor_camera_keeps_its_own_receiver(tmp_path):
    env, probe_dir, cam, st, out = _rig(tmp_path)
    _cam_pages(env)
    env["E2E_LOAD_DISPLAY_CAMS"] = "cam3"
    r = _bash(CALLER, str(CAMSET), str(LIB), str(out), str(probe_dir), env=env)
    try:
        assert r.returncode == 0, r.stdout + r.stderr
        assert (out / "e2e-load.state").read_text().startswith("own cam3 ") and "2 phone(s)" in r.stdout, r.stdout
        assert not (cam / "ndi-recv-probe").exists()
    finally:
        _stop(env, out)


def test_an_own_monitor_that_stands_still_fails_the_start(tmp_path):
    env, probe_dir, cam, st, out = _rig(tmp_path)
    _cam_pages(env, runs=False)
    r = _bash(CALLER, str(CAMSET), str(LIB), str(out), str(probe_dir), env=env)
    _stop(env, out)
    assert r.returncode == 1 and "the event load is NOT running" in r.stderr, r.stdout + r.stderr
    assert "cam3 monitor: down own" in r.stdout, r.stdout


def test_an_unreadable_camera_page_is_said_and_keeps_the_receiver(tmp_path):
    env, probe_dir, cam, st, out = _rig(tmp_path)
    r = _bash(CALLER, str(CAMSET), str(LIB), str(out), str(probe_dir), env=env)
    _stop(env, out)
    assert r.returncode == 0 and "NOTE: cam1 does not say what its own monitor shows" in r.stdout, r.stdout + r.stderr


# --- the E2E wiring ------------------------------------------------------------------------------

def test_the_e2e_starts_the_load_before_startrecord_and_stops_it_after_the_window():
    s = E2E.read_text()
    assert s.count('. "$HERE/lib/e2e-production-load.sh"') == 1
    start = 'e2e_production_load_start "$OUTDIR" "$STRIH" "$STREAM" "$PROBE_BIN_DIR" "$((DURATION + 900))" || exit 1'
    assert s.count(start) == 1
    stop = 'e2e_production_load_stop "$OUTDIR"   # issue 1569'
    assert s.count(stop) == 1
    assert s.index('. "$HERE/lib/e2e-production-load.sh"') < s.index("\ncleanup() {")
    assert s.index(start) < s.index('echo "[5/8] StartRecord')
    assert s.index('genlock_session_continuity_mark stop') < s.index(stop)
    assert s.index('--action stop) \\') < s.index(stop)


def test_cleanup_stops_the_load_once():
    s = E2E.read_text()
    body = s[s.index("\ncleanup() {"):s.index("\ntrap cleanup EXIT HUP INT TERM")]
    assert body.count('e2e_production_load_stop "${OUTDIR:-}"') == 1


def test_the_pinned_probe_tools_carry_ndi_recv_probe():
    # issue 1599: capture_release_fetch refuses a release without one of these programs
    lib = (REPO / "scripts/lib/capture-release.sh").read_text()
    assert "ndi-recv-probe" in lib[lib.index("CAPTURE_PROBE_TOOLS="):].split('"')[1].split()


def test_the_e2e_takes_its_tools_from_the_pin_and_builds_nothing():
    # E2E 46789771750 attempt 2 (2.12.2026 04:02) aborted: its own build left out ndi-recv-probe
    s = E2E.read_text()
    assert not [ln for ln in s.splitlines() if ln.strip().startswith("cargo build")]
    block = s[s.index('echo "[1/8] the pinned capture release'):]
    block = block[:block.index("\nfi\n")]
    assert 'capture_release_fetch "$HERE/.." probe "$PROBE_BIN_DIR" || exit 1' in block
    assert 'capture_release_check_binary "$HERE/.." "$PROBE_BIN_DIR/vcapture" || exit 1' in block



def test_the_stream_box_loops_run_in_the_background_slice_1553():
    # issue 1553 (release E2E 48129274705, 8.12.2026): the phone/shading loops started on stream-snv at
    # 18:49:43.98Z under plain `nice -n 10` on any CPU, and 50 ms later stream-obs's Dante pump woke 14 ms
    # late (rebootstraps=1 missed=11, 14.7 ms of silence). A real phone is not on the stream box, so the
    # stand-in must never take CPU from it: it runs through the box's background runner (rig-background
    # slice, nice 19, ionice idle), never beside OBS's threads.
    r = _bash('set -euo pipefail\n. "$1"\nE2E_LOAD_RUNNER=background _e2e_load_start_text /tmp/x phones 60 bash /tmp/x/p.sh 3 60 http://h/m\n', str(LIB))
    assert r.returncode == 0, r.stderr
    text = r.stdout.replace("\\ ", " ")   # the inner command is %q-quoted
    assert "sudo -n /usr/local/sbin/obs-box-background-run timeout 120" in text, r.stdout
    assert "exec nice -n 10 timeout" not in text.split("else")[0], r.stdout
