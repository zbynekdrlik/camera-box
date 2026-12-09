#!/usr/bin/env bash
# airuleset:script-ok source-only lib (functions only) -- sourcing runs in the CALLER's shell, so strict mode here
# would leak into it.
#
# scripts/lib/dante-device-rename.sh -- issue 1570: the command lines of scripts/dante_device_rename.py for ONE
# box, generated from its facts (never typed by hand). The old name is `<role>-obs` (what dev before issue 1570
# rendered for every box), the new one the box's program device (strih_dante_input_device: `<box>-obs` on all
# four boxes since the SNV line of issue 1570); the TOML must carry
# the facts' ports, network_rate and named terms, so a file of another shape is refused on the box.
#
#   dante_device_rename_cmd BOX PART [ACTION]   PART home|system, ACTION plan (default) | apply | back | back-apply
#       -> the command, one line, shell-quoted (the program copied to the box as DANTE_DEVICE_RENAME_BIN,
#          default ./dante_device_rename.py; setup-strih does not install it and must not run on these boxes); rc 1 + a stderr line when BOX has nothing to rename (its name is
#          still `<role>-obs` in its facts: no box since the SNV line) or its facts do not load. Prints it, runs nothing.

_DANTE_DEVICE_RENAME_LIB="${BASH_SOURCE[0]%/*}"
command -v strih_dante_input_device >/dev/null 2>&1 || . "${_DANTE_DEVICE_RENAME_LIB}/strih-provision.sh"

dante_device_rename_cmd() {
  local box="${1-}" part="${2-}" action="${3:-plan}" old new user line ports terms arc cmc flows
  local -a cmd=()
  case "$part" in home | system) ;; *) echo "dante-device-rename: PART must be home or system" >&2; return 1 ;; esac
  strih_box_load "$box" >/dev/null || return 1
  new="$(strih_dante_input_device)" || return 1
  old="$(strih_box_role)-obs"
  [ "$old" != "$new" ] || { echo "dante-device-rename: ${box}'s program device is still ${new}: nothing to rename" >&2; return 1; }
  user="${STRIH_LX_USER:-newlevel}"
  [ "$part" = home ] || cmd=(sudo)
  cmd+=(python3 "${DANTE_DEVICE_RENAME_BIN:-./dante_device_rename.py}" --part "$part" --host "$(strih_lx_hostname)" --old "$old"
    --new "$new" --obs-user "$user")
  # rendered first, each read checked: a failed facts read never passes a shorter --expect list
  ports="$(strih_dante_input_ports "$(strih_lx_dante_devices)" "$new")" || return 1
  terms="$(strih_dante_input_terms_toml)" || return 1
  read -r arc cmc flows <<<"$ports"
  [ -n "$flows" ] || { echo "dante-device-rename: ${box}'s ports of ${new} cannot be read" >&2; return 1; }
  while IFS= read -r line; do
    [ -z "$line" ] || cmd+=(--expect "$line")
  done <<<"arc_port = ${arc}"$'\n'"cmc_port = ${cmc}"$'\n'"flows_port = ${flows}"$'\n'"network_rate = ${STRIH_DANTE_INPUT_NETWORK_RATE}"$'\n'"${terms}"
  case "$action" in
    plan) ;; apply) cmd+=(--apply) ;; back) cmd+=(--back) ;; back-apply) cmd+=(--back --apply) ;;
    *) echo "dante-device-rename: ACTION must be plan, apply, back or back-apply" >&2; return 1 ;;
  esac
  printf '%q ' "${cmd[@]}" | sed 's/ $//'
  echo
}
