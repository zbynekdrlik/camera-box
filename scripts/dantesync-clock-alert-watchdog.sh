#!/usr/bin/env bash
# scripts/dantesync-clock-alert-watchdog.sh -- see the extended header below.
set -euo pipefail
# A watchdog must SURVIVE every per-pass failure and keep polling on the next timer tick, so it
# runs with `-e` OFF -- the sibling convention (genlock-lock / audio-lag / bundle-state /
# network-reach alert watchdogs all use `set -uo pipefail`, NOT -e). The `set -euo pipefail` above
# satisfies the new-.sh script-failure-policy check; this turns -e back off so one node's
# fetch/decision hiccup never aborts the whole pass.
set +e
set -uo pipefail
#
# scripts/dantesync-clock-alert-watchdog.sh -- #1307: dev1-side ALERT watchdog for the fleet losing
# the DANTE (PTP) CLOCK.
#
# WHY (#1307 / #1297, owner ruling ROZHODNUTÉ 2026-09-13): the camboxes cam1-7 are HEADLESS (no
# desktop, no operator) -- their only path to a human is dev1 -> Discord. On 2026-09-13 the Yamaha
# AIC128-D PTP grandmaster's DHCP lease moved off 10.77.9.184, every node's gm_allowlist stopped
# matching, the WHOLE fleet silently ran NTP-only for hours (mode=ACQ is_locked=false; strih as NTP
# master stepping 165x/h) and NOBODY noticed until the release E2E gate failed. The owner's rule
# (verbatim): "nech kazdu minutu chodia notifikacie ze nemaju dante clock ... byt o tom dokolecka
# notifikovany". This watchdog closes that gap: every 60s it reads EVERY dantesync node's
# http://<ip>:8898/status and pages (repeatedly, while it persists) when a node is NOT PTP-locked to
# the rig grandmaster, or the grandmaster DNS name stops resolving, or the resolved grandmaster IP
# MOVES between passes.
#
# PRODUCTION-CRITICAL RE-PING (owner ruling): unlike the one-ping-per-incident sibling watchdogs,
# this class must re-ping while the fault PERSISTS. Mechanism (no new notify channel): a TIME-
# BUCKETED airuleset --dedup-key (dante-clock-<box>-<floor(now/REPING_INTERVAL_S)>, 600s default,
# floor 60). Within a bucket an identical state EDITS the card (no ping); every new bucket is a fresh
# ping. Recovery is ONE machine-channel log line, never a phone ping. The bucket + the verdict are
# computed by the PURE scripts/dantesync_clock_decision.py (the #1199 python-mirror pattern) so the
# cadence + grading are exhaustively unit-tested under Tier-0 (#557 kills local cargo).
#
# DETECTION ONLY (alert-only) -- there is deliberately NO auto-action. The cure for a lost clock is a
# rig-ops decision (fix the grandmaster DNS/DHCP, restart dantesync, re-provision an allowlist), not
# something a dev1 timer should drive blind.
#
# GRADING REUSE: the per-node verdict mirrors scripts/clock-offset-guard.sh's field semantics
# (ptp_locked_from_pipe_json: is_locked + mode in NANO/LOCK; gm_matches_expected: gm_source_ip vs the
# rig grandmaster; ntp_master_step_storm_verdict: the ntp_step_storm boolean) -- the SAME :8898/status
# fields the E2E gate (scripts/dantesync-gate.sh) grades. The grandmaster address is resolved from the
# DNS name video-clock.lan via scripts/lib/rig-grandmaster.sh (#1307), the ONE source of truth. The
# #1119 storm signal is dantesync's OWN ntp_step_storm boolean (its 120/h alarm) -- there is no
# camera-box numeric storm literal to re-hardcode; ntp_steps_last_hour is carried in the reason only.
#
# NODE ROSTER (issue 1372: DERIVED from the ONE declared dantesync fleet, scripts/lib/dantesync-fleet.sh):
# every camera camera_resolve knows (incl. those retired from CAMERA_ACTIVE_SET -- still powered,
# still running dantesync), dev1 (the local node), the OBS boxes resolved via obs-fleet.sh's
# obs_fleet_host (issue 1317: strih-snv is the production strih since M4; imag is retired), and any
# always-home non-camera node (the `fixed` arm; none since the audio-VLAN PCs mbc + fohabl went to
# dsync, issue 1487). resolume is a TRAVELING CG box: paged only while
# obs_fleet_is_home resolume holds (the #1296 condition); away -> skipped (never a false page against
# a box that is simply not here). An OFF cam reads UNREACHABLE -> SKIP (deferred to the #1001
# network-reach watchdog), never a page. Each node is graded against ITS role's grandmaster: the
# video nodes against video-clock.lan, the audio-VLAN nodes against the audio grandmaster
# (DANTESYNC_AUDIO_GM_HOST, the Audinate device -- the same clock on the other VLAN).
#
# Usage:
#   scripts/dantesync-clock-alert-watchdog.sh            # one pass: fetch -> decide -> alert
#   scripts/dantesync-clock-alert-watchdog.sh --dry-run  # fetch + decide + LOG only; never alert
#   scripts/dantesync-clock-alert-watchdog.sh --help

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=scripts/lib/obs-watchdog-decision.sh
. "$HERE/lib/obs-watchdog-decision.sh"
# shellcheck source=scripts/lib/watchdog-common.sh
. "$HERE/lib/watchdog-common.sh"
# shellcheck source=scripts/lib/obs-fleet.sh
. "$HERE/lib/obs-fleet.sh"
# shellcheck source=scripts/lib/rig-grandmaster.sh
. "$HERE/lib/rig-grandmaster.sh"
# shellcheck source=scripts/lib/watchdog-tcp-probe.sh
. "$HERE/lib/watchdog-tcp-probe.sh"
# shellcheck source=scripts/camera-set.sh
. "$HERE/camera-set.sh"
# shellcheck source=scripts/lib/dantesync-fleet.sh
. "$HERE/lib/dantesync-fleet.sh"
# issue 1545: "is this venue in a production?" -- the issue-1441 rule the A/V pagers use (SNV = rig
# EVENT mode off the cam2 painter, else the venue's stream box streams; unknown = a production).
# shellcheck source=scripts/lib/rig-mode-state.sh
. "$HERE/lib/rig-mode-state.sh"
# avsync-venues.sh pulls strih-box-facts.sh into the shellcheck closure (issue 1395: memory); it is
# linted on its own as an input file.
# shellcheck source=/dev/null
. "$HERE/lib/avsync-venues.sh"
# shellcheck source=scripts/lib/avsync-production.sh
. "$HERE/lib/avsync-production.sh"

