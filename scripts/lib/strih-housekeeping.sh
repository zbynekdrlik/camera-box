#!/usr/bin/env bash
# airuleset:script-ok source-only lib (defines functions only, no top-level statements) -- the
# scripts/lib/*.sh convention: sourcing runs in the CALLER's shell, so strict mode here would leak into it.
#
# scripts/lib/strih-housekeeping.sh -- issue 1425 (design 7106973291, dstack#476 + the 23.11.2026 exec
# snoop): a strih box's housekeeping runs on the CPUs OBS does not use, the box fact
# STRIH_HOUSEKEEPING_CPUS (strih-snv 0-3 = the complement of the OBS mask 4-15, which setup-strih step 11
# derives from this fact, ROZHODNUTE 7183885100; `none` = nothing moved).
#
# Root cause (read live 23.11.2026 on strih-snv): OBS runs on 2-15 (/etc/strih-isolated-cpus.conf), but
# the Aquantia RX IRQs kept smp_affinity_list 0-15 with 8 RSS queues and netdev_budget_usecs 2000, and
# rustdesk (spawning ps / loginctl / sh / pgrep ~6/s), strih_display_watch.py (xrandr 0.5/s) and the OBS
# launcher's shutdown watch (stat / tail / grep / sleep 1/s) all ran on OBS CPUs. Those wake-ups delayed
# dlink's RX pump and OBS's audio thread (the late_to_mix events of issue 1425).
#
# The spread (design 7119179275, 24.11.2026, superseding the CPU-1-alone split of 7116063669): one CPU could
# not carry the RX softirq (CPU 1 ~86 % softirq, time_squeeze, InDroppedDma). EVERY CPU of the set carries rig
# NIC IRQs (strih_housekeeping_irq_cpus, strih-snv 0-1), each IRQ on ONE of them, balanced by its measured rate
# by the oneshot; the FIRST CPU also carries the tasks below and rig-background.slice
# (strih_housekeeping_task_cpus, strih-snv 0). The program-audio sampler leaves the set for the OBS mask.
#
# What this lib does (setup-strih step 11b, verify-strih item 16):
#   * the rig NIC's IRQs + RSS: the step-11b boot oneshot (strih_nic_irq_affinity_script_text in
#     strih-provision.sh, generalised in place) -- not here;
#   * /etc/strih-housekeeping-cpus.conf: the TASK CPU list, read by strih-obs-start.sh, which puts its own
#     shutdown watch (the stat / grep / tail loop) there at nice 10 at the next OBS start;
#   * NO netdev_budget_usecs change: kernel 7.0 at HZ 1000 refuses anything below 2000 us (EINVAL, read on
#     strih-snv 23.11.2026), which is what the box runs; a leftover 60-strih-housekeeping.conf of ours is
#     removed and verify reports the running value;
#   * CPUAffinity= + Nice=10 drop-ins for rustdesk.service (system) and strih-display-watch.service (the
#     operator's --user unit); a running unit whose drop-in changed is restarted (a stopped one is never
#     started);
#   * issue 1569: CPUAffinity= drop-ins (NO Nice, NEVER a restart) for nvidia-powerd, systemd-logind
#     and dbus on the task CPU, intercom-hub on the fact STRIH_INTERCOM_HUB_CPUS; a changed one moves the running unit in place (taskset -a over
#     its cgroup); verify `(hk-pin)`;
#   * a udev rule that sets the RSS channel count at `add`, before the link is up, so the boot oneshot's
#     `ethtool -L` (a ring re-init = a link drop) never runs after network-online (review round 1);
#   * a NetworkManager dispatcher hook that re-runs the oneshot's script on the rig NIC's `up`: a link
#     reset re-requests the IRQs with the driver's own affinity.
#   * strih-nic-irq-rebalance.timer + .service (design 7119686502): the same script once, 5 min after boot,
#     when the rig carries traffic (the boot oneshot's sample reads every rate 0); the timer enabled, never
#     started.
#   * strih-nic-irq-rebalance-obs.timer + /etc/sudoers.d/strih-nic-irq-rebalance-obs (design 7182688018): the
#     same service once, 180 s after each strih OBS start, armed by the OBS launcher (an OBS restart re-creates
#     every flow, so the measured map goes stale).
# `none` removes our files (header-checked: a file without our first line is never touched).
#
# Seams (tests): STRIH_HOUSEKEEPING_ROOT (prefix of /etc and /proc/sys), STRIH_HOUSEKEEPING_OWNER (the
# root files' owner), STRIH_HOUSEKEEPING_SYS (/sys), STRIH_HOUSEKEEPING_PROC (/proc for pids),
# STRIH_HOUSEKEEPING_IPADDR (the `ip -o -4 addr show` text), STRIH_HOUSEKEEPING_SAMPLE_S (the (hk-rx) +
# (hk-softnet) sample, default 2 s), ETHTOOL. systemctl / udevadm / sleep from PATH.
# Needs scripts/lib/obs-box-write.sh + obs-box-background.sh (sourced here when absent) and, for the
# grade, the caller's ok / bad / note.

# The two sources are not followed by shellcheck (source=/dev/null): both libs are linted on their own, and
# following them from here grew verify-strih.sh's closure by ~250 MB (the issue-1395 memory budget).
if ! declare -F _obs_box_write_text >/dev/null; then
  # shellcheck source=/dev/null
  . "$(dirname "${BASH_SOURCE[0]}")/obs-box-write.sh"
fi
if ! declare -F obs_box_cpulist_expand >/dev/null; then
  # shellcheck source=/dev/null
  . "$(dirname "${BASH_SOURCE[0]}")/obs-box-background.sh"
fi

if ! declare -F strih_app_cpus_want >/dev/null; then
  # shellcheck source=/dev/null
  . "$(dirname "${BASH_SOURCE[0]}")/strih-app-cpus.sh" # issue 1553: programs off the network card's core (stream)
fi

STRIH_HOUSEKEEPING_HEADER="# camera-box issue 1425: housekeeping off the OBS CPUs (scripts/lib/strih-housekeeping.sh) -- do not edit"
STRIH_HOUSEKEEPING_NICE=10
# The units placed on the housekeeping CPUs: <scope>:<unit>.
# issue 1637: the Satellite watch is a oneshot, a new python3 every 30 s (0.3-0.5 s, on an OBS core before).
# issue 1425: the two IRQ placement oneshots start ~100 short processes; unpinned they ran on the CPUs that serve
# the camera queues, and two card losses (22.12.2026) fell inside a check.
STRIH_HOUSEKEEPING_UNITS=(system:rustdesk.service user:strih-display-watch.service user:strih-satellite-watch.service
  system:strih-nic-irq-rebalance-check.service system:strih-nic-irq-rebalance.service)

strih_housekeeping_conf_path() { printf '%s/etc/strih-housekeeping-cpus.conf\n' "${STRIH_HOUSEKEEPING_ROOT:-}"; }
strih_housekeeping_sysctl_path() { printf '%s/etc/sysctl.d/60-strih-housekeeping.conf\n' "${STRIH_HOUSEKEEPING_ROOT:-}"; }
strih_housekeeping_budget_proc() { printf '%s/proc/sys/net/core/netdev_budget_usecs\n' "${STRIH_HOUSEKEEPING_ROOT:-}"; }
strih_housekeeping_isolated_path() { printf '%s/etc/strih-isolated-cpus.conf\n' "${STRIH_HOUSEKEEPING_ROOT:-}"; }
strih_housekeeping_online_path() { printf '%s/devices/system/cpu/online\n' "${STRIH_HOUSEKEEPING_SYS:-/sys}"; }
strih_housekeeping_udev_path() { printf '%s/etc/udev/rules.d/71-strih-housekeeping-rss.rules\n' "${STRIH_HOUSEKEEPING_ROOT:-}"; }
strih_housekeeping_hook_path() { printf '%s/etc/NetworkManager/dispatcher.d/60-strih-housekeeping-irq\n' "${STRIH_HOUSEKEEPING_ROOT:-}"; }
STRIH_HOUSEKEEPING_IRQ_SCRIPT=/usr/local/bin/strih-nic-irq-affinity.sh

# strih_housekeeping_udev_text DRIVER COUNT -> the rule: a PCIe NIC (one with msi_irqs) of DRIVER gets COUNT
# combined RSS channels at `add`, while it is still down, so no link drops.
strih_housekeeping_udev_text() {
  printf '%s\n' "$STRIH_HOUSEKEEPING_HEADER"
  printf 'ACTION=="add", SUBSYSTEM=="net", DRIVERS=="%s", TEST=="device/msi_irqs", RUN+="/usr/sbin/ethtool -L $name combined %s"\n' \
    "${1:?driver required}" "${2:?count required}"
}

# strih_housekeeping_hook_text DRIVER -> the NetworkManager dispatcher hook (IFACE ACTION): on `up` of a
# DRIVER NIC, the step-11b oneshot's script re-places the IRQs (the RSS count is already right then).
strih_housekeeping_hook_text() {
  printf '#!/bin/sh\n%s\n' "$STRIH_HOUSEKEEPING_HEADER"
  printf '# NetworkManager runs it as <iface> <action>: a link reset re-requests the rig NIC IRQs with the\n'
  printf "# driver's own affinity, so every up of a %s NIC puts them back on the housekeeping CPUs.\n" "${1:?driver required}"
  printf '[ "$2" = up ] || exit 0\n[ -x %s ] || exit 0\n' "$STRIH_HOUSEKEEPING_IRQ_SCRIPT"
  printf 'drv="$(readlink -f "/sys/class/net/$1/device/driver" 2>/dev/null || true)"\n'
  printf '[ "${drv##*/}" = %s ] || exit 0\nexec %s\n' "$1" "$STRIH_HOUSEKEEPING_IRQ_SCRIPT"
}

# The delayed re-balance (design 7119686502): the boot oneshot samples the IRQ rates before traffic flows
# (every rate 0 = the round-robin fallback), so a timer runs the same script once, 5 min after boot, when
# the strih OBS pulls the cameras + the program. Once per boot only: every IRQ move costs a loss burst.
STRIH_HOUSEKEEPING_REBALANCE=strih-nic-irq-rebalance
strih_housekeeping_rebalance_path() {
  case "${1:?service|timer|obs required}" in
    obs) printf '%s/etc/systemd/system/%s-obs.timer\n' "${STRIH_HOUSEKEEPING_ROOT:-}" "$STRIH_HOUSEKEEPING_REBALANCE" ;;
    check) printf '%s/etc/systemd/system/%s-check.service\n' "${STRIH_HOUSEKEEPING_ROOT:-}" "$STRIH_HOUSEKEEPING_REBALANCE" ;;
    checktimer) printf '%s/etc/systemd/system/%s-check.timer\n' "${STRIH_HOUSEKEEPING_ROOT:-}" "$STRIH_HOUSEKEEPING_REBALANCE" ;;
    *) printf '%s/etc/systemd/system/%s.%s\n' "${STRIH_HOUSEKEEPING_ROOT:-}" "$STRIH_HOUSEKEEPING_REBALANCE" "$1" ;;
  esac
}

# strih_housekeeping_rebalance_service_text -> systemd/strih-nic-irq-rebalance.service (byte-parity test):
# a plain oneshot (no RemainAfterExit, no [Install]: only the timer starts it).
strih_housekeeping_rebalance_service_text() {
  printf '%s\n' "$STRIH_HOUSEKEEPING_HEADER"
  printf '[Unit]\nDescription=strih box: re-balance the rig-NIC IRQs by their measured rate once the rig carries traffic (issue 1425)\n'
  printf 'Documentation=https://github.com/zbynekdrlik/camera-box\nAfter=strih-nic-irq-affinity.service\n\n'
  printf '[Service]\nType=oneshot\nExecStart=%s\n' "$STRIH_HOUSEKEEPING_IRQ_SCRIPT"
}

