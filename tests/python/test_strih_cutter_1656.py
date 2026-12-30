"""issue 1656: scripts/strih-cutter.sh changes between OBS and vswitcher, and never leaves the strih without a picture.

The real script; systemctl, curl and sudo are one small fake world: units with a state, obs-rig that starts and stops
strih-obs.service as the real one does, and a vswitcher that may refuse to come up. Every unit start is logged with
what ran at that moment, so "never both" is checked on the way and not only at the end.
"""
import json
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "strih-cutter.sh"
OBS, ENGINE, TARGET = "strih-obs.service", "vswitcher-engine.service", "vswitcher.target"
ALWAYS = ["vswitcher-server.service", "vswitcher-tray.service"]
UNIT = "[Service]\nExecStart=/usr/bin/python3 /x/strih_tally.py --port 9240 --obs ws://127.0.0.1:4455 --machine-name s\n"

WORLD = r'''#!%s
import json, os, sys
from pathlib import Path
P = Path(os.environ["WORLD"]); w = json.loads(P.read_text()); name = Path(sys.argv[0]).name; a = sys.argv[1:]
OBS, ENGINE, TARGET = "strih-obs.service", "vswitcher-engine.service", "vswitcher.target"
def start(u):
    if u == TARGET:
        for p in [x for x in w["enabled"] if x.startswith("vswitcher-") and x not in ("vswitcher-server.service", "vswitcher-tray.service")]:
            start(p)
    if u == ENGINE and w["engine_broken"]:
        w["units"][u] = "activating"; return
    w["units"][u] = "active"
    w["log"].append([u, sorted(k for k in (OBS, ENGINE) if w["units"].get(k) == "active")])
def stop(u):
    if u == TARGET:
        for k in list(w["units"]):
            if k.startswith("vswitcher-") and k not in ("vswitcher-server.service", "vswitcher-tray.service"): w["units"][k] = "inactive"
    w["units"][u] = "inactive"
rc = 0
if name == "sudo":
    a = a[1:]; P.write_text(json.dumps(w)); os.execvp(a[0], a)
elif name == "curl":
    url = a[-1]
    if url.endswith(":8897/api/state"):
        want = json.loads(a[a.index("-d") + 1])["state"]
        if w["rig_broken"]: rc = 7
        else: w["rig"] = want; (start if want == "on" else stop)(OBS)
    elif url.endswith(":8897/api/status"): print(json.dumps({"state": w["rig"]}))
    elif w["units"].get("vswitcher-server.service") != "active": rc = 7
elif a[0] == "--user":
    a = [x for x in a[1:] if x != "--quiet"]
    if a[0] == "show" and "MainPID" in a: w["pid"] += w["engine_restarts"]; print(w["pid"])
    elif a[0] == "show": print(w["units"].get(a[-1], "inactive"))
    elif a[0] == "enable": w["enabled"] = sorted(set(w["enabled"]) | set(a[1:]))
    elif a[0] == "disable": w["enabled"] = [x for x in w["enabled"] if x not in a[1:]]
    elif a[0] == "is-enabled": print("enabled" if a[1] in w["enabled"] else "disabled")
    elif a[0] == "start": [start(u) for u in a[1:]]
    elif a[0] == "stop": [stop(u) for u in a[1:]]
elif a[-1] == "intercom-hub.service":
    if a[0] == "restart":
        new = (Path(os.environ["STRIH_CUTTER_HUB_DROPINS"]) / "60-vswitcher.conf").exists()
        w["hub"].append("new" if new else "old"); w["hub_up"] = not (new and w["hub_broken"]); w["pid"] += 1
    elif a[0] == "is-active": rc = 0 if w["hub_up"] else 3
    else: print(w["pid"])
elif a[-1] == "intercom-picture.service": w["picture"] = a[0] == "enable"
elif a[0] == "show": print(w["tally_unit"])
elif a[0] == "restart": w["tally_restarts"] += 1; rc = w["tally_rc"]
P.write_text(json.dumps(w)); sys.exit(rc)
''' % sys.executable


class Strih:
    def __init__(self, tmp):
        self.home, self.world, self.bin, self.dropins = tmp / "home", tmp / "world.json", tmp / "bin", tmp / "tally.d"
        self.hub, self.hub_dropins = tmp / "hub", tmp / "hub.d"
        self.hub.mkdir()
        self.hub_dropins.mkdir()
        self.bin.mkdir()
        for n in ("systemctl", "curl", "sudo"):
            (self.bin / n).write_text(WORLD)
            (self.bin / n).chmod(0o755)
        (self.home / ".config/systemd/user").mkdir(parents=True)
        (self.home / ".config/systemd/user" / ENGINE).write_text("")
        (self.home / ".config/vswitcher").mkdir()
        (self.home / ".config/vswitcher/engine.env").write_text(
            "OPTIONS=--box s --camera cam2=0.0.0.0:7002 --output HDMI-0=program --program h:7100\n")
        (tmp / "strih-tally.service").write_text(UNIT)
        self.set(units={OBS: "active"}, enabled=[], rig="on", log=[], engine_broken=False, rig_broken=False, pid=100, engine_restarts=False,
                 tally_unit=str(tmp / "strih-tally.service"), tally_restarts=0, tally_rc=0, hub=[], hub_up=True, hub_broken=False, picture=False)

    def get(self):
        return json.loads(self.world.read_text())

    def set(self, **kw):
        old = self.get() if self.world.exists() else {}
        self.world.write_text(json.dumps({**old, **kw}))

    def run(self, *args):
        env = {"PATH": "%s:/usr/bin:/bin" % self.bin, "HOME": str(self.home), "WORLD": str(self.world),
               "STRIH_CUTTER_WAIT_S": "2", "STRIH_CUTTER_STEADY_S": "0", "STRIH_CUTTER_TALLY_DIR": str(self.dropins),
               "STRIH_CUTTER_HUB_LIB": str(self.hub), "STRIH_CUTTER_HUB_DROPINS": str(self.hub_dropins)}
        r = subprocess.run(["bash", str(SCRIPT), *args], env=env, capture_output=True, text=True, timeout=60)
        for unit, ran in self.get()["log"]:
            assert ran != sorted([OBS, ENGINE]), "both ran when %s was started" % unit
        return r

    def running(self):
        return [u for u in (OBS, ENGINE) if self.get()["units"].get(u) == "active"]


