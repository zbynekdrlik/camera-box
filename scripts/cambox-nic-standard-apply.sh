#!/usr/bin/env bash
# scripts/cambox-nic-standard-apply.sh -- issue 1577: dstack's NIC standard onto ONE live cambox (header below).
set -euo pipefail
#
# The narrow live path for the cambox half of dstack's NIC standard (the cambox-intercom-deploy shape): no
# setup-device re-run (which must not run in place on a read-only appliance), never a reboot.
#   scripts/cambox-nic-standard-apply.sh --plan  --box camN   dstack's dry run on that camera; writes nothing
#   scripts/cambox-nic-standard-apply.sh --apply --box camN   installs + applies + reads back
#   options: --force-live (skip the rig guard, supervisor only, logged), --ip ADDR (dial this address
#            instead of the camera's venue address)
#
# THE DIAL ADDRESS is the camera's venue address from dev1 (cambox_venue_dial, scripts/lib/cambox-live-target.sh:
# a Poprad camera 10.76.9.x, a home camera its camera_resolve address); a camera no venue lists is refused
# (exit 2) before anything is dialed; --ip overrides it. An unreachable camera is refused (exit 1), nothing
# touched.
#
# THE STAGE (built here, committed bytes only): `git archive HEAD scripts/lib scripts/dstack-nic-standard.pin`
# plus dstack's three pinned files (nic_standard_ensure: fetched by the exact tag into the repo's
# dstack-release/ cache, sha256-proved). It goes to /tmp/nic-standard-stage.XXXXXX on the camera (tmpfs)
# with one tar over ssh and is removed on every exit. On the camera the program proves the three sha256
# again and never fetches.
#
# THE PROGRAM (scripts/lib/cambox-nic-standard-live.sh) runs the SAME lib functions setup-device STEP 14
# runs: --plan runs dstack's setter --dry-run from the stage with the cambox --no-dante list and prints it;
# --apply installs (ethtool, dstack's files, the cambox launcher, the udev rule, the routable hook) inside
# ONE verified rw window, then -- only after the verified close -- applies (nic_standard_apply_now), waits
# for every onboard port that was up to read up again, reads back `ethtool -a` / `--show-eee` per onboard
# port and grades the box with dstack's checker (the verify-device (bd) facts).
#
# dstack's setter may renegotiate or reset an UP link (the WARN lines of its dry run): a cambox carries NDI,
# the intercom and dsync on its onboard port, so --apply TAKES the rig lease (repo
# camera-box-nic-standard-apply) and refuses while the lease is held, the issue-281 rig heartbeat is fresh,
# or strih/stream record or stream. Exit: 0 done and read back (dstack's checker passes); 1 refused or
# failed (the reason above; a failed close names the writers); 2 usage or the stage could not be built.

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=scripts/camera-set.sh
. "$HERE/camera-set.sh"
# shellcheck source=scripts/lib/nic-standard.sh
. "$HERE/lib/nic-standard.sh"         # nic_standard_ensure / nic_standard_pin: the pinned dstack files
# shellcheck source=scripts/lib/cambox-nic-standard-live.sh
. "$HERE/lib/cambox-nic-standard-live.sh"  # cambox_nic_standard_program: the remote program
# shellcheck source=scripts/lib/cambox-live-target.sh
. "$HERE/lib/cambox-live-target.sh"   # cambox_venue_dial + cambox_live_guard_take

CAM_PW="${CAM_PW:-newlevel}"
SSH_TIMEOUT="${SSH_TIMEOUT:-10}"
RIG_BUSY_HERE="${CAMBOX_NIC_STANDARD_OBS_PHASE2_DIR:-$HERE}"

usage() {
  cat <<'EOF'
Usage: scripts/cambox-nic-standard-apply.sh --plan|--apply [--force-live] [--ip ADDR] --box camN
  --plan        dstack's dry run on that camera from a /tmp stage; writes nothing on its root
  --apply       install dstack's NIC standard (one verified rw window), apply it, read it back
  --force-live  skip the rig guard (lease, heartbeat, rig-busy); supervisor only, logged
  --ip          dial this address instead of the camera's venue address (strih fact files)
Env: CAM_PW (default newlevel), SSH_TIMEOUT (default 10). Exit 0 done, 1 refused/failed, 2 usage/stage.
EOF
}

fail() { echo "FAIL: $*" >&2; return 1; }

ACTION="" FORCE_LIVE=0 BOX="" DIAL=""
while [ "$#" -gt 0 ]; do
  case "$1" in
    --plan | --apply)
      [ -z "$ACTION" ] || { echo "ERROR: give --plan or --apply, not both" >&2; usage >&2; exit 2; }
      ACTION="${1#--}" ;;
    --force-live) FORCE_LIVE=1 ;;
    --box | --ip)
      [ "$#" -ge 2 ] || { echo "ERROR: $1 needs a value" >&2; usage >&2; exit 2; }
      if [ "$1" = --box ]; then
        [ -z "$BOX" ] || { echo "ERROR: --box is given twice (one camera per run)" >&2; exit 2; }
        BOX="${2,,}"
      else
        [ -z "$DIAL" ] || { echo "ERROR: --ip is given twice" >&2; exit 2; }
        DIAL="$2"
      fi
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

LOCAL_TMP="" REMOTE_STAGE="" RIG_LEASE_OURS=""
SSH_OPTS=(-o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o ConnectTimeout="$SSH_TIMEOUT"
  -o ServerAliveInterval=10 -o ServerAliveCountMax=6)
