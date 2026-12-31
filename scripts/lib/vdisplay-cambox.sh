#!/usr/bin/env bash
# airuleset:script-ok source-only lib (constants, pure functions, program builders and the dev1 flow; the only
# top-level statements are the guarded sources below) -- the scripts/lib convention: sourcing runs in the
# CALLER's shell, so strict mode here would leak.
#
# scripts/lib/vdisplay-cambox.sh -- vstack issue 51 (tracked on issue 1599): vstack's vdisplay as a service on a
# CAMERA BOX (read-only root, a capture core to protect, an HDMI that camera-box's preview draws on). Entry:
# scripts/vdisplay-install.sh --plan|--apply|--verify --box camN. What differs from the plain media box
# (scripts/lib/vdisplay-install.sh), which gives the pin, the settings table, the config writer and the PCM pick:
#   * the fact decides: `vdisplay` in the box's MEDIABOX_SERVICES = install, not there = take it off again and
#     give the HDMI back to camera-box. The same --apply does both; an untouched box reads changed=none.
#   * five files, compared before any write: the pinned binary and unit, OUR unit drop-in, the config, and the
#     display-owner drop-in of vcapture.service (scripts/lib/display-owner.sh). One rw window, verified close,
#     every start after it.
#   * vdisplay writes its config (PUT /api/config: <config>.tmp + rename) and its usage log while it runs. On a
#     read-only root both go to /run/vdisplay: the drop-in starts it on a copy of the declared config. A setting
#     saved over the API lives until the next reboot or --apply; what stays is scripts/vdisplay-screens.txt.
#   * its on/off (PUT /api/state) stays over a reboot: --state names a file on the persistent partition
#     (scripts/lib/cambox-state.sh, issue 1602). The unit's own /var/lib/vdisplay is on the read-only root.
#   * cores: the box's housekeeping cores (cambox_hk_cpus: never the isolated capture core, never the capture-IRQ
#     core), in the unit AND in the config, which vdisplay applies to its threads again every 5 s.
# Tests: tests/python/test_vdisplay_cambox_1599.py.

_VDISPLAY_CAMBOX_LIB="${BASH_SOURCE[0]%/*}"
[ "$_VDISPLAY_CAMBOX_LIB" != "${BASH_SOURCE[0]}" ] || _VDISPLAY_CAMBOX_LIB=.
if ! declare -F vdisplay_config_json >/dev/null; then
  # shellcheck source=scripts/lib/vdisplay-install.sh
  . "$_VDISPLAY_CAMBOX_LIB/vdisplay-install.sh"
fi
if ! declare -F display_owner_dropin_text >/dev/null; then
  # shellcheck source=scripts/lib/display-owner.sh
  . "$_VDISPLAY_CAMBOX_LIB/display-owner.sh"
fi
if ! declare -F cambox_hk_cpus >/dev/null; then
  # shellcheck source=scripts/lib/cambox-housekeeping-cpus.sh
  . "$_VDISPLAY_CAMBOX_LIB/cambox-housekeeping-cpus.sh"
fi
if ! declare -F ro_window_close_cmds >/dev/null; then
  # shellcheck source=scripts/lib/ro-window.sh
  . "$_VDISPLAY_CAMBOX_LIB/ro-window.sh"
fi
if ! declare -F cambox_state_place >/dev/null; then
  # shellcheck source=scripts/lib/cambox-state.sh
  . "$_VDISPLAY_CAMBOX_LIB/cambox-state.sh"
fi

VDISPLAY_CAMBOX_RUN=/run/vdisplay
# The library a camera box already has for vcapture; the drop-in below names its directory.
VDISPLAY_CAMBOX_NSTACK=/usr/lib/nstack/libnstack.so

# vdisplay_cambox_fact ROOT BOX KEY -> one value of the box fact; rc 1 when the file or the key is missing.
vdisplay_cambox_fact() {
  local line file="$1/scripts/mediabox-boxes/$2.env"
  [ -r "$file" ] || { _vdisplay_err "no box fact scripts/mediabox-boxes/$2.env"; return 1; }
  while IFS= read -r line || [ -n "$line" ]; do
    case "$line" in "$3="*) printf '%s\n' "${line#*=}"; return 0 ;; esac
  done <"$file"
  _vdisplay_err "scripts/mediabox-boxes/$2.env has no $3"
  return 1
}

# vdisplay_cambox_settings ROOT BOX -> the box's row (vdisplay_screen_row) held to what a camera box may have:
# sound off, auto or an hdmi: PCM (the headset card belongs to the intercom), cpus `housekeeping`.
vdisplay_cambox_settings() {
  local row ports src audio cpus bw
  row="$(vdisplay_screen_row "$1" "$2")" || return 1
  IFS='|' read -r ports src audio cpus bw <<<"$row"
  case "$audio" in
    off | auto | hdmi:*) ;;
    *) _vdisplay_err "${VDISPLAY_SCREENS_FILE}: the sound of the camera box $2 is off, auto or an hdmi: PCM, not '$audio' (the headset card is the intercom's)"; return 1 ;;
  esac
  [ "$cpus" = housekeeping ] \
    || { _vdisplay_err "${VDISPLAY_SCREENS_FILE}: the cpus of the camera box $2 are 'housekeeping', not '$cpus' (the capture core is read on the box, never typed)"; return 1; }
  printf '%s\n' "$ports|$src|$audio|$cpus|$bw"
}

