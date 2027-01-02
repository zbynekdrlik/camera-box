#!/usr/bin/env bash
# airuleset:script-ok source-only lib (defines the strih-tally constants, the setup-strih step 16f
# install and the verify-strih item 42 grader; no top-level statements besides constants) -- the
# sibling scripts/lib/*.sh convention of NOT setting `set -euo pipefail` here: sourcing runs in the
# CALLER's shell, so strict mode would leak into it. setup-strih.sh / verify-strih.sh set their own.
# Every function checks its own return codes.
#
# scripts/lib/strih-tally.sh -- issue 1417 (owner 12.10.2026): the camera tally lights driven by the
# strih OBS, on every box of the strih ROLE (strih-snv, strih-pp; never stream-pp -- the role gate is
# `obs_box_step_applies 16f` in scripts/lib/obs-box-role.sh). Issue 1599 (owner 14.12.2026): the tally
# code is the project zbynekdrlik/tally; camera-box installs only its PINNED release
# (scripts/tally-release.pin, scripts/lib/tally-release.sh): every installed service file, unit
# template and firmware image is the pin's, graded against the pin. A tally change goes to that project.
#
#   * strih-tally.service (system unit, User = the operator, rendered from the release's
#     systemd/strih-tally.service.in) runs the release's strih_tally.py: a WebSocket relay on :9240 +
#     an obs-websocket client to the local strih OBS, plus GET /state. Issue 1606 (tally v0.1.1): and
#     dcontroller's rig-service contract v2 on :9247 (GET /api/status, PUT /api/state: its own on/off,
#     kept in the unit's StateDirectory=strih-tally) through the release's rig_contract.py, installed
#     beside it. The unit's ONE ExecStart gets `--machine-name <box> --machine-address <addr>...` =
#     the box's mediabox identity (tally_machine_identity), what /etc/mediabox/machine.json will hold.
#   * strih-tally-mdns.service runs `avahi-publish -a -R atemrpi.local <STRIH_IP>`: older firmware
#     dials that name. The address comes from /etc/default/strih-tally (STRIH_TALLY_IP = the box
#     fact STRIH_IP), camera-box's own file.
#
#   * strih_tally_install -- setup-strih step 16f (as root): the apt packages python3-websockets (the
#     service), python3-websocket (item 42's OBS read) + avahi-utils only when missing, an import
#     preflight of the websockets asyncio API, the release's three python files into
#     /usr/local/lib/camera-box, both units and the default file -- each written only when its bytes or
#     mode differ (strih_session_apps_put) -- then a daemon-reload after a write, a try-restart of a unit
#     whose files changed (a running one moves onto them, a stopped one is not started by it), and
#     `enable --now` of a unit not yet enabled / `start` of an enabled one. Tally is production function
#     with no TEST/EVENT dependency, so this step is NOT enable-only. The release comes from
#     <tree>/tally-release/<tag>/ (the strih deploy stages it there), else it is fetched; a release that
#     cannot be read fails the step.
#     Issue 1578 v3: then the tally firmware -- /etc/camera-box/tally-wifi.conf (root 0600, its OTA=
#     the password the service pushes updates with; the unit reads it as the credential `tally-wifi`,
#     the value from the env CAMBOX_TALLY_WIFI_OTA through `sudo --preserve-env=...`, an unset one keeps
#     the box's) ALWAYS, then the pinned firmware dir into /usr/local/lib/camera-box/tally: a fetch
#     failure is a WARNING (the lights work, they are only not updated), item 42's (tally-firmware) row
#     fails it. A conf change restarts the service.
#   * strih_tally_grade_rows / _report -- verify-strih item 42, 7 rows:
#       (tally-units) both units enabled + active, the installed files equal to the pinned release's;
#       (tally-port)  GET :9240/state answers with obs_connected=true and at least one camera input
#                     mapped by its NDI source name (none mapped = the lights can never light);
#       (tally-mdns)  atemrpi.local resolves to this box's STRIH_IP and nothing else (avahi-resolve
#                     returns one answer: another device answering the name shows as its address);
#       (tally-obs)   the service's program SCENE equals the strih OBS's own (GetCurrentProgramScene);
#       (tally-firmware) the installed version + every image's sha256 = the tally pin's, flashers
#                     complete, the conf root 0600 (tally_fw_verdict, the cambox (be) grade);
#       (tally-lights) /state lists the joined lights: FAIL when two lights claim one tally id (both
#                     show the same camera), else OK naming each light and its firmware;
#       (tally-contract) issue 1606: GET :9247/api/status answers contract 2, a state and this box's
#                     machine (tally_contract_grade); an HTTP error is named by its code. A service
#                     switched OFF through the contract is a WARN (a legal state, never a FAIL, but no
#                     light can light: the caller's warn(), verify-strih counts it in its summary), and
#                     (tally-port), (tally-lights), (tally-obs) are NOTEs: off stops the OBS client and
#                     the :9240 relay by design (contract section 3).
#
# Test seams (tests/python/test_strih_tally_install_1417.py): STRIH_TALLY_FW_ROOT (a prefix for the
# firmware dir + conf, empty), STRIH_TALLY_PREFIX
# (/usr/local/lib/camera-box), STRIH_TALLY_UNIT_DIR (/etc/systemd/system), STRIH_TALLY_DEFAULT_FILE
# (/etc/default/strih-tally), STRIH_TALLY_SYSTEMCTL (systemctl), STRIH_TALLY_PYTHON (/usr/bin/python3,
# the interpreter the unit runs), STRIH_TALLY_STATE_URL (http://127.0.0.1:9240/state),
# STRIH_TALLY_CONTRACT_URL (http://127.0.0.1:9247/api/status, issue 1606),
# STRIH_TALLY_RESOLVE_CMD (avahi-resolve -4 -n atemrpi.local), STRIH_TALLY_OBS_PROGRAM_CMD (default:
# a websocket-client read of the strih OBS on :4455), STRIH_TALLY_RETRY_SLEEP (1 s); the release lib's
# TALLY_RELEASE_PIN_FILE / TALLY_RELEASE_URL / TALLY_RELEASE_CACHE / TALLY_MACHINE_MANIFEST; `dpkg-query` and `apt-get` are
# looked up on PATH.

