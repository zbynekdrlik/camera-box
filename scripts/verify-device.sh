#!/usr/bin/env bash
# shellcheck extended-analysis=false # issue 1395: dataflow over this file's sourced closure passed 1 GB RSS, see scripts/lib/shellcheck-pin.sh
#
# verify-device.sh -- POST-REBOOT runtime acceptance gate for a freshly-provisioned camera-box
# appliance (#454). This is the fourth and final phase of the unified provisioning method:
#
#   1. build USB    scripts/create-usb-linux.sh --target-disk /dev/sdX --yes   (#448)
#   2. boot + reach the box over SSH                                          (:22 up)
#   3. provision    sudo ./setup-device.sh NAME                               (#450, name-resolved)
#   4. ACCEPT       scripts/verify-device.sh NAME                             (#454, THIS script)
#
# Distinct from setup-device.sh's own STEP 19 -- that is an INSTALL-TIME (pre-reboot, still inside
# the live setup session) FILE-PRESENCE check ("is the binary/NDI .so on disk"). This script is a
# RUNTIME check: it runs AFTER the box has rebooted, connects fresh over SSH, and re-derives every
# fact from LIVE signals (systemd state, journald, `ls -la`, `avahi-browse`) -- never trusting the
# installer's own claim of success. The honest proof a fresh box is "identically built" to the
# fleet (#454's acceptance criterion).
#
# Composes ALREADY-TESTED signals instead of reinventing them:
#   - scripts/camera-set.sh          camera_resolve() -- NAME -> IP / CAMERA_GENLOCK_FPS (#24/#451)
#   - scripts/lib/ndi-alive.sh       emit_ok_grep_pattern() / fatal_grep_pattern() (#451)
#   - scripts/clock-offset-guard.sh  offset_us_from_journal() / offset_check() /
#                                    ptp_locked_from_journal() (#8)
#
# Usage:
#   scripts/verify-device.sh NAME
#   scripts/verify-device.sh --help
#
# NAME is resolved via scripts/camera-set.sh (cam1-6), case-insensitive (CAM5 / cam5 both work) --
# same convention as setup-device.sh (#450). An unknown name fails loud through camera-set.sh's own
# fail-closed `case` (never silently certifies the wrong box).
#
# Env:
#   SSH_USER          SSH user for the box (default: root)
#   CAM_PW            box root password (default: newlevel -- the fleet's standard dev password,
#                      same fallback used throughout scripts/deploy-fleet.sh, clock-offset-guard.sh,
#                      setup-device.sh; override via env for a box with a different password)
#   SSH_TIMEOUT       SSH connect timeout in seconds (default: 10)
#   CLOCK_GUARD_BOUND_US  dantesync clock-offset bound in microseconds (default: 2000, #8)
#   VERIFY_DEVICE_IP  dial the box at this IPv4 address instead of camera_resolve's (issue 1394:
#                      the Poprad camboxes, set by verify-fleet.sh --venue); the NAME drives every fact
#
# Checks (all must pass):
#   (a) camera-box --version is a valid, well-formed fleet version string
#   (b) systemctl is-active vcapture == active
#   (c) NDI sender is streaming (journalctl emit-fps / genlock-report line), no FATAL/panic
#   (d) dantesync running + logging (LIVENESS, #600) THEN PTP servo LOCKED + a FRESH clock offset
#       within bound (#550/#591 -- rejects a stale boot-step "[NTP] offset:" line; a fresh
#       out-of-bound offset is a hard desync FAIL). A died/hung daemon (journal not advancing vs
#       the box clock) hard-FAILs before the stale lock/offset content is ever trusted.
#   (e) genlock.conf drop-in present, CAMERA_BOX_GENLOCK_FPS matches camera-set.sh's per-cam value
#   (f) cpu-affinity.conf drop-in present (CPUAffinity=<isolated core>)
#   (g) /usr/lib/ndi/libndi.so.6 is a root-owned symlink chain to a root-owned regular file
#   (h) avahi mDNS NDI discovery sees this box's NDI source (avahi-browse -tp _ndi._tcp); none when ndi.output is off
#   (i) capture chroma metric reports "colour", not "grayscale" (#299 regression signal)
#   (j) root filesystem mounted read-only (#547 -- ro appliance)
#   (k) exactly ONE installed kernel, equal to the running one (#547; optional KERNEL_PIN match)
#   (l) fwupd purged (#547 -- it holds a write handle that blocks the ro remount)
#   (m) systemd-networkd-wait-online masked (#547 -- avoids the 120s boot stall)
#   (n) core-isolation kernel cmdline: isolcpus=3 + nohz_full=3 + rcu_nocbs=3 + irqaffinity=0-2 (#289/#303)
#   (o) NDI runtime pinned to the fleet version (NDI_VERSION_PIN, default 6.3.2 -- #132/#547)
#   (p) [REMOVED, #528] the per-box config.toml [display] / ExecStart --display acceptance check
#       no longer applies -- the HDMI cameraman preview is UNCONDITIONAL and fleet-wide (baked
#       into the binary's own default), not a per-box config a box could lose or drift from.
#   (q) WARNING only (never fails the gate): stale `.bak` cruft under /usr/lib/ndi or the systemd
#       drop-in dir (#453 -- inert leftovers from a manual NDI upgrade / a stale drop-in edit;
#       setup-device.sh self-heals this on the box's next provisioning pass)
#   (r) dantesync is the SOLE timesync authority -- NO competing timesync daemon (systemd-timesyncd
#       / chrony / ntp / ntpsec / openntpd) is INSTALLED (even masked), ACTIVE, or enabled (#591;
#       cam5/6 ran systemd-timesyncd alongside dantesync -> a real 5.28s clock desync)
#   (s) /var/log tmpfs is bounded against runaway growth -- /etc/logrotate.d/rsyslog has a `size`
#       cap AND a systemd timer drop-in checks far more often than the stock daily cadence (#679;
#       a chatty logger filled the fixed 50MB tmpfs in ~4-5 days and crashed cam2's
#       vcapture.service). SUPERSEDED by #762 once rsyslog is genuinely purged (the (u) check
#       below) -- /etc/logrotate.d/rsyslog is one of rsyslog's OWN conffiles and is removed with
#       it, so this check passes as "N/A, superseded" on a #762-hardened box instead of FAILing
#       on a file that can no longer exist
#   (t) `fuser` (psmisc) is installed -- a fresh cam2 clone had none at all, which false-FAILed
#       rig-mode.sh's #464 KMS-held check AND silently no-op'd recording-e2e.sh's capture-release
#       busy-wait (fuser exits 127 -> the wait's `while fuser ...` condition reads false
#       immediately, same as "already released") -- (#743)
#   (u) rsyslog is PURGED (not merely masked) AND journald has a RuntimeMaxUse=20M drop-in
#       (#762 -- rsyslog is redundant on this appliance, journald already captures everything;
#       a live cam1 incident showed a full /var/log tmpfs put rsyslogd into a write-error
#       feedback loop burning 42.8% CPU and starving the camera-box send path)
#   (v) cam2 ONLY: the PERMANENT devel-mode dual-QR painter (cam2-painter.service) is installed,
#       active, and genuinely painting (presenter-aware journal read, KMS-or-fbdev per #464) --
#       AND camera-box's own display thread is permanently disabled on this box so it can never
#       contest /dev/fb0 with the painter (#863)
#   (w) the installed /etc/udev/rules.d/99-camera-box.rules wires the video4linux "add" event to
#       the guarded helper script (never the fleet's old UNCONDITIONAL restart, #894) AND the LIVE
#       capture grabber's USB power/control currently reads "on" -- a box that silently drifted
#       back to `auto` (the #894 amplifying re-enumeration feedback loop) FAILS this check instead
#       of degrading invisibly. N/A (not a FAIL) when the box has no capture grabber fitted at all
#       (cam4, #828).
#   (x) ffmpeg is installed AND runs (`ffmpeg -version`) -- the #930 lipsync-test-mode runtime
#       dependency (scripts/lipsync-test-mode.sh); any box may take cam2's painter role, so this
#       is checked fleet-wide, never cam2-only.
#   (x2) mpv is installed AND runs (`mpv --version`) -- the #1187 lipsync-test-mode DRM/KMS
#       playback runtime (mpv --vo=drm replaced the legacy raw-fbdev ffmpeg write, issue 1176);
#       checked fleet-wide like (x), never cam2-only.
#   (y) vcapture.service has the ExecStartPre device-free bake-in (drop-in wired to the helper,
#       helper stops the stray E2E burn UNIT + pkills the burn, never the painter) so every start
#       frees /dev/video instead of crash-looping on "Device or resource busy" (#772).
#   (z) [REMOVED, issue 1342] the retired secondary 30fps NDI stream; the box publishes ONE output.
#   (aa) interkom audio bake-in (#782): /etc/asound.conf is the by-NAME form (CARD=HID, not the old
#       enumeration-time card NUMBER that dangles on re-enumeration), alsa-utils is installed, and
#       the live `amixer -c HID` Mic/PCM percents match this box's per-box table (cam1-4 75%/100%,
#       cam5-7 80%/100%). A re-provisioned box that drifts back to a dangling config or the CSCTEK
#       power-on gain (Mic 91%) FAILs.
#   (ab) RemoteOS MCP control-channel agent (#1066): remoteos-mcp.service (the linux-camN MCP surface
#       on :8092, provisioned by setup-device.sh STEP 17b) is ENABLED (reboot-survival) AND active
#       AND :8092 is listening. A fresh box that never provisioned the agent FAILs instead of coming
#       up with a dead MCP surface.
#   (ac) realtime-isolation drift (issue 899) -- WARNING ONLY (never fails the gate for now): reports
#       whether the kernel is PREEMPT_RT (defect 1 -- the fleet is not yet, informational) and whether
#       the xhci capture IRQ is routed OFF the isolated grab core on a stock kernel (defect 3 -- the
#       fix is in vstack:rig/core/src/affinity.rs and lands on the next fleet redeploy; a pre-899 box WARNs). The flip
#       to a hard FAIL is a follow-up gated on the redeploy (docs/runbooks/899-realtime-isolation.md).
#   (ad) provisioning netplan interface pin (#1155): the installed /etc/netplan/01-netcfg.yaml pins
#       the LAN stanza to `match: name: "enp*"` (the PCI NIC), never `driver: "*"` -- a driver
#       wildcard also claims a USB CDC-NCM camera link (bkshading, issue 808) and hands it the box
#       IP + a duplicate default route, making the box PTP-deaf (cam1 live incident 2026-08-20).
#       FAILs if the netplan still matches the driver wildcard OR if two interfaces carry the box IP.
#   (ae) NTP-client DSCP marking (dantesync issue 52): nftables installed, a dedicated
#       `table ip dantesync_dscp` OUTPUT-mangle rule marks outgoing NTP requests (udp dport 123)
#       with DSCP EF, and the dantesync-dscp.service oneshot that applies it at boot is enabled +
#       active. dantesync's rsntp Linux client cannot setsockopt(IP_TOS) on its own request socket,
#       so this provisioning rule is the ONLY thing marking the request direction; a box missing
#       nftables, the rule, or the oneshot FAILs (never a silent pass).
#   (ap) NDI egress pacing (issue 1242) -- HARD FAIL: the default-route interface carries the
#       issue-1387 tree: a `prio` root sending every priority to class 1:1, an `fq` under 1:1 with
#       maxrate / flow_limit / limit equal to scripts/lib/cambox-egress-pacing.sh's one declaration
#       (400mbit / 2000 / 20000), the JPEG XS class 1:2 (a pfifo) and the fw filter on its socket
#       mark (0x1387) -- the NDI flows paced, the JPEG XS flow at line rate; a pre-1387 root fq
#       FAILs -- AND what setup-device installed will run at the next
#       boot: the boot script is executable, starts with #!/bin/bash and equals what the lib
#       generates, the unit equals the checked-in systemd/ one (both compared on their functional
#       lines, comments and blank lines ignored), enabled (reboot survival) and not failed. A
#       hand-applied runtime qdisc alone FAILs: that is exactly the non-permanent state issue 1242
#       fixes. `active` is not required (setup-device.sh is enable-only and a cambox is never
#       rebooted remotely). Each FAIL names the fix that matches it (start / restart the unit, a
#       network problem, or a re-provision).
#   (af) v4l2-ctl (v4l-utils) is installed AND runnable (`v4l2-ctl --version`) -- issue 1213: the
#       tool is already in setup-device.sh STEP 16's apt-get line, but that line is guarded by
#       `2>/dev/null || true`, which silently swallows a per-box apt failure. cam3/cam4 were found
#       live missing it despite the script listing it -- exactly the diagnostic tool that proved
#       cam1's grabber innocent (issue 1198). Checked fleet-wide like (x)/(x2), never cam2-only.
#       FAILs loud, naming the missing package (v4l-utils) by name, never a silent measured zero.
#   (ag) ethtool is installed (`command -v ethtool`) -- issue 1240: also in setup-device.sh STEP
#       16's `|| true`-guarded apt-get line; dstack's NIC standard setter (issue 1577, graded by
#       (bd)) needs it -- cam3 ran for years with NO ethtool at all and the NIC tuning silently
#       never ran.
#       Checked fleet-wide like (x)/(x2)/(af), never cam2-only. FAILs loud, naming the missing
#       package (ethtool) by name, never a silent measured zero.
#   (ah) per-thread realtime policy (issue 899 defect 2) -- HARD FAIL: the appliance unit must set
#       NO process-wide CPUSchedulingPolicy (it forced EVERY thread onto SCHED_FIFO on the isolated
#       core -- 27 on cam1 -- instead of SCHED_OTHER), AND the live camera-box process must have only
#       a handful of SCHED_FIFO threads (the binary raises FIFO per-thread only on the capture+emit
#       hot path). FAILs if the policy is still in the unit, the live FIFO thread count exceeds the
#       small ceiling, OR a RUNNING process has ZERO FIFO threads (the per-thread raise silently
#       failed -- e.g. missing CAP_SYS_NICE); WARNs if the live count is unreadable (not running).
#   (ai) persistent journal effective (#1309) -- HARD FAIL: the journald drop-in carries
#       Storage=persistent + a bounded SystemMaxUse AND /var/log/journal is a real ext4 partition
#       (LABEL cambox-journal), not the volatile /var/log tmpfs -- so `journalctl -b -1` survives
#       the owner's emergency power-cycle and the next half-dead wedge is diagnosable. FAILs (with a
#       "reflash via create-usb-linux.sh" hint) on a box whose journal is still volatile.
#   (aj) on-box management-liveness self-heal (#1309) -- HARD FAIL: the generated
#       cambox-mgmt-selfcheck.sh exists+executable AND cambox-mgmt-selfcheck.timer is-enabled ==
#       enabled -- the local ssh-banner probe + restart-ssh/remoteos-mcp safety net the 2026-09-13
#       half-dead wedge had none of. FAILs if the script is missing or the timer is not enabled.
#   (ak) off-box remote logging effective (#1311) -- HARD FAIL: netconsole (cambox-netconsole.service
#       enabled+active + a live configfs target enabled=1 to the box's venue strih :514, issue 1394)
#       AND systemd-journal-upload (enabled, URL -> that sink, cursor --save-state on /run) -- so
#       the NEXT half-dead-stick death ships its kernel + journal messages off-box in real time,
#       instead of dying with the stick like the on-STICK #1309 journal does. FAILs fail-closed on any
#       missing/wrong facet. journal-upload's ACTIVE state is not gated (it depends on the venue strih sink,
#       provisioned by setup-strih step 16k); enabled + correct config is the cambox-side bar. A `failed`
#       netconsole is named with its systemd Result (issue 1394).
#   (ba) dsync PTP NIC (issue 1439) -- HARD FAIL: dsync's own /status names the box's LAN NIC (the ONE
#       enp* with a device link) as both ptp_interface_configured and ptp_interface, and the installed
#       dsync.service ExecStart carries --interface <that NIC> (scripts/lib/cambox-dsync-unit.sh over
#       the shared scripts/lib/dsync-iface.sh verdict); a live box is fixed by cambox-ro-units-apply.sh.
#   (ar) the read-only-root unit set (issue 1394) -- HARD FAIL: the logrotate drop-in (state in /run,
#        the ro-root canon) byte-for-byte AND loaded, logrotate.service's last Result success, the
#        four apt timers/services masked + inactive, and the cambox-netconsole unit byte-identical to
#        scripts/lib/remote-logging.sh (Restart=on-failure loaded) -- the four units that left every
#        cambox `degraded` on 8.10.2026. Graded by cambox_ro_units_verdict (scripts/lib/cambox-ro-units.sh,
#        the SAME lib scripts/cambox-ro-units-apply.sh fixes a live box with).
#   (am) bkshading-relay blast-radius + info logging (#1309) -- HARD FAIL on the box that RUNS the
#        relay: TasksMax <= 512 (fork/thread runaway can't starve the box pid space) AND a running
#        relay logs at info (zero journal lines while active = an old binary predating info-by-
#        default logging). A box without the relay = `na`; a disabled/inactive relay skips logging.
#   (an) NDI discovery receiver config (issues 1342, 1389) -- HARD FAIL: a cambox carries NO
#        networks.ips at all (ROZHODNUTÉ 5879261962: an mDNS-only receiver, so no discovery connection
#        in or out that libndi could abort camera-box on). /etc/ndi/ndi-config.v1.json, when present,
#        lists no IP (each listed one is named) and no networks.discovery and parses as JSON; a
#        vcapture.service.d/ndi-discovery.conf drop-in, when present, points NDI_CONFIG_DIR at /etc/ndi
#        (setup-device.sh STEP 7 and `ndi-discovery.sh --cambox-apply` remove both).
#   (bb) the camera's USB-C link (issue 1452, shading#6) -- HARD FAIL: /etc/systemd/network/
#        05-bkshading-camera.network byte-equals the shading contract's file, systemd-networkd is
#        enabled, and no enx* link carries a default route or DNS (the camera is never the box's way out).
#   (ao) bkshading relay provisioned (issue 808) -- HARD FAIL: the relay binary is executable and on
#        THIS box's shading pin (issue 1487; per box since issue 1452, scripts/shading-release-boxes.txt), the
#        installed bkshading-relay.service BYTE-matches the repo unit, /etc/bkshading/relay.env carries
#        CAMERA_BOX_CAPTURE_FPS=<int> + the issue-1431 registration (BKSHADING_REGISTER_URL =
#        http://strih.lan:8770/api/relays/register, BKSHADING_RELAY_ID = this camN), gphoto2 is installed,
#        AND the unit's enable-state matches the rig
#        mode (TEST: the relay roster -- the source box + cam2 -- disabled, every other box enabled;
#        EVENT: enabled). Mode = CAMERA_BOX_RIG_MODE=test|event, else read from cam2's painter state (a roster box
#        whose mode is unreadable FAILs). setup-device.sh's [bkshading-relay] sub-step provisions it;
#        the 24.9.2026 M.2 re-provisioning of cam1-4 came up with NO relay and nothing noticed.
#   (al) named `cam-box` UEFI boot entry (#1066 D6) -- HARD FAIL: `efibootmgr -v` reports a `cam-box`
#       entry with an HD() path to \EFI\BOOT\BOOTX64.EFI on the /boot/efi PARTUUID (never a
#       firmware-mangled VenHw() one, issue 1311) AND it is FIRST in BootOrder -- so the box boots its internal disk without depending on
#       the AMI USB auto-entry (which failed on cam2 after a warm reboot). setup-device.sh STEP 17d
#       creates it on the box; this proves it took effect post-reboot. FAILs (test-strictness) if the
#       entry is absent, not leading, or efibootmgr is unreadable/absent (a non-EFI box).
#   (aq) no GRUB menu and no countdown (#1394) -- HARD FAIL: the box's generated /boot/grub/grub.cfg
#        hides the menu (timeout_style=hidden) with timeout 0, AND its recordfail branch (the one every
#        boot after the first takes: only the masked grub-common clears the flag) sets timeout 0 --
#        graded by grub_fast_boot_cfg_verdict from the ONE lib scripts/lib/grub-fast-boot.sh that
#        create-usb-linux.sh / setup-device.sh STEP 10 apply. An unreadable or empty grub.cfg FAILs.
#   (as) the rig time zone (issue 1415) -- HARD FAIL: /etc/localtime is a symlink to the zoneinfo
#        file of Europe/Bratislava (scripts/lib/rig-timezone.sh, the ONE declaration setup-device.sh
#        STEP 1 + create-usb-linux.sh write). Read with readlink, never timedatectl (its read-back
#        lies on the read-only root). Etc/UTC, a copied file or an unreadable link FAILs.
#   (at) zram swap (issue 1428) -- HARD FAIL: systemd-zram-generator installed, the drop-in
#        /etc/systemd/zram-generator.conf.d/camera-box.conf byte-identical to scripts/lib/cambox-zram.sh,
#        an active /dev/zram* swap of at least 90 % of RAM, and no swap on anything else (only zram
#        is provisioned). Graded by cambox_zram_verdict from that ONE lib.
#   (au) housekeeping cpus (issue 1367) -- HARD FAIL: the systemd manager drop-in
#        /etc/systemd/system.conf.d/60-camera-box-housekeeping-cpus.conf byte-identical to
#        scripts/lib/cambox-housekeeping-cpus.sh (CPUAffinity = online - isolated - the reserved
#        capture-IRQ core) AND PID 1 running on exactly that set, so systemd's unit starts never land
#        on the capture-IRQ core. A box with no reserved IRQ core is OK with no drop-in. Also the
#        LOADED camera-box unit runs the IRQ split privileged (the irq-affinity drop-in), no other
#        device IRQ fired on the reserved core in a 2 s /proc/interrupts sample, and
#        /proc/irq/default_smp_affinity leaves the reserved core out. A missing fact FAILs.
#   (av) display GPU driven (issue 1446) -- HARD FAIL: every PCI display controller (class 0x03*)
#        has a kernel driver bound, read from /sys/bus/pci/devices with the running kernel and graded
#        by display_gpu_verdict (scripts/lib/display-gpu.sh). An N150 GPU (8086:46d4) on 6.8.0-142
#        has none, so its HDMI preview lights only when a monitor was on at power-on; the remedy is
#        the HWE kernel through scripts/rt-kernel-upgrade.sh. No controller or a cut read FAILs.
#   (be) tally light over USB (issue 1578) -- HARD FAIL: cambox-tally is the pinned tally release's
#       copy (issue 1599, scripts/tally-release.pin), enabled and active, the firmware dir the pin's
#       (scripts/lib/cambox-tally.sh). Issue 1606: + rig_contract.py and camera-box's read-only-root
#       drop-in by sha256, and its contract API on :9247 answers contract 2, a state and this camera's
#       machine (an OFF there is a WARN: the service's own state, dcontroller's switch).
#   (bf) the machine service (issue 1602) -- HARD FAIL: mediabox-status is the recorded CI build, its
#       unit this tree's, /etc/mediabox/machine.json + services.json what this camera's fact generates,
#       enabled + active, :8893/api/status answers contract 2 with this machine and lists every declared
#       service; and every unit of every service the fact DECLARES is installed (one row per gap).
#   (bg) who drives the HDMI (vstack issue 51) -- HARD FAIL: a camera that does not declare vdisplay carries
#       none of it; one that does runs the pinned build on its housekeeping cores, shows one NDI source, and
#       its running camera-box has no preview (scripts/lib/display-owner.sh: one owner per box).
#   (bk) the self-install (issue 1791) -- HARD FAIL on a camera of scripts/mediabox-install-boxes.txt
#   (bl) our own NDI library (issue 1791) -- HARD FAIL: /usr/lib/nstack/libnstack.so is the one of scripts/nstack-release.pin
#   (bh) the autofocus service (issue 1634) -- HARD FAIL on a camera scripts/autofocus-release.pin names
#       (no row on any other): binary + unit are the pin's by sha256, enabled + active, its on/off on the
#       persistent partition, and :8797/api/status names the pinned version. Its on/off is only shown.
#   (aw) fleet kernel line (issue 1446) -- HARD FAIL: linux-lowlatency-hwe-24.04 installed (dpkg
#        Status install|hold ok installed), the running kernel booted with preempt=full, and uname -r
#        = the image the installed linux-image-generic-hwe-24.04 meta depends on (issue 1598: on a
#        resolute box linux-lowlatency-7.0 / linux-image-generic-7.0, the box's own release from its
#        os-release through scripts/lib/appliance-release.sh; another release FAILs). Read in one ssh
#        gather and graded by rt_kernel_line_verdict (scripts/lib/rt-kernel-plan.sh, the ONE kernel
#        decision create-usb-linux.sh installs). A box off the line is moved by
#        scripts/rt-kernel-upgrade.sh --box <ip> (reboot-class, owner-approved per box), never by
#        setup-device.sh. A cut or unreadable read FAILs.
#   (ax) which strih this cambox follows (issue 1431) -- HARD FAIL: strih.lan, resolved ON the box
#        (getent ahostsv4, what the intercom, dantesync, the shading relay registration and the preview
#        use), is the STRIH_IP of a strih-role fact file (scripts/strih-boxes/*.env); the OK line names
#        the box. No answer, a stream box or any other address FAILs naming it (the router record decides
#        the venue at a joint event, scripts/lib/strih-follow.sh).
#   (ay) the JPEG XS link target (issue 1387) -- HARD FAIL: the target its venue declares (strih.lan,
#        issue 1569, + the camera's STRIH_JXS_CAMERAS port, or none) is the persistent drop-in
#        vcapture.service.d/jxs.conf, the LOADED unit environment and the RUNNING camera-box's
#        environ; a target on a camera its venue does not declare, and a runtime (/run) drop-in that
#        sets it, FAIL (scripts/lib/cambox-jxs-target.sh, whose --apply-program fixes a live box).
#        Issue 1553: the camera link's resend reserve its venue strih derives (CAMERA_BOX_JXS_RESEND_HOLD_MS
#        + _CAP) loaded and running, and the running camera-box's live `jxs send:` resend counters are
#        numbers (resend ON); `-` (off) or no live line FAILs a camera whose venue declares the resend.
#   (az) cameraman preview capped at 1080p (issue 1387) -- HARD FAIL: the running kernel's cmdline
#        carries video=1920x1080@60 (setup-device STEP 10) and fb0 is no larger than 1920x1080. A
#        monitor whose EDID prefers 4K60 otherwise reads "no signal"; no fb0 (no monitor at boot) is ok.
#   (ba) dsync grandmaster allowlist (issue 1553) -- HARD FAIL: /etc/dsync/config.json's
#        system.gm_allowlist is exactly [the camera's venue grandmaster] (STRIH_DANTE_GM of the venue's
#        NTP-master fact file: video-clock.lan, each router names its own; 22.11.2026 the PP cameras
#        carried the SNV name and locked to nothing).
#   (bc) the declared intercom mode (issue 1566) -- HARD FAIL: the camera's mode (CAMERA_INTERCOM_MODES
#        in scripts/camera-set.sh) is what runs: the mode drop-in, the loaded and the running camera-box
#        value, the intercom-cambox unit and the owners of the headset card and UDP 6980 (in-program:
#        camera-box alone, both, the unit absent or disabled; off: nothing; service: camera-box's own
#        intercom off, the unit enabled and running and its process alone on the card both ways and
#        the port, its program / unit / config the pinned ones (staged here from the pin), its
#        --version the pinned one, its config accepted, the loaded unit Nice=10 with no real-time
#        priority and DynamicUser, its cpus PID 1's housekeeping set, and its status page on
#        port 8793 healthy for this camera). A box that does not fit is read 3 times 3 s apart;
#        one fitting read passes, and each read is reported. So it FAILs when the in-program intercom
#        is not steadily running, a wait for the headset card or for DNS included. An unreadable fact FAILs, and a declared
#        TEST build is named. cam2 in the rig's TEST direct feed passes with its intercom stopped
#        (scripts/lib/cambox-intercom.sh).
#   (bd) dstack's NIC standard (issue 1577) -- HARD FAIL: the installed standard, checker and setter
#        carry the sha256 of scripts/dstack-nic-standard.pin, the cambox launcher and the udev add rule
#        are byte-identical to the repo's, and dstack's pinned checker exits 0 on the box with every
#        onboard port as --no-dante (EEE off, no forced pause, the Realtek entry). Its FAIL lines are the
#        detail (scripts/lib/nic-standard.sh).
#
# Exit: 0 iff every check passes. Non-zero if ANY check FAILs or is UNREADABLE (test-strictness --
# an unreachable/unreadable check is a FAIL, never a silent pass).

