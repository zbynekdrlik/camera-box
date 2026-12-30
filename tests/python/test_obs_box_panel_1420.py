"""issue 1420 -- the kiosk panel (tint2) on the Linux OBS boxes.

Owner 13.10.2026: "a nevieme mat pod linuxom nejaku listu s tray ikonkami/appkami atd...?", then
"Chcem to vidiet aj na strih a rozhodnut sa podla toho ako sa to bude spravat a vizerat" -- every role
gets it; after the live look: "1 mame mat jeden typ linux pracovnych zariadeni" (one Linux workstation type). These tests pin the declared config, the install (write-if-changed, enable, never a
start), the autostart line, the four verify rows and the setup / verify wiring.
"""
import hashlib
import os
import re
import subprocess
from pathlib import Path

import pytest

import obs_src

REPO = Path(__file__).resolve().parents[2]
SCRIPTS = REPO / "scripts"
FACTS = SCRIPTS / "lib" / "strih-box-facts.sh"
PROVISION = SCRIPTS / "lib" / "strih-provision.sh"
PANEL = SCRIPTS / "lib" / "obs-box-panel.sh"


def _exec(path, text):
    path.write_text(text)
    path.chmod(0o755)
    return path


def _bash(body, *args, env=None, box="stream-pp"):
    script = 'set -euo pipefail\n. "$1"\nstrih_box_load "$2"\n. "$3"\nshift 3\n' + body
    e = dict(os.environ)
    e.update(env or {})
    return subprocess.run(["bash", "-c", script, "h", str(FACTS), box, str(PROVISION), *args],
                          capture_output=True, text=True, env=e, timeout=120)


def test_the_config_is_one_bottom_panel_with_taskbar_tray_and_clock():
    r = _bash("obs_box_panel_tint2rc")
    cfg = dict(ln.split(" = ", 1) for ln in r.stdout.splitlines() if " = " in ln and not ln.startswith("#"))
    # a box with no known app: no launcher; E = the layout item (issue 1441); on the stream role the first E is
    # the headphone volume item (issue 1465 item 3 revision)
    assert cfg["panel_items"] == "TSEEC"
    assert cfg["panel_position"].startswith("bottom")
    assert cfg["panel_size"] == "100% 30"
    assert cfg["strut_policy"] == "follow_size"
    assert cfg["mouse_right"] == "none" and cfg["mouse_middle"] == "none"   # nothing closes a window
    assert "launcher_item_app" not in r.stdout


# Owner 14.10.2026 (verbatim): "dalsia vec aplikacie v liste na linuxe ked zavriem tak tam maju byt aby
# som ich aj otvorit vedel lebo teraz neviem" -- a launcher per app the box has, started through its unit.
def _apps_home(tmp_path, units=("strih-obs.service", "bkshading-panel-app.service"), restreamer=True,
               rustdesk=True):
    home = tmp_path / "home"
    ud = home / ".config" / "systemd" / "user"
    ud.mkdir(parents=True)
    for u in units:
        (ud / u).write_text("[Service]\n")
    sysd = tmp_path / "sysunits"
    sysd.mkdir()
    if restreamer:
        (sysd / "restreamer.service").write_text("[Service]\n")
    rd = tmp_path / "rustdesk"
    if rustdesk:
        _exec(rd, "#!/bin/sh\n")
    # issue 1464: no Chrome of the test host leaks in (dev1 has google-chrome-stable installed)
    return home, {"OBS_BOX_PANEL_SYS_UNIT_DIR": str(sysd), "OBS_BOX_PANEL_RUSTDESK_BIN": str(rd),
                  "OBS_BOX_PANEL_CHROME_BIN": str(tmp_path / "no-chrome"),
                  "OBS_BOX_PANEL_SHOT_BIN": str(tmp_path / "no-flameshot")}


