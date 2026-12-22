#!/usr/bin/env bash
set -euo pipefail
# scripts/rig-live-pin.sh <tag> -- issue 1599: move scripts/rig-live.pin to a dcontroller release. The hashes
# are computed from the tag on GitHub, never from /opt/rig-live. Read the diff of dcontroller's rig/lib and
# rig/lease between the two tags before the commit: these files run with this account's rights.
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PIN="$HERE/rig-live.pin"
TAG="${1:?usage: rig-live-pin.sh <dcontroller tag>}"
TMP="$(mktemp -d)"
trap 'rm -rf -- "$TMP"' EXIT
RIG_LIVE_ROOT="$TMP" bash "$HERE/rig-live-fetch.sh" "$TAG"
{ grep '^#' "$PIN"
  echo "tag $TAG"
  mapfile -t files < <(grep -v '^#\|^tag ' "$PIN" | awk '{print $2}')
  (cd "$TMP/$TAG" && sha256sum -- "${files[@]}")
} > "$TMP/pin"
cat "$TMP/pin" > "$PIN"
echo "pinned $TAG -- was: $(git -C "$HERE" show HEAD:scripts/rig-live.pin 2>/dev/null | sed -n 's/^tag //p')"
