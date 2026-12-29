"""issue 1387 slice 1b (design 6558387590): the full-path E2E, rig-mode TEST and the A/V soak measure the
JPEG XS path when the box facts declare it.

Covers scripts/lib/program-inputs.sh (the resolver, the [4i/8jxs] step, the rendered-input check, the
#856 recommendation, the burn unit's JPEG XS target), camera-set.sh's camera_strih_input and the four
CSV helpers that follow it, the one naming rule moved into strih-box-facts.sh, frozen-camera-gate.py's
scene map, the mv-reverify cure gates, and the wiring in recording-e2e.sh / rig-mode.sh / av-soak.sh.
Every lib call runs under the caller's `set -euo pipefail` with fakes on PATH or in a fake HERE dir;
no rig, no network (the hosts that do not name a fact file are TEST-NET addresses).
"""
import importlib.util
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SCRIPTS = REPO / "scripts"
LIB = SCRIPTS / "lib" / "program-inputs.sh"
CAMSET = SCRIPTS / "camera-set.sh"
FACTS = SCRIPTS / "lib" / "strih-box-facts.sh"
PROVISION = SCRIPTS / "lib" / "strih-jxs-provision.sh"
RIG = SCRIPTS / "rig-mode.sh"
BOXES = SCRIPTS / "strih-boxes"

# issue 1584: the SNV boxes' addresses are read from their facts (the renumber), never typed here.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from snv_facts_1584 import STREAM_SNV as SNV_STREAM, STRIH_SNV as SNV_STRIH  # noqa: E402
NOWHERE_A, NOWHERE_B = "192.0.2.10", "192.0.2.11"

# the harness never inherits a resolved state or an override from the runner's environment
_SCRUB = ("E2E_PROGRAM_PATH", "CAMERA_STRIH_JXS_SET", "STRIH_PROG_SOURCE", "STREAM_PROG_SOURCE",
          "STRIH_PROG_SCENE", "STREAM_PROG_SCENE", "CAMERA_ACTIVE_SET", "CAMERA_SOURCE_BOX",
          "CAMERA_ALIGN_SET", "STRIH_BOXES_DIR", "OBS_FLEET", "STRIH_LX_IP", "MEASUREMENT_EQ",
          "COLD_CUT_BYPASS_CAM", "PRERECORD_PHASE_CALIBRATE", "ALL_CAMBOX", "PREFLIGHT_EXCLUDED_CAMS",
          "PROGRAM_INPUTS_STREAM_PIN_MS",
          "AV_SYNC_APPLY_OFFSET_MS", "AV_SYNC_HELD_REASON", "OUTDIR", "RUN_ID", "STRIH_IP", "STREAM_IP",
          "OBS_PASSWORD", "AV_SOAK_STRIH_INPUT_FMT")


def _env(extra=None):
    e = {k: v for k, v in os.environ.items() if k not in _SCRUB}
    e.update(extra or {})
    return e


def _bash(body, *args, env=None, libs=(CAMSET, LIB), strict="set -euo pipefail"):
    """Run BODY after sourcing LIBS under the caller's strict mode; ARGS are $1.. (never spliced)."""
    src = "".join(f'. "{p}"\n' for p in libs)
    return subprocess.run(["bash", "-c", f"{strict}\n{src}{body}", "harness", *args],
                          capture_output=True, text=True, env=_env(env), timeout=180)


def _fact(box, key, boxes_dir=None):
    env = {"STRIH_BOXES_DIR": str(boxes_dir)} if boxes_dir else None
    r = _bash('strih_box_load "$1" >/dev/null; strih_box_fact "$2"', box, key, env=env, libs=(FACTS,))
    assert r.returncode == 0, r.stderr
    return r.stdout


RESOLVED = ('printf "path=%s\\nset=%s\\nstrih=%s\\nstream=%s\\npin=%s\\n" "$E2E_PROGRAM_PATH" '
            '"$CAMERA_STRIH_JXS_SET" "${STRIH_PROG_SOURCE:-<unset>}" "${STREAM_PROG_SOURCE:-<unset>}" '
            '"$PROGRAM_INPUTS_STREAM_PIN_MS"')


