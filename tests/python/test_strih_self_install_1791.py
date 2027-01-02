"""Issue 1791, step 3d -- what a strih installs itself beside vswitcher: the intercom's hub, the tally and the machine service.

The run, the rows and the installers are the real ones, on strih-snv's own facts. Fake are the releases (file://), systemctl,
root's user database, the boot menu, and apt, which must never be called. The last test takes the machine service to a camera.
"""
import getpass
import hashlib
import io
import os
import tarfile
from pathlib import Path

import pytest
from tally_release_fake_1599 import fake_release_env
from test_cambox_self_install_1791 import REPO, WINDOW, Camera, mi
from test_cambox_self_install_1791 import STUBS as CAMERA_STUBS
from test_intercom_vswitcher_1658 import HUB, LIVE

INTERCOM, TALLY, MACHINE = "intercom-hub", "strih-tally", "mediabox-status"
FILE = {TALLY: "usr/local/lib/camera-box/strih_tally.py", MACHINE: "usr/local/bin/mediabox-status", INTERCOM: LIVE}
REAL = dict(mi.PROGRAMS)
STUBS = {
    "systemctl": '''echo "$* root=$(cat "$FAKE/root")" >> "$FAKE/calls"
case "$1" in
  show) u="$(printf '%s\\n' "$@" | grep '[.]service$' | head -n 1)"
    a=active; [ ! -e "$FAKE/down-$u" ] || a=inactive
    case "$*" in *--value*LoadState* | *LoadState*--value*) echo loaded ;; *--value*) echo "$a" ;;
      *) printf 'LoadState=loaded\\nActiveState=%s\\nUnitFileState=enabled\\nConditionResult=yes\\n' "$a" ;; esac ;;
  try-restart | start) if [ -e "$FAKE/cut" ]; then rm "$FAKE/cut"; kill -9 "$PPID"; fi ;;&
  stop) touch "$FAKE/down-$2" ;;
  start) rm -f "$FAKE/down-$2" ;;
  is-enabled) echo enabled ;;
  is-active) echo active ;;
esac''',
    "findmnt": CAMERA_STUBS["findmnt"], "mount": CAMERA_STUBS["mount"], "sync": ":", "fuser": ":",
    "apt-get": 'touch "$FAKE/apt"; exit 100',
    "dpkg-query": '[ -e "$FAKE/no-package" ] || printf "install ok installed"',
    "id": 'case "$*" in -u) echo 0 ;; *) exec /usr/bin/id "$@" ;; esac',
    "getent": 'case "$*" in "passwd mediabox-status") echo "x:x:1:1::/:/bin/sh" ;; *) exec /usr/bin/getent "$@" ;; esac',
    "update-grub": 'echo "linux fsck.repair=yes panic=10" > "$POWER_CUT_ROOT/boot/grub/grub.cfg"',
}


