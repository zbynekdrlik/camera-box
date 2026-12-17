---
paths:
  - "scripts/setup-strih.sh"
  - "scripts/verify-strih.sh"
  - "scripts/lib/strih-provision.sh"
  - "scripts/lib/strih-dantesync.sh"
  - "tests/python/test_strih_dantesync_keep_running_1372.py"
  - "scripts/lib/ndi-runtime.sh"
  - "scripts/genlock-runtime-packages.sh"
  - "systemd/strih-obs.service"
  - "scripts/strih-obs-start.sh"
  - "tests/python/test_strih_obs_shutdown_bound_1512.py"
  - "systemd/strih-bundle-state-server.service"
  - "tests/strih_provision_pure_functions.rs"
  - "tests/ndi_runtime_lib.rs"
  - "scripts/lib/strih-cef-keyring.sh"
  - "tests/cef_password_store_1359.rs"
  - "scripts/lib/strih-box-facts.sh"
  - "scripts/strih-boxes/*.env"
  - "tests/strih_box_facts_1361.rs"
  - "tests/fixtures/strih_box_1361/*"
  - "scripts/lib/strih-drm-output.sh"
  - "tests/strih_drm_output_provision_1346.rs"
  - "tests/strih_audio_quantum_1345.rs"
  - "scripts/lib/remoteos-mcp.sh"
  - "scripts/lib/obs-downstream-keyer.sh"
  - "tests/fresh_install_gaps_1361.rs"
  - "tests/remoteos_mcp_1361.rs"
  - "scripts/lib/strih-nic-driver.sh"
  - "vendor/realtek-r8152/*"
  - "tests/python/test_strih_nic_driver_1391.py"
---

# strih-snv — the Linux notebook replacing the Windows strih PC (issue 1317)

The strih cutter/mix role is migrating from the Windows STRIH-SNV PC to a Linux notebook
(`strih-snv`). The owner ruling (16.9.2026): the notebook **runs IN PARALLEL** with the Windows PC
until everything is tuned on it — the Windows PC stays the production cutter meanwhile. This rule
covers the provisioning scaffolding built during that preparation.

> **Issue 1357 supersedes the desktop session described in older sections below.** strih-snv is now
> the SAME OBS-only appliance as imag: the shared `scripts/lib/obs-box-baseline.sh` (setup-strih step
> 11) gives it lightdm autologin -> openbox on plain **Xorg** (GNOME purged), NVIDIA **PRIME
> nvidia-primary**, preempt=full, de-jitter + no crash popups, maxperf, the power envelope. So the
> GNOME **Wayland** session, `WAYLAND_DISPLAY`, the XWayland-PRIME GPU env (`@STRIH_LX_OBS_GPU_ENV@`,
> removed), the step-15 governor oneshot and the 11c rtprio grant (removed; rtprio stays OFF) are
> history. strih-obs-start.sh resolves `DISPLAY=:0` only; Companion Satellite runs as the session app
> `companion-satellite.service` (issue 1399), which the openbox autostart starts. See `.claude/rules/obs-box-baseline.md` for the conversion runbook.

## A live hand fix is not done until setup + verify carry it (issue 1418, owner ROZHODNUTE 12.10.2026)

Every fix applied by hand to a strih / stream / imag notebook (xinput, nmcli, a user.ini edit, a
package) lands in setup-strih / setup-imag or the shared obs-box baseline AND gets a verify row that
FAILs without it, the SAME day. A box is production-ready only when `verify-strih.sh` passes with
the operator items (item 43: input devices, tap-to-click, Bluetooth, Stream Deck, Multiview click,
Studio Mode, a live panel) on the box with OBS running. Details: `.claude/rules/strih-operator.md`.

## Per-box FACT files — one script for every strih box (issue 1361)

`setup-strih.sh` / `verify-strih.sh` take `--box <name>` (default `strih-snv`, so a bare run is
today's run) and read EVERY box/venue identity value from `scripts/strih-boxes/<name>.env` through
the ONE loader `scripts/lib/strih-box-facts.sh`. A second strih (strih PP, Poprad) is a new fact
file, never a copy of the script (the unified-design ruling, umbrella issue 1357).

- **The facts** (all required): `STRIH_HOSTNAME` (= the file name = the fleet name),
  `STRIH_IP`, `STRIH_NDI_PREFIX` (MUST be the hostname upper-cased — DistroAV prepends the hostname
  to every output), `STRIH_DANTESYNC_ROLE` (`server` = NTP master, no upstream / `client` + a
  non-empty `STRIH_DANTESYNC_UPSTREAM`), `STRIH_INTERCOM_CONFIG` (`intercom.<box>.toml`, a file of the pinned release),
  `STRIH_NIC_DRIVER` (the rig-NIC selection rule; the IP match is the fallback, `STRIH_NIC_IFACE`
  stays the run-time override), `STRIH_NIC_OOT_DRIVER` / `STRIH_NIC_MIN_USB_MBPS` /
  `STRIH_NIC_MIN_LINK_MBPS` (issue 1391, the section below), `STRIH_OBS_PROFILE` / `STRIH_OBS_COLLECTION`,
  `STRIH_NDI_RUNTIME_PEER`, `STRIH_COMPANION_HOST`, `STRIH_CG_SENDER` (`none` = no CG inputs),
  `STRIH_CAMERAS` (space-separated numbers = the cameras the VENUE has, issue 1413: strih-snv `2 3 5`,
  strih-pp `1 4 6 7`), `STRIH_CAMERA_DEV1_NET` (issue 1413: how dev1 dials the venue's camboxes for
  the dantesync fleet's camera rows -- `direct`, a `A.B.C` /24 prefix (strih-pp `10.76.9`, through
  companion-pp), or `none` exactly when `STRIH_CAMERAS` is `none`), `STRIH_BKSHADING_RELAYS` (issue
  808: the shading panel's per-cambox relay overrides, `none` on the stream role; `.claude/rules/bkshading.md`). **Run-time facts stay derived on
  the box** — PL1 watts, the CPU plan, the NIC interface name.
- **Adding a NEW required fact at the end of the list has eight test consumers** (issue 1425 added
  `STRIH_AUDIO_BUFFERING_MS` with three; issue 1553 counted eight when it appended the sender nice + slice):
  append the key at the END of `strih_box_fact_keys`, then update `tests/strih_box_facts_1361.rs`
  (`FACT_KEYS` + the strih-snv `KEY=value` list), and the tail pins of `tests/python/test_strih_https_1399.py`,
  `test_obs_box_stream_role_1412.py`, `test_strih_dante_terms_1513.py`, `test_jxs_camera_resend_1553.py`,
  `test_strih_egress_pacing_1553.py`, `test_strih_nic_rename_1502.py` and `test_obs_box_xfce_1466.py`
  (each counts keys from the end; `grep -rn "strih_box_fact_keys" tests/` lists them).
- **A new function that walks every `scripts/strih-boxes/*.env` must not parse each file** (issue 1561): the
  pipefail SIGPIPE test (`test_a_fact_box_is_never_lost_to_sigpipe_under_pipefail`, test_program_inputs_1387.py) pads
  the directory with 8000 empty names, and one more `strih_box_parse_file` per name in the manifest render pushed it
  past its 180 s bound under `-n 16`. Prefilter with ONE `grep -lx 'STRIH_ROLE=strih' "$(strih_box_dir)"/*.env` (the
  role line the walk needs) and parse only the hits (`strih_jxs_venue_strih_fact`, scripts/lib/strih-jxs-sender.sh). Every other fixture copies the real `scripts/strih-boxes/*.env`, so the four
  fact files carrying the key is enough; the 1361 golden renders no raw fact.
  - **A key placed mid-list (issue 1425: `STRIH_DANTE_RX_STAMP_MARGIN_MS` right after
    `STRIH_DANTE_TX_TRACK`, so a concurrent lane appending at the end merges clean) moves two more
    tail pins:** `tests/python/test_obs_box_xfce_1466.py` (`tail -n N` to STRIH_DESKTOP) and
    `test_strih_dante_terms_1513.py` (`[-N:]`), besides the three above. A Dante term (`none` without a
    program device) also needs the strih-snv VBAN-rollback fixtures set `none`: `test_strih_role_vban_1439.py`,
    `test_dante_leg_generic_filter_1519.py`, `test_vban_leg_1439.py` (the full `tests/python` run finds them).
  - **A fact validated AGAINST another fact adds the fixtures that rewrite that other fact** (issue 1387:
    `STRIH_JXS_CAMERAS` must be a subset of `STRIH_CAMERAS`, like `STRIH_BKSHADING_RELAYS`). Every copied
    fixture that shrinks `STRIH_CAMERAS` (the 1361 `strih-zz` box and `seed_manifest_follows_the_camera_and_cg_facts`)
    must shrink the dependent fact too, or the load refuses before the assertion. Grep the test tree for
    the other fact's literal (`STRIH_CAMERAS=2 3 5`) and read each replacement.
- **Never write a literal `KEY=value` of a fact into a fact-file COMMENT** (issue 1536): many fixtures
  replace `KEY=value` in a copied fact file with `assert t.count(old) == 1`, so a rollback note such as
  "+ STRIH_DANTE_DEVICES=none" in a comment makes them count 2. Write "STRIH_DANTE_DEVICES none". A box
  that stops being a test's example shape (PP left VBAN for Dante) keeps its old shape as a fixture
  (`vban_leg_fakes_1439.PP_PRE_1536` / `pp_pre_1536_boxes_dir`), never an edited real fact file.
- **`STRIH_DESKTOP` (issue 1466)** = `openbox` | `xfce`, the last key: the operator session
  (`.claude/rules/obs-box-xfce.md`). stream-snv is the first `xfce` box. It is not in the 1361 golden
  (the openbox autostart is `strih_session_start_text openbox`, unchanged), so moving a box is the fact
  line + setup-strih + a reboot, with no golden regeneration.
- **Changing strih-snv's `STRIH_CAMERAS` is a fact change with four test consumers** (issue 1413):
  regenerate the 1361 golden from the new facts (`render.sh`), and update the default-box tests that
  read the live list -- `tests/strih_provision_pure_functions.rs` (`strih_lx_ndi_inputs` count, the
  seed manifest's `NDI camN`), `tests/python/test_obs_box_stream_role_1412.py` (the class counts) and
  `harness_camera_set.rs`'s venue pin (camera-set.sh's `CAMERA_ACTIVE_SET` default must equal it).
  `grep -rn 'NDI cam[0-9]\|CAM[0-9] (usb)' tests/` over files that source `strih-provision.sh` with
  the default box finds them; the lane review caught the first one only after the GREEN commit.
- **The file is PARSED, never sourced.** Only `KEY=value` / `#` / blank lines; the value is literal
  text and may not carry a shell metacharacter, quote or glob. Unknown / missing / duplicate keys
  refuse. A `TODO_OWNER` value refuses and EVERY such fact is named (the template `strih-pp.env`
  carries all of them until the owner answers). A per-run `STRIH_LX_IP` / `STRIH_LX_DANTESYNC_ROLE`
  that CONTRADICTS the fact refuses (the old knobs are retired; an equal value is harmless).
- **The fleet list stays literal and is PINNED to the facts.** `scripts/obs_fleet_table.py` parses the
  literal `OBS_FLEET` default block and ~25 dev1 watchdogs source `obs-fleet.sh`, so the row is NOT
  computed from the fact files (every watchdog would then depend on the loader). Instead the loader
  refuses a box whose fleet row host (when it is an IP) differs from `STRIH_IP`, and
  `tests/strih_box_facts_1361.rs` pins `obs_fleet_host strih-snv` == `strih-snv.env`'s `STRIH_IP`. A box
  with NO fleet row yet (strih PP before go-live) loads fine; `strih_lx_host` then dials its fact IP.
  Adding a strih to the fleet = add its `OBS_FLEET` row + facet memberships at go-live.
- **Load before the source-guard.** Both orchestrators select + load the box BEFORE their
  `BASH_SOURCE != $0` guard, so a sourced script (the tests, `render.sh`) sees exactly the facts a
  real run uses (the box variable is `STRIH_FACT_BOX` — recording-e2e.sh exports an unrelated
  `STRIH_BOX`). The fact ACCESSORS (`strih_lx_hostname` / `_ip` / `_ndi_prefix` / `_cameras` /
  `_cg_sender` / `_nic_driver` / `_dantesync_role|args|client_args` / `strih_lx_host` / the unit
  drop-in, historical `strih_lx_` names) live in the loader lib; `strih-provision.sh` sources it (a
  source-only lib) and each accessor loads the default box on first use — a test that sources
  `strih-provision.sh` alone still gets strih-snv.
- **Generated files name the loaded box.** The Companion conf / openbox autostart headers
  and the IRQ oneshot's `@STRIH_BOX@` / `@STRIH_NIC_DRIVER@` comments follow the box, so a strih PP
  file never claims to be strih-snv; `every_fact_dependent_output_follows_a_different_box` renders a
  synthetic `strih-zz` and fails on ANY surviving strih-snv value or `@STRIH_` placeholder.
- **A client upstream is a host NAME.** `strih_lx_dantesync_is_client_not_master` accepts the exact
  `--ntp-server <host>` invocation whatever the host is called (a venue `ntp-master.lan` is a name,
  not a master flag) and refuses every OTHER `--ntp-server ...` shape; every host-shaped fact (and the
  `STRIH_LX_NTP_SERVER` override) must START with a letter or digit, so `--master` can never be
  smuggled in as a "host". A client box that loads therefore always renders its unit.
- **A failed load stays failed.** After a refused `strih_box_load` in a shell, accessors refuse
  instead of quietly loading the default box; the unsafe-value check runs under `LC_ALL=C`, so a
  non-ASCII byte is refused in every locale (sudo and CI differ).
- **What reaches the box, and how.** The OBS profile/collection go to the UNCHANGED launcher through
  `~/.config/systemd/user/strih-obs.service.d/10-box-facts.conf` (`strih-obs-start.sh` already reads
  `STRIH_OBS_PROFILE` / `STRIH_OBS_COLLECTION` from its environment). The NIC driver + target IP are
  substituted into the boot IRQ oneshot's `@STRIH_NIC_DRIVER@` / `@STRIH_TARGET_IP@` placeholders.
  The intercom file is only SHAPE-checked at load and checked for existence where step 13 installs it
  — the dev1 deploy plan rsyncs `scripts/` + `systemd/` (the release bundle is staged separately), and a load that
  required the file would refuse the whole deploy before step 4.
- **On-box artifact names are ROLE paths, not identity** (`/opt/camera-box/strih-seed.json`,
  the retired `strih-lx-projector.json` that setup step 6 now only removes (issue 1346),
  `strih-profile-facts.txt`, the retired `90-strih-lx.conf` cleanup,
  the committed `strih-nic-irq-affinity.service` Description): they are read by `strih_scenes.py` /
  `strih-obs-start.sh` under that fixed name on every strih box. The static test allowlists exactly
  these tokens; any OTHER strih-snv identity value on a code line of the four scripts fails it.
- **Byte-identity net.** `tests/fixtures/strih_box_1361/render.sh <root> <box>` sources
  `setup-strih.sh --box <box>` and prints every fact-dependent output (hostname/IP/host, NDI names,
  seed manifest, dantesync unit, openbox autostart + menu, IRQ oneshot, intercom sha256,
  NDI peer, Companion conf/json); `strih-snv.golden` was captured from the PRE-1361 scripts run as
  `STRIH_LX_IP=10.77.9.202`. Any intentional change to one of those outputs must regenerate the golden
  in the SAME commit and say why — a drift there is a behaviour change on the live strih. A FACT
  change (issue 1411's hardware swap) regenerates it from the new facts BEFORE the fact file changes:
  `STRIH_BOXES_DIR=<scratch dir with the new strih-snv.env> bash render.sh <root> strih-snv > golden`,
  committed in the test commit, so the RED is real.
- **Owner questions for strih PP** = the `TODO_OWNER` lines in `strih-pp.env`. `STRIH_NIC_DRIVER` is
  read off the notebook on arrival (`readlink /sys/class/net/<if>/device/driver`), not asked; so are
  the three NIC facts of issue 1391 (`lsusb` for the adapter, the switch port for the link speed).

## Step 4 never rewrites a file a running OBS maps (issue 1412, stream-pp 11.10.2026)

`strih_install_bundle_prefix` used an archive copy (`cp -a`) into `/usr/lib/x86_64-linux-gnu`. cp
rewrites an existing file on the SAME inode, so a hand re-run of setup-strih with OBS up changed the
libraries the running OBS and its CEF children had mapped: every obs-browser-page dumped core, OBS
died 139, and one run failed outright with `Text file busy` (an executing ELF cannot be written).
- The lib and share trees go through `strih_bundle_tree_install` (`scripts/lib/strih-bundle-install.sh`):
  an unchanged file or symlink (`cmp`) is not touched (same inode, same mtime); a changed or new one is
  copied to `.<name>.cb-new.<pid>` beside it and renamed over the name (a NEW inode: the running
  process keeps the one it mapped, an executing helper is replaced without ETXTBSY). A type clash (a
  file where a directory goes) refuses. One summary line per tree.
- `bin/*` keeps `install -m 0755`: GNU install unlinks the destination first (checked: a running ELF
  is replaced, new inode).
- When files were replaced while an `obs` process runs, step 4 prints a WARNING to restart
  strih-obs.service: the running OBS still holds the old build, and a CEF helper it spawns next runs
  the new one. The deploy arm stops OBS before setup-strih anyway.
- **The bundle's executables are set 0755 by name** (`strih_bundle_lib_executables`: today the CEF
  helper `obs-plugins/obs-browser-page`; chrome-sandbox keeps its own 4755 step). An artifact unpacked
  without unix modes (python `zipfile.extractall`) left it 0664, `chmod a+rX` never adds an x bit, and
  CEF crash-looped OBS (exit 133). `gh run download` keeps the modes; a hand fetch may not. verify item
  20 adds the `(bundle-exec)` row (`strih_bundle_exec_grade`): FAIL on a non-executable helper, and on
  a missing one when the bundle is BROWSER-ON.
- Tests: `tests/python/test_strih_provision_gaps_1412.py` runs the real install as non-root (chown /
  ldconfig stubbed, install without -o/-g): an open fd keeps the old bytes, an unchanged bundle writes
  nothing, a running copy of `/bin/sleep` is replaced, a 0664 helper comes out 0755.

## strih-pp + the fresh-box gaps (issue 1412, the Poprad rework of 11.10.2026)

- **Three more facts** (appended to the key list): `STRIH_ROLE` (`strih` | `stream`; the stream role
  is issue 1412 slice B), `STRIH_DANTE_GM` (the PTP grandmaster a fresh box's dantesync config allows;
  `RIG_GRANDMASTER_IP` overrides it) and `STRIH_PROGRAM_AUDIO_SAMPLER` (`on` | `off`, step 16e +
  verify item 41). strih-snv = `strih` / `video-clock.lan` / `on`.
- **strih-pp.env is decided** from the read-only recon (issue 1412 comment 6106146258) + the owner
  rulings: 10.77.8.202, NTP master, RTL8125 PCIe (`r8169`, `none`, `none`, 2500), vk-direct (RTX 3060
  only), cameras `1 4 6 7`, companion-pp 10.77.8.205, `RESOLUME-PP (SP-program)`, grandmaster
  10.77.8.110 (10.77.7.200 on VLAN 70 since issue 1536), sampler `off`, the program-only `intercom.strih-pp.toml`. Only
  `STRIH_NDI_RUNTIME_PEER` stays TODO_OWNER (the PP camboxes have no PP address yet); on site set it,
  or run with `STRIH_NDI_PEER=<ip>` after filling the fact. Disable the onboard RTL8168 in the BIOS
  (both NICs bind `r8169`), or pass `STRIH_NIC_IFACE`.
- **G5 dantesync on a fresh box** (`scripts/lib/dantesync-install.sh`, step 2, before
  `strih_dantesync_install`): the PINNED binary (`DANTESYNC_VERSION_PIN` read from
  `dantesync-version-gate.sh`, `--version` checked before install) and the role config
  (`server` = the canonical `ntp-master` shape with `ntp_server` 162.159.200.1, `client` = `video`),
  each ONLY when absent. strih-snv keeps its binary and config, so its date master is untouched.
- **G6 the hub** is a pinned release since issue 1487 (`.claude/rules/intercom-pinned-release.md`).
  The bkshading service too (step 16c, `.claude/rules/shading-pinned-release.md`).
- **G7 + G11, the per-box step gate** (`scripts/lib/obs-box-role.sh` `obs_box_step_applies`): step
  11b (the xhci IRQ unit) runs only for a USB rig NIC (`STRIH_NIC_MIN_USB_MBPS != none`; a PCIe NIC
  has no xhci walk and the unit would fail every boot), step 16e only with
  `STRIH_PROGRAM_AUDIO_SAMPLER=on`. verify items 16 and 41 use the same gate. The gate is at install
  time on purpose: the rendered IRQ script is in the strih-snv golden. The stream role's rows follow below.
- The three libs are sourced by `strih-provision.sh`, so setup-strih.sh stays under 1000 lines.
- Tests: `tests/python/test_strih_pp_box_1412.py`, `hub/tests/deployed_matrix_pp_1412.rs`.

## The stream role: stream-pp is a Linux stream OBS box (issue 1412 slice B)

- **Two more facts:** `STRIH_PROGRAM_SENDER` (`none` on a strih; on a stream box the strih program
  it receives, `STRIH-PP (2ME PGM)`) and `STRIH_VENUE` (`snv` | `pp`). A stream box may set
  `STRIH_CAMERAS=none` and `STRIH_HDMI_OUTPUT_BACKEND=none`; a strih box may not.
- **The step table** (`obs_box_step_applies`): the stream role skips 3-nvenc (step 3 runs the
  stream encoder instead), 14, 16 and 16c; a box with HDMI backend `none` skips 6-hdmi, and its
  kiosk autostart leaves HDMI to X. verify uses the same gates.
- **`obs_box_role_apply`** (after the box load, before the source-guard, in BOTH scripts): a stream
  box runs three session apps, `strih-browser-keeper.service`, `strih-stream-monitor.service` (the
  headphones play the real outgoing stream, issue 1436, `.claude/rules/stream-headphone-monitor.md`) and
  `dsync-tray.service` (issue 1429); a non-snv venue sets
  `NDI_DISCOVERY_SENDER_HOSTS` to the STRIH_IP of that venue's fact files (C collation order), which
  `ndi_discovery_fleet_hosts` lists instead of the SNV fleet, so step 4b / item 34 write and expect
  `10.77.8.204,10.77.8.202` on both PP boxes. The PP OBS_FLEET rows are names reached over NAT from
  dev1, so the fact IP is the on-box address the list needs. An snv box unsets an inherited value.
- **Step 3 on a stream box** (`obs_box_stream_encoder_provision`): NVENC when an NVIDIA GPU is
  present, else VAAPI (`mesa-va-drivers` + `vainfo`, the desktop user into `render`, H.264 High
  encode checked with vainfo). `scripts/obs_box_stream_profile.py` writes the profile ONLY with OBS
  stopped: Advanced output, 1080p30 NV12, CBR 19000, keyint 2, `service.json` `rtmp_custom` to
  `OBS_BOX_STREAM_RTMP_SERVER` (default the local restreamer). Since issue 1436 it also writes the box
  name as the stream key (`--key`, `obs_box_stream_key`) when service.json carries none, so OBS publishes
  `rtmp://127.0.0.1:1234/live/<box>`, the URL the headphone monitor plays; a stream key already there is
  the operator's and is kept. It reads utf-8-sig (a ported Windows profile has
  a BOM) and parses every input before writing anything. verify item 10 grades the written encoder.
