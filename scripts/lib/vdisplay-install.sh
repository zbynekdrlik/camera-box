#!/usr/bin/env bash
# airuleset:script-ok source-only lib (constants, pure functions, a program builder and the dev1 read-back; the
# only top-level statements are the guarded sources of ro-root.sh, ndi-provision.sh and ndi-runtime.sh) -- the
# scripts/lib convention: sourcing runs in the CALLER's shell, so strict mode here would leak.
#
# scripts/lib/vdisplay-install.sh -- issue 1598: vstack's vdisplay (vstack#51: one NDI source's picture on an
# HDMI output through KMS, its sound on an ALSA PCM, a standalone root service on :8790) onto ONE plain Linux
# media box (the first: mediabox-besiedka-snv). On a read-only root (issue 1615) every write goes through one lazily
# opened window (ro_window_lazy_defs), closed before every start. A camera box has its own program (scripts/lib/vdisplay-cambox.sh) on the same pin, settings table,
# config writer and PCM pick. The CLI is scripts/vdisplay-install.sh.
#
# What a declared box shows: its row of scripts/vdisplay-screens.txt (vdisplay_screen_row). Whether it runs
# vdisplay at all is the box fact (`vdisplay` in MEDIABOX_SERVICES), never the row.
#
# What is pinned and where it comes from:
#   * the release: scripts/vdisplay-release.pin (tag + the sha256 of both assets). The box downloads the
#     asset and the unit EXACTLY as vstack ships them, by tag, and installs nothing whose sha256 differs.
#   * the NDI runtime vdisplay dlopens (/usr/lib/ndi/libndi.so.6, the unit's NDI_RUNTIME_DIR_V6): setup-device's
#     peer order (ndi_bootstrap_peer_list: CAMERA_BOX_NDI_PEER, then every CAMERA_SET camera) with the
#     ONE shared on-box recipe for a non-cambox Linux box (ndi_runtime_install_cmds, setup-strih/setup-imag),
#     then the fleet version pin (ndi_runtime_version_matches_pin NDI_VERSION_PIN).
#   * the config: vdisplay's own v2 file (/etc/vstack/vdisplay.json), the canonical form its to_json writes
#     (serde field order, 2-space pretty JSON), ONE screen keyed by the connector.
#
# The remote program (vdisplay_install_program) runs as root on the box: checks first (root, a rw root,
# x86_64, systemd, the connector on exactly one card, the cores online), then the packages (avahi for NDI's
# mDNS discovery, libavahi-client3 that libndi links, libasound2t64 that vdisplay links, alsa-utils for the
# PCM), the NDI runtime, the PCM, the binary, the unit, the config, enable + (re)start. Every step reads
# first and writes only what differs, so a second apply changes nothing (`RESULT-BOX: changed=none`).
#
# --audio auto picks the connector's own HDMI PCM by the issue-1424 rule (vstack:cambox/src/drm_output_audio_match.rs):
# the connector's EDID (sysfs) bytes 8..11 == one HDMI PCM's ELD (ALSA control iface=PCM,name=ELD) bytes
# 16..19; exactly one match, never a guess. The id written is alsa-lib's `hdmi:CARD=<id>,DEV=<k>`
# (cards/HDA-Intel.conf: hdmi.0..4 = PCM devices 3,7,8,9,10), the plugin that also turns that PCM's
# "IEC958 Playback Switch" on at open (without it HDMI audio stays mute).
#
# Seams (tests only, read on dev1 when the program is built): VDISPLAY_RELEASE_URL (the download base),
# VDISPLAY_INSTALL_ROOT (a path prefix for every box path), VDISPLAY_READBACK_TRIES / _INTERVAL_S.
# Tests: tests/python/test_vdisplay_install_1598.py.

if ! declare -F ro_root_mount_mode >/dev/null; then
  # shellcheck source=scripts/lib/ro-root.sh
  . "${BASH_SOURCE[0]%/*}/ro-root.sh"
fi
if ! declare -F ro_window_lazy_defs >/dev/null; then
  # shellcheck source=scripts/lib/ro-window.sh
  . "${BASH_SOURCE[0]%/*}/ro-window.sh"
fi
if ! declare -F ndi_runtime_version_matches_pin >/dev/null; then
  # shellcheck source=scripts/lib/ndi-provision.sh
  . "${BASH_SOURCE[0]%/*}/ndi-provision.sh"
fi
if ! declare -F ndi_runtime_install_cmds >/dev/null; then
  # shellcheck source=scripts/lib/ndi-runtime.sh
  . "${BASH_SOURCE[0]%/*}/ndi-runtime.sh"
fi

VDISPLAY_PIN_FILE="scripts/vdisplay-release.pin"
# vdisplay's unit reads /etc/ndi. All three forbidden leaves the SDK one base TCP connection (vstack issue 51).
VDISPLAY_NDI_JSON='{"ndi":{"rudp":{"recv":{"enable":false}},"tcp":{"recv":{"enable":false}},"unicast":{"recv":{"enable":false}}}}'
VDISPLAY_SCREENS_FILE="scripts/vdisplay-screens.txt"
VDISPLAY_RELEASE_URL_DEFAULT="https://github.com/zbynekdrlik/vstack/releases/download"
VDISPLAY_ASSET="vdisplay-x86_64-linux"
VDISPLAY_UNIT_ASSET="vdisplay.service"
# What the pinned unit's ExecStart names (the program refuses a unit whose line differs: these paths and
# the port are where this installer writes and reads).
VDISPLAY_BIN="/usr/local/bin/vdisplay"
VDISPLAY_CONFIG="/etc/vstack/vdisplay.json"
VDISPLAY_PORT=8790
VDISPLAY_EXECSTART="ExecStart=${VDISPLAY_BIN} --config ${VDISPLAY_CONFIG} --listen 0.0.0.0:${VDISPLAY_PORT}"
VDISPLAY_UNIT_PATH="/etc/systemd/system/vdisplay.service"
VDISPLAY_NDI_DIR="/usr/lib/ndi"
VDISPLAY_PACKAGES="avahi-daemon libavahi-client3 libavahi-common3 libasound2t64 alsa-utils curl ca-certificates"
# shellcheck disable=SC2034 # read by scripts/vdisplay-install.sh (the plan shows it for the peer password)
VDISPLAY_PW_REDACTED="REDACTED-CAM_PW"

_vdisplay_err() { echo "vdisplay-install: $* (issue 1598)" >&2; }