def _resolved(stdout):
    return dict(line.split("=", 1) for line in stdout.splitlines() if "=" in line)


def _snv_jxs_cams():
    return " ".join(f"cam{e.split(':')[0]}" for e in _fact("strih-snv", "STRIH_JXS_CAMERAS").split())


def _source_of(cams):
    """The E2E source among CAMS (issue 1569: the committed layout decides them): cam5 (the test camera's
    USB-C) while it is one of them, else the first strih-routable one (cam2, the painter, never is)."""
    cams = cams.split()
    return "cam5" if "cam5" in cams else next(c for c in cams if c != "cam2")


# ---------------------------------------------------------------------------------------------------
# the resolver


@pytest.mark.separate_layout
def test_the_snv_venue_resolves_to_the_jpeg_xs_path_from_the_facts():
    r = _bash(f'program_inputs_resolve "$1" "$2" cam5\n{RESOLVED}', SNV_STRIH, SNV_STREAM)
    assert r.returncode == 0, r.stderr
    got = _resolved(r.stdout)
    assert got["path"] == "jxs"
    assert got["set"] == _snv_jxs_cams() == "cam2 cam3 cam5"
    assert got["strih"] == "JXS cam5 src"
    assert got["stream"] == "JXS PGM src"
    assert got["pin"] == _fact("stream-snv", "STRIH_JXS_PROGRAM_PIN_MS")
    assert "strih 'strih-snv'" in r.stderr and "stream 'stream-snv'" in r.stderr
    assert "[program-inputs] issue 1387: the jxs path" in r.stderr


@pytest.mark.separate_layout
def test_the_pp_venue_resolves_to_the_jpeg_xs_path_from_the_facts():
    # issue 1535 (owner 18.11.2026): PP on the JPEG XS link like SNV
    r = _bash(f'program_inputs_resolve "$1" "$2" cam1\n{RESOLVED}', "strih-pp.remote.lan", "stream-pp.remote.lan")
    assert r.returncode == 0, r.stderr
    got = _resolved(r.stdout)
    assert got["path"] == "jxs"
    assert got["set"] == "cam1 cam4 cam6 cam7"
    assert got["strih"] == "JXS cam1 src" and got["stream"] == "JXS PGM src"
    assert got["pin"] == _fact("stream-pp", "STRIH_JXS_PROGRAM_PIN_MS") == "163"
    assert "strih 'strih-pp'" in r.stderr and "stream 'stream-pp'" in r.stderr
    assert "[program-inputs] issue 1387: the jxs path" in r.stderr


def _ndi_only_pp(tmp_path):
    """The real fact files with every JPEG XS fact of the PP pair set back to `none`: a venue that declares no
    JPEG XS (PP until issue 1535)."""
    return _boxes_copy(tmp_path, [(f"{box}.env", key, "none") for box in ("strih-pp", "stream-pp")
                                  for key in ("STRIH_JXS_CAMERAS", "STRIH_JXS_CAMERA_PIN_MS",
                                              "STRIH_JXS_CAMERA_MAX_BPP", "STRIH_JXS_PROGRAM_PORT",
                                              "STRIH_JXS_PROGRAM_PIN_MS", "STRIH_JXS_CAMERA_RESEND")])


@pytest.mark.separate_layout  # issue 1569: strih-pp has cameras only in `separate`
def test_a_venue_that_declares_no_jpeg_xs_stays_on_the_ndi_path_and_presets_nothing(tmp_path):
    d = _ndi_only_pp(tmp_path)
    r = _bash(f'program_inputs_resolve "$1" "$2" cam1\n{RESOLVED}', "strih-pp.remote.lan", "stream-pp.remote.lan",
              env={"STRIH_BOXES_DIR": str(d)})
    assert r.returncode == 0, r.stderr
    got = _resolved(r.stdout)
    assert got["path"] == "ndi" and got["set"] == ""
    assert got["strih"] == "<unset>" and got["stream"] == "<unset>", "the NDI defaults stay the caller's own"
    assert "strih 'strih-pp'" in r.stderr and "stream 'stream-pp'" in r.stderr


