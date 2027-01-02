"""issue 1656: vswitcher is on the strih, as pinned and as the box facts say, and does not run.

The real library (scripts/lib/strih-vswitcher.sh) with the real fact files installs a small release made
here into a temp home, twice. Fakes only for what leaves the box or needs root: systemd-tmpfiles, and a
systemctl that fails the test when anything calls it.
"""
import hashlib
import json
import os
import re
import subprocess
from pathlib import Path

import pytest

from snv_facts_1584 import STREAM_SNV, STRIH_SNV

REPO = Path(__file__).resolve().parents[2]
PROVISION = REPO / "scripts" / "lib" / "strih-provision.sh"
BASELINE = REPO / "scripts" / "lib" / "obs-box-baseline.sh"
NDI_SENDERS = f"{STRIH_SNV},{STREAM_SNV}"
UNITS = ["vswitcher-engine.service", "vswitcher-live.service", "vswitcher-media.service", "vswitcher-output@.service", "vswitcher-pages.service",
         "vswitcher-server.service", "vswitcher-tray.service", "vswitcher-view.service", "vswitcher.target"]
USER = subprocess.run(["id", "-un"], capture_output=True, text=True, check=True).stdout.strip()


def _sha(data):
    return hashlib.sha256(data).hexdigest()


class Box:
    def __init__(self, tmp):
        self.tmp, self.home, self.root = tmp, tmp / "home", tmp / "fs"
        (self.home / ".camera-box").mkdir(parents=True)
        self.root.mkdir()
        for d in (self.home / ".ndi", self.root / "etc/ndi"):   # as setup-strih step 4b leaves them
            d.mkdir(parents=True)
            (d / "ndi-config.v1.json").write_text(json.dumps({"ndi": {"networks": {"ips": NDI_SENDERS}}}) + "\n")
        (self.root / "usr/lib/nstack").mkdir(parents=True)
        (self.root / "usr/lib/nstack/libnstack.so").write_text("nstack")
        self.output({"connector": "HDMI-0", "view": "program"})
        self.fake = tmp / "bin"
        self.fake.mkdir()
        self._tool("systemctl", 'echo "$*" >> "%s"; exit 1' % (tmp / "systemctl.log"))
        self._tool("systemd-tmpfiles", 'echo "$*" >> "%s"' % (tmp / "tmpfiles.log"))

    def _tool(self, name, body):
        p = self.fake / name
        p.write_text("#!/bin/bash\n%s\n" % body)
        p.chmod(0o755)

    def output(self, cfg):
        (self.home / ".camera-box" / "drm-output.json").write_text(json.dumps(cfg))

    def release(self, tag, sha=None):
        """A release archive as vswitcher builds it, served as a file, and the pin that names it."""
        top = self.tmp / "src" / tag / ("vswitcher-" + tag)
        (top / "bin").mkdir(parents=True)
        (top / "systemd").mkdir()
        (top / "bin" / "vswitcher-engine").write_text("engine " + tag)
        for u in UNITS:
            (top / "systemd" / u).write_text("# %s %s\n" % (u, tag))
        files = sorted(p for p in top.rglob("*") if p.is_file())
        (top / "SHA256SUMS").write_text("".join("%s  %s\n" % (_sha(p.read_bytes()), p.relative_to(top)) for p in files))
        out = self.tmp / "www" / tag
        out.mkdir(parents=True)
        archive = out / ("vswitcher-%s-linux-amd64.tar.zst" % tag)
        subprocess.run(["tar", "--zstd", "-cf", archive, "-C", top.parent, top.name], check=True)
        (self.tmp / "pin").write_text("VSWITCHER_RELEASE_TAG=%s\nVSWITCHER_LINUX_AMD64_SHA256=%s\n"
                                      % (tag, sha or _sha(archive.read_bytes())))

    def run(self, script, box="strih-snv", **extra):
        env = {k: v for k, v in os.environ.items() if not k.startswith(("STRIH_", "OBS_"))}
        env.update(PATH="%s:%s" % (self.fake, env["PATH"]), VSWITCHER_PIN_FILE=str(self.tmp / "pin"),
                   VSWITCHER_RELEASE_URL="file://%s" % (self.tmp / "www"),
                   VSWITCHER_RELEASE_CACHE=str(self.tmp / "cache"), STRIH_VSWITCHER_ROOT=str(self.root),
                   OBS_BOX_ONLINE_CPUS="0-15", STRIH_DANTE_INPUT_IFACE="enp7s0.70", **extra)
        return subprocess.run(
            ["bash", "-c", 'set -euo pipefail\n. "$1"; . "$2"\nstrih_box_load "$3"\n' + script, "t",
             str(BASELINE), str(PROVISION), box, str(REPO), str(self.home), USER],
            capture_output=True, text=True, env=env, timeout=120)

    def install(self, **kw):
        return self.run('strih_vswitcher_install "$4" "$5" "$6"', **kw)

    def rows(self, **kw):
        r = self.run('strih_vswitcher_grade_rows "$4" "$5" "$6"', **kw)
        assert r.returncode == 0, r.stderr
        return dict(reversed(x.split("|", 1)) for x in r.stdout.splitlines())

    def read(self, path):
        return (self.home / path).read_text()

    def tree(self):
        return {str(p.relative_to(self.tmp)): (p.lstat().st_mtime_ns, os.readlink(p) if p.is_symlink() else None)
                for base in (self.home, self.root) for p in base.rglob("*") if not p.is_dir() or p.is_symlink()}


