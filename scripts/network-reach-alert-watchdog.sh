#!/usr/bin/env bash
# airuleset:script-ok watchdog must survive every per-pass failure and keep polling on the next
# timer tick -- same convention as scripts/imag-power-envelope-alert-watchdog.sh /
# optical-chain-alert-watchdog.sh (set -uo pipefail, not -e).
#
# scripts/network-reach-alert-watchdog.sh -- #1001: strih/stream network-UNREACHABLE alert,
# DEV1-SIDE.
#
# WHY (#1001, live 2026-08-06 07:57-10:51 ~50 min + recurrence 2026-08-13): strih's optical NIC died
# and the box fell fully off the network -- no DHCP, ARP INCOMPLETE, OBS-WS + ssh + win-strih MCP all
# dead -- while stream's `NDI 2ME PGM` silently held the last frozen frame the whole time. NO Discord
# alert fired. Every existing watchdog probes a box it assumes is UP: obs-liveness (#391) polls OBS-WS
# GetStats (no WS on a dead box -> its own "no probe output = nothing to decide" short-circuit),
# obs-session (#979) "by design does NOT alert on unreachability", imag-obs/imag-power/optical-chain
# ssh INTO the box first. So a dead NIC / powered-off box / unplugged cable is nobody's job. The
# reachability question can only be answered by a prober that is UP while the target is DOWN -- dev1,
# which sits on the same rig LAN and already hosts every dev1-side alert timer + the airuleset
# checkout + Discord credentials (the SAME topology as imag-obs-alert-watchdog.sh #882 /
# imag-power-envelope-alert-watchdog.sh #1040 / optical-chain-alert-watchdog.sh #860).
#
# A DEV1 systemd --user timer probes strih + stream (their fleet rows) from dev1 with a
# MULTI-SIGNAL check -- ping OR the OBS-WS :4455 TCP port OR the bundle-state :8899 TCP port (both
# ports live on both boxes) -- so a single dropped ping or a Windows box that firewalls ICMP but
# answers TCP is never a false outage. A box is UNREACHABLE only when ALL THREE fail. The shared PURE
# net_reach_* decisions (scripts/lib/network-reach-health.sh) classify each box; the confirm-counter +
# alert throttle are the SAME pure obs_watchdog_confirm / obs_watchdog_alert_throttle
# (scripts/lib/obs-watchdog-decision.sh) #391/#882/#1040 already use -- no second alert mechanism.
# Per-box state, so strih and stream page independently. A recovery ("reachable again") ping fires
# once when a box we paged for returns.
#
# NOTE: the retired Windows strih PC carried an on-box NIC-fail self-heal watcher (issue 1199); it was
# removed with the PC (issue 1317 part 4). The production strih is the Linux strih-snv, which has no
# on-box self-heal -- this dev1-side alert is the only signal of a strih outage.
#
# DEV1-SIDE-OUTAGE GUARD: before deciding, probe a set of REFERENCE rig nodes (cam1/cam2/imag-nb --
# nodes that share the rig's network fate). If NONE answer, dev1's own path to the rig subnet is down
# (or the whole rig link stalled, e.g. an event-day mobile uplink) -> "nothing to decide" this pass,
# per-box state untouched, never a false "both OBS boxes down". Mirrors the siblings' "empty ssh probe
# = nothing to decide" discipline and encodes the ticket's own discriminator (every OTHER rig node up).
#
# Usage:
#   scripts/network-reach-alert-watchdog.sh            # one pass: measure -> decide -> alert
#   scripts/network-reach-alert-watchdog.sh --dry-run  # measure + decide + LOG only; never alert
#   scripts/network-reach-alert-watchdog.sh --help
set -uo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=scripts/lib/obs-watchdog-decision.sh
. "$HERE/lib/obs-watchdog-decision.sh"
# shellcheck source=scripts/lib/watchdog-common.sh
. "$HERE/lib/watchdog-common.sh"
# shellcheck source=scripts/lib/network-reach-health.sh
. "$HERE/lib/network-reach-health.sh"
# shellcheck source=scripts/lib/obs-fleet.sh
. "$HERE/lib/obs-fleet.sh"

DRY_RUN=0
case "${1:-}" in
  --dry-run) DRY_RUN=1 ;;
  --help | -h)
    sed -n '5,38p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
    exit 0
    ;;
  "") : ;;
  *) echo "network-reach-alert-watchdog: unknown arg '$1' (try --help)" >&2; exit 2 ;;
esac