set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=scripts/lib/cli-log.sh
. "$HERE/lib/cli-log.sh"         # RED/GREEN/YELLOW/BLUE/NC + log()/info()/warn()/err() (#559/#568)
# shellcheck source=scripts/camera-set.sh
. "$HERE/camera-set.sh"          # camera_resolve() -- NAME -> IP / CAMERA_GENLOCK_FPS (#24/#451)
# shellcheck source=scripts/lib/ndi-alive.sh
. "$HERE/lib/ndi-alive.sh"       # emit_ok_grep_pattern() / fatal_grep_pattern() (#451)
# shellcheck source=scripts/lib/timesync-authority.sh
. "$HERE/lib/timesync-authority.sh"  # dpkg_status_installed/timesync_daemon_verdict/
                                      # timesync_authority_verdict (#591, shared with
                                      # drift-guard.sh's --check-imag facet since #596)
# shellcheck source=scripts/lib/log-bound.sh
. "$HERE/lib/log-bound.sh"       # log_bound_verdict/log_bound_gather_remote_snippet (#679)
# shellcheck source=scripts/lib/log-diet.sh
. "$HERE/lib/log-diet.sh"        # log_diet_provision_verdict/log_diet_gather_remote_snippet (#762)
                                 # + log_diet_journal_persistent_verdict (#1309, the (ai) check)
# shellcheck source=scripts/lib/mgmt-liveness.sh
. "$HERE/lib/mgmt-liveness.sh"   # MGMT_LIVENESS_* paths/unit name (#1309, the (aj) check)
# shellcheck source=scripts/lib/capture-rate-guard.sh
. "$HERE/lib/capture-rate-guard.sh"  # invocation-id-scoped journalctl builder (#694, shared
                                     # with deploy-fleet.sh + upgrade-fleet-ndi.sh)
# shellcheck source=scripts/lib/v4l2-neutral.sh
. "$HERE/lib/v4l2-neutral.sh"    # v4l2_neutral_resolve_node_cmd -- resolves the LIVE capture
                                 # node for the (w) power/control drift read (#894)
# shellcheck source=scripts/lib/udev-camera-box.sh
. "$HERE/lib/udev-camera-box.sh" # udev_camera_box_rule_is_burn_gated/
                                 # udev_camera_box_grabber_power_control_read_cmd/_from_output/
                                 # _power_control_is_on -- the (w) check (#894)
# shellcheck source=scripts/lib/camera-box-free-device.sh
. "$HERE/lib/camera-box-free-device.sh" # camera_box_free_device_dropin_wired/
                                        # camera_box_free_device_script_is_burn_scoped -- the (y)
                                        # ExecStartPre device-free bake-in check (#772)
# shellcheck source=scripts/lib/interkom-audio.sh
. "$HERE/lib/interkom-audio.sh"  # interkom_asound_by_name_count/interkom_amixer_pct/interkom_mic_pct/
                                 # interkom_pcm_pct -- the (aa) interkom-audio bake-in check (#782)
# clock-offset-guard.sh is sourced ONLY for its pure functions; its own
# `[ "${BASH_SOURCE[0]}" != "${0}" ]` guard skips clock-offset-guard.sh's own `main "$@"` flow.
# shellcheck source=scripts/clock-offset-guard.sh
. "$HERE/clock-offset-guard.sh"  # offset_us_from_journal/offset_check/ptp_locked_from_journal/
                                 # _short_iso_epoch/dantesync_offset_verdict/freshest_offset_us (#595)
# shellcheck source=scripts/lib/ndi-provision.sh
. "$HERE/lib/ndi-provision.sh"   # NDI_VERSION_PIN (#1066, single-sourced -- shared with
                                 # setup-device.sh STEP 4; the (o) check reads it below)
# shellcheck source=scripts/lib/dscp-nft.sh
. "$HERE/lib/dscp-nft.sh"        # dscp_nft_rule_present/dscp_nft_gather_remote_snippet/
                                 # dscp_nft_verdict -- the (ae) NTP-client DSCP nftables rule check
                                 # (dantesync issue 52; SAME source of truth as setup-device.sh /
                                 # create-usb-linux.sh)
# shellcheck source=scripts/lib/cambox-egress-pacing.sh
. "$HERE/lib/cambox-egress-pacing.sh"  # cambox_egress_pacing_gather_remote_snippet /
                                       # _provision_verdict -- the (ap) NDI egress pacing check
                                       # (issue 1242; SAME lib setup-device.sh installs it from)
# shellcheck source=scripts/lib/remote-logging.sh
# shellcheck source=scripts/lib/strih-follow.sh
. "$HERE/lib/strih-follow.sh"  # strih_follow_gather_remote_snippet/strih_follow_verdict -- the (ax) check (issue 1431)
# shellcheck source=scripts/lib/cambox-jxs-target.sh
. "$HERE/lib/cambox-jxs-target.sh"  # cambox_jxs_target/_gather_remote_snippet/_verdict -- the (ay) check (issue 1387)
# shellcheck source=scripts/lib/cambox-intercom.sh
. "$HERE/lib/cambox-intercom.sh"  # cambox_intercom_mode/_gather_remote_snippet/_verdict -- the (bc) check (issue 1566)
# shellcheck source=scripts/lib/cambox-intercom-release.sh
. "$HERE/lib/cambox-intercom-release.sh"  # cambox_intercom_test_note -- (bc) names a TEST build (issue 1566)
# shellcheck source=scripts/lib/nstack-release.sh
. "$HERE/lib/nstack-release.sh"  # nstack_grade_row -- the (bl) check (issue 1791)
# shellcheck source=scripts/lib/mediabox-install.sh
. "$HERE/lib/mediabox-install.sh"  # mediabox_install_gather_snippet / _grade_row -- the (bk) check (issue 1791)
# shellcheck source=scripts/lib/mediabox-status.sh
. "$HERE/lib/mediabox-status.sh"  # mediabox_status_gather_snippet / _rows -- the (bf) check (issue 1602)
# shellcheck source=scripts/lib/vdisplay-cambox.sh
. "$HERE/lib/vdisplay-cambox.sh"  # vdisplay_cambox_gather_snippet / _rows -- the (bg) check (vstack issue 51)
# shellcheck source=scripts/lib/cambox-tally.sh
. "$HERE/lib/cambox-tally.sh"  # cambox_tally_gather_snippet / cambox_tally_verdict -- the (be) check (issue 1578)
# shellcheck source=scripts/lib/cambox-autofocus.sh
. "$HERE/lib/cambox-autofocus.sh"  # autofocus_wanted / _gather_snippet / _verdict -- the (bh) check (issue 1634)
# shellcheck source=scripts/lib/nic-standard.sh
. "$HERE/lib/nic-standard.sh"  # nic_standard_gather_snippet / nic_standard_verdict -- the (bd) check (issue 1577)
# shellcheck source=scripts/lib/dantesync-fleet.sh
. "$HERE/lib/dantesync-fleet.sh"  # dantesync_fleet_camera_gm_host / _gm_allowlist_verdict -- the (ba) check (issue 1553)
# shellcheck source=scripts/lib/remote-logging.sh
. "$HERE/lib/remote-logging.sh"  # remote_log_gather_remote_snippet/remote_log_verdict -- the (ak)
                                 # off-box kernel(netconsole)+journal(upload) forensics check (#1311;
                                 # SAME source of truth as setup-device.sh / create-usb-linux.sh)
# shellcheck source=scripts/lib/cambox-ro-units.sh
. "$HERE/lib/cambox-ro-units.sh"  # cambox_ro_units_gather_remote_snippet/cambox_ro_units_verdict -- the (ar)
                                  # read-only-root unit set (issue 1394; the SAME ro-root canon setup-device writes)
# shellcheck source=scripts/lib/ndi-discovery.sh
. "$HERE/lib/ndi-discovery.sh"   # ndi_discovery_cambox_verdict + the gather/section helpers --
                                 # the (an) check: a cambox carries no networks.ips (issue 1389; the
                                 # SAME lib setup-device.sh STEP 7 strips the config with)
# shellcheck source=scripts/lib/bkshading-relay-provision.sh
. "$HERE/lib/bkshading-relay-provision.sh"  # the (ao) relay verdict + expected enable-state + gather
                                            # snippet (issue 808; SAME lib setup-device.sh installs with)
# shellcheck source=scripts/lib/rig-mode-state.sh
. "$HERE/lib/rig-mode-state.sh"  # rig_mode_state_probe_remote_snippet / rig_mode_from_painter_snapshot --
                                 # the (ao) check reads the rig mode off cam2 when CAMERA_BOX_RIG_MODE is unset
# shellcheck source=scripts/lib/efi-boot-entry.sh
. "$HERE/lib/efi-boot-entry.sh"  # efi_entry_verdict -- the (al) named cam-box UEFI entry check
                                 # (#1066 D6; SAME source of truth as setup-device.sh / create-usb-linux.sh)
# shellcheck source=scripts/lib/grub-fast-boot.sh
. "$HERE/lib/grub-fast-boot.sh"  # grub_fast_boot_cfg_verdict -- the (aq) no-menu, no-countdown GRUB check
                                 # (#1394; SAME lib create-usb-linux.sh / setup-device.sh STEP 10 apply)
# shellcheck source=scripts/lib/rig-timezone.sh
. "$HERE/lib/rig-timezone.sh"  # rig_timezone_gather_cmd / rig_timezone_verdict -- the (as) rig time-zone
                               # check (issue 1415; SAME lib setup-device.sh STEP 1 writes the zone with)
# shellcheck source=scripts/lib/cambox-housekeeping-cpus.sh
. "$HERE/lib/cambox-housekeeping-cpus.sh"  # cambox_hk_gather_remote_snippet / cambox_hk_verdict -- the (au)
                              # housekeeping-cpus check (issue 1367; SAME lib setup-device.sh writes with)
# shellcheck source=scripts/lib/display-gpu.sh
. "$HERE/lib/display-gpu.sh"  # display_gpu_gather_remote_snippet / display_gpu_verdict -- the (av)
                              # display-GPU-driven check (issue 1446)
# shellcheck source=scripts/lib/rt-kernel-plan.sh
. "$HERE/lib/rt-kernel-plan.sh"  # rt_kernel_line_gather_remote_snippet / rt_kernel_line_verdict -- the (aw)
                                 # fleet kernel line check (issue 1446; the ONE kernel decision
                                 # create-usb-linux.sh installs and rt-kernel-upgrade.sh plans)
# shellcheck source=scripts/lib/cambox-zram.sh
. "$HERE/lib/cambox-zram.sh"  # cambox_zram_gather_remote_snippet / cambox_zram_verdict -- the (at) zram
                              # swap check (issue 1428; SAME lib setup-device.sh / create-usb-linux.sh write with)
. "$HERE/lib/vcapture-cpu-weight.sh"  # issue 1629: vcapture_weight_gather_snippet / _verdict -- the (bi) check
# shellcheck source=scripts/lib/cambox-dsync-unit.sh
. "$HERE/lib/cambox-dsync-unit.sh"  # cambox_dsync_gather_remote_snippet / cambox_dsync_verify_verdict --
                                    # the (ba) dsync PTP NIC check (issue 1439; SAME lib setup-device STEP 17 writes with)

SSH_USER="${SSH_USER:-root}"
CAM_PW="${CAM_PW:-newlevel}"
SSH_TIMEOUT="${SSH_TIMEOUT:-10}"
DEVICE_CLOCK_BOUND_US="${CLOCK_GUARD_BOUND_US:-2000}"
# #837: max tolerated SPREAD (max-min) of the FRESH offset samples, in us -- the journal twin of
# the #836 HTTP spread check. Same 2000us default + DANTESYNC_STABILITY_US knob as the gate's
# GATE_STABILITY_US. A scattered-but-in-bound-median clock now FAILS instead of passing silently.
DEVICE_CLOCK_STABILITY_US="${DANTESYNC_STABILITY_US:-2000}"
# #550/#591: the freshest dantesync "[NTP] offset:" line must be no older than this many seconds
# behind the newest journal line, or the check treats it as STALE (never grading on an aged
# boot-step line -- the #550 bug). dantesync emits a [PTP] servo line every second and an
# [NTP] offset line on a ~30s cadence, so 300s is generous headroom that never false-fails a
# healthy box yet rejects the ~1h-old boot-step line that started #550.
DANTESYNC_OFFSET_FRESHNESS_S="${DANTESYNC_OFFSET_FRESHNESS_S:-300}"
# #600 (#591 review): dantesync LIVENESS bound. The (d) lock/offset checks grade the journal's
# CONTENT, but a died/hung dantesync leaves BOTH signals computed against a STALE journal and would
# PASS (the clock has been free-running/undisciplined the whole time). The dantesync journal must
# have advanced within this many seconds of the box's OWN wall clock, or the daemon is presumed
# hung / not logging. dantesync emits a [PTP] servo line ~1/s, so >60s without a new line means it
# has stopped. Overridable via env like the other bounds.
DANTESYNC_JOURNAL_MAX_AGE_S="${DANTESYNC_JOURNAL_MAX_AGE_S:-60}"
EXPECT_KERNEL="${KERNEL_PIN:-}"                 # optional: also require running kernel == this exact version
# NDI_VERSION_PIN is single-sourced from scripts/lib/ndi-provision.sh (sourced above, #1066) so the
# (o) check here and setup-device.sh STEP 4's download-fallback can never disagree on the pin. An
# env override still wins (the lib defaults `${NDI_VERSION_PIN:-6.3.2}`, #132/#547).

# =================================================================================================
# PURE functions (no network, no SSH -- unit-tested from tests/verify_device_pure_functions.rs by
# sourcing this file; the BASH_SOURCE guard below skips the live SSH flow when sourced. Same
# convention as scripts/setup-device.sh / scripts/clock-offset-guard.sh.)
# =================================================================================================

# --- (a) version -------------------------------------------------------------------------------

# version_is_valid_format V -> 0 iff V matches the fleet's MAJOR.MINOR.PATCH[-dev.N] shape: a
# release "1.8.0" (every version since issue 1476) or a historical dev build "1.7.0-dev.244".
version_is_valid_format() {
  # issue 1593: an optional `+<build>` (semver build metadata, `+g<commit>` or `+nogit`).
  grep -qE '^[0-9]+\.[0-9]+\.[0-9]+(-dev\.[0-9]+)?(\+[0-9A-Za-z]+)?$' <<<"$1"
}

# version_matches_expected ACTUAL EXPECTED -> 0 iff both are non-empty and identical.
version_matches_expected() {
  [ -n "$1" ] && [ -n "$2" ] && [ "$1" = "$2" ]
}

# --- (b) systemd service state -------------------------------------------------------------------

# active_state_is_active TEXT -> 0 iff TEXT (the trimmed `systemctl is-active` output) is exactly
# "active". Any other state (inactive/failed/activating/empty) is NOT active.
active_state_is_active() {
  [ "$(printf '%s' "$1" | tr -d '[:space:]')" = "active" ]
}

# --- (c) NDI emit + FATAL scan (reuses scripts/lib/ndi-alive.sh) -------------------------------

# ndi_emit_ok JOURNAL_TEXT -> 0 iff the camera-box journal shows the NDI capture->emit path alive
# (the shared emit_ok_grep_pattern() from ndi-alive.sh -- genlock decimation report / plain
# "Streaming: X fps" / generic sender-ready line).
ndi_emit_ok() {
  grep -qE "$(emit_ok_grep_pattern)" <<<"$1"
}

# ndi_journal_has_fatal JOURNAL_TEXT -> 0 iff the journal contains a crash signature (the shared
# fatal_grep_pattern() from ndi-alive.sh).
ndi_journal_has_fatal() {
  grep -qE "$(fatal_grep_pattern)" <<<"$1"
}

# --- (i) colour capture chroma metric (#299) ----------------------------------------------------

# chroma_state_from_journal JOURNAL_TEXT -> the LAST "capture chroma: ... -> (colour|grayscale...)"
# line from a camera-box journal dump ("" if none seen -- the #299 chroma sample is logged only
# after the first sample lands, so a very-fresh box may not show one yet).
chroma_state_from_journal() {
  printf '%s\n' "$1" | grep -oE 'capture chroma:.*-> (colour|grayscale[^"]*)' | tail -1 || true
}

# chroma_check STATE -> 0 iff STATE ends in "-> colour" (healthy); 2 if "-> grayscale..." (the
# #299 regression signal -- capture card delivering monochrome frames); 3 if STATE is empty
# (UNKNOWN -- no chroma sample seen yet; never treated as a silent pass); 4 if the picture is flat with
# no detail at all (issue 1441: the camera is off or its cable is out, there is no colour to judge).
chroma_check() {
  case "$1" in
    *'-> colour') return 0 ;;
    *'u_dev=0.0 v_dev=0.0 rough=0.'*'-> grayscale'*) return 4 ;;
    *'-> grayscale'*) return 2 ;;
    *) return 3 ;;
  esac
}

# --- (d) dantesync PTP-lock + offset (reuses scripts/clock-offset-guard.sh) --------------------

# dantesync_locked_ok JOURNAL_TEXT -> 0 iff the dantesync journal's most recent clock event is a
# PTP servo line (ptp_locked_from_journal() == "LOCKED"), never DEGRADED or UNKNOWN.
dantesync_locked_ok() {
  [ "$(ptp_locked_from_journal "$1")" = "LOCKED" ]
}

# _short_iso_epoch() and dantesync_offset_verdict() were ORIGINALLY defined here for #591/#600.
# They are now DEFINED in the sourced scripts/clock-offset-guard.sh (#595) so every caller of the
# freshness-aware offset check -- this script's own (d) check below, PLUS dantesync-gate.sh's #7
# precondition and clock-offset-painter-gate.sh's #326 sweep comparator, which were still exposed
# to the #550-class staleness bug -- shares ONE implementation instead of drifting copies. Behavior
# here is UNCHANGED: both functions are transitively available via the `. "$HERE/clock-offset-
# guard.sh"` source at the top of this file.

# --- (d) dantesync LIVENESS gate (#600 / #591 review) -----------------------------------------
# dantesync_locked_ok / dantesync_offset_verdict grade the journal's CONTENT, but a died or hung
# dantesync leaves both signals computed against a STALE journal and passes (#600): the clock has
# been free-running/undisciplined the whole time. These two helpers gate the CONTENT reads on the
# daemon actually running and logging -- a SEPARATE liveness concern, added AHEAD of them. They do
# NOT change dantesync_locked_ok / dantesync_offset_verdict (the freshness-vs-newest-line model is
# correct for grading the OFFSET).

# dantesync_service_active STATE -> 0 iff STATE (the trimmed `systemctl is-active dsync` output)
# is exactly "active". inactive / failed / activating / deactivating / "" -> non-zero. Catches the
# DIED case (a dead dantesync = the clock free-running with no discipline).
dantesync_service_active() {
  [ "$1" = active ]
}

# dantesync_journal_fresh JOURNAL BOX_NOW_EPOCH MAX_AGE_S -> echoes "fresh" | "stale". Extracts the
# epoch of the NEWEST `-o short-iso` timestamp line in JOURNAL (reusing _short_iso_epoch + the same
# iso_re as dantesync_offset_verdict) and compares it against BOX_NOW_EPOCH (the box's OWN wall
# clock, from `date +%s` on the box -- so the verifier host's clock never enters the comparison):
#   stale -- the newest line is absent/unparseable, OR BOX_NOW is empty/unparseable (fail-closed),
#            OR (BOX_NOW - newest_epoch) > MAX_AGE_S (the journal has stopped advancing vs the box's
#            own wall clock -> daemon hung / not logging).
#   fresh -- otherwise (incl. a NEGATIVE age: a box clock stepped BACKWARD is NOT stale here -- (r)
#            and the fresh-offset drift path catch a stepped clock; this helper only catches "not
#            advancing").
# Catches the HUNG-but-still-"active" case. JOURNAL must be gathered with `-o short-iso`.
dantesync_journal_fresh() {
  local journal="$1" box_now="$2" max_age="$3"
  local iso_re='[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}[+-][0-9]{2}:[0-9]{2}'
  local now_iso now_e
  # Fail-closed: BOX_NOW must be a clean non-negative integer epoch, or we cannot judge freshness.
  if [ -z "$box_now" ] || ! grep -qE '^[0-9]+$' <<<"$box_now"; then
    printf 'stale\n'; return 0
  fi
  now_iso="$(printf '%s\n' "$journal" | grep -oE "^$iso_re" | tail -1 || true)"
  now_e="$(_short_iso_epoch "$now_iso")"
  if [ -z "$now_e" ]; then
    printf 'stale\n'; return 0
  fi
  if [ "$((box_now - now_e))" -gt "$max_age" ]; then
    printf 'stale\n'
  else
    printf 'fresh\n'
  fi
}

# --- (r) single timesync authority: dantesync ONLY, no competing daemon (#591) -----------------
# The rig's clock master is dantesync (PTP/NTP). A minimalist cambox/imag appliance must run NO
# other timesync daemon -- cam5/cam6 shipped with systemd-timesyncd active ALONGSIDE dantesync,
# causing a real 5.28-second clock desync ([NTP] offset:-5280959us) invisible to weeks of "passing"
# verification. This gate makes a 2nd authority impossible to ship: a competing daemon that is
# INSTALLED (even masked), ACTIVE, or merely enabled/unmasked is a hard FAIL. dantesync is the ONE
# authority that must be present; it is deliberately NOT in the competing set.
#
# dpkg_status_installed() / timesync_enabled_state_neutral() / timesync_daemon_verdict() /
# timesync_authority_verdict() now live in scripts/lib/timesync-authority.sh (#596) -- extracted so
# scripts/drift-guard.sh's --check-imag facet (imag-nb) can share the EXACT same verdict instead of
# duplicating it (mirrors the #595 precedent of moving the offset-verdict pair into
# scripts/clock-offset-guard.sh for the SAME reason). Sourced above; transitively available here.

# --- (e) genlock.conf drop-in --------------------------------------------------------------------

# genlock_dropin_fps TEXT -> the numeric value of CAMERA_BOX_GENLOCK_FPS in TEXT (the contents of
# the vcapture.service.d/genlock.conf drop-in), "" if absent. `|| true` (per the #458 footgun:
# a `grep`-into-`tail`-into-`cut` pipeline with no match fails under pipefail even though `tail`/
# `cut` both succeed on empty input) -- a bare bareword-assignment caller (`X="$(genlock_dropin_fps
# ...)"`, as the live flow below does) must NEVER abort the whole script on a merely-missing value.
genlock_dropin_fps() {
  printf '%s\n' "$1" | grep -oE 'CAMERA_BOX_GENLOCK_FPS=[0-9]+' | tail -1 | cut -d= -f2 || true
}

# genlock_fps_matches ACTUAL EXPECTED -> 0 iff both non-empty and identical.
genlock_fps_matches() {
  [ -n "$1" ] && [ -n "$2" ] && [ "$1" = "$2" ]
}

# --- (f) cpu-affinity.conf drop-in ----------------------------------------------------------------

# cpu_affinity_dropin_value TEXT -> the numeric value of CPUAffinity in TEXT (the contents of the
# vcapture.service.d/cpu-affinity.conf drop-in), "" if absent (#289). `|| true` -- same #458
# footgun as genlock_dropin_fps above (a bare-assignment caller must never abort on a merely-
# missing value).
cpu_affinity_dropin_value() {
  printf '%s\n' "$1" | grep -oE 'CPUAffinity=[0-9]+' | tail -1 | cut -d= -f2 || true
}

# --- (g) libndi root-owned symlink chain --------------------------------------------------------

# ndi_symlink_target TEXT -> echoes the resolved target filename of the `libndi.so.6` entry in
# TEXT (an `ls -la /usr/lib/ndi` listing) IFF it is a SYMLINK owned root:root; prints nothing
# (empty) otherwise. Matches the EXACT filename field (avoids a substring false-match against
# `libndi.so` or `libndi.so.6.3.2.0`).
ndi_symlink_target() {
  awk '
    $0 ~ /->/ {
      n = split($0, f, " ")
      if (n < 9) next
      if (substr(f[1], 1, 1) != "l") next
      if (f[9] != "libndi.so.6") next
      if (f[3] != "root" || f[4] != "root") next
      idx = index($0, "-> ")
      if (idx == 0) next
      print substr($0, idx + 3)
      exit 0
    }
  ' <<< "$1"
}