class Strih(Camera):
    NAME, STUBS = "strih-snv", STUBS
    BUNDLED = ("../systemd", *(p.name for p in (REPO / "scripts").iterdir() if p.suffix != ".pin" and p.name != "mediabox_install.py"))

    def __init__(self, tmp_path, monkeypatch, program):
        super().__init__(tmp_path, monkeypatch)
        self.which, self.file, self.served = program, self.disk / FILE[program], tmp_path / "served"
        self.air, self.others = {"stream": {"live": "no"}, "recording": {"active": False}}, []
        self.cuts = tmp_path / "home/.config/systemd/user/default.target.wants/vswitcher.target"
        self.cuts.parent.mkdir(parents=True)
        self.cuts.symlink_to("../vswitcher.target")
        monkeypatch.setattr(mi, "PROGRAMS", {
            "vswitcher": {"url": f"{self.url}/vswitcher", "target": "vswitcher.target"},
            program: {**REAL[program], "url": f"{self.url}/{program}"}})
        monkeypatch.setattr(mi, "HOME", str(tmp_path / "home"))
        monkeypatch.setattr(mi, "USER", getpass.getuser())
        box = self.disk
        for d in ("etc/default", "etc/systemd/system/intercom-hub.service.d", "etc/camera-box", "proc/sys/kernel", "dev", "boot/grub", "sys"):
            (box / d).mkdir(parents=True)
        (box / "etc/fstab").write_text("UUID=1 / ext4 rw 0 1\n")
        (box / "proc/sys/kernel/panic").write_text("10\n")
        for name, value in {
            "STRIH_VSWITCHER_ROOT": box, "STRIH_INTERCOM_RELEASE_URL": self.served.as_uri(), "OBS_BOX_ONLINE_CPUS": "0-15",
            "TALLY_RELEASE_URL": self.served.as_uri(),
            "STRIH_TALLY_PREFIX": box / "usr/local/lib/camera-box", "STRIH_TALLY_UNIT_DIR": box / "etc/systemd/system",
            "STRIH_TALLY_DEFAULT_FILE": box / "etc/default/strih-tally", "STRIH_TALLY_FW_ROOT": box, "STRIH_TALLY_PYTHON": "/bin/true",
            "STRIH_TALLY_FW_OWNER": getpass.getuser(), "STRIH_TALLY_RETRY_SLEEP": "0",
            "STRIH_TALLY_STATE_URL": self.url + "/none", "STRIH_TALLY_CONTRACT_URL": self.url + "/none",
            "STRIH_TALLY_RESOLVE_CMD": "false", "STRIH_TALLY_OBS_PROGRAM_CMD": "false",
            "MEDIABOX_STATUS_ROOT": box, "POWER_CUT_ROOT": box, "MEDIABOX_LOG_DIR": tmp_path, "RIG_AWAKE_SYS": box / "sys",
        }.items():
            monkeypatch.setenv(name, str(value))
        self.operators = box / "etc/camera-box/tally-wifi.conf"
        self.operators.write_text("made up\n")
        self.operators.chmod(0o600)
        os.utime(self.operators, (1, 2))      # a read would move the first

    def page(self, path):
        if path == "/vswitcher/api/v1/state":
            return self.air, 200
        if path != f"/{self.which}/api/status":
            return {}, 404
        problems = self.others + self.sick.get(self.small(), [])
        return {"version": self.small(), "state": "on", "health": "bad" if problems else "ok", "problems": problems}, 200

    def small(self):
        text = self.file.read_bytes().decode(errors="replace")
        return text.split("intercom-vswitcher/v" if self.which == INTERCOM else "version ")[1].split("/")[0].split()[0]

    def offer(self, version, pinned=True):
        """A release of the program and a bundle that pins it; not PINNED = a bundle from before it carried the program."""
        make = {INTERCOM: self._hub, TALLY: self._tally, MACHINE: self._machine}[self.which]
        return self.release(version, pins=make(version) if pinned else [])

    def _machine(self, version):
        text = f"\x7fELF version {version}\n"
        sha = hashlib.sha256(text.encode()).hexdigest()
        return [("bin/mediabox-status", text), ("bin/mediabox-status.sha256", f"{sha}  mediabox-status\n")]

    def _tally(self, version):
        env = fake_release_env(self.dir, version, service={"scripts/strih_tally.py": f"# version {version}\n"}, name=f"tally-{version}")
        self.served.mkdir(exist_ok=True)
        (self.served / f"v{version}").symlink_to(self.dir / f"tally-{version}/v{version}")
        return [("tally-release.pin", Path(env["TALLY_RELEASE_PIN_FILE"]).read_text())]

    def _hub(self, version):
        files = {"intercom-hub": HUB % version, "intercom-picture": f"#!/bin/sh\n# {version}\n", "intercom-hub.service": "[Service]\n",
                 "intercom-picture.service": f"[Service]\n# {version}\n"}
        files |= {f"intercom.{b}.toml": "[video]\n" for b in ("strih-snv", "strih-pp", "stream-snv", "stream-pp")}
        tgz = io.BytesIO()
        with tarfile.open(fileobj=tgz, mode="w:gz") as tar:
            for name, text in files.items():
                self._add(tar, name, text, 0o755)
        asset, sha = self.served / f"v{version}/intercom-hub-linux-amd64.tar.gz", hashlib.sha256(tgz.getvalue()).hexdigest()
        asset.parent.mkdir(parents=True)
        asset.write_bytes(tgz.getvalue())
        Path(f"{asset}.sha256").write_text(f"{sha}  x\n")
        return [("intercom-vswitcher-release.pin", f"INTERCOM_RELEASE_TAG=v{version}\nINTERCOM_RELEASE_SHA256={sha}\n")]

    def by_hand(self):
        """The program as a setup run left it: 1.0.0, known to be well."""
        self.offer("1.0.0")
        rows, cache = self.dir / "tree", self.dir / "by-hand"
        with tarfile.open(self.dir / "offer" / mi.BUNDLE) as tar:
            tar.extractall(rows, filter="data")
        cache.mkdir()
        mi.RUN.mkdir(exist_ok=True)
        if self.which == INTERCOM:      # strih-cutter chose it
            self.file.write_text("the hub of OBS")
        for verb in ("prepare", "install"):
            done = mi.rows(rows, verb, self.which, self.NAME, mi.USER, mi.HOME, cache=cache)
            assert done.returncode == 0, done.stdout
        assert self.run(self.which)[1]["result"] == "good", self.last()
        self.calls()