# -- config (all env-overridable) ---------------------------------------------------------------
# The boxes to watch, as "name|ip" pairs (space-separated). strih/stream are permanent PAGING boxes;
# resolume (#811) is a TRAVELING CG box (RESOLUME-SNV) monitored here as a REPORT-ONLY node (see
# below) so it is watched without false-paging while powered off/away between events. Default
# DERIVED from the ONE declared fleet list (scripts/lib/obs-fleet.sh, #1296): strih, stream AND
# resolume. The fleet list carries resolume's HOST as the HOSTNAME `resolume.lan` (not a pinned IP):
# it currently resolves to one event-LAN DHCP address (DHCP -- may drift, and collides with `bridge`, an
# ACTIVE box, in targets.md) -- harmless for a report-only node: a wrong/colliding IP may LOG a
# FALSE reachable (e.g. bridge answering at .201 while resolume is off) or a false unreachable, but
# NEVER pages while report-only. Always confirm box identity with `getent hosts resolume.lan` + its
# OBS profile (rig-state-inspection.md §2) before ever relying on it as a paging node.
BOXES="${NETWORK_REACH_BOXES:-$(obs_fleet_boxes network-reach)}"
# Report-only boxes (space-separated NAMES): probed + classified + logged + per-box state-tracked
# exactly like any other, but they NEVER page (no alert, no recovery ping) -- for a TRAVELING box
# whose absence is the NORMAL state (resolume, #811). net_reach_box_is_report_only (lib) is the pure test.
# #1296: resolume is PROMOTED from report-only to a PAGING node automatically, ONLY while
# obs_fleet_is_home resolume holds (it resolves AND its OBS-WS :4455 answers -- the honest "home +
# serving" signal; RESOLUME-SNV carries no dantesync so the ticket's :8898 example is inert). When
# away, it STAYS report-only exactly as before #1296, so its normal absence never pages. The
# obs_fleet_is_home probe is computed ONLY when NETWORK_REACH_REPORT_ONLY_BOXES is UNSET, so an
# explicit env override (tests, or a supervisor forcing a state) wins byte-compatibly AND keeps the
# offline tests offline (no live probe).
if [ -z "${NETWORK_REACH_REPORT_ONLY_BOXES+set}" ]; then
  _nr_report_only_default="resolume-snv"
  if obs_fleet_is_home resolume-snv; then _nr_report_only_default=""; fi
  REPORT_ONLY_BOXES="$_nr_report_only_default"
else
  REPORT_ONLY_BOXES="$NETWORK_REACH_REPORT_ONLY_BOXES"
fi
OBS_WS_PORT="${NETWORK_REACH_OBS_WS_PORT:-4455}"       # OBS WebSocket, live on both OBS boxes
BUNDLE_PORT="${NETWORK_REACH_BUNDLE_PORT:-8899}"       # bundle-state HTTP, on strih/stream only (#650)
# Reference rig nodes that share the rig's network fate (cam1 cam2 imag-nb) -- the dev1-side-outage
# anchor. If NONE answer, dev1's own path to the rig subnet is down -> nothing to decide.
# issue 1316: 10.77.9.182 (imag-nb) DROPPED — the box was returned to the owner (dark), so it is a
# dead reference anchor that would WEAKEN the dev1-outage guard (a permanently-unreachable anchor
# reads like a dev1 path outage). The two cams remain as live anchors.
# read by fetch_bundle_json (scripts/lib/watchdog-common.sh): the box's lan_nic value, issue 1553
# shellcheck disable=SC2034
BUNDLE_PATH="/bundle-state.json" CURL_TIMEOUT="${NETWORK_REACH_CURL_TIMEOUT:-8}"
REFERENCE_HOSTS="${NETWORK_REACH_REFERENCE_HOSTS:-10.77.9.61 10.77.9.62}"

PING_COUNT="${NETWORK_REACH_PING_COUNT:-2}"
PING_TIMEOUT="${NETWORK_REACH_PING_TIMEOUT:-2}"        # per-packet wait (s); generous for event-day mobile link
TCP_TIMEOUT="${NETWORK_REACH_TCP_TIMEOUT:-4}"          # per TCP connect (s)

# 2-pass confirm before paging (matches the sibling watchdogs): a single full-LAN blip / packet storm
# must never page. A genuinely off-the-wire box stays down across the 5-min cadence.
CONFIRM_THRESHOLD="${NETWORK_REACH_ALERT_CONFIRM_THRESHOLD:-2}"
ALERT_THROTTLE_PASSES="${NETWORK_REACH_ALERT_THROTTLE_PASSES:-12}"   # ~1h at the 5-min cadence

