#!/usr/bin/env bash
# airuleset:script-ok source-only lib (functions only; sourced into a caller that owns its own
# shell options) -- mirrors the sibling scripts/lib/*.sh convention (bkshading-preflight.sh,
# splitter-health.sh, measurement-eq.sh): deliberately NOT `set -euo pipefail` here, since
# sourcing this file runs it in the CALLER's shell and strict mode here would leak into whichever
# caller sources it.
#
# scripts/lib/bkshading-e2e-pause.sh -- issue 808 (bkshading epic): PAUSE the bkshading-relay on
# the measurement-critical camboxes for the duration of an E2E recording run, and RESTORE it in
# cleanup(). The relay is a fleet-standby service (owner directive: it runs on ALL camboxes so
# any camera can be shaded on demand -- see .claude/rules/bkshading.md), but its gphoto2 USB-PTP
# polling causally degrades measurement quality on the two boxes that matter most to the E2E
# harness: the SOURCE camera (USB-bus contention with the Cam Link 4K capture device -- cam1
# measured 58.6 vs 60.0 fps, stop/start isolation) and cam2/painter (a 3-core box already running
# camera-box RT + the painter, where the extra CPU/jitter load correlates with worse dual-QR
# window quality). Evidence: issue 808 comments 2026-08-29T09:59:31Z / 2026-08-29T15:54:47Z.
#
# The interim mitigation was a MANUAL `systemctl stop bkshading-relay` on both boxes (unit left
# `enabled` -- comes back on reboot). This lib makes that pause DURABLE and harness-enforced: the
# [0/8]-era preflight pauses it (recording the prior active state), and cleanup() restores it --
# but ONLY on a box where the pause step actually found it running beforehand, so a box someone
# deliberately silenced (like the current interim mitigation) is never woken back up by a run.
#
# Split (mirrors bkshading-preflight.sh): pure remote-text builders + a pure parser below (no I/O,
# unit-testable via `run_sourced` in tests/harness_bkshading_e2e_pause_808.rs, or directly via
# `bash -c '. scripts/lib/bkshading-e2e-pause.sh; ...'`), plus TWO thin I/O orchestrators
# (`bkshading_e2e_pause_stop`/`bkshading_e2e_pause_restore`, ssh + the pure functions) at the
# bottom -- the two call sites recording-e2e.sh actually invokes, added as brand-NEW lines after
# the existing `bkshading_preflight_report` call and at the very end of cleanup() (the #675
# additive-only-lines pattern: never edit an existing anchored ssh command string).
#
# Source-only: no top-level statements besides sourcing bkshading-relay-runtime.sh for the ONE
# source-of-truth relay unit name (bkshading_relay_unit_name) -- mirrors bkshading-preflight.sh's
# own top-level sibling-lib source.
_BKSH_PAUSE_HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=scripts/lib/bkshading-relay-runtime.sh
. "$_BKSH_PAUSE_HERE/bkshading-relay-runtime.sh"

# The structured marker line bkshading_e2e_pause_stop_cmds echoes and
# bkshading_e2e_pause_parse_state extracts -- ONE source of truth so the print side and the parse
# side can never drift on the literal prefix.
bkshading_e2e_pause_marker_prefix() { printf '%s\n' BKSHADING_PAUSE_STATE; }

# bkshading_e2e_pause_marker_path -> the ON-BOX file path bkshading_e2e_pause_stop_cmds writes and
# bkshading_e2e_pause_restore_cmds clears (issue 1278). LOCAL generation-time value, baked as a
# literal into both independently-generated remote command strings -- ONE source of truth for the
# marker path, mirroring how bkshading_relay_unit_name is the one source of truth for the unit
# name. /run is tmpfs -- writable even on the cambox's read-only rootfs -- and the marker vanishes
# on reboot, after which the enabled relay unit starts on its own anyway (systemd `enabled`).
# Overridable via BKSHADING_E2E_PAUSE_MARKER (Tier-0 testability -- a test points this at a temp
# path instead of touching a real /run); unset/empty always falls back to the real default.
bkshading_e2e_pause_marker_path() { printf '%s\n' "${BKSHADING_E2E_PAUSE_MARKER:-/run/bkshading-e2e-paused}"; }

# --- pure remote-text builders --------------------------------------------------------------
# Every remote-side `$`/`$(...)` in each heredoc is backslash-escaped so THIS function's own
# LOCAL evaluation (on dev1, where recording-e2e.sh calls it) never expands them -- only real
# local bash parameters (e.g. $label, the embedded unit name) are meant to be substituted here,
# baked in as literal text. The unescaped result is literal shell text the REMOTE host evaluates
# when it receives the full command string over ssh. Mirrors camera_box_verify_active_cmds's own
# shape exactly (scripts/lib/camera-box-restart-verify.sh).

