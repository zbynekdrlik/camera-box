"""issue 1439, the stream role: program audio = the console's VBAN straight into the OBS obs-vban source.

Design revision 6338127636 (owner 22.10.2026: no intercom hub on the stream box). Covers:
  * the facts STRIH_PROGRAM_VBAN_STREAMS / _PORT / _RESERVE_MS (scripts/lib/strih-box-facts.sh): the
    values, the refusals, and the R clamp pinned to vendor/obs-vban/src/vban-receive-timeline.h;
  * the one source definition scripts/program_audio_vban.py (the kind pinned to the vendored plugin id),
    the stream seed manifest's program_audio_vban, and scripts/strih_scenes.py switching `Zvuk z mixu`
    to the obs-vban source keeping the operator's state (scenes + visibility, volume, mute, monitoring,
    tracks, balance, sync offset, filters), never removing it for a kind OBS has not loaded;
  * scripts/obs_collection_port.py's stream-pp preset pinned to the stream-pp box facts;
  * setup-strih step 13 on the stream role: no hub, a present one moved aside (strih_intercom_hub_remove),
    the step-4b / step-12 hub drop-ins not written;
  * verify-strih item 9 on the stream role (strih_program_vban_grade over a fake OBS log) and item 16
    ("no hub", strih_intercom_hub_absent_grade).

Tier-0: bash + pytest only (no OBS, no rig, no root); systemctl and OBS are fakes.
"""
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

import obs_src

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import vban_leg_fakes_1439 as fk  # noqa: E402

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from strih_pp_hub_fed_1439 import hub_fed_boxes  # noqa: E402

REPO = Path(__file__).resolve().parent.parent.parent
SCRIPTS = REPO / "scripts"
FACTS = SCRIPTS / "lib" / "strih-box-facts.sh"
PROVISION = SCRIPTS / "lib" / "strih-provision.sh"
SETUP = SCRIPTS / "setup-strih.sh"
VERIFY = SCRIPTS / "verify-strih.sh"
BOXES = SCRIPTS / "strih-boxes"
HEADER = obs_src.path("vendor/obs-vban/src/vban-receive-timeline.h")
VBAN_SOURCE_C = obs_src.path("vendor/obs-vban/src/vban-source.c")
VBAN_CMAKE = obs_src.path("vendor/obs-vban/CMakeLists.txt")
VBAN_KIND = "net.nagater.obs-vban.source"

LEAKY = ("STRIH_LX_IP", "STRIH_LX_HOST", "STRIH_LX_DANTESYNC_ROLE", "STRIH_LX_NTP_SERVER", "STRIH_NIC_IFACE",
         "STRIH_BOXES_DIR", "OBS_FLEET", "RIG_GRANDMASTER_IP", "GH_TOKEN", "NDI_DISCOVERY_SENDER_HOSTS",
         "STRIH_HUB_UNIT_FILE", "STRIH_HUB_DROPIN_DIR", "STRIH_HUB_BIN", "STRIH_HUB_CONFIG_DIR",
         "STRIH_HUB_ASIDE_DIR", "STRIH_PROGRAM_VBAN_WAIT_S", "STRIH_PROGRAM_VBAN_KIND_FILE",
         "STRIH_PROGRAM_VBAN_CHANNELS_FILE")


def _ok_channels(tmp_path):
    """issue 1439: the per-channel meter read of a healthy stereo program (the grader's seam)."""
    f = tmp_path / "channels"
    f.write_text("channel_verdict=ok\nchannel_detail=ch1 -40.0 dB ch2 -41.0 dB\n")
    return f


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


PAV = _load("program_audio_vban_1439", SCRIPTS / "program_audio_vban.py")


def _scenes():
    return _load("strih_scenes_1439", SCRIPTS / "strih_scenes.py")


def _port():
    return _load("obs_collection_port_1439", SCRIPTS / "obs_collection_port.py")


def _bash(body, *args, env=None, path_prefix=None):
    """BODY under the callers' strict mode, the provisioning libs sourced; values reach it as $1.. only."""
    e = {k: v for k, v in os.environ.items() if k not in LEAKY}
    if path_prefix:
        e["PATH"] = "%s:%s" % (path_prefix, e["PATH"])
    e.update(env or {})
    script = 'set -euo pipefail\n. "%s"\n%s' % (PROVISION, body)
    return subprocess.run(["bash", "-c", script, "harness", *[str(a) for a in args]], capture_output=True,
                          text=True, env=e, cwd=str(REPO), timeout=60)


def _boxes_with(tmp_path, box, old, new):
    # issue 1536: the loader's VBAN rules run on the VBAN shape (the PP boxes take Dante since 18.11.2026)
    d = tmp_path / "boxes"
    shutil.copytree(fk.pp_pre_1536_boxes_dir(), d)
    f = d / ("%s.env" % box)
    t = f.read_text()
    assert t.count(old) == 1, (box, old)
    f.write_text(t.replace(old, new))
    return d



def _hub_fed_boxes(tmp_path):
    return hub_fed_boxes(tmp_path / "hubfed")


# --- the facts ---------------------------------------------------------------------------------------------

def test_the_three_vban_facts_and_the_input_name_sit_before_the_program_sender():
    r = _bash("strih_box_fact_keys")
    keys = r.stdout.split()
    i = keys.index("STRIH_PROGRAM_AUDIO_SAMPLER")
    # ROZHODNUTÉ 6360417876 (23.10.2026): the VBAN-only leg's three facts follow the input name
    # (tests/python/test_vban_leg_1439.py pins them).
    assert keys[i + 1:i + 5] == ["STRIH_PROGRAM_VBAN_STREAMS", "STRIH_PROGRAM_VBAN_PORT",
                                 "STRIH_PROGRAM_VBAN_RESERVE_MS", "STRIH_PROGRAM_AUDIO_INPUT"]
    assert keys[i + 9] == "STRIH_PROGRAM_SENDER"


@pytest.mark.parametrize("box", sorted(p.stem for p in BOXES.glob("*.env")))
def test_every_box_fact_file_loads(box):
    # issue 1462: stream-snv became a Linux stream box after the stream-role facts were added; a fact
    # file the loader refuses stops setup-strih / verify-strih for that box before their first step
    r = _bash('strih_box_load "$1"', box)
    assert r.returncode == 0, r.stderr


@pytest.mark.parametrize("box,want", [("stream-pp", "none|none|none"), ("stream-snv", "none|none|none"),   # stream-snv: Dante, issue 1495
                                      ("strih-snv", "none|none|none"), ("strih-pp", "none|none|none")])   # strih-snv: Dante, issue 1485; PP: issue 1536
def test_each_box_declares_its_program_vban(box, want):
    r = _bash('strih_box_load "$1"\nprintf "%s|%s|%s" "$(strih_lx_program_vban_streams)" '
              '"$(strih_lx_program_vban_port)" "$(strih_lx_program_vban_reserve_ms)"', box)
    assert r.returncode == 0, r.stderr
    assert r.stdout == want