# vdisplay_pin ROOT -> `<tag> <binary sha256> <unit sha256>` from ROOT/scripts/vdisplay-release.pin; rc 1 +
# the reason when the file is unreadable, a key is missing, doubled or unknown, or a value malformed.
vdisplay_pin() {
  local file="${1:?tree required}/${VDISPLAY_PIN_FILE}" text line key
  local -A got=()
  text="$(cat -- "$file" 2>/dev/null)" || { _vdisplay_err "${VDISPLAY_PIN_FILE} is unreadable"; return 1; }
  while IFS= read -r line; do
    case "$line" in "" | "#"*) continue ;; esac
    key="${line%%=*}"
    case "$key" in
      VDISPLAY_RELEASE_TAG | VDISPLAY_BINARY_SHA256 | VDISPLAY_UNIT_SHA256) ;;
      *) _vdisplay_err "${VDISPLAY_PIN_FILE} has an unknown line: ${line}"; return 1 ;;
    esac
    if [ "$key" = "$line" ]; then _vdisplay_err "${VDISPLAY_PIN_FILE} has a line without a value: ${line}"; return 1; fi
    if [ -n "${got[$key]+set}" ]; then _vdisplay_err "${VDISPLAY_PIN_FILE} has ${key} twice"; return 1; fi
    got[$key]="${line#*=}"
  done <<<"$text"
  if ! [[ "${got[VDISPLAY_RELEASE_TAG]:-}" =~ ^v[0123456789]+\.[0123456789]+\.[0123456789]+$ ]]; then
    _vdisplay_err "VDISPLAY_RELEASE_TAG '${got[VDISPLAY_RELEASE_TAG]:-}' is no exact release tag (vX.Y.Z)"
    return 1
  fi
  for key in VDISPLAY_BINARY_SHA256 VDISPLAY_UNIT_SHA256; do
    if ! [[ "${got[$key]:-}" =~ ^[0123456789abcdef]{64}$ ]]; then
      _vdisplay_err "${key} '${got[$key]:-}' is no sha256"
      return 1
    fi
  done
  printf '%s %s %s\n' "${got[VDISPLAY_RELEASE_TAG]}" "${got[VDISPLAY_BINARY_SHA256]}" "${got[VDISPLAY_UNIT_SHA256]}"
}

# vdisplay_screen_row ROOT BOX -> BOX's row of ROOT/scripts/vdisplay-screens.txt as `ports|source|sound|cpus|bandwidth`
# (the file's header is the grammar). rc 1 + the reason for no row, a second row or a bad field. A second row with
# ANOTHER source is refused for what it costs: cam1 15.12.2026 (vstack issue 51), 600 s each, vdisplay on cores
# 0,1: one source 1 of 35778 captured frames lost, three sources 27 of 36002, none without vdisplay.
vdisplay_screen_row() {
  local file="${1:?tree required}/${VDISPLAY_SCREENS_FILE}" box="${2:?box required}" line n=0 row="" first="" c seen=","
  local -a f=()
  [ -r "$file" ] || { _vdisplay_err "${VDISPLAY_SCREENS_FILE} is unreadable"; return 1; }
  while IFS= read -r line || [ -n "$line" ]; do
    case "$line" in "" | "#"*) continue ;; esac
    IFS='|' read -r -a f <<<"$line"
    for c in "${!f[@]}"; do
      f[c]="${f[c]#"${f[c]%%[![:space:]]*}"}"
      f[c]="${f[c]%"${f[c]##*[![:space:]]}"}"
    done
    [ "${f[0]}" = "$box" ] || continue
    [ "${#f[@]}" = 6 ] || { _vdisplay_err "${VDISPLAY_SCREENS_FILE}: the row of ${box} has ${#f[@]} fields, want 6 fields"; return 1; }
    n=$((n + 1))
    if [ "$n" = 1 ]; then first="${f[2]}"; elif [ "${f[2]}" != "$first" ]; then
      _vdisplay_err "${box} declares a second NDI source ('${first}', '${f[2]}'). One source per box: a second one costs a camera box captured frames (27 of 36002 lost with three sources on cam1, 15.12.2026). The limit falls when vstack ships vdisplay's fps backoff (vstack issue 51)"
      return 1
    fi
    row="${f[1]}|${f[2]}|${f[3]}|${f[4]}|${f[5]}"
  done <"$file"
  case "$n" in
    0) _vdisplay_err "${box} has no row in ${VDISPLAY_SCREENS_FILE}"; return 1 ;;
    1) ;;
    *) _vdisplay_err "${box} has more than one row in ${VDISPLAY_SCREENS_FILE}: name the ports of one source in ONE row (HDMI-A-1,HDMI-A-2)"; return 1 ;;
  esac
  IFS='|' read -r -a f <<<"$row"
  if [ "${f[0]}" != auto ]; then
    for c in ${f[0]//,/ }; do
      if ! vdisplay_connector_ok "$c" || [[ "$seen" = *",$c,"* ]]; then
        _vdisplay_err "${VDISPLAY_SCREENS_FILE}: '${f[0]}' of ${box} is no list of DRM connectors (auto, HDMI-A-1 or HDMI-A-1,HDMI-A-2)"
        return 1
      fi
      seen="$seen$c,"
    done
  fi
  vdisplay_ndi_source_ok "${f[1]}" || { _vdisplay_err "${VDISPLAY_SCREENS_FILE}: the source '${f[1]}' of ${box} is no exact NDI source name 'MACHINE (SOURCE)'"; return 1; }
  vdisplay_pcm_ok "${f[2]}" || { _vdisplay_err "${VDISPLAY_SCREENS_FILE}: the sound '${f[2]}' of ${box} is neither off, auto nor an ALSA PCM id"; return 1; }
  case "${f[3]}" in
    all | housekeeping) ;;
    *) [ "$(vdisplay_cpus_list "${f[3]}" 2>/dev/null)" = "${f[3]}" ] || { _vdisplay_err "${VDISPLAY_SCREENS_FILE}: the cpus '${f[3]}' of ${box} are neither all, housekeeping nor a list such as 0,1"; return 1; } ;;
  esac
  case "${f[4]}" in full | preview) ;; *) _vdisplay_err "${VDISPLAY_SCREENS_FILE}: the bandwidth '${f[4]}' of ${box} is neither full nor preview"; return 1 ;; esac
  printf '%s\n' "$row"
}

# vdisplay_connector_ok NAME -> 0 for a DRM connector name a screen is keyed by (`HDMI-A-1`, `DP-2`, the
# kernel's own spelling and case). Never `auto` (the installer pins the port), never a card-prefixed or
# lower-case name.
vdisplay_connector_ok() {
  [[ "${1-}" =~ ^(HDMI-A|HDMI-B|DP|eDP|DVI-D|DVI-I|VGA)-[123456789][0123456789]*$ ]]
}

# vdisplay_ndi_source_ok NAME -> 0 for an exact NDI source name `MACHINE (SOURCE)` (vdisplay pins it, never a
# substring): no control character, no space in the machine part.
vdisplay_ndi_source_ok() {
  local s="${1-}" re='^[^[:space:]()]+ \(.+\)$'
  [[ "$s" =~ $re ]] || return 1
  [[ "$s" != *[[:cntrl:]]* ]]
}

