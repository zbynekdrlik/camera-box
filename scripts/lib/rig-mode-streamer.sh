#!/usr/bin/env bash
# airuleset:script-ok source-only lib (defines functions only; the caller, rig-mode.sh, owns the strict mode)
# scripts/lib/rig-mode-streamer.sh -- issue 1759: TEST and EVENT on a stream computer that streamer has, OBS switched off.
#
#   stream_program_resolve HOST   asks the stream computer once who makes the broadcast and sets STREAM_PROGRAM
#                                 (streamer | obs). One that does not answer is taken for an OBS one, whose steps then
#                                 fail by name.
#   stream_streamer               rc 0 = streamer has it
#   stream_streamer_skips WHAT    rc 0 and one line = the step WHAT is of the OBS there, and streamer has the computer
#   streamer_facts ACTION HOST [ARG...]   scripts/streamer_rig_facts.py

STREAM_PROGRAM="${STREAM_PROGRAM:-obs}"

stream_program_resolve() {
  local doc
  STREAM_PROGRAM=obs
  doc="$(curl -fsS --max-time 5 "http://${1}:${STREAMER_PORT:-8785}/api/status" 2>/dev/null || true)"
  if [[ "$doc" =~ \"app\":\ ?\"streamer\" && "$doc" =~ \"state\":\ ?\"on\" ]]; then STREAM_PROGRAM=streamer; fi
  echo "[stream ${1}] ${STREAM_PROGRAM} makes the broadcast (issue 1759)"
}

stream_streamer() { [ "${STREAM_PROGRAM:-obs}" = streamer ]; }

stream_streamer_skips() {
  stream_streamer || return 1
  echo "    [stream streamer] not done: $1 is of the OBS, which is off (issue 1759)"
}

streamer_facts() {
  local action="$1" host="$2" here
  shift 2
  here="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)" || return 1
  python3 "$here/streamer_rig_facts.py" "$action" --host "$host" --port "${STREAMER_PORT:-8785}" "$@"
}
