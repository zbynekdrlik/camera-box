"""issue 1580 (owner 7.12.2026): a holder that declares its hold keeps an honest release time.

`expected_release_at` = acquired_at + the declared hold, never slid by a heartbeat: the camera-box gate
declares `RIG_LEASE_HOLD_SECS` (the full-path E2E 5400 s, its green release runs held 79-84 min) with a
reason, at each acquire attempt. A holder that declares nothing (av-soak, ro-units-apply) keeps the
issue-1383 rolling look-ahead.
"""
from __future__ import annotations

import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "scripts"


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
