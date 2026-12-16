"""issue 1387 -- the JPEG XS path on the Linux OBS workstation boxes, provisioned from the box FACTS
(scripts/lib/strih-jxs-provision.sh + the four STRIH_JXS_* facts of scripts/lib/strih-box-facts.sh).

setup-strih step 6 renders the declared inputs into /opt/camera-box/jxs-seed.json (the launch seeder
obs_jxs_inputs.py reads it) and, on the strih role, upserts the program output's jxs-output.json towards
the VENUE's stream box; verify-strih item 49 grades the manifest, the inputs over obs-websocket and the
output file. Every bash call runs under the callers' `set -euo pipefail`, values passed as ARGUMENTS.
"""
import importlib.util
import json
import os
import re
import shutil
import socket
import subprocess
from pathlib import Path

import pytest
# issue 1584: stream-snv's address is read from its fact (the SNV renumber), never typed here.
from snv_facts_1584 import STREAM_SNV  # noqa: E402

REPO = Path(__file__).resolve().parent.parent.parent
SCRIPTS = REPO / "scripts"
LIB = SCRIPTS / "lib" / "strih-jxs-provision.sh"
PROVISION = SCRIPTS / "lib" / "strih-provision.sh"
BASELINE = SCRIPTS / "lib" / "obs-box-baseline.sh"
FACTS_DIR = SCRIPTS / "strih-boxes"
SETUP = SCRIPTS / "setup-strih.sh"
VERIFY = SCRIPTS / "verify-strih.sh"
START = SCRIPTS / "strih-obs-start.sh"
OUT_DECIDE = REPO / "vendor" / "distroav" / "src" / "jxs-output-decide.h"
SRC_DECIDE = REPO / "vendor" / "distroav" / "src" / "jxs-source-decide.h"
LIVE_OUTPUT = (f'{{"enabled": true, "jxs_target": "{STREAM_SNV}:7100", "jxs_stream_id": 100, "jxs_bpp_min": 0, '
               '"jxs_bpp_max": 0, "jxs_cores": "", "jxs_pace_mbps": 0}\n')  # strih-snv, 31.10.2026, 147 bytes
# issue 1553: step 6 adds the program link's resend reserve (stream-snv's pin 893 - one frame - 60 ms = 800)
RESEND_OUTPUT = LIVE_OUTPUT.replace('"jxs_pace_mbps": 0}', '"jxs_pace_mbps": 0, "resend_hold_ms": 800, '
                                    '"resend_cap": 512, "send_nice": -5, "send_slice_100us": 3, "send_fifo_prio": 0}')


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


oji = _load("obs_jxs_inputs", SCRIPTS / "obs_jxs_inputs.py")


def _bash(body, *args, env=None, baseline=False):
    pre = "set -euo pipefail\n" + f'. "{PROVISION}"\n'
    if baseline:
        pre += f'fail() {{ echo "FAIL: $*" >&2; exit 1; }}\n. "{BASELINE}"\n'
    e = dict(os.environ)
    e.update(env or {})
    return subprocess.run(["bash", "-c", pre + body, "harness", *map(str, args)], capture_output=True,
                          text=True, cwd=str(REPO), env=e, timeout=120)


def _fact(box, key):
    for line in (FACTS_DIR / f"{box}.env").read_text().splitlines():
        if line.startswith(key + "="):
            return line.split("=", 1)[1]
    raise KeyError(key)


JXS_KEYS = ("STRIH_JXS_CAMERAS", "STRIH_JXS_CAMERA_PIN_MS", "STRIH_JXS_CAMERA_MAX_BPP", "STRIH_JXS_PROGRAM_PORT",
            "STRIH_JXS_PROGRAM_PIN_MS")
# issue 1553 added STRIH_JXS_CAMERA_RESEND; a strih with no camera link must declare it none too, so a
# synthetic JPEG-XS-free venue nulls it with the rest (it passed only while `joint` left strih-pp all none).
# A separate tuple: JXS_KEYS[:3] / [3:] are the camera / program facts the fact-file test slices.
NO_JXS_KEYS = JXS_KEYS + ("STRIH_JXS_CAMERA_RESEND",)


def _ndi_only_pp(tmp_path):
    """A copy of the real fact files in which the PP pair declares no JPEG XS (every JXS fact `none`): the
    NDI-only venue PP was until issue 1535 (18.11.2026). Returns the env that points the loader at it."""
    d = tmp_path / "facts"
    d.mkdir()
    for f in FACTS_DIR.glob("*.env"):
        shutil.copy(f, d)
    for box in ("strih-pp", "stream-pp"):
        p = d / f"{box}.env"
        p.write_text("\n".join(f"{ln.split('=', 1)[0]}=none" if ln.split("=", 1)[0] in NO_JXS_KEYS else ln
                               for ln in p.read_text().splitlines()) + "\n")
    return {"STRIH_BOXES_DIR": str(d)}


# --- the facts ----------------------------------------------------------------------------------------

