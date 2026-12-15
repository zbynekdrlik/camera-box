"""Issue 1584, the checklist line after the lane review: the 16 remaining `$(obs_fleet_host X)` defaults resolve
through `obs_fleet_host_required`, so a fleet list without the row is NAMED and nothing dials an empty host.

`OBS_FLEET` replaces the whole table, so an override can lack a row. A bare `${X:-$(obs_fleet_host box)}` then
either hands an EMPTY address on (the `set -uo pipefail` watchdogs: an OBS-WS read of no host, a log read of
`""`) or kills the script with rc 1 and no message at all (the `set -euo pipefail` tools: the failing
substitution is the assignment's status). Each case runs the real script against an override WITHOUT the row
it needs (every address override scrubbed), with the box tools faked: ssh / sshpass / scp / curl log their argv
and fail, python3 logs any `obs_phase2.py` call (the OBS-WS client) and runs everything else.

  * a multi-box watchdog (obs-liveness, mv-fps) keeps watching: it SKIPs the box by name, never polls `""`;
  * a single-box watchdog (asio-starve, cadence, ndi-halving) refuses the pass by name (FATAL, rc 3), like a
    missing tool, and reads nothing;
  * a watchdog whose OBS read is one leg of its verdict (optical-chain, cg-bridge) reads that leg as UNKNOWN
    and never dials the OBS-WS of no host;
  * a one-shot tool stops with the helper's named error and a non-zero exit before it dials anything;
  * the relay deploy's live-broadcast guard (the same class, found by the lane review) never reads one box alone;
  * a row that is there with an EMPTY host is named as such ("row has no address"), never as a missing row.
"""
import os
import subprocess
import sys
from pathlib import Path

import pytest
# issue 1584: stream-snv's address is read from its fact (the SNV renumber), never typed here.
from snv_facts_1584 import STREAM_SNV  # noqa: E402

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
SCRIPTS = ROOT / "scripts"

ONLY_STRIH = "strih-snv|10.77.9.202|linux-genlock|always"
ONLY_STREAM = f"stream-snv|{STREAM_SNV}|linux-genlock|always"

# every env knob that could hand a script the address it should look up (or point it at a real box / file)
_SCRUB_PREFIXES = ("OBS_FLEET", "STRIH", "STREAM", "ASIO_STARVE_", "CADENCE_", "MV_FPS_", "NDI_HALVING_",
                   "OPTICAL_CHAIN_", "CG_BRIDGE_", "OBS_WATCHDOG_", "OBS_LIVENESS_", "BACKGROUND_BENCH_",
                   "VBAN_BENCH_", "AV_SOAK_", "AV_MATRIX_", "LIPSYNC_", "RIG_LEASE_", "RIG_BUSY_GATE_", "MC_",
                   "RDH_", "GITHUB_", "PAINTER_IP", "CAM2_HOST", "OBS_PASSWORD", "ZERO_LOSS_RESTART_GATE")

# a box tool that must never run: it logs its argv and fails
_DIAL = '#!/usr/bin/env bash\nprintf "%s %s\\n" "$(basename "$0")" "$*" >> "$DIAL_LOG"\nexit 1\n'
# python3: an obs_phase2.py call is an OBS-WS dial (logged, fails); anything else is the real interpreter
_PY = ('#!/usr/bin/env bash\nfor a in "$@"; do case "$a" in */obs_phase2.py) '
       'printf "python3 %%s\\n" "$*" >> "$DIAL_LOG"; exit 1 ;; esac; done\nexec %s "$@"\n' % sys.executable)


def _exe(path, body):
    path.write_text(body)
    path.chmod(0o755)
    return path


def _env(tmp_path, extra, fakes=None):
    b = tmp_path / "bin"
    b.mkdir()
    for tool in ("sshpass", "ssh", "scp", "curl"):
        _exe(b / tool, (fakes or {}).get(tool, _DIAL))
    _exe(b / "python3", _PY)
    e = {k: v for k, v in os.environ.items() if not k.startswith(_SCRUB_PREFIXES)}
    e["PATH"] = "%s:%s" % (b, os.environ["PATH"])
    e["DIAL_LOG"] = str(tmp_path / "dial.log")
    e["AIRULESET_NOTIFY"] = "/dev/null"
    e.update(extra)
    return e