@pytest.fixture(params=[INTERCOM, TALLY, MACHINE])
def strih(request, tmp_path, monkeypatch):
    s = Strih(tmp_path, monkeypatch, request.param)
    s.by_hand()
    yield s
    s.close()
    assert not (tmp_path / "apt").exists(), "apt was called"
    assert (s.operators.stat().st_atime, s.operators.stat().st_mtime) == (1, 2), "the operator's file was read or written"
    assert s.operators.read_text() == "made up\n" and s.operators.stat().st_atime != 1, "this disk does not tell who read a file"


def test_a_new_version_comes_by_its_own_installer_and_the_next_one_too(strih):
    for version in ("1.1.0", "1.2.0"):
        strih.offer(version)
        rc, said = strih.run(strih.which)
        assert (rc, said["result"], strih.small()) == (0, "done", version)
    calls = strih.calls()
    assert [c for c in calls if c.split()[0] in ("try-restart", "start", "restart") and f"{strih.which}.service" in c], calls
    assert not [c for c in calls if "remount" in c] and strih.holds == ["take", "give"] * 2
    assert strih.run(strih.which)[1]["why"] == "right" and strih.calls() == []


@pytest.mark.parametrize("strih", [INTERCOM, TALLY], indirect=True)
def test_a_sick_version_goes_back_without_the_network(strih):
    strih.offer("1.1.0")
    strih.sick["1.1.0"] = ["it lost the cameras"]
    strih.on_take = lambda: strih.served.rename(strih.dir / "no-network")
    rc, said = strih.run(strih.which)
    assert (rc, said["result"], strih.small()) == (1, "back", "1.0.0"), said
    assert strih.run(strih.which)[1]["why"].endswith("it is not tried again")


@pytest.mark.parametrize("air", [{"stream": {"live": "yes"}, "recording": {"active": False}},
                                 {"stream": {"live": "no"}, "recording": {"active": True}}, {}])
def test_while_vswitcher_is_on_the_air_or_records_nothing_is_switched(strih, air):
    strih.offer("1.1.0")
    strih.air = air
    rc, said = strih.run(strih.which)
    assert (rc, said["result"], strih.small()) == (0, "waits", "1.0.0") and strih.holds == []
    assert not [c for c in strih.calls() if c.startswith(("stop", "start", "restart", "try-restart"))]


def test_a_run_that_was_cut_off_is_undone(strih, monkeypatch):
    strih.offer("1.1.0")

    def cut(*args, real=mi.put):
        real(*args)
        raise KeyboardInterrupt
    with monkeypatch.context() as m:
        m.setattr(mi, "put", cut)
        with pytest.raises(KeyboardInterrupt):
            strih.run(strih.which)
    assert strih.small() == "1.1.0"
    rc, said = strih.run(strih.which)
    assert (rc, said["result"], strih.small()) == (1, "back", "1.0.0") and "cut off" in said["why"]


