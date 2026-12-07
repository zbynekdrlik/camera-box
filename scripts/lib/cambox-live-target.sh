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
#     STRIH_HOST / STREAM_HOST (when both set) override the venue's strih/stream; RIG_LEASE_STALE_SECS.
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
  venue="$(remote_log_camera_venue "$cam" 2>/dev/null)" || venue=""
  res="all"
  if [ -n "$venue" ] && rig_lease_resources_resolve "${venue}-cams" >/dev/null 2>&1; then res="${venue}-cams"; fi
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
  if why="$(rig_held_reason "$stale" "$RIG_LEASE_OURS")"; then
    echo "ERROR: refused -- ${why}. Nothing was touched." >&2
    return 1
  fi
  strih="${STRIH_HOST:-}" stream="${STREAM_HOST:-}"
  if [ -z "$strih" ] || [ -z "$stream" ]; then
    hosts="$(stray_session_hosts_for_camera "$cam")" \
      || { echo "ERROR: refused -- the strih/stream of ${cam}'s venue cannot be resolved for the rig-busy guard. Nothing was touched." >&2; return 1; }
    strih="${hosts%% *}" stream="${hosts##* }"
  fi
  (stray_session_check_assert "$obs_dir" "$strih" "$stream" "$purpose") \
    || { echo "ERROR: refused -- strih or stream records or streams (the rig-busy guard above). Nothing was touched." >&2; return 1; }
}
