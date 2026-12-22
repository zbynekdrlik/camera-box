#!/bin/bash
# shellcheck extended-analysis=false # issue 1395: dataflow over this file's sourced closure passed 1 GB RSS, see scripts/lib/shellcheck-pin.sh
#
# Camera-Box Device Setup Script
# Sets up a clean Ubuntu installation as a camera-box appliance
#
# Usage: ./setup-device.sh [--yes|-y] [--binary <url|path>] [--probe-binary <url|path>] [--run <ci.yml run id>]
#                         [--relay-binary <url|path>] [--rig-mode test|event] DEVICE_NAME
# Example: ./setup-device.sh CAM5        (case-insensitive; cam5 works too)
#
# By default the camera-box binary comes from the latest successful ci.yml run on `main` (the
# fleet's production pin, matching scripts/deploy-fleet.sh) -- NOT the dev tip (#1066/#1136).
#
# DEVICE_NAME is resolved via scripts/camera-set.sh (#24/#451 -- the single source of truth for
# the cam1-6 fleet map): IP address / VBAN stream name / genlock emit-rate are all DERIVED from
# it, never passed as free-text positional args (#450). An unknown name fails loudly through
# camera-set.sh's fail-closed `case` -- never silently provisions the wrong box.
#

set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=scripts/lib/cli-log.sh
. "$HERE/lib/cli-log.sh"  # RED/GREEN/YELLOW/BLUE/NC + log()/info()/warn()/err() (#559/#568) --
                          # this script keeps its own fail() below (different shape/behavior:
                          # a hard exit, "FAIL: msg" not "[ERROR] msg" -- so it stays local rather
                          # than folding into cli-log.sh's err()).

# fail MSG -- print in red to stderr and exit non-zero. This is a ONE-SHOT provisioner
# (script-failure-policy): every install step that could otherwise leave the box
# half-configured (binary/NDI/ALSA/dantesync) fails loud here instead of warn-and-continue (#450).
fail() {
    echo -e "${RED}FAIL: $1${NC}" >&2
    exit 1
}

# shellcheck source=scripts/camera-set.sh
. "$HERE/camera-set.sh"
# shellcheck source=scripts/lib/rig-grandmaster.sh
. "$HERE/lib/rig-grandmaster.sh"  # rig_grandmaster_ip() -- the DNS-named PTP grandmaster (#1307)   # camera_resolve() -- NAME -> IP / VBAN stream / genlock FPS (#450)
# shellcheck source=scripts/lib/dantesync-fleet.sh
. "$HERE/lib/dantesync-fleet.sh"  # dantesync_fleet_camera_gm_host -- the venue grandmaster STEP 17 writes (issue 1553)
# shellcheck source=scripts/lib/rt-kernel-plan.sh
. "$HERE/lib/rt-kernel-plan.sh"  # rt_kernel_line_held_metas -- the fleet kernel line STEP 15 holds (issue 1446)
# shellcheck source=scripts/lib/appliance-release.sh
. "$HERE/lib/appliance-release.sh"  # os_release_codename / appliance_release_value -- the box's release
                                    # names its kernel line (issue 1598; rt-kernel-plan.sh reads it too)

# shellcheck source=scripts/lib/log-bound.sh
. "$HERE/lib/log-bound.sh"  # log_bound_logrotate_config/log_bound_timer_dropin (#679) -- also
                            # sourced (unmodified) by verify-device.sh's (s) check and
                            # create-usb-linux.sh, single source of truth for the size cap + paths

# shellcheck source=scripts/lib/log-diet.sh
. "$HERE/lib/log-diet.sh"  # log_diet_journald_dropin (#762) -- also sourced (unmodified) by
                           # verify-device.sh's (u) check and create-usb-linux.sh, single source
                           # of truth for the journald RuntimeMaxUse cap path/value

# shellcheck source=scripts/lib/ro-root.sh
. "$HERE/lib/ro-root.sh"  # ro_root_root_line / ro_root_tmpfs_line (issue 808) -- the ONE read-only
                          # root canon STEP 18 writes

# shellcheck source=scripts/lib/remoteos-mcp.sh
. "$HERE/lib/remoteos-mcp.sh"  # remoteos_mcp_install -- the ONE remoteos-mcp venv install (the MCP agent step; issue 1361)
# shellcheck source=scripts/lib/mgmt-liveness.sh
. "$HERE/lib/mgmt-liveness.sh"  # mgmt_liveness_selfcheck_script / _service_unit / _timer_unit (#1309)
# shellcheck source=scripts/lib/remote-logging.sh
. "$HERE/lib/remote-logging.sh"  # remote_log_netconsole_setup_script_content / _service_unit_content /
                                 # remote_log_journal_upload_conf_content / _dropin_content (#1311) --
                                 # off-box kernel(netconsole)+journal(upload) forensics; also sourced
                                 # by verify-device.sh's (ak) check + create-usb-linux.sh base image
                                # -- the on-box ssh-banner self-heal; ONE source of truth shared with
                                # verify-device.sh's (aj) check (the pure decision embedded via declare -f)

# shellcheck source=scripts/lib/cambox-housekeeping-cpus.sh
. "$HERE/lib/cambox-housekeeping-cpus.sh"  # cambox_hk_install_dropin -- the [housekeeping-cpus] sub-step
                              # (issue 1367; SAME lib verify-device.sh (au) grades with)
# shellcheck source=scripts/lib/cambox-zram.sh
. "$HERE/lib/cambox-zram.sh"  # cambox_zram_install_dropin / CAMBOX_ZRAM_PACKAGE -- the [zram-swap] sub-step
                              # (issue 1428; SAME lib verify-device.sh (at) + create-usb-linux.sh use)
# shellcheck source=scripts/lib/bkshading-relay-provision.sh
. "$HERE/lib/bkshading-relay-provision.sh"  # bkshading_relay_provision_install / _expected_enable_state /
                                            # _binary_plan / _fetch_binary (issue 808) -- the ONE relay install
                                            # body, shared with bkshading-provision-relay.sh; it sources the
                                            # the pinned shading release.
                                            # verify-device.sh (ao) grades the result.
# shellcheck source=scripts/lib/ci-run-resolve.sh
. "$HERE/lib/ci-run-resolve.sh"  # ci_run_latest_success -- the ONE head-anchored CI run resolver (#1394),
                                 # shared with deploy-fleet.sh / bkshading-deploy-relay.sh; STEP 3 and
                                 # STEP 3b resolve their default camera-box / probe-tools run through it.
# shellcheck source=scripts/lib/udev-camera-box.sh
. "$HERE/lib/udev-camera-box.sh"  # udev_camera_box_rules_content/udev_camera_box_helper_script_content
                                   # (#894) -- also sourced (unmodified) by verify-device.sh's (w)
                                   # check and create-usb-linux.sh, single source of truth for the
                                   # conditional restart-on-hotplug + autosuspend-on-readd udev rule
# shellcheck source=scripts/lib/camera-box-free-device.sh
. "$HERE/lib/camera-box-free-device.sh"  # camera_box_free_capture_device_script_content /
                                          # camera_box_free_capture_device_dropin_content (#772) --
                                          # also sourced by verify-device.sh's (y) check; the
                                          # ExecStartPre device-free bake-in for vcapture.service
# shellcheck source=scripts/lib/interkom-audio.sh
. "$HERE/lib/interkom-audio.sh"  # interkom_asound_conf_content / interkom_mic_pct / interkom_pcm_pct
                                  # (#782) -- also sourced by verify-device.sh's (aa) check, single
                                  # source of truth for the by-NAME asound.conf + per-box interkom
                                  # Mic/PCM mixer-gain table (STEP 5 write + STEP 16 amixer apply)

# shellcheck source=scripts/lib/dscp-nft.sh
. "$HERE/lib/dscp-nft.sh"  # dscp_nft_ruleset_content / dscp_nft_service_unit_content (dantesync
                           # issue 52) -- also sourced by verify-device.sh's (ae) check +
                           # create-usb-linux.sh, single source of truth for the NTP-client DSCP
                           # nftables OUTPUT-mangle rule (udp dport 123 -> dscp ef) + its boot oneshot

# shellcheck source=scripts/lib/nic-standard.sh
. "$HERE/lib/nic-standard.sh"  # issue 1577: dstack's ONE NIC standard -- STEP 14 installs + applies it
# shellcheck source=scripts/lib/cambox-egress-pacing.sh
. "$HERE/lib/cambox-egress-pacing.sh"  # issue 1242: the ONE declaration of the NDI egress pacing
                                       # (fq maxrate) + the generated boot script the
                                       # [egress-pacing] sub-step installs -- also sourced by
                                       # verify-device.sh's (ap) check + the E2E [0/8] row

# shellcheck source=scripts/lib/cambox-jxs-target.sh
. "$HERE/lib/cambox-jxs-target.sh"  # issue 1387: the JPEG XS link target from the venue fact files
                                    # (STEP 7's drop-in) -- also sourced by verify-device.sh's (ay) check

# shellcheck source=scripts/lib/cambox-tally.sh
. "$HERE/lib/cambox-tally.sh"  # issue 1578: the [tally-usb] sub-step (tally light over USB, WiFi fallback)
. "$HERE/lib/cambox-autofocus.sh"  # issue 1634: the [autofocus] sub-step (the cameras of autofocus-release.pin)
. "$HERE/lib/vcapture-unit-migrate.sh"  # issue 1599: camera-box.service -> vcapture.service before STEP 3
# shellcheck source=scripts/lib/cambox-state.sh
. "$HERE/lib/cambox-state.sh"  # issue 1643: vcapture.service.d/state.conf (vcapture keeps its settings)
. "$HERE/lib/vcapture-core-dump.sh"  # issue 1638: vcapture.service.d/core-dump.conf (a core on abort)
. "$HERE/lib/vcapture-cpu-weight.sh"  # issue 1629: the CPU weights (vcapture first)
# shellcheck source=scripts/lib/mediabox-status.sh
. "$HERE/lib/mediabox-status.sh"  # issue 1602: the [mediabox-status] sub-step (the machine service, :8893)
# shellcheck source=scripts/lib/cambox-intercom-switch.sh
. "$HERE/lib/cambox-intercom-switch.sh"  # issue 1566: the declared intercom mode and its ONE apply
                                         # program (STEP 7 runs its `provision` phase)

# shellcheck source=scripts/lib/ndi-discovery.sh
. "$HERE/lib/ndi-discovery.sh"  # ndi_discovery_cambox_plan / ndi_discovery_cambox_apply_plan
                                # (issue 1389) -- also sourced by verify-device.sh's (an) check +
                                # setup-strih.sh, single source of truth for the receiver-side NDI
                                # config; a cambox carries NO networks.ips (ROZHODNUTÉ 5879261962)

# shellcheck source=scripts/lib/ndi-provision.sh
. "$HERE/lib/ndi-provision.sh"  # NDI_VERSION_PIN + ndi_bootstrap_peer_list / ndi_runtime_version_matches_pin
                                # (#1066) -- also sourced by verify-device.sh's (o) check, single source of
                                # truth for the NDI runtime pin + the STEP 4 fleet-peer bootstrap list
# shellcheck source=scripts/lib/efi-boot-entry.sh
. "$HERE/lib/efi-boot-entry.sh"  # EFI_CAM_BOX_LABEL/_LOADER + efi_cam_box_bootnums / efi_cam_box_leads /
                                 # efi_boot_order_lead (#1066 D6) -- shared with create-usb-linux.sh +
                                 # verify-device.sh (al) for the named cam-box UEFI entry on the box
# shellcheck source=scripts/lib/grub-fast-boot.sh
. "$HERE/lib/grub-fast-boot.sh"  # grub_fast_boot_apply (#1394) -- the ONE declaration of the no-menu,
                                 # no-countdown GRUB settings STEP 10 applies; shared with
                                 # create-usb-linux.sh / build-image.sh and verify-device.sh (aq)
# shellcheck source=scripts/lib/rig-timezone.sh
. "$HERE/lib/rig-timezone.sh"  # rig_timezone_apply / rig_timezone_zoneinfo (issue 1415) -- the ONE rig
                               # time zone STEP 1 writes; shared with create-usb-linux.sh, the OBS-box
                               # baseline and verify-device.sh (as)

# shellcheck source=scripts/lib/cambox-dsync-unit.sh
. "$HERE/lib/cambox-dsync-unit.sh"  # cambox_lan_nic / cambox_dsync_unit_text -- STEP 17's dsync unit,
                                    # bound to the LAN NIC (issue 1439)
# shellcheck source=scripts/lib/dantesync-install.sh
. "$HERE/lib/dantesync-install.sh"  # issue 1487: dantesync_install_retire_legacy + the pinned shas
# shellcheck source=scripts/lib/dsync-box-install.sh
. "$HERE/lib/dsync-box-install.sh"  # issue 1598: dsync_box_purge_time_daemons / dsync_box_install_pinned (STEP 17)
# shellcheck source=scripts/dantesync-version-gate.sh
. "$HERE/dantesync-version-gate.sh"  # DANTESYNC_VERSION_PIN (#1066, source-safe: its source-guard
                                     # returns before the gate logic runs) -- the SAME single source
                                     # scripts/dantesync-fleet-upgrade.sh already uses; STEP 17 installs
                                     # that pinned release, never releases/latest

# GitHub repo + CI channel for installing the fleet-matching binary. #1066: the fleet's production
# truth is MAIN's pinned release (early-gate PIN doctrine, issue 1136) -- a fresh provision defaults
# to the SAME source scripts/deploy-fleet.sh uses (latest successful ci.yml run on `main`), NOT the
# dev tip. cam1 came up on 1.7.0-dev.626 vs main's dev.624 and tripped the [0/8] PIN-DRIFT gate
# (2026-09-13). Override with --binary <url|path> / --run <id> / CAMERA_BOX_CI_BRANCH.
GITHUB_REPO="zbynekdrlik/camera-box"
CI_BRANCH="${CAMERA_BOX_CI_BRANCH:-main}"

# Fleet NDI runtime source -- the licensed .so is never built by CI, so a fresh box fetches it
# from a known-good fleet peer instead of requiring a manual per-box scp copy (STEP 4, #457).
# shellcheck disable=SC2034  # #1066: consumed cross-file by ndi_bootstrap_peer_list (scripts/lib/ndi-provision.sh), which STEP 4 sources
NDI_PEER="${CAMERA_BOX_NDI_PEER:-10.77.9.61}"
NDI_PEER_PW="${CAM_PW:-newlevel}"

# --- PURE functions (no root, no network, no side effects -- sourced + unit-tested from
# tests/setup_device_pure_functions.rs; the BASH_SOURCE guard below skips the destructive
# provisioning flow when sourced. Same convention as scripts/setup-imag.sh.) --------------------

# resolve_device_name NAME -- resolves a single fleet camera name (case-insensitive: CAM5, cam5,
# Cam5 all equivalent -- the historical hostname convention is uppercase) to DEVICE_NAME
# (uppercase hostname, e.g. CAM5) / DEVICE_IP / VBAN_STREAM (lowercase stream name, e.g. cam5) /
# CAMERA_GENLOCK_FPS (per-cam emit rate, #451), via scripts/camera-set.sh's camera_resolve().
# Fails loud on an unknown/empty name: camera-set.sh's own fail-closed `case` already rejects it
# and prints why; this just turns that nonzero return into a hard exit instead of letting a
# careless caller ignore it and provision the wrong box.
resolve_device_name() {
    local raw="${1:-}"
    local lc
    lc="$(printf '%s' "$raw" | tr '[:upper:]' '[:lower:]')"
    camera_resolve "$lc" || exit 1
    DEVICE_NAME="$(printf '%s' "$CAMERA_NAME" | tr '[:lower:]' '[:upper:]')"
    DEVICE_IP="$CAMERA_IP"
    VBAN_STREAM="$CAMERA_NAME"
}

# #528 design pivot (2026-07-08): this script used to carry config_toml_display_section() /
# execstart_display_flag() here, wiring a per-cam CAMERA_DISPLAY_SOURCE / CAMERA_DISPLAY_
# EXECSTART_SOURCE table entry (scripts/camera-set.sh) into either config.toml's [display]
# section or a baked ExecStart --display flag. The owner rejected the whole per-box-config
# approach (camboxes have no keyboard/mouse; the preview monitor moves between cameras during an
# event, so a static per-box table can never track it) -- the HDMI cameraman preview is now
# UNCONDITIONAL and fleet-wide, baked directly into the binary's default (`DEFAULT_DISPLAY_SOURCE`
# in vstack:cambox/src/main.rs). Neither STEP 6 (config.toml) nor STEP 7 (ExecStart) needs to wire anything for
# it any more; both pure functions are gone.

# cleanup_bak_cruft DIR PATTERN... -- removes any files directly under DIR matching the given
# glob PATTERN(s) (#453: fleet self-heal for inert `.bak` leftovers -- a manual NDI upgrade left
# stale `/usr/lib/ndi/libndi.so.6*.bak` files on cam1/cam2/cam4, and a stale drop-in edit left
# `vcapture.service.d/genlock.conf.bak-30` on cam1; neither is loaded by anything -- ldconfig
# never resolves a `.bak` suffix, systemd only reads `*.conf` -- but a fresh/re-provisioned box
# should not carry the cruft forward forever). Idempotent (a no-op when nothing matches); exact
# glob-scoped to DIR + the given PATTERN(s) ONLY -- never a broad/recursive rm. Echoes one line
# per file actually removed so a provisioning run shows what it cleaned.
cleanup_bak_cruft() {
    local dir="${1:?cleanup_bak_cruft: directory required}"
    shift
    local pattern f
    for pattern in "$@"; do
        for f in "$dir"/$pattern; do
            [ -e "$f" ] || continue
            # Only ever remove regular files / symlinks. A stray `.bak`-named DIRECTORY would make
            # `rm -f` exit 1 and abort the whole provisioner under `set -e` -- skip it instead.
            [ -f "$f" ] || [ -L "$f" ] || continue
            rm -f -- "$f"
            echo "  Removed stale cruft: $f"
        done
    done
}

# cam2_is_painter_box DEVICE_NAME -> 0 iff DEVICE_NAME (already uppercased by resolve_device_name)
# is "CAM2", the ONE fixed painter box. #863: cam2 is permanently excluded from
# camera_strih_route() (scripts/camera-set.sh / recording-e2e.sh) -- its monitor is a diagnostic
# screen, never a camera-operator return preview. This is a FIXED-ROLE gate (like cam1 being the
# default source camera), NOT a re-introduction of the per-box preview-routing table #528
# rejected -- it decides nothing about WHICH camera's feed shows anywhere, only whether THIS one
# architecturally-fixed box gets the permanent devel-mode painter installed.
cam2_is_painter_box() {
    [ "${1:-}" = "CAM2" ]
}

