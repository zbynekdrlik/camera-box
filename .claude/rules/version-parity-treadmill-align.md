---
paths:
  - "scripts/lib/camera-box-parity-align.sh"
  - "scripts/lib/frame-probe-parity-align.sh"
  - "scripts/camera-box-version-gate.sh"
  - "scripts/deploy-fleet.sh"
  - "tests/harness_camera_box_parity_align_1202.rs"
  - "tests/frame_probe_parity_align_1138.rs"
  - "tests/camera_box_version_gate.rs"
  - "tests/frame_probe_deploy_1138.rs"
  - "scripts/lib/build-id.sh"
  - "tests/python/test_align_build_id_1593.py"
---

# camera-box version-parity treadmill + the pre-[0/8] auto-align (issue 1202)

## The version scheme since issue 1476

Every camera-box version is a clean `X.Y.Z`; dev = main + one patch; every merge to main is tagged
`vX.Y.Z` with a GitHub Release (CLAUDE.md "Versions and releases"). The gate, the align and
verify-device read both `X.Y.Z` and a historical `1.7.0-dev.N`; the order rule is ONE lib,
`scripts/lib/release-version.sh` (a `1.7.0-dev.N` is OLDER than every `1.8.x`), and the gate's
PIN-DRIFT row names the direction. The align decision itself stays an equality check: a uniform
fleet on any version other than the candidate is aligned. The `dev.481`-style numbers below are
history.

## The treadmill (why the [0/8] camera-box gate refuses "for no reason")

