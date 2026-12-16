#!/usr/bin/env bash
# airuleset:script-ok watchdog must survive every per-pass failure and keep polling on the next
# timer tick -- same convention as scripts/obs-liveness-watchdog.sh / scripts/imag-obs-alert-
# watchdog.sh (set -uo pipefail, not -e).
#
# scripts/obs-session-watchdog.sh — #979 dev1-side CONTINUOUS operator-visibility watchdog for
# the genlock OBS boxes, the always-on sibling of #977's per-PR E2E gate preflight.
#
# ROSTER (issue 1317 part 2, M4 cut-over; issue 1474): the boxes come from the ONE fleet list
# (scripts/lib/obs-fleet.sh, facet `obs-session` = strih-snv + stream-snv + resolume-snv), overridable
# byte-compatibly via OBS_SESSION_WATCHDOG_BOXES="name|host ...". The probe is picked by fleet CLASS:
#   * windows-genlock -> the obs64/AHK session-0 PowerShell probe over win_ssh_run (below);
#   * linux-genlock (issue 1474) -> the recording-e2e [0/8] Linux check, split into its two reads
#     (scripts/lib/strih-platform.sh): the `systemctl --user is-active strih-obs.service` word, served
#     by the box's :8899 snapshot (issue 1567: never an ssh login) + a bounded obs-websocket round-trip. A dead obs-websocket is obs-liveness's page (same boxes,
#     same recovery), so here it decides nothing; this watchdog pages only OBS answering while the
#     unit is not active (an OBS outside its supervisor). Never PowerShell, never the Windows planner;
#   * any other class (a name with no row) -> skipped and logged.
# The traveling resolume is probed only while home (obs_fleet_poll_now).
#
# WHY (issue 958 + #977): #977's E2E gate only runs on a push -- the rig can degrade BETWEEN CI
# runs (the real incident: obs64 sat in Windows session 0, invisible to the operator, for ~3.5h
# before the user found it manually). This watchdog is the #391/#882 dev1-timer topology applied
# to the SAME session-visibility probe #977/#978 use (scripts/lib/obs-session-visibility.sh,
# reused VERBATIM -- never a second detector) -- polls each Windows OBS box over win_ssh_run
# (scripts/lib/win-ssh-exec.sh, #703) every few minutes and fires ONE deduped Discord alert the
# moment any box goes invisible, embedding the exact win-* MCP recovery command.
#
# Detection-and-alert only, NO auto-recovery -- same "agent-mediated recovery" precedent as
# #391/#882 (a dev1 timer has no win-* MCP session to drive a GUI relaunch itself).
#
# ALL "should we alert?" logic is the SAME pure scripts/lib/obs-watchdog-decision.sh #391 already
# uses (obs_watchdog_confirm / obs_watchdog_alert_throttle) -- no second decision mechanism.
#
# An EMPTY probe (ssh connectivity failure; on Linux :8899 down, stale or without the facet) is treated as "nothing to decide this pass" -- never
# calls the message parser -- mirroring #882's own explicit precedent ("the fleet's own [0/8]
# preflight is the authority for connectivity, not this watchdog"). This is DELIBERATELY the
# OPPOSITE of #977's E2E gate, which fails loud on the identical empty-probe case: a CI gate and a
# best-effort timer have opposite correct defaults for a transient ssh hiccup.
#
# SHIPS DISABLED -- see systemd/obs-session-watchdog.README.md. The SUPERVISOR installs +
# live-verifies it (confirm detect -> confirm -> alert with a genuine invisibility, and no false
# positive against a healthy box) before turning the timer on. Do NOT enable it as part of
# merging this PR.
#
# Usage:
#   scripts/obs-session-watchdog.sh            # one pass: measure -> decide -> alert (each obs-session box)
#   scripts/obs-session-watchdog.sh --dry-run  # measure + decide + LOG only; never alert
#   scripts/obs-session-watchdog.sh --help
set -uo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=scripts/lib/obs-watchdog-decision.sh
. "$HERE/lib/obs-watchdog-decision.sh"
# shellcheck source=scripts/lib/watchdog-common.sh
. "$HERE/lib/watchdog-common.sh"
# shellcheck source=scripts/lib/obs-session-visibility.sh
. "$HERE/lib/obs-session-visibility.sh"
# shellcheck source=scripts/lib/win-ssh-exec.sh
. "$HERE/lib/win-ssh-exec.sh"
# shellcheck source=scripts/lib/obs-fleet.sh
. "$HERE/lib/obs-fleet.sh"
# shellcheck source=scripts/lib/strih-platform.sh
. "$HERE/lib/strih-platform.sh"
# win-ssh-exec.sh runs `set -euo pipefail` at source time; clear the -e it leaves on (a later
# `set -uo pipefail` would not) so a failing probe or assignment never ends the pass (issue 1386).
set +e -uo pipefail