@pytest.mark.separate_layout
def test_the_four_fact_files_declare_the_live_snv_path_and_the_pp_path_of_issue_1535():
    assert _fact("strih-snv", "STRIH_JXS_CAMERAS") == "2:7002 3:7003 5:7000"
    # issue 1553 (owner 2.12.2026 "zdvihni", issue 1569 comment 7350166274): one more frame of reserve, 36 -> 70
    assert _fact("strih-snv", "STRIH_JXS_CAMERA_PIN_MS") == "70"
    assert (_fact("stream-snv", "STRIH_JXS_PROGRAM_PORT"), _fact("stream-snv", "STRIH_JXS_PROGRAM_PIN_MS")) == ("7100", "893")
    # issue 1535 (owner 18.11.2026): PP moves to the JPEG XS link like SNV
    assert _fact("strih-pp", "STRIH_JXS_CAMERAS") == "1:7001 4:7004 6:7006 7:7007"
    assert _fact("strih-pp", "STRIH_JXS_CAMERA_PIN_MS") == "70"   # issue 1553: the same one-frame reserve at PP
    # issue 1589 (owner 13.12.2026): the separate rig caps no camera input on either strih (the issue-1569 4 bpp
    # cap is the joint rig's, rig_layout.JOINT_CAMERA_MAX_BPP)
    assert (_fact("strih-snv", "STRIH_JXS_CAMERA_MAX_BPP"), _fact("strih-pp", "STRIH_JXS_CAMERA_MAX_BPP")) == ("0", "0")
    assert (_fact("stream-pp", "STRIH_JXS_PROGRAM_PORT"), _fact("stream-pp", "STRIH_JXS_PROGRAM_PIN_MS")) == ("7100", "163")
    # the program facts stay none on a strih, the camera facts none on a stream
    for box, keys in (("strih-snv", JXS_KEYS[3:]), ("strih-pp", JXS_KEYS[3:]),
                      ("stream-snv", JXS_KEYS[:3]), ("stream-pp", JXS_KEYS[:3])):
        for key in keys:
            assert _fact(box, key) == "none", (box, key)
    for box in ("strih-snv", "strih-pp"):
        for n in [e.split(":")[0] for e in _fact(box, "STRIH_JXS_CAMERAS").split()]:
            assert n in _fact(box, "STRIH_CAMERAS").split(), (box, n)


def test_every_fact_file_loads():
    for box in ("strih-snv", "stream-snv", "strih-pp", "stream-pp"):
        r = _bash('strih_box_load "$1"', box)
        assert r.returncode == 0, (box, r.stderr)


def test_the_camera_pin_is_the_owners_one_frame_reserve_at_a_133_ms_grid_age():
    # ROZHODNUTE 6546700019 (pin_for_frames(3, 1, 33.3 ms) = 36, the 100 ms grid age) plus the owner's one more
    # frame (issue 1569 comment 7350166274, 2.12.2026): pin_for_frames(3, 2, 33.3 ms) = 70, present_age_ms(70) = 133.3
    g = _load("genlock_n2_grid", SCRIPTS / "genlock_n2_grid.py")
    si = g.source_interval_ns(g.canvas_interval_from_fps(30), 1)
    pin = int(_fact("strih-snv", "STRIH_JXS_CAMERA_PIN_MS"))
    assert g.pin_for_frames(3, 2, si) == pin and round(g.present_age_ms(pin, si), 1) == 133.3


def test_the_pin_range_is_the_jxs_source_clamp():
    src = SRC_DECIDE.read_text()
    lo = re.search(r"#define CB_JXS_LATENCY_MS_MIN (\d+)", src).group(1)
    hi = re.search(r"#define CB_JXS_LATENCY_MS_MAX (\d+)", src).group(1)
    r = _bash('printf "%s %s\\n" "$STRIH_BOX_JXS_PIN_MS_MIN" "$STRIH_BOX_JXS_PIN_MS_MAX"')
    assert r.stdout.split() == [lo, hi]


