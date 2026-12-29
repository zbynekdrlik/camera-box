"""issue 1591 -- a change of the program latency or the audio sync offset of a strih / stream OBS
during a production pages the owner once, with old -> new value and the time.

On 12.12.2026 the operator moved the live program video delay the wrong way (893 -> 773 -> 873 -> 833)
and nobody was told. The diff lives in scripts/obs_onair_change.py, the pass in the dev1
pager scripts/obs-change-alert-watchdog.py (no ssh to a broadcast box). Nothing here
reaches the rig: the reads are fixture files, the notify is a fake script."""
import json
import os
import pathlib
import subprocess
import sys
from zoneinfo import ZoneInfo

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))
import obs_onair_change as oc  # noqa: E402

TZ = ZoneInfo("Europe/Bratislava")
PGM = "latency:JXS PGM src"
AUDIO = "audio:mbc"
T0 = 1_797_000_000 // 600 * 600  # the start of a 10-min airuleset page bucket


def obs(prev, values, now, run="a", own=False):
    return oc.observe(prev, run, values, now, own)


# --- what is watched -----------------------------------------------------------------------------

def _doc(latency=893, run="a", node="stream-snv"):
    return {"schema": 1, "node": node, "kind": "obs", "read_at": "2026-12-12T17:30:00+01:00",
            "run_start": "2026-12-12T14:00:00+01:00", "run_id": run,
            "connections": [
                {"id": "jxs:pgm", "sink_input": "JXS PGM src", "kind": "jxs", "direction": "in",
                 "counters_since": "2026-12-12T14:00:00+01:00", "latency_ms": latency, "relocks": 0},
                {"id": "jxs:out", "kind": "jxs", "direction": "out", "latency_ms": 5},
                {"id": "dante:mbc", "sink_input": "mbc", "kind": "dante", "direction": "in",
                 "counters_since": "2026-12-12T14:00:00+01:00", "rx_loss": 0}]}


def test_the_watched_values_are_the_input_latencies_and_the_program_audio_offset():
    assert oc.watched(_doc(), "mbc", 147) == {PGM: 893, AUDIO: 147}


def test_an_unread_audio_offset_is_absent_never_zero():
    assert oc.watched(_doc(), "mbc", None) == {PGM: 893}


# --- the diff ------------------------------------------------------------------------------------

def test_the_first_read_is_a_baseline():
    st, found = obs(None, {PGM: 893}, T0)
    assert found == [] and st["values"][PGM]["value"] == 893


def test_an_unchanged_value_never_changes_anything():
    st, _ = obs(None, {PGM: 893, AUDIO: 147}, T0)
    st, found = obs(st, {PGM: 893, AUDIO: 147}, T0 + 60)
    assert found == [] and st["values"][PGM]["since"] == T0


@pytest.mark.parametrize("key,old,new", [(PGM, 893, 773), (PGM, 773, 873), (AUDIO, 147, 27), (AUDIO, 147, 0)])
def test_a_real_change_is_found_once_with_old_new_and_time(key, old, new):
    st, _ = obs(None, {key: old}, T0)
    st, found = obs(st, {key: new}, T0 + 60)
    assert found == [{"key": key, "old": old, "new": new, "at": T0 + 60}]
    assert st["values"][key]["since"] == T0 + 60
    assert obs(st, {key: new}, T0 + 120)[1] == []


def test_an_unread_value_keeps_the_last_one_and_a_change_across_the_gap_is_found():
    st, _ = obs(None, {PGM: 893, AUDIO: 147}, T0)
    st, found = obs(st, {PGM: 893}, T0 + 60)
    assert found == []
    assert obs(st, {PGM: 893, AUDIO: 100}, T0 + 120)[1] == [
        {"key": AUDIO, "old": 147, "new": 100, "at": T0 + 120}]


def test_a_new_obs_run_rebaselines_without_a_change():
    st, _ = obs(None, {PGM: 893}, T0)
    st, found = obs(st, {PGM: 900}, T0 + 60, run="b")
    assert found == [] and st["values"][PGM] == {
        "value": 900, "since": T0 + 60, "read_at": T0 + 60, "run_id": "b", "own": False}


