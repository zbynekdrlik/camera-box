#!/usr/bin/env bash
# airuleset:script-ok watchdog must survive every per-pass failure and keep polling on the next
# timer tick -- same convention as scripts/avsync-heartbeat-alert-watchdog.sh (set -uo pipefail, not -e).
#
# scripts/avsync-lineup-alert-watchdog.sh -- #813 measurement A/V-sync LINE GO/NO-GO + liveness alarm,
# DEV1-SIDE. Two modes over ONE gather + the ONE pure decider scripts/avsync_lineup.py:
#
#   (default)  run-time liveness pass: read the stream box heartbeat + the stream's outputActive,
#              decide via avsync_lineup.py liveness (BOUND TO stream state), and -- only when the
#              stream is LIVE and the line is NO-GO -- fire a Discord alert through the SAME
#              scripts/lib/obs-watchdog-decision.sh confirm/throttle + airuleset.py notify path the
#              #391/#812 siblings use (never a second alerting mechanism).
#   --assert   one-shot pre-event GO/NO-GO of the whole measurement line: FRESH heartbeat + VALID
#              last reading + the dev1 forwarder/alert timers active + a REAL Discord test-ping
#              delivered (HTTP 200). Prints a one-line GO/NO-GO, exits 0/1, and on NO-GO fires a loud
#              alert BEFORE the event so a dead line is caught at ~08:00, not 7h later at the E2E.
#
# WHY (#813): the existing scripts/avsync-heartbeat-alert-watchdog.sh alarms on heartbeat STALENESS
# only, and UNCONDITIONALLY -- so (a) it would NOT have paged the 2026-08-17 silent-audio incident
# (the heartbeat stayed FRESH; only the CONTENT died -> "measured: unknown, candidates: 0"), and (b)
# a plain stale-log alarm can't tell a legitimately-off box from a dead watchdog during a live event.
# This watchdog closes both gaps by reading the SAME on-box heartbeat + the stream's outputActive and
# routing the whole judgment through the pure avsync_lineup.py decider -- no fourth measurement path.
#
# issue 1441: both modes cover EVERY venue of the venue table (scripts/lib/avsync-venues.sh -- snv,
# pp): each venue's own dev2 heartbeat, its stream box's outputActive (the OBS-WS host from the table),
# per-venue state/dedup keys (avsync-<venue>-...), the venue named in every page. A venue whose
# stream box is away is AWAY (nothing read, never a page).
#
# Usage:
#   scripts/avsync-lineup-alert-watchdog.sh                # one run-time liveness pass
#   scripts/avsync-lineup-alert-watchdog.sh --assert       # one-shot pre-event GO/NO-GO (exit 0/1)
#   scripts/avsync-lineup-alert-watchdog.sh --dry-run      # gather + decide + LOG only; never alert
#   scripts/avsync-lineup-alert-watchdog.sh --assert --dry-run
#   scripts/avsync-lineup-alert-watchdog.sh --help
set -uo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=scripts/lib/obs-watchdog-decision.sh
. "$HERE/lib/obs-watchdog-decision.sh"
# shellcheck source=scripts/lib/watchdog-common.sh
. "$HERE/lib/watchdog-common.sh"
# shellcheck source=scripts/lib/avsync-heartbeat.sh
. "$HERE/lib/avsync-heartbeat.sh"
# shellcheck source=scripts/lib/avsync-venues.sh
. "$HERE/lib/avsync-venues.sh"
# shellcheck source=scripts/lib/rig-mode-state.sh
. "$HERE/lib/rig-mode-state.sh"
# shellcheck source=scripts/lib/avsync-production.sh
. "$HERE/lib/avsync-production.sh"
# avsync-heartbeat.sh sets `-e` for ITS OWN sourcing safety, and that `-e` LEAKS into this caller
# (source runs in the same shell). `set -uo pipefail` alone does NOT clear it (it only turns options
# ON), so we EXPLICITLY `set +e` -- otherwise a `var="$(decider)"` assignment where the decider
# legitimately exits non-zero (a preflight NO-GO, exit 1) would abort the whole pass at the
# ASSIGNMENT, before the verdict is ever printed (ci-testing-gotchas.md's leaked-`set -e` trap). This
# watchdog must survive a bad pass and keep polling on the next timer tick (see the header).
set +e -uo pipefail
# issue 1441: derive the venue table once for this pass (every accessor below reuses it).
avsync_venue_table_load

MODE="liveness"
DRY_RUN=0
while [ "$#" -gt 0 ]; do
  case "$1" in
    --assert) MODE="assert" ;;
    --dry-run) DRY_RUN=1 ;;
    --help|-h)
      sed -n '5,35p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
      exit 0
      ;;
    *) echo "avsync-lineup-alert-watchdog: unknown arg '$1' (try --help)" >&2; exit 2 ;;
  esac
  shift
