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
# Issue 1606 (tally v0.1.1, tally#5): the service speaks dcontroller's rig-service contract v2 on :9247
# through the release's rig_contract.py, installed as CAMBOX_TALLY_CONTRACT_PATH (cambox_tally.py's
# LIB_DIR). The release's unit keeps its on/off in StateDirectory=cambox-tally under DynamicUser=yes,
# i.e. /var/lib/private/cambox-tally -- on the READ-ONLY root (only /tmp /var/log /var/tmp /var/cache
# /var/spool are tmpfs, scripts/lib/ro-root.sh), so systemd could not create it at start and the unit
# would never start. camera-box's drop-in CAMBOX_TALLY_DROPIN_PATH (cambox_tally_dropin_text) clears it,
# keeps the state in /run/cambox-tally (RuntimeDirectoryPreserve=restart: an off survives a restart of
# the service -- systemctl restart, Restart=always; a stop/start, e.g. a deploy, and a reboot start it on.
# Never `yes`: a dir kept across a stop stays owned by a released dynamic uid another unit can get. The
# persistent state is camera-box issue 1602's work) and names this camera's machine on the ExecStart
# (its mediabox identity, tally_machine_identity) until /etc/mediabox/machine.json exists.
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
# issue 1606: the release's contract module (where cambox_tally.py looks: its LIB_DIR) and camera-box's
# read-only-root drop-in; the contract's on/off file it points the service at (a tmpfs)
CAMBOX_TALLY_CONTRACT_PATH="/usr/local/lib/camera-box/rig_contract.py"
CAMBOX_TALLY_DROPIN_PATH="/etc/systemd/system/cambox-tally.service.d/zz-camera-box.conf"
CAMBOX_TALLY_STATE_FILE="/run/cambox-tally/state.json"

# cambox_tally_dropin_text UNIT FLAGS -> camera-box's drop-in for the release's unit file UNIT
# (issue 1606): StateDirectory= cleared (the read-only root), the state in /run/cambox-tally, and the
# release's ONE ExecStart reset and given again with FLAGS (the machine options,
# tally_machine_flags_of) + --state-file. rc 1 + a stderr line when UNIT has not exactly one ExecStart,
# that ExecStart continues on the next line (a trailing backslash), it sets one of those options
# itself, or FLAGS are not machine options. Pure (reads UNIT only).
cambox_tally_dropin_text() {
    local unit="${1:?unit file required}" flags="${2:-}" n exec opt
    [ -f "$unit" ] || { echo "cambox-tally: ${unit} not found" >&2; return 1; }
    n="$(grep -c '^ExecStart=' "$unit" || true)"
    [ "$n" = 1 ] || { echo "cambox-tally: ${unit##*/} must hold exactly one ExecStart= line (found ${n}, issue 1606)" >&2; return 1; }
    if grep -qE '^ExecStart=.*\\[[:space:]]*$' "$unit"; then
        echo "cambox-tally: ${unit##*/}'s ExecStart= continues on the next line (a trailing backslash): the drop-in would repeat only its first line (issue 1606)" >&2
        return 1
    fi
    exec="$(sed -n 's/^ExecStart=//p' "$unit")"
    for opt in --machine-name --machine-address --state-file; do
        case " ${exec} " in
            *" ${opt} "* | *" ${opt}="*)
                echo "cambox-tally: the release's ExecStart sets ${opt} itself: camera-box would give it twice (issue 1606)" >&2
                return 1 ;;
        esac
    done
    [[ "$flags" =~ ^--machine-name\ [abcdefghijklmnopqrstuvwxyz0123456789-]+(\ --machine-address\ [0123456789.]+)+$ ]] \
        || { echo "cambox-tally: '${flags}' are not the machine options (issue 1606)" >&2; return 1; }
    cat <<DROPIN
