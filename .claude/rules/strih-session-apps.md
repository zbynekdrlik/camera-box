---
paths:
  - "scripts/strih_browser_keeper.py"
  - "scripts/bkshading_panel_app.py"
  - "scripts/strih_satellite_watch.py"
  - "scripts/lib/strih-session-apps.sh"
  - "scripts/lib/strih-obs-collection.sh"
  - "systemd/strih-browser-keeper.service"
  - "systemd/bkshading-panel-app.service"
  - "systemd/dcontroller-panel-app.service"
  - "tests/python/test_dcontroller_panel_1590.py"
  - "systemd/companion-satellite.service"
  - "systemd/strih-satellite-watch.service"
  - "systemd/strih-satellite-watch.timer"
  - "tests/python/test_strih_browser_keeper_1399.py"
  - "tests/python/test_strih_browser_keeper_obs_run_1399.py"
  - "tests/python/strih_keeper_fakes_1399.py"
  - "tests/python/test_strih_session_apps_1399.py"
  - "tests/python/strih_session_apps_fakes_1399.py"
  - "tests/python/test_strih_companion_satellite_1399.py"
  - "tests/python/test_strih_satellite_watch_1399.py"
  - "tests/python/test_strih_lx_deploy_session_apps_1399.py"
  - "systemd/dsync-tray.service"
  - "scripts/lib/dantesync-install.sh"
  - "tests/python/test_dantesync_tray_1429.py"
  - "systemd/dtray.service"
  - "scripts/lib/dtray.sh"
  - "scripts/dtray-release.pin"
  - "tests/python/test_dtray_1485.py"
  - "systemd/intercom-tray.service"
  - "scripts/lib/intercom-tray.sh"
  - "tests/python/test_intercom_tray_1542.py"
---

# strih-snv session apps: the browser-source keeper, the shading panel window, Companion Satellite + its watch (issue 1399)

Owner, 4.10.2026, at the Sunday production: "tie browser sceny maju byt vzdy nacitane", "toto je
produkcny pocitac vsetko ma bezat vzdy a stale", "na strih nb ma po starte bezat shading appka",
"nevie to byt pekna pwa appka lebo tam v prehliadacoch je ta hnusna horna lista". Design comment
5977447339 (Approach 1).

The full text of this rule is in `.claude/rules-reference/strih-session-apps.md`, which is not loaded automatically: before you change this area, grep that file for the topic, or take the line number from the index, and read that section there.

## Index of the full text (line number: section)

- 10: Why the browser scenes went empty
- 19: The keeper (`scripts/strih_browser_keeper.py`, `strih-browser-keeper.service`)
  - 21: Lists the sources over obs-websocket every 5 s
  - 26: **URL -> probe target:** no scheme = http (`fohabl.lan` -> `fohabl.lan:80`), https = 443, an explicit port wins.
  - 29: **Probes are bounded.** One daemon thread per distinct `host:port`, joined against ONE deadline per pass (probe timeout 5 s + 1).
  - 36: **Debounce (`debounce()`):** a page server is DOWN only after `DOWN_AFTER` (2) failed probes in a row (~10 s); a good probe is up at once…
  - 40: The decision is the pure `decide(state, verdict, epoch)`:
  - 47: A refresh OBS refuses is pressed again.
  - 52: **The OBS run epoch** (main ROZHODNUTE 5978724027) goes up ONLY when OBS itself (re)started.
  - 88: TCP reachability is not HTTP health.
  - 91: **The WS client** is a small inlined obs-websocket 5 client in the obs_phase2 `_conn`/`_rpc` shape: Identify with `eventSubscriptions: 0`…
  - 96: **Logs:** one line per refresh, per reachability transition, and per connection change.
  - 98: **State file** `%t/strih-browser-keeper.json` (`/run/user/<uid>/`, version 2), written atomically every pass, also while OBS is down…
