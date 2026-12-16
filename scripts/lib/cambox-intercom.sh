# shellcheck shell=bash
#
# scripts/lib/cambox-intercom.sh -- issue 1566: which program is a cambox's intercom.
#
# SOURCE-ONLY (no shebang, no strict mode of its own: it runs in the caller's shell). Every camera
# declares ONE mode in scripts/camera-set.sh (CAMERA_INTERCOM_MODES), and nothing here has a default:
#   in-program  camera-box runs its own intercom (every camera today); no mode drop-in exists
#   service     intercom-cambox.service (the intercom project's program) runs it, camera-box has it off
#   off         nothing runs it, camera-box has it off
# A missing, unknown or duplicate entry refuses setup and FAILs verify-device (bc).
#
# The mode drop-in is camera-box.service.d/intercom-mode.conf, for `service` and `off`. Three drop-ins
# can touch camera-box's intercom and systemd merges them by FILE NAME, the last assignment winning:
#   intercom-mode.conf                  this one, CAMERA_BOX_INTERCOM=off (the declared mode)
#   zz-intercom-target.conf (/run)      CAMERA_BOX_INTERCOM_TARGET, another variable
#   zz-rig-direct-intercom-off.conf     CAMERA_BOX_INTERCOM=off, the SNV rig's TEST direct feed (issue 1482)
# Both assignments of CAMERA_BOX_INTERCOM can only say `off`, so they never fight, and EVENT removing the
# rig's file leaves exactly the declared mode. bkshading has no camera-box drop-in.
#
# WHO HOLDS WHAT is read from the kernel and never guessed (the `_cic_*` readers, which are also
# emitted into the on-box programs with `declare -f`):
#   the card  every /proc/asound/cardN/pcm*/sub*/status of the card whose id is HID. `owner_pid` is the
#             TASK that opened the PCM, often a thread, so it is mapped through Tgid in
#             /proc/<owner_pid>/status and compared with a unit's MainPID, never by a process name.
#             FREE only when every playback AND capture substream reads `closed`.
#   UDP 6980  `ss -uanp`; its header must be there, so an ss that failed never reads as "free".
# Anything that cannot be read, or reads in an unknown format, is `unread`: a failure, never "free".
#
# The switch itself is scripts/lib/cambox-intercom-switch.sh, the pin cambox-intercom-release.sh.
# The names below are fixed in the intercom design but not yet confirmed against a build: stage 2
# checks each one against the pinned release. They are declared ONLY here.
# Tests: tests/python/test_cambox_intercom_1566.py and its siblings.

if ! declare -F cambox_state_write >/dev/null; then
  # shellcheck source=scripts/lib/cambox-state.sh
  . "${BASH_SOURCE[0]%/*}/cambox-state.sh"
fi

# shellcheck disable=SC2034  # several are read only by the switch program and through ${!v} below
{
CAMBOX_INTERCOM_UNIT="intercom-cambox.service"
CAMBOX_INTERCOM_BIN="/usr/local/bin/intercom-cambox"
CAMBOX_INTERCOM_CONFIG="/etc/intercom-cambox/config.toml"
CAMBOX_INTERCOM_CHECK_FLAG="--check-config"
CAMBOX_INTERCOM_CAMERA_UNIT="camera-box.service"
CAMBOX_INTERCOM_CARD="HID"
CAMBOX_INTERCOM_PORT="6980"
CAMBOX_INTERCOM_VAR="CAMERA_BOX_INTERCOM"
CAMBOX_INTERCOM_DROPIN="/etc/systemd/system/camera-box.service.d/intercom-mode.conf"
CAMBOX_INTERCOM_UNIT_FILE="/etc/systemd/system/intercom-cambox.service"
# The service's own condition: it never starts while the rig's direct feed holds the card (below).
CAMBOX_INTERCOM_CONDITION="/etc/systemd/system/intercom-cambox.service.d/camera-box-rig-direct.conf"
CAMBOX_INTERCOM_RIG_NAME="zz-rig-direct-intercom-off.conf"
CAMBOX_INTERCOM_SAVED="/usr/local/lib/intercom-cambox/previous"
# Stage 2 (the v1.9.43 release, unchanged in v1.9.44): the config camera-box renders for the service. The hub is the SAME
# name the in-program intercom sends to (setup-device STEP 6 `target`), re-resolved by the service
# every 10 s, so a camera follows the strih behind strih.lan (issue 1431). The status page is on the
# camera's LAN address, where dcontroller reads it (intercom issue 69); on/off is taken only from the box
# itself (its mediabox-status relays it). The service retries the bind every 10 s. 8793 is no other port of this repo (8790 the hub, 8791 the tray).
CAMBOX_INTERCOM_HUB="strih.lan"
CAMBOX_INTERCOM_STATUS_PORT="8793"
# What the released unit must say about priority (graded on the LOADED unit, drop-ins included).
CAMBOX_INTERCOM_NICE="10"
# The ONE real-time allowance (7.12.2026, intercom v1.9.46, intercom#55): the service's `audio` thread
# may ask SCHED_FIFO 1..CAMBOX_INTERCOM_RTPRIO_MAX for itself (at nice 10 under SCHED_OTHER the held
# sidetone lead underran the headset). Since v1.9.60 its receiver `vban-rx` does too: it holds the lock the
# audio thread waits for. One thread of each name, no other. Below every camera-box real-time thread (capture/emit 90, the
# painter 40) and on the housekeeping cpus, never the isolated capture core. The switch accepts only
# `LimitRTPRIO=` 0..MAX in the staged unit; verify (bc) grades the loaded LimitRTPRIO <= MAX and every
# thread of the running service. Cited by .claude/rules/cambox-intercom-service.md.
CAMBOX_INTERCOM_RTPRIO_MAX="10"
CAMBOX_INTERCOM_RT_THREADS="audio vban-rx"
# The one test seam: a directory every on-box path (/etc, /run, /usr, /proc) is read under.
CAMBOX_INTERCOM_FS="${CAMBOX_INTERCOM_FS:-}"
}

# --- the declared mode -------------------------------------------------------------------------

# cambox_intercom_mode_ok VALUE -> 0 iff VALUE is one of the three modes.
cambox_intercom_mode_ok() {
  case "${1-}" in in-program | service | off) return 0 ;; *) return 1 ;; esac
}

# cambox_intercom_mode_from TABLE KNOWN CAMERA -> CAMERA's mode. Pure. TABLE = `<camera> <mode>` lines,
# KNOWN = every camera that exists. The WHOLE table must be right: one entry for each known camera,
# no unknown camera, no duplicate, only the three modes. rc 1 + the reason on stderr otherwise.
cambox_intercom_mode_from() {
  local table="${1-}" known="${2-}" want="${3-}" line cam mode extra seen=" " found="" bad=""
  while IFS= read -r line; do
    cam="" mode="" extra=""
    read -r cam mode extra <<<"$line" || true
    [ -n "$cam" ] || continue
    case " $known " in *" $cam "*) ;; *) bad="names '${cam}', which is no known camera"; break ;; esac
    case "$seen" in *" $cam "*) bad="has a duplicate entry for ${cam}"; break ;; esac
    if [ -n "$extra" ] || ! cambox_intercom_mode_ok "$mode"; then
      bad="gives ${cam} '${mode}${extra:+ $extra}', which is none of: in-program service off"
      break
    fi
    seen="${seen}${cam} "
    if [ "$cam" = "$want" ]; then found="$mode"; fi
  done <<<"$table"
  if [ -z "$bad" ]; then
    for cam in $known; do
      case "$seen" in *" $cam "*) ;; *) bad="has no entry for ${cam}"; break ;; esac
    done
  fi
  if [ -z "$bad" ] && [ -z "$found" ]; then bad="has no entry for '${want}'"; fi
  if [ -n "$bad" ]; then
    echo "cambox-intercom: CAMERA_INTERCOM_MODES in scripts/camera-set.sh ${bad} (issue 1566; there is no default)" >&2
    return 1
  fi
  printf '%s\n' "$found"
}

