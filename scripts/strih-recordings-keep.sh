#!/bin/bash -p
# strih-recordings-keep.sh (issues 1565, 1726) -- a strih box keeps its recordings while there is room; header below.
set -euo pipefail
#
# Owner, 28.12.2026 (issue 1726): the recordings stay as long as there is room, because videos are cut from
# them for weeks. The oldest one goes only when the next service would not fit, and the newest N service days
# (STRIH_RECORDINGS_KEEP, two) always stay. Before that (29.11.2026) only the last two services stayed.
# This REPLACES the issue-1276 rule (never delete a file of 1 GiB or more) for the OPERATOR recordings of
# a strih box only. The E2E sweep (strih-recordings-retention.sh) keeps its 1 GiB protection, and nothing
# of this runs on a stream box. It runs ON the box, as the user that owns the recordings, never as root.
#
# Usage (as the operator; the keep count comes ONLY from /etc/camera-box/strih-recordings-keep.conf, which
# setup-strih writes from the box fact STRIH_RECORDINGS_KEEP):
#   strih-recordings-keep.sh                        dry run: the plan, and every check by name; exit 0 only
#                                                   when every check passed (the time window is only shown)
#   strih-recordings-keep.sh --execute              delete the DELETE rows, oldest first, every check before
#                                                   each one, only from 05:00 to 07:00 (Bratislava)
#   strih-recordings-keep.sh --execute --any-time   the same without the 05:00-07:00 window, and with every
#                                                   other check: for a person, in an agreed off-air slot.
#                                                   Never in a service window or in the 10 min before one,
#                                                   and nothing overrides that. No unit may use it.
#   strih-recordings-keep.sh --status               key=value lines for verify-strih (read-only, one listing)
#   strih-recordings-keep.sh --report               the same for a person, also on a box that is ready for a
#                                                   service: the counted days, pending and overdue deletes,
#                                                   free space. It ends with STATUS OK (exit 0), or with
#                                                   STATUS PROBLEM or UNKNOWN (exit 1).
#
# THE RULE counts service days, never files. An OPERATOR RECORDING is a regular file directly in OBS's
# record directory, named `YYYY-MM-DD HH-MM-SS.mkv|mp4|mov`, of at least 1 GiB. It starts at its name and
# ends at its mtime. Recordings form a CHAIN while each one starts at most 30 s before and 120 s after the
# end of the one before. A date is a SERVICE DAY when a chain whose FIRST part starts in its service window
# (SRK_SERVICE_WINDOWS) lasts 75 min and has 10 GB. Only chains that are over before the date of the Nth
# newest service day may go: every part of a kept day stays. With fewer than N service days nothing is
# deleted. Of those that may go, the oldest ones go, one after the other, only until the next service fits
# (srk_spare): its planned hours from dcontroller x the pictures vswitcher records here x SRK_BYTES_PER_HOUR,
# or the largest service day when one of the two does not answer, + SRK_RESERVE_BYTES, and at least
# SRK_MIN_FREE_BYTES. Everything else in the directory is IGNOREd: it never counts and is never deleted.
# A CAMERA'S FILE, `YYYY-MM-DD HH-MM-SS camN.mkv` (vswitcher#6), of at least 1 GiB follows the services: it
# never makes one and joins no chain. It is deleted when it is dated before the oldest kept recording and
# the cutoff, and ended before that recording started.
# NOT COVERED (accepted, issue 1565): a long recording in a window that is no service (a rehearsal, a
# forgotten recording, test recordings 120 s or less apart) counts as one, and can push out a real one.
# The whole run refuses (nothing deleted) when the names or times can't be trusted: an impossible date, a
# name or mtime in the future, two recordings with the same start, an end that isn't after its start or is
# more than a day after it, a recording that starts more than 30 s before the one before it ends, or that
# doesn't end after it, or any unreadable value.
#
# Before EACH delete, from scratch: no service window (now, or within 10 min); the time window; the plan from a new listing, where the file is still
# the same one and still a DELETE row; the box is up for 60 min; nothing in the directory changed for
# 60 min; exactly one OBS runs, its websocket says that it doesn't record, stream or run a replay buffer,
# and it records into this directory (with no OBS: vswitcher runs, says the same and records here); no process of ANY user has a file in the directory open
# (strih_recordings_guard.py, a kernel write lease). The delete itself happens while the lease on that
# file is held. One run deletes at most SRK_MAX_DELETES recordings. Each delete comes at most SRK_MAX_TURN_S after its turn began, measured on a clock that also runs while
# the box is suspended: a run that was paused deletes nothing more. "Cannot read it" always stops. INT, TERM and HUP stop before the next delete.
#
# Exit: 0 done (or nothing to delete), 1 refused or failed, 2 usage, 3 held: a normal state stopped it
# (outside the window, in a service window, recording, streaming, OBS off, an open or fresh file, just booted, a signal).
#
# There is no test mode and no environment variable here: the tests SOURCE this file and replace the
# probe functions (the "probes" section) in their own shell. `bash -p` ignores BASH_ENV and exported
# functions, PATH is pinned below, and the python helper runs with -I and an empty environment.

export LC_ALL=C PATH=/usr/sbin:/usr/bin:/sbin:/bin

