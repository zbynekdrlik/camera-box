#!/usr/bin/env bash
# cambox-tally: the camera's tally light over the cambox's USB, WiFi the fallback (issue 1578,
# owner 8.12.2026). The ONE place that names what setup-device.sh installs and what verify-device.sh
# (be) grades: scripts/cambox_tally.py as /usr/local/sbin/cambox-tally + systemd/cambox-tally.service,
# enabled and running (it waits quietly when no light is plugged in).
# v3 (issue 1578): also the tally-firmware artifact under /usr/local/lib/camera-box/tally (the service
# flashes an older light from it) and /etc/camera-box/tally-wifi.conf (root 0600, the unit's
# LoadCredential=tally-wifi), both named in scripts/lib/tally-firmware.sh.
# Sourced; defines functions only.
# airuleset:script-ok source-only lib (functions + constants only) -- the sibling scripts/lib/*.sh
# convention of NOT setting `set -euo pipefail` here: sourcing runs in the CALLER's shell, so strict
# mode would leak into it (issue 1578: it broke strih-provision.sh's callers). Callers set their own.

if ! declare -F tally_fw_install >/dev/null; then
    # shellcheck source=scripts/lib/tally-firmware.sh
    . "$(dirname "${BASH_SOURCE[0]}")/tally-firmware.sh"
fi
if ! declare -F ro_window_close_cmds >/dev/null; then
    # shellcheck source=scripts/lib/ro-window.sh
    . "$(dirname "${BASH_SOURCE[0]}")/ro-window.sh"
fi

CAMBOX_TALLY_BIN_PATH="/usr/local/sbin/cambox-tally"
CAMBOX_TALLY_SERVICE_NAME="cambox-tally"
CAMBOX_TALLY_SERVICE_PATH="/etc/systemd/system/cambox-tally.service"

# cambox_tally_install <scripts dir> -- setup-device.sh: install + ENABLE, never start (the reboot
# starts it, .claude/rules/provisioning-scripts.md). Fails loud on a missing source or a unit that
# does not read enabled afterwards.
cambox_tally_install() {
    local here="$1" src unit state
    src="$here/cambox_tally.py"
    unit="$here/../systemd/cambox-tally.service"
    [ -f "$src" ] || { echo "cambox-tally: $src missing (stage scripts/ AND systemd/, issue 1578)" >&2; return 1; }
    [ -f "$unit" ] || { echo "cambox-tally: $unit missing (stage scripts/ AND systemd/, issue 1578)" >&2; return 1; }
    install -D -m 0755 "$src" "$CAMBOX_TALLY_BIN_PATH"
    install -D -m 0644 "$unit" "$CAMBOX_TALLY_SERVICE_PATH"
    systemctl daemon-reload
    systemctl enable "$CAMBOX_TALLY_SERVICE_NAME" >/dev/null
    state="$(systemctl is-enabled "$CAMBOX_TALLY_SERVICE_NAME" 2>/dev/null || true)"
    [ "$state" = "enabled" ] || { echo "cambox-tally: is-enabled='${state:-<none>}' after install (issue 1578)" >&2; return 1; }
}

# cambox_tally_firmware_install REPO BRANCH [RUN] [ROOT] -- setup-device [tally-usb]: the conf
# FIRST and always (the unit's LoadCredential= needs the file even when the firmware cannot be
# fetched), then fetch + install the tally-firmware artifact. A fetch failure is a WARNING (rc 2,
# the light keeps working, it is only not updated); verify-device (be) fails it.
cambox_tally_firmware_install() {
    local repo="$1" branch="$2" run="${3:-}" root="${4:-}" tmp
    tally_fw_conf_write "$root" || { echo "cambox-tally: $TALLY_FW_CONF could not be written (issue 1578)" >&2; return 1; }
    tmp="$(mktemp -d)"
    if ! tally_fw_fetch "$tmp/fw" "$repo" "$branch" "$run"; then
        rm -rf "$tmp"
        echo "WARNING: cambox-tally: no tally-firmware artifact fetched; the light is driven but never updated until a re-run (issue 1578)" >&2
        return 2
    fi
    tally_fw_install "$tmp/fw" "$root" || { rm -rf "$tmp"; return 1; }
    echo "  tally firmware v$(tr -d '[:space:]' < "$root$TALLY_FW_DIR/FIRMWARE_VERSION") -> $root$TALLY_FW_DIR"
    rm -rf "$tmp"
}

