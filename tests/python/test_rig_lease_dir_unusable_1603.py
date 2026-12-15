"""issue 1603 -- an unusable lease parent refuses the acquire; it is never read as a stale lease.

The lockdir left sticky /var/tmp (which always exists) for /var/lib/rig-lease/lock, whose parent is
made by airuleset with the two lease accounts' ACL (airuleset#1485). Before this change a missing or
unwritable parent made `rig_lease_acquire` fail its `mkdir`, read the absent lockdir as a stale lease
(`rig_lease_is_stale`: no holder.json, the lockdir's mtime unreadable -> stale), "reclaim" it, fail
every write and still print RIG_LEASE_RECLAIMED with rc 0 -- the gate went on to the rig without any
lease. Now the acquire checks the parent first: missing, not a directory or not writable is one named
stderr line, `RIG_LEASE_DIR_UNUSABLE=<parent>`, rc 3, nothing written (never a mkdir of the parent,
which would make a dir without the shared ACL, and never a fallback to /var/tmp, which would split the
lease in two places). rig-busy-gate.sh stops at exit 46 (OUTCOME=RIG_LEASE_DIR_UNUSABLE), never a wait.

The real bash lib and gate run with RIG_LEASE_DIR in a temp dir; dev1's live lease is never touched.
"""
from __future__ import annotations

import os
import pathlib
import subprocess

ROOT = pathlib.Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "scripts"
LIB = SCRIPTS / "lib" / "rig-lease.sh"
GATE = SCRIPTS / "rig-busy-gate.sh"


def _acquire(lease_dir):
    env = {k: v for k, v in os.environ.items() if not k.startswith(("RIG_LEASE_", "GITHUB_"))}
    env["RIG_LEASE_DIR"] = str(lease_dir)
    return subprocess.run(
        ["bash", "-c", 'set -uo pipefail; . "$0"; rig_lease_acquire "$@"; echo "rc=$?"', str(LIB),
         "zbynekdrlik/camera-box", "run-1603", "https://x", "full-path-e2e", "2099-01-01T00:00:00Z"],
        capture_output=True, text=True, env=env, timeout=60)


def test_a_missing_lease_parent_refuses_and_creates_nothing(tmp_path):
    parent = tmp_path / "var-lib-rig-lease"
    r = _acquire(parent / "lock")
    assert r.stdout.splitlines() == [f"RIG_LEASE_DIR_UNUSABLE={parent}", "rc=3"], r.stdout + r.stderr
    assert "refused" in r.stderr and str(parent) in r.stderr, r.stderr
    assert "RECLAIMED" not in r.stdout + r.stderr
    assert not parent.exists(), "the parent is airuleset's (with the shared ACL), never made here"


def test_an_unwritable_lease_parent_refuses_and_writes_nothing(tmp_path):
    parent = tmp_path / "var-lib-rig-lease"
    parent.mkdir()
    os.chmod(parent, 0o555)
    try:
        r = _acquire(parent / "lock")
    finally:
        os.chmod(parent, 0o755)
    assert r.stdout.splitlines() == [f"RIG_LEASE_DIR_UNUSABLE={parent}", "rc=3"], r.stdout + r.stderr
    assert "RECLAIMED" not in r.stdout + r.stderr
    assert list(parent.iterdir()) == []


def test_a_file_in_place_of_the_lease_parent_refuses(tmp_path):
    parent = tmp_path / "var-lib-rig-lease"
    parent.write_text("")
    r = _acquire(parent / "lock")
    assert r.stdout.splitlines() == [f"RIG_LEASE_DIR_UNUSABLE={parent}", "rc=3"], r.stdout + r.stderr


def test_a_usable_parent_still_acquires(tmp_path):
    r = _acquire(tmp_path / "lock")
    assert r.stdout.splitlines() == ["RIG_LEASE_ACQUIRED", "rc=0"], r.stdout + r.stderr
    assert (tmp_path / "lock" / "holder.json").is_file()


_FAKE_OBS = r'''import json, os, sys
open(os.environ["FAKE_LOG"], "a").write(" ".join(sys.argv[1:]) + "\n")
if sys.argv[1:2] == ["rig-busy-check"]:
    print(json.dumps({"busy": False, "reasons": [], "diagnostics": []}))
'''


def test_the_gate_stops_at_46_on_an_unusable_lease_parent_never_reaching_obs(tmp_path):
    fake = tmp_path / "obs_phase2.py"
    fake.write_text(_FAKE_OBS)
    parent = tmp_path / "var-lib-rig-lease"
    env = {k: v for k, v in os.environ.items() if not k.startswith(("RIG_LEASE_", "RIG_BUSY_GATE_", "GITHUB_"))}
    env.update({"OBS_PHASE2_PY": str(fake), "FAKE_LOG": str(tmp_path / "obs.log"),
                "RIG_LEASE_DIR": str(parent / "lock"), "RIG_LEASE_REPO": "zbynekdrlik/camera-box",
                "YOUTUBE_LEG_MARKER": str(tmp_path / "no-youtube-leg-marker.json"),
                "RIG_LEASE_RUN_ID": "run-1603", "RIG_LEASE_JOB": "deploy-fleet",
                "RIG_BUSY_GATE_ITERATIONS": "3", "RIG_BUSY_GATE_SLEEP_SECS": "0",
                "RIG_BUSY_GATE_IDLE_HOLD_SECS": "0"})
    r = subprocess.run(["bash", str(GATE)], env=env, capture_output=True, text=True, timeout=120)
    out = r.stdout + r.stderr
    assert r.returncode == 46, out
    assert f"OUTCOME=RIG_LEASE_DIR_UNUSABLE RIG_LEASE_DIR_UNUSABLE={parent}" in r.stdout, out
    assert out.count("RIG_LEASE_DIR_UNUSABLE=") == 2, "one acquire line + one outcome line, never a wait loop"
    assert not (tmp_path / "obs.log").exists(), "an OBS read ran without a lease"
    assert not parent.exists()