# The write-if-changed installer lives in the session-apps lib.
if ! declare -F strih_session_apps_put >/dev/null; then
  # shellcheck source=scripts/lib/strih-session-apps.sh
  . "$(dirname "${BASH_SOURCE[0]}")/strih-session-apps.sh"
fi
if ! declare -F tally_fw_install >/dev/null; then
  # shellcheck source=scripts/lib/tally-firmware.sh
  . "$(dirname "${BASH_SOURCE[0]}")/tally-firmware.sh"
fi

STRIH_TALLY_UNIT="strih-tally.service"
STRIH_TALLY_MDNS_UNIT="strih-tally-mdns.service"
STRIH_TALLY_UNIT_TEMPLATE="strih-tally.service.in"
STRIH_TALLY_FILES=(scripts/strih_tally.py scripts/strih_tally_decision.py scripts/rig_contract.py)
STRIH_TALLY_PACKAGES=(python3-websockets python3-websocket avahi-utils)
STRIH_TALLY_NAME="atemrpi.local"

strih_tally_prefix() { printf '%s' "${STRIH_TALLY_PREFIX:-/usr/local/lib/camera-box}"; }
strih_tally_unit_dir() { printf '%s' "${STRIH_TALLY_UNIT_DIR:-/etc/systemd/system}"; }
strih_tally_default_file() { printf '%s' "${STRIH_TALLY_DEFAULT_FILE:-/etc/default/strih-tally}"; }
strih_tally_systemctl() { "${STRIH_TALLY_SYSTEMCTL:-systemctl}" "$@"; }

# strih_tally_unit_text SVC USER MACHINE_FLAGS -> the tally unit as installed: the template
# SVC/systemd/... (SVC = the extracted pinned release) with its ONE `User=@USER@` line filled in and,
# issue 1606, MACHINE_FLAGS (strih_tally_machine_flags) appended to its ONE ExecStart= line. rc 1 + a
# stderr line when the template is missing or malformed, or names the machine / the state file itself
# (camera-box's options would then come twice).
strih_tally_unit_text() {
  local repo="${1:?release dir required}" user="${2:?user required}" flags="${3:-}" tpl n opt
  tpl="${repo}/systemd/${STRIH_TALLY_UNIT_TEMPLATE}"
  [ -f "$tpl" ] || { echo "strih-tally: ${tpl} not found" >&2; return 1; }
  n="$(grep -c '^User=@USER@$' "$tpl" || true)"
  [ "$n" = 1 ] || { echo "strih-tally: ${tpl} must hold exactly one User=@USER@ line (found ${n})" >&2; return 1; }
  [[ "$user" =~ ^[a-z_][a-z0-9_-]*$ ]] || { echo "strih-tally: '${user}' is not a user name" >&2; return 1; }
  n="$(grep -c '^ExecStart=' "$tpl" || true)"
  [ "$n" = 1 ] || { echo "strih-tally: ${tpl} must hold exactly one ExecStart= line (found ${n}, issue 1606)" >&2; return 1; }
  if grep -qE '^ExecStart=.*\\[[:space:]]*$' "$tpl"; then
    echo "strih-tally: ${tpl}'s ExecStart= continues on the next line (a trailing backslash): the machine options would land on its first line only (issue 1606)" >&2
    return 1
  fi
  for opt in --machine-name --machine-address --state-file; do
    if grep -qE "^ExecStart=.*[[:space:]]${opt}([[:space:]=]|\$)" "$tpl"; then
      echo "strih-tally: the release's ExecStart sets ${opt} itself: camera-box would give it twice (issue 1606)" >&2
      return 1
    fi
  done
  # the explicit characters of tally_machine_flags_of: a range like [a-z] matches an accented letter
  # under en_US.UTF-8
  [[ "$flags" =~ ^--machine-name\ [abcdefghijklmnopqrstuvwxyz0123456789-]+(\ --machine-address\ [0123456789.]+)+$ ]] \
    || { echo "strih-tally: '${flags}' are not the machine options (issue 1606)" >&2; return 1; }
  sed -e "s/^User=@USER@\$/User=${user}/" -e "s/^\(ExecStart=.*\)\$/\1 ${flags}/" "$tpl"
}

