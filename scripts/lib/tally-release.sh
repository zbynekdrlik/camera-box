#!/usr/bin/env bash
# airuleset:script-ok source-only lib (defines functions + constants only, no top-level statements) --
# the scripts/lib/*.sh convention: sourcing runs in the CALLER's shell, so strict mode here would leak.
#
# scripts/lib/tally-release.sh -- issue 1599 (owner 14.12.2026): the tally lights are the project
# zbynekdrlik/tally (the firmware, the strih service, the cambox helper, their tests and releases);
# camera-box installs a pinned RELEASE of it on the boxes. ONE pin, scripts/tally-release.pin: the
# tag, its commit, the sha256 of every asset camera-box installs and the FIRMWARE_VERSION the
# firmware tarball carries.
#
# The assets camera-box installs (named by the tag):
#   tally-firmware-<tag>.tar.gz  tally-firmware/ = the three images (TALLY_RELEASE_IMAGES),
#                                FIRMWARE_VERSION, flasher/
#   tally-service-<tag>.tar.gz   TALLY_SERVICE_FILES under their camera-box paths
# The three images are pinned one by one too (they are also attached on their own): the firmware
# tarball's images must carry those bytes, and verify reads the installed images against them.
#
# tally_release_fetch takes an asset by the EXACT tag into <cache>/<tag>/ (default cache
# <tree>/tally-release, git-ignored), proved against the pin AND the release's own SHA256SUMS; an
# asset already there that matches the pin needs no network. No fallback to any other build, ever:
# a failure is rc 1 + a named line on stderr, and nothing unproved stays in the cache.
#
# Seams: TALLY_RELEASE_URL = the download base (tests: file://); TALLY_RELEASE_PIN_FILE = another
# pin; TALLY_RELEASE_CACHE = another cache dir.

TALLY_RELEASE_REPO_URL="https://github.com/zbynekdrlik/tally/releases/download"
TALLY_RELEASE_SUMS="SHA256SUMS"
# the three images, one set per board (esp8266, then esp32s3: merged for USB, the app for OTA)
TALLY_RELEASE_IMAGES=(tally-firmware.bin tally-firmware-esp32s3.bin tally-firmware-esp32s3-ota.bin)
# what the service tarball must carry (the release keeps camera-box's old paths)
TALLY_SERVICE_FILES=(scripts/strih_tally.py scripts/strih_tally_decision.py scripts/cambox_tally.py
  scripts/tally-set-id-of.py systemd/strih-tally.service.in systemd/strih-tally-mdns.service
  systemd/cambox-tally.service)

# _tally_pin_path ROOT -> the pin file this tree reads.
_tally_pin_path() { printf '%s\n' "${TALLY_RELEASE_PIN_FILE:-${1%/}/scripts/tally-release.pin}"; }

# _tally_pin_field ROOT KEY -> the value of KEY in the pin (nothing when unreadable).
_tally_pin_field() {
  sed -n "s/^${2}=//p" "$(_tally_pin_path "$1")" 2>/dev/null | head -n 1
}

# tally_pin_tag ROOT -> the pinned tag; nothing + rc 1 when unreadable.
tally_pin_tag() {
  local v
  v="$(_tally_pin_field "${1:?tree required}" TALLY_RELEASE_TAG)"
  [[ "$v" =~ ^v[0123456789]+\.[0123456789]+\.[0123456789]+$ ]] \
    || { echo "tally-release: no vX.Y.Z TALLY_RELEASE_TAG in $(_tally_pin_path "$1")" >&2; return 1; }
  printf '%s\n' "$v"
}

# tally_pin_firmware_version ROOT -> the FIRMWARE_VERSION the pinned firmware carries.
tally_pin_firmware_version() {
  local v
  v="$(_tally_pin_field "${1:?tree required}" TALLY_FIRMWARE_VERSION)"
  [[ "$v" =~ ^[0123456789]+$ ]] \
    || { echo "tally-release: no numeric TALLY_FIRMWARE_VERSION in $(_tally_pin_path "$1")" >&2; return 1; }
  printf '%s\n' "$v"
}

# tally_asset_name ROOT firmware|service -> the release asset name of that tarball.
tally_asset_name() {
  local tag
  tag="$(tally_pin_tag "${1:?tree required}")" || return 1
  case "${2:-}" in
    firmware) printf 'tally-firmware-%s.tar.gz\n' "$tag" ;;
    service) printf 'tally-service-%s.tar.gz\n' "$tag" ;;
    *) echo "tally-release: no asset kind '${2:-}' (firmware | service)" >&2; return 1 ;;
  esac
}

