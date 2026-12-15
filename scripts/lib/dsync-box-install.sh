#!/usr/bin/env bash
# airuleset:script-ok source-only lib (defines functions only) -- the scripts/lib convention: sourcing runs
# in the CALLER's shell, so strict mode here would leak into it.
#
# scripts/lib/dsync-box-install.sh -- issue 1598: the two parts of setup-device STEP 17 every Linux rig box
# needs, moved here verbatim so a display media box gets the SAME install as a cambox:
#   dsync_box_purge_time_daemons META   purge + mask every competing time daemon (META = the release's
#                                       metapackage to purge first, appliance_release_value REL
#                                       time_daemon_meta; empty = none)
#   dsync_box_install_pinned            /usr/local/bin/dsync = the DANTESYNC_VERSION_PIN release, its sha256
#                                       checked (dsync_release_sha_ok); skipped when that version is there
# The rest of STEP 17 already has its functions: cambox_dsync_unit_text (the unit) and
# dantesync_install_config_json (the config, pinned byte-equal to STEP 17's heredoc by a test).
#
# Contract: run as root on the box with a writable root, as a bare statement under `set -euo pipefail`; the
# caller defines `fail MESSAGE` (prints and exits) and, for the install, DANTESYNC_VERSION_PIN and
# scripts/lib/dsync-release.sh. Consumers: scripts/setup-device.sh STEP 17, and
# scripts/lib/mediabox-dsync.sh, which embeds both in its on-box program through `declare -f`.

dsync_box_purge_time_daemons() {
    local _TD_META="${1-}" _ts _u
    if [ -n "$_TD_META" ]; then
        apt-get purge -y "$_TD_META" 2>/dev/null || true
    fi
    for _ts in systemd-timesyncd chrony ntp ntpsec openntpd; do
        systemctl disable --now "$_ts" 2>/dev/null || true
        apt-get purge -y "$_ts" 2>/dev/null \
            || dpkg --purge --force-depends "$_ts" 2>/dev/null || true
        systemctl mask "$_ts" 2>/dev/null || true
    done
    # #597: linuxptp (ptp4l/phc2sys) is a 2nd class of competing timesync authority -- a rogue PTP
    # daemon would fight dantesync's OWN PTP servo directly on this PTP rig. Unlike the NTP daemons
    # above, its dpkg PACKAGE ("linuxptp") differs from its systemd UNITS ("ptp4l"/"phc2sys"), so it
    # needs its own stanza rather than fitting the shared `for _ts in ...` loop -- but the SAME
    # disable -> purge -> mask order as that loop: disable+stop each unit, purge the ONE shared
    # package, then mask each unit as a backstop. dantesync is a standalone binary
    # (/usr/local/bin/dsync, downloaded below) with no dependency on linuxptp -- safe to purge
    # outright.
    for _u in ptp4l phc2sys; do
        systemctl disable --now "$_u" 2>/dev/null || true
    done
    apt-get purge -y linuxptp 2>/dev/null \
        || dpkg --purge --force-depends linuxptp 2>/dev/null || true
    for _u in ptp4l phc2sys; do
        systemctl mask "$_u" 2>/dev/null || true
    done
}

dsync_box_install_pinned() {
    local DANTESYNC_REPO="${DANTESYNC_REPO:-zbynekdrlik/dsync}" _dantesync_dl_tmp
    # #1066: install the PINNED fleet release (DANTESYNC_VERSION_PIN, single-sourced from
    # scripts/dantesync-version-gate.sh -- the same authority dantesync-fleet-upgrade.sh + the
    # version-parity gate use), NEVER releases/latest. A fresh box that installs "latest" drifts ahead
    # of the fleet the moment a newer dantesync ships (the exact PIN-DRIFT class this batch fixes for
    # the camera-box binary too). Resolve the pinned tag's asset URL from GitHub.
    DANTESYNC_URL=$(curl -fsSL "https://api.github.com/repos/${DANTESYNC_REPO}/releases/tags/v${DANTESYNC_VERSION_PIN}" 2>/dev/null | \
        grep -o '"browser_download_url": *"[^"]*dsync-linux-amd64"' | \
        grep -o 'https://[^"]*' | head -1) || true

    # #450: fail loud -- dantesync disciplines the cluster wall-clock genlock depends on (#8); a box
    # provisioned without it silently free-runs its own clock instead of the fleet's shared reference.
    [ -n "$DANTESYNC_URL" ] || fail "could not get dantesync release URL from GitHub for the pinned v${DANTESYNC_VERSION_PIN} (releases/tags/v${DANTESYNC_VERSION_PIN}) -- dantesync is required for cluster clock sync (#8), not optional"

    # #1289: derive the release's TARGET version from the download URL's own path
    # (.../releases/download/vX.Y.Z/dsync-linux-amd64), and read the CURRENTLY-installed
    # dantesync's own version (per .claude/rules/dantesync-version-reading.md: `dsync --version`
    # answers on every platform, no journal/bundle-state coupling needed). When they already agree,
    # SKIP the download entirely -- both to avoid a needless replace on an idempotent re-run, and
    # because `curl -o` straight onto a RUNNING dsync.service binary fails with ETXTBSY (the
    # kernel refuses to open a currently-executing file for write) -- live, cam5/cam6/cam7,
    # 2026-09-03 11:52-11:56Z.
    DANTESYNC_TARGET_VERSION="$(printf '%s\n' "$DANTESYNC_URL" | grep -oE '/v[0-9]+\.[0-9]+\.[0-9]+/' | head -1 | tr -d '/v' || true)"
    DANTESYNC_CURRENT_VERSION=""
    if [ -x /usr/local/bin/dsync ]; then
        DANTESYNC_CURRENT_VERSION="$(/usr/local/bin/dsync --version 2>/dev/null | grep -oE '[0-9]+\.[0-9]+\.[0-9]+' | head -1 || true)"
    fi

    if [ -n "$DANTESYNC_TARGET_VERSION" ] && [ "$DANTESYNC_CURRENT_VERSION" = "$DANTESYNC_TARGET_VERSION" ]; then
        echo "  dantesync already at v$DANTESYNC_CURRENT_VERSION -- skipping download"
    else
        # download to a temp file and `install -m 0755` it into place, never `curl -o` straight onto
        # the live path (see #1289 rationale above) -- install's rename-into-place semantics are safe
        # over a running dsync.service.
        _dantesync_dl_tmp="$(mktemp)"
        curl -fsSL "$DANTESYNC_URL" -o "$_dantesync_dl_tmp" 2>/dev/null \
            || {
                rm -f "$_dantesync_dl_tmp"
                fail "failed to download dantesync from $DANTESYNC_URL"
            }
        [ -s "$_dantesync_dl_tmp" ] || {
            rm -f "$_dantesync_dl_tmp"
            fail "downloaded dantesync from $DANTESYNC_URL is empty"
        }
        dsync_release_sha_ok dsync-linux-amd64 "$DANTESYNC_TARGET_VERSION" "$(sha256sum "$_dantesync_dl_tmp" | awk '{print $1}')" || {
            rm -f "$_dantesync_dl_tmp"
            fail "downloaded dsync from $DANTESYNC_URL is not the pinned release"
        }
        install -m 0755 "$_dantesync_dl_tmp" /usr/local/bin/dsync || {
            rm -f "$_dantesync_dl_tmp"
            fail "could not install downloaded dantesync from $DANTESYNC_URL to /usr/local/bin/dsync"
        }
        rm -f "$_dantesync_dl_tmp"
    fi
}