DRY_RUN=0
PRODUCTION_READ_VENUE=""
case "${1:-}" in
  --dry-run) DRY_RUN=1 ;;
  # issue 1545 (internal): one bounded production read for VENUE, run by venue_production under
  # `timeout` (a bash function cannot be timed out in-process). Prints yes | no | unknown.
  --production-read)
    PRODUCTION_READ_VENUE="${2:-}"
    # no venue: answer unknown, never fall through to a live (notifying) pass
    [ -n "$PRODUCTION_READ_VENUE" ] || { printf 'unknown\n'; exit 0; }
    ;;
  --help | -h)
    sed -n '10,60p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
    exit 0
    ;;
  "") : ;;
  *) echo "dantesync-clock-alert-watchdog: unknown arg '$1' (try --help)" >&2; exit 2 ;;
esac

# -- config (all env-overridable) ---------------------------------------------------------------
# The cam nodes to watch (space-separated NAMES). Default = every camera of the dantesync fleet
# (issue 1372: dantesync_fleet_camera_names, the camera_resolve walk -- never a literal range) --
# NOT CAMERA_ACTIVE_SET, which can exclude a camera retired from measurement that is still powered
# and still running dantesync (so it can silently lose the clock too). Each name resolves to its IP
# via camera-set.sh's camera_resolve (single source of truth, no second IP literal). issue 1413: only
# the HOME venue's cameras (the strih-snv.env STRIH_CAMERAS list, `always` rows); a camera that moved to
# Poprad is a `reach` row of the fleet and is watched once, through DANTE_CLOCK_REACH_NODES below, at
# its dev1-reachable PP address against the PP grandmaster.
DANTE_CLOCK_CAM_NODES="${DANTE_CLOCK_CAM_NODES-$(dantesync_fleet_graded_here "$(dantesync_fleet_camera_names)")}"
# The OBS-box dantesync nodes (space-separated NAMES); IPs + the resolume home-gate come from
# obs-fleet.sh. imag(-nb) IS a dantesync node; resolume is the traveling CG box.
# issue 1316: `imag` DROPPED from the default — imag-nb was returned to the owner (dark), so it is
# no longer a dantesync node. (obs_fleet_is_home imag is also `retired`/false now, so even if named
# it would SKIP; dropping it from the default removes the dead ssh/probe entirely.)
# issue 1317 (M4 cut-over 20.9.2026): the production strih is `strih-snv` (the Linux notebook at
# strih-snv, the NTP master since M4); the Windows `strih` row is retired from obs-fleet.sh, so the
# old `strih` name would resolve to nothing and silently drop the strih from clock paging.
# issue 1372: derived from the dantesync fleet (its obsfleet-gated rows; a `retired` obs-fleet box
# drops out there).
DANTE_CLOCK_OBS_NODES="${DANTE_CLOCK_OBS_NODES-$(dantesync_fleet_graded_here "$(dantesync_fleet_names homegate=obsfleet)")}"
# issue 1487: every default below drops the nodes dsync grades itself (DSYNC_GRADED_NODES in
# dantesync-fleet.sh: alex-nb) -- one grader per node; an explicit override is kept as given.
# issue 1372: the FIXED non-camera nodes (always home). Empty by default since 15.11.2026: its nodes,
# the audio-VLAN PCs mbc + fohabl, went to dsync (issue 1487). Probed like any remote node; box-up = ssh :22; graded against their role's grandmaster.
DANTE_CLOCK_FIXED_NODES="${DANTE_CLOCK_FIXED_NODES-$(dantesync_fleet_graded_here "$(dantesync_fleet_fixed_names)")}"
# issue 1412: the `reach` nodes -- the Poprad (PP) boxes, read only while their ssh port answers
# (dantesync_fleet_present: dev1 reaches them only through the companion-pp subnet route). An
# unreachable one is skipped (no fetch, no page); a reachable one is graded like a fixed node
# (box-up = ssh :22) against ITS venue's grandmaster, never video-clock.lan.
DANTE_CLOCK_REACH_NODES="${DANTE_CLOCK_REACH_NODES-$(dantesync_fleet_graded_here "$(dantesync_fleet_names homegate=reach)")}"
# #1313: the LOCAL node(s) -- dev1 itself. dev1 runs dantesync too (its clock feeds every dev1-hosted
# gate: clock-offset-painter-gate.sh, the recording-verdict wall references, every date-stamped gate
# window), yet it is NOT a probed cam/obs node -- so on 14.9.2026 it silently sat NTP-only for ~a day
# (gm_allowlist on the retired literal + a fleet roll that skipped it) unpaged, the dev1 watchdog that
# would have paged it runs ON dev1 and never looked at 127.0.0.1:8898. A local node is probed on the
# loopback :8898 with NO ssh/TCP reach probe (the box is by definition up -- the watchdog runs on it),
# graded with the SAME verdicts (analyze_local / the DECIDE --local flag). Space-separated NAMES.
DANTE_CLOCK_LOCAL_NODES="${DANTE_CLOCK_LOCAL_NODES-$(dantesync_fleet_graded_here "$(dantesync_fleet_names homegate=local)")}"
# The loopback address the local node's :8898 is probed on (override for Tier-0 fixtures).
DANTE_CLOCK_LOCAL_IP="${DANTE_CLOCK_LOCAL_IP:-127.0.0.1}"

STATUS_PORT="${DANTE_CLOCK_STATUS_PORT:-8898}"          # dantesync#47 network status endpoint
STATUS_PATH="${DANTE_CLOCK_STATUS_PATH:-/status}"
CURL_TIMEOUT="${DANTE_CLOCK_CURL_TIMEOUT:-10}"          # :8898 HTTP fetch (s)

# #1308: when :8898 is unreachable, probe box UP-ness (a cheap TCP connect, watchdog-tcp-probe.sh) to
# discriminate a live box with dead dantesync HTTP (NO_DANTESYNC page) from a box genuinely down
# (SKIP, defer #1001). Cams (Linux) -> ssh :22; OBS boxes (Windows/imag) -> OBS-WS :4455 / bundle
# :8899 / ssh :22 (network-reach's own REACHABLE-iff-ANY rule). All false-page-safe: no port open ->
# box_up=0 -> SKIP, never a false NO_DANTESYNC.
TCP_TIMEOUT="${DANTE_CLOCK_TCP_TIMEOUT:-4}"             # per box-up TCP connect (s)

# #1309: when :8898 IS reachable, ALSO read the ssh MANAGEMENT banner off :22 (CAM/Linux nodes
# only) to catch the 2026-09-13 half-dead wedge -- dantesync alive but sshd resets at kex (the box
# is unmanageable while it still looks alive). A plain TCP connect stays UP during that wedge, so we
# read the BANNER, not just the open port (watchdog_probe_ssh_banner). false-page-safe: only a
# reset/timeout with :8898 STILL answering pages MGMT_DEAD.
SSH_BANNER_TIMEOUT="${DANTE_CLOCK_SSH_BANNER_TIMEOUT:-5}"   # per ssh banner read (s)

