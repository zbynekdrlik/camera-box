#!/usr/bin/env bash
# launch-obs-genlock.sh — deterministic OBS (re)launch wrapper for the genlock boxes (#128/#257).
#
# #257 HARD-LOCKED the genlock build: the wall-clock render tick + ts-align are ALWAYS ON and the
# genlock latency is a BUILD CONST (3 ms, floor 3) — there is NO OBS_GENLOCK_* env any more, and the
# measurement burn is a per-source `genlock_burn` bool toggled over OBS WebSocket (NO relaunch, see
# scripts/obs_burn_filter.py + rig-mode.sh). So this wrapper no longer carries or verifies ANY env;
# the old #128 stale-env trap is structurally gone (there is no genlock env to lose). Its whole job
# is now: (force-kill →) clear crash sentinels → Start-Process obs64 cwd=bin\64bit → VERIFY the OBS
# log shows the genlock render tick ENABLED (the build-default proof) AND DistroAV loaded, failing
# LOUD otherwise (never a silent stock-OBS / wrong-build / broken-locale launch).
#
# #1057 VERIFY-AT-START: the emitted PLAN also directs a MANDATORY dev1-side post-launch burn
# sweep-off (scripts/obs_burn_filter.py sweep-off --host <box_ip>) — a saved genlock_burn=true
# reloads at OBS start and renders the QR burn onto the LIVE program, and the box has no on-box WS
# client to clear it, so it is forced OFF + loud-reported from dev1 (session-agnostic WS op, per
# win-ssh-vs-mcp) the moment the launch verifies. The emitted PowerShell PROGRAM still never touches
# the burn (no python/WS on the box); the sweep is a dev1-side PLAN step, not an on-box one.
#
# HOW THE PIECES FIT (same model as scripts/recording-verdict-on-stream.sh — historically "scp/ssh
# to Windows is DENIED on this rig, so the agent drives the win-* MCP"; #701 proved plain
# OpenSSH+password scp/ssh actually WORKS against the Windows OBS boxes (stream)
# specifically with the targets.md creds, but this script stays a planner because launching a GUI
# app and reading its on-screen log state is exactly what the win-* MCP is FOR, not a workaround):
# this script is the PURE, testable PLANNER.
# Given the box + obs install dir, it PRINTS the exact PowerShell program to paste into the box's
# `win-stream-snv` / `win-resolume` MCP `Shell`. It runs NO PowerShell itself and needs no Windows
# access — the Rust unit tests (tests/launch_obs_genlock.rs) source it and assert the emitted program
# is well-formed (clears sentinels, cwd=bin\64bit, log-verifies render tick ENABLED + DistroAV, fails
# loud, carries NO OBS_GENLOCK_*/OBS_BURN_* env). The emitted program is idempotent + self-verifying.
#
# Usage (planner mode — prints the PowerShell launch+verify program + the MCP plan):
#   scripts/launch-obs-genlock.sh --box stream           # uses the stream defaults
#   scripts/launch-obs-genlock.sh --box resolume         # RESOLUME-SNV cg OBS (win-resolume, AHK v2 safe-loop) -- issue 1295
#   scripts/launch-obs-genlock.sh --box stream --force   # force-kill a wedged obs64 first (obs-ops recovery)
#   scripts/launch-obs-genlock.sh --box stream \
#       --obs-dir 'C:\Program Files\obs-studio'          # override the OBS install dir
# The Windows STRIH PC is RETIRED (M4 cut-over 20.9.2026, issue 1317): the strih is strih-snv, a Linux
# box launched by its strih-obs.service systemd user unit -- this Windows planner refuses it by name.
# The per-box MCP/address/AHK facts come from the ONE shared table scripts/lib/genlock-fleet-boxes.sh.
#
# Exit codes: 0 = plan printed, 2 = usage error. (The on-box PowerShell program's own exit code —
# 0 healthy genlock / non-zero fail-loud — is reported by the MCP Shell when the agent runs it.)
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=scripts/lib/ahk-watchdog.sh
# Sourcing (not executing) ahk-watchdog.sh: it defines pure functions only, no top-level statements.
. "$HERE/lib/ahk-watchdog.sh"
# shellcheck source=scripts/lib/genlock-fleet-boxes.sh
# issue 1317 part 3: the per-box MCP / address / AHK-identity table shared with deploy-genlock-fleet.sh.
. "$HERE/lib/genlock-fleet-boxes.sh"

# --- PURE functions (no network, no MCP, no Windows — unit-tested by sourcing this script) --------

# build_title_identity_ps PROFILE -> the PowerShell title identity check (issue 1372), embedded by
# build_launch_program in the same-session branch of its #978 gate ($obsDir + $sessProc in scope).
# The vendored frontend titles the window `... build <short sha> - <Profile label>: <profile> -
# <Scenes label>: ...`, the short sha being the first 9 lowercased chars of GENLOCK_BUILD_SHA.txt
# at the install root (NewlevelBuildSha.hpp). The label word is LOCALIZED (en "Profile", sk/cs
# "Profil"), so the match takes any label word before the colon. PROFILE rides a single-quoted
# PowerShell literal (quote doubled), never a double-quoted string. Fails loud with exit 8.
build_title_identity_ps() {
  local profile_ps="${1//\'/\'\'}"
  cat <<PSTITLE
  # (3c-title) issue 1372: the window title must carry the deployed build + the expected profile.
  \$shaFile = Join-Path \$obsDir 'GENLOCK_BUILD_SHA.txt'
  if (-not (Test-Path -LiteralPath \$shaFile)) {
    Write-Error "#1372 FAIL: \$shaFile is missing -- cannot prove which build obs64 runs."
    exit 8
  }
  \$shaTok = @(([string](Get-Content -LiteralPath \$shaFile -Raw)).Trim() -split '\\s+')[0]
  \$shaShort = \$shaTok.ToLower().Substring(0, [Math]::Min(9, \$shaTok.Length))
  \$wantProfile = '${profile_ps}'
  \$wantTitle = 'build ' + \$shaShort + ' - <profile label>: ' + \$wantProfile
  \$titleRe = 'build ' + [regex]::Escape(\$shaShort) + ' - [^:]+: ' + [regex]::Escape(\$wantProfile) + '( - |\$)'
  if (-not ([string]\$sessProc.MainWindowTitle -cmatch \$titleRe)) {
    Write-Error "#1372 FAIL: obs64 title '\$(\$sessProc.MainWindowTitle)' does not carry '\$wantTitle' -- wrong build or wrong profile."
    exit 8
  }
  Write-Host "TITLE OK: '\$wantTitle' is in the obs64 window title '\$(\$sessProc.MainWindowTitle)'."
PSTITLE
}

