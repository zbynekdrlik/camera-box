#!/usr/bin/env bash
# airuleset:script-ok source-only lib (pure functions and the program builder, no top-level statement) -- the
# scripts/lib convention: sourcing runs in the CALLER's shell, so strict mode here would leak.
#
# scripts/lib/mediabox-net.sh -- issue 1598: the network of ONE display media box (the first:
# mediabox-besiedka-snv). The CLI is scripts/mediabox-net.sh. Two netplan files, both 0600 root:
#   /etc/netplan/01-netcfg.yaml     the LAN port, found by its MAC: static address, default route, DNS. The name
#                                   create-usb-linux.sh uses, so the DHCP file of a fresh box is replaced.
#   /etc/netplan/02-dante-leg.yaml  the Dante leg: a tagged VLAN on that port, address only, no gateway, no DNS.
#
# The incident this exists for (15.12.2026): netplan honours the umask. Run under 077 it wrote files that
# systemd-networkd could not read, networkd let the port go, and the box was off the LAN until a rollback. So:
#   umask 022 is set on the box, whatever the caller has;
#   every generated .network/.netdev is read as the user systemd-network BEFORE `netplan apply` (a .link file is
#   udev's, read by root, and root-only on every healthy box: not graded);
#   the change runs in a system unit of its own, never in the ssh session it may cut;
#   a systemd timer restores the PREVIOUS files unless the new network was read back twice in a row;
#   the timer is gone after a power cut, the new files are not: a boot unit, on the disk before the first write
#   and removed with the confirm, puts the previous files back before systemd-networkd starts.
#
# Helpers:
#   mediabox_net_lan_yaml NAME NIC MAC LAN GW DNS   the first file
#   mediabox_net_leg_yaml NAME NIC VLAN DANTE       the second file
#   mediabox_net_nic NETDIR MAC                     the ONE physical interface with that MAC
#   mediabox_net_program MODE NAME RUN MAC LAN GW DNS VLAN DANTE ROLLBACK_S TRIES POLL_S
#                                                   the on-box program (bash, as root); MODE = apply | verify
# Tests: tests/python/test_mediabox_net_1598.py.

mediabox_net_lan_yaml() {
  local name="${1-}" nic="${2-}" mac="${3-}" lan="${4-}" gw="${5-}" dns="${6-}"
  cat <<YAML
# ${name}: the LAN port by its MAC, a fixed address. Written by scripts/mediabox-net.sh (issue 1598) from
# scripts/mediabox-boxes/${name}.env: change the fact, never this file.
network:
  version: 2
  renderer: networkd
  ethernets:
    ${nic}:
      match:
        macaddress: "${mac}"
      dhcp4: false
      addresses: [${lan}]
      routes:
        - to: default
          via: ${gw}
      nameservers:
        addresses: [${dns}]
YAML
}

mediabox_net_leg_yaml() {
  local name="${1-}" nic="${2-}" vlan="${3-}" dante="${4-}"
  cat <<YAML
# ${name}: the Dante leg, tagged VLAN ${vlan} on ${nic}. No gateway and no DNS: the default route stays on ${nic}.
# Written by scripts/mediabox-net.sh (issue 1598) from scripts/mediabox-boxes/${name}.env.
network:
  version: 2
  renderer: networkd
  vlans:
    ${nic}.${vlan}:
      id: ${vlan}
      link: ${nic}
      dhcp4: false
      dhcp6: false
      accept-ra: false
      link-local: []
      addresses: [${dante}]
YAML
}

# mediabox_net_nic NETDIR MAC -> the ONE physical interface (a `device` link under NETDIR = /sys/class/net) with
# that MAC. A VLAN carries its port's MAC but has no `device`. None or two = rc 1 + a named line.
mediabox_net_nic() {
  local net="${1-}" mac="${2-}" d found="" n=0
  for d in "$net"/*; do
    [ -e "$d/device" ] || continue
    [ "$(cat "$d/address" 2>/dev/null)" = "$mac" ] || continue
    found="${found:+$found }${d##*/}"
    n=$((n + 1))
  done
  if [ "$n" = 0 ]; then echo "mediabox_net_nic: no physical interface has the MAC ${mac}: another box, or a changed port" >&2; return 1; fi
  if [ "$n" != 1 ]; then echo "mediabox_net_nic: more than one interface has the MAC ${mac} (${found})" >&2; return 1; fi
  printf '%s\n' "$found"
}

