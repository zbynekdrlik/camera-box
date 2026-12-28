"""Issue 1569 -- the stream program audio's OBS sync offset is a BOX FACT, seeded at each OBS start and graded.

WHY (6.12.2026): stream-pp's JPEG XS program pin went 3 -> 100 ms (a resend reserve), and the program audio
`Zvuk z mixu` moved 180 -> 277 ms with it so the stream A/V stayed where it was. That 277 lived only in the
running OBS (the saved collection still read 180), so an OBS crash would have put the A/V 97 ms off. Now:

  * STRIH_PROGRAM_AUDIO_SYNC_MS (scripts/strih-boxes/*.env): stream-pp 277, stream-snv 147 (issue 1553: 123 - 10 ms,
    + 34 for the strih camera pin's added frame), strih-snv 34 (its own program audio follows its cameras' 36 -> 70
    pin, owner 9.12.2026 comment 7553152348), strih-pp none;
    the loader refuses anything but none / an integer -950..20000, and none on the stream role;
  * the stream seed manifest carries "program_audio_sync_ms"; strih_scenes.py --bootstrap sets it on the
    program-audio input (program_audio_vban.ensure_audio_sync_offset) (update-only, read back) and names it in the seed line;
  * verify-strih's (audio-sync) row reads the running OBS (program_audio_vban.py --sync-offset) against the fact.

Tier-0: pytest + bash only.
"""
import importlib.util
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from rig_layout_tree_1569 import committed_layout

REPO = Path(__file__).resolve().parent.parent.parent
SCRIPTS = REPO / "scripts"
FACTS = SCRIPTS / "lib" / "strih-box-facts.sh"
PROVISION = SCRIPTS / "lib" / "strih-provision.sh"
ROLE = SCRIPTS / "lib" / "obs-box-role.sh"
BOXES = SCRIPTS / "strih-boxes"
# issue 1553 (owner 9.12.2026, comment 7553152348): the PP offsets follow the rig layout. In `separate` strih-pp
# carries its cameras at pin 70, so strih-pp delays its own program audio by the added frame (34) and stream-pp
# moves 340 -> 374 (issue 1553, 16.12.2026: the 70 ms resend reserve, +63); in `joint` strih-pp has no camera, so neither changes (scripts/rig_layout.py writes both).
PP_SYNC = "364" if committed_layout() == "separate" else "330"   # issue 1553 (18.12.2026): - 10 ms, the dsg resend reserve
STRIH_PP_SYNC = "34" if committed_layout() == "separate" else "none"
LEAKY = ("STRIH_LX_IP", "STRIH_LX_HOST", "STRIH_BOXES_DIR", "OBS_FLEET", "OBS_BOX_AUDIO_SYNC_READER",
         "OBS_BOX_AUDIO_SYNC_MANIFEST", "OBS_WS_HOST")


def _load(name):
    spec = importlib.util.spec_from_file_location(name + "_1569", SCRIPTS / (name + ".py"))
    m = importlib.util.module_from_spec(spec)
    sys.path.insert(0, str(SCRIPTS))
    spec.loader.exec_module(m)
    return m


def _scenes():
    return _load("strih_scenes")


def _pav():
    return _load("program_audio_vban")


def _bash(body, *args, env=None):
    harness = "set -euo pipefail\n" + "".join('. "%s"\n' % s for s in (FACTS, PROVISION, ROLE)) + body
    e = {k: v for k, v in os.environ.items() if k not in LEAKY}
    if env:
        e.update(env)
    return subprocess.run(["bash", "-c", harness, "harness", *args], capture_output=True, text=True, env=e,
                          cwd=str(REPO), timeout=60)


def _boxes_with(tmp_path, box, value):
    d = tmp_path / "boxes"
    shutil.copytree(BOXES, d)
    p = d / ("%s.env" % box)
    lines = p.read_text().splitlines(keepends=True)
    out = [("STRIH_PROGRAM_AUDIO_SYNC_MS=%s\n" % value) if ln.startswith("STRIH_PROGRAM_AUDIO_SYNC_MS=") else ln
           for ln in lines]
    assert out != lines or value in (PP_SYNC, "147", "34", STRIH_PP_SYNC)
    p.write_text("".join(out))
    return d