# strih_housekeeping_rebalance_timer_text -> systemd/strih-nic-irq-rebalance.timer (byte-parity test):
# once, 5 min after boot; no Persistent (a missed boot run is not caught up).
strih_housekeeping_rebalance_timer_text() {
  printf '%s\n' "$STRIH_HOUSEKEEPING_HEADER"
  printf '[Unit]\nDescription=strih box: re-balance the rig-NIC IRQs 5 min after boot (issue 1425)\n'
  printf 'Documentation=https://github.com/zbynekdrlik/camera-box\n\n'
  printf '[Timer]\nOnBootSec=5min\nUnit=%s.service\n\n[Install]\nWantedBy=timers.target\n' "$STRIH_HOUSEKEEPING_REBALANCE"
}

# The re-place after every OBS start (issuecomment-7182637589, design 7182688018): the placement is valid only
# for the flow set it measured, and an OBS restart re-creates every NDI / JPEG XS / Dante flow, so the RSS hash
# moves the heavy queues. The OBS launcher (the operator's strih-obs.service) arms this timer with the ONE
# command the sudoers line below allows; a restart of the timer re-arms OnActiveSec, so the same re-balance
# service runs once, 180 s after each OBS start, when the cameras + the program flow (the periodic skew check
# below covers flow changes without an OBS restart).
STRIH_HOUSEKEEPING_OBS_ARM="/usr/bin/systemctl restart --no-block ${STRIH_HOUSEKEEPING_REBALANCE}-obs.timer"
strih_housekeeping_sudoers_path() { printf '%s/etc/sudoers.d/%s-obs\n' "${STRIH_HOUSEKEEPING_ROOT:-}" "$STRIH_HOUSEKEEPING_REBALANCE"; }

# strih_housekeeping_rebalance_obs_text -> systemd/strih-nic-irq-rebalance-obs.timer (byte-parity test): no
# [Install] (only the launcher starts it), AccuracySec=1s so the 180 s is 180 s.
strih_housekeeping_rebalance_obs_text() {
  printf '%s\n' "$STRIH_HOUSEKEEPING_HEADER"
  printf '[Unit]\nDescription=strih box: re-balance the rig-NIC IRQs 180 s after each strih OBS start (issue 1425)\n'
  printf 'Documentation=https://github.com/zbynekdrlik/camera-box\n\n'
  printf '[Timer]\nOnActiveSec=180s\nAccuracySec=1s\nUnit=%s.service\n' "$STRIH_HOUSEKEEPING_REBALANCE"
}

# The periodic skew check (design 7235012847): a flow change (a cambox restart, an E2E teardown, a rig-mode
# switch) re-hashes the heavy RSS queues WITHOUT an OBS restart, so neither timer above re-places them
# (28.11.2026: the 02:49 map read cpu3 60.8 %soft at 06:15). Every 5 min the same script samples and moves
# IRQs only when the current map's busiest CPU carries more than STRIH_HOUSEKEEPING_SKEW_PCT % over the
# target's; a balanced box is never touched. A re-place at 06:37 cost no Dante hole (rx_holes, rx_late flat).
STRIH_HOUSEKEEPING_SKEW_PCT=25

# strih_housekeeping_rebalance_check_text -> systemd/strih-nic-irq-rebalance-check.service (byte-parity test).
strih_housekeeping_rebalance_check_text() {
  printf '%s\n' "$STRIH_HOUSEKEEPING_HEADER"
  printf '[Unit]\nDescription=strih box: re-place the rig-NIC IRQs only when the current map is skewed (issue 1425)\n'
  printf 'Documentation=https://github.com/zbynekdrlik/camera-box\nAfter=strih-nic-irq-affinity.service\n\n'
  printf '[Service]\nType=oneshot\nEnvironment=IRQ_SKEW_PCT=%s\nExecStart=%s\n' "$STRIH_HOUSEKEEPING_SKEW_PCT" "$STRIH_HOUSEKEEPING_IRQ_SCRIPT"
}

# strih_housekeeping_rebalance_checktimer_text -> systemd/strih-nic-irq-rebalance-check.timer (byte-parity
# test): 10 min after the timer starts (at boot: after the 5-min boot re-balance; from setup step 11b: after
# it installed the new IRQ script, which it does AFTER this start -- OnBootSec fired the old one at once,
# strih-snv 28.11.2026), then every 5 min after each run, spread
# over 2 min like every 5-min timer of the repo (test_watchdog_batch_spread_1387).
strih_housekeeping_rebalance_checktimer_text() {
  printf '%s\n' "$STRIH_HOUSEKEEPING_HEADER"
  printf '[Unit]\nDescription=strih box: check the rig-NIC IRQ balance every 5 min (issue 1425)\n'
  printf 'Documentation=https://github.com/zbynekdrlik/camera-box\n\n'
  printf '[Timer]\nOnActiveSec=10min\nOnUnitActiveSec=5min\nRandomizedDelaySec=120\nUnit=%s-check.service\n\n[Install]\nWantedBy=timers.target\n' "$STRIH_HOUSEKEEPING_REBALANCE"
}

# strih_housekeeping_sudoers_text USER -> the one sudoers line: USER may arm the OBS-start timer, nothing else.
strih_housekeeping_sudoers_text() {
  printf '%s\n%s ALL=(root) NOPASSWD: %s\n' "$STRIH_HOUSEKEEPING_HEADER" "${1:?user required}" "$STRIH_HOUSEKEEPING_OBS_ARM"
}

# strih_housekeeping_sudoers_install OWNER USER -> the sudoers line, checked by `visudo -cf` before the write
# (a line visudo refuses is never written: a broken sudoers.d file disables sudo box-wide). rc 1 named.
strih_housekeeping_sudoers_install() {
  local owner="$1" user="$2" dest tmp rc
  dest="$(strih_housekeeping_sudoers_path)"
  tmp="$(mktemp)" || { echo "housekeeping: no temp file for the sudoers check" >&2; return 1; }
  strih_housekeeping_sudoers_text "$user" > "$tmp"
  if ! visudo -cf "$tmp" >/dev/null; then
    rm -f "$tmp"
    echo "housekeeping: the rendered sudoers line for ${dest} does not parse (visudo -cf) -- nothing written" >&2
    return 1
  fi
  rm -f "$tmp"
  [ -d "${dest%/*}" ] || install -d -m 0750 "${dest%/*}" || { echo "housekeeping: cannot create ${dest%/*}" >&2; return 1; }
  rc=0; _strih_housekeeping_put "$dest" 0440 "$owner" housekeeping strih_housekeeping_sudoers_text "$user" || rc=$?
  [ "$rc" != 1 ] || return 1
  return 0
}

# strih_housekeeping_rebalance_install OWNER USER -> the three units written if changed (daemon-reload then),
# the boot timer enabled when it is not; nothing started (the boot timer fires at the next boot, the OBS-start
# timer when the launcher arms it). Then USER's sudoers line for the arm. rc 1 on a write failure; a failed
# reload / enable is a WARN (verify item 16 FAILs it).
strih_housekeeping_rebalance_install() {
  local owner="$1" user="$2" kind dest rc changed=0 timer="${STRIH_HOUSEKEEPING_REBALANCE}.timer"
  local check="${STRIH_HOUSEKEEPING_REBALANCE}-check.timer"
  strih_housekeeping_sudoers_install "$owner" "$user" || return 1
  for kind in service timer obs check checktimer; do
    dest="$(strih_housekeeping_rebalance_path "$kind")"
    install -d -m 0755 "${dest%/*}" || { echo "housekeeping: cannot create ${dest%/*}" >&2; return 1; }
    rc=0; _strih_housekeeping_put "$dest" 0644 "$owner" housekeeping "strih_housekeeping_rebalance_${kind}_text" || rc=$?
    [ "$rc" != 1 ] || return 1
    [ "$rc" != 0 ] || changed=1
  done
  if [ "$changed" = 1 ] && ! systemctl daemon-reload; then
    echo "  WARN: daemon-reload failed -- run it, then systemctl enable ${timer}; verify item 16 FAILs it until then"
  elif ! systemctl is-enabled -q "$timer"; then
    if systemctl enable "$timer"; then
      echo "  housekeeping: ${timer} enabled -- the IRQs are re-balanced by their measured rate 5 min after each boot"
    else
      echo "  WARN: systemctl enable ${timer} failed -- enable it by hand; verify item 16 FAILs it until then"
    fi
  fi
  # the skew check runs from now on (a timer, read-only unless the map is skewed): enabled AND started
  if ! systemctl is-enabled -q "$check" || ! systemctl is-active -q "$check"; then
    if systemctl enable --now "$check"; then
      echo "  housekeeping: ${check} enabled + started -- the IRQ balance is checked every 5 min"
    else
      echo "  WARN: systemctl enable --now ${check} failed -- enable it by hand; verify item 16 FAILs it until then"
    fi
  fi
  return 0
}

# strih_housekeeping_rebalance_remove -> a `none` box: our two units go (header-checked; the timer disabled
# and stopped first, so no wants link dangles), then one daemon-reload.
strih_housekeeping_rebalance_remove() {
  local kind f gone=0 timer="${STRIH_HOUSEKEEPING_REBALANCE}.timer"
  f="$(strih_housekeeping_sudoers_path)"
  if [ -e "$f" ]; then
    if strih_housekeeping_ours "$f"; then rm -f "$f" && echo "  housekeeping: removed ${f}" || return 1
    else echo "  WARNING: ${f} is not ours (no camera-box header) -- left alone" >&2; fi
  fi
  for kind in checktimer check obs timer service; do
    f="$(strih_housekeeping_rebalance_path "$kind")"
    [ -e "$f" ] || continue
    if ! strih_housekeeping_ours "$f"; then echo "  WARNING: ${f} is not ours (no camera-box header) -- left alone" >&2; continue; fi
    if [ "$kind" = obs ] && ! systemctl stop "${f##*/}"; then
      echo "  WARN: systemctl stop ${f##*/} failed -- stop it by hand"
    fi
    if [ "$kind" = timer ] && ! systemctl disable --now "$timer"; then
      echo "  WARN: systemctl disable --now ${timer} failed -- disable it by hand"
    fi
    if [ "$kind" = checktimer ] && ! systemctl disable --now "${f##*/}"; then
      echo "  WARN: systemctl disable --now ${f##*/} failed -- disable it by hand"
    fi
    rm -f "$f" || return 1
    echo "  housekeeping: removed ${f}"
    gone=1
  done
  [ "$gone" = 0 ] || systemctl daemon-reload || echo "  WARN: daemon-reload failed after removing the re-balance units -- run it by hand"
  # a service that failed this boot would stay listed as `not-found failed` (review round 1)
  [ -e "$(strih_housekeeping_rebalance_path service)" ] || [ "$gone" = 0 ] \
    || systemctl reset-failed "${STRIH_HOUSEKEEPING_REBALANCE}.service" 2>/dev/null || true
  return 0
}