@pytest.mark.parametrize("args, ok, why", [
    (("strih", "2 3 5", "2:7002 3:7003 5:7000", "36", "none", "none"), True, ""),
    (("strih", "2 3 5", "none", "none", "none", "none"), True, ""),
    (("stream", "none", "none", "none", "7100", "1087"), True, ""),
    (("stream", "none", "none", "none", "none", "none"), True, ""),
    (("strih", "2 3 5", "6:7006", "36", "none", "none"), False, "not one of this box's STRIH_CAMERAS"),
    (("strih", "2 3 5", "2:7002 2:7003", "36", "none", "none"), False, "camera 2 twice"),
    (("strih", "2 3 5", "2:7002 3:7002", "36", "none", "none"), False, "port 7002 to two cameras"),
    (("strih", "2 3 5", "2:80", "36", "none", "none"), False, "not N:PORT"),
    (("strih", "2 3 5", "2-7002", "36", "none", "none"), False, "not N:PORT"),
    (("strih", "2 3 5", "02:7002", "36", "none", "none"), False, "not N:PORT"),
    (("strih", "2 3 5", "2:7002", "none", "none", "none"), False, "STRIH_JXS_CAMERA_PIN_MS"),
    (("strih", "2 3 5", "2:7002", "2", "none", "none"), False, "STRIH_JXS_CAMERA_PIN_MS"),
    (("strih", "2 3 5", "2:7002", "2001", "none", "none"), False, "STRIH_JXS_CAMERA_PIN_MS"),
    (("strih", "2 3 5", "none", "36", "none", "none"), False, "must be none while STRIH_JXS_CAMERAS is none"),
    (("stream", "none", "2:7002", "36", "none", "none"), False, "none on the stream role"),
    (("strih", "2 3 5", "none", "none", "7100", "1087"), False, "none on the strih role"),
    (("stream", "none", "none", "none", "7100", "none"), False, "STRIH_JXS_PROGRAM_PIN_MS"),
    (("stream", "none", "none", "none", "none", "1087"), False, "must be none while STRIH_JXS_PROGRAM_PORT"),
    (("stream", "none", "none", "none", "70000", "1087"), False, "UDP port 1024..65535"),
    (("stream", "none", "none", "none", "1000", "1087"), False, "UDP port 1024..65535"),
    (("strih", "2 3 5", "2:1023", "36", "none", "none"), False, "not N:PORT"),
    (("strih", "2 3 5", "2:1024", "36", "none", "none"), True, ""),
])
def test_the_jxs_facts_validator(args, ok, why):
    role, cams, jc, cpin, pport, ppin = args
    cbpp = "none" if jc == "none" else "4"
    r = _bash('strih_box_jxs_facts_ok "$1" "$2" "$3" "$4" "$5" "$6" "$7" "T: "', role, cams, jc, cpin, cbpp, pport,
              ppin)
    assert (r.returncode == 0) == ok, (args, r.stderr)
    if why:
        assert why in r.stderr, r.stderr


# --- the receiver bpp cap of the camera inputs (issue 1569 audit, 1.12.2026) ---------------------------

def test_the_bpp_cap_range_is_the_jxs_source_limit():
    # a cap above CB_JXS_MAX_BPP_LIMIT would read as "no limit" in jxs-source (cb_jxs_max_bpp), so refuse it
    lim = re.search(r"#define CB_JXS_MAX_BPP_LIMIT (\d+)", SRC_DECIDE.read_text()).group(1)
    assert _bash('printf "%s\\n" "$STRIH_BOX_JXS_MAX_BPP_MAX"').stdout.strip() == lim


@pytest.mark.parametrize("cbpp, ok", [("0", True), ("4", True), ("12", True), ("x", False), ("-1", False),
                                      ("33", False), ("13", False), ("04", False), ("", False), ("none", False),
                                      ("\u0664", False)])
def test_the_camera_bpp_cap_is_a_whole_number_0_to_12_while_cameras_are_declared(cbpp, ok):
    r = _bash('strih_box_jxs_facts_ok strih "2 3 5" "2:7002" 36 "$1" none none "T: "', cbpp,
              env={"LC_ALL": "en_US.UTF-8"})
    assert (r.returncode == 0) == ok, (cbpp, r.stderr)
    if not ok:
        assert "STRIH_JXS_CAMERA_MAX_BPP" in r.stderr, r.stderr


@pytest.mark.parametrize("cbpp, ok", [("none", True), ("0", False), ("4", False)])
def test_the_camera_bpp_cap_is_none_while_no_camera_is_declared(cbpp, ok):
    for role, cams in (("strih", "2 3 5"), ("stream", "none")):
        r = _bash('strih_box_jxs_facts_ok "$1" "$2" none none "$3" none none "T: "', role, cams, cbpp)
        assert (r.returncode == 0) == ok, (role, cbpp, r.stderr)
        if not ok:
            assert "STRIH_JXS_CAMERA_MAX_BPP" in r.stderr and "must be none" in r.stderr, r.stderr


@pytest.mark.separate_layout
def test_the_separate_strih_snv_caps_no_camera_input_and_the_program_input_stays_uncapped():
    # issue 1589 (owner 13.12.2026): the 4 bpp cap is the joint rig's (rig_layout.JOINT_CAMERA_MAX_BPP)
    specs = oji.parse_manifest(_manifest("strih-snv"))
    assert specs and all(s.name.startswith("JXS cam") for s in specs)
    assert {s.name: s.settings["jxs_max_bpp"] for s in specs} == {s.name: 0 for s in specs}
    (s,) = oji.parse_manifest(_manifest("stream-snv"))
    assert s.name == "JXS PGM src" and s.settings["jxs_max_bpp"] == 0
    (s,) = oji.parse_manifest(_manifest("stream-pp"))
    assert s.name == "JXS PGM src" and s.settings["jxs_max_bpp"] == 0


