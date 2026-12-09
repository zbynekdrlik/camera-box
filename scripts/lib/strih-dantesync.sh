#!/usr/bin/env bash
# airuleset:script-ok source-only lib (defines functions only, no top-level statements that act) --
# deliberately NOT `set -euo pipefail`: sourcing runs in the CALLER's shell (setup-strih.sh and the
# Tier-0 harness), and strict mode here would leak into both.
#
# scripts/lib/strih-dantesync.sh -- issue 1372: setup-strih step 2's dantesync install, which restarts
# the fleet dantesync DATE MASTER only on a real change, and the unit grade verify-strih item 6c uses.
# Its own lib (the strih-drm-output.sh precedent) so setup-strih.sh stays under its 1000-line budget;
# sourced by setup-strih.sh AND verify-strih.sh. The unit text (strih_dantesync_unit_text) and the pure
# restart decision (strih_dantesync_restart_decision) live in scripts/lib/strih-provision.sh.
#
# WHY: strih-snv is the fleet's dantesync date master in daily mode. Its fleet line drifts ~0.7 s a day
# against NTP and is stepped only in the nightly 02:00Z window. Step 2 used to rewrite the unit,
# remove /var/run/dsync.lock and restart the dantesync unit on EVERY run, and every strih-snv
# genlock deploy runs setup-strih -- so a deploy stepped the whole rig's date mid-day (29.9.2026
# 00:35Z: a 0.67 s fleet step, cg OBS program audio broken until a relaunch).
#
# Helpers (tests/python/test_strih_dantesync_keep_running_1372.py):
#   strih_dantesync_unit_matches UNIT_TEXT PATH   0 identical | 1 differs or missing | 2 unreadable
#   strih_dantesync_dropins_present DIR           0 iff DIR holds a *.conf drop-in
#   strih_dantesync_exec_start UNIT_TEXT          the unit's (last) ExecStart= value
#   strih_dantesync_running_argv                  the running dantesync's command line, or rc 1
#   strih_dantesync_unit_masked PATH              0 iff PATH is an operator mask (a /dev/null link)
#   strih_dantesync_unit_verdict WANT PATH DIR RUNNING_ARGV
#                                                 ok | masked | differs | dropin | not-applied | unreadable
#
# Provisioning ACTION (root, setup-strih.sh step 2; uses the caller's warn):
#   strih_dantesync_install UNIT_TEXT [ROLE]
#     * a change = the unit text differs from the installed file, a stale *.conf drop-in existed (it
#       is removed), or the RUNNING process does not run the unit's ExecStart (a run killed after
#       the write or after the reload). Only a text change writes the unit (temp + rename);
#     * a change, or a pending manager reload (NeedDaemonReload=yes), runs `daemon-reload`.
#       NeedDaemonReload is MANAGER-WIDE in systemd (a unit-file change of ANY unit left without a
#       reload, or a touched identical file, reads yes), so on its own it only reloads, never restarts;
#     * strih_dantesync_restart_decision picks restart | start | keep | absent from the change,
#       binary_changed, `systemctl is-active` and the binary's presence; a restart runs on the
#       RELOADED unit;
#     * fail closed: an unreadable unit or a missing decision helper touches nothing (not even the
#       temp-unit sweep); an unreadable command line keeps the daemon running (a WARN). Never towards
#       a restart;
#     * an operator-masked unit (a /dev/null symlink) is left alone: never unmasked or started;
#     * keep has no side effects: `systemctl enable` (which reloads the manager) runs only when the
#       unit is not enabled yet;
#     * the lock is removed ONLY on `start` and only when no process holds it (`flock -n`). It is an
#       flock: a stale file never blocks a start, and removing the file of a RUNNING dantesync (one
#       outside the unit) would let a second instance lock a new inode;
#     * a temp unit a killed run left behind (.dsync.service.XXXXXX) is swept;
#     * one log line names the decision.
#   binary_changed is always 0: setup-strih never installs the binary and the box keeps no checksum
#   marker -- a new binary arrives only through dantesync-fleet-upgrade.sh, which restarts the daemon
#   itself (the deliberate, canaried path).
#   The STRIH_DANTESYNC_UNIT / _DROPIN_DIR / _LOCK / _BIN / _PROC paths are test seams (the pytest
#   runs this against a temp root with a fake systemctl on PATH); they default to the real box paths.