done

# ── config (all env-overridable) ─────────────────────────────────────────────
# #1331: the shared lib's stream-fallback ssh prefix reads STREAM_USER/STREAM_PW/STREAM_IP directly
# (normalize them here; the old *_SSH aliases were retired when the inline sshpass call moved into
# avsync_heartbeat_ssh_prefix_argv). issue 1441: the retired Windows path measured SNV on SNV's
# stream box -- its address comes from the venue table; each venue's OBS-WS host does too.
STREAM_IP="${STREAM_IP:-$(avsync_venue_host "$AVSYNC_LEGACY_HEARTBEAT_VENUE" 2>/dev/null || true)}"
STREAM_USER="${STREAM_USER:-newlevel}"
STREAM_PW="${STREAM_PW:-newlevel}"
# run-time staleness window: 20 min (the ticket's operator-tolerable event window). The pure decider
# defaults to the same values; passing them explicitly keeps this script the single knob surface.
STALE_S="${AVSYNC_LINEUP_STALE_S:-1200}"
PREFLIGHT_STALE_S="${AVSYNC_LINEUP_PREFLIGHT_STALE_S:-300}"
CONFIRM_THRESHOLD="${AVSYNC_LINEUP_CONFIRM_THRESHOLD:-1}"
ALERT_THROTTLE_PASSES="${AVSYNC_LINEUP_ALERT_THROTTLE_PASSES:-12}"   # ~1h at the 5-min cadence

# #1331 offset ALERT arm thresholds (env-overridable; the pure decider carries the same defaults --
# passing them explicitly keeps this script the single knob surface, like STALE_S above).
#   OFFSET_ALARM_MS   -- |offset| at/above which a CONFIDENT reading pages during a live stream
#                        (mirrors av_sync_measure.py --threshold-ms default=30, owner ruling 17.9.2026 / issue 1333).
#   OFFSET_CONF_FLOOR -- SyncNet confidence below which a verdict is unreliable and NEVER pages
#                        (mirrors av_sync_measure.py CONF_MIN=4.0; healthy pinned-asset baseline ~8).
OFFSET_ALARM_MS="${AVSYNC_LINEUP_OFFSET_ALARM_MS:-30}"
OFFSET_CONF_FLOOR="${AVSYNC_LINEUP_OFFSET_CONF_FLOOR:-4.0}"

# stream OBS WebSocket (for the outputActive read via obs_phase2.py stream-status). A missing/wrong
# password just makes the read fail -> stream state UNKNOWN -> SUPPRESSED (fail-safe: never a false
# page, and the network-reach/obs-liveness watchdogs own "OBS unreachable"). issue 1441: the host is
# each venue's stream box from the venue table (avsync_venue_ws_host), read per venue in the loop.
# The stream box OBS-WS requires a password; the repo-standard env is OBS_WS_PASSWORD (rig-mode.sh's
# convention). Defaulting to it (NOT an empty string) is what keeps the stream-state read from
# silently failing -> None -> SUPPRESSED every pass -> a permanently-inert alarm (the #3 review
# finding). `--assert` additionally FAILS if the read comes back None, so a mis-set password is caught
# before the event rather than muting the alarm during it.
STREAM_OBS_WS_PW="${STREAM_OBS_WS_PW:-${OBS_WS_PASSWORD:-${OBS_PASSWORD:-}}}"
OBS_PHASE2="${AVSYNC_LINEUP_OBS_PHASE2:-$HERE/obs_phase2.py}"

# issue 1553: every external call of a pass is bounded, so the pass (a serial loop over the venues)
# always ends inside the unit's TimeoutStartSec. ssh's ConnectTimeout bounds only the connect, never a
# read that hangs after it; obs_phase2's own bounds allow a 10 s connect + a 60 s op. A killed pass is
# a failed unit AND a pass that pages nothing (8.12.2026 16:46). A bound read that times out reads
# exactly like an unreachable one (empty heartbeat / stream state null), never a false page. A value
# that is not a positive whole number falls back (GNU `timeout 0` = no bound).
SSH_TIMEOUT="${AVSYNC_LINEUP_SSH_TIMEOUT:-15}"       # the dev2 heartbeat read (s)
OBS_WS_TIMEOUT="${AVSYNC_LINEUP_OBS_WS_TIMEOUT:-15}" # the stream-status OBS-WS read (s)
DECIDE_TIMEOUT="${AVSYNC_LINEUP_DECIDE_TIMEOUT:-5}"  # the local decider (s)
NOTIFY_TIMEOUT="${AVSYNC_LINEUP_NOTIFY_TIMEOUT:-20}" # one airuleset notify (s)
[[ $SSH_TIMEOUT =~ ^[123456789][0123456789]{0,3}$ ]] || SSH_TIMEOUT=15
[[ $OBS_WS_TIMEOUT =~ ^[123456789][0123456789]{0,3}$ ]] || OBS_WS_TIMEOUT=15
[[ $DECIDE_TIMEOUT =~ ^[123456789][0123456789]{0,3}$ ]] || DECIDE_TIMEOUT=5
[[ $NOTIFY_TIMEOUT =~ ^[123456789][0123456789]{0,3}$ ]] || NOTIFY_TIMEOUT=20

