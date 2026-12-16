---
paths:
  - "src/cambox_video_stats.rs"
  - "src/cambox_video_http.rs"
  - "tests/cambox_video_stats_1540.rs"
  - "tests/harness_cambox_video_wiring_1540.rs"
  - "tests/cambox_video_jumbo_1543.rs"
  - "tests/cambox_video_input_1592.rs"
  - "scripts/capture-loss-alert-watchdog.sh"
  - "scripts/capture_loss_decision.py"
  - "tests/python/test_capture_loss_watchdog_1592.py"
  - "systemd/capture-loss-alert-watchdog.*"
  - "scripts/cadence-alert-watchdog.sh"
---

# The cambox video counters endpoint `:8896/video.json` (issue 1540 slice 2)

The cambox side of the dcontroller video-monitoring contract (schema 1; the draft field list is
issue 1540 comment 7034656554, the slice-2 decisions comment 7126682640). The OBS-box side is
`scripts/bundle_state_video.py` (`:8899/video-connections.json`).

- **Two crate-root modules, main.rs only calls them.** `cambox_video_stats` = the atomics
  (`CamboxVideoCounters`), the folds, the pure schema-1 `render_json`, `rfc3339_utc`, `run_id`,
  `poll_due`, `NodeMeta::from_env`; `cambox_video_http` = a std `TcpListener` thread. No HTTP crate,
  no tokio in the server: one read-only GET every 5-10 s.
- **Off the realtime path.** The capture thread folds each finished 5-s report window once
  (`note_capture_window`, inside the `if elapsed.as_secs() >= 5 {` block, BEFORE `frame_count` /
  `emit_count` reset) and polls the JPEG XS window at most once a second
  (`poll_due` + `note_jxs_poll(h.take_window())`). Never add a per-frame call.
- **`JxsHandoff::take_window()` is consumed here and nowhere else on a cambox.** It hands each
  vstack window out ONCE (by sequence); a second caller would steal windows from these totals.
  vstack still logs its own `jxs send:` line. A skipped sequence counts in `windows_unread`.
- **The device counters are stored, the window counters summed.** `capture_dropped` /
  `capture_corrupted` are cumulative in vstack already; `capture_lost` adds
  `max(0, sent - captured)` per window (the leg-health term).
- **One deadline per connection** (`CONNECTION_DEADLINE`, 2 s) over request + answer + drain: the
  server takes one connection at a time, so a per-read timeout let a byte-trickling client hold it
  for hours. The test `a_silent_or_trickling_client_is_cut_off...` proves it; keep it.
- **Known limits:** burn (probe/E2E) mode moves the JPEG XS link to the burn thread, so its record
  stays `connected: false`; the jxs record is listed only when the sender started; the bind is
  0.0.0.0 without auth (rig LAN only, read-only).