@pytest.fixture
def box(tmp_path):
    b = Box(tmp_path)
    b.release("v1.0.0")
    return b


def _options(text):
    return [x for x in text.splitlines() if x.startswith("OPTIONS=")]


def test_the_box_facts_become_the_options_of_the_engine_and_of_the_recordings(box):
    r = box.install()
    assert r.returncode == 0, r.stderr
    assert "\nVSWITCHER_PROGRAM_WAITS=2\n" in box.read(".config/vswitcher/engine.env")
    assert _options(box.read(".config/vswitcher/engine.env")) == [
        "OPTIONS=--box strih-snv --camera cam2=0.0.0.0:7002 --camera cam3=0.0.0.0:7003 --camera cam5=0.0.0.0:7000"
        " --output HDMI-0=program --program stream-snv.lan:7100 --share-group video"]
    media = box.read(".config/vswitcher/media.env")
    assert "FOLDER=/srv/_REC\n" in media
    assert _options(media) == ["OPTIONS=--dante strih-snv-vswitcher --dante-interface enp7s0.70 --dante-slot 2"
                               ' --dante-left "PA 0DB L" --dante-right "PA 0DB R"'
                               " --dante-state %s/.local/state/vswitcher/dante.json" % box.home]
    assert _options(box.read(".config/vswitcher/tray.env")) == ["OPTIONS=--url https://vswitchersnv.newlevel.media"]


def test_ndi_goes_through_our_library_over_the_one_network(box):
    """issue 1669: both NDI configs name the network, their sender lists stay, and the grade sees each part missing."""
    assert box.install().returncode == 0
    assert "\nVSWITCHER_NDI=nstack\n" in box.read(".config/vswitcher/engine.env")
    assert "\nVSWITCHER_NDI=nstack\n" in box.read(".config/vswitcher/media.env")   # issue 1692: what it sends
    files = [box.home / ".ndi/ndi-config.v1.json", box.root / "etc/ndi/ndi-config.v1.json"]
    for f in files:
        assert json.loads(f.read_text()) == {"ndi": {"networks": {"ips": NDI_SENDERS},
                                                     "adapters": {"allowed": [STRIH_SNV]}}}
    row = "(vswitcher-ndi) our own library is here and NDI uses only " + STRIH_SNV
    assert box.rows()[row] == "OK"
    lib = box.root / "usr/lib/nstack/libnstack.so"
    for f in (*files, lib):
        kept = f.read_text()
        f.unlink()
        bad = [t for t, v in box.rows().items() if t.startswith("(vswitcher-ndi)") and v == "FAIL"]
        assert len(bad) == 1 and f.name in bad[0], bad
        f.write_text(kept)
    lib.unlink()
    r = box.install()
    assert r.returncode == 0 and "WARN: /usr/lib/nstack/libnstack.so is not here" in r.stdout