# updated_ts freshness: a reachable-but-STALE payload (HTTP alive, servo/updated_ts frozen) is a
# silent clock loss the E2E gate already fails on -- page it. Default 300s (mirrors the gate's
# DANTESYNC_OFFSET_FRESHNESS_S), generous over the ~30s updated_ts cadence.
FRESHNESS_S="${DANTE_CLOCK_FRESHNESS_S:-300}"

# 2-pass confirm before the FIRST page (matches the siblings): a single blipped reading (a daemon
# reload, a one-tick relock) must never fire. A genuine loss persists across the 60s cadence.
CONFIRM_THRESHOLD="${DANTE_CLOCK_CONFIRM_THRESHOLD:-2}"

# Production-critical re-ping bucket (owner ruling): while the fault persists, re-ping every
# REPING_INTERVAL_S. The pure module floors this at 60s.
REPING_INTERVAL_S="${DANTE_CLOCK_REPING_INTERVAL_S:-600}"

# issue 1545: a confirmed clock loss (NO_CLOCK / NO_DANTESYNC / DNS_UNRESOLVABLE) in a venue that is
# in a PRODUCTION also goes out as ONE airuleset `page:dante-clock-<venue>` per venue per pass (the
# only key class the owner policy lets reach the phone; airuleset caps it at one message per check
# per 10 min). The production read (a cam2 login for SNV) runs only when such a page is due, once per
# venue, and is cached this long across passes (a cambox login writes 11 journal lines).
PRODUCTION_TTL_S="${DANTE_CLOCK_PRODUCTION_TTL_S:-300}"
[[ "$PRODUCTION_TTL_S" =~ ^[0123456789]+$ ]] || PRODUCTION_TTL_S=300
# The whole production read (cam2 rig-mode ssh, then maybe the stream box OBS-WS) is bounded by this
# (s); a read that does not finish in time is `unknown` (= a page). GNU `timeout 0` means no bound, so
# only a positive whole number is taken.
PRODUCTION_TIMEOUT_S="${DANTE_CLOCK_PRODUCTION_TIMEOUT:-25}"
[[ "$PRODUCTION_TIMEOUT_S" =~ ^[123456789][0123456789]*$ ]] || PRODUCTION_TIMEOUT_S=25
# DANTE_CLOCK_PRODUCTION_CMD (test seam): an executable run as `<cmd> <venue>` printing yes|no|unknown
# in place of the live read (avsync_venue_production_live).
# The pages queued this pass: venue -> "; "-joined box lines, in first-seen venue order.
declare -A PAGE_LINES=()
PAGE_VENUES=""
# confirm_then_alert sets this to 1 when it fired the alert this call (the page queue keys on it).
CTA_FIRED=0

DECIDE="${DANTE_CLOCK_DECIDE:-$HERE/dantesync_clock_decision.py}"
NOTIFY="${AIRULESET_NOTIFY:-$HOME/devel/airuleset/airuleset.py}"
REPO_SLUG="${DANTE_CLOCK_ALERT_REPO:-zbynekdrlik/camera-box}"

# #1308: the ONE dantesync version pin (dantesync-version-reading.md / early-gate-pin-doctrine). The
# gate is source-guarded (exposes DANTESYNC_VERSION_PIN above its own BASH_SOURCE guard), so sourcing
# it in a SUBSHELL yields the pin without leaking its `set -e` into this watchdog. A mismatch is
# REPORTED in the card/log text, never a page. DANTE_CLOCK_VERSION_PIN overrides (Tier-0 fixtures).
VERSION_GATE="${DANTE_CLOCK_VERSION_GATE:-$HERE/dantesync-version-gate.sh}"

STATE_DIR="${DANTE_CLOCK_ALERT_STATE_DIR:-${XDG_RUNTIME_DIR:-/tmp}}"
_state_default="$STATE_DIR/camera-box-dantesync-clock-alert.state"
[ "$DRY_RUN" -eq 1 ] && _state_default="$STATE_DIR/camera-box-dantesync-clock-alert-dryrun.state"
# shellcheck disable=SC2034  # read by scripts/lib/watchdog-common.sh
STATE_FILE="${DANTE_CLOCK_ALERT_STATE_FILE:-$_state_default}"

log() { printf '%s [dantesync-clock-alert-watchdog] %s\n' "$(date '+%Y-%m-%dT%H:%M:%S%z')" "$*" >&2; }

# -- roster: NAME|IP|HOMEGATE[|ROLE] lines -------------------------------------------------------
# HOMEGATE ∈ always (cams: probe unconditionally; an OFF box -> UNREACHABLE -> SKIP) |
# obsfleet (obs_fleet_is_home decides -- always-true for strih-snv/stream, false for a retired box, the traveling gate for
# resolume) | local (#1313: dev1 itself -- loopback :8898, NO ssh/TCP reach probe, box up by
# definition so a dead :8898 is NO_DANTESYNC not SKIP) | fixed (issue 1372: an always-home
# non-camera node; box-up = ssh :22, no ssh-banner management axis). ROLE (issue
# 1372) picks the grandmaster the node is graded against (video | audio | ntp-master; absent =
# video). DANTE_CLOCK_NODES (space-separated NAME|IP[|HOMEGATE[|ROLE]]) overrides the whole roster.
build_roster() {
  if [ -n "${DANTE_CLOCK_NODES:-}" ]; then
    # NOTE: a full DANTE_CLOCK_NODES override REPLACES the whole roster -- it drops the `local` node
    # (dev1) too, exactly as it drops cams/obs. Include dev1 explicitly (e.g. a `dev1|127.0.0.1|local`
    # triple) when pinning the roster, else the #1313 dev1 blind spot silently reopens.
    printf '%s\n' $DANTE_CLOCK_NODES
    return 0
  fi
  local n host
  # #1313: the local node(s) first -- dev1 on the loopback, homegate `local` (no camera_resolve /
  # obs_fleet_host lookup: the address is the fixed loopback, the box is by definition up).
  for n in $DANTE_CLOCK_LOCAL_NODES; do
    printf '%s|%s|local|%s\n' "$n" "$DANTE_CLOCK_LOCAL_IP" "$(_roster_role "$n")"
  done
  for n in $DANTE_CLOCK_CAM_NODES; do
    if camera_resolve "$n" >/dev/null 2>&1; then
      printf '%s|%s|always|%s\n' "$n" "$CAMERA_IP" "$(_roster_role "$n")"
    else
      log "roster: camera_resolve failed for '$n' -- skipping (check camera-set.sh)"
    fi
  done
  for n in $DANTE_CLOCK_OBS_NODES; do
    host="$(obs_fleet_host "$n" 2>/dev/null || true)"
    if [ -n "$host" ]; then
      printf '%s|%s|obsfleet|%s\n' "$n" "$host" "$(_roster_role "$n")"
    else
      log "roster: obs_fleet_host failed for '$n' -- skipping (check obs-fleet.sh)"
    fi
  done
  # issue 1372: the fixed non-camera nodes -- address + role from the dantesync fleet.
  for n in $DANTE_CLOCK_FIXED_NODES; do
    host="$(dantesync_fleet_field "$n" addr 2>/dev/null || true)"
    if [ -n "$host" ]; then
      printf '%s|%s|fixed|%s\n' "$n" "$host" "$(_roster_role "$n")"
    else
      log "roster: dantesync_fleet_field failed for '$n' -- skipping (check dantesync-fleet.sh)"
    fi
  done
  # issue 1412: the reach-gated nodes (the PP boxes) -- address + role from the dantesync fleet.
  for n in $DANTE_CLOCK_REACH_NODES; do
    host="$(dantesync_fleet_field "$n" addr 2>/dev/null || true)"
    if [ -n "$host" ]; then
      printf '%s|%s|reach|%s\n' "$n" "$host" "$(_roster_role "$n")"
    else
      log "roster: dantesync_fleet_field failed for '$n' -- skipping (check dantesync-fleet.sh)"
    fi
  done
}

