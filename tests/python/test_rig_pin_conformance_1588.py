"""Issue 1588 (owner 10.12.2026): one rig pin conformance gate for the EVENT switch and the E2E [0/8].

The 10.12.2026 SNV rehearsal, verified live (issue 1588 body + comment 7599024425): the repo was in the
`joint` layout (cam2/cam5 off every strih list), cam2 and cam5 ran camera-box 1.8.25 while the fleet ran
1.8.30, cam5's relay ran 0.2.16 against its 0.2.17 pin, the strih-snv shading service ran 0.2.16 against
0.2.17, and the operator's Cam 2 / Cam 5 scenes showed a `JXS camN src` nothing sent to. Every gate read
green, because each derives its boxes from CAMERA_ACTIVE_SET and none reads the relay / intercom /
service pins or a scene's sender.

These tests build that rig with fakes (a PATH `sshpass` answering per box address, a scene-facts file,
the JPEG XS window lines) and require the new gate to FAIL naming box + app + live + pin, while a rig on
its pins passes. No box is contacted.
"""
import importlib.util
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SCRIPTS = REPO / "scripts"
LIB = SCRIPTS / "lib" / "rig-pin-conformance.sh"
MODULE = SCRIPTS / "rig_pin_conformance.py"
sys.path.insert(0, str(Path(__file__).resolve().parent))
import rig_layout_tree_1569 as layout_tree  # noqa: E402


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


ea = _load("event_assert_1588", SCRIPTS / "event_assert.py")


def rpc_mod():
    return _load("rig_pin_conformance_1588", MODULE)


# ------------------------------------------------------------------------------------------------
# The pins, read the way the gate's own readers read them (so the fixtures follow any pin bump).

def _tag(pin_file):
    m = re.search(r"^SHADING_RELEASE_TAG=v(\S+)$", (SCRIPTS / pin_file).read_text(), re.M)
    return m.group(1)


def relay_pin(box):
    for line in (SCRIPTS / "shading-release-boxes.txt").read_text().splitlines():
        parts = line.split("#")[0].split()
        if len(parts) >= 2 and parts[0] == box:
            return _tag(parts[1])
    return _tag("shading-release.pin")


DSYNC_PIN = re.search(r'^DANTESYNC_VERSION_PIN="\$\{DANTESYNC_VERSION_PIN:-([0-9.]+)\}"$',
                      (SCRIPTS / "dantesync-version-gate.sh").read_text(), re.M).group(1)
INTERCOM_PIN = re.search(r"^INTERCOM_CAMBOX_RELEASE_TAG=v(\S+)$",
                         (SCRIPTS / "cambox-intercom-release.pin").read_text(), re.M).group(1)
_MODES = re.search(r'^CAMERA_INTERCOM_MODES="\n(.*?)^"$', (SCRIPTS / "camera-set.sh").read_text(), re.M | re.S)
INTERCOM_SERVICE = {ln.split()[0] for ln in _MODES.group(1).splitlines() if ln.split()[1:] == ["service"]}
FLEET = "1.8.30"
MAIN = "1.8.29"
CAMS = [f"cam{n}" for n in range(1, 8)]
CAM_IP = {f"cam{n}": f"10.77.9.6{n}" for n in range(1, 8)}
# issue 1584: the SNV boxes' addresses are read from their facts (the renumber), never typed here.
from snv_facts_1584 import STREAM_SNV as STREAM_IP, STRIH_SNV as STRIH_IP  # noqa: E402
JXS = "camera_box_jxs_source"


# issue 1592: every read carries the box's own `:8896/video.json` line; by default a healthy 1080p60,
# non-black camera input (the read's input grade sits in tests/python/test_rig_input_conformance_1592.py).
HEALTHY_INPUT = json.dumps({
    "schema": 1, "node": "cam", "read_at": "2026-12-12T17:00:03Z",
    "capture_format": {"width": 1920, "height": 1080, "fps": 60.0}, "capture_fps": 60.0,
    "luma_p99": 180, "black": False, "capture_window_at": "2026-12-12T17:00:00Z"})


def box_read(camera_box="absent", relay="absent", dsync=None, intercom="absent", service="absent",
             video=HEALTHY_INPUT):
    return "\n".join([
        f"camera-box={camera_box}", f"relay={relay}", "root=ro,relatime",
        f"dsync=dantesync {dsync or DSYNC_PIN}", f"intercom-cambox={intercom}",
        f"bkshading-service={service}", f"video={video}", "END", ""])


def clean_cam(cam, **over):
    kw = dict(camera_box=FLEET, relay=relay_pin(cam),
              intercom=f"intercom-cambox {INTERCOM_PIN} (0123abcd)" if cam in INTERCOM_SERVICE else "absent")
    kw.update(over)
    return box_read(**kw)


def jxs_line(t, name, frames):
    return (f"{t}: [distroav] jxs-source '{name}': fps=30.00 frames={frames} lost_slices=0 concealed=0 "
            f"undecodable=0 reopens=0 decoder_reopens=0 bpp=4.00 reports=5 (issue 1387)")


def scene_facts(sources):
    """{"Cam N": [(input name, kind, settings)]} -> the gathered scene facts."""
    facts = {"scenes": {}, "inputs": {}}
    for scene, items in sources.items():
        facts["scenes"][scene] = [{"name": n, "enabled": True, "kind": "input"} for n, _, _ in items]
        for n, kind, st in items:
            facts["inputs"][n] = {"kind": kind, "settings": st}
    return facts


# ------------------------------------------------------------------------------------------------
# Today's gates read the 10.12 rig green (why the issue exists): this part passes before AND after.

def test_todays_event_jxs_item_passes_while_cam2_and_cam5_scenes_are_black():
    declared = [f"JXS cam{n} src" for n in (1, 3, 4, 6, 7)]
    facet = {"strih": {"head": "18:13:10.000", "declared": declared,
                       "lines": [jxs_line("18:13:05.000", n, 150) for n in declared]}}
    assert ea.jxs_live_ok(facet), "the EVENT contract's JPEG XS item reads the joint rig green"


