"""issue 1387 -- scripts/obs_jxs_inputs.py: the JPEG XS inputs a box's facts declare, seeded at every OBS
launch (strih-obs-start.sh) and graded by verify-strih item 49.

Driven with a fake obs-websocket `rpc` (no network): a matching input is a pure read, a drifted one gets
ONE overlay of the differing keys, an absent one is created in its own holding scene (never an operator
scene), an input of another kind under the declared name is never touched, and genlock_burn is never
written. The kind and the setting keys are pinned to the shipped DistroAV source.
"""
import importlib.util
import json
import re
import socket
from pathlib import Path

import pytest
# issue 1584: stream-snv's address is read from its fact (the SNV renumber), never typed here.
from snv_facts_1584 import STREAM_SNV  # noqa: E402

REPO = Path(__file__).resolve().parent.parent.parent
MOD_PATH = REPO / "scripts" / "obs_jxs_inputs.py"
SOURCE = REPO / "vendor" / "distroav" / "src" / "jxs-source.cpp"

_spec = importlib.util.spec_from_file_location("obs_jxs_inputs", MOD_PATH)
oji = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(oji)

CAM2 = {"name": "JXS cam2 src", "scene": "JXS cam2",
        "settings": {"jxs_port": 7002, "jxs_camera": 2, "jxs_max_bpp": 0, "jxs_hold_ms": 0, "jxs_sender": "",
                     "genlock_fifo": True, "genlock_latency_ms_src": 36, "genlock_grid": True}}
PGM = {"name": "JXS PGM src", "scene": "JXS PGM",
       "settings": {"jxs_port": 7100, "jxs_camera": 100, "jxs_max_bpp": 0, "jxs_hold_ms": 800,
                    "jxs_sender": "10.77.9.202", "genlock_fifo": True, "genlock_latency_ms_src": 1087,
                    "genlock_grid": False}}
# The kind's defaults as the shipped jxs-source.cpp getdefaults sets them (GetInputDefaultSettings).
DEFAULTS = {"jxs_port": 7000, "jxs_camera": 0, "jxs_max_bpp": 0, "jxs_hold_ms": 0, "jxs_sender": "", "genlock_fifo": True,
            "genlock_latency_ms_src": 3, "genlock_burn": False, "genlock_grid": True}


def _manifest(*ents):
    return json.dumps({"issue": 1387, "inputs": list(ents)})


class FakeObs:
    """A fake OBS: inputs {name: (kind, explicit settings)}, scenes {scene: [(source, enabled)]}. Logs every
    request; a write mutates the state the way obs-websocket does."""

    def __init__(self, inputs=None, scenes=None, streaming=False, recording=False, output=None):
        self.inputs = {k: (v[0], dict(v[1])) for k, v in (inputs or {}).items()}
        self.scenes = {k: list(v) for k, v in (scenes or {}).items()}
        self.streaming, self.recording = streaming, recording
        self.output = output  # None = no such output, else (active, settings)
        self.groups = {}  # {group: [(source, enabled)]}; a group is an item of a scene, never in GetSceneList
        self.input_kinds = [oji.INPUT_KIND, "ndi_source", "ffmpeg_source"]
        self.log = []

    def rpc(self, req, data=None, ignore_err=False):
        data = data or {}
        self.log.append((req, json.loads(json.dumps(data))))
        if req == "GetStreamStatus":
            return {} if self.streaming is None else {"outputActive": self.streaming}
        if req == "GetRecordStatus":
            return {"outputActive": self.recording}
        if req == "GetOutputStatus":
            assert data["outputName"] == oji.OUTPUT_NAME
            return {} if self.output is None else {"outputActive": self.output[0]}
        if req == "GetOutputSettings":
            return {} if self.output is None else {"outputSettings": dict(self.output[1])}
        if req == "GetInputList":
            return {"inputs": [{"inputName": n, "inputKind": k} for n, (k, _) in self.inputs.items()]}
        if req == "GetSceneList":
            return {"scenes": [{"sceneName": s} for s in self.scenes]}
        if req == "GetSceneItemList":
            return {"sceneItems": [{"sourceName": s, "sceneItemEnabled": e, "isGroup": s in self.groups}
                                   for s, e in self.scenes.get(data["sceneName"], [])]}
        if req == "GetGroupSceneItemList":
            return {"sceneItems": [{"sourceName": s, "sceneItemEnabled": e, "isGroup": None}
                                   for s, e in self.groups[data["sceneName"]]]}
        if req == "GetInputKindList":
            return {"inputKinds": list(self.input_kinds)}
        if req == "GetInputSettings":
            if data["inputName"] not in self.inputs:
                return {}
            return {"inputSettings": dict(self.inputs[data["inputName"]][1])}
        if req == "GetInputDefaultSettings":
            return {"defaultInputSettings": dict(DEFAULTS)} if data["inputKind"] == oji.INPUT_KIND else {}
        if req == "CreateScene":
            assert data["sceneName"] not in self.scenes
            self.scenes[data["sceneName"]] = []
            return {}
        if req == "CreateInput":
            assert data["inputName"] not in self.inputs
            self.inputs[data["inputName"]] = (data["inputKind"], dict(data["inputSettings"]))
            self.scenes[data["sceneName"]].append((data["inputName"], data.get("sceneItemEnabled", True)))
            return {}
        if req == "SetInputSettings":
            kind, st = self.inputs[data["inputName"]]
            assert data.get("overlay") is True
            st.update(data["inputSettings"])
            return {}
        raise AssertionError(f"unexpected request {req}")

    def writes(self):
        return [r for r in self.log if not r[0].startswith("Get")]


