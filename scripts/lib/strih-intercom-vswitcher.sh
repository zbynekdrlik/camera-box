#!/usr/bin/env bash
# airuleset:script-ok source-only lib (functions only) -- the scripts/lib/*.sh convention: sourcing runs in the
# CALLER's shell, so strict mode here would leak into it.
#
# scripts/lib/strih-intercom-vswitcher.sh -- issue 1658: from v1.9.78 on the intercom hub takes the phones' picture
# from vswitcher (through its own program intercom-picture) and has none from OBS. A strih changes between the two
# with strih-cutter, also back, so this hub lies BESIDE the one of scripts/intercom-release.pin:
#   /usr/local/lib/intercom-vswitcher/<tag>/   intercom-hub + intercom.toml of scripts/intercom-vswitcher-release.pin
#   /usr/local/lib/intercom-vswitcher/hub.conf the drop-in that strih-cutter copies to
#                                              intercom-hub.service.d/60-vswitcher.conf while vswitcher cuts
#   /usr/local/bin/intercom-picture + intercom-picture.service (+ its cores), not enabled here
# setup-strih step 16o installs it on a box with vswitcher and touches the hub only when it runs with vswitcher.
# Seams (tests): STRIH_VSWITCHER_ROOT (a prefix of every path written), STRIH_INTERCOM_VSWITCHER_PIN_FILE and the
# ones of strih-intercom-release.sh. Tests: tests/python/test_intercom_vswitcher_1658.py, test_strih_cutter_1656.py.

STRIH_INTERCOM_VSWITCHER_LIB=/usr/local/lib/intercom-vswitcher
STRIH_INTERCOM_VSWITCHER_LIVE=/etc/systemd/system/intercom-hub.service.d/60-vswitcher.conf

_strih_intercom_vswitcher_pin() { printf '%s' "${STRIH_INTERCOM_VSWITCHER_PIN_FILE:-${1%/}/scripts/intercom-vswitcher-release.pin}"; }

# strih_intercom_vswitcher_pin_env CUTTER ROOT -> the pin file the running hub is graded against while CUTTER cuts:
# this one for vswitcher, nothing (= the lib's own scripts/intercom-release.pin) for obs.
strih_intercom_vswitcher_pin_env() { [ "${1-}" != vswitcher ] || _strih_intercom_vswitcher_pin "${2:?tree required}"; }

# strih_intercom_vswitcher_conf_text TAG -> the drop-in that runs the hub of TAG.
strih_intercom_vswitcher_conf_text() {
  local d="${STRIH_INTERCOM_VSWITCHER_LIB}/${1:?tag required}"
  printf '%s\n' "# camera-box issue 1658: written by strih-cutter while vswitcher cuts" "[Service]" "ExecStart=" \
    "ExecStart=${d}/intercom-hub --config ${d}/intercom.toml" "SupplementaryGroups=video"
}