# build_launch_program OBS_DIR FORCE [HAS_AHK] -> the full PowerShell program that (re)launches OBS
# env-free and then log-verifies + fails-loud. OBS_DIR is the OBS install root (its bin\64bit is the
# mandatory cwd). FORCE="1" inserts a documented force-kill of a wedged obs64 first (obs-ops recovery
# — this is a DEV rig, "kludne ho killni"); FORCE="0" aborts if obs64 is already running (relaunch
# deliberately, never double-launch). HAS_AHK="1" emits the #786 AHK stop-first/restart-last bracket
# around the redraw loop (resolume runs NL_STARTUP.ahk, issue 1295); the DEFAULT "0" (issue 1317
# part 4 -- the retired Windows strih was the only other AHK box) is a box with NO AutoHotkey64
# auto-respawn watcher (stream), so its program never carries a real AutoHotkey64 command (the #411
# self-heal stream guard pins this). HAS_AHK="guard" (issue 1372, owner ruling "ale ahk nespustaj" --
# what the CLI now passes for resolume) is a box whose OWNER runs the watcher: the program stops
# AutoHotkey64 only if it is running (before every obs64 kill), NEVER starts or restarts it, and the
# AutoHotkey64 count is report-only (scripts/lib/ahk-watchdog.sh ahk_guard_*_ps). AHK_SCRIPT ($4,
# REQUIRED when HAS_AHK=1 -- no default, a missing path fails closed with rc 2) / AHK_PREFER ($5,
# 'exe' default | 'lnk') are the PER-BOX relaunch identity (issue 1295) passed to
# scripts/lib/ahk-watchdog.sh; a guard box needs neither. TITLE_PROFILE ($6, optional, issue 1372)
# adds a title identity check: the obs64 window title must carry `build <9-char short sha of
# GENLOCK_BUILD_SHA.txt> - <label>: <profile>` (label localized; resolume: `cg`); empty = no check. Pure string builder
# so a unit test can assert the program is well-formed without a Windows host. Heredoc body is a
# literal PowerShell here-string — bash-level interpolation is ONLY $OBS_DIR / the FORCE branch /
# the AHK bracket; everything else (PowerShell $vars) is literal.
build_launch_program() {
  # issue 1295: $4 AHK_SCRIPT / $5 AHK_PREFER = the PER-BOX AHK relaunch identity passed to the
  # shared scripts/lib/ahk-watchdog.sh primitive. issue 1317 part 4: the RETIRED Windows strih's
  # defaults (has_ahk=1 + D:\_APPS) are gone -- a bare call is a NO-AHK box (has_ahk=0), and has_ahk=1
  # with no AHK_SCRIPT fails closed (the primitive refuses, rc 2). Every box-facing caller (this
  # script's main, obs-self-heal-install.sh) passes the box's own identity from
  # scripts/lib/genlock-fleet-boxes.sh -- resolume its v2 .ahk path + 'lnk', a no-AHK box nothing.
  local obs_dir="$1" force="$2" has_ahk="${3:-0}" ahk_script="${4:-}" ahk_prefer="${5:-exe}"
  local title_profile="${6:-}"

  # #786/#411 — the AHK bracket is emitted ONLY for a box that actually runs the AHK watcher.
  local ahk_decl ahk_stop_ps ahk_restart_ps ahk_best_effort_restart_ps
  if [ "$has_ahk" = "guard" ]; then
    # issue 1372 + issue 1627: the owner's watcher -- stop-if-running (recorded) at every obs64-kill
    # site; what was stopped is started again once after the launch (verified) and best-effort before
    # an early failure exit; a watcher that was off is never started.
    ahk_decl='# (AutoHotkey64 GUARD box, issues 1372 + 1627: a running watcher is recorded + stopped, started again after the launch)'
    ahk_stop_ps="$(ahk_guard_stop_ps)"
    ahk_restart_ps="$(ahk_guard_restore_ps verified)"
    ahk_best_effort_restart_ps="# #1627: best-effort start of a stopped watcher before failing loud"$'\n'"$(ahk_guard_restore_ps best-effort)"
  elif [ "$has_ahk" = "1" ]; then
    ahk_decl='$ahkStopped = $false'
    ahk_stop_ps=$(cat <<'PSAHK'
  # Stop AHK BEFORE killing obs64 (AHK boxes only; no-op elsewhere): NL_STARTUP.ahk respawns obs64 via
  # the BARE exe within seconds of the window vanishing, which would drop the shortcut params
  # (--enable-media-stream --verbose -> interkom "Permissions denied") AND race a double-launch.
  # Same stop-first/restart-last structure as the #411 self-heal. This snippet is embedded at every
  # obs64-kill site in the program (the --force kill_block AND the #786 redraw loop) — idempotent
  # (a no-op once AHK is already stopped), restarted exactly ONCE at the single shared point after
  # the whole launch+audio-verify sequence (issue 1272).
  if (Get-Process AutoHotkey64 -ErrorAction SilentlyContinue) {
    Stop-Process -Name AutoHotkey64 -Force -ErrorAction SilentlyContinue
    $ahkStopped = $true
  }
PSAHK
)
    local ahk_relaunch_ps
    ahk_relaunch_ps="$(ahk_resolve_and_relaunch_ps "$ahk_script" "$ahk_prefer")" || return 2
    # #867: the restart must be VERIFIED (Get-Process AutoHotkey64), never just "shortcut file
    # exists -> assume success" — a resolved-but-failed relaunch here means the redraw loop leaves
    # strih with NO respawn watcher, so this is fail-loud (Write-Error + a distinct exit), matching
    # how this script already fails loud on its other post-launch checks (obs64 didn't start, the
    # #786 audio buffering gate).
    ahk_restart_ps=$(cat <<PSAHK
if (\$ahkStopped) {
${ahk_relaunch_ps}
  if (\$ahkRelaunchVerified) {
    Write-Host "#786: AHK watchdog restarted via \$ahkRelaunchTarget."
  } else {
    Write-Error "#867 FAIL: AutoHotkey64 did not come back after relaunch (target=\$ahkRelaunchTarget) -- this box has NO respawn watcher; investigate before trusting this box."
    exit 9
  }
}
PSAHK
)
    # issue 1272 (review finding): the single shared restart point above sits AFTER the whole
    # launch+audio-verify sequence, so an EARLY failure exit that fires before it is reached
    # (exe not found, obs64 never starts on the initial launch) would otherwise leave AHK
    # permanently stopped -- a genuine regression this fix's own --force AHK-stop introduces at
    # those two sites (they never touched AHK at all before this fix). A best-effort, NON-fail-loud
    # attempt (no verify/log/exit -- the primary exit code 5/6 must stay the reported failure) is
    # inserted right before each of those two exits. Deliberately reuses ONLY the resolve+relaunch
    # primitive (ahk_resolve_and_relaunch_ps), never ahk_restart_ps's own log lines, so the
    # "AHK watchdog restarted via ..." text -- and its exactly-once invariant -- stays scoped to the
    # single success-path restart point.
    ahk_best_effort_restart_ps=$(cat <<PSAHK
if (\$ahkStopped) {
${ahk_relaunch_ps}
  Write-Warning "issue 1272: best-effort AHK restart before failing loud (verified=\$ahkRelaunchVerified, target=\$ahkRelaunchTarget)."
}
PSAHK
)
  else
    ahk_decl='# (no AutoHotkey64 watcher on this box -- the #786 AHK stop/restart bracket is a no-op)'
    ahk_stop_ps='  # AutoHotkey64: no-op (this box has no AHK auto-respawn watcher -- nothing to stop)'
    ahk_restart_ps='# AutoHotkey64 restart: no-op (no AHK watcher on this box)'
    ahk_best_effort_restart_ps='# AutoHotkey64 best-effort restart: no-op (no AHK watcher on this box)'
  fi
  # #978/#958 -- the SESSION-VISIBILITY GATE fragments. An obs64 launched via ssh+Invoke-CimMethod
  # lands in Windows SessionId=0 (invisible on the console) yet passes every OTHER check in this
  # program (log render tick, audio buffering) -- issue 958's real incident sat like this for
  # ~3.5h. has_ahk=1 (strih/resolume) also gates AutoHotkey64's session (a session-0 AHK re-spawns
  # obs64 into session 0 forever); has_ahk=0 (stream, no AHK watcher) gets a documented no-op.
  #
  # Deliberately does NOT call scripts/lib/obs-session-visibility.sh's obs_session_visibility_*
  # functions (#977/#979's shared detector) -- that lib's shape (Write-Output field lines, parsed
  # back over ssh via bash-side sed) is built for the "ssh a probe, parse the reply" flow #977/#979
  # use; THIS gate runs inline, already inside the SAME open PowerShell session pasted into the
  # win-* MCP Shell, with no ssh round-trip at all. The two express the IDENTICAL criteria (obs64
  # count==1, SessionId==the derived active console session, MainWindowTitle required only when
  # this program's own session matches obs64's; AHK count==1, SessionId==the same derived active
  # session) independently by necessity of the different execution model -- if the criteria ever
  # change, update BOTH.
  local ahk_session_ps
  if [ "$has_ahk" = "1" ]; then
    ahk_session_ps=$(cat <<'PSAHKSESS'
$ahkSessProcs = @(Get-Process AutoHotkey64 -ErrorAction SilentlyContinue)
if ($ahkSessProcs.Count -ne 1) {
  Write-Error "#978 FAIL: expected exactly 1 AutoHotkey64 process on this box, found $($ahkSessProcs.Count) -- the respawn watcher is missing/duplicated (issue 958)."
  exit 8
}
if ($ahkSessProcs[0].SessionId -ne $activeSession) {
  Write-Error "#978 FAIL: AutoHotkey64 PID $($ahkSessProcs[0].Id) is in SessionId=$($ahkSessProcs[0].SessionId) (must be $activeSession, the active interactive session) -- a session-0 AHK re-spawns obs64 into session 0 forever (issue 958)."
  exit 8
}
Write-Host "SESSION OK: AutoHotkey64 PID $($ahkSessProcs[0].Id) SessionId=$activeSession"
PSAHKSESS
)
  elif [ "$has_ahk" = "guard" ]; then
    # issue 1372: the #978 AutoHotkey64 count is REPORT-ONLY on a guard box -- logged, never a failure
    # (0 is the owner's normal state now; this program stopped any running watcher itself).
    ahk_session_ps="$(ahk_guard_report_ps)"
  else
    ahk_session_ps='# AutoHotkey64 session check: no-op (this box has no AHK auto-respawn watcher)'
  fi
  # issue 1372 -- the TITLE identity check, only with a TITLE_PROFILE (build_title_identity_ps). It
  # runs in the same-session branch of the gate below, where the title is readable, and starts with
  # its own newline, so a box without a profile emits the gate byte-for-byte as before.
  local title_identity_ps=""
  if [ -n "$title_profile" ]; then
    title_identity_ps=$'\n'"$(build_title_identity_ps "$title_profile")"
  fi
  # The two comment blocks around the AHK flag + the single restart point describe the managed
  # bracket; a guard box (issue 1372) gets its own wording so its program never reads as managed.
  local ahk_decl_note ahk_restart_note
  if [ "$has_ahk" = "guard" ]; then
    ahk_decl_note='# issues 1372 + 1627: a guard box keeps its record on the box (not a $ahkStopped flag), so a deploy stop is restored here too.'
    ahk_restart_note='# issue 1627: start again the AutoHotkey64 watcher a guard stop recorded (never one that was off).'
  else
    ahk_decl_note=$(cat <<'NOTE'
# issue 1272: $ahkStopped is declared ONCE, here -- so both the --force kill below (kill_block,
# wired in via the has_ahk check above) and the #786 redraw loop further down share the SAME flag
# across the whole program. Never re-declare it later (a second "= $false" would silently wipe out
# the --force branch's own stop before the single restart point below runs).
NOTE
)
    ahk_restart_note=$(cat <<'NOTE'
# issue 1272: restart AHK exactly ONCE here -- after the launch + #786 audio-verify sequence has
# fully settled (whichever branch above ran: the guarded-launcher verify-only wait, or this
# wrapper's own redraw loop) -- and BEFORE the (3c) session-visibility gate below, which itself
# asserts AHK's own SessionId and would otherwise find it missing.
NOTE
)
  fi
  local bin64="${obs_dir}\\bin\\64bit"
  local exe="${bin64}\\obs64.exe"
  # Escape for the PowerShell SINGLE-quoted strings below: a literal ' is doubled to '' (the
  # PowerShell single-quote escape), so an OBS dir containing a quote can't break out of the
  # '...' string. The default 'C:\Program Files\obs-studio' has none; this hardens an override.
  local obs_dir_ps="${obs_dir//\'/\'\'}"
  local bin64_ps="${bin64//\'/\'\'}"
  local exe_ps="${exe//\'/\'\'}"

  # The kill branch (only when --force) — documented obs-ops recovery for a wedged OBS.
  local kill_block=""
  if [ "$force" = "1" ]; then
    local kill_body
    kill_body=$(cat <<'PSKILL'
# --force: documented obs-ops recovery -- force-kill a wedged obs64 before relaunch (DEV rig).
Get-Process obs64 -ErrorAction SilentlyContinue | ForEach-Object { Stop-Process -Id $_.Id -Force }
Start-Sleep -Seconds 2
PSKILL
)
    if [ "$has_ahk" = "1" ] || [ "$has_ahk" = "guard" ]; then
      # issue 1272: stop AHK BEFORE killing obs64 (an AHK box; a guard box too, issue 1372). scripts/deploy-genlock-fleet.sh's
      # own step 8 already restarted+verified AHK before this planner even runs, and NL_STARTUP.ahk
      # respawns a BARE obs64 within seconds of the kill if left running -- racing this wrapper's
      # own .lnk relaunch into a duplicate obs64 that fails the session-visibility gate's "expected
      # exactly 1 obs64 process" check (the live 2026-09-02 incident this fixes). AHK is restarted
      # exactly once, later, after the whole launch+audio-verify sequence -- see the single
      # ${ahk_restart_ps} emission point below (never here, and never per-kill).
      kill_block="${ahk_stop_ps}
${kill_body}"
    else
      kill_block="${kill_body}"
    fi
  else
    kill_block=$(cat <<'PSNOKILL'
# No --force: refuse to double-launch a running obs64 (relaunch deliberately; use --force for a wedged one).
# #1295: count only LIVE obs64 here too -- a stale/exited Get-Process handle (HasExited / 0 threads)
# must not falsely report "already running" and refuse a legitimate launch (same zombie-blind class
# as the #978 gate + the wait-picks below).
if (Get-Process obs64 -ErrorAction SilentlyContinue | Where-Object { -not $_.HasExited -and $_.Threads.Count -gt 0 }) {
  Write-Error "obs64 already running -- relaunch deliberately (--force to recover a wedged one)."; exit 3
}
PSNOKILL
)
    # issue 1372: on a guard box a running owner watcher is stopped before the launch here too (after
    # the refusal, so a refused run never touches it) -- it would otherwise race a second obs64.
    if [ "$has_ahk" = "guard" ]; then
      kill_block="${kill_block}
${ahk_stop_ps}"
    fi
  fi

  cat <<PS
# ===== #257 deterministic genlock OBS (re)launch + verify (paste into the box's win-* MCP Shell) =====
# The genlock build is HARD-LOCKED: render tick + ts-align ALWAYS ON, latency = 3 ms build const, NO
# OBS_GENLOCK_*/OBS_BURN_* env. The measurement burn is a per-source genlock_burn bool over WebSocket
# (scripts/obs_burn_filter.py), toggled WITHOUT a relaunch -- this wrapper never touches it.
\$ErrorActionPreference = 'Stop'

${ahk_decl_note}
${ahk_decl}

${kill_block}

# (1) Clear stale crash sentinels so OBS does not pop the "Crash Detected" modal and hang headless.
Remove-Item "\$env:APPDATA\\obs-studio\\.sentinel\\*" -Force -ErrorAction SilentlyContinue

# (2) Launch OBS via the box's OWN Start-Menu SHORTCUT ("OBS Studio.lnk") -- the STANDARD launch
#     path, so the box's own shortcut parameters are always honored (user directive 2026-07-15:
#     "obs sa ma spustat standartne cez zastupcu", the params are PER-BOX -- e.g. strih's shortcut
#     carries --enable-media-stream --verbose, which the interkom VDO.ninja Browser source needs
#     for camera/mic access; a bare exe launch dropped them and rendered a "Permissions denied"
#     box on program output, user-caught live). Fallback to the bare exe ONLY if the shortcut is
#     genuinely absent (fail-open recovery beats no OBS at all -- the verify below still gates).
#     NB on a MANAGED AHK box its NL_STARTUP.ahk auto-respawns obs64 from this same dir (a guard box has it stopped),
#     but it won't double-launch once one is running, so this Start-Process wins; the log verify
#     below fails loud on a non-genlock build regardless. See obs-ops skill.
\$obsDir = '${obs_dir_ps}'
\$exe    = '${exe_ps}'
\$lnk    = "\$env:ProgramData\\Microsoft\\Windows\\Start Menu\\Programs\\OBS Studio.lnk"
if (-not (Test-Path \$exe)) {
${ahk_best_effort_restart_ps}
  Write-Error "obs64 not found at \$exe"; exit 5
}
if (Test-Path \$lnk) {
  Start-Process -FilePath \$lnk
} else {
  Write-Warning "OBS Studio.lnk shortcut not found -- falling back to a bare exe launch (box-specific shortcut params will be MISSING; fix the shortcut)."
  Start-Process -FilePath \$exe -WorkingDirectory '${bin64_ps}'
}

# (3) Wait for obs64 to come up and write its log (genlock lines are emitted at launch).
\$proc = \$null
for (\$i = 0; \$i -lt 30; \$i++) {
  Start-Sleep -Seconds 1
  \$proc = Get-Process obs64 -ErrorAction SilentlyContinue | Where-Object { -not \$_.HasExited -and \$_.Threads.Count -gt 0 } | Select-Object -First 1
  if (\$proc -and \$proc.WorkingSet64 -gt 100MB) { break }
}
if (-not \$proc) {
${ahk_best_effort_restart_ps}
  Write-Error "obs64 did not start"; exit 6
}
Start-Sleep -Seconds 3

# (3b) #786 AUDIO-BUFFERING LAUNCH-GATE (hotfix; the OBS-level fix is #786's real deliverable).
#     Some launches hit an ASIO init race ('ASIO Input Capture' on VB-Matrix VASIO-8 floods stale
#     audio in the ~1s window before Dante Virtual Soundcard finishes init) -> libobs ratchets its
#     GLOBAL audio buffering to the 960 ms MAX within the first seconds, and that buffer NEVER
#     shrinks until OBS restarts -> the whole session's A/V sync is off by ~0.9 s (live incident
#     2026-07-15: operator's 900 ms genlock latency needed ~2000 ms to compensate). A bad draw is
#     fully decided in the first seconds and is visible in the fresh log, so gate + redraw here.
#     THRESHOLD = 100 ms: since issue 1425 (E2 slice 3) the genlock libobs has no buffering floor,
#     so a clean launch draws only what its own ASIO / PulseAudio startup race adds (stock OBS drew
#     0, 64 or 85 ms per launch) or logs no growth line at all; 100 = above every clean draw. A directly stamped source's A/V
#     does not depend on the draw, so a high draw is added latency, never an A/V fault. The user's
#     rule: OBS must never come up with more than the standard draw.
#     NB fail-open asymmetry: an empty/absent log reads as peak 0 = "AUDIO OK" here, but step (4)
#     below fails CLOSED (exit 1) on the same missing log, so a silent overall pass is impossible.
\$logDir = "\$env:APPDATA\\obs-studio\\logs"
function Get-BufDraw {
  \$l = Get-ChildItem \$logDir -Filter *.txt | Sort-Object LastWriteTime -Descending | Select-Object -First 1
  \$t = if (\$l) { Get-Content \$l.FullName -Raw } else { "" }
  \$pk = 0
  foreach (\$m in [regex]::Matches([string]\$t, 'total audio buffering is now (\\d+) milliseconds')) {
    \$v = [int]\$m.Groups[1].Value; if (\$v -gt \$pk) { \$pk = \$v }
  }
  [pscustomobject]@{ Peak = \$pk; Maxed = ([string]\$t -match 'Max audio buffering reached') }
}
# If the box's shortcut is the #786 GUARDED launcher (obs-guarded-launch.ps1 -- the retargeted
# "OBS Studio.lnk"), the ON-BOX script owns the kill+redraw. Running a SECOND redraw loop here
# would race it (double kill -> possible double obs64). So: guarded shortcut -> VERIFY-ONLY wait
# (up to 180 s for the on-box redraws to settle clean), else -> this wrapper's own redraw loop.
\$guardedLnk = \$false
if (Test-Path \$lnk) {
  \$lnkArgs = (New-Object -ComObject WScript.Shell).CreateShortcut(\$lnk).Arguments
  if ([string]\$lnkArgs -match 'obs-guarded-launch\\.ps1') { \$guardedLnk = \$true }
}
if (\$guardedLnk) {
  Write-Host "#786: guarded shortcut detected -- the on-box launcher owns the redraw; verify-only here."
  \$bufOk = \$false
  \$deadline = (Get-Date).AddSeconds(180)
  while ((Get-Date) -lt \$deadline) {
    Start-Sleep -Seconds 10
    \$d = Get-BufDraw
    if (\$d.Peak -le 100 -and -not \$d.Maxed) { \$bufOk = \$true; break }
  }
  \$d = Get-BufDraw
  if (\$bufOk -and \$d.Peak -le 100 -and -not \$d.Maxed) {
    Write-Host "AUDIO OK: buffering peak \$(\$d.Peak) ms -- clean draw via the on-box guard (#786)."
  } else {
    Write-Error "#786 FAIL: audio buffering still \$(\$d.Peak) ms (maxed=\$(\$d.Maxed)) after the on-box guard's redraws -- A/V sync would be off. Investigate the ASIO devices (VB-Matrix VASIO-8 / Dante VSC) before trusting this box."
    exit 7
  }
} else {
\$maxLaunchAttempts = 3
for (\$attempt = 1; \$attempt -le \$maxLaunchAttempts; \$attempt++) {
  Start-Sleep -Seconds 10   # ASIO starts right after module load; a bad burst completes within ~5 s
  \$d = Get-BufDraw
  \$bufPeak = \$d.Peak
  \$bufMaxed = \$d.Maxed
  if ((-not \$bufMaxed) -and \$bufPeak -le 100) {
    Write-Host "AUDIO OK: buffering peak \${bufPeak} ms -- clean ASIO launch draw (#786 gate)."
    break
  }
  if (\$attempt -eq \$maxLaunchAttempts) {
    Write-Error "#786 FAIL: audio buffering peak \${bufPeak} ms (maxed=\$bufMaxed) after \$maxLaunchAttempts launches -- A/V sync would be off by ~\${bufPeak} ms. Investigate the ASIO devices (VB-Matrix VASIO-8 / Dante VSC) before trusting this box."
    exit 7
  }
  Write-Warning "#786: bad ASIO launch draw (buffering peak \${bufPeak} ms, maxed=\$bufMaxed) -- killing + relaunching OBS (attempt \$(\$attempt + 1)/\$maxLaunchAttempts)."
${ahk_stop_ps}
  Stop-Process -Name obs64 -Force -ErrorAction SilentlyContinue
  Start-Sleep -Seconds 4
  Remove-Item "\$env:APPDATA\\obs-studio\\.sentinel\\*" -Force -ErrorAction SilentlyContinue
  if (Test-Path \$lnk) {
    Start-Process -FilePath \$lnk
  } else {
    Start-Process -FilePath \$exe -WorkingDirectory '${bin64_ps}'
  }
  \$proc = \$null
  for (\$i = 0; \$i -lt 30; \$i++) {
    Start-Sleep -Seconds 1
    \$proc = Get-Process obs64 -ErrorAction SilentlyContinue | Where-Object { -not \$_.HasExited -and \$_.Threads.Count -gt 0 } | Select-Object -First 1
    if (\$proc -and \$proc.WorkingSet64 -gt 100MB) { break }
  }
  if (-not \$proc) { Write-Error "obs64 did not start on #786 relaunch"; exit 6 }
  Start-Sleep -Seconds 3
}
}

${ahk_restart_note}
${ahk_restart_ps}

# (3c) #978 SESSION-VISIBILITY GATE -- an obs64 launched via ssh+Invoke-CimMethod into Windows
#     session 0 is fully healthy on every OTHER check above (log render tick, audio buffering) yet
#     completely invisible to the operator (issue 958). Re-query FRESH (never trust a possibly-
#     stale \$proc from the guarded-launcher's own redraw) and fail LOUD, non-zero, naming exactly
#     what was found. The ACTIVE interactive session is derived from explorer.exe's SessionId
#     (never hardcoded) -- and the MainWindowTitle assertion is CONTEXT-GATED: this program
#     normally pastes into the win-* MCP Shell (session 1, same session as OBS), where the title
#     check stays fully REQUIRED (unchanged strictness); the #859 no-MCP CIM-breakaway fallback can
#     also run this program over ssh (a DIFFERENT session) -- there the title is structurally
#     UNREADABLE cross-session (EnumWindows only sees the calling process's own window station), so
#     the title check is SKIPPED (not failed) there and SessionId+count alone carry the gate.
\$activeSessProcs = @(Get-Process explorer -ErrorAction SilentlyContinue)
if (\$activeSessProcs.Count -lt 1) {
  Write-Error "#978 FAIL: no explorer.exe process found -- cannot determine the active interactive console session on this box."
  exit 8
}
\$activeSession = \$activeSessProcs[0].SessionId
\$ownSession = (Get-Process -Id \$PID).SessionId
\$allObsProcs = @(Get-Process obs64 -ErrorAction SilentlyContinue)
# #1295: Get-Process can enumerate a STALE handle for an already-EXITED obs64 (HasExited=True,
# 0 threads, ~45 KB -- the live 2026-09-12 RESOLUME-SNV pid-58560 case). Count only LIVE instances
# and LOG the ignored zombies (pid + start time); never FAIL "found 2" off a dead handle.
foreach (\$z in @(\$allObsProcs | Where-Object { \$_.HasExited -or \$_.Threads.Count -eq 0 })) {
  \$zStart = try { \$z.StartTime.ToString('s') } catch { 'unknown' }
  Write-Host "#1295 NOTE: ignoring a DEAD obs64 process object PID \$(\$z.Id) (HasExited/0-threads, start=\$zStart) -- a stale zombie handle, not a live instance."
}
\$sessObsProcs = @(\$allObsProcs | Where-Object { -not \$_.HasExited -and \$_.Threads.Count -gt 0 })
if (\$sessObsProcs.Count -ne 1) {
  Write-Error "#978 FAIL: expected exactly 1 LIVE obs64 process, found \$(\$sessObsProcs.Count) (dead/zombie handles already excluded) -- investigate before trusting this box."
  exit 8
}
\$sessProc = \$sessObsProcs[0]
if (\$sessProc.SessionId -ne \$activeSession) {
  Write-Error "#978 FAIL: obs64 PID \$(\$sessProc.Id) is in SessionId=\$(\$sessProc.SessionId) (must be \$activeSession, the active interactive session), MainWindowTitle='\$(\$sessProc.MainWindowTitle)' -- OBS is INVISIBLE to the operator (issue 958). Relaunch via the win-* MCP Shell (session 1), never ssh+Invoke-CimMethod."
  exit 8
}
if (\$ownSession -eq \$sessProc.SessionId) {
  if ([string]::IsNullOrEmpty(\$sessProc.MainWindowTitle)) {
    Write-Error "#978 FAIL: obs64 PID \$(\$sessProc.Id) SessionId=\$activeSession but MainWindowTitle is EMPTY -- no visible window (issue 958). Investigate before trusting this box."
    exit 8
  }
  Write-Host "SESSION OK: obs64 PID \$(\$sessProc.Id) SessionId=\$activeSession MainWindowTitle='\$(\$sessProc.MainWindowTitle)'"${title_identity_ps}
} else {
  Write-Host "SESSION OK: obs64 PID \$(\$sessProc.Id) SessionId=\$activeSession (title check skipped -- this program is running cross-session, own SessionId=\$ownSession)"
}

# (3c) issue 1367: a started obs64 never runs below Normal CPU priority. OBS inherits its launcher's
#      class, and the win-* MCP server runs as a priority-7 (BelowNormal) scheduled task, so every
#      relaunch from its Shell left the stream OBS at BelowNormal -- equal to the on-box decode's own
#      BelowNormal -- and on 17.10.2026 the soak's decode starved its audio thread for up to 34 s.
#      Idle/BelowNormal is raised to Normal; Normal/AboveNormal/High (an operator choice) is kept.
function Set-CbObsPriorityFloor(\$p) {
  \$before = [string]\$p.PriorityClass
  if (\$before -in @('Idle', 'BelowNormal')) { \$p.PriorityClass = 'Normal' }
  \$after = [string]\$p.PriorityClass
  if (\$after -in @('Idle', 'BelowNormal')) { throw "obs64 CPU priority is still \$after after raising it from \$before" }
  return "\$before -> \$after"
}
try {
  \$prioNote = Set-CbObsPriorityFloor (Get-Process -Id \$sessProc.Id)
  Write-Host "PRIORITY OK: obs64 PID \$(\$sessProc.Id) CPU priority \$prioNote (issue 1367: never below Normal)"
} catch {
  Write-Error "#1367 FAIL: \$_ -- an OBS below Normal priority is starved by any Normal process (audio-thread stalls); set it by hand: (Get-Process obs64).PriorityClass = 'Normal'"
  exit 8
}
${ahk_session_ps}

# (4) VERIFY the fresh OBS log shows the genlock render tick ENABLED (the #257 build-default proof --
#     same line drift-guard.sh genlock_capability_from_log + the rig validation key on) AND DistroAV
#     loaded. The log is the AUTHORITATIVE runtime signal; a stock OBS / wrong build emits no genlock
#     line. Anything short of BOTH -> non-zero exit (fail loud, never a silent half-genlocked box).
\$log = Get-ChildItem \$logDir -Filter *.txt | Sort-Object LastWriteTime -Descending | Select-Object -First 1
\$logText = if (\$log) { Get-Content \$log.FullName -Raw } else { "" }
\$tickOk     = \$logText -match 'genlock:.*render tick ENABLED'
\$distroavOk = \$logText -match '(?i)distroav'
if (\$tickOk)     { Write-Host "LOG OK: genlock render tick ENABLED (build default, #257)" } else { Write-Error "#257 LOG: 'render tick ENABLED' NOT found in \$(\$log.Name) -- NOT the genlock build (stock/wrong OBS?)." }
if (\$distroavOk) { Write-Host "LOG OK: DistroAV loaded" }                                  else { Write-Warning "#257 LOG: no DistroAV line yet (may log lazily on first NDI activation)." }

# (5) FINAL VERDICT -- fail loud unless the render tick is ENABLED (the genlock build proof). DistroAV
#     is a warning only (it logs lazily on first NDI source activation).
if (\$tickOk) {
  Write-Host "#257 OK: obs64 PID \$(\$proc.Id) launched, genlock render tick ENABLED (no env needed)."
  exit 0
} else {
  Write-Error "#257 FAIL: genlock render tick NOT enabled -- do NOT trust this box (wrong OBS build?)."
  exit 1
}
PS
}

