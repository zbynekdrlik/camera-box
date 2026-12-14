#!/usr/bin/env bash
# scripts/capture-loss-alert-watchdog.sh -- see the extended header below.
set -euo pipefail
#
# scripts/capture-loss-alert-watchdog.sh -- issue 1592: dev1-side pager for camera frames lost at a
# cambox INPUT (HDMI -> grabber -> V4L2), per camera, per 10-min window, only when non-zero.
#
# WHY (owner 12.12.2026, after the Poprad concert): cam1 lost 7, cam3 21 and cam4 (the Teradek) 65
# captured frames during the production -- corrupted / dropped V4L2 buffers while the camera's HDMI
# input re-synced. Each camera counted them on its `:8896/video.json` (`capture_lost` /
# `capture_dropped` / `capture_corrupted`) and nobody read them until the next day. Owner: a live loss
# must be seen DURING the service, and only a window with a loss may page (no flood).
#
# One pass (systemd timer, every 10 min): for every camera a venue fact file lists, both venues, at its
# dev1 address (scripts/capture_loss_decision.py roster = dantesync_fleet.camera_rows, the one reader),
# read the camera's page over HTTP ONLY (never ssh: a cambox login writes its persistent journal, and
# issue 1567 takes the periodic logins away) and grade it with the pure capture_loss_decision.py
# against the base read kept in the state file:
#   LOSS       capture_dropped / capture_corrupted grew since the base -> ONE Slovak page line
#   CLEAN      neither grew (capture_lost alone grows on a healthy camera's slot crossing) -> silent
#   SETTLING   a read in the first 60 s of a camera-box start (a start is not counted) -> no base
#   BASELINE / RESTART / REBASE (first read, a camera-box restart, a counter that went back)
#                                            -> a new base, never a page
#   UNREACHABLE / INVALID (no page, another node, no counters) -> logged, the base kept, never a page
# The base moves every pass, so each page covers exactly the window since the previous good read.
#
# DELIVERY: the airuleset `page:` class (`page:capture-loss-<cam>:<bucket>`, the one class the owner's
# phone policy lets through), time-bucketed by the shared watchdog_notify_key (REPING_INTERVAL_S,
# default 600 s): each 10-min window with a loss is a fresh page. PRODUCTION-CRITICAL class (allowlisted
# in tests/python/test_notify_dedup_key_sweep_1206.py). DETECTION ONLY -- no auto-action.
#
# Usage:
#   scripts/capture-loss-alert-watchdog.sh            # one pass: fetch -> decide -> page
#   scripts/capture-loss-alert-watchdog.sh --dry-run  # fetch + decide + LOG only (own state file)
#   scripts/capture-loss-alert-watchdog.sh --help
#
# Seams (tests / ops): CAPTURE_LOSS_CAMERAS ("camN|addr ..." instead of the roster),
# CAPTURE_LOSS_FETCH_CMD (run as `<cmd> <addr>`, its stdout replaces the curl), CAPTURE_LOSS_NOW_EPOCH,
# CAPTURE_LOSS_ALERT_STATE_FILE, CAPTURE_LOSS_DECIDE, AIRULESET_NOTIFY.

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=scripts/lib/obs-watchdog-decision.sh
. "$HERE/lib/obs-watchdog-decision.sh"
# shellcheck source=scripts/lib/watchdog-common.sh
. "$HERE/lib/watchdog-common.sh"
# A watchdog must SURVIVE every per-pass failure and keep polling on the next timer tick, so the
# pass runs with -e OFF (the family convention, .claude/rules/watchdog-common.md). The
# `set -euo pipefail` above satisfies the new-.sh script-failure-policy check.
set +e
set -uo pipefail

DRY_RUN=0
case "${1:-}" in
  --dry-run) DRY_RUN=1 ;;
  --help | -h)
    sed -n '5,39p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
    exit 0
    ;;
  "") : ;;
  *) echo "capture-loss-alert-watchdog: unknown arg '$1' (try --help)" >&2; exit 2 ;;
esac

