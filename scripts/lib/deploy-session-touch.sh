#!/usr/bin/env bash
# airuleset:script-ok source-only lib (defines functions only, sets no shell options: sourcing runs it
# in the CALLER's shell -- deploy-fleet.sh under `set -euo pipefail` -- which owns the strict mode).
#
# scripts/lib/deploy-session-touch.sh -- issue 1553 (E2E 48292428220, 9.12.2026): a fleet deploy restarts
# camera-box on every cambox, and the strih camera inputs repeat frames meanwhile (~50 underruns per
# JPEG XS camera input on strih-snv, 10:02:34-10:03:09). That is deliberate camera handling, the same
# class as the E2E's own burn-unit restarts (issue 1534's run touch), so the deploy records the byte
# range of the strih OBS log it handled the cameras in, through the SAME genlock_session_touch store
# the whole-session video gate reads (scripts/lib/genlock-session-continuity.sh).
#
#   deploy_session_touch begin|end RUN
#       begin right before the first cambox is stopped, end after the last camera-box / painter
#       restart. The home rig's strih box = obs-fleet `strih-snv` (DEPLOY_SESSION_TOUCH_STRIH overrides).
#       Fail-open, rc 0 on every path: an unreadable strih only WARNs, a deploy never fails on it.
#   deploy_session_touch_close_open
#       from deploy-fleet.sh's cleanup(): closes a range that `begin` opened and `end` never reached.

_DEPLOY_SESSION_TOUCH_LIB="${BASH_SOURCE[0]%/*}"
command -v genlock_session_touch >/dev/null 2>&1 || . "$_DEPLOY_SESSION_TOUCH_LIB/genlock-session-continuity.sh"
command -v obs_fleet_host >/dev/null 2>&1 || . "$_DEPLOY_SESSION_TOUCH_LIB/obs-fleet.sh"

DEPLOY_SESSION_TOUCH_OPEN=""

deploy_session_touch() {
  local op="${1-}" run="${2-}" host="${DEPLOY_SESSION_TOUCH_STRIH:-}"
  [ -n "$op" ] && [ -n "$run" ] || return 0
  [ -n "$host" ] || host="$(obs_fleet_host strih-snv 2>/dev/null)" || host=""
  if [ -z "$host" ]; then
    echo "WARNING: issue 1553: no home strih box in the obs fleet list -- the deploy's camera restarts are not recorded for the whole-session video gate" >&2
    return 0
  fi
  STRIH_PW="${STRIH_PW:-newlevel}" genlock_session_touch "$op" "$run" "$host" || true
  if [ "$op" = begin ]; then DEPLOY_SESSION_TOUCH_OPEN="$run"; else DEPLOY_SESSION_TOUCH_OPEN=""; fi
  return 0
}

deploy_session_touch_close_open() {
  [ -n "${DEPLOY_SESSION_TOUCH_OPEN:-}" ] || return 0
  deploy_session_touch end "$DEPLOY_SESSION_TOUCH_OPEN"
  return 0
}
