---
paths:
  - "scripts/version-integrity-gate.sh"
  - "scripts/lib/version-integrity-obs-identity.sh"
  - "scripts/lib/version-integrity-vendor-pin.sh"
  - "scripts/lib/version-integrity-rows.sh"
  - "scripts/lib/vendor-range.sh"
  - "scripts/bundle_state_gather.py"
  - "scripts/bundle_state_host.py"
  - "scripts/bundle-state-server.py"
  - "scripts/bundle_state_windows.py"
  - "tests/version_integrity_gate.rs"
  - "tests/python/test_bundle_state_gather.py"
  - "tests/python/test_bundle_state_server_log.py"
  - "tests/python/test_bundle_state_server_port4455.py"
  - "scripts/lib/manifest-autosource.sh"
  - "tests/harness_manifest_autosource_1082.rs"
  - "scripts/lib/e2e-linux-bytes.sh"
  - "tests/python/test_linux_bytes_gate_1474.py"
---

# version-integrity-gate.sh — the pre-rig-test Windows-stack drift gate (#123/#119)

`scripts/version-integrity-gate.sh` runs FIRST before every rig E2E, reads each Windows box's
observed state (served by `bundle-state-server.py` on `:8899`, gathered by `bundle_state_gather.py`),
and REFUSES the run on DRIFT (exit 20) or UNKNOWN (exit 11). Exit-code roll-up in `main()`:
`bad>0 → 20`, else `unknown>0 → 11`, else `GATE PASS → 0`. It is invoked with `--win-state
"strih=<file>"` + `--win-state "stream=<file>"` (labels are the box `$name`).

**File layout (issue 1377, the 1000-line budget):** the #826 OBS-identity verdicts
(`obs_installs_verdict` / `port_identity_verdict` / `obs_process_count_verdict` /
`startup_chain_verdict` + the `DEFAULT_OBS_INSTALL_*` / `DEFAULT_STARTUP_SHORTCUT` pins) live in
`scripts/lib/version-integrity-obs-identity.sh`, the vendor-pin family (`vendor_pin_range_log` /
`vendor_pin_ahead_log` / `vendor_pin_on_dev` / `genlock_vendor_pin_verdict`) in
`scripts/lib/version-integrity-vendor-pin.sh`. The gate sources both BEFORE its source-guard, so
sourcing the gate (`run_sourced` in `tests/version_integrity_gate.rs`) still defines every function;
a new pure facet family goes into its own `scripts/lib/version-integrity-*.sh` the same way, never
back into the gate body.

**main() = parsing + row calls + verdict (issue 1384, the ~300-line function budget; was ~500).**
Every per-facet row block is a named `vig_row_*` function, called in the original order:
per box `vig_row_box_engine` (the drift-guard `--compare` row) then `vig_row_obs_identity`; then
`vig_row_genlock_parity`, `vig_row_imag_bytes`, `vig_row_vendor_pin`, `vig_row_report_only_boxes`,
then the baseline rows and the verdict. The contract is written once in the header of
`scripts/lib/version-integrity-rows.sh`: inputs as arguments where bash allows, and the COUNTED rows
update main()'s `ok` / `bad` / `unknown` / `unknown_boxes` by bash dynamic scoping (those four names
must NEVER be declared `local` in a row, or the increments vanish). Every row returns 0, and the
report-only rows never touch the counters. Placement:
- a facet's row lives in its family lib (`vig_row_obs_identity`, `vig_row_vendor_pin`);
- rows without a family go to `version-integrity-rows.sh`;
- `vig_row_genlock_parity` stays IN THE GATE FILE (below the source-guard, beside
  `imag_bytes_verdict`), because `tests/drift_guard.rs` reads the gate's TEXT for its two
  `genlock_parity_consumed_paths "$la"/"$lb" "$strih_linux"` calls. It also reads main()'s
  `win_state` / `genlock_sha` arrays and appends to main()'s `parity_args`, which
  `vig_row_vendor_pin` then receives as its arguments.

A NEW facet adds its row as a `vig_row_*` function in its lib plus ONE call line in main(). The
vendor-pin range helpers are wrappers over the ONE shared `scripts/lib/vendor-range.sh`, which
drift-guard.sh's `imag_genlock_*` wrap too (`.claude/rules/early-gate-pin-doctrine.md`).

**Proving such a move is behaviour-neutral.**
- Export the pre-change `scripts/` + `vendor/README.md` (`git archive HEAD scripts vendor/README.md`)
  into a scratch tree.