# strih_intercom_vswitcher_install ROOT -> rc 1 + a stderr line on the first failure. The release is proved and its hub
# has loaded the box's TOML before anything of the installed one changes.
strih_intercom_vswitcher_install() {
  local root="${1:?tree required}" fs="${STRIH_VSWITCHER_ROOT:-}" own host pin tag dir lib toml why d src dst mode changed=""
  host="$(strih_vswitcher_host)" || return 1
  [ "$host" != none ] || { echo "  no hub for vswitcher on this box (STRIH_VSWITCHER_HOST none)"; return 0; }
  pin="$(_strih_intercom_vswitcher_pin "$root")" own="$(id -un):$(id -gn)" lib="${fs}${STRIH_INTERCOM_VSWITCHER_LIB}"
  tag="$(STRIH_INTERCOM_PIN_FILE="$pin" strih_intercom_pin_tag "$root")" || return 1
  dir="$(STRIH_INTERCOM_PIN_FILE="$pin" strih_intercom_release_ensure "$root")" || return 1
  toml="${dir}/$(strih_lx_intercom_config)" || return 1
  [ -s "${dir}/intercom-picture" ] && [ -s "${dir}/intercom-picture.service" ] \
    || { echo "intercom for vswitcher: ${tag} has no intercom-picture (issue 1658)" >&2; return 1; }
  why="$(timeout 15 "${dir}/intercom-hub" --check-config --config "$toml" 2>&1)" \
    || { echo "intercom for vswitcher: the hub ${tag} does not load ${toml}: $(strih_intercom_hub_refusal_line "$why")" >&2; return 1; }
  install -d -m 0755 "$lib/$tag" "$fs/usr/local/bin" "$fs/etc/systemd/system/intercom-picture.service.d" || return 1
  # renamed into place: a running program keeps its old file
  for d in "intercom-hub:$lib/$tag/intercom-hub:0755" "${toml##*/}:$lib/$tag/intercom.toml:0644" \
    "intercom-picture:$fs/usr/local/bin/intercom-picture:0755" \
    "intercom-picture.service:$fs/etc/systemd/system/intercom-picture.service:0644"; do
    IFS=: read -r src dst mode <<<"$d"
    cmp -s "$dir/$src" "$dst" && continue
    install -m "$mode" "$dir/$src" "$dst.new" && mv -f "$dst.new" "$dst" \
      || { rm -f "$dst.new"; echo "intercom for vswitcher: ${dst} could not be written" >&2; return 1; }
    changed=1
  done
  obs_box_write_if_changed_rendered "$fs/etc/systemd/system/intercom-picture.service.d/10-camera-box.conf" 0644 "$own" \
    "intercom for vswitcher" strih_vswitcher_dropin_text intercom-picture.service || return 1
  obs_box_write_if_changed_rendered "$lib/hub.conf" 0644 "$own" "intercom for vswitcher" strih_intercom_vswitcher_conf_text "$tag" || return 1
  if [ -e "${fs}${STRIH_INTERCOM_VSWITCHER_LIVE}" ] && ! cmp -s "$lib/hub.conf" "${fs}${STRIH_INTERCOM_VSWITCHER_LIVE}"; then
    install -m 0644 "$lib/hub.conf" "${fs}${STRIH_INTERCOM_VSWITCHER_LIVE}" || return 1
    changed=1
  fi
  systemctl daemon-reload || return 1
  if [ -n "$changed" ] && [ -e "${fs}${STRIH_INTERCOM_VSWITCHER_LIVE}" ]; then
    systemctl try-restart intercom-hub.service intercom-picture.service || return 1
    echo "  vswitcher cuts: the hub and intercom-picture restarted on ${tag}"
  fi
  for d in "$lib"/v*/; do
    [ -d "$d" ] && [ "${d%/}" != "$lib/$tag" ] || continue
    rm -rf "${d%/}" && echo "  removed the older ${d%/}"
  done
  echo "  the hub ${tag} for vswitcher lies ready; which hub runs was not changed"
}

# strih_intercom_vswitcher_grade_row ROOT -> one `OK|FAIL|NOTE|text` line. Always rc 0.
strih_intercom_vswitcher_grade_row() {
  local root="$1" fs="${STRIH_VSWITCHER_ROOT:-}" host tag lib bad="" have
  host="$(strih_vswitcher_host 2>/dev/null)" || { echo "FAIL|(intercom-vswitcher) the box facts are unreadable"; return 0; }
  [ "$host" != none ] || { echo "NOTE|(intercom-vswitcher) no vswitcher on this box"; return 0; }
  tag="$(STRIH_INTERCOM_PIN_FILE="$(_strih_intercom_vswitcher_pin "$root")" strih_intercom_pin_tag "$root" 2>/dev/null)" \
    || { echo "FAIL|(intercom-vswitcher) the pin is unreadable"; return 0; }
  lib="${fs}${STRIH_INTERCOM_VSWITCHER_LIB}"
  have="$(_strih_hub_version "$lib/$tag/intercom-hub")"
  [ "v$have" = "$tag" ] || bad="$bad hub '${have:-none}'"
  [ -s "$lib/$tag/intercom.toml" ] || bad="$bad intercom.toml"
  [ "$(cat "$lib/hub.conf" 2>/dev/null)" = "$(strih_intercom_vswitcher_conf_text "$tag")" ] || bad="$bad hub.conf"
  [ -x "$fs/usr/local/bin/intercom-picture" ] && [ -s "$fs/etc/systemd/system/intercom-picture.service" ] || bad="$bad intercom-picture"
  if [ -e "${fs}${STRIH_INTERCOM_VSWITCHER_LIVE}" ]; then cmp -s "$lib/hub.conf" "${fs}${STRIH_INTERCOM_VSWITCHER_LIVE}" || bad="$bad 60-vswitcher.conf"; fi
  if [ -z "$bad" ]; then echo "OK|(intercom-vswitcher) the hub ${tag} lies ready for vswitcher"
  else echo "FAIL|(intercom-vswitcher) not as pinned (${tag}):${bad} -- re-run setup-strih.sh step 16o"; fi
}