# strih_housekeeping_rebalance_check_row -> the `(hk-rebalance-check)` row: both check units as rendered, the
# timer enabled + active, and the check service's last run (not run yet = NOTE, a failed run = FAIL).
strih_housekeeping_rebalance_check_row() {
  local kind f show mono result status timer="${STRIH_HOUSEKEEPING_REBALANCE}-check.timer" svc="${STRIH_HOUSEKEEPING_REBALANCE}-check.service"
  for kind in check checktimer; do
    f="$(strih_housekeeping_rebalance_path "$kind")"
    if ! cmp -s "$f" <("strih_housekeeping_rebalance_${kind}_text"); then
      bad "(hk-rebalance-check) ${f} missing or drifted -- re-run setup-strih.sh step 11b"; return 0
    fi
  done
  if ! systemctl is-enabled -q "$timer" || ! systemctl is-active -q "$timer"; then
    bad "(hk-rebalance-check) ${timer} is not enabled + active -- systemctl enable --now ${timer} (or re-run setup-strih.sh step 11b)"; return 0
  fi
  show="$(systemctl show -p ExecMainStartTimestampMonotonic -p Result -p ExecMainStatus "$svc" 2>/dev/null || true)"
  mono="$(_strih_housekeeping_show_value "$show" ExecMainStartTimestampMonotonic)"
  result="$(_strih_housekeeping_show_value "$show" Result)"
  status="$(_strih_housekeeping_show_value "$show" ExecMainStatus)"
  if ! [[ "$mono" =~ ^[0123456789]+$ ]]; then
    bad "(hk-rebalance-check) cannot read ${svc}'s last run (ExecMainStartTimestampMonotonic '${mono}')"
  elif [ "$mono" = 0 ]; then
    note "(hk-rebalance-check) ${timer} active; the first check has not run yet this boot (10 min after boot, then every 5 min)"
  elif [ "$result" = success ] && [ "$status" = 0 ]; then
    ok "(hk-rebalance-check) ${timer} active; the last balance check: success (exit 0) -- journalctl -u ${svc} says whether it moved anything"
  else
    bad "(hk-rebalance-check) the last balance check failed: ${result:-unread} (exit ${status:-unread}) -- journalctl -b -u ${svc}"
  fi
  return 0
}

# strih_housekeeping_rebalance_row -> the `(hk-rebalance)` row: both units as rendered, the timer enabled,
# and the service's run this boot (systemd's state is per boot: a start monotonic of 0 = not run yet).
strih_housekeeping_rebalance_row() {
  local kind f show line state btime mtime mono="" result="" status="" timer="${STRIH_HOUSEKEEPING_REBALANCE}.timer"
  for kind in service timer; do
    f="$(strih_housekeeping_rebalance_path "$kind")"
    if ! cmp -s "$f" <("strih_housekeeping_rebalance_${kind}_text"); then
      bad "(hk-rebalance) ${f} missing or drifted -- re-run setup-strih.sh step 11b"; return 0
    fi
  done
  if ! systemctl is-enabled -q "$timer"; then
    bad "(hk-rebalance) ${timer} is not enabled -- systemctl enable ${timer} (or re-run setup-strih.sh step 11b)"; return 0
  fi
  show="$(systemctl show -p ExecMainStartTimestampMonotonic -p Result -p ExecMainStatus "${STRIH_HOUSEKEEPING_REBALANCE}.service" 2>/dev/null || true)"
  while IFS= read -r line; do
    case "$line" in
      ExecMainStartTimestampMonotonic=*) mono="${line#*=}" ;;
      Result=*) result="${line#*=}" ;;
      ExecMainStatus=*) status="${line#*=}" ;;
    esac
  done <<<"$show"
  case "$mono" in
    # two arms, no alternation: the verify subshell sweep reads a ` | ` before a grader as a pipe
    '') bad "(hk-rebalance) ${timer} enabled; the service's state is unreadable (ExecMainStartTimestampMonotonic '')" ;;
    *[!0123456789]*) bad "(hk-rebalance) ${timer} enabled; the service's state is unreadable (ExecMainStartTimestampMonotonic '${mono}')" ;;
    0) # not run this boot: the timer's own state says why (review round 1)
       show="$(systemctl show -p ActiveState -p SubState "$timer" 2>/dev/null || true)"
       state="$(printf '%s\n' "$show" | sed -n 's/^ActiveState=//p')/$(printf '%s\n' "$show" | sed -n 's/^SubState=//p')"
       case "$state" in
         active/waiting) note "(hk-rebalance) ${timer} enabled and waiting; the re-balance has not run yet this boot (it runs 5 min after boot)" ;;
         inactive/*)
           # an enabled timer starts with timers.target: inactive is only honest for one written after boot
           btime="$(sed -n 's/^btime //p' "${STRIH_HOUSEKEEPING_PROC:-/proc}/stat" 2>/dev/null || true)"
           mtime="$(stat -c %Y "$(strih_housekeeping_rebalance_path timer)" 2>/dev/null || true)"
           if [[ "$btime" =~ ^[0123456789]+$ ]] && [[ "$mtime" =~ ^[0123456789]+$ ]] && [ "$mtime" -lt "$btime" ]; then
             bad "(hk-rebalance) ${timer} is enabled but inactive, installed before this boot -- it should have started with timers.target (journalctl -b -u ${timer})"
           else
             note "(hk-rebalance) ${timer} enabled but not started this boot (installed after boot): the first re-balance runs 5 min after the next boot"
           fi ;;
         *) bad "(hk-rebalance) ${timer} is ${state} but the re-balance never ran this boot -- journalctl -b -u ${timer} -u ${STRIH_HOUSEKEEPING_REBALANCE}.service" ;;
       esac ;;
    *) if [ "$result" = success ] && [ "$status" = 0 ]; then
         ok "(hk-rebalance) ${timer} enabled; the re-balance ran this boot: success (exit 0)"
       else
         bad "(hk-rebalance) the re-balance ran this boot and failed: ${result:-unread} (exit ${status:-unread}) -- journalctl -b -u ${STRIH_HOUSEKEEPING_REBALANCE}.service"
       fi ;;
  esac
  return 0
}

# _strih_housekeeping_show_value TEXT KEY -> KEY's value in `systemctl show` TEXT (empty when absent).
_strih_housekeeping_show_value() { printf '%s\n' "$1" | sed -n "s/^$2=//p" | head -n 1; }

# strih_housekeeping_obs_rebalance_row USER -> the `(hk-obs-rebalance)` row: the OBS-start timer as rendered,
# sudo allowing USER the arm, and the re-balance service's last run vs the current strih-obs.service start
# (both CLOCK_MONOTONIC, systemd's own stamps): a run after it = PASS / FAIL by its result; none yet with the
# timer armed after that start = NOTE (it runs 180 s after it); none and not armed = FAIL; OBS down = NOTE.
strih_housekeeping_obs_rebalance_row() {
  local user="$1" f show state obs mono result status sstate tstate tsub tmono btime mtime svc="${STRIH_HOUSEKEEPING_REBALANCE}.service"
  f="$(strih_housekeeping_rebalance_path obs)"
  if ! cmp -s "$f" <(strih_housekeeping_rebalance_obs_text); then
    bad "(hk-obs-rebalance) ${f} missing or drifted -- re-run setup-strih.sh step 11b"; return 0
  fi
  # shellcheck disable=SC2086  # the arm command is split into its words on purpose (sudo -l matches argv)
  if ! { if [ "${STRIH_SESSION_APPS_EUID:-$(id -u)}" = 0 ]; then sudo -n -U "$user" -l $STRIH_HOUSEKEEPING_OBS_ARM; else sudo -n -l $STRIH_HOUSEKEEPING_OBS_ARM; fi; } >/dev/null 2>&1; then
    bad "(hk-obs-rebalance) sudo does not allow ${user} to arm the re-place (${STRIH_HOUSEKEEPING_OBS_ARM}) -- re-run setup-strih.sh step 11b"; return 0
  fi
  show="$(_strih_housekeeping_systemctl user "$user" show -p ActiveState -p ActiveEnterTimestampMonotonic strih-obs.service 2>/dev/null || true)"
  state="$(_strih_housekeeping_show_value "$show" ActiveState)"
  obs="$(_strih_housekeeping_show_value "$show" ActiveEnterTimestampMonotonic)"
  if [ "$state" != active ]; then
    note "(hk-obs-rebalance) strih-obs.service is not running (${state:-unread}): the re-place is graded after its next start"; return 0
  fi
  if ! [[ "$obs" =~ ^[0123456789]+$ ]] || [ "$obs" = 0 ]; then
    bad "(hk-obs-rebalance) cannot read strih-obs.service's start (ActiveEnterTimestampMonotonic '${obs}')"; return 0
  fi
  show="$(systemctl show -p ExecMainStartTimestampMonotonic -p Result -p ExecMainStatus -p ActiveState "$svc" 2>/dev/null || true)"
  mono="$(_strih_housekeeping_show_value "$show" ExecMainStartTimestampMonotonic)"
  result="$(_strih_housekeeping_show_value "$show" Result)"
  status="$(_strih_housekeeping_show_value "$show" ExecMainStatus)"
  sstate="$(_strih_housekeeping_show_value "$show" ActiveState)"
  if ! [[ "$mono" =~ ^[0123456789]+$ ]]; then
    bad "(hk-obs-rebalance) cannot read ${svc}'s last run (ExecMainStartTimestampMonotonic '${mono}')"; return 0
  fi
  if [ "$mono" != 0 ] && [ "$mono" -ge "$obs" ]; then
    # a run still in progress has the new start stamp and the previous run's result (review round 1)
    if [ "$sstate" = activating ]; then
      note "(hk-obs-rebalance) the IRQ placement is running now ($(( (mono - obs) / 1000000 )) s after the current OBS start)"
    elif [ "$result" = success ] && [ "$status" = 0 ]; then
      # any run after the start counts (the 5-min boot timer's too); its own journal says what it moved
      ok "(hk-obs-rebalance) the IRQ placement ran $(( (mono - obs) / 1000000 )) s after the current OBS start: success (exit 0)"
    else
      bad "(hk-obs-rebalance) the re-place after the current OBS start failed: ${result:-unread} (exit ${status:-unread}) -- journalctl -b -u ${svc}"
    fi
    return 0
  fi
  show="$(systemctl show -p ActiveState -p SubState -p ActiveEnterTimestampMonotonic "${f##*/}" 2>/dev/null || true)"
  tstate="$(_strih_housekeeping_show_value "$show" ActiveState)"
  tsub="$(_strih_housekeeping_show_value "$show" SubState)"
  tmono="$(_strih_housekeeping_show_value "$show" ActiveEnterTimestampMonotonic)"
  if [ "$tstate" = active ] && { [ "$tsub" = waiting ] || [ "$tsub" = running ]; } \
     && [[ "$tmono" =~ ^[0123456789]+$ ]] && [ "$tmono" -ge "$obs" ]; then
    note "(hk-obs-rebalance) armed at the current OBS start: the re-place runs 180 s after it (${f##*/} ${tstate}/${tsub})"
    return 0
  fi
  if [ "$tstate" = active ] && [ "$tsub" = elapsed ] && [[ "$tmono" =~ ^[0123456789]+$ ]] && [ "$tmono" -ge "$obs" ]; then
    bad "(hk-obs-rebalance) ${f##*/} fired after the current OBS start but ${svc} did not run -- journalctl -b -u ${f##*/} -u ${svc}"
    return 0
  fi
  # an OBS that was already running when setup installed the timer was never armed: its next start is
  # (review round 1; the wall time of the start = btime + its monotonic stamp, a box that never suspends)
  btime="$(sed -n 's/^btime //p' "${STRIH_HOUSEKEEPING_PROC:-/proc}/stat" 2>/dev/null || true)"
  mtime="$(stat -c %Y "$f" 2>/dev/null || true)"
  if [[ "$btime" =~ ^[0123456789]+$ ]] && [[ "$mtime" =~ ^[0123456789]+$ ]] && [ "$mtime" -gt $(( btime + obs / 1000000 )) ]; then
    note "(hk-obs-rebalance) ${f##*/} was installed after the current OBS start: the re-place is graded after the next one"
  else
    bad "(hk-obs-rebalance) strih-obs.service started at $(( obs / 1000000 )) s but the re-place was never armed (${f##*/} ${tstate:-unread}/${tsub:-unread}) -- the launcher's 'could not arm' WARN in /tmp/strih-obs-start.log"
  fi
  return 0
}

# strih_housekeeping_dropin_path SCOPE UNIT HOME -> the drop-in file of UNIT (system: /etc/systemd/system,
# user: HOME/.config/systemd/user).
strih_housekeeping_dropin_path() {
  case "$1" in
    system) printf '%s/etc/systemd/system/%s.d/50-camera-box-housekeeping.conf\n' "${STRIH_HOUSEKEEPING_ROOT:-}" "$2" ;;
    user) printf '%s/.config/systemd/user/%s.d/50-camera-box-housekeeping.conf\n' "$3" "$2" ;;
    *) return 1 ;;
  esac
}