def test_a_bad_bpp_cap_in_a_fact_file_refuses_to_load(tmp_path):
    for f in FACTS_DIR.glob("*.env"):
        shutil.copy(f, tmp_path)
    p = tmp_path / "strih-snv.env"
    t = p.read_text()
    (line,) = [ln for ln in t.split("\n") if ln.startswith("STRIH_JXS_CAMERA_MAX_BPP=")]
    p.write_text(t.replace(f"\n{line}\n", "\nSTRIH_JXS_CAMERA_MAX_BPP=33\n"))
    r = _bash('strih_box_load strih-snv', env={"STRIH_BOXES_DIR": str(tmp_path)})
    assert r.returncode != 0 and "STRIH_JXS_CAMERA_MAX_BPP '33'" in r.stderr, r.stderr


@pytest.mark.separate_layout
def test_a_fact_file_with_a_bad_jxs_fact_refuses_to_load(tmp_path):
    for f in FACTS_DIR.glob("*.env"):
        shutil.copy(f, tmp_path)
    p = tmp_path / "strih-snv.env"
    p.write_text(p.read_text().replace("STRIH_JXS_CAMERAS=2:7002 3:7003 5:7000", "STRIH_JXS_CAMERAS=2:7002 7:7007"))
    r = _bash('strih_box_load strih-snv', env={"STRIH_BOXES_DIR": str(tmp_path)})
    assert r.returncode != 0 and "camera 7 is not one of this box's STRIH_CAMERAS" in r.stderr


def test_port_of_reads_one_camera():
    r = _bash('strih_box_jxs_port_of "2:7002 3:7003 5:7000" 5; strih_box_jxs_port_of "2:7002 12:7012" 1; '
              'strih_box_jxs_port_of none 2')
    assert r.stdout.splitlines() == ["7000", "none", "none"]


# --- the manifest ---------------------------------------------------------------------------------------

def _manifest(box, env=None):
    r = _bash('strih_box_load "$1"\nstrih_jxs_seed_manifest_json', box, env=env)
    assert r.returncode == 0, r.stderr
    return r.stdout


@pytest.mark.separate_layout
def test_strih_snv_declares_its_three_camera_inputs():
    specs = oji.parse_manifest(_manifest("strih-snv"))
    assert [(s.name, s.scene) for s in specs] == [("JXS cam2 src", "JXS cam2"), ("JXS cam3 src", "JXS cam3"),
                                                  ("JXS cam5 src", "JXS cam5")]
    assert [(s.settings["jxs_port"], s.settings["jxs_camera"]) for s in specs] == [(7002, 2), (7003, 3), (7000, 5)]
    for s in specs:
        assert s.settings["genlock_latency_ms_src"] == 70 and s.settings["genlock_grid"] is True
        assert s.settings["genlock_fifo"] is True and s.settings["jxs_max_bpp"] == 0  # issue 1589


def test_stream_snv_declares_its_program_input_on_the_programs_stream_id():
    sid = int(re.search(r"#define CB_JXS_OUT_STREAM_ID_DEFAULT (\d+)u", OUT_DECIDE.read_text()).group(1))
    assert _bash('printf "%s\\n" "$STRIH_JXS_PROGRAM_STREAM_ID"').stdout.strip() == str(sid)
    (s,) = oji.parse_manifest(_manifest("stream-snv"))
    assert s.name == "JXS PGM src" and s.scene == "JXS PGM"
    assert s.settings == {"jxs_port": 7100, "jxs_camera": sid, "jxs_max_bpp": 0, "genlock_latency_ms_src": 893,
                          "genlock_fifo": True, "genlock_grid": False, "jxs_hold_ms": 800,
                          "jxs_sender": _fact("strih-snv", "STRIH_IP")}  # issue 1561: only from strih-snv


@pytest.mark.separate_layout
def test_the_pp_boxes_declare_their_four_camera_inputs_and_the_program_input():
    specs = oji.parse_manifest(_manifest("strih-pp"))
    assert [(s.name, s.scene) for s in specs] == [(f"JXS cam{n} src", f"JXS cam{n}") for n in (1, 4, 6, 7)]
    assert [(s.settings["jxs_port"], s.settings["jxs_camera"]) for s in specs] == [(7001, 1), (7004, 4), (7006, 6),
                                                                                  (7007, 7)]
    for s in specs:
        assert s.settings["genlock_latency_ms_src"] == 70 and s.settings["genlock_grid"] is True
    sid = int(re.search(r"#define CB_JXS_OUT_STREAM_ID_DEFAULT (\d+)u", OUT_DECIDE.read_text()).group(1))
    (s,) = oji.parse_manifest(_manifest("stream-pp"))
    assert s.name == "JXS PGM src" and s.scene == "JXS PGM"
    assert s.settings == {"jxs_port": 7100, "jxs_camera": sid, "jxs_max_bpp": 0, "genlock_latency_ms_src": 163,
                          "genlock_fifo": True, "genlock_grid": False, "jxs_hold_ms": 70,
                          "jxs_sender": _fact("strih-pp", "STRIH_IP")}  # issue 1561: only from strih-pp


