#!/usr/bin/env bash
# airuleset:script-ok one failed venue or post must not end the pass for the other venue, so no `-e`.
#
# scripts/avsync-report-post.sh -- the owner's lip-sync report of a session, DEV1-SIDE (issue 1331).
#
# The owner, 18.9.2026: after 90 minutes of a live nobody had said that picture and sound were measured the
# whole time and that they fit. This posts to Discord, for a production only (issue 1441): the first verdict,
# each change between "fits" and "does not fit", and one summary at the end.
#
# One pass of the timer (every 5 min) covers every venue of scripts/lib/avsync-venues.sh: it reads the
# readings of yesterday and today from dev2's status page (scripts/avsync_status.py, `/rows/<venue>`, no
# login), lets scripts/avsync_report.py decide what to say and posts it. A venue whose stream box is already
# off still gets its summary: only dev2 is read for it.
#
# It raises NO alarm. A bad reading and a measurement that does not run are dcontroller's alarm (issue 1642).
#
# Usage:
#   scripts/avsync-report-post.sh            # one pass
#   scripts/avsync-report-post.sh --dry-run  # decide and log only; never post, never change the state
#   scripts/avsync-report-post.sh --help
set -uo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=scripts/lib/avsync-venues.sh
. "$HERE/lib/avsync-venues.sh"
# shellcheck source=scripts/lib/rig-mode-state.sh
. "$HERE/lib/rig-mode-state.sh"
# shellcheck source=scripts/lib/avsync-production.sh
. "$HERE/lib/avsync-production.sh"
# A sourced lib may set `-e`; `set -uo pipefail` alone never clears it (issue 1386).
set +e -uo pipefail
# issue 1441: derive the venue table once for this pass (every accessor below reuses it).
avsync_venue_table_load

DRY_RUN=0
case "${1:-}" in
  --dry-run) DRY_RUN=1 ;;
  --help|-h)
    sed -n '4,20p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
    exit 0
    ;;
  "") : ;;
  *) echo "avsync-report-post: unknown arg '$1' (try --help)" >&2; exit 2 ;;
esac

# ── config (all env-overridable) ─────────────────────────────────────────────
AVSYNC_STATUS_URL="${AVSYNC_STATUS_URL:-http://10.77.9.12:9898}"
# The post goes straight to Discord's API with the bot's token: the bot cannot make a webhook (issue 968).
DISCORD_ENV_FILE="${AVSYNC_DISCORD_ENV:-$HOME/.claude/channels/discord/.env}"
DISCORD_THREAD_ID="${AVSYNC_DISCORD_THREAD_ID:-1373592666733940816}"   # alerts-snv thread
REPORT_SCRIPT="${AVSYNC_REPORT_SCRIPT:-$HERE/avsync_report.py}"
REPORT_PYTHON="${AVSYNC_REPORT_PYTHON:-python3}"
REPORT_STATE_FILE="${AVSYNC_REPORT_STATE_FILE:-${XDG_RUNTIME_DIR:-/tmp}/avsync-report-state.json}"
# The cam2 password for the rig-mode read of scripts/lib/avsync-production.sh.
CAM_PW="${CAM_PW:-newlevel}"

# The venue this pass is working on (set by main's loop), its label (`SNV`, `PP`) and its stream box.
VENUE=""
VENUE_LABEL=""
VENUE_BOX=""

# report_state_path VENUE -> `<base>-<venue>.json`: two venues' broadcasts are two sessions, never one.
report_state_path() { printf '%s-%s.json' "${REPORT_STATE_FILE%.json}" "$1"; }

log() { printf '%s [avsync-report-post] %s\n' "$(date '+%Y-%m-%dT%H:%M:%S%z')" "$*" >&2; }

# A key is read out of the file, never sourced: sourcing would run it as shell code.
read_discord_env_field() {
  local key="$1"
  [ -f "$DISCORD_ENV_FILE" ] || { printf ''; return 0; }
  sed -n "s/^${key}=//p" "$DISCORD_ENV_FILE" 2>/dev/null | tail -1
}

