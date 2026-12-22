#!/usr/bin/env bash
set -euo pipefail
# scripts/rig-live-fetch.sh -- issue 1599: put the dcontroller release scripts/rig-live.pin names under
# RIG_LIVE_ROOT on a machine without /opt/rig-live (a GitHub runner). The hashes are checked where the files
# are used (scripts/lib/rig-lease.sh), so this only downloads.
#   RIG_LIVE_ROOT=<dir> scripts/rig-live-fetch.sh
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="${RIG_LIVE_ROOT:?set RIG_LIVE_ROOT to the directory the release goes into}"
TAG="${1:-$(sed -n 's/^tag //p' "$HERE/rig-live.pin")}"
[[ "$TAG" =~ ^v[0-9.]+$ ]] || { echo "ERROR: '$TAG' is no release tag" >&2; exit 1; }
if [ -d "$ROOT/$TAG" ]; then echo "$ROOT/$TAG is there"; exit 0; fi
mkdir -p "$ROOT"
TMP="$(mktemp -d "$ROOT/.fetch.XXXXXX")"
trap 'rm -rf -- "$TMP"' EXIT
curl -fsSL --retry 3 -o "$TMP/r.tgz" "https://codeload.github.com/zbynekdrlik/dcontroller/tar.gz/refs/tags/$TAG"
tar -xzf "$TMP/r.tgz" -C "$TMP" --strip-components=1
mv -- "$TMP/rig" "$ROOT/$TAG"
echo "dcontroller $TAG -> $ROOT/$TAG"
