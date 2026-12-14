#!/usr/bin/env bash
# tally-firmware: the tally-light firmware + its flashers on a cambox and a strih (issue 1578 v3;
# since issue 1599 from the pinned tally release, scripts/lib/tally-release.sh).
# airuleset:script-ok source-only lib (functions + constants only) -- the sibling scripts/lib/*.sh
# convention of NOT setting `set -euo pipefail` here: sourcing runs in the CALLER's shell, so strict
# mode would leak into it (issue 1578: it broke strih-provision.sh's callers). Callers set their own.
# The ONE place that names:
#   - where the pinned firmware dir (the release's tally-firmware-<tag>.tar.gz: the images
#     TALLY_FW_IMAGES, FIRMWARE_VERSION, flasher/ = esptool.py + espressif/ + flasher_stub/ + serial/ +
#     espota.py, and flasher/esp32s3/ = esptool 4.14 + intelhex + serial/ + the esp32 core's espota.py)
#     is installed: /usr/local/lib/camera-box/tally/ (setup-device [tally-usb], setup-strih step 16f,
#     scripts/cambox-tally-deploy.sh);
#   - how it is fetched: tally_fw_fetch -> tally_release_firmware (the pin, its sha256, no fallback);
#   - the secrets file /etc/camera-box/tally-wifi.conf (root 0600): SSID= / PASSWORD= / OTA= lines,
#     each overwritten only from the env CAMBOX_TALLY_WIFI_SSID / _PASSWORD / _OTA, otherwise kept.
#     The file always exists (systemd LoadCredential= fails a unit whose source is missing). The
#     values never reach argv, a log or stdout;
#   - the grade verify-device (be) and verify-strih item 42 read: the installed version and every
#     installed image's sha256 against the tally pin.
# Sourced; defines functions only.

if ! declare -F tally_release_firmware >/dev/null; then
    # shellcheck source=scripts/lib/tally-release.sh
    . "$(dirname "${BASH_SOURCE[0]}")/tally-release.sh"
fi

TALLY_FW_DIR="/usr/local/lib/camera-box/tally"
TALLY_FW_CONF="/etc/camera-box/tally-wifi.conf"
# issue 1587: every image the firmware dir must carry, one set per board (esp8266, then esp32s3)
TALLY_FW_IMAGES=("${TALLY_RELEASE_IMAGES[@]}")

# tally_fw_src_ok DIR -- rc 0 when DIR is a complete firmware dir; else one reason line on stdout, rc 1.
tally_fw_src_ok() {
    local d="$1" v f
    # a remote program embeds this function by `declare -f`: without the list it would grade nothing
    [ -n "${TALLY_FW_IMAGES[*]:-}" ] || { echo "TALLY_FW_IMAGES is not set (issue 1587)"; return 1; }
    for f in "${TALLY_FW_IMAGES[@]}"; do
        [ -s "$d/$f" ] || { echo "$d/$f missing or empty"; return 1; }
    done
    v="$(tr -d '[:space:]' < "$d/FIRMWARE_VERSION" 2>/dev/null || true)"
    [[ $v =~ ^[0123456789]+$ ]] || { echo "$d/FIRMWARE_VERSION missing or not a number"; return 1; }
    for f in flasher/esptool.py flasher/espota.py flasher/serial/__init__.py flasher/espressif flasher/flasher_stub \
        flasher/esp32s3/esptool.py flasher/esp32s3/esptool/__init__.py flasher/esp32s3/intelhex/__init__.py \
        flasher/esp32s3/serial/__init__.py flasher/esp32s3/espota.py; do
        [ -e "$d/$f" ] || { echo "$d/$f missing"; return 1; }
    done
}

# tally_fw_fetch DEST ROOT -- fills DEST with the pinned firmware dir of the tree ROOT (its
# scripts/tally-release.pin), then checks it is complete. rc 1 + a stderr line otherwise.
tally_fw_fetch() {
    local dest="$1" root="$2" why
    tally_release_firmware "$root" "$dest" || return 1
    why="$(tally_fw_src_ok "$dest")" || { echo "tally-firmware: $why" >&2; return 1; }
}

