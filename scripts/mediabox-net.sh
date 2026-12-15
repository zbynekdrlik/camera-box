#!/usr/bin/env bash
# scripts/mediabox-net.sh -- issue 1598: write or verify the network of ONE display media box (header below).
set -euo pipefail
#
#   scripts/mediabox-net.sh --plan|--apply|--verify --box NAME [--at ADDR] [--user USER]
#
# NAME is a box of scripts/mediabox-boxes/ that carries network facts (MEDIABOX_LAN_MAC ..., e.g.
# mediabox-besiedka-snv): a fixed LAN address on the port with that MAC, and its Dante leg as a tagged VLAN.
# A cambox (setup-device.sh) and an OBS box (setup-strih.sh) have their own path and are refused.
#
# --apply   equal files: changed=none, netplan is not run. Else a system unit on the box arms a rollback to the
#           previous files (120 s), writes the files 0600, generates under umask 022, checks that
#           systemd-network can read every generated file (else restore + stop, nothing applied), applies, and
#           cancels the rollback only after the addresses, the default route, DNS and a gateway ping read back
#           twice. A boot unit does the same rollback after a power cut before the confirm; an apply that finds
#           one finishes that change. This side only polls the unit's report: a dropped ssh session changes nothing.
#           --at ADDR: the address a fresh box answers on now (its DHCP lease), for the first run.
# --verify  the rows only, writes nothing: files, generated files, addresses, the only default route, no gateway
#           and no DNS on the Dante leg, the gateway, no unconfirmed change.
# --plan    prints the on-box program, contacts nothing.
#
# Env: BOX_PW (login + sudo password, default newlevel), SSH_TIMEOUT (5), MEDIABOX_NET_WAIT_S (how long to wait
# for the report, default 240), MEDIABOX_NET_POLL_S (3). Exit: 0 ok, 1 failed, 2 usage or a refused box.

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=scripts/lib/mediabox-net.sh
. "$HERE/lib/mediabox-net.sh"
ROLLBACK_S=120

die() { echo "ERROR: $*" >&2; exit 2; }

ACTION="" BOX="" AT="" LOGIN=newlevel
while [ "$#" -gt 0 ]; do
  case "$1" in
    --plan | --apply | --verify)
      [ -z "$ACTION" ] || die "give one of --plan, --apply, --verify"
      ACTION="${1#--}" ;;
    --box | --at | --user)
      [ "$#" -ge 2 ] || die "$1 needs a value"
      case "$1" in --box) BOX="$2" ;; --at) AT="$2" ;; --user) LOGIN="$2" ;; esac
      shift ;;
    -h | --help) sed -n '5,23p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) die "unknown argument '$1'" ;;
  esac
  shift
done
[ -n "$ACTION" ] || die "give one of --plan, --apply, --verify"
[[ "$BOX" =~ ^[abcdefghijklmnopqrstuvwxyz0123456789-]+$ ]] || die "--box takes a name of scripts/mediabox-boxes/, got '$BOX'"
[[ "$LOGIN" =~ ^[abcdefghijklmnopqrstuvwxyz_][abcdefghijklmnopqrstuvwxyz0123456789_-]*$ ]] || die "--user '$LOGIN' is no login name"
if [ -n "$AT" ]; then
  [ "$ACTION" != verify ] || die "--at goes with --apply: a verified box answers on its own address"
  [[ "$AT" =~ ^[ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789][ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789.-]*$ ]] \
    || die "--at '$AT' is no address or host name"
fi
[ -f "$HERE/mediabox-boxes/$BOX.env" ] || die "no box fact scripts/mediabox-boxes/$BOX.env -- write it first"
SERVICES="$(python3 "$HERE/mediabox_manifest.py" --box "$BOX" --print services | python3 -c '
import json, sys
print(" ".join(s["id"] for s in json.load(sys.stdin)["services"]))')" || die "the facts of $BOX do not load (above)"
case " $SERVICES " in *" camera-box "*) die "$BOX is a cambox: setup-device.sh writes its network (STEP 2)" ;; esac
case " $SERVICES " in *" obs "*) die "$BOX is an OBS box: its network belongs to setup-strih.sh and its strih fact" ;; esac
FACTS="$(python3 "$HERE/mediabox_manifest.py" --box "$BOX" --print net | python3 -c '
import json, sys
n = json.load(sys.stdin)
print("|".join(str(n[k] or "") for k in ("mac", "lan", "gateway", "dns", "dante_vlan", "dante")))')" \
  || die "no network facts for $BOX (above): MEDIABOX_LAN_MAC ... in scripts/mediabox-boxes/$BOX.env"
IFS='|' read -r MAC LAN GW DNS VLAN DANTE <<<"$FACTS"
LAN_IP="${LAN%/*}"
WHAT="$LAN, Dante leg ${DANTE:-none}${VLAN:+ (VLAN $VLAN)}"
MODE="$ACTION"
[ "$MODE" != plan ] || MODE=apply
RUN="$(date -u +%Y%m%d-%H%M%S)-$$"
PROGRAM="$(mediabox_net_program "$MODE" "$BOX" "$RUN" "$MAC" "$LAN" "$GW" "$DNS" "$VLAN" "$DANTE" "$ROLLBACK_S" 15 2)" \
  || die "the program could not be built (above)"
TARGET="${LOGIN}@${AT:-$LAN_IP}"