- **The jumbo keys (issue 1543, vstack#58)** on the `jxs` record: `datagram` (1472/8972 in force),
  `jumbo_state` (`off` = not permitted, `try` = permitted on 1472, `on` = 8972; the vstack status-line
  words), `jumbo_ups`, `jumbo_downs`, `jumbo_down_last` (`probe-lost`/`send-refused`/`loss`),
  `probes_sent`, `probes_answered`. vstack's `JumboWindow` is CUMULATIVE since the link opened, so
  the fold STORES it (summing would double-count every window). Additive keys: schema stays 1.
- `CAMERA_BOX_VIDEO_STATS_PORT` (default 8896, `0` = off). A bind failure is one WARN.
- **Local `cargo mutants` on these files is impractical** (each mutant rebuilds every binary:
  ~5 min per mutant here); rely on the CI diff gate and prove a test bites with a hand mutant.

## The camera's INPUT (issue 1592, the 12.12.2026 Poprad concert)

cam4 ran on its Teradek receiver's 1280x720 @ 25 fps and cam1 / cam3 went black near the end; the page
served only loss counters, so nothing outside the box could tell. Top-level keys since issue 1592:

- `capture_format` {`width`, `height`, `fps`}: the format negotiated at the open
  (`note_capture_format`, once, from `capture.dimensions()` + `frame_rate` num/den; fps rounded to the
  thousandth, 60000/1001 = 59.94; a zero denominator = `fps: null`). A camera-box does not re-open its
  capture when the HDMI source changes mode: only a restart picks the new format up (the 12.12 cam4).
- `capture_fps`, `luma_p99`, `black`, `capture_window_at`: the newest 5-s window (`note_capture_input`,
  beside `note_capture_window`, the same `last_luma` the `capture luma:` line logs, sampled every 60
  frames). `black` = `luma_p99 < luma_levels::BLACK_P99_BAR` (24: video black is 16, the grabber's
  no-signal fill reads p99=0). `capture_window_at` lets a reader tell a stalled capture from a fresh
  window (the 5-s block only runs when frames arrive).
- Null until known. **Additive keys, schema stays 1**: dcontroller refuses a schema above 1
  (`dcontroller` `crates/server/src/video.rs` `schema_ok`), so a bump would blank every camera on its map.
- Pinned by `tests/cambox_video_input_1592.rs` (the schema, the keys, the black bar, the main.rs wiring).

### Who reads it

- **The EVENT check** (`.claude/rules/rig-pin-conformance.md`): the `(input)` row, read with curl INSIDE
  the gate's one ssh per box (`video=` line of `rig_pin_read_cmd`).
- **The dev1 capture-loss pager** `scripts/capture-loss-alert-watchdog.sh` (+ the pure
  `scripts/capture_loss_decision.py`): every 10 min, every camera a venue fact file lists, both venues,
  at its dev1 address (`capture_loss_decision.py roster` = `dantesync_fleet.camera_rows`), over HTTP only
  (`fetch_bundle_json` with `BUNDLE_PORT` 8896 / `BUNDLE_PATH` `/video.json`; never ssh, issue 1567).
  It grades the growth of the counters since the previous pass's read (the base moves every good
  pass): LOSS (`capture_dropped` or `capture_corrupted` grew) = ONE Slovak page line per camera, which
  also names a grown `capture_lost`; CLEAN / BASELINE / RESTART (a new `run_id`) / REBASE (a counter went
  back) never page; SETTLING (a read < 60 s after `run_start`, the box's own clock: a start is not
  counted) and UNREACHABLE / INVALID (another `node`, no counters, a `run_id` that is no plain token)
  keep the base. Delivery: `page:capture-loss-<cam>:<watchdog_notify_key bucket>` (the page: class;
  production-critical, allowlisted in the #1206 sweep), bounded by `CAPTURE_LOSS_NOTIFY_TIMEOUT` (20 s);
  a LOSS moves the base only once its page was sent, so a failed notify pages the loss again. Seams:
  `CAPTURE_LOSS_CAMERAS`, `CAPTURE_LOSS_FETCH_CMD`, `CAPTURE_LOSS_NOW_EPOCH`,
  `CAPTURE_LOSS_ALERT_STATE_FILE`, `CAPTURE_LOSS_DECIDE`, `AIRULESET_NOTIFY`
  (`tests/python/test_capture_loss_watchdog_1592.py` runs the real script pass by pass). Units:
  `systemd/capture-loss-alert-watchdog.*` (10-min timer, on the watchdog roster); install runbook in its
  README. The counters are CUMULATIVE since the camera-box start, so only the step between two reads
  is graded (the quality-gated-input rule of `watchdog-notify-dedup.md`).
- **The dev1 wrong-cadence pager** `scripts/cadence-alert-watchdog.sh` (issue 1567, `cadence-watchdog.md`):
  every 5 min, `capture_frames` over `capture_window_at` (both written at the same 5-s fold) through
  `capture_loss_decision.py sample`. Never divide by `read_at`: it is the moment of the request.
- **`capture_lost` alone never pages** (the lane review): it adds `max(0, sent - captured)` per window,
  and a healthy free-running camera slower than the genlock grid emits one starvation repeat per slot
  crossing (~every 17 min, `capture-phase-tracker.md`). 12.12: cam7 read 2 lost, 0 dropped, 0 corrupted
  and its input was clean; every real burst grew the device counters (cam1 7 / 8, cam3 18 / 18, cam4
  97 / 99 corrupted / dropped). The three can count one event more than once, so a page names each
  counter that grew, never a sum.

## Router entry (moved from CLAUDE.md, issue 1552)

- Cambox video counters for dcontroller (`GET :8896/video.json`, issue 1540: atomics folded once per 5-s window, the 1-s JPEG XS `take_window` poll, one deadline per connection) → `.claude/rules/cambox-video-stats.md` (auto-loads on its `paths:`)
