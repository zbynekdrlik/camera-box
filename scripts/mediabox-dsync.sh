#!/usr/bin/env bash
# scripts/mediabox-dsync.sh -- issue 1598: install or verify dsync on ONE non-cambox media box (header below).
set -euo pipefail
#
#   scripts/mediabox-dsync.sh --plan|--apply|--verify --box NAME
#
# NAME is a box of scripts/mediabox-boxes/ that declares `dsync` (e.g. mediabox-besiedka-snv). Its LAN address
# comes from that file, its ssh address, login and grandmaster from its dsync fleet row
# (scripts/lib/dantesync-fleet.sh): a box without a row is refused, so it can never be installed unwatched.
# A cambox (setup-device.sh) and an OBS box (setup-strih.sh) have their own path and are refused.
#
# --apply   on the box, as root: the competing time daemons out, the pinned sha-checked dsync, its config, its
#           unit bound to the NIC that carries the LAN address, enable, restart ONLY when one of them changed,
#           the lock, the RTC from the locked clock, then every verify row. A second run prints changed=none.
# --verify  the rows only, writes nothing: installed = pin, config, unit, enabled, active, bound, locked, small
#           offset, no other time daemon, the RTC.
# --plan    prints the on-box program, contacts nothing.
#
# Env: BOX_PW (login + sudo password, default newlevel), SSH_TIMEOUT (10), MEDIABOX_DSYNC_WAIT_S (the lock
# budget, default 240; a cold lock takes ~95 s). Exit: 0 ok, 1 failed, 2 usage or a refused box.

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=scripts/lib/dantesync-fleet.sh
. "$HERE/lib/dantesync-fleet.sh"
# shellcheck source=scripts/lib/mediabox-dsync.sh
. "$HERE/lib/mediabox-dsync.sh"

die() { echo "ERROR: $*" >&2; exit 2; }

ACTION="" BOX=""
while [ "$#" -gt 0 ]; do
  case "$1" in
    --plan | --apply | --verify)
      [ -z "$ACTION" ] || die "give one of --plan, --apply, --verify"
      ACTION="${1#--}" ;;
    --box) BOX="${2:-}"; [ "$#" -ge 2 ] || die "--box needs a name"; shift ;;
    -h | --help) sed -n '5,20p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) die "unknown argument '$1'" ;;
  esac
  shift
done
[ -n "$ACTION" ] || die "give one of --plan, --apply, --verify"
[[ "$BOX" =~ ^[abcdefghijklmnopqrstuvwxyz0123456789-]+$ ]] || die "--box takes a name of scripts/mediabox-boxes/, got '$BOX'"
[ -f "$HERE/mediabox-boxes/$BOX.env" ] || die "no box fact scripts/mediabox-boxes/$BOX.env -- write it first"
FACTS="$(python3 "$HERE/mediabox_manifest.py" --box "$BOX" --print services | python3 -c '
import json, sys
print(" ".join(s["id"] for s in json.load(sys.stdin)["services"]))')" || die "the facts of $BOX do not load (above)"
LAN_IP="$(python3 "$HERE/mediabox_manifest.py" --box "$BOX" --print machine | python3 -c '
import json, sys
print(json.load(sys.stdin)["addresses"][0])')" || die "the facts of $BOX do not load (above)"
case " $FACTS " in *" vcapture "*) die "$BOX is a cambox: setup-device.sh $BOX installs its dsync (STEP 17)" ;; esac
case " $FACTS " in *" obs "*) die "$BOX is an OBS box: setup-strih.sh installs its dsync" ;; esac
case " $FACTS " in *" dsync "*) ;; *) die "$BOX does not declare dsync (MEDIABOX_SERVICES in scripts/mediabox-boxes/$BOX.env)" ;; esac
ADDR="$(dantesync_fleet_field "$BOX" addr)" && ROLE="$(dantesync_fleet_field "$BOX" role)" \
  && LOGIN="$(dantesync_fleet_field "$BOX" user)" \
  || die "$BOX has no row in the dsync fleet list (DANTESYNC_FLEET, scripts/lib/dantesync-fleet.sh): no gate or watchdog would read it -- add the row first"