def test_a_venue_that_declares_no_jpeg_xs_declares_nothing(tmp_path):
    env = _ndi_only_pp(tmp_path)
    assert _manifest("strih-pp", env) == "" and _manifest("stream-pp", env) == ""


# --- the program target ----------------------------------------------------------------------------------

def test_the_program_target_is_the_venues_stream_box():
    r = _bash('for b in strih-snv stream-snv strih-pp stream-pp; do strih_box_load "$b"; strih_jxs_program_target; done')
    assert r.stdout.splitlines() == [f"{STREAM_SNV}:7100", "none", "10.77.8.204:7100", "none"], r.stderr
    assert _fact("stream-pp", "STRIH_IP") == "10.77.8.204"


def test_a_venue_that_declares_no_program_has_no_program_target(tmp_path):
    r = _bash('for b in strih-pp stream-pp; do strih_box_load "$b"; strih_jxs_program_target; done',
              env=_ndi_only_pp(tmp_path))
    assert r.stdout.splitlines() == ["none", "none"], r.stderr


def test_two_stream_boxes_in_one_venue_refuse(tmp_path):
    for f in FACTS_DIR.glob("*.env"):
        shutil.copy(f, tmp_path)
    (tmp_path / "stream-xx.env").write_text((FACTS_DIR / "stream-snv.env").read_text())
    r = _bash('strih_box_load strih-snv; strih_jxs_program_target', env={"STRIH_BOXES_DIR": str(tmp_path)})
    assert r.returncode != 0 and "two stream boxes" in r.stderr


# --- the program output file -----------------------------------------------------------------------------

def test_the_render_of_the_live_file_is_the_live_file(tmp_path):
    f = tmp_path / "jxs-output.json"
    f.write_text(LIVE_OUTPUT)
    r = _bash(f'strih_jxs_output_render "$1" {STREAM_SNV}:7100 100', f)
    assert r.stdout == LIVE_OUTPUT


def test_the_render_keeps_the_operators_keys_and_refuses_garbage(tmp_path):
    f = tmp_path / "jxs-output.json"
    f.write_text('{"jxs_pace_mbps": 900, "jxs_bpp_max": 6, "enabled": false, "x": 1}')
    out = json.loads(_bash(f'strih_jxs_output_render "$1" {STREAM_SNV}:7100 100', f).stdout)
    assert out == {"enabled": True, "jxs_target": f"{STREAM_SNV}:7100", "jxs_stream_id": 100, "jxs_bpp_min": 0,
                   "jxs_bpp_max": 6, "jxs_cores": "", "jxs_pace_mbps": 900, "x": 1}
    f.write_text("[]")
    assert _bash('strih_jxs_output_render "$1" t 100', f).returncode == 3


# --- setup-strih step 6, end to end on temp paths -------------------------------------------------------

def _seams(tmp_path, mask=None):
    # issue 1569: the OBS mask file the encoder cores follow; absent by default (a box before step 11)
    mf = tmp_path / "etc" / "strih-isolated-cpus.conf"
    if mask is not None:
        mf.parent.mkdir(parents=True, exist_ok=True)
        mf.write_text(mask + "\n")
    return {"STRIH_JXS_SEED_MANIFEST": str(tmp_path / "opt" / "jxs-seed.json"),
            "STRIH_JXS_SEEDER_BIN": str(tmp_path / "bin" / "obs_jxs_inputs.py"),
            "STRIH_JXS_OBS_MASK_FILE": str(mf),
            # issue 1553: the sender's RLIMIT_NICE grant (a temp limits.d, no user manager to raise)
            "STRIH_JXS_LIMITS_DIR": str(tmp_path / "limits.d"), "STRIH_JXS_USER_MANAGER_PID": "0",
            "STRIH_JXS_GRANT_OWNER": "%s:%s" % (subprocess.run(["id", "-un"], capture_output=True, text=True).stdout.strip(),
                                                subprocess.run(["id", "-gn"], capture_output=True, text=True).stdout.strip())}


def _provision(tmp_path, box, env=None):
    home = tmp_path / "home"
    user = subprocess.run(["id", "-un"], capture_output=True, text=True).stdout.strip()
    return _bash('strih_box_load "$1"\nstrih_jxs_provision "$2/.config/obs-studio" "$3" "$2" "$4"',
                 box, home, user, REPO, env=dict(_seams(tmp_path), **(env or {})), baseline=True), home


def test_step6_on_strih_snv_writes_the_manifest_the_seeder_and_the_live_output_file(tmp_path):
    r, home = _provision(tmp_path, "strih-snv")
    assert r.returncode == 0, r.stdout + r.stderr
    out = home / ".config/obs-studio/plugin_config/distroav/jxs-output.json"
    assert out.read_text() == RESEND_OUTPUT and oct(out.stat().st_mode & 0o777) == "0o644"
    assert (tmp_path / "opt" / "jxs-seed.json").read_text() == _manifest("strih-snv")
    seeder = tmp_path / "bin" / "obs_jxs_inputs.py"
    assert seeder.read_bytes() == (SCRIPTS / "obs_jxs_inputs.py").read_bytes() and os.access(seeder, os.X_OK)
    # a re-run touches nothing
    r, _ = _provision(tmp_path, "strih-snv")
    assert r.returncode == 0 and "unchanged" in r.stdout and "written" not in r.stdout, r.stdout


