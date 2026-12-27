"""Issue 1553 (the 8.12.2026 audit): `avsync-lineup-alert-watchdog` and `genlock-lock-alert-watchdog`
sat in systemd state `failed (Result: timeout)` since 16:46/16:47. A oneshot pass killed by
TimeoutStartSec is a failed unit AND a pass with no verdict (a real fault in that pass is never paged).

Root cause in the code: each pass is a serial loop over boxes/venues whose worst case is LONGER than its
unit's TimeoutStartSec. The rosters grew (issue 1441 added the PP boxes as traveling rows to genlock-lock
and the PP venue to avsync-lineup) while the ceilings stayed sized for the old SNV-only roster, and a
few calls had no bound at all (the dev2 heartbeat ssh past its connect, the airuleset notify, the
stream-status OBS-WS read up to 10 s connect + 60 s op). So a slow or half-up box (a PP box off its
link, a hung :8899 / OBS-WS) made systemd kill the pass.

The fix this file pins: every external call of a pass is bounded by a named default, and each unit's
TimeoutStartSec covers the pass's computed worst case over its CURRENT roster -- a slow box is a bounded
SKIP / UNKNOWN read, never a killed unit; a real fault still pages.
"""
import json
import os
import pathlib
import re
import socket
import subprocess
import time

REPO = pathlib.Path(__file__).resolve().parents[2]
SCRIPTS = REPO / "scripts"
SYSTEMD = REPO / "systemd"
GENLOCK = SCRIPTS / "genlock-lock-alert-watchdog.sh"
LINEUP = SCRIPTS / "avsync-lineup-alert-watchdog.sh"
FLEET = SCRIPTS / "lib" / "obs-fleet.sh"
PRODUCTION = SCRIPTS / "lib" / "avsync-production.sh"


def _default(path, var):
    m = re.search(r"\$\{" + re.escape(var) + r":-(\d+)\}", path.read_text())
    assert m, f"{path.name}: no numeric default for {var}"
    return int(m.group(1))


def _unit_timeout(unit):
    m = re.search(r"^TimeoutStartSec=(\d+)$", (SYSTEMD / unit).read_text(), re.M)
    assert m, unit
    return int(m.group(1))


def _bash(script, *args):
    r = subprocess.run(["bash", "-c", script, "harness", *args], capture_output=True, text=True, timeout=60,
                       env=dict(os.environ, OBS_FLEET_HOME=""))
    assert r.returncode == 0, r.stderr
    return r.stdout


def _home_cost(home_check, identity=False):
    if home_check != "traveling":
        return 0
    cost = _default(FLEET, "OBS_FLEET_RESOLVE_TIMEOUT") + _default(FLEET, "OBS_FLEET_STATUS_TIMEOUT")
    if identity:
        cost += _default(FLEET, "OBS_FLEET_IDENTITY_TIMEOUT")
    return cost


# --- genlock-lock ------------------------------------------------------------------------------------------

def _genlock_worst_case():
    roster = _bash('. "$1"; for p in $(obs_fleet_boxes genlock-lock); do b="${p%%|*}"; '
                   'echo "$b $(obs_fleet_home_check "$b")"; done', str(FLEET)).split("\n")
    rows = [r.split() for r in roster if r.strip()]
    assert len(rows) >= 4, rows  # strih-snv stream-snv strih-pp stream-pp (issue 1647: resolume-snv has no OBS)
    per_box = (_default(GENLOCK, "GENLOCK_LOCK_CURL_TIMEOUT") + _default(GENLOCK, "GENLOCK_LOCK_DECIDE_TIMEOUT")
               + _default(GENLOCK, "GENLOCK_LOCK_NOTIFY_TIMEOUT"))
    return sum(_home_cost(check) + per_box for _, check in rows)


def test_genlock_lock_unit_ceiling_covers_the_worst_pass_over_the_current_roster():
    worst = _genlock_worst_case()
    ceiling = _unit_timeout("genlock-lock-alert-watchdog.service")
    assert worst < ceiling, (worst, ceiling)
    assert f"= {worst} s" in (SYSTEMD / "genlock-lock-alert-watchdog.service").read_text(), \
        "the unit comment must state the computed worst case"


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


# --- avsync-lineup -----------------------------------------------------------------------------------------

