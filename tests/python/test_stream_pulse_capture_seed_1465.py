"""Issue 1465 item 3 (owner 23.10.2026): no sound capture of the desktop in the stream OBS.

scripts/program_audio_vban.py + scripts/strih_scenes.py: on the stream role (the manifest's `"pulse_capture": "forbid"`)
the launch seed removes every scene pulse capture input (stream-snv's `Zvuk z mixu` on strih-program-source), never the
program-audio input and never a global channel, which the read-only `--pulse-capture-inputs` reader names for verify.
Pytest only, a fake OBS.
"""
import importlib.util
from pathlib import Path

from stream_operator_fakes_1465 import boxes  # noqa: F401

REPO = Path(__file__).resolve().parent.parent.parent
SCRIPTS = REPO / "scripts"


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


PAV = _load("program_audio_vban_1465", SCRIPTS / "program_audio_vban.py")


# --- the stream OBS seed: no pulse capture input ----------------------------------------------------------

class FakeObs:
    """An OBS listing INPUTS ({name: (kind, settings)}); SPECIAL = the global audio channels' names."""

    def __init__(self, inputs, special=None, removal_ignored=()):
        self.inputs = dict(inputs)
        self.special = special or {}
        self.removal_ignored = set(removal_ignored)
        self.calls = []

    def req(self, t, d=None, ignore_err=False):
        self.calls.append((t, d))
        if t == "GetInputList":
            return {"inputs": [{"inputName": n, "inputKind": k} for n, (k, _s) in self.inputs.items()]}
        if t == "GetSpecialInputs":
            return dict({"desktop1": None, "desktop2": None, "mic1": None, "mic2": None, "mic3": None,
                         "mic4": None}, **self.special)
        if t == "GetInputSettings":
            return {"inputSettings": self.inputs[d["inputName"]][1]}
        if t == "RemoveInput":
            if d["inputName"] not in self.removal_ignored:
                self.inputs.pop(d["inputName"], None)
            return {}
        if t == "GetSceneList":
            return {"scenes": [{"sceneName": "PRO"}]}
        if t == "GetSceneItemList":
            return {"sceneItems": [{"sourceName": n} for n in self.inputs]}
        return {}

    def removed(self):
        return [d["inputName"] for t, d in self.calls if t == "RemoveInput"]


SNV = {"mbc": ("net.nagater.obs-vban.source", {"port": 6980}),
       "Zvuk z mixu": ("pulse_input_capture", {"device_id": "strih-program-source"}),
       "NDI 2ME PGM": ("ndi_source", {}),
       "Zaznam": ("pulse_output_capture", {"device_id": "default"})}


def test_the_seed_removes_every_scene_pulse_capture_and_names_it(monkeypatch):
    monkeypatch.setattr(PAV.time, "sleep", lambda s: None)
    obs = FakeObs(SNV)
    status = PAV.drop_pulse_capture_inputs(obs, keep="mbc")
    assert sorted(obs.removed()) == ["Zaznam", "Zvuk z mixu"], obs.calls
    assert "removed 'Zvuk z mixu' (pulse_input_capture on strih-program-source)" in status, status
    assert "removed 'Zaznam' (pulse_output_capture on default)" in status, status
    assert set(obs.inputs) == {"mbc", "NDI 2ME PGM"}


def test_the_program_audio_input_is_never_removed_by_this_rule(monkeypatch):
    monkeypatch.setattr(PAV.time, "sleep", lambda s: None)
    obs = FakeObs({"Zvuk z mixu": ("pulse_input_capture", {"device_id": "x"})})
    status = PAV.drop_pulse_capture_inputs(obs, keep="Zvuk z mixu")
    assert obs.removed() == [] and status == "no pulse capture input", status


def test_a_global_channel_is_named_never_removed(monkeypatch):
    monkeypatch.setattr(PAV.time, "sleep", lambda s: None)
    obs = FakeObs({"Desktop Audio": ("pulse_output_capture", {"device_id": "default"})},
                  special={"desktop1": "Desktop Audio"})
    status = PAV.drop_pulse_capture_inputs(obs, keep="mbc")
    assert obs.removed() == []
    assert "global channel 'Desktop Audio' (pulse_output_capture)" in status and "Settings" in status, status


def test_a_removal_obs_never_applies_is_a_loud_failure(monkeypatch):
    monkeypatch.setattr(PAV.time, "sleep", lambda s: None)
    obs = FakeObs(SNV, removal_ignored={"Zvuk z mixu"})
    status = PAV.drop_pulse_capture_inputs(obs, keep="mbc")
    assert "remove FAILED: 'Zvuk z mixu'" in status, status


def test_the_reader_lists_every_pulse_capture_for_verify():
    obs = FakeObs(dict(SNV, **{"Desktop Audio": ("pulse_output_capture", {})}), special={"desktop1": "Desktop Audio"})
    line = PAV.pulse_capture_report(obs)
    assert line == ("pulse capture inputs: 'Desktop Audio' (pulse_output_capture, global channel); "
                    "'Zaznam' (pulse_output_capture, scene); 'Zvuk z mixu' (pulse_input_capture, scene)"), line
    assert PAV.pulse_capture_report(FakeObs({"mbc": SNV["mbc"]})) == "pulse capture inputs: none"


def test_the_manifest_rule_is_lenient():
    assert PAV.parse_pulse_capture_rule('{"pulse_capture": "forbid"}') == "forbid"
    for text in ("{not json", "[]", '{"pulse_capture": "allow"}', '{"pulse_capture": 1}', "{}"):
        assert PAV.parse_pulse_capture_rule(text) is None, text


def test_the_stream_manifests_forbid_pulse_capture_the_strih_ones_do_not(boxes):
    from test_obs_box_stream_role_1412 import _manifest
    for box, want in (("stream-pp", "forbid"), ("stream-snv", "forbid"), ("strih-snv", None), ("strih-pp", None)):
        text = _manifest(boxes, box)
        assert PAV.parse_pulse_capture_rule(text) == want, box


def test_bootstrap_drops_the_pulse_capture_only_when_the_manifest_forbids_it(monkeypatch):
    monkeypatch.setattr(PAV.time, "sleep", lambda s: None)
    s = _load("strih_scenes_1465", SCRIPTS / "strih_scenes.py")
    monkeypatch.setattr(s, "_obs_phase2_module", lambda: None)
    obs = FakeObs(SNV)
    res = s.bootstrap(obs, [], studio=False, update_only=True, audio_name="mbc", pulse_capture="forbid")
    assert "Zvuk z mixu" in obs.removed() and "removed 'Zvuk z mixu'" in res["pulse capture"], res
    obs2 = FakeObs({"ASIO zvuk": ("pulse_input_capture", {"device_id": "strih-program-source"})})
    res2 = s.bootstrap(obs2, [], studio=False, update_only=True)
    assert obs2.removed() == [] and "pulse capture" not in res2, res2


def test_main_wires_the_rule_and_the_reader():
    src = (SCRIPTS / "strih_scenes.py").read_text()
    assert "pulse_capture=parse_pulse_capture_rule(manifest_text)," in src
    assert "audio_vban=audio_vban)" in src
    assert '"--pulse-capture-inputs"' in src and "pulse_capture_report(" in src