# cam2_painter_no_display_dropin_content -> the systemd drop-in text that makes camera-box on
# cam2 PERMANENTLY skip its own --display thread (#863). cam2-painter.service (below) is the SOLE
# owner of cam2's /dev/fb0 / DRM master -- if camera-box's own unconditional HDMI preview (#528)
# also grabbed it, the two would race the same physical output with undefined visual result, the
# same conflict rig-mode.sh's TRANSIENT #291 no-display drop-in avoids during a measurement
# window. Here it's PERMANENT because cam2's painter role is architecturally fixed, not a
# per-run state.
cam2_painter_no_display_dropin_content() {
    cat <<'EOF'
[Service]
# #863: cam2 is the fixed painter box -- camera-box's own display thread must never grab
# /dev/fb0 (or DRM master) here; cam2-painter.service is always the sole owner of this
# box's monitor.
Environment=CAMERA_BOX_NO_DISPLAY=1
EOF
}

# cam2_painter_service_unit_content -> the systemd unit text for the PERMANENT devel-mode dual-QR
# painter (#863 -- "V devel režime má na cam2 monitore trvale bežať QR"). Mirrors the exact
# pinned flags rig-mode.sh's TEST-mode painter uses (qr-size 700, paint-fps 60, --dual-qr) --
# colour-scale/motion-sweep AND (#984) the QPSK audio marker all default ON under --paint-only
# (vstack:cambox/src/audio_marker_policy.rs / vstack:cambox/src/bin/frame-probe.rs), so nothing else needs to be passed for
# this unit to be audible. #984: a permanently-missing --audio-marker flag here is exactly the
# bug that left this unit painting QR forever with zero sound -- the marker's ALSA device is now
# resolved LIVE (never a hardcoded pin) and a failure to open it degrades (loud ERROR, keeps
# painting) instead of crashing the unit. duration-secs is a large-but-finite bound (~1 year)
# because frame-probe has no "run forever" mode; Restart=always self-heals both that eventual
# natural exit and any crash, so the monitor practically never goes dark on its own.
# #1008/#937: --marker-log /run/rig-qpsk-markers.csv -- TEST mode now hands STEADY STATE to this
# permanent unit (rig-mode.sh test, via cam2_painter_steady_state_handoff_cmds) instead of a
# disposable 2h nohup, so the unit itself must write the growing QPSK marker CSV the offline
# verdict pairs audio->frame from AND the "must-stay-alive" liveness check reads. Promotes the
# live 2026-08-06 10-marker-log.conf drop-in into the base unit (single source of truth).
# #1312: --wall-clock stamps each emit_ts_ns on CLOCK_REALTIME (the DanteSync-disciplined wall
# clock) instead of the painter's monotonic start.elapsed(), so the dev1 avlatency handover check
# (measurement-chain-latency.sh) can pair this permanent painter's markers against dev1's
# wall-clock mbc meter onsets instead of reading UNKNOWN forever (the monotonic-emit trap). Safe
# no-op for the A/V verdict path (av_sync_recording.rs pairs by fid, ignores emit_ts). Takes effect
# after a cam2 re-provision (or a remount-rw unit edit + daemon-reload + painter restart).
cam2_painter_service_unit_content() {
    cat <<'EOF'
[Unit]
Description=cam2 permanent dual-QR devel-mode painter (#863)
Documentation=https://github.com/zbynekdrlik/camera-box
After=vcapture.service
Wants=vcapture.service

[Service]
Type=simple
ExecStart=/usr/local/bin/frame-probe --paint-only --dual-qr --qr-size 700 --paint-fps 60 --duration-secs 31536000 --marker-log /run/rig-qpsk-markers.csv --wall-clock
Restart=always
RestartSec=2

StandardOutput=journal
StandardError=journal
SyslogIdentifier=cam2-painter

[Install]
WantedBy=multi-user.target
EOF
}

# root_mount_is_readonly OPTS -> 0 iff the FIRST comma-token of a mount-options string is exactly
# "ro" (the kernel always emits ro/rw first). Substring-safe: a rw mount carrying
# "errors=remount-ro" is correctly NOT read as read-only. issue 808: the reading itself is
# ro_root_mount_mode in scripts/lib/ro-root.sh (sourced above; shared with
# the relay deploy). verify-device.sh keeps its own copy of the same contract
# (#547), parity-tested against the lib by tests/python/test_ro_root_808.py.
root_mount_is_readonly() {
    [ "$(ro_root_mount_mode "${1:-}")" = ro ]
}

# ROOT_WAS_RO -- set by ensure_root_writable(), read by restore_root_mode() (#599). Tracks whether
# THIS run found root already read-only (an in-place re-provisioning pass against an
# already-booted appliance) so restore_root_mode() only remounts back to ro if THIS run is the one
# that changed it. A first-provisioning run (root naturally rw -- STEP 18 below only WRITES the ro
# fstab; that only takes effect on the NEXT reboot) must never be force-remounted ro early.
ROOT_WAS_RO=false

# ensure_root_writable -- #599, call site moved by #1289: STEP 1 (hostname) through STEP 18
# (fstab rewrite) below all write under /etc or /usr at some point, all of which require a
# writable root. On a FIRST provisioning run root is naturally rw, but on an IN-PLACE RE-RUN
# against an already-booted ro appliance (the box's own "self-heal on the next provisioning
# pass"), root is `ro` -- every apt-get/dpkg call in STEP 15-17 then fails and is swallowed by the
# `|| true`/`2>/dev/null` guards, silently leaving a purge/install that never took effect while
# the script still reports success (and STEP 1's OWN hostname write, which has no such guard,
# aborts the whole run outright -- live, cam6 10.77.9.66, 2026-09-03). Detect ro root up front and
# remount rw BEFORE ANY of those steps run -- the call site sits right after the confirm prompt,
# before even the pre-flight curl install (#1289; it used to sit right before STEP 15, per #599,
# which left STEP 1-14 unprotected). Stop+mask PackageKit and unattended-upgrades first (rig-
# timesync-single-authority incident: PackageKit is D-Bus-activated by apt and holds an open write
# handle on /var/lib/PackageKit/transactions.db, which later blocks `mount -o remount,ro /` with
# EBUSY) so neither can reactivate mid-run. FAIL LOUD if the remount itself doesn't succeed --
# never silently proceed on a still-ro root and claim success afterward.
#
# If a fail() call anywhere from STEP 1 through STEP 17 aborts the script while root is rw (e.g.
# the STEP 17 dantesync download failing), restore_root_mode() never runs and the live mount stays
# rw until the next reboot -- bounded/self-healing (the ro fstab from the PRIOR successful pass
# still pins ro on reboot), not the claims-success-while-wrong failure #599 targets, so no explicit
# trap is added here.
# install_executable_if_changed SRC DEST (issue 1394) -- install SRC at DEST 0755 through a NEW inode
# (`install`, safe over a running binary) only when the bytes differ or DEST is missing. A byte-identical
# DEST keeps its inode: replacing it under the running service left the old inode mapped, and STEP 18's
# remount read-only then failed busy (PP cam1/cam4, 21.11.2026).
install_executable_if_changed() {
    local src="$1" dest="$2"
    if [ -f "$dest" ] && cmp -s "$src" "$dest"; then
        chmod 0755 "$dest" || return 1
        echo "  ${dest}: byte-identical to the new binary -- unchanged (no new inode)"
        return 0
    fi
    install -m 0755 "$src" "$dest"
}

ensure_root_writable() {
    local opts
    # `findmnt` failing outright (missing binary, unreadable /proc) must not silently read as "not
    # ro" -- fall back to /proc/mounts directly, mirroring verify-device.sh's identical fallback
    # for the same read, so a transient findmnt failure on a genuinely-ro box can't reproduce #599
    # by skipping the remount.
    opts="$(findmnt -no OPTIONS / 2>/dev/null || awk '$2=="/"{print $4; exit}' /proc/mounts 2>/dev/null)"
    if root_mount_is_readonly "$opts"; then
        ROOT_WAS_RO=true
        echo "  Root is read-only (re-provisioning an already-booted appliance) -- remounting rw"
        systemctl stop packagekit unattended-upgrades 2>/dev/null || true
        systemctl mask packagekit unattended-upgrades 2>/dev/null || true
        mount -o remount,rw / \
            || fail "root is read-only ('$opts') and 'mount -o remount,rw /' failed -- cannot safely apply package/config changes on a re-run (#599)"
    fi
}

# restore_root_mode -- #599 counterpart to ensure_root_writable(): if THIS run remounted rw, put
# root back to ro once every write in STEP 15-18 is done, instead of leaving a re-provisioned box
# unexpectedly rw until its next reboot. Stops PackageKit + unattended-upgrades again first (an
# apt-get call in STEP 15-17 may have D-Bus-reactivated PackageKit despite the earlier mask), then
# FAILS LOUD if the remount back to ro does not stick -- a script that silently leaves the box rw
# after printing "Setup Complete!" is exactly the false-success failure #599 exists to close.
restore_root_mode() {
    if [ "$ROOT_WAS_RO" = true ]; then
        systemctl stop packagekit unattended-upgrades 2>/dev/null || true
        mount -o remount,ro / \
            || fail "could not remount root back to read-only after applying package/config changes (#599) -- box would be left unexpectedly rw"
        echo "  Root remounted back to read-only"
    fi
}

# confirm_setup ASSUME_YES -> 0 = proceed, 1 = abort (issue 1311). ASSUME_YES=1 (the `--yes|-y`
# flag, the same contract as create-usb-linux.sh) skips the prompt for a remote/unattended run.
# Otherwise it asks once; an EOF on stdin (a non-interactive run without --yes) reads as "no",
# so the script aborts instead of hanging or proceeding on a guess.
confirm_setup() {
    if [ "${1:-0}" = "1" ]; then
        echo "  --yes: non-interactive run, skipping the confirmation prompt"
        return 0
    fi
    local reply=""
    read -p "Continue with setup? (y/N) " -n 1 -r reply || true
    echo
    [[ $reply =~ ^[Yy]$ ]]
}

# --- Early clock sanity (issue 1311) ------------------------------------------------------------
# A fresh image booted after a CMOS reset came up with its clock two months behind; apt then fails
# ("Release file ... is not valid yet") and TLS downloads fail until dantesync (STEP 17) runs. So
# before the first apt/curl, compare the clock with the HTTP `Date` header of the Ubuntu archive
# and, when the box is more than CLOCK_SANITY_MAX_BEHIND_S behind, set it FORWARD from that header.
# Forward only: a box AHEAD of the archive is never moved back. dantesync owns the clock afterwards.
CLOCK_SANITY_HOST="archive.ubuntu.com"
CLOCK_SANITY_PATH="/ubuntu/"
CLOCK_SANITY_PORT=80
CLOCK_SANITY_MAX_BEHIND_S=86400

# http_date_header_value <http-headers> -> the value of the `Date:` header (case-insensitive,
# CR-stripped), or empty when there is none. Pure; always returns 0.
http_date_header_value() {
    printf '%s\n' "$1" | tr -d '\r' \
        | awk '!found && tolower($0) ~ /^date:[ \t]*/ {found=1; sub(/^[^:]*:[ \t]*/, ""); print}' || true
}

# http_date_to_epoch <http-date> -> epoch seconds, or empty for an empty/unparseable date.
# (An empty argument must stay empty: `date -d ""` would read as today's midnight.)
http_date_to_epoch() {
    [ -n "$1" ] || return 0
    date -u -d "$1" +%s 2>/dev/null || true
}

# clock_sanity_decision <now-epoch> <server-epoch> -> `set` when the box is MORE than
# CLOCK_SANITY_MAX_BEHIND_S behind the server; `ok` otherwise (including a box AHEAD of the
# server -- never moved backward); `unknown` when either value is missing or not a number.
clock_sanity_decision() {
    case "${1:-}" in '' | *[!0-9]*) echo unknown; return 0 ;; esac
    case "${2:-}" in '' | *[!0-9]*) echo unknown; return 0 ;; esac
    if [ $(($2 - $1)) -gt "$CLOCK_SANITY_MAX_BEHIND_S" ]; then
        echo set
    else
        echo ok
    fi
}

# Seams (tests override these after sourcing): the clock read, the network fetch, the clock set.
clock_sanity_now_epoch() { date -u +%s; }

# clock_sanity_fetch_headers -> the HTTP response headers of the archive, non-zero on failure.
# curl when present; the create-usb base image ships WITHOUT curl (the pre-flight below installs it
# with apt -- exactly what a wrong clock breaks), so fall back to a plain HTTP HEAD over bash's own
# /dev/tcp, bounded by timeout. Plain HTTP on purpose: TLS is what a wrong clock breaks.
clock_sanity_fetch_headers() {
    if command -v curl >/dev/null 2>&1; then
        curl -sSI --max-time 10 "http://${CLOCK_SANITY_HOST}:${CLOCK_SANITY_PORT}${CLOCK_SANITY_PATH}" 2>/dev/null && return 0
    fi
    # shellcheck disable=SC2016  # the single-quoted program is expanded by the inner bash, on purpose
    timeout 10 bash -c 'exec 3<>"/dev/tcp/$1/$3" || exit 1
        printf "HEAD %s HTTP/1.0\r\nHost: %s\r\nConnection: close\r\n\r\n" "$2" "$1" >&3
        head -c 8192 <&3' _ "$CLOCK_SANITY_HOST" "$CLOCK_SANITY_PATH" "$CLOCK_SANITY_PORT" 2>/dev/null
}

clock_sanity_set_clock() { date -u -s "@$1" >/dev/null; }

# clock_sanity_fix_from_archive -- the orchestration. Non-fatal when the archive cannot be read
# (it warns: apt will then show the real error); fatal only when a needed forward step fails.
clock_sanity_fix_from_archive() {
    local headers date_str server now verdict
    echo "  Checking the system clock against http://${CLOCK_SANITY_HOST}${CLOCK_SANITY_PATH} (Date header)..."
    headers="$(clock_sanity_fetch_headers)" || headers=""
    date_str="$(http_date_header_value "$headers")"
    server="$(http_date_to_epoch "$date_str")"
    now="$(clock_sanity_now_epoch)"
    verdict="$(clock_sanity_decision "$now" "$server")"
    case "$verdict" in
        set)
            # printf %s: the Date text comes off the network and must never be escape-interpreted.
            printf '%b  !!! CLOCK: the system clock is %s day(s) BEHIND the Ubuntu archive (box epoch %s, archive Date '"'"'%s'"'"') -- a CMOS reset? Setting the clock FORWARD to the archive time so apt/TLS work. dantesync (STEP 17) owns the clock from then on (issue 1311).%b\n' \
                "$YELLOW" "$(((server - now) / 86400))" "$now" "$date_str" "$NC"
            clock_sanity_set_clock "$server" \
                || fail "the clock is $(((server - now) / 86400)) day(s) behind and 'date -s' failed -- apt/TLS will fail; set the clock by hand and re-run (issue 1311)"
            echo "  clock now: $(date -u '+%Y-%m-%d %H:%M:%S UTC')"
            ;;
        ok)
            printf '  clock OK (within %ss of the archive Date '"'"'%s'"'"', or ahead of it -- never moved back)\n' "$CLOCK_SANITY_MAX_BEHIND_S" "$date_str"
            ;;
        *)
            echo -e "${YELLOW}  could not read the archive Date header -- clock NOT checked. If apt fails with 'Release file ... is not valid yet', set the clock by hand (date -s) and re-run (issue 1311).${NC}"
            ;;
    esac
    return 0
}

# --- source-guard: when sourced (the unit tests), stop here -- never run the destructive
# provisioning flow below. Same convention as scripts/setup-imag.sh / scripts/genlock-manifest.sh.
if [ "${BASH_SOURCE[0]}" != "${0}" ]; then
    return 0
fi

# Check if running as root
if [ "$EUID" -ne 0 ]; then
    fail "please run as root"
fi

# Parse arguments. --binary <url|path> may appear anywhere; DEVICE_NAME is the sole positional
# argument (#450 -- name-resolved single-arg invocation; IP/stream/genlock-fps are all DERIVED
# from it via camera-set.sh, replacing the old free-text 3-positional-arg form).
BINARY_ARG=""
PROBE_BINARY_ARG=""
CI_RUN_ID_ARG=""
# issue 808: the bkshading relay binary (a gh-less box is handed a dev1-staged one, the --probe-binary
# idiom) and the rig mode its enable-state follows. The default mode is `test`: the development
# steady state AND the passive direction of the issue-1311 rule -- a relay-roster box (the source box
# + cam2) comes up with the relay installed but DISABLED, never provoking a PTP power toggle on the
# boot stick's USB hub; `rig-mode.sh event` enables+starts it for a broadcast.
RELAY_BINARY_ARG="${BKSHADING_RELAY_BINARY_URL:-}"
RIG_MODE_ARG="${CAMERA_BOX_RIG_MODE:-test}"
ASSUME_YES=0
POSITIONAL=()
while [ $# -gt 0 ]; do
    case "$1" in
        --yes|-y)
            # issue 1311: non-interactive -- skip the confirmation prompt (the create-usb-linux.sh
            # contract), for the remote/unattended provisioning run that had to pipe a `y` in.
            ASSUME_YES=1
            shift
            ;;
        --binary)
            BINARY_ARG="${2:?--binary needs a URL or local path}"
            shift 2
            ;;
        --probe-binary)
            # #1066 D5: symmetric with --binary, for STEP 3b's cam2 painter frame-probe. The cam
            # boxes are a gh-less appliance, so the dev1-side caller stages probe-tools-linux-amd64's
            # frame-probe and hands it in here -- the SAME way --binary hands in camera-box. The env
            # override FRAME_PROBE_BINARY_URL is kept (byte-compatible) as a fallback.
            PROBE_BINARY_ARG="${2:?--probe-binary needs a URL or local path}"
            shift 2
            ;;
        --relay-binary)
            # issue 808: the bkshading-relay of the pinned shading release, staged as a local path or a
            # URL for a box without network to GitHub; its sha256 must equal the pin (issue 1487).
            RELAY_BINARY_ARG="${2:?--relay-binary needs a URL or local path}"
            shift 2
            ;;
        --mediabox-status-binary)
            # issue 1602: the machine service's binary (the CI artifact mediabox-status-linux-amd64), staged
            # from dev1 for a gh-less box, the --probe-binary idiom.
            MEDIABOX_STATUS_BINARY="${2:?--mediabox-status-binary needs a local path}"
            shift 2
            ;;
        --rig-mode)
            # issue 808: test|event -- the relay's enable-state follows it (TEST: the relay roster is disabled).
            RIG_MODE_ARG="${2:?--rig-mode needs test or event}"
            shift 2
            ;;
        --run)
            # #1066: pin the CI artifact to an EXPLICIT ci.yml run id (mirrors deploy-fleet.sh's
            # --run), bypassing the default ci_run_latest_success lookup (#1394) -- for a
            # deliberate bisect/rollback or to match the fleet to one exact run.
            CI_RUN_ID_ARG="${2:?--run needs a ci.yml run id}"
            shift 2
            ;;
        *)
            POSITIONAL+=("$1")
            shift
            ;;
    esac
done
set -- "${POSITIONAL[@]}"