# --- the fact --------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("box,want", [("stream-pp", PP_SYNC), ("stream-snv", "147"), ("strih-pp", STRIH_PP_SYNC),
                                      ("strih-snv", "34")])
def test_the_committed_facts(box, want):
    r = _bash('strih_box_load "$1" >/dev/null; strih_lx_program_audio_sync_ms', box)
    assert r.returncode == 0, r.stderr
    assert r.stdout == want


@pytest.mark.parametrize("value", ["-950", "0", "20000", "-1"])
def test_the_loader_takes_an_obs_range_integer(tmp_path, value):
    d = _boxes_with(tmp_path, "stream-pp", value)
    r = _bash('strih_box_load stream-pp >/dev/null; strih_lx_program_audio_sync_ms', env={"STRIH_BOXES_DIR": str(d)})
    assert r.returncode == 0, r.stderr
    assert r.stdout == value


@pytest.mark.parametrize("value", ["-951", "20001", "277.5", "0277", "+277", "abc", "", "２７７", "-0x1"])
def test_the_loader_refuses_anything_else(tmp_path, value):
    d = _boxes_with(tmp_path, "stream-pp", value)
    r = _bash('strih_box_load stream-pp >/dev/null', env={"STRIH_BOXES_DIR": str(d), "LC_ALL": "C.UTF-8"})
    assert r.returncode != 0
    assert "STRIH_PROGRAM_AUDIO_SYNC_MS" in r.stderr


def test_the_stream_role_must_declare_it(tmp_path):
    d = _boxes_with(tmp_path, "stream-snv", "none")
    r = _bash('strih_box_load stream-snv >/dev/null', env={"STRIH_BOXES_DIR": str(d)})
    assert r.returncode != 0
    assert "on the stream role, not none" in r.stderr


def test_the_strih_role_may_declare_an_offset(tmp_path):
    d = _boxes_with(tmp_path, "strih-pp", "40")
    r = _bash('strih_box_load strih-pp >/dev/null; strih_lx_program_audio_sync_ms', env={"STRIH_BOXES_DIR": str(d)})
    assert r.returncode == 0, r.stderr
    assert r.stdout == "40"


# --- the manifest + the seeder -----------------------------------------------------------------------------------------

def test_the_stream_manifest_carries_the_offset():
    m = _scenes()
    r = _bash('strih_box_load stream-pp >/dev/null; obs_box_stream_seed_manifest_json')
    assert r.returncode == 0, r.stderr
    assert m.parse_program_audio_sync_ms(r.stdout) == int(PP_SYNC)
    assert m.parse_program_audio_input(r.stdout) == "Zvuk z mixu"


@pytest.mark.parametrize("text,want", [('{"program_audio_sync_ms": 277}', 277), ('{"program_audio_sync_ms": -40}', -40),
                                       ('{}', None), ('{"program_audio_sync_ms": true}', None),
                                       ('{"program_audio_sync_ms": "277"}', None), ('{"program_audio_sync_ms": 2.5}', None),
                                       ('not json', None), ('[277]', None)])
def test_parse_program_audio_sync_ms(text, want):
    assert _pav().parse_program_audio_sync_ms(text) == want


class _FakeObs:
    """A WS fake holding one input's sync offset; `refuse` makes SetInputAudioSyncOffset a no-op."""

    def __init__(self, offset, name="Zvuk z mixu", refuse=False):
        self.offset, self.name, self.refuse, self.calls = offset, name, refuse, []

    def req(self, req_type, data=None, ignore_err=False):
        self.calls.append((req_type, dict(data or {})))
        if req_type == "GetInputList":
            return {"inputs": [{"inputName": self.name, "inputKind": "dante_input"}]}
        if req_type == "GetInputAudioSyncOffset":
            return {"inputAudioSyncOffset": self.offset} if self.offset is not None else {}
        if req_type == "SetInputAudioSyncOffset" and not self.refuse:
            self.offset = data["inputAudioSyncOffset"]
        return {}


