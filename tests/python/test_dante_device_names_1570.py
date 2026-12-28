"""Issue 1570 (owner 30.11.2026): the PP OBS Dante devices are `strih-pp-obs` and `stream-pp-obs`; the SNV ones
`strih-snv-obs` and `stream-snv-obs` (the SNV line: every Dante device name carries -snv or -pp, dcontroller#169).

The program device's name is a box fact now: the ONE `*-obs` entry of STRIH_DANTE_DEVICES, read by the one
function `strih_dante_input_device`. Pinned here:
  * the four boxes' names, and everything rendered from them on the two PP boxes;
  * the SNV boxes' output, byte for byte against goldens: the origin/dev 70bba4894c render with only the device
    name changed to the SNV box name (the issue 1570 SNV line replaced "SNV byte-identical");
  * the loader: only `<role>-obs` or `<box name>-obs` (the box name = the fact file's name = STRIH_HOSTNAME),
    one at most, and no Dante device name (the intercom's too) in two boxes' facts;
  * no fallback: unreadable facts never give a name, a TOML, a manifest, or a deleted TOML;
  * verify, dtray and the E2E labels with the old and the new name.

Every bash run uses fixtures and fake commands only; nothing dials a box.
"""
import importlib.util
import json
import os
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent.parent
SCRIPTS = REPO / "scripts"
LIB = SCRIPTS / "lib"
BOXES = SCRIPTS / "strih-boxes"
FIX = REPO / "tests" / "fixtures" / "dante_names_1570"
NAMES = {"strih-snv": "strih-snv-obs", "stream-snv": "stream-snv-obs",
         "strih-pp": "strih-pp-obs", "stream-pp": "stream-pp-obs"}
LEAKY = ("STRIH_", "DTRAY_", "OBS_", "PROGRAM_AUDIO_", "RIG_", "STREAM_", "GH_TOKEN")
ROWS = "Program L\tfake-tx\tMIX L\nProgram R\tfake-tx\tMIX R"
GRADE = 'ok() { echo "OK|$*"; }; bad() { echo "BAD|$*"; }; note() { echo "NOTE|$*"; }\n'
VBAN_ROLLBACK = {"STRIH_DANTE_DEVICES": "strih-snv-intercom=4441:8801:4456",
                 "STRIH_PROGRAM_VBAN_STREAMS": "strih-obs", "STRIH_PROGRAM_VBAN_PORT": "6981",
                 "STRIH_PROGRAM_VBAN_RESERVE_MS": "30", "STRIH_DANTE_NETWORK_LATENCY_MS": "none",
                 "STRIH_DANTE_RECEIVE_BUFFER_MS": "none", "STRIH_DANTE_RX_STAMP_MARGIN_MS": "none",
                 "STRIH_DANTE_RX_WORK_MARGIN_MS": "none"}


def _env(extra=None):
    e = {k: v for k, v in os.environ.items() if not k.startswith(LEAKY)}
    e.update({k: str(v) for k, v in (extra or {}).items()})
    return e


def _bash(body, *args, env=None, libs=("strih-provision.sh",)):
    src = "".join('. "%s"\n' % (LIB / n) for n in libs)
    return subprocess.run(["bash", "-c", "set -euo pipefail\n%s%s" % (src, body), "harness", *map(str, args)],
                          capture_output=True, text=True, env=_env(env), cwd=str(REPO), timeout=60)


def _boxes(tmp_path, box=None, pairs=None, only=None):
    """A copy of the real fact files (ONLY these boxes), with BOX's facts replaced."""
    d = tmp_path / "boxes"
    d.mkdir(exist_ok=True)
    for f in BOXES.glob("*.env"):
        if only is None or f.stem in only:
            (d / f.name).write_text(f.read_text())
    if box:
        f = d / (box + ".env")
        lines = f.read_text().splitlines()
        for k, v in pairs.items():
            assert sum(x.startswith(k + "=") for x in lines) == 1, k
            lines = ["%s=%s" % (k, v) if x.startswith(k + "=") else x for x in lines]
        f.write_text("\n".join(lines) + "\n")
    return d


