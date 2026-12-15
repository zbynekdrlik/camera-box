---
paths:
  - "scripts/obs-loss-alert-watchdog.py"
  - "scripts/obs_loss_decision.py"
  - "scripts/obs_onair_change.py"
  - "tests/python/test_onair_change_1591.py"
  - "systemd/obs-loss-alert-watchdog.*"
  - "tests/python/test_obs_loss_pager_1553.py"
---
# dev1 OBS loss pager (issue 1553)

On 22.11.2026 every PP camera lost JPEG XS slices for hours, and the only monitor was a hand read in
an interactive session that ran out mid-service. This dev1 `--user` oneshot + 60 s timer pages the
loss on its own, in both rig modes. Install steps: `systemd/obs-loss-alert-watchdog.README.md`.

## Shape

- **Read:** `GET :8899/video-connections.json` (issue 1540, `bundle_state_video.py`) over HTTP only,
  never ssh to a broadcast box (issue 1567). The endpoint is an incremental log follower, so a read
  every 60 s per box is cheap on the box.
- **Roster:** every `scripts/strih-boxes/*.env` STRIH_HOSTNAME, dialled at its OBS_FLEET row host
  (`*.remote.lan` for PP, issue 1576), through `dantesync_fleet.fact_file` / `load_obs_fleet_table`.
  A new OBS box = a fact file + a fleet row, no code edit.
- **Pure core** `obs_loss_decision.step(prev, read, error, now, box, graded, cfg, tz)`; the CLI only
  fetches, locks the state file (`fcntl.flock` on `<state>.lock`), saves after every box and sends.

## Rules the decision holds

- **Loss = the delta of an INPUT connection's loss counters** since the previous pass: jxs
  `jxs_lost_slices/concealed/undecodable/dropped_unread` + `relocks`, dante `rx_loss/rx_holes/
  rebootstraps`, ndi `relocks`. `underruns` / `dropped_due` are NOT loss: an input whose source is
  off underruns every frame (the PP CG-obs / cam6 / cam7 inputs read +1800/min on an idle rig).
  Output connections (`jxs_send_errors`, `dropped_busy`) are not graded here.
- **A field absent from the base** is taken as its base, never as a whole-run delta.
- **Restart** (new `run_id`, changed `counters_since`, a counter that went down) re-baselines, never
  pages. **Settle:** a delta counts only when the read it is measured FROM was taken >= 60 s after
  `run_start` and after the connection's `counters_since` (box clock vs box clock, owner 1.12.2026).
- **Episodes per box:** the first loss pages, loss that goes on pages again at most every 10 min
  (production-critical, the owner hears it while it lasts), 10 quiet minutes close it with a
  log-only RECOVERY line. An episode whose first page never went out never closes, and a page is
  marked sent only after `notify` returned 0, so a failed send is retried next pass.
- **Unreadable:** graded = an `always` row, or a `traveling` row that is home by the obs-fleet rule
  (`obs_fleet_table.fleet_is_home`: resolves + OBS-WS :4455 answers, the `OBS_FLEET_HOME` force-list
  wins). Graded pages once per outage after 2 failed passes (10 if the box was never seen
  answering); not graded = AWAY, log only, and the fail count restarts so away passes never page
  the moment it comes home. A read whose `node` is not the box name is unreadable (a DNS name on
  the wrong machine), as is a schema other than 1. The unreadable page overlaps the bundle-state
  (#732) / network-reach (#1001) pages for a box that is down: accepted, it says THIS pager is blind.
- **Residuals (stated):** the home rule is the obs-fleet TCP probe only, with no identity read, so
  another machine answering :4455 at a PP name grades the box home (the read path still refuses a
  wrong `node`). An episode whose page could not be delivered stays open across any outage and pages
  once notify works, naming its real start time: late, never lost.

## The on-air change page (issue 1591, `scripts/obs_onair_change.py`)

The same pass compares the served `latency_ms` of every video input and the program audio sync offset
with the previous read, and pages a change once: `page:obs-change-<box>:…`, old -> new and the minute.

- **The audio offset is in no served read and libobs logs no line for it**, so the pass asks OBS-WS one
  `GetInputAudioSyncOffset` per box (a subprocess killed after 6 s; unread = logged, no value).
- **Never ours:** a new `run_id` (deploy, restart) re-bases; so does a rig lease covering the box, and
  for SNV a fresh rig heartbeat or the `rig_own_switch_mark` of `rig-mode.sh event`, at this read or the
  previous one. A tool that writes a pin on air without the lease DOES page.
- **Production only:** `avsync_venue_production_live`, asked only after a change was found (its cam2 ssh
  is no loop); unknown pages. Outside a production the new value is just the next base.
- **One page per check per 10-min bucket** is all airuleset lets through, so a later change waits in
  `pending` for the next bucket and that page lists every step. A failed send stays pending.
- It runs after all loss pages, so a slow read never delays one. State: `pins` in the same file; the
  avsync watchdogs read the program delay and its last change there.
- Stated gap: a change made inside the same minute as an OBS restart is taken as the restart's.

## Delivery

`airuleset.py notify --dedup-key page:<check>:<episode or outage start epoch>`; the check is
`obs-loss-<box>` / `obs-loss-<box>-unreachable` (`check_name` keeps the suffix whole within 64
chars). airuleset rewrites any `page:<check>:<x>` to `page:<check>:<epoch // 600>` and the owner
policy lets only that class through. The key is stable, so the file needs no
`_PRODUCTION_CRITICAL_TIME_BUCKETED` entry; the 10-min re-page is the decision's own `repage_s`.
`--dry-run` sends nothing AND writes no state, so a manual run never hides a real page.

## Verify

`python3 -m pytest tests/python/test_obs_loss_pager_1553.py tests/python/test_notify_dedup_key_sweep_1206.py
tests/python/test_systemd_exec_scripts_executable_1381.py`, then a live
`scripts/obs-loss-alert-watchdog.py --dry-run` (reads the four boxes, prints one `pass end` line).
After enabling: `journalctl --user -u obs-loss-alert-watchdog.service --since -10min` shows `pass end`.

## Router entry

- OBS loss pager (issue 1553, dev1 timer, both venues, HTTP only) → `.claude/rules/obs-loss-watchdog.md`
