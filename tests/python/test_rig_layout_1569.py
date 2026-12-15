"""Issue 1569: scripts/rig-layout.sh, the switch between the two rig layouts.

`separate` (today: strih-snv has cameras 2 3 5, strih-pp 1 4 6 7) and `joint` (all seven on strih-snv, none on
strih-pp). The switch edits the camera facts and the generated node list in the repository, nothing else. In
`joint` every camera reaches strih-snv over JPEG XS (owner 1.12.2026, no joint camera over NDI): the moved 1, 4,
6, 7 keep their ports and their camboxes send to strih-snv. The cameras in rig_layout.JOINT_OFF (cam2 and cam5
since 1.12.2026 ~17:20, owner: "Na zajtra musia byt funkcne kamery 13467"; cam7 before that) are on no strih in
`joint`: no list names them, their cambox gets no JPEG XS target and nothing measures them.
The default measured set (CAMERA_ACTIVE_SET) is strih-snv's cameras, so it follows the layout.
Every run of it here works on a temporary copy of scripts/. The consumers of the facts are read in both
layouts through the repository's real code, with the fact directory of that layout.

Tier-0: no box and no network.
"""
import json
import os
import pathlib
import shutil
import subprocess
import sys

import pytest

REPO = pathlib.Path(__file__).resolve().parents[2]
SCRIPTS = REPO / "scripts"
BOXES = SCRIPTS / "strih-boxes"
CAMS = [f"cam{n}" for n in range(1, 8)]

sys.path.insert(0, str(SCRIPTS))
import rig_layout  # noqa: E402
from rig_layout_tree_1569 import boxes_as, committed_layout  # noqa: E402
# issue 1584: the SNV boxes' addresses are read from their facts (the renumber), never typed here.
from snv_facts_1584 import STREAM_SNV, STRIH_SNV  # noqa: E402

PP_RELAYS = ("1=sbc-relay@register:cam1-shading 4=sbc-relay@register:cam4-shading "
             "6=cambox-relay@10.77.9.66:8771 7=cambox-relay@10.77.9.67:8771")
SNV_TARGETS = {"cam2": f"{STRIH_SNV}:7002", "cam3": f"{STRIH_SNV}:7003", "cam5": f"{STRIH_SNV}:7000"}
PP_PORTS = {"cam1": 7001, "cam4": 7004, "cam6": 7006, "cam7": 7007}
OFF = [f"cam{n}" for n in rig_layout.JOINT_OFF]  # on no strih in `joint`
JOINT_CAMS = [c for c in CAMS if c not in OFF]
TARGETS = {
    "separate": SNV_TARGETS | {c: f"10.77.8.202:{p}" for c, p in PP_PORTS.items()},
    # every joint camera over JPEG XS; a camera left out is on no venue, so its cambox targets none
    "joint": {c: "none" if c in OFF else t
              for c, t in (SNV_TARGETS | {c: f"{STRIH_SNV}:{p}" for c, p in PP_PORTS.items()}).items()},
}
DEFAULT_SET = {"separate": "cam2 cam3 cam5", "joint": " ".join(JOINT_CAMS)}


def test_the_joint_layout_leaves_cam2_and_cam5_out():
    assert rig_layout.JOINT_OFF == ("2", "5"), (
        'owner 1.12.2026 ~17:20, "Na zajtra musia byt funkcne kamery 13467": cam2 and cam5 off, cam1 cam3 cam4 '
        "cam6 cam7 on strih-snv; the 2.12.2026 6-camera measurement (E2E 46836302239) failed under the event load")
    assert JOINT_CAMS == ["cam1", "cam3", "cam4", "cam6", "cam7"]


def _env(boxes=None, **over):
    """No STRIH_* / OBS_FLEET* / ... of the caller. A `reach` camera is probed for real (a name lookup, then a
    connection to its port 22) unless a test says otherwise, so every process here starts with both of those
    seams stubbed to fail. An EMPTY OBS_FLEET_HOME is the same as an unset one, it never turns the probe off."""
    drop = ("STRIH_", "DANTESYNC_", "OBS_FLEET", "CAMERA_", "CAMBOX_", "FRAME_PROBE_", "VERIFY_")
    env = {k: v for k, v in os.environ.items() if not k.startswith(drop)}
    env.update(OBS_FLEET_RESOLVE_CMD="/bin/false", OBS_FLEET_STATUS_PROBE_CMD="/bin/false")
    if boxes:
        env.update(STRIH_BOXES_DIR=str(boxes), DANTESYNC_FLEET_STRIH_BOXES_DIR=str(boxes))
    env.update(over)
    return env


def _bash(body, *args, boxes=None, **over):
    return subprocess.run(["bash", "-c", "set -euo pipefail\n" + body, "harness", *args], cwd=REPO, timeout=120,
                          env=_env(boxes, **over), capture_output=True, text=True, stdin=subprocess.DEVNULL)


@pytest.fixture(params=["separate", "joint"])
def layout(request, tmp_path):
    """(name, fact directory) of each layout."""
    return request.param, boxes_as(request.param, tmp_path / "strih-boxes")


@pytest.fixture
def joint(tmp_path):
    return boxes_as("joint", tmp_path / "joint-boxes")


def _ok(r):
    assert r.returncode == 0, r.stdout + r.stderr
    return r.stdout


# --- the repository and the table ------------------------------------------------------------------------

def test_the_committed_facts_are_exactly_one_layout_and_check_passes():
    assert committed_layout() in ("separate", "joint")
    r = subprocess.run([str(SCRIPTS / "rig-layout.sh"), "check"], capture_output=True, text=True, env=_env())
    assert _ok(r) == f"{committed_layout()}: OK\n"


def test_the_layouts_declare_the_approved_values(layout):
    name, boxes = layout
    facts = {b: rig_layout.fact_values((boxes / f"{b}.env").read_bytes(), b) for b in ("strih-snv", "strih-pp")}
    want = {
        "separate": {
            # issue 1589 (owner 13.12.2026): the separate rig caps no camera input (the 4 is the joint rig's)
            "strih-snv": ("2 3 5", "direct", "3=sbc-relay@register:cam3-shading", "2:7002 3:7003 5:7000", "70", "0",
                          "on"),
            "strih-pp": ("1 4 6 7", "10.76.9", PP_RELAYS, "1:7001 4:7004 6:7006 7:7007", "70", "0", "on"),
        },
        "joint": {
            # Owner 1.12.2026: every joint camera on JPEG XS ("AKE NDI KAMERY!!!"), and the joint rig is
            # cameras 1 3 4 6 7 ("Na zajtra musia byt funkcne kamery 13467"): cam2 and cam5 off.
            "strih-snv": (
                "1 3 4 6 7", "direct",
                "1=sbc-relay@register:cam1-shading 3=sbc-relay@register:cam3-shading "
                "4=sbc-relay@register:cam4-shading 6=cambox-relay@10.77.9.66:8771 7=cambox-relay@10.77.9.67:8771",
                "1:7001 3:7003 4:7004 6:7006 7:7007", "70", "4", "on"),
            "strih-pp": ("none",) * 7,
        },
    }[name]
    assert facts == {box: dict(zip(rig_layout.KEYS, values)) for box, values in want.items()}


AUDIO_OFFSETS = {
    # issue 1553 (owner 9.12.2026, comment 7553152348): a strih camera's one more frame of reserve (pin 36 -> 70) is
    # aligned by moving the AUDIO by the same 34 ms, never by shrinking a resend reserve: the strih's own program
    # audio (its recording, its NDI outputs) and its venue stream box's program audio. A strih with no camera (strih-pp
    # in `joint`) has nothing to compensate, so strih-pp keeps none and stream-pp its 277.
    "separate": {"strih-snv": "34", "strih-pp": "34", "stream-snv": "147", "stream-pp": "311"},
    "joint": {"strih-snv": "34", "strih-pp": "none", "stream-snv": "147", "stream-pp": "277"},
}