- Source old and new under the tests' `set -uo pipefail; . gate; set +e` shape and diff `declare -f`
  of every function. Only the intended ones may change.
- For a row move, also source UNGUARDED copies (drop the source-guard and the trailing `main "$@"`),
  replace each `vig_row_*` call line in the new `declare -f main` with that function's canonical body
  (minus its argument/local prologue and `return 0`), and diff the result against the old
  `declare -f main`. `declare -f` drops comments and normalizes indentation, so only moved local
  declarations may differ.
- Execute the gate end-to-end from two scratch trees that differ ONLY in the changed files, over a
  fixture matrix that reaches every row branch (with the hermetic
  `VERSION_INTEGRITY_GATE_VENDOR_NEWEST/_PENDING/_AHEAD/_ON_DEV` seams AND without them), and compare
  stdout + stderr + exit code byte for byte.
- For the real-git paths, make each scratch tree a `git clone --shared --no-checkout` of the repo.
  Remove its remote, so the gate's `git fetch origin` fails the same way in both trees. Pin
  `refs/remotes/origin/{main,dev}` with `update-ref` and extract the scripts into the clone.
  drift-guard's `genlock_build_sha=` compare path needs `<root>/.git` to be a DIRECTORY, and a
  worktree's `.git` is a file, so in a worktree that path reads rc 127 and never reaches the helpers.
- Grep each branch's signature line in the new outputs, so the matrix is not trivially equal.
- The run for issue 1384 (82 gate cases, 43 drift-guard cases, both helper families over a synthetic
  two-branch repo and the real history) was byte-identical. The one caveat: a deliberately MISUSED
  one-argument helper call prints bash's own `$2: unbound variable` with the function's LINE number,
  which moves with the code, so normalize `line N:` for that stream only.
- The two covering Rust files: `cargo test --test version_integrity_gate --test drift_guard`.

The full text of this rule is in `.claude/rules-reference/version-integrity-gate.md`, which is not loaded automatically: before you change this area, grep that file for the topic, or take the line number from the index, and read that section there.

## Index of the full text (line number: section)

