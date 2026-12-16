#!/usr/bin/env bash
# airuleset:script-ok source-only lib (constants, pure functions, the program builder and one dev1 read; the only
# top-level statements are the guarded sources) -- the scripts/lib convention: sourcing runs in the CALLER's
# shell, so strict mode here would leak.
#
# scripts/lib/mediabox-dsync.sh -- issue 1598: dsync on ONE non-cambox media box (the first:
# mediabox-besiedka-snv, which ran a day with no dsync and its clock one hour ahead). The CLI is
# scripts/mediabox-dsync.sh. Nothing about dsync is written here a second time:
#   the time-daemon purge + the pinned install  dsync-box-install.sh (moved out of setup-device STEP 17)
#   the unit                                    cambox_dsync_unit_text (cambox-dsync-unit.sh)
#   the config                                  dantesync_install_config_json client GM (dantesync-install.sh)
#   the sole-authority grade                    timesync-authority.sh (verify-device (r))
#   the PTP NIC grade                           dsync_iface_verdict (dsync-iface.sh)
# New here: the NIC is the interface that carries the box's LAN address (a media box's port is not `enp*`),
# the offset / version grade of /status, and the RTC.
#
# Helpers:
#   mediabox_dsync_lan_nic NETDIR ADDRS IP   the ONE physical interface that carries IP
#   mediabox_dsync_status_verdict BODY PIN NIC   ok, or the first thing wrong in a /status body
#   mediabox_dsync_program apply|verify NAME LAN_IP GM PIN WAIT_S POLL_S   the on-box program (bash, as root)
#   mediabox_dsync_box_of ADDR               the box fact whose address or name ADDR is
#   mediabox_dsync_remote_state ADDR         locked | unlocked | missing, read from dev1 (vdisplay-install.sh)
# Tests: tests/python/test_mediabox_dsync_1598.py.

_MEDIABOX_DSYNC_LIB="${BASH_SOURCE[0]%/*}"
if ! declare -F ro_window_lazy_defs >/dev/null; then
  # shellcheck source=scripts/lib/ro-window.sh
  . "${BASH_SOURCE[0]%/*}/ro-window.sh"
fi
if ! declare -F ro_root_mount_mode >/dev/null; then
  # shellcheck source=scripts/lib/ro-root.sh
  . "$_MEDIABOX_DSYNC_LIB/ro-root.sh"
fi
if ! declare -F appliance_release_value >/dev/null; then
  # shellcheck source=scripts/lib/appliance-release.sh
  . "$_MEDIABOX_DSYNC_LIB/appliance-release.sh"
fi
if ! declare -F timesync_authority_verdict >/dev/null; then
  # shellcheck source=scripts/lib/timesync-authority.sh
  . "$_MEDIABOX_DSYNC_LIB/timesync-authority.sh"
fi
if ! declare -F cambox_dsync_unit_text >/dev/null; then
  # shellcheck source=scripts/lib/cambox-dsync-unit.sh
  . "$_MEDIABOX_DSYNC_LIB/cambox-dsync-unit.sh"
fi
if ! declare -F dantesync_install_config_json >/dev/null; then
  # shellcheck source=scripts/lib/dantesync-install.sh
  . "$_MEDIABOX_DSYNC_LIB/dantesync-install.sh"
fi
if ! declare -F dsync_box_install_pinned >/dev/null; then
  # shellcheck source=scripts/lib/dsync-box-install.sh
  . "$_MEDIABOX_DSYNC_LIB/dsync-box-install.sh"
fi

# The NTP offset a healthy client stays inside: verify-device's and the dsync gate's 2000 us.
MEDIABOX_DSYNC_OFFSET_BOUND_US=2000