# _cambox_intercom_known -> every camera camera_resolve knows, on one line, from scripts/camera-set.sh
# in a subshell. `table` as the argument prints CAMERA_INTERCOM_MODES instead. The caller's environment
# can change neither.
_cambox_intercom_known() {
  (
    unset CAMERA_INTERCOM_MODES CAMERA_MEASURE_EXCLUDE
    # shellcheck disable=SC2034  # read by camera-set.sh: a given set prints no NOTE
    CAMERA_ACTIVE_SET=cam2
    # shellcheck source=scripts/camera-set.sh
    . "${BASH_SOURCE[0]%/*}/../camera-set.sh" || exit 1
    if [ "${1-}" = table ]; then printf '%s\n' "${CAMERA_INTERCOM_MODES-}"; exit 0; fi
    n=1 out=""
    while [ "$n" -le 99 ] && camera_resolve "cam$n" 2>/dev/null; do
      out="${out:+$out }cam$n"
      n=$((n + 1))
    done
    printf '%s\n' "$out"
  )
}

# cambox_intercom_mode CAMERA -> the declared mode; rc 1 + the reason on stderr. Never a default.
cambox_intercom_mode() {
  local known table
  known="$(_cambox_intercom_known)" && table="$(_cambox_intercom_known table)" \
    || { echo "cambox-intercom: scripts/camera-set.sh could not be read (issue 1566)" >&2; return 1; }
  cambox_intercom_mode_from "$table" "$known" "${1-}"
}

# cambox_intercom_mode_available MODE -> 0 when this checkout can apply MODE. Since stage 2 every mode
# can; `service` still needs its pinned package, which cambox_intercom_build_for / _stage refuse
# without (cambox-intercom-release.sh). Every caller asks this BEFORE it writes anything.
cambox_intercom_mode_available() {
  case "${1-}" in
    in-program | off | service) return 0 ;;
    *)
      echo "cambox-intercom: '${1-}' is no intercom mode (in-program, service or off, issue 1566)" >&2
      return 1
      ;;
  esac
}

# --- the drop-ins -------------------------------------------------------------------------------

# cambox_intercom_dropin_content MODE -> the camera-box drop-in text (a writer adds one newline) for
# `service` and `off`. rc 1 and nothing printed for `in-program` (the file must not exist) or anything else.
cambox_intercom_dropin_content() {
  case "${1-}" in service | off) ;; *) return 1 ;; esac
  printf '%s\n%s\n%s' \
    "# issue 1566: another program, or none, is this camera's intercom (scripts/lib/cambox-intercom.sh)." \
    "[Service]" "Environment=${CAMBOX_INTERCOM_VAR}=off"
}

# cambox_intercom_condition_content -> the service's drop-in text: it must not start (at boot or by
# Restart=) while the rig's direct feed has its persistent drop-in. That file belongs to rig-mode TEST,
# so the stop stays temporary and the declared mode (the enabled unit) is never changed by it.
# Issue 1602: it also gives the service the persistent place of its on/off (scripts/lib/cambox-state.sh).
cambox_intercom_condition_content() {
  printf '%s\n' \
    "# issue 1566: the rig's direct feed (issue 1482) has the headset card; EVENT removes this file's target." \
    "# issue 1602: the service's on/off is kept on the camera's persistent partition." \
    "[Unit]" "ConditionPathExists=!${CAMBOX_INTERCOM_DROPIN%/*}/${CAMBOX_INTERCOM_RIG_NAME}" \
    "Wants=${CAMBOX_STATE_UNIT}" "After=${CAMBOX_STATE_UNIT}" "[Service]"
  printf '%s' "StateDirectory=${CAMBOX_INTERCOM_UNIT%.service}"
}

# _cambox_intercom_lan_ip CAMERA -> its LAN address (camera_resolve), in a subshell; rc 1 without one.
_cambox_intercom_lan_ip() {
  (
    # shellcheck disable=SC2034  # read by camera-set.sh: a given set prints no NOTE
    CAMERA_ACTIVE_SET="$1"
    # shellcheck source=scripts/camera-set.sh
    . "${BASH_SOURCE[0]%/*}/../camera-set.sh" || exit 1
    CAMERA_IP=""
    camera_resolve "$1" 2>/dev/null || exit 1
    [[ "$CAMERA_IP" =~ ^[0123456789]+(\.[0123456789]+){3}$ ]] || exit 1
    printf '%s\n' "$CAMERA_IP"
  )
}

# cambox_intercom_config_content CAMERA -> the service's config (a writer adds one newline). Pure. The
# keys are those of the release's intercom-cambox.example.toml; card and button are written although
# they are the defaults, so the file says which card and button it takes. The gains are left to the
# service's defaults, which are the in-program defaults (sidetone 100, mic 12, headphone 15).
cambox_intercom_config_content() {
  [[ "${1-}" =~ ^cam[123456789][0123456789]?$ ]] || { echo "cambox-intercom: bad camera '${1-}' (issue 1566)" >&2; return 1; }
  local ip
  ip="$(_cambox_intercom_lan_ip "$1")" || { echo "cambox-intercom: no LAN address for $1 in scripts/camera-set.sh (issue 1566)" >&2; return 1; }
  printf '%s\n' \
    "# issue 1566: written by camera-box (scripts/lib/cambox-intercom.sh); intercom-cambox belongs to the intercom project." \
    "stream_name = \"$1\"" \
    "hub = \"${CAMBOX_INTERCOM_HUB}\"" \
    "status_bind = \"${ip}:${CAMBOX_INTERCOM_STATUS_PORT}\"" \
    "card = \"${CAMBOX_INTERCOM_CARD}\"" \
    "state_file = \"/var/lib/${CAMBOX_INTERCOM_UNIT%.service}/state.json\""
  printf '%s' "button = true"
}

# cambox_intercom_text_sha TEXT -> the sha256 of TEXT plus one newline (what a writer leaves on disk).
cambox_intercom_text_sha() {
  local s
  s="$(printf '%s\n' "${1-}" | sha256sum)"
  printf '%s\n' "${s%% *}"
}

# cambox_intercom_dropin_sha MODE -> the sha the mode drop-in must have, or __ABSENT__ for in-program.
cambox_intercom_dropin_sha() {
  local c
  cambox_intercom_mode_ok "${1-}" || return 1
  c="$(cambox_intercom_dropin_content "$1")" || { printf '__ABSENT__\n'; return 0; }
  cambox_intercom_text_sha "$c"
}

