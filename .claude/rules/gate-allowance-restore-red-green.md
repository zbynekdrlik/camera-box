---
paths:
  - "scripts/av-gate-bounds.env"
---

# Restoring a deliberately-relaxed verdict-gate constant (#905-style) — RED→GREEN

`recording-verdict.rs` carries several deliberate, tracked, LOUDLY-reported relaxations of an
originally-strict verdict gate — `REAL_DROPS_ALLOWANCE_DEFAULT` (issue 904, restored to 0 by
issue 905 item 1); issue 905 item 2 DONE (2026-09-02 — `frozen_leg`/`self_heal_reset` restored to
blocking once a 3-run green E2E series proved both clean; the
`SelfHealAttributionReport::overall_pass_contribution` seam + the recording-verdict.rs JSON
`gates_overall_pass` literals + the `e2e_discord_report.py` classifier all read blocking now);
issue 905 item 3 DONE (2026-09-04 — the optical undecodable floor's `gates_overall_pass()` back to
`true` AND `RUN_UNDECODABLE_FLOOR` recalibrated 8 → 6, per issue 915; the 60Hz baseline is
permanent so option (b) a smaller calibrated floor, not absolute zero — see
`optical-undecodable-floor-report-only.md`); and the per-segment `<=1/<=1`
SINGLETON allowance `window_gate::segment_singleton_allowance_gates_overall_pass()` (issue 1169,
owner 2026-08-22 — the segment-bar copies/gaps soft-release; re-tighten to absolute zero = flip
that one fn to `false`, the consts `SEGMENT_SINGLETON_{COPIES,GAPS}_ALLOWANCE` stay as the band —
see `window-gate-tolerance-walkdown.md` seam 4; issue 1169 stays OPEN as the trail, closed only by
a zero-singleton green run). Each of these follows the SAME
shape: a relaxation constant/flag was introduced to work around a KNOWN, NAMED root cause while it
was still unfixed, with an explicit **restore condition** written into its own ticket (usually
"root cause fixed" + "N consecutive clean runs with the allowance never consumed"). When a
restore ticket's precondition is finally met, the fix is almost always a ONE-CONSTANT flip with
zero other production-code changes — but it still deserves the full RED→GREEN discipline (the
file is `required-features = ["probe"]`: default-feature `cargo check`/`clippy`/`test` never touch it).

## The pattern that worked (issue 905 item 1, `REAL_DROPS_ALLOWANCE_DEFAULT` 2→0)

1. Write/update the tests FIRST, against the CURRENT (still-relaxed) constant value — commit them
   as `[red]`, and confirm they genuinely fail against the OLD constant
   (`cargo test --features probe --bin recording-verdict`; e.g. a test asserting `!pass` for a single
   real drop, when the still-2 allowance makes `pass == true`).
2. Flip ONLY the constant (and its doc comment) in a SEPARATE, immediately-following commit —
   `[green]`. Diff-verify with `git show --stat` that this commit really is a 1-line value change
   and nothing else snuck in.