# strih_dantesync_unit_matches UNIT_TEXT PATH -> 0 iff PATH holds exactly UNIT_TEXT plus its one
# trailing newline -- the bytes step 2 writes (`printf '%s\n' "$UNIT_TEXT"`, UNIT_TEXT being
# strih_dantesync_unit_text captured by `$(...)`, which strips that newline). Byte for byte, so a
# missing/extra trailing newline or any edited line is a difference (1). A missing PATH is 1. A read
# error is cmp's own 2, never reported as a difference: a caller must not restart on it.
strih_dantesync_unit_matches() {
  local text="${1-}" path="${2-}"
  [ -n "$path" ] && [ -f "$path" ] || return 1
  # process substitution, not a pipe: the writer's status never reaches a caller's pipefail.
  cmp -s <(printf '%s\n' "$text") "$path"
}

# strih_dantesync_dropins_present DIR -> 0 iff DIR holds at least one `*.conf` drop-in (the only
# files systemd reads from a unit's `.d` dir). A missing or empty DIR, or other files, is 1.
strih_dantesync_dropins_present() {
  local dir="${1-}"
  [ -n "$dir" ] || return 1
  compgen -G "${dir}/*.conf" >/dev/null
}

# strih_dantesync_exec_start UNIT_TEXT -> the value of the unit's LAST `ExecStart=` line (systemd's
# own reading for a simple/notify service unit; an empty `ExecStart=` resets). Pure, no pipe. The value is taken
# verbatim: systemd strips quotes before exec, so a quoted argument would never equal the running
# command line -- strih_dantesync_unit_text never emits one (the upstream host fact is quote-free).
strih_dantesync_exec_start() {
  local line v=""
  while IFS= read -r line; do
    case "$line" in ExecStart=*) v="${line#ExecStart=}" ;; esac
  done <<<"${1-}"
  printf '%s\n' "$v"
}

# strih_dantesync_running_argv -> the running dantesync's command line (its /proc/<MainPID>/cmdline,
# arguments joined by one space), or nothing and rc 1 when no process runs or it cannot be read.
# dantesync execs in place (no fork, no argv rewrite), so this is the ExecStart it was started with.
strih_dantesync_running_argv() {
  local proc="${STRIH_DANTESYNC_PROC:-/proc}" pid argv
  pid="$(systemctl show -p MainPID --value dsync 2>/dev/null || true)"
  case "$pid" in '' | 0 | *[!0-9]*) return 1 ;; esac
  [ -r "$proc/$pid/cmdline" ] || return 1
  argv="$(tr '\0' ' ' < "$proc/$pid/cmdline")" || return 1
  argv="${argv%"${argv##*[! ]}"}"   # drop the trailing separator(s)
  [ -n "$argv" ] || return 1
  printf '%s\n' "$argv"
}

# strih_dantesync_rig_nic -> the rig NIC dsync binds PTP to (issue 1439, ROZHODNUTE 1.11.2026: set
# explicitly, never by chance), resolved by the ONE rig-NIC rule strih_lx_rig_nic (STRIH_NIC_IFACE, then
# the fact STRIH_NIC_DRIVER, then the NIC carrying STRIH_IP). rc 1 + nothing on stdout when unresolved.
# STRIH_DANTESYNC_SYSFS (default /sys) is the test seam.
# dstack #487 (28.11.2026): where the venue's grandmaster (fact STRIH_DANTE_GM_ADDR) sits in the /24 of the
# box's Dante leg on a VLAN of the rig NIC (STRIH_PROGRAM_VBAN_LEG=vlan:<id>, _LEG_ADDR), dsync binds THAT
# VLAN interface (<rig NIC>.<id>). Bound to the untagged LAN it heard the PP GM 10.77.7.200 only through the
# router's igmp-proxy, and the switch dropped the 224.0.1.129 membership 260 s after each join (a re-join
# every ~271 s). SNV's GM (STRIH_DANTE_GM_ADDR none: resolved on the LAN, 10.77.9.230) keeps the rig NIC.
strih_dantesync_rig_nic() {
  local nic gm leg addr ptp
  nic="$(strih_lx_rig_nic "${STRIH_DANTESYNC_SYSFS:-/sys}" "$(ip -o -4 addr show 2>/dev/null || true)" \
    "$(strih_lx_ip 2>/dev/null || true)")" || return 1
  [ -n "$nic" ] || return 1
  if declare -F strih_box_fact >/dev/null; then
    gm="$(strih_box_fact STRIH_DANTE_GM_ADDR 2>/dev/null || true)"
    leg="$(strih_box_fact STRIH_PROGRAM_VBAN_LEG 2>/dev/null || true)"
    addr="$(strih_box_fact STRIH_PROGRAM_VBAN_LEG_ADDR 2>/dev/null || true)"
    # issue 1553: the leg address may be `dhcp:A.B.C.0/24` (the Dante leg is DHCP): compare the /24, never a host;
    # issue 1584: or `static:A.B.C.D/24` (SNV): the same /24 comparison on its address
    case "$addr" in dhcp:*) addr="${addr#dhcp:}"; addr="${addr%/*}" ;; static:*) addr="${addr#static:}"; addr="${addr%/*}" ;; esac
    if [ "$gm" != none ] && [ -n "$gm" ] && [[ "$leg" == vlan:* ]] && [ "${addr%.*}" = "${gm%.*}" ]; then
      ptp="${nic}.${leg#vlan:}"
      [ "${#ptp}" -le 15 ] || return 1
      nic="$ptp"
    fi
  fi
  printf '%s\n' "$nic"
}