def test_vswitcher_deletes_old_recordings_at_both_venues_and_only_with_the_fact(box):
    """issue 1732: a wrong or extra line here deletes recordings for good."""
    keep = lambda: [x for x in box.read(".config/vswitcher/media.env").splitlines() if x.startswith("VSWITCHER_KEEP")]
    assert box.install(box="strih-snv").returncode == 0
    assert keep() == ["VSWITCHER_KEEP_FREE_GB=60"]
    assert "\nVSWITCHER_PROGRAM_HOURS=5\n" in box.read(".config/vswitcher/media.env")
    r = box.install(box="strih-pp")
    assert r.returncode == 0, r.stderr
    assert keep() == ["VSWITCHER_KEEP_FREE_GB=60"]  # owner 29.12.2026: Poprad the same
    stub = ('. "$1"; strih_box_fact() { case "$1" in *KEEP_FREE_GB) echo none ;; *) echo Program ;; esac; }; '
            'strih_vswitcher_dante() { echo "x-vswitcher 5"; }; _strih_dante_input_iface() { echo eth0; }; '
            'strih_vswitcher_media_env /h')
    r = subprocess.run(["bash", "-euc", stub, "t", str(REPO / "scripts/lib/strih-vswitcher.sh")], capture_output=True, text=True)
    assert r.returncode == 0 and "OPTIONS=" in r.stdout and "KEEP_FREE" not in r.stdout, r.stdout + r.stderr


@pytest.mark.parametrize("role,gb,ok", [("strih", "60", True), ("strih", "none", True), ("stream", "none", True),
                                        ("stream", "60", False), ("strih", "0", False), ("strih", "6", False),
                                        ("strih", "", False), ("strih", "1000", False), ("strih", "60G", False)])
def test_the_room_kept_free_is_a_sane_number(role, gb, ok):
    r = subprocess.run(["bash", "-c", '. "$1"; _strih_box_recordings_ok box "$2" "$3"', "t",
                        str(REPO / "scripts/lib/strih-box-recordings-facts.sh"), role, gb], capture_output=True, text=True)
    assert (r.returncode == 0) is ok
    assert ok or "STRIH_RECORDINGS_KEEP_FREE_GB" in r.stderr


def test_a_screen_gets_the_mode_that_the_box_says(box):
    """issue 1760: the TV of the vestibule at Poprad loses the signal at its own 1920x1080@60."""
    assert box.install().returncode == 0
    assert not list((box.home / ".config/vswitcher").glob("output-*"))
    r = box.install(box="strih-pp")
    assert r.returncode == 0, r.stderr
    assert _options(box.read(".config/vswitcher/output-HDMI-1.env")) == ["OPTIONS=--mode 1280x720@60"]
    row = lambda: _state(box.rows(box="strih-pp"), "vswitcher-config")
    before = row()
    (box.home / ".config/vswitcher/output-HDMI-1.env").write_text("OPTIONS=\n")
    assert "output-HDMI-1.env" not in before[1] and row()[0] == "FAIL" and "output-HDMI-1.env" in row()[1]


def test_the_window_with_the_page_has_the_cores_of_obs_where_the_box_has_one(box):
    dropin = ".config/systemd/user/vswitcher-page-app.service.d/10-camera-box.conf"
    assert box.install().returncode == 0
    assert not (box.home / dropin).exists()
    assert box.install(box="strih-pp").returncode == 0
    assert "\n[Service]\nCPUAffinity=2-7,10-15\n" in box.read(dropin) and "ExecCondition" not in box.read(dropin)


@pytest.mark.parametrize("role,window,modes,ok", [
    ("strih", "yes", "HDMI-1=1280x720@60", True), ("strih", "no", "none", True), ("stream", "no", "none", True),
    ("strih", "yes", "HDMI-1=1280x720@60 HDMI-0=1920x1080@30", True), ("stream", "yes", "none", False),
    ("stream", "no", "HDMI-1=1280x720@60", False), ("strih", "", "none", False), ("strih", "no", "", False),
    ("strih", "no", "HDMI-1=720p", False), ("strih", "no", "../x=1280x720@60", False)])
