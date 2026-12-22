"""issue 1580 (review round 1): the camera-box gate in the line, run for real against a held temp lease.

- While it waits on a live holder it beats ONE camera-box ticket (priority, its declared hold and
  reason) and removes it on every exit, so a gate that gave up never keeps the peers out.
- A declared release is an UPPER bound: a holder may free the rig earlier. So the gate waits its
  budget while the release lies within budget + RIG_LEASE_FAILFAST_SLACK_SECS (default 900 s), and
  fails fast (exit 44) only beyond that. With the old rolling release a gate that met restreamer
  after minute 32 still got the rig; a strict "remaining > budget" rule on an honest 75-min hold would
  fail every gate arriving before minute 45.

The gate never reaches OBS here: the lease stays held until its wait budget is spent.
"""
from __future__ import annotations

import json
import os
import pathlib
import subprocess
import sys
from datetime import datetime, timedelta, timezone

ROOT = pathlib.Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import rig_live_1599  # noqa: E402
rig_live_1599.on_path()
import rig_lease_queue as rlq  # noqa: E402
import rig_lease_state as rls  # noqa: E402

GATE = SCRIPTS / "rig-busy-gate.sh"


def _seed_holder(lease: pathlib.Path, release_in_s: int) -> None:
    lease.mkdir()
    now = datetime.now(timezone.utc).replace(microsecond=0)
    (lease / "holder.json").write_text(json.dumps({
        "repo": "zbynekdrlik/restreamer", "run_id": "999", "run_url": "https://r", "job": "e2e-obs-youtube-test",
        "acquired_at": rls.format_ts(now - timedelta(seconds=60)),
        "expected_release_at": rls.format_ts(now + timedelta(seconds=release_in_s)),
        "declared_hold_s": 60 + release_in_s}))
    (lease / "heartbeat").write_text("")


def _run_gate(tmp_path: pathlib.Path, release_in_s: int, **env_over):
    lease = tmp_path / "rig-lease"
    _seed_holder(lease, release_in_s)
    captured = tmp_path / "captured"
    captured.mkdir()
    status = tmp_path / "status.sh"
    # called by rig_lease_is_stale on every lease poll: keep the foreign holder fresh and copy the line
    status.write_text(
        "#!/usr/bin/env bash\nset -euo pipefail\n"
        f"touch '{lease}/heartbeat'\n"
        f"q='{rlq.queue_path(str(lease))}'\n"
        f"if [ -f \"$q\" ]; then cp \"$q\" '{captured}'/ticket-$(date +%s%N).json; fi\n"
        "printf 'in_progress\\n'\n")
    status.chmod(0o755)
    env = dict(os.environ, RIG_LEASE_DIR=str(lease), RIG_BUSY_GATE_SLEEP_SECS="1", RIG_BUSY_GATE_ITERATIONS="3",
               RIG_LEASE_MAX_WAIT_SECS="3", RIG_LEASE_REPO="zbynekdrlik/camera-box", RIG_LEASE_RUN_ID="run-q",
               RIG_LEASE_RUN_URL="https://c", RIG_LEASE_JOB="full-path", RIG_LEASE_HOLD_SECS="5400",
               RIG_LEASE_REASON="camera-box full-path E2E, test run", RIG_LEASE_RUN_STATUS_CMD=str(status),
               OBS_PHASE2_PY=str(tmp_path / "never-called.py"), HOME=str(tmp_path),
               YOUTUBE_LEG_MARKER=str(tmp_path / "no-marker.json"))
    env.pop("GITHUB_STEP_SUMMARY", None)
    env.update(env_over)
    r = subprocess.run(["bash", str(GATE)], capture_output=True, text=True, env=env, timeout=90)
    tickets = [json.loads(p.read_text()) for p in sorted(captured.iterdir())]
    return r, lease, tickets


def test_a_gate_waiting_on_a_holder_beats_its_ticket_and_leaves_the_line_on_exit(tmp_path):
    r, lease, tickets = _run_gate(tmp_path, release_in_s=600)
    out = r.stdout + r.stderr
    assert r.returncode == 44, out
    assert "-- waiting..." in out, "a release within budget + slack is waited for, not failed fast"
    assert tickets, "the ticket must exist while the gate waits"
    [head] = [t for t in tickets[-1]["tickets"] if t["run_id"] == "run-q"]
    assert head["repo"] == "zbynekdrlik/camera-box" and head["priority"] is True
    assert head["reason"] == "camera-box full-path E2E, test run" and head["max_hold_s"] == 5400
    assert not os.path.exists(rlq.queue_path(str(lease))), "the gate removes its own ticket on exit"
    assert json.loads((lease / "holder.json").read_text())["run_id"] == "999", "the holder is untouched"


def test_a_release_far_past_budget_and_slack_fails_fast_without_a_ticket(tmp_path):
    r, lease, tickets = _run_gate(tmp_path, release_in_s=2400)
    out = r.stdout + r.stderr
    assert r.returncode == 44, out
    assert "Failing FAST" in out and "-- waiting..." not in out, out
    assert tickets == []
    assert not os.path.exists(rlq.queue_path(str(lease)))


def test_the_slack_is_a_knob(tmp_path):
    r, _lease, _tickets = _run_gate(tmp_path, release_in_s=600, RIG_LEASE_FAILFAST_SLACK_SECS="0")
    out = r.stdout + r.stderr
    assert r.returncode == 44 and "Failing FAST" in out and "-- waiting..." not in out, out



def test_a_leading_zero_slack_is_read_in_base_ten(tmp_path):
    """`$(( 3 + 0900 ))` is an octal error in bash: the fail-fast test read false and the gate always
    waited its whole budget."""
    r, _lease, _tickets = _run_gate(tmp_path, release_in_s=2400, RIG_LEASE_FAILFAST_SLACK_SECS="0900")
    out = r.stdout + r.stderr
    assert r.returncode == 44 and "Failing FAST" in out and "-- waiting..." not in out, out
    assert "value too great" not in out



def test_leading_zero_wait_knobs_never_skip_the_lease_wait(tmp_path):
    """review round 2 (older than issue 1580, the same trap): "08" is an octal error in `$(( ))`, and
    inside the wait function that abandoned it -- the gate went on to the OBS read without the lease."""
    r, _lease, tickets = _run_gate(tmp_path, release_in_s=600, RIG_LEASE_MAX_WAIT_SECS="08",
                                   RIG_BUSY_GATE_SLEEP_SECS="01", RIG_BUSY_GATE_ITERATIONS="03")
    out = r.stdout + r.stderr
    assert r.returncode == 44 and "-- waiting..." in out and "still held" in out, out
    assert "value too great" not in out and "never-called.py" not in out
    assert tickets, "the gate waited in the line"
