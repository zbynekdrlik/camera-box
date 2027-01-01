#!/usr/bin/env bash
# mediabox-box-bundle.sh OUT -- issue 1791: the bundle of this commit that a computer installs itself from
# (scripts/mediabox_install.py): OUT/mediabox-box.tar.gz (scripts/, systemd/, BUNDLE.json) and its .sha256. Only tracked
# files of HEAD get in, and the same commit gives the same bytes.
set -euo pipefail
out="${1:?usage: mediabox-box-bundle.sh OUT}"
mkdir -p "$out"
out="$(cd "$out" && pwd)"
cd "$(dirname "$0")/.."
commit="$(git rev-parse HEAD)"
version="$(git show HEAD:Cargo.toml | sed -n 's/^version = "\(.*\)"$/\1/p' | head -n 1)"
git archive --format=tar --add-virtual-file="BUNDLE.json:{\"commit\":\"$commit\",\"version\":\"$version\"}" HEAD scripts systemd \
  | gzip -9n > "$out/mediabox-box.tar.gz"
cd "$out"
sha256sum mediabox-box.tar.gz > mediabox-box.tar.gz.sha256
echo "mediabox-box.tar.gz: version $version, commit $commit"