def _devices(box):
    line = [x for x in (BOXES / (box + ".env")).read_text().splitlines() if x.startswith("STRIH_DANTE_DEVICES=")]
    assert len(line) == 1
    return [d for d in line[0].split("=", 1)[1].split() if d != "none"]


# --- the names and what is rendered from them ---------------------------------------------------------------

@pytest.mark.parametrize("box", sorted(NAMES))
def test_the_name_of_each_box_comes_from_its_facts(box):
    r = _bash('strih_box_load "$1"\nstrih_dante_input_device\nstrih_dante_input_ports "$(strih_lx_dante_devices)"', box)
    assert r.returncode == 0, r.stderr
    assert r.stdout == NAMES[box] + "\n4440 8800 4455\n"


@pytest.mark.parametrize("box", ["strih-pp", "stream-pp"])
def test_the_pp_toml_and_seed_manifest_carry_the_new_name(box):
    r = _bash('strih_box_load "$1"\nstrih_dante_input_toml fake0.70 "4440 8800 4455" "$2"', box, ROWS)
    assert r.returncode == 0, r.stderr
    lines = r.stdout.splitlines()
    assert lines[1] == "" and lines[2] == 'name = "%s"' % NAMES[box], lines[:4]
    assert tomllib.loads(r.stdout)["name"] == NAMES[box]
    r = _bash('strih_box_load "$1"\nobs_box_seed_manifest_json', box, libs=("strih-provision.sh", "obs-box-role.sh"))
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout)["program_audio_dante"] == {"device": NAMES[box]}


def test_the_only_fact_that_differs_between_the_venues_devices_is_the_name():
    for role in ("strih", "stream"):
        snv, pp = ([d.split("=")[1] for d in _devices(role + v) if d.split("=")[0].endswith("-obs")]
                   for v in ("-snv", "-pp"))
        assert snv == pp == ["4440:8800:4455"], role


@pytest.mark.separate_layout  # issue 1569: the default set is strih-snv's cameras
@pytest.mark.parametrize("box", ["strih-snv", "stream-snv"])
def test_the_snv_output_is_byte_identical_to_its_golden(tmp_path, box):
    """The golden = the pre-1570 render with only the program device name renamed (`<role>-obs` -> `<box>-obs`)."""
    r = subprocess.run(["bash", str(FIX / "render.sh"), str(REPO), box, str(tmp_path)], capture_output=True,
                       text=True, env=_env(), cwd=str(REPO), timeout=120)
    assert r.returncode == 0, r.stdout + r.stderr
    assert r.stdout == (FIX / (box + ".golden")).read_text()


# --- the loader -----------------------------------------------------------------------------------------------

@pytest.mark.parametrize("box,names", [
    ("strih-pp", ["stream-pp-obs"]),        # another box's name
    ("strih-pp", ["strih-snv-obs"]),
    ("strih-pp", ["stream-obs"]),           # the other role
    ("strih-pp", ["pp-obs"]),
    ("strih-pp", ["strih-obs", "strih-pp-obs"]),   # both allowed names: still two
    ("strih-pp", ["strih-pp-obs", "extra-obs"]),
    ("stream-snv", ["strih-obs"]),
])
def test_the_loader_refuses_any_other_obs_device_by_name(tmp_path, box, names):
    devs = " ".join("%s=%d:%d:%d" % (n, 4440 + i, 8800 + i, 4455 + i) for i, n in enumerate(names))
    d = _boxes(tmp_path, box, {"STRIH_DANTE_DEVICES": devs}, only=[box])
    r = _bash('strih_box_load "$1"', box, env={"STRIH_BOXES_DIR": d})
    role = box.split("-")[0]
    assert r.returncode != 0
    assert "must be the one '*-obs' device, named %s-obs or %s-obs" % (role, box) in r.stderr, r.stderr
    assert all(n in r.stderr for n in names), r.stderr