# issue 1439 round 5 (finding 6348583939): a packet is in time with up to R - one packet - the playout
# deadline margin of network delay over the earliest arrival. R sits above each sender's worst observed
# gap with margin: mbc (stream-snv, 239-frame packets) showed gaps up to 52 ms under the 22.10.2026 SNV
# production load, lv1 (stream-pp, 256-frame packets) 26-29 ms.
@pytest.mark.parametrize("box,frames,worst_gap_ms", [("stream-snv", 239, 52), ("stream-pp", 256, 29)])
def test_each_stream_box_r_sits_above_its_senders_worst_gap(box, frames, worst_gap_ms):
    # stream-snv: its VBAN rollback shape (issue 1495 moved the program to Dante, the R stays the rollback's)
    r = _bash('strih_box_load "$1"\nprintf "%s" "$(strih_lx_program_vban_reserve_ms)"', box,
              env={"STRIH_BOXES_DIR": fk.pre_1495_boxes_dir()})
    assert r.returncode == 0, r.stderr
    reserve_ms = int(r.stdout)
    budget_ms = reserve_ms - frames * 1000.0 / 48_000 - _header_define("VBAN_RECV_DEADLINE_MARGIN_MS")
    assert budget_ms > worst_gap_ms, (box, reserve_ms, budget_ms)


@pytest.mark.parametrize("box,old,new,word", [
    ("stream-pp", "STRIH_PROGRAM_VBAN_STREAMS=stream\n", "STRIH_PROGRAM_VBAN_STREAMS=none\n", "ONE VBAN stream"),
    ("stream-pp", "STRIH_PROGRAM_VBAN_STREAMS=stream\n", "STRIH_PROGRAM_VBAN_STREAMS=stream strih\n", "ONE VBAN stream"),
    ("stream-pp", "STRIH_PROGRAM_VBAN_STREAMS=stream\n", "STRIH_PROGRAM_VBAN_STREAMS=abcdefghijklmnopq\n", "ONE VBAN stream"),
    ("stream-pp", "STRIH_PROGRAM_VBAN_PORT=6980\n", "STRIH_PROGRAM_VBAN_PORT=80\n", "1024..65535"),
    ("stream-pp", "STRIH_PROGRAM_VBAN_PORT=6980\n", "STRIH_PROGRAM_VBAN_PORT=70000\n", "1024..65535"),
    ("stream-pp", "STRIH_PROGRAM_VBAN_PORT=6980\n", "STRIH_PROGRAM_VBAN_PORT=none\n", "1024..65535"),
    ("stream-pp", "STRIH_PROGRAM_VBAN_RESERVE_MS=40\n", "STRIH_PROGRAM_VBAN_RESERVE_MS=9\n", "10..500"),
    ("stream-pp", "STRIH_PROGRAM_VBAN_RESERVE_MS=40\n", "STRIH_PROGRAM_VBAN_RESERVE_MS=501\n", "10..500"),
    ("stream-pp", "STRIH_PROGRAM_VBAN_RESERVE_MS=40\n", "STRIH_PROGRAM_VBAN_RESERVE_MS=040\n", "10..500"),
    # issue 1439 phase 2: a strih box declares all four program facts or none (both strih boxes declare them)
    ("strih-pp", "STRIH_PROGRAM_VBAN_STREAMS=strih-obs\n", "STRIH_PROGRAM_VBAN_STREAMS=none\n", "strih role"),
    ("strih-pp", "STRIH_PROGRAM_VBAN_PORT=6981\n", "STRIH_PROGRAM_VBAN_PORT=none\n", "strih role"),
])
def test_the_loader_refuses_a_wrong_program_vban(tmp_path, box, old, new, word):
    d = _boxes_with(tmp_path, box, old, new)
    r = _bash('strih_box_load "$1"', box, env={"STRIH_BOXES_DIR": str(d)})
    assert r.returncode != 0
    assert "STRIH_PROGRAM_VBAN" in r.stderr and word in r.stderr, r.stderr


# issue 1462: the OBS program-audio input is named per box (the SNV stream tooling keys on `mbc`, the
# ported PP collection calls it `Zvuk z mixu`), so the name is a box fact, never a role constant.
@pytest.mark.parametrize("box,want", [("stream-pp", "Zvuk z mixu"), ("stream-snv", "mbc"),
                                      ("strih-snv", "ASIO zvuk"), ("strih-pp", "ASIO zvuk")])
def test_each_box_names_its_program_audio_input(box, want):
    r = _bash('strih_box_load "$1"\nprintf "%s" "$(strih_lx_program_audio_input)"', box)
    assert r.returncode == 0, r.stderr
    assert r.stdout == want


@pytest.mark.parametrize("box,old,new", [
    ("stream-pp", "STRIH_PROGRAM_AUDIO_INPUT=Zvuk z mixu\n", "STRIH_PROGRAM_AUDIO_INPUT=none\n"),
    ("stream-snv", "STRIH_PROGRAM_AUDIO_INPUT=mbc\n", "STRIH_PROGRAM_AUDIO_INPUT= mbc\n"),
    ("stream-snv", "STRIH_PROGRAM_AUDIO_INPUT=mbc\n", "STRIH_PROGRAM_AUDIO_INPUT=mbc/x\n"),
    ("stream-snv", "STRIH_PROGRAM_AUDIO_INPUT=mbc\n", "STRIH_PROGRAM_AUDIO_INPUT=%s\n" % ("m" * 65)),
    ("strih-pp", "STRIH_PROGRAM_AUDIO_INPUT=ASIO zvuk\n", "STRIH_PROGRAM_AUDIO_INPUT=none\n"),
])
def test_the_loader_refuses_a_wrong_program_audio_input(tmp_path, box, old, new):
    d = _boxes_with(tmp_path, box, old, new)
    r = _bash('strih_box_load "$1"', box, env={"STRIH_BOXES_DIR": str(d)})
    assert r.returncode != 0
    assert "STRIH_PROGRAM_AUDIO_INPUT" in r.stderr, r.stderr


def _header_define(name):
    m = re.search(r"#define\s+%s\s+([0-9]+)" % name, HEADER.read_text())
    assert m, name
    return int(m.group(1))


def test_the_reserve_clamp_is_the_plugins_own_everywhere():
    lo, hi = _header_define("VBAN_RECV_RESERVE_MS_MIN"), _header_define("VBAN_RECV_RESERVE_MS_MAX")
    r = _bash('printf "%s %s" "$STRIH_BOX_VBAN_RESERVE_MS_MIN" "$STRIH_BOX_VBAN_RESERVE_MS_MAX"')
    assert r.stdout == "%d %d" % (lo, hi)
    assert (PAV.RESERVE_MS_MIN, PAV.RESERVE_MS_MAX) == (lo, hi)
    assert PAV.RESERVE_MS_DEFAULT == _header_define("VBAN_RECV_RESERVE_MS_DEFAULT")


def test_the_source_kind_is_the_vendored_plugin_id_everywhere():
    prefix = re.search(r'set\(ID_PREFIX "([^"]+)"\)', VBAN_CMAKE.read_text()).group(1)
    assert '.id = ID_PREFIX "source",' in VBAN_SOURCE_C.read_text()
    assert PAV.VBAN_SOURCE_KIND == prefix + "source" == VBAN_KIND
    r = _bash('printf "%s" "$STRIH_PROGRAM_VBAN_KIND"')
    assert r.stdout == VBAN_KIND
    assert VBAN_KIND in _port().LINUX_INPUT_KINDS


# --- the one source definition + the manifest ------------------------------------------------------------

