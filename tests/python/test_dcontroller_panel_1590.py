"""Issue 1590 -- strih-snv opens the dcontroller web UI in its own window after start, like the Shading panel.

Owner 11.12.2026 ("tak pridas dcontroler ze na strih bude otvoreny po starte okno?"), ROZHODNUTE on the
ticket: the strih box opens https://dcontroller.newlevel.media/ in its own window, the same way as the
Shading panel (issue 1399), no login (the venue-LAN bypass, airuleset#1475, not this repo's work).

What this pins (the design comment on the ticket):
  * scripts/bkshading_panel_app.py is GENERALIZED, never copied: `--title`, `--prgname` and `--url` set
    the window title, the program name GDK takes WM_CLASS from (set BEFORE the Gtk import) and the page;
    the log prefix follows the program name; the shading defaults are unchanged;
  * systemd/dcontroller-panel-app.service runs that program with the dcontroller arguments and is the
    shading unit's shape otherwise;
  * the strih session-app framework carries it (the list right after the shading window, the same
    installed program, the kiosk autostart line, a changed shared program restarts BOTH windows, the
    verify unit row + a `(dcontroller-app-window)` row), on the strih role only;
  * the kiosk panel gets a `dcontroller` launcher where the unit is installed.

Tier-0: bash + pytest only, stand-in Gtk / WebKit2 / GLib / Gdk (no display, no gi in CI).
"""
import importlib.util
import os
import shlex
import shutil
import subprocess
import sys
import types
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import strih_session_apps_fakes_1399 as F  # noqa: E402

REPO = F.REPO
SCRIPTS = F.SCRIPTS
PANEL_APP = SCRIPTS / "bkshading_panel_app.py"
UNIT = "dcontroller-panel-app.service"
UNIT_FILE = REPO / "systemd" / UNIT
SHADING_UNIT_FILE = REPO / "systemd" / "bkshading-panel-app.service"
URL = "https://dcontroller.newlevel.media/"
CLASS = F.DCONTROLLER_CLASS
FACTS = SCRIPTS / "lib" / "strih-box-facts.sh"
PROVISION = SCRIPTS / "lib" / "strih-provision.sh"
FLEET = SCRIPTS / "deploy-genlock-fleet.sh"
ROLE_LIB = SCRIPTS / "lib" / "obs-box-role.sh"


def _load_panel():
    spec = importlib.util.spec_from_file_location("bkshading_panel_app_1590", PANEL_APP)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _unit(path):
    return {line.split("=", 1)[0]: line.split("=", 1)[1]
            for line in path.read_text().splitlines() if "=" in line and not line.startswith("#")}


def _unit_argv():
    """The panel program's arguments the dcontroller unit passes (after `python3 <program>`)."""
    return shlex.split(_unit(UNIT_FILE)["ExecStart"])[2:]


# --- stand-in toolkit (records every call; the panel app takes its modules as arguments) -----------------

class _Rec:
    def __init__(self, kind, **kw):
        self.kind, self.calls, self.handlers, self.kw = kind, [], {}, kw

    def connect(self, signal, handler):
        self.handlers[signal] = handler

    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)

        def call(*args):
            self.calls.append((name, args))
            return self.kw.get(name)
        return call


class _Err:
    def __init__(self, code=1, message="Could not connect"):
        self.code, self.message = code, message

    def matches(self, domain, code):
        return domain == 331 and code == self.code


