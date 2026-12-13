"""Issue 1399 -- the shared fakes of the strih-snv session-apps tests (scripts/lib/strih-session-apps.sh).

The install (setup-strih step 16d) and the grader (verify-strih items 37-40) run for real under the
callers' `set -euo pipefail`, through their path seams, with fake `dpkg-query` / `apt-get` /
`systemctl` / `sudo` / `id` / `chown` / `wmctrl` on PATH, a fake /proc and a fake home + runtime dir.
Used by test_strih_session_apps_1399.py (the keeper + the panel), test_strih_companion_satellite_1399.py
(Companion Satellite + its watch) and test_dantesync_tray_1429.py (the dantesync tray, issue 1429).

Issue 1429: the install also fetches the dantesync tray from the pinned release. `bash` keeps every run
hermetic: unless a test passes its own, DANTESYNC_RELEASE_BASE is a file:// URL that does not exist and
DANTESYNC_INSTALL_TRAY_BIN a path nobody can write, so no test ever reaches GitHub or /usr/local/bin.
`tray_env` serves a fake release (a file:// tree read by the real curl) at the pin 1.18.0.

Issue 1485: dstack's tray dtray rides the same loop. `HERMETIC` points its release, binary, record and
device-marker paths at nonexistent places and declares no Dante device (DTRAY_DANTE_DEVICES=none);
`fake_dtray` installs a fake binary + record, `dtray_pin` writes a fixture pin for it.

Issue 1590: the dcontroller window (`dcontroller-panel-app.service`) runs the panel program with its own
title / program name / URL; `WIN` lists both panel windows, `DCONTROLLER_ARGV` is its argv tail.

Issue 1542: the intercom tray (strih role only) rides the same loop. `HERMETIC` points its binary and record
at nonexistent places and its bundle at a missing file:// release, so no test reaches GitHub or /usr/local;
`fake_intercom_tray` installs a fake binary + record (graded by the record: the checkout has no extracted
bundle at the fixture tag), `intercom_tray_env` names those seams.
"""
import hashlib
import json
import os
import shutil
import subprocess
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent.parent
SCRIPTS = REPO / "scripts"
LIB = SCRIPTS / "lib" / "strih-session-apps.sh"
UNITS = ("strih-browser-keeper.service", "bkshading-panel-app.service", "dcontroller-panel-app.service",
         "companion-satellite.service", "strih-satellite-watch.timer", "dsync-tray.service", "strih-display-watch.service", "dtray.service",
         "intercom-tray.service")
# every unit FILE the install writes (the watch timer's oneshot service rides with the timer)
UNIT_FILES = ("strih-browser-keeper.service", "bkshading-panel-app.service", "dcontroller-panel-app.service",
              "companion-satellite.service",
              "strih-satellite-watch.timer", "strih-satellite-watch.service", "dsync-tray.service",
              "strih-display-watch.service", "dtray.service", "intercom-tray.service")
PROGRAMS = ("strih_browser_keeper.py", "bkshading_panel_app.py", "strih_satellite_watch.py",
            "strih_display_watch.py")
LEAKY = ("STRIH_SESSION_APPS_BIN_DIR", "STRIH_SESSION_APPS_RUNTIME_DIR", "STRIH_SESSION_APPS_EUID",
         "STRIH_SESSION_APPS_PYTHON", "STRIH_SESSION_APPS_SATELLITE_BIN", "STRIH_LX_IP", "STRIH_BOXES_DIR",
         "DANTESYNC_VERSION_PIN", "DANTESYNC_RELEASE_BASE", "DANTESYNC_INSTALL_TRAY_BIN",
         "DANTESYNC_INSTALL_TRAY_RELEASE_FILE", "DTRAY_PIN_FILE", "DTRAY_RELEASE_BASE", "DTRAY_BIN",
         "DTRAY_RELEASE_FILE", "DTRAY_DEVICES_DIR", "DTRAY_DEVICES_RECORD", "DTRAY_DANTE_DEVICES",
         "DTRAY_INTERCOM_PIN_FILE", "DTRAY_OBS_PIN_FILE", "DTRAY_PRINT_TIMEOUT", "INTERCOM_TRAY_BIN",
         "INTERCOM_TRAY_RELEASE_FILE", "STRIH_INTERCOM_PIN_FILE", "STRIH_INTERCOM_RELEASE_URL",
         "STRIH_INTERCOM_TARBALL_SRC")