def test_the_screens_of_the_box_are_said_well(role, window, modes, ok):
    r = subprocess.run(["bash", "-c", '. "$1"; _strih_box_vswitcher_screens_ok box "$2" "$3" "$4"', "t",
                        str(REPO / "scripts/lib/strih-box-recordings-facts.sh"), role, window, modes],
                       capture_output=True, text=True)
    assert (r.returncode == 0) is ok
    assert ok or "STRIH_VSWITCHER_" in r.stderr


def test_it_gets_the_cores_of_obs_and_the_shared_folder(box):
    assert box.install().returncode == 0
    for u in UNITS[:-1]:
        assert "\n[Service]\nCPUAffinity=4-15\n" in box.read(".config/systemd/user/%s.d/10-camera-box.conf" % u)
    conf = (box.root / "etc/tmpfiles.d/vswitcher-share.conf").read_text()
    assert "\nd /run/vstack/share 0750 %s video -\n" % USER in conf
    assert (box.tmp / "tmpfiles.log").read_text() == "--create %s/etc/tmpfiles.d/vswitcher-share.conf\n" % box.root


# obs-rig allowed: 0 = OBS is on, 1 = off, anything else = it is broken, and then OBS starts
@pytest.mark.parametrize("active,rig,starts", [(False, 1, True), (True, 0, False), (True, 1, False), (False, 0, False),
                                               (False, 2, False), (False, 101, False), (False, None, False)])
def test_the_engine_starts_only_when_obs_is_off_and_gone(box, active, rig, starts):
    assert box.install().returncode == 0
    for u in UNITS[:-1]:
        text = box.read(".config/systemd/user/%s.d/10-camera-box.conf" % u)
        assert ("ExecCondition=" in text) == (u in ("vswitcher-engine.service", "vswitcher-output@.service")), u
    text = box.read(".config/systemd/user/vswitcher-engine.service.d/10-camera-box.conf")
    cmd = re.search(r"^ExecCondition=/bin/sh -c '(.*)'$", text, re.M)[1]
    assert "--state-file %S/obs-rig/state.json" in cmd
    box._tool("systemctl", "exit %d" % (0 if active else 3))
    if rig is not None:
        box._tool("obs-rig", "exit %d" % rig)
    cmd = cmd.replace("$$", "$").replace("/opt/obs-genlock/bin/obs-rig", str(box.fake / "obs-rig"))
    r = subprocess.run(["/bin/sh", "-c", cmd], env={"PATH": "%s:/usr/bin:/bin" % box.fake})
    assert (r.returncode == 0) == starts


@pytest.mark.parametrize("cuts,verb", [(False, "restart"), (True, "start")])
def test_only_the_page_and_its_icon_are_started_and_never_restarted_under_a_vswitcher_that_cuts(box, cuts, verb):
    log = box.tmp / "systemctl.log"
    box._tool("systemctl", 'echo "$*" >> "%s"; case "$*" in *is-active*) exit %d ;; esac' % (log, 0 if cuts else 3))
    r = box.install()
    assert r.returncode == 0 and "WARN" not in r.stdout, r.stdout + r.stderr
    always = "vswitcher-server.service vswitcher-tray.service"
    assert log.read_text().splitlines() == ["--user is-active --quiet vswitcher-engine.service", "--user daemon-reload",
                                            "--user enable --quiet " + always, "--user %s %s" % (verb, always)]


def test_a_box_without_a_session_is_installed_and_told(box):
    r = box.install()
    assert r.returncode == 0 and "WARN: vswitcher-server.service vswitcher-tray.service not started" in r.stdout
    assert _state(box.rows(), "vswitcher-page")[0] == "FAIL"


def test_a_second_run_changes_nothing(box):
    assert box.install().returncode == 0
    before = box.tree()
    r = box.install()
    assert r.returncode == 0, r.stderr
    assert box.tree() == before


def test_an_update_keeps_the_version_before_and_removes_the_older_one(box):
    assert box.install().returncode == 0
    for tag in ("v1.1.0", "v1.2.0"):
        box.release(tag)
        r = box.install()
        assert r.returncode == 0, r.stderr
    lib = box.home / ".local/lib"
    assert os.readlink(lib / "vswitcher") == "vswitcher-v1.2.0"
    assert sorted(p.name for p in lib.iterdir()) == ["vswitcher", "vswitcher-v1.1.0", "vswitcher-v1.2.0"]
    assert box.read(".config/systemd/user/vswitcher.target") == "# vswitcher.target v1.2.0\n"


