#!/usr/bin/env bash
# issue 1578: run a tally deploy (cambox-tally-deploy.sh, setup-strih's tally step) with the tally
# credentials in its env, never in argv or on screen. Called through the airuleset vault:
#   airuleset.py secret exec --file ~/.secrets/rig-wifi-ssid-new --env TS -- \
#     airuleset.py secret exec --file ~/.secrets/rig-wifi-password-new --env TP -- \
#       scripts/tally-creds-exec.sh scripts/cambox-tally-deploy.sh --apply --box cam3
# TWO passwords: the APs take rig-wifi-password-new (13.12.2026). The lights' OTA password stays DERIVED
# from the old rig-wifi-password (sha256 of "tally-ota|" + it, the first 24 hex chars), because every
# light and strih holds that value. Give that file as `--env TO` for a box without OTA= yet; without TO
# the box keeps the OTA= it has.
set -euo pipefail
: "${TS:?TS (the tally WiFi SSID) must come from secret exec}"
: "${TP:?TP (the tally WiFi password) must come from secret exec}"
[ "$#" -ge 1 ] || { echo "usage: tally-creds-exec.sh <command> [args...]" >&2; exit 2; }
tally_ota_from_wifi() { printf 'tally-ota|%s' "$1" | sha256sum | cut -c1-24; }
CAMBOX_TALLY_WIFI_SSID="$TS"
CAMBOX_TALLY_WIFI_PASSWORD="$TP"
export CAMBOX_TALLY_WIFI_SSID CAMBOX_TALLY_WIFI_PASSWORD
if [ -n "${TO:-}" ]; then
  CAMBOX_TALLY_WIFI_OTA="$(tally_ota_from_wifi "$TO")"
  export CAMBOX_TALLY_WIFI_OTA
fi
unset TS TP TO
exec "$@"
