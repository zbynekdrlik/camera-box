#!/usr/bin/env bash
# airuleset:script-ok source-only lib (functions only) -- the scripts/lib/*.sh convention: sourcing runs in the
# CALLER's shell, so strict mode here would leak into it.
#
# scripts/lib/program-audio-tones.sh -- issue 1659: every sample of the program sound, from cam2 to the recording of the stream.
# The counters at the inputs of OBS do not see a hole that FOH or mbc mixed into a gapless flow. While the E2E records,
# cam2's painter plays two quiet high tones (vstack#151, from v1.9.39) and program_audio_tones.py finds in the
# recording where they jump, click or stop. The owner allowed the tones ONLY while the test records (23.12.2026).
#   program_audio_tones_on CAM2 SECONDS       ask the painter and wait for its row `on`. SECONDS ends them by itself.
#   program_audio_tones_off CAM2 [DIR]        end them; the painter's rows go to DIR/program-audio-tones.csv
#   program_audio_tones_gate HERE STREAM STREAM_REC DIR VERDICT_JSON
#       rc 0 = the recording PASSes; everything else fails the run, also "not measurable". The strih's recording has
#       no tones: its sound is FOH's mix for the hall (PA 0DB), and cam2 is rightly not in it (measured 24.12.2026).
# on/off are always rc 0: without tones the gate reads UNKNOWN and fails the run there.
#   dante_loss_mark HERE DIR before|after     the lost blocks of the sound programs on mbc and FOH (dante_loss_figures.py);
#       `after` first waits the 12 s in which dasio hands its last counts over. The gate compares the two reads:
#       the block dante_loss of the verdict, everything but PASS fails the run. Master Ableton on FOH counts
#       nothing (it plays on the Yamaha card): there only the tones show a loss.
# Seams (tests): PROGRAM_AUDIO_TONES_REQUEST / _LOG (cam2's two files), _WAIT_S; DANTE_LOSS_DEVICES, DANTE_LOSS_SETTLE_S.

_program_audio_tones_cam2() {
  timeout 30 sshpass -p "${CAM_PW:-}" ssh -n -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null \
    -o LogLevel=ERROR -o ConnectTimeout=10 "root@$1" "$2"
}

program_audio_tones_on() {
  local req="${PROGRAM_AUDIO_TONES_REQUEST:-/run/rig-pilot-tones}" log="${PROGRAM_AUDIO_TONES_LOG:-/run/rig-pilot-tones.csv}" row
  # only a row written after the request counts
  row="$(_program_audio_tones_cam2 "$1" "n=\$(wc -l < '$log' 2>/dev/null || echo 0); echo '$2' > '$req'
    for _ in \$(seq $((${PROGRAM_AUDIO_TONES_WAIT_S:-10} * 5))); do
      r=\$(tail -n +\$((n + 1)) '$log' 2>/dev/null | grep -m 1 -E '^(on|refused),') && break; sleep 0.2
    done; echo \"\$r\"" 2>/dev/null)" || row=""
  case "$row" in
    on,*) echo "    [program-audio] issue 1659: cam2's two quiet tones are on (for at most $2 s)" ;;
    *) echo "    WARNING: [program-audio] issue 1659: cam2's tones are not on (${row:-no answer of the painter}) -- the run will fail on them" >&2
       program_audio_tones_off "$1" ;;
  esac
}

program_audio_tones_off() {
  local req="${PROGRAM_AUDIO_TONES_REQUEST:-/run/rig-pilot-tones}" log="${PROGRAM_AUDIO_TONES_LOG:-/run/rig-pilot-tones.csv}" rows
  rows="$(_program_audio_tones_cam2 "$1" "rm -f '$req'; sleep 1; cat '$log' 2>/dev/null; true" 2>/dev/null)" \
    || echo "    WARNING: [program-audio] issue 1659: cam2 did not answer; its tones end by themselves" >&2
  [ -z "${2:-}" ] || [ -z "$rows" ] || printf '%s\n' "$rows" >"$2/program-audio-tones.csv" || true
}