# _tally_sha_key ROOT NAME -> the pin key of NAME (a tarball or one of the three images).
_tally_sha_key() {
  local root="$1" name="${2:-}"
  case "$name" in
    tally-firmware.bin) printf '%s\n' TALLY_FIRMWARE_BIN_SHA256; return 0 ;;
    tally-firmware-esp32s3.bin) printf '%s\n' TALLY_FIRMWARE_ESP32S3_BIN_SHA256; return 0 ;;
    tally-firmware-esp32s3-ota.bin) printf '%s\n' TALLY_FIRMWARE_ESP32S3_OTA_BIN_SHA256; return 0 ;;
  esac
  if [ "$name" = "$(tally_asset_name "$root" firmware 2>/dev/null)" ]; then
    printf '%s\n' TALLY_FIRMWARE_TARBALL_SHA256
  elif [ "$name" = "$(tally_asset_name "$root" service 2>/dev/null)" ]; then
    printf '%s\n' TALLY_SERVICE_TARBALL_SHA256
  else
    echo "tally-release: '${name}' is no asset of the pinned tally release" >&2
    return 1
  fi
}

# tally_pin_sha256 ROOT NAME -> the pinned sha256 of NAME; nothing + rc 1 when unreadable.
tally_pin_sha256() {
  local key v
  key="$(_tally_sha_key "${1:?tree required}" "${2:-}")" || return 1
  v="$(_tally_pin_field "$1" "$key")"
  [[ "$v" =~ ^[0123456789abcdef]{64}$ ]] || { echo "tally-release: no ${key} in $(_tally_pin_path "$1")" >&2; return 1; }
  printf '%s\n' "$v"
}

# _tally_sha FILE -> its sha256 ('' when unreadable).
_tally_sha() { sha256sum "$1" 2>/dev/null | cut -d' ' -f1; }

# tally_release_sums_entry SUMS_TEXT NAME -> NAME's sha256 in a SHA256SUMS text (`<sha>  <name>`, a
# binary-mode `*<name>` too); nothing when absent. Pure.
tally_release_sums_entry() {
  local sha name
  while read -r sha name _; do
    [ "${name#\*}" = "${2:-}" ] && { printf '%s\n' "$sha"; return 0; }
  done <<<"${1:-}"
  return 0
}

# tally_release_dir ROOT -> <cache>/<tag>, where the proved tarballs live.
tally_release_dir() {
  local tag
  tag="$(tally_pin_tag "${1:?tree required}")" || return 1
  printf '%s/%s\n' "${TALLY_RELEASE_CACHE:-${1%/}/tally-release}" "$tag"
}

# tally_release_fetch ROOT ASSET -> prints the path of ASSET, proved against the pin and the
# release's SHA256SUMS (rc 0); rc 1 + a named line otherwise, and nothing unproved stays there.
tally_release_fetch() {
  local root="${1:?tree required}" asset="${2:?asset required}" tag want dir file url part sums said got
  tag="$(tally_pin_tag "$root")" || return 1
  want="$(tally_pin_sha256 "$root" "$asset")" || return 1
  dir="$(tally_release_dir "$root")" || return 1
  file="${dir}/${asset}"
  if [ "$(_tally_sha "$file")" = "$want" ]; then
    printf '%s\n' "$file"
    return 0
  fi
  mkdir -p "$dir" || { echo "tally-release: cannot create ${dir}" >&2; return 1; }
  part="$(mktemp "${file}.XXXXXX")" || { echo "tally-release: no temp file in ${dir}" >&2; return 1; }
  url="${TALLY_RELEASE_URL:-$TALLY_RELEASE_REPO_URL}/${tag}"
  if ! curl -fsSL --max-time 180 -o "$part" "${url}/${asset}" \
    || ! sums="$(curl -fsSL --max-time 30 "${url}/${TALLY_RELEASE_SUMS}")"; then
    rm -f "$part"
    echo "tally-release: cannot fetch ${url}/${asset} (+ ${TALLY_RELEASE_SUMS}): never another build" >&2
    return 1
  fi
  said="$(tally_release_sums_entry "$sums" "$asset")"
  got="$(_tally_sha "$part")"
  if [ "$said" != "$want" ] || [ "$got" != "$want" ]; then
    rm -f "$part"
    echo "tally-release: ${tag} ${asset} sha256 ${got:-unreadable}, its ${TALLY_RELEASE_SUMS} says ${said:-nothing}, the pin says ${want}" >&2
    return 1
  fi
  mv -f "$part" "$file" || { rm -f "$part"; echo "tally-release: cannot keep ${file}" >&2; return 1; }
  printf '%s\n' "$file"
}

# tally_release_ensure ROOT -> both tarballs proved in <cache>/<tag>/ (the strih deploy stages them
# into its tree, so the box installs with no network); prints that dir.
tally_release_ensure() {
  local root="${1:?tree required}" kind name
  for kind in firmware service; do
    name="$(tally_asset_name "$root" "$kind")" || return 1
    tally_release_fetch "$root" "$name" >/dev/null || return 1
  done
  tally_release_dir "$root"
}

