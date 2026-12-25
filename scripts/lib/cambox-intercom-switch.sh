# shellcheck shell=bash
#
# scripts/lib/cambox-intercom-switch.sh -- issue 1566: the ONE program that puts a cambox on its
# declared intercom mode, and back.
#
# SOURCE-ONLY (no shebang, no strict mode of its own). Nothing here contacts a box: it PRINTS a program
# that runs as root ON the camera, either piped to `bash -s` (scripts/cambox-intercom.sh, phase `live`)
# or by setup-device.sh STEP 7 on itself (phase `provision`). The on-box steps are real functions
# (`_cic_*`, emitted with `declare -f`), so the tests run the same code as a camera.
#
# THE LIVE ORDER, for every mode. There are never two owners of the card or UDP 6980:
#   0 checks, nothing changed: the box's name, a read-only root, camera-box running, no other drop-in
#     that sets the variable (the rig's direct feed is refused by name), no other holder of the card or
#     UDP 6980. For `service` also the staged files' sha256, the unit, the config check, the status port
#   1 the service, if it is not already down, is stopped. Its process must be GONE before the card and
#     the port are checked: a "free" read while its unit is active or activating proves nothing, because
#     it can take them again after its 2 s retry
#   2 ONE rw window: the saved copy, then the files and `enable`/`disable` (--no-reload), closed only by
#     ro_window_close_cmds. The order inside is safe for a power cut: the camera-box drop-in exists
#     whenever the service is enabled
#   3 daemon-reload, then camera-box is restarted only if it runs with another value. Its old process
#     must be gone and the new one running with the wanted value. To `service`/`off` the card and the
#     port must then be free; to `in-program` it must hold both. Each must hold for several reads in a row
#   4 `service` only: started now, then it must hold both, with the same process, for several reads
#   5 the read-back of every file, the unit state, the loaded and running values and the owners
#
# A FAILED STEP goes back to the saved mode in the same safe order (service down and gone, the files
# restored in a window of their own, camera-box, then the service if it was the mode), reads that back
# and says who holds the card and the port. A failed rollback stops at once, starts nothing more and
# says so. Exit codes: 0 done and read back; 1 refused, nothing changed; 3 failed, rolled back and read
# back; 4 failed and NOT rolled back.
#
# Every wait is a bounded number of reads, never a fixed sleep. Never: a reboot, a USB or device reset, a
# real-time priority beyond the service's `audio` and `vban-rx` threads at SCHED_FIFO <= CAMBOX_INTERCOM_RTPRIO_MAX
# (its unit's LimitRTPRIO), a start of a stopped camera-box outside a rollback, a retry of a failed close.

if ! declare -F _cambox_intercom_emit >/dev/null; then
  # shellcheck source=scripts/lib/cambox-intercom.sh
  . "${BASH_SOURCE[0]%/*}/cambox-intercom.sh"
fi
if ! declare -F cambox_intercom_stage >/dev/null; then
  # shellcheck source=scripts/lib/cambox-intercom-release.sh
  . "${BASH_SOURCE[0]%/*}/cambox-intercom-release.sh"
fi
if ! declare -F ro_window_close_cmds >/dev/null; then
  # shellcheck source=scripts/lib/ro-window.sh
  . "${BASH_SOURCE[0]%/*}/ro-window.sh"
fi

# The bounds: TRIES reads one second apart at most, HOLD good ones in a row (longer than the service's
# 2 s restart delay, so a program that starts and exits can never pass).
_cic_tries=40
_cic_need=6
_cic_items="bin unit conf cond drop"
# The on-box globals, empty here: the printed program sets them.
_cic_phase="" _cic_camera="" _cic_mode="" _cic_want_enabled="" _cic_stage="" _cic_status_port=""
_cic_drop_text="" _cic_drop_sha="" _cic_cond_text="" _cic_cond_sha="" _cic_cam="" _cic_id="" _cic_left=""

# --- the on-box steps -------------------------------------------------------------------------------
# Globals: _cic_phase _cic_camera _cic_mode, _cic_prev[]/_cic_want[] (sha per item), _cic_prev_mode,
# _cic_prev_enabled/_cic_want_enabled, _cic_open (0 closed, 1 open, 2 a failed close), _cic_touched
# (something changed), _cic_saved, _cic_finished, _cic_why (the reason of the last failed step).

_cic_say() { printf '%s\n' "$*" || true; }
_cic_err() { printf '%s\n' "$*" >&2 || true; }

# _cic_path ITEM -> its file on this box.
_cic_path() {
  case "$1" in
    bin) printf '%s' "$CAMBOX_INTERCOM_FS$CAMBOX_INTERCOM_BIN" ;;
    unit) printf '%s' "$CAMBOX_INTERCOM_FS$CAMBOX_INTERCOM_UNIT_FILE" ;;
    conf) printf '%s' "$CAMBOX_INTERCOM_FS$CAMBOX_INTERCOM_CONFIG" ;;
    cond) printf '%s' "$CAMBOX_INTERCOM_FS$CAMBOX_INTERCOM_CONDITION" ;;
    drop) printf '%s' "$CAMBOX_INTERCOM_FS$CAMBOX_INTERCOM_DROPIN" ;;
    *) return 1 ;;
  esac
}

# _cic_enabled -> 1 or 0 (read from disk by is-enabled); rc 1 = any other answer.
_cic_enabled() {
  local s
  s="$(timeout 10 systemctl is-enabled "$CAMBOX_INTERCOM_UNIT" 2>/dev/null)" || true
  case "$s" in
    enabled) echo 1 ;;
    disabled | not-found) echo 0 ;;
    "")
      # an older systemctl prints nothing for a unit that does not exist: prove it
      [ ! -e "$(_cic_path unit)" ] && _cic_unit_read "$CAMBOX_INTERCOM_UNIT" && [ "$_cic_load" = not-found ] || return 1
      echo 0
      ;;
    *) return 1 ;;
  esac
}

# _cic_label PID -> who that is, for a message only (a comparison always uses the PID).
_cic_label() {
  local u
  for u in "$CAMBOX_INTERCOM_CAMERA_UNIT" "$CAMBOX_INTERCOM_UNIT"; do
    if _cic_unit_read "$u" && [ "$_cic_pid" = "$1" ]; then printf '%s[%s]' "$u" "$1"; return 0; fi
  done
  printf '%s[%s]' "$(cat "$CAMBOX_INTERCOM_FS/proc/$1/comm" 2>/dev/null || echo unknown)" "$1"
}