def test_an_extra_obs_device_is_refused_on_a_vban_program_box_too(tmp_path):
    """Before: a `*-obs` device the loader did not recognise read as 'no program device'."""
    d = _boxes(tmp_path, "strih-snv", dict(VBAN_ROLLBACK, STRIH_DANTE_DEVICES="stream-pp-obs=4440:8800:4455"),
               only=["strih-snv"])
    r = _bash("strih_box_load strih-snv", env={"STRIH_BOXES_DIR": d})
    assert r.returncode != 0 and "named strih-obs or strih-snv-obs" in r.stderr, r.stderr


@pytest.mark.parametrize("box,name", [("strih-snv", "strih-snv-obs"), ("strih-pp", "strih-obs"),
                                      ("stream-pp", "stream-pp-obs"), ("strih-snv", "strih-obs"),
                                      ("stream-snv", "stream-obs")])
def test_both_allowed_names_work_in_every_rule(tmp_path, box, name):
    """Both forms are the program source: the Dante terms are required and the VBAN program is refused."""
    d = _boxes(tmp_path, box, {"STRIH_DANTE_DEVICES": name + "=4440:8800:4455"}, only=[box])
    r = _bash('strih_box_load "$1"\nstrih_program_dante_declared\nstrih_dante_input_device\n'
              'strih_dante_input_ports "$(strih_lx_dante_devices)"', box, env={"STRIH_BOXES_DIR": d})
    assert r.returncode == 0 and r.stdout == name + "\n4440 8800 4455\n", r.stderr
    for pairs, why in ((dict(STRIH_PROGRAM_VBAN_STREAMS="x", STRIH_PROGRAM_VBAN_PORT="6981",
                             STRIH_PROGRAM_VBAN_RESERVE_MS="30"), "a %s Dante device" % name),
                       (dict(STRIH_DANTE_RECEIVE_BUFFER_MS="none"), "must be explicit for the program device")):
        d = _boxes(tmp_path, box, dict(pairs, STRIH_DANTE_DEVICES=name + "=4440:8800:4455"), only=[box])
        r = _bash('strih_box_load "$1"', box, env={"STRIH_BOXES_DIR": d})
        assert r.returncode != 0 and why in r.stderr, r.stderr


def test_no_dante_device_name_is_in_two_boxes_facts():
    seen = {}
    for f in sorted(BOXES.glob("*.env")):
        for dev in _devices(f.stem):
            seen.setdefault(dev.split("=")[0], []).append(f.stem)
    assert {n: b for n, b in seen.items() if len(b) > 1} == {}
    assert seen == {"strih-snv-obs": ["strih-snv"], "strih-snv-intercom": ["strih-snv"],
                    "strih-snv-vswitcher": ["strih-snv"],
                    "strih-pp-obs": ["strih-pp"], "strih-pp-intercom": ["strih-pp"],
                    "strih-pp-vswitcher": ["strih-pp"],   # issue 1711
                    "stream-snv-obs": ["stream-snv"], "stream-pp-obs": ["stream-pp"]}
    # issue 1570, SNV line (owner rule via dcontroller#169): every Dante device name carries its venue
    assert all(n.split("-")[1] in ("snv", "pp") for n in seen), seen