SRK_CONF=/etc/camera-box/strih-recordings-keep.conf
SRK_GUARD="$(dirname "${BASH_SOURCE[0]}")/strih_recordings_guard.py"
# = RR_PRODUCTION_SIZE_FLOOR_BYTES of strih-recordings-retention.sh (1 GiB, issue 1276; a test pins them equal).
SRK_FLOOR_BYTES=1073741824
# THE RULE (ROZHODNUTE 29.11.2026). A service window is <weekday, 1 = Monday> [<from> <to>) as HHMMSS of
# the START time in the name: Sunday 07-14 h, Wednesday and Thursday 15-21 h. A date is a SERVICE DAY when one chain
# that started in that day's window has at least SRK_SERVICE_DAY_BYTES (10 GB, decimal) and lasts at least
# SRK_CHAIN_MIN_S, from the start of its first part to the end of its last one.
SRK_SERVICE_WINDOWS=("7 070000 140000" "3 150000 210000" "4 150000 210000")
SRK_SERVICE_DAY_BYTES=10000000000
SRK_CHAIN_MIN_S=4500        # 75 min
SRK_CHAIN_GAP_S=120         # a part joins when it starts at most this long after the end of the one before
# ... or at most this long BEFORE that end: when OBS splits a recording, it names the new file (rounded
# down to the second) before it closes the old one (read in upstream 32.2.0, not measured here).
SRK_CHAIN_OVERLAP_S=30
# The rig's one zone (RIG_TIMEZONE of scripts/lib/rig-timezone.sh, a test pins them equal): OBS names the
# recordings in it. Used by its file path, so neither TZ nor TZDIR of the caller can move it.
SRK_ZONEFILE=/usr/share/zoneinfo/Europe/Bratislava
SRK_QUIET_S=3600            # nothing in the directory may have changed for this long
SRK_MIN_UPTIME_S=3600       # never soon after a boot
SRK_DELETE_FROM=050000      # deletes only from here ...
SRK_DELETE_TO=070000        # ... to here, local time, every day (--any-time skips only these two)
# One run deletes at most this many recordings, so a wrong plan can't empty the disk in one night. Single
# recordings make two a week. Services of 1.5 to 2.5 h in 15 min parts make about 16 to 20; 21 fit in a week.
SRK_MAX_DELETES=3           # the rest wait for the next run, which checks everything again
SRK_GUARD_TIMEOUT_S=60      # one guard call, then SRK_GUARD_KILL_S more before it is killed
SRK_GUARD_KILL_S=5
SRK_MAX_TURN_S=30           # from the listing of a turn to its unlink (= MAX_TURN_S of the guard)
# No delete starts in the last SRK_WINDOW_MARGIN_S of that window, or this long before a service window
# and until it ends. One turn makes four guard calls of at
# most 65 s each (260 s); this is more than twice that, and equals the service's TimeoutStartSec.
SRK_WINDOW_MARGIN_S=600
# The room of the next service (srk_need). An hour of one picture at 20 Mbit/s with its sound is 10.35 GB
# (measured on 27.12.2026, vswitcher#92). Deletes that still wait SRK_OVERDUE_DAYS after the newest service day
# are overdue.
SRK_BYTES_PER_HOUR=10400000000
SRK_VS_SETTINGS_URL=http://127.0.0.1:8780/api/v1/settings
SRK_PLAN_URL=https://dcontroller.newlevel.media/api/events
SRK_RESERVE_BYTES=20000000000
SRK_MIN_FREE_BYTES=45000000000
SRK_OVERDUE_DAYS=2
SRK_MTIME_LATE_S=86400      # a recording ends (its mtime) after its start, and at most this much after it
# The state of a run. Set here, so nothing of it can come from the caller's environment.
SRK_ANY_TIME=0 SRK_WHY="" SRK_NOW="" SRK_KEEP="" SRK_DIR="" SRK_ROW="" SRK_CURRENT="" SRK_DRY_RC=0 SRK_TURN=""
SRK_CUTOFF="" SRK_SERVICE_DAYS=0 SRK_LARGEST_DAY=0
SRK_RECS=() SRK_PLAN=() SRK_DAYS=()
SRK_FREE="" SRK_NEED="" SRK_AFTER="" SRK_HOURS="" SRK_PICTURES="" SRK_OVERDUE="" SRK_PLAN_STATE="" SRK_DELETES=0
# Digit sets are spelled out: a bracket range follows the locale.
SRK_NAME_RE='^([0123456789]{4}-[0123456789]{2}-[0123456789]{2}) ([0123456789]{2})-([0123456789]{2})-([0123456789]{2})( cam[123456789][0123456789]?)?\.(mkv|mp4|mov)$'
# One listing record: <type> <dev>:<inode> <size> <mtime, 10 decimals> <name, any byte but NUL>.
SRK_REC_RE='^([bcdflpsDU?]) ([0123456789]{1,20}:[0123456789]{1,20}) ([0123456789]{1,15}) ([0123456789]{1,12}\.[0123456789]{10}) (.+)$'

srk_err() { echo "ERROR: $*" >&2; }

# srk_keep_ok N -> 0 iff N is a decimal 2..99 with no leading zero.
srk_keep_ok() { [[ "${1-}" =~ ^([23456789]|[123456789][0123456789])$ ]]; }

# srk_date ARGS... -> `date ARGS...` in the rig's zone, as "<epoch> <utc offset> <weekday> <Y-m-d> <H-M-S>".
# rc 1 on a missing zone file (date would silently print UTC), a failed date, or an offset that isn't
# Bratislava's +0100 / +0200. The ONE place that turns an epoch into local time, or back.
srk_date() {
  local out
  if [ -z "$SRK_ZONEFILE" ] || [ ! -f "$SRK_ZONEFILE" ] || [ ! -r "$SRK_ZONEFILE" ]; then
    srk_err "the time zone file '${SRK_ZONEFILE}' cannot be read"; return 1
  fi
  out="$(TZ=":${SRK_ZONEFILE}" date "$@" '+%s %z %u %Y-%m-%d %H-%M-%S' 2>/dev/null)" || return 1
  if ! [[ "$out" =~ ^[0123456789]{1,12}\ [+-][0123456789]{4}\ [1234567]\ [0123456789]{4}(-[0123456789]{2}){2}\ [0123456789]{2}(-[0123456789]{2}){2}$ ]]; then
    return 1
  fi
  case "$out" in
    *\ +0100\ * | *\ +0200\ *) ;;
    *) srk_err "the time zone gives a wrong offset: ${out}"; return 1 ;;
  esac
  printf '%s\n' "$out"
}

# srk_name_time DATE HH MM SS -> "<epoch> <weekday>" of that local time, or rc 1 when it isn't a real
# calendar time (the conversion is read back, so nothing is ever normalised silently). In the repeated
# hour of the autumn change it is the SECOND pass; the skipped hour of the spring change is refused. The
# offset is always given: date's own pick for a repeated hour differs between machines (issue 1565 CI).
# +0100 first, because in the repeated hour it is the later pass; elsewhere only one offset reads back.
srk_name_time() {
  local out epoch weekday rest offset
  for offset in +0100 +0200; do
    out="$(srk_date -d "$1 $2:$3:$4 $offset")" || return 1
    epoch="${out%% *}"; rest="${out#* }"; rest="${rest#* }"; weekday="${rest%% *}"
    if [ "${rest#* }" = "$1 $2-$3-$4" ]; then printf '%s %s\n' "$epoch" "$weekday"; return 0; fi
  done
  return 1
}

# srk_in_service_window WEEKDAY HHMMSS -> 0 iff that start time is in a service window.
srk_in_service_window() {
  local window day from to
  for window in "${SRK_SERVICE_WINDOWS[@]}"; do
    day="${window%% *}"; from="${window#* }"; to="${from#* }"; from="${from%% *}"
    if [ "$1" = "$day" ] && [ "$((10#$2))" -ge "$((10#$from))" ] && [ "$((10#$2))" -lt "$((10#$to))" ]; then return 0; fi
  done
  return 1
}