# vdisplay_cambox_dropin_text CPUS (0,1) -> our drop-in on vstack's own unit. Each list setting is reset first.
vdisplay_cambox_dropin_text() {
  cat <<DROPIN
# vstack issue 51: vdisplay on a read-only camera box. Written by scripts/vdisplay-install.sh --apply --box <name>.
# The config and the usage log live in /run (the API saves the config); /etc/vstack/vdisplay.json is the declared
# one and seeds the copy. Cores: never the capture core, never the capture-IRQ core.
# Its on/off is on the persistent partition (issue 1602): the root is read-only.
[Unit]
Wants=cambox-state.service
After=cambox-state.service

[Service]
CPUAffinity=
CPUAffinity=${1//,/ }
ConfigurationDirectory=
StateDirectory=
ReadWritePaths=
ReadWritePaths=/dev /run /var/lib/private
Environment=NSTACK_DIR=/usr/lib/nstack
RuntimeDirectory=vdisplay
RuntimeDirectoryPreserve=yes
ExecStartPre=/bin/sh -c '[ -s /run/vdisplay/vdisplay.json ] || { cp /etc/vstack/vdisplay.json /run/vdisplay/vdisplay.json.seed && mv -f /run/vdisplay/vdisplay.json.seed /run/vdisplay/vdisplay.json; }'
ExecStartPre=/bin/mkdir -p -m 0700 /var/lib/private/vdisplay
ExecStart=
ExecStart=/usr/local/bin/vdisplay --config /run/vdisplay/vdisplay.json --listen 0.0.0.0:8790 --usage /run/vdisplay/ui-usage.json --state /var/lib/private/vdisplay/state.json
DROPIN
}

# --- on the box (emitted into the programs by declare -f; _vd_root = the test seam) --------------------------

# _vdc_items -> `STAGED NAME|INSTALLED PATH|MODE`. The owner drop-in is written first: a run that dies inside
# its window leaves a dark HDMI, never two programs on it.
_vdc_items() {
  cat <<'ITEMS'
zzz-vdisplay-owns-hdmi.conf|/etc/systemd/system/vcapture.service.d/zzz-vdisplay-owns-hdmi.conf|0644
vdisplay|/usr/local/bin/vdisplay|0755
vdisplay.service|/etc/systemd/system/vdisplay.service|0644
camera-box-cambox.conf|/etc/systemd/system/vdisplay.service.d/camera-box-cambox.conf|0644
vdisplay.json|/etc/vstack/vdisplay.json|0644
ITEMS
}

# _vdc_hk -> the box's housekeeping cores (0,1); rc 1 + the reason.
_vdc_hk() {
  local cpu="$_vd_root/sys/devices/system/cpu"
  CAMBOX_HK_REALTIME="$_vd_root/sys/kernel/realtime"
  cambox_hk_cpus "$(cat "$cpu/online" 2>/dev/null || true)" "$(cat "$cpu/isolated" 2>/dev/null || true)" "$(cambox_hk_kernel_rt)"
}

# _vdc_cam_display -> what the RUNNING camera-box does with the HDMI: `dark` (CAMERA_BOX_NO_DISPLAY in its own
# environment), `draws`, `down` (not active) or `unread`. The process, not the files: a drop-in that was written
# without a restart changes nothing.
_vdc_cam_display() {
  local pid env
  systemctl is-active --quiet vcapture.service >/dev/null 2>&1 || { echo down; return 0; }
  pid="$(systemctl show -p MainPID --value vcapture.service 2>/dev/null || true)"
  env="$(tr '\0' '\n' <"$_vd_root/proc/${pid:-0}/environ" 2>/dev/null)" || { echo unread; return 0; }
  [ -n "$env" ] || { echo unread; return 0; }
  case $'\n'"$env" in *$'\n'CAMERA_BOX_NO_DISPLAY=*) echo dark ;; *) echo draws ;; esac
}

# _vdc_loaded -> rc 0 when systemd knows vdisplay.service.
_vdc_loaded() {
  local s
  s="$(systemctl show -p LoadState --value vdisplay.service 2>/dev/null || true)"
  [ -n "$s" ] && [ "$s" != not-found ]
}

# _vdc_cam_restart WANT -> restarts camera-box and waits until two reads in a row, 1 s apart, give WANT (dark or
# draws); rc 1 after 20 s.
_vdc_cam_restart() {
  local i good=0 now=""
  systemctl restart vcapture.service || return 1
  for ((i = 0; i < 20; i++)); do
    now="$(_vdc_cam_display)"
    if [ "$now" = "$1" ]; then good=$((good + 1)); else good=0; fi
    [ "$good" -lt 2 ] || return 0
    sleep 1
  done
  echo "camera-box reads '$now' 20 s after its restart, not '$1'" >&2
  return 1
}

# _vdc_put STAGE NAMES -> writes the named staged files (a rename in the target's directory).
_vdc_put() {
  local name path mode dir
  while IFS='|' read -r name path mode; do
    case " $2 " in *" $name "*) ;; *) continue ;; esac
    path="$_vd_root$path"
    dir="${path%/*}"
    if ! mkdir -p "$dir" || ! install -m "$mode" "$1/$name" "$dir/.$name.new" || ! mv -f "$dir/.$name.new" "$path"; then
      rm -f -- "$dir/.$name.new" 2>/dev/null
      echo "FAIL: [vstack 51] writing $path failed" >&2
      return 1
    fi
  done <<<"$(_vdc_items)"
  systemctl enable vdisplay.service || { echo "FAIL: [vstack 51] systemctl enable vdisplay.service failed" >&2; return 1; }
}

