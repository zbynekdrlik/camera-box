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

## Why the browser scenes went empty

- obs-browser loads a browser source's page ONCE, when the source is created at OBS start, and never
  retries a failed first load.
- strih-snv booted at 04:58 UTC on 4.10.2026; the OBS log read `Could not resolve host` at 04:58:17.
  presenter.lan / fohabl.lan did not answer yet.
- So `Browser camera crew`, `Odpocet`, `CG-presenter` (presenter.lan) and `Browser Ableset`
  (`fohabl.lan`, no scheme) stayed empty until a manual `PressInputPropertiesButton refreshnocache`.

## The keeper (`scripts/strih_browser_keeper.py`, `strih-browser-keeper.service`)

- **Lists the sources over obs-websocket every 5 s** (`GetInputList`, `unversionedInputKind ==
  browser_source`, then `GetInputSettings`). Nothing is hard-coded; a source added later is picked up.
  `GetInputSettings` returns non-defaults only, so a missing `url` is obs-browser's own default
  (pinned against the vendored plugin by a test). A local-file source and a non-network URL are
  logged once and never touched.
- **URL -> probe target:** no scheme = http (`fohabl.lan` -> `fohabl.lan:80`), https = 443, an
  explicit port wins. A scheme counts only at the START of the URL (`fohabl.lan/?next=http://x` is
  http to fohabl.lan).
- **Probes are bounded.** One daemon thread per distinct `host:port`, joined against ONE deadline per
  pass (probe timeout 5 s + 1). `getaddrinfo` ignores the socket timeout, so a hung name lookup must
  not stall the loop: a probe still running at the deadline reads `None` (no information) and its
  target is not probed again until that thread ends, so at most one thread per target. Once it has
  finished, its LATE result is the target's result on the next pass (used once): with slow DNS plus a
  black-holed connect a down server must still read down eventually, or it never gets its recovered
  refresh (review round 2).
- **Debounce (`debounce()`):** a page server is DOWN only after `DOWN_AFTER` (2) failed probes in a row
  (~10 s); a good probe is up at once; an unfinished probe (`None`) changes nothing. Without it, one lost
  TCP connect or one slow DNS answer read as an outage, and the next good probe reloaded a working page
  on air (review round 1, reproduced).
- **The decision is the pure `decide(state, verdict, epoch)`:**
  - no verdict yet -> nothing;
  - down -> no refresh, remember it is down;
  - up and not yet refreshed in THIS OBS run -> refresh (`obs-run`);
  - up, refreshed this epoch, and down before -> refresh (`recovered`);
  - otherwise nothing. A working page is never refreshed periodically (a refresh blanks the source
    for a moment).
- **A refresh OBS refuses is pressed again.** The source's state is committed only after
  `PressInputPropertiesButton` succeeded; on a refusal the previous state stays, so the next pass decides
  the same refresh (obs-run OR recovered). The first draft committed "up" on a failed recovered press
  and so forgot it. The reachability log keeps its own memory (`_logged`), so a retry never repeats a
  transition line; the refusal is logged once per distinct error.
- **The OBS run epoch** (main ROZHODNUTE 5978724027) goes up ONLY when OBS itself (re)started. A
  keeper restart (a crash, setup-strih's try-restart after a code change) or a WS reconnect (a 10 s
  request timeout, a dropped socket) under the same OBS refreshes NOTHING: a refresh blanks a graphic
  on air. The first cut bumped on every (re)connect and could not tell these apart.
  - **The identity**, read on every connect: `process` = `<boot id>:<start ticks>` of the OLDEST
    local process with comm `obs` owned by the keeper's uid (`/proc/<pid>/stat` field 22, split after
    the LAST `)`; `local_obs_process_identity`), and `frames` = GetStats `renderTotalFrames`, updated
    every pass (a restart after a long run can come back with more frames than the old run had at ITS
    connect). `obs_restarted(stored, current)`: both process ids known -> new run iff they differ
    (exact); else both frame counts known -> new run iff the count went backwards; nothing stored or
    nothing comparable -> new run.
  - **The oldest, not the newest:** OBS is single-instance, so a second `obs` is a short-lived stray
    (the "already running" dialog of a desktop launch). Newest read it as a new run, a refresh round on
    air, and another one when it exited (review round 6).
  - **/proc is read as bytes.** A comm is cut at 15 bytes and can split a multi-byte character. Read as
    text it raised `UnicodeDecodeError` (a ValueError, not an OSError) on every connect, and the keeper
    crash-looped (review round 6).
  - **Persisted in the /run state file** with `obs_epoch` and per source the memory `decide` needs:
    `refreshed_epoch` + `remembered_reachable`, kept apart from the pass's verdict `reachable`. A keeper
    restarted while its verdict is still unknown (its probe history is fresh: down needs 2 failed
    probes) must not forget that the server was down, or the outage's recovered refresh is lost.
  - **The state file's `sources` are `Keeper.rows()`**: the last finished pass's rows (its verdicts)
    with the CURRENT committed memory, plus every remembered source no finished pass listed yet (a
    restored one, or one first committed in a pass that was cut short). A pass cut short
    by a lost connection may already have refreshed a source; with the last finished pass's rows the
    next keeper refreshed it a second time in the same OBS run (review round 6). A keeper restarted
    while OBS is down writes the restored memory back the same way.
  - `/run/user/<uid>` is tmpfs: after a boot nothing is stored, so OBS just started = a new run. A new
    epoch is set past every restored `refreshed_epoch`, so each source is refreshed exactly once.
  - A remote OBS (`--host` not loopback) has no process identity; the frame count decides.
    `--obs-process-name` (default `obs`) names the process. `--check-state` (verify item 37) ends with
    `OBS run identified by the obs process start time` or `... by the frame count only (no local obs
    process seen)`; on strih-snv the second one means the /proc read found no OBS of the keeper's uid.
  - Tests: `tests/python/test_strih_browser_keeper_obs_run_1399.py` runs the real loop against the real
    obs-websocket fake (`strih_keeper_fakes_1399.py`: `restart()` = new process + frames from 0 or a
    given start count + dropped socket, `drop()` = socket only), one `k.run` per keeper process over one state file.
- **TCP reachability is not HTTP health.** A page server behind a proxy that listens before its
  backend is ready serves an error page to the connect refresh, and the keeper never reloads it
  (TCP stayed up). The design chose the TCP probe; an HTTP-status probe is the next step if it bites.