def test_every_app_the_box_has_gets_a_launcher_started_through_its_unit(tmp_path):
    home, env = _apps_home(tmp_path)
    r = _bash('obs_box_panel_launchers "$1"', str(home), env=env)
    rows = [ln.split("|") for ln in r.stdout.splitlines()]
    # issue 1464: the power button first (the left end) on every box
    assert [x[0] for x in rows] == ["power", "obs", "shading", "restreamer", "streamer", "rustdesk"], r.stdout + r.stderr
    ex = {x[0]: x[2] for x in rows}
    assert ex["obs"] == "systemctl --user start strih-obs.service"
    assert ex["shading"] == "systemctl --user start bkshading-panel-app.service"
    assert ex["restreamer"] == "systemctl --user start restreamer.service"
    # issue 1465 item 7: a binary launcher starts its app in its own scope, never in the panel unit
    assert ex["rustdesk"] == "/usr/bin/systemd-run --user --scope --collect --quiet --description=obs-box-panel-app-%s -- " % "rustdesk" + str(tmp_path / "rustdesk")


def test_a_box_without_an_app_gets_no_launcher_for_it(tmp_path):
    home, env = _apps_home(tmp_path, units=("strih-obs.service",), restreamer=False, rustdesk=False)
    r = _bash('obs_box_panel_launchers "$1"', str(home), env=env)
    assert [ln.split("|")[0] for ln in r.stdout.splitlines()] == ["power", "obs", "streamer"]


def test_the_config_puts_the_launchers_in_front_of_the_taskbar(tmp_path):
    home, env = _apps_home(tmp_path)
    r = _bash('obs_box_panel_tint2rc "$1"', str(home), env=env)
    cfg = [ln for ln in r.stdout.splitlines() if not ln.startswith("#")]
    assert "panel_items = LTSEEC" in cfg
    apps = [ln.split(" = ", 1)[1] for ln in cfg if ln.startswith("launcher_item_app = ")]
    assert apps == [str(home / (".local/share/applications/obs-box-panel-%s.desktop" % i))
                    for i in ("power", "obs", "shading", "restreamer", "streamer", "rustdesk")]


@pytest.mark.parametrize("box", ["stream-pp", "strih-pp", "strih-snv"])
def test_every_role_gets_the_panel_one_linux_workstation_type(box):
    r = _bash('obs_box_step_applies 16h-panel && echo RUN', box=box)
    assert r.stdout.strip() == "RUN", r.stderr


def _autostart(box):
    """The box's autostart through the shared renderer the issue-1361 golden uses (every lib sourced)."""
    r = subprocess.run(["bash", str(REPO / "tests/fixtures/strih_box_1361/render.sh"), str(REPO), box],
                       capture_output=True, text=True, cwd=str(REPO), timeout=120)
    assert r.returncode == 0, r.stderr
    return r.stdout.split("=== openbox-autostart ===\n", 1)[1].split("\n=== ", 1)[0].splitlines()


@pytest.mark.parametrize("box", ["stream-pp", "strih-pp"])
def test_the_autostart_starts_the_panel_after_the_display_import(box):
    lines = _autostart(box)
    start = "systemctl --user start obs-box-panel.service || true"
    imp = "systemctl --user import-environment DISPLAY XAUTHORITY || true"
    assert start in lines and lines.index(imp) < lines.index(start)


def test_the_unit_runs_tint2_with_the_declared_config_and_restarts():
    u = (REPO / "systemd" / "obs-box-panel.service").read_text()
    # issue 1424: tint2 starts only once X has a screen with a monitor (the display watch's guard execs it)
    assert ("ExecStart=/usr/bin/python3 /usr/local/bin/strih_display_watch.py --exec-when-screen "
            "/usr/bin/tint2 -c %h/.config/tint2/tint2rc") in u
    assert "Restart=always" in u and "Environment=DISPLAY=:0" in u


