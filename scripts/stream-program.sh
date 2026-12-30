#!/usr/bin/env bash
# stream-program -- issue 1744: which program makes the broadcast on this stream box, OBS or streamer. Run on the box as
# the user of the desktop. Kept over a reboot. The two never run together: both take the port of the strih's program,
# the Dante device and the encoder.
#
#   stream-program status     what is chosen and what runs (reads only)
#   stream-program streamer   OBS off, streamer on; when it does not come up, back to OBS
#   stream-program obs        streamer off, OBS on
#
# The broadcast is interrupted from the stop of one until the other sends. rc 0 = done and read back, 1 = not done
# (what runs is said).
# OBS is switched through obs-rig, which keeps its "off" over a reboot (issue 1561).
# Seams (tests): STREAM_PROGRAM_OBS_URL, STREAM_PROGRAM_URL, STREAM_PROGRAM_WAIT_S, STREAM_PROGRAM_STEADY_S; systemctl and
# curl on PATH.
set -euo pipefail

OBS_URL="${STREAM_PROGRAM_OBS_URL:-http://127.0.0.1:8897}"
URL="${STREAM_PROGRAM_URL:-http://127.0.0.1:8785}"
WAIT_S="${STREAM_PROGRAM_WAIT_S:-40}"
STEADY_S="${STREAM_PROGRAM_STEADY_S:-3}"
OBS=strih-obs.service
ENGINE=streamer-engine.service
TARGET=streamer.target

say() { echo "stream-program: $*"; }
user() { systemctl --user "$@"; }
# word UNIT -> its ActiveState; `unread` when systemd does not answer, never a guess
word() { user show -p ActiveState --value "$1" 2>/dev/null || echo unread; }

# wait_for WHAT COMMAND... -> rc 0 as soon as COMMAND succeeds, 1 after WAIT_S
wait_for() {
  local what="$1" n
  shift
  for ((n = 0; n < WAIT_S; n++)); do
    if "$@"; then return 0; fi
    sleep 1
  done
  say "after ${WAIT_S} s still not: ${what}" >&2
  return 1
}
gone() { case "$(word "$1")" in inactive | failed) return 0 ;; *) return 1 ;; esac; }
# every part has ended: streamer-ndi holds the NDI port of OBS a moment longer than the engine
streamer_gone() {
  local f
  for f in "$HOME"/.config/systemd/user/streamer-*.service; do gone "${f##*/}" || return 1; done
}
runs() { [ "$(word "$1")" = active ]; }
# the server answers also while the engine starts again and again, so the engine must stay the same process
up() {
  local pid
  runs "$ENGINE" && curl -fsS -m 3 -o /dev/null "$URL/api/status" 2>/dev/null || return 1
  pid="$(user show -p MainPID --value "$ENGINE")" && sleep "$STEADY_S" || return 1
  runs "$ENGINE" && [ "$(user show -p MainPID --value "$ENGINE")" = "$pid" ]
}

obs_switch() { curl -fsS -m 130 -o /dev/null -X PUT -H 'Content-Type: application/json' -d "{\"state\":\"$1\"}" "$OBS_URL/api/state"; }

to_obs() {
  if ! user stop "$TARGET" || ! user disable --quiet "$TARGET" || ! wait_for "streamer has ended" streamer_gone; then
    say "streamer could not be ended; OBS is left as it is ($(word "$OBS"))" >&2; return 1
  fi
  obs_switch on || { say "obs-rig did not switch OBS on" >&2; return 1; }
  wait_for "OBS runs" runs "$OBS"
}

to_streamer() {
  if [ ! -e "$HOME/.config/systemd/user/$ENGINE" ] || [ ! -s "$HOME/.config/streamer/engine.env" ]; then
    say "streamer is not installed here; nothing was changed" >&2; return 1
  fi
  obs_switch off || { say "obs-rig did not switch OBS off; nothing else was changed" >&2; return 1; }
  if wait_for "OBS has ended" gone "$OBS" && user enable --quiet "$TARGET" && user start "$TARGET" \
      && wait_for "streamer runs and answers" up; then
    return 0
  fi
  say "streamer did not come up: back to OBS" >&2
  if to_obs; then say "OBS runs again" >&2; else say "OBS DOES NOT RUN EITHER" >&2; fi
  return 1
}

status() {
  echo "OBS: $(word "$OBS"), switched $(curl -fsS -m 5 "$OBS_URL/api/status" 2>/dev/null \
    | python3 -c 'import json, sys; print(json.load(sys.stdin)["state"])' 2>/dev/null || echo unread)"
  echo "streamer: engine $(word "$ENGINE"), $(user is-enabled "$TARGET" 2>/dev/null || true)"
}

case "${1:-}" in
  status) status ;;
  obs | streamer)
    "to_$1" || exit 1
    say "$1 makes the broadcast now" ;;
  *) sed -n '2,13p' "$0" | sed 's/^# \{0,1\}//'; exit 2 ;;
esac
