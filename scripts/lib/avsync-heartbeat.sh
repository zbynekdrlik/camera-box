#!/usr/bin/env bash
# scripts/lib/avsync-heartbeat.sh -- #812/#807 PURE heartbeat-freshness helpers.
set -euo pipefail
# shellcheck source=scripts/lib/obs-fleet.sh
command -v obs_fleet_host >/dev/null 2>&1 || . "${BASH_SOURCE[0]%/*}/obs-fleet.sh"  # issue 1584: the box addresses
#
# For the dev1-side scripts/avsync-heartbeat-alert-watchdog.sh. No I/O, no ssh -- pure
# string/arithmetic, unit-tested directly (mirrors the "pure decision lib" shape of
# scripts/lib/obs-watchdog-decision.sh / scripts/lib/imag-obs-reachability.sh).
#
# Each on-box heartbeat file is ONE line: "<epoch_seconds>\t<status text>" (avsync-watchdog.ps1 /
# avsync-vlc-monitor.ps1's own Write-Heartbeat -- see issues 812/807's design comments). The
# dev1-side watchdog reads BOTH files in a single ssh round-trip (avsync_heartbeat_probe_cmd),
# separated by a marker line neither script's own status text could ever contain.
#
# Source-only: defines the functions below; runs nothing on its own.

AVSYNC_HB_SEP='---AVSYNC-HB-SEP---'

# avsync_heartbeat_probe_cmd [watchdog_path] [vlc_path] -> a remote cmd.exe command string (this
# box's default ssh shell is cmd.exe, confirmed live -- NOT bash/powershell). `type`-ing a missing
# file prints to stderr and fails; `2>nul` swallows that so a missing file just produces an EMPTY
# segment (never a false alert about the ssh call itself failing) and `&` (not `&&`) always runs
# the next segment regardless of the previous one's exit code.
# shellcheck disable=SC2120  # optional args are used by the test harness; in-file callers use defaults
avsync_heartbeat_probe_cmd() {
  local watchdog_path="${1:-C:\\avsync\\avsync-watchdog-heartbeat.txt}"
  local vlc_path="${2:-C:\\avsync\\avsync-vlc-monitor-heartbeat.txt}"
  printf 'type "%s" 2>nul & echo %s & type "%s" 2>nul' "$watchdog_path" "$AVSYNC_HB_SEP" "$vlc_path"
}

# avsync_heartbeat_extract_segment PROBE_OUTPUT WHICH -> echoes the "watchdog" or "vlc" half of a
# probe_cmd's combined output, split on the separator line. Empty when that half never appeared --
# INCLUDING when the separator itself is missing entirely (a truncated/partial ssh read): without
# the explicit guard below, the "watchdog" side's sed range (`1,/^SEP$/p`) would silently fall back
# to "print everything to EOF, then drop the last line" instead of failing safe symmetrically with
# its "vlc" sibling (whose range simply never matches and correctly prints nothing) -- caught by
# code review, fixed here.
#
# #968: the REAL remote probe runs via cmd.exe, whose `echo TEXT & next` syntax includes a
# TRAILING SPACE before the `&` as part of TEXT, and every line arrives CRLF-terminated over ssh
# -- neither survives an exact `$`-anchored sed match. Normalize BOTH away up front: strip every
# `\r` byte (heartbeat content never legitimately contains one) and tolerate optional trailing
# whitespace on the separator line itself. Without this, the separator never matched at all: the
# "vlc" side read permanently empty (a false CONFIRMED-stale alert every ~1h on a healthy box)
# while the "watchdog" side accidentally leaked the vlc line into its own segment instead (the
# unmatched end-pattern falls back to "print to EOF minus the trailing line", which is the
# probe's own trailing blank line, not the real vlc content).
avsync_heartbeat_extract_segment() {
  local out="$1" which="$2"
  out="${out//$'\r'/}"
  case "$out" in
    *"$AVSYNC_HB_SEP"*) : ;;
    *) return 0 ;;   # separator absent entirely -- fail safe: BOTH sides empty, never guess
  esac
  case "$which" in
    watchdog) printf '%s\n' "$out" | sed -n "1,/^${AVSYNC_HB_SEP}[[:space:]]*\$/p" | sed '$d' ;;
    vlc)      printf '%s\n' "$out" | sed -n "/^${AVSYNC_HB_SEP}[[:space:]]*\$/,\$p" | sed '1d' ;;
    *) return 1 ;;
  esac
}

