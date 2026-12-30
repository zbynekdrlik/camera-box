#!/usr/bin/env bash
# issue 1749: Ubuntu's tint2 plus our one patch, as a package. Usage: build.sh OUT_DIR
# As root in a container of the boxes' system (ubuntu:26.04). It also proves that the package as Ubuntu ships it
# dies in try.sh and that ours lives.
set -euo pipefail
OUT="$(realpath "${1:?output folder required}")" HERE="$(cd "$(dirname "$0")" && pwd)"
SRC=17.0.1-1.2build1 VERSION=17.0.1-1.2build1+mediabox1 ASSET=tint2-17.0.1-mediabox1-linux-amd64.deb
export DEBIAN_FRONTEND=noninteractive
sed -i 's/^Types: deb$/Types: deb deb-src/' /etc/apt/sources.list.d/ubuntu.sources
apt-get update -q
apt-get install -yq dpkg-dev devscripts tint2 xvfb openbox python3-xlib
[ "$(dpkg-query -W -f '${Version}' tint2)" = "$SRC" ]
"$HERE/try.sh" /usr/bin/tint2 dies
apt-get build-dep -yq "tint2=$SRC"
W="$(mktemp -d)"; cd "$W"
apt-get source -q "tint2=$SRC"
cd tint2-*/
cp "$HERE/systray-removed-icon.patch" debian/patches/
echo systray-removed-icon.patch >> debian/patches/series
DEBEMAIL=mediabox@localhost DEBFULLNAME=mediabox dch --force-bad-version -v "$VERSION" "A tray icon whose program ended does not end the panel (mediabox issue 1749)."
# tint2 asks for a CMake that CMake 4 no longer plays; this is CMake's own switch for it
CMAKE_POLICY_VERSION_MINIMUM=3.5 dpkg-buildpackage -b -us -uc -j"$(nproc)"
cd ..
dpkg -i "tint2_${VERSION}_amd64.deb"
"$HERE/try.sh" /usr/bin/tint2 lives
cp "tint2_${VERSION}_amd64.deb" "$OUT/$ASSET"
cd "$OUT" && sha256sum "$ASSET" | tee "$ASSET.sha256"
