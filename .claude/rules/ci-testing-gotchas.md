---
paths:
  - ".github/workflows/*.yml"
  - "tests/*.rs"
  - "tests/python/*.py"
  - "scripts/version-integrity-gate.sh"
  - "scripts/drift-guard.sh"
  - "scripts/dantesync-gate.sh"
  - "scripts/clock-offset-guard.sh"
  - "scripts/*_calibrate.py"
  - "scripts/recording-e2e.sh"
  - "scripts/rig-mode.sh"
  - "scripts/*-alert-watchdog.sh"
  - "scripts/lib/rig-lease.sh"
  - "scripts/lib/rig-lease.sh"
  - "scripts/lib/shellcheck-pin.sh"
---

# CI + bash-test-harness gotchas (#826)

The full text of this rule is in `.claude/rules-reference/ci-testing-gotchas.md`, which is not loaded automatically: before you change this area, grep that file for the topic, or take the line number from the index, and read that section there.

## Index of the full text (line number: section)

- 5: Splitting ONE combined multi-`--box`-style gate call into TWO calls silently stales a window-bounded "all boxes in this window" test (#888)
- 25: Appending a word to a `scripts/recording-e2e.sh` banner: the occurrence-count anchor sweep is BLIND to NEGATED (must-not-contain) region…
- 67: Adding a STEP between the merge call and `exit "$GATE"`: the occurrence-count sweep is BLIND to the 703 byte-DISTANCE window too (#1265)
- 97: Raising a shared formula constant (a `PHASE_SYNC_FLOOR_MS`-style floor/cap) breaks EVERY hardcoded literal test expectation that assumed…
- 125: Getting a genuine pre-fix RED commit when you already edited a file straight to GREEN
- 137: A pushed commit can silently CANCEL the in-flight hardware E2E gate — check the concurrency group before your second push
- 180: `run_sourced`-style bash test harnesses inherit the sourced script's OWN `set -e`
- 202: A "bounded loop" content-assert scans the WHOLE script text — a genuinely-bounded NEW loop can still trip it (#830)
- 217: Isolate ANY shared-host-path (lockdir/heartbeat/lease file) to a per-test tempdir — never the real path (#830)
- 235: Testing a "read N times" polling loop offline: make the fixture-injection env var accept an EXECUTABLE, not just a static file (#836)
- 259: Parallelizing a `set -euo pipefail` script's loop body with `&`/`wait` (#836)
- 292: Extracting a shared PS/bash snippet into a `scripts/lib/*.sh` helper can make it appear TWICE in one generated output — a bare-text…
- 318: Piping the FULL local `cargo test` run through `tail` hides an early failure AND makes the exit code lie (#895)
- 338: A single `verify_imag_pure_functions` test can FAIL under full-suite parallel `cargo test` load, yet pass every time in isolation (#912)
- 356: A red hardware Full-path E2E on YOUR PR can be caused by ANOTHER concurrent ticket's LIVE FLEET STATE drift — not your diff, and not a…
  - 367: Live incident (2026-08-01, PR #922 / issue #690):
  - 373: Before debugging your own diff over a Full-path E2E failure:
  - 380: **What to do:** file it as ITS OWN issue (never bundle it into your ticket's PR — a rig-ops fleet redeploy is categorically different work…
  - 388: SUPERVISOR resolution recipe (how #923 was actually converged, 2026-08-01):
  - 407: A SECOND, DIFFERENT log signature for the same class of "not your diff" failure — `UNKNOWN` (incomplete read), not `DRIFT` (mismatched…
- 435: A branch's own explanatory comment can DEFEAT a negative-substring anchor test written against it (#942 hardening session, 2026-08-02/03)
- 466: A commit message merely MENTIONING the airuleset hooks PATH in prose can false-trip `block-foreign-airuleset-write.sh`
- 478: Restoring a temporarily-relaxed STRICT gate term: mine historical CI runs, and check whether the ticket's own "closes when" premise…
- 517: `gh run view --log` can return ZERO lines for a freshly-completed run — fall back to the jobs API
- 536: A static-anchor test that SLICES a region leaves everything outside that region unguarded — including the step's own log banner
- 558: A trailing `///` doc-comment block at the end of a `.rs` test file fails to compile if nothing follows it
- 565: Writing a NEW block-comment header for a group of new functions self-collides with `.split("fn_name()")`-style slicing anchors -- three…
- 600: `full-path-e2e.yml` (the hardware gate) triggers ONLY on `pull_request` targeting main -- a plain `git push origin dev` with no open PR…
- 611: `set-ndi-mapping.py`'s plain (non `--verify-only`) run ALREADY re-reads + hard-fails on mismatch -- the gap was SCOPE (active-only), not a…
- 624: Re-arming (or relaxing) a `gates_overall_pass()`-style seam: grep the WHOLE repo, not just the file that OWNS the seam (issue 861 re-arm…
- 648: A test-harness temp dir hand-rolled from pid+timestamp is a latent collision (#975)
  - 661: Guarded since issue 1409.
  - 677: A std-only lift-and-compile gate must not compile to a FIXED temp path either (issue 1367).
- 687: A shared JSON/state file read FIELD-BY-FIELD (N separate parses) tears when a peer deletes it mid-read; read it ATOMICALLY (#970/#980)
- 699: A flaky gate test that races a wall-clock releaser: tie the trigger to the gate's OWN cadence, not a sleep (#970/#980)
- 711: Make a shared lockdir's TEARDOWN atomic too, not just the read — rename-then-delete (#857)
- 736: A RED test that intentionally leaks a SIGTERM-immune child will HANG a `cargo test ... | tail` pipeline (#850)
- 751: GOTCHA — the #675 sourced-helper pattern also covers a LOCAL (dev1-side) command, and a NEW `.find()` marker must be unique across the…
- 777: NEVER update the shared rustup toolchain mid-round (live incident 2026-08-17)
- 791: A report-only bash-lib probe called as a BARE statement aborts the run on a grep no-match under the CALLER's `set -euo pipefail` — and a…
- 823: A NEW real state mutation added BEFORE `cleanup()`'s own EXIT trap installs needs its OWN temporary trap (issue 808, 🔴 review finding)
- 854: Generating a `.rs` test file's contents via a Python script: a plain `'\t'`/`'\n'` inside a Python (non-raw) triple-quoted string silently…
- 895: `$GITHUB_SHA` on a `pull_request`-triggered job is the SYNTHETIC merge commit, never the PR's head — any commit-scoped `gh run list…
- 930: A `.log` test fixture is GITIGNORED (`*.log`) — it silently won't commit; use `.txt` (#1265)
- 940: The worktree-isolation guard ALSO refuses a plain `rustc`/`g++`/`python3` command whose PATH is a shell VARIABLE — inline literal paths…
- 960: A worktree-isolated worker CANNOT locally run a sourced-bash-lib test or a PATH-stubbed dry-run (#1265)
- 976: Clippy `doc_lazy_continuation` — a doc line starting with `+ ` (or `- `/`* `/`1. `) is a Markdown LIST ITEM (issue 1196 integration…
- 988: Inserting a NEW line right after an existing `# shellcheck disable=SC2XXX` directive silently REBINDS it to the wrong statement (issue 1260)
- 1003: Calling a validate-and-warn resolver function TWICE (once to build a value, once to log it) double-prints its side effect (issue 1260)
- 1018: A dev1-watchdog ssh probe wrapped in `timeout <cmd>` BYPASSES a sourced test's `<cmd>` FUNCTION stub → the "hermetic" test hits the LIVE…
- 1041: Testing git-ancestry-dependent logic: build a throwaway synthetic repo, never pin against THIS repo's own live history (issue 1292)
- 1082: A delegation-parity pytest that loads BOTH modules via `spec_from_file_location` CANNOT assert `is`-identity across them (#1308)
- 1100: `bash <written-file>` RUNS in a worktree where `bash -c '…source…'` is refused — so a worker CAN locally exercise a sourced-lib functional…
- 1123: A red Lint/CI job on the PR head silently EATS the Full-path E2E run too — the #703 verdict-binary fetch polls ci.yml for 20 min, then…
- 1143: Branching a Windows-only touch-point on a NEW platform resolver: check the anchor's fixed-byte-window headroom BEFORE inlining the new…
- 1163: A new Linux-box-reached-over-plain-ssh sibling script: `recording-verdict-on-imag.sh` is the reusable TEMPLATE, including its issue-1118…
- 1180: Bounding an ANCHORED gate invocation that an executed-region test RUNS: an unconditional `${VAR:-}` prefix + inline `|| { fn; }` tail…
  - 1187: It DUPLICATES every anchor string in the invocation (1→2).
  - 1191: The executed-region tests would then hit an UNDEFINED lib function.
  - 1196: The anchor-safe + test-safe shape is an UNCONDITIONAL command-PREFIX threaded through a `${VAR:-}` expansion, plus a NAMED banner in an…
  - 1198: Resolve the prefix ONCE, in a neutral zone BEFORE any executed-region slice (issue 1351 put it right after `STREAM_PW=…`, well before the…
  - 1203: Prepend `${STRIH_LX_GATE_PREFIX:-}` UNQUOTED to the invocation (before the script path, AFTER any `VAR=1 VAR2=1` env prefixes — `timeout`…
  - 1208: Append a `|| { _rc=$?; strih_lx_preflight_timeout_banner "$_rc" "<call name>" "${…:-300}"; exit "$_rc"; }` tail.
  - 1213: Anchor-count traps confirmed on this exact edit:
- 1226: The worktree-isolation guard refuses a Bash command that merely CONTAINS the substring `git` — including a `github.com` URL, a…
- 1260: Wiring a NEW `. "$HERE/lib/*.sh"` source into recording-e2e.sh: the shellcheck directive doubles the basename, so a "sourced once" anchor…
- 1278: A >128 KB "large log" fixture passed as ONE env var makes bash never start (E2BIG) — feed it from a file (issue 1317 remainder)
- 1290: Pinning a PRINTED shell command: parse it with BASH, never python `shlex` (issue 1317 part 4)
- 1302: Waiting on your own async review dispatch from a worktree: a SCRIPT FILE with a `date +%s` deadline (issue 1357)
- 1323: A Python CLI test that overrides HOME also hides the USER site-packages (issue 1346)
- 1332: A fake `sshpass` that PATTERN-MATCHES the remote command and fakes its result tests nothing — make it RUN the text (issue 1371)
- 1348: Editing a file that holds a credential literal the tool output shows as `<<REDACTED>>` (issue 1302)
- 1358: An EXIT trap that must restore remote state: four traps that each silently skipped the restore (issue 808)
- 1388: bash 5.2 `${var//pat/$rep}`: an `&` in `$rep` expands to the matched text (issue 808)
- 1394: Two worktree-lane setup traps (issue 1372, dantesync 1.11.0 slice)
- 1410: Patch scripts and the `Edit` tool: trailing spaces get dropped (issues 1367, 1382)
- 1420: GOTCHA — a python harness test that passes on dev1 can be reaching the LIVE rig (issue 1372)
- 1432: Running the subprocess tests with NO network from a worktree lane: put the command in a script FILE (issue 1372)
- 1461: Emitted PowerShell can be RUN locally, not only read as text (issue 1372)
- 1511: A pytest that sources a bash lib must source it under the CALLER's `set -euo pipefail` (issue 1357)
- 1521: Moving a test's assertions to another file can leave its HELPER dead — CI clippy then fails (issue 1357)
- 1528: Running the WHOLE tests/python suite locally: use pytest-xdist (issue 1387)
- 1540: A function that runs its own `=~` clobbers the caller's BASH_REMATCH (issue 1387)
- 1548: A pytest must not catch an exception CLASS from a module another test file may swap in `sys.modules` (issue 1380)
- 1560: A bash-vs-Rust parity gate over FINAL verdicts can be blind to a shared lookup table (issue 1380)
- 1570: A compiled-header parity gate with a STALE test binary reports a fake C-vs-Rust divergence (issue 1381)
- 1588: Fake-harness traps from the soak and restart-matrix tests (issue 1367)
- 1611: Running ONE loop cut out of a rig-mode.sh function, for real (issue 1302)
- 1623: A test fixture holding a real 40-hex commit sha is blocked as a "secret" at `git add` AND `git commit` (#1394)
- 1645: `mapfile < <(cmd; printf 'rc\0%s\0' "$?")` loses `cmd`'s exit code under `set -e` (issue 808)
- 1656: A test that runs a real tool where it exists must ALSO pass where it does not (issue 808)
- 1666: Splitting an over-budget pytest file mechanically, and testing a bash restore trap (issue 808 heal review)
- 1689: Fixture traps that let a mutant (or the old code) pass (issue 1399, issue 1462)
- 1705: A test harness that runs bash must pass values as ARGUMENTS, never inside the script text (issue 1302)
- 1716: A pwsh Remove-Item that must fail NON-terminating: a read-only parent directory, not a non-empty one (issue 1302)
- 1727: A bash bracket RANGE in a validation regex follows the locale: spell the set out (issue 1302)
- 1754: A mutation harness that runs the replica with a MINIMAL env reports every mutant "killed" (issue 1404)
- 1763: An awk replica pinned by a parity harness: its fixtures must sort differently as text and as numbers (issue 1302)
- 1776: A sourced lib that DELETES files must reset the caller's shell state first (issue 1395)
- 1801: A "hung box" fixture must hang BEFORE it answers, and `timeout 0` is no bound (issue 1413)
- 1814: A scratch-tree mutation run must COMPILE the test against the scratch tree: `env!("CARGO_MANIFEST_DIR")` is baked in (issue 1424)
- 1824: A test that renders log lines from the shipped C format strings is RED for the wrong reason before the C changes (issue 1425)
- 1833: A test that pins a JSON `\u` escape must ASSERT the escape is in the frame text (issue 1453)
- 1843: A git ownership check in a root-run script is testable as non-root: `GIT_TEST_ASSUME_DIFFERENT_OWNER=1` (issue 1467)
- 1853: A new call in a verify-strih item must not expand `HERE` (or another orchestrator-only variable)
- 1863: NEVER run the full shellcheck locally without `MemoryMax`, and only with the pinned binary (issue 1395)
  - 1867: The culprit is not one construct.
  - 1872: **The fix:** CI installs the pinned release from `scripts/lib/shellcheck-pin.sh` (0.11.0, sha256-checked).
  - 1885: **The set is pinned** by `tests/shellcheck_workflow_gate.rs`.
  - 1887: **Local full run** (one Bash call per line in a worktree lane, or from a script file):
  - 1903: A comment line that starts with the word `shellcheck`
- 1907: A new local in a lib can raise shellcheck warnings in ANOTHER file of the multi-file run (issue 1485)
- 1915: Reading a pinned git dependency's other crates from a test: never `cargo metadata --offline` (issue 1487)
- 1921: `while read ...; do [ "$k" = x ] && v=...; done < file || return 1` always returns 1 (issue 1485)
- 1930: A `"RC=1" in out` assertion passes on `RC=127` (issue 1387)
- 1937: Router entry (moved from CLAUDE.md, issue 1552)

<!-- rules-split 07762bbd 11815d3e 9ce6bc9e 3922606c 3bf00dfe 6c468153 a5dc70a9 444f094f 0f86240b d7e0d7fb 6dcef742 b2b6546a 68dae73d f3b2a204 379fc6a9 ff9b7026 f89d5192 -->

## Newest sections, in full

## NEVER run the full shellcheck locally without `MemoryMax`, and only with the pinned binary (issue 1395)

[… the earlier parts of this section are in the reference file]

- **The fix:** CI installs the pinned release from `scripts/lib/shellcheck-pin.sh` (0.11.0,
  sha256-checked). The 11 entry scripts whose closure passed 1 GB carry a file-scoped
  `extended-analysis=false` directive on line 2, its reason as a trailing `# issue 1395: ...` on
  the SAME line: several of these scripts sit at a pytest line budget (setup-strih.sh at exactly
  1000), and a two-line form broke 18 budget tests. The full run peaked at 984 MB, rc 0, in
  ~3.5 min (26.10.2026); by 23.11.2026 it read 1.93 GB under `/usr/bin/time -f %M` on the unchanged
  origin/dev tree, so the 2G MemoryMax below is marginal and one run was killed (137). By 10.12.2026
  the unchanged origin/dev d60d2741eb read 3.19 GB (rc 0, 15-23 min at nice 19 beside other work), so
  the local run needs `MemoryMax=4G` now (issue 1588 measured base vs lane: +6 MB). A new lib a
  heavy closure sources can be kept out with `# shellcheck source=/dev/null` (it is still linted on
  its own as an input file): issue 1425's housekeeping lib cost verify-strih.sh's `-x` closure ~80 MB;
  issue 1588's pin gate keeps `event-jxs-facet.sh` out that way (its own `-x` peak 1.39 -> 0.82 GB).
  0.9.0 does not know the directive (SC1107) and still blows up, so never lint with the distro binary.
- **The set is pinned** by `tests/shellcheck_workflow_gate.rs`. A new heavy entry script gets the
  directive only after a measurement: per-file `-x` peak under the pinned binary, see below.
- **Local full run** (one Bash call per line in a worktree lane, or from a script file):
  ```bash
  . scripts/lib/shellcheck-pin.sh
  sc="$(shellcheck_pin_install "$HOME/.cache/shellcheck-pin")"
  systemd-run --user --scope --collect -p MemoryMax=4G -p MemorySwapMax=0 "$sc" -S warning scripts/*.sh scripts/lib/*.sh
  ```
  `--collect` (issue 1465): without it every scope whose command exited non-zero (a lint finding,
  a kill) stays listed as a `failed` `run-r<id>.scope` in `systemctl --user` forever; dev1 had dozens.
  A killed run (exit 137 / signal 9) means a script's closure grew past the bound. Find it per file:
  `systemd-run --user --scope --collect -p MemoryMax=1500M -p MemorySwapMax=0 "$sc" -x -S warning <file>`
  under `/usr/bin/time -f %M`; the file over 1 GB needs the directive.
  Not every file over 1 GB carries it: the single-camera live tools already read 2.1-3.0 GB under `-x`
  (issue 1577, 7.12.2026: `scripts/lib/cambox-live-target.sh` 2.1 GB alone through its fleet/heartbeat
  closure, `cambox-intercom-deploy.sh` 2.7 GB on origin/dev before that change, 3.0 GB after,
  `cambox-nic-standard-apply.sh` 2.6 GB), so a per-file `-x` check of them needs `MemoryMax=5G`; without
  `-x` each passes in the 3G scope.
- **A comment line that starts with the word `shellcheck`** (`# shellcheck 0.10.0+ knows`,
  `#   shellcheck_pin_install DIR`) is parsed as a directive and fails SC1073 (an error). Reflow the
  comment so the word never starts it.

## A new local in a lib can raise shellcheck warnings in ANOTHER file of the multi-file run (issue 1485)

The CI lint lints every lib together, so variable names are shared across files. A new `local vban=...`
made `STRIH_VBAN_LEG_PROFILE=vban-dante70` read as arithmetic (SC2100: `vban` minus `dante70`), and a new
array `rx=()` clashed with a string `rx` in another lib (SC2178/SC2128). A single-file `shellcheck` run
stays clean. Run the full pinned command (the issue-1395 section) after adding a variable to a lib, and
rename the variable instead of disabling the warning.

## Reading a pinned git dependency's other crates from a test: never `cargo metadata --offline` (issue 1487)

`cargo metadata` resolves every target's packages, so it fails offline on one not in the local cache
(`failed to download cc`). `tests/intercom_pin_1487.rs` takes the commit from Cargo.lock and reads
`<cargo home>/git/checkouts/intercom-*/<first 7 of the commit>/`, which building the crate has created.

## `while read ...; do [ "$k" = x ] && v=...; done < file || return 1` always returns 1 (issue 1485)

A `while` loop's status is the status of the LAST command its body ran. When the last line read does not
match, `[ ... ] && ...` leaves 1, so a `|| return 1` (or `|| continue`) on the loop fires on every file
whose match is not on its last line. The first cut of the (since removed) reserved-cpu grade read `btime` from
`/proc/stat` this way and never saw a pending reboot; only a test with `btime` in the middle of the
fixture caught it. Put the match in a `case` (status 0) inside the body, and keep the `||` for a
redirection that fails.

## A `"RC=1" in out` assertion passes on `RC=127` (issue 1387)

A pytest that echoes a bash function's status (`fn; echo "RC=$?"`) and asserts `"RC=1" in r.stdout`
passes when the function does not exist at all: `command not found` prints `RC=127`, which contains
`RC=1`. A RED commit then shows a "passing" test for code that is not written. Compare the whole last
line: `assert r.stdout.splitlines()[-1:] == ["RC=1"]`.

## Router entry (moved from CLAUDE.md, issue 1552)

- CI/workflow concurrency-cancel risk, sourced-bash-test-harness `set -e` leak → `.claude/rules/ci-testing-gotchas.md` (auto-loads on its `paths:`)
