#!/usr/bin/env bash
# airuleset:script-ok source-only lib (functions + constants only) -- the scripts/lib/*.sh convention: sourcing runs in the
# CALLER's shell, so strict mode here would leak into it.
#
# scripts/lib/nstack-release.sh -- issue 1791: nstack, our own NDI library, as scripts/nstack-release.pin says. It is private
# and this repository is public, so no release of ours holds it. Every computer has an ssh key of its own (made here, root,
# 0600, it never leaves the computer and is never printed) that airuleset registers at nstack for reading only, and fetches the
# file with git from the tag dist/v<version>. GitHub is known by scripts/github-known-hosts, the file by the sha256 of the pin.
# nstack_setup and nstack_grade_row are of the setup and verify scripts; the nstack_self_* are the row `nstack` of
# scripts/mediabox-install-rows.sh, which sources cambox-self-install.sh before. A library has no page: the program that has it
# loaded speaks for it (vcapture on a camera, where vdisplay may use the same file; the chosen one of vswitcher and streamer).
# Seams (tests): CAMBOX_SELF_ROOT, a prefix of the box's paths; NSTACK_PROC; ssh, systemctl, mount, findmnt and sync on PATH.
# Tests: tests/python/test_nstack_self_install_1791.py.

NSTACK_LIB=/usr/lib/nstack/libnstack.so
NSTACK_KEY=/etc/mediabox/nstack_read
# the second one is for a network that closes port 22
NSTACK_URLS=(ssh://git@github.com/zbynekdrlik/nstack.git ssh://git@ssh.github.com:443/zbynekdrlik/nstack.git)

_ns_err() { echo "nstack: $* (issue 1791)" >&2; }
_ns_lib() { echo "${CAMBOX_SELF_ROOT:-}$NSTACK_LIB"; }
_ns_key() { echo "${CAMBOX_SELF_ROOT:-}$NSTACK_KEY"; }

# _ns_pin ROOT -> sets tag and sha.
_ns_pin() {
  tag="$(sed -n -E 's/^NSTACK_RELEASE_TAG=(v[0-9]+\.[0-9]+\.[0-9]+)$/\1/p' "$1/scripts/nstack-release.pin")"
  sha="$(sed -n -E 's/^NSTACK_LINUX_AMD64_SHA256=([0-9a-f]{64})$/\1/p' "$1/scripts/nstack-release.pin")"
  [ -n "$tag" ] && [ -n "$sha" ] || { _ns_err "scripts/nstack-release.pin names no release"; return 1; }
}

_ns_is() { [ -f "$1" ] && [ "$(sha256sum < "$1" | cut -d' ' -f1)" = "$2" ]; }     # FILE SHA
_ns_version() { LC_ALL=C grep -aoE 'nstack [0-9]+\.[0-9]+\.[0-9]+ \([0-9a-f]+\)' "$1" | head -n 1 | cut -d' ' -f2; }

# nstack_key_make BOX -> the key of this computer is there. The root has to be writable.
nstack_key_make() {
  local key new
  key="$(_ns_key)" new="$(_ns_key).new"
  [ ! -s "$key" ] || return 0
  rm -rf -- "$new" && install -d "${key%/*}" && install -d -m 0700 "$new" \
    && ssh-keygen -q -t ed25519 -N '' -C "mediabox $1" -f "$new/key" </dev/null >/dev/null \
    && sync -f "$new/key" && mv -f -- "$new/key.pub" "$key.pub" && mv -f -- "$new/key" "$key" && rmdir -- "$new" \
    || { _ns_err "the key of this computer could not be made"; return 1; }
}

# _ns_git SECONDS ARGS... -> git that knows nothing but the key of this computer and the host keys of ROOT (of the caller).
_ns_git() {
  local limit="$1" ssh
  shift
  printf -v ssh 'ssh -F /dev/null -i %q -o IdentitiesOnly=yes -o IdentityAgent=none -o BatchMode=yes -o StrictHostKeyChecking=yes -o UserKnownHostsFile=%q -o GlobalKnownHostsFile=/dev/null -o UpdateHostKeys=no -o ConnectTimeout=10' \
    "$(_ns_key)" "$root/scripts/github-known-hosts"
  GIT_SSH_COMMAND="$ssh" GIT_CONFIG_NOSYSTEM=1 GIT_CONFIG_GLOBAL=/dev/null GIT_TERMINAL_PROMPT=0 timeout "$limit" git "$@"
}

# nstack_reach ROOT -> sets url, the address that has the pinned release for the key of this computer; rc 1 and one sentence
# on stdout why there is none, with the public half of the key while nobody has registered it.
nstack_reach() {
  local root="$1" tag sha said tool
  _ns_pin "$root" || return 1
  for tool in git ssh ssh-keygen; do
    command -v "$tool" >/dev/null || { echo "$tool is not installed on this computer; its key: $(cat "$(_ns_key).pub" 2>/dev/null || echo none)"; return 1; }
  done
  for url in "${NSTACK_URLS[@]}"; do
    if said="$(_ns_git 30 ls-remote "$url" "refs/tags/dist/$tag" 2>&1)"; then
      [[ "$said" != *"refs/tags/dist/$tag"* ]] || return 0
      echo "nstack has no release $tag for git"
      return 1
    fi
    case "$said" in
      *"Permission denied"* | *"Repository not found"*)
        echo "GitHub does not know the key of this computer yet, airuleset registers it at nstack: $(cat "$(_ns_key).pub" 2>/dev/null || true)"
        return 1 ;;
    esac
  done
  # the last lines are advice that git always gives
  echo "GitHub cannot be reached with git: $(grep -vE '^$|^fatal: Could not read from remote|^Please make sure|^and the repository exists' <<<"$said" | tail -n 1)"
  return 1
}