# _vdc_remove -> disables the unit and deletes the five files with their directories when those are empty.
_vdc_remove() {
  local name path mode rc=0
  if systemctl is-enabled --quiet vdisplay.service >/dev/null 2>&1; then
    systemctl disable vdisplay.service || { echo "FAIL: [vstack 51] systemctl disable vdisplay.service failed" >&2; return 1; }
  fi
  while IFS='|' read -r name path mode; do
    rm -f -- "$_vd_root$path" || { echo "FAIL: [vstack 51] removing $path failed" >&2; rc=1; }
    case "$path" in /etc/vstack/* | *.service.d/*) rmdir -- "$_vd_root${path%/*}" 2>/dev/null || true ;; esac
  done <<<"$(_vdc_items)"
  return "$rc"
}

# vdisplay_cambox_program on STAGE PORTS NDI_SOURCE SOUND BANDWIDTH TAG | off -> the program (bash, as root).
#   on:  STAGE = a directory ON the box with the checked `vdisplay` + `vdisplay.service`. Every check comes before
#        the first write. Order: stop vdisplay, one window, verified close, daemon-reload, camera-box restarted
#        ONLY when its process still draws (and proven dark), vdisplay started and proven active.
#   off: the same in reverse; an untouched box is left alone. /run/vdisplay marks a switch back that is not done.
# Last line: RESULT-BOX: changed=<names|none>.
vdisplay_cambox_program() {
  local mode="${1:?on or off required}"
  case "$mode" in
    on) [ "$#" = 7 ] || { _vdisplay_err "vdisplay_cambox_program on: 6 values required"; return 1; } ;;
    off) ;;
    *) _vdisplay_err "vdisplay_cambox_program takes on or off, got '$mode'"; return 1 ;;
  esac
  printf '# scripts/lib/vdisplay-cambox.sh (vstack issue 51): vdisplay on this camera box, run as root.\nset -euo pipefail\n_vd_main() {\n'
  # The root is the BOX's own seam: expanded there, never here.
  # shellcheck disable=SC2016
  printf '_vd_root="${VDISPLAY_INSTALL_ROOT:-}"\n'
  _vdisplay_assign _vd_run "$VDISPLAY_CAMBOX_RUN"
  declare -f ro_root_mount_mode _vdc_items _vdc_cam_display _vdc_loaded _vdc_cam_restart
  cat <<'PROG'
# The ssh may go away at any moment. From here no signal and no lost reader stops the program: it finishes, its
# waits are bounded. Any other exit closes an open window first, then leaves the HDMI with one owner.
trap '' PIPE HUP INT TERM
echo() { builtin echo "$@" 2>/dev/null || true; }
fail() { echo "FAIL: [vstack 51] $*" >&2; exit 1; }
_vd_open=0 _vd_stopped=0
_vd_on_exit() {
  local rc=$?
  set +e
  _vd_close   # exits by itself when the root stays read-write: nothing is started then
  [ "$rc" = 0 ] || [ "$_vd_stopped" = 0 ] || _vd_settle
  exit "$rc"
}
# _vd_settle -> after a failure with vdisplay stopped: the owner drop-in on disk decides. There = vdisplay, and only
# beside a camera-box that is dark; gone = a dark camera-box is restarted and draws again.
_vd_settle() {
  [ "$(ro_root_mount_mode "$(findmnt -no OPTIONS / 2>/dev/null)")" = ro ] || return 0
  systemctl daemon-reload || return 0
  [ "$(_vdc_cam_display)" = dark ] || return 0
  if [ -e "$_vd_root/etc/systemd/system/vcapture.service.d/zzz-vdisplay-owns-hdmi.conf" ]; then
    systemctl start vdisplay.service
  else
    _vdc_cam_restart draws
  fi
}
_vd_box="$(hostname 2>/dev/null || echo 'this box')"
[ "$(id -u)" = 0 ] || fail "the program must run as root on $_vd_box -- nothing was changed"
_vd_stop() {
  _vd_stopped=1
  if _vdc_loaded; then systemctl stop vdisplay.service || fail "systemctl stop vdisplay.service failed on $_vd_box -- nothing was changed"; fi
}
_vd_ro_root() {
  local m
  m="$(ro_root_mount_mode "$(findmnt -no OPTIONS / 2>/dev/null || true)")"
  [ "$m" = ro ] || fail "the root of $_vd_box is not read-only (it reads '$m'): a camera box runs with a read-only root; find who holds it open -- nothing was changed"
}
PROG
  printf '_vd_close() {\n[ "$_vd_open" = 1 ] || return 0\n_vd_open=0\n'
  ro_window_close_cmds "vstack 51" "\$_vd_box" "vdisplay was NOT started, camera-box was NOT restarted." \
    "find the writer above, stop it, remount ro until findmnt reads ro, then run scripts/vdisplay-install.sh --apply again"
  printf '}\ntrap _vd_on_exit EXIT\n'
  if [ "$mode" = off ]; then
    declare -f _vdc_remove
    cat <<'PROG'
_vd_files=""
while IFS='|' read -r _vd_n _vd_p _; do
  if [ -e "$_vd_root$_vd_p" ] || [ -L "$_vd_root$_vd_p" ]; then _vd_files="$_vd_files $_vd_n"; fi
done <<<"$(_vdc_items)"
if [ -z "$_vd_files" ] && ! _vdc_loaded && [ ! -e "$_vd_root$_vd_run" ]; then
  echo "RESULT-BOX: changed=none"
  return 0
fi
_vd_ro_root
echo "== vdisplay off $_vd_box; the HDMI goes back to camera-box =="
_vd_stop
mkdir -p "$_vd_root$_vd_run" || fail "cannot write $_vd_run on $_vd_box"
if [ -n "$_vd_files" ]; then
  mount -o remount,rw / || fail "the rw remount was refused on $_vd_box -- nothing was changed"
  _vd_open=1
  _vd_rc=0
  _vdc_remove || _vd_rc=$?
  _vd_close
fi
systemctl daemon-reload || fail "systemctl daemon-reload failed on $_vd_box; run --apply again"
[ "${_vd_rc:-0}" = 0 ] || fail "vdisplay was not fully removed on $_vd_box (the line above); run --apply again"
if [ "$(_vdc_cam_display)" != draws ]; then
  echo "STEP camera-box: restart (its preview comes back)"
  _vdc_cam_restart draws || fail "camera-box on $_vd_box does not draw its preview again (above): journalctl -u vcapture; run --apply again"
  _vd_files="$_vd_files camera-box-restarted"
fi
rm -rf -- "$_vd_root/run/vdisplay"
rm -rf -- "$_vd_root/var/lib/private/vdisplay"   # its saved on/off; the place itself belongs to every service
_vd_files="${_vd_files# }"
echo "RESULT-BOX: changed=${_vd_files:-finished}"
}
_vd_main </dev/null
PROG
    return 0
  fi
  _vdisplay_assign _vd_stage "$2" _vd_ports "$3" _vd_src "$4" _vd_audio "$5" _vd_bw "$6" _vd_tag "$7" \
    _vd_nstack_rel "$VDISPLAY_CAMBOX_NSTACK"
  declare -f vdisplay_connector_ok vdisplay_json_str vdisplay_config_json \
    vdisplay_edid_vendor vdisplay_eld_vendor vdisplay_amixer_bytes vdisplay_hdmi_dev vdisplay_pick_pcm \
    _vd_pcm_listed _vd_pcm_auto cambox_hk_cpulist_expand cambox_hk_kernel_rt cambox_hk_reserved_core \
    cambox_hk_cpus _vdc_hk vdisplay_cambox_dropin_text display_owner_dropin_text _vdc_put
  cambox_state_defs
  cat <<'PROG'
# --- 1. checks: nothing is written before every one passes ---
[ "$(uname -m)" = x86_64 ] || fail "$_vd_box is no x86_64 box -- nothing was changed"
_vd_ro_root
systemctl is-active --quiet vcapture.service >/dev/null 2>&1 \
  || fail "vcapture.service is not active on $_vd_box: repair the capture first -- nothing was changed"
if systemctl is-enabled --quiet cam2-painter.service >/dev/null 2>&1 || systemctl is-active --quiet cam2-painter.service >/dev/null 2>&1; then
  fail "cam2-painter holds the HDMI of $_vd_box (rig TEST mode): switch the rig to EVENT first -- nothing was changed"
fi
[ -z "$(pgrep -x frame-probe 2>/dev/null || true)" ] \
  || fail "a frame-probe painter runs on $_vd_box and holds its HDMI (rig TEST mode or an E2E) -- nothing was changed"
systemctl is-active --quiet avahi-daemon.service >/dev/null 2>&1 \
  || fail "avahi-daemon is not active on $_vd_box: NDI finds its sources over mDNS -- nothing was changed"
[ -s "$_vd_root$_vd_nstack_rel" ] \
  || fail "$_vd_nstack_rel is not on $_vd_box: put nstack's file there by hand first, without it vdisplay shows nothing -- nothing was changed"
_vd_hk="$(_vdc_hk 2>"$_vd_stage/hk.err")" \
  || fail "the cores beside the capture cannot be read on $_vd_box: $(cat "$_vd_stage/hk.err") (the isolated core must be there) -- nothing was changed"

# the ports: auto = the ONE with a monitor; a named one must have a monitor (an empty port has no usable mode)
_vd_have="" _vd_lit=()
for _vd_p in "$_vd_root"/sys/class/drm/card*-*; do
  [ -e "$_vd_p/status" ] || continue
  _vd_c="${_vd_p##*/}"
  _vd_c="${_vd_c#card*-}"
  vdisplay_connector_ok "$_vd_c" || continue
  _vd_st="$(cat "$_vd_p/status" 2>/dev/null || echo unknown)"
  _vd_have="$_vd_have $_vd_c=$_vd_st"
  [ "$_vd_st" != connected ] || _vd_lit+=("$_vd_c")
