"""Issue 1791, step 3b -- the small programs of a camera (the tally light, autofocus, the intercom) install themselves.

On the camera of test_cambox_self_install_1791.py, with their real installers and verdicts. Fake are the releases
(file://), systemctl, and what a test machine cannot be: root's own file, the persistent partition.
"""
import hashlib
import io
import json
import os
import shutil
import signal
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest
from cambox_intercom_fakes_1566 import BIN_TEXT, UNIT_TEXT, Box
from tally_release_fake_1599 import fake_release_env
from test_cambox_self_install_1791 import REPO, WINDOW, Camera, mi
from test_cambox_self_install_1791 import STUBS as CAMERA_STUBS

KEPT = "".join(f"{key}=made-up-{key}\n" for key in ("SSID", "PASSWORD", "OTA"))      # what only the camera has
TALLY, AUTOFOCUS = "cambox-tally", "autofocus"
FILE = {TALLY: "usr/local/sbin/cambox-tally", AUTOFOCUS: "usr/local/bin/autofocus"}
STUBS = {
    **CAMERA_STUBS,
    "findmnt": 'case "$*" in *FSTYPE*) echo ext4 ;; *) echo "$(cat "$FAKE/root"),relatime" ;; esac',
    "readlink": 'case "$*" in /var/lib/*) echo "private/${1##*/}" ;; *) exec /usr/bin/readlink "$@" ;; esac',
    "stat": '/usr/bin/stat "$@" | sed "s/^600:.*/600:root/"',
    "curl": 'a=("$@"); a=("${a[@]/http:\\/\\/127.0.0.1:9247/$FAKE_URL/cambox-tally}"); '
            'exec /usr/bin/curl "${a[@]/http:\\/\\/127.0.0.1:8797/$FAKE_URL/autofocus}"',
    # a run that is killed while the root is writable and the service is down
    "mount": '''case "$*" in *remount,ro*) if [ -e "$FAKE/held" ] && ls "$FAKE"/unit/*.down >/dev/null 2>&1; then
  echo "mount point is busy" >&2; exit 32; fi ;; esac
if [ "$*" = "-o remount,rw /" ] && [ -e "$FAKE/refused" ] && ls "$FAKE"/unit/*.down >/dev/null 2>&1; then exit 32; fi
''' + CAMERA_STUBS["mount"] + '''
if [ "$*" = "-o remount,rw /" ] && [ -e "$FAKE/cut" ] && [ -e "$FAKE/unit/$(cat "$FAKE/cut").down" ]; then
  rm "$FAKE/cut"; kill -9 "$(cat "$FAKE/pid")" 0
fi''',
    "systemctl": '''u="${*: -1}"; u="${u%.service}"; f="$FAKE/unit/$u"
case "$1 $u" in *vcapture* | daemon-reload*) ;; *) case "$1" in
  show) [ "$*" != "show -p LoadState --value $u" ] || { cat "$f.load"; exit 0; }
    a=active; [ ! -e "$f.down" ] || a=inactive
    printf 'LoadState=%s\\nActiveState=%s\\nUnitFileState=%s\\n' "$(cat "$f.load")" "$a" "$(cat "$f.enabled")"
    echo "ConditionResult=$(cat "$f.condition")"; exit 0 ;;
  is-enabled) cat "$f.enabled"; exit 0 ;;
  is-active) if [ -e "$f.down" ]; then echo inactive; exit 3; fi; echo active; exit 0 ;;
  stop) touch "$f.down" ;;
  start) rm -f "$f.down"; echo loaded > "$f.load" ;;
esac ;; esac
''' + CAMERA_STUBS["systemctl"],
}


