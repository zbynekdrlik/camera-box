#!/usr/bin/env bash
# scripts/mediabox-ro-root.sh -- issue 1615: the read-only root of ONE plain media box (header below).
set -euo pipefail
#
#   scripts/mediabox-ro-root.sh --plan|--apply|--verify --box NAME
#
# NAME is a box of scripts/mediabox-boxes/ that is no camera (setup-device.sh owns its disk) and no OBS PC (a work PC
# keeps its writable root: owner 16.12.2026). --apply writes the files and restarts nothing: the disk is read-only
# from the box's next boot. --verify reads the box back after that boot. --plan prints the on-box program.
# Env: BOX_PW (login + sudo password, default newlevel). Exit: 0 ok, 1 failed, 2 usage or a refused box.

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=scripts/lib/mediabox-ro-root.sh
. "$HERE/lib/mediabox-ro-root.sh"
die() { echo "ERROR: $*" >&2; exit 2; }
ACTION="" BOX=""
while [ "$#" -gt 0 ]; do
  case "$1" in
    --plan | --apply | --verify) [ -z "$ACTION" ] || die "give one of --plan, --apply, --verify"; ACTION="${1#--}" ;;
    --box) [ "$#" -ge 2 ] || die "--box needs a name"; BOX="$2"; shift ;;
    -h | --help) sed -n '5,11p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) die "unknown argument '$1'" ;;
  esac
  shift
done
[ -n "$ACTION" ] || die "give one of --plan, --apply, --verify"
[[ "$BOX" =~ ^[abcdefghijklmnopqrstuvwxyz0123456789-]+$ ]] || die "--box takes a name of scripts/mediabox-boxes/, got '$BOX'"
[ -f "$HERE/mediabox-boxes/$BOX.env" ] || die "no box fact scripts/mediabox-boxes/$BOX.env"
SERVICES="$(python3 "$HERE/mediabox_manifest.py" --box "$BOX" --print services | python3 -c '
import json, sys
print(" ".join(s["id"] for s in json.load(sys.stdin)["services"]))')" || die "the facts of $BOX do not load (above)"
case " $SERVICES " in
  *" camera-box "*) die "$BOX is a camera box: setup-device.sh owns its disk (STEP 18)" ;;
  *" obs "*) die "$BOX is a work PC: its system disk stays writable (issue 1615)" ;;
esac
LAN_IP="$(python3 "$HERE/mediabox_manifest.py" --box "$BOX" --print machine | python3 -c '
import json, sys
print(json.load(sys.stdin)["addresses"][0])')" || die "the facts of $BOX do not load (above)"
MODE="$ACTION"; [ "$MODE" != plan ] || MODE=apply
PROGRAM="$(mediabox_ro_root_program "$MODE" "$BOX" "$SERVICES" "$HERE/..")" || die "no program for $BOX (above)"
if [ "$ACTION" = plan ]; then printf '%s\n' "$PROGRAM"; exit 0; fi
export SSHPASS="${BOX_PW:-newlevel}"
# the program is an argument of nothing: the password line and the program both travel on stdin
{ printf '%s\n' "$SSHPASS"; printf '%s\n' "$PROGRAM"; } | sshpass -e ssh -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null \
  -o LogLevel=ERROR -o ConnectTimeout=10 "newlevel@$LAN_IP" 'sudo -S -k -p "" bash -s'
