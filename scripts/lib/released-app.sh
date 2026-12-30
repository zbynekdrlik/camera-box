#!/usr/bin/env bash
# airuleset:script-ok source-only lib (functions + constants only) -- the scripts/lib/*.sh convention:
# sourcing runs in the CALLER's shell, so strict mode here would leak into it.
#
# scripts/lib/released-app.sh -- issue 1744: what every program of ours needs that lies beside OBS as a pinned release
# in the desktop user's ~/.local/lib: vswitcher (strih-vswitcher.sh) and streamer (stream-streamer.sh). APP is the
# program's name, which is also its repository, its archive and its pin file scripts/APP-release.pin:
#   APP_RELEASE_TAG=vX.Y.Z, APP_RELEASE_COMMIT=..., APP_LINUX_AMD64_SHA256=... (APP in capitals)
# Seams (tests): APP_RELEASE_URL, APP_PIN_FILE, APP_RELEASE_CACHE, OBS_BOX_ONLINE_CPUS.
# Tests: tests/python/test_strih_vswitcher_1656.py, test_stream_streamer_1744.py.

# _released_app_seam APP NAME DEFAULT -> $APP_NAME, or DEFAULT.
_released_app_seam() { local v="${1^^}_$2"; printf '%s\n' "${!v:-$3}"; }

_released_app_pin() {
  local file v
  file="$(_released_app_seam "$1" PIN_FILE "${2%/}/scripts/$1-release.pin")"
  v="$(sed -n "s/^${1^^}_${3}=//p" "$file" 2>/dev/null | head -n 1)"
  [[ "$v" =~ $4 ]] || { echo "$1: no valid ${1^^}_$3 in $file" >&2; return 1; }
  printf '%s\n' "$v"
}
# released_app_tag APP ROOT / released_app_sha APP ROOT -> the pinned tag / the sha256 of its archive.
released_app_tag() { _released_app_pin "$1" "$2" RELEASE_TAG '^v[0123456789]+\.[0123456789]+\.[0123456789]+$'; }
released_app_sha() { _released_app_pin "$1" "$2" LINUX_AMD64_SHA256 '^[0123456789abcdef]{64}$'; }

# released_app_fetch APP ROOT -> the path of the pinned archive, proved by the pin's sha256. An archive already
# in the cache needs no network. No fallback: rc 1 + a line, and nothing unproved stays.
released_app_fetch() {
  local app="${1:?app required}" root="${2:?tree required}" tag want dir file
  tag="$(released_app_tag "$app" "$root")" && want="$(released_app_sha "$app" "$root")" || return 1
  dir="$(_released_app_seam "$app" RELEASE_CACHE "${root%/}/$app-release")/$tag"
  file="$dir/$app-$tag-linux-amd64.tar.zst"
  if [ "$(sha256sum "$file" 2>/dev/null | cut -d' ' -f1)" != "$want" ]; then
    mkdir -p "$dir" || return 1
    curl -fsSL --retry 3 --connect-timeout 15 -o "$file.part" \
      "$(_released_app_seam "$app" RELEASE_URL "https://github.com/zbynekdrlik/$app/releases/download")/$tag/${file##*/}" \
      || { rm -f "$file.part"; echo "$app: the release $tag could not be downloaded" >&2; return 1; }
    if [ "$(sha256sum "$file.part" | cut -d' ' -f1)" != "$want" ]; then
      rm -f "$file.part"; echo "$app: the archive of $tag is not the pinned one" >&2; return 1
    fi
    mv -f "$file.part" "$file" || return 1
  fi
  printf '%s\n' "$file"
}

# released_app_unpack APP ARCHIVE TAG LIB USER -> LIB/APP-TAG, whole or not at all, checked against its own
# SHA256SUMS; one that is there and proves itself stays.
released_app_unpack() {
  local app="$1" archive="$2" tag="$3" lib="$4" user="$5" dir tmp group
  dir="$lib/$app-$tag"
  if (cd "$dir" 2>/dev/null && sha256sum -c --quiet --strict SHA256SUMS) >/dev/null 2>&1; then
    echo "  ${app} ${tag} is unpacked in ${dir}"; return 0
  fi
  tmp="$(mktemp -d "$lib/.$app-unpack.XXXXXX")" || return 1
  group="$(id -gn "$user")" || { rm -rf "$tmp"; return 1; }
  if ! tar --zstd --no-same-owner -xf "$archive" -C "$tmp" \
      || ! (cd "$tmp/$app-$tag" && sha256sum -c --quiet --strict SHA256SUMS) \
      || ! chown -R "$user:$group" "$tmp/$app-$tag"; then
    rm -rf "$tmp"; echo "$app: the archive of ${tag} could not be unpacked into ${lib}" >&2; return 1
  fi
  [ ! -e "$dir" ] || mv "$dir" "$tmp/old" || { rm -rf "$tmp"; return 1; }
  mv "$tmp/$app-$tag" "$dir" || { rm -rf "$tmp"; return 1; }
  rm -rf "$tmp"
  echo "  ${app} ${tag} unpacked into ${dir}"
}