strih_housekeeping_conf_text() { printf '%s\n' "${1:?cpus required}"; }

# strih_housekeeping_irq_cpus [CPUS] -> the CPUs the rig NIC IRQs are spread over: all of CPUS, canonical
# (default the box fact STRIH_HOUSEKEEPING_CPUS); strih_housekeeping_task_cpus [CPUS] -> its FIRST CPU (the
# housekeeping tasks + rig-background.slice). Both print `none` for `none`; rc 1 on an unreadable fact or a
# malformed list.
strih_housekeeping_irq_cpus() { _strih_housekeeping_split obs_box_cpulist_canon "$@"; }
strih_housekeeping_task_cpus() { _strih_housekeeping_split obs_box_cpulist_first "$@"; }
_strih_housekeeping_split() {
  local fn="$1" hk
  if [ "$#" -ge 2 ]; then hk="$2"; else hk="$(strih_lx_housekeeping_cpus)" || return 1; fi
  if [ "$hk" = none ]; then printf 'none\n'; else "$fn" "$hk"; fi
}

# strih_housekeeping_slice_exclude [CPUS] -> the CPUs rig-background.slice keeps out: the IRQ CPUs that are
# not also task CPUs (strih-snv 1). `none` for a `none` box and for a one-CPU set (the IRQs share that CPU
# with the tasks: nothing else to run on). rc 1 on an unreadable fact.
strih_housekeeping_slice_exclude() {
  local irq task c out=""
  irq="$(strih_housekeeping_irq_cpus "$@")" && task="$(strih_housekeeping_task_cpus "$@")" || return 1
  [ "$irq" != none ] || { printf 'none\n'; return 0; }
  task=" $(obs_box_cpulist_expand "$task") "
  for c in $(obs_box_cpulist_expand "$irq"); do
    case "$task" in *" $c "*) ;; *) out="${out}${out:+ }${c}" ;; esac
  done
  if [ -n "$out" ]; then obs_box_cpulist_compress "$out"; else printf 'none\n'; fi
}

# strih_housekeeping_dropin_text CPUS -> the [Service] drop-in placing a unit on CPUS at nice 10.
strih_housekeeping_dropin_text() {
  printf '%s\n' "$STRIH_HOUSEKEEPING_HEADER"
  printf '[Service]\nCPUAffinity=%s\nNice=%s\n' "${1:?cpus required}" "$STRIH_HOUSEKEEPING_NICE"
}

# --- issue 1569: RustDesk's hourly server restart, held (E2E 46799934329, 2.12.2026) ----------------------
# RustDesk 1.4.9's service kills and restarts its --server (and with it the --tray) every 3600 s. This is
# hard-coded in src/platform/linux.rs should_start_server ("a workaround for SpotUdp and x server get displays
# failure"); no option turns it off. Each restart stalls X, and the strih OBS graphics thread waits with it:
# at 05:26:53 one loop took 112 ms (88 ms off CPU in the display stage) and the program lagged 2 frames; the
# same at 01:26:46, and 50 ms at 06:26:53. should_start_server skips the restart while `ps aux` shows a line
# holding "<its exe> --cm" (an open connection manager). This second rustdesk.service drop-in keeps such a
# line: a sleep named "<exe> --cm-hold" in the unit's own cgroup, so it lives and dies with the unit (the
# unit's own ExecStop `pkill -f "rustdesk --"` ends it on a stop, as intended). RustDesk's code kills by
# pattern only `--cm-no-ui`, `--server` and `--tray`, and finds its own processes by their real exe, so the
# hold touches nothing else; a display change still restarts the server. verify (hk-rustdesk-hold) reads the
# running service's real exe and the hold line. The hold reads RustDesk 1.4.9's code: a pin bump
# (strih_rustdesk_version) must re-read get_cm() + should_start_server (a test pins the two together).
# The RESOLVED binary: get_cm() formats current_exe (/proc/self/exe), and /usr/bin/rustdesk is the .deb's
# symlink to /usr/share/rustdesk/rustdesk (strih-snv 2.12.2026); a hold named after the symlink is never seen.
STRIH_HOUSEKEEPING_RUSTDESK_HOLD="/usr/share/rustdesk/rustdesk --cm-hold"
strih_housekeeping_rustdesk_hold_path() {
  printf '%s/etc/systemd/system/rustdesk.service.d/51-camera-box-rustdesk-hold.conf\n' "${STRIH_HOUSEKEEPING_ROOT:-}"
}
strih_housekeeping_rustdesk_hold_text() {
  printf '%s\n' "$STRIH_HOUSEKEEPING_HEADER"
  printf '%s\n' "# issue 1569: hold RustDesk's hourly --server restart (it stalls X and the strih OBS program)"
  # PIDFile= reset: the .deb unit names /run/rustdesk.pid on a Type=simple service and RustDesk never writes
  # it; with an ExecStartPost systemd waits in start-post for that file until the start timeout and kills
  # the unit (strih-snv 2.12.2026 06:42-06:44). The single quotes are systemd's, around the bash -c text;
  # '-': a failed hold never fails the unit start.
  # CPUQuota (issue 1680): the unit is tied to the one task CPU. A session filled it, two watches there stood
  # in the kernel with a lock, and the program made no picture for 185 s (strih-snv 25.12.2026).
  printf '%s\n' "# issue 1680: a session leaves the rest of the task CPU to the others"
  printf '[Service]\nCPUQuota=60%%\nPIDFile=\nExecStartPost=-/bin/bash -c '\''exec -a "%s" /bin/sleep infinity & disown'\''\n' \
    "$STRIH_HOUSEKEEPING_RUSTDESK_HOLD"
}

# strih_housekeeping_rustdesk_hold_row -> the (hk-rustdesk-hold) row: the drop-in as rendered, and a running
# process line holding "<the running service's exe> --cm" (what RustDesk's get_cm() looks for).
strih_housekeeping_rustdesk_hold_row() {
  local dest pid exe c a0 hit="" line="" proc="${STRIH_HOUSEKEEPING_PROC:-/proc}"
  dest="$(strih_housekeeping_rustdesk_hold_path)"
  if ! [ -f "$dest" ]; then
    bad "(hk-rustdesk-hold) ${dest} missing -- re-run setup-strih.sh step 11b (RustDesk restarts its server every hour and stalls the OBS program, issue 1569)"
    return 0
  fi
  if ! cmp -s "$dest" <(strih_housekeeping_rustdesk_hold_text); then
    bad "(hk-rustdesk-hold) ${dest} drifted from the rendered text -- re-run setup-strih.sh step 11b"
    return 0
  fi
  pid="$(systemctl show -p MainPID --value rustdesk.service 2>/dev/null || true)"
  case "$pid" in
    ''|0|*[!0123456789]*) note "(hk-rustdesk-hold) rustdesk.service is not running -- the hold is graded once it runs"; return 0 ;;
  esac
  # a root service's exe link needs root; verify also runs as the operator (read, else a non-interactive sudo)
  exe="$(readlink "${proc}/${pid}/exe" 2>/dev/null || sudo -n readlink "${proc}/${pid}/exe" 2>/dev/null || true)"
  if [ -z "$exe" ]; then
    bad "(hk-rustdesk-hold) cannot read the exe of rustdesk.service (pid ${pid}): a root process's link needs root -- run verify as root or with a non-interactive sudo; the hold is not graded"
    return 0
  fi
  # argv[0] only (bash builtins, no fork per pid): a reader that greps every cmdline for the string carries
  # it as an ARGUMENT and would count itself; `exec -a` puts it in argv[0], where RustDesk's ps line starts.
  for c in "$proc"/[0123456789]*/cmdline; do
    a0=""
    { IFS= read -r -d '' a0 < "$c"; } 2>/dev/null || true   # a pid that exited meanwhile reads empty
    case "$a0" in "${exe} --cm"*) hit="${c%/cmdline}"; line="$a0"; break ;; esac
  done
  if [ -n "$hit" ]; then
    ok "(hk-rustdesk-hold) RustDesk's hourly server restart is held: pid ${hit##*/} runs as '${line}'"
  else
    bad "(hk-rustdesk-hold) no process shows '${exe} --cm': RustDesk restarts its server every hour and stalls the OBS program (issue 1569) -- systemctl restart rustdesk.service"
  fi
}

# strih_housekeeping_ours FILE -> rc 0 when FILE carries our header on its first line (its second after a
# shebang).
strih_housekeeping_ours() {
  local l1 l2
  { IFS= read -r l1 || true; IFS= read -r l2 || true; } < "$1" 2>/dev/null || return 1
  [ "$l1" = "$STRIH_HOUSEKEEPING_HEADER" ] || { [ "$l1" = '#!/bin/sh' ] && [ "$l2" = "$STRIH_HOUSEKEEPING_HEADER" ]; }
}

# strih_housekeeping_count CPUS -> how many CPUs a cpulist names (rc 1 on a malformed list).
strih_housekeeping_count() {
  local e
  e="$(obs_box_cpulist_expand "${1-}")" || return 1
  set -- $e
  printf '%s\n' "$#"
}

# strih_housekeeping_same_cpus A B -> rc 0 when two cpulists name the same CPUs ("0-1" == "0,1").
strih_housekeeping_same_cpus() {
  local a b
  a="$(obs_box_cpulist_expand "${1-}")" || return 1
  b="$(obs_box_cpulist_expand "${2-}")" || return 1
  [ "$a" = "$b" ]
}

# _strih_housekeeping_systemctl SCOPE USER ARGS... -> systemctl (system) or the operator's --user one.
_strih_housekeeping_systemctl() {
  local scope="$1" user="$2"
  shift 2
  if [ "$scope" = user ]; then
    strih_session_apps_user_systemctl "$user" "$@"
  else
    systemctl "$@"
  fi
}

# _strih_housekeeping_put DEST MODE OWNER LABEL CMD... -> obs_box_write_if_changed_rendered, its log line
# printed; rc 0 written, 3 unchanged, 1 failure.
_strih_housekeeping_put() {
  local out
  out="$(obs_box_write_if_changed_rendered "$@")" || { printf '%s\n' "$out"; return 1; }
  printf '%s\n' "$out"
  case "$out" in *" written") return 0 ;; *) return 3 ;; esac
}

