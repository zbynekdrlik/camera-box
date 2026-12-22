# shellcheck shell=bash
# airuleset:script-ok source-only lib (functions + constants only): strict mode would leak into the
# sourcing shell; the on-box callers run under their own `set -euo pipefail`.
#
# scripts/lib/cambox-state.sh -- issue 1602: the persistent place for a service's on/off on a camera box.
# The root is read-only and /var/lib is on it, so a unit with DynamicUser= + StateDirectory=<name> cannot
# start there (systemd: "Failed to set up special execution directory", 238). cambox-state.service mounts a
# directory of the one writable disk, the cambox-journal partition (scripts/lib/log-diet.sh), over
# /var/lib/private, where systemd keeps the state of a dynamic user; the link /var/lib/<name>, which systemd
# cannot make on a read-only root, is made once here. StateDirectory= then works as the unit asks and
# systemd gives the files to the unit's current user at every start (proved live on PP cam7, 15.12.2026).
# Without that partition (an old or a broken one) the place is a tmpfs: the services still run, an off is
# then forgotten at a reboot and verify-device says so. That is why this is a unit, not an fstab line: the
# intercom must never stay silent because of the journal's disk.
# A service's drop-in carries Wants= and After= of CAMBOX_STATE_UNIT. Tests: tests/python/test_cambox_state_1602.py.

CAMBOX_STATE_SRC="/var/log/journal/.service-state"
CAMBOX_STATE_DIR="/var/lib/private"
CAMBOX_STATE_UNIT="cambox-state.service"

# cambox_state_unit_content -> the whole unit (a writer adds one newline). The journal's directory is setgid
# systemd-journal, so the new directory is given back to root:root: systemd refuses any other owner (238).
cambox_state_unit_content() {
  printf '%s\n' \
    "# issue 1602: where the services of this camera keep their on/off (scripts/lib/cambox-state.sh)." \
    "[Unit]" \
    "Description=Persistent place for the on/off of the camera services" \
    "Wants=var-log-journal.mount" \
    "After=var-log-journal.mount local-fs.target" \
    "" \
    "[Service]" \
    "Type=oneshot" \
    "RemainAfterExit=yes"
  printf '%s' "ExecStart=/bin/sh -c 'mountpoint -q ${CAMBOX_STATE_DIR} && exit 0; findmnt -n -t ext4 /var/log/journal >/dev/null && { [ -d ${CAMBOX_STATE_SRC} ] || mkdir -m 0700 ${CAMBOX_STATE_SRC}; } && chown 0:0 ${CAMBOX_STATE_SRC} && chmod 00700 ${CAMBOX_STATE_SRC} && mount --bind ${CAMBOX_STATE_SRC} ${CAMBOX_STATE_DIR} && exit 0; echo \"no persistent partition: an off is forgotten at the next boot\" >&2; exec mount -t tmpfs -o mode=0700,size=1M,nosuid,nodev tmpfs ${CAMBOX_STATE_DIR}'"
}

# cambox_state_place FSROOT -> with the root WRITABLE: the unit and the mount point. Enough for a service that runs
# as root and names its own file under CAMBOX_STATE_DIR (vdisplay); systemd undoes a link into private/ for such a
# unit's StateDirectory=, which a read-only root refuses.
cambox_state_place() {
  local fs="${1-}" unit
  unit="$fs/etc/systemd/system/$CAMBOX_STATE_UNIT"
  mkdir -p "${unit%/*}" "$fs/var/lib" || return 1
  cambox_state_unit_content >"$unit.new" && echo >>"$unit.new" && chmod 0644 "$unit.new" && mv -f "$unit.new" "$unit" || return 1
  [ -d "$fs$CAMBOX_STATE_DIR" ] || mkdir -m 0700 "$fs$CAMBOX_STATE_DIR"
}

# cambox_state_place_ok FSROOT -> rc 0 when both are there as this tree writes them.
cambox_state_place_ok() {
  [ -d "${1-}$CAMBOX_STATE_DIR" ] \
    && [ "$(cat "${1-}/etc/systemd/system/$CAMBOX_STATE_UNIT" 2>/dev/null)" = "$(cambox_state_unit_content)" ]
}

# cambox_state_write FSROOT SERVICE -> cambox_state_place and SERVICE's link (a unit with DynamicUser=).
# rc 1 + the reason when /var/lib/SERVICE is something else (a real directory is never replaced).
cambox_state_write() {
  local fs="${1-}" svc="${2:?service required}" link
  link="$fs/var/lib/$svc"
  cambox_state_place "$fs" || return 1
  if [ -L "$link" ] && [ "$(readlink "$link")" = "private/$svc" ]; then return 0; fi
  if [ -e "$link" ] || [ -L "$link" ]; then
    echo "cambox-state: $link exists and is not the link to private/$svc (issue 1602)" >&2
    return 1
  fi
  ln -s "private/$svc" "$link"
}