# vdisplay_pcm_ok ID -> 0 for `auto`, `off` (no sound) or an ALSA PCM id of the shape cpal takes (`hdmi:CARD=PCH,DEV=0`,
# `hw:CARD=0,DEV=3`, `default`); it must still be listed on the box (checked there).
vdisplay_pcm_ok() {
  [[ "${1-}" =~ ^[ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_][ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_:=,.-]*$ ]]
}

# vdisplay_cpus_list TEXT -> the cores as `0,1`, in the text's order: vdisplay's cpus::parse_list +
# cpus::validate (`0,1`, `0-1`, `0-1,3`; each core once, 0..1023, a range low to high). rc 1 + the reason
# for anything else, blank included (leave --cpus out for every core).
vdisplay_cpus_list() {
  local text="${1-}" item a b c out="" seen=","
  local -a items=()
  text="${text//[[:space:]]/}"
  if [ -z "$text" ]; then echo "cpus: empty (leave --cpus out for every core)" >&2; return 1; fi
  case "$text" in ,* | *, | *,,*) echo "cpus '${1-}': an empty item" >&2; return 1 ;; esac
  IFS=, read -r -a items <<<"$text"
  for item in "${items[@]}"; do
    case "$item" in
      *-*) a="${item%%-*}" b="${item#*-}" ;;
      *) a="$item" b="$item" ;;
    esac
    if ! [[ "$a" =~ ^[0123456789]{1,4}$ && "$b" =~ ^[0123456789]{1,4}$ ]]; then
      echo "cpus '${1-}': expected core numbers such as 0,1 or 0-1" >&2
      return 1
    fi
    a=$((10#$a)) b=$((10#$b))
    if [ "$a" -gt "$b" ]; then echo "cpus '${1-}': the range ${a}-${b} runs high to low" >&2; return 1; fi
    if [ "$b" -ge 1024 ]; then echo "cpus '${1-}': core ${b} outside 0..1023" >&2; return 1; fi
    for ((c = a; c <= b; c++)); do
      case "$seen" in *",$c,"*) echo "cpus '${1-}': core ${c} listed twice" >&2; return 1 ;; esac
      seen="$seen$c,"
      out="$out,$c"
    done
  done
  printf '%s\n' "${out#,}"
}

# vdisplay_json_str TEXT -> TEXT as a JSON string (quotes included). The callers' validators refuse control
# characters, so only the backslash and the quote need escaping.
vdisplay_json_str() {
  local s="${1-}"
  s="${s//\\/\\\\}"
  s="${s//\"/\\\"}"
  printf '"%s"' "$s"
}

# vdisplay_config_json PORTS NDI_SOURCE PCM CARD CPUS BANDWIDTH -> /etc/vstack/vdisplay.json: vdisplay's v2 config,
# one screen per port of PORTS (`HDMI-A-1` or `HDMI-A-2,HDMI-A-1`), all on the ONE source, in the form its own
# to_json writes (serde field order, screens sorted by name, pretty JSON, a final newline), so a save from
# vdisplay or dcontroller of the same config leaves the file byte-equal. PCM = the sound of the FIRST port named
# (the others are off), or `off` = no sound at all (audio.source off, the pcm at vdisplay's default). CPUS =
# `0,1` or empty (null = the unit's cores); BANDWIDTH = full | preview. Every other field is vdisplay's default
# (the test pins them to the tag's default functions), but the sound's delay and gain a plain media box already has
# stay, so do a wall's reserve, the library that receives and the wait after a loss of the source (_vd_latency_ms,
# _vd_gain_db, _vd_wall_ms, _vd_library, _vd_return_s: set there over vdisplay's API). `audio.dante_channel` is retired since v0.1.46.
vdisplay_config_json() {
  local ports="${1-}" src="${2-}" pcm="${3-}" card="${4-}" cpus="${5-}" bw="${6:-full}" cpus_json c sep="" source p
  if [ -z "$cpus" ]; then
    cpus_json="null"
  else
    cpus_json="["
    for c in ${cpus//,/ }; do cpus_json="${cpus_json}"$'\n'"    ${c},"; done
    cpus_json="${cpus_json%,}"$'\n'"  ]"
  fi
  printf '{\n  "version": 2,\n  "cpus": %s,\n  "screens": {\n' "$cpus_json"
  while IFS= read -r c; do
    source="ndi" p="$pcm"
    if [ "$pcm" = off ] || [ "$c" != "${ports%%,*}" ]; then source="off" p="default"; fi
    printf '%s    %s: {\n      "enabled": true,\n' "$sep" "$(vdisplay_json_str "$c")"
    printf '      "video": {\n        "ndi_source": %s,\n        "bandwidth": %s,\n        "library": "%s",\n        "wall_reserve_ms": %s,\n        "return_wait_s": %s\n      },\n' \
      "$(vdisplay_json_str "$src")" "$(vdisplay_json_str "$bw")" "${_vd_library:-sdk}" "${_vd_wall_ms:-null}" "${_vd_return_s:-20}"
    printf '      "audio": {\n        "source": "%s",\n        "sync": "lowest_latency",\n' "$source"
    printf '        "pcm": %s,\n        "latency_ms": %s,\n        "gain_db": %s,\n        "limiter_ceiling_dbfs": -1.0\n      },\n' \
      "$(vdisplay_json_str "$p")" "${_vd_latency_ms:-60}" "${_vd_gain_db:-0.0}"
    printf '      "output": {\n        "card": %s,\n        "mode": "auto"\n      }\n    }' "$(vdisplay_json_str "$card")"
    sep=$',\n'
  done < <(printf '%s\n' "${ports//,/$'\n'}" | LC_ALL=C sort)
  printf '\n  }\n}\n'
}

# vdisplay_edid_vendor HEX -> the 4 vendor bytes (EDID bytes 8..11: manufacturer + product, e.g. 09d12480) of
# a valid EDID base block (the header and the block checksum); rc 1 otherwise (no screen, a torn read).
vdisplay_edid_vendor() {
  local h="${1-}" i sum=0
  h="${h,,}"
  [[ "$h" =~ ^[0123456789abcdef]+$ ]] || return 1
  [ "${#h}" -ge 256 ] || return 1
  [ "${h:0:16}" = 00ffffffffffff00 ] || return 1
  for ((i = 0; i < 256; i += 2)); do sum=$(((sum + 16#${h:i:2}) & 255)); done
  [ "$sum" = 0 ] || return 1
  printf '%s\n' "${h:16:8}"
}

# vdisplay_eld_vendor HEX -> the same 4 vendor bytes from a raw HDA ELD (bytes 16..19 of a CEA-861-D ELD:
# version 2 in byte 0's top bits, the 20-byte header + the monitor name fit); rc 1 for an empty ELD (no
# monitor on that PCM) or any other layout.
vdisplay_eld_vendor() {
  local h="${1-}" mnl
  h="${h,,}"
  [[ "$h" =~ ^[0123456789abcdef]+$ ]] || return 1
  [ "${#h}" -ge 40 ] || return 1
  [ $((16#${h:0:2} >> 3)) = 2 ] || return 1
  mnl=$((16#${h:8:2} & 31))
  [ "$mnl" -le 16 ] || return 1
  [ $(((20 + mnl) * 2)) -le "${#h}" ] || return 1
  printf '%s\n' "${h:32:8}"
}

# vdisplay_amixer_bytes  stdin = `amixer cget` of a BYTES control -> its bytes as one lowercase hex string
# (`  : values=0x10,0x00,...`); empty for an empty control. rc 1 when no values line or a malformed one.
vdisplay_amixer_bytes() {
  local line v out="" b found=0
  local -a bytes=()
  while IFS= read -r line; do
    case "$line" in *": values="*) ;; *) continue ;; esac
    found=1
    v="${line#*: values=}"
    v="${v//[[:space:]]/}"
    [ -n "$v" ] || continue
    IFS=, read -r -a bytes <<<"$v"
    for b in "${bytes[@]}"; do
      [[ "${b,,}" =~ ^0x[0123456789abcdef]{2}$ ]] || return 1
      out="$out${b:2:2}"
    done
  done
  [ "$found" = 1 ] || return 1
  printf '%s\n' "${out,,}"
}

# vdisplay_hdmi_dev DEVICE -> k of alsa-lib's `hdmi:CARD=<id>,DEV=k` for an HDA PCM device
# (cards/HDA-Intel.conf: hdmi.0..4 = devices 3, 7, 8, 9, 10, each turning its own IEC958 switch on at open);
# rc 1 for any other device (no hdmi: alias: name the PCM with --audio yourself).
vdisplay_hdmi_dev() {
  case "${1-}" in
    3) echo 0 ;;
    7) echo 1 ;;
    8) echo 2 ;;
    9) echo 3 ;;
    10) echo 4 ;;
    *) return 1 ;;
  esac
}

# vdisplay_pick_pcm WANT  stdin = one line per HDMI/DP PCM: `<card index> <device> <card id> <ELD vendor or ->`
# -> `<card index> <device> <card id>` of the ONE PCM whose ELD carries WANT (the connector's EDID vendor
# bytes: the issue-1424 rule). rc 2 = no PCM reports a monitor at all, 3 = none matches, 4 = more than one
# (two identical screens): never a guess.
vdisplay_pick_pcm() {
  local want="${1-}" c d id v present=0 hits=0 hit=""
  while read -r c d id v; do
    [ -n "${c:-}" ] || continue
    case "${v:--}" in -) continue ;; esac
    present=$((present + 1))
    [ "$v" = "$want" ] || continue
    hits=$((hits + 1))
    hit="$c $d $id"
  done
  [ "$present" -gt 0 ] || return 2
  [ "$hits" -gt 0 ] || return 3
  [ "$hits" = 1 ] || return 4
  printf '%s\n' "$hit"
}