def _audio_offset(boxes, box):
    lines = [ln for ln in (boxes / f"{box}.env").read_text().splitlines()
             if ln.startswith("STRIH_PROGRAM_AUDIO_SYNC_MS=")]
    assert len(lines) == 1, box
    return lines[0].split("=", 1)[1]


def test_the_layouts_declare_the_audio_offsets(layout):
    name, boxes = layout
    assert {box: _audio_offset(boxes, box) for box in AUDIO_OFFSETS[name]} == AUDIO_OFFSETS[name]
    # the joint program's sound comes through dsg, 120 ms later than the SNV mix (12.12.2026, on air): the PICTURE
    # waits for it, four whole frames, never the audio offset. stream-pp's picture pin has no layout.
    for box, pin in (("stream-snv", {"separate": "893", "joint": "1026"}[name]), ("stream-pp", "100")):
        assert [ln for ln in (boxes / f"{box}.env").read_text().splitlines()
                if ln.startswith("STRIH_JXS_PROGRAM_PIN_MS=")] == [f"STRIH_JXS_PROGRAM_PIN_MS={pin}"], box


def test_the_audio_moves_by_exactly_the_added_camera_frame():
    reserve = int(rig_layout.SEPARATE["strih-pp"]["STRIH_JXS_CAMERA_PIN_MS"]) - 36   # pin_for_frames(3, 1) = 36
    assert reserve == 34
    sep, joint = AUDIO_OFFSETS["separate"], AUDIO_OFFSETS["joint"]
    assert int(sep["stream-pp"]) - int(joint["stream-pp"]) == reserve
    assert int(sep["strih-pp"]) == int(sep["strih-snv"]) == reserve


def test_joint_puts_every_camera_on_jpeg_xs_with_the_port_it_has():
    """Owner 1.12.2026: no joint camera arrives over NDI. Every camera's JPEG XS entry moves to strih-snv with
    the port its own strih declares (a different strih-pp port moves along unchanged), so each camera keeps one
    input. strih-snv's pin and dev1 network stay; a different strih-pp pin is never taken, never refused."""
    other = {box: dict(facts) for box, facts in rig_layout.SEPARATE.items()}
    other["strih-pp"]["STRIH_JXS_CAMERAS"] = "1:7101 4:7104 6:7106 7:7107"
    other["strih-pp"]["STRIH_JXS_CAMERA_PIN_MS"] = "37"
    joined = rig_layout.joint_of(other, off=())["strih-snv"]
    assert joined["STRIH_JXS_CAMERAS"] == "1:7101 2:7002 3:7003 4:7104 5:7000 6:7106 7:7107"
    assert joined["STRIH_CAMERAS"] == "1 2 3 4 5 6 7"
    assert [e.split(":")[0] for e in joined["STRIH_JXS_CAMERAS"].split()] == joined["STRIH_CAMERAS"].split(), (
        "every camera on strih-snv has a JPEG XS input, none is left on NDI")
    for key in ("STRIH_JXS_CAMERA_PIN_MS", "STRIH_CAMERA_DEV1_NET"):
        assert joined[key] == rig_layout.SEPARATE["strih-snv"][key], key
    # issue 1589: the many-camera joint strih caps its camera inputs, the separate one does not
    assert joined["STRIH_JXS_CAMERA_MAX_BPP"] == rig_layout.JOINT_CAMERA_MAX_BPP


def test_a_camera_left_out_is_on_no_list_of_either_box_and_comes_back_with_its_port():
    """JOINT_OFF takes a camera out of every list of both boxes (cameras, relays, JPEG XS); an empty JOINT_OFF
    brings it back with its relay and its JPEG XS port. Nothing else moves."""
    for off, gone in ((("7",), "7"), (("4",), "4"), (("1", "6"), "1 6")):
        joined = rig_layout.joint_of(rig_layout.SEPARATE, off=off)
        for box in ("strih-snv", "strih-pp"):
            for key in ("STRIH_CAMERAS", "STRIH_BKSHADING_RELAYS", "STRIH_JXS_CAMERAS"):
                names = [e.replace("=", ":").split(":")[0] for e in joined[box][key].split() if e != "none"]
                assert not set(names) & set(gone.split()), (off, box, key)
        back = rig_layout.joint_of(rig_layout.SEPARATE, off=())["strih-snv"]
        for n in gone.split():
            assert n in back["STRIH_CAMERAS"].split()
            port = dict(e.split(":") for e in rig_layout.SEPARATE["strih-pp" if n in "1467" else "strih-snv"][
                "STRIH_JXS_CAMERAS"].split())[n]
            assert f"{n}:{port}" in back["STRIH_JXS_CAMERAS"].split(), n
        full = {k: v.split() for k, v in back.items()}
        cut = {k: v.split() for k, v in joined["strih-snv"].items()}
        for key in ("STRIH_CAMERAS", "STRIH_BKSHADING_RELAYS", "STRIH_JXS_CAMERAS"):
            assert cut[key] == [e for e in full[key] if e.replace("=", ":").split(":")[0] not in off], key
    committed = rig_layout.LAYOUTS["joint"]["strih-snv"]
    for n in rig_layout.JOINT_OFF:  # the owner's ruling (test_the_joint_layout_leaves_cam2_and_cam5_out)
        assert n not in committed["STRIH_CAMERAS"].split(), n
        for key in ("STRIH_BKSHADING_RELAYS", "STRIH_JXS_CAMERAS"):
            assert n not in [e.replace("=", ":").split(":")[0] for e in committed[key].split()], (n, key)
    back = rig_layout.joint_of(rig_layout.SEPARATE, off=())["strih-snv"]
    assert back["STRIH_JXS_CAMERAS"] == "1:7001 2:7002 3:7003 4:7004 5:7000 6:7006 7:7007"
    assert back["STRIH_BKSHADING_RELAYS"].endswith(" 7=cambox-relay@10.77.9.67:8771")


def test_only_the_declared_values_differ_between_the_layouts(tmp_path):
    a, b = boxes_as("separate", tmp_path / "a"), boxes_as("joint", tmp_path / "b")
    assert sorted(p.name for p in a.iterdir()) == sorted(p.name for p in b.iterdir())
    changed = set()
    for f in a.iterdir():
        old, new = f.read_bytes().split(b"\n"), (b / f.name).read_bytes().split(b"\n")
        assert len(old) == len(new), f.name
        for x, y in zip(old, new):
            if x != y:
                assert x.split(b"=")[0] == y.split(b"=")[0]
                changed.add((f.stem, x.split(b"=")[0].decode()))
    assert changed == {("strih-pp", k) for k in rig_layout.KEYS} | {
        ("strih-snv", k) for k in ("STRIH_CAMERAS", "STRIH_BKSHADING_RELAYS", "STRIH_JXS_CAMERAS",
                                   # issue 1589: the joint rig's camera cap
                                   "STRIH_JXS_CAMERA_MAX_BPP")} | {
        # issue 1553: strih-pp's own program audio offset and stream-pp's follow strih-pp's cameras
        ("strih-pp", rig_layout.AUDIO_KEY), ("stream-pp", rig_layout.AUDIO_KEY),
        # the stream picture waits for the dsg sound in `joint` (12.12.2026)
        ("stream-snv", "STRIH_JXS_PROGRAM_PIN_MS")}


# --- the loader -------------------------------------------------------------------------------------------

LOAD = '. scripts/lib/strih-box-facts.sh\nstrih_box_load "$1"\n'