- **Step 6 manifest** (`obs_box_seed_manifest_json`): one entry `NDI 2ME PGM` <- the program sender
  in scene `PRO`, class `program` (genlock_fifo + ndi_sync 2, the latency pin NEVER written: it is
  the operator's stream A/V knob), `program_audio_input` = the box fact STRIH_PROGRAM_AUDIO_INPUT
  (stream-pp `Zvuk z mixu`, stream-snv `mbc`, issue 1462), since issue 1439 the obs-vban receive
  source on the console's VBAN (`program_audio_vban` from the facts STRIH_PROGRAM_VBAN_*: lv1 at PP,
  mbc.lan at SNV; `.claude/rules/obs-vban-receive.md`); since issues 1495 / 1536 every stream box takes the
  `program_audio_dante` device instead (`.claude/rules/strih-dante-input.md`). A wrong-kind audio input is replaced in every scene it was in,
  keeping its sync offset and (issue 1439) its whole mixer state and filters.
- **No intercom hub on the stream role (issue 1439, owner 22.10.2026):** `obs_box_step_applies 13`
  skips step 13 and moves a present hub aside (`strih_intercom_hub_remove`); steps 4b / 12 write no hub
  drop-in; verify item 16 grades "no hub", item 9 the obs-vban source, item 34 NOTEs the absent drop-in.
  The two bullets below are the pre-1439 stream-role hub history (the strih role keeps both rules).
- **Step 7:** one NDI output, `MainOutputName=stream` (DistroAV announces `STREAM-PP (stream)`),
  preview off. The strih printer text is byte-identical.
- **verify item 9** grades `fohabl` when the hub has it (strih-snv), else every `program_ref`
  participant (resolume-pp on the PP boxes).
- **Step 14 REMOVES Janus on every role (issue 1487, intercom v1.9.43 deleted the hub's Janus leg;
  the phones join the hub's own WebRTC leg at both venues).** `strih_janus_remove`
  (`scripts/lib/strih-janus-remove.sh`): `systemctl disable --now janus` when systemd knows the unit,
  `apt-get purge -y janus` when dpkg has it installed or as config-files, then deletes the four jcfgs,
  `/etc/intercom-hub/janus-room.secret`, the hub drop-in `20-no-janus-credential.conf` (the stream-pp
  11.10.2026 credential reset, issue 1412, no longer needed: the v1.9.43 unit loads no Janus credential)
  and an emptied `/etc/janus`, and daemon-reloads after a purge or a drop-in removal. Each action only
  when present, so a clean box prints one "nothing to do" line; a failed step = rc 1, the files after it
  stay for the re-run. Verify item 17 (`strih_janus_absent_grade`) FAILs any of it left (package,
  active/enabled unit, any of those files). Step 14 is no longer role-gated (`obs_box_step_applies 14`
  is gone). A hub that still ran with the drop-in keeps its loaded unit until its next restart.
  Tests: `tests/python/test_strih_janus_remove_1487.py` (fake root + fake systemctl/apt-get/dpkg-query
  under `set -euo pipefail`), `setup_strih_removes_janus_on_every_role_1487` in
  `tests/intercom_hub_provisioning.rs`.
- **verify item 16 FAILs a crash-looping hub** (`strih_intercom_hub_crash_loop`: two `systemctl show`
  samples 6 s apart -- longer than RestartSec=5 -- `failed`, `auto-restart` or a climbing NRestarts);
  since issue 1418 an inactive, disabled or missing hub FAILs on the strih role too (`13-hub-live`; setup
  starts a stopped hub there right after step 14, and since issue 1485 try-restarts a running one only
  when its install changed: `strih_intercom_hub_install_fingerprint` (binary, unit, every drop-in, every
  `/etc/intercom-hub/*.toml`) right after step 16i (its TURN drop-in) against the record of the
  install the running invocation was started on (`/var/lib/camera-box/intercom-hub.loaded`, keyed by
  InvocationID, so a run that failed after writing still restarts on the next run), else against the
  fingerprint taken before step 12; `strih_intercom_hub_restart_if_changed`; an unchanged running hub is
  never touched) and stays a NOTE on the
  stream role. Its
  `(intercom-hub)` row no longer grades a Janus credential drop-in (issue 1487: item 17 grades it
  absent).
- **Open:** the strih-snv genlock deploy arm is not role-aware; a keeper-only box still installs the
  session-app packages; stream-pp's AMD power envelope and its 1920x1200 panel (autostart `--auto`
  fallback) are to be read on site.
- Tests: `tests/python/test_obs_box_stream_role_1412.py`.

## Porting an operator collection to a Linux box: `scripts/obs_collection_port.py` (issue 1412 slice C)

Nothing provisions the operator's scene collection (design gap G9). The port rewrites OBS's own
collection JSON ONCE, before the import, with OBS stopped; it never talks to OBS and refuses to write
over an existing output file (an imported collection is never regenerated).