class SmallCamera(Camera):
    NAME, STUBS = "cam5", STUBS
    BUNDLED = (*Camera.BUNDLED, "camera-set.sh", "mediabox_manifest.py", "mediabox-boxes", "mediabox-services", "strih-boxes")

    def __init__(self, tmp_path, monkeypatch, program):
        about = mi.PROGRAMS[program]
        super().__init__(tmp_path, monkeypatch)
        self.on_look = lambda: None
        self.which, self.state, self.served = program, "on", tmp_path / "served"
        self.names["PROGRAMS"] = {program: {**about, "url": f"{self.url}/{program}"}, **self.names["PROGRAMS"]}
        monkeypatch.setattr(mi, "PROGRAMS", self.names["PROGRAMS"])
        for name, value in {"CAMBOX_TALLY_ROOT": self.disk, "AUTOFOCUS_ROOT": self.disk, "FAKE_URL": self.url,
                            "TALLY_RELEASE_URL": self.served.as_uri(), "AUTOFOCUS_RELEASE_URL": self.served.as_uri()}.items():
            monkeypatch.setenv(name, str(value))
        for name in ("unit", "served", "memory"):
            (tmp_path / name).mkdir()
        (self.disk / "run").symlink_to(tmp_path / "memory")
        self.unit("enabled", "enabled")
        self.unit("condition", "yes")
        self.unit("load", "loaded")
        self.file = self.disk / FILE[program]

    def unit(self, what, text=""):
        (self.dir / "unit" / f"{self.which}.{what}").write_text(text)

    def small(self):
        """The version on the disk, which is the one that runs."""
        return self.file.read_text().split("version ")[1].split()[0]

    def page(self, path):
        if (self.dir / f"unit/{self.which}.down").exists():
            return {}, 503
        self.on_look()
        problems = self.sick.get(self.small(), [])
        return {"contract": 2, "version": self.small(), "state": self.state, "health": "bad" if problems else "ok", "links": [],
                "problems": problems, "machine": {"name": "cam5", "addresses": ["10.77.9.65"]}}, 200

    def offer_small(self, version, tree="1"):
        """A release of the program, served, and a bundle that pins it; vcapture stays as it is."""
        text = f"#!/bin/sh\n# version {version}\n"
        if self.which == TALLY:
            env = fake_release_env(self.dir, version, service={"scripts/cambox_tally.py": text}, name=f"tally-{version}-{tree}")
            shutil.copytree(self.dir / f"tally-{version}-{tree}/v{version}", self.served / f"v{version}", dirs_exist_ok=True)
            pin = ("tally-release.pin", Path(env["TALLY_RELEASE_PIN_FILE"]).read_text())
        else:
            files = {"autofocus-linux-amd64": text, "autofocus.service": "[Service]\n"}
            (self.served / f"v{version}").mkdir(exist_ok=True)
            for name, content in files.items():
                (self.served / f"v{version}" / name).write_text(content)
            shas = [hashlib.sha256(t.encode()).hexdigest() for t in files.values()]
            pin = ("autofocus-release.pin", (f"AUTOFOCUS_RELEASE_TAG=v{version}\nAUTOFOCUS_LINUX_AMD64_SHA256={shas[0]}\n"
                                             f'AUTOFOCUS_UNIT_SHA256={shas[1]}\nAUTOFOCUS_CAMERAS="cam5"\nAUTOFOCUS_RELAYS="cam5=http://cam5-shading.lan:8771"\n'))
        self.release("1.1.0", tree=version + tree, pins=[pin])

    def by_hand(self):
        """The camera as the deploy from dev1 left it: 1.0.0 with its secrets, the root read-only."""
        for name in ("etc/camera-box/tally-wifi.conf", "etc/autofocus/fohmixer-key"):
            (self.disk / name).parent.mkdir(parents=True, exist_ok=True)
            (self.disk / name).write_text(KEPT)
        self.power_on("1.1.0")
        self.offer_small("1.0.0")
        cache, rows = self.dir / "by-hand", self.dir / "tree"
        with tarfile.open(self.dir / "offer" / mi.BUNDLE) as tar:
            tar.extractall(rows, filter="data")
        for verb in ("prepare", "install"):
            subprocess.run(["bash", str(rows / "scripts/mediabox-install-rows.sh"), verb, self.which, "cam5"], check=True,
                           env={**os.environ, "CAMBOX_SELF_MARK": str(self.dir / "mark"),
                                f"{mi.shell_name(self.which)}_RELEASE_CACHE": str(cache)})
        self.calls()

    def changed(self):
        return [c for c in self.calls() if not c.startswith("show")]