@pytest.mark.parametrize("devices,dup", [
    ("strih-pp-intercom=4442:8802:4457 strih-obs=4440:8800:4455", "strih-obs"),
    ("strih-snv-intercom=4442:8802:4457 strih-pp-obs=4440:8800:4455", "strih-snv-intercom"),
])
def test_the_loader_refuses_a_name_another_boxs_facts_use(tmp_path, devices, dup):
    d = _boxes(tmp_path, "strih-pp", {"STRIH_DANTE_DEVICES": devices})
    # strih-snv as it stood on 30.11.2026, the role name `strih-obs` (still an allowed name, issue 1570)
    snv = d / "strih-snv.env"
    lines = snv.read_text().splitlines()
    assert sum(x.startswith("STRIH_DANTE_DEVICES=") for x in lines) == 1
    snv.write_text("\n".join("STRIH_DANTE_DEVICES=strih-snv-intercom=4441:8801:4456 strih-obs=4440:8800:4455"
                             if x.startswith("STRIH_DANTE_DEVICES=") else x for x in lines) + "\n")
    for box, other in (("strih-pp", "strih-snv"), ("strih-snv", "strih-pp")):
        r = _bash('strih_box_load "$1"', box, env={"STRIH_BOXES_DIR": d})
        assert r.returncode != 0
        assert "the Dante device name '%s' is also in %s's facts" % (dup, other) in r.stderr, r.stderr
    r = _bash("strih_box_load stream-pp", env={"STRIH_BOXES_DIR": d})
    assert r.returncode == 0, "a collision between two other boxes does not stop this one: " + r.stderr


def test_the_loader_refuses_when_another_fact_file_cannot_be_read(tmp_path):
    d = _boxes(tmp_path)
    (d / "gone.env").symlink_to(tmp_path / "nowhere")      # not a file: not a known box
    assert _bash("strih_box_load strih-pp", env={"STRIH_BOXES_DIR": d}).returncode == 0
    locked = d / "stream-snv.env"
    locked.chmod(0)
    if os.access(locked, os.R_OK):
        locked.chmod(0o644)
        raise AssertionError("this test needs an unprivileged user")
    r = _bash("strih_box_load strih-pp", env={"STRIH_BOXES_DIR": d})
    locked.chmod(0o644)
    assert r.returncode != 0 and "cannot read" in r.stderr and "stream-snv.env" in r.stderr, r.stderr


# --- no fallback --------------------------------------------------------------------------------------------

FAILED = 'strih_box_load no-such-box 2>/dev/null || true\n'


@pytest.mark.parametrize("call", ["strih_dante_input_device",
                                  'strih_dante_input_toml fake0.70 "4440 8800 4455" "$1"',
                                  'strih_dante_input_ports "strih-obs=4440:8800:4455"'])
def test_unreadable_facts_never_give_a_name(call):
    r = _bash(FAILED + call, ROWS)
    assert r.returncode != 0 and r.stdout == "", r.stdout
    assert "dante-input: the box facts cannot be read" in r.stderr, r.stderr


def test_without_the_fact_loader_there_is_no_name():
    r = _bash("strih_dante_input_device", libs=("strih-dante-input.sh",))
    assert r.returncode != 0 and r.stdout == "" and "the box facts cannot be read" in r.stderr, r.stderr


@pytest.mark.parametrize("devices,n", [("none", 0), ("x-intercom=4441:8801:4456", 0),
                                       ("strih-obs=4440:8800:4455 strih-pp-obs=4441:8801:4456", 2)])
def test_the_function_needs_exactly_one_obs_device(devices, n):
    r = _bash('strih_lx_dante_devices() { printf "%s" "$D"; }\nstrih_dante_input_device', env={"D": devices})
    assert r.returncode != 0 and r.stdout == ""
    assert "%d '*-obs' devices" % n in r.stderr and "exactly one" in r.stderr, r.stderr


def test_unreadable_facts_never_remove_the_toml(tmp_path):
    dest = tmp_path / "dante-input.toml"
    head = _bash('printf "%s\\n" "$STRIH_DANTE_INPUT_HEADER"').stdout
    dest.write_text(head + 'name = "strih-pp-obs"\n')
    r = _bash('strih_dante_cpu_leftovers_remove() { :; }\nstrih_dante_ptp_port_remove() { echo PORT-REMOVED; }\n'
              + FAILED + 'strih_dante_input_install "$(id -un)" "$1"', tmp_path, env={"STRIH_DANTE_INPUT_TOML": dest})
    assert r.returncode != 0 and "PORT-REMOVED" not in r.stdout, r.stdout
    assert dest.read_text().startswith(head) and "facts cannot be read" in r.stderr, r.stderr