# strih_housekeeping_install USER HOME -> setup-strih step 11b's housekeeping half. rc 1 named on a failure
# (a unit restart that fails is a WARN: the unit keeps running on its old placement, verify FAILs it).
strih_housekeeping_install() {
  local user="${1:?user required}" home="${2:?home required}" hk irq task owner rc hrc entry scope unit dest live proc drv
  owner="${STRIH_HOUSEKEEPING_OWNER:-root:root}"
  hk="$(strih_lx_housekeeping_cpus)" || { echo "housekeeping: the box fact STRIH_HOUSEKEEPING_CPUS cannot be read" >&2; return 1; }
  if [ "$hk" = none ]; then
    strih_housekeeping_remove "$user" "$home"
    return
  fi
  irq="$(strih_housekeeping_irq_cpus "$hk")" && task="$(strih_housekeeping_task_cpus "$hk")" \
    || { echo "housekeeping: STRIH_HOUSEKEEPING_CPUS '${hk}' is not a cpulist" >&2; return 1; }
  echo "  housekeeping CPUs ${hk} (STRIH_HOUSEKEEPING_CPUS): the rig NIC IRQs + RSS spread over ${irq} by load (the oneshot below); rustdesk, the display watch, the OBS launcher, rig-background.slice on ${task}"
  dest="$(strih_housekeeping_conf_path)"
  install -d -m 0755 "${dest%/*}" || { echo "housekeeping: cannot create ${dest%/*}" >&2; return 1; }
  rc=0; _strih_housekeeping_put "$dest" 0644 "$owner" housekeeping strih_housekeeping_conf_text "$task" || rc=$?
  [ "$rc" != 1 ] || return 1
  [ "$rc" != 0 ] || echo "  housekeeping: the OBS launcher's shutdown watch moves at the next OBS start (systemctl --user restart strih-obs.service)"

  # issue 1425 (23.11.2026): no budget change -- kernel 7.0 at HZ 1000 refuses netdev_budget_usecs < 2000
  dest="$(strih_housekeeping_sysctl_path)"
  if [ -e "$dest" ] && strih_housekeeping_ours "$dest"; then
    rm -f "$dest" || { echo "housekeeping: cannot remove ${dest}" >&2; return 1; }
    echo "  housekeeping: removed ${dest} (the kernel refuses a netdev_budget_usecs below 2000)"
  fi
  drv="$(strih_lx_nic_driver)" || { echo "housekeeping: the box fact STRIH_NIC_DRIVER cannot be read" >&2; return 1; }
  dest="$(strih_housekeeping_udev_path)"
  install -d -m 0755 "${dest%/*}" || { echo "housekeeping: cannot create ${dest%/*}" >&2; return 1; }
  rc=0; _strih_housekeeping_put "$dest" 0644 "$owner" housekeeping strih_housekeeping_udev_text "$drv" "$(strih_housekeeping_count "$irq")" || rc=$?
  [ "$rc" != 1 ] || return 1
  [ "$rc" != 0 ] || udevadm control --reload-rules \
    || echo "  WARN: udevadm control --reload-rules failed -- the RSS rule applies at the next boot"
  dest="$(strih_housekeeping_hook_path)"
  install -d -m 0755 "${dest%/*}" || { echo "housekeeping: cannot create ${dest%/*}" >&2; return 1; }
  rc=0; _strih_housekeeping_put "$dest" 0755 "$owner" housekeeping strih_housekeeping_hook_text "$drv" || rc=$?
  [ "$rc" != 1 ] || return 1
  strih_housekeeping_rebalance_install "$owner" "$user" || return 1

  for entry in "${STRIH_HOUSEKEEPING_UNITS[@]}"; do
    scope="${entry%%:*}"; unit="${entry#*:}"
    dest="$(strih_housekeeping_dropin_path "$scope" "$unit" "$home")"
    if [ "$scope" = user ]; then
      strih_user_home_dir "$home" "$user" "${dest%/*}" || { echo "housekeeping: cannot create ${dest%/*}" >&2; return 1; }
      rc=0; _strih_housekeeping_put "$dest" 0644 "${user}:$(id -gn "$user" 2>/dev/null || printf '%s' "$user")" housekeeping strih_housekeeping_dropin_text "$task" || rc=$?
    else
      install -d -m 0755 "${dest%/*}" || { echo "housekeeping: cannot create ${dest%/*}" >&2; return 1; }
      rc=0; _strih_housekeeping_put "$dest" 0644 "$owner" housekeeping strih_housekeeping_dropin_text "$task" || rc=$?
    fi
    [ "$rc" != 1 ] || return 1
    if [ "$unit" = rustdesk.service ]; then
      # issue 1569: the hold rides the same reload + restart as the CPU drop-in (the restart starts it)
      hrc=0; _strih_housekeeping_put "$(strih_housekeeping_rustdesk_hold_path)" 0644 "$owner" housekeeping strih_housekeeping_rustdesk_hold_text || hrc=$?
      [ "$hrc" != 1 ] || return 1
      if [ "$hrc" = 0 ]; then
        rc=0
        echo "  housekeeping: issue 1569: RustDesk's hourly server restart held (it stalls X and the OBS program)"
      fi
    fi
    [ "$rc" = 0 ] || continue
    # a unit that is not running (or not installed yet: rustdesk is step 16b, the display watch 16d) is
    # never started; it takes the drop-in when it starts.
    if ! _strih_housekeeping_systemctl "$scope" "$user" daemon-reload; then
      echo "  WARN: ${unit}: daemon-reload failed -- run it by hand, then restart ${unit}; verify item 16 FAILs it until then"
    elif ! _strih_housekeeping_systemctl "$scope" "$user" is-active -q "$unit"; then
      echo "  housekeeping: ${unit} drop-in written; ${unit} is not running -- it starts on CPUs ${task} at nice ${STRIH_HOUSEKEEPING_NICE}"
    elif _strih_housekeeping_systemctl "$scope" "$user" restart "$unit"; then
      echo "  housekeeping: ${unit} drop-in changed -- restarted onto CPUs ${task} at nice ${STRIH_HOUSEKEEPING_NICE}"
    else
      echo "  WARN: ${unit}: the restart failed -- restart it by hand ($([ "$scope" = user ] && printf 'systemctl --user' || printf 'systemctl') restart ${unit}); verify item 16 FAILs it until then"
    fi
  done
  strih_app_cpus_install || { echo "housekeeping: the CPUs for programs are not set (issue 1553)" >&2; return 1; }
  # issue 1569: the task-CPU pins (affinity only, moved in place, never restarted).
  strih_housekeeping_pin_install "$owner" "$task"
}

# strih_housekeeping_remove USER HOME -> a box with STRIH_HOUSEKEEPING_CPUS=none: our files go (header-
# checked; the conf file is a bare list, always ours by its name), units are reloaded only when a drop-in
# went. The live netdev_budget_usecs is left as it runs (the kernel default comes back at the next boot).
strih_housekeeping_remove() {
  local user="$1" home="$2" f h hgone entry scope unit
  f="$(strih_housekeeping_conf_path)"
  [ ! -e "$f" ] || { rm -f "$f" && echo "  housekeeping: removed ${f} (STRIH_HOUSEKEEPING_CPUS=none)"; } || return 1
  for f in "$(strih_housekeeping_sysctl_path)" "$(strih_housekeeping_udev_path)" "$(strih_housekeeping_hook_path)"; do
    [ -e "$f" ] || continue
    if strih_housekeeping_ours "$f"; then rm -f "$f" && echo "  housekeeping: removed ${f}" || return 1
    else echo "  WARNING: ${f} is not ours (no camera-box header) -- left alone" >&2; fi
  done
  strih_housekeeping_rebalance_remove || return 1
  for entry in "${STRIH_HOUSEKEEPING_UNITS[@]}"; do
    scope="${entry%%:*}"; unit="${entry#*:}"
    f="$(strih_housekeeping_dropin_path "$scope" "$unit" "$home")"
    hgone=0
    if [ "$unit" = rustdesk.service ]; then   # issue 1569: the hold goes with the CPU drop-in's reload
      h="$(strih_housekeeping_rustdesk_hold_path)"
      if [ -e "$h" ] && ! strih_housekeeping_ours "$h"; then echo "  WARNING: ${h} is not ours (no camera-box header) -- left alone" >&2
      elif [ -e "$h" ]; then
        rm -f "$h" || return 1
        hgone=1
        echo "  housekeeping: removed ${h} (the running hold lasts until rustdesk.service next restarts)"
      fi
    fi
    # a CPU drop-in that is absent / a symlink / foreign is left alone, but a removed hold still needs its reload
    if ! [ -e "$f" ] || [ -L "${f%/*}" ] || [ -L "$f" ] || ! strih_housekeeping_ours "$f"; then
      if [ -e "$f" ] && { [ -L "${f%/*}" ] || [ -L "$f" ]; }; then echo "  WARNING: ${f} (or its directory) is a symlink -- left alone" >&2
      elif [ -e "$f" ]; then echo "  WARNING: ${f} is not ours (no camera-box header) -- left alone" >&2; fi
      [ "$hgone" = 0 ] || _strih_housekeeping_systemctl "$scope" "$user" daemon-reload \
        || echo "  WARN: ${unit}: daemon-reload failed after removing the hold -- run it by hand"
      continue
    fi
    rm -f "$f" || return 1
    echo "  housekeeping: removed ${f}"
    _strih_housekeeping_systemctl "$scope" "$user" daemon-reload \
      || echo "  WARN: ${unit}: daemon-reload failed after removing its drop-in -- run it by hand"
  done
  strih_housekeeping_pin_remove
}

# strih_housekeeping_proc_placement PID -> `<Cpus_allowed_list> <nice>` of a running process (rc 1 when
# unreadable). The nice value is /proc/<pid>/stat field 19, read after the last ')' (comm may hold spaces).
strih_housekeeping_proc_placement() {
  local pid="${1-}" proc="${STRIH_HOUSEKEEPING_PROC:-/proc}" cpus stat
  local -a f=()
  case "$pid" in ''|0|*[!0123456789]*) return 1 ;; esac
  cpus="$(awk '/^Cpus_allowed_list:/ { print $2; exit }' "${proc}/${pid}/status" 2>/dev/null || true)"
  stat="$(cat "${proc}/${pid}/stat" 2>/dev/null || true)"
  [ -n "$cpus" ] && [ -n "$stat" ] || return 1
  read -ra f <<<"${stat##*) }"
  [ "${#f[@]}" -ge 17 ] || return 1
  printf '%s %s\n' "$cpus" "${f[16]}"
}

# _strih_housekeeping_unit_row SCOPE UNIT USER HK HOME LABEL REQUIRED -> one `(hk-unit)` row: the drop-in
# as rendered (skipped for the launcher and the sampler, which have none) and the RUNNING main process on HK
# at nice 10.
# REQUIRED=1: a unit that is not running FAILs; 0: a NOTE; oneshot: down between its passes, its drop-in is the proof.
_strih_housekeeping_unit_row() {
  local scope="$1" unit="$2" user="$3" hk="$4" home="$5" label="$6" required="$7" dest pid pl cpus nice
  if [ "$label" != launcher ] && [ "$label" != sampler ]; then
    dest="$(strih_housekeeping_dropin_path "$scope" "$unit" "$home")"
    if ! [ -f "$dest" ] || ! cmp -s "$dest" <(strih_housekeeping_dropin_text "$hk"); then
      bad "(hk-unit) ${unit}: ${dest} missing or drifted -- re-run setup-strih.sh step 11b"
      return 0
    fi
  fi
  pid="$(_strih_housekeeping_systemctl "$scope" "$user" show -p MainPID --value "$unit" 2>/dev/null || true)"
  if ! pl="$(strih_housekeeping_proc_placement "$pid")"; then
    if [ "$required" = 1 ]; then bad "(hk-unit) ${unit}: no running main process to read (MainPID '${pid}')"
    elif [ "$required" = oneshot ]; then ok "(hk-unit) ${label}: its drop-in puts every pass on CPUs ${hk} at nice ${STRIH_HOUSEKEEPING_NICE}"
    else note "(hk-unit) ${label}: ${unit} is not running -- its placement is graded once it runs"; fi
    return 0
  fi
  cpus="${pl% *}"; nice="${pl#* }"
  if strih_housekeeping_same_cpus "$cpus" "$hk" && [ "$nice" = "$STRIH_HOUSEKEEPING_NICE" ]; then
    ok "(hk-unit) ${label}: pid ${pid} runs on CPUs ${cpus} at nice ${nice}"
  else
    bad "(hk-unit) ${label}: pid ${pid} runs on CPUs ${cpus} at nice ${nice}, want ${hk} at nice ${STRIH_HOUSEKEEPING_NICE} -- restart it ($([ "$scope" = user ] && printf 'systemctl --user' || printf 'systemctl') restart ${unit})"
  fi
}

# --- issue 1569: the task-CPU pins of the strih-cpu-map (live on strih-snv since 1.12.2026 07:38) ---------
# System units placed on the task CPU (the hub: on its own fact, strih_housekeeping_pin_cpus) by CPUAffinity= ALONE: no Nice (logind and dbus serve the operator
# session, the hub carries the intercom audio; nice was never measured for them) and NEVER restarted (a dbus
# or logind restart ends the operator session, a hub restart drops the intercom). A changed drop-in moves the
# running unit in place: every pid of its cgroup, every thread (`taskset -a -cp`). A stopped unit takes the
# drop-in when it starts; a unit that is not installed (nvidia-powerd on a box without NVIDIA) leaves an
# inert drop-in. Evidence: the hub floating over the IRQ-only CPUs had late packets every hour (dstack#526), on
# CPU 0 alone its pump lost blocks every day (intercom's issue 92); nvidia-powerd / logind / dbus off the OBS CPUs took OBS idle 31.6 -> ~35 %.
# Issue 1602: mediabox-status.service (the media-box machine service, a status read every few seconds) on
# the task CPU too; setup-strih step 16n installs it after this drop-in, so its first start is already pinned.
STRIH_HOUSEKEEPING_PIN_UNITS=(intercom-hub.service nvidia-powerd.service systemd-logind.service dbus.service
  mediabox-status.service)

