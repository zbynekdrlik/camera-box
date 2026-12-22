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

The full text of this rule is in `.claude/rules-reference/strih-linux-provisioning.md`, which is not loaded automatically: before you change this area, grep that file for the topic, or take the line number from the index, and read that section there.

## Index of the full text (line number: section)

- 19: A live hand fix is not done until setup + verify carry it (issue 1418, owner ROZHODNUTE 12.10.2026)
- 27: Per-box FACT files — one script for every strih box (issue 1361)
  - 34: **The facts** (all required): `STRIH_HOSTNAME` (= the file name = the fleet name), `STRIH_IP`, `STRIH_NDI_PREFIX` (MUST be the hostname…
  - 48: Adding a NEW required fact at the end of the list has eight test consumers
  - 55: A new function that walks every `scripts/strih-boxes/*.env` must not parse each file
  - 72: Never write a literal `KEY=value` of a fact into a fact-file COMMENT
  - 77: `STRIH_DESKTOP` (issue 1466)
  - 81: Changing strih-snv's `STRIH_CAMERAS` is a fact change with four test consumers
  - 88: The file is PARSED, never sourced.
  - 93: The fleet list stays literal and is PINNED to the facts.
  - 100: Load before the source-guard.
  - 108: Generated files name the loaded box.
  - 112: A client upstream is a host NAME.
  - 117: A failed load stays failed.
  - 120: What reaches the box, and how.
  - 127: On-box artifact names are ROLE paths, not identity
  - 133: **Byte-identity net.** `tests/fixtures/strih_box_1361/render.sh <root> <box>` sources `setup-strih.sh --box <box>` and prints every…
  - 142: Owner questions for strih PP
- 146: Step 4 never rewrites a file a running OBS maps (issue 1412, stream-pp 11.10.2026)
- 172: strih-pp + the fresh-box gaps (issue 1412, the Poprad rework of 11.10.2026)
- 200: The stream role: stream-pp is a Linux stream OBS box (issue 1412 slice B)
  - 202: **Two more facts:** `STRIH_PROGRAM_SENDER` (`none` on a strih; on a stream box the strih program it receives, `STRIH-PP (2ME PGM)`) and…
  - 205: **The step table** (`obs_box_step_applies`): the stream role skips 3-nvenc (step 3 runs the stream encoder instead), 14, 16 and 16c; a box…
  - 208: **`obs_box_role_apply`** (after the box load, before the source-guard, in BOTH scripts): a stream box runs three session apps…
  - 216: **Step 3 on a stream box** (`obs_box_stream_encoder_provision`): NVENC when an NVIDIA GPU is present, else VAAPI (`mesa-va-drivers` +…
  - 225: **Step 6 manifest** (`obs_box_seed_manifest_json`): one entry `NDI 2ME PGM` <- the program sender in scene `PRO`, class `program`…
  - 233: No intercom hub on the stream role (issue 1439, owner 22.10.2026):
  - 237: **Step 7:** one NDI output, `MainOutputName=stream` (DistroAV announces `STREAM-PP (stream)`), preview off.
  - 239: **verify item 9** grades `fohabl` when the hub has it (strih-snv), else every `program_ref` participant (resolume-pp on the PP boxes).
  - 241: Step 14 REMOVES Janus on every role (issue 1487, intercom v1.9.43 deleted the hub's Janus leg; the phones join the hub's own WebRTC leg at…
  - 255: verify item 16 FAILs a crash-looping hub
  - 268: **Open:** the strih-snv genlock deploy arm is not role-aware; a keeper-only box still installs the session-app packages; stream-pp's AMD…
  - 271: Tests: `tests/python/test_obs_box_stream_role_1412.py`.
- 273: Porting an operator collection to a Linux box: `scripts/obs_collection_port.py` (issue 1412 slice C)
- 308: The parallel-run contract (history) + the box names since issue 1414
- 350: dantesync on the fleet DATE MASTER: restart only on a real change (issue 1372)
  - 352: **The hazard.** strih-snv is the fleet's dantesync **date master** in daily mode (`date_authority=master`, `date_correction_mode=daily`).
  - 360: The decision (design 5881503623, Approach 1).
  - 373: **The action** is `strih_dantesync_install UNIT_TEXT [ROLE]` in its own lib `scripts/lib/strih-dantesync.sh` (the strih-drm-output.sh…
  - 423: **Known limit:** the running-process check sees only the command line.
  - 428: A unit change still restarts it, and still steps the date.
  - 433: verify-strih item 6c `(dantesync-unit)`
  - 457: Before the first strih-snv deploy of this change, read the master's command line
  - 462: Live acceptance on the next strih-snv genlock deploy:
- 465: dsync binds PTP to the declared rig NIC: `--interface` (issue 1439, ROZHODNUTÉ 1.11.2026)
- 511: Ubuntu 26.04 (owner ROZHODNUTÉ 18.9.2026)
- 560: Module structure (the source-of-truth split)
- 578: OBS supervision launcher pair — strih-obs-start.sh / strih-obs-stop.sh (issue 1317, DONE)
- 616: OBS input/scene/Studio-Mode seeder — strih_scenes.py (issue 1317, DONE)
- 664: 2ME feedback inputs are NOT genlocked — per-input settings class (issue 1317, DONE)
- 698: Fixed HDMI output = the in-OBS DRM-lease output, view Program / Multiview (issue 1346)
  - 700: The owner ROZHODNUTÉ (24.9.2026, answer „1"; supersedes the 19.9. fullscreen-projector choice):
    - 707: The config is the module's own contract:
    - 711: **setup-strih step 6** writes it (pure helpers in `scripts/lib/strih-drm-output.sh`) ONLY when a kernel HDMI connector reads `connected`…
    - 717: The desktop never touches HDMI:
    - 723: The operator switch is IN OBS:
    - 729: The Multiview is the stock one:
    - 736: **verify-strih item 4c** (`strih_drm_output_verdict`): SKIP (`skip-no-hdmi`) with no HDMI monitor; NOTE `hdmi-unplugged` when armed but…
    - 754: Backend = a box fact (owner 25.9.2026: the BUILT-IN HDMI, NVIDIA-driven):
    - 767: **Tests:** `tests/strih_drm_output_provision_1346.rs` (the lib helpers + the wiring anchors), `tests/python/test_strih_drm_output_1346.py`…
    - 771: Live acceptance (supervisor/owner, needs an HDMI monitor on strih-snv):
- 777: Runtime packages + the /usr prefix install (issue 1317, DONE)
- 820: Baseline completeness — the six live-found gaps, now durable (issue 1317, DONE)
- 876: GOTCHA — an emit-and-eval `_cmd` helper's `${N:?}` fires on an EMPTY optional arg and silently no-ops the whole recipe (issue 1317 review)
- 895: Staging + ssh gotchas for setup-strih (live, 18.9.2026)
- 932: Audio — the local PipeWire graph (issue 1344, WIRED)
- 993: CI — the strih FULL-build variant, with obs-browser + CEF (issue 1317)
- 1029: chrome-sandbox setuid-root — the CEF sandbox helper (issue 1317 F6, DONE)
- 1059: CPU performance governor + Bitfocus Companion Satellite (issue 1317, this lane, DONE)
- 1120: GOTCHA — an emit-and-eval `_cmd`/`_install` helper that `exit 1`s needs `( eval … ) || fail`, never a bare `eval … || fail` (issue 1317…
- 1133: Post-cut-over: the seeder targets the OPERATOR collection (strih role, this lane, 20.9.2026)
  - 1142: The manifest carries EXPLICIT-name OBJECT entries
  - 1149: **`"mode": "update-only"`** makes `--bootstrap` heal the certified genlock CLASS onto inputs that ALREADY exist and **NEVER…
  - 1155: **Class by SUBSTRING.** The operator's `NDI 2ME PVW` / `NDI 2ME PGM (mv)` inputs do not END in `(2ME PGM)`/`(2ME PVW)`, so…
  - 1159: DATA the supervisor re-confirms live.
  - 1166: The four (five) live gotchas caught bringing the notebook up as strih
  - 1195: GOTCHA — OBS resolves its helper processes relative to its OWN binary; a prefix install must copy the WHOLE bin/ dir
  - 1213: GOTCHA — a pure helper that iterates the manifest `inputs` MUST normalize via `_entry_fields` (object entries are dicts, unhashable)
  - 1225: GOTCHA — a report-only bash verdict that greps a LARGE input must use a here-string, never `printf | grep -q`
- 1235: NIC xhci IRQ placement — the NET_RX softirq off the OBS cores (issue 1317 item H, DONE)
  - 1245: The gotcha — a NIC IRQ sharing an OBS core is receive-side jitter that folds straight into the genlock ladder.
  - 1253: A live `smp_affinity` write does NOT survive a reboot / re-flash
    - 1257: `scripts/lib/strih-provision.sh`
    - 1266: `strih_nic_iface_by_driver SYSROOT DRIVER`
    - 1271: `strih_nic_irq_affinity_script_text`
    - 1278: `strih_nic_irq_affinity_unit_text`
    - 1285: `verify-strih.sh` item 16
  - 1291: Boot ordering (main design decision 22.9.2026):
- 1300: The replacement strih-snv notebook: AMD + a 10 GbE Thunderbolt NIC (issue 1411)
- 1328: The rig NIC's out-of-tree driver via DKMS + verify item 36 (issue 1391)
  - 1336: **The source** is vendored at `vendor/realtek-r8152/`: the six Realtek files of v2.21.4 (2025/10/28), byte-identical to the release, no…
  - 1342: **Box facts** (loader-validated): `STRIH_NIC_OOT_DRIVER` = `<package>-<version>` of a driver vendored under `vendor/`, or `none`…
  - 1348: **setup-strih step `1b`** (`strih_nic_driver_apply` in `scripts/lib/strih-nic-driver.sh`) runs the PURE planner `strih_nic_driver_plan`…
  - 1370: Why move the plain copy BEFORE `dkms install`:
  - 1378: **No live reload, ever.** `modprobe -r r8152` drops the rig NIC, the ssh session running setup and dantesync's PTP (dantesync#112).
  - 1384: The USB-C orientation finding (29.9.2026).
  - 1388: **verify-strih item 36** (`strih_nic_grade_report` / `strih_nic_grade_rows`, placed before item 35): the loaded version from…
  - 1399: NM stays operator-recorded.
  - 1409: **Tests** (`tests/python/test_strih_nic_driver_1391.py`, pytest): the vendored tree, the facts, the planner table over both `dkms status`…
  - 1414: Live apply (supervisor, after merge):
- 1418: A stable short rig-NIC name: the box fact `STRIH_NIC_RENAME` (issue 1502)
  - 1427: **The fact** (the last key): `STRIH_NIC_RENAME` = `<mac>=<name>` | `none`. stream-snv `00:e0:4c:68:01:85=rig0`, every other box `none`.
  - 1436: **setup-strih step 1c** (`strih_nic_rename_apply`, `scripts/lib/strih-nic-rename.sh`, sourced by strih-nic-driver.sh): writes…
  - 1446: **verify-strih item 36** (`strih_nic_rename_grade_rows`, called from `strih_nic_grade_rows`): `(nic-rename)` OK only when the .link equals…
  - 1454: **Tests:** `tests/python/test_strih_nic_rename_1502.py` (the validator table, apply / grade over a fake sysfs with the seams…
  - 1457: The adapter's history (a risk, not a blocker):
  - 1461: The live switch on stream-snv (supervisor runbook)
- 1519: A verify item for a supervised service grades the RUNNING process, not only the files (issue 1399)
- 1535: Follow-ups (not done in the preparation lane)
- 1559: What is NOT in scope
- 1576: GOTCHA — the genlock OBS on strih-snv (Ubuntu 26.04) needs `qt6-svg-plugins` + a setuid `chrome-sandbox`, or the operator UI is half-broken…
- 1602: The #1317 remainder — baking the last live-applied strih-snv hand-patches into provisioning (22.9.2026)
  - 1616: `TOTAL_STEPS=17` unchanged (RustDesk is the lettered sub-step 16b).
  - 1618: CEF browser sources crash-loop OBS on Wayland+NVIDIA (`libcef.so` int3 trap → exit 133 every ~60s) — the cause is `BrowserHWAccel=true`…
  - 1619: obs-shaderfilter was a RED HERRING for the crash
  - 1620: Prune-safe plugins on strih-snv
  - 1622: RustDesk remote-desktop on strih-snv
  - 1624: ffmpeg (provides `ffprobe`) NOT installed by default on 26.04
  - 1626: (SUPERSEDED by issue 1357: sub-step 11c is retired — rtprio stays OFF because the render-tick SCHED_FIFO pin assumed a reserved core and…
- 1632: RustDesk is required (issue 1462, owner 25.10.2026: "preco na stream-snv nebezi rustdesk!!!!")
- 1645: Fresh-install gaps — a fresh run reproduces the live box (issue 1361 slice, 25.9.2026)
  - 1657: G2 on the OBS boxes since issue 1479 — the agent is remoteos-mcp's, camera-box only READS it.
  - 1680: G2 — HISTORY: our own remoteos-mcp install, gone since issue 1599 (remoteos-mcp installs it)
  - 1737: G3 — the Downstream Keyer plugin.
  - 1748: **verify placement:** item 35 sits BEFORE item 34.
- 1753: 22.9.2026 live session — GPU, projector, Janus, NDI naming (issue 1352 + the #1317 findings comment)
- 1765: GOTCHA — baking the 22.9 findings into provisioning (issue 1352): the `#@MARKER@` install-time substitution + the user.ini `_cmds` upsert…
- 1777: GOTCHA — verify-strih.sh acceptance run on the live box (issue 1352, 22.9.2026): three ways a gate lies under `set -euo pipefail`
- 1785: CEF keyring prompt (issue 1359) — verify-strih item 14b, and why it cannot grade the child argv alone
- 1810: A verify row printer never runs in a subshell (issue 1485, 4.11.2026)
- 1820: A GUI close that hangs is bounded by the wrapper (issue 1512)
- 1836: Router entry (moved from CLAUDE.md, issue 1552)

<!-- rules-split 9f7caeeb ac25b1e8 0ddf4c6d 6b2f30b2 9ce6bc9e 260ae6b4 d65379f4 1e2c1449 7db08d59 e4f2661a 77a4d1e1 758231e0 ff9b7026 4faf3c04 -->

## Newest sections, in full

## CEF keyring prompt (issue 1359) — verify-strih item 14b, and why it cannot grade the child argv alone

[… the earlier parts of this section are in the reference file]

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