@pytest.fixture(params=[TALLY, AUTOFOCUS])
def camera(request, tmp_path, monkeypatch):
    c = SmallCamera(tmp_path, monkeypatch, request.param)
    c.by_hand()
    assert c.run(request.param)[1]["result"] == "good"
    c.changed()
    yield c
    c.close()


def test_a_new_version_comes_by_its_own_installer_and_no_secret_leaves_its_place(camera):
    p = camera.which
    camera.offer_small("1.1.0")
    rc, said = camera.run(p)
    assert (rc, said["result"], camera.small()) == (0, "done", "1.1.0")
    change = [f"stop {p} root=ro", "-o remount,rw /", f"enable {p} root=rw", "-o remount,ro /", "daemon-reload root=ro", f"start {p} root=ro"]
    assert camera.changed() == [*WINDOW, *change, *WINDOW] and camera.holds == ["take", "give"]
    assert camera.on_disk(p)["trying"] is None and not (mi.RUN / "window").exists()
    assert {d.name for d in (camera.disk / "state/archives" / p).iterdir()} == {"v1.1.0"}
    for name in ("etc/camera-box/tally-wifi.conf", "etc/autofocus/fohmixer-key"):
        assert (camera.disk / name).read_text() == KEPT
    for place in (mi.STATE, mi.RUN, camera.disk / "state"):
        assert not [f for f in place.rglob("*") if f.is_file() and b"made-up-" in f.read_bytes()]


def test_a_sick_version_goes_back_without_the_network(camera):
    camera.offer_small("1.1.0")
    camera.sick["1.1.0"] = ["it lost its light"]
    camera.on_take = lambda: shutil.rmtree(camera.served)
    rc, said = camera.run(camera.which)
    assert (rc, said["result"], camera.small()) == (1, "back", "1.0.0")
    assert camera.on_disk(camera.which)["refused"] == ["1.1.0"]
    assert camera.run(camera.which)[1]["result"] == "none" and camera.holds == ["take", "give"]


def test_a_root_that_did_not_close_leaves_nothing_down_for_good(camera):
    """Somebody holds the disk while the installer closes its window: neither version starts, the next run brings one back."""
    p = camera.which
    camera.offer_small("1.1.0")
    (camera.dir / "held").touch()
    assert camera.run(p)[1]["result"] == "broken" and (camera.dir / f"unit/{p}.down").exists()
    (camera.dir / "held").unlink()
    assert camera.run(p)[1]["result"] == "back"
    assert camera.small() == "1.0.0" and not (camera.dir / f"unit/{p}.down").exists()
    assert (camera.dir / "root").read_text() == "ro\n" and camera.on_disk(p)["trying"] is None


def test_an_installer_that_refused_is_asked_again(camera):
    camera.offer_small("1.1.0")
    (camera.dir / "refused").touch()
    rc, said = camera.run(camera.which)
    assert (rc, said["result"], camera.small()) == (0, "waits", "1.0.0") and "nothing was changed" in said["why"]
    assert camera.on_disk(camera.which)["trying"] is None and not camera.on_disk(camera.which)["refused"]
    (camera.dir / "refused").unlink()
    assert camera.run(camera.which)[1]["result"] == "done"


def test_one_that_somebody_switches_off_while_it_is_judged_is_not_sick(camera):
    camera.offer_small("1.1.0")

    def switched_off():
        """On in the first answer of the new version, off from then on."""
        if camera.small() == "1.1.0":
            camera.seen.append(1)
            camera.state = "on" if len(camera.seen) < 4 else "off"
    camera.on_look = switched_off
    assert camera.run(camera.which)[1]["result"] == "done" and camera.state == "off"
    assert camera.run(camera.which)[1]["result"] == "waits" and camera.small() == "1.1.0"