# strih_tally_machine_flags REPO -> the loaded box's machine as the release's options (issue 1606):
# tally_machine_identity of the box (its mediabox identity) through tally_machine_flags_of. rc 1 + a
# stderr line when it cannot be read.
strih_tally_machine_flags() {
  local box ident
  box="$(strih_box_loaded_name)" || return 1
  ident="$(tally_machine_identity "${1:?repo root required}" "$box")" || return 1
  # shellcheck disable=SC2086  # the identity's words, checked by tally_machine_identity
  tally_machine_flags_of $ident
}

# strih_tally_default_text -> the mDNS unit's EnvironmentFile: the loaded box's STRIH_IP.
strih_tally_default_text() {
  local ip
  ip="$(strih_lx_ip)" || return 1
  [[ "$ip" =~ ^[0123456789]{1,3}(\.[0123456789]{1,3}){3}$ ]] \
    || { echo "strih-tally: STRIH_IP '${ip}' is not an IPv4 address" >&2; return 1; }
  printf 'STRIH_TALLY_IP=%s\n' "$ip"
}

strih_tally_missing_packages() {
  local p
  for p in "${STRIH_TALLY_PACKAGES[@]}"; do
    [ "$(dpkg-query -W -f='${Status}' "$p" 2>/dev/null || true)" = "install ok installed" ] || printf '%s\n' "$p"
  done
  return 0
}

# _strih_tally_put_text TEXT DST -> strih_session_apps_put of TEXT (0644); prints written / unchanged.
_strih_tally_put_text() {
  local text="$1" dst="$2" tmp w
  tmp="$(mktemp)" || { echo "strih-tally: mktemp failed" >&2; return 1; }
  printf '%s\n' "$text" > "$tmp" || { rm -f "$tmp"; echo "strih-tally: cannot write ${tmp}" >&2; return 1; }
  w="$(strih_session_apps_put "$tmp" "$dst" 0644)" || { rm -f "$tmp"; return 1; }
  rm -f "$tmp"
  printf '%s' "$w"
}

# --- setup-strih step 16f -------------------------------------------------------------------------------

# strih_tally_install REPO DESKTOP_USER -> see the header (REPO = the tree holding the tally pin). One
# line per action. rc 1 + a stderr line on a release that cannot be read, a package that will not
# install, a python without the websockets asyncio API, a failed write or a failed systemctl call.
strih_tally_install() {
  local repo="${1:?repo root required}" user="${2:?desktop user required}" svc rc=0
  svc="$(mktemp -d)" || { echo "strih-tally: mktemp failed" >&2; return 1; }
  if ! tally_release_service "$repo" "$svc"; then
    rm -rf "$svc"
    echo "strih-tally: the pinned tally release could not be read (above, issue 1599)" >&2
    return 1
  fi
  echo "  the tally release $(tally_pin_tag "$repo") (scripts/tally-release.pin, issue 1599)"
  _strih_tally_install_from "$svc" "$repo" "$user" || rc=$?
  rm -rf "$svc"
  return "$rc"
}