# The two ALSA readers of the on-box programs (emitted with declare -f; they read the program's own _vd_root,
# _vd_conn, _vd_box and _vd_hits = the connector's sysfs directory first).
#   _vd_pcm_listed ID -> 0 when the box lists that playback PCM.
#   _vd_pcm_auto      -> the connector's own HDMI PCM (the issue-1424 rule); rc 1 + a FAIL line.
# shellcheck disable=SC2154
_vd_pcm_listed() {
  local id="$1" line
  while IFS= read -r line; do
    if [ "$line" = "$id" ]; then return 0; fi
  done <<<"$(aplay -L 2>/dev/null || true)"
  if [[ "$id" =~ ^(hw|plughw):CARD=([0123456789]+),DEV=([0123456789]+)$ ]] \
    && [ -d "$_vd_root/proc/asound/card${BASH_REMATCH[2]}/pcm${BASH_REMATCH[3]}p" ]; then
    return 0
  fi
  return 1
}
# shellcheck disable=SC2154
_vd_pcm_auto() {
  local edid want cdir pdir c d id out v list="" pick rc=0 k
  edid="$(od -An -v -tx1 "${_vd_hits[0]}/edid" 2>/dev/null | tr -d ' \n' || true)"
  want="$(vdisplay_edid_vendor "$edid")" \
    || { echo "FAIL: [issue 1598] --audio auto: $_vd_conn on $_vd_box has no readable EDID (no screen plugged in?); name the PCM with --audio" >&2; return 1; }
  for cdir in "$_vd_root"/proc/asound/card[0123456789]*; do
    [ -d "$cdir" ] || continue
    c="${cdir##*/card}"
    id="$(cat "$cdir/id" 2>/dev/null || echo "$c")"
    for pdir in "$cdir"/pcm[0123456789]*p; do
      [ -d "$pdir" ] || continue
      d="${pdir##*/pcm}"
      d="${d%p}"
      out="$(amixer -c "$c" cget "iface=PCM,name=ELD,device=$d" 2>/dev/null)" || continue
      v="$(printf '%s\n' "$out" | vdisplay_amixer_bytes)" || v=""
      v="$(vdisplay_eld_vendor "$v")" || v="-"
      list="$list$c $d $id $v"$'\n'
    done
  done
  pick="$(printf '%s' "$list" | vdisplay_pick_pcm "$want")" || rc=$?
  case "$rc" in
    0) ;;
    2) echo "FAIL: [issue 1598] --audio auto: no HDMI/DP PCM of $_vd_box reports a monitor (no ELD): is the screen on and $_vd_conn lit? Or name the PCM with --audio" >&2; return 1 ;;
    3) echo "FAIL: [issue 1598] --audio auto: no PCM's ELD carries $_vd_conn's monitor (EDID vendor $want); PCMs read: $(printf '%s' "$list" | tr '\n' ';')" >&2; return 1 ;;
    *) echo "FAIL: [issue 1598] --audio auto: more than one PCM carries $_vd_conn's monitor (EDID vendor $want, identical screens?): name the PCM with --audio" >&2; return 1 ;;
  esac
  read -r c d id <<<"$pick"
  if ! k="$(vdisplay_hdmi_dev "$d")"; then
    echo "FAIL: [issue 1598] --audio auto: $_vd_conn's monitor is on card $c ($id) PCM device $d, which has no alsa-lib hdmi: alias; name it with --audio hw:CARD=$id,DEV=$d" >&2
    return 1
  fi
  echo "AUDIO auto: $_vd_conn's monitor (EDID vendor $want) is on card $c ($id) PCM device $d -> hdmi:CARD=$id,DEV=$k" >&2
  printf 'hdmi:CARD=%s,DEV=%s\n' "$id" "$k"
}