# _positive VALUE DEFAULT -> VALUE when it is a positive whole number (read base 10), else DEFAULT
# (`timeout 0` / `--max-time 0` is no bound).
_positive() {
  case "${1-}" in
    '' | *[!0123456789]*) printf '%s' "$2" ;;
    *) if [ "$((10#$1))" -gt 0 ]; then printf '%s' "$((10#$1))"; else printf '%s' "$2"; fi ;;
  esac
}

# -- config (all env-overridable) ---------------------------------------------------------------
# shellcheck disable=SC2034  # read by scripts/lib/watchdog-common.sh
BUNDLE_PORT="$(_positive "${CAPTURE_LOSS_PORT:-}" 8896)"   # camera-box CAMERA_BOX_VIDEO_STATS_PORT
# shellcheck disable=SC2034  # read by scripts/lib/watchdog-common.sh
BUNDLE_PATH="/video.json"
# shellcheck disable=SC2034  # read by scripts/lib/watchdog-common.sh
CURL_TIMEOUT="$(_positive "${CAPTURE_LOSS_CURL_TIMEOUT:-}" 5)"
DECIDE_TIMEOUT="$(_positive "${CAPTURE_LOSS_DECIDE_TIMEOUT:-}" 10)"
ROSTER_TIMEOUT="$(_positive "${CAPTURE_LOSS_ROSTER_TIMEOUT:-}" 30)"
NOTIFY_TIMEOUT="$(_positive "${CAPTURE_LOSS_NOTIFY_TIMEOUT:-}" 20)"

DECIDE="${CAPTURE_LOSS_DECIDE:-$HERE/capture_loss_decision.py}"
NOTIFY="${AIRULESET_NOTIFY:-$HOME/devel/airuleset/airuleset.py}"

STATE_DIR="${CAPTURE_LOSS_ALERT_STATE_DIR:-${XDG_STATE_HOME:-$HOME/.local/state}/camera-box}"
_state_default="$STATE_DIR/capture-loss-alert.state"
[ "$DRY_RUN" -eq 1 ] && _state_default="$STATE_DIR/capture-loss-alert-dryrun.state"
# shellcheck disable=SC2034  # read by scripts/lib/watchdog-common.sh
STATE_FILE="${CAPTURE_LOSS_ALERT_STATE_FILE:-$_state_default}"

log() { printf '%s [capture-loss-alert-watchdog] %s\n' "$(date '+%Y-%m-%dT%H:%M:%S%z')" "$*" >&2; }

# field <analyze-output> <key> -> the value of `key=` in the decision's key=value output.
field() { printf '%s\n' "$1" | sed -n "s/^$2=//p"; }

# fire_page <cam> <now_epoch> <text> -- the ONE page seam: the airuleset page: class, time-bucketed by
# the shared helper (watchdog_notify_key stays on the notify line, the #1206 sweep checks it). Bounded by
# NOTIFY_TIMEOUT; rc 1 when the page was not sent (the caller then keeps the old base).
fire_page() {
  local cam="$1" now="$2" text="$3"
  if [ "$DRY_RUN" -eq 1 ]; then
    log "[dry-run] WOULD page (page:capture-loss-${cam}): $text"
    return 0
  fi
  log "PAGE: capture loss on $cam"
  timeout "$NOTIFY_TIMEOUT" python3 "$NOTIFY" notify --body "$text" --dedup-key "page:capture-loss-${cam}:$(watchdog_notify_key "capture-loss-${cam}" "$now")" \
    >/dev/null 2>&1 && return 0
  log "PAGE: airuleset.py notify failed for $cam -- the base is kept, the next pass pages this loss again"
  return 1
}