DRY_RUN=0
case "${1:-}" in
  --dry-run) DRY_RUN=1 ;;
  --help|-h)
    sed -n '5,49p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
    exit 0
    ;;
  "") : ;;
  *) echo "obs-session-watchdog: unknown arg '$1' (try --help)" >&2; exit 2 ;;
esac

# ── config (all env-overridable) ─────────────────────────────────────────────
# issue 1317 part 2: the roster is the fleet `obs-session` facet (stream + resolume), `name|host`
# pairs; OBS_SESSION_WATCHDOG_BOXES overrides it byte-compatibly (the fleet <X>_BOXES convention).
BOXES="${OBS_SESSION_WATCHDOG_BOXES:-$(obs_fleet_boxes obs-session)}"
# Per-box host + ssh credential overrides are GENERIC per fleet name (obs_session_box_env below):
# <NAME>_HOST / <NAME>_USER / <NAME>_PW (STREAM_SNV_HOST, RESOLUME_SNV_PW, ...), so a new Windows fleet box
# needs no edit here. Defaults: the roster's host, and targets.md's fleet-wide Win32-OpenSSH login.
OBS_SESSION_DEFAULT_USER="${OBS_SESSION_DEFAULT_USER:-newlevel}"
OBS_SESSION_DEFAULT_PW="${OBS_SESSION_DEFAULT_PW:-newlevel}"
CONFIRM_THRESHOLD="${OBS_SESSION_WATCHDOG_CONFIRM_THRESHOLD:-2}"
# issue 1567: the Linux probe is an HTTP read of the box's :8899 snapshot (OBS_SESSION_FETCH_CMD
# replaces it: fixture replay). issue 1474: the dir holding obs_phase2.py (the obs-websocket
# round-trip; a test points it at a stub, so no pass ever reaches the rig from a test).
# shellcheck disable=SC2034  # read by scripts/lib/watchdog-common.sh
CURL_TIMEOUT="${OBS_SESSION_CURL_TIMEOUT:-10}"
# shellcheck disable=SC2034  # read by scripts/lib/watchdog-common.sh
BUNDLE_PORT="${OBS_SESSION_BUNDLE_PORT:-8899}"
# shellcheck disable=SC2034  # read by scripts/lib/watchdog-common.sh
BUNDLE_PATH="${OBS_SESSION_BUNDLE_PATH:-/bundle-state.json}"
OBS_PHASE2_DIR="${OBS_SESSION_OBS_PHASE2_DIR:-$HERE}"
ALERT_THROTTLE_PASSES="${OBS_SESSION_WATCHDOG_ALERT_THROTTLE_PASSES:-10}"

NOTIFY="${AIRULESET_NOTIFY:-$HOME/devel/airuleset/airuleset.py}"
REPO_SLUG="${OBS_SESSION_WATCHDOG_REPO:-zbynekdrlik/camera-box}"

STATE_DIR="${OBS_SESSION_WATCHDOG_STATE_DIR:-${XDG_RUNTIME_DIR:-/tmp}}"
# A DIFFERENT default state file than #391's own obs-liveness-watchdog.sh -- both scripts key
# per-box state on the SAME box names ("stream", "resolume", ...), so sharing one file would corrupt each
# other's confirm/throttle counters.
# shellcheck disable=SC2034  # read by scripts/lib/watchdog-common.sh
STATE_FILE="${OBS_SESSION_WATCHDOG_STATE_FILE:-$STATE_DIR/camera-box-obs-session-watchdog.state}"

log() { printf '%s [obs-session-watchdog] %s\n' "$(date '+%Y-%m-%dT%H:%M:%S%z')" "$*" >&2; }

