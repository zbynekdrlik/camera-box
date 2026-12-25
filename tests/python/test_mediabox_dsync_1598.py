"""Issue 1598 -- dsync on every media box that declares it.

mediabox-besiedka-snv ran from 14.12. to 15.12.2026 with no dsync, no other time daemon and its clock one
hour ahead. Its box file declared `dsync`, but nothing compared that with the dsync fleet list, and the
display install (vdisplay) never looked. Two halves here:

- the fleet list covers every scripts/mediabox-boxes/ box that declares dsync (a row, or handed over);
- scripts/mediabox-dsync.sh installs and verifies dsync on a non-cambox media box. Its real program runs
  here on a fake box: the on-box paths are moved under a temp root, PATH holds stubs + coreutils only.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SCRIPTS = REPO / "scripts"
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(Path(__file__).parent))
import dantesync_fleet  # noqa: E402
import mediabox_manifest  # noqa: E402
import vdisplay_install_fakes_1598 as V  # noqa: E402

FLEET_LIB = SCRIPTS / "lib" / "dantesync-fleet.sh"
LIB = SCRIPTS / "lib" / "mediabox-dsync.sh"
BOX_LIB = SCRIPTS / "lib" / "dsync-box-install.sh"
CLI = SCRIPTS / "mediabox-dsync.sh"
BOX = "mediabox-besiedka-snv"
PIN = re.search(r'^DANTESYNC_VERSION_PIN="\$\{DANTESYNC_VERSION_PIN:-([0-9.]+)\}"',
                (SCRIPTS / "dantesync-version-gate.sh").read_text(), re.M).group(1)
PINNED_SHA = re.search(r'^DSYNC_SHA256_LINUX="([0-9a-f]{64})"',
                       (SCRIPTS / "lib" / "dsync-release.sh").read_text(), re.M).group(1)


def _bash(script, *args, **env):
    e = {"PATH": "/usr/bin:/bin", "HOME": "/nonexistent", "LC_ALL": "C.UTF-8", **env}
    return subprocess.run(["bash", "-c", script, "h", *map(str, args)], capture_output=True, text=True, env=e,
                          timeout=60)


# --- the fleet list covers every box that declares dsync --------------------------------------------

def _uncovered(boxes, rows):
    """Every problem of BOXES (mediabox facts) against the fleet ROWS + DSYNC_FLEET_HANDED_OVER."""
    by_name = {r.split("|")[0]: r.split("|") for r in rows}
    out = []
    for name, box in sorted(boxes.items()):
        if "dsync" not in box["services"]:
            continue
        row = by_name.get(name)
        if row is None:
            handed = _bash(f'. "{FLEET_LIB}"; dantesync_fleet_handed_over "$1" || dantesync_fleet_handed_over "$2"',
                           name, box["lan_ip"])
            if handed.returncode != 0:
                out.append(f"{name}: declares dsync, but the dsync fleet list has no row and no handed-over entry")
            continue
        away = re.fullmatch(r"(?:video|ntp-master)-(.+)", row[3])
        venue = away.group(1) if away else "snv"
        # an off-layout camera is a home row whatever its venue (issue 1588); every other row is the box's venue
        if venue != box["venue"] and not name.startswith("cam"):
            out.append(f"{name}: venue {box['venue']}, but its fleet role is {row[3]}")
        if venue == "snv" and re.fullmatch(r"[0-9.]+", row[1]) and row[1] != box["lan_ip"]:
            out.append(f"{name}: the fleet row dials {row[1]}, the box is {box['lan_ip']}")
    return out


def _bash_rows():
    r = _bash(f'. "{FLEET_LIB}"; dantesync_fleet_rows')
    assert r.returncode == 0, r.stderr
    return r.stdout.splitlines()


def test_every_box_that_declares_dsync_is_in_the_fleet_list():
    _, boxes = mediabox_manifest.load_facts(SCRIPTS)
    assert _uncovered(boxes, _bash_rows()) == []


def test_the_coverage_check_can_fail():
    _, boxes = mediabox_manifest.load_facts(SCRIPTS)
    rows = [r for r in _bash_rows() if not r.startswith(BOX + "|")]
    assert any(BOX in p for p in _uncovered(boxes, rows))
    moved = [f"{BOX}|10.77.9.99|linux|video|reach|-|", *rows]
    assert any("10.77.9.99" in p for p in _uncovered(boxes, moved))


def test_the_besiedka_row_and_the_python_twin():
    row = [r for r in _bash_rows() if r.startswith(BOX + "|")]
    # reach: a display can be switched off, and an `always` row would then fail the release E2E
    assert row == [f"{BOX}|10.77.9.27|linux|video|reach|-|"]
    r = subprocess.run([sys.executable, str(SCRIPTS / "dantesync_fleet.py"), "rows"], capture_output=True, text=True,
                       env={k: v for k, v in os.environ.items() if not k.startswith(("DANTESYNC_", "OBS_FLEET"))})
    assert r.returncode == 0 and row[0] in r.stdout.splitlines(), r.stdout + r.stderr


# --- setup-device and the media-box program share STEP 17 ------------------------------------------

def test_step17_calls_the_shared_lib_and_keeps_no_copy():
    s = (SCRIPTS / "setup-device.sh").read_text()
    assert '. "$HERE/lib/dsync-box-install.sh"' in s
    purge = s.index('\ndsync_box_purge_time_daemons "$_TD_META"\n')
    install = s.index("\ndsync_box_install_pinned\n")
    assert s.index("[17/${TOTAL_STEPS}]") < purge < install < s.index("cat > /etc/dsync/config.json")
    assert "systemd-timesyncd chrony ntp ntpsec openntpd; do" not in s
    assert "_dantesync_dl_tmp" not in s


def test_the_media_box_config_is_step17s_config():
    """The program writes dantesync_install_config_json's text; STEP 17 its heredoc: byte-equal."""
    s = (SCRIPTS / "setup-device.sh").read_text()
    a = s.index("cat > /etc/dsync/config.json <<DANTECFGEOF\n") + len("cat > /etc/dsync/config.json <<DANTECFGEOF\n")
    want = s[a:s.index("DANTECFGEOF\n", a)].replace("${_RG_GM_HOST}", "video-clock.lan")
    r = _bash('. "$1"; dantesync_install_config_json client video-clock.lan', SCRIPTS / "lib" / "dantesync-install.sh")
    assert r.stdout == want


