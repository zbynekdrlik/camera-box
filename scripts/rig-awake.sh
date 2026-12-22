#!/usr/bin/env bash
# rig-awake.sh (issue 1614) -- no rig box sleeps or saves power: switch it all off, or read the live state.
set -euo pipefail
#
# Owner, 16.12.2026: nothing on any rig box may sleep or save power unless he gave a concrete exception.
# The governor `performance` alone does not do it: every camera's capture core idled at 700 MHz and entered
# C6-C10 (exit up to 660 us) with that governor set.
#
# Usage: rig-awake.sh apply   write every knob below, then run the check
#        rig-awake.sh check   read them all; one `rig-awake: FAIL <what>` line per knob that still saves power
# Exit: 0 nothing can sleep; 1 something can (named); 2 bad usage.
#
# The knobs (one the box does not have is skipped; a write the kernel refuses shows up in the check):
#   - every core: governor + EPP performance, scaling_min_freq = scaling_max_freq = the hardware maximum;
#   - every C-state disabled except the plain halt C1 (owner, 16.12.2026: "c-states v biose vypnem a nespekulujem"): that
#     is what a BIOS with C-states off leaves. C1 saves no voltage or clock and wakes in about 1 us; C1E and deeper are
#     off. With C1 off too an idle thread busy-waits and takes part of its core from the other thread (strih-snv's
#     intercom: 7.7 / 6.3 bad seconds a minute against 4.0 / 3.0). A CPU that names no C1 (the N150 cameras) polls;
#   - USB and PCI runtime power management off;
#   - PCIe link power saving (ASPM) off in every device's own link register. The kernel's policy knob alone
#     is not the truth: the cameras' BIOS keeps ASPM to itself ("FADT indicates ASPM is unsupported"), the
#     kernel then refuses the write and the network card goes on with the BIOS setting;
#   - SATA link power management max_performance (a port that has none is skipped), NVMe power state transitions off,
#     HDA power_save 0;
#   - the processor's own graphics: Intel minimum clock = its maximum, AMD performance level `high`. (NVIDIA:
#     scripts/lib/obs-box-gpu-perf.sh; the network cards: dstack's NIC standard);
#   - Wi-Fi power saving off, where the box has a Wi-Fi card and `iw`;
#   - the long-term power limit of an N100 / N150 at least 15 W (vstack#97, 19.12.2026): the N150's firmware says 10 W,
#     a loaded camera sat on it and encoded a picture in 21 ms instead of 14.4;
#   - the lid switch taken from systemd-logind (issue 1425): under a CLOSED lid logind re-checks it after every event
#     and walks all of /sys/class each time, 16 % of strih-snv's CPU 0 for an action that is `ignore` anyway.
#     The rule is in 99-rig-awake.rules; `apply` makes it count without a reboot.
# `apply` runs up to 5 passes, 1 s apart, while something reads back wrong: the sound driver puts its PCI power control
# back to `auto` at the end of its own start (cam2's boots of 17.12. and 20.12.2026 failed on it). A card that starts
# after the boot run restarts the unit (99-rig-awake.rules).
# Installed as /usr/local/sbin/rig-awake on every box type by scripts/lib/mediabox-status.sh, run at every boot by
# systemd/rig-awake.service. RIG_AWAKE_SYS points the tests at a fake /sys.

SYS="${RIG_AWAKE_SYS:-/sys}"
CPU="$SYS/devices/system/cpu"
CPUINFO="${RIG_AWAKE_CPUINFO:-/proc/cpuinfo}"
# The owner's exceptions for THIS box (scripts/mediabox-boxes/<box>.env MEDIABOX_POWER_EXCEPTIONS, written here by
# scripts/lib/mediabox-status.sh). One today: AMD_GPU_LEVEL=auto (stream-pp, owner 18.12.2026, issue 1553: its APU
# shares 20 W, a GPU forced high starved the CPU and the USB rig card missed packets). No file = no exception.
CONF="${RIG_AWAKE_CONF:-/etc/rig-awake.conf}"
AMD_GPU_LEVEL=high
if [ -r "$CONF" ]; then
  while IFS= read -r line; do
    case "$line" in
      '' | '#'*) ;;
      AMD_GPU_LEVEL=auto) AMD_GPU_LEVEL=auto ;;
      *) echo "rig-awake: $CONF: '$line' is no exception rig-awake knows -- ignored, nothing saves power" >&2 ;;
    esac
  done <"$CONF"
fi
shopt -s nullglob

rd() { cat "$1" 2>/dev/null || true; }
put() { # put VALUE FILE: a refused write is named here and graded by the check
  [ -e "$2" ] || return 0
  { printf '%s\n' "$1" > "$2"; } 2>/dev/null || echo "rig-awake: could not write '$1' to $2" >&2
}

