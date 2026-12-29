"""Issue 1487: the strih seed against the PINNED service, `bkshading --check-config` from the release.

camera-box generates the seed (`strih_bkshading_config_text`), shading owns the parser. An unknown table
is ignored, so a misspelled `[[cameras]]` still exits 0 and prints `ok: 0 cameras`: the count is compared,
never only the exit code. This fetches the real release (the pin's bytes). No network = a FAILED test.
"""
import os
import subprocess
import tomllib
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent.parent
BOXES = REPO / "scripts" / "strih-boxes"
EXAMPLE = REPO / "scripts" / "bkshading.example.toml"


@pytest.fixture(scope="module")
def service(tmp_path_factory):
    # the pin the strih computers take (scripts/shading-release-boxes.txt), not the fleet default v0.1.x
    env = dict(os.environ, SHADING_RELEASE_CACHE=str(tmp_path_factory.mktemp("shading-release")),
               SHADING_RELEASE_PIN_FILE=str(REPO / "scripts" / "shading-release-rest.pin"))
    r = subprocess.run(["bash", "-c", 'set -euo pipefail\n. scripts/lib/shading-release.sh\n'
                        'shading_release_service "$PWD"'], capture_output=True, text=True, env=env,
                       cwd=str(REPO), timeout=240)
    assert r.returncode == 0, "the pinned shading release could not be fetched: " + r.stderr
    return Path(r.stdout.strip()) / "bkshading"


def _seed(box, tmp_path):
    d = tmp_path / "boxes"
    d.mkdir()
    for f in BOXES.glob("*.env"):
        (d / f.name).write_text(f.read_text().replace("STRIH_NDI_RUNTIME_PEER=TODO_OWNER",
                                                       "STRIH_NDI_RUNTIME_PEER=10.77.9.61"))
    env = {k: v for k, v in os.environ.items() if not k.startswith("STRIH_") and k != "OBS_FLEET"}
    env["STRIH_BOXES_DIR"] = str(d)
    r = subprocess.run(["bash", "-c", 'set -euo pipefail\n. scripts/lib/strih-box-facts.sh\n'
                        '. scripts/lib/strih-provision.sh\nstrih_box_load "$1"\nstrih_bkshading_config_text',
                        "harness", box], capture_output=True, text=True, env=env, cwd=str(REPO), timeout=60)
    assert r.returncode == 0, r.stderr
    return r.stdout


def _check(service, path):
    return subprocess.run([str(service), "--check-config", str(path)], capture_output=True, text=True, timeout=30)


@pytest.mark.parametrize("box", ["strih-snv", "strih-pp"])
def test_the_pinned_service_reads_every_camera_of_the_seed(box, service, tmp_path):
    text = _seed(box, tmp_path)
    cams = tomllib.loads(text).get("camera", [])
    # issue 1569: a strih with no camera at all (strih-pp in the joint rig layout) seeds no block, and the
    # pinned service must still read that config. Any other strih still declares all seven, but the cameras
    # the joint layout leaves out (owner 1.12.2026: cam7) are on no strih and in no seed.
    from rig_layout_tree_1569 import committed_off
    none = "\nSTRIH_CAMERAS=none\n" in (BOXES / f"{box}.env").read_text()
    assert len(cams) == (0 if none else 7 - len(committed_off())), "the seed declares every camera (issue 1431)"
    assert not {c["id"] for c in cams} & set(committed_off())
    f = tmp_path / "bkshading.toml"
    f.write_text(text)
    r = _check(service, f)
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == "ok: %d cameras" % len(cams), r.stdout


@pytest.mark.parametrize("box", ["strih-snv", "strih-pp"])
def test_the_seed_arms_the_shutter_alert_above_the_first_table(box, tmp_path):
    """issue 1612 (owner 16.12.2026: every camera runs 1/100). Below a table the key is that table's."""
    parsed = tomllib.loads(_seed(box, tmp_path))
    assert parsed.get("expected_shutter") == 100
    assert "expected_shutter" not in parsed["preview"]


@pytest.mark.parametrize("box", ["strih-snv", "strih-pp"])
def test_the_seed_asks_companion_whether_the_venue_is_live(box, service, tmp_path):
    """issue 1599 (shading#129, v1.4.0): without the table the automatic colours also move during a service.
    companion.lan is the venue's own Companion at both venues (read on both boxes, 27.12.2026)."""
    text = _seed(box, tmp_path)
    lights = {"lights_url": "http://songs-snv.lan:42010/api/lights"} if box == "strih-snv" else {}   # shading#136
    assert tomllib.loads(text)["venue"] == {
        "live_url": "http://companion.lan:8000/api/custom-variable/live/value",
        "scene_url": "http://companion.lan:8000/api/custom-variable/scena/value",
        # shading#141: the restreamer of the venue's own stream box says whether an event goes out
        "stream_url": "http://%s.lan:8910/api/status" % box.replace("strih", "stream"), **lights}
    f = tmp_path / "typo.toml"
    f.write_text(text.replace("live_url", "live_urls"))
    assert _check(service, f).returncode != 0, "the pinned service must know the table (v1.4.0 on)"


@pytest.mark.parametrize("name,role,url,ok", [
    ("strih-zz", "strih", "none", True), ("strih-zz", "strih", "http://a-b.lan:42010/api/lights", True),
    ("strih-zz", "strih", "", False), ("strih-zz", "strih", "https://a.lan:1/x", False),
    ("strih-zz", "strih", 'http://a.lan:1/x"', False), ("stream-zz", "stream", "http://a.lan:1/x", False)])
def test_the_address_of_the_lights_is_checked(name, role, url, ok):
    r = subprocess.run(["bash", "-c", '. scripts/lib/strih-box-recordings-facts.sh; _strih_box_lights_ok "$@"', "t", name, role,
                        url], capture_output=True, text=True, cwd=str(REPO), timeout=30)
    assert (r.returncode == 0) == ok and ("STRIH_SHADING_LIGHTS_URL" in r.stderr) != ok


def test_the_example_config_arms_the_shutter_alert():
    assert tomllib.loads(EXAMPLE.read_text()).get("expected_shutter") == 100


def test_a_misspelled_table_passes_the_exit_code_and_fails_the_count(service, tmp_path):
    f = tmp_path / "bkshading.toml"
    f.write_text(_seed("strih-snv", tmp_path).replace("[[camera]]", "[[cameras]]"))
    r = _check(service, f)
    assert r.returncode == 0 and r.stdout.strip() == "ok: 0 cameras", r.stdout + r.stderr


def test_the_pinned_service_refuses_a_broken_seed(service, tmp_path):
    f = tmp_path / "bkshading.toml"
    f.write_text('bind = 7\n')
    r = _check(service, f)
    assert r.returncode != 0 and str(f) in r.stderr, r.stdout + r.stderr


def test_the_windows_config_seed_loads_in_the_pinned_service(service):
    cams = tomllib.loads(EXAMPLE.read_text())["camera"]
    r = _check(service, EXAMPLE)
    assert r.returncode == 0 and r.stdout.strip() == "ok: %d cameras" % len(cams), r.stdout + r.stderr
