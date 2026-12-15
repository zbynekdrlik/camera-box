#!/usr/bin/env bash
# scripts/cambox-tally-deploy.sh -- issue 1578/1599: put ONE live cambox on the pinned tally release's cambox-tally + firmware (header below).
set -euo pipefail
#
# The narrow live path (the cambox-intercom-deploy.sh shape) for what setup-device [tally-usb] installs:
# /usr/local/sbin/cambox-tally, cambox-tally.service, the firmware dir under
# /usr/local/lib/camera-box/tally and /etc/camera-box/tally-wifi.conf (root 0600). Never a setup-device
# re-run, never a reboot. Issue 1599: every byte is the pinned tally release's (scripts/tally-release.pin,
# scripts/lib/tally-release.sh: fetched by the exact tag, proved by sha256, no fallback); another
# version on a camera means another pin.
#   scripts/cambox-tally-deploy.sh --plan  --box camN   what --apply does; touches nothing
#   scripts/cambox-tally-deploy.sh --apply --box camN   does it
#   options: --ip ADDR (dial this address instead of the camera's venue address).
#
# THE SECRETS: the env CAMBOX_TALLY_WIFI_SSID / _PASSWORD / _OTA of this shell (each unset one keeps the
# camera's value), set through `airuleset.py secret exec --file ~/.secrets/<file> --env <NAME> -- ...`
# (one exec per file, nested). They travel inside the program text on ssh STDIN, never argv, never a
# log line; --plan names only which keys are set.
#
# THE STAGE: the pinned release's scripts/cambox_tally.py + systemd/cambox-tally.service +
# scripts/rig_contract.py and its firmware dir, plus camera-box's read-only-root drop-in rendered for
# THIS camera (issue 1606, cambox_tally_dropin_for: the on/off in /run, the camera's machine read from
# the COMMITTED scripts/ -- a `git archive HEAD scripts` extraction, so the manifest and every fact file
# it reads are HEAD's), by the COMMITTED pin (git show HEAD:scripts/tally-release.pin: an uncommitted pin edit
# never reaches a camera), copied with one tar over ssh to a /tmp
# (tmpfs) directory on the camera that is removed on every exit. The remote program
# (cambox_tally_live_program, scripts/lib/cambox-tally.sh) stops the service, writes inside ONE rw
# window, closes it the verified way (ro_window_close_cmds) and starts the service only after that.
# The read-back is the verify-device (be) gather + verdict, then (issue 1606) the :9247 contract answer,
# waited for up to 20 s after the start (the API comes up with the service). The stop/start starts the
# service ON: its on/off is kept across a restart only (RuntimeDirectoryPreserve=restart).
#
# NO rig lease: this restarts only cambox-tally. camera-box, the picture and the intercom are never
# touched; while the service is down the light falls back to its own WiFi. The service flashes an
# older light only while that camera is gray (owner 8.12.2026), in TEST and EVENT alike.
# Exit: 0 installed + read back; 1 refused or failed (the reason is above); 2 usage or staging.

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=scripts/camera-set.sh
. "$HERE/camera-set.sh"
# shellcheck source=scripts/lib/cambox-tally.sh
. "$HERE/lib/cambox-tally.sh"     # the live program, the gather + verdict, (through it) tally-firmware.sh + tally-release.sh
# shellcheck source=scripts/lib/cambox-live-target.sh
. "$HERE/lib/cambox-live-target.sh"  # cambox_venue_dial + the live session (ssh, stage, cleanup trap)

CAM_PW="${CAM_PW:-newlevel}"
SSH_TIMEOUT="${SSH_TIMEOUT:-10}"
ROOT="$(cd "$HERE/.." && pwd)"

usage() {
  cat <<'EOF'
Usage: scripts/cambox-tally-deploy.sh --plan|--apply [--ip ADDR] --box camN
  --plan   what --apply does on that camera (the pinned tally release, its firmware version, the secret keys set); touches nothing
  --apply  install the pinned cambox-tally + tally firmware + the credential on the camera, start the service
  --ip     dial this address instead of the camera's venue address (strih fact files)
Env: CAMBOX_TALLY_WIFI_SSID / _PASSWORD / _OTA (via airuleset.py secret exec), CAM_PW, SSH_TIMEOUT.
Exit 0 done, 1 refused/failed, 2 usage/staging.
EOF
}

ACTION="" BOX="" DIAL=""
while [ "$#" -gt 0 ]; do
  case "$1" in
    --plan | --apply)
      [ -z "$ACTION" ] || { echo "ERROR: give --plan or --apply, not both" >&2; usage >&2; exit 2; }
      ACTION="${1#--}" ;;
    --box | --ip)
      [ "$#" -ge 2 ] || { echo "ERROR: $1 needs a value" >&2; usage >&2; exit 2; }
      case "$1" in
        --box) BOX="${2,,}" ;;
        --ip) DIAL="$2" ;;
      esac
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
  DIAL="$(cambox_venue_dial "$CAMERA")" \
    || { echo "ERROR: ${CAMERA}'s venue address cannot be read from the strih fact files (the line above); give --ip ADDR -- nothing was touched" >&2; exit 2; }