def test_step6_on_the_stream_box_writes_its_manifest_and_no_output_file(tmp_path):
    r, home = _provision(tmp_path, "stream-snv")
    assert r.returncode == 0, r.stderr
    assert oji.parse_manifest((tmp_path / "opt" / "jxs-seed.json").read_text())[0].name == "JXS PGM src"
    assert not (home / ".config/obs-studio/plugin_config").exists()


@pytest.mark.separate_layout
def test_step6_on_strih_pp_writes_its_manifest_and_the_output_file_to_stream_pp(tmp_path):
    r, home = _provision(tmp_path, "strih-pp")
    assert r.returncode == 0, r.stdout + r.stderr
    assert (tmp_path / "opt" / "jxs-seed.json").read_text() == _manifest("strih-pp")
    out = json.loads((home / ".config/obs-studio/plugin_config/distroav/jxs-output.json").read_text())
    assert out["enabled"] is True and out["jxs_target"] == "10.77.8.204:7100" and out["jxs_stream_id"] == 100


def test_step6_on_a_box_of_a_venue_without_jpeg_xs_writes_nothing_jxs(tmp_path):
    r, home = _provision(tmp_path, "strih-pp", _ndi_only_pp(tmp_path))
    assert r.returncode == 0, r.stderr
    assert not (tmp_path / "opt" / "jxs-seed.json").exists() and not (home / ".config").exists()
    assert "left as it is" in r.stdout


def test_step6_moves_an_unparseable_output_file_aside(tmp_path):
    out = tmp_path / "home/.config/obs-studio/plugin_config/distroav/jxs-output.json"
    out.parent.mkdir(parents=True)
    out.write_text("not json")
    r, _ = _provision(tmp_path, "strih-snv")
    assert r.returncode == 0, r.stderr
    assert out.read_text() == RESEND_OUTPUT
    assert [p.read_text() for p in out.parent.glob("jxs-output.json.bak-*")] == ["not json"]


def test_step6_never_reads_or_writes_through_a_planted_symlink(tmp_path):
    # setup runs as root in the desktop user's tree: a link to a root-only JSON file must leak nothing
    secret = tmp_path / "root-only.json"
    secret.write_text('{"api_key": "SECRET-ROOT-ONLY-VALUE"}')
    out = tmp_path / "home/.config/obs-studio/plugin_config/distroav/jxs-output.json"
    out.parent.mkdir(parents=True)
    out.symlink_to(secret)
    r, _ = _provision(tmp_path, "strih-snv")
    assert r.returncode != 0 and "is a symlink" in r.stderr
    assert out.is_symlink() and secret.read_text() == '{"api_key": "SECRET-ROOT-ONLY-VALUE"}'
    # the render alone refuses the link too (O_NOFOLLOW), and a non-regular file
    assert _bash('strih_jxs_output_render "$1" t 100', out).returncode == 4
    fifo = tmp_path / "fifo.json"
    os.mkfifo(fifo)
    assert _bash('strih_jxs_output_render "$1" t 100', fifo).returncode == 4


def test_step6_disables_a_hand_enabled_output_where_the_venue_declares_none(tmp_path):
    out = tmp_path / "home/.config/obs-studio/plugin_config/distroav/jxs-output.json"
    out.parent.mkdir(parents=True)
    out.write_text(LIVE_OUTPUT)
    ndi = _ndi_only_pp(tmp_path)
    r, home = _provision(tmp_path, "strih-pp", ndi)
    assert r.returncode == 0, r.stderr
    d = json.loads(out.read_text())
    assert d["enabled"] is False and d["jxs_target"] == f"{STREAM_SNV}:7100" and d["jxs_pace_mbps"] == 0
    r = _verify(tmp_path, "strih-pp", home, env=ndi)
    assert "FAIL" not in r.stdout, r.stdout
    # a disabled file is left alone
    r, _ = _provision(tmp_path, "strih-pp", ndi)
    assert "nothing enabled" in r.stdout


# --- verify-strih item 49's config rows ------------------------------------------------------------------

def _closed_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def _verify(tmp_path, box, home, obs_runs=False, env=None):
    env = dict(_seams(tmp_path), STRIH_JXS_OBS_PORT=str(_closed_port()),
               STRIH_OPERATOR_OBS_RUNNING_CMD="true" if obs_runs else "false", **(env or {}))
    return _bash('ok() { echo "PASS $1"; }\nbad() { echo "FAIL $1"; }\nnote() { echo "NOTE $1"; }\n'
                 'strih_box_load "$1"\nstrih_jxs_config_verify_row "$2"', box, home, env=env)