def test_every_box_loads_in_both_layouts(layout):
    for box in ("strih-snv", "strih-pp", "stream-snv", "stream-pp"):
        _ok(_bash(LOAD, box, boxes=layout[1]))


def _with(boxes, box, **facts):
    f = boxes / f"{box}.env"
    lines = f.read_text().splitlines()
    for key, value in facts.items():
        i = [n for n, ln in enumerate(lines) if ln.startswith(key + "=")]
        assert len(i) == 1, key
        lines[i[0]] = f"{key}={value}"
    f.write_text("\n".join(lines) + "\n")


@pytest.mark.parametrize("key", rig_layout.KEYS)
def test_a_strih_without_cameras_keeps_no_other_camera_fact(joint, key):
    """Each fact alone put back to its `separate` value: the strih is half empty and is refused by name."""
    _with(joint, "strih-pp", **{key: rig_layout.SEPARATE["strih-pp"][key]})
    r = _bash(LOAD, "strih-pp", boxes=joint)
    assert r.returncode != 0, f"{key} alone must not load"
    if key == "STRIH_CAMERAS":  # cameras with no way to dial them
        assert "STRIH_CAMERA_DEV1_NET" in r.stderr, r.stderr
    else:
        assert f"{key} '{rig_layout.SEPARATE['strih-pp'][key]}' must be none while STRIH_CAMERAS is none" in r.stderr


@pytest.mark.parametrize("value", ["", "none 1", "1 none", "NONE", "0", "01", "1 1", "1,4"])
def test_a_malformed_camera_list_is_still_refused(joint, value):
    _with(joint, "strih-pp", STRIH_CAMERAS=value)
    r = _bash(LOAD, "strih-pp", boxes=joint)
    assert r.returncode != 0 and "STRIH_CAMERAS" in r.stderr, r.stderr


# --- camera -> strih ---------------------------------------------------------------------------------------

def test_each_camera_has_one_strih_one_target_and_one_port(layout):
    name, boxes = layout
    out = _ok(_bash('. scripts/lib/cambox-jxs-target.sh\n'
                    'for c in "$@"; do echo "$c $(cambox_jxs_target "$c") $(remote_log_sink_ip "$c") '
                    '$(remote_log_camera_venue "$c")"; done', *CAMS, boxes=boxes))
    rows = {c: rest for c, *rest in (line.split() for line in out.splitlines())}
    # issue 1569: the cambox target names strih.lan; TARGETS keeps which venue strih (by its IP) resolves it
    assert {c: r[0] for c, r in rows.items()} == {
        c: (t if t == "none" else "strih.lan:" + t.split(":")[1]) for c, t in TARGETS[name].items()}
    off = OFF if name == "joint" else []
    for cam in off:  # on no strih: no JPEG XS target, and the log lookups refuse it by name
        assert rows.pop(cam) == ["none"], cam
        for fn in ("remote_log_sink_ip", "remote_log_camera_venue"):
            r = _bash('. scripts/lib/cambox-jxs-target.sh\n"$1" "$2"', fn, cam, boxes=boxes)
            assert r.returncode == 1 and r.stdout == "" and f"lists {cam} in STRIH_CAMERAS" in r.stderr, (fn, cam)
    jxs = [r[0] for r in rows.values() if r[0] != "none"]
    assert len(set(jxs)) == len(jxs), "no two cameras share a target"
    for cam, (target, sink, venue) in rows.items():
        if target != "none":
            assert target.split(":")[0] == "strih.lan", "issue 1569: the target names the venue strih by name"
            assert sink == TARGETS[name][cam].split(":")[0], "one strih: the log sink is the JPEG XS target's box"
        assert sink == (STRIH_SNV if name == "joint" or cam in SNV_TARGETS else "10.77.8.202"), cam
        assert venue == {STRIH_SNV: "snv", "10.77.8.202": "pp"}[sink], cam
    listed = [n for f in ("strih-snv", "strih-pp")
              for n in rig_layout.fact_values((boxes / f"{f}.env").read_bytes(), f)["STRIH_CAMERAS"].split()
              if n != "none"]
    assert sorted(listed) == sorted(c[3:] for c in CAMS if c not in off)
    if name == "joint":
        assert "none" not in [r[0] for r in rows.values()], "every listed joint camera is on JPEG XS"


def test_a_camera_on_two_strih_boxes_is_refused_by_every_lookup(joint):
    relays = "1=sbc-relay@register:cam1-shading"
    _with(joint, "strih-pp", STRIH_CAMERAS="1", STRIH_CAMERA_DEV1_NET="10.76.9", STRIH_JXS_CAMERAS="1:7001",
          STRIH_JXS_CAMERA_PIN_MS="36", STRIH_JXS_CAMERA_MAX_BPP="0", STRIH_JXS_CAMERA_RESEND="on",
          STRIH_BKSHADING_RELAYS=relays)
    _ok(_bash(LOAD, "strih-pp", boxes=joint))  # each file on its own is fine
    for fn in ("cambox_jxs_target", "remote_log_sink_ip", "remote_log_camera_venue"):
        r = _bash('. scripts/lib/cambox-jxs-target.sh\n"$1" cam1', fn, boxes=joint)
        assert r.returncode != 0 and r.stdout == "" and "cam1 is listed by two strih fact files" in r.stderr, fn
    r = _bash(". scripts/lib/dantesync-fleet.sh\ndantesync_fleet_venue_camera_rows snv", boxes=joint)
    assert r.returncode != 0 and "cam1|" not in r.stdout and "two venue fact files" in r.stderr
    r = subprocess.run([sys.executable, "-B", str(SCRIPTS / "video_nodes.py"), "print"], env=_env(joint),
                       capture_output=True, text=True)
    assert r.returncode != 0 and "cam1 is listed by" in r.stderr
    with pytest.raises(rig_layout.LayoutError, match="cam1 is listed by two strih fact files"):
        rig_layout.gather(REPO, joint, CAMS)


# --- the consumers -----------------------------------------------------------------------------------------

def test_the_dsync_fleet_rows_follow_the_layout_in_bash_and_python(layout):
    name, boxes = layout
    out = _ok(_bash(". scripts/lib/dantesync-fleet.sh\ndantesync_fleet_rows", boxes=boxes))
    home = [f"cam{n}|10.77.9.6{n}|linux|video|always|root|" for n in range(1, 8)]
    away = {f"cam{n}": f"cam{n}|10.76.9.6{n}|linux|video-pp|reach|root|" for n in (1, 4, 6, 7)}
    # issue 1588: a camera on no strih is a home `reach` row, never left out of the dsync fleet
    want = ([r.replace("|always|", "|reach|") if r.split("|")[0] in OFF else r for r in home] if name == "joint"
            else [away.get(row.split("|")[0], row) for row in home])
    assert [ln for ln in out.splitlines() if ln.startswith("cam")] == want
    assert "strih-pp|" in out, "strih-pp itself stays in the fleet"
    py = subprocess.run([sys.executable, "-B", "-c", "import sys; sys.path.insert(0, 'scripts')\n"
                         "import dantesync_fleet as d; print('\\n'.join(d.rows()))"],
                        cwd=REPO, env=_env(boxes), capture_output=True, text=True)
    assert _ok(py) == out