# --- the on-box readers (run here by the tests, emitted into every on-box program) ----------------
# They return their answers in `_cic_*` variables and work with or without `set -e`.

_cic_num() { case "${1-}" in "" | *[!0123456789]*) return 1 ;; *) return 0 ;; esac; }

# _cic_unit_read UNIT -> _cic_load _cic_active _cic_sub _cic_file _cic_pid; rc 1 = unreadable.
_cic_unit_read() {
  local out line
  _cic_load="" _cic_active="" _cic_sub="" _cic_file="" _cic_pid=""
  out="$(timeout 10 systemctl show -p LoadState -p ActiveState -p SubState -p UnitFileState -p MainPID "$1" 2>/dev/null)" || return 1
  while IFS= read -r line; do
    case "$line" in
      LoadState=*) _cic_load="${line#*=}" ;;
      ActiveState=*) _cic_active="${line#*=}" ;;
      SubState=*) _cic_sub="${line#*=}" ;;
      UnitFileState=*) _cic_file="${line#*=}" ;;
      MainPID=*) _cic_pid="${line#*=}" ;;
    esac
  done <<<"$out"
  [ -n "$_cic_load" ] && [ -n "$_cic_active" ] && [ -n "$_cic_sub" ] && _cic_num "$_cic_pid"
}

# _cic_is_down -> after _cic_unit_read: 0 iff that unit is stopped and has no main process. Any other
# state (activating, auto-restart, deactivating) can take the card again at any moment.
_cic_is_down() {
  case "$_cic_active" in inactive | failed) [ "$_cic_pid" = 0 ] ;; *) return 1 ;; esac
}

# _cic_start PID -> the process start time (/proc/PID/stat field 22): with the PID it names ONE process.
_cic_start() {
  local s f
  s="$(cat "$CAMBOX_INTERCOM_FS/proc/$1/stat" 2>/dev/null)" || return 1
  read -r -a f <<<"${s##*) }" || return 1
  _cic_num "${f[19]:-}" || return 1
  printf '%s\n' "${f[19]}"
}

# _cic_gone PID START -> 0 iff that process has gone. PID 0 = there was none. An unreadable /proc, or a
# process that is there but cannot be identified, is not "gone".
_cic_gone() {
  local now
  [ -r "$CAMBOX_INTERCOM_FS/proc/uptime" ] || return 1
  [ "$1" != 0 ] || return 0
  [ -d "$CAMBOX_INTERCOM_FS/proc/$1" ] || return 0
  now="$(_cic_start "$1")" || return 1
  [ "$now" != "$2" ]
}

# _cic_tgid TASK -> the process a task (a thread or the process itself) belongs to; rc 1 = unreadable.
_cic_tgid() {
  awk '$1 == "Tgid:" { n++; v = $2 } END { if (n == 1 && v ~ /^[1-9][0-9]*$/) print v; else exit 1 }' \
    "$CAMBOX_INTERCOM_FS/proc/$1/status" 2>/dev/null
}

# _cic_add LIST ITEM -> LIST with ITEM once.
_cic_add() { case " $1 " in *" $2 "*) printf '%s' "$1" ;; *) printf '%s' "${1:+$1 }$2" ;; esac; }

# _cic_card_read -> _cic_card free|held|unread, _cic_card_pids (processes), _cic_card_open (which of
# `p` playback / `c` capture is open), _cic_card_why. Always rc 0.
_cic_card_read() {
  local d id card="" n=0 dir sub s owner proc subs have=""
  _cic_card=unread _cic_card_pids="" _cic_card_open="" _cic_card_why=""
  for d in "$CAMBOX_INTERCOM_FS"/proc/asound/card[0123456789]*; do
    [ -e "$d" ] || continue
    id="$(cat "$d/id" 2>/dev/null)" || { _cic_card_why="$d/id is unreadable"; return 0; }
    if [ "$id" = "$CAMBOX_INTERCOM_CARD" ]; then card="$d" n=$((n + 1)); fi
  done
  [ "$n" = 1 ] || { _cic_card_why="$n sound cards have the id $CAMBOX_INTERCOM_CARD, not one"; return 0; }
  for d in "$card"/pcm*; do
    case "${d##*/}" in
      pcm*[0123456789]p) dir=p ;;
      pcm*[0123456789]c) dir=c ;;
      *) _cic_card_why="$d is no playback or capture stream"; return 0 ;;
    esac
    subs=0
    for sub in "$d"/sub*; do
      [ -e "$sub" ] || continue
      subs=$((subs + 1))
      s="$(cat "$sub/status" 2>/dev/null)" || { _cic_card_why="$sub/status is unreadable"; return 0; }
      [ "$s" != closed ] || continue
      case "$s" in "state: "*) ;; *) _cic_card_why="$sub/status has an unknown format"; return 0 ;; esac
      owner="$(awk '/^owner_pid[ \t]*:/ { n++; v = $NF } END { if (n == 1 && v ~ /^[1-9][0-9]*$/) print v; else exit 1 }' <<<"$s")" \
        || { _cic_card_why="$sub/status names no owner_pid"; return 0; }
      proc="$(_cic_tgid "$owner")" || { _cic_card_why="the process of task $owner (the owner of $sub) is unreadable"; return 0; }
      _cic_card_pids="$(_cic_add "$_cic_card_pids" "$proc")"
      _cic_card_open="$(_cic_add "$_cic_card_open" "$dir")"
    done
    [ "$subs" -gt 0 ] || { _cic_card_why="$d has no substream"; return 0; }
    have="$(_cic_add "$have" "$dir")"
  done
  case "$have" in "c p" | "p c") ;; *) _cic_card_why="the card does not show a playback and a capture stream"; return 0 ;; esac
  if [ -n "$_cic_card_pids" ]; then _cic_card=held; else _cic_card=free; fi
}

# _cic_port_rows OUTPUT PORT -> for one `ss -anp` output: _cic_rows (how many sockets), _cic_rows_pids;
# rc 1 + _cic_rows_why when the header is missing, a row is for another port, or a row names no process.
_cic_port_rows() {
  local line first=1 addr rest hit
  _cic_rows=0 _cic_rows_pids="" _cic_rows_why=""
  while IFS= read -r line; do
    if [ "$first" = 1 ]; then
      first=0
      case "$line" in State*Recv-Q*Send-Q*Local*) continue ;; *) _cic_rows_why="ss printed no header"; return 1 ;; esac
    fi
    [ -n "$line" ] || continue
    read -r _ _ _ addr _ <<<"$line" || true
    [ "${addr##*:}" = "$2" ] || { _cic_rows_why="ss printed an unexpected row: $line"; return 1; }
    _cic_rows=$((_cic_rows + 1))
    rest="$line" hit=0
    while [[ "$rest" =~ pid=([0123456789]+) ]]; do
      hit=1
      _cic_rows_pids="$(_cic_add "$_cic_rows_pids" "${BASH_REMATCH[1]}")"
      rest="${rest#*"${BASH_REMATCH[0]}"}"
    done
    [ "$hit" = 1 ] || { _cic_rows_why="ss names no process for: $line"; return 1; }
  done <<<"$1"
}

