#!/usr/bin/env bash
# scripts/lib/bkshading-deploy-runtime.sh — the ONE program that swaps the bkshading RELAY binary of a
# cambox/SBC (issue 808 M3, issue 1791), run there by scripts/bkshading-deploy-relay.sh over ssh and by the
# camera itself (scripts/lib/cambox-self-install.sh), and its pure decisions: the byte-verify, the relay and
# the root state. The binary itself is the pinned shading release, scripts/lib/shading-release.sh.
#
# Source-only: defines pure functions, performs NO side effects, and deliberately does NOT
# `set -euo pipefail` (that would leak into the sourcing shell — the sourced-harness set-e leak in
# .claude/rules/ci-testing-gotchas.md). Mirrors the pure-decision-in-lib split of
# scripts/lib/frame-probe-deploy.sh + scripts/lib/bkshading-relay-runtime.sh.
# airuleset:script-ok source-only lib — set -euo pipefail would leak into the sourcing shell (ci-testing-gotchas)

# shellcheck source=scripts/lib/ro-root.sh
. "$(dirname "${BASH_SOURCE[0]}")/ro-root.sh"  # ro_root_mount_mode -- the ONE first-token root reading (issue 808)
# shellcheck source=scripts/lib/ro-window.sh
. "$(dirname "${BASH_SOURCE[0]}")/ro-window.sh"
# shellcheck source=scripts/lib/bkshading-relay-runtime.sh
. "$(dirname "${BASH_SOURCE[0]}")/bkshading-relay-runtime.sh"  # the relay's path and unit
# shellcheck source=scripts/lib/bkshading-camera-link.sh
. "$(dirname "${BASH_SOURCE[0]}")/bkshading-camera-link.sh"  # issue 1452: the link file a REST relay needs

# Byte-verify decision (deploy-from-clean-tree.md Layer 3): compare the local sha256 of the binary
# we pushed against the sha256 the box reports back. `match` ONLY when both are non-empty AND equal
# — an empty side (a failed remote read / partial scp) is `mismatch`, never a false `match`.
bkshading_deploy_sha_match() {  # $1 = local sha, $2 = remote sha
  local l="${1:-}" r="${2:-}"
  if [ -n "$l" ] && [ -n "$r" ] && [ "$l" = "$r" ]; then
    printf '%s\n' match
  else
    printf '%s\n' mismatch
  fi
}

# The REMOTE command that reads the target's root mount options (issue 808, slice B). `findmnt`
# first; if it fails outright, /proc/mounts directly (the setup-device.sh ensure_root_writable
# fallback), so a missing findmnt never reads as an empty "unknown" root on a box that has one.
bkshading_deploy_root_opts_cmd() {
  # shellcheck disable=SC2016  # the $2/$4 are awk's fields on the REMOTE side, never expanded here
  printf '%s\n' 'findmnt -no OPTIONS / 2>/dev/null || awk '"'"'$2=="/"{print $4; exit}'"'"' /proc/mounts'
}

# Remount decision for the swap, from the TARGET's own root mount options (issue 808, slice B --
# the SBC root goes read-only "the same as the camboxes"): `remount` for a read-only root (the
# remount,rw -> swap -> remount,ro cycle), `none` for a read-write root (a board before its first
# read-only reboot: remounting it ro would be wrong), `unreadable` for an empty or unexpected read
# -- the caller refuses before touching the box. ONE first-token reading: ro_root_mount_mode, the
# same semantics as setup-device.sh / verify-device.sh root_mount_is_readonly.
bkshading_deploy_root_remount_action() {  # $1 = `findmnt -no OPTIONS /` output from the target
  case "$(ro_root_mount_mode "${1:-}")" in
    ro) printf '%s\n' remount ;;
    rw) printf '%s\n' none ;;
    *) printf '%s\n' unreadable ;;
  esac
}

# Restore decision after the binary swap (issue 808, 25.9.2026): the deploy STOPS an active relay
# before the swap so no process holds the replaced (deleted-but-open) binary -- that open file was
# what made the final `remount,ro` fail "busy" on cam6/cam7 and leave the root read-WRITE. After the
# swap it restores the relay's PREVIOUS state: `start` when it was running or about to run --
# `active`, `reloading`, or `activating` (the unit is Restart=on-failure, so `activating
# (auto-restart)` is a real state: left alone, systemd would relaunch the old inode mid-swap).
# Everything else (inactive / failed / deactivating / unknown) -> `none`, so a deploy never STARTS a
# relay that was not running (the TEST-mode disabled relay stays stopped -- issue 1311). An EMPTY read is
# `unreadable`: refused before the box is touched, never taken for "not running".
bkshading_deploy_restore_action() {  # $1 = `systemctl is-active` output read before the swap
  case "${1:-}" in
    active | activating | reloading) printf '%s\n' start ;;
    '') printf '%s\n' unreadable ;;
    *) printf '%s\n' none ;;
  esac
}