# ndi_regular_file_root_owned TEXT NAME -> 0 iff TEXT (an `ls -la` listing) has a line whose exact
# filename field is NAME, is a REGULAR file (mode starts with "-"), and is owned root:root.
ndi_regular_file_root_owned() {
  local text="$1" name="$2"
  awk -v want="$name" '
    {
      n = split($0, f, " ")
      if (n < 9) next
      if (f[9] != want) next
      if (substr(f[1], 1, 1) != "-") next
      if (f[3] == "root" && f[4] == "root") { found = 1 }
    }
    END { exit(found ? 0 : 1) }
  ' <<< "$text"
}

# ndi_symlink_chain_ok TEXT -> 0 iff /usr/lib/ndi/libndi.so.6 is a root-owned SYMLINK pointing at a
# root-owned REGULAR file -- the canonical fleet layout. The #445 cam3-outlier layout (real files,
# user-owned -- its manual NDI upgrade never fit the fleet script) FAILS this by design: the
# acceptance gate certifies the CANONICAL build, not cam3's drift.
ndi_symlink_chain_ok() {
  local text="$1" target
  target="$(ndi_symlink_target "$text")"
  [ -n "$target" ] || return 1
  ndi_regular_file_root_owned "$text" "$target"
}

# --- (h) avahi mDNS NDI discovery -----------------------------------------------------------------

# avahi_ndi_discoverable TEXT [WANT] -> 0 iff TEXT (an `avahi-browse -tp _ndi._tcp` dump) shows at
# least one NDI service record (a `+` found or `=` resolved parseable line referencing
# `_ndi._tcp`); when WANT is given, at least one such record must also contain WANT (e.g. "CAM5").
avahi_ndi_discoverable() {
  local text="$1" want="${2:-}" matches
  matches="$(printf '%s\n' "$text" | grep -E '^[+=]' | grep -F '_ndi._tcp' || true)"
  [ -n "$matches" ] || return 1
  [ -z "$want" ] && return 0
  grep -qF "$want" <<<"$matches"
}

# ndi_source_verdict STATUS TEXT NAME -> issue 1599: `off` / `still-there` for a camera whose own status
# (vcapture's /api/status) says `ndi_output: false`, `seen` / `missing` for every other one, also when
# the status says nothing (vcapture before 2.1.0).
ndi_source_verdict() {
  local seen=no
  avahi_ndi_discoverable "$2" "$3" && seen=yes
  if grep -qE '"ndi_output"[[:space:]]*:[[:space:]]*false' <<<"$1"; then
    [ "$seen" = no ] && echo off || echo still-there
  else
    [ "$seen" = yes ] && echo seen || echo missing
  fi
}

# --- (j)-(o) fleet-uniformity invariants (#547) -------------------------------------------------
# Every cambox must be IDENTICAL: read-only root, exactly ONE pinned kernel, fwupd purged,
# systemd-networkd-wait-online masked, the #289/#303 core-isolation cmdline, and the pinned NDI
# runtime. These pure decision functions are unit-tested; the live flow below feeds them real
# post-reboot signals gathered over SSH.

# root_mount_is_readonly OPTS -> 0 iff the FIRST comma-token of a mount-options string is exactly
# "ro" (the kernel always emits ro/rw first). Substring-safe: a rw mount carrying
# "errors=remount-ro" is correctly NOT read as read-only.
root_mount_is_readonly() {
  case "$1" in
    ro | ro,*) return 0 ;;
    *) return 1 ;;
  esac
}

# kernels_uniform_ok BOOT_LS RUNNING -> 0 iff BOOT_LS (an `ls -1 /boot/vmlinuz-*` dump) lists
# EXACTLY ONE installed kernel AND its version equals RUNNING (`uname -r`). Two kernels (the cam4
# drift) or a running/installed mismatch FAILs.
kernels_uniform_ok() {
  local boot_ls="$1" running="$2" count ver
  [ -n "$running" ] || return 1
  count="$(printf '%s\n' "$boot_ls" | grep -c 'vmlinuz-' || true)"
  [ "$count" = "1" ] || return 1
  ver="$(printf '%s\n' "$boot_ls" | grep -oE 'vmlinuz-.*' | head -1 | sed 's#.*vmlinuz-##')"
  [ "$ver" = "$running" ]
}

# fwupd_absent STATE -> 0 iff STATE (trimmed `systemctl is-enabled fwupd` output, or "not-found"
# when the unit/package is gone) shows fwupd is NOT installed. The fleet PURGES fwupd (it held a
# write handle that blocked the ro remount); a unit still present in ANY state (enabled/static/
# disabled/masked) FAILs -- "masked but installed" is not identical to "purged".
fwupd_absent() {
  case "$(printf '%s' "$1" | tr -d '[:space:]')" in
    '' | not-found) return 0 ;;
    *) return 1 ;;
  esac
}

# fwupd_verdict RC STATE -> echoes "unreadable" | "ok" | "present". Guards the false-green unique to
# (l): fwupd_absent treats an EMPTY state as "purged" (pass), but a transient ssh failure on the (l)
# call ALSO yields empty stdout -- so an rc!=0 (unreadable) MUST be a FAIL (the file's
# "unreachable = FAIL, never a silent pass" contract), NOT read as purged. (l) is the only new check
# whose empty value means pass -- (j)/(k)/(m)/(n)/(o) fail-safe on empty -- so only it needs this.
fwupd_verdict() {
  if [ "$1" -ne 0 ] 2>/dev/null; then
    printf 'unreadable\n'
  elif fwupd_absent "$2"; then
    printf 'ok\n'
  else
    printf 'present\n'
  fi
}

# waitonline_masked STATE -> 0 iff STATE (trimmed `systemctl is-enabled
# systemd-networkd-wait-online`) is exactly "masked". The fleet MASKS it -- unmasked it timed out
# 120s and delayed network-online.target, starting camera-box ~123s late (cam3). Any other state
# FAILs.
waitonline_masked() {
  [ "$(printf '%s' "$1" | tr -d '[:space:]')" = "masked" ]
}

# cmdline_has_isolation CMDLINE -> 0 iff /proc/cmdline carries ALL of the core-isolation flags
# isolcpus=3 (#289) + nohz_full=3 + rcu_nocbs=3 + irqaffinity=0-2 (#303), each as a whole
# space-delimited token (so nohz_full=3 never matches nohz_full=30).
cmdline_has_isolation() {
  local cmdline="$1" tok
  for tok in 'isolcpus=3' 'nohz_full=3' 'rcu_nocbs=3' 'irqaffinity=0-2'; do
    grep -qE "[[:space:]]${tok}[[:space:]]" <<<" $cmdline " || return 1
  done
  return 0
}

# preview_cap_verdict CMDLINE FB_VIRTUAL_SIZE -> ok | no-flag | too-big:<W>x<H> | unreadable:<fb> (issue 1387).
# CMDLINE must carry video=1920x1080@60 as a whole token; FB_VIRTUAL_SIZE is /sys/class/graphics/fb0/
# virtual_size ("W,H"), empty when the box has no fbdev surface (no monitor at boot), which is ok.
preview_cap_verdict() {
  local cmdline="${1-}" fb="${2-}" w h
  cmdline="${cmdline//[[:space:]]/ }"   # one line: /proc/cmdline ends in a newline
  if ! grep -qE '[[:space:]]video=1920x1080@60[[:space:]]' <<<" $cmdline "; then
    echo no-flag
    return 0
  fi
  fb="${fb//[[:space:]]/}"
  [ -n "$fb" ] || { echo ok; return 0; }
  w="${fb%%,*}"
  h="${fb#*,}"
  case "$w" in ''|*[!0123456789]*) echo "unreadable:$fb"; return 0 ;; esac
  case "$h" in ''|*[!0123456789]*) echo "unreadable:$fb"; return 0 ;; esac
  if [ "$w" -gt 1920 ] || [ "$h" -gt 1080 ]; then
    echo "too-big:${w}x${h}"
  else
    echo ok
  fi
}

# cpulist_contains LIST CORE -> 0 iff CORE is a member of the Linux cpulist LIST (the kernel
# "0-2" / "0,1,2" / "3" comma+range format that /proc/irq/<n>/smp_affinity_list renders). issue 899.
cpulist_contains() {
  local list="$1" want="$2" part a b n
  local -a _parts
  [ -n "$want" ] || return 1
  IFS=',' read -ra _parts <<< "$list" || true
  for part in "${_parts[@]}"; do
    part="${part//[[:space:]]/}"
    case "$part" in
      *-*) a="${part%%-*}"; b="${part##*-}"
           case "$a" in ''|*[!0-9]*) continue ;; esac
           case "$b" in ''|*[!0-9]*) continue ;; esac
           for ((n = a; n <= b; n++)); do [ "$n" = "$want" ] && return 0; done ;;
      *)   [ "$part" = "$want" ] && return 0 ;;
    esac
  done
  return 1
}

# cpulist_max LIST -> the highest core index in the Linux cpulist LIST (the isolated capture core;
# the fleet's isolcpus=3 renders "3", a future "2-3" -> 3), "" if LIST carries no number. issue 899.
cpulist_max() {
  local list="$1" part n max=""
  local -a _parts
  IFS=',' read -ra _parts <<< "$list" || true
  for part in "${_parts[@]}"; do
    part="${part//[[:space:]]/}"
    case "$part" in *-*) n="${part##*-}" ;; *) n="$part" ;; esac
    case "$n" in ''|*[!0-9]*) continue ;; esac
    if [ -z "$max" ] || [ "$n" -gt "$max" ]; then max="$n"; fi
  done
  printf '%s' "$max"
}

# rt_irq_placement_verdict RT IRQ_LIST CAPTURE_CORE -> echoes a verdict token (issue 899 defect 3):
#   RT=1  (PREEMPT_RT kernel): the IRQ handler is a schedulable thread below the grab priority, so
#         co-locating it on the isolated core is the #289 intent.
#   RT!=1 (stock kernel): the non-preemptible hardirq handler MUST run OFF the grab core.
# Tokens: "no-irq" (no capture IRQ / core to grade -> WARN), "ok-off-grab"/"ok-on-grab" (correct for
# the kernel), "drift-on-grab" (non-RT but the IRQ shares the grab core -> the defect-3 state),
# "rt-off-grab" (RT but the IRQ is not co-located -> the RT optimization is not being applied).
rt_irq_placement_verdict() {
  local rt="$1" list="$2" core="$3"
  { [ -n "$list" ] && [ -n "$core" ]; } || { printf 'no-irq'; return 0; }
  if cpulist_contains "$list" "$core"; then
    if [ "$rt" = "1" ]; then printf 'ok-on-grab'; else printf 'drift-on-grab'; fi
  else
    if [ "$rt" = "1" ]; then printf 'rt-off-grab'; else printf 'ok-off-grab'; fi
  fi
}

# rt_fifo_thread_ceiling -> the max acceptable number of SCHED_FIFO threads on the live
# camera-box process (issue 899 defect 2). Production runs exactly ONE FIFO thread (the
# capture+emit hot path); this generous ceiling exists only to catch the pre-899 process-wide
# `CPUSchedulingPolicy=fifo` regression, which put ~27 threads FIFO on the isolated core -- it
# is NOT an exact-count pin (a probe/E2E burn adds one more emit thread, but the acceptance
# gate runs against the production vcapture.service, never a burn unit).
rt_fifo_thread_ceiling() { printf '4'; }
# rt_hot_fifo_count < `ps -L -o class=,rtprio=` -> the FIFO threads above priority 10 (issue 1441). vcapture
# runs its JPEG XS threads at FIFO 5 on purpose, under the capture (90) and the sender (45).
rt_hot_fifo_count() { awk '$1=="FF" && $2>10 {n++} END{print n+0}'; }

# --- (am) bkshading-relay blast-radius ceiling + info logging (#1309) — pure verdict -------------
# relay_tasksmax_within_ceiling RAW CEIL -> yes|no. RAW is `systemctl show -p TasksMax --value`
# output (a plain integer, `infinity`, or empty). `infinity`/empty/non-numeric/over-ceiling = no.
relay_tasksmax_within_ceiling() {
  case "$1" in
    '' | infinity | *[!0-9]*) printf 'no' ;;
    *) if [ "$1" -le "$2" ]; then printf 'yes'; else printf 'no'; fi ;;
  esac
}

# relay_blast_radius_verdict PRESENT TASKSMAX ACTIVE INFO_LINES CEIL -> na | ok | FAIL: <reason>
#   PRESENT (yes|no): whether bkshading-relay.service exists on the box. no -> `na` (not every
#     cambox provisions the relay; never a fail).
#   TASKSMAX: the unit's TasksMax (must be <= CEIL, #1309 blast-radius; infinity/unset -> FAIL).
#   ACTIVE (active|...): only when active do we require info logging (a disabled/inactive relay --
#     the TEST-mode default -- legitimately emits nothing this boot).
#   INFO_LINES: count of bkshading-relay journal lines this boot (0 while active -> FAIL: a running
#     relay that logs nothing is the exact 2026-09-15 symptom -- a deployed binary predating
#     info-by-default logging, a "crash after two SETs" undiagnosable).
relay_blast_radius_verdict() {
  local present="$1" tm="$2" active="$3" lines="$4" ceil="$5"
  [ "$present" = yes ] || { printf 'na'; return; }
  if [ "$(relay_tasksmax_within_ceiling "$tm" "$ceil")" != yes ]; then
    printf 'FAIL: TasksMax=%s exceeds %s (a relay fork/thread runaway could starve the box pid space -> the #1309 half-dead wedge)' "${tm:-<unset>}" "$ceil"
    return
  fi
  case "$lines" in '' | *[!0-9]*) lines=0 ;; esac
  if [ "$active" = active ] && [ "$lines" -eq 0 ]; then
    printf 'FAIL: bkshading-relay is active but emits ZERO info journal lines this boot (deployed binary predates info-by-default logging; a "crash after two SETs" would be undiagnosable) -- redeploy the relay'
    return
  fi
  printf 'ok'
}
RELAY_TASKSMAX_CEILING="${RELAY_TASKSMAX_CEILING:-512}"

# rt_thread_policy_verdict HAS_PROCESS_WIDE_FIFO FIFO_THREAD_COUNT CEILING -> a verdict token
# for the issue-899-defect-2 per-thread realtime policy. Inputs:
#   HAS_PROCESS_WIDE_FIFO -- "1" if the deployed unit still carries a process-wide
#     CPUSchedulingPolicy directive (the defect), "0" if it was dropped (the fix).
#   FIFO_THREAD_COUNT -- number of SCHED_FIFO threads on the live camera-box process (ps
#     class == FF); "" when the process was not found (camera-box not running).
#   CEILING -- the max acceptable FIFO thread count (rt_fifo_thread_ceiling).
# Tokens: "unit-has-process-wide-fifo" (config still wrong -- FAIL, independent of the count),
# "too-many-fifo-threads:<n>" (unit clean but the live process has > CEILING FIFO threads, so
# the process-wide policy is still in effect -- FAIL), "no-fifo-thread" (unit clean and the
# process IS running but has ZERO SCHED_FIFO threads -- the binary's per-thread raise silently
# failed, e.g. CAP_SYS_NICE missing, so the grab lost its realtime priority -- FAIL: this is the
# floor that keeps the ceiling-only check from greenlighting a silent no-op, issue 899 review),
# "ok" (unit clean AND 1 <= count <= ceiling), "ok-config-only" (unit clean but the live count is
# unreadable / EMPTY, e.g. camera-box not running -- WARN, another check owns liveness),
# "unknown" (a malformed input -- WARN). NOTE the count="" (not running) vs count="0" (running,
# 0 FIFO) distinction is load-bearing: the caller sets fifo="" ONLY when no pid was found.
rt_thread_policy_verdict() {
  local has="$1" count="$2" ceiling="$3"
  case "$has" in
    1) printf 'unit-has-process-wide-fifo'; return 0 ;;
    0) : ;;
    *) printf 'unknown'; return 0 ;;
  esac
  case "$ceiling" in ''|*[!0-9]*) printf 'unknown'; return 0 ;; esac
  case "$count" in ''|*[!0-9]*) printf 'ok-config-only'; return 0 ;; esac
  if [ "$count" = "0" ]; then printf 'no-fifo-thread'; return 0; fi
  if [ "$count" -gt "$ceiling" ]; then printf 'too-many-fifo-threads:%s' "$count"; return 0; fi
  printf 'ok'
}

# ndi_symlink_version LS_TEXT -> the version portion of the libndi.so.6 symlink target in an
# `ls -la /usr/lib/ndi` listing (e.g. "6.3.2.0" from "libndi.so.6 -> libndi.so.6.3.2.0"), "" if
# the target is not resolvable. Builds on ndi_symlink_target (the root-owned symlink check).
ndi_symlink_version() {
  local target
  target="$(ndi_symlink_target "$1")"
  [ -n "$target" ] || return 0
  printf '%s\n' "${target#libndi.so.}"
}

# ndi_version_matches ACTUAL PIN -> 0 iff ACTUAL equals PIN or begins "PIN." (so the fleet pin
# "6.3.2" accepts both the 3-part soname "6.3.2" and the 4-part SDK string "6.3.2.0", but never
# "6.2.1" or the deceptive "6.3.20").
ndi_version_matches() {
  [ -n "$1" ] && [ -n "$2" ] || return 1
  case "$1" in
    "$2" | "$2".*) return 0 ;;
    *) return 1 ;;
  esac
}

# --- (q) .bak cruft drift -- WARNING only, never a FAIL (#453) ----------------------------------
# Inert `.bak` backups left behind by a manual NDI upgrade (fleet cam1/cam2/cam4:
# /usr/lib/ndi/libndi.so.6*.bak) or a stale drop-in edit (cam1:
# vcapture.service.d/genlock.conf.bak-30) are DEAD files -- ldconfig/systemd never load them --
# so they are drift to surface, not a functional defect. setup-device.sh's cleanup_bak_cruft
# (#453) makes a fresh/re-provisioned box self-heal; this check makes the drift visible on boxes
# provisioned BEFORE that fix landed, without failing their acceptance gate for something with
# zero functional impact.

# --- (ad) provisioning netplan interface pin -- no USB-camera-link IP theft (#1155) --------------

# netplan_driver_wildcard_count TEXT -> COUNT of `driver: "*"` LAN-match lines in the installed
# netplan TEXT (the #1155 regression signature that also claims a USB CDC-NCM camera link and hands
# it the box IP + a duplicate default route). "0" iff the LAN stanza is correctly pinned to
# `match: name: "enp*"`. Tolerates double-quoted / single-quoted / bare `*` and surrounding
# whitespace. `grep -c` (NEVER -q: -q's early pipe-close can SIGPIPE the upstream printf and, under
# pipefail, return non-zero even on a real match) + `|| true` (grep -c exits 1 with a printed "0"
# on no match; the bare-substitution caller must never abort).
netplan_driver_wildcard_count() {
  printf '%s\n' "$1" | grep -cE '^[[:space:]]*driver:[[:space:]]*["'\'']?\*["'\'']?[[:space:]]*$' || true
}

# interfaces_sharing_ip IPBRIEF BOXIP -> COUNT of DISTINCT interfaces in IPBRIEF (an `ip -br addr`
# dump) whose address column carries "BOXIP/" -- i.e. how many links hold the box's LAN IP. "0"
# iff none (empty/unreachable input included), "1" on a healthy box, ">=2" when a USB camera link
# has stolen the box IP alongside the real NIC (the live #1155 signature). The trailing "/" makes
# it a CIDR-anchored fixed-string match via awk index() (regex-free, so a `.` is literal and
# .61 never substring-matches .610, and an IPv6 column never false-matches an IPv4 dotted form).
# `grep -c .` (SIGPIPE-safe, reads all input) + `|| true` (exits 1 with "0" on empty).
interfaces_sharing_ip() {
  printf '%s\n' "$1" | awk -v ip="$2/" 'index($0, ip){print $1}' | sort -u | grep -c . || true
}

# bak_cruft_names LS_TEXT -> newline-separated list of `.bak` / `.bak-*`-suffixed entry names
# found in LS_TEXT (an `ls -la DIR` or `ls -1 DIR` dump). Empty output means no cruft. Handles
# both an `ls -1` dump (one bare name per line) and an `ls -la` dump (permission/owner rows,
# symlinks rendered "name -> target") by taking the LAST whitespace-separated token before any
# " -> " and matching the suffix on that -- so a live symlink's OWN name is checked, never its
# target.
bak_cruft_names() {
  printf '%s\n' "$1" | awk '
    { line = $0; sub(/ -> .*/, "", line); n = split(line, f, /[ \t]+/); name = f[n];
      if (name ~ /\.bak(-.*)?$/) print name }
  '
}

# bak_cruft_report NDI_LS DROPIN_LS -> newline-separated list combining any .bak cruft found in
# the NDI dir listing (NDI_LS) and the systemd drop-in dir listing (DROPIN_LS), each prefixed with
# its real absolute path so the report names WHERE the cruft is. Empty output == clean.
#
# Uses `sed` (not a `while read` loop) to prefix each name -- a `while read` loop's exit status is
# the exit status of its OWN final (EOF-failing) `read`, which would trip `set -e` at the call
# site on the empty-input (clean) case; `sed` on empty input is a trivially-successful no-op, and
# the explicit `return 0` makes this pure formatting helper never itself fail.
bak_cruft_report() {
  local ndi_ls="$1" dropin_ls="$2"
  bak_cruft_names "$ndi_ls" | sed 's#^#/usr/lib/ndi/#'
  bak_cruft_names "$dropin_ls" | sed 's#^#/etc/systemd/system/vcapture.service.d/#'
  return 0
}

# --- source-guard: when sourced (the unit tests), stop here -- never run the live SSH flow below.
if [ "${BASH_SOURCE[0]}" != "${0}" ]; then
  return 0
fi

# =================================================================================================
# LIVE flow (executed only when run directly) -- requires sshpass + network access to the box.
# =================================================================================================

