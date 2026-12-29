---
paths:
  - "scripts/measurement-audio-alert-watchdog.sh"
  - "scripts/measurement_audio_decision.py"
  - "scripts/measurement_audio_meter_probe.py"
  - "systemd/measurement-audio-alert-watchdog.*"
  - "tests/python/test_measurement_audio_decision_1310.py"
---

# dev1-side mbc measurement-audio presence alert watchdog (#1310)

**No timer since 28.12.2026 (issue 1642): dcontroller raises this alarm.** The script stays as the reader of the check
after a production (`scripts/rig-dev-handover-check.sh`, `--dry-run`), and its `.service` stays because that check reads
the environment from the installed unit. What follows about paging describes the script when it is run by hand.

Closes the between-run detection gap behind the mbc **measurement-audio** chain reading DIGITAL
SILENCE: the chain (cam2 HDMI monitor speaker plays the QPSK marker → measurement mic → mbc Ableton
on `10.77.7.232` → Dante Virtual Soundcard → stream OBS ASIO input `mbc`) is the instrument the whole
A/V-sync leg reads. After a production it can go silent (mic off, Ableton mbc channel muted, Dante
route dropped) and NOTHING pages it — the only mbc-silence check today is the in-RUN #748 preflight
(`recording-e2e.sh [4b2/8]`), so a silent chain is invisible until the next full ~300 s E2E burns a
cycle discovering it (release E2E 34764817477 abort `max_volume -91.0 dB`, `n=120` samples flowing but
all zeros; the 2026-07-12 „mutnutý mikrofón prežil týždeň nepovšimnutý" incident). A member of the
production-critical dev1 watchdog class (umbrella **#1308**).

## Architecture (mirrors the fleet-watchdog family — #1307/#1226/#1290)

- `scripts/measurement_audio_decision.py` — the PURE kernel (no I/O, pytest, the #1199 python-mirror
  pattern). `classify(peak_db, box_reachable, meter_present, threshold_db)` →
  `SILENT` / `PRESENT` / `SKIP` / `UNKNOWN`; `analyze(probe_text, box_reachable, threshold_db)` reads
  the probe's `key=value` stdout. Everything the shell needs to DECIDE lives here.
- `scripts/measurement_audio_meter_probe.py` — the I/O half: connect stream OBS WS, subscribe the
  `InputVolumeMeters` high-volume event (bit `1<<16`), sample ~2 s, take the max `mbc` peak, convert
  to dBFS (clamped floor), print `meter_present=` + `peak_db=`. **No recording, no disk, no rig
  mutation.** Exit code = box-reachable (0 = WS connected). Mirrors obs_phase2's op-1/op-5 handshake.
- `scripts/measurement-audio-alert-watchdog.sh` — I/O + orchestration only, reusing (never
  re-implementing): `obs-watchdog-decision.sh` (2-pass `obs_watchdog_confirm` + the ONE #1308
  `watchdog_notify_key` time-bucket helper), `obs-fleet.sh` (`obs_fleet_host stream`),
  `rig-mode-state.sh` (`rig_mode_from_painter_snapshot` — the #1290 EVENT gate),
  `audio-presence-preflight.sh` (the threshold).

## The production page for missing program audio (issue 1495, owner 8.11.2026)

On 8.11.2026 stream-snv lost program audio for 58 min (the USB VBAN NIC vanished). This watchdog read
`peak_db=-100.0` from 08:41, but its `measurement-audio-stream-*` keys are suppressed by the owner's
notify policy, and in EVENT mode the TEST arm does not look at all. Owner ruling: only a
production-stopping outage reaches his phone, through airuleset's `page:` class (one per check per
10 min).
- **The production arm runs in EVERY rig mode, before the EVENT gate.** The meter probe now also prints
  `stream_active=` (`GetStreamStatus.outputActive`, our own op-7 response read past the meter events;
  no answer = empty = not streaming). `measurement_audio_decision.py production` → `page=PAGE` iff the
  box answered, it streams, `mbc` is in the meter and its peak is under
  `PROGRAM_DIGITAL_SILENCE_DB` (-90 dB: the meter floor is -100, a live program never sits that low for
  a 2 s window). Confirmed over 2 passes (state key `program`), then
  `--dedup-key page:stream-snv-program-audio:<watchdog_notify_key bucket>` (airuleset ignores the
  suffix after the check name and keeps its own 10-min window). Recovery = one machine-channel line.
- Never route a diagnostic onto `page:`: it is the one class the owner always receives.
- Tests: `tests/python/test_program_audio_page_1495.py` (the pure decision + the watchdog's EVENT arm
  through the fetch seam and a stub `sshpass` printing a no-painter cam2 snapshot).

## The sync-marker arm: the guard's decode, not a level (issue 1553, 11.12.2026)

The level arm only tells silence from sound. From 10.12. 22:43 to 11.12. 06:09 it read PRESENT (peak -25.7 dB)
while the program-audio guard decoded 0 markers (FOREIGN): the marker jack was out of cam2 and Hand4 was open in
the mbc feed. In TEST mode each pass now also reads the guard (`MARKER_GUARD_URL`, default
`http://<obs_fleet_host stream-snv>:8891/program-audio.json`) through the pure
`measurement_audio_decision.marker_verdict` (`marker` subcommand): MEASUREMENT = MARKER_OK; a fresh (age_s <= 30)
FOREIGN or SILENT read with 0 markers decoded = NO_MARKER (a FOREIGN read whose markers still decode is MARKER_OK, e.g.
the program tree unreadable during an OBS restart; a null count holds), paged after the 2-pass confirm under its own dedup base `measurement-marker`, naming
the guard's reason and the open mbc channels; a stale, unreadable or UNKNOWN read holds. EVENT clears the latch.
A test that runs a pass sets `MEASUREMENT_MARKER_GUARD_FETCH_CMD` (e.g. `/bin/false`), or it reads the live guard on
dev1 (`tests/python/test_measurement_marker_1553.py`).

## Gotchas / invariants (do not regress)

- **The -60 dB SILENCE bar is SINGLE-SOURCED, never retyped.** `audio_preflight_default_threshold_db`
  (added to `scripts/lib/audio-presence-preflight.sh` by #1310) is the ONE source; the #748 gate's
  own default-arg sites and this watchdog both read it. The watchdog sources the lib and passes
  `--threshold-db "$(audio_preflight_default_threshold_db)"` to the pure decision; `classify`/`analyze`
  take the threshold as a REQUIRED argument (no hardcoded -60 default in python). SILENT uses strict
  `<` — byte-identical to `audio_preflight_is_silent` (exactly at the bar is PRESENT).
- **No level CEILING (issue 1443, retired 15.10.2026).** Issue 1323 added a -20 dB POLLUTED
  verdict here and in the `[4b2/8]` preflight, calibrated on a quiet marker plateau that was really a
  BROKEN chain. Since cam2 was rewired, a HEALTHY marker drives the mic AGC to -16..-5 dB (11 green
  E2E runs, issue 1443 body), so every healthy pass read POLLUTED and the handover `mic` item stayed
  UNKNOWN. A level alone cannot tell the marker from a foreign flood; pollution is the `[4b3/8]`
  decodability probe's verdict (issue 1324), where `audio_preflight_default_ceiling_db` survives ONLY
  as the loud covariate (loud AND undecodable = POLLUTED). This watchdog and `classify` grade
  SILENT vs PRESENT only; the CLI has no `--ceiling-db` (pinned by
  `tests/python/test_measurement_audio_decision_1310.py` + `test_measurement_audio_watchdog_1443.py`).
  Never re-add a level-only pollution bar without a real flood sample against healthy-run levels.
- **`meter_present` distinguishes UNKNOWN from SILENT.** Digital silence is `mbc` PRESENT in the meter
  stream with all-zero levels → peak_db clamped to the floor (−100 dB) → SILENT. `mbc` never appearing
  in any event this window → `meter_present=0` → UNKNOWN (a renamed/removed input, or the meter event
  unavailable on the build), never a fabricated SILENT page. The probe's exit code (WS connect) drives
  SKIP separately — a dead stream box defers to #1001/#732.
- **An OBS-INPUT-LEVEL mute is UNKNOWN, not SILENT — and that is correct.** The three real chain-failure
  modes (measurement mic off, Ableton mbc channel muted, Dante route dropped) are all UPSTREAM of the
  stream-OBS input, so the input stays PRESENT in the meter with zero levels → SILENT (paged). Muting
  the `mbc` OBS INPUT itself typically EMPTIES its meter → `meter_present=0` → UNKNOWN (no page,
  fail-safe): an OBS-input mute is an operator toggle, not a chain failure. **Consequence for the
  live-verify:** silence the SIGNAL (Ableton channel mute / `SetInputVolume` to minimum on a present
  input), NEVER `SetInputMute`, or the verify reads UNKNOWN and fails to confirm the SILENT path
  (systemd README step 3b).
- **The -60 dB bar is the #748 VALUE, but the MEASUREMENT differs — both are peak dBFS.** #748 reads
  `max_volume` from an ffmpeg `volumedetect` over a real recording; this watchdog reads the live
  `InputVolumeMeters` peak multiplier → dBFS over a ~2 s sample. They are not identical
  instrumentation, but both are peak dBFS of the same `mbc` signal, so the shared -60 bar transfers.
  Do not assume identical measurement when reading the "same -60 dB bar as #748" prose.
- **TEST-premise, EVENT-gated (#1290) — but production-critical.** The QPSK marker only sounds in TEST,
  so EVENT → SKIP the whole check (no page) + clear the latch; TEST/UNKNOWN → proceed (fail-safe). The
  rig-mode gate is ORTHOGONAL to the fault-criticality axis: a silent measurement instrument means the
  NEXT production's A/V-sync can't be verified, so its FAULT is production-critical (time-bucketed
  re-ping), even though the check is only meaningful in TEST. `rig_mode_probe` is ONE cam2 ssh,
  `timeout` INSIDE `sshpass` (so a driver test's `sshpass()` function stub stays hermetic — never
  `timeout sshpass …`, `.claude/rules/win-ssh-vs-mcp.md`/#1290).
- **Production-critical TIME-BUCKETED re-ping** (owner ruling #1308): the `--dedup-key` is
  `measurement-audio-stream-<floor(now/REPING_INTERVAL_S)>` via the shared `watchdog_notify_key` on the
  notify line (the #1206 sweep `test_production_critical_watchdogs_actually_bucket_their_inline_key`
  requires the helper literally there). Allowlisted in `test_notify_dedup_key_sweep_1206.py`; recovery
  stays ONE machine-channel log line (#1206).
- **The decodability probe exists (issue 1324):** the `[4b3/8]` step decodes the mbc QPSK marker
  from a short probe recording (`marker-decodability-preflight.sh` + `qpsk_probe_decision.rs`). It is
  the only pollution test; this between-run watchdog stays a level check (SILENT vs PRESENT).
- **DETECTION ONLY** — the cure (unmute the mic / Ableton mbc channel, fix the Dante route) is a
  rig-ops call; this watchdog only pages the checklist. `require_tools` fails LOUD (python3, sshpass,
  the decision module readable, the threshold getter sourced) so a missing dependency can never SKIP
  every pass and go silent forever (#833).
- **Ships DISABLED.** The supervisor installs + live-verifies (mute mbc over WS → page → unmute →
  recovery) + enables the timer on dev1; this repo makes no box-side change.

## Verification (worktree lane)

`python3 -m pytest tests/python/test_measurement_audio_decision_1310.py` (the pure decision + CLI) +
`tests/python/test_notify_dedup_key_sweep_1206.py` (the allowlist + bucketed-key sweep); `bash -n` +
`shellcheck -S warning scripts/measurement-audio-alert-watchdog.sh`; `cargo fmt --all --check`. A
worktree-isolated lane may be blocked from a `bash -c '…source…'` / PATH-stub dry-run (#1265) — the
SUPERVISOR runs the sourced-lib dry-run driver + the `tests/harness_audio_presence_preflight.rs`
getter test at integration/CI. The meter probe's WS read has no local test path (needs a live OBS) —
the supervisor's live-verify (mute → page → unmute) covers it.

## Router entry (moved from CLAUDE.md, issue 1552)

- dev1 measurement-audio presence watchdog (#1310, PRODUCTION-CRITICAL class, umbrella #1308): between-run paging that the mbc measurement-audio chain (cam2 speaker QPSK marker → mic → mbc Ableton 10.77.7.232 → Dante → stream OBS `mbc`) reads DIGITAL SILENCE — the instrument the whole A/V-sync leg reads, silent-checked today only in-RUN by the #748 preflight so a dead chain is invisible until the next ~300 s E2E burns a cycle (release E2E 34764817477 `max_volume -91.0 dB`). Reads the `mbc` peak LEVEL off stream OBS via the `InputVolumeMeters` WS event (`measurement_audio_meter_probe.py`, NO recording/disk/mutation), classifies SILENT/PRESENT at the SAME -60 dB #748 bar SINGLE-SOURCED via `audio_preflight_default_threshold_db` (never retyped); pure `measurement_audio_decision.py` (#1199 mirror) + `measurement-audio-alert-watchdog.sh` reusing obs-watchdog-decision.sh confirm + obs-fleet.sh + rig-mode-state.sh; TEST-premise EVENT-gated like splitter-port #1290 (EVENT→SKIP, UNKNOWN→fail-safe proceed) yet production-critical (rig-mode gate ⊥ fault-criticality); TIME-BUCKETED `--dedup-key measurement-audio-stream-<bucket>` via `watchdog_notify_key` (allowlisted in the #1206 sweep), recovery log-only; SKIP=stream WS unreachable defers #1001/#732, UNKNOWN=mbc meter absent; DETECTION-ONLY (cure = unmute mic/Ableton/Dante), ships DISABLED (supervisor enables on dev1) → `.claude/rules/measurement-audio-watchdog.md` (auto-loads on its `paths:`)