# _cic_who -> one line: which program holds the card and the port, and what the two units are doing.
_cic_who() {
  local p out="" u
  _cic_card_read
  _cic_port_read
  out="card $CAMBOX_INTERCOM_CARD: $_cic_card"
  for p in $_cic_card_pids; do out="$out $(_cic_label "$p")"; done
  if [ "$_cic_card" = unread ]; then out="$out ($_cic_card_why)"; fi
  out="$out; UDP $CAMBOX_INTERCOM_PORT: $_cic_port"
  for p in $_cic_port_pids; do out="$out $(_cic_label "$p")"; done
  if [ "$_cic_port" = unread ]; then out="$out ($_cic_port_why)"; fi
  for u in "$CAMBOX_INTERCOM_CAMERA_UNIT" "$CAMBOX_INTERCOM_UNIT"; do
    if _cic_unit_read "$u"; then out="$out; $u: $_cic_active/${_cic_sub}[${_cic_pid}]"; else out="$out; $u: unreadable"; fi
  done
  printf '%s' "$out"
}

# _cic_service_is_down -> 0 iff the service's unit is readable and stopped.
_cic_service_is_down() {
  _cic_unit_read "$CAMBOX_INTERCOM_UNIT" || { _cic_why="the state of $CAMBOX_INTERCOM_UNIT is unreadable"; return 1; }
  _cic_is_down || { _cic_why="$CAMBOX_INTERCOM_UNIT is $_cic_active/${_cic_sub}[${_cic_pid}]: a free card or port proves nothing now"; return 1; }
}

# _cic_free -> 0 iff the service is down (before AND after the read) and nothing holds the card or the port.
_cic_free() {
  _cic_service_is_down || return 1
  _cic_card_read
  _cic_port_read
  if [ "$_cic_card" != free ] || [ "$_cic_port" != free ]; then
    _cic_why="not both free: card $_cic_card ($_cic_card_pids$_cic_card_why), UDP $CAMBOX_INTERCOM_PORT $_cic_port ($_cic_port_pids$_cic_port_why)"
    return 1
  fi
  _cic_service_is_down
}

# _cic_owned_by PID -> 0 iff PID alone holds the port and the card, with playback and capture open.
_cic_owned_by() {
  _cic_card_read
  _cic_port_read
  case "$_cic_card/$_cic_card_pids/$_cic_card_open" in
    "held/$1/c p" | "held/$1/p c") ;;
    *) _cic_why="process $1 is not the only owner of the card, both ways: $_cic_card ($_cic_card_pids$_cic_card_why; open: $_cic_card_open)"; return 1 ;;
  esac
  [ "$_cic_port/$_cic_port_pids" = "held/$1" ] \
    || { _cic_why="process $1 is not the only owner of UDP $CAMBOX_INTERCOM_PORT: $_cic_port ($_cic_port_pids$_cic_port_why)"; return 1; }
}

# _cic_hold NEED CHECK... -> 0 once CHECK passed NEED times in a row on the same _cic_id, within the
# bounded number of reads, one second apart.
_cic_hold() {
  local need="$1" try=0 good=0 id=""
  shift
  while [ "$try" -lt "$_cic_tries" ]; do
    try=$((try + 1))
    _cic_id=""
    if "$@"; then
      if [ "$good" -gt 0 ] && [ "$_cic_id" = "$id" ]; then good=$((good + 1)); else good=1 id="$_cic_id"; fi
      if [ "$good" -ge "$need" ]; then return 0; fi
    else
      good=0
    fi
    sleep 1
  done
  return 1
}

# _cic_stopped PID START -> 0 iff the service is down and the process it had has gone.
_cic_stopped() {
  _cic_service_is_down || return 1
  _cic_gone "$1" "$2" || { _cic_why="the process $1 of $CAMBOX_INTERCOM_UNIT has not gone"; return 1; }
}

# _cic_service_down -> stops the service unless it is down already. Its process must be gone, whatever
# systemctl answered; a failed state is then cleared.
_cic_service_down() {
  local pid start=0
  _cic_unit_read "$CAMBOX_INTERCOM_UNIT" || { _cic_why="the state of $CAMBOX_INTERCOM_UNIT is unreadable"; return 1; }
  pid="$_cic_pid"
  if ! _cic_is_down; then
    if [ "$pid" != 0 ]; then
      start="$(_cic_start "$pid")" || { _cic_why="the process $pid of $CAMBOX_INTERCOM_UNIT cannot be identified"; return 1; }
    fi
    _cic_touched=1
    timeout 30 systemctl stop "$CAMBOX_INTERCOM_UNIT" \
      || _cic_err "NOTE: [issue 1566] systemctl stop $CAMBOX_INTERCOM_UNIT failed or timed out; its process decides"
    _cic_hold 1 _cic_stopped "$pid" "$start" || return 1
  fi
  if [ "$_cic_active" = failed ]; then
    _cic_touched=1
    timeout 10 systemctl reset-failed "$CAMBOX_INTERCOM_UNIT" || { _cic_why="reset-failed failed"; return 1; }
  fi
}

# _cic_camera_runs VALUE OLD OLDSTART -> 0 iff camera-box runs with VALUE in its environment and is not
# the old process, which has gone (OLD 0 = it was not restarted). Sets _cic_cam.
_cic_camera_runs() {
  local start env
  _cic_unit_read "$CAMBOX_INTERCOM_CAMERA_UNIT" || { _cic_why="the state of camera-box is unreadable"; return 1; }
  [ "$_cic_active/$_cic_sub" = active/running ] && [ "$_cic_pid" != 0 ] \
    || { _cic_why="camera-box is $_cic_active/${_cic_sub}[${_cic_pid}]"; return 1; }
  _cic_cam="$_cic_pid"
  start="$(_cic_start "$_cic_cam")" || { _cic_why="the camera-box process $_cic_cam cannot be identified"; return 1; }
  if [ "$2" != 0 ]; then
    [ "$_cic_cam/$start" != "$2/$3" ] && _cic_gone "$2" "$3" \
      || { _cic_why="the old camera-box process $2 has not gone"; return 1; }
  fi
  env="$(_cic_env "$_cic_cam")" || { _cic_why="the environment of camera-box ($_cic_cam) is unreadable"; return 1; }
  [ "$env" = "$1" ] || { _cic_why="camera-box ($_cic_cam) runs with $CAMBOX_INTERCOM_VAR=$env, not $1"; return 1; }
  _cic_id="$_cic_cam/$start"
}

# _cic_camera_proven VALUE OLD OLDSTART -> the same, and the owners fit: off = nothing holds the card or
# the port; __NONE__ = camera-box alone holds both. The service is down in both cases.
_cic_camera_proven() {
  local id
  _cic_camera_runs "$@" || return 1
  id="$_cic_id"
  if [ "$1" = off ]; then
    _cic_free || return 1
  else
    _cic_service_is_down && _cic_owned_by "$_cic_cam" || return 1
  fi
  _cic_id="$id"
}