# The ids are the devices' own, given by dasio on issue 1659 (the address in hex + the number of the device on it).
# issue 1599: the stream comes from smixer (device 3 on mbc) since 26.12.2026; Live's mbc-snv is only the way back
# (dcontroller#375). smixer hands over no counts of its own program yet (smixer#46): DANTE_LOSS_NO_APP names it.
DANTE_LOSS_DEVICES="${DANTE_LOSS_DEVICES:-smixer-snv=mbc.lan/00000a4d07200003 band-snv=fohabl.lan/00000a4d071e0001}"
DANTE_LOSS_NO_APP="${DANTE_LOSS_NO_APP:-smixer-snv}"

dante_loss_mark() {
  local -a devices
  read -ra devices <<<"$DANTE_LOSS_DEVICES"
  [ "$3" != after ] || sleep "${DANTE_LOSS_SETTLE_S:-12}"
  python3 "$1/dante_loss_figures.py" read --out "$2/dante-loss-$3.json" "${devices[@]}" \
    || echo "    WARNING: [dante-loss] issue 1659: the $3 read failed -- the run will fail on it" >&2
}

# _program_audio_tones_fetch HOST RECORDING OUT -> the sound of RECORDING without its picture, nothing decoded there.
_program_audio_tones_fetch() {
  timeout 300 sshpass -p "${STRIH_PW:-newlevel}" ssh -n -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null \
    -o LogLevel=ERROR -o ConnectTimeout=10 "${STRIH_USER:-newlevel}@$1" \
    "nice -n 19 ionice -c 3 ffmpeg -v error -nostdin -i $(printf %q "$2") -map 0:a:0 -c copy -f matroska -" >"$3"
}

program_audio_tones_gate() {
  local here="$1" stream="$2" rec="$3" dir="$4" verdict="$5" rc=0
  echo "[program-audio] issue 1659: every sample of the sound from cam2 to the recording of the stream -- BLOCKING"
  rm -f "$dir/tones-stream.json"
  if [ -n "$rec" ] && _program_audio_tones_fetch "$stream" "$rec" "$dir/tones-stream.mka"; then
    python3 "$here/program_audio_tones.py" "$dir/tones-stream.mka" >"$dir/tones-stream.json" || true
  fi
  python3 - "$dir" "$verdict" <<'PY' || rc=1
import json, os, sys
d, path = sys.argv[1:]
try:
    with open(os.path.join(d, "tones-stream.json")) as f:
        rec = json.load(f)
except (OSError, ValueError):
    rec = {"verdict": "UNKNOWN", "channels": [{"verdict": "UNKNOWN", "reason": "its sound could not be read", "events": []}]}
out = {"verdict": rec["verdict"], "channels": rec["channels"]}
try:
    with open(os.path.join(d, "program-audio-tones.csv")) as f:
        out["cam2_underruns"] = sum(line.startswith("underrun,") for line in f)
except OSError:
    out["cam2_underruns"] = None
for i, c in enumerate(rec["channels"]):
    print("    [tones] stream channel %d: %s %s %s" % (i + 1, c["verdict"], c.get("reason") or "", c.get("events", [])[:5]))
if out["cam2_underruns"]:
    print("    [tones] cam2's own sound card ran dry %d times: such a hole is not the path's" % out["cam2_underruns"])
try:
    with open(path) as f:
        doc = json.load(f)
except (OSError, ValueError):
    doc = {}
out.update({"pass": out["verdict"] == "PASS", "gates_overall_pass": True})
doc["program_audio_tones"] = out
with open(path + ".tmp", "w") as f:
    json.dump(doc, f, indent=1)
os.replace(path + ".tmp", path)
sys.exit(out["verdict"] != "PASS")
PY
  python3 "$here/dante_loss_figures.py" compare "$dir/dante-loss-before.json" "$dir/dante-loss-after.json" --verdict "$verdict" \
    --no-app "$DANTE_LOSS_NO_APP" || rc=1
  return "$rc"
}