class Box:
    def __init__(self, tmp):
        self.tmp = tmp
        self.bin = tmp / "bin"
        self.bin.mkdir()
        self.log = tmp / "calls"
        self.home = tmp / "home"
        self.home.mkdir()
        self.state = tmp / "state"
        self.state.mkdir()
        _exec(self.bin / "apt-get", '#!/bin/bash\necho "apt-get $*" >> %s\ntouch %s/installed\n' % (self.log, self.state))
        # issue 1749: tint2 is asked for its version too, and comes from a pinned package that lies ready here
        _exec(self.bin / "dpkg-query", '#!/bin/bash\n[ -e %s/installed ] || exit 0\n'
              'case "$*" in *Version*) printf "installed 17.0.1-1+mediabox1";; *) printf "install ok installed";; esac\n'
              % self.state)
        _exec(self.bin / "apt-mark", "#!/bin/bash\nexit 0\n")
        deb = tmp / "tint2" / "tint2-17.0.1-mediabox1-linux-amd64.deb"
        deb.parent.mkdir()
        deb.write_bytes(b"deb")
        self.tint2_pin = tmp / "tint2" / "pin"
        self.tint2_pin.write_text("TINT2_RELEASE_TAG=tint2-17.0.1-mediabox1\nTINT2_RELEASE_VERSION=17.0.1-1+mediabox1\n"
                                  "TINT2_RELEASE_SHA256=%s\n" % hashlib.sha256(b"deb").hexdigest())
        _exec(self.bin / "systemctl", '#!/bin/bash\necho "systemctl $*" >> %s\n'
              'case "$*" in *is-enabled*) cat %s/en 2>/dev/null;; *is-active*) cat %s/act 2>/dev/null;;'
              ' *MainPID*) cat %s/pid 2>/dev/null;; esac\nexit 0\n' % (self.log, self.state, self.state, self.state))
        _exec(self.bin / "wmctrl", '#!/bin/bash\ncat %s/wm 2>/dev/null\nexit 0\n' % self.state)
        _exec(self.bin / "chown", '#!/bin/bash\nexit 0\n')
        # issue 1464: logind as the desktop user, through systemd-run --user (the stub drops its options
        # and runs the command); busctl answers `s "yes"` unless state/off or state/reb names another word
        _exec(self.bin / "systemd-run", '#!/bin/bash\necho "systemd-run $*" >> %s\n'
              'while [ "${1#--}" != "$1" ]; do shift; done\nexec "$@"\n' % self.log)
        _exec(self.bin / "busctl", '#!/bin/bash\ncase "$*" in *CanPowerOff*) f=off;; *CanReboot*) f=reb;; esac\n'
              'if [ -e %s/$f ]; then cat %s/$f; else printf \'s "yes"\\n\'; fi\n' % (self.state, self.state))
        self.power = tmp / "bin-local" / "obs-box-power"
        # issue 1441: the keyboard layout helper's installed path + a stand-in for its live `print` on :0
        self.kbd_helper = tmp / "lib" / "camera-box" / "obs_box_kbd_layout.py"
        _exec(self.bin / "kbdpy", '#!/bin/bash\ncat %s/kbd 2>/dev/null\nexit 0\n' % self.state)
        self.stock_rc = tmp / "stock-rc.xml"
        self.stock_rc.write_text('<openbox_config>\n<keyboard>\n  <keybind key="Print">\n'
                                 '    <action name="Execute"><command>scrot</command></action>\n'
                                 '  </keybind>\n</keyboard>\n</openbox_config>\n')
        self.proc = tmp / "proc"
        (self.proc / "4242").mkdir(parents=True)
        os.symlink("/usr/bin/tint2", self.proc / "4242" / "exe")

    def env(self):
        return {"PATH": "%s:%s" % (self.bin, os.environ["PATH"]), "STRIH_SESSION_APPS_EUID": "1000",
                "OBS_BOX_TINT2_PIN_FILE": str(self.tint2_pin), "OBS_BOX_TINT2_CACHE": str(self.tint2_pin.parent),
                "OBS_BOX_PANEL_PROC": str(self.proc),
                "OBS_BOX_PANEL_SYS_UNIT_DIR": str(self.tmp / "no-sys-units"),
                "OBS_BOX_PANEL_RUSTDESK_BIN": str(self.tmp / "no-rustdesk"),
                "OBS_BOX_PANEL_KBD_HELPER": str(self.kbd_helper), "OBS_BOX_PANEL_KBD_PYTHON": str(self.bin / "kbdpy"),
                # issue 1458: the recordings helper's installed path; no pcmanfm binary = no launcher here
                "OBS_BOX_PANEL_FILES_HELPER": str(self.tmp / "lib" / "camera-box" / "obs_box_recordings.py"),
                "OBS_BOX_PANEL_FILES_BIN": str(self.tmp / "no-pcmanfm"),
                # issue 1464: the power program's installed path (never the real /usr/local/bin); no Chrome
                "OBS_BOX_PANEL_POWER_HELPER": str(self.power),
                "OBS_BOX_PANEL_CHROME_BIN": str(self.tmp / "no-chrome"),
                # issue 1481: no flameshot binary = no screenshot launcher here; the stock openbox rc.xml
                # the install seeds the user's from (never the test host's /etc/xdg)
                "OBS_BOX_PANEL_SHOT_BIN": str(self.tmp / "no-flameshot"),
                "OBS_BOX_PANEL_OPENBOX_RC_SRC": str(self.stock_rc)}

    def with_obs(self):
        ud = self.home / ".config" / "systemd" / "user"
        ud.mkdir(parents=True, exist_ok=True)
        (ud / "strih-obs.service").write_text("[Service]\n")

    def calls(self):
        return self.log.read_text() if self.log.exists() else ""