# _vdisplay_assign NAME VALUE... -> one `NAME=VALUE` line each: a plain word bare, anything else single-quoted
# (${v@Q}), so the plan reads like the program it is.
_vdisplay_assign() {
  while [ "$#" -ge 2 ]; do
    if [[ "$2" =~ ^[ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_./:=@,+-]+$ ]]; then
      printf '%s=%s\n' "$1" "$2"
    else
      printf '%s=%s\n' "$1" "${2@Q}"
    fi
    shift 2
  done
}

# vdisplay_install_program ROOT CONNECTOR NDI_SOURCE AUDIO CPUS BANDWIDTH CAM_PW PEER... -> the remote program
# (bash, run as root on the box). ROOT = the repo tree whose pin is read; AUDIO = auto | an ALSA PCM id;
# CPUS = `0,1` (canonical, vdisplay_cpus_list) or empty; CAM_PW = the cambox peers' ssh password, used only
# when the box has no NDI runtime; PEER... = the cambox peers to copy it from, in order. rc 1 + a named line
# on a bad argument.
vdisplay_install_program() {
  local root="${1-}" conn="${2-}" src="${3-}" audio="${4-}" cpus="${5-}" bw="${6-}" pw="${7-}" pin tag bsha usha peer n=0
  shift 7 2>/dev/null || { _vdisplay_err "vdisplay_install_program: 7 arguments and the peers required"; return 1; }
  pin="$(vdisplay_pin "$root")" || return 1
  read -r tag bsha usha <<<"$pin"
  vdisplay_connector_ok "$conn" || { _vdisplay_err "'${conn}' is no DRM connector name (HDMI-A-1, DP-1, ...)"; return 1; }
  vdisplay_ndi_source_ok "$src" || { _vdisplay_err "'${src}' is no exact NDI source name 'MACHINE (SOURCE)'"; return 1; }
  vdisplay_pcm_ok "$audio" || { _vdisplay_err "'${audio}' is no ALSA PCM id (or auto)"; return 1; }
  if [ -n "$cpus" ] && [ "$(vdisplay_cpus_list "$cpus" 2>/dev/null)" != "$cpus" ]; then
    _vdisplay_err "cpus '${cpus}' is not in the canonical form vdisplay_cpus_list writes"
    return 1
  fi
  case "$bw" in full | preview) ;; *) _vdisplay_err "bandwidth '${bw}' is neither full nor preview"; return 1 ;; esac
  cat <<'PROG'
# scripts/lib/vdisplay-install.sh (issue 1598): vstack's vdisplay on this box, run as root.
_vd_main() {
set -euo pipefail
PROG
  _vdisplay_assign _vd_root "${VDISPLAY_INSTALL_ROOT:-}" _vd_tag "$tag" _vd_bin_sha "$bsha" _vd_unit_sha "$usha" \
    _vd_url "${VDISPLAY_RELEASE_URL:-$VDISPLAY_RELEASE_URL_DEFAULT}" _vd_asset "$VDISPLAY_ASSET" _vd_unit_asset "$VDISPLAY_UNIT_ASSET" \
    _vd_conn "$conn" _vd_src "$src" _vd_audio "$audio" _vd_cpus "$cpus" _vd_bw "$bw" \
    _vd_packages "$VDISPLAY_PACKAGES" _vd_execstart "$VDISPLAY_EXECSTART" _vd_bin_rel "$VDISPLAY_BIN" \
    _vd_unit_rel "$VDISPLAY_UNIT_PATH" _vd_cfg_rel "$VDISPLAY_CONFIG" _vd_ndi_rel "$VDISPLAY_NDI_DIR" \
    NDI_VERSION_PIN "$NDI_VERSION_PIN" _vd_ndi_peers "$*" _vd_ndi_json "$VDISPLAY_NDI_JSON"
  declare -f ro_root_mount_mode ndi_runtime_version_matches_pin vdisplay_cpus_list vdisplay_json_str \
    vdisplay_config_json vdisplay_edid_vendor vdisplay_eld_vendor vdisplay_amixer_bytes vdisplay_hdmi_dev \
    vdisplay_pick_pcm _vd_pcm_listed _vd_pcm_auto
  # One function per cambox peer: the shared non-cambox recipe (scripts/lib/ndi-runtime.sh), as root@peer
  # like setup-device STEP 4. Each `exit 1`s on a failed copy, so it runs in a subshell.
  for peer in "$@"; do
    n=$((n + 1))
    printf '_vd_ndi_from_%s() {\n' "$n"
    ndi_runtime_install_cmds "$peer" "$pw" root "${VDISPLAY_INSTALL_ROOT:-}${VDISPLAY_NDI_DIR}"
    printf '}\n'
  done
  ro_window_lazy_defs "issue 1615" "\$(hostname)" "vdisplay was NOT started." \
    "find the writer above, stop it, remount ro until findmnt reads ro, then run scripts/vdisplay-install.sh again"
  cat <<'PROG'
fail() { echo "FAIL: [issue 1598] $*" >&2; exit 1; }
_vd_sha() { local s; s="$(sha256sum "$1" 2>/dev/null)" || return 0; printf '%s\n' "${s%% *}"; }
_vd_box="$(hostname 2>/dev/null || echo 'this box')"
_vd_tmp="$(mktemp -d "${TMPDIR:-/tmp}/vdisplay-install.XXXXXX")"
trap '_vd_rc=$?; rm -rf -- "$_vd_tmp"; rw_end "$_vd_rc"' EXIT
_vd_changed=""
echo "== vdisplay $_vd_tag on $_vd_box: screen $_vd_conn <- '$_vd_src', audio $_vd_audio, cpus ${_vd_cpus:-all}, bandwidth $_vd_bw (issue 1598) =="

# --- 1. checks: nothing is written before every one passes ---
[ "$(id -u)" = 0 ] || fail "the program must run as root on $_vd_box -- nothing was written"
_vd_mode="$(ro_root_mount_mode "$(findmnt -no OPTIONS / 2>/dev/null || awk '$2=="/"{print $4; exit}' /proc/mounts 2>/dev/null || true)")"
case "$_vd_mode" in
  rw) echo "CHECK root: read-write" ;;
  ro) echo "CHECK root: read-only, writes go through a window (issue 1615)" ;;
  *) fail "the root mount of $_vd_box reads neither rw nor ro (findmnt -no OPTIONS /): refused -- nothing was written" ;;
esac
RW_ROOT="$_vd_mode"
[ ! -e "$_vd_root/etc/systemd/system/vcapture.service" ] \
  || fail "$_vd_box is a camera box: its HDMI and its cores have their own program, install it by name (--box cam5) -- nothing was written"