NOTIFY="${AIRULESET_NOTIFY:-$HOME/devel/airuleset/airuleset.py}"
REPO_SLUG="${NETWORK_REACH_ALERT_REPO:-zbynekdrlik/camera-box}"

STATE_DIR="${NETWORK_REACH_ALERT_STATE_DIR:-${XDG_RUNTIME_DIR:-/tmp}}"
# A manual --dry-run defaults to a SEPARATE state file so it never consumes a pending recovery latch
# or advances the live throttle counters of the real timer (an explicit STATE_FILE override still
# wins, for a test that deliberately wants to inspect a specific state).
_state_default="$STATE_DIR/camera-box-network-reach-alert.state"
[ "$DRY_RUN" -eq 1 ] && _state_default="$STATE_DIR/camera-box-network-reach-alert-dryrun.state"
# shellcheck disable=SC2034  # read by scripts/lib/watchdog-common.sh
STATE_FILE="${NETWORK_REACH_ALERT_STATE_FILE:-$_state_default}"

log() { printf '%s [network-reach-alert-watchdog] %s\n' "$(date '+%Y-%m-%dT%H:%M:%S%z')" "$*" >&2; }

# -- I/O probes (dev1-local; NOT pure -- kept out of the lib) ------------------------------------
# probe_ping <ip> -> stdout: 1 (a reply came back) | 0
probe_ping() {
  local ip="$1"
  if ping -c "$PING_COUNT" -W "$PING_TIMEOUT" "$ip" >/dev/null 2>&1; then
    printf '1'
  else
    printf '0'
  fi
}
# probe_tcp <ip> <port> -> stdout: 1 (a TCP connect succeeded) | 0. Uses bash /dev/tcp so no
# netstat/nc dependency; `timeout` bounds a filtered/no-route port that would otherwise hang.
probe_tcp() {
  local ip="$1" port="$2"
  # $ip/$port passed as positional args ($0/$1), never interpolated into the -c string, so a
  # config value can never be shell-injected into the probe. The single quotes are DELIBERATE:
  # $0/$1 must expand in the INNER bash, not here.
  # shellcheck disable=SC2016
  if timeout "$TCP_TIMEOUT" bash -c 'exec 3<>/dev/tcp/"$0"/"$1"' "$ip" "$port" >/dev/null 2>&1; then
    printf '1'
  else
    printf '0'
  fi
}

# -- persisted per-box state (key=value lines) --------------------------------------------------
# read_state_field, write_state_field and clear_box_throttle live in
# scripts/lib/watchdog-common.sh.

# A REACHABLE box is not an incident: clear_box_throttle clears its confirm counter AND its throttle
# sig so a genuinely NEW outage later pages fresh instead of being dedup'd against a stale signature
# (mirrors the sibling reset discipline). It does NOT clear the `alerted` flag -- that is the
# recovery-ping latch, handled separately so a box we paged for still emits a "reachable again" ping.

