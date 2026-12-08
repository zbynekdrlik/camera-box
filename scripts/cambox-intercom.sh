#!/usr/bin/env bash
# cambox-intercom.sh -- issue 1566: PRINTS a camera's intercom plan or its switch program.
set -euo pipefail
#
# It never contacts a camera. By default it prints the plan. The program is for the supervisor, off air
# and in an agreed window: it restarts camera-box when the value changes, so that camera's picture
# drops for a moment.
#   scripts/cambox-intercom.sh camN             the declared mode, the test build, what the program does
#   scripts/cambox-intercom.sh --mode camN      only the declared mode
#   scripts/cambox-intercom.sh --program camN   the program, for `ssh root@<camera> bash -s`
#                                               (not for a `service` camera: scripts/cambox-intercom-deploy.sh)
# The mode comes only from CAMERA_INTERCOM_MODES in scripts/camera-set.sh. The way back is the same
# program after the declaration is changed back. Rules: .claude/rules/cambox-intercom-service.md

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=scripts/lib/cambox-intercom-switch.sh
. "$HERE/lib/cambox-intercom-switch.sh"
# shellcheck source=scripts/lib/cambox-intercom-release.sh
. "$HERE/lib/cambox-intercom-release.sh"

usage() {
  echo "usage: cambox-intercom.sh [--plan | --mode | --program] camN   (prints only, contacts no camera)"
}

ACTION=--plan
case "${1:-}" in
  -h | --help) usage; exit 0 ;;
  --plan | --mode | --program) ACTION="$1"; shift ;;
esac
if [ "$#" -ne 1 ]; then usage >&2; exit 2; fi
CAMERA="${1,,}"

MODE="$(cambox_intercom_mode "$CAMERA")"
case "$ACTION" in
  --mode) printf '%s\n' "$MODE" ;;
  --program)
    if [ "$MODE" = service ]; then
      # the service program needs the staged package on the camera: only the deploy path stages it
      echo "cambox-intercom: ${CAMERA} is declared service; its program needs the staged package -- run scripts/cambox-intercom-deploy.sh --plan --box ${CAMERA} (issue 1566)" >&2
      exit 2
    fi
    PROGRAM="$(cambox_intercom_program live "$CAMERA")"
    printf '%s\n' "$PROGRAM"
    ;;
  --plan)
    NOTE="$(cambox_intercom_test_note "$HERE/.." "$CAMERA")"
    echo "$CAMERA: the declared intercom mode is ${MODE}"
    if [ -n "$NOTE" ]; then echo "$NOTE"; fi
    cambox_intercom_mode_available "$MODE"
    if [ "$MODE" = service ]; then
      echo "The service is put on the camera only by scripts/cambox-intercom-deploy.sh --plan|--apply --box ${CAMERA}: it stages the pinned intercom-cambox package here and runs the switch program over ssh."
    elif [ "$MODE" = in-program ]; then
      echo "The program: checks; stops the service if it runs and proves it gone; takes out ${CAMBOX_INTERCOM_DROPIN} in one rw window; restarts camera-box only if it runs with ${CAMBOX_INTERCOM_VAR}=off; proves that camera-box alone holds the card and UDP ${CAMBOX_INTERCOM_PORT}."
    else
      echo "The program: checks; stops the service if it runs and proves it gone; writes ${CAMBOX_INTERCOM_DROPIN} in one rw window; restarts camera-box only if it runs without ${CAMBOX_INTERCOM_VAR}=off; proves that nothing holds the card or UDP ${CAMBOX_INTERCOM_PORT}."
    fi
    echo "A failed step goes back to the saved mode and says so. This command changed nothing and contacted no camera."
    ;;
esac
