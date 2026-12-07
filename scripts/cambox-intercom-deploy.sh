#!/usr/bin/env bash
# scripts/cambox-intercom-deploy.sh -- issue 1566: put ONE live cambox on its declared intercom mode (header below).
set -euo pipefail
#
# The narrow live path for the intercom (the cambox-ro-units-apply / bkshading relay-deploy shape): it
# touches ONLY the intercom-cambox files and camera-box's intercom drop-in, never a setup-device re-run,
# never a reboot.
#   scripts/cambox-intercom-deploy.sh --plan  --box camN   what --apply does; touches nothing
#   scripts/cambox-intercom-deploy.sh --apply --box camN   does it
#   options: --force-live (skip the rig guard, supervisor only, logged), --ip ADDR (dial this address
#            instead of the camera's venue address)
#
# THE DIAL ADDRESS is the camera's venue address from dev1 (7.12.2026: cam7 was dialed at its SNV
# 10.77.9.67, "No route to host"): its venue from the strih fact files (remote_log_camera_venue), its
# address from dantesync_fleet_venue_camera_rows (a Poprad camera 10.76.9.x through companion-pp, a home
# camera its camera_resolve address), the lookup cambox-ro-units-apply.sh --venue uses. A camera no venue
# lists is refused (exit 2) before anything is dialed; --ip overrides the lookup.
#
# The mode comes ONLY from CAMERA_INTERCOM_MODES in scripts/camera-set.sh. `service` stages the pinned
# intercom-cambox package here (scripts/lib/cambox-intercom-release.sh: the package sha256 against the
# pin AND its own .sha256, the program's --version against the pin, the camera's config rendered and
# accepted by the program), copies the three files to a temporary directory on the camera (tmpfs /tmp)
# and runs the ONE switch program (scripts/lib/cambox-intercom-switch.sh, phase live) over `bash -s`. It
# checks before it changes anything, writes inside one verified rw window, and on a failed step goes
# back to the saved mode by itself (exit 3) and says who holds the card and the port. The temporary
# directory is removed on every exit.
#
# THE WAY BACK is the same command after the declaration is changed back (in-program or off): the
# switch program then stops and disables the service, removes camera-box's drop-in and restarts
# camera-box with its own intercom, and proves it alone holds the card and UDP 6980.
#
# It restarts camera-box when its intercom value changes (that camera's picture drops for a moment),
# so --apply TAKES the rig lease (repo camera-box-intercom-deploy) for its run and refuses while the
# lease is held, the issue-281 rig heartbeat is fresh, or strih/stream record or stream (the
# cambox-ro-units-apply guard). Exit: 0 done and read back; 1 refused (nothing changed); 2 usage or the
# package could not be staged; 3 failed and rolled back; 4 failed and NOT rolled back (read the output).

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=scripts/camera-set.sh
. "$HERE/camera-set.sh"
# shellcheck source=scripts/lib/cambox-intercom-switch.sh
. "$HERE/lib/cambox-intercom-switch.sh"   # the switch program + (through it) the release lib
# shellcheck source=scripts/lib/remote-logging.sh
. "$HERE/lib/remote-logging.sh"   # remote_log_camera_venue: the lease's venue resource
# shellcheck source=scripts/lib/obs-fleet.sh
. "$HERE/lib/obs-fleet.sh"        # obs_fleet_host: the venue strih/stream for the rig-busy guard
# shellcheck source=scripts/lib/dantesync-fleet.sh
. "$HERE/lib/dantesync-fleet.sh"  # dantesync_fleet_venue_camera_rows: the camera's dev1 venue address
# shellcheck source=scripts/lib/rig-heartbeat.sh
. "$HERE/lib/rig-heartbeat.sh"    # rig_held_reason, the rig lease (rig-lease.sh)
# shellcheck source=scripts/lib/stray-session-check.sh
. "$HERE/lib/stray-session-check.sh"  # stray_session_check_assert: the shared rig-busy guard

CAM_PW="${CAM_PW:-newlevel}"
SSH_TIMEOUT="${SSH_TIMEOUT:-10}"
STRIH_HOST="${STRIH_HOST:-}"
STREAM_HOST="${STREAM_HOST:-}"
RIG_LEASE_STALE_SECS="${RIG_LEASE_STALE_SECS:-5400}"
RIG_BUSY_HERE="${CAMBOX_INTERCOM_OBS_PHASE2_DIR:-$HERE}"