@pytest.mark.parametrize("strih", [INTERCOM, TALLY], indirect=True)
def test_a_way_back_waits_for_the_end_of_a_recording_unless_the_program_is_down(strih):
    strih.offer("1.1.0")
    strih.run(strih.which)
    state = mi.read_json(mi.STATE / "state.json", {})
    strih.offer("1.2.0")
    strih.on_take = lambda: 1 / 0
    state["programs"][strih.which]["trying"] = state["programs"][strih.which]["good"]
    mi.write_json(mi.STATE / "state.json", state)
    strih.air = {"stream": {"live": "no"}, "recording": {"active": True}}
    holds = len(strih.holds)
    rc, said = strih.run(strih.which)
    assert (rc, said["result"], len(strih.holds)) == (0, "waits", holds) and "record" in said["why"]
    strih.on_take, strih.page = lambda: None, lambda path: (strih.air, 200) if "vswitcher" in path else ({}, 503)
    strih.run(strih.which)
    assert len(strih.holds) == holds + 2


@pytest.mark.parametrize("strih", [INTERCOM, TALLY], indirect=True)
def test_a_program_whose_installer_was_cut_off_is_restarted_by_the_next_one(strih):
    """Its files are right by then, and the one that runs may still be the other version."""
    strih.offer("1.1.0")
    bundle = mi.fetch_bundle((strih.dir / "offer").as_uri(), strih.url + "/may", strih.NAME)
    assert not mi.rows_call(bundle, "prepare", strih.which, strih.NAME).returncode
    (strih.dir / "cut").touch()
    assert mi.rows_call(bundle, "install", strih.which, strih.NAME).returncode and not (strih.dir / "cut").exists()
    for want in ("restart", "start"):
        strih.calls()
        assert not mi.rows_call(bundle, "install", strih.which, strih.NAME).returncode
        assert f"{want} {strih.which}.service root=rw" in strih.calls()


@pytest.mark.parametrize("strih", [INTERCOM, TALLY], indirect=True)
def test_while_obs_cuts_it_waits(strih):
    strih.offer("1.1.0")
    strih.cuts.unlink()
    if strih.which == INTERCOM:
        strih.file.unlink()
        strih.small = lambda: "1.0.0"       # the hub of OBS
    rc, said = strih.run(strih.which)
    assert (rc, said["result"]) == (0, "waits") and "here now" in said["why"] and strih.holds == []


@pytest.mark.parametrize("strih", [TALLY], indirect=True)
def test_a_missing_package_is_a_refusal_that_changes_nothing(strih):
    strih.offer("1.1.0")
    (strih.dir / "no-package").touch()
    rc, said = strih.run(TALLY)
    assert (rc, said["result"], strih.small()) == (0, "waits", "1.0.0") and "is not installed; nothing was changed" in said["why"]
    (strih.dir / "no-package").unlink()
    assert strih.run(TALLY)[1]["result"] == "done"


@pytest.mark.parametrize("strih", [MACHINE], indirect=True)
def test_the_machine_service_is_judged_by_itself_and_an_old_bundle_has_none(strih):
    strih.others = ["the service dsync does not run"]       # it says what ails the computer
    strih.offer("1.1.0")
    (strih.disk / "etc/mediabox/services.json").write_text("{}")
    assert strih.run(MACHINE)[1]["result"] == "done"
    assert INTERCOM in (strih.disk / "etc/mediabox/services.json").read_text()      # the facts of the new bundle came with it
    strih.offer("1.2.0", pinned=False)
    rc, said = strih.run(MACHINE)
    assert (rc, said["result"], said["wanted"], strih.small()) == (0, "none", None, "1.1.0")
    strih.offer("1.3.0")
    strih.small = lambda: "9.9.9"       # another one answers than the one that was put there
    assert strih.run(MACHINE)[1]["result"] == "broken"
    del strih.small
    assert strih.run(MACHINE)[1]["result"] == "back" and strih.small() == "1.1.0"


def test_a_camera_gets_the_machine_service_in_a_window_of_ours(tmp_path, monkeypatch):
    monkeypatch.setattr(Strih, "NAME", "cam5")
    camera = Strih(tmp_path, monkeypatch, MACHINE)
    camera.cuts.unlink()
    camera.power_on("1.1.0")
    camera.by_hand()
    camera.offer("1.1.0")
    assert camera.run(MACHINE)[1]["result"] == "done" and camera.small() == "1.1.0"
    calls = camera.calls()
    assert [c for c in calls if "remount" in c] == WINDOW * 3       # what was begun, the change, the way back
    assert f"start {MACHINE}.service root=ro" in calls and not (mi.RUN / "window").exists()
    assert camera.on_disk(MACHINE)["trying"] is None
    camera.close()