- **The WS client** is a small inlined obs-websocket 5 client in the obs_phase2 `_conn`/`_rpc` shape:
  Identify with `eventSubscriptions: 0` (the event-flood lesson) and a hard deadline per request.
  It does not import obs_phase2.py, which reaches the box only with a GH_TOKEN. strih-snv's WS has no
  password; `OBS_PASSWORD` is honoured (tested against a fake server that demands auth), so a box with
  a WS password can reuse it.
- **Logs:** one line per refresh, per reachability transition, and per connection change. A quiet
  pass logs nothing. "not reachable" is logged once per outage, not every 5 s.
- **State file** `%t/strih-browser-keeper.json` (`/run/user/<uid>/`, version 2), written atomically
  every pass, also while OBS is down (`connected: false`): `obs_epoch`, `obs_identity`, `refreshes`,
  `sources[]`, `last_error`. `--check-state FILE` grades it for verify-strih: last pass within 60 s AND
  connected. An unreadable file is logged and treated as after a boot.

## The panel app (`scripts/bkshading_panel_app.py`, `bkshading-panel-app.service`)

- ONE Gtk 3 window titled **"Shading"**, 1280x980, holding a WebKit2 4.1 WebView on
  `http://127.0.0.1:8770/` (the port is pinned to `bkshading/service/src/config.rs` `default_bind` by a
  test). No browser chrome, no context menu (`context-menu` returns True), no new windows (`create`
  returns None, `javascript_can_open_windows_automatically` False), no developer extras.
- **A failed load** (`load-failed`) reloads after 3 s and returns True, so no WebKit error page is
  shown; a cancelled load (a newer load started) is not retried. A crashed web process
  (`web-process-terminated`) reloads after 3 s. One pending reload at a time.
- **An outage is logged once, not every 3 s:** one line when a failure streak starts or its reason
  changes, and `loaded ... after N failed attempt(s)` when a load finishes again (`load-changed`
  FINISHED of a load that did not fail; a FINISHED follows a failed load too). A service down all
  day would otherwise write ~29 000 journal lines.
- **Closing the window exits the app**; the unit's `Restart=always` (3 s) brings it back.
- **A fully covered window hides its WebView** (issue 1541, shading v0.2.14 / shading#19). The
  service connects the NDI preview receivers only while a visible panel calls it. WebKitGTK reports a
  window under OBS as visible, so `PanelWindow` (given `Gdk`) handles X `visibility-notify-event`:
  `FULLY_OBSCURED` hides the view (the page turns `hidden`), `UNOBSCURED` / `PARTIAL` shows it, one
  log line per change. It needs real X visibility events, which plain Xorg with no compositor sends.
- **It is a NORMAL window.** Never keep-above / keep-below and no special type hint: the live
  4.10.2026 trial first put it `below` the multiview and openbox Alt+Tab could not reach it.
- **WM_CLASS** comes from `GLib.set_prgname("bkshading-panel-app")`, called BEFORE `from
  gi.repository import Gtk`: PyGObject initialises GDK on that import and takes the class from the
  program name it sees then (`Gtk.Window.set_wmclass` is deprecated). Read live under Xvfb:
  `WM_CLASS = "bkshading-panel-app", "Bkshading-panel-app"`; with the set_prgname after the Gtk import
  the class read `Bkshading_panel_app.py`. `STRIH_PANEL_WM_CLASS` in the lib is pinned to `PRGNAME`.
- The toolkit modules are arguments of `PanelWindow`, so the pytest drives the real wiring with
  stand-in Gtk / WebKit2 / GLib (CI has no display and no gi).
- **Local smoke under Xvfb** (dev1 has python3-gi + WebKit2 4.1 + Xvfb, no wmctrl): run the app with
  `--url` on a closed port for 8 s (ONE `... reloading ... every 3 s until it loads` line, the window
  already up), then serve a page (one `GET /` 200 and `loaded ... after N failed attempt(s)`), then
  `xwininfo -root -tree | grep '"Shading"'` + `xprop WM_CLASS`. Pick an unused HIGH port
  (`127.0.0.1:47321`): port 9 (discard) is on WebKit's restricted-port list and logged no
  `load-failed` line at all in 8 s (issue 1590 smoke, 11.12.2026), so it proves nothing.

## The dcontroller window (`dcontroller-panel-app.service`, issue 1590)

Owner, 11.12.2026 ("tak pridas dcontroler ze na strih bude otvoreny po starte okno?"): the strih box opens
the dcontroller web UI (the rig's Dante / tally / JPEG XS link controller) in its own window after start,
the same way as the Shading panel, so the operator sets a tally light's number or reads a link's quality on
the box itself. Design comment 7635652354 (Approach 1).

- **The SAME program, generalized, never a copy:** `bkshading_panel_app.py` takes `--title`, `--prgname`
  and `--url`; their defaults are the shading panel's (`Shading`, `bkshading-panel-app`,
  `http://127.0.0.1:8770/`), so `bkshading-panel-app.service` passes no argument and behaves as before.
  `--prgname` is the program name GDK takes WM_CLASS from (`GLib.set_prgname` before the Gtk import) and
  the prefix of every log line; `parse_args` refuses an empty value and a program name that is not one
  word (`[A-Za-z0-9][A-Za-z0-9._-]*`). The covered-window hide, no context menu, no new windows and the
  3 s reload are the same for both windows. The hide line now reads `panel hidden (the page turns
  hidden)` for both (it named the shading previews before).
- **The unit** is the shading unit's shape (DISPLAY=:0, Restart=always, RestartSec=3,
  StartLimitIntervalSec=0, journal, `SyslogIdentifier=dcontroller-panel-app`,
  WantedBy=graphical-session.target): `ExecStart=/usr/bin/python3 /usr/local/bin/bkshading_panel_app.py
  --title Dcontroller --prgname dcontroller-panel-app --url https://dcontroller.newlevel.media/`.
  Read live under Xvfb: `WM_CLASS = "dcontroller-panel-app", "Dcontroller-panel-app"`, `WM_NAME =
  "Dcontroller"` (the lib's `STRIH_DCONTROLLER_WM_CLASS` / `_WINDOW_TITLE`, pinned to the unit's argv).
- **The URL is the one public name** (`https://dcontroller.newlevel.media/`; the server listens on
  loopback on linux-presenter, the SNV LAN has no dcontroller address). It opens with NO login only once
  airuleset#1475 adds the name to the venue-LAN bypass (`cli_venue_bypass_apps.VENUE_BYPASS_APPS`, the
  owner's choice 11.12.2026); until then the window shows the Cloudflare Access login. The app configures
  no persistent cookie store, so whether a login survives a window restart is NOT measured.