if [ "$ACTION" = plan ]; then
  echo "PLAN: the network of $BOX ($TARGET): $WHAT, default route and DNS via $GW / $DNS, the port $MAC (issue 1598)"
  echo "----- program -----"
  printf '%s\n' "$PROGRAM"
  echo "----- end of program -----"
  echo "RESULT: plan only -- nothing was run and $BOX was not contacted"
  exit 0
fi

command -v sshpass >/dev/null 2>&1 || die "sshpass is required"
BOX_PW="${BOX_PW:-newlevel}"
SSH_OPTS=(-o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o LogLevel=ERROR
  -o ConnectTimeout="${SSH_TIMEOUT:-5}" -o ServerAliveInterval=5 -o ServerAliveCountMax=3)
box_ssh() { local t="$1"; shift; SSHPASS="$BOX_PW" sshpass -e ssh "${SSH_OPTS[@]}" "$t" "$@"; }
RP=""
cleanup() {
  [ -n "$RP" ] || return 0
  # after the change the box answers on its own address, before it on --at
  box_ssh "${LOGIN}@${LAN_IP}" "rm -f -- $RP" </dev/null >/dev/null 2>&1 \
    || box_ssh "$TARGET" "rm -f -- $RP" </dev/null >/dev/null 2>&1 \
    || echo "WARNING: could not remove $RP on $BOX" >&2
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

box_ssh "$TARGET" true </dev/null >/dev/null 2>&1 || {
  echo "RESULT: FAILED -- $TARGET is unreachable over ssh (or the login is refused); nothing was touched. A fresh box still on its DHCP lease: add --at ADDR" >&2
  exit 1
}
# shellcheck disable=SC2016 # expands on the box
RP="$(printf '%s\n' "$PROGRAM" | box_ssh "$TARGET" 'umask 077 && f="$(mktemp /tmp/mediabox-net.XXXXXX)" && cat >"$f" && printf "%s\n" "$f"')" \
  || { RP=""; echo "RESULT: FAILED -- the program could not be copied to $BOX; nothing was changed" >&2; exit 1; }
[[ "$RP" =~ ^/tmp/mediabox-net\.[ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789]+$ ]] \
  || { echo "RESULT: FAILED -- $BOX answered '$RP' for the program's path; nothing was changed" >&2; RP=""; exit 1; }
rc=0
if [ "$LOGIN" = root ]; then
  OUT="$(box_ssh "$TARGET" "bash $RP" </dev/null)" || rc=$?
else
  OUT="$(printf '%s\n' "$BOX_PW" | box_ssh "$TARGET" "sudo -S -p \"\" bash $RP")" || rc=$?
fi
[ -z "$OUT" ] || printf '%s\n' "$OUT"
# 255 = the ssh session broke, not the program: on --apply its unit may run, its report decides
if [ "$rc" != 0 ] && { [ "$ACTION" = verify ] || [ "$rc" != 255 ]; }; then
  echo "RESULT: FAILED -- the network of $BOX is not in order (rc $rc, the FAIL lines above)" >&2
  exit 1
fi
if [ "$ACTION" = verify ]; then
  echo "RESULT: the network of $BOX is verified: $WHAT"
  exit 0
fi
case "$OUT" in *"RESULT-BOX: changed="*) echo "RESULT: the network of $BOX was already in place: $WHAT"; exit 0 ;; esac

# --- the unit's report, from whichever address the box has ---
STATE=/var/lib/mediabox-net
REPORT="" NOTED=""
T0="$SECONDS"
while [ $((SECONDS - T0)) -lt "${MEDIABOX_NET_WAIT_S:-240}" ]; do
  for host in "$LAN_IP" ${AT:+"$AT"}; do
    R="$(box_ssh "${LOGIN}@${host}" "cat $STATE/result.$RUN $STATE/rollback.$RUN 2>/dev/null || true" </dev/null 2>/dev/null)" || continue
    [ -z "$R" ] || { REPORT="$R"; break; }
  done
  case "$REPORT" in *"JOB-STATE confirmed"* | *"JOB-STATE stopped"* | *"ROLLBACK-STATE "*) break ;; esac
  if [ -n "$REPORT" ] && [ -z "$NOTED" ]; then
    NOTED=1
    echo "the new network was not confirmed; waiting for the rollback on $BOX"
  fi
  sleep "${MEDIABOX_NET_POLL_S:-3}"
done
[ -z "$REPORT" ] || printf '%s\n' "$REPORT"
case "$REPORT" in
  *"JOB-STATE confirmed"*) echo "RESULT: the network of $BOX is in place and read back: $WHAT" ;;
  *"JOB-STATE stopped"*) echo "RESULT: FAILED -- nothing was applied on $BOX, its previous files are back (above)" >&2; exit 1 ;;
  *"ROLLBACK-STATE restored"*) echo "RESULT: FAILED -- $BOX did not get the new network; the rollback ran, its previous files are back (above)" >&2; exit 1 ;;
  *"ROLLBACK-STATE failed"*) echo "RESULT: FAILED -- $BOX did not get the new network and its rollback FAILED (above): it needs a person at the box now; its boot unit tries the previous files again at the next start" >&2; exit 1 ;;
  *) echo "RESULT: FAILED -- no final report from $BOX on $LAN_IP${AT:+ or $AT} (its rollback restores the previous files ${ROLLBACK_S} s after the start); read $STATE on the box" >&2; exit 1 ;;
esac
