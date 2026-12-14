#!/bin/bash
#
# On-demand end-to-end proof for create-usb-linux.sh (issue 1598): build a WHOLE appliance image with
# the real installer into a sparse image FILE (on a loop device this script creates itself), boot it
# under qemu + OVMF from a SATA disk the way a box boots its internal disk, and prove over SSH that
# the image reached multi-user, sshd answers, newlevel/newlevel logs in, /etc/os-release is the
# release asked for, and the running kernel is the release's fleet kernel line (graded by the SAME
# rt_kernel_line_verdict verify-device.sh (aw) uses).
#
set -euo pipefail
#
# The sibling scripts/test-usb-grub-boot.sh (#344) proves only the GRUB EFI core on a tiny image; this
# one runs the full installer. Same conventions: needs root + losetup + qemu-system-x86_64 + OVMF;
# NOT part of the Tier-0 CI. Never touches a real disk: the only block device it writes is the loop
# device it set up on its own image file, and it mounts under its own work dir (--mount-base), never
# /mnt/usb-root (a stick build on the same host may be using that).
#
#   sudo bash scripts/test-create-usb-qemu-boot.sh --release resolute [--work DIR] [--size 12G] [--keep]
#
# Exit 0 = booted and every proof line held. Exit 1 = the build or a proof failed. Exit 2 =
# prerequisites missing (cannot run here; never a silent pass).

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=scripts/lib/rt-kernel-plan.sh
. "$HERE/lib/rt-kernel-plan.sh"  # rt_kernel_line_gather_remote_snippet / rt_kernel_line_verdict (+ the release table)

RELEASE="noble"
WORK=""
SIZE="12G"
KEEP=0
while [ $# -gt 0 ]; do
    case "$1" in
        --release) RELEASE="${2:-}"; shift 2 ;;
        --work) WORK="${2:-}"; shift 2 ;;
        --size) SIZE="${2:-}"; shift 2 ;;
        --keep) KEEP=1; shift ;;
        *) echo "usage: $0 --release noble|resolute [--work DIR] [--size 12G] [--keep]" >&2; exit 2 ;;
    esac
done
VERSION_ID_WANT="$(appliance_release_value "$RELEASE" version_id)" \
    || { echo "PREREQ: --release '$RELEASE' is not an appliance release ($(appliance_releases))" >&2; exit 2; }

OVMF_CODE="$(ls /usr/share/OVMF/OVMF_CODE_4M.fd 2>/dev/null | head -1 || true)"
OVMF_VARS="$(ls /usr/share/OVMF/OVMF_VARS_4M.fd 2>/dev/null | head -1 || true)"
miss=""
[ "$(id -u)" -eq 0 ] || miss="$miss root"
for t in qemu-system-x86_64 losetup sshpass ssh debootstrap parted mkfs.vfat; do
    command -v "$t" >/dev/null || miss="$miss $t"
done
[ -n "$OVMF_CODE" ] && [ -n "$OVMF_VARS" ] || miss="$miss ovmf(OVMF_CODE_4M.fd)"
if [ -n "$miss" ]; then
    echo "PREREQ MISSING:$miss" >&2
    exit 2
fi

if [ -z "$WORK" ]; then WORK="$(mktemp -d)"; fi
mkdir -p "$WORK/mnt"
IMG="$WORK/appliance-$RELEASE.img"
VARS="$WORK/ovmf_vars-$RELEASE.fd"
LOG="$WORK/create-usb-$RELEASE.log"
LOOP=""
QPID=""
cleanup() {
    set +e
    if [ -n "$QPID" ]; then kill -9 "$QPID" 2>/dev/null; fi
    for mp in "$WORK/mnt/usb-root/boot/efi" "$WORK/mnt/usb-root/dev/pts" "$WORK/mnt/usb-root/dev" \
              "$WORK/mnt/usb-root/proc" "$WORK/mnt/usb-root/sys" "$WORK/mnt/usb-root"; do
        mountpoint -q "$mp" && umount "$mp"
    done
    if [ -n "$LOOP" ]; then losetup -d "$LOOP" 2>/dev/null; fi
    if [ "$KEEP" -ne 1 ]; then rm -f "$IMG" "$VARS"; fi
}
trap cleanup EXIT

echo "[1/4] build the $RELEASE appliance into a sparse $SIZE image file ($IMG)"
rm -f "$IMG"
truncate -s "$SIZE" "$IMG"
LOOP="$(losetup --find --show -P "$IMG")"
case "$LOOP" in
    /dev/loop[0-9]*) ;;
    *) echo "FAIL: losetup returned '$LOOP', not a loop device" >&2; exit 1 ;;
esac
echo "      loop device: $LOOP (backed by $(losetup -nO BACK-FILE "$LOOP"))"
if ! nice -n 19 bash "$HERE/create-usb-linux.sh" --release "$RELEASE" --mount-base "$WORK/mnt" \
        --target-disk "$LOOP" --yes >"$LOG" 2>&1; then
    echo "FAIL: create-usb-linux.sh failed -- tail of $LOG:" >&2
    tail -40 "$LOG" >&2
    exit 1
fi
grep -a 'All verifications passed' "$LOG" >/dev/null \
    || { echo "FAIL: the installer's own in-chroot verification did not pass ($LOG)" >&2; exit 1; }