def _sets(obs):
    return [d for t, d in obs.calls if t == "SetInputAudioSyncOffset"]


def test_the_seeder_sets_a_differing_offset_and_reads_it_back():
    obs = _FakeObs(180)
    assert _pav().ensure_audio_sync_offset(obs, "Zvuk z mixu", 277) == "sync 277 ms (was 180)"
    assert _sets(obs) == [{"inputName": "Zvuk z mixu", "inputAudioSyncOffset": 277}]
    assert obs.offset == 277


def test_the_seeder_leaves_a_matching_offset_untouched():
    obs = _FakeObs(277)
    assert _pav().ensure_audio_sync_offset(obs, "Zvuk z mixu", 277) == "sync 277 ms"
    assert _sets(obs) == []


def test_the_seeder_names_a_refused_write():
    obs = _FakeObs(180, refuse=True)
    st = _pav().ensure_audio_sync_offset(obs, "Zvuk z mixu", 277)
    assert st == "sync still 180 ms, wanted 277 (SetInputAudioSyncOffset refused)"


def test_the_seeder_never_writes_an_unreadable_offset():
    obs = _FakeObs(None)
    assert _pav().ensure_audio_sync_offset(obs, "Zvuk z mixu", 277) == "sync unreadable"
    assert _sets(obs) == []


@pytest.mark.parametrize("offset,name,want", [(277, "Zvuk z mixu", "277"), (-40, "Zvuk z mixu", "-40"),
                                              (277, "other", "absent"), (None, "Zvuk z mixu", "unreadable")])
def test_the_reader(offset, name, want):
    assert _pav().audio_sync_offset_of(_FakeObs(offset, name=name), "Zvuk z mixu") == want


def test_bootstrap_wires_the_offset_only_when_the_manifest_declares_it():
    src = (SCRIPTS / "strih_scenes.py").read_text()
    assert src.count("audio_sync_ms=parse_program_audio_sync_ms(manifest_text)") == 1
    body = src.split("def bootstrap(", 1)[1].split("\ndef ", 1)[0]
    assert "if audio_sync_ms is not None:" in body
    assert "ensure_audio_sync_offset(obs, audio_name, audio_sync_ms)" in body


# --- the verify row ------------------------------------------------------------------------------------------------------

FAKE_READER = r'''
import os, sys
assert "--sync-offset" in sys.argv
mode = os.environ["FAKE_MODE"]
if mode == "unreachable":
    print("unreachable: ConnectionRefusedError: [Errno 111] Connection refused")
    sys.exit(2)
if mode == "crash":
    sys.stderr.write("Traceback: boom\n")
    sys.exit(1)
sys.stderr.write("DeprecationWarning: a library line first\n")
print(mode)
'''


def _grade(tmp_path, mode, box="stream-pp", boxes=None):
    fake = tmp_path / "fake_reader.py"
    fake.write_text(FAKE_READER)
    body = ('ok() { echo "OK|$*"; }; bad() { echo "FAIL|$*"; }; note() { echo "NOTE|$*"; }\n'
            'strih_box_load "$1" >/dev/null; obs_box_stream_audio_sync_grade "$2"')
    r = _bash(body, box, str(SCRIPTS), env={"OBS_BOX_AUDIO_SYNC_READER": str(fake), "FAKE_MODE": mode,
                                           "OBS_BOX_AUDIO_SYNC_MANIFEST": str(tmp_path / "seed.json"),
                                           "OBS_RIG_BIN": os.environ.get("OBS_RIG_BIN", "/nonexistent"),
                                           **({"STRIH_BOXES_DIR": str(boxes)} if boxes else {})})
    assert r.returncode == 0, r.stderr
    lines = r.stdout.splitlines()
    assert len(lines) == 1, lines
    return lines[0].split("|", 1)