# srk_plan NOW KEEP RECORD... -> the decision, as rows in SRK_PLAN: `KEEP|DELETE|IGNORE <dev:inode> <size>
# <mtime> <name>` (the IGNOREs in listing order, then the KEEPs newest first, then the DELETEs oldest
# first). Also SRK_CUTOFF (the date of the KEEPth newest service day, empty with fewer), SRK_SERVICE_DAYS
# (how many) and SRK_LARGEST_DAY (the bytes of ALL recordings of the largest one, and of what its chains
# recorded after midnight). DELETE = a recording whose CHAIN is over before the cutoff: the date of the
# chain's last part decides for all of it, so a chain over midnight is never cut in two. Nothing from the
# cutoff date or later is a DELETE, and nothing without a cutoff. SRK_DAYS lists the service days with
# their bytes, newest first.
# Pure: no file but the zone's, no clock. rc 1 and NO rows on anything odd. It is called as
# `srk_plan ... || ...`, where bash ignores `set -e`: every command that can fail is checked here
# (recordings-retention.md).
srk_plan() {
  local now="${1-}" keep="${2-}" rec kind id size mtime name day hms when sec frac epoch i j n row date stem
  local end_sec=0 end_frac=0 before="" over first=0 bytes=0 from="" inside=0 chain=0   # the chain so far
  local -a ops=() ignored=() kept=() gone=() chain_last=()
  local -A start_of=() chain_of=() total=() service=() camera=()
  local oldest="" oldest_at=0      # the oldest KEPT recording: its date and its start
  SRK_PLAN=(); SRK_DAYS=(); SRK_CUTOFF=""; SRK_SERVICE_DAYS=0; SRK_LARGEST_DAY=0
  [[ "$now" =~ ^[0123456789]{1,12}$ ]] || { srk_err "the clock reads '${now}', not an epoch"; return 1; }
  srk_keep_ok "$keep" || { srk_err "STRIH_RECORDINGS_KEEP must be a whole number 2..99, got '${keep}'"; return 1; }
  shift 2 || return 1
  for rec in "$@"; do
    if ! [[ "$rec" =~ $SRK_REC_RE ]]; then
      srk_err "unreadable directory entry: $(printf '%q' "$rec")"; return 1
    fi
    kind="${BASH_REMATCH[1]}"; id="${BASH_REMATCH[2]}"; size="${BASH_REMATCH[3]}"
    mtime="${BASH_REMATCH[4]}"; name="${BASH_REMATCH[5]}"
    if [ "$kind" != f ] || [ "$size" -lt "$SRK_FLOOR_BYTES" ] || ! [[ "$name" =~ $SRK_NAME_RE ]]; then
      ignored+=("IGNORE ${id} ${size} ${mtime} ${name}")
      continue
    fi
    date="${BASH_REMATCH[1]}"; hms="${BASH_REMATCH[2]}${BASH_REMATCH[3]}${BASH_REMATCH[4]}"
    if [ -n "${BASH_REMATCH[5]}" ]; then camera["$name"]=1; fi
    when="$(srk_name_time "$date" "${hms:0:2}" "${hms:2:2}" "${hms:4:2}")" \
      || { srk_err "'${name}' is not a real calendar time in the rig's time zone"; return 1; }
    epoch="${when% *}"; day="${when#* }"
    sec="${mtime%.*}"
    if [ "$((10#$epoch))" -gt "$((10#$now))" ] || [ "$((10#$sec))" -gt "$((10#$now))" ]; then
      srk_err "'${name}' is in the future (its name or its mtime): the clock or the name is wrong"; return 1
    fi
    if [ "$((10#$sec))" -lt "$((10#$epoch))" ] \
      || { [ "$((10#$sec))" -eq "$((10#$epoch))" ] && [ "$((10#${mtime#*.}))" -eq 0 ]; }; then
      srk_err "the end (mtime) of '${name}' is not after its start: was the clock or the file changed?"; return 1
    fi
    if [ "$((10#$sec))" -gt "$((10#$epoch + SRK_MTIME_LATE_S))" ]; then
      srk_err "the mtime of '${name}' does not match its name: was it copied, renamed or edited?"; return 1
    fi
    start_of["${name:0:19}"]="$((10#$epoch)) ${day} ${hms}"
    ops+=("${name:0:19}|${id} ${size} ${mtime} ${name}")
  done
  # Newest first by the 19-character start time, which sorts as text in the C locale.
  n="${#ops[@]}"
  for ((i = 1; i < n; i++)); do
    rec="${ops[i]}"
    for ((j = i; j > 0; j--)); do
      [[ "${ops[j - 1]:0:19}" < "${rec:0:19}" ]] || break
      ops[j]="${ops[j - 1]}"
    done
    ops[j]="$rec"
  done
  stem=""
  for ((i = 0; i < n; i++)); do
    row="${ops[i]#*|* * * }"
    [ -z "${camera["$row"]-}" ] || continue
    if [ "${ops[i]:0:19}" != "$stem" ]; then stem="${ops[i]:0:19}"; else
      srk_err "two recordings with the same start, ${ops[i]:0:19} (a remux?): both would count towards that day. Move the copy to another directory"
      return 1
    fi
  done
  # Oldest first: the chains. An end is whole seconds plus a fraction of ten digits, a start has no
  # fraction. Every end must be later than the one before it, so one step back is always enough to check.
  for ((i = n - 1; i >= 0; i--)); do
    stem="${ops[i]:0:19}"; date="${stem:0:10}"
    row="${ops[i]#*|}"; row="${row#* }"; size="$((10#${row%% *}))"; row="${row#* }"; mtime="${row%% *}"; name="${row#* }"
    if [ -n "${camera["$name"]-}" ]; then
      total["$date"]=$((${total["$date"]:-0} + size))      # it needs its room, and that is all
      continue
    fi
    sec="$((10#${mtime%.*}))"; frac="$((10#${mtime#*.}))"
    when="${start_of["$stem"]}"; epoch="${when%% *}"; when="${when#* }"; day="${when% *}"; hms="${when#* }"
    if [ -n "$before" ]; then
      over=$((end_sec - epoch))
      if [ "$over" -gt "$SRK_CHAIN_OVERLAP_S" ] || { [ "$over" -eq "$SRK_CHAIN_OVERLAP_S" ] && [ "$end_frac" -gt 0 ]; }; then
        srk_err "'${before}' and '${name}' overlap by more than ${SRK_CHAIN_OVERLAP_S} s: was the clock or a file changed, or is one a copy?"
        return 1
      fi
      if [ "$sec" -lt "$end_sec" ] || { [ "$sec" -eq "$end_sec" ] && [ "$frac" -le "$end_frac" ]; }; then
        srk_err "'${name}' does not end after '${before}', which started before it: was the clock or a file changed?"
        return 1
      fi
    fi
    # a gap of 120 s and any fraction has more than 120 whole seconds between the two, so it is a break
    if [ -z "$before" ] || [ "$((epoch - end_sec))" -gt "$SRK_CHAIN_GAP_S" ]; then
      chain=$((chain + 1)); first="$epoch"; bytes=0; from="$date"; inside=0
      if srk_in_service_window "$day" "$hms"; then inside=1; fi
    fi
    before="$name"; end_sec="$sec"; end_frac="$frac"
    bytes=$((bytes + size)); chain_of["$stem"]="$chain"; chain_last[chain]="$date"
    total["$date"]=$((${total["$date"]:-0} + size))
    if [ "$date" != "$from" ]; then total["$from"]=$((${total["$from"]:-0} + size)); fi
    if [ "$inside" = 1 ] && [ "$bytes" -ge "$SRK_SERVICE_DAY_BYTES" ] && [ "$((sec - first))" -ge "$SRK_CHAIN_MIN_S" ]; then
      service["$from"]=1
    fi
  done
  # The service days, newest first, and the cutoff.
  date=""
  for ((i = 0; i < n; i++)); do
    [ "${ops[i]:0:10}" != "$date" ] || continue
    date="${ops[i]:0:10}"
    [ "${service["$date"]:-0}" = 1 ] || continue
    SRK_SERVICE_DAYS=$((SRK_SERVICE_DAYS + 1))
    SRK_DAYS+=("${date} ${total["$date"]}")
    if [ "$SRK_SERVICE_DAYS" -eq "$keep" ]; then SRK_CUTOFF="$date"; fi
    if [ "${total["$date"]}" -gt "$SRK_LARGEST_DAY" ]; then SRK_LARGEST_DAY="${total["$date"]}"; fi
  done
  # The programs that stay decide about the cameras' files: the oldest one of them.
  for ((i = 0; i < n; i++)); do
    stem="${ops[i]:0:19}"; name="${ops[i]#*|* * * }"
    [ -z "${camera["$name"]-}" ] || continue
    date="${chain_last[${chain_of["$stem"]}]}"
    if [ -z "$SRK_CUTOFF" ] || ! [[ "$date" < "$SRK_CUTOFF" ]]; then
      oldest="${stem:0:10}"; oldest_at="${start_of["$stem"]%% *}"
    fi
  done
  for ((i = 0; i < n; i++)); do
    row="${ops[i]#*|}"; stem="${ops[i]:0:19}"; name="${row#* * * }"
    if [ -n "${camera["$name"]-}" ]; then
      # a date from the cutoff on keeps it; so does a program that stays and began before this file ended
      date="${stem:0:10}"; mtime="${row#* * }"; mtime="${mtime%% *}"
      if [ "${#oldest}" -ne 10 ] || ! [[ "$date" < "$oldest" ]] || [ "$((10#${mtime%.*}))" -ge "$oldest_at" ]; then
        kept+=("KEEP ${row}"); continue
      fi
    else
      date="${chain_last[${chain_of["$stem"]}]}"
    fi
    if [ "${#SRK_CUTOFF}" -eq 10 ] && [ "${#date}" -eq 10 ] && [ "$SRK_SERVICE_DAYS" -ge "$keep" ] \
      && [[ "$date" < "$SRK_CUTOFF" ]]; then
      gone=("DELETE ${row}" ${gone[@]+"${gone[@]}"})
    else
      kept+=("KEEP ${row}")
    fi
  done
  SRK_PLAN=(${ignored[@]+"${ignored[@]}"} ${kept[@]+"${kept[@]}"} ${gone[@]+"${gone[@]}"})
}