# mediabox_dsync_lan_nic NETDIR ADDRS IP -> the ONE interface that carries IP in ADDRS (`ip -o -4 addr show`)
# and is a physical NIC (a `device` link under NETDIR = /sys/class/net; a VLAN or bridge has none). No
# carrier, two carriers or a virtual one = rc 1 + a named stderr line, never a guess.
mediabox_dsync_lan_nic() {
  local net="${1-}" addrs="${2-}" ip="${3-}" idx dev fam cidr found="" n=0
  while read -r idx dev fam cidr _; do
    [ -n "$idx" ] && [ "$fam" = inet ] && [ "${cidr%%/*}" = "$ip" ] || continue
    found="${found:+$found }${dev%%@*}"
    n=$((n + 1))
  done <<<"$addrs"
  if [ "$n" -eq 0 ]; then
    echo "mediabox_dsync_lan_nic: no interface carries ${ip} -- dsync is not bound to a guess" >&2
    return 1
  fi
  if [ "$n" -gt 1 ]; then
    echo "mediabox_dsync_lan_nic: more than one interface carries ${ip} (${found}) -- dsync is not bound to a guess" >&2
    return 1
  fi
  if [ ! -e "${net}/${found}/device" ]; then
    echo "mediabox_dsync_lan_nic: ${ip} sits on ${found}, which is no physical NIC (a VLAN or a bridge) -- dsync is not bound to it" >&2
    return 1
  fi
  printf '%s\n' "$found"
}

# mediabox_dsync_status_verdict BODY PIN NIC -> one word, rc 0 always: ok | unreadable | running-<version> (the
# RUNNING dsync is not the pin) | a dsync_iface_verdict token | not-locked | ntp-failed | offset-unreadable |
# offset-<n>us (outside MEDIABOX_DSYNC_OFFSET_BOUND_US).
mediabox_dsync_status_verdict() {
  local body="${1-}" pin="${2-}" nic="${3-}" f lk ver off failed conf joined v
  f="$(python3 -c '
import json, sys
d = json.loads(sys.argv[1])
if not isinstance(d, dict):
    sys.exit(1)
def s(k):
    v = d.get(k)
    if isinstance(v, bool):
        return "true" if v else "false"
    return str(v) if isinstance(v, (str, int)) else ""
print("|".join(s(k) for k in ("is_locked", "version", "ntp_offset_us", "ntp_failed",
                              "ptp_interface_configured", "ptp_interface")))
' "$body" 2>/dev/null)" || { echo unreadable; return 0; }
  IFS='|' read -r lk ver off failed conf joined <<<"$f"
  if [ "$ver" != "$pin" ]; then echo "running-${ver:-unknown}"; return 0; fi
  v="$(dsync_iface_verdict 1 "$conf" "$joined" "$nic")"
  if [ "$v" != "ok:${nic}" ]; then echo "$v"; return 0; fi
  if [ "$lk" != true ]; then echo not-locked; return 0; fi
  if [ "$failed" = true ]; then echo ntp-failed; return 0; fi
  if ! [[ "$off" =~ ^-?[0123456789]{1,18}$ ]]; then echo offset-unreadable; return 0; fi
  if [ "${off#-}" -gt "$MEDIABOX_DSYNC_OFFSET_BOUND_US" ]; then echo "offset-${off}us"; return 0; fi
  echo ok
}