3. Do NOT rip out the relaxation's whole MECHANISM (the env-override read, the per-node/run-level
   JSON fields, the loud print lines) just because the DEFAULT reverts to strict — leave it dormant
   and available (e.g. `CAMERA_BOX_REAL_DROPS_ALLOWANCE`) for a future genuinely NEW artifact
   class. Ripping it out is a much larger diff for zero behavioral gain, since `allowance(0)` is
   already proven byte-identical to the pre-relaxation strict check (there is usually already a
   dedicated test proving this — for #904/#905 it's
   `allowance_zero_matches_pre_904_is_zero_exactly_904`). Keep ONE test at the pure-method level
   (`NodeVerdict`/`node_verdict_json` called directly with an EXPLICIT nonzero allowance, bypassing
   the env-based default entirely) so the mechanism itself stays regression-tested even though the
   DEFAULT no longer exercises it — this also avoids ever needing `std::env::set_var` in a test
   (unsafe since Rust 1.82, and a real parallelism-race risk with `cargo test`'s default threading).
4. A fixture built around "N+1 gaps, one past the OLD allowance" almost always simplifies back down
   to its ORIGINAL pre-relaxation single-gap shape once the allowance returns to 0 — check nearby
   SAFETY-invariant tests (e.g. `#356`/`#571` never-mask tests) for a `_multi_gap`-with-inflated-
   count fixture that can be restored to the simpler `window(...)` helper's single-gap call.

Items 2 and 3 on issue 905 are excellent candidates to follow this exact recipe when their own
preconditions land.

## The pattern INVERTED then RE-TIGHTENED (issue 1169, `REAL_DROPS_ALLOWANCE_DEFAULT` 0 → 1 → 0)

Issue 1169 (owner, 2026-08-22) RE-WIDENED `REAL_DROPS_ALLOWANCE_DEFAULT` from the issue-905
restored 0 to the LOUD `<=1` SINGLETON band (the recipe run BACKWARDS — a re-relaxation with a
re-tighten trail), then RE-TIGHTENED it back to 0 (2026-09-01) once the trail's named event landed.
Current state:

- **DEFAULT = 0 (re-tightened 2026-09-01)** — the named re-tighten event landed: the first STABLE
  3-run green 7-cam series (verdicts 1363366080 / 1168855508 / 674135238) showed
  `full_chain.real_drops = 0` and per-node `real_drops = 0` on EVERY node in EVERY run — the band
  was never consumed — so the strict absolute-zero bar is restored (a single real drop again FAILS;
  the count stays honest, nothing masked). The widened `<=1` band is now DORMANT and re-armable via
  one constant flip or the `CAMERA_BOX_REAL_DROPS_ALLOWANCE` env override; `burn_unreadable` stays
  an unconditional hard fail at any band.
- **The re-tighten was the ONE constant flip back to 0** (green commit dda3cbd99), RED→GREEN per the
  "pattern that worked" recipe above (RESTORE direction). Issue 1169 STAYS OPEN for its remaining
  two seams — the per-segment `<=1/<=1` segment bar and the cam-leg V4L2 band — both still consumed
  by the current green series (segment-level copies/gaps activity persists; cam-leg `v4l2_dropped`
  = 1/2/2 across the three green runs). Their own re-entry: a green series with each dimension clean.
- Recipe step 4 in action: the issue-356/#571 never-mask SAFETY test's part (b) fixture, LIFTED to
  2 gaps for band 1, was RESTORED to its pre-relaxation SINGLE-gap `window(...)` shape (one past the
  restored zero band) so it keeps proving loss BEYOND the allowance.
- The DORMANT proof (`re_tightening_the_1169_allowance_to_zero_restores_the_strict_bar`) now matches
  the LIVE default: an EXPLICIT `is_zero_within_allowance(0)` on the singleton node FAILS (the
  restored strict bar) while an EXPLICIT `is_zero_within_allowance(1)` still PASSES + consumes LOUDLY
  (the dormant widened band), so re-widening or re-tightening is a proven one-line change either way.
  The reshaped headline test is `single_real_drop_fails_at_the_re_tightened_zero_bar_1169` (renamed
  from `single_real_drop_passes_loudly_within_the_1169_singleton_allowance` on the re-tighten).
- **Blast-radius gotcha when MOVING this default (either direction): the adjacent, untouched
  sibling test region's narrative COMMENTS go factually stale — refresh them IN-BRANCH.** These
  comments are load-bearing in this file, and a default flip silently makes lines like "the DEFAULT
  is now strict" or "restored zero default" outright FALSE (review caught 4 such spots + 1 false
  one on the 1169 flip). The ASSERTIONS in the sibling explicit-allowance tests
  (`real_drops_within_..._905`, `allowance_zero_matches_pre_904...`) stay correct (they pass
  explicit allowances, never the default) — only the framing prose rots. Audit every `#905`/`#904`
  comment near the const + the `MECHANISM` test section and fix the stale ones in the same branch
  (the adjacent-stale-comment norm), not the assertions.

NOTE: this is a DIFFERENT seam from the segment-bar `<=1/<=1` singleton allowance
(`window_gate::segment_singleton_allowance_gates_overall_pass()`), which is issue 1169's FIRST
seam. Both share the ticket and the re-tighten trail; this one is the full_chain `real_drops` path
in `recording-verdict.rs`, that one is the per-segment copies/gaps path in `window_gate.rs`.

## The pattern INVERTED, THIRD instance (issue 1169, cam-leg V4L2 capture-drop band `CAMLEG_V4L2_DROP_ALLOWANCE_DEFAULT` 0 → 2)

Issue 1169's THIRD and LAST seam gives the RAW cam-leg V4L2 capture-drop counter
(`full_chain.loss.cam2_*.zero_loss` in `recording-verdict.rs`) the SAME loud singleton band. This
was the last binding `all_pass &= …` red: the strict `capture_zero = v4l2_dropped == 0` fold
(`all_pass &= capture_zero`) failed `overall_pass` on exactly `v4l2_dropped:2` over
`frames_captured:35961` (0.0056%) while `full_chain.zero_loss` + `all_cambox_continuity` were
already green. These raw drops are UPSTREAM camera-leg buffer drops (the kernel `sequence` gap
`capture.rs` tracks) that the merged issue-1167 v2–v5 paced-trickle + FIFO emit-fill absorbs by
design — a strict-zero bar on the RAW counter double-reds what the presented layer compensated.