@pytest.fixture
def box(tmp_path):
    return Box(tmp_path)


def test_install_writes_config_and_unit_enables_and_never_starts(box):
    r = _bash('obs_box_panel_install "$1" "$2" "$(id -un)"', str(REPO), str(box.home), env=box.env())
    assert r.returncode == 0, r.stderr
    cfg = box.home / ".config" / "tint2" / "tint2rc"
    # issue 1441: the config names the keyboard helper's installed path, so render it with the box's seams
    # issue 1464: every box has at least the power launcher, so render it for the box's home
    assert cfg.read_text() == _bash('obs_box_panel_tint2rc "$1"', str(box.home), env=box.env()).stdout
    unit = box.home / ".config" / "systemd" / "user" / "obs-box-panel.service"
    assert unit.read_bytes() == (REPO / "systemd" / "obs-box-panel.service").read_bytes()
    calls = box.calls()
    assert re.search(r"^apt-get install -y .*/tint2-17\.0\.1-mediabox1-linux-amd64\.deb$", calls, re.M)
    assert "systemctl --user enable obs-box-panel.service" in calls
    assert " start " not in calls.replace("try-restart", "")


def test_a_second_install_changes_nothing(box):
    a = ('obs_box_panel_install "$1" "$2" "$(id -un)"', str(REPO), str(box.home))
    _bash(*a, env=box.env())
    box.log.unlink()
    r = _bash(*a, env=box.env())
    assert r.returncode == 0 and "written" not in r.stdout, r.stdout
    assert "try-restart" not in box.calls() and "apt-get" not in box.calls()


def _rows(box):
    r = _bash('obs_box_panel_grade_rows "$1" "$2" "$(id -un)"', str(REPO), str(box.home), env=box.env())
    assert r.returncode == 0, r.stderr
    return [tuple(ln.split("|", 1)) for ln in r.stdout.splitlines()]


def _healthy(box):
    _bash('obs_box_panel_install "$1" "$2" "$(id -un)"', str(REPO), str(box.home), env=box.env())
    (box.state / "en").write_text("enabled\n")
    (box.state / "act").write_text("active\n")
    (box.state / "pid").write_text("4242\n")
    (box.state / "wm").write_text("0x01 -1 tint2.Tint2 strih-pp tint2\n0x02 0 obs.obs strih-pp OBS\n")
    (box.state / "kbd").write_text("US\n")


def test_a_healthy_panel_passes_ten_rows(box):
    _healthy(box)
    rows = _rows(box)
    # issue 1448: + (panel-discord) on the stream role; issue 1441: + (panel-kbd); issue 1458: + (panel-files);
    # issue 1464: + (panel-power); issue 1481: + (panel-shot)
    assert [st for st, _ in rows] == ["OK"] * 10, rows
    assert _bash("printf %s $OBS_BOX_PANEL_ROWS").stdout == "10"


def test_install_writes_the_obs_launcher_and_its_icon(box):
    box.with_obs()
    r = _bash('obs_box_panel_install "$1" "$2" "$(id -un)"', str(REPO), str(box.home), env=box.env())
    assert r.returncode == 0, r.stderr
    desk = box.home / ".local/share/applications/obs-box-panel-obs.desktop"
    text = desk.read_text()
    assert "Exec=systemctl --user start strih-obs.service" in text and "Name=OBS Studio" in text
    icon = box.home / ".local/share/icons/obs-box-panel/obs.png"
    assert icon.read_bytes() == obs_src.path("vendor/obs-studio/frontend/cmake/linux/icons/obs-logo-128.png").read_bytes()
    assert "launcher_item_app = %s" % desk in (box.home / ".config/tint2/tint2rc").read_text()
    st, d = [r for r in _rows_after_health(box) if "(panel-launchers)" in r[1]][0]
    assert st == "OK", d
    desk.write_text("[Desktop Entry]\nExec=obs\n")
    st, d = [r for r in _rows(box) if "(panel-launchers)" in r[1]][0]
    assert st == "FAIL" and "obs-box-panel-obs.desktop" in d, d