# strih_dantesync_iface_verdict READ CONFIGURED JOINED RIG -> verify-strih item 6d (issue 1439): dsync's
# OWN /status names the NIC it was told (ptp_interface_configured) and the one it joined (ptp_interface).
#   unreadable (READ != 1) | norig (no rig NIC) | not-configured (no --interface) |
#   configured-elsewhere:<c>:<rig> | joined-elsewhere:<j|->:<rig> | ok:<rig>. Pure, always rc 0.
# strih_dantesync_iface_grade RIG -> reads 127.0.0.1:8898/status ONCE (bounded) and prints the verdict
# above. A dead endpoint, an empty or non-JSON answer is `unreadable`, never a pass. Always rc 0.
# Both are the shared dsync_iface_* grade (scripts/lib/dsync-iface.sh): issue 1439 part 2 grades the
# camboxes with the same one. The strih_* names stay for verify-strih item 6d and its tests.
if ! command -v dsync_iface_verdict >/dev/null 2>&1; then
  # shellcheck source=scripts/lib/dsync-iface.sh
  . "${BASH_SOURCE[0]%/*}/dsync-iface.sh"
fi
strih_dantesync_iface_verdict() { dsync_iface_verdict "$@"; }
strih_dantesync_iface_grade() { dsync_iface_grade "$@"; }

# strih_dantesync_unit_masked PATH -> 0 iff PATH is an operator mask: a symlink to /dev/null
# (`systemctl mask`). Step 2 never replaces, enables or starts a masked unit.
strih_dantesync_unit_masked() {
  local path="${1-}"
  [ -n "$path" ] && [ -L "$path" ] && [ "$(readlink -f "$path" 2>/dev/null)" = /dev/null ]
}

# strih_dantesync_unit_verdict WANT_TEXT UNIT_PATH DROPIN_DIR RUNNING_ARGV -> ONE token, rc 0 only on
# ok. RUNNING_ARGV = strih_dantesync_running_argv (empty = no readable process, not graded here:
# verify-strih items 6/6b grade that dantesync runs).
#   masked       an operator masked it (a /dev/null link) -- setup leaves that alone, unmask deliberately
#   unreadable   the unit could not be read -- never reported as a difference
#   differs      the unit is missing or differs from WANT_TEXT
#   dropin       a *.conf drop-in overrides it
#   not-applied  the running process does not run the unit's ExecStart (it was never restarted on it)
#   ok           matches, no drop-in, and the running process runs it
# NeedDaemonReload is deliberately NOT graded: it is manager-wide, so it would blame this unit for
# any other unit's pending change.
strih_dantesync_unit_verdict() {
  local want="${1-}" path="${2-}" dir="${3-}" argv="${4-}" rc=0
  if strih_dantesync_unit_masked "$path"; then printf 'masked'; return 1; fi
  strih_dantesync_unit_matches "$want" "$path" || rc=$?
  case "$rc" in
    0) ;;
    1) printf 'differs'; return 1 ;;
    *) printf 'unreadable'; return 1 ;;
  esac
  if strih_dantesync_dropins_present "$dir"; then printf 'dropin'; return 1; fi
  if [ -n "$argv" ] && [ "$argv" != "$(strih_dantesync_exec_start "$want")" ]; then
    printf 'not-applied'
    return 1
  fi
  printf 'ok'
}

# --- issue 1483: Type=notify needs a dsync that sends READY ----------------------------------------
# dsync >= 1.30 sends READY=1 once the boot date is placed (bounded at 30 s). An older dsync sends
# none: under Type=notify systemd kills it at every TimeoutStartSec (Restart=always = a flapping clock,
# on the fleet date master) and holds lightdm that long each boot.
STRIH_DANTESYNC_NOTIFY_FIRST_VERSION="1.30.0"