- 68: Two-step facet rollout: opt-in (#756-shape) → ENFORCED (#758-shape)
- 76: Enforced-facet fixtures MUST carry the enforced keys (the with_* injection pattern)
- 89: RESOLVED (#1067) — `port4455_owner_path` gather fixed via WMI ExecutablePath, then ENFORCED
- 117: GOTCHA — strih obs_installs / startup_chain DRIFT is #826's PHYSICAL cleanup, not a code bug
- 125: Bundle-state server Python tests
- 131: #770 — byte-derived DistroAV/libobs parity: gather the DEPLOYED bytes, opt-in
- 148: #1082 — imag `.so` byte facet + auto-source the CI manifest per box (parts 1+2; ENFORCE = #1100)
  - 153: imag byte facet is a TARGETED per-`.so` compare, NOT the whole-bundle walk.
  - 162: (History: the Windows auto-source below was retired with camera-box's Windows build, issue 1505.) The Windows auto-source MUST be gated on…
  - 171: The Windows FAST manifest (`windows-genlock-fast.yml` / `obs-genlock-fast-dll`) is obs.dll-ONLY.
  - 177: `scripts/lib/manifest-autosource.sh`
- 185: GOTCHA — a BUNDLE_MANIFEST test fixture MUST be one `files[]` entry per LINE (drift-guard's grep is line-based)
- 198: #1100 — imag byte facet ENFORCED; Windows half STAGED (the bundle-state-server can be STALE)
- 223: #1100 (Windows half) — ENFORCED (the staged half, unblocked 2026-08-18)
  - 228: Precondition 1 was unblocked by the supervisor (~19:30) redeploying the current bundle-state-server + restarting BundleStateServer.
  - 237: The flip: **`recording-e2e.sh`'s Windows FAST-manifest auto-source guard was collapsed from `if [ -z "$AUTO_WIN_MANIFEST" ] &&…
  - 246: Residual (in-scope, documented, NOT a refuse):
  - 252: The FAST manifest is obs.dll-ONLY, so ONLY the libobs core is byte-enforced on Windows; distroav stays SKIPPED (by design).
  - 259: **TEST:** new `tests/harness_windows_manifest_enforce_1100.rs` — a static-text guard on recording-e2e.sh (RED asserts the enforce = no…
- 267: #1346 — the FAST and FULL Windows builds are NOT byte-reproducible: the gate accepts either (`--alt-manifest`)
  - 269: Issue 1505 retired camera-box's own Windows build and, with it, the E2E auto-source below
    - 276: `windows-genlock-fast.yml` and `windows-genlock.yml` build the SAME source to DIFFERENT obs.dll bytes (same size).
    - 284: `manifest_autosource_fetch_win_full REPO SHA DEST` (`scripts/lib/manifest-autosource.sh`) fetches the FULL bundle's BUNDLE_MANIFEST.json…
    - 303: `version-integrity-gate.sh --alt-manifest PATH` threads it to every `--win-state` box exactly where `--manifest` is (only when the box…
    - 305: `drift-guard.sh --compare alt_manifest=PATH` (`compare_observed` arg 32, `drift_check_either`): - `obs_dll_sha256` is OK when the observed…
    - 340: Tests: `tests/drift_guard.rs` (`*_1346`, engine), `tests/version_integrity_gate.rs` (`run_gate_alt_1346`: full-bundle pass / foreign refuse…
- 346: #1164 — `--imag-acked-offline REASON`: an operator-acked absent imag must NOT UNKNOWN-refuse
- 374: #1351 — `--strih-linux`: mirroring `--imag-acked-offline` sometimes means editing `drift-guard.sh` too, not just `version-integrity-gate.sh`
- 397: issue 1462 — `--linux NAME`: the Linux grading for ANY `--win-state` box (the Linux stream box)
- 420: issue 1474 — the Linux boxes' deployed bundle BYTES: the fail-closed `linux_so_bytes` row
  - 426: **The ONE file list** `linux_obs_box_byte_paths` (`scripts/lib/manifest-autosource.sh`, which the gate now sources)…
  - 431: **The gate:** `--linux-manifest NAME=PATH` + `--linux-bytes NAME=path=sha,...` per `--linux` box (a byte arg for a box that is not…
  - 440: **The E2E** (`scripts/lib/e2e-linux-bytes.sh` `e2e_linux_bytes_gather`, called in `[0/8]` for each Linux box after `STRIH_LINUX_GATE_ARG` /…
  - 449: The fetch is sized, not guessed:
  - 456: **One sha, two CI runs:** the fetch takes the NEWEST successful `linux-genlock.yml` run at the sha, as the deploy planner does…
  - 462: Supervisor check on the next E2E:
  - 465: **Tests:** `tests/python/test_linux_bytes_gate_1474.py` (the real gate over live-shaped states, the REAL gather snippet on a fake box root…
- 471: GOTCHA — a test's bundle manifest and a win-state sharing one `write_state` name silently clobber each other → `obs_dll_sha256 UNKNOWN`…
- 495: Router entry (moved from CLAUDE.md, issue 1552)

<!-- rules-split 047dd2a9 340d05c3 a9865fcf 8f68b0e6 b7f853b6 6f08f97b d3287d00 ac9328d3 437466d2 2a90362f 515c9faa 0f26441b 9dba3665 523ef2ec 0b79e0b2 37f15c43 7eeccb87 36b5f4a5 ad8717bd f4a809e6 fe2ca689 ef19dd68 4c6438eb 8d8adeec 34c02541 c87d1e04 0c64284e 26101e86 cb63592b a7f2f8ee 9a8acf24 42fe4e6c d0b4e27d 56e9237a b5aa87e9 ff9b7026 1040bf49 -->

## Newest sections, in full

## issue 1462 — `--linux NAME`: the Linux grading for ANY `--win-state` box (the Linux stream box)

`--strih-linux` applied only to the box literally named `strih`, so the Linux stream box stream-snv
(22.10.2026) read its Windows-only facets as UNKNOWN and the whole E2E refused (exit 11: `stream`,
`stream:obs_installs`, `stream:port4455_identity`, `stream:obs_process_count`).

- `--linux NAME` (repeatable) Linux-grades the `--win-state` box NAME; `--strih-linux` is now just
  `--linux strih`. main() keeps a `linux_boxes` list; a box is Linux-graded iff its name is in it, and
  `strih_linux` (the flag the parity row hands `genlock_parity_consumed_paths "$la" "$strih_linux"`,
  pinned by tests/drift_guard.rs) is set iff `strih` is in it. A Linux `stream` takes the default
  consumed-path set there, which equals the strih-variant set (same Linux build).
- `--linux` with no name, or a name that no `--win-state` box carries (a typo would grade nothing),
  is a usage error (exit 1) before any row is printed.
- The SKIPPED rows name the box: `<name> is a Linux OBS box -- …` (OBS-identity lib) and drift-guard's
  `skipped on a Linux strih/stream box -- issues 1351/1462 --linux` (the old `… on a Linux strih`
  substring the 1351/1397 Rust tests read is kept as a prefix).
- The caller decides by fleet CLASS (the gate is pure, its labels are role tokens, not fleet names):
  recording-e2e.sh passes `${STREAM_LINUX_GATE_ARG:+--linux stream}` from `stream_box_platform`.
- Live proof: the 24.10.2026 `:8899` states of strih-snv + stream-snv (both cae5baf402) PASS under
  `--strih-linux --linux stream` and refuse 11 without the stream flag. Tests:
  `tests/python/test_stream_linux_e2e_1462.py` (the real gate + drift-guard over live-shaped states,
  the vendor-pin seams keep it offline; a genlock-sha mismatch still refuses 20).

## issue 1474 — the Linux boxes' deployed bundle BYTES: the fail-closed `linux_so_bytes` row

Owner 24.10.2026: the Linux strih-snv + stream-snv must be tested at least as hard as the Windows
boxes were. On a `--linux` box the obs.dll / distroav.dll byte rows are SKIPPED (no `.dll` there), so
until issue 1474 nothing graded the deployed library bytes of either Linux box. Now:

- **The ONE file list** `linux_obs_box_byte_paths` (`scripts/lib/manifest-autosource.sh`, which the
  gate now sources): `lib/x86_64-linux-gnu/libobs.so.30`, `libobs-frontend-api.so.30`,
  `obs-plugins/distroav.so`, `obs-plugins/obs-vban.so`, `obs-plugins/obs-audio-video-sync-dock.so`,
  `bin/obs` -- manifest-relative, deployed under `/usr` by setup-strih.sh. Read live 24.10.2026 on
  strih-snv: all six hash equal to their `BUNDLE_MANIFEST.json` entry of build cae5baf402.
- **The gate:** `--linux-manifest NAME=PATH` + `--linux-bytes NAME=path=sha,...` per `--linux` box
  (a byte arg for a box that is not `--linux` is a usage error, exit 1). Each `--linux` box gets a row
  `-- <name> linux .so byte parity (issue 1474, enforced) --` right after its own box rows
  (`vig_row_linux_bytes`, `scripts/lib/version-integrity-rows.sh`), graded by
  `linux_box_bytes_verdict` (the gate file): the issue-1082 imag compare (`imag_bytes_verdict`, which
  gained an optional row-name argument; imag's output is unchanged) plus a completeness check -- a
  listed file the box did not hash is a named UNKNOWN. FAIL-CLOSED: no gather, no manifest or an
  unreadable manifest is UNKNOWN (`<name>:so_bytes` in the roll-up); a mismatch is DRIFT naming the
  file and the box; a DRIFT outranks an UNKNOWN.
- **The E2E** (`scripts/lib/e2e-linux-bytes.sh` `e2e_linux_bytes_gather`, called in `[0/8]` for each
  Linux box after `STRIH_LINUX_GATE_ARG` / `STREAM_LINUX_GATE_ARG` are resolved): the bytes over plain
  ssh (`linux_obs_box_so_gather_cmd`, `UserKnownHostsFile=/dev/null`), the manifest by
  `manifest_autosource_fetch linux-genlock.yml obs-genlock-linux-x86_64-strih` (=
  `linux_obs_box_bundle_artifact`, pinned equal to the deploy's `fleet_linux_bundle_artifact_for`) at
  the box's OWN `genlock_build_sha` from its bundle state. The helper only collects; whatever it could
  not get is not handed over, and the gate refuses on it. It fills `LINUX_BYTES_GATE_ARGS`, expanded
  nounset-safe in BOTH gate invocations right after the win-baseline array, BEFORE the
  `--linux stream` / `--strih-linux` tail.
- **The fetch is sized, not guessed:** the strih artifact is one ~600 MB zip (run 40031379800:
  601430199 bytes) that GitHub serves only whole; at the measured ~1.9 MB/s that is ~320 s, over the
  300 s default gh bound, so the DOWNLOAD alone runs under `MANIFEST_AUTOSOURCE_DOWNLOAD_TIMEOUT_S=900`
  (`E2E_LINUX_BYTES_FETCH_TIMEOUT`; the run lookup keeps 300 s). Two boxes of one build fetch once
  per E2E: the helper reuses the first box's result for a second box with the same marker sha, a
  FAILURE included (review round 1: a repeated failed download would double the worst-case `[0/8]`
  wall time under the rig lease). The per-run cache makes the next E2E's fetch a few seconds.
- **One sha, two CI runs:** the fetch takes the NEWEST successful `linux-genlock.yml` run at the sha,
  as the deploy planner does (`fleet_pick_run_at_sha`). A re-run or a tag dispatch at the same sha
  builds DIFFERENT bytes, so a box deployed from the other run reads DRIFT (fail-closed, never a
  pass; the issue-1346 class). The fetched line names the manifest's `generated_at`; compare it
  with the box's own `/opt/obs-genlock/BUNDLE_MANIFEST.json` `generated_at` before calling a DRIFT a
  wrong deploy.
- **Supervisor check on the next E2E:** the `[0/8]` log shows `strih (10.77.9.202): bundle bytes
  gathered (6 files)` + `linux bundle manifest of build <sha> (generated <ts>) fetched` for both boxes and six
  `linux_so_bytes OK` rows per box, never a SKIPPED byte row for strih / stream.
- **Tests:** `tests/python/test_linux_bytes_gate_1474.py` (the real gate over live-shaped states, the
  REAL gather snippet on a fake box root, the helper through the issue-1462 fake sshpass and the
  `MANIFEST_AUTOSOURCE_CMD` seam, the REAL gate block against a stub gate). Every PASSING Linux-box
  gate test now carries a matching gather + manifest (`clean_linux_bytes_1474` in
  `tests/version_integrity_gate.rs`, `_clean_linux_bytes` in `test_stream_linux_e2e_1462.py`).

## GOTCHA — a test's bundle manifest and a win-state sharing one `write_state` name silently clobber each other → `obs_dll_sha256 UNKNOWN` (exit 11)

In `tests/version_integrity_gate.rs`, BOTH `write_state(name, json)` AND `write_manifest(name, …)`
(and `write_linux_manifest`) route through `write_state`, which writes to
`<tmpdir>/vig-test-<pid>/<name>.json` keyed SOLELY on `name`. So a test that passes the SAME `name`
to `write_manifest(…)` and to a `write_state(…)` (the strih/stream box state) makes the state json
— written LAST — OVERWRITE the bundle-manifest file. The gate then reads a win-state (no `files[]`)
as its `--manifest`; `manifest_sha_for_component "$manifest" obs` returns `""` →
`obs_dll_sha256 UNKNOWN (manifest <state>.json lists no obs.dll sha256)` → the box UNKNOWNs → gate
exit 11. The `distroav_dll_sha256` sibling then reads `SKIPPED (… not in this obs.dll-only
manifest)`. This is NOT a gate regression — the obs=UNKNOWN vs distroav=SKIPPED asymmetry is the
intended #758 invariant (obs.dll is the genlock-bearing core = mandatory-verify; distroav is
optional on an obs.dll-only manifest). The FIX is always in the test: give the bundle manifest a
name DISTINCT from every state file in the SAME test function (the passing `_770` baselines already
do this — `bundle_770_ok` vs `strih_bytes_ok_770`). Convention: prefix bundle-manifest names with
`bundle_` (e.g. `bundle_win_1351_unaffected`, `bundle_lx_1351_pass`), never a `strih_`/`stream_`
prefix a state also uses. **Incident (issue 1351, 2026-09-21):** THREE `_1351` tests
(`windows_strih_path_is_byte_identical…`, `gate_still_fails_a_linux_strih…drifts…`,
`gate_passes_a_linux_strih…platform_agnostic_facets…`) each shared a `strih_*_1351_*` name between
`write_manifest` and `write_state` → two were RED on dev CI (blocking the PR-1348 release cut), one
passed only because it expected a REFUSAL and a different facet caught it. A whole-file sweep to
catch this: compare the set of `write_(linux_)?manifest("NAME"` names against the set of
`write_state("NAME"` names — any intersection is a live clobber.

## Router entry (moved from CLAUDE.md, issue 1552)

- version-integrity-gate.sh Windows-stack drift gate (the 756→758 opt-in→ENFORCED two-step, the with_sha/with_obs_identity_ok enforced-fixture injection pattern, the port4455 non-elevated-gather limitation #829/#1067, strih obs_installs/startup_chain DRIFT = #826 physical cleanup not a code bug; issues 1377 + 1384: facet libs + main() as parsing + `vig_row_*` row calls + verdict, the row contract (counters by dynamic scope, never `local`), the parity row kept in the gate file for a text anchor, and the declare-f + end-to-end byte-identity proof recipe) → `.claude/rules/version-integrity-gate.md` (auto-loads on its `paths:`)