def test_the_row_passes_the_fact_value(tmp_path):
    st, text = _grade(tmp_path, PP_SYNC)
    assert st == "OK", text
    assert f"(audio-sync) Zvuk z mixu sync offset {PP_SYNC} ms" in text


def test_the_row_fails_a_drifted_offset(tmp_path):
    st, text = _grade(tmp_path, "180")
    assert st == "FAIL"
    assert f"reads 180 ms, the box fact says {PP_SYNC} ms" in text


def test_the_row_notes_an_obs_that_does_not_answer(tmp_path):
    st, text = _grade(tmp_path, "unreachable")
    assert st == "NOTE"
    assert "graded while OBS runs" in text


@pytest.mark.parametrize("mode,needle", [("absent", "absent from the OBS collection"), ("crash", "reader failed (rc 1")])
def test_the_row_fails_a_missing_input_or_a_reader_failure(tmp_path, mode, needle):
    st, text = _grade(tmp_path, mode)
    assert st == "FAIL"
    assert needle in text


def test_the_row_is_a_note_on_a_box_without_the_fact(tmp_path):
    st, text = _grade(tmp_path, "34", box="strih-pp", boxes=_boxes_with(tmp_path, "strih-pp", "none"))
    assert st == "NOTE"
    assert "declares no STRIH_PROGRAM_AUDIO_SYNC_MS" in text


def test_verify_runs_the_row_on_both_roles():
    # issue 1553 (comment 7553152348): the strih's own program audio carries an offset too, so the row runs on
    # the strih branch (obs_box_strih_profile_grade) AND the stream branch of the same item.
    text = (SCRIPTS / "verify-strih.sh").read_text()
    lines = [ln for ln in text.splitlines() if 'obs_box_stream_audio_sync_grade "$HERE"' in ln]
    assert len(lines) == 2, lines
    strih, stream = lines
    assert "obs_box_strih_profile_grade" in strih and not strih.startswith("else "), strih
    assert stream.startswith("else obs_box_stream_encoder_grade"), stream
    # both inside the same `if WHY="$(obs_box_step_applies 3-nvenc)"` item, the strih branch first
    i = text.index('if WHY="$(obs_box_step_applies 3-nvenc)"')
    assert i < text.index(strih) < text.index(stream)


def test_the_strih_manifest_never_names_the_offset():
    r = _bash('strih_box_load strih-pp >/dev/null; obs_box_stream_seed_manifest_json')
    assert "program_audio_sync_ms" not in r.stdout


def test_strih_scenes_re_exports_the_seeder_pieces():
    m = _scenes()
    obs = _FakeObs(180)
    assert m.ensure_audio_sync_offset(obs, "Zvuk z mixu", 277) == "sync 277 ms (was 180)"
    assert m.parse_program_audio_sync_ms('{"program_audio_sync_ms": 5}') == 5


def test_the_reader_cli_is_unreachable_rc2_without_obs(tmp_path):
    man = tmp_path / "seed.json"
    man.write_text('{"program_audio_input": "x"}')
    r = subprocess.run([sys.executable, str(SCRIPTS / "program_audio_vban.py"), "--sync-offset", "--host", "192.0.2.1",
                        "--port", "4455", "--manifest", str(man)], capture_output=True, text=True, timeout=60)
    assert r.returncode == 2, r.stdout + r.stderr
    assert r.stdout.startswith("unreachable: ")


# --- issue 1553 (owner 9.12.2026, comment 7553152348): the strih's own program audio --------------------------------

def _strih_manifest(box, env=None):
    r = _bash('strih_box_load "$1" >/dev/null; strih_lx_seed_manifest_json', box, env=env)
    return r