# --- the NIC: the one that carries the LAN address ---------------------------------------------------

ADDRS = ("1: lo    inet 127.0.0.1/8 scope host lo\\       valid_lft forever preferred_lft forever\n"
         "2: eno1    inet 10.77.9.27/23 brd 10.77.9.255 scope global eno1\\       valid_lft forever\n"
         "4: eno1.70    inet 10.77.7.27/24 brd 10.77.7.255 scope global eno1.70\\       valid_lft forever\n")


def _net(tmp, real=("eno1",), virtual=("lo", "eno1.70")):
    d = Path(tmp) / "net"
    for n in (*real, *virtual):
        (d / n).mkdir(parents=True)
    for n in real:
        (d / n / "device").mkdir()
    return d


@pytest.mark.parametrize("ip,addrs,rc,out,err", [
    ("10.77.9.27", ADDRS, 0, "eno1\n", ""),
    ("10.77.9.2", ADDRS, 1, "", "no interface carries 10.77.9.2"),
    ("10.77.7.27", ADDRS, 1, "", "eno1.70"),
    ("10.77.9.27", ADDRS + "5: eno2    inet 10.77.9.27/23 scope global eno2\n", 1, "", "more than one"),
    ("10.77.9.27", "", 1, "", "no interface carries"),
])
def test_the_nic_is_the_lan_addresss_own_and_never_a_vlan(tmp_path, ip, addrs, rc, out, err):
    r = _bash('. "$1"; mediabox_dsync_lan_nic "$2" "$3" "$4"', LIB, _net(tmp_path), addrs, ip)
    assert (r.returncode, r.stdout) == (rc, out), r.stderr
    assert err in r.stderr


# --- the /status grade -------------------------------------------------------------------------------

def _status(**over):
    d = {"is_locked": True, "version": PIN, "ntp_offset_us": -207, "ntp_failed": False, "gm_source_ip": "10.77.9.10",
         "ptp_interface_configured": "eno1", "ptp_interface": "eno1", "mode": "NANO"}
    d.update(over)
    return {k: v for k, v in d.items() if v is not ...}


@pytest.mark.parametrize("over,want", [
    ({}, "ok"),
    ({"is_locked": False}, "not-locked"),
    ({"version": "1.35.20"}, "running-1.35.20"),
    ({"ntp_offset_us": 3598847000}, "offset-3598847000us"),
    ({"ntp_offset_us": -2001}, "offset--2001us"),
    ({"ntp_offset_us": 2000}, "ok"),
    ({"ntp_offset_us": ...}, "offset-unreadable"),
    ({"ntp_failed": True}, "ntp-failed"),
    ({"ptp_interface_configured": None}, "not-configured"),
    ({"ptp_interface": "eno1.70"}, "joined-elsewhere:eno1.70:eno1"),
])
def test_the_status_verdict(over, want):
    r = _bash('. "$1"; mediabox_dsync_status_verdict "$2" "$3" eno1', LIB, json.dumps(_status(**over)), PIN)
    assert r.stdout.strip() == want, r.stderr