# _cic_camera_to VALUE -> camera-box on VALUE (off | __NONE__), restarted only if it runs with another
# one, and proven. Before its own intercom comes back, nothing may hold the card or the port.
_cic_camera_to() {
  local old old_start=0 have="" loaded
  _cic_service_is_down || return 1
  loaded="$(_cic_loaded)" || { _cic_why="the loaded camera-box environment is unreadable"; return 1; }
  [ "$loaded" = "$1" ] || { _cic_why="the loaded camera-box unit has $CAMBOX_INTERCOM_VAR=$loaded, not $1"; return 1; }
  _cic_unit_read "$CAMBOX_INTERCOM_CAMERA_UNIT" || { _cic_why="the state of camera-box is unreadable"; return 1; }
  old="$_cic_pid"
  if [ "$old" != 0 ]; then
    old_start="$(_cic_start "$old")" && have="$(_cic_env "$old")" \
      || { _cic_why="the camera-box process $old cannot be read"; return 1; }
  fi
  if [ "$have" = "$1" ]; then
    _cic_hold "$_cic_need" _cic_camera_proven "$1" 0 0
    return
  fi
  if [ "$1" != off ]; then
    _cic_hold 1 _cic_free || return 1
  fi
  _cic_touched=1
  timeout 120 systemctl restart "$CAMBOX_INTERCOM_CAMERA_UNIT" || { _cic_why="camera-box did not restart"; return 1; }
  _cic_hold "$_cic_need" _cic_camera_proven "$1" "$old" "$old_start"
}

# _cic_service_off -> 0 iff the last read found nobody on the card and the port, and the service's own status
# page is healthy and says it was switched off (its on/off, issue 1602): then it runs and holds nothing, on
# purpose. Only the page's own `state` counts: its `card` has a `state` too.
_cic_service_off() {
  local bind
  [ "$_cic_card/$_cic_port" = free/free ] || return 1
  bind="$(sed -n 's/^status_bind = "\([^"]*\)"$/\1/p' "$(_cic_path conf)" 2>/dev/null)" && [ -n "$bind" ] || return 1
  timeout 5 curl -fsS --max-time 3 "http://$bind/api/status" 2>/dev/null | timeout 5 python3 -c '
import json, sys
d = json.load(sys.stdin)
sys.exit(0 if d["state"] == "off" and d["healthy"] is True else 1)' 2>/dev/null
}

# _cic_service_proven -> 0 iff the service runs and alone holds both (or is switched off and nobody holds
# them), and camera-box runs with it off.
_cic_service_proven() {
  local pid start id
  _cic_unit_read "$CAMBOX_INTERCOM_UNIT" || { _cic_why="the state of $CAMBOX_INTERCOM_UNIT is unreadable"; return 1; }
  [ "$_cic_active/$_cic_sub" = active/running ] && [ "$_cic_pid" != 0 ] \
    || { _cic_why="$CAMBOX_INTERCOM_UNIT is $_cic_active/${_cic_sub}[${_cic_pid}], not running"; return 1; }
  pid="$_cic_pid"
  start="$(_cic_start "$pid")" || { _cic_why="the service process $pid cannot be identified"; return 1; }
  { _cic_owned_by "$pid" || _cic_service_off; } && _cic_camera_runs off 0 0 || return 1
  id="$_cic_id"
  _cic_id="$id+$pid/$start"
}

# _cic_rig_free -> 0 iff the rig's direct feed does not have the card (neither of its drop-ins exists).
_cic_rig_free() {
  local f
  for f in "$CAMBOX_INTERCOM_FS${CAMBOX_INTERCOM_DROPIN%/*}/$CAMBOX_INTERCOM_RIG_NAME" \
    "$CAMBOX_INTERCOM_FS/run/systemd/system/vcapture.service.d/$CAMBOX_INTERCOM_RIG_NAME"; do
    if [ -e "$f" ] || [ -L "$f" ]; then
      _cic_why="the rig's TEST direct feed has the headset card ($f): run rig-mode.sh event first"
      return 1
    fi
  done
}

# _cic_service_up -> starts the service, only after camera-box is proven off and both are free.
_cic_service_up() {
  _cic_rig_free || return 1
  _cic_hold 1 _cic_camera_proven off 0 0 || return 1
  _cic_touched=1
  timeout 30 systemctl start "$CAMBOX_INTERCOM_UNIT" || { _cic_why="$CAMBOX_INTERCOM_UNIT did not start"; return 1; }
  _cic_hold "$_cic_need" _cic_service_proven
}

# --- the files ---

_cic_window_open() {
  if [ "$_cic_phase" != live ]; then return 0; fi
  _cic_open=1
  mount -o remount,rw / || { _cic_why="could not remount / read-write"; return 1; }
}

# The close runs in a subshell, because its own failure is an `exit 1`. A failed close is never retried.
_cic_window_close() {
  if [ "$_cic_open" = 0 ]; then return 0; fi
  _cic_open=2
  ( _cic_close_window ) || { _cic_why="the root did not close read-only again"; return 1; }
  _cic_open=0
}

# _cic_put SOURCE ITEM MODE SHA -> ITEM replaced by SOURCE (a temp file, its sha proved, then a rename).
_cic_put() {
  local dest
  dest="$(_cic_path "$2")"
  if mkdir -p "${dest%/*}" && cp "$1" "$dest.new" && chmod "$3" "$dest.new" \
    && [ "$(_cic_fsha "$dest.new")" = "$4" ] && mv -f "$dest.new" "$dest"; then
    return 0
  fi
  rm -f "$dest.new"
  _cic_why="could not write $dest"
  return 1
}

# _cic_put_text TEXT ITEM -> ITEM holds TEXT plus a newline (0644).
_cic_put_text() {
  local dest
  dest="$(_cic_path "$2")"
  if mkdir -p "${dest%/*}" && printf '%s\n' "$1" >"$dest.new" && chmod 0644 "$dest.new" && mv -f "$dest.new" "$dest"; then
    return 0
  fi
  rm -f "$dest.new"
  _cic_why="could not write $dest"
  return 1
}

# _cic_set_enabled 0|1 (inside the window; --no-reload: nothing is loaded before the close).
_cic_set_enabled() {
  local now
  now="$(_cic_enabled)" || { _cic_why="whether $CAMBOX_INTERCOM_UNIT is enabled is unreadable"; return 1; }
  if [ "$now" = "$1" ]; then return 0; fi
  if [ "$1" = 1 ]; then
    timeout 30 systemctl enable --no-reload "$CAMBOX_INTERCOM_UNIT" || { _cic_why="could not enable $CAMBOX_INTERCOM_UNIT"; return 1; }
  else
    timeout 30 systemctl disable --no-reload "$CAMBOX_INTERCOM_UNIT" || { _cic_why="could not disable $CAMBOX_INTERCOM_UNIT"; return 1; }
  fi
}

# _cic_save -> the saved copy of everything this program changes: each file (or a note that it was
# absent), each copy proved, plus the mode and the enabled state. It replaces the older copy only when
# it is whole.
_cic_save() {
  local dir="$CAMBOX_INTERCOM_FS$CAMBOX_INTERCOM_SAVED" item ok=1
  { [ ! -e "$dir.new" ] || rm -rf "$dir.new"; } && mkdir -p "$dir.new" || { _cic_save_failed "could not make $dir.new"; return 1; }
  for item in $_cic_items; do
    if [ "${_cic_prev[$item]}" = __ABSENT__ ]; then
      : >"$dir.new/$item.absent" || ok=0
    else
      cp -p "$(_cic_path "$item")" "$dir.new/$item" && [ "$(_cic_fsha "$dir.new/$item")" = "${_cic_prev[$item]}" ] || ok=0
    fi
  done
  printf 'mode=%s\nenabled=%s\n' "$_cic_prev_mode" "$_cic_prev_enabled" >"$dir.new/state" || ok=0
  if [ "$ok" = 1 ] && rm -rf "$dir.old" && { [ ! -e "$dir" ] || mv "$dir" "$dir.old"; } && mv "$dir.new" "$dir"; then
    rm -rf "$dir.old" || true
    _cic_saved=1
    return 0
  fi
  _cic_save_failed "could not save the current files to $dir"
  return 1
}

# _cic_save_failed REASON -> after a failed save: the older copy back where it was, the partial one
# removed. Anything that cannot be cleaned up is named in _cic_why and _cic_left: a leftover is a change,
# so the refusal then never says "nothing was changed".
_cic_save_failed() {
  local dir="$CAMBOX_INTERCOM_FS$CAMBOX_INTERCOM_SAVED" left=""
  if [ -e "$dir.old" ] && [ ! -e "$dir" ]; then
    mv "$dir.old" "$dir" || left="$dir.old (the older saved copy, moved aside)"
  fi
  if [ -e "$dir.new" ]; then rm -rf "$dir.new" || true; fi
  if [ -e "$dir.new" ]; then left="${left:+$left and }$dir.new"; fi
  _cic_left="$left"
  _cic_why="$1${left:+; $left is left behind}"
}

# _cic_write -> the files and the enabled state of _cic_mode. The service is disabled BEFORE the camera-box
# drop-in goes, and enabled only AFTER it exists, so a power cut can never boot two owners.
_cic_write() {
  case "$_cic_mode" in
    in-program)
      _cic_set_enabled 0 || return 1
      rm -f "$(_cic_path drop)" || { _cic_why="could not remove $(_cic_path drop)"; return 1; }
      ;;
    off)
      _cic_put_text "$_cic_drop_text" drop && _cic_set_enabled 0 || return 1
      ;;
    service)
      _cic_put_text "$_cic_drop_text" drop || return 1
      cambox_state_write "$CAMBOX_INTERCOM_FS" "${CAMBOX_INTERCOM_UNIT%.service}" \
        || { _cic_why="could not make the persistent place of the service's on/off (issue 1602)"; return 1; }
      _cic_put_text "$_cic_cond_text" cond || return 1
      _cic_put "$_cic_stage/intercom-cambox" bin 0755 "${_cic_want[bin]}" || return 1
      _cic_put "$_cic_stage/intercom-cambox.service" unit 0644 "${_cic_want[unit]}" || return 1
      _cic_put "$_cic_stage/config.toml" conf 0644 "${_cic_want[conf]}" || return 1
      _cic_set_enabled 1 || return 1
      ;;
    *) _cic_why="unknown mode $_cic_mode"; return 1 ;;
  esac
}

