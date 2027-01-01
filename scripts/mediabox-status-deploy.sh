#!/usr/bin/env bash
# scripts/mediabox-status-deploy.sh -- issue 1602: the machine service mediabox-status on ONE live media box (header below).
set -euo pipefail
#
#   scripts/mediabox-status-deploy.sh --plan|--apply|--verify --box NAME [--run ID | --branch main|dev | --binary PATH]
#
# NAME is a box of scripts/mediabox-boxes/ of any kind: a camera box (read-only root: one rw window with the
# verified close), an OBS box, a display media box. Its address and login are its dsync fleet row's
# (scripts/lib/dantesync-fleet.sh), so a Poprad box is dialed at its Poprad address.
# --plan    the artifact, the files and the on-box program; the box is not contacted.
# --apply   copies the stage to a temporary directory on the box and runs the program of
#           scripts/lib/mediabox-status.sh as root: every file is compared, only a different one is written,
#           the service restarts only on a change (an unchanged box: changed=none). Then the read-back.
# --verify  the read-back alone, writes nothing: the binary and its recorded source, the unit, both generated
#           files, :8893/api/status (contract 2, the machine, every declared service), and for EVERY service
#           the box's fact declares whether its units are installed: a missing one is a FAIL that names it.
#
# The binary is the CI artifact mediabox-status-linux-amd64: --run = that ci.yml run (a main or dev build, else
# refused), --branch = the newest usable run of that branch (default main), --binary = a local file. The unit
# and the facts are the COMMITTED ones (git archive HEAD), never another session's edit in this checkout.
#
# --apply on a camera box or an OBS box takes the rig lease and refuses while strih or stream records or
# streams (cambox_live_guard_take); --force-live skips both. Only mediabox-status is stopped and started.
#
# Env: BOX_PW (login + sudo password, default CAM_PW, then newlevel), SSH_TIMEOUT (10).
# Exit: 0 ok, 1 refused or failed, 2 usage or staging.

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$HERE/.." && pwd)"
# shellcheck source=scripts/camera-set.sh
. "$HERE/camera-set.sh"
# shellcheck source=scripts/lib/cambox-live-target.sh
. "$HERE/lib/cambox-live-target.sh" # the rig guard, (through it) the dsync fleet rows
# shellcheck source=scripts/lib/mediabox-status.sh
. "$HERE/lib/mediabox-status.sh"

die() { echo "ERROR: $*" >&2; exit 2; }

ACTION="" BOX="" RUN="" BRANCH="" BINARY="" FORCE_LIVE=0
while [ "$#" -gt 0 ]; do
  case "$1" in
    --plan | --apply | --verify)
      [ -z "$ACTION" ] || die "give one of --plan, --apply, --verify"
      ACTION="${1#--}" ;;
    --box | --run | --branch | --binary)
      [ "$#" -ge 2 ] || die "$1 needs a value"
      case "$1" in --box) BOX="$2" ;; --run) RUN="$2" ;; --branch) BRANCH="$2" ;; --binary) BINARY="$2" ;; esac
      shift ;;
    --force-live) FORCE_LIVE=1 ;;
    -h | --help) sed -n '5,26p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) die "unknown argument '$1'" ;;
  esac
  shift
done
[ -n "$ACTION" ] || die "give one of --plan, --apply, --verify"
[[ "$BOX" =~ ^[abcdefghijklmnopqrstuvwxyz0123456789-]+$ ]] || die "--box takes a name of scripts/mediabox-boxes/, got '$BOX'"
case "$BRANCH" in "" | main | dev) ;; *) die "--branch is main or dev, got '$BRANCH'" ;; esac
n=0
for v in "$RUN" "$BRANCH" "$BINARY"; do [ -z "$v" ] || n=$((n + 1)); done
[ "$n" -le 1 ] || die "give one of --run, --branch, --binary"
[ -z "$BINARY" ] || [ -f "$BINARY" ] || die "no file $BINARY"