# ── read / write per-box persisted state (SAME key shape as obs-liveness-watchdog.sh) ───────────
# State file format (key=value, one per line), per box <b>:
#   <b>_confirm=<n>       — consecutive-invisibility confirmation counter
#   <b>_alert_sig=<str>   — fingerprint of the last-alerted condition (throttle dedup)
#   <b>_alert_passes=<n>  — passes elapsed since the last alert for the same sig
# read_state_field and write_state_field live in scripts/lib/watchdog-common.sh.

# linux_unit_probe <host> -> the `SVC_ACTIVE=<word>` text strih_linux_visibility_message parses, from the
# box's :8899 snapshot (issue 1567); EMPTY when it is down, stale or serves no strih_obs_service.
linux_unit_probe() {
  local body svc
  body="$(fetch_bundle_json "$1" OBS_SESSION_FETCH_CMD)" || return 0
  svc="$(printf '%s' "$body" | bundle_json_facet strih_obs_service)" || return 0
  printf 'SVC_ACTIVE=%s' "$svc"
}

# ── process ONE box: measure -> decide -> (maybe) alert ─────────────────────────────────────────
# PROBE_MODE is the target's probe mode (obs_session_targets): `linux` for a linux-genlock box, else
# the Windows AHK mode (0 / 1 / guard).
process_box() {
  local box="$1" user="$2" pw="$3" host="$4" probe_mode="$5"
  local probe_out
  if [ "$probe_mode" = "linux" ]; then
    probe_out="$(linux_unit_probe "$host")"
  else
    probe_out="$(win_ssh_run "$user" "$pw" "$host" "$(obs_session_visibility_probe_ps "$probe_mode")" 2>/dev/null || true)"
  fi
  if [ -z "$probe_out" ] && [ "$probe_mode" = "linux" ]; then
    log "$box: ERROR: no probe output (:$BUNDLE_PORT down, its snapshot stale, or no strih_obs_service facet) -- UNKNOWN, nothing to decide this pass, no ssh fallback (issue 1567)"
    return 0
  fi
  if [ -z "$probe_out" ]; then
    log "$box: ERROR: no probe output (ssh/connectivity failure) -- nothing to decide this pass (the fleet's own reachability preflight is the authority for connectivity, not this watchdog)"
    return 0
  fi

  local msg wedged znote
  if [ "$probe_mode" = "linux" ]; then
    # issue 1474 review: obs-liveness (enabled, same Linux boxes) already pages a dead obs-websocket
    # with the same unit-restart recovery, so one outage must not page twice -- decide nothing here.
    # The pass is not a stray-OBS reading either, so the consecutive confirm restarts.
    if [ "$(strih_linux_visibility_ws_ok "$host" "$OBS_PHASE2_DIR")" != "1" ]; then
      log "$box: obs-websocket on :4455 did not answer -- obs-liveness owns that page; nothing to decide this pass (probe='$probe_out')"
      write_state_field "${box}_confirm" 0
      return 0
    fi
    msg="$(strih_linux_visibility_message "$probe_out" 1 "$box")"
  else
    msg="$(obs_session_visibility_message "$probe_out" "$probe_mode")"
  fi
  wedged=0
  [ -n "$msg" ] && wedged=1
  log "$box: probe='$probe_out' wedged=$wedged msg='$msg'"
  # #1295: report-only -- surface any DEAD obs64 handle the probe ignored so an operator can reap
  # it, WITHOUT ever treating it as a wedge (a stale zombie handle is not an operator-visibility
  # fault; the one live instance is visible). Never folds into $wedged / the alert path.
  if [ "$probe_mode" != "linux" ]; then
    znote="$(obs_session_visibility_zombie_note "$probe_out")"
    [ -n "$znote" ] && log "$box: $znote"
  fi

  local prev_confirm decision confirm act
  prev_confirm="$(read_state_field "${box}_confirm" 0)"
  decision="$(obs_watchdog_confirm "$prev_confirm" "$wedged" "$CONFIRM_THRESHOLD")"
  confirm="$(printf '%s\n' "$decision" | sed -n 's/^confirm=//p')"
  act="$(printf '%s\n' "$decision" | sed -n 's/^act=//p')"
  write_state_field "${box}_confirm" "${confirm:-0}"
  log "$box: confirm=$prev_confirm -> $confirm act=$act"

  # A genuinely VISIBLE pass also clears the throttle signature -- a NEW invisibility episode that
  # happens to reproduce the SAME message text as a previous, already-recovered one must alert
  # fresh, not stay silently throttled by the stale signature (same discipline as #882).
  if [ "$wedged" -eq 0 ]; then
    write_state_field "${box}_alert_sig" ""
    write_state_field "${box}_alert_passes" 0
    return 0
  fi

  [ "${act:-0}" = "1" ] || return 0

  local current_sig prior_sig prior_passes throttle_out alert_now new_sig new_passes
  current_sig="${box}:${msg}"
  prior_sig="$(read_state_field "${box}_alert_sig" "")"
  prior_passes="$(read_state_field "${box}_alert_passes" 0)"
  throttle_out="$(obs_watchdog_alert_throttle "$current_sig" "$prior_sig" "$prior_passes" "$ALERT_THROTTLE_PASSES")"
  alert_now="$(printf '%s\n' "$throttle_out" | sed -n 's/^alert_now=//p')"
  new_sig="$(printf '%s\n' "$throttle_out" | sed -n 's/^new_sig=//p')"
  new_passes="$(printf '%s\n' "$throttle_out" | sed -n 's/^new_passes=//p')"
  write_state_field "${box}_alert_sig" "$new_sig"
  write_state_field "${box}_alert_passes" "$new_passes"

  if [ "$DRY_RUN" -eq 1 ]; then
    log "[dry-run] WOULD alert: $box CONFIRMED INVISIBLE ($msg) alert_now=$alert_now"
    return 0
  fi

  if [ "${alert_now:-0}" = "1" ]; then
    log "ALERT: firing Discord notification for $box"
    local body
    if [ "$probe_mode" = "linux" ]; then
      body="🚨 #979 obs-session-watchdog: **$box** OBS answers on :4455 but is NOT its supervised strih-obs.service -- not the operator's kiosk instance ($REPO_SLUG). ${msg}. Confirmed over ${CONFIRM_THRESHOLD} consecutive passes. Recovery (plain ssh, issue 1474): list the OBS processes (\`ssh ${user}@${host} 'pgrep -a obs'\`), stop the one strih-obs.service did not start, then \`ssh ${user}@${host} 'systemctl --user restart strih-obs.service'\`"
    else
      body="🚨 #979 obs-session-watchdog: **$box** obs64/AHK is INVISIBLE to the operator ($REPO_SLUG). ${msg}. Confirmed over ${CONFIRM_THRESHOLD} consecutive passes. Recovery (agent-driven, win-* MCP Shell): \`bash scripts/launch-obs-genlock.sh --box $box --force\`"
    fi
    python3 "$NOTIFY" notify --body "$body" \
      --dedup-key "obs-session-$box" \
      >/dev/null 2>&1 || log "ALERT: airuleset.py notify failed (non-fatal)"
  else
    log "ALERT: suppressed by throttle for $box (passes=${prior_passes}/${ALERT_THROTTLE_PASSES})"
  fi
}