# issue 1429: the hermetic defaults (see the module doc); a test's own env wins
HERMETIC = {"DANTESYNC_RELEASE_BASE": "file:///nonexistent-1429/release",
            "DANTESYNC_INSTALL_TRAY_BIN": "/nonexistent-1429/bin/dsync-tray",
            "DANTESYNC_INSTALL_TRAY_RELEASE_FILE": "/nonexistent-1429/share/release",
            # issue 1485: dtray never reaches GitHub, /usr/local or /etc/dstack in a test
            "DTRAY_RELEASE_BASE": "file:///nonexistent-1485/release", "DTRAY_BIN": "/nonexistent-1485/bin/dtray",
            "DTRAY_RELEASE_FILE": "/nonexistent-1485/share/release",
            "DTRAY_DEVICES_DIR": "/nonexistent-1485/etc/dstack/devices",
            "DTRAY_DEVICES_RECORD": "/nonexistent-1485/share/devices", "DTRAY_DANTE_DEVICES": "none",
            # issue 1542: the intercom tray never reaches GitHub or /usr/local in a test
            "INTERCOM_TRAY_BIN": "/nonexistent-1542/bin/intercom-tray",
            "INTERCOM_TRAY_RELEASE_FILE": "/nonexistent-1542/share/release",
            "STRIH_INTERCOM_RELEASE_URL": "file:///nonexistent-1542/release",
            "STRIH_INTERCOM_PIN_FILE": "/nonexistent-1542/intercom-release.pin"}
TRAY_PIN = "1.18.0"
TRAY_ASSET = "dsync-tray-linux-amd64"
# the main processes /proc shows (the watch's oneshot service has none between its runs)
PIDS = {"strih-browser-keeper.service": 4242, "bkshading-panel-app.service": 4343,
        "dcontroller-panel-app.service": 4344,
        "companion-satellite.service": 4444, "strih-satellite-watch.service": 0, "dsync-tray.service": 4545,
        "strih-display-watch.service": 4646, "dtray.service": 4747,
        "intercom-tray.service": 4848}
PANEL_CLASS = "bkshading-panel-app.Bkshading-panel-app"
# issue 1590: the dcontroller window = the same panel program run as dcontroller-panel-app
DCONTROLLER_CLASS = "dcontroller-panel-app.Dcontroller-panel-app"
DCONTROLLER_ARGV = ["--title", "Dcontroller", "--prgname", "dcontroller-panel-app",
                    "--url", "https://dcontroller.newlevel.media/"]
WIN = "0x01  0 %s  strih-snv Shading\n0x02  0 %s  strih-snv Dcontroller\n" % (PANEL_CLASS, DCONTROLLER_CLASS)


def bash(body, env=None, sources=(LIB,), path_prepend=None, stdin=""):
    """Source `sources` under the CALLERS' set -euo pipefail (setup-strih / verify-strih), run `body`."""
    # the role gate setup-strih / verify-strih always have (obs-box-role.sh): no fixed HDMI output here; a
    # sourced obs-box-role.sh replaces it (issue 1424: the display watch's policy fails closed without it)
    harness = ("set -euo pipefail\nobs_box_step_applies() { printf 'harness: no fixed HDMI output'; return 1; }\n"
               + "".join('. "%s"\n' % s for s in sources) + body)
    full_env = {k: v for k, v in os.environ.items() if k not in LEAKY}
    full_env.update(HERMETIC)
    if path_prepend:
        full_env["PATH"] = "%s:%s" % (path_prepend, full_env["PATH"])
    if env:
        full_env.update(env)
    return subprocess.run(["bash", "-c", harness], capture_output=True, text=True, env=full_env,
                          cwd=str(REPO), timeout=60, input=stdin)


def stub(bindir, name, body):
    p = bindir / name
    p.write_text("#!/bin/bash\n" + body)
    p.chmod(0o755)


