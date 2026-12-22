---
paths:
  - "vendor/**/*asrc*"
  - "scripts/av_sync_outer_loop_guard.py"
  - "scripts/av_sync_measure.py"
  - "vendor/**/RequestHandler_Inputs.cpp"
  - "tests/asrc_compensator_stamp_parity_1425.rs"
---

# ASRC bench harness (#804, epic #800 A/V-desync endgame round)

`vstack:cambox/src/asrc_bench.rs` is a PURE (default-features) closed-form simulation of two
independent free-running clock domains — it does NOT render/decode any audio or video, on
purpose (see the module's own "Rejected alternative" doc comment and issue #804's design comment,
`gh issue view 804 --comments`). Read the module doc comment first; this file only adds what a
fresh session would otherwise have to re-derive.

The full text of this rule is in `.claude/rules-reference/asrc-bench-harness.md`, which is not loaded automatically: before you change this area, grep that file for the topic, or take the line number from the index, and read that section there.

## Index of the full text (line number: section)

- 11: The mechanism, in one line
- 19: The `AsrcCompensator` trait is the seam #803 mirrors, not reuses
- 30: The EMA convergence math (closed form, don't re-derive)
- 46: TDD RED/GREEN pattern used for this module (reusable for #803/#805/#806)
- 56: #803's real per-source servo — `RealtimeAsrcCompensator` (extends this file) + the C port
  - 70: The C mirror lives in `vendor/obs-studio/libobs/media-io/asrc-compensator.{h,c}`
  - 75: Wiring gotchas hit integrating into libobs core (obs-source.c), reusable for #805/#806:
    - 77: A new `media-io/*.c` file needs the CMakeLists.txt `target_sources()` entry or it silently never compiles into libobs
    - 81: Both CI presets build with `CMAKE_COMPILE_WARNING_AS_ERROR: true`
    - 87: A function defined LATER in `obs-source.c` needs a forward declaration to be called EARLIER
    - 91: Forcing a resampler to exist for a source whose format already matches the mix
    - 100: `swr_set_compensation(ctx, sample_delta, compensation_distance)` is a one-shot RAMP, not a steady-state rate
- 109: #806's outer loop — `OuterLoopGuard` (new module, NOT an extension of the bench trait) + the C/WS/Python chain
  - 118: The full chain, five pieces, none of them the inner ASRC estimator itself:
  - 141: Gotcha: a "sliding window across process iterations" caller must NOT reload the guard from disk every call.
  - 156: The sign convention (`residual_ms > 0` → nudge `bias_ppm` UP) is a DELIBERATE, DOCUMENTED, but NOT live-validated choice
- 165: #962's windowed measurement — per-block instantaneous ppm is unmeasurable noise for small blocks
  - 180: `WINDOW_S = 1.0` was picked specifically so every pre-existing test needs ZERO changes
  - 190: Gotcha — restructuring a per-block early-return into a per-window early-return can silently break UNCONDITIONAL trailing work in the C…
  - 206: Test fixture for a synthetic small-block bursty source
- 214: #1084's estimator SWAP — the inner loop is a sliding REGRESSION now, NOT the EMA the sections above describe
  - 221: **Why the EMA was wrong.** The 1s #962 window's master time telescopes to just its two endpoint wall reads; the audio-thread scheduling…
  - 228: The new state + constants
  - 236: **FLUSH-on-level-shift** (new, no EMA analogue): a #960 rail trip OR a non-positive `master_block_s` (NTP step) FLUSHES the buffer and…
  - 242: **Lock semantics changed** (EMA locked at 5s of accrued time; regression locks at buffer SPAN ≥60s AND ≥30 points).
  - 245: The endpoint-jitter acceptance gate
  - 251: **#806 outer loop:** still present + inert (bias 0, no watchdog running on stream).
  - 254: **Lock-step anchors** for a vendored-C revert: `tests/genlock_preload.rs::vendored_source:: asrc_uses_sliding_regression_estimator_1084` +…
- 259: #1325's servo→swresample SIGN + the servo's MASTER clock — the bench's blind spot, closed
  - 266: **Master clock.** The servo's `master_block_s` now comes from `os_gettime_ns()` (the monotonic QPC clock the OBS audio MIXER thread paces…
  - 275: **Sign.** The compensator's convention (`applied<0` = slow source = STRETCH) is the RECIPROCAL of the swresample-native wrapper…
  - 282: The gate that closes the blind spot
- 298: #1335's buffer-LEVEL holding integral — the RATE loop holds tempo, a slow I-term holds the LEVEL
  - 306: **State + constants** (Rust `vstack:cambox/src/asrc_bench.rs` ↔ C `asrc-compensator.{h,c}`, numerically identical)…
  - 314: **SIGN** (the design's live 17.9. −5 ppm outer-bias test): a DEFICIT (buffer below setpoint) drives the integral MORE NEGATIVE ⇒…
  - 317: It is an I-ONLY loop on an integrator plant (the buffer), so it is MARGINALLY stable — bounded, not critically damped.
  - 324: Rust trait split (bench-only asymmetry, no C analogue):
  - 330: `buffered_ms` at the call site:
  - 337: **Lock-step anchors** for a vendored-C revert: `tests/genlock_preload.rs::vendored_source:: asrc_holds_buffer_level_with_integral_1335` +…
  - 340: C↔Rust parity is bit-identical
- 345: #1335 follow-up — the LEVEL setpoint must FOLLOW a deliberate audio sync-offset change
  - 357: Fix (Prístup 1): the setpoint FOLLOWS the offset.
  - 366: Why NOT a blanket re-capture on any placement discontinuity:
  - 374: **Bench** (`shift_level_target_holds_setpoint_after_offset_jump_1335`): lock+settle at depth L with NO hidden residual (buffer holds flat)…
  - 381: **Lock-step anchor:** `tests/genlock_preload.rs::asrc_setpoint_follows_sync_offset_1335` pins the new C decl + `.c` body + the obs-source.c…
- 386: #1335 follow-up 2 — step-tolerant regression + fast bounded level restore + a LEVEL P term
  - 397: STEP DETECTION -> RE-BASE
  - 409: FAST BOUNDED LEVEL RESTORE.
  - 415: **LEVEL P TERM.** `target_ppm += clamp(LEVEL_KP_PPM_PER_MS (0.03)*(buffered - target), +-1)` every call once locked, to damp the I-only…
  - 418: SIGN CORRECTION (load-bearing).
  - 431: Constants underdeliver the design's stated quantitative acceptance (flagged, not retuned).
    - 443: **Bench** (`vstack:cambox/src/asrc_bench.rs`, four `*_1335` follow-up-2 tests, calibrated from a measured standalone-rustc probe…
    - 451: C<->Rust parity is bit-identical
    - 456: **Telemetry:** the `asrc:` line appends `steps=%u last_step_ms=%.1f restore=%d (#1335)` AFTER the byte-identical `... integral=%.3fppm…
    - 459: **Lock-step anchor:** `tests/genlock_preload.rs::vendored_source::asrc_step_tolerant_regression_and_p_term_1335` pins the new C constants +…
- 464: #1335 follow-up 3/4 — a deliberate setpoint shift AND a sustained level error ARM the fast restore (the restore has THREE arm sources)
  - 469: Step-tolerant regression, level-corroborated
  - 471: A deliberate setpoint shift `|Δ| >= ASRC_LEVEL_RESTORE_ARM_MS` (5 ms)
  - 474: A SUSTAINED level error `|level - target| >= ASRC_LEVEL_RESTORE_ARM_ERR_MS` (12 ms) for `ASRC_LEVEL_RESTORE_ARM_WINDOWS` (10) consecutive…
  - 484: WHY follow-up 4 exists: the 18.9. 12:00 StartStream (obs.dll 52813623a, E2E rerun 35329592422 attempt
  - 485: dropped `mbc` `buffered_ms=118 → 92` and `level=100.0 → 68.4` with `steps=1 last_step_ms=-14.3` but `restore=0` — the step's timestamp jump…
  - 504: WHY follow-up 3 exists: the 18.9. 12 h acceptance series showed a +12 ms setpoint shift being worked off by the +/-3 ppm I term alone — it…
- 517: #1335 follow-up 5 — a SMOOTHED proportional term becomes the NORMAL LAW of the level loop
  - 526: `Kp` 0.03 -> 2.0, clamp +-1 -> +-`LEVEL_KP_MAX_PPM` (50 ppm)
  - 535: **New state:** `level_err_ema_ms` + `level_err_ema_seeded` (seed with the first error after capture, reset on flush/relock).
  - 538: SIGN CORRECTION on the shift (load-bearing, follow-up-2 class).
  - 548: The design's aspirational quantitative targets underdeliver at the shipped Kp=2 (flagged, not retuned).
  - 554: **Bench** (`vstack:cambox/src/asrc_bench.rs`, three `*_1335` follow-up-5 tests, calibrated from a standalone-rustc probe, deterministic)…
  - 561: **Lock-step anchor:** `Kp` 2.0 + the P-term line (`Kp * c->level_err_ema_ms`, clamp +-`ASRC_LEVEL_KP_MAX_PPM`) are pinned in…
- 569: Issue 1425 E2 slice 3 (design 6220191978) — the setpoint is the depth at lock; no absolute target, no fallback
  - 571: History (#1355 → 1367, RETIRED).
  - 578: **Why.** Once synced, nothing may move a buffer at runtime (owner, 16.10.2026).
  - 584: What ships (C ↔ Rust, numerically identical):
  - 597: **Tests:**
  - 613: Reading the `asrc:` line now:
- 617: Issue 1372 — a CONFIRMED step is paid back at 1000 ppm, not restored proportionally
  - 624: **Where:** the follow-up-2 corroboration on a re-base, now SIGNED (the buffer moved the same way as the samples, by ≥ half of them), BOOKS…
  - 636: Separate term, clamps unchanged:
  - 639: **Cleared by** a flush, a capture-rule change, and any call without a captured setpoint.
  - 640: **Held, not dropped,** while the #1367 audio-placement slew runs: obs-source.c calls `asrc_compensator_set_step_recover_hold(&source->asrc…
  - 643: **Bench:** `vstack:cambox/src/genlock_wall_step_bench.rs` (per-callback `mbc` plant, 1 ms bursty delivery, the logged 44 ms gap): the level…
  - 646: **Parity:** `tests/asrc_compensator_parity_1367.rs` traces `rec=` / `recp=`; the step scenario must show a −1000 ppm payment AND a held…
- 654: Issue 1367 — the level loop reads the per-window MEAN, not the window-closing reading
  - 656: **Why:** the mixer drains the input buffer in 1024-sample ticks (21.33 ms), so one `buffered_ms` reading lands at a random point of a ~21…
  - 661: **What changed:** every call's `buffered_ms` is summed into the open window (`window_level_sum_ms` / `window_level_count`, reset with the…
  - 670: **Bench** (`*_1367`): `run_tick_sawtooth_1367` is the first per-CALLBACK level bench — a +20 ppm source, 128-sample callbacks, a physical…
  - 678: C↔Rust parity is now a COMMITTED gate:
  - 687: Known, harmless side effect:
  - 694: Review-round additions (same branch):
  - 701: **Lock-step anchor:** `tests/genlock_preload.rs::vendored_source::asrc_level_loop_reads_the_window_mean_1367` (fields…
- 707: Issue 1367 (design 5845361166) — the TIMECODE mode: a timecode-placed source is judged by its stamp
  - 709: **Why.** The resolume `sp-*` inputs (SongPlayer over NDI) carry their audio at the NDI timecode (the pairing's `audio_hold=timecode`).
  - 717: **What.** One mode, set per packet by the ingest (since issue 1425 `genlock_audio_asrc_placement`: the timecode hold, or a directly stamped…
    - 732: **The error** = actual landing (buffer end when appended, the placed timestamp when placed) − the RAW-stamp intended landing…
    - 738: **The rate** = the regression fed the STAMP advance (raw stamp + the live wall→mono offset) between two APPENDED packets as master and the…
    - 743: **Order in the ingest:** `set_timecode` right after the hold is decided (before the PLACE / sync-offset / fold shifts, which are no-ops in…
  - 747: **Bench** (`vstack:cambox/src/asrc_timecode_bench.rs`, crate-level test module): the OBS ingest replayed step for step (snap, >2 s reset…
  - 762: **Parity + mutation.** `tests/asrc_compensator_parity_1367.rs` scenario `tc` (a closed-loop placement-error plant) — skip booked and paid…
  - 771: Reading the `asrc:` line.
- 779: Issue 1381 — a PLACEMENT restarts the timecode level loop; a jump beyond the owed cap is PLACED
- 804: Issue 1425 round 2 (design 6206822792) — the STAMP basis books a placement jump only once confirmed
  - 812: **The candidate** (`PlacementJudge` in `vstack:cambox/src/asrc_bench_timecode.rs` ↔ the `place_cand_*` fields): opens when the placement…
  - 819: **The booking:** the median of the newest ceil(n/2) errors (a ring of `PLACE_CONFIRM_RING` = 256, stable sort, an even count averaged)…
  - 825: **Dropped:** a basis change, a placement (its own error may open a new one), an observe without a capture or outside the mode.
  - 827: **Tests:** `vstack:cambox/src/asrc_bench_stamp_confirm_tests.rs` (a `#[path]` child of the timecode module)…
  - 833: **Mutation (47/47):** the C mutants run against one compiled test set with `CARGO_MANIFEST_DIR` at a scratch tree (the C is read at run…
- 836: Router entry (moved from CLAUDE.md, issue 1552)

<!-- rules-split 2815e78f 478a1ec9 4b953b29 9ce6bc9e 8152feb4 e7640ed9 b2cbcf19 599449c8 17e09ff0 9bf8e0ab 96694161 eebe1de9 b6d8fdef dad3fcab f78a6401 e5e8099f 7309098b 02601b4b 266080ca ff9b7026 9a4b7c5c -->

## Newest sections, in full

## Issue 1367 (design 5845361166) — the TIMECODE mode: a timecode-placed source is judged by its stamp

[… the earlier parts of this section are in the reference file]

**Parity + mutation.** `tests/asrc_compensator_parity_1367.rs` scenario `tc` (a closed-loop
placement-error plant) — skip booked and paid at −1000, a held payment, a dup booked (+1000), a
placement dropping what is owed, a no-op shift, a mode flip, a pre-capture skip (inert), a 12 ms
stamp jump under the half-packet band that re-bases (never booked). 14/14 scratch C mutants diverge (with the `tce` open-loop edges: no fallback, one count at the cap)
(compile the parity test ONCE with `CARGO_MANIFEST_DIR` at a scratch tree holding the media-io
`.c/.h` + `util/c99defs.h`, then swap the mutated `.c` in and re-run the same binary — the C is read
at run time). Wiring: `tests/genlock_audio_timecode_placement_1367.rs::the_timecode_asrc_reads_the_raw_stamp_placement_not_arrival_1367`,
`tests/genlock_preload.rs::asrc_timecode_mode_judges_the_placement_not_arrival_1367`, both pwsh gates.

**Reading the `asrc:` line.** It ends `… recover_ms=%.1f (issue 1372) timecode=%d place_jumps=%u
last_jump_ms=%.1f (issue 1367)`. With `timecode=1`, `level=` / `level_avg=` are the placement error
in ms (≈ 0 healthy), `target=` is 0 minus what is still owed, `estimated=` follows the stamps (≈ 0
on a correct sender, NOT the arrival pacing), `steps=` counts rate re-bases and `place_jumps=` the
booked placement jumps. A `place_jumps=` rising with no `stamp_gap=` on the video audit points at
the audio stamps alone; pairs of opposite `last_jump_ms` around a date step are the sender/receiver
step skew and net to ~0.

## Issue 1381 — a PLACEMENT restarts the timecode level loop; a jump beyond the owed cap is PLACED

The 100 ms owed cap (`STEP_RECOVER_MAX_MS`) is right for a real sample loss. A wall step read as
placement error is different (682 ms on 29.9.2026, see `genlock-audio-pairing.md`, issue 1381). It
overflowed the cap, and the excess went into the 10 s smoothed error. Each later placement then
re-booked a phantom jump against that stale error: `place_jumps` 0 → 180 → 468, the target walked
−100/−44/−56/−68, restore=1 armed. Two compensator pieces, mirrored C ↔ Rust (`asrc-compensator.c`
↔ `vstack:cambox/src/asrc_bench_timecode.rs`):

- **Piece 1, re-seed.** `observe_placement(placed = true)` drops what is owed, clears the restore,
  the sustained-arm count and the open window's level sum, and books the placed packet's own error
  against the fresh setpoint. It then re-seeds `level_err_ema_ms` to that error (minus the target).
  No `level_err_ema_seeded = true` is written: a placement is observed only on a captured setpoint,
  and the capture already seeded the EMA.
- **Piece 3, backstop.** `asrc_compensator_place_beyond_cap` (Rust `place_beyond_cap`) is inert
  outside timecode mode or before capture. It returns true when a packet's jump clears the band and
  `|owed − jump|` would pass the cap. The ingest then PLACES that packet (one counted placement)
  instead of appending it and booking only part of it. It runs only outside a skew hold.
- **The two-clock benches** (the wall step, the relabel, the pending relabel and its slices) moved to
  `asrc-timecode-step-bench.md`.
- **Parity** (`tests/asrc_compensator_parity_1367.rs`): `tcs` = the skew, the placement, the
  backstop probes (also on a LOCKED arrival-mode servo). `tcw` = 5 s of skew, the placement, then
  8 s of a 15 ms error that must NOT arm the restore, which proves the sustained count restarts at
  the placement.

## Issue 1425 round 2 (design 6206822792) — the STAMP basis books a placement jump only once confirmed

The compensator now takes the BASIS as its one mode input: `set_basis(AsrcBasis)` ↔
`asrc_compensator_set_basis(c, int)` (`ASRC_BASIS_ARRIVAL|TIMECODE|STAMP`, values pinned equal to
obs-source.c's `GENLOCK_AUDIO_ASRC_BASIS_*` by the parity test). `timecode` is derived from it;
`set_timecode(bool)` is a wrapper the issue-1367 scenarios and the timecode bench keep using. A
basis change drops an open candidate; a placement-judged-flag change also flushes, as before.

- **The candidate** (`PlacementJudge` in `vstack:cambox/src/asrc_bench_timecode.rs` ↔ the `place_cand_*` fields):
  opens when the placement error leaves the band (max(half a packet, 10 ms)) around the reference =
  setpoint + the smoothed error AT THE OPEN; is dropped the moment the error comes back inside
  (judged against the same reference); beyond the band with the other sign it restarts with that
  sign; confirms at `PLACE_CONFIRM_MS` (1000) of source audio (the sum of the packets' durations)
  AND `PLACE_CONFIRM_PACKETS` (8). 375 packets of 128 samples sum to 999.99999 ms in floating point,
  so the 376th confirms (tests count with the same sum, `packets_to_confirm`).
- **The booking:** the median of the newest ceil(n/2) errors (a ring of `PLACE_CONFIRM_RING` = 256,
  stable sort, an even count averaged) minus the reference at the open, through the shared capped
  `book_jump_ms` / `asrc_book_jump_ms`. When it books, the smoothed error goes BACK to its value at
  the open: the 10 s EMA took part of the jump during the window, and left there it would be paid by
  the P term over ~500 s instead of at 1000 ppm (a real 44 ms loss would come back ~12 min late). A
  median inside the band, or a booking the owed cap refuses, books nothing and restores nothing.
- **Dropped:** a basis change, a placement (its own error may open a new one), an observe without a
  capture or outside the mode. The timecode basis books at once, byte-identical.
- **Tests:** `vstack:cambox/src/asrc_bench_stamp_confirm_tests.rs` (a `#[path]` child of the timecode module);
  `tests/asrc_compensator_stamp_parity_1425.rs` (the real asrc-compensator.c vs the authority: `st` a
  closed-loop stamp plant with stalls, a loss, a duplicate, an excursion, a sign flip, a placement, a
  stamp → timecode → stamp change and a leave of the mode; `str` the ring / even median / packet
  gate; `stx` the edges the first mutation run left alive: a window close inside a candidate, a lost
  capture, a placement, a median inside the band against a paying setpoint, a cap refusal).
- **Mutation (47/47):** the C mutants run against one compiled test set with
  `CARGO_MANIFEST_DIR` at a scratch tree (the C is read at run time).

## Router entry (moved from CLAUDE.md, issue 1552)

- ASRC bench harness (two-clock-domain simulation, the `AsrcCompensator` seam #803 mirrors, EMA convergence closed form, the RED/GREEN stub-then-restore TDD pattern, #804) → `.claude/rules/asrc-bench-harness.md` (auto-loads on its `paths:`)