# _cic_restore -> the saved files and enabled state back, in the same power-cut-safe order.
_cic_restore() {
  local dir="$CAMBOX_INTERCOM_FS$CAMBOX_INTERCOM_SAVED" item dest
  if [ "$_cic_prev_enabled" = 0 ]; then _cic_set_enabled 0 || return 1; fi
  for item in $_cic_items; do
    dest="$(_cic_path "$item")"
    if [ "${_cic_prev[$item]}" != __ABSENT__ ]; then
      if ! { cp -p "$dir/$item" "$dest.new" && [ "$(_cic_fsha "$dest.new")" = "${_cic_prev[$item]}" ] && mv -f "$dest.new" "$dest"; }; then
        rm -f "$dest.new"
        _cic_why="could not restore $dest"
        return 1
      fi
    elif ! rm -f "$dest" "$dest.new"; then
      _cic_why="could not remove $dest"
      return 1
    fi
  done
  if [ "$_cic_prev_enabled" = 1 ]; then _cic_set_enabled 1 || return 1; fi
}

_cic_reload() { timeout 60 systemctl daemon-reload || { _cic_why="systemctl daemon-reload failed"; return 1; }; }

_cic_root_mode() {
  ro_root_mount_mode "$(findmnt -no OPTIONS / 2>/dev/null || awk '$2=="/"{print $4; exit}' /proc/mounts 2>/dev/null || true)"
}

# _cic_value MODE -> the value camera-box must run with in that mode.
_cic_value() { if [ "$1" = in-program ]; then echo __NONE__; else echo off; fi; }

# _cic_readback MODE ARRAY ENABLED -> 0 iff every file, the enabled state and (live) the read-only root,
# the drop-ins, the loaded and running values and the owners are those of MODE.
_cic_readback() {
  local -n expected="$2"
  local item now value
  for item in $_cic_items; do
    now="$(_cic_fsha "$(_cic_path "$item")")" || { _cic_why="$(_cic_path "$item") is unreadable"; return 1; }
    [ "$now" = "${expected[$item]}" ] || { _cic_why="$(_cic_path "$item") is $now, not ${expected[$item]}"; return 1; }
  done
  now="$(_cic_enabled)" || { _cic_why="whether $CAMBOX_INTERCOM_UNIT is enabled is unreadable"; return 1; }
  [ "$now" = "$3" ] || { _cic_why="$CAMBOX_INTERCOM_UNIT enabled=$now, not $3"; return 1; }
  if [ "$_cic_phase" != live ]; then return 0; fi
  [ "$(_cic_root_mode)" = ro ] || { _cic_why="the root does not read read-only"; return 1; }
  now="$(_cic_setters)" && [ -z "$now" ] || { _cic_why="another drop-in sets $CAMBOX_INTERCOM_VAR, or one is unreadable: $now"; return 1; }
  value="$(_cic_value "$1")"
  now="$(_cic_loaded)" || { _cic_why="the loaded camera-box environment is unreadable"; return 1; }
  [ "$now" = "$value" ] || { _cic_why="the loaded camera-box unit has $CAMBOX_INTERCOM_VAR=$now, not $value"; return 1; }
  if [ "$1" = service ]; then _cic_service_proven; else _cic_camera_proven "$value" 0 0; fi
}

