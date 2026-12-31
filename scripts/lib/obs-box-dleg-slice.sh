#!/usr/bin/env bash
# airuleset:script-ok source-only lib (constants + functions, no top-level statements); strict mode here
# would leak into the CALLER's shell, the sibling scripts/lib/*.sh convention.
#
# scripts/lib/obs-box-dleg-slice.sh -- issue 1640 (dstack issue 629, owner 18.12.2026: no program other
# than an approved one uses the Dante VLAN). dstack's leg filter lets a program send on the Dante leg only
# from `dleg.slice`. On a Linux OBS box that is intercom-hub + dsync (system) and OBS + dtray (the desktop
# user's). OBS, dtray and dsync name it in their own unit; the hub's unit comes from the pinned intercom
# release, so it gets a drop-in. No AllowedCPUs on the slice: the cores come from each program's own
# affinity (strih-cpu-map.md), and app.slice / system.slice carry no limit that would be lost.

OBS_BOX_DLEG_SLICE="dleg.slice"
OBS_BOX_DLEG_DROPIN="40-dleg-slice.conf"

# obs_box_dleg_hub_dropin_install DIR -> writes the hub's drop-in; the caller reloads systemd.
obs_box_dleg_hub_dropin_install() {
  local dir="${1:?drop-in dir required}"
  install -d -m 0755 "$dir" || return 1
  printf '# issue 1640: approved on the Dante leg (dstack issue 629)\n[Service]\nSlice=%s\n' "$OBS_BOX_DLEG_SLICE" \
    > "${dir}/${OBS_BOX_DLEG_DROPIN}" || return 1
  chmod 0644 "${dir}/${OBS_BOX_DLEG_DROPIN}"
}

# obs_box_dleg_weight ROLE -> the CPUWeight of dleg.slice on a box of that role, or `none` (systemd's 100). issues 1710 +
# 1775: the slice is a group beside system.slice, so on a strih the hub shared CPU 0 evenly with RustDesk's polling: 49
# lines of late Dante passes in ten minutes on strih-pp, none with 1000 (owner's yes, 27.12.2026), and holes of 50 ms a
# few times a day on strih-snv (owner's yes, 31.12.2026: one setup for both venues).
obs_box_dleg_weight() {
  case "${1:?role required}" in strih) echo 1000 ;; *) echo none ;; esac
}

# obs_box_dleg_weight_install ROLE [DIR] -> writes the slice's drop-in, or takes ours away; the caller reloads systemd.
obs_box_dleg_weight_install() {
  local w dir="${2:-/etc/systemd/system/${OBS_BOX_DLEG_SLICE}.d}" f
  w="$(obs_box_dleg_weight "$1")" || return 1
  f="${dir}/50-cpu-weight.conf"
  [ "$w" != none ] || { rm -f "$f"; return; }
  install -d -m 0755 "$dir" || return 1
  printf '# issue 1710: the Dante programs before the rest of the box\n[Slice]\nCPUWeight=%s\n' "$w" > "$f" || return 1
  chmod 0644 "$f"
}

# obs_box_dleg_verdict UNIT SHOW -> `OK|..` / `NOTE|..` / `FAIL|..` / `ABSENT|..` from the text of
# `systemctl show -p LoadState,ActiveState,Slice,ControlGroup UNIT`. Slice is what the unit asks for,
# ControlGroup where it runs: they differ until the service restarts. Unreadable = FAIL. Pure.
obs_box_dleg_verdict() {
  local unit="$1" show="$2" load active slice group
  load="$(sed -n 's/^LoadState=//p' <<<"$show")"
  active="$(sed -n 's/^ActiveState=//p' <<<"$show")"
  slice="$(sed -n 's/^Slice=//p' <<<"$show")"
  group="$(sed -n 's/^ControlGroup=//p' <<<"$show")"
  case "$load" in
    loaded) ;;
    not-found) printf 'ABSENT|%s is not on this box\n' "$unit"; return 0 ;;
    *) printf 'FAIL|%s could not be read (LoadState=%s)\n' "$unit" "${load:-?}"; return 0 ;;
  esac
  if [ "$slice" != "$OBS_BOX_DLEG_SLICE" ]; then
    printf 'FAIL|%s asks for %s, not %s: the Dante leg filter would refuse it -- re-run setup-strih.sh\n' "$unit" "${slice:-no slice}" "$OBS_BOX_DLEG_SLICE"
  elif [ "$active" != active ]; then
    printf 'OK|%s is set to %s (%s now)\n' "$unit" "$OBS_BOX_DLEG_SLICE" "${active:-unread}"
  elif [[ "$group" == */"$OBS_BOX_DLEG_SLICE"/* ]]; then
    printf 'OK|%s runs in %s\n' "$unit" "$OBS_BOX_DLEG_SLICE"
  else
    printf 'NOTE|%s still runs in %s; it moves to %s at its next restart\n' "$unit" "${group:-an unread group}" "$OBS_BOX_DLEG_SLICE"
  fi
}

# obs_box_dleg_grade_report DESKTOP_USER [ROLE] -> verify-strih: one ok/bad/note row per program, and one for the
# slice's live weight on a box that has one. Always rc 0.
obs_box_dleg_grade_report() {
  local user="${1:?desktop user required}" unit row show q=(show -p LoadState -p ActiveState -p Slice -p ControlGroup)
  for unit in intercom-hub dsync strih-obs dtray; do
    case "$unit" in
      strih-obs | dtray) show="$(strih_session_apps_user_systemctl "$user" "${q[@]}" "${unit}.service" 2>/dev/null || true)" ;;
      *) show="$(systemctl "${q[@]}" "${unit}.service" 2>/dev/null || true)" ;;
    esac
    row="$(obs_box_dleg_verdict "$unit" "$show")"
    case "${row%%|*}" in
      OK) ok "(dleg) ${row#*|}" ;;
      FAIL) bad "(dleg) ${row#*|}" ;;
      *) note "(dleg) ${row#*|}" ;;
    esac
  done
  [ -n "${2:-}" ] || return 0
  row="$(obs_box_dleg_weight "$2")"
  [ "$row" != none ] || return 0
  show="$(systemctl show -p CPUWeight --value "$OBS_BOX_DLEG_SLICE" 2>/dev/null || true)"
  if [ "$show" = "$row" ]; then ok "(dleg) ${OBS_BOX_DLEG_SLICE} CPUWeight=${row}"
  else bad "(dleg) ${OBS_BOX_DLEG_SLICE} CPUWeight is ${show:-unread}, not ${row} (issue 1710) -- re-run setup-strih.sh"; fi
}