class _Toolkit:
    """Gtk / WebKit2 / GLib / Gdk stand-ins; `order` records the gi.repository attribute reads and the
    GLib program-name calls in the order they happen."""

    def __init__(self, init_ok=True):
        self.windows, self.views, self.timeouts, self.order, self.mainloops = [], [], [], [], 0
        tk = self

        class Gtk:
            @staticmethod
            def Window(title=None):
                w = _Rec("window")
                w.title = title
                tk.windows.append(w)
                return w

            @staticmethod
            def init_check(argv):
                return (init_ok, argv)

            @staticmethod
            def main():
                tk.mainloops += 1

            @staticmethod
            def main_quit():
                pass

        class _NetErr:
            CANCELLED = 302

            @staticmethod
            def quark():
                return 331

        class _LoadEvent:
            STARTED, REDIRECTED, COMMITTED, FINISHED = 0, 1, 2, 3

        class WebKit2:
            NetworkError = _NetErr
            LoadEvent = _LoadEvent

            @staticmethod
            def WebView():
                settings = _Rec("settings")
                v = _Rec("view", get_settings=settings)
                v.settings = settings
                tk.views.append(v)
                return v

        class GLib:
            @staticmethod
            def timeout_add_seconds(secs, fn):
                tk.timeouts.append((secs, fn))
                return len(tk.timeouts)

            @staticmethod
            def set_prgname(name):
                tk.order.append(("set_prgname", name))

            @staticmethod
            def set_application_name(name):
                tk.order.append(("set_application_name", name))

        class Gdk:
            class EventMask:
                VISIBILITY_NOTIFY_MASK = 1 << 17

            class VisibilityState:
                UNOBSCURED, PARTIAL, FULLY_OBSCURED = 0, 1, 2

        self.Gtk, self.WebKit2, self.GLib, self.Gdk = Gtk, WebKit2, GLib, Gdk


class _Repository(types.ModuleType):
    """`gi.repository`: each toolkit module read is recorded, so a test sees whether GLib.set_prgname ran
    before Gtk was imported (GDK takes WM_CLASS from the program name it sees at that import)."""

    def __init__(self, tk):
        super().__init__("gi.repository")
        self._tk = tk

    def __getattr__(self, name):
        tk = self.__dict__["_tk"]
        if name not in ("Gtk", "WebKit2", "GLib", "Gdk"):
            raise AttributeError(name)
        tk.order.append(("import", name))
        return getattr(tk, name)


def _first_toolkit_import(tk):
    """Where the first of Gdk / Gtk / WebKit2 is imported: PyGObject initialises GDK on the Gdk import
    (gi/overrides/Gdk.py), so the program name must be set before ANY of them."""
    return min(i for i, step in enumerate(tk.order) if step in (("import", "Gdk"), ("import", "Gtk"),
                                                                    ("import", "WebKit2")))


def _run_main(monkeypatch, argv, init_ok=True):
    tk = _Toolkit(init_ok=init_ok)
    gi = types.ModuleType("gi")
    gi.require_version = lambda name, version: tk.order.append(("require_version", name, version))
    repo = _Repository(tk)
    gi.repository = repo
    monkeypatch.setitem(sys.modules, "gi", gi)
    monkeypatch.setitem(sys.modules, "gi.repository", repo)
    rc = _load_panel().main(argv)
    return rc, tk


# --- the generalized panel app ----------------------------------------------------------------------------

def test_the_window_title_program_name_and_url_come_from_the_arguments(monkeypatch, capsys):
    rc, tk = _run_main(monkeypatch, ["--title", "Dcontroller", "--prgname", "dcontroller-panel-app", "--url", URL])
    assert rc == 0 and tk.mainloops == 1
    (win,) = tk.windows
    (view,) = tk.views
    assert win.title == "Dcontroller"
    assert ("load_uri", (URL,)) in view.calls
    # issue 1760: a window that starts again has the whole screen by itself, not only once a person made it so
    names = [c[0] for c in win.calls]
    assert "maximize" in names and names.index("maximize") < names.index("show_all")
    assert ("set_prgname", "dcontroller-panel-app") in tk.order
    assert ("set_application_name", "Dcontroller") in tk.order
    # GDK takes WM_CLASS from the program name it sees when it initialises: set it before any toolkit import
    assert tk.order.index(("set_prgname", "dcontroller-panel-app")) < _first_toolkit_import(tk)
    assert capsys.readouterr().out.splitlines() == ["dcontroller-panel-app: loading %s" % URL]


def test_without_arguments_it_is_still_the_shading_panel(monkeypatch, capsys):
    rc, tk = _run_main(monkeypatch, [])
    assert rc == 0
    assert tk.windows[0].title == "Shading"
    assert ("load_uri", ("http://127.0.0.1:8770/",)) in tk.views[0].calls
    assert ("set_prgname", "bkshading-panel-app") in tk.order
    assert ("set_application_name", "Shading") in tk.order
    assert tk.order.index(("set_prgname", "bkshading-panel-app")) < _first_toolkit_import(tk)
    assert capsys.readouterr().out.splitlines() == ["bkshading-panel-app: loading http://127.0.0.1:8770/"]


