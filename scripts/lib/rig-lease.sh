#!/usr/bin/env bash
# airuleset:script-ok source-only file: sourcing it must never change the caller's shell options.
#
# scripts/lib/rig-lease.sh -- the rig lease client: dcontroller's own (it owns the rig lease), pinned.
#
# issue 1599 / dcontroller#293. Sourcing this file sources `lib/rig-lease.sh` of the dcontroller release
# named in scripts/rig-live.pin; every rig_lease_* function, its lines and its return codes are described
# there and in `.claude/rules/rig-lease-http.md`. A holder that declares RIG_LEASE_RESOURCES shares the rig
# with holders of other boxes.
#
# /opt/rig-live belongs to another account, so nothing there is run: the pinned files are copied into this
# account's own cache, each copy is checked against the pin's sha256, and only the checked copy is sourced
# (it finds its Python helpers beside itself). A missing release or file or a wrong hash = one line naming
# it and rc 1: no fallback, never the `current` link.
#
#   RIG_LIVE_ROOT    the release root (default /opt/rig-live; CI: scripts/rig-live-fetch.sh)
#   RIG_LIVE_CACHE   the cache of checked copies (default ${XDG_CACHE_HOME:-~/.cache}/camera-box/rig-live)

# rig_live_checked_release -> print the directory of the checked copy of the pinned release.
rig_live_checked_release() {
  local pin root cache tag sums key dir tmp f
  pin="$(dirname "$(realpath -e -- "${BASH_SOURCE[0]}")")/../rig-live.pin"
  tag="$(sed -n 's/^tag \(v[0-9][0-9.]*\)$/\1/p' "$pin" 2>/dev/null)"
  sums="$(grep -E '^[0-9a-f]{64}  (lib|lease)/[A-Za-z0-9_.-]+$' "$pin" 2>/dev/null)"
  if [ -z "$tag" ] || [ -z "$sums" ]; then
    echo "[rig-lease] $pin names no release tag or no files" >&2
    return 1
  fi
  root="${RIG_LIVE_ROOT:-/opt/rig-live}"
  cache="${RIG_LIVE_CACHE:-${XDG_CACHE_HOME:-${HOME:-$(getent passwd "$(id -u)" | cut -d: -f6)}/.cache}/camera-box/rig-live}"
  key="$(printf '%s\n' "$sums" | sha256sum)"
  dir="$cache/$tag-${key:0:16}"
  if (cd "$dir" 2>/dev/null && printf '%s\n' "$sums" | sha256sum -c --status - 2>/dev/null); then
    printf '%s\n' "$dir"
    return 0
  fi
  (umask 077 && mkdir -p "$cache") && tmp="$(mktemp -d "$cache/.new.XXXXXX")" || {
    echo "[rig-lease] cannot write the cache $cache" >&2
    return 1
  }
  mkdir "$tmp/lib" "$tmp/lease"
  while read -r _ f; do
    cp -- "$root/$tag/$f" "$tmp/$f" 2>/dev/null || {
      echo "[rig-lease] dcontroller's release $root/$tag has no readable $f (pin scripts/rig-live.pin)" >&2
      rm -rf -- "$tmp"
      return 1
    }
  done <<<"$sums"
  if ! f="$(cd "$tmp" && printf '%s\n' "$sums" | sha256sum -c --quiet - 2>/dev/null)"; then
    echo "[rig-lease] $root/$tag differs from scripts/rig-live.pin: ${f//$'\n'/, } -- not loaded" >&2
    rm -rf -- "$tmp"
    return 1
  fi
  # A parallel run may have put its own checked copy there first: then use that. A damaged copy is replaced.
  if ! mv -T -- "$tmp" "$dir" 2>/dev/null; then
    if (cd "$dir" 2>/dev/null && printf '%s\n' "$sums" | sha256sum -c --status - 2>/dev/null); then
      rm -rf -- "$tmp"
    elif ! { rm -rf -- "$dir" && mv -T -- "$tmp" "$dir"; }; then
      echo "[rig-lease] the checked copy $dir could not be put in place" >&2
      rm -rf -- "$tmp"
      return 1
    fi
  fi
  printf '%s\n' "$dir"
}

if ! _rig_live_release="$(rig_live_checked_release)"; then
  return 1 2>/dev/null || exit 1
fi
# shellcheck source=/dev/null
. "$_rig_live_release/lib/rig-lease.sh" || return 1 2>/dev/null || exit 1
unset _rig_live_release