def _live_cam2(**over):
    # the live strih-snv shape of 31.10.2026: grid left at its default (not stored)
    st = {"genlock_burn": False, "genlock_fifo": True, "genlock_latency_ms_src": 36, "jxs_camera": 2,
          "jxs_max_bpp": 0, "jxs_port": 7002}
    st.update(over)
    return st


# --- the manifest -------------------------------------------------------------------------------------

def test_a_valid_manifest_parses_in_order():
    specs = oji.parse_manifest(_manifest(CAM2, PGM))
    assert [s.name for s in specs] == ["JXS cam2 src", "JXS PGM src"]
    assert specs[1].settings["genlock_grid"] is False and specs[0].scene == "JXS cam2"


@pytest.mark.parametrize("bad, why", [
    ("not json", "not JSON"),
    ("[]", "inputs"),
    (json.dumps({"inputs": [dict(CAM2, scene="JXS cam2 src")]}), "differ"),
    (json.dumps({"inputs": [dict(CAM2, name="")]}), "non-empty"),
    (json.dumps({"inputs": [dict(CAM2, settings=dict(CAM2["settings"], genlock_burn=True))]}), "exactly"),
    (json.dumps({"inputs": [dict(CAM2, settings=dict(CAM2["settings"], jxs_port="7002"))]}), "integer"),
    (json.dumps({"inputs": [dict(CAM2, settings=dict(CAM2["settings"], jxs_port=True))]}), "integer"),
    (json.dumps({"inputs": [dict(CAM2, settings=dict(CAM2["settings"], genlock_grid=1))]}), "true or false"),
    (json.dumps({"inputs": [CAM2, CAM2]}), "twice"),
    (json.dumps({"inputs": [CAM2, dict(PGM, settings=dict(PGM["settings"], jxs_port=7002))]}), "twice"),
])
def test_a_bad_manifest_is_refused_by_name(bad, why):
    with pytest.raises(oji.ManifestError) as e:
        oji.parse_manifest(bad)
    assert why in str(e.value)


# --- the decision -------------------------------------------------------------------------------------

def test_setting_diffs_reads_types_strictly():
    want = CAM2["settings"]
    eff = {**DEFAULTS, **_live_cam2()}
    assert oji.setting_diffs(eff, want) == []
    assert oji.setting_diffs({**eff, "genlock_latency_ms_src": 36.0}, want) == []
    assert oji.setting_diffs({**eff, "genlock_latency_ms_src": 3}, want) == [("genlock_latency_ms_src", 3, 36)]
    assert oji.setting_diffs({**eff, "genlock_grid": 1}, want) == [("genlock_grid", 1, True)]
    assert oji.setting_diffs({**eff, "jxs_port": "7002"}, want) == [("jxs_port", "7002", 7002)]
    missing = dict(eff)
    del missing["jxs_camera"]
    assert oji.setting_diffs(missing, want) == [("jxs_camera", None, 2)]


def test_plan_names_create_refuse_update_ok():
    spec = oji.parse_manifest(_manifest(CAM2))[0]
    eff = {**DEFAULTS, **_live_cam2()}
    assert oji.plan_input(spec, {}, {}) == ("create", None)
    assert oji.plan_input(spec, {"JXS cam2 src": "ndi_source"}, {}) == ("refuse", "ndi_source")
    assert oji.plan_input(spec, {"JXS cam2 src": oji.INPUT_KIND}, eff) == ("ok", None)
    assert oji.plan_input(spec, {"JXS cam2 src": oji.INPUT_KIND}, {**eff, "jxs_port": 7000})[0] == "update"


# --- --bootstrap ----------------------------------------------------------------------------------------

def test_the_live_strih_state_is_a_pure_read():
    obs = FakeObs({"JXS cam2 src": (oji.INPUT_KIND, _live_cam2())},
                  {"Cam 2": [("JXS cam2 src", True), ("NDI cam2", False)]})
    lines, ok = oji.bootstrap(obs.rpc, oji.parse_manifest(_manifest(CAM2)))
    assert ok and obs.writes() == []
    assert "matches its declared settings" in lines[0]


def test_a_drifted_input_gets_one_overlay_of_the_differing_keys_only():
    # the saved collection's pin 3 + a hand grid-off: healed, nothing else written
    obs = FakeObs({"JXS cam2 src": (oji.INPUT_KIND, _live_cam2(genlock_latency_ms_src=3, genlock_grid=False))},
                  {"Cam 2": [("JXS cam2 src", True)]})
    lines, ok = oji.bootstrap(obs.rpc, oji.parse_manifest(_manifest(CAM2)))
    assert ok
    assert obs.writes() == [("SetInputSettings", {"inputName": "JXS cam2 src", "overlay": True,
                                                  "inputSettings": {"genlock_latency_ms_src": 36,
                                                                    "genlock_grid": True}})]
    assert "genlock_latency_ms_src 3 -> 36" in lines[0]
    assert obs.inputs["JXS cam2 src"][1]["genlock_burn"] is False  # never written