@pytest.mark.parametrize("body", ["", "<html>", "[]"])
def test_an_unreadable_status_is_never_ok(body):
    assert _bash('. "$1"; mediabox_dsync_status_verdict "$2" "$3" eno1', LIB, body, PIN).stdout.strip() == "unreadable"


# --- the program on a fake box -------------------------------------------------------------------------

_SYSTEMCTL = r'''
import json, os, sys
st = os.environ["FAKE_STATE"]; p = st + "/units.json"; u = json.load(open(p))
args = [a for a in sys.argv[1:] if not a.startswith("--")]
verb, names = args[0], [a.removesuffix(".service") for a in args[1:]]
now = "--now" in sys.argv; quiet = "--quiet" in sys.argv
if verb not in ("is-enabled", "is-active"):
    open(st + "/log", "a").write("systemctl " + " ".join(sys.argv[1:]) + "\n")
rc = 0
if verb == os.environ.get("FAKE_FAIL_VERB"): sys.exit(1)
for n in names or [""]:
    s = u.setdefault(n, {"enabled": "not-found", "active": "inactive"}) if n else None
    if verb in ("is-enabled", "is-active"):
        v = s["enabled" if verb == "is-enabled" else "active"]
        if not quiet: print(v)
        rc = 0 if v in ("enabled", "active") else 1
    elif verb == "enable": s["enabled"] = "enabled"
    elif verb == "disable":
        if s["enabled"] == "enabled": s["enabled"] = "disabled"
        if now: s["active"] = "inactive"
    elif verb == "mask": s["enabled"] = "masked"
    elif verb in ("start", "restart"): s["active"] = "failed" if os.environ.get("FAKE_DSYNC_DIES") else "active"
    elif verb == "stop": s["active"] = "inactive"
    elif verb == "daemon-reload": pass
    else: sys.exit("fake systemctl: " + verb)
if verb not in ("is-enabled", "is-active"): json.dump(u, open(p, "w"))
sys.exit(rc)
'''
_DPKG = r'''
import json, os, sys
inst = json.load(open(os.environ["FAKE_STATE"] + "/dpkg.json"))
if sys.argv[-1] in inst: print("Package: x\nStatus: install ok installed")
else: sys.exit(1)
'''
_APT = r'''
import json, os, sys
st = os.environ["FAKE_STATE"]; open(st + "/log", "a").write("apt-get " + " ".join(sys.argv[1:]) + "\n")
if "purge" in sys.argv and not os.environ.get("FAKE_PURGE_FAILS"):
    p = st + "/dpkg.json"; inst = json.load(open(p))
    json.dump([x for x in inst if x not in sys.argv], open(p, "w"))
'''
_CURL = r'''
import json, os, shutil, sys
st = os.environ["FAKE_STATE"]; url = [a for a in sys.argv if a.startswith("http")][0]
if "127.0.0.1:8898/status" in url:
    u = json.load(open(st + "/units.json"))
    if u.get("dsync", {}).get("active") != "active": sys.exit(7)
    seq = sorted(os.listdir(st + "/status")); n = int(open(st + "/n").read()); open(st + "/n", "w").write(str(n + 1))
    sys.stdout.write(open(st + "/status/" + seq[min(n, len(seq) - 1)]).read()); sys.exit(0)
open(st + "/log", "a").write("curl " + url + "\n")
if "api.github.com" in url:
    if os.environ.get("FAKE_NO_GITHUB"): sys.exit(22)
    tag = url.rsplit("/", 1)[1]
    print('  "browser_download_url": "https://github.com/zbynekdrlik/dsync/releases/download/%s/dsync-linux-amd64"' % tag)
else: shutil.copy(st + "/release-dsync", sys.argv[sys.argv.index("-o") + 1])
'''
_HWCLOCK = r'''#!/bin/bash
echo "hwclock $*" >> "$FAKE_STATE/log"
echo 0 > "$FAKE_STATE/rtc-off"
printf '0.0 0 0.0\n0\nUTC\n' > "$FAKE_ROOT/etc/adjtime"
'''
# since_epoch of a clock that RUNS: the fixture's offset from now (a standing file read seconds "off" on a loaded machine)
_CAT = r'''#!/bin/bash
[[ "$1" = */rtc0/since_epoch ]] && { read -r off < "$FAKE_STATE/rtc-off"; echo $(($(/bin/date +%s) + off)); exit; }
exec /bin/cat "$@"
'''
TOOLS = ("mktemp rm readlink sha256sum chmod install mkdir mv cmp tr grep sed sleep head tail awk cut date "
         "dirname touch tee").split()
