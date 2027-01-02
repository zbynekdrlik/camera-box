#!/usr/bin/env bash
# mediabox-install-rows -- issue 1791: what mediabox_install.py calls of ONE bundle for one program, as root on the box:
#   mediabox-install-rows.sh install PROGRAM BOX USER HOME    the setup's own installer, then the restart onto it
#   mediabox-install-rows.sh grade   PROGRAM BOX USER HOME    `OK|FAIL|NOTE|text` per line
#   mediabox-install-rows.sh about   PROGRAM BOX USER HOME    a small program: whether it is its turn here
#   mediabox-install-rows.sh kept    PROGRAM BOX USER HOME    the same: whether its cache holds the pinned release whole
#   mediabox-install-rows.sh prepare PROGRAM BOX USER HOME    the same: its release into its cache, proved; it needs the network
#   mediabox-install-rows.sh keep    FROM TO                  the state of a computer with a read-only root, to its disk
#   mediabox-install-rows.sh self    BOX [renew]              puts mediabox-install itself on BOX, run there; renew = by itself
#   mediabox-install-rows.sh self-changes BOX                 what of mediabox-install is not as this bundle has it
# It lies in the bundle, so a version is always installed, and graded, with the files and options that belong to it.
# The archives come from and stay in VSWITCHER_RELEASE_CACHE / STREAMER_RELEASE_CACHE (released-app.sh), <PROGRAM>_RELEASE_CACHE.
# Tests: tests/python/test_mediabox_install_1791.py.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
root="$(dirname "$HERE")"
# A camera knows none of the facts below: its programs are one file each, on a read-only root.
case "$1:${2:-}" in
  self:* | self-changes:*)
    # shellcheck source=scripts/lib/mediabox-install.sh
    . "$HERE/lib/mediabox-install.sh"
    case "$1:${3:-}" in
      self-changes:) mediabox_install_changes "$root" "${2:?box}" ;;
      self:renew)
        # shellcheck source=scripts/lib/cambox-self-install.sh
        . "$HERE/lib/cambox-self-install.sh"
        cambox_self_renew "$root" "${2:?box}"
        ;;
      *) mediabox_install_setup "$root" "${2:?box}" ;;
    esac
    exit 0
    ;;
  keep:* | install:vcapture | grade:vcapture)
    # shellcheck source=scripts/lib/cambox-self-install.sh
    . "$HERE/lib/cambox-self-install.sh"
    case "$1" in
      keep) cambox_self_keep "${2:?from}" "${3:?to}" ;;
      install) cambox_self_install_vcapture "$root" "${VCAPTURE_RELEASE_CACHE:?}" ;;
      grade) cambox_self_grade_vcapture "$root" ;;
    esac
    exit 0
    ;;
  *:nstack)
    # shellcheck source=scripts/lib/cambox-self-install.sh
    . "$HERE/lib/cambox-self-install.sh"
    if _csi_writable "$root" "${3:?box}"; then
      # shellcheck source=scripts/lib/strih-session-apps.sh
      . "$HERE/lib/strih-session-apps.sh"
      # shellcheck source=scripts/lib/strih-vswitcher.sh
      . "$HERE/lib/strih-vswitcher.sh"
    fi
    # shellcheck source=scripts/lib/nstack-release.sh
    . "$HERE/lib/nstack-release.sh"
    case "$1" in
      about | kept | prepare | install | grade) "nstack_self_$1" "$root" "${3:?box}" "${NSTACK_RELEASE_CACHE:?}" "${4:?user}" "${5:?home}" ;;
      *) echo "mediabox-install: $1 $2 is not known to this bundle" >&2; exit 2 ;;
    esac
    exit 0
    ;;
  *:dsync)
    # shellcheck source=scripts/lib/cambox-self-install.sh
    . "$HERE/lib/cambox-self-install.sh"
    # shellcheck source=scripts/lib/dsync-self.sh
    . "$HERE/lib/dsync-self.sh"
    case "$1" in
      about) dsync_self_about "$root" "${3:?box}" ;;
      kept | prepare) "dsync_self_$1" "$root" "${DSYNC_RELEASE_CACHE:?}" ;;
      install) dsync_self_install "$root" "${3:?box}" "${DSYNC_RELEASE_CACHE:?}" ;;
      grade) dsync_self_grade "$root" ;;
      *) echo "mediabox-install: $1 $2 is not known to this bundle" >&2; exit 2 ;;
    esac
    exit 0
    ;;
  *:intercom-cambox | *:cambox-tally | *:autofocus | *:bkshading-relay | *:mediabox-status)
    # shellcheck source=scripts/lib/cambox-self-install.sh
    . "$HERE/lib/cambox-self-install.sh"
    cache="${2^^}"
    cache="${cache//-/_}_RELEASE_CACHE"
    case "$1" in
      about | kept | prepare | install | grade) "cambox_self_$1" "$root" "$2" "${3:?box}" "${!cache:?}" ;;
      *) echo "mediabox-install: $1 $2 is not known to this bundle" >&2; exit 2 ;;
    esac
    exit 0
    ;;
esac
verb="${1:?verb}" program="${2:?program}" box="${3:?box}" user="${4:?user}" home="${5:?home}"
# shellcheck source=scripts/lib/obs-box-baseline.sh
. "$HERE/lib/obs-box-baseline.sh"
# shellcheck source=scripts/lib/strih-provision.sh
. "$HERE/lib/strih-provision.sh"
strih_box_load "$box" || { echo "mediabox-install: no facts of $box in this bundle" >&2; exit 2; }

case "$verb:$program" in
  *:intercom-hub | *:strih-tally)
    # shellcheck source=scripts/lib/strih-self-install.sh
    . "$HERE/lib/strih-self-install.sh"
    cache="${program^^}"
    cache="${cache//-/_}_RELEASE_CACHE"
    case "$verb" in
      about | kept | prepare | install | grade) "strih_self_$verb" "$root" "$program" "$box" "${!cache:?}" "$user" "$home" ;;
      *) echo "mediabox-install: $verb $program is not known to this bundle" >&2; exit 2 ;;
    esac
    ;;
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