# strih_housekeeping_pin_units -> the pin units THIS box runs, one per line: the intercom hub only where the
# role runs one (obs_box_step_applies 13; the stream role runs none, issue 1439, and step 13 moves any
# intercom-hub.service.d aside, so a pin written there would be gone again at verify). A role that cannot be
# read keeps every unit. The removal of a `none` box still walks the whole list (header-checked).
strih_housekeeping_pin_units() {
  local unit
  for unit in "${STRIH_HOUSEKEEPING_PIN_UNITS[@]}"; do
    if [ "$unit" = intercom-hub.service ] && declare -F obs_box_step_applies >/dev/null \
       && ! obs_box_step_applies 13 >/dev/null; then
      continue
    fi
    printf '%s\n' "$unit"
  done
}

# strih_housekeeping_pin_cpus UNIT TASK_CPUS -> the CPUs UNIT is pinned to: TASK_CPUS, except the intercom hub,
# which takes the box fact STRIH_INTERCOM_HUB_CPUS (intercom's issue 92: alone on strih-snv's task CPU its Dante
# pump waited 19.7 % of the time and dropped blocks). rc 1 + a named line on an unreadable fact or a CPU outside
# STRIH_HOUSEKEEPING_CPUS (the hub never runs on an OBS CPU).
strih_housekeeping_pin_cpus() {
  local cpus="$2" hk c own
  if [ "$1" = intercom-hub.service ]; then
    cpus="$(strih_box_fact STRIH_INTERCOM_HUB_CPUS)" && hk="$(strih_lx_housekeeping_cpus)" || return 1
    if [ "$cpus" = task ]; then cpus="$2"; fi
    hk=" $(obs_box_cpulist_expand "$hk") " && own="$(obs_box_cpulist_expand "$cpus")" || return 1
    for c in $own; do
      case "$hk" in *" $c "*) ;; *)
        echo "housekeeping: STRIH_INTERCOM_HUB_CPUS ${cpus} is not inside STRIH_HOUSEKEEPING_CPUS" >&2; return 1 ;;
      esac
    done
  fi
  printf '%s\n' "$cpus"
}
# The hand drop-in of 1.12.2026 that the hub's pin replaces: setup removes it when its first line starts so.
STRIH_HOUSEKEEPING_PIN_LEGACY="intercom-hub.service.d/60-camera-box-cpu.conf"
STRIH_HOUSEKEEPING_PIN_LEGACY_HEAD="# camera-box issue 1569 (1.12.2026): the hub on the housekeeping task CPU"

strih_housekeeping_pin_legacy_path() { printf '%s/etc/systemd/system/%s\n' "${STRIH_HOUSEKEEPING_ROOT:-}" "$STRIH_HOUSEKEEPING_PIN_LEGACY"; }

# strih_housekeeping_pin_legacy_ours FILE -> rc 0 when FILE is the 1.12.2026 hand drop-in (its first line).
strih_housekeeping_pin_legacy_ours() {
  local l1=""
  [ -f "$1" ] && [ ! -L "$1" ] || return 1
  IFS= read -r l1 < "$1" || [ -n "$l1" ] || return 1
  case "$l1" in "$STRIH_HOUSEKEEPING_PIN_LEGACY_HEAD"*) return 0 ;; *) return 1 ;; esac
}

# strih_housekeeping_pin_dropin_text CPUS -> the [Service] drop-in placing a unit on CPUS (no Nice).
strih_housekeeping_pin_dropin_text() {
  printf '%s\n' "$STRIH_HOUSEKEEPING_HEADER"
  printf '[Service]\nCPUAffinity=%s\n' "${1:?cpus required}"
}

# strih_housekeeping_pin_move UNIT CPUS -> every pid of UNIT's cgroup (seam STRIH_HOUSEKEEPING_CGROUP, default
# /sys/fs/cgroup), every thread, onto CPUS. One line; rc 0 always: a failed move is a WARN (verify `(hk-pin)`
# FAILs it until the unit's next start). A pid gone between the read and the move is no failure.
strih_housekeeping_pin_move() {
  local unit="$1" cpus="$2" cg procs pid moved=0 failed=""
  cg="$(systemctl show -p ControlGroup --value "$unit" 2>/dev/null || true)"
  procs="${STRIH_HOUSEKEEPING_CGROUP:-/sys/fs/cgroup}${cg}/cgroup.procs"
  if [ -z "$cg" ] || ! [ -r "$procs" ]; then
    echo "  housekeeping: ${unit} drop-in written; ${unit} is not running -- it starts on CPU ${cpus}"
    return 0
  fi
  while IFS= read -r pid || [ -n "$pid" ]; do
    case "$pid" in ''|*[!0123456789]*) continue ;; esac
    if taskset -a -cp "$cpus" "$pid" >/dev/null 2>&1; then moved=$((moved + 1))
    elif [ -d "${STRIH_HOUSEKEEPING_PROC:-/proc}/${pid}" ]; then failed="${failed} ${pid}"; fi
  done < "$procs"
  if [ -n "$failed" ]; then
    echo "  WARN: ${unit}: taskset -a -cp ${cpus} failed for pid(s)${failed} -- they keep their CPUs until the unit's next start; verify item 16 FAILs it"
  else
    echo "  housekeeping: ${unit} drop-in changed -- ${moved} running process(es) moved onto CPU ${cpus} in place (never restarted)"
  fi
  return 0
}

# strih_housekeeping_pin_install OWNER TASK_CPUS -> the pin drop-ins + the removal of the 1.12.2026 hand drop-in;
# ONE daemon-reload when anything changed, then each changed unit moved in place. rc 1 on a failed write.
strih_housekeeping_pin_install() {
  local owner="$1" task="$2" cpus unit dest rc changed="" legacy reload=0
  for unit in $(strih_housekeeping_pin_units); do
    cpus="$(strih_housekeeping_pin_cpus "$unit" "$task")" || { echo "housekeeping: the CPUs of ${unit} cannot be read" >&2; return 1; }
    dest="$(strih_housekeeping_dropin_path system "$unit")"
    install -d -m 0755 "${dest%/*}" || { echo "housekeeping: cannot create ${dest%/*}" >&2; return 1; }
    rc=0; _strih_housekeeping_put "$dest" 0644 "$owner" housekeeping strih_housekeeping_pin_dropin_text "$cpus" || rc=$?
    [ "$rc" != 1 ] || return 1
    [ "$rc" != 0 ] || changed="${changed} ${unit}"
  done
  legacy="$(strih_housekeeping_pin_legacy_path)"
  if strih_housekeeping_pin_legacy_ours "$legacy"; then
    rm -f "$legacy" || { echo "housekeeping: cannot remove ${legacy}" >&2; return 1; }
    echo "  housekeeping: removed the 1.12.2026 hand drop-in ${legacy} (the hub's pin is ours now)"
    reload=1
  fi
  [ -n "$changed" ] || [ "$reload" = 1 ] || return 0
  if ! systemctl daemon-reload; then
    echo "  WARN: daemon-reload failed after the pin drop-ins -- run it by hand; the units take their CPUs at their next start"
    return 0
  fi
  for unit in $changed; do strih_housekeeping_pin_move "$unit" "$(strih_housekeeping_pin_cpus "$unit" "$task")"; done
  return 0
}

# strih_housekeeping_pin_remove -> a `none` box: our pin drop-ins go (header-checked), ONE daemon-reload when
# one went. The running units keep their CPUs until their next start (never restarted).
strih_housekeeping_pin_remove() {
  local unit f gone=0
  for unit in "${STRIH_HOUSEKEEPING_PIN_UNITS[@]}"; do
    f="$(strih_housekeeping_dropin_path system "$unit")"
    [ -e "$f" ] || continue
    if [ -L "${f%/*}" ] || [ -L "$f" ]; then echo "  WARNING: ${f} (or its directory) is a symlink -- left alone" >&2; continue; fi
    if ! strih_housekeeping_ours "$f"; then echo "  WARNING: ${f} is not ours (no camera-box header) -- left alone" >&2; continue; fi
    rm -f "$f" || return 1
    echo "  housekeeping: removed ${f} (${unit} keeps its CPUs until its next start)"
    gone=1
  done
  [ "$gone" = 0 ] || systemctl daemon-reload || echo "  WARN: daemon-reload failed after removing the pin drop-ins -- run it by hand"
  return 0
}

# strih_housekeeping_pin_rows TASK_CPUS -> one `(hk-pin)` row per pinned unit: the drop-in as rendered (missing or
# drifted FAILs), then the RUNNING main process on CPUS (any nice); a unit that does not run is a NOTE. The
# 1.12.2026 hand drop-in still present FAILs (setup removes it).
strih_housekeeping_pin_rows() {
  local task="$1" cpus unit dest pid pl legacy
  for unit in $(strih_housekeeping_pin_units); do
    cpus="$(strih_housekeeping_pin_cpus "$unit" "$task")" || { bad "(hk-pin) ${unit}: its CPUs cannot be read from the box facts"; continue; }
    dest="$(strih_housekeeping_dropin_path system "$unit")"
    if ! [ -f "$dest" ] || ! cmp -s "$dest" <(strih_housekeeping_pin_dropin_text "$cpus"); then
      bad "(hk-pin) ${unit}: ${dest} missing or drifted -- re-run setup-strih.sh step 11b"
      continue
    fi
    pid="$(systemctl show -p MainPID --value "$unit" 2>/dev/null || true)"
    if ! pl="$(strih_housekeeping_proc_placement "$pid")"; then
      note "(hk-pin) ${unit}: not running (MainPID '${pid}') -- it starts on CPU ${cpus}"
    elif strih_housekeeping_same_cpus "${pl% *}" "$cpus"; then
      ok "(hk-pin) ${unit}: pid ${pid} runs on CPUs ${pl% *}"
    else
      bad "(hk-pin) ${unit}: pid ${pid} runs on CPUs ${pl% *}, want ${cpus} -- re-run setup-strih.sh step 11b (moves it in place)"
    fi
  done
  legacy="$(strih_housekeeping_pin_legacy_path)"
  if strih_housekeeping_pin_legacy_ours "$legacy"; then
    bad "(hk-pin) ${legacy}: the 1.12.2026 hand drop-in is still there -- re-run setup-strih.sh step 11b"
  fi
  return 0
}

# strih_housekeeping_slice_row EXCLUDE -> one `(hk-slice)` row: the AllowedCPUs systemd holds for
# rig-background.slice (`systemctl show`, space separated ranges) name no EXCLUDE CPU (the IRQ-only CPUs,
# strih_housekeeping_slice_exclude); unread or empty FAILs. EXCLUDE `none` (a one-CPU set) passes.
strih_housekeeping_slice_row() {
  local irq="${1:-none}" slice allowed exp c
  slice="$(obs_box_background_slice_name)"
  allowed="$(systemctl show -p AllowedCPUs --value "$slice" 2>/dev/null | head -n 1 | tr -s ' ' ',' || true)"
  allowed="${allowed%,}"; allowed="${allowed#,}"
  if ! exp="$(obs_box_cpulist_expand "$allowed")"; then
    bad "(hk-slice) ${slice}: AllowedCPUs unread or empty ('${allowed}') -- re-run setup-strih.sh step 11"
    return 0
  fi
  if [ "$irq" = none ]; then
    ok "(hk-slice) ${slice}: AllowedCPUs ${allowed} (one housekeeping CPU: the rig NIC IRQs share it)"
    return 0
  fi
  for c in $(obs_box_cpulist_expand "$irq" 2>/dev/null || true); do
    case " $exp " in *" $c "*) bad "(hk-slice) ${slice}: AllowedCPUs ${allowed} holds the IRQ-only CPU ${c} -- re-run setup-strih.sh step 11"; return 0 ;; esac
  done
  ok "(hk-slice) ${slice}: AllowedCPUs ${allowed}, off the IRQ-only CPUs ${irq}"
}

