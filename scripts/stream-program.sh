#!/usr/bin/env bash
# stream-program -- issue 1744: which program makes the broadcast on this stream box, OBS or streamer. Run on the box as
# the user of the desktop. Kept over a reboot. The two never run together: both take the port of the strih's program,
# the Dante device and the encoder.
#
#   stream-program status     what is chosen and what runs (reads only)
#   stream-program streamer   OBS off, streamer on; when it does not come up, back to OBS
#   stream-program obs        streamer off, OBS on; it goes on with the broadcast that streamer had
#
# The broadcast is interrupted from the stop of one until the other sends. rc 0 = done and read back, 1 = not done
# (what runs is said), 4 = OBS runs and its broadcast did not begin. The on/off of OBS on :8899 runs `stream-program obs` for people without a login (issue 1759).
# OBS is switched through obs-rig, which keeps its "off" over a reboot (issue 1561).
# Restreamer of this box is told which of the two it is (issue 1779).
# Seams (tests): STREAM_PROGRAM_OBS_URL, STREAM_PROGRAM_URL, STREAM_PROGRAM_RESTREAMER_URL, STREAM_PROGRAM_LIB, STREAM_PROGRAM_WAIT_S, STREAM_PROGRAM_STEADY_S; systemctl and
# curl on PATH.
set -euo pipefail

OBS_URL="${STREAM_PROGRAM_OBS_URL:-http://127.0.0.1:8897}"
URL="${STREAM_PROGRAM_URL:-http://127.0.0.1:8785}"
RESTREAMER_URL="${STREAM_PROGRAM_RESTREAMER_URL:-http://127.0.0.1:8910}"
WAIT_S="${STREAM_PROGRAM_WAIT_S:-40}"
STEADY_S="${STREAM_PROGRAM_STEADY_S:-3}"
LIB="${STREAM_PROGRAM_LIB:-/opt/camera-box}"   # obs_phase2.py, the obs-websocket client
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

# hands_over -> rc 0 when OBS has to go on with a broadcast of streamer. One that hangs cannot say it: then OBS broadcasts,
# because it goes to the Restreamer of this box, and out from there only while somebody has an event running.
hands_over() {
  runs "$ENGINE" || user is-enabled --quiet "$TARGET" 2>/dev/null || return 1
  case "$(curl -fsS -m 3 "$URL/api/v1/state" 2>/dev/null | python3 -c 'import json, sys; print(json.load(sys.stdin)["broadcast"]["on"])' 2>/dev/null || true)" in
    True) return 0 ;;
    False) return 1 ;;
  esac
  say "streamer does not answer whether it broadcasts: OBS will" >&2
}

# obs_broadcasts -> rc 0 when OBS sends; asks it to begin when it does not. Its websocket comes some seconds after it.
obs_broadcasts() {
  timeout 15 python3 - "$LIB" 2>/dev/null <<'PY'
import sys
sys.path.insert(0, sys.argv[1])
import obs_phase2 as obs
ws = obs._conn("127.0.0.1")
if not obs._rpc(ws, "GetStreamStatus", timeout_s=5)["outputActive"]:
    obs._rpc(ws, "StartStream", ignore_err=True, timeout_s=5)
    sys.exit(1)
PY
}

# obs_ends -> OBS ends its broadcast and its recording, and "live" is said when it broadcast. While it sends, OBS asks a
# person before it closes and would be killed after 15 s. One that does not answer is left to that.
obs_ends() {
  timeout 15 python3 - "$LIB" 2>/dev/null <<'PY'
import sys, time
sys.path.insert(0, sys.argv[1])
import obs_phase2 as obs
ws = obs._conn("127.0.0.1")
for what in ("Stream", "Record"):
    on = lambda: obs._rpc(ws, f"Get{what}Status", timeout_s=5)["outputActive"]
    if on():
        if what == "Stream":
            print("live", flush=True)
        obs._rpc(ws, f"Stop{what}", ignore_err=True, timeout_s=5)
        while on():
            time.sleep(0.2)
PY
}
# obs_again -> OBS goes on with the broadcast that obs_ends ended for nothing
obs_again() {
  [ "$had" = live ] || return 0
  wait_for "OBS broadcasts" obs_broadcasts || say "OBS runs WITHOUT the broadcast: press Start Streaming in OBS" >&2
}

# tell_restreamer obs|streamer -> Restreamer asks this program from now on. With the wrong one it takes the end of a
# broadcast for an outage. The broadcast itself does not depend on it, so a failure is only said.
tell_restreamer() {
  local has
  curl -fsS -m 5 -o /dev/null -X PATCH -H 'Content-Type: application/json' -d "{\"broadcast\":{\"app\":\"$1\"}}" \
    "$RESTREAMER_URL/api/v1/config" 2>/dev/null || true
  has="$(curl -fsS -m 5 "$RESTREAMER_URL/api/v1/config" 2>/dev/null \
    | python3 -c 'import json, sys; print(json.load(sys.stdin)["broadcast"]["app"])' 2>/dev/null)" || has="no answer"
  [ "$has" = "$1" ] || say "Restreamer did not take that $1 makes the broadcast (it says: $has); set it on its page" >&2
}

to_obs() {
  if ! user stop "$TARGET" || ! user disable --quiet "$TARGET" || ! wait_for "streamer has ended" streamer_gone; then
    say "streamer could not be ended; OBS is left as it is ($(word "$OBS"))" >&2; return 1
  fi
  obs_switch on || { say "obs-rig did not switch OBS on" >&2; return 1; }
  wait_for "OBS runs" runs "$OBS" || return 1
  tell_restreamer obs
}

to_streamer() {
  if [ ! -e "$HOME/.config/systemd/user/$ENGINE" ] || [ ! -s "$HOME/.config/streamer/engine.env" ]; then
    say "streamer is not installed here; nothing was changed" >&2; return 1
  fi
  local had
  had="$(obs_ends)" || say "OBS does not say what it sends; it is switched off all the same" >&2
  obs_switch off || { say "obs-rig did not switch OBS off; nothing else was changed" >&2; obs_again; return 1; }
  if wait_for "OBS has ended" gone "$OBS" && user enable --quiet "$TARGET" && user start "$TARGET" \
      && wait_for "streamer runs and answers" up; then
    tell_restreamer streamer
    return 0
  fi
  say "streamer did not come up: back to OBS" >&2
  if to_obs; then say "OBS runs again" >&2; obs_again; else say "OBS DOES NOT RUN EITHER" >&2; fi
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
    live=no
    if [ "$1" = obs ] && hands_over; then live=yes; fi
    "to_$1" || exit 1
    if [ "$live" = yes ] && ! wait_for "OBS broadcasts" obs_broadcasts; then
      say "OBS runs WITHOUT the broadcast: press Start Streaming in OBS" >&2; exit 4
    fi
    say "$1 makes the broadcast now" ;;
  *) sed -n '2,13p' "$0" | sed 's/^# \{0,1\}//'; exit 2 ;;
esac
