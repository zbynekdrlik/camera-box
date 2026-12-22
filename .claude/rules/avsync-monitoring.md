---
paths:
  - "scripts/avsync-watchdog.ps1"
  - "scripts/avsync-vlc-monitor.ps1"
  - "scripts/avsync-keepalive.ps1"
  - "scripts/avsync-watchdog-install.sh"
  - "scripts/avsync-heartbeat-alert-watchdog.sh"
  - "scripts/lib/avsync-heartbeat.sh"
  - "systemd/avsync-heartbeat-alert-watchdog*"
  - "scripts/avsync-lineup-alert-watchdog.sh"
  - "scripts/avsync_lineup.py"
  - "systemd/avsync-lineup-alert-watchdog*"
  - "scripts/av_sync_apply_guard.py"
  - "scripts/lib/av-sync-apply-guard.sh"
  - "scripts/avsync-measure-dev2.sh"
  - "scripts/lib/avsync-measure.sh"
  - "scripts/avsync-dev2-install.sh"
  - "systemd/avsync-measure-dev2*"
  - "scripts/lib/avsync-venues.sh"
  - "scripts/avsync_report.py"
---

# Stream-box avsync watchdog + VLC monitor + dev1 heartbeat alert (#812/#807)

> The Linux stream-role twin of `avsync-vlc-monitor.ps1` (the operator hears the restreamer's local RTMP)
> is `strih-stream-monitor.service`, provisioned by setup-strih (issue 1436):
> `.claude/rules/stream-headphone-monitor.md`. Keep the two the same design: the encoded stream from the
> restreamer, only while one runs.

Windows-side long-running loops on the stream box (10.77.9.204) that measure A/V sync and let an
operator listen to the program audio, plus the dev1-side alert that watches both for silence.
Distinct from `.claude/rules/imag-obs-supervision.md` (a DIFFERENT box, OBS process supervision,
not a measurement/monitor pair) — the topology below generalizes that file's dev1-side-alerting
principle to an arbitrary heartbeat FILE rather than a process/WebSocket probe.

The full text of this rule is in `.claude/rules-reference/avsync-monitoring.md`, which is not loaded automatically: before you change this area, grep that file for the topic, or take the line number from the index, and read that section there.

## Index of the full text (line number: section)

- 16: Task Scheduler has no `Restart=on-failure` — the idiom is a periodic idempotent keep-alive check
- 30: Generalizing the dev1-side alert topology from a PROCESS/WS probe to an arbitrary heartbeat FILE
- 58: Bounding an external call so it can never wedge the loop — pick the mechanism by what needs killing
- 80: A commit message merely MENTIONING another issue number can block the CURRENT commit
- 91: Live-verify defects found post-merge (#968) — never trust a fixture that sanitizes the real wire shape
  - 97: `echo TEXT & next` on cmd.exe includes the trailing SPACE before `&` as part of TEXT, and every remote line arrives CRLF-terminated over…
  - 107: `Where-Object { $_.CommandLine -like "*<bare-script-name>*" }` matches ANY process whose command-line TEXT merely QUOTES that filename…
  - 116: An unquoted heredoc (`cat <<PLAN`, needed for `${var}` interpolation) executes EVERY unescaped backtick pair in its body, including ones…
- 129: Discord delivery: the bot cannot mint webhooks — the DURABLE path is a dev1-side bot-API forward, not the webhook file
  - 140: Incident that motivated the fix (issue 968, discovered 2026-08-03):
- 160: Measurement-line GO/NO-GO + stream-state-bound liveness alarm (#813)
  - 168: The content-liveness signal is the audio dB — NOT the SyncNet verdict text (the whole #813 bug)
  - 191: A fresh `measured:` heartbeat IMPLIES the stream is publishing — don't make the alarm depend on the OBS-WS read for the content-death case
  - 205: Two shell gotchas this watchdog hit (both cost a debug/CI cycle)
  - 222: Throttle the alarm on a COARSE stamp-free signature, never the timestamped heartbeat text
  - 230: Offset ALERT arm — "hlásenia do Discordu počas live" (#1331)
    - 241: **What PAGES (🚨):** the stream is LIVE (`outputActive` true) **and** the heartbeat is FRESH + measured + non-wedged **and** the SyncNet…
    - 246: What is SUPPRESSED (never a false page):
    - 252: Dedup-key class = PRODUCTION-CRITICAL time-bucketed
  - 263: Fail LOUD on a missing tool — a dev1 alarm must never fail OPEN on a tooling gap
  - 270: Verifying the v1 A/V-sync meter is ALIVE in production — read-only agent-session recipe (#801)
  - 292: The #856 rig-wide A/V controller HOLDs an apply computed from an unstable audio timeline (#1265)
    - 301: Pure decision `scripts/av_sync_apply_guard.py`
    - 316: Sourced lib `scripts/lib/av-sync-apply-guard.sh`
    - 319: Composition (`recording-e2e.sh cleanup()`):
    - 327: **Tests:** `pytest tests/python/test_av_sync_apply_guard_1265.py` (the predicate) + `tests/harness_av_sync_apply_guard_1265.rs` /…
  - 331: The #856 controller has a FIXED LOOP GAIN 0.4 — the plant gain is ~2.31, so gain 1 diverges (#1265)
    - 344: So the EFFECTIVE loop gain was 1×2.31 = 2.31 > 1, and the pin oscillated with GROWING amplitude (|33.6| → |47.4| → |61.4|), never…
    - 350: **The fix (Prístup 1):** a FIXED loop gain (default **0.4**, env `AV_SYNC_LOOP_GAIN`, a value in (0, 1]; non-numeric / ≤0 / >1 → default…
    - 358: Where the gain applies (topology):
    - 370: **Persist + observability:** `av-sync-last.json` gains `loop_gain` + `combined_offset_ms_raw` (ADDED keys — the existing…
    - 375: History corpus (Prístup 2 prep, REJECTED for now):
    - 383: **Tests:** `pytest tests/python/test_av_sync_loop_gain.py` (gain math + validation + the pin-913→938 scenario) + `test_av_sync_history.py`…
- 388: Stream-box measurement RETIRED → dev2 GPU measurer (#1331)
  - 390: The SyncNet A/V-sync MEASUREMENT no longer runs on the stream box. It runs on dev2 (GPU).
  - 394: Why (the numbers, 17.9.2026):
  - 400: The topology now (contract unchanged, only the HOST + heartbeat SOURCE moved):
    - 407: **The measurer:** `scripts/avsync-measure-dev2.sh` — ONE pass per invocation (a `systemd --user` timer, the template…
    - 414: **Provisioning:** `scripts/avsync-dev2-install.sh` (idempotent, `--check` read-only / `--install`) runs ON dev1, pushes to dev2 over KEY…
    - 419: dev1 heartbeat SOURCE selection:
    - 430: Retiring the stream tasks:
  - 435: GOTCHA (#1331 review) — moving `av_sync_measure.py` to a NEW box makes it PING DISCORD ITSELF
  - 452: GOTCHA (#1331) — a NEW default `AVSYNC_HEARTBEAT_HOST` breaks the fake-`sshpass` harnesses
  - 465: Verified A/V report for the whole broadcast (issue 1331)
    - 467: The owner's ask (18.9.2026):
    - 473: Why the raw one-clip forward was removed.
    - 481: The per-day durable log on dev2.
    - 490: The session decider `scripts/avsync_report.py` (pure, the #1199 decider shape).
    - 501: The message kinds (Slovak, phone-readable, each `📐 A/V …`), since issue 1441 (owner 28.10.2026: "nech to nebol spam ale len podstatne…
    - 512: Only a production posts (issue 1441).
    - 526: **The dev1 `report` pass.** `scripts/avsync-heartbeat-alert-watchdog.sh` gained a `report` pass after the heartbeat legs: fetch the rows…
    - 541: Supervisor redeploy step.
    - 546: **Shared benefit.** The same session decider gives issue 1032 its per-live table of confident SyncNet clips (the cross-check evidence) for…
    - 550: GOTCHA (issue 1331) — removing a bash function from a watchdog ORPHANS its Rust harness tests + helpers → dead_code under CI clippy `-D…
    - 562: GOTCHA (issue 1331) — a new `report` pass makes the EXISTING behavioral harness tests invoke the fake `python3`/`ssh` stubs, inflating…
- 575: One measurement + one pair of alarms PER VENUE (issue 1441)
  - 582: The venue table -- `scripts/lib/avsync-venues.sh`
  - 608: dev2: one template instance per venue
  - 632: dev1: both watchdogs loop the venues
    - 634: `avsync-heartbeat-alert-watchdog.sh` and `avsync-lineup-alert-watchdog.sh` run their pass once per `avsync_watchdog_venues` venue (the…
    - 636: **AWAY:** a venue whose stream box fails `obs_fleet_poll_now` (a traveling box that is not home) is logged `<venue>: AWAY ... never a…
    - 640: The REPORT pass runs for an AWAY venue too
    - 643: A table that watches less than it must PAGES
    - 649: The legacy venue falls back to the old single files on dev2:
    - 654: The report state moves once:
    - 657: Env knobs that changed meaning: `STREAM_OBS_WS_HOST` is no longer read (each venue's OBS-WS host comes from the table)…
    - 661: **Keys:** state `<venue>_<leg>_*`, `<venue>_lineup_*`, `<venue>_offset_*`; report state `<AVSYNC_REPORT_STATE_FILE base>-<venue>.json`…
    - 665: Every page and report post names the venue
    - 666: `--assert` sends ONE Discord test-ping and grades every home venue (`[SNV] GO ...` / `[PP] NO-GO ...`); exit 1 on any NO-GO or when no…
    - 668: The report fetch seam `AVSYNC_REPORT_FETCH_CMD` receives the venue as `$1`.
  - 670: Rollout order (supervisor) -- dev2 FIRST, before the merge reaches dev1's checkout
  - 685: Tests
- 693: The A/V message = one sentence, the knob is the program VIDEO delay (issue 1591)
  - 699: **The text** (`knob_advice(offset_ms, knob_input, current_ms)`, byte-identical in `av_sync_measure.py` (standalone on dev2) and…
  - 703: **The sign:** SyncNet `offset = vshift - argmin`, image i matches audio i - offset: + = audio leads, - = the sound is late.
  - 706: **No guessed target:** the current value comes from the OBS pager state (`obs_onair_change.read_pin`, `--pins-state/--pins-box`…
  - 709: A clip from before a delay change never counts
  - 712: **The knob input** = `avsync_venue_video_input VENUE`: `JXS PGM src` when the box fact `STRIH_JXS_PROGRAM_PORT` is a port, else `NDI 2ME…
  - 715: "neistota" is added only when the window's clips spread over more than 80 ms (two SyncNet frames).
  - 716: **Rollout:** re-run `scripts/avsync-dev2-install.sh --install` from the merged checkout (it ships the measurer, `av_sync_measure.py`, the…
  - 719: Tests: `tests/python/test_avsync_message_1591.py` (text, sign), `test_avsync_knob_advice_1459.py` (plumbing).
  - 720: Sourcing the measurer in a test:
  - 724: Router entry (moved from CLAUDE.md, issue 1552)

<!-- rules-split 13ecce74 5d2106f1 7d5786e6 5989d65e fbfccbe1 9ce6bc9e 9fec0de0 7a88b102 1d70cb5a e0be045e d5355686 adac262c 099dbf4b 22f483e0 b1d4fcde 74d2ccba 0be9eab0 82f22af4 862e40da f7b44f5c 1cf8e7cc 431ad7a4 15ecdb20 d9dd1da0 8b1a2bca 70dac376 e90d764b d4056dc2 7121ff33 7c32d6e6 0b4eb6d1 a4e3f4e3 e833784c 571a8bc3 85efb4d8 62ecd892 e647eea6 ff9b7026 6fbb0dff -->

## Newest sections, in full

# One measurement + one pair of alarms PER VENUE (issue 1441)

## dev2: one template instance per venue

[… the earlier parts of this section are in the reference file]

- **`GET http://10.77.9.12:9898/api/status`** (issue 1642, `scripts/avsync_status.py`, unit `avsync-status`):
  both venues for dcontroller. `no-signal` stays ok there, because a stopped stream looks the same as a stream
  that cannot be read; only the dev1 `avsync-lineup` pager, which asks OBS, tells the two apart.
- **One SyncNet run at a time on dev2:** `run_measure` takes the shared flock
  (`avsync_measure_lock_path`, in the clip dir), waiting up to the 180 s cap for the other venue's run;
  past that the heartbeat carries `ERROR: SyncNet lock busy ...` (never two models on the GPU at once).
  The lock fd is inherited by the python run, so a run outliving the function still holds it. A
  missing `flock` is an ERROR status, never a silent unlocked run (`--check` probes it).
- **SNV compatibility symlink:** the legacy venue writing its default heartbeat keeps
  `~/.camera-box/avsync-watchdog-heartbeat.txt` as an atomic relative symlink to its per-venue file
  (replacing a regular file the old unit left), so a dev1 watchdog that predates issue 1441 keeps
  reading SNV during the rollout. An explicit `--heartbeat` path never gets one. Remove it (and
  `AVSYNC_LEGACY_HEARTBEAT_VENUE`'s link role) once dev1 runs the venue-aware watchdogs everywhere.
- `scripts/avsync-dev2-install.sh --install` ships the measurer + `LIB_FILES` (avsync-measure,
  avsync-venues, obs-fleet, strih-box-facts) + `scripts/strih-boxes/*.env`, retires the single
  `avsync-measure-dev2.timer` (disable + unit files removed) and enables one timer per venue
  (`dev2_enable_remote_cmd`). Adding a venue = re-run `--install`.

## dev1: both watchdogs loop the venues

- `avsync-heartbeat-alert-watchdog.sh` and `avsync-lineup-alert-watchdog.sh` run their pass once per
  `avsync_watchdog_venues` venue (the retired Windows `stream` host = the legacy venue only).
- **AWAY:** a venue whose stream box fails `obs_fleet_poll_now` (a traveling box that is not home) is
  logged `<venue>: AWAY ... never a page`; its heartbeat and stream state are not read (the issue-1001
  doctrine). Its pending confirm/throttle state stays as it is for when the box returns, so the first
  ALARM pass after the return can act at once. stream-snv is `always`, stream-pp `traveling`.
- **The REPORT pass runs for an AWAY venue too** (review round 1): it reads only dev2's day logs, and a
  traveling box shut down right after its broadcast is AWAY by the time the END message is due (600 s
  without a measured row). Gating it would deliver the END days later, with old times.
- **A table that watches less than it must PAGES** (`avsync_venue_table_problem`): nothing selected,
  or (with no `AVSYNC_VENUES` narrowing) no legacy-venue row. The heartbeat watchdog pages it once
  under the stable key `avsync-venue-table`; the lineup watchdog only logs it. A production-critical
  alarm never fails open by silently watching nothing.
  The lineup `--assert` is NO-GO on a table problem (review round 2: never GO on the venues left
  while one goes unwatched). The table cache is never inherited: sourcing the lib unsets it.
- **The legacy venue falls back to the old single files on dev2:** its heartbeat read is
  `{ cat <per-venue> || cat ~/.camera-box/avsync-watchdog-heartbeat.txt; }`
  (`avsync_venue_dev2_legacy_heartbeat_remote_path`), and its report reads the old
  `measurements-<day>.tsv` too (the decider sorts and dedups rows by epoch). So SNV never pages stale
  whichever of dev1 / dev2 is upgraded first. PP has no old file.
- **The report state moves once:** the legacy venue seeds its work copy from the pre-issue-1441
  `AVSYNC_REPORT_STATE_FILE` while `<base>-snv.json` does not exist, and removes the old file only
  after the per-venue file was committed (`--dry-run` never moves it). No START re-post on the rollout.
- Env knobs that changed meaning: `STREAM_OBS_WS_HOST` is no longer read (each venue's OBS-WS host
  comes from the table); `AVSYNC_HB_DEV2_WATCHDOG_PATH` is only the default of a no-venue caller of
  `avsync_heartbeat_linux_probe_cmd`; `STREAM_IP` (the retired Windows host) defaults to the legacy
  venue's table host. No dev1 unit or drop-in set any of them (checked 15.10.2026).
- **Keys:** state `<venue>_<leg>_*`, `<venue>_lineup_*`, `<venue>_offset_*`; report state
  `<AVSYNC_REPORT_STATE_FILE base>-<venue>.json`; dedup `avsync-<venue>-heartbeat-<leg>` (bucketed),
  `avsync-<venue>-lineup-liveness`, `avsync-<venue>-offset-stream` (bucketed),
  `avsync-<venue>-lineup-preflight-nogo`. The SNV keys changed once on the rollout (one fresh card).
- **Every page and report post names the venue** (`[PP]`, `[SNV] 📐 A/V overené ...`).
- `--assert` sends ONE Discord test-ping and grades every home venue (`[SNV] GO ...` /
  `[PP] NO-GO ...`); exit 1 on any NO-GO or when no venue's box is home.
- The report fetch seam `AVSYNC_REPORT_FETCH_CMD` receives the venue as `$1`.

## Rollout order (supervisor) -- dev2 FIRST, before the merge reaches dev1's checkout

The dev1 units run straight from `~/devel/camera-box`, which fast-forwards at session start. SNV is
safe in either order (the fallback above). PP is not: with the PP box home, a dev1 that reads
`avsync-watchdog-heartbeat-pp.txt` before dev2's `@pp` instance wrote it pages PP stale
(production-critical, re-pinged). So run `scripts/avsync-dev2-install.sh --install` from the lane
branch (or right at the merge), see one heartbeat per venue on dev2 (~2 min), then let dev1 pick up
the new watchdogs. A live read-only `--dry-run` with scratch state files (`AVSYNC_*_STATE_FILE`)
before dev2 was installed showed both venues stale (15.10.2026, before the SNV fallback existed).

**Measured content can be older than the heartbeat.** The freshness gate runs on the grab, BEFORE a
pass may wait up to the 180 s cap for the other venue's SyncNet run, so the clip a heartbeat reports
can be ~3.5 min old when both venues measure at once. The verdict line's own `[stamp]` is the
measurement time.

## Tests

`tests/python/test_avsync_venues_1441.py` (the table), `test_avsync_measure_venue_1441.py` (the
measurer per venue, the symlink, the flock, the template, the installer),
`test_avsync_watchdogs_venues_1441.py` (both watchdogs, a fake dev2 `ssh` answering per venue from the
remote command, `OBS_FLEET_HOME` pinning which traveling box is home). The Rust behavioral harnesses
pin `AVSYNC_HEARTBEAT_HOST=stream` (legacy venue only) or the PP box away, so they stay off the network.

# The A/V message = one sentence, the knob is the program VIDEO delay (issue 1591)

On 12.12.2026 the operator read `ZNIZ 'mbc' sync offset o 120` and moved the program video delay the
wrong way on air (893 -> 773). The issue-1459 audio knob is gone: the audio keeps its delay for the
sample resend reserve, the operator always turns `JXS PGM src`.

- **The text** (`knob_advice(offset_ms, knob_input, current_ms)`, byte-identical in `av_sync_measure.py`
  (standalone on dev2) and `avsync_lineup.py`, which `avsync_report.py` imports):
  `Zvuk mešká za obrazom o 120 ms: na stream OBS treba PRIDAŤ 120 ms oneskorenia obrazu „JXS PGM src“,
  z 893 ms na 1013 ms.` / `Obraz mešká za zvukom o 80 ms: … UBRAŤ 80 ms …, z 893 ms na 813 ms.`
- **The sign:** SyncNet `offset = vshift - argmin`, image i matches audio i - offset: + = audio leads, - =
  the sound is late. A larger `genlock_latency_ms` shows an OLDER frame = the picture later. So
  `target = current - offset`. Never edit it without `tests/python/test_avsync_message_1591.py`.
- **No guessed target:** the current value comes from the OBS pager state (`obs_onair_change.read_pin`,
  `--pins-state/--pins-box`, obs-loss-watchdog.md). Not readable or older than 5 min = the message says
  so and gives only the change; a target outside 3..2000 ms is never proposed.
- **A clip from before a delay change never counts** (`KNOB_SETTLE_S` 240 s after the last change: the
  dev2 record is written after the grab and SyncNet). Old clips + the new value would ask for 1133
  after a correct 893 -> 1013. Same rule in the report, the END and the lineup offset alarm.
- **The knob input** = `avsync_venue_video_input VENUE`: `JXS PGM src` when the box fact
  `STRIH_JXS_PROGRAM_PORT` is a port, else `NDI 2ME PGM`. dev2 prints the same sentence without a value
  (it cannot know it); dev1 never copies the dev2 text.
- "neistota" is added only when the window's clips spread over more than 80 ms (two SyncNet frames).
- **Rollout:** re-run `scripts/avsync-dev2-install.sh --install` from the merged checkout (it ships the
  measurer, `av_sync_measure.py`, the libs and the fact files; the template unit needs no change).
  Until then dev2 logs the old text; no dev1 message uses it.
- Tests: `tests/python/test_avsync_message_1591.py` (text, sign), `test_avsync_knob_advice_1459.py` (plumbing).
- **Sourcing the measurer in a test:** `avsync-measure-dev2.sh` parses its own argv even when sourced,
  so a `bash -c 'script' harness A B` that passes values as positional args must take them first and
  `set --` before the `.` line (else `unknown arg`, exit 2).

## Router entry (moved from CLAUDE.md, issue 1552)

- Stream-box avsync watchdog + VLC monitor + dev1 heartbeat alert (Task Scheduler keep-alive idiom, generalizing the dev1-side alert topology to a heartbeat FILE, the multi-file-one-ssh-call `type ... & echo SEP & type ...` trick, bounding an external call by what needs killing, #812/#807; issue 1441: the dev2 SyncNet measurer + both dev1 alarms PER VENUE from the ONE table `scripts/lib/avsync-venues.sh` -- stream-role fact files + the declared Windows stream-snv row, dial host = the obs-fleet row never STRIH_IP, template `avsync-measure-dev2@<venue>`, one SyncNet run at a time (flock), SNV legacy heartbeat symlink, AWAY venue never pages, `avsync-<venue>-` keys, dev2 installed BEFORE dev1) → `.claude/rules/avsync-monitoring.md` (auto-loads on its `paths:`)