# _cic_port_read -> _cic_port free|held|unread, _cic_port_pids, _cic_port_why (UDP). Always rc 0.
_cic_port_read() {
  local out
  _cic_port=unread _cic_port_pids="" _cic_port_why=""
  out="$(timeout 10 ss -uanp "sport = :$CAMBOX_INTERCOM_PORT" 2>/dev/null)" || { _cic_port_why="ss failed"; return 0; }
  _cic_port_rows "$out" "$CAMBOX_INTERCOM_PORT" || { _cic_port_why="$_cic_rows_why"; return 0; }
  _cic_port_pids="$_cic_rows_pids"
  if [ "$_cic_rows" = 0 ]; then _cic_port=free; else _cic_port=held; fi
}

# _cic_last_assignment -> the value of the LAST CAMERA_BOX_INTERCOM= line on stdin, __NONE__ when there
# is none (CAMERA_BOX_INTERCOM_TARGET= is another variable).
_cic_last_assignment() {
  awk -v k="$CAMBOX_INTERCOM_VAR=" 'index($0, k) == 1 { v = substr($0, length(k) + 1); f = 1 } END { if (f) print v; else print "__NONE__" }'
}

# _cic_env PID -> the variable in a RUNNING process; rc 1 = unreadable or empty.
_cic_env() {
  local out
  out="$(tr '\0' '\n' 2>/dev/null <"$CAMBOX_INTERCOM_FS/proc/$1/environ")" 2>/dev/null || return 1
  [ -n "$out" ] || return 1
  _cic_last_assignment <<<"$out"
}

# _cic_loaded -> the variable in the LOADED camera-box unit; rc 1 = unreadable or empty (the unit always
# sets NDI_RUNTIME_DIR_V6, so an empty answer is a failed read).
_cic_loaded() {
  local out
  out="$(timeout 10 systemctl show -p Environment --value "$CAMBOX_INTERCOM_CAMERA_UNIT" 2>/dev/null)" || return 1
  [ -n "$out" ] || return 1
  tr -d '"' <<<"${out// /$'\n'}" | _cic_last_assignment
}

# _cic_fsha FILE -> its sha256, or __ABSENT__; rc 1 = there but unreadable.
_cic_fsha() {
  local s
  if [ ! -e "$1" ] && [ ! -L "$1" ]; then printf '__ABSENT__\n'; return 0; fi
  s="$(sha256sum "$1" 2>/dev/null)" || return 1
  s="${s%% *}"
  s="${s#\\}"
  [ "${#s}" = 64 ] || return 1
  printf '%s\n' "$s"
}

# _cic_setters -> every camera-box drop-in except the mode's own that sets the variable, one per line;
# rc 1 = one of them is unreadable.
_cic_setters() {
  local f rc own="$CAMBOX_INTERCOM_FS$CAMBOX_INTERCOM_DROPIN"
  for f in "${own%/*}"/*.conf "$CAMBOX_INTERCOM_FS"/run/systemd/system/camera-box.service.d/*.conf; do
    if [ ! -e "$f" ] && [ ! -L "$f" ]; then continue; fi
    [ "$f" != "$own" ] || continue
    rc=0
    grep -qE "^[[:space:]]*Environment=.*${CAMBOX_INTERCOM_VAR}=" "$f" 2>/dev/null || rc=$?
    case "$rc" in 0) printf '%s\n' "${f#"$CAMBOX_INTERCOM_FS"}" ;; 1) ;; *) return 1 ;; esac
  done
}

_CAMBOX_INTERCOM_READERS="_cic_num _cic_unit_read _cic_is_down _cic_start _cic_gone _cic_tgid _cic_add
  _cic_card_read _cic_port_rows _cic_port_read _cic_last_assignment _cic_env _cic_loaded _cic_fsha _cic_setters"

# _cambox_intercom_emit FUNCTION... -> the names above and the named functions, as text for a box.
_cambox_intercom_emit() {
  local v
  for v in FS UNIT BIN CONFIG CHECK_FLAG CAMERA_UNIT CARD PORT VAR DROPIN UNIT_FILE CONDITION RIG_NAME SAVED \
    STATUS_PORT RTPRIO_MAX RT_THREADS; do
    v="CAMBOX_INTERCOM_$v"
    printf '%s=%q\n' "$v" "${!v}"
  done
  declare -f "$@"
}

# --- verify-device (bc) ---------------------------------------------------------------------------

# The (bc) reads: a box that does not fit its mode is read again, so a short gap (a playback self-heal
# re-open, the in-program intercom's 2 s restart, a DNS wait that ends) does not FAIL it. One fitting
# read passes. A mode that cannot be graded (none, or `service` until stage 2) is read once.
CAMBOX_INTERCOM_VERIFY_READS=3
CAMBOX_INTERCOM_VERIFY_GAP=3

# cambox_intercom_gather_remote_snippet -> the read-only bash verify-device runs on the box. One
# KEY=VALUE line per fact; an unreadable fact is __UNREAD__, and IC_END=1 proves the block is whole.
# An owner that changes during a read is read again, at most 3 times in all.
cambox_intercom_gather_remote_snippet() {
  # shellcheck disable=SC2086  # the list is function names
  _cambox_intercom_emit $_CAMBOX_INTERCOM_READERS
  cat <<'REMOTE'
echo "IC_DROPIN=$(_cic_fsha "$CAMBOX_INTERCOM_FS$CAMBOX_INTERCOM_DROPIN" || echo __UNREAD__)"
if _ic_s="$(_cic_setters)"; then echo "IC_SETTERS=${_ic_s//$'\n'/ }"; else echo "IC_SETTERS=__UNREAD__"; fi
echo "IC_LOADED=$(_cic_loaded || echo __UNREAD__)"
for _ic_try in 1 2 3; do
  if _cic_unit_read "$CAMBOX_INTERCOM_UNIT"; then _ic_svc="$_cic_load/$_cic_active/${_cic_file:-none}/$_cic_pid"; else _ic_svc=__UNREAD__; fi
  _ic_cam=__UNREAD__ _ic_pid=0
  if _cic_unit_read "$CAMBOX_INTERCOM_CAMERA_UNIT"; then _ic_cam="$_cic_active/$_cic_sub/$_cic_pid" _ic_pid="$_cic_pid"; fi
  _cic_card_read
  _cic_port_read
  if [ "$_cic_card" != unread ] && [ "$_cic_port" != unread ]; then break; fi
done
echo "IC_SVC=$_ic_svc"
echo "IC_CAM=$_ic_cam"
echo "IC_RUNNING=$(_cic_env "$_ic_pid" || echo __UNREAD__)"
echo "IC_CARD=$_cic_card"
echo "IC_CARD_PIDS=$_cic_card_pids"
echo "IC_CARD_OPEN=$_cic_card_open"
echo "IC_CARD_WHY=$_cic_card_why"
echo "IC_PORT=$_cic_port"
echo "IC_PORT_PIDS=$_cic_port_pids"
echo "IC_PORT_WHY=$_cic_port_why"
# stage 2: what the service mode is graded on (read in every mode, graded only in `service`)
for _ic_k in BIN:"$CAMBOX_INTERCOM_BIN" UNITF:"$CAMBOX_INTERCOM_UNIT_FILE" CONF:"$CAMBOX_INTERCOM_CONFIG" COND:"$CAMBOX_INTERCOM_CONDITION"; do
  echo "IC_${_ic_k%%:*}=$(_cic_fsha "$CAMBOX_INTERCOM_FS${_ic_k#*:}" || echo __UNREAD__)"
done
if [ -x "$CAMBOX_INTERCOM_FS$CAMBOX_INTERCOM_BIN" ]; then
  _ic_v="$(timeout 10 "$CAMBOX_INTERCOM_FS$CAMBOX_INTERCOM_BIN" --version 2>/dev/null | head -n 1)" || _ic_v=__UNREAD__
  echo "IC_VERSION=${_ic_v:-__UNREAD__}"
  _ic_rc=0
  timeout 10 "$CAMBOX_INTERCOM_FS$CAMBOX_INTERCOM_BIN" "$CAMBOX_INTERCOM_CHECK_FLAG" --config "$CAMBOX_INTERCOM_FS$CAMBOX_INTERCOM_CONFIG" >/dev/null 2>&1 || _ic_rc=$?
  echo "IC_CHECK=$_ic_rc"
else
  echo "IC_VERSION=__NONE__"
  echo "IC_CHECK=__NONE__"
fi
_ic_p="$(timeout 10 systemctl show -p Nice -p CPUSchedulingPolicy -p LimitRTPRIO -p DynamicUser -p AmbientCapabilities "$CAMBOX_INTERCOM_UNIT" 2>/dev/null)" || _ic_p=__UNREAD__
echo "IC_PROPS=$(printf '%s' "$_ic_p" | sort | tr '\n' ' ')"
_ic_svc_pid="${_ic_svc##*/}"
_cic_num "$_ic_svc_pid" || _ic_svc_pid=0
echo "IC_SVC_CPUS=$(awk '$1 == "Cpus_allowed_list:" { print $2 }' "$CAMBOX_INTERCOM_FS/proc/$_ic_svc_pid/status" 2>/dev/null || true)"
echo "IC_PID1_CPUS=$(awk '$1 == "Cpus_allowed_list:" { print $2 }' "$CAMBOX_INTERCOM_FS/proc/1/status" 2>/dev/null || true)"
# the live process's scheduling (proc(5) stat: field 40 rt_priority, 41 policy; counted after the
# `) ` that ends comm, so a comm with spaces cannot shift them)
echo "IC_SVC_SCHED=$(sed 's/.*) //' "$CAMBOX_INTERCOM_FS/proc/$_ic_svc_pid/stat" 2>/dev/null | awk 'NF >= 39 { print "policy=" $39 " rtprio=" $38 }' || true)"
# EVERY thread of the service (the v1.9.46 audio thread): `tid|comm|policy|rtprio|cpus`, the comm cut to
# [A-Za-z0-9_.-]. A thread that exits between the listing and its read is skipped; any other unreadable
# thread makes the whole list __UNREAD__. Empty when the service has no process.
_ic_tasks=""
if [ "$_ic_svc_pid" != 0 ]; then
  for _ic_t in "$CAMBOX_INTERCOM_FS/proc/$_ic_svc_pid/task/"*; do
    _ic_tid="${_ic_t##*/}"
    _cic_num "$_ic_tid" || continue
    _ic_ts="$(sed 's/.*) //' "$_ic_t/stat" 2>/dev/null | awk 'NF >= 39 { print $39 "|" $38 }' || true)"
    _ic_tc="$(head -n 1 "$_ic_t/comm" 2>/dev/null | LC_ALL=C tr -c '[:alnum:]_.\n-' '_' || true)"
    _ic_tu="$(awk '$1 == "Cpus_allowed_list:" { print $2 }' "$_ic_t/status" 2>/dev/null || true)"
    if [ -z "$_ic_ts" ] || [ -z "$_ic_tc" ] || [ -z "$_ic_tu" ]; then
      [ -d "$_ic_t" ] || continue
      _ic_tasks=__UNREAD__
      break
    fi
    _ic_tasks="$_ic_tasks $_ic_tid|$_ic_tc|$_ic_ts|$_ic_tu"
  done
