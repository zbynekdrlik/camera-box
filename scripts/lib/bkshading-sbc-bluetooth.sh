#!/usr/bin/env bash
# airuleset:script-ok source-only lib (defines functions, no top-level statements that run anything);
# sourced by scripts/bkshading-provision-sbc.sh, which carries set -euo pipefail itself -- a `set -e`
# here would change the caller's shell options (the scripts/lib convention).
#
# scripts/lib/bkshading-sbc-bluetooth.sh -- issue 1556: the handheld Orange's Bluetooth transport, the
# camera-box side of shading v0.2.24 (shading issue 45; tests/fixtures/shading_pinned_rest/CONTRACT.md,
# "Bluetooth from the panel").
#
# WHY: on a gimbal handheld the gimbal holds the camera's USB-C, so the relay drives the camera over
# Bluetooth LE (owner exception 14.12.2026). Since v0.2.24 the operator switches the Orange between USB-C
# and Bluetooth and pairs the camera from the shading panel. The relay then writes
# `BKSHADING_TRANSPORT=rest|ble` and `BKSHADING_BLE_ADDRESS=<MAC>` into /etc/bkshading/relay.env ITSELF
# (the first line of a key replaced in place, duplicates dropped, a missing key appended, every other line
# byte for byte) and exits 75 for systemd's Restart=on-failure. So relay.env has two writers:
#   - camera-box's lines = bkshading_sbc_relay_env_text (bkshading-sbc-runtime.sh), graded byte for byte;
#   - the relay's own two lines, optional, validated strictly against the contract: the transport is
#     `rest` or `ble`, the address `AA:BB:CC:DD:EE:FF` in upper-case hex (what the relay writes), no key
#     twice, and `ble` only with an address (the relay refuses to start without one).
# --install rewrites camera-box's lines and keeps a VALID set of the relay's lines (a blind rewrite put
# the Orange back on USB-C and dropped its paired camera); an invalid set is dropped, named on stderr.

# bkshading_sbc_relay_env_is_relay_line LINE -> rc 0 when LINE carries one of the relay's own keys, whatever
# its value (the key = the text before the first `=`, trimmed: the relay's own reading of the file).
bkshading_sbc_relay_env_is_relay_line() {
  local key="${1%%=*}"
  key="${key#"${key%%[![:space:]]*}"}"
  key="${key%"${key##*[![:space:]]}"}"
  case "$key" in
    BKSHADING_TRANSPORT | BKSHADING_BLE_ADDRESS) return 0 ;;
  esac
  return 1
}

# bkshading_sbc_relay_env_split TEXT -> TEXT's lines, each prefixed `relay|` (one of the relay's keys) or
# `cbx|` (any other line: camera-box's, or one nobody owns), in file order. Pure.
bkshading_sbc_relay_env_split() {
  local line
  while IFS= read -r line || [ -n "$line" ]; do
    if bkshading_sbc_relay_env_is_relay_line "$line"; then
      printf 'relay|%s\n' "$line"
    else
      printf 'cbx|%s\n' "$line"
    fi
  done <<<"$1"
}

# bkshading_sbc_relay_env_problem RELAY_LINES -> the first reason the relay's lines (one per line, as
# found) are not a valid set, or nothing (rc 0) when they are; rc 1 with the reason. Pure.
bkshading_sbc_relay_env_problem() {
  local line key seen="" ble=0 addr=0 hex='[0123456789ABCDEF][0123456789ABCDEF]'
  [ -n "$1" ] || return 0
  while IFS= read -r line; do
    key="${line%%=*}"
    # shellcheck disable=SC2254 # $hex is a bracket glob on purpose (one upper-case hex digit pair)
    case "$line" in
      BKSHADING_TRANSPORT=rest) ;;
      BKSHADING_TRANSPORT=ble) ble=1 ;;
      BKSHADING_BLE_ADDRESS=$hex:$hex:$hex:$hex:$hex:$hex) addr=1 ;;
      *)
        printf "'%s' is malformed (the contract: BKSHADING_TRANSPORT=rest|ble, BKSHADING_BLE_ADDRESS=AA:BB:CC:DD:EE:FF in upper-case hex)\n" "$line"
        return 1
        ;;
    esac
    case " $seen " in
      *" $key "*)
        printf '%s twice (one line per key)\n' "$key"
        return 1
        ;;
    esac
    seen="$seen $key"
  done <<<"$1"
  if [ "$ble" = 1 ] && [ "$addr" = 0 ]; then
    printf 'BKSHADING_TRANSPORT=ble without a BKSHADING_BLE_ADDRESS line (the relay refuses to start)\n'
    return 1
  fi
}