def test_our_own_activity_now_or_at_the_previous_read_is_never_a_change():
    st, _ = obs(None, {PGM: 893}, T0, own=True)
    st, found = obs(st, {PGM: 3}, T0 + 60, own=True)
    assert found == []
    # the E2E put the pin back and released the lease between two reads
    st, found = obs(st, {PGM: 893}, T0 + 120, own=False)
    assert found == []
    assert obs(st, {PGM: 773}, T0 + 180)[1][0]["new"] == 773


def test_a_value_first_read_late_in_a_new_run_is_a_baseline_too():
    """OBS restarts with a new pin and the first read comes before that input's first audit line."""
    st, _ = obs(None, {PGM: 893, AUDIO: 147}, T0)
    st, found = obs(st, {AUDIO: 147}, T0 + 60, run="b")
    assert found == []
    st, found = obs(st, {PGM: 1013, AUDIO: 147}, T0 + 120, run="b")
    assert found == []
    assert obs(st, {PGM: 900, AUDIO: 147}, T0 + 180, run="b")[1] == [
        {"key": PGM, "old": 1013, "new": 900, "at": T0 + 180}]


def test_a_value_not_read_while_the_rig_was_ours_is_a_baseline_afterwards():
    st, _ = obs(None, {PGM: 893, AUDIO: 147}, T0)
    st, _ = obs(st, {AUDIO: 147}, T0 + 60, own=True)
    st, found = obs(st, {AUDIO: 147}, T0 + 120)
    assert found == []
    st, found = obs(st, {PGM: 3, AUDIO: 147}, T0 + 180)
    assert found == []
    assert obs(st, {PGM: 893, AUDIO: 147}, T0 + 240)[1][0]["old"] == 3


def test_observe_never_modifies_the_previous_state():
    st, _ = obs(None, {PGM: 893}, T0)
    frozen = json.dumps(st, sort_keys=True)
    obs(st, {PGM: 773}, T0 + 60)
    assert json.dumps(st, sort_keys=True) == frozen


def test_a_damaged_state_is_refused():
    st, _ = obs(None, {PGM: 893}, T0)
    assert oc.valid(st)
    for bad in (None, {}, [], dict(st, values={PGM: 893}), dict(st, pending=[{"key": PGM}]),
                dict(st, last_page="x")):
        assert not oc.valid(bad), bad


# --- the page text -------------------------------------------------------------------------------

def test_the_page_names_box_knob_old_new_and_local_time():
    at = 1_797_093_120  # 13.12.2026 17:32 Europe/Bratislava
    body = oc.page_body("stream-snv", "snv", [{"key": PGM, "old": 893, "new": 773, "at": at}], TZ)
    import datetime as dt
    clock = dt.datetime.fromtimestamp(at, TZ).strftime("%H:%M")
    assert "[SNV] stream-snv" in body and "oneskorenie obrazu „JXS PGM src“" in body
    assert "z 893 ms na 773 ms" in body and clock in body


def test_the_audio_page_says_audio_and_several_steps_are_all_listed():
    body = oc.page_body("stream-pp", "pp", [
        {"key": "audio:Zvuk z mixu", "old": 311, "new": 191, "at": T0},
        {"key": PGM, "old": 773, "new": 873, "at": T0 + 60},
        {"key": PGM, "old": 873, "new": 833, "at": T0 + 120}], TZ)
    assert "oneskorenie zvuku „Zvuk z mixu“" in body and "z 311 ms na 191 ms" in body
    assert body.index("z 773 ms na 873 ms") < body.index("z 873 ms na 833 ms")


# --- the state reader of the avsync watchdogs ----------------------------------------------------

def _state_file(tmp_path, entry):
    p = tmp_path / "s.json"
    p.write_text(json.dumps({"version": 1, "boxes": {}, "pins": {"stream-snv": entry}}))
    return str(p)


def test_read_pin_gives_the_value_and_since_when(tmp_path):
    st, _ = obs(None, {PGM: 893}, T0)
    p = _state_file(tmp_path, st)
    assert oc.read_pin(p, "stream-snv", "JXS PGM src", T0 + 100) == (893, T0)


