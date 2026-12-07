#!/usr/bin/env bash
# airuleset:script-ok source-only lib (a program builder; the only top-level statement is the guarded source of
# ro-window.sh) -- the scripts/lib/*.sh convention: sourcing runs in the CALLER's shell, so strict mode here would leak.
#
# scripts/lib/cambox-nic-standard-live.sh -- dstack's NIC standard onto ONE live cambox (issue 1577), without a
# setup-device re-run (which must not run in place on a read-only appliance). The remote program for
# scripts/cambox-nic-standard-apply.sh, piped into `ssh root@<camera> bash -s`.
#
# The CLI stages on the camera, under /tmp (tmpfs): `git archive HEAD scripts/lib scripts/dstack-nic-standard.pin`
# plus dstack's three pinned files in <stage>/dstack-release/<tag>/. The program sources the STAGED
# nic-standard.sh, so it runs the exact functions setup-device STEP 14 runs, never a copy:
#   1. reads, nothing written: the root mode, ethtool, the installed dstack files / launcher / udev rule
#      (nic_standard_gather cambox, the facts verify-device (bd) grades), the routable hook, the retired
#      EEE-only rule; one `PLAN (...)` line. The staged files are proved against the pin again
#      (nic_standard_ensure with a URL that points nowhere: the camera never fetches).
#   2. plan: dstack's setter --dry-run from the STAGED copy with the cambox --no-dante list (every onboard
#      port, cambox_lan_nics), printed. Nothing on the root is written.
#   3. apply: when anything differs OR the root does not read `ro`, ONE rw window:
#      nic_standard_cambox_install <stage> (ethtool, dstack's files, the launcher, the udev rule, the hook),
#      then the ONE verified close (ro_window_close_cmds, issue 1407). A failure inside the window reaches
#      the EXIT trap, which runs the same close. After the close only: nic_standard_apply_now (dstack's dry
#      run printed, a WARNING on a step that may reset an UP link, the apply), a bounded wait for every
#      onboard port that was up before to read up again, the read-back (`ethtool -a` + `--show-eee` per
#      onboard port) and dstack's checker through the same gather. Exit 0 only when nic_standard_verdict
#      passes.
# Everything runs in ONE function called with </dev/null: the program arrives on bash's stdin, and apt
# (the ethtool install) must never read the rest of it (the rt-kernel-plan finding).
# Apply also survives a lost ssh session (the setter may reset its link): HUP/PIPE ignored, the output teed to
# /run/nic-standard-apply.<pid>.log; and it reads back only once no setter fired by the routable hook runs.
# Seams (tests only): NIC_STANDARD_SYS (the sysfs root of the link wait and the port list),
# CAMBOX_NIC_STANDARD_LINK_WAIT_S (default 30), CAMBOX_NIC_STANDARD_LOG_DIR (default /run), and every
# NIC_STANDARD_* path seam of nic-standard.sh.
# Tests: tests/python/test_cambox_nic_standard_live_1577.py.

if ! declare -F ro_window_close_cmds >/dev/null; then
  # shellcheck source=scripts/lib/ro-window.sh
  . "${BASH_SOURCE[0]%/*}/ro-window.sh"
fi