def test_todays_camera_box_gate_node_list_never_names_cam2_or_cam5():
    out = subprocess.run(
        ["bash", "-c", '. "$1"; camera_active_excluding "cam1 cam2"; camera_is_active cam2 || echo " no-cam2"',
         "x", str(SCRIPTS / "camera-set.sh")],
        env={**os.environ, "CAMERA_ACTIVE_SET": "cam1 cam3 cam4 cam6 cam7"}, capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    assert "cam5" not in out.stdout and "no-cam2" in out.stdout, out.stdout


# ------------------------------------------------------------------------------------------------
# The pure box grade.

def plan(name, role="cambox", layout=1, dial="10.0.0.1", ack=None, **expect):
    lines = [f"name\t{name}", f"role\t{role}", f"layout\t{layout}"]
    if dial:
        lines.append(f"dial\t{dial}")
    if ack:
        lines.append(f"ack\t{ack}")
    for app, values in expect.items():
        app = app.replace("_", "-")
        for v in values:
            lines.append(f"expect\t{app}\t{v}" if not v.startswith("ERR:") else f"error\t{app}\t{v[4:]}")
    return rpc_mod().parse_plan("\n".join(lines))


def fails(rows):
    return [r for r in rows if r.startswith("FAIL ")]


def test_an_old_camera_box_outside_the_measured_set_fails_by_name():
    m = rpc_mod()
    rows = m.grade_box(plan("cam2", layout=0, camera_box=[MAIN, FLEET]), box_read(camera_box="1.8.25"))
    assert rows == [f"FAIL (pin) cam2 / camera-box: reads 1.8.25, pin {MAIN} or {FLEET}"]


@pytest.mark.parametrize("live, head", [
    ("1.8.30+g5fb97c296b", "PASS"),
    ("1.8.30+g9d9d56cfb5", "FAIL"),    # the release's number on another commit: a dev build
    ("1.8.30", "FAIL"),                # no build at all: nobody can say it is the released one
])
def test_the_camera_program_is_graded_by_its_build_not_only_its_number(live, head):
    """issue 1593: the gate showed the build and graded the number, so a dev build read as pinned."""
    m = rpc_mod()
    rows = m.grade_box(plan("cam2", camera_box=[f"{FLEET}+g5fb97c296b"]), box_read(camera_box=live))
    assert len(rows) == 1 and rows[0].startswith(f"{head} (pin) cam2 / camera-box: "), rows
    if head == "FAIL":
        assert live.replace("+", " (") in rows[0] or live in rows[0], rows
        assert f"pin {FLEET} (g5fb97c296b)" in rows[0], rows


def test_the_accepted_camera_builds_carry_the_pinned_commit():
    """What the gather plans is what `vcapture --version` prints for the pinned release."""
    r = subprocess.run(["bash", "-c", 'set -euo pipefail; . scripts/lib/capture-release.sh; '
                        '. scripts/lib/rig-pin-conformance.sh; _rig_pin_camera_box_accept "$PWD"; '
                        'capture_release_expected "$PWD"'], cwd=REPO, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    accepted, expected = r.stdout.splitlines()
    assert expected in accepted.split()
    assert all(re.fullmatch(r"\d+\.\d+\.\d+\+g[0-9a-f]{10}", v) for v in accepted.split()), accepted


def test_a_relay_off_its_per_box_pin_fails_and_on_it_passes():
    m = rpc_mod()
    rows = m.grade_box(plan("cam5", bkshading_relay=["0.2.17"]), box_read(relay="0.2.16"))
    assert rows == ["FAIL (pin) cam5 / bkshading-relay: reads 0.2.16, pin 0.2.17"]
    assert not fails(m.grade_box(plan("cam2", bkshading_relay=["0.1.2"]), box_read(relay="0.1.2")))


def test_the_strih_shading_service_off_its_pin_fails():
    m = rpc_mod()
    p = plan("strih-snv", role="strih", bkshading_service=["0.2.17"], dsync=[DSYNC_PIN])
    rows = m.grade_box(p, box_read(service="bkshading 0.2.16"))
    assert fails(rows) == ["FAIL (pin) strih-snv / bkshading-service: reads 0.2.16, pin 0.2.17"]


@pytest.mark.parametrize("live, head", [
    ("0.2.18", "NOTE"), ("0.3.0", "NOTE"), ("0.2.100", "NOTE"),  # shading released and deployed ahead of our pin
    ("0.2.9", "FAIL"), ("0.1.99", "FAIL"), ("0.2.18-rc1", "FAIL"),  # old, or no release
])
def test_a_shading_service_newer_than_the_pin_never_holds_a_run(live, head):
    """issue 1612 (owner 16.12.2026): shading deploys its own panel; our pin must not make it wait."""
    m = rpc_mod()
    p = plan("strih-snv", role="strih", bkshading_service=["0.2.17"], dsync=[DSYNC_PIN])
    row = next(r for r in m.grade_box(p, box_read(service=f"bkshading {live}")) if "bkshading-service" in r)
    assert row.startswith(f"{head} (pin) strih-snv / bkshading-service: reads {live}, pin 0.2.17"), row


def test_only_the_shading_service_may_run_ahead_of_its_pin():
    m = rpc_mod()
    rows = m.grade_box(plan("cam5", bkshading_relay=["0.2.17"]), box_read(relay="0.2.18"))
    assert rows == ["FAIL (pin) cam5 / bkshading-relay: reads 0.2.18, pin 0.2.17"]


def test_dsync_off_the_fleet_pin_or_missing_fails():
    m = rpc_mod()
    assert fails(m.grade_box(plan("cam3", dsync=[DSYNC_PIN]), box_read(dsync="1.0.0")))
    rows = m.grade_box(plan("cam3", dsync=[DSYNC_PIN]), box_read().replace(f"dsync=dantesync {DSYNC_PIN}", "dsync=absent"))
    assert rows == [f"FAIL (pin) cam3 / dsync: reads absent (absent), pin {DSYNC_PIN}"]
    renamed = box_read().replace(f"dsync=dantesync {DSYNC_PIN}", f"dsync=dsync {DSYNC_PIN}")
    assert not fails(m.grade_box(plan("cam3", dsync=[DSYNC_PIN]), renamed)), "the renamed binary's line reads too"


def test_the_intercom_service_is_graded_against_its_release_or_test_build():
    m = rpc_mod()
    p = plan("cam7", intercom_cambox=["release 1.9.47"])
    assert not fails(m.grade_box(p, box_read(intercom="intercom-cambox 1.9.47 (abc1234)")))
    assert fails(m.grade_box(p, box_read(intercom="intercom-cambox 1.9.40 (abc1234)")))
    assert fails(m.grade_box(p, box_read())), "a `service` camera with no program installed fails"
    sha = "0123abcd" * 5  # a synthetic, well-formed 40-hex commit
    t = plan("cam7", intercom_cambox=[f"commit {sha}"])
    assert not fails(m.grade_box(t, box_read(intercom=f"intercom-cambox 1.9.48 ({sha})")))
    assert not fails(m.grade_box(t, box_read(intercom=f"intercom-cambox 1.9.48 ({sha[:8]})")))
    assert fails(m.grade_box(t, box_read(intercom="intercom-cambox 1.9.48 (ffffffff)")))
    assert fails(m.grade_box(t, box_read(intercom="intercom-cambox 1.9.48 (0123)"))), "a short prefix never matches"
    assert not fails(m.grade_box(t, box_read(intercom=f"intercom-cambox 1.9.48-test.2 ({sha})"))), \
        "a TEST build names itself by its commit, whatever its version text says"
    assert fails(m.grade_box(p, box_read(intercom="intercom-cambox 1.9.47-dirty (abc1234)"))), \
        "a release is its exact version"


def test_a_relay_never_provisioned_is_a_note_and_a_missing_binary_fails():
    m = rpc_mod()
    rows = m.grade_box(plan("cam6", bkshading_relay=["0.2.17"]), box_read(relay="absent"))
    assert rows[0].startswith("NOTE (pin) cam6 / bkshading-relay")
    assert fails(m.grade_box(plan("cam6", bkshading_relay=["0.2.17"]), box_read(relay="missing-binary")))


def test_an_unread_box_is_a_note_outside_the_layout_and_a_fail_inside():
    m = rpc_mod()
    assert m.grade_box(plan("cam1", layout=0, camera_box=[FLEET]), None)[0].startswith("NOTE (pin) cam1 / box")
    assert m.grade_box(plan("cam3", layout=1, camera_box=[FLEET]), "")[0].startswith("FAIL (pin) cam3 / box")
    cut = box_read(camera_box=FLEET).replace("END\n", "")
    assert m.grade_box(plan("cam3", layout=1, camera_box=[FLEET]), cut)[0].startswith("FAIL (pin) cam3 / box")
    acked = m.grade_box(plan("cam3", layout=1, ack="grabber away", camera_box=[FLEET]), None)
    assert acked[0].startswith("NOTE (pin) cam3 / box") and "grabber away" in acked[0]


def test_an_unreadable_pin_fails_closed():
    m = rpc_mod()
    rows = m.grade_box(plan("cam3", bkshading_relay=["ERR:no pin file"]), box_read(relay="0.2.17"))
    assert fails(rows) and "no pin file" in rows[0]
    assert fails(m.grade_box(plan("strih", role="strih", dial=None, dsync=["ERR:no fact file"]), None))


def test_the_cameras_away_from_the_venue_are_the_unanswering_note_boxes(tmp_path):
    m = rpc_mod()
    (tmp_path / "10-cam1.plan").write_text("name\tcam1\nrole\tcambox\ndial\t10.0.0.1\nlayout\t0\n")
    (tmp_path / "11-cam2.plan").write_text("name\tcam2\nrole\tcambox\ndial\t10.0.0.2\nlayout\t0\n"
                                           f"expect\tcamera-box\t{FLEET}\n")
    (tmp_path / "11-cam2.read").write_text(box_read(camera_box="1.8.25"))
    (tmp_path / "12-cam3.plan").write_text("name\tcam3\nrole\tcambox\ndial\t10.0.0.3\nlayout\t1\n")
    (tmp_path / "13-cam4.plan").write_text("name\tcam4\nrole\tcambox\ndial\t10.0.0.4\nlayout\t1\nack\tbattery\n")
    away = m.away_cameras(str(tmp_path))
    assert set(away) == {"cam1", "cam2", "cam4"}, \
        "cam2 answered outside the layout (its scene is noted, its pins graded); cam3 is in the layout (never away)"
    assert "did not answer" in away["cam1"] and "answers" in away["cam2"] and "battery" in away["cam4"], away
    assert not m.away_cameras(str(tmp_path / "missing"))


# ------------------------------------------------------------------------------------------------
# The pure scene grade (the Cam 2 / Cam 5 black case).

def jxs_facet(live):
    return {"head": "18:13:10.000", "lines": [jxs_line("18:13:05.000", n, 150) for n in live]}


def test_a_cam_scene_showing_a_jxs_input_nothing_sends_to_fails():
    m = rpc_mod()
    facts = scene_facts({f"Cam {n}": [(f"JXS cam{n} src", JXS, {"jxs_port": 7000 + n})] for n in (2, 3, 5)})
    g = m.grade_scenes(facts, jxs_facet(["JXS cam3 src"]))
    assert not g.ok and g.healable, "a sender that has not delivered yet may still come up"
    assert [r.split(":")[0] for r in fails(g.rows)] == ["FAIL (scene) Cam 2 / JXS cam2 src",
                                                        "FAIL (scene) Cam 5 / JXS cam5 src"]
    assert "PASS (scene) Cam 3 / JXS cam3 src: 150 frames in the newest JPEG XS window" in g.rows


def test_zero_frames_a_stale_window_or_an_unread_counter_fails():
    m = rpc_mod()
    facts = scene_facts({"Cam 3": [("JXS cam3 src", JXS, {})]})
    zero = {"head": "18:13:10.000", "lines": [jxs_line("18:13:05.000", "JXS cam3 src", 0)]}
    stale = {"head": "18:13:10.000", "lines": [jxs_line("18:12:05.000", "JXS cam3 src", 150)]}
    for facet, healable in ((zero, True), (stale, True), (None, False), ({"head": "", "lines": []}, False)):
        g = m.grade_scenes(facts, facet)
        assert not g.ok and g.healable == healable, (facet, g)


def test_an_ndi_input_with_no_sender_fails_and_with_one_passes():
    m = rpc_mod()
    bad = m.grade_scenes(scene_facts({"Cam 2": [("NDI cam2", "ndi_source", {"ndi_source_name": ""})]}), None)
    assert not bad.ok and not bad.healable
    good = m.grade_scenes(scene_facts({"Cam 2": [("NDI cam2", "ndi_source", {"ndi_source_name": "CAM2 (usb)"})]}),
                          None)
    assert good.ok and good.rows == ["PASS (scene) Cam 2 / NDI cam2: NDI sender 'CAM2 (usb)'"]


def test_every_visible_camera_source_must_deliver_even_beside_a_delivering_one():
    m = rpc_mod()
    # obs-websocket lists the items bottom to top: the dead NDI input sits ABOVE the live JPEG XS one here, and
    # a source that holds its last frame shows a frozen picture over it. The stacking order is not graded,
    # so any visible camera source that does not deliver FAILs (one camera = one receive, owner 1.11.2026).
    facts = scene_facts({"Cam 3": [("JXS cam3 src", JXS, {}), ("NDI cam3", "ndi_source", {"ndi_source_name": ""})]})
    g = m.grade_scenes(facts, jxs_facet(["JXS cam3 src"]))
    assert not g.ok and not g.healable, g.rows
    assert fails(g.rows) == ["FAIL (scene) Cam 3 / NDI cam3: a visible NDI input with no sender -- black on program"]
    assert "PASS (scene) Cam 3 / JXS cam3 src: 150 frames in the newest JPEG XS window" in g.rows


def test_a_black_scene_of_a_camera_away_from_the_venue_is_a_note_and_never_a_pass():
    m = rpc_mod()
    facts = scene_facts({"Cam 3": [("JXS cam3 src", JXS, {})], "Cam 6": [("JXS cam6 src", JXS, {})],
                         "Cam 7": [("JXS cam7 src", JXS, {})]})
    g = m.grade_scenes(facts, jxs_facet(["JXS cam3 src", "JXS cam7 src"]), away={"cam6", "cam7"})
    assert g.ok, g.rows
    assert any(r.startswith("NOTE (scene) Cam 6 / JXS cam6 src:") and "cam6 did not answer and is outside the "
               "layout" in r for r in g.rows), g.rows
    assert "PASS (scene) Cam 7 / JXS cam7 src: 150 frames in the newest JPEG XS window" in g.rows
    present = m.grade_scenes(facts, jxs_facet(["JXS cam3 src", "JXS cam7 src"]), away={"cam7"})
    assert not present.ok and fails(present.rows)[0].startswith("FAIL (scene) Cam 6 / JXS cam6 src"), \
        "a camera that answered (or is in the layout) is graded whatever the layout says"


def test_hidden_items_groups_nested_scenes_and_a_scene_with_no_camera():
    m = rpc_mod()
    facts = {"scenes": {
        "Cam 1": [{"name": "grp", "enabled": True, "kind": "group"}],
        "grp": [{"name": "JXS cam1 src", "enabled": True, "kind": "input"}],
        "Cam 4": [{"name": "inner", "enabled": True, "kind": "scene"},
                  {"name": "NDI cam4", "enabled": False, "kind": "input"}],
        "inner": [{"name": "JXS cam4 src", "enabled": True, "kind": "input"}],
        "Cam 6": [{"name": "browser", "enabled": True, "kind": "input"},
                  {"name": "JXS cam6 src", "enabled": False, "kind": "input"}],
        "Moderatori": [{"name": "NDI cam4", "enabled": True, "kind": "input"}]},
        "inputs": {"JXS cam1 src": {"kind": JXS, "settings": {}}, "JXS cam4 src": {"kind": JXS, "settings": {}},
                   "JXS cam6 src": {"kind": JXS, "settings": {}}, "browser": {"kind": "browser_source"},
                   "NDI cam4": {"kind": "ndi_source", "settings": {"ndi_source_name": ""}}}}
    g = m.grade_scenes(facts, jxs_facet(["JXS cam1 src", "JXS cam4 src", "JXS cam6 src"]))
    assert not g.ok and not g.healable
    assert fails(g.rows) == ["FAIL (scene) Cam 6 / items: no visible camera source"], g.rows
    assert "PASS (scene) Cam 1 / JXS cam1 src: 150 frames in the newest JPEG XS window" in g.rows
    assert all("Moderatori" not in r for r in g.rows), "only the operator's Cam N scenes are graded"


def test_unread_scene_facts_fail_closed():
    m = rpc_mod()
    for facts in (None, {}, {"scenes": {}, "inputs": {}}, {"scenes": {"Cam 2": None}, "inputs": {}}):
        g = m.grade_scenes(facts, jxs_facet([]))
        assert not g.ok and not g.healable, facts


def test_the_scene_gather_reads_the_cam_scenes_over_obs_websocket():
    m = rpc_mod()
    calls = []
    answers = {
        ("GetSceneList", None): {"scenes": [{"sceneName": "Cam 2"}, {"sceneName": "Cam 3"}, {"sceneName": "Cam 5"},
                                                {"sceneName": "PRO"}]},
        ("GetInputList", None): {"inputs": [{"inputName": "JXS cam2 src", "unversionedInputKind": JXS},
                                            {"inputName": "NDI cam3", "unversionedInputKind": "ndi_source"},
                                            {"inputName": "JXS cam5 src", "unversionedInputKind": JXS},
                                            {"inputName": "logo", "unversionedInputKind": "image_source"}]},
        ("GetInputSettings", "JXS cam2 src"): {"inputSettings": {"jxs_port": 7002}},
        ("GetInputSettings", "NDI cam3"): {"inputSettings": {"ndi_source_name": "CAM3 (usb)"}},
        ("GetInputSettings", "JXS cam5 src"): {"inputSettings": {"jxs_port": 7000}},
        ("GetSceneItemList", "Cam 2"): {"sceneItems": [{"sourceName": "JXS cam2 src", "sceneItemEnabled": True,
                                                        "sourceType": "OBS_SOURCE_TYPE_INPUT"}]},
        ("GetSceneItemList", "Cam 3"): {},
        ("GetSceneItemList", "Cam 5"): {"sceneItems": [{"sourceName": "grp5", "sceneItemEnabled": True,
                                                        "isGroup": True, "sourceType": "OBS_SOURCE_TYPE_SCENE"}]},
        ("GetGroupSceneItemList", "grp5"): {"sceneItems": [{"sourceName": "JXS cam5 src", "sceneItemEnabled": True,
                                                           "sourceType": "OBS_SOURCE_TYPE_INPUT"}]},
    }

    def rpc(req, data=None, ignore_err=False):
        assert ignore_err, "every read is ignore_err: an error reads as unread, never a crash"
        calls.append(req)
        assert not req.startswith(("Set", "Create", "Remove")), req
        key = (req, (data or {}).get("sceneName") or (data or {}).get("inputName"))
        return answers.get(key, {})

    facts = m.gather_scene_facts(rpc)
    assert facts["scenes"] == {"Cam 2": [{"name": "JXS cam2 src", "enabled": True, "kind": "input"}], "Cam 3": None,
                               "Cam 5": [{"name": "grp5", "enabled": True, "kind": "group"}],
                               "grp5": [{"name": "JXS cam5 src", "enabled": True, "kind": "input"}]}
    assert "GetGroupSceneItemList" in calls, "a group's items come from the group request"
    assert set(facts["inputs"]) == {"JXS cam2 src", "NDI cam3", "JXS cam5 src"}
    json.dumps(facts)  # the --facts-out file: plain JSON
    g = m.grade_scenes(facts, jxs_facet(["JXS cam2 src", "JXS cam5 src"]))
    assert not g.ok and "FAIL (scene) Cam 3 / items: a scene or group in it could not be read" in g.rows
    assert "PASS (scene) Cam 5 / JXS cam5 src: 150 frames in the newest JPEG XS window" in g.rows


def test_the_phone_line_names_each_failure_plainly():
    m = rpc_mod()
    rows = ["PASS (pin) cam3 / camera-box: reads 1.8.30, pin 1.8.30",
            "FAIL (pin) cam2 / camera-box: reads 1.8.25, pin 1.8.29 or 1.8.30",
            "FAIL (pin) strih-snv / bkshading-service: reads 0.2.16, pin 0.2.17",
            "FAIL (scene) Cam 2 / JXS cam2 src: a visible JPEG XS input with no receive window"]
    line = m.phone_line(rows)
    assert line.startswith("⚠️ Verzie appiek v rigu NESEDIA")
    for part in ("cam2 camera-box má 1.8.25, pin 1.8.29 or 1.8.30",
                 "strih-snv bkshading-service má 0.2.16, pin 0.2.17", "Cam 2: JXS cam2 src bez obrazu"):
        assert part in line, line
    assert m.phone_line(rows[:1]) == ""


# ------------------------------------------------------------------------------------------------
# The bash gate end to end on a fake rig: one fake `sshpass` answers per box address.

FAKE_SSHPASS = r'''#!@PY@
import os, sys
args = sys.argv[1:]
cmd = args[-1]
host = next(a.split("@", 1)[1] for a in args[:-1] if "@" in a)
log = os.environ["FAKE_LOG"]
prior = open(log).read().count("  jxs") if os.path.exists(log) else 0
# issue 1592: `<host>.read.<n>` answers the n-th read of that host (from 0) when present, else `<host>.read`
reads = open(log).read().splitlines().count(host) if os.path.exists(log) else 0
with open(log, "a") as fh:
    fh.write(host + ("  jxs" if "jxs-(source|output)" in cmd else "") + "\n")
if "jxs-(source|output)" in cmd:
    seq = os.environ["FAKE_JXS"].split(os.pathsep)
    sys.stdout.write(open(seq[min(prior, len(seq) - 1)]).read())
    sys.exit(0)
if "vswitcher" in cmd or "/api/v1/cameras" in cmd:  # issue 1676: what strih-cutter chose, and vswitcher's page
    page = os.environ.get("FAKE_VSWITCHER", "")
    if not page:
        sys.exit(1)
    if "is-enabled" in cmd:
        print("enabled")
        sys.exit(0)
    n = open(log).read().splitlines().count("page") if os.path.exists(log) else 0
    with open(log, "a") as fh:
        fh.write("page\n")
    pages = page.split(os.pathsep)
    sys.stdout.write(open(pages[min(n, len(pages) - 1)]).read())
    sys.exit(0)
if "echo END" not in cmd:
    sys.exit(3)
p = os.path.join(os.environ["FAKE_BOXES"], f"{host}.read.{reads}")
if not os.path.exists(p):
    p = os.path.join(os.environ["FAKE_BOXES"], host + ".read")
if not os.path.exists(p):
    sys.exit(255)
sys.stdout.write(open(p).read())
'''


def run_gate(tmp_path, reads, scenes, jxs_live, layout="joint", measured="cam1 cam3 cam4 cam6 cam7", tail="",
             jxs_later=None, strih_ip=STRIH_IP, stream_ip=STREAM_IP, extra_env=None):
    """jxs_live = the live JPEG XS inputs of the strih's first read; jxs_later = those of every later read."""
    fbin = tmp_path / "bin"
    fbin.mkdir()
    (fbin / "sshpass").write_text(FAKE_SSHPASS.replace("@PY@", sys.executable))
    (fbin / "sshpass").chmod(0o755)
    boxes = tmp_path / "reads"
    boxes.mkdir()
    for host, text in reads.items():
        if isinstance(text, list):  # issue 1592: one answer per read of the host, the last one repeated
            for i, t in enumerate(text):
                (boxes / f"{host}.read.{i}").write_text(t)
            text = text[-1]
        (boxes / f"{host}.read").write_text(text)
    seq = []
    for i, live in enumerate([jxs_live] if jxs_later is None else [jxs_live, jxs_later]):
        f = tmp_path / f"jxs{i}.txt"
        f.write_text("".join(f"W:{jxs_line('18:13:05.000', n, 150)}\n" for n in live) + "HEAD:18:13:10.000\n")
        seq.append(str(f))
    (tmp_path / "scenes.json").write_text(json.dumps(scenes))
    facts_dir = layout_tree.boxes_as(layout, tmp_path / "strih-boxes")
    driver = tmp_path / "driver.sh"
    driver.write_text(f"""set -euo pipefail
. "{LIB}"
rig_pin_conformance_gate "{SCRIPTS}" pw "{strih_ip}" newlevel pw "{stream_ip}" newlevel pw "" && echo RC=0 || echo RC=$?
{tail}
""")
    env = {"PATH": f"{fbin}:/usr/bin:/bin", "HOME": str(tmp_path), "FAKE_BOXES": str(boxes),
           "FAKE_JXS": os.pathsep.join(seq), "FAKE_LOG": str(tmp_path / "ssh.log"),
           "STRIH_BOXES_DIR": str(facts_dir), "DANTESYNC_FLEET_STRIH_BOXES_DIR": str(facts_dir),
           "RIG_PIN_CAMERA_BOX_ACCEPT": f"{MAIN} {FLEET}", "RIG_PIN_SCENE_FACTS": str(tmp_path / "scenes.json"),
           "RIG_PIN_SCENE_WAIT_S": "0", "CAMERA_ACTIVE_SET": measured, "TMPDIR": str(tmp_path), **(extra_env or {})}
    r = subprocess.run(["bash", str(driver)], env=env, capture_output=True, text=True, timeout=120)
    return r, (tmp_path / "ssh.log").read_text().splitlines() if (tmp_path / "ssh.log").exists() else []


def rig_reads(**over):
    reads = {CAM_IP[c]: clean_cam(c) for c in CAMS}
    reads[STRIH_IP] = box_read(service=f"bkshading {relay_pin('strih-snv')}")
    reads[STREAM_IP] = box_read()
    reads.update(over)
    return reads


def all_cam_scenes():
    return scene_facts({f"Cam {n}": [(f"JXS cam{n} src", JXS, {"jxs_port": 7000 + n})] for n in range(1, 8)})


ALL_LIVE = [f"JXS cam{n} src" for n in range(1, 8)]


def test_the_10_12_rig_fails_the_gate_naming_box_app_live_and_pin(tmp_path):
    reads = rig_reads(**{
        CAM_IP["cam2"]: clean_cam("cam2", camera_box="1.8.25"),
        CAM_IP["cam5"]: clean_cam("cam5", camera_box="1.8.25", relay="0.2.16"),
        STRIH_IP: box_read(service="bkshading 0.2.16"),
    })
    live = [f"JXS cam{n} src" for n in (1, 3, 4, 6, 7)]
    r, dialed = run_gate(tmp_path, reads, all_cam_scenes(), live)
    out = r.stdout
    assert r.returncode == 0 and "RC=1" in out, (out, r.stderr)
    for row in (f"FAIL (pin) cam2 / camera-box: reads 1.8.25, pin {MAIN} or {FLEET}",
                f"FAIL (pin) cam5 / camera-box: reads 1.8.25, pin {MAIN} or {FLEET}",
                f"FAIL (pin) cam5 / bkshading-relay: reads 0.2.16, pin {relay_pin('cam5')}",
                f"FAIL (pin) strih-snv / bkshading-service: reads 0.2.16, pin {relay_pin('strih-snv')}"):
        assert row in out, (row, out)
    # The layout was `joint` (cam2/cam5 off it): their black scenes are named NOTEs, the pins fail the rig.
    for cam in ("2", "5"):
        assert any(ln.startswith(f"NOTE (scene) Cam {cam} / JXS cam{cam} src:") and "outside the layout" in ln
                   for ln in out.splitlines()), out
    assert not [ln for ln in out.splitlines() if ln.startswith("FAIL (scene)")], out
    assert not [ln for ln in out.splitlines() if ln.startswith("FAIL") and ("cam3 /" in ln or "Cam 3 /" in ln)]
    # Every camera camera_resolve knows is dialed (not only the measured set), plus strih + stream,
    # each ONCE for its read. The black scenes are outside the layout (NOTEs), so the strih's JPEG XS
    # log tail is read once: nothing in the layout is waiting for a sender.
    assert sorted(d for d in dialed if not d.endswith("jxs")) == sorted([*CAM_IP.values(), STRIH_IP, STREAM_IP])
    assert [d for d in dialed if d.endswith("jxs")] == [f"{STRIH_IP}  jxs"]


def test_a_rig_on_its_pins_passes(tmp_path):
    r, dialed = run_gate(tmp_path, rig_reads(), all_cam_scenes(), ALL_LIVE, layout="separate", measured="cam2 cam3 cam5")
    assert "RC=0" in r.stdout and "FAIL" not in r.stdout, (r.stdout, r.stderr)
    assert "[pin] PASS" in r.stdout
    assert [d for d in dialed if d.endswith("jxs")] == [f"{STRIH_IP}  jxs"], "a clean read is never repeated"


def test_a_sender_that_comes_up_within_the_re_reads_passes(tmp_path):
    first = [n for n in ALL_LIVE if n != "JXS cam5 src"]
    r, _ = run_gate(tmp_path, rig_reads(), all_cam_scenes(), first, layout="separate", measured="cam2 cam3 cam5",
                    jxs_later=ALL_LIVE)
    assert "RC=0" in r.stdout and "read 1 of 3" in r.stdout, (r.stdout, r.stderr)
    assert "FAIL" not in r.stdout, r.stdout


def test_an_unreachable_camera_is_a_note_outside_the_layout_and_a_fail_inside(tmp_path):
    reads = rig_reads()
    del reads[CAM_IP["cam6"]]      # a Poprad camera: outside the SNV `separate` layout
    del reads[CAM_IP["cam3"]]      # an SNV camera the layout lists
    live = [n for n in ALL_LIVE if n not in ("JXS cam6 src", "JXS cam3 src")]
    r, _ = run_gate(tmp_path, reads, all_cam_scenes(), live, layout="separate", measured="cam2 cam3 cam5")
    assert "NOTE (pin) cam6 / box: did not answer (outside the layout" in r.stdout, r.stdout
    assert "FAIL (pin) cam3 / box: did not answer, and it is in the layout" in r.stdout, r.stdout
    assert "NOTE (scene) Cam 6 / JXS cam6 src:" in r.stdout, "the Poprad camera's idle scene is no FAIL"
    assert "FAIL (scene) Cam 3 / JXS cam3 src:" in r.stdout, "the SNV camera's black scene is"
    assert "RC=1" in r.stdout


def test_the_layout_is_the_strih_cameras_and_the_measured_set_together(tmp_path):
    reads = rig_reads()
    for cam in ("cam3", "cam6", "cam7"):
        del reads[CAM_IP[cam]]
    # `separate`: strih-snv's STRIH_CAMERAS = 2 3 5. The measured set leaves cam3 out (a camera with no
    # picture, issue 1547) and measures cam7 beside them: both belong to the layout, cam6 to neither.
    r, _ = run_gate(tmp_path, reads, all_cam_scenes(), ALL_LIVE, layout="separate", measured="cam2 cam5 cam7")
    assert "FAIL (pin) cam3 / box: did not answer, and it is in the layout" in r.stdout, r.stdout
    assert "FAIL (pin) cam7 / box: did not answer, and it is in the layout" in r.stdout, r.stdout
    assert "NOTE (pin) cam6 / box: did not answer (outside the layout" in r.stdout, r.stdout


def test_the_joint_layout_grades_the_pins_of_an_answering_camera_it_leaves_out(tmp_path):
    # `joint` (issue 1569): JOINT_OFF takes cam2 and cam5 off strih-snv's lists. cam2 still answers (the TEST
    # painter, the EVENT program monitor); the issue's rule is "never a skip for a camera outside the set", so
    # its PINS are graded. Its Cam 2 scene is outside the layout: a named NOTE (ROZHODNUTE 11.12.2026: the
    # owner's "ostatne kludne mozu byt vypnute" -- on or off, a camera the event does not use never fails it).
    # cam5 does not answer: not at this venue, a NOTE.
    reads = rig_reads(**{CAM_IP["cam2"]: clean_cam("cam2", camera_box="1.8.25")})
    del reads[CAM_IP["cam5"]]
    live = [f"JXS cam{n} src" for n in (1, 3, 4, 6, 7)]
    r, _ = run_gate(tmp_path, reads, all_cam_scenes(), live, layout="joint", measured="cam1 cam3 cam4 cam6 cam7")
    assert "RC=1" in r.stdout, r.stdout
    assert f"FAIL (pin) cam2 / camera-box: reads 1.8.25, pin {MAIN} or {FLEET}" in r.stdout, r.stdout
    assert any(ln.startswith("NOTE (scene) Cam 2 / JXS cam2 src:") and "cam2 answers" in ln
               and "outside the layout" in ln for ln in r.stdout.splitlines()), r.stdout
    assert "NOTE (pin) cam5 / box: did not answer (outside the layout" in r.stdout, r.stdout
    assert "NOTE (scene) Cam 5 / JXS cam5 src:" in r.stdout, r.stdout


def test_a_joint_rig_on_its_pins_passes_and_the_event_line_names_the_black_cameras_outside_it(tmp_path):
    # 11.12.2026 by-hand read of the Saturday rig: every pin PASS, cam2 + cam5 answer (both capture ~60 fps)
    # but are off the joint layout, so their Cam 2 / Cam 5 scenes are black. That is the declared layout,
    # not a failure; the owner's EVENT confirmation still names them, so a wrong layout (10.12) is visible.
    msg = tmp_path / "discord.txt"
    msg.write_text("✅ EVENT kontrakt potvrdený\n")
    tail = f""". "{SCRIPTS / 'lib' / 'event-mode-discord-confirm.sh'}"
EVENT_ASSERT_PASS=0
EVENT_ASSERT_DISCORD_MSG_PATH="{msg}"
STRIH_IP={STRIH_IP}; STREAM_IP={STREAM_IP}; CAM_PW=pw
rig_pin_conformance_event_check "{SCRIPTS}"
echo "EVENT_ASSERT_PASS=$EVENT_ASSERT_PASS"
"""
    live = [f"JXS cam{n} src" for n in (1, 3, 4, 6, 7)]
    r, _ = run_gate(tmp_path, rig_reads(), all_cam_scenes(), live, layout="joint",
                    measured="cam1 cam3 cam4 cam6 cam7", tail=tail)
    out = r.stdout
    assert "RC=0" in out and "[pin] PASS" in out, (out, r.stderr)
    assert not [ln for ln in out.splitlines() if ln.startswith("FAIL")], out
    assert "EVENT_ASSERT_PASS=0" in out, out
    text = msg.read_text()
    assert text.splitlines()[0].startswith("✅ EVENT kontrakt"), "a PASS never puts a warning on top"
    line = next((ln for ln in text.splitlines() if "mimo zapojenia" in ln), "")
    assert "Cam 2" in line and "Cam 5" in line and "Cam 3" not in line, text


def test_the_phone_layout_line_names_only_answering_black_cameras_outside_the_layout():
    m = rpc_mod()
    rows = ["NOTE (scene) Cam 2 / JXS cam2 src: a visible JPEG XS input with 0 frames in its newest window -- "
            "black on program -- cam2 answers, but is outside the layout: not graded",
            "NOTE (scene) Cam 6 / JXS cam6 src: a visible JPEG XS input with no receive window -- nothing sends "
            "to it (black on program) -- cam6 did not answer and is outside the layout (not at this venue): "
            "not graded",
            "PASS (scene) Cam 3 / JXS cam3 src: 150 frames in the newest JPEG XS window"]
    line = m.layout_line(rows)
    assert "mimo zapojenia" in line and "Cam 2" in line, line
    assert "Cam 6" not in line and "Cam 3" not in line, "a box that is not at the venue is not news"
    assert m.layout_line(rows[1:]) == ""


def test_a_black_camera_scene_alone_fails_the_gate(tmp_path):
    live = [n for n in ALL_LIVE if n != "JXS cam2 src"]
    r, dialed = run_gate(tmp_path, rig_reads(), all_cam_scenes(), live, layout="separate", measured="cam2 cam3 cam5")
    assert "RC=1" in r.stdout and "[pin] FAIL" in r.stdout, r.stdout
    # The strih's bounded JPEG XS log tail is re-read while only senders that may still be starting fail
    # (3 reads by default), and the final verdict is still a FAIL.
    assert [d for d in dialed if d.endswith("jxs")] == [f"{STRIH_IP}  jxs"] * 3
    assert r.stdout.count("re-reading in 0 s") == 2, r.stdout
    assert not [ln for ln in r.stdout.splitlines() if ln.startswith("FAIL (pin)")], "every box is on its pins"
    assert "FAIL (scene) Cam 2 / JXS cam2 src:" in r.stdout, r.stdout


def vswitcher_page(tmp_path, name, **signals):
    f = tmp_path / name
    f.write_text(json.dumps([{"camera": c, "way": "jpeg-xs", "signal": s, "shown": 900 if s == "ok" else 0}
                             for c, s in signals.items()]))
    return str(f)


def vswitcher_gate(tmp_path, *pages, **kw):
    """The gate on a strih whose OBS is off: nothing may be read from it (no scene facts are given)."""
    return run_gate(tmp_path, rig_reads(**kw), {}, [], layout="separate", measured="cam2 cam3 cam5",
                    extra_env={"RIG_PIN_SCENE_FACTS": "", "FAKE_VSWITCHER": os.pathsep.join(pages)})


def test_where_vswitcher_cuts_its_cameras_are_graded_and_not_the_scenes_of_the_obs(tmp_path):
    r, _ = vswitcher_gate(tmp_path, vswitcher_page(tmp_path, "a", cam2="ok", cam3="ok", cam5="ok"))
    assert "RC=0" in r.stdout and "[pin] PASS" in r.stdout, r.stdout + r.stderr
    assert "PASS (scene) Cam 5 / vswitcher: " in r.stdout


@pytest.mark.parametrize("signals, cam", [
    ({"cam2": "ok", "cam3": "ok", "cam5": "lost"}, "Cam 5"),
    ({"cam2": "ok", "cam3": "ok"}, "Cam 5"),
])
def test_a_camera_that_vswitcher_does_not_get_fails(tmp_path, signals, cam):
    r, _ = vswitcher_gate(tmp_path, vswitcher_page(tmp_path, "a", **signals))
    assert "RC=1" in r.stdout and "FAIL (scene) %s / vswitcher: " % cam in r.stdout, r.stdout + r.stderr


def test_a_camera_that_comes_back_to_vswitcher_within_the_re_reads_passes(tmp_path):
    r, _ = vswitcher_gate(tmp_path, vswitcher_page(tmp_path, "a", cam2="lost", cam3="ok", cam5="ok"),
                          vswitcher_page(tmp_path, "b", cam2="ok", cam3="ok", cam5="ok"))
    assert "RC=0" in r.stdout and r.stdout.count("re-reading in 0 s") == 1, r.stdout + r.stderr


def test_a_page_of_vswitcher_that_cannot_be_read_fails_closed(tmp_path):
    bad = tmp_path / "bad"
    bad.write_text("<html>")
    r, _ = vswitcher_gate(tmp_path, str(bad))
    assert "RC=1" in r.stdout and "FAIL (scene) strih / cameras: " in r.stdout, r.stdout + r.stderr


def test_a_missing_strih_or_stream_address_fails_closed(tmp_path):
    r, dialed = run_gate(tmp_path, rig_reads(), all_cam_scenes(), ALL_LIVE, layout="separate",
                         measured="cam2 cam3 cam5", stream_ip="")
    assert "RC=1" in r.stdout, r.stdout
    assert "FAIL (pin) stream / box: not read: no stream address was given" in r.stdout, r.stdout


def test_another_venue_s_strih_is_refused_before_any_box_is_dialed(tmp_path):
    pp = re.search(r"^STRIH_IP=(\S+)$", (SCRIPTS / "strih-boxes" / "strih-pp.env").read_text(), re.M).group(1)
    r, dialed = run_gate(tmp_path, rig_reads(), all_cam_scenes(), ALL_LIVE, layout="separate",
                         measured="cam2 cam3 cam5", strih_ip=pp)
    assert "RC=1" in r.stdout, r.stdout
    assert "FAIL (pin) strih-pp / gate: " in r.stdout and "strih-snv" in r.stdout, r.stdout
    assert dialed == [], "the home rig's camera addresses are never graded against another venue"


def test_the_strih_scene_read_is_bounded(tmp_path):
    fifo = tmp_path / "never-written"
    os.mkfifo(fifo)  # opening it blocks forever: a hung obs-websocket read stand-in
    r, _ = run_gate(tmp_path, rig_reads(), all_cam_scenes(), ALL_LIVE, layout="separate", measured="cam2 cam3 cam5",
                    extra_env={"RIG_PIN_SCENE_FACTS": str(fifo), "RIG_PIN_SCENE_READ_TIMEOUT": "2"})
    assert "RC=1" in r.stdout, r.stdout
    assert "FAIL (scene) strih / scenes: the strih OBS scene read did not finish within 2 s" in r.stdout, r.stdout


def test_the_strih_shading_service_is_read_from_the_running_service_first(tmp_path):
    r = subprocess.run(["bash", "-c", '. "$1"; rig_pin_read_cmd', "x", str(LIB)], capture_output=True, text=True)
    cmd = r.stdout
    fbin = tmp_path / "bin"
    fbin.mkdir()
    (fbin / "curl").write_text("#!/bin/sh\n"
                               "case \"$*\" in *127.0.0.1:8770/api/version*) "
                               "printf '{\"name\":\"bkshading\",\"version\":\"0.2.16\"}' ;; *) exit 7 ;; esac\n")
    (fbin / "curl").chmod(0o755)
    run = subprocess.run(["bash", "-c", cmd], capture_output=True, text=True, timeout=60,
                         env={"PATH": f"{fbin}:/usr/bin:/bin"})
    assert "bkshading-service=bkshading 0.2.16" in run.stdout, run.stdout
    # the TOP-LEVEL "version" key, as verify item 31 reads it: a nested one after it is never taken
    (fbin / "curl").write_text("#!/bin/sh\n"
                               "printf '{\"version\":\"0.2.16\",\"build\":{\"version\":\"9.9.9\"}}'\n")
    nested = subprocess.run(["bash", "-c", cmd], capture_output=True, text=True, timeout=60,
                            env={"PATH": f"{fbin}:/usr/bin:/bin"})
    assert "bkshading-service=bkshading 0.2.16" in nested.stdout, nested.stdout
    (fbin / "curl").write_text("#!/bin/sh\nexit 7\n")
    down = subprocess.run(["bash", "-c", cmd], capture_output=True, text=True, timeout=60,
                          env={"PATH": f"{fbin}:/usr/bin:/bin"})
    line = next(ln for ln in down.stdout.splitlines() if ln.startswith("bkshading-service="))
    assert "0.2.16" not in line and "9.9.9" not in line, "a dead service never leaks a version into the read"
    assert line == "bkshading-service=absent" or Path("/opt/bkshading/bkshading").exists(), line


def test_the_event_check_fails_the_switch_and_puts_the_line_on_top_of_the_phone_message(tmp_path):
    msg = tmp_path / "discord.txt"
    msg.write_text("✅ EVENT kontrakt potvrdený\n")
    tail = f""". "{SCRIPTS / 'lib' / 'event-mode-discord-confirm.sh'}"
EVENT_ASSERT_PASS=0
EVENT_ASSERT_DISCORD_MSG_PATH="{msg}"
STRIH_IP={STRIH_IP}; STREAM_IP={STREAM_IP}; CAM_PW=pw
rig_pin_conformance_event_check "{SCRIPTS}"
echo "EVENT_ASSERT_PASS=$EVENT_ASSERT_PASS"
"""
    reads = rig_reads(**{CAM_IP["cam2"]: clean_cam("cam2", camera_box="1.8.25")})
    r, _ = run_gate(tmp_path, reads, all_cam_scenes(), ALL_LIVE, layout="separate", measured="cam2 cam3 cam5",
                    tail=tail)
    assert "EVENT_ASSERT_PASS=1" in r.stdout, (r.stdout, r.stderr)
    first = msg.read_text().splitlines()[0]
    assert first.startswith("⚠️ Verzie appiek v rigu NESEDIA") and "cam2 camera-box má 1.8.25" in first, first
    assert "EVENT kontrakt" in msg.read_text()


def test_the_read_command_is_one_bounded_read_ending_in_end(tmp_path):
    r = subprocess.run(["bash", "-c", '. "$1"; rig_pin_read_cmd', "x", str(LIB)], capture_output=True, text=True)
    cmd = r.stdout
    assert r.returncode == 0 and cmd.rstrip().endswith("echo END;"), cmd
    for key in ("camera-box=", "relay=", "dsync=", "intercom-cambox=", "bkshading-service="):
        assert key in cmd, key
    for stop in ("systemctl stop", "systemctl restart", "remount", "rm -"):
        assert stop not in cmd, stop
    fbin = tmp_path / "bin"
    fbin.mkdir()
    (fbin / "dantesync").write_text("#!/bin/sh\necho 'dantesync 1.20.0'\n")
    (fbin / "dantesync").chmod(0o755)
    run = subprocess.run(["bash", "-c", cmd], capture_output=True, text=True, timeout=60,
                         env={"PATH": f"{fbin}:/usr/bin:/bin"})
    assert run.stdout.rstrip().endswith("END"), run.stdout
    assert "dsync=dantesync 1.20.0" in run.stdout, "a box still on the pre-rename binary names its version"
    (fbin / "dsync").write_text("#!/bin/sh\necho 'dantesync 1.35.20'\n")
    (fbin / "dsync").chmod(0o755)
    both = subprocess.run(["bash", "-c", cmd], capture_output=True, text=True, timeout=60,
                          env={"PATH": f"{fbin}:/usr/bin:/bin"})
    assert "dsync=dantesync 1.35.20" in both.stdout, "the renamed binary wins over a leftover dantesync"
    tools = tmp_path / "tools"
    tools.mkdir()
    for tool in ("timeout", "tail", "head", "findmnt", "sed"):
        real = next((Path(d) / tool for d in ("/usr/bin", "/bin") if (Path(d) / tool).exists()), None)
        if real:
            (tools / tool).symlink_to(real)
    bare = subprocess.run(["/bin/bash", "-c", cmd], capture_output=True, text=True, timeout=60,
                          env={"PATH": str(tools)})
    assert "dsync=absent" in bare.stdout and bare.stdout.rstrip().endswith("END"), bare.stdout


# ------------------------------------------------------------------------------------------------
# The two call sites, each ONE sourced-helper call (.claude/rules/static-anchor-tests.md).

def test_rig_mode_event_runs_the_gate_after_the_contract_verdict():
    s = (SCRIPTS / "rig-mode.sh").read_text()
    assert s.count('. "$RIG_MODE_DIR/lib/rig-pin-conformance.sh"') == 1
    start = s.index("event_mode_assert() {")
    body = s[start:s.index("\n}\n", start)]
    call = body.index('\n  rig_pin_conformance_event_check "$here"\n')
    assert body.index('echo "$EVENT_ASSERT_SUMMARY"') < call < body.index('rm -f "$facts_json"'), body[-800:]
    assert s.count("rig_pin_conformance_event_check") == 1


def test_the_e2e_runs_the_gate_in_the_0_8_preflight_after_the_aligns():
    s = (SCRIPTS / "recording-e2e.sh").read_text()
    assert s.count('. "$HERE/lib/rig-pin-conformance.sh"') == 1
    call = ('\nrig_pin_conformance_gate "$HERE" "$CAM_PW" "$STRIH" "$STRIH_USER" "$STRIH_PW" "$STREAM" '
            '"$STREAM_USER" "$STREAM_PW" "${OBS_PASSWORD:-}" || exit 1\n')
    assert s.count(call) == 1, "one bare column-0 call whose FAIL ends the run"
    at = s.index(call)
    assert s.index('frame_probe_parity_align_before_gate "cam2=root@$PAINTER_IP"') < at
    assert at < s.index("--frame-probe-only") and at < s.index("StartRecord on strih")
    assert s.count("rig_pin_conformance_gate") == 1
