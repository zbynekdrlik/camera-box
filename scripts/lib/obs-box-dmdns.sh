#!/usr/bin/env bash
# airuleset:script-ok source-only lib (constants + functions, no top-level statements but its two sources);
# strict mode here would leak into the CALLER's shell, the sibling scripts/lib/*.sh convention.
#
# scripts/lib/obs-box-dmdns.sh -- issue 1670 (dstack issue 612, owner 15.12.2026: ONE Dante mDNS process on a PC).
# dstack's `dmdns` announces and answers the names of every dstack Dante device of the box (hub, OBS, dtray);
# they reach it on loopback TCP 18699. Binary and unit are the release's (scripts/dmdns-release.pin), unchanged.
# What our boxes need on top is one drop-in:
#   * Slice=dleg.slice -- the Dante leg filter refuses a program outside it (issue 1640, obs-box-dleg-slice.sh);
#   * Before= the hub and the desktop -- a device asks for dmdns ONCE at its start and else keeps its own mDNS
#     until its next restart. So a FIRST install takes effect only when hub and OBS restart after it;
#   * ExecStart= with --machine <box> -- without it dmdns warns and dcontroller groups it by address.
#
# Seams (tests/python/test_obs_box_dmdns_1670.py): OBS_BOX_DMDNS_ROOT (a prefix of the three installed files),
# OBS_BOX_DMDNS_CACHE, OBS_BOX_DMDNS_URL, OBS_BOX_DMDNS_STATUS_URL; systemctl and curl are looked up on PATH.

if ! declare -F strih_session_apps_put >/dev/null; then
  # shellcheck source=scripts/lib/strih-session-apps.sh
  . "$(dirname "${BASH_SOURCE[0]}")/strih-session-apps.sh"
fi
if ! declare -F obs_box_dleg_verdict >/dev/null; then
  # shellcheck source=scripts/lib/obs-box-dleg-slice.sh
  . "$(dirname "${BASH_SOURCE[0]}")/obs-box-dleg-slice.sh"
fi

OBS_BOX_DMDNS_BIN="/usr/local/bin/dmdns"
OBS_BOX_DMDNS_UNIT="/etc/systemd/system/dmdns.service"
OBS_BOX_DMDNS_DROPIN="/etc/systemd/system/dmdns.service.d/40-camera-box.conf"

# _obs_box_dmdns_pin ROOT KEY REGEX -> the pin's one value of KEY. rc 1 + a line when it is missing or malformed.
_obs_box_dmdns_pin() {
  local file="${1%/}/scripts/dmdns-release.pin" v
  v="$(sed -n "s/^$2=//p" "$file" 2>/dev/null)"
  [[ "$v" =~ $3 ]] || { echo "dmdns: no valid $2 in ${file} (issue 1670)" >&2; return 1; }
  printf '%s\n' "$v"
}

# _obs_box_dmdns_fetch ROOT TAG ASSET SHA256 -> the path of the asset, proved by SHA256. One already in the cache
# needs no network; nothing unproved stays.
_obs_box_dmdns_fetch() {
  local dir="${OBS_BOX_DMDNS_CACHE:-${1%/}/dmdns-release}/$2" file
  file="${dir}/$3"
  if [ "$(sha256sum "$file" 2>/dev/null | cut -d' ' -f1)" != "$4" ]; then
    mkdir -p "$dir" || return 1
    curl -fsSL --retry 3 --connect-timeout 15 -o "${file}.part" \
      "${OBS_BOX_DMDNS_URL:-https://github.com/zbynekdrlik/dstack/releases/download}/$2/$3" \
      || { rm -f "${file}.part"; echo "dmdns: $3 of $2 could not be downloaded (issue 1670)" >&2; return 1; }
    if [ "$(sha256sum "${file}.part" | cut -d' ' -f1)" != "$4" ]; then
      rm -f "${file}.part"; echo "dmdns: $3 of $2 is not the pinned one (issue 1670)" >&2; return 1
    fi
    mv -f "${file}.part" "$file" || return 1
  fi
  printf '%s\n' "$file"
}

# obs_box_dmdns_dropin_text UNIT BOX -> the drop-in. rc 1 when UNIT has not exactly one ExecStart= line, continues it
# on a next line, or names the machine itself.
obs_box_dmdns_dropin_text() {
  local exec
  exec="$(sed -n 's/^ExecStart=//p' "${1:?unit file required}")"
  [[ "${2:-}" =~ ^[abcdefghijklmnopqrstuvwxyz0123456789-]+$ ]] || { echo "dmdns: '${2:-}' is not a box name (issue 1670)" >&2; return 1; }
  if [ -z "$exec" ] || [[ "$exec" == *$'\n'* || "$exec" == *\\ || "$exec" == *--machine* ]]; then
    echo "dmdns: the release unit's ExecStart is not the one line this drop-in extends (issue 1670)" >&2; return 1
  fi
  printf '# issue 1670: camera-box, on top of the release unit\n[Unit]\nBefore=intercom-hub.service display-manager.service\n\n[Service]\nSlice=%s\nExecStart=\nExecStart=%s --machine %s\n' \
    "$OBS_BOX_DLEG_SLICE" "$exec" "$2"
}

