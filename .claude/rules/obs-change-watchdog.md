---
paths:
  - "scripts/obs-change-alert-watchdog.py"
  - "scripts/obs_onair_change.py"
  - "tests/python/test_onair_change_1591.py"
  - "systemd/obs-change-alert-watchdog.*"
---
# dev1 pager: an OBS latency changed on air (issue 1591)

Until 29.12.2026 this program was the loss pager (issue 1553). dcontroller pages lost pictures, lost sound,
lost clocks and a box that does not answer itself now, in a production, every ten minutes while they last
(issue 1642): do not add a loss page here again. An unreadable box is a log line.

- **Read:** `GET :8899/video-connections.json` (issue 1540, `bundle_state_video.py`) over HTTP only, never
  ssh to a broadcast box (issue 1567).
- **Roster:** every `scripts/strih-boxes/*.env` STRIH_HOSTNAME, dialled at its OBS_FLEET row host
  (`*.remote.lan` for PP, issue 1576). A new OBS box = a fact file + a fleet row, no code edit.
- A read whose `node` is not the box name is refused (a DNS name on the wrong machine), as is a schema other than 1.

## The page (`scripts/obs_onair_change.py`)

Every pass compares the served `latency_ms` of every video input and the program audio sync offset
with the previous read, and pages a change once: `page:obs-change-<box>:…`, old -> new and the minute.

- **The audio offset is in no served read and libobs logs no line for it**, so the pass asks OBS-WS one
  `GetInputAudioSyncOffset` per box (a subprocess killed after 6 s; unread = logged, no value).
- **Never ours:** a new `run_id` (deploy, restart) re-bases; so does a rig lease covering the box, and
  for SNV a fresh rig heartbeat or the `rig_own_switch_mark` of `rig-mode.sh event`, at this read or the
  previous one. A tool that writes a pin on air without the lease DOES page.
- **Production only:** `avsync_venue_production_live`, asked only after a change was found; unknown pages. Outside a production the new value is just the next base.
- **One page per check per 10-min bucket** is all airuleset lets through, so a later change waits in
  `pending` for the next bucket and that page lists every step. A failed send stays pending.
- State: `pins` in the state file; the avsync messages
  read the program delay and its last change there.
- Stated gap: a change made inside the same minute as an OBS restart is taken as the restart's.

## Delivery

`airuleset.py notify --dedup-key page:obs-change-<box>:<epoch>`; airuleset rewrites it to a 10-min bucket and
the owner policy lets only the `page:` class through. `--dry-run` sends nothing AND writes no state.

Verify: `python3 -m pytest tests/python/test_onair_change_1591.py`, then a live
`scripts/obs-change-alert-watchdog.py --dry-run` (reads the four boxes, prints one `pass end` line).