# _roster_role <name> -> the node's dantesync-fleet role (video when the fleet does not know it).
_roster_role() {
  dantesync_fleet_field "$1" role 2>/dev/null || printf 'video'
}

# -- I/O probe (dev1-local; NOT pure) -----------------------------------------------------------
# fetch_status_json <ip> -> prints the :8898/status JSON body to stdout, returns 0 iff a 200 with a
# body starting `{` came back. A curl failure or a wedged non-JSON answer returns 1 (box_reachable=0
# -> SKIP; deferred to #1001). DANTE_CLOCK_FETCH_CMD (Tier-0 seam, mirrors genlock-lock's
# GENLOCK_LOCK_FETCH_CMD): when set, it is invoked as `<cmd> <ip>` and its stdout REPLACES curl -- so
# a --dry-run against captured fixtures needs no live box.
fetch_status_json() {
  local ip="$1" body
  if [ -n "${DANTE_CLOCK_FETCH_CMD:-}" ]; then
    body="$("$DANTE_CLOCK_FETCH_CMD" "$ip" 2>/dev/null)" || return 1
  else
    body="$(curl -fsS --max-time "$CURL_TIMEOUT" "http://${ip}:${STATUS_PORT}${STATUS_PATH}" 2>/dev/null)" \
      || return 1
  fi
  body="${body#"${body%%[![:space:]]*}"}"   # strip leading whitespace
  case "$body" in
    \{*) printf '%s' "$body"; return 0 ;;
    *) return 1 ;;
  esac
}

# box_up_probe <name> <ip> <homegate> -> stdout: 1 (box proven up via a TCP connect) | 0 (no probed
# port answered -> treated as down). Consulted ONLY when :8898 is unreachable (#1308). Cams probe
# ssh :22; OBS boxes probe OBS-WS :4455 / bundle :8899 / ssh :22 (up iff ANY answers, mirroring
# network-reach's REACHABLE-iff-ANY rule). false-page-safe: nothing open -> 0 -> SKIP. Reuses the
# shared watchdog-tcp-probe.sh mechanism, never a novel probe. DANTE_CLOCK_BOX_UP_CMD (Tier-0 seam,
# mirrors DANTE_CLOCK_FETCH_CMD): when set, invoked as `<cmd> <name> <ip> <homegate>`, stdout REPLACES
# the real probe so a --dry-run needs no live box.
box_up_probe() {
  local name="$1" ip="$2" homegate="$3"
  if [ -n "${DANTE_CLOCK_BOX_UP_CMD:-}" ]; then
    "$DANTE_CLOCK_BOX_UP_CMD" "$name" "$ip" "$homegate" 2>/dev/null || printf '0'
    return 0
  fi
  if [ "$homegate" = "local" ]; then
    # #1313: dev1 is up by definition -- the watchdog runs ON it. No reach probe; a dead :8898 is a
    # crashed daemon (NO_DANTESYNC), never a down box (SKIP). --local also forces box_up=1 in the
    # DECIDE, so this is belt-and-suspenders + it skips a pointless connect to 127.0.0.1:22.
    printf '1'; return 0
  fi
  if [ "$homegate" = "obsfleet" ]; then
    [ "$(watchdog_probe_tcp "$ip" 4455 "$TCP_TIMEOUT")" = "1" ] && { printf '1'; return 0; }
    [ "$(watchdog_probe_tcp "$ip" 8899 "$TCP_TIMEOUT")" = "1" ] && { printf '1'; return 0; }
    [ "$(watchdog_probe_tcp "$ip" 22 "$TCP_TIMEOUT")" = "1" ] && { printf '1'; return 0; }
    printf '0'; return 0
  fi
  watchdog_probe_tcp "$ip" 22 "$TCP_TIMEOUT"
}

# mgmt_ssh_probe <name> <ip> <homegate> -> stdout: 1 (ssh banner read back) | 0 (connect
# reset/timeout at kex, i.e. the #1309 half-dead signature) | "" (NOT probed). The #1309 management
# axis is a CAM-node concern (Linux, homegate=always); OBS/Windows boxes ("" -> --mgmt-ssh-ok
# omitted) keep their #732/#1001 coverage and have different ssh-banner semantics. Consulted ONLY
# when :8898 answered (see handle_node). Reuses the shared watchdog_probe_ssh_banner -- never a novel
# probe. DANTE_CLOCK_MGMT_SSH_CMD (Tier-0 seam, mirrors DANTE_CLOCK_BOX_UP_CMD): when set, invoked as
# `<cmd> <name> <ip> <homegate>`, stdout REPLACES the real probe so a --dry-run needs no live box.
mgmt_ssh_probe() {
  local name="$1" ip="$2" homegate="$3"
  if [ -n "${DANTE_CLOCK_MGMT_SSH_CMD:-}" ]; then
    "$DANTE_CLOCK_MGMT_SSH_CMD" "$name" "$ip" "$homegate" 2>/dev/null || printf ''
    return 0
  fi
  [ "$homegate" = "always" ] || { printf ''; return 0; }
  watchdog_probe_ssh_banner "$ip" 22 "$SSH_BANNER_TIMEOUT"
}