def test_an_absent_input_is_created_in_its_own_holding_scene_never_an_operator_scene():
    obs = FakeObs({}, {"Cam 2": [("NDI cam2", True)], "PRO": [("NDI 2ME PGM", True)]})
    lines, ok = oji.bootstrap(obs.rpc, oji.parse_manifest(_manifest(CAM2, PGM)))
    assert ok
    assert [r[0] for r in obs.writes()] == ["CreateScene", "CreateInput", "CreateScene", "CreateInput"]
    assert obs.scenes["Cam 2"] == [("NDI cam2", True)] and obs.scenes["PRO"] == [("NDI 2ME PGM", True)]
    assert obs.scenes["JXS cam2"] == [("JXS cam2 src", True)] and obs.scenes["JXS PGM"] == [("JXS PGM src", True)]
    kind, st = obs.inputs["JXS PGM src"]
    assert kind == oji.INPUT_KIND and st == PGM["settings"] and "genlock_burn" not in st
    assert all("own scene" in ln for ln in lines)


def test_an_existing_holding_scene_is_reused():
    obs = FakeObs({}, {"JXS cam2": []})
    oji.bootstrap(obs.rpc, oji.parse_manifest(_manifest(CAM2)))
    assert [r[0] for r in obs.writes()] == ["CreateInput"]


def test_another_kind_under_the_declared_name_is_never_touched():
    obs = FakeObs({"JXS cam2 src": ("ndi_source", {"ndi_source_name": "CAM2 (usb)"})}, {"Cam 2": []})
    lines, ok = oji.bootstrap(obs.rpc, oji.parse_manifest(_manifest(CAM2)))
    assert not ok and obs.writes() == []
    assert "REFUSED" in lines[0] and "ndi_source" in lines[0]


def test_no_write_ever_names_genlock_burn_or_a_production_scene():
    obs = FakeObs({"JXS PGM src": (oji.INPUT_KIND, {"jxs_port": 7000, "genlock_burn": True})},
                  {"PRO": [("JXS PGM src", True)], "Development": [("PRO", True)]})
    oji.bootstrap(obs.rpc, oji.parse_manifest(_manifest(PGM)))
    for req, data in obs.writes():
        assert "genlock_burn" not in json.dumps(data)
        assert data.get("sceneName") not in ("PRO", "Development")
    assert obs.inputs["JXS PGM src"][1]["genlock_burn"] is True  # a TEST-mode burn is the sweeps' business


def test_nothing_is_written_while_obs_streams_or_records():
    # owner rule: a latency never changes on air -- a hand --bootstrap on a live box refuses every write
    for kw in ({"streaming": True}, {"recording": True}, {"streaming": None}):
        obs = FakeObs({"JXS cam2 src": (oji.INPUT_KIND, _live_cam2(genlock_latency_ms_src=3))}, {}, **kw)
        live = oji.obs_live(obs.rpc)
        assert live is True, kw  # an unreadable stream state is live (fail closed)
        lines, ok = oji.bootstrap(obs.rpc, oji.parse_manifest(_manifest(CAM2, PGM)), live=live)
        assert not ok and obs.writes() == []
        assert [ln.split("'")[0] for ln in lines] == ["jxs inputs: REFUSED to update ", "jxs inputs: REFUSED to create "]
    obs = FakeObs({"JXS cam2 src": (oji.INPUT_KIND, _live_cam2())}, {})
    assert oji.obs_live(obs.rpc) is False
    lines, ok = oji.bootstrap(obs.rpc, oji.parse_manifest(_manifest(CAM2)), live=True)
    assert ok and obs.writes() == []  # a matching input needs no write, so live is no refusal


# --- the running program output (strih) ------------------------------------------------------------------

def test_output_rows_grade_the_running_output():
    good = {"jxs_target": f"{STREAM_SNV}:7100", "jxs_stream_id": 100, "jxs_pace_mbps": 0}
    cases = [
        (None, "FAIL", "has no output"),
        ((False, good), "FAIL", "is not running"),
        ((True, dict(good, jxs_target=f"{STREAM_SNV}:7101")), "FAIL", f"runs to {STREAM_SNV}:7101"),
        ((True, dict(good, jxs_stream_id=5)), "FAIL", "stream id 5"),
        ((True, good), "PASS", f"running: the program to {STREAM_SNV}:7100 (stream id 100)"),
    ]
    for output, level, text in cases:
        obs = FakeObs(output=output)
        (row,) = oji.output_rows(obs.rpc, f"{STREAM_SNV}:7100", 100)
        assert row[0] == level and text in row[1], (output, row)
        assert obs.writes() == []


def test_the_output_name_is_the_shipped_one():
    src = (REPO / "vendor" / "distroav" / "src" / "jxs-output.cpp").read_text()
    assert f'#define JXS_OUTPUT_NAME "{oji.OUTPUT_NAME}"' in src


# --- --verify ------------------------------------------------------------------------------------------

