---
paths:
  - "scripts/launch-obs-genlock.sh"
  - "scripts/obs-guarded-launch.ps1"
  - "tests/launch_obs_genlock.rs"
---

# OBS launch-path contract (.lnk primary, per-box params) — #774/#775

**Box set:** the planner serves the Windows OBS PCs of Poprad, `launch-obs-genlock.sh --box resolume-pp|grading-pp`. A
Linux box is refused by `obs_fleet_refuse_linux_target` (exit 2, its OBS is a user unit), songs-snv because it has no
OBS. The box facts come from `scripts/lib/genlock-fleet-boxes.sh`; the tests drive other shapes through an `OBS_FLEET`
override. What is said of strih's `.lnk` params below is the retired Windows strih's. Its AutoHotkey script, the launch
mode that restarted AutoHotkey from a known path and the self-heal task went with issue 1599 (git history).

Every automated OBS (re)launch on strih/stream goes through the box's **Start-Menu shortcut**
`OBS Studio.lnk`, NOT a bare `obs64.exe` — the shortcut carries the box's per-box params (strih:
`--enable-media-stream --verbose`, needed by the interkom VDO.ninja Browser source; a bare launch
drops them → "Permissions denied" rendered on program output, live incident 2026-07-15). This
contract is now **test-pinned across every path** — do not silently revert it:

- **`scripts/launch-obs-genlock.sh`** (`build_launch_program`): `.lnk` primary
  (`if (Test-Path $lnk) { Start-Process -FilePath $lnk }`), bare `$exe -WorkingDirectory bin\64bit`
  ONLY in the `else` fallback with a LOUD "params will be MISSING" warning — in BOTH the initial
  launch and the #786 redraw. Pinned by `tests/launch_obs_genlock.rs`
  (`program_launches_lnk_as_primary_bare_exe_only_as_fallback_775`,
  `redraw_relaunch_also_prefers_lnk_775`). The older `program_launches_with_bin64_cwd` pins only
  the FALLBACK — it is NOT the primary-path guard.

**`scripts/obs-guarded-launch.ps1` is the exception, and it is CORRECT:** it launches bare
`obs64.exe` with **NO per-box args**. That is fine because it is what STREAM's `OBS Studio.lnk` is
retargeted to (stream does not need `--enable-media-stream`; the script's job is the #786 ASIO
audio-buffering launch gate, not param-carrying). Do NOT "fix" it to add args blind — it is a
latent footgun ONLY if it were ever made **strih's** launcher (it would drop
`--enable-media-stream`). If strih ever needs the guarded launcher, teach it strih's params first.