def _run(tmp_path, argv, extra, fakes=None):
    return subprocess.run([str(a) for a in argv], capture_output=True, text=True, timeout=120,
                          env=_env(tmp_path, extra, fakes), cwd=str(ROOT))


def _dialed(tmp_path):
    log = tmp_path / "dial.log"
    return log.read_text() if log.exists() else ""


def _probe(tmp_path):
    """A watchdog's PROBE_CMD seam: logs `[<args>]` per call, prints nothing (an empty read)."""
    return _exe(tmp_path / "probe.sh", '#!/usr/bin/env bash\nprintf "[%s]\\n" "$*" >> "$PROBE_LOG"\nexit 0\n')


def _named(stderr, box, var=None):
    # obs_fleet_host_required's line: the box and (when the consumer has one) the override variable
    return ("no '%s' row" % box) in stderr and (var is None or var in stderr)


def _named_no_address(stderr, box, var):
    # the same line for a row that is there with an EMPTY host: it says so, never "no row"
    return ("'%s' row has no address" % box) in stderr and ("no '%s' row" % box) not in stderr and var in stderr


# --- the multi-box watchdogs: SKIP the box by name ----------------------------------------------------------------

def _liveness(tmp_path, fleet):
    probe = _exe(tmp_path / "liveness_probe.py",
                 "import os, sys\nargs = sys.argv[1:]\n"
                 "open(os.environ['DIAL_LOG'], 'a').write('probe %s\\n' % ' '.join(args))\n"
                 "for i, a in enumerate(args):\n"
                 "    if a == '--box':\n"
                 "        print('HEALTHY %s: stub' % args[i + 1].split('=', 1)[0])\n")
    return _run(tmp_path, ["bash", SCRIPTS / "obs-liveness-watchdog.sh", "--dry-run"],
                {"OBS_FLEET": fleet, "OBS_LIVENESS_PROBE": str(probe),
                 "OBS_WATCHDOG_STATE_FILE": str(tmp_path / "liveness.state")})


def test_obs_liveness_skips_a_box_whose_row_has_no_address_by_name(tmp_path):
    # the row is there with an EMPTY host: the old default handed it to the probe as `strih-snv=:30`
    fleet = "strih-snv||linux-genlock|always\n%s\nresolume-snv|resolume.lan|windows-genlock|retired" % ONLY_STREAM
    r = _liveness(tmp_path, fleet)
    assert r.returncode == 0, r.stderr  # a watchdog keeps watching
    polled = [ln for ln in _dialed(tmp_path).splitlines() if ln.startswith("probe ")]
    assert polled and all("=:" not in ln for ln in polled), polled
    assert f"stream-snv={STREAM_SNV}:30" in polled[0], polled
    assert _named_no_address(r.stderr, "strih-snv", "STRIH_HOST") and "SKIP" in r.stderr, r.stderr


def test_obs_liveness_names_a_missing_row_and_its_override(tmp_path):
    r = _liveness(tmp_path, "%s\nresolume-snv|resolume.lan|windows-genlock|retired" % ONLY_STREAM)
    assert r.returncode == 0, r.stderr
    assert "=:" not in _dialed(tmp_path)
    assert _named(r.stderr, "strih-snv", "STRIH_HOST"), r.stderr
    # no box left to poll: said so by name, the probe is not run with an empty --box list (its argparse
    # refusal used to read as a "probe/binary failure")
    assert "no box with an address" in r.stderr and "probe/binary failure" not in r.stderr, r.stderr
    assert not [ln for ln in _dialed(tmp_path).splitlines() if ln.startswith("probe ")], _dialed(tmp_path)


def test_mv_fps_skips_a_box_without_an_address_by_name(tmp_path):
    r = _run(tmp_path, ["bash", SCRIPTS / "mv-fps-alert-watchdog.sh", "--dry-run"],
             {"OBS_FLEET": ONLY_STREAM, "MV_FPS_PROBE_CMD": str(_probe(tmp_path)),
              "PROBE_LOG": str(tmp_path / "probe.log"), "MV_FPS_ALERT_STATE_FILE": str(tmp_path / "s"),
              "MV_FPS_NETREACH_STATE_FILE": str(tmp_path / "netreach")})
    assert r.returncode == 0, r.stderr
    assert not (tmp_path / "probe.log").exists(), "an OBS log was read off no host"
    assert _named(r.stderr, "strih-snv", "MV_FPS_BOXES") and "SKIP" in r.stderr, r.stderr