def test_an_audio_offset_change_also_dates_the_clips(tmp_path):
    st, _ = obs(None, {PGM: 893, AUDIO: 147}, T0)
    st, _ = obs(st, {PGM: 893, AUDIO: 27}, T0 + 60)
    assert oc.read_pin(_state_file(tmp_path, st), "stream-snv", "JXS PGM src", T0 + 100) == (893, T0 + 60)


def test_an_old_read_is_no_current_value(tmp_path):
    st, _ = obs(None, {PGM: 893}, T0)
    p = _state_file(tmp_path, st)
    assert oc.read_pin(p, "stream-snv", "JXS PGM src", T0 + oc.PIN_FRESH_S + 1) == (None, T0)


def test_read_pin_of_anything_unreadable_is_none_and_never_raises(tmp_path):
    bad = tmp_path / "bad.json"
    bad.write_text("{")
    st, _ = obs(None, {PGM: 893}, T0)
    good = _state_file(tmp_path, st)
    for args in ((str(tmp_path / "no.json"), "stream-snv", "JXS PGM src"), (str(bad), "stream-snv", "JXS PGM src"),
                 (good, "stream-pp", "JXS PGM src"), (good, "stream-snv", "NDI 2ME PGM"), (None, None, None)):
        assert oc.read_pin(*args, T0) == (None, None)


# --- the pager pass ------------------------------------------------------------------------------

class Pass:
    def __init__(self, tmp_path):
        self.tmp = tmp_path
        (tmp_path / "reads").mkdir()
        (tmp_path / "fake_notify.py").write_text(
            "import sys, pathlib\n"
            "d = pathlib.Path(sys.argv[0]).parent\n"
            "open(d / 'sent.txt', 'a').write(' '.join(sys.argv[1:]) + '\\n')\n"
            "sys.exit(int((d / 'rc').read_text()) if (d / 'rc').exists() else 0)\n")

    def run(self, now, latency=893, audio=147, run="a", production="yes", extra=None, dry=False):
        (self.tmp / "reads" / "stream-snv.json").write_text(json.dumps(_doc(latency, run)))
        a = self.tmp / "reads" / "stream-snv.audio"
        a.unlink(missing_ok=True)
        if audio is not None:
            a.write_text(str(audio))
        env = dict(os.environ)
        env.update({"OBS_CHANGE_FETCH_DIR": str(self.tmp / "reads"),
                    "AIRULESET_NOTIFY": str(self.tmp / "fake_notify.py"),
                    "OBS_CHANGE_BOXES": "stream-snv|192.0.2.1", "AVSYNC_PRODUCTION": production,
                    "CAMERA_BOX_RIG_HEARTBEAT": str(self.tmp / "hb"), "RIG_LEASE_DIR": str(self.tmp / "lease")})
        env.update(extra or {})
        args = [sys.executable, str(SCRIPTS / "obs-change-alert-watchdog.py"), "--state",
                str(self.tmp / "state.json"), "--now", str(now)] + (["--dry-run"] if dry else [])
        r = subprocess.run(args, capture_output=True, text=True, env=env, timeout=60)
        self.out = r.stdout + r.stderr
        return r.returncode

    def sent(self):
        p = self.tmp / "sent.txt"
        return p.read_text().splitlines() if p.exists() else []


def test_a_change_on_air_pages_exactly_once(tmp_path):
    p = Pass(tmp_path)
    assert p.run(T0) == 0, p.out
    assert p.run(T0 + 60, latency=773) == 0, p.out
    for i in range(2, 14):
        assert p.run(T0 + 60 * i, latency=773) == 0, p.out
    assert len(p.sent()) == 1, p.sent()
    assert "z 893 ms na 773 ms" in p.sent()[0]
    assert "--dedup-key page:obs-change-stream-snv:" in p.sent()[0]


def test_an_audio_offset_change_on_air_pages(tmp_path):
    p = Pass(tmp_path)
    p.run(T0)
    p.run(T0 + 60, audio=27)
    assert len(p.sent()) == 1 and "oneskorenie zvuku „mbc“" in p.sent()[0] and "z 147 ms na 27 ms" in p.sent()[0]