# obs_box_dmdns_install ROOT BOX -> the pinned binary, unit and our drop-in, each written only when it differs, then
# enabled and running on them. The running binary is replaced by a rename. rc 1 + a stderr line on any failure.
obs_box_dmdns_install() {
  local root="${1:?tree required}" box="${2:?box name required}" pre="${OBS_BOX_DMDNS_ROOT:-}" tag bsha usha bin unit tmp w dmdns_changed=0
  tag="$(_obs_box_dmdns_pin "$root" DMDNS_RELEASE_TAG '^v[0123456789]+\.[0123456789]+\.[0123456789]+$')" \
    && bsha="$(_obs_box_dmdns_pin "$root" DMDNS_BINARY_SHA256 '^[0123456789abcdef]{64}$')" \
    && usha="$(_obs_box_dmdns_pin "$root" DMDNS_UNIT_SHA256 '^[0123456789abcdef]{64}$')" \
    && bin="$(_obs_box_dmdns_fetch "$root" "$tag" "dmdns-${tag}-linux-x86_64" "$bsha")" \
    && unit="$(_obs_box_dmdns_fetch "$root" "$tag" dmdns.service "$usha")" || return 1
  tmp="$(mktemp)" || return 1
  obs_box_dmdns_dropin_text "$unit" "$box" > "$tmp" || { rm -f "$tmp"; return 1; }
  mkdir -p "$(dirname "${pre}${OBS_BOX_DMDNS_BIN}")" "$(dirname "${pre}${OBS_BOX_DMDNS_DROPIN}")" || return 1
  if ! cmp -s "$bin" "${pre}${OBS_BOX_DMDNS_BIN}"; then
    if ! { install -m 0755 "$bin" "${pre}${OBS_BOX_DMDNS_BIN}.new" && mv -f "${pre}${OBS_BOX_DMDNS_BIN}.new" "${pre}${OBS_BOX_DMDNS_BIN}"; }; then
      echo "dmdns: ${OBS_BOX_DMDNS_BIN} could not be written (issue 1670)" >&2; return 1
    fi
    dmdns_changed=1
  fi
  w="$(strih_session_apps_put "$unit" "${pre}${OBS_BOX_DMDNS_UNIT}" 0644)" || return 1
  [ "$w" = unchanged ] || dmdns_changed=1
  w="$(strih_session_apps_put "$tmp" "${pre}${OBS_BOX_DMDNS_DROPIN}" 0644)" || { rm -f "$tmp"; return 1; }
  rm -f "$tmp"
  [ "$w" = unchanged ] || dmdns_changed=1
  if [ "$dmdns_changed" = 1 ]; then
    systemctl daemon-reload && systemctl enable dmdns.service && systemctl restart dmdns.service || return 1
    echo "  dmdns ${tag} installed and running; a Dante program uses it from its next start (issue 1670)"
  else
    systemctl enable --now dmdns.service || return 1
    echo "  dmdns ${tag} unchanged, running (issue 1670)"
  fi
}

# obs_box_dmdns_grade_report ROOT -> verify-strih, `(dmdns)` rows through the caller's ok/bad: the pinned binary,
# the unit running in dleg.slice, its status healthy with a program linked to it
# (dtray alone is no proof: it links on every box). Always rc 0.
obs_box_dmdns_grade_report() {
  local root="${1:?tree required}" pre="${OBS_BOX_DMDNS_ROOT:-}" want have show row
  want="$(_obs_box_dmdns_pin "$root" DMDNS_BINARY_SHA256 '^[0123456789abcdef]{64}$' 2>/dev/null || true)"
  have="$(sha256sum "${pre}${OBS_BOX_DMDNS_BIN}" 2>/dev/null | cut -d' ' -f1 || true)"
  if [ -n "$want" ] && [ "$have" = "$want" ]; then ok "(dmdns) the pinned binary is installed"
  else bad "(dmdns) ${OBS_BOX_DMDNS_BIN} is not the pinned one -- re-run setup-strih.sh (issue 1670)"; fi
  show="$(systemctl show -p LoadState -p ActiveState -p Slice -p ControlGroup dmdns.service 2>/dev/null || true)"
  row="$(obs_box_dleg_verdict dmdns "$show")"
  if grep -qx 'ActiveState=active' <<<"$show" && [ "${row%%|*}" = OK ]; then ok "(dmdns) ${row#*|}"
  else bad "(dmdns) not running as it should: ${row#*|} -- the Dante programs of the box announce themselves one by one (issue 1670)"; fi
  row="$(curl -fsS -m 3 "${OBS_BOX_DMDNS_STATUS_URL:-http://127.0.0.1:8712/api/status}" 2>/dev/null | obs_box_dmdns_status_verdict || true)"
  case "$row" in
    OK\|*) ok "(dmdns) ${row#*|}" ;;
    *) bad "(dmdns) ${row#*|}${row:+ }(issue 1670: its status on :8712)" ;;
  esac
}

# obs_box_dmdns_status_verdict < STATUS_JSON -> `OK|..` / `FAIL|..`. Unreadable = FAIL. Pure.
obs_box_dmdns_status_verdict() {
  python3 -c '
import json, sys
try:
    d = json.load(sys.stdin)
    apps = sorted({str(a.get("name") or a.get("app") or "?") if isinstance(a, dict) else str(a) for a in d["apps"]})
    health = d["health"]["state"] if isinstance(d["health"], dict) else d["health"]
except (ValueError, KeyError, TypeError) as e:
    print("FAIL|no readable status: %r" % e); sys.exit()
real = [a for a in apps if not a.startswith("dtray")]
if health != "ok":
    print("FAIL|health is %s" % health)
elif not real:
    print("FAIL|no Dante program is linked (%s): restart the hub and OBS after dmdns" % (", ".join(apps) or "none"))
else:
    print("OK|healthy, linked: %s" % ", ".join(apps))'
}