def test_another_archive_than_the_pinned_one_is_refused_and_nothing_is_written(box):
    (box.tmp / "pin").write_text("VSWITCHER_RELEASE_TAG=v1.0.0\nVSWITCHER_LINUX_AMD64_SHA256=%s\n" % ("0" * 64))
    before = box.tree()
    r = box.install()
    assert r.returncode == 1 and "is not the pinned one" in r.stderr
    assert box.tree() == before and not [p for p in (box.tmp / "cache").rglob("*") if p.is_file()]


def test_a_screen_setting_that_does_not_parse_stops_before_anything_is_written(box):
    box.output({"connector": "HDMI-0", "view": "preview"})
    before = box.tree()
    r = box.install()
    assert r.returncode == 1 and "drm-output.json" in r.stderr
    assert box.tree() == before


def test_poprad_gets_it_with_its_own_cameras_and_dante_slot(box):
    """issue 1711: strih-pp from the same setup, only the facts differ (the slot is dstack issue 708's)."""
    r = box.run('strih_box_load strih-pp >/dev/null; export STRIH_DANTE_INPUT_IFACE=enp5s0f1.70\n'
                'strih_vswitcher_engine_env /h; strih_vswitcher_media_env /h; strih_vswitcher_tray_env')
    assert r.returncode == 0, r.stderr
    for want in ("--box strih-pp --camera cam1=0.0.0.0:7001 --camera cam4=0.0.0.0:7004 --camera cam6=0.0.0.0:7006 "
                 "--camera cam7=0.0.0.0:7007 --program ", "--dante strih-pp-vswitcher --dante-interface enp5s0f1.70 --dante-slot 3 ",
                 '--dante-left "STREAM L" --dante-right "STREAM R"', "--url https://vswitcherpp.newlevel.media\n"):
        assert want in r.stdout, want


def test_a_box_without_the_fact_gets_nothing(box):
    before = box.tree()
    r = box.install(box="stream-pp")
    assert r.returncode == 0 and "no vswitcher on this box" in r.stdout
    assert box.tree() == before
    assert list(box.rows(box="stream-pp").values()) == ["NOTE"]


def test_dante_ports_that_are_not_one_slot_are_refused(box):
    r = box.run('strih_lx_dante_devices() { echo "x-vswitcher=4442:8803:4457"; }; strih_vswitcher_dante')
    assert r.returncode == 1 and "not one Dante slot" in r.stderr


def _state(rows, name):
    hit = [(s, t) for t, s in rows.items() if t.startswith("(%s)" % name)]
    assert len(hit) == 1, rows
    return hit[0]


def test_the_grade_sees_a_second_window_of_vswitcher(box):
    """issue 1760: only on the box whose window is the page."""
    wants = box.home / ".config/systemd/user/vswitcher.target.wants"
    for name, want in (("strih-snv", "OK"), ("strih-pp", "FAIL")):
        assert box.install(box=name).returncode == 0
        wants.mkdir(exist_ok=True)
        (wants / "vswitcher-view.service").unlink(missing_ok=True)
        assert _state(box.rows(box=name), "vswitcher-config")[0] == "OK"
        (wants / "vswitcher-view.service").symlink_to("../vswitcher-view.service")
        state, text = _state(box.rows(box=name), "vswitcher-config")
        assert state == want and (want == "OK" or "vswitcher-view.service" in text)