def test_hosts_no_fact_file_names_read_ndi():
    r = _bash(f'program_inputs_resolve "$1" "$2" cam5\n{RESOLVED}', NOWHERE_A, NOWHERE_B)
    assert r.returncode == 0, r.stderr
    got = _resolved(r.stdout)
    assert got["path"] == "ndi" and got["set"] == ""


def test_program_path_ndi_is_the_default_when_nothing_resolved():
    r = _bash('program_path_ndi && echo NDI')
    assert r.returncode == 0 and r.stdout.strip() == "NDI"


def _boxes_copy(tmp_path, edits):
    d = tmp_path / "boxes"
    d.mkdir()
    for f in BOXES.glob("*.env"):
        shutil.copy(f, d / f.name)
    for name, key, value in edits:
        p = d / name
        lines = [f"{key}={value}" if ln.startswith(key + "=") else ln for ln in p.read_text().splitlines()]
        p.write_text("\n".join(lines) + "\n")
    return d


@pytest.mark.separate_layout
def test_a_venue_with_ndi_cameras_beside_jpeg_xs_ones_measures_each_on_its_one_input(tmp_path):
    """Issue 1569 (the joint rig): a camera NOT in STRIH_JXS_CAMERAS reaches the strih over NDI only, so the
    venue resolves the JPEG XS path and that camera is measured on `NDI camN` (one camera = one input)."""
    d = _boxes_copy(tmp_path, [("strih-snv.env", "STRIH_JXS_CAMERAS", "2:7002 3:7003")])
    r = _bash(f'program_inputs_resolve "$1" "$2" cam5\n{RESOLVED}\necho "IN5=$(camera_strih_input cam5)"',
              SNV_STRIH, SNV_STREAM, env={"STRIH_BOXES_DIR": str(d)})
    assert r.returncode == 0, r.stderr
    got = _resolved(r.stdout)
    assert got["path"] == "jxs" and got["set"] == "cam2 cam3" and got["strih"] == "NDI cam5"
    assert "IN5=NDI cam5" in r.stdout
    assert "MIXED" not in r.stderr and "NDI cameras 'cam5'" in r.stderr, r.stderr


def test_a_jpeg_xs_strih_with_a_stream_that_receives_no_jpeg_xs_program_refuses(tmp_path):
    d = _boxes_copy(tmp_path, [("stream-snv.env", "STRIH_JXS_PROGRAM_PORT", "none"),
                               ("stream-snv.env", "STRIH_JXS_PROGRAM_PIN_MS", "none")])
    r = _bash('program_inputs_resolve "$1" "$2" cam5 || echo "RC=$?"', SNV_STRIH, SNV_STREAM,
              env={"STRIH_BOXES_DIR": str(d)})
    assert "RC=1" in r.stdout, r.stderr
    assert "declares no JPEG XS program" in r.stderr and "MIXED venue" in r.stderr


def test_a_jpeg_xs_stream_with_an_ndi_strih_refuses(tmp_path):
    d = _boxes_copy(tmp_path, [("strih-snv.env", "STRIH_JXS_CAMERAS", "none"),
                               ("strih-snv.env", "STRIH_JXS_CAMERA_PIN_MS", "none"),
                               ("strih-snv.env", "STRIH_JXS_CAMERA_MAX_BPP", "none"),
                               ("strih-snv.env", "STRIH_JXS_CAMERA_RESEND", "none")])  # issue 1553
    r = _bash('program_inputs_resolve "$1" "$2" cam5 || echo "RC=$?"', SNV_STRIH, SNV_STREAM,
              env={"STRIH_BOXES_DIR": str(d)})
    assert "RC=1" in r.stdout, r.stderr
    assert "declares no JPEG XS camera" in r.stderr


def test_an_e2e_program_path_the_facts_contradict_refuses_and_a_matching_one_passes():
    r = _bash('program_inputs_resolve "$1" "$2" cam5 || echo "RC=$?"', SNV_STRIH, SNV_STREAM,
              env={"E2E_PROGRAM_PATH": "ndi"})
    assert "RC=1" in r.stdout and "E2E_PROGRAM_PATH=ndi but the box facts say jxs" in r.stderr
    r = _bash(f'program_inputs_resolve "$1" "$2" cam5\n{RESOLVED}', SNV_STRIH, SNV_STREAM,
              env={"E2E_PROGRAM_PATH": "jxs"})
    assert r.returncode == 0 and _resolved(r.stdout)["path"] == "jxs", r.stderr