# bkshading_sbc_relay_env_lines PREFIX SPLIT -> the lines of SPLIT (bkshading_sbc_relay_env_split output)
# that carry PREFIX (`relay` or `cbx`), the prefix removed. Pure.
bkshading_sbc_relay_env_lines() {
  local line
  while IFS= read -r line; do
    case "$line" in
      "$1|"*) printf '%s\n' "${line#"$1|"}" ;;
    esac
  done <<<"$2"
}

# bkshading_sbc_relay_env_foreign_lines CBX_LINES -> the lines of CBX_LINES that are not camera-box's own
# (not a line of bkshading_sbc_relay_env_text), in file order. Pure.
bkshading_sbc_relay_env_foreign_lines() {
  local line want
  want="$(bkshading_sbc_relay_env_text)"
  while IFS= read -r line; do
    [ -n "$line" ] || continue
    grep -qxF -- "$line" <<<"$want" || printf '%s\n' "$line"
  done <<<"$1"
}

# bkshading_sbc_relay_env_words RELAY_LINES -> the relay's lines on one line, space-separated, or `none
# (USB-C, the default)`. Pure.
bkshading_sbc_relay_env_words() {
  if [ -z "$1" ]; then
    printf '%s\n' 'none (USB-C, the default)'
  else
    printf '%s\n' "$(printf '%s' "$1" | tr '\n' ' ')"
  fi
}

# bkshading_sbc_relay_env_install PATH -> write PATH = camera-box's lines + the relay's own lines found in
# the current PATH when they are a valid set (temp file + rename, 0644). An invalid set and every line
# that is neither camera-box's nor the relay's is dropped, each named on stderr. rc 1 on a write failure.
bkshading_sbc_relay_env_install() {
  local path="$1" old="" split relay foreign why line kept=""
  [ ! -r "$path" ] || old="$(<"$path")"
  split="$(bkshading_sbc_relay_env_split "$old")"
  relay="$(bkshading_sbc_relay_env_lines relay "$split")"
  foreign="$(bkshading_sbc_relay_env_foreign_lines "$(bkshading_sbc_relay_env_lines cbx "$split")")"
  while IFS= read -r line; do
    [ -z "$line" ] || echo "  NOTE: dropped a line of $path that is not camera-box's or the relay's: '$line'" >&2
  done <<<"$foreign"
  if why="$(bkshading_sbc_relay_env_problem "$relay")"; then
    kept="$relay"
  else
    echo "  WARNING: $path: $why -- dropped the relay's own lines, the Orange runs on USB-C after the reboot" >&2
    while IFS= read -r line; do
      echo "  WARNING: dropped '$line' (switch the transport again from the shading panel)" >&2
    done <<<"$relay"
  fi
  mkdir -p "$(dirname "$path")" || return 1
  { bkshading_sbc_relay_env_text && { [ -z "$kept" ] || printf '%s\n' "$kept"; }; } >"$path.new" \
    && chmod 0644 "$path.new" && mv -f "$path.new" "$path" \
    || { rm -f "$path.new"; echo "ERROR: could not write $path" >&2; return 1; }
  echo "  wrote $path (the relay registers with $(bkshading_sbc_register_url); the relay's own lines: $(bkshading_sbc_relay_env_words "$kept"))"
}

# bkshading_sbc_relay_env_check PATH -> one OK row (naming the relay's own lines), or a FAIL row per gap on
# stderr; rc 1 on any FAIL. camera-box's lines are graded byte for byte, the relay's against the contract.
bkshading_sbc_relay_env_check() {
  local path="$1" text split cbx relay foreign why line fail=0
  if [ ! -r "$path" ]; then
    echo "FAIL: $path missing or differs (the relay would not announce itself to the shading service) -- re-run --install" >&2
    return 1
  fi
  text="$(<"$path")"
  split="$(bkshading_sbc_relay_env_split "$text")"
  cbx="$(bkshading_sbc_relay_env_lines cbx "$split")"
  relay="$(bkshading_sbc_relay_env_lines relay "$split")"
  if [ "$cbx" != "$(bkshading_sbc_relay_env_text)" ]; then
    echo "FAIL: $path missing or differs (the relay would not announce itself to the shading service) -- re-run --install" >&2
    foreign="$(bkshading_sbc_relay_env_foreign_lines "$cbx")"
    while IFS= read -r line; do
      [ -z "$line" ] || echo "      not camera-box's line and not the relay's: '$line'" >&2
    done <<<"$foreign"
    fail=1
  fi
  if ! why="$(bkshading_sbc_relay_env_problem "$relay")"; then
    echo "FAIL: $path: the relay's own lines: $why -- switch the transport again from the shading panel, or re-run --install (drops them: USB-C)" >&2
    fail=1
  fi
  [ "$fail" = 0 ] || return 1
  echo "OK: $path registers the relay with $(bkshading_sbc_register_url); the relay's own lines: $(bkshading_sbc_relay_env_words "$relay")"
}