# resolve_version_pin -> the ONE dantesync version pin on stdout (empty if unresolvable). Sourced from
# dantesync-version-gate.sh in a SUBSHELL (isolates its `set -e`; the gate's source-guard exposes only
# the pin + pure parser). DANTE_CLOCK_VERSION_PIN overrides (Tier-0). A mismatch is report-only.
resolve_version_pin() {
  if [ -n "${DANTE_CLOCK_VERSION_PIN:-}" ]; then printf '%s' "$DANTE_CLOCK_VERSION_PIN"; return 0; fi
  [ -r "$VERSION_GATE" ] || { printf ''; return 0; }
  # shellcheck source=scripts/dantesync-version-gate.sh
  ( . "$VERSION_GATE" >/dev/null 2>&1; printf '%s' "${DANTESYNC_VERSION_PIN:-}" ) 2>/dev/null || printf ''
}

# -- persisted per-key state (key=value lines) -- verbatim shape from the genlock-lock sibling -----
# read_state_field / write_state_field live in scripts/lib/watchdog-common.sh.

# now_epoch -> seconds since the epoch (injectable for tests via DANTE_CLOCK_NOW).
now_epoch() { printf '%s' "${DANTE_CLOCK_NOW:-$(date +%s)}"; }

# bucketed_key <base> -> the time-bucketed --dedup-key. #1308: this now delegates to the ONE shared
# watchdog_notify_key bash twin (sourced from obs-watchdog-decision.sh), the SAME helper every other
# production-critical watchdog uses -- not the private python dedup-key path (identical output, one
# source of truth). now_epoch stays injectable via DANTE_CLOCK_NOW for deterministic tests.
bucketed_key() {
  watchdog_notify_key "$1" "$(now_epoch)" "$REPING_INTERVAL_S" 2>/dev/null || printf '%s\n' "$1"
}

# fire_alert <dedup-base> <emoji-body...> -- the ONE ALERT emit seam. Always computes a time-bucketed
# --dedup-key (owner ruling: re-ping while it persists; airuleset edits the card within a bucket).
fire_alert() {
  local base="$1"; shift
  local key; key="$(bucketed_key "$base")"
  if [ "$DRY_RUN" -eq 1 ]; then
    log "[dry-run] WOULD alert (dedup-key=$key): $*"
    return 0
  fi
  python3 "$NOTIFY" notify --body "$*" --dedup-key "$key" \
    >/dev/null 2>&1 || log "ALERT: airuleset.py notify failed (non-fatal)"
}

# confirm_then_alert <state-key-suffix> <fault 0|1> <dedup-base> <body...>
#   Drives obs_watchdog_confirm (2-pass) on the fault, latches `alerted_<suffix>` for recovery, and
#   -- once confirmed -- calls fire_alert EVERY pass (the time-bucket, not a per-pass throttle,
#   controls the re-ping cadence). A cleared fault logs a machine-channel recovery once.
confirm_then_alert() {
  local suffix="$1" fault="$2" base="$3"; shift 3
  local prev decision confirm act
  CTA_FIRED=0
  prev="$(read_state_field "confirm_${suffix}" 0)"
  decision="$(obs_watchdog_confirm "$prev" "$fault" "$CONFIRM_THRESHOLD")"
  confirm="$(printf '%s\n' "$decision" | sed -n 's/^confirm=//p')"
  act="$(printf '%s\n' "$decision" | sed -n 's/^act=//p')"
  write_state_field "confirm_${suffix}" "${confirm:-0}"

  if [ "$fault" != "1" ]; then
    # healthy this pass: recovery latch (machine-channel only, #1206), never a phone ping.
    local was_alerted
    was_alerted="$(read_state_field "alerted_${suffix}" 0)"
    if [ "$was_alerted" = "1" ]; then
      if [ "$DRY_RUN" -eq 1 ]; then
        log "[dry-run] WOULD send recovery: ${suffix} back to healthy"
      else
        log "RECOVERY: ${suffix} clock healthy again -- machine-channel only (#1206: recovery is not a phone ping)"
      fi
      write_state_field "alerted_${suffix}" 0
    fi
    return 0
  fi

  if [ "${act:-0}" != "1" ]; then
    log "${suffix} fault this pass but not yet CONFIRMED across $CONFIRM_THRESHOLD passes -- holding"
    return 0
  fi
  write_state_field "alerted_${suffix}" 1
  fire_alert "$base" "$@"
  CTA_FIRED=1
}

# -- the production page (issue 1545) ------------------------------------------------------------
# node_venue <role> -> the venue whose production a node's clock serves: a venue role's own venue
# (video-pp / ntp-master-pp -> pp), every other node the home venue (the SNV rig, dev1, audio).
node_venue() {
  dantesync_fleet_role_venue "${1:-}" 2>/dev/null || printf '%s' "$DANTESYNC_FLEET_HOME_VENUE"
}

# queue_page <venue> <line> -- a confirmed clock loss that fired this pass joins its venue's page.
queue_page() {
  local venue="$1" line="$2"
  if [ -z "${PAGE_LINES[$venue]+x}" ]; then
    PAGE_LINES[$venue]="$line"
    PAGE_VENUES="${PAGE_VENUES:+$PAGE_VENUES }$venue"
  else
    PAGE_LINES[$venue]="${PAGE_LINES[$venue]}; $line"
  fi
}

# venue_production <venue> -> yes | no | unknown. Cached in the state file for PRODUCTION_TTL_S;
# anything but yes/no reads unknown (a broken probe must never silence a broadcast).
venue_production() {
  local venue="$1" now at cached answer
  now="$(now_epoch)"
  cached="$(read_state_field "production_${venue}" "")"
  at="$(read_state_field "production_at_${venue}" "")"
  if [ -n "$cached" ] && [[ "$at" =~ ^[0123456789]+$ ]] && [ "$now" -ge "$at" ] \
    && [ $((now - at)) -lt "$PRODUCTION_TTL_S" ]; then
    printf '%s\n' "$cached"
    return 0
  fi
  if [ -n "${DANTE_CLOCK_PRODUCTION_CMD:-}" ]; then
    answer="$(timeout "$PRODUCTION_TIMEOUT_S" "$DANTE_CLOCK_PRODUCTION_CMD" "$venue" 2>/dev/null || true)"
  elif [ "$DRY_RUN" -eq 1 ] && [ -z "${AVSYNC_PRODUCTION:-}" ]; then
    # --dry-run (the handover check's clock item, a hand run) never logs into cam2 or dials OBS-WS:
    # it reports what a live pass would do with an unread state (unknown = page), caches nothing.
    log "production at $venue not read in --dry-run (no rig login) -- treated as unknown: a live pass pages unless the venue reads no production"
    printf 'unknown\n'
    return 0
  else
    answer="$(timeout "$PRODUCTION_TIMEOUT_S" bash "${BASH_SOURCE[0]}" --production-read "$venue" 2>/dev/null || true)"
  fi
  case "$answer" in
    yes | no) : ;;
    *) answer=unknown ;;
  esac
  write_state_field "production_${venue}" "$answer"
  write_state_field "production_at_${venue}" "$now"
  printf '%s\n' "$answer"
}