# camera-box (issue 1606): the pinned tally release's cambox-tally.service on THIS camera box.
# The root is read-only (setup-device STEP 18) and /var/lib is on it: the release's StateDirectory=
# (/var/lib/private/cambox-tally under DynamicUser=) could not be created at start and the unit would
# not start. It is cleared and the contract's on/off kept in /run/cambox-tally, a tmpfs: an off
# survives a restart of the service (systemctl restart, Restart=always); a stop/start (a deploy) and a
# reboot start it on. "restart", never "yes": a dir kept across a stop stays owned by a released
# dynamic uid another unit can get.
# The machine (rig-service contract v2 section 2) = this box's mediabox identity, the same name and
# addresses as /etc/mediabox/machine.json (issue 1602), which the service reads first once it exists.
[Service]
StateDirectory=
RuntimeDirectory=cambox-tally
RuntimeDirectoryPreserve=restart
ExecStart=
ExecStart=${exec} ${flags} --state-file ${CAMBOX_TALLY_STATE_FILE}
DROPIN
}

# cambox_tally_dropin_for ROOT CAMERA UNIT -> cambox_tally_dropin_text of UNIT for CAMERA's machine
# (tally_machine_identity ROOT CAMERA). rc 1 + a stderr line when CAMERA has no machine identity.
cambox_tally_dropin_for() {
    local root="${1:?tree required}" camera="${2:-}" unit="${3:?unit file required}" ident flags
    ident="$(tally_machine_identity "$root" "$camera")" || return 1
    # shellcheck disable=SC2086  # the identity's words, checked by tally_machine_identity
    flags="$(tally_machine_flags_of $ident)" || return 1
    cambox_tally_dropin_text "$unit" "$flags"
}

