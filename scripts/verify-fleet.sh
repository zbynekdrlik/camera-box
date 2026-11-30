#!/usr/bin/env bash
# Fleet-wide drift-guard loop for the camera-box fleet (cam1-6, #552 — remaining #547 work).
#
# scripts/verify-device.sh certifies ONE box at a time (the post-reboot acceptance gate, #454).
# The fleet stays converged only if every box keeps passing it — #547's goal #6 asked for the
# "keeping it converged" piece: a wrapper that runs verify-device.sh across the WHOLE fleet in
# one pass and reports any box that drifted, instead of re-deriving each box's state by hand.
#
# This script is a VERIFY loop, not a deploy loop (contrast scripts/deploy-fleet.sh, which pushes
# a binary) — it composes the ALREADY-TESTED scripts/verify-device.sh per box and rolls the
# per-box PASS/FAIL/SKIPPED verdicts up into one fleet-wide report + exit status.
#
# An OFFLINE box (unreachable over SSH — a box mid-reboot/deploy) is reported SKIPPED, never a
# hard FAIL: verify-device.sh's own per-CHECK "unreachable = FAIL" posture is right for a box that
# SHOULD be up; at the FLEET level, a box that's plain not there yet is a different signal from a
# box that IS there and failing its acceptance checks. (An unresolvable camera NAME, e.g. a typo
# like cam9, is a distinct "invalid" verdict, not SKIPPED-as-offline: see camera_resolve.)
#
# Usage:
#   scripts/verify-fleet.sh                       # verify cam1-4 (or camera-set.sh's CAMERA_SET)
#   CAMERA_SET="cam1 cam3" scripts/verify-fleet.sh   # verify a subset
#   scripts/verify-fleet.sh --venue pp            # every camera a venue's strih fact file lists, dialled
#                                                 # at its venue address (issue 1394: the Poprad boxes are
#                                                 # 10.76.9.x through companion-pp; verify-device.sh gets
#                                                 # it in VERIFY_DEVICE_IP)
#   scripts/verify-fleet.sh --help
#
# Env:
#   SSH_USER     SSH user for the reachability probe (default: root)
#   CAM_PW       box root password (default: newlevel — same fallback as verify-device.sh /
#                deploy-fleet.sh / clock-offset-guard.sh)
#   SSH_TIMEOUT  SSH connect timeout in seconds for the reachability probe (default: 10)
#   VERIFY_CMD   the per-box verify command (default: scripts/verify-device.sh, resolved next to
#                this script) — overridable so tests can point it at a stub instead of driving
#                real SSH sessions against fake boxes
#
# Exit: 0 iff no reachable box FAILed verify-device.sh (an all-SKIPPED or all-PASS fleet exits 0).
# Nonzero iff at least one reachable box FAILed.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
USER_CAMERA_SETS="${CAMERA_SET:-}${CAMERA_ACTIVE_SET:-}"   # issue 1569: the caller's own set, before camera-set.sh's default
# shellcheck source=scripts/camera-set.sh
. "$HERE/camera-set.sh"   # camera_resolve() -- NAME -> IP (#24/#451)

SSH_USER="${SSH_USER:-root}"
CAM_PW="${CAM_PW:-newlevel}"
SSH_TIMEOUT="${SSH_TIMEOUT:-10}"
SET="${CAMERA_SET:-$CAMERA_ACTIVE_SET}"
VERIFY_CMD="${VERIFY_CMD:-$HERE/verify-device.sh}"
# VERIFY_CMD is invoked as a plain child process (line ~140 below), not over ssh -- export the
# three vars explicitly so verify-device.sh (or a test stub) reliably sees the SAME
# user/password/timeout this script's own reachability probe used, regardless of how the caller
# originally set them (a caller that assigns CAM_PW as a plain, non-exported shell variable before
# invoking this script would otherwise leave propagation to VERIFY_CMD accidental).
export SSH_USER CAM_PW SSH_TIMEOUT

# shellcheck source=scripts/lib/cli-log.sh
. "$HERE/lib/cli-log.sh"   # log()/info()/warn()/err() (#559, shared with deploy-fleet.sh + upgrade-fleet-ndi.sh)

