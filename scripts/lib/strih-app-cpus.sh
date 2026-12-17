#!/usr/bin/env bash
# airuleset:script-ok source-only lib (functions + constants only): sourcing runs in the CALLER's shell, so strict mode
# here would leak.
#
# scripts/lib/strih-app-cpus.sh -- issue 1553: on a STREAM box no program runs on the core that empties the rig network
# card. The card there is a USB one with a single interrupt (on a housekeeping CPU, strih-nic-irq.sh). When programs
# take time on that core the kernel empties the card too late and the card itself drops packets (`ethtool -S`:
# rx_missed): the JPEG XS program and the Dante sound lose data together. Which housekeeping CPU takes it moves with the
# re-balance (stream-snv 17.12.2026: CPU 1 of 0-1,12-19), so programs stay off every housekeeping CPU's core.
#   stream-pp, 17.12.2026, stream + recording off air, the load of a service (72 %), 130 s each: programs anywhere =
#   227 packets dropped, 8 pictures damaged; every program off CPUs 0-1 = 0 and 0. The A/B/A of 29.11.2026 said the same
#   (about 6.7 times fewer losses) and never became a setting, so the fault came back on 16.12.2026.
# The setting is the service manager's own default, `[Manager] CPUAffinity=`: PID 1 and everything it starts inherit it
# (the desktop session, the browsers, OBS's helpers). A unit with its own CPUAffinity= keeps that one, so the
# housekeeping units stay where they are. NOT a cpuset (`AllowedCPUs=` on user.slice): tried live on 16.12.2026, it
# made our own pinned services fail to start (status 215/CPUAFFINITY).
# It counts from the next boot: a running program keeps its CPUs.
#   strih_app_cpus_want     the CPUs programs may use: online minus every housekeeping CPU's whole core; `none` on
#                           a box without the rule (a strih: its card has many queues, scripts/lib/strih-housekeeping.sh)
#   strih_app_cpus_install  setup-strih step 11b: write the drop-in, or remove ours where the rule does not apply
#   strih_app_cpus_row      verify-strih item 16: the file and what PID 1 really runs with
# Seams: STRIH_APP_CPUS_ROOT (a prefix for /etc, /sys, /proc; default strih-housekeeping.sh's STRIH_HOUSEKEEPING_ROOT),
# STRIH_APP_CPUS_OWNER (owner:group, empty = leave it; default STRIH_HOUSEKEEPING_OWNER).

if ! declare -F obs_box_cpulist_expand >/dev/null; then
  # shellcheck source=/dev/null
  . "$(dirname "${BASH_SOURCE[0]}")/obs-box-background.sh"
fi

STRIH_APP_CPUS_HEADER="# camera-box issue 1553: no program on the core that empties the rig network card -- do not edit"

strih_app_cpus_path() { printf '%s/etc/systemd/system.conf.d/55-camera-box-app-cpus.conf\n' "${STRIH_APP_CPUS_ROOT:-${STRIH_HOUSEKEEPING_ROOT:-}}"; }

# _strih_app_cpus_minus ALL DROP -> the CPUs of ALL that DROP does not name, as a cpulist.
_strih_app_cpus_minus() {
  local all drop c out=""
  all="$(obs_box_cpulist_expand "$1")" && drop=" $(obs_box_cpulist_expand "$2") " || return 1
  for c in $all; do
    case "$drop" in *" $c "*) ;; *) out="${out}${out:+ }${c}" ;; esac
  done
  [ -n "$out" ] || return 1
  obs_box_cpulist_compress "$out"
}

strih_app_cpus_want() {
  local hk role last cpu="${STRIH_APP_CPUS_ROOT:-${STRIH_HOUSEKEEPING_ROOT:-}}/sys/devices/system/cpu" core cores="" online
  role="$(strih_box_fact STRIH_ROLE)" && hk="$(strih_lx_housekeeping_cpus)" || return 1
  if [ "$role" != stream ] || [ "$hk" = none ]; then
    printf 'none\n'
    return 0
  fi
  # every housekeeping CPU may take the card's interrupt (the re-balance places it by load), so every one of them
  # leaves with its whole core
  for last in $(obs_box_cpulist_expand "$hk") ; do
    core="$(head -n 1 "${cpu}/cpu${last}/topology/thread_siblings_list" 2>/dev/null || true)"
    if [ -z "$core" ]; then
      echo "app-cpus: the core of CPU ${last} cannot be read" >&2
      return 1
    fi
    cores="${cores:+${cores},}${core}"
  done
  online="$(head -n 1 "${cpu}/online" 2>/dev/null || true)"
  if [ -z "$online" ]; then
    echo "app-cpus: the online CPUs cannot be read" >&2
    return 1
  fi
  _strih_app_cpus_minus "$online" "$cores"
}

strih_app_cpus_text() { printf '%s\n[Manager]\nCPUAffinity=%s\n' "$STRIH_APP_CPUS_HEADER" "${1:?cpus required}"; }

strih_app_cpus_install() {
  local want dest owner="${STRIH_APP_CPUS_OWNER-${STRIH_HOUSEKEEPING_OWNER:-root:root}}"
  want="$(strih_app_cpus_want)" || return 1
  dest="$(strih_app_cpus_path)"
  if [ "$want" = none ]; then
    if [ -f "$dest" ] && [ "$(head -n 1 "$dest")" = "$STRIH_APP_CPUS_HEADER" ]; then
      rm -f -- "$dest" || return 1
      echo "  app CPUs: ${dest} removed, programs may run on every CPU from the next boot"
    fi
    return 0
  fi
  if [ -f "$dest" ] && [ "$(cat "$dest")" = "$(strih_app_cpus_text "$want")" ]; then
    echo "  app CPUs: programs on ${want}, unchanged"
    return 0
  fi
  install -d -m 0755 "${dest%/*}" && strih_app_cpus_text "$want" > "${dest}.new" && chmod 0644 "${dest}.new" || return 1
  [ -z "$owner" ] || chown "$owner" "${dest}.new" || return 1
  mv -f -- "${dest}.new" "$dest" || return 1
  echo "  app CPUs: programs on ${want}, off the network card's core (issue 1553) -- counts from the next boot"
}

strih_app_cpus_row() {
  local want dest got
  if ! want="$(strih_app_cpus_want)"; then bad "(hk-apps) the CPUs for programs cannot be derived (issue 1553)"; return 0; fi
  [ "$want" != none ] || return 0
  dest="$(strih_app_cpus_path)"
  if [ "$(cat "$dest" 2>/dev/null || true)" != "$(strih_app_cpus_text "$want")" ]; then
    bad "(hk-apps) ${dest} is missing or not CPUAffinity=${want}: programs may take the network card's core and it drops packets -- re-run setup-strih.sh step 11b, then reboot (issue 1553)"
    return 0
  fi
  got="$(awk '/^Cpus_allowed_list:/ { print $2 }' "${STRIH_APP_CPUS_ROOT:-${STRIH_HOUSEKEEPING_ROOT:-}}/proc/1/status" 2>/dev/null || true)"
  if [ "$got" = "$want" ]; then
    ok "(hk-apps) programs start on CPUs ${want}, off the network card's core"
  else
    bad "(hk-apps) the running service manager uses CPUs ${got:-unread}, not ${want}: the setting counts from the next boot -- reboot (issue 1553)"
  fi
}