# nstack_fetch ROOT FILE -> FILE is the pinned library, proved; rc 1 and why on stdout, and no FILE.
nstack_fetch() {
  local root="$1" file="$2" tag sha url="" dir rc=0
  _ns_pin "$root" && nstack_reach "$root" && dir="$(mktemp -d)" || return 1
  _ns_git 20 init -q "$dir" && _ns_git 120 -C "$dir" fetch -q --depth 1 --no-tags "$url" "refs/tags/dist/$tag" 2>/dev/null \
    && _ns_git 20 -C "$dir" cat-file blob FETCH_HEAD:libnstack.so > "$file" || { echo "the library of $tag did not come whole"; rc=1; }
  rm -rf -- "$dir"
  if [ "$rc" = 0 ] && ! _ns_is "$file" "$sha"; then echo "the library of $tag is not the pinned one"; rc=1
  elif [ "$rc" = 0 ] && [ "v$(_ns_version "$file")" != "$tag" ]; then echo "the library of $tag does not say that it is this version"; rc=1; fi
  [ "$rc" = 0 ] || rm -f -- "$file"
  return "$rc"
}

# _ns_lay FILE, then _ns_name: the new file beside the former one, whole; then it takes the name. What runs keeps the former.
_ns_lay() {
  local lib; lib="$(_ns_lib)"
  install -d "${lib%/*}" && install -m 0644 "$1" "$lib.new" && cmp -s "$1" "$lib.new" && sync -f "$lib.new" \
    || { rm -f -- "$lib.new"; _ns_err "the copy of the library is not whole; nothing was changed"; return 1; }
}
_ns_name() { mv -f -- "$(_ns_lib).new" "$(_ns_lib)"; }

# nstack_setup ROOT BOX -> the key and the pinned library, on a writable root; nothing is restarted. A library that cannot be
# fetched yet is a warning that shows the public half: the next run of the setup fetches it. mediabox-install does so too where
# another version lies already; like every program it makes no first install, which would have no way back.
nstack_setup() {
  local root="$1" tag sha tmp why
  _ns_pin "$root" || return 1
  if ! command -v git >/dev/null || ! command -v ssh-keygen >/dev/null; then
    # the lists first: with old ones the install asks for a version that is not there any more (cam5, 2.1.2027)
    { apt-get update -qq && DEBIAN_FRONTEND=noninteractive apt-get install -y -qq git openssh-client; } </dev/null || { _ns_err "git and openssh-client could not be installed"; return 1; }
  fi
  nstack_key_make "$2" || return 1
  if _ns_is "$(_ns_lib)" "$sha"; then echo "  nstack $tag is there"; return 0; fi
  tmp="$(mktemp -d)" || return 1
  if ! why="$(nstack_fetch "$root" "$tmp/lib")"; then echo "  WARN: nstack $tag is not here yet: $why"
  elif _ns_lay "$tmp/lib" && _ns_name; then echo "  nstack $tag is installed; a program that runs takes it at its next start"
  else rm -rf -- "$tmp"; return 1; fi
  rm -rf -- "$tmp"
}

# nstack_grade_row ROOT [SHA] -> one `OK|FAIL|text`; SHA = the one of the library on a computer, read here when it is not given.
nstack_grade_row() {
  local tag sha got
  _ns_pin "$1" 2>/dev/null || { echo "FAIL|(nstack) scripts/nstack-release.pin is unreadable"; return 0; }
  if [ "$#" -ge 2 ]; then got="$2"; else got="$(sha256sum "$(_ns_lib)" 2>/dev/null | cut -d' ' -f1 || true)"; fi
  if [ "$got" = "$sha" ]; then echo "OK|(nstack) $NSTACK_LIB is $tag, the pinned one"
  else echo "FAIL|(nstack) $NSTACK_LIB is ${got:-not there}, the pin is $tag -- run the setup again; a former version is replaced by itself, once the key of this computer is registered"; fi
}