# --- the record directory ------------------------------------------------------------------------
# rr_ini_get and rr_obs_profile_record_dir are the E2E sweep's own functions. That script is sent to a box
# as one `bash -s` stream, so it cannot source a lib, and it has no source guard. These are copies, and
# tests/python/test_strih_recordings_keep_plan_1565.py fails when either side changes alone.

# rr_ini_get <file> <section> <key> -> the value (empty when absent); CRLF-tolerant; never fails.
rr_ini_get() {
  [ -r "$1" ] || return 0
  awk -v sec="[$2]" -v key="$3" '
    { sub(/\r$/, "") }
    /^\[/ { insec = ($0 == sec); next }
    insec { i = index($0, "="); if (i > 0 && substr($0, 1, i - 1) == key) { print substr($0, i + 1); exit } }
  ' "$1"
}

# rr_obs_profile_record_dir <obs_config_dir> -> the ACTIVE OBS profile's record path, or rc 1 + why.
rr_obs_profile_record_dir() {
  local cfg="$1" pdir="" ini mode rectype key dir k
  for k in ProfileDir Profile; do
    for ini in "$cfg/user.ini" "$cfg/global.ini"; do
      pdir="$(rr_ini_get "$ini" Basic "$k")"
      if [ -n "$pdir" ]; then break 2; fi
    done
  done
  if [ -z "$pdir" ]; then
    echo "ERROR: cannot resolve the active OBS profile (no [Basic] ProfileDir in $cfg/user.ini or global.ini)" >&2
    return 1
  fi
  ini="$cfg/basic/profiles/$pdir/basic.ini"
  if [ ! -r "$ini" ]; then
    echo "ERROR: the active OBS profile '$pdir' has no readable basic.ini ($ini)" >&2
    return 1
  fi
  mode="$(rr_ini_get "$ini" Output Mode)"
  if [ "$mode" = "Advanced" ]; then
    rectype="$(rr_ini_get "$ini" AdvOut RecType)"
    if [ "$rectype" = "FFmpeg" ]; then key="FFFilePath"; else key="RecFilePath"; fi
    dir="$(rr_ini_get "$ini" AdvOut "$key")"
    key="AdvOut] $key"
  else
    key="SimpleOutput] FilePath"
    dir="$(rr_ini_get "$ini" SimpleOutput FilePath)"
  fi
  if [ -z "$dir" ]; then
    echo "ERROR: the active OBS profile '$pdir' ($ini) has no [$key record path" >&2
    return 1
  fi
  printf '%s\n' "$dir"
}

# --- probes: the reads of this machine (the tests replace these in their own shell) ------------------
srk_now() { date +%s; }
srk_uid() { id -u; }
srk_home() { getent passwd "$(srk_uid)" | cut -d: -f6; }
# /proc/uptime is CLOCK_BOOTTIME: it also runs while the box is suspended.
srk_boottime() { local up; read -r up _ < /proc/uptime || return 1; printf '%s\n' "${up%%.*}"; }
srk_uptime_s() { srk_boottime; }
srk_fs_type() { stat -f -c %T -- "$1"; }
srk_free_bytes() {
  local out
  out="$(stat -f -c '%a %S' -- "$1")" || return 1
  [[ "$out" =~ ^([0123456789]{1,15})\ ([0123456789]{1,7})$ ]] || return 1
  printf '%s\n' "$((10#${BASH_REMATCH[1]} * 10#${BASH_REMATCH[2]}))"
}
# The hours of the next planned service, rounded up (dcontroller's plan of events). rc 1 = no answer.
srk_next_hours() {
  curl -fsS --noproxy '*' --max-time 6 "$SRK_PLAN_URL" 2>/dev/null | /usr/bin/python3 -I -c '
import json, sys
e = json.load(sys.stdin)["next"]
print(-(-(int(e["end"]) - int(e["start"])) // 3600))' 2>/dev/null
}
# How many pictures vswitcher records here: the program and the cameras set to go with it. rc 1 = no answer.
srk_pictures() {
  curl -fsS --noproxy '*' --max-time 6 "$SRK_VS_SETTINGS_URL" 2>/dev/null | /usr/bin/python3 -I -c '
import json, sys
c = json.load(sys.stdin)["recordWithProgram"]
print(1 + len(c) if isinstance(c, list) else "")' 2>/dev/null
}
# The number of OBS processes, of any user (pgrep: 1 = none, above 1 = it failed).
srk_obs_count() {
  local n rc=0
  n="$(pgrep -c -x obs)" || rc=$?
  [ "$rc" -le 1 ] || return 1
  printf '%s\n' "$n"
}
# `timeout` puts itself and the guard into a process group of their own. So a Ctrl-C in the terminal
# reaches only this script: the guard call finishes, then the trap stops the run. `env -i`: no proxy
# variable may send the OBS question elsewhere.
srk_guard() {
  timeout -k "$SRK_GUARD_KILL_S" "$SRK_GUARD_TIMEOUT_S" \
    env -i LC_ALL=C PATH="$PATH" /usr/bin/python3 -I -B "$SRK_GUARD" "$@" </dev/null
}
srk_obs_ws() { srk_guard obs-state; }
srk_obs_dir() { srk_guard obs-record-dir "$1" >/dev/null; }
srk_vs() { srk_guard vs-state; }
srk_vs_dir() { srk_guard vs-record-dir "$1" >/dev/null; }
srk_open_check() { srk_guard open-check "$1" >/dev/null; }
srk_delete() { srk_guard delete "$@"; }

# --- the run -----------------------------------------------------------------------------------------

# srk_read_keep -> SRK_KEEP from SRK_CONF: exactly one `STRIH_RECORDINGS_KEEP=<2..99>` line, parsed, never sourced.
srk_read_keep() {
  local text
  SRK_KEEP=""
  text="$(cat -- "$SRK_CONF")" || { srk_err "cannot read STRIH_RECORDINGS_KEEP from ${SRK_CONF} (setup-strih writes it)"; return 1; }
  if [[ "$text" =~ ^STRIH_RECORDINGS_KEEP=([0123456789]+)$ ]] && srk_keep_ok "${BASH_REMATCH[1]}"; then
    SRK_KEEP="${text#*=}"
    return 0
  fi
  srk_err "${SRK_CONF} must hold one line, STRIH_RECORDINGS_KEEP=<2..99>"
  return 1
}

# srk_find_dir -> SRK_DIR: the active OBS profile's record directory, checked: an absolute canonical path
# (no symlink in it), a directory this user owns and can use, on a local filesystem. Never as root.
srk_find_dir() {
  local uid home dir real owner fs
  SRK_DIR=""
  uid="$(srk_uid)" || { srk_err "cannot read this user's uid"; return 1; }
  [[ "$uid" =~ ^[0123456789]{1,10}$ ]] || { srk_err "this user's uid reads '${uid}'"; return 1; }
  [ "$((10#$uid))" -ne 0 ] || { srk_err "never run this as root: run it as the user that owns the recordings"; return 1; }
  home="$(srk_home)" || { srk_err "cannot read this user's home directory"; return 1; }
  [ -n "$home" ] || { srk_err "this user has no home directory"; return 1; }
  dir="$(rr_obs_profile_record_dir "${home}/.config/obs-studio")" || return 1
  while [[ "$dir" == ?*/ ]]; do dir="${dir%/}"; done
  case "$dir" in /?*) ;; *) srk_err "the record directory '${dir}' is not an absolute path"; return 1 ;; esac
  real="$(realpath -e -- "$dir" 2>/dev/null)" || { srk_err "the record directory does not exist: ${dir}"; return 1; }
  if [ "$real" != "$dir" ] || [ -L "$dir" ] || [ ! -d "$dir" ]; then
    srk_err "the record directory must be a real directory with no symlink in its path: ${dir} is ${real}"; return 1
  fi
  owner="$(stat -c %u -- "$dir")" || { srk_err "cannot read the owner of ${dir}"; return 1; }
  [ "$owner" = "$uid" ] || { srk_err "uid ${uid} is not the owner of ${dir} (uid ${owner})"; return 1; }
  if [ ! -r "$dir" ] || [ ! -w "$dir" ] || [ ! -x "$dir" ]; then srk_err "no full access to ${dir}"; return 1; fi
  fs="$(srk_fs_type "$dir")" || { srk_err "cannot tell whether ${dir} is on a local disk"; return 1; }
  case "$fs" in
    ext2/ext3 | xfs | btrfs | f2fs | tmpfs) ;;   # `stat` names ext4 "ext2/ext3"; a lease is local to this kernel
    *) srk_err "${dir} is on '${fs}', not a known local filesystem"; return 1 ;;
  esac
  SRK_DIR="$dir"
}

