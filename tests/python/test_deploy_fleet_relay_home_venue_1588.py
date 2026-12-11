"""Issue 1588: the home-rig fleet deploy brings the relay of a camera the layout leaves out to its pin.

On 11.12.2026 the joint layout (`rig_layout.JOINT_OFF`) left cam5 on no strih list. `deploy-fleet.sh` (home rig,
no `--venue`) then could not bring cam5's relay to the pin: `bkshading-deploy-relay.sh --box cam5` resolves its
rig-busy guard hosts from the strih lists only and refuses a camera with no venue (issue 1506, deliberately never an
SNV fallback). The relay was converged by hand with an explicit STRIH_HOST/STREAM_HOST.

Now the home branch names the guard hosts itself (stray_session_hosts_for_home_camera): a camera a strih lists keeps
its own venue's strih/stream; a camera NO strih lists gets the home venue's (the home deploy dials camera_resolve's
address, the home rig network); every other lookup failure still refuses. A direct relay deploy of such a camera
still refuses (issue 1506 is unchanged for every other caller).
"""
import os
import pathlib
import subprocess
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from rig_layout_tree_1569 import boxes_as, rig_layout  # noqa: E402
from ro_window_fakes_1407 import root, starts_on_rw, log  # noqa: E402
from test_deploy_fleet_relay_1452 import (  # noqa: E402
    _OLD_RELAY, _camera_box_artifact, _deploy_with_relay, _live, _relay_artifact, _summary,
)

ROOT = pathlib.Path(__file__).resolve().parents[2]
LIB = ROOT / "scripts" / "lib"
# A camera the joint layout leaves on no strih. cam2 is the painter with its own relay pin, so take another one.
_OFF = next(f"cam{n}" for n in rig_layout.JOINT_OFF if n != "2")


def _joint(tmp_path):
    return boxes_as("joint", tmp_path / "strih-boxes")


def _lib(body, *args, boxes):
    """Run BODY after sourcing camera-set.sh and the three libs, under the callers' `set -euo pipefail`."""
    script = (f'set -euo pipefail\n. "{LIB}/../camera-set.sh"; . "{LIB}/obs-fleet.sh"; '
              f'. "{LIB}/remote-logging.sh"; . "{LIB}/stray-session-check.sh"\n' + body)
    env = {**os.environ, "STRIH_BOXES_DIR": str(boxes), "DANTESYNC_FLEET_STRIH_BOXES_DIR": str(boxes)}
    return subprocess.run(["bash", "-c", script, "harness", *args], capture_output=True, text=True,
                          env=env, timeout=60, stdin=subprocess.DEVNULL)