LINEUP_DECIDER="${AVSYNC_LINEUP_DECIDER:-$HERE/avsync_lineup.py}"
NOTIFY="${AIRULESET_NOTIFY:-$HOME/devel/airuleset/airuleset.py}"
REPO_SLUG="${AVSYNC_LINEUP_REPO:-zbynekdrlik/camera-box}"

# the dev1-side alert timers that must be ACTIVE for an alarm to reach the phone during the event
# (the --assert "forwarder bezi na dev1" check). Space-separated; ALL must be is-active.
FORWARDER_UNITS="${AVSYNC_LINEUP_FORWARDER_UNITS:-avsync-lineup-alert-watchdog.timer avsync-heartbeat-alert-watchdog.timer}"
SYSTEMCTL="${AVSYNC_LINEUP_SYSTEMCTL:-systemctl}"

# Discord test-ping (--assert). Same env-file + bot-API shape as scripts/avsync-heartbeat-alert-
# watchdog.sh's post_discord_verdict (never a second convention); only channel/thread IDs committed.
DISCORD_ENV_FILE="${AVSYNC_DISCORD_ENV:-$HOME/.claude/channels/discord/.env}"
DISCORD_THREAD_ID="${AVSYNC_DISCORD_THREAD_ID:-1373592666733940816}"   # alerts-snv thread

STATE_DIR="${AVSYNC_LINEUP_STATE_DIR:-${XDG_RUNTIME_DIR:-/tmp}}"
# shellcheck disable=SC2034  # read by scripts/lib/watchdog-common.sh
STATE_FILE="${AVSYNC_LINEUP_STATE_FILE:-$STATE_DIR/camera-box-avsync-lineup.state}"

log() { printf '%s [avsync-lineup-alert-watchdog] %s\n' "$(date '+%Y-%m-%dT%H:%M:%S%z')" "$*" >&2; }

# issue 1441: the venue a pass is working on (set by the venue loop), its label (`SNV`, `PP`), its
# stream box and that box's OBS-WS host.
VENUE=""
VENUE_LABEL=""
VENUE_BOX=""
STREAM_OBS_WS_HOST=""
VENUE_PRODUCTION="unknown"

# select_venue VENUE -> set the VENUE_* globals; rc 1 (logged) when the table has no stream box for it.
select_venue() {
  VENUE="$1"
  VENUE_LABEL="$(avsync_venue_label "$VENUE")"
  VENUE_BOX="$(avsync_venue_box "$VENUE")" || { log "ERROR: $VENUE: no stream box in the venue table -- skipped"; return 1; }
  STREAM_OBS_WS_HOST="$(avsync_venue_ws_host "$VENUE")" || return 1
  return 0
}

# home_venues -> the venues this pass grades, one per line: every selected venue whose stream box is
# home (issue 1001 doctrine: an away traveling box is AWAY -- nothing read, never a page).
# A table that would watch less than it must is LOGGED here; the heartbeat watchdog pages it (one page).
home_venues() {
  local v box problem
  problem="$(avsync_venue_table_problem "$(avsync_heartbeat_host)")"
  [ -z "$problem" ] || log "ERROR: venue table: $problem"
  for v in $(avsync_watchdog_venues "$(avsync_heartbeat_host)"); do
    box="$(avsync_venue_box "$v")" || continue
    if obs_fleet_poll_now "$box"; then
      printf '%s\n' "$v"
    else
      log "$v: AWAY (stream box $box is not home) -- skipped, never a page"
    fi
  done
  return 0
}

# #813 (#6): fail LOUD by name if a hard dependency is missing. Without this the run-time liveness
# pass fails OPEN on a tooling gap (a missing jq -> empty facts -> the decider's json.load errors,
# swallowed by 2>/dev/null -> action="" -> no alarm AND the pending state is reset). A dev1 watchdog
# must never silently mute itself because a dependency is absent (mirrors the sibling dev1
# watchdogs' require_tools discipline).
require_tools() {
  local t missing=""
  for t in "$@"; do command -v "$t" >/dev/null 2>&1 || missing="$missing $t"; done
  if [ -n "$missing" ]; then
    log "FATAL: missing required tool(s):$missing -- refusing to run (a missing dependency must fail LOUD, never silently mute the alarm)"
    exit 3
  fi
}

