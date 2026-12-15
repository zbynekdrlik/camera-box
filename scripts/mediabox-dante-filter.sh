#!/usr/bin/env bash
# scripts/mediabox-dante-filter.sh -- issue 1598 (dstack issue 609): the Dante leg of ONE display media box.
set -euo pipefail
#
#   scripts/mediabox-dante-filter.sh --plan|--apply|--verify --box NAME [--user USER]
#
# A box with a Dante leg runs dstack's generic Dante-leg filter, and avahi leaves that leg alone (dstack's
# two-networks standard, issue 155 there): no NDI source is announced, heard or reachable on the Dante network.
# This is the OBS boxes' own code (scripts/lib/strih-dante-leg-filter.sh, the pin scripts/dstack-leg-filter.pin),
# run on a box of scripts/mediabox-boxes/ whose facts carry MEDIABOX_DANTE_VLAN. A cambox and an OBS box are
# refused: an OBS box gets it from setup-strih.sh step 13.
#
# --apply   the pinned files, the boot unit, the live tables read back, avahi's deny-interfaces, avahi restarted
#           when its running copy is older than the file (a display box sends no NDI), then the rows of --verify.
#           Run again: changes nothing.
# --verify  the rows only, writes nothing. --plan prints what would run, contacts nothing.
# A box without a Dante leg: exit 0, nothing to filter. Exit: 0 ok, 1 not in order, 2 usage, 3 could not look.
#
# Env: BOX_PW (login + sudo password, default newlevel), SSH_TIMEOUT (5). Exit: 0 ok, 1 failed, 2 usage or a
# refused box.

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
die() { echo "ERROR: $*" >&2; exit 2; }

ACTION="" BOX="" LOGIN=newlevel
while [ "$#" -gt 0 ]; do
  case "$1" in
    --plan | --apply | --verify)
      [ -z "$ACTION" ] || die "give one of --plan, --apply, --verify"
      ACTION="${1#--}" ;;
    --box | --user)
      [ "$#" -ge 2 ] || die "$1 needs a value"
      case "$1" in --box) BOX="$2" ;; --user) LOGIN="$2" ;; esac
      shift ;;
    -h | --help) sed -n '5,21p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) die "unknown argument '$1'" ;;
  esac
  shift
done
[ -n "$ACTION" ] || die "give one of --plan, --apply, --verify"
[[ "$BOX" =~ ^[abcdefghijklmnopqrstuvwxyz0123456789-]+$ ]] || die "--box takes a name of scripts/mediabox-boxes/, got '$BOX'"
[[ "$LOGIN" =~ ^[abcdefghijklmnopqrstuvwxyz_][abcdefghijklmnopqrstuvwxyz0123456789_-]*$ ]] || die "--user '$LOGIN' is no login name"
[ -f "$HERE/mediabox-boxes/$BOX.env" ] || die "no box fact scripts/mediabox-boxes/$BOX.env -- write it first"
SERVICES="$(python3 "$HERE/mediabox_manifest.py" --box "$BOX" --print services | python3 -c '
import json, sys
print(" ".join(s["id"] for s in json.load(sys.stdin)["services"]))')" || die "the facts of $BOX do not load (above)"
case " $SERVICES " in
  *" camera-box "*) die "$BOX is a cambox: it has no Dante leg" ;;
  *" obs "*) die "$BOX is an OBS box: setup-strih.sh step 13 filters its Dante leg" ;;
esac
FACTS="$(python3 "$HERE/mediabox_manifest.py" --box "$BOX" --print net | python3 -c '
import json, sys
n = json.load(sys.stdin)
print("|".join(str(n[k] or "") for k in ("mac", "lan", "dante_vlan")))')" || die "no network facts for $BOX (above)"
IFS='|' read -r MAC LAN VLAN <<<"$FACTS"
[ -n "$VLAN" ] || { echo "RESULT: $BOX has no Dante leg in its facts (MEDIABOX_DANTE_VLAN): nothing to filter"; exit 0; }
TARGET="${LOGIN}@${LAN%/*}"

# what runs on the box as root: DIR = the copied tree
# shellcheck disable=SC2016 # expands on the box
ON_BOX='set -euo pipefail
dir="$1" mode="$2" mac="$3" vlan="$4" box="$5"
cd "$dir"
. scripts/lib/strih-vban-leg.sh
. scripts/lib/strih-dante-leg-filter.sh
. scripts/lib/mediabox-net.sh
export STRIH_DANTE_LEG_ROOT="$dir" STRIH_DANTE_LEG_RERUN="scripts/mediabox-dante-filter.sh --apply --box $box"
[ "$(id -u)" = 0 ] || { echo "FAIL: this must run as root on $box" >&2; exit 1; }
leg="$(mediabox_net_nic "${MEDIABOX_SYS_NET:-/sys/class/net}" "$mac").$vlan"
ip link show dev "$leg" >/dev/null 2>&1 || { echo "FAIL: no interface $leg on $box: scripts/mediabox-net.sh --apply --box $box first" >&2; exit 1; }
if [ "$mode" = apply ]; then
  command -v nft >/dev/null 2>&1 || { echo "FAIL: no nft on $box (apt-get install nftables)" >&2; exit 1; }
  strih_dante_leg_filter_apply "$leg"
  conf="$(_strih_dante_avahi_conf)"
  ts="$(systemctl show -p ActiveEnterTimestamp --value --timestamp=unix avahi-daemon.service 2>/dev/null || true)"
  ts="${ts#@}"
  # <=: a start within the second of the write may have read the old file
  if [ -f "$conf" ] && [[ "$ts" =~ ^[0123456789]+$ ]] && [ "$ts" -le "$(stat -c %Y "$conf")" ]; then
    sleep 1
    systemctl restart avahi-daemon.service
    echo "  avahi-daemon restarted: it leaves $leg alone"
  fi