def test_a_failed_name_read_never_prints_a_half_manifest():
    for box, fn in (("strih-pp", "strih_lx_seed_manifest_json"), ("stream-pp", "obs_box_stream_seed_manifest_json")):
        r = _bash('strih_box_load "$1"\nstrih_dante_input_device() { return 1; }\n'
                  'if out="$("$2")"; then echo "RC0 $out"; else echo FAILED; fi', box, fn,
                  libs=("strih-provision.sh", "obs-box-role.sh"))
        assert r.returncode == 0 and r.stdout == "FAILED\n", (box, r.stdout, r.stderr)


def test_a_failed_name_read_is_unknown_for_the_pipewire_decision():
    r = _bash('strih_box_load strih-pp\nstrih_dante_input_device() { return 1; }\n'
              'rc=0; strih_pipewire_purge_why || rc=$?; echo "rc=$rc"', libs=("strih-provision.sh", "strih-pipewire-purge.sh"))
    assert r.returncode == 0 and r.stdout.startswith("unknown|") and r.stdout.endswith("rc=2\n"), r.stdout + r.stderr


# --- a box with no program device: as before ------------------------------------------------------------------

def test_a_box_without_a_program_device_behaves_as_before(tmp_path):
    d = _boxes(tmp_path, "strih-snv", VBAN_ROLLBACK)
    env = {"STRIH_BOXES_DIR": d, "STRIH_DANTE_INPUT_TOML": tmp_path / "t.toml"}
    body = ('strih_dante_cpu_leftovers_remove() { :; }\nstrih_dante_ptp_port_remove() { :; }\n'
            'strih_box_load strih-snv\n')
    r = _bash(body + 'if strih_program_dante_declared; then echo YES; else echo NO; fi\n'
              'strih_dante_input_ports "$(strih_lx_dante_devices)" strih-obs || echo NO-PORTS\n'
              'strih_dante_input_install "$(id -un)" "$1"', tmp_path, env=env)
    assert r.returncode == 0 and r.stderr == "", r.stderr
    assert r.stdout == ("NO\nNO-PORTS\n  dante-input: no strih-obs Dante device on this box (STRIH_DANTE_DEVICES) -- "
                        "no %s\n" % (tmp_path / "t.toml"))
    (tmp_path / "t.toml").write_text("# the operator's\n")
    r = _bash(body + 'strih_dante_input_install "$(id -un)" "$1"', tmp_path, env=env)
    assert r.returncode == 0 and "declare no strih-obs Dante device -- not ours, left alone" in r.stderr, r.stderr
    r = _bash(body + "strih_dante_input_device", env=env)
    assert r.returncode != 0 and r.stdout == "" and "exactly one" in r.stderr, r.stderr


# --- verify, dtray and the E2E with both names ------------------------------------------------------------------

@pytest.mark.parametrize("box,old", [("strih-pp", "strih-obs"), ("stream-pp", "stream-obs")])
def test_verify_fails_the_old_name_on_pp_and_passes_the_new_one(tmp_path, box, old):
    toml = tmp_path / "t.toml"
    kind = tmp_path / "kind"
    kind.write_text("dante_input")
    ch = tmp_path / "ch"
    ch.write_text("channel_verdict=ok\nchannel_detail=x\n")
    for name, row in ((old, "BAD"), (NAMES[box], "OK")):
        toml.write_text('name = "%s"\n[[subscribe]]\n' % name)
        r = _bash(GRADE + 'strih_box_load "$1"\nstrih_dante_input_grade scn 127.0.0.1 ""', box,
                  env={"STRIH_DANTE_INPUT_TOML": toml, "STRIH_DANTE_INPUT_KIND_FILE": kind,
                       "STRIH_PROGRAM_VBAN_CHANNELS_FILE": ch, "STRIH_DANTE_RX_PIN_ROOT": tmp_path / "root"})
        assert r.returncode == 0, r.stderr
        first = r.stdout.splitlines()[0]
        assert first.startswith(row + "|(program-dante) ") and NAMES[box] + " device" in first, r.stdout