# ── roster (issue 1317 part 2) ───────────────────────────────────────────────
# obs_session_box_env <name> <SUFFIX> <default> -> the value of the env var <NAME>_<SUFFIX> (the box
# name upper-cased, every non-alphanumeric byte turned into `_`: stream-snv -> STREAM_SNV_HOST,
# resolume-snv -> RESOLUME_SNV_PW), or <default> when that var is unset/empty. The derived name is validated before the
# indirect expansion, so a hostile roster name can never expand anything else.
obs_session_box_env() {
  local name="${1:-}" suffix="${2:-}" default="${3:-}" var
  var="$(printf '%s_%s' "$name" "$suffix" | LC_ALL=C tr '[:lower:]' '[:upper:]' | LC_ALL=C tr -c 'A-Z0-9_\n' '_')"
  case "$var" in
    [A-Z_]*) ;;
    *) printf '%s' "$default"; return 0 ;;
  esac
  printf '%s' "${!var:-$default}"
}

# obs_session_targets -> one `name host probe_mode` line per box to probe THIS pass, in roster order.
# PROBE_MODE: `linux` for a linux-genlock box (issue 1474: the Linux unit + obs-websocket
# check, over HTTP since issue 1567, NEVER PowerShell), the Windows AHK mode for a windows-genlock box.
# A box is probed only when BOTH hold:
#   * its fleet class is windows-genlock or linux-genlock -- a name the fleet list does not know is
#     SKIPPED (logged), even when an OBS_SESSION_WATCHDOG_BOXES override names it;
#   * obs_fleet_poll_now says so -- a traveling box (resolume) only while home, never a false
#     "invisible" verdict on a box that is simply away.
# COLLISION RESIDUAL (resolume, the .201 DHCP collision with `bridge` in targets.md): this watchdog
# is ENABLED on dev1, and its promotion signal (is_home = OBS-WS :4455 answers at resolume.lan)
# differs from its page condition (obs64/AHK in session 0 over ssh). If resolume.lan ever resolved to
# a DIFFERENT Windows box running OBS in session 0, it could page "resolume INVISIBLE" for that box.
# Identity read 23.9.2026: resolume.lan -> `resolume-snv.lan`'s address, the ssh `hostname` reads
# `resolume-snv`, and the probe sees its AHK watcher in session 1 -- so today the address IS
# RESOLUME-SNV. Narrow (needs a foreign Windows OBS at the address AND a session-0 fault), same
# residual obs-liveness documents; confirm identity again if the event-LAN DHCP lease moves.
# CLOSED IN CODE (issue 1357): obs_fleet_poll_now reads the computer name that answers and returns 2
# (UNKNOWN, never probed) unless it is the OBS_FLEET_IDENTITY name of the row.
# <NAME>_HOST (STREAM_SNV_HOST, RESOLUME_SNV_HOST, ...) repoints a box; otherwise the roster's host is
# dialled. has_ahk is the shared obs-fleet fact (obs_fleet_has_ahk), never a per-script table.
obs_session_targets() {
  local pair name host class
  for pair in $BOXES; do
    name="${pair%%|*}"
    host="${pair##*|}"
    class="$(obs_fleet_class "$name" 2>/dev/null || true)"
    case "$class" in
      windows-genlock | linux-genlock) ;;
      *)
        log "$name: skipped -- fleet class '${class:-unknown}' has no visibility probe (windows-genlock: the session-0/AHK PowerShell probe; linux-genlock: the strih-obs.service + obs-websocket check)"
        continue
        ;;
    esac
    local poll_rc=0
    obs_fleet_poll_now "$name" 2>/dev/null || poll_rc=$?
    if [ "$poll_rc" = 2 ]; then
      log "$name: UNKNOWN -- identity check failed ($OBS_FLEET_IDENTITY_REASON), not probed, no page (issue 1357)"
      continue
    elif [ "$poll_rc" != 0 ]; then
      log "$name: skipped -- traveling box is away (obs_fleet_poll_now), nothing to probe this pass"
      continue
    fi
    host="$(obs_session_box_env "$name" HOST "$host")"
    if [ "$class" = "linux-genlock" ]; then
      printf '%s %s linux\n' "$name" "$host"
      continue
    fi
    # issue 1372 (owner: "ale ahk nespustaj"): an installed AHK watcher is the OWNER's choice to run,
    # so it is graded in `guard` mode (0 or 1 in the active session is healthy, never "want exactly 1").
    local ahk; ahk="$(obs_fleet_has_ahk "$name")"; [ "$ahk" = "1" ] && ahk="guard"
    printf '%s %s %s\n' "$name" "$host" "$ahk"
  done
}