# bkshading_e2e_pause_stop_cmds LABEL -> REMOTE bash text: probe whether the relay unit is
# currently active OR a persisted PAUSE MARKER already exists on the box (issue 1278 -- a prior
# run's pause that a cancelled/killed run never got to restore, so the unit is genuinely already
# stopped-by-us, not stopped-by-the-operator), echo a `BKSHADING_PAUSE_STATE:LABEL:0|1` marker line
# recording that combined prior state, write the marker when was-active=1 (BEFORE stopping, so a
# run killed between the write and the stop still leaves the marker on disk), then stop the unit --
# tolerant of it not being installed or already stopped (never fails the caller, `|| true`
# throughout). Meant to be embedded via `$(bkshading_e2e_pause_stop_cmds "$LABEL")` as the WHOLE
# remote command string of a brand-new ssh call.
bkshading_e2e_pause_stop_cmds() {
  local label="$1"
  local unit marker
  unit="$(bkshading_relay_unit_name)"
  marker="$(bkshading_e2e_pause_marker_path)"
  cat <<PAUSE
_bksh_was_active=0
systemctl is-active --quiet $unit 2>/dev/null && _bksh_was_active=1 || true
[ -e $marker ] && _bksh_was_active=1 || true
if [ "\$_bksh_was_active" = 1 ]; then touch $marker 2>/dev/null || true; fi
systemctl stop $unit 2>/dev/null || true
echo "$(bkshading_e2e_pause_marker_prefix):$label:\$_bksh_was_active"
PAUSE
}

# bkshading_e2e_pause_restore_cmds WAS_ACTIVE [LABEL] -> REMOTE bash text: restart the relay unit
# ONLY when WAS_ACTIVE is exactly "1" (the pause step found it active beforehand) -- never on a
# box where it was already stopped (e.g. the #808 interim manual mitigation), so cleanup() never
# re-activates a relay the operator deliberately silenced. WAS_ACTIVE is a LOCAL (dev1-side) bash
# parameter baked in as a literal "0"/"1" (or anything else, treated the same as "0") at
# generation time -- this is a pure LOCAL decision, never a remote conditional, so an unset/empty
# value (the pause step never ran, e.g. an early abort before [0/8]) safely takes the do-nothing
# branch with no remote-side comparison at all. Tolerant of the unit not being installed.
#
# review finding (issue 808): the "1" branch now ALSO polls `is-active` after starting (~8s,
# mirrors camera_box_verify_active_cmds's own poll shape) and WARNs LOUDLY -- never exits, never
# fails the caller, exactly like every other cleanup() restore in this codebase (#328/#649/#675)
# -- if the relay does not come back up, so a failed restore is never silent (this repo's own
# "rig degradation alerts immediately" norm). LABEL is cosmetic (names the box in the message);
# defaults to "box" when omitted.
#
# issue 1278: the "1" branch clears the persisted pause marker (bkshading_e2e_pause_marker_path)
# ONLY in the SUCCESS branch, once `is-active` has actually confirmed the relay came back up --
# the WARNING/failure branch deliberately LEAVES the marker in place, so a genuinely-failed restore
# is retried by the NEXT run's pause step (or a future watchdog) instead of the marker being lost
# and the relay silently staying dead forever.
bkshading_e2e_pause_restore_cmds() {
  local was_active="${1:-0}" label="${2:-box}"
  local unit marker
  unit="$(bkshading_relay_unit_name)"
  marker="$(bkshading_e2e_pause_marker_path)"
  # issue 1553: "unknown" (the pause got no state line from the box, e.g. it timed out after the
  # stop) restores like "1": the run may have stopped the relay, and the owner's rule is that the
  # relay runs (issue 1452), so starting it is the safe side.
  if [ "$was_active" = "1" ] || [ "$was_active" = "unknown" ]; then
    cat <<RESTORE
systemctl start $unit 2>/dev/null || true
_bksh_r=0
while [ "\$(systemctl is-active $unit 2>/dev/null)" != active ] && [ \$_bksh_r -lt 8 ]; do sleep 1; _bksh_r=\$((_bksh_r+1)); done
if [ "\$(systemctl is-active $unit 2>/dev/null)" != active ]; then
  echo "WARNING issue 808: bkshading-relay FAILED to come back active on $label after restore -- shading capability may be degraded, verify manually (systemctl status $unit)" >&2
else
  rm -f $marker 2>/dev/null || true
  echo "    bkshading-relay restore ($label): active"
fi
RESTORE
  else
    printf '%s\n' 'true  # bkshading-relay was not active before this run -- leave it stopped (issue 808)'
  fi
}