done
if [ "$_vd_ports" = auto ]; then
  case "${#_vd_lit[@]}" in
    0) fail "$_vd_box has no connected monitor (ports:${_vd_have:- none}): vdisplay finds no usable mode on an empty port. Plug the screen in -- nothing was changed" ;;
    1) _vd_ports="${_vd_lit[0]}" ;;
    *) fail "$_vd_box has more than one monitor (${_vd_lit[*]}): name the port(s) in scripts/vdisplay-screens.txt -- nothing was changed" ;;
  esac
fi
_vd_hits=() _vd_card=""
for _vd_c in ${_vd_ports//,/ }; do
  _vd_n=0
  for _vd_p in "$_vd_root"/sys/class/drm/card*-"$_vd_c"; do
    case "${_vd_p##*/}" in card*[!0123456789]*-"$_vd_c") continue ;; esac
    if [ -e "$_vd_p" ]; then _vd_hits+=("$_vd_p"); _vd_n=$((_vd_n + 1)); fi
  done
  [ "$_vd_n" = 1 ] || fail "$_vd_box has $_vd_n DRM connectors $_vd_c (ports:${_vd_have:- none}) -- nothing was changed"
  _vd_p="${_vd_hits[${#_vd_hits[@]}-1]}"
  _vd_st="$(cat "$_vd_p/status" 2>/dev/null || echo unknown)"
  [ "$_vd_st" = connected ] \
    || fail "$_vd_c of $_vd_box has no monitor ($_vd_st): vdisplay finds no usable mode on an empty port and reads bad. Plug the screen in, or take the port off the row in scripts/vdisplay-screens.txt -- nothing was changed"
  _vd_p="${_vd_p##*/}"
  [ -z "$_vd_card" ] || [ "$_vd_card" = "/dev/dri/${_vd_p%%-*}" ] || fail "the ports $_vd_ports of $_vd_box are on two cards -- nothing was changed"
  _vd_card="/dev/dri/${_vd_p%%-*}"