# avsync_heartbeat_last_epoch SEGMENT -> the epoch (first TAB field) of the LAST non-empty line in
# SEGMENT that parses as digits -- robust to any stray earlier output. Empty when nothing parses.
avsync_heartbeat_last_epoch() {
  printf '%s\n' "$1" | awk -F'\t' '$1 ~ /^[0-9]+$/ {e=$1} END{if (e!="") print e}'
}

# avsync_heartbeat_last_status SEGMENT -> the status text (everything after the epoch's own TAB)
# of the LAST numeric-epoch line in SEGMENT -- issue 968's verdict-forward leg reads this to get
# the full "measured: ..." (or "no-signal: ...") text worth deciding on. Empty when nothing parses
# (mirrors avsync_heartbeat_last_epoch's own contract exactly).
avsync_heartbeat_last_status() {
  printf '%s\n' "$1" | awk -F'\t' '$1 ~ /^[0-9]+$/ {line=$0} END{if (line!="") {sub(/^[^\t]*\t/,"",line); print line}}'
}

# NOTE (#1331): the two forward-only helpers (the "is this a forwardable verdict" gate and
# the frozen-input signature) were REMOVED here -- they served ONLY the raw one-clip Discord forward,
# which the verified-A/V SESSION report (scripts/avsync_report.py, driven by the `report` pass in
# scripts/avsync-heartbeat-alert-watchdog.sh) now replaces. A grep confirmed no other caller/test
# referenced them once the forward was removed.

# avsync_heartbeat_is_stale EPOCH NOW STALE_SEC -> exit 0 (STALE, including unparseable/missing) /
# 1 (fresh). Inverted sense vs a plain "is_fresh" check ON PURPOSE -- this lib's caller wants
# "wedged=1 means alert", so a missing/corrupt heartbeat must default to the ALERTING answer, never
# to "fresh" (this repo's standing fail-loud-not-guess convention -- never silently assume health).
#
# Each of the three args is validated INDIVIDUALLY (never by concatenating them first) -- code
# review caught that the original `case "$epoch$now$stale" in *[!0-9]*|"")` concatenation let an
# EMPTY $epoch silently vanish from the joined string instead of tripping the guard, so bash
# arithmetic below then read the missing epoch as 0 and could compute a small, in-window "age"
# purely by chance (masked in the original unit tests because their chosen $now/$stale happened to
# still land the resulting age outside the window; a smaller $now exposed it reading FRESH, wrongly).
avsync_heartbeat_is_stale() {
  local epoch="${1:-}" now="${2:-}" stale="${3:-}"
  case "$epoch" in '' | *[!0-9]*) return 0 ;; esac
  case "$now" in '' | *[!0-9]*) return 0 ;; esac
  case "$stale" in '' | *[!0-9]*) return 0 ;; esac
  local age=$(( now - epoch ))
  [ "$age" -ge 0 ] && [ "$age" -le "$stale" ] && return 1   # fresh
  return 0   # stale (negative age -- clock skew/corrupt -- or genuinely too old)
}

# ── #1331: heartbeat SOURCE selection (dev2's status page vs the retired stream Windows box) ─────
# `AVSYNC_HEARTBEAT_HOST` selects: "dev2" (default: its status page, scripts/avsync_status.py, over HTTP;
# no login, issue 1599) or "stream" (the retired Windows box: sshpass, cmd.exe `type`).

