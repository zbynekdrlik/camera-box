"""Issue 1588 (11.12.2026, live): `cambox-intercom-deploy.sh --apply --box cam2` refused with "the strih/stream
of cam2's venue cannot be resolved for the rig-busy guard". cam2 (the home painter) and cam5 are in no strih
fact file in the joint layout, and `cambox_live_guard_take` (scripts/lib/cambox-live-target.sh, shared by the
intercom deploy and the NIC-standard live apply) read the guard hosts through the refusal-only
`stray_session_hosts_for_camera`. deploy-fleet got the home-venue reading in fac3b8d545: a camera no strih lists
is a home-rig box, guarded by the home strih/stream; each operator host (STRIH_HOST / STREAM_HOST) wins on its
own. These tests run the real guard function under the caller's `set -euo pipefail`; only the OBS read (an
external service) is a fake that logs the hosts it was asked about."""

import os
import pathlib
import subprocess
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from rig_layout_tree_1569 import boxes_as, rig_layout  # noqa: E402

REPO = pathlib.Path(__file__).resolve().parents[2]
OFF = [f"cam{n}" for n in rig_layout.JOINT_OFF]

_FAKE_OBS = """import sys
with open(sys.argv[0] + ".log", "a") as f:
    f.write(" ".join(sys.argv[1:]) + "\\n")
print('{"busy": false, "reasons": [], "diagnostics": []}')
"""


def _run(tmp_path, boxes, body, **extra):
    obs = tmp_path / "obs"
    obs.mkdir(exist_ok=True)
    (obs / "obs_phase2.py").write_text(_FAKE_OBS)
    drop = ("STRIH_", "STREAM_", "DANTESYNC_", "OBS_FLEET", "CAMERA_", "CAMBOX_", "RIG_LEASE", "DSYNC_")
    env = {k: v for k, v in os.environ.items() if not k.startswith(drop)}
    env.update(OBS_FLEET_RESOLVE_CMD="/bin/false", OBS_FLEET_STATUS_PROBE_CMD="/bin/false",
               STRIH_BOXES_DIR=str(boxes), DANTESYNC_FLEET_STRIH_BOXES_DIR=str(boxes),
               RIG_LEASE_DIR=str(tmp_path / "lease"), CAMERA_BOX_RIG_HEARTBEAT=str(tmp_path / "heartbeat"),
               OBS_DIR=str(obs), **extra)
    script = ("set -euo pipefail\n. scripts/camera-set.sh\n. scripts/lib/cambox-live-target.sh\n" + body)
    r = subprocess.run(["bash", "-c", script, "harness"], cwd=REPO, env=env, capture_output=True, text=True,
                       timeout=120, stdin=subprocess.DEVNULL, check=False)
    log = obs / "obs_phase2.py.log"
    return r, (log.read_text().splitlines() if log.exists() else [])


def _home_hosts(tmp_path, boxes):
    r, _ = _run(tmp_path, boxes, "_stray_session_venue_hosts snv\n")
    assert r.returncode == 0, r.stderr
    strih, stream = r.stdout.split()
    return strih, stream


def _guard(cam):
    return (f'cambox_live_guard_take camera-box-test guard-test {cam} "the test mutation" "$OBS_DIR" '
            '&& echo RC=0 || echo RC=$?\n')


@pytest.mark.parametrize("cam", OFF)
def test_an_off_layout_camera_is_guarded_by_the_home_strih_and_stream(tmp_path, cam):
    boxes = boxes_as("joint", tmp_path / "strih-boxes")
    strih, stream = _home_hosts(tmp_path, boxes)
    r, calls = _run(tmp_path, boxes, _guard(cam))
    assert "RC=0" in r.stdout, (r.stdout, r.stderr)
    assert "cannot be resolved" not in r.stderr
    assert calls == [f"rig-busy-check --strih-host {strih} --stream-host {stream} --password "], calls


@pytest.mark.parametrize("given", ["STRIH_HOST", "STREAM_HOST"])
def test_one_operator_host_is_kept_and_the_home_venue_fills_the_other(tmp_path, given):
    boxes = boxes_as("joint", tmp_path / "strih-boxes")
    strih, stream = _home_hosts(tmp_path, boxes)
    r, calls = _run(tmp_path, boxes, _guard(OFF[0]), **{given: "192.0.2.9"})
    assert "RC=0" in r.stdout, (r.stdout, r.stderr)
    want_strih = "192.0.2.9" if given == "STRIH_HOST" else strih
    want_stream = "192.0.2.9" if given == "STREAM_HOST" else stream
    assert calls == [f"rig-busy-check --strih-host {want_strih} --stream-host {want_stream} --password "], calls


def test_a_listed_camera_keeps_its_own_venue_hosts(tmp_path):
    boxes = boxes_as("joint", tmp_path / "strih-boxes")
    listed = next(f"cam{n}" for n in range(1, 8) if f"cam{n}" not in OFF)
    strih, stream = _home_hosts(tmp_path, boxes)
    r, calls = _run(tmp_path, boxes, _guard(listed))
    assert "RC=0" in r.stdout, (r.stdout, r.stderr)
    assert calls == [f"rig-busy-check --strih-host {strih} --stream-host {stream} --password "], calls


def test_a_poprad_camera_keeps_the_poprad_strih_and_stream(tmp_path):
    # review 11.12.2026: in the joint layout every listed camera is an SNV one, so the test above cannot
    # tell "own venue" from "home venue". In the separate layout cam7 is a Poprad camera: a guard that
    # always took the home strih/stream would check the wrong boxes.
    boxes = boxes_as("separate", tmp_path / "strih-boxes")
    r, _ = _run(tmp_path, boxes, "_stray_session_venue_hosts pp\n")
    assert r.returncode == 0, r.stderr
    pp_strih, pp_stream = r.stdout.split()
    home = _home_hosts(tmp_path, boxes)
    assert (pp_strih, pp_stream) != home
    r, calls = _run(tmp_path, boxes, _guard("cam7"))
    assert "RC=0" in r.stdout, (r.stdout, r.stderr)
    assert calls == [f"rig-busy-check --strih-host {pp_strih} --stream-host {pp_stream} --password "], calls


def test_a_fact_dir_listing_no_camera_still_refuses_never_a_home_fallback(tmp_path):
    empty = tmp_path / "strih-boxes"
    empty.mkdir()
    r, calls = _run(tmp_path, empty, _guard(OFF[0]))
    assert "RC=1" in r.stdout, (r.stdout, r.stderr)
    assert "cannot be resolved for the rig-busy guard" in r.stderr
    assert calls == []