# --- checks, failure and rollback ---

_cic_refuse() {
  trap '' HUP INT TERM
  _cic_finished=1
  _cic_err "REFUSED: [issue 1566] $_cic_box: $1 -- nothing was changed"
  exit 1
}

_cic_rollback() {
  local value
  if [ "$_cic_prev_mode" = mixed ]; then
    if [ "$_cic_open" = 1 ]; then _cic_window_close || return 1; fi
    _cic_why="this camera was in no declared mode before, so there is no mode to go back to"
    return 1
  fi
  if [ "$_cic_phase" = live ] && ! _cic_service_down; then
    value="$_cic_why"
    if [ "$_cic_open" = 1 ]; then _cic_window_close || value="$value; $_cic_why"; fi
    _cic_why="$value"
    return 1
  fi
  if [ "$_cic_saved" = 1 ]; then
    if ! { _cic_window_open && _cic_restore; }; then
      value="$_cic_why"
      _cic_window_close || value="$value; $_cic_why"
      _cic_why="$value"
      return 1
    fi
  fi
  _cic_window_close || return 1
  if [ "$_cic_phase" = live ]; then
    _cic_reload || return 1
    _cic_camera_to "$(_cic_value "$_cic_prev_mode")" || return 1
    if [ "$_cic_prev_mode" = service ]; then _cic_service_up || return 1; fi
  fi
  _cic_readback "$_cic_prev_mode" _cic_prev "$_cic_prev_enabled"
}

# _cic_fail REASON -> the end of a failed run (never returns).
_cic_fail() {
  trap '' HUP INT TERM
  _cic_finished=1
  _cic_err "FAIL: [issue 1566] $_cic_box: $1"
  if [ "$_cic_touched" = 0 ]; then
    if _cic_window_close; then
      if [ -n "$_cic_left" ]; then
        _cic_err "REFUSED: [issue 1566] $_cic_box: the intercom files and units are as before, only $_cic_left is left behind"
      else
        _cic_err "REFUSED: [issue 1566] $_cic_box: nothing was changed"
      fi
      exit 1
    fi
  else
    _cic_err "ROLLBACK ($_cic_box): back to the saved mode $_cic_prev_mode"
    if _cic_rollback; then
      _cic_err "ROLLED BACK ($_cic_box): the saved mode $_cic_prev_mode is back and read back. The switch to $_cic_mode FAILED."
      if [ "$_cic_phase" = live ]; then _cic_err "NOW ($_cic_box): $(_cic_who)"; fi
      exit 3
    fi
  fi
  _cic_err "FAIL: [issue 1566] ROLLBACK FAILED ($_cic_box): $_cic_why. Nothing more is started."
  if [ "$_cic_phase" = live ]; then _cic_err "NOW ($_cic_box): $(_cic_who); the root reads $(_cic_root_mode)"; fi
  exit 4
}

_cic_on_exit() {
  local rc=$?
  if [ "$_cic_finished" = 0 ]; then _cic_fail "the program ended unexpectedly (rc $rc)"; fi
}

# _cic_only_known PID PID -> 0 iff every holder of the card and the port is one of the two processes.
_cic_only_known() {
  local p
  _cic_card_read
  _cic_port_read
  if [ "$_cic_card" = unread ] || [ "$_cic_port" = unread ]; then
    _cic_why="the owner of the card or of UDP $CAMBOX_INTERCOM_PORT is unreadable: $_cic_card_why$_cic_port_why"
    return 1
  fi
  for p in $_cic_card_pids $_cic_port_pids; do
    if [ "$p" = 0 ] || { [ "$p" != "$1" ] && [ "$p" != "$2" ]; }; then
      _cic_why="something else holds the card or UDP $CAMBOX_INTERCOM_PORT: $(_cic_label "$p")"
      return 1
    fi
  done
}

# _cic_unit_rt_ok UNITFILE -> 0 iff the unit gives its program no real-time priority beyond the one
# allowance: no fifo/rr CPUSchedulingPolicy, no CPUSchedulingPriority, no cap_sys_nice (or `~`) ambient
# capability, and every LimitRTPRIO line a plain 0..CAMBOX_INTERCOM_RTPRIO_MAX (_cambox_intercom_rtprio_ok).
# Read the way systemd reads it: a line ending in a backslash is joined with the next one, and blanks
# around `=` do not count. Keys are matched case-blind, so an odd spelling is refused, never overlooked.
_cic_unit_rt_ok() {
  local text line val
  text="$(sed -e ':a' -e '/\\$/{N;s/\\\n//;ba' -e '}' "$1")" || return 1
  if grep -qiE '^[[:space:]]*(CPUSchedulingPolicy[[:space:]]*=[[:space:]]*(fifo|rr)|CPUSchedulingPriority[[:space:]]*=|AmbientCapabilities[[:space:]]*=[[:space:]]*(~|.*cap_sys_nice))' <<<"$text"; then
    return 1
  fi
  while IFS= read -r line; do
    val="${line#*=}"
    val="${val#"${val%%[![:space:]]*}"}"
    val="${val%"${val##*[![:space:]]}"}"
    _cambox_intercom_rtprio_ok "$val" || return 1
  done < <(grep -iE '^[[:space:]]*LimitRTPRIO[[:space:]]*=' <<<"$text" || true)
}

# _cic_staged_ok SERVICEPID -> 0 iff the staged files are the pinned ones and usable, and the status
# port is free (or the running service's own).
_cic_staged_ok() {
  local out
  if [ "$(_cic_fsha "$_cic_stage/intercom-cambox")" != "${_cic_want[bin]}" ] \
    || [ "$(_cic_fsha "$_cic_stage/intercom-cambox.service")" != "${_cic_want[unit]}" ] \
    || [ "$(_cic_fsha "$_cic_stage/config.toml")" != "${_cic_want[conf]}" ]; then
    _cic_why="a file in $_cic_stage is missing or does not have its declared sha256"
    return 1
  fi
  out="$(grep -E '^[[:space:]]*ExecStart=' "$_cic_stage/intercom-cambox.service")" || out=""
  case "$out" in
    *$'\n'*) _cic_why="the staged unit has more than one ExecStart"; return 1 ;;
    "ExecStart=$CAMBOX_INTERCOM_BIN --config $CAMBOX_INTERCOM_CONFIG") ;;
    *) _cic_why="the staged unit does not run exactly $CAMBOX_INTERCOM_BIN --config $CAMBOX_INTERCOM_CONFIG"; return 1 ;;
  esac
  # every way a unit can give its program a real-time priority. The ONE allowance (intercom v1.9.46):
  # `LimitRTPRIO=` 0..CAMBOX_INTERCOM_RTPRIO_MAX, which lets its `audio` and `vban-rx` threads ask SCHED_FIFO up to that
  # for itself; a fifo/rr policy, a CPUSchedulingPriority, cap_sys_nice or any other LimitRTPRIO
  # (larger, `infinity`, `soft:hard`, empty) is refused. The LOADED unit and the running threads are
  # graded by verify-device (bc).
  if ! _cic_unit_rt_ok "$_cic_stage/intercom-cambox.service"; then
    _cic_why="the staged unit asks for a real-time priority (allowed: only LimitRTPRIO=0..$CAMBOX_INTERCOM_RTPRIO_MAX, its threads $CAMBOX_INTERCOM_RT_THREADS FIFO <= $CAMBOX_INTERCOM_RTPRIO_MAX)"
    return 1
  fi
  [ -x "$_cic_stage/intercom-cambox" ] || { _cic_why="the staged program is not executable"; return 1; }
  out="$(timeout 10 "$_cic_stage/intercom-cambox" "$CAMBOX_INTERCOM_CHECK_FLAG" --config "$_cic_stage/config.toml" 2>&1)" \
    || { _cic_why="$CAMBOX_INTERCOM_CHECK_FLAG refused the config: $out"; return 1; }
  out="$(timeout 10 ss -tlnp "sport = :$_cic_status_port" 2>/dev/null)" || { _cic_why="ss failed for the status port"; return 1; }
  _cic_port_rows "$out" "$_cic_status_port" || { _cic_why="the status port $_cic_status_port is unreadable: $_cic_rows_why"; return 1; }
  if [ "$_cic_rows" != 0 ] && { [ "$1" = 0 ] || [ "$_cic_rows_pids" != "$1" ]; }; then
    _cic_why="the status port $_cic_status_port is taken: $(_cic_label "${_cic_rows_pids%% *}")"
    return 1
  fi
}