def test_vban_source_settings_accepts_the_facts_and_refuses_the_rest():
    assert PAV.vban_source_settings(6980, "stream", 40) == {
        "port": 6980, "stream_name": "stream", "ip_from": "", "receive_buffer_ms": 40}
    for bad in ((80, "stream", 40), (6980, "", 40), (6980, "a" * 17, 40), (6980, "st ream", 40),
                (6980, "stream", 9), (6980, "stream", 501), (True, "stream", 40), ("6980", "stream", 40)):
        with pytest.raises(ValueError):
            PAV.vban_source_settings(*bad)


def _manifest(box, boxes=None):
    r = _bash('strih_box_load "$1"\nobs_box_seed_manifest_json', box,
              env={"STRIH_BOXES_DIR": boxes} if boxes else None)
    assert r.returncode == 0, r.stderr
    return r.stdout


def test_the_stream_manifest_carries_the_vban_source_settings():
    # stream-pp's VBAN rollback shape (issue 1536 moved its program to Dante)
    text = _manifest("stream-pp", fk.pp_pre_1536_boxes_dir())
    d = json.loads(text)
    assert d["program_audio_vban"] == {"port": 6980, "stream_name": "stream", "receive_buffer_ms": 40}
    assert d["program_audio_input"] == "Zvuk z mixu"
    assert PAV.parse_program_audio_vban(text) == PAV.vban_source_settings(6980, "stream", 40)


def test_the_stream_snv_manifest_switches_mbc_to_its_dante_device():
    # issue 1495: the program over Dante (the device stream-snv-obs, issue 1570), the input keeps its name `mbc`
    text = _manifest("stream-snv")
    d = json.loads(text)
    assert d["program_audio_input"] == "mbc"
    assert d["program_audio_dante"] == {"device": "stream-snv-obs"} and "program_audio_vban" not in d
    assert PAV.parse_program_audio_vban(text) == PAV.DANTE_SEED
    assert PAV.program_audio_want(PAV.parse_program_audio_vban(text), "x", {})[0] == PAV.DANTE_SOURCE_KIND


def test_the_stream_snv_vban_rollback_manifest_names_mbc_on_the_vban_source():
    r = _bash('strih_box_load "$1"\nobs_box_seed_manifest_json', "stream-snv",
              env={"STRIH_BOXES_DIR": fk.pre_1495_boxes_dir()})
    assert r.returncode == 0, r.stderr
    d = json.loads(r.stdout)
    assert d["program_audio_input"] == "mbc"
    # R 80 ms: mbc's gaps reached 52 ms under production load (issue 1439 finding 6348583939)
    assert d["program_audio_vban"] == {"port": 6980, "stream_name": "stream", "receive_buffer_ms": 80}


def test_a_hub_fed_strih_manifest_carries_no_vban_block(tmp_path):
    # issue 1439 phase 2: both strih boxes take their console's VBAN (tests/python/test_strih_role_vban_1439.py)
    r = _bash('strih_box_load "$1"\nobs_box_seed_manifest_json', "strih-pp",
              env={"STRIH_BOXES_DIR": str(_hub_fed_boxes(tmp_path))})
    assert r.returncode == 0, r.stderr
    text = r.stdout
    assert "program_audio_vban" not in text
    assert PAV.parse_program_audio_vban(text) is None


@pytest.mark.parametrize("text", ['{"program_audio_vban": 5}', '{"program_audio_vban": {"port": 6980}}',
                                  '{"program_audio_vban": {"port": 6980, "stream_name": "x", "receive_buffer_ms": 2}}'])
def test_a_malformed_vban_block_raises_never_reads_as_pulse(text):
    with pytest.raises(ValueError):
        PAV.parse_program_audio_vban(text)


# --- the seeder ------------------------------------------------------------------------------------------

class FakeObs:
    """An OBS with one program-audio input of KIND in scenes PRO (visible) and POST (hidden).

    SetInputName, RemoveInput and CreateInput change what GetInputList lists, like OBS: a replace renames
    the old input aside (issue 1495); after a RemoveInput of it the aside input stays listed for
    REMOVAL_LAG more GetInputList reads (a holder still has a reference), and the first REFUSE_CREATE
    CreateInput calls are refused (an error answer, nothing created)."""

    def __init__(self, kind="pulse_input_capture", kinds=(VBAN_KIND,), settings=None, present=True,
                 removal_lag=0, refuse_create=0):
        self.calls = []
        self.kind, self.kinds, self.settings, self.present = kind, list(kinds), settings or {}, present
        self.removal_lag, self.refuse_create, self.still_listed = removal_lag, refuse_create, 0
        self.aside, self.aside_kind, self.aside_removed = None, None, False

    def req(self, t, d=None, ignore_err=False):
        self.calls.append((t, d))
        if t == "GetInputList":
            inputs = [{"inputName": "Zvuk z mixu", "inputKind": self.kind}] if self.present else []
            if self.aside:
                inputs.append({"inputName": self.aside, "inputKind": self.aside_kind})
                if self.aside_removed:
                    if self.still_listed:
                        self.still_listed -= 1
                    else:
                        self.aside = None
            return {"inputs": inputs}
        if t == "SetInputName":
            if d["inputName"] == "Zvuk z mixu" and self.present and not self.aside:
                self.aside, self.aside_kind, self.present = d["newInputName"], self.kind, False
            elif d["inputName"] == self.aside and d["newInputName"] == "Zvuk z mixu" and not self.present:
                self.present, self.kind, self.aside = True, self.aside_kind, None
            return {}
        if t == "RemoveInput":
            if d["inputName"] == self.aside and not self.aside_removed:
                self.aside_removed, self.still_listed = True, self.removal_lag
            return {}
        if t == "CreateInput":
            if self.present or self.refuse_create:
                self.refuse_create = max(0, self.refuse_create - 1)
                return {}
            self.present, self.kind = True, d["inputKind"]
            return {"sceneItemId": 7}
        if t == "GetInputKindList":
            return {"inputKinds": self.kinds}
        if t == "GetSceneList":
            return {"currentProgramSceneName": "PRO",
                    "scenes": [{"sceneName": "POST"}, {"sceneName": "PRO"}, {"sceneName": "PRE"}]}
        if t == "GetSceneItemList":
            held = {"PRO": True, "POST": False}
            if d["sceneName"] in held:
                return {"sceneItems": [{"sourceName": "Zvuk z mixu", "sceneItemEnabled": held[d["sceneName"]]}]}
            return {"sceneItems": []}
        if t == "GetInputSettings":
            return {"inputSettings": self.settings}
        answers = {"GetInputVolume": {"inputVolumeMul": 0.5}, "GetInputMute": {"inputMuted": True},
                   "GetInputAudioMonitorType": {"monitorType": "OBS_MONITORING_TYPE_NONE"},
                   "GetInputAudioTracks": {"inputAudioTracks": {"1": True, "2": False}},
                   "GetInputAudioBalance": {"inputAudioBalance": 0.25},
                   "GetInputAudioSyncOffset": {"inputAudioSyncOffset": 120},
                   "GetSourceFilterList": {"filters": [
                       {"filterName": "Limiter", "filterKind": "limiter_filter", "filterIndex": 1,
                        "filterEnabled": False, "filterSettings": {"threshold": -6.0}},
                       {"filterName": "Gain", "filterKind": "gain_filter", "filterIndex": 0,
                        "filterEnabled": True, "filterSettings": {"db": 3.0}}]},
                   "CreateSceneItem": {"sceneItemId": 9}}
        return answers.get(t, {})

    def writes(self):
        return [(t, d) for t, d in self.calls if not t.startswith("Get")]


