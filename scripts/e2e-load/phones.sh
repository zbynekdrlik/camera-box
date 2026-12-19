#!/usr/bin/env bash
# The cameramen's phone previews of the intercom (issue 1569): N viewers of the hub's MJPEG stream.
set -euo pipefail
# Usage: phones.sh N SECS URL
# Each viewer reconnects one second after its stream ends (the hub closes a stream after 5 s without
# a frame). Prints one `phones: viewer K connections=C bytes=B` line per viewer when SECS are over.
N="${1:?viewers}"
SECS="${2:?seconds}"
URL="${3:?mjpeg url}"
[[ "$N" =~ ^[0123456789]{1,2}$ ]] && [[ "$SECS" =~ ^[0123456789]{1,6}$ ]] || { echo "phones: bad N or SECS" >&2; exit 2; }
# Preflight (owner 18.12.2026: a load that does not reach its target must stop the run at once, not
# after the whole window): the stream must deliver bytes within 3 s, else this exits and the caller's
# check reads the phones as down, naming this line.
probe="$(curl -s -m 3 -o /dev/null -w '%{size_download}' "$URL" || true)"
[[ "$probe" =~ ^[0123456789]+$ ]] && [ "$probe" -gt 0 ] \
  || { echo "preflight: phones: ${URL} gave no picture in 3 s (${probe:-no answer}) -- the phone load cannot run" >&2; exit 3; }
echo "preflight: phones: ${URL} answers (${probe} bytes in 3 s)" >&2
end=$((SECONDS + SECS))
viewer() {
  local k="$1" conns=0 bytes=0 got left
  # a stop before SECS (the E2E stops the load after the recording) still reports this viewer
  trap 'echo "phones: viewer ${k} connections=${conns} bytes=${bytes}"; exit 0' TERM INT
  while [ "$SECONDS" -lt "$end" ]; do
    left=$((end - SECONDS))
    # at most 5 s per pull: the hub's stream never ends while it has frames, so one pull of the whole
    # window counted nothing until it returned, and a stop before the end reported bytes=0 (PP 18.12.2026)
    [ "$left" -le 5 ] || left=5
    got="$(curl -s -m "$left" -o /dev/null -w '%{size_download}' "$URL" || true)"
    conns=$((conns + 1))
    [[ "$got" =~ ^[0123456789]+$ ]] && bytes=$((bytes + got))
    [ "$SECONDS" -lt "$end" ] && sleep 1
  done
  echo "phones: viewer ${k} connections=${conns} bytes=${bytes}"
}
# The trap never waits (issue 1569): on bash 5.3 a `wait` inside it spins at full CPU and fills the log when
# the second TERM arrives (`timeout` passes the signal on to the group that already got it). A signal only
# ends the current wait below; the viewers report and end on their own.
trap : TERM INT
pids=()
for k in $(seq 1 "$N"); do viewer "$k" & pids+=("$!"); done
for p in ${pids[@]+"${pids[@]}"}; do
  until wait "$p"; do kill -0 "$p" 2>/dev/null || break; done
done
