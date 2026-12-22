---
paths:
  - "vendor/obs-studio/libobs/obs-drm-output.c"
  - "vendor/obs-studio/libobs/obs-drm-output.h"
  - "vendor/obs-studio/libobs/cmake/os-linux.cmake"
  - "tests/drm_output_program_1152.rs"
  - "tests/drm_lease_tolerance_1152.rs"
  - "scripts/imag-obs-start.sh"
  - "scripts/obs_phase2.py"
  - "tests/python/test_obs_phase2_open_projectors_lease_1152.py"
  - "scripts/recording-e2e.sh"
  - "scripts/verify-imag.sh"
  - "scripts/lib/imag-projector-lease-count.sh"
  - "tests/harness_imag_projector_lease_count_1152.rs"
  - "tests/harness_verify_imag_lease_count_1152.rs"
  - "vendor/obs-studio/libobs/obs-drm-output-view.c"
  - "vendor/obs-studio/libobs/obs-drm-output-internal.h"
  - "vendor/obs-studio/frontend/components/DrmOutputView.cpp"
  - "vendor/obs-studio/frontend/components/DrmOutputView.hpp"
  - "tests/drm_output_view_mv_budget_1346.rs"
  - "vendor/obs-studio/libobs/obs-drm-output-backend.c"
  - "vendor/obs-studio/libobs/obs-drm-output-vk.c"
  - "vendor/obs-studio/libobs/obs-drm-output-vk.h"
  - "vendor/obs-studio/libobs/obs-drm-output-vk-internal.h"
  - "vendor/obs-studio/libobs/obs-drm-output-vk-setup.c"
  - "vendor/obs-studio/libobs/obs-drm-output-vk-remode.c"
  - "vendor/obs-studio/libobs/obs-drm-output-audio.c"
  - "vendor/obs-studio/libobs/obs-drm-output-audio.h"
  - "vendor/obs-studio/libobs/obs-drm-output-audio-match.h"
  - "tests/drm_output_audio_1424.rs"
  - "scripts/lib/drm-output-audio.sh"
  - "tests/python/test_drm_output_audio_1424.py"
  - "vendor/obs-studio/libobs/obs-drm-output-outputs.c"
  - "tests/fixtures/drm_output_outputs_parity.tsv"
  - "tests/python/test_drm_output_outputs_1424.py"
  - "scripts/lib/strih-drm-output.sh"
  - "scripts/drm_output_config.py"
---

# In-OBS vendored DRM-lease HDMI output (#1152) — the forked OBS draws Program onto a DRM-leased connector