VBAN = PAV.vban_source_settings(6980, "stream", 40)


def test_a_pulse_input_becomes_the_vban_source_keeping_the_operator_state():
    s = _scenes()
    obs = FakeObs()
    res = s.seed_program_audio_input(obs, "Zvuk z mixu", VBAN)
    assert res == "replaced (was pulse_input_capture; kept in 2 scene(s))"
    kinds = [t for t, _ in obs.calls]
    for t in ("GetSceneItemList", "GetInputVolume", "GetInputMute", "GetInputAudioMonitorType",
              "GetInputAudioTracks", "GetInputAudioBalance", "GetInputAudioSyncOffset", "GetSourceFilterList"):
        assert kinds.index(t) < kinds.index("SetInputName"), t
    w = obs.writes()
    # issue 1495: the old input is renamed aside first, never removed before the new one exists
    assert w[0] == ("SetInputName", {"inputName": "Zvuk z mixu", "newInputName": "Zvuk z mixu (seed replace 1)"})
    assert w[1] == ("CreateInput", {"sceneName": "POST", "inputName": "Zvuk z mixu", "inputKind": VBAN_KIND,
                                    "inputSettings": VBAN, "sceneItemEnabled": False})
    assert w[2] == ("CreateSceneItem", {"sceneName": "PRO", "sourceName": "Zvuk z mixu", "sceneItemEnabled": False})
    # the old input goes only after the new one carries the state; then PRO's item is shown, POST's
    # (hidden before) stays hidden
    removed = w.index(("RemoveInput", {"inputName": "Zvuk z mixu (seed replace 1)"}))
    assert w[removed + 1] == ("SetSceneItemEnabled", {"sceneName": "PRO", "sceneItemId": 9,
                                                      "sceneItemEnabled": True}), "shown right after the remove"
    assert [t for t, _ in w[removed + 2:]] == ["SetInputAudioMonitorType"], \
        "only the headphone outputs (monitoring, audio monitor filters) wait for the old input to go"
    assert not any(t == "SetSceneItemEnabled" and d["sceneName"] == "POST" for t, d in w)
    rest = w[3:removed] + w[removed + 2:]
    assert ("SetInputVolume", {"inputName": "Zvuk z mixu", "inputVolumeMul": 0.5}) in rest
    assert ("SetInputMute", {"inputName": "Zvuk z mixu", "inputMuted": True}) in rest
    assert ("SetInputAudioMonitorType", {"inputName": "Zvuk z mixu", "monitorType": "OBS_MONITORING_TYPE_NONE"}) in rest
    assert ("SetInputAudioTracks", {"inputName": "Zvuk z mixu", "inputAudioTracks": {"1": True, "2": False}}) in rest
    assert ("SetInputAudioBalance", {"inputName": "Zvuk z mixu", "inputAudioBalance": 0.25}) in rest
    assert ("SetInputAudioSyncOffset", {"inputName": "Zvuk z mixu", "inputAudioSyncOffset": 120}) in rest
    filters = [d for t, d in rest if t == "CreateSourceFilter"]
    assert [f["filterName"] for f in filters] == ["Gain", "Limiter"], "filters in their index order"
    assert filters[1] == {"sourceName": "Zvuk z mixu", "filterName": "Limiter", "filterKind": "limiter_filter",
                          "filterSettings": {"threshold": -6.0}}
    assert ("SetSourceFilterEnabled", {"sourceName": "Zvuk z mixu", "filterName": "Limiter",
                                       "filterEnabled": False}) in rest
    assert not any(t == "SetSourceFilterEnabled" and d["filterName"] == "Gain" for t, d in rest)


def test_a_kind_obs_has_not_loaded_never_removes_the_input():
    s = _scenes()
    obs = FakeObs(kinds=("pulse_input_capture",))
    res = s.seed_program_audio_input(obs, "Zvuk z mixu", VBAN)
    assert res.startswith("kept pulse_input_capture") and "obs-vban" in res
    assert obs.writes() == []


def test_an_unanswered_kind_list_never_removes_the_input():
    s = _scenes()
    obs = FakeObs(kinds=())
    obs.kinds = None
    assert s.seed_program_audio_input(obs, "Zvuk z mixu", VBAN).startswith("kept ")
    assert obs.writes() == []


def test_a_matching_vban_input_is_left_alone():
    s = _scenes()
    obs = FakeObs(kind=VBAN_KIND, settings={"port": 6980, "stream_name": "stream", "receive_buffer_ms": 40})
    assert s.seed_program_audio_input(obs, "Zvuk z mixu", VBAN) == "matched"
    assert obs.writes() == []


def test_the_operator_settings_of_a_vban_input_win_and_are_named():
    s = _scenes()
    obs = FakeObs(kind=VBAN_KIND, settings={"port": 6980, "stream_name": "stream", "receive_buffer_ms": 60})
    res = s.seed_program_audio_input(obs, "Zvuk z mixu", VBAN)
    assert res.startswith("matched (the operator's settings differ from the box facts")
    assert "receive_buffer_ms 60 != 40" in res
    assert obs.writes() == []


def test_an_absent_input_is_created_as_the_vban_source():
    s = _scenes()
    obs = FakeObs(present=False)
    assert s.seed_program_audio_input(obs, "Zvuk z mixu", VBAN) == "created"
    assert obs.writes() == [("CreateInput", {"sceneName": "PRO", "inputName": "Zvuk z mixu",
                                             "inputKind": VBAN_KIND, "inputSettings": VBAN})]


def _no_sleep(monkeypatch):
    slept = []
    monkeypatch.setattr("time.sleep", slept.append)
    return slept


def _restored(obs):
    return [t for t, _ in obs.calls if t in ("SetInputVolume", "SetInputMute", "SetInputAudioSyncOffset",
                                             "CreateSourceFilter", "CreateSceneItem")]


def test_an_old_input_that_lingers_a_moment_after_its_remove_is_waited_for(monkeypatch):
    # review round 1 / issue 1495: a removed source can stay listed for a moment; the replace no longer
    # needs its name (it was renamed aside), the seed only waits, bounded, to report it gone
    s = _scenes()
    slept = _no_sleep(monkeypatch)
    obs = FakeObs(removal_lag=3)
    res = s.seed_program_audio_input(obs, "Zvuk z mixu", VBAN)
    assert res == "replaced (was pulse_input_capture; kept in 2 scene(s))"
    assert obs.present and obs.kind == VBAN_KIND and obs.aside is None
    assert [t for t, _ in obs.calls].count("CreateInput") == 1, "created once"
    assert slept and sum(slept) <= 3.0
    assert "SetInputVolume" in _restored(obs)


def test_a_refused_create_is_tried_once_more(monkeypatch):
    s = _scenes()
    _no_sleep(monkeypatch)
    obs = FakeObs(refuse_create=1)
    res = s.seed_program_audio_input(obs, "Zvuk z mixu", VBAN)
    assert res == "replaced (was pulse_input_capture; kept in 2 scene(s))"
    assert obs.present and obs.kind == VBAN_KIND
    assert [t for t, _ in obs.calls].count("CreateInput") == 2


