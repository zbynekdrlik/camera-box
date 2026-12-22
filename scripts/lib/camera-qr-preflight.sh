#!/usr/bin/env bash
# scripts/lib/camera-qr-preflight.sh -- the [0/8] camera QR preflight (sourced by recording-e2e.sh).
set -euo pipefail
#
# issue 1553: a measured camera that does not film the QR screen fails the run only after its 40-min
# recording. scripts/camera_qr_preflight.py reads each camera's strih input once, before any deploy.
#
#   camera_qr_preflight_assert STRIH_HOST INPUTS_CSV HERE -> rc 1 on a camera proven blind, else 0.
#
# An OBS that cannot be read is a NOTE: the reachability gates own that. The password comes from the
# caller's OBS_PASSWORD env (never argv). Test seam: CAMERA_QR_CHECK_CMD.
camera_qr_preflight_assert() {
  local host="${1:?strih host required}" inputs="${2:-}" here="${3:?scripts dir required}" out rc=0
  local -a cmd=(python3 "$here/camera_qr_preflight.py")
  [ -n "$inputs" ] || return 0
  [ -z "${CAMERA_QR_CHECK_CMD:-}" ] || cmd=("$CAMERA_QR_CHECK_CMD")
  out="$(timeout "${CAMERA_QR_TIMEOUT_S:-120}" "${cmd[@]}" --host "$host" --inputs "$inputs" 2>&1)" || rc=$?
  printf '%s\n' "$out" | sed 's/^/    /'
  case "$rc" in
    0) return 0 ;;
    1) echo "ERROR: [0/8] a measured camera does not film the QR screen (named above) -- aim it at the screen, then rerun (issue 1553)" >&2
       return 1 ;;
    *) echo "    NOTE: [0/8] camera QR preflight could not read the strih OBS (rc=$rc) -- not judged" >&2
       return 0 ;;
  esac
}