# discord_mention_prefix -> "<@id> " for a bare numeric DISCORD_MENTION_ZBYNEK, the value verbatim
# + a space when it's already shaped (<@...>, @here, ...), or "" when unset -- mirrors airuleset's
# own notify.mention_prefix() semantics exactly (never invent a second mention convention).
discord_mention_prefix() {
  local val
  val="$(read_discord_env_field DISCORD_MENTION_ZBYNEK)"
  [ -n "$val" ] || return 0
  case "$val" in
    *[!0-9]*) printf '%s ' "$val" ;;
    *) printf '<@%s> ' "$val" ;;
  esac
}

# Discord's own message cap (2000 chars) minus headroom -- mirrors airuleset's own
# notify._MAX_CONTENT (~/devel/airuleset/notify/__init__.py) exactly, never a second number.
readonly DISCORD_VERDICT_MAX_CONTENT=1900

# post_discord_verdict TEXT -> POST TEXT (with the owner mention prepended) to the alerts-snv
# thread via the bot token. A missing token or a failed POST is logged loudly (including the
# response BODY on failure -- diagnosability matters here: this exact bot identity already once
# hit a Discord permission wall, see the design comment) but NEVER aborts the pass. Bounded with
# --max-time (mirrors scripts/lib/e2e-discord-report.sh / event-mode-discord-confirm.sh's own
# Discord POST calls exactly -- never a second timeout convention) so a stalled connection can
# never wedge this pass beyond the systemd unit's own TimeoutStartSec budget. Never called in
# --dry-run (see run_report_pass).
# RETURNS 0 iff the message was DELIVERED (HTTP 200); returns 1 on a missing token or a non-200
# (still non-fatal -- the caller keeps polling). #1331: run_report_pass uses this rc to COMMIT the
# advanced dedup state only after delivery succeeds, so a transient POST failure re-emits next pass.
post_discord_verdict() {
  local text="$1" token content payload response http_code body
  token="$(read_discord_env_field DISCORD_BOT_TOKEN)"
  if [ -z "$token" ]; then
    log "VERDICT-FORWARD: no DISCORD_BOT_TOKEN configured at $DISCORD_ENV_FILE -- skipping post (non-fatal)"
    return 1
  fi
  content="$(discord_mention_prefix)${text}"
  content="${content:0:$DISCORD_VERDICT_MAX_CONTENT}"
  payload="$(jq -n --arg c "$content" '{content:$c}')"
  response="$(curl -sS --max-time 10 -w '\n%{http_code}' -X POST \
    -H "Authorization: Bot $token" \
    -H 'Content-Type: application/json' \
    -H 'User-Agent: DiscordBot (https://github.com/zbynekdrlik/airuleset, 1.0)' \
    -d "$payload" \
    "https://discord.com/api/v10/channels/${DISCORD_THREAD_ID}/messages" 2>&1)"
  http_code="${response##*$'\n'}"
  body="${response%$'\n'*}"
  if [ "$http_code" != "200" ]; then
    log "VERDICT-FORWARD: Discord POST returned HTTP '$http_code' (expected 200, non-fatal). Response body: $body"
    return 1
  fi
  log "VERDICT-FORWARD: posted to thread $DISCORD_THREAD_ID (message id: $(printf '%s' "$body" | jq -r '.id // "unknown"' 2>/dev/null))"
  return 0
}

# report_fetch_rows -> dev2's rows of $VENUE ("<epoch>\t<status>", yesterday and today). A page that does not
# answer gives no rows. AVSYNC_REPORT_FETCH_CMD replaces the read in tests (it gets the venue as $1).
report_fetch_rows() {
  if [ -n "${AVSYNC_REPORT_FETCH_CMD:-}" ]; then
    bash -c "$AVSYNC_REPORT_FETCH_CMD" avsync-report-fetch "$VENUE" 2>/dev/null || true
    return 0
  fi
  curl -fsS --max-time 8 "$AVSYNC_STATUS_URL/rows/$VENUE" 2>/dev/null \
    || log "$VENUE report: $AVSYNC_STATUS_URL/rows/$VENUE does not answer -- no rows this pass"
}

