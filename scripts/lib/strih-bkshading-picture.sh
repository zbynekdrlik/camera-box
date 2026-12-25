#!/usr/bin/env bash
# airuleset:script-ok source-only lib (functions only) -- the scripts/lib/*.sh convention: sourcing runs in the
# CALLER's shell, so strict mode here would leak into it.
#
# scripts/lib/strih-bkshading-picture.sh -- issue 1660: shading's `bkshading-picture` on a strih with vswitcher. It
# takes vswitcher's picture from the graphics card, encodes it there and gives it to the shading service for /view
# (shading's docs/CONTRACT.md, "Picture program"). It waits while vswitcher is off, so it is simply enabled.
#   the system user + group bkshading-picture, the service's user in that group (the socket is the group's)
#   /usr/local/bin/bkshading-picture + bkshading-picture.service, from the pinned shading release
#   the table [vswitcher] in the service's config (without it the service has no page /view)
#   bkshading-picture.service.d/10-camera-box.conf: the share's group and the cores OBS has
# The program and the service speak only with their own release. shading deploys its service itself, ahead of our pin
# (issue 1612), and brings the program with it: the pinned one is installed only next to a service of that version.
# Seams (tests): STRIH_VSWITCHER_ROOT (a prefix of every path written), STRIH_BKSHADING_BIN, those of shading-release.sh.
# Tests: tests/python/test_bkshading_picture_1660.py.

STRIH_BKSHADING_PICTURE=bkshading-picture

# _strih_bkshading_says BIN NAME -> the version BIN prints as `NAME X.Y.Z`, '' when it does not.
_strih_bkshading_says() { timeout 10 "$1" --version 2>/dev/null | sed -n "s/^${2} \([^ ]*\)\$/\1/p" | head -n 1 || true; }
_strih_bkshading_service_version() { _strih_bkshading_says "${STRIH_BKSHADING_BIN:-/opt/bkshading/bkshading}" bkshading; }

# _strih_bkshading_picture_pin ROOT -> the box's shading pin file
_strih_bkshading_picture_pin() { shading_pin_file_for_box "$1" "${STRIH_FACT_BOX:-}"; }

strih_bkshading_picture_dropin_text() {
  strih_vswitcher_dropin_text bkshading-picture.service || return 1
  printf '%s\n' "# vswitcher's pictures in /run/vstack/share" "SupplementaryGroups=${VSWITCHER_SHARE_GROUP}"
}

# strih_bkshading_vswitcher_set FILE -> rc 0 when the service's config FILE has a table [vswitcher] (no page /view without it)
strih_bkshading_vswitcher_set() { grep -qE '^[[:space:]]*\[vswitcher\][[:space:]]*(#.*)?$' "$1" 2>/dev/null; }

# strih_bkshading_vswitcher_ensure FILE -> adds the table once, only when the service accepts the result. A table that
# is there is the operator's and stays. Prints `added` when it wrote.
strih_bkshading_vswitcher_ensure() {
  local f="$1" new
  [ -s "$f" ] || { echo "${f} is not there" >&2; return 1; }
  ! strih_bkshading_vswitcher_set "$f" || return 0
  new="$(mktemp "${f}.XXXXXX")" || return 1
  if ! cat "$f" >"$new" || ! printf '\n# vswitcher on this box, for the page /view (issue 1660).\n[vswitcher]\naddress = "http://127.0.0.1:8780"\n' >>"$new" \
      || ! timeout 10 "${STRIH_BKSHADING_BIN:-/opt/bkshading/bkshading}" --check-config "$new" >&2 \
      || ! chmod --reference="$f" "$new" || ! mv -f "$new" "$f"; then
    rm -f "$new"; echo "${f}: the table [vswitcher] could not be added (issue 1660)" >&2; return 1
  fi
  echo added
}