# fire_page <venue> <body...> -- the airuleset page: class, time-bucketed by the shared helper
# (watchdog_notify_key stays on the notify line, the #1206 sweep checks it).
fire_page() {
  local venue="$1"; shift
  if ! [[ "$venue" =~ ^[abcdefghijklmnopqrstuvwxyz0123456789][abcdefghijklmnopqrstuvwxyz0123456789.-]*$ ]]; then
    log "ERROR: venue '$venue' is not a valid airuleset page check name -- the page would be suppressed; not sent"
    return 0
  fi
  if [ "$DRY_RUN" -eq 1 ]; then
    log "[dry-run] WOULD page (page:dante-clock-${venue}): $*"
    return 0
  fi
  python3 "$NOTIFY" notify --body "$*" --dedup-key "page:dante-clock-${venue}:$(watchdog_notify_key "dante-clock-page-${venue}" "$(now_epoch)" "$REPING_INTERVAL_S")" \
    >/dev/null 2>&1 || log "PAGE: airuleset.py notify failed (non-fatal)"
}

# flush_pages -- after the roster loop: one page per venue in a production (yes or unknown).
flush_pages() {
  local venue prod
  for venue in $PAGE_VENUES; do
    prod="$(venue_production "$venue")"
    if [ "$prod" = "no" ]; then
      log "page withheld: no production at $venue (clock loss: ${PAGE_LINES[$venue]}) -- the plain alert above stays"
      continue
    fi
    fire_page "$venue" "🚨 Dante-clock PRODUKCIA ($venue, $REPO_SLUG): ${PAGE_LINES[$venue]}. Počas produkcie to potichu rozhodí A/V aj genlock. Potvrdené počas ${CONFIRM_THRESHOLD} kontrol (stav produkcie: $prod); opakuje sa každých ~10 min kým to trvá."
  done
}