# =================================================================================================
# PURE function (no network, no SSH -- unit-tested from tests/harness_verify_fleet.rs by sourcing
# this file; the BASH_SOURCE guard below skips the live SSH flow when sourced. Same convention as
# scripts/verify-device.sh / scripts/setup-device.sh.)
# =================================================================================================

# box_status REACHABLE_RC VERIFY_RC -> "PASS" | "FAIL" | "SKIPPED".
# REACHABLE_RC is the exit status of the SSH reachability probe (0 = reachable). An unreachable
# box is SKIPPED regardless of VERIFY_RC (never run verify-device.sh against a box that isn't
# there). A reachable box PASSes iff VERIFY_RC is 0, else FAILs.
box_status() {
  local reachable_rc="$1" verify_rc="$2"
  if [ "$reachable_rc" -ne 0 ]; then
    echo "SKIPPED"
    return 0
  fi
  if [ "$verify_rc" -eq 0 ]; then
    echo "PASS"
  else
    echo "FAIL"
  fi
}

# --- source-guard: when sourced (the unit tests), stop here -- never run the live SSH flow below.
if [ "${BASH_SOURCE[0]}" != "${0}" ]; then
  return 0
fi

usage() {
  cat <<EOF
verify-fleet.sh -- fleet-wide drift-guard loop over scripts/verify-device.sh (#552).

Usage:
  scripts/verify-fleet.sh
  scripts/verify-fleet.sh --venue <venue>
  scripts/verify-fleet.sh --help

There is no per-camera positional argument -- scope the run via the CAMERA_SET env var (env,
default cam1-4, from scripts/camera-set.sh; #827: cam5/cam6/cam7 retired), e.g. CAMERA_SET="cam1 cam3" scripts/verify-fleet.sh.
--venue <venue> verifies every camera that venue's strih fact file lists (scripts/strih-boxes/*.env),
dialled at its venue address from scripts/lib/dantesync-fleet.sh (issue 1394: --venue pp reaches the
Poprad camboxes, which camera_resolve's 10.77.9.6x addresses do not).
An offline box is reported SKIPPED, never a hard FAIL. Exit: 0 iff no reachable box FAILed.
EOF
}

VENUE=""
case "${1:-}" in
  -h|--help) usage; exit 0 ;;
  "") ;;
  --venue)
    VENUE="${2:-}"
    if [ -z "$VENUE" ] || [ "$#" -ne 2 ]; then
      err "--venue needs exactly one venue name (e.g. --venue pp)"
      usage >&2
      exit 2
    fi
    ;;
  *)
    err "unknown argument '$1' -- verify-fleet.sh takes no positional camera name (unlike \
verify-device.sh NAME); scope the run via CAMERA_SET instead, e.g. CAMERA_SET=\"$1\" $0"
    usage >&2
    exit 2
    ;;
esac

command -v sshpass >/dev/null 2>&1 || { err "sshpass is required (apt-get install sshpass)"; exit 1; }

# Issue 1394: --venue <venue> = the venue's cameras at their venue address (the ONE venue table, the
# rows cambox-ro-units-apply.sh --venue dials); an unknown venue or one with no camera verifies nothing.
declare -a VENUE_NAMES=() VENUE_ADDRS=()
if [ -n "$VENUE" ]; then
  # shellcheck source=scripts/lib/dantesync-fleet.sh
  . "$HERE/lib/dantesync-fleet.sh"
  venue_rows="$(dantesync_fleet_venue_camera_rows "$VENUE")" || {
    err "venue '$VENUE': the strih fact files do not resolve cleanly (the line above names it) -- nothing was verified"
    exit 2
  }
  while IFS='|' read -r vname vaddr _; do
    [ -n "$vname" ] || continue
    VENUE_NAMES+=("$vname"); VENUE_ADDRS+=("$vaddr")
  done <<<"$venue_rows"
  if [ "${#VENUE_NAMES[@]}" -eq 0 ]; then
    err "venue '$VENUE' lists no camera (scripts/strih-boxes/*.env STRIH_VENUE + STRIH_CAMERAS) -- nothing was verified"
    exit 2
  fi
  SET="${VENUE_NAMES[*]}"