# ── gather: the stream box heartbeat (reuse the shared probe/parse lib) ──────
HEARTBEAT_EPOCH=""
HEARTBEAT_STATUS=""
gather_heartbeat() {
  local probe_out watchdog_segment
  # #1331: transport + remote read command from the shared lib, selected by AVSYNC_HEARTBEAT_HOST
  # (default "dev2" Linux GPU measurer, key auth, no sshpass; "stream" keeps the Windows path). This
  # watchdog only ever reads the WATCHDOG segment (the lineup line), so dev2's absent vlc leg is a
  # non-issue here.
  local -a pfx=()
  mapfile -t pfx < <(avsync_heartbeat_ssh_prefix_argv)
  if [ "${#pfx[@]}" -eq 0 ]; then
    log "ERROR: unknown AVSYNC_HEARTBEAT_HOST='$(avsync_heartbeat_host)' -- no probe transport"
    HEARTBEAT_EPOCH=""; HEARTBEAT_STATUS=""
    return 0
  fi
  # issue 1441: dev2 reads VENUE's own heartbeat file (the retired stream host keeps its fixed path).
  # (the legacy venue falls back to the old single file a not-yet-upgraded dev2 still writes)
  probe_out="$(timeout "$SSH_TIMEOUT" "${pfx[@]}" "$(avsync_heartbeat_remote_cmd "" \
    "$(avsync_venue_dev2_heartbeat_remote_path "$VENUE")" \
    "$(avsync_venue_dev2_legacy_heartbeat_remote_path "$VENUE")")" 2>/dev/null || true)"
  watchdog_segment="$(avsync_heartbeat_extract_segment "$probe_out" watchdog)"
  HEARTBEAT_EPOCH="$(avsync_heartbeat_last_epoch "$watchdog_segment")"
  HEARTBEAT_STATUS="$(avsync_heartbeat_last_status "$watchdog_segment")"
}

# ── gather: the stream's outputActive (reuse obs_phase2.py stream-status) ────
# -> STREAM_ACTIVE_JSON is a JSON literal: true / false / null (unknown). obs_phase2 prints
# "active=True path=" / "active=False path="; an unreachable OBS-WS (no line / non-zero) -> null.
STREAM_ACTIVE_JSON="null"
gather_stream_state() {
  local out active
  STREAM_ACTIVE_JSON="null"
  local args=(stream-status --host "$STREAM_OBS_WS_HOST")
  [ -n "$STREAM_OBS_WS_PW" ] && args+=(--password "$STREAM_OBS_WS_PW")
  out="$(timeout "$OBS_WS_TIMEOUT" python3 "$OBS_PHASE2" "${args[@]}" 2>/dev/null || true)"
  active="$(printf '%s\n' "$out" | sed -n 's/^active=\([A-Za-z0-9]*\).*/\1/p' | tail -1)"
  case "$active" in
    True|true|1)  STREAM_ACTIVE_JSON="true" ;;
    False|false|0) STREAM_ACTIVE_JSON="false" ;;
    *) STREAM_ACTIVE_JSON="null" ;;
  esac
}

# epoch as a JSON literal (an int, or null when the heartbeat never parsed) -- fail-CLOSED matches
# the decider's own "None epoch = not fresh".
epoch_json() {
  case "$HEARTBEAT_EPOCH" in
    ''|*[!0-9]*) printf 'null' ;;
    *) printf '%s' "$HEARTBEAT_EPOCH" ;;
  esac
}

# ── state (same key=value shape as the #391/#812 siblings) ───────────────────
# write_state_field lives in scripts/lib/watchdog-common.sh. This read_state_field stays here and
# overrides the lib's copy (it declares `v` in its first `local`, so its code is not the lib's).
# ── Discord test-ping for --assert (returns the HTTP code on stdout) ─────────
read_discord_env_field() {
  local key="$1"
  [ -f "$DISCORD_ENV_FILE" ] || { printf ''; return 0; }
  sed -n "s/^${key}=//p" "$DISCORD_ENV_FILE" 2>/dev/null | tail -1
}
# send_discord_test_ping TEXT -> prints the HTTP status code (e.g. 200) of a real POST to the
# alerts-snv thread. Bounded with --max-time (mirrors the sibling's post_discord_verdict exactly).
# No token / a failed curl -> prints an empty/non-200 code so preflight_verdict fails CLOSED.
send_discord_test_ping() {
  local text="$1" token payload response http_code
  token="$(read_discord_env_field DISCORD_BOT_TOKEN)"
  if [ -z "$token" ]; then
    log "TEST-PING: no DISCORD_BOT_TOKEN at $DISCORD_ENV_FILE -- cannot prove delivery"
    printf ''
    return 0
  fi
  payload="$(jq -n --arg c "$text" '{content:$c}')"
  response="$(curl -sS --max-time 10 -w '\n%{http_code}' -X POST \
    -H "Authorization: Bot $token" \
    -H 'Content-Type: application/json' \
    -H 'User-Agent: DiscordBot (https://github.com/zbynekdrlik/airuleset, 1.0)' \
    -d "$payload" \
    "https://discord.com/api/v10/channels/${DISCORD_THREAD_ID}/messages" 2>/dev/null)"
  http_code="${response##*$'\n'}"
  printf '%s' "$http_code"
}