MOVED = ("/usr/local/bin/dsync", "/usr/local/bin/dantesync", "/etc/dsync", "/etc/systemd/system/", "/etc/adjtime",
         "/etc/os-release", "/sys/class/")


class FakeBox:
    def __init__(self, tmp, root_mode="rw", daemons=(), rtc_off=0, addrs=ADDRS, statuses=None):
        self.tmp = Path(tmp)
        self.root, self.stub, self.state = (self.tmp / d for d in ("root", "stub", "state"))
        for d in (self.stub, self.state / "status", self.root / "usr/local/bin", self.root / "etc/systemd/system",
                  self.root / "sys/class/rtc/rtc0"):
            d.mkdir(parents=True)
        net = self.root / "sys/class/net"
        (net / "eno1" / "device").mkdir(parents=True)
        (net / "eno1.70").mkdir()
        self.rtc(rtc_off)
        (self.root / "etc/adjtime").write_text("0.0 0 0.0\n0\nUTC\n")
        (self.root / "etc/os-release").write_text("VERSION_CODENAME=resolute\n")
        (self.state / "log").write_text("")
        (self.state / "addrs").write_text(addrs)
        self.binary = f'#!/bin/bash\n[ "$1" = --version ] && echo "dantesync {PIN}"\n'
        (self.state / "release-dsync").write_text(self.binary)
        (self.state / "dpkg.json").write_text(json.dumps(list(daemons)))
        (self.state / "units.json").write_text(json.dumps(
            {d: {"enabled": "enabled", "active": "active"} for d in daemons}))
        self.statuses(statuses or [_status()])
        (self.state / "root-options").write_text(f"{root_mode},relatime\n")
        self._put("findmnt", '#!/bin/bash\ncat "$FAKE_STATE/root-options"\n')
        self._put("mount", f"#!{sys.executable}\n{V.RO_MOUNT}")
        self._put("sync", "#!/bin/bash\nexit 0\n")
        self._put("uname", "#!/bin/bash\necho x86_64\n")
        self._put("id", "#!/bin/bash\necho 0\n")
        self._put("hostname", "#!/bin/bash\necho besiedka-test\n")
        self._put("ip", '#!/bin/bash\ncat "$FAKE_STATE/addrs"\n')
        self._put("getent", '#!/bin/bash\n[ -z "${FAKE_NO_DNS:-}" ] && echo "10.77.9.10 STREAM $3"\n')
        self._put("hwclock", _HWCLOCK)
        self._put("cat", _CAT)
        for name, body in (("systemctl", _SYSTEMCTL), ("dpkg", _DPKG), ("apt-get", _APT), ("curl", _CURL)):
            self._put(name, f"#!{sys.executable}\n{body}")
        (self.stub / "python3").symlink_to(sys.executable)
        for t in (*TOOLS, "bash"):
            (self.stub / t).symlink_to(shutil.which(t, path="/usr/bin:/bin"))

    def _put(self, name, body):
        (self.stub / name).write_text(body)
        (self.stub / name).chmod(0o755)

    def read_only(self):
        """The root of this box is mounted ro from now on (issue 1615)."""
        subprocess.run([str(self.stub / "mount"), "-o", "remount,ro", "/"], check=True,
                       env={"FAKE_STATE": str(self.state), "FAKE_ROOT": str(self.root)})
        (self.state / "log").write_text("")

    def rtc(self, off):
        (self.state / "rtc-off").write_text(f"{off}\n")

    def statuses(self, seq):
        for i, s in enumerate(seq):
            (self.state / "status" / f"{i:03d}").write_text(json.dumps(s))
        (self.state / "n").write_text("0")

    def path(self, p):
        return self.root / p.lstrip("/")

    def move(self, text):
        for p in MOVED:
            text = text.replace(p, str(self.root) + p)
        return text

    def log(self):
        return (self.state / "log").read_text().splitlines()

    def sha(self):
        return subprocess.run(["sha256sum", str(self.state / "release-dsync")], capture_output=True,
                              text=True).stdout.split()[0]

    def hand_install(self):
        """What was put on the box by hand on 15.12.2026: the pinned binary, the cambox unit and config."""
        self.path("/usr/local/bin/dsync").write_text(self.binary)
        self.path("/usr/local/bin/dsync").chmod(0o755)
        self.path("/etc/dsync").mkdir()
        cfg = _bash('. "$1"; dantesync_install_config_json client video-clock.lan',
                    SCRIPTS / "lib" / "dantesync-install.sh").stdout
        self.path("/etc/dsync/config.json").write_text(cfg)
        unit = _bash('. "$1"; cambox_dsync_unit_text eno1', SCRIPTS / "lib" / "cambox-dsync-unit.sh").stdout
        self.path("/etc/systemd/system/dsync.service").write_text(self.move(unit))
        (self.state / "units.json").write_text(json.dumps({"dsync": {"enabled": "enabled", "active": "active"}}))

    def run(self, mode, wait=3, lost=False, **env):
        prog = _bash('. "$1"; mediabox_dsync_program "$2" "$3" 10.77.9.27 video-clock.lan "$4" "$5" 1', LIB, mode, BOX,
                     PIN, wait)
        assert prog.returncode == 0, prog.stderr
        assert PINNED_SHA in prog.stdout
        text = self.move(prog.stdout).replace(PINNED_SHA, env.pop("SHA", None) or self.sha())
        f = self.tmp / "program.sh"
        f.write_text(text)
        e = {"PATH": str(self.stub), "FAKE_STATE": str(self.state), "FAKE_ROOT": str(self.root),
             "TMPDIR": str(self.tmp), "HOME": str(self.tmp), "LC_ALL": "C.UTF-8",
             "MEDIABOX_LOG_DIR": str(self.tmp), **env}
        if lost:  # the ssh is gone: nobody reads the output
            r, w = os.pipe()
            os.close(r)
            return subprocess.run(["/bin/bash", str(f)], stdout=w, stderr=w, env=e, timeout=60, stdin=subprocess.DEVNULL)
        return subprocess.run(["/bin/bash", str(f)], capture_output=True, text=True, env=e, timeout=60,
                              stdin=subprocess.DEVNULL)