# mediabox_dsync_program apply|verify NAME LAN_IP GM PIN WAIT_S POLL_S -> the on-box program. apply: checks
# first (nothing is written before every one passes), then binary, time daemons, config, unit, enable,
# restart ONLY when one of binary/config/unit changed (or an earlier run died before its restart), the lock,
# the RTC, then the verify rows. verify: the rows alone, one /status read loop of WAIT_S, no write.
mediabox_dsync_program() {
  local mode="${1-}" name="${2-}" ip="${3-}" gm="${4-}" pin="${5-}" wait="${6-}" poll="${7-}" sha cfg
  case "$mode" in apply | verify) ;; *) echo "mediabox-dsync: mode '${mode}' is neither apply nor verify" >&2; return 1 ;; esac
  if ! [[ "$wait" =~ ^[0123456789]{1,4}$ && "$poll" =~ ^[0123456789]{1,3}$ ]]; then
    echo "mediabox-dsync: wait '${wait}' / poll '${poll}' are no seconds" >&2
    return 1
  fi
  wait=$((10#$wait)) poll=$((10#$poll))
  [ "$poll" -ge 1 ] || poll=1
  sha="$(dsync_release_pinned_sha dsync-linux-amd64 "$pin")"
  [ -n "$sha" ] || { echo "mediabox-dsync: no pinned sha256 for dsync ${pin} (scripts/lib/dsync-release.sh)" >&2; return 1; }
  cfg="$(dantesync_install_config_json client "$gm")" || return 1
  cat <<'PROG'
# scripts/lib/mediabox-dsync.sh (issue 1598): dsync on this media box, run as root.
_md_main() {
set -euo pipefail
PROG
  printf '%s=%q\n' _md_mode "$mode" _md_name "$name" _md_ip "$ip" _md_gm "$gm" _md_wait "$wait" _md_poll "$poll" \
    _md_cfg "$cfg" DANTESYNC_VERSION_PIN "$pin" DSYNC_PINNED_SHA_VERSION "$pin" DSYNC_SHA256_LINUX "$sha" \
    DSYNC_SHA256_WINDOWS "" DSYNC_SHA256_TRAY_LINUX "" DSYNC_SHA256_TRAY_WINDOWS "" \
    MEDIABOX_DSYNC_OFFSET_BOUND_US "$MEDIABOX_DSYNC_OFFSET_BOUND_US"
  declare -f ro_root_mount_mode appliance_releases appliance_release_value os_release_codename \
    dpkg_status_installed timesync_enabled_state_neutral timesync_daemon_verdict timesync_authority_verdict \
    dsync_release_pinned_sha dsync_release_sha_ok dsync_box_purge_time_daemons dsync_box_install_pinned \
    cambox_dsync_unit_text dsync_iface_verdict mediabox_dsync_lan_nic mediabox_dsync_status_verdict
  printf '_md_daemons() {\n'
  timesync_gather_remote_snippet
  printf '}\n'
  ro_window_lazy_defs "issue 1615" "\$(hostname)" "dsync was NOT started: this box has no clock." \
    "find the writer above, stop it, remount ro until findmnt reads ro, then run scripts/mediabox-dsync.sh again"
  cat <<'PROG'
fail() { echo "FAIL: [issue 1598] $*" >&2; exit 1; }
trap rw_close EXIT
# The ssh may go away at any moment, also between the purge of the old time daemon and the start of dsync: no
# signal and no lost reader ends the program. The output also goes to a log on /run (`tee -p`).
trap '' HUP INT TERM PIPE
_md_log="${MEDIABOX_LOG_DIR:-/run}/mediabox-dsync.$$.log"
exec > >(tee -p -a "$_md_log") 2> >(tee -p -a "$_md_log" >&2)
_md_bin=/usr/local/bin/dsync
_md_conf=/etc/dsync/config.json
_md_unit=/etc/systemd/system/dsync.service
_md_pending=/etc/dsync/.restart-pending
_md_rtc=/sys/class/rtc/rtc0/since_epoch
_md_changed=""
_md_nic=""
_md_sha() { local s; s="$(sha256sum "$1" 2>/dev/null)" || return 0; printf '%s\n' "${s%% *}"; }
# the unit without comments and blank lines: a comment is no reason to restart the clock
_md_directives() { grep -vE '^[[:space:]]*(#|$)' || true; }
_md_unit_same() { [ -f "$_md_unit" ] && [ "$(_md_directives <"$_md_unit")" = "$(cambox_dsync_unit_text "$_md_nic" | _md_directives)" ]; }
# the same settings, whatever the layout; a key that starts with _ is a note
_md_conf_same() {
  python3 -c '
import json, sys
def load(t):
    return {k: v for k, v in json.loads(t).items() if not k.startswith("_")}
sys.exit(0 if load(open(sys.argv[1]).read()) == load(sys.argv[2]) else 1)
' "$_md_conf" "$_md_cfg" 2>/dev/null
}
_md_write() {
  local tmp
  tmp="$(mktemp "$1.XXXXXX")" || fail "mktemp for $1 failed"
  if ! printf '%s\n' "$2" >"$tmp" || ! chmod 0644 "$tmp" || ! mv -f "$tmp" "$1"; then
    rm -f -- "$tmp"
    fail "writing $1 failed"
  fi
}
_md_rtc_off() {
  local r
  r="$(cat "$_md_rtc" 2>/dev/null)" || return 1
  [[ "$r" =~ ^[0123456789]+$ ]] || return 1
  r=$((r - $(date +%s)))
  printf '%s\n' "${r#-}"
}
_md_rtc_local() { grep -qx LOCAL /etc/adjtime 2>/dev/null; }
# read /status until it grades ok or the budget is spent -> _md_v
_md_grade() {
  local t0 n=0
  t0="$(date +%s)"
  while :; do
    # the count bounds it too: dsync may step the clock while this waits
    _md_v="$(mediabox_dsync_status_verdict "$(curl -s -m 3 http://127.0.0.1:8898/status 2>/dev/null || true)" "$DANTESYNC_VERSION_PIN" "$_md_nic")"
    if [ "$_md_v" = ok ] || [ $((n * _md_poll)) -ge "$_md_wait" ]; then return 0; fi
    n=$((n + 1))
    sleep "$_md_poll"
  done
}

[ "$(id -u)" = 0 ] || fail "the program must run as root on $_md_name -- nothing was written"
command -v systemctl >/dev/null 2>&1 || fail "no systemctl on $_md_name"
command -v python3 >/dev/null 2>&1 || fail "no python3 on $_md_name: dsync's /status cannot be read"
_md_nic="$(mediabox_dsync_lan_nic /sys/class/net "$(ip -o -4 addr show 2>/dev/null || true)" "$_md_ip")" \
  || fail "the LAN NIC of $_md_name does not resolve (the line above) -- nothing was written"
echo "== dsync v$DANTESYNC_VERSION_PIN on $_md_name ($(hostname 2>/dev/null || true)): $_md_mode, NIC $_md_nic ($_md_ip), grandmaster $_md_gm (issue 1598) =="

if [ "$_md_mode" = apply ]; then
  # --- 1. checks: nothing is written before every one passes ---
  RW_ROOT="$(ro_root_mount_mode "$(findmnt -no OPTIONS / 2>/dev/null || true)")"
  case "$RW_ROOT" in
    rw | ro) ;;   # on a read-only root (issue 1615) every write below opens the window first
    *) fail "the root mount of $_md_name reads neither rw nor ro -- nothing was written" ;;
  esac
  [ "$(uname -m)" = x86_64 ] || fail "$_md_name is no x86_64 box: the pinned dsync asset is linux-amd64 -- nothing was written"
  if [ -e /etc/systemd/system/dantesync.service ] || [ -e /usr/local/bin/dantesync ]; then
    fail "$_md_name still carries dantesync (the pre-1.25 name): retire it first (dantesync-fleet-upgrade.sh) -- nothing was written"
  fi
  if [ -L "$_md_unit" ]; then fail "$_md_unit is a symlink (masked by an operator?) -- nothing was written"; fi
  if ! [[ "$_md_gm" =~ ^[0123456789]+\.[0123456789]+\.[0123456789]+\.[0123456789]+$ ]]; then
    [ -n "$(getent ahostsv4 "$_md_gm" 2>/dev/null || true)" ] \
      || fail "$_md_name cannot resolve the PTP grandmaster $_md_gm -- nothing was written"
  fi
  _md_rel="$(os_release_codename "$(cat /etc/os-release 2>/dev/null || true)" || true)"
  _md_meta="$(appliance_release_value "$_md_rel" time_daemon_meta)" \
    || fail "$_md_name runs Ubuntu '${_md_rel:-<unknown>}', not a release the rig knows ($(appliance_releases)) -- nothing was written"

  # --- 2. the binary first: it needs GitHub, and a download that fails must leave the old clock running ---
  [ -d /etc/dsync ] || { rw_open; mkdir -p /etc/dsync; }
  if [ "$(_md_sha "$_md_bin")" != "$DSYNC_SHA256_LINUX" ]; then
    rw_open
    touch "$_md_pending"
    echo "STEP binary: the pinned release v$DANTESYNC_VERSION_PIN"
    dsync_box_install_pinned
    [ "$(_md_sha "$_md_bin")" = "$DSYNC_SHA256_LINUX" ] \
      || fail "$_md_bin says v$DANTESYNC_VERSION_PIN but is not the pinned release (sha256 $(_md_sha "$_md_bin")): remove it and run this again"
    _md_changed="$_md_changed binary"
  fi

  # --- 3. dsync is the only clock: STEP 17's purge, only when a competing daemon is there ---
  if [ "$(timesync_authority_verdict "$(_md_daemons)")" != ok ]; then
    echo "STEP time-daemons: purge + mask"
    rw_open
    dsync_box_purge_time_daemons "$_md_meta"
    _md_v="$(timesync_authority_verdict "$(_md_daemons)")"
    [ "$_md_v" = ok ] || fail "a competing time daemon is left on $_md_name: $_md_v -- dsync was not started"
    _md_changed="$_md_changed time-daemons"
  fi

  # --- 4. config, unit: written only when they differ ---
  if ! _md_conf_same; then
    rw_open
    touch "$_md_pending"
    echo "STEP config: $_md_conf (gm_allowlist $_md_gm)"
    _md_write "$_md_conf" "$_md_cfg"
    _md_changed="$_md_changed config"
  fi
  if ! _md_unit_same; then
    rw_open
    touch "$_md_pending"
    echo "STEP unit: $_md_unit (--interface $_md_nic)"
    _md_write "$_md_unit" "$(cambox_dsync_unit_text "$_md_nic")"
    _md_changed="$_md_changed unit"
  fi
  if ! systemctl is-enabled --quiet dsync 2>/dev/null; then
    rw_open
    systemctl enable dsync || fail "systemctl enable dsync failed on $_md_name"
    _md_changed="$_md_changed enabled"
  fi
  # the running dsync holds its replaced file open, and the root could not go back to ro
  if [ "$RW_WINDOW" = 1 ]; then
    case "$_md_changed" in *" binary"*)
      if systemctl is-active --quiet dsync 2>/dev/null; then
        systemctl stop dsync || fail "systemctl stop dsync failed on $_md_name"
      fi ;;
    esac
  fi
  rw_close
  # --- 5. restart only for a change (the pending mark survives a run that died before its restart) ---
  if [ -e "$_md_pending" ] || ! systemctl is-active --quiet dsync 2>/dev/null; then
    echo "STEP service: restart dsync"
    systemctl daemon-reload || fail "systemctl daemon-reload failed on $_md_name"
    systemctl restart dsync || fail "systemctl restart dsync failed on $_md_name: journalctl -u dsync -n 20"
    systemctl is-active --quiet dsync || fail "dsync is not active after its restart on $_md_name: journalctl -u dsync -n 20"
    rw_open
    rm -f -- "$_md_pending"
    rw_close
    _md_changed="${_md_changed:- restart}"
  fi
  _md_grade
  [ "$_md_v" = ok ] || fail "dsync on $_md_name is not a good clock after ${_md_wait} s: $_md_v -- the RTC was not written; a cold lock takes ~95 s, read http://127.0.0.1:8898/status on the box and run this again"
  # --- 6. the RTC, from the locked clock only (the 14.12.2026 box booted one hour ahead from it) ---
  if _md_off="$(_md_rtc_off)"; then
    if [ "$_md_off" -gt 2 ] || _md_rtc_local; then
      echo "STEP rtc: $_md_off s off -> the locked clock, in UTC"
      rw_open
      command -v hwclock >/dev/null 2>&1 \
        || DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends util-linux-extra </dev/null \
        || fail "no hwclock on $_md_name and util-linux-extra did not install -- the RTC is still $_md_off s off"
      hwclock --systohc --utc || fail "hwclock --systohc --utc failed on $_md_name"
      rw_close
      _md_changed="$_md_changed rtc"
    fi
  fi
fi

# --- the verify rows (apply ends with them too) ---
_md_bad=0
_md_row() { if [ "$1" = ok ]; then echo "OK: $2"; else echo "FAIL: [issue 1598] $2" >&2; _md_bad=$((_md_bad + 1)); fi; }
if [ ! -x "$_md_bin" ]; then
  _md_row bad "dsync is not installed on $_md_name ($_md_bin)"
elif [ "$(_md_sha "$_md_bin")" = "$DSYNC_SHA256_LINUX" ]; then
  _md_row ok "installed: the pinned dsync v$DANTESYNC_VERSION_PIN (sha256)"
else
  _md_row bad "the installed dsync ($("$_md_bin" --version 2>/dev/null || true)) is not the pin v$DANTESYNC_VERSION_PIN (sha256)"
fi
if _md_conf_same; then _md_row ok "config: gm_allowlist $_md_gm"; else _md_row bad "$_md_conf is not the rig client config (gm_allowlist $_md_gm)"; fi
if _md_unit_same; then _md_row ok "unit: --interface $_md_nic"; else _md_row bad "$_md_unit is not the rig unit bound to $_md_nic"; fi
if systemctl is-enabled --quiet dsync 2>/dev/null; then _md_row ok "enabled"; else _md_row bad "dsync is not enabled (it would not come back after a reboot)"; fi
if systemctl is-active --quiet dsync 2>/dev/null; then _md_row ok "active"; else _md_row bad "dsync is not active"; fi
_md_grade
if [ "$_md_v" = ok ]; then
  _md_row ok "/status: locked, bound to and joined on $_md_nic, offset within ${MEDIABOX_DSYNC_OFFSET_BOUND_US} us"
else
  _md_row bad "/status: $_md_v"
fi
_md_v="$(timesync_authority_verdict "$(_md_daemons)")"
if [ "$_md_v" = ok ]; then _md_row ok "dsync is the only time daemon"; else _md_row bad "another time daemon: $_md_v"; fi
if _md_rtc_local; then
  _md_row bad "the RTC is kept in LOCAL time (/etc/adjtime): the next boot starts hours off"
elif ! _md_off="$(_md_rtc_off)"; then
  echo "NOTE: $_md_rtc is unreadable: the RTC was not checked"
elif [ "$_md_off" -le 60 ]; then
  _md_row ok "RTC: $_md_off s off"
else
  _md_row bad "the RTC is $_md_off s off: the next boot starts with a wrong clock"
fi
[ "$_md_bad" = 0 ] || fail "$_md_bad check(s) failed on $_md_name (above)"
if [ "$_md_mode" = apply ]; then
  _md_changed="${_md_changed# }"
  echo "RESULT-BOX: changed=${_md_changed:-none}"
else
  echo "RESULT-BOX: verify ok"
fi
}
_md_main </dev/null
PROG
}