# strih_housekeeping_softnet_squeeze FILE CPUS -> `cpu<n>:<time_squeeze>` per CPU of CPUS (space separated)
# from /proc/net/softnet_stat: one row per online CPU, column 3 = time_squeeze (hex), column 13 = the CPU id
# when the kernel prints it (else the row index). rc 1 when the file is unreadable or a CPU has no row.
strih_housekeeping_softnet_squeeze() {
  local file="$1" cpus="$2" line c i=0 id out="" hex='^[0123456789abcdefABCDEF]+$'
  local -a f=()
  local -A sq=()
  [ -r "$file" ] || return 1
  while IFS= read -r line; do
    read -ra f <<<"$line"
    [ "${#f[@]}" -ge 3 ] && [[ ${f[2]} =~ $hex ]] || return 1
    id="$i"
    if [ "${#f[@]}" -ge 13 ]; then [[ ${f[12]} =~ $hex ]] || return 1; id="$((16#${f[12]}))"; fi
    sq[$id]="$((16#${f[2]}))"
    i=$((i + 1))
  done < "$file"
  for c in $(obs_box_cpulist_expand "$cpus" 2>/dev/null || true); do
    [ -n "${sq[$c]+x}" ] || return 1
    out="${out}${out:+ }cpu${c}:${sq[$c]}"
  done
  [ -n "$out" ] || return 1
  printf '%s\n' "$out"
}

# strih_housekeeping_dma_drops NIC -> the NIC's `InDroppedDma` counter from `ethtool -S` (atlantic: the NIC's
# RX ring overflowed, design 7119179275); rc 1 when the driver does not expose it.
strih_housekeeping_dma_drops() {
  local v
  v="$("${ETHTOOL:-ethtool}" -S "$1" 2>/dev/null | awk '$1 == "InDroppedDma:" { print $2; exit }' || true)"
  case "$v" in '' | *[!0123456789]*) return 1 ;; esac
  printf '%s\n' "$v"
}

# strih_housekeeping_rx_missed SYS NIC -> `<counter name>|<value>`: the driver's own `rx_missed` of `ethtool -S` when it
# has one (r8152 never fills the sysfs counter: 384 against 0 on stream-pp, issue 1553), else sysfs rx_missed_errors.
strih_housekeeping_rx_missed() {
  local v
  v="$("${ETHTOOL:-ethtool}" -S "$2" 2>/dev/null | awk '$1 == "rx_missed:" { print $2; exit }' || true)"
  case "$v" in
    '' | *[!0123456789]*) printf 'rx_missed_errors|%s\n' "$(cat "$1/class/net/$2/statistics/rx_missed_errors" 2>/dev/null || true)" ;;
    *) printf 'rx_missed (ethtool -S)|%s\n' "$v" ;;
  esac
}

# strih_housekeeping_rx_note SYS NIC CPUS -> two rows over ONE sample of STRIH_HOUSEKEEPING_SAMPLE_S
# (default 2 s): `(hk-rx)` = the NIC's missed (strih_housekeeping_rx_missed) + rx_dropped increase; `(hk-softnet)` = the
# time_squeeze increase of each housekeeping CPU (the RX softirq ran out of budget) and the NIC's InDroppedDma
# increase. (hk-rx) FAILs when missed grows: a packet the card lost (issue 1553; rx_dropped also counts frames nobody
# asked for, so it is only printed). (hk-softnet) stays a NOTE: its load is traffic-dependent. Always rc 0.
strih_housekeeping_rx_note() {
  local sys="$1" nic="$2" cpus="$3" s="${STRIH_HOUSEKEEPING_SAMPLE_S:-2}" m0 d0 m1 d1 q0 q1 x0 x1 sq="" e a b
  local softnet="${STRIH_HOUSEKEEPING_PROC:-/proc}/net/softnet_stat"
  case "$s" in ''|*[!0123456789]*) s=2 ;; esac
  m0="$(strih_housekeeping_rx_missed "$sys" "$nic")"
  d0="$(cat "${sys}/class/net/${nic}/statistics/rx_dropped" 2>/dev/null || true)"
  q0="$(strih_housekeeping_softnet_squeeze "$softnet" "$cpus" || true)"
  x0="$(strih_housekeeping_dma_drops "$nic" || true)"
  sleep "$s"
  m1="$(strih_housekeeping_rx_missed "$sys" "$nic")"
  d1="$(cat "${sys}/class/net/${nic}/statistics/rx_dropped" 2>/dev/null || true)"
  q1="$(strih_housekeeping_softnet_squeeze "$softnet" "$cpus" || true)"
  x1="$(strih_housekeeping_dma_drops "$nic" || true)"
  local name="${m1%%|*}"; m0="${m0#*|}" m1="${m1#*|}"
  case "$m0$m1$d0$d1" in
    *[!0123456789]* | '') note "(hk-rx) ${nic}: ${name} / rx_dropped unreadable (not graded)" ;;
    *) e="(hk-rx) ${nic}: ${name} +$((m1 - m0)), rx_dropped +$((d1 - d0)) over ${s} s, total missed ${m1}"
      if [ "$m1" -gt "$m0" ]; then bad "${e} -- the card lost packets it had no buffer for"; else ok "$e"; fi ;;
  esac
  if [ -n "$q0" ] && [ -n "$q1" ]; then
    for e in $q1; do
      a=" $q0 "; a="${a#* "${e%%:*}":}"; a="${a%% *}"; b="${e#*:}"
      if [ "$b" -ge "$a" ]; then sq="${sq}${sq:+, }${e%%:*} +$((b - a))"; else sq="${sq}${sq:+, }${e%%:*} wrapped"; fi
    done
    sq="time_squeeze ${sq}"
  else
    sq="time_squeeze unreadable"
  fi
  if [ -n "$x0" ] && [ -n "$x1" ]; then
    note "(hk-softnet) over ${s} s: ${sq}; ${nic} InDroppedDma +$((x1 - x0)) (total ${x1}) (report-only)"
  else
    note "(hk-softnet) over ${s} s: ${sq}; ${nic} InDroppedDma not exposed by ethtool -S (report-only)"
  fi
  return 0
}

# strih_housekeeping_dante_queue_row NIC "IRQS" -> the `(hk-dante-queue)` row (issue 1569, dstack#526): the
# placement oneshot's outcome file (STRIH_NIC_DANTE_STATE, /run) graded against the live NIC. `reserved`: the
# VLAN rule to the queue is listed (`ethtool -n`), the RSS table leaves the queue out (`ethtool -x`), its IRQ is
# alone on its CPU -- else FAIL. `none <why>` (no leg, a driver that refuses, a USB NIC) is a NOTE; no file
# (the oneshot never ran this boot) FAILs. Fixes are register writes, no link drop.
strih_housekeeping_dante_queue_row() {
  local nic="${1:?nic}" irqs="${2:-}" f st vlan q ri rc others="" n aff e="${ETHTOOL:-ethtool}" proc="${STRIH_HOUSEKEEPING_PROC:-/proc}"
  local fix="systemctl restart strih-nic-irq-affinity.service (register writes only, no link drop)"
  f="${STRIH_NIC_DANTE_STATE:-/run/strih-nic-dante-queue.state}"
  st="$(head -n 1 "$f" 2>/dev/null || true)"
  case "$st" in
    'none '*) note "(hk-dante-queue) ${nic}: no reserved Dante queue: ${st#none } -- plain placement"; return 0 ;;
    'reserved '*) ;;
    *) bad "(hk-dante-queue) ${nic}: no Dante queue outcome in ${f} (the placement did not run this boot) -- ${fix}"; return 0 ;;
  esac
  vlan="$(sed -n 's/.* vlan=\([0123456789]*\).*/\1/p' <<<"$st")"; q="$(sed -n 's/.* queue=\([0123456789]*\).*/\1/p' <<<"$st")"
  ri="$(sed -n 's/.* irq=\([0123456789]*\).*/\1/p' <<<"$st")"; rc="$(sed -n 's/.* cpu=\([0123456789]*\).*/\1/p' <<<"$st")"
  if [ -z "$vlan" ] || [ -z "$q" ] || [ -z "$ri" ] || [ -z "$rc" ]; then
    bad "(hk-dante-queue) ${nic}: ${f} is malformed ('${st}') -- ${fix}"; return 0
  fi
  if ! { "$e" -n "$nic" 2>/dev/null || true; } | awk -v v="$(printf '0x%x' "$vlan")" -v q="$q" '
      /^Filter:/ { if (h && a) ok = 1; h = 0; a = 0 }
      /^[[:space:]]*VLAN:/ { if (tolower($2) == v && tolower($4) == "0xf000") h = 1 }
      $0 ~ ("^[[:space:]]*Action: Direct to queue " q "[[:space:]]*$") { a = 1 }
      END { if (h && a) ok = 1; exit !ok }'; then
    bad "(hk-dante-queue) ${nic}: no filter rule VLAN ${vlan} -> queue ${q} (ethtool -n) -- ${fix}"; return 0
  fi
  if [[ " $({ "$e" -x "$nic" 2>/dev/null || true; } | awk '/^RSS hash key/ { exit } /^[[:space:]]*[0123456789]+:/ { sub(/^[^:]*:/, ""); printf "%s ", $0 }') " == *" ${q} "* ]]; then
    bad "(hk-dante-queue) ${nic}: the RSS table still spreads flows onto the Dante queue ${q} (ethtool -x) -- ${fix}"; return 0
  fi
  aff="$(tr -d '[:space:]' < "${proc}/irq/${ri}/smp_affinity_list" 2>/dev/null || true)"
  if [ "$aff" != "$rc" ]; then
    bad "(hk-dante-queue) ${nic}: the Dante queue's IRQ ${ri} is on cpu '${aff:-unreadable}', not ${rc} -- ${fix}"; return 0
  fi
  for n in $irqs; do
    [ "$n" != "$ri" ] || continue
    [ "$(tr -d '[:space:]' < "${proc}/irq/${n}/smp_affinity_list" 2>/dev/null || true)" != "$rc" ] || others="${others:+$others }${n}"
  done
  if [ -n "$others" ]; then
    bad "(hk-dante-queue) ${nic}: IRQ(s) ${others} share the Dante cpu ${rc} with IRQ ${ri} -- ${fix}"; return 0
  fi
  # issue 1425: the send side. A queue with an empty map beside queues that have one is never picked; with no map
  # at all every sender may be hashed onto the Dante queue.
  others=""
  for f in "${STRIH_HOUSEKEEPING_SYS:-/sys}/class/net/${nic}/queues/"tx-*/xps_cpus; do
    [ -e "$f" ] || continue
    n="${f%/xps_cpus}"; n="${n##*/tx-}"; st="$(tr -d '0,[:space:]' < "$f" 2>/dev/null || true)"
    if [ "$n" = "$q" ]; then [ -z "$st" ] || others="${others} ${n}"; else [ -n "$st" ] || others="${others} ${n}"; fi
  done
  if [ -n "$others" ]; then
    bad "(hk-dante-queue) ${nic}: a sender may use the Dante queue ${q}: wrong xps_cpus map on tx queue(s)${others} -- ${fix}"; return 0
  fi
  ok "(hk-dante-queue) ${nic}: VLAN ${vlan} on queue ${q} (out of RSS), its IRQ ${ri} alone on cpu ${rc}, no sender on it"
}