DEVICE_NAME_ARG="${1:-}"

if [ -z "$DEVICE_NAME_ARG" ]; then
    echo -e "${RED}Usage: $0 [--binary <url|path>] DEVICE_NAME${NC}"
    echo "       (also: --probe-binary <url|path> for cam2's frame-probe #1066 D5, --run <ci.yml run id>;"
    echo "        --mediabox-status-binary <path> = the machine service of a gh-less box (issue 1602);"
    echo "        --relay-binary <url|path> = the pinned bkshading-relay for a box without network, --rig-mode test|event"
    echo "        (default test: the relay on the source box + cam2 is installed DISABLED, issue 808/1311);"
    echo "        --yes|-y = non-interactive, no confirmation prompt)"
    echo ""
    echo "DEVICE_NAME is resolved via scripts/camera-set.sh (cam1-6) -- case-insensitive."
    echo ""
    echo "Examples:"
    echo "  $0 CAM5"
    echo "  $0 --binary ./dist/vcapture CAM2"
    echo "  $0 --binary ./dist/vcapture --probe-binary ./dist/frame-probe CAM2   # cam2: stage BOTH binaries from dev1 (#1066 D5, gh-less box)"
    echo "  $0 --run <ci.yml run id> CAM1     # pin an exact CI artifact (#1066); default = latest main"
    exit 1
fi

resolve_device_name "$DEVICE_NAME_ARG"
# issue 1394: the off-box log sink = this box's OWN venue strih, from the venue fact files
# (scripts/lib/remote-logging.sh remote_log_sink_ip), resolved before anything is written.
REMOTE_LOG_SINK_IP="$(remote_log_sink_ip "$CAMERA_NAME")" \
    || fail "no venue log sink for ${CAMERA_NAME} -- a strih fact file in scripts/strih-boxes/ must list it in STRIH_CAMERAS (issue 1394)"
# issue 1569 (owner 8.12.2026): the logging files carry the venue-local name, never the fact IP above.
REMOTE_LOG_SINK_HOST="$(remote_log_sink_host "$CAMERA_NAME")" \
    || fail "no venue log sink name for ${CAMERA_NAME} (issue 1569)"
# issue 1387: the JPEG XS link target = the same venue strih's STRIH_IP + this camera's STRIH_JXS_CAMERAS
# port, or `none` (NDI only); STEP 7 writes / removes the drop-in from it.
CAMBOX_JXS_TARGET="$(cambox_jxs_target "$CAMERA_NAME")" \
    || fail "no JPEG XS target resolves for ${CAMERA_NAME} from the venue fact files (issue 1387)"
# issue 1543: the jumbo datagram permission (CAMBOX_JXS_JUMBO_SET in the same lib; 1472 = none).
CAMBOX_JXS_DATAGRAM="$(cambox_jxs_datagram "$CAMERA_NAME")" \
    || fail "CAMBOX_JXS_JUMBO_SET does not parse (issue 1543)"
# issue 1553: the camera link's resend reserve its venue strih derives (none = no target, 0 = off).
CAMBOX_JXS_RESEND_HOLD="$(cambox_jxs_resend_hold "$CAMERA_NAME")" \
    || fail "no JPEG XS resend reserve derives for ${CAMERA_NAME} from its venue strih fact file (issue 1553)"
# issue 1599 / vstack#98: the receiving strih's rig name beside the target (vcapture 1.9.8 names the link by it)
CAMBOX_JXS_TARGET_NAME="$(cambox_jxs_target_name "$CAMERA_NAME")" \
    || fail "no strih rig name resolves for ${CAMERA_NAME}'s JPEG XS link (issue 1599)"
# issue 1566: the declared intercom mode, and whether setup can apply it, also before anything is written.
CAMBOX_INTERCOM_MODE="$(cambox_intercom_mode "$CAMERA_NAME")" \
    || fail "no valid intercom mode is declared for ${CAMERA_NAME} (CAMERA_INTERCOM_MODES in scripts/camera-set.sh, issue 1566)"
cambox_intercom_setup_precheck "$CAMBOX_INTERCOM_MODE" "$HERE/.." "$CAMERA_NAME" \
    || fail "the intercom mode '${CAMBOX_INTERCOM_MODE}' of ${CAMERA_NAME} cannot be applied by setup (issue 1566)"

case "$RIG_MODE_ARG" in
    test | event) ;;
    *) fail "--rig-mode must be test or event (got '$RIG_MODE_ARG') -- the bkshading relay enable-state follows it (issue 808)" ;;
esac
# issue 1598: the box's Ubuntu release (its own os-release; create-usb-linux.sh --release built it) names
# the kernel line STEP 15 holds. Resolved before anything is written: a release the appliance table
# (scripts/lib/appliance-release.sh) does not know has no kernel line to hold.
BOX_RELEASE="$(os_release_codename "$(cat /etc/os-release 2>/dev/null || true)" || true)"
appliance_release_value "$BOX_RELEASE" kernel_flavour >/dev/null \
    || fail "this box runs Ubuntu '${BOX_RELEASE:-<unknown>}', not an appliance release ($(appliance_releases)) -- setup-device has no kernel line for it (issue 1598)"

TOTAL_STEPS=19

echo -e "${GREEN}========================================${NC}"
echo -e "${GREEN}Camera-Box Device Setup${NC}"
echo -e "${GREEN}========================================${NC}"
echo ""
echo -e "Device Name:  ${YELLOW}${DEVICE_NAME}${NC}"
echo -e "Device IP:    ${YELLOW}${DEVICE_IP}${NC}"
echo -e "VBAN Stream:  ${YELLOW}${VBAN_STREAM}${NC}"
echo -e "Release:      ${YELLOW}Ubuntu $(appliance_release_value "$BOX_RELEASE" version_id) (${BOX_RELEASE})${NC}"
echo ""

# Confirm (issue 1311: --yes|-y skips it; an EOF on stdin without --yes aborts, never hangs)
if ! confirm_setup "$ASSUME_YES"; then
    echo "Aborted."
    exit 1
fi

# issue 1242: the [egress-pacing] sub-step installs the checked-in systemd/ unit next to this
# scripts/ dir. Refuse HERE, before the rw remount and the first write, when only scripts/ was
# staged on the box -- never a half-provisioned box that dies at that sub-step.
[ -f "$CAMBOX_EGRESS_PACING_UNIT_SRC" ] \
    || fail "missing $CAMBOX_EGRESS_PACING_UNIT_SRC -- stage the repo's scripts/ AND systemd/ dirs together before running setup-device.sh (issue 1242)"

# issue 1602: the machine service's binary is fetched and checked HERE, before the rw remount and the first
# write; the [mediabox-status] sub-step installs this very file.
mediabox_status_setup_precheck "${MEDIABOX_STATUS_BINARY:-}" "$CI_RUN_ID_ARG" \
    || fail "no usable mediabox-status binary for ${CAMERA_NAME}: pass --mediabox-status-binary <path> (above, issue 1602)"

# =============================================================================
# #1289: ensure root is writable BEFORE the first filesystem write of any kind -- a no-op on a
# first-provisioning run (root already rw); remounts rw on an IN-PLACE RE-RUN against an
# already-booted ro appliance. Was previously called right before STEP 15 (#599), but STEP 1
# (hostname), STEP 2 (netplan), STEP 3 (binary), STEP 4-14 (NDI/ALSA/config/systemd/GRUB/sysctl),
# and the pre-flight curl install below ALL write under /etc or /usr before that point too -- on
# a first-provisioning run root is naturally rw so this never showed, but a re-run against an
# already-booted ro appliance died with "Read-only file system" at STEP 1's hostname write,
# before ANY of this remount logic ever ran (live, cam6 10.77.9.66, 2026-09-03). Moved here so
# the rw window covers the WHOLE run; restore_root_mode() still runs after STEP 18 unchanged.
# =============================================================================
ensure_root_writable

# =============================================================================
# Pre-flight: early clock sanity BEFORE the first apt/curl (issue 1311) -- a box booted after a
# CMOS reset can be months behind, which breaks apt ("not valid yet") and every TLS download.
# Forward-only, from the Ubuntu archive's HTTP Date header; see clock_sanity_fix_from_archive.
# =============================================================================
echo -e "${GREEN}[pre-flight] Clock sanity...${NC}"
clock_sanity_fix_from_archive

# =============================================================================
# Pre-flight: ensure curl + CA certificates BEFORE first use
# =============================================================================
# STEP 3 (binary) and STEP 17 (dantesync) download via curl, but the minimal
# create-usb base image ships WITHOUT curl — and STEP 16 (which installs packages)
# runs AFTER STEP 3. On cam5 this made the binary download silently fail. Install
# curl up-front, fail loud if it can't be obtained, and stay idempotent (skip when
# already present).
echo ""
echo -e "${GREEN}[pre-flight] Ensuring curl + CA certificates...${NC}"
if command -v curl >/dev/null 2>&1; then
    echo "  curl already present"
else
    echo "  curl missing — installing (base image ships without it)"
    apt-get update -qq
    apt-get install -y -qq curl ca-certificates
    command -v curl >/dev/null 2>&1 || {
        echo -e "  ${RED}Error: curl still missing after install — cannot download binary/dantesync${NC}"
        exit 1
    }
    echo "  curl installed"
fi

# =============================================================================
# STEP 1: Set hostname
# =============================================================================
echo ""
echo -e "${GREEN}[1/${TOTAL_STEPS}] Setting hostname...${NC}"
echo "$DEVICE_NAME" > /etc/hostname
hostnamectl set-hostname "$DEVICE_NAME"
sed -i "s/127.0.1.1.*/127.0.1.1\t$DEVICE_NAME/" /etc/hosts
echo "  Hostname set to: $DEVICE_NAME"
# issue 1415: the rig time zone (Europe/Bratislava) -- the /etc/localtime symlink + /etc/timezone written
# directly by the shared lib. Never timedatectl: on a read-only-root appliance systemd-timedated keeps its
# own mount namespace, set-timezone fails "Read-only file system" even inside this rw window, and its
# read-back then reports a zone /etc/localtime does not have (live 12.10.2026). verify-device.sh (as)
# grades the link.
if [ ! -f "$(rig_timezone_zoneinfo)" ]; then
    echo "  $(rig_timezone_zoneinfo) missing -- installing tzdata"
    apt-get update -qq
    DEBIAN_FRONTEND=noninteractive apt-get install -y -qq tzdata
fi
rig_timezone_apply || fail "issue 1415: could not set the rig time zone ${RIG_TIMEZONE} (/etc/localtime) -- see the line above"

# =============================================================================
# STEP 2: Configure static IP
# =============================================================================
echo ""
echo -e "${GREEN}[2/${TOTAL_STEPS}] Configuring static IP...${NC}"
# #1155: pin the LAN stanza to the PCI NIC by NAME (enp*), never the driver wildcard. A
# driver-wildcard match also claims a USB CDC-NCM camera link (bkshading, issue 808) and hands
# it this box's static IP + a duplicate default route -- which lands the dantesync PTP multicast
# join on the camera link and makes the box PTP-deaf (cam1 live incident 2026-08-20).
cat > /etc/netplan/01-netcfg.yaml << EOF
network:
  version: 2
  renderer: networkd
  ethernets:
    all-ethernet:
      match:
        name: "enp*"
      addresses:
        - ${DEVICE_IP}/23
      routes:
        - to: default
          via: 10.77.8.1
      nameservers:
        addresses:
          - 10.77.8.1
EOF
chmod 600 /etc/netplan/01-netcfg.yaml
rm -f /etc/netplan/50-cloud-init.yaml
echo "  Static IP configured: $DEVICE_IP"

# =============================================================================
# STEP 3: Install camera-box binary
# =============================================================================
echo ""
echo -e "${GREEN}[3/${TOTAL_STEPS}] Installing camera-box binary...${NC}"
# The binary is ALWAYS a CI artifact, never a GitHub release (issue 1476 publishes one per merge,
# but releases/latest is not the fleet's pin) -- installing from
# releases/latest silently version-drifted a fresh box from the fleet (cam6, #457). #1066: the
# fleet's production truth is MAIN's pinned release (early-gate PIN doctrine, issue 1136), so the
# DEFAULT source is the latest successful ci.yml run on `main` -- the SAME source deploy-fleet.sh
# uses -- NOT the dev tip (cam1 came up on dev.626 vs main's dev.624 and tripped the [0/8] PIN-DRIFT
# gate, 2026-09-13). Resolution order:
#   1. --binary <local path>                  - use the file directly (already fetched elsewhere)
#   2. --binary <url> / CAMERA_BOX_BINARY_URL  - curl this exact URL (a raw camera-box binary)
#   3. --run <id>                              - gh run download that EXACT ci.yml run's artifact
#   4. default                                 - gh run download the latest successful ci.yml
#      artifact on $CI_BRANCH (=main), mirroring scripts/deploy-fleet.sh's own mechanism, so a
#      fresh box matches the fleet's pin with no manual copy. #1394: the run comes from the ONE
#      shared resolver (scripts/lib/ci-run-resolve.sh) -- the branch head's own run, or a loud
#      fallback / refusal -- never an inline listing query, which GitHub sometimes serves STALE.
# issue 1599: a box provisioned before vstack v1.9.7 runs camera-box.service; it moves to vcapture.service
# (unit, drop-ins, binary) before the binary and the unit below are written, never two capture units.
( eval "$(vcapture_unit_migrate_cmds)" ) || fail "could not move camera-box.service to vcapture.service (issue 1599)"
BINARY_SRC="${BINARY_ARG:-${CAMERA_BOX_BINARY_URL:-}}"
if [ -n "$BINARY_SRC" ] && [ -f "$BINARY_SRC" ]; then
    echo "  Using local binary: $BINARY_SRC"
    install_executable_if_changed "$BINARY_SRC" /usr/local/bin/vcapture
    echo "  Binary installed: $(/usr/local/bin/vcapture --version 2>/dev/null || echo 'unknown version')"
elif [ -n "$BINARY_SRC" ]; then
    echo "  Downloading binary from: $BINARY_SRC"
    # #1289: download to a temp file, never `curl -o` straight onto the live path -- that
    # truncates the destination inode IN PLACE, which the kernel refuses (ETXTBSY) when
    # vcapture.service is currently running the old binary on a re-run. `install -m 0755` (like
    # the local-path branch above) replaces the path via a NEW inode instead, which is safe over
    # a running executable.
    _camera_box_dl_tmp="$(mktemp)"
    curl -fsSL "$BINARY_SRC" -o "$_camera_box_dl_tmp" \
        || {
            rm -f "$_camera_box_dl_tmp"
            fail "could not download binary from $BINARY_SRC"
        }
    [ -s "$_camera_box_dl_tmp" ] || {
        rm -f "$_camera_box_dl_tmp"
        fail "downloaded binary from $BINARY_SRC is empty"
    }
    install_executable_if_changed "$_camera_box_dl_tmp" /usr/local/bin/vcapture || {
        rm -f "$_camera_box_dl_tmp"
        fail "could not install downloaded binary from $BINARY_SRC to /usr/local/bin/vcapture"
    }
    rm -f "$_camera_box_dl_tmp"
    echo "  Binary installed: $(/usr/local/bin/vcapture --version 2>/dev/null || echo 'unknown version')"
elif command -v gh >/dev/null 2>&1 && [ -n "${GH_TOKEN:-}" ]; then
    if [ -n "$CI_RUN_ID_ARG" ]; then
        echo "  Fetching CI artifact from the explicit --run $CI_RUN_ID_ARG..."
        RUN_ID="$CI_RUN_ID_ARG"
    else
        echo "  Fetching latest CI artifact (branch: $CI_BRANCH = the fleet's production pin)..."
        RUN_ID="$(ci_run_latest_success "$GITHUB_REPO" "$CI_BRANCH" ci.yml camera-box-linux-amd64)" || RUN_ID=""
        [ -n "$RUN_ID" ] || fail "no successful CI run found on branch '$CI_BRANCH' (the ci-run-resolve line above names why) -- install manually, or re-run with --binary <url|path> / --run <id> / CAMERA_BOX_BINARY_URL"
    fi
    DIST_DIR="$(mktemp -d)"
    if gh run download "$RUN_ID" --repo "$GITHUB_REPO" -n camera-box-linux-amd64 --dir "$DIST_DIR" 2>/dev/null \
        && [ -f "$DIST_DIR/vcapture" ]; then
        install_executable_if_changed "$DIST_DIR/vcapture" /usr/local/bin/vcapture
        echo "  Binary installed from CI run $RUN_ID: $(/usr/local/bin/vcapture --version 2>/dev/null || echo 'unknown version')"
    else
        rm -rf "$DIST_DIR"
        fail "gh run download failed for run $RUN_ID -- install manually, or re-run with --binary <url|path> / CAMERA_BOX_BINARY_URL"
    fi
    rm -rf "$DIST_DIR"
else
    fail "gh CLI unavailable or GH_TOKEN unset -- cannot auto-fetch the fleet dev-build. Install manually, or re-run with --binary <url|path> / CAMERA_BOX_BINARY_URL"
fi