# bkshading_relay_live_program STAGE SHA256 [rest|""] [start] -> the program (root, on the box) that puts the relay
# at STAGE in place. `rest` = the camera link file comes with it (a cambox on a REST pin, issue 1452); `start` = the
# relay has to run afterwards whatever it does now (a camera that brings back one its own run left down); without it
# the relay's former state comes back. Order: read and prove everything, stop an active relay, ONE rw window (a copy
# beside, the rename, sha256 + exec bit), the verified close, the link file, the start. It never remounts a
# read-write root; the link file's own program (only a cambox gets it) leaves every root read-only. It never enables or disables. Nothing starts on a root that did not close or on bytes that are not the
# pinned ones. Exit 0 = all of it; 1 = failed by name, with "nothing was changed" when that is so.
# Seam (tests): BKSHADING_RELAY_ROOT, a prefix of the box's paths.
bkshading_relay_live_program() {
  local link=""
  [ "${3:-}" != rest ] || link="$(bkshading_camera_link_apply_program)" || return 1
  printf '_bkr_stage=%q\n_bkr_want=%q\n_bkr_link=%q\n_bkr_then=%q\n_bkr_unit=%q\n' \
    "${1:?stage required}" "${2:?sha256 required}" "$link" "${4:-}" "$(bkshading_relay_unit_name)"
  # shellcheck disable=SC2016  # remote text: expands on the box
  printf '_bkr_root="${BKSHADING_RELAY_ROOT:-}"\n_bkr_bin="$_bkr_root"%q\n_bkr_opts() { %s; }\n' \
    "$(bkshading_relay_bin_path)" "$(bkshading_deploy_root_opts_cmd)"
  declare -f ro_root_mount_mode bkshading_deploy_sha_match bkshading_deploy_root_remount_action bkshading_deploy_restore_action
  # One function, so a program cut off in transfer runs nothing; no lost ssh ends it inside the window.
  cat <<'PROG'
_bkr_proved() { local s; s="$(sha256sum "$1" 2>/dev/null || true)"; [ "$(bkshading_deploy_sha_match "$_bkr_want" "${s%% *}")" = match ]; }
_bkr_bad=""; _bkr_fail() { echo "FAIL: [issue 1791] $1" >&2; _bkr_bad=1; }
_bkr_refuse() { _bkr_fail "$1; nothing was changed"; exit 1; }
_bkr_main() {
set -euo pipefail
trap '' HUP INT TERM PIPE
mkdir -p "$_bkr_root/run"
_bkr_log="$_bkr_root/run/bkshading-relay-deploy.$$.log"
exec > >(tee -p -a "$_bkr_log") 2> >(tee -p -a "$_bkr_log" >&2)
_bkr_was="$(systemctl is-active "$_bkr_unit" 2>/dev/null || true)"
_bkr_do="$(bkshading_deploy_restore_action "$_bkr_was")"
[ "$_bkr_do" != unreadable ] || _bkr_refuse "could not read the state of $_bkr_unit"
_bkr_mode="$(_bkr_opts || true)"
_bkr_remount="$(bkshading_deploy_root_remount_action "$_bkr_mode")"
[ "$_bkr_remount" != unreadable ] || _bkr_refuse "could not read the root mount options ('$_bkr_mode')"
_bkr_proved "$_bkr_stage" || _bkr_refuse "sha256 mismatch: $_bkr_stage is not the pinned relay"
echo "relay state before the swap: $_bkr_was; root before the swap: ${_bkr_mode%%,*}"
_bkr_do="${_bkr_then:-$_bkr_do}"
if [ "$_bkr_do" = start ] && ! systemctl stop "$_bkr_unit"; then
  systemctl start "$_bkr_unit" || true
  _bkr_refuse "could not stop $_bkr_unit"
fi
if [ "$_bkr_remount" = remount ] && ! mount -o remount,rw /; then
  _bkr_fail "the rw remount was refused; nothing was changed"
elif ! { cp -f "$_bkr_stage" "$_bkr_bin.deploy" && chmod 0755 "$_bkr_bin.deploy" && mv -f "$_bkr_bin.deploy" "$_bkr_bin"; }; then
  rm -f "$_bkr_bin.deploy" || true
  _bkr_fail "the relay could not be put in place, the former one is still there"
elif ! _bkr_proved "$_bkr_bin" || ! [ -x "$_bkr_bin" ]; then
  _bkr_fail "sha256 mismatch or no exec bit after the swap: $_bkr_unit is left STOPPED, deploy it again"
  _bkr_do=none
fi
if [ "$_bkr_remount" = remount ]; then
PROG
  ro_window_close_cmds "issue 1407" "\$(hostname)" \
    "The relay is left STOPPED if it was running: nothing starts on a writable root." \
    "stop that writer, then put the root back read-only until 'findmnt -no OPTIONS /' reads ro and start the relay by hand (never leave a cambox root rw)."
  cat <<'PROG'
fi
if [ -z "$_bkr_bad" ] && [ -n "$_bkr_link" ] && ! bash -c "$_bkr_link"; then
  _bkr_fail "the relay is in place, but the camera link file did not land (above): a REST relay cannot find the camera without it"
  if [ "$_bkr_remount" = remount ] && [ "$(bkshading_deploy_root_remount_action "$(_bkr_opts || true)")" != remount ]; then
    _bkr_fail "the root is not read-only: $_bkr_unit is left STOPPED"
    _bkr_do=none
  fi
fi
if [ "$_bkr_do" = start ]; then
  systemctl reset-failed "$_bkr_unit" 2>/dev/null || true   # a version that died at every start used up the unit's starts
  systemctl start "$_bkr_unit" || _bkr_fail "could not start $_bkr_unit, start it by hand"
fi
[ -z "$_bkr_bad" ] || exit 1
echo "OK: the relay is in place (sha256 $_bkr_want), $([ "$_bkr_do" = start ] && echo "$_bkr_unit started" || echo "$_bkr_unit left stopped, as it was")"
}
_bkr_main </dev/null
PROG
}
