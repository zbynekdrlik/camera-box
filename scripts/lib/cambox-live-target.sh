#!/usr/bin/env bash
# airuleset:script-ok source-only lib (defines functions only, no top-level statements but the guarded
# sources) -- the scripts/lib/*.sh convention: sourcing runs in the CALLER's shell, so strict mode here would leak.
#
# scripts/lib/cambox-live-target.sh -- the ONE way a single-camera live tool finds its camera and claims the
# rig (moved out of scripts/cambox-intercom-deploy.sh by issue 1577, so the NIC-standard live apply does not
# copy it). Two functions:
#   cambox_venue_dial CAMERA -> the camera's dev1 address in its venue: its venue from the strih fact files
#     (remote_log_camera_venue), its address from dantesync_fleet_venue_camera_rows (a Poprad camera
#     10.76.9.x through companion-pp, a home camera its camera_resolve address), the lookup
#     cambox-ro-units-apply.sh --venue uses. rc 1 + a named line when it cannot be read (7.12.2026: cam7
#     dialed at its SNV address, "No route to host").
#   cambox_live_guard_take REPO JOB CAMERA PURPOSE OBS_DIR -- the rig lease (repo REPO, run id
#     JOB-<stamp>-<pid>, the camera's `<venue>-cams` resource, the 900 s look-ahead of
#     cambox-ro-units-apply.sh) and, before the camera is dialed, the issue-281 rig heartbeat and the shared
#     rig-busy guard (strih or stream record or stream; OBS_DIR holds obs_phase2.py). Sets RIG_LEASE_OURS in
#     the CALLER's shell before the acquire (the caller's EXIT trap releases it), "" when the acquire is
#     refused. rc 0 = the rig is ours; rc 1 = refused, one `ERROR: refused -- ... Nothing was touched.` line.
#     STRIH_HOST / STREAM_HOST override the venue's strih / stream, each on its own; a camera no strih lists
#     is guarded by the home venue's (issue 1588); RIG_LEASE_STALE_SECS.
#     Issue 1602: two optional arguments, VENUE RESOURCE, for a box that is no camera (an OBS box): that
#     venue's strih + stream are read and RESOURCE (an atom of rig-lease-resources.txt) is leased.
# And the live session both CLIs run (the caller sets CAMERA, DIAL, CAM_PW and SSH_TIMEOUT first):
#   cambox_live_session_init -- LOCAL_TMP / REMOTE_STAGE / RIG_LEASE_OURS empty, the ssh options, and the
#     caller's EXIT/INT/TERM traps (cambox_live_cleanup: the remote stage, LOCAL_TMP, the rig lease).
#   cambox_live_ssh ARGS... -- one ssh to root@DIAL.
#   cambox_live_stage_make NAME [BASE] -- `mktemp -d BASE/NAME.XXXXXX` on the camera, BASE /tmp (100 MB) or
#     /dev/shm for a big release (issue 1717); REMOTE_STAGE is set only to an answer that reads exactly BASE/NAME.<6 ASCII letters or digits> (it is later quoted into
#     remote text). rc 1 + a named ERROR line.
#   cambox_live_run_program PROGRAM -- the program over `bash -s`, HUP/INT/TERM ignored for that call and the
#     ssh in its own session (setsid -w): the caller's EXIT trap must not remove the stage and free the rig
#     lease under a program that is still changing the camera. Returns the program's (or ssh's) rc; on a
#     lost ssh (255) the stage stays. A PROGRAM with an rw window must survive that itself: one function
#     called with </dev/null, HUP/INT/TERM/PIPE ignored, its output through `tee -p` into /run.
# The caller sources camera-set.sh; this lib sources what else it needs.

_cambox_live_target_dir="${BASH_SOURCE[0]%/*}"
[ "$_cambox_live_target_dir" != "${BASH_SOURCE[0]}" ] || _cambox_live_target_dir=.
if ! declare -F remote_log_camera_venue >/dev/null; then
  # shellcheck source=scripts/lib/remote-logging.sh
  . "$_cambox_live_target_dir/remote-logging.sh"
