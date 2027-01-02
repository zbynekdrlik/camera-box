---
paths:
  - "scripts/vdisplay-install.sh"
  - "scripts/lib/vdisplay-install.sh"
  - "scripts/vdisplay_readback.py"
  - "scripts/vdisplay-screens.txt"
  - "scripts/lib/vdisplay-cambox.sh"
  - "scripts/lib/display-owner.sh"
  - "scripts/vdisplay_cambox_grade.py"
  - "tests/python/test_vdisplay_cambox_1599.py"
  - "scripts/mediabox-dsync.sh"
  - "scripts/lib/mediabox-dsync.sh"
  - "scripts/mediabox-net.sh"
  - "scripts/mediabox-dante-filter.sh"
  - "tests/python/test_mediabox_dante_filter_1598.py"
  - "scripts/lib/mediabox-net.sh"
  - "tests/python/test_mediabox_net_1598.py"
  - "scripts/lib/dsync-box-install.sh"
  - "tests/python/test_mediabox_dsync_1598.py"
  - "scripts/vdisplay-release.pin"
  - "tests/python/test_vdisplay_install_1598.py"
  - "tests/python/vdisplay_install_fakes_1598.py"
  - "tests/fixtures/vdisplay_pinned_1598/**"
---

# vstack's vdisplay on a media box (issue 1598) and on a camera box (vstack issue 51)

