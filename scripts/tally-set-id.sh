#!/usr/bin/env bash
# scripts/tally-set-id.sh -- issue 1599: move a tally light on WiFi to another camera by its letter,
# through a venue strih's strih-tally (the tally project's tally-set-id-of.py, issue 1587).
set -euo pipefail
#
#   scripts/tally-set-id.sh [--strih <box>] <letter> <camera>
#     scripts/tally-set-id.sh A 3                   light A -> camera 3, through strih-snv (the default)
#     scripts/tally-set-id.sh --strih strih-pp B 6  the Poprad strih
#
# The tool is the PINNED tally release's scripts/tally-set-id-of.py (scripts/tally-release.pin), run
# from a temporary dir; the strih's address comes from the fleet table (obs_fleet_host <box>,
# scripts/lib/obs-fleet.sh) and goes to the tool's --host, which it requires. A light its cambox
# drives over USB keeps that cambox's number (the firmware refuses), so this is for WiFi lights only.
# Exit: the tool's (0 sent, 1 not sent, 2 usage), 2 for a usage error or a release/box that cannot be
# read here.

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$HERE/.." && pwd)"
# shellcheck source=scripts/lib/obs-fleet.sh
. "$HERE/lib/obs-fleet.sh"
# shellcheck source=scripts/lib/tally-release.sh
. "$HERE/lib/tally-release.sh"

usage() { echo "usage: scripts/tally-set-id.sh [--strih <box>] <letter> <camera>" >&2; }

STRIH="strih-snv"
if [ "${1:-}" = "--strih" ]; then
  [ "$#" -ge 2 ] || { usage; exit 2; }
  STRIH="$2"
  shift 2
fi
[ "$#" = 2 ] || { usage; exit 2; }
HOST="$(obs_fleet_host_required "$STRIH" tally-set-id.sh)" || exit 2

TMP="$(mktemp -d)"
trap 'rm -rf -- "$TMP"' EXIT
tally_release_service "$ROOT" "$TMP" \
  || { echo "ERROR: the pinned tally release could not be read (above) -- nothing was sent" >&2; exit 2; }
rc=0
# -P keeps the script's dir (and the cwd) off sys.path but the user site on: on dev1 the tool's
# websocket-client lives only in ~/.local, which `python3 -I` hides ("No module named 'websocket'").
python3 -P "$TMP/scripts/tally-set-id-of.py" --host "$HOST" "$1" "$2" || rc=$?
exit "$rc"