# issue 1441: KEY is the per-venue dedup key the caller builds (avsync-<venue>-...).
fire_notify() {
  local body="$1" key="${2:-avsync-${VENUE}-lineup}"
  if [ "$DRY_RUN" -eq 1 ]; then
    log "[dry-run] WOULD alert: $body"
    return 0
  fi
  timeout "$NOTIFY_TIMEOUT" python3 "$NOTIFY" notify --body "$body" --dedup-key "$key" >/dev/null 2>&1 || log "ALERT: airuleset.py notify failed (non-fatal)"
}

# #1331: the offset arm's OWN notify path. Distinct from fire_notify because an on-air A/V
# rozladenie is a PRODUCTION-CRITICAL A/V-sync-measurement page (watchdog-notify-dedup.md, the #1319
# av-band arm precedent), so its --dedup-key is TIME-BUCKETED via the shared watchdog_notify_key
# helper -- a persisting out-of-sync re-pings once per bucket instead of card-editing forever, gated
# by the offset_alarm confidence floor (the quality-gated-input rule). The liveness + preflight arms
# keep fire_notify's STABLE key unchanged (they are not this class).
fire_offset_notify() {
  local body="$1"
  if [ "$DRY_RUN" -eq 1 ]; then
    log "[dry-run] WOULD alert: $body"
    return 0
  fi
  timeout "$NOTIFY_TIMEOUT" python3 "$NOTIFY" notify --body "$body" \
    --dedup-key "$(watchdog_notify_key "avsync-${VENUE}-offset-stream" "$(date +%s)")" \
    >/dev/null 2>&1 || log "ALERT: airuleset.py notify failed (non-fatal)"
}