# _strih_tally_install_from SVC REPO DESKTOP_USER -> strih_tally_install from the extracted release SVC.
_strih_tally_install_from() {
  local svc="$1" repo="$2" user="$3"
  local prefix unitdir deffile rel w missing text unit flags tally_changed=0 mdns_changed=0 u
  local -a restart=() to_enable=() to_start=()
  prefix="$(strih_tally_prefix)"
  unitdir="$(strih_tally_unit_dir)"
  deffile="$(strih_tally_default_file)"
  for rel in "${STRIH_TALLY_FILES[@]}" "systemd/${STRIH_TALLY_MDNS_UNIT}" "systemd/${STRIH_TALLY_UNIT_TEMPLATE}"; do
    [ -f "${svc}/${rel}" ] || { echo "strih-tally: ${rel} not found in the pinned release" >&2; return 1; }
  done
  # issue 1606: the unit (with the box's machine) is rendered before anything is written
  flags="$(strih_tally_machine_flags "$repo")" || return 1
  unit="$(strih_tally_unit_text "$svc" "$user" "$flags")" || return 1

  missing="$(strih_tally_missing_packages)"
  if [ -n "$missing" ]; then
    echo "  installing ${missing//$'\n'/ }"
    # shellcheck disable=SC2086  # one word per package name
    DEBIAN_FRONTEND=noninteractive apt-get install -y $missing || {
      echo "strih-tally: apt-get install ${missing//$'\n'/ } failed" >&2; return 1; }
  fi
  "${STRIH_TALLY_PYTHON:-/usr/bin/python3}" -c 'import websockets.asyncio.server, websockets.asyncio.client' || {
    echo "strih-tally: ${STRIH_TALLY_PYTHON:-/usr/bin/python3} cannot import the websockets asyncio API (package python3-websockets)" >&2
    return 1; }
  echo "  websockets asyncio API importable (${STRIH_TALLY_PACKAGES[*]})"

  install -d -m 0755 "$prefix" "$unitdir" "$(dirname "$deffile")" || {
    echo "strih-tally: cannot create ${prefix} / ${unitdir} / $(dirname "$deffile")" >&2; return 1; }
  for rel in "${STRIH_TALLY_FILES[@]}"; do
    w="$(strih_session_apps_put "${svc}/${rel}" "${prefix}/$(basename "$rel")" 0644)" || return 1
    echo "  ${prefix}/$(basename "$rel") ${w}"
    [ "$w" = written ] && tally_changed=1
  done
  w="$(_strih_tally_put_text "$unit" "${unitdir}/${STRIH_TALLY_UNIT}")" || return 1
  echo "  ${unitdir}/${STRIH_TALLY_UNIT} ${w} (User=${user}, ${flags})"
  [ "$w" = written ] && tally_changed=1
  w="$(strih_session_apps_put "${svc}/systemd/${STRIH_TALLY_MDNS_UNIT}" "${unitdir}/${STRIH_TALLY_MDNS_UNIT}" 0644)" || return 1
  echo "  ${unitdir}/${STRIH_TALLY_MDNS_UNIT} ${w}"
  [ "$w" = written ] && mdns_changed=1
  text="$(strih_tally_default_text)" || return 1
  w="$(_strih_tally_put_text "$text" "$deffile")" || return 1
  echo "  ${deffile} ${w} (${text})"
  [ "$w" = written ] && mdns_changed=1

  strih_tally_firmware_install "$repo" || return 1
  [ "${STRIH_TALLY_CONF_CHANGED:-0}" = 1 ] && tally_changed=1

  if [ "$tally_changed" = 1 ] || [ "$mdns_changed" = 1 ]; then
    strih_tally_systemctl daemon-reload || { echo "strih-tally: systemctl daemon-reload failed" >&2; return 1; }
    [ "$tally_changed" = 1 ] && restart+=("$STRIH_TALLY_UNIT")
    [ "$mdns_changed" = 1 ] && restart+=("$STRIH_TALLY_MDNS_UNIT")
    # only a RUNNING unit is restarted onto the new files; a stopped one is started below
    strih_tally_systemctl try-restart "${restart[@]}" || {
      echo "strih-tally: systemctl try-restart ${restart[*]} failed" >&2; return 1; }
    echo "  try-restart ${restart[*]}"
  fi
  for u in "$STRIH_TALLY_UNIT" "$STRIH_TALLY_MDNS_UNIT"; do
    if [ "$(strih_tally_systemctl is-enabled "$u" 2>/dev/null || true)" = enabled ]; then
      to_start+=("$u")
    else
      to_enable+=("$u")
    fi
  done
  if [ "${#to_enable[@]}" -gt 0 ]; then
    strih_tally_systemctl enable --now "${to_enable[@]}" || {
      echo "strih-tally: systemctl enable --now ${to_enable[*]} failed" >&2; return 1; }
    echo "  enabled + started ${to_enable[*]}"
  fi
  if [ "${#to_start[@]}" -gt 0 ]; then
    # a no-op on a running unit: tally runs always, so a stopped one is started
    strih_tally_systemctl start "${to_start[@]}" || {
      echo "strih-tally: systemctl start ${to_start[*]} failed" >&2; return 1; }
    echo "  running ${to_start[*]}"
  fi
  return 0
}

# strih_tally_firmware_install REPO -> issue 1578 v3: the conf (always: the unit's LoadCredential=
# needs it), then the pinned firmware dir (issue 1599). Sets STRIH_TALLY_CONF_CHANGED=1 when the conf's
# values changed. rc 1 only when the conf cannot be written or a fetched firmware cannot be installed.
strih_tally_firmware_install() {
  local repo="${1:?repo root required}" root="${STRIH_TALLY_FW_ROOT:-}" out tmp
  STRIH_TALLY_CONF_CHANGED=0
  # the strih needs only OTA=: the venue WiFi never lands here, whatever the caller's env holds
  if [ -n "${STRIH_TALLY_CONF_STAYS:-}" ]; then out="${TALLY_FW_CONF} is left as it is, unread"   # issue 1791: the self-install
  else out="$(unset CAMBOX_TALLY_WIFI_SSID CAMBOX_TALLY_WIFI_PASSWORD; tally_fw_conf_write "$root")" || { echo "strih-tally: ${root}${TALLY_FW_CONF} could not be written (issue 1578)" >&2; return 1; }; fi
  echo "  ${out}"
  [[ "$out" == *" updated: "* ]] && STRIH_TALLY_CONF_CHANGED=1
  tmp="$(mktemp -d)" || { echo "strih-tally: mktemp failed" >&2; return 1; }
  if ! tally_fw_fetch "$tmp/fw" "$repo"; then
    rm -rf "$tmp"
    echo "  WARNING: the pinned tally firmware could not be fetched (the line above); the lights work but are never updated -- item 42 (tally-firmware) fails (issue 1599)"
    return 0
  fi
  tally_fw_install "$tmp/fw" "$root" || { rm -rf "$tmp"; echo "strih-tally: the tally firmware could not be installed" >&2; return 1; }
  rm -rf "$tmp"
  echo "  tally firmware v$(tr -d '[:space:]' < "${root}${TALLY_FW_DIR}/FIRMWARE_VERSION") ($(tally_pin_tag "$repo")) -> ${root}${TALLY_FW_DIR} (issue 1599)"
}