# tally_fw_install SRC [ROOT] -- swaps ROOT/usr/local/lib/camera-box/tally for the firmware dir SRC
# (dirs 0755, files 0644: the flashers run as `python3 <file>`). Every step checks its own rc: the
# live program (cambox_tally_live_program) calls it in an `||` list, where `set -e` is off.
tally_fw_install() {
    local src="$1" root="${2:-}" dest why f
    dest="$root$TALLY_FW_DIR"
    why="$(tally_fw_src_ok "$src")" || { echo "tally-firmware: $why" >&2; return 1; }
    rm -rf "$dest.new" "$dest.old" || return 1
    mkdir -p "$dest.new" || return 1
    for f in "${TALLY_FW_IMAGES[@]}" FIRMWARE_VERSION flasher; do cp -r "$src/$f" "$dest.new/" || return 1; done
    find "$dest.new" -type d -exec chmod 0755 {} + || return 1
    find "$dest.new" -type f -exec chmod 0644 {} + || return 1
    if [ -d "$dest" ]; then mv "$dest" "$dest.old" || return 1; fi
    mv "$dest.new" "$dest" || return 1
    rm -rf "$dest.old" || return 1
}

# tally_fw_conf_write [ROOT] -- the secrets file, root 0600, written atomically. Reads the values
# from the env only (python, never argv); a value holding a line break, a tab or a NUL is refused.
tally_fw_conf_write() {
    local root="${1:-}"
    TALLY_FW_CONF_PATH="$root$TALLY_FW_CONF" python3 -I -c '
import os, sys, tempfile
path = os.environ["TALLY_FW_CONF_PATH"]
keys = (("SSID", "CAMBOX_TALLY_WIFI_SSID"), ("PASSWORD", "CAMBOX_TALLY_WIFI_PASSWORD"), ("OTA", "CAMBOX_TALLY_WIFI_OTA"))
cur = {}
try:
    with open(path, encoding="utf-8") as f:
        for line in f.read().splitlines():
            k, sep, v = line.partition("=")
            if sep and k in dict(keys):
                cur[k] = v
except FileNotFoundError:
    pass
changed = []
for k, env in keys:
    v = os.environ.get(env)
    if v is None or v == "":
        continue
    if any(c in v for c in "\r\n\t\0"):
        sys.exit("tally-firmware: %s holds a line break, a tab or a NUL: refused" % env)
    if cur.get(k) != v:
        changed.append(k)
    cur[k] = v
d = os.path.dirname(path)
os.makedirs(d, mode=0o755, exist_ok=True)
fd, tmp = tempfile.mkstemp(dir=d, prefix=".tally-wifi.")
try:
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        for k, _ in keys:
            if k in cur:
                f.write("%s=%s\n" % (k, cur[k]))
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)
except BaseException:
    os.unlink(tmp)
    raise
print("tally-firmware: %s %s (keys %s)" % (path, "updated: " + ",".join(changed) if changed else "kept", ",".join(k for k, _ in keys if k in cur) or "none"))
'
}

# tally_fw_want ROOT -> the one line the verdict wants: `<FIRMWARE_VERSION> <tag> <sha of each
# TALLY_FW_IMAGES entry>`, read from the tally pin (no network). rc 1 when the pin is unreadable.
tally_fw_want() {
    local root="${1:?tree required}" line img sha
    line="$(tally_pin_firmware_version "$root")" || return 1
    line="$line $(tally_pin_tag "$root")" || return 1
    for img in "${TALLY_FW_IMAGES[@]}"; do
        sha="$(tally_pin_sha256 "$root" "$img")" || return 1
        line="$line $sha"
    done
    printf '%s\n' "$line"
}