- **Presets:** `stream-pp` (the Windows stream collection: keep PRO / Development / PRE / POST and what
  they nest; `Zvuk z mixu` -> `pulse_input_capture` on `strih-program-source`; `NDI® 2ME PGM` ->
  `NDI 2ME PGM` <- `STRIH-PP (2ME PGM)` (the real Windows name carries U+00AE; `source_name_spellings`
  also matches `NDIAr` / `NDIÂ®` / `NDI(R)`, and two spellings in one collection refuse); ytfast dropped; Windows paths ->
  `/srv/obs-media/stream-pp/<folder>/<file>`) and `strih-pp` (the strih-snv collection: every scene;
  `STRIH-SNV (...)` -> `STRIH-PP (...)`, the CG sender; since issue 1439, 24.10.2026, `ASIO zvuk` -> the
  obs-vban source on lv1's `strih-obs` / 6981 / 40). Every value is overridable on the CLI.
- **Kinds are an ALLOWLIST** of what the Linux strih bundle ships (`LINUX_INPUT_KINDS`,
  `LINUX_FILTER_KINDS`, unversioned OBS ids). Everything else is dropped with a `DROP` line;
  `--keep-kind` extends the list. `text_gdiplus` becomes `text_ft2_source` (alpha = opacity x 255 / 100,
  integer). The program-audio binding is pinned equal to `strih_scenes.py` by the pytest. Transitions
  have their own allowlist (`LINUX_TRANSITION_KINDS`). The kind lists are a hand copy of the bundle:
  when the bundle gains a plugin a collection uses, add its ids there.
- **The presets are pinned to the box fact files** (`STRIH_NDI_PREFIX`, `STRIH_CG_SENDER`,
  `STRIH_PROGRAM_SENDER`, `STRIH_OBS_COLLECTION`) by the pytest; change both together.
- **A sender of the old venue left after the renames is a `WARN sender` line** (patterns
  `foreign_senders`: `-SNV (`, the old box prefix); fix it with `--rename-sender OLD=NEW`. Two Windows
  paths that land on one Linux file are a `WARN`; a UNC path is never moved, only named.
- **SNV-only URL hosts must be mapped:** a browser URL naming `presenter.lan` or `fohabl.lan` refuses
  unless `--presenter-host` / `--fohabl-host` / `--url-host OLD=NEW` maps it (map a host to itself to
  keep it). The PP presenter address is open, so it is never guessed.
- **The report never prints a secret:** a URL is printed as its host, a script by its file name; the
  output is 0600. Never commit a real collection (stream keys, API keys); the pytest refuses a tracked
  `*strih-pp*` / `*stream-pp*` JSON.
- **Run (on the box, OBS stopped):** `python3 scripts/obs_collection_port.py --preset stream-pp
  --presenter-host <host> <exported.json> ~/.config/obs-studio/basic/scenes/stream-pp.json`, read the
  report, copy the files the `PATH` lines name, then start OBS (the launch seed heals the classes).
- Tests: `tests/python/test_obs_collection_port_1412.py` (synthetic fixtures only).

## The parallel-run contract (history) + the box names since issue 1414

During the parallel run (until the M4 cut-over, 20.9.2026) the Windows strih PC published
`STRIH-SNV (...)` and the Linux notebook its own namespaced names, so two strih senders never
collided on the NDI wire. That PC is gone. **Issue 1414 (owner 12.10.2026: "to slovo lx je
zbytocne") named every box `<role>-<venue>`:** the SNV Linux strih is `strih-snv` (hostname, fact
file, OBS profile + collection) and publishes `STRIH-SNV (2ME PGM)` / `(2ME PVW)` + the
`STRIH-SNV (interkom|MULTIVIEW|Grading)` republishes, the same shape as `STRIH-PP`. verify item 4
checks every declared output carries the LOADED box's prefix (`strih_lx_output_name_ok`); the
parallel-run guard against a second `STRIH-SNV (...)` sender is removed.

- **The transition aliases** (until the live rename has run everywhere): ONE table,
  `OBS_FLEET_ALIASES` in obs-fleet.sh (`.claude/rules/obs-fleet-list.md`). The box-facts loader takes
  `--box strih-lx` (the pre-1414 name) as strih-snv with ONE warning through it, and setup/verify-strih
  then carry the LOADED name (`strih_box_loaded_name`). The strih genlock deploy goes on, with one
  warning, for a box that still runs the pre-rename hostname (setup-strih step 1 renames it); any
  other hostname still refuses. setup-strih removes the pre-rename role files
  (`strih-lx-seed.json`, `strih-lx-profile-facts.txt`, issue 1414).
  The live rename is a supervisor runbook on issue 1414: hostname, OBS profile + collection
  (`obs_collection_port.py --preset strih-snv`), the stream OBS `NDI 2ME PGM` source name, the
  latency pins re-read, the NDI port-map baseline recaptured, and on dev1 the MCP entry renamed
  `linux-strih-lx` -> `linux-strih-snv` (the calibrate push plans name the new one, issue 1414).
- **The clock role is now a PARAMETER, and post-M4 the notebook IS the fleet NTP master (updated
  #1317 remainder, 22.9.2026 — the parallel run ENDED with the M4 cut-over on 20.9.).** The old
  "dantesync CLIENT only, the Windows PC keeps the single NTP-master role" contract was true ONLY
  during the parallel run; it is STALE. Since M4, `strih.lan` = the notebook (10.77.9.202) and the
  cam boxes take NTP from it, so `setup-strih.sh` step 2 provisions dantesync with a ROLE
  (the box fact `STRIH_DANTESYNC_ROLE`, strih-snv = **`server`**; issue 1361 retired the per-run
  `STRIH_LX_DANTESYNC_ROLE` knob): `strih_dantesync_unit_text ROLE [ARGS]` renders
  the bare NTP-master ExecStart for `server` (folding the live hand `dsync.service.d/10-ntp-master.conf`
  drop-in INTO the unit, and removing any stale drop-in), or `--ntp-server <host>` for the historical
  `client` role. The self-check is now the role-aware `strih_lx_dantesync_role_ok ROLE ARGS`
  (fail-closed on an AMBIGUOUS shape — server WITH args, client with a master/empty arg, an unknown
  role — but NEVER on a plain server role, which is correct post-M4); the internal
  `strih_lx_dantesync_is_client_not_master` is retained as the client-branch classifier. `verify-strih`
  adds a role live-check: `:8898/status` reachable + `mode` LOCK/NANO + (server role) an ntp UDP :123
  listener. To run a box as a client: `STRIH_DANTESYNC_ROLE=client` + `STRIH_DANTESYNC_UPSTREAM=<host>`
  in its fact file (a client with no upstream is refused -- there is no guessed `strih.lan` default).

  The NDI-output naming above follows the box hostname (issue 1414); the clock role is independent
  of it.

## dantesync on the fleet DATE MASTER: restart only on a real change (issue 1372)

**The hazard.** strih-snv is the fleet's dantesync **date master** in daily mode (`date_authority=master`,
`date_correction_mode=daily`). Its fleet line drifts ~0.7 s a day against NTP (the Dante GM runs ~8 ppm
off UTC) and is meant to be stepped only in the nightly 02:00Z window. **A restart of the master
re-derives the date AT ONCE, every follower joins, and the whole rig steps mid-day.** Every strih-snv
genlock deploy runs setup-strih, and step 2 used to rewrite the unit, remove `/var/run/dsync.lock`
and `systemctl restart dsync` on EVERY run. On 29.9.2026 00:35Z that took the fleet through a
0.67 s date step, and cg OBS program audio stayed broken until a relaunch (finding 5881495922).

**The decision (design 5881503623, Approach 1).** `strih_dantesync_restart_decision UNIT_CHANGED
BINARY_CHANGED ACTIVE BINARY_PRESENT` (pure, `scripts/lib/strih-provision.sh`) prints ONE token:

| Token | When | Step 2 does |
|---|---|---|
| `absent` | no `/usr/local/bin/dsync` | the unit is written + reloaded if it changed, no (re)start (a running daemon is never touched), WARN |
| `start` | not active | removes the stale lock when no process holds it, then `systemctl start` |
| `restart` | active AND the unit changed (its text, a removed drop-in, or the running process does not run its ExecStart) or the binary changed | `systemctl restart` on the reloaded unit, logged `RESTARTED (<why>)` |
| `keep` | active, nothing changed (the redeploy default) | nothing; logs `dsync.service: kept running (unit unchanged) -- no restart, the fleet date is untouched` |

Anything but four 0/1 values prints nothing and returns 2: a caller that could not read a state never
guesses a restart of the date master.

**The action** is `strih_dantesync_install UNIT_TEXT [ROLE]` in its own lib
`scripts/lib/strih-dantesync.sh` (the strih-drm-output.sh precedent: setup-strih.sh stays under its
1000-line budget). The lib also holds the byte-exact matcher, the drop-in probe, the ExecStart and
running-command readers and verify item 6c's verdict; setup-strih AND verify-strih source it. Step 2 emits
`DS_UNIT_TEXT="$(strih_dantesync_unit_text "$DS_ROLE" "$DS_ARGS")"` and hands it over; nothing else in
setup-strih writes, reloads or restarts dantesync.
- `unit_changed` is any of:
  - the text differs from the installed file (`strih_dantesync_unit_matches`, byte-exact: the file
    must hold exactly `printf '%s\n' "$UNIT_TEXT"`);
  - a `dsync.service.d/*.conf` drop-in existed and was removed (`strih_dantesync_dropins_present`;
    an empty drop-in dir is not a change);
  - the RUNNING process does not run the unit's ExecStart: `strih_dantesync_running_argv` reads
    `/proc/<MainPID>/cmdline` (dantesync execs in place, no fork, no argv rewrite) and compares it
    with `strih_dantesync_exec_start` (the unit's last `ExecStart=`). This catches a run killed after
    the write or after the reload, which the file alone reads as unchanged. It is read only when the
    daemon is active and the text and drop-ins did not already change.

  A text change writes the unit (temp + rename in its own dir). A change runs `daemon-reload`, and a
  restart runs on the reloaded unit.
- **`NeedDaemonReload` only reloads, it never restarts.** systemd keeps it MANAGER-WIDE
  (`unit_need_daemon_reload()` returns the manager's `unit_file_state_outdated`, set by a unit-file
  enable/disable/mask of ANY unit that is left without a daemon-reload -- `systemctl`'s own reload
  clears it; a touched identical file also reads yes). Review round 2
  reproduced a restart of an unchanged, running master from exactly that, which is the incident's
  shape. So a pending manager reload runs `daemon-reload` alone (logged `no restart`), and verify
  never grades it.
- **An operator-masked unit** (a `/dev/null` symlink, `strih_dantesync_unit_masked`) is left alone:
  never replaced, enabled or started (a rename would silently unmask it); verify 6c names it `masked`.
- A temp unit a killed run left behind (`.dsync.service.XXXXXX`) is swept; nothing else in the
  unit dir is touched.
- **Fail closed.** A matcher read error (cmp rc 2) or a missing `strih_dantesync_restart_decision`
  touches nothing and returns 1 (setup-strih then FAILs step 2). An unreadable running command line
  keeps the daemon running with a WARN. An unreadable state is never read as a change, because a
  change means a restart of the date master.
- **keep touches nothing.** `systemctl enable` reloads the whole manager, so it runs only when
  `systemctl is-enabled -q dsync` says the unit is not enabled yet.
- `binary_changed` is always 0: setup-strih installs the pinned binary only when NONE exists (a fresh
  box, issue 1412 G5, before the unit is written) and never touches an existing one; the box keeps no
  checksum marker. A new binary on a running box arrives only through `dantesync-fleet-upgrade.sh`,
  which restarts the daemon itself (the deliberate, canaried path, `.claude/rules/dantesync-fleet-upgrade.md`).
- The lock is an `flock` (dantesync `acquire_singleton_lock`), so a stale file never blocks a fresh
  daemon and removing it is only housekeeping. Removing the file while a process holds it (a dantesync
  outside the unit) would let a second instance lock a new inode. So it is removed on `start` only,
  and only after `flock -n "$lock" true` proves no process holds it; a held lock is kept with a warning.
- The `STRIH_DANTESYNC_UNIT` / `_DROPIN_DIR` / `_LOCK` / `_BIN` paths are test seams that default to
  the real box paths; `tests/python/test_strih_dantesync_keep_running_1372.py` runs the real action
  against a temp root with a fake `systemctl` on PATH (it logs argv, answers `is-active` / `is-enabled`
  / `show -p NeedDaemonReload|MainPID`, and snapshots the unit at `daemon-reload`, which pins
  write -> reload -> restart) and a fake `/proc` through the `STRIH_DANTESYNC_PROC` seam.

**Known limit:** the running-process check sees only the command line. A run killed between the
write/reload and the restart of a change to ANOTHER unit field (`RestartSec=`, `After=` ...) leaves the
process on the old settings; those fields only matter at its next (re)start. Checked read-only on
dev1's own dantesync: MainPID cmdline = unit ExecStart = `/usr/local/bin/dsync`.

**A unit change still restarts it, and still steps the date.** That is rare and deliberate, and the
restart line names it. **Schedule any dantesync unit change (a role change, an ExecStart edit, a
removed hand drop-in) for the nightly window**, never a daytime deploy. The follower side (dantesync
keeping the fleet line across a master restart) is a dantesync ticket, not this repo's.

**verify-strih item 6c `(dantesync-unit)`** grades, read-only, through `strih_dantesync_unit_verdict`
(`ok` | `masked` | `differs` | `dropin` | `not-applied` | `unreadable`): `/etc/systemd/system/dsync.service`
is byte-identical to the provisioned unit for the box's role, no drop-in overrides it, and the running
process runs its ExecStart (no readable process = not graded there; items 6/6b grade liveness). A drift
is caught THERE, never by a blind restart on the next deploy; a kept-running daemon on a matching unit
passes. The pytest runs the item's real text under `set -euo pipefail` with only its unit path moved.
verify-strih.sh reached 1002 lines with item 36 (issue 1391). Issue 1399 split item 28's collection
reads into `scripts/lib/strih-obs-collection.sh` before adding items 37/38 (the session apps,
`.claude/rules/strih-session-apps.md`), so it is ~970 lines now; a new item still goes into a lib.
Item 41 (issue 1404, the stream program-audio sampler moved here from dev1) is such a lib grader:
`scripts/lib/strih-program-audio.sh` (sourced by strih-provision.sh) holds setup-strih step 16e + the
item's 3 rows; verify-strih gained 4 lines. Details: `.claude/rules/program-audio-guard.md` ("The host").
**The cambox log sink (issue 1394)** is setup-strih step 16k / verify-strih item 46, one call each
(`scripts/lib/strih-cambox-log-sink.sh`, `.claude/rules/cambox-remote-logging.md`); four repeated
"A lettered sub-step so TOTAL_STEPS stays 17" comment lines in setup-strih paid for the step, and
item 46's comment rides on its own call line. Both scripts are now exactly 1000 lines.
**verify-strih.sh is exactly 1000 lines; setup-strih.sh is ~966** (issue 1415 added the one
`obs_box_timezone` call to step 1 and folded the timezone fix hint into item 32's existing line;
issue 1418 moved the step-7 [BasicWindow] upsert into `scripts/lib/strih-operator.sh` and paid for
item 43's two lines by shortening item 16 in place).
`test_verify_strih_stays_within_its_line_budget` (tests/python/test_strih_session_apps_1399.py)
FAILs either file at 1001: the next step or item goes into a lib (the step-16d/16e shape: one
lettered `step` line + one lib call in setup-strih), and an edit to an existing line must not add one.

**Before the first strih-snv deploy of this change, read the master's command line** (read-only, on the
box): `tr '\0' ' ' < /proc/$(systemctl show -p MainPID --value dantesync)/cmdline | sed 's/ *$//'` must
read `/usr/local/bin/dsync` (the server unit's ExecStart), or run verify-strih item 6c. A mismatch is now
a restart trigger by design, so a `not-applied` master is deployed in the nightly window only.

**Live acceptance on the next strih-snv genlock deploy:** `ActiveEnterTimestamp` of dantesync on strih-snv
unchanged, the master's `last_date_step_ts` unchanged, and the deploy log shows the `kept running` line.

## dsync binds PTP to the declared rig NIC: `--interface` (issue 1439, ROZHODNUTÉ 1.11.2026)

The owner ruled that dsync's PTP NIC is set explicitly, never picked by chance. On 1.11.2026,
stream-snv's VBAN-leg NIC got its address first, and dantesync 1.20.0 joined PTP there for a whole
production.

- **The unit.** `strih_dantesync_unit_text ROLE ARGS RIG_NIC` appends `--interface <RIG_NIC>` to
  ExecStart. A name that is not 1-15 of `[A-Za-z0-9._-]`, or one that starts with `-`, emits nothing.
- **No ExecStartPre wait.** dsync >= 1.21 waits for the configured NIC and never falls back. The 1.11
  stopgap waited for the rig IP, which only worked while the rig NIC had the lowest ifindex.
- **Where the NIC comes from.** setup-strih step 2 and verify item 6c both use
  `strih_dantesync_rig_nic` (`scripts/lib/strih-dantesync.sh`). It follows the ONE rig-NIC rule,
  `strih_lx_rig_nic`: `STRIH_NIC_IFACE`, then the fact `STRIH_NIC_DRIVER`, then the NIC carrying
  STRIH_IP. An unresolved NIC fails step 2, so no unit is ever written without the flag.
- **Verify item 6d** (`strih_dantesync_iface_grade` over the pure `strih_dantesync_iface_verdict`)
  reads dsync's OWN `/status` once, bounded. Both `ptp_interface_configured` and `ptp_interface` must
  equal the rig NIC. The verdicts are `not-configured` / `configured-elsewhere` / `joined-elsewhere` /
  `unreadable` / `norig`, all FAIL. The boot-journal join reader is gone.
- **Rollout cost.** The first setup-strih run after this change rewrites the unit, so it restarts
  dsync once on each box. On the date master that keeps the fleet date (`date-offset.json`, since
  1.15).
- **The 1361 golden** renders the unit with `enp7s0` (render.sh `${STRIH_NIC_IFACE:-enp7s0}`), the
  strih-snv rig NIC.
- **Camboxes** (issue 1439 part 2): `scripts/lib/cambox-dsync-unit.sh` holds the unit
  (`cambox_dsync_unit_text [NIC]`, byte-identical to the old STEP 17 heredoc without a NIC,
  ` --interface <NIC>` after `--ntp-server strih.lan` with one) and the NIC rule `cambox_lan_nic
  SYSROOT` = the ONE `enp*` with a `device` link AND `carrier` 1 (the netplan #1155 name rule: the
  bkshading USB link is `enx*`, a VLAN has no device link). Every live cambox has TWO onboard r8169
  ports and the cable sits in either (read 9.11.2026: cam2 enp3s0, cam3 enp1s0, cam5 enp2s0), so the
  cabled port decides; none or two cabled = rc 1 by name, never a guess. A cable moved to the other
  port later leaves dsync waiting on the old one (it never falls back): `(ba)` FAILs and the apply
  re-binds it.
  - setup-device STEP 17 writes through both (enable-only, fails by name on an unresolved NIC).
  - verify-device `(ba)` grades `/status` + the unit's ExecStart over the SAME verdict.
  - A live box gets it from `scripts/cambox-ro-units-apply.sh`: the unit written in the verified rw
    window when it differs, `systemctl restart dsync` only after the close and only when written, then
    a bounded `/status` read-back (locked + configured == joined == the NIC,
    `CAMBOX_RO_UNITS_DSYNC_WAIT_S` default 150 s, the cold lock ~95 s). One dsync restart per cambox,
    off-production. Its FAIL lines keep the `FAIL: [issue 1394]` prefix the CLI's RESULT reads.
- **One verdict for every node class:** `dsync_iface_verdict` / `dsync_iface_grade` live in
  `scripts/lib/dsync-iface.sh` (with the `is_locked` + NIC field reader the apply embeds via
  `declare -f`); `strih_dantesync_iface_*` are thin wrappers kept for verify-strih item 6d.
- Tests: `tests/python/test_strih_dantesync_interface_1439.py` (the OBS boxes),
  `tests/python/test_cambox_dsync_interface_1439.py` (the camboxes: the resolver over a fake sysfs, the
  unit, STEP 17's real lines, `(ba)` run as its slice, the apply on the issue-1407 fake box).

## Ubuntu 26.04 (owner ROZHODNUTÉ 18.9.2026)

The strih-snv notebook runs **Ubuntu 26.04 LTS (resolute)**, NOT 24.04 (owner: „chcem prejst na 26
to je nova lts verzia … mal by byt este lepsi support"). This is a deliberate divergence from
imag-nb (retired to the owner, noble) — strih-snv is the only Linux OBS box, so its bundle builds on
a different image than imag's.

Box facts (live on 10.77.9.187, 26.04.1 LTS `resolute`, i5-13450HX / RTX 5050 Mobile GB207M):

- `linux-generic-hwe-26.04` (7.0.0-31) EXISTS on 26.04, so the derived HWE kernel name works
  directly; `linux-generic` is the GA fallback.
- `nvidia-driver-595-open` (595.91.07-0ubuntu0.26.04.1) is recommended for the RTX 5050 — the SAME
  driver `setup-imag.sh` step 9 installs (the proprietary 595 does not init Blackwell).
- Runtime sonames differ from noble: `libavcodec62` (ffmpeg 8.0.1), `libqt6core6t64` 6.10.2 —
  noble's `libavcodec60` / `libqt6core6` do NOT exist there, so a **24.04-built bundle cannot load**.
  `libgles2-mesa-dev` / `libpipewire-0.3-dev` / `qt6-base-dev` exist under the same names.

What this decision changed (issue 1317, owner 18.9.):

1. **CI: the strih variant builds on the `ubuntu-26.04` hosted runner.** `linux-genlock.yml` job
   `linux-genlock-build-strih` is `runs-on: ubuntu-26.04` (ONLY that job — the imag-parity
   `linux-genlock-build` full build and `linux-distroav-compile-check` stay on `ubuntu-24.04`). The
   apt dependency list stays the shared `OBS_APT_PACKAGES` (the names above exist on 26.04); if a
   package name ever differs on resolute the job fails loud and the fix is a strih-scoped apt
   override, never dropping a dependency. The CEF pin is unchanged (CEF 6533 is glibc-portable).
2. **The release-parity marker + gate.** The Stage step writes `TARGET-RELEASE: ubuntu-26.04` into
   `STRIH_BUILD_FLAGS.txt`, single-sourced from the job env `STRIH_TARGET_RELEASE: 'ubuntu-26.04'`
   (`runs-on` cannot read job env, so `tests/linux_genlock_workflow_gate.rs` pins the two literals
   EQUAL). The pure predicate `strih_lx_release_parity_ok BUNDLE_FLAGS_TEXT BOX_VERSION_ID`
   (`scripts/lib/strih-provision.sh`) → 0 iff the flags text carries `TARGET-RELEASE:
   ubuntu-<BOX_VERSION_ID>`; a mismatch OR an absent marker OR an empty VERSION_ID → 1 (fail-closed).
   `setup-strih.sh` step 4 gates the STAGED bundle's marker vs the box `/etc/os-release` VERSION_ID
   BEFORE the `cp -a` install (`fail` on mismatch — never install a bundle built for another
   release), and `verify-strih.sh` item 15 asserts the SAME on the installed bundle. So a
   24.04-built bundle can never silently run on the 26.04 box (it would crash OBS at load).
3. **The installer kernel is release-derived.** `scripts/install-imag-nb.sh` gains a pure
   `imag_kernel_meta_package VERSION_ID AVAILABLE` (`linux-generic-hwe-<VERSION_ID>` when that exact
   name is in the target's `apt-cache pkgnames linux-generic` list, else `linux-generic`; empty
   VERSION_ID → non-zero). The chroot step reads `VERSION_ID` from the target's `/etc/os-release`
   and the available list inside the chroot (after its apt-get update), then installs the derived
   meta — so the ONE installer serves both a 24.04 and a 26.04 live stick, never a hardcoded noble
   literal. The `ls /boot/vmlinuz-*` fail-loud checks are unchanged.

Static IP: provisioned at **10.77.9.203** during the parallel run; since the M4 cut-over (20.9.2026)
strih-snv is the production strih at **10.77.9.202** (the Windows strih PC is retired). The rig DNS
answers `strih-snv.lan` (and the old `strih.lan`) with .202 (read 13.10.2026), but every dev1
consumer still dials the IP — the obs-fleet row is `strih-snv|10.77.9.202|linux-genlock|always`
(`.claude/rules/obs-fleet-list.md`).

## Module structure (the source-of-truth split)

- **`scripts/lib/strih-provision.sh`** — the ONE place the strih-snv role FACTS + pure decisions live
  (the `obs-fleet.sh` / `camera-set.sh` source-only convention: `# airuleset:script-ok`, no
  top-level statements, no `set -euo pipefail` leak). Sourced by `setup-strih.sh`, `verify-strih.sh`
  AND `tests/strih_provision_pure_functions.rs`. Pure fns: the 10 NDI inputs,
  the namespaced outputs/republishes, the floor-3 latency, the strih CI artifact name, the
  dantesync-client args + client-not-master check, the profile facts, the MiniFuse-4/PipeWire audio
  route + fail-loud TODO predicate, the output-name + no-2nd-STRIH-SNV guards, and the verify
  predicates (render-tick / distroav-loaded / nvenc-available / single-timesync-authority).
- **`scripts/setup-strih.sh`** — numbered, enable-only, fail-loud, idempotent provisioning flow
  (13 steps) run ON the box as root; models `setup-imag.sh`. BASH_SOURCE-guarded so the tests can
  source it. Reuses `genlock_write_markers` (never re-implemented) and the canonical remoteos-mcp /
  bundle-state tooling.
- **`scripts/verify-strih.sh`** — the acceptance gate; feeds live reads into the lib predicates and
  exits non-zero on any failed item. Latency pins are REPORT-ONLY vs
  `scripts/latency-pins-baseline.json`'s `strih-snv` key (`_all_camera_ndi_inputs_ms` = 3).

## OBS supervision launcher pair — strih-obs-start.sh / strih-obs-stop.sh (issue 1317, DONE)

`systemd/strih-obs.service` (`ExecStart=/usr/local/bin/strih-obs-start.sh`,
`ExecStop=/usr/local/bin/strih-obs-stop.sh --exec-stop`) supervises OBS on strih-snv — the sibling of
`imag-obs.service` / `imag-obs-start.sh` (issue 882). The launcher pair now EXISTS
(`scripts/strih-obs-start.sh` / `scripts/strih-obs-stop.sh`); before it landed the enabled user unit
flapped `203/EXEC` (executable not found, `Restart=on-failure`) and `verify-strih.sh` failed at "OBS
not running under the supervisor".

- **strih-snv facts the imag launcher does NOT cover** (why it is a bespoke pair, never a symlink to
  the imag one): a GNOME **Wayland** session on 26.04 (`DISPLAY` is unset in the user session — the
  start script resolves `WAYLAND_DISPLAY` from the `wayland-*` socket under `XDG_RUNTIME_DIR`, else
  XWayland `DISPLAY=:0` when an X socket exists, else FAILS LOUD, via `strih_resolve_session_env`);
  the OBS binary at `/opt/obs-genlock/bin/obs` (not on `PATH`); NO taskset pin unless
  `STRIH_ISOLATED_CPUS` / `/etc/strih-isolated-cpus.conf` exists (never a guessed pin, the imag #841
  lesson; the issue-1485 Dante CPU reservation that narrowed it is removed, `strih-dante-input.md`); NO
  DRM lease. `--profile` / `--collection` are passed only when those OBS dirs
  exist (a fresh box has none → default).
- **The scene-seeder preflight + launch-time seed (issue 1317, DONE — was a follow-up).** After the
  `[ -x "$OBS_BIN" ]` check and BEFORE launching OBS, the start script preflights the seed's Python
  import chain (`python3 -c "… import strih_scenes"`) and FAILS the unit if it is broken (a missing
  `python3-websocket` etc.) — the imag issue 1156 pattern, so a broken seed never `Restart`-loops a
  live OBS. Then, AFTER the `:4455` WS-up wait (+ a 2 s ident settle), it runs
  `python3 /usr/local/bin/strih_scenes.py --bootstrap`. See the "OBS input/scene/Studio-Mode seeder"
  section below.
- **The unit lifetime IS OBS's lifetime** (`Type=simple`, the imag #882 pattern): the start script
  `wait`s on the OBS pid and propagates its exit — a segfault → non-zero → `Restart=on-failure`; an
  operator quit → 0 → left alone. The stop script routes a PLAIN invocation through
  `systemctl --user stop` (so a deliberate stop is never mistaken for a crash and re-launched), and
  runs the SIGTERM → 15 s → SIGKILL ladder only under `--exec-stop` (the unit's own `ExecStop` mode).
- **The install + lock-step gate.** `setup-strih.sh` step 8 `install -m 0755`s BOTH launchers into
  `/usr/local/bin` BEFORE `systemctl --user enable`. `scripts/lib/strih-provision.sh`
  `strih_launcher_pair_ok <bin-dir>` (both present + executable; prints the missing/non-executable
  name) is checked by `verify-strih.sh` FIRST — before the "OBS running under the supervisor" item —
  so a dangling launcher names itself. A `tests/strih_provision_pure_functions.rs` lock-step anchor
  pins the unit's ExecStart/ExecStop basenames EQUAL to the installed launcher basenames, so a future
  rename can never re-dangle the ExecStart target.

## OBS input/scene/Studio-Mode seeder — strih_scenes.py (issue 1317, DONE)

strih-snv's OBS boots EMPTY (no scenes/inputs) — it cannot receive or switch any fleet source until
something seeds it. `scripts/strih_scenes.py` is the focused strih-snv sibling of `imag_scenes.py`
(seeded on every launch), reusing the on-box `obs_phase2.py` certified-genlock primitives instead of
importing imag's 70 KB DRM-lease/encoder/picom machinery that strih-snv does not need.

- **SCOPE: the 10 NDI INPUTS + one per-input scene + Studio Mode**, read from
  `/opt/camera-box/strih-seed.json` (setup-strih.sh step 6). The **5 STRIH-SNV NDI OUTPUTS are a
  SEPARATE ticket** — the seeder never touches `outputs`.
- **Pure helpers (testable, no rig):** `parse_seed_manifest(text) → (inputs, outputs, latency)`;
  `certified_genlock_settings(latency)` = the locked baseline `{ndi_bw_mode:0, genlock_fifo:True,
  ndi_sync:2, latency:<floor>}` (latency rides the manifest floor **3**, NOT obs_phase2's probe
  default 0); `seed_inputs(inputs, latency)` → one `{scene, input, ndi_source_name, settings}` per
  input (scene = the source display name e.g. `CAM1 (usb)`; input = `NDI ` + name, kept DISTINCT from
  the scene; `ndi_source_name` is a TOP-LEVEL field, not inside `settings`); `scene_order`;
  `input_parity_problems`. Duplicate/empty names are dropped so a repeated name never double-creates.
- **`--bootstrap` (the default action):** connect WS (`127.0.0.1:4455`, no-auth), per input
  `CreateScene` + `CreateInput` (kind `ndi_source`) ignoring "already exists", THEN re-apply the
  certified settings over an EXISTING input (`SetInputSettings overlay:True`) — because `CreateInput`
  on an existing input fails "already exists" and would NOT update settings, so genlock_fifo could
  otherwise silently drift off across a relaunch (genlock is not a forgettable toggle). Read-back-verify
  each `ndi_source_name` via `obs_phase2.reenforce_ndi_name` (the #795-safe #1158 shape) when
  obs_phase2 is importable, else a direct overlay set + read-back. Finally `SetStudioModeEnabled true`.
- **`--verify-parity` (read-only):** prints ONE whole line `strih ndi inputs: OK` (or the problem
  list) that `verify-strih.sh` item 4b greps with `grep -qxF`, **report-only** so a not-yet-launched
  box (OBS/WS down) is a NOTE, never a hard FAIL — the seed is a LAUNCH-time action, not a
  provisioning artifact.
- **The camera class carries the floor on `genlock_latency_ms_src`, NEVER on the stock `latency`
  key (live finding 19.9.2026).** DistroAV's `latency` is a receive-buffer MODE enum (0 NORMAL /
  1 LOW — `imag_scenes.py` and the feedback class use `1`), and the genlock build's certified
  coercion forces it back to `0` on every `genlock_fifo` input. The original seed wrote `latency: 3`
  there, so the effective read-back never matched the class and the first `--bootstrap` after the 2ME
  fix reported all 8 camera inputs "healed" on a healthy box (a SetInputSettings + ndi_source_name
  re-enforce on every launch — never the pure read the update-only path promises). The 3 ms floor is
  the per-source `genlock_latency_ms_src` pin (issue 235 single knob; `latency-pins-verify.md`), which
  the genlock build defaults to 3, so a healthy camera reads back `latency 0` + `genlock_latency_ms_src
  3` and `settings_update_needed` is False. When a class key looks "always dirty", read the effective
  settings on the live box FIRST (`_effective_input_settings`) — a coerced key is not a drifted key.
- **obs_phase2 is imported LAZILY** (`_obs_phase2_module`, the #1156 class): an older box may lack it,
  so the read-back verify degrades to a direct set rather than crashing the boot seed. The top-level
  `from websocket import create_connection` IS the dep the launch preflight validates.
- **Install + launch wiring.** `setup-strih.sh` step 6 `install -m 0755 "${HERE}/strih_scenes.py"
  /usr/local/bin/strih_scenes.py` (fail-loud if absent next to the script), alongside the manifest +
  `obs_phase2.py`. `strih-obs-start.sh` preflights `import strih_scenes` BEFORE launch and runs
  `--bootstrap` AFTER the `:4455` wait. Tests: `tests/python/test_strih_scenes_1317.py` (pure helpers +
  the two static-anchor asserts on the launcher/setup wiring — a python assert over the script text).

## 2ME feedback inputs are NOT genlocked — per-input settings class (issue 1317, DONE)

The seed is split into TWO settings CLASSES keyed on the input display NAME, not one uniform genlock
dict:

- **`camera` class** — the certified genlock dict (`genlock_fifo=True, ndi_sync=2, ndi_bw_mode=0,
  latency=<manifest floor>`), for the `CAMn (usb)` grabbers AND the `RESOLUME-SNV (cg-obs)` sender
  (a genlocked sender per issue 1300).
- **`feedback` class** — `ndi_sync=1` (SOURCE_TIMING), `latency=1`, `ndi_bw_mode=0`, and
  `genlock_fifo=False` (**explicit `False`, not omitted** — so `SetInputSettings(overlay=True)` CLEARS
  a mis-seeded `genlock_fifo=True` off an already-existing input; an omitted key would leave the stale
  `True`), for any name ending `(2ME PGM)` / `(2ME PVW)` regardless of the `STRIH-SNV` / future
  `STRIH-SNV` self-loop prefix (issue 1347 inherits it by suffix).

**Why:** the `STRIH-SNV (2ME PGM)` / `(2ME PVW)` inputs are the strih's own POST-RENDER 30 fps
program/preview outputs received back as monitoring feedback. A post-render output is off the camera
boundary grid and every program CUT is a timecode discontinuity, so a genlock FIFO underruns and
relocks on every cut — **110,222 underruns / 899 relocks measured live on strih-snv 19.9.** against 4–73
underruns total on the genlocked cameras. This mirrors the Windows strih, which receives these
NON-genlocked (`light.json` `NDI 2ME PGM`/`PVW`: `ndi_sync:1, latency:1`, no `genlock_fifo`).

- **Seams:** `input_class_for(name) → "camera"|"feedback"`; `input_settings_for(name, latency)` returns
  the class dict; `seed_inputs` applies it per input (the real manifest → exactly **8 camera + 2
  feedback**). `input_parity_problems` is class-aware (a feedback input left `genlock_fifo=True` is
  flagged; a camera without genlock is flagged as before).
- **`--bootstrap` is UPDATE-ONLY.** Per input it reads the effective settings (`_effective_input_settings`,
  the obs_phase2 defaults-merged shape, reusing the file's own `Obs.req`) and emits
  `SetInputSettings(overlay=True)` ONLY on a class mismatch (`settings_update_needed`), re-enforcing the
  `ndi_source_name` only after a real change — so a healthy relaunch is a pure read and a mis-seeded box
  self-heals on the next `--bootstrap`. Never deletes/recreates an input.
- **verify-strih.sh item 4b** prints a report-only `seeded input classes -- N camera, M feedback (...)`
  NOTE from the seeder's `strih ndi input classes:` line; the `strih ndi inputs: OK` verdict line
  (`grep -qxF` anchor) is unchanged.

## Fixed HDMI output = the in-OBS DRM-lease output, view Program / Multiview (issue 1346)

**The owner ROZHODNUTÉ (24.9.2026, answer „1"; supersedes the 19.9. fullscreen-projector choice):**
the strih-snv HDMI output is the SAME fixed hardware output imag has — the vendored libobs DRM-lease
output from issue 1152 (`.claude/rules/obs-drm-output.md`) — selectable between the Program and the
BUILT-IN frontend Multiview. It is **never an OBS projector window and never the desktop**. The 19.9.
projector choice existed only because the then-GNOME-Wayland strih-snv could not take an X RandR
lease; strih-snv has run Xorg + openbox since 23.9.

- **The config is the module's own contract:** `~/.camera-box/drm-output.json` of the OBS user, ONE
  machine-written line `{"enabled":true,"connector":"HDMI-0","argb":2105376,"view":"multiview"}`.
  The connector is the **X RandR output name** (NVIDIA-primary strih-snv prints `HDMI-0`; modesetting
  would print `HDMI-1`), never the kernel name `HDMI-A-1`. `"view"` absent = program (imag unchanged).
- **setup-strih step 6** writes it (pure helpers in `scripts/lib/strih-drm-output.sh`) ONLY when a
  kernel HDMI connector reads `connected` AND X RandR names it (`xrandr --query` as the desktop user
  on `:0`); otherwise a loud `SKIP issue 1346`. Today strih-snv is eDP-only, so it SKIPs. An existing
  file is the operator's choice and is left alone. The retired `/opt/camera-box/strih-lx-projector.json`
  is removed; its `"type"` seeds the initial view (default multiview). The root-run step refuses a
  symlinked config path and writes the file with `install -o <desktop user>` (never a root redirect).
- **The desktop never touches HDMI:** the kiosk autostart (`strih_openbox_autostart_text`) turns EVERY
  HDMI output off in X (the panel is the only desktop screen), and `strih-obs-start.sh` runs
  `xrandr --output <connector> --off` before the OBS launch whenever the config arms the lease
  (classified by `strih_scenes.drm_output_lease_connector`, the C module's contract, pinned equal to
  imag's classifier). Residual: the kernel console / lightdm before the autostart can still light HDMI
  for a moment at boot (an xorg.conf `Option "Enable" "false"` would be a baseline change).
- **The operator switch is IN OBS:** Tools > `HDMI výstup: Program` / `HDMI výstup: Multiview`
  (the Linux-only frontend component `components/DrmOutputView.cpp`). It switches live and persists the
  `"view"` key through libobs (`obs_drm_output_set_view`). `strih_scenes.py --projector
  program|multiview` is the scripted twin — it rewrites only the `"view"` key (every other key kept,
  one compact line) and takes effect at the next OBS start; run it as the desktop user (the file is in
  their home). It fails loud when the output is not provisioned.
- **The Multiview is the stock one:** one extra `Multiview` instance, held only while the output is
  active AND the view is multiview, configured from the same `BasicWindow` `Multiview*` settings the
  projectors use, refreshed from `OBSProjector::UpdateMultiviewProjectors`, cleared with the
  projectors in `ClearSceneData`. It renders the program scenes themselves, like every other
  built-in Multiview (the issue-1242 low-bandwidth `MV` twins were removed 28.9.2026). The operator's
  LAPTOP projector stays (SaveProjectors=true + the
  ProjectorAlwaysOnTop=false pre-seed in step 7 are kept for it).
- **verify-strih item 4c** (`strih_drm_output_verdict`): SKIP (`skip-no-hdmi`) with no HDMI monitor;
  NOTE `hdmi-unplugged` when armed but unplugged; FAIL `classify-failed` (the strih_scenes import
  failed, the one-liner prints `? program`) / `config-missing` / `view-invalid` /
  `lease-not-live` (no `drm-output: program scanout LIVE` in the newest OBS log) /
  `multiview-not-live` (view multiview but no `drm-output: multiview bind LIVE`). HDMI presence
  follows the backend (`strih_drm_hdmi_connected SYSFS BACKEND XRANDR_TEXT`):
  - **lease** = the KERNEL status — after a lease X RandR can stick at `disconnected`;
  - **vk-direct** = the X RandR view (`strih_drm_xrandr_query`, display :0 with the desktop user's
    Xauthority). The NVIDIA X driver does not drive the KMS connector status: live strih-snv
    25.9.2026 read `card1-HDMI-A-1 disconnected` with `HDMI-0 connected` in X. A connected output
    with NO mode/CRTC counts too (how xrandr lists HDMI-0 while vk-direct holds it). An empty X answer
    is never connected. Step 6 then SKIPs by name ("xrandr on :0 answered nothing"), and it queries
    X only when no config exists yet. Verify reads the fact BEFORE the detector.
  - An X view verify could not read on a vk-direct box grades **`x-unreadable` (FAIL)**. The cause
    is Xorg down, or the caller cannot read the desktop user's `.Xauthority`. It is UNKNOWN by name,
    never a measured "no HDMI" `skip-no-hdmi` that would hide `present-dead` / `lease-not-live` /
    `backend-drift` (review round 1).
  - Main design 5840508308.
- **Backend = a box fact (owner 25.9.2026: the BUILT-IN HDMI, NVIDIA-driven):** the fact
  `STRIH_HDMI_OUTPUT_BACKEND` (`lease` | `vk-direct`; strih-snv = `vk-direct`, strih-pp TODO_OWNER)
  picks how the output leaves X — the NVIDIA X driver refuses the lease, so strih-snv uses the Vulkan
  direct-display backend (`.claude/rules/obs-drm-output.md`, vk-direct section). Step 6 is ONE call,
  `strih_drm_output_provision` in `scripts/lib/strih-drm-output.sh` (setup-strih.sh stays under the
  1000-line budget): it writes the fact into a fresh config (`strih_drm_output_config_json CONN VIEW
  BACKEND`; lease = the ABSENT key), UPSERTS it into an existing one as the desktop user
  (`strih_scenes.write_drm_backend`, the view kept; an import failure is named), installs
  `libvulkan1` (a failure FAILS the step) and warns on a missing NVIDIA ICD. Verify item 4c adds
  `backend-invalid` / `backend-drift` (the config backend vs the fact; skipped when either is unread)
  and `present-dead` (`strih_drm_vk_present_dead`: the vk present loop exited with no stop after it).
  Both Python classifiers (strih_scenes + imag_scenes, pinned equal) treat an unknown backend as
  dormant, so the wrapper never takes the connector out of X for an output the C will not start.
- **Tests:** `tests/strih_drm_output_provision_1346.rs` (the lib helpers + the wiring anchors),
  `tests/python/test_strih_drm_output_1346.py` (the Python grammar, the shared
  `tests/fixtures/drm_output_view_parity.tsv` with the C lift, read/write, the CLI) and
  `obs:tests/vendored/tests/drm_output_view_1346.rs` (the vendored side).
- **Live acceptance (supervisor/owner, needs an HDMI monitor on strih-snv):** FULL-bundle deploy (a
  frontend + libobs change) → plug the monitor → re-run setup-strih step 6 → restart
  `strih-obs.service` → both views scan out (switch in Tools), the choice survives an OBS restart,
  `program-render-audit lagged=0` with the Multiview view, the grid shows labels + tally, and the
  desktop never shows on HDMI.

## Runtime packages + the /usr prefix install (issue 1317, DONE)

The genlock bundle is a tarball BUILT for the `/usr` prefix and links release-specific Qt6 /
ffmpeg 8 / libOpenGL runtime libraries. Before this, `setup-strih.sh` step 4 only `cp -a`d the tree
to `/opt/obs-genlock` (on no loader path) and installed NO runtime packages, so on a fresh 26.04 box
`obs` died at exec with `libavcodec.so.62: cannot open shared object file` (13 unresolved sonames:
`libQt6{Core,DBus,Gui,Network,Svg,Widgets,Xml}.so.6`, `libavcodec.so.62`, `libavformat.so.62`,
`libavutil.so.60`, `libOpenGL.so.0`, plus the bundle's own `libobs.so.30` / `libobs-frontend-api.so.30`).

- **CI records the runtime package list into the bundle.** `scripts/genlock-runtime-packages.sh
  --stage <dir> --out <file>` walks `ldd` over the staged `bin/obs` + every `*.so` (with the stage
  lib dirs on `LD_LIBRARY_PATH` so bundle-internal sonames resolve INSIDE the tree and are DROPPED),
  maps each remaining resolved SYSTEM library path to its apt package via `dpkg -S`, and writes the
  sorted-unique package list to `RUNTIME_PACKAGES.txt`. It **fails loud on any `=> not found`**. The
  runner that BUILT the binary is the only authority on what it links (a hand-curated 26.04 list rots
  on every soname bump). Its pure half `runtime_packages_from_ldd STAGE` is sourceable + guarded for
  testing with fake `ldd`/`dpkg` on PATH. BOTH Linux jobs' Stage steps run it BEFORE
  `genlock-manifest.sh --stage` (a `Record runtime packages (#1317)` step) so `RUNTIME_PACKAGES.txt`
  is in the bundle manifest; it travels in BOTH bundles (a re-provisioned imag-nb hits the same gap).
- **setup-strih.sh step 4 installs the packages, then the bundle into its /usr prefix.**
  `strih_runtime_packages_from_file` (pure, comment/blank-safe parser in `scripts/lib/strih-provision.sh`)
  → `DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends <list>` BEFORE the
  bundle install; a bundle WITHOUT `RUNTIME_PACKAGES.txt` **fails the step** (the same fail-closed
  contract as `TARGET-RELEASE`). Then `strih_install_bundle_prefix <bundle> <libdir> <bindir>
  <sharedir>` installs libs → `/usr/lib/x86_64-linux-gnu` (root:root, dirs 0755, files a+rX — the
  issue-1236 perms normalize), `bin/obs` → `/usr/bin/obs` (0755 root), `share/obs` → `/usr/share/obs`,
  then `ldconfig`. `/opt/obs-genlock` STAYS the staged copy + marker home (`verify-strih.sh` reads
  the markers there).
- **The launcher runs `/usr/bin/obs`.** `scripts/strih-obs-start.sh` launches
  `${STRIH_OBS_BIN:-/usr/bin/obs}` (was `/opt/obs-genlock/bin/obs`).
- **verify-strih.sh gates both** (a new item BEFORE the "OBS running under the supervisor" check):
  `strih_ldd_unresolved` (pure parser of `ldd` output) over `/usr/bin/obs`,
  `/usr/lib/x86_64-linux-gnu/libobs.so.30` and `.../obs-plugins/distroav.so` must be EMPTY, AND
  `/opt/obs-genlock/RUNTIME_PACKAGES.txt` must exist with every listed package `dpkg -s` installed
  (the item names the first missing one).
- **Duplication to consolidate (deploy-arm follow-up).** `strih_install_bundle_prefix` deliberately
  duplicates ~30 lines of the imag on-box install program (the templated heredoc inside
  `scripts/deploy-genlock-fleet.sh`, its `cp -a` + issue-1236 perms-normalize + `ldconfig` block).
  That program has its own probe-gated anchors, so extracting a shared prefix-install helper is the
  `deploy-genlock-fleet.sh` strih-snv EXECUTE-arm follow-up's job — do it THEN, not now. (Part 6
  landed the execute arm WITHOUT touching strih-provision.sh -- it calls setup-strih.sh as it is --
  so this consolidation remains open -- a follow-up candidate in the part-6 LANE-RETURN.)

## Baseline completeness — the six live-found gaps, now durable (issue 1317, DONE)

Bringing the 26.04 notebook up by hand (18.9.2026) surfaced six provisioning steps `setup-strih.sh`
/ `verify-strih.sh` were missing (each hand-applied to get the box green, now made durable so a
fresh box reaches a green baseline like imag-nb from a single `setup-strih.sh` run):

1. **dantesync installed as a SERVICE (step 2).** step 2 used to only VALIDATE the client args, so
   the box had NO timesync. It now writes `/etc/systemd/system/dsync.service` via the pure
   `strih_dantesync_unit_text` (the cambox shape, but `Type=notify` since issue 1483, `obs-box-baseline.md`; `Restart=always`,
   `RestartSec=5`, `ExecStart=/usr/local/bin/dsync --ntp-server strih.lan`,
   `WantedBy=multi-user.target`), `daemon-reload`, clears a stale `/var/run/dsync.lock`, enables
   and (if the binary is present) restarts it. **Issue 1372 changed this:** the write, the reload, the
   lock removal and the (re)start now happen only on a real change -- see the date-master section
   above. `strih_dantesync_unit_text` **fail-closes** on an ambiguous role/args invocation (the
   parallel-run contract above); `--service` is a run mode, NOT an installer flag, so it never
   appears in the unit.
2. **The NDI 6.3.2 runtime (new step 4b).** `setup-strih.sh` had NO NDI-runtime step, so DistroAV
   loaded UI-only (`ERR-404 NDI library not found`). The imag step-10 recipe is now the shared
   **`scripts/lib/ndi-runtime.sh`** (`ndi_runtime_install_cmds NDI_PEER CAM_PW [USER] [NDI_DIR]`,
   emits the on-box statements for the caller to `eval`), reused by BOTH `setup-imag.sh` step 10
   (replacing its inline copy — behaviour unchanged, plus an idempotent perms-normalize) AND
   `setup-strih.sh` step 4b (before the OBS launch). It copies `libndi.so.*.*.*` from a cam box
   (default cam1; `STRIH_NDI_PEER=<ip>` overrides, `CAM_PW` required when the runtime is absent),
   **normalizes it root:root a+rX** (a 0600 copy gives the obs user `Permission denied` at dlopen),
   writes `/etc/ld.so.conf.d/ndi.conf` + `ldconfig` (NO `grep -q` on the pipe — the SIGPIPE footgun),
   the `/usr/local/lib/libndi.so.6` symlink DistroAV's Linux loader scans, and avahi-daemon.
3. **qt6-wayland (a RUNTIME_PACKAGES `--extra`).** OBS is a Wayland Qt app on 26.04 GNOME and aborts
   `Could not find the Qt platform plugin "wayland"` without it; it is DLOPEN'd at runtime so `ldd`
   never sees it. `genlock-runtime-packages.sh` gained a `--extra <pkg>` always-include flag (union
   helper `runtime_packages_with_always_include`); the strih CI recorder step passes
   `--extra qt6-wayland` so it rides `RUNTIME_PACKAGES.txt` and setup-strih step 4 apt-installs it.
   The non-Wayland imag bundle passes no `--extra`.
4. **OBS config dir owned by the desktop user (steps 5/7).** step 5's `mkdir -p "$OBS_CFG"` ran under
   sudo and root-owned `~/.config/obs-studio`, so the obs user could not create `.sentinel`
   (`Permission denied`). It is now `install -d -o "$DESKTOP_USER" -g "$DESKTOP_USER"`, and step 7
   chowns `$OBS_CFG` to the desktop user (catches an earlier root-seeded run).
5. **bundle-state :8899 server tree (step 9).** step 9 installed only the unit and WARNed the server
   tree was absent. It now installs the server tree (since issue 1386 every file in the ONE declared
   list `scripts/lib/bundle-state-files.sh`) under `/opt/camera-box` (the setup-imag step-28
   pattern, via `curl`+`GH_TOKEN`)
   BEFORE enabling `strih-bundle-state-server.service`, so the unit's `ExecStart` imports resolve.
6. **verify-strih.sh two false FAILs.** (a) item 6 read `/etc/dsync/config.json` — a
   Windows/imag artifact a flag-based Linux client never creates; it now asserts the dantesync UNIT
   is `active` + a FRESH in-bound offset via the SHARED `dantesync_offset_verdict` /
   `ptp_locked_from_journal` (the cambox verify-device `(d)` shape, sourced from
   `scripts/clock-offset-guard.sh`). (b) item 11's
   `[ "$(systemctl is-enabled sleep.target || echo masked)" = masked ]` DOUBLE-appended (a masked
   unit makes `is-enabled` print `masked` AND exit 1, so `|| echo masked` yields `masked\nmasked`) —
   a FALSE FAIL on a correctly-masked box. It now grades via the pure `strih_verify_sleep_masked`
   (FIRST line only), with the `|| echo masked` dropped.

Pure helpers added to `scripts/lib/strih-provision.sh`: `strih_dantesync_unit_text` +
`strih_verify_sleep_masked` (unit-tested in `tests/strih_provision_pure_functions.rs`); the new
shared lib `scripts/lib/ndi-runtime.sh` is unit-tested in `tests/ndi_runtime_lib.rs`; the
`--extra`/always-include mechanism in `tests/genlock_runtime_packages_1317.rs`.

## GOTCHA — an emit-and-eval `_cmd` helper's `${N:?}` fires on an EMPTY optional arg and silently no-ops the whole recipe (issue 1317 review)

The `ndi_runtime_install_cmds` / `strih_lx_chrome_sandbox_fix_cmd` family EMITS on-box bash for the
caller to `( eval "$(...)" ) || fail`. A parameter written `pw="${2:?cam pw required}"` fires the
`:?` guard on an **empty** value, not only an unset one — and callers pass optional args as
`"${CAM_PW:-}"` (empty when unset). So on an idempotent re-run where the arg is legitimately not
needed (the NDI runtime is already present, so no fetch, so no password), the emitter returns 1 with
**empty stdout**; `( eval "" ) || fail` then runs `eval ""` → exit 0, `|| fail` never triggers, and
the ENTIRE recipe — including the parts that should run unconditionally (perms-normalize, ldconfig,
symlinks, avahi) — is silently skipped while the caller prints success. A false-SUCCESS on re-runs,
invisible to a fresh-box test (which always supplies the arg).

**Fix:** make the arg `"${N-}"` (no colon, empty allowed) at the function header, and gate it ONLY
where it is actually used — move a `[ -n <arg> ] || { echo '…required' >&2; exit 1; }` INSIDE the
branch that needs it (the fetch `if`), not at the top. The unconditional tail then always emits. Bake
the arg `%q`-quoted so the emitted `[ -n <arg> ]` is safe for empty / spaces / shell-metachars (verify
all three parse via `ndi_runtime_install_cmds peer '' user | bash -n`). This preserves byte-equivalence
with an old inline block that ran its tail unconditionally.

## Staging + ssh gotchas for setup-strih (live, 18.9.2026)

- **The tree rsynced to the box must carry `scripts/` AND `systemd/`.** `setup-strih.sh` steps 8/9
  read `${HERE}/../systemd/strih-obs.service` (a sibling of `scripts/`), so a scripts-only sync FAILS
  at step 8 (`systemd/strih-obs.service not found next to this script`). Stage the repo `scripts/`
  and `systemd/` dirs together (run 2 on 18.9. failed exactly here until `systemd/` was synced).
- **Launching setup-strih over ssh needs the sudo password on stdin.** A bare `sudo … nohup … &` over
  ssh has no tty → the log holds only `sudo: A terminal is required to authenticate`. Use
  `echo "$PW" | sudo -S -p "" bash -c "nohup … &"`.
- **verify-strih from a staged tree also needs `vendor/av-sync-dock/src`.** Item 41's
  `(program-audio-files)` row compares the installed sampler headers with the checkout's
  `vendor/av-sync-dock/src/camera-box-{audio,marker-scan}.hpp`; a `scripts/ systemd/`-only
  stage reads them as `differs` (a false FAIL, 21.10.2026: the installed files matched the repo's
  sha256). Stage that dir too, or check the two hashes before believing the row.
- **A few steps on a live box, without the whole run:** a small driver does `set -- --box <box>;
  . scripts/setup-strih.sh` (the source-guard stops after the box facts and libs load, with `HERE`,
  `DESKTOP_USER`, `USER_HOME`, `OBS_CFG` set), then `obs_box_apt_lock_timeout` and the step calls
  exactly as setup-strih writes them (`strih_session_apps_install "${HERE}/.." ...`,
  `strih_operator_install ...`, `obs_box_panel_install ...`). One kiosk item alone is its own
  function from the step-11 lib (`obs_box_gpu_ready_install`, which `obs_box_kiosk` calls), never the
  whole `obs_box_kiosk`. A matrix change in a FULL run restarts a running hub
  (issue 1485, the install fingerprint); a run of single steps does not, so it also needs
  `systemctl restart intercom-hub`. Used for the post-production deploy of 21.10.2026 (issues
  1441/1454/1456/1457/1458); it never touches OBS. A full run without `STRIH_LX_BUNDLE_SRC` does not
  install OBS either (step 4 only warns), and while OBS runs some steps skip their OBS-file part with
  a WARN (step 16g's [BasicWindow] and projector seeding) and do the rest.
- **Poll with `pgrep -x setup-strih.sh`, never `pgrep -f`.** `pgrep -f setup-strih.sh` matches its OWN
  command line and reports RUNNING forever (run 1 on 18.9. "ran" for 20 min this way while setup had
  actually never started).
- **Each staged bundle is ~2.2 GB in `/tmp` (tmpfs, per-user quota) — the THIRD deploy fails
  `Disk quota exceeded` mid-rsync** (live 23.9.2026: two leftover `/tmp/genlock-stage-<sha>` dirs
  filled the operator's quota while `df` still showed 2.3 GB free). Before staging a new bundle,
  prune the old stage copies with the sanctioned sweep, never a hand `rm -rf`: copy
  `scripts/obs-backup-retention.sh` to the box and run `--local-sweep --keep-runs 1 --keep-days 0
  --backup-root /opt/obs-backup --stage-parent /tmp` (dry-run, read the plan), then the same with
  `--execute`. The installed copy lives in `/opt/obs-genlock`; stage dirs are transient.

## Audio — the local PipeWire graph (issue 1344, WIRED)

> **Issue 1440:** on a strih box whose facts need no sound server (strih role + a direct program VBAN +
> no `pipewire` hub participant: strih-snv, and strih-pp since 24.10.2026) step 12 PURGES PipeWire instead of installing this graph,
> behind an apt pin for every architecture, a `Provides: gstreamer1.0-pipewire` shim for RustDesk and an
> `apt-get -s` read that refuses anything outside the declared list; verify item 9b grades it. The
> section below stays true only for a hub-fed strih (none deployed). `.claude/rules/strih-pipewire-purge.md`.

There is NO Dante on the strih PC (owner 15.9.). **Program audio is a NETWORK stream, NOT the
MiniFuse** (design 20.9., corrected): the OBS program source `ASIO zvuk` = VB-Matrix slot VASIO8,
fed by `fohabl-strih` + `lv1-strih` VBAN (the mastered FOH mix). **The MiniFuse 4 carries only the
operator TALKBACK mic.** On Linux **PipeWire replaces VB-Matrix**: the intercom hub (issue 1345)
writes the summed program mix to a `strih-program` null sink OBS captures via
`strih-program.monitor` (the OBS input `ASIO zvuk`, now `pulse_input_capture`), and reads the
MiniFuse capture as the operator talkback into the N-1 mix. Full design + the DynamicUser decision:
`.claude/rules/intercom-pinned-release.md` "M2 — the local PipeWire audio bridge".

`setup-strih.sh` step 12 now **INSTALLS** the graph (no more fail-loud TODO / `STRIH_LX_AUDIO_WIRED`):
the operator-session `strih-program` null sink + a WirePlumber rule pinning the MiniFuse to its
pro-audio profile @48 kHz. The intercom-hub audio drop-in (runs the hub as the operator so its
pw-cat children reach the operator PipeWire session) is written by step 13 with the hub (issue 1439). The OBS `ASIO zvuk` input is seeded by
`strih_scenes.py --bootstrap` (the ONE allowed create in update-only mode). `verify-strih.sh` derives
the audio verdict (`strih_lx_program_audio_verdict`: sink present + OBS input pulse_input_capture +
hub program-rx; FOH-live level is a supervisor NOTE). **Supervisor live steps:** confirm the MiniFuse
capture node name against `wpctl status`, restart the operator PipeWire/WirePlumber for the sink to
appear, and do the FOH-live level acceptance. Arena stays on the Windows PC (Spout has no Linux); its
cg feed reaches the notebook over NDI (`RESOLUME-SNV (cg-obs)`).

### The MiniFuse period + graph quantum 1024 (issue 1345, owner accepted 25.9.2026)

The interkom became clean on 24.9.2026 only after two hand-made drop-ins. Step 12 now installs both:

- `~/.config/wireplumber/wireplumber.conf.d/51-minifuse-output-period.conf`
  (`strih_wireplumber_minifuse_output_period_conf`): the MiniFuse PLAYBACK node at
  `period-size 1024, period-num 3, headroom 256`. At the default period 256 against the 1024 graph it
  ran ~24 xruns/s, which was the buzz the operator heard.
- `~/.config/pipewire/pipewire.conf.d/51-strih-quantum-1024.conf` (`strih_pipewire_quantum_conf`):
  `default.clock.min-quantum = 1024`, so no client can pull the graph below the MiniFuse period.
  The hub capture child's `--latency 256` did exactly that, and the cameraman sounded robotic. The hub
  now asks 1024 too (`PW_CAT_RECORD_LATENCY_FRAMES = PW_GRAPH_BURST_FRAMES`).

Rules for this pair:

- Both renderers print the LIVE strih-snv text byte-for-byte, comment headers included (sha256
  checked against the box). On the hand-fixed box, a re-run logs `unchanged`.
- They are written by `obs_box_write_if_changed` (shared baseline lib): compare, rewrite only on a
  content, mode or owner difference, log, one atomic rename. Use it for any new rendered config file
  instead of a bare `>` redirect.
- verify-strih item **9b** FAILs when either file is missing or differs from its renderer. This is
  deliberately a hard FAIL, like every other provisioned-file check in verify-strih: a missing file is
  a provisioning gap that brings the buzz back. It then
  REPORTS the live graph quantum from `pw-metadata -n settings`, read in the operator session as root
  like item 9, through the pure `strih_lx_graph_quantum_ok`:
  - PASS when `clock.force-quantum` is 1024 (the running session's hand force), or when it is 0 and
    `clock.min-quantum` is 1024 (the drop-in after a restart);
  - NOTE otherwise. The drop-in applies only at the next PipeWire start, and the hand force does not
    survive one;
  - an unreadable session is never a pass.
- The two files are box-independent constants, so the issue-1361 golden (fact-dependent renders
  only) does not include them.

## CI — the strih FULL-build variant, with obs-browser + CEF (issue 1317)

`linux-genlock.yml` has a `linux-genlock-build-strih` job (artifact
`obs-genlock-linux-x86_64-strih`) copying the imag-parity full build byte-for-byte. The full build
already ships obs-websocket / obs-ffmpeg+NVENC / x264 / outputs / filters / v4l2 / DistroAV (the
ubuntu-ci preset defaults). The strih role additionally needs **obs-browser** (the 4 browser
sources: VDO.ninja interkom, Ableset, camera crew, 1pixel), which needs **CEF**.

**CEF is now WIRED** (issue 1317). The vendored ubuntu-ci preset does NOT auto-fetch CEF on Linux
(no `cmake/linux/buildspec.cmake` — only macos/windows call `_check_dependencies`), so the strih job
fetches it the same way upstream OBS's own Linux CI does:

- **The pin.** `STRIH_ENABLE_BROWSER: 'ON'` plus a CEF pin block in the job `env`: `CEF_VERSION`,
  `CEF_ARCHIVE`, `CEF_SHA256`, `CEF_BASE_URL`. These MUST match
  `vendor/obs-studio/CMakePresets.json` → `configurePresets[dependencies].vendor."obsproject.com/obs-studio".dependencies.cef`
  (the `ubuntu-x86_64` hash). For OBS 32.2.0 that is version `6533`, archive
  `cef_binary_6533_linux_x86_64_v6.tar.xz`, sha256 `7963335519a19ccdc5233f7334c5ab023026e2f3e9a0cc417007c09d86608146`,
  base `https://cdn-fastly.obsproject.com/downloads`. The `revision` (6) is the `_v6` archive
  suffix. `tests/python/test_linux_genlock_strih_cef_1317.py::test_workflow_cef_hash_matches_vendored_pin`
  guards against the workflow pin drifting from the vendored one.
- **The fetch step** (`if: env.STRIH_ENABLE_BROWSER == 'ON'`): download → `sha256sum -c` against the
  pin → `tar -xf` → locate the extracted `cef_binary_*` top dir by NAME (`find … -name 'cef_binary_*'`,
  never guessing the `_v<rev>` suffix) → export its ABSOLUTE path as `CEF_ROOT_DIR` to `$GITHUB_ENV`.
  The OBS configure passes `-DCEF_ROOT_DIR=${{ env.CEF_ROOT_DIR }}`.
- **Cache.** `actions/cache` keyed `cef-${CEF_VERSION}-${CEF_SHA256}`, so the ~325 MB download is
  paid once and a version bump busts it automatically.
- **Marker.** `STRIH_BUILD_FLAGS.txt` is env-conditional: `BROWSER-ON: obs-browser + CEF <version>`
  when ON, the original `BROWSER-OFF` text when OFF.
- **Verify.** `verify-strih.sh` reads the installed `/opt/obs-genlock/STRIH_BUILD_FLAGS.txt`; when it
  says `BROWSER-ON` it fails loud unless `obs-browser.so` AND the CEF runtime `libcef.so` are present
  under the bundle root (pure predicates `strih_lx_browser_bundle_required` /
  `strih_lx_browser_bundle_ok` in `scripts/lib/strih-provision.sh`).

**To flip browser OFF again:** set `STRIH_ENABLE_BROWSER: 'OFF'` in the job `env` — the ONLY change
needed (the CEF fetch step, the `CEF_ROOT_DIR` arg, the marker, and the verify item all follow it).

## chrome-sandbox setuid-root — the CEF sandbox helper (issue 1317 F6, DONE)

CEF ships a **SUID sandbox helper** `chrome-sandbox` alongside `obs-browser.so`/`libcef.so` (in the
strih bundle: `lib/x86_64-linux-gnu/obs-plugins/chrome-sandbox`). In the CI artifact it is mode `700`
owned by the runner uid; Chromium's SUID-sandbox contract requires it **owned root:root, mode 4755
(setuid root)** or the sandbox helper aborts at browser-source launch (`Running without the SUID
sandbox!` → the render process dies). `verify-strih.sh` item 13 only checks the *presence* of
`obs-browser.so`/`libcef.so`, not the sandbox's launchability — F6 closes that gap.

- **The rejected shortcut.** Starting OBS with the sandbox disabled at launch (`--no-sandbox`) would
  make the sources start with no chmod, but it disables the Chromium sandbox for EVERY browser source
  for the whole session — a session-wide security downgrade of all 4 web-rendering sources. The
  setuid helper is Chromium's sanctioned shape and is applied once at provisioning.
- **Pure helpers** (`scripts/lib/strih-provision.sh`): `strih_lx_chrome_sandbox_fix_cmd <bundle-root>`
  emits the idempotent `chown root:root` + `chmod 4755` statements (locates the helper by NAME under
  the install root, every statement `;`-terminated per the `v4l2-neutral.sh` `_cmd`-helper gotcha,
  runs as an `if` so a missing binary is a no-op / set-e safe). `strih_lx_chrome_sandbox_verdict
  <owner> <mode> <present>` → `ok` / `missing` / `wrong-owner` / `wrong-mode`.
- **`setup-strih.sh` step 4** (right after the bundle install, as root): when the installed
  `STRIH_BUILD_FLAGS.txt` says `BROWSER-ON`, it FAILS LOUD if `chrome-sandbox` is absent, applies the
  fix, then re-reads owner+mode through the verdict — so a chown/chmod that failed to record
  `root:root` mode `4755` in the inode (e.g. a `cp -a` that preserved the runner uid and a chown that
  did not run, or a fix that errored) is caught by name. (It does NOT detect a `nosuid` mount — that
  is an execve-time property, invisible to `stat`; the S_ISUID bit is still stored and read back.)
  A `BROWSER-OFF`/absent marker is a loud SKIP.
- **`verify-strih.sh` item 14** (read-only, on the live box): `stat -c '%U:%G'` / `-c '%a'` the same
  `find`-path and PASS only on the `ok` verdict; `BROWSER-OFF`/absent NOTE-skips. On a live box the
  PASS line reads `chrome-sandbox setuid-root (root:root 4755) -- CEF sandbox launchable`; a regressed
  helper prints e.g. `chrome-sandbox not setuid-root (wrong-owner: owner=newlevel:newlevel mode=700)`.

## CPU performance governor + Bitfocus Companion Satellite (issue 1317, this lane, DONE)

Two provisioning steps the owner caught missing LIVE on the notebook (20.9.2026 — no performance
mode, dead Stream Deck) so the ONE `setup-strih.sh` procedure brings a fresh strih-snv to full
parity in a single run (owner: „mas predsa mat jeden postup dany pre setupovanie"). Prístup 1 of
the issue-1317 design — two additive idempotent steps mirroring the existing fleet mechanism, not a
new framework.

- **CPU performance governor (setup-strih.sh step 15).** `strih_performance_mode_apply` (pure emitter
  the step `eval`s): PREFER `powerprofilesctl set performance` when power-profiles-daemon is present
  (GNOME desktop 26.04 ships it), ELSE write the `performance` governor to every
  `/sys/devices/system/cpu/cpu*/cpufreq/scaling_governor` — the setup-device.sh STEP-13 fallback —
  then re-mask the sleep/suspend targets (step 11 already masks them; the re-mask is idempotent and
  keeps the (perf) item self-contained). `strih_cpu_performance_unit_text` (the fleet
  `cpu-performance.service` oneshot: `Type=oneshot`, `RemainAfterExit=yes`,
  `WantedBy=multi-user.target`) is written to `/etc/systemd/system/` + enabled as the reboot
  persistence backstop. WHY: the distro-default `powersave`/`schedutil` is wrong for the low-latency
  genlock OBS cutter (`.claude/rules/realtime-isolation.md` + the imag power-envelope precedent).
  **verify-strih.sh item 18 `(perf)`**: `strih_verify_governor_ok` (stdin = all cores' governors,
  fail-closed on empty/unreadable) AND the existing `strih_verify_sleep_masked` — FAILs loud.
- **Bitfocus Companion Satellite (setup-strih.sh step 16) — DESKTOP TARBALL MODEL (reworked after
  the integration-review bounce).** The notebook exposes its locally-attached Stream Deck to the
  VENUE's Companion CONTROLLER (`10.77.9.205`, the strih-autorecord-coupling box) as a headless
  **SATELLITE** — NOT full Companion (a second controller would fork the venue's button/page state).
  **The bounce cause:** the first draft pinned version `1.11.0` (does not exist) and a GitHub-release
  `.deb` — Bitfocus GitHub releases carry **no `.deb` assets**. Linux x64 is an **Electron desktop
  app shipped as a `.tar.gz` from the Bitfocus CDN**. The corrected flow: `strih_companion_satellite_install`
  (pure emitter) installs the deps (`libusb-1.0-0-dev libudev-dev libfontconfig1`), then — if
  `/opt/companion-satellite/companion-satellite` is absent — downloads the **PINNED** `.tar.gz`
  (`cf-pub.bitfocus.io`, build `722-8bc2f14`), **verifies its sha256 (fail-loud on mismatch)**,
  extracts, and runs the tarball's OWN `install.sh --system --force` (idempotent; installs to `/opt`
  + the app-menu entry + the `50-satellite-desktop.rules` uaccess udev rule). **No `.deb`, no
  `systemctl start`/`enable`** — the desktop build has no system unit. The setup step then:
  (a) writes the operator-login **autostart** at `~/.config/autostart/companion-satellite.desktop`
  via `strih_companion_satellite_autostart_text` (owner rule: a needed feature is always-ON, never a
  forgettable manual launch); (b) **pre-seeds the controller** into the operator's
  `~/.config/Companion Satellite/config.json` (electron-store, note the literal SPACE in the dir)
  via `strih_companion_satellite_appconfig_json` — keys **`remoteIp`/`remotePort`** (`remoteProtocol`
  `tcp`), confirmed from the Satellite v3.4.0 source (`satellite/src/config.ts`), NOT
  `host`/`companionAddress`; `ensureFieldsPopulated` only fills MISSING keys, so a pre-written
  `config.json` is respected before first launch; (c) records the intended controller in
  `/etc/companion-satellite/host.conf` (human-readable paper trail). The version/tarball/sha/host/port
  are single-source pins overridable by `COMPANION_SATELLITE_VERSION` /
  `COMPANION_SATELLITE_TARBALL_URL` / `COMPANION_SATELLITE_SHA256` / `COMPANION_SATELLITE_HOST` /
  `COMPANION_SATELLITE_PORT` (default `3.4.0` / the cf-pub tarball / the pinned sha256 / `10.77.9.205`
  / `16622`). **verify-strih.sh item 19 `(companion)`**: `strih_companion_verdict` grades `/opt`
  binary + `50-satellite-desktop.rules` present + operator autostart present + the seeded
  `config.json` `remoteIp` == the controller — FAILs loud, fail-closed
  (`not-installed`→`no-udev-rule`→`no-autostart`→`wrong-host`→`ok`).
  - **SUPERVISOR CONFIRM on the live box (why the LIVE RUN is a followup, not a gap):** this lane is
    code-only (no ssh/deploy). The pins are verified against the live Bitfocus distribution (the
    tarball URL + sha256 were downloaded and hashed during the rework — 263 565 407 bytes,
    sha256 `32b8b443…a2a953`), but the actual `setup-strih.sh` provisioning RUN + `verify-strih.sh`
    green + the operator's Stream Deck lighting up must be done once the notebook is in hand. A wrong
    pin fails LOUD at the live run (sha mismatch / 404), never silently; the CDN build hash can rotate,
    so `COMPANION_SATELLITE_TARBALL_URL` + `COMPANION_SATELLITE_SHA256` let the supervisor repin (in
    lock-step) with no code change.

Tests: pure fns + wiring anchors in `tests/strih_provision_pure_functions.rs`; the `TOTAL_STEPS=17`
bump is reflected in `tests/intercom_hub_provisioning.rs` and `setup_strih_keeps_17_steps_and_no_janus_install_1487`.

## GOTCHA — an emit-and-eval `_cmd`/`_install` helper that `exit 1`s needs `( eval … ) || fail`, never a bare `eval … || fail` (issue 1317 review)

When a `strih-provision.sh` emitter's failure path is `exit 1` (as `strih_companion_satellite_install`
does on a curl/apt failure — short-circuiting the rest of the emitted block), the caller MUST run it
in a SUBSHELL: `( eval "$(strih_companion_satellite_install)" ) || fail "…"`. A bare
`eval "$(…)" || fail` runs the emitted `exit 1` in setup-strih.sh's OWN shell, terminating the whole
script with the emitter's terse stderr line BEFORE `|| fail` can print its actionable message — the
`|| fail` is dead code. This is the SAME pattern step 4b already uses for `ndi_runtime_install_cmds`
(`( eval "$(…)" ) || fail`). An emitter whose failure path is instead a NO-OP `if … fi` with no
`exit` (like `strih_lx_chrome_sandbox_fix_cmd`) does NOT need the subshell. Rule: if the emitted
block can `exit`, wrap the `eval` in `( … )` so the exit is contained and the caller's `|| fail`
fires.

## Post-cut-over: the seeder targets the OPERATOR collection (strih role, this lane, 20.9.2026)

The notebook now runs the OWNER's **migrated production ("operator") collection** — the box became
THE strih. Its OBS inputs are the canonical strih names the WHOLE E2E/rig toolchain addresses
(`obs_burn_filter` / `obs_phase2` / recv-timing taps / genlock-audit / latency-pins baseline all key
on `NDI camN`): **`NDI cam1..7`, `NDI 2ME PVW`, `NDI 2ME PGM (mv)`, `cg`, `CG-obs`** — NOT the
parallel-phase derived `NDI CAMn (usb)` the old bare-string manifest produced. So the seeder gained a
**strih ROLE**:

- **The manifest carries EXPLICIT-name OBJECT entries** `{sender, input, scene}` (a DATA name-map)
  alongside the legacy bare-string shape (`_entry_fields` normalizes both). `sender` = the NDI source
  received; `input` = the OBS input the tooling addresses; `scene` = the operator's scene.
  `strih_lx_seed_manifest_json` (`scripts/lib/strih-provision.sh`) is the single source of that DATA
  map; `setup-strih.sh` step 6 writes it. **Why `NDI camN` is canonical on the production strih:**
  renaming the operator's collection to fit the seeder would break every tool that already addresses
  `NDI camN` (Prístup 2, rejected) — the seeder conforms to the operator, not the other way round.
- **`"mode": "update-only"`** makes `--bootstrap` heal the certified genlock CLASS onto inputs that
  ALREADY exist and **NEVER `CreateScene`/`CreateInput`** — a missing declared input is REPORTED, not
  created (`bootstrap(..., update_only=True)`; it also NEVER re-enforces `ndi_source_name`, since the
  operator's source binding is authoritative). `--verify-parity` skips the `ndi_source_name` check in
  this mode (`input_parity_problems(..., check_source=False)`). The legacy `create` mode (absent
  `mode`, the parallel/imag shape) is unchanged.
- **Class by SUBSTRING.** The operator's `NDI 2ME PVW` / `NDI 2ME PGM (mv)` inputs do not END in
  `(2ME PGM)`/`(2ME PVW)`, so `input_class_for` now matches the `2ME PGM`/`2ME PVW` marker as a
  SUBSTRING, and `seed_inputs` classifies feedback when EITHER the sender OR the input name carries
  it — so a supervisor-confirmable sender guess never mis-classifies (the input name already decides).
- **DATA the supervisor re-confirms live.** The 2ME-feedback source (`STRIH-SNV (2ME PGM/PVW)` during
  the parallel run; `STRIH-SNV` self-loop once issue 1347 lands) and the CG-pair senders are a
  best-known DATA guess (the notebook's live collection JSON is not reachable from a worktree). Because
  update-only never renames a source, a wrong sender is harmless (drives only CLASS detection, which
  the input name provides) and is a MANIFEST edit, never a code change. The supervisor re-reads the
  live collection's input settings on the notebook and repins the senders if needed.

### The four (five) live gotchas caught bringing the notebook up as strih

1. **Duplicate receivers from the parallel-phase seed.** The old bare-string manifest derived
   `NDI CAMn (usb)` and `--bootstrap` `CreateInput`'d them alongside the operator's `NDI camN` — TWO
   DistroAV receivers per camera (both at 60 fps), duplicate CG receivers, and `NDI STRIH-SNV (2ME …)`
   inputs pulling the OLD strih's feeds (25 scenes / 30 inputs on first launch). The update-only mode
   fixes it structurally: the launch seed never creates an input again.
2. **No `curl` on a fresh box.** A fresh strih-snv has NO `curl`, and the Companion Satellite install
   emitter downloads with `curl -fsSL` → step 16 FAILed on the first run. `curl` is now in the step-16
   dep line (`deps='curl libusb-1.0-0-dev …'`), the setup-device.sh precedent.
3. **intel_pstate governor naming under ppd.** On intel_pstate ACTIVE (this Lenovo Raptor Lake)
   `powerprofilesctl set performance` sets `energy_performance_preference=performance` but leaves
   `scaling_governor=powersave` — so an `if ppd; then …; else <governor>; fi` shape NEVER wrote the
   governor and `verify (perf)` (governor==performance on all cores) FAILed while the step logged the
   self-contradicting "set to performance (now: powersave)". `strih_performance_mode_apply` now runs
   ppd AND the governor write UNCONDITIONALLY (they are complementary — ppd owns EPP, the loop owns the
   governor), and step 15 logs the EFFECTIVE triple `governor=… / EPP=… / ppd=…`
   (`strih_perf_effective_line`). The boot oneshot `cpu-performance.service` already writes the
   governor, so boot state ≠ first-run state — always check `scaling_governor` on intel_pstate, ppd is
   not enough.
4. **Satellite REST apply (:9999).** The electron-store `config.json` file seed (`remoteIp`/
   `remotePort`/`remoteProtocol:tcp`) alone left a RUNNING Satellite's EFFECTIVE controller host at
   `127.0.0.1` until a `POST /api/config {"host","port","protocol":"tcp"}` on its local REST
   (`:9999`) — after which `GET /api/status` = `connected:true`. Step 16 now runs
   `strih_companion_satellite_rest_apply_cmd` after seeding the file (best-effort: a no-op when the
   Satellite is not running), and `verify (companion)` grades the LIVE `connected` state via
   `strih_companion_status_verdict` when the REST answers (file-only when it does not). The POST uses
   the REST keys `host`/`port`/`protocol`, NOT the electron-store `remoteIp`/`remotePort`.

### GOTCHA — OBS resolves its helper processes relative to its OWN binary; a prefix install must copy the WHOLE bin/ dir

OBS spawns `obs-ffmpeg-mux` (the recording muxer) and `obs-nvenc-test` (the NVENC probe) from the
directory of its OWN executable (`os_get_executable_path`), NOT from `$PATH`. The prefix install
(`strih_install_bundle_prefix`) originally copied only `${bundle}/bin/obs` into `/usr/bin`, so those
helpers were absent beside `/usr/bin/obs`: the notebook OBS logged `[NVENC] Failed to launch the
NVENC test process` → `NVENC not supported` (while `/opt/obs-genlock/bin/obs-nvenc-test` run by hand
reported NVENC 13.0 / CUDA 13.20 / Blackwell OK), and RECORDING would fail outright (obs-ffmpeg-mux
is the muxer). The fix: `strih_install_bundle_prefix` now installs EVERY file in `${bundle}/bin/*`
(enumerated by the pure `strih_bundle_bin_files`, so a future helper rides along), root-owned 0755,
next to obs. `verify-strih.sh` item 20 FAILs loud (recording-critical) unless
`/usr/bin/obs-ffmpeg-mux` AND `/usr/bin/obs-nvenc-test` exist+executable beside `/usr/bin/obs`, and —
when OBS is running — grades the newest OBS log's NVENC state (`strih_nvenc_log_verdict`:
`[obs-nvenc] NVENC version:` = healthy, `NVENC not supported` = the missing-helper signature). The
bundle dir on the box is user-private (`drwx------ newlevel`); the install runs as root, so `find`
traverses it fine. General rule: a `/usr`-prefix install of a self-contained app bundle copies the
whole `bin/`, never a single hardcoded main binary — the app's sibling helpers must travel with it.

### GOTCHA — a pure helper that iterates the manifest `inputs` MUST normalize via `_entry_fields` (object entries are dicts, unhashable)

Once `inputs` entries can be OBJECTS `{sender,input,scene}` (the operator collection) as well as bare
strings, EVERY helper that walks `inputs` must go through `_entry_fields` — a raw `for src in inputs:
if src in seen` / `input_class_for(src)` raises `TypeError: unhashable type: 'dict'` on an object
entry. This bit `input_classes_summary` (fixed): it is called by `verify_parity` BEFORE the verdict
line, so the crash made `--verify-parity` **always** fail on the operator collection — the genlock-
class drift check was silently dead on the production strih (report-only, so it degraded to a NOTE
instead of aborting, which is exactly why the 3040-green suite missed it — no object-entry test hit
that helper). `seed_inputs`/`scene_order`/`input_classes_summary` all now share `_entry_fields`; any
NEW `inputs`-walking helper must too, and must carry an object-entry test.

### GOTCHA — a report-only bash verdict that greps a LARGE input must use a here-string, never `printf | grep -q`

`strih_nvenc_log_verdict` graded a real (100s-of-KB) OBS log with `printf '%s' "$text" | grep -q …`
inside an `if`. On an EARLY match grep closes the pipe, printf takes SIGPIPE, and under the caller's
`pipefail` the whole pipeline goes non-zero → the `if` reads false → a HEALTHY large log misgraded
`nvenc-unknown` (and a real `NVENC not supported` buried in a big log could flip to unknown too,
hiding a fault). This is the SAME SIGPIPE-under-pipefail class `drift-guard-log-parsers.md` documents
for `printf | consumer`. Fix: `grep -q PATTERN <<<"$text"` (a here-string reads the whole stdin with
no upstream pipe to break). The lib's small-input test passed while the large-input path was broken —
any log-grading verdict needs a >64 KB fixture in its test, not just a one-line sample.
## NIC xhci IRQ placement — the NET_RX softirq off the OBS cores (issue 1317 item H, DONE)

(Since issue 1411 the strih-snv rig NIC is PCIe, so this unit is not installed there; it serves a USB
rig NIC only, the G7 gate.) The returned strih-snv notebook's NIC was a **USB 2.5GbE adapter** (RTL8156B), so its interrupt is an
**xhci host-controller** IRQ, not a native PCIe NIC IRQ. With `irqbalance` NOT installed the kernel
parks that IRQ on ONE core; on the live box (issue 1354, 22.9.2026) IRQ 125 (`xhci_hcd`, PCI
function `0000:00:14.0`, iface `enx6c1ff766154b` carrying 10.77.9.202) was serviced only by CPU 6,
where **~1.1 Gb/s of NDI NET_RX softirq** (28 % of the core) collided with OBS's
`ndir:video`/`libobs` threads (unpinned across all 16 cpus, so they land on cpu6 routinely).

**The gotcha — a NIC IRQ sharing an OBS core is receive-side jitter that folds straight into the
genlock ladder.** Moving IRQ 125 to CPU 15 (the last `cpu_atom` E-core) — `echo 8000 >
/proc/irq/125/smp_affinity_list` — cut `genlock #797 slow output_video` from **~35/min to 5–10/min**
and the idle cam6/cam7 HOLD rate from 1–2/min to ~0.15/min. The softirq that decodes incoming NDI
frames must live on a core OBS never renders on; the reverse (pinning OBS away from the NIC core)
was measured INERT (`taskset 0-11` on OBS changed nothing while the IRQ move did), because the
kernel scheduler still floats OBS threads onto whichever core the softirq is starving.

**A live `smp_affinity` write does NOT survive a reboot / re-flash** — so it is baked into
provisioning, fact-resolved (never a hard-coded IRQ number, which would break after a kernel/
firmware change or a different USB port):

- **`scripts/lib/strih-provision.sh`** pure resolvers, all testable over `/proc`-shaped
  fixtures (`SYS_ROOT` / `PROC_INTERRUPTS` / `CPU_ATOM_FILE` seams): `strih_nic_xhci_pci_function`
  (walk `readlink -f /sys/class/net/<iface>/device` up to the `usbN` root → the parent PCI
  function), `strih_nic_xhci_irqs` (the `/proc/interrupts` rows naming BOTH `xhci_hcd` AND that PCI
  function — the `IR-PCI-MSI-<pcifn>` chip column, which disambiguates a box with several xhci
  controllers), `strih_nic_irq_target_cpu` (the LAST cpu in `/sys/devices/cpu_atom/cpus`, an E-core;
  fallback = the highest online cpu on a non-hybrid box), `strih_nic_irq_affinity_verdict`
  (single-cpu AND ≥ first cpu_atom), `strih_irq_total_count` + `strih_counter_advanced` (the live
  advancing-counter half), `strih_cpulist_min`/`_max`.
- **`strih_nic_iface_by_driver SYSROOT DRIVER`** resolves the NIC iface by its kernel DRIVER — the
  USB NIC is `r8152` (RTL815x USB-ethernet), the onboard PCIe NIC is `r8169`, so `r8152` uniquely
  names it — and it works AT BOOT before any IP is assigned. Result is encoded in the output: one
  match → the iface (rc 0); none → `''` (rc 1, fall back to the address); more than one →
  `MULTI:<names>` (rc 2, fail loud — `STRIH_NIC_IFACE` disambiguates).
- **`strih_nic_irq_affinity_script_text`** emits the self-contained `/usr/local/bin/strih-nic-irq-affinity.sh`
  boot script: iface = `STRIH_NIC_IFACE` override → else the `r8152` DRIVER match (boot-safe, no IP
  needed) → else the 10.77.9.202 address match → xhci PCI function → IRQ(s) → last cpu_atom E-core →
  write `smp_affinity_list` + read back; **fail LOUD** on any unresolved step or read-back mismatch.
  Its resolution is parity-locked to the lib helpers by a test
  (`emitted_irq_script_resolution_matches_the_lib_helpers`) so the boot-write and the verify-read
  never drift.
- **`strih_nic_irq_affinity_unit_text`** ↔ the committed **`systemd/strih-nic-irq-affinity.service`**
  (byte-parity test): a **system oneshot**, `Type=oneshot` / `RemainAfterExit=yes` /
  `After=network-online.target` + `Wants=network-online.target` / `WantedBy=multi-user.target` — it
  runs after NetworkManager-wait-online, so the NIC is up when it fires. `setup-strih.sh` installs the script
  (0755) + unit as a **lettered sub-step `11b`** (TOTAL_STEPS stays 13 — the issue 1352/1353
  lettered-sub-step precedent) and `systemctl enable`s it ONLY (enable-only; the supervisor applies
  it live, the unit re-applies at every boot).
- **`verify-strih.sh` item 16** (read-only, on the box): resolves the same xhci IRQ the same way,
  asserts its `smp_affinity_list` is a SINGLE cpu ≥ the first `cpu_atom` cpu AND that its
  `/proc/interrupts` counter is **ADVANCING** over a live 2-s window — never a static file check
  (the "three ways a gate lies" discipline: a placement that reads right but on a dead IRQ is still
  a fault). FAIL loud, drain-safe.

**Boot ordering (main design decision 22.9.2026):** the oneshot orders `After=network-online.target`
+ `Wants=network-online.target` so it fires only after NetworkManager-wait-online (the box runs
NetworkManager), i.e. after the NIC is up. The iface is resolved DRIVER-first (`r8152`), which does
not depend on the IP at all — so placement no longer races the address assignment. The address match
remains only as a fall-back, and any unresolved step still fails LOUD (a diagnosable journal line,
never a silent wrong placement). `STRIH_NIC_IFACE` still overrides everything. UNVERIFIED until the
first live boot on strih-snv: re-confirm the oneshot resolved cleanly (the supervisor's live apply +
`verify-strih.sh` item 16).

## The replacement strih-snv notebook: AMD + a 10 GbE Thunderbolt NIC (issue 1411)

The notebook below was returned on 11.10.2026. A new one keeps the name `strih-snv` and the IP
10.77.9.202, so DNS, the fleet row and every consumer stay as they are. Hardware: AMD Ryzen 7 250
(Radeon 780M iGPU) + NVIDIA RTX 5050 Mobile; the rig NIC is a Ubiquiti 10 GbE Thunderbolt adapter =
Aquantia/Marvell on PCIe through Thunderbolt, in-tree `atlantic` (iface enp7s0); the onboard RTL8168
(`r8169`, enp2s0) is not the rig NIC.

- **Only the NIC facts changed:** `atlantic` / `none` / `none` / `10000`. Step 1b skips DKMS, step
  11b and verify item 16 skip (the G7 gate reads `STRIH_NIC_MIN_USB_MBPS=none`, i.e. "not USB"), and
  item 36 NOTEs the driver and USB rows and requires a 10000 link
  (`test_grade_passes_the_new_strih_lx_pcie_10g_nic` over a fake PCIe sysfs).
- **The vendored `realtek-r8152` path stays product code** for a USB box. Its tests run on a USB-box
  fixture (`_usb_box_body()` in `tests/python/test_strih_nic_driver_1391.py`: strih-snv.env with the
  RTL8157 facts), never on the real strih-snv facts.
- **AMD needs no fact and no code** (checked over a fake AMD sysfs, validation 6108359608):
  - no `cpu_atom`: the sampler unit has no `CPUAffinity=` line and the decode prefix is a plain `nice`;
  - no `intel-rapl-mmio` zone: `strih_lx_pl1_watts` prints its 55 W floor, the envelope oneshot logs
    "no zone" and exits 0, and with no `x86_pkg_temp` the guard holds. The baseline `power` row still
    passes on enabled units, so on this box it means "units installed", not "PL1 pinned";
  - the CPU isolation plan reads SMT pairs `N,N+8` and gives a valid list for 8C/16T.
- **Live checks before the conversion reboot (main's box work, not code):**
  - `boltctl list`: the Thunderbolt NIC must be authorized AND stored with policy `auto`. The kiosk
    has no GNOME session to accept an enrollment prompt, so an unstored device leaves the box with no
    enp7s0 after the reboot (setup step 11's NIC resolve and item 36 then fail loud);
  - which GPU drives the HDMI port (vk-direct needs NVIDIA) and `prime-select nvidia` on an AMD-iGPU
    + NVIDIA laptop.

## The rig NIC's out-of-tree driver via DKMS + verify item 36 (issue 1391)

Until 11.10.2026 (the returned notebook) the strih-snv rig NIC was a Ubiquiti UACC-Adapter-RJ45-USBC-5GE = **Realtek RTL8157**
(USB `0bda:8157`) into a MikroTik S+RJ10 (5GBASE-T, issue 1242). The in-tree `r8152` of the 7.0 kernels
has no `0bda:8157` id (checked with `modinfo r8152` on dev1 7.0.0-30: aliases stop at 8156, and it has
no version field), so the Realtek out-of-tree driver is required. It was first copied by hand as a plain
module to `/lib/modules/<kernel>/updates/r8152.ko`, which the next kernel would have booted without.

- **The source** is vendored at `vendor/realtek-r8152/`: the six Realtek files of v2.21.4 (2025/10/28),
  byte-identical to the release, no dev1 build artifact, plus camera-box's own `dkms.conf`
  (`realtek-r8152` / `2.21.4` / module `r8152` / `/updates/dkms` / `AUTOINSTALL=yes`, DKMS's default
  make command, so the Realtek Makefile's own rmmod+modprobe install target never runs) and a
  `SHA256SUMS` over all seven. The genlock deploy archives this directory with `scripts/ systemd/`
  (`scripts/lib/strih-snv-deploy.sh`), so setup-strih finds it on the box.
- **Box facts** (loader-validated): `STRIH_NIC_OOT_DRIVER` = `<package>-<version>` of a driver vendored
  under `vendor/`, or `none`; `STRIH_NIC_MIN_USB_MBPS` = the lowest USB device speed (Mb/s, `none` for a
  non-USB NIC); `STRIH_NIC_MIN_LINK_MBPS` = the lowest Ethernet link speed. The returned strih-snv
  notebook: `realtek-r8152-2.21.4` / `10000` / `5000`; the issue-1411 notebook: `none` / `none` /
  `10000`; strih-pp: `none` / `none` / `2500`. The lib refuses a fact version
  the tree does not vendor, and a `STRIH_NIC_DRIVER` that is not the vendored module.
- **setup-strih step `1b`** (`strih_nic_driver_apply` in `scripts/lib/strih-nic-driver.sh`) runs the
  PURE planner `strih_nic_driver_plan` over `dkms status`, `modinfo -k <kernel> -F version r8152` and the
  plain-copy versions: `NOOP` (installed in DKMS for the running kernel, modinfo reads 2.21.4, no plain
  copy left) / `UPGRADE` (a plain copy, or another DKMS version installed for the running kernel) /
  `INSTALL` / `SKIP` (`none`).
  A non-NOOP plan: verify `SHA256SUMS`, copy to `/usr/src/realtek-r8152-2.21.4`, `dkms add`, `dkms build`,
  move the plain copy aside to `/var/lib/camera-box/strih-nic-driver/<kernel>/`, `dkms install`,
  `depmod -a`. A failed move or install puts every moved copy back (+ depmod). It also installs for every
  OTHER installed kernel that has headers (`/lib/modules/<k>/build/Makefile`): DKMS `AUTOINSTALL` covers
  only kernels installed after the add (a kernel WITHOUT headers is skipped; installing its headers runs
  the DKMS headers hook). After the installs, another DKMS version of the package is removed PER KERNEL
  (`dkms remove -v <old> -k <k>`) and only where the vendored one is now installed: DKMS deletes a
  version's module files only on a kernel where that version is ACTIVE, so there the remove just
  unbuilds the old one. On a kernel the vendored one is not installed on (no headers), the old version
  is KEPT with a WARNING naming the kernel (a `--all` would delete the only driver that kernel has);
  that does not change the running kernel's plan. A failed install stops before any removal. As
  `dkms install` copies over the active old module before its own depmod, and DKMS uninstalls the new
  one when that depmod fails, a failed install re-installs the previously active version (still built)
  and reads the version back. Then the udev rule (taken only from a
  tree that verifies, installed when it differs, `udevadm control --reload-rules`, never a `trigger`),
  and a re-plan that must read NOOP. Missing `dkms` / headers are apt-installed first (via
  `obs_box_apt_update`); headers still missing after that stop the step before any DKMS call.
- **Why move the plain copy BEFORE `dkms install`:** DKMS 3.x `check_version_sanity` compares the new
  module with the FIRST same-named module `find` returns in the kernel's module tree (it reads one line,
  so its "multiple modules" skip never fires). A same-version hand copy found first makes `dkms install`
  refuse ("already installed at version ..." then "Installation aborted"). And `do_install` moves the
  module it replaces (`extra/`, `updates/`, the dest dir, else the single in-tree copy) into its own
  `original_module/` store, restored on a later `dkms remove`, so the hand copy could come back. A plain
  copy of any OTHER version refuses before anything is built (an unknown hand install is named, never
  guessed).
- **No live reload, ever.** `modprobe -r r8152` drops the rig NIC, the ssh session running setup and
  dantesync's PTP (dantesync#112). The step prints `reload pending: next boot` with the loaded version,
  like the NVIDIA DKMS path of baseline step 11. No initramfs regeneration: dev1's MODULES=most
  initramfs does carry the in-tree `r8152`, but that copy has no 8157 id and never binds the adapter;
  `cdc_ncm` may bind first in the initramfs, then the rootfs udev rule selects configuration 1 and the
  DKMS `r8152` binds.
- **The USB-C orientation finding (29.9.2026).** The laptop has ONE USB-C port, sold as 10 Gb/s.
  Plugged one way round the adapter trained at **Gen 1 (5000)**, and at the 5 GbE link it lost ~240
  packets/s (`rx_missed`, 0.23 %) and every strih camera underran ~3 frames/s. Flipped 180 degrees it
  trained at **10000** and lost none over 20 s at 123 k packets/s. A USB-A port is 5 Gb/s only.
- **verify-strih item 36** (`strih_nic_grade_report` / `strih_nic_grade_rows`, placed before item 35):
  the loaded version from `/sys/module/r8152/version`; `dkms status` installed for the running kernel;
  the rig NIC (resolved by `strih_lx_rig_nic`) USB DEVICE `speed` found through
  `/sys/class/net/<nic>/device/..` (never a hard-coded `2-3`) >= `STRIH_NIC_MIN_USB_MBPS`, whose FAIL
  names the fix ("flip it 180 degrees / use the USB-C port, USB-A is 5 Gb/s"); the Ethernet speed
  `/sys/class/net/<nic>/speed` at least `STRIH_NIC_MIN_LINK_MBPS`; and the NetworkManager connection carrying `STRIH_IP` pinned with
  `connection.interface-name` = the rig NIC. An unreadable speed (`-1` on a down link, empty, missing)
  FAILs, never passes. A connection carrying the IP that is unpinned, or pinned to another PRESENT
  interface, FAILs; one pinned to an absent interface (the replaced 2.5 GbE adapter) is dormant and
  ignored. `nmcli -g` is called once per property, so no value is split on a separator. A grader that
  prints no row is a FAIL.
- **NM stays operator-recorded.** Step 1 never mutates NetworkManager over the ssh link it runs on:
  the pinning is in its operator note, and item 36 grades the pinning. The ring note follows the
  driver (`strih_nic_ring_note`): `ethtool.ring-rx 4096` for the USB r8152 NIC (recorded only), and
  NEVER a ring override on `atlantic` (issue 1411). On atlantic NetworkManager re-applies the ring on
  every link-up, the driver resets the NIC on the ring change and the 10 GbE link drops a second later:
  a flap loop (live 11.10.2026, 2744 flaps, strih off .202). Item 36 FAILs `(nic-ring)` when the rig
  NIC's connection carries one (`strih_nic_nm_ring_verdict`). The tell in the logs: `atlantic: link
  change old 0 new 10000` then `old 10000 new 0` within a second, every ~14 s, and NM `Activation:
  starting connection` between them; `ethtool -s ... advertise` changes seem not to stick (each reset
  undoes them). Remove it: `nmcli connection modify <name> ethtool.ring-rx ""` + `nmcli con up`.
- **Tests** (`tests/python/test_strih_nic_driver_1391.py`, pytest): the vendored tree, the facts,
  the planner table over both `dkms status` shapes, the apply run through the path seams
  (`STRIH_NIC_DRV_KERNEL` / `_MODULES_ROOT` / `_SRC_ROOT` / `_UDEV_DIR` / `_BACKUP_DIR` / `_SYSROOT`) with a
  fake `dkms` state machine on PATH and a `modprobe`/`rmmod` that log FORBIDDEN, and item 36 over a fake
  sysfs tree + fake `nmcli`/`dkms`.
- **Live apply (supervisor, after merge):** run setup-strih on strih-snv (the plan reads UPGRADE), then
  `verify-strih.sh` (item 36 passes before the reboot: the loaded plain copy is 2.21.4). After the next
  boot, read `/sys/module/r8152/version` + `modinfo -n r8152` (must be under `updates/dkms`).

## A stable short rig-NIC name: the box fact `STRIH_NIC_RENAME` (issue 1502)

Owner 13.11.2026 (ROZHODNUTÉ 6849618093, lever 3 of the JPEG XS wire budget): "na stream-snv dam 2.5g
sietovku tak som zapojil tak nastav a internu odpojim". stream-snv's rig NIC moves from the onboard
RTL8168 (`r8169`, 1 GbE, `enp56s0`) to a USB 2.5 GbE adapter: Realtek RTL8156 (`0bda:8156`, in-tree
`r8152`, whose alias list ends at 8156; stream-pp runs the same chip), MAC `00:e0:4c:68:01:85`, USB 5000,
link 2500. Its predictable name `enx00e04c680185` is 15 characters, so its VLAN leg `<rig nic>.70`
(18) cannot exist (`strih_vban_leg_resolve` refuses it).

- **The fact** (the last key): `STRIH_NIC_RENAME` = `<mac>=<name>` | `none`. stream-snv
  `00:e0:4c:68:01:85=rig0`, every other box `none`. The loader (`_strih_box_nic_rename_ok`, sets spelled
  out under `LC_ALL=C`) takes a lower-case unicast MAC and a name of 1-10 lower-case letters / digits
  starting with a letter (so `<name>.<vlan id up to 4094>` fits 15), never `eth` / `en` / `wl` / `ww` /
  `ib` / `sl` / `lo` (the kernel's and the predictable-name namespaces: a rename race). stream-snv's NIC
  facts follow the adapter: `r8152` / `none` / `5000` / `2500`. Every consumer keeps working through
  `strih_lx_rig_nic`, which resolves a declared rename FIRST (after `STRIH_NIC_IFACE`) and fails closed
  while that interface does not exist (never the adapter under its old name), so the leg becomes `rig0.70`, dsync's
  `--interface rig0`, the dante-input TOML `rig0.70`, and step 11b's xhci IRQ unit now applies (USB).
- **setup-strih step 1c** (`strih_nic_rename_apply`, `scripts/lib/strih-nic-rename.sh`, sourced by
  strih-nic-driver.sh): writes `/etc/systemd/network/10-camera-box-rig-nic.link`
  (`[Match] MACAddress=` + `Driver=<STRIH_NIC_DRIVER>`, `[Link] Name=`) when it differs, through a temp
  + rename, 0644, first line = the issue-1502 marker, then `udevadm control --reload`. `Driver=` is
  load-bearing: a VLAN (or bridge / bond) inherits its parent's MAC, so a MAC-only match would try to name
  `rig0.70` `rig0` when NetworkManager creates it; a VLAN's driver is 802.1Q. With `none` it removes OUR
  file only; a file without the marker is never replaced (refused with the fact set, left alone with
  `none`). **It never renames a live interface**: udev applies a .link when the device is ADDED, and the
  step's NOTE prints the exact command (a USB device's unbind + bind, else
  `udevadm trigger --action=add`).
- **verify-strih item 36** (`strih_nic_rename_grade_rows`, called from `strih_nic_grade_rows`):
  `(nic-rename)` OK only when the .link equals its render, the interface `<name>` carries the MAC, and the
  rig NIC resolves to `<name>`; FAIL naming the rebind when the MAC still has its old name, when no / two
  interfaces carry it, and while the issue-1495 retired-NIC drop-in
  (`/etc/NetworkManager/conf.d/90-vban-dante70-retired.conf`) still lists the MAC or the name (it is the
  SAME adapter issue 1495 retired as the old VBAN leg NIC, so NetworkManager would never activate it).
  `none` = one NOTE, our leftover file = FAIL. The other item-36 rows grade the new NIC with the new
  facts (USB 5000, link 2500, NM pinning, single-homed).
- **Tests:** `tests/python/test_strih_nic_rename_1502.py` (the validator table, apply / grade over a
  fake sysfs with the seams `STRIH_NIC_RENAME_LINK` / `_SYSROOT` / `_NM_RETIRED`, the whole item 36 on
  stream-snv's facts, the switch program against fake `nmcli` / `ping` / `arping`).
- **The adapter's history (a risk, not a blocker):** it dropped off the USB bus on 8.11.2026 as the VBAN
  leg (~58 min without program audio, issue 1495). As the rig NIC it now carries NDI, PTP and ssh too:
  read `journalctl -k | grep -i 'usb.*disconnect\|r8152'` after the first production on it.

### The live switch on stream-snv (supervisor runbook)

NetworkManager is never touched by setup (the step-1 rule), and the leg lib REFUSES an identity change of
an existing VLAN profile (`vlan.parent`), so the switch of the two profiles is this one-time supervisor
step. The ssh session rides `enp56s0`, so the profile move runs DETACHED with an automatic rollback.
Keep the onboard cable plugged in until step 6 (the rollback needs it); off-production; no rig lease held.

1. **Stage the code and run step 1c ALONE** (a staged `scripts/ systemd/` tree; never a full setup-strih
   or a genlock deploy on stream-snv between the merge and step 5: until `rig0` exists `strih_lx_rig_nic`
   resolves nothing by design, so step 2 / 13 fail closed instead of binding dsync or the leg to a link
   that is down): `sudo bash -c 'set -- --box stream-snv; . scripts/setup-strih.sh; strih_nic_rename_apply
   "$(strih_lx_nic_rename)" "$(strih_lx_nic_driver)"'` (the source-guard stops after the libs load). It
   writes the .link and prints `NOTE: 00:e0:4c:68:01:85 is still enx00e04c680185 ... echo <usb dev> >
   /sys/bus/usb/drivers/usb/unbind && ...`. Read `nmcli -g connection.interface-name connection show
   stream-lan` = `enp56s0` and `nmcli -g vlan.parent connection show vban-dante70` = `enp56s0`.
2. **Rename the adapter** (no profile is on it; the retired drop-in keeps it unmanaged and down): run the
   printed unbind + bind (or ask the owner to re-plug it), then read `ip -br link show rig0` and
   `cat /sys/class/net/rig0/address` = `00:e0:4c:68:01:85`.
3. **Generate the switch program:** `bash scripts/lib/strih-nic-rename.sh --switch-program enp56s0 rig0
   stream-lan vban-dante70 70 10.77.8.1 10.77.7.232 <stream-snv> 10.77.7.204 60 | sudo tee /root/rig-nic-switch.sh >/dev/null`.
   Since issue 1553 the Dante leg is DHCP: LEG_ADDR is only named in the log; the program announces the address
   `<new>.<vid>` holds after the switch (a new MAC may get another lease), or nothing there when it holds none.
   It refuses (nothing changed) unless `rig0` exists, arping is iputils' and the retired drop-in has one
   `match-device=` line; it takes the adapter out of that drop-in (a backup beside it), points `stream-lan`
   at `rig0` and `vban-dante70` at `rig0` / `rig0.70`, brings both up, then waits up to 60 s for
   `10.77.8.1` to answer a ping on rig0 AND `10.77.7.232` (mbc) an ARP on rig0.70 (ARP: the leg's nft
   filter drops inbound echo replies; ARP is not IP, and it proves VLAN 70 is tagged on the new port).
   On success it disconnects enp56s0 and takes its link down (left up on the same L2 it would answer ARP
   for 10.77.9.204, and NetworkManager could DHCP it onto the rig subnet), then announces 10.77.9.204 on
   rig0 and 10.77.7.204 on rig0.70 (unsolicited ARP). Without both answers it puts rig0 back unmanaged +
   down, restores the drop-in and brings both profiles up on enp56s0. The outcome:
   `/run/rig-nic-switch.result` (`ok ...` / `rolled-back ...` / `rollback-FAILED ...` = console needed /
   `refused ...`) and the unit's journal.
4. **Stop OBS** (`systemctl --user stop strih-obs.service` as the operator: its Dante device `stream-obs`
   does not survive its address moving, the issue-1495 reapply finding), then **run it detached:**
   `sudo systemd-run --unit=rig-nic-switch --collect /bin/bash /root/rig-nic-switch.sh`.
   The ssh session drops when `stream-lan` leaves enp56s0. Reconnect to 10.77.9.204 after ~30-70 s and read
   `cat /run/rig-nic-switch.result` + `journalctl -u rig-nic-switch`. A rollback = the box is back on
   enp56s0; read the journal's reason before any retry.
5. **Re-run setup-strih** (OBS still stopped): step 2 rewrites dsync's unit to `--interface rig0` (one dsync
   restart of a client), step 11b installs the xhci IRQ unit for the USB NIC, step 13 re-renders the leg
   filter / sysctls / dante-input TOML for `rig0.70` and restarts nothing it does not own. Then start OBS.
6. **Verify:** `sudo ./scripts/verify-strih.sh --box stream-snv`: item 36 (`(nic-rename)` x2, `(nic-usb)`
   5000, `(nic-link)` 2500, `(nic-nm)` stream-lan pinned to rig0, `(nic-homed)` only rig0 on the rig
   subnet), item 6d (dsync joined on rig0), item 9 (`(vban-leg)` on rig0.70, `(program-dante)` advancing).
   Then the owner unplugs the onboard cable; `enp56s0` stays an unused interface (no profile on it).
7. **Measure the lever:** the strih JPEG XS program output's `rx_link_mbps` (the receiver report) reads
   2500 and its `pace_mbps` rises; `dropped_busy` / `not_taken` stay flat over the next E2E window.

Rollback after a successful switch: the same program with the two NICs swapped
(`--switch-program rig0 enp56s0 ...`, the onboard cable back in), then `STRIH_NIC_RENAME=none` + the old
four NIC facts and a setup-strih run (the .link is removed; the adapter keeps `rig0` until it is re-added).

.link notes: `MACAddress=` (not `PermanentMACAddress=`: some USB NICs report an all-zero permanent
address, and nothing clones this one's MAC). Ubuntu's initramfs copies `/etc/systemd/network/*.link`
only at its next `update-initramfs`; until then an r8152 loaded in the initramfs keeps its predictable
name there and is renamed at the root-fs coldplug, which works because its link is still down then.

## A verify item for a supervised service grades the RUNNING process, not only the files (issue 1399)

Files on disk byte-identical to the checkout + `is-active` = active still passes while the OLD process
runs: the unit was overwritten under a running service, or a deploy changed its program without a
restart. The issue-1399 review caught exactly that (the hand-made panel stopgap kept running after its
unit and program were replaced). The pattern, in `scripts/lib/strih-session-apps.sh`:
- **install writes a file only when its bytes or mode differ** (`strih_session_apps_put`), so its mtime
  means "the content changed", then `daemon-reload` (when a unit file changed) and `try-restart` of the
  changed units: a running one moves onto the new files, a stopped one is never started (enable-only);
- **verify reads the main process**: `systemctl show -p MainPID` -> `/proc/<pid>/cmdline` must run the
  installed program, and `show -p ExecMainStartTimestamp --value --timestamp=unix` (`@<secs>`) must be at
  or after the newest mtime of program + unit (`strih_session_app_process_state`). Wrap the /proc read
  as `{ tr ... < f; } 2>/dev/null`: a bare `< f 2>/dev/null` prints the open error first.
- Do NOT grade `NeedDaemonReload` (manager-wide, see the dantesync section above).
Reuse it for the next supervised service an item grades.

## Follow-ups (not done in the preparation lane)

- ~~obs-browser / CEF in the strih CI variant~~ — **DONE (issue 1317, CEF now wired)**, see the CI
  section above.
- ~~A bespoke `strih_scenes.py` WS seeder (sibling of `imag_scenes.py`) that seeds the 10 inputs
  (genlock_fifo + floor 3) + per-input scenes + Studio Mode~~ — **DONE (issue 1317, INPUTS/scenes/
  Studio only)**, see the "OBS input/scene/Studio-Mode seeder" section above. The **5 STRIH-SNV NDI
  OUTPUTS** (`STRIH-SNV (2ME PGM/PVW)` + the `interkom/MULTIVIEW/Grading` republishes) are a SEPARATE
  ticket — they need a study of the Windows-strih DistroAV output+republish config (imag has one
  output, no reference); the seeder never touches outputs.
- ~~**`deploy-genlock-fleet.sh` strih-snv EXECUTE deploy**~~ — **DONE (issue 1317 part 6)**:
  `scripts/lib/strih-snv-deploy.sh`, contract in `.claude/rules/genlock-fleet-deploy.md` ("strih-snv
  EXECUTE arm"). It drives setup-strih.sh unchanged, so the `strih_install_bundle_prefix` vs imag
  on-box install duplication below is still open (its lib belongs to the provisioning lane; returned
  to the supervisor as a follow-up candidate in the part-6 LANE-RETURN, not filed by the lane).
- ~~**`strih-obs-start.sh` / `strih-obs-stop.sh`** launcher pair (sibling of `imag-obs-start.sh`) that
  `strih-obs.service` ExecStart references~~ — **DONE (issue 1317)**, see the "OBS supervision
  launcher pair" section above.
- **The 2ME self-feedback INPUT names.** issue 1317's spec lists the multiview-feedback inputs as
  `STRIH-SNV (2ME PGM/PVW)` (what the Windows box publishes). For a fully independent strih-snv the
  box's OWN multiview feedback should read `STRIH-SNV (2ME PGM/PVW)` (self-loop); while parallel and
  tuning, either is fine and trivially re-seedable. Re-confirm the intended feedback source when the
  box goes live.

## What is NOT in scope

Recording retention, the NIC self-heal watcher, WoL, and the 4K multiview projector budget are all
listed in the issue-1317 inventory as NEEDS-WORK but are not part of the initial provisioning
scaffolding — they follow once the hardware is in hand. (Companion Satellite INSTALL — desktop
tarball + sha256 + `install.sh --system --force` + operator autostart + controller-host seed — is now
DONE — see the "CPU performance governor + Bitfocus Companion Satellite" section above; only the live
`setup-strih.sh` RUN + `verify-strih.sh` green remains, a supervisor step.)

### Anchor-test literal vs an expanded path (18.9.2026, CI 35390761239)

`tests/strih_provision_pure_functions.rs` pins the step-4 fail-closed message by the LITERAL
`RUNTIME_PACKAGES.txt missing`; a message that expands `${SRC_RUNTIME_PKGS} missing` reads identically
at runtime but never matches the source-text anchor. Keep the file name literal in the message and put
the expanded path in parentheses after it — the same rule for every future fail-closed marker a
static-anchor test pins.

## GOTCHA — the genlock OBS on strih-snv (Ubuntu 26.04) needs `qt6-svg-plugins` + a setuid `chrome-sandbox`, or the operator UI is half-broken (M4, 21.9.2026)

Two hand-patches applied live to the strih-snv notebook OBS during the M4 cut-over that must be
BAKED INTO `setup-strih.sh` (currently NOT provisioned — both were discovered only because the
owner reported symptoms on the production box days before a service):

1. **Missing Qt6 SVG plugins → "half the OBS icons are gone".** OBS 32's default **Yami** theme is
   SVG-based. On a fresh Ubuntu 26.04 `libqt6svg6` (the library) is installed but the Qt PLUGINS
   are split into a SEPARATE package `qt6-svg-plugins` (provides
   `/usr/lib/x86_64-linux-gnu/qt6/plugins/iconengines/libqsvgicon.so` +
   `imageformats/libqsvg.so`). Without them the SVG toolbar/dock/settings icons render BLANK while
   PNG bits (checkboxes) still show — the exact "polku ikoniek nevidim" symptom. Fix:
   `apt-get install -y qt6-svg-plugins`, then restart OBS. Diagnose: `ls
   /usr/lib/x86_64-linux-gnu/qt6/plugins/iconengines/` — an EMPTY dir is the tell.
2. **`chrome-sandbox` not setuid → CEF browser sources' sandbox broken.** The /usr-prefix genlock
   OBS uses `/usr/lib/x86_64-linux-gnu/obs-plugins/chrome-sandbox`, which shipped `0755`; CEF needs
   it `root:root 4755`. Fix: `chmod 4755` that path (standalone `sudo`, not a compound call).

Both are `setup-strih.sh` provisioning steps to add. Until then a re-flashed strih-snv OBS will
show broken icons + broken browser sources again.

3. **obs-shaderfilter plugin missing → every OBS start pops "Failed to create source 'User-defined shader'"** (the operator's "errory vyskakujú", 22.9.2026). The strih-snv collection carries 10 `shader_filter` ("User-defined shader") filters from exeldro's obs-shaderfilter, which the Linux genlock build does not ship. The prebuilt `obs-shaderfilter-<ver>-ubuntu-22.04.tar.gz` release LOADS on OBS 32.2.0 / Ubuntu 26.04 (2.6.0 verified live: `[obs-shaderfilter] loaded version 2.6.0`, all filters created) — install `bin/64bit/obs-shaderfilter.so` → `/usr/lib/x86_64-linux-gnu/obs-plugins/` and `data/` → `/usr/share/obs/obs-plugins/obs-shaderfilter/`. No libobs headers on the box, so a local build is not an option; the prebuilt tarball is the path.
4. **A migrated Windows collection carries a dead `scripts-tool` Lua** (`D:/_APPS/vban-output.lua`, VBAN→stream.lan — the VB-Matrix era). It logs `[Lua: vban-output.lua] Error opening file: (null)` every start; VBAN is the intercom hub's job now, so drop it from `modules.scripts-tool` in the collection JSON (OBS stopped, backup kept).

All four (qt6-svg-plugins, chrome-sandbox /usr path, obs-shaderfilter, the dead Lua) are `setup-strih.sh` provisioning items; 1+2 are baked (#1317 slice). 3+4 are COLLECTION concerns the owner's data owns — provisioning never rewrites the collection, so they are now covered REPORT-ONLY by verify item 28 (`strih_collection_hygiene_verdict` counts the `shader_filter` filters + the dead `scripts-tool` Lua so a re-import that re-introduces the boot popups is visible), #1317 remainder.

## The #1317 remainder — baking the last live-applied strih-snv hand-patches into provisioning (22.9.2026)

The five hand-patches that survived ONLY on the live box (a re-flash would revert each) + the E2E ffprobe gap are now provisioned (design comment 5778538537, Prístup 1 — five idempotent enable-only items + a report-only verify + a tool-dep install, no `vendor/`, no `recording-e2e.sh`/`rig-mode.sh`, the collection never rewritten):

| Item | setup-strih | verify-strih | pure helper(s) |
|---|---|---|---|
| (A) `[General] BrowserHWAccel=false` in global.ini (CEF crash-loop guard, OBS stopped) | step 7 | item 26 (FAIL) | `strih_lx_obs_global_ini_cmds` |
| (B) prune `decklink*.so`/`obs-qsv11.so`/`obs-vst.so` from both plugin dirs | step 4 tail | item 27 (FAIL) | `strih_lx_obs_plugin_prune_list` + `strih_lx_obs_plugin_dirs` |
| (C) collection hygiene (never rewrites) | — | item 28 (REPORT-ONLY) | `strih_collection_hygiene_verdict` |
| (D) RustDesk pinned .deb + sha256 + enable --now + 0600-file password | step 16b (gated on the pw file) | item 29 (FAIL / NOTE) | `strih_rustdesk_version`/`_deb_url`/`_deb_sha256`/`_install_cmds` |
| (G) dantesync ROLE (`server` default post-M4) | step 2 | items 6b + 6c (FAIL) | `strih_dantesync_unit_text ROLE`, `strih_lx_dantesync_role_ok`, `strih_lx_dantesync_status_role_verdict`, issue 1372: `strih_dantesync_restart_decision`, plus in `scripts/lib/strih-dantesync.sh` `strih_dantesync_unit_matches` / `_dropins_present` / `_unit_verdict` and the action `strih_dantesync_install` |
| (H) ffmpeg/ffprobe for the on-box E2E verdict | step 4b | item 30 (FAIL) | (apt install, no pure helper) |
| (I) **SUPERSEDED by issue 1357** — the rtprio grant is REMOVED (rtprio stays OFF; setup-strih self-heals a leftover, verify item 33 FAILs while one exists) and the crash-popup masks are the shared baseline item (verify item 32). Historical row: genlock render-tick rtprio grant + no crash popups (23.9.2026, imag parity) | step 11c (retired) | items 32 (FAIL / NOTE) + 33 (FAIL / NOTE) | `strih_rtprio_limits_path`/`_text`/`_grant_ok`/`strih_rtprio_session_verdict`, `strih_crash_popup_units`/`_unit_ok`/`_template_ok`/`_member_ok`/`_verdict`, `strih_crash_reports_count` |

`TOTAL_STEPS=17` unchanged (RustDesk is the lettered sub-step 16b). Tests: `tests/strih_provision_pure_functions.rs` (source-and-call for every pure helper + static-anchor wiring). Supervisor: place the 0600 RustDesk password file at `STRIH_LX_RUSTDESK_PW_FILE`, then run `setup-strih.sh` + `verify-strih.sh` on the notebook.

5. **CEF browser sources crash-loop OBS on Wayland+NVIDIA (`libcef.so` int3 trap → exit 133 every ~60s) — the cause is `BrowserHWAccel=true`, NOT the sandbox or shaderfilter** (22.9.2026, operator "stále crashuje", whole interkom scene black). CEF is already launched `--no-sandbox` (so chrome-sandbox setuid + the apparmor userns knob are red herrings — reverted). The GPU-accelerated CEF path crashes on the RTX 5050 / GNOME-Wayland stack. Fix: `BrowserHWAccel=false` in `~/.config/obs-studio/global.ini [General]` (OBS down, edit, restart) → CEF software-renders via libvk_swiftshader, 0 crashes. **BAKED (#1317 remainder)** — `setup-strih.sh` step 7 seeds `[General] BrowserHWAccel=false` into `global.ini` (OBS stopped) via `strih_lx_obs_global_ini_cmds`; verify item 26 asserts it.
6. **obs-shaderfilter was a RED HERRING for the crash** — it only silenced the "User-defined shader" start popup; removing it (owner OK 22.9.) does NOT affect stability. With it removed the 10 `shader_filter` filters in the collection re-log the popup; strip them from the collection JSON if the popup should stay gone, or leave shaderfilter installed — cosmetic either way. **The collection is the owner's data — provisioning REPORTS, never rewrites it:** verify item 28 (REPORT-ONLY, `strih_collection_hygiene_verdict`) counts `shader_filter` filters + `scripts-tool` entries in the active collection so a re-import that re-introduces the boot popups is visible (#1317 remainder).
7. **Prune-safe plugins on strih-snv** (errors/unused every boot): `decklink*.so` (no DeckLink hardware — removed 22.9.), `obs-qsv11.so` (Intel QSV, box is NVIDIA → nvenc), `obs-vst.so` (unused). KEEP everything else, especially `distroav.so` (NDI) + `obs-browser.so`/`libcef.so`/`libvk_swiftshader.so` (browser sources, now software-rendered). **BAKED (#1317 remainder)** — `setup-strih.sh` step 4 tail prunes the three basenames (`strih_lx_obs_plugin_prune_list`) from BOTH the /opt bundle copy AND the /usr load path (`strih_lx_obs_plugin_dirs`), idempotent, re-runs each install (the bundle install re-copies the whole tree); verify item 27 asserts absence via the SAME source of truth.

8. **RustDesk remote-desktop on strih-snv** (owner request 22.9.2026): install the pinned `rustdesk-1.4.9-x86_64.deb` via `apt-get install -y ./rustdesk.deb` (pulls libxdo3 etc.), then `systemctl enable --now rustdesk.service`, set the permanent password (`rustdesk --password <fleet-pw>`), read the connect ID with `rustdesk --get-id`. GNOME/Wayland caveat: screen capture goes through the xdg-desktop-portal (pipewire) — the FIRST inbound connection may raise a one-time screen-share approval on the box's own session. **BAKED (#1317 remainder)** — `setup-strih.sh` step 16b installs from the PINNED .deb (URL + sha256 in `strih_rustdesk_deb_url`/`_deb_sha256`, confirmed == the box's installed deb byte-for-byte), fail-loud on a sha256 mismatch, `systemctl enable --now rustdesk`, and applies the permanent password read INSIDE the emitted block from a 0600 file the supervisor places at `STRIH_LX_RUSTDESK_PW_FILE` (default `/etc/rustdesk/permanent-password.secret`) — the `@JANUS_ROOM_SECRET@` discipline: the password value is never in git, in an argv, or in a log. Step 16b is GATED on the pw file's presence (SKIP + warn if absent — the supervisor must place the secret file). Verify item 29: unit active + `rustdesk --get-id` non-empty.

9. **ffmpeg (provides `ffprobe`) NOT installed by default on 26.04** (22.9.2026 15:06): the on-box release-E2E verdict (`recording-verdict-on-strih-snv.sh` runs `recording-verdict --extract-partial strih` ON the notebook) spawns `ffprobe` to demux the strih recording; a fresh box has no ffmpeg, so the `[8/8]` on-box verdict died `spawn ffprobe (install ffmpeg: apt install ffmpeg)`. **BAKED (#1317 remainder)** — `setup-strih.sh` step 4b apt-installs `ffmpeg` (a TOOL dependency of the E2E verdict, same idempotent apt family as `avahi-utils`; NOT the bundle's RUNTIME_PACKAGES.txt); verify item 30 fails loud unless `ffprobe` + `ffmpeg` are both present.

10. **(SUPERSEDED by issue 1357: sub-step 11c is retired — rtprio stays OFF because the render-tick SCHED_FIFO pin assumed a reserved core and leaked FIFO + affinity to 28 NDI threads; the crash-popup half is now `obs_box_crash_popups_off` in the shared baseline, graded by verify item 32. The text below is the history.)** **The genlock render tick ran SCHED_OTHER + an operator crash popup every morning** (owner 23.9.2026: „preco tam su stale rozne fail dialogy ze nieco spadlo?" + „preco na linux strih obs nie je genlock zeleny"). Every strih-snv OBS session logged `genlock: could NOT set render-tick thread SCHED_FIFO prio 10 (errno 1 — missing rtprio ulimit grant?)` (OBS runs as the unprivileged operator; the vendored `obs-video.c` pin needs an rtprio ulimit), and Ubuntu's apport → `update-notifier-crash.service` raised a desktop popup for a stale `/var/crash` report. imag had both covered since issue 484 (`setup-imag.sh`: limits.d grant, apport/whoopsie disable+mask, systemd-coredump); strih-snv had neither. **BAKED (#1317 remainder, item I)** — `setup-strih.sh` lettered sub-step **11c** writes `/etc/security/limits.d/95-strih-genlock-rtprio.conf` = `<user>   -   rtprio   20` (imag value; `-` sets soft AND hard — the SOFT limit is what `sched_setscheduler` checks, a hard-only line still EPERMs), MASKS `apport.service` + `apport-coredump-hook@.service` + `whoopsie.service` PER UNIT (plain units are also disabled + STOPPED — a unit masked earlier by hand can still be `active (exited)`; mask failure = `fail`), and `apt-get install systemd-coredump` (fail loud) so crashes land in `coredumpctl`. **verify item 32 `(rtprio)`** FAILs without a grant ≥ the vendored `GENLOCK_RT_PRIORITY` (10, test-pinned against the `#define`), and NOTEs (never FAILs, token `grant-pending-reboot`) when the grant exists but the RUNNING OBS still logs the EPERM line. **verify item 33 `(crash-popup)`** FAILs on a live member (plain unit: only masked/disabled/not-found/absent AND inactive/failed pass; the hook TEMPLATE graded by `is-enabled` only — `static` = live) or a missing systemd-coredump, and NOTEs leftover `/var/crash/*.crash` reports (deleting them is a supervisor data action, never provisioning).

    **GOTCHA 1 — masking apport.service does NOT stop the popup on 26.04.** apport 2.34 ships `/usr/lib/systemd/system/systemd-coredump@.service.d/apport-coredump-hook.conf` = `OnSuccess=apport-coredump-hook@%i.service`, which runs `apport --from-systemd-coredump` and writes `/var/crash` regardless of `enabled=` or the apport.service mask — and installing systemd-coredump (the imag recipe) GUARANTEES that route. Mask the TEMPLATE (`systemctl mask apport-coredump-hook@.service` blocks every instance). The imag recipe (`setup-imag.sh` step 8) has the same gap — moot while imag-nb is returned to the owner (16.9.2026); port this template mask into setup-imag.sh if imag-nb is ever re-provisioned. Found by the lane review reading the live box, 23.9.2026.

    **GOTCHA 2 — the grant applies at the next REBOOT, not the next login.** OBS runs as the `--user` unit `strih-obs.service`, so it inherits its limits from `user@UID.service`, which LINGERS (step 13 enables linger) and got `pam_limits` (`/usr/lib/pam.d/systemd-user`) when it started at boot. Live 23.9.: grant file present, yet `user@1000` / OBS / `strih-obs.service` all at `Max realtime priority 0`. A logout/login does NOT restart a lingering manager; a reboot (allowed — strih-snv is not a cambox) or a restart of `user@UID` (ends the operator session) does. imag differs: it launches OBS in the autologin graphical session, whose own PAM applies. After the reboot confirm `genlock: render-tick thread set SCHED_FIFO` in the new OBS log (verify item 32 PASSes `ok-sched-fifo`); if it still EPERMs, read `Max realtime priority` in `/proc/<user@UID MainPID>/limits` — 0 there means pam_limits is not applied by the systemd-user PAM stack.

## RustDesk is required (issue 1462, owner 25.10.2026: "preco na stream-snv nebezi rustdesk!!!!")

stream-snv was converted without the 0600 password file, step 16b only WARNed and item 29 only NOTEd, so
the box was handed over with no remote access. Now `strih_rustdesk_state` (absent / down / nopw / ready:
the root `RustDesk.toml` `password` key's PRESENCE, never the value) drives both sides:
- step 16b: ready = untouched; the 0600 file = install + apply; otherwise the package
  (`strih_rustdesk_package_cmds`, the emitter's package half, split byte-identically) and setup FAILS
  with `strih_rustdesk_apply_hint` = the dev1 command;
- item 29 (`strih_rustdesk_grade_row`): absent / down / no password / no connect ID all FAIL;
- `scripts/rustdesk-password-apply.sh BOX...` (dev1, through `secret exec --file <the persisted dev1
  credential> --env RUSTDESK_PERMANENT_PASSWORD`) sends the owner's ONE password on ssh stdin to `sudo -n
  rustdesk --password` and discards its output. Applied 25.10.2026 to stream-snv, strih-snv, stream-pp.

## Fresh-install gaps — a fresh run reproduces the live box (issue 1361 slice, 25.9.2026)

Four things existed only as hand fixes on strih-snv, so a fresh `setup-strih.sh` (the Poprad strih)
would have produced a different box. Each is now provisioned at its source and graded:

| Gap | setup | verify | lib |
|---|---|---|---|
| G1 `python3-websocket` (strih-obs-start.sh refuses to start OBS without it) | shared kiosk package install (step 11) | baseline row `websocket` (item 32) | `obs-box-kiosk.sh` / `obs-box-baseline-verify.sh` |
| G2 remoteos-mcp agent (since issue 1479 remoteos-mcp's own install, read-only here) | step 10 (READS it: `remoteos_mcp_owned_verdict`, WARNING when missing) | item 8 (FAIL, owner = remoteos-mcp) | `scripts/lib/remoteos-mcp.sh` |
| G3 Downstream Keyer 0.4.4 plugin | lettered step `4c` | item 35 (FAIL) | `scripts/lib/obs-downstream-keyer.sh` |
| G4 Windows-strih text in the zero-loss restart mode | — | — | `strih_access_label` / `strih_obs_restart_hint` (`strih-platform.sh`) |

**G2 on the OBS boxes since issue 1479 — the agent is remoteos-mcp's, camera-box only READS it.**
Owner 14.12.2026 (zbynekdrlik/remoteos-mcp#174): remoteos-mcp installs, keys and upgrades its agent on
the four OBS boxes (strih-snv, stream-snv, strih-pp, stream-pp) itself, with its own updater and release
channel. Live read on strih-snv that day: the unit layout unchanged (`/opt/remoteos-mcp-venv`,
`EnvironmentFile=/etc/remoteos-mcp/remoteos-mcp.env`), `/health` = `{"status":"ok","version":"0.7.0.dev74",...}`,
an unauthenticated `POST /mcp` = 401. So:

- setup-strih step 10 keeps its number and line but installs nothing: it reads the agent through
  `remoteos_mcp_owned_verdict ACTIVE HEALTH_JSON UNAUTH_CODE` (`systemctl is-active`,
  `remoteos_mcp_health_body` = a 5 s `curl -f` of the local `/health`, `remoteos_mcp_unauth_code`) and
  prints `ok remoteos-mcp agent <version>, active, ... (remoteos-mcp owns + upgrades it)`, or a loud
  WARNING naming the fix: ask remoteos-mcp to enroll the box (their enroll, remoteos-mcp#174), never
  install it here. A missing agent never fails step 10 (a fresh box runs setup before remoteos-mcp
  enrolls it); verify-strih item 8 -- so step 17's post-reboot acceptance gate -- FAILs until it does.
- verify-strih item 8 grades the same owned verdict: active, `/health` `"status":"ok"` (the version is
  echoed only when it matches `[A-Za-z0-9._+-]{1,64}`, else `version-unknown` -- it comes off the
  network), then the 401 rule (`000`/empty = unverified, any other code = auth OFF). It never reads the
  unit, venv or key files: they are remoteos-mcp's layout and change with its updater. A FAIL names
  remoteos-mcp as the owner, never "re-run setup-strih step 10".
- The cams (setup-device STEP 17b, verify-device `(ab)`) and imag (setup-imag step 23) keep the shared
  install below until remoteos-mcp takes them over too (issue 1479's last comment).
  `remoteos_mcp_verdict` (the install-shape grade) has no script caller since then.

**G2 — the ONE remoteos-mcp install for the Linux boxes camera-box still provisions it on**
(setup-imag step 23 and setup-device STEP 17b call the same function; until issue 1479 setup-strih step
10 did too; `.claude/rules/imag-nb-provisioning.md` #858, `provisioning-scripts.md`):

- Source: the project's GitHub API tarball of a PINNED commit, `remoteos_mcp_pinned_ref` = the commit
  the live strih-snv venv runs (pip `direct_url` commit_id `8b4ce58`, read 25.9.2026). Pin-not-latest:
  a re-run provisioner (every strih-snv genlock deploy re-ran setup-strih until issue 1479) would
  otherwise install whatever upstream `main` is on every run. Bump the pin on purpose (or `REMOTEOS_MCP_REF=<sha>` for one run).
  `GH_TOKEN`, when set, is the `Authorization` header read by curl from STDIN (`curl -H @-`), never
  an argv. The repo is public (checked 25.9.2026), so a run without the token fetches anonymously.
  The tarball's top dir (`zbynekdrlik-remoteos-mcp-<sha7>`) is the source id, recorded in
  `<venv>/.camera-box-source`.
- Install: `python3 -m venv` (after `apt-get install python3-venv`), then the venv's own pip with the
  project's `constraints.txt` (`PIP_CONSTRAINT`). Never the system python, never
  `--break-system-packages`. pip runs under an `env -i` ALLOWLIST (PATH/HOME/LANG/TMPDIR plus the
  proxy, CA-bundle and pip-index variables when set): it executes the build code of the source and of
  every sdist dependency, so no GH_TOKEN, agent key or CAM_PW reaches it. HOME is `/root` when run as
  root (a `sudo -E` run would hand pip the operator's). An unchanged source id with an
  importable venv skips pip; a failed pip with an importable venv keeps it (WARNING, the marker stays,
  the next run retries).
- Files: `config.json` (the upstream key store) and the unit's `EnvironmentFile`
  `/etc/remoteos-mcp/remoteos-mcp.env` (`REMOTEOS_AUTH_KEY=...`) are 0600; the unit is 0644. All are
  compare-then-write. The unit is the live strih-snv unit with ONE change: the key left the
  world-readable ExecStart (remoteos reads `REMOTEOS_AUTH_KEY` through click's `envvar`; checked on a
  scratch venv: no key 401, the right key 200).
- Key order: `REMOTEOS_MCP_AUTH_KEY`, else a legacy unit's `--auth-key` (the hand-made strih-snv unit
  and the upstream installer both put it there, and it is the key the RUNNING service accepts), else
  the EnvironmentFile, else `config.json`, else a fresh 32-char key. A differing `config.json` key is
  a WARNING and follows the installed key. So re-running setup keeps the key dev1's `.mcp.json` holds.
- Policy: `restart` (strih/imag) restarts only when the source, unit or key changed, else `start`,
  then requires `/health` on :8092 AND an unauthenticated `POST /mcp` answering 401 (an empty
  `REMOTEOS_AUTH_KEY` turns remoteos's auth OFF on a 0.0.0.0 full-shell agent); `enable-only` (cams)
  never starts. Both compare the LITERAL `is-enabled` to `enabled`.
- The unit's `User=`: strih/imag pass the desktop user; setup-device passes
  `remoteos_mcp_headless_user` = the EXISTING unit's `User=` first (neither a sudo re-run nor the
  provision skill's systemd-run re-run as root moves a cam's MCP shell to another account), else
  SUDO_USER on a fresh box (the upstream installer's rule), else root. verify-device `(ab)` also requires
  the unauthenticated `/mcp` probe (curl on the cam) to answer 401.
- A failed fetch with a working venv keeps it (WARNING) and still refreshes the unit/key files; with
  nothing installed it fails. So a GitHub outage never breaks a re-provision of a box that already has
  the venv.
- `remoteos_mcp_verdict` (the grade of this install's layout; verify-strih item 8 used it until issue
  1479): the venv ExecStart, no `--auth-key` in the unit, the EnvironmentFile line, env file
  `600 root`, the venv imports remoteos, enabled + active, and an unauthenticated `POST /mcp`
  answering 401 (the config dir is 0755, the key files 0600).
- The key files are written compare-then-write on content, mode AND owner (the
  `obs_box_write_if_changed` rule); the lib keeps its own small writer because setup-device.sh does
  not source the obs-box baseline.

- **Proving a change to the lib without the rig:** every path is an env seam (`REMOTEOS_MCP_VENV`,
  `REMOTEOS_MCP_CONFIG_DIR`, `REMOTEOS_MCP_UNIT_PATH`, `REMOTEOS_MCP_HEALTH_SLEEP`), so a script that
  puts stub `systemctl`/`apt-get` on PATH and points the seams at a scratch dir runs the REAL fetch +
  `python3 -m venv` + pip as a normal user (~50 s), then a second run must log every file `unchanged`.
  Start the scratch venv's `python -m remoteos --port <free port>` with the env file sourced to check
  auth (no key 401, right key 200). The Rust tests' fake venv python must log next to the rig and take
  its failure flag from a FILE: pip runs under `env -i`, so the test's env vars never reach it.

**G3 — the Downstream Keyer plugin.** The pinned upstream release asset
`downstream-keyer-0.4.4-x86_64-linux-gnu.deb` (sha256 = its GitHub release digest) carries the
exact `.so` strih-snv loads (sha256 `9304d665…08be5`, compared 25.9.2026). The .deb `Depends:
obs-studio`, which the tarball-installed genlock OBS never satisfies, so step 4c EXTRACTS it
(`dpkg-deb -x`), checks the plugin's own hash too, and installs only the `.so` + its `locale/` into
`/usr/lib/x86_64-linux-gnu/obs-plugins` + `/usr/share/obs/obs-plugins/downstream-keyer`. A plugin
that already has the pinned hash downloads nothing. The bundle install (`cp -a` into the prefix)
never removes it, and the step-4 prune list does not name it. The run fails loud on either hash
mismatch. The smaller surface than a CI plugin build (no new CMake/Qt step). To bump: repin
`obs_dsk_version` / `_deb_url` / `_deb_sha256` / `_so_sha256` together.

**verify placement:** item 35 sits BEFORE item 34. `tests/python/test_ndi_discovery_1342.py` RUNS
the text from `# 34) NDI discovery` up to `# 32) the shared OBS-box` with only `ndi-discovery.sh`
sourced, so any item placed between 34 and 32 would break it. Item 32 closes the list (the strih-only
item 33 rtprio-off check is now the shared baseline `rtprio` row, issue 1357).

## 22.9.2026 live session — GPU, projector, Janus, NDI naming (issue 1352 + the #1317 findings comment)

(The Janus items below are history: issue 1487 removed Janus from every box, `local_ip` included.)

9. **OBS renders on the RTX 5050 via XWayland PRIME, NEVER on the Intel iGPU and NEVER native-Wayland NVIDIA.** Measured: the iGPU (Mesa) is saturated by OBS alone (`intel_gpu_top` render 85–90 % obs), program render lag 7–20 %, multiview 6–7 fps — no scene-graph trimming fixes it. Native Wayland + `__EGL_VENDOR_LIBRARY_FILENAMES=10_nvidia.json` crash-loops (`eglSwapBuffers failed` → `The Wayland connection experienced a fatal error: Protocol error`). The working env block in `strih-obs-start.sh` (line ~110): `QT_QPA_PLATFORM=xcb __NV_PRIME_RENDER_OFFLOAD=1 __GLX_VENDOR_LIBRARY_NAME=nvidia __EGL_VENDOR_LIBRARY_FILENAMES=/usr/share/glvnd/egl_vendor.d/10_nvidia.json` → `Loading up OpenGL on adapter NVIDIA GeForce RTX 5050`, program 9–23 ms, `lagged=0`, GPU ~22 %. `__GL_SYNC_TO_VBLANK=0` is irrelevant. **SUPERSEDED (issue 1357, 23.9.2026):** strih-snv now runs the plain Xorg openbox kiosk with NVIDIA as the primary provider, so OBS renders on the RTX with NO offload env; both launchers install verbatim (`obs-box-baseline.md`).
10. **Under XWayland+PRIME a projector whose GL surface IS the X toplevel stalled the graphics thread ~0.5 s per present** (`OBSProjector` = `OBSQTDisplay(widget, Qt::Window)`): any MV projector open → avg render 513 ms, lag 93 %, MV 1.8 fps. It was worked around twice (the `strih-mv-host.service` X11 re-hosting helper and the vendored child-host projector, issue 1352). **Both are RETIRED (issue 1357, 24.9.2026):** the plain Xorg openbox kiosk with NVIDIA as the primary provider has no XWayland and no PRIME offload, and the hosted shape turned the projector black on a runtime always-on-top toggle. The stock toplevel projector runs on every box; setup step 8b now only REMOVES a leftover helper install and verify item 22 grades it absent (`.claude/rules/obs-projector-stock-toplevel.md`). If a present stall ever comes back, fix the box's display stack in the shared baseline — never re-add a per-OS projector host.
11. **Multiview divisor on a 30 fps canvas is 1 BY DESIGN** (`obs-display.c` #776: `effective_divisor = round(33.3 ms / frame_interval)` clamped to the frontend's 2) — do not chase `divisor=1` in the audit on strih; on a 60 fps canvas (imag) it is 2.
12. **Janus binds the plain-RTP port to the IP it auto-detected at START.** After the .203→.202 renumbering every `janus_audiobridge_plainrtp_allocate_port` bind was `EADDRNOTAVAIL` on 10.77.9.203 → `No ports available in range 10000-60000` → the hub's `janus: session establish failed — backing off` forever → phones heard an empty room (their own WebRTC leg was fine). `systemctl restart janus` re-detects. Any IP change → restart janus (provisioning: pin `local_ip` in `janus.plugin.audiobridge.jcfg general:{}` or restart janus after netplan). Diagnose with `strace -f -p <janus> -e trace=bind` during the hub's 60 s retry — the hub log alone never names the IP.
13. **`avahi-utils` is NOT installed by default on 26.04** — `avahi-browse … 2>/dev/null` reads as "0 entries" (command not found swallowed) and looks exactly like blind mDNS. `apt-get install avahi-utils` (provisioning + a verify-strih item); libndi 6.3.2 links `libavahi-client` so discovery works whenever avahi-daemon runs. Cambox hub levels `cam1..7=-120 dBFS` are BY DESIGN (the cambox intercom starts MUTED, power-button unmute) — not a routing fault.
14. **DistroAV prepends the hostname to the main/preview output name.** user.ini must carry `MainOutputName=2ME PGM` / `PreviewOutputName=2ME PVW` (+ `…Enabled=true`) to announce `STRIH-SNV (2ME PGM)` / `STRIH-SNV (2ME PVW)`; `MainOutputName=STRIH-SNV (2ME PGM)` announces the doubled `STRIH-SNV (STRIH-SNV (2ME PGM))`. Edit user.ini with OBS STOPPED (it rewrites the file on exit). The `NDI 2ME PVW` / `NDI 2ME PGM (mv)` inputs receive those two names (the seed's `STRIH-SNV` parallel-phase names are dead).
15. **Scene-collection trims applied 22.9.** (owner-reversible via right-click → Show in Multiview / filter toggle): `MULTIVIEW` + `Test` hidden from the MV grid; the `MULTIVIEW` scene's `ndi_filter` disabled (its only consumer was OBS's own loop); `Browser` (presenter stream) 60→30 fps. `Interkom` MUST stay in the grid: the vendored `ndi_filter` renders its scene only when a display draws it — hiding Interkom kills `STRIH-SNV (interkom)` (the hub's phone video).

## GOTCHA — baking the 22.9 findings into provisioning (issue 1352): the `#@MARKER@` install-time substitution + the user.ini `_cmds` upsert printer

Two reusable patterns from wiring findings 9–14 above into `setup-strih.sh` / `strih-provision.sh` / `verify-strih.sh` (all provisioning items land as pure printers + an idempotent step + a verify item, `vendor/` untouched):

- **The GPU-env exports (finding 9) are ONE source of truth in a printer + SUBSTITUTED into the wrapper at install** — `strih-obs-start.sh` is `install`ed near-verbatim, so to route the 4 XWayland-PRIME exports through a single `strih_lx_obs_gpu_env` printer (never hard-coded twice), the repo wrapper carries a MARKER line `#@STRIH_LX_OBS_GPU_ENV@` and setup-strih step 8 does `TEXT="$(cat wrapper)"; TEXT="${TEXT//#@STRIH_LX_OBS_GPU_ENV@/$(strih_lx_obs_gpu_env)}"; printf '%s\n' "$TEXT" > /usr/local/bin/...; chmod 0755` (the `@JANUS_ROOM_SECRET@` idiom, extended to a whole exports line). The marker is `#`-PREFIXED so the repo wrapper stays a valid bash comment (sourcing/running it is harmless), and the substitution drops the `#`. **GOTCHA: the wrapper's own explanatory comment MUST mention the token as ` @STRIH_LX_OBS_GPU_ENV@` (space-prefixed prose), NEVER `#@…`** — the verify item greps `grep -qF '#@STRIH_LX_OBS_GPU_ENV@'` (the un-substituted marker LINE) so a space-prefixed prose mention survives substitution without false-failing verify. Confirmed live: substituting leaves the prose token (1 occurrence of the bare token) but ZERO `#@`-prefixed occurrences, so `grep -qF '#@…'` = 0 = "substituted" on a healthy deployed wrapper, and the box's hand-edited wrapper (4 exports, no marker) also passes. This changed the launcher-install anchor test (`setup_strih_installs_both_launchers_before_enabling_the_unit`) from the `install -m 0755 "${HERE}/strih-obs-start.sh"` literal to `> /usr/local/bin/strih-obs-start.sh` + `chmod 0755`.

- **user.ini section seeding (finding 14) = a `strih_lx_ndi_output_ini_cmds USER_INI` printer emitting a python RawConfigParser upsert, `eval`-consumed** — mirror the step-7 SaveProjectors upsert (`optionxform=str`, `strict=False`, `exit(3)` on unparseable → never clobbers). Emit it as an UNQUOTED outer `cat <<EOF` that interpolates ONLY `${ini}`, with the python body inside an inner `<<'PYNDI'` (quoted); the python body MUST stay free of `$`/backtick or the outer heredoc would expand them. Consume it as `if eval "$(strih_lx_ndi_output_ini_cmds "$USER_INI")"; then echo …; else warn …; fi` — the `if`/`eval` keeps it set-e-safe AND gates the "seeded" echo on success (a bare `eval … || warn` then an UNCONDITIONAL "seeded" echo overstates on failure — a review-caught nit; the same applies to any `apt-get … || warn` + unconditional "installed" echo, gate it with `if apt-get …; then echo; else warn; fi`).

- **Janus `local_ip` (finding 12)** was a jcfg renderer argument fed from `strih_lx_ip`; the renderer and Janus are gone since issue 1487.

- **The mv-host helper (finding 10) is RETIRED (issue 1357).** It used to be installed byte-verbatim as the lettered sub-step `step "8b"`; that step now only removes a leftover install (`disable --now`, `rm -f` of the WantedBy link, the unit and `/usr/local/bin/strih-mv-host.py`, `daemon-reload`) and never installs or enables anything. The lettered-step convention still holds: `TOTAL_STEPS=17` (test-pinned) is unchanged. Verify item 22 reads the files, so it needs no `--user` session bus.

## GOTCHA — verify-strih.sh acceptance run on the live box (issue 1352, 22.9.2026): three ways a gate lies under `set -euo pipefail`

1. **A `VAR="$(verdict_fn …)"` assignment WITHOUT `|| true` aborts the whole script on a FAIL verdict** — `strih_lx_program_audio_verdict` prints its text AND returns 1 on FAIL; under `set -e` the failing command substitution terminated verify-strih.sh SILENTLY (exit 1, no line) right after the remoteos item, so every item after it (mv-host, gpu-env, avahi, ndi-outputs…) never ran. Every verdict assignment carries `|| true` and lets the `case` grade the TEXT (the sibling pattern at the projector/chrome-sandbox/companion items).
2. **`producer_a || producer_b | predicate` never reaches producer_b when producer_a exits 0 with no useful output** — `ffmpeg -hide_banner -encoders || cat "$LOG"`: the distro ffmpeg has no nvenc encoder but exits 0, so the OBS log (which carried `[obs-nvenc] NVENC version:`) was never read → FAIL with NVENC live. Concatenate evidence sources with `;`.
3. **A `grep -q` predicate fed a LARGE log SIGPIPEs the producer under `pipefail` (141) → the gate reads "no match"** — the same class as the `strih_nvenc_log_verdict` here-string gotcha above, hit AGAIN in `strih_lx_nvenc_available_ok`. A lib predicate consumed by `{ …; cat "$LOG"; } | predicate` must read to EOF (`grep -i … >/dev/null`, never `grep -q`), and its test must feed a >1 MB early-match input under `set -o pipefail` (`nvenc_predicate_is_drain_safe_under_pipefail_with_a_large_early_match`). Local RED/GREEN proof needs no cargo: `bash -c 'set -uo pipefail; . scripts/lib/strih-provision.sh; { printf "…nvenc…\n"; head -c 3000000 /dev/zero | tr "\0" a; } | strih_lx_nvenc_available_ok; echo $?'` → 141 before, 0 after.

Also: the janus items read the root:root 0640 jcfg via a `sudo -n cat` fallback — a non-interactive sudo ticket does NOT propagate into a tty-less child process tree, so run as the operator without NOPASSWD they honestly print `(or jcfg unreadable)`; grade the pin with a valid ticket or as root. And the on-box `/usr/local/bin/strih_scenes.py` had gone STALE behind dev (no `--audio-input-kind`) — `verify-strih.sh` cannot see that by itself; compare `sha256sum` against the repo before trusting the seeder-driven items.

## CEF keyring prompt (issue 1359) — verify-strih item 14b, and why it cannot grade the child argv alone

GNOME auto-login leaves the login keyring LOCKED; Chromium's os_crypt inside the OBS CEF asked it for
the storage key at every login → an unlock dialog on the operator screen. The vendored
`plugins/obs-browser/browser-app.cpp` `OnBeforeCommandLineProcessing` now appends
`password-store=basic` in the Linux branch (the macOS `use-mock-keychain` sibling). Build default,
no toggle. Item 14b (REPORT-ONLY, never FAIL; pure helpers in the source-only
`scripts/lib/strih-cef-keyring.sh`, kept out of the ~1870-line strih-provision.sh):
- On Linux the CEF BROWSER process is OBS itself (`/usr/bin/obs`, `CefInitialize` in
  obs-browser-plugin.cpp) and the switch lands in CEF's IN-PROCESS command line, which Chromium does
  not necessarily copy onto the `obs-browser-page` child argv. So `pgrep -af obs-browser-page`
  showing `--password-store=basic` is PASS (`ok-live`), but its absence is NOT a fail: the item then
  greps the LOADED `${STRIH_LIBDIR}/obs-plugins/obs-browser.so` for the compiled-in `password-store`
  literal (`ok-built`). A plugin without it = a pre-1359 bundle (NOTE). `libcef.so` always contains
  the Chromium switch constant, so never grep libcef for this — only obs-browser.so.
- `basic` replaces keyring protection of the CEF profile (cookies, saved logins) with Chromium's
  fixed built-in key. Cookies already encrypted with the keyring key become unreadable ONCE, so a
  browser source that was logged in must log in again after the first deploy — expected, not a
  regression. The PASS lines state what was checked (an argv / the compiled-in switch name); the
  behaviour proof is the reboot acceptance below.
- Live acceptance (supervisor, after the full strih bundle deploy): two consecutive reboots of
  strih-snv with no keyring dialog; which of `ok-live`/`ok-built` the box reads is itself a finding
  worth recording here.


## A verify row printer never runs in a subshell (issue 1485, 4.11.2026)

verify-strih printed `FAIL (intercom-dante) media clock: source=Service` and then ALL CLEAR: the hub's
media clock grade piped the journal INTO the grader (`printf ... | strih_dante_media_clock_grade`), so
its `bad` counted in a subshell copy of `FAILS`. Feed a grader from a here-string (`grader <<<"$text"`),
a file (`< "$f"`) or a `while ... done < <(producer)` whose BODY calls `ok`/`bad`, never `producer |
grader`, `$(grader)` or `producer | while ... bad ...`. `tests/python/test_verify_fail_counted_1485.py`
sweeps every function that reaches `bad` (transitively, heredoc bodies skipped) in scripts/lib/*.sh +
verify-strih.sh for those shapes; a new row printer is covered with no test edit.

## A GUI close that hangs is bounded by the wrapper (issue 1512)

On 12.11.2026 the strih OBS hung after `==== Shutting down` (last line `[obs-vban] plugin unloaded`,
the live receive load still running). The unit's own stop is bounded (TimeoutStopSec 90 s), but a GUI
close runs no unit stop, so the unit stayed active and the panel's `systemctl --user start` did
nothing. `strih-obs-start.sh` now watches this session's log while it waits (`strih_obs_shutdown_watch`):
`STRIH_OBS_SHUTDOWN_BOUND_S` (60) after the shutdown line it dumps threads, per-task `wchan`, the
children and a best-effort gdb backtrace into `~/.camera-box/obs-hang-<stamp>/` (obs#40 asked for
them), SIGKILLs OBS and exits 0, so `Restart=on-failure` leaves the asked-for close alone. gdb usually
fails there: `ptrace_scope` 1 and gdb is not OBS's ancestor; the bt file then says so. Send a dump to
the obs project (obs#40) when one appears.
- **This session's log is the file whose NAME was not there before the launch** (`strih_obs_logs_before`, issue 1553), never the newest
  by time: a PC can start with its clock behind (stream-pp 17.12.2026: 79 s, the board clock nobody writes, dstack#624), so the log of
  the run before the restart read newer than the launch, its `==== Shutting down` was taken for this run's, and a healthy OBS was
  killed 2 min after the start, exit 0, never restarted. In the first minutes after a start compare no file times.

## Router entry (moved from CLAUDE.md, issue 1552)

- strih-snv Linux provisioning (setup-strih.sh/verify-strih.sh + the `scripts/lib/strih-provision.sh` role lib; the box-prefixed NDI outputs (the parallel-run namespacing is history, issue 1414 named the box strih-snv) + dantesync-CLIENT-not-master contract; the strih FULL-build CI variant `obs-genlock-linux-x86_64-strih` with its ENABLE_BROWSER=OFF/CEF follow-up; the MiniFuse-4→PipeWire fail-loud audio TODO; obs-fleet `strih-snv` row + deploy strih-snv arm; issue 1317; issue 1361: `--box <name>` + the per-box FACT file `scripts/strih-boxes/<box>.env` parsed by the ONE loader `scripts/lib/strih-box-facts.sh` — TODO_OWNER refuses naming each fact, fleet row pinned not computed, the strih-snv byte-identity golden; issue 1372: strih-snv is the fleet dantesync DATE MASTER, so step 2 restarts dantesync only on a real unit change via `scripts/lib/strih-dantesync.sh` -- a restart steps the whole rig's date, schedule unit changes for the nightly window; verify item 6c grades the unit; issue 1391: the RTL8157 5 GbE rig NIC's out-of-tree Realtek driver from `vendor/realtek-r8152` through DKMS in step 1b (`scripts/lib/strih-nic-driver.sh`: pure NOOP/INSTALL/UPGRADE planner, the hand-copied plain module moved aside before `dkms install` and put back on failure, every installed kernel with headers, never a live reload) + verify item 36 grading the loaded/DKMS version, the USB Gen 2 link (a Gen 1 link = flip the USB-C connector), the 5G link and the NM profile pinned to the rig NIC) → `.claude/rules/strih-linux-provisioning.md` (auto-loads on its `paths:`)