# --- the row `nstack` of mediabox-install -----------------------------------------------------------------------

# _ns_user HOME BOX -> the program that speaks for the library: nothing while OBS cuts or makes the broadcast.
_ns_user() {
  local p
  if ! _csi_writable "$root" "$2"; then echo vcapture; return 0; fi
  for p in vswitcher streamer; do [ ! -L "$1/.config/systemd/user/default.target.wants/$p.target" ] || echo "$p"; done
}

# _ns_state PROGRAM USER -> active, inactive, failed, activating
_ns_state() {
  case "$1" in
    vswitcher | streamer) strih_session_apps_user_systemctl "$2" show -p ActiveState --value "$1-engine.service" ;;
    *) systemctl show -p ActiveState --value "$1.service" ;;
  esac
}

# _ns_maps HOME -> `PROGRAM new|former` for every process that has the library loaded; a program that is not ours is `other`.
_ns_maps() {
  local d exe p lib
  lib="$(_ns_lib)"
  for d in "${NSTACK_PROC:-/proc}"/[0-9]*; do
    p="$(grep -F "$lib" "$d/maps" 2>/dev/null | head -n 1)" || true
    [ -n "$p" ] || continue
    exe="$(readlink "$d/exe" 2>/dev/null || true)"
    case "$exe" in
      "$1"/.local/lib/vswitcher*) exe=vswitcher ;;
      "$1"/.local/lib/streamer*) exe=streamer ;;
      */usr/local/bin/vcapture | */usr/local/bin/vcapture\ *) exe=vcapture ;;
      */usr/local/bin/vdisplay | */usr/local/bin/vdisplay\ *) exe=vdisplay ;;
      *) exe=other ;;
    esac
    case "$p" in *" (deleted)") echo "$exe former" ;; *) echo "$exe new" ;; esac
  done
}

# the programs that the change which is open has stopped, in memory: each has to run and to load the library again, also when the
# run was killed in between. mediabox_install.py takes the mark away with the end of the change.
_ns_mark() { echo "${_CSI_MARK%/*}/nstack.restarted"; }
_ns_due() { cat "$(_ns_mark)" 2>/dev/null || true; }

# nstack_self_kept ROOT BOX CACHE -> rc 0 when CACHE holds the pinned library whole.
nstack_self_kept() {
  local tag sha
  _ns_pin "$1" && _ns_is "$3/$tag/libnstack.so" "$sha"
}

# nstack_self_about ROOT BOX CACHE USER HOME -> as cambox_self_about. `aside|version` = no program has it loaded: only the file
# changes. `unfetched|why` = the release cannot be had: it waits, but does not stand in the way of a change that was cut off or of
# a verdict. `missing` = a first install, which the setup makes.
nstack_self_about() {
  local root="$1" tag sha url="" why program state aside="" off=unfetched
  [ -f "$(_ns_lib)" ] || { echo "missing|$NSTACK_LIB is not here: run the setup; the key of this computer: $(cat "$(_ns_key).pub" 2>/dev/null || echo none)"; return 0; }
  _ns_pin "$root" || return 1
  program="$(_ns_user "$5" "$2")" state=inactive
  [ -z "$program" ] || state="$(_ns_state "$program" "$4")" || return 1
  case "$state" in failed | activating) echo "down|$program does not run"; return 0 ;; esac
  if [ "$state" != active ] || ! grep -q "^$program " <<<"$(_ns_maps "$5")"; then
    if [ -n "$program" ] && grep -qx "$program" <<<"$(_ns_due)"; then echo "down|$program did not load it"; return 0; fi
    aside="aside|$(_ns_version "$(_ns_lib)")" off=waits
  fi
  if ! nstack_self_kept "$@" && ! _ns_is "$(_ns_lib)" "$sha" && { [ -s "$(_ns_key)" ] || ! command -v ssh-keygen >/dev/null; }; then
    why="$(nstack_reach "$root")" || { echo "$off|$why"; return 0; }
  fi
  [ -z "$aside" ] || echo "$aside"
}

_ns_key_in_window() (
  set -euo pipefail
  _csi_window "The key of this computer was not made."
  trap rw_end EXIT
  _csi_open
  nstack_key_make "$1"
  _csi_close
)

