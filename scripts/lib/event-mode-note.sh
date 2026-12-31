#!/usr/bin/env bash
# airuleset:script-ok sourced function-only library: `set -euo pipefail` here would change the options
# of the script that sources it (rig-mode.sh).
#
# scripts/lib/event-mode-note.sh -- the ONE writer of the Slovak summary of an EVENT switch: the checklist
# scripts/event_assert.py::format_event_note_sk makes, plus the lines the steps of rig-mode.sh add to it.
# rig-mode.sh prints it at the end of `event`. Nothing is sent anywhere (issue 1778, owner 31.12.2026: no
# machine messages on Discord); whether the rig is ready stands on dcontroller's page.
#
# Sourced by scripts/rig-mode.sh, scripts/lib/camera-test-settings.sh and scripts/lib/bkshading-relay-mode.sh.
# Sourcing it again has no side effect.

# event_mode_note_add MSG_FILE LINE top|end -> add LINE to the summary file before it
# is printed: on TOP for a failure the owner must see
# first, else at the END. The top form writes a temp file next to the message and moves it over only
# when it is complete, falling back to an append, so the message itself is never lost. A missing
# file or an empty LINE adds nothing. A report, never a gate: always returns 0. The ONE writer of
# such notes: the issue-1371 exposure-restore note and the issue-1407 relay note both call it.
event_mode_note_add() {  # $1 = message file, $2 = the line, $3 = top|end (default end)
  local msg="${1:-}" line="${2:-}" where="${3:-end}" body="" tmp=""
  [ -n "$msg" ] && [ -f "$msg" ] && [ -n "$line" ] || return 0
  if [ "$where" = top ] && body="$(cat "$msg" 2>/dev/null)"; then
    tmp="$msg.note.$$"
    if { printf '%s\n\n%s\n' "$line" "$body" >"$tmp"; } 2>/dev/null && mv -f "$tmp" "$msg" 2>/dev/null; then
      return 0
    fi
    rm -f "$tmp" 2>/dev/null || true
  fi
  { printf '\n%s\n' "$line" >>"$msg"; } 2>/dev/null || true
  return 0
}