# run_report_pass -> fetch the rows, run the PURE decider, post each message it returns (one per line).
#
# The state is committed only after every message was DELIVERED: the decider works on a copy, and a failed post
# throws the copy away, so the next pass says it again. --dry-run never commits.
# A venue other than the rig venue measures only while its box streams, so its rows already mean "streaming".
run_report_pass() {
  local rows rows_file work_state msgs line all_ok=1 state_file knob
  local production
  local -a knob_args
  state_file="$(report_state_path "$VENUE")"
  rows="$(report_fetch_rows)"
  if [ -z "$rows" ]; then
    log "$VENUE report: no rows fetched this pass (nothing to aggregate)"
    return 0
  fi
  rows_file="$(mktemp 2>/dev/null)" || { log "report: mktemp failed (non-fatal)"; return 0; }
  printf '%s\n' "$rows" > "$rows_file"
  work_state="$(mktemp 2>/dev/null)" || { rm -f "$rows_file"; log "report: mktemp failed (non-fatal)"; return 0; }
  mkdir -p "$(dirname "$state_file")" 2>/dev/null || true
  # Run the decider against a COPY of the committed state (decider rewrites --state in place).
  if [ -f "$state_file" ]; then
    cp -f "$state_file" "$work_state" 2>/dev/null || true
  fi
  # issue 1591: the advice names the venue's stream program VIDEO input and its current delay, read
  # from the OBS pager's state (no extra read of the box). A fact file that does not parse names itself
  # on stderr (the timer journal), never silently.
  knob="$(avsync_venue_video_input "$VENUE" || true)"
  knob_args=(--pins-state "$(avsync_pins_state_path)" --pins-box "$VENUE_BOX")
  [ -n "$knob" ] && knob_args+=(--knob-input "$knob")
  production="$(avsync_venue_production "$VENUE" true)"
  log "$VENUE report: production=$production"
  msgs="$("$REPORT_PYTHON" "$REPORT_SCRIPT" --state "$work_state" --rows "$rows_file" \
    --production "$production" "${knob_args[@]}" 2>/dev/null || true)"
  rm -f "$rows_file"
  if [ -z "$msgs" ]; then
    # No messages to deliver -> committing the advanced session-tracking is safe (nothing to lose),
    # except in --dry-run which must never mutate the production state.
    if [ "$DRY_RUN" -eq 1 ] || ! mv -f "$work_state" "$state_file" 2>/dev/null; then
      rm -f "$work_state" 2>/dev/null || true
    fi
    log "$VENUE report: no new messages this pass"
    return 0
  fi
  # issue 1441: every post names its venue ("[PP] 📐 A/V overené ...").
  while IFS= read -r line; do
    [ -n "$line" ] || continue
    line="[${VENUE_LABEL}] ${line}"
    if [ "$DRY_RUN" -eq 1 ]; then
      log "[dry-run] WOULD post report message: $line"
    else
      post_discord_verdict "$line" || all_ok=0
    fi
  done <<< "$msgs"
  if [ "$DRY_RUN" -eq 1 ]; then
    rm -f "$work_state" 2>/dev/null || true
  elif [ "$all_ok" -eq 1 ]; then
    mv -f "$work_state" "$state_file" 2>/dev/null || rm -f "$work_state" 2>/dev/null || true
  else
    log "$VENUE report: a Discord POST failed this pass -- discarding advanced state so the next pass re-emits"
    rm -f "$work_state" 2>/dev/null || true
  fi
}

main() {
  local venues
  log "pass start (dry_run=$DRY_RUN)"
  venues="$(avsync_selected_venues)"
  [ -n "$venues" ] || { log "ERROR: the venue table selects no venue"; return 1; }
  for VENUE in $venues; do
    VENUE_LABEL="$(avsync_venue_label "$VENUE")"
    VENUE_BOX="$(avsync_venue_box "$VENUE")" || { log "ERROR: $VENUE: no stream box in the venue table -- skipped"; continue; }
    run_report_pass
  done
  log "pass end"
}

# Run only when EXECUTED (systemd/CLI). Sourcing (tests) only defines the functions above.
if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
  main
fi