- 103: The panel app (`scripts/bkshading_panel_app.py`, `bkshading-panel-app.service`)
  - 105: ONE Gtk 3 window titled **"Shading"**, 1280x980, holding a WebKit2 4.1 WebView on `http://127.0.0.1:8770/` (the port is pinned to…
  - 109: **A failed load** (`load-failed`) reloads after 3 s and returns True, so no WebKit error page is shown; a cancelled load (a newer load…
  - 112: An outage is logged once, not every 3 s:
  - 116: Closing the window exits the app
  - 117: A fully covered window hides its WebView
  - 122: **It is a NORMAL window.** Never keep-above / keep-below and no special type hint: the live 4.10.2026 trial first put it `below` the…
  - 124: **WM_CLASS** comes from `GLib.set_prgname("bkshading-panel-app")`, called BEFORE `from gi.repository import Gtk`: PyGObject initialises GDK…
  - 129: The toolkit modules are arguments of `PanelWindow`, so the pytest drives the real wiring with stand-in Gtk / WebKit2 / GLib (CI has no…
  - 131: **Local smoke under Xvfb** (dev1 has python3-gi + WebKit2 4.1 + Xvfb, no wmctrl): run the app with `--url` on a closed port for 8 s (ONE…
- 138: The dcontroller window (`dcontroller-panel-app.service`, issue 1590)
  - 145: The SAME program, generalized, never a copy:
  - 153: **The unit** is the shading unit's shape (DISPLAY=:0, Restart=always, RestartSec=3, StartLimitIntervalSec=0, journal…
  - 159: The URL is the one public name
  - 164: **Strih role only:** it is in `STRIH_SESSION_APP_UNITS` right after the shading window, never in `OBS_BOX_STREAM_SESSION_APP_UNITS`.
  - 169: **One program, two units:** step 16d installs `bkshading_panel_app.py` once; a program written in this run counts as written for every unit…
  - 172: **Verify:** the `(dcontroller-app)` unit row (the python branch: argv1 = the installed program, started after the files) and a…
  - 176: Navigation is NOT confined
  - 180: **No CPU placement** (the shading panel's pattern): the window is not in `STRIH_HOUSEKEEPING_UNITS` (`strih-housekeeping.sh`).
  - 183: **The kiosk panel** gets a `dcontroller` launcher (`systemctl --user start dcontroller-panel-app.service`, icon `computer`) right after…
  - 185: Tests: `tests/python/test_dcontroller_panel_1590.py` (the app's `main()` run against stand-in gi modules: the title, the program name set…
  - 188: **Live steps (supervisor):** the next strih-snv genlock deploy (setup-strih step 16d) logs `installed dcontroller-panel-app.service ...…
- 198: Companion Satellite (`companion-satellite.service`) + its watch (`strih-satellite-watch.timer`)
  - 205: **Before:** a bare kiosk autostart line, `... companion-satellite >/dev/null 2>&1 &`.
  - 207: **The unit:** `DISPLAY=:0`, `Restart=always`, `RestartSec=3`, `StartLimitIntervalSec=0`, `TimeoutStopSec=10` (a hung Electron app that…
  - 213: The bare launch line and its helper are gone.
  - 216: **The stopgap takeover:** the main's live stopgap is a user unit under the SAME name (`DISPLAY=:0`, `Restart=always`, enabled).
  - 221: A Satellite started OUTSIDE the unit is a fault this code does not grade.
  - 228: The watch (`scripts/strih_satellite_watch.py`, a 30 s timer)
    - 230: **One pass per run.** `strih-satellite-watch.timer` (`OnActiveSec=5s`, `OnUnitActiveSec=30s`, `AccuracySec=1s`: OnUnitActiveSec alone never…
    - 233: **A pass reads:** - the Satellite REST (127.0.0.1:9999; v3.4.0 source `satellite/src/rest.ts`): `/api/status` `connected`, `/api/surfaces`…
    - 246: The pure `decide(since, obs, now)`
    - 253: Back-off (review round 1):
    - 259: **The window clock:** `now` (the boot clock) is read BEFORE the slow REST/TCP reads, so a slow read never shortens or stretches a window.
    - 263: **The restart** is `systemctl --user --no-block try-restart companion-satellite.service`. try-restart never starts a stopped unit (a…
    - 268: **State file** `%t/strih-satellite-watch.json` (version 1, atomic write): `since` on the boot clock (`CLOCK_BOOTTIME`, so no wall-clock…
    - 276: The grader's process facts
    - 278: **Logs:** one line when the condition changes (rest-silent / companion-down / fault:<ids> / ok) and one per restart.
    - 283: **THE HONEST LIMIT:** the 4.10.2026 fault had NO REST signature (`connected=true`, the XL listed, while the deck did not respond).
- 287: The stream role's headphone monitor (`strih-stream-monitor.service`, issue 1436)
- 296: The dantesync tray (`dsync-tray.service`, issue 1429)
  - 302: The program is a release binary, not a repo script
  - 308: **The install** is `dantesync_install_tray` (`scripts/lib/dantesync-install.sh`), called by step 16d inside the per-entry loop: - the pin…
  - 327: **The runtime packages** `libgtk-3-0t64 libayatana-appindicator3-1 libxdo3` joined `STRIH_SESSION_APP_PACKAGES` (the same install line; the…
  - 329: **The unit:** `DISPLAY=:0`, `Restart=always`, `RestartSec=5`, `StartLimitIntervalSec=0`, `TimeoutStopSec=10`, journal output…
  - 334: The grader row `(dsync-tray)`:
  - 345: **Known gap:** `dantesync-fleet-upgrade.sh` does not refresh the Linux tray (its Windows arm does, issue 1372).
  - 348: **Tests:** `tests/python/test_dantesync_tray_1429.py`.
  - 352: **Live steps (supervisor):** roll the fleet dantesync to 1.18.0 (`dantesync-fleet-upgrade.sh`, canaried) and bump `DANTESYNC_VERSION_PIN`…
- 359: dstack's tray (`dtray.service`, issue 1485)
  - 366: ONE pin, `scripts/dtray-release.pin`:
  - 371: **The install** (`dtray_install HOME`, `scripts/lib/dtray.sh`, step 16d inside the per-entry loop): a binary already on the pin's sha256 is…
  - 379: **The expected devices** (`dtray_devices_apply`, same step): `/etc/dstack/devices/<name>.device`, empty 0644 (dtray reads only the name)…
  - 387: **The unit:** foreground `/usr/local/bin/dtray`, no args, `DISPLAY=:0`, `PartOf=` + `After=graphical-session.target`…
  - 394: **The runtime packages** libgtk-3-0t64 (libgtk-3-0 on 24.04) + libayatana-appindicator3-1 were already in `STRIH_SESSION_APP_PACKAGES` (the…
  - 396: **Verify:** the `(dtray)` unit row is the binary branch (unit byte-identical, enabled, autostart line, active, `/proc/<MainPID>/exe` = the…
  - 412: **Tests:** `tests/python/test_dtray_1485.py` (a file:// release the real curl reads, a fake dtray that prints a `--print` fixture, the…
  - 416: **Live steps (supervisor):** the next setup-strih (genlock deploy) on each Linux workstation logs `installed dtray v0.6.19` and on…
- 422: The intercom tray (`intercom-tray.service`, issue 1542)
  - 430: **The program** is the 7th member `intercom-tray` of the PINNED hub bundle (`scripts/intercom-release.pin`, v1.9.26 is the first with it).
  - 436: **The install** (`intercom_tray_install ROOT`, `scripts/lib/intercom-tray.sh`, step 16d inside the per-entry loop): the bundle through…
  - 443: **The unit** is the dtray shape: foreground, no args, `DISPLAY=:0`, `PartOf=` + `After=graphical-session.target`…
  - 447: **Verify:** the `(intercom-tray)` unit row is the binary branch (unit byte-identical, enabled, autostart line, active…
  - 453: **Tests:** `tests/python/test_intercom_tray_1542.py` (a local bundle tarball proved against a fixture pin through…
  - 457: **Live steps (supervisor):** strih-pp first (strih-snv after the 19.11.2026 SNV event): setup-strih step 13 (the v1.9.26 hub; the hub…
- 465: Start path: the kiosk autostart, not default.target
- 488: Provisioning + grading (`scripts/lib/strih-session-apps.sh`)
  - 490: **setup-strih step 16d** (lettered, TOTAL_STEPS stays 17) = `strih_session_apps_install`: - packages `python3-gi gir1.2-webkit2-4.1…
  - 513: **verify-strih items 37-40** = `strih_session_apps_grade_report` (one PASS/FAIL row each; the report FAILs unless all…
  - 542: Adding an entry to `STRIH_SESSION_APP_UNITS` moves these pins
  - 551: Test seams: `STRIH_SESSION_APPS_BIN_DIR`, `_RUNTIME_DIR`, `_EUID`, `_PYTHON`, `_WMCTRL`, `_PROC`, `_SATELLITE_BIN`; the fakes live in…
- 559: verify-strih line budget: the item-28 split
- 568: The genlock deploy starts them; setup-strih stays enable-only
- 587: The display watch (`strih-display-watch.service`, issue 1424)
- 596: Live steps (supervisor, after integration)
  - 598: The next strih-snv genlock deploy (`deploy-genlock-fleet.sh --run-id <id> --boxes strih-snv`) runs setup-strih: step 16d logs the stopgap…
  - 602: `journalctl --user -u strih-browser-keeper -n 30`: `connected to obs-websocket 127.0.0.1:4455: a new OBS run (process <boot>:<ticks>, N…
  - 605: The deploy's acceptance step (verify-strih) PASSes items 37 + 38; the window row names the WM_CLASS and the keeper row ends `OBS run…
  - 608: Keeper restart, same OBS: `systemctl --user restart strih-browser-keeper` -> `resumed from ...` and `the same OBS run as before (OBS run…
  - 611: Acceptance: restart strih OBS while presenter.lan is up -> `a new OBS run ... -> OBS run epoch 2` and every browser scene renders again…
  - 615: Companion Satellite + its watch (design 5979157737)
- 643: Router entry (moved from CLAUDE.md, issue 1552)
  - 645: strih-snv session apps (issue 1399: `strih-browser-keeper.service` refreshes each OBS browser source once per OBS RUN (a real OBS restart…

<!-- rules-split d7a39eb7 c4bfa3bc 0870838f 1fcdd0af 7dd884c6 652806e7 b5f9c74f 29e6fa0f c10ccd6d c00e6f7c 87c8d39a d419904f 5fa167aa ff9b7026 265cec1a -->

## Newest sections, in full

## Live steps (supervisor, after integration)

1. The next strih-snv genlock deploy (`deploy-genlock-fleet.sh --run-id <id> --boxes strih-snv`) runs
   setup-strih: step 16d logs the stopgap links + copy removed, every entry enabled, and `try-restart
   ... bkshading-panel-app.service ...`. Its start step then starts strih-obs and every app; no WARNING
   line from `[strih-snv start]`. No manual start.
2. `journalctl --user -u strih-browser-keeper -n 30`: `connected to obs-websocket 127.0.0.1:4455: a new
   OBS run (process <boot>:<ticks>, N frames) -> OBS run epoch 1`, the process NOT `None`, then one
   `refreshed browser source ...` line per browser source.
3. The deploy's acceptance step (verify-strih) PASSes items 37 + 38; the window row names the WM_CLASS
   and the keeper row ends `OBS run identified by the obs process start time`.
   Read the first live `wmctrl -lx` line once.
4. Keeper restart, same OBS: `systemctl --user restart strih-browser-keeper` -> `resumed from ...` and
   `the same OBS run as before (OBS run epoch 1) -- no refresh round`, and no `refreshed` line (no
   blink on air).
5. Acceptance: restart strih OBS while presenter.lan is up -> `a new OBS run ... -> OBS run epoch 2`
   and every browser scene renders again without a hand refresh; stop the presenter page server for
   > 10 s, start it again -> its sources refresh once; Alt+Tab reaches the "Shading" window.

### Companion Satellite + its watch (design 5979157737)

6. The deploy's step 16d logs `removed the 4.10.2026 stopgap link
   ~/.config/systemd/user/default.target.wants/companion-satellite.service` (only if the stopgap was
   enabled that way), `installed companion-satellite.service ... unit written`, and a `try-restart` naming
   `companion-satellite.service strih-satellite-watch.timer`. The start step logs no WARNING.
7. Read back on strih-snv (as newlevel, `XDG_RUNTIME_DIR=/run/user/$(id -u)`):
   - `diff ~/.config/systemd/user/companion-satellite.service <checkout>/systemd/companion-satellite.service`
     is empty, and `ls ~/.config/systemd/user/default.target.wants/` has no companion-satellite link;
   - `systemctl --user show -p MainPID,ExecMainStartTimestamp,NRestarts companion-satellite.service`:
     the start is after the unit file's mtime, `NRestarts` is not climbing (a climbing count = a stray
     instance holds the singleton lock), and `readlink /proc/<MainPID>/exe` =
     `/opt/companion-satellite/companion-satellite`;
   - the main processes of that binary are exactly one, the unit's MainPID: every process whose
     `/proc/<pid>/exe` is the binary and whose cmdline has no `--type=` argument (the Chromium child
     processes carry one); read the first live `tr '\0' ' ' < /proc/<MainPID>/cmdline` once too;
   - `curl -s 127.0.0.1:9999/api/status` reads `"connected":true`, and `/api/surfaces` lists the XL;
   - `journalctl --user -u companion-satellite -n 20` now shows the Satellite's own output;
   - `systemctl --user list-timers strih-satellite-watch.timer` shows a next run within 30 s;
     `journalctl --user -u strih-satellite-watch -n 5` shows ONE `watching companion-satellite.service:
     Satellite connected to Companion 10.77.9.25:16622, 1 surface(s) (...)` line and no
     Starting/Finished lines.
8. verify-strih PASSes items 39 + 40: `(companion-satellite)`, `(satellite-watch)`,
   `(satellite-watch-pass) last pass N s ago: ...; 0 restart(s)`, and `(companion) ... ok-connected`.
9. No live fault drill: both fault classes need a Satellite that is broken while it runs; the logic is
   pinned by the pytest tables. A wrong port in the Satellite's config reads as `companion-down` (the
   watch probes the target the Satellite itself uses), so it never restarts, by design.

## Router entry (moved from CLAUDE.md, issue 1552)

- strih-snv session apps (issue 1399: `strih-browser-keeper.service` refreshes each OBS browser source once per OBS RUN (a real OBS restart only: the local obs process start time + GetStats frames vs the identity stored in its /run state file, so a keeper restart or a WS reconnect refreshes nothing) as soon as its page server answers and again after the server comes back, never a working page, pure `decide` + `debounce` (down only after 2 failed probes, an unfinished probe is no information) + a refused refresh pressed again + a state file; `bkshading-panel-app.service` = the bkshading panel in a NORMAL WebKitGTK window titled "Shading", reload 3 s after a failed load or a web-process crash, an outage logged once; both started by the kiosk openbox autostart, installed by setup-strih step 16d (write-if-changed + try-restart of a running changed unit, never a start) and started after strih-obs by the strih-snv genlock deploy's start step, graded by verify-strih items 37-40 including the RUNNING process vs the installed files and the window's WM_CLASS; the item-28 collection reads moved to `scripts/lib/strih-obs-collection.sh`; design 5979157737: `companion-satellite.service` = the Stream Deck XL agent (the /opt binary step 16 installs) as a session app, Restart=always + journal output, the bare autostart launch gone, the live stopgap taken over under the same unit name, plus `strih-satellite-watch.timer` every 30 s whose pure `decide` restarts it after 60 s of not-connected-while-the-Companion-port-answers or no-surface-while-the-deck-is-on-USB (sysfs 0fd9:008f), never while Companion is down, backing off after 3 restarts that cured nothing, the Companion port probed only while not connected, the Satellite main process graded by /proc/<pid>/exe; honest limit: a hang with no REST signature; issue 1429: `dsync-tray.service` = the pinned dantesync release's Linux tray icon as the fifth session app on EVERY Linux workstation (stream role too), installed by `dantesync_install_tray` (sha256-verified before install, follows the pin, a `v<pin> <sha256>` release record so verify FAILs a tray behind the pin with no network read, a pin below 1.18.0 = WARN + a verify NOTE), `ConditionFileIsExecutable` so a missing binary never restart-loops; issue 1485: `dtray.service` = dstack's shared tray from `scripts/dtray-release.pin` (pin + .sha256 proved, no fallback, a release record) on every Linux workstation, the `/etc/dstack/devices` markers from STRIH_DANTE_DEVICES (ours recorded), a bounded start limit, the `(dtray-devices)` row over `dtray --print` NOTE until the intercom + obs pins' dstack reach v0.6.13; issue 1542: `intercom-tray.service` on the STRIH role only = the pinned intercom hub bundle's tray (its optional 7th member, sibling + rename, a release record, graded against the bundle member) whose menu opens the cutters' level page 127.0.0.1:8791; issue 1590: `dcontroller-panel-app.service` = the SAME panel program generalized with `--title` / `--prgname` / `--url`, the dcontroller web UI https://dcontroller.newlevel.media/ in its own window on the strih role, both windows graded from one wmctrl read, a changed shared program restarts both) → `.claude/rules/strih-session-apps.md` (auto-loads on its `paths:`)
