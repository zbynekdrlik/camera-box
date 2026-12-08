#!/usr/bin/env bash
# issue 1578: run a tally deploy (cambox-tally-deploy.sh, setup-strih's tally step) with the tally
# credentials in its env, never in argv or on screen. Called through the airuleset vault:
#   airuleset.py secret exec --file ~/.secrets/rig-wifi-ssid --env TS -- \
#     airuleset.py secret exec --file ~/.secrets/rig-wifi-password --env TP -- \
#       scripts/tally-creds-exec.sh scripts/cambox-tally-deploy.sh --apply --box cam3
# The OTA password is DERIVED from the venue WiFi password (sha256 of "tally-ota|" + it, the first
# 24 hex chars), so it is no extra secret to keep: anyone able to send to a light over WiFi already
# holds the WiFi password, and every cambox and strih derive the same value.
set -euo pipefail
: "${TS:?TS (the tally WiFi SSID) must come from secret exec}"
: "${TP:?TP (the tally WiFi password) must come from secret exec}"
[ "$#" -ge 1 ] || { echo "usage: tally-creds-exec.sh <command> [args...]" >&2; exit 2; }
tally_ota_from_wifi() { printf 'tally-ota|%s' "$1" | sha256sum | cut -c1-24; }
CAMBOX_TALLY_WIFI_SSID="$TS"
CAMBOX_TALLY_WIFI_PASSWORD="$TP"
CAMBOX_TALLY_WIFI_OTA="$(tally_ota_from_wifi "$TP")"
export CAMBOX_TALLY_WIFI_SSID CAMBOX_TALLY_WIFI_PASSWORD CAMBOX_TALLY_WIFI_OTA
unset TS TP
exec "$@"