usage() {
  cat <<'EOF'
Usage: scripts/cambox-intercom-deploy.sh --plan|--apply [--force-live] [--ip ADDR] --box camN
  --plan        what --apply does on that camera, the staged package included; touches nothing
  --apply       put the camera on its declared intercom mode (CAMERA_INTERCOM_MODES, camera-set.sh)
  --force-live  skip the rig guard (lease, heartbeat, rig-busy); supervisor only, logged
  --ip          dial this address instead of the camera's venue address (strih fact files)
Env: CAM_PW (default newlevel), SSH_TIMEOUT (default 10). Exit 0 done, 1 refused, 2 usage/staging,
3 failed and rolled back, 4 failed and NOT rolled back.
EOF
}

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

# venue_dial CAMERA -> the camera's dev1 address in its venue (header), rc 1 when it cannot be read.
venue_dial() {
  local venue rows name addr
  venue="$(remote_log_camera_venue "$1")" || return 1
  rows="$(dantesync_fleet_venue_camera_rows "$venue")" || return 1
  while IFS='|' read -r name addr _; do
    if [ "$name" = "$1" ] && [ -n "$addr" ]; then
      printf '%s\n' "$addr"
      return 0
    fi
  done <<<"$rows"
  echo "cambox-intercom-deploy: venue '$venue' lists no address for $1" >&2
  return 1
}
if [ -z "$DIAL" ]; then
  DIAL="$(venue_dial "$CAMERA")" \
    || { echo "ERROR: ${CAMERA}'s venue address cannot be read from the strih fact files (the line above); give --ip ADDR -- nothing was touched" >&2; exit 2; }
fi
[[ "$DIAL" =~ ^[0123456789]{1,3}(\.[0123456789]{1,3}){3}$ ]] || { echo "ERROR: '$DIAL' is no IPv4 address" >&2; exit 2; }
MODE="$(cambox_intercom_mode "$CAMERA")" || exit 2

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

FACTS=""
if [ "$MODE" = service ]; then
  LOCAL_TMP="$(mktemp -d "${TMPDIR:-/tmp}/intercom-cambox-deploy.XXXXXX")"
  mkdir "$LOCAL_TMP/files"
  FACTS="$(cambox_intercom_stage "$HERE/.." "$CAMERA" "$LOCAL_TMP/files")" \
    || { echo "ERROR: the pinned intercom-cambox package for $CAMERA could not be staged (the line above) -- nothing was touched" >&2; exit 2; }
fi

if [ "$ACTION" = plan ]; then
  echo "== $CAMERA ($DIAL): the declared intercom mode is $MODE; nothing was touched =="
  NOTE="$(cambox_intercom_test_note "$HERE/.." "$CAMERA")" || exit 2
  [ -z "$NOTE" ] || echo "$NOTE"
  if [ "$MODE" = service ]; then
    printf 'staged and checked here:\n%s\n' "$FACTS"
    printf 'config.toml:\n'
    sed 's/^/  /' "$LOCAL_TMP/files/config.toml"
    echo "--apply: copies the three files to a temporary directory on $CAMERA, runs the switch program (checks; the service down; ONE rw window: camera-box's ${CAMBOX_INTERCOM_VAR}=off drop-in, the rig condition, the program, unit and config, enable; camera-box restarted with its intercom off and proven off the card and UDP ${CAMBOX_INTERCOM_PORT}; the service started and proven the only owner of both), then the read-back."
  else
    echo "--apply: runs the switch program (the service, if any, down and disabled; camera-box's drop-in for $MODE; camera-box restarted only when its value changes; the owners of the card and UDP ${CAMBOX_INTERCOM_PORT} proven), then the read-back."
  fi
  exit 0
fi

command -v sshpass >/dev/null 2>&1 || { echo "ERROR: sshpass is required for --apply" >&2; exit 2; }

if [ "$FORCE_LIVE" = 1 ]; then
  echo "WARNING: --force-live -- SKIPPING the rig guard (lease, rig heartbeat, rig-busy) for the issue-1566 intercom deploy on $CAMERA" >&2
