"""Issue 1791, step 3f -- the clock comes by itself: a camera takes the pinned dsync and goes back when it does not lock, and
the computer that gives the date goes last.

The run, the rows, the facts and the libraries are real. Fake are systemctl, mount, findmnt, sync and the status pages of the
other computers; dsync is a script that says its version, and the release it comes from lies on this disk.
"""
import hashlib
import json
import os
import subprocess
import sys

import pytest
from snv_facts_1584 import STREAM_SNV
from test_cambox_self_install_1791 import REPO, UNREAD, WINDOW, Camera, mi
from test_cambox_self_install_1791 import STUBS as CAMERA_STUBS

REAL = dict(mi.PROGRAMS)
sys.path.insert(0, str(REPO / "scripts"))
LIBS = tuple(f"lib/{f.name}" for f in sorted((REPO / "scripts/lib").iterdir()) if f.is_file() and f.name != "dsync-release.sh")
STUBS = {
    **CAMERA_STUBS,
    "systemctl": UNREAD + '''echo "$* root=$(cat "$FAKE/root")" >> "$FAKE/calls"
case "$*" in
  "is-active --quiet dsync.service") [ -s "$FAKE/clock" ] ;;
  "is-enabled --quiet dsync.service") [ ! -e "$FAKE/disabled" ] ;;
  "show "*) echo LoadState=loaded; echo ConditionResult=yes
    if [ -s "$FAKE/clock" ]; then echo ActiveState=active; elif [ -e "$FAKE/off" ]; then echo ActiveState=inactive; else echo ActiveState=failed; fi
    if [ -e "$FAKE/disabled" ]; then echo UnitFileState=disabled; else echo UnitFileState=enabled; fi ;;
  "stop dsync.service") rm -f "$FAKE/clock" ;;
  "restart dsync.service" | "start dsync.service") "$FAKE/disk/usr/local/bin/dsync" --version | sed 's/.* //' > "$FAKE/clock" ;;
esac''',
}


def program(version):
    return f"#!/bin/sh\necho 'dantesync {version}'\n"


class Box(Camera):
    NAME, STUBS = "cam2", STUBS
    BUNDLED = ("mediabox-install-rows.sh", "mediabox_manifest.py", "dsync_order.py", "strih-boxes", "mediabox-boxes", "mediabox-services",
               "mediabox-install-boxes.txt", *LIBS)

    def __init__(self, tmp_path, monkeypatch):
        super().__init__(tmp_path, monkeypatch)
        self.clock, self.unlocked, self.others = self.bin.parent / "dsync", set(), {}
        monkeypatch.setenv("DANTESYNC_RELEASE_BASE", (tmp_path / "releases").as_uri())
        monkeypatch.setenv("DSYNC_ORDER_PAGE", self.url + "/other/{ip}")
        self.names["PROGRAMS"] = {"dsync": {**REAL["dsync"], "url": f"{self.url}/clock"}}
        monkeypatch.setattr(mi, "PROGRAMS", self.names["PROGRAMS"])
        self.put("2.0.4")

    def put(self, version):
        self.clock.write_text(program(version))
        self.clock.chmod(0o755)
        (self.dir / "clock").write_text(version + "\n")

    def offer(self, version, sha=None, says=None):
        text, at = program(says or version), self.dir / "releases" / f"v{version}"
        at.mkdir(parents=True, exist_ok=True)
        (at / "dsync-linux-amd64").write_text(text)
        sha = sha or hashlib.sha256(text.encode()).hexdigest()
        lib = (REPO / "scripts/lib/dsync-release.sh").read_text()
        new = "\n".join(f'DSYNC_SHA256_LINUX="{sha}"' if x.startswith("DSYNC_SHA256_LINUX=") else
                        f'DSYNC_PINNED_SHA_VERSION="${{DSYNC_PINNED_SHA_VERSION-{version}}}"' if x.startswith("DSYNC_PINNED_SHA_VERSION=") else x
                        for x in lib.splitlines())
        gate = f'DANTESYNC_VERSION_PIN="${{DANTESYNC_VERSION_PIN:-{version}}}"\n'
        self.release("1.1.0", tree=version, pins=[("dantesync-version-gate.sh", gate), ("lib/dsync-release.sh", new + "\n")])

    def release(self, version, tree="1", pins=()):
        super().release(version, tree, [(f"scripts/{n}" if "/" in n else n, t) for n, t in pins])

    def page(self, path):
        if path == "/clock/api/status":
            runs = (self.dir / "clock").read_text().strip() if (self.dir / "clock").exists() else None
            if not runs:
                return {}, 503
            on = runs not in self.unlocked
            return {"version": runs, "state": "on", "health": "ok", "problems": [], "is_locked": on, "settled": on}, 200
        if path.startswith("/other/"):
            said = self.others.get(path.rsplit("/", 1)[1])
            return (said, 200) if said else ({}, 503)
        return {}, 404

    def has(self):
        return subprocess.run([str(self.clock), "--version"], check=True, capture_output=True, text=True).stdout.split()[-1]

    def changed(self):
        return [c for c in self.calls() if not c.startswith(("daemon", "reset-failed"))]


def start(box, root="ro"):
    box.offer("2.0.4")
    subprocess.run([str(box.dir / "stub/mount"), "-o", f"remount,{root}", "/"], check=True)
    assert box.run("dsync")[1]["result"] == "good", box.last()
    box.changed()
    return box