_vd_arch="$(uname -m)"
[ "$_vd_arch" = x86_64 ] || fail "$_vd_box is $_vd_arch: the pinned asset $_vd_asset runs on x86_64 only -- nothing was written"
command -v systemctl >/dev/null 2>&1 || fail "no systemctl on $_vd_box (vdisplay ships a systemd unit) -- nothing was written"
_vd_drm="$_vd_root/sys/class/drm"
_vd_hits=()
for _vd_p in "$_vd_drm"/card*-"$_vd_conn"; do
  case "${_vd_p##*/}" in card*[!0123456789]*-"$_vd_conn") continue ;; esac
  if [ -e "$_vd_p" ]; then _vd_hits+=("$_vd_p"); fi
done
if [ "${#_vd_hits[@]}" = 0 ]; then
  _vd_have=""
  for _vd_p in "$_vd_drm"/card*-*; do
    if [ -e "$_vd_p" ]; then _vd_have="$_vd_have ${_vd_p##*/}"; fi
  done
  fail "$_vd_box has no DRM connector $_vd_conn; its connectors:${_vd_have:- none} -- nothing was written"
fi
if [ "${#_vd_hits[@]}" -gt 1 ]; then
  fail "more than one card of $_vd_box lists $_vd_conn (${_vd_hits[*]##*/}): a vdisplay screen is keyed by the connector name only -- nothing was written"
fi
_vd_cardname="${_vd_hits[0]##*/}"
_vd_cardname="${_vd_cardname%%-*}"
_vd_card="/dev/dri/$_vd_cardname"
[ -e "$_vd_root$_vd_card" ] || fail "$_vd_card (the card of $_vd_conn) is missing on $_vd_box -- nothing was written"
_vd_status="$(cat "${_vd_hits[0]}/status" 2>/dev/null || echo unknown)"
echo "CHECK connector: $_vd_conn on $_vd_card ($_vd_status)"
[ "$_vd_status" = connected ] \
  || fail "$_vd_conn of $_vd_box has no monitor ($_vd_status): vdisplay finds no usable mode on an empty port and reads bad. Plug the screen in (or switch it on), or name another port -- nothing was written"
if [ -n "$_vd_cpus" ]; then
  _vd_online="$(cat "$_vd_root/sys/devices/system/cpu/online" 2>/dev/null || true)"
  _vd_online_list="$(vdisplay_cpus_list "$_vd_online" 2>/dev/null)" || fail "cannot read the online cores of $_vd_box ('$_vd_online') -- nothing was written"
  for _vd_c in ${_vd_cpus//,/ }; do
    case ",$_vd_online_list," in *",$_vd_c,"*) ;; *) fail "core $_vd_c is not online on $_vd_box (online: $_vd_online) -- nothing was written" ;; esac
  done
  echo "CHECK cpus: $_vd_cpus online (online: $_vd_online)"
fi

# --- 2. packages: NDI's mDNS (avahi; libndi links libavahi-client), vdisplay's libasound, alsa-utils ---
_vd_need=""
for _vd_p in $_vd_packages; do
  [ "$(dpkg-query -W -f='${Status}' "$_vd_p" 2>/dev/null || true)" = "install ok installed" ] || _vd_need="$_vd_need $_vd_p"
done
if [ -n "$_vd_need" ]; then
  echo "STEP packages: apt-get install$_vd_need"
  rw_open
  # shellcheck disable=SC2086 # the package list splits on purpose
  if ! DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends $_vd_need </dev/null; then
    echo "  apt-get install failed: apt-get update, then once more"
    DEBIAN_FRONTEND=noninteractive apt-get update </dev/null || fail "apt-get update failed on $_vd_box (above) -- vdisplay was not installed"
    DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends $_vd_need </dev/null \
      || fail "apt-get install$_vd_need failed on $_vd_box (above) -- vdisplay was not installed"
  fi
  _vd_changed="$_vd_changed packages"
else
  echo "CHECK packages: installed ($_vd_packages)"
fi
if ! systemctl is-enabled --quiet avahi-daemon.service 2>/dev/null; then
  rw_open
  systemctl enable avahi-daemon.service || fail "systemctl enable avahi-daemon failed on $_vd_box (NDI finds its sources over mDNS)"
  _vd_changed="$_vd_changed avahi-enabled"
fi
if ! systemctl is-active --quiet avahi-daemon.service 2>/dev/null; then
  rw_close
  systemctl start avahi-daemon.service || fail "systemctl start avahi-daemon failed on $_vd_box (NDI finds its sources over mDNS)"
  _vd_changed="$_vd_changed avahi-started"
fi
case "$(ufw status 2>/dev/null || true)" in
  *"Status: active"*) echo "WARNING: [issue 1598] ufw is active on $_vd_box: mDNS (5353/udp), the NDI streams and vdisplay's API (${_vd_execstart##*:}/tcp) must pass it" ;;
esac

# --- 3. the NDI runtime vdisplay dlopens (the unit's NDI_RUNTIME_DIR_V6) ---
_vd_ndir="$_vd_root$_vd_ndi_rel"
if [ ! -e "$_vd_ndir/libndi.so.6" ]; then
  echo "STEP ndi: no $_vd_ndi_rel/libndi.so.6 -> the fleet runtime from a cambox peer (setup-device's peer order, the shared ndi-runtime recipe)"
  rw_open
  rw_holder vdisplay.service
  _vd_ndi_ok=0
  _vd_tried=""
  _vd_n=0
  for _vd_peer in $_vd_ndi_peers; do
    _vd_n=$((_vd_n + 1))
    _vd_tried="$_vd_tried $_vd_peer"
    if ! timeout 5 bash -c 'exec 3<>"/dev/tcp/$0/22"' "$_vd_peer" 2>/dev/null; then
      echo "  peer $_vd_peer: its ssh port does not answer"
      continue
    fi
    if ( "_vd_ndi_from_$_vd_n" ); then
      _vd_ndi_ok=1
      echo "  NDI runtime copied from $_vd_peer"
      break
    fi
    echo "  peer $_vd_peer: the copy failed (above)"
  done
  [ "$_vd_ndi_ok" = 1 ] || fail "could not obtain the NDI runtime (libndi.so.6) on $_vd_box from the cambox peers [${_vd_tried# }] -- vdisplay was not installed"
  _vd_changed="$_vd_changed ndi-runtime"
fi
_vd_ndi_real="$(readlink -f "$_vd_ndir/libndi.so.6" 2>/dev/null || true)"
ndi_runtime_version_matches_pin "${_vd_ndi_real##*/}" "$NDI_VERSION_PIN" \
  || fail "$_vd_ndi_rel/libndi.so.6 on $_vd_box is '${_vd_ndi_real##*/}', not the fleet NDI runtime $NDI_VERSION_PIN -- vdisplay was not installed"
echo "CHECK ndi: ${_vd_ndi_real##*/} (the fleet pin $NDI_VERSION_PIN)"

# --- 4. the ALSA PCM: the connector's own HDMI PCM (auto), or the one named; listed on this box either way ---
if [ "$_vd_audio" = auto ]; then
  _vd_pcm="$(_vd_pcm_auto)" || fail "the HDMI PCM of $_vd_conn could not be picked (above) -- vdisplay was not installed"
