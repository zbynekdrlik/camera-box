#!/usr/bin/env bash
# airuleset:script-ok source-only lib (functions only) -- the scripts/lib/*.sh convention: sourcing runs in the
# CALLER's shell, so strict mode here would leak into it.
#
# scripts/lib/obs-box-tint2.sh -- issue 1749: the panel program of the OBS boxes. Ubuntu's tint2 dies (signal 11) when
# a tray program ends just as its icon is embedded, and takes the task list and every icon with it. The boxes run
# the same package with one patch (packaging/tint2/), a release of this repository named by scripts/tint2-release.pin.
#
# Seams (tests): OBS_BOX_TINT2_PIN_FILE, OBS_BOX_TINT2_URL, OBS_BOX_TINT2_CACHE; dpkg-query, apt-get, curl on PATH.
# Tests: tests/python/test_obs_box_tint2_1749.py.

_obs_box_tint2_pin() {
  local file="${OBS_BOX_TINT2_PIN_FILE:-${1%/}/scripts/tint2-release.pin}" v
  v="$(sed -n "s/^TINT2_RELEASE_$2=//p" "$file" 2>/dev/null | head -n 1)"
  [[ "$v" =~ $3 ]] || { echo "tint2: no valid TINT2_RELEASE_$2 in ${file} (issue 1749)" >&2; return 1; }
  printf '%s\n' "$v"
}
_obs_box_tint2_version() { _obs_box_tint2_pin "$1" VERSION '^[0123456789][-+.0123456789abcdefghijklmnopqrstuvwxyz]+$'; }

_obs_box_tint2_installed() {
  local got
  got="$(dpkg-query -W -f='${db:Status-Status} ${Version}' tint2 2>/dev/null || true)"
  [ "${got%% *}" != installed ] || printf '%s\n' "${got#* }"
}

# obs_box_tint2_install ROOT -> the pinned package. `kept` when it is there, else `written`; rc 1 + a stderr line.
obs_box_tint2_install() {
  local root="${1:?tree required}" tag version sha dir file
  tag="$(_obs_box_tint2_pin "$root" TAG '^tint2-[-.0123456789abcdefghijklmnopqrstuvwxyz]+$')" \
    && version="$(_obs_box_tint2_version "$root")" \
    && sha="$(_obs_box_tint2_pin "$root" SHA256 '^[0123456789abcdef]{64}$')" || return 1
  [ "$(_obs_box_tint2_installed)" != "$version" ] || { echo kept; return 0; }
  dir="${OBS_BOX_TINT2_CACHE:-${root%/}/tint2-release}"
  file="${dir}/${tag}-linux-amd64.deb"
  if [ "$(sha256sum "$file" 2>/dev/null | cut -d' ' -f1)" != "$sha" ]; then
    mkdir -p "$dir" || return 1
    curl -fsSL --retry 3 --connect-timeout 15 -o "${file}.part" \
      "${OBS_BOX_TINT2_URL:-https://github.com/zbynekdrlik/mediabox/releases/download}/${tag}/${file##*/}" \
      || { rm -f "${file}.part"; echo "tint2: ${tag} could not be downloaded (issue 1749)" >&2; return 1; }
    if [ "$(sha256sum "${file}.part" | cut -d' ' -f1)" != "$sha" ]; then
      rm -f "${file}.part"; echo "tint2: ${tag} is not the pinned one (issue 1749)" >&2; return 1
    fi
    mv -f "${file}.part" "$file" || return 1
  fi
  # a box may hold the package, and Ubuntu may have a newer one: the pin decides
  DEBIAN_FRONTEND=noninteractive apt-get install -y --allow-change-held-packages --allow-downgrades \
    "$(realpath "$file")" >&2 || { echo "tint2: apt-get install of ${tag} failed (issue 1749)" >&2; return 1; }
  apt-mark hold tint2 >&2 || return 1
  echo written
}

# obs_box_tint2_grade_row ROOT -> verify's one `(panel-pkg)` row. Always rc 0.
obs_box_tint2_grade_row() {
  local want have
  want="$(_obs_box_tint2_version "$1" 2>/dev/null || true)"
  have="$(_obs_box_tint2_installed)"
  if [ -n "$want" ] && [ "$have" = "$want" ]; then echo "OK|(panel-pkg) tint2 ${have}"
  else echo "FAIL|(panel-pkg) tint2 is '${have:-not installed}', the pin says '${want:-nothing readable}' -- re-run setup-strih.sh step 16h (issue 1749)"; fi
}