FILES = ("/usr/local/bin/dsync", "/etc/dsync/config.json", "/etc/systemd/system/dsync.service")


def test_a_fresh_box_gets_the_pinned_dsync_bound_locked_and_its_rtc_fixed(tmp_path):
    box = FakeBox(tmp_path, daemons=("chrony", "linuxptp"), rtc_off=3600,
                  statuses=[_status(is_locked=False), _status(ntp_offset_us=90000), _status()])
    r = box.run("apply", wait=30)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "RESULT-BOX: changed=binary time-daemons config unit enabled rtc" in r.stdout
    unit = box.path(FILES[2]).read_text()
    assert "--ntp-server strih.lan --interface eno1\n" in unit and "eno1.70" not in unit
    assert json.loads(box.path(FILES[1]).read_text())["system"]["gm_allowlist"] == ["video-clock.lan"]
    assert box.path(FILES[0]).read_text() == box.binary
    log = box.log()
    purge = next(i for i, ln in enumerate(log) if ln == "apt-get purge -y chrony")
    meta = log.index("apt-get purge -y ubuntu-minimal")
    start = log.index("systemctl restart dsync")
    assert meta < purge < start < next(i for i, ln in enumerate(log) if ln.startswith("hwclock")), log
    assert "systemctl mask chrony" in log and "systemctl mask ptp4l" in log
    assert "systemctl enable dsync" in log
    assert any(f"releases/tags/v{PIN}" in ln for ln in log)


def test_a_read_only_box_gets_its_dsync_in_windows_and_the_clock_starts_after_them(tmp_path):
    """issue 1615: a media box is pulled from the mains, so its root is read-only."""
    box = FakeBox(tmp_path, daemons=("chrony", "linuxptp"), rtc_off=3600)
    box.read_only()
    r = box.run("apply", wait=30)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "RESULT-BOX: changed=binary time-daemons config unit enabled rtc" in r.stdout
    assert V.starts_outside_the_window(box.log()), box.log()
    assert (box.state / "root-options").read_text().startswith("ro")
    assert not box.path("/etc/dsync/.restart-pending").exists()
    (box.state / "log").write_text("")
    r = box.run("apply")
    assert r.returncode == 0 and "changed=none" in r.stdout, r.stdout + r.stderr
    assert box.log() == [], "nothing to write: no window"


def test_a_dsync_upgrade_on_a_read_only_box_stops_the_old_one_before_the_window_closes(tmp_path):
    box = FakeBox(tmp_path)
    box.hand_install()
    box.path(FILES[0]).write_text("#!/bin/bash\necho dantesync 1.0.0\n")
    box.read_only()
    r = box.run("apply")
    assert r.returncode == 0, r.stdout + r.stderr
    log = box.log()
    stop, close = log.index("systemctl stop dsync"), log.index("mount -o remount,ro /")
    assert log.index("mount -o remount,rw /") < stop < close < log.index("systemctl restart dsync"), log