fi
if ! declare -F dantesync_fleet_venue_camera_rows >/dev/null; then
  # shellcheck source=scripts/lib/dantesync-fleet.sh
  . "$_cambox_live_target_dir/dantesync-fleet.sh"
fi
if ! declare -F obs_fleet_host >/dev/null; then
  # shellcheck source=scripts/lib/obs-fleet.sh
  . "$_cambox_live_target_dir/obs-fleet.sh"
fi
if ! declare -F rig_held_reason >/dev/null; then
  # shellcheck source=scripts/lib/rig-heartbeat.sh
  . "$_cambox_live_target_dir/rig-heartbeat.sh"
fi
if ! declare -F stray_session_check_assert >/dev/null; then
  # shellcheck source=scripts/lib/stray-session-check.sh
  . "$_cambox_live_target_dir/stray-session-check.sh"
fi

cambox_venue_dial() {
  local cam="${1-}" venue rows name addr
  venue="$(remote_log_camera_venue "$cam")" || return 1
  rows="$(dantesync_fleet_venue_camera_rows "$venue")" || return 1
  while IFS='|' read -r name addr _; do
    if [ "$name" = "$cam" ] && [ -n "$addr" ]; then
      printf '%s\n' "$addr"
      return 0
    fi
  done <<<"$rows"
  echo "cambox-live-target: venue '$venue' lists no address for $cam" >&2
  return 1
}

cambox_live_guard_take() {
  local repo="${1:?repo required}" job="${2:?job required}" cam="${3:?camera required}" purpose="${4:?purpose required}"
  local obs_dir="${5:?obs_phase2 dir required}" stale="${RIG_LEASE_STALE_SECS:-5400}" venue res out why hosts strih stream
  venue="${6-}"
  [ -n "$venue" ] || venue="$(remote_log_camera_venue "$cam" 2>/dev/null)" || venue=""
  res="all"
  if [ -n "${7-}" ]; then
    res="$7"
  elif [ -n "$venue" ] && rig_lease_resources_resolve "${venue}-cams" >/dev/null 2>&1; then
    res="${venue}-cams"
  fi
  # Set BEFORE the acquire: a TERM while the holder is written still finds our id in the caller's cleanup.
  RIG_LEASE_OURS="${job}-$(date -u +%Y%m%dT%H%M%SZ)-$$"
  if out="$(RIG_LEASE_RESOURCES="$res" rig_lease_acquire "$repo" "$RIG_LEASE_OURS" "" "$job" \
    "$(date -u -d "+900 seconds" +%Y-%m-%dT%H:%M:%SZ)" "$stale")"; then
    echo "[rig-lease] ${out} as ${repo}#${RIG_LEASE_OURS}, held until this run ends"
  else
    RIG_LEASE_OURS=""
    echo "ERROR: refused -- the rig lease is held: ${out#RIG_LEASE_HELD_BY=}. Nothing was touched." >&2
    return 1
  fi
  if why="$(rig_held_reason "$stale" "$RIG_LEASE_OURS" "$res")"; then
    echo "ERROR: refused -- ${why}. Nothing was touched." >&2
    return 1
  fi
  # issue 1588: a camera no strih lists (cam2 the painter, cam5 in the joint layout) is a home-rig box,
  # guarded by the home strih/stream (deploy-fleet's reading since fac3b8d545); each operator host wins
  # on its own. A fact-file error or an empty fact dir still refuses.
  strih="${STRIH_HOST:-}" stream="${STREAM_HOST:-}"
  if [ -z "$strih" ] || [ -z "$stream" ]; then
    if [ -n "${6-}" ]; then
      hosts="$(_stray_session_venue_hosts "$venue")"
    else
      hosts="$(stray_session_hosts_for_home_camera "$cam" "$DANTESYNC_FLEET_HOME_VENUE")"
    fi || { echo "ERROR: refused -- the strih/stream of ${cam}'s venue cannot be resolved for the rig-busy guard. Nothing was touched." >&2; return 1; }
    strih="${strih:-${hosts%% *}}" stream="${stream:-${hosts##* }}"
  fi
  (stray_session_check_assert "$obs_dir" "$strih" "$stream" "$purpose") \
    || { echo "ERROR: refused -- strih or stream records or streams (the rig-busy guard above). Nothing was touched." >&2; return 1; }
}