def test_verify_passes_the_live_state_and_names_the_scenes():
    obs = FakeObs({"JXS cam2 src": (oji.INPUT_KIND, _live_cam2())},
                  {"Cam 2": [("JXS cam2 src", True), ("NDI cam2", False)], "MULTIVIEW": [("JXS cam2 src", True)],
                   "Cam 4": [("NDI cam4", True)], "Old": [("JXS cam2 src", False)]})
    rows = oji.verify_rows(obs.rpc, oji.parse_manifest(_manifest(CAM2)))
    assert rows[0] == ("PASS", "(jxs-inputs) 'JXS cam2 src': port 7002 camera 2 pin 36 ms grid on "
                               "genlock_fifo on no limit any sender")
    assert rows[1][0] == "NOTE" and "Cam 2, MULTIVIEW" in rows[1][1] and "Old" not in rows[1][1]
    assert obs.writes() == []


def test_verify_fails_a_missing_a_drifted_and_a_wrong_kind_input():
    obs = FakeObs({"JXS cam2 src": (oji.INPUT_KIND, _live_cam2(genlock_latency_ms_src=3)),
                   "JXS PGM src": ("ffmpeg_source", {})}, {})
    cam3 = dict(CAM2, name="JXS cam3 src", scene="JXS cam3", settings=dict(CAM2["settings"], jxs_port=7003, jxs_camera=3))
    rows = oji.verify_rows(obs.rpc, oji.parse_manifest(_manifest(CAM2, PGM, cam3)))
    fails = [t for lvl, t in rows if lvl == "FAIL"]
    assert len(fails) == 3
    assert "genlock_latency_ms_src 3 != 36" in fails[0]
    assert "ffmpeg_source" in fails[1]
    assert "'JXS cam3 src' is missing" in fails[2] and "'JXS cam3'" in fails[2]
    assert obs.writes() == []


# --- the CLI -------------------------------------------------------------------------------------------

def _closed_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def test_cli_without_a_manifest_does_nothing(tmp_path, capsys):
    m = str(tmp_path / "absent.json")
    assert oji.main(["--verify", "--manifest", m]) == 0
    assert capsys.readouterr().out.startswith("NOTE (jxs-inputs) this box declares no JPEG XS input")
    assert oji.main(["--bootstrap", "--manifest", m]) == 0


def test_cli_a_bad_manifest_fails_verify_and_bootstrap(tmp_path, capsys):
    m = tmp_path / "jxs-seed.json"
    m.write_text("{}")
    assert oji.main(["--verify", "--manifest", str(m)]) == 0
    assert capsys.readouterr().out.startswith("FAIL (jxs-inputs) the manifest")
    assert oji.main(["--bootstrap", "--manifest", str(m)]) == 2


def test_cli_with_obs_down_notes_verify_and_fails_bootstrap(tmp_path, capsys):
    m = tmp_path / "jxs-seed.json"
    m.write_text(_manifest(CAM2))
    port = str(_closed_port())
    assert oji.main(["--verify", "--manifest", str(m), "--port", port]) == 0
    assert "NOTE (jxs-inputs) OBS WebSocket 127.0.0.1:" in capsys.readouterr().out
    assert oji.main(["--bootstrap", "--manifest", str(m), "--port", port]) == 1
    # a strih with no input manifest still grades its program output (it tries to connect)
    assert oji.main(["--verify", "--manifest", str(tmp_path / "absent"), "--port", port,
                     "--output-target", f"{STREAM_SNV}:7100", "--output-stream-id", "100"]) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[0].startswith("NOTE (jxs-inputs) this box declares no JPEG XS input")
    assert out[1].startswith("NOTE (jxs-inputs) OBS WebSocket")


def test_cli_output_target_needs_its_stream_id(tmp_path):
    with pytest.raises(SystemExit):
        oji.main(["--verify", "--manifest", str(tmp_path / "x"), "--output-target", f"{STREAM_SNV}:7100"])


# --- pinned to the shipped DistroAV source --------------------------------------------------------------

# issue 1553: keys the pinned obs release (scripts/obs-release.pin, v0.4.81) defines but the vendored
# jxs-source.cpp does not yet: `#define PROP_JXS_HOLD_MS "jxs_hold_ms"`, default 0, clamp cb_jxs_hold_ms.
# issue 1561: `#define PROP_JXS_SENDER "jxs_sender"`, default "" (obs#134, obs v0.4.77; read at the v0.4.82 pin).
NEWER_THAN_VENDOR = {"jxs_hold_ms", "jxs_sender"}


def test_the_kind_and_every_declared_key_are_the_shipped_sources():
    src = SOURCE.read_text()
    assert f'#define JXS_SOURCE_ID "{oji.INPUT_KIND}"' in src
    for key in oji.DECLARED_KEYS:
        if key in NEWER_THAN_VENDOR:
            # the vendored copy predates it: the exception ends the day vendor/ catches up
            assert not re.search(r'#define PROP_\w+ "%s"' % re.escape(key), src), key
            continue
        assert re.search(r'#define PROP_\w+ "%s"' % re.escape(key), src), key
    assert NEWER_THAN_VENDOR <= set(oji.DECLARED_KEYS)
    # the defaults this test's fake OBS answers with are the shipped getdefaults
    assert "obs_data_set_default_bool(settings, PROP_GENLOCK_GRID, true);" in src
    assert "obs_data_set_default_int(settings, PROP_JXS_MAX_BPP, 0);" in src