def test_a_kept_release_that_lost_its_bytes_is_fetched_again(camera):
    kept = [f for f in (mi.STATE / "archives" / camera.which / "v1.0.0").iterdir()]
    for f in kept:
        f.write_bytes(b"")
    camera.offer_small("1.1.0")
    camera.sick["1.1.0"] = ["it lost its light"]
    camera.on_take = lambda: shutil.rmtree(camera.served)
    assert camera.run(camera.which)[1]["result"] == "back" and camera.small() == "1.0.0"


@pytest.mark.parametrize("power", ["cut", "on"])
def test_a_run_killed_in_the_window_is_undone_and_the_root_closed(camera, power):
    p = camera.which
    camera.offer_small("1.1.0")
    (camera.dir / "cut").write_text(p)
    code = f"import os, mediabox_install as m\nfrom pathlib import PosixPath\nopen({str(camera.dir / 'pid')!r}, 'w').write(str(os.getpid()))\n"
    code += "".join(f"m.{n} = {v!r}\n" for n, v in camera.names.items()) + "m.main([])"
    died = subprocess.run([sys.executable, "-c", code], cwd=REPO / "scripts", check=False, capture_output=True, text=True)
    assert died.returncode == -signal.SIGKILL, died.stderr
    assert (camera.dir / "root").read_text() == "rw\n" and (mi.RUN / "window").exists()
    assert camera.on_disk(p)["trying"]
    if power == "cut":
        subprocess.run([str(camera.dir / "stub/mount"), "-o", "remount,ro", "/"], check=True)
        camera.reboot()
        camera.unit("load", "masked")       # the cut left an empty unit file
    rc, said = camera.run(p)
    assert (rc, said["result"], camera.small()) == (1, "back", "1.0.0") and "cut off" in said["why"]
    assert (camera.dir / "root").read_text() == "ro\n" and camera.on_disk(p)["trying"] is None
    assert not (camera.dir / f"unit/{p}.down").exists()


@pytest.mark.parametrize("off", ["disabled", "stopped", "rig", "state", "not declared"])
def test_one_that_is_off_or_not_meant_for_this_camera_is_not_touched(camera, off, monkeypatch):
    if off == "state":
        camera.state = "off"
    elif off == "not declared":
        mi.MACHINE.write_text('{"name": "cam99"}')
        monkeypatch.setattr(camera, "NAME", "cam99")
    elif off == "disabled":     # its installer would enable it again, also when somebody started it by hand
        camera.unit("enabled", "disabled")
    else:
        camera.unit("down")
        if off == "rig":
            camera.unit("condition", "no")
    camera.offer_small("1.1.0")
    _, said = camera.run(camera.which)
    assert camera.small() == "1.0.0" and camera.holds == []
    assert not [c for c in camera.changed() if camera.which in c]
    assert said is None if off == "not declared" else said["result"] == "waits"


def test_nothing_is_written_when_no_pin_moved(camera):
    camera.offer_small("1.0.0", tree="2")
    assert camera.run(camera.which)[1]["result"] == "good"
    assert camera.changed() == [] and camera.holds == []


def test_a_root_somebody_else_has_open_keeps_the_program(camera):
    camera.offer_small("1.1.0")
    subprocess.run([str(camera.dir / "stub/mount"), "-o", "remount,rw", "/"], check=True)
    camera.calls()
    assert camera.run(camera.which)[1]["result"] == "waits"
    assert camera.small() == "1.0.0" and camera.changed() == [] and (camera.dir / "root").read_text() == "rw\n"


# --- the intercom: its installer wants the card, UDP 6980 and every process of the camera, so it runs on that fake ---

