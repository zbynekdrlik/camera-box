"""Issue 1424 (owner 17.12.2026: "nemozme mat takto extremne fail produkcne riesneie, ze ak je vypnuty monitor tak
vlastne je rig nefunkcny!!!") -- the strih's multiview on HDMI-0 works whether the cutter's monitor is on or off.

Read live on strih-pp: an X started with no display of the NVIDIA screen lit refuses OBS's acquire of HDMI-0 (-13) for
its whole life (16.12. 12:50, 17.12. 08:26, 09:24, 10:13); an X started with the cutter's NEC lit lets it through.
Proven fix (17.12.2026 10:18-10:20, cutter's monitor off): the operator connector is always connected for X
(`ConnectedMonitor` + `CustomEDID` with a 1920x1080 EDID); X lights it, OBS acquires HDMI-0, the multiview is live.

The box fact STRIH_X_OPERATOR_OUTPUT names that connector (strih-pp DP-2, `none` elsewhere); setup-strih step 6 writes the
EDID and the two options, verify's (display-x-config) grades them. With `none` the file is byte-identical to before.
"""
import os
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent.parent
SCRIPTS = REPO / "scripts"
XLIB = SCRIPTS / "lib" / "strih-x-display.sh"
DRM_LIB = SCRIPTS / "lib" / "strih-drm-output.sh"
APPS_LIB = SCRIPTS / "lib" / "strih-session-apps.sh"
FACTS = SCRIPTS / "lib" / "strih-box-facts.sh"
OUTS = "HDMI-0 DP-0 DP-1 HDMI-1 DP-2 DP-3"
PP_MM = "DP-0: nvidia-auto-select, DP-1: nvidia-auto-select, DP-2: nvidia-auto-select, DP-3: nvidia-auto-select"
PP_XR = "Screen 0: minimum 8 x 8, current 1920 x 1080, maximum 32767 x 32767\n" + "".join(
    "%s %s (normal left inverted right x axis y axis)\n" % (o, "connected primary 1920x1080+0+0" if o == "DP-2" else "disconnected")
    for o in OUTS.split())
PP_CONFIG = ('{"enabled":true,"outputs":[{"connector":"HDMI-0","argb":2105376,"view":"multiview","backend":"vk-direct"},'
             '{"connector":"HDMI-1","argb":2105376,"view":"program","backend":"vk-direct","audio":false}]}\n')


def _run(body, tmp_path, forced=None, sources=(XLIB,), xrandr=PP_XR):
    b = tmp_path / "bin"
    b.mkdir(exist_ok=True)
    (tmp_path / "xrandr.out").write_text(xrandr)
    (b / "xrandr").write_text('#!/bin/bash\ncat "%s"\n' % (tmp_path / "xrandr.out"))
    (b / "xrandr").chmod(0o755)
    (b / "id").write_text("#!/bin/bash\necho 1000\n")
    (b / "id").chmod(0o755)
    harness = ("set -euo pipefail\nwarn() { echo \"WARN $*\"; }\n"
               "obs_box_step_applies() { printf 'harness'; return 1; }\n"
               + "".join('. "%s"\n' % s for s in sources) + body)
    e = dict(os.environ, PATH="%s:%s" % (b, os.environ["PATH"]), STRIH_X_CONF_DIR=str(tmp_path / "xorg.conf.d"),
             STRIH_X_XORG_LOG=str(tmp_path / "Xorg.0.log"), STRIH_SESSION_APPS_EUID="1000",
             STRIH_X_EDID_PATH=str(tmp_path / "X11" / "camera-box-operator-1080p.bin"))
    if forced is not None:
        e["STRIH_X_OPERATOR_OUTPUT"] = forced
    return subprocess.run(["bash", "-c", harness], capture_output=True, text=True, env=e, cwd=str(REPO), timeout=60)


def _home(tmp_path):
    home = tmp_path / "home"
    (home / ".camera-box").mkdir(parents=True, exist_ok=True)
    (home / ".camera-box" / "drm-output.json").write_text(PP_CONFIG)
    (home / ".config").mkdir(parents=True, exist_ok=True)
    (home / ".config" / "strih-display-watch.env").write_text("STRIH_DISPLAY_WATCH_HDMI=operator\n")
    return home


def _provision(tmp_path, home, forced):
    return _run('strih_x_display_provision "%s" newlevel "%s" "%s"' % (home, SCRIPTS, home / ".camera-box" / "drm-output.json"),
                tmp_path, forced=forced, sources=(DRM_LIB,))


def _grade(tmp_path, home, forced):
    (tmp_path / "Xorg.0.log").write_text('[    10.5] (**) NVIDIA(0): Option "MetaModes" "%s"\n' % PP_MM)
    r = _run('strih_x_display_grade_row "%s" "%s" newlevel' % (REPO, home), tmp_path, forced=forced, sources=(APPS_LIB,))
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


# --- the file ------------------------------------------------------------------------------------------------

def test_the_operator_connector_is_always_connected_for_x(tmp_path):
    r = _run('strih_x_display_conf_text "HDMI-0 HDMI-1" "%s" DP-2' % OUTS, tmp_path)
    assert r.returncode == 0, r.stderr
    lines = [ln.strip() for ln in r.stdout.splitlines()]
    cm = lines.index('Option "ConnectedMonitor" "DP-2"')
    ed = lines.index('Option "CustomEDID" "DP-2:%s"' % (tmp_path / "X11" / "camera-box-operator-1080p.bin"))
    assert cm < ed < lines.index('Option "MetaModes" "%s"' % PP_MM)


