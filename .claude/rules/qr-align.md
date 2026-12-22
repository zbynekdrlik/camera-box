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

The full text of this rule is in `.claude/rules-reference/qr-align.md`, which is not loaded automatically: before you change this area, grep that file for the topic, or take the line number from the index, and read that section there.

## Index of the full text (line number: section)

- 10: The signal is `gen_ts_ns` + `t_send`, NOT `frame_id × fps`
- 27: The floor-3 model + the two bounds
- 51: Gate interactions + set membership (both cost a review round)
- 75: Reuse, and tests
- 85: The burn QR shares the painter's EXACT wire format — exclude burn run_ids (#1159)
  - 97: Two defects both followed from this (fixed #1159):
  - 98: run_id auto-detect picked the burn.
  - 104: The decode recovery-ladder guard was fooled.
  - 107: `pick_painter_tick` also excludes burn run_ids (defense in depth).
  - 109: mv_skew_snapshot's `dominant_run_id`/`tick_map` were left UNTOUCHED
  - 113: cv2 multi-QR decode is genuinely flaky
  - 120: **FAIL diagnostics:** every abort path now prints `format_round_table()` (round × camera decoded frame_id, `--` = undecoded, per-camera…
- 125: Measure to a STABLE TAIL, never the convergence transient (#1160)
  - 134: `measure_stable_tail()` (replaced the fixed-count `measure_rounds`) loops barrier rounds until the last **K** (`--stable-tail-rounds`…
  - 140: OUTLIER-TOLERANT since #1161 (the measurement-window robustness lane).
  - 152: Stop decision (`measure_tail_status`, PURE):
  - 162: Bounded (`--measure-budget-s` ~150 s + `--max-measure-rounds` 40, extended by #1161):
  - 169: **Wiring:** `qr-align.sh` remaps `QR_ALIGN_ROUNDS` → `--max-measure-rounds` and adds `QR_ALIGN_BUDGET_S` → `--measure-budget-s`.
  - 172: Tests: `_stable_tail` / `_stable_tail_start` / `measure_tail_status` are PURE (no rig); `measure_stable_tail` + the `align()` flow are…
- 178: A pin BELOW the arrival floor is inert — pin ABOVE it (the floor-aware fix, #1161)
  - 190: The genlock FIFO is `latency = max(pin, transport)`, NOT `pin + transport`.
  - 200: SUPERSEDED for the strih cameras by issue 1367 slice D1 (`genlock-n2-grid-conveyor.md`).
  - 224: What it does NOT change at pin 3 (a finding for the main, 5881164769):
  - 239: The aligner's floor-aware fix (#1161, `scripts/qr_align_pins.py`):
    - 240: Absolute floor from the strih genlock audit, NOT the painter QR.
    - 247: The audit "arrival floor" is the PRESENT AGE `max(pin, transport)`, NOT the raw transport — so it is only a true transport from an…
    - 258: `floor_aware_pins(arrival_floors, deltas, floor_ms, max_abs_latency_ms, current_pins)`:
    - 270: The SPREAD sanity gates the PURE present-age deltas when floors are available
    - 274: A PARTIAL audit degrades gracefully, never a hard abort (review 🟡):
    - 278: Off-parity attribution splits by which plan ran.
    - 285: Best-effort reset+fetch → graceful fallback.
    - 290: **Tests:** `arrival_floors_from_jitter`, `floor_aware_pins` (incl. the clamp + don't-tear-down), `floor_aware_stuck_abort_reason`…
- 297: Three outcomes for a STABLE tail — WITHIN-BUDGET aligns, UNSTABLE/degraded FAILs, BUDGET-BOUND soft-releases (#1161 final lane / issue 1168)
  - 304: WITHIN-BUDGET correctable — APPLY + verify (byte-unchanged).
  - 307: UNSTABLE / degraded / HOLD-INERT — FAIL (byte-unchanged).
  - 312: BUDGET-BOUND — SOFT-RELEASE, apply NONE, exit 0 (NEW).
  - 324: Why APPLY NONE, not a within-budget partial apply.
  - 334: **Residual visibility.** The align step's channel into the per-run report is its RUN LOG: the result JSON (stdout, now carrying…
  - 342: Re-tighten (issue 1168) — LANDED as a TRANSIENT/QUANTUM-BOUNDED budget, not a naive flip.
    - 369: Tests: `floor_aware_partition`, the budget-bound `align()` flow (FIFO-modelling barrier), and the byte-unchanged…
- 374: A one-source-frame spread is the N=2 lock-phase QUANTUM, not a lag — never pin it (#1252)
  - 382: Root cause — the plan chased a phantom quantum.
  - 401: Two quantities that DISAGREE at this precision — do not reconcile them.
  - 410: **Fixture note:** the issue-1161 / issue-1160 align tests that used a 2-id (~16.7 ms) or 19 ms spread to exercise the plan / hold-inert /…
  - 418: Aliasing blind band (16.7 ms, 25 ms) — the one honest cost.
  - 427: FIXED in issue 1253 — the FIFO is ADDITIVE, so the plan ADDS hold to the current pin.
- 453: Mining the align STATUS + per-box floor data from a run (#1168)
  - 463: The align STATUS lives in the CI RUN LOG, never the verdict JSON.
  - 469: The align INPUTS/OUTPUTS ARE on-box per run dir
  - 475: `recv-timing #797 'NDI camN' cap_avg` is UNIFORM (~15.9–16.0 ms) across every camera
  - 480: The align barrier's present-age spread can read WIDER than the recording's.
- 487: An ABORTED [4i/8align] restores the pins it wrote + a partial-floor re-fetch (#1168, 2026-09-15)
  - 508: Partial arrival-floor re-fetch before the budget-unchecked fallback.
- 525: Production per-box equalization + the jitter-floor re-tighten (issue 1168 task 2/3, lane prodpins)
  - 531: The decisive physics (why the pin lever cannot carry a sub-frame excess).
  - 543: Direction (the shipped/physically-correct anchor).
  - 549: **What shipped (all pure):**
- 573: Per-open capture-lag draw + the `[4i/8align]` re-init loop (issue 1349)
  - 588: The fix — a bounded re-init loop before the floor-aware plan (Prístup 1).
    - 593: **measure-only** — `python3 scripts/qr_align_pins.py --measure-only --sources …` converges the stable tail EXACTLY as the DRY-RUN path…
    - 608: **pick the off-modal set** — `qr_align_reinit_pick_off_modal <json> <ok_frames>` computes the MODAL lag (the most frequent `k`; on a tie…
    - 620: **re-init** — restart the BURN instance of each chosen box, re-drawing its `k`.
    - 626: settle `QR_ALIGN_SETTLE_S` (default 15, mirroring qr-align.sh's `QR_ALIGN_RESET_SETTLE_S`), re-measure, repeat — at most…
  - 631: **Seams:** `QR_ALIGN_REINIT_MEASURE_CMD` (a command called `<cmd> <host> <sources>` → the measure-only JSON) and…
  - 637: Telemetry (report-only, additive):
  - 645: Live acceptance (supervisor):
- 648: Router entry (moved from CLAUDE.md, issue 1552)

<!-- rules-split e947b196 29df4b49 dd0d5492 9ce6bc9e 4ec48301 9c5c3dd0 f1f2f924 f88e590c 5d9e0c15 cc528c30 b0950cef 7752f3f1 7a1445d0 0a482a41 1996a91d 66b9aaaf bcbc8460 9a97bd93 e77ca0cb da275d7c bba33851 2e53bf26 cecf27f5 f734d3b0 05dcedae ff9b7026 b930c4e5 -->

## Newest sections, in full

## An ABORTED [4i/8align] restores the pins it wrote + a partial-floor re-fetch (#1168, 2026-09-15)

[… the earlier parts of this section are in the reference file]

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
   unit and its `pkill -x vcapture` would kill the running burn; restarting the unit re-execs the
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