mediabox_net_program() {
  local mode="${1-}" name="${2-}" run="${3-}" mac="${4-}" lan="${5-}" gw="${6-}" dns="${7-}" vlan="${8-}" dante="${9-}"
  local rollback="${10-}" tries="${11-}" poll="${12-}" v
  case "$mode" in apply | verify) ;; *) echo "mediabox-net: mode '${mode}' is neither apply nor verify" >&2; return 1 ;; esac
  [[ "$run" =~ ^[0123456789abcdefghijklmnopqrstuvwxyz-]+$ ]] || { echo "mediabox-net: run id '${run}'" >&2; return 1; }
  for v in "$rollback" "$tries" "$poll"; do
    [[ "$v" =~ ^(0|[123456789][0123456789]{0,3})$ ]] || { echo "mediabox-net: '${v}' is no count or seconds" >&2; return 1; }
  done
  if [ -z "$mac" ] || [ -z "$lan" ] || [ -z "$gw" ] || [ -z "$dns" ]; then
    echo "mediabox-net: the network facts of ${name} are incomplete" >&2
    return 1
  fi
  case "${vlan:+v}${dante:+d}" in "" | vd) ;; *) echo "mediabox-net: a Dante leg needs both its VLAN and its address" >&2; return 1 ;; esac
  cat <<'PROG'