def test_none_writes_the_file_of_before_byte_for_byte(tmp_path):
    old = _run('strih_x_display_conf_text "HDMI-0" "HDMI-0 DP-0"', tmp_path).stdout
    new = _run('strih_x_display_conf_text "HDMI-0" "HDMI-0 DP-0" none', tmp_path).stdout
    assert old and new == old and "ConnectedMonitor" not in new


@pytest.mark.parametrize("forced", ["HDMI-0", "HDMI-1", 'DP-2"', "DP-2 DP-3", "DP-9"])
def test_a_connector_it_cannot_force_is_refused(tmp_path, forced):
    r = _run('strih_x_display_conf_text "HDMI-0 HDMI-1" "%s" \'%s\' || echo REFUSED' % (OUTS, forced), tmp_path)
    assert r.stdout.strip() == "REFUSED", (forced, r.stdout)


# --- setup-strih step 6 + verify ------------------------------------------------------------------------------

def test_step_6_writes_a_valid_1080p_edid_and_the_options(tmp_path):
    home = _home(tmp_path)
    r = _provision(tmp_path, home, "DP-2")
    assert r.returncode == 0, r.stderr
    edid = (tmp_path / "X11" / "camera-box-operator-1080p.bin").read_bytes()
    assert len(edid) == 128 and edid[:8] == bytes([0, 255, 255, 255, 255, 255, 255, 0]) and sum(edid) % 256 == 0
    dtd = edid[54:72]
    assert dtd[2] | (dtd[4] >> 4) << 8 == 1920 and dtd[5] | (dtd[7] >> 4) << 8 == 1080
    assert (dtd[0] | dtd[1] << 8) * 10000 == 148500000
    conf = (tmp_path / "xorg.conf.d" / "15-camera-box-fixed-hdmi.conf").read_text()
    assert 'Option "ConnectedMonitor" "DP-2"' in conf
    again = _provision(tmp_path, home, "DP-2")
    assert "unchanged" in again.stdout and "WARN" not in again.stdout


def test_step_6_with_none_removes_only_our_edid(tmp_path):
    home = _home(tmp_path)
    _provision(tmp_path, home, "DP-2")
    r = _provision(tmp_path, home, "none")
    assert r.returncode == 0, r.stderr
    assert not (tmp_path / "X11" / "camera-box-operator-1080p.bin").exists()
    assert "ConnectedMonitor" not in (tmp_path / "xorg.conf.d" / "15-camera-box-fixed-hdmi.conf").read_text()


def test_verify_grades_the_edid_and_the_options(tmp_path):
    home = _home(tmp_path)
    _provision(tmp_path, home, "DP-2")
    assert _grade(tmp_path, home, "DP-2").startswith("OK|"), _grade(tmp_path, home, "DP-2")
    (tmp_path / "X11" / "camera-box-operator-1080p.bin").write_bytes(b"\0" * 128)
    row = _grade(tmp_path, home, "DP-2")
    assert row.startswith("FAIL|") and "camera-box-operator-1080p.bin" in row, row
    (tmp_path / "X11" / "camera-box-operator-1080p.bin").unlink()
    assert _grade(tmp_path, home, "DP-2").startswith("FAIL|")


# --- the box fact ---------------------------------------------------------------------------------------------

def _fact(box, env=None):
    return subprocess.run(["bash", "-c", 'set -euo pipefail\n. "%s"\nstrih_box_load "$1"\nstrih_box_fact STRIH_X_OPERATOR_OUTPUT' % FACTS,
                           "t", box], capture_output=True, text=True, env=env, timeout=30)


@pytest.mark.parametrize("box, want", [("strih-pp", "DP-2"), ("strih-snv", "none"), ("stream-pp", "none"), ("stream-snv", "none")])
def test_the_fact_names_strih_pps_operator_connector(box, want):
    r = _fact(box, env={k: v for k, v in os.environ.items() if not k.startswith("STRIH_")})
    assert r.returncode == 0 and r.stdout == want, (box, r.stdout, r.stderr)


@pytest.mark.parametrize("box, value", [("strih-pp", "HDMI-0"), ("strih-pp", "DP-2 DP-3"), ("stream-pp", "DP-2")])
def test_a_wrong_fact_is_refused_by_name(tmp_path, box, value):
    d = tmp_path / "boxes"
    d.mkdir()
    for f in (SCRIPTS / "strih-boxes").iterdir():
        (d / f.name).write_text(f.read_text())
    p = d / ("%s.env" % box)
    body = p.read_text()
    old = [ln for ln in body.splitlines() if ln.startswith("STRIH_X_OPERATOR_OUTPUT=")][0]
    p.write_text(body.replace(old + "\n", "STRIH_X_OPERATOR_OUTPUT=%s\n" % value))
    env = {k: v for k, v in os.environ.items() if not k.startswith("STRIH_")}
    env["STRIH_BOXES_DIR"] = str(d)
    r = _fact(box, env=env)
    assert r.returncode != 0 and "STRIH_X_OPERATOR_OUTPUT" in r.stderr, (r.stdout, r.stderr)
