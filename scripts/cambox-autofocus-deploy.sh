#!/usr/bin/env bash
# scripts/cambox-autofocus-deploy.sh -- issue 1634: put ONE live camera on the pinned autofocus release.
set -euo pipefail
#
# The narrow live path for what setup-device [autofocus] installs: /usr/local/bin/autofocus and its unit.
# Never a setup-device re-run, never a reboot, never the capture program. The version is the COMMITTED pin
# (git show HEAD:scripts/autofocus-release.pin); another version means another pin. The on/off is never
# touched: a first install starts switched off, a later one keeps what the operator set.
#   scripts/cambox-autofocus-deploy.sh --plan  --box camN   what --apply does; touches nothing
#   scripts/cambox-autofocus-deploy.sh --apply --box camN   does it, under the rig lease of that venue's cams
#   env AUTOFOCUS_FOHMIXER_KEY + AUTOFOCUS_FOHMIXER: fohmixer's hub for a camera in AUTOFOCUS_MICROPHONES (issue 1725)
#   option: --ip ADDR (dial this address instead of the camera's venue address).
# A held rig lease or a recording / streaming strih or stream refuses it: autofocus reads the frames of the
# capture program and the 25 MB copy uses the camera's network link.
# Exit: 0 installed + read back; 1 refused or failed (the reason is above); 2 usage or staging.

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=scripts/camera-set.sh
. "$HERE/camera-set.sh"
# shellcheck source=scripts/lib/rig-lease.sh
. "$HERE/lib/rig-lease.sh"
# shellcheck source=scripts/lib/cambox-autofocus.sh
. "$HERE/lib/cambox-autofocus.sh"
# shellcheck source=scripts/lib/cambox-live-target.sh
. "$HERE/lib/cambox-live-target.sh"

CAM_PW="${CAM_PW:-newlevel}"
SSH_TIMEOUT="${SSH_TIMEOUT:-10}"
ROOT="$(cd "$HERE/.." && pwd)"
usage() { echo "Usage: scripts/cambox-autofocus-deploy.sh --plan|--apply [--ip ADDR] --box camN" ; }

ACTION="" BOX="" DIAL=""
while [ "$#" -gt 0 ]; do
  case "$1" in
    --plan | --apply)
      [ -z "$ACTION" ] || { echo "ERROR: give --plan or --apply, not both" >&2; exit 2; }
      ACTION="${1#--}" ;;
    --box | --ip)
      [ "$#" -ge 2 ] || { echo "ERROR: $1 needs a value" >&2; exit 2; }
      if [ "$1" = --box ]; then BOX="${2,,}"; else DIAL="$2"; fi
      shift ;;
    -h | --help) usage; exit 0 ;;
    *) echo "ERROR: unknown argument '$1'" >&2; usage >&2; exit 2 ;;
  esac
  shift
done
if [ -z "$ACTION" ] || [ -z "$BOX" ]; then usage >&2; exit 2; fi
camera_resolve "$BOX" || exit 2
CAMERA="$CAMERA_NAME"
if [ -z "$DIAL" ]; then
  DIAL="$(cambox_venue_dial "$CAMERA")" || { echo "ERROR: ${CAMERA}'s address cannot be read (above); give --ip ADDR -- nothing was touched" >&2; exit 2; }
fi
[[ "$DIAL" =~ ^[0123456789]{1,3}(\.[0123456789]{1,3}){3}$ ]] || { echo "ERROR: '$DIAL' is no IPv4 address" >&2; exit 2; }

cambox_live_session_init
LOCAL_TMP="$(mktemp -d "${TMPDIR:-/tmp}/cambox-autofocus-deploy.XXXXXX")"
if [ -z "${AUTOFOCUS_PIN_FILE:-}" ]; then
  git -C "$ROOT" show HEAD:scripts/autofocus-release.pin > "$LOCAL_TMP/autofocus-release.pin" \
    || { echo "ERROR: cannot read the committed scripts/autofocus-release.pin -- nothing was touched" >&2; exit 2; }
  AUTOFOCUS_PIN_FILE="$LOCAL_TMP/autofocus-release.pin"
  export AUTOFOCUS_PIN_FILE
fi
TAG="$(autofocus_pin_tag "$ROOT")" || exit 2
wrc=0
autofocus_wanted "$ROOT" "$CAMERA" || wrc=$?
[ "$wrc" = 0 ] || { echo "ERROR: $CAMERA is not in AUTOFOCUS_CAMERAS of scripts/autofocus-release.pin -- nothing was touched" >&2; exit 2; }
autofocus_fetch "$ROOT" "$LOCAL_TMP/stage" && autofocus_stage_relay "$ROOT" "$CAMERA" "$LOCAL_TMP/stage" && autofocus_stage_mic "$ROOT" "$CAMERA" "$LOCAL_TMP/stage" || { echo "ERROR: autofocus $TAG could not be staged (above) -- nothing was touched" >&2; exit 2; }

if [ "$ACTION" = plan ]; then
  echo "== $CAMERA ($DIAL): nothing was touched =="
  echo "--apply: autofocus $TAG (sha256 checked) copied to $CAMERA, the service stopped, ONE rw window (binary, unit, state place, enable), the verified ro close, daemon-reload + start, the verify-device (bh) read-back. The on/off is kept."
  exit 0
fi

command -v sshpass >/dev/null 2>&1 || { echo "ERROR: sshpass is required for --apply" >&2; exit 2; }
cambox_live_guard_take camera-box-autofocus-deploy autofocus-deploy "$CAMERA" "install autofocus $TAG on $CAMERA" "$HERE" || exit 1
cambox_live_stage_make cambox-autofocus-stage /dev/shm || exit 1
tar -C "$LOCAL_TMP/stage" -cf - . | cambox_live_ssh "tar -C '$REMOTE_STAGE' -xf -" \
  || { echo "ERROR: the copy to $CAMERA:$REMOTE_STAGE failed -- nothing was changed" >&2; exit 1; }
echo "== $CAMERA ($DIAL): autofocus $TAG =="
rc=0
cambox_live_run_program "$(autofocus_live_program "$REMOTE_STAGE")" || rc=$?
[ "$rc" = 0 ] || { echo "RESULT: FAILED on $CAMERA (rc $rc, the reason is above)." >&2; exit 1; }
BLOCK="$(cambox_live_ssh "$(autofocus_gather_snippet 20)" </dev/null)" \
  || { echo "RESULT: installed, but the read-back over ssh failed: run scripts/verify-device.sh ${CAMERA^^} (check (bh))" >&2; exit 1; }
VERDICT="$(autofocus_verdict "$BLOCK" "$ROOT" "$CAMERA")"
case "$VERDICT" in
  ok\ *) echo "RESULT: $CAMERA runs autofocus ${VERDICT#ok } (version, state), read back." ;;
  *) echo "RESULT: the read-back FAILS on $CAMERA: ${VERDICT#fail }" >&2; exit 1 ;;
esac
