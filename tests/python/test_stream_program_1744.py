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
            else: w["units"][OBS] = "inactive"
    elif url.endswith(":8897/api/status"): print(json.dumps({"state": w["rig"]}))
    elif w["units"].get(ENGINE) != "active": rc = 7
else:
    a = [x for x in a[1:] if x != "--quiet"]
    if a[0] == "show" and "MainPID" in a: w["pid"] += w["engine_restarts"]; print(w["pid"])
    elif a[0] == "show":
        print(w["units"].get(a[-1], "inactive"))
        if w["units"].get(a[-1]) == "deactivating": w["units"][a[-1]] = "inactive"
    elif a[0] == "enable": w["enabled"] = True
    elif a[0] == "disable": w["enabled"] = False
    elif a[0] == "is-enabled": print("enabled" if w["enabled"] else "disabled")
    elif a[0] == "stop":
        if w["stop_broken"]: rc = 1
        else: w["units"].update({ENGINE: "inactive", NDI: "deactivating"})
    elif a[0] == "start":
        if w["engine_broken"]: w["units"][ENGINE] = "activating"
        else: start(ENGINE); w["units"][NDI] = "active"
P.write_text(json.dumps(w)); sys.exit(rc)
''' % sys.executable


class Stream:
    def __init__(self, tmp):
        self.home, self.world, self.bin = tmp / "home", tmp / "world.json", tmp / "bin"
        self.bin.mkdir()
        for n in ("systemctl", "curl"):
            (self.bin / n).write_text(WORLD)
            (self.bin / n).chmod(0o755)
        for path in (".config/systemd/user/" + ENGINE, ".config/systemd/user/" + NDI, ".config/streamer/engine.env"):
            p = self.home / path
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text("OPTIONS=x\n")
        self.w = dict(units={OBS: "active"}, enabled=False, rig="on", log=[], pid=100, engine_restarts=False,
                      engine_broken=False, rig_broken=False, stop_broken=False)

    def run(self, arg, **kw):
        self.world.write_text(json.dumps({**self.w, **kw}))
        env = {"PATH": "%s:/usr/bin:/bin" % self.bin, "HOME": str(self.home), "WORLD": str(self.world),
               "STREAM_PROGRAM_WAIT_S": "2", "STREAM_PROGRAM_STEADY_S": "0"}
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


def test_help_changes_nothing(stream):
    r = stream.run("--help")
    assert r.returncode == 2 and "stream-program streamer" in r.stdout and stream.w["log"] == []