# _cic_preflight -> reads what the box is now, and refuses before any change. Sets _cic_prev* and
# _cic_want*. A box whose files or running state are no declared mode is `mixed`: it may go to
# in-program or off, never to service, and a failure there has no mode to go back to.
_cic_preflight() {
  local item host svc=0 down=1 camera value
  host="$(hostname 2>/dev/null)" || host=""
  host="${host%%.*}"
  [ "${host,,}" = "$_cic_camera" ] || _cic_refuse "this box calls itself '$host', the program is for $_cic_camera"
  _cic_unit_read "$CAMBOX_INTERCOM_UNIT" || _cic_refuse "the state of $CAMBOX_INTERCOM_UNIT is unreadable"
  svc="$_cic_pid"
  _cic_is_down || down=0
  _cic_prev_enabled="$(_cic_enabled)" || _cic_refuse "whether $CAMBOX_INTERCOM_UNIT is enabled is unreadable"
  for item in $_cic_items; do
    _cic_prev[$item]="$(_cic_fsha "$(_cic_path "$item")")" || _cic_refuse "$(_cic_path "$item") is unreadable"
    if [ -z "${_cic_want[$item]:-}" ]; then _cic_want[$item]="${_cic_prev[$item]}"; fi
  done
  _cic_prev_mode=mixed
  case "${_cic_prev[drop]}/$_cic_prev_enabled" in
    __ABSENT__/0) _cic_prev_mode=in-program ;;
    "$_cic_drop_sha/0") _cic_prev_mode=off ;;
    "$_cic_drop_sha/1") _cic_prev_mode=service ;;
  esac

  if [ "$_cic_phase" != live ]; then
    [ "$down" = 1 ] || _cic_refuse "$CAMBOX_INTERCOM_UNIT runs here; a running camera is switched with scripts/cambox-intercom-deploy.sh (a service camera) or scripts/cambox-intercom.sh, not by setup"
    if [ "$_cic_mode" = service ]; then _cic_staged_ok 0 || _cic_refuse "$_cic_why"; fi
    return 0
  fi

  [ "$(_cic_root_mode)" = ro ] || _cic_refuse "the root does not read read-only; put it back first"
  _cic_rig_free || _cic_refuse "$_cic_why"
  value="$(_cic_setters)" || _cic_refuse "a camera-box drop-in is unreadable"
  [ -z "$value" ] || _cic_refuse "another drop-in sets $CAMBOX_INTERCOM_VAR: ${value//$'\n'/ }"
  _cic_unit_read "$CAMBOX_INTERCOM_CAMERA_UNIT" || _cic_refuse "the state of camera-box is unreadable"
  [ "$_cic_active/$_cic_sub" = active/running ] && [ "$_cic_pid" != 0 ] \
    || _cic_refuse "camera-box is $_cic_active/$_cic_sub, not running (a deploy or a test may have it stopped)"
  camera="$_cic_pid"
  value="$(_cic_env "$camera")" || _cic_refuse "the environment of camera-box ($camera) is unreadable"
  _cic_hold 1 _cic_only_known "$camera" "$svc" || _cic_refuse "$_cic_why"
  case "$_cic_prev_mode/$value/$down" in
    in-program/__NONE__/1 | off/off/1 | service/off/0) ;;
    *) _cic_prev_mode=mixed ;;
  esac
  if [ "$_cic_mode" = service ]; then
    [ "$_cic_prev_mode" != mixed ] || _cic_refuse "this camera is in no declared mode now; bring it to in-program or off first"
    _cic_staged_ok "$svc" || _cic_refuse "$_cic_why"
  fi
}