# strih_housekeeping_grade_report HOME USER -> verify-strih item 16 on a box with housekeeping CPUs: the
# fact vs the OBS mask, every rig-NIC IRQ on exactly one housekeeping CPU (placement only: the balance is the
# oneshot's, traffic-dependent), the RSS channel count, the softirq budget, rig-background.slice off the IRQ-only
# CPUs, each unit's live placement on the task CPU, the sampler on the OBS mask. rc 0 after printing its rows.
strih_housekeeping_grade_report() {
  local home="${1:?home required}" user="${2:?user required}" hk irq task iso online want sys nic irqs n aff badirq="" okirq=""
  local cur conf live f irqonly ontask=""
  sys="${STRIH_HOUSEKEEPING_SYS:-/sys}"
  hk="$(strih_lx_housekeeping_cpus)" || { bad "(hk-cpus) the box fact STRIH_HOUSEKEEPING_CPUS cannot be read"; return 0; }
  if ! irq="$(strih_housekeeping_irq_cpus "$hk")" || ! task="$(strih_housekeeping_task_cpus "$hk")"; then
    bad "(hk-cpus) STRIH_HOUSEKEEPING_CPUS '${hk}' is not a cpulist -- fix the fact"; return 0
  fi
  # (hk-cpus) the fact = online CPUs minus the OBS mask, and the launcher's file carries it.
  iso="$(head -n 1 "$(strih_housekeeping_isolated_path)" 2>/dev/null | tr -d '[:space:]' || true)"
  online="$(head -n 1 "$(strih_housekeeping_online_path)" 2>/dev/null | tr -d '[:space:]' || true)"
  want="$(obs_box_background_cpus "$online" "$iso" 2>/dev/null || true)"
  conf="$(head -n 1 "$(strih_housekeeping_conf_path)" 2>/dev/null | tr -d '[:space:]' || true)"
  if [ -z "$want" ]; then
    bad "(hk-cpus) cannot derive the CPUs outside the OBS mask (online '${online}', $(strih_housekeeping_isolated_path) '${iso}')"
  elif ! strih_housekeeping_same_cpus "$hk" "$want"; then
    bad "(hk-cpus) STRIH_HOUSEKEEPING_CPUS ${hk} is not the complement of the OBS mask ${iso} (online ${online}: ${want}) -- fix the fact"
  elif ! strih_housekeeping_same_cpus "$conf" "$task"; then
    bad "(hk-cpus) $(strih_housekeeping_conf_path) reads '${conf}', not the task CPUs ${task} -- re-run setup-strih.sh step 11b"
  else
    ok "(hk-cpus) housekeeping CPUs ${hk} = online ${online} minus the OBS mask ${iso}: rig NIC IRQs on ${irq}, tasks on ${task}"
  fi
  strih_app_cpus_row # (hk-apps) issue 1553
  # (hk-irq) + (hk-rss) every IRQ of the rig NIC on ONE of the IRQ CPUs; RSS queues = their count.
  nic="$(strih_lx_rig_nic "$sys" "${STRIH_HOUSEKEEPING_IPADDR-$(ip -o -4 addr show 2>/dev/null || true)}" "$(strih_lx_ip)" 2>/dev/null || true)"
  if [ -z "$nic" ]; then
    bad "(hk-irq) cannot resolve the rig NIC (set STRIH_NIC_IFACE)"
  elif [ -d "${sys}/class/net/${nic}/device/msi_irqs" ]; then
    irqs="$(for f in "${sys}/class/net/${nic}/device/msi_irqs"/*; do n="${f##*/}"; case "$n" in ''|*[!0123456789]*) ;; *) [ ! -d "${STRIH_HOUSEKEEPING_PROC:-/proc}/irq/${n}" ] || printf '%s\n' "$n" ;; esac; done | sort -n | tr '\n' ' ')"
    cur="$("${ETHTOOL:-ethtool}" -l "$nic" 2>/dev/null | awk '/^Current hardware settings/ { c = 1 } c && /^Combined:/ { print $2; exit }' || true)"
    n="$(strih_housekeeping_count "$irq" || true)"
    if [ -z "$cur" ] || [[ "$cur" == *[!0123456789]* ]]; then note "(hk-rss) ${nic}: RSS channel count not readable (the driver offers no channel control): queues left alone"
    elif [ -n "$n" ] && [ "$cur" = "$n" ]; then ok "(hk-rss) ${nic}: ${cur} RSS queues (combined) = the IRQ CPU count"
    else bad "(hk-rss) ${nic}: ${cur:-unreadable} RSS queues (ethtool -l combined), want ${n:-?} -- systemctl restart strih-nic-irq-affinity.service (off-production: a channel change drops the link once)"; fi
  else
    # a USB rig NIC: its xhci controller IRQ
    f="$(strih_nic_xhci_pci_function "$sys" "$nic" 2>/dev/null || true)"
    irqs=""; [ -z "$f" ] || irqs="$(strih_nic_xhci_irqs "${STRIH_HOUSEKEEPING_PROC:-/proc}/interrupts" "$f" 2>/dev/null | tr '\n' ' ' || true)"
    note "(hk-rss) ${nic} is not a PCIe NIC (no msi_irqs): RSS is not changed, its xhci IRQ is graded"
  fi
  if [ -n "$nic" ]; then
    for n in $irqs; do
      aff="$(tr -d '[:space:]' < "${STRIH_HOUSEKEEPING_PROC:-/proc}/irq/${n}/smp_affinity_list" 2>/dev/null || true)"
      case "$aff" in
        '' | *[!0123456789]*) badirq="${badirq:+$badirq }${n}=${aff:-unreadable}" ;;
        *) case " $(obs_box_cpulist_expand "$irq") " in
             *" $((10#$aff)) "*) okirq="${okirq:+$okirq }${n}->${aff}"
                                 case " $(obs_box_cpulist_expand "$task") " in *" $((10#$aff)) "*) ontask="${ontask:+$ontask }${n}->${aff}" ;; esac ;;
             *) badirq="${badirq:+$badirq }${n}=${aff}" ;;
           esac ;;
      esac
    done
    if [ -z "$irqs" ]; then bad "(hk-irq) ${nic}: no IRQ found (msi_irqs / xhci)"
    elif [ -n "$badirq" ]; then bad "(hk-irq) ${nic}: IRQ(s) not on exactly one housekeeping CPU of ${irq}: ${badirq} -- systemctl restart strih-nic-irq-affinity.service (off-production: a channel change drops the link once)"
    else ok "(hk-irq) ${nic}: every IRQ on one housekeeping CPU of ${irq}: ${okirq}"; fi
    # (hk-irq-task) report-only (finding 26.11.2026): the placement never uses the task CPU while IRQ-only
    # CPUs exist, so an IRQ there is a stale placement (a run before this rule, a driver re-request).
    irqonly="$(strih_housekeeping_slice_exclude "$hk" 2>/dev/null || true)"
    if [ -n "$ontask" ] && [ -n "$irqonly" ] && [ "$irqonly" != none ]; then
      note "(hk-irq-task) ${nic}: IRQ(s) on the task CPU ${task} while the IRQ-only CPUs ${irqonly} exist: ${ontask} -- the next placement run under load moves them (off-production: systemctl restart strih-nic-irq-affinity.service)"
    fi
    strih_housekeeping_dante_queue_row "$nic" "$irqs"
  fi
  # (hk-hooks) the udev RSS rule + the NetworkManager re-place hook as rendered.
  f="$(strih_lx_nic_driver 2>/dev/null || true)"
  n="$(strih_housekeeping_count "$irq" 2>/dev/null || true)"
  if [ -z "$f" ] || [ -z "$n" ]; then
    bad "(hk-hooks) cannot render the RSS rule (STRIH_NIC_DRIVER '${f}', count '${n}')"
  elif ! cmp -s "$(strih_housekeeping_udev_path)" <(strih_housekeeping_udev_text "$f" "$n"); then
    bad "(hk-hooks) $(strih_housekeeping_udev_path) missing or drifted -- re-run setup-strih.sh step 11b"
  elif ! [ -x "$(strih_housekeeping_hook_path)" ] || ! cmp -s "$(strih_housekeeping_hook_path)" <(strih_housekeeping_hook_text "$f"); then
    bad "(hk-hooks) $(strih_housekeeping_hook_path) missing, not executable or drifted -- re-run setup-strih.sh step 11b"
  else
    ok "(hk-hooks) the udev RSS rule (${n} channels at add) and the NetworkManager re-place hook are installed"
  fi
  # (hk-rx) + (hk-softnet, report-only): what the NIC and the RX softirq dropped over one short sample.
  [ -z "$nic" ] || strih_housekeeping_rx_note "$sys" "$nic" "$irq"
  # (hk-sysctl) no budget change (kernel 7.0 refuses < 2000 us): our leftover drop-in FAILs, else the running value.
  f="$(strih_housekeeping_sysctl_path)"
  live="$(head -n 1 "$(strih_housekeeping_budget_proc)" 2>/dev/null | tr -d '[:space:]' || true)"
  if [ -e "$f" ] && strih_housekeeping_ours "$f"; then
    bad "(hk-sysctl) ${f} is a leftover of an earlier setup -- re-run setup-strih.sh step 11b"
  else
    ok "(hk-sysctl) net.core.netdev_budget_usecs = ${live:-unreadable} (left as the kernel runs it: 7.0 at HZ 1000 refuses < 2000)"
  fi
  # (hk-slice) rig-background.slice keeps off the IRQ CPUs (its exact CPUs: the baseline `background` row).
  strih_housekeeping_slice_row "$(strih_housekeeping_slice_exclude "$hk")"
  # (hk-unit) each placed unit's RUNNING process, and the OBS launcher (its shutdown watch), on the task CPU;
  # the program-audio sampler (TEST mode only: down is a NOTE) on the E-cores or the OBS mask.
  _strih_housekeeping_unit_row system rustdesk.service "$user" "$task" "$home" rustdesk.service 1
  # (hk-rustdesk-hold) issue 1569: RustDesk's hourly server restart held (it stalls the OBS program).
  strih_housekeeping_rustdesk_hold_row
  _strih_housekeeping_unit_row user strih-display-watch.service "$user" "$task" "$home" strih-display-watch.service 1
  _strih_housekeeping_unit_row user strih-satellite-watch.service "$user" "$task" "$home" strih-satellite-watch.service oneshot
  local irqu; for irqu in "${STRIH_HOUSEKEEPING_REBALANCE}-check.service" "${STRIH_HOUSEKEEPING_REBALANCE}.service"; do
    _strih_housekeeping_unit_row system "$irqu" "$user" "$task" "$home" "$irqu" oneshot
  done
  _strih_housekeeping_unit_row user strih-obs.service "$user" "$task" "$home" launcher 0
  # issue 1637: the E-cores where the box has them, else the OBS mask (strih_program_audio_cpus)
  if declare -F strih_program_audio_ecores >/dev/null; then iso="$(strih_program_audio_ecores "${STRIH_HOUSEKEEPING_SYS:-/sys}")${iso:+|$iso}"; iso="${iso#|}"; iso="${iso%%|*}"; fi
  _strih_housekeeping_unit_row user "${STRIH_PROGRAM_AUDIO_UNIT:-program-audio-sampler.service}" "$user" "${iso:-unread}" "$home" sampler 0
  # (hk-pin) issue 1569: nvidia-powerd, logind and dbus on the task CPU, the hub on its own fact (affinity only).
  strih_housekeeping_pin_rows "$task"
  # (hk-rebalance) the delayed re-balance after boot: units as rendered, timer enabled, this boot's run.
  strih_housekeeping_rebalance_row
  # (hk-rebalance-check) the periodic skew check (design 7235012847).
  strih_housekeeping_rebalance_check_row
  # (hk-obs-rebalance) the re-place under load after the current OBS start (its timer, sudo, the last run).
  strih_housekeeping_obs_rebalance_row "$user"
  return 0
}