# --- verify-strih item 42 -------------------------------------------------------------------------------

# strih_tally_state_read URL -> two lines from GET URL: `<obs_connected> <pgm> <pvw> <tallies>
# <camera_inputs>` and the program scene (empty when null); EMPTY when it does not answer a JSON
# object. Always rc 0.
strih_tally_state_read() {
  local url="${1:?url required}"
  python3 -c 'import json, sys, urllib.request
try:
    with urllib.request.urlopen(sys.argv[1], timeout=3) as r:
        j = json.loads(r.read().decode("utf-8", "replace"))
except Exception:
    sys.exit(0)
if not isinstance(j, dict):
    sys.exit(0)
t = j.get("tallies")
c = j.get("camera_inputs")
print("true" if j.get("obs_connected") is True else "false", j.get("pgm"), j.get("pvw"),
      len(t) if isinstance(t, list) else 0, c if isinstance(c, int) and not isinstance(c, bool) else 0)
print(str(j.get("program_scene") or "").replace("\n", " "))' "$url" 2>/dev/null || true
}

# strih_tally_lights_row URL -> the (tally-lights) row from GET URL's lights + duplicate_ids (issue
# 1578 v3). Always rc 0.
strih_tally_lights_row() {
  python3 -c 'import json, sys, urllib.request
try:
    with urllib.request.urlopen(sys.argv[1], timeout=3) as r:
        j = json.loads(r.read().decode("utf-8", "replace"))
    lights, dups = j.get("lights"), j.get("duplicate_ids")
    assert isinstance(lights, list) and isinstance(dups, dict)
except Exception:
    print("FAIL|(tally-lights) %s carries no light list: the installed strih_tally.py predates issue 1578 v3" % sys.argv[1])
    sys.exit(0)
def name(lt):
    return "%s id=%s fw=%s %s" % (lt.get("name"), lt.get("id"), lt.get("fw") or "1/2", lt.get("src") or "?")
if dups:
    print("FAIL|(tally-lights) duplicate tally id(s): %s -- those lights show the same camera; set the DIP switches or plug each into its own cambox (issue 1578)"
          % "; ".join("id %s on %s" % (k, ", ".join(v)) for k, v in sorted(dups.items())))
else:
    print("OK|(tally-lights) %d light(s), no duplicate id%s" % (len(lights), (": " + "; ".join(name(lt) for lt in lights)) if lights else ""))
' "$1" 2>/dev/null || printf 'FAIL|(tally-lights) the light list could not be read\n'
}

# strih_tally_contract_read URL -> the body of GET URL (the contract's /api/status, issue 1606) on one
# line; `HTTP <code>` for an HTTP error answer (tally_contract_grade names it); EMPTY when nothing
# answers. Always rc 0.
strih_tally_contract_read() {
  python3 -c 'import sys, urllib.error, urllib.request
try:
    with urllib.request.urlopen(sys.argv[1], timeout=3) as r:
        body = r.read(65536).decode("utf-8", "replace")
except urllib.error.HTTPError as e:
    print("HTTP %d" % e.code)
    sys.exit(0)
except Exception:
    sys.exit(0)
print(" ".join(body.splitlines()))' "${1:?url required}" 2>/dev/null || true
}

# strih_tally_resolve -> the addresses the resolver answers for atemrpi.local, one per line. Always rc 0.
strih_tally_resolve() {
  local -a cmd
  read -r -a cmd <<<"${STRIH_TALLY_RESOLVE_CMD:-avahi-resolve -4 -n ${STRIH_TALLY_NAME}}"
  { timeout 8 "${cmd[@]}" 2>/dev/null || true; } | awk 'NF >= 2 { print $2 }'
}