fi
n=0
ok() { echo "OK: $*"; }
note() { echo "NOTE: $*"; }
bad() { echo "FAIL: $*" >&2; n=$((n + 1)); }
strih_dante_leg_filter_grade "$leg"
[ "$n" = 0 ] || { echo "FAIL: $n check(s) failed on $box" >&2; exit 1; }
echo "RESULT-BOX: ok $leg"'

if [ "$ACTION" = plan ]; then
  echo "PLAN: $BOX ($TARGET): dstack's Dante-leg filter on the VLAN $VLAN leg of the port $MAC, avahi off that leg"
  sed 's/^/  /' "$HERE/dstack-leg-filter.pin"
  echo "RESULT: plan only -- nothing was run and $BOX was not contacted"
  exit 0
fi

command -v sshpass >/dev/null 2>&1 || die "sshpass is required"
# shellcheck source=scripts/lib/strih-dante-leg-filter.sh
. "$HERE/lib/strih-dante-leg-filter.sh"
ROOT="${HERE%/*}"
REL="$(strih_dante_leg_filter_ensure "$ROOT")" || { echo "RESULT: FAILED -- the pinned files could not be fetched; $BOX was not contacted" >&2; exit 3; }
BOX_PW="${BOX_PW:-newlevel}"
SSH_OPTS=(-o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o LogLevel=ERROR
  -o ConnectTimeout="${SSH_TIMEOUT:-5}" -o ServerAliveInterval=5 -o ServerAliveCountMax=6)
box_ssh() { SSHPASS="$BOX_PW" sshpass -e ssh "${SSH_OPTS[@]}" "$TARGET" "$@"; }
WORK="$(mktemp -d)" RD=""
cleanup() {
  rm -rf -- "$WORK"
  [ -z "$RD" ] || box_ssh "rm -rf -- $RD" </dev/null >/dev/null 2>&1 || echo "WARNING: could not remove $RD on $BOX" >&2
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
mkdir -p "$WORK/scripts/lib" "$WORK/dstack-release/${REL##*/}"
cp "$HERE/dstack-leg-filter.pin" "$WORK/scripts/"
# one full name each: the helper bundle's scan (mediabox_helpers.py) reads them
cp "$HERE/lib/strih-dante-leg-filter.sh" "$HERE/lib/strih-vban-leg.sh" "$HERE/lib/strih-vban-leg-move.sh" \
  "$HERE/lib/dstack-pinned.sh" "$HERE/lib/mediabox-net.sh" "$WORK/scripts/lib/"
cp "$REL"/*.nft "$WORK/dstack-release/${REL##*/}/"
printf '%s\n' "$ON_BOX" >"$WORK/run.sh"
# shellcheck disable=SC2016 # expands on the box
RD="$(tar -C "$WORK" -cf - . | box_ssh 'd="$(mktemp -d /tmp/mediabox-dante.XXXXXX)" && tar -C "$d" --no-same-owner -xf - && printf "%s\n" "$d"')" \
  || { RD=""; echo "RESULT: FAILED -- $TARGET is unreachable over ssh or the files could not be copied; nothing was changed" >&2; exit 3; }
[[ "$RD" =~ ^/tmp/mediabox-dante\.[ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789]+$ ]] \
  || { echo "RESULT: FAILED -- $BOX answered '$RD' for the copied directory; nothing was changed" >&2; RD=""; exit 3; }
rc=0
if [ "$LOGIN" = root ]; then
  box_ssh "bash $RD/run.sh $RD $ACTION $MAC $VLAN $BOX" </dev/null || rc=$?
else
  printf '%s\n' "$BOX_PW" | box_ssh "sudo -S -p \"\" bash $RD/run.sh $RD $ACTION $MAC $VLAN $BOX" || rc=$?
fi
if [ "$rc" = 255 ]; then
  echo "RESULT: FAILED -- the ssh to $BOX was lost, its Dante leg was not read; run this again" >&2
  exit 3
fi
if [ "$rc" != 0 ]; then
  echo "RESULT: FAILED -- the Dante leg of $BOX is not in order (rc $rc, the lines above); --apply can be run again" >&2
  exit 1
fi
echo "RESULT: the Dante leg of $BOX is filtered and avahi leaves it alone"