# --- pure parser -----------------------------------------------------------------------------
# bkshading_e2e_pause_parse_state <label> <ssh_stdout> -> "0" or "1": extracts the LAST
# `BKSHADING_PAUSE_STATE:<label>:0|1` marker line bkshading_e2e_pause_stop_cmds prints, out of the
# combined ssh stdout (which may also carry unrelated noise on the same call). Default "0" (treat
# as "was not active") on a missing or malformed line. issue 1553: the orchestrator checks for a
# MISSING line first (bkshading_e2e_pause_has_state) and reports that as "unknown", which cleanup
# restores -- an unreachable or timed-out pause must never read as "was not running". Fixed-string match (grep -F), never a regex, so a label containing no special
# characters (every real label here is a plain camera/box name) can never be misparsed as one.
bkshading_e2e_pause_parse_state() {
  local label="$1" output="${2:-}"
  local prefix line
  prefix="$(bkshading_e2e_pause_marker_prefix)"
  line="$(printf '%s\n' "$output" | grep -F "${prefix}:${label}:" | tail -1)" || true
  case "$line" in
    *:1) printf '%s\n' 1 ;;
    *) printf '%s\n' 0 ;;
  esac
}

# bkshading_e2e_pause_has_state <label> <ssh_stdout> -> 0 when the output carries this box's
# state marker line at all (issue 1553: no line = the box never answered = state unknown).
bkshading_e2e_pause_has_state() {
  local label="$1" output="${2:-}" prefix
  prefix="$(bkshading_e2e_pause_marker_prefix)"
  printf '%s\n' "$output" | grep -qF "${prefix}:${label}:"
}

# bkshading_e2e_pause_rc_note <rc> -> ", timed out" for timeout's 124/137, else nothing.
bkshading_e2e_pause_rc_note() {
  case "${1:-}" in
    124 | 137) printf '%s' ", timed out" ;;
  esac
  return 0
}

# --- thin I/O orchestrators (the TWO call sites recording-e2e.sh actually invokes) -----------
# Deliberately NOT unit tested beyond "the pure functions above are exercised directly" --
# mirrors bkshading_preflight_report's own "the recording-e2e.sh step is a thin caller" note.

# bkshading_e2e_pause_bounded_ssh <timeout_s> <ip> <pw> <remote cmd> -> the ssh's stdout on stdout,
# its rc (124/137 on a timeout) as the return status; stderr is the ssh's own.
#
# issue 1553: the ssh's stdout goes to a temp FILE, never straight into the caller's `$(...)`. A
# capture waits for EOF from every process that inherited its pipe, so a child that ignores HUP and
# TERM (a nohup'd remote helper, an ssh mux) held it until that child exited. GNU `timeout -k`
# SIGKILLs its whole process group, but uutils coreutils 0.10 (Ubuntu 26.04, the GitHub runner
# image) kills the monitored child only: CI run 48328907350 waited the straggler's full 20 s. With
# the file the caller waits for `timeout` itself, which returns after timeout_s + 2 on both.
bkshading_e2e_pause_bounded_ssh() {
  local timeout_s="$1" ip="$2" pw="$3" cmd="$4" tmp rc=0
  tmp="$(mktemp "${TMPDIR:-/tmp}/bkshading-e2e-ssh.XXXXXX")" || return 1
  timeout -k 2 "$timeout_s" sshpass -p "$pw" ssh -o StrictHostKeyChecking=no -o ConnectTimeout=8 root@"$ip" "$cmd" >"$tmp" || rc=$?
  cat "$tmp"
  rm -f "$tmp"
  return "$rc"
}