# --- the single-box watchdogs: refuse the pass by name ------------------------------------------------------------

@pytest.mark.parametrize("script, fleet, box, var, seam", [
    ("asio-starve-alert-watchdog.sh", ONLY_STRIH, "stream-snv", "ASIO_STARVE_BOX", "ASIO_STARVE"),
    ("cadence-alert-watchdog.sh", ONLY_STREAM, "strih-snv", "CADENCE_BOX", "CADENCE"),
    ("ndi-halving-watchdog.sh", ONLY_STRIH, "stream-snv", "NDI_HALVING_RECEIVER", "NDI_HALVING"),
])
def test_a_single_box_watchdog_refuses_a_pass_with_no_box_address(tmp_path, script, fleet, box, var, seam):
    state = "%s_STATE_FILE" % seam if seam == "NDI_HALVING" else "%s_ALERT_STATE_FILE" % seam
    r = _run(tmp_path, ["bash", SCRIPTS / script, "--dry-run"],
             {"OBS_FLEET": fleet, "%s_PROBE_CMD" % seam: str(_probe(tmp_path)), "PROBE_LOG": str(tmp_path / "probe.log"),
              state: str(tmp_path / "s"), "%s_NETREACH_STATE_FILE" % seam: str(tmp_path / "netreach")})
    assert r.returncode == 3, (r.returncode, r.stderr)
    assert "FATAL" in r.stderr and _named(r.stderr, box, var), r.stderr
    assert not (tmp_path / "probe.log").exists(), "the box log was read off no host: %s" % (tmp_path / "probe.log").read_text()
    assert _dialed(tmp_path) == ""


# --- an OBS-WS leg of a verdict reads UNKNOWN, never dials no host -------------------------------------------------

# cam2 answers the painter probe: a painter EXPECTED (pidfile + enabled unit) but DEAD
_DEAD_PAINTER = ('#!/usr/bin/env bash\nprintf "%s %s\\n" "$(basename "$0")" "$*" >> "$DIAL_LOG"\n'
                 'printf "PID_PRESENT|1\\nPID_ALIVE|0\\nSVC_ENABLED|1\\nSVC_ACTIVE|0\\n"\n')


def test_optical_chain_reads_no_strih_without_its_row(tmp_path):
    r = _run(tmp_path, ["bash", SCRIPTS / "optical-chain-alert-watchdog.sh", "--dry-run"],
             {"OBS_FLEET": ONLY_STREAM, "PAINTER_IP": "192.0.2.62",
              "OPTICAL_CHAIN_ALERT_STATE_FILE": str(tmp_path / "s"),
              "CAMERA_BOX_RIG_HEARTBEAT": str(tmp_path / "no-heartbeat")},
             fakes={"sshpass": _DEAD_PAINTER})
    assert r.returncode == 0, r.stderr
    assert "obs_phase2.py" not in _dialed(tmp_path), _dialed(tmp_path)
    assert _named(r.stderr, "strih-snv", "STRIH"), r.stderr
    # the unread optical leg is UNKNOWN, so a dead painter still counts as the incident -- never the
    # optical-OK veto that would suppress the page
    assert "optical=UNKNOWN" in r.stderr and "verdict=alert:PAINTER-DEAD" in r.stderr, r.stderr
    assert "optical-ok" not in r.stderr, r.stderr


def test_cg_bridge_reads_no_strih_without_its_row(tmp_path):
    r = _run(tmp_path, ["bash", SCRIPTS / "cg-bridge-alert-watchdog.sh", "--dry-run"],
             {"OBS_FLEET": ONLY_STREAM, "CG_BRIDGE_ALERT_STATE_FILE": str(tmp_path / "s")})
    assert r.returncode == 0, r.stderr
    assert "obs_phase2.py" not in _dialed(tmp_path), _dialed(tmp_path)
    assert _named(r.stderr, "strih-snv", "STRIH") and "unknown" in r.stderr, r.stderr


# --- the one-shot tools: a named error and a non-zero exit before anything is dialled -----------------------------

_BOTH = [(ONLY_STREAM, "strih-snv", "STRIH_HOST"), (ONLY_STRIH, "stream-snv", "STREAM_HOST")]


@pytest.mark.parametrize("argv", [["rig-dev-handover-check.sh"], ["rig-busy-gate.sh"], ["av-soak.sh", "--plan"],
                                  ["av-restart-matrix.sh", "--plan"], ["vban-receiver-bench.sh", "--plan"]])