# srk_scan -> SRK_RECS: one NUL-safe record per entry of SRK_DIR, never recursive. find's exit status
# comes as the LAST record, after all the others: a failed, killed or cut-off listing has no `rc=0` there
# and is refused. (`wait "$!"` can't be used: bash 5.2 returned -1 for it in 3 of 107600 fresh shells
# although find had exited 0.) `set +e`: the substitution inherits errexit, which would skip the status.
srk_scan() {
  local n
  SRK_RECS=()
  mapfile -d '' -t SRK_RECS < <(
    set +e
    find "${SRK_DIR}/" -mindepth 1 -maxdepth 1 -printf '%y %D:%i %s %T@ %f\0'
    printf 'rc=%s\0' "$?"
  ) || { SRK_RECS=(); srk_err "cannot list ${SRK_DIR}"; return 1; }
  n="${#SRK_RECS[@]}"
  if [ "$n" -lt 1 ] || [ "${SRK_RECS[n - 1]}" != "rc=0" ]; then
    SRK_RECS=(); srk_err "cannot list ${SRK_DIR} (the listing failed or is incomplete)"; return 1
  fi
  unset "SRK_RECS[n - 1]"
}

# srk_clock -> SRK_NOW, the ONE reading of the clock that a turn's plan and all of its checks use.
srk_clock() {
  SRK_NOW=""
  SRK_NOW="$(srk_now)" || { SRK_NOW=""; srk_err "the clock cannot be read"; return 1; }
  if ! [[ "$SRK_NOW" =~ ^[0123456789]{1,12}$ ]]; then
    srk_err "the clock reads '${SRK_NOW}'"; SRK_NOW=""; return 1
  fi
}