# handle_camera <cam> <addr> <now_epoch> -- one camera: fetch -> decide -> page -> keep the new base
# (a LOSS moves the base only once its page was sent, so a failed notify never drops the loss).
handle_camera() {
  local cam="$1" ip="$2" now="$3" body reachable out verdict k sent=1
  if body="$(fetch_bundle_json "$ip" CAPTURE_LOSS_FETCH_CMD)"; then reachable=1; else reachable=0; body=""; fi
  out="$(printf '%s' "$body" | timeout "$DECIDE_TIMEOUT" python3 "$DECIDE" analyze --cam "$cam" \
    --reachable "$reachable" --now "$now" \
    --base-run "$(read_state_field "capture-loss_run_${cam}" "")" \
    --base-lost "$(read_state_field "capture-loss_lost_${cam}" "")" \
    --base-dropped "$(read_state_field "capture-loss_dropped_${cam}" "")" \
    --base-corrupted "$(read_state_field "capture-loss_corrupted_${cam}" "")" \
    --base-epoch "$(read_state_field "capture-loss_epoch_${cam}" "")" 2>/dev/null)"
  verdict="$(field "$out" verdict)"
  log "$cam ($ip): verdict=${verdict:-<none>} lost=+$(field "$out" lost) dropped=+$(field "$out" dropped) corrupted=+$(field "$out" corrupted) $(field "$out" why)"
  if [ "$verdict" = LOSS ]; then
    fire_page "$cam" "$now" "$(field "$out" page)" || sent=0
  fi
  if [ "$(field "$out" keep)" = "0" ] && [ "$sent" -eq 1 ]; then
    for k in run lost dropped corrupted epoch; do
      write_state_field "capture-loss_${k}_${cam}" "$(field "$out" "next_${k}")"
    done
  fi
  case "$verdict" in
    LOSS) : ;;
    CLEAN) [ "$(field "$out" lost)" = "0" ] || log "$cam: capture_lost grew alone (a starvation repeat at a slot crossing) -- no page" ;;
    BASELINE) : ;;
    SETTLING) log "$cam: read within the first 60 s of a camera-box start -- no base yet, no page" ;;
    RESTART) log "$cam: camera-box restarted (a new run) -- new base, no page" ;;
    REBASE) log "$cam: a counter went back on the same run -- new base, no page" ;;
    UNREACHABLE) log "$cam: :$BUNDLE_PORT$BUNDLE_PATH not readable -- base kept, no page" ;;
    INVALID) log "$cam: not its usable counter page -- base kept, no page" ;;
    *) log "$cam: the decision gave no verdict -- base kept, no page" ;;
  esac
}

# require_tools -> non-zero (loud) without curl / python3 / the decision module: a silent pass would
# leave a real loss unpaged.
require_tools() {
  local missing=() t
  for t in curl python3 timeout; do command -v "$t" >/dev/null 2>&1 || missing+=("$t"); done
  if [ "${#missing[@]}" -gt 0 ]; then
    log "FATAL: required tool(s) not found on dev1: ${missing[*]} -- refusing to run"
    return 1
  fi
  if [ ! -r "$DECIDE" ]; then
    log "FATAL: decision module not readable: $DECIDE -- refusing to run (fix CAPTURE_LOSS_DECIDE)"
    return 1
  fi
  return 0
}

main() {
  local cameras pair cam ip now
  log "pass start (dry_run=$DRY_RUN, state=$STATE_FILE)"
  require_tools || { log "pass end (aborted: missing required tools)"; return 3; }
  cameras="${CAPTURE_LOSS_CAMERAS:-}"
  if [ -z "$cameras" ]; then
    if ! cameras="$(timeout "$ROSTER_TIMEOUT" python3 "$DECIDE" roster)" || [ -z "$cameras" ]; then
      log "FATAL: the camera roster could not be read (scripts/strih-boxes facts / camera-set.sh) -- nothing graded"
      return 3
    fi
  fi
  mkdir -p "$(dirname "$STATE_FILE")" 2>/dev/null || true
  now="${CAPTURE_LOSS_NOW_EPOCH:-$(date +%s)}"
  for pair in $cameras; do
    cam="${pair%%|*}"; ip="${pair##*|}"
    if [ -z "$cam" ] || [ -z "$ip" ] || [ "$cam" = "$pair" ]; then
      log "skipping a malformed roster entry '$pair' (want camN|addr)"
      continue
    fi
    handle_camera "$cam" "$ip" "$now"
  done
  log "pass end"
}

# Run only when EXECUTED (systemd/CLI). Sourcing (tests) only defines the functions above.
if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
  main
fi
