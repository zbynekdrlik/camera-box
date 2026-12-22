---
paths:
  - "scripts/deploy-genlock-fleet.sh"
  - "scripts/lib/genlock-markers.sh"
  - "scripts/lib/genlock-stats-abi.sh"
  - "scripts/lib/genlock-fleet-boxes.sh"
  - "scripts/lib/strih-snv-deploy.sh"
  - "scripts/lib/genlock-plugin-deploy.sh"
  - "scripts/lib/obs-clean-close-win.sh"
  - "scripts/lib/mv-reverify-escalate.sh"
---

**Line budget (issue 1372):** `tests/deploy_genlock_fleet.rs` pins `deploy-genlock-fleet.sh` under
1000 lines. The FULL-mode plugin PowerShell blocks (distroav to its ProgramData load path, the paced
obs-vban and, since issue 1425, vlc-video backups + byte-verifies) live in `scripts/lib/genlock-plugin-deploy.sh` as pure printers
(`genlock_plugin_backup_ps` / `genlock_plugin_deploy_ps`); add a new plugin's block there,
never inline in the main script. The stats-ABI blocks live in `scripts/lib/genlock-stats-abi.sh`
for the same reason (issue 1302), and since issue 1426 the box list itself (`fleet_normalize_boxes`,
`fleet_deploy_order`) lives in `scripts/lib/genlock-fleet-boxes.sh` and the per-box Linux apply loop
(`strih_lx_apply_all`) in `scripts/lib/strih-snv-deploy.sh`, and since issue 1505 the Windows
pinned-zip routing in `scripts/lib/genlock-windows-pin.sh`; the script sits at 946 lines (issue 1522).

The full text of this rule is in `.claude/rules-reference/genlock-fleet-deploy.md`, which is not loaded automatically: before you change this area, grep that file for the topic, or take the line number from the index, and read that section there.

## Index of the full text (line number: section)

