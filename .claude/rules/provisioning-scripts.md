---
paths:
  - "scripts/setup-device.sh"
  - "scripts/create-usb-linux.sh"
  - "scripts/verify-device.sh"
  - "scripts/build-image.sh"
  - "scripts/lib/grub-fast-boot.sh"
  - "scripts/lib/rig-timezone.sh"
  - "tests/python/test_rig_timezone_1415.py"
  - "scripts/lib/ro-root.sh"
  - "scripts/lib/cambox-ro-units.sh"
  - "scripts/cambox-ro-units-apply.sh"
  - "tests/python/test_cambox_ro_units_1394.py"
  - "tests/setup_device_pure_functions.rs"
  - "tests/verify_device_pure_functions.rs"
---

# `setup-device.sh` / `verify-device.sh` — companion-script conventions (#863)

The full text of this rule is in `.claude/rules-reference/provisioning-scripts.md`, which is not loaded automatically: before you change this area, grep that file for the topic, or take the line number from the index, and read that section there.

## Index of the full text (line number: section)

- 5: The header comment list and `usage()`'s Checks block can DISAGREE — grep BOTH, trust neither alone (issue 1213)
- 17: A provisioning fix is done only when the FLEET read-back passes (issue 1394)
- 35: A cambox cable moved to its other NIC = re-run the live apply (15.11.2026, cam3)
- 44: PP cameras from dev1: no ssh route on some days
- 51: `setup-device.sh` never starts/restarts services live — it only writes files + `enable`s
- 62: Adding a NEW acceptance check to `verify-device.sh`? Insert it BEFORE check `(q)`, never after
- 76: `cam2-painter.service` + camera-box display ownership (#863)
- 88: Two commented-out prose lines that legitimately compose to a false test failure
- 99: Adding a new `vcapture.service.d` drop-in + its `verify-device.sh` acceptance check (#1087)
  - 108: **`setup-device.sh` write**: put the `cat > .../<name>.conf` heredoc INSIDE STEP 7, right beside the `genlock.conf` write — it shares STEP…
  - 114: **Drop-in-value parser** (pure, sourced + unit-tested): mirror `genlock_dropin_fps` EXACTLY — `printf '%s\n' "$1" | grep -oE…
  - 118: "Feature actually running" facet
  - 124: **Exec block**: insert it BEFORE the `# (q) .bak cruft drift` block (the (q)-last rule above), follow the (e) shape (`rc=0; X="$(ssh_box…
  - 129: The next free check letter is whatever the header/usage/exec sequence has NOT used (they are NOT strictly alphabetical in file order); grep…
- 135: Mirroring an imag `setup-imag.sh` provisioning STEP into `setup-device.sh` (#1066)
- 163: A WARN-using check inserted before (q) trips the (aa)-hard-gate test, which slices [aa..q] (#899)
- 180: "Before (q)" is not enough: pytest EXECUTES two slices of verify-device.sh (issue 1242)
- 218: Every cambox flow sets the rig time zone through ONE lib, never timedatectl (issue 1415)
- 237: Two-char check-letter scheme is now at (ac) (#899)
- 244: The netplan LAN stanza must match the NIC by NAME (`enp*`), never `driver: "*"` (#1155)
  - 250: Why (live incident 2026-08-20, cam1):
- 279: `setup-device.sh` re-run on an already-booted box: TWO separate root-writable defects, both live (#1289)
  - 285: The rw-remount CALL ran too late.
  - 296: A `curl -o` download can straight-up truncate a RUNNING binary in place.
  - 314: The general lesson for ANY future STEP that installs/replaces an executable this script (or `setup-imag.sh`) might be re-run against on an…
  - 323: The SAME defect existed in `setup-imag.sh`'s own dantesync install — ported the identical fix, plus one edge case unique to that script…
- 345: Rewriting a provisioning line that OTHER tests in the SAME file anchor on: run the WHOLE file + the old-vs-new literal sweep over EVERY…
- 368: The appliance has NO runtime-writable persistent location — persisting state needs a dedicated `nofail` partition (#1309)
  - 379: The #1309 persistent-journal pattern (reusable for any future persistent-state need):
  - 380: **create-usb-linux.sh** carves the partition from the disk TAIL: root `mkpart "root" ext4 513MiB -513MiB` (leave 512MiB) + `mkpart…
  - 385: The mount MUST be `nofail`
  - 389: **setup-device.sh** mounts it conditionally (`$(if blkid -L "<label>" …; then <fstab-line>; else echo "# reflash needed"; fi)` inside the…
  - 392: **verify-device.sh** HARD-FAILs a still-volatile box (fstype tmpfs, not the real ext4) with a "reflash via create-usb-linux.sh" hint — the…
  - 394: The fleet only gets it via a USB REFLASH
- 398: A pure `scripts/lib/*.sh` whose logic must RUN on a box with no repo libs: generate a self-contained on-box script that EMBEDS the pure fns…
- 414: A NEW provisioned systemd unit that uses `StateDirectory=` (or writes under `/var/lib`) FAILS on the read-only root — only…
  - 421: A `StateDirectory=<name>` directive makes systemd `mkdir /var/lib/<name>` at each start → fails `ReadOnlyFileSystem` on the ro root…
  - 435: The same applies to any `--save-state`/cursor/pidfile/cache path a provisioned daemon writes: a default under `/var/lib` (or any non-tmpfs…
  - 439: verify-device's acceptance check for such a unit should assert the redirect is in place (a `--save-state=/run/...` / a cleared…
- 444: Five defects the M.2 migration hit (issue 1311) -- the rules they leave behind
- 468: The bkshading relay is part of every cambox install (issue 808, 25.9.2026)
- 481: A cambox boots straight to Linux: no GRUB menu and no countdown, in ANY image (#1394)
  - 488: The recordfail timeout is the one that bites.
  - 495: **An empty value is not 0.** `set timeout=` (GRUB_TIMEOUT unset with a style) makes GRUB wait forever.
  - 498: Every image builder applies the lib to its `/etc/default/grub` before `update-grub`:
  - 512: `grub_fast_boot_apply` is set-or-append.
  - 515: verify-device `(aq)` grades the GENERATED `/boot/grub/grub.cfg`, never `/etc/default/grub`.
  - 521: **Fixtures** (`tests/fixtures/grub_fast_boot_1394/`): cam1's live cfg, and the timeout blocks Ubuntu's own `make_timeout` renders.
- 526: STEP 18's root line and tmpfs lines come from `scripts/lib/ro-root.sh` (issue 808)
  - 531: The written cambox fstab must stay byte-identical.
  - 535: The lib must not use grep/awk/sed
  - 537: `root_mount_is_readonly` stays DEFINED in `setup-device.sh` (a Rust test pins the definition there) but calls the lib's…
  - 541: The units a read-only root breaks: logrotate state, apt timers, netconsole retry (issue 1394)
    - 546: **logrotate** keeps `/var/lib/logrotate/status` on the root: every 15-min pass (the issue-679 timer) failed exit 3, so `/var/log` was not…
    - 551: **apt-daily(-upgrade)** exit 2 on every pass (`/var/lib/apt`), and a package upgrade re-enables a timer that is only DISABLED.
    - 558: **cambox-netconsole** (issue 1311) was a oneshot with no `Restart=`, so one missed arm at boot kept it failed until the next boot (cam1…
    - 561: **verify-device `(ar)`** grades all of it through `scripts/lib/cambox-ro-units.sh`: the drop-in byte-for-byte AND loaded (`DropInPaths`…
    - 566: An already-provisioned box is brought up to date WITHOUT a setup-device re-run
  - 605: The image builders write through the same lib (issue 1400)
- 631: A cambox swaps to compressed RAM (issue 1428)
- 654: systemd PID 1 and every unit stay off the capture-IRQ core (issue 1367)
- 680: vcapture goes first on the camera's CPU (issue 1629)
- 689: The cambox intercom mode in setup/verify (issue 1566)
- 698: Router entry (moved from CLAUDE.md, issue 1552)

<!-- rules-split 1f73c6b3 d121f1e1 82dad8fe 9ce6bc9e a5d6ccba d9d74283 1f8368f2 fa9d87c3 b6288bdf 89021f22 d1927427 5acca90a 6e84eb15 a3d49b2c df29a6ed d68dc513 8799ba93 9b52b1e7 b35424fb 30ac85f8 a513e6ea 5e7c65e5 0eb750a6 bd69917e c15515ec d46dc793 6ace1fa7 47d1b4f9 32c316f4 ff9b7026 ba1afbbf -->

## Newest sections, in full

## STEP 18's root line and tmpfs lines come from `scripts/lib/ro-root.sh` (issue 808)

### The units a read-only root breaks: logrotate state, apt timers, netconsole retry (issue 1394)

[… the earlier parts of this section are in the reference file]

- **verify-device `(ar)`** grades all of it through `scripts/lib/cambox-ro-units.sh`: the drop-in
  byte-for-byte AND loaded (`DropInPaths` names it), logrotate's last `Result` = success, each apt
  unit `masked` + `inactive` (a masked timer still running would elapse into its masked service and
  fail), the netconsole unit byte-identical with `Restart=on-failure` loaded. `(ak)` names a failed
  netconsole with its `Result`.
- **An already-provisioned box is brought up to date WITHOUT a setup-device re-run** by
  `scripts/cambox-ro-units-apply.sh --plan|--apply --box <name>` (or `--active` for
  `CAMERA_ACTIVE_SET`). The remote program writes inside ONE verified ro window
  (`.claude/rules/ro-window.md`, the sites table), the apt units stopped before it; then
  daemon-reload, reset-failed, one logrotate run, the netconsole restart, and an
  `is-system-running` = running read-back. A box without the issue-1311 unit gets a NOTE and no new unit (that box needs its
  setup-device re-run); the CLI's RESULT names it.
  - **Issue 1394 (the log sink):** the CLI resolves every box's venue strih sink
    (`remote_log_sink_ip`) before any box, and the same window re-points the issue-1311 logging files
    (`.claude/rules/cambox-remote-logging.md`); `--venue pp` dials the Poprad boxes at 10.76.9.x.
  - **It is a root write on a cambox, so `--apply` TAKES the rig lease for its whole run** (repo
    `camera-box-ro-units-apply`, a per-run id, released on EXIT/INT/TERM; a live foreign holder
    refuses the run before any box, a stale one is reclaimed). One box can take minutes (the
    netconsole arm waits for dev1), so a lease only READ once per run let an E2E start in between
    (review rounds 2-3, reproduced). Before EVERY box it also refuses (exit 1) while the rig is held
    otherwise (`rig_held_reason [stale] [own_run_id]` in `scripts/lib/rig-heartbeat.sh`: a fresh
    issue-281 heartbeat -- rig-mode.sh TEST takes no lease -- or a live lease that is not ours) or
    strih/stream record or stream (`stray_session_check_assert`, the shared rig-busy guard, run in a
    subshell so its `exit 1` returns to the CLI). A refusal mid-run stops before that box (never
    `continue`), and the RESULT names the boxes already done (`RESULT: in place on:`) and every
    untouched one. `--force-live` skips the lease and the guard loudly (supervisor-only). `--plan`
    runs no guard. A box named twice is applied once.
  - **The lease declares the rolling 15-min look-ahead, never the whole run** (review round 4,
    reproduced): `rig-busy-gate.sh` fails FAST (exit 44) on a holder whose `expected_release_at`
    lies past its 1800 s wait budget, so a "+60 min" declaration turned every full-path E2E that
    started during an apply red instead of making it wait. The per-box `rig_lease_refresh_if_mine`
    keeps rolling it. The run's lease id is set BEFORE the acquire, so a TERM while the holder is
    written still releases it. Holder notes for the :8890 consumers: `.claude/rules/rig-lease-http.md`.
  - **The RESULT tells two failures apart:** a box whose files landed but a step outside the rw
    window failed (the apt stop before it, the netconsole arm or a failed unit after it; named by its
    first `FAIL: [issue 1394]` line) and a box where the unit set did not land. A netconsole that cannot arm FAILS the box although
    `is-system-running` then reads running: a `Restart=on-failure` oneshot in auto-restart is
    `activating`, not `failed`.
  - **A failed unit is fixed by the apply, never by a setup-device re-run**: setup-device never runs
    `reset-failed`, and a cambox is never rebooted remotely. The `(ar)` hints say so.
  - **Tests point every rig input into tmp_path** (`RIG_LEASE_DIR`, `CAMERA_BOX_RIG_HEARTBEAT`,
    `CAMBOX_RO_UNITS_OBS_PHASE2_DIR` with a fake `obs_phase2.py`): on dev1 the real lease, heartbeat
    and OBS are live, on the CI runner there is no rig network.

### The image builders write through the same lib (issue 1400)

No script under `scripts/` except `ro-root.sh` may type an fstab-shaped tmpfs line for `/tmp`,
`/var/log`, `/var/tmp`, `/var/cache` or `/var/spool` (`tests/python/test_image_builder_fstab_1400.py`
scans every file, comment lines exempt; it also catches a whole fstab in ONE string literal after a
`\n` escape, `\t` separators, a `none` fs_spec and a trailing slash). Each builder keeps its fstab in a small PURE function
the test calls without root, with goldens in `tests/fixtures/image_builder_fstab_1400/`:
- **`create-usb-linux.sh`: `create_usb_first_boot_fstab ROOT_UUID EFI_UUID`** (tests call it through
  `CREATE_USB_SOURCE_ONLY=1`; clear the positional parameters before that `source`, the script's
  argument parser reads and shifts them). It writes the rw root line
  (`create_usb_first_boot_root_line`, rw until STEP 18: this fstab mounts only `/var/cache` as
  tmpfs, so a read-only root would leave `/tmp`, `/var/log`, `/var/tmp` and `/var/spool` unwritable
  on first boot), the EFI line, `ro_root_tmpfs_line /var/cache` and `log_diet_journal_fstab_line`.
  These lines are test-pinned, so a canon change shows up as a deliberate golden diff. STEP 18 copies
  the EFI line VERBATIM from this fstab (it greps `/boot/efi` out of `fstab.bak`), so that line's
  text is load-bearing. An empty UUID fails the build by name: the call is a plain function call
  with `|| error`, never a `$(...)` inside a heredoc, whose failure `set -e` ignores. A function
  called on the left of `||` runs its WHOLE body with errexit off, so its writes are chained with
  `&&`: otherwise a failed early write is masked by the status of a later successful one.
- **`build-image.sh`: `build_image_fstab_text`** (the script cannot be sourced: its top-level
  `trap cleanup EXIT` removes `/tmp/camera-box-build`, so the test lifts the function text). It writes
  the whole `ro_root_tmpfs_lines` set and NO root line: that image's `/` is the overlayfs
  `configure_overlay`'s initramfs hook assembles, and a `UUID=... / ext4 ro` entry would make
  systemd-remount-fs remount the overlay root read-only. If the overlay ever goes, revisit that
  decision (the test checks the overlay is still there).

## A cambox swaps to compressed RAM (issue 1428)

Owner 14.10.2026: every Linux box carries swap. The OBS boxes get a RAM-sized swapfile on their SSD
(`obs_box_swap`, `.claude/rules/obs-box-baseline.md`). A cambox root (an M.2 SATA SSD since the
issue-1311 migration; read 14.10.2026 on cam2/cam3/cam5) is mounted read-only, swapon refuses a file on
a read-only mount, and a swap partition would mean repartitioning (a reflash of every box), so its swap is
zram, in ONE lib, `scripts/lib/cambox-zram.sh`:
- `systemd-zram-generator` (Ubuntu's package, no maintainer scripts) + the drop-in
  `/etc/systemd/zram-generator.conf.d/camera-box.conf` (`zram-size = ram`, zstd, priority 100). The
  package's own `/etc/systemd/zram-generator.conf` is a conffile and is never edited, so an upgrade
  never asks a conffile question.
- setup-device `[zram-swap]` (rw window, before STEP 18) installs the package (fail-loud) and writes
  the drop-in; nothing is started, the generator brings the swap up at the next boot.
  create-usb installs the package in the chroot and writes the drop-in host-side.
- verify-device `(at)` grades: package installed, drop-in byte-identical, an active `/dev/zram*`
  swap of at least 90 % of RAM, and no swap on anything else (only zram is provisioned; anything else FAILs as drift).
- A live box gets it without a setup-device re-run through `cambox_zram_apply_program` (pipe it into
  `ssh root@<box> bash -s` while no E2E holds the rig lease): the apt install + the drop-in inside
  ONE verified rw window, then daemon-reload, `modprobe zram`, `systemctl start dev-zram0.swap` and a
  swapon read-back after the close. It is a supervisor step, like the 12.10 time-zone put-on.
- Tests: `tests/python/test_cambox_zram_1428.py` (the apply on the issue-1407 fake box, with
  dpkg-query / apt-get / modprobe / swapon fakes).

## systemd PID 1 and every unit stay off the capture-IRQ core (issue 1367)

The issue-1198 split reserves one general core for the capture xhci IRQ, but that only kept
camera-box's OWN threads off it. PID 1 and every unit it started still ran there, and a unit start
delayed the capture: on cam5 (15.10.2026) 65 of 102 capture-phase re-seeds landed within 1 s of a unit
start (chance 7.8 %). The 2-min `cambox-mgmt-selfcheck` timer and the looping `systemd-journal-upload`
were the starts. With PID 1 off the core: 2 re-seeds in 9 min, none near a unit start.
- `scripts/lib/cambox-housekeeping-cpus.sh` derives housekeeping = online - isolated - the reserved IRQ
  core (the highest remaining, the SAME rule as `affinity::select_irq_reserved_core`; 0,1 on the 4-core
  fleet) and writes `/etc/systemd/system.conf.d/60-camera-box-housekeeping-cpus.conf` (`[Manager]
  CPUAffinity=`). camera-box keeps its own `CPUAffinity=` drop-in; the burn units pass their own.
- setup-device `[housekeeping-cpus]` writes it in the rw window; verify-device `(au)` grades the drop-in
  AND PID 1's running mask (`/proc/1/status` `Cpus_allowed_list`).
- **systemd 255 applies the manager CPUAffinity to itself only at BOOT.** A `daemon-reexec` left PID 1
  on 0-2 (cam2/cam3, 15.10.2026). A live box is brought over by `cambox_hk_apply_program` (pipe it into
  `ssh root@<box> bash -s` while no E2E holds the lease): the drop-in inside one verified rw window, then
  `taskset -pc <set> 1` and a read-back. Every unit started after that inherits PID 1's mask (checked
  with a transient `systemd-run` unit). Applied live on cam2/cam3/cam5 on 15.10.2026.
- **The kernel's unbound workers run on the capture-IRQ core alone (issue 1639).** `uvcvideo` copies the USB
  card's pictures in them; behind dsync, the painter or the encoder on 0-1 the card re-times its picture (cam2:
  74 re-timings an hour on `7`, 38 on `4`). The `irq-affinity.conf` drop-in writes
  `/sys/devices/virtual/workqueue/cpumask` before every vcapture start, the same apply program sets it live, `(au)` grades it.
- A runtime A/B of every SERVICE restricted to 0-1 (PID 1 left alone) changed nothing: the trigger is
  PID 1's own work on a unit start, not the started service.
- Tests: `tests/python/test_cambox_housekeeping_cpus_1367.py`.

## vcapture goes first on the camera's CPU (issue 1629)

`scripts/lib/vcapture-cpu-weight.sh` writes two drop-ins from setup-device AND deploy-fleet:
`system.slice.d/cpu-weight.conf` (1000, against user.slice 100 = every ssh login) and
`vcapture.service.d/cpu-weight.conf` (10000, against its siblings' 100). vcapture's nice counts only inside
its own cgroup, so without them a login or a small job takes the CPU from the encoder. verify-device `(bi)`
reads the live cgroups and the files. `CPUWeight=idle` on ssh / user.slice was measured and brings nothing.
The weight does not protect against a deploy on the box: a deploy still costs 1-3 pictures.

## The cambox intercom mode in setup/verify (issue 1566)

setup-device's intercom STEP runs the provision phase of the cambox intercom switch: a `service` camera
stages the pinned `intercom-cambox` package from the camera-box tree (`$HERE/..`), installs program,
unit, config and the rig condition, enables the service and writes camera-box's `CAMERA_BOX_INTERCOM=off`
drop-in, all inside setup's rw window, nothing started. verify (bc) grades the mode against the same
staged facts. A LIVE camera goes through `scripts/cambox-intercom-deploy.sh`, never a setup re-run.
Detail: `cambox-intercom-service.md`.

## Router entry (moved from CLAUDE.md, issue 1552)

- `setup-device.sh`/`verify-device.sh` companion conventions (enable-only never live-start, the `(q)`-must-stay-last check ordering, cam2-painter display-ownership, #863; a provisioning fix is done only when `verify-fleet.sh` + `verify-fleet.sh --venue pp` pass on every box, issue 1394) → `.claude/rules/provisioning-scripts.md` (auto-loads on its `paths:`)