# strih_dantesync_binary_version BIN -> the X.Y.Z the binary reports for `--version` (bounded 10 s), or
# nothing and rc 1 when it reports none.
strih_dantesync_binary_version() {
  local out v
  out="$(timeout 10 "${1:?binary required}" --version 2>/dev/null || true)"
  v="$(printf '%s\n' "$out" | grep -oE '[0123456789]+\.[0123456789]+\.[0123456789]+' | tail -n 1 || true)"
  [ -n "$v" ] || return 1
  printf '%s\n' "$v"
}

# strih_dantesync_notify_binary_ok UNIT_TEXT BIN -> rc 0 when the unit is not Type=notify, no binary is
# installed yet (setup's pinned install comes first), or the binary reports >= 1.30.0; an unreadable
# version is a named WARN, never guessed (a real dsync always answers --version). rc 1 + one stderr
# line naming the version and the fix when it is older.
strih_dantesync_notify_binary_ok() {
  local text="${1-}" bin="${2-}" v rc=0
  grep -qx 'Type=notify' <<<"$text" || return 0
  [ -x "$bin" ] || return 0
  if ! v="$(strih_dantesync_binary_version "$bin")"; then
    warn "  could not read the dsync version of ${bin} -- the Type=notify unit needs >= ${STRIH_DANTESYNC_NOTIFY_FIRST_VERSION} (READY after the boot date)"
    return 0
  fi
  declare -F dantesync_install_version_ge >/dev/null || {
    echo "strih_dantesync_install: dantesync_install_version_ge is not loaded (scripts/lib/dantesync-install.sh) -- nothing touched" >&2
    return 1
  }
  dantesync_install_version_ge "$v" "$STRIH_DANTESYNC_NOTIFY_FIRST_VERSION" || rc=$?
  [ "$rc" = 0 ] && return 0
  echo "strih_dantesync_install: ${bin} reports dsync ${v}, below ${STRIH_DANTESYNC_NOTIFY_FIRST_VERSION}: it never sends READY, so the Type=notify unit (issue 1483) would flap it -- roll the box to the pin with scripts/dantesync-fleet-upgrade.sh first; nothing touched" >&2
  return 1
}