_cic_main() {
  local item change=0 loaded
  _cic_box="$(hostname 2>/dev/null || echo "this camera")"
  declare -gA _cic_prev=()
  _cic_open=0 _cic_touched=0 _cic_saved=0 _cic_finished=0 _cic_why="" _cic_id="" _cic_left=""
  trap '' PIPE
  trap _cic_on_exit EXIT
  trap '_cic_fail "interrupted by a signal"' HUP INT TERM

  _cic_preflight
  for item in $_cic_items; do
    if [ "${_cic_prev[$item]}" != "${_cic_want[$item]}" ]; then change=1; fi
  done
  if [ "$_cic_prev_enabled" != "$_cic_want_enabled" ]; then change=1; fi
  _cic_say "PLAN ($_cic_box): intercom mode $_cic_prev_mode -> $_cic_mode, files $([ "$change" = 1 ] && echo change || echo "in place")"

  if [ "$_cic_phase" = live ]; then
    if [ "$_cic_mode" != service ] || [ "$change" = 1 ]; then
      _cic_service_down || _cic_fail "the service is not down: $_cic_why"
      # With camera-box's own intercom off, nothing may be left on the card or the port.
      if [ "$_cic_prev_mode" = service ]; then
        _cic_hold 1 _cic_free || _cic_fail "the stopped service did not release both: $_cic_why"
      fi
    fi
  fi
  if [ "$change" = 1 ]; then
    _cic_window_open || _cic_fail "$_cic_why"
    _cic_save || _cic_fail "$_cic_why"
    _cic_touched=1
    _cic_write || _cic_fail "$_cic_why"
    _cic_window_close || _cic_fail "$_cic_why"
  fi
  if [ "$_cic_phase" = live ]; then
    loaded="$(_cic_loaded)" || _cic_fail "the loaded camera-box environment is unreadable"
    if [ "$change" = 1 ] || [ "$loaded" != "$(_cic_value "$_cic_mode")" ]; then
      _cic_touched=1
      _cic_reload || _cic_fail "$_cic_why"
    fi
    if [ "$_cic_mode" != service ] || [ "$change" = 1 ]; then
      _cic_camera_to "$(_cic_value "$_cic_mode")" || _cic_fail "camera-box is not proven on the mode $_cic_mode: $_cic_why"
      if [ "$_cic_mode" = service ]; then
        _cic_service_up || _cic_fail "the service is not proven: $_cic_why"
      fi
    fi
  fi
  _cic_readback "$_cic_mode" _cic_want "$_cic_want_enabled" || _cic_fail "READBACK: $_cic_why"
  trap '' HUP INT TERM
  _cic_finished=1
  _cic_say "READBACK ($_cic_box): OK intercom mode $_cic_mode ($_cic_phase)"
  if [ "$_cic_phase" = live ]; then _cic_say "NOW ($_cic_box): $(_cic_who)"; fi
  exit 0
}

# --- the rig's TEST direct feed on a `service` camera (scripts/lib/rig-test-feed.sh) ---

# _cic_pause -> TEST: stops the service for the marker. It must not come back by itself, so its
# condition drop-in has to be there. The unit stays enabled: the declared mode is unchanged. The start after the
# stop is refused by that condition, and only then does systemd say so (ConditionResult=no): mediabox-status tells
# by it a service that stands aside from one that died (issue 1666). Were it to start, _cic_free fails TEST here.
_cic_pause() {
  _cic_unit_read "$CAMBOX_INTERCOM_UNIT" || { _cic_why="the state of $CAMBOX_INTERCOM_UNIT is unreadable"; return 1; }
  if [ "$_cic_load" != not-found ] && [ "$(_cic_fsha "$(_cic_path cond)")" != "$_cic_cond_sha" ]; then
    _cic_why="$(_cic_path cond) is missing or wrong: the service would start again during TEST"
    return 1
  fi
  if _cic_rig_free; then
    _cic_why="the rig's intercom-off drop-in is not there yet: the service would start again"
    return 1
  fi
  _cic_service_down || return 1
  if [ "$_cic_load" != not-found ]; then
    timeout 30 systemctl start "$CAMBOX_INTERCOM_UNIT" || { _cic_why="systemd did not judge the condition of $CAMBOX_INTERCOM_UNIT"; return 1; }
  fi
  _cic_hold 1 _cic_free
}

# _cic_resume -> EVENT (or TEST back on the optical feed): the declared service, and only a service the
# switch program has put in place on this box, runs again.
_cic_resume() {
  _cic_rig_free || return 1
  if [ "$(_cic_enabled)" != 1 ] || [ "$(_cic_fsha "$(_cic_path drop)")" != "$_cic_drop_sha" ]; then
    _cic_why="the declared mode is service, but this box was never switched to it"
    return 1
  fi
  if _cic_service_is_down; then _cic_service_up; else _cic_hold "$_cic_need" _cic_service_proven; fi
}

_CAMBOX_INTERCOM_STEPS="_cic_say _cic_err _cic_path _cic_enabled _cic_label _cic_who _cic_service_is_down
  _cic_free _cic_owned_by _cic_hold _cic_stopped _cic_service_down _cic_camera_runs _cic_camera_proven
  _cic_camera_to _cic_service_off _cic_service_proven _cic_rig_free _cic_service_up _cic_window_open _cic_window_close
  _cic_put _cic_put_text _cic_set_enabled _cic_save _cic_save_failed _cic_write _cic_restore _cic_reload _cic_root_mode
  _cic_value _cic_readback _cic_refuse _cic_rollback _cic_fail _cic_on_exit _cic_only_known
  _cic_unit_rt_ok _cambox_intercom_rtprio_ok
  _cic_staged_ok _cic_preflight _cic_main _cic_pause _cic_resume"

# _cambox_intercom_onbox -> every function, name and expected text an on-box program needs.
_cambox_intercom_onbox() {
  local drop cond
  drop="$(cambox_intercom_dropin_content service)" && cond="$(cambox_intercom_condition_content)" || return 1
  # shellcheck disable=SC2086  # the lists are function names
  _cambox_intercom_emit $_CAMBOX_INTERCOM_READERS $_CAMBOX_INTERCOM_STEPS ro_root_mount_mode
  cambox_state_defs
  printf '_cic_tries=%q\n_cic_need=%q\n_cic_items=%q\n' "$_cic_tries" "$_cic_need" "$_cic_items"
  printf '_cic_drop_text=%q\n_cic_drop_sha=%q\n' "$drop" "$(cambox_intercom_text_sha "$drop")"
  printf '_cic_cond_text=%q\n_cic_cond_sha=%q\n' "$cond" "$(cambox_intercom_text_sha "$cond")"
}