# =============================================================================
# STEP 3b: cam2 ONLY -- install the permanent devel-mode dual-QR painter (#863)
# =============================================================================
# #863: "V devel režime má na cam2 monitore trvale bežať QR" -- cam2_painter_service_stop_cmds/
# start_cmds in scripts/rig-mode.sh (#440) and recording-e2e.sh's cleanup() `systemctl start
# cam2-painter` have ALWAYS assumed this unit exists; it was simply never installed anywhere --
# this STEP is the missing provisioning path (#863's root cause). Enable-only, like camera-box's
# own STEP 7 below: this script never starts services live, everything here takes effect on the
# next reboot.
if cam2_is_painter_box "$DEVICE_NAME"; then
    echo ""
    echo -e "${GREEN}[3b] Installing cam2 permanent dual-QR devel-mode painter (#863)...${NC}"
    # Same resolution shape as STEP 3's camera-box binary fetch (local path / URL override /
    # default CI artifact download), scoped to the probe-tools-linux-amd64 artifact's frame-probe
    # binary. #1066 D5: --probe-binary <path|url> (symmetric with --binary) is the FIRST source, so
    # a gh-less box is handed a dev1-staged frame-probe the SAME way STEP 3 is handed camera-box;
    # FRAME_PROBE_BINARY_URL stays as a byte-compatible env fallback.
    FRAME_PROBE_SRC="${PROBE_BINARY_ARG:-${FRAME_PROBE_BINARY_URL:-}}"
    if [ -n "$FRAME_PROBE_SRC" ] && [ -f "$FRAME_PROBE_SRC" ]; then
        echo "  Using local frame-probe: $FRAME_PROBE_SRC"
        install -m 0755 "$FRAME_PROBE_SRC" /usr/local/bin/frame-probe
    elif [ -n "$FRAME_PROBE_SRC" ]; then
        echo "  Downloading frame-probe from: $FRAME_PROBE_SRC"
        # #1289: same fix as STEP 3's camera-box URL branch above -- download to a temp file and
        # `install -m 0755` it into place, never `curl -o` straight onto the live path (unsafe
        # over a running frame-probe/cam2-painter.service process on a re-run).
        _frame_probe_dl_tmp="$(mktemp)"
        curl -fsSL "$FRAME_PROBE_SRC" -o "$_frame_probe_dl_tmp" \
            || {
                rm -f "$_frame_probe_dl_tmp"
                fail "could not download frame-probe from $FRAME_PROBE_SRC"
            }
        [ -s "$_frame_probe_dl_tmp" ] || {
            rm -f "$_frame_probe_dl_tmp"
            fail "downloaded frame-probe from $FRAME_PROBE_SRC is empty"
        }
        install -m 0755 "$_frame_probe_dl_tmp" /usr/local/bin/frame-probe || {
            rm -f "$_frame_probe_dl_tmp"
            fail "could not install downloaded frame-probe from $FRAME_PROBE_SRC to /usr/local/bin/frame-probe"
        }
        rm -f "$_frame_probe_dl_tmp"
    elif command -v gh >/dev/null 2>&1 && [ -n "${GH_TOKEN:-}" ]; then
        if [ -n "$CI_RUN_ID_ARG" ]; then
          echo "  Fetching probe-tools-linux-amd64 from the explicit --run $CI_RUN_ID_ARG..."
          PROBE_RUN_ID="$CI_RUN_ID_ARG"
        else
        echo "  Fetching probe-tools-linux-amd64 CI artifact (branch: $CI_BRANCH)..."
        PROBE_RUN_ID="$(ci_run_latest_success "$GITHUB_REPO" "$CI_BRANCH" ci.yml probe-tools-linux-amd64)" || PROBE_RUN_ID=""
        [ -n "$PROBE_RUN_ID" ] || fail "no successful CI run found on branch '$CI_BRANCH' (the ci-run-resolve line above names why) -- cannot fetch frame-probe (#863). STAGE IT FROM dev1: gh run download <ci.yml run> -n probe-tools-linux-amd64 --dir /tmp && scp /tmp/frame-probe root@<box>:/tmp/ , then re-run: setup-device.sh --probe-binary /tmp/frame-probe <BOX> (FRAME_PROBE_BINARY_URL=<url|path> also works)."
        fi
        PROBE_DIST_DIR="$(mktemp -d)"
        if gh run download "$PROBE_RUN_ID" --repo "$GITHUB_REPO" -n probe-tools-linux-amd64 --dir "$PROBE_DIST_DIR" 2>/dev/null \
            && [ -f "$PROBE_DIST_DIR/frame-probe" ]; then
            install -m 0755 "$PROBE_DIST_DIR/frame-probe" /usr/local/bin/frame-probe
            echo "  frame-probe installed from CI run $PROBE_RUN_ID"
        else
            rm -rf "$PROBE_DIST_DIR"
            fail "gh run download failed for run $PROBE_RUN_ID -- could not fetch frame-probe (probe-tools-linux-amd64 artifact, #863). Stage it from dev1 and re-run: setup-device.sh --probe-binary /tmp/frame-probe <BOX> (or FRAME_PROBE_BINARY_URL=<url|path>)."
        fi
        rm -rf "$PROBE_DIST_DIR"
    else
        fail "gh CLI unavailable or GH_TOKEN unset -- cannot auto-fetch frame-probe (probe-tools-linux-amd64 CI artifact, #863). The cam box has no gh: STAGE IT FROM dev1 -- gh run download <ci.yml run> -n probe-tools-linux-amd64 --dir /tmp && scp /tmp/frame-probe root@<box>:/tmp/ , then re-run: setup-device.sh --probe-binary /tmp/frame-probe <BOX> (FRAME_PROBE_BINARY_URL=<url|path> also works)."
    fi

    # #863: cam2's OWN camera-box must never contest /dev/fb0 -- see the cam2_painter_no_display_
    # dropin_content() header comment above for the full story.
    mkdir -p /etc/systemd/system/vcapture.service.d
    cam2_painter_no_display_dropin_content > /etc/systemd/system/vcapture.service.d/cam2-no-display.conf
    cam2_painter_service_unit_content > /etc/systemd/system/cam2-painter.service
    systemctl daemon-reload
    systemctl enable cam2-painter.service
    echo "  cam2-painter.service installed + enabled (permanent dual-QR, qr-size 700, 60fps -- takes effect after reboot, #863)"
    echo "  vcapture.service.d/cam2-no-display.conf installed -- camera-box will never grab /dev/fb0 on cam2 (after reboot)"
fi

# =============================================================================
# STEP 4: Install NDI library
# =============================================================================
echo ""
echo -e "${GREEN}[4/${TOTAL_STEPS}] Setting up NDI library...${NC}"
mkdir -p /usr/lib/ndi
cleanup_bak_cruft /usr/lib/ndi 'libndi.so.6*.bak'   # #453: drop any stale manual-upgrade backup
# Add NDI library path to ldconfig
echo '/usr/lib/ndi' > /etc/ld.so.conf.d/ndi.conf
if [ -f /usr/lib/ndi/libndi.so.6 ]; then
    ldconfig
    echo "  NDI library: present and configured"
else
    # NDI is a licensed runtime -- CI never builds it, so fetch it from a known-good fleet peer
    # instead of requiring a manual per-box scp copy (#457). Mirrors the already-proven
    # setup-imag.sh step-10 dance: scp the versioned .so, then symlink libndi.so.6/libndi.so onto it.
    #
    # #1066: the single hard-coded peer ($NDI_PEER = cam1) WAS the box being re-provisioned when
    # cam1 itself was rebuilt (2026-09-13) -- the old `elif [ "$DEVICE_IP" = "$NDI_PEER" ]` branch
    # printed "nothing to fetch" and continued, so STEP 19 correctly refused Setup Complete but the
    # runbook had no way forward. Derive the ORDERED peer list from camera-set.sh
    # (ndi_bootstrap_peer_list: NDI_PEER first, then every CAMERA_SET member, MINUS this box's own
    # IP) and try each reachable one in order; fall back to the version-guarded pinned download;
    # fail loud naming every peer tried.
    echo "  NDI library not found locally -- bootstrapping from a fleet peer..."
    command -v sshpass >/dev/null 2>&1 || apt-get install -y -qq sshpass >/dev/null 2>&1 || true
    _ndi_configured=false
    _ndi_tried=""
    for NDI_PEER_CANDIDATE in $(ndi_bootstrap_peer_list "$DEVICE_IP"); do
        _ndi_tried="$_ndi_tried $NDI_PEER_CANDIDATE"
        echo "  Trying NDI peer $NDI_PEER_CANDIDATE..."
        if command -v sshpass >/dev/null 2>&1 \
            && sshpass -p "$NDI_PEER_PW" scp -o StrictHostKeyChecking=no -o ConnectTimeout=10 \
                "root@${NDI_PEER_CANDIDATE}:/usr/lib/ndi/libndi.so.*.*.*" /usr/lib/ndi/ 2>/dev/null; then
            REAL="$(cd /usr/lib/ndi && ls libndi.so.*.*.* 2>/dev/null | head -1 || true)"
            if [ -n "$REAL" ]; then
                ln -sf "$REAL" /usr/lib/ndi/libndi.so.6
                ln -sf libndi.so.6 /usr/lib/ndi/libndi.so
                ldconfig
                echo "  NDI library fetched from $NDI_PEER_CANDIDATE and configured ($REAL)"
                _ndi_configured=true
                break
            fi
        fi
    done
    if [ "$_ndi_configured" != true ]; then
        # No fleet peer served the runtime -> fall back to the ONE canonical NDI download
        # (vendor/distroav/CI/libndi-get.sh, download-only -- no `install` arg, so it extracts to a
        # TMPDIR we control and never touches /usr/local/lib). Install the extracted .so ONLY when
        # its version matches the fleet pin NDI_VERSION_PIN -- the download fetches the LATEST SDK
        # v6, so installing it blindly would REINTRODUCE the exact PIN-DRIFT class this batch fixes;
        # a mismatch fails loud instead (the pinned runtime genuinely lives on the fleet peers).
        NDI_LIBNDI_GET="${NDI_LIBNDI_GET:-$HERE/../vendor/distroav/CI/libndi-get.sh}"
        echo "  No fleet peer served libndi -- trying the pinned download fallback (NDI_VERSION_PIN=$NDI_VERSION_PIN)..."
        if [ -x "$NDI_LIBNDI_GET" ]; then
            _ndi_dl_work="$(mktemp -d)"
            if TMPDIR="$_ndi_dl_work" bash "$NDI_LIBNDI_GET" >/dev/null 2>&1; then
                _ndi_dl_so="$(find "$_ndi_dl_work" -type f -name 'libndi.so.*.*.*' -path '*x86_64-linux-gnu*' 2>/dev/null | head -1 || true)"
                if [ -n "$_ndi_dl_so" ]; then
                    _ndi_dl_base="$(basename "$_ndi_dl_so")"
                    if ndi_runtime_version_matches_pin "$_ndi_dl_base" "$NDI_VERSION_PIN"; then
                        install -m 0755 "$_ndi_dl_so" "/usr/lib/ndi/$_ndi_dl_base"
                        ln -sf "$_ndi_dl_base" /usr/lib/ndi/libndi.so.6
                        ln -sf libndi.so.6 /usr/lib/ndi/libndi.so
                        ldconfig
                        echo "  NDI library installed from the pinned download ($_ndi_dl_base)"
                        _ndi_configured=true
                    else
                        echo -e "  ${YELLOW}pinned-download fallback fetched '$_ndi_dl_base' != fleet pin $NDI_VERSION_PIN -- refusing to install a drifting runtime${NC}"
                    fi
                fi
            fi
            rm -rf "$_ndi_dl_work"
        fi
    fi
    [ "$_ndi_configured" = true ] \
        || fail "could not obtain the NDI runtime -- tried fleet peers [${_ndi_tried# }] and the pinned NDI_VERSION_PIN=$NDI_VERSION_PIN download; copy manually: scp root@<a live cam box>:/usr/lib/ndi/libndi.so.* /usr/lib/ndi/"
fi

# =============================================================================
# STEP 5: Configure ALSA for USB headset
# =============================================================================
echo ""
echo -e "${GREEN}[5/${TOTAL_STEPS}] Configuring ALSA audio...${NC}"

# #782: write the canonical by-NAME /etc/asound.conf -- reference the CSCTEK "HID" card by NAME
# (`sysdefault:CARD=HID`), never the enumeration-time card NUMBER. The old hw:<card-number>,0 form
# baked whatever number the USB headset happened to enumerate as at provisioning time, which
# DANGLES the moment the box re-enumerates the headset onto a different card (cam7 live proof:
# provisioned as card 2, today card 1 -> a dead default; the #728 dangling-card class). The lib's
# `interkom_asound_conf_content` is the single source of truth, byte-identical to the hand-unified
# live fleet (sha256 d5db405c...). Confirm the HID card exists by NAME first (fail loud, #450
# posture) -- the config itself needs no number. `grep -q` in an `if !` is fully handled by the if.
if ! grep -qE '\[HID[[:space:]]*\]' /proc/asound/cards 2>/dev/null; then
    fail "no ALSA card named 'HID' on /proc/asound/cards -- the CSCTEK USB Audio+HID intercom headset is not enumerated (refusing to write a dangling asound.conf, #782/#450)"
fi
interkom_asound_conf_content > /etc/asound.conf
echo "  ALSA config: /etc/asound.conf (by NAME -- sysdefault:CARD=HID, enumeration-proof, #782)"

# =============================================================================
# STEP 6: Create camera-box config
# =============================================================================
echo ""
echo -e "${GREEN}[6/${TOTAL_STEPS}] Creating camera-box config...${NC}"
mkdir -p /etc/camera-box
cat > /etc/camera-box/config.toml << EOF
# Camera-Box Configuration
# Device: ${DEVICE_NAME}
# Generated: $(date -Iseconds)

# NDI source name (appears on network)
ndi_name = "usb"

# Video capture device ("auto" for auto-detection)
device = "auto"

# VBAN Intercom Configuration
[intercom]
stream = "${VBAN_STREAM}"
target = "strih.lan"
sample_rate = 48000
channels = 1
EOF
echo "  Config: /etc/camera-box/config.toml"
# #528: the HDMI cameraman preview is UNCONDITIONAL (baked into the binary's
# DEFAULT_DISPLAY_SOURCE) -- no [display] section is written here any more.

# =============================================================================
# STEP 7: Create systemd service
# =============================================================================
echo ""
echo -e "${GREEN}[7/${TOTAL_STEPS}] Creating systemd service...${NC}"
# #528: ExecStart is the canonical PLAIN line on every box, unconditionally -- no per-cam
# --display flag is ever baked in any more (the #556/#562 per-box table this used to read from is
# gone; the preview is a fleet-wide default in the binary itself, see camera-set.sh's comment).
cat > /etc/systemd/system/vcapture.service << 'EOF'
[Unit]
Description=vcapture - USB video capture to NDI and JPEG XS (vstack)
Documentation=https://github.com/zbynekdrlik/camera-box
After=network-online.target avahi-daemon.service
Wants=network-online.target

[Service]
Type=simple
ExecStart=/usr/local/bin/vcapture
Restart=always
RestartSec=3

# Run with a mild niceness boost for low latency. NOTE (issue 899 defect 2): the
# process-wide CPUSchedulingPolicy=fifo was REMOVED here -- it forced EVERY thread to
# SCHED_FIFO prio 50 on the isolated core (measured: 27 on cam1), not the SCHED_OTHER the
# design intended. The binary now raises SCHED_FIFO PER THREAD (via CAP_SYS_NICE, STEP 9
# setcap) only on the capture+emit hot path (vstack:rig/core/src/affinity.rs set_current_thread_realtime);
# every other thread stays SCHED_OTHER. See docs/runbooks/899-realtime-isolation.md.
Nice=-10

# Environment for NDI SDK
Environment=NDI_RUNTIME_DIR_V6=/usr/lib/ndi

# Logging
StandardOutput=journal
StandardError=journal
SyslogIdentifier=vcapture

# Security hardening
NoNewPrivileges=yes
ProtectSystem=strict
ProtectHome=yes
PrivateTmp=yes
ReadOnlyPaths=/
ReadWritePaths=/dev /sys /run

# Allow access to video devices
SupplementaryGroups=video

[Install]
WantedBy=multi-user.target
EOF
# #528: canonical ExecStart, unconditional HDMI preview via the binary's own default -- nothing
# else to report here (see the "Service created and enabled" echo below, after daemon-reload).

# #289 + #11 systemd drop-ins: the realtime CPU-isolation + genlock emit-rate
# overrides live in drop-ins (not the base unit) so they can be re-applied / tuned
# without rewriting the whole unit. Today NO script created these — every box has
# been a manual SSH edit that drifted (30<->60 across boxes; a reinstall came up
# free-running/uncapped and with the grab NOT pinned to the isolated core). Writing
# them here makes a fresh box match the fleet in one run. Idempotent: re-running
# overwrites with identical content, and the daemon-reload below picks them up.
mkdir -p /etc/systemd/system/vcapture.service.d
cleanup_bak_cruft /etc/systemd/system/vcapture.service.d '*.bak' '*.bak-*'   # #453: drop stale
                                                                                # drop-in leftovers
# issue 1638 (vstack issue 101): an abort of vcapture leaves a core in /run/vcapture (LimitCORE +
# the working directory), the drop-in shared with deploy-fleet.sh.
( eval "$(vcapture_core_dropin_cmds)" ) || fail "could not write vcapture.service.d/core-dump.conf (issue 1638)"
# issue 1643 (vstack issue 126): vcapture may write its settings on the persistent partition.
( eval "$(vcapture_state_dropin_cmds)" ) || fail "could not write vcapture.service.d/state.conf (issue 1643)"
# issue 1629: vcapture goes before every login and small job on the box's CPU (shared with deploy-fleet.sh).
( eval "$(vcapture_weight_dropin_cmds)" ) || fail "could not write the cpu-weight.conf drop-ins (issue 1629)"
# #289 — pin the SCHED_FIFO grab onto the isolcpus=3 reserved core. Soft (inherited)
# CPUAffinity mask, NOT a hard cpuset: the per-thread sched_setaffinity calls in the
# binary still move painter / --display / intercom threads OFF onto the general cores
# and re-pin capture+emit to the /sys-derived isolated core (vstack:rig/core/src/affinity.rs, the
# authoritative path). This static value just matches the fleet's isolcpus=3.
cat > /etc/systemd/system/vcapture.service.d/cpu-affinity.conf << 'EOF'
[Service]
# #289: pin grab to the isolated core (isolcpus=3) so box load never starves capture/emit
CPUAffinity=3
EOF
# #11/#450 — NDI emit rate, from the per-cam CAMERA_GENLOCK_FPS table (scripts/camera-set.sh,
# #451) rather than a hardcoded literal. Every fleet camera emits 60fps today (the stream box
# decimates 60->30 downstream), so this resolves to the same value as before -- but a future
# per-camera divergence now needs only a camera-set.sh edit, not a setup-device.sh edit too.
# issue 1367: the base unit above never ran the IRQ split (only build-image's unit carried the
# ExecStartPre); this drop-in runs `camera-box --setup-irq-affinity` before every start.
cambox_hk_irq_dropin_install "" \
    || fail "could not write ${CAMBOX_HK_IRQ_DROPIN} -- the capture-IRQ split would never run (issue 1367)"
cat > /etc/systemd/system/vcapture.service.d/genlock.conf << EOF
[Service]
Environment=CAMERA_BOX_GENLOCK_FPS=${CAMERA_GENLOCK_FPS}
EOF
# issue 1387: the JPEG XS link target its venue declares (resolved above) as a PERSISTENT drop-in (the
# hand-made one lived in /run and a reboot dropped it); removed for a camera that stays NDI only.
# verify-device.sh (ay) grades it; a live box gets it from scripts/lib/cambox-jxs-target.sh --apply-program.
cambox_jxs_dropin_install "" "$CAMBOX_JXS_TARGET" "$CAMBOX_JXS_DATAGRAM" "$CAMBOX_JXS_RESEND_HOLD" "$CAMBOX_JXS_TARGET_NAME" \
    || fail "could not write the JPEG XS drop-in ${CAMBOX_JXS_DROPIN} (issue 1387)"
# issue 1566: the declared intercom mode -- the switch program's `provision` phase: files and
# enable/disable only, the next boot takes it. verify-device.sh (bc) grades it; a running camera is
# switched with scripts/cambox-intercom-deploy.sh (a service camera) or scripts/cambox-intercom.sh.
cambox_intercom_provision "$CAMERA_NAME" "$HERE/.." \
    || fail "could not apply the intercom mode '${CAMBOX_INTERCOM_MODE}' (issue 1566)"