# The remote read of the grade: "FWVER <v|none>", one "FWSHA <image> <sha256|none>" per
# TALLY_FW_IMAGES entry, "FLASHER <ok|missing>" (both boards' flashers), "CONF <mode>:<owner>|none".
tally_fw_gather_snippet() {
    local img
    printf '%s' "v=\$(tr -d '[:space:]' < $TALLY_FW_DIR/FIRMWARE_VERSION 2>/dev/null); echo \"FWVER \${v:-none}\"; "
    for img in "${TALLY_FW_IMAGES[@]}"; do
        printf '%s' "s=\$(sha256sum $TALLY_FW_DIR/$img 2>/dev/null | cut -d' ' -f1); echo \"FWSHA $img \${s:-none}\"; "
    done
    printf '%s' "if [ -f $TALLY_FW_DIR/flasher/esptool.py ] && [ -f $TALLY_FW_DIR/flasher/espota.py ] && [ -f $TALLY_FW_DIR/flasher/serial/__init__.py ] && [ -f $TALLY_FW_DIR/flasher/esp32s3/esptool.py ] && [ -f $TALLY_FW_DIR/flasher/esp32s3/espota.py ] && [ -f $TALLY_FW_DIR/flasher/esp32s3/serial/__init__.py ]; then echo 'FLASHER ok'; else echo 'FLASHER missing'; fi; c=\$(stat -c %a:%U $TALLY_FW_CONF 2>/dev/null); echo \"CONF \${c:-none}\";"
}

# tally_fw_verdict <gathered block> <the tally_fw_want line> [OWNER] -- "ok" or one reason line.
# OWNER (root) is the conf's owner the grade wants; only a test passes another.
tally_fw_verdict() {
    local block="$1" owner="${3:-root}" ver flasher conf wver wtag got i
    local -a pinned=()
    read -r -a pinned <<<"${2:-}"
    wver="${pinned[0]:-}" wtag="${pinned[1]:-}"
    ver="$(printf '%s\n' "$block" | sed -n 's/^FWVER //p' | head -n 1)"
    flasher="$(printf '%s\n' "$block" | sed -n 's/^FLASHER //p' | head -n 1)"
    conf="$(printf '%s\n' "$block" | sed -n 's/^CONF //p' | head -n 1)"
    if [ "${#pinned[@]}" != "$((2 + ${#TALLY_FW_IMAGES[@]}))" ]; then
        echo "the tally pin (scripts/tally-release.pin) is unreadable: nothing to grade against"
        return 0
    fi
    if [ -z "$ver" ] || [ "$ver" = "none" ]; then
        echo "no tally firmware under $TALLY_FW_DIR"
        return 0
    elif [ "$ver" != "$wver" ]; then
        echo "tally firmware v$ver installed, the tally pin $wtag carries v$wver"
        return 0
    fi
    for i in "${!TALLY_FW_IMAGES[@]}"; do
        got="$(printf '%s\n' "$block" | awk -v n="${TALLY_FW_IMAGES[$i]}" '$1 == "FWSHA" && $2 == n { print $3; exit }')"
        if [ -z "$got" ] || [ "$got" = "none" ]; then
            echo "$TALLY_FW_DIR/${TALLY_FW_IMAGES[$i]} missing"
            return 0
        elif [ "$got" != "${pinned[$((i + 2))]}" ]; then
            echo "$TALLY_FW_DIR/${TALLY_FW_IMAGES[$i]} is not the pinned image (sha256 ${got:0:12}, the tally pin $wtag says ${pinned[$((i + 2))]:0:12})"
            return 0
        fi
    done
    if [ "$flasher" != "ok" ]; then
        echo "the flashers under $TALLY_FW_DIR/flasher are incomplete"
    elif [ "$conf" != "600:$owner" ]; then
        echo "$TALLY_FW_CONF is '${conf:-none}', want 600:$owner"
    else
        echo "ok"
    fi
}