else
  _venue="$(remote_log_camera_venue "$CAMERA" 2>/dev/null)" || _venue=""
  _res="all"
  if [ -n "$_venue" ] && rig_lease_resources_resolve "${_venue}-cams" >/dev/null 2>&1; then _res="${_venue}-cams"; fi
  # The look-ahead of cambox-ro-units-apply (review round 4 there): never a hold past rig-busy-gate's
  # wait budget; one camera takes a few minutes at most.
  RIG_LEASE_OURS="intercom-deploy-$(date -u +%Y%m%dT%H%M%SZ)-$$"
  if _lease_out="$(RIG_LEASE_RESOURCES="$_res" rig_lease_acquire camera-box-intercom-deploy "$RIG_LEASE_OURS" "" intercom-deploy \
    "$(date -u -d "+900 seconds" +%Y-%m-%dT%H:%M:%SZ)" "$RIG_LEASE_STALE_SECS")"; then
    echo "[rig-lease] ${_lease_out} as camera-box-intercom-deploy#${RIG_LEASE_OURS}, held until this run ends"
  else
    RIG_LEASE_OURS=""
    echo "ERROR: refused -- the rig lease is held: ${_lease_out#RIG_LEASE_HELD_BY=}. Nothing was touched." >&2
    exit 1
  fi
  if _why="$(rig_held_reason "$RIG_LEASE_STALE_SECS" "$RIG_LEASE_OURS")"; then
    echo "ERROR: refused -- ${_why}. Nothing was touched." >&2
    exit 1
  fi
  _strih="$STRIH_HOST" _stream="$STREAM_HOST"
  if [ -z "$_strih" ] || [ -z "$_stream" ]; then
    _hosts="$(stray_session_hosts_for_camera "$CAMERA")" \
      || { echo "ERROR: refused -- the strih/stream of ${CAMERA}'s venue cannot be resolved for the rig-busy guard. Nothing was touched." >&2; exit 1; }
    _strih="${_hosts%% *}" _stream="${_hosts##* }"
  fi
  (stray_session_check_assert "$RIG_BUSY_HERE" "$_strih" "$_stream" "the issue-1566 intercom deploy on $CAMERA") \
    || { echo "ERROR: refused -- strih or stream records or streams (the rig-busy guard above). Nothing was touched." >&2; exit 1; }
fi

if [ "$MODE" = service ]; then
  REMOTE_STAGE="$(ssh_cam 'mktemp -d /tmp/intercom-cambox-stage.XXXXXX' </dev/null)" \
    || { REMOTE_STAGE=""; echo "ERROR: cannot make a stage directory on $CAMERA ($DIAL) -- nothing was changed" >&2; exit 1; }
  case "$REMOTE_STAGE" in /tmp/intercom-cambox-stage.??????) ;; *)
    echo "ERROR: $CAMERA answered '$REMOTE_STAGE' for its stage directory -- nothing was changed" >&2; REMOTE_STAGE=""; exit 1 ;;
  esac
  sshpass -p "$CAM_PW" scp -q -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o ConnectTimeout="$SSH_TIMEOUT" \
    "$LOCAL_TMP/files/intercom-cambox" "$LOCAL_TMP/files/intercom-cambox.service" "$LOCAL_TMP/files/config.toml" \
    "root@$DIAL:$REMOTE_STAGE/" \
    || { echo "ERROR: the copy to $CAMERA:$REMOTE_STAGE failed -- nothing was changed (the switch program checks every sha256 before any change)" >&2; exit 1; }
  PROGRAM="$(cambox_intercom_program live "$CAMERA" "$FACTS" "$REMOTE_STAGE")"
else
  PROGRAM="$(cambox_intercom_program live "$CAMERA")"
fi

echo "== $CAMERA ($DIAL): the intercom mode $MODE (issue 1566) =="
_rc=0
# The switch program on the camera runs to its own end (it ignores SIGPIPE and rolls back itself), so
# a Ctrl-C or TERM here must not end THIS run under it: the EXIT trap would remove its stage and free
# the rig lease while camera-box is still being switched. INT/TERM are ignored for that one call, and
# the ssh runs in its own session (setsid -w), outside the terminal's process group: sshpass installs
# its own SIGINT handler, so an inherited SIG_IGN alone does not keep it alive.
trap '' INT TERM
printf '%s\n' "$PROGRAM" | setsid -w sshpass -p "$CAM_PW" ssh "${SSH_OPTS[@]}" "root@$DIAL" bash -s || _rc=$?
trap 'exit 130' INT
trap 'exit 143' TERM
case "$_rc" in
  0) echo "RESULT: $CAMERA runs the intercom mode $MODE, read back. Grade it: scripts/verify-device.sh ${CAMERA^^} (check (bc))." ;;
  1) echo "RESULT: refused on $CAMERA, nothing was changed (the reason is above)." >&2 ;;
  3) echo "RESULT: FAILED on $CAMERA and rolled back to the saved mode, read back (above)." >&2 ;;
  4) echo "RESULT: FAILED on $CAMERA and NOT rolled back -- read the output above: it names who holds the card and the port." >&2 ;;
  *) echo "RESULT: the program on $CAMERA ended with rc $_rc (ssh or the program); read the output above." >&2; _rc=4 ;;
esac
exit "$_rc"
