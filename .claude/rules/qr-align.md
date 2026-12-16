---
paths:
  - "scripts/qr_align_pins.py"
  - "scripts/lib/qr-align.sh"
  - "tests/python/test_qr_align_pins_1003.py"
  - "tests/python/test_qr_align_tail_1160.py"
  - "tests/harness_qr_align_step_1003.rs"
  - "tests/python/test_n2_grid_consumers_1367.py"
---

# Floor-3 per-run camera auto-align (`qr_align_pins.py`, the [4i/8align] E2E step) — #1003

Production camera alignment is a per-run AUTOMATIC process (owner rework, 2026-08-20): measure the
simultaneous painter-QR spread across the on-air strih inputs → floor-3 pins → apply → RE-MEASURE →
FAIL if it cannot align. It is `recording-e2e.sh`'s BLOCKING `[4i/8align]` step. The prior deep-pin
model (90/160/184) was owner-REJECTED and REVERTED — never re-derive absolute depths.

## The signal is `gen_ts_ns` + `t_send`, NOT `frame_id × fps`

- The painter QR is `P{run_id}.{frame_id}.{gen_ts_ns}.{crc32}` (`vstack:cambox/src/probe/payload.rs`). ONE camera
  is optically split to every box, so at a SIMULTANEOUS barrier `GetSourceScreenshot` each strih
  input decodes a DIFFERENT painter frame; **`gen_ts_ns` (the painter's own per-frame timestamp,
  identical across boxes for a given frame) is the EXACT, frame-rate-independent latency signal** —
  a box showing an older `gen_ts_ns` is more delayed by that ns difference. Do NOT convert
  `frame_id` to ms via an assumed fps (the dual-QR is ~2 ids/frame @60fps ≈ 8.33 ms/id — a wrong
  33.3 ms/id assumption inflates deltas ~4×; use `gen_ts_ns` directly, keep `frame_id` only for the
  spread-≤1 parity gate).
- **`t_send` compensation (borrowed from `mv-skew-measurement.md`)**: the barrier equalizes the
  request-SEND instant, but the graphics thread serializes the renders, so a later-served camera
  latches a NEWER frame. `round_deltas` computes `latency_i = t_send_i − gen_ts_i` and is
  **cross-clock-safe**: `gen_ts` is the painter's clock, `t_send` is dev1's, so it only ever takes
  SAME-clock DIFFERENCES (`gen_ts_i − g0`, `t_send_i − t0`) — the cross-clock offset cancels, exactly
  as `mv_skew_snapshot.skew_sample_ms` does. Source order is also rotated per round.

## The floor-3 model + the two bounds

- **ADDITIVE pins (#1253 — corrects the #1161 formula; the FIFO is `present_age = transport + pin`).**
  `m_i = current_pin_i − latency_i`; the OLDEST-present (min-delta) camera anchors to its current pin
  (floor 3 after the reset). Every YOUNGER camera is pinned to `round(current_pin_i + pure_delta_i)` —
  its CURRENT pin plus the RELATIVE present-age gap it must add to match the oldest — so the additive
  FIFO delays it into parity. The pre-#1253 formula pinned `round(arrival_floor_i + pure_delta_i)` (an
  ABSOLUTE present-age target), which OVERSHOT because the FIFO is `transport + pin`, not
  `max(pin, transport)` (run 1899055119: `post ≈ pre + pin_delta` — see the #1252/#1253 section
  below). Still RELATIVE-only in effect (the younger cameras reach the OLDEST present age — no net
  latency beyond the physical transport, never the rejected 90/160/184 absolute depth). The arrival
  floors are still fetched, but now ONLY to budget-check the RESULTING present age
  (`arrival_floor_i + delta_i`) against the 94 ms ceiling, never to compute the pin.