def test_a_create_obs_keeps_refusing_is_a_loud_failure_never_replaced(monkeypatch):
    s = _scenes()
    _no_sleep(monkeypatch)
    obs = FakeObs(refuse_create=9)
    res = s.seed_program_audio_input(obs, "Zvuk z mixu", VBAN)
    assert res.startswith("replace FAILED (was pulse_input_capture)"), res
    assert "no 'Zvuk z mixu' input" in res and "restart OBS" in res
    assert "kept the old input (renamed back" in res, res
    assert [t for t, _ in obs.calls].count("CreateInput") == 2, "one retry, never a loop"
    assert _restored(obs) == [], "nothing is put back onto an input that does not exist"
    assert "RemoveInput" not in [t for t, _ in obs.calls], "the old input is never removed"
    assert obs.present and obs.kind == "pulse_input_capture" and obs.aside is None


def test_a_removal_obs_never_applies_is_bounded_and_named(monkeypatch):
    # issue 1495: the new input already carries the state; an old one a holder keeps is only named
    s = _scenes()
    slept = _no_sleep(monkeypatch)
    obs = FakeObs(removal_lag=10_000)
    res = s.seed_program_audio_input(obs, "Zvuk z mixu", VBAN)
    assert res.startswith("replaced (was pulse_input_capture; kept in 2 scene(s))"), res
    assert "still lingers as 'Zvuk z mixu (seed replace 1)'" in res
    assert sum(slept) <= 3.5, "one bounded wait, never an endless one"
    assert [t for t, _ in obs.calls].count("RemoveInput") == 1
    assert obs.present and obs.kind == VBAN_KIND


def test_an_absent_input_obs_refuses_to_create_is_named(monkeypatch):
    s = _scenes()
    _no_sleep(monkeypatch)
    obs = FakeObs(present=False, refuse_create=9)
    res = s.seed_program_audio_input(obs, "Zvuk z mixu", VBAN)
    assert res.startswith("create FAILED"), res
    assert "no 'Zvuk z mixu' input" in res
    assert [t for t, _ in obs.calls].count("CreateInput") == 2
    assert "RemoveInput" not in [t for t, _ in obs.calls], "a create never removes anything"


def test_without_vban_the_seed_stays_the_pulse_capture():
    s = _scenes()
    obs = FakeObs(kind="pulse_input_capture")
    assert s.seed_program_audio_input(obs, "Zvuk z mixu") == "matched"
    obs = FakeObs(kind="wasapi_input_capture")
    s.seed_program_audio_input(obs, "Zvuk z mixu")
    created = [d for t, d in obs.calls if t == "CreateInput"][0]
    assert created["inputKind"] == "pulse_input_capture"
    assert not any(t == "GetInputKindList" for t, _ in obs.calls), "the pulse capture is always built in"


def test_an_unreadable_vban_block_leaves_the_input_untouched():
    s = _scenes()
    obs = FakeObs()
    res = s.bootstrap(obs, [], studio=False, update_only=True, audio_name="Zvuk z mixu",
                      audio_vban="program_audio_vban is not an object")
    assert res["Zvuk z mixu"].startswith("untouched: the manifest's program_audio_vban is unreadable")
    assert not any(t in ("RemoveInput", "CreateInput") for t, _ in obs.calls)


def test_main_hands_the_manifest_vban_to_the_bootstrap():
    src = (SCRIPTS / "strih_scenes.py").read_text()
    assert "audio_vban = parse_program_audio_vban(manifest_text)" in src
    assert "audio_vban=audio_vban)" in src


# --- the collection port ---------------------------------------------------------------------------------

@pytest.mark.parametrize("box", ["stream-pp", "strih-pp"])
def test_each_pp_preset_is_its_box_facts(box):
    # issue 1439: stream-pp takes lv1's `stream`, strih-pp (24.10.2026) lv1's `strih-obs`, both into the
    # obs-vban source; the port converts the program input exactly as the launch seed does
    # issue 1536: the PP boxes take Dante now; the preset (a one-time collection import, its collections
    # exist) keeps the VBAN rollback shape, and the launch seed switches the input to dante_input
    pre = {"STRIH_BOXES_DIR": fk.pp_pre_1536_boxes_dir()}
    r = _bash('strih_box_load "$1"\nprintf "%s %s %s" "$(strih_lx_program_vban_port)" '
              '"$(strih_lx_program_vban_streams)" "$(strih_lx_program_vban_reserve_ms)"', box, env=pre)
    port, stream, ms = r.stdout.split()
    n = _bash('strih_box_load "$1"\nprintf "%s" "$(strih_lx_program_audio_input)"', box, env=pre)
    assert n.returncode == 0 and _port().PRESETS[box]["program_audio_input"] == n.stdout
    assert _port().PRESETS[box]["program_audio_vban"] == {
        "port": int(port), "stream_name": stream, "receive_buffer_ms": int(ms)}


def _vban_coll(audio_name):
    item = lambda n: {"name": n, "visible": True}  # noqa: E731
    return {"name": "x", "scene_order": [{"name": "PRO"}], "sources": [
        {"name": "PRO", "id": "scene", "versioned_id": "scene",
         "settings": {"items": [item(audio_name), item("Old VBAN")]}},
        {"name": audio_name, "id": "wasapi_input_capture", "versioned_id": "wasapi_input_capture", "settings": {}},
        {"name": "Old VBAN", "id": VBAN_KIND, "versioned_id": VBAN_KIND,
         "settings": {"port": 6980, "stream_name": "fohabl"}}]}


@pytest.mark.parametrize("preset,audio", [("stream-pp", "Zvuk z mixu"), ("strih-pp", "ASIO zvuk")])
def test_a_ported_vban_source_other_than_the_program_input_is_dropped(preset, audio):
    # review round 2: the Linux strih bundle loads obs-vban now, so a dormant Windows VBAN source would
    # come alive on the Linux box and bind a UDP port the intercom hub (6980 on a strih box) or the
    # program source needs; only the program input the preset converts may be a VBAN source
    m = _port()
    out, rep = m.port(_vban_coll(audio), m.preset_options(preset))
    names = {s["name"]: s["id"] for s in out["sources"]}
    assert "Old VBAN" not in names, rep
    assert any(r.startswith('DROP source "Old VBAN"') and "UDP port" in r for r in rep), rep
    assert names[audio] == VBAN_KIND, names


def test_keep_kind_keeps_a_ported_vban_source():
    m = _port()
    o = m.preset_options("strih-pp")
    o["keep_kinds"] = [VBAN_KIND]
    out, rep = m.port(_vban_coll("ASIO zvuk"), o)
    assert "Old VBAN" in {s["name"] for s in out["sources"]}, rep


@pytest.mark.parametrize("arg", ["6980:stream", "x:stream:40", "6980:stream:9"])
def test_a_malformed_program_audio_vban_refuses(tmp_path, arg):
    inp = tmp_path / "in.json"
    inp.write_text(json.dumps({"name": "x", "sources": [
        {"name": "Zvuk z mixu", "id": "wasapi_input_capture", "versioned_id": "wasapi_input_capture",
         "settings": {}}]}))
    m = _port()
    rc = m.main([str(inp), str(tmp_path / "out.json"), "--preset", "stream-pp", "--all-scenes",
                 "--program-audio-vban", arg])
    assert rc == 2
    assert not (tmp_path / "out.json").exists()


