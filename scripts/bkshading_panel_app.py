#!/usr/bin/env python3
"""bkshading-panel-app (issue 1399): the shading panel as an app window on strih-snv.

WHY (owner, 4.10.2026: "na strih nb ma po starte bezat shading appka" and "nevie to byt pekna pwa
appka lebo tam v prehliadacoch je ta hnusna horna lista, a stale tak vyskakuju nejake blbosti"): the
bkshading service (:8770) ran, but nothing showed its panel, and a browser window brings an address
bar, translation popups and privacy tabs.

WHAT (design comment 5977447339): ONE Gtk 3 window titled "Shading" holding a WebKit2 4.1 WebView
on http://127.0.0.1:8770/ -- no browser chrome, no context menu, no developer extras, no new windows
(the `create` signal returns None, scripts cannot open windows). A failed load or a crashed web
process reloads the panel after RETRY_DELAY_S (a failed load shows no WebKit error page).
systemd/bkshading-panel-app.service supervises it (Restart=always, DISPLAY=:0); the kiosk openbox
autostart starts it at every login.

It is a NORMAL window -- never keep-above / keep-below and no special type hint -- so openbox's
Alt+Tab reaches it (the live 4.10. mistake: a `below` window Alt+Tab could not bring up). The
WM_CLASS comes from GLib.set_prgname (Gtk.Window.set_wmclass is deprecated).

A panel nobody can see keeps the shading service's NDI preview receivers on (shading v0.2.14, shading#19:
the service connects them only while a VISIBLE panel calls it), and WebKitGTK reports a window under OBS
as visible. So the window watches its X visibility: FULLY obscured hides the WebView (the page turns
`hidden` at once and stops asking), unobscured / partially obscured shows it again.

Issue 1590 (owner 11.12.2026: "tak pridas dcontroler ze na strih bude otvoreny po starte okno?"): the
SAME program opens any local web UI as such a window. `--title` is the window title, `--prgname` the
program name GDK takes WM_CLASS from (and every log line's prefix), `--url` the page; the defaults are the
shading panel's, so bkshading-panel-app.service passes no argument. systemd/dcontroller-panel-app.service
runs it as `--title Dcontroller --prgname dcontroller-panel-app --url https://dcontroller.newlevel.media/`.

The toolkit modules are passed into PanelWindow, so tests/python/test_strih_session_apps_1399.py and
tests/python/test_dcontroller_panel_1590.py drive the real wiring with stand-in Gtk / WebKit2 / GLib
objects (no display in CI).
"""
import argparse
import os
import re
import sys

PANEL_URL = "http://127.0.0.1:8770/"
WINDOW_TITLE = "Shading"
DEFAULT_SIZE = (1280, 980)
RETRY_DELAY_S = 3
PRGNAME = "bkshading-panel-app"
# A program name is one word: GDK turns it into the X WM_CLASS that verify-strih's window rows match.
_PRGNAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")


def _log(msg):
    print(msg, flush=True)


def is_cancelled_load(error, WebKit2):
    """True for a load that was cancelled because another load started (the retry itself, or the
    page navigating): no error page is shown for it and retrying it would only loop."""
    try:
        return bool(error.matches(WebKit2.NetworkError.quark(), WebKit2.NetworkError.CANCELLED))
    except AttributeError:
        return False