def test_the_strih_snv_manifest_delays_its_program_audio_by_the_added_camera_frame():
    import json
    r = _strih_manifest("strih-snv")
    assert r.returncode == 0, r.stderr
    d = json.loads(r.stdout)
    assert d["program_audio_input"] == "ASIO zvuk" and d["program_audio_sync_ms"] == 34, d
    assert _pav().parse_program_audio_sync_ms(r.stdout) == 34


def test_a_strih_without_the_fact_never_names_the_offset(tmp_path):
    r = _strih_manifest("strih-pp", env={"STRIH_BOXES_DIR": str(_boxes_with(tmp_path, "strih-pp", "none"))})
    assert r.returncode == 0, r.stderr
    assert "program_audio_sync_ms" not in r.stdout


def _hub_fed_strih_pp(tmp_path, sync):
    """strih-pp as a hub-fed strih: no Dante program device and no program-audio input (the loader's own rules
    for that shape), with STRIH_PROGRAM_AUDIO_SYNC_MS = SYNC."""
    d = _boxes_with(tmp_path, "strih-pp", sync)
    p = d / "strih-pp.env"
    t = p.read_text()
    for old, new in (("STRIH_DANTE_DEVICES=strih-pp-intercom=4442:8802:4457 strih-pp-obs=4440:8800:4455 strih-pp-vswitcher=4443:8803:4458\n",
                      "STRIH_DANTE_DEVICES=strih-pp-intercom=4442:8802:4457\n"),
                     ("STRIH_PROGRAM_AUDIO_INPUT=ASIO zvuk\n", "STRIH_PROGRAM_AUDIO_INPUT=none\n"),
                     ("STRIH_DANTE_RX_STAMP_MARGIN_MS=10\n", "STRIH_DANTE_RX_STAMP_MARGIN_MS=none\n"),
                     ("STRIH_DANTE_NETWORK_LATENCY_MS=1\n", "STRIH_DANTE_NETWORK_LATENCY_MS=none\n"),
                     ("STRIH_DANTE_RECEIVE_BUFFER_MS=12.041666\n", "STRIH_DANTE_RECEIVE_BUFFER_MS=none\n"),
                     # issue 1553 (18.12.2026): strih-pp asks dsg again; no program device = no resend link
                     ("STRIH_DANTE_RESEND_FROM=soundgrid-pp\n", "STRIH_DANTE_RESEND_FROM=none\n")):
        assert t.count(old) == 1, old
        t = t.replace(old, new)
    p.write_text(t)
    return d


def test_a_strih_with_no_program_audio_input_refuses_an_offset(tmp_path):
    # an offset with no program-audio input to land on is refused by the loader, by name, never dropped silently
    ok = _bash('strih_box_load strih-pp', env={"STRIH_BOXES_DIR": str(_hub_fed_strih_pp(tmp_path / "a", "none"))})
    assert ok.returncode == 0, ok.stderr   # the fixture itself is a valid hub-fed strih
    r = _bash('strih_box_load strih-pp', env={"STRIH_BOXES_DIR": str(_hub_fed_strih_pp(tmp_path / "b", "34"))})
    assert r.returncode != 0 and "STRIH_PROGRAM_AUDIO_SYNC_MS '34'" in r.stderr and "no program-audio input" in r.stderr, r.stderr


def test_the_row_grades_against_the_value_saved_through_obs_rig(tmp_path, monkeypatch):
    """issue 1644: dcontroller set another offset (obs-rig's /api/config); the launch seeding keeps it."""
    (tmp_path / "seed.json").write_text('{"program_audio_sync_ms": %s}' % PP_SYNC)
    rig = tmp_path / "obs-rig"
    rig.write_text("#!/bin/sh\necho '{\"program_audio_sync_ms\": 180}'\n")
    rig.chmod(0o755)
    monkeypatch.setenv("OBS_RIG_BIN", str(rig))
    st, text = _grade(tmp_path, "180")
    assert st == "OK" and "180 ms = the value saved through obs-rig" in text, text
    st, text = _grade(tmp_path, PP_SYNC)
    assert st == "FAIL" and "the value saved through obs-rig says 180 ms" in text, text
