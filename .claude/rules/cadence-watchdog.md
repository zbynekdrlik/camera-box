---
paths:
  - "scripts/cadence-alert-watchdog.sh"
  - "scripts/lib/cadence-health.sh"
  - "systemd/cadence-alert-watchdog.*"
  - "tests/harness_cadence_health_794.rs"
  - "tests/python/test_cadence_watchdog_http_1567.py"
---

# non-60 source-cadence alert watchdog (#794, re-pointed by issue 1567)

Pages when a CAMERA's captured cadence sits sustained away from 60 fps: the gap behind the 2026-07-17
event (at least 2 cameras on 50 fps into the 60 fps chain, undetected for weeks; no frame loss, but 5:6
pulldown judder and a misleading blend input).

## The signal: each camera's own page, over HTTP only

`http://<camera>:8896/video.json` (`.claude/rules/cambox-video-stats.md`), every 5 min from dev1.

- **Rate = delta `capture_frames` / delta `capture_window_at`.** camera-box writes both at the same 5-s
  fold. Never a wall-clock divisor on this side (the issue-797 "phantom 50.1 fps": a 6 s sleep around
  one 5.017 s tick prints 50.17 at a true 60), and never the page's `read_at`: the request lands up to
  5 s after the counter last moved, which is 5 fps of error on a 60 s window.
- **No ssh, ever (issue 1567).** It used to tail strih's OBS log for the `NDI camN` audit lines. A
  standing dev1 watchdog never logs in to a broadcast box, and on the JPEG XS rig those inputs do not
  exist: 78 passes read 546 of 546 inputs UNKNOWN (16.12.2026) and the watchdog looked green.
- **One reader of the page and of the camera list:** `scripts/capture_loss_decision.py` (`sample`,
  `roster`), shared with the capture-loss pager; the fetch is `watchdog-common.sh` `fetch_bundle_json`.
- **Only `CAMERA_ACTIVE_SET` cameras are read.** The roster names both venues; a camera outside the set
  (the PP cameras in the `separate` layout) is SKIP: not fetched, never paged.

## Verdicts

- **WRONG outside [57, 63]** (60 +/- 3): 59.94 and a free-running 59.993 are healthy, 50 / 43 / 25 are far
  out. The times are whole seconds, so a 60 s window carries up to 1 fps of error, a 5-min one 0.2.
- **UNKNOWN, never a page:** no answer (the network-reach watchdog's job), no usable page, the first
  read, the first 60 s of a run, another `run_id` or a counter that went back (both reseed), a window
  under 60 s, no new capture window since the last pass. It also restarts the confirm streak.
- 2-pass confirm, ~30 min re-alert, the recovery is a log line; dedup key `cadence-<cam>` (one ping per
  incident, no time bucket).
- **A camera that ANSWERS without usable counters for ~2 h** (24 passes) gets one "meranie je SLEPÉ"
  warning (`cadence-tap-<cam>`): the guard against a watchdog that stays UNKNOWN forever and looks green.

There is no rig-mode gate: a camera on 50 fps is wrong in TEST and in EVENT, and the mode probe is an ssh.

## Two rates in `scripts/lib/cadence-health.sh`

`cadence_measure_counter_fps` (dated unix seconds) serves this watchdog; `cadence_measure_fps` (date-less
OBS-log `HH:MM:SS.mmm`, midnight wrap) serves `scripts/rig-health-audit.py`. Both feed `cadence_classify`.

## KNOWN BLIND SPOT: the duplication-masked 50 -> 60

A grabber that pads 50 -> 60 by DUPLICATION captures a clean 60. That needs per-frame content identity
(`vstack:cambox/src/dup_cadence.rs`, the recording verdict), not a rate.

## Proving it

`tests/python/test_cadence_watchdog_http_1567.py` runs the real script pass by pass over a page captured
from cam3, with ssh / sshpass traps on PATH. Units + install: `systemd/cadence-alert-watchdog.README.md`.

## Router entry (moved from CLAUDE.md, issue 1552)

- non-60 source-cadence alert (dev1-side watchdog, #794 / issue 1567: each active camera's `:8896/video.json` over HTTP, never ssh; delta `capture_frames` / delta `capture_window_at`, never a wall-clock divisor or `read_at`; WRONG outside 60 +/- 3 confirmed over 2 passes; no answer / restart / short window = UNKNOWN) → `.claude/rules/cadence-watchdog.md` (auto-loads on its `paths:`)
