#!/usr/bin/env bash
# issue 1749: does this tint2 live through tray programs that end? Usage: try.sh TINT2 lives|dies
# On a private X server with the panel config of the boxes. Needs xvfb, openbox, python3-xlib.
set -euo pipefail
BIN="${1:?tint2 binary required}" WANT="${2:?lives or dies}" HERE="$(cd "$(dirname "$0")" && pwd)"
W="$(mktemp -d)"
trap 'kill $(jobs -p) 2>/dev/null || true; rm -rf "$W"' EXIT
export HOME="$W"
# shellcheck source=scripts/lib/obs-box-panel.sh
. "$HERE/../../scripts/lib/obs-box-panel.sh"
_obs_box_panel_tint2rc_base > "$W/rc"
Xvfb -displayfd 3 -screen 0 1280x720x24 -nolisten tcp 3>"$W/n" >/dev/null 2>&1 &
for _ in $(seq 50); do [ -s "$W/n" ] && break; sleep 0.2; done
DISPLAY=":$(cat "$W/n")"; export DISPLAY
openbox >/dev/null 2>&1 &
sleep 1
# freed memory gets another content at once, so a read of it always shows
MALLOC_PERTURB_=165 "$BIN" -c "$W/rc" >"$W/log" 2>&1 &
got=dies
if timeout 120 "${TRY_PYTHON:-python3}" "$HERE/tray_vanish.py" 1000; then got=lives; fi
n="$(grep -c 'cannot embed icon' "$W/log" || true)"
echo "$BIN: $got, $n icons were gone before they were embedded"
[ "$n" -gt 0 ] || { echo "the fault was never met, this says nothing" >&2; tail -5 "$W/log" >&2; exit 1; }
[ "$got" = "$WANT" ] || { echo "wanted: $WANT" >&2; exit 1; }