Standing docs already covering related facts: obs-ops SKILL §144 ("every relaunch MUST go through
`launch-obs-genlock.sh`; do NOT hand-roll a Start-Process"); `.claude/rules/rig-state-inspection.md`
(the per-box `.lnk` TargetPath+Arguments live-resolve, the box-specific `.lnk` locations differ).

## AHK mode `guard` — the owner's watcher: stop if running (recorded), restore what was stopped (issues 1372 + 1627)

`build_launch_program` has two AHK modes, `guard` and `0` (none); another one is refused. `guard` (what `launch-obs-genlock.sh --box resolume-pp`
passes, via `fleet_box_ahk_mode`) emits `ahk_guard_stop_ps` at every obs64-kill site AND after the
plain-launch refusal (it records the running command line first), restores exactly that once after the
launch with `ahk_guard_restore_ps verified` (best-effort before exits 5/6, issue 1627), and replaces the #978 AutoHotkey64 gate with the report-only
`ahk_guard_report_ps` line. The 4th arg TITLE_PROFILE (`fleet_box_obs_profile`, resolume-pp = `cg`) adds the
same-session title check `build <9-char sha> - <label>: <profile>` (label localized, profile case-exact); without it the emitted gate is
byte-identical. Pinned by `tests/launch_obs_genlock.rs` (`*_1372`).

Three gotchas from that slice, for any NEW check added to these emitted programs:
- **The OBS window title is localized.** `Str("TitleBar.Profile")` is `Profil` in sk-SK/cs-CZ, so a
  title check matches `build <sha> - [^:]+: <profile>( - |$)`, never the English literal.
- **`Write-Error` under `$ErrorActionPreference = 'Stop'` throws, so the `exit N` after it never runs:**
  the process exits 1. Every existing fail line (exits 5-8) has this shape, so a caller that branches
  on the specific code is wrong. Use `[Console]::Error.WriteLine(...)` then `exit N` if a code matters.
- **Re-checking that a process is gone after `Stop-Process`:** `Kill` does not wait. `Wait-Process
  -Timeout` first, then count LIVE instances only (`-not HasExited -and Threads.Count -gt 0`). A fixed
  sleep, or counting a 0-thread handle, false-fails (the obs64 zombie class in `win-ssh-vs-mcp.md`).

## The watcher is stopped before EVERY obs64 kill, and comes back once (issue 1272)

Left running, it starts a second obs64 within seconds of the kill, and the session gate finds two (2.9.2026). So the
stop stands before the `--force` kill and before the kill of the redraw loop, and the restore stands once: after the
launch and the audio check, before the session gate. An early failure exit (5, 6) tries the restore first, and only
warns, so that its own code stays the one reported.

**A piece of PowerShell used at a second place makes a `.find()` of its text ambiguous.** Before that, look for every
literal string of it in the tests and check that each still finds the place it means (`ci-testing-gotchas.md`).

## Verifying a launch-obs-genlock.sh change from a worktree-isolated worker: EXECUTE the script, don't just source it

`.claude/rules/ci-testing-gotchas.md`'s "worktree-isolated worker cannot run a sourced-bash-lib
test" section already documents that `bash -c '…source lib…'` is refused inside a worktree.
**What that section does NOT call out: running the script FILE DIRECTLY as an executable — `bash
scripts/launch-obs-genlock.sh --box strih --force` — is NOT refused**, and it has a real CLI `main()` that prints its FULL emitted
plan/program to stdout (they need no rig, no MCP, no network — pure string builders). Capture the
plan to a file and read the `tests/*.rs` anchors against the REAL emitted text (the raw program block
between the plan's own two `# ----...` delimiter lines is exactly what
`run_sourced("build_launch_program ...")` returns); for issue 1272 this showed the bug's exact byte
offsets and caught the `.find()`-anchor-ambiguity gotcha above before it ever reached CI. Also
works to diff an OLD committed version against the new one: `git show <sha>:scripts/foo.sh >
/tmp/old.sh && bash /tmp/old.sh --box strih` runs the historical version standalone (if it sources
a sibling lib via a `HERE`-relative path, recreate that relative layout under `/tmp` first — copy
the lib file(s) to the same relative subpath before running).

## A launched OBS never runs below Normal CPU priority (issue 1367, 17.10.2026)

OBS inherits its launcher's priority class. The win-* MCP server runs as a priority-7 (BelowNormal)
scheduled task, so every relaunch from its Shell (every deploy) left the stream OBS at BelowNormal,
equal to the on-box decode's own BelowNormal: the soak's decode then starved its audio thread for up
to 34 s (`audio-stall #1367 wake_late_max_ms=33970`, `#800 'mbc' ts_lag_ms=30475`). Step (3c) of the
Windows launch program (`Set-CbObsPriorityFloor`) raises Idle/BelowNormal to Normal, keeps
Normal/AboveNormal/High (the resolume cg OBS runs High), prints `PRIORITY OK: ... <before> -> <after>`
and exits 8 when it stays below Normal. Check a running box with
`(Get-Process obs64).PriorityClass`; a logon start (explorer) already gets Normal.

## Router entry (moved from CLAUDE.md, issue 1552)

- OBS launch-path contract (.lnk primary + per-box params test-pinned; obs-guarded-launch.ps1 bare-no-args = correct for stream, #774/#775) → `.claude/rules/obs-launch-paths.md` (auto-loads on its `paths:`)