# #772 -- ExecStartPre device-free bake-in: a small helper + drop-in so EVERY camera-box start
# (the on-box dead-man, cleanup(), the next-run preflight, or a manual operator restart) first
# frees /dev/video from a killed E2E run's stray capture burn, instead of crash-looping on
# "Device or resource busy". Single-sourced in scripts/lib/camera-box-free-device.sh, verified by
# verify-device.sh's (y) check. Enable-only convention: files written now, take effect next start.
camera_box_free_capture_device_script_content > /usr/local/bin/camera-box-free-capture-device.sh
chmod +x /usr/local/bin/camera-box-free-capture-device.sh
camera_box_free_capture_device_dropin_content > /etc/systemd/system/vcapture.service.d/free-capture-device.conf
echo "  vcapture.service.d/free-capture-device.conf installed -- frees /dev/video on every start (#772)"
# issue 1342 -- the camera box publishes ONE NDI output, `CAMn (usb)`. The retired secondary
# 30fps blend stream had no consumer (the main's read-only OBS-WS read on 24.9.2026 found 0 of the
# strih-snv + stream NDI inputs bound to a (30p) source, and no mapping/pin/scene table in this repo
# names one); its code is gone and a re-provision DELETES the drop-in that used to enable it, so a
# live box that still carries it converges (the env var is ignored by the new binary either way).
rm -f /etc/systemd/system/vcapture.service.d/publish-30p.conf
# issue 1389 (ROZHODNUTÉ 5879261962) -- a cambox carries NO receiver-side networks.ips at all: the
# camera-box service receives only `STRIH-SNV (interkom)` for the cameraman HDMI preview, which mDNS finds
# in milliseconds, and ANY listed host would give it a TCP discovery connection whose teardown (at every
# strih / stream / resolume restart) can abort camera-box inside libndi 6.3.2. Issue 1342 wrote
# /etc/ndi/ndi-config.v1.json + a vcapture.service.d NDI_CONFIG_DIR drop-in here; this step now takes
# them OFF through the shared plan/apply pair in scripts/lib/ndi-discovery.sh (the same pair the live-box
# `--cambox-apply` program embeds): networks.ips / networks.discovery stripped, any other key kept with
# its drop-in, the config AND the drop-in removed when nothing else is left (this step's daemon-reload
# below unloads it). A drop-in pointing NDI_CONFIG_DIR elsewhere is not this repo's: fail loud.
# verify-device (an) FAILs a cambox that still lists any IP.
NDI_PLAN="$(ndi_discovery_cambox_plan "$NDI_DISCOVERY_SYSTEM_DIR" "$NDI_DISCOVERY_CAMBOX_DROPIN")"
case "$NDI_PLAN" in
    none)
        echo "  NDI receiver config: no networks.ips on this cambox -- mDNS only, nothing to change (issue 1389)"
        ;;
    refuse*)
        fail "NDI receiver config: ${NDI_PLAN#refuse } (issue 1389)"
        ;;
    *)
        ndi_discovery_cambox_apply_plan "$NDI_DISCOVERY_SYSTEM_DIR" "$NDI_DISCOVERY_CAMBOX_DROPIN" "$NDI_PLAN" \
            || fail "NDI receiver config cleanup (${NDI_PLAN}) failed (issue 1389)"
        echo "  NDI receiver config: ${NDI_PLAN} -- this cambox carries no networks.ips now, mDNS only (issue 1389)"
        ;;
esac

systemctl daemon-reload
systemctl enable vcapture
echo "  Service created and enabled"
echo "  Drop-ins: cpu-affinity.conf (CPUAffinity=3, isolcpus core) + genlock.conf (CAMERA_BOX_GENLOCK_FPS=${CAMERA_GENLOCK_FPS})"

# =============================================================================
# STEP 8: Configure auto-login on tty1
# =============================================================================
echo ""
echo -e "${GREEN}[8/${TOTAL_STEPS}] Configuring auto-login...${NC}"
mkdir -p /etc/systemd/system/getty@tty1.service.d
cat > /etc/systemd/system/getty@tty1.service.d/autologin.conf << 'EOF'
[Service]
ExecStart=
ExecStart=-/sbin/agetty --autologin root --noclear %I $TERM
EOF
systemctl daemon-reload
echo "  Auto-login: root on tty1"

# =============================================================================
# STEP 9: Set binary capabilities
# =============================================================================
echo ""
echo -e "${GREEN}[9/${TOTAL_STEPS}] Setting binary capabilities...${NC}"
if [ -f /usr/local/bin/vcapture ]; then
    setcap 'cap_sys_nice,cap_ipc_lock+ep' /usr/local/bin/vcapture
    echo "  Capabilities set (real-time priority, memory lock)"
else
    echo -e "  ${YELLOW}Skipped - binary not installed${NC}"
fi

# =============================================================================
# STEP 10: GRUB — fast boot + #295 brick-proofing (pin a known-good kernel)
# =============================================================================
echo ""
echo -e "${GREEN}[10/${TOTAL_STEPS}] Configuring GRUB (fast + safe boot)...${NC}"
# #1394: no GRUB menu and no countdown -- timeout 0, style hidden, recordfail timeout 0, from the ONE
# declaration (scripts/lib/grub-fast-boot.sh, the same lib create-usb-linux.sh bakes into the image).
grub_fast_boot_apply /etc/default/grub
# #295: pin the default to the explicitly-saved known-good kernel, never "newest".
if grep -q '^GRUB_DEFAULT=' /etc/default/grub; then
    sed -i 's/^GRUB_DEFAULT=.*/GRUB_DEFAULT=saved/' /etc/default/grub
else
    echo 'GRUB_DEFAULT=saved' >> /etc/default/grub
fi
# #289/#303: reserve core 3 for the SCHED_FIFO capture/emit path (isolcpus=3) and quiet it
# the rest of the way — nohz_full=3 stops the periodic scheduler tick on it, rcu_nocbs=3
# offloads RCU callbacks off it, and irqaffinity=0-2 defaults ALL boot IRQs onto the general
# cores (the only lever that moves managed MSI xhci IRQs, which reject runtime
# /proc/irq/<n>/smp_affinity writes — #289's ExecStartPre logs those as non-fatal and they
# stay put without this). Each flag is appended to GRUB_CMDLINE_LINUX IDEMPOTENTLY (never
# duplicated), one shared loop for all four so there is exactly one append code path. This
# edit lives INSIDE this #295 initrd-guaranteed grub step (the update-grub + abort-if-no-initrd
# guard below) so the cmdline change can never strand a box on an initrd-less kernel the way
# an ad-hoc grub edit did.
# Issue 1387 (1.11.2026): video=1920x1080@60 caps the cameraman HDMI preview. A monitor whose EDID prefers
# 4K60 (cam5's "Field Monitor", 594 MHz) read "no signal" because i915's fbdev took that mode; camera-box
# renders min(source, framebuffer) and never upscales, so nothing above 1080p is useful. A global video=
# applies to every connector. verify-device (az) grades the cmdline token and the fb0 size.
for flag_tag in "isolcpus=3:#289" "nohz_full=3:#303" "rcu_nocbs=3:#303" "irqaffinity=0-2:#303" "video=1920x1080@60:#1387"; do
    flag="${flag_tag%%:*}"
    tag="${flag_tag##*:}"
    if ! grep -qE "^GRUB_CMDLINE_LINUX=.*${flag}([\" ]|\$)" /etc/default/grub; then
        if grep -q '^GRUB_CMDLINE_LINUX=' /etc/default/grub; then
            # Append inside the existing double-quoted value.
            sed -i "s/^\(GRUB_CMDLINE_LINUX=\"[^\"]*\)\"/\1 ${flag}\"/" /etc/default/grub
            # Normalise a leading space when GRUB_CMDLINE_LINUX was previously empty ("" -> " isolcpus=3").
            sed -i 's/^GRUB_CMDLINE_LINUX="  */GRUB_CMDLINE_LINUX="/' /etc/default/grub
        else
            echo "GRUB_CMDLINE_LINUX=\"${flag}\"" >> /etc/default/grub
        fi
        echo "  Kernel cmdline: ${flag} added to GRUB_CMDLINE_LINUX [${tag}]"
    else
        echo "  Kernel cmdline: ${flag} already present [${tag}]"
    fi
done
# #295: GUARANTEE every installed kernel has an initrd BEFORE regenerating grub. A kernel without an
# initrd that becomes the grub default cannot mount root — that bricked CAM3 + CAM4.
for vmlinuz in /boot/vmlinuz-*; do
    [ -e "$vmlinuz" ] || continue
    kver="${vmlinuz#/boot/vmlinuz-}"
    if [ ! -e "/boot/initrd.img-${kver}" ]; then
        echo -e "  ${YELLOW}#295: kernel ${kver} has no initrd — generating before grub${NC}"
        update-initramfs -c -k "${kver}"
    fi
done
update-grub
# #295: refuse to leave a default boot entry without a kernel image AND an initrd, then pin the
# saved default to the running (known-good) kernel.
GRUB_CFG="/boot/grub/grub.cfg"
if [ -f "$GRUB_CFG" ]; then
    DEFAULT_ENTRY="$(awk '/^[[:space:]]*menuentry /{c++} c==1{print} c==2{exit}' "$GRUB_CFG")"
    if ! echo "$DEFAULT_ENTRY" | grep -qE '(vmlinuz|[[:space:]]linux )' \
        || ! echo "$DEFAULT_ENTRY" | grep -q 'initrd'; then
        echo -e "${RED}#295: grub default entry lacks a kernel image or initrd — aborting to avoid a brick${NC}"
        exit 1
    fi
    # The default entry (index 0) is now proven to carry both a kernel image and an initrd. Pin it
    # explicitly as the saved default so it boots deterministically. The kernel is held (apt-mark
    # hold), so index 0 is the single known-good kernel on a freshly-provisioned appliance.
    grub-set-default 0
fi
echo "  GRUB: timeout 0s, default pinned to known-good kernel with initrd [#295]"

# =============================================================================
# STEP 11: Don't block boot on the network
# #547: MASK systemd-networkd-wait-online. Unmasked it timed out at 120s and delayed
# network-online.target -> camera-box started ~123s late (observed on cam3). The box has a static
# IP (STEP 2), and camera-box (After=network-online.target + its own retry) never needs to wait for
# the link to be "online", so masking is safe and cuts boot-to-stream to a few seconds.
# =============================================================================
echo ""
echo -e "${GREEN}[11/${TOTAL_STEPS}] Removing the network-wait boot stall...${NC}"
systemctl mask systemd-networkd-wait-online.service 2>/dev/null || true
# Keep a short-timeout override too (belt-and-braces): harmless while masked, and if the unit is
# ever unmasked it still caps the wait at 5s instead of the 120s default.
mkdir -p /etc/systemd/system/systemd-networkd-wait-online.service.d
cat > /etc/systemd/system/systemd-networkd-wait-online.service.d/override.conf << EOF
[Service]
ExecStart=
ExecStart=/usr/lib/systemd/systemd-networkd-wait-online --timeout=5
EOF
echo "  Network wait: masked (no 120s boot stall) + 5s override fallback"

# =============================================================================
# STEP 12: Disable power button shutdown
# =============================================================================
echo ""
echo -e "${GREEN}[12/${TOTAL_STEPS}] Disabling power button shutdown...${NC}"
mkdir -p /etc/systemd/logind.conf.d
cat > /etc/systemd/logind.conf.d/disable-power-button.conf << EOF
[Login]
HandlePowerKey=ignore
HandleSuspendKey=ignore
HandleHibernateKey=ignore
HandleLidSwitch=ignore
EOF
echo "  Power button: ignored (used for mute toggle)"

# =============================================================================
# STEP 13: Disable all power saving / sleep
# =============================================================================
echo ""
echo -e "${GREEN}[13/${TOTAL_STEPS}] Disabling power saving...${NC}"
systemctl mask sleep.target suspend.target hibernate.target hybrid-sleep.target 2>/dev/null || true
# Disable CPU frequency scaling (use performance governor)
for cpu in /sys/devices/system/cpu/cpu*/cpufreq/scaling_governor; do
    echo "performance" > "$cpu" 2>/dev/null || true
done
# Make it persistent
cat > /etc/systemd/system/cpu-performance.service << 'EOF'
[Unit]
Description=Set CPU to performance mode
After=multi-user.target

[Service]
Type=oneshot
ExecStart=/bin/bash -c 'for cpu in /sys/devices/system/cpu/cpu*/cpufreq/scaling_governor; do echo performance > $cpu; done'
RemainAfterExit=yes

[Install]
WantedBy=multi-user.target
EOF
systemctl daemon-reload
systemctl enable cpu-performance.service 2>/dev/null || true
echo "  Sleep/suspend: disabled"
echo "  CPU governor: performance"

# =============================================================================
# STEP 14: Optimize network for performance
# =============================================================================
echo ""
echo -e "${GREEN}[14/${TOTAL_STEPS}] Optimizing network performance...${NC}"
cat > /etc/sysctl.d/99-network-performance.conf << 'EOF'
# Network performance optimizations for low-latency streaming

# Increase network buffer sizes
net.core.rmem_max = 134217728
net.core.wmem_max = 134217728
net.core.rmem_default = 1048576
net.core.wmem_default = 1048576
net.core.netdev_max_backlog = 5000

# TCP optimizations
net.ipv4.tcp_rmem = 4096 1048576 134217728
net.ipv4.tcp_wmem = 4096 1048576 134217728
net.ipv4.tcp_congestion_control = bbr
net.ipv4.tcp_fastopen = 3

# Reduce latency
net.ipv4.tcp_low_latency = 1
net.ipv4.tcp_nodelay = 1

# Disable IPv6 if not needed
net.ipv6.conf.all.disable_ipv6 = 1
net.ipv6.conf.default.disable_ipv6 = 1
EOF
sysctl -p /etc/sysctl.d/99-network-performance.conf 2>/dev/null || true

# dstack's NIC standard on EVERY wired NIC (issue 1577, dstack#465): camera-box holds no NIC value and no
# setter. dstack's pinned standard, checker and setter, the cambox launcher (every onboard port passed as
# --no-dante: a cambox carries no Dante leg, so an autonegotiated pause is kept there, dstack 7.12.2026 --
# the issue-1234 QNAP aggregator behind cam5/6/7 keeps its backpressure; a FORCED pause is still turned
# off), the udev add rule (every boot's coldplug and every USB re-attach, before the link is up), the
# networkd-dispatcher hook for routable events, and an immediate apply. verify-device (bd) grades it with
# dstack's own checker, the same --no-dante list.
# ethtool (dstack's setter reads and sets every NIC through it, and STEP 16's package line comes later), the
# pinned files + launcher + udev rule, and the routable hook: ONE lib function, the same one the live apply
# (scripts/cambox-nic-standard-apply.sh) runs inside its rw window.
nic_standard_cambox_install "$(_nic_standard_root)" || fail "dstack's NIC standard could not be installed (above, issue 1577)"
nic_standard_apply_now || fail "dstack's NIC standard is unusable (above, issue 1577)"

echo "  Network buffers: optimized"
echo "  TCP congestion: BBR"
echo "  IPv6: disabled"
echo "  NIC: dstack's standard (EEE off; pause negotiated on the no-Dante onboard ports) installed + applied"

# =============================================================================
# STEP 15: Disable unnecessary services
# =============================================================================
echo ""
echo -e "${GREEN}[15/${TOTAL_STEPS}] Disabling unnecessary services...${NC}"
# Snap
systemctl disable --now snapd.service snapd.socket snapd.seeded.service 2>/dev/null || true
systemctl mask snapd.service 2>/dev/null || true
# Cloud-init
systemctl disable --now cloud-init.service cloud-init-local.service cloud-config.service cloud-final.service 2>/dev/null || true
touch /etc/cloud/cloud-init.disabled 2>/dev/null || true
# Auto updates — #295: an active unattended-upgrades auto-installed a kernel without an initrd that
# bricked CAM3/CAM4. PIN the kernel and disable unattended upgrades entirely; an appliance must
# never silently gain a new kernel.
systemctl disable --now unattended-upgrades.service 2>/dev/null || true
systemctl mask unattended-upgrades.service 2>/dev/null || true
# issue 1394: MASK the apt timers + services (the ONE list in scripts/lib/ro-root.sh), never only
# disable them. On the read-only root apt-daily(-upgrade).service fail every pass (exit 2,
# /var/lib/apt is read-only) and leave the box `degraded`, and a package upgrade's maintainer
# scripts re-enable a timer that is only disabled (live on every cambox, 8.10.2026). Stopped first
# (best-effort: a minimal image may lack one), then masked fail-loud. STEP 16's apt-get below is
# unaffected: apt-get never goes through these units. verify-device.sh (ar) grades the masks.
mapfile -t RO_ROOT_APT_UNITS < <(ro_root_masked_apt_units)
systemctl disable --now "${RO_ROOT_APT_UNITS[@]}" 2>/dev/null || true
systemctl mask "${RO_ROOT_APT_UNITS[@]}" \
    || fail "could not mask ${RO_ROOT_APT_UNITS[*]} -- they would fail on the read-only root and leave the box degraded (issue 1394)"
# issue 1446: hold the fleet kernel line (the set the base image holds), never the GA 6.8 metas.
# issue 1598: the line of THIS box's release (BOX_RELEASE, resolved before the first write).
# shellcheck disable=SC2046  # the meta list is a deliberate word split
apt-mark hold $(rt_kernel_line_held_metas "$BOX_RELEASE") 2>/dev/null || true
RT_UNHELD="$(rt_kernel_line_unheld_metas "$BOX_RELEASE")"
[ -z "$RT_UNHELD" ] || warn "issue 1446: kernel meta(s) installed but NOT held: ${RT_UNHELD//$'\n'/ } -- run: apt-mark hold ${RT_UNHELD//$'\n'/ }"
cat > /etc/apt/apt.conf.d/20auto-upgrades << 'EOF'
// Camera-box appliance: never auto-update (#295 — kernels are pinned with apt-mark hold).
APT::Periodic::Update-Package-Lists "0";
APT::Periodic::Unattended-Upgrade "0";
EOF
cat > /etc/apt/apt.conf.d/51camera-box-no-kernel-autoupgrade << 'EOF'
// #295: never let unattended-upgrades touch the kernel on the appliance.
Unattended-Upgrade::Package-Blacklist {
    "linux-image";
    "linux-headers";
    "linux-generic";
};
EOF
# #295: any FUTURE kernel install must always get an initrd. This /etc/kernel/postinst.d hook sorts
# before grub's own `zz-update-grub` hook, so a missing initrd is regenerated BEFORE grub is updated.
mkdir -p /etc/kernel/postinst.d
cat > /etc/kernel/postinst.d/zz-camera-box-initrd-guarantee << 'EOF'
#!/bin/sh
# #295: guarantee every installed kernel has an initrd (a kernel without one bricked CAM3/CAM4).
# #547: on the read-only-root appliance, mkinitramfs' default build dir /var/tmp is a 50M tmpfs --
# far too small for a ~400M initramfs ("No space left on device" -> no initrd -> a half-installed,
# unbootable kernel). Build in /root/.itmp (the real ~51G disk) instead. A kernel install only ever
# runs inside a `mount -o remount,rw /` window, so /root (and /boot) are writable then.
set -e
version="$1"
[ -n "$version" ] || exit 0
if [ ! -e "/boot/initrd.img-${version}" ]; then
    mkdir -p /root/.itmp
    TMPDIR=/root/.itmp update-initramfs -c -k "${version}"
