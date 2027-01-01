#!/usr/bin/env bash
# mediabox-install-rows -- issue 1791: what mediabox_install.py calls of ONE bundle for one program, as root on the box:
#   mediabox-install-rows.sh install PROGRAM BOX USER HOME    the setup's own installer, then the restart onto it
#   mediabox-install-rows.sh grade   PROGRAM BOX USER HOME    `OK|FAIL|NOTE|text` per line
# It lies in the bundle, so a version is always installed, and graded, with the files and options that belong to it.
# The archives come from and stay in VSWITCHER_RELEASE_CACHE / STREAMER_RELEASE_CACHE (released-app.sh).
# Tests: tests/python/test_mediabox_install_1791.py.
set -euo pipefail
verb="${1:?verb}" program="${2:?program}" box="${3:?box}" user="${4:?user}" home="${5:?home}"
HERE="$(cd "$(dirname "$0")" && pwd)"
root="$(dirname "$HERE")"
# shellcheck source=scripts/lib/obs-box-baseline.sh
. "$HERE/lib/obs-box-baseline.sh"
# shellcheck source=scripts/lib/strih-provision.sh
. "$HERE/lib/strih-provision.sh"
strih_box_load "$box" || { echo "mediabox-install: no facts of $box in this bundle" >&2; exit 2; }

case "$verb:$program" in
  install:vswitcher)
    strih_vswitcher_install "$root" "$home" "$user"
    # its installer leaves the parts that cut as they run; OBS cuts = they stay off
    if strih_vswitcher_cuts "$home"; then
      strih_session_apps_user_systemctl "$user" restart "${VSWITCHER_ALWAYS[@]}" vswitcher.target
    fi
    ;;
  install:streamer) stream_streamer_install "$root" "$home" "$user" ;;   # restarts a streamer that makes the broadcast
  grade:vswitcher) strih_vswitcher_grade_rows "$root" "$home" "$user" ;;
  grade:streamer) stream_streamer_grade_rows "$root" "$home" "$user" ;;
  *) echo "mediabox-install: $verb $program is not known to this bundle" >&2; exit 2 ;;
esac
