# shellcheck shell=bash
#
# scripts/lib/cambox-intercom-burn.sh -- issue 1566: the E2E burn unit takes production camera-box's
# intercom value. SOURCE-ONLY (no shebang, no strict mode of its own); recording-e2e.sh and
# loopback-e2e.sh (its manual camera-box, through the remote env) source it.
#
# The burn camera-box runs as a TRANSIENT systemd-run unit, so the camera-box.service.d drop-ins never
# reach it. Without this, a camera whose production camera-box runs with CAMERA_BOX_INTERCOM=off (the
# `service` and `off` modes, and cam2 in the rig's TEST direct feed) gets a burn camera-box that opens
# the headset card and UDP 6980 itself: a second intercom next to intercom-cambox on a `service`
# camera, or on the card the rig's direct feed keeps free.
# vstack issue 51: the same holds for the HDMI. On a camera box vdisplay drives it, so the burn gets
# CAMERA_BOX_NO_DISPLAY=1 as well, when the display-owner drop-in is on the box.

if ! declare -F display_owner_dropin_text >/dev/null; then
  # shellcheck source=scripts/lib/display-owner.sh
  . "${BASH_SOURCE[0]%/*}/display-owner.sh"
fi

# cambox_intercom_burn_setenv_resolve_cmd -> REMOTE bash (embedded in the E2E burn deploy's ssh string
# through `$(...)`, the cambox_jxs_burn_setenv_resolve_cmd shape) that sets CAMBOX_INTERCOM_BURN_SETENV
# to `--setenv=CAMERA_BOX_INTERCOM=off` when the LOADED camera-box unit's last CAMERA_BOX_INTERCOM= is
# `off`, else empty (the burn keeps the in-program intercom, as production does). An unreadable unit
# (systemctl fails, or an empty Environment of a unit that is not `loaded`) reads as off: a burn
# without an intercom is safe, two intercoms on one card are not. A LOADED unit with no Environment
# runs camera-box's default (in-program) and so does the burn. Any value other
# than off or none is refused loudly and treated as off. Every statement ends with `;` (the `$(...)`
# trailing-newline gotcha).
cambox_intercom_burn_setenv_resolve_cmd() {
  printf '%s\n' \
    '_cbic_e="$(systemctl show -p Environment --value camera-box 2>/dev/null)" || _cbic_e="__UNREAD__";' \
    '[ -n "$_cbic_e" ] || [ "$(systemctl show -p LoadState --value camera-box 2>/dev/null || true)" = loaded ] || _cbic_e="__UNREAD__";' \
    '_cbic_v="$(printf "%s\n" "$_cbic_e" | tr " " "\n" | tr -d "\"" | awk '"'"'index($0, "CAMERA_BOX_INTERCOM=") == 1 { v = substr($0, 21); f = 1 } END { if (f) print v; else print "__NONE__" }'"'"' || true)";' \
    'case "$_cbic_e/$_cbic_v" in __UNREAD__/*) CAMBOX_INTERCOM_BURN_SETENV="--setenv=CAMERA_BOX_INTERCOM=off"; echo "WARNING: [intercom-burn] $(hostname): the camera-box unit is unreadable -- the burn unit runs WITHOUT the intercom (issue 1566)" >&2;; */__NONE__) CAMBOX_INTERCOM_BURN_SETENV="";; */off) CAMBOX_INTERCOM_BURN_SETENV="--setenv=CAMERA_BOX_INTERCOM=off"; echo "    [intercom-burn] $(hostname): production runs without its own intercom -- so does the burn unit (issue 1566)";; *) CAMBOX_INTERCOM_BURN_SETENV="--setenv=CAMERA_BOX_INTERCOM=off"; echo "WARNING: [intercom-burn] $(hostname): CAMERA_BOX_INTERCOM=$_cbic_v is no known value -- the burn unit runs WITHOUT the intercom (issue 1566)" >&2;; esac;'
  printf '[ ! -e %q ] || CAMBOX_INTERCOM_BURN_SETENV="${CAMBOX_INTERCOM_BURN_SETENV:+$CAMBOX_INTERCOM_BURN_SETENV }--setenv=CAMERA_BOX_NO_DISPLAY=1";\n' \
    "$DISPLAY_OWNER_DROPIN"
}
