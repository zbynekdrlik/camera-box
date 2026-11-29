#!/bin/bash -p
# strih-recordings-keep.sh (issue 1565) -- keep the newest N operator recordings on a strih box; header below.
set -euo pipefail
#
# Owner, 29.11.2026: both strih boxes (strih-pp, strih-snv) keep only the last two operator recordings.
# This REPLACES the issue-1276 rule (never delete a file of 1 GiB or more) for the OPERATOR recordings of
# a strih box only. The E2E sweep (strih-recordings-retention.sh) keeps its 1 GiB protection, and nothing
# of this runs on a stream box. It runs ON the box, as the user that owns the recordings, never as root.
#
# Usage (as the operator; the keep count comes ONLY from /etc/camera-box/strih-recordings-keep.conf, which
# setup-strih writes from the box fact STRIH_RECORDINGS_KEEP):
#   strih-recordings-keep.sh             dry run: print the plan and what would stop a real run
#   strih-recordings-keep.sh --execute   delete the DELETE rows, oldest first, every check before each one
#   strih-recordings-keep.sh --status    key=value lines for verify-strih (read-only, one directory listing)
#
# An OPERATOR RECORDING is a regular file directly in OBS's record directory, named
# `YYYY-MM-DD HH-MM-SS.mkv|mp4|mov`, of at least 1 GiB. Everything else is IGNOREd: never deleted, never
# counted as a kept one. The order is the timestamp in the NAME. The whole run refuses (nothing deleted)
# when that order cannot be trusted: an impossible date, a name or mtime in the future, two recordings
# with the same start, an mtime before the start or more than a day after it, any unreadable value.
#
# Before EACH delete, from scratch: the box is up for 60 min; the plan is computed again from a new
# listing and the file is still the same one and still a DELETE row; nothing in the directory changed for
# 60 min; exactly one OBS runs and its websocket says it neither records nor streams; no process of ANY
# user has a file in the directory open (strih_recordings_guard.py, a kernel write lease). The delete
# itself happens while the lease on that file is held. "Cannot read it" always stops.
#
# Exit: 0 done (or nothing to delete), 1 refused or failed, 2 usage, 3 held: a normal state stopped it
# (recording, streaming, OBS off, an open or fresh file, just booted); the unit tries again later.
#
# There is no test mode and no environment variable here: the tests SOURCE this file and replace the
# probe functions (the "probes" section) in their own shell. `bash -p` ignores BASH_ENV and exported
# functions, PATH is pinned below, and the python helper runs with -I.

export LC_ALL=C PATH=/usr/sbin:/usr/bin:/sbin:/bin

