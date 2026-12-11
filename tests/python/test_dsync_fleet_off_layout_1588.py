"""Issue 1588: every pinned app is true on every rig box, dsync included.

The dsync fleet listed only the cameras a strih fact file names, so the joint layout's off cameras (cam2,
the home rig's painter, and cam5) were in no row. `dantesync-fleet-upgrade.sh --fleet` never rolled them:
the 11.12.2026 roll to 1.35.22 left cam2 on 1.35.20, and the E2E's [0/8] dsync pin gate refused the run.

A camera camera_resolve knows that no strih lists is a home-rig box (the home deploy dials it at its
camera_resolve address, issue 1588's relay fallback), so the fleet carries it as a home `reach` row: rolled
and version-gated while its ssh answers, skipped by name while it is off. The per-venue camera rows (the
layout check, `deploy-fleet --venue`) stay the listed cameras only, and the clock watchdog's camera arm
(the `always` rows) is unchanged."""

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


def _env(boxes):
    """No STRIH_* / DANTESYNC_* / OBS_FLEET* / CAMERA_* of the caller; a reach probe fails without the network."""
    drop = ("STRIH_", "DANTESYNC_", "OBS_FLEET", "CAMERA_", "CAMBOX_", "DSYNC_")
    env = {k: v for k, v in os.environ.items() if not k.startswith(drop)}
    env.update(OBS_FLEET_RESOLVE_CMD="/bin/false", OBS_FLEET_STATUS_PROBE_CMD="/bin/false",
               STRIH_BOXES_DIR=str(boxes), DANTESYNC_FLEET_STRIH_BOXES_DIR=str(boxes))
    return env


def _bash(body, boxes):
    r = subprocess.run(["bash", "-c", "set -euo pipefail\n. scripts/lib/dantesync-fleet.sh\n" + body], cwd=REPO,
                       env=_env(boxes), capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL)
    assert r.returncode == 0, r.stderr
    return r.stdout


def _cam_lines(out):
    return [ln for ln in out.splitlines() if ln.startswith("cam")]


def test_the_joint_layout_s_off_cameras_are_home_reach_rows_in_camera_order(tmp_path):
    boxes = boxes_as("joint", tmp_path / "strih-boxes")
    want = []
    for n in range(1, 8):
        gate = "reach" if f"cam{n}" in OFF else "always"
        want.append(f"cam{n}|10.77.9.6{n}|linux|video|{gate}|root|")
    assert _cam_lines(_bash("dantesync_fleet_rows", boxes)) == want


def test_the_python_twin_prints_the_same_rows(tmp_path):
    boxes = boxes_as("joint", tmp_path / "strih-boxes")
    bash = _bash("dantesync_fleet_rows", boxes)
    py = subprocess.run([sys.executable, "-B", "-c", "import sys; sys.path.insert(0, 'scripts')\n"
                         "import dantesync_fleet as d; print('\\n'.join(d.rows()))"],
                        cwd=REPO, env=_env(boxes), capture_output=True, text=True, timeout=120)
    assert py.returncode == 0, py.stderr
    assert py.stdout == bash
    assert any(ln.startswith(f"{OFF[0]}|") for ln in py.stdout.splitlines())


def test_the_separate_layout_lists_every_camera_so_no_extra_row(tmp_path):
    boxes = boxes_as("separate", tmp_path / "strih-boxes")
    lines = _cam_lines(_bash("dantesync_fleet_rows", boxes))
    assert [ln.split("|")[0] for ln in lines] == [f"cam{n}" for n in range(1, 8)]
    assert not any(ln.split("|")[3] == "video" and ln.split("|")[4] == "reach" for ln in lines), lines


def test_the_venue_rows_and_the_watchdog_camera_arm_keep_the_listed_cameras_only(tmp_path):
    boxes = boxes_as("joint", tmp_path / "strih-boxes")
    venue = _bash("dantesync_fleet_venue_camera_rows snv", boxes)
    assert not any(ln.startswith(f"{c}|") for c in OFF for ln in venue.splitlines()), venue
    names = _bash("dantesync_fleet_camera_names", boxes).split()
    assert names and not set(OFF) & set(names), names


@pytest.mark.parametrize("off", OFF)
def test_the_fleet_upgrader_plans_an_off_camera(tmp_path, off):
    # The roll and the version gate read the same rows: a reachable off camera is planned, never forgotten.
    boxes = boxes_as("joint", tmp_path / "strih-boxes")
    out = _bash(f'dantesync_fleet_field {off} homegate; echo; dantesync_fleet_field {off} addr', boxes).split()
    assert out == ["reach", f"10.77.9.6{off[3:]}"], out