# ── run-time liveness pass (default mode) ───────────────────────────────────
run_liveness_pass() {
  gather_heartbeat
  gather_stream_state
  local now facts action reason
  now="$(date +%s)"
  facts="$(jq -n \
    --argjson epoch "$(epoch_json)" \
    --argjson now "$now" \
    --argjson stale_s "$STALE_S" \
    --arg status "$HEARTBEAT_STATUS" \
    --argjson active "$STREAM_ACTIVE_JSON" \
    '{heartbeat_epoch:$epoch, now:$now, stale_s:$stale_s, heartbeat_status:$status, stream_output_active:$active}')"
  local factfile; factfile="$(mktemp)"
  printf '%s' "$facts" > "$factfile"
  local out; out="$(timeout "$DECIDE_TIMEOUT" python3 "$LINEUP_DECIDER" liveness --facts "$factfile" 2>/dev/null || true)"
  rm -f "$factfile"
  action="$(printf '%s\n' "$out" | sed -n 's/^action=\([A-Za-z]*\).*/\1/p' | tail -1)"
  # reason is everything between "reason=" and the trailing " sig=..."; sig is the COARSE stamp-free
  # token the decider emits for throttling (#4 -- never the volatile heartbeat text, whose [stamp]
  # changes every pass and would defeat the throttle into re-paging every 5 min).
  local sig
  reason="$(printf '%s\n' "$out" | sed -n 's/^action=[A-Za-z]* reason=\(.*\) sig=[A-Za-z0-9-]*$/\1/p' | tail -1)"
  sig="$(printf '%s\n' "$out" | sed -n 's/.* sig=\([A-Za-z0-9-]*\)$/\1/p' | tail -1)"
  log "$VENUE: stream_active=$STREAM_ACTIVE_JSON heartbeat_epoch=${HEARTBEAT_EPOCH:-<none>} status='${HEARTBEAT_STATUS:-<none>}' -> action=${action:-<none>} sig=${sig:-<none>}"
  # issue 1441: the line and offset alarms page only during a production (SNV EVENT mode, PP
  # streaming); a development stream's dead line is development, never a page. Read once per venue
  # pass and reused by run_offset_pass.
  VENUE_PRODUCTION="$(avsync_venue_production "$VENUE" "$STREAM_ACTIVE_JSON")"
  if [ "$VENUE_PRODUCTION" = "no" ] && [ "$action" = "ALARM" ]; then
    log "$VENUE: ALARM ($sig) during development (no production) -- never a page"
    action="SUPPRESSED"
  fi

  # confirm/throttle ONLY on ALARM; OK and SUPPRESSED both reset the pending state (a live-again OK,
  # or an off-air stream, clears any pending confirmation -- same "reset on clean signal" discipline
  # as the #391/#812 siblings). SUPPRESSED is DELIBERATELY not an alarm: off-air or OBS-unreachable.
  local wedged=0
  [ "$action" = "ALARM" ] && wedged=1
  local prev_confirm decision confirm act
  prev_confirm="$(read_state_field "${VENUE}_lineup_confirm" 0)"
  decision="$(obs_watchdog_confirm "$prev_confirm" "$wedged" "$CONFIRM_THRESHOLD")"
  confirm="$(printf '%s\n' "$decision" | sed -n 's/^confirm=//p')"
  act="$(printf '%s\n' "$decision" | sed -n 's/^act=//p')"
  write_state_field "${VENUE}_lineup_confirm" "${confirm:-0}"

  if [ "$wedged" -eq 0 ]; then
    write_state_field "${VENUE}_lineup_alert_sig" ""
    write_state_field "${VENUE}_lineup_alert_passes" 0
    return 0
  fi
  [ "${act:-0}" = "1" ] || { log "$VENUE: ALARM pending (confirm ${confirm}/${CONFIRM_THRESHOLD})"; return 0; }

  local current_sig prior_sig prior_passes throttle_out alert_now new_sig new_passes
  # #4: throttle on the COARSE decider sig (no-audio/wedged/stale/no-signal), never the timestamped
  # heartbeat text -- a sustained condition keeps ONE signature so the ~1h throttle actually holds.
  current_sig="lineup:${sig:-alarm}"
  prior_sig="$(read_state_field "${VENUE}_lineup_alert_sig" "")"
  prior_passes="$(read_state_field "${VENUE}_lineup_alert_passes" 0)"
  throttle_out="$(obs_watchdog_alert_throttle "$current_sig" "$prior_sig" "$prior_passes" "$ALERT_THROTTLE_PASSES")"
  alert_now="$(printf '%s\n' "$throttle_out" | sed -n 's/^alert_now=//p')"
  new_sig="$(printf '%s\n' "$throttle_out" | sed -n 's/^new_sig=//p')"
  new_passes="$(printf '%s\n' "$throttle_out" | sed -n 's/^new_passes=//p')"
  write_state_field "${VENUE}_lineup_alert_sig" "$new_sig"
  write_state_field "${VENUE}_lineup_alert_passes" "$new_passes"

  if [ "${alert_now:-0}" = "1" ]; then
    fire_notify "🚨 avsync-lineup-alert-watchdog [${VENUE_LABEL}]: meracia A/V-sync linka streamu ${VENUE_LABEL} (${VENUE_BOX}) je MRTVA pocas ZIVEHO streamu -- ${reason} (${REPO_SLUG})." "avsync-${VENUE}-lineup-liveness"
  else
    log "$VENUE: ALERT suppressed by throttle (pass ${prior_passes}/${ALERT_THROTTLE_PASSES})"
  fi
}

