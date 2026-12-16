#!/usr/bin/env bash
# power-cut.sh (issue 1615) -- a rig box comes back by itself after a hard power cut, a crash or a freeze.
set -euo pipefail
#
# Owner, 16.12.2026: the boxes lose power without a shutdown and nobody is on site to repair one.
#
# Usage: power-cut.sh install   the files (root writable): fstab, the kernel options, the apt hook
#        power-cut.sh pending   exit 0 when `install` has something to write
#        power-cut.sh apply     what lives only until the next boot (power-cut.service runs it at every boot)
#        power-cut.sh check     one `power-cut: OK ...` line, or a `power-cut: FAIL <what>` line per gap
# Exit: 0 fine; 1 a gap (named) or a failed write; 2 bad usage.
#
#   - the boot partition (FAT has no journal) is read-only, and `nofail`: damaged, it no longer stops the boot
#     in emergency mode. The firmware reads it, Linux does not need it;
#   - `fsck.repair=yes`: the disk check repairs instead of waiting for an answer nobody types;
#   - `panic=10`: a crashed kernel restarts. Where kdump is loaded it runs first and restarts by itself;
#   - no 30 s boot menu after a boot that was cut;
#   - the chipset's hardware watchdog, fed by systemd: a frozen box restarts. Ubuntu blacklists every driver,
#     so nothing loads one by itself.
# Two kinds of boxes (owner, 16.12.2026). A camera or media box is pulled from the mains: it gets everything above. A
# work PC (a box whose declared services hold `obs`: strih, stream) is shut down normally and nothing here may make
# it worse: it gets only `nofail` and `fsck.repair=yes`, no watchdog, no read-only partition, its own boot menu. A
# box with no readable service list counts as a work PC.
# Installed as /usr/local/sbin/power-cut on every box type by scripts/lib/mediabox-status.sh.
# POWER_CUT_ROOT points the tests at a fake box.

R="${POWER_CUT_ROOT:-}"
WATCHDOG_S=60
FSTAB="$R/etc/fstab"
GRUB_CFG="$R/etc/default/grub.d/95-power-cut.cfg"
APT_CFG="$R/etc/apt/apt.conf.d/95-power-cut"
# the list staged beside this script (the installer runs it from there), else the installed one
SERVICES="${0%/*}/services.json"
[ -e "$SERVICES" ] || SERVICES="$R/etc/mediabox/services.json"
PC=1
# a camera or media box only on a readable list that names services and no `obs`; every doubt is a work PC
case "$(tr -d '[:space:]' 2>/dev/null <"$SERVICES" || true)" in
  *'"id":"obs"'*) ;;
  '{'*'"services":[{'*'"id":"'*'}') PC="" ;;
esac
BOOT_ARGS="fsck.repair=yes"
EFI_OPTS="nofail"
GRUB_TEXT="# camera-box issue 1615: what a box needs to come back by itself after a power cut"
if [ -z "$PC" ]; then
  BOOT_ARGS="fsck.repair=yes panic=10"
  EFI_OPTS="ro,nofail"
  GRUB_TEXT="$GRUB_TEXT
GRUB_RECORDFAIL_TIMEOUT=0"
fi
GRUB_TEXT="$GRUB_TEXT
GRUB_CMDLINE_LINUX=\"\$GRUB_CMDLINE_LINUX $BOOT_ARGS\""
# a grub update writes the boot partition: open it for apt, close it again
APT_TEXT='// camera-box issue 1615: the boot partition is read-only outside a package run
DPkg::Pre-Invoke { "mountpoint -q /boot/efi && mount -o remount,rw /boot/efi || true"; };
DPkg::Post-Invoke { "mountpoint -q /boot/efi && mount -o remount,ro /boot/efi || true"; };'

# fstab_wanted: the fstab with EFI_OPTS in the /boot/efi line, every other line byte for byte
fstab_wanted() {
  awk -v first="$EFI_OPTS" '$1 !~ /^#/ && $2 == "/boot/efi" {
      n = split($4, o, ","); out = first
      for (i = 1; i <= n; i++) if (o[i] != "rw" && o[i] != "ro" && o[i] != "nofail" && o[i] != "defaults") out = out "," o[i]
      print $1, $2, $3, out, 0, 2; next }
    { print }' "$FSTAB"
}
# put FILE TEXT -> writes TEXT beside FILE, syncs it and renames it over FILE; rc 1 = FILE is as it was
put() {
  mkdir -p "${1%/*}" && printf '%s\n' "$2" > "$1.new" && chmod 0644 "$1.new" && sync "$1.new" \
    && mv -f "$1.new" "$1" && sync "${1%/*}" && return 0
  rm -f -- "$1.new"
  echo "power-cut: could not write $1" >&2
  return 1
}
same() { [ "$(cat "$1" 2>/dev/null || true)" = "$2" ]; }

