---
paths:
  - "scripts/vdisplay-install.sh"
  - "scripts/lib/vdisplay-install.sh"
  - "scripts/vdisplay_readback.py"
  - "scripts/mediabox-dsync.sh"
  - "scripts/lib/mediabox-dsync.sh"
  - "scripts/mediabox-net.sh"
  - "scripts/lib/mediabox-net.sh"
  - "tests/python/test_mediabox_net_1598.py"
  - "scripts/lib/dsync-box-install.sh"
  - "tests/python/test_mediabox_dsync_1598.py"
  - "scripts/vdisplay-release.pin"
  - "tests/python/test_vdisplay_install_1598.py"
  - "tests/python/vdisplay_install_fakes_1598.py"
  - "tests/fixtures/vdisplay_pinned_1598/**"
---

# vstack's vdisplay on a plain Linux media box (issue 1598)

vdisplay (vstack#51) shows ONE NDI source on an HDMI output (KMS) with its sound on an ALSA PCM: a
standalone root service, API on `:8790`. vstack owns its code; camera-box pins a release and installs it.
The first box: `mediabox-besiedka-snv` (NUC7CJYHN, Ubuntu 26.04, i915 `card1`, HDA HDMI audio).

- **Run:** `scripts/vdisplay-install.sh --plan|--apply --box ADDR --screen HDMI-A-1='STRIH-SNV (2ME PGM)' --audio auto [--cpus 0,1] [--bandwidth full|preview] [--user newlevel]`.
  `--plan` prints every remote command + the whole program and contacts nothing. Env `BOX_PW` (login +
  sudo, stdin only), `CAM_PW` (the cambox peers, only for a missing NDI runtime), `CAMERA_BOX_NDI_PEER`.
- **Its own pin:** `scripts/vdisplay-release.pin` (tag + both asset sha256), NOT `scripts/vstack-release.pin`
  (the tag camera-box builds against). vdisplay 0.1.40 reads only the one-screen v1 config; v2 `screens`
  came in v0.1.41, `cpus` in v0.1.43. A bump: new tag + the two release digests, refresh
  `tests/fixtures/vdisplay_pinned_1598/` (verbatim unit + `vdisplay-config` `lib.rs`/`cpus.rs`, blob ids in
  `SOURCE.txt`); the tests grade the config against that source, so a renamed field fails them.
- **Not a cambox:** a read-only root is refused by name (no rw window here; a cambox needs its own path).
  Every step reads first and writes only what differs: a second `--apply` prints `RESULT-BOX: changed=none`
  and restarts nothing. The unit is restarted only when the binary, unit, config or NDI runtime changed.
- **Downloads happen on the box** (curl, by tag), sha256-proved, `--version` run before `install -m 0755`
  (unlink + copy, never written in place). The unit is the release's own file; the program refuses one whose
  `ExecStart` differs from `VDISPLAY_EXECSTART` (config path + port this installer uses).
- **NDI runtime:** setup-device's peer order (`ndi_bootstrap_peer_list`) through the shared non-cambox recipe
  (`ndi_runtime_install_cmds`, as `root@peer`), each peer probed on :22 first, then the fleet pin
  (`ndi_runtime_version_matches_pin`). mDNS only (the unit is root + `ProtectHome`, no `~/.ndi`): the box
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
  - A real apply interrupts the box's network: vdisplay loses NDI for ~15 s. Run `mediabox-dsync.sh --verify` after it.
- **Tests:** `tests/python/test_mediabox_net_1598.py` runs the net program on a fake box whose netplan honours the umask.
  `tests/python/test_vdisplay_install_1598.py` runs the real program on a fake box (stubbed
  apt/systemctl/amixer/aplay, release from a file:// mirror). The fake box-side `sshpass` always fails: the
  shared NDI recipe's tail writes `/etc/ld.so.conf.d` on the HOST, so no test may reach it.

## Router entry

- vdisplay on a plain Linux media box (issue 1598: own pin `scripts/vdisplay-release.pin`, `--audio auto` by EDID == ELD, refuses a ro root, idempotent, read-back over `:8790`) -> `.claude/rules/vdisplay-install.md` (auto-loads on its `paths:`)
