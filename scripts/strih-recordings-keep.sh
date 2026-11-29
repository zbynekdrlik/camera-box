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
unset TZ   # a recording is named in the box's own local time

SRK_CONF=/etc/camera-box/strih-recordings-keep.conf
SRK_GUARD="$(dirname "${BASH_SOURCE[0]}")/strih_recordings_guard.py"
# = RR_PRODUCTION_SIZE_FLOOR_BYTES of strih-recordings-retention.sh (1 GiB, issue 1276; a test pins them equal).
SRK_FLOOR_BYTES=1073741824
SRK_QUIET_S=3600            # nothing in the directory may have changed for this long
SRK_MIN_UPTIME_S=3600       # never soon after a boot (the timer catches up a missed night at boot)
SRK_MTIME_EARLY_S=60        # a recording's mtime may be this much before its start (a small clock step)
SRK_MTIME_LATE_S=86400      # ... and at most this much after it
# Digit sets are spelled out: a bracket range follows the locale.
SRK_NAME_RE='^([0123456789]{4}-[0123456789]{2}-[0123456789]{2}) ([0123456789]{2})-([0123456789]{2})-([0123456789]{2})\.(mkv|mp4|mov)$'
# One listing record: <type> <dev>:<inode> <size> <mtime, 10 decimals> <name, any byte but NUL>.
SRK_REC_RE='^([bcdflpsDU?]) ([0123456789]{1,20}:[0123456789]{1,20}) ([0123456789]{1,18}) ([0123456789]{1,12}\.[0123456789]{10}) (.+)$'

srk_err() { echo "ERROR: $*" >&2; }

# srk_keep_ok N -> 0 iff N is a decimal 2..99 with no leading zero.
srk_keep_ok() { [[ "${1-}" =~ ^([23456789]|[123456789][0123456789])$ ]]; }

# srk_name_epoch DATE HH MM SS -> that LOCAL time as an epoch, or rc 1 when it is not a real calendar
# time (the conversion is read back, so nothing is ever normalised silently).
srk_name_epoch() {
  local out
  out="$(date -d "$1 $2:$3:$4" '+%s %Y-%m-%d %H-%M-%S' 2>/dev/null)" || return 1
  [ "${out#* }" = "$1 $2-$3-$4" ] || return 1
  [[ "${out%% *}" =~ ^[0123456789]{1,12}$ ]] || return 1
  printf '%s\n' "${out%% *}"
}

# srk_plan NOW KEEP RECORD... -> the decision, as rows in SRK_PLAN: `KEEP|DELETE|IGNORE <dev:inode> <size>
# <mtime> <name>` (the IGNOREs in listing order, then the KEEPs newest first, then the DELETEs oldest
# first). Pure: no file, no clock. rc 1 and NO rows on anything odd. It is called as `srk_plan ... || ...`,
# where bash ignores `set -e`: every command that can fail is checked here (recordings-retention.md).
srk_plan() {
  local now="${1-}" keep="${2-}" rec kind id size mtime name sec epoch i j n row
  local -a ops=() ignored=() kept=() gone=()
  SRK_PLAN=()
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
    epoch="$(srk_name_epoch "${BASH_REMATCH[1]}" "${BASH_REMATCH[2]}" "${BASH_REMATCH[3]}" "${BASH_REMATCH[4]}")" \
      || { srk_err "'${name}' is not a real calendar time"; return 1; }
    sec="${mtime%.*}"
    if [ "$((10#$epoch))" -gt "$((10#$now))" ] || [ "$((10#$sec))" -gt "$((10#$now))" ]; then
      srk_err "'${name}' is in the future (its name or its mtime): the clock or the name is wrong"; return 1
    fi
    if [ "$((10#$sec + SRK_MTIME_EARLY_S))" -lt "$((10#$epoch))" ] \
      || [ "$((10#$sec))" -gt "$((10#$epoch + SRK_MTIME_LATE_S))" ]; then
      srk_err "the mtime of '${name}' does not match its name: was it copied, renamed or edited?"; return 1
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
  for ((i = 0; i < n; i++)); do
    if ((i > 0)) && [ "${ops[i]:0:19}" = "${ops[i - 1]:0:19}" ]; then
      srk_err "two recordings with the same start, ${ops[i]:0:19}: which one is newer is unknown"; return 1
    fi
    row="${ops[i]#*|}"
    if [ "$i" -ge "$keep" ] && [ "$n" -gt "$keep" ]; then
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

# --- source guard ----------------------------------------------------------------------------------
if [ "${BASH_SOURCE[0]}" != "$0" ]; then return 0; fi
exit 2