# The remote read verify-device.sh runs on the box: "SHA <sha|none>", "ENABLED <state>", "ACTIVE <state>",
# then the tally_fw_gather_snippet lines (FWVER / FWBIN / FLASHER / CONF).
cambox_tally_gather_snippet() {
    printf '%s' "s=\$(sha256sum $CAMBOX_TALLY_BIN_PATH 2>/dev/null | cut -d' ' -f1); echo \"SHA \${s:-none}\"; echo \"ENABLED \$(systemctl is-enabled $CAMBOX_TALLY_SERVICE_NAME 2>/dev/null || echo none)\"; echo \"ACTIVE \$(systemctl is-active $CAMBOX_TALLY_SERVICE_NAME 2>/dev/null || echo none)\"; "
    tally_fw_gather_snippet
}

# cambox_tally_verdict <gathered block> <expected sha256> [<expected FIRMWARE_VERSION>] -- prints
# "ok" or one reason line. With the third argument the firmware + flasher + conf are graded too.
cambox_tally_verdict() {
    local block="$1" want="$2" fwwant="${3:-}" sha enabled active fw=ok
    sha="$(printf '%s\n' "$block" | sed -n 's/^SHA //p' | head -n 1)"
    enabled="$(printf '%s\n' "$block" | sed -n 's/^ENABLED //p' | head -n 1)"
    active="$(printf '%s\n' "$block" | sed -n 's/^ACTIVE //p' | head -n 1)"
    if [ -z "$sha" ] || [ "$sha" = "none" ]; then
        echo "$CAMBOX_TALLY_BIN_PATH is not installed"
    elif [ "$sha" != "$want" ]; then
        echo "$CAMBOX_TALLY_BIN_PATH differs from this checkout's scripts/cambox_tally.py (sha ${sha:0:12} != ${want:0:12})"
    elif [ "$enabled" != "enabled" ]; then
        echo "${CAMBOX_TALLY_SERVICE_NAME}.service is-enabled='${enabled:-<none>}'"
    elif [ "$active" != "active" ]; then
        echo "${CAMBOX_TALLY_SERVICE_NAME}.service is-active='${active:-<none>}'"
    else
        [ -z "$fwwant" ] || fw="$(tally_fw_verdict "$block" "$fwwant")"
        echo "$fw"
    fi
}