Owner KOREKCIA (2026-08-20, supersedes the design spec's NDI-loopback P1): the imag HDMI Program
output must leave the Xorg desktop. The binding shape is a **vendored OBS DRM output** — our forked
OBS acquires DRM master of the HDMI connector through an **X RandR output LEASE**
(`xcb_randr_create_lease`) and page-flips onto it **directly** (`drmModePageFlip`), render→scanout,
with **NO** NDI hop and **NO** external presenter. The NDI-loopback / external-presenter variant is
REJECTED (zero-latency mandate); it survives only as an emergency fallback in the spec appendix.

Milestones: **M1** (done, live-verified 2026-08-26: 679 flips ≈ 60/s, clean release) = lease acquire
+ solid-color flip from the OBS process. **M2** (code done, awaiting rig verify) = Program texture →
GBM dma-buf → zero-copy KMS flip (section below). **M3** = vsync/latency measurement vs today's
projector. **M4** = provisioning + `[0/8]` facets.

The full text of this rule is in `.claude/rules-reference/obs-drm-output.md`, which is not loaded automatically: before you change this area, grep that file for the topic, or take the line number from the index, and read that section there.

## Index of the full text (line number: section)

- 17: Why the module lives in libobs, not a plugin
- 30: GOTCHA — the X RandR output name ≠ the DRM kernel connector name
- 46: Local verification
- 68: DEFAULT-OFF activation + M1 rig runbook (SUPERVISOR step, after CI-green + full-bundle deploy)
- 97: M2 — Program → GBM dma-buf → zero-copy scanout (the shipped shape)
  - 103: `start()` allocates 3 `gbm_bo_create(XRGB8888, GBM_BO_USE_SCANOUT | GBM_BO_USE_RENDERING)` BOs on the LEASE fd (scanout-compatible modifier…
  - 110: The hook sits in `obs_graphics_thread_loop` (obs-video.c) right after `output_frames` under a `#if defined(__linux__)` guard, and…
  - 116: **Mailbox triple buffer** (front on scanout / pending flip queued / ready latest-wins): producer = graphics thread (~60 fps…
  - 121: The first Program frame does a one-shot `drmModeSetCrtc` onto the GBM FB (a legacy page-flip across a modifier change is unreliable — the…
  - 126: Lock order (deadlock rule): graphics context FIRST, then `program_lock`
  - 139: **Fail-open**: any GBM/AddFB2/import failure logs `program bind FAILED`/`staying on the solid pattern` and the output keeps the M1 solid…
  - 143: New CI/link deps: `libgbm-dev` in linux-genlock.yml `OBS_APT_PACKAGES`; `pkg_check_modules(Gbm REQUIRED IMPORTED_TARGET gbm)` +…
  - 145: New log markers (all M1 `drm-output:` substrings stay byte-identical; these are mutually non-substring): `program buffers allocated`…
  - 152: Scanout tearing stays report-only until the #781 physical HDMI tap; M3 measures vsync/latency vs today's projector.
- 155: M4 — permanent-deployment tolerance + facets (the shipped shape)
  - 161: Lease-tolerant wrapper + seeder.
  - 172: The `drm_output` display-path facet + lease-aware `hdmi_primary`
  - 180: Provisioning stays hands-off.
  - 186: The ENABLE flip (SUPERVISOR/owner runbook — never automated)
    - 188: `scripts/verify-imag.sh` green FIRST, incl.
    - 191: Write the config (the M1 runbook's `printf '{"enabled":true,...}'` block above) — no manual `xrandr --off` needed any more; the wrapper…
    - 200: `systemctl --user restart imag-obs` (the supervised path, never a direct script call).
    - 204: From then on the `drm_output` facet (drift-guard / [0/8] / verify (z)) holds the enabled state to the LIVE-marker proof.
    - 208: Known boundary — CLOSED (M4 follow-up, issue 1152; the M4 lease-tolerance slice closed the remaining two).
  - 238: Rollback (ORDER MATTERS — X must get the connector back BEFORE the dormant wrapper runs)
- 248: The VIEW — Program or the built-in Multiview (issue 1346, strih-snv, owner 24.9.2026)
  - 253: **PROGRAM** = the M2 path above, unchanged.
  - 254: **MULTIVIEW** = the frontend's BUILT-IN `Multiview` (labels, PVW/PGM tally), never a custom scene.
  - 262: GOTCHA (review round 1) — never render an OBS scene straight into the dma-buf scanout texture.
  - 270: Never degrade the Program:
  - 274: GOTCHA — the view renders INSIDE the tick whose total the gate reads back (main design 5840501628, live 25.9.2026: `multiview-render…
  - 304: Logs (all `drm-output:`, mutually non-substring with the M1/M2 markers and with `multiview-audit:` / `program-render-audit`):
  - 310: **The live switch** is the OBS Tools menu pair (Linux-only `components/DrmOutputView.cpp`) → `obs_drm_output_set_view`, which rewrites ONLY…
  - 317: **NVIDIA:** the LEASE path is Intel-only in practice.
  - 320: **imag stays Program:** the Tools switch ships in the whole Linux bundle, and `program scanout LIVE` fires for either view, so the imag…
  - 323: Live-verify items the first strih-snv run must read (review round 1):
  - 330: strih provisioning / verify: `.claude/rules/strih-linux-provisioning.md` (issue 1346 section).
- 332: The vk-direct backend — NVIDIA Vulkan direct display (issue 1346, strih-snv built-in HDMI)
  - 342: **Structure:** `obs-drm-output.c` routes its public entry points (start/stop/active/the frame hook) and its mailbox seam…
  - 352: **Build:** Vulkan HEADERS only (`find_package(Vulkan REQUIRED)` + `Vulkan::Headers`, `libvulkan-dev` in linux-genlock.yml)…
  - 357: The X precondition (STEP 0 finding):
  - 369: **Data path + sync:** 3 shared `R8G8B8A8_UNORM` optimal-tiling images, exported `OPAQUE_FD` with a DEDICATED allocation and imported into…
  - 392: The deadline pick (issue 1424, design 6164790116):
  - 408: Bounded, and a replug is not the end:
  - 431: **Swapchain format:** B8G8R8A8 UNORM, else R8G8B8A8 UNORM, else refuse — never an sRGB format (the blit would encode the already-encoded…
  - 433: **GL lookup:** `eglGetProcAddress` via `dlsym(RTLD_DEFAULT)`, falling back to the already-loaded `libEGL.so.1` / `libGLX.so.0`…
  - 436: Logs (all `drm-output:`):
  - 442: **Proof without OBS:** `obs:tests/c/drm_output_vk_rig_harness.c` compiles the REAL core (gcc ON the box with staged headers — never on…
  - 458: Enable (supervisor runbook, after CI + a FULL Linux bundle deploy on strih-snv):
- 468: Display hotplug: retry, X config, display watch (issue 1424, owner 24.10.2026)
- 478: Lifecycle invariants (locked by the #1152 review — keep them if you touch the module)
- 488: GOTCHA (M4 follow-up, issue 1152 review) — a NEW `_conn`/host-consulting helper on `open_projectors` needs its OWN stub in EVERY…
- 505: The output's own HDMI audio + the Program-view mode (issue 1424, owner 13.10.2026)
  - 511: **The match** (`obs-drm-output-audio-match.h`, pure C, Rust twin `vstack:cambox/src/drm_output_audio_match.rs`, parity gate…
  - 518: The ELD comes from the per-PCM ALSA control
  - 522: GOTCHA -- the NVIDIA HDA driver publishes a connector's ELD only once a mode is driven on it.
  - 526: GOTCHA -- `<alsa/asoundlib.h>` and the kernel `<sound/asound.h>` cannot share a TU
  - 530: The matched PCM's "IEC958 Playback Switch" is turned on
  - 535: **Placement** (`drm_output_audio_plan_block`): each block plays at its OBS timestamp + the output's measured present delay (render tick…
  - 546: The Multiview view mutes it
  - 549: The resolver stays as the leg's watcher:
  - 559: **Known limits:** a runtime audio reset (a profile switch) drops the mix callback without a line; the EDID comes only from X RandR (a…
  - 562: **Box side** (`scripts/lib/drm-output-audio.sh`): ONE WirePlumber rule disabling every ALSA node on an `hdmi:` path (0.5 SPA-JSON drop-in…
  - 569: The Program view's MODE (vk-direct):
  - 581: Live acceptance (supervisor, strih-pp):
- 587: Two fixed outputs at once (issue 1424 part 2, owner 13.10.2026)
  - 593: **Config grammar** (`obs-drm-output-outputs.c`: OBS's UTF-8 reader, which drops a byte-order mark as the old obs_data loader did, then…
  - 609: **Per-instance state** (`struct drm_output_inst`, `obs-drm-output-internal.h`): connector, backend ops, view, present clock, audio leg.
  - 616: **The vk core** splits into ONE `struct drm_output_vk_device` (loader, X connection, VkInstance, VkDevice; one queue per display slot when…
  - 628: The second display waits for the first to settle (issue 1424, live strih-pp):
  - 647: **Rig harness:** `./vk-rig-harness HDMI-0 HDMI-1=1920x1080@30000` (an argument may carry the Program canvas mode in mHz, handed over like…
  - 656: **Audio + mode per output:** each leg reads its OWN output's view (`const volatile long *view`) and present clock, so the Multiview…
  - 660: An output whose PCM is owned elsewhere (part 3, owner ruling, design comment 6151522810):
  - 678: Log lines name the connector
  - 681: **Frontend:** one Multiview + one Tools-menu pair per output (`HDMI výstup <connector>: Program / Multiview` when several; a one-output box…
  - 685: **Box side:** the fact `STRIH_HDMI_OUTPUTS` (`auto` = one output on the first connected HDMI, `none` exactly when the backend is none, or…
  - 700: Live acceptance (supervisor, strih-pp):
- 708: Router entry (moved from CLAUDE.md, issue 1552)

<!-- rules-split c80a686e dcbc0431 c7bc9982 3d36429c 2f094828 9ce6bc9e 87195568 8459d01c 15fa7a44 572dd361 488015f4 4c6da013 b03ac262 ff9b7026 a4939fb7 -->

## Newest sections, in full

## Two fixed outputs at once (issue 1424 part 2, owner 13.10.2026)

[… the earlier parts of this section are in the reference file]

- **Rig harness:** `./vk-rig-harness HDMI-0 HDMI-1=1920x1080@30000` (an argument may carry the Program
  canvas mode in mHz, handed over like the OBS frame hook; the run fails unless that mode is on scanout,
  `MODE output=... wanted=yes`) proves both displays on one device, then closes display 0 while display
  1 keeps presenting (its count must advance at ITS OWN refresh, 29.97 Hz after the re-mode), then
  closes display 1 too and re-opens BOTH on a fresh device. A re-acquire of a display RELEASED beside a
  live one is refused by NVIDIA (the released-display -13 above); since the issue-1424 hotplug slice a
  teardown beside a live display PARKS the acquisition instead and a re-open reuses it
  (`display-hotplug.md`). Live 13.10.2026 on strih-pp: both acquired (waited
  75 ms), HDMI-0 2560x1440@59.951, HDMI-1 re-moded to 1920x1080@29.970 and presenting, rc=0.
- **Audio + mode per output:** each leg reads its OWN output's view (`const volatile long *view`) and
  present clock, so the Multiview output's leg is muted while the Program output plays (verify grades
  a Multiview leg that gave up, e.g. a BenQ with no audio, as a NOTE); the Program
  view's canvas-rate mode pick (part 1) is per display.
- **An output whose PCM is owned elsewhere (part 3, owner ruling, design comment 6151522810):** an
  "outputs" entry carries an optional boolean `"audio"` (absent / true = the module's own leg; false =
  the connector's PCM belongs to someone else; a non-boolean = `audio-invalid`, all or nothing; the
  single-object form always has its leg). strih-pp's HDMI-1 is such an output: the intercom hub writes
  the vestibule audio into its PCM, so the module reads no EDID, resolves and opens nothing there and
  logs ONE line `drm-output audio: '<connector>' off by config (owned elsewhere)`. The box fact spells
  it `CONNECTOR:VIEW:noaudio` (strih-pp `HDMI-0:multiview HDMI-1:program:noaudio`); step 6 writes
  `"audio":false` from the FACT (never kept from an old config: it is box ownership, not an operator
  choice); verify item 4c grades that line instead of the open line, FAILs an opened PCM or a missing
  line on such an output, and FAILs a config whose flag differs from the fact. The single-object form
  logs one WARNING when it carries an `"audio"` key (ignored there).
  **The PCM owner's contract (the hub lane, not this module):** with the module's leg off, three duties
  move to whoever writes that PCM: (1) find WHICH `hw:C,D` is the connector by its monitor's ELD (the
  NVIDIA PCM-to-pin map is dynamic; never a fixed device number); (2) turn on that PCM's `IEC958
  Playback Switch` (no sound server unmutes it, and the step-6 WirePlumber rule keeps PipeWire off every
  HDMI PCM, so the writer opens hw directly); (3) survive the re-mode shortly after OBS starts (the
  Program view moves HDMI-1 from 60 to 29.97 Hz, and a re-mode can move the NVIDIA PCM map: re-resolve
  when the device disappears or no longer carries the monitor).
- **Log lines name the connector** where verify grades them: `program scanout LIVE (... of '<c>')`,
  `multiview bind LIVE (... of '<c>')`, `vk-direct present loop exited on '<c>'`; the audio lines
  already did. The prefixes the single-output grading greps are unchanged.
- **Frontend:** one Multiview + one Tools-menu pair per output (`HDMI výstup <connector>: Program /
  Multiview` when several; a one-output box keeps `HDMI výstup: Program / Multiview`), persisting
  into that output's entry (`obs_drm_output_set_view_of`). `obs_drm_output_get_view/set_view/
  set_view_renderer` stay as output 0.
- **Box side:** the fact `STRIH_HDMI_OUTPUTS` (`auto` = one output on the first connected HDMI, `none`
  exactly when the backend is none, or 1..2 `CONNECTOR:VIEW`; strih-pp `HDMI-0:multiview
  HDMI-1:program`). setup-strih step 6 (`strih_drm_output_provision`, 5th argument or the loaded
  fact) writes a fresh array config when X RandR names at least one listed connector connected (each
  unplugged one WARNed), or migrates an existing config with `strih_scenes.write_drm_outputs` --
  every connector the config already drives KEEPS its view and argb. `strih-obs-start.sh` takes every
  armed connector out of X (`drm_output_lease_connectors`). The fact grammar is ONE function,
  `strih_box_hdmi_outputs_ok` in the facts lib. verify-strih item 4c dispatches (through
  `strih_drm_outputs_verify_dispatch`) an array
  config (or a single one on a box whose fact is a list) to `strih_drm_outputs_verify_report`: the
  array valid, its connectors = the fact's, and every output graded on ITS OWN log lines (open line,
  multiview bind, present loop, audio leg via `drm_output_audio_verify_report ... "" <conn>`).
  `strih_scenes.py --projector <view> --connector <c>` is the scripted twin. Known limit: on the LEASE
  backend the per-output "connected" check reads any kernel HDMI connector (X RandR sticks at
  disconnected after a lease and names connectors differently); every strih box is vk-direct.
- **Live acceptance (supervisor, strih-pp):** full Linux bundle deploy, re-run setup-strih step 6 (the
  live single config migrates to the array, HDMI-0 keeps multiview), restart OBS: the log shows
  `autostart ENABLED ... 2 outputs`, two `vk-direct display acquired`, `program scanout LIVE` for
  both connectors, `multiview bind LIVE ... of 'HDMI-0'`, `drm-output audio: pcm hw:...` on 'HDMI-1'
  and the HDMI-0 leg `matched ... (muted while the view is multiview)`; verify-strih item 4c green
  for both; the BenQ shows the Multiview and the vestibule the Program with sound. Run the rig harness
  with both connectors first on the new box.

## Router entry (moved from CLAUDE.md, issue 1552)

- imag HDMI Program OUT of Xorg → in-OBS vendored DRM-lease output (the forked OBS leases the HDMI connector via `xcb_randr_create_lease` and page-flips directly, no NDI hop/no presenter; module in libobs NOT a plugin — linux-genlock.yml is `ENABLE_PLUGINS=OFF`; X RandR name `HDMI-1` ≠ DRM connector `HDMI-A-1`; DEFAULT-OFF `~/.camera-box/drm-output.json`; the fsyntax-vs-real-headers net; M1=lease+solid-flip, M2=Program dma-buf scanout (both rig-verified), M4=lease-tolerant wrapper/seeder + drm_output facet + the ENABLE-flip/ORDER-MATTERS-rollback runbook; #1152; the selectable VIEW Program / built-in Multiview on strih-snv: the frontend-registered Multiview rendered into an sRGB texrender then raw-blitted like the Program, budget-gated by `obs_aux_sender_should_skip`, the OBS Tools switch persisted to `"view"`, a multiview view on imag = drm_output DRIFT, issue 1346; the second backend vk-direct = NVIDIA Vulkan direct display for the strih-snv BUILT-IN HDMI-0 (the NVIDIA X driver refuses the lease): `"backend":"vk-direct"` from the box fact `STRIH_HDMI_OUTPUT_BACKEND`, headers-only Vulkan + a dlopen loader, GL memory-object + semaphore interop, the output must have no X CRTC (-13 otherwise), the on-box rig harness `obs:tests/c/drm_output_vk_rig_harness.c`, issue 1346) → `.claude/rules/obs-drm-output.md` (auto-loads on its `paths:`)
