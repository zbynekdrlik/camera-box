"""issue 1744: scripts/stream-program.sh changes between OBS and streamer, and never leaves a stream box without a broadcast.

The real script in a small fake world: systemctl and curl are one program that keeps the state of the units, and logs what
ran at the start of each one, so "never both" is checked on the way and not only at the end.
"""
import json
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts/stream-program.sh"
OBS, ENGINE, NDI = "strih-obs.service", "streamer-engine.service", "streamer-ndi.service"

WORLD = r'''#!%s
import json, os, sys
from pathlib import Path
P = Path(os.environ["WORLD"]); w = json.loads(P.read_text()); a = sys.argv[1:]; rc = 0
OBS, ENGINE, NDI = "strih-obs.service", "streamer-engine.service", "streamer-ndi.service"
def start(u):
    w["units"][u] = "active"
    w["log"].append([u, sorted(k for k in (OBS, ENGINE, NDI) if w["units"].get(k, "inactive") != "inactive")])
if Path(sys.argv[0]).name == "curl":
    url = a[-1]
    if url.endswith(":8897/api/state"):
        want = json.loads(a[a.index("-d") + 1])["state"]
        if w["rig_broken"]: rc = 7
        else:
            w["rig"] = want
            if want == "on": start(OBS)
            else: w["units"][OBS] = "inactive"; w["killed"] = w["obs_live"] or w["obs_records"]; w["obs_live"] = w["obs_records"] = False
    elif url.endswith(":8897/api/status"): print(json.dumps({"state": w["rig"]}))
    elif ":8910/" in url:
        if w["restreamer"] is None: rc = 7
        elif "PATCH" in a:
            w["told"].append([json.loads(a[a.index("-d") + 1])["broadcast"]["app"], sorted(k for k in (OBS, ENGINE) if w["units"].get(k) == "active"), w["obs_live"]])
            if not w["restreamer_deaf"]: w["restreamer"] = w["told"][-1][0]
        else: print(json.dumps({"broadcast": {"app": w["restreamer"]}}))
    elif w["units"].get(ENGINE) != "active" or w["hangs"]: rc = 7
    elif url.endswith("/api/v1/state"): print(json.dumps({"broadcast": {"on": w["live"], "state": "retrying" if w["live"] else "off"}}))
else:
    a = [x for x in a[1:] if x != "--quiet"]
    if a[0] == "show" and "MainPID" in a: w["pid"] += w["engine_restarts"]; print(w["pid"])
    elif a[0] == "show":
        print(w["units"].get(a[-1], "inactive"))
        if w["units"].get(a[-1]) == "deactivating": w["units"][a[-1]] = "inactive"
    elif a[0] == "enable": w["enabled"] = True
    elif a[0] == "disable": w["enabled"] = False
    elif a[0] == "is-enabled": print("enabled" if w["enabled"] else "disabled"); rc = 0 if w["enabled"] else 1
    elif a[0] == "stop":
        if w["stop_broken"]: rc = 1
        else: w["units"].update({ENGINE: "inactive", NDI: "deactivating"})
    elif a[0] == "start":
        if w["engine_broken"]: w["units"][ENGINE] = "activating"
        else: start(ENGINE); w["units"][NDI] = "active"
P.write_text(json.dumps(w)); sys.exit(rc)
''' % sys.executable


# the websocket client of the box: OBS takes a moment until it answers
CLIENT = '''
import json, os
from pathlib import Path
P = Path(os.environ["WORLD"])
def _conn(host, password="", port=None):
    w = json.loads(P.read_text()); w["asked"] += 1; P.write_text(json.dumps(w))
    if w["units"].get("strih-obs.service") != "active" or w["asked"] < w["obs_after"]: raise ConnectionRefusedError("no OBS yet")
def _rpc(ws, kind, data=None, ignore_err=False, timeout_s=None):
    w = json.loads(P.read_text())
    if kind == "GetStreamStatus": return {"outputActive": w["obs_live"]}
    if kind == "GetRecordStatus": return {"outputActive": w["obs_records"]}
    assert kind in ("StartStream", "StopStream", "StopRecord"), kind
    if kind == "StopRecord": w["obs_records"] = False
    else: w["obs_live"] = kind == "StartStream" and not w["obs_refuses"]
    P.write_text(json.dumps(w))
    return {}
'''


class Stream:
    def __init__(self, tmp):
        self.home, self.world, self.bin = tmp / "home", tmp / "world.json", tmp / "bin"
        self.bin.mkdir()
        for n in ("systemctl", "curl"):
            (self.bin / n).write_text(WORLD)
            (self.bin / n).chmod(0o755)
        (tmp / "lib").mkdir()
        (tmp / "lib/obs_phase2.py").write_text(CLIENT)
        for path in (".config/systemd/user/" + ENGINE, ".config/systemd/user/" + NDI, ".config/streamer/engine.env"):
            p = self.home / path
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text("OPTIONS=x\n")
        self.w = dict(units={OBS: "active"}, enabled=False, rig="on", log=[], pid=100, engine_restarts=False,
                      engine_broken=False, rig_broken=False, stop_broken=False, hangs=False, live=False, obs_live=False,
                      obs_refuses=False, asked=0, obs_after=2, obs_records=False, killed=False,
                      restreamer="obs", restreamer_deaf=False, told=[])

    def run(self, arg, **kw):
        self.world.write_text(json.dumps({**self.w, **kw}))
        env = {"PATH": "%s:/usr/bin:/bin" % self.bin, "HOME": str(self.home), "WORLD": str(self.world),
               "STREAM_PROGRAM_WAIT_S": "3", "STREAM_PROGRAM_STEADY_S": "0",
               "STREAM_PROGRAM_LIB": str(self.bin.parent / "lib")}
        r = subprocess.run(["bash", str(SCRIPT), arg], env=env, capture_output=True, text=True, timeout=60)
        self.w = json.loads(self.world.read_text())
        for unit, ran in self.w["log"]:
            assert ran == [unit], "%s ran when %s was started" % (ran, unit)
        self.running = [u for u in (OBS, ENGINE) if self.w["units"].get(u) == "active"]
        return r