strih_dantesync_install() {
  local unit_text="${1-}" role="${2-}"
  local unit="${STRIH_DANTESYNC_UNIT:-/etc/systemd/system/dsync.service}"
  local dropin_dir="${STRIH_DANTESYNC_DROPIN_DIR:-${unit}.d}"
  local lock="${STRIH_DANTESYNC_LOCK:-/var/run/dsync.lock}"
  local bin="${STRIH_DANTESYNC_BIN:-/usr/local/bin/dsync}"
  local text_changed=0 dropin_found=0 not_applied=0 unit_changed=0 binary_changed=0 active=0 present=0
  local decision reason="" tail need_reload rc=0 tmp argv udir
  [ -n "$unit_text" ] || { echo "strih_dantesync_install: empty unit text" >&2; return 1; }
  declare -F strih_dantesync_restart_decision >/dev/null || {
    echo "strih_dantesync_install: strih_dantesync_restart_decision is not loaded (scripts/lib/strih-provision.sh) -- nothing touched" >&2
    return 1
  }
  udir="$(dirname "$unit")"
  # An operator mask is a deliberate state: never replace the /dev/null link, enable or start it.
  if strih_dantesync_unit_masked "$unit"; then
    warn "  dsync.service is masked by an operator (${unit} -> /dev/null) -- nothing touched"
    return 0
  fi

  # issue 1483: a Type=notify unit only over a dsync that sends READY (>= 1.30); anything older is
  # refused here, before anything is read or written (setup keeps an existing binary whatever its version).
  strih_dantesync_notify_binary_ok "$unit_text" "$bin" || return 1

  # --- read everything first ---------------------------------------------------------------------
  need_reload="$(systemctl show -p NeedDaemonReload --value dsync 2>/dev/null || true)"
  strih_dantesync_unit_matches "$unit_text" "$unit" || rc=$?
  case "$rc" in
    0) ;;
    1)
      text_changed=1
      if [ -f "$unit" ]; then reason="unit changed"; else reason="unit installed"; fi
      ;;
    *)
      echo "strih_dantesync_install: cannot read ${unit} (rc ${rc}) -- nothing touched, dantesync left as it runs" >&2
      return 1
      ;;
  esac
  # A stale drop-in (the live box had a hand 10-ntp-master.conf resetting ExecStart) would hide the
  # role that is now IN the unit; that is a change only when a drop-in actually exists.
  if strih_dantesync_dropins_present "$dropin_dir"; then
    dropin_found=1
    reason="${reason:+$reason + }drop-in removed"
  fi
  if systemctl is-active --quiet dsync; then active=1; fi
  if [ -x "$bin" ]; then present=1; fi
  # The unit on disk may match while the process still runs an OLD ExecStart (a run killed after the
  # write or the reload). Only the process tells; an unreadable one is kept, never guessed.
  if [ "$active" = 1 ] && [ "$text_changed" = 0 ] && [ "$dropin_found" = 0 ]; then
    if argv="$(strih_dantesync_running_argv)"; then
      if [ "$argv" != "$(strih_dantesync_exec_start "$unit_text")" ]; then
        not_applied=1
        reason="running '${argv}' is not the unit's ExecStart"
      fi
    else
      warn "  could not read the running dantesync's command line -- kept running, not compared with the unit's ExecStart"
    fi
  fi
  if [ "$text_changed" = 1 ] || [ "$dropin_found" = 1 ] || [ "$not_applied" = 1 ]; then unit_changed=1; fi

  # --- act ---------------------------------------------------------------------------------------
  # A temp unit a killed run left behind (the exact mktemp pattern below only; systemd ignores it).
  rm -f -- "$udir"/.dsync.service.?????? 2>/dev/null || true
  if [ "$dropin_found" = 1 ]; then
    rm -f "$dropin_dir"/*.conf || { echo "cannot remove the dantesync drop-ins in $dropin_dir" >&2; return 1; }
  fi
  rmdir "$dropin_dir" 2>/dev/null || true
  if [ "$text_changed" = 1 ]; then
    # temp + rename in the unit's own dir: systemd never reads a half-written unit.
    tmp="$(mktemp "$udir/.dsync.service.XXXXXX")" \
      || { echo "cannot create a temp file next to $unit" >&2; return 1; }
    if ! { printf '%s\n' "$unit_text" > "$tmp" && chmod 0644 "$tmp" && mv -f "$tmp" "$unit"; }; then
      rm -f "$tmp"
      echo "cannot write $unit" >&2
      return 1
    fi
  fi
  if [ "$unit_changed" = 1 ] || [ "$need_reload" = yes ]; then
    systemctl daemon-reload || {
      echo "systemctl daemon-reload failed -- the unit on disk is not loaded; the next run reloads it" >&2
      return 1
    }
    [ "$unit_changed" = 1 ] || echo "  systemd daemon-reload (a unit-file change was pending in the manager) -- no restart"
  fi
  # `systemctl enable` reloads the manager: only when not enabled yet, so keep has no side effects.
  systemctl is-enabled -q dsync 2>/dev/null || systemctl enable dsync 2>/dev/null || true
  decision="$(strih_dantesync_restart_decision "$unit_changed" "$binary_changed" "$active" "$present")" \
    || { echo "strih_dantesync_restart_decision refused its inputs" >&2; return 1; }

  case "$decision" in
    keep)
      echo "  dsync.service: kept running (unit unchanged) -- no restart, the fleet date is untouched"
      ;;
    restart)
      if [ "$role" = server ]; then
        tail="this NTP server re-derives the date now (on the fleet DATE MASTER the whole rig steps) -- schedule unit changes for the nightly window"
      else
        tail="this box re-syncs its date now"
      fi
      echo "  dsync.service: RESTARTED (${reason:-changed}) -- ${tail}"
      systemctl restart dsync 2>/dev/null \
        || warn "  dsync.service failed to restart -- check journalctl -u dsync"
      ;;
    start)
      if [ ! -e "$lock" ]; then
        :
      elif flock -n "$lock" true 2>/dev/null; then
        rm -f "$lock" 2>/dev/null || true
      else
        warn "  a process holds ${lock} (a dantesync outside the unit?), or flock could not probe it -- the lock is kept"
      fi
      echo "  dsync.service: started (was not active${reason:+; $reason})"
      systemctl start dsync 2>/dev/null \
        || warn "  dsync.service failed to start -- check journalctl -u dsync"
      ;;
    absent)
      warn "  dsync.service unit in place + enabled but NOT started (binary absent) -- install ${bin} then: systemctl start dsync"
      ;;
  esac
}
