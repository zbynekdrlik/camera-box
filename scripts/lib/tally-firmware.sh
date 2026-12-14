#!/usr/bin/env bash
# tally-firmware: the tally-light firmware + its flashers on a cambox and a strih (issue 1578 v3).
# airuleset:script-ok source-only lib (functions + constants only) -- the sibling scripts/lib/*.sh
# convention of NOT setting `set -euo pipefail` here: sourcing runs in the CALLER's shell, so strict
# mode would leak into it (issue 1578: it broke strih-provision.sh's callers). Callers set their own.
# The ONE place that names:
#   - where the CI artifact `tally-firmware` (tally/esp/build-firmware.sh: tally-firmware.bin,
#     FIRMWARE_VERSION, flasher/ = esptool.py + espressif/ + flasher_stub/ + serial/ + espota.py; since
#     issue 1587 also the ESP32-S3 images tally-firmware-esp32s3.bin (merged, USB) +
#     tally-firmware-esp32s3-ota.bin (app, OTA) and flasher/esp32s3/ = esptool 4.14 + intelhex +
#     serial/ + the esp32 core's espota.py) is installed: /usr/local/lib/camera-box/tally/
#     (setup-device [tally-usb], setup-strih step 16f, scripts/cambox-tally-deploy.sh);
#   - how it is fetched: TALLY_FIRMWARE_DIR (an already-fetched artifact dir), else gh run download
#     of the ci.yml run ci_run_latest_success picks (the same resolver as the camera-box binary);
#   - the secrets file /etc/camera-box/tally-wifi.conf (root 0600): SSID= / PASSWORD= / OTA= lines,
#     each overwritten only from the env CAMBOX_TALLY_WIFI_SSID / _PASSWORD / _OTA, otherwise kept.
#     The file always exists (systemd LoadCredential= fails a unit whose source is missing). The
#     values never reach argv, a log or stdout;
#   - the grade verify-device (be) and verify-strih item 42 read.
# Sourced; defines functions only. Executed: --install-arduino-cli DIR (the CI job's pinned
# arduino-cli, sha256-checked).

TALLY_FW_DIR="/usr/local/lib/camera-box/tally"
TALLY_FW_CONF="/etc/camera-box/tally-wifi.conf"
TALLY_FW_ARTIFACT="tally-firmware"
# issue 1587: every image the artifact must carry, one set per board (esp8266, then esp32s3)
TALLY_FW_IMAGES=(tally-firmware.bin tally-firmware-esp32s3.bin tally-firmware-esp32s3-ota.bin)
TALLY_FW_ACLI_VERSION="1.6.0"
TALLY_FW_ACLI_SHA256="321ee249f44c78053234fec0f36101092bc6021bf24939e15e0cc2449c5ed250"

# tally_fw_src_ok DIR -- rc 0 when DIR is a complete artifact; else one reason line on stdout, rc 1.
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

# tally_fw_fetch DEST REPO BRANCH [RUN] -- fills DEST with the artifact. TALLY_FIRMWARE_DIR wins
# (a dir already holding it: dev1 stages it, a test points it at a fixture); else gh.
tally_fw_fetch() {
    local dest="$1" repo="$2" branch="$3" run="${4:-}" why
    mkdir -p "$dest"
    if [ -n "${TALLY_FIRMWARE_DIR:-}" ]; then
        cp -r "$TALLY_FIRMWARE_DIR/." "$dest/"
    else
        command -v gh >/dev/null 2>&1 || { echo "tally-firmware: no gh and no TALLY_FIRMWARE_DIR" >&2; return 1; }
        if [ -z "$run" ]; then
            run="$(ci_run_latest_success "$repo" "$branch" ci.yml "$TALLY_FW_ARTIFACT")" || run=""
            [ -n "$run" ] || { echo "tally-firmware: no successful ci.yml run on $branch carries $TALLY_FW_ARTIFACT" >&2; return 1; }
        fi
        gh run download "$run" --repo "$repo" -n "$TALLY_FW_ARTIFACT" --dir "$dest" >/dev/null 2>&1 \
            || { echo "tally-firmware: gh run download $run -n $TALLY_FW_ARTIFACT failed" >&2; return 1; }
    fi
    why="$(tally_fw_src_ok "$dest")" || { echo "tally-firmware: $why" >&2; return 1; }
}

# tally_fw_install SRC [ROOT] -- swaps ROOT/usr/local/lib/camera-box/tally for SRC's artifact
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