# -- per-node decision --------------------------------------------------------------------------
# handle_node <name> <ip> <homegate> <grandmaster_ip> <version_pin> [<role>]
#   GRANDMASTER_IP is the one THIS node's role must lock to (issue 1372: the audio-VLAN nodes carry
#   the audio grandmaster, every other node the video one).
handle_node() {
  local name="$1" ip="$2" homegate="$3" gm="$4" vpin="${5:-}" role="${6:-video}" body reachable out verdict reason steps vnote box_up

  if [ "$homegate" = "obsfleet" ] && ! obs_fleet_is_home "$name"; then
    log "$name away (obs_fleet_is_home false) -- traveling box, skipping this pass (no fetch, no page)"
    return 0
  fi
  if [ "$homegate" = "reach" ] && ! dantesync_fleet_present "$name"; then
    log "$name away (unreachable: ssh :$DANTESYNC_FLEET_REACH_PORT did not answer) -- reach-gated box, skipping this pass (no fetch, no page)"
    return 0
  fi

  local -a extra=()
  # #1313: the local node (dev1) grades with analyze_local -- box up by definition (dead :8898 ->
  # NO_DANTESYNC, never SKIP) + no ssh axis (never MGMT_DEAD). mgmt_ssh_probe already returns "" for a
  # non-`always` homegate (so no --mgmt-ssh-ok), and box_up_probe returns 1 for `local`.
  [ "$homegate" = "local" ] && extra+=(--local 1)
  if body="$(fetch_status_json "$ip")"; then
    reachable=1
    # :8898 alive -- ALSO read the ssh management banner (#1309). A reset/timeout while :8898 still
    # answers is the half-dead wedge -> MGMT_DEAD. "" (obs/Windows / not probed) omits the flag.
    local mgmt; mgmt="$(mgmt_ssh_probe "$name" "$ip" "$homegate")"
    case "$mgmt" in
      0 | 1) extra+=(--mgmt-ssh-ok "$mgmt") ;;
    esac
  else
    reachable=0; body=""
    # :8898 dead this pass -- probe box up-ness so a live box with dead dantesync HTTP pages
    # NO_DANTESYNC, while a genuinely-down box stays SKIP (defer #1001). #1308.
    box_up="$(box_up_probe "$name" "$ip" "$homegate")"
    extra+=(--box-up "${box_up:-0}")
  fi
  [ -n "$vpin" ] && extra+=(--version-pin "$vpin")

  out="$(printf '%s' "$body" | python3 "$DECIDE" analyze --box-reachable "$reachable" --grandmaster-ip "$gm" --now "$(now_epoch)" --freshness-s "$FRESHNESS_S" "${extra[@]}" 2>/dev/null)"
  verdict="$(printf '%s\n' "$out" | sed -n 's/^verdict=//p')"
  reason="$(printf '%s\n' "$out" | sed -n 's/^reason=//p')"
  steps="$(printf '%s\n' "$out" | sed -n 's/^ntp_steps_last_hour=//p')"
  vnote="$(printf '%s\n' "$out" | sed -n 's/^version_note=//p')"
  log "$name ($ip): reachable=$reachable verdict=${verdict:-<none>} reason=${reason:-}${vnote:+ ${vnote}}"

  # A version note is report-only text carried on the alert body; build the suffix once.
  local vnote_txt=""
  [ -n "$vnote" ] && vnote_txt=" (dantesync ${vnote})"

  case "$verdict" in
    SKIP)
      log "$name :$STATUS_PORT not fetchable + box not proven up (or up-ness unprobed) -- box/:$STATUS_PORT-down is #1001 territory; holding, no page"
      # box back / clock ok elsewhere -> clear both fault latches (recovery log-only). SKIP holds
      # neither, matching the pre-#1308 behavior for the clock latch.
      return 0
      ;;
    UNKNOWN)
      log "$name reachable but status carried no clock fields (non-dantesync / partial payload) -- no reading, holding, no page"
      return 0
      ;;
    OK)
      confirm_then_alert "node_${name}" 0 "dante-clock-${name}"
      confirm_then_alert "http_${name}" 0 "dante-clock-nohttp-${name}"
      confirm_then_alert "mgmt_${name}" 0 "dante-clock-${name}-mgmt"   # #1309
      return 0
      ;;
    MGMT_DEAD)
      # #1309: :8898 answered but ssh management banner is dead (kex reset/timeout) -> the 13.9.
      # half-dead wedge, the box is unmanageable while still alive. Clear the clock + http latches
      # (the clock reading is moot while the box can't be reached/repaired) and page the mgmt fault.
      confirm_then_alert "node_${name}" 0 "dante-clock-${name}"
      confirm_then_alert "http_${name}" 0 "dante-clock-nohttp-${name}"
      local cv; cv="$(printf '%s\n' "$out" | sed -n 's/^clock_verdict=//p')"
      confirm_then_alert "mgmt_${name}" 1 "dante-clock-${name}-mgmt" \
        "🚨 Dante-clock ($REPO_SLUG): **$name** ($ip) je POL-MŔTVA -- dantesync :$STATUS_PORT žije, ale ssh sa RESETUJE na banneri (kex): box je nedosiahnuteľný cez ssh/MCP -- presne trieda wedgu z 13.9.${vnote_txt} Forenzný snapshot je v jeho PERZISTENTNOM journale (ak on-box self-heal nezabral, treba power-cycle; clock=${cv:-?}). Potvrdené počas ${CONFIRM_THRESHOLD} kontrol; re-ping každých ~$((REPING_INTERVAL_S/60)) min kým to trvá."
      return 0
      ;;
    NO_DANTESYNC)
      # box UP, :8898 dead -> the dantesync daemon crashed/wedged on a live box. Clear any clock-fault
      # latch (we cannot measure the clock this pass) and page the HTTP-dead fault. #1308.
      confirm_then_alert "node_${name}" 0 "dante-clock-${name}"
      confirm_then_alert "mgmt_${name}" 0 "dante-clock-${name}-mgmt"   # #1309: :8898 dead, mgmt not probed this pass
      confirm_then_alert "http_${name}" 1 "dante-clock-nohttp-${name}" \
        "🚨 Dante-clock ($REPO_SLUG): **$name** ($ip) je HORE, ale dantesync HTTP na :$STATUS_PORT NEODPOVEDÁ -- démon dantesync spadol/zamrzol na živom boxe.${vnote_txt} Bez neho uzol nemá dante clock a pri produkcii to potichu rozhodí A/V aj genlock. Potvrdené počas ${CONFIRM_THRESHOLD} kontrol; re-ping každých ~$((REPING_INTERVAL_S/60)) min kým to trvá. Náprava: reštartuj dantesync na $name a over :$STATUS_PORT."
      [ "$CTA_FIRED" = "1" ] && queue_page "$(node_venue "$role")" "$name ($ip) bez dante clock: dantesync neodpovedá"
      return 0
      ;;
    NO_CLOCK) : ;;
    *)
      log "$name: unexpected verdict '${verdict:-<empty>}' from dantesync_clock_decision.py (analyze failed?) -- holding, no page"
      return 0
      ;;
  esac

  # NO_CLOCK: :8898 answered but the node lost the clock -> clear the HTTP-dead + mgmt latches (HTTP
  # is alive and ssh answered, else this would be MGMT_DEAD) and page the clock fault.
  confirm_then_alert "http_${name}" 0 "dante-clock-nohttp-${name}"
  confirm_then_alert "mgmt_${name}" 0 "dante-clock-${name}-mgmt"   # #1309
  local steps_note=""
  [ -n "$steps" ] && [ "$steps" != "null" ] && steps_note=", ${steps} NTP krokov/h"
  # issue 1372: an audio-VLAN node locks to the audio grandmaster, never video-clock.lan; issue 1412:
  # a venue node (the PP boxes) to its venue's grandmaster.
  local fix_txt="Náprava: over grandmaster (DNS video-clock.lan / DHCP), dantesync na boxe, gm_allowlist." venue
  [ "$role" = "audio" ] && fix_txt="Náprava: over audio grandmaster na audio VLAN (${DANTESYNC_AUDIO_GM_HOST} ${DANTESYNC_AUDIO_GM_STANDBY}, Audinate), dantesync na boxe, gm_allowlist."
  venue="$(dantesync_fleet_role_venue "$role" 2>/dev/null || true)"
  [ -n "$venue" ] && fix_txt="Náprava: over PTP grandmaster miesta ${venue} (${gm:-<neznámy>}), dantesync na boxe, gm_allowlist."
  confirm_then_alert "node_${name}" 1 "dante-clock-${name}" \
    "🚨 Dante-clock ($REPO_SLUG): **$name** ($ip) STRATIL dante clock -- dôvod **${reason}**${steps_note}.${vnote_txt} Uzol nie je PTP-zosynchronizovaný na rig grandmaster (${gm:-<neznámy>}); pri produkcii to potichu rozhodí A/V aj genlock celej fleet. Potvrdené počas ${CONFIRM_THRESHOLD} kontrol; re-ping každých ~$((REPING_INTERVAL_S/60)) min kým to trvá. ${fix_txt}"
  [ "$CTA_FIRED" = "1" ] && queue_page "$(node_venue "$role")" "$name ($ip) bez dante clock: ${reason}"
  return 0
}

# handle_grandmaster <resolved_ok 0|1> <grandmaster_ip> -> DNS_UNRESOLVABLE + GM_CHANGED global pages.
handle_grandmaster() {
  local resolved="$1" gm="$2"

  # DNS_UNRESOLVABLE -- rig_grandmaster_ip could not resolve video-clock.lan. This IS the silent-
  # failure class the owner banned, so it gets its own bucketed page.
  if [ "$resolved" != "1" ]; then
    confirm_then_alert "dns" 1 "dante-clock-dns" \
      "🚨 Dante-clock ($REPO_SLUG): grandmaster DNS **video-clock.lan** sa NEROZLÍŠI (rig DNS / MikroTik statický záznam chýba alebo je nedostupný). Bez neho nevie gate ani fleet overiť clock -- presne tichý pád, čo sa nesmie stať. Re-ping každých ~$((REPING_INTERVAL_S/60)) min kým to trvá. Náprava: MikroTik DNS video-clock.lan -> Yamaha Dante karta."
    [ "$CTA_FIRED" = "1" ] && queue_page "$DANTESYNC_FLEET_HOME_VENUE" "grandmaster DNS video-clock.lan sa nerozlíši"
    return 0
  fi
  # resolved OK: clear any DNS fault latch (recovery log-only).
  confirm_then_alert "dns" 0 "dante-clock-dns"

  # GM_CHANGED -- the resolved grandmaster IP MOVED between passes (exactly today's "ip sa zmenila").
  # 2-pass confirm against a candidate; persist the new IP only once confirmed + paged, so a single
  # DNS flap does not re-page and the change normalises next pass.
  local last cnt
  last="$(read_state_field "gm_last_ip" "")"
  if [ -z "$last" ]; then
    write_state_field "gm_last_ip" "$gm"
    return 0
  fi
  if [ "$(python3 "$DECIDE" gm-change --prev "$last" --cur "$gm" 2>/dev/null)" != "1" ]; then
    write_state_field "gm_change_confirm" 0
    return 0
  fi
  cnt="$(read_state_field "gm_change_confirm" 0)"
  local decision act confirm
  decision="$(obs_watchdog_confirm "$cnt" 1 "$CONFIRM_THRESHOLD")"
  confirm="$(printf '%s\n' "$decision" | sed -n 's/^confirm=//p')"
  act="$(printf '%s\n' "$decision" | sed -n 's/^act=//p')"
  write_state_field "gm_change_confirm" "${confirm:-0}"
  if [ "${act:-0}" != "1" ]; then
    log "grandmaster IP candidate change $last -> $gm not yet confirmed across $CONFIRM_THRESHOLD passes -- holding"
    return 0
  fi
  fire_alert "dante-clock-gm-change" \
    "🚨 Dante-clock ($REPO_SLUG): PTP grandmaster adresa sa ZMENILA **$last -> $gm** (video-clock.lan teraz ukazuje inam). Presne dnešný prípad -- musíš o tom vedieť aj keď uzly nový GM nasledujú. Over, že je to zámer (nová statická DHCP lease Yamaha karty), inak vráť DNS/DHCP."
  write_state_field "gm_last_ip" "$gm"
  write_state_field "gm_change_confirm" 0
}