# strih_bkshading_picture_install ROOT SERVICE_USER -> rc 1 + a stderr line on the first failure.
strih_bkshading_picture_install() {
  local root="${1:?tree required}" user="${2:?service user required}" fs="${STRIH_VSWITCHER_ROOT:-}" n="$STRIH_BKSHADING_PICTURE"
  local host pin tag tb x own unit bin before changed="" cfg="${STRIH_VSWITCHER_ROOT:-}/etc/bkshading/bkshading.toml"
  host="$(strih_vswitcher_host)" || return 1
  [ "$host" != none ] || { echo "  no ${n} on this box (STRIH_VSWITCHER_HOST none)"; return 0; }
  pin="$(_strih_bkshading_picture_pin "$root")" || return 1
  grep -q '^SHADING_PICTURE_LINUX_AMD64_SHA256=' "$pin" || { echo "  the pinned shading release has no ${n} yet"; return 0; }
  tag="$(SHADING_RELEASE_PIN_FILE="$pin" shading_pin_tag "$root")" || return 1
  own="$(id -un):$(id -gn)" unit="$fs/etc/systemd/system/${n}.service" bin="$fs/usr/local/bin/${n}"
  before="$(sha256sum "$bin" "$unit" "$unit.d/10-camera-box.conf" 2>/dev/null || true)"
  if [ "v$(_strih_bkshading_service_version)" = "$tag" ]; then
    tb="$(SHADING_RELEASE_PIN_FILE="$pin" shading_release_fetch "$root" "$SHADING_ASSET_PICTURE_LINUX")" || return 1
    x="$(mktemp -d)" || return 1
    if ! tar -xzf "$tb" -C "$x" --no-same-owner --no-same-permissions \
        || ! _shading_version_ok "$x/$n/$n" "$n" "$tag" || [ ! -s "$x/$n/$n.service" ] \
        || ! install -d -m 0755 "$fs/usr/local/bin" \
        || ! install -m 0755 "$x/$n/$n" "$bin.new" || ! mv -f "$bin.new" "$bin" \
        || ! install -m 0644 "$x/$n/$n.service" "$unit"; then
      rm -rf "$x"; echo "${n}: ${tag} could not be installed (issue 1660)" >&2; return 1
    fi
    rm -rf "$x"
  else
    echo "  ${n} left to shading: its service here is not the pinned ${tag}"
  fi
  getent passwd "$n" >/dev/null || useradd --system --user-group --no-create-home --shell /usr/sbin/nologin "$n" || return 1
  case " $(id -nG "$user") " in *" $n "*) ;; *) usermod -aG "$n" "$user" || return 1; changed=1 ;; esac
  install -d -m 0755 "$unit.d" || return 1
  obs_box_write_if_changed_rendered "$unit.d/10-camera-box.conf" 0644 "$own" "$n" strih_bkshading_picture_dropin_text || return 1
  systemctl daemon-reload || return 1
  x="$(strih_bkshading_vswitcher_ensure "$cfg")" || return 1
  [ -z "$x" ] || changed=1
  # a service that runs has the groups and the config it started with
  [ -z "$changed" ] || systemctl try-restart bkshading-service.service || return 1
  [ -s "$unit" ] || return 0
  if [ "$before" != "$(sha256sum "$bin" "$unit" "$unit.d/10-camera-box.conf" 2>/dev/null || true)" ]; then
    systemctl enable "$n.service" && systemctl restart "$n.service" || { echo "${n}.service did not start (issue 1660)" >&2; return 1; }
  fi
  echo "  ${n} $(_strih_bkshading_says "$bin" "$n") is installed and waits for vswitcher"
}

# strih_bkshading_picture_grade_row ROOT SERVICE_USER -> one `OK|FAIL|NOTE|text` line. Always rc 0.
strih_bkshading_picture_grade_row() {
  local root="$1" user="$2" fs="${STRIH_VSWITCHER_ROOT:-}" n="$STRIH_BKSHADING_PICTURE" host pin have svc bad="" unit
  host="$(strih_vswitcher_host 2>/dev/null)" || { echo "FAIL|(${n}) the box facts are unreadable"; return 0; }
  [ "$host" != none ] || { echo "NOTE|(${n}) no vswitcher on this box"; return 0; }
  pin="$(_strih_bkshading_picture_pin "$root" 2>/dev/null)" || { echo "FAIL|(${n}) the shading pin is unreadable"; return 0; }
  unit="$fs/etc/systemd/system/${n}.service"
  have="$(_strih_bkshading_says "$fs/usr/local/bin/${n}" "$n")" svc="$(_strih_bkshading_service_version)"
  if [ -z "$have" ] && ! grep -q '^SHADING_PICTURE_LINUX_AMD64_SHA256=' "$pin"; then
    echo "NOTE|(${n}) not here, the pinned shading release has none yet"; return 0
  fi
  [ -n "$have" ] && [ "$have" = "$svc" ] || bad="$bad program '${have:-none}' next to service '${svc:-none}';"
  case " $(id -nG "$user" 2>/dev/null) " in *" $n "*) ;; *) bad="$bad ${user} is not in the group ${n};" ;; esac
  [ -s "$unit" ] && [ "$(cat "$unit.d/10-camera-box.conf" 2>/dev/null)" = "$(strih_bkshading_picture_dropin_text 2>/dev/null)" ] || bad="$bad its unit or drop-in;"
  strih_bkshading_vswitcher_set "$fs/etc/bkshading/bkshading.toml" || bad="$bad bkshading.toml has no [vswitcher];"
  systemctl is-active --quiet "$n.service" || bad="$bad it does not run;"
  if [ -z "$bad" ]; then echo "OK|(${n}) ${have}, the service's release"
  else echo "FAIL|(${n})${bad} re-run setup-strih.sh step 16o, or shading's own deploy"; fi
}
