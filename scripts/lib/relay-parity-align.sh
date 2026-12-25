#!/usr/bin/env bash
# airuleset:script-ok source-only lib (functions only; sourced into recording-e2e.sh, which owns the shell
# options), the camera-box-parity-align.sh convention.
#
# scripts/lib/relay-parity-align.sh -- issue 1651: the E2E installs the pinned shading relay on the cameras
# it measures before the pin gate (issue 1588) grades it, as it does the capture program
# (camera-box-parity-align.sh) and the painter (frame-probe-parity-align.sh). Without it a release run whose
# pin moved stopped at the gate on the old relay (16.12.2026, 23.12.2026).
#
#   relay_parity_align_before_gate NODE_LIST STRIH STREAM
#       NODE_LIST = the "name=user@host" words the version gate gets. A relay that is not this box's pin
#       (shading_pin_version_for_box), or a relay unit without its program, is installed with
#       scripts/bkshading-deploy-relay.sh (rig-busy guard on STRIH/STREAM, the lease of this run, byte
#       check, relay state kept, read-only root). A box without a relay, or one that does not say its
#       version, is left alone and named. ALWAYS returns 0: the pin gate right after is the authority.
#
# Skipped with CAMERA_BOX_VERSION_GATE_NO_MAIN_PIN=1 (an operator's own build stays) and for a box in
# CAMBOX_OFFLINE_ACK. Test seam: RELAY_ALIGN_DEPLOY (the deploy script).
_RPA_HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=scripts/lib/cambox-offline-ack.sh
. "$_RPA_HERE/cambox-offline-ack.sh"
# shellcheck source=scripts/lib/bkshading-relay-version.sh
. "$_RPA_HERE/bkshading-relay-version.sh"
# shellcheck source=scripts/lib/shading-release.sh
. "$_RPA_HERE/shading-release.sh"

relay_parity_align_before_gate() {
  local nodes="${1:-}" strih="${2:-}" stream="${3:-}" tag="[0/8] shading relay align (issue 1651):"
  local deploy="${RELAY_ALIGN_DEPLOY:-$_RPA_HERE/../bkshading-deploy-relay.sh}"
  local -a pairs=()
  local pair name target text live pin rc
  if [ "${CAMERA_BOX_VERSION_GATE_NO_MAIN_PIN:-0}" = 1 ]; then
    echo "$tag SKIPPED -- operator soak, the boxes keep their builds"
    return 0
  fi
  read -r -a pairs <<<"$nodes"
  for pair in "${pairs[@]}"; do
    name="${pair%%=*}"
    target="${pair#*=}"
    ! cambox_offline_ack_is_acked "$name" || continue
    text="$(SSHPASS="${CAM_PW:-newlevel}" sshpass -e ssh -o StrictHostKeyChecking=no -o ConnectTimeout=8 \
      "$target" "$(bkshading_relay_versions_cmd)" 2>/dev/null </dev/null)" || text=""
    live="$(bkshading_relay_versions_field "$text" relay)"
    pin="$(shading_pin_version_for_box "$_RPA_HERE/../.." "$name" 2>/dev/null)" || pin=""
    case "$(bkshading_relay_version_verdict "$pin" "$live")" in
      RELAY-CURRENT) echo "$tag $name already on $pin"; continue ;;
      RELAY-STALE | RELAY-MISSING) ;;
      *) echo "$tag $name not aligned (relay '${live:-no answer}', pin '${pin:-unreadable}'); the pin gate below decides"; continue ;;
    esac
    echo "$tag $name $live -> $pin"
    rc=0
    STRIH_HOST="$strih" STREAM_HOST="$stream" SSH_PASS="${CAM_PW:-newlevel}" \
      "$deploy" --box "$name" --host "${target#*@}" </dev/null || rc=$?
    [ "$rc" -eq 0 ] || echo "$tag WARNING -- the install on $name failed (rc $rc, its lines above name the step); the pin gate below decides"
  done
  return 0
}
