#!/usr/bin/env bash
# Štefan's shading panel during an event (issue 1569): the panel is open, shows every camera's preview
set -euo pipefail
# and he shades actively. Usage: shading.sh SECS PANEL_URL CAM...
#   - the panel loop (shading v0.2.17's own recipe): announce the viewer, pull every camera's
#     preview JPEG, ~3 times a second;
#   - one shading step every ~2 s, round robin: re-write the camera's CURRENT kelvin through the
#     params API (the real write path, no value change, nothing to restore). A camera on program tally,
#     without control or without a kelvin (`state.params.kelvin`: the relay's last read) is skipped.
# Prints `shading: previews=P preview_errors=E steps=S step_errors=F skipped=K` when SECS are over, then for
# every camera that got no step `shading: no step on CAM: <why at the last try>` (dcontroller#259).
SECS="${1:?seconds}"
PANEL="${2:?panel url}"
shift 2
[ "$#" -gt 0 ] || { echo "shading: no camera" >&2; exit 2; }
[[ "$SECS" =~ ^[0123456789]{1,6}$ ]] || { echo "shading: bad SECS" >&2; exit 2; }
end=$((SECONDS + SECS))
previews=0 perr=0 steps=0 serr=0 skipped=0 next_step=$SECONDS i=0
cams=("$@")
declare -A why=() stepped=()
report() {
  local c
  echo "shading: previews=${previews} preview_errors=${perr} steps=${steps} step_errors=${serr} skipped=${skipped}"
  for c in "${cams[@]}"; do
    if [ -z "${stepped[$c]:-}" ] && [ -n "${why[$c]:-}" ]; then echo "shading: no step on $c: ${why[$c]}"; fi
  done
}
# Preflight (owner 18.12.2026): the panel must serve the first camera's preview, else this exits and the
# caller's check reads the shading load as down, naming this line.
curl -s -m 2 -o /dev/null -X POST "$PANEL/api/preview/viewer" || true
curl -sf -m 3 -o /dev/null "$PANEL/api/cameras/${cams[0]}/preview.jpg" \
  || { echo "preflight: shading: ${PANEL} serves no preview of ${cams[0]} -- the shading load cannot run" >&2; exit 3; }
echo "preflight: shading: ${PANEL} serves previews" >&2
trap 'report; exit 0' TERM INT
while [ "$SECONDS" -lt "$end" ]; do
  curl -s -m 2 -o /dev/null -X POST "$PANEL/api/preview/viewer" || true
  for c in "${cams[@]}"; do
    if curl -sf -m 2 -o /dev/null "$PANEL/api/cameras/$c/preview.jpg"; then previews=$((previews + 1)); else perr=$((perr + 1)); fi
  done
  if [ "$SECONDS" -ge "$next_step" ]; then
    c="${cams[$((i % ${#cams[@]}))]}"
    i=$((i + 1))
    next_step=$((SECONDS + 2))
    k="$(curl -s -m 3 "$PANEL/api/cameras" | python3 -c '
import json, sys
try:
    d = json.load(sys.stdin)
except ValueError:
    sys.exit(0)
d = d.get("cameras", d) if isinstance(d, dict) else d
v = next((x for x in d if isinstance(x, dict) and x.get("id") == sys.argv[1]), None)
if v is None:
    sys.exit(print("the panel does not list it"))
k = ((v.get("state") or {}).get("params") or {}).get("kelvin")
if v.get("control") != "ok":
    print(v.get("control") or "its control is not said")
elif v.get("tally") == "pgm":
    print("on program")
elif not isinstance(k, int) or isinstance(k, bool):
    print("its kelvin is not read")
else:
    print(k)
' "$c" 2>/dev/null || true)"
    if [[ "$k" =~ ^[0123456789]{3,5}$ ]]; then
      if curl -sf -m 3 -o /dev/null -X PUT -H 'Content-Type: application/json' -d "{\"kelvin\":$k}" "$PANEL/api/cameras/$c/params"; then
        steps=$((steps + 1)) stepped[$c]=1
      else
        serr=$((serr + 1)) why[$c]="the panel refused its kelvin"
      fi
    else
      skipped=$((skipped + 1)) why[$c]="${k:-the panel did not answer}"
    fi
  fi
  sleep 0.33
done
report