# srk_need BYTES -> the free space the next service needs when it records BYTES.
srk_need() {
  local need=$((10#$1 + SRK_RESERVE_BYTES))
  if [ "$need" -lt "$SRK_MIN_FREE_BYTES" ]; then need="$SRK_MIN_FREE_BYTES"; fi
  printf '%s\n' "$need"
}

# srk_room -> SRK_FREE and SRK_NEED, after srk_plan. The plan of events and vswitcher are asked once in a run
# (a turn has no time for it). SRK_HOURS is then 1..24, or `none`, and the largest service day counts.
srk_room() {
  SRK_FREE="$(srk_free_bytes "$SRK_DIR")" || { srk_err "the free space of ${SRK_DIR} cannot be read"; return 1; }
  [[ "$SRK_FREE" =~ ^[0123456789]{1,17}$ ]] || { srk_err "the free space of ${SRK_DIR} reads '${SRK_FREE}'"; return 1; }
  SRK_FREE=$((10#$SRK_FREE))
  if [ -z "$SRK_HOURS" ]; then
    SRK_HOURS="$(srk_next_hours)" || SRK_HOURS=none
    SRK_PICTURES="$(srk_pictures)" || SRK_HOURS=none
    [[ "$SRK_HOURS" =~ ^([123456789]|1[0123456789]|2[01234])$ ]] || SRK_HOURS=none
    [[ "$SRK_PICTURES" =~ ^[123456789]$ ]] || SRK_HOURS=none
  fi
  if [ "$SRK_HOURS" = none ]; then SRK_NEED="$(srk_need "$SRK_LARGEST_DAY")" || return 1
  else SRK_NEED="$(srk_need "$((SRK_HOURS * SRK_PICTURES * SRK_BYTES_PER_HOUR))")" || return 1; fi
}

# srk_spare -> SRK_PLAN again, where a DELETE that the next service does not need is a KEEP (issue 1726): from
# the oldest on, a row stays a DELETE only while SRK_FREE + the rows before it is less than SRK_NEED.
# SRK_AFTER = the free space after the DELETEs that are left.
srk_spare() {
  local row size
  local -a rows=() spared=() gone=()
  SRK_AFTER="$SRK_FREE"
  for row in ${SRK_PLAN[@]+"${SRK_PLAN[@]}"}; do
    case "$row" in
      DELETE\ *)
        if [ "$SRK_AFTER" -ge "$SRK_NEED" ]; then
          spared=("KEEP ${row#DELETE }" ${spared[@]+"${spared[@]}"}); continue
        fi
        size="${row#* * }"; size="${size%% *}"
        [[ "$size" =~ ^[0123456789]{1,15}$ ]] || { srk_err "a planned size reads '${size}'"; SRK_PLAN=(); return 1; }
        SRK_AFTER=$((SRK_AFTER + 10#$size)); gone+=("$row") ;;
      *) rows+=("$row") ;;
    esac
  done
  SRK_PLAN=(${rows[@]+"${rows[@]}"} ${spared[@]+"${spared[@]}"} ${gone[@]+"${gone[@]}"})
}

# srk_refresh -> SRK_NOW, SRK_RECS and SRK_PLAN, all read again.
srk_refresh() {
  SRK_PLAN=(); SRK_DAYS=()
  srk_clock || return 1
  srk_scan || return 1
  srk_plan "$SRK_NOW" "$SRK_KEEP" ${SRK_RECS[@]+"${SRK_RECS[@]}"} || return 1
  if ! srk_room || ! srk_spare; then SRK_PLAN=(); return 1; fi
}

# srk_local EPOCH -> that time in the rig's zone as "<weekday> <H-M-S>"; rc 1 unless date answered for EPOCH.
srk_local() {
  local out rest
  out="$(srk_date -d "@$1")" || return 1
  [ "${out%% *}" = "$1" ] || return 1
  rest="${out#* * }"
  printf '%s %s\n' "${rest%% *}" "${rest##* }"
}

# The gates: rc 0 = go on, 3 = held by a normal state, 1 = not proven; SRK_WHY says why.
# Neither SRK_NOW nor the time SRK_WINDOW_MARGIN_S later may be in a service window. These two ends are
# enough, because every window is longer than the margin. No option skips this.
srk_gate_service() {
  local at out hms
  for at in "$SRK_NOW" "$((10#$SRK_NOW + SRK_WINDOW_MARGIN_S))"; do
    out="$(srk_local "$at")" || { SRK_WHY="the local time cannot be read"; return 1; }
    hms="${out#* }"
    if srk_in_service_window "${out%% *}" "${hms//-/}"; then
      SRK_WHY="it is in a service window, or less than ${SRK_WINDOW_MARGIN_S} s before one (Sunday 07:00-14:00, Wednesday and Thursday 15:00-21:00)"
      return 3
    fi
  done
}

# SRK_NOW must be in [SRK_DELETE_FROM, SRK_DELETE_TO) with SRK_WINDOW_MARGIN_S left, in the rig's zone.
srk_gate_window() {
  local out hms now_s from_s to_s
  out="$(srk_local "$SRK_NOW")" || { SRK_WHY="the local time cannot be read"; return 1; }
  hms="${out#* }"
  now_s=$((10#${hms:0:2} * 3600 + 10#${hms:3:2} * 60 + 10#${hms:6:2}))
  from_s=$((10#${SRK_DELETE_FROM:0:2} * 3600 + 10#${SRK_DELETE_FROM:2:2} * 60 + 10#${SRK_DELETE_FROM:4:2}))
  to_s=$((10#${SRK_DELETE_TO:0:2} * 3600 + 10#${SRK_DELETE_TO:2:2} * 60 + 10#${SRK_DELETE_TO:4:2}))
  if [ "$now_s" -lt "$from_s" ] || [ "$((now_s + SRK_WINDOW_MARGIN_S))" -ge "$to_s" ]; then
    SRK_WHY="it is ${hms//-/:}, and deletes run only from 05:00 to 07:00 (none starts in the last ${SRK_WINDOW_MARGIN_S} s)"
    return 3
  fi
}

srk_gate_uptime() {
  local up
  if ! up="$(srk_uptime_s)" || ! [[ "$up" =~ ^[0123456789]{1,12}$ ]]; then
    SRK_WHY="the uptime cannot be read"; return 1
  fi
  if [ "$((10#$up))" -lt "$SRK_MIN_UPTIME_S" ]; then
    SRK_WHY="the box booted only ${up} s ago (it waits ${SRK_MIN_UPTIME_S} s: operators may be starting up)"; return 3
  fi
}

# Over the listing of the last srk_refresh, whose records srk_plan has already checked.
srk_gate_quiet() {
  local rec sec
  for rec in ${SRK_RECS[@]+"${SRK_RECS[@]}"}; do
    [[ "$rec" =~ $SRK_REC_RE ]] || { SRK_WHY="unreadable directory entry"; return 1; }
    [ "${BASH_REMATCH[1]}" = f ] || continue
    sec="${BASH_REMATCH[4]%.*}"
    if [ "$((10#$sec))" -gt "$((10#$SRK_NOW))" ]; then
      SRK_WHY="$(printf '%q' "${BASH_REMATCH[5]}") was changed in the future: the clock is wrong"; return 1
    fi
    if [ "$((10#$SRK_NOW - 10#$sec))" -lt "$SRK_QUIET_S" ]; then
      SRK_WHY="$(printf '%q' "${BASH_REMATCH[5]}") changed $((10#$SRK_NOW - 10#$sec)) s ago (nothing may have changed for ${SRK_QUIET_S} s)"
      return 3
    fi
  done
}

# SRK_CUTS = the program that answers for this strih: obs, or vswitcher while no OBS runs (issue 1656).
srk_gate_obs() {
  local n state
  SRK_CUTS=obs
  if ! n="$(srk_obs_count)" || ! [[ "$n" =~ ^[0123456789]{1,6}$ ]]; then
    SRK_WHY="the number of OBS processes cannot be read"; return 1
  fi
  case "$n" in
    0) SRK_CUTS=vswitcher; srk_gate_vs; return ;;
    1) ;;
    *) SRK_WHY="${n} OBS processes run, and only one can answer"; return 1 ;;
  esac
  state="$(srk_obs_ws)" || state="not proven"
  case "$state" in
    idle) ;;
    recording | streaming | replay-buffer) SRK_WHY="OBS is ${state}"; return 3 ;;
    *) SRK_WHY="the OBS state cannot be read"; return 1 ;;
  esac
}

srk_gate_vs() {
  local state
  state="$(srk_vs)" || state="not proven"
  case "$state" in
    idle) ;;
    recording) SRK_WHY="vswitcher is recording"; return 3 ;;
    off) SRK_WHY="OBS is not running and vswitcher neither, so nothing can say that the box is idle"; return 3 ;;
    *) SRK_WHY="OBS is not running, and the state of vswitcher cannot be read"; return 1 ;;
  esac
}

srk_gate_obs_dir() {
  if [ "$SRK_CUTS" = vswitcher ]; then
    srk_vs_dir "$SRK_DIR" || { SRK_WHY="it is not proven that the running vswitcher records into ${SRK_DIR}"; return 1; }
    return 0
  fi
  srk_obs_dir "$SRK_DIR" || { SRK_WHY="it is not proven that the running OBS records into ${SRK_DIR}"; return 1; }
}

srk_gate_open() {
  local rc=0
  srk_open_check "$SRK_DIR" || rc=$?
  case "$rc" in
    0) ;;
    3) SRK_WHY="a file in ${SRK_DIR} is open (named above)"; return 3 ;;
    *) SRK_WHY="it is not proven that every file in ${SRK_DIR} is unused"; return 1 ;;
  esac
}

# srk_lock -> the lock on the directory, through fd 9 (kept until this shell ends).
srk_lock() {
  local rc=0
  exec 9<"$SRK_DIR" || { SRK_WHY="cannot open ${SRK_DIR} for the lock"; return 1; }
  flock -n -E 75 9 || rc=$?
  case "$rc" in
    0) ;;
    75) SRK_WHY="another run holds the lock on ${SRK_DIR}"; return 3 ;;
    *) SRK_WHY="cannot lock ${SRK_DIR}"; return 1 ;;
  esac
}

# Every gate in order. SRK_ANY_TIME=1 (--any-time) skips srk_gate_window and nothing else. The open-file
# check is last, so it is the closest to the delete.
srk_gates() {
  local gate rc
  SRK_WHY=""
  for gate in srk_gate_service srk_gate_window srk_gate_uptime srk_gate_quiet srk_gate_obs srk_gate_obs_dir srk_gate_open; do
    if [ "$gate" = srk_gate_window ] && [ "$SRK_ANY_TIME" = 1 ]; then continue; fi
    rc=0
    "$gate" || rc=$?
    case "$rc" in 0) ;; 3) return 3 ;; *) return 1 ;; esac
  done
}

# srk_fields ROW -> R_KIND R_ID R_SIZE R_MTIME R_NAME.
srk_fields() {
  local rest="$1"
  R_KIND="${rest%% *}"; rest="${rest#* }"
  R_ID="${rest%% *}"; rest="${rest#* }"
  R_SIZE="${rest%% *}"; rest="${rest#* }"
  R_MTIME="${rest%% *}"
  R_NAME="${rest#* }"
}

