#!/bin/bash
set -euo pipefail

# Ubuntu 24.04 (noble) / 26.04 (resolute) one-shot cam-box / media-box installer.
# Debootstraps a fresh appliance rootfs to the target disk with SSH + DHCP only.
# Issue 1598: --release picks the Ubuntu release (default noble, the fleet today; resolute for
# mediabox-besiedka-snv, owner 14.12.2026). Every release-specific choice (the debootstrap script, the
# kernel line) comes from ONE table, scripts/lib/appliance-release.sh -- never an `if` here. A noble
# host (dev1, or a box booted from a noble stick) installs a resolute target: its debootstrap has no
# resolute script, so the table names the gutsy script explicitly.
# User: newlevel, Password: newlevel, Root SSH enabled.
#
# ONE-SHOT CONTRACT (#448): a fresh box installs → boots → is SSH-reachable with NO manual
# post-install patching. The boot-critical steps that make this true (all of which bit us live
# on cam5 + cam6, 2026-07-03):
#   * FAIL-LOUD dep check (check_required_files) BEFORE any disk write — the script copies sibling
#     files (lib/install-grub-efi.sh, lib/camera-box-grow-root.sh, ../systemd/…grow-root.service,
#     lib/grub-fast-boot.sh, and the issue-1446 kernel-line libs lib/rt-kernel-plan.sh +
#     lib/ro-window.sh + lib/ro-root.sh) into the target; a MISSING sibling once broke the install
#     mid-way AFTER partitioning (cam6).
#   * The fleet kernel LINE (issue 1446): the chroot installs rt_kernel_flavour (HWE image +
#     lowlatency-kernel, preempt=full) and holds its metas -- never the GA 6.8 line.
#   * NO GRUB menu and NO countdown (#1394): timeout 0, style hidden, recordfail timeout 0 from
#     lib/grub-fast-boot.sh, and the generated grub.cfg is graded before the image is accepted.
#   * MASK systemd-networkd-wait-online in the chroot — unbounded, it stalled boot before
#     multi-user.target so sshd never started (cam5/cam6 pinged but :22 was dead).
#   * NAMED NVRAM UEFI boot entry (create_efi_boot_entry, host side) — grub-install --removable
#     writes only \EFI\BOOT\BOOTX64.EFI and NO NVRAM entry, so firmware could boot the live-USB or
#     a stale Windows entry instead of the fresh install.
#   * MASK the ro-root grub units (grub-common + grub-initrd-fallback) so they don't land FAILED.

# Args:
#   /dev/sdX                positional target (refuses /dev/sda for safety)
#   --target-disk /dev/sdX  EXPLICIT target, ALLOWED even for /dev/sda — safe when run
#                           ON a box's live-USB where /dev/sda is the internal target disk
#                           (removes the per-install guard-patch hack; #448 unified method)
#   --yes | -y              non-interactive: skip the 'type yes' confirmation
#   --release noble|resolute
#                           the Ubuntu release to install (issue 1598; default noble). Validated
#                           against scripts/lib/appliance-release.sh before any disk write.
#   --mount-base DIR        where the target is mounted while it is built (default /mnt: the
#                           target root at /mnt/usb-root). A second build on the same host (e.g. an
#                           image file on a loop device next to a stick being written) needs its own
#                           DIR -- the cleanup unmounts everything under the mount root.
# A loop device (/dev/loopN set up with `losetup -P` on an image FILE) is a valid target: its
# partitions are /dev/loopNp1.. (create_usb_part_path). The /dev/sda guard is unchanged.
DEVICE=""
FORCE_TARGET=0
ASSUME_YES=0
APPLIANCE_RELEASE="noble"
MOUNT_BASE="/mnt"
EFI_ENTRY_RESULT=""  # issue 1311: "verified" once efi_cam_box_ensure read the entry back
while [[ $# -gt 0 ]]; do
    case "$1" in
        --target-disk) DEVICE="${2:-}"; FORCE_TARGET=1; shift 2 ;;
        --yes|-y)      ASSUME_YES=1; shift ;;
        --release)     APPLIANCE_RELEASE="${2:-}"; shift 2 ;;
        --mount-base)  MOUNT_BASE="${2:-}"; shift 2 ;;
        -*)            echo "Unknown option: $1" >&2; exit 1 ;;
        *)             DEVICE="$1"; shift ;;
    esac
done
MOUNT_ROOT="${MOUNT_BASE%/}/usb-root"
MOUNT_EFI="${MOUNT_BASE%/}/usb-efi"
DEBOOTSTRAP_MIRROR="http://archive.ubuntu.com/ubuntu/"
DEBOOTSTRAP_SCRIPTS_DIR="/usr/share/debootstrap/scripts"
SCRIPT_DIR="$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")" && pwd)"

# shellcheck source=scripts/lib/log-bound.sh
. "$SCRIPT_DIR/lib/log-bound.sh"  # log_bound_logrotate_config/log_bound_timer_dropin (#679) --
                                  # SAME source of truth as setup-device.sh/verify-device.sh

# shellcheck source=scripts/lib/log-diet.sh
. "$SCRIPT_DIR/lib/log-diet.sh"  # log_diet_journald_dropin (#762) -- SAME source of truth as
                                 # setup-device.sh/verify-device.sh

# shellcheck source=scripts/lib/udev-camera-box.sh
. "$SCRIPT_DIR/lib/udev-camera-box.sh"  # udev_camera_box_rules_content/
                                        # udev_camera_box_helper_script_content (#894) -- SAME
                                        # source of truth as setup-device.sh/verify-device.sh

# shellcheck source=scripts/lib/dscp-nft.sh
. "$SCRIPT_DIR/lib/dscp-nft.sh"  # dscp_nft_ruleset_content/dscp_nft_service_unit_content
                                 # (dantesync issue 52) -- SAME source of truth as
                                 # setup-device.sh/verify-device.sh for the NTP-client DSCP
                                 # nftables OUTPUT-mangle rule (udp dport 123 -> dscp ef) + oneshot
# shellcheck source=scripts/lib/cambox-zram.sh
. "$SCRIPT_DIR/lib/cambox-zram.sh"  # cambox_zram_install_dropin (issue 1428) -- SAME lib as setup-device.sh's
                                    # [zram-swap] + verify-device.sh (at): the zram swap drop-in
# shellcheck source=scripts/lib/efi-boot-entry.sh
. "$SCRIPT_DIR/lib/efi-boot-entry.sh"  # efi_whole_disk_of / EFI_CAM_BOX_LABEL / EFI_CAM_BOX_LOADER
                                       # (#1066 D6) -- SAME source of truth as setup-device.sh/
                                       # verify-device.sh for the named cam-box UEFI entry logic
# shellcheck source=scripts/lib/ro-root.sh
. "$SCRIPT_DIR/lib/ro-root.sh"  # ro_root_tmpfs_line (issue 1400) -- the SAME /var/cache tmpfs line
                                # as setup-device.sh STEP 18 (the read-only-root canon)
# shellcheck source=scripts/lib/rig-timezone.sh
. "$SCRIPT_DIR/lib/rig-timezone.sh"  # rig_timezone_apply (issue 1415) -- the SAME rig time zone
                                     # setup-device.sh STEP 1 writes, into the image root
# shellcheck source=scripts/lib/appliance-release.sh
. "$SCRIPT_DIR/lib/appliance-release.sh"  # appliance_release_value (issue 1598) -- the ONE release
                                          # table: debootstrap script, kernel line (in the chroot too)

# Colors for output
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m'