# -- per-box decision --------------------------------------------------------------------------
# handle_box <box> <ip> <ping_ok> <ws_ok> <bundle_ok> — the probe results are gathered ONCE in main()
# (so they can also feed the dev1-side-outage anchor) and passed in, never re-probed here.
handle_box() {
  local box="$1" ip="$2" ping_ok="$3" ws_ok="$4" bundle_ok="$5" report_only="${6:-0}"
  local verdict
  verdict="$(net_reach_classify_box "$ping_ok" "$ws_ok" "$bundle_ok")"
  log "$box ($ip): ping=$ping_ok ws:$OBS_WS_PORT=$ws_ok bundle:$BUNDLE_PORT=$bundle_ok report_only=$report_only -> $verdict"

  if [ "$verdict" = "REACHABLE" ]; then
    # A report-only box never paged, so it has no recovery ping to fire -- log + clear only.
    if [ "$report_only" != "1" ]; then
      local was_alerted recover
      was_alerted="$(read_state_field "alerted_${box}" 0)"
      recover="$(net_reach_recovery_decision "$was_alerted" 1 | sed -n 's/^recover=//p')"
      if [ "$recover" = "1" ]; then
        if [ "$DRY_RUN" -eq 1 ]; then
          log "[dry-run] WOULD send recovery: $box reachable again"
        else
          log "RECOVERY: $box reachable again -- machine-channel only (#1206: recovery is not a phone ping)"
        fi
        write_state_field "alerted_${box}" 0
      fi
    else
      # A report-only box never latches alerted_<box>, but clear it defensively so a
      # required->report-only flip while the box was paged can never leak a stale recovery latch.
      write_state_field "alerted_${box}" 0
      log "[report-only] $box reachable (traveling box #811 -- no recovery ping)"
    fi
    clear_box_throttle "$box"
    return 0
  fi

  # UNREACHABLE -> confirm across consecutive passes before paging.
  local prev_confirm decision confirm act
  prev_confirm="$(read_state_field "confirm_${box}" 0)"
  decision="$(obs_watchdog_confirm "$prev_confirm" 1 "$CONFIRM_THRESHOLD")"
  confirm="$(printf '%s\n' "$decision" | sed -n 's/^confirm=//p')"
  act="$(printf '%s\n' "$decision" | sed -n 's/^act=//p')"
  write_state_field "confirm_${box}" "${confirm:-0}"
  log "$box confirm=$prev_confirm -> $confirm act=$act (threshold=$CONFIRM_THRESHOLD)"
  if [ "${act:-0}" != "1" ]; then
    log "$box UNREACHABLE this pass but not yet CONFIRMED across $CONFIRM_THRESHOLD passes -- holding"
    return 0
  fi

  # CONFIRMED outage. A REPORT-ONLY box (a traveling box, #811) is tracked + logged but NEVER pages
  # and never latches the recovery flag -- its absence is the normal state, so a page would be pure
  # noise. Flip it to a paging node by removing its name from NETWORK_REACH_REPORT_ONLY_BOXES.
  if [ "$report_only" = "1" ]; then
    # Report-only detail names ONLY the signals actually probed (ping + :4455); :8899 is deliberately
    # skipped for a report-only box (no bundle server), so net_reach_alert_detail's bundle field
    # would misleadingly imply a dead server that was never checked.
    local p_s="DOWN" w_s="DOWN"
    [ "$ping_ok" = "1" ] && p_s="up"
    [ "$ws_ok" = "1" ] && w_s="up"
    log "[report-only] $box CONFIRMED unreachable (ping $p_s, OBS-WS:$OBS_WS_PORT $w_s; :$BUNDLE_PORT not probed for a report-only box) -- traveling box (#811), NOT paging. Verify manually via ops SKILL resolume-snv."
    return 0
  fi

  # CONFIRMED outage -> latch the recovery flag, then throttle-dedup on the box signature.
  write_state_field "alerted_${box}" 1
  local current_sig prior_sig prior_passes throttle_out alert_now new_sig new_passes detail
  current_sig="netreach:${box}"
  prior_sig="$(read_state_field "alert_sig_${box}" "")"
  prior_passes="$(read_state_field "alert_passes_${box}" 0)"
  throttle_out="$(obs_watchdog_alert_throttle "$current_sig" "$prior_sig" "$prior_passes" "$ALERT_THROTTLE_PASSES")"
  alert_now="$(printf '%s\n' "$throttle_out" | sed -n 's/^alert_now=//p')"
  new_sig="$(printf '%s\n' "$throttle_out" | sed -n 's/^new_sig=//p')"
  new_passes="$(printf '%s\n' "$throttle_out" | sed -n 's/^new_passes=//p')"
  write_state_field "alert_sig_${box}" "$new_sig"
  write_state_field "alert_passes_${box}" "$new_passes"

  detail="$(net_reach_alert_detail "$box" "$ping_ok" "$ws_ok" "$bundle_ok")"

  if [ "$DRY_RUN" -eq 1 ]; then
    log "[dry-run] WOULD alert: $box CONFIRMED unreachable ($detail) alert_now=$alert_now"
    return 0
  fi
  if [ "${alert_now:-0}" = "1" ]; then
    log "ALERT: firing Discord notification for $box unreachable"
    python3 "$NOTIFY" notify --body \
      "🚨 nedostupný box ($REPO_SLUG): **$box** ($ip) je NEDOSTUPNÝ z dev1. ${detail}. Potvrdené počas ${CONFIRM_THRESHOLD} po sebe idúcich kontrol. Pravdepodobne mŕtvy NIC / vypnutý box / odpojený kábel — OBS-WS aj ssh aj MCP sú tmavé. Potrebný fyzický zásah — skontroluj box fyzicky (napájanie, sieťový kábel)." \
      --dedup-key "$(watchdog_notify_key "network-reach-$box" "$(date +%s)")" \
      >/dev/null 2>&1 || log "ALERT: airuleset.py notify failed (non-fatal)"
  else
    log "ALERT: suppressed by throttle (pass ${prior_passes}/${ALERT_THROTTLE_PASSES})"
  fi
}