def _bash_raw(body, boxes):
    return subprocess.run(["bash", "-c", "set -euo pipefail\n. scripts/lib/dantesync-fleet.sh\n" + body], cwd=REPO,
                          env=_env(boxes), capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL)


def _no_camera_dir(tmp_path, case):
    """A strih fact dir that lists no camera: empty, missing, or its only file listing `none`."""
    d = tmp_path / "strih-boxes"
    if case == "missing":
        return d
    d.mkdir()
    if case == "none-only":
        (d / "strih-snv.env").write_text("STRIH_VENUE=snv\nSTRIH_CAMERAS=none\nSTRIH_CAMERA_DEV1_NET=direct\n")
    return d


@pytest.mark.parametrize("case", ["empty", "missing", "none-only"])
def test_a_fact_dir_listing_no_camera_fails_loudly_never_an_empty_fleet(tmp_path, case):
    # Review 11.12.2026: an empty or unparsable fact dir printed no camera at rc 0, so every home camera left
    # the fleet (roll, version gate, clock watchdog) without an error. camera_resolve still knows cameras, so
    # a dir that lists none is a broken layout, never "no cameras today".
    boxes = _no_camera_dir(tmp_path, case)
    for fn in ("_dantesync_fleet_camera_rows", "dantesync_fleet_rows"):
        r = _bash_raw(fn, boxes)
        assert r.returncode == 1, (fn, r.stdout, r.stderr)
        assert "no strih fact file lists a camera" in r.stderr, (fn, r.stderr)
        assert not _cam_lines(r.stdout), (fn, r.stdout)
    py = subprocess.run([sys.executable, "-B", "-c", "import sys; sys.path.insert(0, 'scripts')\n"
                         "import dantesync_fleet as d; d.camera_rows()"],
                        cwd=REPO, env=_env(boxes), capture_output=True, text=True, timeout=120)
    assert py.returncode != 0, py.stdout
    assert "no strih fact file lists a camera" in py.stderr, py.stderr


def test_one_listed_camera_is_enough_no_refusal(tmp_path):
    d = tmp_path / "strih-boxes"
    d.mkdir()
    (d / "strih-snv.env").write_text("STRIH_VENUE=snv\nSTRIH_CAMERAS=3\nSTRIH_CAMERA_DEV1_NET=direct\n")
    assert _cam_lines(_bash("_dantesync_fleet_camera_rows", d)) == ["cam3|10.77.9.63|linux|video|always|root|"]


def test_the_version_gate_and_the_roll_refuse_a_fleet_whose_fact_dir_lists_no_camera(tmp_path):
    # review 11.12.2026: the consumers read the rows through `2>/dev/null || true`, so the refusal above
    # never reached the --fleet version gate or the --fleet roll: both went on without a single camera.
    import test_dantesync_fleet_consumers_1372 as cons
    empty = tmp_path / "empty-boxes"
    empty.mkdir()
    r, log = cons._gate(tmp_path, cons._all_on_pin(), "--fleet", DANTESYNC_FLEET_STRIH_BOXES_DIR=str(empty))
    assert r.returncode != 0, r.stdout
    assert "no strih fact file lists a camera" in r.stderr, r.stderr
    assert "GATE PASS" not in r.stdout
    assert log == "", "nothing may be dialled before the fleet reads"
    (tmp_path / "u").mkdir()
    bindir, _ = cons._stub_bin(tmp_path / "u", cons._all_on_pin())
    env = cons._env(tmp_path, bindir, SSH_PASS="fleet-default", CAMBOX_OFFLINE_ACK="",
                    DANTESYNC_FLEET_STRIH_BOXES_DIR=str(empty))
    r = subprocess.run(["bash", str(cons._UPGRADE), "--fleet", "--dry-run", "--target", cons._PIN],
                       capture_output=True, text=True, env=env, timeout=120, check=False)
    assert r.returncode != 0, r.stdout
    assert "no strih fact file lists a camera" in r.stderr, r.stderr
    assert "DRY-RUN: would upgrade" not in r.stdout


def test_the_clock_watchdog_camera_arm_names_a_fleet_that_does_not_read(tmp_path):
    # an empty CAM arm with no error line hides the broken fact dir from the watchdog's journal; the arm
    # stays empty (the watchdog keeps watching its other arms), but the rows' refusal is printed
    r = _bash_raw('dantesync_fleet_camera_names; echo "|rc=$?"', _no_camera_dir(tmp_path, "empty"))
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == "|rc=0", r.stdout
    assert "no strih fact file lists a camera" in r.stderr, r.stderr