def test_a_dsync_upgrade_that_fails_half_way_closes_the_window_and_the_clock_runs_again(tmp_path):
    """issue 1615: the new binary is in place, the next step fails; the old dsync still holds its file."""
    box = FakeBox(tmp_path)
    box.hand_install()
    box.path(FILES[0]).write_text("#!/bin/bash\necho dantesync 1.0.0\n")
    box.read_only()
    (box.state / "ro-held-by").write_text("dsync")
    units = json.loads((box.state / "units.json").read_text())
    units["dsync"]["enabled"] = "disabled"
    (box.state / "units.json").write_text(json.dumps(units))
    r = box.run("apply", FAKE_FAIL_VERB="enable")
    assert r.returncode == 1, r.stdout + r.stderr
    assert (box.state / "root-options").read_text().startswith("ro"), "the root was left writable"
    assert V.starts_outside_the_window(box.log()), box.log()
    assert "systemctl start dsync" in box.log(), "the box was left without a clock"


def test_a_failed_dsync_install_closes_its_window(tmp_path):
    box = FakeBox(tmp_path)
    box.read_only()
    r = box.run("apply", FAKE_NO_GITHUB="1")
    assert r.returncode == 1 and "systemctl restart dsync" not in box.log()
    assert (box.state / "root-options").read_text().startswith("ro"), "the window was left open"


def test_a_rerun_on_the_hand_installed_box_touches_nothing(tmp_path):
    box = FakeBox(tmp_path)
    box.hand_install()
    before = [box.path(f).stat().st_mtime_ns for f in FILES]
    r = box.run("apply")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "RESULT-BOX: changed=none" in r.stdout
    assert box.log() == [], "no restart, no reload, no apt, no download, no RTC write"
    assert [box.path(f).stat().st_mtime_ns for f in FILES] == before


def test_comments_and_layout_alone_are_no_reason_to_restart(tmp_path):
    box = FakeBox(tmp_path)
    box.hand_install()
    c = box.path(FILES[1])
    c.write_text(json.dumps({k: v for k, v in json.loads(c.read_text()).items() if not k.startswith("_")}))
    u = box.path(FILES[2])
    u.write_text("\n".join(ln for ln in u.read_text().splitlines() if not ln.startswith("#")) + "\n")
    r = box.run("apply")
    assert r.returncode == 0 and "changed=none" in r.stdout, r.stdout + r.stderr
    assert box.log() == []


def test_a_unit_bound_to_the_vlan_is_rewritten_and_dsync_restarted_once(tmp_path):
    box = FakeBox(tmp_path)
    box.hand_install()
    u = box.path(FILES[2])
    u.write_text(u.read_text().replace("--interface eno1", "--interface eno1.70"))
    r = box.run("apply")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "--interface eno1\n" in u.read_text()
    assert [ln for ln in box.log() if "restart" in ln] == ["systemctl restart dsync"]


def test_an_interrupted_apply_still_restarts_on_the_next_run(tmp_path):
    """The config was written, the run died before the restart: the next run must not read `unchanged`."""
    box = FakeBox(tmp_path)
    box.hand_install()
    box.path(FILES[1]).write_text("{}\n")
    r = box.run("apply", FAKE_DSYNC_DIES="1")
    assert r.returncode == 1, r.stdout
    (box.state / "log").write_text("")
    r = box.run("apply")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "systemctl restart dsync" in box.log()


@pytest.mark.parametrize("kw,env,why", [
    ({"root_mode": "odd"}, {}, "neither rw nor ro"),
    ({"addrs": ADDRS.replace("10.77.9.27/23", "10.77.9.118/23")}, {}, "no interface carries 10.77.9.27"),
    ({}, {"FAKE_NO_DNS": "1"}, "video-clock.lan"),
])
def test_apply_refuses_before_it_writes(tmp_path, kw, env, why):
    box = FakeBox(tmp_path, **kw)
    r = box.run("apply", **env)
    assert r.returncode == 1 and why in r.stderr, r.stdout + r.stderr
    assert box.log() == [] and not any(box.path(f).exists() for f in FILES)


def test_a_box_that_still_carries_dantesync_is_refused(tmp_path):
    box = FakeBox(tmp_path)
    box.path("/etc/systemd/system/dantesync.service").write_text("[Service]\n")
    r = box.run("apply")
    assert r.returncode == 1 and "dantesync" in r.stderr and box.log() == []


def test_a_release_with_another_sha_is_not_installed(tmp_path):
    box = FakeBox(tmp_path)
    r = box.run("apply", SHA="0" * 64)
    assert r.returncode == 1 and "refusing" in r.stderr, r.stderr
    assert not box.path(FILES[0]).exists() and not box.path(FILES[2]).exists()