def test_no_display_is_logged_under_the_program_name(monkeypatch, capsys):
    rc, tk = _run_main(monkeypatch, ["--prgname", "dcontroller-panel-app"], init_ok=False)
    assert rc == 1 and tk.windows == [] and tk.mainloops == 0
    assert capsys.readouterr().out.startswith("dcontroller-panel-app: no X display")


@pytest.mark.parametrize("argv", [["--title", ""], ["--prgname", ""], ["--url", ""], ["--prgname", "two words"]])
def test_an_empty_or_unusable_argument_is_refused(argv):
    with pytest.raises(SystemExit) as e:
        _load_panel().parse_args(argv)
    assert e.value.code == 2


def test_every_log_line_follows_the_program_name():
    mod = _load_panel()
    tk = _Toolkit()
    logs = []
    app = mod.PanelWindow(tk.Gtk, tk.WebKit2, tk.GLib, url=URL, log=logs.append, Gdk=tk.Gdk,
                          title="Dcontroller", name="dcontroller-panel-app")
    view, win = tk.views[0], tk.windows[0]
    assert win.title == "Dcontroller"
    app.start()
    view.handlers["load-changed"](view, tk.WebKit2.LoadEvent.STARTED)
    view.handlers["load-failed"](view, 1, URL, _Err(1, "Connection refused"))
    view.handlers["load-changed"](view, tk.WebKit2.LoadEvent.FINISHED)
    tk.timeouts[-1][1]()
    view.handlers["load-changed"](view, tk.WebKit2.LoadEvent.STARTED)
    view.handlers["load-changed"](view, tk.WebKit2.LoadEvent.FINISHED)
    vis = win.handlers["visibility-notify-event"]
    vis(win, types.SimpleNamespace(state=tk.Gdk.VisibilityState.FULLY_OBSCURED))
    vis(win, types.SimpleNamespace(state=tk.Gdk.VisibilityState.UNOBSCURED))
    view.handlers["web-process-terminated"](view, 0)
    win.handlers["destroy"](win)
    assert len(logs) == 7, logs
    assert all(line.startswith("dcontroller-panel-app: ") for line in logs), logs
    assert not any("bkshading" in line for line in logs), logs
    assert ("hide", ()) in view.calls and ("show", ()) in view.calls, "the covered window still hides its page"


# --- the unit ---------------------------------------------------------------------------------------------

def test_the_unit_runs_the_panel_program_with_the_dcontroller_arguments():
    u = _unit(UNIT_FILE)
    assert u["ExecStart"] == ("/usr/bin/python3 /usr/local/bin/bkshading_panel_app.py --title Dcontroller "
                              "--prgname dcontroller-panel-app --url https://dcontroller.newlevel.media/")
    a = _load_panel().parse_args(_unit_argv())
    assert (a.title, a.prgname, a.url) == ("Dcontroller", "dcontroller-panel-app", URL)


def test_the_unit_is_the_shading_units_shape():
    u, s = _unit(UNIT_FILE), _unit(SHADING_UNIT_FILE)
    assert u["SyslogIdentifier"] == "dcontroller-panel-app"
    for key in ("Description", "ExecStart", "SyslogIdentifier"):
        u.pop(key)
        s.pop(key)
    # DISPLAY=:0, Restart=always, RestartSec=3, StartLimitIntervalSec=0, journal, WantedBy=graphical-session.target
    assert u == s
    assert u["Restart"] == "always" and u["StartLimitIntervalSec"] == "0" and u["Environment"] == "DISPLAY=:0"
    assert u["StandardOutput"] == u["StandardError"] == "journal"
    assert u["WantedBy"] == "graphical-session.target"


# --- the session-app framework ------------------------------------------------------------------------------

def test_it_is_a_session_app_right_after_the_shading_window_running_the_same_program():
    r = F.bash('printf "%%s\\n" "${STRIH_SESSION_APP_UNITS[@]}"; echo ---; strih_session_app_script %s; echo; '
               'strih_session_app_item %s; echo; strih_session_app_program %s' % (UNIT, UNIT, UNIT))
    assert r.returncode == 0, r.stderr
    units, tail = r.stdout.split("---\n")
    units = units.split()
    assert units.index(UNIT) == units.index("bkshading-panel-app.service") + 1
    assert tail.splitlines() == ["bkshading_panel_app.py", "dcontroller-app", "/usr/local/bin/bkshading_panel_app.py"]