# cambox_state_defs -> the code an on-box program needs to call cambox_state_write.
cambox_state_defs() {
  printf 'CAMBOX_STATE_SRC=%q\nCAMBOX_STATE_DIR=%q\nCAMBOX_STATE_UNIT=%q\n' \
    "$CAMBOX_STATE_SRC" "$CAMBOX_STATE_DIR" "$CAMBOX_STATE_UNIT"
  declare -f cambox_state_unit_content cambox_state_place cambox_state_place_ok cambox_state_write
}

# cambox_state_gather_snippet SERVICE -> remote read-only text: "STATE <fstype|none> <link target|none>".
cambox_state_gather_snippet() {
  printf '%s' "echo \"STATE \$(findmnt -no FSTYPE $CAMBOX_STATE_DIR 2>/dev/null || echo none) \$(readlink /var/lib/$1 2>/dev/null || echo none)\"; "
}

# cambox_state_verdict BLOCK SERVICE -> ok | one reason line.
cambox_state_verdict() {
  local fstype link
  read -r fstype link <<<"$(printf '%s\n' "$1" | sed -n 's/^STATE //p' | head -n 1)"
  if [ "${fstype:-none}" != ext4 ]; then
    echo "$CAMBOX_STATE_DIR is not on the persistent partition (fstype '${fstype:-none}'): $2 forgets an off at a reboot (issue 1602)"
  elif [ "$link" != "private/$2" ]; then
    echo "/var/lib/$2 is '${link:-none}', not the link to private/$2: systemd cannot set up its StateDirectory on the read-only root (issue 1602)"
  else
    echo ok
  fi
}

# --- issue 1643 (vstack issue 126): vcapture's own settings ------------------------------------------------
# vcapture (v1.9.25 on) keeps what PUT :8896/api/config sets in /var/lib/private/vcapture/config.json. Its unit is
# ProtectSystem=strict, so the drop-in state.conf opens the place (`-`: a box without it still starts), and orders
# the start after the mount: a vcapture started before it would miss the saved config and use the drop-in's target.
vcapture_state_dropin_text() {
  printf '%s\n' \
    '# camera-box issue 1643 (vstack issue 126): vcapture keeps its settings on the persistent partition' \
    '[Unit]' "Wants=$CAMBOX_STATE_UNIT" "After=$CAMBOX_STATE_UNIT" \
    '[Service]' "ReadWritePaths=-$CAMBOX_STATE_DIR"
}

# vcapture_state_dropin_cmds -> a bash snippet, run as root on a WRITABLE root (the shape of
# vcapture_core_dropin_cmds): the state place and the drop-in, a reload only on a change, nothing on a root without
# vcapture.service. rc != 0 = the write failed. Seam: VCAPTURE_STATE_ROOT = a root prefix (the test's fake box).
vcapture_state_dropin_cmds() {
  cambox_state_defs
  printf '_vs_want=%q\n' "$(vcapture_state_dropin_text)"
  cat <<'EOS'
_vs_root="${VCAPTURE_STATE_ROOT:-}"; _vs_d="$_vs_root/etc/systemd/system/vcapture.service.d"; _vs_new=""
if [ -e "${_vs_d%.d}" ]; then
  if ! cambox_state_place_ok "$_vs_root"; then cambox_state_place "$_vs_root" || exit 1; _vs_new=1; fi
  if [ "$(cat "$_vs_d/state.conf" 2>/dev/null)" != "$_vs_want" ]; then
    mkdir -p "$_vs_d" || exit 1
    printf '%s\n' "$_vs_want" > "$_vs_d/state.conf.tmp" || exit 1
    mv -f "$_vs_d/state.conf.tmp" "$_vs_d/state.conf" || exit 1
    echo "vcapture-state: wrote vcapture.service.d/state.conf (issue 1643)"; _vs_new=1
  fi
  if [ -n "$_vs_new" ]; then systemctl daemon-reload || exit 1; fi
fi
EOS
}

# vcapture_state_gather_snippet -> remote read-only text: "VSTATE <fstype under the saved config|none> <1|0>", 1 = the
# LOADED unit may write there (state.conf). vcapture_state_verdict BLOCK -> ok | one reason line.
vcapture_state_gather_snippet() {
  cat <<'EOS'
_vs_w=0; case " $(systemctl show -p ReadWritePaths --value vcapture 2>/dev/null || true) " in *" -/var/lib/private "* | *" /var/lib/private "*) _vs_w=1 ;; esac
echo "VSTATE $(findmnt -no FSTYPE /var/lib/private 2>/dev/null || echo none) $_vs_w";
EOS
}
vcapture_state_verdict() {
  local fstype writable
  read -r fstype writable <<<"$(printf '%s\n' "$1" | sed -n 's/^VSTATE //p' | head -n 1)"
  if [ "${fstype:-none}" != ext4 ]; then
    echo "$CAMBOX_STATE_DIR is not on the persistent partition (fstype '${fstype:-none}'): vcapture forgets a saved config at a reboot"
  elif [ "$writable" != 1 ]; then
    echo "vcapture.service may not write $CAMBOX_STATE_DIR (no state.conf loaded): it cannot save a config"
  else
    echo ok
  fi
}
