#!/usr/bin/env bash
# airuleset:script-ok sourced pure-function library (mirrors rt-kernel-plan.sh / ro-root.sh) -- pure
# string builders only; `set -euo pipefail` must NEVER be set here because sourcing this file executes
# it in the CALLER's shell and would leak strict mode into whichever script sources it. Every function
# reads only its args and prints to stdout: no globals, no I/O.
#
# scripts/lib/appliance-release.sh -- issue 1598: the ONE place the appliance's Ubuntu release choices
# live. The cambox / media-box appliance (create-usb-linux.sh, then setup-device.sh + verify-device.sh)
# was noble-only; the owner decided (14.12.2026) that mediabox-besiedka-snv goes straight on Ubuntu
# 26.04 LTS (resolute) and the rest of the fleet follows once it proves itself. Every choice that
# differs per release is a row of appliance_release_value, keyed on the release codename -- never an
# `if resolute` in a caller.
#
# The resolute kernel line (read from the real archive in a scratch resolute chroot, 14.12.2026):
#   linux-lowlatency-7.0 7.0.0-48.48  Depends: linux-image-generic-7.0 (= 7.0.0-48.48),
#                                              linux-headers-generic-7.0 (= 7.0.0-48.48), lowlatency-kernel
#   linux-image-generic-7.0           Depends: linux-image-7.0.0-48-generic, linux-modules-7.0.0-48-generic, ...
#   lowlatency-kernel 1.3             /etc/default/grub.d/99-lowlatency.cfg = preempt=full rcu_nocbs=all
# The SAME properties as the noble line (linux-lowlatency-hwe-24.04 = the HWE 7.0 image +
# lowlatency-kernel, preempt=full): a 7.0 image, the lowlatency-kernel boot parameters, a meta whose
# Depends names the ONE image. The versioned -7.0 metas track the 7.0 kernel for the life of 26.04, as
# noble's HWE metas do (7.0 is noble's last HWE kernel); linux-lowlatency-hwe-26.04 would move to a
# newer kernel at 26.04.2, and the GA linux-lowlatency / linux-image-generic would collide with the
# name rt-kernel-plan.sh's noble planner reads as the stale GA 6.8 meta. Both i915 and xe of
# 7.0.0-48-generic list the N150 GPU (pci:v00008086d000046D4).
#
# Pure functions (tests: tests/python/test_appliance_release_1598.py):
#   appliance_releases               -> the releases the appliance builds, the default first
#   appliance_release_value REL KEY  -> one release-specific value (rc 1: unknown release or key)
#   os_release_codename TEXT         -> VERSION_CODENAME (else UBUNTU_CODENAME) of an os-release text

# appliance_releases -> the releases the appliance builds and certifies, space-separated; the first is
# the default (create-usb-linux.sh without --release).
appliance_releases() { printf 'noble resolute'; }

# appliance_release_value RELEASE KEY -> the value of KEY for RELEASE on stdout, rc 0. An unknown
# release or key prints nothing and returns 1 (a caller never guesses a name). Keys:
#   version_id           the os-release VERSION_ID the release reports
#   debootstrap_script   the debootstrap script create-usb-linux.sh passes explicitly; empty = the host
#                        debootstrap's own script for the suite (noble: exactly today's command). A
#                        noble host's debootstrap (1.0.134ubuntu2, dev1 and the noble stick) has no
#                        resolute script; every Ubuntu suite since gutsy uses the gutsy script.
#   kernel_flavour       the kernel line meta create-usb installs and holds (the lowlatency meta)
#   kernel_image_meta    the image meta the flavour depends on; its Depends names the ONE kernel image
#   kernel_headers_meta  the headers meta the flavour depends on
#   time_daemon_meta     the metapackage that depends on a time daemon, purged BEFORE the #591
#                        timesync purge (empty = none): resolute's ubuntu-minimal Depends
#                        `chrony | time-daemon`, and apt 3 keeps that satisfied by INSTALLING another
#                        provider for each one purged (chrony -> ntpsec -> chrony, live build
#                        14.12.2026); noble's ubuntu-minimal has no such dependency and stays.
appliance_release_value() {
  case "${1:-}:${2:-}" in
    noble:version_id) printf '24.04' ;;
    noble:debootstrap_script) printf '' ;;
    noble:kernel_flavour) printf 'linux-lowlatency-hwe-24.04' ;;
    noble:kernel_image_meta) printf 'linux-image-generic-hwe-24.04' ;;
    noble:kernel_headers_meta) printf 'linux-headers-generic-hwe-24.04' ;;
    noble:time_daemon_meta) printf '' ;;
    resolute:version_id) printf '26.04' ;;
    resolute:debootstrap_script) printf 'gutsy' ;;
    resolute:kernel_flavour) printf 'linux-lowlatency-7.0' ;;
    resolute:kernel_image_meta) printf 'linux-image-generic-7.0' ;;
    resolute:kernel_headers_meta) printf 'linux-headers-generic-7.0' ;;
    resolute:time_daemon_meta) printf 'ubuntu-minimal' ;;
    *) return 1 ;;
  esac
}

# os_release_codename TEXT -> the release codename an os-release TEXT names: VERSION_CODENAME, else
# UBUNTU_CODENAME, with one level of quotes removed; rc 1 (nothing printed) when neither row is set.
# It does not judge the codename: appliance_release_value says whether the appliance knows it. The
# text is parsed, never sourced (a box's file is data).
os_release_codename() {
  local line key val ver="" ubu=""
  while IFS= read -r line; do
    case "$line" in
      VERSION_CODENAME=* | UBUNTU_CODENAME=*) ;;
      *) continue ;;
    esac
    key="${line%%=*}"
    val="${line#*=}"
    val="${val%$'\r'}"
    case "$val" in
      \"*\") val="${val#\"}"; val="${val%\"}" ;;
      \'*\') val="${val#\'}"; val="${val%\'}" ;;
    esac
    if [ "$key" = VERSION_CODENAME ]; then ver="$val"; else ubu="$val"; fi
  done <<<"${1:-}"
  if [ -n "$ver" ]; then
    printf '%s' "$ver"
  elif [ -n "$ubu" ]; then
    printf '%s' "$ubu"
  else
    return 1
  fi
}