def test_a_second_change_in_the_same_page_window_is_held_then_sent(tmp_path):
    # airuleset lets one page per check per 10-min bucket through: a page sent inside it is lost
    p = Pass(tmp_path)
    p.run(T0)
    p.run(T0 + 60, latency=773)
    p.run(T0 + 360, latency=873)
    p.run(T0 + 420, latency=833)
    assert len(p.sent()) == 1
    p.run(T0 + 600, latency=833)
    assert len(p.sent()) == 2
    assert "z 773 ms na 873 ms" in p.sent()[1] and "z 873 ms na 833 ms" in p.sent()[1]


def test_outside_a_production_nothing_pages_and_the_new_value_is_the_base(tmp_path):
    p = Pass(tmp_path)
    p.run(T0)
    p.run(T0 + 60, latency=773, production="no")
    p.run(T0 + 120, latency=773, production="yes")
    assert p.sent() == []


def test_an_unreadable_production_state_pages(tmp_path):
    p = Pass(tmp_path)
    p.run(T0)
    p.run(T0 + 60, latency=773, production="unknown")
    assert len(p.sent()) == 1


def test_a_deploy_restart_never_pages(tmp_path):
    p = Pass(tmp_path)
    p.run(T0)
    p.run(T0 + 60, latency=900, audio=150, run="b")
    assert p.sent() == []


def _lease(tmp_path, resources):
    import shutil
    import time

    import rig_live_1599
    shutil.rmtree(tmp_path / "lease", ignore_errors=True)
    rig_live_1599.hold(tmp_path / "lease", "r", "1", ",".join(resources), "j")
    return int(time.time())


def test_a_lease_on_this_box_silences_a_lease_on_another_does_not(tmp_path):
    now = _lease(tmp_path, ["stream-snv"])
    p = Pass(tmp_path)
    p.run(now)
    p.run(now + 60, latency=3)
    assert p.sent() == [], p.out
    _lease(tmp_path, ["resolume-pp"])
    p.run(now + 120, latency=3)
    p.run(now + 180, latency=893)
    assert len(p.sent()) == 1, p.out


def test_a_rig_mode_switch_in_progress_silences(tmp_path):
    import time
    now = int(time.time())
    p = Pass(tmp_path)
    p.run(now)
    env = dict(os.environ, CAMERA_BOX_RIG_HEARTBEAT=str(tmp_path / "hb"))
    mark = '. "$1"; rig_own_switch_mark "$2"'
    lib = str(SCRIPTS / "lib" / "rig-heartbeat.sh")
    subprocess.run(["bash", "-c", mark, "t", lib, "900"], env=env, check=True)
    p.run(now + 60, latency=900)
    assert p.sent() == [], p.out
    subprocess.run(["bash", "-c", mark, "t", lib, "0"], env=env, check=True)
    p.run(now + 120, latency=893)  # put back before the switch ended: the mark is newer than the last read
    assert p.sent() == [], p.out
    p.run(now + 180, latency=893)
    p.run(now + 240, latency=773)
    assert len(p.sent()) == 1, p.out


def test_the_rig_mode_event_switch_marks_itself():
    src = (SCRIPTS / "rig-mode.sh").read_text()
    body = src.split("\nmain() {", 1)[1]
    assert "rig_own_switch_mark" in body and "trap" in body


def test_a_failed_send_is_retried(tmp_path):
    p = Pass(tmp_path)
    p.run(T0)
    (tmp_path / "rc").write_text("1")
    assert p.run(T0 + 60, latency=773) == 1
    (tmp_path / "rc").unlink()
    assert p.run(T0 + 120, latency=773) == 0
    assert len(p.sent()) == 2 and "z 893 ms na 773 ms" in p.sent()[1]
    p.run(T0 + 780, latency=773)
    assert len(p.sent()) == 2


def test_a_dry_run_sends_nothing_and_keeps_the_state(tmp_path):
    p = Pass(tmp_path)
    p.run(T0)
    before = (tmp_path / "state.json").read_text()
    p.run(T0 + 60, latency=773, dry=True)
    assert p.sent() == [] and "WOULD page" in p.out
    assert (tmp_path / "state.json").read_text() == before


