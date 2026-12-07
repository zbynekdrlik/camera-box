#!/usr/bin/env bash
# airuleset:script-ok source-only lib (defines functions only, no top-level statements) -- the
# scripts/lib/*.sh convention: sourcing runs in the CALLER's shell, so strict mode here would leak.
#
# scripts/lib/dstack-pinned.sh -- the ONE fetch-and-prove of a file pinned from a zbynekdrlik/dstack tag
# (issue 1577). Two pins use it: scripts/dstack-leg-filter.pin (issue 1519, the generic Dante-leg filter)
# and scripts/dstack-nic-standard.pin (issue 1577, dstack's ONE NIC standard + its Linux checker). A pin
# names the tag and the sha256 of every file; the file is fetched by the EXACT tag into a per-tag cache
# dir (the strih deploy fills it on dev1, so a box needs no network) and proved, never another file.

# dstack_pinned_sha FILE -> its sha256 (nothing, rc 0, when unreadable: safe in an assignment under set -e).
dstack_pinned_sha() { { sha256sum "$1" 2>/dev/null || true; } | cut -d' ' -f1; }

# dstack_pinned_value PINFILE KEY LABEL -> the pin's value of KEY; nothing + rc 1 + a named line when absent.
dstack_pinned_value() {
  local v
  v="$(sed -n "s/^${2}=//p" "$1" 2>/dev/null | head -n 1)"
  [ -n "$v" ] || { echo "${3:-dstack-pin}: no ${2} in ${1}" >&2; return 1; }
  printf '%s\n' "$v"
}

# dstack_pinned_fetch LABEL DIR BASE TAG RELPATH WANT -> DIR/<basename RELPATH> carries sha256 WANT.
# A cached file with the pinned bytes is kept; anything else is fetched from BASE/TAG/RELPATH (BASE is the
# raw.githubusercontent dstack base; a file:// base, a local mirror or a test, is copied, never curl'd)
# and proved. rc 1 + a named line otherwise, and no unproved byte is ever left under the file's name.
dstack_pinned_fetch() {
  local label="$1" dir="$2" base="$3" tag="$4" rel="$5" want="$6" f url got
  f="${dir}/${rel##*/}"
  [ -n "$want" ] || { echo "${label}: no pinned sha256 for ${rel}" >&2; return 1; }
  [ "$(dstack_pinned_sha "$f")" != "$want" ] || return 0
  mkdir -p "$dir" || { echo "${label}: cannot create ${dir}" >&2; return 1; }
  rm -f "$f"
  url="${base}/${tag}/${rel}"
  if ! case "$url" in file://*) cp -- "${url#file://}" "${f}.part" 2>/dev/null ;;
         *) curl -fsSL --max-time 60 -o "${f}.part" "$url" ;; esac; then
    rm -f "${f}.part"
    echo "${label}: cannot fetch ${url} (dstack ${tag}): never another file" >&2; return 1
  fi
  got="$(dstack_pinned_sha "${f}.part")"
  if [ "$got" != "$want" ]; then
    rm -f "${f}.part"
    echo "${label}: ${rel} of dstack ${tag} has sha256 ${got:-unreadable}, the pin says ${want}" >&2; return 1
  fi
  mv -f "${f}.part" "$f" || { echo "${label}: cannot keep ${f}" >&2; return 1; }
  # setup runs as root inside the operator's staged tree: the next deploy's rsync must replace it
  chown --reference="$dir" "$f" 2>/dev/null || true
}
