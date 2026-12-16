#!/usr/bin/env bash
# airuleset:script-ok watchdog must survive every per-pass failure and keep polling on the next
# timer tick (set -uo pipefail, not -e; .claude/rules/watchdog-common.md).
#
# scripts/cadence-alert-watchdog.sh -- #794: NON-60 SOURCE-CADENCE alert, DEV1-SIDE.
#
# WHY (#794, live 2026-07-17): a camera set to 50 fps feeding the 60 fps chain went undetected for
# weeks: no frame loss, but 5:6 pulldown judder, and every fps counter downstream reads the canvas rate.
# (BLIND SPOT: a grabber that pads 50->60 by DUPLICATION captures a clean 60 here.)
#
# SOURCE (issue 1567): each active camera's OWN page, http://<camera>:8896/video.json, over HTTP only.
# It used to tail the strih OBS log over ssh for the `NDI camN` audit lines. A standing dev1 watchdog
# never logs in to a broadcast box, and on the JPEG XS rig those lines are gone (every pass UNKNOWN).
#
# THE RATE = delta(capture_frames) / delta(capture_window_at): camera-box writes both at the same 5-s
# fold. NEVER a wall-clock divisor on this side (the issue-797 "phantom 50.1 fps"), and not the page's
# `read_at`: that is the moment of the request, up to 5 s after the counter last moved.
#
# One pass (systemd timer, every 5 min), per camera of the shared roster (capture_loss_decision.py):
#   OK       inside 60 +/- 3 fps (59.94 and a free-running 59.993 are healthy)
#   WRONG    outside it; 2 consecutive passes -> one page, again every ~30 min while it stands
#   UNKNOWN  no answer, no usable page, the first read, a program start / restart (another run_id or the
#            counter went back), a window under 60 s, nothing captured since -> never a page
#   SKIP     the camera is outside CAMERA_ACTIVE_SET (scripts/camera-set.sh) -> not read, never a page
# A camera that does not answer is the network-reach watchdog's job. One that ANSWERS without usable
# counters for ~2 h gets one "measurement is blind" warning, so the watchdog is never silently useless.
#
# Usage:
#   scripts/cadence-alert-watchdog.sh            # one pass: measure -> decide -> alert
#   scripts/cadence-alert-watchdog.sh --dry-run  # measure + decide + LOG only; never alert
#   scripts/cadence-alert-watchdog.sh --help
#
# Seams (tests / ops): CADENCE_CAMERAS ("camN|addr ..." instead of the roster), CADENCE_FETCH_CMD (run as
# `<cmd> <addr>`, its stdout replaces the curl), CADENCE_ALERT_STATE_FILE, AIRULESET_NOTIFY.
set -uo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=scripts/lib/obs-watchdog-decision.sh
. "$HERE/lib/obs-watchdog-decision.sh"
# shellcheck source=scripts/lib/watchdog-common.sh
. "$HERE/lib/watchdog-common.sh"
# shellcheck source=scripts/lib/cadence-health.sh
. "$HERE/lib/cadence-health.sh"
# shellcheck source=scripts/camera-set.sh
. "$HERE/camera-set.sh"
set +e

DRY_RUN=0
case "${1:-}" in
  --dry-run) DRY_RUN=1 ;;
  --help | -h)
    sed -n '5,34p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
    exit 0
    ;;
  "") : ;;
  *) echo "cadence-alert-watchdog: unknown arg '$1' (try --help)" >&2; exit 2 ;;
esac

# -- config -------------------------------------------------------------------------------------
# The page and the bound of every external call of a pass (their sum is the unit's TimeoutStartSec).
# shellcheck disable=SC2034  # read by scripts/lib/watchdog-common.sh
BUNDLE_PORT=8896
# shellcheck disable=SC2034  # read by scripts/lib/watchdog-common.sh
BUNDLE_PATH="/video.json"
# shellcheck disable=SC2034  # read by scripts/lib/watchdog-common.sh
CURL_TIMEOUT=5
DECIDE_TIMEOUT=10
ROSTER_TIMEOUT=30
NOTIFY_TIMEOUT=20
# The ONE reader of the camera page and of the camera roster, shared with the capture-loss pager.
DECIDE="$HERE/capture_loss_decision.py"