def fake_bin(tmp_path, *, missing=(), apt_installs=True, enable_ok=True, active="active", wmctrl=None,
             started=None, watch_started=None):
    """Fakes for every external the lib calls. Each logs its argv to <bin>/calls.log. `started` = the
    units' ExecMainStartTimestamp (unix s, default one minute from now: a process newer than the files);
    `watch_started` = the watch oneshot's last run start (default `started`; "" = it never ran)."""
    b = tmp_path / "bin"
    b.mkdir()
    log = b / "calls.log"
    state = b / "installed"
    state.write_text("".join("%s\n" % m for m in missing))
    started = int(time.time()) + 60 if started is None else started
    watch = "@%d" % started if watch_started is None else ("@%d" % watch_started if watch_started != "" else "")
    pid_cases = "".join("%s) echo %d ;; " % (u, p) for u, p in PIDS.items())
    stub(b, "dpkg-query", 'echo "dpkg-query $*" >> "%s"\nlast="${@: -1}"\n'
         'if grep -qxF "$last" "%s"; then exit 1; fi\nprintf "install ok installed"\n' % (log, state))
    stub(b, "apt-get", 'echo "apt-get $*" >> "%s"\n%s\n' % (
        log, ': > "%s"' % state if apt_installs else "exit 100"))
    stub(b, "systemctl", 'echo "systemctl $*" >> "%s"\n'
         'if [ "$2" = enable ]; then %s; fi\n'
         'if [ "$2" = is-active ]; then echo %s; [ %s = active ]; exit; fi\n'
         'if [ "$2" = show ] && [ "$4" = MainPID ]; then\n'
         '  case "${@: -1}" in %s esac\n'
         '  exit 0\nfi\n'
         'if [ "$2" = show ] && [ "$4" = ExecMainStartTimestamp ]; then\n'
         '  case "${@: -1}" in strih-satellite-watch.service) echo "%s" ;; *) echo @%d ;; esac\n'
         '  exit 0\nfi\n'
         'exit 0\n' % (log, "exit 0" if enable_ok else "{ echo 'Failed to connect to bus: No medium found' >&2; exit 1; }",
                       active, active, pid_cases, watch, started))
    # sudo -u USER [VAR=val ...] CMD ...: log it, then run CMD with the VAR=vals (the root path runs for real)
    stub(b, "sudo", 'echo "sudo $*" >> "%s"\n[ "$1" = -u ] && shift 2\nexec env "$@"\n' % log)
    stub(b, "id", 'if [ "$1" = -u ] && [ -n "${2:-}" ]; then echo 1000; else echo 1000; fi\n')
    stub(b, "chown", 'echo "chown $*" >> "%s"\nexit 0\n' % log)
    if wmctrl is not None:
        (b / "wmctrl.out").write_text(wmctrl)
        stub(b, "wmctrl", 'cat "%s"\n' % (b / "wmctrl.out"))
    return b, log


def fake_python_ok(tmp_path):
    p = tmp_path / "py-ok"
    p.write_text("#!/bin/bash\necho \"python $*\" >> \"%s\"\nexit 0\n" % (tmp_path / "bin" / "calls.log"))
    p.chmod(0o755)
    return p


def fake_satellite(tmp_path):
    """The /opt Companion Satellite binary step 16 installs (STRIH_SESSION_APPS_SATELLITE_BIN)."""
    p = tmp_path / "opt" / "companion-satellite" / "companion-satellite"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("#!/bin/sh\n")
    p.chmod(0o755)
    past = time.time() - 86400  # install.sh cp -a keeps the tarball's mtime
    os.utime(p, (past, past))
    return p


def fake_tray_release(tmp_path, content=b"#!/bin/sh\n# dantesync tray v1.18.0\n", sha=None, version=TRAY_PIN):
    """A dantesync release tree served over file:// (the real curl reads it): v<version>/ holds the Linux tray
    and its `.sha256` line (`sha` replaces the true hash). Returns the release base URL."""
    rel = tmp_path / "release"
    d = rel / ("v%s" % version)
    d.mkdir(parents=True, exist_ok=True)
    (d / TRAY_ASSET).write_bytes(content)
    digest = sha or hashlib.sha256(content).hexdigest()
    (d / (TRAY_ASSET + ".sha256")).write_text("%s  %s\n" % (digest, TRAY_ASSET))
    return "file://%s" % rel


def tray_bin(tmp_path):
    return tmp_path / "tray" / "dsync-tray"


def tray_record(tmp_path):
    """The tray's release record (DANTESYNC_INSTALL_TRAY_RELEASE_FILE): `v<version> <sha256>`."""
    return tmp_path / "tray-share" / "release"