@pytest.mark.parametrize("env", [{"SHA": "0" * 64}, {"FAKE_NO_GITHUB": "1"}])
def test_a_failed_download_leaves_the_old_time_daemon_running(tmp_path, env):
    """Release 1.8.35 review: the old daemon was purged first, so a failed download left no clock at all."""
    box = FakeBox(tmp_path, daemons=("chrony",))
    r = box.run("apply", **env)
    assert r.returncode == 1, r.stdout + r.stderr
    assert not any("purge" in ln or "disable" in ln or "mask" in ln for ln in box.log()), box.log()
    assert json.loads((box.state / "units.json").read_text())["chrony"] == {"enabled": "enabled", "active": "active"}


def test_a_lost_ssh_does_not_stop_the_install_between_the_purge_and_the_start(tmp_path):
    box = FakeBox(tmp_path, daemons=("chrony",))
    r = box.run("apply", lost=True)
    assert r.returncode == 0, box.log()
    assert json.loads((box.state / "units.json").read_text())["dsync"]["active"] == "active"
    # the log is written by a `tee` of its own, which may end just after the program (nobody holds the ssh open here)
    log, end = next(Path(tmp_path).glob("mediabox-dsync.*.log")), time.monotonic() + 10
    while "RESULT-BOX: changed=" not in log.read_text() and time.monotonic() < end:
        time.sleep(0.05)
    assert "RESULT-BOX: changed=" in log.read_text()


def test_a_time_daemon_that_cannot_be_purged_is_refused(tmp_path):
    box = FakeBox(tmp_path, daemons=("chrony",))
    r = box.run("apply", FAKE_PURGE_FAILS="1")
    assert r.returncode == 1 and "chrony" in r.stderr, r.stdout + r.stderr
    assert not box.path(FILES[2]).exists()


def test_a_dsync_that_never_locks_fails_and_the_rtc_is_left(tmp_path):
    box = FakeBox(tmp_path, rtc_off=3600, statuses=[_status(is_locked=False)])
    r = box.run("apply", wait=1)
    assert r.returncode == 1 and "not-locked" in r.stderr
    assert not any(ln.startswith("hwclock") for ln in box.log()), "an unlocked clock is never written to the RTC"


def test_verify_passes_on_the_installed_box_and_writes_nothing(tmp_path):
    box = FakeBox(tmp_path)
    box.hand_install()
    r = box.run("verify", wait=0)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "RESULT-BOX: verify ok" in r.stdout and box.log() == []


@pytest.mark.parametrize("breakage,why", [
    ("missing", "not installed"), ("old", "the pin"), ("disabled", "not enabled"), ("stopped", "not active"),
    ("vlan", "eno1"), ("unlocked", "not-locked"), ("offset", "offset-"), ("daemon", "systemd-timesyncd"),
    ("rtc", "RTC"), ("local-rtc", "LOCAL"), ("config", "config.json")])
def test_verify_names_every_gap_and_changes_nothing(tmp_path, breakage, why):
    box = FakeBox(tmp_path)
    if breakage != "missing":
        box.hand_install()
    units = json.loads((box.state / "units.json").read_text())
    if breakage == "old":
        box.path(FILES[0]).write_text(box.binary.replace(PIN, "1.30.0"))
    elif breakage == "disabled":
        units["dsync"]["enabled"] = "disabled"
    elif breakage == "stopped":
        units["dsync"]["active"] = "inactive"
    elif breakage == "vlan":
        u = box.path(FILES[2])
        u.write_text(u.read_text().replace("--interface eno1", "--interface eno1.70"))
    elif breakage == "unlocked":
        box.statuses([_status(is_locked=False)])
    elif breakage == "offset":
        box.statuses([_status(ntp_offset_us=3598847000)])
    elif breakage == "daemon":
        units["systemd-timesyncd"] = {"enabled": "enabled", "active": "active"}
    elif breakage == "rtc":
        box.rtc(3600)
    elif breakage == "local-rtc":
        box.path("/etc/adjtime").write_text("0.0 0 0.0\n0\nLOCAL\n")
    elif breakage == "config":
        c = box.path(FILES[1])
        c.write_text(c.read_text().replace("video-clock.lan", "10.77.7.200"))
    (box.state / "units.json").write_text(json.dumps(units))
    r = box.run("verify", wait=0)
    assert r.returncode == 1, r.stdout + r.stderr
    assert why in r.stderr and "FAIL" in r.stderr, r.stderr
    assert box.log() == []


# --- the CLI ---------------------------------------------------------------------------------------------