fi
[[ "$DIAL" =~ ^[0123456789]{1,3}(\.[0123456789]{1,3}){3}$ ]] || { echo "ERROR: '$DIAL' is no IPv4 address" >&2; exit 2; }

cambox_live_session_init
LOCAL_TMP="$(mktemp -d "${TMPDIR:-/tmp}/cambox-tally-deploy.XXXXXX")"
mkdir "$LOCAL_TMP/stage"
# issue 1599 review: the COMMITTED pin (git show HEAD:), never the working tree's -- an uncommitted pin
# edit by another session in the shared dev1 checkout never reaches a camera. TALLY_RELEASE_PIN_FILE (the
# lib's seam, tests) wins when set.
if [ -z "${TALLY_RELEASE_PIN_FILE:-}" ]; then
  git -C "$ROOT" show HEAD:scripts/tally-release.pin > "$LOCAL_TMP/tally-release.pin" \
    || { echo "ERROR: cannot read the committed scripts/tally-release.pin (git show HEAD:, the line above) -- nothing was touched" >&2; exit 2; }
  if ! cmp -s "$LOCAL_TMP/tally-release.pin" "$ROOT/scripts/tally-release.pin"; then
    echo "NOTE: the working tree's scripts/tally-release.pin is not the committed one: the committed pin is what deploys (commit a pin bump first)"
  fi
  TALLY_RELEASE_PIN_FILE="$LOCAL_TMP/tally-release.pin"
  export TALLY_RELEASE_PIN_FILE
fi
TAG="$(tally_pin_tag "$ROOT")" || { echo "ERROR: scripts/tally-release.pin has no tag (above) -- nothing was touched" >&2; exit 2; }
# issue 1606 review: the machine identity (the drop-in's --machine-* options, the contract grade) from the
# COMMITTED tree too: scripts/mediabox_manifest.py and every file it reads, as HEAD holds them. Another
# session's uncommitted fact edit in the shared dev1 checkout never reaches a live camera's unit.
FACTS_ROOT="$LOCAL_TMP/committed"
mkdir "$FACTS_ROOT"
git -C "$ROOT" archive HEAD scripts | tar -x -C "$FACTS_ROOT" \
  || { echo "ERROR: cannot read the committed scripts/ (git archive HEAD, the line above) -- nothing was touched" >&2; exit 2; }
if ! git -C "$ROOT" diff --quiet HEAD -- scripts/mediabox_manifest.py scripts/mediabox-boxes scripts/mediabox-services scripts/strih-boxes; then
  echo "NOTE: the working tree's machine facts are not the committed ones: the committed facts are what deploys (commit the fact edit first)"
fi
tally_release_service "$ROOT" "$LOCAL_TMP/svc" \
  || { echo "ERROR: the pinned tally release $TAG could not be staged (the line above) -- nothing was touched" >&2; exit 2; }
cp "$LOCAL_TMP/svc/scripts/cambox_tally.py" "$LOCAL_TMP/stage/cambox_tally.py" \
  && cp "$LOCAL_TMP/svc/systemd/cambox-tally.service" "$LOCAL_TMP/stage/cambox-tally.service" \
  && cp "$LOCAL_TMP/svc/scripts/rig_contract.py" "$LOCAL_TMP/stage/rig_contract.py" \
  || { echo "ERROR: cannot stage the pinned cambox_tally.py + cambox-tally.service + rig_contract.py -- nothing was touched" >&2; exit 2; }
# issue 1606: camera-box's drop-in for THIS camera (the read-only root's state dir, its machine)
cambox_tally_dropin_for "$FACTS_ROOT" "$CAMERA" "$LOCAL_TMP/svc/systemd/cambox-tally.service" > "$LOCAL_TMP/stage/zz-camera-box.conf" \
  || { echo "ERROR: camera-box's cambox-tally drop-in for $CAMERA could not be rendered (the line above, issue 1606) -- nothing was touched" >&2; exit 2; }
MACHINE="$(sed -n 's/^ExecStart=.* \(--machine-name .*\) --state-file .*$/\1/p' "$LOCAL_TMP/stage/zz-camera-box.conf")"
tally_fw_fetch "$LOCAL_TMP/stage/fw" "$ROOT" \
  || { echo "ERROR: the pinned tally firmware $TAG could not be staged (the line above) -- nothing was touched" >&2; exit 2; }