def tray_env(tmp_path, **release):
    """The env of an install that fetches the tray: the pin 1.18.0, the fake release, the tray path seam."""
    return {"DANTESYNC_VERSION_PIN": TRAY_PIN, "DANTESYNC_RELEASE_BASE": fake_tray_release(tmp_path, **release),
            "DANTESYNC_INSTALL_TRAY_BIN": str(tray_bin(tmp_path)),
            "DANTESYNC_INSTALL_TRAY_RELEASE_FILE": str(tray_record(tmp_path))}


def fake_tray(tmp_path, version=TRAY_PIN):
    """The dantesync tray step 16d installed (DANTESYNC_INSTALL_TRAY_BIN) + its release record."""
    p = tray_bin(tmp_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("#!/bin/sh\n")
    p.chmod(0o755)
    past = time.time() - 86400
    os.utime(p, (past, past))
    rec = tray_record(tmp_path)
    rec.parent.mkdir(parents=True, exist_ok=True)
    rec.write_text("v%s %s\n" % (version, hashlib.sha256(p.read_bytes()).hexdigest()))
    return p


DTRAY_TAG = "v0.6.19"
DTRAY_ASSET = "dtray-v0.6.19-linux-x86_64"
DTRAY_GOOD = b"#!/bin/sh\n# dtray v0.6.19 (fake)\n"


def dtray_bin(tmp_path):
    return tmp_path / "dtray" / "dtray"


def dtray_record(tmp_path):
    return tmp_path / "dtray-share" / "release"


def dtray_pin(tmp_path, sha=None, first="v0.6.13", tag=DTRAY_TAG, asset=DTRAY_ASSET):
    """A fixture dtray pin (DTRAY_PIN_FILE) naming `sha` (default the sha256 of DTRAY_GOOD)."""
    p = tmp_path / "dtray-release.pin"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("DTRAY_RELEASE_TAG=%s\nDTRAY_RELEASE_ASSET=%s\nDTRAY_RELEASE_SHA256=%s\nDTRAY_DEVICE_FIRST_DSTACK=%s\n"
                 % (tag, asset, sha or hashlib.sha256(DTRAY_GOOD).hexdigest(), first))
    return p


def fake_dtray(tmp_path, content=DTRAY_GOOD):
    """dtray as step 16d installs it (DTRAY_BIN) + its release record."""
    p = dtray_bin(tmp_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(content)
    p.chmod(0o755)
    past = time.time() - 86400
    os.utime(p, (past, past))
    rec = dtray_record(tmp_path)
    rec.parent.mkdir(parents=True, exist_ok=True)
    rec.write_text("%s %s\n" % (DTRAY_TAG, hashlib.sha256(content).hexdigest()))
    return p


def dtray_env(tmp_path):
    """The dtray seams of a test (the fixture pin, the binary, its record, the device markers)."""
    return {"DTRAY_PIN_FILE": str(dtray_pin(tmp_path)), "DTRAY_BIN": str(dtray_bin(tmp_path)),
            "DTRAY_RELEASE_FILE": str(dtray_record(tmp_path)),
            "DTRAY_DEVICES_DIR": str(tmp_path / "dstack-devices"),
            "DTRAY_DEVICES_RECORD": str(tmp_path / "dtray-share" / "devices")}


# issue 1542: the intercom tray. The fixture pin names a tag with no extracted bundle in the checkout, so
# the grader reads the record alone (the bundle-member check has its own test).
ITRAY_TAG = "v9.9.1542"
ITRAY_GOOD = b"#!/bin/sh\n# intercom-tray (fake)\n"


def itray_bin(tmp_path):
    return tmp_path / "itray" / "intercom-tray"


def itray_record(tmp_path):
    return tmp_path / "itray-share" / "release"


def itray_pin(tmp_path, tag=ITRAY_TAG, sha="0" * 64):
    """A fixture intercom pin (STRIH_INTERCOM_PIN_FILE); `sha` is the tarball's (a bundle test sets it)."""
    p = tmp_path / "intercom-release.pin"
    p.write_text("INTERCOM_RELEASE_TAG=%s\nINTERCOM_RELEASE_SHA256=%s\nINTERCOM_RELEASE_DSTACK_VERSION=v0.6.178\n"
                 % (tag, sha))
    return p


def fake_intercom_tray(tmp_path, content=ITRAY_GOOD, tag=ITRAY_TAG):
    """intercom-tray as step 16d installs it (INTERCOM_TRAY_BIN) + its release record."""
    p = itray_bin(tmp_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(content)
    p.chmod(0o755)
    past = time.time() - 86400
    os.utime(p, (past, past))
    rec = itray_record(tmp_path)
    rec.parent.mkdir(parents=True, exist_ok=True)
    rec.write_text("%s %s\n" % (tag, hashlib.sha256(content).hexdigest()))
    return p


def intercom_tray_env(tmp_path):
    """The intercom tray seams of a test (the fixture pin, the binary, its record)."""
    return {"STRIH_INTERCOM_PIN_FILE": str(itray_pin(tmp_path)), "INTERCOM_TRAY_BIN": str(itray_bin(tmp_path)),
            "INTERCOM_TRAY_RELEASE_FILE": str(itray_record(tmp_path))}


def installed_home(tmp_path, *, unit_text=None, enabled=True, autostart=True, panel_cmd=None, satellite_exe=None,
                   tray=True, tray_exe=None, dcontroller_cmd=None):
    """A home + bin dir as step 16d leaves them (every unit + program from the checkout, enabled, started by
    the autostart) and a fake /proc with each unit's main process. `unit_text` replaces the panel unit;
    `satellite_exe` is where the Satellite main process's /proc/<pid>/exe points (default: the binary);
    `tray` False leaves no dantesync tray binary, `tray_exe` is where the tray's /proc/<pid>/exe points;
    `dcontroller_cmd` replaces the dcontroller window's argv (issue 1590)."""
    home = tmp_path / "home"
    unitdir = home / ".config/systemd/user"
    (unitdir / "graphical-session.target.wants").mkdir(parents=True)
    bindir = tmp_path / "usrlocalbin"
    bindir.mkdir()
    for unit in UNIT_FILES:
        (unitdir / unit).write_bytes(unit_text.encode() if unit_text and unit.startswith("bkshading")
                                     else (REPO / "systemd" / unit).read_bytes())
    if enabled:
        for unit in UNITS:
            os.symlink(unitdir / unit, unitdir / "graphical-session.target.wants" / unit)
    for prog in PROGRAMS:
        shutil.copy(SCRIPTS / prog, bindir / prog)
    sat = fake_satellite(tmp_path)
    tray_path = fake_tray(tmp_path) if tray else tray_bin(tmp_path)
    dtray_path = fake_dtray(tmp_path)  # issue 1485
    itray_path = fake_intercom_tray(tmp_path)  # issue 1542
    (home / ".config/openbox").mkdir(parents=True)
    lines = ["systemctl --user start strih-obs.service || true"]
    if autostart:
        lines += ["systemctl --user start %s || true" % u for u in UNITS]
    (home / ".config/openbox/autostart").write_text("\n".join(lines) + "\n")
    # issue 1424: the display watch's role policy step 16d writes (`operator`: the harness defines no
    # obs_box_step_applies, so no 6-hdmi role gate applies)
    (home / ".config/strih-display-watch.env").write_text("STRIH_DISPLAY_WATCH_HDMI=operator\n")
    proc = tmp_path / "proc"
    argv = {
        "strih-browser-keeper.service": ["/usr/bin/python3", str(bindir / "strih_browser_keeper.py"),
                                         "--state-file", "/run/user/1000/strih-browser-keeper.json"],
        "bkshading-panel-app.service": panel_cmd or ["/usr/bin/python3", str(bindir / "bkshading_panel_app.py")],
        # issue 1590: the dcontroller window runs the SAME installed program with its own arguments
        "dcontroller-panel-app.service": dcontroller_cmd or (["/usr/bin/python3", str(bindir / "bkshading_panel_app.py")]
                                                             + DCONTROLLER_ARGV),
        # Chromium rewrites the browser process title, so the Satellite's argv proves nothing: its exe does
        "companion-satellite.service": ["companion-satellite", "--rewritten-title"],
        "dsync-tray.service": [str(tray_path)],
        "dtray.service": [str(dtray_path)],  # issue 1485
        "intercom-tray.service": [str(itray_path)],  # issue 1542
        # issue 1424: the display watch
        "strih-display-watch.service": ["/usr/bin/python3", str(bindir / "strih_display_watch.py"),
                                        "--state-file", "/run/user/1000/strih-display-watch.json"],
    }
    for unit, words in argv.items():
        (proc / str(PIDS[unit])).mkdir(parents=True)
        (proc / str(PIDS[unit]) / "cmdline").write_bytes(b"\0".join(w.encode() for w in words) + b"\0")
    os.symlink(satellite_exe or str(sat), proc / str(PIDS["companion-satellite.service"]) / "exe")
    os.symlink(tray_exe or str(tray_path), proc / str(PIDS["dsync-tray.service"]) / "exe")
    os.symlink(str(dtray_path), proc / str(PIDS["dtray.service"]) / "exe")
    os.symlink(str(itray_path), proc / str(PIDS["intercom-tray.service"]) / "exe")
    return home, bindir


def keeper_state(rundir, age=3.0, connected=True):
    rundir.mkdir(parents=True, exist_ok=True)
    (rundir / "strih-browser-keeper.json").write_text(json.dumps({
        "version": 2, "updated_epoch_s": time.time() - age, "connected": connected, "obs_epoch": 1,
        "refreshes": 4, "sources": [{"name": "Odpocet", "reachable": True}], "last_error": None}))


def watch_state(rundir, age=3.0):
    rundir.mkdir(parents=True, exist_ok=True)
    (rundir / "strih-satellite-watch.json").write_text(json.dumps({
        "version": 1, "updated_epoch_s": time.time() - age, "boot_s": 1000.0, "since": {},
        "condition": "ok", "restarts": 0, "last_restart": None, "unit": "companion-satellite.service",
        "sustain_s": 60.0, "last_error": None,
        "observation": {"rest_ok": True, "rest_error": None, "connected": True,
                        "surfaces": ["Elgato Stream Deck XL"], "companion": "10.77.9.205:16622",
                        "companion_up": True, "companion_error": None, "deck_on_usb": True}}))


def display_state(rundir, age=2.0):
    """issue 1424: the display watch's state file as a healthy pass leaves it (strih-snv's panel on)."""
    rundir.mkdir(parents=True, exist_ok=True)
    (rundir / "strih-display-watch.json").write_text(json.dumps({
        "version": 1, "updated_epoch_s": time.time() - age, "screen": [2560, 1600],
        "outputs": [["eDP-1-2", "connected", "on", "primary", ""], ["HDMI-0", "connected", "off", "", "fixed"]],
        "fixed": ["HDMI-0"], "last_apply": None, "last_error": None, "pending": []}))


def all_states(rundir):
    keeper_state(rundir)
    watch_state(rundir)
    display_state(rundir)


def grade_env(tmp_path, bindir, rundir, euid="1000"):
    return {"STRIH_SESSION_APPS_BIN_DIR": str(bindir), "STRIH_SESSION_APPS_EUID": euid,
            "STRIH_SESSION_APPS_RUNTIME_DIR": str(rundir), "STRIH_SESSION_APPS_PROC": str(tmp_path / "proc"),
            "STRIH_SESSION_APPS_SATELLITE_BIN": str(tmp_path / "opt" / "companion-satellite" / "companion-satellite"),
            "DANTESYNC_INSTALL_TRAY_BIN": str(tray_bin(tmp_path)), "DANTESYNC_VERSION_PIN": TRAY_PIN,
            "DANTESYNC_INSTALL_TRAY_RELEASE_FILE": str(tray_record(tmp_path)),
            **dtray_env(tmp_path),  # issue 1485
            **intercom_tray_env(tmp_path),  # issue 1542
            # issue 1424: the display watch's X config row never reads the real /etc/X11 or Xorg log
            "STRIH_X_CONF_DIR": str(tmp_path / "xorg.conf.d"), "STRIH_X_XORG_LOG": str(tmp_path / "Xorg.0.log")}


def grade(tmp_path, home, bindir, rundir, **fakes):
    if (tmp_path / "bin").exists():
        shutil.rmtree(tmp_path / "bin")
    b, _log = fake_bin(tmp_path, **fakes)
    r = bash('strih_session_apps_grade_rows "%s" "%s" newlevel' % (REPO, home),
             env=grade_env(tmp_path, bindir, rundir), path_prepend=str(b))
    assert r.returncode == 0, r.stderr
    return r.stdout.splitlines()


def row(rows, item):
    """The one grader row of `item` (e.g. `browser-keeper`, `shading-app-window`)."""
    hits = [r for r in rows if r.split("|", 1)[1].startswith("(%s) " % item)]
    assert len(hits) == 1, (item, rows)
    return hits[0]
