"""Issue 1553: a pass of `genlock-lock-alert-watchdog` stays bounded: its notify and its decider run under a named
timeout, so a hung call is a skipped read and never a pass that nobody ends. (Its timer is gone, issue 1642; the
handover check still runs the script.)"""
import json
import os
import pathlib
import subprocess
import time

REPO = pathlib.Path(__file__).resolve().parents[2]
SCRIPTS = REPO / "scripts"
SYSTEMD = REPO / "systemd"
GENLOCK = SCRIPTS / "genlock-lock-alert-watchdog.sh"
FLEET = SCRIPTS / "lib" / "obs-fleet.sh"
PRODUCTION = SCRIPTS / "lib" / "avsync-production.sh"


def test_genlock_lock_bounds_its_notify_and_decide_calls():
    s = GENLOCK.read_text()
    assert 'timeout "$NOTIFY_TIMEOUT" python3 "$NOTIFY" notify' in s
    assert 'timeout "$DECIDE_TIMEOUT" python3 "$DECIDE" analyze' in s


def test_genlock_lock_a_hung_notify_never_outlives_its_bound(tmp_path):
    body = {"obs_version": "32.1.2", "genlock_lock": {"state": "UNLOCKED", "reason": "clock", "n_inputs": 7,
                                                      "n_locked": 0, "source": "log"}}
    (tmp_path / "unlocked.json").write_text(json.dumps(body))
    fetch = tmp_path / "fetch.sh"
    fetch.write_text(f"#!/bin/sh\ncat '{tmp_path / 'unlocked.json'}'\n")
    fetch.chmod(0o755)
    notify = tmp_path / "notify.py"
    notify.write_text(f"import time\nopen({str(tmp_path / 'notified')!r}, 'w').write('x')\ntime.sleep(60)\n")
    env = dict(os.environ, GENLOCK_LOCK_FETCH_CMD=str(fetch), GENLOCK_LOCK_BOXES="strih-snv|192.0.2.1",
               GENLOCK_LOCK_CONFIRM_THRESHOLD="1", GENLOCK_LOCK_ALERT_STATE_FILE=str(tmp_path / "state"),
               AIRULESET_NOTIFY=str(notify), GENLOCK_LOCK_NOTIFY_TIMEOUT="2")
    t0 = time.monotonic()
    r = subprocess.run(["bash", str(GENLOCK)], capture_output=True, text=True, timeout=45, env=env)
    took = time.monotonic() - t0
    assert (tmp_path / "notified").exists(), r.stderr  # the real page was attempted
    assert r.returncode == 0 and "pass end" in r.stderr, r.stderr
    assert took < 15, (took, r.stderr)