def test_the_grandmaster_of_each_camera_follows_its_strih(layout):
    name, boxes = layout
    marked = boxes / "strih-pp.env"  # both venues use one name today: give PP its own to tell them apart
    _with(boxes, marked.stem, STRIH_DANTE_GM="pp-clock.test")
    snv = next(ln for ln in (boxes / "strih-snv.env").read_text().splitlines() if ln.startswith("STRIH_DANTE_GM="))
    cams = JOINT_CAMS if name == "joint" else CAMS
    out = _ok(_bash('. scripts/lib/dantesync-fleet.sh\nfor c in "$@"; do dantesync_fleet_camera_gm_host "$c"; done',
                    *cams, boxes=boxes)).split()
    moved = "pp-clock.test" if name == "separate" else snv.split("=")[1]
    assert out == [moved if c in PP_PORTS else snv.split("=")[1] for c in cams]
    for cam in (OFF if name == "joint" else []):  # on no strih: no grandmaster, refused, never a guess
        r = _bash('. scripts/lib/dantesync-fleet.sh\ndantesync_fleet_camera_gm_host "$1"', cam, boxes=boxes)
        assert r.returncode != 0 and r.stdout == "", cam


def _source(name):
    """The E2E source of the layout's default set: cam5 (the test camera's USB-C, CAMERA_TEST_CAMERA_BOX) while
    it is measured, else the first strih-routable camera of the set (cam2, the painter, never is one)."""
    cams = DEFAULT_SET[name].split()
    return "cam5" if "cam5" in cams else next(c for c in cams if c != "cam2")


def test_the_default_measured_set_is_the_home_strihs_cameras(layout):
    """CAMERA_ACTIVE_SET defaults to strih-snv's STRIH_CAMERAS: the E2E, the CI deploy, deploy-fleet and
    verify-fleet cover exactly the cameras on the home rig. The source is cam5 (the test camera's USB-C) while
    the layout measures it, else the first strih-routable camera (`joint` leaves cam5 out since 1.12.2026), and
    the sweep opens on it."""
    name, boxes = layout
    out = _ok(_bash('. scripts/camera-set.sh\necho "$CAMERA_ACTIVE_SET|$CAMERA_ALIGN_SET|$(camera_source_box)|'
                    '$(camera_active_secondary_set)|$(camera_active_sweep_pairs)"', boxes=boxes))
    src, at = _source("joint"), JOINT_CAMS.index(_source("joint"))
    joint = [
        " ".join(JOINT_CAMS),
        " ".join(c for c in CAMS if c in JOINT_CAMS + ["cam3"] and c != "cam2"),  # cam3 + every routable camera
        src,
        " ".join(c for c in JOINT_CAMS if c not in (src, "cam2")),  # the secondary cameras
        " ".join(f"Cam {c[3:]}:CAM{c[3:]}" for c in JOINT_CAMS[at:] + JOINT_CAMS[:at]),  # the sweep opens on src
    ]
    want = {
        "separate": "cam2 cam3 cam5|cam3 cam5|cam5|cam3|Cam 5:CAM5 Cam 2:CAM2 Cam 3:CAM3",
        "joint": "|".join(joint),
    }[name]
    assert out == want + "\n"
    out = _ok(_bash('. scripts/lib/dantesync-fleet.sh\necho "[$(dantesync_fleet_away_venues)]"', boxes=boxes))
    assert out == ("[pp]\n" if name == "separate" else "[]\n"), "no other venue has a camera in joint"


def test_the_python_mirrors_read_the_same_default(layout):
    """The five standalone python scripts that self-default CAMERA_ACTIVE_SET read it through
    camera_active_default, from the same fact file camera-set.sh reads."""
    name, boxes = layout
    prog = ("import importlib.util, sys; sys.path.insert(0, 'scripts')\n"
            "def load(f):\n"
            "    spec = importlib.util.spec_from_file_location(f.replace('-', '_'), 'scripts/' + f + '.py')\n"
            "    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); return m\n"
            "print(' '.join(sorted({snd.split()[0].lower() for _, snd in load('set-ndi-mapping').active_map()})))\n"
            "print(' '.join(f'cam{n}' for n in load('latency_pins_snapshot').active_camera_numbers()))\n"
            "print(' '.join(load('phase_sync_active_floor_check').active_camera_names()))\n"
            "print(' '.join(sorted(s.split()[1] for s in load('phase_sync_calibrate').active_ndi_sources())))\n"
            "print(' '.join(sorted(s.split()[1] for s in load('phase_sync_reanchor')._active_sources(None))))\n")
    r = subprocess.run([sys.executable, "-B", "-c", prog], cwd=REPO, env=_env(boxes), capture_output=True, text=True)
    assert _ok(r).splitlines() == [DEFAULT_SET[name]] * 5
    r = subprocess.run([sys.executable, "-B", "-c", prog], cwd=REPO, env=_env(boxes, CAMERA_ACTIVE_SET="cam3"),
                       capture_output=True, text=True)
    assert _ok(r).splitlines() == ["cam3"] * 5, "an exported set still wins"


@pytest.mark.parametrize("value", [None, "none", "", "2 x", "2 2"])
def test_no_default_measured_set_is_guessed(joint, value):
    """A missing file, `none`, an empty or malformed list: camera-set.sh leaves the set EMPTY and says why (it is
    sourced by much code that never uses the set), the deploy refuses an empty set, the python reader raises,
    and a caller's own set still works."""
    f = joint / "strih-snv.env"
    if value is None:
        f.unlink()
    elif value == "2 2":
        f.write_text(f.read_text() + "STRIH_CAMERAS=2\n")  # a second line
    else:
        _with(joint, "strih-snv", STRIH_CAMERAS=value)
    r = _bash('. scripts/camera-set.sh\necho "set=[$CAMERA_ACTIVE_SET] box=[${CAMERA_TEST_CAMERA_BOX:-}]"\n'
              'camera_source_box || echo "no source"', boxes=joint)
    assert r.stdout == "set=[] box=[]\nno source\n" and "camera-set: " in r.stderr, r.stdout + r.stderr
    r = _bash("scripts/deploy-fleet.sh --binary /bin/true --no-relay", boxes=joint)
    assert r.returncode == 1 and "no camera to deploy" in r.stderr, r.stdout + r.stderr
    py = subprocess.run([sys.executable, "-B", str(SCRIPTS / "camera_active_default.py")], env=_env(joint),
                        capture_output=True, text=True)
    assert py.returncode != 0 and py.stdout == "", py.stdout
    assert _ok(_bash('. scripts/camera-set.sh\necho "$CAMERA_ACTIVE_SET"', boxes=joint,
                     CAMERA_ACTIVE_SET="cam3")) == "cam3\n"


def test_the_video_node_list(layout):
    name, boxes = layout
    r = subprocess.run([sys.executable, "-B", str(SCRIPTS / "video_nodes.py"), "print"], env=_env(boxes),
                       capture_output=True, text=True)
    venues = {v: [n["name"] for n in nodes] for v, nodes in json.loads(_ok(r)).items()}
    pp, snv = ["cam1", "cam4", "cam6", "cam7"], ["cam2", "cam3", "cam5"]
    if name == "joint":
        pp, snv = [], JOINT_CAMS
    assert venues == {"pp": ["strih-pp", "stream-pp", *pp], "snv": ["strih-snv", "stream-snv", *snv]}


def test_the_measured_inputs_resolve_on_strih_snv(layout):
    name, boxes = layout
    out = _ok(_bash('. scripts/camera-set.sh\n. scripts/lib/program-inputs.sh\n'
                    f'program_inputs_resolve {STRIH_SNV} {STREAM_SNV} "$(camera_source_box)"\n'
                    'echo "$E2E_PROGRAM_PATH|$STRIH_PROG_SOURCE|$CAMERA_STRIH_JXS_SET|$(camera_active_ndi_sources_csv)"',
                    boxes=boxes))
    srcs = "JXS cam2 src,JXS cam3 src,JXS cam5 src"
    jxs_set = "cam2 cam3 cam5"
    if name == "joint":  # owner 1.12.2026: every camera on JPEG XS, none over NDI
        srcs = ",".join(f"JXS {c} src" for c in JOINT_CAMS)
        jxs_set = " ".join(JOINT_CAMS)
    assert "NDI cam" not in srcs
    assert out == f"jxs|JXS {_source(name)} src|{jxs_set}|{srcs}\n"