@pytest.mark.parametrize("fleet, box, var", _BOTH)
def test_a_two_box_tool_stops_by_name_without_a_row(tmp_path, argv, fleet, box, var):
    lease = tmp_path / "lease"
    r = _run(tmp_path, ["bash", SCRIPTS / argv[0], *argv[1:]], {"OBS_FLEET": fleet, "RIG_LEASE_DIR": str(lease)})
    assert r.returncode != 0, r.stdout
    assert _named(r.stderr, box, var), r.stderr
    assert _dialed(tmp_path) == "", _dialed(tmp_path)
    assert not lease.exists(), "the rig lease was taken before the address check"


@pytest.mark.parametrize("argv, fleet, box, var", [
    (["background-load-bench.sh", "--plan"], ONLY_STRIH, "stream-snv", "STREAM_HOST"),
    (["measurement-chain-latency.sh"], ONLY_STRIH, "stream-snv", "STREAM_HOST"),
])
def test_a_stream_reading_tool_stops_by_name_without_the_stream_row(tmp_path, argv, fleet, box, var):
    r = _run(tmp_path, ["bash", SCRIPTS / argv[0], *argv[1:]], {"OBS_FLEET": fleet})
    assert r.returncode != 0, r.stdout
    assert _named(r.stderr, box, var), r.stderr
    assert _dialed(tmp_path) == "", _dialed(tmp_path)


def test_lipsync_start_stops_by_name_before_cam2_is_touched(tmp_path):
    media = tmp_path / "asset.mp4"
    media.write_bytes(b"not a real asset")
    r = _run(tmp_path, ["bash", SCRIPTS / "lipsync-test-mode.sh", "start", media],
             {"OBS_FLEET": ONLY_STRIH, "PAINTER_IP": "192.0.2.62", "CAM_PW": "x"})
    assert r.returncode != 0, r.stdout
    assert _named(r.stderr, "stream-snv", "STREAM"), r.stderr
    assert _dialed(tmp_path) == "", "cam2 or the stream box was dialled: " + _dialed(tmp_path)


@pytest.mark.parametrize("fleet, box", [(ONLY_STREAM, "strih-snv"), (ONLY_STRIH, "stream-snv")])
def test_the_e2e_stops_by_name_without_a_program_box_row(tmp_path, fleet, box):
    r = _run(tmp_path, ["bash", SCRIPTS / "recording-e2e.sh"], {"OBS_FLEET": fleet})
    assert r.returncode == 2, (r.returncode, r.stderr[-2000:])
    assert _named(r.stderr, box) and "recording-e2e.sh" in r.stderr, r.stderr[-2000:]
    assert _dialed(tmp_path) == "", _dialed(tmp_path)


# --- the same class outside the 16 (lane review): the relay deploy's live-broadcast guard ---------------------

@pytest.mark.parametrize("fleet, box, var", _BOTH)
def test_the_relay_deploy_guard_never_reads_one_box_without_the_other_row(tmp_path, fleet, box, var):
    # No --box: the guard's strih/stream are the SNV fleet pair. The old pair lookup ran both substitutions in
    # ONE assignment (its status = the last one's), so a missing strih row left STRIH_HOST "" and the guard
    # read the stream box alone (fail-open) and deployed; a missing stream row died with rc 1 and no message.
    sys.path.insert(0, str(HERE))
    import test_bkshading_deploy_relay_808 as relay  # noqa: E402  (its fake box + fake idle obs_phase2.py)
    fake_bin = tmp_path / "bkshading-relay"
    fake_bin.write_bytes(b"RELAYBINARYCONTENT")
    args = ["--host", "192.0.2.61", "--binary", str(fake_bin)]
    env, log = relay._rig_env(str(tmp_path), relay._local_sha(str(fake_bin)))
    env.update(relay.pin_for_args(args))
    env["OBS_FLEET"] = fleet
    r = _run(tmp_path, ["bash", SCRIPTS / "bkshading-deploy-relay.sh", *args], env)
    assert r.returncode != 0, r.stdout + r.stderr
    assert _named(r.stderr, box, var), r.stderr
    calls = open(log).read() if os.path.exists(log) else ""
    assert "remount,rw" not in calls and "SCP" not in calls, "the box was touched: " + calls
