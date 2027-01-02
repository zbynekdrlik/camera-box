#!/usr/bin/env bash
# airuleset:script-ok source-only lib (functions only) -- the scripts/lib/*.sh convention: sourcing runs in the CALLER's
# shell, so strict mode here would leak into it.
#
# scripts/lib/strih-self-install.sh -- issue 1791: the small programs a strih installs by itself, while vswitcher cuts there:
# the intercom's hub of scripts/intercom-vswitcher-release.pin and the tally. Called by scripts/mediabox-install-rows.sh out of
# a bundle, with the facts of the box loaded (strih_box_load). They keep the installers of setup-strih steps 16o and 16f, which
# get their files from a CACHE that was proved before. Nothing here calls apt, and no secret is read.
# Tests: tests/python/test_strih_self_install_1791.py.

. "$(dirname "${BASH_SOURCE[0]}")/cambox-self-install.sh"

# _ssi_hub_pin ROOT CACHE -> sets tag, sha and file, the pinned archive of the hub in CACHE.
_ssi_hub_pin() {
  local STRIH_INTERCOM_PIN_FILE
  # shellcheck disable=SC2034  # read by strih-intercom-release.sh
  STRIH_INTERCOM_PIN_FILE="$(_strih_intercom_vswitcher_pin "$1")"
  tag="$(strih_intercom_pin_tag "$1")" && sha="$(strih_intercom_pin_sha256 "$1")" && file="$2/$tag/$STRIH_INTERCOM_TARBALL"
}

# strih_self_about ROOT PROGRAM BOX CACHE USER HOME -> as cambox_self_about; `waits|` also while OBS cuts: then the hub of
# another pin runs, and nobody here says whether a broadcast does.
strih_self_about() {
  local said
  said="$(cambox_self_about "$1" "$2" "$3")" || return 1
  case "$2:$said" in
    *:no* | *:absent*) ;;
    intercom-hub:*) [ -e "${STRIH_VSWITCHER_ROOT:-}$STRIH_INTERCOM_VSWITCHER_LIVE" ] || said="waits|the hub for vswitcher does not run here now" ;;
    *) strih_vswitcher_cuts "$6" || said="waits|vswitcher does not cut here now" ;;
  esac
  [ -z "$said" ] || echo "$said"
}

# strih_self_kept ROOT PROGRAM BOX CACHE -> rc 0 when CACHE/vX.Y.Z holds the pinned files whole. It needs no network.
strih_self_kept() {
  local tag sha file
  [ "$2" = intercom-hub ] || { cambox_self_kept "$@"; return; }
  _ssi_hub_pin "$1" "$4" && [ "$(_strih_intercom_sha "$file")" = "$sha" ]
}

# strih_self_prepare ROOT PROGRAM BOX CACHE -> CACHE/vX.Y.Z holds the pinned release, proved by its own fetch.
strih_self_prepare() {
  local tag sha file
  [ "$2" = intercom-hub ] || { cambox_self_prepare "$@"; return; }
  _ssi_hub_pin "$1" "$4" && mkdir -p "${file%/*}" && _strih_intercom_download "$tag" "$sha" "${file%/*}"
}

# strih_self_install ROOT PROGRAM BOX CACHE USER -> the pinned PROGRAM runs, put there by its own installer. The installers
# restart only what runs and whose files changed: one that died at every start is started here, and one whose installer did
# not come to its end is restarted, because it may still be the other version on files that are right by now.
strih_self_install() {
  local root="$1" program="$2" tag sha file missing begun="${_CSI_MARK%/*}/$2.begun" start=start
  strih_self_kept "$@" || { echo "$program: $4 holds no whole release; nothing was changed" >&2; return 1; }
  if [ "$program" = strih-tally ]; then
    missing="$(strih_tally_missing_packages)"
    [ -z "$missing" ] || { echo "strih-tally: ${missing//$'\n'/ } is not installed; nothing was changed" >&2; return 1; }
  fi
  [ ! -e "$begun" ] || start=restart
  mkdir -p "${begun%/*}" && : > "$begun" || return 1
  systemctl reset-failed "$program.service" 2>/dev/null || true
  case "$program" in
    intercom-hub)
      _ssi_hub_pin "$root" "$4" || return 1
      STRIH_INTERCOM_TARBALL_SRC="$file" strih_intercom_vswitcher_install "$root" || return 1
      rm -rf -- "${root:?}/intercom-release"      # what it unpacked beside the bundle's scripts
      ;;
    strih-tally) TALLY_RELEASE_CACHE="$4" STRIH_TALLY_CONF_STAYS=1 strih_tally_install "$root" "$5" || return 1 ;;
  esac
  systemctl "$start" "$program.service" && rm -f -- "$begun"
}

# strih_self_grade ROOT PROGRAM BOX CACHE USER -> the rows of verify-strih that say whether its files are the pinned ones; what
# runs is judged by its status page. Always rc 0.
strih_self_grade() {
  case "$2" in
    intercom-hub) strih_intercom_vswitcher_grade_row "$1" | sed 's/^\([A-Z]*|\)(intercom-vswitcher)/\1(intercom-hub-release)/' ;;
    strih-tally) CUTTER=vswitcher TALLY_RELEASE_CACHE="$4" strih_tally_grade_rows "$1" "$5" \
      | sed -n -E 's/^([A-Z]*\|)\((tally-units|tally-firmware)\)/\1(strih-tally-release)/p' ;;
  esac
  return 0
}