def _snv_hosts():
    r = subprocess.run(["bash", "-c", f'. "{LIB}/obs-fleet.sh"; '
                        'echo "$(obs_fleet_host strih-snv) $(obs_fleet_host stream-snv)"'],
                       capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    return r.stdout.split()


# ---- the home deploy ------------------------------------------------------------------------------------ #


def test_the_home_deploy_brings_the_relay_of_a_camera_on_no_strih_to_its_pin(tmp_path):
    boxes = _joint(tmp_path)
    rl = _relay_artifact(tmp_path)
    proc, box = _deploy_with_relay(tmp_path, ["--binary", str(_camera_box_artifact(tmp_path))],
                                   camera_set=_OFF, STRIH_BOXES_DIR=str(boxes),
                                   DANTESYNC_FLEET_STRIH_BOXES_DIR=str(boxes))
    out = proc.stdout + proc.stderr
    assert proc.returncode == 0, out
    assert "cannot be resolved" not in out, out
    assert _live(box, "bkshading-relay").read_bytes() == rl.read_bytes(), out
    assert starts_on_rw(log(box)) == [] and root(box) == "ro"
    strih, stream = _snv_hosts()
    args = (tmp_path / "obs-phase2" / "args.log").read_text()
    assert f"--strih-host {strih}" in args and f"--stream-host {stream}" in args, args
    assert f"{_OFF} camera-box=9.9.9-test relay=9.9.9-test" in _summary(proc)


def test_an_operator_strih_and_stream_still_win_over_the_home_venue(tmp_path):
    boxes = _joint(tmp_path)
    proc, box = _deploy_with_relay(tmp_path, ["--binary", str(_camera_box_artifact(tmp_path))],
                                   camera_set=_OFF, STRIH_BOXES_DIR=str(boxes),
                                   DANTESYNC_FLEET_STRIH_BOXES_DIR=str(boxes),
                                   STRIH_HOST="192.0.2.11", STREAM_HOST="192.0.2.12")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    args = (tmp_path / "obs-phase2" / "args.log").read_text()
    assert "--strih-host 192.0.2.11" in args and "--stream-host 192.0.2.12" in args, args


def test_a_fact_file_error_still_refuses_the_relay_and_names_it(tmp_path):
    # Two strih files list the camera: that is no "on no strih", so no home fallback; the relay stays old, FAILED.
    boxes = _joint(tmp_path)
    snv = boxes / "strih-snv.env"
    text = snv.read_text()
    line = next(ln for ln in text.splitlines() if ln.startswith("STRIH_CAMERAS="))
    snv.write_text(text.replace(line, f"{line} {_OFF[3:]}", 1))
    (boxes / "strih-x1588.env").write_text(text.replace(line, f"STRIH_CAMERAS={_OFF[3:]}", 1))
    proc, box = _deploy_with_relay(tmp_path, ["--binary", str(_camera_box_artifact(tmp_path))],
                                   camera_set=_OFF, STRIH_BOXES_DIR=str(boxes),
                                   DANTESYNC_FLEET_STRIH_BOXES_DIR=str(boxes))
    out = proc.stdout + proc.stderr
    assert proc.returncode != 0, out
    assert f"{_OFF}-relay(deploy-failed" in out, out
    assert _live(box, "bkshading-relay").read_bytes() == _OLD_RELAY


# ---- the lib -------------------------------------------------------------------------------------------- #


def test_a_camera_on_no_strih_gets_the_home_venue_hosts_and_only_through_the_home_helper(tmp_path):
    boxes = _joint(tmp_path)
    r = _lib('stray_session_hosts_for_home_camera "$1" snv', _OFF, boxes=boxes)
    assert r.returncode == 0, r.stderr
    assert r.stdout.split() == _snv_hosts()
    # issue 1506 stays: the venue helper every other caller uses still refuses such a camera, never an SNV fallback
    r = _lib('stray_session_hosts_for_camera "$1"', _OFF, boxes=boxes)
    assert r.returncode != 0 and r.stdout.strip() == "", r.stdout


def test_a_camera_a_strih_lists_keeps_its_own_venue_hosts(tmp_path):
    boxes = boxes_as("separate", tmp_path / "strih-boxes")
    pp_cam = "cam1"  # the separate layout lists it on strih-pp
    r = _lib('stray_session_hosts_for_home_camera "$1" snv', pp_cam, boxes=boxes)
    assert r.returncode == 0, r.stderr
    want = _lib('stray_session_hosts_for_camera "$1"', pp_cam, boxes=boxes)
    assert want.returncode == 0, want.stderr
    assert r.stdout.split() == want.stdout.split() and r.stdout.split() != _snv_hosts(), r.stdout


@pytest.mark.parametrize("cam", ["cam99", "notacam", ""])
def test_a_name_camera_resolve_does_not_know_refuses_never_a_home_fallback(tmp_path, cam):
    # the home deploy dials camera_resolve's address: a name it does not resolve is no camera of the home rig
    r = _lib('stray_session_hosts_for_home_camera "$1" snv', cam, boxes=_joint(tmp_path))
    assert r.returncode != 0 and r.stdout.strip() == "", r.stdout


def test_on_no_strih_is_true_only_for_a_camera_no_strih_lists(tmp_path):
    boxes = _joint(tmp_path)
    listed = next(f"cam{n}" for n in ("1", "3", "4", "6", "7") if n not in rig_layout.JOINT_OFF)
    # cam99 is a camera name no strih lists (rc 0 here: this helper reads the strih lists only)
    for cam, want in ((_OFF, 0), (listed, 1), ("cam99", 0), ("bogus", 1), ("", 1)):
        r = _lib('remote_log_camera_on_no_strih "$1"', cam, boxes=boxes)
        assert r.returncode == want, (cam, r.returncode, r.stderr)


# ---- review round 1 ------------------------------------------------------------------------------------- #


@pytest.mark.parametrize("given", ["STRIH_HOST", "STREAM_HOST"])
def test_an_operator_host_given_alone_is_kept_and_the_home_venue_fills_the_other(tmp_path, given):
    # One hand-set host must win for its box; the home venue names only the missing one. Before, one set host
    # skipped the home fallback, so the relay re-resolved both, refused the camera and dropped the operator's host.
    boxes = _joint(tmp_path)
    proc, _box = _deploy_with_relay(tmp_path, ["--binary", str(_camera_box_artifact(tmp_path))],
                                    camera_set=_OFF, STRIH_BOXES_DIR=str(boxes),
                                    DANTESYNC_FLEET_STRIH_BOXES_DIR=str(boxes), **{given: "192.0.2.11"})
    assert proc.returncode == 0, proc.stdout + proc.stderr
    strih, stream = _snv_hosts()
    want = (f"--strih-host 192.0.2.11", f"--stream-host {stream}") if given == "STRIH_HOST" \
        else (f"--strih-host {strih}", "--stream-host 192.0.2.11")
    args = (tmp_path / "obs-phase2" / "args.log").read_text()
    assert want[0] in args and want[1] in args, args


@pytest.mark.parametrize("shape", ["empty", "missing"])
def test_no_strih_fact_file_at_all_refuses_never_a_home_fallback(tmp_path, shape):
    # "no strih lists the camera" needs strih lists to read: an empty or missing fact dir is a broken checkout,
    # never a camera the layout leaves out, so it must refuse instead of handing out the home venue's boxes.
    boxes = tmp_path / "no-strih-boxes"
    if shape == "empty":
        boxes.mkdir()
    r = _lib('remote_log_camera_on_no_strih "$1"', _OFF, boxes=boxes)
    assert r.returncode == 1, (r.returncode, r.stderr)
    r = _lib('stray_session_hosts_for_home_camera "$1" snv', _OFF, boxes=boxes)
    assert r.returncode != 0 and r.stdout.strip() == "", r.stdout
    # the JPEG XS target reads the same row lookup: no fact files is a refusal there too, never `none`
    r = _lib(f'. "{LIB}/cambox-jxs-target.sh"; cambox_jxs_target "$1"', _OFF, boxes=boxes)
    assert r.returncode == 1 and r.stdout.strip() == "", (r.returncode, r.stdout, r.stderr)
    assert "no strih fact file" in r.stderr, r.stderr


def test_a_dir_with_strih_files_still_reads_a_camera_on_none_as_on_no_strih(tmp_path):
    # the guard against an empty dir must not turn the joint layout's off camera into a refusal
    r = _lib('remote_log_camera_on_no_strih "$1"', _OFF, boxes=_joint(tmp_path))
    assert r.returncode == 0, r.stderr