@pytest.mark.parametrize("stream_jxs", [True, False])
def test_a_strih_without_cameras_is_no_rig_to_measure(joint, stream_jxs):
    """Refused whatever the stream box declares, never read as an NDI rig."""
    if not stream_jxs:
        _with(joint, "stream-pp", STRIH_JXS_PROGRAM_PORT="none", STRIH_JXS_PROGRAM_PIN_MS="none")
    r = _bash('. scripts/camera-set.sh\n. scripts/lib/program-inputs.sh\n'
              'program_inputs_resolve strih-pp.remote.lan stream-pp.remote.lan cam1 || echo "rc=$? ${E2E_PROGRAM_PATH:-unset}"',
              boxes=joint)
    assert r.stdout == "rc=1 unset\n", r.stdout + r.stderr
    assert "the strih 'strih-pp' (strih-pp.remote.lan) has no camera (STRIH_CAMERAS none)" in r.stderr


PROVISION = '. scripts/lib/strih-box-facts.sh\n. scripts/lib/strih-provision.sh\nstrih_box_load "$1"\n'


def test_the_box_inputs_and_the_log_sink_list_exactly_the_boxs_cameras(layout):
    name, boxes = layout
    for box, home in (("strih-snv", (2, 3, 5)), ("strih-pp", (1, 4, 6, 7))):
        if name == "joint":
            home = [int(c[3:]) for c in JOINT_CAMS] if box == "strih-snv" else ()
        inputs = _ok(_bash(PROVISION + "strih_lx_ndi_inputs", box, boxes=boxes)).splitlines()
        assert [i for i in inputs if i.startswith("CAM")] == [f"CAM{n} (usb)" for n in home]
        assert len(inputs) == len(home) + 3, "the 2ME pair and the CG stay"
        seed = json.loads(_ok(_bash(PROVISION + "strih_lx_seed_manifest_json", box, boxes=boxes)))
        assert [i["input"] for i in seed["inputs"] if i["sender"].startswith("CAM")] == [f"NDI cam{n}" for n in home]
        assert len(seed["inputs"]) == len(home) + 4 and seed["outputs"]
        sink = _ok(_bash(f". scripts/lib/strih-cambox-log-sink.sh\n{LOAD}strih_cambox_log_sink_senders\n"
                         "echo ---\nstrih_cambox_log_sink_rsyslog_conf", box, boxes=boxes))
        senders, conf = sink.split("---\n")
        assert senders.split("\n")[:-1] == [f"cam{n}\t10.77.9.6{n}" for n in home]
        assert conf.count("-kernel.log") == conf.count("$fromhost-ip ==") == len(home)
        assert conf.count('file="/var/log/cambox/other-senders.log"') == 1, "a stray sender is still kept, in its own file"


JXS = ". scripts/lib/strih-jxs-provision.sh\n"


def test_the_jpeg_xs_seed_lists_exactly_the_boxs_cameras(layout):
    name, boxes = layout
    for box in ("strih-snv", "strih-pp"):
        ip = {"strih-snv": STRIH_SNV, "strih-pp": "10.77.8.202"}[box]
        want = {c: int(t.split(":")[1]) for c, t in TARGETS[name].items() if t.startswith(ip + ":")}
        text = _ok(_bash(PROVISION + JXS + "strih_jxs_seed_manifest_json", box, boxes=boxes))
        if not want:
            assert text == "", "no camera = no manifest at all, so the launch seeder does nothing"
            continue
        inputs = json.loads(text)["inputs"]
        assert {f"cam{i['settings']['jxs_camera']}": i["settings"]["jxs_port"] for i in inputs} == want
        # issue 1553: every strih camera carries the owner's one more frame of reserve (70), both venues
        assert {i["settings"]["genlock_latency_ms_src"] for i in inputs} == {70}
    assert _ok(_bash(PROVISION + JXS + "strih_jxs_program_target", "strih-pp", boxes=boxes)) == "10.77.8.204:7100\n", (
        "strih-pp still sends its program to stream-pp")


def test_verify_strih_passes_a_strih_without_cameras(joint, tmp_path):
    """verify-strih item 49 on strih-pp: no seed manifest is the right state, a leftover one is a FAIL, and the
    program output (which does not depend on the cameras) is still graded."""
    home = tmp_path / "home"
    out = home / ".config" / "obs-studio" / "plugin_config" / "distroav" / "jxs-output.json"
    out.parent.mkdir(parents=True)
    out.write_text('{"enabled": true, "jxs_target": "10.77.8.204:7100", "jxs_stream_id": 100, "jxs_cores": "", '
                   '"resend_hold_ms": 7, "resend_cap": 64, '  # issue 1553: step 6 writes the resend reserve
                   '"send_nice": -5, "send_slice_100us": 3, "send_fifo_prio": 0}')  # + the sender's nice / slice
    man = tmp_path / "jxs-seed.json"
    # issue 1553: the sender's RLIMIT_NICE grant in a temp limits.d (never the host's /etc), no obs process (no /proc)
    body = (PROVISION + JXS + 'ok() { echo "OK $1"; }\nnote() { echo "NOTE $1"; }\nbad() { echo "BAD $1"; }\n'
            "strih_operator_obs_running() { return 1; }\nSTRIH_JXS_SEED_MANIFEST=$2\nWS_HOST=127.0.0.1\n"
            'STRIH_JXS_LIMITS_DIR=$4\nSTRIH_JXS_OBS_PID=\nmkdir -p "$4"\n'
            'strih_jxs_send_nice_grant_text "$(stat -c %U "$3")" -5 > "$(strih_jxs_send_nice_grant_path)"\n'
            "STRIH_JXS_OBS_PORT=1\nstrih_jxs_config_verify_row \"$3\"")
    rows = _ok(_bash(body, "strih-pp", str(man), str(home), str(tmp_path / "limits.d"), boxes=joint))
    assert "BAD" not in rows, rows
    assert "NOTE (jxs-seed) this box's facts declare no JPEG XS input" in rows
    assert "OK (jxs-output)" in rows and "10.77.8.204:7100" in rows
    man.write_text("{}\n")
    rows = _ok(_bash(body, "strih-pp", str(man), str(home), str(tmp_path / "limits.d"), boxes=joint))
    assert "BAD (jxs-seed)" in rows and "declare no JPEG XS input" in rows, rows


def test_the_mapping_enforce_has_nothing_to_put_back_without_cameras(joint):
    out = _ok(_bash('. scripts/lib/jxs-mapping-enforce.sh\njxs_mapping_enforce test 10.77.8.202 ""',
                    boxes=joint, JXS_MAPPING_ENFORCE_SEEDER="/nonexistent"))
    assert "declares no JPEG XS camera" in out and "nothing to put back" in out, out


def _panel(box, boxes):
    import tomllib
    text = _ok(_bash(PROVISION + "strih_bkshading_config_text", box, boxes=boxes))
    return tomllib.loads(text)