TMP="$(mktemp -d "${TMPDIR:-/tmp}/mediabox-status-deploy.XXXXXX")"
REMOTE="" RIG_LEASE_OURS=""
cleanup() {
  [ -z "$REMOTE" ] || box_ssh "rm -rf -- '$REMOTE'" </dev/null >/dev/null 2>&1 || echo "WARNING: could not remove $REMOTE on $BOX" >&2
  rm -rf -- "$TMP"
  [ -z "$RIG_LEASE_OURS" ] || rig_lease_release "$RIG_LEASE_OURS" >&2 || true
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

mkdir "$TMP/facts" "$TMP/stage" "$TMP/got"
git -C "$ROOT" archive HEAD scripts systemd/mediabox-status.service systemd/mediabox-status.sysusers systemd/rig-awake.service \
  systemd/99-rig-awake.rules systemd/power-cut.service systemd/mediabox-update.service systemd/mediabox-update.timer | tar -x -C "$TMP/facts" \
  || die "the committed scripts/ cannot be read (git archive HEAD, above)"
FACTS="$TMP/facts"
[ -f "$FACTS/scripts/mediabox-boxes/$BOX.env" ] || die "no committed box fact scripts/mediabox-boxes/$BOX.env"
VENUE="$(python3 "$FACTS/scripts/mediabox_manifest.py" --box "$BOX" --print machine \
  | python3 -c 'import json, sys; print(json.load(sys.stdin)["venue"])')" || die "the facts of $BOX do not load (above)"
SERVICES="$(python3 "$FACTS/scripts/mediabox_manifest.py" --box "$BOX" --print services \
  | python3 -c 'import json, sys; print(" ".join(s["id"] for s in json.load(sys.stdin)["services"]))')" || die "the facts of $BOX do not load (above)"
case " $SERVICES " in
  *" vcapture "*) KIND="camera box" RES="${VENUE}-cams" ;;
  *" obs "*) KIND="OBS box" RES="$BOX" ;;
  *) KIND="display media box" RES="" ;;
esac
ADDR="$(dantesync_fleet_field "$BOX" addr)" && LOGIN="$(dantesync_fleet_field "$BOX" user)" && [ -n "$ADDR" ] \
  || die "$BOX has no row in the dsync fleet list (scripts/lib/dantesync-fleet.sh): its address is not known"
[ "$LOGIN" != - ] || LOGIN=newlevel
TARGET="${LOGIN}@${ADDR}"

BOX_PW="${BOX_PW:-${CAM_PW:-newlevel}}"
SSH_OPTS=(-o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o LogLevel=ERROR
  -o ConnectTimeout="${SSH_TIMEOUT:-10}" -o ServerAliveInterval=10 -o ServerAliveCountMax=6)
box_ssh() { SSHPASS="$BOX_PW" sshpass -e ssh "${SSH_OPTS[@]}" "$TARGET" "$@"; }

# read_back [WANT_SHA] [WAIT_S] -> the rows on stdout; rc 1 on any FAIL row or no row.
read_back() {
  local block rows state text bad=0 n=0 snip
  snip="$(mediabox_status_gather_snippet "$FACTS" "$BOX" "${2:-0}")" || return 1
  block="$(printf '%s\n' "$snip" | box_ssh "bash -s")" || { echo "FAIL: $TARGET did not answer the read-back over ssh" >&2; return 1; }
  rows="$(mediabox_status_rows "$FACTS" "$BOX" "$block" "${1-}")" || return 1
  while IFS='|' read -r state text; do
    [ -n "$state" ] || continue
    n=$((n + 1))
    echo "$state: $text"
    [ "$state" != FAIL ] || bad=$((bad + 1))
  done <<<"$rows"
  [ "$n" -gt 0 ] && [ "$bad" = 0 ]
}

command -v sshpass >/dev/null 2>&1 || [ "$ACTION" = plan ] || die "sshpass is required"
if [ "$ACTION" = verify ]; then
  echo "== mediabox-status on $BOX ($KIND, $TARGET): verify (issue 1602) =="
  if read_back; then echo "RESULT: $BOX verified"; exit 0; fi
  echo "RESULT: FAILED -- $BOX (the FAIL lines above)" >&2
  exit 1