done
[ -e "$_vd_root$_vd_card" ] || fail "$_vd_card is missing on $_vd_box -- nothing was changed"
_vd_conn="${_vd_ports%%,*}"
_vd_pcm="$_vd_audio"
if [ "$_vd_audio" = auto ]; then
  _vd_pcm="$(_vd_pcm_auto)" || fail "the HDMI PCM of $_vd_conn could not be picked (above) -- nothing was changed"
fi
if [ "$_vd_pcm" != off ] && ! _vd_pcm_listed "$_vd_pcm"; then
  fail "'$_vd_pcm' is no ALSA playback PCM of $_vd_box (aplay -L) -- nothing was changed"
fi
_vd_ver="$("$_vd_stage/vdisplay" --version 2>&1)" || fail "the copied vdisplay does not start on $_vd_box: $_vd_ver -- nothing was changed"
[ "$_vd_ver" = "vdisplay ${_vd_tag#v}" ] || fail "the copied vdisplay says '$_vd_ver', not 'vdisplay ${_vd_tag#v}' -- nothing was changed"
echo "RESOLVED connector=$_vd_ports pcm=$_vd_pcm card=$_vd_card cpus=$_vd_hk"

# --- 2. what differs ---
vdisplay_config_json "$_vd_ports" "$_vd_src" "$_vd_pcm" "$_vd_card" "$_vd_hk" "$_vd_bw" >"$_vd_stage/vdisplay.json"
vdisplay_cambox_dropin_text "$_vd_hk" >"$_vd_stage/camera-box-cambox.conf"
display_owner_dropin_text >"$_vd_stage/zzz-vdisplay-owns-hdmi.conf"
_vd_changed=""
while IFS='|' read -r _vd_n _vd_p _vd_m; do
  _vd_p="$_vd_root$_vd_p"
  if [ -f "$_vd_p" ] && [ ! -L "$_vd_p" ] && [ "$(stat -c %a "$_vd_p")" = "${_vd_m#0}" ] && cmp -s "$_vd_stage/$_vd_n" "$_vd_p"; then continue; fi
  _vd_changed="$_vd_changed $_vd_n"
done <<<"$(_vdc_items)"
systemctl is-enabled --quiet vdisplay.service >/dev/null 2>&1 || _vd_changed="$_vd_changed enabled"
cambox_state_place_ok "$_vd_root" || _vd_changed="$_vd_changed cambox-state"
_vd_write="$_vd_changed"
_vd_live="$_vd_root$_vd_run/vdisplay.json"
_vd_drop=no
if [ -f "$_vd_live" ] && ! cmp -s "$_vd_stage/vdisplay.json" "$_vd_live"; then
  _vd_drop=yes
  if ! cmp -s "$_vd_root/etc/vstack/vdisplay.json" "$_vd_live"; then
    echo "NOTE: a setting saved over vdisplay's API is replaced by the declared one (to keep it: scripts/vdisplay-screens.txt):"
    diff "$_vd_live" "$_vd_stage/vdisplay.json" | sed 's/^/  /' || true
    _vd_changed="$_vd_changed saved-config"
  fi
fi
_vd_reload=no
for _vd_n in vdisplay.service vcapture.service; do
  [ "$(systemctl show -p NeedDaemonReload --value "$_vd_n" 2>/dev/null || true)" != yes ] || _vd_reload=yes
done

# --- 3. the writes: one window, vdisplay stopped before it (a replaced running binary would hold the root open) ---
if [ -n "$_vd_write" ] || [ "$_vd_drop" = yes ] || [ "$_vd_reload" = yes ]; then _vd_stop; fi
if [ -n "$_vd_write" ]; then
  mount -o remount,rw / || fail "the rw remount was refused on $_vd_box -- nothing was changed"
  _vd_open=1
  _vd_rc=0
  if ! cambox_state_place_ok "$_vd_root" && ! cambox_state_place "$_vd_root"; then
    echo "FAIL: [vstack 51] writing the state place (cambox-state.service) failed" >&2
    _vd_rc=1
  fi
  [ "$_vd_rc" != 0 ] || _vdc_put "$_vd_stage" "$_vd_write" || _vd_rc=$?
  _vd_close
  _vd_reload=yes
fi
if [ "$_vd_reload" = yes ]; then
  systemctl daemon-reload || fail "systemctl daemon-reload failed on $_vd_box; vdisplay was not started"
fi
[ "${_vd_rc:-0}" = 0 ] || fail "the install on $_vd_box failed (the line above)"

# --- 4. camera-box gives the HDMI up first, then vdisplay takes it ---
if [ "$(_vdc_cam_display)" != dark ]; then
  echo "STEP camera-box: restart without its preview"
  _vdc_cam_restart dark || fail "camera-box on $_vd_box did not come back without its preview (above); vdisplay was not started. journalctl -u vcapture"
  _vd_changed="$_vd_changed camera-box-restarted"