# ── run-time OFFSET pass (#1331) ────────────────────────────────────────────
# The owner's "hlasenia do Discordu pocas live" arm: page when the SyncNet-measured A/V offset is
# out of band during a LIVE stream. Runs AFTER run_liveness_pass, on the SAME already-gathered facts
# (HEARTBEAT_* + STREAM_ACTIVE_JSON are globals set by that pass -- NO second ssh/OBS-WS fetch), and
# routes the judgment through the pure avsync_lineup.py offset decider + the SAME #391 confirm/
# throttle, with its OWN state keys (offset_*) so it never clobbers the liveness arm's counters.
run_offset_pass() {
  local now facts action reason sig
  now="$(date +%s)"
  facts="$(jq -n \
    --argjson epoch "$(epoch_json)" \
    --argjson now "$now" \
    --argjson stale_s "$STALE_S" \
    --arg status "$HEARTBEAT_STATUS" \
    --argjson active "$STREAM_ACTIVE_JSON" \
    --argjson offset_alarm_ms "$OFFSET_ALARM_MS" \
    --argjson offset_conf_floor "$OFFSET_CONF_FLOOR" \
    '{heartbeat_epoch:$epoch, now:$now, stale_s:$stale_s, heartbeat_status:$status, stream_output_active:$active, offset_alarm_ms:$offset_alarm_ms, offset_conf_floor:$offset_conf_floor}')"
  local factfile; factfile="$(mktemp)"
  printf '%s' "$facts" > "$factfile"
  # issue 1591: the page is the operator sentence with the knob's current value and the target.
  local knob; knob="$(avsync_venue_video_input "$VENUE" || true)"
  local out; out="$(timeout "$DECIDE_TIMEOUT" python3 "$LINEUP_DECIDER" offset --facts "$factfile" \
    --pins-state "$(avsync_pins_state_path)" --pins-box "$VENUE_BOX" ${knob:+--knob-input "$knob"} 2>/dev/null || true)"
  rm -f "$factfile"
  action="$(printf '%s\n' "$out" | sed -n 's/^action=\([A-Za-z]*\).*/\1/p' | tail -1)"
  reason="$(printf '%s\n' "$out" | sed -n 's/^action=[A-Za-z]* reason=\(.*\) sig=[A-Za-z0-9-]*$/\1/p' | tail -1)"
  sig="$(printf '%s\n' "$out" | sed -n 's/.* sig=\([A-Za-z0-9-]*\)$/\1/p' | tail -1)"
  log "$VENUE offset: stream_active=$STREAM_ACTIVE_JSON status='${HEARTBEAT_STATUS:-<none>}' -> offset_action=${action:-<none>} sig=${sig:-<none>}"
  if [ "${VENUE_PRODUCTION:-unknown}" = "no" ] && [ "$action" = "ALARM" ]; then
    log "$VENUE offset: ALARM ($sig) during development (no production) -- never a page"
    action="SUPPRESSED"
  fi

  # confirm/throttle ONLY on ALARM; OK and SUPPRESSED reset the pending state (same discipline as
  # the liveness arm). SUPPRESSED is DELIBERATELY never an alarm (stream off / not measured / low
  # conf / no verdict / stale -- all owned elsewhere or not a genuine on-air rozladenie).
  local wedged=0
  [ "$action" = "ALARM" ] && wedged=1
  local prev_confirm decision confirm act
  prev_confirm="$(read_state_field "${VENUE}_offset_confirm" 0)"
  decision="$(obs_watchdog_confirm "$prev_confirm" "$wedged" "$CONFIRM_THRESHOLD")"
  confirm="$(printf '%s\n' "$decision" | sed -n 's/^confirm=//p')"
  act="$(printf '%s\n' "$decision" | sed -n 's/^act=//p')"
  write_state_field "${VENUE}_offset_confirm" "${confirm:-0}"

  if [ "$wedged" -eq 0 ]; then
    write_state_field "${VENUE}_offset_alert_sig" ""
    write_state_field "${VENUE}_offset_alert_passes" 0
    return 0
  fi
  [ "${act:-0}" = "1" ] || { log "$VENUE: offset ALARM pending (confirm ${confirm}/${CONFIRM_THRESHOLD})"; return 0; }

  local current_sig prior_sig prior_passes throttle_out alert_now new_sig new_passes
  # throttle on the COARSE decider sig (offset), never the timestamped heartbeat text, so a sustained
  # rozladenie keeps ONE signature; the TIME-BUCKETED dedup key (fire_offset_notify) then turns each
  # throttled re-fire into a fresh ping while it persists (the production-critical class).
  current_sig="offset:${sig:-alarm}"
  prior_sig="$(read_state_field "${VENUE}_offset_alert_sig" "")"
  prior_passes="$(read_state_field "${VENUE}_offset_alert_passes" 0)"
  throttle_out="$(obs_watchdog_alert_throttle "$current_sig" "$prior_sig" "$prior_passes" "$ALERT_THROTTLE_PASSES")"
  alert_now="$(printf '%s\n' "$throttle_out" | sed -n 's/^alert_now=//p')"
  new_sig="$(printf '%s\n' "$throttle_out" | sed -n 's/^new_sig=//p')"
  new_passes="$(printf '%s\n' "$throttle_out" | sed -n 's/^new_passes=//p')"
  write_state_field "${VENUE}_offset_alert_sig" "$new_sig"
  write_state_field "${VENUE}_offset_alert_passes" "$new_passes"

  if [ "${alert_now:-0}" = "1" ]; then
    fire_offset_notify "🚨 [${VENUE_LABEL}] A/V ROZLADENIE naživo: ${reason}"
  else
    log "$VENUE: offset ALERT suppressed by throttle (pass ${prior_passes}/${ALERT_THROTTLE_PASSES})"
  fi
}

# ── pre-event GO/NO-GO assert (--assert mode) ───────────────────────────────
forwarder_present_json() {
  local unit present="true"
  for unit in $FORWARDER_UNITS; do
    "$SYSTEMCTL" --user is-active --quiet "$unit" 2>/dev/null || present="false"
  done
  printf '%s' "$present"
}