# --- setup-strih step 13 on the stream role: no hub, a present one moved aside -----------------------------

def _fake_systemctl(tmp_path, active, enabled, fail=""):
    stub = tmp_path / "stub"
    stub.mkdir(exist_ok=True)
    log = tmp_path / "systemctl.log"
    f = stub / "systemctl"
    f.write_text('#!/bin/bash\necho "$*" >> "%s"\n'
                 'case "$1" in\n'
                 '  is-active) [ "$2" = --quiet ] || echo %s; [ %s = active ] ;;\n'
                 '  is-enabled) [ "$2" = --quiet ] || echo %s; [ %s = enabled ] ;;\n'
                 '  %s) exit 1 ;;\n'
                 '  *) exit 0 ;;\n'
                 'esac\n' % (log, active, active, enabled, enabled, fail or "never-fails"))
    f.chmod(0o755)
    return stub, log


def _hub_env(tmp_path):
    return {"STRIH_HUB_UNIT_FILE": str(tmp_path / "etc/systemd/system/intercom-hub.service"),
            "STRIH_HUB_DROPIN_DIR": str(tmp_path / "etc/systemd/system/intercom-hub.service.d"),
            "STRIH_HUB_BIN": str(tmp_path / "usr/local/bin/intercom-hub"),
            "STRIH_HUB_CONFIG_DIR": str(tmp_path / "etc/intercom-hub"),
            "STRIH_HUB_ASIDE_DIR": str(tmp_path / "aside")}


def _plant_hub(tmp_path):
    e = _hub_env(tmp_path)
    Path(e["STRIH_HUB_UNIT_FILE"]).parent.mkdir(parents=True)
    Path(e["STRIH_HUB_UNIT_FILE"]).write_text("[Unit]\n")
    Path(e["STRIH_HUB_DROPIN_DIR"]).mkdir()
    (Path(e["STRIH_HUB_DROPIN_DIR"]) / "ndi-discovery.conf").write_text("[Service]\n")
    Path(e["STRIH_HUB_BIN"]).parent.mkdir(parents=True)
    Path(e["STRIH_HUB_BIN"]).write_text("bin")
    Path(e["STRIH_HUB_CONFIG_DIR"]).mkdir(parents=True)
    (Path(e["STRIH_HUB_CONFIG_DIR"]) / "intercom.toml").write_text("x")
    return e


def test_remove_stops_disables_then_moves_every_hub_file_aside(tmp_path):
    e = _plant_hub(tmp_path)
    stub, log = _fake_systemctl(tmp_path, "active", "enabled")
    r = _bash("strih_intercom_hub_remove", env=e, path_prefix=stub)
    assert r.returncode == 0, r.stderr
    calls = log.read_text().splitlines()
    assert calls.index("stop intercom-hub") < calls.index("disable intercom-hub") < calls.index("daemon-reload")
    for k in ("STRIH_HUB_UNIT_FILE", "STRIH_HUB_DROPIN_DIR", "STRIH_HUB_BIN", "STRIH_HUB_CONFIG_DIR"):
        assert not os.path.lexists(e[k]), k
    moved = list((tmp_path / "aside").glob("*" + str(tmp_path) + "/etc/intercom-hub/intercom.toml"))
    assert len(moved) == 1 and moved[0].read_text() == "x", "moved aside, never deleted"
    assert r.stdout.count("moved ") == 4


def test_remove_is_a_no_op_on_a_box_without_a_hub(tmp_path):
    e = _hub_env(tmp_path)
    stub, log = _fake_systemctl(tmp_path, "inactive", "disabled")
    r = _bash("strih_intercom_hub_remove", env=e, path_prefix=stub)
    assert r.returncode == 0, r.stderr
    assert "nothing to remove" in r.stdout
    calls = log.read_text().splitlines()
    assert not any(c.startswith(("stop", "disable", "daemon-reload")) for c in calls), calls
    assert not (tmp_path / "aside").exists()


@pytest.mark.parametrize("state", ["activating", "reloading", "deactivating"])
def test_a_hub_in_transition_is_stopped_before_its_files_move(tmp_path, state):
    # review round 1: `is-active --quiet` is true for "active" only, so a crash-looping hub
    # (activating, auto-restart: stream-pp's 243/CREDENTIALS loop of 11.10.2026) or one still shutting
    # down kept its unit loaded while its files moved away; a dying one can still hold UDP 6980
    e = _plant_hub(tmp_path)
    stub, log = _fake_systemctl(tmp_path, state, "enabled")
    r = _bash("strih_intercom_hub_remove", env=e, path_prefix=stub)
    assert r.returncode == 0, r.stderr
    calls = log.read_text().splitlines()
    assert "stop intercom-hub" in calls, calls
    assert calls.index("stop intercom-hub") < calls.index("daemon-reload")
    assert ("stopped intercom-hub.service (%s" % state) in r.stdout, r.stdout


@pytest.mark.parametrize("state", ["inactive", "failed"])
def test_a_hub_that_is_not_running_is_never_stopped(tmp_path, state):
    e = _plant_hub(tmp_path)
    stub, log = _fake_systemctl(tmp_path, state, "enabled")
    r = _bash("strih_intercom_hub_remove", env=e, path_prefix=stub)
    assert r.returncode == 0, r.stderr
    assert "stop intercom-hub" not in log.read_text().splitlines()
    assert not os.path.lexists(e["STRIH_HUB_UNIT_FILE"])


def test_a_failed_stop_moves_nothing(tmp_path):
    e = _plant_hub(tmp_path)
    stub, _log = _fake_systemctl(tmp_path, "active", "enabled", fail="stop")
    r = _bash("strih_intercom_hub_remove || echo RC=$?", env=e, path_prefix=stub)
    assert "RC=1" in r.stdout and "could not stop" in r.stderr
    assert os.path.exists(e["STRIH_HUB_UNIT_FILE"])


def test_setup_step_13_removes_the_hub_on_the_stream_role(tmp_path):
    s = SETUP.read_text()
    a = s.index('if WHY="$(obs_box_step_applies 13)"; then', s.index('step 13 "'))
    block = s[a:s.index("\nfi\n", s.index("strih_intercom_hub_remove ||", a)) + 4]
    e = _plant_hub(tmp_path)
    stub, log = _fake_systemctl(tmp_path, "active", "enabled")
    body = ('fail() { echo "FAIL $*"; exit 1; }\nwarn() { echo "WARN $*"; }\nstrih_box_load stream-pp\n'
            'HERE=/nonexistent\n' + block)
    r = _bash(body, env=e, path_prefix=stub)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "SKIP: the stream role runs no intercom hub" in r.stdout
    assert not os.path.lexists(e["STRIH_HUB_UNIT_FILE"])
    assert "enable intercom-hub" not in log.read_text()