elif [ -z "$USER_CAMERA_SETS" ]; then
  # issue 1569: the home rig's cameras outside the measured set too (the joint layout; none in `separate`)
  # shellcheck source=scripts/lib/dantesync-fleet.sh
  . "$HERE/lib/dantesync-fleet.sh"
  home_extra="$(dantesync_fleet_home_unmeasured)" || {
    err "the strih fact files do not resolve cleanly (the line above names it) -- nothing was verified"
    exit 2
  }
  SET="${SET}${home_extra:+ $home_extra}"
fi

log "Verifying fleet: $SET${VENUE:+ (venue $VENUE)}"
echo ""

declare -a PASSED=() FAILED=() SKIPPED=()
idx=0
for cam in $SET; do
  if [ -n "$VENUE" ]; then
    ip="${VENUE_ADDRS[$idx]}"
    idx=$((idx + 1))
  else
    # Case-normalize before resolving -- camera-set.sh's own table is strictly lowercase, but
    # setup-device.sh / verify-device.sh both advertise (and accept) a case-insensitive NAME, so
    # CAMERA_SET="CAM1 CAM3" must work here too instead of silently rejecting as "invalid".
    lc_cam="$(printf '%s' "$cam" | tr '[:upper:]' '[:lower:]')"
    if ! camera_resolve "$lc_cam"; then
      FAILED+=("$cam(invalid)"); continue
    fi
    ip="$CAMERA_IP"
  fi
  echo "================================================================"
  echo ">> [$cam] $ip"
  echo "================================================================"

  reachable_rc=0
  # UserKnownHostsFile=/dev/null (issue 1311): a reflashed box's new host key must not read as rc=255.
  reachable_err="$(sshpass -p "$CAM_PW" ssh -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o ConnectTimeout="$SSH_TIMEOUT" \
    -o BatchMode=no "$SSH_USER@$ip" true 2>&1)" || reachable_rc=$?

  verify_rc=0
  if [ "$reachable_rc" -eq 0 ]; then
    if [ -n "$VENUE" ]; then
      VERIFY_DEVICE_IP="$ip" "$VERIFY_CMD" "$cam" || verify_rc=$?
    else
      # an inherited dial override must never re-point camera_resolve's addresses (issue 1394)
      env -u VERIFY_DEVICE_IP "$VERIFY_CMD" "$cam" || verify_rc=$?
    fi
  fi

  status="$(box_status "$reachable_rc" "$verify_rc")"
  case "$status" in
    PASS)    log "[$cam] PASS"; PASSED+=("$cam") ;;
    FAIL)    err "[$cam] FAIL"; FAILED+=("$cam") ;;
    SKIPPED)
      # Surface WHY the reachability probe failed (offline vs. e.g. an auth/host-key error from a
      # rotated CAM_PW) instead of swallowing it -- a run where every box unexpectedly comes back
      # SKIPPED for the SAME auth-failure reason should be obviously diagnosable from this output,
      # not indistinguishable from "the whole fleet happens to be powered off".
      warn "[$cam] OFFLINE/unreachable -- SKIPPED (not treated as a fleet failure)"
      [ -n "$reachable_err" ] && warn "[$cam] reachability probe said: $reachable_err"
      SKIPPED+=("$cam")
      ;;
  esac
  echo ""
done

echo "================================================================"
info "PASS:    ${PASSED[*]:-none}"
info "FAIL:    ${FAILED[*]:-none}"
info "SKIPPED: ${SKIPPED[*]:-none}"

# A blank/whitespace-only CAMERA_SET (e.g. an upstream scripting mistake) word-splits to ZERO loop
# iterations -- without this floor that would silently print "FLEET CONVERGED" for a run that
# checked NOTHING. Fail loud instead (script-failure-policy: no false "all clear").
checked=$(( ${#PASSED[@]} + ${#FAILED[@]} + ${#SKIPPED[@]} ))
if [ "$checked" -eq 0 ]; then
  err "no cameras were checked -- CAMERA_SET resolved to an empty/whitespace set ('$SET')"
  exit 2
fi

if [ "${#FAILED[@]}" -eq 0 ]; then
  log "FLEET CONVERGED -- no reachable box failed verify-device.sh (#552)"
  exit 0
fi
err "FLEET DRIFT -- ${#FAILED[@]} box(es) failed: ${FAILED[*]}"
exit 1