fi
echo "IC_SVC_TASKS=${_ic_tasks# }"
_ic_bind="$(sed -n 's/^status_bind = "\([^"]*\)"$/\1/p' "$CAMBOX_INTERCOM_FS$CAMBOX_INTERCOM_CONFIG" 2>/dev/null)" || _ic_bind=""
_ic_st="$(timeout 10 python3 - "$_ic_bind" <<'PYST' 2>/dev/null
import json, sys, urllib.request
try:
    d = json.load(urllib.request.urlopen("http://%s/api/status" % sys.argv[1], timeout=3))
    print("schema=%s healthy=%s stream=%s version=%s state=%s reasons=%s" % (
        d.get("schema_version"), str(d.get("healthy")).lower(), d.get("stream_name"), d.get("version"), d.get("state"),
        ",".join(str(r).replace(" ", "_") for r in (d.get("reasons") or [])) or "-"))
except Exception as e:
    print("__NONE__ " + type(e).__name__)
PYST
)" || _ic_st=""
echo "IC_STATUS=${_ic_st:-__UNREAD__}"
# issue 1602: is the on/off kept over a reboot (the words cambox_state_verdict grades)
echo "IC_STATE=$(findmnt -no FSTYPE "$CAMBOX_INTERCOM_FS/var/lib/private" 2>/dev/null || echo none) $(readlink "$CAMBOX_INTERCOM_FS/var/lib/${CAMBOX_INTERCOM_UNIT%.service}" 2>/dev/null || echo none)"
echo "IC_END=1"
REMOTE
}