def test_verify_names_unreadable_facts_and_goes_on(tmp_path):
    ch = tmp_path / "ch"
    ch.write_text("channel_verdict=ok\nchannel_detail=x\n")
    r = _bash(GRADE + FAILED + 'strih_dante_input_grade scn 127.0.0.1 ""',
              env={"STRIH_DANTE_INPUT_TOML": tmp_path / "t", "STRIH_PROGRAM_VBAN_CHANNELS_FILE": ch,
                   "STRIH_DANTE_INPUT_KIND_FILE": tmp_path / "k", "STRIH_DANTE_RX_PIN_ROOT": tmp_path / "root"})
    assert r.returncode == 0, r.stderr
    assert r.stdout.startswith("BAD|(program-dante) the box facts give no program device name"), r.stdout
    assert "no readable OBS log" in r.stdout, r.stdout


def test_dtray_wants_the_new_marker_and_its_check_fails_the_old_device(tmp_path):
    devices, record, dtray = tmp_path / "devices", tmp_path / "record", tmp_path / "dtray"
    env = {"DTRAY_DEVICES_DIR": devices, "DTRAY_DEVICES_RECORD": record, "DTRAY_BIN": dtray}
    libs = ("strih-provision.sh", "dtray.sh")
    devices.mkdir()
    for n in ("strih-pp-intercom", "strih-obs"):
        (devices / (n + ".device")).touch()
    record.write_text("strih-pp-intercom\nstrih-obs\n")
    dtray.write_text('#!/bin/bash\nfor d in strih-pp-intercom $SHOWN; do echo "$d: clock media ready"; done\n')
    dtray.chmod(0o755)
    row = "strih_box_load strih-pp\ndtray_devices_row"
    r = _bash(row, env=dict(env, SHOWN="strih-obs"), libs=libs)
    assert r.stdout.startswith("FAIL|(dtray-devices) device markers"), r.stdout + r.stderr
    assert "missing [ strih-pp-vswitcher ]" in r.stdout and "stale of ours [ strih-obs ]" in r.stdout, r.stdout
    r = _bash("strih_box_load strih-pp\ndtray_devices_apply", env=env, libs=libs)
    assert r.returncode == 0, r.stderr
    assert sorted(p.name for p in devices.iterdir()) == ["strih-pp-intercom.device", "strih-pp-vswitcher.device"]
    r = _bash(row, env=dict(env, SHOWN="strih-obs"), libs=libs)
    assert r.stdout.startswith("FAIL|") and "strih-pp-vswitcher(not listed)" in r.stdout, r.stdout
    r = _bash(row, env=dict(env, SHOWN="strih-pp-vswitcher"), libs=libs)
    assert r.stdout.startswith("OK|") and "strih-pp-vswitcher" in r.stdout, r.stdout


@pytest.mark.parametrize("box", ["strih-pp", "stream-pp"])
def test_the_e2e_labels_and_json_carry_the_pp_name(tmp_path, box):
    """The same render as the SNV goldens: the marks, the gate's lines and the folded block."""
    r = subprocess.run(["bash", str(FIX / "render.sh"), str(REPO), box, str(tmp_path)], capture_output=True,
                       text=True, env=_env(), cwd=str(REPO), timeout=120)
    assert r.returncode == 0, r.stdout + r.stderr
    role, new = box.split("-")[0], NAMES[box]
    e2e = r.stdout.split("=== e2e ===\n")[1]
    assert "('%s_dante', '%s', 'PASS')" % (role, new) in e2e
    assert "%s Dante program input '%s': PASS" % (role, new) in e2e
    old = role + "-obs"
    assert old not in e2e.replace(new, ""), e2e
    if role == "strih":
        assert "(Dante strih-pp-obs)" in e2e and "('strih_dante', 'strih-pp-obs', 'UNKNOWN')" in e2e
    for part in ("seed-manifest", "dante-input-toml", "dtray", "purge"):
        text = r.stdout.split("=== %s ===\n" % part)[1].split("=== ")[0]
        assert old not in text.replace(new, ""), (part, text)