# bkshading_e2e_pause_stop <label> <ip> <pw> [timeout_s=20] -> prints "0", "1" or "unknown" (the
# box's PRIOR active state) on stdout; NEVER fails the caller (always returns 0).
#
# issue 1553: when the box printed NO state line (the ssh timed out, was refused, or was killed
# after the remote `systemctl stop` but before the echo) the prior state is "unknown", never 0:
# 0 made cleanup leave a relay this run may have stopped stopped for good. cleanup() restores
# "unknown" like "1". The default budget covers ssh's own 8 s ConnectTimeout plus the remote
# commands (it was 8 s, the connect timeout alone).
bkshading_e2e_pause_stop() {
  local label="$1" ip="$2" pw="$3" timeout_s="${4:-${BKSHADING_E2E_PAUSE_TIMEOUT:-20}}"
  local out rc
  if bkshading_relay_box_always_on "$label"; then
    # issue 1452 (owner 10.11.2026): a REST relay v0.2.x opens no PTP session on the shared hub, so
    # the run leaves it running; "0" = nothing paused, the restore stays a no-op. The owner's rule is
    # that this relay always runs, so the run also clears any marker an earlier (cancelled) run left
    # and starts the relay unconditionally (a no-op when it already runs).
    timeout -k 2 "$timeout_s" sshpass -p "$pw" ssh -o StrictHostKeyChecking=no -o ConnectTimeout=8 root@"$ip" \
      "rm -f $(bkshading_e2e_pause_marker_path) 2>/dev/null; systemctl start $(bkshading_relay_unit_name) 2>/dev/null" \
      >/dev/null 2>&1 || true
    echo "    bkshading-relay on $label: left running (REST relay v0.2.x, no PTP session -- issue 1452)" >&2
    printf '%s\n' 0
    return 0
  fi
  rc=0
  out="$(bkshading_e2e_pause_bounded_ssh "$timeout_s" "$ip" "$pw" "$(bkshading_e2e_pause_stop_cmds "$label")" 2>/dev/null)" || rc=$?
  if ! bkshading_e2e_pause_has_state "$label" "$out"; then
    echo "    WARNING issue 1553: bkshading-relay pause on $label ($ip) got no state from the box (ssh rc=$rc$(bkshading_e2e_pause_rc_note "$rc")) -- the relay may be stopped; cleanup will start it" >&2
    printf '%s\n' unknown
    return 0
  fi
  bkshading_e2e_pause_parse_state "$label" "$out"
  return 0
}

# bkshading_e2e_pause_restore <label> <ip> <pw> <was_active> [timeout_s=30] -> restart the relay
# where the pause stopped it (was_active "1" or "unknown"), then confirm it is active. Returns 0
# when there was nothing to restore or the relay is confirmed back, and 1 when it is NOT confirmed
# back: a WARNING naming the box goes to stderr and the caller records it
# (`|| bkshading_e2e_pause_record_not_restored <label>`). It never exits and every ssh is bounded,
# so cleanup()'s trap always runs to completion (#328/#649).
#
# issue 1553: the remote side polls `is-active` up to 8 x 1 s after the start, and ssh may take its
# 8 s ConnectTimeout first. The old 8 s limit killed that poll before it printed its WARNING, and
# `|| true` hid the 124/137, so a relay that did not come back was silent. The budget (30 s by
# default, BKSHADING_E2E_RESTORE_TIMEOUT) now covers both, and success is the remote success line
# plus rc 0 -- anything else (a timeout, a refused ssh, the remote WARNING) is "not restored".
#
# stdout is captured to read the success line and then printed, so it still reaches the CI log;
# stderr (the remote WARNING) is not captured. A grandchild that keeps stdout open cannot hold the
# capture: bkshading_e2e_pause_bounded_ssh reads the ssh's stdout from a file.
bkshading_e2e_pause_restore() {
  local label="$1" ip="$2" pw="$3" was_active="$4"
  local timeout_s="${5:-${BKSHADING_E2E_RESTORE_TIMEOUT:-30}}"
  local out rc
  if [ "$was_active" != "1" ] && [ "$was_active" != "unknown" ]; then
    echo "    bkshading-relay restore ($label): nothing to restore (was-active=${was_active:-unset})"
    return 0
  fi
  rc=0
  out="$(bkshading_e2e_pause_bounded_ssh "$timeout_s" "$ip" "$pw" "$(bkshading_e2e_pause_restore_cmds "$was_active" "$label")")" || rc=$?
  [ -z "$out" ] || printf '%s\n' "$out"
  if [ "$rc" -eq 0 ] && printf '%s\n' "$out" | grep -qF "bkshading-relay restore ($label): active"; then
    return 0
  fi
  echo "    WARNING issue 1553: bkshading-relay on $label ($ip) NOT confirmed restored (was-active=$was_active, ssh rc=$rc$(bkshading_e2e_pause_rc_note "$rc")) -- the shading panel has no control of this camera until the relay runs (systemctl start $(bkshading_relay_unit_name))" >&2
  return 1
}

# bkshading_e2e_pause_record_not_restored <label> -> the caller's record of a restore that
# returned non-zero (issue 1553): appends the box to BKSHADING_E2E_RELAY_NOT_RESTORED and prints a
# GitHub `::warning::` annotation so the run summary names it. Report-only: the measurement
# verdict is already decided when cleanup() restores, so a relay that did not come back never
# fails the run. Always returns 0.
bkshading_e2e_pause_record_not_restored() {
  local label="${1:-box}"
  BKSHADING_E2E_RELAY_NOT_RESTORED="${BKSHADING_E2E_RELAY_NOT_RESTORED:+$BKSHADING_E2E_RELAY_NOT_RESTORED }$label"
  echo "::warning::issue 1553: bkshading-relay NOT restored on $label after the E2E -- the shading panel cannot control this camera until the relay runs"
  return 0
}