CADENCE_EXPECTED_FPS="${CADENCE_EXPECTED_FPS:-60}"
CADENCE_TOLERANCE_FPS="${CADENCE_TOLERANCE_FPS:-3}"     # WRONG outside [57,63]; 59.94 NTSC is in-band
CADENCE_MIN_WINDOW_S="${CADENCE_MIN_WINDOW_S:-60}"      # windows shorter than this -> UNKNOWN (noisy)
# CADENCE_MAX_WINDOW_S (default 21600 in the lib) caps a stale-prev window -> reseed, not a rate.

# 2-pass confirm before paging: one noisy window / transient must never page. A genuinely
# mis-configured camera stays wrong across the cadence.
CONFIRM_THRESHOLD="${CADENCE_ALERT_CONFIRM_THRESHOLD:-2}"
# ~30 min re-alert at the 5-min cadence (the ticket asks for a periodic repeat every ~30 min).
ALERT_THROTTLE_PASSES="${CADENCE_ALERT_THROTTLE_PASSES:-6}"
# A camera that answers with a page the rate cannot be read from stays UNKNOWN forever and never pages
# while the watchdog looks green. Warn ONCE past this many consecutive such passes (~2 h).
TAP_BROKEN_THRESHOLD="${CADENCE_TAP_BROKEN_THRESHOLD:-24}"

NOTIFY="${AIRULESET_NOTIFY:-$HOME/devel/airuleset/airuleset.py}"
REPO_SLUG="${CADENCE_ALERT_REPO:-zbynekdrlik/camera-box}"

STATE_DIR="${CADENCE_ALERT_STATE_DIR:-${XDG_RUNTIME_DIR:-/tmp}}"
_state_default="$STATE_DIR/camera-box-cadence-alert.state"
[ "$DRY_RUN" -eq 1 ] && _state_default="$STATE_DIR/camera-box-cadence-alert-dryrun.state"
# shellcheck disable=SC2034  # read by scripts/lib/watchdog-common.sh
STATE_FILE="${CADENCE_ALERT_STATE_FILE:-$_state_default}"

log() { printf '%s [cadence-alert-watchdog] %s\n' "$(date '+%Y-%m-%dT%H:%M:%S%z')" "$*" >&2; }

# require_tools -> non-zero (loud) when a tool is missing on dev1: it would read every camera as
# unreachable forever, a blind watchdog that still looks green.
require_tools() {
  local missing=() t
  for t in awk curl python3 timeout; do command -v "$t" >/dev/null 2>&1 || missing+=("$t"); done
  [ "${#missing[@]}" -eq 0 ] && return 0
  log "FATAL: required tool(s) not found on dev1: ${missing[*]} -- refusing to run"
  return 1
}

# field <sample-output> <key> -> the value of `key=` in capture_loss_decision.py's output.
field() { printf '%s\n' "$1" | sed -n "s/^$2=//p"; }

# send_alert <dedup-key> <body> -- the ONE notify call, bounded; a failure is logged, never fatal.
send_alert() {
  timeout "$NOTIFY_TIMEOUT" python3 "$NOTIFY" notify --body "$2" --dedup-key "$1" \
    >/dev/null 2>&1 || log "ALERT: airuleset.py notify failed (non-fatal)"
}

# Extract a `key=value` token from a cadence_measure_counter_fps line.
measure_field() {
  local line="$1" key="$2" tok
  for tok in $line; do
    case "$tok" in "${key}="*) printf '%s' "${tok#*=}"; return 0 ;; esac
  done
}

# -- per-camera decision ------------------------------------------------------------------------
# note_blind <cam> <key> <sample-state> -- count the passes the camera ANSWERED without usable counters.
note_blind() {
  local cam="$1" k="$2" blind
  if [ "$3" != INVALID ]; then
    write_state_field "unknown_${k}" 0
    write_state_field "tap_broken_${k}" 0
    return 0
  fi
  blind="$(read_state_field "unknown_${k}" 0)"
  case "$blind" in '' | *[!0-9]*) blind=0 ;; esac
  blind=$((blind + 1))
  write_state_field "unknown_${k}" "$blind"
  [ "$blind" -ge "$TAP_BROKEN_THRESHOLD" ] && [ "$(read_state_field "tap_broken_${k}" 0)" != 1 ] || return 0
  write_state_field "tap_broken_${k}" 1
  if [ "$DRY_RUN" -eq 1 ]; then
    log "[dry-run] WOULD alert: '$cam' answers without usable counters for $blind consecutive passes"
    return 0
  fi
  log "ALERT: firing Discord notification for '$cam' blind measurement"
  send_alert "cadence-tap-$cam" \
    "⚠️ kadencia kamery ($REPO_SLUG): meranie kadencie kamery '$cam' je SLEPÉ už $blind kontrol po sebe (kamera odpovedá, ale jej stránka nemá použiteľné počítadlá) — kontrola 60 fps pre túto kameru je vypnutá, kým sa to neopraví. Rieši Claude automaticky, ty nemusíš nič robiť."
}

