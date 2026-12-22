---
paths:
  - "scripts/clock-offset-guard.sh"
  - "scripts/lib/dantesync-clock-discipline.sh"
  - "scripts/dantesync-gate.sh"
  - "scripts/verify-strih.sh"
  - "scripts/verify-imag.sh"
  - "scripts/dantesync-maintenance-gate.sh"
  - "tests/clock_offset_guard.rs"
  - "tests/dantesync_gate.rs"
  - "tests/python/test_clock_discipline_1372.py"
  - "tests/fixtures/dantesync_clock_discipline_1372.tsv"
  - "tests/fixtures/dantesync_status_1372/**"
---

# DanteSync clock-offset gate (#8 precondition) — grading paths, slew lineage, test seams

`scripts/dantesync-gate.sh` (#7) is the recording-E2E precondition: every DanteSync node must be
NTP-in-bound AND PTP-locked. `scripts/clock-offset-guard.sh` holds its PURE, unit-tested functions
(sourced by `tests/clock_offset_guard.rs` via its `BASH_SOURCE != $0` guard; the gate's own e2e is
`tests/dantesync_gate.rs`).

The full text of this rule is in `.claude/rules-reference/dantesync-clock-offset-gate.md`, which is not loaded automatically: before you change this area, grep that file for the topic, or take the line number from the index, and read that section there.

## Index of the full text (line number: section)

- 10: dantesync 1.9.0: grade the CLOCK DISCIPLINE and the DATE MASTER, never the bare phase_slew flag (issue 1372)
  - 21: `clock_discipline_class STATUS` -> `PTP_PHASE_LOCK` (`clock_discipline=ptp_phase_lock` AND `ptp_phase_locked=true`) | `LEGACY_SLEW`…
  - 35: `date_master_verdict STATUS MARGIN_US` -> `none` (not `date_authority=master`) | `ok` | `out` | `unknown`: the NTP master (strih-snv) owns…
  - 48: The journal path (verify-strih check 6, the verify-imag fallback, the gate's linux journal FALLBACK) calls `dantesync_journal_clock_verdict…
  - 59: **Wiring.** `dantesync-gate.sh` `grade_http_node`: the median-only (master) branch takes the date bound only when the date verdict is…
  - 71: **Parity table.** `tests/fixtures/dantesync_clock_discipline_1372.tsv` (case, status, class, date_verdict at margin 1000 us, unlocked…
  - 81: Gotcha: a bash grep parser and its python twin disagree on odd JSON values.
  - 91: Gotcha: editing EVERY row of the TSV (a new column) trips the secret-staging hook.
  - 97: dantesync 1.11.0: the date master is graded on its MICRO-corrections (issue 1372, design 5846047309)
    - 104: `date_micro_active` (bool)
    - 105: `date_micro_last_us` (i64 or null)
    - 106: `date_correction_rate_ms_per_min`
    - 107: `date_correction_falling_behind` (bool)
    - 108: `date_micro_paused` (bool)
    - 110: Grading 1.11.0 on the step bound would let a master that stopped correcting read ok for ~45 min.
    - 112: Capability, never a version string.
    - 123: **ONE micro knob**: `DATE_MASTER_MICRO_BOUND_MS` (env `DANTESYNC_DATE_MICRO_BOUND_MS`, default 5; empty = default on both twins).
    - 129: `date_master_check` rc 4 = PAUSED
    - 133: The journal path grades the master by the capability its OWN `/status` reports (design 5847562945, part b).
    - 165: Deliberately stricter than dantesync.
    - 169: **Fixtures.** `strih-snv-master-1.11.1.json` / `stream-slave-1.11.1.json` are LIVE read-only captures (`curl -s…
  - 177: dantesync 1.12.0: a DAILY-mode date master is graded on its NIGHTLY schedule (issue 1372, design 5850538767)
    - 185: `date_correction_mode`: `"daily"` / `"micro"` on an anchored master, `""` elsewhere
    - 186: `date_daily_next_utc`: the RFC 3339 UTC second `YYYY-MM-DDTHH:MM:SSZ` of the next window, or null
    - 187: `date_daily_last_step_ts` (u64 or null) and `date_daily_last_step_ms` (f64 or null)
    - 189: The rules:
    - 191: **Where it lives.** The daily grading is its own lib, `scripts/lib/dantesync-date-daily.sh`, sourced by `dantesync-clock-discipline.sh`…
    - 195: **Decide the mode FIRST.** A 1.12.0 master still serializes `date_correction_falling_behind` (serde default, always false in daily mode).
    - 202: **The daily verdict** (`_date_master_daily_verdict TEXT MARGIN DAILY_MS NOW_S`, python `_date_master_daily_verdict`) is PURE: NOW_S is an…
    - 218: "now" is read in ONE place:
    - 224: **Bound + lines.** `date_master_effective_bound_us` gives a daily master `max(base, daily*1000 + margin)` = 3001000 us, and so does a…
    - 235: **Journal path.** `journal_date_grade_from_step` checks the daily mode before micro and returns: - `daily:<us>`: a live schedule…
    - 243: Known limits (from the dantesync source):
    - 253: Parity traps fixed in review round 1
    - 259: Review round 2 hardening:
    - 271: Process: the pin bump comes before the roll.
    - 277: **Fixtures:** `strih-snv-master-1.12.0.json` / `stream-slave-1.12.0.json` are SYNTHESIZED from the 1.11.1 captures plus the four fields in…
    - 283: Live check (read-only, allowed):
- 287: Two grading paths — know which one a CLIENT actually hits
- 295: A WINDOWS client's step envelope comes from /status, not a journal (#1129)
- 318: The master-slew / bimodal false-DRIFT lineage (#1021 → #1022 → #1041 → #1055)
- 337: Design lesson — "exclude transient samples then grade the rest" has an ONSET-drift hole
- 348: Test-fixture seams + gotchas (`tests/dantesync_gate.rs`)
- 369: PTP-lock parser is timestamp-grace-aware, not line-position (#864)
- 390: Journal path grades MEDIAN + SPREAD too (#837, the twin of the #836 HTTP check)
- 408: `run_sourced` test bodies run under `set -e` — guard any rc-returning call
- 418: phase_slew ENABLED check + the cam-box provisioning gap it exposed (#1215)
- 440: Grandmaster IDENTITY check is REPORT-FIRST and HTTP-path only (#834)
- 462: `DANTESYNC_GATE_GM_ENFORCE` — grandmaster IDENTITY enforcement (LIVE since #1073)
  - 470: What it gates: IDENTITY only, never OFFSET.
  - 474: Flipped LIVE at BOTH `recording-e2e.sh` invocations
  - 479: Only HTTP-graded nodes are gm_checked.
  - 482: Verify-before-flip (never flip a gate red):
  - 487: TDD an env-var flip on a subprocess call by asserting the ENV VALUE, not argv:
- 492: `ntp_deadband_us` is the NO-STEP threshold, NOT the per-step CAP — master bound floors at the step-cap (#1119)
  - 508: Because the master's raw UTC median is thus no longer a health signal up to the step-cap, the master is ALSO hard-failed on dantesync's OWN…
- 521: The client STABILITY (spread) term needs the SAME step-awareness as the median — via the WINDOW-MAX threshold (#1123)
- 547: phase_slew is now ENFORCED at the fleet [0/8] gate (#1130 — report-first landed, then flipped)
  - 553: The #1215 section above added `phase_slew_check`/`phase_slew_enabled_from_pipe_json` but wired them into `verify-imag.sh` ONLY (imag box).
  - 561: `GATE_PHASE_SLEW_ENFORCE` (env `DANTESYNC_GATE_PHASE_SLEW_ENFORCE`) is the gate's own default-0 report-first flag
  - 568: `node_verdict` gained an OPTIONAL 4th `[PS_RC]` arg (default 0)
  - 571: The enforce flip LANDED 2026-09-02
  - 583: Do NOT walk back the #1119/#1123/#1055 widenings just because the step storm is gone (#1130).
- 592: Router entry (moved from CLAUDE.md, issue 1552)

<!-- rules-split 521311bf dace862e d51756ca e187f84f a335f2a3 cb448e7a e0f24f9c f8c53ce9 b7a5d976 c0cb3c5d 5168cabd 3f0d5217 29b1cd65 45b10004 bce0ff36 216357ab 91c4bed8 89713b0f 7ec045c5 b11383a1 571f1e5b 4549b787 904138bc ff9b7026 b59f47a4 -->

## Newest sections, in full

## `DANTESYNC_GATE_GM_ENFORCE` — grandmaster IDENTITY enforcement (LIVE since #1073)

`gm_check` (`clock-offset-guard.sh:658`, rc 0 OK / 2 FOREIGN / 3 UNKNOWN) checks every HTTP-graded
node's `gm_source_ip` against `GATE_GRANDMASTER_IP` (`RIG_GRANDMASTER_IP` override, else `video-clock.lan` resolved via `scripts/lib/rig-grandmaster.sh`, #1307 — unresolvable fails CLOSED).
It ALWAYS prints its `GM OK/FOREIGN/UNKNOWN` line, but its rc only feeds `node_verdict` when
`GATE_GM_ENFORCE=1` (`dantesync-gate.sh:600`). Env: `DANTESYNC_GATE_GM_ENFORCE`, default `0`
(report-first, `dantesync-gate.sh:169`); `!=0 && !=1` is a hard config error (`:920`).

- **What it gates: IDENTITY only, never OFFSET.** A node PTP-locked to a FOREIGN grandmaster (the
  stream-on-`10.77.7.109` false-green issue 834) passes the offset+PTP grade while being on a
  different timebase — `gm_check` is the only term that catches it. The ~23ppm GM-frequency
  step-storm is a SEPARATE offset-gate concern (issue 1108), untouched by this flag.
- **Flipped LIVE at BOTH `recording-e2e.sh` invocations** (main `[0/8]` gate ~line 705 grading
  cam1/cam2/strih/stream; `#947` secondary ~line 1071 grading strih) via an env PREFIX
  `DANTESYNC_GATE_GM_ENFORCE=1 "$HERE/dantesync-gate.sh"`. The gate's own DEFAULT stays `0`, so
  standalone/dry-run callers and `verify-imag.sh` (which enforces via its OWN direct
  `gm_check`→`fail`, ~line 1087) are unaffected — do NOT change the gate default to enforce.
- **Only HTTP-graded nodes are gm_checked.** The journal FALLBACK path returns BEFORE `gm_check`
  (journald carries no `gm_source_ip`); the grandmaster device itself is never a graded node. On
  enforce: FOREIGN→exit 20, UNKNOWN (unread `gm_source_ip`)→exit 11.
- **Verify-before-flip (never flip a gate red):** the enforced condition = every HTTP-graded node
  reports `gm_source_ip=RIG_GRANDMASTER_IP`. Prove it live by SOURCING `clock-offset-guard.sh` and
  running `gm_check <node> "$(gm_source_ip_from_pipe_json "$(curl -fsS http://<ip>:8898/status)")"
  10.77.9.184` on each graded node — all must be rc=0. Never enforce while any graded node is on a
  foreign/unreadable GM (that is exactly why #834 shipped report-first).
- **TDD an env-var flip on a subprocess call by asserting the ENV VALUE, not argv:** run the REAL
  script region against a fake `dantesync-gate.sh` that logs `${DANTESYNC_GATE_GM_ENFORCE:-UNSET}`;
  `env_remove` it in the harness for a genuine RED; assert `ENFORCE=1`. A static "text present"
  check cannot prove the prefix is on the right line or well-formed. See
  `tests/harness_recording_e2e_gm_enforce_1073.rs`.
## `ntp_deadband_us` is the NO-STEP threshold, NOT the per-step CAP — master bound floors at the step-cap (#1119)
Two DIFFERENT quantities, easy to conflate: `ntp_deadband_us` (live v1.8.46: **1000us**) is the
threshold below which the master does not step; the **≤2500us bounded PER-STEP cap** (dantesync
v1.8.46 design) is what the master's own `ntp_offset_us` actually sawtooths TOWARD under a slow
grandmaster (~23ppm). The step-cap is **NOT exposed over `/status`**. So the #1021 deadband widening
(`ntp_master_effective_bound_us` = max(2000, deadband+margin) = max(2000, 1000+1000) = 2000) produces
**no widening** on v1.8.46, and a healthy sawtooth median (failed run: 2699us) false-DRIFTs the bare
2000us bound — a per-window coin flip on the NTP master ALONE. Fix (#1119): the master's median bound
also floors at a **gate-side** step-cap constant `GATE_NTP_MASTER_STEP_CAP_US` (default 2500,
`DANTESYNC_NTP_MASTER_STEP_CAP_US`), i.e. `ntp_master_effective_bound_us STATUS BOUND MARGIN
[STEP_CAP_US]` → max(bound, deadband+margin, step_cap+margin) = 3500us. **Gated on a numeric
`ntp_deadband_us` being present** (the dantesync-#84+ bounded-step regime marker) so a pre-#84 master
keeps the bare bound (preserves the #1021 no/null-deadband tests); the step-cap term only bites when
the reported deadband is SMALLER than the step-cap — exactly the v1.8.46 regime. The optional 4th arg
defaults "0" → byte-identical pre-#1119 for every 3-arg caller/unit-test.

Because the master's raw UTC median is thus no longer a health signal up to the step-cap, the master
is ALSO hard-failed on dantesync's OWN `ntp_step_storm:true` (its >120-steps/hour thrashing alarm) via
`ntp_master_step_storm_verdict` — a HARD fail regardless of median, in the median-only branch, only on
a freshly-graded payload (`rc_off != 3`), false/null/absent never fails (report-first). `ntp_step_storm`
and `ntp_steps_last_hour` are **MASTER-only fields** (null on clients, exactly like `ntp_deadband_us`).
The #1055 slew rescue never applied here: it is a LINUX-CLIENT journal rescue; strih is a `--win-http`
node with no journal, so the master's only widening path is `ntp_master_effective_bound_us`. Genlock
FIFO pacing is monotonic-clock-based, so this UTC sawtooth is harmless to the recording path — only the
gate's median term coin-flips. Long-term GM-frequency fix is the owner's Dante-device court + dantesync
issue 95. Local RED→GREEN needs no cargo: run `scripts/dantesync-gate.sh` directly with a fresh
`DANTESYNC_GATE_WIN_HTTP_STRIH` executable fixture (fresh `updated_ts` — the 300s freshness window
ages a stale fixture into NTP STALE).

## The client STABILITY (spread) term needs the SAME step-awareness as the median — via the WINDOW-MAX threshold (#1123)
Sibling of #1119, but on the CLIENT spread side. The #1022/#1041 client MEDIAN widening
(`client_chase_bound_us`) is step-aware, but the STABILITY (spread) bound stayed fixed at
`GATE_STABILITY_US` (2000us). A client chases the master's by-design UTC sawtooth with its OWN
bounded steps; a step landing mid-sample-window makes the 6 samples straddle it, so the SPREAD ≈ the
client's step MAGNITUDE (live cam1 2026-08-19: 2938us, == its own `[NTP] Stepped +2938us`) → false
`UNSTABLE (median 1924us <= 2775us bound; spread 2938us > 2000us stability)` while PTP LOCKED + GM OK.

**Key subtlety: the spread exceeds even the WIDENED median bound** (2775us here) — because the median
widening reads `client_step_threshold_us_from_journal` = the **tail-1** (freshest) adaptive threshold
(775us at grade time), while cam1's adaptive `threshold` jittered up to **6860us** in the same window.
The median is a point estimate → tail-1; the SPREAD is a WINDOW-WIDE range → the **window-MAX**
threshold. Fix: NEW pure `client_max_step_threshold_us_from_journal` (max of every `threshold:Nus`
via `sort -n | tail -1`) + `client_chase_stability_us STABILITY MARGIN JOURNAL [FALLBACK]` =
max(STABILITY, max_threshold+margin); wired in `grade_http_node`'s client branch right after the
median widening, reusing the already-read `$client_journal` (no extra SSH). A spread beyond the
client's own journal envelope (or no readable journal) still FAILS; a gross desync fails on MEDIAN
(drift), never reaching the spread question. No master-deadband term for the spread — the client's own
adaptive threshold already bakes in the master excursion it chases.

**Why NOT a post-step-cluster recency rescue (the #1055 lineage):** cam1's failure is a RISING-EDGE
straddle — the offset is ramping toward a step NOT YET made at grade time, so there are no post-step
survivors in the window to grade. A recency-anchored "grade the tight post-step cluster" rescue
structurally cannot catch a pre-step ramp. Local RED→GREEN: `cargo test --test <file>`, or run the
pure bash fn under `bash -c 'set -uo pipefail; . scripts/clock-offset-guard.sh; ...'`.

## phase_slew is now ENFORCED at the fleet [0/8] gate (#1130 — report-first landed, then flipped)

> **Superseded by issue 1372 for dantesync 1.9.0+:** the flag below now enforces the clock
> DISCIPLINE (`clock_discipline_check`, see the 1.9.0 section at the top). The history is kept
> because a pre-1.9.0 node is still graded on phase_slew through the LEGACY classes.

The #1215 section above added `phase_slew_check`/`phase_slew_enabled_from_pipe_json` but wired
them into `verify-imag.sh` ONLY (imag box). #1130 wired them into `dantesync-gate.sh`'s
`grade_http_node` too, so EVERY HTTP-graded fleet node's phase_slew state is checked on every
recording-E2E `[0/8]` run — because phase_slew (dantesync issue 97) is the fleet-wide CURE for the
chronic NTP step storm, and a box silently reverting to `phase_slew=off` would re-introduce it
uncaught until dantesync's own >120/h `ntp_step_storm` alarm (far above the visible-judder
threshold). Mirrors the #834 `gm_check` sibling byte-for-byte:

- **`GATE_PHASE_SLEW_ENFORCE` (env `DANTESYNC_GATE_PHASE_SLEW_ENFORCE`) is the gate's own default-0
  report-first flag**, unchanged by the flip below: at 0 the `PHASE-SLEW ENABLED/DISABLED/UNKNOWN`
  line ALWAYS prints per node but `ps_gate_rc` stays 0 → verdict byte-identical to pre-#1130. At 1:
  DISABLED → BAD/20, UNKNOWN (field absent/unread) → INCOMPLETE/11. Validated must-be-0/1 (same
  loud-on-typo guard as GM). Standalone/dry-run callers and `verify-imag.sh` (its own direct
  phase_slew check) still see the default-0 report-first behaviour — only `recording-e2e.sh`'s two
  invocations flip it, exactly like the GM precedent.
- **`node_verdict` gained an OPTIONAL 4th `[PS_RC]` arg (default 0)** — every 2-/3-arg caller
  unchanged. HTTP-path only (journal fallback returns before the block; journald has no
  `phase_slew_enabled`).
- **The enforce flip LANDED 2026-09-02** (a one-env-prefix change at BOTH `recording-e2e.sh`
  `dantesync-gate.sh` invocations — the main `[0/8]` gate ~line 819 and the secondary `#947` sanity
  gate ~line 1245, exactly like GM's #1073 flipped at both call sites), after re-verifying LIVE that
  EVERY graded node — all seven active cameras (cam5/6/7 included, extending the ticket's own
  earlier cam1-4+strih+stream-only check), strih, and stream — serves `phase_slew_enabled=true`.
  `DANTESYNC_GATE_PHASE_SLEW_ENFORCE=1` now sits alongside the pre-existing
  `DANTESYNC_GATE_GM_ENFORCE=1` prefix on both invocations: a box that silently reverts to
  `phase_slew=off` now hard-fails the `[0/8]` gate (DISABLED→20, UNKNOWN→11) instead of only being
  reported. Verify-before-any-FUTURE-relax the same way: source `clock-offset-guard.sh` +
  `phase_slew_check <node> "$(phase_slew_enabled_from_pipe_json "$(curl -fsS
  http://<ip>:8898/status)")"` on each graded node.

**Do NOT walk back the #1119/#1123/#1055 widenings just because the step storm is gone (#1130).**
As of 2026-09-01 the fleet is on 1.8.52 with phase_slew ENABLED everywhere, master
`ntp_steps_last_hour=0`, offsets µs-grade — so those widenings/rescues are DORMANT (zero steps) and
harmless (they never gate video). Removing them is a BLIND tightening on single-point evidence
during a FRESH phase_slew deployment: the owner wants a quiet-window fleet step-census first
(issue 1130 comment 2026-08-31), and "never re-relax / recalibrate only from post-fix distribution
data" applies in the tightening direction too. The recording-verdict floor/fold re-tighten is a
SEPARATE lane (issue 1242, OPEN), never this gate.

## Router entry (moved from CLAUDE.md, issue 1552)

- DanteSync clock-offset gate (#8 precondition; issue 1372: dantesync 1.9.0 is graded on its CLOCK DISCIPLINE — the ONE `clock_discipline_class` classifier (PTP_PHASE_LOCK / LEGACY_SLEW / LEGACY_NO_SLEW / UNKNOWN) + python twin pinned by one TSV of live-captured `/status` — and the date master on its own `date_step_bound_ms` (a 1.11.0 master, detected by its `date_correction_falling_behind` field, on its micro-corrections: `DANTESYNC_DATE_MICRO_BOUND_MS` 5 + margin, falling behind = OUT, `date_micro_paused` = PAUSED rc 4 which the [0/8] gate refuses; a 1.12.0 master in `date_correction_mode` "daily", decided FIRST, on its nightly schedule -- next window within now..now+24 h 30 min, last nightly step within 26 h or null as a NOTE -- and `DANTESYNC_DATE_DAILY_BOUND_MS` 3000 + margin, at "now" = `DANTESYNC_DATE_NOW_S` or the wall clock read once; the JOURNAL path grades the master by the capability its own `/status` reports -- `journal_date_grade_from_step`, no readable `/status` = the step bound, named), never the bare phase_slew flag or the 2 ms UTC bound; HTTP-vs-journal grading paths, the #1021/#1022/#1041/#1055 master-slew false-DRIFT lineage + master-independent journal step-correlation rescue, the onset-drift recency anchor, `DANTESYNC_GATE_LINUX_{JOURNAL,HTTP}_<NAME>` fixture seams: journal env is a FILE PATH not content, distinct-`updated_ts` requirement) → `.claude/rules/dantesync-clock-offset-gate.md` (auto-loads on its `paths:`)