def test_a_damaged_pin_state_rebaselines_and_never_stops_the_pass(tmp_path):
    p = Pass(tmp_path)
    p.run(T0)
    doc = json.loads((tmp_path / "state.json").read_text())
    doc["pins"] = {"stream-snv": "x"}
    (tmp_path / "state.json").write_text(json.dumps(doc))
    p.run(T0 + 60, latency=773)
    assert "pass end" in p.out and p.sent() == []
    p.run(T0 + 120, latency=873)
    assert len(p.sent()) == 1


def test_the_unit_ceiling_covers_the_worst_pass():
    import importlib.util
    import re
    spec = importlib.util.spec_from_file_location("olaw", SCRIPTS / "obs-change-alert-watchdog.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    os.environ.pop("OBS_CHANGE_BOXES", None)
    boxes = m.roster()
    venues = {m.box_facts(b)[0] for b, _ in boxes}
    worst = (m.OWN_TIMEOUT_S + len(venues) * m.PRODUCTION_TIMEOUT_S
             + len(boxes) * (m.FETCH_TIMEOUT_S + m.AUDIO_TIMEOUT_S + m.OWN_TIMEOUT_S + m.NOTIFY_TIMEOUT_S))
    unit = (ROOT / "systemd" / "obs-change-alert-watchdog.service").read_text()
    assert int(re.search(r"^TimeoutStartSec=(\d+)$", unit, re.M).group(1)) > worst
    assert f"= {worst} s" in unit


def test_no_ssh_to_a_broadcast_box():
    for name in ("obs_onair_change.py", "obs-change-alert-watchdog.py"):
        src = (SCRIPTS / name).read_text()
        assert '"ssh"' not in src and "sshpass" not in src


def test_a_loss_or_an_unreadable_box_pages_nothing(tmp_path):
    """issue 1642: dcontroller pages those; two pages for one fault is what the owner does not want."""
    p = Pass(tmp_path)
    p.run(T0)
    lost = _doc()
    lost["connections"][0]["relocks"] = 7
    lost["connections"][0]["jxs_lost_slices"] = 57
    env = {"OBS_CHANGE_FETCH_DIR": str(tmp_path / "other")}
    (tmp_path / "other").mkdir()
    (tmp_path / "other" / "stream-snv.json").write_text(json.dumps(lost))
    assert p.run(T0 + 660, extra=env) == 0
    (tmp_path / "other" / "stream-snv.json").unlink()
    assert p.run(T0 + 1260, extra=env) == 0
    assert "stream-snv: not read:" in p.out and p.sent() == []
    p.run(T0 + 1860, latency=773)   # the value kept over the gap: the change is still found
    assert len(p.sent()) == 1


def _pager():
    import importlib.util
    spec = importlib.util.spec_from_file_location("ocaw", SCRIPTS / "obs-change-alert-watchdog.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def test_a_read_of_another_machine_or_schema_is_refused(tmp_path, monkeypatch):
    m = _pager()
    monkeypatch.setenv("OBS_CHANGE_FETCH_DIR", str(tmp_path))
    (tmp_path / "strih-snv.json").write_text(json.dumps(_doc(node="imag-nb")))
    assert m.fetch("strih-snv", "x") == (None, "answered as node 'imag-nb', not 'strih-snv'")
    (tmp_path / "strih-snv.json").write_text('{"schema": 2}')
    assert m.fetch("strih-snv", "x") == (None, "schema 2, expected 1")


def test_the_roster_is_every_fact_file_box_at_its_fleet_host(monkeypatch):
    from snv_facts_1584 import STRIH_SNV
    monkeypatch.delenv("OBS_CHANGE_BOXES", raising=False)
    hosts = dict(_pager().roster())
    assert set(hosts) == {p.read_text().split("STRIH_HOSTNAME=")[1].split()[0]
                          for p in (SCRIPTS / "strih-boxes").glob("*.env")}
    assert hosts["strih-snv"] == STRIH_SNV and hosts["strih-pp"] == "strih-pp.remote.lan"