else
  _vd_pcm="$_vd_audio"
fi
if [ "$_vd_pcm" != off ] && ! _vd_pcm_listed "$_vd_pcm"; then
  fail "'$_vd_pcm' is no ALSA playback PCM of $_vd_box (aplay -L: $(aplay -L 2>/dev/null | grep -E '^(hdmi|hw|plughw):' | tr '\n' ' ' || true)) -- vdisplay was not installed"
fi
echo "RESOLVED pcm=$_vd_pcm card=$_vd_card"

# --- 5. the binary: the pinned asset, sha256-proved and run once before it replaces anything ---
_vd_bin="$_vd_root$_vd_bin_rel"
if [ "$(_vd_sha "$_vd_bin")" = "$_vd_bin_sha" ]; then
  echo "CHECK binary: $_vd_bin_rel is $_vd_tag already (sha256 $_vd_bin_sha)"
else
  echo "STEP binary: $_vd_url/$_vd_tag/$_vd_asset"
  curl -fsSL --retry 3 --connect-timeout 15 -o "$_vd_tmp/vdisplay" "$_vd_url/$_vd_tag/$_vd_asset" \
    || fail "the download of $_vd_asset $_vd_tag failed on $_vd_box (no such asset on the release, or no network) -- vdisplay was not installed"
  _vd_got="$(_vd_sha "$_vd_tmp/vdisplay")"
  [ "$_vd_got" = "$_vd_bin_sha" ] \
    || fail "sha256 mismatch for $_vd_asset $_vd_tag on $_vd_box: downloaded $_vd_got, the pin says $_vd_bin_sha -- nothing was installed"
  chmod 0755 "$_vd_tmp/vdisplay"
  _vd_ver="$("$_vd_tmp/vdisplay" --version 2>&1)" || fail "the downloaded vdisplay does not start on $_vd_box: $_vd_ver -- vdisplay was not installed"
  [ "$_vd_ver" = "vdisplay ${_vd_tag#v}" ] || fail "the downloaded vdisplay says '$_vd_ver', not 'vdisplay ${_vd_tag#v}' -- vdisplay was not installed"
  rw_open
  rw_holder vdisplay.service
  install -D -m 0755 "$_vd_tmp/vdisplay" "$_vd_bin" || fail "install of $_vd_bin_rel failed on $_vd_box"
  _vd_changed="$_vd_changed binary"
fi

# --- 6. the unit, exactly as vstack ships it ---
_vd_unit="$_vd_root$_vd_unit_rel"
if [ "$(_vd_sha "$_vd_unit")" = "$_vd_unit_sha" ]; then
  echo "CHECK unit: $_vd_unit_rel is $_vd_tag's already"
else
  echo "STEP unit: $_vd_url/$_vd_tag/$_vd_unit_asset"
  curl -fsSL --retry 3 --connect-timeout 15 -o "$_vd_tmp/vdisplay.service" "$_vd_url/$_vd_tag/$_vd_unit_asset" \
    || fail "the download of $_vd_unit_asset $_vd_tag failed on $_vd_box -- the unit was not installed"
  _vd_got="$(_vd_sha "$_vd_tmp/vdisplay.service")"
  [ "$_vd_got" = "$_vd_unit_sha" ] \
    || fail "sha256 mismatch for $_vd_unit_asset $_vd_tag on $_vd_box: downloaded $_vd_got, the pin says $_vd_unit_sha -- the unit was not installed"
  grep -Fqx -- "$_vd_execstart" "$_vd_tmp/vdisplay.service" \
    || fail "the pinned unit's ExecStart is not '$_vd_execstart' (where this installer writes the config and reads the API): move scripts/lib/vdisplay-install.sh with the pin"
  rw_open
  install -D -m 0644 "$_vd_tmp/vdisplay.service" "$_vd_unit" || fail "install of $_vd_unit_rel failed on $_vd_box"
  systemctl daemon-reload || fail "systemctl daemon-reload failed on $_vd_box"
  _vd_changed="$_vd_changed unit"
fi

# --- 7. the config: ONE screen, written only when it differs ---
_vd_cfg="$_vd_root$_vd_cfg_rel"
_vd_latency_ms=60 _vd_gain_db=0.0 _vd_wall_ms=null _vd_library=sdk _vd_return_s=20
if [ -f "$_vd_cfg" ]; then
  _vd_got="$(sed -nE 's/^ *"latency_ms": ([1-9][0-9]{0,3}),?$/\1/p' "$_vd_cfg")" || fail "$_vd_cfg_rel cannot be read on $_vd_box"
  if [ -n "$_vd_got" ]; then _vd_latency_ms="${_vd_got%%$'\n'*}"; fi
  _vd_got="$(sed -nE 's/^ *"gain_db": (-?[0-9]{1,2}\.[0-9]{1,3}),?$/\1/p' "$_vd_cfg")" || fail "$_vd_cfg_rel cannot be read on $_vd_box"
  if [ -n "$_vd_got" ]; then _vd_gain_db="${_vd_got%%$'\n'*}"; fi
  _vd_got="$(sed -nE 's/^ *"wall_reserve_ms": ([1-9][0-9]{0,2}),?$/\1/p' "$_vd_cfg")" || fail "$_vd_cfg_rel cannot be read on $_vd_box"
  if [ -n "$_vd_got" ]; then _vd_wall_ms="${_vd_got%%$'\n'*}"; fi
  _vd_got="$(sed -nE 's/^ *"library": "(sdk|nstack)",?$/\1/p' "$_vd_cfg")" || fail "$_vd_cfg_rel cannot be read on $_vd_box"
  if [ -n "$_vd_got" ]; then _vd_library="${_vd_got%%$'\n'*}"; fi
  _vd_got="$(sed -nE 's/^ *"return_wait_s": (null|[1-9]|[1-5][0-9]|60),?$/\1/p' "$_vd_cfg")" || fail "$_vd_cfg_rel cannot be read on $_vd_box"
  if [ -n "$_vd_got" ]; then _vd_return_s="${_vd_got%%$'\n'*}"; fi
  if [ "$_vd_latency_ms $_vd_gain_db $_vd_wall_ms $_vd_library $_vd_return_s" != "60 0.0 null sdk 20" ]; then
    echo "NOTE: latency_ms $_vd_latency_ms, gain_db $_vd_gain_db, wall_reserve_ms $_vd_wall_ms, library $_vd_library, return_wait_s $_vd_return_s are set on the box; they stay"
  fi
fi
vdisplay_config_json "$_vd_conn" "$_vd_src" "$_vd_pcm" "$_vd_card" "$_vd_cpus" "$_vd_bw" >"$_vd_tmp/vdisplay.json"
if cmp -s "$_vd_tmp/vdisplay.json" "$_vd_cfg"; then
  echo "CHECK config: $_vd_cfg_rel unchanged"
