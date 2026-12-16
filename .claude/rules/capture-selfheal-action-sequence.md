---
paths:
  - "scripts/lib/leg-health-guard.sh"
  - "scripts/lib/self-heal-attribution.sh"
---

# In-process USB self-heal action sequence — ONE helper, wording is watchdog-anchored (#1149)

## #1248 futility back-off — `HoldOff` (the loop can no longer run forever)

`decide_selfheal` delegates to `decide_selfheal_with_hold(..., hold_off_heals)` (production passes
`DEFAULT_HOLD_OFF_HEALS = 5`). Once the recurrence-window heal count reaches the hold threshold
(floored STRICTLY above `DEFAULT_CRITICAL_ESCALATION_HEALS`, so the "investigate" CRITICAL always
fires and gets ≥1 reset first), the decision is the new `SelfHealDecision::HoldOff { futile_resets }`
instead of yet another `Heal`: **no USB reset, no process exit** — `attempt_self_heal` logs the loud
`CRITICAL #1248 self-heal HOLD-OFF` marker (`hold_off_message`, its tag from `SelfHealMessages`) and
returns `None`. On a hold the returned state ADVANCES `last_heal_epoch_s` (so the existing
throttle/floor re-engages and the alert is re-logged at most once per period, never every window) and
CAPS `recurrence_heal_count` at the threshold; it re-arms to `Heal` only via the existing
elapsed-past-recurrence-window branch — i.e. after a genuine healthy gap. All four triggers inherit
it (it lives in the shared decision). **The streak is SHARED across all four triggers (one physical
device, one `STATE_PATH`): a futility streak built by ONE trigger returns `HoldOff` to the OTHERS
too, so once (e.g.) the #1193 over-rate trigger has held off, the #1128 grabber-STUCK trigger's USB
re-auth cure is ALSO suspended for that device until a > recurrence-window healthy gap.** This is
deliberate (the resets all hit the same device, so a device that will not stay fixed should stop
being reset regardless of which detector noticed) and low-exposure today (STUCK ships env-gated OFF;
over-rate is a cam2-only canary) — but a future "STUCK not healing" investigation should know the
hold may have been raised by a sibling trigger, not by STUCK's own count. WHY (issue 1248): cam2's ShadowCast 2 over-rate re-drifts
~10–30 min after every #1193 reset so the reset never holds and fired every ~30 min forever (each =
a ~25 s NDI outage) — worse than the over-rate, which the genlock decimation gate already absorbs.
The `#1248 self-heal HOLD-OFF` marker shares NO substring with the byte-anchored reset greps
(`#663 self-heal: USB reset attempt`), so a hold is never mis-counted as a reset; a dedicated dev1
relay watchdog for the marker is a FOLLOW-UP (same deferral as the #1193/#1200 watchdogs).

## Single source of truth
The in-process USB-reset action sequence — `load_state → decide_selfheal → match {Healthy/Throttled/Heal/HoldOff} → save_state → perform_usb_reset → pending exit code` — is ONE crate-root helper:

```
capture_rate_selfheal::attempt_self_heal(enabled, device_path, model, now_epoch_s, state_path, msgs, reset) -> Option<i32>
```

**#1311 — `enabled` gates the RESET ACTION (not detection).** When `false`, `attempt_self_heal`
logs the pure ALERT-ONLY `reset_suppressed_message(msgs, device_path, model)` and returns `None`
IMMEDIATELY (no `load_state`, no state mutation, no `perform_usb_reset`, no process exit). The alert
line's `(reset suppressed: CAMERA_BOX_CAPTURE_RATE_SELFHEAL unset)` suffix is a greppable marker
that shares NO substring with the byte-anchored reset greps (`#663 self-heal: USB reset attempt` /
`succeeded` / `DEFECTIVE`), so a suppression is NEVER mis-counted as a real reset — the same
non-collision rule the #1248 HOLD-OFF marker follows. The #1193/#1200 floored callers pass
`enabled=true` to the inner `attempt_self_heal` (they are already gated at the wrapper); the #1128
caller passes `enabled=true` (gated by its own `if`); ONLY the #656/#971 capture-rate caller passes
the `CAMERA_BOX_CAPTURE_RATE_SELFHEAL` env gate (default OFF).

Since #1201 the module also holds the TWO shared outer pieces the per-trigger-floored triggers used to duplicate:

```
capture_rate_selfheal::cooldown_elapsed(last_heal_epoch_s, now_epoch_s, min_interval_s) -> bool
capture_rate_selfheal::attempt_floored_self_heal(enabled, pending_is_none, min_interval_s, device_path, model, state_path, msgs, reset) -> Option<i32>
```

`cooldown_elapsed` is the ONE per-trigger cooldown-floor predicate (it was byte-identical in `capture_overrate` + `capture_latch_halving` before #1201; its 3 tests now live here, iterating over BOTH floor consts). `attempt_floored_self_heal` wraps the whole gated sequence the #1193/#1200 main.rs blocks used to copy inline (~35 lines each): env-gate → `pending_is_none` → epoch-now read → `load_state` → `cooldown_elapsed` floor → `attempt_self_heal`; any gate blocking returns `None` SILENTLY (matching the pre-#1201 inline floor check — only the inner helper's Throttled branch logs). The per-trigger floor CONSTS stay in their detector modules (`capture_overrate::OVERRATE_MIN_HEAL_INTERVAL_S`, `capture_latch_halving::HALVING_MIN_HEAL_INTERVAL_S`).

FOUR triggers in `vstack:cambox/src/main.rs`'s capture loop call it, each keeping its OWN guard + band-WARN line:
- **#656/#663/#971 capture-rate** — guard `if should_trigger_selfheal(jitter_confirmed, sustained_chronic)`, msgs `CAPTURE_RATE_SELF_HEAL_MESSAGES`. **Env gate `CAMERA_BOX_CAPTURE_RATE_SELFHEAL` (default OFF = ALERT-ONLY, #1311)** — passed as `attempt_self_heal`'s `enabled` first arg; when unset the reset is SUPPRESSED (alert-only, above). Default OFF because on a bkshading-relay box the relay's gphoto2 PTP polling starves the grabber on the shared xHCI root hub (issue 1229), so the capture-rate band confirms a FALSE "dying grabber" and the reset re-enumerates the whole hub that also carries the boot stick (issue 1309/1311); the genuine dying-grabber case is already covered by the dev1 attribution watchdog + the E2E leg-health gate, and a box that needs the reset sets the env to `1` in its genlock.conf drop-in. This is the LAST of the four triggers to get a gate.
- **#1128 grabber-STUCK** — guard `if grabber_stuck_selfheal_enabled && pending_self_heal_exit_code.is_none()`, msgs `GRABBER_STUCK_SELF_HEAL_MESSAGES`.
- **#1193 sustained OVER-RATE** — the detector is `vstack:cambox/src/capture_overrate.rs::CaptureOverRateTracker` (over-rate majority of the `cap-1s` buckets AND dupe-victim shed churn, both held ~5 min; the churn band is the discriminator, mirroring #1128's corrupted band). Guard = the shared `attempt_floored_self_heal(over_rate_selfheal_enabled, pending_self_heal_exit_code.is_none(), OVERRATE_MIN_HEAL_INTERVAL_S, ...)` wrapper (#1201; pre-#1201 the env-gate/is_none/`cooldown_elapsed` sequence was inlined), msgs `OVER_RATE_SELF_HEAL_MESSAGES`. Env gate `CAMERA_BOX_GRABBER_OVERRATE_SELFHEAL` (default OFF, canary on cam2 = a supervised post-merge step). It adds a 30-min PER-TRIGGER cooldown FLOOR (checked against the SHARED state file BEFORE the helper) — it deliberately does NOT touch `DEFAULT_MIN_HEAL_INTERVAL_S` (the shared 10-min throttle), so the other triggers are untouched.
- **#1200 LATCH-HALVING** — the detector is `vstack:cambox/src/capture_latch_halving.rs::CaptureLatchHalvingTracker` (the capture-side byte-identical dupe FRACTION `>= HALVED_DUPE_FRACTION_MIN`, held ~5 min; the fraction band is the discriminator, mirroring #1128's corrupted band / #1193's shed churn). Guard = the shared `attempt_floored_self_heal(latch_halving_selfheal_enabled, pending_self_heal_exit_code.is_none(), HALVING_MIN_HEAL_INTERVAL_S, ...)` wrapper (#1201, same shape as #1193), msgs `LATCH_HALVING_SELF_HEAL_MESSAGES`. Env gate `CAMERA_BOX_GRABBER_HALVING_SELFHEAL` (default OFF). Adds its OWN 30-min PER-TRIGGER cooldown FLOOR (checked against the SHARED state file BEFORE the helper), the shared throttle untouched — same shape as #1193. **The dupe signal is COUNTED in `vstack:cambox/src/main.rs` from the SAME `#889` `content_hash` the decimation gate already computes (`prev_capture_hash == Some(content_hash)` per captured frame, per 5s window) — NO change to the decimation gate's behaviour.** The USB re-auth cure is UNPROVEN for this state (it did NOT cure cam3 on 2026-08-25), so the report-only `#1200 grabber LATCH-HALVING` marker (detection) is the primary deliverable; the gated action ships OFF for pattern-symmetry.

**Adding a FIFTH trigger: call this helper — do NOT re-inline the sequence.** The blocks were duplicated (~90 lines each) before #1149; re-inlining is exactly the maintainability hazard this helper removed (a future change to one copy of a DESTRUCTIVE path silently diverges the other). A fifth trigger that wants its OWN per-trigger cooldown floor calls `attempt_floored_self_heal` (add a `SelfHealMessages` const + a floor const in its detector module); one without a floor calls `attempt_self_heal` directly (the #656/#663/#971 + #1128 shape). Never copy either wrapper's body — that copy is exactly what #1201 removed.

## The four triggers' DISCRIMINATOR bands (each keys on a DIFFERENT capture signature)

Every trigger keys on a distinct signature so no two fire on the same defect and a benign wobble reaches none:

| Trigger | Rate | Extra discriminator | cam(s) |
|---|---|---|---|
| #656/#971 capture-rate | off the negotiated rate (per-model jitter/chronic band) | — | any |
| #1128 grabber-STUCK | over-rate (`>= 61.5` fps) | AND persistent corrupted (`V4L2_BUF_FLAG_ERROR` delta `> 0`) | cam1 class |
| #1193 sustained OVER-RATE | over-rate (majority of `cap-1s` buckets `>= 61`) | AND dupe-victim shed churn (`>= 3`/window) | cam2 |
| #1200 LATCH-HALVING | **exactly on rate (60 fps, correct pace)** | **byte-identical dupe FRACTION `>= 0.70`** | cam3 |

The #1200 dupe-fraction band vs the HEALTHY baseline (a 30fps camera captured at 60fps). The halved band is a CLOSED interval — a floor (excludes healthy) AND a ceiling (excludes a frozen source):

| State | copies per unique frame | dupe fraction | verdict |
|---|---|---|---|
| healthy 30fps-into-60fps | 2× | ~0.50 (`<= HEALTHY_DUPE_FRACTION_MAX` = 0.55) | Healthy |
| dead-zone | — | 0.55–0.70 | never acts |
| latch-halved (cam3 sick) | 4× (15 unique/s in 60fps) | ~0.75 (in `[HALVED_DUPE_FRACTION_MIN 0.70, HALVED_DUPE_FRACTION_MAX 0.90]`) | Halved |
| frozen / no-signal source | ∞ (all frames identical) | ~1.0 (`> HALVED_DUPE_FRACTION_MAX` = 0.90) | never acts (that is frozen_leg / capture_wedge #945, a DIFFERENT failure) |

All three bounds are NON-OVERLAPPING and compile-locked (`const _: () = assert!(HEALTHY_DUPE_FRACTION_MAX < HALVED_DUPE_FRACTION_MIN)` and `assert!(HALVED_DUPE_FRACTION_MIN < HALVED_DUPE_FRACTION_MAX)`), so neither a healthy card's ~0.5 NOR a frozen source's ~1.0 can confirm — the same anti-reset-spam invariant #1128's corrupted band and #1193's shed churn provide. **Two scope limits (both reasons the reset ships default-OFF):** (1) the dupe fraction is measured on the CAPTURE side (raw `content_hash` compares, before decimation), NOT the recording-verdict delta histogram — the verdict's downstream `dup_fraction ~0.5` reads a different point in the pipeline; (2) the counting lives inside `main.rs`'s `if out_interval_ns > 0` block (GENLOCK-PACED capture only — an unpaced box never feeds the tracker), and the band assumes a 30fps-camera-into-60fps-capture geometry (a native-60p camera halved reads 0.5 and is invisible; a native-15fps mode reads 0.75 and is indistinguishable) — a LIVE reset gate would need a per-`GrabberModel`/camera-fps band first.

**Attribution/watchdog scope (#1193/#1200, mirrors #1128):** the over-rate AND latch-halving reset lines carry distinct tags (`#1193 over-rate self-heal` / `#1200 latch-halving self-heal`), so — like the #1128 reset — neither is matched by `self_heal_reset_grep_pattern` (`#663 self-heal:`) or `capture_rate_defect_grep_pattern_hard`. Threading each into the dev1 self-heal-attribution table (`restart_event_kind_patterns`) + a per-trigger dev1 alert watchdog (the #1128 pattern) is a FOLLOW-UP for when the respective canary graduates — not shipped here, since both resets ship default-OFF (never fire unattended), so the attribution gap is cosmetic while the canaries are armed. (Note: `frozen_leg`/`self_heal_reset` were RESTORED to blocking by issue 905 item 2 — no longer the #914 report-only state — so once a canary graduates to default-ON its attribution wiring becomes load-bearing, not cosmetic.)

## Trigger-specific wording lives in a struct, not in copied log lines
`SelfHealMessages { tag, critical_prefix, defect_word }` + the two `pub const`s carry the ONLY per-trigger differences; the 4 pure `*_message` builders (`throttled_message`, `save_state_failed_message`, `reset_success_message`, `reset_failed_message`) build every emitted line. To add a trigger, add a const — never a new copy of the format strings.

## The emitted strings are BYTE-ANCHORED by dev1 watchdogs — never drift them
No test reads `vstack:cambox/src/main.rs` source. Instead the emitted log lines are grep-anchored:
- `tests/harness_capture_rate_guard.rs` — `capture_rate_defect_grep_pattern_hard` keys on the substring `#663 self-heal: USB reset attempt` (and `#656 …DEFECTIVE`, `#971 …CHRONIC`).
- `tests/harness_self_heal_attribution_895.rs` — `self_heal_reset_grep_pattern` matches the same reset-success line.

Both test `scripts/lib/*` grep patterns against HARDCODED samples of these lines. A wording change that drops an anchored substring (a) makes the dev1 watchdogs stop matching real journal lines — SILENTLY — and (b) fails those tests at CI. Preserve the substrings on ANY change; the builder unit tests in `capture_rate_selfheal.rs` assert the full lines byte-for-byte to catch drift early.

## The reset is INJECTED (testability); the caller owns store/pending
`reset: impl FnOnce(&str) -> anyhow::Result<()>` — production passes `perform_usb_reset`; tests pass a fake so the sequencing is unit-testable at crate-root default features WITHOUT firing a real USB re-enumeration. The helper returns `Some(SELF_HEAL_EXIT_CODE=77)` on a successful reset, `Some(SELF_HEAL_RESET_FAILED_EXIT_CODE=78)` on a failed one, `None` on Healthy/Throttled. Each caller applies `running_capture.store(false, Ordering::Relaxed); pending_self_heal_exit_code = Some(code)` only on `Some` — do NOT move store/pending into either helper. Since #1201 the floored callers hand the `is_none()` double-reset guard's RESULT into `attempt_floored_self_heal` as the `pending_is_none` bool (the wrapper gates on it first); the non-floored callers still check it inline. The mutation itself always stays with the caller.

## Verifying a change
A byte-fidelity diff of builder output vs the pre-change strings extracted from git; `capture_rate_selfheal` is a DEFAULT-feature module, so its `#[cfg(test)]` tests run under plain `cargo test`. Two `clippy -D warnings` heuristics have actually bitten this area: `assertions_on_constants` (a runtime `assert!` over consts in a test — the #1200 🔴; use `const _: () = assert!(...)` instead) and `nonminimal_bool` (a `!a || !b` gate — the #1201 🟡; write `!(a && b)`).

## Router entry (moved from CLAUDE.md, issue 1552)

- In-process USB self-heal action SEQUENCE — ONE helper `capture_rate_selfheal::attempt_self_heal(...)` that ALL FOUR triggers call (#656/#663/#971 capture-rate, #1128 grabber-STUCK, #1193 sustained OVER-RATE, #1200 LATCH-HALVING; add a 5th via a `SelfHealMessages` const, never a re-inlined copy), plus the #1201 shared outer pieces for the per-trigger-floored triggers: `cooldown_elapsed` (the one floor predicate) + `attempt_floored_self_heal` (env-gate → pending-is-none → floor → attempt, the wrapper both #1193/#1200 main.rs blocks now call); each trigger keys on a DIFFERENT capture signature (see the four-trigger discriminator-band table in the rule); emitted log lines are BYTE-anchored by dev1-watchdog grep patterns (harness_capture_rate_guard / harness_self_heal_attribution_895 test scripts/lib patterns vs hardcoded samples — neither reads main.rs), so preserve substrings; the real reset is injected for testability, #1149/#1193/#1200/#1201) → `.claude/rules/capture-selfheal-action-sequence.md` (auto-loads on its `paths:`)