# cambox_intercom_verdict BLOCK MODE CAMERA [EXPECT] -> `ok`, `ok-rig` (cam2 in the rig's TEST direct
# feed: the intercom is stopped for now, the declared mode is unchanged), `ok-off` (the service runs,
# was switched off by its own on/off and holds nothing, issue 1602) or one `FAIL: ...` line per
# broken fact. Pure and fail-closed. EXPECT (only `service`) = cambox_intercom_expect's lines: the
# pinned program's, unit's and config's sha256 and the program's --version line.
cambox_intercom_verdict() {
  local block="${1-}" mode="${2-}" camera="${3-}" line key fails="" nl=$'\n' rig="" want pid="" have owner="" svc="" off=""
  local -A v=() e=()
  if ! cambox_intercom_mode_ok "$mode"; then
    printf "FAIL: no valid intercom mode is declared for this camera (got '%s')\n" "$mode"
    return 0
  fi
  while IFS= read -r line; do
    case "$line" in IC_*=*) v["${line%%=*}"]="${line#*=}" ;; esac
  done <<<"$block"
  # every key the gather prints must be there in every mode (a cut block never passes); the service
  # facts must also be READ (not __UNREAD__) for `service`, where they are graded
  local need="IC_DROPIN IC_SETTERS IC_LOADED IC_SVC IC_CAM IC_RUNNING IC_CARD IC_CARD_PIDS IC_CARD_OPEN IC_PORT IC_PORT_PIDS IC_END"
  local svc_keys="IC_BIN IC_UNITF IC_CONF IC_COND IC_VERSION IC_CHECK IC_PROPS IC_STATUS IC_STATE"
  local present="$svc_keys IC_SVC_CPUS IC_PID1_CPUS IC_SVC_SCHED IC_SVC_TASKS"
  if [ "$mode" = service ]; then
    key="$(_cambox_intercom_expect_missing "${4-}")"
    if [ -n "$key" ]; then
      printf 'FAIL: the pinned intercom-cambox package could not be read, so the service cannot be graded (%s)\n' "$key"
      return 0
    fi
    while IFS= read -r line; do
      case "$line" in bin=* | unit=* | conf=* | version=*) e["${line%%=*}"]="${line#*=}" ;; esac
    done <<<"${4-}"
    need="$need $svc_keys"
  fi
  for key in $need; do
    if [ -z "${v[$key]+set}" ] || [ "${v[$key]}" = __UNREAD__ ]; then
      fails="${fails}FAIL: ${key} could not be read${nl}"
    fi
  done
  for key in $present; do
    if [ -z "${v[$key]+set}" ]; then fails="${fails}FAIL: ${key} could not be read${nl}"; fi
  done
  if [ -n "$fails" ]; then printf '%s' "$fails"; return 0; fi

  want="$(cambox_intercom_dropin_sha "$mode")"
  if [ "${v[IC_DROPIN]}" != "$want" ]; then
    fails="${fails}FAIL: ${CAMBOX_INTERCOM_DROPIN} does not match the mode ${mode} (sha ${v[IC_DROPIN]}, want ${want})${nl}"
  fi
  if [ "${v[IC_SETTERS]}" = "${CAMBOX_INTERCOM_DROPIN%/*}/${CAMBOX_INTERCOM_RIG_NAME}" ] && [ "$camera" = cam2 ]; then
    rig=1
  elif [ -n "${v[IC_SETTERS]}" ]; then
    fails="${fails}FAIL: another drop-in sets ${CAMBOX_INTERCOM_VAR}: ${v[IC_SETTERS]}${nl}"
  fi
  if [ "$mode" = in-program ] && [ -z "$rig" ]; then want=__NONE__; else want=off; fi
  for key in LOADED RUNNING; do
    have="${v[IC_$key]}"
    if [ "$have" != "$want" ]; then
      fails="${fails}FAIL: the ${key,,} camera-box has ${CAMBOX_INTERCOM_VAR}=${have}, the mode ${mode} needs ${want}${nl}"
    fi
  done
  if [ "$mode" != service ]; then
    case "${v[IC_SVC]}" in
      not-found/inactive/none/0 | loaded/inactive/disabled/0) ;;
      *) fails="${fails}FAIL: ${CAMBOX_INTERCOM_UNIT} reads ${v[IC_SVC]} (load/active/enabled/pid); in the mode ${mode} it must be absent, or disabled and inactive${nl}" ;;
    esac
  elif [ -n "$rig" ]; then
    case "${v[IC_SVC]}" in
      loaded/inactive/enabled/0) ;;
      *) fails="${fails}FAIL: ${CAMBOX_INTERCOM_UNIT} reads ${v[IC_SVC]} (load/active/enabled/pid); in the rig's direct feed it must be enabled and stopped${nl}" ;;
    esac
  else
    case "${v[IC_SVC]}" in
      loaded/active/enabled/0) ;;
      loaded/active/enabled/*) svc="${v[IC_SVC]##*/}" ;;
    esac
    [ -n "$svc" ] || fails="${fails}FAIL: ${CAMBOX_INTERCOM_UNIT} reads ${v[IC_SVC]} (load/active/enabled/pid); the mode service needs it enabled and running${nl}"
  fi
  case "${v[IC_CAM]}" in
    active/running/0) ;;
    active/running/*) pid="${v[IC_CAM]##*/}" ;;
  esac
  if [ "$mode" = in-program ]; then owner="$pid"; else owner="$svc"; fi
  if [ -z "$pid" ]; then
    fails="${fails}FAIL: camera-box is not running (${v[IC_CAM]})${nl}"
  elif [ "${v[IC_CARD]}" = unread ] || [ "${v[IC_PORT]}" = unread ]; then
    :
  elif [ -n "$rig" ]; then
    case " ${v[IC_CARD_PIDS]} ${v[IC_PORT_PIDS]} " in
      *" $pid "*) fails="${fails}FAIL: camera-box still holds the card or UDP ${CAMBOX_INTERCOM_PORT} in the rig's direct feed${nl}" ;;
    esac
    if [ "${v[IC_PORT]}" != free ]; then
      fails="${fails}FAIL: UDP ${CAMBOX_INTERCOM_PORT} is ${v[IC_PORT]} (${v[IC_PORT_PIDS]}) in the rig's direct feed${nl}"
    fi
  elif [ "$mode" = off ]; then
    if [ "${v[IC_CARD]}" != free ] || [ "${v[IC_PORT]}" != free ]; then
      fails="${fails}FAIL: the mode off has no owner, but the card is ${v[IC_CARD]} (${v[IC_CARD_PIDS]}) and UDP ${CAMBOX_INTERCOM_PORT} is ${v[IC_PORT]} (${v[IC_PORT_PIDS]})${nl}"
    fi
  elif [ "$mode" = service ] && [[ "${v[IC_STATUS]}" == *" state=off "* ]]; then
    off=1
    if [ "${v[IC_CARD]}" != free ] || [ "${v[IC_PORT]}" != free ]; then
      fails="${fails}FAIL: ${CAMBOX_INTERCOM_UNIT} is switched off, but the card is ${v[IC_CARD]} (${v[IC_CARD_PIDS]}) and UDP ${CAMBOX_INTERCOM_PORT} is ${v[IC_PORT]} (${v[IC_PORT_PIDS]})${nl}"
    fi
  elif [ -n "$owner" ]; then
    if [ "$mode" = service ]; then have="${CAMBOX_INTERCOM_UNIT}"; else have="camera-box"; fi
    case "${v[IC_CARD]}/${v[IC_CARD_PIDS]}/${v[IC_CARD_OPEN]}" in
      "held/${owner}/c p" | "held/${owner}/p c") ;;
      *) fails="${fails}FAIL: ${have} (${owner}) must be the only owner of the card, both ways; it is ${v[IC_CARD]} (${v[IC_CARD_PIDS]}; open: ${v[IC_CARD_OPEN]})${nl}" ;;
    esac
    if [ "${v[IC_PORT]}/${v[IC_PORT_PIDS]}" != "held/${owner}" ]; then
      fails="${fails}FAIL: ${have} (${owner}) must be the only owner of UDP ${CAMBOX_INTERCOM_PORT}; it is ${v[IC_PORT]} (${v[IC_PORT_PIDS]})${nl}"
    fi
  fi
  if [ "${v[IC_CARD]}" = unread ]; then fails="${fails}FAIL: the owner of the card could not be read: ${v[IC_CARD_WHY]-}${nl}"; fi
  if [ "${v[IC_PORT]}" = unread ]; then fails="${fails}FAIL: the owner of UDP ${CAMBOX_INTERCOM_PORT} could not be read: ${v[IC_PORT_WHY]-}${nl}"; fi
  if [ "$mode" = service ]; then
    fails="${fails}$(_cambox_intercom_service_facts "$camera" "$rig" v e)"
  fi
  if [ -n "$fails" ]; then printf '%s' "$fails"; elif [ -n "$rig" ]; then printf 'ok-rig\n'; elif [ -n "$off" ]; then printf 'ok-off\n'; else printf 'ok\n'; fi
}