srk_print_plan() {   # [all]: also the IGNOREd entries, which are only counted otherwise
  local row others=0 cutoff="$SRK_CUTOFF"
  [ -n "$cutoff" ] || cutoff="none (fewer than ${SRK_KEEP} service days)"
  echo "strih-recordings-keep: ${SRK_DIR}, keep at least the newest ${SRK_KEEP} service days: ${SRK_SERVICE_DAYS} service days, cutoff ${cutoff}"
  echo "  free $(srk_gb "$SRK_FREE"), the next service needs $(srk_gb "$SRK_NEED") ($(srk_need_why))"
  for row in ${SRK_PLAN[@]+"${SRK_PLAN[@]}"}; do
    srk_fields "$row"
    if [ "$R_KIND" = IGNORE ]; then
      others=$((others + 1))
      [ "${1-}" = all ] || continue
      R_NAME="$(printf '%q' "$R_NAME")"
    fi
    printf '  %-6s %15s bytes  %s\n' "$R_KIND" "$R_SIZE" "$R_NAME"
  done
  echo "  ${others} other entries are never touched"
}

# srk_first_delete -> the first DELETE row (the oldest recording) in SRK_ROW, "" when there is none.
srk_first_delete() {
  local row
  SRK_ROW=""
  for row in ${SRK_PLAN[@]+"${SRK_PLAN[@]}"}; do
    case "$row" in DELETE\ *) SRK_ROW="$row"; return 0 ;; esac
  done
}

srk_stop() {   # RC: what stopped the run, the same way for every caller
  if [ "$1" = 3 ]; then echo "HELD: ${SRK_WHY} -- nothing more is deleted in this run" >&2; return 3; fi
  srk_err "${SRK_WHY} -- nothing more is deleted"
  return 1
}

# srk_check NAME RC [WHY] -> one line of the dry run. SRK_DRY_RC gets the worst: 1 (failed or not run)
# over 3 (held) over 0.
srk_check() {
  case "$2" in
    0) echo "CHECK $1: ok" ;;
    3) echo "CHECK $1: HELD (${3-})"; [ "$SRK_DRY_RC" != 0 ] || SRK_DRY_RC=3 ;;
    skip) echo "CHECK $1: NOT RUN (${3-})"; SRK_DRY_RC=1 ;;
    *) echo "CHECK $1: FAIL (${3-})"; SRK_DRY_RC=1 ;;
  esac
}

# The dry run goes through EVERY check, also after one failed and with nothing to delete.
srk_dry_run() {
  local keep=0 clock=0 dir=0 scan=0 plan=0 rc
  SRK_DRY_RC=0; SRK_RECS=(); SRK_PLAN=()
  srk_read_keep || keep=1
  srk_clock || clock=1
  srk_find_dir || dir=1
  if [ "$dir" = 0 ]; then srk_scan || scan=1; else scan=1; fi
  if [ "$keep$clock$dir" != 000 ]; then
    plan=skip
  elif [ "$scan" != 0 ]; then
    plan=1
  else
    { srk_plan "$SRK_NOW" "$SRK_KEEP" ${SRK_RECS[@]+"${SRK_RECS[@]}"} && srk_room && srk_spare; } || plan=1
  fi
  [ "$plan" != 0 ] || srk_print_plan all
  srk_check keep-count "$keep" "see the ERROR line"
  srk_check clock "$clock" "see the ERROR line"
  srk_check directory "$dir" "see the ERROR line"
  srk_check plan "$plan" "$([ "$plan" = skip ] && echo "a check above failed" || echo "see the ERROR line")"

  if [ "$clock" != 0 ]; then
    srk_check service-window skip "no clock"
    srk_check time-window skip "no clock"
  else
    rc=0; srk_gate_service || rc=$?; srk_check service-window "$rc" "$SRK_WHY"
    rc=0; srk_gate_window || rc=$?
    # a person reads the dry run in the daytime, so being outside the window is shown and is no failure
    if [ "$rc" = 3 ]; then echo "CHECK time-window: outside (${SRK_WHY})"; else srk_check time-window "$rc" "$SRK_WHY"; fi
  fi
  rc=0; srk_gate_uptime || rc=$?; srk_check uptime "$rc" "$SRK_WHY"
  if [ "$clock$scan" != 00 ]; then
    srk_check quiet-hour skip "no clock or no listing"
  else
    rc=0; srk_gate_quiet || rc=$?; srk_check quiet-hour "$rc" "$SRK_WHY"
  fi
  rc=0; srk_gate_obs || rc=$?; srk_check obs "$rc" "$SRK_WHY"
  if [ "$dir" != 0 ]; then
    srk_check obs-record-dir skip "no directory"
    srk_check open-files skip "no directory"
    srk_check lock skip "no directory"
  else
    rc=0; srk_gate_obs_dir || rc=$?; srk_check obs-record-dir "$rc" "$SRK_WHY"
    rc=0; srk_gate_open || rc=$?; srk_check open-files "$rc" "$SRK_WHY"
    rc=0; srk_lock || rc=$?; srk_check lock "$rc" "$SRK_WHY"
  fi

  srk_first_delete
  if [ "$plan" = 0 ] && [ -z "$SRK_ROW" ]; then echo "The plan has nothing to delete."; fi
  echo "DRY RUN: nothing deleted."
  return "$SRK_DRY_RC"
}

# The trap for INT, TERM and HUP. bash runs it between two commands, and after a guard call that is still
# running. It ends the run right there, so no delete can start after a signal: there is no flag that
# could be read too early.
srk_stopped() {
  trap '' INT TERM HUP
  if [ -n "$SRK_CURRENT" ]; then
    if [ -e "${SRK_DIR}/${SRK_CURRENT}" ] || [ -L "${SRK_DIR}/${SRK_CURRENT}" ]; then
      echo "${SRK_CURRENT} was not deleted" >&2
    else
      echo "${SRK_CURRENT} was deleted (its delete had already started)" >&2
    fi
  fi
  echo "HELD: stopped by SIG$1 -- nothing more is deleted in this run" >&2
  exit 3
}