# require_tools -> loud exit if a REQUIRED tool / the decision module is missing (a missing curl ->
# every node SKIP; a missing/unreadable $DECIDE -> analyze emits nothing -> every node "holding" ->
# SILENT FOREVER, exactly the "missing dependency must fail LOUD by name" class, #833).
require_tools() {
  local missing=() t
  for t in curl python3 getent; do
    command -v "$t" >/dev/null 2>&1 || missing+=("$t")
  done
  if [ "${#missing[@]}" -gt 0 ]; then
    log "FATAL: required tool(s) not found on dev1: ${missing[*]} -- refusing to run (would silently SKIP every node and never page a real clock loss)"
    return 1
  fi
  if [ ! -r "$DECIDE" ]; then
    log "FATAL: decision module not readable: $DECIDE -- refusing to run (analyze would emit nothing -> every node 'holding' forever; fix DANTE_CLOCK_DECIDE)"
    return 1
  fi
  return 0
}

main() {
  log "pass start (dry_run=$DRY_RUN, confirm=$CONFIRM_THRESHOLD, reping=${REPING_INTERVAL_S}s, local='$DANTE_CLOCK_LOCAL_NODES', cams='$DANTE_CLOCK_CAM_NODES', obs='$DANTE_CLOCK_OBS_NODES', fixed='$DANTE_CLOCK_FIXED_NODES', reach='$DANTE_CLOCK_REACH_NODES')"
  require_tools || { log "pass end (aborted: missing required tools)"; return 3; }

  # Resolve the grandmaster ONCE per pass (the DNS name video-clock.lan -> its IPv4, #1307).
  local gm="" resolved=0
  if gm="$(rig_grandmaster_ip 2>/dev/null)" && [ -n "$gm" ]; then
    resolved=1
    log "grandmaster resolved: video-clock.lan -> $gm"
  else
    gm=""
    log "grandmaster UNRESOLVABLE (rig_grandmaster_ip failed) -- DNS_UNRESOLVABLE page; per-node grading continues without the gm check"
  fi
  handle_grandmaster "$resolved" "$gm"

  # Resolve the ONE dantesync version pin ONCE per pass (#1308, report-only). Empty -> version note
  # simply omitted; never a page, never a hard failure.
  local vpin; vpin="$(resolve_version_pin)"
  if [ -n "$vpin" ]; then
    log "dantesync version pin: $vpin (report-only; a per-node mismatch is noted in the card, never a page)"
  else
    log "dantesync version pin UNRESOLVED (dantesync-version-gate.sh unreadable / DANTE_CLOCK_VERSION_PIN unset) -- version reporting disabled this pass (never a page)"
  fi

  # issue 1372: the audio-VLAN grandmaster (the audio nodes' reference) -- resolved ONCE per pass. An
  # unresolvable one grades those nodes without the gm check (never a false wrong_gm page).
  local audio_gm=""
  if audio_gm="$(dantesync_fleet_role_gm_ip audio 2>/dev/null)" && [ -n "$audio_gm" ]; then
    [ "$audio_gm" = "${DANTESYNC_AUDIO_GM_STANDBY}" ] || audio_gm="${audio_gm}${DANTESYNC_AUDIO_GM_STANDBY:+ $DANTESYNC_AUDIO_GM_STANDBY}"
    log "audio-VLAN grandmaster: $DANTESYNC_AUDIO_GM_HOST -> $audio_gm (the leader and its standby)"
  else
    audio_gm=""
    log "audio-VLAN grandmaster UNRESOLVABLE ($DANTESYNC_AUDIO_GM_HOST) -- audio nodes graded without the gm check this pass"
  fi

  # issue 1412: a venue grandmaster (the PP nodes' reference) -- resolved once per role per pass, the
  # same never-a-false-wrong_gm rule when it does not resolve.
  local -A venue_gm=()
  local triple name ip homegate role node_gm
  while IFS= read -r triple; do
    [ -n "$triple" ] || continue
    IFS='|' read -r name ip homegate role <<<"$triple"
    role="${role:-video}"
    node_gm="$gm"
    [ "$role" = "audio" ] && node_gm="$audio_gm"
    if dantesync_fleet_role_venue "$role" >/dev/null 2>&1; then
      if [ -z "${venue_gm[$role]+x}" ]; then
        venue_gm[$role]="$(dantesync_fleet_role_gm_ip "$role" 2>/dev/null || true)"
        log "role $role grandmaster: ${venue_gm[$role]:-UNRESOLVABLE -- its nodes graded without the gm check this pass}"
      fi
      node_gm="${venue_gm[$role]}"
    fi
    handle_node "$name" "$ip" "$homegate" "$node_gm" "$vpin" "$role"
  done < <(build_roster)
  flush_pages
  log "pass end"
}

# Run only when EXECUTED (systemd/CLI). Sourcing (tests) only defines the functions above.
if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
  if [ -n "$PRODUCTION_READ_VENUE" ]; then
    avsync_venue_production_live "$PRODUCTION_READ_VENUE" "$(avsync_venue_ws_host "$PRODUCTION_READ_VENUE" 2>/dev/null || true)"
    exit 0
  fi
  main
fi