@pytest.fixture
def strih(tmp_path):
    return Strih(tmp_path)


def test_to_vswitcher_and_back(strih):
    r = strih.run("vswitcher")
    assert r.returncode == 0, r.stdout + r.stderr
    w = strih.get()
    assert strih.running() == [ENGINE] and w["rig"] == "off"
    assert w["units"]["vswitcher-output@HDMI-0.service"] == "active"
    assert TARGET in w["enabled"] and "vswitcher-server.service" in w["enabled"]   # so it is there after a reboot
    assert ("ExecStart=\nExecStart=/usr/bin/python3 /x/strih_tally.py --port 9240 "
            "--vswitcher ws://127.0.0.1:8780/api/v1/ws --machine-name s\n") in (strih.dropins / "50-vswitcher.conf").read_text()
    assert strih.run("status").stdout.splitlines() == [
        "OBS: inactive, switched off", "vswitcher: engine active, enabled", "lamps: vswitcher", "intercom: the picture of OBS"]

    r = strih.run("obs")
    assert r.returncode == 0, r.stdout + r.stderr
    w = strih.get()
    assert strih.running() == [OBS] and w["rig"] == "on"
    # the page stays; "on" pressed in it starts the target, which must have nothing to start next to OBS
    assert w["enabled"] == ALWAYS and all(w["units"][u] == "active" for u in ALWAYS)
    assert not list(strih.dropins.iterdir()) and w["tally_restarts"] == 2


@pytest.mark.parametrize("page", [True, False])
def test_the_operators_monitor_gets_one_window_of_vswitcher(strih, page):
    """issue 1760 (owner 30.12.2026): where the page is a window, the native one stays off; elsewhere it is the only one."""
    if page:
        (strih.home / ".config/systemd/user/vswitcher-page-app.service").write_text("")
    assert strih.run("vswitcher").returncode == 0
    w = strih.get()
    assert ("vswitcher-view.service" in w["enabled"]) is not page
    assert "vswitcher-pages.service" in w["enabled"]


@pytest.mark.parametrize("fault", ["engine_broken", "engine_restarts"])
def test_a_vswitcher_that_does_not_come_up_gives_the_picture_back_to_obs(strih, fault):
    strih.set(**{fault: True})
    r = strih.run("vswitcher")
    assert r.returncode == 1 and "OBS runs again" in r.stderr
    w = strih.get()
    assert strih.running() == [OBS] and w["rig"] == "on" and TARGET not in w["enabled"] and w["tally_restarts"] == 0


def test_a_switch_of_obs_that_does_not_answer_changes_nothing(strih):
    strih.set(rig_broken=True)
    before = strih.get()
    r = strih.run("vswitcher")
    assert r.returncode == 1 and strih.get() == before


def test_without_vswitcher_nothing_is_touched(strih):
    (strih.home / ".config/systemd/user" / ENGINE).unlink()
    before = strih.get()
    r = strih.run("vswitcher")
    assert r.returncode == 1 and "not installed" in r.stderr and strih.get() == before


def test_lamps_that_do_not_follow_are_said_and_the_picture_stays(strih):
    strih.set(tally_rc=1)
    r = strih.run("vswitcher")
    assert r.returncode == 4 and "lamps" in r.stderr and strih.running() == [ENGINE]


def test_the_intercom_follows_there_and_back(strih):
    """issue 1658: the hub that takes the phones' picture from vswitcher runs only while vswitcher cuts."""
    (strih.hub / "hub.conf").write_text("[Service]\nExecStart=\nExecStart=/new\n")
    assert strih.run("vswitcher").returncode == 0
    w = strih.get()
    assert w["hub"] == ["new"] and w["picture"] is True
    assert (strih.hub_dropins / "60-vswitcher.conf").read_text() == (strih.hub / "hub.conf").read_text()
    assert "intercom: the picture of vswitcher" in strih.run("status").stdout
    assert strih.run("obs").returncode == 0
    w = strih.get()
    assert w["hub"] == ["new", "old"] and w["picture"] is False and not list(strih.hub_dropins.iterdir())
    assert strih.run("obs").returncode == 0 and strih.get()["hub"] == ["new", "old"]   # nothing to change, no silence


def test_a_new_intercom_that_does_not_run_gives_the_crew_the_old_one_back(strih):
    (strih.hub / "hub.conf").write_text("[Service]\n")
    strih.set(hub_broken=True)
    r = strih.run("vswitcher")
    w = strih.get()
    assert r.returncode == 4 and "intercom" in r.stderr and strih.running() == [ENGINE]
    assert w["hub"] == ["new", "old"] and w["hub_up"] and w["picture"] is False and not list(strih.hub_dropins.iterdir())


@pytest.mark.parametrize("args", [[], ["nonsense"]])
def test_anything_else_prints_the_help_and_does_nothing(strih, args):
    before = strih.get()
    r = strih.run(*args)
    assert r.returncode == 2 and "strih-cutter vswitcher" in r.stdout and strih.get() == before