@pytest.fixture
def camera(tmp_path, monkeypatch):
    (tmp_path / "disk/usr/local/bin").mkdir(parents=True)
    (tmp_path / "disk/usr/local/bin").rmdir()
    monkeypatch.setattr(mi, "settle", camera_settles(mi.settle, tmp_path))
    c = Box(tmp_path, monkeypatch)
    yield start(c)
    c.close()


def camera_settles(real, tmp_path):
    """settle() knows a camera by its vcapture, which this table does not have."""
    def settle():
        (tmp_path / "run/work").mkdir(parents=True, exist_ok=True)
        real()
    return settle


@pytest.fixture
def master(tmp_path, monkeypatch):
    monkeypatch.setattr(Box, "NAME", "strih-snv")
    (tmp_path / "disk").mkdir()
    m = Box(tmp_path, monkeypatch)
    yield start(m, "rw")
    m.close()


def said(version, locked=True):
    return {"version": version, "is_locked": locked, "settled": locked}


CAM2, CAM3, CAM5, STREAM = "10.77.9.62", "10.77.9.63", "10.77.9.65", STREAM_SNV


def test_the_clock_is_one_of_the_programs_and_its_pin_is_the_one_there_is():
    import mediabox_wanted
    version = mi.pinned(REPO, "dsync")
    assert version and version == mediabox_wanted.pins()["dsync"]
    assert f'DANTESYNC_VERSION_PIN="${{DANTESYNC_VERSION_PIN:-{version}}}"' in (REPO / "scripts/dantesync-version-gate.sh").read_text()


def test_a_camera_takes_the_new_clock_in_one_window_and_starts_it_on_a_read_only_root(camera):
    camera.offer("2.0.5")
    rc, told = camera.run("dsync")
    assert (rc, told["result"], camera.has()) == (0, "done", "2.0.5"), told
    calls = [c for c in camera.changed() if "dsync" in c or "remount" in c]
    at = calls.index("stop dsync.service root=rw")
    assert calls[at - 1:at + 3] == ["-o remount,rw /", "stop dsync.service root=rw", "-o remount,ro /", "restart dsync.service root=ro"]
    assert camera.holds[-2:] == ["take", "give"] and not list(camera.disk.rglob("*.new"))
    assert camera.run("dsync")[1]["why"] == "right" and camera.changed() in ([], WINDOW)


def test_a_clock_that_does_not_lock_goes_back_and_is_not_tried_again(camera):
    camera.unlocked.add("2.0.5")
    camera.offer("2.0.5")
    rc, told = camera.run("dsync")
    assert (rc, told["result"], camera.has()) == (1, "back", "2.0.4") and "is_locked" in told["why"]
    assert (camera.dir / "clock").read_text() == "2.0.4\n" and (camera.dir / "root").read_text() == "ro\n"
    assert "not tried again" in camera.run("dsync")[1]["why"]


@pytest.mark.parametrize("fault", ["another sha256", "another version"])
def test_a_release_that_is_not_the_pinned_one_changes_nothing(camera, fault):
    camera.offer("2.0.5", **({"sha": "0" * 64} if fault == "another sha256" else {"says": "2.0.6"}))
    told = camera.run("dsync")[1]
    assert (told["result"], camera.has()) == ("waits", "2.0.4"), told
    assert not [c for c in camera.changed() if c.startswith(("stop", "restart"))]


@pytest.mark.parametrize("state", ["off", "disabled"])
def test_a_clock_that_somebody_switched_off_is_left_alone(camera, state):
    camera.offer("2.0.5")
    (camera.dir / state).touch()
    if state == "off":
        (camera.dir / "clock").unlink()
    assert camera.run("dsync")[1]["result"] == "waits" and camera.has() == "2.0.4"


def test_the_one_that_gives_the_date_goes_last(master):
    master.offer("2.0.5")
    for others, word in [({}, "no other computer of this hall runs 2.0.5 yet"),
                         ({CAM2: said("2.0.5"), CAM3: said("2.0.4")}, "cam3 runs 2.0.4"),
                         ({CAM2: said("2.0.5"), CAM5: said("2.0.5", False)}, "the clock of cam5 is not locked")]:
        master.others = others
        told = master.run("dsync")[1]
        assert told["result"] == "waits" and word in told["why"], told
    assert master.has() == "2.0.4" and not [c for c in master.changed() if c.startswith(("stop", "restart"))]
    master.others = {CAM2: said("2.0.5"), STREAM: said("2.0.5")}       # cam3 and cam5 are off
    assert master.run("dsync")[1]["result"] == "done" and master.has() == "2.0.5"
    master.others = {}
    assert master.run("dsync")[1]["why"] == "right"


def test_a_cut_on_the_one_that_gives_the_date_is_undone_whatever_the_others_run(master):
    master.offer("2.0.5")
    master.others = {CAM2: said("2.0.5")}
    good, mi.judge = mi.judge, lambda *_: (_ for _ in ()).throw(KeyboardInterrupt)
    try:
        with pytest.raises(KeyboardInterrupt):
            master.run("dsync")
    finally:
        mi.judge = good
    master.others = {CAM2: said("2.0.4")}
    rc, told = master.run("dsync")
    assert (rc, told["result"], master.has()) == (1, "back", "2.0.4"), told


def test_the_order_asks_only_computers_of_the_hall_that_install_by_themselves():
    import dsync_order
    names = {n for n, _ in dsync_order.others(REPO / "scripts", "strih-snv")}
    assert names == {"stream-snv", "cam2", "cam3", "cam5"}
    assert json.dumps(sorted(names)) and os.access(REPO / "scripts/lib/dsync-self.sh", os.R_OK)