# byte FILE OFFSET -> the byte as a decimal number, "" past the end (an unprivileged reader gets 64 bytes)
byte() { od -An -tu1 -j "$2" -N 1 "$1" 2>/dev/null | tr -d ' '; }
# link_control DEVICE -> the config offset of its PCIe Link Control register; "" = no PCIe link
link_control() {
  local cfg="$1/config" at id hops=0
  at="$(byte "$cfg" 52)"
  while [ "${at:-0}" -ge 64 ] && [ "$hops" -lt 48 ]; do
    id="$(byte "$cfg" "$at")"
    [ -n "$id" ] || return 0
    if [ "$id" = 16 ]; then
      # the root complex's own parts (types 9 and 10) have no link
      case "$(($(byte "$cfg" "$((at + 2))") >> 4))" in 9 | 10) return 0 ;; esac
      echo "$((at + 16))"; return 0
    fi
    at="$(byte "$cfg" "$((at + 1))")"
    hops=$((hops + 1))
  done
}
# aspm_off: clear the two ASPM bits where they are set, the cards first and then the bridges above them
# (the PCIe order: the downstream end goes first)
aspm_off() {
  local bridges d at v class
  for bridges in 0 1; do
    for d in "$SYS"/bus/pci/devices/*; do
      class="$(rd "$d/class")"
      case "$class:$bridges" in 0x0604*:0) continue ;; 0x0604*:1) ;; *:1) continue ;; esac
      at="$(link_control "$d")"
      [ -n "$at" ] || continue
      v="$(byte "$d/config" "$at")"
      [ "$((v & 3))" != 0 ] || continue
      # shellcheck disable=SC2059  # the format IS the one byte to write
      printf "\\x$(printf %02x "$((v & 252))")" | dd of="$d/config" bs=1 seek="$at" conv=notrunc status=none 2>/dev/null \
        || echo "rig-awake: could not write the link register of ${d##*/}" >&2
    done
  done
}
sata_ports() { # the ports whose link power management the kernel can set
  local f
  for f in "$SYS"/class/scsi_host/host*/link_power_management_policy; do
    [ "$(rd "${f%_policy}_supported")" = 0 ] || printf '%s\n' "$f"
  done
}

wifi() { # the Wi-Fi interfaces whose power saving `iw` can set
  local d
  command -v iw >/dev/null 2>&1 || return 0
  for d in "$SYS"/class/net/*/phy80211; do d="${d%/phy80211}"; printf '%s\n' "${d##*/}"; done
}

long_limits() { # the long-term power limit files of an N100 / N150 that read below 15 W
  local n
  grep -qE '^model name.*\bN1[05]0\b' "$CPUINFO" 2>/dev/null || return 0
  for n in "$SYS"/class/powercap/intel-rapl*:[0-9]/constraint_*_name; do
    [ "$(rd "$n")" = long_term ] || continue
    n="${n%_name}_power_limit_uw"
    [ "$(rd "$n")" -ge 15000000 ] 2>/dev/null || printf '%s\n' "$n"
  done
}

lids() { # the input devices that are a lid switch
  local f
  for f in "$SYS"/class/input/event*/device/name; do
    [ "$(rd "$f")" != "Lid Switch" ] || printf '%s\n' "${f%/device/name}"
  done
}

apply() {
  local p s f
  for p in "$CPU"/cpu[0-9]*/cpufreq; do
    put performance "$p/scaling_governor"
    put performance "$p/energy_performance_preference"
    put "$(rd "$p/cpuinfo_max_freq")" "$p/scaling_max_freq"
    put "$(rd "$p/cpuinfo_max_freq")" "$p/scaling_min_freq"
  done
  for s in "$CPU"/cpu[0-9]*/cpuidle/state[0-9]*; do
    case "$(rd "$s/name")" in POLL) ;; C1) put 0 "$s/disable" ;; *) put 1 "$s/disable" ;; esac
  done
  put -1 "$SYS/module/usbcore/parameters/autosuspend"
  for f in "$SYS"/bus/usb/devices/*/power/control "$SYS"/bus/pci/devices/*/power/control; do put on "$f"; done
  f="$SYS/module/pcie_aspm/parameters/policy"
  # refused where the BIOS keeps ASPM to itself; the link registers below are what counts
  [ ! -e "$f" ] || { echo performance > "$f"; } 2>/dev/null || true
  aspm_off
  for f in $(sata_ports); do put max_performance "$f"; done
  for f in "$SYS"/class/nvme/nvme*/power/pm_qos_latency_tolerance_us; do put 0 "$f"; done
  put 0 "$SYS/module/snd_hda_intel/parameters/power_save"
  for f in "$SYS"/class/drm/card*/gt/gt*; do put "$(rd "$f/rps_max_freq_mhz")" "$f/rps_min_freq_mhz"; done
  for f in "$SYS"/class/drm/card*/device/power_dpm_force_performance_level; do put "$AMD_GPU_LEVEL" "$f"; done
  for f in $(wifi); do
    iw dev "$f" set power_save off || echo "rig-awake: Wi-Fi power saving of $f could not be switched off" >&2
  done
  for f in $(long_limits); do put 15000000 "$f"; done
  for f in $(lids); do
    { udevadm control --reload && udevadm trigger --action=change --settle "$f"; } \
      || echo "rig-awake: the lid switch ${f##*/} could not be taken from logind" >&2
  done
}

