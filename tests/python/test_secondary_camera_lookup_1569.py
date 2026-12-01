"""issue 1569 -- every camera the joint rig measures resolves in the E2E's per-camera lookups.

In the joint layout the source box is cam5, so cam1 becomes a SECONDARY camera. The E2E run of
1.12.2026 03:04 (run 46548658427) stopped at its [0/8] dantesync version gate with
`camera_secondary_ip: unknown secondary camera 'cam1'`: the secondary lookups listed cam3..cam7
only. This test cuts each lookup function out of its script and runs it for every camera the
secondary set can hold, and checks the answer against camera-set.sh's own facts.
"""
import re
import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
E2E = REPO / "scripts" / "recording-e2e.sh"
RIG = REPO / "scripts" / "rig-mode.sh"
CAMSET = REPO / "scripts" / "camera-set.sh"
# Every camera except the painter (cam2) can be a secondary camera, depending on the source box.
SECONDARY_CANDIDATES = ["cam1", "cam3", "cam4", "cam5", "cam6", "cam7"]


def _function(path, name):
    text = path.read_text()
    m = re.search(r"^%s\(\) \{\n.*?^\}\n" % re.escape(name), text, re.S | re.M)
    assert m, "%s not found in %s" % (name, path.name)
    return m.group(0)


def _assignments(path, pattern):
    # CAM1_IP is the SOURCE camera's address (taken from camera_resolve at run time), not a fixed fact.
    return "".join(l + "\n" for l in path.read_text().splitlines()
                   if re.match(pattern, l) and "$CAMERA_IP" not in l)


def _bash(script, *args):
    return subprocess.run(["bash", "-c", "set -euo pipefail\n" + script, "harness", *args],
                          capture_output=True, text=True, timeout=30)


def _fact_ip(cam):
    r = _bash('. "$1"; camera_resolve "$2"; printf %s "$CAMERA_IP"', str(CAMSET), cam)
    assert r.returncode == 0, r.stderr
    return r.stdout


def test_recording_e2e_resolves_every_secondary_camera_ip():
    head = _assignments(E2E, r"^CAM[0-9]+(_[A-Z]+)?_IP=")
    fn = _function(E2E, "camera_secondary_ip")
    for cam in SECONDARY_CANDIDATES:
        r = _bash('. "$1"\n' + head + fn + 'camera_secondary_ip "$2"', str(CAMSET), cam)
        assert r.returncode == 0, (cam, r.stderr)
        assert r.stdout == _fact_ip(cam), (cam, r.stdout)


def test_recording_e2e_resolves_every_secondary_camera_burn_id():
    ids = _assignments(E2E, r"^BURN_CAM[0-9]+_RUN_ID=")
    fn = _function(E2E, "camera_secondary_burn_run_id")
    seen = set()
    for cam in SECONDARY_CANDIDATES:
        r = _bash(ids + fn + 'camera_secondary_burn_run_id "$1"', cam)
        assert r.returncode == 0, (cam, r.stderr)
        n = cam[3:]
        want = re.search(r'^BURN_CAM%s_RUN_ID="\$\{BURN_CAM%s_RUN_ID:-([0-9]+)\}"' % (n, n),
                         E2E.read_text(), re.M).group(1)
        assert r.stdout == want, (cam, r.stdout)
        seen.add(r.stdout)
    assert len(seen) == len(SECONDARY_CANDIDATES), "every camera keeps its own burn id"


def test_rig_mode_resolves_every_secondary_camera_ip():
    head = _assignments(RIG, r"^CAM[0-9]+(_[A-Z]+)?_IP=")
    fn = _function(RIG, "rig_mode_secondary_ip")
    for cam in SECONDARY_CANDIDATES:
        r = _bash('. "$1"\n' + head + fn + 'rig_mode_secondary_ip "$2"', str(CAMSET), cam)
        assert r.returncode == 0, (cam, r.stderr)
        assert r.stdout == _fact_ip(cam), (cam, r.stdout)


def test_the_joint_default_secondary_set_needs_cam1():
    """The case the run hit: the joint default (source cam5) puts cam1 into the secondary set."""
    r = _bash('. "$1"; camera_active_secondary_set', str(CAMSET))
    assert r.returncode == 0, r.stderr
    assert "cam1" in r.stdout.split(), r.stdout
