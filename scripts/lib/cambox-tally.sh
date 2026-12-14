#!/usr/bin/env bash
# cambox-tally: the camera's tally light over the cambox's USB, WiFi the fallback (issue 1578,
# owner 8.12.2026). The ONE place that names what setup-device.sh installs and what verify-device.sh
# (be) grades: the pinned tally release's scripts/cambox_tally.py as /usr/local/sbin/cambox-tally +
# its systemd/cambox-tally.service, enabled and running (it waits quietly when no light is plugged in).
# Issue 1599: the code is the project zbynekdrlik/tally; camera-box installs only the bytes of
# scripts/tally-release.pin (scripts/lib/tally-release.sh), never a file of this tree.
# v3 (issue 1578): also the pinned firmware dir under /usr/local/lib/camera-box/tally (the service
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

# cambox_tally_install ROOT -- setup-device.sh: the pinned release's cambox_tally.py + unit (ROOT =
# the tree holding scripts/tally-release.pin), installed + ENABLED, never started (the reboot starts
# it, .claude/rules/provisioning-scripts.md). Fails loud on a release that cannot be read or a unit
# that does not read enabled afterwards. Every step checks its rc: setup-device calls it after `||`.
cambox_tally_install() {
    local root="$1" svc state rc=0
    svc="$(mktemp -d)" || { echo "cambox-tally: mktemp failed" >&2; return 1; }
    if ! tally_release_service "$root" "$svc"; then
        rm -rf "$svc"
        echo "cambox-tally: the pinned tally release could not be read (above, issue 1599)" >&2
        return 1
    fi
    install -D -m 0755 "$svc/scripts/cambox_tally.py" "$CAMBOX_TALLY_BIN_PATH" \
        && install -D -m 0644 "$svc/systemd/cambox-tally.service" "$CAMBOX_TALLY_SERVICE_PATH" || rc=1
    rm -rf "$svc"
    [ "$rc" = 0 ] || { echo "cambox-tally: could not install $CAMBOX_TALLY_BIN_PATH / $CAMBOX_TALLY_SERVICE_PATH" >&2; return 1; }
    systemctl daemon-reload || { echo "cambox-tally: systemctl daemon-reload failed" >&2; return 1; }
    systemctl enable "$CAMBOX_TALLY_SERVICE_NAME" >/dev/null || { echo "cambox-tally: systemctl enable failed" >&2; return 1; }
    state="$(systemctl is-enabled "$CAMBOX_TALLY_SERVICE_NAME" 2>/dev/null || true)"
    [ "$state" = "enabled" ] || { echo "cambox-tally: is-enabled='${state:-<none>}' after install (issue 1578)" >&2; return 1; }
}

# cambox_tally_firmware_install ROOT [FSROOT] -- setup-device [tally-usb]: the conf FIRST and always
# (the unit's LoadCredential= needs the file even when the firmware cannot be fetched), then the
# pinned firmware dir. A fetch failure is a WARNING (rc 2, the light keeps working, it is only not
# updated); verify-device (be) fails it.
cambox_tally_firmware_install() {
    local root="$1" fsroot="${2:-}" tmp
    tally_fw_conf_write "$fsroot" || { echo "cambox-tally: $TALLY_FW_CONF could not be written (issue 1578)" >&2; return 1; }
    tmp="$(mktemp -d)" || { echo "cambox-tally: mktemp failed" >&2; return 1; }
    if ! tally_fw_fetch "$tmp/fw" "$root"; then
        rm -rf "$tmp"
        echo "WARNING: cambox-tally: the pinned tally firmware could not be fetched; the light is driven but never updated until a re-run (issue 1599)" >&2
        return 2
    fi
    tally_fw_install "$tmp/fw" "$fsroot" || { rm -rf "$tmp"; return 1; }
    echo "  tally firmware v$(tr -d '[:space:]' < "$fsroot$TALLY_FW_DIR/FIRMWARE_VERSION") ($(tally_pin_tag "$root")) -> $fsroot$TALLY_FW_DIR"
    rm -rf "$tmp"
}

