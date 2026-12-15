#!/usr/bin/env bash
# scripts/strih-accept.sh [--box <name>] -- run ON a strih / stream box, as root, with OBS running: the
# acceptance of an install whose final verification could not pass inside setup-strih.sh.
set -euo pipefail
# Two runs end setup-strih.sh without it: the OBS deploy (it runs setup with OBS stopped) and a setup
# that needs a reboot first. Both leave the recordings rule OFF (issue 1565), because it goes on only
# after a passed verification. This is that last step: verify-strih.sh, then strih_recordings_keep_turn_on.
# A failed verification changes nothing. On a box whose rule is already on it only grades.
# Exit 0 = passed (and the rule is as the box facts say), 1 = not passed, 2 = usage.
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=scripts/lib/strih-box-facts.sh
. "${HERE}/lib/strih-box-facts.sh"
# shellcheck source=scripts/lib/strih-recordings-keep.sh
. "${HERE}/lib/strih-recordings-keep.sh"

BOX="$(strih_box_cli_box "$@")" || { echo "usage: strih-accept.sh [--box <name>]" >&2; exit 2; }
[ "$(id -u)" = 0 ] || { echo "strih-accept: run as root (sudo)" >&2; exit 2; }
strih_box_load "$BOX" || { echo "strih-accept: the facts of box '$BOX' do not load (above)" >&2; exit 2; }
BOX="$(strih_box_loaded_name)"

if [ "$(systemctl is-enabled "$STRIH_REC_KEEP_TIMER_UNIT" 2>/dev/null || true)" = enabled ]; then
  exec "${HERE}/verify-strih.sh" --box "$BOX"
fi
STRIH_REC_KEEP_SETUP=ready "${HERE}/verify-strih.sh" --box "$BOX" || exit 1
strih_recordings_keep_turn_on || { echo "strih-accept: ${BOX} passed, but the recordings rule could not be turned on and is off (above)" >&2; exit 1; }