SRK_CONF=/etc/camera-box/strih-recordings-keep.conf
SRK_GUARD="$(dirname "${BASH_SOURCE[0]}")/strih_recordings_guard.py"
# = RR_PRODUCTION_SIZE_FLOOR_BYTES of strih-recordings-retention.sh (1 GiB, issue 1276; a test pins them equal).
SRK_FLOOR_BYTES=1073741824
# THE RULE (ROZHODNUTE 29.11.2026). A service window is <weekday, 1 = Monday> [<from> <to>) as HHMMSS of
# the START time in the name: Sunday 07-14 h, Wednesday 15-21 h. A date is a SERVICE DAY when the
# recordings that started in that day's window total at least SRK_SERVICE_DAY_BYTES (10 GB, decimal).
SRK_SERVICE_WINDOWS=("7 070000 140000" "3 150000 210000")
SRK_SERVICE_DAY_BYTES=10000000000
# The rig's one zone (RIG_TIMEZONE of scripts/lib/rig-timezone.sh, a test pins them equal): OBS names the
# recordings in it. Used by its file path, so neither TZ nor TZDIR of the caller can move it.
SRK_ZONEFILE=/usr/share/zoneinfo/Europe/Bratislava
SRK_QUIET_S=3600            # nothing in the directory may have changed for this long
SRK_MIN_UPTIME_S=3600       # never soon after a boot (the timer catches up a missed night at boot)
SRK_MTIME_EARLY_S=60        # a recording's mtime may be this much before its start (a small clock step)
SRK_MTIME_LATE_S=86400      # ... and at most this much after it
# Digit sets are spelled out: a bracket range follows the locale.
SRK_NAME_RE='^([0123456789]{4}-[0123456789]{2}-[0123456789]{2}) ([0123456789]{2})-([0123456789]{2})-([0123456789]{2})\.(mkv|mp4|mov)$'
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
# hour of the autumn change date takes the SECOND pass; the skipped hour of the spring change is refused.
srk_name_time() {
  local out epoch weekday rest
  out="$(srk_date -d "$1 $2:$3:$4")" || return 1
  epoch="${out%% *}"; rest="${out#* }"; rest="${rest#* }"; weekday="${rest%% *}"
  [ "${rest#* }" = "$1 $2-$3-$4" ] || return 1
  printf '%s %s\n' "$epoch" "$weekday"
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
# (how many) and SRK_LARGEST_DAY (the bytes of ALL recordings of the largest one). DELETE = a recording
# whose DATE is before the cutoff; nothing of the cutoff date or later, and nothing without a cutoff.
# Pure: no file but the zone's, no clock. rc 1 and NO rows on anything odd. It is called as
# `srk_plan ... || ...`, where bash ignores `set -e`: every command that can fail is checked here
# (recordings-retention.md).
srk_plan() {
  local now="${1-}" keep="${2-}" rec kind id size mtime name day hms when sec frac epoch i j n row date
  local max_sec=-1 max_frac=0 floor_sec=-1 floor_frac=0   # -1: no earlier date yet
  local -a ops=() ignored=() kept=() gone=()
  local -A started=() total=()
  SRK_PLAN=(); SRK_CUTOFF=""; SRK_SERVICE_DAYS=0; SRK_LARGEST_DAY=0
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
    when="$(srk_name_time "$date" "${hms:0:2}" "${hms:2:2}" "${hms:4:2}")" \
      || { srk_err "'${name}' is not a real calendar time in the rig's time zone"; return 1; }
    epoch="${when% *}"; day="${when#* }"
    sec="${mtime%.*}"
    if [ "$((10#$epoch))" -gt "$((10#$now))" ] || [ "$((10#$sec))" -gt "$((10#$now))" ]; then
      srk_err "'${name}' is in the future (its name or its mtime): the clock or the name is wrong"; return 1
    fi
    if [ "$((10#$sec + SRK_MTIME_EARLY_S))" -lt "$((10#$epoch))" ] \
      || [ "$((10#$sec))" -gt "$((10#$epoch + SRK_MTIME_LATE_S))" ]; then
      srk_err "the mtime of '${name}' does not match its name: was it copied, renamed or edited?"; return 1
    fi
    total["$date"]=$((${total["$date"]:-0} + 10#$size))
    if srk_in_service_window "$day" "$hms"; then
      started["$date"]=$((${started["$date"]:-0} + 10#$size))
    fi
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
  for ((i = 1; i < n; i++)); do
    if [ "${ops[i]:0:19}" = "${ops[i - 1]:0:19}" ]; then
      srk_err "two recordings with the same start, ${ops[i]:0:19} (a remux?): both would count towards that day. Move the copy to another directory"
      return 1
    fi
  done
  # Oldest first: every mtime must be later than every mtime of every EARLIER date. Inside one date the
  # order decides nothing (a date always shares one fate), so it isn't compared.
  date=""
  for ((i = n - 1; i >= 0; i--)); do
    if [ "${ops[i]:0:10}" != "$date" ]; then
      # a new date: what was the highest mtime so far is the floor for all of its recordings
      date="${ops[i]:0:10}"; floor_sec="$max_sec"; floor_frac="$max_frac"
    fi
    row="${ops[i]#*|}"; row="${row#* }"; row="${row#* }"; mtime="${row%% *}"
    sec="$((10#${mtime%.*}))"; frac="$((10#${mtime#*.}))"
    if [ "$sec" -lt "$floor_sec" ] || { [ "$sec" -eq "$floor_sec" ] && [ "$frac" -le "$floor_frac" ]; }; then
      srk_err "the names and the mtimes give a different order for '${ops[i]#*|* * * }' and an earlier date: was the clock or a file changed?"
      return 1
    fi
    if [ "$sec" -gt "$max_sec" ] || { [ "$sec" -eq "$max_sec" ] && [ "$frac" -gt "$max_frac" ]; }; then
      max_sec="$sec"; max_frac="$frac"
    fi
  done
  # The service days, newest first, and the cutoff.
  date=""
  for ((i = 0; i < n; i++)); do
    [ "${ops[i]:0:10}" != "$date" ] || continue
    date="${ops[i]:0:10}"
    [ "${started["$date"]:-0}" -ge "$SRK_SERVICE_DAY_BYTES" ] || continue
    SRK_SERVICE_DAYS=$((SRK_SERVICE_DAYS + 1))
    if [ "$SRK_SERVICE_DAYS" -eq "$keep" ]; then SRK_CUTOFF="$date"; fi
    if [ "${total["$date"]}" -gt "$SRK_LARGEST_DAY" ]; then SRK_LARGEST_DAY="${total["$date"]}"; fi
  done
  for ((i = 0; i < n; i++)); do
    row="${ops[i]#*|}"
    if [ "${#SRK_CUTOFF}" -eq 10 ] && [ "$SRK_SERVICE_DAYS" -ge "$keep" ] && [[ "${ops[i]:0:10}" < "$SRK_CUTOFF" ]]; then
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
srk_uptime_s() { local up; read -r up _ < /proc/uptime || return 1; printf '%s\n' "${up%%.*}"; }
srk_fs_type() { stat -f -c %T -- "$1"; }
srk_free_bytes() {
  local out
  out="$(stat -f -c '%a %S' -- "$1")" || return 1
  [[ "$out" =~ ^([0123456789]{1,15})\ ([0123456789]{1,7})$ ]] || return 1
  printf '%s\n' "$((10#${BASH_REMATCH[1]} * 10#${BASH_REMATCH[2]}))"
}
# The number of OBS processes, of any user (pgrep: 1 = none, above 1 = it failed).
srk_obs_count() {
  local n rc=0
  n="$(pgrep -c -x obs)" || rc=$?
  [ "$rc" -le 1 ] || return 1
  printf '%s\n' "$n"
}
srk_guard() { timeout -k 5 60 /usr/bin/python3 -I "$SRK_GUARD" "$@"; }
srk_obs_ws() { srk_guard obs-state; }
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

# srk_scan -> SRK_RECS: one NUL-safe record per entry of SRK_DIR, never recursive; a failed listing is rc 1
# (`wait` reads find's own status, which a process substitution otherwise loses).
srk_scan() {
  SRK_RECS=()
  mapfile -d '' -t SRK_RECS < <(find "${SRK_DIR}/" -mindepth 1 -maxdepth 1 -printf '%y %D:%i %s %T@ %f\0') \
    || { srk_err "cannot list ${SRK_DIR}"; return 1; }
  wait "$!" || { SRK_RECS=(); srk_err "cannot list ${SRK_DIR}"; return 1; }
}

# srk_refresh -> SRK_NOW, SRK_RECS and SRK_PLAN, all read again.
srk_refresh() {
  SRK_PLAN=()
  SRK_NOW="$(srk_now)" || { srk_err "cannot read the clock"; return 1; }
  srk_scan || return 1
  srk_plan "$SRK_NOW" "$SRK_KEEP" ${SRK_RECS[@]+"${SRK_RECS[@]}"} || return 1
}

# The gates: rc 0 = go on, 3 = held by a normal state, 1 = not proven; SRK_WHY says why.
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

srk_gate_obs() {
  local n state
  if ! n="$(srk_obs_count)" || ! [[ "$n" =~ ^[0123456789]{1,6}$ ]]; then
    SRK_WHY="the number of OBS processes cannot be read"; return 1
  fi
  case "$n" in
    0) SRK_WHY="OBS is not running, so nothing can say that it is idle"; return 3 ;;
    1) ;;
    *) SRK_WHY="${n} OBS processes run, and only one can answer"; return 1 ;;
  esac
  state="$(srk_obs_ws)" || state="not proven"
  case "$state" in
    idle) ;;
    recording | streaming) SRK_WHY="OBS is ${state}"; return 3 ;;
    *) SRK_WHY="the OBS state cannot be read"; return 1 ;;
  esac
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

# Every gate in order. The open-file check is last, so it is the closest to the delete.
srk_gates() {
  local gate rc
  SRK_WHY=""
  for gate in srk_gate_uptime srk_gate_quiet srk_gate_obs srk_gate_open; do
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
  local row others=0
  echo "strih-recordings-keep: ${SRK_DIR}, keep the newest ${SRK_KEEP} operator recordings"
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

srk_dry_run() {
  local rc=0
  srk_read_keep && srk_find_dir && srk_refresh && srk_print_plan all || return 1
  srk_first_delete
  if [ -z "$SRK_ROW" ]; then echo "DRY RUN: nothing to delete."; return 0; fi
  srk_gates || rc=$?
  if [ "$rc" = 0 ]; then echo "Checks: a real run would start now."; else echo "Checks: a real run would stop: ${SRK_WHY}"; fi
  echo "DRY RUN: nothing deleted. --execute deletes the DELETE rows above."
}

srk_execute() {
  local rc row
  local -A planned=()
  srk_read_keep || return 1
  rc=0; srk_gate_uptime || rc=$?
  [ "$rc" = 0 ] || { srk_stop "$rc" || return $?; }
  srk_find_dir || return 1
  exec 9<"$SRK_DIR" || { srk_err "cannot open ${SRK_DIR} for the lock"; return 1; }
  rc=0; flock -n -E 75 9 || rc=$?
  case "$rc" in
    0) ;;
    75) SRK_WHY="another run holds the lock on ${SRK_DIR}"; srk_stop 3 || return $? ;;
    *) srk_err "cannot lock ${SRK_DIR}"; return 1 ;;
  esac
  srk_refresh && srk_print_plan || return 1
  for row in ${SRK_PLAN[@]+"${SRK_PLAN[@]}"}; do
    case "$row" in DELETE\ *) srk_fields "$row"; planned["$R_NAME"]="${R_ID} ${R_SIZE} ${R_MTIME}" ;; esac
  done
  if [ "${#planned[@]}" = 0 ]; then echo "nothing to delete"; return 0; fi
  # One file per turn, everything read again in each turn. A turn deletes a file only when the FIRST plan
  # (printed above) already named exactly that file, so a run never goes past what its log shows.
  while :; do
    srk_refresh || return 1
    srk_first_delete
    [ -n "$SRK_ROW" ] || break
    srk_fields "$SRK_ROW"
    if [ "${planned["$R_NAME"]-}" != "${R_ID} ${R_SIZE} ${R_MTIME}" ]; then
      SRK_WHY="'${R_NAME}' is not the planned file"; srk_stop 1 || return $?
    fi
    rc=0; srk_gates || rc=$?
    [ "$rc" = 0 ] || { srk_stop "$rc" || return $?; }
    rc=0; srk_delete "$SRK_DIR" "$R_NAME" "$R_ID" "$R_SIZE" "$R_MTIME" || rc=$?
    case "$rc" in
      0) ;;
      3) SRK_WHY="'${R_NAME}' is in use"; srk_stop 3 || return $? ;;
      *) SRK_WHY="'${R_NAME}' could not be deleted safely"; srk_stop 1 || return $? ;;
    esac
    if [ -e "${SRK_DIR}/${R_NAME}" ] || [ -L "${SRK_DIR}/${R_NAME}" ]; then
      SRK_WHY="'${R_NAME}' is still there after its delete"; srk_stop 1 || return $?
    fi
    echo "  deleted ${R_SIZE} bytes  ${R_NAME}"
    unset "planned[$R_NAME]"
  done
  echo "done: the newest ${SRK_KEEP} operator recordings are kept"
}