@pytest.fixture
def stream(tmp_path):
    return Stream(tmp_path)


def test_there_and_back(stream):
    assert stream.run("streamer").returncode == 0
    assert stream.running == [ENGINE] and stream.w["enabled"] and stream.w["rig"] == "off"
    r = stream.run("status")
    assert r.stdout == "OBS: inactive, switched off\nstreamer: engine active, enabled\n"
    assert stream.run("obs").returncode == 0
    assert stream.running == [OBS] and not stream.w["enabled"] and stream.w["rig"] == "on"


@pytest.mark.parametrize("broken", ["engine_broken", "engine_restarts"])
def test_a_streamer_that_does_not_come_up_gives_way_to_obs(stream, broken):
    r = stream.run("streamer", **{broken: True})
    assert r.returncode == 1 and "OBS runs again" in r.stderr
    assert stream.running == [OBS] and not stream.w["enabled"]


def test_nothing_changes_when_it_cannot_begin(stream):
    r = stream.run("streamer", rig_broken=True)
    assert r.returncode == 1 and stream.running == [OBS] and not stream.w["enabled"]
    (stream.home / ".config/streamer/engine.env").unlink()
    r = stream.run("streamer", rig_broken=False)
    assert r.returncode == 1 and "not installed" in r.stderr and stream.running == [OBS]


def test_obs_is_not_started_beside_a_streamer_that_does_not_end(stream):
    assert stream.run("streamer").returncode == 0
    r = stream.run("obs", stop_broken=True)
    assert r.returncode == 1 and stream.running == [ENGINE] and stream.w["rig"] == "off"


@pytest.mark.parametrize("was,goes_on", [
    (dict(live=True), True),                 # also while streamer connects again: `on` is what was asked for
    (dict(live=False), False),
    (dict(hangs=True), True)])               # nobody can say it: a broadcast too many harms nobody
def test_obs_goes_on_with_the_broadcast_of_streamer(stream, was, goes_on):
    """issue 1759"""
    assert stream.run("streamer").returncode == 0
    r = stream.run("obs", **was)
    assert r.returncode == 0, r.stderr
    assert stream.running == [OBS] and stream.w["obs_live"] is goes_on
    assert ("does not answer" in r.stderr) is bool(was.get("hangs"))


def test_a_broadcast_that_obs_does_not_begin_is_said(stream):
    assert stream.run("streamer").returncode == 0
    r = stream.run("obs", live=True, obs_refuses=True)
    assert r.returncode == 4 and "broadcast" in r.stderr and stream.running == [OBS]


def test_no_broadcast_where_streamer_had_none_to_hand_over(stream):
    """OBS runs already, or streamer never came up: nobody asked for a broadcast"""
    assert stream.run("obs", live=True).returncode == 0
    assert stream.running == [OBS] and not stream.w["obs_live"]
    assert stream.run("streamer", engine_broken=True).returncode == 1
    assert stream.running == [OBS] and not stream.w["obs_live"]


@pytest.mark.parametrize("busy", ["obs_live", "obs_records"])
def test_obs_ends_what_it_sends_before_it_is_switched_off(stream, busy):
    """An OBS that broadcasts or records does not close when it is asked to: on 30.12.2026 it was killed after 15 s, 4 of 4
    times, and ended by itself in 6 s the 13 times that it sent nothing."""
    r = stream.run("streamer", obs_after=0, **{busy: True})
    assert r.returncode == 0 and stream.running == [ENGINE] and not stream.w["killed"], r.stderr


def test_an_obs_that_does_not_answer_is_switched_off_all_the_same(stream):
    r = stream.run("streamer", obs_after=99, obs_live=True)
    assert r.returncode == 0 and stream.running == [ENGINE]


@pytest.mark.parametrize("broken", ["engine_broken", "rig_broken"])
def test_the_broadcast_that_was_ended_for_nothing_begins_again(stream, broken):
    r = stream.run("streamer", obs_after=0, obs_live=True, **{broken: True})
    assert r.returncode == 1 and stream.running == [OBS] and stream.w["obs_live"], r.stderr


def test_help_changes_nothing(stream):
    r = stream.run("--help")
    assert r.returncode == 2 and "stream-program streamer" in r.stdout and stream.w["log"] == []


def test_restreamer_is_told_which_program_broadcasts(stream):
    # issue 1779: with the wrong one it takes the end of a broadcast for an outage
    r = stream.run("streamer", obs_after=1)
    assert (r.returncode, r.stderr, stream.w["told"]) == (0, "", [["streamer", [ENGINE], False]])
    r = stream.run("obs", live=True, told=[], asked=0)
    assert r.returncode == 0 and stream.w["obs_live"]
    assert stream.w["told"] == [["obs", [OBS], False]], "it knows before OBS begins"


def test_restreamer_hears_of_the_way_back_too(stream):
    assert stream.run("streamer", engine_broken=True, restreamer="streamer").returncode == 1
    assert stream.running == [OBS] and stream.w["restreamer"] == "obs"


@pytest.mark.parametrize("off", [{"restreamer": None}, {"restreamer_deaf": True}])
def test_a_restreamer_that_does_not_take_it_is_said_and_changes_nothing(stream, off):
    r = stream.run("streamer", **off)
    assert r.returncode == 0 and stream.running == [ENGINE]
    assert "Restreamer" in r.stderr and "streamer" in r.stderr