- 13: Every full deploy records the frontend's stats ABI (issue 1302, design 6028838843, ROZHODNUTÉ 6030159870)
  - 21: There is no FAST deploy any more (issues 1505 + 1522).
    - 31: The ABI is a PAIR: both struct versions.
    - 34: Every full-bundle deploy the planner drives records the frontend's pair
    - 52: imag's pair comes from its anchor build's own obs.h.
    - 63: The marker reader is locale-independent
    - 73: A struct change must bump its version
    - 76: **Tests:** `tests/python/test_genlock_stats_abi_1302.py`: - the reader (the repo's obs.h, a throwaway two-commit repo whose working tree…
- 91: One canonical genlock deploy path across the whole rig (#789 bod 4 + bod 5)
  - 99: The shape (a PLANNER + bounded ssh-executor, same as `launch-obs-genlock.sh`)
  - 115: The strih is strih-snv; the Windows `strih` arm is RETIRED (issue 1317 part 3, M4 cut-over 20.9.2026)
  - 139: The PP Linux boxes take the SAME arm (issue 1426) — dial the fleet NAME, an away box is AWAY
    - 145: Which boxes take the Linux arm:
    - 149: **Order + default:** `fleet_deploy_order` = the setup-strih boxes in fleet row order, then stream-snv, imag, resolume-snv, resolume-pp…
    - 152: The PP Windows boxes (issue 1505):
    - 162: Dial the fleet NAME, never the venue IP.
    - 169: One download + one tree, per-box everything else.
    - 174: The rig-busy guard reads the box's VENUE
    - 182: **Plan == execute routing:** both pick the Linux arm with `fleet_box_runs_setup_strih` first, so a box that later gains a fact file can…
    - 184: **AWAY, never a failure:** a `traveling` box whose identity ssh does not connect (rc 255 = ssh could not connect or resolve, rc 124 = the…
    - 189: Exit 5 stops only that box:
    - 193: The SNV output is byte-identical.
    - 197: **Tests:** `tests/python/test_deploy_genlock_fleet_pp_1426.py` (the golden, the PP plan per box, the order, unknown / undeployable boxes…
    - 202: Live (supervisor, never a worker): roll strih-pp + stream-pp to the anchor build with `scripts/deploy-genlock-fleet.sh --run-id <anchor>…
  - 206: strih-snv EXECUTE arm (issue 1317 part 6) — `scripts/lib/strih-snv-deploy.sh`
    - 216: Two phases — every requested box resolves BEFORE any box changes.
      - 224: **prepare** — the `linux-genlock.yml` run at the anchor SHA; the artifact is REFUSED unless its `GENLOCK_BUILD_SHA.txt` is the canonical…
      - 242: **preflight** — the box's `hostname` must equal the fact file's `STRIH_HOSTNAME` (a dial override that reaches another box would otherwise…
      - 251: **sweep** — `mkdir` + `touch` the stage FIRST (it is then the newest `genlock-stage-*`), then the EXISTING `obs-backup-retention.sh…
      - 257: **stage** — `rsync -a --delete --timeout=120` bundle → `/tmp/genlock-stage-<sha>/bundle/`, tree → `…/repo/` (ONE per-sha dir the next sweep…
      - 271: **stop** — delegated to `/usr/local/bin/strih-obs-stop.sh` (plain mode = `systemctl --user stop`, so the unit `ExecStop` runs and…
      - 275: **setup** — `sudo -k -S … bash <stage>/repo/run-setup.sh`, stdin = the sudo password line then `ghtoken:<token>`.
      - 299: **start + verify** — touch `<stage>/obs-start.marker`, start the unit, then the issue-1399 session apps (`STRIH_SESSION_APP_UNITS`…
      - 317: Every ssh is `sshpass -p … timeout ${STRIH_LX_SSH_TIMEOUT:-180} ssh …` (`timeout` INSIDE sshpass so the password prompt still reaches…
      - 320: Tests: `tests/deploy_genlock_fleet_strih_lx_exec_1317.rs` runs the REAL script with `gh` / `sshpass` / `ssh` / `rsync` / `curl` stubbed on…
  - 330: GOTCHA — setup-strih.sh's own final gate FAILS while the deploy has OBS stopped (issue 1317 part 6)
  - 347: Same-SHA anchor resolution — only imag takes an anchor build now
  - 357: GOTCHA — a Windows deploy that stops AHK MUST restart it (verified) BEFORE handing off to `launch-obs-genlock.sh`
  - 378: imag deploy = the WHOLE bundle, never a hand-picked subset (issue 1026)
  - 388: Marker helper is ONE source of truth (bod 4)
  - 397: GOTCHA — DistroAV loads ONLY from ProgramData; the FULL deploy ships + byte-verifies it there (#1115)
    - 409: ONE DistroAV per OBS (issue 1505, step 6e).
    - 423: **DLL-scoped on purpose.** The `distroav\data\` tree is NOT mirrored: the byte-parity gate hashes only the DLL, and DistroAV data is stable…
    - 428: **The three-layer facet:** deploy writes the ProgramData DLL → `bundle-state-server.py` hashes the distroav FIRST-located copy (=…
    - 432: Runtime ENABLE of the distroav compare is separate (issue 1100 / issue 1082 ENFORCE):
  - 438: imag post-swap restart HANDS OFF to imag-obs.service — never a raw setsid/nohup launch (#789 residual)
    - 447: The unit is a USER unit — reach its bus from the root deploy program via `sudo -u <user> env XDG_RUNTIME_DIR=/run/user/$(id -u <user>)…
    - 454: Order: `systemctl --user stop` → `pkill -9 -x obs` (kill any stray from a prior raw-launch deploy; safe once the unit is stopped) → clear…
    - 460: Verify three things, fail-loud `exit 4` on any miss:
    - 467: The emitted-program assertions live in `tests/deploy_genlock_fleet.rs`…
  - 471: GOTCHA — the STREAM box also needs a keep-alive stop→verified-restart contract (scheduled tasks, not AHK) (#1140)
    - 480: `fleet_box_keepalive_tasks BOX` (a per-box constant next to `fleet_box_has_ahk`) is the SINGLE configurable source of the OBS keep-alive…
    - 483: Root cause precision (do NOT mis-attribute):
    - 488: The emitted program (steps `# (1b)` disable / `# (8b)` verified restore) disables+restores ONLY a task that is PRESENT AND ENABLED (reads…
    - 498: Assertions: `tests/deploy_genlock_fleet.rs` `windows_stream_disables_and_restores_obs_keepalive_tasks_1140` +…
  - 502: GOTCHA — the static-anchor self-collision class ALSO bites `deploy-genlock-fleet.sh`'s own emitted-program tests (#1140)
  - 518: GOTCHA — `cp -a "$SRC/." "$DST/"` into a SYSTEM dir stamps the source dir's perms/owner onto $DST (#1236)
    - 530: The fix (keep `cp -a`, NORMALIZE after + fail-closed ASSERT — never a whole-libdir sweep):
    - 542: `setup-imag.sh` step 12 does NOT share this defect
    - 547: **Test note:** `tests/deploy_genlock_fleet.rs` asserts the EMITTED-program TEXT (`build_imag_deploy_program`), so prove RED→GREEN by…
  - 552: Report-only per-box forced-table AUDIO/yuv audit preflight (#1303 part 4)
  - 581: A dev push CANCELS every in-flight run on ancestor commits — dispatch the genlock builds LAST (16.9.2026)
  - 587: The Windows deploy closes OBS CLEANLY so runtime WS writes persist (issue 1367)
    - 589: **The persistence finding.** A setting written over obs-websocket (`SetInputSettings`, `SetInputAudioSyncOffset`: the #856 A/V apply, the…
    - 598: What the deploy program does now
      - 601: **(0a)**, before ANY change on the box (before the power plan, the AutoHotkey64 stop, the keep-alive disable): defines the on-box…
      - 610: **(1c)**, only on a box with keep-alive tasks (stream): `Invoke-CcRefusalRestore`, which re-enables the tasks step (1b) disabled.
      - 612: **(2)**: re-read right before the close (a stream that started since (0a) = exit 12, after the (1c) hook).
      - 624: **(2b)**, REPORT-ONLY, after the stop: from the active collection (`user.ini` `SceneCollectionFile=`, OBS 32 stores it WITH `.json`; else…
    - 630: **Limits, stated:**
    - 659: **Tests** (`tests/python/test_deploy_clean_close_win_1367.py`, CI's `pytest tests/python`): the emitted program for stream + resolume, FULL…
    - 674: A throwing property getter reads as `$null` in PowerShell (non-strict), it does not abort.
    - 680: PowerShell trap the run caught:
    - 684: Live read-only check of the fragment
  - 690: Lookups in the emitted remote programs must fail through a NAMED line (issue 1367)
  - 699: `Write-Error …; exit N` never exits N in the Windows deploy program (issue 1357)
  - 708: The stage rsync is bandwidth-capped (21.11.2026)
  - 715: Router entry (moved from CLAUDE.md, issue 1552)

<!-- rules-split 5652190c ab025274 fd3b5c65 7a0666c8 9ce6bc9e 91968695 b8e66ed6 d26693dd a1423267 d0cb3f08 5ef896be d64135b5 a5fbca57 7313273c 623b6449 7f3b9e91 f11be802 0104014f 654b938e 49787620 44045abb 89928c4e 581ffa6d ff9b7026 5a77a751 -->

## Newest sections, in full

# One canonical genlock deploy path across the whole rig (#789 bod 4 + bod 5)

## The Windows deploy closes OBS CLEANLY so runtime WS writes persist (issue 1367)

**What the deploy program does now** (one shared lib, `scripts/lib/obs-clean-close-win.sh`, the same
bytes for stream and resolume; design comment 6014590298):

[… the earlier parts of this section are in the reference file]

- **(2b)**, REPORT-ONLY, after the stop: from the active collection (`user.ini`
  `SceneCollectionFile=`, OBS 32 stores it WITH `.json`; else `global.ini`) every `ndi_source`'s saved
  `genlock_latency_ms_src` (absent = the build default) and every source with `mixers != 0` (libobs
  saves 0 for a source without audio) with its saved `sync` in ms. Any failure is one `read-back
  UNREAD` line, never an exit.

**Limits, stated:**

- The close needs the INTERACTIVE session. The win-* MCP Shell is session 1 (read live on stream and
  resolume), so WM_CLOSE reaches the window; a program run over plain ssh (session 0) gets the named
  force line. 6.10.2026 a MANUAL WM_CLOSE of stream OBS in the interactive session exited in 6.6 s;
  this program's own close first runs live at the next deploy (its OK / timeout lines are the proof).
- A stream it cannot READ is not protected: with :4455 down (e.g. the 18.9 regenerated config with
  `server_enabled false`) a streaming OBS asks to confirm the exit, the 45 s bound runs out and the
  named force kills it under the stream, the same as before this change.
- The MCP Shell timeout for the program is now >= 360 s (the plan says so): the close may wait 30 s
  for a recording and 45 s for OBS on top of the copy.
- OBS asks to confirm the exit when `ConfirmOnExit` is set and an output is still active (replay
  buffer, virtual camera, a recording that would not stop). Nobody answers it, so the 45 s bound runs
  out and the named force follows, and the runtime writes are lost THAT time. After a deploy whose log
  shows a `-- forcing` line, read the live pin + `mbc` offset over WS and re-apply
  `~/.camera-box/av-sync-last.json`'s `applied_latency_ms` / `audio_offset_ms` (read back) before
  the next E2E, as before. A `clean close OK` deploy needs no re-apply: compare the (2b) lines with
  the values read before the deploy.
- **`scripts/lib/mv-reverify-escalate.sh` stays a force-kill.** It restarts strih OBS headless over
  ssh (session 0 cannot post WM_CLOSE to a session-1 window, issue 958) and this OBS build has no
  `ExitOBS` request, so that escalation still loses unsaved runtime writes. Since issue 1317 it acts
  only on a Windows strih. strih-snv restarts through its systemd unit, and a SIGTERM on Linux runs
  `OBSApp::processSigTerm` -> `saveAll()` before `quit()` (`vendor/obs-studio/frontend/OBSApp.cpp`),
  so the Linux boxes keep their runtime writes on a unit stop or restart.
- Other obs64 force-kills that still skip the save: `scripts/launch-obs-genlock.sh --force` on a
  RUNNING OBS (its stop before the relaunch) and `scripts/obs-guarded-launch.ps1`. In the deploy flow
  OBS is already down at the STEP-2 relaunch, so nothing is lost there; a standalone `--force`
  relaunch still needs the save-trigger checklist in `rig-state-inspection.md` (issue 1333).

**Tests** (`tests/python/test_deploy_clean_close_win_1367.py`, CI's `pytest tests/python`): the
emitted program for stream + resolume, FULL only since issue 1522 (order, the 45 s bound, the force only in the
named branch, the (1c) hook on stream only, the read-back, one shared fragment), a pwsh parse of
every program, a token scan banning the syntax pwsh 7 accepts and Windows PowerShell 5.1 rejects
(`&&` `||` `??` `?.` the ternary), and the fragment RUN in pwsh against a stdlib fake obs-websocket
(`tests/python/obs_ws_fake_1367.py`) and a fake `obs64` (a copy of `sleep`). pwsh on Linux has no
OBS window, so the runs shadow `Get-Process` with a function (the stub-function pattern of
`tests/pwsh/run_dantesync_tray_swap_1372.sh`) that returns only the test's OWN fake with a scripted
`MainWindowTitle` + `CloseMainWindow`: a clean exit (SIGTERM, never a SIGKILL, done well under the
bound), a hang (bound shortened by the test, then the named force), no window, a projector in front,
a refused close, a stream that starts between the (0a) and (2) reads (the REAL (1c) hook runs over a
`schtasks` stand-in on PATH), and what a Windows box can list next to OBS: its own pid still listed
after the exit, a 0-thread obs64 sibling, a `HasExited` that throws. 21 mutants of the lib and the
planner are killed (the commit messages list them).

**A throwing property getter reads as `$null` in PowerShell (non-strict), it does not abort.** An
access-denied `HasExited` therefore counts the process as live and nothing ends the program, even
under `$ErrorActionPreference = 'Stop'` (read on the stream box under Windows PowerShell 5.1 and in
pwsh 7, 6.10.2026). The live filter keeps the repo's `-not $_.HasExited -and $_.Threads.Count -gt
0` idiom; the thread count from the process snapshot still rules out a dead handle.

**PowerShell trap the run caught:** an awaited void Task's `.GetAwaiter().GetResult()` returns a
`VoidTaskResult` object in PowerShell. Unassigned, it lands in the function's output, so a function
that returned the socket returned an array. Assign every such call to `$null`.

**Live read-only check of the fragment** (no close, no kill): build a `.ps1` from the (0a) and (2b)
blocks only, write it with the win-* MCP FileWrite to the box's `%TEMP%`, run it with `powershell
-NoProfile -ExecutionPolicy Bypass -File`, then delete it. 6.10.2026 it read `streaming=False
recording=False` and printed the saved pins and sync on both stream and resolume (Windows PowerShell
5.1.26100).

## Lookups in the emitted remote programs must fail through a NAMED line (issue 1367)

The on-box imag program runs `set -euo pipefail`, so a failing `$(id -u "$U")` or
`$(getent passwd "$U" | cut -d: -f6)` exits SILENTLY before any guard after it. Swallow the rc and
guard with a named FAIL on the same line: `X="\$(… || true)"; [ -n "\$X" ] || { echo "#789 IMAG
FAIL: …" >&2; exit 4; }` (`\$` inside the unquoted `EOS` heredoc). Resolve the desktop user and home
ONCE (step 5a) and reuse them — never a hardcoded `/home/<user>`. The script has a < 1000-line
test budget (it sits at 999), so a new step must trim elsewhere.

## `Write-Error …; exit N` never exits N in the Windows deploy program (issue 1357)

`build_windows_deploy_program` starts with `$ErrorActionPreference = 'Stop'`. Under Stop,
`Write-Error` throws a terminating error, so the `exit N` after it never runs and the program ends
with PowerShell's generic failure code, not N. It still fails loud and early, so the existing
`exit 2/4/9/10` lines are safe, but a caller or test that keys on the NUMBER sees the wrong one.
A new step that needs its own exit code prints the failure with `Write-Host "..." -ForegroundColor
Red` and then `exit N` (the issue-1357 power-plan step 0b, `scripts/lib/obs-box-baseline-win.sh`).

## The stage rsync is bandwidth-capped (21.11.2026)

Staging the ~2 GB bundle at full speed made strih-pp's four JPEG XS camera inputs lose slices for the
whole transfer (01:39-01:52, 0 before and after): the rsync competed with the cameras on the box's rig
NIC. `_strih_lx_rsync` passes `--bwlimit=${STRIH_LX_RSYNC_BWLIMIT:-12500}` (KiB/s, ~100 Mbit/s, a
bundle in ~3 min); the plan printer shows the same flag. A deploy must never cost a live picture.

## Router entry (moved from CLAUDE.md, issue 1552)

- One canonical genlock deploy path across the whole rig from ONE anchor CI run id (`scripts/deploy-genlock-fleet.sh` planner: same-SHA cross-workflow resolution; Windows EMIT-only via win-* MCP, imag ssh; the strih-snv EXECUTE arm `scripts/lib/strih-snv-deploy.sh` (sweep stale stages via obs-backup-retention --local-sweep keeping the deploying one, stage BEFORE the graceful stop, `setup-strih.sh --box strih-snv` detached with the GH token on stdin only and never an OBS start over a running installer, fail-closed read-back of marker + installed libobs bytes + render tick + a MainPID/NRestarts held for a settle time + :8899; prepare/apply split so every box resolves before strih-snv changes, Windows programs printed after the verified strih; plan == execute builders; issue 1317 part 6); the AHK stop→restart-verified-BEFORE-launch contract (managed mode only — superseded for resolume by the issue-1372 guard mode, which stops AHK only when it runs and, since issue 1627, records it and starts it again after the launch); imag ships the WHOLE bundle per issue 1026; the shared `genlock_write_markers` marker helper + print-only retention, #789; issue 1367: the Windows deploy refuses a live stream it can read over obs-websocket before any change, then closes OBS CLEANLY (StopRecord + CloseMainWindow, 45 s, force only as the named fallback, `scripts/lib/obs-clean-close-win.sh`) so runtime WS writes persist; the mv-reverify escalation stays a force-kill; issue 1302: every full deploy records the frontend's two genlock stats struct versions in `GENLOCK_STATS_ABI.txt` (the stats version, then `output_stats=<N>`), from the pinned release's manifest (imag: its build's own obs.h), `scripts/lib/genlock-stats-abi.sh`; issue 1522 removed the unreachable Windows `--fast` program and its step-(0f) gate; issue 1426: strih-pp + stream-pp take the same Linux arm with their own box name, dialled by their fleet NAME never the venue STRIH_IP, a traveling box that does not answer is AWAY and skipped, an acceptance failure stops only that box) → `.claude/rules/genlock-fleet-deploy.md` (auto-loads on its `paths:`)