FW_VER="$(tr -d '[:space:]' < "$LOCAL_TMP/stage/fw/FIRMWARE_VERSION")"
FW_WANT="$(tally_fw_want "$ROOT")" || { echo "ERROR: scripts/tally-release.pin is unreadable (above) -- nothing was touched" >&2; exit 2; }
WANT_SHA="$(sha256sum "$LOCAL_TMP/stage/cambox_tally.py" | cut -d' ' -f1)"
WANT_UNIT="$(sha256sum "$LOCAL_TMP/stage/cambox-tally.service" | cut -d' ' -f1)"
WANT_CONTRACT="$(sha256sum "$LOCAL_TMP/stage/rig_contract.py" | cut -d' ' -f1)"
WANT_DROPIN="$(sha256sum "$LOCAL_TMP/stage/zz-camera-box.conf" | cut -d' ' -f1)"
KEYS=""
for k in CAMBOX_TALLY_WIFI_SSID CAMBOX_TALLY_WIFI_PASSWORD CAMBOX_TALLY_WIFI_OTA; do
  [ -z "${!k:-}" ] || KEYS="${KEYS:+$KEYS,}${k#CAMBOX_TALLY_WIFI_}"
done

if [ "$ACTION" = plan ]; then
  echo "== $CAMERA ($DIAL): nothing was touched =="
  echo "staged: the tally release $TAG: cambox_tally.py sha ${WANT_SHA:0:12}, tally firmware v$FW_VER"
  echo "credential keys set here: ${KEYS:-none (the camera keeps its tally-wifi.conf values)}"
  echo "machine: ${MACHINE} (the contract's machine until /etc/mediabox/machine.json exists, issue 1606; the on/off lives in /run: a restart keeps an off, this deploy's stop/start starts it ON)"
  echo "--apply: copies the stage to a temporary directory on $CAMERA, stops cambox-tally, ONE rw window (the program, the unit, rig_contract.py, camera-box's drop-in, the firmware dir, the credential, enable), the verified ro close, daemon-reload + start, then the verify-device (be) read-back and the :9247 contract answer."
  exit 0
fi

command -v sshpass >/dev/null 2>&1 || { echo "ERROR: sshpass is required for --apply" >&2; exit 2; }
cambox_live_stage_make cambox-tally-stage || exit 1
tar -C "$LOCAL_TMP/stage" -cf - . | cambox_live_ssh "tar -C '$REMOTE_STAGE' -xf -" \
  || { echo "ERROR: the copy to $CAMERA:$REMOTE_STAGE failed -- nothing was changed" >&2; exit 1; }

echo "== $CAMERA ($DIAL): the tally release $TAG: cambox-tally + tally firmware v$FW_VER (issue 1599; credential keys: ${KEYS:-none}) =="
_rc=0
cambox_live_run_program "$(cambox_tally_live_program "$REMOTE_STAGE")" || _rc=$?
if [ "$_rc" != 0 ]; then
  echo "RESULT: FAILED on $CAMERA (rc $_rc, the reason is above)." >&2
  exit 1
fi
BLOCK="$(cambox_live_ssh "$(cambox_tally_gather_snippet 20)" </dev/null)" \
  || { echo "RESULT: installed, but the read-back over ssh failed: run scripts/verify-device.sh ${CAMERA^^} (check (be))" >&2; exit 1; }
VERDICT="$(cambox_tally_verdict "$BLOCK" "$WANT_SHA $WANT_UNIT $WANT_CONTRACT $WANT_DROPIN" "$FW_WANT")"
if [ "$VERDICT" != ok ]; then
  echo "RESULT: the read-back FAILS on $CAMERA: $VERDICT" >&2
  exit 1
fi
API="$(cambox_tally_contract_verdict "$BLOCK" "$FACTS_ROOT" "$CAMERA")"
case "${API%% *}" in
  on) echo "contract: :${TALLY_CONTRACT_PORT}/api/status answers contract 2, state on, machine ${API#on } (issue 1606)" ;;
  off) echo "NOTE: cambox-tally on $CAMERA reads state OFF right after the start (machine ${API#off }): switched off again through PUT :${TALLY_CONTRACT_PORT}/api/state; the light runs on its WiFi (issue 1606)" ;;
  *) echo "RESULT: installed, but the contract API on $CAMERA FAILS: :${TALLY_CONTRACT_PORT}/api/status ${API#fail } (journalctl -u cambox-tally on the camera, issue 1606)" >&2
     exit 1 ;;
esac
echo "RESULT: $CAMERA runs the tally release $TAG: cambox-tally ${WANT_SHA:0:12} with tally firmware v$FW_VER, read back. A plugged light is updated the moment its camera is gray: journalctl -u cambox-tally on the camera."