# --- one camera, one receive (owner 1.11.2026: "bud jedno alebo druhe a nie ze obdiva") ---------------


def _two_receives(name="CAM2 (usb)", **over):
    inputs = {"JXS cam2 src": (oji.INPUT_KIND, _live_cam2()), "NDI cam2": ("ndi_source", {"ndi_source_name": name}),
              "NDI cam4": ("ndi_source", {"ndi_source_name": "CAM4 (usb)"})}
    return FakeObs(inputs=inputs, scenes={"Cam 2": [("JXS cam2 src", True), ("NDI cam2", False)]}, **over)


def _cam2_spec():
    return oji.parse_manifest(_manifest({"name": "JXS cam2 src", "scene": "JXS cam2", "settings": {
        "jxs_port": 7002, "jxs_camera": 2, "jxs_max_bpp": 0, "jxs_hold_ms": 0, "jxs_sender": "",
        "genlock_latency_ms_src": 36, "genlock_fifo": True, "genlock_grid": True}}))


def test_the_bootstrap_stops_the_ndi_receive_of_a_jpeg_xs_camera_and_no_other():
    obs = _two_receives()
    _, ok = oji.bootstrap(obs.rpc, _cam2_spec())
    assert ok
    assert obs.inputs["NDI cam2"][1]["ndi_source_name"] == ""
    assert obs.inputs["NDI cam4"][1]["ndi_source_name"] == "CAM4 (usb)"


def test_a_stopped_receive_is_no_write_and_an_absent_twin_is_fine():
    obs = _two_receives(name="")
    oji.bootstrap(obs.rpc, _cam2_spec())
    assert not [w for w in obs.writes() if w[1].get("inputName") == "NDI cam2"]
    del obs.inputs["NDI cam2"]
    assert oji.bootstrap(obs.rpc, _cam2_spec())[1]


def test_the_receive_is_never_stopped_on_air():
    obs = _two_receives()
    lines, ok = oji.bootstrap(obs.rpc, _cam2_spec(), live=True)
    assert not ok and obs.inputs["NDI cam2"][1]["ndi_source_name"] == "CAM2 (usb)"
    assert any("NDI cam2" in ln and "REFUSED" in ln for ln in lines)


def test_verify_fails_a_camera_received_both_ways():
    rows = oji.verify_rows(_two_receives().rpc, _cam2_spec())
    assert any(lv == "FAIL" and "NDI cam2" in t for lv, t in rows)
    rows = oji.verify_rows(_two_receives(name="").rpc, _cam2_spec())
    assert any(lv == "PASS" and "NDI cam2" in t for lv, t in rows)


# Issue 1553: the stream box's program. The owner (31.10.2026, issue 1387): with PRO on `JXS PGM src` the
# `NDI 2ME PGM` receiver is off and the input stays, disabled, as the backup.
# Its NDI audio goes off in the same write (the certified table: every stream NDI input is silent; the plugin
# default is ON): the genlock LOCK check pairs the audio of every audio-enabled input.
def _program_received_twice(name="STRIH-PP (2ME PGM)", audio=None, **over):
    ndi = {"ndi_source_name": name, "genlock_latency_ms_src": 1019}
    if audio is not None:
        ndi["ndi_audio"] = audio
    inputs = {"JXS PGM src": (oji.INPUT_KIND, dict(PGM["settings"])),
              "NDI 2ME PGM": ("ndi_source", ndi),
              "NDI 2ME PGM (mv)": ("ndi_source", {"ndi_source_name": "STRIH-PP (2ME PGM)"})}
    return FakeObs(inputs=inputs, scenes={"PRO": [("JXS PGM src", True), ("NDI 2ME PGM", False)]}, **over)


def test_the_bootstrap_stops_the_ndi_receive_of_the_jpeg_xs_program_and_keeps_the_rest_1553():
    obs = _program_received_twice()
    lines, ok = oji.bootstrap(obs.rpc, oji.parse_manifest(_manifest(PGM)))
    assert ok and any("NDI 2ME PGM" in ln and "JXS PGM src" in ln for ln in lines)
    assert obs.inputs["NDI 2ME PGM"] == ("ndi_source", {"ndi_source_name": "", "genlock_latency_ms_src": 1019,
                                                         "ndi_audio": False})
    writes = [w[1] for w in obs.writes() if w[1].get("inputName") == "NDI 2ME PGM"]
    assert writes == [{"inputName": "NDI 2ME PGM", "overlay": True,
                       "inputSettings": {"ndi_source_name": "", "ndi_audio": False}}]  # ONE write, two keys
    assert obs.inputs["NDI 2ME PGM (mv)"][1]["ndi_source_name"] == "STRIH-PP (2ME PGM)"
    assert obs.scenes["PRO"] == [("JXS PGM src", True), ("NDI 2ME PGM", False)]


def test_the_program_receive_is_never_stopped_on_air_1553():
    obs = _program_received_twice()
    lines, ok = oji.bootstrap(obs.rpc, oji.parse_manifest(_manifest(PGM)), live=True)
    assert not ok and obs.inputs["NDI 2ME PGM"][1]["ndi_source_name"] == "STRIH-PP (2ME PGM)"
    assert any("NDI 2ME PGM" in ln and "REFUSED" in ln for ln in lines)
    assert not obs.writes()