# _cambox_intercom_build PHASE CAMERA MODE [STAGE BIN_SHA UNIT_SHA CONFIG_SHA STATUS_PORT] -> the
# program. The five service values are required for `service` and refused for any other mode. rc 1 and
# nothing printed on a bad argument. A caller outside the tests uses cambox_intercom_program below.
_cambox_intercom_build() {
  local phase="${1-}" camera="${2-}" mode="${3-}" stage="${4-}" port="${8-}" sha defs enabled=0 drop
  case "$phase" in live | provision) ;; *) echo "cambox-intercom: unknown phase '$phase' (issue 1566)" >&2; return 1 ;; esac
  [[ "$camera" =~ ^cam[123456789][0123456789]?$ ]] || { echo "cambox-intercom: bad camera '$camera' (issue 1566)" >&2; return 1; }
  drop="$(cambox_intercom_dropin_sha "$mode")" || { echo "cambox-intercom: bad mode '$mode' (issue 1566)" >&2; return 1; }
  if [ "$mode" = service ]; then
    enabled=1
    for sha in "${5-}" "${6-}" "${7-}"; do
      [[ "$sha" =~ ^[0123456789abcdef]{64}$ ]] || { echo "cambox-intercom: service needs the exact sha256 of its program, unit and config (issue 1566)" >&2; return 1; }
    done
    case "$stage" in /*) ;; *) echo "cambox-intercom: service needs an absolute stage directory (issue 1566)" >&2; return 1 ;; esac
    [[ "$port" =~ ^[123456789][0123456789]{0,4}$ ]] && [ "$port" -le 65535 ] \
      || { echo "cambox-intercom: service needs a status port (issue 1566)" >&2; return 1; }
  elif [ "$#" -gt 3 ]; then
    echo "cambox-intercom: the mode $mode takes no service files (issue 1566)" >&2
    return 1
  fi
  defs="$(_cambox_intercom_onbox)" || return 1
  printf '%s\n' "# scripts/lib/cambox-intercom-switch.sh (issue 1566): the intercom mode of $camera = $mode ($phase)." "$defs"
  printf '_cic_phase=%q\n_cic_camera=%q\n_cic_mode=%q\n_cic_want_enabled=%q\n' "$phase" "$camera" "$mode" "$enabled"
  printf '_cic_stage=%q\n_cic_status_port=%q\n' "$stage" "$port"
  # an empty value = "as it is now" (a service file stays on the box, disabled, in the other modes)
  if [ "$mode" = service ]; then
    printf 'declare -A _cic_want=([bin]=%q [unit]=%q [conf]=%q [cond]="$_cic_cond_sha" [drop]=%q)\n' "$5" "$6" "$7" "$drop"
  else
    printf 'declare -A _cic_want=([drop]=%q)\n' "$drop"
  fi
  printf '_cic_close_window() {\n'
  ro_window_close_cmds "issue 1566" "\$_cic_box" \
    "The intercom files may be half-way, and the root stays read-WRITE, so nothing is started or restarted." \
    "stop that writer, put the root back read-only until 'findmnt -no OPTIONS /' reads ro, then run the intercom program for this camera again (never reboot a cambox remotely)."
  # the program arrives on bash's stdin, so nothing in it may read stdin (issue 1407)
  printf '}\n_cic_main </dev/null\n'
}

# cambox_intercom_program PHASE CAMERA [FACTS STAGE] -> the program for CAMERA's declared mode. Refuses
# (rc 1, nothing printed) a camera without a valid declaration. `service` needs FACTS (what
# cambox_intercom_stage printed: the bin/unit/conf sha256) and STAGE, the absolute directory those three
# files are in ON THE BOX; any other mode refuses them.
cambox_intercom_program() {
  local mode="" line
  local -A f=()
  mode="$(cambox_intercom_mode "${2-}")" || return 1
  cambox_intercom_mode_available "$mode" || return 1
  if [ "$mode" != service ]; then
    if [ "$#" -gt 2 ]; then echo "cambox-intercom: the mode $mode of $2 takes no service files (issue 1566)" >&2; return 1; fi
    _cambox_intercom_build "${1-}" "$2" "$mode"
    return
  fi
  while IFS= read -r line; do
    case "$line" in bin=* | unit=* | conf=*) f["${line%%=*}"]="${line#*=}" ;; esac
  done <<<"${3-}"
  _cambox_intercom_build "${1-}" "$2" service "${4-}" "${f[bin]-}" "${f[unit]-}" "${f[conf]-}" "$CAMBOX_INTERCOM_STATUS_PORT"
}

# cambox_intercom_rig_cmds pause|resume -> one remote statement for rig-mode TEST / EVENT on a `service`
# camera. It ends the caller's remote script (exit 1) when the step is not proven. It ends with `;`.
cambox_intercom_rig_cmds() {
  local step defs
  case "${1-}" in
    pause) step="stop the intercom service for the marker" ;;
    resume) step="bring the declared intercom service back" ;;
    *) return 1 ;;
  esac
  defs="$(_cambox_intercom_onbox)" || return 1
  printf '(\n%s\n_cic_phase=live _cic_touched=0 _cic_why="" _cic_id=""\n' "$defs"
  printf 'if _cic_%s; then _cic_say "[issue 1566] %s: done ($(_cic_who))"; exit 0; fi\n' "$1" "$step"
  printf '_cic_err "FAIL: [issue 1566] could not %s: $_cic_why. NOW: $(_cic_who)"\nexit 1\n' "$step"
  printf ') </dev/null || exit 1;\n'
}

# cambox_intercom_provision CAMERA [ROOT] -> setup-device.sh STEP 7, on the camera itself in setup's own
# rw window: the same program in its `provision` phase (files and enable/disable only; nothing is
# started, stopped or restarted, and the next boot takes it). ROOT = the camera-box tree; a `service`
# camera fetches and stages its pinned package in ONE temporary directory (the download cache
# included, so nothing is left in the tree), removed again.
cambox_intercom_provision() {
  local camera="${1-}" root="${2-}" mode program tmp="" facts rc=0
  mode="$(cambox_intercom_mode "$camera")" || return 1
  if [ "$mode" = service ]; then
    [ -n "$root" ] || { echo "cambox-intercom: a service camera needs the camera-box tree to stage its package (issue 1566)" >&2; return 1; }
    tmp="$(mktemp -d "${TMPDIR:-/tmp}/intercom-cambox-stage.XXXXXX")" || { echo "cambox-intercom: no stage directory (issue 1566)" >&2; return 1; }
    if mkdir "$tmp/files" "$tmp/cache" \
      && facts="$(CAMBOX_INTERCOM_CACHE="$tmp/cache" cambox_intercom_stage "$root" "$camera" "$tmp/files")" \
      && program="$(cambox_intercom_program provision "$camera" "$facts" "$tmp/files")"; then
      bash -c "$program" </dev/null || rc=$?
    else
      rc=1
    fi
    rm -rf -- "$tmp"
    return "$rc"
  fi
  program="$(cambox_intercom_program provision "$camera")" || return 1
  bash -c "$program" </dev/null
}

# cambox_intercom_setup_precheck MODE [ROOT CAMERA] -> setup-device.sh, before its first write: MODE can be applied
# here (`service`: CAMERA has a pinned build in ROOT), and no intercom service runs on this box. rc 1 +
# the reason otherwise.
cambox_intercom_setup_precheck() {
  cambox_intercom_mode_available "${1-}" || return 1
  if [ "${1-}" = service ]; then
    cambox_intercom_build_for "${2:?tree required}" "${3:?camera required}" >/dev/null || return 1
  fi
  _cic_unit_read "$CAMBOX_INTERCOM_UNIT" \
    || { echo "cambox-intercom: the state of ${CAMBOX_INTERCOM_UNIT} is unreadable (issue 1566)" >&2; return 1; }
  _cic_is_down \
    || { echo "cambox-intercom: ${CAMBOX_INTERCOM_UNIT} runs on this box; switch a running camera with scripts/cambox-intercom-deploy.sh (a service camera) or scripts/cambox-intercom.sh (issue 1566)" >&2; return 1; }
}