def test_the_kiosk_autostart_starts_it_after_the_shading_window():
    lines = F.bash("strih_session_apps_autostart_lines").stdout.splitlines()
    assert lines.index("systemctl --user start %s || true" % UNIT) == \
        lines.index("systemctl --user start bkshading-panel-app.service || true") + 1


def test_the_window_constants_are_the_ones_the_unit_makes():
    a = _load_panel().parse_args(_unit_argv())
    r = F.bash('printf "%s|%s|%s" "$STRIH_DCONTROLLER_UNIT" "$STRIH_DCONTROLLER_WM_CLASS" '
               '"$STRIH_DCONTROLLER_WINDOW_TITLE"')
    assert r.stdout == "%s|%s.%s|%s" % (UNIT, a.prgname, a.prgname[0].upper() + a.prgname[1:], a.title)
    assert r.stdout.split("|")[1] == CLASS


@pytest.mark.parametrize("wm,present", [
    ("0x01  0 %s  strih-snv Dcontroller\n" % CLASS, True),
    ("0x01  0 %s  strih-snv Shading\n0x02  0 %s  N/A Dcontroller\n" % (F.PANEL_CLASS, CLASS), True),
    # the shading program run with only --title: the class is the shading window's
    ("0x01  0 %s  strih-snv Dcontroller\n" % F.PANEL_CLASS, False),
    ("0x01  0 %s  strih-snv Dcontroller - Cloudflare Access\n" % CLASS, False),
    ("0x01  0 firefox.Firefox  strih-snv Dcontroller\n", False),
    ("", False),
])
def test_the_window_parser_reads_the_dcontroller_window(wm, present):
    r = F.bash('strih_shading_window_present "$STRIH_DCONTROLLER_WM_CLASS" "$STRIH_DCONTROLLER_WINDOW_TITLE"',
               stdin=wm)
    assert (r.returncode == 0) == present, r.stderr


def _install(tmp_path, home, bindir):
    if (tmp_path / "bin").exists():
        shutil.rmtree(tmp_path / "bin")
    b, log = F.fake_bin(tmp_path)
    env = {"STRIH_SESSION_APPS_BIN_DIR": str(bindir), "STRIH_SESSION_APPS_EUID": "1000",
           "STRIH_SESSION_APPS_PYTHON": str(F.fake_python_ok(tmp_path))}
    env.update(F.tray_env(tmp_path))
    r = F.bash('strih_session_apps_install "%s" "%s" newlevel' % (REPO, home), env=env, path_prepend=str(b))
    assert r.returncode == 0, r.stdout + r.stderr
    return r, log.read_text()


def test_the_install_writes_its_unit_and_enables_it(tmp_path):
    home, bindir = tmp_path / "home", tmp_path / "usrlocalbin"
    r, calls = _install(tmp_path, home, bindir)
    assert (home / ".config/systemd/user" / UNIT).read_bytes() == UNIT_FILE.read_bytes()
    assert (bindir / "bkshading_panel_app.py").read_bytes() == PANEL_APP.read_bytes()
    enable = [ln for ln in calls.splitlines() if ln.startswith("systemctl --user enable ")]
    assert len(enable) == 1 and UNIT in enable[0].split()


def test_a_changed_panel_program_restarts_both_windows(tmp_path):
    # both units run the ONE installed program: new code must reach the dcontroller window too
    home, bindir = tmp_path / "home", tmp_path / "usrlocalbin"
    _install(tmp_path, home, bindir)
    (bindir / "bkshading_panel_app.py").write_text("# an older panel\n")
    r, calls = _install(tmp_path, home, bindir)
    assert "systemctl --user try-restart bkshading-panel-app.service %s\n" % UNIT in calls
    assert "installed %s -> %s (runs %s): program written, unit unchanged" % (
        UNIT, home / ".config/systemd/user" / UNIT, bindir / "bkshading_panel_app.py") in r.stdout
    assert "daemon-reload" not in calls