fi
[ "$_vd_drop" = no ] || rm -f -- "$_vd_live"
if ! systemctl is-active --quiet vdisplay.service >/dev/null 2>&1; then
  systemctl start vdisplay.service || fail "systemctl start vdisplay.service failed on $_vd_box: journalctl -u vdisplay"
  _vd_i=0
  until systemctl is-active --quiet vdisplay.service >/dev/null 2>&1; do
    [ "$_vd_i" -lt 15 ] || fail "vdisplay.service is not active 15 s after its start on $_vd_box: journalctl -u vdisplay"
    sleep 1
    _vd_i=$((_vd_i + 1))
  done
  [ -n "$_vd_changed" ] || _vd_changed=" started"
fi
_vd_changed="${_vd_changed# }"
echo "RESULT-BOX: changed=${_vd_changed:-none}"
}
_vd_main </dev/null
PROG
}

# --- the grades ----------------------------------------------------------------------------------------------

# vdisplay_cambox_gather_snippet -> the read-only program that prints what vdisplay_cambox_grade.py reads
# (`KEY value` lines). The same on every camera box, declared or not.
vdisplay_cambox_gather_snippet() {
  declare -f ro_root_mount_mode _vdc_items _vdc_cam_display _vdc_loaded cambox_hk_cpulist_expand cambox_hk_kernel_rt \
    cambox_hk_reserved_core cambox_hk_cpus _vdc_hk vdisplay_cambox_dropin_text display_owner_dropin_text
  cambox_state_defs
  printf '_vd_run=%q;\n' "$VDISPLAY_CAMBOX_RUN"
  cat <<'GATHER'
_vd_root="${VDISPLAY_INSTALL_ROOT:-}";
_vdg_sha() { local s; s="$(sha256sum "$1" 2>/dev/null)" || s=none; printf '%s\n' "${s%% *}"; };
_vdg_same() { if [ ! -e "$1" ]; then echo none; elif [ "$(cat "$1")" = "$2" ]; then echo same; else echo differs; fi; };
_vdg_json() { head -c 65536 "$1" 2>/dev/null | tr -d '\n' || true; };
_vdg_api() { curl -fsS --max-time 5 http://127.0.0.1:8790/api/status 2>/dev/null | head -c 262144 | tr -d '\n' || true; };
_vdg_hk="$(_vdc_hk 2>/dev/null || true)";
echo "ROOT $(ro_root_mount_mode "$(findmnt -no OPTIONS / 2>/dev/null || true)")";
echo "HK $_vdg_hk";
if _vdc_loaded || [ -e "$_vd_root$_vd_run" ]; then echo "LOADED yes"; else echo "LOADED no"; fi;
echo "BIN $(_vdg_sha "$_vd_root/usr/local/bin/vdisplay")";
echo "UNIT $(_vdg_sha "$_vd_root/etc/systemd/system/vdisplay.service")";
echo "DROPIN $(_vdg_same "$_vd_root/etc/systemd/system/vdisplay.service.d/camera-box-cambox.conf" "$(vdisplay_cambox_dropin_text "$_vdg_hk")")";
echo "OWNER $(_vdg_same "$_vd_root/etc/systemd/system/vcapture.service.d/zzz-vdisplay-owns-hdmi.conf" "$(display_owner_dropin_text)")";
echo "CONFIG $(_vdg_json "$_vd_root/etc/vstack/vdisplay.json")";
echo "RUNCONFIG $(_vdg_json "$_vd_root$_vd_run/vdisplay.json")";
echo "PLACE $(cambox_state_place_ok "$_vd_root" && echo ours || echo missing) $(findmnt -no FSTYPE /var/lib/private 2>/dev/null || echo none)";
echo "ENABLED $(systemctl is-enabled vdisplay.service 2>/dev/null || true)";
_vdg_act="$(systemctl is-active vdisplay.service 2>/dev/null || true)";
echo "ACTIVE $_vdg_act";
echo "CAMERA $(_vdc_cam_display)";
echo "PAINTER $(systemctl is-active cam2-painter.service 2>/dev/null || true)";
if [ "$_vdg_act" = active ]; then
  _vdg_pid="$(systemctl show -p MainPID --value vdisplay.service 2>/dev/null || true)";
  echo "THREADS $(cat "$_vd_root/proc/${_vdg_pid:-0}"/task/*/status 2>/dev/null | sed -n 's/^Cpus_allowed_list:[[:space:]]*//p' | sort -u | tr '\n' ' ' || true)";
  echo "API1 $(_vdg_api)";
  sleep 2;
  echo "API2 $(_vdg_api)";
fi;
GATHER
}

# vdisplay_cambox_rows ROOT BOX BLOCK [PICTURE] -> the grader's rows (`OK|..`, `NOTE|..`, `FAIL|..`). PICTURE
# non-empty: a picture that does not flow is a FAIL, not a NOTE. rc 1 when the facts, the pin or the row do not load.
vdisplay_cambox_rows() {
  local root="${1:?tree required}" box="${2:?box required}" owner pin tag bsha usha row ports src audio cpus bw
  owner="$(DISPLAY_OWNER_FACTS="$root/scripts/mediabox-boxes" display_owner "$box")" || return 1
  if [ "$owner" != vdisplay ]; then
    printf '%s\n' "${3-}" | python3 "$root/scripts/vdisplay_cambox_grade.py" undeclared --box "$box"
    return
  fi
  pin="$(vdisplay_pin "$root")" || return 1
  read -r tag bsha usha <<<"$pin"
  row="$(vdisplay_cambox_settings "$root" "$box")" || return 1
  IFS='|' read -r ports src audio cpus bw <<<"$row"
  printf '%s\n' "${3-}" | python3 "$root/scripts/vdisplay_cambox_grade.py" declared --box "$box" --ports "$ports" \
    --source "$src" --sound "$audio" --bandwidth "$bw" --binary-sha "$bsha" --unit-sha "$usha" --version "${tag#v}" ${4:+--want-picture}
}

# --- dev1: the command (called by scripts/vdisplay-install.sh, which parsed the arguments) ---------------------

# _vdc_print_rows ROOT BOX PICTURE -> gathers from the box, prints the rows; rc 1 on a FAIL or no row.
_vdc_print_rows() {
  local block rows state text n=0 bad=0
  block="$(vdisplay_cambox_gather_snippet | cambox_live_ssh "bash -s")" || { echo "FAIL: $2 ($DIAL) did not answer over ssh"; return 1; }
  rows="$(vdisplay_cambox_rows "$1" "$2" "$block" "$3")" || return 1
  while IFS='|' read -r state text; do
    [ -n "$state" ] || continue
    n=$((n + 1))
    echo "$state: $text"
    [ "$state" != FAIL ] || bad=1
  done <<<"$rows"
  [ "$n" -gt 0 ] && [ "$bad" = 0 ]
}

# _vdc_readback ROOT BOX VERSION ROW -> the API read-back of every port from here, then the rows.
_vdc_readback() {
  local ports src audio cpus bw p pcm rc=0 cfg wall=""
  IFS='|' read -r ports src audio cpus bw <<<"$4"
  if [ "$ports" = auto ]; then
    # shellcheck disable=SC2016 # expanded on the box
    cfg="$(cambox_live_ssh 'cat "${VDISPLAY_INSTALL_ROOT:-}/etc/vstack/vdisplay.json" 2>/dev/null || true' </dev/null)" \
      || { echo "FAIL: $2 ($DIAL) did not answer over ssh"; return 1; }
    ports="$(python3 "$1/scripts/vdisplay_cambox_grade.py" ports <<<"$cfg")" || ports=""
  fi
  if curl -fsS --max-time 5 -o "$LOCAL_TMP/power.json" "http://$DIAL:$VDISPLAY_PORT/api/status" 2>/dev/null \
    && python3 -c 'import json, sys; sys.exit(json.load(open(sys.argv[1])).get("state") != "off")' "$LOCAL_TMP/power.json" 2>/dev/null; then
    echo "NOTE: vdisplay on $2 is switched off by its own on/off: its picture is not read back"
    ports=""
  fi
  if [ -n "$ports" ]; then
    pcm="$audio"
    [[ "$src" != "wall "* ]] || wall="${src#*: }; "
    for p in ${ports//,/ }; do
      if [ -n "$wall" ]; then src="${wall%%; *}" wall="${wall#*; }"; fi
      vdisplay_readback "$DIAL" "$p" "${src% @*}" "$pcm" "$3" || rc=1
      pcm=off
    done
  fi
  _vdc_print_rows "$1" "$2" yes || rc=1
  return "$rc"
}

# _vdc_capture ROOT SECS -> the box's own capture counters (:8896/video.json) SECS apart; rc 1 on a FAIL.
_vdc_capture() {
  local url="http://$DIAL:8896/video.json" row
  echo "capture: reading $url twice, $2 s apart"
  if ! curl -fsS --max-time 5 -o "$LOCAL_TMP/video-1.json" "$url" || ! sleep "$2" \
    || ! curl -fsS --max-time 5 -o "$LOCAL_TMP/video-2.json" "$url"; then
    echo "FAIL: $url does not answer: the capture was not checked"
    return 1
  fi
  row="$(python3 "$1/scripts/vdisplay_cambox_grade.py" capture "$LOCAL_TMP/video-1.json" "$LOCAL_TMP/video-2.json")" || return 1
  echo "${row%%|*}: ${row#*|}"
  [ "${row%%|*}" != FAIL ]
}

# vdisplay_cambox_main ACTION BOX ROOT CAPTURE_SECS -> the whole run for one camera box; returns the exit code.
vdisplay_cambox_main() {
  local action="$1" box="$2" root="$3" secs="$4" owner venue row="" ports src audio cpus bw pin tag bsha usha
  local program rc=0 clock a name asset sha url
  # shellcheck source=scripts/lib/cambox-live-target.sh
  . "$root/scripts/lib/cambox-live-target.sh"
  venue="$(vdisplay_cambox_fact "$root" "$box" MEDIABOX_VENUE)" || return 2
  owner="$(DISPLAY_OWNER_FACTS="$root/scripts/mediabox-boxes" display_owner "$box")" || return 2
  pin="$(vdisplay_pin "$root")" || return 2
  read -r tag bsha usha <<<"$pin"
  CAMERA="$box" CAM_PW="${CAM_PW:-newlevel}"
  DIAL="$(dantesync_fleet_field "$box" addr)" && [ -n "$DIAL" ] || { echo "ERROR: $box has no address in scripts/lib/dantesync-fleet.sh" >&2; return 2; }
  if [ "$owner" = vdisplay ]; then
    row="$(vdisplay_cambox_settings "$root" "$box")" || return 2
    IFS='|' read -r ports src audio cpus bw <<<"$row"
    echo "== vdisplay $tag on the camera box $box (root@$DIAL): $ports <- '$src', sound $audio, $cpus cores, bandwidth $bw (vstack issue 51) =="
  else
    echo "== $box (root@$DIAL) does not declare vdisplay: its HDMI belongs to $([ "$owner" = rig ] && echo 'the rig (TEST painter, EVENT monitor)' || echo 'camera-box'); --apply takes an installed vdisplay off (vstack issue 51) =="
  fi

  if [ "$action" = plan ]; then
    echo "PLAN: nothing below runs in --plan; --apply runs, in order:"
    [ "$owner" != vdisplay ] || echo "  [1] here: download $VDISPLAY_ASSET + $VDISPLAY_UNIT_ASSET of $tag, sha256 against scripts/vdisplay-release.pin"
    echo "  [2] the rig lease (${venue}-cams); refused while the venue's strih or stream records or streams"
    echo "  [3] copy to a tmpfs directory on $box and run the program below as root (one rw window, verified close)"
    [ "$owner" != vdisplay ] || echo "  [4] read back over http://$DIAL:$VDISPLAY_PORT, the rows of --verify, the box's dsync"
    echo "----- program -----"
    if [ "$owner" = vdisplay ]; then vdisplay_cambox_program on /tmp/vdisplay.XXXXXX "$ports" "$src" "$audio" "$bw" "$tag"; else vdisplay_cambox_program off; fi || return 2
    echo "----- end of program -----"
    echo "RESULT: plan only -- $box was not contacted"
    return 0
  fi

  for a in sshpass curl python3; do command -v "$a" >/dev/null 2>&1 || { echo "ERROR: $a is required" >&2; return 2; }; done
  cambox_live_session_init
  LOCAL_TMP="$(mktemp -d "${TMPDIR:-/tmp}/vdisplay-cambox.XXXXXX")" || return 1

  if [ "$action" = verify ]; then
    if [ "$owner" = vdisplay ]; then _vdc_readback "$root" "$box" "${tag#v}" "$row" || rc=1; else _vdc_print_rows "$root" "$box" "" || rc=1; fi
    if [ "$owner" = vdisplay ]; then
      clock="$(mediabox_dsync_remote_state "$DIAL")"
      [ "$clock" = locked ] || { echo "FAIL: the dsync of $box reads '$clock', not locked"; rc=1; }
    fi
    _vdc_capture "$root" "$secs" || rc=1
    if [ "$rc" = 0 ]; then echo "RESULT: $box verified"; else echo "RESULT: FAILED -- $box (the FAIL lines above)" >&2; fi
    return "$rc"
  fi

  if [ "$owner" = vdisplay ]; then
    mkdir "$LOCAL_TMP/stage" || return 1
    url="${VDISPLAY_RELEASE_URL:-$VDISPLAY_RELEASE_URL_DEFAULT}/$tag"
    while read -r name asset sha; do
      curl -fsSL --retry 3 --connect-timeout 15 -o "$LOCAL_TMP/stage/$name" "$url/$asset" </dev/null \
        || { echo "RESULT: FAILED -- the download of $asset $tag failed; $box was not contacted" >&2; return 1; }
      sha256sum -c --status <<<"$sha  $LOCAL_TMP/stage/$name" \
        || { echo "RESULT: FAILED -- sha256 mismatch for $asset $tag against scripts/vdisplay-release.pin; $box was not contacted" >&2; return 1; }
    done <<<"vdisplay $VDISPLAY_ASSET $bsha
vdisplay.service $VDISPLAY_UNIT_ASSET $usha"
    chmod 0755 "$LOCAL_TMP/stage/vdisplay"
    grep -Fqx -- "$VDISPLAY_EXECSTART" "$LOCAL_TMP/stage/vdisplay.service" \
      || { echo "RESULT: FAILED -- the pinned unit's ExecStart moved: check scripts/lib/vdisplay-cambox.sh against it; $box was not contacted" >&2; return 1; }
  fi

  cambox_live_guard_take camera-box-vdisplay vdisplay-install "$box" "the vdisplay change on $box (vstack issue 51)" \
    "$root/scripts" "$venue" "${venue}-cams" || return 1
  if [ "$owner" = vdisplay ]; then
    cambox_live_stage_make vdisplay || return 1
    tar -C "$LOCAL_TMP/stage" -cf - . | cambox_live_ssh "tar -C '$REMOTE_STAGE' -xf -" \
      || { echo "RESULT: FAILED -- the copy to $box failed; nothing was changed" >&2; return 1; }
    program="$(vdisplay_cambox_program on "$REMOTE_STAGE" "$ports" "$src" "$audio" "$bw" "$tag")" || return 1
  else
    cambox_live_ssh true </dev/null || { echo "RESULT: FAILED -- $box ($DIAL) is unreachable over ssh; nothing was changed" >&2; return 1; }
    program="$(vdisplay_cambox_program off)" || return 1
  fi
  cambox_live_run_program "$program" || { echo "RESULT: FAILED -- the program on $box (the FAIL line above)" >&2; return 1; }

  if [ "$owner" = vdisplay ]; then
    _vdc_readback "$root" "$box" "${tag#v}" "$row" || rc=1
    clock="$(mediabox_dsync_remote_state "$DIAL")"
    [ "$clock" = locked ] || { echo "FAIL: the dsync of $box reads '$clock', not locked"; rc=1; }
  else
    _vdc_print_rows "$root" "$box" "" || rc=1
  fi
  [ "$rc" = 0 ] || { echo "RESULT: FAILED -- the change is on $box, but its read-back fails (the FAIL lines above)" >&2; return 1; }
  if [ "$owner" = vdisplay ]; then
    echo "RESULT: vdisplay $tag runs on $box and owns its HDMI. Measure the capture: scripts/vdisplay-install.sh --verify --box $box --capture-secs 600"
  else
    echo "RESULT: $box has no vdisplay; camera-box owns its HDMI"
  fi
  echo "NEXT: the box's own service list: scripts/mediabox-status-deploy.sh --apply --box $box"
}