def test_every_hub_dropin_is_written_in_step_13s_hub_branch_only():
    # review round 1: the hub's two drop-ins are written by the hub's own step, inside its ONE role gate,
    # so the stream role writes none and no other step carries a crammed one-line gate of its own
    s = SETUP.read_text()
    assert len(s.splitlines()) <= 1000
    step13 = s[s.index('step 13 "'):s.index('step 14 "')]
    gate = step13.index('if WHY="$(obs_box_step_applies 13)"; then')
    other = step13.index("\nelse\n", gate)
    for write in ('ndi_discovery_dropin_content > "$NDI_DISCOVERY_INTERCOM_DROPIN"',
                  '> /etc/systemd/system/intercom-hub.service.d/10-local-audio.conf'):
        assert s.count(write) == 1, write
        assert gate < step13.index(write) < other, write
    assert "if obs_box_step_applies 13 >/dev/null; then" not in s
    assert gate < step13.index("strih_intercom_hub_binary_install") \
        < step13.index('install -Dm644 "${IH_BUNDLE}/intercom-hub.service"') < other \
        < step13.index("strih_intercom_hub_remove ||")


def test_setup_installs_the_vban_module_next_to_the_seeder():
    s = SETUP.read_text()
    assert 'install -m 0644 "${HERE}/program_audio_vban.py" /usr/local/bin/program_audio_vban.py' in s


def test_the_role_table_skips_the_hub_on_the_stream_role_only():
    body = 'strih_box_load "$1"\nif WHY="$(obs_box_step_applies 13)"; then echo RUN; else echo "SKIP $WHY"; fi'
    assert _bash(body, "strih-snv").stdout.strip() == "RUN"
    assert _bash(body, "strih-pp").stdout.strip() == "RUN"
    out = _bash(body, "stream-pp").stdout.strip()
    assert out.startswith("SKIP the stream role runs no intercom hub") and "issue 1439" in out


# --- verify-strih item 9 on the stream role: the obs-vban source ---------------------------------------------

LINE = ("12:00:00.000: [obs-vban] obs-vban receive: received=%d lost=%d late=0 re_anchors=%d silence_ms=0.0 "
        "max_late_ms=-34.7 sender_ppm=+1.400 phase_ms=+0.01 fit=locked emit_late_ms=-28.0 emit_missed=%d "
        "receive_buffer_ms=%d rate=48000 ch=2 port=%d stream='%s' source='%s'\n")


def _line(received, port=6980, stream="stream", r=40, lost=0, re_anchors=0, source="Zvuk z mixu", missed=0):
    return LINE % (received, lost, re_anchors, missed, r, port, stream, source)


def _grade(tmp_path, log_text, kind=VBAN_KIND, append=None, box="stream-pp"):
    # stream-snv: its VBAN rollback shape (issue 1495)
    log = tmp_path / "obs.txt"
    log.write_text(log_text)
    kf = tmp_path / "kind"
    kf.write_text(kind)
    later = ""
    if append is not None:
        (tmp_path / "later.txt").write_text(append)
        later = '( sleep 0.3; cat "$2" >> "$1" ) &\n'
    body = ('ok() { echo "PASS $1"; }\nbad() { echo "FAIL $1"; }\nnote() { echo "NOTE $1"; }\n'
            'strih_box_load "$3"\n' + later + 'strih_program_vban_grade /nonexistent 127.0.0.1 "$1"\nwait')
    r = _bash(body, log, tmp_path / "later.txt", box,
              env={"STRIH_PROGRAM_VBAN_KIND_FILE": str(kf), "STRIH_PROGRAM_VBAN_CHANNELS_FILE": str(_ok_channels(tmp_path)), "STRIH_PROGRAM_VBAN_WAIT_S": "1" if append else "0",
                   "STRIH_BOXES_DIR": fk.pre_1495_boxes_dir()})
    assert r.returncode == 0, r.stderr
    return r.stdout.splitlines()


def _rows(rows, verdict):
    return [r for r in rows if r.startswith(verdict)]


def test_a_live_vban_source_passes(tmp_path):
    rows = _grade(tmp_path, _line(100), append=_line(2000))
    assert not _rows(rows, "FAIL") and not _rows(rows, "NOTE"), rows
    assert any("is the obs-vban receive source" in r for r in rows)
    assert any("receiving stream 'stream' on UDP 6980: received 100 -> 2000" in r for r in rows), rows


def test_stream_snv_grades_its_mbc_input(tmp_path):
    # issue 1462: the grader reads the input the box names (stream-snv: `mbc`), never the PP name
    rows = _grade(tmp_path, _line(100, source="mbc", r=80), append=_line(2000, source="mbc", r=80),
                  box="stream-snv")
    assert not _rows(rows, "FAIL") and not _rows(rows, "NOTE"), rows
    assert any("OBS 'mbc' is the obs-vban receive source" in r for r in rows), rows
    assert any("receiving stream 'stream' on UDP 6980: received 100 -> 2000" in r for r in rows), rows


def test_a_frozen_fit_is_a_note(tmp_path):
    # issue 1439 round 4: packets in time but off the line no longer re-anchor; the fit then holds
    # its last rate + level and the status line says fit=frozen -- verify names it
    frozen = _line(100).replace(" fit=locked ", " fit=frozen ")
    rows = _grade(tmp_path, frozen, append=frozen.replace("received=100", "received=2000"))
    assert not _rows(rows, "FAIL"), rows
    assert any(r.startswith("NOTE") and "FROZEN" in r for r in rows), rows


def test_no_new_packet_is_a_note_never_a_pass(tmp_path):
    rows = _grade(tmp_path, _line(100))
    assert not _rows(rows, "FAIL"), rows
    assert any(r.startswith("NOTE") and "none in the last 0 s" in r for r in rows), rows
    assert not any("receiving stream" in r for r in rows)


def test_the_newest_line_of_this_source_is_read(tmp_path):
    text = _line(500) + _line(90000, source="Other VBAN") + _line(600)
    rows = _grade(tmp_path, text, append=_line(700, source="Other VBAN") + _line(800))
    assert any("received 600 -> 800" in r for r in rows), rows


def test_a_pulse_input_fails(tmp_path):
    rows = _grade(tmp_path, _line(100), kind="pulse_input_capture")
    assert any(r.startswith("FAIL") and "'pulse_input_capture', not the obs-vban receive source" in r
               for r in rows), rows


def test_no_status_line_fails_naming_the_port(tmp_path):
    rows = _grade(tmp_path, "12:00:00.000: something else\n")
    assert any(r.startswith("FAIL") and "no obs-vban receive status line" in r and ":6980" in r
               and "'stream'" in r for r in rows), rows


ANCHORED = ("12:00:00.000: [obs-vban] obs-vban receive anchored: source 'Zvuk z mixu' frame=10 rate=48000 "
            "ch=2 receive_buffer_ms=40\n")


def test_a_source_anchored_within_its_first_status_period_is_waited_for(tmp_path):
    # review round 2: the status line comes 10 s after the first packet, so for the first 10 s after
    # an OBS start a sending console read "no VBAN packet since OBS started"; the anchored line proves
    # packets arrive, and the grader waits one period for the status line
    rows = _grade(tmp_path, ANCHORED, append=_line(100))
    assert not _rows(rows, "FAIL"), rows
    assert any("packets received since OBS started" in r or "receiving stream" in r for r in rows), rows


def test_an_anchored_source_that_never_logs_its_status_still_fails(tmp_path):
    rows = _grade(tmp_path, ANCHORED)
    assert any(r.startswith("FAIL") and "no obs-vban receive status line" in r for r in rows), rows