srk_status() {
  local rec free largest=0 count=0 deletes=0 plan=ok row
  srk_read_keep && srk_find_dir || return 1
  free="$(srk_free_bytes "$SRK_DIR")" || { srk_err "the free space of ${SRK_DIR} cannot be read"; return 1; }
  [[ "$free" =~ ^[0123456789]{1,18}$ ]] || { srk_err "the free space of ${SRK_DIR} reads '${free}'"; return 1; }
  if ! srk_refresh; then
    plan=refused
    srk_scan || return 1
  fi
  for rec in ${SRK_RECS[@]+"${SRK_RECS[@]}"}; do
    [[ "$rec" =~ $SRK_REC_RE ]] || { srk_err "unreadable directory entry"; return 1; }
    if [ "${BASH_REMATCH[1]}" != f ] || [ "${BASH_REMATCH[3]}" -lt "$SRK_FLOOR_BYTES" ]; then continue; fi
    row="${BASH_REMATCH[3]}"
    [[ "${BASH_REMATCH[5]}" =~ $SRK_NAME_RE ]] || continue
    count=$((count + 1))
    if [ "$row" -gt "$largest" ]; then largest="$row"; fi
  done
  for row in ${SRK_PLAN[@]+"${SRK_PLAN[@]}"}; do
    case "$row" in DELETE\ *) deletes=$((deletes + 1)) ;; esac
  done
  printf 'dir=%s\nkeep=%s\nrecordings=%s\nlargest=%s\nplan=%s\ndelete=%s\nfree=%s\n' \
    "$SRK_DIR" "$SRK_KEEP" "$count" "$largest" "$plan" "$deletes" "$free"
}

srk_main() {
  local rc=0
  if [ "$#" -gt 1 ]; then echo "usage: strih-recordings-keep.sh [--execute | --status | --help]" >&2; return 2; fi
  case "${1-dry-run}" in
    dry-run) [ "$#" = 0 ] || { echo "unknown argument: $1" >&2; return 2; }; srk_dry_run || rc=$? ;;
    --execute) srk_execute || rc=$? ;;
    --status) srk_status || rc=$? ;;
    -h | --help) awk 'NR <= 4 { next } /^$/ { exit } /^#/ { sub(/^# ?/, ""); print }' "${BASH_SOURCE[0]}" ;;
    *) echo "unknown argument: $1 (--execute, --status, --help, or none for a dry run)" >&2; return 2 ;;
  esac
  return "$rc"
}

# --- source guard ----------------------------------------------------------------------------------
if [ "${BASH_SOURCE[0]}" != "$0" ]; then return 0; fi
srk_main "$@"