def test_a_strih_whose_facts_do_not_load_is_unknown_in_the_e2e_never_skipped(tmp_path):
    d = _boxes(tmp_path, "strih-pp", {"STRIH_DANTE_DEVICES": "other-obs=4440:8800:4455"})
    block = tmp_path / "block.json"
    block.write_text('{"verdict": "PASS", "pass": true, "failures": [], "unknown_reasons": []}')
    r = _bash('STRIH="$(obs_fleet_host strih-pp)"\n_program_audio_continuity_strih_gate "$1" "$2"', tmp_path, block,
              libs=("program-audio-continuity.sh",), env={"STRIH_BOXES_DIR": d})
    assert r.returncode == 0, r.stderr
    b = json.loads(block.read_text())
    assert b["verdict"] == "UNKNOWN" and b["pass"] is False, b
    assert any("box facts" in x and "strih-pp" in x for x in b["unknown_reasons"]), b
    assert b["strih_dante"]["device"] == "unknown"


def test_the_report_never_invents_a_device_name():
    spec = importlib.util.spec_from_file_location("e2e_report_youtube_1570", SCRIPTS / "e2e_report_youtube.py")
    rep = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = rep
    spec.loader.exec_module(rep)
    for block, label in (({"device": "stream-pp-obs"}, "stream-pp-obs"), ({"verdict": "PASS"}, "?")):
        pa = {"verdict": "PASS", "pass": True, "stream_dante": block}
        assert "dante_input (%s) PASS" % label in rep.points_markdown({"program_audio_continuity": pa})


def test_a_glob_in_another_boxs_raw_value_never_reads_as_a_name(tmp_path):
    """Review round 1: the cross-box check reads the other fact files raw; a `*` there is no device name."""
    d = _boxes(tmp_path, only=["strih-pp", "stream-pp"])
    (d / "odd.env").write_text("STRIH_DANTE_DEVICES=*\n")
    cwd = tmp_path / "cwd"
    cwd.mkdir()
    (cwd / "strih-pp-obs=4440:8800:4455").touch()   # what the `*` would expand to, unquoted
    r = subprocess.run(["bash", "-c", 'set -euo pipefail\n. "%s"\nstrih_box_load strih-pp' % (LIB / "strih-provision.sh")],
                       capture_output=True, text=True, env=_env({"STRIH_BOXES_DIR": d}), cwd=str(cwd), timeout=60)
    assert r.returncode == 0 and "also in odd's facts" not in r.stderr, r.stderr


def test_the_cross_box_check_splits_on_whitespace_whatever_the_callers_ifs(tmp_path):
    d = _boxes(tmp_path, "stream-pp", {"STRIH_DANTE_DEVICES": "strih-pp-obs=4440:8800:4455"})
    r = _bash("IFS=$'\\n'\nrc=0; _strih_box_dante_names_unique strih-pp "
              "'strih-pp-intercom=4442:8802:4457 strih-pp-obs=4440:8800:4455' || rc=$?\necho rc=$rc",
              env={"STRIH_BOXES_DIR": d})
    assert r.stdout.strip() == "rc=1", r.stdout + r.stderr
    assert "the Dante device name 'strih-pp-obs' is also in stream-pp's facts" in r.stderr, r.stderr


def test_dtray_splits_the_devices_on_whitespace_whatever_the_callers_ifs():
    r = _bash("IFS=$'\\n'\ndtray_expected_devices", env={"DTRAY_DANTE_DEVICES": "strih-pp-intercom=4442:8802:4457 strih-pp-obs=4440:8800:4455"},
              libs=("dtray.sh",))
    assert r.returncode == 0 and r.stdout == "strih-pp-intercom\nstrih-pp-obs\n", r.stdout + r.stderr