srk_execute() {
  local rc row done_n=0 waiting=0
  local -A planned=()
  trap 'srk_stopped INT' INT
  trap 'srk_stopped TERM' TERM
  trap 'srk_stopped HUP' HUP
  srk_clock || return 1
  # In a service window nothing else is read. Outside the 05:00-07:00 window, or soon after a boot, not
  # even the directory is listed.
  rc=0; srk_gate_service || rc=$?
  if [ "$rc" = 0 ] && [ "$SRK_ANY_TIME" != 1 ]; then srk_gate_window || rc=$?; fi
  if [ "$rc" = 0 ]; then srk_gate_uptime || rc=$?; fi
  [ "$rc" = 0 ] || { srk_stop "$rc" || return $?; }
  srk_read_keep || return 1
  srk_find_dir || return 1
  rc=0; srk_lock || rc=$?
  [ "$rc" = 0 ] || { srk_stop "$rc" || return $?; }
  srk_refresh && srk_print_plan || return 1
  for row in ${SRK_PLAN[@]+"${SRK_PLAN[@]}"}; do
    case "$row" in DELETE\ *) srk_fields "$row"; planned["$R_NAME"]="${R_ID} ${R_SIZE} ${R_MTIME}" ;; esac
  done
  if [ "${#planned[@]}" = 0 ]; then echo "nothing to delete"; return 0; fi
  # One file per turn, everything read again in each turn. A turn deletes a file only when the FIRST plan
  # (printed above) already named exactly that file, so a run never goes past what its log shows.
  while :; do
    if ! SRK_TURN="$(srk_boottime)" || ! [[ "$SRK_TURN" =~ ^[0123456789]{1,12}$ ]]; then
      SRK_WHY="the boot clock cannot be read"; srk_stop 1 || return $?
    fi
    srk_refresh || return 1
    srk_first_delete
    [ -n "$SRK_ROW" ] || break
    if [ "$done_n" -ge "$SRK_MAX_DELETES" ]; then
      for row in "${SRK_PLAN[@]}"; do
        case "$row" in DELETE\ *) waiting=$((waiting + 1)) ;; esac
      done
      echo "one run deletes at most ${SRK_MAX_DELETES} recordings: ${waiting} recording(s) wait for the next run"
      return 0
    fi
    srk_fields "$SRK_ROW"
    if [ "${planned["$R_NAME"]-}" != "${R_ID} ${R_SIZE} ${R_MTIME}" ]; then
      SRK_WHY="'${R_NAME}' is not the planned file"; srk_stop 1 || return $?
    fi
    rc=0; srk_gates || rc=$?
    [ "$rc" = 0 ] || { srk_stop "$rc" || return $?; }
    SRK_CURRENT="$R_NAME"
    rc=0; srk_delete "$SRK_DIR" "$R_NAME" "$R_ID" "$R_SIZE" "$R_MTIME" "$((10#$SRK_TURN + SRK_MAX_TURN_S))" || rc=$?
    SRK_CURRENT=""
    case "$rc" in
      0) ;;
      3) SRK_WHY="'${R_NAME}' is in use, or this turn took longer than ${SRK_MAX_TURN_S} s (named above)"; srk_stop 3 || return $? ;;
      *) SRK_WHY="'${R_NAME}' could not be deleted safely"; srk_stop 1 || return $? ;;
    esac
    if [ -e "${SRK_DIR}/${R_NAME}" ] || [ -L "${SRK_DIR}/${R_NAME}" ]; then
      SRK_WHY="'${R_NAME}' is still there after its delete"; srk_stop 1 || return $?
    fi
    echo "  deleted ${R_SIZE} bytes  ${R_NAME}"
    unset "planned[$R_NAME]"
    done_n=$((done_n + 1))
  done
  echo "done: the newest ${SRK_KEEP} service days are kept, and every older recording there is room for"
}

# srk_read_status -> what --status and --report show, from one listing and one statfs: no lease, no lock
# and no question to OBS, so it's safe on a box that is ready for a service. rc 1 when the keep count, the
# directory or the free space can't be read. A refused plan is SRK_PLAN_STATE=refused.
srk_read_status() {
  local row newest
  SRK_PLAN_STATE=ok; SRK_DELETES=0; SRK_OVERDUE=no
  srk_read_keep && srk_find_dir || return 1
  if ! srk_refresh; then SRK_PLAN_STATE=refused; srk_room || return 1; SRK_AFTER="$SRK_FREE"; fi
  for row in ${SRK_PLAN[@]+"${SRK_PLAN[@]}"}; do
    case "$row" in DELETE\ *) SRK_DELETES=$((SRK_DELETES + 1)) ;; esac
  done
  if [ "$SRK_DELETES" -gt 0 ]; then
    newest="$(srk_name_time "${SRK_DAYS[0]%% *}" 12 00 00)" || return 1
    if [ "$((10#$SRK_NOW - 10#${newest%% *}))" -gt "$((SRK_OVERDUE_DAYS * 86400))" ]; then SRK_OVERDUE=yes; fi
  fi
}

srk_status() {
  srk_read_status || return 1
  printf '%s=%s\n' dir "$SRK_DIR" keep "$SRK_KEEP" service_days "$SRK_SERVICE_DAYS" largest_day "$SRK_LARGEST_DAY" \
    plan "$SRK_PLAN_STATE" delete "$SRK_DELETES" free "$SRK_FREE" need "$SRK_NEED" after "$SRK_AFTER" overdue "$SRK_OVERDUE"
}

srk_need_why() {
  if [ "$SRK_HOURS" = none ]; then echo "as the largest service day, the plan of events or vswitcher does not answer"
  else echo "${SRK_HOURS} h in the plan of events, ${SRK_PICTURES} recorded"; fi
}

srk_gb() { printf '%s.%s GB' "$((10#$1 / 1000000000))" "$((10#$1 % 1000000000 / 100000000))"; }

srk_report() {
  local row problem=""
  if ! srk_read_status; then echo "STATUS UNKNOWN: something could not be read (see the ERROR line)"; return 1; fi
  echo "strih-recordings-keep: ${SRK_DIR}, keep at least ${SRK_KEEP} service days, ${SRK_SERVICE_DAYS} counted"
  for row in ${SRK_DAYS[@]+"${SRK_DAYS[@]}"}; do
    echo "  service day ${row% *}  $(srk_gb "${row#* }")"
  done
  for row in ${SRK_PLAN[@]+"${SRK_PLAN[@]}"}; do
    case "$row" in DELETE\ *) srk_fields "$row"; echo "  pending delete: ${R_NAME}  $(srk_gb "$R_SIZE")" ;; esac
  done
  echo "  ${SRK_DELETES} recording(s) wait for a delete, overdue: ${SRK_OVERDUE}"
  echo "  free: $(srk_gb "$SRK_FREE"), needed for the next service: $(srk_gb "$SRK_NEED") ($(srk_need_why)), free after the deletes: $(srk_gb "$SRK_AFTER")"
  if [ "$SRK_PLAN_STATE" != ok ]; then problem="; the plan refuses, so nothing would be deleted (see the ERROR line)"; fi
  if [ "$SRK_OVERDUE" != no ]; then problem="${problem}; the deletes are overdue"; fi
  if [ "$SRK_AFTER" -lt "$SRK_NEED" ]; then problem="${problem}; not enough free space for the next service, also after the deletes"; fi
  if [ -n "$problem" ]; then echo "STATUS PROBLEM: ${problem#; }"; return 1; fi
  echo "STATUS OK"
}

srk_usage() {
  echo "usage: strih-recordings-keep.sh [--execute [--any-time] | --status | --report | --help]   (no argument = dry run)" >&2
  return 2
}

srk_main() {
  local arg mode="" any=0
  SRK_ANY_TIME=0
  for arg in "$@"; do
    case "$arg" in
      --execute | --status | --report | --help | -h) [ -z "$mode" ] || { srk_usage || return $?; }; mode="$arg" ;;
      --any-time) [ "$any" = 0 ] || { srk_usage || return $?; }; any=1 ;;
      *) srk_usage || return $? ;;
    esac
  done
  if [ "$any" = 1 ]; then
    [ "$mode" = --execute ] || { srk_usage || return $?; }
    SRK_ANY_TIME=1
  fi
  case "$mode" in
    --execute) srk_execute || return $? ;;
    --status) srk_status || return $? ;;
    --report) srk_report || return $? ;;
    --help | -h) awk 'NR <= 4 { next } /^$/ { exit } /^#/ { sub(/^# ?/, ""); print }' "${BASH_SOURCE[0]}" ;;
    *) srk_dry_run || return $? ;;
  esac
}

# --- source guard ----------------------------------------------------------------------------------
if [ "${BASH_SOURCE[0]}" != "$0" ]; then return 0; fi
srk_main "$@"
