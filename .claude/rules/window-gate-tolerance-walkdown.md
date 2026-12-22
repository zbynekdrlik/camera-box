---
paths:
  - "scripts/cambox_segments.py"
---

# Walking WINDOW_COPIES_GAPS_TOLERANCE down (or up) is a DATA-FIRST step, gated on rig-verified deploy segregation

The full text of this rule is in `.claude/rules-reference/window-gate-tolerance-walkdown.md`, which is not loaded automatically: before you change this area, grep that file for the topic, or take the line number from the index, and read that section there.

## Index of the full text (line number: section)

- 5: #1132 (owner mandate, 2026-08-19) — the tolerance NO LONGER folds into `overall_pass`
  - 11: `WINDOW_COPIES_GAPS_TOLERANCE`
  - 13: `copies_gaps_tolerance_gates_overall_pass() -> false`
  - 18: `optical_floor::gates_overall_pass()`
  - 21: `segment_singleton_allowance_gates_overall_pass() -> true`
  - 31: Consequence for a future walk-down:
- 38: #1220 (owner mandate, 2026-08-29) — seam 2 RE-ARMED by OVERRIDE, not by meeting the precondition above
  - 52: #1243 (relax-to-green) + #1242 (walk-back) — VERIFY the fold state BEFORE a "relax/restore the strict per-segment fold" ticket; its premise…
  - 67: Second walk step (still #1243, 2026-08-31): 0.93 → 0.90.
  - 75: #1250 changed the GATED FIELD — re-derive the floor from `beat_corrected_uniform_fraction`, not derived.
  - 84: Reusable shape for a FUTURE seam like this one — "precedence supersession", distinct from every flag-flip pattern in…
  - 97: Even a "doc/test-only, self-adjusting, zero production logic change" claim still needs the review step.
- 106: #1169 (owner, 2026-08-22) — the `<=1/<=1` SINGLETON allowance (seam 4) + its re-tighten to zero
- 133: 1. Mine the distribution from `/tmp/recording-e2e-*/verdict-*.json`
- 145: 2. Segregate pre-fix vs post-fix by the RIG-VERIFIED deploy time — this is load-bearing
- 162: 3. Pick the tightest value the STEADY post-fix data supports — never below it
- 170: 4. Both-directions test update
- 200: 5. The walk-down stays on ITS ticket
- 205: Third walk step (issue 1243, 2026-08-31): `WINDOW_COPIES_GAPS_TOLERANCE` 3 -> 5
- 217: Per-CAMBOX override seam — a FIFTH, orthogonal seam (issue 1251, 2026-09-01)
  - 225: **The seam:** `WINDOW_COPIES_GAPS_TOLERANCE_PER_CAMBOX: &[(&str, u32)] = &[("CAM2", 25)]` + `copies_gaps_tolerance_for_cambox(cambox)`…
  - 231: EXACT-MATCH on the label — the load-bearing gotcha.
  - 239: Per-window applied tolerance is carried on the segment.
  - 246: Walk-back = set the map to `&[]`
- 253: Issue 1242 walk-BACK (2026-09-16): tol 5 -> 2 + uniformity floor 0.90 -> 0.95 (interim, n=1 post-fix)
  - 272: `wcg`=windows_with_copies_or_gaps; `w_fail_strict`=windows_failed_report_only (windows a strict `copies==0&&gaps==0` fold would RED); worst…
  - 276: The DECISION and its two subtleties:
  - 297: CAM2 per-cambox 25 KEPT + its removal precondition PINNED data-conditionally.
  - 304: Walk-UP/RESTORE prose-staleness gotcha (issue 1242 review round-trip).
- 316: Issue 1242 STRICT-ZERO RESTORE (2026-09-16, FINAL step): both seams disarmed, CAM2 override dropped
  - 330: `w_fail_strict` = `windows_failed_report_only`; `CAM2 max` = the new `cam_max` column (worst `max(copies,gaps)` for CAM2, the…
  - 333: >= 2 consecutive strict-clean post-cure runs MET
  - 338: The `WINDOW_COPIES_GAPS_TOLERANCE` const is KEPT at 2, NOT set to 0.
  - 349: CAM2 per-cambox override DROPPED (`&[]`).
  - 355: Guard rail (the one-line report-only revert).
- 362: SEAM-FLIP (disarm/re-arm) has a DIFFERENT consumer sweep than a CONST-WALK — the probe-gated overall_pass fold tests (issue 1242…
  - 373: The exact break-signature detector (run it before pushing any seam flip):
  - 382: The full consumer list a seam flip must sweep (issue 1242):
- 393: 16.9.2026 (release PR 1326 E2E attempt 2) — the strict-zero restore REDDED the 3rd splitter-fed run; the guard rail was pulled (full revert…
- 411: Issue 1242 (task 1, 17.9.2026): DATA-FIRST attribution — the residual churn is DOWNSTREAM, per-box cadence is a COVARIATE
  - 423: All 9 events → DOWNSTREAM (0 SOURCE).
  - 429: The counterfactual kills the grabber-cadence story.
  - 436: The survivor does NOT track the worst grabber.
  - 444: Consequence for the strict-zero restore trail:
- 455: Issue 1242 (task 2, 17.9.2026): the walk-down LANDED — the `<=1/<=1` singleton band GOVERNS, CAM2 override dropped
  - 462: `copies_gaps_tolerance_gates_overall_pass()` `true` -> `false`
  - 464: `segment_singleton_allowance_gates_overall_pass()` stays `true`
  - 467: `WINDOW_COPIES_GAPS_TOLERANCE_PER_CAMBOX` `&[("CAM2", 25)]` -> `&[]`
  - 470: `WINDOW_COPIES_GAPS_TOLERANCE` STAYS 2 as the REPORT-ONLY observability lens (shapes `relaxed_pass` only), NOT the fold governor — a…
  - 475: Band-safety data (the 5 post-cure splitter-fed runs, `all_cambox_continuity.segments[]`, mined live from…
  - 492: This is the SEAM-FLIP consumer sweep in action
- 503: Router entry (moved from CLAUDE.md, issue 1552)

<!-- rules-split cb6cfab2 14c9dd00 9ce6bc9e 281bfac6 42b49313 754e8d6c db15c721 2a211d68 1c42632c b8ade9af e3623222 a75bbc62 15498d8e c7be1574 0b08bd94 7c151b38 e0b224a5 2d66f707 53e2903c 9290b918 6b302ab9 c2c55134 cc92d1de 53f40b74 15d30629 2e8e8a34 d9ab578a ea356521 f430ae3a a834e378 c7c45503 b8f48430 ff9b7026 e50c5be4 -->

## Newest sections, in full

## Issue 1242 STRICT-ZERO RESTORE (2026-09-16, FINAL step): both seams disarmed, CAM2 override dropped

[… the earlier parts of this section are in the reference file]

1. **>= 2 consecutive strict-clean post-cure runs MET** (977889848 + 2019585820, plus 180691712,
   all `windows_failed_report_only == 0`). So the restore = DISARM BOTH seams
   (`copies_gaps_tolerance_gates_overall_pass()` AND `segment_singleton_allowance_gates_overall_pass()`
   -> `false`), routing `decide`'s fold to the `else` arm (`copies == 0 && gaps == 0`). This is a
   ONE-FUNCTION flip per seam; the mechanism stays wired (`gate-allowance-restore-red-green`).
2. **The `WINDOW_COPIES_GAPS_TOLERANCE` const is KEPT at 2, NOT set to 0.** Once the seams are
   disarmed the BLOCKING fold ignores the const entirely (the `else` arm has no tolerance term), so
   its value is pure OBSERVABILITY. It stays 2 as the #1132/#1220 dormant lens so `relaxed_pass`
   still reports what a tol-2 rescue WOULD say -- a `relaxed_pass==true`, `overall_pass_term==false`
   window is the disarmed rescue visibly doing nothing (the #1132 masking guard). Run 622403283's
   CAM1 gap reads exactly this: `windows_over_copies_gaps_tolerance=0` (within the tol-2 lens) yet
   `windows_failed_report_only=1` (strict-failing). Setting the const to 0 would collapse
   `relaxed_pass` into `strict_pass` and destroy that visibility, and would shrink the probe-gated
   `switch_schedule_continuity.rs` `over_by_one = TOL+1` fixture to the minimal 1-slot edge. So "tolerance 0" is honoured for the FOLD (the else arm tolerates
   zero) without the const going to 0. A future re-arm re-calibrates the const from fresh data.

**CAM2 per-cambox override DROPPED (`&[]`).** cam2 became splitter-fed ~16.9 13:00 (the imag-HDMI
projection tap retired with imag-nb, issue 1316); all four post-16.9 splitter-fed runs read CAM2 0/0
on every window (the `CAM2 max` column = 0), so the issue-1249 HW carve-out is no longer needed. The
lookup machinery (`copies_gaps_tolerance_for_cambox`, `decide_with_tolerance`, the per-window field)
stays fully wired -- the empty map is the tested walk-back state.

**Guard rail (the one-line report-only revert).** Attempt 1 (622403283) carried one CAM1 gap 0/1 --
under strict-zero it correctly REDs `overall_pass` (the owner's "copies=0 must block" directive). If
a healthy-chain run ever reds on ONLY these seams, the documented revert is re-arming
`copies_gaps_tolerance_gates_overall_pass() -> true` (back to the tol-2 fold) -- a data-thin
false-red safety valve, NEVER a silent widen. Data table reproduced by
`scripts/window_gate_walkdown.py 02b53180b 7e8efff6a`.

## SEAM-FLIP (disarm/re-arm) has a DIFFERENT consumer sweep than a CONST-WALK — the probe-gated overall_pass fold tests (issue 1242 review-caught)

Step 4 above ("both-directions test update") covers a CONST walk (literal fixtures pinned at the old
boundary). **Flipping a FOLD SEAM (`copies_gaps_tolerance_gates_overall_pass()` /
`segment_singleton_allowance_gates_overall_pass()` true<->false) is DIFFERENT and breaks a set the
const-walk sweep misses:** every probe-gated test that folds `overall_pass` through
`segment_continuity` -> `decide_with_tolerance(...).overall_pass_term`. These live in
`vstack:cambox/src/probe/recording_segments.rs` + `vstack:cambox/src/bin/recording-verdict.rs`, are `#[cfg(feature="probe")]`,
so a default-feature check never compiles them. Issue 1242's strict-zero restore shipped a first pass that
left ALL of them asserting the OLD absorbing behavior; an adversarial review caught it.

**The exact break-signature detector (run it before pushing any seam flip):** a test asserting
`overall_pass == true` (json!(true) or `assert!(v.overall_pass,`) while ALSO asserting
`windows_failed_report_only` at a NONZERO value — that is "a strict-failing window absorbed into
overall_pass", exactly what disarming the seams inverts. A pure-Python fn-splitter over both files
finds them (see the issue-1242 lane). It does NOT catch tests with no `windows_failed_report_only`
assertion (e.g. a `two_or_three_copies` overall-only test, or the boundary differential's
at-tolerance fixture), so ALSO grep every positive `overall_pass`/`json!(true)` and check its
window is genuinely clean (0/0) vs a nonzero absorbed one.

**The full consumer list a seam flip must sweep (issue 1242):**
- `vstack:cambox/src/probe/recording_segments.rs`: the copies/gaps absorption tests (single-copy, copy-stale,
  non-adjacent-freeze, benign-reorder-gap, mixed-run, two-or-three-copies) + the per-cambox override
  end-to-end test (`per_cambox_override_...` — dropping the map also changes its
  `copies_gaps_tolerance`/`relaxed_pass`/`windows_over_copies_gaps_tolerance` assertions).
- `vstack:cambox/src/bin/recording-verdict.rs`: `all_cambox_continuity_single_copy_...` + the boundary
  differential `copies_gaps_tolerance_boundary_gates_overall_pass_...` at-tolerance fixture (+ its
  fn doc + the "(a) must NOT swing" inline comment).
- NOT affected: the v4l2 CAPTURE-leg band (`camleg_capture_band` / `v4l2_dropped`, issue 1169) is a
  SEPARATE seam that does not call these two functions — confirm it's independent, don't invert it.

## 16.9.2026 (release PR 1326 E2E attempt 2) — the strict-zero restore REDDED the 3rd splitter-fed run; the guard rail was pulled (full revert to the .632 fold)

Run 35136632198 (RECORDING_E2E_RUN_ID 443513281) failed ONLY on the per-segment fold: CAM2 window 1
copies=1 (`tick_before == tick_after`, `paired_with_catchup=false`) + gaps=1 (issue-883 net-span
fallback), CAM2 window 2 gaps=1; every other window 0/0, A/V measured on 7 cams, painter CLEAN,
`relaxed_pass=true` on both. The two clean runs the restore was calibrated on were a thin sample.
Rather than the "re-arm only the tol-2 seam" one-liner, the supervisor `git revert`ed the THREE code
commits of the restore (`076c56542` probe-fold consumers, `beb2a3254` seam flips + CAM2-override
drop, `a2f6c72a2` strict pin test) — a MIXED state (tol seam armed, singleton disarmed, CAM2
override dropped) has no matching probe-gated test expectations anywhere, so the exact .632 fold
(CI-green + rig-green) was the only proven state. The docs/mining-tool commits stay. Issue 1242 stays OPEN: the residual churn is
NOT root-caused. Data point from this run's per-box burn logs (mean of the last 20 `Streaming:`
5 s windows): cam2 captured **299.4** / 300.5 emitted, cam1 299.7 / 300.6, cam3–7 ≥ 300.2 — the
two under-cadence GRABBERS are the copy/gap sources (emit-fill repeats → a recording copy when it
lands in strih's 30 fps decimation → the 883 net-span gap), not FIFO/optics. Re-entry for the
strict restore: fix the cam1/cam2 capture cadence first, then ≥ 5 clean runs, then the seam flips
(with the consumer sweep above).

## Issue 1242 (task 1, 17.9.2026): DATA-FIRST attribution — the residual churn is DOWNSTREAM, per-box cadence is a COVARIATE

The 16.9. supervisor note above (from run 443513281's per-box `Streaming:` means) read the residual
as GRABBER-owned: cam1/cam2 capture ~0.1–0.2 fps under the 60 Hz emit cadence, so the emit-fill
repeat → a recording copy. Task 1 mined that hypothesis to the ground with a new pure tool
(`scripts/residual_churn_attribution.py` + `tests/python/test_residual_churn_attribution_1242.py`).
It aligns EVERY residual event's `wall_clock_epoch_s` to that cambox's OWN burn log and
classifies the SOURCE side (5-s `Streaming:` sent−captured deficit; 1-s `#707 emit-1s/cap-1s`
deficit; the `(#889) dupe-preferring decimation` line's `late-dupe copies emitted` and `starvation
last-frame repeats`). Verdict, from 5 post-cure splitter-fed runs (977889848, 2019585820, 443513281,
605445038, 1249662438; genlock 7e8efff6a / ca46fc166), 9 residual events:

- **All 9 events → DOWNSTREAM (0 SOURCE).** No event carries an anomalous source signal: the cambox
  emitted **ZERO `late-dupe copies` in every window of every run** (it never itself put a duplicate
  into NDI), no corruption ROSE above each box's steady floor at an event, and no 5-s deficit ever
  reached the ≥3 burst floor (the steady background is 1–2). The copy signature `tick_before ==
  tick_after` + a same-box `883` net-span gap within ~10 s = the genlock-FIFO hold-then-catchup /
  60→30 decimation-phase limit cycle (painter CLEAN, cited).
- **The counterfactual kills the grabber-cadence story.** cam1 & cam2 carry a LARGE, steady
  CAPTURE DEFICIT — `total_emitfill` = the run-summed `sent − captured` deficit, ~90–110 emit-fill
  frames PER RUN (the finer `starvation last-frame repeat` on-box counter is even larger, ~100–245)
  — in EVERY run, INCLUDING the two fully-clean 0/0 runs: **609 emit-fill (capture-deficit) frames
  across the clean runs produced 0 residuals.** Copy survival ratio ≈ **0.0026** (4 recording copies
  per 1562 source emit-fills). A grabber-owned defect would show residuals proportional to the
  emit-fill rate (dozens per run on cam2); we see 0–2.
- **The survivor does NOT track the worst grabber.** In 605445038 the singletons landed on CAM7
  (mean_cap 300.5, only 42 emit-fills) AND CAM1 (a worst-tier grabber, 94 emit-fills) while CAM2
  (also 94 emit-fills, tied-worst) read 0/0 — i.e. of the two tied-worst grabbers only one got a
  residual and a healthy-cadence box got the other; residuals landed on a non-worst-emit-fill
  grabber in 2/3 runs. cam1/cam2's under-cadence is REAL and persistent
  (mean_cap 299.8–300.1 vs cam3–7 300.4–300.6) but it only supplies the raw material — WHICH box and
  WHEN a survivor lands is decided downstream (decimation phase + FIFO), stochastically.

**Consequence for the strict-zero restore trail:** the residual is an IRREDUCIBLE ≤1/≤1 steady-state
noise floor of the 60→30 decimation + genlock FIFO at this splitter topology, NOT a fixable source
fault (`calibrate-artifact-vs-fix-robustness`). A grabber self-heal threshold change (issue 1193 /
1200 / #656 capture-rate class) would NOT remove it (the clean runs already carry the same grabber
deficit with 0 residuals). The honest recommendation is to KEEP the #1169 `<=1/<=1` singleton
allowance (or the tol-2 seam) as the calibrated floor and gate on `>=2` — do NOT restore absolute
strict-zero, because there is no root cause to fix and it will RED any run where one FIFO hold
survives (exactly what killed run 443513281). Only if the owner insists on strict-zero would the
sole lever be reducing the cam1/cam2 capture-rate deficit at the driver/USB level — and even a
perfect cadence would not guarantee zero (a genlock FIFO hold can still create a `<=1` copy).

## Issue 1242 (task 2, 17.9.2026): the walk-down LANDED — the `<=1/<=1` singleton band GOVERNS, CAM2 override dropped

Task 1's attribution (churn is DOWNSTREAM, irreducible, per-box cadence a covariate) was accepted
by the supervisor ROZHODNUTÉ (comment 5706131227): absolute strict-zero is DROPPED (unattainable on
an irreducible floor; it RED-ed run 443513281), and task 2 is REDEFINED as the walk-down to the
owner's 22.8. issue-1169 `<=1/<=1` singleton band. The three code changes (in `vstack:cambox/src/window_gate.rs`):

- **`copies_gaps_tolerance_gates_overall_pass()` `true` -> `false`** (seam 2 DISARMED). `decide`'s
  `if`/`else if` fold then falls through to the still-armed seam 4 singleton band.
- **`segment_singleton_allowance_gates_overall_pass()` stays `true`** and now GOVERNS the fold: a
  window with `copies <= 1 && gaps <= 1` is absorbed into `overall_pass_term` with the loud
  `segment_singleton_note` / `windows_singleton_allowance_consumed`; `>= 2` of either REDs.
- **`WINDOW_COPIES_GAPS_TOLERANCE_PER_CAMBOX` `&[("CAM2", 25)]` -> `&[]`** (override DROPPED). cam2
  became splitter-fed ~16.9 13:00, so it is a normal splitter leg; the lookup machinery stays wired.

`WINDOW_COPIES_GAPS_TOLERANCE` STAYS 2 as the REPORT-ONLY observability lens (shapes `relaxed_pass`
only), NOT the fold governor — a `relaxed_pass==true`/`overall_pass_term==false` window (copies/gaps
in `[2, 2]`) is the disarmed rescue visibly doing nothing (the #1132 masking guard). The uniformity
floor `UNIFORM_FRACTION_MIN` is UNTOUCHED (stays 0.95).

**Band-safety data (the 5 post-cure splitter-fed runs, `all_cambox_continuity.segments[]`, mined
live from `/tmp/recording-e2e-<ID>/verdict-<ID>.json`):**

| run | overall (as generated) | max copies | max gaps | nonzero windows | w_fail_strict | w_over_tol |
|---|---|---|---|---|---|---|
| 977889848 | true | 0 | 0 | (none) | 0 | 0 |
| 2019585820 | true | 0 | 0 | (none) | 0 | 0 |
| 443513281 | false* | 1 | 1 | CAM2 1/1, CAM2 0/1 | 2 | 0 |
| 605445038 | true | 1 | 1 | CAM7 1/1, CAM1 1/1 | 2 | 0 |
| 1249662438 | true | 1 | 1 | CAM1 1/0, CAM2 0/1 | 2 | 0 |

`*` run 443513281's stored `overall_pass=false` was generated under the (since-reverted) absolute
strict-zero fold — the run that RED-ed on one surviving `<=1/<=1` FIFO hold. Under the singleton band
it is ABSORBED (all its windows are 1/1, 0/1). Across all five runs the worst window is copies=1 /
gaps=1 — inside the band; a 2 reds. CAM2's own windows are all within the default (1/1, 0/1), so the
override is safe to drop.

**This is the SEAM-FLIP consumer sweep in action** — the probe-gated `overall_pass`-fold tests in
`vstack:cambox/src/probe/recording_segments.rs` + `vstack:cambox/src/bin/recording-verdict.rs` (the single-copy/copy-stale/
non-adjacent-freeze/benign-reorder/mixed-run absorption tests, the boundary differential, the
per-cambox override end-to-end test) were re-pinned from the tol-2 absorbing semantics to the
`<=1/<=1` singleton semantics (singleton note/count now FIRE on a `<=1/<=1` window; 2 copies now RED;
CAM2 is a normal box). The `vstack:cambox/tests/verdict_gate_strict_fold_1242.rs` pin file was re-pinned to the new
state. **Guard rail (the one-line report-only revert):** if a healthy-chain run ever reds
on ONLY these seams, re-arm `copies_gaps_tolerance_gates_overall_pass() -> true` (back to the tol-2
fold) — a data-thin false-red safety valve, NEVER a silent widen. Data reproduced by
`scripts/window_gate_walkdown.py 02b53180b 7e8efff6a`. Issue 1242's walk-back trail closes with this.

## Router entry (moved from CLAUDE.md, issue 1552)

- Walking `WINDOW_COPIES_GAPS_TOLERANCE` up/down = a DATA-FIRST step (mine the verdict per-window copies/gaps distribution, segregate pre/post-fix by the RIG-VERIFIED genlock-OBS deploy time — verdicts record no version — exclude convergence-transient + dead-painter runs, step to the tightest value the steady post-fix data supports, keep the walk-down on its own ticket; #1031) → `.claude/rules/window-gate-tolerance-walkdown.md` (auto-loads on its `paths:`)
