---
paths:
  - "scripts/lib/capture-rate-guard.sh"
---

# Cam-box capture→emit genlock pacing (the #707/#889/#1111 gate)

The cam box captures faster than 60 (ShadowCast free-runs ~61–64 fps) and DECIMATES onto a
wall-clock 60 fps grid before NDI-emitting to the strih genlock-FIFO. Four cooperating pieces,
all pure `cfg(target_os="linux")` logic (NOT probe-gated → `cargo test --lib`):

The pacing GATE math lives in its own crate-root module `vstack:cambox/src/genlock_pacing.rs` (issue 1113 —
extracted verbatim out of the then-2555-line `ndi.rs`), gated `#[cfg(target_os="linux")]` in
lock-step with `ndi`. Gotcha when you move doc-commented code between modules like this: BARE-name
intra-doc links (`[`next_boundary_100ns`]`) that resolved inside `ndi.rs` BREAK in the new module —
re-qualify them to `[`crate::ndi::…`]` (or plain code text for an item private to another crate). `vstack:av/ndi/src/ndi.rs` (issue 1487) still owns the NDI-timecode grid
(`next_boundary_100ns` / `fps_from_frame_rate`) the gate complements but does not depend on.

- `genlock_pacing::genlock_emit_gate(now, next_boundary, interval)` → `(would_emit, next)` — the
  wall-clock grid, which since #1355 step 3 is the PER-SECOND grid the frames are stamped on
  (`vstack:rig/core/src/genlock_grid.rs`; advance via `genlock_advance_boundary`, lag/skip in grid slots — never
  `+ interval` / `/ interval`, see `genlock-per-second-grid.md`). Emits the first capture at/after each boundary; `#707` resync branch leaps
  forward only when lag > `GENLOCK_MAX_CATCHUP_INTERVALS` (8) = a real clock STEP.
