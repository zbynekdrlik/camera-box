#!/usr/bin/env bash
# airuleset:script-ok source-only lib (defines functions + overridable constants only) -- the scripts/lib/*.sh
# convention: sourcing runs in the CALLER's shell (setup-strih / verify-strih, `set -euo pipefail`), so strict
# mode here would leak into it. Every function is safe as a bare statement under the caller's errexit.
#
# scripts/lib/strih-jxs-send-sched.sh -- issue 1553 (the line "OBS boxes grant RLIMIT_NICE, JXS sender priority
# + send slice", vstack#45; owner ROZHODNUTE 1.12.2026: our boxes are low-latency machines that must get the
# most out of the hardware). The strih's JPEG XS program output sends on ONE packet thread, `jxs-send`; on
# strih-snv it waited ~4.9 ms of every 33.3 ms frame on the run queue (vstack#45: a manual nice -5 cut the wait
# 14.6 % -> 7.9 %, dropped_busy 1 -> 0). vstack v0.1.27+ (sender ABI 5) and obs v0.4.72+ (obs#124) take three
# jxs-output.json keys, set into the sender before it opens and named on the output's `started --` line:
#   send_nice         jxs-send's nice, -20..19 (0 = unchanged): needs RLIMIT_NICE >= 20 - nice
#   send_slice_100us  jxs-send's EEVDF slice in 0.1 ms, 0..255 (0 = the kernel's own; applies while not FIFO)
#   send_fifo_prio    SCHED_FIFO for the sender threads, 0..89: ALWAYS 0 here (issue 1357: rtprio stays OFF)
# Both values are box FACTS (strih role; `none` on the stream role, which sends no JPEG XS):
# STRIH_JXS_SEND_NICE and STRIH_JXS_SEND_SLICE_100US, the same on SNV and PP.
#
# The privilege: OBS runs as the desktop user's `--user` unit strih-obs.service, so it inherits the limits of
# `user@<uid>.service`, which gets pam_limits from the systemd-user PAM stack when it starts (boot: the operator
# lingers). So setup-strih step 6 writes /etc/security/limits.d/95-<box>-jxs-send-nice.conf (`<user> - nice N`,
# soft = hard) and raises the RUNNING user manager's RLIMIT_NICE with prlimit (only up, never down), so the next
# OBS start gets it without a reboot. A box whose fact is >= 0 gets no grant (our file is removed).
#
#   strih_jxs_send_nice_grant_text USER NICE -> the grant file's text (nothing for NICE >= 0)
#   strih_jxs_send_nice_grant_apply USER     -> setup step 6 (rc 1 + a named line on a failed write)
#   strih_jxs_send_sched_rows FILE USER      -> verify item 49's `(jxs-send-sched)` / `(jxs-send-grant)` /
#                                               `(jxs-send-live)` rows (the caller's ok / bad / note)
# Tests: tests/python/test_jxs_send_sched_1553.py.

# Overridable (test seams); the defaults are the box paths (the limits dir follows the baseline's OBS_BOX_LIMITS_DIR).
# STRIH_JXS_USER_MANAGER_PID, when SET, replaces the `systemctl show -p MainPID user@<uid>.service` read (0 = no
# manager runs); STRIH_JXS_GRANT_OWNER the grant's owner (root:root).
STRIH_JXS_LIMITS_DIR="${STRIH_JXS_LIMITS_DIR:-${OBS_BOX_LIMITS_DIR:-/etc/security/limits.d}}"
STRIH_JXS_PROC="${STRIH_JXS_PROC:-/proc}"

# strih_jxs_send_sched_facts -> `<nice> <slice>` of the loaded box (`none none` on the stream role). rc 1 when the
# facts do not load.
strih_jxs_send_sched_facts() {
  local nice slice
  nice="$(strih_box_fact STRIH_JXS_SEND_NICE)" || return 1
  slice="$(strih_box_fact STRIH_JXS_SEND_SLICE_100US)" || return 1
  printf '%s %s\n' "$nice" "$slice"
}

# strih_jxs_send_nice_grant_path -> the grant file of the loaded box.
strih_jxs_send_nice_grant_path() {
  printf '%s/95-%s-jxs-send-nice.conf\n' "$STRIH_JXS_LIMITS_DIR" "$(strih_box_loaded_name)"
}