grub_done() { same "$GRUB_CFG" "$GRUB_TEXT" && grep -qE "$BOOT_ARGS( |\$)" "$R/boot/grub/grub.cfg" 2>/dev/null; }
apt_done() { if [ -n "$PC" ]; then [ ! -e "$APT_CFG" ]; else same "$APT_CFG" "$APT_TEXT"; fi; }
pending() { ! same "$FSTAB" "$(fstab_wanted)" || ! apt_done || ! grub_done; }
install_files() {
  local want
  want="$(fstab_wanted)"
  [ -n "$want" ] || { echo "power-cut: $FSTAB is empty or unreadable; nothing was changed" >&2; return 1; }
  same "$FSTAB" "$want" || put "$FSTAB" "$want"
  if [ -n "$PC" ]; then rm -f -- "$APT_CFG"; else apt_done || put "$APT_CFG" "$APT_TEXT"; fi
  if ! grub_done; then
    put "$GRUB_CFG" "$GRUB_TEXT"
    update-grub || { echo "power-cut: update-grub failed" >&2; return 1; }
  fi
}

kdump_loaded() { [ "$(cat "$R/sys/kernel/kexec_crash_loaded" 2>/dev/null || echo 0)" = 1 ]; }
watchdog_us() { systemctl show -p RuntimeWatchdogUSec --value 2>/dev/null || true; }

apply() {
  local m
  [ -z "$PC" ] || return 0
  kdump_loaded || echo 10 > "$R/proc/sys/kernel/panic"
  # the ACPI table's driver first: it exists only where the firmware describes the watchdog itself
  for m in wdat_wdt iTCO_wdt sp5100_tco; do
    [ ! -e "$R/dev/watchdog0" ] || break
    modprobe "$m" 2>/dev/null || true
    udevadm settle --timeout=5 2>/dev/null || true
  done
  if [ -e "$R/dev/watchdog0" ]; then
    busctl set-property org.freedesktop.systemd1 /org/freedesktop/systemd1 org.freedesktop.systemd1.Manager \
      RuntimeWatchdogUSec t "${WATCHDOG_S}000000" || echo "power-cut: systemd did not take the watchdog" >&2
  fi
  ! mountpoint -q /boot/efi || mount -o remount,ro /boot/efi || echo "power-cut: the boot partition stays writable" >&2
}

gaps=0
gap() { echo "power-cut: FAIL $1"; gaps=1; }
check() {
  local wd opts next="" what
  same "$FSTAB" "$(fstab_wanted)" || gap "a damaged boot partition stops the boot (fstab)"
  what="a camera or media box: boot partition read-only, "
  opts=",$(findmnt -no OPTIONS /boot/efi 2>/dev/null || true),"
  case "$opts" in *,rw,*) [ -n "$PC" ] || gap "the boot partition is writable" ;; esac
  apt_done || gap "the apt hook of the boot partition is not the one of this kind of box"
  if [ -e "$R/boot/grub/grub.cfg" ] && [ ! -r "$R/boot/grub/grub.cfg" ]; then
    next=" (only the boot run reads the boot menu)"
  else
    grub_done || gap "the boot options are not in grub.cfg"
    [ -n "$PC" ] || ! grep -q 'set timeout=30' "$R/boot/grub/grub.cfg" 2>/dev/null || gap "30 s boot menu after a cut boot"
  fi
  [ -n "$PC" ] || kdump_loaded || [ "$(cat "$R/proc/sys/kernel/panic" 2>/dev/null || echo 0)" != 0 ] || gap "a crashed kernel stays down"
  wd="no hardware watchdog on this board"
  if [ -n "$PC" ]; then
    what="a work PC: the boot goes on and repairs the disk, " wd="nothing else is changed on it"
  elif [ -e "$R/dev/watchdog0" ]; then
    case "$(watchdog_us)" in '' | 0) gap "the hardware watchdog is not armed" ;; *) wd="hardware watchdog armed, ${WATCHDOG_S} s" ;; esac
  fi
  grep -q 'fsck.repair=yes' "$R/proc/cmdline" 2>/dev/null || next="$next (the boot options count from the next boot)"
  [ "$gaps" != 0 ] || echo "power-cut: OK $what$wd$next"
  return "$gaps"
}

case "${1-}" in
  install) install_files ;;
  pending) pending ;;
  apply) apply; check ;;
  check) check ;;
  *) echo "usage: power-cut.sh install|pending|apply|check" >&2; exit 2 ;;
esac
