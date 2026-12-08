#!/usr/bin/env bash
# cambox-tally: the camera's tally light over the cambox's USB, WiFi the fallback (issue 1578,
# owner 8.12.2026). The ONE place that names what setup-device.sh installs and what verify-device.sh
# (be) grades: scripts/cambox_tally.py as /usr/local/sbin/cambox-tally + systemd/cambox-tally.service,
# enabled and running (it waits quietly when no light is plugged in).
# Sourced; defines functions only.
set -euo pipefail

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

# The remote read verify-device.sh runs on the box: "SHA <sha|none>", "ENABLED <state>", "ACTIVE <state>".
cambox_tally_gather_snippet() {
    printf '%s' "s=\$(sha256sum $CAMBOX_TALLY_BIN_PATH 2>/dev/null | cut -d' ' -f1); echo \"SHA \${s:-none}\"; echo \"ENABLED \$(systemctl is-enabled $CAMBOX_TALLY_SERVICE_NAME 2>/dev/null || echo none)\"; echo \"ACTIVE \$(systemctl is-active $CAMBOX_TALLY_SERVICE_NAME 2>/dev/null || echo none)\";"
}

# cambox_tally_verdict <gathered block> <expected sha256> -- prints "ok" or one reason line.
cambox_tally_verdict() {
    local block="$1" want="$2" sha enabled active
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
        echo "ok"
    fi
}