def test_a_changed_dcontroller_unit_restarts_only_that_window(tmp_path):
    home, bindir = tmp_path / "home", tmp_path / "usrlocalbin"
    _install(tmp_path, home, bindir)
    (home / ".config/systemd/user" / UNIT).write_text("[Service]\nExecStart=/usr/bin/firefox\n")
    r, calls = _install(tmp_path, home, bindir)
    assert "systemctl --user try-restart %s\n" % UNIT in calls
    assert "systemctl --user daemon-reload" in calls
    assert "%s + %s unchanged" % ("bkshading-panel-app.service", bindir / "bkshading_panel_app.py") in r.stdout


def _grade(tmp_path, **kw):
    home, bindir = F.installed_home(tmp_path, **{k: v for k, v in kw.items() if k == "dcontroller_cmd"})
    F.all_states(tmp_path / "run")
    fakes = {k: v for k, v in kw.items() if k != "dcontroller_cmd"}
    return F.grade(tmp_path, home, bindir, tmp_path / "run", **fakes), bindir


def test_the_grader_passes_the_running_dcontroller_window(tmp_path):
    rows, bindir = _grade(tmp_path, wmctrl=F.WIN)
    assert F.row(rows, "dcontroller-app") == (
        "OK|(dcontroller-app) %s: unit + %s match the checkout, enabled, started by the kiosk autostart, active, "
        "its process started after the files were installed" % (UNIT, bindir / "bkshading_panel_app.py"))
    assert F.row(rows, "dcontroller-app-window") == \
        'OK|(dcontroller-app-window) the panel window (%s, "Dcontroller") is open on :0' % CLASS
    assert F.row(rows, "shading-app-window").startswith("OK|(shading-app-window)")


def test_the_grader_fails_a_missing_dcontroller_window_by_name(tmp_path):
    rows, _ = _grade(tmp_path, wmctrl="0x01  0 %s  strih-snv Shading\n" % F.PANEL_CLASS)
    assert F.row(rows, "dcontroller-app-window") == (
        'FAIL|(dcontroller-app-window) no panel window (%s, "Dcontroller") on :0 -- systemctl --user restart %s; '
        'read journalctl --user -u %s' % (CLASS, UNIT, UNIT))
    assert F.row(rows, "shading-app-window").startswith("OK|(shading-app-window)")


def test_the_grader_fails_a_dcontroller_unit_running_another_program(tmp_path):
    rows, _ = _grade(tmp_path, wmctrl=F.WIN, dcontroller_cmd=["/usr/bin/firefox", "--kiosk", URL])
    assert F.row(rows, "dcontroller-app").startswith("FAIL|(dcontroller-app) %s: process:wrong-program" % UNIT)


def test_one_window_list_read_grades_both_windows(tmp_path):
    home, bindir = F.installed_home(tmp_path)
    F.all_states(tmp_path / "run")
    b, log = F.fake_bin(tmp_path, wmctrl=F.WIN)
    calls = b / "wmctrl.calls"
    F.stub(b, "wmctrl", 'echo x >> "%s"\ncat "%s"\n' % (calls, b / "wmctrl.out"))
    r = F.bash('strih_session_apps_grade_rows "%s" "%s" newlevel' % (REPO, home),
               env=F.grade_env(tmp_path, bindir, tmp_path / "run"), path_prepend=str(b))
    assert r.returncode == 0, r.stderr
    assert calls.read_text() == "x\n", "ONE X read for both window rows"


def test_a_missing_wmctrl_or_a_silent_x_fails_both_window_rows(tmp_path):
    home, bindir = F.installed_home(tmp_path)
    F.all_states(tmp_path / "run")
    b, _ = F.fake_bin(tmp_path)
    env = F.grade_env(tmp_path, bindir, tmp_path / "run")
    env["STRIH_SESSION_APPS_WMCTRL"] = "wmctrl-not-installed-1590"
    r = F.bash('strih_session_apps_grade_rows "%s" "%s" newlevel' % (REPO, home), env=env, path_prepend=str(b))
    assert "FAIL|(dcontroller-app-window) wmctrl missing" in r.stdout, r.stdout
    assert "FAIL|(shading-app-window) wmctrl missing" in r.stdout, r.stdout
    rows = F.grade(tmp_path, home, bindir, tmp_path / "run", wmctrl="")
    assert F.row(rows, "dcontroller-app-window").startswith(
        "FAIL|(dcontroller-app-window) the kiosk display :0 listed no window")