# strih_tally_obs_program -> the strih OBS's own program scene name, EMPTY when OBS does not answer.
# Always rc 0.
# strih_tally_program_row SCENE -> the (tally-obs) row where vswitcher cuts (CUTTER=vswitcher, issue 1676): the
# lamps' program SCENE ("Cam 2") against vswitcher's own ("cam2"). A program that is no camera is a NOTE.
strih_tally_program_row() {
  local got
  got="$(curl -fsS --max-time 5 "${STRIH_VSWITCHER_STATE_URL:-http://127.0.0.1:8780/api/v1/state}" 2>/dev/null \
    | python3 -c 'import json, sys; print(json.load(sys.stdin)["program"])' 2>/dev/null)" || got=""
  if [ -z "$got" ]; then
    printf 'FAIL|(tally-obs) vswitcher cuts and does not say its program on :8780 -- strih-cutter status\n'
  elif ! [[ "$got" =~ ^cam[0-9]+$ ]]; then
    printf "NOTE|(tally-obs) vswitcher's program is '%s', no camera: no lamp to compare\n" "$got"
  elif [ "Cam ${got#cam}" = "$1" ]; then
    printf "OK|(tally-obs) the service's program scene '%s' = the program of vswitcher\n" "$1"
  else
    printf "FAIL|(tally-obs) the service reads program '%s' but vswitcher's program is '%s' -- the tally lights show the wrong camera; journalctl -u %s\n" \
      "$1" "$got" "${STRIH_TALLY_UNIT:-strih-tally}"
  fi
}

strih_tally_obs_program() {
  local -a cmd
  if [ -n "${STRIH_TALLY_OBS_PROGRAM_CMD:-}" ]; then
    read -r -a cmd <<<"$STRIH_TALLY_OBS_PROGRAM_CMD"
    timeout 10 "${cmd[@]}" 2>/dev/null | head -n 1 || true
    return 0
  fi
  timeout 10 python3 -c 'import json, sys
from websocket import create_connection
ws = create_connection(sys.argv[1], timeout=5)
json.loads(ws.recv())
ws.send(json.dumps({"op": 1, "d": {"rpcVersion": 1, "eventSubscriptions": 0}}))
json.loads(ws.recv())
ws.send(json.dumps({"op": 6, "d": {"requestType": "GetCurrentProgramScene", "requestId": "v42"}}))
while True:
    m = json.loads(ws.recv())
    if m.get("op") == 7 and (m.get("d") or {}).get("requestId") == "v42":
        r = m["d"].get("responseData") or {}
        print(r.get("currentProgramSceneName") or r.get("sceneName") or "")
        break
ws.close()' ws://127.0.0.1:4455 2>/dev/null || true
}

# strih_tally_grade_rows REPO DESKTOP_USER -> verify-strih rows `OK|text` or `FAIL|text`
# (strih_tally_row_count of them), graded against the tally pin of REPO. Always rc 0.
strih_tally_grade_rows() {
  local repo="${1:?repo root required}" user="${2:?desktop user required}" svc
  svc="$(mktemp -d)" || svc=""
  if [ -n "$svc" ] && ! tally_release_service "$repo" "$svc"; then
    rm -rf "$svc"
    svc=""
  fi
  _strih_tally_grade_rows_from "$svc" "$repo" "$user"
  [ -z "$svc" ] || rm -rf "$svc"
  return 0
}