# handle_camera <cam> <addr> <in_active_set 0|1>
handle_camera() {
  local source="$1" ip="$2" active="$3"
  local k body sample="" state="" why="" run frames epoch prev_frames="" prev_epoch="" measure fps window advanced verdict
  k="$(source_key "$source")"
  if [ "$active" = 1 ]; then
    if body="$(fetch_bundle_json "$ip" CADENCE_FETCH_CMD)"; then
      sample="$(printf '%s' "$body" | timeout "$DECIDE_TIMEOUT" python3 "$DECIDE" sample --cam "$source")"
      state="$(field "$sample" state)"
      state="${state:-INVALID}"
      why="$(field "$sample" why)"
      note_blind "$source" "$k" "$state"
    else
      state=UNREACHABLE
    fi
  fi
  run="$(field "$sample" run)"; frames="$(field "$sample" frames)"; epoch="$(field "$sample" epoch)"
  # Another run = the program restarted: its counter has nothing to do with the kept one.
  if [ "$(read_state_field "run_${k}" "")" = "$run" ]; then
    prev_frames="$(read_state_field "frames_${k}" "")"
    prev_epoch="$(read_state_field "epoch_${k}" "")"
  fi
  measure="$(cadence_measure_counter_fps "$prev_epoch" "$prev_frames" "$epoch" "$frames")"
  fps="$(measure_field "$measure" fps)"
  window="$(measure_field "$measure" window_s)"
  advanced="$(measure_field "$measure" advanced)"
  verdict="$(cadence_classify "$fps" "$window" "$advanced" \
    "$CADENCE_EXPECTED_FPS" "$CADENCE_TOLERANCE_FPS" "$CADENCE_MIN_WINDOW_S" "$active" 1)"
  log "$source ($ip): page=${state:-<not read>}${why:+ ($why)} frames=${prev_frames:-<none>}->${frames:-<none>} fps=${fps:-<n/a>} win=${window:-<n/a>} -> $verdict"

  # Only a usable sample becomes the new base: a failed read keeps the last good one.
  if [ "$state" = OK ]; then
    write_state_field "run_${k}" "$run"
    write_state_field "frames_${k}" "$frames"
    write_state_field "epoch_${k}" "$epoch"
  fi

  # OK cadence -> recovery path (fire one recovery ping if we had paged), clear throttle.
  if [ "$verdict" = "OK" ]; then
    local was_alerted recover
    was_alerted="$(read_state_field "alerted_${k}" 0)"
    recover="$(cadence_recovery_decision "$was_alerted" 1 | sed -n 's/^recover=//p')"
    if [ "$recover" = "1" ]; then
      if [ "$DRY_RUN" -eq 1 ]; then
        log "[dry-run] WOULD send recovery: '$source' cadence back to ~$CADENCE_EXPECTED_FPS"
      else
        log "RECOVERY: '$source' cadence OK again (~${CADENCE_EXPECTED_FPS} fps) -- machine-channel only (#1206: recovery is not a phone ping)"
      fi
      write_state_field "alerted_${k}" 0
    fi
    clear_source_throttle "$k"
    return 0
  fi

  # Only WRONG feeds the confirm counter; UNKNOWN / SKIP reset it (a broken streak must restart).
  local is_wrong=0
  [ "$verdict" = "WRONG" ] && is_wrong=1
  local prev_confirm decision confirm act
  prev_confirm="$(read_state_field "confirm_${k}" 0)"
  decision="$(obs_watchdog_confirm "$prev_confirm" "$is_wrong" "$CONFIRM_THRESHOLD")"
  confirm="$(printf '%s\n' "$decision" | sed -n 's/^confirm=//p')"
  act="$(printf '%s\n' "$decision" | sed -n 's/^act=//p')"
  write_state_field "confirm_${k}" "${confirm:-0}"

  if [ "$verdict" != "WRONG" ]; then
    log "'$source' $verdict this pass -- not a wrong cadence, holding"
    return 0
  fi
  log "'$source' confirm=$prev_confirm -> $confirm act=$act (threshold=$CONFIRM_THRESHOLD)"
  if [ "${act:-0}" != "1" ]; then
    log "'$source' WRONG cadence this pass but not yet CONFIRMED across $CONFIRM_THRESHOLD passes -- holding"
    return 0
  fi

  # CONFIRMED wrong -> latch the recovery flag, then throttle-dedup on a STABLE signature (the source
  # + the rounded fps, so a held wrong rate throttles to ~30 min while a shift to a DIFFERENT wrong
  # rate re-alerts fresh).
  write_state_field "alerted_${k}" 1
  local sig_fps show_fps current_sig prior_sig prior_passes throttle_out alert_now new_sig new_passes detail
  sig_fps="$(LC_ALL=C awk -v f="$fps" 'BEGIN{printf "%d", f + 0.5}')"
  show_fps="$(LC_ALL=C awk -v f="$fps" 'BEGIN{printf "%.1f", f + 0}')"
  current_sig="wrong:${k}:${sig_fps}"
  prior_sig="$(read_state_field "alert_sig_${k}" "")"
  prior_passes="$(read_state_field "alert_passes_${k}" 0)"
  throttle_out="$(obs_watchdog_alert_throttle "$current_sig" "$prior_sig" "$prior_passes" "$ALERT_THROTTLE_PASSES")"
  alert_now="$(printf '%s\n' "$throttle_out" | sed -n 's/^alert_now=//p')"
  new_sig="$(printf '%s\n' "$throttle_out" | sed -n 's/^new_sig=//p')"
  new_passes="$(printf '%s\n' "$throttle_out" | sed -n 's/^new_passes=//p')"
  write_state_field "alert_sig_${k}" "$new_sig"
  write_state_field "alert_passes_${k}" "$new_passes"

  detail="$(cadence_alert_detail "$source" "$show_fps" "$CADENCE_EXPECTED_FPS")"

  if [ "$DRY_RUN" -eq 1 ]; then
    log "[dry-run] WOULD alert: '$source' CONFIRMED wrong cadence ($detail) alert_now=$alert_now"
    return 0
  fi
  if [ "${alert_now:-0}" = "1" ]; then
    log "ALERT: firing Discord notification for '$source' wrong cadence"
    send_alert "cadence-$source" \
      "🚨 kadencia kamery ($REPO_SLUG): **$detail**. Potvrdené počas ${CONFIRM_THRESHOLD} po sebe idúcich kontrol, kamera odpovedá — kamera je zrejme prepnutá mimo 60 fps. Potrebný zásah — skontroluj a prepni kameru späť na 60 fps."
  else
    log "ALERT: suppressed by throttle (pass ${prior_passes}/${ALERT_THROTTLE_PASSES})"
  fi
}

main() {
  local cameras pair cam ip active
  log "pass start (dry_run=$DRY_RUN, expected=${CADENCE_EXPECTED_FPS}±${CADENCE_TOLERANCE_FPS} fps, active='$CAMERA_ACTIVE_SET')"
  require_tools || { log "pass end (aborted: missing required tools)"; return 3; }
  cameras="${CADENCE_CAMERAS:-$(timeout "$ROSTER_TIMEOUT" python3 "$DECIDE" roster)}"
  if [ -z "$cameras" ] || [ -z "$CAMERA_ACTIVE_SET" ]; then
    log "FATAL: no camera roster or no active set (scripts/strih-boxes facts / camera-set.sh) -- nothing graded"
    return 3
  fi
  for pair in $cameras; do
    cam="${pair%%|*}"; ip="${pair##*|}"
    case " $CAMERA_ACTIVE_SET " in *" $cam "*) active=1 ;; *) active=0 ;; esac
    handle_camera "$cam" "$ip" "$active"
  done
  log "pass end"
}

# Run only when EXECUTED (systemd/CLI). Sourcing (tests) only defines the functions above.
if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
  main
fi