# --- source-guard: when sourced (the unit tests), stop here --------------------------------------
if [ "${BASH_SOURCE[0]}" != "${0}" ]; then
  return 0
fi

# --- flow (executed only when run directly) ------------------------------------------------------

usage() {
  cat <<'EOF'
launch-obs-genlock.sh — deterministic OBS (re)launch wrapper for the genlock boxes (#128/#257).

Prints the exact PowerShell program to paste into the box's win-* MCP Shell. The genlock build is
hard-locked (render tick + ts-align always on, latency 3 ms build const, NO OBS_GENLOCK_*/OBS_BURN_*
env). The program clears crash sentinels, launches obs64 cwd=bin\64bit, then log-verifies the genlock
render tick ENABLED + DistroAV loaded and FAILS LOUD otherwise.

Toggling the measurement burn does NOT relaunch OBS — it is a per-source genlock_burn bool over
OBS WebSocket: scripts/obs_burn_filter.py add|remove (driven by rig-mode.sh test|event).

Usage:
  scripts/launch-obs-genlock.sh --box stream|resolume|resolume-pp|grading-pp [--force] [--obs-dir 'C:\Program Files\obs-studio']
  scripts/launch-obs-genlock.sh --help

  --box     stream (win-stream-snv) or resolume (win-resolume, resolume.lan — the
            traveling cg OBS box, issue 1295), or a PP Windows box (issue 1505): resolume-pp
            (win-resolume-pp, the PP cg OBS) or grading-pp (win-grading-pp, the PP grading
            notebook) — selects the MCP. The Windows strih PC is RETIRED (issue 1317): strih-snv
            is a Linux box launched by its strih-obs.service user unit.
  --force   force-kill a wedged obs64 first (documented obs-ops recovery; DEV rig).
  --obs-dir override the OBS install root (default 'C:\Program Files\obs-studio'; its bin\64bit is cwd).

Exit codes: 0 = plan printed, 2 = usage error.
EOF
}

main() {
  local box="" force="0"
  local obs_dir='C:\Program Files\obs-studio'
  # `need_val FLAG` guards a value-taking flag BEFORE shift 2: a trailing flag with no value must be
  # a clean usage error (exit 2 + message), not a silent `shift 2` abort (exit 1) under set -e.
  need_val() { [ "$#" -ge 2 ] || { echo "ERROR: $1 needs a value" >&2; usage >&2; exit 2; }; }
  while [ "$#" -gt 0 ]; do
    case "$1" in
      --box)     need_val "$@"; box="$2"; shift 2 ;;
      --force)   force="1"; shift ;;
      --obs-dir) need_val "$@"; obs_dir="$2"; shift 2 ;;
      -h|--help) usage; exit 0 ;;
      *) echo "unknown arg: $1" >&2; usage >&2; exit 2 ;;
    esac
  done

  # issue 1317 part 3: the box facts come from the ONE per-box table (scripts/lib/genlock-fleet-boxes.sh)
  # + the fleet list -- never a literal Windows strih at .202. AHK mode (fleet_box_ahk_mode, issue
  # 1372): resolume's NL_STARTUP.ahk AutoHotkey v2 watcher (issue 1295) is the OWNER's, so its program
  # is `guard` -- a running watcher is stopped before every obs64 kill, NEVER restarted, and the count
  # is report-only; OBS is launched directly via the box's own shortcut. stream has none (`0`, no real
  # AutoHotkey64 command -- the #411 self-heal guard pins this). The title profile
  # (fleet_box_obs_profile) adds the `build <sha> - <label>: cg` title check on resolume (label localized).
  # resolume's host is the HOSTNAME resolume.lan, NEVER a pinned IP -- it DHCP-drifts and currently
  # collides with `bridge` at .201 (targets.md), so the emitted STEP-3/3b WS ops resolve it live via
  # `--host resolume.lan`; confirm the box identity before trusting it. A Linux box (strih-snv) is
  # refused: it has no win-* MCP and is launched by its strih-obs.service systemd user unit.
  local mcp box_ip ahk_mode title_profile=""
  case "$box" in
    strih)
      echo "ERROR: --box strih is the RETIRED Windows strih PC (issue 1317) -- the strih is strih-snv, a Linux box launched by its strih-obs.service user unit, never this Windows planner" >&2
      usage >&2; exit 2 ;;
  esac
  # issue 1474: the ONE class gate -- a linux-genlock box (strih-snv; stream-snv since issue 1462) is
  # restarted by its strih-obs.service user unit, never by a Windows program.
  obs_fleet_refuse_linux_target "$box" launch-obs-genlock.sh || exit 2
  obs_fleet_refuse_no_obs "$box" launch-obs-genlock.sh || exit 2   # issue 1647
  if ! mcp="$(fleet_box_mcp "$box")" || ! box_ip="$(fleet_box_ip "$box")"; then
    echo "ERROR: --box must be a Windows genlock box: 'stream', 'resolume', 'resolume-pp' or 'grading-pp' (got '${box}')" >&2; usage >&2; exit 2
  fi
  ahk_mode="$(fleet_box_ahk_mode "$box")"
  title_profile="$(fleet_box_obs_profile "$box")" || title_profile=""

  local PROGRAM role
  PROGRAM="$(build_launch_program "$obs_dir" "$force" "$ahk_mode" "" "" "$title_profile")"
  # issue 1414: the role tools below (latency_pins_verify.py, mark-imag-restart.sh) take a ROLE token
  # (stream / resolume), never a fleet name -- the role is the fleet name before its venue.
  role="$(obs_fleet_canonical_name "$box")"
  role="${role%%-*}"
  # issue 1505: the role tools know strih|stream|imag|resolume only. grading-pp's role has no agreed-pins
  # baseline and no imag restart mark, so its STEP 3b / STEP 5 lines say "not applicable" in place of
  # a command that would only fail (the known roles print byte-identical commands).
  local pins_line mark_line
  case "$role" in
    strih|stream|imag|resolume)
      pins_line="python3 scripts/latency_pins_verify.py --box ${role} --host ${box_ip}"
      mark_line="scripts/mark-imag-restart.sh --box ${role} --reason \"<why you relaunched>\"" ;;
    *)
      pins_line="NOT APPLICABLE for ${box} (issue 1505): role '${role}' has no latency-pins baseline -- skip STEP 3b."
      mark_line="NOT APPLICABLE for ${box} (issue 1505): no imag restart mark for role '${role}' -- skip STEP 5." ;;
  esac

  echo "# ===== #257 genlock OBS (re)launch plan — box=${box} (${mcp}, ${box_ip}) ====="
  # resolume (issue 1295): the STEP-3/3b dev1-side WS ops below are keyed on the HOSTNAME
  # resolume.lan, which currently resolves to the SAME IP `bridge` lists in
  # targets.md (event-LAN DHCP collision). STEP 3 is a WRITE (burn sweep-off), so before running
  # the dev1-side WS ops confirm the resolved address is REALLY RESOLUME-SNV (getent + its cg OBS
  # profile / OBS-WS identity, rig-state-inspection.md §2) and substitute the confirmed live
  # address for `resolume.lan` if in doubt -- mirrors the deploy plan's STEP -1 identity-confirm.
  if [ "$(obs_fleet_canonical_name "$box")" = "resolume-snv" ]; then
    cat <<'RESCAVEAT'
