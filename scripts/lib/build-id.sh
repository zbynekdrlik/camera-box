# shellcheck shell=bash
# scripts/lib/build-id.sh -- issue 1593: read camera-box's `--version` build metadata.
# airuleset:script-ok source-only lib (no top-level set -euo pipefail: it is sourced into callers
# that run under their own errexit, e.g. recording-e2e.sh through the two [0/8] align libs).
#
# `camera-box --version` (and the probe build's) prints `camera-box X.Y.Z+g<10 hex>`: the release
# plus the commit it was built from (`+nogit` outside a git checkout). Before issue 1593 it printed
# `camera-box X.Y.Z` only. Pure functions over strings, no I/O.

# build_id_release VERSION -> the release part (`1.8.31` of `1.8.31+g3efd322dad`).
build_id_release() {
  local v="$1"
  printf '%s' "${v%%+*}"
}

# build_id_build VERSION -> the build part (`g3efd322dad`), "" when VERSION carries none.
build_id_build() {
  local v="$1"
  case "$v" in
    *+*) printf '%s' "${v#*+}" ;;
    *) printf '' ;;
  esac
}

# build_id_matches_candidate VERSION CANDIDATE SHA -> 0 iff VERSION's release part is CANDIDATE and
# its build is the candidate commit (`g` + the first 10 hex of SHA, case-insensitive). A VERSION
# without a build part (a binary built before issue 1593) matches on the release alone. An empty
# CANDIDATE never matches; a build with no SHA to check it against never matches (fail closed).
build_id_matches_candidate() {
  local ver="$1" cand="$2" sha="${3:-}" build want
  [ -n "$cand" ] || return 1
  [ "$(build_id_release "$ver")" = "$cand" ] || return 1
  build="$(build_id_build "$ver")"
  [ -z "$build" ] && return 0
  [ -n "$sha" ] || return 1
  want="g$(printf '%s' "${sha:0:10}" | tr 'ABCDEF' 'abcdef')"
  [ "$(printf '%s' "$build" | tr 'ABCDEF' 'abcdef')" = "$want" ]
}