log() { echo -e "${GREEN}[+]${NC} $1"; }
warn() { echo -e "${YELLOW}[!]${NC} $1"; }
error() { echo -e "${RED}[ERROR]${NC} $1"; exit 1; }

# Check requirements
check_requirements() {
    log "Checking requirements..."

    # Issue 1598: a release the appliance table does not know never reaches debootstrap (checked
    # first: it needs neither root nor a disk).
    appliance_release_value "$APPLIANCE_RELEASE" version_id >/dev/null \
        || error "--release '$APPLIANCE_RELEASE' is not an appliance release (one of: $(appliance_releases))"
    [[ -n "$MOUNT_BASE" && -d "$MOUNT_BASE" ]] || error "--mount-base '$MOUNT_BASE' is not a directory"
    [[ $EUID -eq 0 ]] || error "Must run as root"
    [[ -n "$DEVICE" ]] || error "Usage: $0 /dev/sdX"
    [[ -b "$DEVICE" ]] || error "$DEVICE is not a block device"

    # Safety: refuse /dev/sda UNLESS explicitly targeted via --target-disk (see arg parsing)
    if [[ "$DEVICE" == "/dev/sda" && "$FORCE_TARGET" -ne 1 ]]; then
        error "Refusing to write to /dev/sda (system disk). Use --target-disk /dev/sda if that IS the intended target (e.g. running on a box's live-USB where the internal disk is /dev/sda)."
    fi

    # Check required tools
    for cmd in debootstrap parted mkfs.vfat mkfs.ext4 mount chroot; do
        command -v $cmd &>/dev/null || error "Missing required tool: $cmd"
    done
    # Issue 1598: a release whose suite the host debootstrap does not know names its script; it must
    # exist BEFORE the disk is wiped.
    local _ds_script
    _ds_script="$(appliance_release_value "$APPLIANCE_RELEASE" debootstrap_script)"
    if [[ -n "$_ds_script" && ! -f "$DEBOOTSTRAP_SCRIPTS_DIR/$_ds_script" ]]; then
        error "debootstrap script $DEBOOTSTRAP_SCRIPTS_DIR/$_ds_script (for $APPLIANCE_RELEASE) is missing -- install debootstrap"
    fi

    # #448: FAIL LOUD if any required sibling file is missing — BEFORE any disk write. Never
    # partition a disk when a file a LATER step needs is absent (see check_required_files).
    check_required_files
}

# #448: verify every sibling file this script copies into the target rootfs exists, BEFORE the
# first destructive disk op. On cam6, lib/camera-box-grow-root.sh was ABSENT when the script ran
# from a copied dir → the `install` of that file failed mid-way AFTER partition_drive had already
# wiped + partitioned the disk, leaving a half-installed, unbootable box. This guard turns that
# into an early, safe, loud failure that never touches the disk.
# Referenced (kept in sync with configure_system's copies):
#   $SCRIPT_DIR/lib/install-grub-efi.sh              (sourced in the chroot, #344)
#   $SCRIPT_DIR/lib/camera-box-grow-root.sh          (installed to /usr/local/sbin, #369)
#   $SCRIPT_DIR/../systemd/camera-box-grow-root.service (installed as a systemd unit, #369)
#   $SCRIPT_DIR/lib/grub-fast-boot.sh                (sourced in the chroot, #1394)
#   $SCRIPT_DIR/lib/rt-kernel-plan.sh                (sourced in the chroot, issue 1446: the kernel
#   $SCRIPT_DIR/lib/ro-window.sh                      line; it sources these three from its own dir --
#   $SCRIPT_DIR/lib/ro-root.sh                        appliance-release.sh is the issue-1598 release
#   $SCRIPT_DIR/lib/appliance-release.sh              table the line's names come from)
check_required_files() {
    log "Checking required sibling files..."
    local f
    for f in \
        "$SCRIPT_DIR/lib/install-grub-efi.sh" \
        "$SCRIPT_DIR/lib/camera-box-grow-root.sh" \
        "$SCRIPT_DIR/../systemd/camera-box-grow-root.service" \
        "$SCRIPT_DIR/lib/grub-fast-boot.sh" \
        "$SCRIPT_DIR/lib/rt-kernel-plan.sh" \
        "$SCRIPT_DIR/lib/ro-window.sh" \
        "$SCRIPT_DIR/lib/ro-root.sh" \
        "$SCRIPT_DIR/lib/appliance-release.sh"; do
        [[ -f "$f" ]] || error "Missing required file: $f — refusing to partition. Run \
create-usb-linux.sh from a full repo checkout (its lib/ and systemd/ siblings MUST be present)."
    done
    log "All required sibling files present."
}

# Issue 1598: create_usb_part_path DEVICE N -> the kernel's name of DEVICE's partition N: nvme and
# loop devices name them <dev>p<N> (/dev/nvme0n1p2, /dev/loop0p2), a SCSI disk <dev><N> (/dev/sda2). N
# empty -> the prefix every partition of DEVICE starts with (cleanup_mounts globs it). Pure.
create_usb_part_path() {
    case "$1" in
        *nvme* | *mmcblk* | /dev/loop*) printf '%sp%s' "$1" "${2:-}" ;;
        *) printf '%s%s' "$1" "${2:-}" ;;
    esac
}

# Issue 1598: create_usb_debootstrap_cmd RELEASE TARGET MIRROR SCRIPTS_DIR -> the debootstrap command,
# one word per line: noble = exactly the pre-1598 command; a release whose suite a noble host's
# debootstrap has no script for (resolute) gets its script path from the release table appended. An
# unknown release prints nothing and returns 1. Pure.
create_usb_debootstrap_cmd() {
    local rel="${1:-}" target="${2:-}" mirror="${3:-}" scripts="${4:-}" script
    script="$(appliance_release_value "$rel" debootstrap_script)" || return 1
    printf '%s\n' debootstrap --arch=amd64 "$rel" "$target" "$mirror"
    if [[ -n "$script" ]]; then printf '%s\n' "$scripts/$script"; fi
}

# Issue 1598: create_usb_apt_sources RELEASE -> the image's /etc/apt/sources.list (noble: the pre-1598
# text, byte for byte). An unknown release prints nothing and returns 1. Pure.
create_usb_apt_sources() {
    local rel="${1:-}" pocket
    appliance_release_value "$rel" version_id >/dev/null || return 1
    for pocket in "$rel" "$rel-updates" "$rel-security"; do
        printf 'deb http://archive.ubuntu.com/ubuntu/ %s main restricted universe multiverse\n' "$pocket"
    done
}

# Confirm with user
confirm_device() {
    log "Target device: $DEVICE"
    log "Release: Ubuntu $(appliance_release_value "$APPLIANCE_RELEASE" version_id) ($APPLIANCE_RELEASE)"
    lsblk "$DEVICE" -o NAME,SIZE,MODEL,MOUNTPOINT
    echo ""
    warn "ALL DATA ON $DEVICE WILL BE DESTROYED!"
    if [[ "$ASSUME_YES" -eq 1 ]]; then
        log "Non-interactive (--yes): proceeding."
    else
        read -rp "Type 'yes' to continue: " confirm
        [[ "$confirm" == "yes" ]] || error "Aborted by user"
    fi
}