usage() {
  cat <<EOF
verify-device.sh -- POST-REBOOT runtime acceptance gate for a freshly-provisioned camera-box (#454).

Usage:
  scripts/verify-device.sh NAME
  scripts/verify-device.sh --help

NAME is resolved via scripts/camera-set.sh (cam1-6), case-insensitive (CAM5 / cam5 both work).

Checks:
  (a) camera-box --version is a valid, well-formed fleet version string
  (b) systemctl is-active vcapture == active
  (c) NDI sender is streaming (journalctl emit-fps / genlock-report line), no FATAL/panic
  (d) dantesync PTP servo LOCKED + a FRESH clock offset within bound (#550/#591)
  (e) genlock.conf drop-in present, CAMERA_BOX_GENLOCK_FPS matches camera-set.sh's per-cam value
  (f) cpu-affinity.conf drop-in present (CPUAffinity=<isolated core>)
  (g) /usr/lib/ndi/libndi.so.6 is a root-owned symlink chain to a root-owned regular file
  (h) avahi mDNS NDI discovery sees this box's NDI source (avahi-browse -tp _ndi._tcp)
  (i) capture chroma metric reports "colour" (not "grayscale") -- #299 regression signal
  (j) root filesystem mounted read-only (ro appliance)
  (k) exactly ONE installed kernel, equal to the running one (optional KERNEL_PIN exact match)
  (l) fwupd purged (blocks the ro remount)
  (m) systemd-networkd-wait-online masked (no 120s boot stall)
  (n) core-isolation cmdline: isolcpus=3 + nohz_full=3 + rcu_nocbs=3 + irqaffinity=0-2 (#289/#303)
  (o) NDI runtime pinned to the fleet version (NDI_VERSION_PIN, default 6.3.2)
  (q) WARNING only: stale .bak cruft under the NDI dir or the systemd drop-in dir (#453)
  (r) dantesync is the SOLE timesync authority -- no competing daemon installed/active/enabled (#591)
  (s) /var/log tmpfs bounded against runaway growth -- logrotate size cap + frequent rotation (#679)
  (t) fuser (psmisc) is installed (#743)
  (u) rsyslog PURGED (not just masked) + journald RuntimeMaxUse capped (#762)
  (v) cam2 ONLY: permanent devel-mode dual-QR painter installed+active+painting, camera-box
      permanently no-display so it never contests /dev/fb0 (#863)
  (w) udev rule is burn-gated (never the old unconditional restart) AND the live grabber's USB
      power/control currently reads "on" (drift check; N/A when no grabber is fitted, #894)
  (y) camera-box ExecStartPre device-free bake-in present (drop-in + helper) so every start frees
      /dev/video from a killed E2E run's stray capture burn (#772)
  (aa) interkom audio bake-in: by-NAME /etc/asound.conf (CARD=HID), alsa-utils installed, and the
      live amixer Mic/PCM gain matches the per-box table (cam1-4 75%/100%, cam5-7 80%/100%) (#782)
  (ab) RemoteOS MCP agent: remoteos-mcp.service enabled (reboot-survival) + active, :8092 listening, unauthenticated /mcp refused
      (the linux-camN MCP control surface, provisioned by setup-device.sh STEP 17b) (#1066)
  (ac) realtime-isolation drift (issue 899, WARN-only): kernel PREEMPT_RT status + the xhci capture
      IRQ routed off the isolated grab core on a stock kernel (defects 1+3; hard-FAIL flip staged)
  (ad) provisioning netplan interface pin (#1155): /etc/netplan/01-netcfg.yaml pins the LAN stanza
      to name: "enp*" (the PCI NIC), never the driver wildcard, and no two interfaces carry the box
      IP -- so a USB CDC-NCM camera link (bkshading, issue 808) can never steal the IP + PTP route
  (ae) NTP-client DSCP marking (dantesync issue 52): nftables installed + a dedicated
      \`table ip dantesync_dscp\` OUTPUT-mangle rule marks outgoing NTP requests (udp dport 123) with
      DSCP EF, applied at boot by the enabled+active dantesync-dscp.service oneshot (rsntp cannot
      setsockopt(IP_TOS) on Linux, so this provisioning rule is the request-half fix)
  (ap) NDI egress pacing (issue 1242): the default-route interface carries a prio root with the
      declared fq (maxrate/flow_limit/limit) under 1:1 for NDI and the JPEG XS line-rate class 1:2
      + its fw filter (issue 1387, scripts/lib/cambox-egress-pacing.sh), the installed boot
      script + unit match what setup-device installs, and cambox-egress-pacing.service is enabled
      and not failed -- a hand-applied qdisc alone FAILs
  (af) v4l2-ctl (v4l-utils) installed and runnable (\`v4l2-ctl --version\`) -- already listed in
      setup-device.sh STEP 16's apt-get line, but that line silently swallows a per-box apt
      failure; cam3/cam4 were found live missing it despite the script listing it (issue 1213)
  (ag) ethtool installed (command -v ethtool) -- also in setup-device.sh STEP 16's apt-get line,
      and its OWN EEE/flow-control tuning calls are ALSO "|| true"-guarded, so a missing ethtool
      silently no-ops NIC tuning fleet-wide; cam3 ran for years without it (issue 1240)
  (ah) per-thread realtime policy (issue 899 defect 2): the unit has NO process-wide
      CPUSchedulingPolicy and the live camera-box process shows only a handful of SCHED_FIFO
      threads (FIFO is raised per-thread only on the capture+emit hot path, not process-wide)
  (ai) persistent journal effective (#1309): Storage=persistent + bounded SystemMaxUse drop-in AND
      /var/log/journal is a real ext4 partition (not the tmpfs) so journalctl -b -1 survives a
      power-cycle -- FAILs with a "reflash via create-usb-linux.sh" hint if the journal is volatile
  (aj) on-box mgmt-liveness self-heal (#1309): cambox-mgmt-selfcheck.sh present+executable AND
      cambox-mgmt-selfcheck.timer enabled -- the local ssh-banner probe + restart safety net
  (ak) off-box remote logging (#1311): cambox-netconsole.service enabled+active with a live configfs
      target to the box's venue strih :514, AND systemd-journal-upload enabled with URL -> that sink + a /run cursor
      (a failed netconsole is named with its Result, issue 1394)
  (ba) dsync PTP NIC (issue 1439): /status configured AND joined == the LAN NIC, and the unit's
      ExecStart carries --interface <LAN NIC>; fix a live box with scripts/cambox-ro-units-apply.sh
  (ar) read-only-root unit set (issue 1394): the logrotate drop-in (state in /run) byte-for-byte and
      loaded, logrotate's last Result success, the four apt timers/services masked + inactive, and the
      netconsole unit byte-identical with Restart=on-failure loaded -- fix a live box with
      scripts/cambox-ro-units-apply.sh --apply --box NAME
  (al) named cam-box UEFI boot entry (#1066 D6): efibootmgr reports a \`cam-box\` entry that is FIRST
      in BootOrder (read with -v), with an HD() path on the /boot/efi PARTUUID (issue 1311) -- FAILs if absent /
      not leading / mangled (VenHw) or stale path / efibootmgr or ESP PARTUUID unreadable (test-strictness)
  (am) bkshading-relay blast-radius + info logging (#1309): TasksMax <= 512 AND a running relay
      logs at info (zero journal lines while active FAILs); relay not provisioned = n/a
  (an) NDI discovery receiver config (issues 1342, 1389): a cambox carries NO networks.ips (mDNS
      only) -- /etc/ndi/ndi-config.v1.json lists no IP and no networks.discovery, and a camera-box
      NDI_CONFIG_DIR drop-in, if left, points at /etc/ndi
  (bb) the camera's USB-C link (issue 1452): the contract's 05-bkshading-camera.network, networkd
      enabled, no default route or DNS on an enx* link
  (ao) bkshading relay provisioned (issue 808): binary (on this box's pin, issue 1452) + byte-matching
      unit + env (registers as camN at strih.lan, issue 1431) + gphoto2, and the
      unit enable-state matches the rig mode (TEST: source box + cam2 disabled; CAMERA_BOX_RIG_MODE=test|event,
      else read from cam2's painter state)
  (aq) no GRUB menu and no countdown (#1394): the generated /boot/grub/grub.cfg hides the menu with
      timeout 0 AND its recordfail branch (every boot after the first) sets timeout 0 -- an unreadable
      or empty grub.cfg FAILs
  (as) the rig time zone (issue 1415): /etc/localtime links to the Europe/Bratislava zoneinfo file,
      read with readlink (never timedatectl) -- Etc/UTC, a copied file or an unreadable link FAILs
  (at) zram swap (issue 1428): systemd-zram-generator installed, its camera-box drop-in in place, an
      active /dev/zram* swap of at least 90 % of RAM and no other swap
  (au) housekeeping cpus (issue 1367): the systemd manager CPUAffinity drop-in in place and PID 1
      running on the housekeeping cores, off the capture core and the capture-IRQ core; the camera-box
      IRQ split loaded and privileged, no other IRQ firing on the capture-IRQ core in a 2 s sample,
      and the default IRQ affinity off it
  (av) display GPU driven (issue 1446): every PCI display controller has a kernel driver bound (an
      N150 8086:46d4 on 6.8.0-142 has none: the HDMI preview then lights only when a monitor was on
      at power-on); the remedy is the HWE kernel via scripts/rt-kernel-upgrade.sh
  (ax) which strih this cambox follows (issue 1431): strih.lan resolved on the box is a strih
      box's STRIH_IP (scripts/strih-boxes/*.env), named in the OK line
  (ay) the JPEG XS link target (issue 1387): the target the venue fact files declare (or none) is the
      persistent vcapture.service.d/jxs.conf, the loaded unit env and the running camera-box's
      environ; no runtime drop-in sets it; issue 1553: the declared resend reserve loaded + running
      and the live 'jxs send:' resend counters ON (numbers, never a dash)
  (az) cameraman preview capped at 1080p (issue 1387): the kernel cmdline carries
      video=1920x1080@60 and fb0 is at most 1920x1080 (a 4K-preferring monitor read "no signal")
  (ba) dsync grandmaster allowlist (issue 1553): gm_allowlist in /etc/dsync/config.json is exactly
      [the camera's venue grandmaster] (the venue fact files), never another venue's name
  (bc) the declared intercom mode (issue 1566): the mode drop-in, the loaded and running camera-box
      value, the intercom-cambox unit and the owners of the headset card and UDP 6980 fit the mode in
      scripts/camera-set.sh, on one of 3 reads 3 s apart (it FAILs when the in-program intercom is not
      steadily running, a card or DNS wait included); service also grades the pinned files, version,
      config check, no-RT priority, housekeeping cpus and a healthy status page; a TEST build is named
  (bd) dstack's NIC standard (issue 1577): the pinned standard, checker and setter, the cambox launcher
      and udev add rule installed, and dstack's checker exits 0 on the box (the onboard ports --no-dante)
  (be) tally light over USB (issue 1578): /usr/local/sbin/cambox-tally equals the pinned tally
      release's cambox_tally.py (issue 1599), cambox-tally.service is enabled and active, the firmware
      version + images are the pin's; issue 1606: rig_contract.py + the read-only-root drop-in by
      sha256, and GET :9247/api/status answers contract 2, a state and this camera's machine (OFF = WARN)
  (bf) the machine service mediabox-status (issue 1602): the recorded CI build, its unit, the two files
      generated from this camera's fact, :8893/api/status, and every service the fact declares installed
  (bg) who drives the HDMI (vstack issue 51): no vdisplay where the camera's fact does not declare it; where
      it does, the pinned build, its cores and config, and a camera-box without its preview
  (bh) the autofocus service (issue 1634), only on the cameras of scripts/autofocus-release.pin: the pinned
      binary + unit, enabled + active, :8797/api/status names the pinned version (its on/off is shown)
  (bk) the self-install (issue 1791), only on the cameras of scripts/mediabox-install-boxes.txt: the
      program, its units and its settings are this tree's, the timer is enabled and runs
  (bl) our own NDI library (issue 1791): /usr/lib/nstack/libnstack.so is the one of scripts/nstack-release.pin
  (bi) the CPU weights (issue 1629): system.slice 1000, user.slice 100, vcapture.service 10000 in the
      live cgroups, and both cpu-weight.conf drop-ins on disk
  (aw) fleet kernel line (issue 1446): linux-lowlatency-hwe-24.04 installed (held reads installed),
      the running kernel booted with preempt=full, and uname -r = the image the installed
      linux-image-generic-hwe-24.04 meta depends on (resolute: linux-lowlatency-7.0 /
      linux-image-generic-7.0, by the box's os-release, issue 1598); a box off the line is moved by
      scripts/rt-kernel-upgrade.sh --box <ip> (reboot-class, owner-approved), never setup-device.sh

Env: KERNEL_PIN (optional exact running-kernel pin), NDI_VERSION_PIN (default 6.3.2),
     VERIFY_DEVICE_IP (dial this IPv4 address, e.g. a Poprad box at 10.76.9.x, issue 1394),
     CAMERA_BOX_RIG_MODE (test|event for the (ao) relay enable-state; unset = read cam2's painter state),
     DANTESYNC_OFFSET_FRESHNESS_S (max age of a fresh [NTP] offset line, default 300),
     DANTESYNC_JOURNAL_MAX_AGE_S (max age of the newest dantesync journal line vs the box
     clock before the daemon is treated as hung/free-running, default 60; #600).

Exit: 0 iff every check passes.
EOF
}

DEVICE_ARG="${1:-}"
case "$DEVICE_ARG" in
  -h|--help) usage; exit 0 ;;
esac
if [ -z "$DEVICE_ARG" ]; then
  usage >&2
  exit 1
fi

# Resolve NAME -> IP / CAMERA_GENLOCK_FPS via camera-set.sh (case-insensitive, same normalization
# as setup-device.sh's resolve_device_name -- fail loud on an unknown name via camera_resolve()'s
# own fail-closed `case`).
LC_NAME="$(printf '%s' "$DEVICE_ARG" | tr '[:upper:]' '[:lower:]')"
camera_resolve "$LC_NAME" || exit 1
NAME_UPPER="$(printf '%s' "$CAMERA_NAME" | tr '[:lower:]' '[:upper:]')"
IP="$CAMERA_IP"
# Issue 1394: VERIFY_DEVICE_IP dials the box at another address (the Poprad camboxes answer at
# 10.76.9.x through companion-pp, verify-fleet.sh --venue sets it); the NAME still drives every fact.
if [ -n "${VERIFY_DEVICE_IP+set}" ]; then
  remote_log_ipv4_ok "$VERIFY_DEVICE_IP" \
    || { echo -e "${RED}ERROR: VERIFY_DEVICE_IP='${VERIFY_DEVICE_IP}' is not an IPv4 address (issue 1394)${NC}" >&2; exit 1; }
  IP="$VERIFY_DEVICE_IP"
fi
EXPECT_FPS="$CAMERA_GENLOCK_FPS"

command -v sshpass >/dev/null 2>&1 || { echo -e "${RED}ERROR: sshpass is required${NC}" >&2; exit 1; }

echo -e "${GREEN}== verify-device (#454): ${NAME_UPPER} @ ${IP} ==${NC}"

FAILS=0
ok()   { printf "  ${GREEN}[OK]${NC}   %s\n" "$1"; }
fail() { printf "  ${RED}[FAIL]${NC} %s\n" "$1"; FAILS=$((FAILS + 1)); }
# warn() intentionally SHADOWS scripts/lib/cli-log.sh's own warn() (sourced above) for the rest of
# this script -- it matches this report's own 2-space-indented "[OK]"/"[FAIL]" column style rather
# than cli-log.sh's "[!] msg" line, and -- unlike fail() -- never increments FAILS: a WARN never
# fails the acceptance gate (#453's ".bak cruft is drift to surface, not a functional defect").
warn() { printf "  ${YELLOW}[WARN]${NC} %s\n" "$1"; }

# UserKnownHostsFile=/dev/null (issue 1311): a REFLASHED box has a new host key. With dev1's real
# known_hosts, ssh refuses password auth for the mismatched key even under StrictHostKeyChecking=no,
# so every check read `ssh rc=255` (37 false FAILs on cam4). verify-fleet.sh / verify-imag.sh too.
ssh_box() {
  sshpass -p "$CAM_PW" ssh -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o ConnectTimeout="$SSH_TIMEOUT" \
    "${SSH_USER}@${IP}" "$1"
}
# ssh_ip IP CMD -- the same read-only ssh to ANOTHER fleet box (the (ao) rig-mode read off cam2).
ssh_ip() {
  sshpass -p "$CAM_PW" ssh -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o ConnectTimeout="$SSH_TIMEOUT" \
    "${SSH_USER}@$1" "$2"
}

# (a) version -------------------------------------------------------------------------------------
rc=0
VERSION="$(ssh_box "/usr/local/bin/vcapture --version 2>/dev/null | awk '{print \$NF}'")" || rc=$?
if [ "$rc" -ne 0 ] || [ -z "$VERSION" ]; then
  fail "camera-box --version unreadable (ssh rc=$rc)"
elif ! version_is_valid_format "$VERSION"; then
  fail "camera-box --version '$VERSION' is not a well-formed fleet version string"
else
  ok "camera-box --version = $VERSION"
fi

# (b) service active --------------------------------------------------------------------------
rc=0
SVC_STATE="$(ssh_box "systemctl is-active vcapture 2>/dev/null")" || rc=$?
if active_state_is_active "$SVC_STATE"; then
  ok "vcapture.service active"
else
  fail "vcapture.service not active (state='${SVC_STATE:-<none>}', ssh rc=$rc)"
fi

# (c) + (i) camera-box journal: NDI emit alive, no FATAL, capture-chroma colour -----------------
# #694: same stale-journal-across-restart exposure #693 fixed for recording-e2e.sh's preflight --
# `journalctl -u vcapture` spans ACROSS a service restart, so a line from a PREVIOUS process
# instance could leak into the lookback window. Resolve the CURRENT InvocationID and scope the
# read via the shared capture_rate_journalctl_cmd(); empty on failure falls back to the old
# unscoped read (never silently skip the whole acceptance check).
rc=0
CB_INVOCATION_ID="$(ssh_box "systemctl show -p InvocationID --value vcapture 2>/dev/null" || true)"
CB_JOURNAL="$(ssh_box "$(capture_rate_journalctl_cmd "$CB_INVOCATION_ID" 300)")" || rc=$?
if [ "$rc" -ne 0 ] || [ -z "$CB_JOURNAL" ]; then
  fail "camera-box journal unreadable (ssh rc=$rc)"
  fail "capture chroma metric unreadable -- camera-box journal unreadable"
else
  if ndi_emit_ok "$CB_JOURNAL"; then
    ok "NDI sender streaming (emit/genlock report seen in the last 300 journal lines)"
  else
    fail "no NDI emit/streaming report seen in the last 300 camera-box journal lines"
  fi
  if ndi_journal_has_fatal "$CB_JOURNAL"; then
    fail "camera-box journal contains a FATAL/panic signature"
  else
    ok "no FATAL/panic in camera-box journal"
  fi

  chroma_state="$(chroma_state_from_journal "$CB_JOURNAL")"
  chroma_rc=0
  chroma_check "$chroma_state" || chroma_rc=$?
  case "$chroma_rc" in
    0) ok "capture chroma: colour ($chroma_state)" ;;
    2) fail "capture chroma reports GRAYSCALE -- capture card delivering monochrome frames (#299): $chroma_state" ;;
    4) warn "capture chroma: NO PICTURE (flat, no detail) -- the camera is off or its cable is out; colour not judged: $chroma_state" ;;
    *) fail "capture chroma metric not seen in the journal (box may be too fresh -- no sample yet)" ;;
  esac
fi

# (d) dantesync PTP lock + FRESH clock offset (#8 / #550 / #591) ---------------------------------
# Gathered with `-o short-iso` (ISO timestamps) so dantesync_offset_verdict can reject a STALE
# offset line (#550); -n 400 gives ~7min of history (dantesync logs ~1 line/s) so a fresh offset
# line reliably falls inside the freshness window.
rc=0
DS_JOURNAL="$(ssh_box "journalctl -u dsync --no-pager -n 400 -o short-iso 2>/dev/null")" || rc=$?
if [ "$rc" -ne 0 ] || [ -z "$DS_JOURNAL" ]; then
  fail "dantesync journal unreadable (ssh rc=$rc)"
else
  # (d) LIVENESS gate (#600 / #591 review) — a died/hung dantesync leaves the lock + offset reads
  # below graded on a STALE journal and would otherwise PASS while the clock free-runs. Gather the
  # daemon's is-active state + the box's OWN wall clock, and hard-FAIL on either liveness hole
  # BEFORE trusting the content reads. Both signals come from the box, so the verifier host's clock
  # never enters the freshness comparison.
  # is-active legitimately exits non-zero for an inactive service (expected, NOT an ssh error), so
  # its rc is meaningless -- read its STDOUT ('' means unreachable). date +%s only exits non-zero on
  # a real ssh failure, so capture that rc (the script's `rc=$?` gather pattern) to keep the
  # "box clock unreadable" case DISTINCT from the "daemon hung" case, never misattributing a
  # transient ssh blip to a free-running clock.
  DS_ACTIVE="$(ssh_box "systemctl is-active dsync 2>/dev/null")" || true
  ds_now_rc=0
  BOX_NOW="$(ssh_box "date +%s 2>/dev/null")" || ds_now_rc=$?
  if ! dantesync_service_active "$DS_ACTIVE"; then
    fail "dantesync service NOT active (state='${DS_ACTIVE:-<none>}') -- clock undisciplined/free-running (#591 review)"
  elif [ "$ds_now_rc" -ne 0 ] || [ -z "$BOX_NOW" ]; then
    fail "could not read the box wall clock over SSH (date +%s, ssh rc=$ds_now_rc) -- cannot certify the dantesync journal is advancing (#591 review)"
  elif [ "$(dantesync_journal_fresh "$DS_JOURNAL" "$BOX_NOW" "$DANTESYNC_JOURNAL_MAX_AGE_S")" = stale ]; then
    fail "dantesync journal has not advanced within ${DANTESYNC_JOURNAL_MAX_AGE_S}s of the box clock -- daemon hung, clock free-running (#591 review)"
  else
    ds_locked=no
    if dantesync_locked_ok "$DS_JOURNAL"; then
      ok "dantesync PTP servo LOCKED"
      ds_locked=yes
    else
      fail "dantesync PTP servo not LOCKED (degraded or unknown)"
    fi
    case "$(dantesync_offset_verdict "$DS_JOURNAL" "$DANTESYNC_OFFSET_FRESHNESS_S" "$DEVICE_CLOCK_BOUND_US" "$DEVICE_CLOCK_STABILITY_US")" in
      ok)
        ok "dantesync clock offset within ${DEVICE_CLOCK_BOUND_US}us bound + samples within ${DEVICE_CLOCK_STABILITY_US}us spread (fresh)"
        ;;
      drift)
        # A FRESH out-of-bound offset = a real clock desync happening NOW -- the cam5/6 5.28s case
        # (a 2nd timesync daemon stepping the clock). Always a hard FAIL, regardless of PTP state.
        fail "dantesync clock offset OUTSIDE the ${DEVICE_CLOCK_BOUND_US}us bound -- a REAL clock desync (#591: e.g. a 2nd timesync daemon stepping the clock, cam5/6 -> 5.28s)"
        ;;
      unstable)
        # #837: median in-bound but the FRESH samples scatter past the stability bound -- a
        # scattered/unusable clock. As hard a FAIL as drift (the #836 spread class, journal twin).
        fail "dantesync clock offset median within the ${DEVICE_CLOCK_BOUND_US}us bound but the FRESH samples scatter past the ${DEVICE_CLOCK_STABILITY_US}us stability bound -- scattered/unusable clock (#837)"
        ;;
      drift_unstable)
        fail "dantesync clock offset OUTSIDE the ${DEVICE_CLOCK_BOUND_US}us bound AND the FRESH samples scatter past the ${DEVICE_CLOCK_STABILITY_US}us stability bound -- a real desync with scattered samples (#837)"
        ;;
      stale | absent)
        # No FRESH [NTP] offset reading. dantesync emits the [NTP] offset line only intermittently
        # (a boot step + a ~30s adaptive cadence), so a settled box may momentarily have only a stale
        # one. If the PTP servo is LOCKED (the µs-grade real-time signal) AND the (r) sole-authority
        # gate below confirms nothing else is stepping the clock, the offset is disciplined near-zero;
        # reading the aged boot-step line and failing on its value was the #550 false-fail. If PTP is
        # NOT locked, we have no trustworthy clock signal at all -> FAIL (never a silent pass).
        if [ "$ds_locked" = yes ]; then
          ok "dantesync offset: no FRESH [NTP] line, but PTP servo LOCKED -- clock disciplined near-zero; a stale boot-step line is deliberately NOT read (#550). Sole-authority gate (r) below guarantees no competing daemon."
        else
          fail "dantesync clock offset has no FRESH reading AND PTP servo is not LOCKED -- clock status UNKNOWN, never a silent pass (#550/#591)"
        fi
        ;;
    esac
  fi
fi

# (r) single timesync authority: dantesync ONLY -- no competing daemon installed/active/enabled (#591)
# cam5/cam6 ran systemd-timesyncd ALONGSIDE dantesync -> a real 5.28s desync. A minimalist appliance
# runs ONLY dantesync. One SSH call gathers, per competing daemon, its dpkg install state +
# systemctl is-active + is-enabled into a `NAME|DPKG|ACTIVE|ENABLED` block; timesync_authority_verdict
# hard-fails on any that is installed (even masked) / active / enabled. The gathering command itself
# is shared via timesync_gather_remote_snippet() (scripts/lib/timesync-authority.sh, #596 review
# finding) so drift-guard.sh's --check-imag facet can never drift from this EXACT daemon list.
rc=0
TS_STATES="$(ssh_box "$(timesync_gather_remote_snippet)")" || rc=$?
if [ "$rc" -ne 0 ] || [ -z "$TS_STATES" ]; then
  fail "could not read timesync-daemon state over SSH (rc=$rc) -- cannot certify dantesync is the sole clock authority (#591)"
else
  TS_VERDICT="$(timesync_authority_verdict "$TS_STATES")"
  if [ "$TS_VERDICT" = "ok" ]; then
    ok "dantesync is the SOLE timesync authority -- no competing daemon installed/active/enabled (#591)"
  else
    while IFS= read -r _reason; do
      [ -n "$_reason" ] && fail "timesync authority: ${_reason#FAIL: }"
    done <<< "$TS_VERDICT"
  fi
fi

# (s) /var/log tmpfs bounded against runaway growth (#679, SUPERSEDED by #762 once rsyslog is
# purged) -------------------------------------------------------------------------------------
# Every box's /var/log is a fixed 50MB tmpfs; the stock logrotate config rotates ONLY on a weekly
# calendar with no `size` cap, so a chatty logger (dantesync's per-second [PTP] Drift line was the
# fleet's dominant volume driver) filled it in ~4-5 days and crashed cam2's vcapture.service
# (2026-07-11). log_bound_verdict (scripts/lib/log-bound.sh) requires a `size` cap on
# /etc/logrotate.d/rsyslog AND a systemd timer drop-in that checks far more often than daily.
#
# #762: once rsyslog is genuinely PURGED (the (u) check below), /etc/logrotate.d/rsyslog is
# REMOVED WITH IT (a package conffile) -- the #679 size-cap check then becomes structurally
# impossible to satisfy on a box that is otherwise CORRECTLY hardened, which would be a false
# FAIL. Gather the #762 rsyslog/journald state FIRST (shared with the (u) check below -- one ssh
# round trip covers both) and skip the #679 logrotate check entirely when rsyslog is confirmed
# purged; only fall back to the full log_bound_verdict when rsyslog is still present (a box not
# yet re-provisioned onto the #762 fix).
rc=0
LOG_DIET_STATE="$(ssh_box "$(log_diet_gather_remote_snippet)")" || rc=$?
if [ "$rc" -ne 0 ] || [ -z "$LOG_DIET_STATE" ]; then
  fail "could not read rsyslog/journald state over SSH (rc=$rc) -- cannot certify /var/log is bounded (#679/#762)"
elif log_diet_rsyslog_purged "$LOG_DIET_STATE"; then
  ok "/var/log tmpfs bound: rsyslog is purged -- #679's logrotate size-cap is superseded by the #762 journald RuntimeMaxUse cap (checked at (u) below)"
else
  rc=0
  LOG_BOUND_STATE="$(ssh_box "$(log_bound_gather_remote_snippet)")" || rc=$?
  if [ "$rc" -ne 0 ] || [ -z "$LOG_BOUND_STATE" ]; then
    fail "could not read logrotate/timer state over SSH (rc=$rc) -- cannot certify /var/log is bounded against runaway growth (#679)"
  else
    LOG_BOUND_VERDICT="$(log_bound_verdict "$LOG_BOUND_STATE")"
    if [ "$LOG_BOUND_VERDICT" = "ok" ]; then
      ok "/var/log tmpfs is bounded -- logrotate size cap + frequent (#679) rotation check both present"
    else
      fail "log bound: ${LOG_BOUND_VERDICT#FAIL: }"
    fi
  fi
fi

# (t) fuser (psmisc) installed (#743) -------------------------------------------------------------
# A fresh cam2 clone had NO fuser at all: rig-mode.sh's #464 KMS-held check false-FAILed (fuser
# exits 127, which the check's own `if fuser -s ...` reads the SAME as "not held" even though the
# painter was genuinely alive), and recording-e2e.sh's capture-release busy-wait
# (`while fuser -s $NODE ...`) silently became a no-op the same way. `command -v` alone proves the
# binary is present and on PATH -- exactly what both harness call sites need.
rc=0
FUSER_PATH="$(ssh_box "command -v fuser 2>/dev/null")" || rc=$?
if [ "$rc" -eq 0 ] && [ -n "$FUSER_PATH" ]; then
  ok "fuser present ($FUSER_PATH) -- psmisc installed (#743)"
else
  fail "fuser not found on PATH (ssh rc=$rc) -- psmisc missing; rig-mode.sh's #464 KMS-held check \
and recording-e2e.sh's capture-release wait both silently degrade without it (#743)"
fi

# (u) rsyslog PURGED + journald RuntimeMaxUse capped (#762) ---------------------------------------
# rsyslog is redundant on this appliance -- journald already captures everything, and nothing
# reads /var/log/syslog on a read-only appliance with no operator logging in. A live cam1
# incident (2026-07-15) showed a full /var/log tmpfs put rsyslogd into a write-error feedback
# loop (~400 lines/s, 42.8% CPU), starving the camera-box send path badly enough to measurably
# drift NDI delivery timing. log_diet_provision_verdict (scripts/lib/log-diet.sh) fails LOUD if
# rsyslog is still installed/active/enabled (masking alone is not enough) OR the journald
# RuntimeMaxUse=20M drop-in is missing/wrong. Reuses $LOG_DIET_STATE already gathered at (s)
# above -- ONE ssh round trip covers both checks.
if [ -z "${LOG_DIET_STATE:-}" ]; then
  fail "could not read rsyslog/journald state over SSH -- cannot certify the #762 logging diet is applied"
else
  LOG_DIET_VERDICT="$(log_diet_provision_verdict "$LOG_DIET_STATE")"
  if [ "$LOG_DIET_VERDICT" = "ok" ]; then
    ok "rsyslog purged + journald RuntimeMaxUse=${LOG_DIET_JOURNALD_RUNTIME_MAX} drop-in present (#762)"
  else
    while IFS= read -r _reason; do
      [ -n "$_reason" ] && fail "log diet: ${_reason#FAIL: }"
    done <<< "$LOG_DIET_VERDICT"
  fi
fi

# (e) genlock.conf drop-in --------------------------------------------------------------------
rc=0
GL_CONF="$(ssh_box "cat /etc/systemd/system/vcapture.service.d/genlock.conf 2>/dev/null")" || rc=$?
ACTUAL_FPS="$(genlock_dropin_fps "$GL_CONF")"
if [ -z "$ACTUAL_FPS" ]; then
  fail "genlock.conf drop-in missing or CAMERA_BOX_GENLOCK_FPS not set (ssh rc=$rc)"
elif genlock_fps_matches "$ACTUAL_FPS" "$EXPECT_FPS"; then
  ok "genlock.conf CAMERA_BOX_GENLOCK_FPS=$ACTUAL_FPS (matches camera-set.sh: $EXPECT_FPS)"
else
  fail "genlock.conf CAMERA_BOX_GENLOCK_FPS=$ACTUAL_FPS but camera-set.sh expects $EXPECT_FPS"
fi

# (f) cpu-affinity.conf drop-in -----------------------------------------------------------------
rc=0
CA_CONF="$(ssh_box "cat /etc/systemd/system/vcapture.service.d/cpu-affinity.conf 2>/dev/null")" || rc=$?
CA_VAL="$(cpu_affinity_dropin_value "$CA_CONF")"
if [ -n "$CA_VAL" ]; then
  ok "cpu-affinity.conf present (CPUAffinity=$CA_VAL)"
else
  fail "cpu-affinity.conf drop-in missing or CPUAffinity not set (ssh rc=$rc)"
fi

# (g) libndi root-owned symlink chain ------------------------------------------------------------
rc=0
NDI_LS="$(ssh_box "ls -la /usr/lib/ndi 2>/dev/null")" || rc=$?
if ndi_symlink_chain_ok "$NDI_LS"; then
  ok "libndi.so.6 is a root-owned symlink chain to a root-owned regular file"
else
  fail "libndi.so.6 is not a root-owned symlink chain (ssh rc=$rc) -- see \`ls -la /usr/lib/ndi\`"
fi

# (h) avahi mDNS NDI discovery -----------------------------------------------------------------
rc=0
AVAHI_OUT="$(ssh_box "avahi-browse -tp _ndi._tcp 2>/dev/null")" || rc=$?
NDI_STATUS="$(ssh_box "curl -fsS --max-time 5 http://127.0.0.1:8896/api/status 2>/dev/null")" || NDI_STATUS=""
case "$(ndi_source_verdict "$NDI_STATUS" "$AVAHI_OUT" "$NAME_UPPER")" in
  seen) ok "avahi mDNS sees this box's NDI source ($NAME_UPPER)" ;;
  off) ok "the NDI output is switched off (ndi.output) and avahi shows no NDI source of $NAME_UPPER" ;;
  still-there) fail "the NDI output is switched off (ndi.output), but avahi still shows an NDI source of $NAME_UPPER" ;;
  *) fail "avahi-browse did not see an NDI source for $NAME_UPPER (ssh rc=$rc)" ;;
esac

# (j) root filesystem mounted read-only (#547 -- ro appliance) -----------------------------------
rc=0
MOUNT_OPTS="$(ssh_box "findmnt -no OPTIONS / 2>/dev/null || awk '\$2==\"/\"{print \$4; exit}' /proc/mounts")" || rc=$?
if root_mount_is_readonly "$MOUNT_OPTS"; then
  ok "root filesystem mounted read-only (ro appliance)"
else
  fail "root filesystem is NOT read-only (opts='${MOUNT_OPTS:-<none>}', ssh rc=$rc)"
fi

# (k) exactly one installed kernel, equal to the running one (#547 -- one kernel) ----------------
rc=0
BOOT_LS="$(ssh_box "ls -1 /boot/vmlinuz-* 2>/dev/null")" || rc=$?
RUNNING_KERNEL="$(ssh_box "uname -r 2>/dev/null")" || rc=$?
if kernels_uniform_ok "$BOOT_LS" "$RUNNING_KERNEL"; then
  ok "single installed kernel == running ($RUNNING_KERNEL)"
else
  fail "kernel not uniform -- want exactly one installed kernel equal to the running one (running='${RUNNING_KERNEL:-?}', installed='$(printf '%s' "$BOOT_LS" | tr '\n' ' ')', ssh rc=$rc)"
fi
if [ -n "$EXPECT_KERNEL" ]; then
  if [ "$RUNNING_KERNEL" = "$EXPECT_KERNEL" ]; then
    ok "running kernel matches the fleet pin ($EXPECT_KERNEL)"
  else
    fail "running kernel '${RUNNING_KERNEL:-?}' != fleet pin '$EXPECT_KERNEL' (KERNEL_PIN)"
  fi
fi

# (l) fwupd purged (#547 -- it holds a write handle blocking the ro remount) ---------------------
rc=0
# NB: `systemctl is-enabled` prints the state (e.g. "masked"/"disabled") to STDOUT *and* exits
# non-zero for those states -- so `|| true` (never `|| echo <sentinel>`, which would APPEND a
# second word to the captured state and break the exact-match checks below); a purged unit prints
# nothing -> empty state, which fwupd_absent accepts.
FWUPD_STATE="$(ssh_box "systemctl is-enabled fwupd 2>/dev/null || true")" || rc=$?
case "$(fwupd_verdict "$rc" "$FWUPD_STATE")" in
  ok) ok "fwupd is not installed (purged)" ;;
  unreadable) fail "fwupd state unreadable (ssh rc=$rc) -- unreachable check is a FAIL, never a silent pass" ;;
  *) fail "fwupd still present (state='${FWUPD_STATE}') -- purge it; it blocks the ro remount" ;;
esac

# (m) systemd-networkd-wait-online masked (#547 -- avoids the 120s boot stall) -------------------
rc=0
WAITONLINE_STATE="$(ssh_box "systemctl is-enabled systemd-networkd-wait-online 2>/dev/null || true")" || rc=$?
if waitonline_masked "$WAITONLINE_STATE"; then
  ok "systemd-networkd-wait-online masked (no 120s boot stall)"
else
  fail "systemd-networkd-wait-online not masked (state='${WAITONLINE_STATE}') -- unmasked it delays network-online.target ~120s (ssh rc=$rc)"
fi

# (n) core-isolation kernel cmdline (#289 isolcpus + #303 nohz_full/rcu_nocbs/irqaffinity) -------
rc=0
CMDLINE="$(ssh_box "cat /proc/cmdline 2>/dev/null")" || rc=$?
if cmdline_has_isolation "$CMDLINE"; then
  ok "kernel cmdline carries isolcpus=3 + nohz_full=3 + rcu_nocbs=3 + irqaffinity=0-2 (#289/#303)"
else
  fail "kernel cmdline missing a core-isolation flag (#289/#303): '${CMDLINE:-<none>}' (ssh rc=$rc)"
fi

# (o) NDI runtime pinned to the fleet version (#132/#547) ----------------------------------------
# Reuses NDI_LS gathered in (g); ndi_symlink_version extracts the version from the symlink target.
NDI_VER="$(ndi_symlink_version "$NDI_LS")"
if ndi_version_matches "$NDI_VER" "$NDI_VERSION_PIN"; then
  ok "NDI runtime pinned to $NDI_VERSION_PIN (active: ${NDI_VER})"
else
  fail "NDI runtime '${NDI_VER:-?}' != fleet pin '$NDI_VERSION_PIN' (NDI_VERSION_PIN)"
fi

# (p) [REMOVED, #528] -----------------------------------------------------------------------------
# The per-box config.toml [display] / ExecStart --display acceptance check (#528/#557/#558/#562)
# no longer applies: the HDMI cameraman preview is UNCONDITIONAL and fleet-wide, baked into the
# binary's own DEFAULT_DISPLAY_SOURCE default -- there is no per-box config left to drift from or
# lose. See vstack:cambox/src/main.rs::resolve_display_config (unit tested) for the current contract.

# (v) cam2-only: the PERMANENT devel-mode dual-QR painter is installed, active, and genuinely
# painting -- and camera-box on cam2 must never contest /dev/fb0 (#863) --------------------------
# #863: cam2-painter.service was referenced everywhere (rig-mode.sh's #440 stop/start guards,
# recording-e2e.sh's cleanup()) but was never actually installed by setup-device.sh -- this check
# is the acceptance gate that catches that gap ever recurring on a re-provisioned/replaced box.
if [ "$NAME_UPPER" = "CAM2" ]; then
  rc=0
  PAINTER_UNIT_FILES="$(ssh_box "systemctl list-unit-files cam2-painter.service 2>/dev/null")" || rc=$?
  if [ "$rc" -ne 0 ] || [ -z "$PAINTER_UNIT_FILES" ]; then
    fail "cam2-painter.service not installed on cam2 (#863 -- the permanent devel-mode QR painter; ssh rc=$rc)"
  else
    rc=0
    PAINTER_ACTIVE="$(ssh_box "systemctl is-active cam2-painter.service 2>/dev/null")" || rc=$?
    if ! active_state_is_active "$PAINTER_ACTIVE"; then
      fail "cam2-painter.service not active (state='${PAINTER_ACTIVE:-<none>}', ssh rc=$rc)"
    else
      ok "cam2-painter.service active (#863 permanent devel-mode QR painter)"
      rc=0
      PAINTER_JOURNAL="$(ssh_box "journalctl -u cam2-painter.service -n 200 --no-pager 2>/dev/null")" || rc=$?
      if [ "$rc" -ne 0 ]; then
        fail "could not read cam2-painter.service journal to confirm it is genuinely painting (ssh rc=$rc)"
      elif grep -q 'presenter: using DRM/KMS page-flip' <<<"$PAINTER_JOURNAL"; then
        if grep -q 'vblank-locked' <<<"$PAINTER_JOURNAL"; then
          ok "cam2-painter.service genuinely painting (KMS page-flip, vblank-locked)"
        else
          fail "cam2-painter.service selected KMS but never confirmed vblank-locked (see journalctl -u cam2-painter.service)"
        fi
      elif grep -qi 'falling back to fbdev' <<<"$PAINTER_JOURNAL"; then
        ok "cam2-painter.service genuinely painting (fbdev fallback presenter)"
      else
        fail "cam2-painter.service active but no presenter-selection log line found -- cannot confirm it is genuinely painting (see journalctl -u cam2-painter.service)"
      fi
    fi
  fi
  # camera-box must NEVER contest /dev/fb0 on cam2 -- the permanent no-display drop-in must be
  # baked in so a reboot can't silently regress this (see cam2_painter_no_display_dropin_content
  # in setup-device.sh).
  rc=0
  NODISPLAY_ENV="$(ssh_box "systemctl show -p Environment --value vcapture 2>/dev/null")" || rc=$?
  if [ "$rc" -eq 0 ] && grep -q 'CAMERA_BOX_NO_DISPLAY=1' <<<"$NODISPLAY_ENV"; then
    ok "camera-box permanently no-display on cam2 (#863 -- cam2-painter.service owns /dev/fb0)"
  else
    fail "camera-box on cam2 is NOT permanently no-display (Environment='${NODISPLAY_ENV:-<none>}', ssh rc=$rc) -- it will contest /dev/fb0 with cam2-painter.service"
  fi
fi

# (w) udev hotplug rule is burn-gated + live USB autosuspend has not drifted back to auto (#894) -
# The fleet's OLD rule unconditionally restarted production vcapture.service on every
# video4linux "add" event, stealing the device back from an in-flight E2E camera-box-burn-*.service
# (77/NOPERM, misreported as frozen_leg on the camera). The fix (scripts/lib/udev-camera-box.sh) is
# a guarded rule + helper script installed by setup-device.sh/create-usb-linux.sh; this check
# proves the box actually has it, and that the LIVE grabber's USB power/control has not silently
# drifted back to `auto` (the same #894 comment's measured amplifying re-enumeration feedback loop).
wrc=0
UDEV_RULE_TEXT="$(ssh_box "cat /etc/udev/rules.d/99-camera-box.rules 2>/dev/null")" || wrc=$?
if [ "$wrc" -ne 0 ]; then
  fail "could not read /etc/udev/rules.d/99-camera-box.rules (ssh rc=$wrc)"
elif [ -z "$UDEV_RULE_TEXT" ]; then
  fail "/etc/udev/rules.d/99-camera-box.rules is missing -- production is NOT protected from an E2E burn-unit device-steal (#894)"
elif ! udev_camera_box_rule_is_burn_gated "$UDEV_RULE_TEXT"; then
  fail "/etc/udev/rules.d/99-camera-box.rules is NOT burn-gated (still the fleet's old unconditional restart, or something else entirely, #894): $UDEV_RULE_TEXT"
else
  ok "udev hotplug rule wired to the burn-gated helper (#894)"
fi

pcrc=0
POWER_CONTROL_OUT="$(ssh_box "$(v4l2_neutral_resolve_node_cmd)
if [ -e \"\$V4L2_NEUTRAL_NODE\" ]; then echo CAMERA_BOX_VIDEO_NODE_EXISTS=1; else echo CAMERA_BOX_VIDEO_NODE_EXISTS=0; fi
$(udev_camera_box_grabber_power_control_read_cmd)")" || pcrc=$?
if [ "$pcrc" -ne 0 ]; then
  fail "could not read the live capture grabber's USB power/control (ssh rc=$pcrc)"
elif ! grep -q 'CAMERA_BOX_VIDEO_NODE_EXISTS=1' <<<"$POWER_CONTROL_OUT"; then
  ok "no capture grabber fitted -- USB power/control drift check N/A (#828)"
else
  GRABBER_POWER_CONTROL="$(udev_camera_box_grabber_power_control_from_output "$POWER_CONTROL_OUT")"
  if udev_camera_box_power_control_is_on "$GRABBER_POWER_CONTROL"; then
    ok "capture grabber USB power/control=on (autosuspend off, #894)"
  else
    fail "capture grabber USB power/control='${GRABBER_POWER_CONTROL:-<unreadable>}' -- drifted away from 'on' (#894's amplifying re-enumeration feedback loop; the udev rule should have re-applied this on the last hotplug)"
  fi
fi

# (x) ffmpeg installed + runnable (#930 lipsync-test-mode runtime) -------------------------------
# setup-device.sh installs ffmpeg (STEP 16) so ANY box can take cam2's lipsync-test-mode painter
# role (scripts/lipsync-test-mode.sh); confirm it's actually present AND runnable, not just that
# the apt-get step didn't error -- the same "trust but verify" gate the fuser check (t) above
# already applies to psmisc. Inserted BEFORE (q) -- see .claude/rules/provisioning-scripts.md:
# (q) is the intentionally-LAST check (tests/verify_device_pure_functions.rs asserts its block
# runs to end-of-file), so any NEW check goes above it, never after.
rc=0
FFMPEG_VERSION_LINE="$(ssh_box "ffmpeg -version 2>/dev/null | head -1")" || rc=$?
if [ "$rc" -eq 0 ] && [ -n "$FFMPEG_VERSION_LINE" ]; then
  ok "ffmpeg present and runnable ($FFMPEG_VERSION_LINE) -- #930 lipsync-test-mode runtime"
else
  fail "ffmpeg not found/runnable on PATH (ssh rc=$rc) -- scripts/lipsync-test-mode.sh needs it \
for the lipsync cross-validation TEST-mode variant (#930)"
fi

# (x2) mpv installed + runnable (#1187 lipsync-test-mode DRM/KMS playback runtime) ---------------
# setup-device.sh installs mpv (STEP 16) so ANY box can take cam2's lipsync-test-mode painter role
# via the DRM/KMS playback path (scripts/lipsync-test-mode.sh, issue 1187 -- `mpv --vo=drm` replaced
# the legacy raw-fbdev ffmpeg write that leaked a stale frame, issue 1176). Confirm mpv is actually
# present AND runnable, not just that the apt-get step didn't error -- the same "trust but verify"
# gate as the ffmpeg (x) check above. Inserted BEFORE (q) -- see
# .claude/rules/provisioning-scripts.md: (q) is the intentionally-LAST check.
rc=0
MPV_VERSION_LINE="$(ssh_box "mpv --version 2>/dev/null | head -1")" || rc=$?
if [ "$rc" -eq 0 ] && [ -n "$MPV_VERSION_LINE" ]; then
  ok "mpv present and runnable ($MPV_VERSION_LINE) -- #1187 lipsync-test-mode DRM/KMS playback runtime"
else
  fail "mpv not found/runnable on PATH (ssh rc=$rc) -- scripts/lipsync-test-mode.sh needs it \
for the DRM/KMS lipsync playback path (#1187)"
fi

# (y) camera-box ExecStartPre device-free bake-in (#772) -----------------------------------------
# setup-device.sh installs a helper + a vcapture.service.d/free-capture-device.conf drop-in whose
# ExecStartPre frees /dev/video before every camera-box start, so a killed E2E run's stray
# camera-box-burn-*.service can never crash-loop production on "Device or resource busy". Prove the
# box actually has BOTH, and that the helper is burn-scoped (stops the burn UNIT, never the painter)
# -- single-sourced in scripts/lib/camera-box-free-device.sh. Inserted BEFORE (q) -- see
# .claude/rules/provisioning-scripts.md: (q) must remain the intentionally-LAST check.
# A remote `[ -f ] && cat || echo <sentinel>` keeps the ssh command's own exit 0 on a MISSING file,
# so a non-zero ssh rc means genuine UNREACHABILITY (transport), distinct from "file absent" (the
# sentinel) -- otherwise a bare `cat <missing> 2>/dev/null` exit-1 conflates the two and the
# dedicated "is missing" message is unreachable dead code.
yrc=0
FREE_DEV_DROPIN="$(ssh_box "if [ -f /etc/systemd/system/vcapture.service.d/free-capture-device.conf ]; then cat /etc/systemd/system/vcapture.service.d/free-capture-device.conf; else echo __FREE_DEV_DROPIN_ABSENT__; fi")" || yrc=$?
FREE_DEV_HELPER="$(ssh_box "cat /usr/local/bin/camera-box-free-capture-device.sh 2>/dev/null")" || true
if [ "$yrc" -ne 0 ]; then
  fail "could not reach the box to read vcapture.service.d/free-capture-device.conf (ssh rc=$yrc)"
elif [ -z "$FREE_DEV_DROPIN" ] || [ "$FREE_DEV_DROPIN" = "__FREE_DEV_DROPIN_ABSENT__" ]; then
  fail "vcapture.service.d/free-capture-device.conf is missing -- a killed E2E run's stray capture burn will crash-loop camera-box on 'Device or resource busy' (#772)"
elif ! camera_box_free_device_dropin_wired "$FREE_DEV_DROPIN"; then
  fail "vcapture.service.d/free-capture-device.conf is not wired to the ExecStartPre device-free helper (#772): $FREE_DEV_DROPIN"
elif ! camera_box_free_device_script_is_burn_scoped "$FREE_DEV_HELPER"; then
  fail "/usr/local/bin/camera-box-free-capture-device.sh missing or not burn-scoped -- it must stop the stray burn UNIT + pkill the burn and never touch the painter (#772)"
else
  ok "camera-box ExecStartPre frees /dev/video on every start (#772)"
fi

# (aa) interkom audio bake-in: by-NAME asound.conf + per-box Mic/PCM mixer gains + alsa-utils
# installed (#782) ------------------------------------------------------------------------------
# Provisioning must reproduce the hand-unified fleet audio state so a re-provisioned box does not
# drift back to the enumeration-time card-NUMBER asound.conf (dangling on re-enumeration, #728) or
# the CSCTEK headset's power-on default gain (Mic 91%). THREE facets, all FAIL on any miss: (1)
# /etc/asound.conf is the by-NAME form (contains CARD=HID), (2) alsa-utils is installed (else the
# gain is neither readable nor persisted across boot -- the cam1/cam3 drift), (3) the LIVE
# `amixer -c HID` Mic/PCM percents match this box's per-box table (interkom_mic_pct/pcm_pct).
# Every ssh_box read is `|| rc=$?`-guarded (the (e)/(z) shape) so an unreachable box FALLS to the
# first fail branch, never aborts the gate. Inserted BEFORE (q) -- (q) stays the LAST check.
asrc=0
ASOUND_CONF="$(ssh_box "cat /etc/asound.conf 2>/dev/null")" || asrc=$?
autrc=0
ALSA_UTILS_N="$(ssh_box "dpkg -l alsa-utils 2>/dev/null | grep -c '^ii' || true")" || autrc=$?
micrc=0
MIC_AMIXER="$(ssh_box "amixer -c HID sget Mic 2>/dev/null")" || micrc=$?
pcmrc=0
PCM_AMIXER="$(ssh_box "amixer -c HID sget PCM 2>/dev/null")" || pcmrc=$?
MIC_ACTUAL="$(interkom_amixer_pct "$MIC_AMIXER")"
PCM_ACTUAL="$(interkom_amixer_pct "$PCM_AMIXER")"
MIC_EXPECT="$(interkom_mic_pct "$NAME_UPPER")"
PCM_EXPECT="$(interkom_pcm_pct "$NAME_UPPER")"
if [ "$(interkom_asound_by_name_count "$ASOUND_CONF")" = "0" ]; then
  fail "/etc/asound.conf is not the by-NAME form (no CARD=HID -- old card-number/dangling config, ssh rc=$asrc) (#782)"
elif [ "${ALSA_UTILS_N:-0}" = "0" ]; then
  fail "alsa-utils not installed (ssh rc=$autrc) -- interkom Mic/PCM gain is neither readable nor persisted across boot (#782)"
elif [ -z "$MIC_ACTUAL" ] || [ -z "$PCM_ACTUAL" ]; then
  fail "could not read interkom Mic/PCM gain via 'amixer -c HID' (Mic='${MIC_ACTUAL:-<none>}' PCM='${PCM_ACTUAL:-<none>}', ssh rc=$micrc/$pcmrc) (#782)"
elif [ "$MIC_ACTUAL" != "$MIC_EXPECT" ] || [ "$PCM_ACTUAL" != "$PCM_EXPECT" ]; then
  fail "interkom mixer gain drift on $NAME_UPPER: Mic ${MIC_ACTUAL}% (expect ${MIC_EXPECT}%) / PCM ${PCM_ACTUAL}% (expect ${PCM_EXPECT}%) (#782)"
else
  ok "interkom audio: by-NAME asound.conf + Mic ${MIC_ACTUAL}%/PCM ${PCM_ACTUAL}% (per-box #782) + alsa-utils installed"
fi

# (ab) RemoteOS MCP control-channel agent (#1066) ----------------------------------------------
# The linux-camN MCP surface (:8092) is served by the SEPARATE zbynekdrlik/remoteos-mcp agent
# (remoteos-mcp.service), which remoteos-mcp installs itself (issue 1599). This check proves
# the LIVE surface: the unit is
# ENABLED (reboot-survival) AND active AND :8092 is listening. Every ssh_box read is `|| rc=$?`-
# guarded (the (aa)/(e)/(z) shape) so an unreachable box FALLS to the first fail branch, never
# aborts the gate. Inserted BEFORE (q) -- (q) stays the LAST check.
mcpenr=0
# tr runs on the REMOTE (inside ssh_box's command) so the local `|| mcpenr=$?` captures ssh's OWN
# rc (255 on an unreachable box), not the always-0 exit of a local `| tr` pipe -- an accurate
# `ssh rc=` in the fail message (review 🔵). The verdict itself is fail-closed either way (empty
# state never equals "enabled").
MCP_ENABLED="$(ssh_box "systemctl is-enabled remoteos-mcp 2>/dev/null | tr -d '[:space:]'")" || mcpenr=$?
mcpacr=0
MCP_ACTIVE="$(ssh_box "systemctl is-active remoteos-mcp 2>/dev/null | tr -d '[:space:]'")" || mcpacr=$?
mcplr=0
MCP_LISTEN="$(ssh_box "ss -ltn 2>/dev/null | grep -cE ':8092([^0-9]|\$)' || true")" || mcplr=$?
# issue 1361: an empty agent key turns remoteos's authentication OFF on this 0.0.0.0 full-shell
# surface, so an unauthenticated POST /mcp (curl ON the box) must answer 401.
mcpaur=0
MCP_UNAUTH="$(ssh_box "curl -s -o /dev/null -w '%{http_code}' --max-time 5 -X POST http://127.0.0.1:8092/mcp 2>/dev/null || true")" || mcpaur=$?
if [ "${MCP_ENABLED:-}" != "enabled" ]; then
  fail "remoteos-mcp.service is not enabled (is-enabled='${MCP_ENABLED:-<none>}', ssh rc=$mcpenr) -- the linux-camN MCP surface would be dead after a reboot (#1066)"
elif [ "${MCP_ACTIVE:-}" != "active" ]; then
  fail "remoteos-mcp.service is not active (is-active='${MCP_ACTIVE:-<none>}', ssh rc=$mcpacr) -- the linux-camN MCP :8092 surface is down (#1066)"
elif [ "${MCP_LISTEN:-0}" = "0" ]; then
  fail "remoteos-mcp is not listening on :8092 (ss rc=$mcplr) -- the linux-camN MCP surface is unreachable (#1066)"
elif [ "${MCP_UNAUTH:-}" != "401" ]; then
  fail "remoteos-mcp authentication is not enforced: an unauthenticated POST /mcp answered '${MCP_UNAUTH:-<none>}' (want 401, ssh rc=$mcpaur) -- the agent is remoteos-mcp's: ask remoteos-mcp to repair this box (zbynekdrlik/remoteos-mcp#174)"
else
  ok "remoteos-mcp agent enabled + active + listening on :8092 + unauthenticated /mcp refused (linux-camN MCP surface, #1066)"
fi

# (ac) realtime-isolation drift (issue 899) -- WARNING only for now ------------------------------
# Surfaces the issue-899 realtime state at the acceptance gate. Two facts, read in ONE ssh call:
#   * whether the running kernel is PREEMPT_RT (defect 1 -- the fleet is NOT yet, so this is
#     informational, never a FAIL);
#   * whether the xhci capture IRQ is routed OFF the isolated grab core on a stock kernel (defect 3
#     -- the fix lives in vstack:rig/core/src/affinity.rs setup_irq_affinity and lands on the next fleet redeploy).
# Scope (deliberate, WARN-only surfacing): it grades the REPRESENTATIVE first capture IRQ (head -1)
# -- the fleet has one xhci host-controller IRQ, and setup_irq_affinity writes the same mask to every
# matching IRQ, so the first is representative of the routing decision. It also derives the grab core
# as cpulist_max(/sys/.../isolated), i.e. the AUTO-derived isolated core -- the same core the binary
# pins unless the CAMERA_BOX_CAPTURE_CORE ops override is set (not used on the fleet).
# WARN-only, inserted BEFORE (q) per .claude/rules/provisioning-scripts.md (the (q)-last invariant).
# A box still running the pre-899 binary WARNs here (capture IRQ on the grab core); the flip to a
# hard FAIL is a documented follow-up gated on the fleet redeploy (docs/runbooks/899-realtime-isolation.md).
rtrc=0
RT_STATE="$(ssh_box '
  rt=0; { grep -q PREEMPT_RT /proc/version || [ "$(cat /sys/kernel/realtime 2>/dev/null)" = "1" ]; } && rt=1
  iso="$(cat /sys/devices/system/cpu/isolated 2>/dev/null)"
  irqn="$(grep -iE "xhci|ehci|ohci|uvcvideo" /proc/interrupts 2>/dev/null | head -1 | sed "s/:.*//" | tr -d " ")"
  irql=""; [ -n "$irqn" ] && irql="$(cat /proc/irq/$irqn/smp_affinity_list 2>/dev/null)"
  printf "%s\n%s\n%s\n%s\n" "$rt" "$iso" "$irqn" "$irql"
')" || rtrc=$?
if [ "$rtrc" -ne 0 ]; then
  warn "could not read realtime-isolation state (ssh rc=$rtrc) -- issue-899 check (ac) incomplete"
else
  RT_FLAG="$(printf '%s' "$RT_STATE" | sed -n 1p)"
  RT_ISO="$(printf '%s' "$RT_STATE" | sed -n 2p)"
  RT_IRQN="$(printf '%s' "$RT_STATE" | sed -n 3p)"
  RT_IRQL="$(printf '%s' "$RT_STATE" | sed -n 4p)"
  RT_CORE="$(cpulist_max "$RT_ISO")"
  RT_VERDICT="$(rt_irq_placement_verdict "$RT_FLAG" "$RT_IRQL" "$RT_CORE")"
  # Defect 1: report the kernel preemption model (never a FAIL -- the fleet is not RT yet).
  if [ "$RT_FLAG" = "1" ]; then
    ok "kernel is PREEMPT_RT -- the SCHED_FIFO priorities + IRQ placement are fully honoured (issue 899 defect 1)"
  else
    warn "kernel is NOT PREEMPT_RT (stock voluntary-preempt); a hardirq can preempt even the prio-90 grab -- see docs/runbooks/899-realtime-isolation.md (issue 899 defect 1)"
  fi
  # Defect 3: capture-IRQ placement relative to the isolated grab core.
  case "$RT_VERDICT" in
    ok-off-grab)
      ok "capture IRQ ${RT_IRQN:-?} routed OFF the isolated grab core ${RT_CORE:-?} (list=${RT_IRQL:-?}) on a stock kernel (issue 899 defect 3)" ;;
    ok-on-grab)
      ok "capture IRQ ${RT_IRQN:-?} co-located on the isolated core ${RT_CORE:-?} on a PREEMPT_RT kernel (issue 899 defect 3)" ;;
    drift-on-grab)
      warn "capture IRQ ${RT_IRQN:-?} is on the isolated grab core ${RT_CORE:-?} (list=${RT_IRQL:-?}) on a stock kernel -- redeploy the issue-899 binary to route it off (docs/runbooks/899-realtime-isolation.md, issue 899 defect 3)" ;;
    rt-off-grab)
      warn "PREEMPT_RT kernel but capture IRQ ${RT_IRQN:-?} is NOT co-located on the isolated core ${RT_CORE:-?} (list=${RT_IRQL:-?}) -- the RT co-location optimization is not applied (issue 899)" ;;
    *)
      warn "could not grade capture-IRQ placement (irq='${RT_IRQN:-}', list='${RT_IRQL:-}', core='${RT_CORE:-}') -- issue-899 check (ac) incomplete" ;;
  esac
fi

# (ad) provisioning netplan interface pin + no duplicate-IP link (#1155) ------------------------
# The provisioning netplan (setup-device.sh STEP 2 / create-usb-linux.sh chroot) must pin the LAN
# stanza to `match: name: "enp*"` (the PCI NIC), never `driver: "*"`. A `driver: "*"` match also
# claims a USB CDC-NCM camera link (bkshading, issue 808) -- giving it the box's static IP + a
# duplicate default route, which lands the dantesync PTP multicast join on the camera link and
# makes the box PTP-deaf (cam1 live incident 2026-08-20). TWO facets, both hard FAILs: (1) the
# installed /etc/netplan/01-netcfg.yaml must NOT carry a `driver: "*"` match line, and (2) no TWO
# interfaces may carry the box IP (the live proof the trap has not fired). A remote
# `[ -f ] && cat || echo <sentinel>` keeps ssh's own exit 0 on a missing file, so a non-zero ssh
# rc means genuine UNREACHABILITY (transport), distinct from "netplan absent". Inserted BEFORE (q)
# -- see .claude/rules/provisioning-scripts.md: (q) must remain the intentionally-LAST check.
adrc=0
NETPLAN_TEXT="$(ssh_box "if [ -f /etc/netplan/01-netcfg.yaml ]; then cat /etc/netplan/01-netcfg.yaml; else echo __NETPLAN_ABSENT__; fi")" || adrc=$?
IPBRIEF="$(ssh_box "ip -br addr show 2>/dev/null")" || adrc=$?
DUP_IF_COUNT="$(interfaces_sharing_ip "$IPBRIEF" "$IP")"
if [ "$adrc" -ne 0 ]; then
  fail "could not reach the box to read /etc/netplan/01-netcfg.yaml + interface addresses (ssh rc=$adrc)"
elif [ -z "$NETPLAN_TEXT" ] || [ "$NETPLAN_TEXT" = "__NETPLAN_ABSENT__" ]; then
  fail "/etc/netplan/01-netcfg.yaml is missing -- provisioning never wrote the LAN config (#1155)"
elif [ "$(netplan_driver_wildcard_count "$NETPLAN_TEXT")" != "0" ]; then
  fail "netplan LAN stanza still matches the driver wildcard -- a USB camera link (enx*/cdc_ncm) will steal the box IP + default route and make the box PTP-deaf; pin it to name: \"enp*\" (#1155)"
elif [ "$DUP_IF_COUNT" -gt 1 ]; then
  fail "the box IP $IP is carried by $DUP_IF_COUNT interfaces ($(printf '%s' "$IPBRIEF" | awk -v ip="$IP/" 'index($0, ip){print $1}' | paste -sd, -)) -- a USB camera link has a duplicate IP + default route; PTP will land on the wrong link (#1155)"
else
  ok "netplan LAN stanza pinned to name: \"enp*\" and the box IP $IP is on a single interface (#1155)"
fi

# (ae) NTP-client DSCP marking: nftables OUTPUT-mangle rule + boot oneshot (dantesync issue 52) ----
# dantesync's Linux NTP client (rsntp) creates its socket internally, so it cannot setsockopt(
# IP_TOS): the client REQUESTS toward the master (udp dport 123) ship UNMARKED, while the master's
# replies are EF-marked by dantesync src/dscp.rs. setup-device.sh STEP 17c installs a dedicated
# `table ip dantesync_dscp` OUTPUT-mangle rule (dscp ef) + the dantesync-dscp oneshot that applies
# it at boot, so the venue MikroTik CRS switches (TRUST-L3) prioritise the request direction too.
# This proves the rule is LIVE (nft) AND the oneshot is enabled+active post-reboot. Inserted BEFORE
# (q) -- see .claude/rules/provisioning-scripts.md ((q) stays the LAST check). Uses fail() (a hard
# FAIL), so it never trips the check_q_is_wired (q)-to-EOF no-fail slice (it is above (q)). FAILs
# loud if nftables is absent, the rule is missing, or the oneshot is not enabled/active.
aerc=0
DSCP_BLOCK="$(ssh_box "$(dscp_nft_gather_remote_snippet)")" || aerc=$?
DSCP_VERDICT="$(dscp_nft_verdict "$DSCP_BLOCK")"
if [ "$aerc" -ne 0 ]; then
  fail "could not reach the box to read the nftables DSCP rule + dantesync-dscp.service state (ssh rc=$aerc, dantesync issue 52)"
elif [ "$DSCP_VERDICT" != "ok" ]; then
  fail "NTP-client DSCP marking not provisioned: $(printf '%s' "$DSCP_VERDICT" | tr '\n' ' ' | sed 's/FAIL: //g')"
else
  ok "NTP-client DSCP marking live: dantesync_dscp nftables rule present + dantesync-dscp.service enabled+active (dantesync issue 52)"
fi

# (ap) NDI egress pacing: fq maxrate root qdisc live + boot unit enabled (issue 1242) -- HARD FAIL --
# All seven cameras hand their frame to NDI on the same grid instant, so their line-rate bursts
# reach strih-snv together (its USB NIC answers with PAUSE storms). setup-device.sh's
# [egress-pacing] sub-step installs cambox-egress-pacing.service, which paces the default-route
# interface at boot with the ONE declaration in scripts/lib/cambox-egress-pacing.sh. This reads
# the live qdisc tree + its filters (issue 1387: NDI paced under 1:1, the JPEG XS class 1:2 and its
# fw filter), the unit state and what setup-device installed (the boot script's
# executable bit + shebang, the functional-line sha256 of the script and of the unit) in one
# read-only ssh round trip. It FAILs a
# missing/drifted qdisc, a missing / non-executable / stale boot script, a unit that differs from
# the checked-in systemd/ one, a unit that is not enabled (a hand-applied qdisc does not survive a
# reboot) or a failed unit -- each named with the fix that matches it. Placed right after (ae) and
# BEFORE (q): pytest executes the (ao)..(an) and (an)..(q) slices of this file, so a block there
# would break them. fail() only, never a warn.
aprc=0
PACING_BLOCK="$(ssh_box "$(cambox_egress_pacing_gather_remote_snippet)")" || aprc=$?
PACING_VERDICT="$(cambox_egress_pacing_provision_verdict "$PACING_BLOCK")"
if [ "$aprc" -ne 0 ]; then
  fail "could not reach the box to read the NDI egress pacing qdisc + ${CAMBOX_EGRESS_PACING_SERVICE_NAME}.service state (ssh rc=$aprc, issue 1242)"
elif [ "$PACING_VERDICT" != "ok" ]; then
  fail "NDI egress pacing: $(cambox_egress_pacing_verdict_oneline "$PACING_VERDICT") (issue 1242)"
else
  ok "NDI egress pacing live: $(cambox_egress_pacing_block_field "$PACING_BLOCK" PACING_IFACE) $(cambox_egress_pacing_verdict "$(cambox_egress_pacing_block_field "$PACING_BLOCK" PACING_QDISC)" "$(cambox_egress_pacing_block_field "$PACING_BLOCK" PACING_FILTER)" | sed 's/^OK //') + ${CAMBOX_EGRESS_PACING_SERVICE_NAME}.service installed + enabled (issues 1242, 1387)"
fi

# (af) v4l2-ctl installed AND runnable (v4l-utils runtime dependency, issue 1213) ------------------
# setup-device.sh's STEP 16 apt-get line ALREADY lists v4l-utils, but that whole install line is
# guarded by `2>/dev/null || true`, which silently swallows a per-box apt failure -- cam3/cam4 were
# found live missing v4l2-ctl despite the script listing the package. v4l2-ctl is the exact tool
# that diagnosed cam1's grabber (issue 1198, issuecomment-5445719243: stop camera-box, read the
# device directly with v4l2-ctl --stream-mmap, compare) -- without it on the healthy control boxes,
# a card-vs-cable verdict cannot be run at all. Confirm it is actually present AND runnable, not
# just that the apt-get step didn't error -- the same "trust but verify" gate as the (x)/(x2)
# ffmpeg/mpv checks above. Fails loud NAMING the missing package (v4l-utils), never a silent
# measured zero (.claude/rules/imag-ssh-remote-tool-preflight.md's discipline, applied here to the
# provisioning-time acceptance gate). Inserted BEFORE (q) -- see
# .claude/rules/provisioning-scripts.md: (q) must remain the intentionally-LAST check.
afrc=0
V4L2CTL_VERSION_LINE="$(ssh_box "v4l2-ctl --version 2>/dev/null | head -1")" || afrc=$?
if [ "$afrc" -eq 0 ] && [ -n "$V4L2CTL_VERSION_LINE" ]; then
  ok "v4l2-ctl present and runnable ($V4L2CTL_VERSION_LINE) -- v4l-utils runtime dependency (issue 1213)"
else
  fail "v4l2-ctl not found/runnable on PATH (ssh rc=$afrc) -- v4l-utils is missing even though \
setup-device.sh's STEP 16 apt-get line lists it (a silently-swallowed apt failure, issue 1213); \
reprovision the box or run: apt-get install -y v4l-utils"
fi

# (ag) ethtool installed (NIC tuning runtime dependency, issue 1240) --------------------------------
# setup-device.sh's STEP 16 apt-get line ALREADY lists ethtool, but that whole install line is
# guarded by `2>/dev/null || true` -- the SAME silently-swallowed-apt-failure class as (af) v4l2-ctl
# (issue 1213). Worse here: the NIC tuning (since issue 1577 dstack's NIC standard setter, graded by
# (bd)) needs ethtool, and the old per-call `2>/dev/null || true` guards let a box missing ethtool run
# with NO NIC tuning applied at all, with zero error anywhere -- cam3 was found live missing it
# entirely, having run for years this way. `command -v` alone proves the binary is
# present and on PATH, the same minimal probe (t) fuser already uses above. Fails loud NAMING the
# missing package (ethtool), never a silent measured zero
# (.claude/rules/imag-ssh-remote-tool-preflight.md's discipline, applied here to the
# provisioning-time acceptance gate). Inserted BEFORE (q) -- see
# .claude/rules/provisioning-scripts.md: (q) must remain the intentionally-LAST check.
agrc=0
ETHTOOL_PATH="$(ssh_box "command -v ethtool 2>/dev/null")" || agrc=$?
if [ "$agrc" -eq 0 ] && [ -n "$ETHTOOL_PATH" ]; then
  ok "ethtool present ($ETHTOOL_PATH) -- NIC tuning runtime dependency (issue 1240)"
else
  fail "ethtool not found on PATH (ssh rc=$agrc) -- ethtool is missing even though \
setup-device.sh's STEP 16 apt-get line lists it (a silently-swallowed apt failure, issue 1240); \
setup-device.sh's own EEE/flow-control tuning is ALSO guarded by || true, so NIC tuning has been \
silently skipped on this box; reprovision the box or run: apt-get install -y ethtool"
fi

# (ah) per-thread realtime policy (issue 899 defect 2) -- HARD FAIL -----------------------------
# Locks the issue-899-defect-2 fix: the appliance unit must carry NO process-wide
# CPUSchedulingPolicy (it forced EVERY thread to SCHED_FIFO prio 50 on the isolated core --
# measured on cam1: 27 FIFO threads -- instead of the SCHED_OTHER the design intended), AND the
# LIVE camera-box process must show only a handful of SCHED_FIFO threads (the binary now raises
# FIFO per-thread via vstack:rig/core/src/affinity.rs set_current_thread_realtime only on the capture+emit hot
# path). Two facts, read in ONE ssh call: (1) does the deployed base unit have an uncommented
# CPUSchedulingPolicy directive (grep excludes '#'-comment lines -- the corrected honest note
# mentions it in prose); (2) how many SCHED_FIFO threads (ps -L class == FF) the running
# camera-box process has. Graded by the pure rt_thread_policy_verdict against rt_fifo_thread_ceiling.
# Inserted BEFORE (q) per .claude/rules/provisioning-scripts.md (the (q)-last invariant).
ahrc=0
RT_POL_STATE="$(ssh_box '
  haspol=0
  grep -qE "^[[:space:]]*CPUSchedulingPolicy[[:space:]]*=" /etc/systemd/system/vcapture.service 2>/dev/null && haspol=1
  cbpid="$(pgrep -x vcapture 2>/dev/null | head -1)"
  fifo=""
  [ -n "$cbpid" ] && fifo="$(ps -L -o class=,rtprio= -p "$cbpid" 2>/dev/null | tr "\n" ";")"
  printf "%s\n%s\n%s\n" "$haspol" "$fifo" "$cbpid"
')" || ahrc=$?
if [ "$ahrc" -ne 0 ]; then
  fail "could not read per-thread realtime policy state (ssh rc=$ahrc) -- issue-899 check (ah) incomplete"
else
  RT_HASPOL="$(printf '%s' "$RT_POL_STATE" | sed -n 1p)"
  RT_FIFO="$(printf '%s' "$RT_POL_STATE" | sed -n 2p)"
  RT_CBPID="$(printf '%s' "$RT_POL_STATE" | sed -n 3p)"
  if [ -n "$RT_FIFO" ]; then RT_FIFO="$(tr ';' '\n' <<<"$RT_FIFO" | rt_hot_fifo_count)"; fi
  RT_CEIL="$(rt_fifo_thread_ceiling)"
  RT_POL_VERDICT="$(rt_thread_policy_verdict "$RT_HASPOL" "$RT_FIFO" "$RT_CEIL")"
  case "$RT_POL_VERDICT" in
    ok)
      ok "per-thread realtime policy honest: unit has no process-wide CPUSchedulingPolicy and the camera-box process has ${RT_FIFO} SCHED_FIFO thread(s) (<= ${RT_CEIL}) -- only the capture+emit hot path is FIFO (issue 899 defect 2)" ;;
    ok-config-only)
      warn "unit has no process-wide CPUSchedulingPolicy (issue 899 defect 2 fix present), but the live SCHED_FIFO thread count is unreadable (camera-box not running? pid='${RT_CBPID:-none}') -- (ah) live-thread facet incomplete; liveness is another check's job" ;;
    unit-has-process-wide-fifo)
      fail "vcapture.service still sets a process-wide CPUSchedulingPolicy -- every thread inherits SCHED_FIFO on the isolated core (the pre-899 defect 2, ~27 threads on cam1); re-provision with the current setup-device.sh (docs/runbooks/899-realtime-isolation.md, issue 899 defect 2)" ;;
    too-many-fifo-threads:*)
      fail "the live camera-box process has ${RT_POL_VERDICT#too-many-fifo-threads:} SCHED_FIFO threads (> ${RT_CEIL}) -- the process-wide FIFO policy is still in effect (pre-899 defect 2, was ~27 on cam1); only the capture+emit hot path should be FIFO (issue 899 defect 2)" ;;
    no-fifo-thread)
      fail "the live camera-box process (pid ${RT_CBPID:-?}) has ZERO SCHED_FIFO threads -- the binary's per-thread FIFO raise silently failed (missing CAP_SYS_NICE? re-run STEP 9 setcap 'cap_sys_nice,cap_ipc_lock+ep'), so the capture+emit grab lost its realtime priority (issue 899 defect 2)" ;;
    *)
      warn "could not grade per-thread realtime policy (haspol='${RT_HASPOL}', fifo='${RT_FIFO}', pid='${RT_CBPID:-none}') -- issue-899 check (ah) incomplete" ;;
  esac
fi

# (ai) persistent journal effective (#1309) -- HARD FAIL ----------------------------------------
# The 2026-09-13 P0 wedge (a cambox goes half-dead after a bkshading-relay (re)start) was diagnosed
# twice BY INFERENCE ONLY because the journal is runtime-only on this ro-root/tmpfs-/var/log box, so
# the owner's emergency power-cycle destroys the evidence. This check certifies the journal is now
# PERSISTENT so `journalctl -b -1` survives a power-cycle: (1) the journald drop-in carries
# Storage=persistent + a bounded SystemMaxUse, AND (2) /var/log/journal is a real ext4 partition
# (LABEL cambox-journal), not the volatile tmpfs. Graded by the pure log_diet_journal_persistent_verdict
# against $LOG_DIET_STATE already gathered at (s)/(u) -- no extra ssh round trip. HARD FAIL: a box
# that would lose the next wedge to a power-cycle must NOT pass acceptance -- reflash via
# create-usb-linux.sh (which lays the partition) if it fails. Inserted BEFORE (q) per
# .claude/rules/provisioning-scripts.md (the (q)-last invariant).
if [ -z "${LOG_DIET_STATE:-}" ]; then
  fail "could not read journal-persistence state over SSH -- cannot certify the #1309 persistent journal is applied"
else
  JOURNAL_PERSIST_VERDICT="$(log_diet_journal_persistent_verdict "$LOG_DIET_STATE")"
  if [ "$JOURNAL_PERSIST_VERDICT" = "ok" ]; then
    ok "persistent journal effective: Storage=persistent + SystemMaxUse=${LOG_DIET_JOURNALD_SYSTEM_MAX} drop-in and /var/log/journal is a real ext4 partition -- \`journalctl -b -1\` survives a power-cycle (#1309)"
  else
    while IFS= read -r _reason; do
      [ -n "$_reason" ] && fail "persistent journal: ${_reason#FAIL: }"
    done <<< "$JOURNAL_PERSIST_VERDICT"
  fi
fi

# (aj) on-box management-liveness self-heal installed + enabled (#1309) -- HARD FAIL ------------
# The 2026-09-13 half-dead wedge left the box unreachable/unrepairable remotely with no local
# recovery path. setup-device.sh now installs a systemd timer that probes sshd's own loopback banner
# every 2 min and self-heals (restart ssh + remoteos-mcp) once it is dead N times in a row. This
# check certifies that safety net is present + enabled (reboot-survival): the generated script exists
# and is executable, AND cambox-mgmt-selfcheck.timer reports is-enabled == enabled (enable-only per
# provisioning-scripts.md, so we assert ENABLED, not is-active). Inserted BEFORE (q) per the
# (q)-last invariant.
ajrc=0
MGMT_STATE="$(ssh_box "
  printf 'SCRIPT_X=%s\n' \"\$(test -x '$MGMT_LIVENESS_SCRIPT_PATH' && echo yes || echo no)\"
  printf 'TIMER_ENABLED=%s\n' \"\$(systemctl is-enabled '$MGMT_LIVENESS_TIMER_UNIT_NAME' 2>/dev/null)\"
")" || ajrc=$?
if [ "$ajrc" -ne 0 ] || [ -z "$MGMT_STATE" ]; then
  fail "could not read the #1309 mgmt-selfcheck state over SSH (ssh rc=$ajrc) -- cannot certify the on-box ssh self-heal is installed"
else
  MGMT_SCRIPT_X="$(printf '%s\n' "$MGMT_STATE" | sed -n 's/^SCRIPT_X=//p')"
  MGMT_TIMER_ENABLED="$(printf '%s\n' "$MGMT_STATE" | sed -n 's/^TIMER_ENABLED=//p')"
  if [ "$MGMT_SCRIPT_X" = "yes" ] && [ "$MGMT_TIMER_ENABLED" = "enabled" ]; then
    ok "on-box mgmt-liveness self-heal installed + enabled (${MGMT_LIVENESS_TIMER_UNIT_NAME}, ssh-banner probe every ${MGMT_LIVENESS_TIMER_INTERVAL}) -- #1309"
  else
    [ "$MGMT_SCRIPT_X" = "yes" ] || fail "the #1309 mgmt-selfcheck script is missing/not executable at ${MGMT_LIVENESS_SCRIPT_PATH} -- re-provision with the current setup-device.sh"
    [ "$MGMT_TIMER_ENABLED" = "enabled" ] || fail "${MGMT_LIVENESS_TIMER_UNIT_NAME} is not enabled (is-enabled='${MGMT_TIMER_ENABLED:-<none>}') -- the box has NO local ssh self-heal for the #1309 half-dead wedge"
  fi
fi

# (ak) off-box remote logging effective: netconsole + systemd-journal-upload (#1311) -- HARD FAIL --
# The #1309 on-STICK persistent journal (the (ai) check) is useless the moment the stick itself
# drops off the bus (the half-dead wedge) -- it dies WITH the medium. setup-device.sh's
# [remote-logging] sub-step arms two off-box transports so the NEXT stick death is diagnosable:
# netconsole ships kernel printk over UDP from kernel memory (the ONLY transport that survives the
# fs dropping out), and systemd-journal-upload forwards the rich journal to the sink. The sink is THIS
# box's own venue strih, resolved from the venue fact files (remote_log_sink_ip, issue 1394 -- never
# dev1). This proves both are LIVE + reboot-surviving: the netconsole oneshot enabled+active with a
# live configfs target to that sink, and the journal uploader enabled with its URL + a ro-root-safe
# /run cursor (see scripts/lib/remote-logging.sh for the fail-closed verdict; an unresolvable sink
# FAILs). Inserted BEFORE (q) -- see
# .claude/rules/provisioning-scripts.md ((q) stays the LAST check). Uses fail() (a hard FAIL), so it
# never trips the check_q_is_wired (q)-to-EOF no-fail slice (it is above (q)).
akrc=0
REMOTELOG_BLOCK="$(ssh_box "$(remote_log_gather_remote_snippet)")" || akrc=$?
REMOTELOG_SINK="$(remote_log_sink_ip "$CAMERA_NAME")" || REMOTELOG_SINK=""   # the reason goes to stderr
# issue 1569: the files carry strih.lan, and the box must resolve it to the venue strih above
REMOTELOG_HOST="$(remote_log_sink_host "$CAMERA_NAME")" || REMOTELOG_HOST="<unresolved>"   # never empty: that is the IPv4-only verdict
REMOTELOG_VERDICT="$(remote_log_verdict "$REMOTELOG_BLOCK" "$REMOTELOG_SINK" "$REMOTELOG_HOST")"
if [ "$akrc" -ne 0 ]; then
  fail "could not reach the box to read the netconsole + systemd-journal-upload state (ssh rc=$akrc, #1311)"
elif [ "$REMOTELOG_VERDICT" != "ok" ]; then
  fail "off-box remote logging not provisioned: $(printf '%s' "$REMOTELOG_VERDICT" | tr '\n' ' ' | sed 's/FAIL: //g')"
else
  ok "off-box remote logging live: netconsole armed -> ${REMOTELOG_SINK}:${REMOTE_LOG_NETCONSOLE_PORT} + systemd-journal-upload -> $(remote_log_journal_url "${REMOTELOG_HOST:-$REMOTELOG_SINK}") (${REMOTELOG_HOST:-the sink} = this box's venue strih; the next #1309 stick death ships its kernel+journal off-box, #1311, issue 1394)"
fi

# (be) tally light over USB (issue 1578) -- HARD FAIL --------------------------------------------------
# The service runs on every cambox (it waits quietly with no light plugged in), so it must be the
# pinned tally release's copy (issue 1599), enabled and active. Before (an), which a test runs from its
# marker to (q).
berc=0
TALLY_BLOCK="$(ssh_box "$(cambox_tally_gather_snippet)")" || berc=$?
TALLY_WANT="" TALLY_FW_WANT="" TALLY_VERDICT=""
if [ "$berc" -eq 0 ]; then   # the release is read (fetched once into the tree) only for a box that answered
  TALLY_WANT="$(cambox_tally_want_sha "$HERE/.." "$CAMERA_NAME")" || TALLY_WANT=""
  TALLY_FW_WANT="$(tally_fw_want "$HERE/..")" || TALLY_FW_WANT=""
  TALLY_VERDICT="$(cambox_tally_verdict "$TALLY_BLOCK" "$TALLY_WANT" "$TALLY_FW_WANT")"
fi
if [ "$berc" -ne 0 ]; then
  fail "could not read cambox-tally over SSH (rc=$berc, issue 1578)"
elif [ -z "$TALLY_WANT" ] || [ -z "$TALLY_FW_WANT" ]; then
  fail "tally light over USB: the pinned tally release (scripts/tally-release.pin) could not be read (above) -- nothing to grade against (issue 1599)"
elif [ "$TALLY_VERDICT" != "ok" ]; then
  fail "tally light over USB: $TALLY_VERDICT -- re-run setup-device.sh or scripts/cambox-tally-deploy.sh (issue 1599)"
else
  read -r TALLY_FW_V TALLY_TAG _ <<<"$TALLY_FW_WANT"
  ok "tally light over USB: cambox-tally of the tally release $TALLY_TAG installed, enabled and running, firmware v$TALLY_FW_V + flashers + 0600 credential (issue 1599)"
fi
# Issue 1606: its rig-service contract v2 on :9247 (cambox_tally_contract_verdict), read in the same
# gather. OFF (PUT /api/state, dcontroller's Map) is the service's own state: a WARN that says so (kept
# across a restart only: RuntimeDirectoryPreserve=restart in camera-box's drop-in).
if [ "$berc" -eq 0 ]; then
  TALLY_API="$(cambox_tally_contract_verdict "$TALLY_BLOCK" "$HERE/.." "$CAMERA_NAME")"
  case "${TALLY_API%% *}" in
  on) ok "tally contract API: :${TALLY_CONTRACT_PORT}/api/status answers contract 2, state on, machine ${TALLY_API#on } (issue 1606)" ;;
  off) warn "tally contract API: :${TALLY_CONTRACT_PORT}/api/status reads state OFF, machine ${TALLY_API#off }: switched off through PUT /api/state (dcontroller); the light runs on its own WiFi. The off is kept in /run on the read-only root: a restart keeps it, a stop/start or a reboot starts it on (issue 1606)" ;;
  *) fail "tally contract API: :${TALLY_CONTRACT_PORT}/api/status ${TALLY_API#fail } -- re-run setup-device.sh or scripts/cambox-tally-deploy.sh (issue 1606)" ;;
  esac
fi

# (bh) the autofocus service (issue 1634) -- HARD FAIL, only on a camera the pin names --------------------
bhw=0 bhrc=0
autofocus_wanted "$HERE/.." "$CAMERA_NAME" || bhw=$?
if [ "$bhw" -gt 1 ]; then
  fail "autofocus: scripts/autofocus-release.pin could not be read (above, issue 1634)"
elif [ "$bhw" -eq 0 ]; then
  AF_BLOCK="$(ssh_box "$(autofocus_gather_snippet)")" || bhrc=$?
  AF_VERDICT="$(autofocus_verdict "$AF_BLOCK" "$HERE/.." "$CAMERA_NAME")"
  if [ "$bhrc" -ne 0 ]; then
    fail "could not read autofocus over SSH (rc=$bhrc, issue 1634)"
  elif [ "${AF_VERDICT%% *}" = ok ]; then
    ok "autofocus ${AF_VERDICT#ok } (version, state): the pinned release, enabled and running (issue 1634)"
  else
    fail "autofocus: ${AF_VERDICT#fail } -- re-run setup-device.sh or scripts/cambox-autofocus-deploy.sh (issue 1634)"
  fi
fi

# (bi) the CPU weights (issue 1629) -- HARD FAIL ---------------------------------------------------------
birc=0
BI_BLOCK="$(ssh_box "$(vcapture_weight_gather_snippet)")" || birc=$?
BI_VERDICT="$(vcapture_weight_verdict "$BI_BLOCK")"
if [ "$birc" -ne 0 ]; then
  fail "could not read the CPU weights over SSH (rc=$birc, issue 1629)"
elif [ "${BI_VERDICT%% *}" = ok ]; then
  ok "CPU weights: ${BI_VERDICT#ok } (issue 1629)"
else
  fail "CPU weights: ${BI_VERDICT#fail } -- re-run setup-device.sh or deploy-fleet.sh (issue 1629)"
fi

# (bg) who drives the HDMI (vstack issue 51) -- HARD FAIL ----------------------------------------------
# One read-only ssh gather, graded by scripts/vdisplay_cambox_grade.py: the same rows as
# scripts/vdisplay-install.sh --verify, without its API read from dev1 and without the capture read.
bgrc=0 BG_ROWS=""
BG_BLOCK="$(ssh_box "$(vdisplay_cambox_gather_snippet)")" \
  && BG_ROWS="$(vdisplay_cambox_rows "$HERE/.." "$CAMERA_NAME" "$BG_BLOCK")" || bgrc=$?
if [ "$bgrc" -ne 0 ] || [ -z "$BG_ROWS" ]; then
  fail "could not read who drives the HDMI (rc=$bgrc, vstack issue 51)"
else
  while IFS='|' read -r bg_state bg_text; do
    case "$bg_state" in
    OK) ok "display owner: $bg_text" ;;
    NOTE) warn "display owner: $bg_text" ;;
    *) fail "display owner: $bg_text -- scripts/vdisplay-install.sh --apply --box $CAMERA_NAME (vstack issue 51)" ;;
    esac
  done <<<"$BG_ROWS"
fi

# (bf) the machine service (issue 1602) -- HARD FAIL ---------------------------------------------------
# One read-only ssh gather, graded by scripts/mediabox_status_grade.py: the same rows as
# scripts/mediabox-status-deploy.sh --verify. A declared service whose unit is missing FAILs by name.
bfrc=0 BF_ROWS=""
BF_GATHER="$(mediabox_status_gather_snippet "$HERE/.." "$CAMERA_NAME")" \
  && BF_BLOCK="$(ssh_box "$BF_GATHER")" \
  && BF_ROWS="$(mediabox_status_rows "$HERE/.." "$CAMERA_NAME" "$BF_BLOCK")" || bfrc=$?
if [ "$bfrc" -ne 0 ] || [ -z "$BF_ROWS" ]; then
  fail "could not read the machine service state (rc=$bfrc, issue 1602)"
else
  while IFS='|' read -r bf_state bf_text; do
    case "$bf_state" in
    OK) ok "machine service: $bf_text" ;;
    NOTE) warn "machine service: $bf_text" ;;
    *) fail "machine service: $bf_text -- scripts/mediabox-status-deploy.sh --apply --box $CAMERA_NAME (issue 1602)" ;;
    esac
  done <<<"$BF_ROWS"
fi

# (bk) the self-install (issue 1791) -- HARD FAIL on a camera of scripts/mediabox-install-boxes.txt ------
bkrc=0
BK_BLOCK="$(ssh_box "$(mediabox_install_gather_snippet)")" || bkrc=$?
if [ "$bkrc" -ne 0 ] || [ -z "$BK_BLOCK" ]; then
  fail "could not read the self-install (ssh rc=$bkrc, issue 1791)"
else
  BK_ROW="$(mediabox_install_grade_row "$HERE/.." "$CAMERA_NAME" "$BK_BLOCK")"
  case "$BK_ROW" in
  OK\|*) ok "${BK_ROW#*|}" ;;
  NOTE\|*) warn "${BK_ROW#*|}" ;;
  *) fail "${BK_ROW#*|} (issue 1791)" ;;
  esac
fi

# (bl) our own NDI library (issue 1791) -- HARD FAIL -----------------------------------------------------
if BL_SHA="$(ssh_box "sha256sum $NSTACK_LIB 2>/dev/null | cut -d' ' -f1")"; then
  BL_ROW="$(nstack_grade_row "$HERE/.." "$BL_SHA")"
  case "$BL_ROW" in OK\|*) ok "${BL_ROW#*|}" ;; *) fail "${BL_ROW#*|} (issue 1791)" ;; esac
else
  fail "could not read $NSTACK_LIB (ssh, issue 1791)"
fi

# (bd) dstack's NIC standard (issue 1577) -- HARD FAIL -------------------------------------------------
# setup-device STEP 14 installs dstack's pinned standard, checker and setter + the cambox launcher and
# applies it. One read-only ssh gather (the expected sha256 computed here from the pin, the gather
# embedded by declare -f, the --no-dante list derived on the box), graded by the lib's pure verdict. Inserted after the (ak) check and
# before the (bc) one, outside the slices other tests EXECUTE. No comment line here may start with a
# check marker (the slice tests cut at one).
bdrc=0
BD_BLOCK="$(ssh_box "$(nic_standard_gather_snippet "$HERE/.." cambox)")" || bdrc=$?
bd_fact() { printf '%s\n' "$BD_BLOCK" | sed -n "s/^$1=//p" | tail -n 1; }
if [ "$bdrc" -ne 0 ] || [ -z "$BD_BLOCK" ]; then
  fail "could not read dstack's NIC standard state (ssh rc=$bdrc, issue 1577)"
elif BD_V="$(nic_standard_verdict "$(bd_fact nicstd_files)" "$(bd_fact nicstd_apply)" "$(bd_fact nicstd_udev)" \
    "$(bd_fact nicstd_check_rc)" "$(bd_fact nicstd_fail)")"; then
  ok "dstack's NIC standard: ${BD_V}"
else
  fail "dstack's NIC standard: ${BD_V} -- re-run setup-device STEP 14, or on a live box install + apply it inside a verified rw window (issue 1577)"
fi

# (bc) the declared intercom mode (issue 1566) -- HARD FAIL --------------------------------------------
# What runs must be the camera's declared mode: one read-only ssh gather (the mode drop-in, the loaded
# and running camera-box value, the intercom-cambox unit, the owners of the card and UDP 6980), graded
# by the lib. Inserted after the (ak) check and before the (bb) one, outside the slices other tests
# EXECUTE. No comment line here may start with a check marker (the slice tests cut at one).
BC_MODE="$(cambox_intercom_mode "$CAMERA_NAME")" || BC_MODE=""   # the reason goes to stderr
cambox_intercom_read_box() { ssh_box "$(cambox_intercom_gather_remote_snippet)"; }
BC_EXPECT=""
if [ "$BC_MODE" = service ]; then
  # the pinned package, staged here the way the switch program stages it (an empty answer = FAIL below)
  BC_EXPECT="$(cambox_intercom_expect "$HERE/.." "$CAMERA_NAME")" || BC_EXPECT=""
fi
BC_V="$(cambox_intercom_verify_reads "$BC_MODE" "$CAMERA_NAME" "$BC_EXPECT")"
BC_NOTE="$(cambox_intercom_test_note "$HERE/.." "$CAMERA_NAME")" \
  || fail "the intercom TEST build declaration is not valid (${CAMBOX_INTERCOM_TEST_PIN}, the reason is above, issue 1566)"
BC_READ="${BC_V##* }"
if [ "$BC_READ" -gt 1 ] 2>/dev/null; then BC_READ=" (on read ${BC_READ} of ${CAMBOX_INTERCOM_VERIFY_READS})"; else BC_READ=""; fi
case "$BC_V" in
  "ok "*)
    if [ "$BC_MODE" = service ]; then BC_RUNS=""; else BC_RUNS="; this mode does not run it"; fi
    ok "intercom mode ${BC_MODE}: the drop-in, camera-box, the service unit and the owners of the card and UDP ${CAMBOX_INTERCOM_PORT} fit it${BC_READ}${BC_NOTE:+ (${BC_NOTE}${BC_RUNS})} (issue 1566)" ;;
  "ok-rig "*)
    ok "intercom mode ${BC_MODE}, stopped for now by the rig's TEST direct feed; rig-mode.sh event brings the declared mode back${BC_READ}${BC_NOTE:+ (${BC_NOTE})} (issue 1566)" ;;
  "ok-off "*)
    ok "intercom mode ${BC_MODE}: the service runs and was switched off by its own on/off, so nobody holds the card and UDP ${CAMBOX_INTERCOM_PORT}${BC_READ}${BC_NOTE:+ (${BC_NOTE})} (issue 1602)" ;;
  "FAIL: could not read the intercom state "*)
    fail "${BC_V#FAIL: } (issue 1566)" ;;
  *)
    while IFS= read -r _reason; do
      [ -n "$_reason" ] && fail "intercom mode ${BC_MODE:-<none>}: ${_reason#FAIL: }${BC_NOTE:+ (${BC_NOTE})} (issue 1566)"
    done <<< "$BC_V" ;;
esac

# (bb) the camera's USB-C link file (issue 1452) -- HARD FAIL ------------------------------------------
# shading v0.2.x drives the camera over REST on its USB CDC-NCM link; the relay reads the camera's address
# from systemd-networkd's lease of that link. One read-only ssh gather, graded by the camera-link lib.
# Inserted after the (ak) check and before the (ba) one, outside the slices other tests EXECUTE. No comment
# line here may start with a check marker (the slice tests cut at one).
bbrc=0
BB_BLOCK="$(ssh_box "$(bkshading_camera_link_gather_snippet)")" || bbrc=$?
BB_V="$(bkshading_camera_link_verdict "$BB_BLOCK")"
if [ "$bbrc" -ne 0 ]; then
  fail "could not read the camera link state (ssh rc=$bbrc, issue 1452)"
elif [ "$BB_V" = ok ]; then
  ok "the camera's USB-C link file is the shading contract's, systemd-networkd enabled, no route or DNS through the camera (issue 1452)"
else
  while IFS= read -r _reason; do
    [ -n "$_reason" ] && fail "camera link: ${_reason#FAIL: } (issue 1452)"
  done <<< "$BB_V"
fi

# (ba) dsync PTP NIC (issue 1439) -- HARD FAIL ----------------------------------------------------------
# ROZHODNUTE 1.11.2026: dsync binds PTP to the box's LAN NIC, never to the first IPv4 interface it
# lists: the bkshading USB camera link took the join on cam1, 20.8.2026. One read-only ssh gather: the LAN
# NIC resolved on the box, the unit's ExecStart and dsync's own /status, graded by the lib (the shared
# dsync_iface_verdict). Inserted after the (ak) check and before the (az) one, outside the slices other
# tests EXECUTE. No comment line here may start with a check marker (the slice tests cut at one).
barc=0
BA_BLOCK="$(ssh_box "$(cambox_dsync_gather_remote_snippet)")" || barc=$?
BA_V="$(cambox_dsync_verify_verdict "$BA_BLOCK")"
if [ "$barc" -ne 0 ]; then
  fail "could not read the dsync PTP NIC (ssh rc=$barc, issue 1439)"
else
  case "$BA_V" in
    ok:*) ok "dsync PTP bound to + joined on the LAN NIC ${BA_V#ok:} (--interface, issue 1439)" ;;
    *) fail "dsync PTP NIC: ${BA_V} -- ok = --interface <LAN NIC> in dsync.service and joined there; fix a live box with scripts/cambox-ro-units-apply.sh --apply --box <name> (it restarts dsync once), or re-run setup-device.sh (issue 1439)" ;;
  esac
fi

# (ba) dsync grandmaster allowlist (issue 1553) -- HARD FAIL ---------------------------------------
# setup-device STEP 17 writes the camera's venue grandmaster into /etc/dsync/config.json. One read-only
# ssh read of that file, graded against the same venue lookup. Placed before the cameraman preview
# check, outside the slices other tests EXECUTE; the .bak cruft check stays last.
barc=0
BA_CFG="$(ssh_box "cat /etc/dsync/config.json 2>/dev/null")" || barc=$?
BA_WANT="$(dantesync_fleet_camera_gm_host "$CAMERA_NAME")" || BA_WANT=""   # the reason goes to stderr
BA_V="$(dantesync_fleet_gm_allowlist_verdict "$BA_CFG" "$BA_WANT")"
if [ -z "$BA_WANT" ]; then
  fail "no venue grandmaster for ${CAMERA_NAME} from the fact files in scripts/strih-boxes/ (issue 1553)"
elif [ "$barc" -ne 0 ] || [ -z "$BA_CFG" ]; then
  fail "could not read /etc/dsync/config.json (ssh rc=$barc, issue 1553)"
elif [ "$BA_V" = ok ]; then
  ok "dsync gm_allowlist = [${BA_WANT}], the venue grandmaster (issue 1553)"
else
  fail "dsync gm_allowlist reads ${BA_V}, the venue grandmaster is ${BA_WANT} -- re-run setup-device STEP 17 (or set system.gm_allowlist to [\"${BA_WANT}\"] and restart dsync) (issue 1553)"
fi

# (az) cameraman preview capped at 1080p (issue 1387) -- HARD FAIL ---------------------------------
# cam5's monitor prefers 4K60 in its EDID and read "no signal" through the SNV production (1.11.2026).
# setup-device STEP 10 puts video=1920x1080@60 on the kernel cmdline; it takes effect at the next
# power-on, never a remote reboot. One read-only ssh: the running cmdline and the fb0 size. Inserted
# after the (ak) check and before the (ay) one, outside the slices other tests EXECUTE.
azrc=0
AZ_BLOCK="$(ssh_box "cat /proc/cmdline 2>/dev/null; echo --fb--; cat /sys/class/graphics/fb0/virtual_size 2>/dev/null || true")" || azrc=$?
AZ_V="$(preview_cap_verdict "${AZ_BLOCK%%--fb--*}" "$(case "$AZ_BLOCK" in *--fb--*) printf '%s' "${AZ_BLOCK#*--fb--}" ;; esac)")"
if [ "$azrc" -ne 0 ] || [ -z "$AZ_BLOCK" ]; then
  fail "could not read the kernel cmdline / fb0 size (ssh rc=$azrc, issue 1387)"
elif [ "$AZ_V" = ok ]; then
  ok "cameraman preview capped: video=1920x1080@60 on the kernel cmdline, fb0 within 1920x1080 (issue 1387)"
elif [ "$AZ_V" = no-flag ]; then
  fail "kernel cmdline lacks video=1920x1080@60 -- a 4K-preferring monitor reads 'no signal'; re-run setup-device STEP 10, the cap applies at the next power-on (never a remote reboot) (issue 1387)"
else
  fail "fb0 is not capped ($AZ_V) although the cmdline carries the cap -- check the box after its next power-on (issue 1387)"
fi

# (ay) the JPEG XS link target (issue 1387) -- HARD FAIL ------------------------------------------
# camera-box sends its JPEG XS copy to CAMERA_BOX_JXS_TARGET. The hand-made target lived in a /run
# drop-in and a reboot dropped it. The declared target (the venue strih's STRIH_IP + this camera's
# STRIH_JXS_CAMERAS port, or none) must be the persistent drop-in, the loaded unit env and the running
# process's environ; one read-only ssh gather, graded by the lib. Inserted after the (ak) check and before
# the (ax) one: outside the slices other tests EXECUTE, before the .bak cruft check, which stays last. No
# comment line here may start with a check marker (the slice tests cut at one).
ayrc=0
JXS_BLOCK="$(ssh_box "$(cambox_jxs_gather_remote_snippet)")" || ayrc=$?
JXS_WANT="$(cambox_jxs_target "$CAMERA_NAME")" || JXS_WANT=""   # the reason goes to stderr
JXS_WANTD="$(cambox_jxs_datagram "$CAMERA_NAME")" || JXS_WANTD=""   # issue 1543; the reason goes to stderr
JXS_WANTR="$(cambox_jxs_resend_hold "$CAMERA_NAME")" || JXS_WANTR=""   # issue 1553; the reason goes to stderr
JXS_WANTN="$(cambox_jxs_target_name "$CAMERA_NAME")" || JXS_WANTN=""   # issue 1599; the reason goes to stderr
JXS_VERDICT="$(cambox_jxs_verdict "$JXS_BLOCK" "$JXS_WANT" "${JXS_WANTD:-unparsed}" "${JXS_WANTR:-unparsed}" "${JXS_WANTN:-unparsed}")"
if [ "$ayrc" -ne 0 ]; then
  fail "could not reach the box to read the JPEG XS link target (ssh rc=$ayrc, issue 1387)"
elif [ "$JXS_VERDICT" != "ok" ]; then
  fail "JPEG XS link target: $(cambox_jxs_verdict_oneline "$JXS_VERDICT")"
elif [ "$JXS_WANT" = none ]; then
  ok "JPEG XS link: none declared for this camera by its venue -- NDI only, no drop-in, no target loaded or running (issue 1387)$(cambox_jxs_saved_note "$JXS_BLOCK")"
else
  ok "JPEG XS link target ${JXS_WANT} (this box's venue strih), datagram ${JXS_WANTD}, resend $([ "$JXS_WANTR" = 0 ] && echo off || echo "hold ${JXS_WANTR} ms, live counters on"): persistent drop-in, loaded and running (issue 1387, 1543, 1553)$(cambox_jxs_saved_note "$JXS_BLOCK")"
fi
# (bl) vcapture's saved config (issue 1643) -- the place that keeps it HARD FAIL, a saved target elsewhere WARN ----
# A config saved over :8896 wins over the drop-in graded in the check above. Inserted before the (ax) check.
blrc=0
VSTATE_BLOCK="$(ssh_box "$(vcapture_state_gather_snippet)")" || blrc=$?
VSTATE_VERDICT="$(vcapture_state_verdict "$VSTATE_BLOCK")"
if [ "$blrc" -ne 0 ]; then
  fail "could not read where vcapture keeps its saved config (ssh rc=$blrc, issue 1643)"
elif [ "$VSTATE_VERDICT" != ok ]; then
  fail "$VSTATE_VERDICT; fix: scripts/deploy-fleet.sh or setup-device.sh writes state.conf (issue 1643)"
else
  ok "vcapture keeps a saved config over a reboot (issue 1643)"
fi
JXS_OTHER="$(cambox_jxs_saved_other "$JXS_BLOCK" "$JXS_WANT" "$JXS_WANTN")"
[ -z "$JXS_OTHER" ] || warn "JPEG XS link: $JXS_OTHER"

# (ax) which strih this cambox follows (issue 1431) -- HARD FAIL -------------------------------------
# strih.lan is the ONE switch at a joint event: the intercom target, the dantesync NTP server, the bkshading
# relay registration and the cameraman preview all follow what it resolves to ON this box. One read-only ssh
# gather (getent ahostsv4), graded on dev1 against the strih-role fact files. Inserted after the (ak)
# check and before the (aw) one: outside the slices other tests EXECUTE, and before the .bak cruft check,
# which stays last. No comment line here may start with a check marker (the slice tests cut at one).
axrc=0
STRIH_FOLLOW_IP="$(ssh_box "$(strih_follow_gather_remote_snippet)")" || axrc=$?
STRIH_FOLLOW_IP="$(printf '%s' "$STRIH_FOLLOW_IP" | tr -d '[:space:]')"
STRIH_FOLLOW_VERDICT="$(strih_follow_verdict "$STRIH_FOLLOW_IP")"
if [ "$axrc" -ne 0 ]; then
  fail "could not read which strih this box follows over ssh (rc=$axrc, issue 1431)"
else
  case "$STRIH_FOLLOW_VERDICT" in
    ok*)
      IFS=$'\t' read -r _ STRIH_FOLLOW_BOX _ <<<"$STRIH_FOLLOW_VERDICT"
      ok "this cambox follows ${STRIH_FOLLOW_BOX}: strih.lan resolves to ${STRIH_FOLLOW_IP} on the box (intercom, shading, preview, clock -- issue 1431)" ;;
    *) fail "which strih this box follows: ${STRIH_FOLLOW_VERDICT#FAIL: } (issue 1431)" ;;
  esac
fi

# (aw) fleet kernel line (issue 1446) -- HARD FAIL -------------------------------------------------
# Every cambox runs ONE kernel line per release (issue 1598: the gather names the box's os-release
# release; resolute = linux-lowlatency-7.0): the HWE image + lowlatency-kernel (preempt=full), installed as
# linux-lowlatency-hwe-24.04 (rt_kernel_flavour, the decision create-usb-linux.sh installs and
# scripts/rt-kernel-upgrade.sh plans). A box built from an old stick boots the GA 6.8 line, which (k)
# and (av) cannot see. One read-only ssh gather of the running kernel, the boot command line and the
# two metas' dpkg facts, graded on dev1 by the lib's pure rt_kernel_line_verdict (fail-closed).
# Inserted after (ak), before (av): outside every slice pytest executes, and before (q).
awrc=0
KLINE_BLOCK="$(ssh_box "$(rt_kernel_line_gather_remote_snippet)")" || awrc=$?
if [ "$awrc" -ne 0 ] || [ -z "$KLINE_BLOCK" ]; then
  fail "could not read the kernel line over SSH (rc=$awrc) -- cannot certify this box runs the fleet kernel line (issue 1446)"
else
  KLINE_VERDICT="$(rt_kernel_line_verdict "$KLINE_BLOCK")" || true
  case "$KLINE_VERDICT" in
    OK:*) ok "fleet kernel line: ${KLINE_VERDICT#OK: } (issue 1446)" ;;
    *)
      _aw_fails=0
      while IFS= read -r _reason; do
        if [ -n "$_reason" ]; then
          case "$_reason" in
            *"could not be read"* | *"cannot read"*) fail "fleet kernel line: ${_reason#FAIL: } (issue 1446)" ;;
            *) fail "fleet kernel line: ${_reason#FAIL: } -- move the box with scripts/rt-kernel-upgrade.sh --box $IP (reboot-class, owner-approved per box), never setup-device.sh (issue 1446)" ;;
          esac
          _aw_fails=$((_aw_fails + 1))
        fi
      done <<<"$KLINE_VERDICT"
      if [ "$_aw_fails" -eq 0 ]; then fail "fleet kernel line: the verdict was empty -- cannot certify this box runs the fleet kernel line (issue 1446)"; fi
      ;;
  esac
fi

# (av) display GPU driven (issue 1446) -- HARD FAIL ------------------------------------------------
# cam5/cam6/cam7 carry the N150 GPU 8086:46d4, which the fleet kernel 6.8.0-142's i915 does not list,
# so it had no driver: the cameraman HDMI preview then lived only on the firmware framebuffer, which
# exists only when a monitor was on at power-on, and a monitor plugged in later stayed dark (cam5,
# 16.10.2026). /dev/fb0 is not the signal (a driven box with no monitor has none). One read-only ssh
# gather of the PCI display controllers + the running kernel, graded on dev1 by the SAME lib's pure
# display_gpu_verdict (fail-closed). Inserted after (ak), before (au): outside every slice pytest
# executes, and before (q), which stays last.
avrc=0
GPU_BLOCK="$(ssh_box "$(display_gpu_gather_remote_snippet)")" || avrc=$?
if [ "$avrc" -ne 0 ] || [ -z "$GPU_BLOCK" ]; then
  fail "could not read the PCI display controllers over SSH (rc=$avrc) -- cannot certify the HDMI preview has a GPU driver (issue 1446)"
else
  GPU_VERDICT="$(display_gpu_verdict "$GPU_BLOCK")" || true
  case "$GPU_VERDICT" in
    OK:*) ok "display GPU driven: ${GPU_VERDICT#OK: } -- a monitor plugged in at any time lights the HDMI preview (issue 1446)" ;;
    *)
      _av_fails=0
      while IFS= read -r _reason; do
        if [ -n "$_reason" ]; then fail "display GPU: ${_reason#FAIL: }"; _av_fails=$((_av_fails + 1)); fi
      done <<<"$GPU_VERDICT"
      if [ "$_av_fails" -eq 0 ]; then fail "display GPU: the verdict was empty -- cannot certify the HDMI preview has a GPU driver (issue 1446)"; fi
      ;;
  esac
fi

# (au) housekeeping cpus (issue 1367) -- HARD FAIL -------------------------------------------------
# systemd PID 1 and every unit it starts ran on the issue-1198 reserved capture-IRQ core: on cam5
# (15.10.2026) 65 of 102 capture-phase re-seeds landed within 1 s of a unit start. setup-device.sh
# `[housekeeping-cpus]` writes the manager CPUAffinity drop-in through scripts/lib/cambox-housekeeping-cpus.sh;
# this reads the drop-in, PID 1's running mask, the loaded camera-box IRQ setup, a 2 s interrupt
# sample and the default IRQ affinity back (one read-only ssh gather) and grades them with
# the SAME lib's pure cambox_hk_verdict. Inserted after (ak), before (at): outside every slice pytest
# executes, and before (q), which stays last.
aurc=0
HK_BLOCK="$(ssh_box "$(cambox_hk_gather_remote_snippet)")" || aurc=$?
if [ "$aurc" -ne 0 ] || [ -z "$HK_BLOCK" ]; then
  fail "could not read the cpu state over SSH (rc=$aurc) -- cannot certify PID 1 is off the capture-IRQ core (issue 1367)"
else
  HK_VERDICT="$(cambox_hk_verdict "$HK_BLOCK")"
  case "$HK_VERDICT" in
    ok) ok "housekeeping cpus: the systemd manager CPUAffinity drop-in in place, PID 1 off the capture core and the capture-IRQ core; units started from now on inherit it, running services keep their mask until they restart (issue 1367)" ;;
    ok-none:*) ok "housekeeping cpus: ${HK_VERDICT#ok-none: } -- nothing to provision (issue 1367)" ;;
    *)
      while IFS= read -r _reason; do
        [ -n "$_reason" ] && fail "housekeeping cpus: ${_reason#FAIL: }"
      done <<<"$HK_VERDICT"
      ;;
  esac
fi

# (at) zram swap (issue 1428) -- HARD FAIL ---------------------------------------------------------
# Owner 14.10.2026: every Linux box carries swap. A cambox swaps to compressed RAM (its root runs
# read-only with no swap partition): systemd-zram-generator + the camera-box drop-in from scripts/lib/cambox-zram.sh,
# which setup-device.sh `[zram-swap]` and create-usb-linux.sh write. One read-only ssh gather, graded by
# the SAME lib's pure cambox_zram_verdict (fail-closed). Inserted after (ak), before (as): outside the
# slices pytest executes ((as)..(ar), (ar)..(al), (aq)..(ao), (ao)..(an), (an)..(q)) and before (q), which stays last.
atrc=0
ZRAM_BLOCK="$(ssh_box "$(cambox_zram_gather_remote_snippet)")" || atrc=$?
if [ "$atrc" -ne 0 ] || [ -z "$ZRAM_BLOCK" ]; then
  fail "could not read the zram swap state over SSH (rc=$atrc) -- cannot certify the box's swap (issue 1428)"
else
  ZRAM_VERDICT="$(cambox_zram_verdict "$ZRAM_BLOCK")"
  if [ "$ZRAM_VERDICT" = "ok" ]; then
    ok "zram swap active (>= ${CAMBOX_ZRAM_MIN_PERCENT}% of RAM, ${CAMBOX_ZRAM_PACKAGE} + the camera-box drop-in), no other swap (issue 1428)"
  else
    while IFS= read -r _reason; do
      [ -n "$_reason" ] && fail "zram swap: ${_reason#FAIL: }"
    done <<<"$ZRAM_VERDICT"
  fi
fi

# (as) the rig time zone (issue 1415) -- HARD FAIL -------------------------------------------------
# Every freshly provisioned box used to run the image default Etc/UTC. setup-device.sh STEP 1 and
# create-usb-linux.sh now point /etc/localtime at the rig zone through scripts/lib/rig-timezone.sh;
# this reads the link back over ssh (rig_timezone_gather_cmd, self-contained, never timedatectl,
# whose read-back lies on the read-only root) and grades it with the SAME lib's rig_timezone_verdict.
# Inserted after (ak), before (ar): outside the slices other tests EXECUTE ((ar)..(al), (aq)..(ao),
# (ao)..(an), (an)..(q)) and before the .bak cruft check, which stays last.
asrc=0
TZ_BOX="$(ssh_box "$(rig_timezone_gather_cmd)")" || asrc=$?
TZ_BOX="${TZ_BOX%%$'\n'*}"
if [ "$asrc" -ne 0 ]; then
  fail "could not read /etc/localtime over SSH (rc=$asrc) -- cannot certify the rig time zone ${RIG_TIMEZONE} (issue 1415)"
else
  TZ_AS_VERDICT="$(rig_timezone_verdict "$TZ_BOX")" || true
  if [ "$TZ_AS_VERDICT" = "OK" ]; then
    ok "time zone ${TZ_BOX}: /etc/localtime links to the rig zone -- local clocks on the box (issue 1415)"
  else
    fail "time zone: ${TZ_AS_VERDICT#FAIL: } -- re-run setup-device.sh (STEP 1 writes it)"
  fi
fi

# (ar) read-only-root unit set (issue 1394) -- HARD FAIL -------------------------------------------
# 8.10.2026 every cambox read `degraded`: logrotate kept its state on the read-only root (fails
# every 15 min, /var/log not rotated), apt-daily(-upgrade) failed every pass with their timers only
# disabled, and the issue-1311 netconsole oneshot never retried a boot-time miss. setup-device.sh
# writes the fixes; scripts/cambox-ro-units-apply.sh brings a live box up to date. One read-only ssh
# gather (cambox_ro_units_gather_remote_snippet), graded by the pure cambox_ro_units_verdict from the
# SAME lib, against the ro-root canon and remote-logging.sh. HARD FAIL (fail-closed on an unreadable
# fact). Inserted after (ak), before (al): outside the slices pytest executes ((aq)..(ao),
# (ao)..(an), (an)..(q)) and before the .bak cruft check, which stays last.
arrc=0
RO_UNITS_BLOCK="$(ssh_box "$(cambox_ro_units_gather_remote_snippet)")" || arrc=$?
if [ "$arrc" -ne 0 ] || [ -z "$RO_UNITS_BLOCK" ]; then
  fail "could not read the read-only-root unit state over SSH (rc=$arrc) -- cannot certify logrotate / the apt masks / the netconsole retry (issue 1394)"
else
  RO_UNITS_VERDICT="$(cambox_ro_units_verdict "$RO_UNITS_BLOCK")"
  if [ "$RO_UNITS_VERDICT" = "ok" ]; then
    ok "read-only-root unit set in place: logrotate keeps its state in /run (last run success), the four apt units masked + inactive, netconsole retries on failure (issue 1394)"
  else
    while IFS= read -r _reason; do
      [ -n "$_reason" ] && fail "read-only-root units: ${_reason#FAIL: }"
    done <<<"$RO_UNITS_VERDICT"
  fi
fi

# (al) named `cam-box` UEFI boot entry leads BootOrder (#1066 D6) -- HARD FAIL --------------------
# The box must boot its internal disk via a named NVRAM entry, NOT the AMI firmware USB auto-entry
# (which failed on cam2 after a warm reboot -> firmware setup screen). setup-device.sh STEP 17d
# creates the `cam-box` entry in the box's OWN NVRAM and makes it lead BootOrder; this proves it took
# effect post-reboot. Graded by the pure efi_entry_verdict. HARD FAIL (test-strictness): the entry
# absent, not leading, OR efibootmgr unreadable/absent (a non-EFI box) all fail -- a box that would
# drop to the firmware menu on the next warm reboot must NOT pass acceptance. Issue 1311: it reads
# `efibootmgr -v` and the /boot/efi PARTUUID, so a leading entry with a firmware-mangled VenHw()
# path (cam2, 24.9.2026) or one on a stale ESP GUID FAILs too. Inserted BEFORE (q) per
# .claude/rules/provisioning-scripts.md (the (q)-last invariant).
alrc=0
EFI_ENTRIES="$(ssh_box "efibootmgr -v 2>/dev/null")" || alrc=$?
# The ESP the cam-box entry must point at: the /boot/efi mount (STEP 18's fstab carries it; on the
# create-usb layout it is partition 1 of the root disk, the one setup-device STEP 17d reads).
EFI_ESP_PARTUUID="$(ssh_box 'blkid -s PARTUUID -o value "$(findmnt -no SOURCE /boot/efi)" 2>/dev/null' 2>/dev/null)" || EFI_ESP_PARTUUID=""
if [ "$alrc" -ne 0 ] || [ -z "$EFI_ENTRIES" ]; then
  fail "could not read UEFI boot entries over SSH (efibootmgr rc=$alrc, empty=$([ -z "$EFI_ENTRIES" ] && echo yes || echo no)) -- cannot certify the named 'cam-box' entry leads BootOrder (#1066 D6). An unreadable/absent efibootmgr output is a FAIL (test-strictness): a non-EFI box, or a missing efibootmgr, must not silently pass."
elif [ -z "$EFI_ESP_PARTUUID" ]; then
  # Issue 1311 review: without the ESP GUID a stale entry from a previous install (right HD() shape
  # and loader, old GUID) would certify -- an unreadable input is a FAIL (test-strictness).
  fail "could not read the /boot/efi PARTUUID over SSH (is /boot/efi mounted? blkid output empty) -- cannot certify the 'cam-box' entry points at THIS disk's ESP rather than a stale one (issue 1311)"
else
  EFI_AL_VERDICT="$(efi_entry_verdict "$EFI_ENTRIES" "$EFI_ESP_PARTUUID")"
  if [ "$EFI_AL_VERDICT" = "ok" ]; then
    ok "named UEFI boot entry 'cam-box' present, HD() path on the ESP (PARTUUID '${EFI_ESP_PARTUUID:-unread}'), AND leads BootOrder -- the box boots its internal disk without depending on the AMI USB auto-entry (#1066 D6, issue 1311)"
  else
    fail "UEFI boot entry: ${EFI_AL_VERDICT#FAIL: }"
  fi
fi

# (am) bkshading-relay blast-radius ceiling + info logging (#1309) -- HARD FAIL -----------------
# The 2026-09-13/15 half-dead-cambox class lands right after bkshading-relay activity. This certifies
# two #1309 mitigations on the box that RUNS the relay: (1) the unit's TasksMax caps the relay
# cgroup's tasks far below the box pid space, so a relay fork/thread runaway can never starve sshd;
# (2) the relay LOGS at info -- a running relay that emits ZERO journal lines this boot (the exact
# 2026-09-15 symptom) is a deployed binary predating info-by-default logging, and a "crash after two
# SETs" would be undiagnosable. A box WITHOUT the relay provisioned is `na` (never a fail -- not
# every cambox has bkshading); a disabled/inactive relay (the TEST-mode default) skips the logging
# assertion. Graded by the pure relay_blast_radius_verdict. Inserted BEFORE (q) per
# .claude/rules/provisioning-scripts.md (the (q)-last invariant).
amrc=0
RELAY_STATE="$(ssh_box '
  en="$(systemctl is-enabled bkshading-relay 2>/dev/null)"
  present=no; case "$en" in enabled|disabled|static|indirect|masked) present=yes ;; esac
  act="$(systemctl is-active bkshading-relay 2>/dev/null)"
  tm="$(systemctl show -p TasksMax --value bkshading-relay 2>/dev/null)"
  lines=0
  if [ "$act" = active ]; then
    lines="$(journalctl -u bkshading-relay -b --no-pager 2>/dev/null | grep -cE "bkshading-relay starting|gphoto2 command|camera online|camera offline|startup camera detect" || true)"
  fi
  printf "PRESENT=%s\nACTIVE=%s\nTASKSMAX=%s\nLINES=%s\n" "$present" "$act" "$tm" "$lines"
')" || amrc=$?
if [ "$amrc" -ne 0 ]; then
  fail "could not read bkshading-relay state over SSH (rc=$amrc) -- cannot certify the #1309 relay TasksMax ceiling + info logging"
else
  R_PRESENT="$(printf '%s\n' "$RELAY_STATE" | sed -n 's/^PRESENT=//p')"
  R_ACTIVE="$(printf '%s\n' "$RELAY_STATE" | sed -n 's/^ACTIVE=//p')"
  R_TM="$(printf '%s\n' "$RELAY_STATE" | sed -n 's/^TASKSMAX=//p')"
  R_LINES="$(printf '%s\n' "$RELAY_STATE" | sed -n 's/^LINES=//p')"
  RELAY_VERDICT="$(relay_blast_radius_verdict "$R_PRESENT" "$R_TM" "$R_ACTIVE" "$R_LINES" "$RELAY_TASKSMAX_CEILING")"
  case "$RELAY_VERDICT" in
    na) ok "bkshading-relay not provisioned on this box -- #1309 TasksMax/logging check n/a" ;;
    ok)
      if [ "$R_ACTIVE" = active ]; then
        ok "bkshading-relay blast-radius bounded: TasksMax=${R_TM} (<= ${RELAY_TASKSMAX_CEILING}) + logging at info (${R_LINES} lines this boot) -- #1309"
      else
        ok "bkshading-relay blast-radius bounded: TasksMax=${R_TM} (<= ${RELAY_TASKSMAX_CEILING}); unit present but ${R_ACTIVE:-inactive} (TEST-mode default), logging asserted when active -- #1309"
      fi ;;
    FAIL:*) fail "bkshading-relay: ${RELAY_VERDICT#FAIL: }" ;;
    *) fail "could not grade bkshading-relay state (verdict='${RELAY_VERDICT}', present='${R_PRESENT}')" ;;
  esac
fi

# (aq) no GRUB menu and no countdown (#1394) -- HARD FAIL ----------------------------------------
# A cambox boots straight to Linux (owner ROZHODNUTÉ issuecomment-5913502328: cam6 sat in the GRUB
# menu with a 30 s recordfail countdown). Reads the box's GENERATED /boot/grub/grub.cfg -- what the
# firmware really boots -- and grades it with the pure grub_fast_boot_cfg_verdict: the menu hidden
# with timeout 0, and the recordfail branch (every menuentry saves the flag on every boot and only
# grub-common, masked on the appliance, clears it -- so every boot after the first takes this branch)
# also at timeout 0. An unreadable or empty
# grub.cfg is a FAIL (test-strictness). Inserted after the relay blast-radius check and before the
# relay provisioning check, per .claude/rules/provisioning-scripts.md: the .bak cruft check stays
# last, and pytest executes the slices from the relay provisioning check onwards, so no new block
# may sit inside them.
aqrc=0
GRUB_CFG_TEXT="$(ssh_box "cat /boot/grub/grub.cfg")" || aqrc=$?
if [ "$aqrc" -ne 0 ] || [ -z "$GRUB_CFG_TEXT" ]; then
  fail "could not read /boot/grub/grub.cfg over SSH (rc=$aqrc, empty=$([ -z "$GRUB_CFG_TEXT" ] && echo yes || echo no)) -- cannot certify the box boots with no GRUB menu or countdown (#1394)"
else
  GRUB_AQ_VERDICT="$(grub_fast_boot_cfg_verdict "$GRUB_CFG_TEXT")"
  if [ "$GRUB_AQ_VERDICT" = "ok" ]; then
    ok "GRUB boots straight to Linux: menu hidden with timeout 0 and the recordfail timeout 0 (the branch every later boot takes) -- no menu, no countdown (#1394)"
  else
    fail "GRUB fast boot: ${GRUB_AQ_VERDICT#FAIL: }"
  fi
fi

# (ao) bkshading relay provisioned + enable-state matches the rig mode (issue 808) -- HARD FAIL -----
# The 24.9.2026 M.2 re-provisioning of cam1-4 came up with NO relay (no unit, no binary, no gphoto2)
# and nothing noticed: (am) grades a missing relay `na`. setup-device.sh's [bkshading-relay] sub-step
# now provisions it on every cambox through the ONE lib; this proves it after the reboot, read-only,
# graded by the SAME lib's pure verdict. The enable-state follows the rig mode (issue 1311): TEST =
# the relay roster (the source box + cam2) disabled, every other box enabled; EVENT = enabled. The
# mode is CAMERA_BOX_RIG_MODE when set, else read off cam2's painter state (rig-mode-state.sh) -- only a roster
# box needs it, and an unreadable mode for one FAILs (test-strictness). Inserted after (am) and
# BEFORE (an)/(q) per .claude/rules/provisioning-scripts.md (the (q)-last invariant; the (an) block
# is sliced to (q) and executed by test_ndi_discovery_1342.py, so nothing new goes between them).
# fail()/ok() only.
aorc=0
RELAY_PROV_BLOCK="$(ssh_box "$(bkshading_relay_provision_gather_remote_snippet)")" || aorc=$?
RELAY_SRC_BOX="$(camera_source_box 2>/dev/null || true)"
RELAY_PAINTER_BOX="$(bkshading_relay_roster_painter_box)"
RELAY_MODE="$(printf '%s' "${CAMERA_BOX_RIG_MODE:-}" | tr '[:upper:]' '[:lower:]')"
RELAY_MODE_SRC="CAMERA_BOX_RIG_MODE"
case "$RELAY_MODE" in
  test | event) ;;
  *)
    RELAY_MODE=unknown
    RELAY_MODE_SRC="cam2 painter state"
    if [ "$(bkshading_relay_expected_enable_state "$CAMERA_NAME" unknown "$RELAY_SRC_BOX" "$RELAY_PAINTER_BOX")" = unknown ]; then
      RELAY_PAINTER_IP="$(camera_resolve "$RELAY_PAINTER_BOX" >/dev/null 2>&1 && printf '%s' "$CAMERA_IP")" || RELAY_PAINTER_IP=""
      if [ -n "$RELAY_PAINTER_IP" ]; then
        RELAY_MODE_SNAP="$(ssh_ip "$RELAY_PAINTER_IP" "$(rig_mode_state_probe_remote_snippet)" 2>/dev/null)" || RELAY_MODE_SNAP=""
        RELAY_MODE="$(rig_mode_from_painter_snapshot "$RELAY_MODE_SNAP" | tr '[:upper:]' '[:lower:]')"
      fi
    fi
    ;;
esac
RELAY_EXPECTED="$(bkshading_relay_expected_enable_state "$CAMERA_NAME" "$RELAY_MODE" "$RELAY_SRC_BOX" "$RELAY_PAINTER_BOX")"
RELAY_ID_WANT="$(bkshading_relay_id_for_device "$CAMERA_NAME" || true)"
RELAY_PROV_VERDICT="$(bkshading_relay_provision_verdict "$RELAY_PROV_BLOCK" "$RELAY_EXPECTED" "$RELAY_ID_WANT" "$(bkshading_relay_pin_version "$CAMERA_NAME")")"
if [ "$aorc" -ne 0 ]; then
  fail "could not read the bkshading relay provisioning state over SSH (rc=$aorc, issue 808)"
elif [ "$RELAY_PROV_VERDICT" = ok ]; then
  ok "bkshading relay provisioned: binary + unit (byte-matches the repo) + env (registers as ${RELAY_ID_WANT} at strih.lan, issue 1431) + gphoto2, unit ${RELAY_EXPECTED} as rig mode '${RELAY_MODE}' (${RELAY_MODE_SRC}) wants -- issue 808"
else
  while IFS= read -r _reason; do
    [ -n "$_reason" ] && fail "bkshading relay: ${_reason#FAIL: } (rig mode '${RELAY_MODE}' from ${RELAY_MODE_SRC}, source box '${RELAY_SRC_BOX:-?}')"
  done <<< "$RELAY_PROV_VERDICT"
fi

# (an) NDI discovery receiver config (issue 1342) -- HARD FAIL -------------------------------------
# issue 1389 (ROZHODNUTÉ 5879261962): a cambox carries NO networks.ips at all. The camera-box service
# receives only `STRIH-SNV (interkom)` (the cameraman preview), which mDNS finds; any listed host would
# give it a TCP discovery connection whose teardown can abort camera-box inside libndi 6.3.2.
# setup-device.sh STEP 7 (and, on a live box, `scripts/lib/ndi-discovery.sh --cambox-apply`) removes
# the issue-1342 /etc/ndi/ndi-config.v1.json and its vcapture.service.d NDI_CONFIG_DIR drop-in. This
# grades both, read-only, in one ssh round trip: no config is ok; a config that lists ANY IP FAILs
# naming it (with or without the drop-in, which would load it again), as does a networks.discovery, a
# config that is not JSON, or a drop-in pointing NDI_CONFIG_DIR anywhere but /etc/ndi. Inserted BEFORE
# (q) per .claude/rules/provisioning-scripts.md (the (q)-last invariant); fail() only, never a warn.
anrc=0
NDI_DISC_BLOCK="$(ssh_box "$(ndi_discovery_gather_remote_snippet)")" || anrc=$?
NDI_DISC_CONF="$(ndi_discovery_block_section "$NDI_DISC_BLOCK" NDI_CONF)"
NDI_DISC_DROPIN="$(ndi_discovery_block_section "$NDI_DISC_BLOCK" NDI_DROPIN)"
NDI_DISC_VERDICT="$(ndi_discovery_cambox_verdict "$NDI_DISC_CONF" "$NDI_DISC_DROPIN")"
if [ "$anrc" -ne 0 ]; then
  fail "could not read the NDI receiver config over SSH (rc=$anrc, issue 1342)"
elif [ "$NDI_DISC_VERDICT" != "ok" ]; then
  fail "NDI receiver config on this cambox: $(ndi_discovery_verdict_oneline "$NDI_DISC_VERDICT") -- from dev1 pipe 'bash scripts/lib/ndi-discovery.sh --cambox-apply' into 'ssh root@<box> bash -s' (runbook: .claude/rules/ndi-discovery.md), or re-run setup-device.sh (issue 1389)"
else
  ok "NDI receiver config: no networks.ips on this cambox -- mDNS only (issue 1389)"
fi

# (q) .bak cruft drift -- WARNING only, never a FAIL (#453) -------------------------------------
# Reuses NDI_LS gathered in (g)/(o); a second ssh call lists the systemd drop-in dir. Inert
# cruft (ldconfig/systemd never load a .bak file) is surfaced so it's visible in verify-fleet.sh's
# rollup, but it must NEVER fail this box's acceptance gate -- setup-device.sh's cleanup_bak_cruft
# self-heals it on the box's next provisioning pass.
drc=0
DROPIN_LS="$(ssh_box "ls -1 /etc/systemd/system/vcapture.service.d 2>/dev/null")" || drc=$?
BAK_CRUFT="$(bak_cruft_report "$NDI_LS" "$DROPIN_LS")"
if [ "$drc" -ne 0 ]; then
  # A transient ssh failure (or a missing drop-in dir) must NOT be silently reported as "clean" --
  # surface it as a warning so it isn't mistaken for a verified-empty result. Still never a FAIL.
  warn "could not list the systemd drop-in dir (ssh/ls rc=$drc) -- .bak cruft check (q) is incomplete for that dir"
elif [ -n "$BAK_CRUFT" ]; then
  warn "stale .bak cruft present (inert -- setup-device.sh cleans this on the box's next provisioning pass, #453): $(printf '%s' "$BAK_CRUFT" | tr '\n' ' ')"
else
  ok "no stale .bak cruft under the NDI dir or the systemd drop-in dir"
fi

echo ""
if [ "$FAILS" -eq 0 ]; then
  echo -e "${GREEN}ALL CLEAR${NC} -- $NAME_UPPER passes every acceptance check (#454)."
  exit 0
fi
echo -e "${RED}VERIFY FAILED${NC} -- $FAILS check(s) failed on $NAME_UPPER. See [FAIL] lines above." >&2
exit 1
