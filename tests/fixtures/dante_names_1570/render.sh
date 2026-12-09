#!/usr/bin/env bash
# issue 1570 byte-identity net: what one box's program Dante device name reaches. Reads no box.
set -euo pipefail
#
# Usage: render.sh REPO_ROOT BOX WORKDIR
#
# Prints, section by section, every text the device name of BOX reaches: the program Dante facts, the rendered
# dante-input.toml and seed manifest, the dtray names, the verify rows (good, wrong and missing TOML), the
# E2E marks / labels / folded block. The committed strih-snv.golden / stream-snv.golden were captured from
# origin/dev 70bba4894c (before the name came from the facts); the test renders today's tree against them.
# The SNV line of issue 1570 (9.12.2026) regenerated both from the new facts: the same text with only the
# device name renamed (strih-obs -> strih-snv-obs, stream-obs -> stream-snv-obs), checked word for word.
# WORKDIR is an empty scratch dir; its path is printed as <WORK>.

ROOT="${1:?repo root required}"
BOX="${2:?box name required}"
WORK="${3:?work dir required}"
LIB="${ROOT}/scripts/lib"
# shellcheck source=scripts/lib/strih-provision.sh
. "${LIB}/strih-provision.sh"
# shellcheck source=scripts/lib/obs-box-role.sh
. "${LIB}/obs-box-role.sh"
# shellcheck source=scripts/lib/dtray.sh
. "${LIB}/dtray.sh"
# shellcheck source=scripts/lib/strih-pipewire-purge.sh
. "${LIB}/strih-pipewire-purge.sh"
# shellcheck source=scripts/lib/program-audio-rx.sh
. "${LIB}/program-audio-rx.sh"
# shellcheck source=scripts/lib/program-audio-continuity.sh
. "${LIB}/program-audio-continuity.sh"

ok() { printf 'OK|%s\n' "$*"; }
bad() { printf 'BAD|%s\n' "$*"; }
note() { printf 'NOTE|%s\n' "$*"; }
section() { printf '=== %s ===\n' "$1"; }
ROWS=$'Program L\tfake-tx\tMIX L\nProgram R\tfake-tx\tMIX R'

status_line() { # TIME DELIVERED
  printf '%s: dante-input status: clock=media holdover=0 gm=00aabb polls=1 re_anchors=0 rx_packets=1 rx_loss=0 rx_gaps=0 rx_late=0 socket_drops=0 blocks=1 underruns=0 overruns=0 delivered_frames=%s rx_holes=0 rx_written_late=0 late_blocks=0 rebootstraps=0 max_process_us=40 obs_dropped=0 max_obs_us=30\n' "$1" "$2"
}

block_line() {
  python3 -c 'import json,sys; b=json.load(open(sys.argv[1])); print(sorted((k, v["device"], v["verdict"]) for k, v in b.items() if isinstance(v, dict)))' "${WORK}/block.json"
}

main() {
  strih_box_load "$BOX"
  section facts
  strih_box_parse_file "$(strih_box_dir)/${BOX}.env" | grep "^STRIH_DANTE_[DNRT]"   # the program Dante facts only
  section device
  strih_dante_input_device
  strih_dante_input_ports "$(strih_lx_dante_devices)"
  section seed-manifest
  obs_box_seed_manifest_json
  section dante-input-toml
  strih_dante_input_toml fake0.70 "$(strih_dante_input_ports "$(strih_lx_dante_devices)")" "$ROWS" | tee "${WORK}/good.toml"
  section dtray
  dtray_expected_devices
  DTRAY_DEVICES_DIR="${WORK}/devices" DTRAY_DEVICES_RECORD="${WORK}/record" dtray_devices_apply
  cat "${WORK}/record"
  section purge
  printf '[[participant]]\nname = "x"\nadapter = "vban"\n' >"${WORK}/hub.toml"
  STRIH_PW_PURGE_TOML="${WORK}/hub.toml" strih_pipewire_purge_why || true
  section rx-key
  program_audio_rx_key "$BOX"
  section verify-rows
  printf 'dante_input' >"${WORK}/kind"
  printf 'channel_verdict=ok\nchannel_detail=both\n' >"${WORK}/channels"
  { echo "12:00:00.000: dante-input start: config=x name=$(strih_dante_input_device) device_rate=96000 converts=true sample_rate=48000 iface=fake0.70"
    status_line 12:00:10.000 4800; } >"${WORK}/obs.log"
  sed 's/^name = .*/name = "another-obs"/' "${WORK}/good.toml" >"${WORK}/wrong.toml"
  local t
  for t in good wrong missing; do
    STRIH_DANTE_RX_PIN_ROOT="${WORK}/root" STRIH_DANTE_INPUT_TOML="${WORK}/${t}.toml" STRIH_DANTE_INPUT_WAIT_S=0 \
      STRIH_DANTE_INPUT_KIND_FILE="${WORK}/kind" STRIH_PROGRAM_VBAN_CHANNELS_FILE="${WORK}/channels" \
      strih_dante_input_grade scn 127.0.0.1 "${WORK}/obs.log"
  done
  section e2e
  local host; host="$(obs_fleet_host "$BOX")"
  { echo x; status_line 10:00:00.000 1000; echo x; echo x; status_line 10:00:10.000 2000; status_line 10:00:20.000 3000; } >"${WORK}/win.log"
  if [ "$(strih_box_role)" = strih ]; then
    printf '#!/bin/bash\nif [ "$1" = count ]; then echo 3; else cat "%s/win.log"; fi\n' "$WORK" >"${WORK}/read.sh"
    printf '#!/bin/bash\nexit 1\n' >"${WORK}/noread.sh"
    chmod +x "${WORK}/read.sh" "${WORK}/noread.sh"
    export STRIH="$host" PROGRAM_AUDIO_CONTINUITY_READ_CMD="${WORK}/noread.sh" \
      PROGRAM_AUDIO_CONTINUITY_STRIH_READ_CMD="${WORK}/read.sh" PROGRAM_AUDIO_CONTINUITY_STEP_S=0 PROGRAM_AUDIO_CONTINUITY_WAIT_S=0
    program_audio_continuity_mark start "$WORK" fake 2>/dev/null
    program_audio_continuity_mark stop "$WORK" fake 2>/dev/null
    echo '{}' >"${WORK}/block.json"
    _program_audio_continuity_strih_gate "$WORK" "${WORK}/block.json" 2>/dev/null
    block_line
    rm -f "${WORK}"/program-audio-continuity-strih-*.mark
    echo '{}' >"${WORK}/block.json"
    _program_audio_continuity_strih_gate "$WORK" "${WORK}/block.json" 2>/dev/null
    block_line
  else
    stream_program_dante_input "$host"
    local dev; dev="$(stream_program_dante_input "$host")"; dev="${dev%% *}"
    echo '{}' >"${WORK}/block.json"
    PROGRAM_AUDIO_CONTINUITY_STEP_S=0 PROGRAM_AUDIO_CONTINUITY_WAIT_S=0 \
      _program_audio_continuity_stream_dante "${ROOT}/scripts" "$dev" "${WORK}/win.log" 1 3 3 "${WORK}/block.json"
    block_line
  fi
}

# the media clock row names the pinned dstack version, which moves with every obs pin
main 2>&1 | sed -e "s#${WORK}#<WORK>#g" -e "s#$(obs_fleet_host "$BOX")#<HOST>#g" -e "/) media clock: /d"
