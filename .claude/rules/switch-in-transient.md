---
paths:
  - "scripts/switch_schedule.py"
---

# Switch-in transient classifier (issue 1144) — a fail-closed excusal that must never hide real loss

`vstack:cambox/src/switch_in_transient.rs` is a PURE crate-root classifier the imag per-segment content sweep
(`recording-verdict.rs`) calls to recognize an imag NDI-receiver **spin-up transient**: burns
missing for ~10 s right after the imag program cuts to a camera, then clean. A classified transient
is ATTRIBUTED to the cold-cut measurement (excused from `imag_overall_pass`) instead of failing the
content gate on it. The whole point is to excuse THAT one artifact without a blind boundary trim
that would also hide REAL leading loss (issue 1144 branch a, rejected).

## It is REPORT-ONLY and folds ONLY through the content seam

The excusal is `content_pass = raw_pass || sit.is_transient`, folded via
`imag_leg_gate::content_folds_into_overall_pass(imag_overall_pass)` — the CONTENT seam, whose
`content_gates_overall_pass()` is `false`. So excusing a segment changes NO blocking outcome today.
NEVER wire the excusal into the blocking presence/verification side of the #1142 split (the
whole-recording `node_verdict_for_imag` fold, or the stream sweep's own `seg.overall_pass`). The raw
per-segment `pass` stays honest in the JSON; the imag facet also carries `content_overall_pass_raw`
(the un-excused AND) so the raw signal is never lost, and every classified transient is surfaced on
its segment (`switch_in_transient: true`) AND under `cold_cut_onset.imag_switch_in_transients`
(never silently dropped).

## The discriminator is FAIL-CLOSED by construction — do not loosen it

`classify` is a CONJUNCTION; ANY criterion failing leaves the segment a content failure (the cheap
direction while report-only). The criteria (see the constants + doc in the module): cut-adjacent
window (DERIVED at the call site from the schedule — `wi==0 || prev.cambox != cur.cambox` — never
asserted always-true); burns present + `undecodable==0`; optical not DRIFTING
(`|avg_step-expected| <= AVG_STEP_DEV_MAX`) AND not STALLING in a long run
(`max_stuck_run <= MAX_STUCK_RUN_ALLOWED`, so a hard freeze/blackout that catches up — `avg_step≈1`
but a huge stuck run — is NOT excused; `avg_step` alone is a drift guard, NOT freeze protection);
loss ONSET at the cut (`first_missing - first_id <= ONSET_OFFSET_MAX_IDS`); a leading BURST (maximal
prefix run within `RECOVERY_GAP_IDS`) that is SUBSTANTIAL (`>= MIN_TRANSIENT_MISSING`, so a few real
drops are NOT excused — the #583 single-frame-drop shape stays a failure), BOUNDED
(`<= MAX_TRANSIENT_SPAN_FRAC` of the id-span, so a half-window-dead camera is NOT excused), and in a
DENSITY BAND (`BURST_DENSITY_MIN .. BURST_DENSITY_MAX` around the positive's ~0.55, so a sparse /
periodic loss below AND a near-total burn blackout above are BOTH rejected); a clean RECOVERY
(`residual <= MAX_RESIDUAL_AFTER_BURST`, the tightest bound that still accepts the positive's 6-tail,
so a double-burst / non-recovering loss is NOT excused); and the optical stuck EXPLAINED by the burn
transient (`stuck_density*span_frames <= missing*(1+STUCK_VS_MISSING_TOL)`, so an independent optical
freeze stacked on the burst is NOT excused). The adversarial unit tests pin each of these — keep them
green. (An adversarial REVIEW hardened the first-cut floors into this band after finding they excused
a hard freeze, a small drop, a periodic loss, a total blackout, and an independent stuck.)

## n=1 calibration — the constants are conservative and MUST be re-validated at the flip

The thresholds were calibrated from exactly ONE real positive (verdict-276174336 CAM3 window 1) +
the 38 healthy zero-loss segments across the .611/.613/.614 baseline runs. That is thin. Before the
content gate flips blocking (issue 1144 item 2, a supervisor/rig-ops **sick-camera discrimination
run** — cam1 1/60 shutter via bkshading relay, or a deliberately-dropped imag burn), RE-VALIDATE:
the sick run's mid-window / sustained / frozen fault MUST read `is_transient == false` (not
excused). NEVER widen a constant so a red simply passes — that is the exact "calibrate on the
artifact, not the chain health" trap the imag-leg work already burned on.

## Pure decision at the crate root; RED->GREEN with a stub

Put the pure decision at the crate root (`switch_in_transient.rs`, no deps) and unit-test it there,
not inside the probe-gated `probe` module / `recording-verdict.rs`. The RED->GREEN discipline
applies: commit the tests + a STUB that returns not-transient/not-backed (`[red]`, verify the
positive test fails against it), then the real impl (`[green]`).

## Router entry (moved from CLAUDE.md, issue 1552)

- Switch-in transient classifier (issue 1144, REPORT-ONLY): `vstack:cambox/src/switch_in_transient.rs` recognizes an imag NDI-receiver spin-up transient (a dense leading burn-loss burst that recovers after a program cut) so the imag per-segment sweep ATTRIBUTES it to cold-cut instead of failing the content gate — FAIL-CLOSED (never excuse a few-drop/half-window-dead/mid-window/sparse/non-recovering/frozen/independent-stuck shape); folds ONLY through the report-only content seam; n=1 calibrated → the constants MUST be re-validated against the item-2 sick-camera run before the flip, never widened so a red passes → `.claude/rules/switch-in-transient.md` (auto-loads on its `paths:`)