fi
EOF
chmod +x /etc/kernel/postinst.d/zz-camera-box-initrd-guarantee
echo "  #295: kernel pinned (apt-mark hold), unattended-upgrades disabled, initrd hook installed"
# fwupd — #547: PURGE it. On the read-only-root appliance fwupd holds an open write handle on
# /var/lib/fwupd/pending.db, which makes `mount -o remount,ro /` fail with EBUSY (blocked the ro
# conversion on cam1/cam4). The appliance never firmware-updates itself, so remove it outright.
systemctl disable --now fwupd.service fwupd-refresh.timer 2>/dev/null || true
apt-get purge -y fwupd fwupd-signed 2>/dev/null \
    || dpkg --purge --force-depends fwupd fwupd-signed 2>/dev/null \
    || systemctl mask fwupd.service 2>/dev/null || true
# ModemManager (not needed)
systemctl disable --now ModemManager.service 2>/dev/null || true
# Bluetooth (not needed)
systemctl disable --now bluetooth.service 2>/dev/null || true
# Printing (not needed)
systemctl disable --now cups.service cups-browsed.service 2>/dev/null || true
echo "  Disabled: snapd, cloud-init, auto-updates, fwupd (purged), ModemManager, bluetooth, cups"

# =============================================================================
# STEP 16: Install required packages
# =============================================================================
echo ""
echo -e "${GREEN}[16/${TOTAL_STEPS}] Installing required packages...${NC}"
apt-get update -qq
# #362: include the FULL NDI/audio runtime dep set so a fresh box can RUN camera-box (the CAM3
# clone crash-looped on missing libndi deps): libasound2t64 (ALSA, intercom), libavahi-common3
# (libndi links it alongside libavahi-client3), and avahi-utils (avahi-browse for diagnosis).
# #743: psmisc (provides `fuser`) joins the same dual-bake as create-usb-linux.sh -- a fresh
# cam2 clone (2026-07-13) had no `fuser`, false-FAILing rig-mode.sh's #464 KMS-held check AND
# silently no-op'ing recording-e2e.sh's capture-release busy-wait.
# dantesync issue 52: nftables provides `nft`, needed by STEP 17c to install the NTP-client
# DSCP OUTPUT-mangle rule (rsntp cannot setsockopt(IP_TOS) -- see scripts/lib/dscp-nft.sh).
apt-get install -y -qq avahi-daemon libavahi-client3 libavahi-common3 avahi-utils libasound2t64 v4l-utils alsa-utils ethtool curl ca-certificates psmisc nftables systemd-journal-remote efibootmgr --no-upgrade 2>/dev/null || true
systemctl enable avahi-daemon
echo "  Installed: avahi-daemon, libavahi-client3, libavahi-common3, avahi-utils, libasound2t64, v4l-utils, alsa-utils, ethtool, curl, ca-certificates, psmisc, nftables"

# #782: bake the per-box interkom mixer gains. This MUST run AFTER alsa-utils is installed (amixer/
# alsactl land above), and it belongs here in STEP 16 rather than STEP 5 for that reason. Previously
# the mixer gain was never set in provisioning at all -- a fresh box kept the CSCTEK headset's
# power-on default (Mic 91%/-3dB) while the hand-tuned older boxes ran quieter, so cam5-7 shipped
# ~5dB louder mics in the intercom. Per-box compensation table (owner 2026-07-15, analog headset
# differences): cam1-4 Mic 75%, cam5-7 Mic 80%, PCM 100% on every box (intercom#96). `alsactl store` persists it to
# /var/lib/alsa/asound.state so it survives the box's next reboot (verify-device.sh's (aa) check
# reads it back). Best-effort with a warning (never a hard fail): STEP 5 already asserted the HID
# card is present, so a failure here means a transient amixer/HID glitch, not a wrong box -- and
# verify-device.sh's post-reboot acceptance gate catches a silently-unset gain anyway.
MIC_PCT="$(interkom_mic_pct "$DEVICE_NAME")"
PCM_PCT="$(interkom_pcm_pct "$DEVICE_NAME")"
if amixer -c HID sset Mic "${MIC_PCT}%" >/dev/null 2>&1 &&
    amixer -c HID sset PCM "${PCM_PCT}%" >/dev/null 2>&1 &&
    alsactl store >/dev/null 2>&1; then
    echo "  Interkom mixer: Mic ${MIC_PCT}% / PCM ${PCM_PCT}% (per-box #782), persisted via alsactl store"
else
    warn "could not apply interkom mixer gains (Mic ${MIC_PCT}%/PCM ${PCM_PCT}%) -- amixer/alsactl or the HID card unavailable? verify-device.sh (aa) will catch a wrong/unset gain post-reboot (#782)"
fi

# #930: ffmpeg + EGL runtime for the lipsync cross-validation TEST-mode variant (any box may take
# cam2's painter role -- unified provisioning, see the "Unified cam-box provisioning" playbook
# entry) -- one ffmpeg process feeds BOTH /dev/fb0 (video) and the QPSK marker's ALSA device
# (audio) from a single demux/decode timeline (scripts/lipsync-test-mode.sh). --no-install-
# recommends keeps this to ~180MB instead of ~170MB of GTK/VA-API/pocketsphinx recommends
# pulled in by a plain `apt-get install ffmpeg` (live-verified on cam2, #930); libegl1/
# libegl-mesa0 are separate from libgl1-mesa-dri and were the actual missing piece behind an
# initial "EGL not initialized" failure trying an SDL2/KMSDRM alternative (kept here anyway --
# harmless, and useful if a future variant of this tool ever needs it).
# issue 1187: the lipsync-test-mode playback path moved OFF raw fbdev (ffmpeg -f fbdev, which left
# a stale frame in /dev/fb0 memory -- issue 1176) ONTO DRM/KMS via `mpv --vo=drm`. mpv is therefore
# the DRM/KMS lipsync playback runtime and is installed on the SAME fail-loud line as the #930
# packages (it Depends on the ffmpeg libav* codecs already present, so --no-install-recommends still
# decodes the H.264 test asset). ffmpeg/EGL stay installed -- harmless, and ffmpeg's libav* are
# mpv's own decode dependency anyway.
apt-get install -y -qq --no-install-recommends ffmpeg libsdl2-2.0-0 libegl1 libegl-mesa0 libgl1-mesa-dri mpv --no-upgrade
echo "  Installed: ffmpeg, libsdl2-2.0-0, libegl1, libegl-mesa0, libgl1-mesa-dri, mpv (#930/#1187 lipsync-test-mode runtime)"

# Create rc.local for power management settings (USB autosuspend, etc.)
cat > /etc/rc.local << 'RCEOF'
#!/bin/bash
# Camera-box power settings

# CPU performance mode
for gov in /sys/devices/system/cpu/cpu*/cpufreq/scaling_governor; do
    [ -f "$gov" ] && echo "performance" > "$gov" 2>/dev/null
done

# USB autosuspend off
for ctrl in /sys/bus/usb/devices/*/power/control; do
    [ -f "$ctrl" ] && echo "on" > "$ctrl" 2>/dev/null
done

# Network power management off
for iface in /sys/class/net/*/device/power/control; do
    [ -f "$iface" ] && echo "on" > "$iface" 2>/dev/null
done

exit 0
RCEOF
chmod +x /etc/rc.local
echo "  Created: /etc/rc.local (USB autosuspend off, CPU performance)"

# #894: rc.local (above) only applies USB-autosuspend-off ONCE at boot -- a grabber that
# re-enumerates LATER comes back at the kernel default `auto` (measured fleet-wide: the box that
# stayed at `on` had zero re-enumerations that day; the two that drifted to `auto` had 5 and 1, an
# amplifying feedback loop). Install a udev rule that re-applies it on EVERY video4linux "add",
# scoped to the grabber that actually fired (never a blanket SUBSYSTEM=="usb" match) via the
# helper script below. The SAME rule also replaces the fleet's old UNCONDITIONAL
# "restart vcapture.service on hotplug" rule (traced to the retired scripts/setup.sh, #563 --
# it never migrated into this script) with a CONDITIONAL one: skip the restart while an E2E
# camera-box-burn-*.service owns the device, so a benign USB re-enumeration during a measurement
# run can no longer steal the capture node back from the burn unit (77/NOPERM, mislabeled as a
# frozen camera in the verdict).
mkdir -p /etc/udev/rules.d
udev_camera_box_rules_content > /etc/udev/rules.d/99-camera-box.rules
udev_camera_box_helper_script_content > /usr/local/bin/camera-box-udev-video-add.sh
chmod +x /usr/local/bin/camera-box-udev-video-add.sh
# Reload the rule DB now so a re-provisioning pass against an already-booted box picks it up
# immediately -- this is NOT starting/restarting vcapture.service itself (that stays deferred to
# the next reboot, per this script's own convention), just refreshing udev's own rule cache.
udevadm control --reload-rules 2>/dev/null || true
echo "  Installed: /etc/udev/rules.d/99-camera-box.rules + /usr/local/bin/camera-box-udev-video-add.sh (#894 -- conditional hotplug restart + autosuspend re-apply)"

# =============================================================================
# STEP 17: Install dantesync (PTP time synchronization) -- the SOLE clock authority
# =============================================================================
echo ""
echo -e "${GREEN}[17/${TOTAL_STEPS}] Installing dantesync...${NC}"

# #591: dantesync is the rig's SOLE clock authority (PTP/NTP). A minimalist cambox/imag appliance
# must run NO other timesync daemon -- cam5/cam6 (N150) shipped with systemd-timesyncd active
# ALONGSIDE dantesync, causing a real 5.28-second clock desync ([NTP] offset:-5280959us) that was
# invisible to weeks of "passing" verification. Masking is a band-aid; the package must be GONE, so
# PURGE every competing timesync daemon FIRST (then install dantesync below). systemd-timesyncd is
# the one the base Ubuntu image actually ships; chrony/ntp/ntpsec/openntpd are belt-and-suspenders
# (normally absent -> a no-op purge). Runs in the rw window (the ro conversion is STEP 18); a masked
# /dev/null symlink backstops each so a stray re-install can't silently re-activate it. The (r)
# check in verify-device.sh hard-fails a box on which ANY of these is still installed/active/enabled.
# Issue 1598: purge the metapackage the release table names first (resolute: ubuntu-minimal, Depends
# chrony | time-daemon -- apt 3's solver otherwise INSTALLS another time-daemon for every one purged,
# chrony -> ntpsec -> chrony); noble's ubuntu-minimal has no such dependency, none is named and it
# stays. Its dependencies stay installed.
_TD_META="$(appliance_release_value "$BOX_RELEASE" time_daemon_meta)"
dsync_box_purge_time_daemons "$_TD_META"
echo "  #591/#597: purged + masked competing timesync daemons (dantesync is the sole clock authority)"

# #762: rsyslog is REDUNDANT on this appliance -- journald already captures everything (the
# ACTUAL log store any operator/harness reads, e.g. `journalctl -u vcapture`), and nothing
# reads /var/log/syslog on a read-only appliance with no operator logging in. A live incident
# (cam1, 2026-07-15) showed rsyslogd enter a write-error feedback loop once the 50MB /var/log
# tmpfs filled -- write fails, logs the failure, journald forwards it, write fails again -- at
# ~400 lines/s, burning 42.8% CPU and starving the camera-box send path badly enough to
# measurably drift NDI delivery timing. Same disable -> purge -> mask discipline as the
# #591/#597 stanzas above -- purge, not just mask (a masked-but-installed daemon can still be
# re-enabled). Cap journald's own RuntimeMaxUse so the journal itself can never grow to fill the
# SAME tmpfs rsyslog used to (log_diet_journald_dropin, scripts/lib/log-diet.sh -- single source
# of truth shared with verify-device.sh's (u) check and create-usb-linux.sh).
systemctl disable --now rsyslog 2>/dev/null || true
apt-get purge -y rsyslog 2>/dev/null \
    || dpkg --purge --force-depends rsyslog 2>/dev/null || true
systemctl mask rsyslog 2>/dev/null || true
mkdir -p "$(dirname "$LOG_DIET_JOURNALD_DROPIN_PATH")"
log_diet_journald_dropin > "$LOG_DIET_JOURNALD_DROPIN_PATH"
systemctl restart systemd-journald 2>/dev/null || true
echo "  #762: purged rsyslog + capped journald RuntimeMaxUse=${LOG_DIET_JOURNALD_RUNTIME_MAX} (log-storm CPU/disk fix)"

DANTESYNC_INSTALLED=false

# #1066/#1289: the PINNED, sha-checked release into place, skipped when that version is already there. The
# purge above and this install live in scripts/lib/dsync-box-install.sh (issue 1598), shared with the
# media-box install scripts/mediabox-dsync.sh.
dsync_box_install_pinned

# Create systemd service
# #1307/#1066: write the dantesync config the cam boxes had only ever received out-of-band (a
# fresh box came up with NO gm_allowlist and locked to a FOREIGN grandmaster, 2026-09-13). Same
# shape as setup-imag.sh: http_status on :8898, NTP server mode OFF (strih is the fleet NTP master,
# see the --ntp-server ExecStart below), and the clock discipline. Issue 1372: the pinned dantesync
# (1.9.0+) runs `clock_discipline=ptp_phase_lock` -- the rate and phase from the PTP tick only, phase
# slew not used -- which is also its default; it is written explicitly so the canonical config
# (scripts/dantesync-canonical-config.json) reads it and a stray "legacy" never survives a reprovision.
# The old phase_slew key is no longer written (ptp_phase_lock ignores it). #1066: dantesync >= 1.8.54 (dantesync#113)
# now accepts a HOSTNAME in gm_allowlist, and the fleet is on ["video-clock.lan"] since 2026-09-13,
# so write the literal DNS name -- NOT the resolved IPv4, which drifts a fresh box off the fleet the
# moment the grandmaster's DHCP lease moves (the exact incident rig-grandmaster.sh exists for).
# rig_grandmaster_ip() is kept ONLY as a loud precondition that the name still resolves (fail
# closed otherwise); the WRITTEN value is rig_grandmaster_host() = video-clock.lan. Written BEFORE
# the unit so the enable/restart below picks it up on a first provision.
# issue 1553: the grandmaster is the camera's VENUE grandmaster (STRIH_DANTE_GM of the venue's NTP-master
# fact file): video-clock.lan at both venues, each router names its own clock (22.11.2026, before PP had it:
# the PP cameras locked to nothing). A host name must still resolve; a literal IPv4 needs no DNS.
_RG_GM_HOST="$(dantesync_fleet_camera_gm_host "$CAMERA_NAME")" \
    || fail "no venue grandmaster for ${CAMERA_NAME} from the fact files in scripts/strih-boxes/ (issue 1553)"
if [[ "$_RG_GM_HOST" =~ ^[0123456789]+\.[0123456789]+\.[0123456789]+\.[0123456789]+$ ]]; then
    _RG_GM_IP="$_RG_GM_HOST"
else
    _RG_GM_IP="$(rig_grandmaster_resolve "$_RG_GM_HOST")"
    [ -n "$_RG_GM_IP" ] || fail "cannot resolve the PTP grandmaster host (${_RG_GM_HOST}) -- refusing to provision dantesync without a resolvable grandmaster (#1307, issue 1553)"
fi
# issue 1487: a box still on dantesync moves to dsync here: the old service out, its state dir renamed.
dantesync_install_retire_legacy || fail "could not retire dantesync (above)"
install -d -m 755 /etc/dsync
cat > /etc/dsync/config.json <<DANTECFGEOF
{
  "_ntp_server_examples": "sk.pool.ntp.org, europe.pool.ntp.org, time.google.com, time.cloudflare.com",
  "http_status": {
    "enabled": true,
    "port": 8898
  },
  "ntp_server_mode": {
    "enabled": false,
    "max_step_us": 100000,
    "port": 123,
    "stratum": 3
  },
  "system": {
    "gm_allowlist": [
      "${_RG_GM_HOST}"
    ],
    "clock_discipline": "ptp_phase_lock"
  }
}
DANTECFGEOF
chmod 644 /etc/dsync/config.json
echo "  #1307/#1066: /etc/dsync/config.json installed (gm_allowlist=[\"${_RG_GM_HOST}\"], resolves to ${_RG_GM_IP}, clock_discipline=ptp_phase_lock)"

# issue 1439 (ROZHODNUTE 1.11.2026): dsync binds PTP to this box's LAN NIC, never to the first IPv4
# interface it lists (the bkshading USB camera link, enx*, took the join on cam1 on 20.8.2026). The unit
# text and the NIC rule (the ONE cabled enp* with a device link) live in scripts/lib/cambox-dsync-unit.sh, which
# verify-device (ba) and the live apply (scripts/cambox-ro-units-apply.sh) read too. Issue 1545: a dsync
# >= 1.35.16 gets BOTH onboard ports (the crew plugs the cable into either), an older one the cabled port.
_DSYNC_VER="$(/usr/local/bin/dsync --version 2>/dev/null | sed -n '1s/^[^ ]* //p')" || _DSYNC_VER=""
_DSYNC_NIC="$(cambox_dsync_iface_arg /sys "$_DSYNC_VER")" || fail "cannot resolve this cambox's LAN NIC (the line above) -- dsync is never bound to a guessed NIC (issue 1439)"
_DSYNC_UNIT="$(cambox_dsync_unit_text "$_DSYNC_NIC")" || fail "LAN NIC name '${_DSYNC_NIC}' is not a usable interface name (issue 1439)"
printf '%s\n' "$_DSYNC_UNIT" > /etc/systemd/system/dsync.service
echo "  dsync.service: PTP bound to the LAN NIC ${_DSYNC_NIC} (--interface, issue 1439)"

systemctl daemon-reload
systemctl enable dsync 2>/dev/null || true
# issue 1487: enable-only, except the clock this step just stopped: a live box keeps running its daemon.
if [ "${DSYNC_RETIRED_ACTIVE:-0}" = 1 ]; then systemctl start dsync; fi
DANTESYNC_INSTALLED=true
echo "  dantesync: installed and enabled"

# =============================================================================
# STEP 17b: RemoteOS MCP control-channel agent (#1066) -- cam1-4 parity with the 858 imag fix
# =============================================================================
echo ""
echo -e "${GREEN}[17b] Provisioning RemoteOS MCP control-channel agent...${NC}"