BAD=0
bad() { echo "rig-awake: FAIL $*"; BAD=1; }
want() { # want VALUE LABEL FILE...: every file that exists reads VALUE
  local v="$1" l="$2" f got n=0 ex=""
  shift 2
  for f in "$@"; do
    [ -e "$f" ] || continue
    got="$(rd "$f")"
    [ "$got" = "$v" ] || { n=$((n + 1)); ex="${ex:-$f reads '${got}'}"; }
  done
  [ "$n" = 0 ] || bad "$l is not '$v' on $n place(s), e.g. $ex"
}

check() {
  local p s f at n=0 ex="" states=0 links=0 name unread=0
  want performance "the CPU governor" "$CPU"/cpu[0-9]*/cpufreq/scaling_governor
  want performance "the CPU energy preference" "$CPU"/cpu[0-9]*/cpufreq/energy_performance_preference
  for p in "$CPU"/cpu[0-9]*/cpufreq; do
    [ "$(rd "$p/scaling_min_freq")" = "$(rd "$p/cpuinfo_max_freq")" ] || { n=$((n + 1)); ex="${ex:-$p: $(rd "$p/scaling_min_freq") of $(rd "$p/cpuinfo_max_freq") kHz}"; }
  done
  [ "$n" = 0 ] || bad "the lowest CPU clock is below the maximum on $n core(s), e.g. $ex"
  n=0 ex=""
  for s in "$CPU"/cpu[0-9]*/cpuidle/state[0-9]*; do
    states=$((states + 1))
    name="$(rd "$s/name")"
    [ -n "$name" ] || { bad "an idle state cannot be read: $s"; continue; }
    case "$name" in
      POLL) ;;
      C1) [ "$(rd "$s/disable")" = 0 ] || bad "the plain halt C1 is off at $s: an idle thread then busy-waits" ;;
      *) [ "$(rd "$s/disable")" = 1 ] || { n=$((n + 1)); ex="${ex:-$s $name ($(rd "$s/latency") us)}"; } ;;
    esac
  done
  [ "$n" = 0 ] || bad "a CPU idle state is allowed in $n place(s), e.g. $ex"
  want -1 "the USB autosuspend default" "$SYS/module/usbcore/parameters/autosuspend"
  want on "USB power control" "$SYS"/bus/usb/devices/*/power/control
  want on "PCI power control" "$SYS"/bus/pci/devices/*/power/control
  n=0 ex=""
  for f in "$SYS"/bus/pci/devices/*; do
    # only root reads past the first 64 bytes; the boot run is root and fails its unit on a saving link
    [ -n "$(byte "$f/config" 64)" ] || { unread=1; break; }
    at="$(link_control "$f")"
    [ -n "$at" ] || continue
    links=$((links + 1))
    [ "$(($(byte "$f/config" "$at") & 3))" = 0 ] || { n=$((n + 1)); ex="${ex:-${f##*/}}"; }
  done
  [ "$n" = 0 ] || bad "PCIe link power saving (ASPM) is on in $n device(s), e.g. $ex"
  mapfile -t p < <(sata_ports)
  want max_performance "SATA link power management" "${p[@]}"
  want 0 "NVMe power saving" "$SYS"/class/nvme/nvme*/power/pm_qos_latency_tolerance_us
  want 0 "HDA audio power saving" "$SYS/module/snd_hda_intel/parameters/power_save"
  for f in "$SYS"/class/drm/card*/gt/gt*; do
    [ ! -e "$f/rps_min_freq_mhz" ] || want "$(rd "$f/rps_max_freq_mhz")" "the Intel graphics minimum clock" "$f/rps_min_freq_mhz"
  done
  want "$AMD_GPU_LEVEL" "the AMD graphics performance level" "$SYS"/class/drm/card*/device/power_dpm_force_performance_level
  for f in $(wifi); do
    [[ "$(iw dev "$f" get power_save 2>&1)" == *"Power save: off"* ]] || bad "Wi-Fi power saving of $f is not off"
  done
  for f in $(long_limits); do bad "the long-term power limit is $(($(rd "$f") / 1000000)) W, below 15 W"; done
  for f in $(lids); do
    [[ "$(udevadm info --query=property "$f" 2>&1)" != *CURRENT_TAGS=*:power-switch:* ]] \
      || bad "logind watches the lid switch ${f##*/}: a closed lid costs it CPU on every event"
  done
  [ "$BAD" = 0 ] || return 1
  p=("$CPU"/cpu[0-9]*/cpufreq)
  f="${links} PCIe links"
  [ "$unread" = 0 ] || f="the PCIe links only by the boot run"
  [ "$AMD_GPU_LEVEL" = high ] || f="${f}; the owner's exception: AMD graphics on auto"
  echo "rig-awake: OK nothing can sleep (${#p[@]} core clocks at maximum, ${states} idle states and ${f} checked)"
}

case "${1-}" in
  apply)
    for _ in 1 2 3 4; do
      apply
      ! out="$(check)" || { printf '%s\n' "$out"; exit 0; }
      echo "rig-awake: not kept, written again in 1 s: $out" >&2
      sleep 1
    done
    apply; check ;;
  check) check ;;
  *) echo "usage: rig-awake.sh apply|check" >&2; exit 2 ;;
esac