def _rows_after_health(box):
    (box.state / "en").write_text("enabled\n")
    (box.state / "act").write_text("active\n")
    (box.state / "pid").write_text("4242\n")
    (box.state / "wm").write_text("0x01 -1 tint2.Tint2 strih-pp tint2\n")
    return _rows(box)


def test_each_broken_piece_fails_its_row(box):
    _healthy(box)
    (box.home / ".config" / "tint2" / "tint2rc").write_text("panel_items = LTSC\n")
    (box.state / "act").write_text("failed\n")
    (box.state / "wm").write_text("0x02 0 obs.obs strih-pp OBS\n")
    (box.state / "installed").unlink()
    box.kbd_helper.write_text("# old\n")
    box.power.write_text("# old\n")
    rows = dict((d.split(")", 1)[0][1:], st) for st, d in _rows(box))
    assert rows == {"panel-pkg": "FAIL", "panel-config": "FAIL", "panel-launchers": "OK", "panel-unit": "FAIL",
                    "panel-discord": "FAIL", "panel-kbd": "FAIL", "panel-files": "FAIL",
                    "panel-power": "FAIL", "panel-shot": "FAIL",
                    "panel-window": "FAIL"}   # the stub's dpkg state covers discord and pcmanfm too


def test_no_window_list_is_a_note_not_a_failure(box):
    _healthy(box)
    (box.state / "wm").unlink()
    rows = dict((d.split(")", 1)[0][1:], st) for st, d in _rows(box))
    assert rows["panel-window"] == "NOTE"


def test_setup_and_verify_wire_the_panel():
    s = (SCRIPTS / "setup-strih.sh").read_text()
    v = (SCRIPTS / "verify-strih.sh").read_text()
    assert 'obs_box_panel_install "${HERE}/.." "$USER_HOME" "$DESKTOP_USER"' in s
    assert "obs_box_step_applies 16h-panel" in s
    assert 'obs_box_panel_grade_report "${HERE}/.." "$USER_HOME"' in v
    assert len(s.splitlines()) <= 1000 and len(v.splitlines()) <= 1000



# --- issue 1424 (independent review): tint2 runs through the display watch's screen guard ------------

def test_the_unit_skips_cleanly_without_its_guard_program():
    u = (REPO / "systemd" / "obs-box-panel.service").read_text()
    assert "ConditionPathExists=/usr/local/bin/strih_display_watch.py" in u.splitlines()


def test_the_unit_row_never_blames_the_guard_without_the_session_apps_lib():
    body = (REPO / "scripts/lib/obs-box-panel.sh").read_text().split("obs_box_panel_grade_rows() {", 1)[1]
    assert "declare -F strih_session_apps_bin_dir" in body.split("\n}\n", 1)[0]


def test_the_unit_row_names_a_missing_guard_and_a_panel_waiting_for_a_monitor(box):
    _healthy(box)
    guard_dir = box.tmp / "guard-bin"
    guard_dir.mkdir()
    env = dict(box.env(), STRIH_SESSION_APPS_BIN_DIR=str(guard_dir))
    (box.state / "act").write_text("inactive\n")
    r = _bash('obs_box_panel_grade_rows "$1" "$2" "$(id -un)"', str(REPO), str(box.home), env=env)
    row = [ln for ln in r.stdout.splitlines() if "(panel-unit)" in ln][0]
    assert row.startswith("FAIL|") and "strih_display_watch.py" in row and "16d" in row, row
    (guard_dir / "strih_display_watch.py").write_text("#\n")
    (box.state / "act").write_text("active\n")
    os.unlink(box.proc / "4242" / "exe")
    os.symlink("/usr/bin/python3.12", box.proc / "4242" / "exe")
    r = _bash('obs_box_panel_grade_rows "$1" "$2" "$(id -un)"', str(REPO), str(box.home), env=env)
    row = [ln for ln in r.stdout.splitlines() if "(panel-unit)" in ln][0]
    assert row.startswith("FAIL|") and "waits for a monitor" in row, row