cambox_live_session_init() {
  LOCAL_TMP="" REMOTE_STAGE="" RIG_LEASE_OURS=""
  CAMBOX_LIVE_SSH_OPTS=(-o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null
    -o ConnectTimeout="${SSH_TIMEOUT:-10}" -o ServerAliveInterval=10 -o ServerAliveCountMax=6)
  trap cambox_live_cleanup EXIT
  trap 'exit 130' INT
  trap 'exit 143' TERM
}

cambox_live_ssh() {
  sshpass -p "$CAM_PW" ssh "${CAMBOX_LIVE_SSH_OPTS[@]}" "root@$DIAL" "$@"
}

cambox_live_cleanup() {
  if [ -n "${REMOTE_STAGE:-}" ]; then
    cambox_live_ssh "rm -rf -- '$REMOTE_STAGE'" </dev/null >/dev/null 2>&1 \
      || echo "WARNING: could not remove $REMOTE_STAGE on $CAMERA (tmpfs: gone at the next boot)" >&2
  fi
  if [ -n "${LOCAL_TMP:-}" ]; then rm -rf -- "$LOCAL_TMP"; fi
  if [ -n "${RIG_LEASE_OURS:-}" ]; then rig_lease_release "$RIG_LEASE_OURS" >&2 || true; fi
}

cambox_live_stage_make() {
  local name="${1:?stage name required}" base="${2:-/tmp}" answer re
  case "$base" in /tmp | /dev/shm) ;; *) echo "ERROR: no stage directory is made in '$base' -- nothing was changed" >&2; return 1 ;; esac
  local LC_ALL=C lower='abcdefghijklmnopqrstuvwxyz' upper='ABCDEFGHIJKLMNOPQRSTUVWXYZ' digit='0123456789'
  answer="$(cambox_live_ssh "mktemp -d ${base}/${name}.XXXXXX" </dev/null)" \
    || { echo "ERROR: cannot make a stage directory on $CAMERA ($DIAL) -- nothing was changed" >&2; return 1; }
  re="^${base}/${name}[.][${lower}${upper}${digit}]{6}\$"
  if ! [[ $answer =~ $re ]]; then
    echo "ERROR: $CAMERA answered '$answer' for its stage directory -- nothing was changed" >&2
    return 1
  fi
  REMOTE_STAGE="$answer"
}

cambox_live_run_program() {
  local program="${1:?program required}" rc=0
  trap '' HUP INT TERM
  printf '%s\n' "$program" | setsid -w sshpass -p "$CAM_PW" ssh "${CAMBOX_LIVE_SSH_OPTS[@]}" "root@$DIAL" bash -s || rc=$?
  trap 'exit 129' HUP
  trap 'exit 130' INT
  trap 'exit 143' TERM
  if [ "$rc" = 255 ]; then
    echo "WARNING: the connection to $CAMERA was lost: its program may still run and read ${REMOTE_STAGE:-its stage}, left there (tmpfs)" >&2
    REMOTE_STAGE=""
    cambox_live_wait_lost_program
  fi
  return "$rc"
}

# After a lost connection the rig lease (the caller's EXIT trap) must outlive the program on the camera:
# asked until no `bash -s` of root runs there, at most CAMBOX_LIVE_LOST_WAIT_S (default 180).
cambox_live_wait_lost_program() {
  local t0="$SECONDS" rc
  while [ $((SECONDS - t0)) -lt "${CAMBOX_LIVE_LOST_WAIT_S:-180}" ]; do
    rc=0
    cambox_live_ssh "pgrep -u 0 -fx 'bash -s' >/dev/null" </dev/null 2>/dev/null || rc=$?
    if [ "$rc" = 1 ]; then
      echo "$CAMERA answers again and its program has ended; its outcome is unknown, so run --apply again" >&2
      return 0
    fi
    sleep "${CAMBOX_LIVE_LOST_POLL_S:-5}"
  done
  echo "WARNING: $CAMERA gave no sign that its program ended; check it before anything else uses it" >&2
}
