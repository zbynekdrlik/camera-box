"""issue 1599 -- the pinned dcontroller release the tests read (scripts/rig-live.pin), found the way the
scripts find it: scripts/lib/rig-lease.sh checks the hashes and names the checked copy. On a machine without
/opt/rig-live run `RIG_LIVE_ROOT=<dir> scripts/rig-live-fetch.sh` first (ci.yml does)."""
import os
import pathlib
import subprocess
import sys

LIB = pathlib.Path(__file__).resolve().parents[2] / "scripts" / "lib" / "rig-lease.sh"


def release() -> pathlib.Path:
    r = subprocess.run(["bash", "-c", '. "$0" && printf "%s" "$_RIG_LEASE_RELEASE"', str(LIB)],
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 0 and r.stdout, r.stderr
    return pathlib.Path(r.stdout)


def on_path() -> pathlib.Path:
    """Put the release's lease/ modules on sys.path; returns the release directory."""
    rel = release()
    if str(rel / "lease") not in sys.path:
        sys.path.insert(0, str(rel / "lease"))
    sys.dont_write_bytecode = True   # nothing is written beside the checked files
    return rel


def hold(lease_dir, repo, run_id, resources="", job="e2e", expected="2099-01-01T00:00:00Z"):
    """A live holder on *lease_dir*, taken through the client itself."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("RIG_LEASE_")}
    env.update(RIG_LEASE_DIR=str(lease_dir), RIG_LEASE_RESOURCES=resources)
    r = subprocess.run(["bash", "-c", '. "$0" && rig_lease_acquire "$@"', str(LIB), repo, run_id, "u", job, expected],
                       capture_output=True, text=True, timeout=60, env=env)
    assert r.stdout.strip() == "RIG_LEASE_ACQUIRED", r.stdout + r.stderr