# Unmount any existing partitions
cleanup_mounts() {
    log "Cleaning up existing mounts..."

    # Unmount any partitions on the device (issue 1598: /dev/loop1p* never /dev/loop10p*)
    for part in "$(create_usb_part_path "$DEVICE" "")"*; do
        if mountpoint -q "$part" 2>/dev/null || grep -q "$part" /proc/mounts 2>/dev/null; then
            umount -l "$part" 2>/dev/null || true
        fi
    done

    # Unmount our mount points
    for mp in "$MOUNT_ROOT/boot/efi" "$MOUNT_ROOT/dev/pts" "$MOUNT_ROOT/dev" "$MOUNT_ROOT/proc" "$MOUNT_ROOT/sys" "$MOUNT_ROOT" "$MOUNT_EFI"; do
        if mountpoint -q "$mp" 2>/dev/null; then
            umount -l "$mp" 2>/dev/null || true
        fi
    done

    sleep 1
}

# Partition the drive
partition_drive() {
    log "Partitioning $DEVICE..."

    # Wipe existing partition table
    wipefs -a "$DEVICE"

    # Create GPT partition table
    parted -s "$DEVICE" mklabel gpt

    # Create EFI partition (512MB)
    parted -s "$DEVICE" mkpart "EFI" fat32 1MiB 513MiB
    parted -s "$DEVICE" set 1 esp on

    # Create root partition. #1309: leave 512MiB at the END of the disk for the persistent-journal
    # partition (p3) instead of taking 100%. Root is therefore NOT the last partition, so the #369
    # auto-grow-root service's growpart correctly REFUSES to expand it (its own fault-tolerant
    # "root is not the last partition -> non-fatal skip" path, the documented 3-partition overlay
    # case) -- root stays at this size, p3 survives.
    # parted parses a leading "-" as an option: every call with a NEGATIVE offset needs "--" first.
    parted -s "$DEVICE" -- mkpart "root" ext4 513MiB -513MiB

    # #1309: persistent-journal partition (p3, last 512MiB). Mounted `nofail` at /var/log/journal so
    # journald Storage=persistent survives a power-cycle -- the whole point of this ticket: the
    # 2026-09-13 half-dead wedge must be diagnosable from `journalctl -b -1` after the owner's
    # power-cycle, not lost with the runtime tmpfs journal.
    parted -s "$DEVICE" -- mkpart "$LOG_DIET_JOURNAL_PART_LABEL" ext4 -513MiB 100%

    # Wait for kernel to recognize partitions
    partprobe "$DEVICE"
    sleep 2

    # Determine partition names (nvme and loop devices: <dev>p<N>, issue 1598)
    PART_EFI="$(create_usb_part_path "$DEVICE" 1)"
    PART_ROOT="$(create_usb_part_path "$DEVICE" 2)"
    PART_JOURNAL="$(create_usb_part_path "$DEVICE" 3)"

    log "Creating filesystems..."
    mkfs.vfat -F32 -n "EFI" "$PART_EFI"
    mkfs.ext4 -L "ubuntu-root" "$PART_ROOT"
    # #1309: the label is the ONE source of truth shared with setup-device.sh's fstab + the
    # verify-device.sh (ai) acceptance check (log_diet_journal_fstab_line / _persistent_verdict).
    mkfs.ext4 -L "$LOG_DIET_JOURNAL_PART_LABEL" "$PART_JOURNAL"
}

# Mount filesystems
mount_filesystems() {
    log "Mounting filesystems..."

    mkdir -p "$MOUNT_ROOT" "$MOUNT_EFI"
    mount "$PART_ROOT" "$MOUNT_ROOT"
    mkdir -p "$MOUNT_ROOT/boot/efi"
    mount "$PART_EFI" "$MOUNT_ROOT/boot/efi"
}

# Install base system
install_base() {
    log "Installing Ubuntu $(appliance_release_value "$APPLIANCE_RELEASE" version_id) base system (this takes a few minutes)..."

    local -a ds_cmd
    mapfile -t ds_cmd < <(create_usb_debootstrap_cmd "$APPLIANCE_RELEASE" "$MOUNT_ROOT" \
        "$DEBOOTSTRAP_MIRROR" "$DEBOOTSTRAP_SCRIPTS_DIR")
    [[ "${#ds_cmd[@]}" -ge 5 ]] || error "issue 1598: no debootstrap command for release '$APPLIANCE_RELEASE'"
    "${ds_cmd[@]}"
}

# Issue 1400: the base image's FIRST-BOOT root line. Deliberately NOT the read-only-root canon's
# `ro_root_root_line`: this root stays rw until setup-device.sh STEP 18 replaces the whole fstab.
# This first-boot fstab mounts only /var/cache as tmpfs, so a read-only root would leave /tmp,
# /var/log, /var/tmp and /var/spool unwritable on first boot. (setup-device's own writes before
# STEP 18, its apt installs and purges and update-grub, would not need it: its ensure_root_writable
# remounts a read-only root rw.) An empty UUID prints nothing and returns 1 (never an unbootable
# `UUID= /` line).
create_usb_first_boot_root_line() {
    [[ -n "${1:-}" ]] || return 1
    printf 'UUID=%s /         ext4  errors=remount-ro 0 1\n' "$1"
}

# Issue 1400: create_usb_first_boot_fstab ROOT_UUID EFI_UUID -> the base image's /etc/fstab. Pure (no
# disk, no root), so tests call it with fake UUIDs (CREATE_USB_SOURCE_ONLY=1). Test-pinned:
# - what differs from the fstab STEP 18 later writes: the rw root line above, and /var/cache as the
#   only tmpfs (STEP 18 writes the whole ro-root.sh tmpfs set);
# - the EFI line and the issue-1309 journal-partition line, which the ro-root.sh canon does not
#   carry. STEP 18 writes both too: the journal line from the same generator, and the EFI line
#   COPIED VERBATIM from this file (it greps '/boot/efi' out of fstab.bak), so its text is
#   load-bearing.
# The /var/cache line comes from scripts/lib/ro-root.sh, so a canon change reaches this image.
# An empty UUID prints nothing and returns 1. The lines are chained with && so any failed write
# fails the call, also when the caller tests it with `||` (where errexit does not apply).
create_usb_first_boot_fstab() {
    local root_uuid="${1:-}" efi_uuid="${2:-}" root_line
    root_line="$(create_usb_first_boot_root_line "$root_uuid")" || return 1
    [[ -n "$efi_uuid" ]] || return 1
    printf '%s\n' "$root_line" \
        && printf 'UUID=%s  /boot/efi vfat  umask=0077        0 1\n' "$efi_uuid" \
        && ro_root_tmpfs_line /var/cache \
        && log_diet_journal_fstab_line
}