- **Two SEPARATE bounds, both hard, neither ever widened:**
  - The SPREAD sanity `--max-delta-ms` (default `DEFAULT_MAX_DELTA_MS = 66` ms ≈ 2 frames) — the
    cross-camera delta (max−min). MUST stay BELOW the owner's "94 ms between identical cards is
    nonsense". A delta above it = a degraded/underrun card → FAIL, naming the SLOWEST (likely-degraded)
    camera, not a healthy fast one. UNCHANGED by #1161; runs FIRST.
  - The ABSOLUTE achievable-latency ceiling `--max-abs-latency-ms` (default `DEFAULT_MAX_ABS_LATENCY_MS
    = 94` ms, the owner's 94 ms line) — a floor-aware target (`arrival_floor_i + delta_i`) above it =
    the transport floor is too high to align within budget → `floor_aware_pins` FAILs LOUD per-camera
    ("cam3 arrival floor 66ms + delta 33ms = 99ms > bound 94ms — investigate the transport floor, do
    NOT raise the bound"). Never deep-pins, never widens the bound.

## Gate interactions + set membership (both cost a review round)

- **The `[4h/8]` #893 active-floor gate is MUTUALLY EXCLUSIVE with `[4i/8align]`** (`QR_ALIGN != 1`
  in the #893 condition). Both enforce "slowest camera at 3 ms"; if floor-3 floors cam4, no
  ACTIVE-set camera is at 3 and the NEXT run's #893 would abort. `[4i/8align]` owns the floor when on.
- **Since issue 1413 `CAMERA_ALIGN_SET` = cam3 + every strih-routable member of
  `CAMERA_ACTIVE_SET`** (`camera_align_default`, camera order; SNV default `cam3 cam5`). The
  unconditional cam4 below is history: cam4 moved to Poprad, and nothing on-air stays outside the
  measured set.
- **`CAMERA_ALIGN_SET` was a deliberate SUPERSET of the ALIGNABLE part of `CAMERA_ACTIVE_SET`**
  (on-air alignment incl. cam4, which the measurable E2E sweep excludes) — with ONE named
  exclusion: **cam2 (the projection probe) NEVER derives into the align set** (issue 1216,
  2026-08-28). cam2's grabber captures imag-nb's HDMI output, so its painter-QR view arrives
  through painter → cam1 camera → strih → imag → HDMI → grabber — structurally ~8 painter ids
  (~130 ms) behind the direct splitter family; the floor-3 MUTUAL align cannot equalize it by
  design, and its bimodal decode (twice-rescaled optical image, 4/17 rounds) flips the measured
  spread 2-3 ↔ 6-9 ids so the stability criterion fails (run 33166543288's 'unstable' abort).
  The aligner also drops acked-OFFLINE boxes via
  `camera_align_ndi_sources_excluding_csv "$PREFLIGHT_EXCLUDED_CAMS"`, so a wedged/acked cam4 cannot
  abort the whole run. Never a literal cam range (`camera-active-set.md`).
- **DOMAINS the aligner never crosses**: strih per-source pins ONLY. The stream `NDI 2ME PGM` hold
  (operator A/V-align domain) and imag's 3 ms floor are never in the align set; `--pins` refuses an
  underscore/imag-floor-sentinel key.

## Reuse, and tests

- Reuse `mv_skew_snapshot.parse_payload`/`tick_map`/`dominant_run_id` (CRC-validated decode) and
  `apply_latency_pins.apply_pins` (read-back-verified, fail-loud writer) — the aligner imports
  `apply_pins` DIRECTLY (it does NOT shell out to `--pins`; that is the manual runbook path).
- Pure functions are tested with pytest + fake WS (no rig); the live barrier/decode/apply needs a rig,
  validated by the supervisor. The revert left DANGLING tests asserting the deep pins
  (`test_apply_latency_pins TestPromotedBaseline`, the `test_latency_pins_verify` drift fixture) — a
  baseline-VALUES change (either direction) MUST update those fixtures in the same change.

## The burn QR shares the painter's EXACT wire format — exclude burn run_ids (#1159)

Under E2E the `[4i/8align]` step runs AFTER the measurement burns are added (`[4b/8]`
`obs_burn_filter.py add`), so every barrier screenshot carries the painter dual-QR **and** the
per-source burn QR. The burn (`vendor/distroav/src/ndi-burn-filter.cpp`) emits its QR in the
**BYTE-IDENTICAL** painter wire format `P{run_id}.{frame_id}.{gen_ts_ns}.{crc}` — it differs ONLY
in `run_id` (a fixed per-node id derived from the host role: **strih=911002 on EVERY strih input**,
stream=911004, imag=911003, plus per-camera capture burns — the full set is
`NODE_BURN_RUN_IDS` = 911001-911012, mirrored in `qr_align_pins.py` from
`vstack:cambox/src/probe/recording.rs::NODE_BURN_RUN_IDS`). So `parse_payload` accepts a burn as a valid painter
payload; a "filter by payload SHAPE" cannot tell them apart — **the discriminator is the run_id.**

Two defects both followed from this (fixed #1159):
- **run_id auto-detect picked the burn.** The strih burn 911002 is present on all on-air inputs,
  so it TIES the painter on screenshot-count, and `mv_skew_snapshot.dominant_run_id` breaks ties to
  the **SMALLEST** id — 911002 << the painter's ~1.8e9 epoch — so the burn won. Combined with cv2's
  flaky multi-QR decode (it intermittently drops the burn on some shot every round), the chosen
  (burn) id was absent somewhere every round → "0 fully-decodable measurement rounds". Fix:
  `painter_run_id()` strips `NODE_BURN_RUN_IDS` before delegating to `dominant_run_id`.
- **The decode recovery-ladder guard was fooled.** `decode_qr_texts`'s `any(t.startswith("P"))`
  guard treated a decoded burn as "painter found" and skipped the upscale/threshold pass that would
  still recover a missed painter. Fix: `has_painter_payload()` (parse + non-burn run_id).
- `pick_painter_tick` also excludes burn run_ids (defense in depth).

**mv_skew_snapshot's `dominant_run_id`/`tick_map` were left UNTOUCHED** — the burn-exclusion lives
in `qr_align_pins.py` only (scope). If mv-skew is ever run WHILE measurement burns are ON, it has
the same latent bug and would need the same `painter_run_id`-style exclusion.

**cv2 multi-QR decode is genuinely flaky** — with 3 QRs in a frame it drops symbols
non-deterministically (measured: the burn missed on ~1/12 shots; larger QRs missed MORE, not less).
So a composited-image test CANNOT be a reliable RED; the deterministic reproduction is a **pure
`ticks_from_raw()` test over synthetic decoded-text lists**. A composited painter+burn PNG decoded
through cv2 is fine as a GREEN integration proof (the painter itself decodes reliably), but assert
the burn genuinely coexisted (`burn_seen`) so the test still exercises the condition.

**FAIL diagnostics:** every abort path now prints `format_round_table()` (round × camera decoded
frame_id, `--` = undecoded, per-camera `decoded N/R`) so the operator can tell undecodable from
unstable-spread from one-dead-camera. Since #1160 it takes an optional `tail_start` and marks the
STABLE-TAIL rounds used for the verdict with a `tail` column (2-arg callers get the old format).

## Measure to a STABLE TAIL, never the convergence transient (#1160)

The rig backlog (issue 1145) drains at ~0.3 frame/s, so a fresh restart / receiver reconnect / burn
toggle in the earlier E2E steps leaves a camera MINUTES over the align bound while it catches up. The
OLD aligner measured a FIXED 9-round window and medianed the WHOLE window → it judged the transient
(spreads decaying 10,10,11,12,9,9,9,7,2 id → median 9, worst delta 75 ms > the 66 ms sanity bound →
abort) though steady state was ≤2 id seconds later. **Never judge a fixed window of a converging
system.**

- `measure_stable_tail()` (replaced the fixed-count `measure_rounds`) loops barrier rounds until the
  last **K** (`--stable-tail-rounds`, default 3) rounds are MUTUALLY stable, then judges the STABLE
  TAIL only. "Mutually stable" = the tail spreads' **max−min ≤ `--stable-tol-ids`** (default 1, the
  tight CLEAN band) — the pairwise form, which subsumes the ticket's "round-to-round ≤1" AND rejects a
  slow monotonic ramp (spreads 1,2,3 have round-to-round ≤1 but max−min 2 → still diverging →
  correctly not stable).
- **OUTLIER-TOLERANT since #1161 (the measurement-window robustness lane).** A HEALTHY rig with no
  convergence transient is stationary noise around a center (2-3) with occasional near-band 4/5/1
  blips; the width-1 band kept truncating the suffix on every blip, so the tail formed late and the
  window ended before 5 clean rounds accrued (a healthy rig wrongly FAILED, live E2E 32568491541 —
  spreads `[2,3,2,3,4,3,5,1,3,3,1,3,1,2,2,3,1,2,2,4,1,3,2,2]`, tail only 3). Fix (`_stable_tail`): a
  round that widens the CLEAN band beyond `--stable-tol-ids` is a SKIPPABLE outlier (the span
  continues across it, it never extends the band and never counts as a clean round) iff BOTH
  (a) MAGNITUDE — within `--stable-outlier-tol-ids` (default 2) of the clean band (a near-band blip /
  measurement-cadence hiccup, NEVER a far convergence transient or a large swing); and (b) COUNT —
  after skipping, outliers stay STRICTLY FEWER than clean rounds (the in-band core stays the
  majority). A far/over-budget outlier or a non-FULL round STOPS the walk. `_stable_tail_start` is now
  a thin wrapper over `_stable_tail` (one algorithm, no mirror-drift).
- **Stop decision (`measure_tail_status`, PURE):** stability is judged over the maximal contiguous
  span of **FULL** rounds (a decode-miss round breaks the span — `_stable_tail`). Then:
  (a) tail already at parity (median spread ≤ the ≤1-id gate, ≥ `min_parity_rounds` rounds) →
  `converged-aligned`, PASS fast on just K clean rounds; (b) tail stable but NOT at parity AND ≥
  `min_valid_rounds` (5) **CLEAN** rounds → `converged-stable`, re-derive floor-3 from the tail;
  (c) stable but < min_valid CLEAN rounds → `stable-need-more`, keep measuring. **K=3 < min_valid=5 by
  design:** the cheap already-aligned confirm needs only 3, but the re-derive path keeps measuring to
  accumulate 5. **`min_valid` is judged on the CLEAN (in-band) count, NEVER the span length** — an
  outlier round never counts toward the 5, so the LENGTH strictness is unchanged; each gate (66 ms
  sanity, ≤1-id parity, min-valid/parity rounds) is applied UNCHANGED to the tail.
- **Bounded (`--measure-budget-s` ~150 s + `--max-measure-rounds` 40, extended by #1161):** sized from
  the data — a late tail (~r21 on the live run) plus a possible issue-1145 backlog transient need room
  for a transient-drain + 5 clean rounds (~3.75 s/round). A rig that never stabilizes (a
  degraded/over-rate grabber, a sawtooth ±5-11 whose swings are magnitude-rejected, a near-band
  high-frequency 2-cycle whose outliers are count-rejected) still FAILS within the bound with the full
  table printed. The verify (post-apply) re-measure is stable-tail too, so a pin-change transient is
  not re-caught.
- **Wiring:** `qr-align.sh` remaps `QR_ALIGN_ROUNDS` → `--max-measure-rounds` and adds
  `QR_ALIGN_BUDGET_S` → `--measure-budget-s`. The ~90 s bound is INTERNAL to the python, so the E2E
  step needs no outer `timeout` and `recording-e2e.sh` is UNTOUCHED (its static anchors stay intact).
- Tests: `_stable_tail` / `_stable_tail_start` / `measure_tail_status` are PURE (no rig);
  `measure_stable_tail` + the `align()` flow are tested against a monkeypatched `barrier_screenshot`
  (`tests/python/test_qr_align_tail_1160.py` — incl. the #1161 outlier-tolerance + extended-window
  cases: the exact live 24-round sequence converges-stable, a lone near-band blip is skipped not
  reset, and the sawtooth / [10,3] / [1,3] / ramp / backlog regressions still FAIL).

## A pin BELOW the arrival floor is inert — pin ABOVE it (the floor-aware fix, #1161)

> **CORRECTED by issue 1253 — the FIFO is ADDITIVE (`present_age = transport + pin`), NOT
> `max(pin, transport)`.** This whole section's max-model premise (a below-floor pin is "inert", so
> the aligner must pin ABOVE the arrival floor via the genlock-C ACQUIRE frame-mover) was a
> MISDIAGNOSIS. Run 1899055119 proved `post ≈ pre + pin_delta`: EVERY pin adds hold, so `floor + delta`
> is NOT inert and writing an absolute `arrival_floor + delta` target as the pin OVERSHOOTS. The live
> plan is now the additive `new_pin_i = current_pin_i + delta_i` (arrival floors kept ONLY for the
> budget check). The text below is retained for the #1161 history + the two-phase reset + partial-audit
> fallback mechanics (all still used); read the pin FORMULA + the FIFO model from the #1252/#1253
> section, not from the max-model claims here.

The genlock FIFO is `latency = max(pin, transport)`, NOT `pin + transport`. So raising a source's
`genlock_latency_ms` moves the presented frame ONLY when the new pin exceeds that source's arrival
TRANSPORT floor (how old frames already are when they reach strih). In the transport-dominated regime
the live rig sits in — frames arrive ~59-66 ms old (head_skew 76/59) while the cross-camera deltas
are ~1 canvas frame — the OLD `floor(3) + delta` plan (≈ 3-50 ms) lands BELOW the floor, so it is
structurally INERT: the FIFO cannot present a frame younger than what arrived, and a reserve below the
arrival edge has no leverage (live E2E 32556463012: cam3 17→50 read-back OK, frame did not move).
This is NOT a settle-time issue and NOT fixable by the rejected wall-clock frame-grid pin (issue 1003,
2026-08-17/18/20).

**SUPERSEDED for the strih cameras by issue 1367 slice D1 (`genlock-n2-grid-conveyor.md`).** An N>=2
source presents `grid_floor(T − 50 ms − pin, canvas / N)`: the presented age is a pure function of the
pin (66.7 ms at pins 1-16, +16.7 ms per source interval of pin), independent of the arrival lag while
it stays inside the budget. The #1161 ACQUIRE bracket below was removed as dead code with the N>=2
boundary conveyor. **FIXED by slice D1b (design 5881031249)** — the `arrival_floor + hold` model
was stale on the grid (the audit head is always one source frame older than the target, every camera
read ~86 ms, a one-frame hold read 103 > 94 = BUDGET_BOUND). Now, for an input `--strih-log`
confirms as a D1 grid input (`scripts/genlock_n2_grid.py`: `n2_early=` on every audit line + N ≥ 2):
- its arrival floor is the grid twin's present age of the pin (66.7 at pin 3), not latency + skew;
- the hold is rounded to the NEAREST whole source frame k and the pin is `pin_for_frames(current, k)`
  (a relative step of one source interval = one frame, checked through the twin) — a raw
  `current + hold` moves a pin-position-dependent number of frames (pin 3 + 13 ms moves none);
- the budget tests the RESULTING present age at the planned pin: one frame at pin 3 → pin 20, 83.3
  ≤ 94, planned; two frames → 100 > 94, BUDGET_BOUND with the honest `66.7 + 33.3 = 100` arithmetic;
- the result names `n2_grid_inputs` and keeps the head skew as `n2_grid_head_skew_ms` (the labelled
  arrival-lag diagnostic). `qr-align.sh` passes its `qr-align-strih-<RUN>.log` (to the plan AND to
  `--floor-samples-ok`); each fetch try writes `.part` files and promotes the log + JSON together, so
  a failed re-fetch never leaves a JSON paired with a truncated window. An explicit
  `QR_ALIGN_JITTER_JSON` takes only `QR_ALIGN_STRIH_LOG`. No log / a pre-D1 log (no `n2_early=`) /
  an N==1 input = the old arithmetic byte-for-byte (golden outputs of both real pre-D1 fixtures);
- the issue-1253 `samples < 3` phantom guard is a HEAD-SKEW guard: a grid input keeps its twin
  floor in a thin window (its age is the pin's, exact from one line). Dropping a faster grid camera
  sent `align()` to the budget-unchecked floor3 plan (`3 + 33 = 36` → 100 ms, over the ceiling).

**What it does NOT change at pin 3 (a finding for the main, 5881164769):** the 94 ms ceiling leaves
room for exactly ONE extra frame, and in the full `align()` flow the #1252 quantum gate runs first —
a spread under 25 ms (one frame) is `already-aligned-quantum`, a spread of 25 ms or more rounds to ≥ 2
frames = 100 ms = BUDGET_BOUND. So the planner plans the one-frame case (pinned at
`floor_aware_partition`, `tests/python/test_n2_grid_consumers_1367.py`), but the flow never applies a
pin at pin 3 until the quantum gate or the ceiling is revisited for the grid (pre-D1 it was
budget-bound for every spread of 25 ms or more too).

(Historical, pre-D1.) **The frame-mover LANDED (sibling genlock-C, `genlock_relock_acquire_should_hold` in
`vstack:rig/core/src/genlock_backlog.rs` + `vendor/obs-studio/libobs/obs-source.c`):** on a pin RISE the setter zeroes
the conveyor boundary to force a bounded re-acquire, and the ACQUIRE branch (N>=2) HOLDs until the
oldest queued frame ages to the raised reserve, then re-anchors via the history-anchored
`genlock_relock_select_nearest` (a fail-open cap prevents a new hold-collapse). It moves the frame
ONLY when the reserve sits ABOVE the arrival floor — so the aligner MUST compute above-floor pins.

**The aligner's floor-aware fix (#1161, `scripts/qr_align_pins.py`):**
- **Absolute floor from the strih genlock audit, NOT the painter QR.** The painter-QR `gen_ts` is
  CLOCK_REALTIME (painter box, DanteSync-synced) while dev1's `t_send` is CLOCK_MONOTONIC — cross-clock,
  so painter-QR gives only RELATIVE cross-camera deltas, never an absolute floor. `arrival_floors_from_jitter`
  reconstructs each source's `latency_ms + mean_head_skew_ms` from `genlock-jitter-report --json` (the
  pin's own DanteSync-synced OBS clock — comparable to the pin), reusing
  `prerecord_phase_calibrate.measured_by_camera` (no re-implementation). `qr-align.sh` fetches it into
  `--jitter-json` (best-effort — see below).
- **The audit "arrival floor" is the PRESENT AGE `max(pin, transport)`, NOT the raw transport — so it
  is only a true transport from an UN-PINNED start.** Pins PERSIST across runs; a prior aligned run
  leaves them elevated (`{3,66,66,66}`), so run 2+ would read pin-HELD ages, not transports (review 🔴).
  Hence the **TWO-PHASE RESET (`qr-align.sh` PHASE 0 → `qr_align_pins.py --reset-to-floor` /
  `reset_pins_to_floor`):** reset every align pin to the floor, settle so the genlock sheds DOWN to the
  transport, then RE-FETCH the audit (scoped to ONLY the post-settle log lines — the [4g/8]
  Correction-2 line-count discipline, never a blind `-Tail` that averages `latency_ms` across two pin
  regimes) so the floors are TRUE transports and the SLOWEST returns to pin 3 EVERY run (the owner's
  floor-3 doctrine, preserved). The count + since-line fetches go through the shared platform-resolved
  `strih_log_line_count` / `strih_log_since_line` (`scripts/lib/strih-log-read.sh`, issue 1360 — before
  it, a Linux strih-snv read empty and the audit was skipped every run), `timeout`-bounded inside it. `QR_ALIGN_RESET_SETTLE_S` / `QR_ALIGN_AUDIT_WINDOW_S` tune the waits.
- **`floor_aware_pins(arrival_floors, deltas, floor_ms, max_abs_latency_ms, current_pins)`:** the slowest
  (min-delta) camera → `floor_ms` (inert, stays at its natural floor); every faster camera →
  `max(floor_ms, round(arrival_floor_i + pure_delta_i))` (its floor + the PURE present-age hold it must
  add — `deltas` come from `round_deltas` over ZERO pins so the cross-clock offset still cancels; the
  `max(floor_ms, …)` clamp never emits a sub-floor pin), which sits ABOVE its floor so the genlock-C
  frame-mover engages. FAILs LOUD per-camera when a target exceeds `max_abs_latency_ms` (94), and when
  a faster camera has no arrival floor (never a fabricated floor). `current_pins` is a belt-and-suspenders
  for a DIRECT (no-reset) call: a pin-dominated co-slowest (current_pin ≥ its present age → held by its
  OWN pin, true transport unobservable below) is NOT torn down to the floor (that would drop it to that
  lower transport → misaligned); it keeps its pin. On the reset path every pin is at the floor, so this
  never triggers and the true slowest floors correctly. Pins reach the SLOWEST's NATURAL floor only — no
  net latency beyond the physical transport, never the rejected deep 90/160/184.
- **The SPREAD sanity gates the PURE present-age deltas when floors are available** (`sanity_ok(pure_deltas)`),
  same 66 ms bound — the pin-FOLDED `deltas` over-read by ~the pin elevation from a pinned steady state
  and would spuriously FAIL a legit drift as a "degraded grabber" (review 🔴); the folded-delta sanity
  stays for the no-floors fallback (unchanged there).
- **A PARTIAL audit degrades gracefully, never a hard abort (review 🟡):** if a FASTER camera is missing
  its floor, `align()` falls back to the (inert-prone) floor+delta plan with a loud warning (the verify
  re-measure still FAILs a genuine misalignment) — a partial fetch must never be strictly worse than no
  fetch.
- **Off-parity attribution splits by which plan ran.** If above-floor pins were applied (jitter JSON
  present) but the re-measured tail STILL stays off-parity → `floor_aware_stuck_abort_reason` (the
  genlock-C frame-mover did not engage: its build is not deployed on strih, or the transport floor
  shifted mid-run). If no arrival floor was available (fallback floor+delta, possibly below-floor) →
  the pre-fix `hold_inert_abort_reason` (`pins_requiring_more_hold` + `format_pin_apply_report`).
  Either way parity tolerance is NEVER widened — the run FAILS the owner's same-frame bar. The verify
  re-measure is the live acceptance instrument; a wrong computed pin still FAILS it.
- **Best-effort reset+fetch → graceful fallback.** When `qr-align.sh` cannot run the reset+audit
  (standalone call with no `strih_log_line_count`/`PROBE_BIN_DIR`/`OUTDIR`, a reset failure, an unreachable log,
  no audit lines), the aligner falls back to the (inert-prone) floor+delta plan with a loud WARNING
  rather than aborting — so a missing audit degrades to the pre-fix behavior, never a hard stop. The
  normal E2E path runs the reset+fetch for the actual floor-aware fix.
- **Tests:** `arrival_floors_from_jitter`, `floor_aware_pins` (incl. the clamp + don't-tear-down),
  `floor_aware_stuck_abort_reason`, `reset_pins_to_floor`, and the align() flow (a FIFO-modelling
  barrier: #1253 additive present_age = transport + pin; pinned-state sanity + partial-audit fallback) are
  pure/monkeypatched — `tests/python/test_qr_align_pinapply_1161.py`. The `qr-align.sh` two-phase
  reset+fetch is best-effort bash (verified by `bash -n` + shellcheck + a 3-case reset/arg smoke; the
  live reset+fetch is supervisor-verified on the rig).

## Three outcomes for a STABLE tail — WITHIN-BUDGET aligns, UNSTABLE/degraded FAILs, BUDGET-BOUND soft-releases (#1161 final lane / issue 1168)

Once the tail is proven STABLE and within the 66 ms spread sanity, the floor-aware plan has THREE
outcomes, not two. The split lives in `align()` via the pure `floor_aware_partition(arrival_floors,
deltas, floor_ms, max_abs_latency_ms, current_pins) -> (plan, over_budget, missing)` (the shared core
`floor_aware_pins` also delegates to — one copy of the loop, no mirror-drift):

1. **WITHIN-BUDGET correctable — APPLY + verify (byte-unchanged).** Every faster camera's target
   `arrival_floor_i + delta_i` ≤ the 94 ms ceiling → the plan is applied, re-measured, and PASSes iff
   parity holds. The pre-#1161-final behaviour, untouched.
2. **UNSTABLE / degraded / HOLD-INERT — FAIL (byte-unchanged).** A never-stabilizing tail, a spread
   above the 66 ms sanity, a faster camera missing its arrival floor, or a within-budget pin that is
   applied but whose frame does NOT move (`floor_aware_stuck_abort_reason` / `hold_inert_abort_reason`)
   → the run ABORTS with the per-camera named reason. Requirement 4: **HOLD-INERT stays a FAIL** — a
   real defect is NEVER folded into budget-bound.
3. **BUDGET-BOUND — SOFT-RELEASE, apply NONE, exit 0 (NEW).** The tail is STABLE and sanity-clean, but
   ≥1 faster camera's target exceeds the 94 ms ceiling — the constant per-box arrival-floor offset
   whose correction is physically budget-impossible (a pin above the ceiling is forbidden by the
   deep-pin doctrine). `align()` sets `status="budget-bound"`, applies NOTHING (the two-phase reset
   already floored the align set), persists `over_budget` (per-camera `floor/delta/target/bound`) +
   `report_only_residual_ms` into the result JSON, emits the loud `budget_bound_report()` marker
   (`arrival floor X + delta Y = Z > bound 94 … REPORT-ONLY RESIDUAL: cross-camera spread ~N ms
   survives — tracked in issue 1168`), and returns; `main()` exits 0 so the E2E proceeds. Basis: the
   supervisor's judgment + the owner's 2026-07-31 revision ("zelený gate najprv, pritvrdenie cez
   tickety; zakázané je len TICHÉ obídenie") — a stable, budget-impossible tail PASSES with a LOUD
   report-only residual; instability keeps FAILING.

**Why APPLY NONE, not a within-budget partial apply.** The existing verify model requires FULL
cross-camera parity (`post_ok` over every camera), which can never hold while the over-budget camera
stays at its floor — so a partial apply cannot be certified by it without new verify logic and a live
re-measure round, and would risk mis-attributing a genuine hold-inert defect as budget-bound. Apply-
none is the floor-3 doctrine's honest baseline (every camera at its natural floor), needs no new
verify, cannot mask a hold-inert defect, and the reported residual IS exactly the per-box floor spread
issue 1168 reduces. `floor_aware_partition` still clamps the over-budget cameras to the floor (a pin
we cannot afford is never written up), so the pure plan is ready if a future ticket ever wants partial
apply.

**Residual visibility.** The align step's channel into the per-run report is its RUN LOG: the result
JSON (stdout, now carrying `budget_bound`/`over_budget`/`report_only_residual_ms`) + the loud
`budget_bound_report()` stderr marker — the same greppable-run-log-marker convention
`IMAG-LEG-NOT-VERIFIED:` uses for a report-only preflight state. The exit-code contract (0 = success)
flows unchanged through `qr-align.sh` and `recording-e2e.sh`, so neither needs a change (folding the
residual into the composed Discord report TEXT would need the report composer / verdict JSON — a
separate report lane).

**Re-tighten (issue 1168) — LANDED as a TRANSIENT/QUANTUM-BOUNDED budget, not a naive flip.** The
BUDGET-BOUND branch no longer unconditionally soft-releases: `budget_bound_verdict(residual,
DEFAULT_ALIGN_RETIGHTEN_BUDGET_MS)` splits it — residual **≤ budget** → the soft-release above
(report-only, exit 0); residual **> budget** → HARD-FAIL via `AlignmentImpossible`
(`budget_bound_hard_fail_report`, the run ABORTS). Why NOT a naive "budget-bound → always fail" flip:
mining every green run's live align status showed EVERY green zero-loss run is `budget-bound` with
`report_only_residual_ms` ≈ **2 source frames (~33 ms)** — the N=2 lock-phase quantum (#1252), NOT a
floor gap (it ANTI-correlates with the floor: a low-floor camera carries the LARGEST barrier delta).
The additive target `arrival_floor_i + barrier_delta_i` overshoots 94 ms even though every align-set
floor is ≤ 92.2 ms, so an unconditional flip would false-fail the whole fleet — the rule's own "safe
ONLY once a green run's align status is NOT budget-bound" (below) is unmet for the naive form.
`DEFAULT_ALIGN_RETIGHTEN_BUDGET_MS = 45` is DATA-CITED against the GATED quantity — the barrier
present-age residual `report_only_residual_ms` (`worst`), NOT the jitter floor spread (a wider
instrument): every reachable green run is budget-bound with this residual ~33 ms (3 CI runs
33.6/33.2/33.4, max 33.6 = 2 source frames; reproduce via `gh api …/jobs/<jid>/logs | grep -a
report_only_residual_ms`). 45 ms sits a full source frame above that and below 3 source frames
(50 ms), so it hard-fails ONLY a ≥ ~3-frame misalignment while tolerating the structural quantum.
Corroborating CONTEXT (not the gated quantity): the full-fleet arrival-floor spread is ~8 ms median /
~49 ms run-level MAX (`arrival_floor_decompose.py --multi --only-uniform --min-cameras 7`, the clean
regime, 28→29 runs as a new clean run landed 2026-09-01) — that ~49 ms is the FLOOR spread incl cam2 +
transient DQBUF episodes, so it does NOT imply a 49 ms gated residual (cam2, the widest floor, is
EXCLUDED from the align gate; issue 1216). RE-ARMABLE (`--align-retighten-budget-ms` /
`QR_ALIGN_RETIGHTEN_BUDGET_MS`): LOWER the budget toward the ≤1-id parity gate ONLY once the N=2
quantum ITSELF is addressed (a longer / phase-robust barrier audit, or a genlock change) — floor
reduction alone does NOT shrink it. Tests: `budget_bound_verdict` + the hard-fail align()-flow test
in `tests/python/test_qr_align_pinapply_1161.py`.

Tests: `floor_aware_partition`, the budget-bound `align()` flow (FIFO-modelling barrier), and the
byte-unchanged within-budget/unstable/hold-inert regression guards are pytest-verified with no rig
(`tests/python/test_qr_align_pinapply_1161.py`); the live soft-release is the supervisor's E2E
acceptance instrument.

## A one-source-frame spread is the N=2 lock-phase QUANTUM, not a lag — never pin it (#1252)

Run 1899055119 aborted `[4i/8align]`: the floor-aware plan raised +83 ms pins on cam1/4/5/6/7 and
the re-measured residual DOUBLED (16.7 ms → ~84–100 ms), with `post_residual ≈ pre_residual +
pin_delta` on every camera. The genlock-C frame-mover was EXONERATED (the setter cleared anchor +
boundary; the ACQUIRE-bracket logged HOLD then ACQUIRE at oldest ≥ reserve) — it moved each frame
exactly as far as the (wrong) pin told it to.

**Root cause — the plan chased a phantom quantum.** ONE camera → splitter → every box sees the
IDENTICAL image, so there is no real cross-cambox transport spread. The ~16.7 ms cross-camera
"residual" is exactly ONE 60 fps source frame (1000/60 = 16.67 ms) = the N=2 (60-into-30) lock-phase
quantum: which of the 2 source frames a 30 fps canvas frame latches shifts a camera's measured
present age by an integer number of source frames, and over a short (N=2) audit the mean reads one
frame off. cam3's arrival floor read 84 (= 67 + 16.7) from only `samples=2` — a PHANTOM "slowest"
reference. The pin lever provably cannot close such a quantum: (1) it is presentation-phase jitter
around zero — the frame_id tail shows the "slowest" camera alternately AHEAD and behind, so there is
no consistent slowest to pin against; (2) the lever only ADDS delay (`post = pre + pin_delta`), so it
can only GROW a sub-frame spread; (3) no pin can go below the 3 ms floor to pull a camera earlier;
(4) the measurement itself carries the same ±one-source-frame quantum, so a "correction" could not be
verified. So `within_aligned_quantum(deltas)` (spread < `DEFAULT_ALIGNED_QUANTUM_MS` = 1.5 source
frames ≈ 25 ms) classifies the rig ALREADY ALIGNED at the floor-3 achievable limit and applies NO
pins — a new PASS status `already-aligned-quantum`, gated on the PURE present-age spread AFTER the
66 ms degraded-grabber sanity gate (a degraded card still FAILs; a real ≥ 2-source-frame spread is
still planned). This does NOT widen the same-frame parity bar — it suppresses the ABOVE-FLOOR PIN
PLAN when its own input is a sub-frame phantom, nothing else. `1.5` source frames is the
discriminator: a spread that rounds to ≤ 1 source frame is the quantum, ≥ 2 is real.

**Two quantities that DISAGREE at this precision — do not reconcile them.** The pin plan's "residual"
comes from `round_deltas` (the `gen_ts_ns` + `t_send` compensated present-age delta, ms); the
per-round table prints raw `frame_id`. At the sub-frame precision that matters here they are
DIFFERENT quantities and DISAGREE (the run's frame_id tail spread was 2–4 painter ticks with cam3
sometimes AHEAD, while the present-age residual was one source frame with cam3 the "slowest"). That
disagreement is itself the tell that there is no real offset to resolve — only noise around zero. A
future worker chasing a mismatch between the frame_id table and the ms residual is chasing the
quantum; do not "fix" it by widening the parity bar or deepening pins.

**Fixture note:** the issue-1161 / issue-1160 align tests that used a 2-id (~16.7 ms) or 19 ms spread
to exercise the plan / hold-inert / re-derive paths were superseded — a sub-quantum spread is now
already-aligned, so those fixtures were bumped to a CLEARLY-real spread (4 ids ≈ 33 ms = 2 source
frames; the pinned-state sanity test to 27 ms, target 93 ≤ the 94 ms ceiling). When writing a NEW
align test that must reach the plan, use a spread ≥ 2 source frames (≥ ~34 ms), never one source
frame. Tests: `within_aligned_quantum` + an `align()` flow test reproducing the run from its REAL
recorded deltas + arrival-floor audit (`tests/python/test_qr_align_quantum_1252.py`), pytest, no rig.

**Aliasing blind band (16.7 ms, 25 ms) — the one honest cost.** The lock phase is PERSISTENT while
locked (it does not average out over the tail), so a measured spread = the real spread ± < 1 source
frame. A GENUINE 2-source-frame lag (33.3 ms) whose phase biases it DOWN can therefore alias into
(16.7, 25) ms and be quantum-suppressed — a PASS with a real 2-frame offset left standing. This is
inherent to ANY threshold between 1 and 2 frames (1.5 frames is the max-separation cut); the backstop
is DOWNSTREAM — the recording-verdict SOURCE cross-camera spread gate still blocks a large real
spread. So if a run PASSES `[4i/8align]` but later FAILs the recording SOURCE-spread gate, suspect a
real 2-frame lag aliased low here — do NOT read the align PASS as "cameras are frame-perfect".

**FIXED in issue 1253 — the FIFO is ADDITIVE, so the plan ADDS hold to the current pin.** The
measured `post ≈ pre + pin_delta` means the live FIFO is `present_age = transport + pin`, NOT the
`max(pin, transport)` model the issue-1161 above-floor formula (`pin_i = arrival_floor_i + delta_i`)
assumed — so writing an ABSOLUTE present-age target as the pin adds it ON TOP of the transport and
OVERSHOOTS by ~the arrival-floor baseline (the +83 ms doubling). For run 1899055119 the quantum gate
catches it first (already-aligned), but a GENUINE ≥ 2-source-frame spread reaches the formula and
overshoots into a loud hold-inert abort. The supervisor confirmed additivity from run 1899055119
(a de-facto controlled experiment: pin +84 → residual shifted +84 additively on every pinned camera)
and ruled option (1): the **additive-correct plan `new_pin_i = current_pin_i + hold_i`** (the PURE
present-age gap from `round_deltas` over zero pins). The oldest-present camera (hold 0) keeps its pin
(floor after the reset); every younger camera is delayed by exactly its present-age gap so all present
ages converge to the OLDEST (relative-only — no net latency beyond the physical floor, exact and
independent of current-pin uniformity: new present age = present_age_i + (max_present − present_age_i)
= max_present). The `max`-model "pin-dominated co-slowest don't-tear-down" special case is SUBSUMED
(hold 0 → keeps the pin). The issue-1161/1168 BUDGET-BOUND soft-release is preserved and re-expressed:
`arrival_floor_i + hold_i` is now the RESULTING present age (= max_present), so `> 94` still means
"aligning UP to the oldest present age blows the ceiling" (the oldest camera cannot be brought DOWN —
pins only add) → apply none, report-only residual, exit 0. Arrival floors are now used ONLY for that
budget check, never the pin value. The `samples=2` PHANTOM arrival floor is treated at the SOURCE:
`arrival_floors_from_jitter` DROPS a floor whose explicit `samples < MIN_FLOOR_SAMPLES` (3) — run
1899055119's cam3 "84" = 67 + 16.7 came from `samples=2` (a MISSING samples count is trusted; only an
explicit low count is the known phantom). The `within_aligned_quantum` gate is unchanged and still
runs before any plan. Tests: `tests/python/test_qr_align_pinapply_1161.py` (the `_FifoBarrier` model
migrated `max` → additive, an additive-overshoot RED→GREEN proof) + `test_qr_align_quantum_1252.py`
(the phantom-floor filter).

## Mining the align STATUS + per-box floor data from a run (#1168)

Re-tightening `[4i/8align]` is a DATA-FIRST decision. A NAIVE flip (turning the BUDGET-BOUND
soft-release into an UNCONDITIONAL hard-fail) is safe ONLY once a green run's align status is NOT
`budget-bound` — which is NOT yet true (every green run is budget-bound at the ~2-frame N=2 quantum,
below). The LANDED re-tighten (issue 1168) is therefore the TRANSIENT/QUANTUM-BOUNDED form above
(`budget_bound_verdict`): it keeps the quantum budget-bound residual report-only and hard-fails only a
residual BEYOND the transient budget — a genuinely-worse ≥ ~3-source-frame misalignment. Where the
status data lives is non-obvious — spent-time gotchas:

- **The align STATUS lives in the CI RUN LOG, never the verdict JSON.** `qr_align_pins.py` writes its
  result JSON + the `[qr-align] host=… BUDGET-BOUND/ALREADY ALIGNED/aligned` line to stdout, captured
  by `recording-e2e.sh` into the CI job log. The `verdict-<rid>.json` carries NO align/floor/budget
  field. Read it with `gh run view <run-id> --log | grep -aE '"status": "|qr-align\] host='` — the
  result JSON there has `median_deltas_ms`, `arrival_floors_ms`, `over_budget` (per-camera
  `arrival_floor + delta = target > 94`), and `status`.
- **The align INPUTS/OUTPUTS ARE on-box per run dir** (`/tmp/recording-e2e-<rid>/`): `qr-align-jitter
  -<rid>.json` = the arrival-floor audit the aligner reads (`mean_head_skew_ms` per source, the
  transport floor); `qr-align-strih-<rid>.log` = the strih OBS audit dump during the reset-settle
  window (genlock-fifo `ts_head_skew_ms` + `[distroav] recv-timing #797` lines) — this is the OBS log,
  NOT the python stdout, so it does NOT contain the align status (a red herring for the status);
  `reanchor-strih-pins-<rid>.json` = the #900 PREVIEW re-anchor (a SEPARATE step), not the aligner's plan.
- **`recv-timing #797 'NDI camN' cap_avg` is UNIFORM (~15.9–16.0 ms) across every camera** — it is the
  60 fps receive cadence, NOT a per-box floor signal. So a cross-camera arrival-floor DIFFERENCE is
  upstream of strih receive (cambox grabber DQBUF→emit / NDI send), never a strih-side fix; the strih
  genlock is already at `latency_ms=3`. Diagnose a high per-box floor (e.g. cam1 ~87–89 ms) on the
  cambox, not on strih.
- **The align barrier's present-age spread can read WIDER than the recording's.** On the 3× green
  series (2026-09-01) the barrier read 2 source frames (33 ms) for some cameras while the recording
  `all_cambox_latency.cross_camera_spread_ms` read ~18 ms (1 frame) — the `#1252` N=2 lock-phase
  quantum over a short (5–6 round) audit. Before concluding budget-bound reflects a REAL floor gap,
  check the recording spread on the same run; if they disagree, part of budget-bound may be barrier
  quantization curable by a longer/phase-robust audit rather than a physical floor reduction.

## An ABORTED [4i/8align] restores the pins it wrote + a partial-floor re-fetch (#1168, 2026-09-15)

`align()` reads `current_pins` at its start; in the `--execute` path it now WRAPS the post-apply
re-measure + verdict in a `try/except`, and on ANY abort (the `AlignmentImpossible` "camera alignment
FAILED (rc=1)" branch, or an unexpected error) it RESTORES the plan's sources back to `current_pins`
(the post-reset floor on the two-phase path) via `restore_pins`/`_restore_after_abort` — the SAME
read-back-verified `apply_latency_pins.apply_pins` writer the aligner + reset use (no #795 name
mangle). A None (never-read) pre-align pin restores to the floor. It is **best-effort + LOUD**: a
restore failure logs a `WARNING` but re-raises the ORIGINAL abort reason, so WHY the run aborted is
never masked. This is the ONLY restore path for the aligner's pins — cleanup()'s `teardown --host
STRIH` (`scripts/obs_phase2.py`, ~line 600) restores ONLY the stream-hold `_TEST_LATENCY_STATE_KEY`
/ measurement-eq `_MEASUREMENT_EQ_STATE_KEY` snapshots, never the aligner's or the #900 re-anchor's
pins (`grep reanchor|qr_align|floor_aware scripts/obs_phase2.py` = nothing). The two-phase reset
already floored the #900 re-anchor pins BEFORE align runs, so restoring `current_pins` (= floor) also
lands them at the floor. Before the fix an aborted run left the rig on the partial plan pins (run
34973535496: cam1 20 / cam4 19 / cam5-7 36/36/37 DIRTY, restored by hand). Only the post-apply block
is wrapped — a pre-apply abort (sanity / never-stabilize / already-aligned / budget-bound hard-fail)
wrote no pins, and the reset already left them at the floor. Tests: `test_qr_align_restore_on_abort_1168.py`
exercises the full align() abort against a fake ws/apply stub (asserting the LAST apply restores the
pre-align pins, and that a SUCCESS path does not restore).

**Partial arrival-floor re-fetch before the budget-unchecked fallback.** `arrival_floors_from_jitter`
DROPS a source whose explicit `samples < MIN_FLOOR_SAMPLES` (3); a FASTER camera then missing its
floor collapses `align()` to the budget-UNCHECKED plan. Run 34973535496's cam4 had only 2 samples in
ONE 12 s window — a TRANSIENT thin window, not a genuinely-missing floor — so the budget check was
skipped exactly on the run that needed it. `qr-align.sh`'s post-reset audit fetch is now a bounded
(≤2 iteration) loop gated by the pure `floor_samples_sufficient(jitter_json, sources)` predicate
(reuses `arrival_floors_from_jitter`'s OWN drop semantics — True iff every source has a KEPT floor;
a missing samples count is trusted) exposed as the read-only `--floor-samples-ok` CLI mode (exit 0
sufficient / 1 short / 2 no-jitter). When the first fetch is short the loop sleeps ONE more window
(same pin regime — the pins are still at the floor, `align --execute` has not run, so more post-reset
lines accrue from the SAME `$_start`) and re-fetches before letting the fallback fire, so the budget
check is skipped only when a floor is genuinely unobtainable after two windows. The win_ssh fetch
pipeline is byte-unchanged (only wrapped in the loop); anchor-safe (all Rust anchors on `qr-align.sh`
are `.contains()` presence checks; the loop adds no `--box stream`). Tests: `floor_samples_sufficient`
+ the `--floor-samples-ok` CLI in `test_qr_align_floor_samples_1168.py`; the live win_ssh re-fetch is
supervisor-verified on the rig (bash -n + shellcheck are the only local net for the shell half).

## Production per-box equalization + the jitter-floor re-tighten (issue 1168 task 2/3, lane prodpins)

The mining (15.9.) showed a STABLE ~13.7 ms median cross-camera spread on the JITTER-FLOOR instrument
(`arrival_floors_from_jitter` = `latency_ms + mean_head_skew_ms`), grabber-owned (task 1). Task 2 asked
to carry that excess via strih pins + persist as the baseline; task 3 to re-tighten to a hard-fail.

**The decisive physics (why the pin lever cannot carry a sub-frame excess).** The strih FIFO is a
WHOLE-source-frame conveyor (the issue-1049 narrative in `vstack:rig/core/src/genlock_backlog.rs`: it moves a source's
on-air age `S` only in `interval/n` = 16.667 ms steps, so `S mod 16.667` is INVARIANT under every pin).
The mining deficits vs the OLDEST camera are all SUB-source-frame (max ~14 ms < 16.667). Correcting
them with the whole-frame conveyor is defeated on two fronts: a whole-frame hold OVERSHOOTS the anchor
(a 0.5-1.0-frame deficit rounds UP to a full frame, landing PAST the max-floor target), and a hold
whose `frac(pin/33.3) < 0.5` lands in the issue-998 limit-cycle band that DOUBLES the on-screen spread
(proven live, run 1899055119). For the ACTUAL 7-camera distribution the overshoot preserves the
overall max-min (the freshest cameras jump past the anchor while the mid-floor cameras stay the new
minimum), so no whole-frame plan reduces the spread → floor-only. So the correct lever for the ~14 ms
per-box offset is the CAMBOX GRABBER, not the strih pin.

**Direction (the shipped/physically-correct anchor).** Equalizing means ADDING latency to the FRESHEST
(min-floor) cameras to bring them UP to the OLDEST (max-floor) camera, which anchors at the floor —
the same direction as `floor_aware_partition` (`base = min(deltas)` = the oldest-present anchor). The
freshest camera carries the largest pin. (The 15.9. 20:15 worked numbers `cam4→3, cam2→23` are the
inverted mirror of this.)

**What shipped (all pure):**
- `floor_equalization_plan(arrival_floors, ...)` — anchor = max-floor camera at the floor; each deficit
  rounded to the NEAREST whole source frame; an above-floor pin is applied ONLY IF (a) a whole-frame
  hold measurably REDUCES the OVERALL cross-camera spread, (b) it stays within the 94 ms ceiling, AND
  (c) it clears the issue-998 frac guard (`frac(pin/33.333) >= 0.5`, `_frac_of_canvas_frame`) so it is
  not a limit-cycle-prone pin. For the current mining data → floor-only (`reducible=False`,
  `reason="irreducible"`) via (a) = NO production change, no regression.
- `cross_camera_floor_spread` / `floor_spread_hard_fail(spread, tolerance=33.3 ms)` — the task-3
  re-tighten on the jitter-floor axis. Tolerance = ~one 30 fps canvas frame, NOT the ticket's 15 ms
  (which would false-fail: 13.7 ms median + 8.4 ms anchor std ≈ 22 ms, and below one source frame the
  spread is irreducible). Surfaced REPORT-ONLY in the `align()` result (`floor_spread_ms`,
  `floor_spread_retighten_hard_fail`) on every floor-aware path; the hard-fail arm is NOT wired into
  recording-e2e.sh (pending the grabber-vs-pin decision + rig calibration on the noisy jitter-floor
  instrument, cam6 floor max 193 ms in the mining).
- `baseline_strih_block` + `--equalization-plan [--persist-baseline]` read-only CLI — prints the
  equalization plan + spread + the strih baseline block to persist in a PR (never a runtime mutation of
  the tracked `latency-pins-baseline.json`; the baseline's own "update this file in a PR" convention).
  For the sub-frame data the block is floor-3 (a documented no-op). `latency_pins_verify.verify_box`
  already diffs the live pin against WHATEVER the persisted strih baseline says (task 2c: no change).

Re-arm the equalization to actually add pins ONLY if the owner accepts the added latency for a
super-frame misalignment the conveyor CAN correct, OR redirect the ~14 ms offset to a grabber-side
ticket (the physically-correct lever). Raised on issue 1168 (needs-answer).

## Per-open capture-lag draw + the `[4i/8align]` re-init loop (issue 1349)

Each cambox's capture lag `k` (in source frames) is DRAWN when its V4L2 device is opened at
`recording-e2e.sh`'s `[2/8]`/`[2b/8]` burn deploy and then HOLDS for the run: the frame a grabber
delivers at time `t` shows the HDMI image from `t − k·16.667 ms`, and `k` is a fresh draw per open
(UVC isochronous buffering, invisible to V4L2 — `DQBUF` timestamps are on arrival, not exposure).
With 7 boxes of mixed grabbers that is a **per-open lottery**: the floor-aware plan can absorb at
most ~1 source frame (`floor 71–88 + delta ≤ 94 ms`, the owner-mandated ceiling that
`#1168 RE-TIGHTEN` forbids widening), so the gate passes only when all 7 draws land within one
frame. That is the structural cause of the two red release E2Es on 19.9.2026 and the chronic
`cam3 +13…20 ms` A/V bias (one frame of `k` on cam3 most of the time). Proof (design 5742993777):
restarting a box's burn instance re-draws its `k` (17:14 spread 3, cam3 −3 → restart cam3 → cam3 at
0 but cam7 now −3/−4 → restart cam7 → spread 2 …), while every box's emit path stays clean the whole
time — the lag is a constant content offset, not a growing queue.

**The fix — a bounded re-init loop before the floor-aware plan (Prístup 1).** One additive line in
`recording-e2e.sh`, immediately BEFORE the `[4i/8align]` banner (anchor-safe, guarded — a missing
`lib`/`python3` degrades to a report-only NOTE, never an abort), sources `scripts/lib/qr-align-reinit.sh`
and runs `qr_align_reinit_loop "$STRIH" "$SOURCES"`:

1. **measure-only** — `python3 scripts/qr_align_pins.py --measure-only --sources …` converges the
   stable tail EXACTLY as the DRY-RUN path (`measure_stable_tail` → `robust_deltas` over the tail at
   zero pins = the t_send-compensated painter frame_id table) and prints ONLY a JSON object of
   per-source lag in SOURCE FRAMES relative to the FASTEST source (`{"NDI cam3": -3, …,
   "spread_frames": 3, "rounds_used": N, "converged": true}`), exit 0, **writing nothing to OBS**
   (`measure_only_table`). **Always exit 0 (issue 1349, runs 3+5):** when the stable tail never
   converged within the budget, it prints a best-effort table from the LAST complete round flagged
   `"converged": false` (the loop treats it as measured-but-flagged, not an abort) instead of a
   non-zero exit; only when NOT ONE complete round decoded is it the graceful `{"error": …,
   "spread_frames": null, "converged": false}` dict. The loop calls it via
   `qr_align_reinit_measure_with_retry`, which on a swallowed failure (no numeric `spread_frames`)
   LOGS the last-3-line stderr tail (`[qr-align-reinit] measure failed round N: …`, to STDERR — never
   `/dev/null`, the runs 3+5 gap), settles `QR_ALIGN_REINIT_MEASURE_RETRY_S` (default 5), and RETRIES
   ONCE; only the SECOND failure prints `measure unavailable round N — report-only` (measured
   nothing) and proceeds.
2. **pick the off-modal set** — `qr_align_reinit_pick_off_modal <json> <ok_frames>` computes the
   MODAL lag (the most frequent `k`; on a tie, the value closest to the fastest = the higher/less-
   negative one) and lists EVERY box more than `REINIT_OK_FRAMES` (default 1) source frames from it —
   laggards AND leaders — so ONE round re-draws all off-modal boxes at once. Empty when the whole
   fleet is within `ok_frames` of the modal. A missing/garbage per-source field is skipped, never a
   crash. (Run-4 finding: re-initing only the single SLOWEST box every round — the retired
   `qr_align_reinit_pick_laggards`, kept for its own tests — just moves the laggard; with 7 boxes and
   k ∈ {0,1,2}, spread 2 is the modal state and one-box re-draws never converge to 0.) **Second
   lottery lever:** `qr_align_reinit_next_set <prev_set> <new_set> <prev_spread> <new_spread>
   <fastest>` — when this round's off-modal set is IDENTICAL to the previous round's AND the spread
   did not improve, re-init the FASTEST box instead (re-draw its k so the modal itself shifts);
   otherwise re-init the off-modal set.
3. **re-init** — restart the BURN instance of each chosen box, re-drawing its `k`. This is a
   `systemctl restart` of the SAME transient burn unit the `[2/8]`/`[2b/8]` step created
   (source-role: `camera-box-burn-<RUN_ID>`; secondaries: `camera-box-burn-<cam>-<RUN_ID>`), NOT a
   re-run of the full start block — that block's `systemd-run --unit=<same>` fails on an existing
   unit and its `pkill -x camera-box` would kill the running burn; restarting the unit re-execs the
   same binary → reopens `/dev/videoN` → re-draws `k`.
4. settle `QR_ALIGN_SETTLE_S` (default 15, mirroring qr-align.sh's `QR_ALIGN_RESET_SETTLE_S`),
   re-measure, repeat — at most `REINIT_MAX_ROUNDS` (default 3). Then fall through to the existing
   floor-aware plan, whose HARD-FAIL stays the final arbiter. The loop NEVER aborts the run and
   ALWAYS returns 0.

**Seams:** `QR_ALIGN_REINIT_MEASURE_CMD` (a command called `<cmd> <host> <sources>` → the
measure-only JSON) and `QR_ALIGN_REINIT_RESTART_CMD` (a command called `<cmd> <camN>` → restart that
box's burn instance) default to the production helpers and are injected with fakes by
`tests/harness_qr_align_reinit_1349.rs` / `tests/python/test_qr_align_measure_only_1349.py` so no rig
is touched. Turn the whole loop off with `QR_ALIGN_REINIT=0`.

**Telemetry (report-only, additive):** each re-init round writes
`$OUTDIR/qr-align-reinit-<RUN_ID>.json` = `{"qr_align_reinit_rounds": N,
"qr_align_reinit_spread_frames": S, "rounds_detail": [{"round": N, "spread": S, "reinit":
["cam3","cam7"], "measure_retries": M}, …]}` (issue 1349 item 3 — `rounds_detail` names the set
re-inited per round + the measure-retry count). Wiring this INTO the verdict JSON's
`all_cambox_continuity` needs a `vstack:cambox/src/probe/` change and is deferred — the file + the
`[qr-align-reinit] round N: spread=S re-init=camX,camY` run-log lines are the current surface.

**Live acceptance (supervisor):** a release E2E whose `[4i/8align]` logs ≥ 1 re-init round and then
passes the floor-aware plan. Live evidence + the restart-proof: issue 1349.

## Router entry (moved from CLAUDE.md, issue 1552)

- Floor-3 per-run camera auto-align (`qr_align_pins.py` + the BLOCKING `[4i/8align]` E2E step): the simultaneous painter-QR `gen_ts_ns`+`t_send` spread signal (NOT `frame_id×fps`); floor-3 relative-only model; sanity bound must stay BELOW the owner's 94ms nonsense; #893 active-floor is mutually exclusive with it; `CAMERA_ALIGN_SET` superset incl. cam4 minus acked-offline; strih pins only; the revert's dangling deep-pin fixtures; #1003) → `.claude/rules/qr-align.md` (auto-loads on its `paths:`)
