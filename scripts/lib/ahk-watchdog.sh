#!/usr/bin/env bash
# airuleset:script-ok source-only lib (defines pure functions only, no top-level statements) —
# matches the sibling scripts/lib/*.sh convention (camera-box-restart-verify.sh, v4l2-neutral.sh)
# of deliberately NOT setting `set -euo pipefail` here: sourcing this file executes it in the
# CALLER's shell, so imposing strict mode here would leak into whichever caller sources it.
#
# scripts/lib/ahk-watchdog.sh: what our programs do with the AutoHotkey64 of a Windows PC whose OWNER runs it
# (resolume-pp). Sourced by scripts/launch-obs-genlock.sh and scripts/deploy-genlock-fleet.sh.
#
# issue 1372 + issue 1627 -- the AHK GUARD fragments. On a box whose OWNER runs an NL_STARTUP.ahk
# watcher (resolume), our deploy/launch programs stop it ONLY if it is running (so it cannot respawn a
# second obs64 mid-copy or mid-relaunch) and never start a watcher that was OFF (issue 1372, owner
# ruling "ale ahk nespustaj"). Issue 1627 (owner 19.12.2026, "ty ho vypnes a ja mam ho zapinat?!"):
# what this tooling stopped, it starts again. So the stop first RECORDS the running watcher's command
# line in %ProgramData%\camera-box\ahk-stopped-by-camera-box.json, and the restore (the launch
# program, after the launch) starts exactly that again, verified, and removes the record. A deploy
# leaves OBS down, so it only records; its STEP-2 relaunch restores. The AutoHotkey64 count stays
# REPORTED, never a gate. The fragments are pure PowerShell text shared by deploy-genlock-fleet.sh
# (build_windows_deploy_program) and launch-obs-genlock.sh (build_launch_program), so the two
# programs cannot drift apart.
#
# ahk_guard_stop_ps -> record + stop a RUNNING AutoHotkey64 and log what happened; never start it.
ahk_guard_stop_ps() {
  cat <<'PS'
# AutoHotkey64 GUARD (issue 1372 + issue 1627, owner rulings): stop the owner's watcher ONLY if it is
# running, so it cannot respawn a second obs64 here. What it runs is recorded FIRST, so camera-box can
# start exactly that again after the OBS launch; a watcher that was not running is never started.
if (Get-Process AutoHotkey64 -ErrorAction SilentlyContinue) {
  $ahkMarkDir = Join-Path $env:ProgramData 'camera-box'
  $ahkMark = Join-Path $ahkMarkDir 'ahk-stopped-by-camera-box.json'
  $ahkRec = @()
  foreach ($ahkP in @(Get-CimInstance -ClassName Win32_Process -Filter "Name='AutoHotkey64.exe'" -ErrorAction SilentlyContinue)) {
    $ahkCl = ([string]$ahkP.CommandLine).Trim()
    $ahkExeP = [string]$ahkP.ExecutablePath
    if (-not $ahkExeP -or -not $ahkCl) {
      Write-Host "#1627 FAIL: cannot read what AutoHotkey64 pid $($ahkP.ProcessId) runs -- not stopping a watcher camera-box could not start again." -ForegroundColor Red
      exit 11
    }
    if ($ahkCl.StartsWith('"')) { $ahkQ = $ahkCl.IndexOf('"', 1); $ahkArgs = $ahkCl.Substring($ahkQ + 1).Trim() }
    else { $ahkSp = $ahkCl.IndexOf(' '); $ahkArgs = if ($ahkSp -lt 0) { '' } else { $ahkCl.Substring($ahkSp + 1).Trim() } }
    $ahkRec += [pscustomobject]@{ exe = $ahkExeP; args = $ahkArgs }
  }
  if ($ahkRec.Count -lt 1) {
    Write-Host "#1627 FAIL: AutoHotkey64 runs but its command line is unreadable -- not stopping a watcher camera-box could not start again." -ForegroundColor Red
    exit 11
  }
  New-Item -ItemType Directory -Force -Path $ahkMarkDir | Out-Null
  ConvertTo-Json -InputObject @($ahkRec) -Depth 3 | Set-Content -LiteralPath $ahkMark
  Stop-Process -Name AutoHotkey64 -Force -ErrorAction SilentlyContinue
  Get-Process AutoHotkey64 -ErrorAction SilentlyContinue | Wait-Process -Timeout 5 -ErrorAction SilentlyContinue
  # count only LIVE instances -- an exited process can linger as a 0-thread handle (the obs64 zombie class)
  if (@(Get-Process AutoHotkey64 -ErrorAction SilentlyContinue | Where-Object { -not $_.HasExited -and $_.Threads.Count -gt 0 }).Count -gt 0) {
    Write-Error "#1372 FAIL: AutoHotkey64 is still running after Stop-Process -- it would respawn a second obs64; stop it by hand, then re-run."
    exit 11
  }
  Write-Host "#1627: stopped the running AutoHotkey64 watcher (recorded in $ahkMark) -- camera-box starts it again after the OBS launch."
} else {
  Write-Host "#1372: AutoHotkey64 is not running -- nothing to stop (a watcher that was off stays off)."
}
PS
}

