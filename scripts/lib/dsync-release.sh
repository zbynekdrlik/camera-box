#!/usr/bin/env bash
# airuleset:script-ok source-only lib (constants + one pure check, no other top-level statements) --
# sourcing runs in the CALLER's shell, so strict mode here would leak into it.
#
# scripts/lib/dsync-release.sh -- issue 1487: the ONE place the dsync release is named. dantesync was
# renamed dsync in its v1.25.0 (repository zbynekdrlik/dsync). The version itself stays
# DANTESYNC_VERSION_PIN in scripts/dantesync-version-gate.sh; a pin bump edits that line and the shas
# below together, and tests/python/test_dsync_swap_1487.py fails when they disagree.
#
# The shas are the release's own, read from `gh release view v2.0.1 -R zbynekdrlik/dsync`, so a release
# asset replaced after the pin is refused even with a matching `.sha256` beside it.

# Empty (a fixture release of its own) = no pinned sha.
DSYNC_PINNED_SHA_VERSION="${DSYNC_PINNED_SHA_VERSION-2.0.1}"
DSYNC_SHA256_LINUX="7065fe105a377e4e083e719220ed6fe30ffab233243cd8ae6b5e6aa7cc74843f"
DSYNC_SHA256_WINDOWS="eb5b35f4f3553290db2723689a09dad705caa79ec17529290a2efb9c1f67114d"
# issue 1441: the Linux tray has a version of its own: 2.0.2 changed only the tray (dsync#256), and a clock is not
# restarted for an icon. It counts while the fleet stands on the pinned version above; a pin bump sets both alike.
DSYNC_TRAY_LINUX_VERSION="2.0.2"
DSYNC_SHA256_TRAY_LINUX="ae3e9dd16153588dc66a236ed66e562034cca9be77b04f4b315cfe1228d17000"
DSYNC_SHA256_TRAY_WINDOWS="e60cda41285f9dd5b4a2fc6c31e10ba2bbc6d00eeac5d0ea5e7740d54e28c3c1"

# dsync_release_pinned_sha ASSET VERSION -> the pinned sha256 of ASSET (dsync-linux-amd64,
# dsync-windows-amd64.exe, dsync-tray-linux-amd64, dsync-tray-windows-amd64.exe) when VERSION is the
# pinned version; empty for any other version (a --target roll then has only the release's own
# `.sha256`) or an unknown asset. Always rc 0.
dsync_release_pinned_sha() {
  if [ "${1:-}" = dsync-tray-linux-amd64 ]; then
    [ -z "${2:-}" ] || [ "$2" != "${DSYNC_TRAY_LINUX_VERSION:-}" ] || printf '%s' "$DSYNC_SHA256_TRAY_LINUX"
    return 0
  fi
  [ "${2:-}" = "$DSYNC_PINNED_SHA_VERSION" ] || return 0
  case "${1:-}" in
    dsync-linux-amd64) printf '%s' "$DSYNC_SHA256_LINUX" ;;
    dsync-windows-amd64.exe) printf '%s' "$DSYNC_SHA256_WINDOWS" ;;
    dsync-tray-windows-amd64.exe) printf '%s' "$DSYNC_SHA256_TRAY_WINDOWS" ;;
  esac
}

# dsync_release_sha_ok ASSET VERSION SHA -> rc 0 unless VERSION has a pinned sha for ASSET and SHA is
# not it (lower-cased first). A refusal prints one stderr line.
dsync_release_sha_ok() {
  local want have
  want="$(dsync_release_pinned_sha "${1:-}" "${2:-}")"
  [ -n "$want" ] || return 0
  have="$(printf '%s' "${3:-}" | tr '[:upper:]' '[:lower:]')"
  [ "$want" = "$have" ] && return 0
  echo "dsync-release: $1 v$2 has sha256 '${have}', the pin says '${want}' -- refusing it" >&2
  return 1
}
