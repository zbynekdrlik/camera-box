#!/bin/bash
# build.sh OUT_DIR: makes operator-stick.img, the whole stick (issue 1780). Runs as root, with docker, on a computer
# that may be thrown away: GitHub's runner, .github/workflows/operator-stick.yml.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT="$(mkdir -p "$1" && cd "$1" && pwd)"
ESP_GUID=0b1e1780-0001-4f6d-8a3c-6f70657261aa   # also in scripts/stick
DATA_GUID=0b1e1780-0002-4f6d-8a3c-6f70657261aa  # also in operator-keep
W="$(mktemp -d)"; R="$W/root"; E="$W/esp"; mkdir -p "$R" "$E/EFI/BOOT" "$E/EFI/ubuntu" "$E/operator"
trap 'rm -rf "$W"' EXIT

docker build --pull -t operator-stick "$HERE"
c="$(docker create operator-stick)"; docker export "$c" | tar -C "$R" --numeric-owner -xpf -; docker rm "$c" >/dev/null
# docker keeps its own three files over these
cp "$HERE/rootfs/etc/hostname" "$R/etc/hostname"
printf '127.0.0.1 localhost\n127.0.1.1 %s\n' "$(cat "$R/etc/hostname")" > "$R/etc/hosts"
ln -sf ../run/systemd/resolve/stub-resolv.conf "$R/etc/resolv.conf"; rm -f "$R/.dockerenv"

k=("$R"/boot/vmlinuz-*); [ "${#k[@]}" = 1 ] || { echo "not one kernel: ${k[*]}" >&2; exit 1; }
cp "${k[0]}" "$E/operator/vmlinuz"; cp "$R/boot/initrd.img-${k[0]##*/vmlinuz-}" "$E/operator/initrd"; rm -rf "${R:?}"/boot/*
shim="$R/usr/lib/shim/shimx64.efi.signed"; [ -e "$shim" ] || shim="$shim.latest"
cp -L "$shim" "$E/EFI/BOOT/BOOTX64.EFI"; cp "$R/usr/lib/grub/x86_64-efi-signed/grubx64.efi.signed" "$E/EFI/BOOT/grubx64.efi"
cp "$HERE/grub.cfg" "$E/EFI/ubuntu/grub.cfg"; cp "$HERE/settings.txt" "$E/operator/settings.txt"
git -C "$HERE" rev-parse HEAD > "$E/operator/version.txt" 2>/dev/null || echo unknown > "$E/operator/version.txt"
mksquashfs "$R" "$E/operator/system.squashfs" -comp zstd -Xcompression-level 19 -noappend -quiet -no-progress

esp_mb=$(( $(du -sm "$E" | cut -f1) + 128 )); data_mb=512; img="$OUT/operator-stick.img"
rm -f "$img"; truncate -s $((esp_mb + data_mb + 2))M "$img"
sgdisk -a 2048 -n "1:1M:+${esp_mb}M" -t 1:EF00 -c 1:operator -u "1:$ESP_GUID" -n 2:0:0 -t 2:8300 -c 2:operator-data -u "2:$DATA_GUID" "$img"
# Each file system is made in a file and copied to its place, so no loop device has to show the partitions.
truncate -s "${esp_mb}M" "$W/esp.img"; mkfs.vfat -F 32 -n OPERATOR "$W/esp.img" >/dev/null
mcopy -s -i "$W/esp.img" "$E"/* ::/
start2="$(sgdisk -i 2 "$img" | sed -n 's/^First sector: \([0-9]*\).*/\1/p')"; size2="$(sgdisk -i 2 "$img" | sed -n 's/^Partition size: \([0-9]*\).*/\1/p')"
truncate -s "$((size2 * 512))" "$W/data.img"; mkfs.ext4 -q -m 0 -E lazy_itable_init=0,lazy_journal_init=0 -L operator-data "$W/data.img"
dd if="$W/esp.img" of="$img" bs=1M seek=1 conv=notrunc,sparse status=none
dd if="$W/data.img" of="$img" bs=512 seek="$start2" conv=notrunc,sparse status=none
chroot "$R" google-chrome-stable --version; ls -lh "$img"