def test_the_shading_panel_lists_the_boxs_cameras_and_none_on_a_strih_without_them(joint):
    cams = {c["id"]: c for c in _panel("strih-snv", joint)["camera"]}
    assert list(cams) == JOINT_CAMS and not any(c.get("visiting") for c in cams.values())
    assert {c: cams[c]["address"] for c in ("cam1", "cam3", "cam4")} == {
        c: f"register:{c}-shading" for c in ("cam1", "cam3", "cam4")}
    relays = dict(e.split("=", 1) for e in rig_layout.LAYOUTS["joint"]["strih-snv"]["STRIH_BKSHADING_RELAYS"].split())
    boxed = [c for c in JOINT_CAMS if not relays.get(c[3:], "").startswith("sbc-relay@")]  # a relay on the cambox
    assert boxed, "a joint camera on its own cambox relay"
    assert {c: cams[c]["fallback_address"] for c in boxed} == {
        c: relays[c[3:]].split("@", 1)[1] if c[3:] in relays else f"{c}.lan:8771" for c in boxed}
    assert not set(OFF) & set(cams), "a camera the layout leaves out has no panel row"
    empty = _panel("strih-pp", joint)
    assert "camera" not in empty
    assert empty["bind"] == "0.0.0.0:8770" and empty["tally"], "the service and the tally stay"
    r = _bash(PROVISION + 'strih_bkshading_config_text 0.0.0.0:8770 "6=cambox-relay@10.77.9.66:8771"', "strih-pp",
              boxes=joint)
    assert r.returncode != 0 and r.stdout == "", "no relay for a camera the box does not have"


def test_the_handheld_boards_log_to_the_strih_that_lists_them(layout):
    name, boxes = layout
    for board in ("cam1-shading", "cam4-shading"):
        out = _ok(_bash('. scripts/lib/remote-logging.sh\nremote_log_board_sink_ips "$1"', board, boxes=boxes))
        assert out == (STRIH_SNV + "\n" if name == "joint" else "10.77.8.202\n")


def test_a_moved_camera_is_guarded_by_the_boxes_it_feeds(layout):
    name, boxes = layout
    out = _ok(_bash('. scripts/lib/remote-logging.sh\n. scripts/lib/obs-fleet.sh\n'
                    '. scripts/lib/stray-session-check.sh\nstray_session_hosts_for_camera cam1', boxes=boxes))
    assert out == (f"{STRIH_SNV} {STREAM_SNV}\n" if name == "joint" else "strih-pp.remote.lan stream-pp.remote.lan\n")


# --- deploy, version report, verify: every camera exactly once, nothing dialled for a venue without cameras --------

def _fake_bin(tmp_path, body="exit 255"):
    """PATH with an sshpass that logs the host it is asked to dial and runs BODY."""
    b = tmp_path / "bin"
    b.mkdir()
    log = tmp_path / "dials"
    log.write_text("")
    (b / "sshpass").write_text('#!/usr/bin/env bash\nfor a in "$@"; do case "$a" in root@*) h="${a#root@}"; '
                               f'h="${{h%%:*}}"; echo "$h" >>"{log}"; break ;; esac; done\n{body}\n')
    (b / "sshpass").chmod(0o755)
    return f"{b}:{os.environ['PATH']}", log


def _fake_probes(tmp_path):
    """(env, log): the reachability seams as recorders. A host resolves to itself, no port answers."""
    log = tmp_path / "probes"
    log.write_text("")
    resolve, probe = tmp_path / "resolve", tmp_path / "probe"
    resolve.write_text(f'#!/bin/sh\necho "resolve $1" >>"{log}"\necho "$1"\n')
    probe.write_text(f'#!/bin/sh\necho "probe $1:$2" >>"{log}"\nexit 1\n')
    for f in (resolve, probe):
        f.chmod(0o755)
    return {"OBS_FLEET_RESOLVE_CMD": str(resolve), "OBS_FLEET_STATUS_PROBE_CMD": str(probe)}, log


@pytest.mark.parametrize("script,args", [("deploy-fleet.sh", ["--binary", "/bin/true", "--no-relay"]),
                                         ("verify-fleet.sh", []),
                                         ("cambox-ro-units-apply.sh", ["--plan"])])
def test_a_venue_without_cameras_is_refused_by_name(joint, tmp_path, script, args):
    path, log = _fake_bin(tmp_path)
    r = subprocess.run(["bash", str(SCRIPTS / script), *args, "--venue", "pp"], capture_output=True, text=True,
                       stdin=subprocess.DEVNULL, env=_env(joint, PATH=path, OBS_FLEET_HOME="none", RIG_LEASE_DIR=str(tmp_path)))
    assert r.returncode in (1, 2), r.stdout + r.stderr
    assert "venue 'pp' lists no camera" in r.stdout + r.stderr
    assert log.read_text() == "", "no box was dialled, of any venue"


def _home_ips(name):
    """The default set's cameras, as dialled: cam2 cam3 cam5, or strih-snv's in `joint` (JOINT_OFF left out)."""
    return [f"10.77.9.6{c[-1]}" for c in DEFAULT_SET[name].split()]


def test_the_default_verify_covers_every_home_camera(layout, tmp_path):
    name, boxes = layout
    path, log = _fake_bin(tmp_path)
    run = [str(SCRIPTS / "verify-fleet.sh")]
    _ok(subprocess.run(run, capture_output=True, text=True, env=_env(boxes, PATH=path, VERIFY_CMD="/bin/false")))
    assert log.read_text().split() == _home_ips(name)
    for own in ({"CAMERA_SET": "cam3"}, {"CAMERA_ACTIVE_SET": "cam3"}):
        log.write_text("")
        _ok(subprocess.run(run, capture_output=True, text=True,
                           env=_env(boxes, PATH=path, VERIFY_CMD="/bin/false", **own)))
        assert log.read_text().split() == ["10.77.9.63"], "a set the caller gives is taken as it is"


def test_the_default_deploy_covers_every_home_camera(layout, tmp_path):
    name, boxes = layout
    path, log = _fake_bin(tmp_path)
    binary = tmp_path / "camera-box"
    binary.write_text("#!/bin/sh\necho camera-box 9.9.9\n")
    binary.chmod(0o755)
    run = [str(SCRIPTS / "deploy-fleet.sh"), "--binary", str(binary), "--no-relay"]
    for own, want in (({}, _home_ips(name)), ({"CAMERA_SET": "cam3"}, ["10.77.9.63"]),
                      ({"CAMERA_ACTIVE_SET": "cam3"}, ["10.77.9.63"])):
        log.write_text("")
        r = subprocess.run(run, capture_output=True, text=True, stdin=subprocess.DEVNULL,
                           env=_env(boxes, PATH=path, **own), timeout=300)
        assert r.returncode == 1, "every box refuses ssh, so the deploy fails: " + r.stdout + r.stderr
        assert list(dict.fromkeys(log.read_text().split())) == want, own


def test_the_home_venue_refusal_names_the_default_path(joint):
    r = _bash('scripts/deploy-fleet.sh --binary /bin/true --no-relay --venue snv', boxes=joint)
    assert r.returncode == 2
    assert "the default path (CAMERA_ACTIVE_SET; the ci.yml deploy takes the offline acks out of it)" in r.stderr


def _ci_steps(tmp_path, boxes):
    """Run the two deploy steps of ci.yml's deploy-fleet job with a deploy-fleet.sh that only logs its call."""
    import yaml
    steps = yaml.safe_load((REPO / ".github" / "workflows" / "ci.yml").read_text())["jobs"]["deploy-fleet"]["steps"]
    tree = tmp_path / "tree"
    (tree / "scripts").mkdir(parents=True)
    for name in ("lib", "camera-set.sh"):
        (tree / "scripts" / name).symlink_to(SCRIPTS / name)
    (tree / "rig-fleet.txt").write_text("cam6:a test ack\n")
    for d, f in (("dist", "camera-box"), ("dist-probe", "frame-probe")):
        (tree / d).mkdir()
        (tree / d / f).write_text("#!/bin/sh\necho camera-box 9.9.9\n")
    log = tmp_path / "calls"
    log.write_text("")
    fake = tree / "scripts" / "deploy-fleet.sh"
    fake.write_text(f'#!/usr/bin/env bash\necho "[${{CAMERA_SET:-}}] $*" >>"{log}"\n')
    fake.chmod(0o755)
    for start in ("Deploy to the active cam fleet", "Deploy to every other venue"):
        run = next(s["run"] for s in steps if (s.get("name") or "").startswith(start))
        _ok(subprocess.run(["bash", "-e", "-c", run], cwd=tree, capture_output=True, text=True, env=_env(boxes)))
    return log.read_text().splitlines()