# issue 1441: the forwarder check and the ONE Discord test-ping are venue-independent (one per
# assert); every HOME venue is then graded on its own heartbeat + stream state. Exit 1 when any venue
# is NO-GO, or when no venue's stream box is home (nothing could be proven ready).
run_preflight_assert() {
  [ "$DRY_RUN" -eq 1 ] || require_tools curl
  local fwd http http_json v venues rc_all=0 graded=0
  fwd="$(forwarder_present_json)"
  if [ "$DRY_RUN" -eq 1 ]; then
    http=""   # never send a real ping in dry-run; preflight then correctly reports it undelivered
    log "[dry-run] skipping the real Discord test-ping"
  else
    http="$(send_discord_test_ping "✅ avsync-lineup pre-event test ping ($(date '+%Y-%m-%d %H:%M:%S'))")"
  fi
  case "$http" in
    ''|*[!0-9]*) http_json="null" ;;
    *) http_json="$http" ;;
  esac
  # a table that lost a venue (or selects none) can never be GO: the pre-event check must not pass on
  # the venues that are left while one goes unwatched (issue 1441 review round 2)
  local problem
  problem="$(avsync_venue_table_problem "$(avsync_heartbeat_host)")"
  if [ -n "$problem" ]; then
    printf 'NO-GO: venue table -- %s\n' "$problem"
    fire_notify "🚨 avsync-lineup PRE-EVENT NO-GO: tabuľka miest merania lipsync je neúplná -- ${problem} (${REPO_SLUG})." "avsync-venue-table-preflight-nogo"
    rc_all=1
  fi
  venues="$(home_venues)"
  for v in $venues; do
    select_venue "$v" || { rc_all=1; continue; }
    graded=$((graded + 1))
    preflight_venue "$fwd" "$http_json" || rc_all=1
  done
  if [ "$graded" -eq 0 ]; then
    printf 'NO-GO: no venue stream box is home -- nothing to prove ready\n'
    return 1
  fi
  return "$rc_all"
}

# preflight_venue FWD_JSON HTTP_JSON -> grade VENUE (the globals) through the pure decider; prints
# "[<LABEL>] <GO/NO-GO line>", fires the venue's NO-GO alert, returns the decider's rc.
preflight_venue() {
  local fwd="$1" http_json="$2" now factfile facts go_out rc
  gather_heartbeat
  # #3: also read the stream state so preflight can prove the OBS-WS read WORKS -- a None (unreadable)
  # read means the run-time alarm's own stream gate can't function, and the decider makes that NO-GO.
  gather_stream_state
  now="$(date +%s)"
  factfile="$(mktemp)"
  facts="$(jq -n \
    --argjson epoch "$(epoch_json)" \
    --argjson now "$now" \
    --argjson stale_s "$PREFLIGHT_STALE_S" \
    --arg status "$HEARTBEAT_STATUS" \
    --argjson fwd "$fwd" \
    --argjson http "$http_json" \
    --argjson active "$STREAM_ACTIVE_JSON" \
    '{heartbeat_epoch:$epoch, now:$now, preflight_stale_s:$stale_s, heartbeat_status:$status, forwarder_present:$fwd, discord_ping_http:$http, stream_output_active:$active}')"
  printf '%s' "$facts" > "$factfile"
  go_out="$(timeout "$DECIDE_TIMEOUT" python3 "$LINEUP_DECIDER" preflight --facts "$factfile" 2>/dev/null)"; rc=$?
  rm -f "$factfile"
  printf '[%s] %s\n' "$VENUE_LABEL" "$go_out"
  if [ "$rc" -ne 0 ]; then
    # NO-GO -> loud alert BEFORE the event (not just an exit code buried in a terminal).
    fire_notify "🚨 avsync-lineup PRE-EVENT NO-GO [${VENUE_LABEL}]: meracia A/V-sync linka streamu ${VENUE_LABEL} (${VENUE_BOX}) NIE JE pripravena -- ${go_out} (${REPO_SLUG})." "avsync-${VENUE}-lineup-preflight-nogo"
  fi
  return "$rc"
}

# ── main ─────────────────────────────────────────────────────────────────────
main() {
  # #6: both modes ssh the heartbeat, build facts (jq) and call the decider (python3) -- a missing
  # one must fail LOUD, never silently mute the alarm. #1331: sshpass is only needed for the
  # "stream" (Windows, password auth) host; the default "dev2" host uses key auth, so require
  # sshpass ONLY when it is actually the selected transport.
  require_tools ssh python3 jq
  if [ "$(avsync_heartbeat_host)" = "stream" ]; then require_tools sshpass; fi
  if [ "$MODE" = "assert" ]; then
    log "pre-event assert (dry_run=$DRY_RUN)"
    run_preflight_assert
    exit $?
  fi
  log "liveness pass (dry_run=$DRY_RUN, stale_s=$STALE_S, threshold=$CONFIRM_THRESHOLD)"
  local v
  for v in $(home_venues); do
    select_venue "$v" || continue
    run_liveness_pass
    # #1331: the offset arm runs on the SAME facts run_liveness_pass just gathered (globals), no re-fetch.
    run_offset_pass
  done
  log "pass end"
}

# Run only when EXECUTED (systemd/CLI). Sourcing (tests) only defines the functions above.
if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
  main
fi