# mediabox_dsync_box_of ADDR -> the name of the box fact whose MEDIABOX_LAN_IP is ADDR, or whose name is ADDR's
# first label; rc 1 without output when there is none.
mediabox_dsync_box_of() {
  local want="${1-}" f n
  for f in "$_MEDIABOX_DSYNC_LIB"/../mediabox-boxes/*.env; do
    [ -f "$f" ] || continue
    n="${f##*/}"
    n="${n%.env}"
    if [ "$n" = "${want%%.*}" ] || grep -qFx "MEDIABOX_LAN_IP=${want}" "$f"; then printf '%s\n' "$n"; return 0; fi
  done
  return 1
}

# mediabox_dsync_remote_state ADDR -> locked | unlocked | missing: ADDR's dsync /status read from dev1, at most 3
# reads VDISPLAY_READBACK_INTERVAL_S (2 s) apart. `missing` = nothing answers as dsync there.
mediabox_dsync_remote_state() {
  local addr="${1:?address required}" tmp i f state=missing
  tmp="$(mktemp "${TMPDIR:-/tmp}/mediabox-dsync-status.XXXXXX")" || { echo missing; return 0; }
  for i in 1 2 3; do
    if curl -fsS --max-time 5 -o "$tmp" "http://${addr}:8898/status" 2>/dev/null \
      && f="$(dsync_iface_status_fields "$(cat "$tmp")")"; then
      if [ "${f%%$'\t'*}" = true ]; then state=locked; else state=unlocked; fi
    fi
    [ "$state" != locked ] && [ "$i" != 3 ] || break
    sleep "${VDISPLAY_READBACK_INTERVAL_S:-2}"
  done
  rm -f -- "$tmp"
  echo "$state"
}