def test_verify_fails_a_program_received_both_ways_1553():
    specs = oji.parse_manifest(_manifest(PGM))
    rows = [t for lv, t in oji.verify_rows(_program_received_twice().rpc, specs) if lv == "FAIL"]
    assert len(rows) == 1 and "(jxs-one-input) 'NDI 2ME PGM' still receives 'STRIH-PP (2ME PGM)'" in rows[0]
    rows = oji.verify_rows(_program_received_twice(name="", audio=False).rpc, specs)
    assert any(lv == "PASS" and "(jxs-one-input) 'NDI 2ME PGM' receives nothing" in t for lv, t in rows)
    assert not any(lv == "FAIL" for lv, _ in rows)


def test_a_box_without_a_jpeg_xs_program_keeps_its_ndi_program_1553():
    obs = _two_receives()
    obs.inputs["NDI 2ME PGM"] = ("ndi_source", {"ndi_source_name": "STRIH-SNV (2ME PGM)"})
    assert oji.bootstrap(obs.rpc, _cam2_spec())[1]
    assert obs.inputs["NDI 2ME PGM"][1]["ndi_source_name"] == "STRIH-SNV (2ME PGM)"
    assert not any("2ME PGM" in t for _, t in oji.verify_rows(obs.rpc, _cam2_spec()))


@pytest.mark.parametrize("audio", [None, True])
def test_a_stopped_program_receive_with_its_ndi_audio_on_is_healed_and_fails_verify_1553(audio):
    specs = oji.parse_manifest(_manifest(PGM))
    obs = _program_received_twice(name="", audio=audio)
    rows = [t for lv, t in oji.verify_rows(obs.rpc, specs) if lv == "FAIL"]
    assert len(rows) == 1 and "'NDI 2ME PGM'" in rows[0] and "ndi_audio" in rows[0]
    assert not oji.bootstrap(obs.rpc, specs, live=True)[1] and not obs.writes()
    assert oji.bootstrap(obs.rpc, specs)[1]
    assert obs.inputs["NDI 2ME PGM"][1]["ndi_audio"] is False
    assert not [t for lv, t in oji.verify_rows(obs.rpc, specs) if lv == "FAIL"]


def test_a_stopped_silent_or_absent_program_twin_is_no_write_1553():
    specs = oji.parse_manifest(_manifest(PGM))
    obs = _program_received_twice(name="", audio=False)
    assert oji.bootstrap(obs.rpc, specs)[1] and not obs.writes()
    del obs.inputs["NDI 2ME PGM"]
    assert oji.bootstrap(obs.rpc, specs)[1] and not obs.writes()
    assert not [t for lv, t in oji.verify_rows(obs.rpc, specs) if lv == "FAIL"]


def test_a_camera_twin_keeps_its_audio_setting_1553():
    obs = _two_receives()
    oji.bootstrap(obs.rpc, _cam2_spec())
    assert obs.inputs["NDI cam2"][1] == {"ndi_source_name": ""}


# Issue 1553, review round 1: doubt is never a PASS and never a write.
def _without(obs, req, name=None):
    """`obs.rpc` with `req` (for the input / scene `name`) answering {} like strih_scenes.Obs on an RPC error."""
    def rpc(r, data=None, ignore_err=False):
        d = data or {}
        if r == req and (name is None or name in (d.get("inputName"), d.get("sceneName"))):
            obs.log.append((r, dict(d)))
            return {}
        return obs.rpc(r, data, ignore_err)
    return rpc


def _one_input_rows(rpc, specs):
    return [(lv, t) for lv, t in oji.verify_rows(rpc, specs) if "(jxs-one-input)" in t]


@pytest.mark.parametrize("case", ["program", "camera"])
def test_a_twin_that_cannot_be_read_fails_verify_and_is_not_written_1553(case):
    if case == "program":
        obs, specs, twin = _program_received_twice(), oji.parse_manifest(_manifest(PGM)), "NDI 2ME PGM"
    else:
        obs, specs, twin = _two_receives(), _cam2_spec(), "NDI cam2"
    rpc = _without(obs, "GetInputSettings", twin)
    rows = _one_input_rows(rpc, specs)
    assert [lv for lv, _ in rows] == ["FAIL"] and twin in rows[0][1] and "read" in rows[0][1]
    lines, ok = oji.bootstrap(rpc, specs)
    assert not ok and any(twin in ln and "REFUSED" in ln for ln in lines)
    assert not [w for w in obs.writes() if w[1].get("inputName") == twin]


def test_an_unreadable_input_list_is_never_an_absent_twin_1553():
    obs, specs = _program_received_twice(), oji.parse_manifest(_manifest(PGM))
    rows = _one_input_rows(_without(obs, "GetInputList"), specs)
    assert [lv for lv, _ in rows] == ["FAIL"]
    lines, ok = oji.stop_ndi_twins(_without(obs, "GetInputList"), specs)
    assert not ok and lines and not obs.writes()


