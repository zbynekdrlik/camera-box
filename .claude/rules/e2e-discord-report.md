---
paths:
  - "scripts/e2e_discord_report.py"
  - "scripts/cambox_segments.py"
  - "scripts/lib/e2e-discord-report.sh"
  - "tests/python/test_e2e_discord_report*.py"
  - "scripts/e2e_report_program_audio.py"
  - "scripts/e2e_report_youtube.py"
  - "scripts/e2e_report_session_continuity.py"
---

# E2E Discord report — two renderings + derived blocking-vs-report-only (#711, #1127)

`scripts/e2e_discord_report.py` composes the per-run full-path E2E notification. Since #1127 it has
**TWO renderings** and one **derived** gate classification. Get these wrong and you either recreate
the multi-page wall the owner hated or hide a real FAIL.

## Two renderings — pick the right one

- **`compose_summary(verdict, meta)`** → the SHORT, phone-readable Discord body. Reached ONLY via
  the CLI `--json-chunks` flag. PASS = exactly 3 lines (verdict-first, "N kamier, 0 stratených
  snímok", CI link). FAIL = verdict + ONLY failing BLOCKING gates (one line each, #1117 ownership)
  + at most ONE collapsed `ℹ️ sledované (negatuje verdikt)` line + link. **Report-only metrics are
  NEVER rendered as `❌`** (owner directive #1127, angry — a `❌` on a PASSING run is the exact bug).
- **`compose_report(verdict, meta)`** → the FULL detailed 1️⃣–6️⃣ wall. This is the plain-text mode
  (no `--json-chunks`) = the CI-log / manual-inspection rendering. UNCHANGED since #711. The Discord
  body no longer carries it; the full detail lives here + in the uploaded verdict JSON artifact.

## The pixel-proof block (issue 1367) — a FAIL summary line, never on a PASS

`scripts/lib/missing-slot-pixels.sh` merges a `missing_slot_pixels` block into the verdict JSON
before the report is sent (the PNGs of the classified slots the merge could not extract). The FULL
report lists every slot with its PNG paths and each box's status (`_section_missing_slot_pixels`).
The summary adds ONE `🖼` line only on a FAIL, before the link (`_missing_slot_pixels_line`): it
names the CI artifact (`recording-e2e-full-path`, which uploads `*-missing/**`) and the proof
directory NAMES, never a dev1 `/tmp` path (the phone reader has no filesystem access). A PASS keeps
the 3-line cap even when proofs were exported. The block
is report-only evidence, never a gate: no `❌`, no `_blocking_failures` entry. No block / nothing
exported renders byte-identical to before.

## A multi-source window (issue 1367) — never a `❌`, always named with its fraction

A cambox window tagged `all_cambox_continuity.segments[].multi_source` (the camera films an OBS
multiview) is judged by its node burn; its copies/gaps, cadence and `frozen_leg` are report-only.
`_blocking_failures` item 4 never names it. A PASS keeps the 3-line cap by appending
`CAM2 multi-source (report-only by #1367 decision), 0.43, 0.60` to the camera line; a FAIL puts
the same text on the `ℹ️` line; `compose_report`'s overall section lists each window with its
fraction, its cadence section appends `— <tag>, <fraction>` to that window's line, and its
residual-events line adds `, z toho N v multi-source oknách (<tag>)`. A verdict without the key
renders exactly as before. See `multi-source-window.md`.

## The caller captures stdout `2>&1` and jq-parses it

`scripts/lib/e2e-discord-report.sh` runs the composer with `--json-chunks 2>&1` and pipes to `jq`.
So the `--json-chunks` path MUST print **ONLY** the JSON array on stdout — any stray `print()` /
warning to stdout OR stderr corrupts the capture and the report is silently skipped (fail-open).
Keep all diagnostics out of the composer; the shell is fail-open by design.

## Blocking-vs-report-only is DERIVED from the verdict JSON, mirroring recording-verdict.rs

Do NOT hardcode which gates are blocking. `vstack:cambox/src/bin/recording-verdict.rs` folds `all_pass &= …`;
each LIVE-toggleable seam ships `gates_overall_pass=true` in its JSON node, each report-only seam
ships `gates_overall_pass=false`. `_blocking_failures()` honors that field; `_report_only_tripped()`
lists the report-only ones for the `ℹ️` line.

- **Unconditionally BLOCKING** (no `gates_overall_pass` field — always fold): `full_chain.zero_loss`
  (already EXCLUDES the imag leg), per-cam `full_chain.loss.camN.zero_loss` (digital burn), the
  `full_chain.loss.cam2_*` V4L2 capture nodes (physical fault → "Treba fyzicky skontrolovať"),
  `all_cambox_continuity.overall_pass`, and `all_cambox_latency.spread_gate_pass` (**SOURCE** side).
- **LIVE seams** (blocking only while their node's `gates_overall_pass==true`): `all_cambox_av_sync`
  (`gate_pass`), `latency.cam_strih_gate`, `all_cambox_continuity.cadence_judder_gate`, and — since
  **#1142** — `all_cambox_continuity.cadence_uniformity_gate` (NEW uniformity floor),
  `all_cambox_delivery_latency` (`spread_gate_pass` + `gates_overall_pass` — the DELIVERY spread,
  flipped BLOCKING; the block now surfaces `gates_overall_pass` so the classifier auto-follows), the
  imag PRESENCE/VERIFICATION terms (`full_chain.imag_leg_verified` not-acked +
  `full_chain.loss.imag.imag_presence_pass`, both guarded by their `gates_overall_pass`), and — since
  **#1166** — `all_cambox_continuity.duplication_masked_cadence` (`masked_windows > 0` +
  `gates_overall_pass` — the duplication-masked 50→60 pulldown detector, flipped BLOCKING at the
  promote cycle; see `verdict-gate-seam-calibration.md` §15 for the calibration table), and — since
  **#905** — `frozen_leg` (`frozen` non-empty, NOT `stale_replay`) + `self_heal_reset` (`attributed`
  OR `unattributed_events`), both guarded by their node's `gates_overall_pass` (item 15 in
  `_blocking_failures`; restored from the #914 report-only decoupling), and — since **#1086** —
  `all_cambox_continuity.cold_cut_onset` (`any_genuine_cold_cut_miss` + `gates_overall_pass` — a
  genuine cold-cut miss ruled out of the issue-793 segfault window; item 16 in `_blocking_failures`;
  see `.claude/rules/cold-cut-gate.md` for the calibration table).
- **REPORT-ONLY** (`gates_overall_pass=false`, NEVER a `❌`): the imag PER-FRAME CONTENT terms only
  since #1142 (`all_cambox_continuity.imag` continuity + `full_chain.loss.imag.imag_content_pass` —
  the observer-effect-confounded burn/beat; the imag PRESENCE terms are now BLOCKING above),
  lipsync, and `frozen_leg.stale_replay` (which NEVER gates — the `frozen`/
  self-heal terms flipped BLOCKING by **#905** item 2, see LIVE above; only the milder stale-replay
  signal stays report-only). `cold_cut_onset` is now BLOCKING (**#1086**, see LIVE above); a pre-flip
  verdict (`gates_overall_pass=false`) still classifies report-only, guarded `is not True` in
  `_report_only_tripped` — the delivery-spread pattern, no double-count. The optical undecodable floor
  (`run_wide_undecodable_within_floor` / `undecodable_floor_gates_overall_pass`) is now BLOCKING
  too — RE-GATED by **#905 item 3** at floor 6, recalibrated to floor 15 by **#915** (the classifier reads the booleans, not the number; guarded `is not True` in `_report_only_tripped`, so
  a pre-flip verdict still classifies report-only without double-counting). **NOTE (#1142
  + #1166):** the delivery spread and
  duplication_masked_cadence stay report-only ONLY on a PRE-flip verdict (no `gates_overall_pass` —
  or `gates_overall_pass=false` — on the respective block); each `_report_only_tripped` branch is
  guarded `gates_overall_pass is not True` so a post-flip verdict
  routes it to blocking instead (no double-count).

**A gate the E2E folds AFTER the merge (issue 1439, the program-audio continuity gate).** Its block
`program_audio_continuity` is merged into the verdict JSON by the bash gate, NOT by
recording-verdict.rs, so `overall_pass` stays the merge's own. The report reads the run's verdict as
`_run_passed(verdict)` = `overall_pass` AND not `e2e_report_program_audio.blocks(verdict)` (the block
carries `gates_overall_pass=true`; FAIL and UNKNOWN both block). The summary adds ONE `•` line (lost
slots with the concealed ones called `zamaskované = STRATENÉ`, or `NEOVERENÁ = ZLYHANIE` + the reason),
the full report a `🔊 Kontinuita zvuku programu` section and a `_section_overall` blocker. A PASS block
renders byte-identical to no block. The rendering lives in `scripts/e2e_report_program_audio.py`
(this file is past its size budget); a future post-merge gate follows the same shape.

**The whole-session video gate (issue 1534) follows it too:** the `genlock_session_continuity` block (`scripts/e2e_report_session_continuity.py`) joins `_run_passed`, the FAIL summary, `_section_overall` and the full report (`🎞 Obraz od štartu OBS`); see `.claude/rules/genlock-session-continuity.md`.

**The YouTube end point (issue 1404) follows that shape:** the `youtube_leg` block (`scripts/e2e_report_youtube.py`:
`blocks` / `summary_label` / `section` / `endpoint_text` / `points_markdown`) joins `_run_passed`, the
FAIL summary and `_section_overall`; the PASS camera line names the END POINT (`celá cesta kamera → YouTube`
only when the block passed). See `.claude/rules/youtube-leg-e2e-stage.md`.

**When you add a NEW gate to recording-verdict.rs:** if it folds into `all_pass`, add it to
`_blocking_failures`; if report-only, add it to `_report_only_tripped`. The summary has a safety net
(overall_pass=false with no matched blocking gate → a generic "pozri CI log" line) so a forgotten
blocking gate degrades to a generic FAIL rather than a hidden one — but attribute it properly.

## The report names the inputs the run measured (issue 1387 slice 3)

`meta["inputs"]` (`--program-path ndi|jxs`, `--strih-input`, `--stream-input`, `--stream-pin-fact`,
forwarded by the sender's args 8-11 from recording-e2e.sh's resolver) drives three FULL-report spots: the
`Merané vstupy (cesta …)` header line, the `Video sync <NDI|JPEG XS> kamier` title, and the pins section's
stream hold line, which names the input the snapshot READ (`stream_hold_source`, absent = the pre-1387
`NDI 2ME PGM`) and, on the JPEG XS path, compares it with the fact `STRIH_JXS_PROGRAM_PIN_MS` instead of
av-sync-last.json. No inputs = byte-identical to before; `compose_summary` never reads them (its PASS
names no input). Never hard-code an input name in a new section: read it from `_inputs(meta)`. Detail:
`.claude/rules/jxs-link.md` (slice 3).

## Per-camera totals come from the shared grouping (issue 1386)

`_aggregate_segments` (the per-camera lines of the IMAG path; the stream lines read
`full_chain.loss`) is a thin wrapper over
`scripts/cambox_segments.py` `per_camera`, the same grouping the 8 h soak's loss columns use.
Never re-inline it. Its input rules are the soak's: a non-finite or non-numeric count counts 0,
`pass` must be `True`, a malformed segment list never crashes the report.
`tests/python/test_cambox_segments_1386.py` pins the delegation and that both consumers agree on
every fixture. The failure-reason line of the blocking section judges windows with the gate's
two per-window limits -- the same two the soak's `gate_window_term` uses (issue 1386):
`cambox_segments.over_copies_gaps_tolerance` names the camera over its tolerance (a multi-source
window is never over) and `over_window_floor` adds the optical-floor clause (it names no camera).
Only the report's tolerance fallback for old verdicts (the window's own `copies_gaps_tolerance`,
else the run-wide one, else 0) stays in this file.