# _tally_extract TARBALL DEST -> TARBALL unpacked into the empty dir DEST, owned by the caller (the
# bytes are the pinned release's: tally_release_fetch proved them). Issue 1599 review: every entry must
# be a plain file or a directory under a relative path -- a symlink, a hard link or a device is refused
# by name BEFORE anything is unpacked (`[ -f ]` would follow a link to a host file). tar's own error
# line reaches stderr.
_tally_extract() {
  local tb="$1" dest="$2" listing names line i
  local -a types=() paths=()
  listing="$(tar -tvzf "$tb")" || { echo "tally-release: cannot list ${tb} (tar's line above)" >&2; return 1; }
  names="$(tar -tzf "$tb")" || { echo "tally-release: cannot list ${tb} (tar's line above)" >&2; return 1; }
  while IFS= read -r line; do [ -z "$line" ] || types+=("${line:0:1}"); done <<<"$listing"
  while IFS= read -r line; do [ -z "$line" ] || paths+=("$line"); done <<<"$names"
  if [ "${#types[@]}" != "${#paths[@]}" ]; then
    echo "tally-release: ${tb}'s listing does not parse (${#types[@]} types, ${#paths[@]} names): refused" >&2
    return 1
  fi
  for i in "${!paths[@]}"; do
    case "${types[$i]}" in
      - | d) ;;
      *) echo "tally-release: ${tb##*/}'s ${paths[$i]} is not a plain file or directory (tar type '${types[$i]}'): refused" >&2
         return 1 ;;
    esac
    case "/${paths[$i]}/" in
      //* | */../*) echo "tally-release: ${tb##*/}'s entry '${paths[$i]}' is not a relative path inside the tarball: refused" >&2
         return 1 ;;
    esac
  done
  tar -xzf "$tb" -C "$dest" --no-same-owner --no-same-permissions \
    || { echo "tally-release: cannot extract ${tb} (tar's line above)" >&2; return 1; }
}

# tally_release_firmware ROOT DEST -> DEST (created, must not exist or be empty) holds the pinned
# firmware dir: the three images, FIRMWARE_VERSION and flasher/. Each image must carry its pinned
# sha256 and FIRMWARE_VERSION the pinned one. rc 1 + a named line otherwise, DEST left empty.
tally_release_firmware() {
  local root="${1:?tree required}" dest="${2:?dest required}" name tb x img want got ver wver
  name="$(tally_asset_name "$root" firmware)" || return 1
  tb="$(tally_release_fetch "$root" "$name")" || return 1
  wver="$(tally_pin_firmware_version "$root")" || return 1
  x="$(mktemp -d)" || { echo "tally-release: mktemp failed" >&2; return 1; }
  if ! _tally_extract "$tb" "$x"; then rm -rf "$x"; return 1; fi
  if [ ! -d "${x}/tally-firmware" ]; then
    rm -rf "$x"; echo "tally-release: ${name} has no tally-firmware/ dir" >&2; return 1
  fi
  for img in "${TALLY_RELEASE_IMAGES[@]}"; do
    want="$(tally_pin_sha256 "$root" "$img")" || { rm -rf "$x"; return 1; }
    got="$(_tally_sha "${x}/tally-firmware/${img}")"
    if [ "$got" != "$want" ]; then
      rm -rf "$x"
      echo "tally-release: ${name}'s ${img} sha256 ${got:-missing}, the pin says ${want}" >&2
      return 1
    fi
  done
  ver="$(tr -d '[:space:]' < "${x}/tally-firmware/FIRMWARE_VERSION" 2>/dev/null || true)"
  if [ "$ver" != "$wver" ]; then
    rm -rf "$x"; echo "tally-release: ${name} carries FIRMWARE_VERSION '${ver}', the pin says ${wver}" >&2; return 1
  fi
  mkdir -p "$dest" && cp -a "${x}/tally-firmware/." "${dest}/" \
    || { rm -rf "$x"; echo "tally-release: cannot place the firmware in ${dest}" >&2; return 1; }
  rm -rf "$x"
}

# tally_release_service ROOT DEST -> DEST (created) holds the pinned service files
# (TALLY_SERVICE_FILES) under their paths. rc 1 + a named line when one is missing.
tally_release_service() {
  local root="${1:?tree required}" dest="${2:?dest required}" name tb f
  name="$(tally_asset_name "$root" service)" || return 1
  tb="$(tally_release_fetch "$root" "$name")" || return 1
  mkdir -p "$dest" || { echo "tally-release: cannot create ${dest}" >&2; return 1; }
  _tally_extract "$tb" "$dest" || return 1
  for f in "${TALLY_SERVICE_FILES[@]}"; do
    { [ -f "${dest}/${f}" ] && [ ! -L "${dest}/${f}" ]; } || { echo "tally-release: ${name} has no ${f} (a plain file)" >&2; return 1; }
  done
}

# tally_release_file_sha ROOT FILE -> the sha256 of FILE (a TALLY_SERVICE_FILES path) in the pinned
# service tarball; nothing + rc 1 when the release cannot be read.
tally_release_file_sha() {
  local root="${1:?tree required}" file="${2:?file required}" x sha
  x="$(mktemp -d)" || { echo "tally-release: mktemp failed" >&2; return 1; }
  if ! tally_release_service "$root" "$x"; then rm -rf "$x"; return 1; fi
  sha="$(_tally_sha "${x}/${file}")"
  rm -rf "$x"
  [ -n "$sha" ] || { echo "tally-release: no ${file} in the pinned service" >&2; return 1; }
  printf '%s\n' "$sha"
}