def test_ci_deploys_every_camera_once_in_both_layouts(layout, tmp_path):
    name, boxes = layout
    calls = _ci_steps(tmp_path, boxes)
    home = "--binary dist/camera-box --frame-probe dist-probe/frame-probe"
    if name == "separate":
        assert calls == [f"[cam2 cam3 cam5] {home}", "[] --binary dist/camera-box --venue pp"]
    else:  # cam6 is acked offline in this tree, JOINT_OFF is on no strih; no other venue lists a camera
        assert "cam6" in JOINT_CAMS
        assert calls == [f"[{' '.join(c for c in JOINT_CAMS if c != 'cam6')}] {home}"]


def test_the_version_report_reads_only_the_other_venues(layout, tmp_path):
    """--other-venues reports the cameras of a venue other than the home rig: PP's four in `separate`, none in
    `joint` (every listed camera is a --linux node of the gate there, the E2E measures strih-snv's cameras)."""
    name, boxes = layout
    path, log = _fake_bin(tmp_path, 'echo "camera-box 9.9.8"')
    acks = tmp_path / "rig-fleet.txt"
    acks.write_text("cam7:a test ack\n")
    gate = [str(SCRIPTS / "camera-box-version-gate.sh"), "--fleet-file", str(acks), "--main-pin", "9.9.9",
            "--candidate-pin", "9.9.8", "--other-venues", "--linux", "cam2=root@192.0.2.62"]
    seams, probes = _fake_probes(tmp_path)
    r = subprocess.run(gate, capture_output=True, text=True, env=_env(boxes, PATH=path, **seams))
    report = _ok(r).split("-- camera-box on the other venues")[1]
    assert log.read_text().split() == ["192.0.2.62"], "only the gated node is read"
    if name == "joint":
        assert "(no other venue lists a camera)" in report and probes.read_text() == ""
        return
    assert all(f"  {c} " in report for c in PP_PORTS), report
    assert report.count("SKIPPED (unreachable") == 3 and "EXCLUDED (acked offline" in report
    away = ("10.76.9.61", "10.76.9.64", "10.76.9.66")  # cam7 is acked offline: not even probed
    assert probes.read_text().splitlines() == [ln for h in away for ln in (f"resolve {h}", f"probe {h}:22")]


# --- the switch, on a copy -------------------------------------------------------------------------------

@pytest.fixture
def tree(tmp_path):
    """A repository root with its own copy of scripts/, in the `separate` layout."""
    root = tmp_path / "root"
    shutil.copytree(SCRIPTS, root / "scripts", ignore=shutil.ignore_patterns("__pycache__"))
    if committed_layout() != "separate":
        _ok(_switch(root, "set", "separate"))
    return root


def _switch(root, *args, **over):
    return subprocess.run([str(SCRIPTS / "rig-layout.sh"), "--root", str(root), *args], env=_env(**over),
                          capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=120)


def _snapshot(root):
    return {p.relative_to(root): (p.read_bytes(), p.stat().st_mode) for p in root.rglob("*") if p.is_file()}


def test_the_round_trip_is_byte_identical_and_touches_five_files(tree):
    before = _snapshot(tree)
    assert _ok(_switch(tree, "show")) == "separate\n"
    out = _ok(_switch(tree, "set", "joint"))
    assert out.startswith("separate -> joint") and "no box was contacted" in out
    joint = _snapshot(tree)
    assert {str(p) for p in before | joint if before.get(p) != joint.get(p)} == {
        "scripts/strih-boxes/strih-snv.env", "scripts/strih-boxes/strih-pp.env",
        "scripts/strih-boxes/stream-pp.env", "scripts/strih-boxes/stream-snv.env",
        "scripts/bundle_state_video_nodes.py"}
    assert _ok(_switch(tree, "show")) == "joint\n"
    assert _ok(_switch(tree, "check")) == "joint: OK\n"
    nodes = subprocess.run([sys.executable, "-B", str(tree / "scripts" / "video_nodes.py"), "--check"],
                           capture_output=True, text=True, env=_env())
    assert nodes.returncode == 0, nodes.stderr
    _ok(_switch(tree, "set", "separate"))
    assert _snapshot(tree) == before


def test_setting_the_current_layout_changes_nothing(tree):
    before = _snapshot(tree)
    assert "already separate" in _ok(_switch(tree, "set", "separate"))
    assert _snapshot(tree) == before


def test_a_callers_environment_does_not_change_what_is_checked(tree, tmp_path):
    _ok(_switch(tree, "set", "joint", STRIH_BOXES_DIR=str(tmp_path), DANTESYNC_FLEET_STRIH_BOXES_DIR=str(tmp_path),
                OBS_FLEET="x|y", CAMERA_ACTIVE_SET="cam1", STRIH_LX_IP="192.0.2.1"))
    assert _ok(_switch(tree, "check")) == "joint: OK\n"


def _edit(root, name, old, new):
    f = root / "scripts" / name
    text = f.read_text()
    assert text.count(old) == 1, old
    f.write_text(text.replace(old, new))


@pytest.mark.parametrize("name,old,new,word", [
    ("strih-boxes/strih-snv.env", "\nSTRIH_CAMERAS=2 3 5\n", "\nSTRIH_CAMERAS=2 3\n", "STRIH_CAMERAS is '2 3'"),
    ("strih-boxes/strih-pp.env", "7=cambox-relay@10.77.9.67:8771", "7=cambox-relay@10.77.9.67:8772",
     "STRIH_BKSHADING_RELAYS"),
    ("strih-boxes/strih-pp.env", "\nSTRIH_JXS_CAMERA_PIN_MS=70\n", "\nSTRIH_JXS_CAMERA_PIN_MS=71\n", "PIN_MS is '71'"),
    ("strih-boxes/strih-pp.env", "\nSTRIH_CAMERA_DEV1_NET=10.76.9\n", "\n", "no STRIH_CAMERA_DEV1_NET"),
    ("strih-boxes/strih-pp.env", "\nSTRIH_CAMERAS=1 4 6 7\n", "\nSTRIH_CAMERAS=1 4 6 7\nSTRIH_CAMERAS=1 4 6 7\n",
     "STRIH_CAMERAS twice"),
    ("strih-boxes/strih-pp.env", "\nSTRIH_CAMERAS=1 4 6 7\n", "\nSTRIH_CAMERAS=1 4 6 7 \n", "'1 4 6 7 '"),
])
def test_an_unknown_state_is_refused_and_nothing_is_written(tree, name, old, new, word):
    _edit(tree, name, old, new)
    before = _snapshot(tree)
    for args in (("show",), ("check",), ("set", "joint"), ("set", "separate")):
        r = _switch(tree, *args)
        assert r.returncode == 1 and r.stdout == "" and word in r.stderr, (args, r.stdout, r.stderr)
        assert args != ("show",) or "neither layout" in r.stderr or word != "STRIH_CAMERAS is '2 3'"
    assert _snapshot(tree) == before


