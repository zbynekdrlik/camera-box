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
end=$((SECONDS + SECS))
viewer() {
  local k="$1" conns=0 bytes=0 got left
  # a stop before SECS (the E2E stops the load after the recording) still reports this viewer
  trap 'echo "phones: viewer ${k} connections=${conns} bytes=${bytes}"; exit 0' TERM INT
  while [ "$SECONDS" -lt "$end" ]; do
    left=$((end - SECONDS))
    got="$(curl -s -m "$left" -o /dev/null -w '%{size_download}' "$URL" || true)"
    conns=$((conns + 1))
    [[ "$got" =~ ^[0123456789]+$ ]] && bytes=$((bytes + got))
    [ "$SECONDS" -lt "$end" ] && sleep 1
  done
  echo "phones: viewer ${k} connections=${conns} bytes=${bytes}"
}
trap 'wait; exit 0' TERM INT
for k in $(seq 1 "$N"); do viewer "$k" & done
wait