def test_a_twin_of_another_kind_is_never_written_and_fails_verify_1553():
    obs, specs = _program_received_twice(), oji.parse_manifest(_manifest(PGM))
    obs.inputs["NDI 2ME PGM"] = ("ffmpeg_source", {"local_file": "x"})
    rows = _one_input_rows(obs.rpc, specs)
    assert [lv for lv, _ in rows] == ["FAIL"] and "ffmpeg_source" in rows[0][1]
    lines, ok = oji.bootstrap(obs.rpc, specs)
    assert not ok and any("ffmpeg_source" in ln for ln in lines)
    assert obs.inputs["NDI 2ME PGM"][1] == {"local_file": "x"}


def test_the_twin_of_an_unusable_jpeg_xs_input_keeps_receiving_1553():
    obs, specs = _program_received_twice(), oji.parse_manifest(_manifest(PGM))
    obs.inputs["JXS PGM src"] = ("ffmpeg_source", {})
    _, ok = oji.bootstrap(obs.rpc, specs)
    assert not ok and obs.inputs["NDI 2ME PGM"][1]["ndi_source_name"] == "STRIH-PP (2ME PGM)"
    assert [lv for lv, _ in _one_input_rows(obs.rpc, specs)] == ["FAIL"]


def test_a_program_twin_a_scene_still_shows_keeps_receiving_and_fails_verify_1553():
    # a fresh or restored collection: PRO still shows the NDI program, the JPEG XS input is new
    obs, specs = _program_received_twice(), oji.parse_manifest(_manifest(PGM))
    del obs.inputs["JXS PGM src"]
    obs.scenes = {"PRO": [("NDI 2ME PGM", True)]}
    lines, ok = oji.bootstrap(obs.rpc, specs)
    assert not ok and any("PRO" in ln and "REFUSED" in ln for ln in lines)
    assert obs.inputs["NDI 2ME PGM"][1]["ndi_source_name"] == "STRIH-PP (2ME PGM)"
    rows = _one_input_rows(obs.rpc, specs)
    assert [lv for lv, _ in rows] == ["FAIL"] and "PRO" in rows[0][1]
    obs.inputs["NDI 2ME PGM"][1].update(ndi_source_name="", ndi_audio=False)  # stopped, yet a scene shows it: black
    rows = _one_input_rows(obs.rpc, specs)
    assert [lv for lv, _ in rows] == ["FAIL"] and "PRO" in rows[0][1]


@pytest.mark.parametrize("req,name", [("GetSceneList", None), ("GetSceneItemList", "PRO")])
def test_unreadable_scenes_never_stop_the_program_twin_1553(req, name):
    obs, specs = _program_received_twice(), oji.parse_manifest(_manifest(PGM))
    rpc = _without(obs, req, name)
    _, ok = oji.stop_ndi_twins(rpc, specs)
    assert not ok and not obs.writes()
    assert [lv for lv, _ in _one_input_rows(rpc, specs)] == ["FAIL"]


# Issue 1553, review round 2.
def test_a_program_twin_shown_inside_a_group_keeps_receiving_and_fails_verify_1553():
    obs, specs = _program_received_twice(), oji.parse_manifest(_manifest(PGM))
    obs.scenes["PRO"] = [("JXS PGM src", False), ("Group 1", True)]
    obs.groups["Group 1"] = [("NDI 2ME PGM", True)]
    _, ok = oji.bootstrap(obs.rpc, specs)
    assert not ok and obs.inputs["NDI 2ME PGM"][1]["ndi_source_name"] == "STRIH-PP (2ME PGM)"
    rows = _one_input_rows(obs.rpc, specs)
    assert [lv for lv, _ in rows] == ["FAIL"] and "PRO" in rows[0][1]
    # a disabled group, or a disabled item in it, shows nothing
    for group_on, item_on in ((False, True), (True, False)):
        obs.scenes["PRO"] = [("JXS PGM src", True), ("Group 1", group_on)]
        obs.groups["Group 1"] = [("NDI 2ME PGM", item_on)]
        assert oji.twin_state(obs.rpc, specs[0], "NDI 2ME PGM")[2] == ""


def test_an_unreadable_group_never_stops_the_program_twin_1553():
    obs, specs = _program_received_twice(), oji.parse_manifest(_manifest(PGM))
    obs.scenes["PRO"].append(("Group 1", True))
    obs.groups["Group 1"] = []
    rpc = _without(obs, "GetGroupSceneItemList", "Group 1")
    assert not oji.stop_ndi_twins(rpc, specs)[1] and not obs.writes()
    assert [lv for lv, _ in _one_input_rows(rpc, specs)] == ["FAIL"]


@pytest.mark.parametrize("case", ["program", "camera"])
@pytest.mark.parametrize("how", ["not registered", "unreadable"])
def test_a_jpeg_xs_kind_this_obs_lacks_never_stops_a_twin_1553(case, how):
    # libobs keeps a placeholder under an unregistered kind's id, so the input's kind alone proves nothing
    if case == "program":
        obs, specs, twin = _program_received_twice(), oji.parse_manifest(_manifest(PGM)), "NDI 2ME PGM"
    else:
        obs, specs, twin = _two_receives(), _cam2_spec(), "NDI cam2"
    sender = obs.inputs[twin][1]["ndi_source_name"]
    rpc = obs.rpc
    if how == "unreadable":
        rpc = _without(obs, "GetInputKindList")
    else:
        obs.input_kinds.remove(oji.INPUT_KIND)
    assert not oji.stop_ndi_twins(rpc, specs)[1]
    assert obs.inputs[twin][1]["ndi_source_name"] == sender and not obs.writes()
    assert [lv for lv, _ in _one_input_rows(rpc, specs)] == ["FAIL"]