def test_a_bind_failure_fails_naming_the_hub(tmp_path):
    rows = _grade(tmp_path, "12:00:00.000: [obs-vban] Failed to bind port 6980\n")
    assert any(r.startswith("FAIL") and "could not bind UDP 6980" in r and "step 13" in r for r in rows), rows


def test_a_port_or_stream_off_the_facts_fails(tmp_path):
    rows = _grade(tmp_path, _line(100, port=6981, stream="strih"))
    fails = _rows(rows, "FAIL")
    assert any("UDP 6981" in r and "STRIH_PROGRAM_VBAN_PORT" in r for r in fails), rows
    assert any("'strih'" in r and "STRIH_PROGRAM_VBAN_STREAMS" in r for r in fails), rows


def test_an_operator_r_is_a_note(tmp_path):
    rows = _grade(tmp_path, _line(100, r=60), append=_line(200, r=60))
    assert not _rows(rows, "FAIL"), rows
    assert any(r.startswith("NOTE") and "receive_buffer_ms=60" in r and "fact says 40" in r for r in rows), rows


def test_lost_or_re_anchored_audio_is_named(tmp_path):
    rows = _grade(tmp_path, _line(100), append=_line(200, lost=3, re_anchors=1))
    assert any(r.startswith("NOTE") and "lost=3 late=0 re_anchors=1" in r for r in rows), rows


def _line_with(received, lost=0, concealed=0, reordered=0, stale=0, **kw):
    # the status line since ROZHODNUTE 6352253147: stale=, reordered= and concealed= sit before silence_ms=
    return _line(received, lost=lost, **kw).replace(
        " silence_ms=", f" stale={stale} reordered={reordered} concealed={concealed} silence_ms=")


def test_concealed_slots_are_named_with_the_silence_they_left(tmp_path):
    # ROZHODNUTE 6352253147 (b): `lost` counts every slot whose packet was missing at its deadline,
    # `concealed` the ones concealed -- the note says how many of the lost slots went out as silence
    rows = _grade(tmp_path, _line_with(100), append=_line_with(200, lost=3, concealed=2))
    notes = _rows(rows, "NOTE")
    assert any("lost=3 late=0 re_anchors=0" in r and "2 concealed" in r and "1 silence" in r for r in notes), rows


def test_concealed_slots_are_called_lost_never_healthy(tmp_path):
    # ROZHODNUTE 6359382787 (owner 23.10.2026): a concealed slot is a LOST slot -- the note may keep
    # its since-start NOTE semantics, but its wording must say every one of them was lost
    rows = _grade(tmp_path, _line_with(100), append=_line_with(200, lost=3, concealed=2))
    note = next(r for r in _rows(rows, "NOTE") if "lost=3" in r)
    assert "3 slot(s) LOST" in note and "a concealed slot is still lost" in note, note


def test_reordered_packets_are_named_on_the_live_row(tmp_path):
    # ROZHODNUTE 6352253147 (a): a reorder in time plays in its slot -- named on the live row, no note
    rows = _grade(tmp_path, _line_with(100), append=_line_with(2000, reordered=5))
    assert not _rows(rows, "FAIL") and not _rows(rows, "NOTE"), rows
    assert any(r.startswith("PASS") and "reordered=5" in r and "received 100 -> 2000" in r for r in rows), rows


def test_a_slot_handed_after_its_stamp_fails_naming_the_count(tmp_path):
    # issue 1439 review round 5: emit_missed counts the slots the playout worker handed to OBS after
    # their own stamp (it woke later than its 2 ms margin): each one can move the program audio by a
    # whole mix window, the owner's rule -- a FAIL naming the count and where to look
    rows = _grade(tmp_path, _line(100), append=_line(200, missed=3))
    fails = _rows(rows, "FAIL")
    assert any("emit_missed=3" in r and "vban-src-out" in r for r in fails), rows


def test_a_status_line_without_emit_missed_is_not_graded_on_it(tmp_path):
    # a build from before review round 5 writes no emit_missed: nothing to grade, never a FAIL
    old = _line(100).replace(" emit_missed=0", "")
    rows = _grade(tmp_path, old, append=_line(200).replace(" emit_missed=0", ""))
    assert not _rows(rows, "FAIL"), rows


def test_verify_wiring_and_budget():
    v = VERIFY.read_text()
    assert len(v.splitlines()) <= 1000
    item9 = v[v.index("# 9) program audio"):v.index("# 9b)")]
    # issue 1439 phase 2: the obs-vban grade follows the facts (every role), the hub-fed program verdict a
    # box that declares none, the hub-box rows (the dlisten vestibule, the cutters' card leg) every hub box
    # issue 1485: the dispatcher picks the Dante grade on a Dante box, else this obs-vban grade
    assert ('if strih_program_audio_declared; then   # issue 1485: the Dante device strih-obs, else the console\'s VBAN\n'
            '  strih_program_audio_grade "$SCN_BIN" "$WS_HOST" "$LOG"\nelse\n') in item9
    assert item9.index("strih_program_audio_grade") < item9.index("\nelse\n") < item9.index("AUDIO_SINK=0") \
        < item9.index("strih_dlisten_grade") < item9.index("strih_intercom_hub_alsa_leg_grade") \
        < item9.rindex("\nfi\n")
    item16 = v[v.index("# 16) intercom hub unit"):v.index("# 17)")]
    assert item16.index('if ! WHY="$(obs_box_step_applies 13)"; then strih_intercom_hub_absent_grade "$WHY"') \
        < item16.index("elif [ -f /etc/systemd/system/intercom-hub.service ]; then")


# --- the program-audio input name beyond the seed (issue 1462) ---------------------------------------------

def test_the_monitor_row_names_the_boxs_program_input(tmp_path):
    fake = tmp_path / "fake_scenes.py"
    fake.write_text("print('OBS_MONITORING_TYPE_NONE')\n")
    e = {k: v for k, v in os.environ.items() if k not in LEAKY + ("OBS_BOX_STREAM_AUDIO_INPUT",)}
    e.update({"STREAM_OPERATOR_AUDIO_SCENES": str(fake), "STREAM_OPERATOR_AUDIO_MANIFEST": str(tmp_path / "m.json")})
    script = ('set -euo pipefail\n. "%s"\n. "%s"\nstrih_box_load stream-snv\n_stream_operator_audio_monitor_row "%s"'
              % (PROVISION, SCRIPTS / "lib" / "stream-operator-audio.sh", REPO))
    r = subprocess.run(["bash", "-c", script], capture_output=True, text=True, env=e, cwd=str(REPO), timeout=60)
    assert r.returncode == 0, r.stderr
    assert r.stdout.startswith("OK|(operator-audio-monitor) mbc is on Monitor Off"), r.stdout


def test_the_development_scene_never_takes_the_manifests_program_input():
    m = _load("stream_dev_safe_1462", SCRIPTS / "stream_dev_safe.py")
    manifest = {"program_audio_input": "mbc",
                "dev_scene": {"scene": "Development", "video_input": "NDI 2ME PGM", "audio_input": "mbc",
                              "audio_file": "/opt/camera-box/measurement-clip-v1.mp4"}}
    with pytest.raises(m.DevSafeError, match="mbc"):
        m.parse_dev_scene(json.dumps(manifest))