# nstack_self_prepare ROOT BOX CACHE -> CACHE/vX.Y.Z holds the pinned library; the first time it also makes the key.
nstack_self_prepare() {
  local root="$1" tag sha
  _ns_pin "$root"
  mkdir -p "$3/$tag"
  if [ ! -s "$(_ns_key)" ] && command -v ssh-keygen >/dev/null; then
    if _csi_writable "$root" "$2"; then nstack_key_make "$2"; else _ns_key_in_window "$2"; fi
  fi
  if _ns_is "$(_ns_lib)" "$sha"; then cp -- "$(_ns_lib)" "$3/$tag/libnstack.so"; return 0; fi
  nstack_fetch "$root" "$3/$tag/libnstack.so"
}

# nstack_self_install ROOT BOX CACHE USER HOME -> the pinned library has its name, and what had it loaded runs again, on it. A
# program that is off is not started; one that a change of ours stopped or left without the library is.
nstack_self_install() (
  set -euo pipefail
  root="$1" user="$4" home="$5" tag="" sha="" again=""
  nstack_self_kept "$@" || { echo "nstack: $3 holds no whole release; nothing was changed" >&2; exit 1; }
  _ns_pin "$root"
  maps="$(_ns_maps "$home")" program="$(_ns_user "$home" "$2")" due="$(_ns_due)"
  for p in $program vdisplay; do
    state=""
    if [ "$p" = "$program" ]; then state="$(_ns_state "$p" "$user")"; elif [ "$program" != vcapture ]; then continue; fi
    case "$state" in failed | activating) again="$again $p"; continue ;; esac     # the library may be what it dies of
    if [ "$state" != inactive ] && grep -q "^$p " <<<"$maps" || grep -qx "$p" <<<"$due"; then again="$again $p"; fi
  done
  mkdir -p "${_CSI_MARK%/*}"
  file="$3/$tag/libnstack.so"
  if _csi_writable "$root" "$2"; then
    _ns_lay "$file"
    tr ' ' '\n' <<<"${again# }" > "$(_ns_mark)"
    _ns_name
    for p in $again; do
      strih_session_apps_user_systemctl "$user" reset-failed "$p-*" 2>/dev/null || true
      if [ "$p" = vswitcher ]; then set -- "${VSWITCHER_ALWAYS[@]}"; else set --; fi
      strih_session_apps_user_systemctl "$user" restart "$@" "$p.target"
    done
    exit 0
  fi
  # the former file would stay open and the root could not close
  ! grep -q '^other ' <<<"$maps" || { echo "nstack: a program of the rig's TEST has the library loaded; nothing was changed" >&2; exit 1; }
  _csi_window "The library may be the former one."
  stopped=""
  # on every end: the root closes, tried once more when somebody held it, and only then what was stopped starts again
  trap 'rc=$?; ( rw_close ) || rc=1; [ "$(_csi_root_mode)" = ro ] || ( RW_WINDOW=1; rw_close ) || true
    if [ "$(_csi_root_mode)" != ro ]; then rc=1; elif [ -n "$stopped" ]; then systemctl start $stopped || rc=1; fi; exit "$rc"' EXIT
  _csi_open
  _ns_lay "$file"
  tr ' ' '\n' <<<"${again# }" > "$(_ns_mark)"
  for p in $again; do stopped="$stopped $p.service"; done
  # shellcheck disable=SC2086  # a list of units
  [ -z "$stopped" ] || systemctl stop $stopped
  _ns_name
  _csi_close
  if [ -n "$stopped" ]; then
    # shellcheck disable=SC2086
    systemctl reset-failed $stopped 2>/dev/null || true
    # shellcheck disable=SC2086
    systemctl start $stopped
    stopped=""
  fi
)

# nstack_self_grade ROOT BOX CACHE USER HOME -> one row: the file, and what the programs that run have in their memory.
nstack_self_grade() {
  local tag sha maps p program root="$1" bad=""
  _ns_pin "$root" || return 0
  _ns_is "$(_ns_lib)" "$sha" || bad="$NSTACK_LIB is not $tag;"
  maps="$(_ns_maps "$5")" program="$(_ns_user "$5" "$2")"
  for p in $(_ns_due); do grep -qx "$p new" <<<"$maps" || bad="$bad $p has not loaded it;"; done
  if [ -n "$program" ] && grep -qx "$program former" <<<"$maps" && [ "$(_ns_state "$program" "$4")" = active ]; then bad="$bad $program still runs on the former one;"; fi
  if [ -z "$bad" ]; then echo "OK|(nstack-release) it is the pinned one"; else echo "FAIL|(nstack-release) ${bad# }"; fi
}