# cambox_tally_live_program STAGE -- the remote program (over `bash -s` stdin) of
# scripts/cambox-tally-deploy.sh --apply on a LIVE read-only cambox. STAGE on the camera holds
# cambox_tally.py, cambox-tally.service and fw/ (the tally-firmware artifact). The service is stopped
# BEFORE the window (a first install, no unit loaded yet, has nothing to stop: issue 1578, 11.12.2026); inside ONE rw window only file writes + `systemctl enable` (the copy, the unit,
# the firmware swap, the credential); the verified close (ro_window_close_cmds, issue 1407); only
# after it daemon-reload + start. The credential values come from THIS shell's env
# (CAMBOX_TALLY_WIFI_SSID / _PASSWORD / _OTA) as %q-quoted exports inside the program text: stdin,
# never argv, never echoed. An unset one keeps the camera's value. CAMBOX_TALLY_ROOT on the camera is
# the test seam (a file-tree prefix). Exit 0 = installed and started; 1 = failed by name.
cambox_tally_live_program() {
    local stage="${1:?stage required}" k
    printf 'set -euo pipefail\n'
    # shellcheck disable=SC2016  # remote text: expands on the camera
    printf '%s\n' '_ct_root="${CAMBOX_TALLY_ROOT:-}"'
    for k in CAMBOX_TALLY_WIFI_SSID CAMBOX_TALLY_WIFI_PASSWORD CAMBOX_TALLY_WIFI_OTA; do
        if [ -n "${!k:-}" ]; then printf 'export %s=%q\n' "$k" "${!k}"; else printf 'unset %s\n' "$k"; fi
    done
    printf 'TALLY_FW_DIR=%q\nTALLY_FW_CONF=%q\n_ct_stage=%q\n' "$TALLY_FW_DIR" "$TALLY_FW_CONF" "$stage"
    declare -p TALLY_FW_IMAGES  # issue 1587: the image list tally_fw_src_ok / tally_fw_install read
    declare -f tally_fw_src_ok tally_fw_install tally_fw_conf_write ro_root_mount_mode
    cat <<PROG
_ct_work() {
    install -D -m 0755 "\$_ct_stage/cambox_tally.py" "\$_ct_root$CAMBOX_TALLY_BIN_PATH" || return 1
    install -D -m 0644 "\$_ct_stage/cambox-tally.service" "\$_ct_root$CAMBOX_TALLY_SERVICE_PATH" || return 1
    tally_fw_install "\$_ct_stage/fw" "\$_ct_root" || return 1
    tally_fw_conf_write "\$_ct_root" || return 1
    systemctl enable $CAMBOX_TALLY_SERVICE_NAME || return 1
}
_ct_load="\$(systemctl show -p LoadState --value $CAMBOX_TALLY_SERVICE_NAME 2>/dev/null || true)"
if [ "\$_ct_load" = loaded ]; then
    systemctl stop $CAMBOX_TALLY_SERVICE_NAME || { echo "FAIL: [issue 1578] systemctl stop $CAMBOX_TALLY_SERVICE_NAME failed; nothing was changed" >&2; exit 1; }
fi
_ct_mode="\$(ro_root_mount_mode "\$(findmnt -no OPTIONS / 2>/dev/null || true)")"
if [ "\$_ct_mode" = ro ]; then
    if ! mount -o remount,rw /; then
        echo "FAIL: [issue 1578] the rw remount was refused; nothing was changed" >&2
        if [ "\$_ct_load" = loaded ]; then systemctl start $CAMBOX_TALLY_SERVICE_NAME; fi
        exit 1
    fi
fi
_ct_rc=0
_ct_work </dev/null || _ct_rc=\$?
PROG
    ro_window_close_cmds "issue 1578" "\$(hostname)" "cambox-tally was NOT started (the light runs on its WiFi)." \
        "find the writer above, stop it, remount ro until findmnt reads ro, then re-run scripts/cambox-tally-deploy.sh"
    cat <<PROG
systemctl daemon-reload || { echo "FAIL: [issue 1578] systemctl daemon-reload failed after the ro close; cambox-tally was NOT started" >&2; exit 1; }
systemctl start $CAMBOX_TALLY_SERVICE_NAME || { echo "FAIL: [issue 1578] systemctl start $CAMBOX_TALLY_SERVICE_NAME failed (journalctl -u $CAMBOX_TALLY_SERVICE_NAME)" >&2; exit 1; }
if [ "\$_ct_rc" != 0 ]; then
    echo "FAIL: [issue 1578] the install failed (rc=\$_ct_rc, the line above); the root is read-only again and cambox-tally was started on what is installed" >&2
    exit 1
fi
echo "OK: [issue 1578] cambox-tally + tally firmware v\$(tr -d '[:space:]' < "\$_ct_root\$TALLY_FW_DIR/FIRMWARE_VERSION") installed, the root read-only (\$_row_opts), the service started"
PROG
}