# cambox_tally_want_sha ROOT -> `<sha256 of the release's cambox_tally.py> <sha256 of its
# systemd/cambox-tally.service>`: what /usr/local/sbin/cambox-tally and the unit must carry. rc 1 when
# the release cannot be read.
cambox_tally_want_sha() {
    local root="${1:?tree required}" x py unit
    x="$(mktemp -d)" || { echo "cambox-tally: mktemp failed" >&2; return 1; }
    if ! tally_release_service "$root" "$x"; then rm -rf "$x"; return 1; fi
    py="$(sha256sum "$x/scripts/cambox_tally.py" | cut -d' ' -f1)"
    unit="$(sha256sum "$x/systemd/cambox-tally.service" | cut -d' ' -f1)"
    rm -rf "$x"
    [ -n "$py" ] && [ -n "$unit" ] || { echo "cambox-tally: the pinned release's helper or unit is unreadable" >&2; return 1; }
    printf '%s %s\n' "$py" "$unit"
}

# The remote read verify-device.sh runs on the box: "SHA <sha|none>" (the helper), "UNITSHA <sha|none>"
# (the unit), "ENABLED <state>", "ACTIVE <state>", then the tally_fw_gather_snippet lines (FWVER /
# FWSHA / FWMANIFEST / CONF).
cambox_tally_gather_snippet() {
    printf '%s' "s=\$(sha256sum $CAMBOX_TALLY_BIN_PATH 2>/dev/null | cut -d' ' -f1); echo \"SHA \${s:-none}\"; u=\$(sha256sum $CAMBOX_TALLY_SERVICE_PATH 2>/dev/null | cut -d' ' -f1); echo \"UNITSHA \${u:-none}\"; echo \"ENABLED \$(systemctl is-enabled $CAMBOX_TALLY_SERVICE_NAME 2>/dev/null || echo none)\"; echo \"ACTIVE \$(systemctl is-active $CAMBOX_TALLY_SERVICE_NAME 2>/dev/null || echo none)\"; "
    tally_fw_gather_snippet
}

# cambox_tally_verdict <gathered block> <the helper's sha256 [the unit's sha256]> [<the tally_fw_want
# line>] -- prints "ok" or one reason line. With the unit's sha256 (cambox_tally_want_sha) the unit is
# graded by bytes too; with the third argument the firmware dir + conf.
cambox_tally_verdict() {
    local block="$1" want wantunit fwwant="${3:-}" sha unit enabled active fw=ok
    read -r want wantunit _ <<<"${2:-}"
    sha="$(printf '%s\n' "$block" | sed -n 's/^SHA //p' | head -n 1)"
    unit="$(printf '%s\n' "$block" | sed -n 's/^UNITSHA //p' | head -n 1)"
    enabled="$(printf '%s\n' "$block" | sed -n 's/^ENABLED //p' | head -n 1)"
    active="$(printf '%s\n' "$block" | sed -n 's/^ACTIVE //p' | head -n 1)"
    if [ -z "$sha" ] || [ "$sha" = "none" ]; then
        echo "$CAMBOX_TALLY_BIN_PATH is not installed"
    elif [ "$sha" != "$want" ]; then
        echo "$CAMBOX_TALLY_BIN_PATH differs from the pinned tally release's scripts/cambox_tally.py (sha ${sha:0:12} != ${want:0:12})"
    elif [ -n "$wantunit" ] && { [ -z "$unit" ] || [ "$unit" = "none" ]; }; then
        echo "$CAMBOX_TALLY_SERVICE_PATH is not installed"
    elif [ -n "$wantunit" ] && [ "$unit" != "$wantunit" ]; then
        echo "$CAMBOX_TALLY_SERVICE_PATH differs from the pinned tally release's systemd/cambox-tally.service (sha ${unit:0:12} != ${wantunit:0:12})"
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
# cambox_tally.py, cambox-tally.service and fw/ (the pinned tally release's). The service is stopped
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
