"""Issue 1569: scripts/rig-layout.sh, the switch between the two rig layouts.

`separate` (today: strih-snv has cameras 2 3 5, strih-pp 1 4 6 7) and `joint` (all seven on strih-snv, none on
strih-pp). The switch edits the camera facts and the generated node list in the repository, nothing else.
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

PP_RELAYS = ("1=sbc-relay@register:cam1-shading 4=sbc-relay@register:cam4-shading "
             "6=cambox-relay@10.77.9.66:8771 7=cambox-relay@10.77.9.67:8771")
SNV_TARGETS = {"cam2": "10.77.9.202:7002", "cam3": "10.77.9.202:7003", "cam5": "10.77.9.202:7000"}
PP_PORTS = {"cam1": 7001, "cam4": 7004, "cam6": 7006, "cam7": 7007}
TARGETS = {
    "separate": SNV_TARGETS | {c: f"10.77.8.202:{p}" for c, p in PP_PORTS.items()},
    "joint": SNV_TARGETS | {c: f"10.77.9.202:{p}" for c, p in PP_PORTS.items()},
}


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
            "strih-snv": ("2 3 5", "direct", "3=sbc-relay@register:cam3-shading", "2:7002 3:7003 5:7000", "36"),
            "strih-pp": ("1 4 6 7", "10.76.9", PP_RELAYS, "1:7001 4:7004 6:7006 7:7007", "36"),
        },
        "joint": {
            "strih-snv": (
                "1 2 3 4 5 6 7", "direct",
                "1=sbc-relay@register:cam1-shading 3=sbc-relay@register:cam3-shading "
                "4=sbc-relay@register:cam4-shading 6=cambox-relay@10.77.9.66:8771 7=cambox-relay@10.77.9.67:8771",
                "1:7001 2:7002 3:7003 4:7004 5:7000 6:7006 7:7007", "36"),
            "strih-pp": ("none",) * 5,
        },
    }[name]
    assert facts == {box: dict(zip(rig_layout.KEYS, values)) for box, values in want.items()}


def test_joint_never_changes_a_pin():
    other = {box: dict(facts) for box, facts in rig_layout.SEPARATE.items()}
    other["strih-pp"]["STRIH_JXS_CAMERA_PIN_MS"] = "37"
    with pytest.raises(rig_layout.LayoutError, match="change a pin"):
        rig_layout.joint_of(other)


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
        ("strih-snv", k) for k in ("STRIH_CAMERAS", "STRIH_JXS_CAMERAS", "STRIH_BKSHADING_RELAYS")}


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
    assert {c: r[0] for c, r in rows.items()} == TARGETS[name]
    assert len({r[0] for r in rows.values()}) == 7, "no two cameras share a target"
    for cam, (target, sink, venue) in rows.items():
        assert sink == target.split(":")[0], "one strih: the log sink is the JPEG XS target's box"
        assert venue == {"10.77.9.202": "snv", "10.77.8.202": "pp"}[sink], cam
    listed = [n for f in ("strih-snv", "strih-pp")
              for n in rig_layout.fact_values((boxes / f"{f}.env").read_bytes(), f)["STRIH_CAMERAS"].split()
              if n != "none"]
    assert sorted(listed) == list("1234567")


def test_a_camera_on_two_strih_boxes_is_refused_by_every_lookup(joint):
    relays = "1=sbc-relay@register:cam1-shading"
    _with(joint, "strih-pp", STRIH_CAMERAS="1", STRIH_CAMERA_DEV1_NET="10.76.9", STRIH_JXS_CAMERAS="1:7001",
          STRIH_JXS_CAMERA_PIN_MS="36", STRIH_BKSHADING_RELAYS=relays)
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
    want = home if name == "joint" else [away.get(row.split("|")[0], row) for row in home]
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
    out = _ok(_bash('. scripts/lib/dantesync-fleet.sh\nfor c in "$@"; do dantesync_fleet_camera_gm_host "$c"; done',
                    *CAMS, boxes=boxes)).split()
    moved = "pp-clock.test" if name == "separate" else snv.split("=")[1]
    assert out == [moved if c in PP_PORTS else snv.split("=")[1] for c in CAMS]


def test_the_home_cameras_outside_the_measured_set(layout):
    """The measured (E2E) set is not part of the layout. The four moved cameras must still reach the deploy
    and the version report, and a one-off measured set never changes which they are."""
    name, boxes = layout
    body = ". scripts/lib/dantesync-fleet.sh\ndantesync_fleet_home_unmeasured; echo; dantesync_fleet_away_venues"
    for over in ({}, {"CAMERA_ACTIVE_SET": "cam3"}, {"CAMERA_MEASURE_EXCLUDE": "cam2"}):
        out = _ok(_bash(body, boxes=boxes, **over)).split("\n")
        assert out[:2] == (["", "pp"] if name == "separate" else ["cam1 cam4 cam6 cam7", ""]), over
    _with(boxes, "strih-pp", STRIH_CAMERAS="2")
    r = _bash(". scripts/lib/dantesync-fleet.sh\ndantesync_fleet_home_unmeasured", boxes=boxes)
    assert r.returncode != 0 and r.stdout == "" and "cam2" in r.stderr


def test_the_measured_set_is_the_same_in_both_layouts(layout):
    out = _ok(_bash('. scripts/camera-set.sh\necho "$CAMERA_ACTIVE_SET|$CAMERA_ALIGN_SET|$(camera_source_box)"',
                    boxes=layout[1]))
    assert out == "cam2 cam3 cam5|cam3 cam5|cam5\n"


def test_the_video_node_list(layout):
    name, boxes = layout
    r = subprocess.run([sys.executable, "-B", str(SCRIPTS / "video_nodes.py"), "print"], env=_env(boxes),
                       capture_output=True, text=True)
    venues = {v: [n["name"] for n in nodes] for v, nodes in json.loads(_ok(r)).items()}
    pp, snv = ["cam1", "cam4", "cam6", "cam7"], ["cam2", "cam3", "cam5"]
    if name == "joint":
        pp, snv = [], CAMS
    assert venues == {"pp": ["strih-pp", "stream-pp", *pp], "snv": ["strih-snv", "stream-snv", *snv]}


def test_the_measured_inputs_resolve_on_strih_snv(layout):
    name, boxes = layout
    out = _ok(_bash('. scripts/camera-set.sh\n. scripts/lib/program-inputs.sh\n'
                    'program_inputs_resolve 10.77.9.202 10.77.9.204 cam5\n'
                    'echo "$E2E_PROGRAM_PATH|$STRIH_PROG_SOURCE|$CAMERA_STRIH_JXS_SET|$(camera_active_ndi_sources_csv)"',
                    boxes=boxes))
    jxs = " ".join(CAMS) if name == "joint" else "cam2 cam3 cam5"
    assert out == f"jxs|JXS cam5 src|{jxs}|JXS cam2 src,JXS cam3 src,JXS cam5 src\n"


@pytest.mark.parametrize("stream_jxs", [True, False])
def test_a_strih_without_cameras_is_no_rig_to_measure(joint, stream_jxs):
    """Refused whatever the stream box declares, never read as an NDI rig."""
    if not stream_jxs:
        _with(joint, "stream-pp", STRIH_JXS_PROGRAM_PORT="none", STRIH_JXS_PROGRAM_PIN_MS="none")
    r = _bash('. scripts/camera-set.sh\n. scripts/lib/program-inputs.sh\n'
              'program_inputs_resolve strih-pp.lan stream-pp.lan cam1 || echo "rc=$? ${E2E_PROGRAM_PATH:-unset}"',
              boxes=joint)
    assert r.stdout == "rc=1 unset\n", r.stdout + r.stderr
    assert "the strih 'strih-pp' (strih-pp.lan) has no camera (STRIH_CAMERAS none)" in r.stderr


PROVISION = '. scripts/lib/strih-box-facts.sh\n. scripts/lib/strih-provision.sh\nstrih_box_load "$1"\n'


def test_the_box_inputs_and_the_log_sink_list_exactly_the_boxs_cameras(layout):
    name, boxes = layout
    for box, home in (("strih-snv", (2, 3, 5)), ("strih-pp", (1, 4, 6, 7))):
        if name == "joint":
            home = range(1, 8) if box == "strih-snv" else ()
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
        ip = {"strih-snv": "10.77.9.202", "strih-pp": "10.77.8.202"}[box]
        want = {c: int(t.split(":")[1]) for c, t in TARGETS[name].items() if t.startswith(ip + ":")}
        text = _ok(_bash(PROVISION + JXS + "strih_jxs_seed_manifest_json", box, boxes=boxes))
        if not want:
            assert text == "", "no camera = no manifest at all, so the launch seeder does nothing"
            continue
        inputs = json.loads(text)["inputs"]
        assert {f"cam{i['settings']['jxs_camera']}": i["settings"]["jxs_port"] for i in inputs} == want
        assert {i["settings"]["genlock_latency_ms_src"] for i in inputs} == {36}
    assert _ok(_bash(PROVISION + JXS + "strih_jxs_program_target", "strih-pp", boxes=boxes)) == "10.77.8.204:7100\n", (
        "strih-pp still sends its program to stream-pp")


def test_verify_strih_passes_a_strih_without_cameras(joint, tmp_path):
    """verify-strih item 49 on strih-pp: no seed manifest is the right state, a leftover one is a FAIL, and the
    program output (which does not depend on the cameras) is still graded."""
    home = tmp_path / "home"
    out = home / ".config" / "obs-studio" / "plugin_config" / "distroav" / "jxs-output.json"
    out.parent.mkdir(parents=True)
    out.write_text('{"enabled": true, "jxs_target": "10.77.8.204:7100", "jxs_stream_id": 100, "jxs_cores": ""}')
    man = tmp_path / "jxs-seed.json"
    body = (PROVISION + JXS + 'ok() { echo "OK $1"; }\nnote() { echo "NOTE $1"; }\nbad() { echo "BAD $1"; }\n'
            "strih_operator_obs_running() { return 1; }\nSTRIH_JXS_SEED_MANIFEST=$2\nWS_HOST=127.0.0.1\n"
            "STRIH_JXS_OBS_PORT=1\nstrih_jxs_config_verify_row \"$3\"")
    rows = _ok(_bash(body, "strih-pp", str(man), str(home), boxes=joint))
    assert "BAD" not in rows, rows
    assert "NOTE (jxs-seed) this box's facts declare no JPEG XS input" in rows
    assert "OK (jxs-output)" in rows and "10.77.8.204:7100" in rows
    man.write_text("{}\n")
    rows = _ok(_bash(body, "strih-pp", str(man), str(home), boxes=joint))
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
    assert list(cams) == CAMS and not any(c.get("visiting") for c in cams.values())
    assert {c: cams[c]["address"] for c in ("cam1", "cam3", "cam4")} == {
        c: f"register:{c}-shading" for c in ("cam1", "cam3", "cam4")}
    assert {c: cams[c]["fallback_address"] for c in ("cam2", "cam5", "cam6", "cam7")} == {
        "cam2": "cam2.lan:8771", "cam5": "cam5.lan:8771", "cam6": "10.77.9.66:8771", "cam7": "10.77.9.67:8771"}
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
        assert out == ("10.77.9.202\n" if name == "joint" else "10.77.8.202\n")


def test_a_moved_camera_is_guarded_by_the_boxes_it_feeds(layout):
    name, boxes = layout
    out = _ok(_bash('. scripts/lib/remote-logging.sh\n. scripts/lib/obs-fleet.sh\n'
                    '. scripts/lib/stray-session-check.sh\nstray_session_hosts_for_camera cam1', boxes=boxes))
    assert out == ("10.77.9.202 10.77.9.204\n" if name == "joint" else "strih-pp.lan stream-pp.lan\n")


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


def test_the_default_verify_covers_every_home_camera(layout, tmp_path):
    name, boxes = layout
    path, log = _fake_bin(tmp_path)
    run = [str(SCRIPTS / "verify-fleet.sh")]
    _ok(subprocess.run(run, capture_output=True, text=True, env=_env(boxes, PATH=path, VERIFY_CMD="/bin/false")))
    home = ["10.77.9.62", "10.77.9.63", "10.77.9.65"]
    moved = ["10.77.9.61", "10.77.9.64", "10.77.9.66", "10.77.9.67"] if name == "joint" else []
    assert log.read_text().split() == home + moved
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
    home = ["10.77.9.62", "10.77.9.63", "10.77.9.65"]
    moved = ["10.77.9.61", "10.77.9.64", "10.77.9.66", "10.77.9.67"] if name == "joint" else []
    for own, want in (({}, home + moved), ({"CAMERA_SET": "cam3"}, home[1:2]), ({"CAMERA_ACTIVE_SET": "cam3"}, home[1:2])):
        log.write_text("")
        r = subprocess.run(run, capture_output=True, text=True, stdin=subprocess.DEVNULL,
                           env=_env(boxes, PATH=path, **own), timeout=300)
        assert r.returncode == 1, "every box refuses ssh, so the deploy fails: " + r.stdout + r.stderr
        assert list(dict.fromkeys(log.read_text().split())) == want, own
    _with(boxes, "strih-pp", STRIH_CAMERAS="2")
    log.write_text("")
    r = subprocess.run(run, capture_output=True, text=True, stdin=subprocess.DEVNULL, env=_env(boxes, PATH=path))
    assert r.returncode == 1 and "nothing deployed" in r.stdout + r.stderr and log.read_text() == ""


def _camera_box(tmp_path):
    binary = tmp_path / "camera-box"
    binary.write_text("#!/bin/sh\necho camera-box 9.9.9\n")
    binary.chmod(0o755)
    return binary


@pytest.mark.parametrize("where", ["env", "rig-fleet.txt"])
def test_the_default_deploy_never_dials_an_acked_moved_camera(tmp_path, where):
    """A moved camera that is acked offline (cam4) is left out by name, like in the CI and --venue deploys. The
    default deploy has never read the acks for the measured cameras (the CI step does that before it calls
    the script), and that stays: cam3 is acked too and still dialled, in both layouts."""
    root = tmp_path / "root"
    shutil.copytree(SCRIPTS, root / "scripts", ignore=shutil.ignore_patterns("__pycache__"))
    acks = "cam3:a test ack\ncam4:a test ack\n"
    (root / "rig-fleet.txt").write_text(acks if where == "rig-fleet.txt" else "")
    over = {"CAMBOX_OFFLINE_ACK": acks.strip().replace("\n", ",")} if where == "env" else {}
    path, log = _fake_bin(tmp_path)
    home = ["10.77.9.62", "10.77.9.63", "10.77.9.65"]
    for name, moved in (("separate", []), ("joint", ["10.77.9.61", "10.77.9.66", "10.77.9.67"])):
        boxes = boxes_as(name, tmp_path / name)
        log.write_text("")
        r = subprocess.run([str(root / "scripts" / "deploy-fleet.sh"), "--binary", str(_camera_box(tmp_path)),
                            "--no-relay"], capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=300,
                           env=_env(boxes, PATH=path, **over))
        assert list(dict.fromkeys(log.read_text().split())) == home + moved, (name, r.stdout, r.stderr)
        assert ("cam4: acked offline (a test ack)" in r.stdout + r.stderr) is (name == "joint"), r.stdout + r.stderr


def test_the_home_venue_refusal_says_what_the_default_deploy_really_takes(joint):
    r = _bash('scripts/deploy-fleet.sh --binary /bin/true --no-relay --venue snv', boxes=joint)
    assert r.returncode == 2
    assert "CAMERA_ACTIVE_SET minus the offline acks" not in r.stderr + r.stdout, "it never applied them"
    assert "CAMERA_ACTIVE_SET plus the home rig's other cameras minus the offline acks" in r.stderr + r.stdout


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
    else:  # cam6 is acked offline in this tree: an ack still keeps a moved camera out
        assert calls == [f"[cam2 cam3 cam5 cam1 cam4 cam7] {home}"]


def test_the_version_report_covers_the_cameras_the_e2e_does_not_measure(layout, tmp_path):
    name, boxes = layout
    path, log = _fake_bin(tmp_path, 'echo "camera-box 9.9.8"')
    acks = tmp_path / "rig-fleet.txt"
    acks.write_text("cam7:a test ack\n")
    gate = [str(SCRIPTS / "camera-box-version-gate.sh"), "--fleet-file", str(acks), "--main-pin", "9.9.9",
            "--candidate-pin", "9.9.8", "--other-venues", "--linux"]
    seams, probes = _fake_probes(tmp_path)
    env = _env(boxes, PATH=path, **seams)
    r = subprocess.run([*gate, "cam2=root@192.0.2.62"], capture_output=True, text=True, env=env)
    report = _ok(r).split("-- camera-box on the other venues")[1]
    dialled = log.read_text().split()
    if name == "separate":
        assert dialled == ["192.0.2.62"] and "venue snv" not in report
        assert all(f"  {c} " in report for c in PP_PORTS), report
        assert report.count("SKIPPED (unreachable") == 3 and "EXCLUDED (acked offline" in report
        away = ("10.76.9.61", "10.76.9.64", "10.76.9.66")  # cam7 is acked offline: not even probed
        assert probes.read_text().splitlines() == [ln for h in away for ln in (f"resolve {h}", f"probe {h}:22")]
        return
    assert probes.read_text() == "", "a home camera is never probed first"
    assert dialled == ["192.0.2.62", "10.77.9.61", "10.77.9.64", "10.77.9.66"], "cam7 is acked offline"
    assert report.count("PIN-DRIFT (report-only, venue snv") == 3 and "EXCLUDED (acked offline" in report
    assert "redeploy it: CAMERA_SET=cam4 scripts/deploy-fleet.sh (report-only" in r.stderr, (
        "one drifted camera: never a redeploy of the whole home rig")
    assert report.count("-- camera-box on the home rig's cameras outside the measured set") == 1
    log.write_text("")
    _ok(subprocess.run([*gate, "cam1=root@192.0.2.61 cam4=root@192.0.2.64"], capture_output=True, text=True, env=env))
    assert log.read_text().split() == ["192.0.2.61", "192.0.2.64", "10.77.9.66"], "a gated camera is read once"


@pytest.mark.parametrize("name", ["separate", "joint"])
def test_an_unread_camera_is_reported_for_what_was_checked(tmp_path, name):
    """A `reach` camera is probed first, so it did answer ssh. A home camera is read directly, so nothing is
    known about whether it answers."""
    boxes = boxes_as(name, tmp_path / "boxes")
    path, _ = _fake_bin(tmp_path, 'case "$*" in *192.0.2.62*) echo "camera-box 9.9.9" ;; *) exit 255 ;; esac')
    seams, _ = _fake_probes(tmp_path)
    (tmp_path / "rig-fleet.txt").write_text("")
    env = _env(boxes, PATH=path, OBS_FLEET_HOME="cam1", **seams)
    r = subprocess.run([str(SCRIPTS / "camera-box-version-gate.sh"), "--fleet-file", str(tmp_path / "rig-fleet.txt"),
                        "--main-pin", "9.9.9", "--other-venues", "--linux", "cam2=root@192.0.2.62"],
                       capture_output=True, text=True, env=env)
    _ok(r)
    alarm = next(ln for ln in r.stderr.splitlines() if "ALARM: cam1 " in ln)
    if name == "separate":
        assert "answers ssh but its camera-box version was not read" in alarm
    else:
        assert "answers ssh" not in alarm
        assert "its camera-box version was not read (unreachable, or the read failed)" in alarm


def test_the_gate_help_names_the_home_cameras_it_reports():
    out = _ok(_bash("scripts/camera-box-version-gate.sh --help"))
    text = " ".join(out[out.index("--other-venues"):out.index("--frame-probe-only")].split())
    assert "the home rig's cameras outside the measured set (the joint rig layout, issue 1569)" in text
    assert "CAMERA_SET=camN scripts/deploy-fleet.sh" in text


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


def test_the_round_trip_is_byte_identical_and_touches_three_files(tree):
    before = _snapshot(tree)
    assert _ok(_switch(tree, "show")) == "separate\n"
    out = _ok(_switch(tree, "set", "joint"))
    assert out.startswith("separate -> joint") and "no box was contacted" in out
    joint = _snapshot(tree)
    assert {str(p) for p in before | joint if before.get(p) != joint.get(p)} == {
        "scripts/strih-boxes/strih-snv.env", "scripts/strih-boxes/strih-pp.env",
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
    ("strih-boxes/strih-pp.env", "\nSTRIH_JXS_CAMERA_PIN_MS=36\n", "\nSTRIH_JXS_CAMERA_PIN_MS=37\n", "PIN_MS is '37'"),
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
                     ("STRIH_VENUE=pp", "STRIH_VENUE=ke")):
        text = text.replace(old, new)
    (d / "strih-ke.env").write_text(text)
    before = _snapshot(tree)
    r = _switch(tree, "set", "joint")
    assert r.returncode == 1 and "is listed by two strih fact files" in r.stderr, r.stderr
    assert _snapshot(tree) == before


def _paths(root):
    return [root / "scripts" / "strih-boxes" / "strih-snv.env", root / "scripts" / "strih-boxes" / "strih-pp.env",
            root / "scripts" / "bundle_state_video_nodes.py"]


@pytest.mark.parametrize("fail_at", [1, 2, 3])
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
    good = [["ip", "strih-snv", "10.77.9.202"], ["ip", "strih-pp", "10.77.8.202"]]
    for cam, target in TARGETS["joint"].items():
        good += [["target", cam, target], ["sink", cam, "10.77.9.202"], ["row", cam]]
    assert rig_layout.problems_of("joint", good) == []
    assert rig_layout.problems_of("separate", good), "the rows of one layout are never the other's"
    for i in range(2, len(good)):
        assert rig_layout.problems_of("joint", good[:i] + good[i + 1:]), f"missing {good[i]}"
        assert rig_layout.problems_of("joint", good + [good[i]]), f"twice {good[i]}"
    shared = [["target", "cam1", "10.77.9.202:7002"] if r[:2] == ["target", "cam1"] else r for r in good]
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