else
  echo "STEP config: $_vd_cfg_rel"
  sed 's/^/  /' "$_vd_tmp/vdisplay.json"
  rw_open
  mkdir -p "${_vd_cfg%/*}"
  install -m 0644 "$_vd_tmp/vdisplay.json" "$_vd_cfg.new" || fail "writing $_vd_cfg_rel failed on $_vd_box"
  mv -f "$_vd_cfg.new" "$_vd_cfg" || fail "writing $_vd_cfg_rel failed on $_vd_box"
  _vd_changed="$_vd_changed config"
fi

# --- 8. the service: enabled, (re)started only when its binary, unit, config or runtime changed ---
if ! systemctl is-enabled --quiet vdisplay.service 2>/dev/null; then
  rw_open
  systemctl enable vdisplay.service || fail "systemctl enable vdisplay.service failed on $_vd_box"
  _vd_changed="$_vd_changed enabled"
fi

# --- 9. NDI over one TCP connection: over UDP a new receiver cost strih-snv frames of the same source (issue 1553) ---
_vd_ndicfg="$_vd_root/etc/ndi/ndi-config.v1.json"
printf '%s\n' "$_vd_ndi_json" >"$_vd_tmp/ndi-config.v1.json"
if cmp -s "$_vd_tmp/ndi-config.v1.json" "$_vd_ndicfg"; then
  echo "CHECK ndi-config: one TCP connection, unchanged"
else
  echo "STEP ndi-config: /etc/ndi/ndi-config.v1.json (one TCP connection)"
  if [ -f "$_vd_ndicfg" ]; then echo "  it replaces:"; sed 's/^/  /' "$_vd_ndicfg"; fi
  rw_open
  mkdir -p "${_vd_ndicfg%/*}"
  install -m 0644 "$_vd_tmp/ndi-config.v1.json" "$_vd_ndicfg.new" || fail "writing /etc/ndi/ndi-config.v1.json failed on $_vd_box"
  mv -f "$_vd_ndicfg.new" "$_vd_ndicfg" || fail "writing /etc/ndi/ndi-config.v1.json failed on $_vd_box"
  _vd_changed="$_vd_changed ndi-config"
fi
rw_close
case " $_vd_changed " in
  *" binary "* | *" unit "* | *" config "* | *" ndi-runtime "* | *" ndi-config "*)
    echo "STEP service: restart vdisplay.service"
    RW_STOPPED=""
    systemctl restart vdisplay.service || fail "systemctl restart vdisplay.service failed on $_vd_box"
    ;;
  *)
    if ! systemctl is-active --quiet vdisplay.service 2>/dev/null; then
      systemctl start vdisplay.service || fail "systemctl start vdisplay.service failed on $_vd_box"
      _vd_changed="$_vd_changed started"
    fi
    ;;
esac
_vd_i=0
until systemctl is-active --quiet vdisplay.service 2>/dev/null; do
  if [ "$_vd_i" -ge 15 ]; then
    fail "vdisplay.service is not active 15 s after its start on $_vd_box ($(systemctl is-active vdisplay.service 2>/dev/null || true)): journalctl -u vdisplay"
  fi
  sleep 1
  _vd_i=$((_vd_i + 1))
done
echo "CHECK service: $(systemctl show -p ActiveState -p SubState -p MainPID -p NRestarts vdisplay.service 2>/dev/null | tr '\n' ' ')"
_vd_changed="${_vd_changed# }"
echo "RESULT-BOX: changed=${_vd_changed:-none}"
}
_vd_main </dev/null
PROG
}

# vdisplay_readback BOX KEY NDI_SOURCE PCM VERSION -> 0 when vdisplay on BOX (:8790) runs VERSION, its screen
# KEY shows NDI_SOURCE with BOTH its picture and its sound counters moving, and nothing reads bad; prints the
# status (health, problems, the source, the picture and sound counters) and vdisplay's own PCM/connector
# listing. Reads GET /api/status every VDISPLAY_READBACK_INTERVAL_S (2 s) until the screen flows with a full
# health window, at most VDISPLAY_READBACK_TRIES (30) reads, then GET /api/sources once. rc 1 otherwise.
# PCM `off` = the sound is declared off (the picture alone); `auto` = on, its PCM not known here (--verify).
vdisplay_readback() {
  local box="${1:?box required}" key="${2:?key required}" src="${3:?source required}" pcm="${4:?pcm required}"
  local ver="${5:?version required}" sound=yes url py dir tries interval i why="no status read yet" flowing=0 rc=0
  [ "$pcm" != off ] || sound=no
  url="http://${box}:${VDISPLAY_PORT}"
  py="${BASH_SOURCE[0]%/*}/../vdisplay_readback.py"
  tries="${VDISPLAY_READBACK_TRIES:-30}"
  interval="${VDISPLAY_READBACK_INTERVAL_S:-2}"
  dir="$(mktemp -d "${TMPDIR:-/tmp}/vdisplay-readback.XXXXXX")" || return 1
  for ((i = 1; i <= tries; i++)); do
    if curl -fsS --max-time 5 -o "$dir/now.json" "$url/api/status" 2>"$dir/curl.err"; then
      if [ -f "$dir/prev.json" ]; then
        if why="$(python3 -I "$py" wait "$dir/prev.json" "$dir/now.json" --key "$key" --source "$src" --sound "$sound")"; then
          flowing=1
          break
        fi
      else
        why="the first read (the counters need a second one)"
      fi
      mv -f "$dir/now.json" "$dir/prev.json"
    else
      rm -f -- "$dir/now.json"
      why="GET $url/api/status failed: $(tr '\n' ' ' <"$dir/curl.err")"
    fi
    echo "READBACK ($i/$tries): $why"
    if [ "$i" -lt "$tries" ]; then sleep "$interval"; fi
  done
  # the status graded: the flowing read, else the last one read, else none
  if [ "$flowing" != 1 ]; then
    if [ -f "$dir/prev.json" ]; then mv -f "$dir/prev.json" "$dir/now.json"; else echo '{}' >"$dir/now.json"; fi
  fi
  if ! curl -fsS --max-time 20 -o "$dir/sources.json" "$url/api/sources" 2>"$dir/curl.err"; then
    echo "WARNING: [issue 1598] GET $url/api/sources failed: $(tr '\n' ' ' <"$dir/curl.err")"
    echo '{}' >"$dir/sources.json"
  fi
  python3 -I "$py" report "$dir/now.json" "$dir/sources.json" --key "$key" --source "$src" --pcm "$pcm" \
    --version "$ver" --box "$box" --flowing "$([ "$flowing" = 1 ] && echo yes || echo "no: $why")" || rc=$?
  rm -rf -- "$dir"
  return "$rc"
}