AVSYNC_HEARTBEAT_HOST_DEFAULT="dev2"
AVSYNC_STATUS_URL="${AVSYNC_STATUS_URL:-http://10.77.9.12:9898}"

# avsync_heartbeat_host -> the selected source host ("dev2" | "stream"), defaulting to dev2.
avsync_heartbeat_host() {
  printf '%s' "${AVSYNC_HEARTBEAT_HOST:-$AVSYNC_HEARTBEAT_HOST_DEFAULT}"
}

# avsync_heartbeat_http URL_PATH -> the body from dev2's status page; rc 1 and nothing when it does not answer.
avsync_heartbeat_http() { curl -fsS --max-time "${AVSYNC_HEARTBEAT_SSH_TIMEOUT:-8}" "${AVSYNC_STATUS_URL}${1:?path required}" 2>/dev/null; }

# avsync_heartbeat_from_status VENUE  (stdin: /api/status) -> the shape of the other host's probe: the venue's
# line `<epoch>\t<status>` and the separator. A venue that was never measured gives the separator alone (stale,
# so it pages); an answer that is not the page or does not know the venue gives nothing (no data, no page).
avsync_heartbeat_from_status() {
  jq -r --arg v "${1:?venue required}" --arg sep "$AVSYNC_HB_SEP" '
    .venues[$v] | if has("epoch") then . else error("no epoch") end
    | (if .epoch == null then "" else "\(.epoch)\t\(.last // "")\n" end) + $sep' 2>/dev/null || true
}

# avsync_heartbeat_probe VENUE [HOST] -> the probe text of the selected host, empty when it cannot be read.
# rc 1 = the host is not one of the two. The Windows box has one file pair, whatever the venue.
avsync_heartbeat_probe() {
  local host="${2:-$(avsync_heartbeat_host)}" page
  local -a pfx=()
  case "$host" in
    dev2)
      page="$(avsync_heartbeat_http /api/status)" || return 0
      avsync_heartbeat_from_status "${1:?venue required}" <<<"$page"
      ;;
    stream)
      mapfile -t pfx < <(avsync_heartbeat_ssh_prefix_argv)
      [ "${#pfx[@]}" -gt 0 ] || return 0
      timeout "${AVSYNC_HEARTBEAT_SSH_TIMEOUT:-15}" "${pfx[@]}" "$(avsync_heartbeat_probe_cmd)" 2>/dev/null || true
      ;;
    *) return 1 ;;
  esac
}

# avsync_heartbeat_ssh_prefix_argv -> the ssh argv of the retired Windows stream box, one argument per line, so
# the caller reads it with `mapfile -t` and never re-splits a password with spaces.
# issue 1584 review: STREAM_IP, else stream-snv's fleet address; a fleet list without the row is a named rc 1
# with no argv (the caller reads no argv as "no transport"), never an ssh to `newlevel@`.
avsync_heartbeat_ssh_prefix_argv() {
  local ip="${STREAM_IP:-}"
  [ -n "$ip" ] || ip="$(obs_fleet_host_required stream-snv avsync-heartbeat STREAM_IP)" || return 1
  printf '%s\n' sshpass -p "${STREAM_PW:-newlevel}" ssh -o StrictHostKeyChecking=no -o ConnectTimeout=8 "${STREAM_USER:-newlevel}@${ip}"
}

# avsync_heartbeat_has_vlc_leg [HOST] -> exit 0 iff HOST has the #807 VLC-monitor heartbeat leg.
# ONLY the stream box ran the VLC babysitter; dev2 does not, so its vlc segment is always empty by
# design and the dev1 vlc leg MUST skip rather than page on a permanently-missing file.
avsync_heartbeat_has_vlc_leg() {
  local host="${1:-$(avsync_heartbeat_host)}"
  [ "$host" = "stream" ]
}