fi

if [ -n "$BINARY" ]; then
  SRC="file ${BINARY##*/}"
else
  mediabox_status_fetch "$RUN" "${BRANCH:-main}" "$TMP/got" || die "no binary (above); nothing was touched"
  BINARY="$TMP/got/mediabox-status" SRC="$(cat "$TMP/got/source")"
fi
mediabox_status_stage "$FACTS" "$BOX" "$BINARY" "$SRC" "$TMP/stage" || die "the stage could not be built (above); nothing was touched"
SHA="$(sed -n 's/^sha256=//p' "$TMP/stage/mediabox-status.release")"
echo "== mediabox-status ${SHA:0:12} ($SRC) on $BOX ($KIND, $TARGET), services: $SERVICES (issue 1602) =="

if [ "$ACTION" = plan ]; then
  echo "staged files: $(cd "$TMP/stage" && echo *)"
  echo "----- machine.json -----"; cat "$TMP/stage/machine.json"
  echo "----- program -----"
  mediabox_status_program "/tmp/mediabox-status.XXXXXX"
  echo "----- end of program -----"
  echo "RESULT: plan only -- $BOX was not contacted"
  exit 0
fi

if [ -z "$RES" ]; then
  :
elif [ "$FORCE_LIVE" = 1 ]; then
  echo "WARNING: --force-live -- no rig lease and no broadcast check for $BOX" >&2
else
  cambox_live_guard_take camera-box-mediabox-status mediabox-status-deploy "$BOX" \
    "the issue-1602 mediabox-status deploy on $BOX" "$HERE" "$VENUE" "$RES" || exit 1
fi

REMOTE="$(box_ssh "umask 077 && mktemp -d /tmp/mediabox-status.XXXXXX" </dev/null)" \
  || { REMOTE=""; echo "RESULT: FAILED -- $TARGET is unreachable over ssh (or the login is refused); nothing was touched" >&2; exit 1; }
[[ "$REMOTE" =~ ^/tmp/mediabox-status\.[ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789]+$ ]] \
  || { echo "RESULT: FAILED -- $BOX answered '$REMOTE' for the stage directory; nothing was changed" >&2; REMOTE=""; exit 1; }
mediabox_status_program "$REMOTE" >"$TMP/stage/program.sh"
tar -C "$TMP/stage" -cf - . | box_ssh "tar -C '$REMOTE' -xf -" \
  || { echo "RESULT: FAILED -- the copy to $BOX failed; nothing was changed" >&2; exit 1; }
# A signal here never interrupts the program: it may hold a camera box's rw window open.
trap '' HUP INT TERM
rc=0
if [ "$LOGIN" = root ]; then
  SSHPASS="$BOX_PW" setsid -w sshpass -e ssh "${SSH_OPTS[@]}" "$TARGET" "bash $REMOTE/program.sh" </dev/null || rc=$?
else
  printf '%s\n' "$BOX_PW" | SSHPASS="$BOX_PW" setsid -w sshpass -e ssh "${SSH_OPTS[@]}" "$TARGET" "sudo -S -p \"\" bash $REMOTE/program.sh" || rc=$?
fi
trap 'exit 129' HUP
trap 'exit 130' INT
trap 'exit 143' TERM
if [ "$rc" = 255 ]; then
  echo "RESULT: FAILED -- the connection was lost: the program finishes on $BOX by itself and may still read $REMOTE (left there)." >&2
  echo "  Its outcome is in /run/mediabox-status-install.*.log on the box; then run --apply again (a finished box: changed=none)" >&2
  REMOTE=""
  exit 1
fi
[ "$rc" = 0 ] || { echo "RESULT: FAILED -- the install on $BOX (rc $rc, the FAIL lines above)" >&2; exit 1; }
if read_back "$SHA" 20; then
  echo "RESULT: $BOX runs mediabox-status ${SHA:0:12} ($SRC), read back"
else
  echo "RESULT: FAILED -- mediabox-status is installed on $BOX, but the read-back fails (the FAIL lines above)" >&2
  exit 1
fi