def test_a_half_switched_repository_is_refused(tree, tmp_path):
    shutil.copy(boxes_as("joint", tmp_path / "j") / "strih-snv.env", tree / "scripts" / "strih-boxes")
    before = _snapshot(tree)
    r = _switch(tree, "set", "separate")
    assert r.returncode == 1 and "neither layout" in r.stderr and "strih-pp.env STRIH_CAMERAS" in r.stderr
    assert _snapshot(tree) == before


def test_a_hand_edited_node_list_is_refused(tree):
    _edit(tree, "bundle_state_video_nodes.py", "10.77.9.67:8896", "10.77.9.99:8896")
    before = _snapshot(tree)
    for args in (("check",), ("set", "joint")):
        r = _switch(tree, *args)
        assert r.returncode == 1 and "bundle_state_video_nodes.py is not what the fact files give" in r.stderr
    assert _snapshot(tree) == before


def test_a_result_the_real_loader_refuses_changes_nothing(tree):
    """The current state is fine; only the joint result is not (this tree's loader still wants a camera on
    every strih, which is what it did before issue 1569)."""
    _edit(tree, "lib/strih-box-facts.sh", '  if [ "${f[STRIH_CAMERAS]}" = none ]; then  #',
          '  if [ "${f[STRIH_ROLE]}:${f[STRIH_CAMERAS]}" = stream:none ]; then  #')
    assert _ok(_switch(tree, "check")) == "separate: OK\n"
    before = _snapshot(tree)
    r = _switch(tree, "set", "joint")
    assert r.returncode == 1 and "does not validate" in r.stderr and "strih-box strih-pp: STRIH_CAMERAS" in r.stderr
    assert _snapshot(tree) == before


def test_a_camera_a_third_strih_lists_is_refused(tree):
    """The table only knows the two boxes; the real lookups see every fact file."""
    d = tree / "scripts" / "strih-boxes"
    text = (d / "strih-pp.env").read_text()
    for old, new in (("STRIH_HOSTNAME=strih-pp", "STRIH_HOSTNAME=strih-ke"), ("=STRIH-PP\n", "=STRIH-KE\n"),
                     ("STRIH_VENUE=pp", "STRIH_VENUE=ke"), ("strih-pp-obs=", "strih-ke-obs="),
                     ("strih-pp-intercom=", "strih-ke-intercom=")):  # issue 1570: Dante names are unique
        text = text.replace(old, new)
    (d / "strih-ke.env").write_text(text)
    before = _snapshot(tree)
    r = _switch(tree, "set", "joint")
    assert r.returncode == 1 and "is listed by two strih fact files" in r.stderr, r.stderr
    assert _snapshot(tree) == before


def _paths(root):
    return [root / "scripts" / "strih-boxes" / "strih-snv.env", root / "scripts" / "strih-boxes" / "strih-pp.env",
            root / "scripts" / "strih-boxes" / "stream-pp.env", root / "scripts" / "strih-boxes" / "stream-snv.env",
            root / "scripts" / "bundle_state_video_nodes.py"]


@pytest.mark.parametrize("fail_at", [1, 2, 3, 4, 5])
@pytest.mark.parametrize("error", [OSError("no space"), KeyboardInterrupt()])
@pytest.mark.parametrize("after", [False, True])
def test_a_failed_write_puts_every_file_back(tree, monkeypatch, fail_at, error, after):
    """The rename of file FAIL_AT fails, or is interrupted right AFTER it happened."""
    before, real, calls = _snapshot(tree), os.replace, []
    monkeypatch.setattr(rig_layout.signal, "signal", lambda *a: None)

    def replace(src, dst):
        calls.append(dst)
        if len(calls) != fail_at:
            return real(src, dst)
        if after:
            real(src, dst)
        raise error

    monkeypatch.setattr(rig_layout.os, "replace", replace)
    with pytest.raises(rig_layout.LayoutError if isinstance(error, OSError) else KeyboardInterrupt) as e:
        rig_layout.set_layout(tree, "joint")
    if isinstance(error, OSError):
        assert "every file has its old content again" in str(e.value)
    assert calls[:fail_at] == _paths(tree)[:fail_at], "the failure is in the write phase, after every check"
    assert _snapshot(tree) == before, "every file as it was, and no temporary file left"


def test_a_file_that_cannot_be_put_back_is_named(tree, monkeypatch):
    real, calls = os.replace, []
    monkeypatch.setattr(rig_layout.signal, "signal", lambda *a: None)

    def replace(src, dst):
        calls.append(dst)
        if len(calls) > 1:
            raise OSError("the disk is gone")
        return real(src, dst)

    monkeypatch.setattr(rig_layout.os, "replace", replace)
    with pytest.raises(rig_layout.LayoutError, match="could NOT be put back") as e:
        rig_layout.set_layout(tree, "joint")
    assert "strih-snv.env: the disk is gone" in str(e.value) and "strih-pp.env:" not in str(e.value)


def test_a_file_changed_during_the_check_is_not_overwritten(tree, monkeypatch):
    real, target = rig_layout.validated_nodes, _paths(tree)[1]

    def nodes(root, layout, texts):
        out = real(root, layout, texts)
        if layout == "joint":
            target.write_bytes(target.read_bytes() + b"# someone else\n")
        return out

    monkeypatch.setattr(rig_layout, "validated_nodes", nodes)
    before = _snapshot(tree)
    with pytest.raises(rig_layout.LayoutError, match="nothing was written"):
        rig_layout.set_layout(tree, "joint")
    after = _snapshot(tree)
    assert [p for p in before if before[p] != after[p]] == [target.relative_to(tree)]
    assert target.read_bytes().endswith(b"\n# someone else\n")


def test_the_verdict_names_every_wrong_row():
    good = [["ip", "strih-snv", STRIH_SNV], ["ip", "strih-pp", "10.77.8.202"]]
    for cam, target in TARGETS["joint"].items():
        if cam not in OFF:  # gather() reads the cameras the layout lists
            good += [["target", cam, target], ["sink", cam, STRIH_SNV], ["row", cam]]
    assert rig_layout.problems_of("joint", good) == []
    assert rig_layout.problems_of("separate", good), "the rows of one layout are never the other's"
    for i in range(2, len(good)):
        assert rig_layout.problems_of("joint", good[:i] + good[i + 1:]), f"missing {good[i]}"
        assert rig_layout.problems_of("joint", good + [good[i]]), f"twice {good[i]}"
    for cam in OFF:  # a camera the layout leaves out must not show up in any lookup
        assert rig_layout.problems_of("joint", good + [["row", cam]]), cam
    one, other = [c for c in TARGETS["joint"] if c not in OFF][:2]
    shared = [["target", one, TARGETS["joint"][other]] if r[:2] == ["target", one] else r for r in good]
    assert any("share one" in p for p in rig_layout.problems_of("joint", shared))


def test_usage_and_the_script_contract(tree):
    before = _snapshot(tree)
    for args in ((), ("set",), ("set", "mixed"), ("show", "joint"), ("bogus",)):
        assert _switch(tree, *args).returncode == 2, args
    assert "joint" in _ok(_switch(tree, "set", "--help"))
    assert _snapshot(tree) == before
    sh, py = (SCRIPTS / "rig-layout.sh"), (SCRIPTS / "rig_layout.py").read_text()
    assert os.access(sh, os.X_OK) and "set -euo pipefail" in sh.read_text().splitlines()[:15]
    code = "\n".join(ln for ln in sh.read_text().splitlines() + py.split('"""', 2)[2].splitlines()
                     if not ln.lstrip().startswith("#"))
    for word in ("ssh", "scp ", "curl", "urllib", "socket", '"git"', "git commit", "git add"):
        assert word not in code, f"the switch only edits files: {word}"