def test_an_env_override_of_the_measured_inputs_wins():
    r = _bash(f'program_inputs_resolve "$1" "$2" cam5\n{RESOLVED}', SNV_STRIH, SNV_STREAM,
              env={"STRIH_PROG_SOURCE": "my strih", "STREAM_PROG_SOURCE": "my stream",
                   "CAMERA_STRIH_JXS_SET": "cam3"})
    got = _resolved(r.stdout)
    assert (got["strih"], got["stream"], got["set"]) == ("my strih", "my stream", "cam3")


def test_an_empty_source_camera_leaves_the_strih_input_to_the_caller():
    r = _bash(f'program_inputs_resolve "$1" "$2" ""\n{RESOLVED}', SNV_STRIH, SNV_STREAM)
    got = _resolved(r.stdout)
    assert got["strih"] == "<unset>" and got["stream"] == "JXS PGM src"


def test_a_fact_box_is_never_lost_to_sigpipe_under_pipefail(tmp_path):
    """The fleet-name -> fact-file lookup runs under the caller's pipefail. A `lister | grep -q` there
    read a matched box as missing whenever grep's early exit SIGPIPEd the lister (a flake seen in a
    parallel run). More fact-file names than a pipe holds make that SIGPIPE certain."""
    d = _boxes_copy(tmp_path, [])
    for i in range(8000):
        (d / f"zz-pad-{i:05d}.env").write_text("")
    r = _bash(f'program_inputs_resolve "$1" "$2" cam5\n{RESOLVED}', SNV_STRIH, SNV_STREAM,
              env={"STRIH_BOXES_DIR": str(d)})
    assert r.returncode == 0, r.stderr
    assert _resolved(r.stdout)["path"] == "jxs"


# ---------------------------------------------------------------------------------------------------
# camera-set.sh: camera_strih_input + the four CSV helpers; the one naming rule


def test_camera_strih_input_is_ndi_unless_the_camera_is_a_jpeg_xs_camera():
    r = _bash('for c in cam5 cam1; do printf "%s|" "$(camera_strih_input "$c")"; done; '
              'CAMERA_STRIH_JXS_SET="cam2 cam3 cam5"; '
              'for c in cam5 cam1 cam2; do printf "%s|" "$(camera_strih_input "$c")"; done', libs=(CAMSET,))
    assert r.stdout == "NDI cam5|NDI cam1|JXS cam5 src|NDI cam1|JXS cam2 src|", r.stderr


def test_the_four_csv_helpers_follow_the_measured_input_and_stay_ndi_without_a_set():
    body = ('printf "%s\\n" "$(camera_active_ndi_sources_csv)" "$(camera_align_ndi_sources_csv)" '
            '"$(camera_align_ndi_sources_excluding_csv cam3)" "$(camera_active_ndi_sources_excluding_csv cam2)"')
    ndi = _bash(body, libs=(CAMSET,), env={"CAMERA_ACTIVE_SET": "cam2 cam3 cam5"})
    assert ndi.stdout.splitlines() == ["NDI cam2,NDI cam3,NDI cam5", "NDI cam3,NDI cam5", "NDI cam5",
                                       "NDI cam3,NDI cam5"], ndi.stderr
    jxs = _bash(body, libs=(CAMSET,), env={"CAMERA_ACTIVE_SET": "cam2 cam3 cam5",
                                           "CAMERA_STRIH_JXS_SET": "cam2 cam3 cam5"})
    assert jxs.stdout.splitlines() == ["JXS cam2 src,JXS cam3 src,JXS cam5 src", "JXS cam3 src,JXS cam5 src",
                                       "JXS cam5 src", "JXS cam3 src,JXS cam5 src"], jxs.stderr