# ahk_guard_restore_ps verified|best-effort -> start again the watcher a guard stop recorded (this
# program's or an earlier deploy's), then remove the record. No record = nothing is started (issue
# 1372). A watcher already running again is never started twice. `verified` (the launch program's
# one restore point, after the launch + audio verify) fails with exit 9 when AutoHotkey64 does not
# come back within 10 s and keeps the record; `best-effort` (before an early failure exit) only warns.
ahk_guard_restore_ps() {
  local mode="${1:-verified}" fail_ps
  case "$mode" in
    verified)
      fail_ps='    [Console]::Error.WriteLine("#1627 FAIL: the AutoHotkey64 watcher camera-box stopped did not come back (record kept: $ahkMark) -- Resolume Arena and the cg OBS have NO respawn watcher; start it from the Startup shortcut.")
    exit 9' ;;
    best-effort)
      fail_ps='    Write-Warning "#1627: best-effort start of the stopped AutoHotkey64 watcher did not come back -- the record stays, the next relaunch tries again ($ahkMark)."' ;;
    *) echo "ahk_guard_restore_ps: mode '$mode' is not verified|best-effort" >&2; return 2 ;;
  esac
  cat <<'PS'
# issue 1627 (owner 19.12.2026): start again the AutoHotkey64 watcher a camera-box guard stop recorded.
$ahkMark = Join-Path (Join-Path $env:ProgramData 'camera-box') 'ahk-stopped-by-camera-box.json'
if (Test-Path -LiteralPath $ahkMark) {
  $ahkNow = @(Get-Process AutoHotkey64 -ErrorAction SilentlyContinue | Where-Object { -not $_.HasExited -and $_.Threads.Count -gt 0 })
  if ($ahkNow.Count -gt 0) {
    Remove-Item -LiteralPath $ahkMark -Force
    Write-Host "#1627: AutoHotkey64 runs again already (count=$($ahkNow.Count)) -- nothing to start, record removed."
  } else {
    $ahkBack = Get-Content -LiteralPath $ahkMark -Raw | ConvertFrom-Json
    foreach ($ahkW in @($ahkBack)) {
      if ([string]$ahkW.args) { Start-Process -FilePath ([string]$ahkW.exe) -ArgumentList ([string]$ahkW.args) }
      else { Start-Process -FilePath ([string]$ahkW.exe) }
    }
    $ahkBackOk = $false
    for ($ahkTry = 0; $ahkTry -lt 10; $ahkTry++) {
      Start-Sleep -Seconds 1
      if (@(Get-Process AutoHotkey64 -ErrorAction SilentlyContinue | Where-Object { -not $_.HasExited -and $_.Threads.Count -gt 0 }).Count -gt 0) { $ahkBackOk = $true; break }
    }
    if ($ahkBackOk) {
      Remove-Item -LiteralPath $ahkMark -Force
      Write-Host ("#1627: AutoHotkey64 watcher started again: " + ((@($ahkBack) | ForEach-Object { [string]$_.exe + ' ' + [string]$_.args }) -join '; '))
    } else {
PS
  printf '%s\n' "$fail_ps"
  cat <<'PS'
    }
  }
}
PS
}

# ahk_guard_report_ps -> log the AutoHotkey64 count + SessionIds. Report-only: never an exit, never a
# start. It replaces the #978 "exactly 1 AutoHotkey64" gate on a guard box.
ahk_guard_report_ps() {
  cat <<'PS'
$ahkReport = @(Get-Process AutoHotkey64 -ErrorAction SilentlyContinue | Where-Object { -not $_.HasExited -and $_.Threads.Count -gt 0 })
Write-Host ("#1372 AHK REPORT (report-only, never a gate): AutoHotkey64 count=" + $ahkReport.Count + " SessionId=[" + (@($ahkReport | ForEach-Object { $_.SessionId }) -join ',') + "] -- whether it runs is the owner's choice.")
PS
}