# Configure the system
configure_system() {
    log "Configuring system..."

    # Mount virtual filesystems for chroot
    mount --bind /dev "$MOUNT_ROOT/dev"
    mount --bind /dev/pts "$MOUNT_ROOT/dev/pts"
    mount --bind /proc "$MOUNT_ROOT/proc"
    mount --bind /sys "$MOUNT_ROOT/sys"

    # Set up apt sources (issue 1598: the release's own suites, create_usb_apt_sources)
    create_usb_apt_sources "$APPLIANCE_RELEASE" > "$MOUNT_ROOT/etc/apt/sources.list" \
        || error "issue 1598: no apt sources for release '$APPLIANCE_RELEASE'"

    # Set hostname
    echo "camera-box" > "$MOUNT_ROOT/etc/hostname"
    cat > "$MOUNT_ROOT/etc/hosts" << 'EOF'
127.0.0.1   localhost
127.0.1.1   camera-box
EOF

    # Configure fstab (issue 1400: create_usb_first_boot_fstab, the read-only-root canon's /var/cache
    # line plus this image's own rw root, EFI and journal-partition lines)
    ROOT_UUID=$(blkid -s UUID -o value "$PART_ROOT")
    EFI_UUID=$(blkid -s UUID -o value "$PART_EFI")

    create_usb_first_boot_fstab "$ROOT_UUID" "$EFI_UUID" > "$MOUNT_ROOT/etc/fstab" \
        || error "issue 1400: no first-boot fstab written -- an empty root or EFI filesystem UUID, or a failed write to $MOUNT_ROOT/etc/fstab (root='$ROOT_UUID' efi='$EFI_UUID')"
    # #1309: create the mountpoint in the base image so the persistent-journal partition mounts on
    # first boot (before setup-device.sh ever runs). `nofail` in the line above means a box whose p3
    # is somehow absent still boots. Single source of truth for the path: LOG_DIET_JOURNAL_DIR.
    mkdir -p "$MOUNT_ROOT$LOG_DIET_JOURNAL_DIR"

    # #679: bound /var/log against runaway growth from ANY chatty logger, baked in from first
    # boot -- this closes the narrow window before setup-device.sh later converts /var/log to a
    # fixed 50MB tmpfs (setup-device.sh STEP 18 writes the identical two files onto that tmpfs;
    # this base image already carries them so a box is protected even before setup-device.sh ever
    # runs). See scripts/lib/log-bound.sh for the full incident writeup.
    mkdir -p "$MOUNT_ROOT$(dirname "$LOG_BOUND_TIMER_DROPIN_PATH")"
    log_bound_logrotate_config > "$MOUNT_ROOT$LOG_BOUND_LOGROTATE_PATH"
    log_bound_timer_dropin > "$MOUNT_ROOT$LOG_BOUND_TIMER_DROPIN_PATH"

    # #762: cap journald's own RuntimeMaxUse from first boot too (the rsyslog PURGE itself runs
    # inside the chroot below, alongside the #591/#597 competing-daemon purge -- this file write
    # just needs to land before that chroot script runs). See scripts/lib/log-diet.sh.
    mkdir -p "$MOUNT_ROOT$(dirname "$LOG_DIET_JOURNALD_DROPIN_PATH")"
    log_diet_journald_dropin > "$MOUNT_ROOT$LOG_DIET_JOURNALD_DROPIN_PATH"

    # #894: bake the SAME conditional hotplug-restart + autosuspend-reapply udev rule setup-device.sh
    # installs (see scripts/lib/udev-camera-box.sh) into the base image too -- a fresh USB build must
    # never regress to the old fleet's UNCONDITIONAL "restart vcapture.service on hotplug" rule
    # (traced to the retired scripts/setup.sh, #563) for even one boot before a re-provisioning pass.
    # Plain file writes, no chroot needed (nothing here calls apt/systemctl).
    mkdir -p "$MOUNT_ROOT/etc/udev/rules.d" "$MOUNT_ROOT/usr/local/bin"
    udev_camera_box_rules_content > "$MOUNT_ROOT/etc/udev/rules.d/99-camera-box.rules"
    udev_camera_box_helper_script_content > "$MOUNT_ROOT/usr/local/bin/camera-box-udev-video-add.sh"
    chmod +x "$MOUNT_ROOT/usr/local/bin/camera-box-udev-video-add.sh"

    # dantesync issue 52 (camera-box provisioning half): bake the NTP-client DSCP nftables rule +
    # its boot oneshot into the base image too (same dual-bake as the udev/log-diet writes above),
    # so a freshly-imaged box marks its NTP requests EF from first boot -- before setup-device.sh
    # ever re-runs. dantesync's rsntp Linux client has no socket handle to setsockopt(IP_TOS); a
    # dedicated `table ip dantesync_dscp` + oneshot closes the request half (scripts/lib/dscp-nft.sh).
    # Plain host-side file writes (like the udev bake above); the `nftables` install + `systemctl
    # enable dantesync-dscp` happen inside the chroot setup.sh below (they need apt/systemctl).
    mkdir -p "$MOUNT_ROOT$(dirname "$DSCP_NFT_RULESET_PATH")" "$MOUNT_ROOT$(dirname "$DSCP_NFT_SERVICE_PATH")"
    dscp_nft_ruleset_content > "$MOUNT_ROOT$DSCP_NFT_RULESET_PATH"
    dscp_nft_service_unit_content > "$MOUNT_ROOT$DSCP_NFT_SERVICE_PATH"

    # #1311 / issue 1394: the base image carries NO off-box logging files. Their target is the box's
    # OWN venue strih (scripts/lib/remote-logging.sh remote_log_sink_ip), which only setup-device.sh
    # knows (it runs next, with the box name); this image is the same for every box. The package that
    # ships systemd-journal-upload is installed in the chroot below; setup-device writes + enables both
    # transports.

    # issue 1428: swap on compressed RAM from the first boot (the package in the chroot install
    # below; this drop-in = zram-size = ram, zstd). No swapfile: the root runs read-only after setup-device STEP 18.
    cambox_zram_install_dropin "$MOUNT_ROOT" || error "could not write the zram swap drop-in (issue 1428)"

    # #448 (2026-07-18 rescope, event finding #8): force-load the Intel iGPU DRM module at boot so a
    # HEADLESS first boot (no monitor attached) still brings up /dev/dri + /dev/fb0 for the painter /
    # cameraman-monitor framebuffer chain. On cam5-class hardware `i915` is only udev-probed when a
    # display is present, so a monitor-less box came up with no framebuffer (no cameraman monitor);
    # cam5 was recovered live by pinning `i915` in modules-load.d. systemd-modules-load.service (a
    # static, always-run unit) reads /etc/modules-load.d/*.conf and force-loads each named module --
    # no enable step needed. Plain host-side write (no chroot; nothing here calls apt/systemctl),
    # mirroring the udev/log-bound bakes above. The OPERATOR half -- first PHYSICAL boot of a GPU box
    # WITH a monitor connected so the connector/framebuffer initializes -- is documented in SETUP.md.
    mkdir -p "$MOUNT_ROOT/etc/modules-load.d"
    cat > "$MOUNT_ROOT/etc/modules-load.d/i915.conf" << 'MODLOAD_EOF'
# camera-box (#448): force the Intel iGPU DRM module at boot so a headless first boot (no monitor)
# still brings up /dev/dri + /dev/fb0 for the painter / cameraman monitor. A future non-Intel cam
# box swaps in its platform's DRM module name here (one module name per line).
i915
MODLOAD_EOF

    # Create setup script to run inside chroot
    cat > "$MOUNT_ROOT/tmp/setup.sh" << 'SETUP_EOF'
#!/bin/bash
set -e

export DEBIAN_FRONTEND=noninteractive

# Issue 1598: the release this image is built for (create-usb-linux.sh --release), passed as $1. Every
# release-specific name below comes from it through the release table (/tmp/appliance-release.sh, which
# /tmp/rt-kernel-plan.sh sources).
APPLIANCE_RELEASE="${1:-}"
if [ -z "$APPLIANCE_RELEASE" ]; then
    echo "ERROR: issue 1598: setup.sh got no release argument"
    exit 1
fi

# #1311 (cam1 M.2 install, 2026-09-24): a conffile the host side baked before this script runs (then
# /etc/systemd/journal-upload.conf, which systemd-journal-remote ships too) made dpkg ask
# keep-or-replace, read EOF on stdin and abort the whole install. Keep any pre-baked conffile for
# every package install below.
cat > /etc/apt/apt.conf.d/90camera-box-keep-conffiles << 'APT_CONF_EOF'
Dpkg::Options { "--force-confdef"; "--force-confold"; };
APT_CONF_EOF

# Update package list
apt-get update

# Issue 1446: the image boots the fleet kernel LINE, never the GA 6.8 one: the HWE image +
# lowlatency-kernel (preempt=full), installed through the ONE kernel decision rt_kernel_flavour in
# scripts/lib/rt-kernel-plan.sh (the same flavour scripts/rt-kernel-upgrade.sh moves a live box to and
# verify-device.sh (aw) grades). An N150 GPU (8086:46d4) has no i915 driver on 6.8.
source /tmp/rt-kernel-plan.sh
KERNEL_FLAVOUR="$(rt_kernel_flavour "$APPLIANCE_RELEASE" || true)"
if [ -z "$KERNEL_FLAVOUR" ]; then
    echo "ERROR: issue 1446: rt_kernel_flavour named no kernel package for release '$APPLIANCE_RELEASE'"
    exit 1
fi

# Install essential packages
# Note: systemd-networkd has built-in DHCP, dhcpcd is backup
apt-get install -y \
    "$KERNEL_FLAVOUR" \
    grub-efi-amd64 \
    efibootmgr \
    openssh-server \
    sudo \
    vim \
    less \
    dhcpcd-base \
    nftables \
    cloud-guest-utils \
    systemd-journal-remote \
    systemd-zram-generator \
    tzdata

# #362: bake the NDI/audio RUNTIME deps into the base image so a fresh clone can RUN camera-box
# without hand-provisioning. The fresh CAM3 clone (#301 re-image) booted but camera-box crash-looped
# because libndi.so could not dlopen: the ALSA runtime + the avahi client/common libs were absent,
# /usr/lib/ndi was not on the dynamic-linker path, and no avahi-daemon ran for the mDNS NDI-source
# discovery libndi performs. avahi-daemon is mDNS only — no conflict with DanteSync's clock ownership
# (cam4 runs both). These are public Ubuntu packages (main/universe), installable in the chroot.
# #743: psmisc (provides `fuser`) joins the SAME dual-bake here + setup-device.sh -- a fresh
# cam2 clone (2026-07-13) had no `fuser` at all, false-FAILing rig-mode.sh's #464 KMS-held check
# AND silently no-op'ing recording-e2e.sh's capture-release busy-wait (`fuser` exits 127 ->
# the `while` loop's condition reads false immediately, same as "already released").
# #782: alsa-utils (provides `amixer`/`alsactl`) joins the SAME dual-bake -- the oldest boxes
# (cam1/cam3) were provisioned before it was in either list, so their interkom Mic/PCM gain was
# neither readable nor persisted across boot. Baked into the base image AND applied by
# setup-device.sh STEP 16 (per-box gain via `amixer` + `alsactl store`). The asound.conf/mixer
# BAKE stays in setup-device.sh, not here -- it needs the live HID card present, which the
# chroot base-image build does not have.
apt-get install -y \
    libasound2t64 \
    alsa-utils \
    libavahi-client3 \
    libavahi-common3 \
    avahi-daemon \
    avahi-utils \
    psmisc

# Put /usr/lib/ndi on the dynamic-linker path so dlopen("libndi.so") resolves once the (licensing-
# restricted) NDI lib is copied in — without it a fresh box fails on "libndi.so: cannot open shared
# object file" even though the lib is present at /usr/lib/ndi.
echo '/usr/lib/ndi' > /etc/ld.so.conf.d/ndi.conf
ldconfig

# libndi browses mDNS via avahi-daemon for NDI source discovery — enable it so a fresh --display
# receiver can find sources (with no daemon, NDI find() returns nothing and the display stays black).
systemctl enable avahi-daemon

# #295/#307: harden the appliance kernel at the SOURCE. This builds the "clean Ubuntu + SSH" base
# image that setup-device.sh later hardens, so there is a narrow first-boot window (before
# setup-device.sh runs) where the original brick exposure exists. Pin the kernel so a surprise
# kernel can never be installed, and disable unattended upgrades — an active unattended-upgrades
# auto-installed the initrd-less kernel that bricked CAM3/CAM4. (Same idiom as setup-device.sh's
# kernel-pin step; scripts/setup.sh, which used to carry this too, was retired in #563.)
# Issue 1446: hold the metas of the kernel line installed above (the HWE image + headers metas, the
# lowlatency meta and lowlatency-kernel), from the same lib -- never the GA metas this image no
# longer carries.
apt-mark hold $(rt_kernel_line_held_metas "$APPLIANCE_RELEASE") 2>/dev/null || true

cat > /etc/apt/apt.conf.d/20auto-upgrades << 'AUTOUPG_EOF'
// Camera-box appliance: never auto-update. An unattended kernel install without an initrd bricked
// CAM3/CAM4 (#295). Kernels are pinned with `apt-mark hold`; updates are operator-driven.
APT::Periodic::Update-Package-Lists "0";
APT::Periodic::Unattended-Upgrade "0";
AUTOUPG_EOF

# Belt-and-braces: even if unattended-upgrades is ever re-enabled, kernels stay blacklisted.
cat > /etc/apt/apt.conf.d/51camera-box-no-kernel-autoupgrade << 'NOKERNEL_EOF'
// #295: never let unattended-upgrades touch the kernel on the appliance.
Unattended-Upgrade::Package-Blacklist {
    "linux-image";
    "linux-headers";
    "linux-generic";
};
NOKERNEL_EOF

# #591: dantesync is the rig's SOLE clock authority (installed later by setup-device.sh). The base
# debootstrap image ships systemd-timesyncd; a minimalist cambox/imag appliance must run NO other
# timesync daemon (cam5/cam6 ran systemd-timesyncd alongside dantesync -> a real 5.28s clock
# desync). PURGE it from the image so a freshly-imaged box never ships a 2nd timesync daemon, then
# mask it as a backstop. chrony/ntp/ntpsec/openntpd are not in the base image but are purged too as
# belt-and-suspenders (a no-op when absent).
# Issue 1598: resolute's debootstrap ships chrony (ubuntu-minimal Depends: chrony | time-daemon), and
# apt 3's solver keeps that dependency satisfied by INSTALLING another time-daemon when one is purged
# (live build 14.12.2026: purge chrony -> ntpsec in, purge ntpsec -> chrony back). Purge the
# metapackage the release table names FIRST (its dependencies stay installed), so the loop never pulls
# a daemon back in; noble's ubuntu-minimal has no time-daemon dependency, the table names none and it
# stays. The verification below checks no daemon is left.
_TD_META="$(appliance_release_value "$APPLIANCE_RELEASE" time_daemon_meta)"
if [ -n "$_TD_META" ]; then
    apt-get purge -y "$_TD_META" 2>/dev/null || true
fi
for _ts in systemd-timesyncd chrony ntp ntpsec openntpd; do
    systemctl disable --now "$_ts" 2>/dev/null || true
    apt-get purge -y "$_ts" 2>/dev/null \
        || dpkg --purge --force-depends "$_ts" 2>/dev/null || true
    systemctl mask "$_ts" 2>/dev/null || true
done
# #597: same purge for linuxptp (ptp4l/phc2sys) -- a rogue PTP daemon would fight dantesync's own
# PTP servo directly. Package name ("linuxptp") differs from unit names ("ptp4l"/"phc2sys"), not
# in the base image today but purged as belt-and-suspenders (a no-op when absent). Same
# disable -> purge -> mask order as the loop above.
for _u in ptp4l phc2sys; do
    systemctl disable --now "$_u" 2>/dev/null || true
done
apt-get purge -y linuxptp 2>/dev/null \
    || dpkg --purge --force-depends linuxptp 2>/dev/null || true
for _u in ptp4l phc2sys; do
    systemctl mask "$_u" 2>/dev/null || true
done

# #762: rsyslog is REDUNDANT on this appliance -- journald already captures everything, and
# nothing reads /var/log/syslog on a read-only appliance with no operator logging in. A live
# incident (cam1, 2026-07-15) showed rsyslogd enter a write-error feedback loop once the 50MB
# /var/log tmpfs filled, burning 42.8% CPU and starving the camera-box send path. Same
# disable -> purge -> mask discipline as the #591/#597 stanzas above -- purge, not just mask.
# The journald RuntimeMaxUse drop-in itself is already written onto the base image above
# (before this chroot script runs); this only needs to purge the redundant daemon.
systemctl disable --now rsyslog 2>/dev/null || true
apt-get purge -y rsyslog 2>/dev/null \
    || dpkg --purge --force-depends rsyslog 2>/dev/null || true
systemctl mask rsyslog 2>/dev/null || true

# Create user newlevel
useradd -m -s /bin/bash -G sudo newlevel
echo "newlevel:newlevel" | chpasswd

# Set root password
echo "root:newlevel" | chpasswd

# Configure SSH - enable root login and password auth
# Handle both commented and uncommented lines
sed -i 's/^#*PermitRootLogin.*/PermitRootLogin yes/' /etc/ssh/sshd_config
sed -i 's/^#*PasswordAuthentication.*/PasswordAuthentication yes/' /etc/ssh/sshd_config

# Generate SSH host keys NOW (not at first boot)
ssh-keygen -A

# Enable SSH service
systemctl enable ssh

# Configure netplan for DHCP on the PCI LAN NIC (enp*) only. #1155: pin the LAN stanza by NIC
# NAME, never the driver wildcard -- a driver-wildcard match also claims a USB CDC-NCM camera
# link (bkshading, issue 808) and gives it the box IP + a duplicate default route, making the box
# PTP-deaf (cam1 live incident 2026-08-20). setup-device.sh STEP 2 later pins the same name: match.
# issue 1620: a box whose only network card is a USB adapter (enx<mac>) is matched by the adapter CHIP's
# driver, an explicit list; the camera link is cdc_ncm and stays unclaimed.
mkdir -p /etc/netplan
cat > /etc/netplan/01-netcfg.yaml << 'NETEOF'
network:
  version: 2
  renderer: networkd
  ethernets:
    all-ethernet:
      match:
        name: "enp*"
      dhcp4: true
    usb-ethernet:
      match:
        driver: ["r8152", "ax88179_178a", "asix", "aqc111", "smsc95xx", "smsc75xx"]
      dhcp4: true
NETEOF

# Set correct permissions on netplan config
chmod 600 /etc/netplan/01-netcfg.yaml

# Generate networkd config from netplan
netplan generate

# Enable networkd (netplan uses it as renderer)
systemctl enable systemd-networkd
systemctl enable systemd-resolved

# dantesync issue 52 (camera-box provisioning half): enable the boot-time oneshot that applies the
# NTP-client DSCP nftables rule (its unit + ruleset file were baked into the image host-side above;
# the `nftables` package is installed above). Enable-only -- the rule applies on first boot. rsntp's
# Linux client cannot setsockopt(IP_TOS), so this marks the request direction (scripts/lib/dscp-nft.sh).
systemctl enable dantesync-dscp

# #448: MASK systemd-networkd-wait-online. The base debootstrap pulls it in with NO
# `--interface`/`--any` bound, so on first boot it waits for EVERY interface to be fully
# configured; ordered before network-online.target it stalls the boot BEFORE multi-user.target,
# so sshd never starts — cam5 AND cam6 pinged (link up) but :22 was dead and needed a console
# `systemctl restart ssh` to recover. A cam box needs DHCP-when-it-arrives, not a boot-blocking
# wait. Masking removes the wait entirely. Idempotent (ln -sf overwrites any prior link).
ln -sf /dev/null /etc/systemd/system/systemd-networkd-wait-online.service

# Link resolv.conf to systemd-resolved
ln -sf /run/systemd/resolve/stub-resolv.conf /etc/resolv.conf

# Configure GRUB for physical console (NOT serial)
# #295/#307: GRUB_DEFAULT=saved pins the default to an explicitly-saved known-good kernel rather
# than whatever is "newest" — a boot-newest default is how an initrd-less auto-installed kernel
# became the default and bricked CAM3/CAM4.
cat > /etc/default/grub << 'GRUBEOF'
GRUB_DEFAULT=saved
GRUB_DISTRIBUTOR="Ubuntu"
GRUB_CMDLINE_LINUX_DEFAULT=""
GRUB_CMDLINE_LINUX="console=tty0"
GRUB_TERMINAL="console"
# #344: do NOT let os-prober add cross-disk stowaway entries (the build host's
# other disks) to this image's menu.
GRUB_DISABLE_OS_PROBER=true
GRUBEOF
# #1394: no GRUB menu and no countdown -- timeout 0, style hidden, recordfail timeout 0, from the ONE
# declaration (scripts/lib/grub-fast-boot.sh, the same lib setup-device.sh STEP 10 applies). The
# recordfail timeout matters most: every menuentry saves recordfail=1 on every boot and only
# grub-common (masked below) clears it, so every boot after the first takes Ubuntu's recordfail
# branch, which would otherwise show the menu with a 30 s countdown (cam6, 30.9.2026).
source /tmp/grub-fast-boot.sh
grub_fast_boot_apply /etc/default/grub

# Install GRUB. grub-install lays down the /boot/grub/x86_64-efi modules + grubx64,
# but its --removable BOOTX64.EFI core is BROKEN on Ubuntu 24.04 (a live-media probe
# drops it to the grub> rescue prompt and the USB never boots — #344). So after
# grub-install we OVERWRITE that core with a clean grub-mkimage core that chains
# straight to grub.cfg by root fs UUID (see /tmp/install-grub-efi.sh).
source /tmp/install-grub-efi.sh
grub-install --target=x86_64-efi --efi-directory=/boot/efi --bootloader-id=ubuntu --removable
update-grub
# #295/#307: pin index 0 (the single freshly-installed known-good kernel, with its initrd) as the
# saved default so the base image boots deterministically the kernel it was provisioned with.
grub-set-default 0
# #344: replace the broken removable core with a clean, bootable one.
build_grub_efi_core /boot/efi "$(grub-probe --target=fs_uuid /)"

# #448: MASK the two grub systemd units that assume a package-managed rw-root grub install.
# On the appliance image they land in FAILED state on every boot (grub-initrd-fallback tries a
# fallback initrd the pinned image doesn't use; grub-common expects an apt-driven grub upgrade
# path) — noise in `systemctl --failed` and a false "degraded" boot state. The bootloader is
# already installed + pinned by hand above (grub-install + build_grub_efi_core + grub-set-default),
# so these units have no job to do. Mask them for a clean boot. Idempotent (ln -sf).
ln -sf /dev/null /etc/systemd/system/grub-common.service
ln -sf /dev/null /etc/systemd/system/grub-initrd-fallback.service

# Clean up
apt-get clean
rm -rf /var/lib/apt/lists/*

# Verify critical files exist
echo "Verifying installation..."
ERRORS=0

# Check SSH host keys
if [ ! -f /etc/ssh/ssh_host_ed25519_key ]; then
    echo "ERROR: SSH host keys missing!"
    ERRORS=$((ERRORS+1))
fi

# Check SSH config
if ! grep -q "^PermitRootLogin yes" /etc/ssh/sshd_config; then
    echo "ERROR: PermitRootLogin not enabled!"
    ERRORS=$((ERRORS+1))
fi

# Check netplan config
if [ ! -f /etc/netplan/01-netcfg.yaml ]; then
    echo "ERROR: Netplan config missing!"
    ERRORS=$((ERRORS+1))
fi

# Check kernel
if [ ! -f /boot/vmlinuz-* ]; then
    echo "ERROR: Kernel not installed!"
    ERRORS=$((ERRORS+1))
fi

# Check the fleet kernel line (issue 1446): the flavour installed, and the generated grub.cfg boots
# preempt=full (lowlatency-kernel's /etc/default/grub.d drop-in, read by update-grub above).
if ! rt_kernel_pkg_installed "$(dpkg-query -W -f='${Status}' "$KERNEL_FLAVOUR" 2>/dev/null || true)"; then
    echo "ERROR: issue 1446: $KERNEL_FLAVOUR is not installed -- the image is off the fleet kernel line"
    ERRORS=$((ERRORS+1))
fi
if ! grep -qw 'preempt=full' /boot/grub/grub.cfg 2>/dev/null; then
    echo "ERROR: issue 1446: /boot/grub/grub.cfg does not boot preempt=full (lowlatency-kernel missing?)"
    ERRORS=$((ERRORS+1))
fi
# ...and every meta of that line is HELD (the apt-mark hold above is best-effort; this is the check).
for _m in $(rt_kernel_line_held_metas "$APPLIANCE_RELEASE"); do
    if [ "$(dpkg-query -W -f='${Status}' "$_m" 2>/dev/null || true)" != "hold ok installed" ]; then
        echo "ERROR: issue 1446: $_m is not held + installed -- apt could move the image's kernel"
        ERRORS=$((ERRORS+1))
    fi
done

# Check GRUB
if [ ! -f /boot/efi/EFI/BOOT/BOOTX64.EFI ]; then
    echo "ERROR: GRUB EFI not installed!"
    ERRORS=$((ERRORS+1))
fi

# Check GRUB fast boot (#1394): the grub.cfg update-grub generated above hides the menu and never
# counts down, not even in the recordfail branch every later boot takes -- graded by the same
# verdict verify-device.sh uses on a box.
GRUB_FAST_VERDICT="$(grub_fast_boot_cfg_verdict "$(cat /boot/grub/grub.cfg 2>/dev/null)")"
if [ "$GRUB_FAST_VERDICT" != "ok" ]; then
    echo "ERROR: GRUB fast boot: ${GRUB_FAST_VERDICT#FAIL: }"
    ERRORS=$((ERRORS+1))
fi

# #591 / issue 1598: no competing timesync daemon is left installed (the purge above is best-effort,
# and under apt 3 a "successful" purge once installed another provider instead).
for _ts in systemd-timesyncd chrony ntp ntpsec openntpd; do
    if rt_kernel_pkg_installed "$(dpkg-query -W -f='${Status}' "$_ts" 2>/dev/null || true)"; then
        echo "ERROR: #591: $_ts is still installed -- dantesync must be the sole timesync authority"
        ERRORS=$((ERRORS+1))
    fi
done

# Issue 1598: the debootstrapped root IS the release asked for (its own os-release says so).
_OS_CODENAME="$(os_release_codename "$(cat /etc/os-release 2>/dev/null || true)" || true)"
if [ "$_OS_CODENAME" != "$APPLIANCE_RELEASE" ]; then
    echo "ERROR: issue 1598: /etc/os-release names '${_OS_CODENAME:-<none>}', not the release '$APPLIANCE_RELEASE' this image was built for"
    ERRORS=$((ERRORS+1))
fi

# Check user exists
if ! id newlevel &>/dev/null; then
    echo "ERROR: User newlevel not created!"
    ERRORS=$((ERRORS+1))
fi

if [ $ERRORS -gt 0 ]; then
    echo "FAILED: $ERRORS errors found!"
    exit 1
fi

echo "All verifications passed!"
echo "Setup complete!"
SETUP_EOF

    chmod +x "$MOUNT_ROOT/tmp/setup.sh"

    # #344: make the shared GRUB EFI core installer available inside the chroot
    # (setup.sh sources it to overwrite the broken --removable core).
    cp "$SCRIPT_DIR/lib/install-grub-efi.sh" "$MOUNT_ROOT/tmp/install-grub-efi.sh"
    # #1394: the fast-boot GRUB settings + the grub.cfg verdict (setup.sh sources it the same way).
    cp "$SCRIPT_DIR/lib/grub-fast-boot.sh" "$MOUNT_ROOT/tmp/grub-fast-boot.sh"
    # Issue 1446: the kernel line (rt_kernel_flavour + the held metas); it sources ro-window.sh,
    # ro-root.sh and (issue 1598) the release table appliance-release.sh from its own directory, so
    # all three go next to it.
    cp "$SCRIPT_DIR/lib/rt-kernel-plan.sh" "$MOUNT_ROOT/tmp/rt-kernel-plan.sh"
    cp "$SCRIPT_DIR/lib/ro-window.sh" "$MOUNT_ROOT/tmp/ro-window.sh"
    cp "$SCRIPT_DIR/lib/ro-root.sh" "$MOUNT_ROOT/tmp/ro-root.sh"
    cp "$SCRIPT_DIR/lib/appliance-release.sh" "$MOUNT_ROOT/tmp/appliance-release.sh"

    log "Running configuration inside chroot..."
    chroot "$MOUNT_ROOT" /tmp/setup.sh "$APPLIANCE_RELEASE"

    # Clean up setup script
    rm -f "$MOUNT_ROOT/tmp/setup.sh" "$MOUNT_ROOT/tmp/install-grub-efi.sh" "$MOUNT_ROOT/tmp/grub-fast-boot.sh" "$MOUNT_ROOT/tmp/rt-kernel-plan.sh" "$MOUNT_ROOT/tmp/ro-window.sh" "$MOUNT_ROOT/tmp/ro-root.sh" "$MOUNT_ROOT/tmp/appliance-release.sh"

    # issue 1415: the rig time zone into the image (the chroot installed tzdata above): the
    # /etc/localtime symlink + /etc/timezone, written into the target root by the shared lib.
    rig_timezone_apply "$MOUNT_ROOT" || error "issue 1415: could not set the rig time zone ${RIG_TIMEZONE} in the image"

    # #369: install auto-grow-root first-boot service into the rw-root image.
    # growpart (from cloud-guest-utils, installed above) expands root to fill the disk on first boot
    # so a fresh USB key always uses the full disk. cam4 shipped 3.5G/92%-full on a 57G disk.
    # Fault-tolerant: script writes the marker even when grow/resize fails (non-fatal exit).
    mkdir -p "$MOUNT_ROOT/usr/local/sbin"
    install -m 0755 "$SCRIPT_DIR/lib/camera-box-grow-root.sh" \
        "$MOUNT_ROOT/usr/local/sbin/camera-box-grow-root.sh"
    install -m 0644 "$SCRIPT_DIR/../systemd/camera-box-grow-root.service" \
        "$MOUNT_ROOT/etc/systemd/system/camera-box-grow-root.service"
    chroot "$MOUNT_ROOT" systemctl enable camera-box-grow-root.service
}

# #448: create a NAMED NVRAM UEFI boot entry for the freshly-installed disk so firmware boots the
# INSTALL, not the live-USB or a stale Windows entry. This MUST run on the HOST (efivars are not
# mounted inside the debootstrap chroot), so it lives here, called from main() after grub is laid
# down. grub-install --removable wrote ONLY \EFI\BOOT\BOOTX64.EFI and NO NVRAM entry — on cam5 the
# box re-booted the installer/dead-Windows entry until an efibootmgr entry was added by hand.
#
# GUARDED: only acts when the host booted UEFI (/sys/firmware/efi/efivars present). If efivars are
# absent (BIOS/CSM boot, or not mounted) it logs that the operator must REMOVE the live-USB so
# firmware falls back to the internal disk's \EFI\BOOT\BOOTX64.EFI, and does nothing else.
# Idempotent: removes any prior `cam-box` entries before creating a fresh one. Issue 1311: the
# entry is READ BACK (efi_cam_box_ensure); when it cannot be made an HD() entry that leads
# BootOrder the install FAILS loud (error) instead of reporting a success it never verified.
create_efi_boot_entry() {
    if [[ ! -d /sys/firmware/efi/efivars ]]; then
        warn "Host has no EFI vars (/sys/firmware/efi/efivars absent) — booted in BIOS/CSM mode or"
        warn "efivars not mounted. NOT creating an NVRAM boot entry. After install completes, REMOVE"
        warn "the live-USB so firmware boots the internal disk's \\\\EFI\\\\BOOT\\\\BOOTX64.EFI fallback."
        return 0
    fi
    if ! command -v efibootmgr &>/dev/null; then
        warn "efibootmgr not installed on the host live-USB — skipping the NVRAM boot entry. REMOVE"
        warn "the live-USB after install so firmware boots \\\\EFI\\\\BOOT\\\\BOOTX64.EFI on $DEVICE."
        return 0
    fi

    # #1066 D6: ONLY write the named entry into this HOST's NVRAM when the TARGET disk IS the host's
    # OWN boot disk (the on-box live-USB install case). When a stick is built on dev1 for another
    # box, $DEVICE is a removable target whose named entry belongs in the TARGET box's NVRAM, not
    # dev1's — writing it here pollutes the builder (had to be removed by hand on dev1) and the cam
    # box still gets nothing. In that case WARN and skip; setup-device.sh STEP 17d creates the entry
    # ON the box (the reliable place regardless of where the stick was built).
    local _host_root_src _host_boot_disk
    _host_root_src="$(findmnt -no SOURCE / 2>/dev/null || true)"
    _host_boot_disk="$(efi_whole_disk_of "$_host_root_src")"
    # issue 1620: a run from our own stick ON the target box writes the entry too (USB host, internal target).
    if ! efi_entry_belongs_here "$DEVICE" "$_host_boot_disk" \
        "$(lsblk -dno TRAN "$DEVICE" 2>/dev/null || true)" "$(lsblk -dno TRAN "$_host_boot_disk" 2>/dev/null || true)"; then
        warn "Target $DEVICE is NOT this builder's own boot disk ($_host_boot_disk, from findmnt / of $_host_root_src)"
        warn "— NOT writing a 'cam-box' NVRAM entry into THIS host's firmware (that would pollute the"
        warn "builder, e.g. dev1, and leave the target box with none). The named entry is created ON"
        warn "the target box by setup-device.sh STEP 17d (idempotent), and certified by verify-device (al)."
        return 0
    fi

    log "Creating named UEFI boot entry '$EFI_CAM_BOX_LABEL' for $DEVICE (ESP = partition 1; on-box install)..."

    # Issue 1311: `efibootmgr -c` reporting success is NOT proof. On the M.2 migration cam1 ended up
    # with no entry at all and cam2 with a firmware-mangled VenHw(...) path that was not first. The
    # shared efi_cam_box_ensure (scripts/lib/efi-boot-entry.sh, also run by setup-device.sh STEP 17d)
    # deletes any prior cam-box entry (`fresh` -- a new install's ESP has a new GUID), creates the
    # entry on the REAL removable core (grub-install --removable + #344 wrote \EFI\BOOT\BOOTX64.EFI;
    # \EFI\ubuntu\grubx64.efi does NOT exist with --removable), READS IT BACK with efibootmgr -v, and
    # repairs a mangled/stale/demoted entry. When it still cannot get an HD() entry that leads
    # BootOrder, the install fails loud instead of printing a success it never verified.
    local _esp_partuuid
    _esp_partuuid="$(efi_esp_partuuid_of_disk "$DEVICE")"
    if efi_cam_box_ensure "$DEVICE" "$_esp_partuuid" fresh; then
        EFI_ENTRY_RESULT="verified"
        log "UEFI boot entry '$EFI_CAM_BOX_LABEL' verified for $DEVICE: HD() device path, first in BootOrder."
    else
        error "the '$EFI_CAM_BOX_LABEL' UEFI entry could not be made correct (see the FAIL line above). Repair by hand on this box: efibootmgr -v, delete the bad entry (efibootmgr -b <num> -B), then efibootmgr -c -d $DEVICE -p 1 -L cam-box -l '\\\\EFI\\\\BOOT\\\\BOOTX64.EFI' and check it is an HD() path first in BootOrder. setup-device.sh STEP 17d re-checks it; verify-device.sh (al) certifies it."
    fi
}

# Cleanup and unmount
cleanup() {
    log "Cleaning up..."

    # Unmount in reverse order
    umount "$MOUNT_ROOT/dev/pts" 2>/dev/null || true
    umount "$MOUNT_ROOT/dev" 2>/dev/null || true
    umount "$MOUNT_ROOT/proc" 2>/dev/null || true
    umount "$MOUNT_ROOT/sys" 2>/dev/null || true
    umount "$MOUNT_ROOT/boot/efi" 2>/dev/null || true
    umount "$MOUNT_ROOT" 2>/dev/null || true

    sync
}

# Main
main() {
    check_requirements       # incl. check_required_files — fail loud BEFORE any disk write (#448)
    confirm_device
    cleanup_mounts
    partition_drive
    mount_filesystems
    install_base
    configure_system         # lays down grub + masks networkd-wait-online / ro-root grub units (#448)
    create_efi_boot_entry    # host-side named NVRAM UEFI entry, guarded on efivars (#448)
    cleanup

    echo ""
    log "========================================="
    log "USB Linux installation complete!"
    log "========================================="
    log "Release: Ubuntu $(appliance_release_value "$APPLIANCE_RELEASE" version_id) ($APPLIANCE_RELEASE)"
    log "User: newlevel"
    log "Password: newlevel"
    log "Root SSH: enabled (password: newlevel)"
    log "Network: DHCP on all ethernet interfaces"
    log "Boot: sshd starts on first boot (networkd-wait-online masked #448)"
    if [[ "$EFI_ENTRY_RESULT" == "verified" ]]; then
        log "Boot: named 'cam-box' UEFI entry verified (HD() path, first in BootOrder) — this box will boot the internal disk."
    elif [[ -d /sys/firmware/efi/efivars ]]; then
        # Issue 1311: never claim an entry this run did not write AND read back (the builder guard
        # or a missing efibootmgr skipped it -- see the WARN lines above).
        warn "Boot: NO 'cam-box' NVRAM entry was written by this run — setup-device.sh STEP 17d creates"
        warn "      and verifies it ON the box; verify-device.sh (al) certifies it."
    else
        warn "Boot: host has no EFI vars — REMOVE the USB so firmware boots the internal disk's"
        warn "      \\\\EFI\\\\BOOT\\\\BOOTX64.EFI (no NVRAM entry could be created)."
    fi
    log ""
    log "You can now remove the USB and boot from it."
}

# Run with cleanup on error — UNLESS sourced for unit tests (CREATE_USB_SOURCE_ONLY=1), which
# loads the functions (check_required_files, create_efi_boot_entry, arg parsing) WITHOUT executing
# the installer. Normal invocation (env var unset) runs exactly as before.
if [[ "${CREATE_USB_SOURCE_ONLY:-0}" != "1" ]]; then
    trap cleanup EXIT
    main
fi
