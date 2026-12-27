"""Issue 1592 / 1567: the one reader of a camera's `:8896/video.json` and of the camera roster (dev1 watchdogs)."""
import importlib.util
import json
import subprocess
import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
READER = SCRIPTS / "capture_loss_decision.py"


def _sample(**over):
    doc = {"schema": 1, "node": "cam4", "run_id": "b0a1:100", "capture_lost": 0, "capture_dropped": 0,
           "capture_corrupted": 0, "capture_frames": 900, "capture_window_at": "2026-12-12T17:05:00Z",
           "run_start": "2026-12-12T17:00:00Z", "read_at": "2026-12-12T17:05:02Z", **over}
    r = subprocess.run([sys.executable, str(READER), "sample", "--cam", "cam4"], input=json.dumps(doc),
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    return dict(line.split("=", 1) for line in r.stdout.splitlines())


def test_a_good_page_gives_the_counter_and_the_time_it_moved():
    s = _sample()
    assert (s["state"], s["run"], s["frames"], s["epoch"]) == ("OK", "b0a1:100", "900", "1797095100"), s


def test_the_first_minute_of_a_start_another_node_and_a_bad_run_id_are_not_counted():
    assert _sample(read_at="2026-12-12T17:00:30Z")["state"] == "SETTLING"
    assert _sample(capture_window_at=None)["state"] == "NO_WINDOW"
    for bad in ({"node": "cam1"}, {"schema": 2}, {"run_id": "a\nframes=0"}, {"run_id": 5}, {"capture_lost": None}):
        assert _sample(**bad)["state"] == "INVALID", bad


def test_the_roster_is_every_layout_camera_of_both_venues_at_its_dev1_address():
    r = subprocess.run([sys.executable, str(READER), "roster"], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    spec = importlib.util.spec_from_file_location("dantesync_fleet_1592", SCRIPTS / "dantesync_fleet.py")
    dsf = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(dsf)
    want = ["|".join(row.split("|")[:2]) for row in dsf.camera_rows()]
    assert want and r.stdout.split() == want, (r.stdout, want)