def test_verify_fails_an_unreachable_websocket_while_obs_runs(tmp_path):
    _, home = _provision(tmp_path, "strih-snv")
    lines = _verify(tmp_path, "strih-snv", home, obs_runs=True).stdout.splitlines()
    assert lines[1].startswith("FAIL (jxs-inputs) OBS WebSocket 127.0.0.1:") and "OBS runs" in lines[1]


def test_verify_passes_a_provisioned_strih_with_obs_down(tmp_path):
    _, home = _provision(tmp_path, "strih-snv")
    r = _verify(tmp_path, "strih-snv", home)
    assert r.returncode == 0, r.stderr
    lines = r.stdout.splitlines()
    assert lines[0].startswith("PASS (jxs-seed)")
    assert lines[1].startswith("NOTE (jxs-inputs) OBS WebSocket 127.0.0.1:")
    assert lines[2].startswith("PASS (jxs-output)") and f"{STREAM_SNV}:7100" in lines[2]


def test_verify_fails_a_hand_state_strih(tmp_path):
    home = tmp_path / "home"
    out = home / ".config/obs-studio/plugin_config/distroav/jxs-output.json"
    out.parent.mkdir(parents=True)
    out.write_text(LIVE_OUTPUT.replace(f"{STREAM_SNV}:7100", f"{STREAM_SNV}:7101"))
    r = _verify(tmp_path, "strih-snv", home)
    fails = [ln for ln in r.stdout.splitlines() if ln.startswith("FAIL")]
    assert any("(jxs-seed)" in ln and "missing or differs" in ln for ln in fails), r.stdout
    assert any("(jxs-output)" in ln and f"{STREAM_SNV}:7101" in ln for ln in fails), r.stdout


def test_verify_fails_a_stale_installed_manifest(tmp_path):
    _, home = _provision(tmp_path, "strih-snv")
    m = tmp_path / "opt" / "jxs-seed.json"
    old = m.read_text()
    new = old.replace('"genlock_latency_ms_src": 70', '"genlock_latency_ms_src": 3')
    assert new != old, "the edit must really make the installed manifest stale"
    m.write_text(new)
    assert "FAIL (jxs-seed)" in _verify(tmp_path, "strih-snv", home).stdout


def test_verify_on_a_box_of_a_venue_without_jpeg_xs_notes_and_fails_a_hand_enabled_output(tmp_path):
    home = tmp_path / "home"
    ndi = _ndi_only_pp(tmp_path)
    r = _verify(tmp_path, "strih-pp", home, env=ndi)
    assert [ln.split(" ", 2)[:2] for ln in r.stdout.splitlines()] == [["NOTE", "(jxs-seed)"], ["NOTE", "(jxs-output)"]]
    out = home / ".config/obs-studio/plugin_config/distroav/jxs-output.json"
    out.parent.mkdir(parents=True)
    out.write_text(LIVE_OUTPUT)
    assert "FAIL (jxs-output)" in _verify(tmp_path, "strih-pp", home, env=ndi).stdout


@pytest.mark.separate_layout
def test_verify_passes_a_provisioned_strih_pp_with_obs_down(tmp_path):
    _, home = _provision(tmp_path, "strih-pp")
    lines = _verify(tmp_path, "strih-pp", home).stdout.splitlines()
    assert lines[0].startswith("PASS (jxs-seed)"), lines
    out = [ln for ln in lines if ln.startswith(("PASS (jxs-output)", "FAIL (jxs-output)"))]
    assert len(out) == 1 and out[0].startswith("PASS") and "10.77.8.204:7100" in out[0], lines
    assert not [ln for ln in lines if ln.startswith("FAIL")], lines


# --- the wiring ------------------------------------------------------------------------------------------

def test_setup_strih_step6_calls_it_once_after_the_seed_manifest_within_budget():
    s = SETUP.read_text()
    assert len(s.splitlines()) <= 1000
    assert s.count("strih_jxs_provision ") == 1
    step6 = s[s.index('step 6 "'):s.index('step 7 "')]
    assert step6.index("obs_box_seed_manifest_json > /opt/camera-box/strih-seed.json") \
        < step6.index('strih_jxs_provision "$OBS_CFG" "$DESKTOP_USER" "$USER_HOME" "${HERE}/.." || fail')


def test_verify_strih_runs_the_config_rows_next_to_item_49_within_budget():
    v = VERIFY.read_text()
    assert len(v.splitlines()) <= 1000
    i = v.index('strih_jxs_verify_row "$LOG"')
    j = v.index('strih_jxs_config_verify_row "$USER_HOME"')
    assert i < j and "\n" not in v[v.index("\n", i) + 1:j]


def test_strih_provision_sources_the_lib():
    p = PROVISION.read_text()
    assert '. "$(dirname "${BASH_SOURCE[0]}")/strih-jxs-provision.sh"' in p


