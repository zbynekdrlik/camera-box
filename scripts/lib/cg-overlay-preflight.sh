#!/usr/bin/env bash
# scripts/lib/cg-overlay-preflight.sh -- the [0/8] CG-overlay preflight (sourced by recording-e2e.sh).
set -euo pipefail
#
# issue 1553 (11.12.2026): E2E
# 48719607288 recorded 40 min with presenter's welcome slide keyed over the strih program by the
# Downstream Keyer, so the recording was undecodable. scripts/dsk_overlay_check.py asks the keyer what
# it keys and reads that scene's visible pixels; this lib runs it once before any deploy or record and
# refuses the run at once on an overlay AND on an unreadable keyer (fail-closed).
#
#   cg_overlay_preflight_assert STRIH_HOST HERE -> rc 0 clean; an ERROR line + rc 1 otherwise.
#
# The OBS-WS password comes from the caller's OBS_PASSWORD env (never argv). Test seam:
# CG_OVERLAY_CHECK_CMD replaces `python3 HERE/dsk_overlay_check.py` (the --host argument is appended).
# Bounded by CG_OVERLAY_TIMEOUT_S (default 60 s) so a stuck OBS can never hang [0/8].

cg_overlay_preflight_assert() {
  local host="${1:?strih host required}" here="${2:?scripts dir required}" out rc=0
  local -a cmd
  if [ -n "${CG_OVERLAY_CHECK_CMD:-}" ]; then
    read -r -a cmd <<<"$CG_OVERLAY_CHECK_CMD"
  else
    cmd=(python3 "$here/dsk_overlay_check.py")
  fi
  out="$(timeout "${CG_OVERLAY_TIMEOUT_S:-60}" "${cmd[@]}" --host "$host" 2>&1)" || rc=$?
  [ -n "$out" ] && printf '%s\n' "$out" | sed 's/^/    /'
  case "$rc" in
    0) return 0 ;;
    1) echo "ERROR: [0/8] a CG is keyed over the strih program ($host) -- the recording would be undecodable; clear presenter's CG, then rerun (issue 1553)" >&2 ;;
    124) echo "ERROR: [0/8] the CG-overlay read on $host timed out after ${CG_OVERLAY_TIMEOUT_S:-60} s -- cannot tell what is keyed over the program (issue 1553)" >&2 ;;
    *) echo "ERROR: [0/8] the CG-overlay read on $host failed (rc $rc) -- cannot tell what is keyed over the program (issue 1553)" >&2 ;;
  esac
  return 1
}
