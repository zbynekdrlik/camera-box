#!/usr/bin/env bash
# airuleset:script-ok source-only lib (pure functions + the on-box program builder; the only top-level statements are
# the guarded sources) -- sourcing runs in the CALLER's shell, so strict mode here would leak.
#
# scripts/lib/mediabox-ro-root.sh -- issue 1615: the read-only root of a plain media box (the first:
# mediabox-besiedka-snv), the cameras' way: root `ro` in fstab, /var/log, /var/tmp, /var/cache and /var/spool in
# memory (scripts/lib/ro-root.sh), what a service must keep on the journal partition (scripts/mediabox-keep.sh).
# The CLI is scripts/mediabox-ro-root.sh. Everything counts from the next boot: --apply restarts nothing.
# Tests: tests/python/test_mediabox_ro_root_1615.py.

if ! declare -F ro_root_tmpfs_line >/dev/null; then
  # shellcheck source=scripts/lib/ro-root.sh
  . "${BASH_SOURCE[0]%/*}/ro-root.sh"
fi
if ! declare -F ro_window_lazy_defs >/dev/null; then
  # shellcheck source=scripts/lib/ro-window.sh
  . "${BASH_SOURCE[0]%/*}/ro-window.sh"
fi

# mediabox_keep_dirs SERVICES -> the directories the declared services write to, one per line; a service this list
# does not know is named on stderr, rc 1: nobody has read yet what it writes.
mediabox_keep_dirs() {
  local s rc=0
  for s in ${1-}; do
    case "$s" in
      vdisplay) printf '%s\n' /etc/vstack /var/lib/vdisplay ;;
      dlisten) printf '%s\n' /var/lib/dlisten ;;
      dsync | mediabox-status) ;;   # dsync writes no state, the machine service keeps its own in memory
      *) echo "mediabox-ro-root: what does '$s' write? Add it to mediabox_keep_dirs first (issue 1615)" >&2; rc=1 ;;
    esac
  done
  return "$rc"
}

# mediabox_ro_masked_boot_units -> Ubuntu 26.04's units that write to the root at every boot and fail on a read-only
# one: grub's "the boot was good" flag (its menu waits 0 s either way) and networkd's own state directory.
mediabox_ro_masked_boot_units() { printf '%s\n' grub2-common.service systemd-networkd-persistent-storage.service; }

# mediabox_ro_fstab < fstab -> the same fstab with the root line `ro` and the in-memory directories added when no line
# mounts them. /tmp stays systemd's tmp.mount (the program refuses a box whose /tmp is on the disk). rc 1 when there is not exactly one root line or no journal partition.
mediabox_ro_fstab() {
  local line p dev mp type rest roots=0 journal=0 have=" " out=""
  while IFS= read -r line || [ -n "$line" ]; do
    case "$line" in
      '' | '#'*) ;;
      *)
        read -r dev mp type _ rest <<<"$line"
        have="$have$mp "
        [ "$mp" != /var/log/journal ] || journal=1
        if [ "$mp" = / ]; then
          roots=$((roots + 1))
          line="$dev / $type ro ${rest:-0 1}"
        fi ;;
    esac
    out="$out$line"$'\n'
  done
  [ "$roots" = 1 ] || { echo "mediabox-ro-root: fstab has $roots root lines" >&2; return 1; }
  [ "$journal" = 1 ] || { echo "mediabox-ro-root: fstab mounts no journal partition: nothing could be kept" >&2; return 1; }
  for p in /var/log /var/tmp /var/cache /var/spool; do
    case "$have" in *" $p "*) ;; *) out="$out$(ro_root_tmpfs_line "$p")"$'\n' ;; esac
  done
  printf '%s' "$out"
}

# mediabox_ro_root_program MODE NAME SERVICES ROOT -> the on-box program (bash, as root); MODE = apply | verify. ROOT
# is this tree (the keep script and its unit travel inside the program).
mediabox_ro_root_program() {
  local mode="$1" name="$2" services="$3" root="$4" dirs keep unit
  dirs="$(mediabox_keep_dirs "$services")" || return 1
  keep="$(cat "$root/scripts/mediabox-keep.sh")" && unit="$(cat "$root/systemd/mediabox-keep.service")" || return 1
  printf '_mr_main() {\nset -euo pipefail\n'
  printf '%s=%q\n' _mr_mode "$mode" _mr_name "$name" _mr_services "$services" _mr_dirs "$dirs" _mr_keep "$keep" _mr_unit "$unit" \
    _mr_lr "/etc/systemd/system/$(ro_root_logrotate_dropin_relpath)"
  printf '_mr_r=%q\n' "${MEDIABOX_RO_ROOT_PREFIX:-}"
  declare -f ro_root_mount_mode ro_root_tmpfs_line ro_root_logrotate_state_file ro_root_logrotate_dropin_service \
    ro_root_logrotate_dropin_content ro_root_masked_apt_units mediabox_ro_masked_boot_units mediabox_ro_fstab
  ro_window_lazy_defs "issue 1615" "\$(hostname)" "The files are written." "find the writer above, stop it, remount ro"
  cat <<'PROG'
fail() { echo "FAIL: [issue 1615] $*" >&2; exit 1; }
trap rw_end EXIT
[ "$(id -u)" = 0 ] || fail "run as root on $_mr_name"
RW_ROOT="$(ro_root_mount_mode "$(findmnt -no OPTIONS / 2>/dev/null || true)")"
case "$RW_ROOT" in ro | rw) ;; *) fail "the root of $_mr_name reads neither ro nor rw" ;; esac
[ ! -e "$_mr_r/etc/systemd/system/vcapture.service" ] || fail "$_mr_name is a camera box: setup-device.sh owns its disk"
[ "$(findmnt -no FSTYPE /tmp 2>/dev/null || true)" = tmpfs ] \
  || fail "/tmp of $_mr_name is not in memory: on a read-only root nothing could write there -- nothing was written"