def _lineup_worst_case():
    rows = _bash('p="$1"; set --; . "$p"; for v in $(avsync_watchdog_venues dev2); do b="$(avsync_venue_box "$v")"; '
                 'echo "$v $(obs_fleet_home_check "$b") $AVSYNC_RIG_MODE_VENUE"; done', str(LINEUP)).split("\n")
    rows = [r.split() for r in rows if r.strip()]
    assert {r[0] for r in rows} >= {"snv", "pp"}, rows
    per_venue = (_default(LINEUP, "AVSYNC_LINEUP_SSH_TIMEOUT") + _default(LINEUP, "AVSYNC_LINEUP_OBS_WS_TIMEOUT")
                 + 2 * _default(LINEUP, "AVSYNC_LINEUP_DECIDE_TIMEOUT")
                 + 2 * _default(LINEUP, "AVSYNC_LINEUP_NOTIFY_TIMEOUT"))
    rig = _default(PRODUCTION, "RIG_MODE_PROBE_TIMEOUT")
    return sum(_home_cost(check, identity=True) + per_venue + (rig if venue == rigv else 0)
               for venue, check, rigv in rows)


def test_avsync_lineup_unit_ceiling_covers_the_worst_pass_over_every_venue():
    worst = _lineup_worst_case()
    ceiling = _unit_timeout("avsync-lineup-alert-watchdog.service")
    assert worst < ceiling, (worst, ceiling)
    assert f"= {worst} s" in (SYSTEMD / "avsync-lineup-alert-watchdog.service").read_text(), \
        "the unit comment must state the computed worst case"


def test_avsync_lineup_bounds_its_ssh_obsws_decider_and_notify_calls():
    s = LINEUP.read_text()
    assert 'AVSYNC_HEARTBEAT_SSH_TIMEOUT="$SSH_TIMEOUT" avsync_heartbeat_probe' in s
    assert 'timeout "$OBS_WS_TIMEOUT" python3 "$OBS_PHASE2"' in s
    assert s.count('timeout "$DECIDE_TIMEOUT" python3 "$LINEUP_DECIDER"') == 3  # liveness, offset, preflight
    assert s.count('timeout "$NOTIFY_TIMEOUT" python3 "$NOTIFY" notify') == 2  # fire_notify, fire_offset_notify


def _exe(path, text):
    path.write_text(text)
    path.chmod(0o755)
    return path


def test_avsync_lineup_a_hung_heartbeat_ssh_and_obsws_read_end_the_pass_in_bound(tmp_path):
    stub = tmp_path / "stub"
    stub.mkdir()
    home = tmp_path / "home"
    home.mkdir()
    page = socket.create_server(("127.0.0.1", 0))   # dev2's page connects and never answers
    _exe(stub / "ssh", "#!/bin/sh\nexec sleep 60\n")        # so does cam2
    # the cam2 rig-mode read: the real sshpass runs `timeout N ssh ...`, the ssh hangs
    _exe(stub / "sshpass", '#!/bin/sh\nshift 2\nexec "$@"\n')
    obs = _exe(tmp_path / "obs_phase2.py", "import time\ntime.sleep(60)\n")
    notify = _exe(tmp_path / "notify.py", "import sys\n")
    env = {
        "PATH": f"{stub}:/usr/bin:/bin", "HOME": str(home), "AVSYNC_HEARTBEAT_HOST": "dev2",
        "AVSYNC_STATUS_URL": f"http://127.0.0.1:{page.getsockname()[1]}",
        "OBS_FLEET_HOME": "stream-snv", "AIRULESET_NOTIFY": str(notify),
        "AVSYNC_LINEUP_STATE_FILE": str(tmp_path / "state"), "AVSYNC_LINEUP_OBS_PHASE2": str(obs),
        "AVSYNC_OBS_PHASE2": str(obs), "AVSYNC_LINEUP_SYSTEMCTL": "/bin/true",
        "AVSYNC_LINEUP_SSH_TIMEOUT": "2", "AVSYNC_LINEUP_OBS_WS_TIMEOUT": "2", "RIG_MODE_PROBE_TIMEOUT": "2",
    }
    t0 = time.monotonic()
    r = subprocess.run(["bash", str(LINEUP)], capture_output=True, text=True, timeout=45, env=env)
    took = time.monotonic() - t0
    assert r.returncode == 0 and "pass end" in r.stderr, r.stderr
    assert "snv: stream_active=null" in r.stderr, r.stderr  # an unread stream state, never a false page
    assert took < 20, (took, r.stderr)
