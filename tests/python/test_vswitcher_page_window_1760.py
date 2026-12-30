"""issue 1760: the page of vswitcher in a window on the operator's screen, on the strih whose facts say so."""
import argparse
import configparser
import shlex

import pytest

import strih_session_apps_fakes_1399 as F

UNIT = "vswitcher-page-app.service"
CLASS, TITLE = "vswitcher-page-app.Vswitcher-page-app", "vswitcher stránka"
BASE = F.SCRIPTS / "lib" / "obs-box-baseline.sh"
PROVISION = F.SCRIPTS / "lib" / "strih-provision.sh"
ROLE = F.SCRIPTS / "lib" / "obs-box-role.sh"


def _box(name, body):
    r = F.bash("strih_box_load %s\nobs_box_role_apply\n%s" % (name, body), sources=(BASE, PROVISION, ROLE))
    assert r.returncode == 0, r.stderr
    return r.stdout


@pytest.mark.parametrize("name,there", [("strih-pp", True), ("strih-snv", False), ("stream-pp", False), ("stream-snv", False)])
def test_only_poprads_strih_has_the_window(name, there):
    assert ("systemctl --user start %s || true" % UNIT in _box(name, "strih_session_apps_autostart_lines")) is there
    # without it the page has no moving picture
    assert ("gstreamer1.0-libav" in _box(name, "strih_session_apps_packages").split()) is there


def test_the_list_does_not_grow_when_it_is_applied_twice():
    assert _box("strih-pp", "obs_box_role_apply\nstrih_session_apps_autostart_lines").count(UNIT) == 1


def test_it_is_graded_like_the_other_windows():
    rows = [int(_box(b, "strih_session_apps_row_count")) for b in ("strih-pp", "strih-snv")]
    assert rows[0] == rows[1] + 2   # its unit and its window
    out = _box("strih-pp", "strih_session_app_script %s; echo; strih_session_app_item %s" % (UNIT, UNIT))
    assert out.split() == ["bkshading_panel_app.py", "vswitcher-page"]
    win = "vswitcher-page-window|%s|%s|%s" % (UNIT, CLASS, TITLE)
    out = _box("strih-pp", 'strih_session_app_window_row "%s" 1 "0x01  0 %s  strih-pp %s" x' % (win, CLASS, TITLE))
    assert out.startswith("OK|(vswitcher-page-window)")
    assert _box("strih-pp", "_strih_session_apps_windows").splitlines()[-1] == win
    assert UNIT not in _box("strih-snv", "_strih_session_apps_windows")


def test_the_unit_opens_the_page_of_this_box():
    u = configparser.ConfigParser(strict=False, interpolation=None)
    u.optionxform = str
    u.read(F.REPO / "systemd" / UNIT)
    s = u["Service"]
    p = argparse.ArgumentParser()
    for a in ("--title", "--prgname", "--url"):
        p.add_argument(a)
    argv = shlex.split(s["ExecStart"])
    a = p.parse_args(argv[2:])
    assert argv[:2] == ["/usr/bin/python3", "/usr/local/bin/bkshading_panel_app.py"]
    assert (a.title, a.prgname, a.url) == (TITLE, "vswitcher-page-app", "http://localhost:8780/")
    # only what nothing else wants: with a weight of 20 it took the processor from the decoding of the cameras (four late
    # pictures on 30.12.2026 at 16:58, measured by vswitcher)
    assert (s["Restart"], s["Nice"], s["CPUSchedulingPolicy"]) == ("always", "10", "idle")
    # a weight on one service of the user gives every other one the same share as the engine (vswitcher, 30.12.2026)
    assert "CPUWeight" not in s