_mr_changed=""
_mr_put() {   # PATH MODE TEXT: temp file + rename, only when it differs
  if [ "$(cat "$_mr_r$1" 2>/dev/null)" = "$3" ]; then return 0; fi
  _mr_changed="$_mr_changed ${1##*/}"
  [ "$_mr_mode" = apply ] || return 0
  rw_open
  mkdir -p "$_mr_r${1%/*}"
  printf '%s\n' "$3" >"$_mr_r$1.new" && chmod "$2" "$_mr_r$1.new" && sync -f "$_mr_r$1.new" && mv -f "$_mr_r$1.new" "$_mr_r$1" \
    || fail "writing $1 failed"
}
# the fstab is last: a run that dies before it changes nothing at the next boot
_mr_new="$(mediabox_ro_fstab <"$_mr_r/etc/fstab")" || fail "the fstab of $_mr_name cannot be changed (above); nothing was written"
for _mr_d in $_mr_dirs; do
  [ -d "$_mr_r$_mr_d" ] && continue
  _mr_changed="$_mr_changed $_mr_d"
  [ "$_mr_mode" != apply ] || { rw_open; mkdir -p "$_mr_r$_mr_d"; }
done
_mr_put /etc/mediabox/keep-dirs 0644 "$_mr_dirs"
_mr_put /usr/local/sbin/mediabox-keep 0755 "$_mr_keep"
_mr_put /etc/systemd/system/mediabox-keep.service 0644 "$_mr_unit"
_mr_put "$_mr_lr" 0644 "$(ro_root_logrotate_dropin_content)"
for _mr_u in $(ro_root_masked_apt_units) $(mediabox_ro_masked_boot_units); do
  [ "$(systemctl is-enabled "$_mr_u" 2>/dev/null || true)" != masked ] || continue
  _mr_changed="$_mr_changed $_mr_u"
  [ "$_mr_mode" = apply ] || continue
  rw_open
  systemctl mask --no-reload "$_mr_u" || fail "systemctl mask $_mr_u failed"
done
if ! systemctl is-enabled --quiet mediabox-keep.service 2>/dev/null; then
  _mr_changed="$_mr_changed enabled"
  if [ "$_mr_mode" = apply ]; then
    rw_open
    systemctl enable mediabox-keep.service || fail "systemctl enable mediabox-keep failed"
  fi
fi
_mr_put /etc/fstab 0644 "$_mr_new"
rw_close
_mr_changed="${_mr_changed# }"
if [ "$_mr_mode" = apply ]; then
  [ -z "$_mr_changed" ] || systemctl daemon-reload || fail "systemctl daemon-reload failed"
  echo "RESULT-BOX: changed=${_mr_changed:-none}"
  [ "$RW_ROOT" = ro ] || echo "NOTE: the root of $_mr_name is writable until its next boot"
  return 0
fi
_mr_bad=0
_mr_row() { if [ "$1" = ok ]; then echo "OK: $2"; else echo "FAIL: [issue 1615] $2" >&2; _mr_bad=$((_mr_bad + 1)); fi; }
if [ -z "$_mr_changed" ]; then _mr_row ok "the files are this tree's"; else _mr_row bad "not as this tree writes it: $_mr_changed"; fi
if [ "$RW_ROOT" = ro ]; then _mr_row ok "the root is read-only"; else _mr_row bad "the root is writable"; fi
for _mr_d in $_mr_dirs; do
  if [ "$(findmnt -no FSTYPE "$_mr_d" 2>/dev/null || true)" = ext4 ]; then _mr_row ok "$_mr_d is kept on the journal partition"
  else _mr_row bad "$_mr_d is not on the journal partition: what its service writes is lost or refused"; fi
done
for _mr_u in $_mr_services; do
  if systemctl is-active --quiet "$_mr_u.service" 2>/dev/null; then _mr_row ok "$_mr_u runs"; else _mr_row bad "$_mr_u does not run"; fi
done
[ "$_mr_bad" = 0 ] || fail "$_mr_bad check(s) failed on $_mr_name"
echo "RESULT-BOX: verify ok"
}
_mr_main </dev/null
PROG
}