vdisplay (vstack#51) shows ONE NDI source on an HDMI output (KMS) with its sound on an ALSA PCM: a
standalone root service, API on `:8790`. vstack owns its code; camera-box pins a release and installs it.
The first box: `mediabox-besiedka-snv` (NUC7CJYHN, Ubuntu 26.04, i915 `card1`, HDA HDMI audio).

- **Run a declared box by NAME:** `scripts/vdisplay-install.sh --plan|--apply|--verify --box NAME`. What it shows is its
  row of `scripts/vdisplay-screens.txt` (ports, source, sound, cores, bandwidth); whether it runs at all is `vdisplay` in
  `MEDIABOX_SERVICES` of its fact. A row alone switches nothing on.
- **The row's source is the FIRST install's** (plain media box). Later the operator picks it over vdisplay's API
  (besiedka: Companion, companion-updater issue 91), so `--apply --box NAME` reads the box's config first and keeps its
  source, and `--verify` grades the picked one. To force one: the ADDR form with `--screen`. A camera box still gets its row.
- **Sound `off` is a declared value** (besiedka: dstack's dlisten plays there since 15.12.2026, vstack issue 76). The
  installer writes `audio.source: "off"` and refuses any other `--audio` for an address whose row says off.
- **An undeclared box by address:** `scripts/vdisplay-install.sh --plan|--apply|--verify --box ADDR --screen HDMI-A-1='STRIH-SNV (2ME PGM)' --audio auto [--cpus 0,1] [--bandwidth full|preview] [--user newlevel]`.
  `--plan` prints every remote command + the whole program and contacts nothing. Env `BOX_PW` (login +
  sudo, stdin only), `CAM_PW` (a camera box's root).
- **Its own pin:** `scripts/vdisplay-release.pin` (tag + both asset sha256), NOT `scripts/capture-release.pin`
  (the tag the tests build against). vdisplay 0.1.40 reads only the one-screen v1 config; v2 `screens`
  came in v0.1.41, `cpus` in v0.1.43; v0.1.46 retired `audio.dante_channel` (never written any more). A bump: new tag + the two release digests, refresh
  `tests/fixtures/vdisplay_pinned_1598/` (verbatim unit + `vdisplay-config` `lib.rs`/`cpus.rs`, blob ids in
  `SOURCE.txt`); the tests grade the config against that source, so a renamed field fails them.
- **A port without a monitor is refused by name** (`mode: auto` finds no usable mode there and vdisplay reads bad).
- **A read-only root (issue 1615: a media box is pulled from the mains)** gets one rw window, opened by the first write
  (`ro_window_lazy_defs`, `ro-window.md`) and closed before every start. A camera box by address is refused by its unit
  `vcapture.service`; it is installed by name (below). `mediabox-dsync.sh` uses the same window.
  Every step reads first and writes only what differs: a second `--apply` prints `RESULT-BOX: changed=none`
  and restarts nothing. The unit is restarted only when the binary, unit or config changed.
- **Downloads happen on the box** (curl, by tag), sha256-proved, `--version` run before `install -m 0755`
  (unlink + copy, never written in place). The unit is the release's own file; the program refuses one whose
  `ExecStart` differs from `VDISPLAY_EXECSTART` (config path + port this installer uses).
- **NDI comes over one TCP connection** (issue 1553, 23.12.2026): the installer writes `/etc/ndi/ndi-config.v1.json` with
  rudp, tcp (multi-TCP) and unicast receive all off. Over UDP a start of besiedka's vdisplay cost strih-snv's `CG-obs` (the
  same sender) about 5 to 15 frames in most starts; 9 starts over TCP cost none. Check: `ss -tinp` shows ONE connection to
  `:5961` with `bytes_received` growing. Plain media boxes only; a camera box does not get the file.
- **NDI library (vdisplay 2.3.0, issue 1694):** nstack only, `/var/lib/vdisplay/nstack/libnstack.so`, put on the box by hand
  BEFORE the install (never into this public repository); without it the screen stays dark and the installer refuses. mDNS only (the unit is root + `ProtectHome`, no `~/.ndi`): the box
  must sit on the rig's L2 (SNV LAN 10.77.8.0/23), avahi enabled.
- **`--audio auto`** = the issue-1424 rule: the connector's EDID (sysfs) bytes 8..11 == ONE HDMI PCM's ELD
  (`amixer cget iface=PCM,name=ELD,device=N`) bytes 16..19, else refused (no ELD = screen off / not lit;
  two matches = identical screens). Written as `hdmi:CARD=<id>,DEV=<k>` (HDA-Intel.conf: devices 3/7/8/9/10 =
  DEV 0..4): that plugin turns the PCM's `IEC958 Playback Switch` on at open; a bare `hw:` leaves HDMI mute.
  The pcm→pin binding is dynamic, so never hard-code DEV=0. An explicit id must be in `aplay -L`.
- **Read-back (dev1):** `/api/status` until the screen shows the source with `video_presented` AND
  `audio_frames` moving and its health window full (≤ 30 reads, 2 s), then `/api/sources` must list the PCM
  and connector. FAIL on another version/config/source, `config_error`, health `bad`; `warn` passes with
  WARNING lines. `scripts/vdisplay_readback.py` holds the grading (pure, unit-tested).
- **No success without a clock:** after the read-back the run reads the box's dsync (`:8898/status`); missing or not
  locked = `RESULT: FAILED` naming `scripts/mediabox-dsync.sh --apply --box <NAME>`. The first box ran 14.-15.12.2026
  with no dsync and its clock one hour ahead (the RTC was left on Windows' local time), and nothing noticed.
- **dsync on a media box:** `scripts/mediabox-dsync.sh --plan|--apply|--verify --box NAME` (a name of
  `scripts/mediabox-boxes/`; a cambox and an OBS box are refused, they have their own setup). Run it BEFORE vdisplay.
  - The steps are setup-device STEP 17's own (`scripts/lib/dsync-box-install.sh`, `cambox_dsync_unit_text`,
    `dantesync_install_config_json`): change them there, never copy them.
  - The NIC is the physical interface that carries `MEDIABOX_LAN_IP` (`eno1`); a VLAN (`eno1.70`) is refused.
  - dsync is restarted only when its binary, config or unit changed (comments do not count), or when an earlier
    run died before its restart (`/etc/dsync/.restart-pending`). The RTC is written only from the locked clock.
- **The network of a display box:** `scripts/mediabox-net.sh --plan|--apply|--verify --box NAME [--at ADDR]`. Run it
  FIRST (then dsync, then vdisplay); `--at` = the DHCP address a fresh box still has. `vdisplay-install.sh` ends with
  its `--verify` and fails on a box whose network is not the standard one.
  - Facts: `MEDIABOX_LAN_MAC/_PREFIX/_GATEWAY/_DNS` + `MEDIABOX_DANTE_VLAN/_PREFIX` in `scripts/mediabox-boxes/`
    (`mediabox-status.md`). Files: `/etc/netplan/01-netcfg.yaml` (the LAN port by MAC) and `02-dante-leg.yaml` (the
    tagged VLAN, no gateway, no DNS). Another `*.yaml` netplan reads is refused, never merged with.
  - **netplan honours the umask.** Under 077 its files in `/run/systemd/network` are unreadable for `systemd-network`
    and networkd drops the port: besiedka was off the LAN 90 s on 15.12.2026. Never run netplan by hand there. The
    program sets 022 and reads every `.network`/`.netdev` as that user before the apply (a `.link` is udev's, root-only
    on a healthy box).
  - The apply runs in the unit `mediabox-net-apply`, the rollback in the timer `mediabox-net-rollback` (120 s); both
    outlive the ssh session. State + reports: `/var/lib/mediabox-net/`. The rollback is cancelled only after two clean
    read-backs in a row; a timer still armed makes a new apply refuse (the failing files would become the backup).
  - **Power loss in those 120 s** (besiedka stopped hard on 15.12.2026): the timer is gone, the new files are not. So
    `mediabox-net-boot-rollback.service` is enabled and synced BEFORE the first write and runs before networkd at the
    next boot: the same boot comes up on the previous files. The confirm, a stop and a rollback remove it. Found by
    `--verify` = FAIL (an unconfirmed change); the next `--apply` finishes it with the original backup. Every new write
    in that path goes before a `_mn_sync`; the test boots each disk state a power cut can leave.
  - A real apply interrupts the box's network: vdisplay loses NDI for ~15 s. Run `mediabox-dsync.sh --verify` after it.
- **The Dante leg of a display box:** `scripts/mediabox-dante-filter.sh --plan|--apply|--verify --box NAME`, after the
  network, before vdisplay (`vdisplay-install.sh` ends with its `--verify`). It runs the OBS boxes' own code
  (`scripts/lib/strih-dante-leg-filter.sh`, pin `scripts/dstack-leg-filter.pin`): dstack's two tables on `eno1.70`,
  their boot unit, `deny-interfaces=eno1.70` in avahi, avahi restarted. Without it besiedka heard RESOLUME-SNV at its
  Dante address and showed no picture (15.12.2026, dstack issue 609).

## On a camera box (vstack issue 51, `scripts/lib/vdisplay-cambox.sh`)

- **Switch on:** add `vdisplay` to the box's `MEDIABOX_SERVICES` line, commit, `--apply --box camN`, then
  `scripts/mediabox-status-deploy.sh --apply --box camN` (the box's own service list). **Switch back:** take the word off
  the line and run the same two commands; the five files go and camera-box draws its preview again.
- **One owner per HDMI** (`scripts/lib/display-owner.sh`): `vdisplay` (declared), else cam2 = the rig, else camera-box.
  camera-box draws on `/dev/fb0` by DEFAULT (no `--display` in its ExecStart since issue 528), so the switch is the drop-in
  `vcapture.service.d/zzz-vdisplay-owns-hdmi.conf` = `CAMERA_BOX_NO_DISPLAY=1`. `zzz-` sorts after EVENT's
  `zz-event-program-display.conf`, which unsets that variable. The proof is the RUNNING process's environment.
  - rig-mode TEST refuses while cam2 declares vdisplay or carries the drop-in (the painter needs that HDMI); `--apply`
    refuses while a painter runs. Declaring cam2 also takes EVENT's program monitor away: keep it off cam2.
  - An E2E burn unit reads no drop-in: `cambox_intercom_burn_setenv_resolve_cmd` passes the variable on.
- **ONE NDI source per camera box**, on one or more ports. cam1, 15.12.2026, 600 s each, cores 0,1: no vdisplay 0 lost of
  36112 captured frames, one 30 fps source 1 of 35778, three sources 27 of 36002. A second source is refused (in the table)
  and FAILs (saved over the API).
- **A wall is the exception** (cam3, dcontroller issue 464, 31.12.2026): the row's source is `wall 40: A; B; C`, one source per
  named port (`A @WxH+X+Y` = only that part of it), the number = `wall_reserve_ms`, 1920x1080@60, no sound. `--verify` still fails more than 1 lost captured picture per 10000.
  When Arena moves to another PC, change the row and `--apply`: a source changed over the API is gone at the next start.
- **nstack comes from `/usr/lib/nstack`** on a camera box (the one vcapture uses, `NSTACK_DIR` in our drop-in): a new library restarts both (issue 1791).
- **Cores:** `housekeeping` = `cambox_hk_cpus` on the box (0,1 of a 4-core box), in the unit's `CPUAffinity` AND in the
  config's `cpus`: vdisplay sets its threads to `cpus` every 5 s, which would beat the unit. A `cpus` saved over the API can
  still name another core: `--verify` / verify-device FAIL it by the threads' own masks.
- **Writable state:** vdisplay saves its config (`PUT /api/config`: tmp + rename beside `--config`) and a usage log. Our unit
  drop-in points both to `/run/vdisplay` and seeds it from the declared `/etc/vstack/vdisplay.json`. A setting saved over the
  API lives until the next reboot or `--apply`, which names it; what stays goes in `scripts/vdisplay-screens.txt`.
- **Its on/off (issue 1602):** `--state /var/lib/private/vdisplay/state.json`, on the persistent partition that
  `cambox-state.service` mounts. The unit's own `/var/lib/vdisplay` is on the read-only root: `PUT /api/state` fails there.
  vdisplay runs as root, so it gets no `StateDirectory=` and no link (systemd undoes a link into `private/` for such a unit).
  Taking vdisplay off the box deletes its saved off, never the shared place. A switched-off vdisplay grades as a NOTE.
- **Order of `--apply`:** download + sha256 on dev1, rig lease + broadcast check, every on-box check, stop vdisplay, ONE rw
  window, verified close, daemon-reload, camera-box restarted only when it still draws (and proven dark), vdisplay started.
- **A lost ssh does not stop the on-box program:** it ignores PIPE, HUP, INT and TERM, its `echo` survives a gone reader, and
  it finishes. Every other exit runs the verified close first (EXIT trap), then `_vd_settle`: the owner drop-in on disk says
  who gets the HDMI back. Only a root that stays rw starts nothing.
- **`--verify`** reads every file, the owner, the threads, the picture, the dsync, and the box's capture counters twice
  (`:8896/video.json`, `--capture-secs`, default 60). It works without vdisplay too: measure 600 s before and after. One
  lost frame is a NOTE (a single run cannot tell it from none); more than 1 per 10000, or a dropped one, is a FAIL.
- verify-device `(bg)` grades the same rows (`scripts/vdisplay_cambox_grade.py`); setup-device does not install vdisplay, the
  FAIL names the command.

## Tests

- `tests/python/test_vdisplay_cambox_1599.py` runs the real camera-box program, gather, grader and CLI on the fake
  read-only box of issue 1407.
- `tests/python/test_mediabox_net_1598.py` runs the net program on a fake box whose netplan honours the umask.
- `tests/python/test_vdisplay_install_1598.py` runs the real program on a fake box (stubbed
  apt/systemctl/amixer/aplay, release from a file:// mirror). The fake box-side `sshpass` always fails: the
  shared NDI recipe's tail writes `/etc/ld.so.conf.d` on the HOST, so no test may reach it.

## Router entry

- vdisplay on a media box (issue 1598: own pin `scripts/vdisplay-release.pin`, `--audio auto` by EDID == ELD, read-back over `:8790`) and on a camera box (vstack issue 51: declared per box, one HDMI owner, one source) -> `.claude/rules/vdisplay-install.md` (auto-loads on its `paths:`)