# The remote read of the grade: "FWVER <v|none>", "FWBIN <bytes|none>", "FWS3 <ok|missing>" (both
# ESP32-S3 images non-empty, issue 1587), "FLASHER <ok|missing>" (both boards' flashers),
# "CONF <mode>:<owner>|none".
tally_fw_gather_snippet() {
    printf '%s' "v=\$(tr -d '[:space:]' < $TALLY_FW_DIR/FIRMWARE_VERSION 2>/dev/null); echo \"FWVER \${v:-none}\"; b=\$(stat -c %s $TALLY_FW_DIR/tally-firmware.bin 2>/dev/null); echo \"FWBIN \${b:-none}\"; if [ -s $TALLY_FW_DIR/tally-firmware-esp32s3.bin ] && [ -s $TALLY_FW_DIR/tally-firmware-esp32s3-ota.bin ]; then echo 'FWS3 ok'; else echo 'FWS3 missing'; fi; if [ -f $TALLY_FW_DIR/flasher/esptool.py ] && [ -f $TALLY_FW_DIR/flasher/espota.py ] && [ -f $TALLY_FW_DIR/flasher/serial/__init__.py ] && [ -f $TALLY_FW_DIR/flasher/esp32s3/esptool.py ] && [ -f $TALLY_FW_DIR/flasher/esp32s3/espota.py ] && [ -f $TALLY_FW_DIR/flasher/esp32s3/serial/__init__.py ]; then echo 'FLASHER ok'; else echo 'FLASHER missing'; fi; c=\$(stat -c %a:%U $TALLY_FW_CONF 2>/dev/null); echo \"CONF \${c:-none}\";"
}

# tally_fw_verdict <gathered block> <expected FIRMWARE_VERSION> [OWNER] -- "ok" or one reason line.
# OWNER (root) is the conf's owner the grade wants; only a test passes another.
tally_fw_verdict() {
    local block="$1" want="$2" owner="${3:-root}" ver bin s3 flasher conf
    ver="$(printf '%s\n' "$block" | sed -n 's/^FWVER //p' | head -n 1)"
    bin="$(printf '%s\n' "$block" | sed -n 's/^FWBIN //p' | head -n 1)"
    s3="$(printf '%s\n' "$block" | sed -n 's/^FWS3 //p' | head -n 1)"
    flasher="$(printf '%s\n' "$block" | sed -n 's/^FLASHER //p' | head -n 1)"
    conf="$(printf '%s\n' "$block" | sed -n 's/^CONF //p' | head -n 1)"
    if [ -z "$ver" ] || [ "$ver" = "none" ]; then
        echo "no tally firmware under $TALLY_FW_DIR"
    elif [ "$ver" != "$want" ]; then
        echo "tally firmware v$ver installed, this checkout builds v$want"
    elif [ -z "$bin" ] || [ "$bin" = "none" ] || [ "$bin" = "0" ]; then
        echo "$TALLY_FW_DIR/tally-firmware.bin missing or empty"
    elif [ "$s3" != "ok" ]; then
        echo "the ESP32-S3 images under $TALLY_FW_DIR (tally-firmware-esp32s3*.bin) missing or empty (issue 1587)"
    elif [ "$flasher" != "ok" ]; then
        echo "the flashers under $TALLY_FW_DIR/flasher are incomplete"
    elif [ "$conf" != "600:$owner" ]; then
        echo "$TALLY_FW_CONF is '${conf:-none}', want 600:$owner"
    else
        echo "ok"
    fi
}

# --install-arduino-cli DIR: the CI job's pinned arduino-cli (sha256 proved before extraction).
tally_fw_install_arduino_cli() {
    local dir="$1" tgz url got
    tgz="arduino-cli_${TALLY_FW_ACLI_VERSION}_Linux_64bit.tar.gz"
    url="https://github.com/arduino/arduino-cli/releases/download/v${TALLY_FW_ACLI_VERSION}/$tgz"
    mkdir -p "$dir"
    curl -fsSL --retry 3 -o "$dir/$tgz" "$url"
    got="$(sha256sum "$dir/$tgz" | cut -d' ' -f1)"
    [ "$got" = "$TALLY_FW_ACLI_SHA256" ] || { echo "arduino-cli $tgz sha256 $got != pinned $TALLY_FW_ACLI_SHA256" >&2; return 1; }
    tar -xzf "$dir/$tgz" -C "$dir" arduino-cli
    rm -f "$dir/$tgz"
    "$dir/arduino-cli" version
}

if [ "${BASH_SOURCE[0]}" = "$0" ]; then
    case "${1:-}" in
        --install-arduino-cli) tally_fw_install_arduino_cli "${2:?--install-arduino-cli DIR}" ;;
        *) echo "usage: $0 --install-arduino-cli DIR" >&2; exit 2 ;;
    esac
fi