def test_the_grade_sees_each_kind_of_drift(box):
    assert _state(box.rows(), "vswitcher-release")[0] == "FAIL"
    assert box.install().returncode == 0
    rows = box.rows()
    assert _state(rows, "vswitcher-release")[0] == "OK" and _state(rows, "vswitcher-config")[0] == "OK"
    assert _state(rows, "vswitcher-state") == ("NOTE", "(vswitcher-state) OBS is chosen on this box")
    assert _state(rows, "vswitcher-share")[0] == "FAIL"   # the fake made no folder

    (box.home / ".local/lib/vswitcher/bin/vswitcher-engine").write_text("another")
    (box.home / ".config/vswitcher/engine.env").write_text("OPTIONS=--box x\n")
    wants = box.home / ".config/systemd/user/default.target.wants"
    wants.mkdir()
    for u in ("vswitcher.target", "vswitcher-server.service", "vswitcher-tray.service"):
        (wants / u).symlink_to("../" + u)
    box._tool("systemctl", "exit 0")
    rows = box.rows()
    assert _state(rows, "vswitcher-page")[0] == "OK"
    assert _state(rows, "vswitcher-release")[0] == "FAIL"
    state, text = _state(rows, "vswitcher-config")
    assert state == "FAIL" and "engine.env" in text and "media.env" not in text
    assert _state(rows, "vswitcher-state")[1] == "(vswitcher-state) vswitcher is chosen on this box"


def test_the_tray_of_dante_expects_the_program_that_cuts(box):
    """vswitcher cuts strih-snv for good since 25.12.2026 (issue 1676), OBS is only the way back."""
    r = box.run("dtray_expected_devices")
    assert r.stdout.split() == ["strih-snv-intercom", "strih-snv-vswitcher"]


def test_setup_installs_it_and_verify_grades_it():
    setup, verify = ((REPO / "scripts" / n).read_text() for n in ("setup-strih.sh", "verify-strih.sh"))
    assert setup.index('step "16n"') < setup.index("\nstrih_vswitcher_install ") < setup.index("step 17 ")
    assert "\nstrih_vswitcher_grade_report " in verify


LIVE = {"state": "on", "version": "0.10.0", "health": "ok", "problems": []}


@pytest.mark.parametrize("doc,want", [
    (LIVE, "OK (vswitcher-live) v0.10.0 cuts, no problem told"),
    (dict(LIVE, version="0.9.0"), "BAD (vswitcher-live) runs v0.9.0, the pin is v0.10.0"),
    (dict(LIVE, state="off"), "BAD (vswitcher-live) it is chosen and switched off: nothing cuts"),
    (dict(LIVE, health="warn", problems=["Cam 1 nemá obraz", "bez zvuku"]),
     "BAD (vswitcher-live) v0.10.0 says warn: Cam 1 nemá obraz; bez zvuku"),
    (None, "BAD (vswitcher-live) no status on http://127.0.0.1:8780/api/status -- strih-cutter status")])
def test_the_vswitcher_that_cuts_is_graded_by_its_own_page(box, doc, want):
    r = box.run('ok() { echo "OK $*"; }; bad() { echo "BAD $*"; }\nstrih_vswitcher_live_grade "$DOC" v0.10.0',
                DOC=json.dumps(doc) if doc else "")
    assert (r.returncode, r.stdout.strip()) == (0, want), r.stderr


def _cam(n, signal="ok", way="jpeg-xs", **more):
    counts = {"lost": 2, "damaged": 0} if way == "jpeg-xs" else {}      # NDI tells neither (its CONTROL.md)
    return {"camera": n, "way": way, "signal": signal, "received": 9, "shown": 9, "repeated": 3, **counts, **more}


@pytest.mark.parametrize("doc,cams,want", [
    ([_cam("cam1", "off"), _cam("cam2"), _cam("cam3", way="ndi")], "2 3",
     "OK (vswitcher-cameras) every camera of the box gives a picture: "
     "cam2 jpeg-xs lost=2 damaged=0 repeated=3; cam3 ndi lost=- damaged=- repeated=3"),
    ([_cam("cam2"), _cam("cam3", "lost")], "2 3 5",
     "BAD (vswitcher-cameras) no picture from every camera of the box: cam3 is lost, cam5 is unknown to it"),
    ([_cam("cam2")], "", "BAD (vswitcher-cameras) no picture from every camera of the box: the fact STRIH_CAMERAS names no camera"),
    ({"ok": False, "error": {"code": "unavailable"}}, "2",
     "BAD (vswitcher-cameras) no answer on http://127.0.0.1:8780/api/v1/cameras -- strih-cutter status"),
    (None, "2", "BAD (vswitcher-cameras) no answer on http://127.0.0.1:8780/api/v1/cameras -- strih-cutter status")])