# _strih_tally_grade_rows_from SVC REPO DESKTOP_USER -> the rows, the files graded against SVC (the
# extracted pinned release; an empty SVC = the release could not be read, a (tally-units) FAIL).
_strih_tally_grade_rows_from() {
  local svc="$1" repo="$2" user="$3"
  local prefix unitdir deffile rel st bad_files="" tmp u en act units_ok=1 states="" ip url state head scene text
  local obs_program addrs n i fwroot fwwant tag flags curl_c ident cgrade cword crow off_why
  tag="$(tally_pin_tag "$repo" 2>/dev/null || true)"
  prefix="$(strih_tally_prefix)"
  unitdir="$(strih_tally_unit_dir)"
  deffile="$(strih_tally_default_file)"
  tmp="$(mktemp)"
  if [ -n "$svc" ]; then
    for rel in "${STRIH_TALLY_FILES[@]}"; do
      st="$(strih_session_app_file_state "${prefix}/$(basename "$rel")" "${svc}/${rel}")"
      [ "$st" = ok ] || bad_files="${bad_files} $(basename "$rel")=${st}"
    done
    # the same text the install writes: one trailing newline (`$(...)` strips them, printf adds one)
    if ! flags="$(strih_tally_machine_flags "$repo" 2>/dev/null)"; then
      st=machine-identity-unreadable
    elif text="$(strih_tally_unit_text "$svc" "$user" "$flags" 2>/dev/null)" && printf '%s\n' "$text" > "$tmp"; then
      st="$(strih_session_app_file_state "${unitdir}/${STRIH_TALLY_UNIT}" "$tmp")"
    else
      st=template-broken
    fi
    [ "$st" = ok ] || bad_files="${bad_files} ${STRIH_TALLY_UNIT}=${st}"
    st="$(strih_session_app_file_state "${unitdir}/${STRIH_TALLY_MDNS_UNIT}" "${svc}/systemd/${STRIH_TALLY_MDNS_UNIT}")"
    [ "$st" = ok ] || bad_files="${bad_files} ${STRIH_TALLY_MDNS_UNIT}=${st}"
  else
    bad_files=" release-unreadable (the pinned tally release ${tag:-?}, scripts/tally-release.pin)"
  fi
  if strih_tally_default_text > "$tmp" 2>/dev/null; then
    st="$(strih_session_app_file_state "$deffile" "$tmp")"
  else
    st=fact-unreadable
  fi
  [ "$st" = ok ] || bad_files="${bad_files} $(basename "$deffile")=${st}"
  rm -f "$tmp"
  for u in "$STRIH_TALLY_UNIT" "$STRIH_TALLY_MDNS_UNIT"; do
    en="$(strih_tally_systemctl is-enabled "$u" 2>/dev/null | head -n 1 || true)"
    act="$(strih_tally_systemctl is-active "$u" 2>/dev/null | head -n 1 || true)"
    states="${states} ${u}=${en:-unreadable}/${act:-unreadable}"
    { [ "$en" = enabled ] && [ "$act" = active ]; } || units_ok=0
  done
  if [ -z "$bad_files" ] && [ "$units_ok" = 1 ]; then
    printf 'OK|(tally-units) %s + %s enabled + active, the installed files match the tally release %s\n' \
      "$STRIH_TALLY_UNIT" "$STRIH_TALLY_MDNS_UNIT" "$tag"
  else
    printf 'FAIL|(tally-units)%s; files:%s -- re-run setup-strih.sh step 16f (issue 1599), journalctl -u %s -u %s\n' \
      "$states" "${bad_files:- ok}" "$STRIH_TALLY_UNIT" "$STRIH_TALLY_MDNS_UNIT"
  fi

  # issue 1606: the contract first -- an OFF service stops what the :9240 rows read, by design
  curl_c="${STRIH_TALLY_CONTRACT_URL:-http://127.0.0.1:${TALLY_CONTRACT_PORT}/api/status}"
  if ident="$(tally_machine_identity "$repo" "$(strih_box_loaded_name 2>/dev/null || true)" 2>/dev/null)"; then
    # shellcheck disable=SC2086  # the identity's words, checked by tally_machine_identity
    cgrade="$(tally_contract_grade "$(strih_tally_contract_read "$curl_c")" $ident)"
  else
    cgrade="fail cannot be graded: this box's machine identity is unreadable (scripts/mediabox_manifest.py, issue 1602)"
  fi
  cword="${cgrade%% *}"
  read -r _ n addrs <<<"$cgrade"
  off_why="strih-tally is switched off (${curl_c} reads state off, issue 1606)"
  case "$cword" in
    on) crow="OK|(tally-contract) ${curl_c} answers contract 2, state on, machine ${n} (${addrs}) -- dcontroller's Map can place and switch it (issue 1606)" ;;
    off) crow="WARN|(tally-contract) ${curl_c} answers contract 2, state OFF, machine ${n} (${addrs}): no tally light can light -- switched off through PUT /api/state (dcontroller; the API takes no token) and kept across a reboot (StateDirectory); the OBS client, the :9240 relay and the lights' link stop by design, so those rows are not graded -- PUT {\"state\": \"on\"} switches it on (issue 1606)" ;;
    *) crow="FAIL|(tally-contract) ${curl_c} ${cgrade#fail } -- the contract API of the tally release ${tag} (rig_contract.py beside strih_tally.py, the unit's --machine-name): re-run setup-strih.sh step 16f, journalctl -u ${STRIH_TALLY_UNIT} (issue 1606)" ;;
  esac

  url="${STRIH_TALLY_STATE_URL:-http://127.0.0.1:9240/state}"
  state="$(strih_tally_state_read "$url")"
  head="${state%%$'\n'*}"
  scene=""
  [[ "$state" == *$'\n'* ]] && scene="${state#*$'\n'}"
  if [ "$cword" = off ]; then
    printf 'NOTE|(tally-port) not graded: %s\n' "$off_why"
  elif [ -z "$state" ]; then
    printf 'FAIL|(tally-port) %s does not answer -- is %s running? journalctl -u %s\n' "$url" "$STRIH_TALLY_UNIT" "$STRIH_TALLY_UNIT"
  else
    read -r -a i <<<"$head"
    if [ "${i[0]:-false}" = true ] && [ "${i[4]:-0}" != 0 ]; then
      printf 'OK|(tally-port) %s answers: pgm=%s pvw=%s, OBS connected, %s camera input(s) mapped, %s tally light(s) joined\n' \
        "$url" "${i[1]:-?}" "${i[2]:-?}" "${i[4]}" "${i[3]:-0}"
    elif [ "${i[0]:-false}" = true ]; then
      printf 'FAIL|(tally-port) %s answers but maps no camera input: no OBS ndi_source input receives a CAM<n> (...) source, so no tally can ever light -- check the strih OBS inputs\n' "$url"
    else
      printf 'FAIL|(tally-port) %s answers but obs_connected=false: the service cannot reach the strih OBS on :4455 (OBS down, or a WS password) -- journalctl -u %s\n' \
        "$url" "$STRIH_TALLY_UNIT"
    fi
  fi

  ip="$(strih_lx_ip 2>/dev/null || true)"
  addrs="$(strih_tally_resolve)"
  n="$(printf '%s' "$addrs" | grep -c . || true)"
  if [ "$n" = 0 ]; then
    printf 'FAIL|(tally-mdns) %s does not resolve -- is %s running? (avahi-daemon up? journalctl -u %s)\n' \
      "$STRIH_TALLY_NAME" "$STRIH_TALLY_MDNS_UNIT" "$STRIH_TALLY_MDNS_UNIT"
  elif [ "$n" = 1 ] && [ "$addrs" = "$ip" ]; then
    printf 'OK|(tally-mdns) %s resolves to this box only (%s)\n' "$STRIH_TALLY_NAME" "$ip"
  else
    printf 'FAIL|(tally-mdns) %s resolves to %s, not only this box (%s): another device on the venue LAN answers the name the tally firmware dials -- rename or unplug it\n' \
      "$STRIH_TALLY_NAME" "${addrs//$'\n'/ + }" "${ip:-STRIH_IP unreadable}"
  fi

  fwroot="${STRIH_TALLY_FW_ROOT:-}"
  fwwant="$(tally_fw_want "$repo" 2>/dev/null || true)"
  st="$(tally_fw_verdict "$(bash -c "$(TALLY_FW_DIR="${fwroot}${TALLY_FW_DIR}" TALLY_FW_CONF="${fwroot}${TALLY_FW_CONF}" \
    tally_fw_gather_snippet)" 2>/dev/null || true)" "$fwwant" "${STRIH_TALLY_FW_OWNER:-root}")"
  if [ "$st" = ok ]; then
    printf 'OK|(tally-firmware) tally firmware v%s of the tally release %s + flashers + the OTA credential installed\n' \
      "$(tr -d '[:space:]' < "${fwroot}${TALLY_FW_DIR}/FIRMWARE_VERSION")" "$tag"
  else
    printf 'FAIL|(tally-firmware) %s -- re-run setup-strih.sh step 16f (the pinned tally release, issue 1599)\n' "$st"
  fi
  if [ "$cword" = off ]; then
    printf 'NOTE|(tally-lights) not graded: %s\n' "$off_why"
    printf 'NOTE|(tally-obs) not graded: %s\n' "$off_why"
    printf '%s\n' "$crow"
    return 0
  fi
  if [ -z "$state" ]; then
    printf 'FAIL|(tally-lights) not graded: %s does not answer\n' "$url"
    printf 'FAIL|(tally-obs) not graded: %s does not answer\n' "$url"
    printf '%s\n' "$crow"
    return 0
  fi
  strih_tally_lights_row "$url"
  if [ "${CUTTER:-obs}" = vswitcher ]; then
    strih_tally_program_row "$scene"
    printf '%s\n' "$crow"
    return 0
  fi
  obs_program="$(strih_tally_obs_program)"
  if [ -n "$obs_program" ] && [ "$obs_program" != "$scene" ]; then
    # a cut between the two reads: read both once more
    sleep "${STRIH_TALLY_RETRY_SLEEP:-1}"
    state="$(strih_tally_state_read "$url")"
    scene=""
    [[ "$state" == *$'\n'* ]] && scene="${state#*$'\n'}"
    obs_program="$(strih_tally_obs_program)"
  fi
  if [ -z "$obs_program" ]; then
    printf 'FAIL|(tally-obs) the strih OBS did not answer GetCurrentProgramScene on :4455 -- the tally program cannot be checked\n'
  elif [ "$obs_program" = "$scene" ]; then
    printf "OK|(tally-obs) the service's program scene '%s' = the strih OBS program scene\n" "$scene"
  else
    printf "FAIL|(tally-obs) the service reads program '%s' but the strih OBS program is '%s' -- the tally lights show the wrong camera; journalctl -u %s\n" \
      "$scene" "$obs_program" "$STRIH_TALLY_UNIT"
  fi
  printf '%s\n' "$crow"
  return 0
}

strih_tally_row_count() { printf '7'; }

# strih_tally_grade_report REPO DESKTOP_USER -> print the rows through the CALLER's ok / note / warn /
# bad functions (verify-strih; a caller without warn() gets a `WARN:` note, never a FAIL). rc 1 unless
# the grader printed every row.
strih_tally_grade_report() {
  local st d rows=0
  while IFS='|' read -r st d; do
    [ -n "$st" ] || continue
    rows=$((rows + 1))
    case "$st" in
      OK) ok "$d" ;;
      NOTE) note "$d" ;;
      WARN) if declare -F warn >/dev/null; then warn "$d"; else note "WARN: $d"; fi ;;
      *) bad "$d" ;;
    esac
  done < <(strih_tally_grade_rows "$@")
  [ "$rows" = "$(strih_tally_row_count)" ]
}