ssh_cam() {
  sshpass -p "$CAM_PW" ssh "${SSH_OPTS[@]}" "root@$DIAL" "$@"
}
cleanup() {
  if [ -n "$REMOTE_STAGE" ]; then
    ssh_cam "rm -rf -- '$REMOTE_STAGE'" </dev/null >/dev/null 2>&1 \
      || echo "WARNING: could not remove $REMOTE_STAGE on $CAMERA (tmpfs: gone at the next boot)" >&2
  fi
  if [ -n "$LOCAL_TMP" ]; then rm -rf -- "$LOCAL_TMP"; fi
  if [ -n "$RIG_LEASE_OURS" ]; then rig_lease_release "$RIG_LEASE_OURS" >&2 || true; fi
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

# --- the stage, here: committed bytes + dstack's pinned files -------------------------------------
REPO_ROOT="$(cd "$HERE/.." && pwd)"
LOCAL_TMP="$(mktemp -d "${TMPDIR:-/tmp}/nic-standard-apply.XXXXXX")"
STAGE="$LOCAL_TMP/stage"
mkdir "$STAGE"
HEAD_SHA="$(git -C "$REPO_ROOT" rev-parse --short=12 HEAD 2>/dev/null)" \
  || { echo "ERROR: $REPO_ROOT is no git checkout: the stage is built from the committed HEAD only -- nothing was touched" >&2; exit 2; }
git -C "$REPO_ROOT" archive --format=tar HEAD scripts/lib scripts/dstack-nic-standard.pin | tar -x -C "$STAGE" \
  || { echo "ERROR: git archive of HEAD ($HEAD_SHA) failed -- nothing was touched" >&2; exit 2; }
SRC="$(NIC_STANDARD_CACHE="${NIC_STANDARD_CACHE:-$REPO_ROOT/dstack-release}" nic_standard_ensure "$STAGE")" \
  || { echo "ERROR: dstack's pinned NIC standard could not be fetched and proved (the line above) -- nothing was touched" >&2; exit 2; }
TAG="$(nic_standard_pin "$STAGE" TAG)" || exit 2
mkdir -p "$STAGE/dstack-release/$TAG"
cp -- "$SRC/nic-standard.json" "$SRC/nic-standard-check.py" "$SRC/nic-standard-apply.py" "$STAGE/dstack-release/$TAG/"
echo "== $CAMERA ($DIAL): dstack's NIC standard $TAG, camera-box HEAD $HEAD_SHA (issue 1577) =="

if [ "$ACTION" = apply ]; then
  if [ "$FORCE_LIVE" = 1 ]; then
    echo "WARNING: --force-live -- SKIPPING the rig guard (lease, rig heartbeat, rig-busy) for the issue-1577 NIC-standard apply on $CAMERA" >&2
  else
    cambox_live_guard_take camera-box-nic-standard-apply nic-standard-apply "$CAMERA" \
      "the issue-1577 NIC-standard apply on $CAMERA" "$RIG_BUSY_HERE" || exit 1
  fi
fi

command -v sshpass >/dev/null 2>&1 || { echo "ERROR: sshpass is required" >&2; exit 2; }
ssh_cam true </dev/null >/dev/null 2>&1 \
  || { echo "ERROR: $CAMERA ($DIAL) is unreachable over ssh -- nothing was touched" >&2; exit 1; }
REMOTE_STAGE="$(ssh_cam 'mktemp -d /tmp/nic-standard-stage.XXXXXX' </dev/null)" \
  || { REMOTE_STAGE=""; echo "ERROR: cannot make a stage directory on $CAMERA ($DIAL) -- nothing was changed" >&2; exit 1; }
case "$REMOTE_STAGE" in /tmp/nic-standard-stage.??????) ;; *)
  echo "ERROR: $CAMERA answered '$REMOTE_STAGE' for its stage directory -- nothing was changed" >&2; REMOTE_STAGE=""; exit 1 ;;
esac
tar -C "$STAGE" -cz . | ssh_cam "tar -xz -C '$REMOTE_STAGE'" \
  || { echo "ERROR: the copy of the stage to $CAMERA:$REMOTE_STAGE failed -- nothing was changed" >&2; exit 1; }
PROGRAM="$(cambox_nic_standard_program "$ACTION" "$REMOTE_STAGE")"

if [ "$ACTION" = apply ]; then
  echo "WARNING: dstack's setter may renegotiate or reset an UP onboard link of $CAMERA for a moment (NDI, the intercom and dsync ride it); its dry run with the WARN lines prints first"
fi
_rc=0
# The program on the camera opens and closes an rw window and then runs dstack's setter: a Ctrl-C or TERM
# here must not end THIS run under it (the EXIT trap would remove its stage and free the rig lease while
# the window is open). INT/TERM are ignored for that one call, and the ssh runs in its own session
# (setsid -w): sshpass installs its own SIGINT handler, so an inherited SIG_IGN alone does not keep it alive.
trap '' INT TERM
printf '%s\n' "$PROGRAM" | setsid -w sshpass -p "$CAM_PW" ssh "${SSH_OPTS[@]}" "root@$DIAL" bash -s || _rc=$?
trap 'exit 130' INT
trap 'exit 143' TERM
case "$ACTION:$_rc" in
  plan:0) echo "RESULT: plan only on $CAMERA, nothing was written on its root (dstack's dry run above). Apply: scripts/cambox-nic-standard-apply.sh --apply --box $CAMERA" ;;
  apply:0) echo "RESULT: $CAMERA reads dstack's NIC standard $TAG, read back. Grade it: scripts/verify-device.sh ${CAMERA^^} (check (bd))." ;;
  *:1) echo "RESULT: FAILED on $CAMERA (the FAIL lines above name the step; a failed rw close names the writers)." >&2 ;;
  *) echo "RESULT: the program on $CAMERA ended with rc $_rc (ssh or the program); read the output above." >&2; _rc=1 ;;
esac
exit "$_rc"