# released_app_link APP TAG LIB USER -> LIB/APP names TAG. The version before stays on the disk for the way back,
# older ones are removed (hundreds of MB each).
released_app_link() {
  local app="$1" tag="$2" lib="$3" user="$4" before d
  before="$(readlink "$lib/$app" 2>/dev/null || true)"
  [ "$before" != "$app-$tag" ] || return 0
  ln -sfn "$app-$tag" "$lib/$app" && chown -h "$user:$(id -gn "$user")" "$lib/$app" || return 1
  echo "  ${lib}/${app}: ${before:-none} -> ${app}-${tag}; what runs changes with its next restart"
  [ -n "$before" ] || return 0
  for d in "$lib/$app"-v[0123456789]*; do
    [ -d "$d" ] && [ ! -L "$d" ] || continue
    case "${d##*/}" in "$app-$tag" | "$before") continue ;; esac
    rm -rf "$d" && echo "  removed the older ${d##*/}"
  done
  return 0
}

# released_app_grade_row APP ROOT HOME STEP -> `OK|FAIL|(APP-release) ...`: the pinned version, every file as released.
released_app_grade_row() {
  local app="$1" lib="$3/.local/lib" tag got
  tag="$(released_app_tag "$app" "$2" 2>/dev/null)" || { echo "FAIL|(${app}-release) the pin is unreadable"; return 0; }
  got="$(readlink "$lib/$app" 2>/dev/null || true)"
  if [ "$got" != "$app-$tag" ]; then
    echo "FAIL|(${app}-release) ~/.local/lib/${app} is '${got:-none}', the pin is ${tag} -- re-run setup-strih.sh step $4"
  elif ! (cd "$lib/$app" && sha256sum -c --quiet --strict SHA256SUMS) >/dev/null 2>&1; then
    echo "FAIL|(${app}-release) the files of ${tag} are not the release's (SHA256SUMS) -- re-run setup-strih.sh step $4"
  else
    echo "OK|(${app}-release) ${tag}, every file as released"
  fi
}

# released_app_obs_cores APP -> the cores OBS has on this box: every online CPU but the housekeeping ones.
released_app_obs_cores() {
  local hk online mask
  hk="$(strih_box_fact STRIH_HOUSEKEEPING_CPUS)" || return 1
  online="${OBS_BOX_ONLINE_CPUS:-$(cat /sys/devices/system/cpu/online 2>/dev/null)}"
  if [ "$hk" = none ]; then
    mask="$(cat "${STRIH_JXS_OBS_MASK_FILE:-/etc/strih-isolated-cpus.conf}" 2>/dev/null)"
  else
    mask="$(obs_box_obs_mask_from_housekeeping "" "$online" "$hk")" || return 1
  fi
  [ -n "$mask" ] || { echo "$1: the cores of OBS on this box are unreadable" >&2; return 1; }
  printf '%s\n' "$mask"
}

# The condition of a unit that must never run together with OBS, for ExecCondition= or a oneshot's ExecStart= of a user
# unit: rc 0 only while OBS does not run AND obs-rig says plainly "off" (exit 1). With a broken obs-rig OBS starts
# (strih-obs-rig.sh), so nothing else may. A refused ExecCondition is no failure to systemd: Restart= does not try again.
# shellcheck disable=SC2034  # read by strih-vswitcher.sh and stream-streamer.sh
RELEASED_APP_OBS_OFF="/bin/sh -c 'systemctl --user is-active --quiet strih-obs.service && exit 1; /opt/obs-genlock/bin/obs-rig allowed --state-file %S/obs-rig/state.json; [ \$\$? -eq 1 ]'"

# released_app_share_text APP USER GROUP -> the tmpfiles.d line of /run/vstack/share, where programs pass pictures on.
released_app_share_text() {
  printf '%s\n' "# mediabox: where $1 passes its pictures to other programs on this box" \
    "d /run/vstack 0755 root root -" "d /run/vstack/share 0750 ${2:?user required} ${3:?group required} -"
}