# ── main pass ────────────────────────────────────────────────────────────────
main() {
  log "pass start (dry_run=$DRY_RUN, threshold=$CONFIRM_THRESHOLD, roster='$BOXES')"
  # The target list is written by a plain redirect (no $(...) fork), so its skip log lines come from
  # this long-lived shell and reliably reach the journal (the #394 subshell-log-loss lesson).
  local targets_file name host probe_mode user pw
  targets_file="$(mktemp "${TMPDIR:-/tmp}/camera-box-obs-session-targets.XXXXXX")" || {
    log "ERROR: mktemp failed -- nothing probed this pass"
    return 0
  }
  obs_session_targets >"$targets_file"
  while read -r name host probe_mode; do
    [ -n "$name" ] || continue
    user="$(obs_session_box_env "$name" USER "$OBS_SESSION_DEFAULT_USER")"
    pw="$(obs_session_box_env "$name" PW "$OBS_SESSION_DEFAULT_PW")"
    # stdin from /dev/null: ssh inside win_ssh_run would otherwise swallow the rest of the list.
    process_box "$name" "$user" "$pw" "$host" "$probe_mode" </dev/null
  done <"$targets_file"
  rm -f "$targets_file"
  log "pass end"
}

# Run only when EXECUTED (systemd/CLI). Sourcing (tests) only defines the functions above.
if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
  main
fi