# The linux-camN MCP surface (:8092) is served by the SEPARATE zbynekdrlik/remoteos-mcp project
# (ops skill #555). issue 1361: every box installs it through the ONE shared lib
# scripts/lib/remoteos-mcp.sh (setup-strih step 10, setup-imag step 23): the project's own source +
# constraints.txt into its own venv at /opt/remoteos-mcp-venv. The upstream install-linux.sh
# pip-installed into the SYSTEM python, which died on the noble pip-vs-debian RECORD conflict (the
# cam1 from-scratch re-provision, 2026-09-13) until it was forced with PIP_BREAK_SYSTEM_PACKAGES; a
# venv never touches a Debian package, so that whole class is gone.
#
# Runs HERE, after STEP 17 (dantesync) and BEFORE STEP 18's ro-root flip: the install writes /opt +
# /etc, which must happen while root is still rw. Per this script's enable-only convention
# (.claude/rules/provisioning-scripts.md) the policy is `enable-only`: the lib gates on the LITERAL
# `systemctl is-enabled` = enabled (the reboot-survival property), never starts the agent; the LIVE
# :8092 surface is proven post-reboot by verify-device.sh's (ab) acceptance check.
#
# Auth-key handling (security-boundary): the key is a full-shell-RCE bearer token bound to
# 0.0.0.0:8092, so it NEVER lands in this repo or in the unit text. REMOTEOS_MCP_AUTH_KEY (the
# env-secret convention, like CAM_PW/GH_TOKEN) pins it so dev1's gitignored .mcp.json keeps matching
# a freshly hardware'd box; unset, the box's existing config.json / unit key is kept, and only a bare
# box gets a fresh one (update dev1's .mcp.json linux-camN entry then). Only 0600 files carry it.
# The agent keeps the account the box's existing unit already uses (a sudo or systemd-run re-run
# never moves the MCP shell to another account); a fresh box takes SUDO_USER (the upstream
# installer's rule), else root.
remoteos_mcp_install "$(remoteos_mcp_headless_user)" headless enable-only \
    || fail "remoteos-mcp agent install failed (#1066) -- the linux-camN MCP surface would be dead on the next boot (see the remoteos-mcp line above)"
echo "  #1066: remoteos-mcp agent installed + enabled (linux-camN MCP surface :8092; proven live post-reboot by verify-device.sh (ab))"

# =============================================================================
# #1309: on-box management-liveness self-heal (unnumbered sub-step, enable-only). Mirrors the
# remoteos-mcp block above: writes files + enables, defers to the next reboot (never a live start,
# per .claude/rules/provisioning-scripts.md). MUST sit in the rw window, BEFORE STEP 18 flips root
# ro (it writes under /usr/local/sbin + /etc/systemd/system). A tiny timer probes sshd's own loopback
# banner every 2 min and, once it is dead N times in a row, dumps a forensic snapshot to the (now
# persistent, #1309) journal then restarts ssh + remoteos-mcp with a per-hour backoff -- the local
# recovery path the 2026-09-13 half-dead wedge had none of. Proven live post-reboot by
# verify-device.sh's (aj) check.
# =============================================================================
echo ""
echo -e "${GREEN}[mgmt-selfcheck] Installing management-liveness self-heal (#1309)...${NC}"
mgmt_liveness_selfcheck_script > "$MGMT_LIVENESS_SCRIPT_PATH"
chmod +x "$MGMT_LIVENESS_SCRIPT_PATH"
mgmt_liveness_service_unit > "$MGMT_LIVENESS_SERVICE_PATH"
mgmt_liveness_timer_unit > "$MGMT_LIVENESS_TIMER_PATH"
systemctl daemon-reload
systemctl enable "$MGMT_LIVENESS_TIMER_UNIT_NAME" 2>/dev/null || true
MGMT_TIMER_ENABLED_STATE="$(systemctl is-enabled "$MGMT_LIVENESS_TIMER_UNIT_NAME" 2>/dev/null || true)"
[ "$MGMT_TIMER_ENABLED_STATE" = "enabled" ] \
    || fail "cambox-mgmt-selfcheck.timer is not enabled (is-enabled='${MGMT_TIMER_ENABLED_STATE:-<none>}') after install -- the box would have NO local ssh self-heal for the #1309 half-dead wedge"
echo "  #1309: cambox-mgmt-selfcheck.timer installed + enabled (ssh-banner self-heal every ${MGMT_LIVENESS_TIMER_INTERVAL}; proven live post-reboot by verify-device.sh (aj))"

# =============================================================================
# STEP 17c: DSCP-mark outgoing NTP client packets (dantesync issue 52)
# =============================================================================
echo ""
echo -e "${GREEN}[17c] Installing NTP-client DSCP nftables rule (dantesync issue 52)...${NC}"
# dantesync's Linux NTP client (rsntp) creates its UDP socket internally, so it cannot
# setsockopt(IP_TOS) to DSCP-mark its own NTP REQUESTS -- only the master's REPLIES are EF-marked
# (dantesync src/dscp.rs). The venue MikroTik CRS switches honour DSCP in hardware (TRUST-L3), so
# marking the request direction to the SAME class removes the queue-delay bias at the source. This
# is the camera-box provisioning half of dantesync issue 52. Smallest robust mechanism (see
# scripts/lib/dscp-nft.sh): a DEDICATED `table ip dantesync_dscp` (never `flush ruleset`, so it
# coexists with any future firewall and is idempotently replaceable) applied by a tiny systemd
# oneshot at boot -- NOT the distro nftables.service (the boxes ship none). `nft` is installed in
# STEP 16. Enable-only (no live start), per this script's convention (.claude/rules/provisioning-
# scripts.md) -- effective on the next reboot; verify-device.sh's (ae) check proves it live.
command -v nft >/dev/null 2>&1 \
    || fail "nft (nftables) is not installed -- STEP 16 must install it before the NTP-client DSCP rule can be provisioned (dantesync issue 52)"
mkdir -p "$(dirname "$DSCP_NFT_RULESET_PATH")" "$(dirname "$DSCP_NFT_SERVICE_PATH")"
dscp_nft_ruleset_content > "$DSCP_NFT_RULESET_PATH"
dscp_nft_service_unit_content > "$DSCP_NFT_SERVICE_PATH"
systemctl daemon-reload
systemctl enable "$DSCP_NFT_SERVICE_NAME"   # fail-loud (set -e) like the sibling avahi enable -- a freshly-written+reloaded unit must enable cleanly (review 5B2)
echo "  Installed: $DSCP_NFT_RULESET_PATH (udp dport 123 -> dscp ${DSCP_NFT_CLASS}) + ${DSCP_NFT_SERVICE_NAME}.service (enabled; applies at next boot)"

# =============================================================================
# [egress-pacing]: pace this box's NDI egress at boot (issue 1242, unnumbered sub-step, ENABLE-only)
# =============================================================================
# All seven cameras hand their frame to NDI on the same genlock grid instant, so their line-rate
# bursts reach strih-snv together and its USB NIC answers with PAUSE storms. An fq root qdisc with a
# per-flow maxrate (the ONE declaration in scripts/lib/cambox-egress-pacing.sh) spreads each frame
# over ~7 ms while dantesync's PTP/NTP and the intercom stay their own flows. It ran by hand on
# cam1-cam7 from 30.9.2026 and was lost on every reboot; this makes it permanent. The appliance has
# no checkout of this repo, so the boot unit runs a script GENERATED from the lib, written here; the
# unit is the checked-in systemd/ file (the pre-flight above refused a run without it). Enable-only
# (never a live start or a live tc apply, .claude/rules/provisioning-scripts.md), in the rw window
# before STEP 18's read-only flip; verify-device.sh (ap) grades the live qdisc + the unit after the
# reboot.
echo ""
echo -e "${GREEN}[egress-pacing] Installing the NDI egress pacing boot unit (fq maxrate ${CAMBOX_EGRESS_PACING_RATE}, issue 1242)...${NC}"
command -v tc >/dev/null 2>&1 \
    || fail "tc (iproute2) is not installed -- the NDI egress pacing qdisc cannot be applied at boot (issue 1242)"
mkdir -p "$(dirname "$CAMBOX_EGRESS_PACING_SCRIPT_PATH")" "$(dirname "$CAMBOX_EGRESS_PACING_SERVICE_PATH")"
cambox_egress_pacing_boot_script > "$CAMBOX_EGRESS_PACING_SCRIPT_PATH"
chmod 0755 "$CAMBOX_EGRESS_PACING_SCRIPT_PATH"
install -m 0644 "$CAMBOX_EGRESS_PACING_UNIT_SRC" "$CAMBOX_EGRESS_PACING_SERVICE_PATH"
systemctl daemon-reload
systemctl enable "$CAMBOX_EGRESS_PACING_SERVICE_NAME"   # fail-loud (set -e) -- a freshly-written+reloaded unit must enable cleanly
EGRESS_PACING_ENABLED_STATE="$(systemctl is-enabled "$CAMBOX_EGRESS_PACING_SERVICE_NAME" 2>/dev/null || true)"
[ "$EGRESS_PACING_ENABLED_STATE" = "enabled" ] \
    || fail "${CAMBOX_EGRESS_PACING_SERVICE_NAME}.service is not enabled (is-enabled='${EGRESS_PACING_ENABLED_STATE:-<none>}') after install -- the NDI egress would be UNPACED after the next reboot (issue 1242)"
echo "  Installed: $CAMBOX_EGRESS_PACING_SCRIPT_PATH + ${CAMBOX_EGRESS_PACING_SERVICE_NAME}.service (enabled; paces the default-route interface at next boot, fq maxrate ${CAMBOX_EGRESS_PACING_RATE} flow_limit ${CAMBOX_EGRESS_PACING_FLOW_LIMIT} limit ${CAMBOX_EGRESS_PACING_LIMIT})"


# =============================================================================
# [tally-usb]: the camera's tally light over this box's USB (issue 1578, unnumbered sub-step, ENABLE-only)
# =============================================================================
# Owner 8.12.2026: a tally light plugged into its cambox's USB runs over USB, its WiFi only the
# fallback (hand cameras on a Teradek keep WiFi). cambox-tally joins the venue relay (tally.lan:9240)
# and forwards each frame to the light's serial port; no light plugged in = it waits quietly.
# Enable-only, in the rw window before STEP 18; verify-device.sh (be) grades it after the reboot.
# Issue 1599: the bytes are the pinned tally release's (scripts/tally-release.pin), fetched by curl into
# <tree>/tally-release/<tag>/ unless already staged there; no fallback. Issue 1606: + its rig_contract.py
# and camera-box's read-only-root drop-in naming this camera's machine (scripts/lib/cambox-tally.sh).
echo ""
echo -e "${GREEN}[tally-usb] Installing cambox-tally (tally light over USB, WiFi fallback, issue 1578)...${NC}"
cambox_tally_install "$HERE/.." "$CAMERA_NAME" || fail "cambox-tally could not be installed (above, issue 1578)"
# v3: the firmware it flashes an older light with + the tally-wifi credential (always written; a
# firmware that cannot be fetched is a WARNING here, verify-device (be) fails it)
tfrc=0
cambox_tally_firmware_install "$HERE/.." || tfrc=$?
[ "$tfrc" = 0 ] || [ "$tfrc" = 2 ] || fail "cambox-tally firmware / credential could not be installed (above, issue 1578)"
echo "  Installed: $CAMBOX_TALLY_BIN_PATH + ${CAMBOX_TALLY_SERVICE_NAME}.service + $CAMBOX_TALLY_CONTRACT_PATH + $CAMBOX_TALLY_DROPIN_PATH (enabled; starts at next boot)"

# =============================================================================
# [autofocus]: the pinned autofocus release (issue 1634, unnumbered sub-step, ENABLE-only)
# =============================================================================
# Only on the cameras scripts/autofocus-release.pin names (cam5); any other camera gets one line. It starts
# switched off and keeps its on/off on the persistent partition. In the rw window, before STEP 18;
# verify-device.sh (bh) grades it after the reboot; a live camera: scripts/cambox-autofocus-deploy.sh.
echo ""
echo -e "${GREEN}[autofocus] Installing the autofocus service where the pin asks for it (issue 1634)...${NC}"
autofocus_setup "$HERE/.." "$CAMERA_NAME" || fail "autofocus could not be installed (above, issue 1634)"

# =============================================================================
# [mediabox-status]: the machine service on :8893 (issue 1602, unnumbered sub-step, ENABLE-only)
# =============================================================================
# The binary the precheck made ready (--mediabox-status-binary, else the CI artifact of --run / the newest main
# run), its unit, and
# /etc/mediabox/machine.json + services.json generated from this box's fact. In the rw window, before STEP 18;
# verify-device.sh (bf) grades it after the reboot (scripts/lib/mediabox-status.sh).
echo ""
echo -e "${GREEN}[mediabox-status] Installing the machine service (issue 1602)...${NC}"
mediabox_status_setup "$HERE/.." "$CAMERA_NAME" enable \
    || fail "mediabox-status could not be installed (above, issue 1602)"

# =============================================================================
# [zram-swap]: swap on compressed RAM (issue 1428, unnumbered sub-step, ENABLE-only)
# =============================================================================
# Owner 14.10.2026: every Linux box carries swap. This root is mounted read-only (STEP 18) and has no
# swap partition (a swap file cannot be activated on a read-only mount), so the swap is zram (RAM): systemd's zram-generator (no maintainer scripts) plus the ONE
# drop-in from scripts/lib/cambox-zram.sh (zram-size = ram, zstd). The generator reads /etc at boot,
# so nothing is started here (.claude/rules/provisioning-scripts.md); the swap comes up at the next
# boot and verify-device.sh (at) grades it. In the rw window, before STEP 18's read-only flip.
echo ""
echo -e "${GREEN}[zram-swap] Installing the zram swap (${CAMBOX_ZRAM_PACKAGE} + ${CAMBOX_ZRAM_DROPIN}, issue 1428)...${NC}"
DEBIAN_FRONTEND=noninteractive apt-get install -y -qq -o Dpkg::Options::=--force-confold "$CAMBOX_ZRAM_PACKAGE" </dev/null \
    || fail "apt-get install ${CAMBOX_ZRAM_PACKAGE} failed -- the box would have no swap (issue 1428)"
cambox_zram_install_dropin "" \
    || fail "could not write ${CAMBOX_ZRAM_DROPIN} -- the zram swap would stay at the package default (issue 1428)"
echo "  Installed: ${CAMBOX_ZRAM_PACKAGE} + ${CAMBOX_ZRAM_DROPIN} (zram-size = ram; the swap comes up at the next boot)"

# =============================================================================
# [housekeeping-cpus]: systemd PID 1 + every unit off the capture-IRQ core (issue 1367, ENABLE-only)
# =============================================================================
# The issue-1198 split reserves one general core for the capture xhci IRQ, but only camera-box's own
# threads kept off it: systemd PID 1 and every unit it started still ran there, and a unit start
# delayed the capture (cam5 15.10.2026: 65 of 102 capture-phase re-seeds within 1 s of a unit start).
# The manager CPUAffinity drop-in from scripts/lib/cambox-housekeeping-cpus.sh puts PID 1 and every
# unit on the remaining cores. camera-box keeps its own CPUAffinity drop-in. PID 1 reads it at the next
# boot (a live box: the cambox_hk_apply_program sets it with taskset); verify-device.sh (au) grades it. In the rw window, before STEP 18.
echo ""
echo -e "${GREEN}[housekeeping-cpus] Keeping systemd PID 1 off the capture-IRQ core (${CAMBOX_HK_DROPIN}, issue 1367)...${NC}"
cambox_hk_install_dropin "" \
    || fail "could not write ${CAMBOX_HK_DROPIN} -- PID 1 would keep running on the capture-IRQ core (issue 1367)"

# =============================================================================
# #1311: off-box remote logging (unnumbered sub-step, enable-only). Get kernel + journal messages
# OFF the box in REAL TIME so the NEXT #1309 half-dead-stick death is diagnosable -- the on-STICK
# persistent journal (#1309) dies WITH the stick. Two complementary transports (see
# scripts/lib/remote-logging.sh): netconsole ships kernel printk over UDP from kernel memory (survives
# the fs dropping off the bus, the ONLY transport that does), and systemd-journal-upload forwards the
# rich structured journal to the sink for the minutes-before-the-drop context. The sink is this box's
# OWN venue strih ($REMOTE_LOG_SINK_IP, resolved from the venue fact files right after the box name,
# issue 1394 -- never dev1). Mirrors the
# mgmt-selfcheck + 17c blocks: writes files + enables, defers to the next reboot (never a live start,
# per .claude/rules/provisioning-scripts.md). MUST sit in the rw window, BEFORE STEP 18 flips root
# ro (it writes under /usr/local/sbin + /etc/systemd). The receivers live on the venue strih
# (setup-strih.sh step 16k, scripts/lib/strih-cambox-log-sink.sh); this cambox side only SENDS -- and
# netconsole + journal-upload each need no listener to start, so a cambox is correctly provisioned
# even before the sink exists. Proven live post-reboot by verify-device.sh's (ak) check.
# =============================================================================
echo ""
echo -e "${GREEN}[remote-logging] Installing off-box kernel(netconsole)+journal(upload) forensics (#1311)...${NC}"
# netconsole (kernel path): the boot oneshot + the generated setup script that arms the dynamic
# configfs target (resolving the sink's next-hop MAC at boot).
mkdir -p "$(dirname "$REMOTE_LOG_NC_SCRIPT_PATH")" "$(dirname "$REMOTE_LOG_NC_SERVICE_PATH")"
remote_log_netconsole_setup_script_content "$REMOTE_LOG_SINK_HOST" > "$REMOTE_LOG_NC_SCRIPT_PATH"
chmod +x "$REMOTE_LOG_NC_SCRIPT_PATH"
remote_log_netconsole_service_unit_content > "$REMOTE_LOG_NC_SERVICE_PATH"
# journal-upload (rich path): the URL conf + the ro-root cursor-redirect drop-in. The
# systemd-journal-upload.service unit itself ships in the systemd-journal-remote package (STEP 16).
mkdir -p "$(dirname "$REMOTE_LOG_JU_CONF_PATH")" "$(dirname "$REMOTE_LOG_JU_DROPIN_PATH")"
remote_log_journal_upload_conf_content "$REMOTE_LOG_SINK_HOST" > "$REMOTE_LOG_JU_CONF_PATH"
remote_log_journal_upload_dropin_content > "$REMOTE_LOG_JU_DROPIN_PATH"
systemctl daemon-reload
systemctl enable "$REMOTE_LOG_NC_SERVICE_NAME"   # fail-loud (set -e) -- a freshly-written+reloaded unit must enable cleanly
NC_ENABLED_STATE="$(systemctl is-enabled "$REMOTE_LOG_NC_SERVICE_NAME" 2>/dev/null || true)"
[ "$NC_ENABLED_STATE" = "enabled" ] \
    || fail "${REMOTE_LOG_NC_SERVICE_NAME}.service is not enabled (is-enabled='${NC_ENABLED_STATE:-<none>}') after install -- the box would have NO off-box kernel log for the next #1309 stick death"