## Fixtures

Two REAL verdict JSONs anchor the classifier (never invent field shapes):
`tests/python/fixtures/e2e_discord_report/verdict_real_pass_reportonly_1104689227.json`
(overall_pass=true WITH report-only crosses — the run that confused the owner) and
`verdict_real_fail_cam1_77008829.json` (CAM1 stream-continuity window over tolerance → FAIL).

## CI-run link

`compose_summary` stays PURE — it renders `meta["run_url"]`. The impure `main()` derives it from
`GITHUB_SERVER_URL`/`GITHUB_REPOSITORY`/`GITHUB_RUN_ID` (or the `--run-url` override); outside CI
the link line falls back to naming the verdict-JSON artifact.

## Router entry (moved from CLAUDE.md, issue 1552)

- E2E per-run Discord report — TWO renderings (`compose_summary` short/`--json-chunks`/Discord vs `compose_report` full-detail/plain/CI-log); the caller captures stdout `2>&1`+jq so `--json-chunks` must print ONLY the JSON array; blocking-vs-report-only is DERIVED from each verdict-JSON seam's `gates_overall_pass` mirroring recording-verdict.rs's `all_pass` fold (SOURCE spread AND — since #1142 — DELIVERY spread BOTH block; report-only NEVER `❌`; PASS=3 lines); #711/#1127 → `.claude/rules/e2e-discord-report.md` (auto-loads on its `paths:`)
