#!/usr/bin/env bash
# airuleset:script-ok source-only lib (functions only) -- the scripts/lib/*.sh convention: sourcing runs in the CALLER's
# shell, so strict mode here would leak into it; the function that writes runs in its own strict subshell.
#
# scripts/lib/dsync-self.sh -- issue 1791: the row `dsync` of mediabox-install, a clock that a computer changes itself. Only the
# program changes; its unit and settings are the setup's (cambox-dsync-unit.sh, strih-dantesync.sh), the icon on a strih and
# Windows are the roll's from dev1 (dantesync-fleet-upgrade.sh). Whether the clock has locked again the caller reads on its page.
# The pin is DANTESYNC_VERSION_PIN with the sha256 of dsync-release.sh, both of the bundle ROOT.
# DEPENDS: cambox-self-install.sh (the write window). Seams (tests): CAMBOX_SELF_ROOT, DANTESYNC_RELEASE_BASE.
# Tests: tests/python/test_dsync_self_install_1791.py.

_ds_bin() { printf '%s' "${CAMBOX_SELF_ROOT:-}/usr/local/bin/dsync"; }

# _ds_pin ROOT -> sets version and sha of the pin of ROOT.
_ds_pin() {
  version="$(sed -n 's/^DANTESYNC_VERSION_PIN="${DANTESYNC_VERSION_PIN:-\([0-9.]*\)}"$/\1/p' "$1/scripts/dantesync-version-gate.sh")"
  sha="$(. "$1/scripts/lib/dsync-release.sh" && dsync_release_pinned_sha dsync-linux-amd64 "$version")"
  [ -n "$version" ] && [ -n "$sha" ] || { echo "dsync: its pin names no version with a sha256" >&2; return 1; }
}
_ds_is() { [ "$(sha256sum "$1" 2>/dev/null | cut -d' ' -f1)" = "$2" ]; }

# dsync_self_about ROOT BOX -> as cambox_self_about; `later|why` = the computer that gives the date, before its turn.
dsync_self_about() {
  local version sha is why
  is="$(systemctl show -p LoadState -p ActiveState -p UnitFileState dsync.service)" || return 1
  is=" ${is//$'\n'/ } "
  if [[ "$is" != *" LoadState=loaded "* ]]; then echo "absent|"; return 0; fi
  if [[ "$is" != *" UnitFileState=enabled "* ]]; then echo "waits|its service is not enabled"; return 0; fi
  case "$is" in
    *" ActiveState=inactive "*) echo "stopped|its service does not run"; return 0 ;;
    *" ActiveState=failed "*) echo "down|its service failed"; return 0 ;;
    *" ActiveState=activating "*) echo "down|its service starts again and again"; return 0 ;;
  esac
  _ds_pin "$1" || return 1
  if _ds_is "$(_ds_bin)" "$sha" || ! grep -qx 'STRIH_DANTESYNC_ROLE=server' "$1/scripts/strih-boxes/$2.env" 2>/dev/null; then return 0; fi
  why="$(python3 -B "$1/scripts/dsync_order.py" "$2" "$version")" || return 1
  [ -z "$why" ] || echo "later|$why"
}

# dsync_self_kept ROOT CACHE -> rc 0 when CACHE holds the pinned program whole.
dsync_self_kept() {
  local version sha
  _ds_pin "$1" && _ds_is "$2/v$version/dsync-linux-amd64" "$sha"
}

# dsync_self_prepare ROOT CACHE -> CACHE/vX.Y.Z holds the pinned program.
dsync_self_prepare() {
  local version sha to
  _ds_pin "$1" || return 1
  to="$2/v$version/dsync-linux-amd64"
  mkdir -p "${to%/*}"
  curl -fsSL --retry 3 --connect-timeout 15 -o "$to" \
    "${DANTESYNC_RELEASE_BASE:-https://github.com/zbynekdrlik/dsync/releases/download}/v$version/dsync-linux-amd64" || return 1
  _ds_is "$to" "$sha" || { echo "dsync v$version is not the pinned one" >&2; return 1; }
}

# dsync_self_install ROOT BOX CACHE -> the pinned dsync runs. The date of the one that gives it goes on: dsync saves it.
dsync_self_install() (
  set -euo pipefail
  version="" sha="" bin="$(_ds_bin)"
  _ds_pin "$1"
  file="$3/v$version/dsync-linux-amd64"
  _ds_is "$file" "$sha" || { echo "dsync: $3 holds no whole release; nothing was changed" >&2; exit 1; }
  lay() {
    install -m 0755 "$file" "$bin.new"
    if ! _ds_is "$bin.new" "$sha" || ! "$bin.new" --version | grep -qwF -- "$version"; then
      rm -f -- "$bin.new"
      echo "FAIL: [issue 1791] the copy of dsync is not whole or does not say $version; nothing was changed"
      return 1
    fi
  }
  if _csi_writable "$1" "$2"; then
    lay
    sync -f "$bin.new"
    mv -f -- "$bin.new" "$bin"
  else
    _csi_window "dsync was stopped for the change."
    # shellcheck disable=SC2154
    trap 'rw_end "$?"' EXIT
    _csi_open
    lay
    rw_holder dsync.service
    mv -f -- "$bin.new" "$bin"
    _csi_close
  fi
  systemctl reset-failed dsync.service 2>/dev/null || true
  systemctl restart dsync.service
  # shellcheck disable=SC2034  # read by rw_end of the evaluated text
  RW_STOPPED=""
  echo "  dsync $version is installed"
)

# dsync_self_grade ROOT -> one `OK|FAIL|text`.
dsync_self_grade() {
  local version sha
  if ! _ds_pin "$1" 2>/dev/null; then echo "FAIL|(dsync-release) its pin is unreadable"
  elif ! _ds_is "$(_ds_bin)" "$sha"; then echo "FAIL|(dsync-release) /usr/local/bin/dsync is not v$version, the pinned one"
  elif ! systemctl is-enabled --quiet dsync.service; then echo "FAIL|(dsync-release) its service is not enabled"
  else echo "OK|(dsync-release) it is the pinned one"; fi
}