`camera-box-version-gate.sh` (#875/#1136) reads each active box's `/usr/local/bin/camera-box
--version` and PINS it to `origin/main`'s Cargo.toml, with a `--candidate-pin` ACCEPT that passes
only when the whole active fleet is uniformly on THIS run's candidate. **During active dev,
`origin/main` lags `dev` by dozens of builds** (live: pin `dev.481` while the fleet ran `dev.550`),
so the main-pin can never match and the **candidate-pin accept is the ONLY passing path** — but each
dev commit bumps the candidate, leaving the fleet one build behind (`candidate-1`). The gate then
REFUSES every E2E until a manual `deploy-fleet` (live killed runs 32883434208 / 32892551674). That
is not a bug in the gate — it is a missing deploy step.

## The fix: `cambox_parity_align_before_gate` runs BEFORE the gate (scripts/lib/camera-box-parity-align.sh)

Wired into `recording-e2e.sh` right before the `[0/8]` gate call, on the SAME node list. It reads
each active box's version and, **only when the fleet is uniformly on ONE build != candidate (every
active box read)**, deploys the candidate to `/usr/local/bin/camera-box` fleet-wide so the gate's
own candidate-pin accept then passes. The gate is UNTOUCHED (still the single authority); the align
is best-effort. `cambox_align_action` verdicts: `NOCANDIDATE|UNKNOWN|MIXED|NOACTIVE|OK|ALIGN` (only
`ALIGN` deploys; `UNKNOWN` > `MIXED`; honours `CAMBOX_OFFLINE_ACK`). Mixed-between-boxes / any unread
box → NO deploy → the gate refuses exactly as before. Skipped under `CAMERA_BOX_VERSION_GATE_NO_MAIN_PIN=1`
(operator soak — never auto-realign over a deliberately-deployed build).

## THE BUILD-ORDER TRAP (cost a review round, issue 1202) — a [0/8] step CANNOT use `$PROBE_BIN_DIR`

`$PROBE_BIN_DIR/camera-box` (the harness's own candidate binary) is **built/normalized at `[1/8]`,
AFTER the `[0/8]` gate** (recording-e2e.sh: `PROBE_BIN_DIR` assigned + the CI `camera-box-probe`→
`camera-box` rename + the local `cargo build` all live in the `[1/8]` block). The workflow sets no
`PROBE_BIN_DIR`/`USE_PREBUILT_PROBE_DIR` before the harness. So at `[0/8]` that path is `target/release/
camera-box` = **STALE (a prior run's build) or ABSENT** — a `[0/8]` step that sources it silently
ships a stale build or no-ops.

**Rule: any `[0/8]`-time step needing the run's candidate camera-box binary must source the CLEAN
`camera-box-linux-amd64` CI artifact** (downloaded from the newest successful `ci.yml` run on the
candidate branch via `gh run download` → `deploy-fleet.sh --binary`), NEVER `$PROBE_BIN_DIR`. That
artifact EXISTS at `[0/8]` (ci.yml built it on the dev push) and is the correct clean production
binary (not the probe-featured one). **Always version-GUARD it: if the newest published build !=
the candidate (its own ci.yml not done yet), do NOT deploy** — never ship a stale build to "align";
the gate refuses and self-heals once ci.yml publishes the candidate. The same `[0/8]`-before-`[1/8]`
ordering fact is why the sibling frame-probe align (below) ALSO fetches the CLEAN CI artifact via
`gh run download` at `[0/8]`, never `$PROBE_BIN_DIR` (which is built at `[1/8]`).

## Artifact resolution is COMMIT-SCOPED, never "newest on branch" (issue 1244)

`cambox_align_deploy()`'s ci.yml-artifact resolution used to be "newest successful ci.yml run on
branch dev" (`gh run list --branch dev --workflow ci.yml --status success --limit 1`) — that query
was PROVEN non-deterministic **inside the E2E job's own runner environment** (self-hosted runner,
GITHUB_TOKEN): live runs 33400360170 (14:13) and 33425283884 att.2 (18:44) both resolved a
PREHISTORIC build (dev.428/dev.439) while the real newest build (dev.591/dev.594) was already
published — an identical manual query from an interactive shell (a different token) resolved
correctly, so the anomaly is runner-environment/token-scoped, not a logic bug in the query shape.
Each false-refuse burns a whole E2E cycle (2 wasted cycles on 2026-08-31).

**Fix: resolve by the candidate's OWN commit sha** (`gh run list --commit "$sha" ...`, via the new
`cambox_align_candidate_sha` — override `CAMBOX_ALIGN_CANDIDATE_SHA`, fallback `$GITHUB_SHA`, final
fallback `git rev-parse HEAD` in the lib's own checkout). Every successful ci.yml run for a given
commit builds the same source, so "which run is newest" stops being a question whose answer can
differ in substance. **NO fallback to the old branch-based query when `--commit` finds nothing** —
that would silently reopen the exact non-determinism the fix removes; "no run for this commit"
stays the existing refuse/self-heal path (candidate's own ci.yml not published yet). The now-unused
`CAMBOX_ALIGN_CI_BRANCH` seam was removed (confirmed unconsumed elsewhere via
`grep -rn CAMBOX_ALIGN_CI_BRANCH tests/ scripts/`).

**⚠️ The `$GITHUB_SHA` fallback is WRONG on a `pull_request`-triggered workflow — it resolves the
SYNTHETIC merge commit (`refs/pull/N/merge`), never the PR's head commit** (a review catch on
#1244 itself — the "no explicit wiring needed" claim in the original fix was false). ci.yml
(push:[dev,main] only) never builds a run for that merge sha, so an un-wired `pull_request` caller
gets a 100% (not merely intermittent) false-refuse — strictly worse than the bug being fixed. The
FIX for the fix: `full-path-e2e.yml`'s "Recording-based 4-node..." step's own `env:` block
EXPLICITLY sets `CAMBOX_ALIGN_CANDIDATE_SHA: ${{ github.event_name == 'pull_request' &&
github.event.pull_request.head.sha || github.sha }}` — the same `github.event.pull_request.head.sha`
the sibling `#703` fetch step in that workflow already uses for the identical reason. **Any NEW
caller of `cambox_align_deploy`/`cambox_parity_align_before_gate` on a `pull_request`-triggered
workflow MUST wire `CAMBOX_ALIGN_CANDIDATE_SHA` explicitly the same way — never rely on the bare
`$GITHUB_SHA` fallback there.**

**The sibling `scripts/lib/frame-probe-parity-align.sh` (issue 1138, below) still has the OLD
branch-based `gh run list --branch "$branch"` resolution — same bug shape, NOT fixed by #1244**
(out of that issue's named scope: it names only `camera-box-parity-align.sh`). Filed as **#1245**
(`frame-probe-parity-align.sh: same 'newest ci.yml on branch' non-determinism as #1244`); do not
assume the frame-probe align is commit-scoped until that lands, and mirror the `pull_request`
merge-sha trap above into its fix too.

## The frame-probe (cam2 painter) SIBLING align (issue 1138)

`scripts/lib/frame-probe-parity-align.sh` is the frame-probe twin of this camera-box align, same
shape and same `[0/8]` placement, for a DIFFERENT binary: cam2's steady-state painter
(`/usr/local/bin/frame-probe`, run by `cam2-painter.service`). WHY it was needed: frame-probe is
auto-deployed ONLY at dev→main merge (ci.yml `deploy-fleet` is main-only), so between merges the
deployed painter silently LAGGED the current build (the live 2026-08-29 incident — an uncompensated
QPSK A/V marker + a dark issue-1196 aux tick until a MANUAL redeploy). `frame_probe_parity_align_before_gate`
deploys the candidate painter to cam2 every E2E run so pin+deploy advance together (orphan-PROOF).

Key differences from the camera-box align (do NOT copy them across blindly):

- **Since issue 1599 `[1/8]` fetches the same pinned release, nothing is built on dev1:** the notes below
  on a byte-different LOCAL build describe the time before it.
- **Source of truth = the clean `probe-tools-linux-amd64` CI artifact** (fetched via `gh run download`,
  the frame-probe binary inside it), NOT the dev1 local `$PROBE_BIN_DIR` build. full-path-e2e.yml
  does NOT set `USE_PREBUILT_PROBE_DIR`, so `[1/8]` builds frame-probe LOCALLY on dev1 — a
  byte-different sha for the same source. Pinning against the CI artifact makes the sha compare
  EXACT (both sides = the artifact bytes) and matches what ci.yml deploy-fleet actually ships.
- **Version-guard has no `--version` on frame-probe** — guard via the co-located `camera-box-probe
  --version` in the SAME probe-tools artifact == the Cargo.toml candidate; an UNRESOLVABLE candidate
  ("") REFUSES (never align blindly — the align decision keys on the SHA, so unlike camera-box an
  empty candidate would otherwise disable the guard entirely).
- **Deploy path = a NEW `deploy-fleet.sh` frame-probe-ONLY mode** (`--frame-probe` WITHOUT
  `--binary`/`--run`): deploys ONLY the cam2 painter (the issue-892 enable-state-preserving
  lifecycle, `frame_probe_restore_enable_decision`), NEVER a camera-box fleet deploy. It FAILS LOUD
  if cam2 is not in `CAMERA_SET` (its only job is that deploy — a skip must not report false success).
- **cam2-only + unconditional** (cam2 is the painter regardless of active-set membership); honours
  `CAMBOX_OFFLINE_ACK`; exports `FRAME_PROBE_ALIGN_CI_BIN` so recording-e2e's `[1/8]` report-only
  pin verifies the just-deployed painter against the SAME artifact bytes.
- **The gh-downloaded artifact dir is age-swept at the orchestrator's entry** (the mktemp runs in a
  `$(...)` subshell, so its path can't be reclaimed by the caller — a >2h age-bounded sweep of
  `frame-probe-align-ci.*` bounds the /tmp leak without racing a concurrent run).
- **Now a HARD gate (issue 1235), was REPORT-ONLY.** The report-only->hard two-step landed once
  the [0/8] auto-align was rig-proven (the active deploy path + the [1/8] pin OK observed end-to-end
  on the first green 7-cam series). The [1/8] pin runs `camera-box-version-gate.sh --frame-probe-only
  --frame-probe-hard` and EXITS NON-ZERO on a lagging (30) or unverifiable (31) painter — fail-closed
  per early-gate-pin-doctrine. **The KEY design trap: in HARD mode the expected sha is
  `FRAME_PROBE_ALIGN_CI_BIN` ONLY, never the `$PROBE_BIN_DIR/frame-probe` local fallback** — the dev1
  LOCAL build is byte-different from the CI artifact (full-path-e2e.yml sets no `USE_PREBUILT_PROBE_DIR`),
  so a hard compare against it would false-ALARM every run; an empty `FRAME_PROBE_ALIGN_CI_BIN`
  (align could not source probe-tools) is therefore UNKNOWN->REFUSE (fail-closed), NOT a local compare.
  The `--no-main-pin` operator soak keeps the old #1138 report-only local-build pin (`|| true`), the
  same escape the [0/8] align honours (soak => align skipped => no CI source of truth to hard-pin
  against). The gate's `frame_probe_pin_gate` is the hard sibling of `frame_probe_pin_report`; the
  full-parity supplement + report-only mode are byte-unchanged.

Same seams idea as camera-box (`.claude/rules/*` + `tests/frame_probe_parity_align_1138.rs`):
`FRAME_PROBE_ALIGN_ARTIFACT_DIR` (pre-fetched dir, skip gh), `FRAME_PROBE_ALIGN_SKIP_VERSION_GUARD`,
`FRAME_PROBE_GATE_SHA_<NAME>` (deployed-sha read seam, shared with the gate's own report),
`FRAME_PROBE_ALIGN_DEPLOY_CMD`/`_DEPLOY_FLEET` (deploy override), `FRAME_PROBE_ALIGN_CANDIDATE`/
`_CARGO_TOML` (candidate version).

## Acked-offline boxes: exclude from the DEPLOY scope, not just the decision

`deploy-fleet.sh` does NOT consult `CAMBOX_OFFLINE_ACK`/`rig-fleet.txt`, so an acked box passed in
`CAMERA_SET` gets a (failed, or worse — clobbering an intentionally-staged box) deploy attempt. The
decision (`cambox_align_action`) excludes acked boxes AND the orchestrator must exclude them when
building the deploy `names` (`cambox_offline_ack_is_acked "$name" && continue` before `names+=`) —
mirror the gate.

## Verification — seams make the impure path testable

The lib is source-only (`# airuleset:script-ok`, no top-level `set -euo pipefail`). Verify:
`bash -n` + `shellcheck -S warning`; source the lib under `set -euo pipefail` and drive the
decision matrix + the orchestrator + the real deploy path via the seams — `CAMBOX_ALIGN_DEPLOY_CMD`
(full deploy override), `CAMBOX_ALIGN_CANDIDATE_BIN` (a pre-fetched binary, skips gh),
`CAMBOX_ALIGN_DEPLOY_FLEET` (a fake deploy-fleet recording its `CAMERA_SET`+`--binary`), and the
gate's own `CAMERA_BOX_VERSION_GATE_VERSION_<NAME>` read seam (a file of raw `--version` output). A
green bash-level RED→GREEN predicts the `tests/harness_camera_box_parity_align_1202.rs` pass.

### A gate function's always-printed BANNER can silently break a `!out.contains(WORD)` negative row-assertion (issue 1235)

`camera-box-version-gate.sh`'s frame-probe pin functions print a `-- ... sha-pin ... --` BANNER
to stdout BEFORE the per-node verdict loop. When a subprocess test (`run_gate_env`) exercises a
case that produces NO verdict row — an acked-offline box, or a dormant/skip path — and asserts the
ABSENCE of a verdict word (`!out.contains("ALARM") && !out.contains("UNKNOWN")`), that assertion
matches the BANNER if the banner text happens to contain those bare words, so the test is
GUARANTEED-RED even though the gate behaved correctly. This is INVISIBLE when you run the gate by
hand (its exit code + stdout look right; only the Rust substring assertion trips). It bit the issue-1235
hard-gate flip: `frame_probe_pin_gate`'s banner said `fail-closed on UNKNOWN/ALARM`, and the
acked-offline test's `!out.contains("UNKNOWN")` matched it. **Rule: keep a gate BANNER's wording
DISTINCT from the exact words a per-node verdict ROW prints** (reworded to `fail-closed on an
unverified or lagging painter`), so a positive `out.contains("ALARM")` can only be satisfied by a
real row and a negative `!out.contains("ALARM")` genuinely proves no row — OR assert row-SHAPES
(no line whose trimmed start is the node name) instead of a bare word. When you add/reword any
banner or verdict-row string in this gate, `grep -n 'out.contains\|!out.contains'
tests/camera_box_version_gate.rs` and check every word your banner now shares with a row.

## Artifact resolution is COMMIT-SCOPED, never "newest ci.yml run on a branch" (issue 1245)

`frame_probe_align_resolve_ci_bin` (frame-probe-parity-align.sh) used to resolve the candidate
`probe-tools-linux-amd64` artifact via "newest successful `ci.yml` run on branch `dev`" — the
IDENTICAL pattern issue 1244 found broken in `cambox_align_deploy` (camera-box-parity-align.sh):
inside the self-hosted E2E runner job that resolution repeatedly returned ANCIENT runs even while
the candidate's own `ci.yml` was already `success` (the runner's own environment/token, not a
reproducible general `gh` bug — a plain interactive shell resolved the correct newest run). The
fix, mirrored per-file (frame-probe here, camera-box on its own ticket): resolve **by the run's
own candidate COMMIT** via `frame_probe_align_candidate_sha` (`gh run list --commit "$sha"`,
never `--branch`) — deterministic regardless of the anomaly, since "no run for this exact commit
yet" IS "the candidate genuinely not published yet" (self-heals once ci.yml completes).

**Resolution order (`frame_probe_align_candidate_sha`): `FRAME_PROBE_ALIGN_CANDIDATE_SHA` (explicit
seam) → `GITHUB_SHA` (Actions' auto-set var) → `git rev-parse HEAD` (local/non-CI, anchored via
`$_FPPA_HERE` so it's cwd-independent).** The explicit seam exists because of a critical trap: on a
`pull_request` event, `GITHUB_SHA` is the SYNTHETIC MERGE COMMIT the runner builds to test the
merge, NOT the PR's head commit — but `ci.yml` only ever runs (`push: [dev, main]`) and publishes
for the REAL head commit, so a bare `GITHUB_SHA` on `pull_request` is a PERMANENT false-refuse, not
merely stale-until-retry. `full-path-e2e.yml` (the only `pull_request`-event caller of this lib)
wires `FRAME_PROBE_ALIGN_CANDIDATE_SHA: github.event.pull_request.head.sha` on that event — the
SAME #703 pattern its "Fetch the matching Windows recording-verdict.exe" step already uses;
push/workflow_dispatch runs resolve the seam's ternary to plain `github.sha` there instead (the
workflow always SETS the seam — never literally unset — but that resolves to the same value
`GITHUB_SHA` would, since both are the real head on those events).
`FRAME_PROBE_ALIGN_CI_BRANCH` (the old branch-selection seam) is REMOVED — nothing else consumed it.

## The run may still be RUNNING: accept it once its `Build` job succeeded (issue 1387, 30.10.2026)

Both aligns resolve the commit's ci.yml run through ONE helper, `ci_build_job_run_id REPO SHA`
(`scripts/lib/ci-build-job-run.sh`): the run in ANY state, accepted once its `Build` job (the one
that uploads `camera-box-linux-amd64` + `probe-tools-linux-amd64`) completed with success; empty
while it runs or after it failed. Never `--status success` on the whole run: the Python harness
tests make the run take 30+ minutes, while the E2E's own fetch now waits only for the windows-probe
job, so the harness reaches `[0/8]` long before the run concludes (E2E run 41001425945: the
frame-probe align found nothing). A red ci.yml still blocks the merge by itself.

## A dev build left on ONE cambox after a live test refuses the release E2E (13.11.2026, PR 1520)

A feature test that deploys the dev build to one camera (issue 1501's preview toggle on cam5 = 1.8.12
while main was 1.8.11) leaves the fleet MIXED. The [0/8] auto-align aligns only a UNIFORM fleet, so the
release E2E refuses at `camera-box-version-gate` (`cam5 1.8.12 PIN-DRIFT ... NEWER than main`) about a
minute in. Before opening a release PR, put every tested box back on main:
`CAMERA_SET="cam5" scripts/deploy-fleet.sh` (the main head's ci.yml artifact; it also checks the relay pin).

## The version guard reads the build's commit (issue 1593, 13.12.2026)

`camera-box --version` (and `camera-box-probe --version`) print `camera-box X.Y.Z+g<10 hex>` since
4b399f42fc. Both aligns' version guards read the last `--version` token, so a literal compare with the
Cargo.toml candidate refused the candidate's own artifact (release 1.8.31 E2E 49124594286 attempt 3,
the frame-probe align: `newest ci.yml probe build=1.8.31+g3efd322dad -- NOT deploying`). Both guards now
call `build_id_matches_candidate VERSION CANDIDATE SHA` (`scripts/lib/build-id.sh`): the release part
must be the candidate AND the build must be `g` + the first 10 hex of the candidate commit (the SAME
`*_candidate_sha` the artifact was resolved by). A binary with no build part (older than 1593) passes
on the release alone; a build with no sha to check refuses. Any NEW reader of a camera-box `--version`
token that compares it with a version reads the release part (`build_id_release`), never the raw token.
Tests: `tests/python/test_align_build_id_1593.py`.

## Router entry (moved from CLAUDE.md, issue 1552)

- camera-box version-parity treadmill + the pre-[0/8] auto-align (`camera-box-parity-align.sh`: the main-lags-dev candidate-pin-only-path treadmill; align only a uniform-stale fleet; the BUILD-ORDER trap — a [0/8] step must source the CLEAN `camera-box-linux-amd64` ci.yml artifact, NOT `$PROBE_BIN_DIR` which is built at [1/8]; version-guard against a stale deploy; acked-exclusion from the deploy scope; #1202) → `.claude/rules/version-parity-treadmill-align.md` (auto-loads on its `paths:`)