# scripts/lib/mediabox-net.sh (issue 1598): the network of this media box, run as root.
_mn_main() {
set -euo pipefail
umask 022   # netplan honours it: under 077 systemd-networkd cannot read what netplan generates
PROG
  printf '%s=%q\n' _mn_mode "$mode" _mn_name "$name" _mn_run "$run" _mn_mac "$mac" _mn_lan "$lan" _mn_gw "$gw" \
    _mn_dns "$dns" _mn_vlan "$vlan" _mn_dante "$dante" _mn_rollback_s "$rollback" _mn_tries "$tries" _mn_poll "$poll"
  declare -f mediabox_net_lan_yaml mediabox_net_leg_yaml mediabox_net_nic
  cat <<'PROG'
_mn_mode="${1:-$_mn_mode}"   # the program calls its own copy as: job | job-run | rollback | boot
_mn_etc=/etc/netplan
_mn_gen=/run/systemd/network
_mn_st=/var/lib/mediabox-net
_mn_timer=mediabox-net-rollback
_mn_boot=mediabox-net-boot-rollback.service   # there = a change is not confirmed
_mn_units=/etc/systemd/system
_mn_files="01-netcfg.yaml 02-dante-leg.yaml"
fail() { echo "FAIL: [issue 1598] $*" >&2; exit 1; }

# --- the files ---
_mn_want() {   # the wanted text of one file; empty = the file must not exist
  case "$1" in
    01-*) mediabox_net_lan_yaml "$_mn_name" "$_mn_nic" "$_mn_mac" "$_mn_lan" "$_mn_gw" "$_mn_dns" ;;
    02-*) if [ -n "$_mn_vlan" ]; then mediabox_net_leg_yaml "$_mn_name" "$_mn_nic" "$_mn_vlan" "$_mn_dante"; fi ;;
  esac
}
_mn_same() {   # the same netplan meaning; comments and layout do not count
  local want
  want="$(_mn_want "$1")"
  if [ -z "$want" ]; then [ ! -e "$_mn_etc/$1" ]; return; fi
  [ -f "$_mn_etc/$1" ] || return 1
  python3 -c '
import sys, yaml
sys.exit(0 if yaml.safe_load(open(sys.argv[1]).read()) == yaml.safe_load(sys.argv[2]) else 1)
' "$_mn_etc/$1" "$want" 2>/dev/null
}
_mn_foreign() {   # netplan merges every *.yaml it finds: one that is not ours is named, never merged with
  local f
  for f in "$_mn_etc"/*.yaml /run/netplan/*.yaml /lib/netplan/*.yaml; do
    [ -e "$f" ] || continue
    case "$f" in "$_mn_etc/01-netcfg.yaml" | "$_mn_etc/02-dante-leg.yaml") ;; *) echo "$f" ;; esac
  done
}
_mn_put() {   # FILE < text: 0600, through a name netplan does not read
  local tmp
  tmp="$(mktemp "$_mn_etc/.$1.XXXXXX")" || return 1
  if cat >"$tmp" && chmod 0600 "$tmp" && mv -f "$tmp" "$_mn_etc/$1"; then return 0; fi
  rm -f -- "$tmp"
  return 1
}
_mn_restore() {   # the previous files, exactly: one that did not exist is removed
  local f rc=0
  [ -e "$_mn_st/prev/complete" ] || { echo "no complete backup in $_mn_st/prev"; return 1; }
  for f in $_mn_files; do
    if [ -e "$_mn_st/prev/$f" ]; then _mn_put "$f" <"$_mn_st/prev/$f" || rc=1; else rm -f -- "$_mn_etc/$f" || rc=1; fi
  done
  return "$rc"
}

# --- the boot rollback: the half of the rollback that survives a power cut ---
_mn_sync() { sync -f "$_mn_st" "$_mn_etc" "$_mn_units"; }
_mn_pending() { [ -e "$_mn_units/$_mn_boot" ] || [ -L "$_mn_units/multi-user.target.wants/$_mn_boot" ]; }
_mn_boot_id() { cat /proc/sys/kernel/random/boot_id; }
# Before networkd, so the same boot comes up on the previous files. netplan's generator has read the new ones by
# then, so the unit generates again. netplan-configure is the boot step of netplan 1.2 and later.
_mn_boot_arm() {
  _mn_boot_id >"$_mn_st/armed-boot" || return 1
  cat >"$_mn_units/$_mn_boot" <<UNIT || return 1
[Unit]
Description=Put the previous network files back: the last change was not confirmed (issue 1598)
DefaultDependencies=no
RequiresMountsFor=$_mn_st $_mn_etc
After=local-fs.target systemd-remount-fs.service
Wants=network-pre.target
Before=network-pre.target systemd-networkd.service netplan-configure.service
Conflicts=shutdown.target
Before=shutdown.target

[Service]
Type=oneshot
ExecStart=/bin/bash $_mn_st/program boot
TimeoutStartSec=60

[Install]
WantedBy=multi-user.target
UNIT
  _mn_sync || return 1   # the backup, the program and the unit, before anything points at them
  if [ ! -L "$_mn_units/multi-user.target.wants/$_mn_boot" ]; then systemctl --quiet enable "$_mn_boot" || return 1; fi
  _mn_sync
}
_mn_boot_disarm() {   # only after a sync of what it protected
  _mn_sync || return 1
  rm -f -- "$_mn_units/multi-user.target.wants/$_mn_boot" "$_mn_units/$_mn_boot" || return 1
  _mn_sync || return 1
  # a reload in the middle of the boot is not needed: the files are gone
  if [ "$_mn_mode" != boot ]; then systemctl daemon-reload || true; fi
}

# --- what each check says: nothing = in order ---
_mn_unreadable() {
  local f n=0
  for f in "$_mn_gen"/*.network "$_mn_gen"/*.netdev; do
    [ -e "$f" ] || continue
    n=$((n + 1))
    runuser -u systemd-network -- test -r "$f" || echo "systemd-network cannot read $f"
  done
  [ "$n" != 0 ] || echo "netplan generated no file in $_mn_gen"
}
_mn_addr() {   # DEV WANT: exactly that one address
  local idx dev fam cidr got=""
  while read -r idx dev fam cidr _; do
    [ -n "$idx" ] && [ "$fam" = inet ] || continue
    got="${got:+$got }$cidr"
  done <<<"$(ip -o -4 addr show dev "$1" scope global 2>/dev/null || true)"
  [ "$got" = "$2" ] || echo "$1 carries ${got:-no address}, want $2 only"
}
_mn_vlan_link() {
  case "$(ip -d -o link show dev "$_mn_leg" 2>/dev/null || true) " in
    *" $_mn_leg@$_mn_nic: "*" id $_mn_vlan "*) ;;
    *) echo "$_mn_leg is not the tagged VLAN $_mn_vlan on $_mn_nic" ;;
  esac
}
_mn_default() {
  local line n=0
  while read -r line; do
    [ -n "$line" ] || continue
    n=$((n + 1))
    case "$line " in "default via $_mn_gw dev $_mn_nic "*) ;; *) echo "a default route that is not via $_mn_gw on $_mn_nic: $line" ;; esac
  done <<<"$(ip -4 route show default 2>/dev/null || true)"
  [ "$n" != 0 ] || echo "no default route"
  if [ -n "$_mn_leg" ]; then
    line="$(ip -6 route show default dev "$_mn_leg" 2>/dev/null || true)"
    [ -z "$line" ] || echo "an IPv6 default route on the Dante leg: $line"
  fi
}
_mn_ping() { ping -n -q -c 1 -W 1 "$_mn_gw" >/dev/null 2>&1 || echo "the gateway $_mn_gw does not answer a ping"; }
_mn_resolver() {
  local out
  out="$(resolvectl dns "$_mn_nic" 2>/dev/null)" || { echo "resolvectl names no DNS server for $_mn_nic"; return 0; }
  case "${out#*:} " in *" $_mn_dns "*) ;; *) echo "the DNS server of $_mn_nic is not $_mn_dns: $out" ;; esac
}
_mn_leg_bare() {   # no gateway and no DNS on the Dante leg, in its file and live
  local f="$_mn_gen/10-netplan-$_mn_leg.network" out
  if [ ! -e "$f" ]; then echo "netplan generated no $f"; fi
  if grep -qE '^(Gateway|DNS)=' "$f" 2>/dev/null; then echo "$f names a gateway or a DNS server"; fi
  out="$(resolvectl dns "$_mn_leg" 2>/dev/null || true)"
  out="${out#*:}"
  [ -z "${out// /}" ] || echo "the Dante leg has a DNS server:$out"
}
_mn_network() {   # every live check; nothing = this is the wanted network
  _mn_unreadable
  _mn_addr "$_mn_nic" "$_mn_lan"
  if [ -n "$_mn_leg" ]; then _mn_vlan_link; _mn_addr "$_mn_leg" "$_mn_dante"; _mn_leg_bare; fi
  _mn_default
  _mn_resolver
  _mn_ping
}
_mn_bad=0
_mn_row() {   # TEXT PROBLEMS
  local line
  if [ -z "$2" ]; then echo "OK: $1"; return 0; fi
  while read -r line; do echo "FAIL: [issue 1598] $line" >&2; _mn_bad=$((_mn_bad + 1)); done <<<"$2"
}
_mn_rows() {
  local f p=""
  for f in $_mn_files; do
    if ! _mn_same "$f"; then p="$p${p:+$'\n'}$_mn_etc/$f is not what the facts of $_mn_name say"
    elif [ -e "$_mn_etc/$f" ] && [ "$(stat -c %a "$_mn_etc/$f")" != 600 ]; then p="$p${p:+$'\n'}$_mn_etc/$f is not 0600"; fi
  done
  _mn_row "files: what the facts say, 0600" "$p"
  p=""
  for f in $(_mn_foreign); do p="$p${p:+$'\n'}netplan also reads $f"; done
  _mn_row "no other netplan file" "$p"
  _mn_row "generated files: readable by systemd-network" "$(_mn_unreadable)"
  _mn_row "LAN: $_mn_lan on $_mn_nic" "$(_mn_addr "$_mn_nic" "$_mn_lan")"
  if [ -n "$_mn_leg" ]; then
    _mn_row "Dante leg: $_mn_dante on $_mn_leg" "$(_mn_vlan_link; _mn_addr "$_mn_leg" "$_mn_dante")"
    _mn_row "Dante leg: no gateway, no DNS" "$(_mn_leg_bare)"
  fi
  _mn_row "default route: only via $_mn_gw on $_mn_nic" "$(_mn_default)"
  _mn_row "DNS: $_mn_dns on $_mn_nic" "$(_mn_resolver)"
  _mn_row "gateway $_mn_gw answers" "$(_mn_ping)"
  if _mn_armed; then p="a rollback is still armed ($_mn_timer.timer): the last apply was not confirmed"; else p=""; fi
  if _mn_pending; then p="$p${p:+$'\n'}$_mn_boot is installed: an apply was never confirmed (run --apply, it finishes it)"; fi
  _mn_row "no rollback is armed" "$p"
}
_mn_armed() { systemctl is-active --quiet "$_mn_timer.timer" 2>/dev/null; }
_mn_generate() { timeout 15 netplan generate; }

# --- the rollback: what the timer runs, and the boot unit after a power cut. One lock decides between it and
# the confirm ---
if [ "$_mn_mode" = rollback ] || [ "$_mn_mode" = boot ]; then
  if [ "$_mn_mode" = boot ] && [ "$(_mn_boot_id)" = "$(cat "$_mn_st/armed-boot" 2>/dev/null || true)" ]; then
    echo "armed in this very boot: the timer decides"
    return 0
  fi
  _mn_log="$_mn_st/.rollback.$_mn_run"
  _mn_state=restored
  {
    exec 8>"$_mn_st/decide.lock"
    flock 8
    if [ -e "$_mn_st/confirmed" ]; then
      _mn_state=not-needed
    else
      : >"$_mn_st/rolled-back"
      if [ "$_mn_mode" = boot ]; then
        echo "the box restarted before the new network was confirmed: the previous files are put back"
      else
        echo "the new network was not confirmed within $_mn_rollback_s s: the previous files are put back"
      fi
      _mn_restore || _mn_state=failed
      _mn_generate || _mn_state=failed
      # at boot networkd starts after this and reads the new result by itself
      if [ "$_mn_mode" = rollback ] || systemctl is-active --quiet systemd-networkd.service 2>/dev/null; then
        _mn_unreadable
        timeout 60 netplan apply || _mn_state=failed
      fi
    fi
    # a failed restore keeps the boot unit: the next boot tries again and --verify names it
    if [ "$_mn_state" != failed ] && _mn_pending; then _mn_boot_disarm || echo "NOTE: $_mn_boot could not be removed"; fi
    flock -u 8
    echo "ROLLBACK-STATE $_mn_state"
  } >"$_mn_log" 2>&1
  mv -f "$_mn_log" "$_mn_st/rollback.$_mn_run"
  [ "$_mn_state" != failed ]
  return
fi

# --- the job's wrapper: whatever ends the job, its report says in which state the box is ---
if [ "$_mn_mode" = job ]; then
  _mn_log="$_mn_st/.result.$_mn_run"
  bash "$0" job-run >"$_mn_log" 2>&1 || echo "the job ended with rc $?" >>"$_mn_log"
  if ! grep -q '^JOB-STATE ' "$_mn_log"; then
    if _mn_armed; then echo "JOB-STATE armed" >>"$_mn_log"; else echo "JOB-STATE stopped" >>"$_mn_log"; fi
  fi
  mv -f "$_mn_log" "$_mn_st/result.$_mn_run"
  return 0
fi

# --- checks: nothing is written before every one passes ---
[ "$(id -u)" = 0 ] || fail "the program must run as root on $_mn_name -- nothing was written"
for _mn_t in netplan ip ping runuser resolvectl systemctl systemd-run flock timeout sync python3; do
  command -v "$_mn_t" >/dev/null 2>&1 || fail "no $_mn_t on $_mn_name -- nothing was written"
done
python3 -c 'import yaml' 2>/dev/null || fail "no python3-yaml on $_mn_name (netplan.io brings it) -- nothing was written"
_mn_nic="$(mediabox_net_nic /sys/class/net "$_mn_mac")" || fail "the LAN port of $_mn_name does not resolve (the line above) -- nothing was written"
_mn_leg=""
if [ -n "$_mn_vlan" ]; then
  _mn_leg="$_mn_nic.$_mn_vlan"
  [ "${#_mn_leg}" -le 15 ] || fail "$_mn_leg is too long for an interface name -- nothing was written"
fi

# --- the change itself, in its own system unit ---
if [ "$_mn_mode" = job-run ]; then
  _mn_stop() {   # before the apply: the running network was never touched
    echo "$1"
    if [ -n "$_mn_resume" ]; then   # the running network is the unconfirmed one: only the rollback ends that
      echo "the rollback stays armed and restores the last confirmed files"
      echo "JOB-STATE armed"
    elif _mn_restore && _mn_generate && _mn_boot_disarm; then
      _mn_unreadable
      systemctl stop "$_mn_timer.timer" || true
      echo "the previous files are back, netplan apply was not run"
      echo "JOB-STATE stopped"
    else
      echo "restoring the previous files failed: the rollback stays armed"
      echo "JOB-STATE armed"
    fi
    exit 1
  }
  _mn_unarmed() {   # before the first write
    if [ -z "$_mn_resume" ]; then _mn_boot_disarm || echo "NOTE: $_mn_boot could not be removed"; fi
    fail "$1 -- nothing was written"
  }
  _mn_resume=""
  if _mn_pending; then _mn_resume=1; fi   # its backup holds the last confirmed files: /etc/netplan does not
  rm -f -- "$_mn_st/confirmed" "$_mn_st/rolled-back"
  if [ -z "$_mn_resume" ]; then
    rm -rf -- "$_mn_st/prev"
    install -d -m 0700 "$_mn_st/prev"
  elif [ ! -e "$_mn_st/prev/complete" ]; then
    fail "an unconfirmed change, and no complete backup in $_mn_st/prev -- nothing was written"
  fi
  _mn_changed=""
  for _mn_f in $_mn_files; do
    if [ -z "$_mn_resume" ] && [ -e "$_mn_etc/$_mn_f" ]; then cp -p -- "$_mn_etc/$_mn_f" "$_mn_st/prev/$_mn_f"; fi
    _mn_same "$_mn_f" || _mn_changed="$_mn_changed $_mn_f"
  done
  : >"$_mn_st/prev/complete"
  _mn_boot_arm || _mn_unarmed "the boot rollback could not be installed"
  # AccuracySec: a timer may otherwise fire a minute late, with the box off the LAN
  systemd-run --quiet --collect --unit="$_mn_timer" --on-active="$_mn_rollback_s" --timer-property=AccuracySec=1s \
    /bin/bash "$_mn_st/program" rollback \
    || _mn_unarmed "the rollback could not be armed"
  _mn_armed || _mn_unarmed "the rollback timer is not active"
  echo "rollback armed: ${_mn_rollback_s} s"
  for _mn_f in $_mn_changed; do
    _mn_w="$(_mn_want "$_mn_f")"
    if [ -n "$_mn_w" ]; then
      printf '%s\n' "$_mn_w" | _mn_put "$_mn_f" || _mn_stop "writing $_mn_etc/$_mn_f failed"
    else
      rm -f -- "$_mn_etc/$_mn_f" || _mn_stop "removing $_mn_etc/$_mn_f failed"
    fi
  done
  _mn_generate || _mn_stop "netplan generate refused the new files"
  _mn_p="$(_mn_unreadable)"
  [ -z "$_mn_p" ] || _mn_stop "$_mn_p"
  timeout 45 netplan apply || echo "netplan apply ended with rc $? (the read-back decides)"
  _mn_good=0
  for ((_mn_i = 0; _mn_i < _mn_tries; _mn_i++)); do
    _mn_p="$(_mn_network)"
    if [ -z "$_mn_p" ]; then _mn_good=$((_mn_good + 1)); else _mn_good=0; fi
    [ "$_mn_good" -lt 2 ] || break
    sleep "$_mn_poll"
  done
  if [ "$_mn_good" -lt 2 ]; then
    printf '%s\n' "${_mn_p:-the network did not hold two reads in a row}"
    echo "the new network is not the wanted one: the rollback stays armed and restores the previous files"
    echo "JOB-STATE armed"
    exit 1
  fi
  exec 8>"$_mn_st/decide.lock"
  flock 8
  if [ -e "$_mn_st/rolled-back" ]; then
    echo "the rollback fired first"
    echo "JOB-STATE armed"
    exit 1
  fi
  _mn_sync || echo "NOTE: sync failed"   # the new files first: the confirm must never outlive them
  : >"$_mn_st/confirmed"
  _mn_boot_disarm || echo "NOTE: $_mn_boot could not be removed; it finds the confirm and does nothing"
  flock -u 8
  systemctl stop "$_mn_timer.timer" || echo "NOTE: $_mn_timer.timer did not stop; it finds the confirm and does nothing"
  echo "JOB-STATE confirmed"
  _mn_changed="${_mn_changed# }"
  echo "RESULT-BOX: changed=${_mn_changed:-unconfirmed-change}"
  exit 0
fi

echo "== network of $_mn_name ($(cat /proc/sys/kernel/hostname 2>/dev/null || true)): $_mn_mode, LAN $_mn_lan on $_mn_nic, Dante leg ${_mn_dante:-none} (issue 1598) =="
if [ "$_mn_mode" = verify ]; then
  _mn_rows
  [ "$_mn_bad" = 0 ] || fail "$_mn_bad check(s) failed on $_mn_name (above)"
  echo "RESULT-BOX: verify ok"
  return 0
fi

# the change, its rollback and its boot unit write /etc and /var over minutes, also after a lost link: no window fits
case "$(findmnt -no OPTIONS / 2>/dev/null || true)" in ro | ro,*)
  fail "the system disk of $_mn_name is read-only (issue 1615): \`mount -o remount,rw /\` there first, run this again, restart the box after the change is confirmed -- nothing was written" ;;
esac
systemctl is-active --quiet systemd-networkd.service 2>/dev/null || fail "systemd-networkd does not run on $_mn_name -- nothing was written"
_mn_p="$(_mn_foreign)"
[ -z "$_mn_p" ] || fail "netplan on $_mn_name also reads ${_mn_p//$'\n'/ }: remove it first, it would be merged -- nothing was written"
if _mn_armed; then fail "a rollback of an earlier apply is still armed on $_mn_name: wait until it has fired -- nothing was written"; fi
for _mn_t in mediabox-net-apply "$_mn_timer"; do
  if systemctl is-active --quiet "$_mn_t.service" 2>/dev/null; then fail "$_mn_t.service still runs on $_mn_name: wait for it -- nothing was written"; fi
done
_mn_left=""
if _mn_pending && [ -e "$_mn_st/confirmed" ]; then   # confirmed, only its unit stayed
  _mn_boot_disarm || fail "$_mn_boot of a confirmed change could not be removed"
  _mn_left=leftover-unit
fi
_mn_changed=""
for _mn_f in $_mn_files; do _mn_same "$_mn_f" || _mn_changed="$_mn_changed $_mn_f"; done
if _mn_pending; then
  echo "an earlier apply was never confirmed: this one finishes it, with the rollback to the files before it"
elif [ -z "$_mn_changed" ]; then
  _mn_changed="$_mn_left"
  for _mn_f in $_mn_files; do
    if [ -e "$_mn_etc/$_mn_f" ] && [ "$(stat -c %a "$_mn_etc/$_mn_f")" != 600 ]; then
      chmod 0600 "$_mn_etc/$_mn_f"
      _mn_changed=mode
    fi
  done
  _mn_rows
  [ "$_mn_bad" = 0 ] || fail "the files of $_mn_name are right, but $_mn_bad live check(s) fail (above): netplan was not run"
  echo "RESULT-BOX: changed=${_mn_changed:-none}"
  return 0
fi
mkdir -p "$_mn_st"
exec 9>"$_mn_st/run.lock"
flock -n 9 || fail "another apply starts on $_mn_name right now -- nothing was written"
rm -f -- "$_mn_st"/result.* "$_mn_st"/rollback.* "$_mn_st"/.result.* "$_mn_st"/.rollback.*
install -m 0700 "$0" "$_mn_st/program"
systemctl reset-failed "$_mn_timer.service" mediabox-net-apply.service 2>/dev/null || true
systemd-run --quiet --collect --unit=mediabox-net-apply /bin/bash "$_mn_st/program" job 9>&- \
  || fail "the apply unit did not start on $_mn_name -- nothing was written"
echo "STARTED $_mn_run"
}
_mn_main "$@" </dev/null
PROG
}
