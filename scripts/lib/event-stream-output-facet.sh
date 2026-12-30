#!/usr/bin/env bash
# airuleset:script-ok source-only lib (defines functions only, no top-level statements that act) --
# sourcing runs in the CALLER's shell (rig-mode.sh / recording-e2e.sh, `set -euo pipefail`), so strict
# mode here would leak into it. Every public function returns 0 and is safe as a bare statement.
#
# scripts/lib/event-stream-output-facet.sh -- issue 1575 (owner 6.12.2026): the live "stream output
# zero-loss" verdict of the OBS boxes, read for the EVENT-mode contract (scripts/event_assert.py item
# `stream_output`) and the E2E `[0/8]` preflight.
#
# WHY: on 5.12.2026 the stream output stuttered ~18 min (render lagged, `JXS PGM src` relocked, GPU
# capped at 780 MHz) while every check read the input side clean. Each OBS box's `:8899` server keeps a
# sliding window of what leaves it and what its consumers receive (scripts/bundle_state_output.py);
# this lib only fetches that window over HTTP and grades it on dev1 with the SAME pure function the
# server uses (scripts/stream_output_verdict.py). PASSIVE: one HTTP GET per box, served from memory;
# no ssh, no OBS-WebSocket.
#
# Public API:
#   event_stream_output_json HERE NAME HOST [NAME HOST ...] -> one JSON object {NAME: <verdict> | null}
#       on stdout; <verdict> is `stream_output_verdict.py check`'s JSON line, null = no JSON came back
#       (the script missing, a hang past EVENT_STREAM_OUTPUT_TIMEOUT, default 20 s). An unreachable
#       server still yields a verdict (UNKNOWN, its reason named), never a pass. EVENT_STREAM_OUTPUT_PORT
#       (default 8899, the bundle-state server) is the test seam.
#   event_stream_output_gate HERE NAME HOST [NAME HOST ...] -> the E2E preflight: one line per box,
#       rc 0 iff every box reads PASS (box_only accepted: nothing is streamed before the run), else 1.
#       While any box reads UNKNOWN (a window still filling after a restart) it re-reads every
#       EVENT_STREAM_OUTPUT_POLL_S (20 s) for at most EVENT_STREAM_OUTPUT_SETTLE_S (240 s); FAIL is final.
#       A box whose server answers 404 on the route (no live counter) reads FAIL at once (issue 1553,
#       owner 8.12.2026); the issue-1575 rollout opt-in that read it as a NOTE is retired.
#   event_recording_space_json NAME HOST [NAME HOST ...] -> {NAME: free bytes of the volume OBS records to |
#       null} from the same server's /record-dir-stats.json (issue 1565, event_assert item `recording_space`).

event_recording_space_json() {
  local obj="{}" v port="${EVENT_STREAM_OUTPUT_PORT:-8899}"
  [[ $port =~ ^[123456789][0123456789]{0,4}$ ]] || port=8899
  while [ "$#" -ge 2 ]; do
    v="$(curl -fsS -m 10 "http://$2:${port}/record-dir-stats.json" 2>/dev/null | jq -c '.free_bytes | numbers' 2>/dev/null || true)"
    obj="$(jq -c --arg k "$1" --argjson v "${v:-null}" '. + {($k): $v}' <<<"$obj")" || obj="{}"
    shift 2
  done
  printf '%s\n' "$obj"
}

_event_stream_output_one() {
  local here="$1" host="$2" t="${EVENT_STREAM_OUTPUT_TIMEOUT:-20}"
  [[ $t =~ ^[123456789][0123456789]*$ ]] || t=20
  local port="${EVENT_STREAM_OUTPUT_PORT:-8899}"
  [[ $port =~ ^[123456789][0123456789]{0,4}$ ]] || port=8899
  timeout "$t" python3 "$here/stream_output_verdict.py" check \
    --url "http://${host}:${port}/stream-output.json" 2>/dev/null || true
}

event_stream_output_json() {
  local here="$1" obj="{}" name host v
  shift
  while [ "$#" -ge 2 ]; do
    name="$1" host="$2"
    shift 2
    v="$(_event_stream_output_one "$here" "$host" | tail -n 1)"
    if [ -z "$v" ] || ! jq -e 'type == "object"' >/dev/null 2>&1 <<<"$v"; then
      v="null"
    fi
    obj="$(jq -c --arg k "$name" --argjson v "$v" '. + {($k): $v}' <<<"$obj")" || obj="{}"
  done
  printf '%s\n' "$obj"
  return 0
}