def test_the_row_count_counts_the_dcontroller_unit_and_window_rows(tmp_path):
    home, bindir = F.installed_home(tmp_path)
    F.all_states(tmp_path / "run")
    rows = F.grade(tmp_path, home, bindir, tmp_path / "run", wmctrl=F.WIN)
    n = F.bash('printf "%s" "$(strih_session_apps_row_count)"').stdout
    assert n == str(len(rows)) and [r.split("|", 1)[0] for r in rows] == ["OK"] * len(rows), rows
    # without the dcontroller unit in the list, its unit row and its window row both go
    r = F.bash('STRIH_SESSION_APP_UNITS=(strih-browser-keeper.service bkshading-panel-app.service); '
               'printf "%s" "$(strih_session_apps_row_count)"')
    assert r.stdout == "4"
    r = F.bash('STRIH_SESSION_APP_UNITS=(strih-browser-keeper.service %s); '
               'printf "%%s" "$(strih_session_apps_row_count)"' % UNIT)
    assert r.stdout == "4"


# --- strih role only ----------------------------------------------------------------------------------------

def _start_units(box):
    script = 'set -euo pipefail\n. "%s"\nstrih_lx_remote_start_cmd /tmp/stage "$1"\n' % FLEET
    r = subprocess.run(["bash", "-c", script, "harness", box], capture_output=True, text=True, cwd=REPO,
                       env={"PATH": os.environ["PATH"], "HOME": "/home/newlevel", "LC_ALL": "C.UTF-8"}, timeout=60)
    assert r.returncode == 0, r.stderr
    tail = r.stdout.split("systemctl --user start strih-obs.service", 1)[1]
    return tail.split("systemctl --user start ", 1)[1].split(" ||", 1)[0].split()


def test_the_strih_deploy_starts_it_and_the_stream_role_never_runs_it():
    for box in ("strih-snv", "strih-pp"):
        assert UNIT in _start_units(box), box
    for box in ("stream-snv", "stream-pp"):
        assert UNIT not in _start_units(box), box
    stream = [ln for ln in ROLE_LIB.read_text().splitlines() if ln.startswith("OBS_BOX_STREAM_SESSION_APP_UNITS=(")]
    assert len(stream) == 1 and UNIT not in stream[0]


# --- the kiosk panel launcher -------------------------------------------------------------------------------

def _launchers(tmp_path, units):
    home = tmp_path / "home"
    ud = home / ".config" / "systemd" / "user"
    ud.mkdir(parents=True)
    for u in units:
        (ud / u).write_text("[Service]\n")
    env = dict(os.environ)
    for key in ("SYS_UNIT_DIR", "RUSTDESK_BIN", "CHROME_BIN", "SHOT_BIN", "FILES_BIN", "DISCORD_BIN"):
        env["OBS_BOX_PANEL_" + key] = str(tmp_path / ("no-" + key.lower()))
    script = 'set -euo pipefail\n. "$1"\nstrih_box_load "$2"\n. "$3"\nobs_box_panel_launchers "$4"\n'
    r = subprocess.run(["bash", "-c", script, "h", str(FACTS), "strih-snv", str(PROVISION), str(home)],
                       capture_output=True, text=True, env=env, timeout=120)
    assert r.returncode == 0, r.stderr
    return r.stdout.splitlines()


def test_the_panel_gets_a_dcontroller_launcher_after_shading(tmp_path):
    rows = _launchers(tmp_path, ("strih-obs.service", "bkshading-panel-app.service", UNIT))
    assert [r.split("|")[0] for r in rows] == ["power", "obs", "shading", "dcontroller"]
    assert rows[-1] == "dcontroller|Dcontroller|systemctl --user start %s|computer" % UNIT


def test_no_dcontroller_unit_no_launcher(tmp_path):
    rows = _launchers(tmp_path, ("strih-obs.service", "bkshading-panel-app.service"))
    assert [r.split("|")[0] for r in rows] == ["power", "obs", "shading"]
