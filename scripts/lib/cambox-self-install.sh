#!/usr/bin/env bash
# airuleset:script-ok source-only lib (functions only) -- the scripts/lib/*.sh convention: sourcing runs in the CALLER's
# shell, so strict mode here would leak into it; each function that writes runs in its own strict subshell.
#
# scripts/lib/cambox-self-install.sh -- issue 1791: what a computer with a read-only root does when it installs by itself.
# Called on the box by scripts/mediabox-install-rows.sh out of a bundle. Every write lies in one window of ro-window.sh;
# nothing is started before the root reads read-only again. vcapture goes the way of deploy-fleet.sh: the new file beside
# the running one, its version and commit proved, a rename, the window closed, the start.
# While a window of ours is open its mark lies in memory (CAMBOX_SELF_MARK): a root that did not close, also because the
# run was killed, is closed by the next one. A writable root without the mark is somebody else's work and is left alone.
# Seam (tests): CAMBOX_SELF_ROOT, a prefix of /usr/local/bin; mount, findmnt, sync and systemctl on PATH.
# Tests: tests/python/test_cambox_self_install_1791.py.

_CSI_HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
. "$_CSI_HERE/ro-root.sh"
. "$_CSI_HERE/ro-window.sh"
. "$_CSI_HERE/capture-release.sh"
. "$_CSI_HERE/vcapture-core-dump.sh"
. "$_CSI_HERE/vcapture-cpu-weight.sh"
. "$_CSI_HERE/cambox-state.sh"

_CSI_MARK="${CAMBOX_SELF_MARK:-/run/mediabox-install/window}"
_csi_root_mode() { ro_root_mount_mode "$(findmnt -no OPTIONS / 2>/dev/null || true)"; }

# _csi_window CONSEQUENCE -> defines rw_open / rw_close / rw_end and reads the root mode; rc 1 on an unreadable root and
# on one that somebody else has open.
_csi_window() {
  eval "$(ro_window_lazy_defs "issue 1791" "$(hostname)" "$1" "find the writer above, stop it and remount / read-only")"
  RW_ROOT="$(_csi_root_mode)"
  case "$RW_ROOT" in
    ro) ;;
    rw) [ -e "$_CSI_MARK" ] || { echo "FAIL: [issue 1791] the root is writable: somebody is at work here; nothing was changed" >&2; return 1; } ;;
    *) echo "FAIL: [issue 1791] the root reads neither read-only nor writable; nothing was changed" >&2; return 1 ;;
  esac
}

_csi_open() {
  # shellcheck disable=SC2034  # read by rw_close of the evaluated text
  if [ "$RW_ROOT" = rw ]; then RW_WINDOW=1; else mkdir -p "${_CSI_MARK%/*}"; : > "$_CSI_MARK"; rw_open; fi
}
_csi_close() { rw_close; rm -f -- "$_CSI_MARK"; }

# cambox_self_keep FROM TO -> TO holds the bundles, archives and state.json of FROM. What is new comes whole (a copy beside,
# then a rename), then state.json, and only then goes what FROM no longer has: cut off at any point, TO is usable.
cambox_self_keep() (
  set -euo pipefail
  from="$1" to="$2"
  _csi_window "The state of the self-install may be the former one."
  trap rw_end EXIT
  _csi_open
  mkdir -p "$to/bundles" "$to/archives"
  while IFS= read -r -d '' item; do
    [ ! -e "$to/$item" ] || continue
    mkdir -p "$to/${item%/*}"
    rm -rf -- "$to/.new"
    cp -a -- "$from/$item" "$to/.new"
    mv -T -- "$to/.new" "$to/$item"
  done < <(cd "$from" && find bundles archives -mindepth 1 \( -path 'bundles/*' -prune -o -path 'archives/*/*' -prune \) -print0)
  sync -f "$to"
  cp -- "$from/state.json" "$to/.state.json.new"
  mv -f -- "$to/.state.json.new" "$to/state.json"
  while IFS= read -r -d '' item; do
    [ -e "$from/$item" ] || rm -rf -- "${to:?}/$item"
  done < <(cd "$to" && find bundles archives -mindepth 1 \( -path 'bundles/*' -prune -o -path 'archives/*/*' -prune \) -print0)
  _csi_close
)

# cambox_self_install_vcapture ROOT CACHE -> the pinned vcapture runs. CACHE/vX.Y.Z holds its archive, proved by the caller.
cambox_self_install_vcapture() (
  set -euo pipefail
  root="$1" bin="${CAMBOX_SELF_ROOT:-}/usr/local/bin/vcapture"
  archive="$2/v$(capture_release_version "$root")/vcapture-linux-amd64.tar.gz"
  _csi_window "vcapture was stopped for the change."
  tmp="$(mktemp -d)"
  # shellcheck disable=SC2154
  trap 'rc=$?; rm -rf -- "$tmp"; rw_end "$rc"' EXIT
  tar -xzf "$archive" -C "$tmp" vcapture 2>/dev/null || tar -xzf "$archive" -C "$tmp" ./vcapture
  capture_release_check_binary "$root" "$tmp/vcapture" >/dev/null
  _csi_open
  eval "$(vcapture_core_dropin_cmds)"
  eval "$(vcapture_weight_dropin_cmds)"
  eval "$(vcapture_state_dropin_cmds)"
  install -m 0755 "$tmp/vcapture" "$bin.new"
  cmp -s "$tmp/vcapture" "$bin.new" || { rm -f -- "$bin.new"; echo "FAIL: [issue 1791] the copy of vcapture is not whole" >&2; exit 1; }
  rw_holder vcapture.service
  mv -f -- "$bin.new" "$bin"
  _csi_close
  systemctl reset-failed vcapture.service 2>/dev/null || true   # a version that died at every start used up the unit's starts
  systemctl restart vcapture.service
  # shellcheck disable=SC2034  # read by rw_end of the evaluated text
  RW_STOPPED=""
  echo "  vcapture $(capture_release_expected "$root") is installed"
)

# cambox_self_grade_vcapture ROOT -> `OK|FAIL|text` per line. Always rc 0.
cambox_self_grade_vcapture() {
  local root="$1" bin="${CAMBOX_SELF_ROOT:-}/usr/local/bin/vcapture" got
  if got="$(capture_release_check_binary "$root" "$bin" 2>&1)"; then echo "OK|(vcapture-release) $got"
  else echo "FAIL|(vcapture-release) ${got//$'\n'/; }"; fi
  if systemctl is-enabled --quiet vcapture.service 2>/dev/null; then echo "OK|(vcapture-service) it starts with the computer"
  else echo "FAIL|(vcapture-service) vcapture.service is not enabled"; fi
  # a camera that stays writable loses its disk at the next power cut; the former version does not change that, it is said
  got="$(_csi_root_mode)"
  if [ "$got" = ro ]; then echo "OK|(root) read-only"; else echo "NOTE|(root) it reads $got"; fi
}
