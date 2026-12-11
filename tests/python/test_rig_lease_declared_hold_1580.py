"""issue 1580 (owner 7.12.2026): a holder that declares its hold keeps an honest release time.

`expected_release_at` = acquired_at + the declared hold, never slid by a heartbeat: the camera-box gate
declares `RIG_LEASE_HOLD_SECS` (the full-path E2E 5400 s, its green release runs held 79-84 min) with a
reason, at each acquire attempt. A holder that declares nothing (av-soak, ro-units-apply) keeps the
issue-1383 rolling look-ahead.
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
LIB = SCRIPTS / "lib" / "rig-lease.sh"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import rig_lease_refresh as rlr  # noqa: E402
import rig_lease_state as rls  # noqa: E402

NOW = datetime(2026, 12, 9, 22, 0, 0, tzinfo=timezone.utc)


def _seed(lease, **extra):
    lease.mkdir()
    holder = {"repo": "zbynekdrlik/camera-box", "run_id": "48347048357", "run_url": "https://x",
              "job": "full-path", "acquired_at": rls.format_ts(NOW - timedelta(seconds=5000)),
              "expected_release_at": rls.format_ts(NOW + timedelta(seconds=400))}
    holder.update(extra)
    (lease / "holder.json").write_text(json.dumps(holder))
    (lease / "heartbeat").write_text("")
    os.utime(lease / "heartbeat", (0, 0))
    return holder


def _holder(lease):
    return json.loads((lease / "holder.json").read_text())


def test_a_declared_holder_is_beaten_but_its_release_never_moves(tmp_path):
    lease = tmp_path / "rig-lease"
    seeded = _seed(lease, declared_hold_s=5400)
    rc, status = rlr.refresh(str(lease), "zbynekdrlik/camera-box", "48347048357", 900, 6900, now=NOW)
    assert rc == rlr.RC_REFRESHED, status
    assert _holder(lease)["expected_release_at"] == seeded["expected_release_at"]
    assert status == "refreshed expected_release_at=" + seeded["expected_release_at"]
    assert os.stat(lease / "heartbeat").st_mtime > 0


def test_a_declared_holder_past_its_hold_stays_overdue_while_it_lives(tmp_path):
    lease = tmp_path / "rig-lease"
    seeded = _seed(lease, declared_hold_s=4600, expected_release_at=rls.format_ts(NOW - timedelta(seconds=400)))
    rc, _ = rlr.refresh(str(lease), "zbynekdrlik/camera-box", "48347048357", 900, 6900, now=NOW)
    assert rc == rlr.RC_REFRESHED
    assert _holder(lease)["expected_release_at"] == seeded["expected_release_at"], "never slid forward"


def test_a_holder_that_declares_nothing_keeps_the_rolling_look_ahead(tmp_path):
    lease = tmp_path / "rig-lease"
    _seed(lease)
    rc, _ = rlr.refresh(str(lease), "zbynekdrlik/camera-box", "48347048357", 900, 6900, now=NOW)
    assert rc == rlr.RC_REFRESHED
    assert _holder(lease)["expected_release_at"] == rls.format_ts(NOW + timedelta(seconds=900))


def test_a_garbage_declaration_is_no_declaration(tmp_path):
    for i, bad in enumerate(("5400", True, 0, -5, None)):
        lease = tmp_path / f"rig-lease-{i}"
        _seed(lease, declared_hold_s=bad)
        rlr.refresh(str(lease), "zbynekdrlik/camera-box", "48347048357", 900, 6900, now=NOW)
        assert _holder(lease)["expected_release_at"] == rls.format_ts(NOW + timedelta(seconds=900)), bad


def test_set_hold_writes_the_new_release_through_the_safe_writer(tmp_path):
    lease = tmp_path / "rig-lease"
    _seed(lease, declared_hold_s=5400, max_hold_s=5400, lease_id="a" * 32)
    rc, status = rlr.set_hold(str(lease), "zbynekdrlik/camera-box", "48347048357", 6000, lease_id="a" * 32)
    assert rc == rlr.RC_REFRESHED, status
    h = _holder(lease)
    assert h["declared_hold_s"] == h["max_hold_s"] == 6000
    assert h["expected_release_at"] == rls.format_ts(NOW - timedelta(seconds=5000) + timedelta(seconds=6000))
    assert not [p for p in os.listdir(lease) if p.startswith("holder.json.")], "no temp left behind"


def test_set_hold_never_touches_another_holder(tmp_path):
    lease = tmp_path / "rig-lease"
    _seed(lease, declared_hold_s=5400, lease_id="a" * 32)
    before = (lease / "holder.json").read_text()
    assert rlr.set_hold(str(lease), "zbynekdrlik/camera-box", "other", 6000)[0] == rlr.RC_NOT_OURS
    assert rlr.set_hold(str(lease), "zbynekdrlik/camera-box", "48347048357", 6000,
                        lease_id="b" * 32)[0] == rlr.RC_NOT_OURS
    assert rlr.set_hold(str(tmp_path / "absent"), "zbynekdrlik/camera-box", "48347048357", 6000)[0] \
        == rlr.RC_NOT_OURS
    assert (lease / "holder.json").read_text() == before


def test_set_hold_loses_to_a_release_that_lands_before_the_rename(tmp_path):
    lease = tmp_path / "rig-lease"
    _seed(lease, declared_hold_s=5400)
    aside = tmp_path / "rig-lease.releasing.1"
    rc, status = rlr.set_hold(str(lease), "zbynekdrlik/camera-box", "48347048357", 6000,
                              before_rename=lambda: os.rename(lease, aside))
    assert rc == rlr.RC_NOT_OURS and status == "released-during-refresh"
    assert not lease.exists()


def _bash(lease, script, *args, env=None):
    e = dict(os.environ, RIG_LEASE_DIR=str(lease))
    e.update(env or {})
    return subprocess.run(["bash", "-c", 'set -euo pipefail; . "$0"; ' + script, str(LIB), *args],
                          capture_output=True, text=True, env=e, timeout=60)


def test_the_bash_acquire_writes_the_declared_hold_and_the_reason(tmp_path):
    lease = tmp_path / "rig-lease"
    r = _bash(lease, 'RIG_LEASE_HOLDER_DECLARED_HOLD_SECS=5400 RIG_LEASE_HOLDER_REASON="$1" '
                     'rig_lease_acquire zbynekdrlik/camera-box 1 https://x full-path 2099-01-01T00:00:00Z',
              "camera-box full-path E2E (pull_request)")
    assert "RIG_LEASE_ACQUIRED" in r.stdout, r.stderr
    h = _holder(lease)
    assert h["declared_hold_s"] == 5400 and h["reason"] == "camera-box full-path E2E (pull_request)"


def test_the_bash_acquire_drops_a_garbage_declaration_and_cleans_the_reason(tmp_path):
    lease = tmp_path / "rig-lease"
    r = _bash(lease, 'RIG_LEASE_HOLDER_DECLARED_HOLD_SECS="54 00" RIG_LEASE_HOLDER_REASON="$1" '
                     'rig_lease_acquire zbynekdrlik/camera-box 1 https://x full-path 2099-01-01T00:00:00Z',
              "line one\nline two\x07" + "x" * 300)
    assert "RIG_LEASE_ACQUIRED" in r.stdout, r.stderr
    h = _holder(lease)
    assert "declared_hold_s" not in h
    assert "\n" not in h["reason"] and "\x07" not in h["reason"] and len(h["reason"]) <= 200


def test_a_caller_that_declares_nothing_writes_the_same_six_keys(tmp_path):
    lease = tmp_path / "rig-lease"
    r = _bash(lease, 'rig_lease_acquire zbynekdrlik/camera-box 1 https://x full-path 2099-01-01T00:00:00Z')
    assert "RIG_LEASE_ACQUIRED" in r.stdout, r.stderr
    assert set(_holder(lease)) == {"repo", "run_id", "run_url", "job", "acquired_at", "expected_release_at"}


def _gate_wait_fn():
    gate = (SCRIPTS / "rig-busy-gate.sh").read_text()
    return gate, gate.split("rig_lease_acquire_or_wait() {", 1)[1].split("\n}\n", 1)[0]


def test_the_gate_declares_its_hold_and_reason_at_every_acquire_attempt():
    gate, body = _gate_wait_fn()
    loop = body.split("for ((_lease_attempt = 0;", 1)
    assert len(loop) == 2, "the bounded wait loop"
    before, inside = loop
    assert 'date -u -d "+${RIG_LEASE_HOLD_SECS} seconds"' not in before, \
        "the release must be computed per attempt, never once before a long wait"
    assert inside.index('date -u -d "+${RIG_LEASE_HOLD_SECS} seconds"') < inside.index("rig_lease_acquire ")
    call = inside[inside.index("acquire_out=$("):inside.index("acquire_rc=$?")]
    assert 'RIG_LEASE_HOLDER_DECLARED_HOLD_SECS="$RIG_LEASE_HOLD_SECS"' in call
    assert 'RIG_LEASE_HOLDER_REASON="$RIG_LEASE_REASON"' in call
    assert 'RIG_LEASE_REASON="${RIG_LEASE_REASON:-' in gate


def test_the_full_path_gate_step_declares_an_honest_hold_and_a_reason():
    wf = (ROOT / ".github" / "workflows" / "full-path-e2e.yml").read_text()
    start = wf.index("- name: Rig-busy gate")
    step = wf[start:wf.index("run: bash scripts/rig-busy-gate.sh", start)]
    assert "RIG_LEASE_HOLD_SECS: 5400" in step
    assert "RIG_LEASE_REASON:" in step