# check_nic <box> <ip> <report_only> -- issue 1553: page a card that dropped out BETWEEN two passes. It is
# over when we see it, so there is no confirm pass; the new state is stored, so one drop pages once.
check_nic() {
  local box="$1" ip="$2" report_only="$3" cur prev event what
  cur="$(fetch_bundle_json "$ip" NETWORK_REACH_FETCH_CMD | bundle_json_facet lan_nic)" || cur=""
  [ -n "$cur" ] || return 0
  prev="$(read_state_field "nic_${box}" "")"
  event="$(net_reach_nic_event "$prev" "$cur")"
  write_state_field "nic_${box}" "$cur"
  log "$box network card: '$cur' (last pass '$prev') -> $event"
  case "$event" in
    card) what="sieťová karta na chvíľu zmizla z počítača (USB)" ;;
    link) what="sieťová linka na chvíľu spadla (kábel alebo port switcha)" ;;
    *) return 0 ;;
  esac
  if [ "$report_only" = "1" ] || [ "$DRY_RUN" -eq 1 ]; then
    log "$box: $event drop not paged (report_only=$report_only dry_run=$DRY_RUN)"
    return 0
  fi
  python3 "$NOTIFY" notify --body \
    "🚨 výpadok siete ($REPO_SLUG): **$box** ($ip): $what, od poslednej kontroly pred ~5 min. Karta: ${cur#* }. Počas výpadku nešiel obraz ani zvuk. Skontroluj kábel, port a adaptér." \
    --dedup-key "$(watchdog_notify_key "network-nic-$box" "$(date +%s)")" \
    >/dev/null 2>&1 || log "ALERT: airuleset.py notify failed (non-fatal)"
}

main() {
  log "pass start (dry_run=$DRY_RUN, boxes='$BOXES')"

  # -- gather each box's multi-signal probe ONCE (feeds both the anchor and the per-box decision) --
  local pair box ip names=() ips=() pings=() wss=() bundles=() ronly=()
  local reach_flags=()
  for pair in $BOXES; do
    box="${pair%%|*}"; ip="${pair##*|}"
    names+=("$box"); ips+=("$ip")
    local ro
    ro="$(net_reach_box_is_report_only "$box" "$REPORT_ONLY_BOXES" | sed -n 's/^report_only=//p')"
    ronly+=("$ro")
    local p w b
    p="$(probe_ping "$ip")"; w="$(probe_tcp "$ip" "$OBS_WS_PORT")"
    # A report-only box (resolume) has no bundle-state :8899 server -- skip that probe (it would only
    # ever read a meaningless "down"); classify it on ping OR :4455 only (#811).
    if [ "$ro" = "1" ]; then b=0; else b="$(probe_tcp "$ip" "$BUNDLE_PORT")"; fi
    pings+=("$p"); wss+=("$w"); bundles+=("$b")
    reach_flags+=("$([ "$(net_reach_classify_box "$p" "$w" "$b")" = REACHABLE ] && echo 1 || echo 0)")
  done

  # -- dev1-side-outage guard --------------------------------------------------------------------
  # dev1's path to the rig subnet is PROVEN up if ANY reference rig node answers ping OR any watched
  # box is itself reachable (a reachable box is direct proof of connectivity). Only when NOTHING is
  # reachable — no reference node AND neither box — is the pass "nothing to decide" (per-box state
  # left untouched), so a dev1-side uplink flap never false-pages both boxes. An EMPTY reference set
  # disables the guard (the box-reachability proof still applies), never silently muting the whole
  # watchdog.
  local ref anchor_flags=() anchor
  for ref in $REFERENCE_HOSTS; do
    anchor_flags+=("$(probe_ping "$ref")")
  done
  anchor_flags+=("${reach_flags[@]}")
  anchor="$(net_reach_any_reachable "${anchor_flags[@]}")"
  if [ "$anchor" != "1" ]; then
    log "no reference rig node AND no watched box reachable -- dev1-side path to the rig subnet is down -- nothing to decide this pass"
    log "pass end"
    return 0
  fi

  local i
  for i in "${!names[@]}"; do
    handle_box "${names[$i]}" "${ips[$i]}" "${pings[$i]}" "${wss[$i]}" "${bundles[$i]}" "${ronly[$i]}"
    [ "${bundles[$i]}" != "1" ] || check_nic "${names[$i]}" "${ips[$i]}" "${ronly[$i]}"
  done
  log "pass end"
}

# Run only when EXECUTED (systemd/CLI). Sourcing (tests) only defines the functions above.
if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
  main
fi