# cambox_nic_standard_program MODE STAGE -> the remote program (MODE plan | apply; STAGE the absolute stage
# directory on the camera). rc 1 + a named line on a bad argument.
cambox_nic_standard_program() {
  local mode="${1-}" stage="${2-}"
  case "$mode" in plan | apply) ;; *)
    echo "cambox_nic_standard_program: unknown mode '${mode}' (plan | apply)" >&2; return 1 ;; esac
  case "$stage" in /*) ;; *)
    echo "cambox_nic_standard_program: the stage must be an absolute path, got '${stage}'" >&2; return 1 ;; esac
  cat <<'PROG'
# scripts/lib/cambox-nic-standard-live.sh (issue 1577): dstack's NIC standard on this cambox.
_cns_main() {
set -eu
PROG
  printf '_cns_mode=%q\n_cns_stage=%q\n' "$mode" "$stage"
  printf '%s\n' "$(declare -f ro_root_mount_mode)"
  cat <<'PROG'
_cns_box="$(hostname 2>/dev/null || echo this cambox)"
fail() { echo "FAIL: [issue 1577] $*" >&2; return 1; }
# The camera never fetches: the stage carries dstack's three files, proved against the pin again here.
export NIC_STANDARD_URL="file:///nonexistent/a-cambox-never-fetches"
export NIC_STANDARD_CACHE="$_cns_stage/dstack-release"
if ! . "$_cns_stage/scripts/lib/nic-standard.sh"; then
  echo "FAIL: [issue 1577] the staged scripts/lib/nic-standard.sh does not load on $_cns_box -- nothing was written" >&2
  exit 1
fi
if ! _cns_src="$(nic_standard_ensure "$_cns_stage")"; then
  echo "FAIL: [issue 1577] the staged dstack files do not carry the pinned sha256 on $_cns_box (above) -- nothing was written" >&2
  exit 1
fi
eval "$(nic_standard_expected "$_cns_stage")"
_cns_sys="${NIC_STANDARD_SYS:-/sys}"
_cns_ports="$(cambox_lan_nics "$_cns_sys" 2>/dev/null || true)"
# --- 1. what this camera needs (read before anything is written) ---
_cns_root="$(ro_root_mount_mode "$(findmnt -no OPTIONS / 2>/dev/null || awk '$2=="/"{print $4; exit}' /proc/mounts 2>/dev/null || true)")"
_cns_facts="$(nic_standard_gather cambox)"
_cns_fact() { printf '%s\n' "$_cns_facts" | sed -n "s/^$1=//p"; }
_cns_need=""
command -v ethtool >/dev/null 2>&1 || _cns_need="$_cns_need ethtool"
[ "$(_cns_fact nicstd_files)" = 1 ] || _cns_need="$_cns_need dstack-files"
[ "$(_cns_fact nicstd_apply)" = 1 ] || _cns_need="$_cns_need launcher"
[ "$(_cns_fact nicstd_udev)" = 1 ] || _cns_need="$_cns_need udev-rule"
_cns_hook="$(_nic_standard_hook_dest)"
if ! { [ -x "$_cns_hook" ] && cmp -s "$_cns_hook" <(nic_standard_dispatcher_hook_text); }; then
  _cns_need="$_cns_need routable-hook"
fi
if [ -e "${NIC_STANDARD_LEGACY_UDEV_RULE:-/etc/udev/rules.d/70-obs-box-eee-off.rules}" ]; then
  _cns_need="$_cns_need retired-eee-rule"
fi
echo "PLAN ($_cns_box): root $_cns_root; onboard ports ${_cns_ports:-none} (passed as --no-dante); to write:${_cns_need:- nothing}; dstack's checker now exit $(_cns_fact nicstd_check_rc)"
# --- 2. plan: dstack's dry run from the STAGED copy, nothing on the root written ---
if [ "$_cns_mode" = plan ]; then
  if ! command -v ethtool >/dev/null 2>&1; then
    echo "NOTE: ethtool is missing on $_cns_box: --apply installs it first (setup-device STEP 14's own apt step, inside the rw window: the camera needs its apt sources reachable); no dry run reads a NIC without it"
    echo "OK: [issue 1577] plan only -- nothing was written on $_cns_box"
    return 0
  fi
  NIC_STANDARD_DIR="$_cns_src" nic_standard_launcher_text cambox >"$_cns_stage/nic-standard-apply.plan"
  _cns_rc=0
  _cns_out="$(bash "$_cns_stage/nic-standard-apply.plan" --dry-run 2>&1)" || _cns_rc=$?
  printf '%s\n' "$_cns_out" | sed 's/^/  dstack (dry run): /'
  case "$_cns_rc" in
    2) echo "FAIL: [issue 1577] dstack's setter reads the staged standard unusable on $_cns_box (above)" >&2; return 1 ;;
    126 | 127) echo "FAIL: [issue 1577] dstack's setter or python3 cannot run on $_cns_box (rc=$_cns_rc, above)" >&2; return 1 ;;
  esac
  case $'\n'"$_cns_out" in *$'\nWARN'*)
    echo "WARNING: [issue 1577] --apply changes an UP link on $_cns_box (the WARN lines above): it may renegotiate or reset that link for a moment (NDI, the intercom and dsync ride it)" ;;
  esac
  echo "OK: [issue 1577] plan only (dry run rc=$_cns_rc) -- nothing was written on $_cns_box"
  return 0
fi
# --- 3. apply: ONE rw window for the files, closed by the ONE verified close ---
# dstack's setter may reset the very link this ssh session rides. A lost session must end nothing here: HUP
# and PIPE are ignored from now on (also inside the window, so its close always runs), and the output also
# goes to a log on /run (tmpfs), written by `tee -p`, which keeps writing the log once the pipe is gone.
_cns_log="${CAMBOX_NIC_STANDARD_LOG_DIR:-/run}/nic-standard-apply.$$.log"
trap '' HUP PIPE
exec > >(tee -p -a "$_cns_log") 2> >(tee -p -a "$_cns_log" >&2)
echo "NOTE: [issue 1577] this run's output is also in $_cns_log on $_cns_box (read it back if the ssh session drops)"
_cns_open=0
_cns_close() {
  [ "$_cns_open" = 1 ] || return 0
  _cns_open=0
PROG
  ro_window_close_cmds "issue 1577" "\$_cns_box" \
    "Whatever this program wrote is on disk, but the root stays read-WRITE, so dstack's setter was NOT run." \
    "stop that writer, put the root back read-only until 'findmnt -no OPTIONS /' reads ro, then re-run scripts/cambox-nic-standard-apply.sh --apply for this camera (never reboot a cambox remotely)."
  cat <<'PROG'
}
trap '_cns_close' EXIT
if [ -n "$_cns_need" ] || [ "$_cns_root" != ro ]; then
  if ! mount -o remount,rw /; then
    echo "FAIL: [issue 1577] could not remount / read-write on $_cns_box -- nothing was written" >&2
    exit 1
  fi
  _cns_open=1
  if ! nic_standard_cambox_install "$_cns_stage"; then
    echo "FAIL: [issue 1577] the cambox NIC-standard install failed on $_cns_box (above) -- the window is closed again by the verified close, dstack's setter is NOT run" >&2
    exit 1
  fi
fi
_cns_close
trap - EXIT
echo "OK: [issue 1577] the files are in place on $_cns_box and its root reads read-only"
# --- 4. after the verified close: the apply, the link wait, the read-back ---
_cns_up=""
for _cns_n in ${_cns_ports//,/ }; do
  if [ "$(cat "$_cns_sys/class/net/$_cns_n/operstate" 2>/dev/null || true)" = up ]; then _cns_up="$_cns_up $_cns_n"; fi
done
echo "WARNING: [issue 1577] dstack's setter now runs on $_cns_box: a step on an UP link may renegotiate or reset it for a moment (onboard ports up:${_cns_up:- none}; NDI, the intercom and dsync ride them)"
_cns_rc=0
nic_standard_apply_now || _cns_rc=1
_cns_wait="${CAMBOX_NIC_STANDARD_LINK_WAIT_S:-30}"
case "$_cns_wait" in '' | *[!0123456789]*) _cns_wait=30 ;; esac
for _cns_n in $_cns_up; do
  _cns_i=0
  while [ "$(cat "$_cns_sys/class/net/$_cns_n/operstate" 2>/dev/null || true)" != up ]; do
    if [ "$_cns_i" -ge "$_cns_wait" ]; then
      echo "FAIL: [issue 1577] $_cns_n on $_cns_box was up before dstack's setter and is not up ${_cns_wait} s after it (operstate $(cat "$_cns_sys/class/net/$_cns_n/operstate" 2>/dev/null || echo unreadable))" >&2
      _cns_rc=1
      break
    fi
    sleep 1
    _cns_i=$((_cns_i + 1))
  done
done
# A link that came back routable fires the routable hook: a second setter run. Read back only once no
# setter runs (bounded by the same wait), so a read never lands in the middle of a set.
_cns_i=0
while pgrep -f 'nic-standard-apply[.]py' >/dev/null 2>&1; do
  if [ "$_cns_i" -ge "$_cns_wait" ]; then
    echo "WARNING: [issue 1577] a dstack setter still runs on $_cns_box after ${_cns_wait} s (the routable hook); the read-back below may catch it mid-set"
    break
  fi
  sleep 1
  _cns_i=$((_cns_i + 1))
done
for _cns_n in ${_cns_ports//,/ }; do
  echo "READBACK $_cns_n (ethtool -a):"
  ethtool -a "$_cns_n" 2>&1 | sed 's/^/  /' || true
  echo "READBACK $_cns_n (ethtool --show-eee):"
  ethtool --show-eee "$_cns_n" 2>&1 | sed 's/^/  /' || true
done
_cns_facts="$(nic_standard_gather cambox)"
if _cns_v="$(nic_standard_verdict "$(_cns_fact nicstd_files)" "$(_cns_fact nicstd_apply)" "$(_cns_fact nicstd_udev)" \
  "$(_cns_fact nicstd_check_rc)" "$(_cns_fact nicstd_fail)")"; then
  echo "OK: [issue 1577] $_cns_box reads dstack's standard: $_cns_v"
else
  echo "FAIL: [issue 1577] $_cns_box is outside dstack's standard after the apply: $_cns_v" >&2
  _cns_rc=1
fi
return "$_cns_rc"
}
_cns_main </dev/null
PROG
}