class PanelWindow:
    """The panel window + its reload policy. Gtk / WebKit2 / GLib are the gi.repository modules in
    production; tests pass stand-ins with the same calls."""

    def __init__(self, Gtk, WebKit2, GLib, url=PANEL_URL, log=_log, Gdk=None, title=WINDOW_TITLE,
                 name=PRGNAME):
        self._gtk = Gtk
        self._webkit = WebKit2
        self._glib = GLib
        self._gdk = Gdk
        self.obscured = False
        self.url = url
        self.name = name
        self._log = log
        self.retry_pending = False
        # The outage log state: failures since the last good load, the reason last logged, and
        # whether the load in progress failed (a FINISHED follows a failed load too).
        self.failures = 0
        self._logged_reason = None
        self._load_failed = False

        win = Gtk.Window(title=title)
        win.set_default_size(*DEFAULT_SIZE)   # the size a person gets who makes it smaller
        win.maximize()   # issue 1760
        win.connect("destroy", self._on_destroy)

        view = WebKit2.WebView()
        settings = view.get_settings()
        settings.set_javascript_can_open_windows_automatically(False)
        settings.set_enable_developer_extras(False)
        view.connect("context-menu", self._on_context_menu)
        view.connect("create", self._on_create)
        view.connect("load-changed", self._on_load_changed)
        view.connect("load-failed", self._on_load_failed)
        view.connect("web-process-terminated", self._on_web_process_terminated)
        win.add(view)
        if Gdk is not None:
            win.add_events(Gdk.EventMask.VISIBILITY_NOTIFY_MASK)
            win.connect("visibility-notify-event", self._on_visibility)
        self.window = win
        self.view = view

    def start(self):
        self.window.show_all()
        self._log("%s: loading %s" % (self.name, self.url))
        self.view.load_uri(self.url)

    def _schedule_retry(self, why):
        """One pending reload at a time: a burst of failures never stacks reloads. An outage is logged
        once (and again when its reason changes), never on every reload."""
        self.failures += 1
        if why != self._logged_reason:
            self._logged_reason = why
            self._log("%s: %s -- reloading %s every %d s until it loads" % (
                self.name, why, self.url, RETRY_DELAY_S))
        if self.retry_pending:
            return
        self.retry_pending = True
        self._glib.timeout_add_seconds(RETRY_DELAY_S, self._retry)

    def _on_visibility(self, _win, event):
        """Hide the WebView while the window is fully covered (OBS on top), show it otherwise. One log
        line per change, never per event."""
        obscured = event.state == self._gdk.VisibilityState.FULLY_OBSCURED
        if obscured != self.obscured:
            self.obscured = obscured
            if obscured:
                self.view.hide()
                self._log("%s: window fully covered -- panel hidden (the page turns hidden)" % self.name)
            else:
                self.view.show()
                self._log("%s: window visible again -- panel shown" % self.name)
        return False  # let GTK handle the event too

    def _on_load_changed(self, _view, event):
        if event == self._webkit.LoadEvent.STARTED:
            self._load_failed = False
        elif event == self._webkit.LoadEvent.FINISHED and not self._load_failed and self.failures:
            self._log("%s: loaded %s after %d failed attempt(s)" % (self.name, self.url, self.failures))
            self.failures = 0
            self._logged_reason = None

    def _retry(self):
        self.retry_pending = False
        self.view.load_uri(self.url)
        return False  # a one-shot GLib timeout

    def _on_destroy(self, *_args):
        # The operator closed the window: exit; the unit's Restart=always brings it back.
        self._log("%s: window closed -- exiting (the unit restarts it)" % self.name)
        self._gtk.main_quit()

    def _on_context_menu(self, *_args):
        return True  # handled: no context menu

    def _on_create(self, *_args):
        return None  # no new web view, so no new window

    def _on_load_failed(self, _view, _event, uri, error):
        if is_cancelled_load(error, self._webkit):
            return True
        self._load_failed = True
        message = getattr(error, "message", None) or str(error)
        self._schedule_retry("load of %s failed (%s)" % (uri, message))
        return True  # handled: no WebKit error page

    def _on_web_process_terminated(self, _view, reason):
        self._schedule_retry("web process terminated (%s)" % (reason,))


def _nonempty(value):
    if not value.strip():
        raise argparse.ArgumentTypeError("must not be empty")
    return value


def _prgname(value):
    if not _PRGNAME_RE.fullmatch(value):
        raise argparse.ArgumentTypeError("%r is not one word of letters, digits, '.', '_' or '-'" % value)
    return value


def parse_args(argv=None):
    """The window's title, program name (its WM_CLASS + log prefix) and page; the defaults are the
    shading panel's. An empty or unusable value exits 2 (argparse)."""
    ap = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    ap.add_argument("--title", type=_nonempty, default=WINDOW_TITLE, help="window title (default %(default)s)")
    ap.add_argument("--prgname", type=_prgname, default=PRGNAME,
                    help="program name = WM_CLASS + log prefix (default %(default)s)")
    ap.add_argument("--url", type=_nonempty, default=PANEL_URL, help="the page (default %(default)s)")
    return ap.parse_args(argv)


def main(argv=None):
    a = parse_args(argv)
    import gi
    gi.require_version("Gtk", "3.0")
    gi.require_version("Gdk", "3.0")
    gi.require_version("WebKit2", "4.1")
    from gi.repository import GLib

    # Before Gdk / Gtk are imported: PyGObject initialises GDK on the Gdk import (gi/overrides/Gdk.py),
    # and GDK takes the WM_CLASS class from the program name it sees then.
    GLib.set_prgname(a.prgname)
    GLib.set_application_name(a.title)
    from gi.repository import Gdk, Gtk, WebKit2

    ok, _rest = Gtk.init_check(sys.argv)
    if not ok:
        _log("%s: no X display (DISPLAY=%r) -- exiting, the unit retries" % (
            a.prgname, os.environ.get("DISPLAY")))
        return 1
    PanelWindow(Gtk, WebKit2, GLib, url=a.url, title=a.title, name=a.prgname, Gdk=Gdk).start()
    Gtk.main()
    return 0


if __name__ == "__main__":
    sys.exit(main())
