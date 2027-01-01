---
paths:
  - "scripts/lib/obs-box-gpu-perf.sh"
  - "scripts/strih-obs-start.sh"
  - "tests/python/test_obs_box_gpu_perf_1569.py"
---

# The OBS-box GPU at P0 under OBS load (issue 1569)

5.12.2026 ROZHODNUTÉ: the NVIDIA GPU of every Linux OBS box runs at P0 under OBS load. The rule is no
SW Power Cap and no Thermal Slowdown. Before this, strih-snv read P2 at 1462 MHz and stream-snv P8 at
210 MHz, so the issue-1575 `[0/8]` GPU gate was RED.

**7.12.2026 ROZHODNUTÉ: the gate grades REAL throttling, never the P-state label.** A laptop driver keeps
P4 at low load with a high clock: strih-snv read P4 2107 of 3090 MHz at ~25 % and took P0 by itself at
~30 % (measured 10:06, OBS lagged=0). So under load (util >= 10 %) the row FAILs an active throttle reason
or a graphics clock below half of the GPU's own max (`GPU_MIN_CLOCK_FRACTION`, the read carries
`clocks.max.gr`); 5.12 was 780 of 3105 MHz. A row without the max clock under load is UNKNOWN. A
literal-P0 rule failed a healthy box and stopped the release with nothing wrong.
**Why nvidia-powerd was there:** it ships enabled inside `nvidia-kernel-common-*`, pulled with the driver;
setup never decided about it until step 11d. Any unit a driver package enables is ours to keep or mask.

The lib is `scripts/lib/obs-box-gpu-perf.sh`, sourced by strih-provision.sh. It is used in three places:
- setup-strih step 11d `obs_box_gpu_perf_install`;
- verify-strih item 32b `obs_box_gpu_perf_grade_report`;
- the launcher `strih-obs-start.sh`.

## What it sets and where each setting lives

- **PowerMizer = 1, Prefer Maximum Performance.** This is an NV-CONTROL attribute of the RUNNING X
  server, so it is lost whenever X ends. Three things set it:
  - The desktop's session start (`strih_session_start_text`), before it starts any program. Since 1.1.2027: a box
    that runs vswitcher or streamer never starts OBS, and strih-pp read 2 after its restart.
  - `/usr/local/bin/obs-box-gpu-perf` (user side) at every OBS start. The launcher calls it under
    `timeout 30`, and the script runs each `nvidia-settings` call under `timeout 10`, so a hung X never
    holds the launch.
  - The install, at once, on a running `:0`, through `strih_kiosk_x_run`. So a setup run needs no OBS
    or X restart.
- **AllowVRR = 0** (issue 1783, 1.1.2027), by the same script. strih-snv's panel is on the NVIDIA card since the
  BIOS step, and with the driver's default its refresh followed the program. Not in the X config: a MetaModes line
  the driver refuses stops X at its start.
- **The boot unit `obs-box-gpu-boot.service`** (root) does four things:
  - `nvidia-smi -pm 1`;
  - `nvidia-smi -cc 1`, the CUDA clocks override. A refusal is only a WARN: not every GPU or driver
    accepts it, and its effect on the CUDA/NVENC P2 hold is not yet measured live;
  - `nvidia-smi -lgc <2/3 of the max>,<max>` (issue 1665, 24.12.2026): the laptop driver lowers the clock by the load,
    PowerMizer or not. strih-snv ran 1267-1777 of 3090 MHz at 27 % with no throttle reason and failed the gate; with
    the bound 2475-2542 MHz for 0.8 W more. A WARN when refused. Undo: `nvidia-smi -rgc`;
  - raises the asus-armoury `nv_dynamic_boost` / `nv_tgp` firmware attributes to their max.

  Exit 2 (a firmware write that did not take) is never retried. Other failures are retried at most 5
  times in 15 min, never in an endless loop.
- **nvidia-powerd** is masked. That is the main's design. A live A/B read of `power.limit` around the
  mask is still owed.
- **The driver is held.** Every installed driver package gets `apt-mark hold`, and an
  Unattended-Upgrade blacklist covers `linux-{modules,objects,signatures}-nvidia-` too. A driver pin
  bump therefore needs `--allow-change-held-packages`.

## Grading

Row `gpu-pstate` reuses `bundle_state_output.read_gpu` + `stream_output_verdict.grade_gpu`
(`GPU_MIN_CLOCK_FRACTION=0.5` of the max clock, load ≥ 10 %). The install row compares content AND mode (755 scripts, 644
unit). Measurements are one read per box, never a polling loop: a measurement must not load the box.

## Test gotcha

The `_user` helper installs first, and the install now applies PowerMizer to the fake X. So the
helper restores the world's `nvs.txt` before it runs the script under test. Without that, a "stuck at
2" test starts at 1 and passes for the wrong reason. The fakes check their arguments (`dpkg-query -W
-f` + the globs, the `nvidia-settings` attribute), so a wrong call fails instead of passing.

## Live apply (supervisor, no OBS restart)

1. Stage `scripts/` + `systemd/`.
2. Run `sudo bash -c 'set -- --box <box>; . scripts/setup-strih.sh; obs_box_gpu_perf_install'`.
3. Install `scripts/strih-obs-start.sh` to `/usr/local/bin`.
4. Read each of these once:
   - `nvidia-settings -q GPUPowerMizerMode` = 1;
   - `nvidia-smi --query-gpu=pstate,clocks.gr,clocks.mem,utilization.gpu,clocks_event_reasons.active`
     reads P0 / max mem / 0x0;
   - `journalctl -u obs-box-gpu-boot` shows whether `-cc` was accepted;
   - verify-strih's `(gpu-*)` rows pass.