systemctl enable "$REMOTE_LOG_JU_SERVICE_NAME" 2>/dev/null || true
JU_ENABLED_STATE="$(systemctl is-enabled "$REMOTE_LOG_JU_SERVICE_NAME" 2>/dev/null || true)"
[ "$JU_ENABLED_STATE" = "enabled" ] \
    || fail "${REMOTE_LOG_JU_SERVICE_NAME}.service is not enabled (is-enabled='${JU_ENABLED_STATE:-<none>}') after install -- the box would not upload its journal to its venue strih (#1311)"
echo "  #1311: netconsole (kernel printk -> ${REMOTE_LOG_SINK_HOST}:${REMOTE_LOG_NETCONSOLE_PORT}, the venue strih ${REMOTE_LOG_SINK_IP}) + systemd-journal-upload (-> $(remote_log_journal_url "$REMOTE_LOG_SINK_HOST")) installed + enabled; both apply at next boot, proven live by verify-device.sh (ak)"


# =============================================================================
# [bkshading-relay]: the bkshading shading relay (issue 808, unnumbered sub-step, ENABLE-only)
# =============================================================================
# WHY: the M.2 re-provisioning of cam1-4 (24.9.2026) left NO relay on them -- no unit, no binary, no
# gphoto2 -- because only the separate bkshading-provision-relay.sh installed it, so the shading
# panel silently lost those cameras. Every cambox now gets it HERE, through the ONE provisioning lib
# (scripts/lib/bkshading-relay-provision.sh, the same body bkshading-provision-relay.sh runs):
# gphoto2 + the unit + the env derived from the camera-box drop-ins (STEP 7 wrote them) + the relay
# binary of the pinned shading release (issue 1487, scripts/shading-release.pin).
# ENABLE-only, never a live start (.claude/rules/provisioning-scripts.md). The enable-state follows
# the rig mode (--rig-mode, default test): TEST = the relay roster (the source box + cam2, the SAME
# two boxes rig-mode.sh stops+disables, issue 1311) installed DISABLED, every other box enabled;
# EVENT = enabled. MUST sit in the rw window, BEFORE STEP 18's ro flip. A failure is RECORDED
# (RELAY_PROBLEM) and STEP 19 refuses Setup Complete -- never an abort before the ro fstab (the
# UEFI-entry sub-step pattern). verify-device.sh (ao) grades the result after the reboot.
echo ""
echo -e "${GREEN}[bkshading-relay] Provisioning the bkshading shading relay (issue 808, --rig-mode ${RIG_MODE_ARG})...${NC}"
RELAY_PROBLEM=""
RELAY_SOURCE_BOX="$(camera_source_box 2>/dev/null || true)"
RELAY_ENABLE_STATE="$(bkshading_relay_expected_enable_state "$DEVICE_NAME" "$RIG_MODE_ARG" "$RELAY_SOURCE_BOX" "$(bkshading_relay_roster_painter_box)")"
if [ "$RELAY_ENABLE_STATE" = unknown ]; then
    # The TEST roster could not be resolved (no source box): take the passive direction and record it.
    RELAY_ENABLE_STATE=disabled
    RELAY_PROBLEM="could not resolve the rig source box (camera_source_box) for the TEST relay roster -- installed DISABLED"
fi
# The binary: --relay-binary (a dev1-staged path/URL), else the pinned release; only the pinned bytes pass.
RELAY_PLAN="$(bkshading_relay_provision_binary_plan "$RELAY_BINARY_ARG")"
RELAY_DL_DIR="$(mktemp -d)"
RELAY_BIN_SRC=""
# issue 1452: this box's own pin (scripts/shading-release-boxes.txt), never the fleet default blindly.
if RELAY_FETCH_OUT="$(bkshading_relay_provision_fetch_binary "$RELAY_PLAN" "$RELAY_DL_DIR" "$DEVICE_NAME")"; then
    RELAY_BIN_SRC="$RELAY_FETCH_OUT"
else
    RELAY_PROBLEM="${RELAY_PROBLEM:+$RELAY_PROBLEM; }$RELAY_FETCH_OUT"
fi
# The unit + env + gphoto2 go in even when the binary could not be fetched (the recorded problem
# still refuses Setup Complete); the lib warns loudly about the missing binary.
# issue 1431: the relay registers with the strih behind strih.lan as this box's camN.
if bkshading_relay_provision_install "$RELAY_ENABLE_STATE" "$RELAY_BIN_SRC" "$(bkshading_relay_id_for_device "$DEVICE_NAME" || true)"; then
    echo "  issue 808: bkshading relay provisioned -- unit ${RELAY_ENABLE_STATE} (rig mode ${RIG_MODE_ARG}), never started here; verify-device.sh (ao) grades it after the reboot"
else
    RELAY_PROBLEM="${RELAY_PROBLEM:+$RELAY_PROBLEM; }the relay install (gphoto2/unit/env/enable-state) failed -- see the lines above"
fi
rm -rf "$RELAY_DL_DIR"
# issue 1452 (shading#6): the camera's USB-C network link file (DHCP from the camera, no route, no DNS),
# the one the REST relay finds the camera through. Enable-only: it takes effect at the next boot; verify-
# device.sh (bb) grades it.
if ! bkshading_camera_link_install; then
    RELAY_PROBLEM="${RELAY_PROBLEM:+$RELAY_PROBLEM; }the camera link file (issue 1452) could not be written -- see the line above"
fi
if [ -n "$RELAY_PROBLEM" ]; then
    echo -e "${RED}  !!! bkshading relay NOT fully provisioned: ${RELAY_PROBLEM}. Continuing to STEP 18 (the read-only fstab), then STEP 19 refuses Setup Complete (issue 808).${NC}"
fi


# =============================================================================
# STEP 17d: named `cam-box` UEFI boot entry, created in THIS box's OWN NVRAM (#1066 D6)
# =============================================================================
# #1066 D6: create-usb-linux.sh's host-side create_efi_boot_entry writes the named entry into the
# BUILDER's NVRAM (dev1 when a stick is built there), never the target box's -- so a freshly
# flashed box has NO named entry and depends 100% on the AMI firmware auto-generating `UEFI: USB,
# Partition 1` at POST, which FAILED on cam2 after a warm reboot (dropped to the firmware setup
# screen). This on-box step creates the named entry idempotently in the box's OWN NVRAM and makes
# it lead BootOrder, so the box boots its internal disk regardless of the AMI auto-entry.
# efibootmgr is on the base image + STEP 16's package list. Lettered sub-step (STEP 3b idiom, NO
# /${TOTAL_STEPS}); it writes only NVRAM (efivars), no filesystem, so it is safe here in the rw
# window before STEP 18's ro flip. Certified post-reboot by verify-device.sh (al).
# Issue 1311: a failure here is RECORDED, never an abort before STEP 18 -- a fresh box must still
# get its read-only fstab -- and STEP 19 then refuses "Setup Complete".
EFI_ENTRY_PROBLEM=""
echo ""
echo -e "${GREEN}[17d] Ensuring named UEFI boot entry '${EFI_CAM_BOX_LABEL}' in this box's NVRAM (#1066 D6)...${NC}"
if [ ! -d /sys/firmware/efi/efivars ]; then
    echo "  Box booted in BIOS/CSM mode (/sys/firmware/efi/efivars absent) -- skipping the named UEFI entry (not applicable on a non-EFI boot)."
elif ! command -v efibootmgr >/dev/null 2>&1; then
    echo -e "${YELLOW}  efibootmgr not installed -- cannot create the named '${EFI_CAM_BOX_LABEL}' UEFI entry. It is on STEP 16's package list + the base image; install it and re-run.${NC}"
    EFI_ENTRY_PROBLEM="efibootmgr missing"
else
    EFI_ROOT_SRC="$(findmnt -no SOURCE / 2>/dev/null || true)"
    EFI_ROOT_DISK="$(efi_whole_disk_of "$EFI_ROOT_SRC")"
    if [ -b "$EFI_ROOT_DISK" ]; then
        # Issue 1311: never trust an existing entry blind, and never trust `efibootmgr -c` alone.
        # The shared efi_cam_box_ensure (scripts/lib/efi-boot-entry.sh, also run by create-usb)
        # reads the entry back with `efibootmgr -v` and repairs it idempotently: create a missing
        # one, delete + recreate a firmware-mangled VenHw(...) or a stale one (an HD() path on
        # another ESP GUID -- e.g. from before a reflash), and move a demoted healthy one to the
        # front of BootOrder. A correct entry is left untouched.
        EFI_ESP_PARTUUID="$(efi_esp_partuuid_of_disk "$EFI_ROOT_DISK")"
        if efi_cam_box_ensure "$EFI_ROOT_DISK" "$EFI_ESP_PARTUUID"; then
            echo "  '${EFI_CAM_BOX_LABEL}' -> ${EFI_ROOT_DISK} partition 1 (${EFI_CAM_BOX_LOADER}, ESP PARTUUID '${EFI_ESP_PARTUUID:-unread}'): HD() path, leads BootOrder (#1066 D6, issue 1311)."
        else
            EFI_ENTRY_PROBLEM="not an HD() entry leading BootOrder on ${EFI_ROOT_DISK}"
            echo -e "${RED}  !!! the named '${EFI_CAM_BOX_LABEL}' UEFI entry could not be made an HD() path that leads BootOrder on ${EFI_ROOT_DISK} (see the FAIL line above) -- the box would fall back to the AMI USB auto-entry that failed on cam2. Continuing to STEP 18 (the read-only fstab), then STEP 19 refuses Setup Complete. Inspect 'efibootmgr -v', delete the bad entry (efibootmgr -b <num> -B), recreate it and re-run (issue 1311).${NC}"
        fi
    else
        # The loader path has backslashes: double them so echo -e never turns \E into an ESC byte.
        echo -e "${YELLOW}  could not derive the root disk from findmnt (source='${EFI_ROOT_SRC}', disk='${EFI_ROOT_DISK}' is not a block device) -- NOT creating a UEFI entry blind. Create it by hand: efibootmgr -c -d <root-disk> -p 1 -L ${EFI_CAM_BOX_LABEL} -l '${EFI_CAM_BOX_LOADER//\\/\\\\}' (#1066 D6).${NC}"
        EFI_ENTRY_PROBLEM="root disk not derivable from findmnt"
    fi
fi


# =============================================================================
# STEP 18: Configure read-only root filesystem
# =============================================================================
echo ""
echo -e "${GREEN}[18/${TOTAL_STEPS}] Configuring read-only filesystem...${NC}"

# Get the root partition UUID
ROOT_UUID=$(findmnt -n -o UUID /)

# Backup original fstab -- IDEMPOTENCY GUARD (#450): only back up ONCE. An unconditional `cp`
# here clobbers /etc/fstab.bak with the ALREADY-REWRITTEN (ro+tmpfs) fstab on a re-run,
# permanently losing the true pre-provisioning original -- including the EFI entry this step
# reads back out of it, below.
if [ ! -f /etc/fstab.bak ]; then
    cp /etc/fstab /etc/fstab.bak
    echo "  Backed up original fstab to /etc/fstab.bak"
else
    echo "  /etc/fstab.bak already exists -- keeping the original backup (idempotent re-run)"
fi

# Create new fstab with read-only root and tmpfs mounts.
# The heredoc is UNQUOTED (it expands ROOT_UUID and the $(...) lines), so a backtick in its comment
# text is a command substitution: escape every one as \` (issue 1311 -- a bare `nofail` ran as a
# command and vanished from the written fstab).
# issue 808: the root line and every tmpfs line come from scripts/lib/ro-root.sh; the EFI line and the journal-partition line stay here, so the written fstab
# is byte-identical to before (tests/fixtures/ro_root_fstab_808/ is the golden).
[ -n "$ROOT_UUID" ] || fail "could not read the root filesystem UUID (findmnt -n -o UUID /) -- refusing to write an fstab without a root line"
cat > /etc/fstab << FSTABEOF
# Root filesystem - read-only for reliability
$(ro_root_root_line "$ROOT_UUID" ext4)

# EFI partition (if exists)
$(grep '/boot/efi' /etc/fstab.bak 2>/dev/null || echo "# No EFI partition")

# tmpfs mounts for writable directories
$(ro_root_tmpfs_line /tmp)
$(ro_root_tmpfs_line /var/log)
# #1309: persistent journal on the dedicated ext4 partition, mounted OVER the /var/log tmpfs (systemd
# orders /var/log first by path prefix). \`nofail\` -> a box WITHOUT the partition (an old box not yet
# reflashed via create-usb-linux.sh) still boots and journald simply falls back to a volatile journal
# on the tmpfs above. Emitted only when the labelled partition actually exists, so setup-device.sh on
# such an old box writes a harmless comment instead of an unmountable entry.
$(if blkid -L "$LOG_DIET_JOURNAL_PART_LABEL" >/dev/null 2>&1; then log_diet_journal_fstab_line; else echo "# no '$LOG_DIET_JOURNAL_PART_LABEL' partition on this box -- reflash via create-usb-linux.sh for a persistent journal (#1309)"; fi)
$(ro_root_tmpfs_line /var/tmp)
# #295: size /var/cache >=512M (uniformly across the fleet) so apt can never ENOSPC and leave a
# freshly-installed kernel without its initrd (a 100M /var/cache filled up and did exactly that).
$(ro_root_tmpfs_line /var/cache)
$(ro_root_tmpfs_line /var/spool)
FSTABEOF
# issue 1615: the boot partition's line above is the first setup's, from before its protection
/usr/local/sbin/power-cut install || fail "the boot partition's protection could not be written back to /etc/fstab (issue 1615)"

echo "  Root filesystem: read-only (ro)"
echo "  tmpfs mounts: /tmp, /var/log, /var/tmp, /var/cache, /var/spool"
echo "  To remount read-write: mount -o remount,rw /"

# =============================================================================
# #679: bound /var/log (the fixed 50MB tmpfs above) against runaway growth from ANY chatty
# logger. The stock logrotate config rotates ONLY on a weekly calendar with no `size` cap -- a
# chatty logger (dantesync's per-second [PTP] Drift line was the dominant driver) filled the whole
# tmpfs in ~4-5 days and crashed cam2's vcapture.service (2026-07-11, see scripts/lib/log-bound.sh
# for the full writeup). Idempotent full-file overwrite (same pattern as the fstab rewrite above) --
# safe to re-run on an already-hardened box.
# =============================================================================
mkdir -p "$(dirname "$LOG_BOUND_TIMER_DROPIN_PATH")"
log_bound_logrotate_config > "$LOG_BOUND_LOGROTATE_PATH"
log_bound_timer_dropin > "$LOG_BOUND_TIMER_DROPIN_PATH"
# issue 1394: that bound holds only if logrotate RUNS, and on the read-only root it could not: its
# state file /var/lib/logrotate/status is on the root, so every 15-min pass failed (exit 3) and left
# the box `degraded` (cam1/cam2/cam5, 8.10.2026). The drop-in keeps the state in /run -- the shared
# ro-root canon. The daemon-reload below loads it;
# verify-device.sh (ar) grades it byte-for-byte.
RO_ROOT_LOGROTATE_DROPIN="/etc/systemd/system/$(ro_root_logrotate_dropin_relpath)"
mkdir -p "$(dirname "$RO_ROOT_LOGROTATE_DROPIN")"
ro_root_logrotate_dropin_content > "$RO_ROOT_LOGROTATE_DROPIN"
systemctl daemon-reload
systemctl restart logrotate.timer
echo "  /var/log bound: ${LOG_BOUND_LOGROTATE_PATH} size cap ${LOG_BOUND_SIZE_CAP}, logrotate.timer every 15min (#679), logrotate state in $(ro_root_logrotate_state_file) (issue 1394)"

# =============================================================================
# #599: restore root to its original mode now that STEP 15-18 are done -- a no-op on a
# first-provisioning run (ro only takes effect on the next reboot via the fstab just written
# above); remounts back to ro on an in-place re-run that ensure_root_writable() had remounted rw.
# =============================================================================
restore_root_mode

# =============================================================================
# STEP 19: Final verification + summary
# =============================================================================
echo ""
echo -e "${GREEN}[19/${TOTAL_STEPS}] Verifying installation...${NC}"

# #450: NEVER print "Setup Complete!" on a half-configured box. Every failure path above already
# fails loud at the point of failure, but this box being the fleet's own NDI source is a
# legitimate NON-fatal branch in STEP 4 (it fetches from itself) -- so it alone can still reach
# here without libndi.so.6 actually present. This is the belt-and-braces final gate.
MISSING=""
[ -f /usr/local/bin/vcapture ] || MISSING="${MISSING}camera-box binary (/usr/local/bin/vcapture) "
[ -f /usr/lib/ndi/libndi.so.6 ] || MISSING="${MISSING}NDI library (/usr/lib/ndi/libndi.so.6) "
# Issue 1311: STEP 17d records (never aborts on) a cam-box UEFI entry it could not verify.
[ -z "${EFI_ENTRY_PROBLEM:-}" ] || MISSING="${MISSING}a verified '${EFI_CAM_BOX_LABEL}' UEFI entry (STEP 17d: ${EFI_ENTRY_PROBLEM}) "
# issue 808: the [bkshading-relay] sub-step records (never aborts on) a relay it could not provision.
[ -z "${RELAY_PROBLEM:-}" ] || MISSING="${MISSING}the bkshading relay ([bkshading-relay]: ${RELAY_PROBLEM}) "
if [ -n "$MISSING" ]; then
    fail "half-configured box -- missing: ${MISSING}-- refusing to report Setup Complete"
fi

echo -e "${GREEN}Setup Complete!${NC}"
echo "=========================================="
echo ""
echo "Configuration:"
echo "  Hostname:     $DEVICE_NAME"
echo "  IP Address:   $DEVICE_IP"
echo "  VBAN Stream:  $VBAN_STREAM"
echo "  Genlock FPS:  $CAMERA_GENLOCK_FPS"
echo "  NDI Name:     usb"
echo ""
echo "Optimizations applied:"
echo "  - GRUB timeout: 0s"
echo "  - Network wait: 5s"
echo "  - Power button: mute toggle (not shutdown)"
echo "  - Sleep/suspend: disabled"
echo "  - CPU governor: performance"
echo "  - CPU isolation: core 3 reserved + quieted (isolcpus=3 nohz_full=3 rcu_nocbs=3 irqaffinity=0-2) for the realtime grab [#289/#303]"
echo "  - Realtime pin: CPUAffinity=3 drop-in; NDI emit ${CAMERA_GENLOCK_FPS}fps (genlock.conf) [#289/#11/#451]"
echo "  - Network: optimized for streaming"
echo "  - Unnecessary services: disabled"
echo "  - Root filesystem: read-only (with tmpfs overlays)"
if [ "$DANTESYNC_INSTALLED" = true ]; then
    echo "  - Dante time sync: installed (PTP synchronization)"
fi
echo ""
echo -e "${YELLOW}Next steps:${NC}"
echo "  1. Apply network config: netplan apply"
echo "  2. Reboot: reboot"
echo ""
echo -e "${GREEN}After reboot, connect via: ssh root@${DEVICE_IP}${NC}"