def test_every_camera_of_the_box_is_graded_where_vswitcher_cuts(box, doc, cams, want):
    r = box.run('ok() { echo "OK $*"; }; bad() { echo "BAD $*"; }\nstrih_vswitcher_cameras_grade "$DOC" "$CAMS"',
                DOC=json.dumps(doc) if doc else "", CAMS=cams)
    assert (r.returncode, r.stdout.strip()) == (0, want), r.stderr
    assert "strih_vswitcher_cameras_grade" in (REPO / "scripts/verify-strih.sh").read_text()


@pytest.mark.parametrize("video,want", [
    ({"connected": True, "source_live": True, "live": False, "last_error": None},
     "OK (intercom-picture-live) the phones have vswitcher's picture"),
    ({"connected": False, "source_live": False, "last_error": "no socket"},
     "BAD (intercom-picture-live) the hub has no picture program: no socket -- systemctl status intercom-picture"),
    ({"connected": True, "source_live": False, "last_error": None},
     "BAD (intercom-picture-live) the picture program gets nothing from vswitcher: no reason given -- systemctl status intercom-picture"),
    (None, "BAD (intercom-picture-live) no picture state on http://127.0.0.1:8790/api/state -- systemctl status intercom-hub")])
def test_the_phones_picture_is_graded_where_vswitcher_cuts(box, video, want):
    r = box.run('ok() { echo "OK $*"; }; bad() { echo "BAD $*"; }\nstrih_intercom_picture_live_grade "$DOC"',
                DOC=json.dumps({"participants": [], "video": video}) if video else "")
    assert (r.returncode, r.stdout.strip()) == (0, want), r.stderr
    verify = (REPO / "scripts/verify-strih.sh").read_text()
    assert "strih_vswitcher_live_grade" in verify and "strih_intercom_picture_live_grade" in verify


def test_the_chosen_cutter_decides_how_a_switched_off_obs_is_graded(box):
    script = ('. "$4/scripts/lib/strih-obs-rig.sh"\nok() { echo "OK $*"; }; bad() { echo "BAD $*"; }\nCUTTER=obs; if strih_vswitcher_cuts "$5"; then CUTTER=vswitcher; fi\n'
              'strih_obs_rig_grade \'{"state": "off", "version": "0.4.108"}\' v0.4.108')
    assert box.run(script).stdout.startswith("BAD (obs-rig) OBS is switched OFF")
    wants = box.home / ".config/systemd/user/default.target.wants"
    wants.mkdir(parents=True)
    (wants / "vswitcher.target").symlink_to("../vswitcher.target")
    assert box.run(script).stdout.startswith("OK (obs-rig)")


@pytest.mark.parametrize("watts,ok", [("none", True), ("65", True), ("35", True), ("150", True), ("34", False),
                                      ("151", False), ("", False), ("065", False), ("65W", False)])
def test_the_power_limit_of_a_box_is_a_sane_number(watts, ok):  # issue 1753
    r = subprocess.run(["bash", "-c", '. "$1"; _strih_box_power_limit_ok box "$2"', "t",
                        str(REPO / "scripts/lib/strih-box-recordings-facts.sh"), watts], capture_output=True, text=True)
    assert (r.returncode == 0) is ok
    assert ok or "STRIH_POWER_LIMIT_W" in r.stderr


@pytest.mark.parametrize("role,bits,ok", [("stream", "none", True), ("stream", "42000000", True), ("stream", "5000000", True), ("stream", "80000000", True),
                                          ("stream", "4999999", False), ("stream", "80000001", False), ("stream", "", False), ("stream", "42M", False),
                                          ("strih", "none", True), ("strih", "42000000", False)])
def test_the_rate_of_the_broadcast_is_a_sane_number_on_a_stream_computer(role, bits, ok):  # issue 1794
    r = subprocess.run(["bash", "-c", '. "$1"; _strih_box_streamer_bits_ok box "$2" "$3"', "t",
                        str(REPO / "scripts/lib/strih-box-recordings-facts.sh"), role, bits], capture_output=True, text=True)
    assert (r.returncode == 0) is ok
    assert ok or "STRIH_STREAMER_PICTURE_BITS" in r.stderr