# _cambox_intercom_service_facts CAMERA RIG VARR EARR -> the FAIL lines (each with its newline) of the
# service's own facts: the installed files are the pinned ones, the program is the pinned version and
# accepts its config, the LOADED unit grants at most LimitRTPRIO=CAMBOX_INTERCOM_RTPRIO_MAX and no
# real-time policy, the service runs on the housekeeping cpus (PID 1's set, issue 1367: never the capture
# core), its main thread is SCHED_OTHER, every thread is SCHED_OTHER or an `audio` / `vban-rx` thread at
# SCHED_FIFO 1..MAX on those cpus (_cambox_intercom_thread_facts), and its status page reads healthy. The process facts and the
# status page are not read while the rig's direct feed has the service stopped.
_cambox_intercom_service_facts() {
  local camera="$1" rig="$2" p k want got
  local -n _v="$3" _e="$4"
  local -A pr=()
  for k in BIN:bin:"$CAMBOX_INTERCOM_BIN" UNITF:unit:"$CAMBOX_INTERCOM_UNIT_FILE" CONF:conf:"$CAMBOX_INTERCOM_CONFIG"; do
    IFS=: read -r p want got <<<"$k"
    if [ "${_v[IC_$p]}" != "${_e[$want]}" ]; then
      printf 'FAIL: %s is %s, the pinned one is %s\n' "$got" "${_v[IC_$p]}" "${_e[$want]}"
    fi
  done
  want="$(cambox_intercom_text_sha "$(cambox_intercom_condition_content)")"
  if [ "${_v[IC_COND]}" != "$want" ]; then
    printf 'FAIL: %s is %s, not the rig condition (%s): the service could start during TEST\n' "$CAMBOX_INTERCOM_CONDITION" "${_v[IC_COND]}" "$want"
  fi
  if [ "${_v[IC_VERSION]}" != "${_e[version]}" ]; then
    printf "FAIL: the installed program says '%s', the pinned one '%s'\n" "${_v[IC_VERSION]}" "${_e[version]}"
  fi
  if [ "${_v[IC_CHECK]}" != 0 ]; then
    printf 'FAIL: %s %s --config %s refuses the config (rc %s)\n' "$CAMBOX_INTERCOM_BIN" "$CAMBOX_INTERCOM_CHECK_FLAG" "$CAMBOX_INTERCOM_CONFIG" "${_v[IC_CHECK]}"
  fi
  got="$(cambox_state_verdict "STATE ${_v[IC_STATE]}" "${CAMBOX_INTERCOM_UNIT%.service}")"
  [ "$got" = ok ] || printf 'FAIL: %s\n' "$got"
  for k in ${_v[IC_PROPS]}; do pr["${k%%=*}"]="${k#*=}"; done
  for k in Nice="$CAMBOX_INTERCOM_NICE" CPUSchedulingPolicy=0 DynamicUser=yes; do
    if [ "${pr[${k%%=*}]-<none>}" != "${k#*=}" ]; then
      printf "FAIL: the loaded %s has %s=%s, it must be %s (no real-time policy, no root)\n" "$CAMBOX_INTERCOM_UNIT" "${k%%=*}" "${pr[${k%%=*}]-<none>}" "${k#*=}"
    fi
  done
  # AmbientCapabilities is a space-separated list, so it is read from the whole props text, case-blind
  if [[ " ${_v[IC_PROPS],,} " == *cap_sys_nice* ]]; then
    printf "FAIL: the loaded %s grants cap_sys_nice in AmbientCapabilities, it must not (its threads %s may only use LimitRTPRIO <= %s)\n" \
      "$CAMBOX_INTERCOM_UNIT" "$CAMBOX_INTERCOM_RT_THREADS" "$CAMBOX_INTERCOM_RTPRIO_MAX"
  fi
  if ! _cambox_intercom_rtprio_ok "${pr[LimitRTPRIO]-}"; then
    printf "FAIL: the loaded %s has LimitRTPRIO=%s, it must be 0..%s (only its threads %s may run SCHED_FIFO, at most %s)\n" \
      "$CAMBOX_INTERCOM_UNIT" "${pr[LimitRTPRIO]-<none>}" "$CAMBOX_INTERCOM_RTPRIO_MAX" "$CAMBOX_INTERCOM_RT_THREADS" "$CAMBOX_INTERCOM_RTPRIO_MAX"
  fi
  [ -z "$rig" ] || return 0
  if [ -z "${_v[IC_SVC_CPUS]-}" ] || [ "${_v[IC_SVC_CPUS]}" != "${_v[IC_PID1_CPUS]-}" ]; then
    printf "FAIL: %s runs on cpus '%s', the housekeeping cpus (PID 1) are '%s'\n" "$CAMBOX_INTERCOM_UNIT" "${_v[IC_SVC_CPUS]-}" "${_v[IC_PID1_CPUS]-}"
  fi
  if [ "${_v[IC_SVC_SCHED]-}" != "policy=0 rtprio=0" ]; then
    printf "FAIL: the running %s reads '%s', it must be policy=0 rtprio=0 (SCHED_OTHER, no real-time priority)\n" "$CAMBOX_INTERCOM_UNIT" "${_v[IC_SVC_SCHED]-}"
  fi
  _cambox_intercom_thread_facts "${_v[IC_SVC_TASKS]-}" "${_v[IC_PID1_CPUS]-}"
  want="${_e[version]#* }"
  want="${want%% *}"
  case "${_v[IC_STATUS]}" in
    "schema=1 healthy=true stream=${camera} version=${want} "* | "schema=1 healthy=true stream=${camera} version=v${want} "*) ;;
    *) printf 'FAIL: the status page (port %s, /api/status) reads %s; it must be schema 1, healthy, stream %s, version %s\n' \
      "$CAMBOX_INTERCOM_STATUS_PORT" "${_v[IC_STATUS]}" "$camera" "$want" ;;
  esac
}

# _cambox_intercom_rtprio_ok VALUE -> 0 iff VALUE is a whole number 0..CAMBOX_INTERCOM_RTPRIO_MAX written
# plainly (no sign, no leading zero, no `soft:hard`, no `infinity`): the one real-time grant the service's
# unit may carry. Shared by the switch program (the staged unit, on the camera) and verify (bc) (the
# loaded unit).
_cambox_intercom_rtprio_ok() {
  local v="${1-}"
  [[ "$v" =~ ^(0|[123456789][0123456789]{0,2})$ ]] && [ "$v" -le "$CAMBOX_INTERCOM_RTPRIO_MAX" ]
}