_SSHPASS = r'''
import os, subprocess, sys
d = os.environ["FAKE_DIR"]; cmd = sys.argv[-1]
open(d + "/calls", "a").write(" ".join(sys.argv[1:]) + "\n")
if os.environ.get("FAKE_UNREACHABLE"): sys.exit(255)
if cmd == "true": sys.exit(0)
if "mktemp /tmp/mediabox-dsync.XXXXXX" in cmd:
    open(d + "/program", "w").write(sys.stdin.read()); print("/tmp/mediabox-dsync.Ab12Cd"); sys.exit(0)
if cmd.endswith("bash /tmp/mediabox-dsync.Ab12Cd"):
    open(d + "/stdin", "w").write(sys.stdin.read()); print("RESULT-BOX: changed=none"); sys.exit(int(os.environ.get("FAKE_RC", "0")))
if cmd == "rm -f -- /tmp/mediabox-dsync.Ab12Cd": sys.exit(0)
sys.exit("fake sshpass: " + cmd)
'''


def _cli(tmp, *args, **env):
    b = tmp / "bin"
    b.mkdir(exist_ok=True)
    (b / "sshpass").write_text(f"#!{sys.executable}\n{_SSHPASS}")
    (b / "sshpass").chmod(0o755)
    e = {"PATH": f"{b}:/usr/bin:/bin", "HOME": str(tmp), "TMPDIR": str(tmp), "FAKE_DIR": str(tmp), "LC_ALL": "C.UTF-8",
         **env}
    r = subprocess.run(["bash", str(CLI), *args], capture_output=True, text=True, env=e, timeout=60)
    calls = (tmp / "calls").read_text().splitlines() if (tmp / "calls").exists() else []
    return r, calls


def test_the_plan_contacts_nothing_and_its_program_parses(tmp_path):
    r, calls = _cli(tmp_path, "--plan", "--box", BOX)
    assert r.returncode == 0, r.stderr
    assert calls == [] and "newlevel@10.77.9.27" in r.stdout and "nothing was run" in r.stdout
    prog = r.stdout.split("----- program -----\n", 1)[1].split("----- end of program -----", 1)[0]
    assert subprocess.run(["bash", "-n"], input=prog, text=True, capture_output=True).returncode == 0
    assert "video-clock.lan" in prog and "10.77.9.27" in prog and PIN in prog


@pytest.mark.parametrize("action,word", [("--apply", "installed"), ("--verify", "verified")])
def test_the_cli_runs_the_program_as_root_and_removes_it(tmp_path, action, word):
    r, calls = _cli(tmp_path, action, "--box", BOX, BOX_PW="boxpw")
    assert r.returncode == 0, r.stdout + r.stderr
    assert (tmp_path / "stdin").read_text() == "boxpw\n" and not any("boxpw" in c for c in calls)
    assert calls[-1].endswith("rm -f -- /tmp/mediabox-dsync.Ab12Cd")
    last = r.stdout.rstrip().splitlines()[-1]
    assert last.startswith("RESULT: ") and BOX in last and word in last


def test_a_failed_program_or_an_unreachable_box_is_a_failure(tmp_path):
    r, _ = _cli(tmp_path, "--apply", "--box", BOX, FAKE_RC="1")
    assert r.returncode == 1 and "RESULT: FAILED" in r.stderr
    r, _ = _cli(tmp_path, "--apply", "--box", BOX, FAKE_UNREACHABLE="1")
    assert r.returncode == 1 and "unreachable" in r.stderr


@pytest.mark.parametrize("box,why", [("cam2", "setup-device.sh"), ("strih-snv", "setup-strih.sh"),
                                     ("nobody", "no box fact")])
def test_a_box_with_its_own_dsync_path_or_no_facts_is_refused(tmp_path, box, why):
    r, calls = _cli(tmp_path, "--apply", "--box", box)
    assert r.returncode == 2 and why in r.stderr, r.stderr
    assert calls == []


def test_a_box_without_a_fleet_row_is_refused(tmp_path):
    r, calls = _cli(tmp_path, "--apply", "--box", BOX, DANTESYNC_FLEET="dev1|local|linux|video|local|-|")
    assert r.returncode == 2 and "fleet" in r.stderr and calls == []


def test_a_media_box_on_the_audio_network_gets_every_accepted_leader():
    """23.12.2026: the moderators' box held one address and lost the clock with the leader."""
    lib = SCRIPTS / "lib" / "dantesync-install.sh"
    r = _bash('. "$1"; dantesync_install_config_json client "10.77.7.16 10.77.7.10"', lib)
    assert json.loads(r.stdout)["system"]["gm_allowlist"] == ["10.77.7.16", "10.77.7.10"], r.stderr
    for bad in ("", " ", 'a"b', "a  $(id)"):
        assert _bash('. "$1"; dantesync_install_config_json client "$2"', lib, bad).returncode == 1
    text = (SCRIPTS / "mediabox-dsync.sh").read_text()
    assert 'GM="$(dantesync_fleet_role_gm_accept "$ROLE")"' in text
