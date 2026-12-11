"""issue 1580 (owner 7.12.2026): the full-path E2E takes the SNV rig lease only AFTER its CI poll.

The #703 step "Fetch the matching Windows recording-verdict.exe for THIS commit" polls ci.yml for the
commit's windows-probe job for up to 20 minutes. The Rig-busy gate step takes the rig lease
(scripts/rig-busy-gate.sh -> rig_lease_acquire), so a gate placed BEFORE that poll holds the rig while
nothing runs on it, and every other repo is refused meanwhile. The lease belongs to the steps that
drive the rig: the gate, then the recording step, then the always() release.
"""
import os
import re

HERE = os.path.dirname(os.path.abspath(__file__))
WORKFLOW = os.path.join(HERE, "..", "..", ".github", "workflows", "full-path-e2e.yml")

FETCH = "- name: Fetch the matching Windows recording-verdict.exe for THIS commit (#703)"
GATE = "- name: Rig-busy gate"
RECORD = "- name: Recording-based 4-node cam2"
RELEASE = "- name: Release the shared rig lease"


def _text():
    with open(WORKFLOW, encoding="utf-8") as f:
        return f.read()


def _once(s, needle):
    assert s.count(needle) == 1, f"{needle!r} must name exactly one step"
    return s.index(needle)


def test_the_ci_poll_runs_before_the_step_that_takes_the_lease():
    s = _text()
    fetch, gate = _once(s, FETCH), _once(s, GATE)
    assert fetch < gate, (
        "the #703 CI poll must finish before the Rig-busy gate takes the rig lease "
        f"(fetch at {fetch}, gate at {gate})")


def test_the_gate_still_directly_precedes_the_recording_and_the_release_stays_last():
    s = _text()
    gate, record, release = _once(s, GATE), _once(s, RECORD), _once(s, RELEASE)
    assert gate < record < release
    between = s[gate:record]
    assert len(re.findall(r"\n      - name: ", between)) == 0, (
        "no step may sit between the lease acquire and the recording step: it would hold the rig idle")


def test_the_fetch_step_never_touches_the_lease():
    s = _text()
    start = _once(s, FETCH)
    end = s.index("\n      - name: ", start + 1)
    step = s[start:end]
    for word in ("rig-busy-gate", "rig_lease", "RIG_LEASE"):
        assert word not in step, f"the CI poll step must not take or name the lease ({word})"
