#!/usr/bin/env bash
# mediabox-box-bundle.sh OUT BINARY -- issue 1791: the bundle of this commit that a computer installs itself from
# (scripts/mediabox_install.py): OUT/mediabox-box.tar.gz (scripts/, systemd/, bin/, BUNDLE.json) and its .sha256. Beside
# tracked files of HEAD only BINARY gets in, the mediabox-status that the CI run of this commit built, with its sha256;
# without it there is no bundle. The same commit and BINARY give the same bytes.
set -euo pipefail
out="${1:?usage: mediabox-box-bundle.sh OUT BINARY}" binary="${2:?usage: mediabox-box-bundle.sh OUT BINARY}"
[ "$(head -c 4 -- "$binary" | tr -d '\0\177')" = ELF ] || { echo "mediabox-box-bundle: $binary is no Linux binary" >&2; exit 1; }
bin="$(mktemp -d)"
trap 'rm -rf -- "$bin"' EXIT
install -m 0755 -- "$binary" "$bin/mediabox-status"
(cd "$bin" && sha256sum mediabox-status > mediabox-status.sha256)
mkdir -p "$out"
out="$(cd "$out" && pwd)"
cd "$(dirname "$0")/.."
commit="$(git rev-parse HEAD)"
version="$(git show HEAD:Cargo.toml | sed -n 's/^version = "\(.*\)"$/\1/p' | head -n 1)"
git archive --format=tar --prefix=bin/ --add-file="$bin/mediabox-status" --add-file="$bin/mediabox-status.sha256" --prefix= \
  --add-virtual-file="BUNDLE.json:{\"commit\":\"$commit\",\"version\":\"$version\"}" HEAD scripts systemd \
  | gzip -9n > "$out/mediabox-box.tar.gz"
cd "$out"
sha256sum mediabox-box.tar.gz > mediabox-box.tar.gz.sha256
echo "mediabox-box.tar.gz: version $version, commit $commit"