[ "$LOGIN" != - ] || LOGIN=newlevel
GM="$(dantesync_fleet_role_gm_accept "$ROLE")" || die "no grandmaster for the role $ROLE of $BOX (above)"
PIN="$(dantesync_install_pinned_version)" || die "no pinned dsync version (above)"
MODE="$ACTION"
[ "$MODE" != plan ] || MODE=apply
WAIT="${MEDIABOX_DSYNC_WAIT_S:-240}"
[ "$MODE" != verify ] || WAIT="${MEDIABOX_DSYNC_WAIT_S:-15}"
PROGRAM="$(mediabox_dsync_program "$MODE" "$BOX" "$LAN_IP" "$GM" "$PIN" "$WAIT" 5)" || die "the program could not be built (above)"
TARGET="${LOGIN}@${ADDR}"

if [ "$ACTION" = plan ]; then
  echo "PLAN: dsync v$PIN on $BOX ($TARGET), grandmaster $GM, bound to the NIC that carries $LAN_IP (issue 1598)"
  echo "----- program -----"
  printf '%s\n' "$PROGRAM"
  echo "----- end of program -----"
  echo "RESULT: plan only -- nothing was run and $BOX was not contacted"
  exit 0
fi

command -v sshpass >/dev/null 2>&1 || die "sshpass is required"
# a shared checkout: another session's unfinished fact never reaches a box
if [ "$ACTION" = apply ] && git -C "$HERE" rev-parse --is-inside-work-tree >/dev/null 2>&1 \
  && [ -n "$(git -C "$HERE" status --porcelain -- mediabox-boxes mediabox-services)" ]; then
  die "scripts/mediabox-boxes/ or scripts/mediabox-services/ has uncommitted changes: commit them first"
fi
BOX_PW="${BOX_PW:-newlevel}"
SSH_OPTS=(-o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o LogLevel=ERROR
  -o ConnectTimeout="${SSH_TIMEOUT:-10}" -o ServerAliveInterval=10 -o ServerAliveCountMax=6)
box_ssh() { SSHPASS="$BOX_PW" sshpass -e ssh "${SSH_OPTS[@]}" "$TARGET" "$@"; }
RP=""
cleanup() {
  [ -z "$RP" ] || box_ssh "rm -f -- $RP" </dev/null >/dev/null 2>&1 || echo "WARNING: could not remove $RP on $BOX" >&2
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

box_ssh true </dev/null >/dev/null 2>&1 || { echo "RESULT: FAILED -- $TARGET is unreachable over ssh (or the login is refused); nothing was touched" >&2; exit 1; }
# shellcheck disable=SC2016 # expands on the box
RP="$(printf '%s\n' "$PROGRAM" | box_ssh 'umask 077 && f="$(mktemp /tmp/mediabox-dsync.XXXXXX)" && cat >"$f" && printf "%s\n" "$f"')" \
  || { RP=""; echo "RESULT: FAILED -- the program could not be copied to $BOX; nothing was changed" >&2; exit 1; }
[[ "$RP" =~ ^/tmp/mediabox-dsync\.[ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789]+$ ]] \
  || { echo "RESULT: FAILED -- $BOX answered '$RP' for the program's path; nothing was changed" >&2; RP=""; exit 1; }
rc=0
if [ "$LOGIN" = root ]; then
  box_ssh "bash $RP" </dev/null || rc=$?
else
  printf '%s\n' "$BOX_PW" | box_ssh "sudo -S -p \"\" bash $RP" || rc=$?
fi
if [ "$rc" != 0 ]; then
  echo "RESULT: FAILED -- dsync on $BOX is not in order (rc $rc, the FAIL lines above)" >&2
  exit 1
fi
if [ "$ACTION" = apply ]; then WORD=installed; else WORD=verified; fi
echo "RESULT: dsync v$PIN $WORD on $BOX: bound, locked on $GM, the only time daemon"