# cambox_tally_install ROOT CAMERA -- setup-device.sh: the pinned release's cambox_tally.py + unit +
# (issue 1606) rig_contract.py and camera-box's drop-in for CAMERA (ROOT = the tree holding
# scripts/tally-release.pin), installed + ENABLED, never started (the reboot starts it,
# .claude/rules/provisioning-scripts.md). The drop-in is rendered before anything is written and installed
# FIRST, so a failed install never leaves the release's unit alone (its StateDirectory). Fails
# loud on a release that cannot be read, a camera with no machine identity, or a unit that does not
# read enabled afterwards. Every step checks its rc: setup-device calls it after `||`.
cambox_tally_install() {
    local root="$1" camera="${2:-}" svc state rc=0
    [ -n "$camera" ] || { echo "cambox-tally: the camera's name is required (its machine, issue 1606)" >&2; return 1; }
    svc="$(mktemp -d)" || { echo "cambox-tally: mktemp failed" >&2; return 1; }
    if ! tally_release_service "$root" "$svc"; then
        rm -rf "$svc"
        echo "cambox-tally: the pinned tally release could not be read (above, issue 1599)" >&2
        return 1
    fi
    if ! cambox_tally_dropin_for "$root" "$camera" "$svc/systemd/cambox-tally.service" > "$svc/zz-camera-box.conf"; then
        rm -rf "$svc"
        echo "cambox-tally: the drop-in for ${camera} could not be rendered (above, issue 1606); nothing was installed" >&2
        return 1
    fi
    install -D -m 0644 "$svc/zz-camera-box.conf" "$CAMBOX_TALLY_DROPIN_PATH" \
        && install -D -m 0644 "$svc/scripts/rig_contract.py" "$CAMBOX_TALLY_CONTRACT_PATH" \
        && install -D -m 0755 "$svc/scripts/cambox_tally.py" "$CAMBOX_TALLY_BIN_PATH" \
        && install -D -m 0644 "$svc/systemd/cambox-tally.service" "$CAMBOX_TALLY_SERVICE_PATH" || rc=1
    rm -rf "$svc"
    [ "$rc" = 0 ] || { echo "cambox-tally: could not install $CAMBOX_TALLY_DROPIN_PATH / $CAMBOX_TALLY_CONTRACT_PATH / $CAMBOX_TALLY_BIN_PATH / $CAMBOX_TALLY_SERVICE_PATH (the drop-in first: a failure never leaves the bare release unit, issue 1606)" >&2; return 1; }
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

# cambox_tally_want_sha ROOT CAMERA -> `<sha256 of the release's cambox_tally.py> <of its
# systemd/cambox-tally.service> <of its scripts/rig_contract.py> <of camera-box's drop-in for CAMERA>`:
# what the helper, the unit, CAMBOX_TALLY_CONTRACT_PATH and CAMBOX_TALLY_DROPIN_PATH must carry
# (issue 1606: the last two). rc 1 when the release or CAMERA's machine cannot be read.
cambox_tally_want_sha() {
    local root="${1:?tree required}" camera="${2:-}" x py unit contract dropin
    x="$(mktemp -d)" || { echo "cambox-tally: mktemp failed" >&2; return 1; }
    if ! tally_release_service "$root" "$x"; then rm -rf "$x"; return 1; fi
    if ! cambox_tally_dropin_for "$root" "$camera" "$x/systemd/cambox-tally.service" > "$x/zz-camera-box.conf"; then
        rm -rf "$x"
        return 1
    fi
    py="$(sha256sum "$x/scripts/cambox_tally.py" | cut -d' ' -f1)"
    unit="$(sha256sum "$x/systemd/cambox-tally.service" | cut -d' ' -f1)"
    contract="$(sha256sum "$x/scripts/rig_contract.py" | cut -d' ' -f1)"
    dropin="$(sha256sum "$x/zz-camera-box.conf" | cut -d' ' -f1)"
    rm -rf "$x"
    [ -n "$py" ] && [ -n "$unit" ] && [ -n "$contract" ] && [ -n "$dropin" ] \
        || { echo "cambox-tally: the pinned release's helper, unit or contract module is unreadable" >&2; return 1; }
    printf '%s %s %s %s\n' "$py" "$unit" "$contract" "$dropin"
}

# The remote read verify-device.sh runs on the box: "SHA <sha|none>" (the helper), "UNITSHA <sha|none>"
# (the unit), "ENABLED <state>", "ACTIVE <state>", issue 1606: "CONTRACTSHA <sha|none>" (rig_contract.py),
# "DROPINSHA <sha|none>" (camera-box's drop-in), "CONTRACT <the :9247 /api/status body on one line, empty
# when nothing answers>", then the tally_fw_gather_snippet lines (FWVER / FWSHA / FWMANIFEST / CONF).
# [WAIT_S]: the deploy read-back right after its start waits up to WAIT_S s for the API to listen
# (curl --retry-connrefused); verify-device reads a running box once.
cambox_tally_gather_snippet() {
    local wait="${1:-0}" retry=""
    [[ "$wait" =~ ^[0123456789]+$ ]] || wait=0
    [ "$wait" -gt 0 ] && retry="--retry ${wait} --retry-delay 1 --retry-connrefused --retry-max-time ${wait} "
    printf '%s' "s=\$(sha256sum $CAMBOX_TALLY_BIN_PATH 2>/dev/null | cut -d' ' -f1); echo \"SHA \${s:-none}\"; u=\$(sha256sum $CAMBOX_TALLY_SERVICE_PATH 2>/dev/null | cut -d' ' -f1); echo \"UNITSHA \${u:-none}\"; echo \"ENABLED \$(systemctl is-enabled $CAMBOX_TALLY_SERVICE_NAME 2>/dev/null || echo none)\"; echo \"ACTIVE \$(systemctl is-active $CAMBOX_TALLY_SERVICE_NAME 2>/dev/null || echo none)\"; "
    printf '%s' "k=\$(sha256sum $CAMBOX_TALLY_CONTRACT_PATH 2>/dev/null | cut -d' ' -f1); echo \"CONTRACTSHA \${k:-none}\"; d=\$(sha256sum $CAMBOX_TALLY_DROPIN_PATH 2>/dev/null | cut -d' ' -f1); echo \"DROPINSHA \${d:-none}\"; j=\$(curl -fsS ${retry}--max-time 3 http://127.0.0.1:${TALLY_CONTRACT_PORT}/api/status 2>/dev/null | head -c 65536 | tr -d '\n'); echo \"CONTRACT \${j}\"; "
    tally_fw_gather_snippet
}

# cambox_tally_contract_verdict BLOCK ROOT CAMERA -> ONE line: the CONTRACT line of the gathered BLOCK
# graded against CAMERA's machine (tally_contract_grade): `on|off <name> <addresses>` or
# `fail <reason>`. Always rc 0.
cambox_tally_contract_verdict() {
    local block="$1" root="${2:?tree required}" camera="${3:-}" json ident
    json="$(printf '%s\n' "$block" | sed -n 's/^CONTRACT //p' | head -n 1)"
    if ! ident="$(tally_machine_identity "$root" "$camera" 2>/dev/null)"; then
        printf 'fail cannot be graded: no machine identity for %s (scripts/mediabox_manifest.py, issue 1602)\n' "${camera:-<no camera>}"
        return 0
    fi
    # shellcheck disable=SC2086  # the identity's words, checked by tally_machine_identity
    tally_contract_grade "$json" $ident
}

# cambox_tally_verdict <gathered block> <the helper's sha256 [the unit's [the contract module's [the
# drop-in's]]]> [<the tally_fw_want line>] -- prints "ok" or one reason line. Each further sha256
# (cambox_tally_want_sha) grades that file by bytes too; with the third argument the firmware dir + conf.
cambox_tally_verdict() {
    local block="$1" want wantunit wantcontract wantdropin fwwant="${3:-}" sha unit contract dropin enabled active fw=ok
    read -r want wantunit wantcontract wantdropin _ <<<"${2:-}"
    sha="$(printf '%s\n' "$block" | sed -n 's/^SHA //p' | head -n 1)"
    unit="$(printf '%s\n' "$block" | sed -n 's/^UNITSHA //p' | head -n 1)"
    contract="$(printf '%s\n' "$block" | sed -n 's/^CONTRACTSHA //p' | head -n 1)"
    dropin="$(printf '%s\n' "$block" | sed -n 's/^DROPINSHA //p' | head -n 1)"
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
    elif [ -n "$wantcontract" ] && { [ -z "$contract" ] || [ "$contract" = "none" ]; }; then
        echo "$CAMBOX_TALLY_CONTRACT_PATH is not installed (the pinned tally release's scripts/rig_contract.py: without it cambox-tally fails at start, issue 1606)"
    elif [ -n "$wantcontract" ] && [ "$contract" != "$wantcontract" ]; then
        echo "$CAMBOX_TALLY_CONTRACT_PATH differs from the pinned tally release's scripts/rig_contract.py (sha ${contract:0:12} != ${wantcontract:0:12})"
    elif [ -n "$wantdropin" ] && { [ -z "$dropin" ] || [ "$dropin" = "none" ]; }; then
        echo "$CAMBOX_TALLY_DROPIN_PATH is not installed (camera-box's read-only-root drop-in: without it the release's StateDirectory keeps the unit from starting, issue 1606)"
    elif [ -n "$wantdropin" ] && [ "$dropin" != "$wantdropin" ]; then
        echo "$CAMBOX_TALLY_DROPIN_PATH is not camera-box's drop-in for this camera (sha ${dropin:0:12} != ${wantdropin:0:12}, issue 1606)"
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
# cambox_tally.py, cambox-tally.service, rig_contract.py and fw/ (the pinned tally release's) and
# zz-camera-box.conf (camera-box's drop-in for that camera, issue 1606; written FIRST). The service is stopped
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
    # One function, so a program cut off in transfer runs nothing; no lost ssh ends it inside the window.
    cat <<PROG
_ct_main() {
trap '' HUP INT TERM PIPE
mkdir -p "\$_ct_root/run"
_ct_log="\$_ct_root/run/cambox-tally-deploy.\$\$.log"
exec > >(tee -p -a "\$_ct_log") 2> >(tee -p -a "\$_ct_log" >&2)
_ct_work() {
    install -D -m 0644 "\$_ct_stage/zz-camera-box.conf" "\$_ct_root$CAMBOX_TALLY_DROPIN_PATH" || return 1
    install -D -m 0644 "\$_ct_stage/rig_contract.py" "\$_ct_root$CAMBOX_TALLY_CONTRACT_PATH" || return 1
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
}
_ct_main </dev/null
PROG
}