- `genlock_pacing::genlock_emit_on_time(...)` (#1111) → is this an ON-TIME/surplus crossing vs a
  LATE catch-up crossing? Shares `genlock_latched_boundary` with the gate so the two never disagree.
- `dupe_decimation::DecimationGate` (#889) — dupe-preferring victim selection: at an over-rate
  the surplus shed prefers a byte-identical grabber dupe over the unique tick.
- `genlock_pacing::boundary_skip_count` (#707) + `emit_skip_log` (#752) — the `#707 SKIPPED
  boundaries` diagnostic (the WARN is throttled to one aggregate per 5s report).

The full text of this rule is in `.claude/rules-reference/genlock-emit-gate-pacing.md`, which is not loaded automatically: before you change this area, grep that file for the topic, or take the line number from the index, and read that section there.

## Index of the full text (line number: section)

- 28: GOTCHA — a #889 dupe DEFERRAL must NEVER hold the boundary in the catch-up regime (#1111)
- 41: The over-rate copies ARITHMETIC (not a defect — a mathematical floor)
- 62: #1145 — stale-boundary RETIREMENT: absorb the over-rate takt without emitting a copy
  - 73: Retirement is gated on the UNIQUE rate, NOT the capture takt.
  - 83: A 2 s windowed count CANNOT separate a 60-unique-jittery source from a ~58-unique one
  - 93: GOTCHA (review-found 🔴, do NOT ship a rate-gated shed without it): a FROZEN source is a distinct failure shape.
  - 102: Decision is the pure `dupe_decimation::dupe_shed_action(...) -> ShedAction {Emit{copy}, Defer, Retire, BlindShed}` (replaced…
- 108: #1145 v2 — queue-DEPTH drain: bound the delivery-latency SAWTOOTH (the SIXTH piece)
  - 119: v2 measures the residence DIRECTLY and sheds to bound it:
  - 120: Signal = monotonic queue residence
  - 126: Action = `ShedAction::Drain`
  - 132: Gated on a capture-TAKT EMA, NOT the unique-rate window.
  - 140: **Gap note:** shedding a non-dupe at over-rate is content-safe because the surplus capture is a re-sample carrying the SAME painted…
- 146: #1145 v2.1 — FAST-drain: accelerate a DEEP grid backlog's convergence (the SEVENTH piece)
  - 158: v2.1 adds ONE band to the pure `dupe_shed_action` decision:
  - 159: When `sustained_over_rate && enough_unique_to_hold_target && lag > RETIRE_MAX_LAG_INTERVALS`
  - 167: DUPES-ONLY, so issue-1131 "never drop a unique while uniques exist" holds
  - 170: Takt-gated → byte-identical below the band.
  - 175: Sim (REAL poll, realtime/monotonic split):
- 181: #1145 round 3 — noise-tolerant content-compare detection (the EIGHTH piece)
  - 195: The fix DETECTS the noisy re-sample so the shed prefers a PROVEN dupe (retiring/deferring a proven dupe never starves uniqueness).
  - 202: Signature = `dupe_content_sig(frame,w,h,stride) -> (u64, Vec<u8>)`
  - 207: Comparator = `frames_are_content_dupes(prev,now) -> bool`
  - 217: The structural CAGE (makes the constants efficacy-only, not safety-critical):
  - 225: Wiring keeps `poll` 6-arg
  - 230: Sim (REAL poll, root.rs `#[path]`):
- 242: #1145 v3 — arming-signal robustness through a capture HICCUP (the NINTH piece)
  - 252: **Takt-EMA poisoning** — the 61.5 fps EMA sits ~0.32 ms below `RETIRE_MIN_TAKT_INTERVAL_NS`, so ONE `>~99 ms` gap sample folded into the…
  - 256: `enough_unique` count depression
  - 258: **Dead band** — a 6–8-interval hiccup (`<= GENLOCK_MAX_CATCHUP_INTERVALS`=8 → no #131 resync) leaves persistent grid lag while (1)+(2)…
  - 262: The fix RETUNES the two arming signals (error-driven family kept; NO new ShedAction, NO micro-shed — an open-loop steady-cadence credit…
  - 267: B.1 gap-excluded takt fold
  - 271: B.2 occupancy-relative unique floor
  - 281: `all_capture_times` is pushed every poll, pruned in lock-step with `unique_capture_times`, and cleared on the same #131 backward-clock-step.
  - 288: CAVEAT — 64 fps card + the #666 floor (deferred follow-up):
- 296: #1167 — corrupted-slot MAKE-UP: fill the slot a pre-gate corruption drop vacated (the TENTH piece)
  - 310: The fix — a BOUNDED make-up deficit (NO new `ShedAction`, NO summary/tuple change):
  - 311: `DecimationGate::note_corrupted_frame()`
  - 316: Pure `corrupted_makeup_reclaims(action, deficit)`
  - 323: `note_capture_takt` gap-excludes the corrupted-spanning interval
  - 330: Composition: SINGLE-slot (issue-1131 preserved; `FastDrain` deliberately NOT converted — it is the deep-backlog convergence, and a make-up…
  - 336: Doc-placement GOTCHA (review 🟡):
  - 339: Stale-deficit carry (accepted by design):
  - 343: **Verify:** RED with the make-up disabled 59.13 → GREEN 59.93.
- 348: #1167 (2026-08-22) — the make-up was a MIS-DIAGNOSIS; the real fix is FILL-EVERY-SLOT (the ELEVENTH piece)
  - 353: The `corrupted` count on the `Streaming:` line is CUMULATIVE, not per-window.
  - 362: The persistent 58.5 fps (over-rate) vs cam3 60.0 (at-rate, identical hardware) is the over-rate absorption SKIPPING emit slots
  - 372: The fix — FILL every slot while a good frame is buffered (the owner's invariant: "a single-slot dupe is acceptable; a skipped slot is…
  - 376: `ShedAction::Drain` HOLDS the boundary
  - 382: The shallow-lag `Retire` is REINTERPRETED by a `converging_deep_backlog` LATCH
  - 389: **#1142-safe:** a fill during a lag episode occupies a slot NO unique could fill (a missed boundary), so no unique is displaced — an…
  - 394: **Off-rig (real `poll`):** the sanctioned `run_queue_sim` over-rate 59.7 → ~60.0 (residence still ≤ target, 0 overflow); a 24-frame deep…
- 399: #1167 v3 (2026-08-22) — PACE the convergence so it AMORTIZES, never bursts (the TWELFTH piece)
  - 411: v3 PACES the convergence — NO new `ShedAction`, the pure `dupe_shed_action` DECISION byte-UNCHANGED, only `poll`'s application changes (two…
  - 413: A STEADY shallow-lag trickle-drain.
  - 419: The latched convergence TAIL (Retire/Drain) is PACED
  - 422: ALL skip sites share ONE MONOTONIC pace budget
  - 426: KEY GOTCHA — FastDrain is DELIBERATELY LEFT UNPACED and at +2; do NOT pace it or halve it to +1.
  - 437: **Composition:** issue-1131 — every skip is single-slot except FastDrain's deliberate +2 (unchanged, #707-deducted); #666 — the 2/s pace…
  - 444: **Off-rig (real `poll`):** RED (send-bound 63.5 creep) delta 3 / min-skip-gap 17 / burst 2 → GREEN delta 2 / gap ≥34 / burst 1; the…
  - 449: Supervisor's live rig step:
- 452: #1167 v4 (2026-08-22) — bounded last-frame REPEAT on empty-queue STARVATION (the THIRTEENTH piece)
  - 467: The fix — FILL empty-queue slots by REPEATING the last frame, bounded, in `poll`'s `Emit` arm (NO new `ShedAction`, the pure…
  - 470: Gated on a POSITIVE `sustained_under_rate()`, NOT `!sustained_over_rate`.
  - 478: **Full gate (Emit arm):** `!copy && !queue_had_frame && sustained_under_rate() && !converging_deep_backlog && 1 <= lag_intervals <=…
  - 484: FORWARD-FILL (re-emit the CURRENT good frame), NOT a saved last-good buffer.
  - 492: **`main.rs` wiring:** the send path (cfg-split burn/production) is factored into a nested `emit_one(emit_timecode_100ns)` FnMut closure…
  - 500: BOUNDED by `STARVATION_REPEAT_MAX`=4 CONSECUTIVE repeats, reset by ANY on-time capture
  - 513: **DECOUPLED from v2/v3** (the dispatch's "a repeat is NOT a convergence skip"): a SEPARATE counter (`DupeShedLog.starvation_repeats`…
  - 521: **Off-rig (real `poll`):** 57.9fps 290→300/window, 59.7 299→300, 0 net #707 skips; over-rate 63.6 + healthy 60.0 byte-inert; frozen source…
  - 526: **Uniformity honesty:** at 57.9fps the repeat rate is ~11/window (3.5% dups → uniformity ~0.965, margin +0.015 over the 0.95 floor).
  - 530: Supervisor's live rig step:
- 534: #1167 v5 (2026-08-22) — make the empty-queue fill REGIME-INDEPENDENT (the FOURTEENTH piece)
  - 547: The fix — replace the rate gate with a REGIME-INDEPENDENT "live capture takt" signal so the empty-queue fill fires in BOTH wander…
  - 550: `has_live_capture_takt()` = `takt_ema_interval_ns != 0`, replacing `sustained_under_rate()`.
  - 555: The mono=0 legacy-test collision is solved the SAME way v4's `takt_ema != 0` requirement did, NOT by `!sustained_over_rate`.
  - 561: Dead-leg semantics preserved FOR FREE.
  - 566: NOT a decoupling violation.
  - 572: Two legacy tests reconciled
  - 579: **Off-rig (real `poll`):** over-rate 62 fps + periodic 45 ms stalls, `sustained_over_rate=true`. v4: repeats=0, net_skips=18, max_lag=9…
  - 585: TESTING GOTCHA — model `queue_had_frame` as "did the loop BLOCK for this frame", NOT `run_queue_sim`'s residence proxy.
  - 596: Supervisor's live rig step:
- 601: Issue 1367 D2 — the STAMP-DRIVEN path (the FIFTEENTH piece)
- 615: GOTCHA — verify pacing changes against the REAL modules, never a hand-simplified re-model (#1145)
  - 629: Modeling a DEEP grid-backlog convergence (a reconnect/restart/burn-toggle) — the takt-preservation trap (#1145 v2.1).
- 646: GOTCHA — the #707 resync is QUEUE-BLIND; gate it on the dequeue signal, not just a lag bound (#1131)
  - 655: The fix (#1131): thread a per-frame `queue_had_frame` bool — `capture_stall::frame_from_nonempty_queue(dequeue_duration_ms…
  - 662: Why the dequeue signal is the RIGHT discriminator (and why raising the bound alone is wrong):
  - 663: A long **DQBUF** block ⟺ the device produced nothing (that's WHY dequeue blocked) → those boundaries genuinely had no content → resync is…
  - 665: An emit-loop-side block (send/processing) leaves the device producing → frames buffer → on resume DQBUF returns fast →…
  - 667: A cold-boot NTP step (#131) inflates `now_ns` (CLOCK_REALTIME) but NOT the dequeue duration (a monotonic `Instant::elapsed()`), so the…
  - 672: Three-band read of the ONE `dequeue_duration_ms` signal: `(0, 0.5×)` buffered / `[0.5×, 1.5×)` normal single-frame wait / `≥ 1.5×` stall…
- 679: Root-causing method that worked: faithful Python port + live journal cross-check
- 687: GOTCHA — an emit-side GRACE on the empty-queue fill can't reduce the churn without reintroducing the sawtooth (issue 1170)
  - 689: Do NOT try to "grace" the empty-queue starvation fill (#1167 v4/v5) to cut the cadence churn — it reintroduces the v4/v5 grid-creep…
  - 709: The conservation law that makes this unwinnable on the emit side:

<!-- rules-split cb382c76 eb8dd8fa 8e402743 8e8c7b74 e0b6de73 4233797d d45dff16 eb78784c 9ce6bc9e afb08c34 059f931a cecf95f1 cf0c6db4 9b07d3d2 bd08a6e3 39564d45 0f29cd5d d1e33287 aaa16421 4d7acc2d efc6c7a0 d9f9d45b ce3858d1 63b23786 aebc1ed4 6e5032b8 6d11fb67 -->

## Newest sections, in full

## GOTCHA — verify pacing changes against the REAL modules, never a hand-simplified re-model (#1145)

[… the earlier parts of this section are in the reference file]

**Modeling a DEEP grid-backlog convergence (a reconnect/restart/burn-toggle) — the takt-preservation
trap (#1145 v2.1).** The signal that reaches 12 frames is the emit-GRID boundary lag (delivery
latency == the painter-QR lag), NOT the local V4L2 residence (capped at the 4-deep buffer). To inject
that lag in the sim you must fall the emit grid behind WHILE leaving the cam-box's monotonic capture
TAKT continuous — because `sustained_over_rate` is gated on the takt EMA, and if you inject the lag by
jumping the wall clock and resetting the capture index, you punch a multi-second GAP into the
processed-capture-timestamp stream that spikes the takt EMA above the 60.3 threshold and SILENTLY
holds `sustained_over_rate == false` for ~18 s — so the fast-drain never arms and the sim shows ZERO
change (the exact dead-end that cost ~5 iterations here). The faithful model uses a REALTIME/MONOTONIC
CLOCK SPLIT: `poll(now_ns = realtime, …, now_mono, capture_mono)` where a reconnect adds a one-time
REALTIME forward offset (the grid falls behind == delivery lag) while `now_mono`/`capture_mono` stay
continuous (the cam-box kept capturing) — so the takt stays over-rate, residence stays low, only the
grid lag is deep. Calibrated to a realistic ~0.3–0.5% send-slack this reproduces v2's owner-measured
~0.3 frame/s (~35 s for 12 frames) and shows the fast-drain converging in single-digit seconds. Also
model dupes as isolated content-PAIRS (a dupe REPEATS the previous content id) or the gate's byte-hash
`is_dupe` never fires and no dupe path is exercised at all.

## GOTCHA — the #707 resync is QUEUE-BLIND; gate it on the dequeue signal, not just a lag bound (#1131)

`genlock_emit_gate`'s forward-resync (`lag > GENLOCK_MAX_CATCHUP_INTERVALS`) is BLIND to whether the
skipped boundaries actually had captured frames. On a sick/wobbly grabber a single poll's wall-clock
lag can exceed 8 intervals while the V4L2 driver has REAL captured frames buffered (the live
signature: `#707 SKIPPED ... 9 boundary interval(s)` with **0 capture-dropped** = the frames exist,
just delivered late) — the resync leaps past them and they are decimated (discarded in a run) = the
visible multi-frame content judder (issue 1110/1130 P0).

The fix (#1131): thread a per-frame `queue_had_frame` bool — `capture_stall::frame_from_nonempty_queue(dequeue_duration_ms, capture_interval_ms)`,
true when the blocking VIDIOC_DQBUF returned in `< 0.5×` the capture interval (the driver already had
it buffered) — from `main.rs` → `DecimationGate::poll` → `genlock_emit_gate`, and change the resync
trigger to `lag > GENLOCK_MAX_CATCHUP_INTERVALS && !queue_had_frame`. A buffered frame catches up ONE
interval (fills its boundary, never leaps); an EMPTY-queue frame (the loop genuinely WAITED for it — a
device stall that produced nothing, or a real clock STEP) keeps the resync (honest skip).

Why the dequeue signal is the RIGHT discriminator (and why raising the bound alone is wrong):
- A long **DQBUF** block ⟺ the device produced nothing (that's WHY dequeue blocked) → those
  boundaries genuinely had no content → resync is honest. `dequeue_duration_ms` is large → `false`.
- An emit-loop-side block (send/processing) leaves the device producing → frames buffer → on resume
  DQBUF returns fast → `dequeue_duration_ms` small → `true` → catch up (the frames exist).
- A cold-boot NTP step (#131) inflates `now_ns` (CLOCK_REALTIME) but NOT the dequeue duration (a
  monotonic `Instant::elapsed()`), so the post-step frame reads as a normal single-frame wait →
  `false` → still resyncs. **This is why #131 is preserved for free** — do NOT just raise the fixed
  bound (that would make a genuine multi-second step creep through hundreds of stale-frame emits).

Three-band read of the ONE `dequeue_duration_ms` signal: `(0, 0.5×)` buffered / `[0.5×, 1.5×)` normal
single-frame wait / `≥ 1.5×` stall (`CAPTURE_STALL_FACTOR`). `frame_from_nonempty_queue` and
`is_capture_stall` are the two ends. Fail-safe: an unknown/non-finite measurement → `false`
(queue-blind = today's behavior), so a bad reading can never SUPPRESS an honest skip — and guard
`frame_interval_ms` for finiteness too (a `+inf` interval would otherwise falsely read "buffered",
the unsafe direction). All `cfg(target_os="linux")`, not probe-gated: `cargo test --lib`.

## Root-causing method that worked: faithful Python port + live journal cross-check

Port `genlock_emit_gate` + `DecimationGate` + `boundary_skip_count` verbatim to a Python sim and
drive it with the real pattern (62 fps, isolated dupe every ~15 captures). It reproduced the
EXACT live `9 boundary interval(s)` skip and the 18-skips/8 s rate — pinning the deterministic
root cause before touching code, and giving exact RED/GREEN test thresholds. Read the live
proof read-only over ssh: `journalctl -u vcapture | grep -E 'Streaming:|#707|dupe-preferring'`.

## GOTCHA — an emit-side GRACE on the empty-queue fill can't reduce the churn without reintroducing the sawtooth (issue 1170)

**Do NOT try to "grace" the empty-queue starvation fill (#1167 v4/v5) to cut the cadence churn — it
reintroduces the v4/v5 grid-creep sawtooth on a marginal grabber.** Investigated for issue 1170 (cam2
`presentation_cadence.derived_uniform_fraction` 0.944 vs the #1142 floor 0.95). Attribution is solid:
the residual 5.6% is **starvation repeats (~1.5/s, step-1 holds) + the compensating over-rate sheds
(~1.4/s, step-3 gaps)** — a balanced Δ1≈Δ3 churn from the ShadowCast's UNEVEN capture (`cap` always
≥ 60 fps, so the empty-queue events are DQBUF TIMING JITTER, not frame loss; the frames exist but
arrive bunched-then-gapped). cam3 (clean 60.0 grabber, same chain) reads 0.993+.

The tempting fix — an "intra-slot grace" that holds back the repeat so a real (slightly-late) frame
fills the boundary instead — was validated off-rig (a `rustc` replica of the poll empty-queue path +
the SAME `run_over_rate_stall_sim` / `run_starvation_sim` harnesses the locked tests use) and is
UNSAFE:

- **Aggressive grace** (hold back a lone late, confirm on the 2nd consecutive) cuts the churn ~40-50%
  at cam2's rate BUT **underruns at a slightly higher dip rate** (`net_skips` > 0, `max_lag` = 9 —
  into the #131 resync band, windows < 299) → the exact v4/v5 sawtooth.
- **Creep-bounded grace** (grace only the shallowest `lag == 1`, fill fully at `lag ≥ 2`) is safe but
  DOESN'T reduce the churn (it only defers each repeat by a poll, never eliminates it).
- **`lag - 1` always** breaks the genuine under-rate fill (57.9 fps → 58.5, net_skips > 0).

**The conservation law that makes this unwinnable on the emit side:** the fill is deliberately EAGER
(fill every empty boundary at once) to keep the emit grid locked. A marginal grabber's over-rate
SURPLUS (~1.1/s on cam2) is LESS than its empty-queue DIP rate (~1.5/s), so there is not enough
surplus to let a real frame recover every grace-deferred boundary — when dip rate ≥ surplus, every
held-back fill must EITHER be filled anyway (no churn reduction) OR be skipped (underrun/sawtooth).
So the churn is the CENA of the #1167 grid-lock on this grabber; it is not a fixable premature-repeat
bug. Closing the gap needs a capture-side change (deeper jitter buffer / RT isolation — a LATENCY
trade-off, ownerova doména; #899-adjacent), a cleaner grabber (hardware — cam3 proves it vanishes),
or the owner relaxing the floor (#1142 — never without the owner). Full data + the replica numbers:
issue 1170 finding comment.