- **DEFAULT = 2** (`CAMLEG_V4L2_DROP_ALLOWANCE_DEFAULT`, env-overridable via
  `CAMERA_BOX_CAMLEG_V4L2_DROP_ALLOWANCE`) — justified from the live data: healthy cam2/cam3
  routinely log 0–2 capture-dropped per ~10-min run window. The fold became
  `all_pass &= within_band` where `within_band = camleg_capture_band(v4l2_dropped, allowance)`
  (a pure scalar fn returning `(within_band, band_consumed)`). A `<=2` count PASSES
  with the node JSON carrying `zero_loss=true` + `camleg_singleton_band_consumed=true` + a loud
  `note` ("cam-leg V4L2 singleton band consumed: N/2 — absorbed by the issue-1167 emit fill; issue
  1169 re-tighten trail") + a `>>> ⚠ #1169 CAM-LEG V4L2 SINGLETON BAND` stderr line. `>2` still
  FAILS unchanged (`zero_loss=false`, band NOT consumed).
- **Re-tighten = the ONE constant flip back to 0**, landed once a zero-singleton green run holds
  (issue 1168 floor reduction and/or the cam1-card swap). Dormant proof:
  `re_tightening_the_camleg_v4l2_band_to_zero_restores_the_strict_bar` (an EXPLICIT
  `camleg_capture_band(2, 0) == (false, false)`), the inverse of
  `camleg_v4l2_singleton_band_absorbs_two_drops_into_overall_pass_1169`.
- **Blast-radius:** the adjacent `#861` `zero_loss_capture_drop_still_fails_overall_pass_...` test
  (fixture `v4l2_dropped=7`, deliberately WAY over the `<=2` band) stays a hard FAIL, but its
  narrative comment referenced the old `all_pass &= capture_zero` fold — refreshed IN-BRANCH to
  `all_pass &= within_band` (the adjacent-stale-comment norm; the ASSERTIONS were already correct).
- **Downstream mirror:** the Python `scripts/e2e_discord_report.py` needed NO change — its
  physical-fault blocker (`_blocking_failures` item 2) keys on `cam2_* zero_loss is False`, so a
  band-consumed `zero_loss=true` auto-drops out of the blocker list, while `_stream_drop_total`
  keeps counting the raw `v4l2_dropped` honestly. Verified against the sweep.

- **The count the band sees is the RECORDING WINDOW's (issue 1482, `scripts/capture_drop_window.py`):**
  it rewrites the sidecar from the persisted burn log's `capture device dropped N frame(s) ... (total
  dropped N)` lines, and keeps the whole-run count (fail-safe) when the log's last total disagrees with
  the sidecar. On the direct feed every painter start and stop drops 4-8 frames on EVERY cambox, outside
  the recording, so a whole-run count fails the band on every run. Since issue 1487 those lines come from
  `av_capture::capture`, a target the binary's filter must name (`vstack:cambox/src/log_filter.rs`, issue 1569: it did
  not, the scope read "last total 0" and E2E 46715972235 failed 8 > 2). Any vstack crate the binary
  links and logs through goes into that filter (`vstack:cambox/tests/log_filter_vstack_1569.rs`).

This one is the RAW capture-leg counter path in `recording-verdict.rs`; distinct from seam 1
(per-segment copies/gaps in `window_gate.rs`) and seam 2 (per-node `real_drops` delivery counter in
`recording-verdict.rs`). All three share the ticket + the single re-tighten trail (issue 1169 stays
OPEN until a zero-singleton green run flips every band back to 0).

## GOTCHA — a restore-RED that only FLIPS the polarity of existing inline asserts is invisible to the pre-push RED→GREEN hook (issue 905 item 2, 2026-09-03)

The airuleset `pre-push-test-check.sh` Gate 2 recognises a "test commit" by PATH (`*test*`/`*spec*`/
`e2e`) or by ADDED lines matching `#[test]` / `assert!(` / `fn test_`. A restore-pattern RED commit
(this rule's whole shape: the mechanism already exists, only the EXPECTATION flips) typically
touches ONLY the inline `#[cfg(test)]` module of a `src/*.rs` file and changes
`assert!(report.x())` → `assert!(!report.x())` — the `assert!(` keyword line and the `#[test]`
attribute are UNCHANGED, the added lines are just the operand + message. Zero regex hits → the
hook reports the following `[green]` commit as "Bug-fix commit appears BEFORE any test commit" and
BLOCKS the push, even though `git log --reverse` shows the RED first (live: `4138a8089
test(#905): [red]` at 22:22 before `386ced053 fix(#905): [green]` at 22:23; the 1.7.0-dev.615
push was blocked). Two ways to stay clear of it:

- **Preferred — make the RED commit ADD a new assertion or test line**, not only flip an operand:
  e.g. a NEW `#[test] fn …_restored_to_blocking_905()` beside the renamed one, or split the
  inverted expectation onto its own `assert!(…)` line so the keyword itself is an added line.
  Costs nothing and keeps the hook truthful for the whole PR.
- **If the branch is already merged/backed-up (no history rewrite):** land one more commit (a
  genuine docs/playbook commit like this one) whose message carries a reasoned
  `[no-test: RED commit <sha> exists but flips existing assert polarity; hook heuristic miss]` —
  the hook honours it on the LATEST commit only and logs the reason to
  `~/devel/airuleset/audits/no-test-skips.log`. Never a bare `[no-test]`, never to skip a real
  test. The hook-side fix (recognise a `test(`/`[red]` SUBJECT, or changes inside a `#[test]`
  body) is filed on the airuleset repo — this is a shared-hook heuristic, not this repo's code.

## A NEW report-only relaxation of a DIFFERENT term — present-by-adjacency burn inference (issue 904 reopen, 15.9.2026)

The issue-904 reopen added a NEW, evidence-gated relaxation of the `burn_unreadable` term itself
(NOT the `real_drops` allowance — that stays 0, and `burn_unreadable` stays an unconditional hard
fail for a genuine unreadable burn). A single missing burn id on a DELIVERED frame (the pinned cam2
painter tick present AND at least one OTHER node's burn decoded on that frame) whose node ids on the
two immediately-adjacent recorded frames bracket exactly one id (`next == prev + 2`) is
re-classified `MissingKind::BurnUnreadableInferred` — the #264 readable-QR decoder-miss class (a
crisp rendered burn only the decoder missed, e.g. verdict 1651388579 strih frame 1044, 1 of 9803).

Key facts for a future change:

- The JUDGMENT is the crate-root pure module `vstack:cambox/src/burn_adjacency.rs`
  (`inferable_single_miss` + `inferable_frame_indices`), the SAME pure-seam pattern
  as `e2e_latency_gate.rs` / `optical_floor.rs`. The probe-gated `node_verdict_with_optical` glue
  only builds the ordered per-frame `(frame_index, id, delivered)` sequence (via
  `burn_ids_with_frame_index_in` — never `burn_ids_in`, per `burn-hold-uniqueness.md`) and applies
  the returned frame_indexes.
- The fold is `NodeVerdict::optical_ok_within_allowance`:
  `burn_unreadable() - burn_unreadable_inferred() == 0` (only NON-inferable misses count).
  `burn_unreadable()` counts BOTH `BurnUnreadable | BurnUnreadableInferred`, so it is always
  `>= burn_unreadable_inferred()` — the subtraction can never usize-underflow. Do NOT change
  `burn_unreadable()` to exclude the inferred kind, or the fold underflows and panics.
- Fail-closed + gated on `spec.cam2_run_id.is_some()` (the `--cam2-run-id` pin). Every existing
  fixture uses `--cam2-run-id 0` (None) → the inference is DISABLED there, so
  `allowance_zero_matches_pre_904_is_zero_exactly_904`,
  `burn_unreadable_is_never_excused_by_any_real_drops_allowance_904`, and the #356 never-mask tests
  all stay strict + green. The positive tests explicitly pass `cam2_run_id: Some(CAM2)`.
- `consumed_real_drops_allowance` gained `&& self.real_drops() >= 1`: the inference can now make
  `is_zero_within_allowance` diverge from `is_zero` with ZERO real drops, which would otherwise have
  false-tripped the old `is_zero_within_allowance && !is_zero` definition on the WRONG (real_drops)
  axis. The inferred axis reports via `burn_unreadable_inferred()`, never via that flag.
- REPORT-ONLY + LOUD: `burn_unreadable_inferred` per-node + `full_chain.burn_unreadable_inferred` in
  the JSON, a per-node ZERO-loss suffix, and a run-level `>>> #904 PRESENT-BY-ADJACENCY` summary
  line. Re-tighten trail = issue 905. Two non-blocking observations for #905: `INFERRED_MISS_CAP_PER_NODE=2`
  vs the "single miss is the justified case" doc wording; and the bracket neighbours read from the
  whole-source id map (a window-edge miss could take an out-of-window neighbour — still fail-closed,
  a candidate to scope to the in-window analyzed set later).
- Adding the `BurnUnreadableInferred` variant required the ONE exhaustive `match` on `MissingKind`
  (the classified-slot printer) to gain an arm — a new variant is a compile error otherwise, and
  this file is probe-gated.

## Router entry (moved from CLAUDE.md, issue 1552)

- Restoring a #904-style relaxed verdict-gate constant (keep the mechanism dormant not deleted, #905) → `.claude/rules/gate-allowance-restore-red-green.md` (auto-loads on its `paths:`)