# strih_jxs_send_nice_grant_text USER NICE -> the grant (soft = hard: the SOFT limit is what setpriority checks);
# nothing when NICE is not a negative whole number (0 / a positive nice needs no privilege, `none` = no sender).
strih_jxs_send_nice_grant_text() {
  local user="${1-}" nice="${2-}"
  [[ "$nice" =~ ^-[123456789][0123456789]?$ ]] || return 0
  printf '%s\n' \
    "# camera-box issue 1553 (vstack#45): the JPEG XS program sender's jxs-send thread runs at nice ${nice}" \
    "# (box fact STRIH_JXS_SEND_NICE, setup-strih step 6). pam_limits (the systemd-user PAM stack) applies it" \
    "# to user@<uid>.service when it starts; strih-obs.service inherits it. Never a realtime grant (issue 1357)." \
    "${user}   -   nice   ${nice}"
}

# _strih_jxs_rlimit_nice_want NICE -> the RLIMIT_NICE a nice needs (20 - NICE), or nothing for NICE >= 0.
_strih_jxs_rlimit_nice_want() {
  [[ "${1-}" =~ ^-[123456789][0123456789]?$ ]] || return 0
  printf '%s\n' $(( 20 + ${1#-} ))
}

# _strih_jxs_rlimit_at_least VALUE WANT -> rc 0 when a prlimit value (a whole number or `unlimited`) is >= WANT.
_strih_jxs_rlimit_at_least() {
  [ "${1-}" = unlimited ] && return 0
  [[ "${1-}" =~ ^[0123456789]+$ ]] && [ "$1" -ge "${2:-0}" ]
}

# _strih_jxs_rlimit_raised HARD WANT -> the hard limit a raise sets: the current one when it already holds WANT (a
# raise never lowers a limit), else WANT.
_strih_jxs_rlimit_raised() {
  if _strih_jxs_rlimit_at_least "${1-}" "${2:-0}"; then printf '%s\n' "$1"; else printf '%s\n' "${2:-0}"; fi
}

# strih_jxs_send_nice_grant_apply USER -> setup-strih step 6's grant: the limits.d file as its render (written
# when it differs, 0644, removed when the box's nice needs none), then the RUNNING user manager raised to it with
# prlimit (best effort: a failure is a WARN, the file applies at the next boot). rc 1 on a failed file write.
strih_jxs_send_nice_grant_apply() {
  local user="${1-}" facts nice text file uid pid have want soft hard
  facts="$(strih_jxs_send_sched_facts)" || { echo "strih-jxs: the box facts do not load (issue 1553)" >&2; return 1; }
  nice="${facts%% *}"
  file="$(strih_jxs_send_nice_grant_path)"
  text="$(strih_jxs_send_nice_grant_text "$user" "$nice")"
  if [ -z "$text" ]; then
    if [ -e "$file" ] || [ -L "$file" ]; then
      rm -f "$file" || { echo "strih-jxs: cannot remove ${file} (issue 1553)" >&2; return 1; }
      echo "  JPEG XS sender nice: ${file} removed (STRIH_JXS_SEND_NICE ${nice} needs no grant)"
    fi
    return 0
  fi
  mkdir -p "$STRIH_JXS_LIMITS_DIR" || return 1
  # the ONE compare-then-write of the baseline (content, mode AND owner; root:root like every limits.d file)
  printf '%s\n' "$text" | obs_box_write_if_changed "$file" 0644 "${STRIH_JXS_GRANT_OWNER:-root:root}" \
    "JPEG XS sender nice grant (${user} may run at nice ${nice}; pam_limits applies it at the next user@ start)" || return 1
  want="$(_strih_jxs_rlimit_nice_want "$nice")"
  uid="$(id -u "$user" 2>/dev/null || true)"
  if [ -n "${STRIH_JXS_USER_MANAGER_PID+set}" ]; then
    pid="$STRIH_JXS_USER_MANAGER_PID"  # the test seam (0 = no manager runs)
  else
    pid="$(systemctl show -p MainPID --value "user@${uid}.service" 2>/dev/null || true)"
  fi
  case "$pid" in '' | 0 | *[!0123456789]*)
    echo "  NOTE: user@${uid:-?}.service runs no manager now -- the grant applies when it starts (issue 1553)"
    return 0 ;;
  esac
  have="$(prlimit --pid "$pid" --nice --noheadings --output SOFT,HARD 2>/dev/null || true)"
  read -r soft hard <<<"$have" || true
  if _strih_jxs_rlimit_at_least "${soft-}" "$want" && _strih_jxs_rlimit_at_least "${hard-}" "$want"; then
    echo "  JPEG XS sender nice: user@${uid}.service (pid ${pid}) already holds RLIMIT_NICE ${soft}/${hard} >= ${want}"
  elif prlimit --pid "$pid" --nice="${want}:$(_strih_jxs_rlimit_raised "${hard-}" "$want")" 2>/dev/null; then
    echo "  JPEG XS sender nice: raised user@${uid}.service (pid ${pid}) RLIMIT_NICE ${have:-?} -> ${want}:$(_strih_jxs_rlimit_raised "${hard-}" "$want"); OBS takes it at its next start (restart strih-obs.service off air)"
  else
    echo "  WARN: could not raise user@${uid}.service (pid ${pid}) RLIMIT_NICE to ${want} -- the grant applies at the next boot (issue 1553)"
  fi
  return 0
}

# _strih_jxs_obs_pid -> the oldest `obs` process (STRIH_JXS_OBS_PID, when SET, overrides it, empty = none runs: the
# test seam); nothing when none runs.
_strih_jxs_obs_pid() {
  if [ -n "${STRIH_JXS_OBS_PID+set}" ]; then
    printf '%s\n' "$STRIH_JXS_OBS_PID"
    return 0
  fi
  pgrep -xo obs 2>/dev/null || true
}

# _strih_jxs_send_threads PID -> one `<tid> <policy> <prio> <slice_ns>` line per thread of PID named jxs-send (from
# /proc/<pid>/task/<tid>/comm + sched); `-` for a field the sched file does not carry.
_strih_jxs_send_threads() {
  local pid="${1-}" t comm
  for t in "${STRIH_JXS_PROC}/${pid}/task/"*; do
    [ -d "$t" ] || continue
    comm="$( { head -n 1 "$t/comm"; } 2>/dev/null || true)"
    [ "$comm" = jxs-send ] || continue
    awk -v T="${t##*/}" '
      $1 == "policy" { p = $3 } $1 == "prio" { r = $3 } $1 == "se.slice" { s = $3 }
      END { printf "%s %s %s %s\n", T, (p == "" ? "-" : p), (r == "" ? "-" : r), (s == "" ? "-" : s) }' \
      "$t/sched" 2>/dev/null || printf '%s - - -\n' "${t##*/}"
  done
}

# _strih_jxs_send_file_fields FILE -> `<send_nice> <send_slice_100us> <send_fifo_prio>` of jxs-output.json (`-` for
# a key that is absent or not a whole number). O_NOFOLLOW: verify runs as root.
_strih_jxs_send_file_fields() {
  python3 - "${1-}" <<'PY' 2>/dev/null || true
import json, os, stat, sys
try:
    fd = os.open(sys.argv[1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        sys.exit(0)
    with os.fdopen(fd, encoding="utf-8-sig") as fh:
        d = json.load(fh)
except (OSError, ValueError):
    sys.exit(0)
if isinstance(d, dict):
    print(" ".join(str(v) if type(v) is int else "-" for v in (d.get("send_nice"), d.get("send_slice_100us"),
                                                                d.get("send_fifo_prio"))))
PY
}

# strih_jxs_send_sched_rows FILE USER -> verify item 49's rows for the program sender's scheduling, strih role with
# an enabled jxs-output.json FILE (the caller decides); USER = the desktop user the grant names. Owner 8.12.2026: a feature works only with a LIVE counter
# showing it ON and a gate that FAILs when it is off, so besides the file and the grant the RUNNING jxs-send
# thread must run at the declared nice and slice. Always rc 0.
strih_jxs_send_sched_rows() {
  local file="${1-}" user="${2-}" facts nice slice have want_file gfile gtext pid lim soft want threads n tid pol prio sl bad_t=""
  if ! facts="$(strih_jxs_send_sched_facts 2>/dev/null)"; then
    bad "(jxs-send-sched) the box facts do not load STRIH_JXS_SEND_NICE / STRIH_JXS_SEND_SLICE_100US (issue 1553)"
    return 0
  fi
  nice="${facts%% *}" slice="${facts#* }"
  if [ "$nice" = none ] || [ "$slice" = none ]; then
    note "(jxs-send-sched) this box declares no JPEG XS sender scheduling (STRIH_JXS_SEND_NICE / _SLICE_100US none) -- nothing to grade (issue 1553)"
    return 0
  fi
  # the file the output is made from (it takes it at its next start)
  have="$(_strih_jxs_send_file_fields "$file")"
  want_file="${nice} ${slice} 0"
  if [ "$have" = "$want_file" ]; then
    ok "(jxs-send-sched) ${file}: send_nice ${nice}, send_slice_100us ${slice}, send_fifo_prio 0 = the box facts"
  else
    bad "(jxs-send-sched) ${file}: send_nice / send_slice_100us / send_fifo_prio read '${have:-unreadable}', not '${want_file}' (- = absent; FIFO stays 0, issue 1357) -- re-run setup-strih.sh step 6, then restart OBS off air (issue 1553)"
  fi
  # the grant
  gfile="$(strih_jxs_send_nice_grant_path)"
  gtext="$(strih_jxs_send_nice_grant_text "$user" "$nice")"
  if [ -z "$gtext" ]; then
    if [ -e "$gfile" ]; then
      bad "(jxs-send-grant) ${gfile} exists, but STRIH_JXS_SEND_NICE ${nice} needs no grant -- re-run setup-strih.sh step 6 (issue 1553)"
    else
      ok "(jxs-send-grant) no RLIMIT_NICE grant: STRIH_JXS_SEND_NICE ${nice} needs none"
    fi
  elif [ -f "$gfile" ] && [ "$(cat "$gfile" 2>/dev/null)" = "$gtext" ]; then
    ok "(jxs-send-grant) ${gfile}: the desktop user may run at nice ${nice} (pam_limits)"
  else
    bad "(jxs-send-grant) ${gfile} is missing or differs from the box facts (the sender's nice ${nice} is refused without it) -- re-run setup-strih.sh step 6 (issue 1553)"
  fi
  # the live counter: the running OBS's limit and the running jxs-send thread
  pid="$(_strih_jxs_obs_pid)"
  if [ -z "$pid" ]; then
    note "(jxs-send-live) no obs process -- the sender's live nice / slice are not graded (issue 1553)"
    return 0
  fi
  want="$(_strih_jxs_rlimit_nice_want "$nice")"
  if [ -n "$want" ]; then
    lim="$(awk '/^Max nice priority/ { print $4; exit }' "${STRIH_JXS_PROC}/${pid}/limits" 2>/dev/null || true)"
    soft="$lim"
    if ! _strih_jxs_rlimit_at_least "$soft" "$want"; then
      bad "(jxs-send-live) the running OBS (pid ${pid}) holds RLIMIT_NICE '${lim:-unreadable}', below ${want}: the sender's nice ${nice} is refused -- it started before the grant; restart strih-obs.service off air (after setup-strih step 6 raised user@), or reboot (issue 1553)"
    fi
  fi
  threads="$(_strih_jxs_send_threads "$pid")"
  if [ -z "$threads" ]; then
    bad "(jxs-send-live) the running OBS (pid ${pid}) has no jxs-send thread -- the program sender does not run, its scheduling cannot be read ((jxs-output-live) / (jxs-output-start) above) (issue 1553)"
    return 0
  fi
  n=0
  while read -r tid pol prio sl; do
    [ -n "$tid" ] || continue
    n=$((n + 1))
    if [ "$pol" != 0 ]; then
      bad_t="${bad_t}; jxs-send ${tid}: policy ${pol}, not SCHED_OTHER (FIFO stays off, issue 1357)"
    elif [ "$prio" != $((120 + nice)) ]; then
      bad_t="${bad_t}; jxs-send ${tid}: prio ${prio}, not $((120 + nice)) (nice ${nice})"
    elif [ "$slice" != 0 ] && [ "$sl" != $((slice * 100000)) ]; then
      bad_t="${bad_t}; jxs-send ${tid}: se.slice ${sl} ns, not $((slice * 100000))"
    fi
  done <<<"$threads"
  if [ -n "$bad_t" ]; then
    bad "(jxs-send-live) the running sender is not at the declared scheduling${bad_t} -- read the OBS log's 'jxs send: jxs-send nice' / 'EEVDF slice' lines (a refusal is a WARN there), restart OBS off air (issue 1553)"
  else
    ok "(jxs-send-live) ${n} running jxs-send thread(s) at nice ${nice}$([ "$slice" != 0 ] && printf ', EEVDF slice %s us' "$((slice * 100))"), SCHED_OTHER (the live sender, /proc)"
  fi
  return 0
}