def test_the_camera_twin_of_an_input_of_another_kind_keeps_receiving_1553():
    obs = _two_receives()
    obs.inputs["JXS cam2 src"] = ("ffmpeg_source", {})
    assert not oji.stop_ndi_twins(obs.rpc, _cam2_spec())[1]
    assert obs.inputs["NDI cam2"][1]["ndi_source_name"] == "CAM2 (usb)" and not obs.writes()
    assert [lv for lv, _ in _one_input_rows(obs.rpc, _cam2_spec())] == ["FAIL"]


def _camera_shown(in_group):
    obs = _two_receives()
    if in_group:
        obs.scenes["Cam 2"] = [("JXS cam2 src", False), ("Group 1", True)]
        obs.groups["Group 1"] = [("NDI cam2", True)]
    else:
        obs.scenes["Cam 2"] = [("JXS cam2 src", False), ("NDI cam2", True)]
    return obs


@pytest.mark.parametrize("in_group", [False, True])
def test_a_camera_twin_a_scene_shows_keeps_receiving_and_fails_verify_1553(in_group):
    # owner 30.11.2026 ("A"): the operator's emergency NDI camera survives an OBS start; verify keeps it visible
    obs = _camera_shown(in_group)
    lines, ok = oji.bootstrap(obs.rpc, _cam2_spec())
    assert not ok and any("NDI cam2" in ln and "Cam 2" in ln and "REFUSED" in ln for ln in lines)
    assert obs.inputs["NDI cam2"][1] == {"ndi_source_name": "CAM2 (usb)"}
    rows = _one_input_rows(obs.rpc, _cam2_spec())
    assert [lv for lv, _ in rows] == ["FAIL"] and "Cam 2" in rows[0][1] and "CAM2 (usb)" in rows[0][1]


def test_a_camera_twin_only_a_disabled_item_holds_is_stopped_1553():
    obs = _camera_shown(False)
    obs.scenes["Cam 2"] = [("JXS cam2 src", True), ("NDI cam2", False)]
    assert oji.bootstrap(obs.rpc, _cam2_spec())[1] and obs.inputs["NDI cam2"][1]["ndi_source_name"] == ""
    assert [lv for lv, _ in _one_input_rows(obs.rpc, _cam2_spec())] == ["PASS"]


def test_a_shown_camera_twin_without_a_sender_is_fine_1553():
    obs = _camera_shown(False)  # nothing is received and nothing would be lost: no false FAIL
    obs.inputs["NDI cam2"][1]["ndi_source_name"] = ""
    _, ok = oji.bootstrap(obs.rpc, _cam2_spec())
    assert ok and not [w for w in obs.writes() if w[1].get("inputName") == "NDI cam2"]
    assert [lv for lv, _ in _one_input_rows(obs.rpc, _cam2_spec())] == ["PASS"]


@pytest.mark.parametrize("req,name", [("GetSceneList", None), ("GetSceneItemList", "Cam 2")])
def test_unreadable_scenes_never_stop_a_receiving_camera_twin_1553(req, name):
    obs = _two_receives()
    rpc = _without(obs, req, name)
    assert not oji.stop_ndi_twins(rpc, _cam2_spec())[1] and not obs.writes()
    assert [lv for lv, _ in _one_input_rows(rpc, _cam2_spec())] == ["FAIL"]


@pytest.mark.parametrize("old", ["NDI\u00ae 2ME PGM", "NDIAr 2ME PGM"])
def test_an_old_spelling_of_the_program_twin_is_doubt_not_absence_1553(old):
    obs, specs = _program_received_twice(), oji.parse_manifest(_manifest(PGM))
    obs.inputs[old] = obs.inputs.pop("NDI 2ME PGM")
    before = dict(obs.inputs[old][1])
    assert not oji.stop_ndi_twins(obs.rpc, specs)[1] and not obs.writes() and obs.inputs[old][1] == before
    rows = _one_input_rows(obs.rpc, specs)
    assert [lv for lv, _ in rows] == ["FAIL"] and old in rows[0][1]


def test_the_advice_for_a_shown_program_twin_works_in_every_scene_1553():
    # in the clip Development scene the seed removes `JXS PGM src` again, so disabling the item always works
    obs, specs = _program_received_twice(), oji.parse_manifest(_manifest(PGM))
    obs.scenes["Development"] = [("NDI 2ME PGM", True)]
    text = _one_input_rows(obs.rpc, specs)[0][1]
    assert "disable the item" in text and "instead" not in text


def test_the_old_names_are_the_porting_scripts_own_spellings_1553():
    spec = importlib.util.spec_from_file_location("obs_collection_port", REPO / "scripts" / "obs_collection_port.py")
    ocp = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ocp)
    assert set(oji.PROGRAM_TWIN_OLD_NAMES) == set(ocp.source_name_spellings("NDI\u00ae 2ME PGM"))