- **Strih role only:** it is in `STRIH_SESSION_APP_UNITS` right after the shading window, never in
  `OBS_BOX_STREAM_SESSION_APP_UNITS`. The kiosk autostart line, the genlock deploy's start step and the
  1361 golden follow from the list. The entry ordinals of the sections below (the "fifth" dantesync tray,
  the "seventh" dtray, the "eighth" intercom tray, the display watch's "sixth") count the strih list
  before this window; on the strih role each is one place later now.
- **One program, two units:** step 16d installs `bkshading_panel_app.py` once; a program written in this
  run counts as written for every unit that runs it, so a code change try-restarts BOTH running windows
  (the second unit finds the file already unchanged). A changed dcontroller unit file restarts only it.
- **Verify:** the `(dcontroller-app)` unit row (the python branch: argv1 = the installed program, started
  after the files) and a `(dcontroller-app-window)` row = the shading window row's words for its own class
  + title; both window rows come from ONE `wmctrl -lx` read (`strih_session_app_window_row`).
  `strih_session_apps_row_count` counts both (strih role: units + 7).
- **Navigation is NOT confined** (accepted, review round 1): there is no `decide-policy` handler, so a
  link or redirect on the page can lead the chrome-less window elsewhere; closing it is the way back
  (Restart=always reopens the URL). A confinement would have to allow the Cloudflare Access login chain
  (`newlevelchurch.cloudflareaccess.com`) and is not in the decided design.
- **No CPU placement** (the shading panel's pattern): the window is not in `STRIH_HOUSEKEEPING_UNITS`
  (`strih-housekeeping.sh`). Its page is hidden while OBS covers it; the CPU it costs visible is read
  live (below) before any placement is decided.
- **The kiosk panel** gets a `dcontroller` launcher (`systemctl --user start dcontroller-panel-app.service`,
  icon `computer`) right after `shading`, where the unit file is installed (`obs-box-panel.md`).
- Tests: `tests/python/test_dcontroller_panel_1590.py` (the app's `main()` run against stand-in gi
  modules: the title, the program name set before the Gtk import, the URL, the log prefix; the unit; the
  install / grade / autostart / deploy / launcher wiring through the shared fakes).
- **Live steps (supervisor):** the next strih-snv genlock deploy (setup-strih step 16d) logs `installed
  dcontroller-panel-app.service ... unit written` and the start step starts it; `journalctl --user -u
  dcontroller-panel-app -n 5` reads `dcontroller-panel-app: loading https://dcontroller.newlevel.media/`;
  verify-strih passes `(dcontroller-app)` + `(dcontroller-app-window)`; read the first live `wmctrl -lx`
  line once and the page (the dcontroller map, no login once airuleset#1475 is live). Read the CPU of
  the window's processes (`ps -o pid,psr,pcpu,comm` of the unit's cgroup:
  `systemctl --user show -p ControlGroup dcontroller-panel-app`) once covered by OBS and once visible,
  and `program-render-audit lagged` stays 0; a visible cost on the OBS CPUs is the case for a
  housekeeping placement (a new decision, `strih-cpu-map.md`). Then strih-pp.

## Companion Satellite (`companion-satellite.service`) + its watch (`strih-satellite-watch.timer`)

Owner, 4.10.2026: "streamdeck tam nejako crashol teraz na strih". The strih Stream Deck XL is driven
by Companion Satellite (the Electron desktop build setup-strih step 16 installs to
`/opt/companion-satellite/companion-satellite`), connected to the venue Companion 10.77.9.25:16622.
Design comment 5979157737 (Approach 1); finding + live stopgap 5979039607.

- **Before:** a bare kiosk autostart line, `... companion-satellite >/dev/null 2>&1 &`. Nothing restarted
  it and its output was discarded, so a crash left the deck dead with no log until the next login.
- **The unit:** `DISPLAY=:0`, `Restart=always`, `RestartSec=3`, `StartLimitIntervalSec=0`,
  `TimeoutStopSec=10` (a hung Electron app that ignores SIGTERM must not hold a restart 90 s), journal
  output. `ExecStart` is the /opt binary; its ONE source is `STRIH_COMPANION_SATELLITE_BIN` in the lib,
  printed by `strih_companion_satellite_bin` (pinned by a test). The Electron ELF IS that file (read from
  the pinned tarball, not a wrapper script). Its argv is NOT evidence: Chromium rewrites the browser
  process title, so the grader reads `/proc/<MainPID>/exe` instead (below).
- **The bare launch line and its helper are gone.** The autostart starts the unit like every session
  app, and verify-strih's (companion) item greps `strih_session_app_autostart_line
  "$STRIH_COMPANION_SATELLITE_UNIT"`.
- **The stopgap takeover:** the main's live stopgap is a user unit under the SAME name
  (`DISPLAY=:0`, `Restart=always`, enabled). Step 16d (any run of setup-strih with this code, by hand or
  in a deploy) overwrites the file and removes any `default.target.wants/<entry>` link (generalized from
  the panel migration to every entry). It then runs `daemon-reload` and try-restarts the running
  stopgap onto the provisioned unit.
- **A Satellite started OUTSIDE the unit is a fault this code does not grade.** The main reported that a
  second launch exits on the Electron singleton lock. So if a stray instance holds the lock (a hand
  launch, an old bare autostart line), the unit's own instance exits and `Restart=always` with
  `StartLimitIntervalSec=0` relaunches it every 3 s, forever. The watch then reads the STRAY instance's
  REST, and its try-restart cannot reach the stray process. After any hand launch, check: exactly one
  main process, and it is the unit's `MainPID` (live step 7).

### The watch (`scripts/strih_satellite_watch.py`, a 30 s timer)

- **One pass per run.** `strih-satellite-watch.timer` (`OnActiveSec=5s`, `OnUnitActiveSec=30s`,
  `AccuracySec=1s`: OnUnitActiveSec alone never fires before the service ran once, and a user timer's
  default accuracy is 1 min) runs the oneshot `strih-satellite-watch.service` (`TimeoutStartSec=20`).
- **A pass reads:**
  - the Satellite REST (127.0.0.1:9999; v3.4.0 source `satellite/src/rest.ts`): `/api/status`
    `connected`, `/api/surfaces` (an array of the open surfaces), `/api/config` (`protocol`,
    `host`, `port`: the Companion target the Satellite itself uses, so no per-box fact in a
    committed unit);
  - a TCP connect to that host:port, ONLY when the Satellite is not connected (review round 1). A live
    session already proves the port answers. A bare connect every 30 s would show up as a client
    session on the venue Companion, about 2880 a day. The probe never raises (an IDNA-invalid host is a
    `ValueError`, caught);
  - the Stream Deck on USB from sysfs `idVendor:idProduct`, which is what lsusb reads, with no
    usbutils dependency. The default is `0fd9:008f` (the strih XL); `--usb-id` adds others. Never
    match the bare Elgato vendor 0fd9: it also covers capture devices, which would read as "the deck
    is plugged in" forever and restart the Satellite every minute.
- **The pure `decide(since, obs, now)`** keeps a start time per fault:
  - `not-connected` = `connected` false while the Companion port answers;
  - `no-surfaces` = the surfaces list empty while the Stream Deck is on USB.
  A fault held 60 s (`SUSTAIN_S`) restarts the unit and every window starts over. No fault exists
  while the Companion port is down or unknown (`faults()` returns nothing), so nothing restarts while
  Companion itself is down. A silent REST, unreadable surfaces or unreadable USB are no information:
  the window starts over.
- **Back-off (review round 1):** a fault a restart cannot cure would otherwise restart the Electron app
  every 60-90 s forever on the production box. Examples: a Companion refusing the client's API version,
  or the Stream Deck plugin disabled. `effective_sustain(sustain, unhealed)` counts restarts with no
  healthy pass between them. After 3 (`BACKOFF_AFTER`), the next restart needs 120 s of fault, then
  240 s, 480 s, and 900 s (`BACKOFF_MAX_S`, the cap). An `ok` pass resets the count. The back-off is
  logged once, and the watch never gives up.
- **The window clock:** `now` (the boot clock) is read BEFORE the slow REST/TCP reads, so a slow read
  never shortens or stretches a window. More than 75 s between two passes (`MAX_PASS_GAP_S`, 2.5 timer
  periods: a stopped timer, or a suspended notebook, since `CLOCK_BOOTTIME` counts suspend) is no
  evidence the fault held in between. Every window starts over then, and the gap is logged.
- **The restart** is `systemctl --user --no-block try-restart companion-satellite.service`. try-restart
  never starts a stopped unit (a deliberately stopped Satellite stays stopped), and `--no-block` keeps a
  slow stop out of the oneshot's timeout. Each restart is logged with its fault and the held seconds. A
  pass is bounded: 3 REST reads + 1 TCP connect (3 s each) + systemctl (5 s) = 17 s, within
  `TimeoutStartSec=20`, pinned by a test.
- **State file** `%t/strih-satellite-watch.json` (version 1, atomic write): `since` on the boot clock
  (`CLOCK_BOOTTIME`, so no wall-clock step fakes a window), `condition`, `observation`, `restarts`,
  `unhealed_restarts`, `effective_sustain_s`, `last_restart`, `last_ok_epoch_s`. `--check-state` (verify
  item 40's pass row) needs a pass within 90 s (three timer periods), and names the current condition
  plus any fault in progress with its (backed-off) restart time. While a FAULT holds (`restarted` or
  `fault:*`), it FAILs when a restart newer than the last healthy pass failed (no user bus), or when the
  watch backed off: a watch that runs but cannot cure the fault is a red, never a quiet OK. Companion
  down or a silent REST is not such a fault, and an older failed restart is history (review round 2).
- **The grader's process facts** are `exe|start|cmdline`: the free-form cmdline LAST, so a `|` inside
  it never shifts the fixed fields (review round 2).
- **Logs:** one line when the condition changes (rest-silent / companion-down / fault:<ids> / ok) and
  one per restart. A quiet pass logs nothing. The oneshot service sets `SyslogLevel=notice` +
  `LogLevelMax=notice`: the user manager's every-30-s "Starting"/"Finished" lines are info and are
  dropped, while the watch's lines and any failure stay. This was checked on dev1's systemd 255 with
  `systemd-run --user -p LogLevelMax=notice`.
- **THE HONEST LIMIT:** the 4.10.2026 fault had NO REST signature (`connected=true`, the XL listed,
  while the deck did not respond). The watch catches only the classes the REST shows. A hang it cannot
  see still needs a report, and the unit's own `Restart=always` only catches a Satellite that exits.

## The stream role's headphone monitor (`strih-stream-monitor.service`, issue 1436)

A session app on the STREAM role only (`obs_box_role_apply`: keeper, monitor, tray): the headphones play
the audio of the real outgoing RTMP stream straight through ALSA (the SNV VLC design, never PipeWire). It
uses the install / unit row / autostart machinery above unchanged; its packages (`ffmpeg alsa-utils`, via
`strih_session_apps_packages`) and its three extra verify rows live in `scripts/lib/strih-stream-monitor.sh`
(`STRIH_STREAM_MONITOR_ROWS` counted by `strih_session_apps_row_count`). Everything else:
`.claude/rules/stream-headphone-monitor.md`.

## The dantesync tray (`dsync-tray.service`, issue 1429)

Owner, 14.10.2026: "dantesinc ma mat pod linuxom tiez v liste ikonuzo stavmi tak ako na windovse aby
sme videli". Design comment 6176755827 (Approach 1). The fifth entry; it runs on EVERY Linux
workstation, the stream role too (`obs_box_role_apply` keeps it next to the keeper).

- **The program is a release binary, not a repo script** (the Satellite pattern):
  `/usr/local/bin/dsync-tray` = the PINNED dantesync release's `dsync-tray-linux-amd64`
  (first in v1.18.0, dantesync issue 132). It reads the local daemon's `127.0.0.1:8898/status` and
  shows the state in the tint2 systray. `strih_session_app_script` is EMPTY for it;
  `strih_session_app_program` prints `dantesync_install_tray_bin` (`DANTESYNC_INSTALL_TRAY_BIN`, the
  ONE seam the install and the grader share).
- **The install** is `dantesync_install_tray` (`scripts/lib/dantesync-install.sh`), called by step 16d
  inside the per-entry loop:
  - the pin is `dantesync_install_pinned_version`, the ONE `DANTESYNC_VERSION_PIN`; a pin below
    `DANTESYNC_TRAY_FIRST_VERSION` (1.18.0) prints `WARN: dantesync vX ships no Linux tray ...` and
    returns 0, nothing downloaded;
  - otherwise the release `.sha256` first: an executable tray with that sha256 is KEPT (mtime
    unchanged), anything else is downloaded, its sha256 verified BEFORE install, then installed 0755 as
    a `<bin>.new.<pid>` sibling and renamed over the name (a running tray keeps its inode; GNU
    `install` alone unlinks the name and creates it 0600 first, review round 1). Unlike the daemon, the
    tray FOLLOWS the pin;
  - every install (and every kept tray) writes the release record `v<pin> <sha256>` to
    `DANTESYNC_INSTALL_TRAY_RELEASE_FILE` (`/usr/local/share/dsync-tray/release`), so verify grades a
    tray BEHIND the pin with no network read (`dantesync_install_tray_state`: `absent` / `stale:<why>` /
    `ok`);
  - a download failure, a malformed `.sha256` or a mismatch is rc 1 + a stderr line, nothing installed.
    Step 16d turns that into a WARN and provisions every other app (a GitHub outage must not stop a
    deploy that already stopped OBS); verify FAILs the row.
  - The loop compares the binary's sha256 before/after: a replaced tray is in the `try-restart` list
    (`binary written`), an unchanged one is not.
- **The runtime packages** `libgtk-3-0t64 libayatana-appindicator3-1 libxdo3` joined
  `STRIH_SESSION_APP_PACKAGES` (the same install line; the stream role gets them too).
- **The unit:** `DISPLAY=:0`, `Restart=always`, `RestartSec=5`, `StartLimitIntervalSec=0`,
  `TimeoutStopSec=10`, journal output, `WantedBy=graphical-session.target`, and
  `ConditionFileIsExecutable=/usr/local/bin/dsync-tray`: while the pin has no Linux tray the autostart /
  deploy `start` is a clean condition skip (rc 0, no `[strih-snv start]` WARNING), never a 5 s
  restart loop on a missing (or non-executable) ExecStart.
- **The grader row `(dsync-tray)`:** the binary branch (unit byte-identical, the binary = the
  pinned release by its record (`dantesync_install_tray_state`; `stale:*` FAILs `script-differs`, e.g.
  `program=stale:installed-v1.18.0-pin-v1.19.0` after a pin bump setup has not followed), enabled, the
  autostart line, active, `/proc/<MainPID>/exe` = the binary, started after the newest of unit +
  binary). A MISSING binary while the pin is below 1.18.0 is a `NOTE|` row
  (`strih_session_app_absent_note`), routed to verify-strih's `note`, but only when the unit, its
  enablement and its autostart line are in place (else it FAILs on those); it still counts toward
  `strih_session_apps_row_count`. A missing binary at a 1.18.0+ pin FAILs `script-absent` naming
  step 16d. An installed binary is graded in full whatever the pin says (a pin rolled back below
  1.18.0 with a tray left installed reads `stale` and FAILs until step 16d runs: below the first Linux
  tray the install REMOVES a leftover tray + its record, review round 2).
- **Known gap:** `dantesync-fleet-upgrade.sh` does not refresh the Linux tray (its Windows arm does,
  issue 1372). After a fleet roll, re-run setup-strih step 16d on each Linux workstation; until then the
  row FAILs `stale`.
- **Tests:** `tests/python/test_dantesync_tray_1429.py`. The shared fakes keep every run hermetic:
  `F.bash` defaults `DANTESYNC_RELEASE_BASE` to a missing `file://` tree and
  `DANTESYNC_INSTALL_TRAY_BIN` to an unwritable path; `F.tray_env` serves a fake release over
  `file://` that the REAL curl reads.
- **Live steps (supervisor):** roll the fleet dantesync to 1.18.0 (`dantesync-fleet-upgrade.sh`,
  canaried) and bump `DANTESYNC_VERSION_PIN` to 1.18.0 in `scripts/dantesync-version-gate.sh`; then
  re-run setup-strih on strih-snv / strih-pp / stream-pp (step 16d logs `installed the dantesync tray
  v1.18.0`), `systemctl --user start dsync-tray.service` (or the next kiosk login / genlock deploy),
  and `verify-strih.sh` reads `(dsync-tray) ... OK`. Before the pin bump every box reads the NOTE.
  Acceptance: the tint2 panel shows the icon and its colour follows the daemon state.

## dstack's tray (`dtray.service`, issue 1485)

camera-box decision 3.11.2026: the strih OBS's `dante_input` device and the intercom hub's Dante device
show in dstack's shared tray `dtray`. Design comment 6609295433 (Approach 1). The seventh entry, LAST on
both roles (`STRIH_SESSION_APP_UNITS`, `OBS_BOX_STREAM_SESSION_APP_UNITS`; on the strih role only the issue-1542 intercom tray follows it), so every Linux workstation runs
it. setup-strih.sh / verify-strih.sh carry no line of their own: it rides step 16d's loop and the grader.

- **ONE pin, `scripts/dtray-release.pin`:** `DTRAY_RELEASE_TAG` (v0.6.143, issue 1532: v0.6.19 refreshed every Dante record every 96 s, dstack#319), `DTRAY_RELEASE_ASSET`
  (`dtray-v0.6.143-linux-x86_64`), `DTRAY_RELEASE_SHA256` (the release's own sha256, read from
  `gh release view <tag> -R zbynekdrlik/dstack` and the downloaded asset), `DTRAY_DEVICE_FIRST_DSTACK`
  (v0.6.13: a device on an older dstack is not discoverable). A bump edits the tag, asset and sha
  together and `tests/python/test_dtray_1485.py` pins the shipped values.
- **The install** (`dtray_install HOME`, `scripts/lib/dtray.sh`, step 16d inside the per-entry loop):
  a binary already on the pin's sha256 is kept with NO network read (mtime unchanged; the pin is the
  authority, so a GitHub outage never WARNs a box already on it); else the release `.sha256` must name
  the pin's sha256, else nothing is downloaded; then download, prove against the pin, install 0755 as a
  `<bin>.new.<pid>` sibling and rename (a running tray keeps its inode). Record `<tag> <sha256>` in
  `/usr/local/share/dtray/release`. No fallback: a failure is rc 1 + stderr, step 16d WARNs once and
  provisions the rest, verify FAILs `(dtray)`. It also removes `~/.config/autostart/dtray.desktop`
  (`dtray --autostart on` writes one; the unit is the ONE start path).
- **The expected devices** (`dtray_devices_apply`, same step): `/etc/dstack/devices/<name>.device`, empty
  0644 (dtray reads only the name), for every name of the box fact `STRIH_DANTE_DEVICES` (strih-snv:
  `strih-snv-intercom`, `strih-obs`; none elsewhere). The names WE wrote are recorded in
  `/usr/local/share/dtray/devices`; a recorded name the facts no longer declare is deleted, a marker we
  did not write is never claimed or deleted. A name (from the facts or the record) that is not a plain
  device name (ASCII letters, digits, `-_.`, not starting with `.`; `dtray_name_ok`) is refused before
  any write or delete, so no marker path leaves the dir. A marker change needs no tray restart: the
  running dtray reads the dir on every 1 s tick (dstack v0.6.19 `crates/dtray/src/tray.rs`).
- **The unit:** foreground `/usr/local/bin/dtray`, no args, `DISPLAY=:0`, `PartOf=` + `After=graphical-session.target`,
  `ConditionFileIsExecutable=`, `Restart=on-failure`, `RestartSec=10`, and UNLIKE the other entries a
  start limit (`StartLimitIntervalSec=300`, `StartLimitBurst=5`): dtray exits 1 when it has no desktop,
  so a box with no session must not restart it forever. The next login's autostart start retries; a
  start within 300 s of the fifth failure is refused (start-limit-hit, no `reset-failed` in the autostart
  line), so restart it by hand then. `on-failure`, not `always`: the tray's own Exit menu item (exit 0)
  closes it until the next login, which is the operator's choice.
- **The runtime packages** libgtk-3-0t64 (libgtk-3-0 on 24.04) + libayatana-appindicator3-1 were already
  in `STRIH_SESSION_APP_PACKAGES` (the dsync tray's), installed only when missing.
- **Verify:** the `(dtray)` unit row is the binary branch (unit byte-identical, enabled, autostart line,
  active, `/proc/<MainPID>/exe` = the binary, started after the files; the binary by its record against
  the pin, `dtray_state`: `absent` / `stale:<why>` / `ok`, no network). One extra row
  `(dtray-devices)` (`dtray_devices_row`, counted by `strih_session_apps_row_count`): every declared
  marker present and no stale one of ours, then on a Dante box `timeout 15 dtray --print` (a 3.5 s
  discovery pass, no desktop needed) must list each expected device. Its lines are `<name>: <status>` or
  `<name>: expected, not running` (dtray `model.rs`), names compared case aside, trailing blanks/CR
  ignored (`dtray_print_states`). ONLY the status form `<name>: clock ...` is present; any other text
  (`status unreadable (...)`, a reworded line) is `odd` and FAILs naming it, never a false OK.
  A device reported "expected, not running" is a NOTE while the pinned intercom OR obs dstack
  (`INTERCOM_RELEASE_DSTACK_VERSION` / `OBS_RELEASE_DSTACK_VERSION`, new keys in their pins, both v0.6.10
  on 3.11.2026) is below `DTRAY_DEVICE_FIRST_DSTACK`, a FAIL once both reach it; a device dtray does not
  list at all, a failed or hung `--print`, or a missing marker FAILs. A pin bump of the intercom or obs
  release MUST update its `*_DSTACK_VERSION` key: `tests/intercom_pin_1487.rs` checks it against the
  tag's Cargo.lock (cargo's checkout), `tests/obs_pin_1487.rs` against the release commit's
  `plugins/dante-input/ffi/Cargo.lock` (HTTPS), so a stale key FAILs there.
- **Tests:** `tests/python/test_dtray_1485.py` (a file:// release the real curl reads, a fake dtray that
  prints a `--print` fixture, the shared fakes' `dtray_env`); the fakes' `HERMETIC` points every dtray
  path at `/nonexistent-1485` and declares no Dante device, so no other session-app test reaches GitHub
  or `/etc/dstack`.
- **Live steps (supervisor):** the next setup-strih (genlock deploy) on each Linux workstation logs
  `installed dtray v0.6.19` and on strih-snv `dtray expected devices in /etc/dstack/devices:
  strih-snv-intercom strih-obs, 2 marker(s) written`; the deploy start step starts it. Read
  `dtray --print` once on strih-snv (the NOTE until the hub and obs pins reach dstack v0.6.13), and the
  tint2 panel shows the icon.

## The intercom tray (`intercom-tray.service`, issue 1542)

intercom#34 (owner 19.11.2026): the cutters' headphone level sliders open from a tray icon in the bottom
bar. The intercom project ships the program (`tray/` in its repo, released with the hub); camera-box
installs and supervises it. The eighth entry, LAST, on the STRIH role only (`STRIH_SESSION_APP_UNITS`;
`OBS_BOX_STREAM_SESSION_APP_UNITS` never lists it: the stream role moves the hub aside, so there is no level
page). No line in setup-strih.sh / verify-strih.sh: it rides step 16d's loop and the grader.

- **The program** is the 7th member `intercom-tray` of the PINNED hub bundle (`scripts/intercom-release.pin`,
  v1.9.26 is the first with it). It is an OPTIONAL member (`STRIH_INTERCOM_OPTIONAL_FILES`): the hub install
  (step 13) never depends on a menu icon, so a hub pin rolled back below v1.9.26 still installs; the tray's own
  install then refuses (`has no intercom-tray`) and verify FAILs its row. Its menu opens `/snap/bin/firefox --new-window http://127.0.0.1:8791/` (the hub's
  loopback-only level page); one tray per session (its lock in `XDG_RUNTIME_DIR`, a second one exits 0); logs
  on stderr; runtime libgtk-3 + libayatana-appindicator3 (already in `STRIH_SESSION_APP_PACKAGES`).
- **The install** (`intercom_tray_install ROOT`, `scripts/lib/intercom-tray.sh`, step 16d inside the
  per-entry loop): the bundle through `strih_intercom_release_ensure` on the same tree step 13 used (a
  tarball already there on the pin = no network), the member copied 0755 as a `<bin>.new.<pid>` sibling and
  renamed over `/usr/local/bin/intercom-tray` (a running tray keeps its inode; the second ensure after
  step 13 is deliberate: it re-proves the extracted member against the tarball and the pin), kept with its mtime when
  already that member, the record `<tag> <sha256>` in `/usr/local/share/intercom-tray/release`. No
  fallback: a failure is rc 1 + stderr, step 16d WARNs once and provisions the rest, verify FAILs the row.
- **The unit** is the dtray shape: foreground, no args, `DISPLAY=:0`, `PartOf=` + `After=graphical-session.target`,
  `ConditionFileIsExecutable=`, `Restart=on-failure` (the menu's exit item exits 0 = closed until the next
  login), `RestartSec=10`, `StartLimitIntervalSec=300` + `StartLimitBurst=5` (no desktop = exit 1, never
  a restart loop).
- **Verify:** the `(intercom-tray)` unit row is the binary branch (unit byte-identical, enabled, autostart
  line, active, `/proc/<MainPID>/exe` = the binary, started after the files). `intercom_tray_state ROOT`
  (no network): `absent` / `stale:no-release-record` / `stale:installed-<tag>-pin-<tag>` /
  `stale:sha256-is-not-the-recorded-<tag>` / `stale:not-the-<tag>-bundle-member` (binary + record agree
  but the pinned bundle extracted in the tree holds another member) / `ok`. A tree with no extracted
  bundle grades by the record alone. No extra row.
- **Tests:** `tests/python/test_intercom_tray_1542.py` (a local bundle tarball proved against a fixture pin
  through `STRIH_INTERCOM_TARBALL_SRC`; the install loop runs on a scratch tree, so no release dir lands in
  the checkout). The shared fakes' `HERMETIC` points the tray's binary, record and pin at
  `/nonexistent-1542`, so every other session-app test leaves the real checkout and GitHub alone.
- **Live steps (supervisor):** strih-pp first (strih-snv after the 19.11.2026 SNV event): setup-strih step
  13 (the v1.9.26 hub; the hub try-restart follows 16i) + step 16d logs `installed intercom-tray v1.9.26 ->
  /usr/local/bin/intercom-tray`; start it (`systemctl --user start intercom-tray.service`, or the next login
  / genlock deploy). Read: `curl -s http://127.0.0.1:8790/api/version` = 1.9.26, `curl -s -H 'Host:
  127.0.0.1:8791' http://127.0.0.1:8791/api/levels` (the three sliders), `journalctl --user -u intercom-tray
  -n 20` (`intercom-tray starting`), the icon in tint2 and its menu opening Firefox on the page; verify-strih
  `(intercom-tray) ... OK`.

## Start path: the kiosk autostart, not default.target

Every entry is `WantedBy=graphical-session.target` like `strih-obs.service`, and like it STARTED by the
kiosk openbox autostart (`strih_openbox_autostart_text` calls `strih_session_apps_autostart_lines`,
after strih-obs + the bundle-state server, in `STRIH_SESSION_APP_UNITS` order: keeper, panel, the
dcontroller window (issue 1590, strih role), Satellite, watch timer, dantesync tray, display watch, dtray,
and on the strih role the intercom tray).
- openbox never reaches graphical-session.target, so the WantedBy only makes `enable` meaningful.
- A `default.target` unit would also start on a user-manager start with no X session (an ssh login,
  linger), where the panel or the Satellite tray cannot open a window. ONE login start path, the one OBS
  uses. The strih-snv genlock deploy also starts them after strih-obs, into the running session (below).
- imag's autostart is a separate renderer and is untouched.
- Every unit sets `StartLimitIntervalSec=0`: never give up.
- A unit ordered `After=strih-obs.service` must ALSO be `After=graphical-session.target` (issue 1465).
  The target orders itself after every unit it Wants unless that unit is already after it, and strih-obs
  is after the target, so `After=strih-obs.service` alone is an ordering cycle at login (systemd drops a
  job to break it). Pinned for every `systemd/` unit by `tests/python/test_strih_stream_monitor_1465.py`.
  Check a unit change with the real systemd on dev1, no box needed: copy the units into a scratch dir,
  symlink each into `<dir>/graphical-session.target.wants/`, then
  `SYSTEMD_UNIT_PATH="<dir>:" systemd-analyze --user verify <dir>/strih-obs.service` and grep for
  `ordering cycle` (it also complains about the missing /usr/local/bin programs; ignore those). Put it in a
  script file: a worktree lane's guard refuses the inline loop.

## Provisioning + grading (`scripts/lib/strih-session-apps.sh`)

- **setup-strih step 16d** (lettered, TOTAL_STEPS stays 17) = `strih_session_apps_install`:
  - packages `python3-gi gir1.2-webkit2-4.1 python3-websocket` (only the missing ones), then an
    import preflight of websocket + Gtk 3 + WebKit2 4.1 with the system python3. A failure of either
    FAILs the step before any file is written.
  - every entry's repo program into `/usr/local/bin` (0755) and every unit FILE into
    `~/.config/systemd/user` (0644), each written ONLY when its bytes or mode differ
    (`strih_session_apps_put`): an unchanged file keeps its mtime, which verify's process check compares
    against. Per entry: `strih_session_app_script` (the repo program; EMPTY for the Satellite, whose /opt
    binary step 16 installs), `strih_session_app_program` (the path the box runs),
    `strih_session_app_unit_files` (a timer brings its `.service`) and `strih_session_app_run_unit`.
    A missing /opt Satellite binary only WARNs (step 16 fails loud itself);
  - the 4.10.2026 stopgaps migrated: a unit file is overwritten under the SAME name, every entry's
    `default.target.wants` link and the panel's `~/.local/bin/bkshading-panel-app` copy are removed;
  - `systemctl --user enable` every entry (never the watch's oneshot `.service`, which has no
    `[Install]`: its timer starts it; as root through `sudo -u <user> XDG_RUNTIME_DIR=/run/user/<uid>`),
    then an explicit `daemon-reload` when a unit FILE was written, then `try-restart` the units whose
    files changed. try-restart restarts only a RUNNING unit (the stopgap panel on the first deploy, an
    older keeper/panel later) and never starts a stopped one, so this stays enable-only. In the genlock
    deploy OBS is stopped at that moment, so a keeper restart costs no extra refresh. A failed enable
    (no user bus = nothing runs) skips the reload and the restart; every failure only WARNs, with
    systemctl's own error. `NeedDaemonReload` is deliberately NOT graded: systemd keeps it manager-wide
    (the dantesync finding in `strih-linux-provisioning.md`), so another unit's change would FAIL this
    item; the explicit reload before the restart + the process start-vs-mtime check cover it.
- **verify-strih items 37-40** = `strih_session_apps_grade_report` (one PASS/FAIL row each; the
  report FAILs unless all `strih_session_apps_row_count` rows came back, units + 7 on strih-snv
  today, the dcontroller section above):
  - `(browser-keeper)` / `(shading-app)`: the unit and its program byte-identical to the checkout,
    the `graphical-session.target.wants` link, the autostart start line, `is-active` = active, and the
    unit's MAIN PROCESS: `/proc/<MainPID>/cmdline` must run the installed program and
    `ExecMainStartTimestamp` (`--timestamp=unix`) must be at or after the newest mtime of the installed
    program + unit (`strih_session_app_process_state`: `stale` / `wrong-program` / `unreadable`). Files
    on disk alone would read OK while the old process runs (the stopgap, or code from before a deploy).
    The /proc read wraps the redirect in a group with `2>/dev/null` (a bare `< file 2>/dev/null` prints
    the open error before the command's own redirect applies), so a main process that exits between
    `show` and the read is a quiet `unreadable`.
  - `(companion-satellite)`: the unit byte-identical, the /opt binary present (executable; there is
    no checkout copy), enabled, the autostart line, active, and the main process:
    `readlink /proc/<MainPID>/exe` must equal `readlink -f <binary>` (`strih_session_app_binary_state`;
    a binary replaced under the running process reads `... (deleted)` = wrong-program), started at or
    after the newest mtime of the unit + binary. Its argv is never read (Chromium rewrites the title).
    The python entries keep the argv1 check. A missing binary points at step 16.
  - `(satellite-watch)`: BOTH unit files (timer + service) and the program byte-identical, the timer
    enabled + autostarted + active, and instead of a main process (a oneshot has none between passes) the
    service's `ExecMainStartTimestamp` (its last run; `strih_session_app_last_run_state`: `never` /
    `stale`) at or after the newest mtime. `LastTriggerUSec` was rejected: `--timestamp=unix` does not
    format it on systemd 255 (it printed a local date on dev1).
  - `(browser-keeper-pass)` / `(satellite-watch-pass)`: the program's own `--check-state` on its runtime
    state file (`strih_session_app_pass_row`);
  - `(shading-app-window)`: a window with the panel's own WM_CLASS AND the title "Shading" in
    `wmctrl -lx` on :0 (field 3 = `res_name.res_class`, field 5 on = the title; as root through
    `sudo -u` with the operator's Xauthority). An empty list = X not answering, named as such. Read the
    first live `wmctrl -lx` line on strih-snv when grading this the first time (dev1 has no wmctrl).
- **Adding an entry to `STRIH_SESSION_APP_UNITS` moves these pins** (issue 1590 found them in two test
  runs; update them in their own justified commit before the code): the fakes' `UNITS` / `UNIT_FILES` /
  `PIDS` (+ `WIN` for a window); `ROWS` and the mapping table in `test_strih_session_apps_1399.py`; the
  start lists in `test_strih_lx_deploy_session_apps_1399.py` + `test_deploy_session_apps_role_1462.py`; the
  strih ROWS in `test_obs_box_stream_role_1412.py` (strih-pp AND strih-snv) + `test_strih_stream_monitor_1436.py`;
  the list INDICES in `test_dantesync_tray_1429.py` / `test_dtray_1485.py` / `test_intercom_tray_1542.py`;
  `len(F.UNITS) + N` in those three + `test_strih_companion_satellite_1399.py`; and two output fixtures,
  regenerated in the same commit as the code: the 1361 golden autostart (`render.sh` on the `separate`
  layout, `rig-layout.md`) and the STEP 7 line of `deploy_genlock_fleet_plan_strih_snv_1426.txt`.
- Test seams: `STRIH_SESSION_APPS_BIN_DIR`, `_RUNTIME_DIR`, `_EUID`, `_PYTHON`, `_WMCTRL`, `_PROC`,
  `_SATELLITE_BIN`; the fakes live in `tests/python/strih_session_apps_fakes_1399.py` (shared by the
  keeper/panel and the Satellite tests). The
  pytest runs the real install + grader with fake `dpkg-query` / `apt-get` / `systemctl` / `sudo` /
  `id` / `wmctrl` on PATH and a fake `/proc`, under the callers' `set -euo pipefail`. The fake `sudo`
  drops `-u USER` and EXECS the rest (`env VAR=val cmd ...`), so a grade test with `_EUID=0` runs the
  root path the deploy's verify takes, not just a logged line.

## verify-strih line budget: the item-28 split

verify-strih.sh sat at 1002 lines. Adding items 37/38 required a split first: item 28's collection
reads (find the active collection JSON, count `shader_filter` + `scripts-tool`) moved verbatim into
`scripts/lib/strih-obs-collection.sh` (`strih_active_collection_json`, `strih_collection_hygiene_counts`).
Item 28's verdict and NOTE lines stay in verify-strih (the Rust anchor pins them). verify-strih is now
~970 lines; the next item there again needs a lib. Items 39/40 cost verify-strih no lines: they are rows
of the same lib grader.

## The genlock deploy starts them; setup-strih stays enable-only

setup-strih never starts a stopped unit, and items 37-40 grade them ACTIVE. So the strih-snv genlock
deploy's start step (`strih_lx_remote_start_cmd`, `scripts/lib/strih-snv-deploy.sh`) starts
`STRIH_SESSION_APP_UNITS` right after strih-obs.service, the kiosk autostart's order (main ROZHODNUTE
5978724027). The first deploy that installs them therefore needs no manual start, and its acceptance
step (verify-strih) sees them active.
- The remote command's rc stays OBS's (the deploy exits 4 on it). An app that does not start is a
  named `WARNING: [strih-snv start] the session apps (...) did not start` on stderr; items 37-40 in the
  acceptance step then name why. An OBS start failure still tries the apps.
- `start` is a no-op on a running unit. A keeper that ran through the deploy reconnects to the new OBS
  by itself: a new OBS process, so one refresh round, which is the point.
- The same command is the failure path's best-effort start and the `--plan` STEP 7 line.
- It must stay ONE line and carry none of the other steps' texts: the Rust exec test's ssh stub
  dispatches on them, first match wins. `tests/python/test_strih_lx_deploy_session_apps_1399.py` runs
  the command under bash with stub `systemctl`/`id`.
- Outside a deploy (setup-strih run by hand, a fresh box), a stopped unit stays stopped until the next
  kiosk login or a `systemctl --user start`.

## The display watch (`strih-display-watch.service`, issue 1424)

The sixth entry on the strih role, the fourth on the stream role: `scripts/strih_display_watch.py` keeps
the kiosk X screen usable with and without monitors (operator monitors `--auto` into the layout, fixed
HDMI outputs kept out, >= 1920x1080 with no monitor). Its extra rows: `(display-watch-pass)` (its
`--check-state`) and `(display-x-config)` (the layer-1 X config, `scripts/lib/strih-x-display.sh`), so
`strih_session_apps_row_count` = units + 7 on strih-snv (issue 1590 added the dcontroller window row). The panel unit runs tint2 through its
`--exec-when-screen` guard. Everything: `.claude/rules/display-hotplug.md`.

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