sync
losetup -d "$LOOP"; LOOP=""

echo "[2/4] boot it under qemu + OVMF (SATA disk, snapshot=on), sshd forwarded to a local port"
PORT=""
for p in $(seq 22100 22199); do
    if ! (exec 3<>"/dev/tcp/127.0.0.1/$p") 2>/dev/null; then PORT="$p"; break; fi
done
[ -n "$PORT" ] || { echo "PREREQ: no free local port in 22100-22199" >&2; exit 2; }
cp "$OVMF_VARS" "$VARS"
ACCEL="kvm"; WAIT=240
[ -r /dev/kvm ] || { ACCEL="tcg"; WAIT=900; }
qemu-system-x86_64 \
    -machine "q35,accel=$ACCEL" -cpu max -m 2048 -smp 2 \
    -drive "if=pflash,format=raw,readonly=on,file=$OVMF_CODE" \
    -drive "if=pflash,format=raw,file=$VARS" \
    -drive "if=none,id=disk0,format=raw,file=$IMG,snapshot=on" \
    -device ide-hd,drive=disk0,bus=ide.0 \
    -netdev "user,id=n0,hostfwd=tcp:127.0.0.1:$PORT-:22" -device virtio-net-pci,netdev=n0 \
    -display none -monitor "unix:$WORK/qemu-$RELEASE.mon,server,nowait" \
    >"$WORK/qemu-$RELEASE.log" 2>&1 &
QPID=$!

SSH=(sshpass -p newlevel ssh -p "$PORT" -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null
     -o LogLevel=ERROR -o ConnectTimeout=5 -o PreferredAuthentications=password -o PubkeyAuthentication=no
     newlevel@127.0.0.1)
up=0
for _ in $(seq 1 "$WAIT"); do
    if ! kill -0 "$QPID" 2>/dev/null; then echo "FAIL: qemu exited (see $WORK/qemu-$RELEASE.log)" >&2; exit 1; fi
    if "${SSH[@]}" true 2>/dev/null; then up=1; break; fi
    sleep 1
done
if [ "$up" -ne 1 ]; then
    echo "FAIL: no SSH login as newlevel within ${WAIT}s on port $PORT" >&2
    printf 'screendump %s\n' "$WORK/screen-$RELEASE.ppm" | timeout 5 socat - "UNIX-CONNECT:$WORK/qemu-$RELEASE.mon" >/dev/null 2>&1 || true
    exit 1
fi

echo "[3/4] proofs over SSH (newlevel@127.0.0.1:$PORT, password login)"
fails=0
# multi-user reached (the boot job queue may still run; wait for it to settle, bounded)
state=""
for _ in $(seq 1 60); do
    state="$("${SSH[@]}" 'systemctl is-active multi-user.target' 2>/dev/null || true)"
    [ "$state" = "active" ] && break
    sleep 2
done
echo "PROOF multi-user.target: $state"
[ "$state" = "active" ] || fails=$((fails + 1))
echo "PROOF system state: $("${SSH[@]}" 'systemctl is-system-running 2>/dev/null || true')"
"${SSH[@]}" 'systemctl --failed --no-legend --plain 2>/dev/null | sed "s/^/PROOF failed unit: /"' || true
echo "PROOF sshd: $("${SSH[@]}" 'echo "login ok as $(id -un) on $(hostname)"')"
OSR="$("${SSH[@]}" 'cat /etc/os-release')"
printf '%s\n' "$OSR" | grep -E '^(PRETTY_NAME|VERSION_ID|VERSION_CODENAME)=' | sed 's/^/PROOF os-release: /'
if ! printf '%s\n' "$OSR" | grep -qx "VERSION_ID=\"$VERSION_ID_WANT\""; then
    echo "FAIL: os-release VERSION_ID is not $VERSION_ID_WANT" >&2
    fails=$((fails + 1))
fi
if [ "$(os_release_codename "$OSR" || true)" != "$RELEASE" ]; then
    echo "FAIL: os-release codename is not $RELEASE" >&2
    fails=$((fails + 1))
fi
echo "PROOF uname -r: $("${SSH[@]}" 'uname -r')"
echo "PROOF cmdline: $("${SSH[@]}" 'cat /proc/cmdline')"
KBLOCK="$("${SSH[@]}" "bash -s" <<<"$(rt_kernel_line_gather_remote_snippet)")"
KVERDICT="$(rt_kernel_line_verdict "$KBLOCK")" || true
printf '%s\n' "$KVERDICT" | sed 's/^/PROOF kernel line (verify-device aw verdict): /'
case "$KVERDICT" in OK:*) ;; *) fails=$((fails + 1)) ;; esac

echo "[4/4] power off"
"${SSH[@]}" 'echo newlevel | sudo -S -p "" systemctl poweroff' >/dev/null 2>&1 || true
for _ in $(seq 1 60); do kill -0 "$QPID" 2>/dev/null || break; sleep 1; done
kill -9 "$QPID" 2>/dev/null || true
QPID=""

if [ "$fails" -ne 0 ]; then
    echo "FAIL: $fails proof(s) failed for the $RELEASE image" >&2
    exit 1
fi
echo "PASS: the $RELEASE appliance image built by create-usb-linux.sh boots to multi-user, SSH login works, os-release $VERSION_ID_WANT, fleet kernel line OK"