def test_the_naming_rule_lives_in_the_facts_loader_and_the_manifest_still_uses_it():
    assert "strih_jxs_input_name() {" in FACTS.read_text()
    assert "strih_jxs_input_name() {" not in PROVISION.read_text()
    r = _bash('strih_jxs_input_name 5; strih_jxs_input_name PGM', libs=(FACTS,))
    assert r.stdout.splitlines() == ["JXS cam5 src", "JXS PGM src"]
    r = _bash('strih_box_load strih-snv >/dev/null; strih_jxs_seed_manifest_json', libs=(FACTS, PROVISION))
    names = [i["name"] for i in json.loads(r.stdout)["inputs"]]
    assert names == [f"JXS {c} src" for c in _snv_jxs_cams().split()], r.stderr


# ---------------------------------------------------------------------------------------------------
# rig-mode.sh + av-soak.sh


RIG_PRINT = ('printf "path=%s\\nstrih=%s\\nstream=%s\\n" "${E2E_PROGRAM_PATH:-}" "$STRIH_PROG_SOURCE" "$STREAM_PROG_SOURCE"; '
             'obs_burn_targets')


def _rig(env=None):
    return subprocess.run(["bash", "-c", f'set -uo pipefail\n. "{RIG}"\n{RIG_PRINT}'], capture_output=True,
                          text=True, env=_env(env), timeout=180)


def test_rig_mode_test_burns_follow_the_jpeg_xs_inputs_on_the_snv_venue():
    r = _rig()
    assert r.returncode == 0, r.stderr
    lines = r.stdout.splitlines()
    src = _source_of(" ".join(f"cam{n}" for n in _fact("strih-snv", "STRIH_CAMERAS").split()))  # the default set
    assert lines[:3] == ["path=jxs", f"strih=JXS {src} src", "stream=JXS PGM src"]
    assert f"{SNV_STRIH}|JXS {src} src|strih" in lines and f"{SNV_STREAM}|JXS PGM src|stream" in lines


def test_rig_mode_on_a_venue_without_facts_keeps_the_ndi_defaults():
    r = _rig({"STRIH_IP": NOWHERE_A, "STREAM_IP": NOWHERE_B})
    assert r.returncode == 0, r.stderr
    src = _source_of(" ".join(f"cam{n}" for n in _fact("strih-snv", "STRIH_CAMERAS").split()))  # the default set
    assert r.stdout.splitlines()[:3] == ["path=ndi", f"strih=NDI {src}", "stream=NDI 2ME PGM"]


def test_rig_mode_resolves_between_the_hosts_and_the_burn_targets_above_the_source_guard():
    s = RIG.read_text()
    call = s.index('program_inputs_resolve "$STRIH_IP" "$STREAM_IP" "$RIG_SOURCE_BOX"')
    assert s.index('STREAM_IP="${STREAM_IP:-') < call   # issue 1584: the default is the fleet fact
    assert call < s.index('STRIH_PROG_SOURCE="${STRIH_PROG_SOURCE:-$RIG_SOURCE_STRIH_SOURCE}"')
    assert call < s.index('if [ "${BASH_SOURCE[0]}" != "${0}" ]; then')
    assert s.count('. "$RIG_MODE_DIR/lib/program-inputs.sh"') == 1


def test_rig_mode_event_latency_item_checks_the_measured_stream_input_against_the_fact():
    s = RIG.read_text()
    item = s[s.index("# --- item 6: stream PGM latency"):s.index("# --- item 7: NDI mapping")]
    assert '--source "$STREAM_PROG_SOURCE" --calibrated-ms "$calibrated_ms"' in item
    assert '--source "NDI 2ME PGM"' not in item
    assert 'program_path_ndi || calibrated_ms="${PROGRAM_INPUTS_STREAM_PIN_MS:-}"' in item
    assert item.index("av-sync-last.json") < item.index("program_path_ndi ||") < item.index("latency-check")


def test_the_e2e_burn_binary_must_carry_the_jpeg_xs_link():
    """The live run 41335442079: the burn unit got its CAMERA_BOX_JXS_TARGET, but its binary had no
    `jxs` feature, logged `the JPEG XS link stays off`, and the measured input never moved. The E2E runs
    the pinned release now (issue 1599); test_capture_release_1599.py drives the refusal."""
    lib = (Path(__file__).resolve().parents[2] / "scripts" / "lib" / "capture-release.sh").read_text()
    assert "svt_jpeg_xs_encoder" in lib


