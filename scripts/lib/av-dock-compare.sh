#!/usr/bin/env bash
# airuleset:script-ok source-only lib (one function, no shell options): the caller owns the strict mode.
#
# scripts/lib/av-dock-compare.sh -- issue 1553: the release test's A/V value against the stream OBS dock's
# (scripts/av_dock_compare.py). Runs after program_audio_continuity_gate, which copies the log it reads.
#
#   av_dock_compare_gate HERE DIR VERDICT_JSON   rc 0 = they agree (or this OBS has no value), 1 = red
av_dock_compare_gate() {
  local rc=0
  # no verdict file: the merge itself failed and the run is red already
  [ -s "${3-}" ] || return 0
  python3 "$1/av_dock_compare.py" --dir "$2" --verdict-json "$3" 2>&1 | sed 's/^/    /' || rc=1
  return "$rc"
}