# _cambox_intercom_thread_facts TASKS PID1_CPUS -> the FAIL lines (each with its newline) of the running
# service's threads (TASKS = the gather's IC_SVC_TASKS, `tid|comm|policy|rtprio|cpus` words): every thread
# runs on PID 1's housekeeping cpus, and is SCHED_OTHER (policy 0, rtprio 0) or ONE
# thread of each CAMBOX_INTERCOM_RT_THREADS name at SCHED_FIFO (policy 1) 1..CAMBOX_INTERCOM_RTPRIO_MAX. Nothing read is
# a failure, never a pass.
_cambox_intercom_thread_facts() {
  local tasks="${1-}" pid1="${2-}" t tid comm pol prio cpus extra rt rtnames=" "
  case "$tasks" in
    __UNREAD__) printf 'FAIL: IC_SVC_TASKS could not be read (a thread of %s is unreadable)\n' "$CAMBOX_INTERCOM_UNIT"; return 0 ;;
    "") printf 'FAIL: no thread of the running %s could be read\n' "$CAMBOX_INTERCOM_UNIT"; return 0 ;;
  esac
  for t in $tasks; do
    tid="" comm="" pol="" prio="" cpus="" extra=""
    IFS='|' read -r tid comm pol prio cpus extra <<<"$t"
    if [ -n "$extra" ] || [[ ! "$tid" =~ ^[0123456789]+$ ]] || [[ ! "$pol" =~ ^[0123456789]+$ ]] \
      || [[ ! "$prio" =~ ^[0123456789]+$ ]] || [ -z "$comm" ] || [ -z "$cpus" ]; then
      printf "FAIL: an unreadable thread line of %s: '%s'\n" "$CAMBOX_INTERCOM_UNIT" "$t"
      continue
    fi
    if [ "$cpus" != "$pid1" ]; then
      printf "FAIL: %s thread %s[%s] runs on cpus '%s', the housekeeping cpus (PID 1) are '%s'\n" "$CAMBOX_INTERCOM_UNIT" "$comm" "$tid" "$cpus" "$pid1"
    fi
    if [ "$pol" = 0 ] && [ "$prio" = 0 ]; then continue; fi
    if [ "$pol" = 1 ] && [[ " $CAMBOX_INTERCOM_RT_THREADS " == *" $comm "* ]] && [ "$prio" -ge 1 ] && [ "$prio" -le "$CAMBOX_INTERCOM_RTPRIO_MAX" ]; then
      rtnames="$rtnames$comm "
      continue
    fi
    printf "FAIL: %s thread %s[%s] reads policy %s rtprio %s; it must be SCHED_OTHER (policy 0 rtprio 0), or one of its real-time threads (%s) at SCHED_FIFO 1..%s\n" \
      "$CAMBOX_INTERCOM_UNIT" "$comm" "$tid" "$pol" "$prio" "$CAMBOX_INTERCOM_RT_THREADS" "$CAMBOX_INTERCOM_RTPRIO_MAX"
  done
  for comm in $CAMBOX_INTERCOM_RT_THREADS; do
    rt="$(tr ' ' '\n' <<<"$rtnames" | grep -cFx -- "$comm" || true)"
    [ "$rt" -le 1 ] || printf 'FAIL: %s %s threads run real-time, at most 1 may\n' "$rt" "$comm"
  done
}

# _cambox_intercom_oneline TEXT -> the FAIL lines of a verdict joined by `; `, the prefixes cut.
_cambox_intercom_oneline() {
  local line out=""
  while IFS= read -r line; do
    [ -n "$line" ] || continue
    out="${out:+$out; }${line#FAIL: }"
  done <<<"${1-}"
  printf '%s\n' "$out"
}

# _cambox_intercom_expect_missing EXPECT -> the first pinned-package fact (bin unit conf version) that
# EXPECT lacks, or nothing when all four are there.
_cambox_intercom_expect_missing() {
  local line key
  local -A e=()
  while IFS= read -r line; do
    case "$line" in bin=* | unit=* | conf=* | version=*) e["${line%%=*}"]="${line#*=}" ;; esac
  done <<<"${1-}"
  for key in bin unit conf version; do
    if [ -z "${e[$key]:-}" ]; then printf '%s\n' "$key"; return 0; fi
  done
}

# cambox_intercom_verify_reads MODE CAMERA [EXPECT] -> verify-device (bc). EXPECT = the service's
# pinned facts (cambox_intercom_expect), only for `service`. The caller defines
# cambox_intercom_read_box (prints one gather; its rc is the transport's). Prints `ok K` / `ok-rig K` / `ok-off K`
# (read K fitted), or FAIL lines: for a mode read once, its verdict; after the retries, a first line
# saying the mode did not hold, then `FAIL: read K of N: ...` with what each read saw. Always rc 0.
cambox_intercom_verify_reads() {
  local mode="${1-}" camera="${2-}" expect="${3-}" n="$CAMBOX_INTERCOM_VERIFY_READS" k=0 rc block v seen="" transport=0 last=""
  # a refused mode, or a `service` with no pinned package to grade it against, cannot change between reads
  if ! cambox_intercom_mode_ok "$mode" || { [ "$mode" = service ] && [ -n "$(_cambox_intercom_expect_missing "$expect")" ]; }; then
    cambox_intercom_verdict "" "$mode" "$camera" "$expect"
    return 0
  fi
  while [ "$k" -lt "$n" ]; do
    k=$((k + 1))
    rc=0
    block="$(cambox_intercom_read_box)" || rc=$?
    if [ "$rc" != 0 ]; then
      v="FAIL: could not read the intercom state (ssh rc=$rc)"
      transport=$((transport + 1)) last="$rc"
    else
      v="$(cambox_intercom_verdict "$block" "$mode" "$camera" "$expect")"
    fi
    case "$v" in ok | ok-rig | ok-off) printf '%s %s\n' "$v" "$k"; return 0 ;; esac
    seen="${seen}FAIL: read $k of $n: $(_cambox_intercom_oneline "$v")"$'\n'
    if [ "$k" -lt "$n" ]; then sleep "$CAMBOX_INTERCOM_VERIFY_GAP"; fi
  done
  if [ "$transport" = "$n" ]; then
    printf 'FAIL: could not read the intercom state (ssh rc=%s) on %s reads %s s apart\n' "$last" "$n" "$CAMBOX_INTERCOM_VERIFY_GAP"
  elif [ "$mode" = service ]; then
    printf 'FAIL: the intercom service did not hold on any of %s reads %s s apart: it must alone hold the headset card both ways and UDP %s, run the pinned program and read healthy\n' \
      "$n" "$CAMBOX_INTERCOM_VERIFY_GAP" "$CAMBOX_INTERCOM_PORT"
  elif [ "$mode" = in-program ]; then
    printf 'FAIL: the in-program intercom is not steadily running: camera-box did not alone hold the headset card both ways and UDP %s on any of %s reads %s s apart (it may be waiting for the card or for DNS)\n' \
      "$CAMBOX_INTERCOM_PORT" "$n" "$CAMBOX_INTERCOM_VERIFY_GAP"
  else
    printf 'FAIL: the mode %s did not hold on any of %s reads %s s apart\n' "$mode" "$n" "$CAMBOX_INTERCOM_VERIFY_GAP"
  fi
  printf '%s' "$seen"
}