def intercom(tmp_path, monkeypatch, **box):
    """A `service` camera and a bundle whose pin names a release 9.9.9; it was prepared, and the network is gone."""
    b = Box(tmp_path, mode="service", **box)
    tree, cache = tmp_path / "tree", tmp_path / "cache"
    (tree / "scripts").mkdir(parents=True)
    for name in ("lib", "camera-set.sh", "mediabox-install-rows.sh"):
        (tree / "scripts" / name).symlink_to(REPO / "scripts" / name)
    program = BIN_TEXT.replace("#!/bin/sh\n", '#!/bin/sh\n[ "$1" != --version ] || { echo "intercom-cambox 9.9.9 (abc)"; exit 0; }\n')
    tgz = io.BytesIO()
    with tarfile.open(fileobj=tgz, mode="w:gz") as tar:
        Camera._add(tar, "intercom-cambox", program, 0o755)
        Camera._add(tar, "intercom-cambox.service", UNIT_TEXT)
    served = tmp_path / "served/v9.9.9/intercom-cambox-linux-amd64.tar.gz"
    served.parent.mkdir(parents=True)
    served.write_bytes(tgz.getvalue())
    Path(f"{served}.sha256").write_text(hashlib.sha256(tgz.getvalue()).hexdigest())
    (tree / "scripts/cambox-intercom-release.pin").write_text(
        f"INTERCOM_CAMBOX_RELEASE_TAG=v9.9.9\nINTERCOM_CAMBOX_RELEASE_SHA256={hashlib.sha256(tgz.getvalue()).hexdigest()}\n")
    monkeypatch.setenv("CAMBOX_INTERCOM_RELEASE_URL", (tmp_path / "served").as_uri())

    def rows(verb):
        return subprocess.run(["bash", str(tree / "scripts/mediabox-install-rows.sh"), verb, "intercom-cambox", "cam7"], text=True,
                              env={**os.environ, **b.env(), "PATH": f"{b.stub}:/usr/bin:/bin", "CAMBOX_INTERCOM_FS": str(b.fs),
                                   "CAMBOX_SELF_MARK": str(tmp_path / "run/window"), "INTERCOM_CAMBOX_RELEASE_CACHE": str(cache)},
                              capture_output=True, check=False)
    assert rows("kept").returncode == 1 and rows("prepare").returncode == 0 and rows("kept").returncode == 0
    shutil.rmtree(tmp_path / "served")
    return b, rows, program


@pytest.mark.parametrize("before", ["it runs", "a cut left it down"])
def test_the_intercom_is_replaced_from_the_cache_and_holds_the_card_again(tmp_path, monkeypatch, before):
    box, rows, program = intercom(tmp_path, monkeypatch)
    if before != "it runs":
        box.sim("kill(m['svc']['pid']); m['svc'].update(active='inactive', sub='dead', pid=0)")
    assert rows("about").stdout == ("" if before == "it runs" else "down|its service does not run\n")
    done = rows("install")
    assert done.returncode == 0, done.stdout + done.stderr
    assert (box.fs / "usr/local/bin/intercom-cambox").read_text() == program
    m = box.machine()
    assert m["svc"]["active"] == "active" and m["c"] == m["p"] == m["port"] == m["svc"]["pid"]
    log = (box.state / "log").read_text()
    assert "CONFLICT" not in log and "restart vcapture" not in log and (box.state / "root").read_text() == "ro\n"
    assert not (tmp_path / "run/window").exists()
    row = rows("grade").stdout      # the fake has no scheduler: the files and the owner are what it can show
    assert "(intercom-cambox-release)" in row and "status page" not in row and "is not the pinned" not in row


def test_the_intercom_stands_aside_while_the_rig_has_the_card(tmp_path, monkeypatch):
    box, rows, _ = intercom(tmp_path, monkeypatch, rig=True)
    was = (box.fs / "usr/local/bin/intercom-cambox").read_text()
    assert rows("about").stdout.startswith("down|")   # this fake tells no condition
    assert rows("install").returncode == 1 and (box.fs / "usr/local/bin/intercom-cambox").read_text() == was


def test_the_address_of_the_intercom_is_the_first_of_this_computer(monkeypatch, tmp_path):
    (tmp_path / "machine.json").write_text(json.dumps({"name": "cam5", "addresses": ["10.0.0.5", "10.0.1.5"]}))
    monkeypatch.setattr(mi, "MACHINE", tmp_path / "machine.json")
    monkeypatch.setattr(mi, "maybe", lambda url: {"version": "v2.0.11", "asked": url})
    assert mi.status_of("intercom-cambox")["asked"] == "http://10.0.0.5:8793/api/status" and mi.installed("intercom-cambox") == "2.0.11"