def test_the_launcher_runs_the_jxs_seed_after_the_scene_seed_only_with_a_manifest():
    w = START.read_text()
    scn = w.index('python3 "$SCN" --bootstrap')
    guard = w.index('if [ -f "$JXS_MANIFEST" ]; then')
    jxs = w.index('if python3 "$JXS_SEED" --bootstrap --manifest "$JXS_MANIFEST"; then')
    assert scn < guard < jxs < w.index('wait "$OBS_PID"')
    # the launcher reads the same overrides as the lib
    assert 'JXS_SEED="${STRIH_JXS_SEEDER_BIN:-/usr/local/bin/obs_jxs_inputs.py}"' in w
    assert 'JXS_MANIFEST="${STRIH_JXS_SEED_MANIFEST:-/opt/camera-box/jxs-seed.json}"' in w
    # the launcher's default paths are the lib's
    lib = LIB.read_text()
    assert 'STRIH_JXS_SEED_MANIFEST="${STRIH_JXS_SEED_MANIFEST:-/opt/camera-box/jxs-seed.json}"' in lib
    assert 'STRIH_JXS_SEEDER_BIN="${STRIH_JXS_SEEDER_BIN:-/usr/local/bin/obs_jxs_inputs.py}"' in lib
    assert oji.MANIFEST_PATH == "/opt/camera-box/jxs-seed.json"


# --- issue 1569: the program encoder's cores follow the OBS mask (the strih CPU map) ---------------------

def test_the_render_puts_the_given_cores_over_the_operators_and_disable_keeps_them(tmp_path):
    f = tmp_path / "jxs-output.json"
    f.write_text(LIVE_OUTPUT.replace('"jxs_cores": ""', '"jxs_cores": "2-14"'))
    out = json.loads(_bash(f'strih_jxs_output_render "$1" {STREAM_SNV}:7100 100 "" 4-15', f).stdout)
    assert out["jxs_cores"] == "4-15", out
    out = json.loads(_bash('strih_jxs_output_render "$1" none 0 disable 4-15', f).stdout)
    assert out["jxs_cores"] == "2-14" and out["enabled"] is False, out


def test_step6_writes_the_obs_mask_as_the_encoder_cores_and_a_rerun_is_quiet(tmp_path):
    env = _seams(tmp_path, mask="4-15")
    home = tmp_path / "home"
    out = home / ".config/obs-studio/plugin_config/distroav/jxs-output.json"
    out.parent.mkdir(parents=True)
    out.write_text(LIVE_OUTPUT.replace('"jxs_cores": ""', '"jxs_cores": "2-14"'))   # the live 1.12 state
    r, home = _provision(tmp_path, "strih-snv", env=env)
    assert r.returncode == 0, r.stdout + r.stderr
    assert json.loads(out.read_text())["jxs_cores"] == "4-15"
    assert "jxs_cores = the OBS mask 4-15" in r.stdout, r.stdout
    r, _ = _provision(tmp_path, "strih-snv", env=env)
    assert r.returncode == 0 and "written" not in r.stdout, r.stdout


def test_step6_without_a_mask_file_keeps_the_operators_cores_and_says_so(tmp_path):
    home = tmp_path / "home"
    out = home / ".config/obs-studio/plugin_config/distroav/jxs-output.json"
    out.parent.mkdir(parents=True)
    out.write_text(LIVE_OUTPUT.replace('"jxs_cores": ""', '"jxs_cores": "2-14"'))
    r, _ = _provision(tmp_path, "strih-snv")
    assert r.returncode == 0, r.stdout + r.stderr
    assert json.loads(out.read_text())["jxs_cores"] == "2-14"
    assert "no OBS mask in" in r.stdout and "jxs_cores kept" in r.stdout, r.stdout


def _cores_row(tmp_path, cores, mask):
    tmp_path.mkdir(parents=True, exist_ok=True)
    f = tmp_path / "jxs-output.json"
    f.write_text(LIVE_OUTPUT.replace('"jxs_cores": ""', '"jxs_cores": "%s"' % cores))
    return _bash('ok() { echo "OK $*"; }; bad() { echo "BAD $*"; }; _strih_jxs_cores_row "$1"', f,
                 env=_seams(tmp_path, mask=mask)).stdout


@pytest.mark.parametrize("cores", ["", "2-14", "0-15", "4-14"])
def test_verify_fails_encoder_cores_that_are_not_the_obs_mask(tmp_path, cores):
    out = _cores_row(tmp_path, cores, "4-15")
    assert out.startswith("BAD (jxs-cores)") and "is not the OBS mask 4-15" in out, out


def test_verify_passes_the_mask_and_does_not_grade_without_a_mask_file(tmp_path):
    assert _cores_row(tmp_path, "4-15", "4-15").startswith("OK (jxs-cores)")
    assert _cores_row(tmp_path / "b", "2-14", None).startswith("OK (jxs-cores)")


def test_a_mask_file_that_is_not_a_cpulist_reads_as_no_mask(tmp_path):
    assert _bash('strih_jxs_obs_mask', env=_seams(tmp_path, mask="4-15; rm -rf x")).stdout == ""
    assert _bash('strih_jxs_obs_mask', env=_seams(tmp_path / "b", mask=" 4-15 ")).stdout == "4-15\n"