# STEP -1 (resolume ONLY -- box IDENTITY confirm, issue 1295): resolume.lan is a TRAVELING DHCP box
#         currently resolving to the SAME IP `bridge` lists (targets.md). The dev1-side
#         STEP 3 below is a WRITE (burn sweep-off) -- before ANY STEP-3/3b WS op, confirm the live
#         address is RESOLUME-SNV (getent hosts resolume.lan + its cg OBS profile over the
#         win-resolume MCP, rig-state-inspection.md §2), and use that confirmed address in place of
#         `resolume.lan` in the --host args if the lease has drifted.
RESCAVEAT
  else
    # issue 1505: a traveling PP Windows box (resolume-pp, grading-pp) gets the generic identity line.
    fleet_box_identity_confirm_note "$box"
  fi
  cat <<PLAN
# Run the program below via the ${mcp} MCP Shell — a GUI relaunch + on-screen log verification is
# exactly what the win-* MCP is for (#701: plain scp/ssh DOES work against strih/stream with the
# targets.md creds, but that doesn't help drive/verify a GUI app).
#
# STEP 1: paste the following PowerShell program into:  ${mcp} Shell  -- set the Shell call's
#         timeout to >= 240 s: the #786 audio gate's worst case is 3 draws + 2 relaunches
#         (~100 s beyond a clean launch), and a truncated run never prints its verdict
#         (it clears crash sentinels, launches obs64 cwd=bin\\64bit, then log-verifies the genlock
#          render tick ENABLED + DistroAV loaded, failing LOUD otherwise — NO env carried)
# ----------------------------------------------------------------------------------------------------
${PROGRAM}
# ----------------------------------------------------------------------------------------------------
# STEP 2: the program EXITS 0 only when the OBS log shows 'render tick ENABLED' (the #257 build proof).
#         A non-zero exit means it is NOT the genlock build — do NOT trust the box; check the deploy.
# STEP 3 (#1057) — VERIFY-AT-START (MANDATORY): a saved genlock_burn=true is reloaded at every OBS
#         start and RENDERS the QR measurement burn onto the LIVE program output (the gate's [0/8]
#         sweep only clears it DURING a gate run, never on a restart outside one). The Windows box
#         has no on-box python/OBS-WebSocket client and obs_burn_filter.py is not deployed there, so
#         force burns OFF from DEV1 (a session-agnostic WS op, per win-ssh-vs-mcp) the moment STEP 2
#         confirms OBS is up — run ON DEV1, NOT in the ${mcp} MCP Shell:
#           python3 scripts/obs_burn_filter.py sweep-off --host ${box_ip}
#         It enumerates EVERY ndi_source input from OBS reality (never a static list), forces any
#         genlock_burn OFF, read-back verifies, and reports LOUDLY — exit 0 = clean; non-zero (a
#         still-ON input or an enumeration failure = fail-closed) means a burn LEAKED: do NOT trust
#         this box on live program until it clears. (A measurement burn is NEVER legitimate operator
#         state, so forcing it OFF at start never fights the operator — unlike the per-source
#         latency pins, whose verify-at-start is REPORT-ONLY — see STEP 3b below.)
# STEP 3b (#1061) — LATENCY-PIN VERIFY-AT-START (REPORT-ONLY): per-source genlock_latency_ms_src
#         ALSO persists to the scene collection and RELOADS at OBS start, so an unjustified restart
#         revert (#866/#707: strih came back at pins it had been reverted FROM as unjustified) can
#         bring back per-source latencies the operator never agreed to. UNLIKE the burn, per-source
#         latency IS the operator's A/V-align domain, so this step only REPORTS drift against the
#         committed agreed-pins baseline (scripts/latency-pins-baseline.json) — it NEVER overwrites
#         (forcing would fight the operator). Run ON DEV1 (read-only WS, session-agnostic, per
#         win-ssh-vs-mcp), NOT in the ${mcp} MCP Shell:
#           ${pins_line}
#         exit 0 = every agreed pin on baseline; exit 1 = drift (LOUD, names box+input+got+want — an
#         ADVISORY signal, NOT a launch abort); exit 2 = a WS read failure (fail-closed). If the
#         drift is a legitimate re-tune, record it by updating the baseline in a PR; if it is an
#         unjustified restart revert, re-apply the agreed pins. (REPORT-ONLY — never overwrites.)
# STEP 4: to toggle the measurement burn (TEST mode), DON'T relaunch — flip the per-source bool over
#         WebSocket:  scripts/obs_burn_filter.py add|remove --host ${box_ip} --input "<NDI input>"
#         (or use scripts/rig-mode.sh test|event, which does it for both boxes).
# STEP 5 (#674): once STEP 2 confirms the relaunch succeeded, mark it on imag-nb's own journald so
#         a future imag judder report can be time-correlated against this restart:
#         ${mark_line}
PLAN
}

if [ "${BASH_SOURCE[0]}" = "${0}" ]; then
  main "$@"
fi
