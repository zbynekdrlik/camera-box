---
paths:
  - "scripts/lib/obs-box-baseline.sh"
  - "scripts/lib/obs-box-kiosk.sh"
  - "scripts/lib/obs-box-baseline-verify.sh"
  - "scripts/lib/obs-box-background.sh"
  - "scripts/lib/obs-box-coredump.sh"
  - "scripts/background-load-bench.sh"
  - "scripts/background_load_decision.py"
  - "scripts/lib/rig-timezone.sh"
  - "scripts/setup-imag.sh"
  - "scripts/setup-strih.sh"
  - "scripts/verify-imag.sh"
  - "scripts/verify-strih.sh"
  - "scripts/strih-obs-start.sh"
  - "tests/obs_box_baseline_1357.rs"
  - "tests/obs_box_brightness_1357.rs"
  - "tests/obs_box_cpu_latency_1357.rs"
  - "scripts/obs-box-cpu-latency-hold.sh"
  - "systemd/obs-box-cpu-latency.service"
---

# The shared OBS-box appliance baseline (issue 1357 scope A)

**Owner rulings (ticket comments 5793367455 + 5793384168):** the imag notebook's provisioning is
the reference starting position. Every Linux OBS box (imag, strih-snv, a future replacement) is the
SAME OBS-only appliance: lightdm autologin into **openbox on plain Xorg** (no GNOME Shell, no
Wayland/XWayland), the low-latency kernel, the de-jitter masks, max-performance persistence, the
power envelope. A difference between boxes is a defect, not a per-box feature.

**Issue 1466 (the gradual move to XFCE):** the kiosk SESSION is `obs_box_kiosk`'s 4th argument
(default openbox; setup-strih passes the box fact `STRIH_DESKTOP`, imag passes none). An xfce box also
installs `xfce4 --no-install-recommends` and autologins into `xfce`; openbox stays installed. The
grader's `autologin` key reads the same session, `obs_box_baseline_gather_snippet`'s 4th argument.
Details: `.claude/rules/obs-box-xfce.md`.

The full text of this rule is in `.claude/rules-reference/obs-box-baseline.md`, which is not loaded automatically: before you change this area, grep that file for the topic, or take the line number from the index, and read that section there.

## Index of the full text (line number: section)

- 17: Where it lives
- 35: Conventions (keep them when adding an item)
  - 37: Bodies moved VERBATIM, column-0.
  - 40: Box facts are arguments, never imag literals.
  - 44: The power-envelope tool + unit names stay `imag-power-envelope*` on every box.
  - 47: rtprio stays OFF on every box
  - 54: The dpkg lock wait is the FIRST action of every provisioning run.
  - 61: Every list refresh is `obs_box_apt_update`, never a bare `apt-get update`
  - 68: **Adding an item** = a function in the right half + a call in BOTH setup scripts (imag in the step that owns it, strih inside step 11 in…
  - 71: Autostart CONTENT stays per box
- 75: python3-websocket (kiosk package install, issue 1361)
- 85: The panel-brightness keys (kiosk facet, issue 1357)
  - 91: `/usr/local/bin/obs-box-brightness up|down` (root 0755): the first sysfs backlight, a tenth of `max_brightness` per step (at least 1)…
  - 94: `/etc/udev/rules.d/90-obs-box-backlight.rules`: `chgrp video` + `chmod g+w` on every backlight node at `add`, then `udevadm control…
  - 97: The desktop user in group `video` (`usermod -aG`).
  - 98: The two `XF86MonBrightnessUp/Down` keybinds in `~/.config/openbox/rc.xml`.
  - 100: Rules for the facet:
  - 102: The helper and the rule text are the live strih-snv files byte-for-byte
  - 105: rc.xml is MERGED, never replaced.
  - 123: Every file goes through `obs_box_write_if_changed[_rendered]`
  - 126: **Grader row `brightness`** (after `kiosk`, before `autostart`).
  - 138: **Re-runs stay quiet.** `obs_box_brightness_keys` reloads and re-triggers udev only when the rule text changed, and runs `usermod` only…
  - 141: `x="$(cmd; printf x)"` (the keep-trailing-newlines trick) hides cmd's failure
  - 146: A renderer goes through `obs_box_write_if_changed_rendered DEST MODE OWNER LABEL CMD [ARGS...]`, never a pipe into the stdin form
  - 156: `obs_box_write_if_changed` details:
- 161: lightdm waits for every display GPU (kiosk facet, issue 1454)
  - 170: `obs_box_kiosk` runs `obs_box_gpu_ready_install`: `/usr/local/sbin/obs-box-gpu-ready-wait` (0755) and…
  - 173: The waiter: every PCI display-class device (sysfs class `0x03*`) needs a DRM card whose udev record is finished (`USEC_INITIALIZED`; the…
  - 181: Rejected: `AutoAddGPU false` alone (no abort, but a late iGPU never joins and the panel stays black); amdgpu in the initramfs (narrows the…
  - 183: Grader row `kiosk` also needs `gpu_wait=1` (both files byte-identical to the renderers, embedded by `declare -f`) and `x_core=0`: the…
  - 188: Tests: `tests/python/test_obs_box_gpu_ready_1454.py` (the waiter against a fake sysfs + udevadm: ready, late card, card udev has not…
- 193: lightdm waits for dsync's placed boot date (kiosk facet, issue 1483)
  - 199: The OBS-box dsync unit (`strih_dantesync_unit_text`) is `Type=notify` + `NotifyAccess=main` + `TimeoutStartSec=120`, the lines of dsync's…
  - 202: `obs_box_kiosk` runs `obs_box_dsync_ready_install` right after the GPU wait…
  - 207: A `systemctl restart dsync` now returns only after READY (at most ~30 s after the loop starts), so setup-strih step 2's restart of a…
  - 211: Never the notify unit over a dsync below 1.30
  - 216: The worst case is a 120 s black boot, not 30 s.
  - 221: **imag** gets the drop-in through `obs_box_kiosk`, but setup-imag writes its own dsync unit, still `Type=simple`: there the drop-in only…
  - 224: Grader row `kiosk` also needs `dsync_ready=1` (the drop-in byte-identical to its renderer).
  - 225: Tests: `tests/python/test_dsync_ready_boot_order_1483.py`, the `dsync_ready` rows in `tests/obs_box_baseline_1357.rs`, the 1361 golden's…
  - 227: Read-back (supervisor, a cold boot after a day off): `journalctl -b -u dsync` shows `[READY] the wall is placed` before lightdm starts, and…
- 230: The iGPU panel sink on the modesetting DDX (item `obs_box_igpu_sink_modesetting`, grader row `igpu-sink`, issue 1418)
  - 238: DEAD END, do not retry: an xorg.conf.d OutputClass does not move the sink.
  - 244: What works: remove the DDX package.
    - 251: **Install, in TWO places** (the functions live in the kiosk half; the system half is at its line budget): - `obs_box_kiosk`'s package…
    - 271: **Grader row `igpu-sink`** (right after `gpu`): on a dGPU box it is OK only when `obs_box_pkg_status` of `obs_box_amdgpu_ddx_package` reads…
    - 278: **Tests:** `tests/python/test_obs_box_igpu_sink_1418.py` runs the real remover with `dpkg-query` / `apt-get` shadowed by functions (none /…
    - 283: **Live (supervisor):** strih-snv was fixed by hand on 12.10.2026 (packages removed, the OutputClass file left).
- 291: Swap (item `obs_box_swap`, grader row `swap`, issue 1428)
- 309: A crashing OBS never freezes its box (item `obs_box_coredump_bound`, grader row `coredump`, issue 1441)
  - 315: **The bound:** `/etc/systemd/coredump.conf.d/90-obs-box-coredump.conf` = `ProcessSizeMax` + `ExternalSizeMax` = `obs_box_coredump_size_max`…
  - 317: Why it works (systemd v255/v258 `coredump.c`, `save_external_coredump`):
  - 321: **What is lost:** the stack trace of a core bigger than the cap (the trace needs the core on disk, coredump.conf(5)).
  - 326: imag's issue-882 core capture still holds under the cap.
  - 331: A FAILing row can be a foreign drop-in
  - 333: **No restart:** systemd-coredump runs `parse_config()` (coredump.conf + coredump.conf.d) at every invocation, one per crash.
  - 335: **Install:** `scripts/lib/obs-box-coredump.sh` (sourced by the system half, its line budget), through `obs_box_write_if_changed_rendered`…
  - 338: **Grader row `coredump`** (last): the drop-in byte-identical to its renderer (`coredump_dropin`) AND the EFFECTIVE values…
  - 343: Tests: `tests/python/test_obs_box_coredump_1441.py`, the `coredump` rows in `tests/obs_box_baseline_1357.rs`.
- 345: Background work off the OBS cores (item `obs_box_background_slice`, grader row `background`, issue 1387)
  - 353: **The slice:** `rig-background.slice`, `AllowedCPUs` = online CPUs minus `/etc/<BOX>-isolated-cpus.conf`, always derived…
  - 362: **Install:** `scripts/lib/obs-box-background.sh`, sourced by the baseline (the system half is at its line budget), called on the…
  - 366: fbagent is the fleet-backup project's unit: a drop-in only
  - 371: **The decode:** `LOWPRIO_SNIPPET` (and its byte-pinned twin in `missing-slot-pixels.sh`) ends with `LP="sudo -n…
  - 379: **The decode's budget:** `decode_workers` follows `available_parallelism`, which reads the cpuset, so the decode runs 2 workers on…
  - 385: **Kernel facts:** - `memory.high` reclaims and throttles only this cgroup and never OOM-kills, hence no `MemoryMax`: a full backup's page…
  - 394: **Who lives on the fence:** `intercom-hub` and `dantesync` are outside the slice (system.slice, weight 100 against 1; `hub-mix` is…
  - 396: **Grader row `background`** (after `rtprio`), pure `obs_box_background_grade`, fail-closed: slice loaded and enabled with the derived CPUs…
  - 402: **Bench:** `scripts/background-load-bench.sh` (`--plan` default; `--facts` = one read-only ssh read of SMT pairs, IRQs, realtime threads…
  - 410: **Tests:** `tests/python/test_obs_box_background_1387.py` (stubs + moved paths, the real installer, runner and gather), the `background`…
- 413: dstack's NIC standard on every wired NIC (row `nic-standard`, issue 1577)
- 423: The rig time zone (item `obs_box_timezone`, grader row `timezone`, issue 1415)
- 454: The CPU idle wake-up latency bound (item `obs_box_cpu_latency`, grader row `cstate`)
  - 460: Mechanism = a PM QoS request, never a C-state index.
  - 469: The bound is ONE baseline value
  - 471: **Write format trap.** The kernel reads a write of EXACTLY 4 bytes as a raw binary s32, and any other length as a hex number.
  - 475: **Install:** `obs_box_cpu_latency FETCH`, after `obs_box_maxperf_persistence` in BOTH setup scripts (imag step 26 with…
  - 482: `Type=notify` + `NotifyAccess=all`.
  - 488: First install under errexit.
  - 492: **Unit hardening:** `DevicePolicy=closed` + `DeviceAllow=/dev/cpu_dma_latency w`, `CapabilityBoundingSet=` (root owns the 0600 device, no…
  - 496: imag acceptance (supervisor).
  - 500: Grader row `cstate` (after `perf`).
- 516: Tests + the equivalence net
- 527: The grader is the shared contract
- 537: Per-box power facts
- 553: strih-snv conversion (supervisor runbook)
  - 555: Stop OBS (`strih-obs-stop.sh`), then run `setup-strih.sh` from a checkout (it copies the power-envelope tools from the repo).
  - 560: Reboot once: the kernel, PRIME nvidia-primary and the lightdm -> openbox Xorg session all take effect together.
  - 565: Run `verify-strih.sh`: every `(baseline:*)` row must be PASS, including `rtprio` (setup-strih removed the leftover grant; the reviewer…
  - 568: Live conversion results (strih-snv, 23.9.2026, first kiosk boot on 7.0.0-31 + `preempt=full`):
  - 570: Every `(baseline:*)` row and the then-separate item 33 (rtprio-off, now the baseline `rtprio` row) PASS; OBS on the RTX via NVIDIA-primary…
  - 572: power-profiles-daemon 0.30 resets every core's governor to `powersave` when it starts
  - 575: The kiosk's service-disable list turned **bluetooth** off, which dropped the operator's Bluetooth mouse.
  - 579: The lowlatency config meta must be installed at the INSTALLED generic-hwe version (an unpinned install pulled a newer HWE image and…
  - 581: MV projector on Xorg: iconified (`WM_STATE Iconic`) keeps `rendered_fps=30` (GNOME/XWayland fell to 7 fps), and a 40-step drag-resize keeps…
  - 585: verify item 6 (dantesync offset) can FAIL `unstable` on the fleet NTP master: its upstream is an internet NTP server (`ntp_server`…
- 590: Router entry (moved from CLAUDE.md, issue 1552)

<!-- rules-split e502111e 1a3a144d 0344b304 960de973 9ce6bc9e 58cdd3d2 520f65aa cdf19e99 c6224369 b0f25310 91750f02 87563ecc 253e2052 a8041c0b 6a84e407 b71f0583 3b7841b9 4906acc8 8e1ddf51 80bd202e 04018102 5fb458e9 7636bfed 1f732d4f 81b277aa ca4018d4 ff9b7026 7bf4698d -->

## Newest sections, in full

## The CPU idle wake-up latency bound (item `obs_box_cpu_latency`, grader row `cstate`)

[… the earlier parts of this section are in the reference file]

- **imag acceptance (supervisor).** imag runs intel_idle, where 150 us also keeps out C6/C8/C10
  (dev1, the same Intel family, lists C6 at 195 us). Idle cores then sit in C1E: more idle power
  inside the imag PL1 envelope. Read the RAPL package power + TCPU and the power-envelope guard
  state before/after the first imag install.
- **Grader row `cstate` (after `perf`).** It runs unprivileged, and the device is root-only 0600,
  so it grades the unit AND the kernel effect.
  - The unit must be `enabled` + `active`, and its `Environment=` bound (read via
    `systemctl show -p Environment`) must equal the baseline constant.
  - At least one cpuidle state must be readable.
  - The summed `usage` of every state whose `latency` exceeds the bound must not advance over a
    1 s sample (`cstate_deep_delta=0`).
  - `/sys/.../cpu0/power/pm_qos_resume_latency_us` is NOT this aggregate; it is the per-device
    resume latency, so never grade it.
  - The deepest state stays LISTED and enabled while the bound is held (the governor just skips it),
    so "deepest enabled state <= bound" would FAIL a healthy box.
  - dev1 (no holder) reads ~1400 deep entries per second, so the signal discriminates.
  - The gather's `_cs_root` path and its single `sleep 1` line are the test seams:
    `tests/obs_box_cpu_latency_1357.rs` rewrites the path to a fixture tree and swaps the sleep
    for a counter write, so it never races the gather's timing.

## Tests + the equivalence net

The imag content guards (`setup_imag_guards.rs`, `setup_imag_maxperf_791.rs`, ...) read
setup-imag.sh PLUS the baseline libs; box-literal anchors are the `${BOX}` forms plus an anchor that
setup-imag passes `imag`. The equivalence proof used on the move: extract every generated heredoc
from the pre-move setup-imag.sh and from the libs rendered with `BOX=imag`, and diff them (only two
comment lines differ). Re-run it for any further move. Before trusting a moved anchor, run the
occurrence-count sweep (old vs new) AND an order-preservation check over each test's `.find` pairs
(a first-occurrence anchor can move into a lib and flip an ordering assertion — the two issue-504
kiosk tests are scoped to `obs_box_kiosk` for exactly that reason).

## The grader is the shared contract

verify-imag check `(bb)` and verify-strih item 32 run the SAME `obs_box_baseline_verdict`, so a
row that passes on one box means the same thing on the other. It grades what the baseline WRITES,
not only what it says it did: the rc.local NIC-standard hook, the apt kernel holds (a generic kernel package
+ `lowlatency-kernel`), the iGPU max-frequency pin unit on an iGPU-only box, OBS
`ProcessPriority=High` in global.ini, every `obs_box_dejitter_user_units` member masked for the
desktop user (a `--user` mask silently no-ops when the user bus is down, which is exactly why it is
graded), and lightdm + openbox installed.

## Per-box power facts

- imag: PL1 `${IMAG_PL1_W:-45}`, guard step-down 25 W (the historic iGPU values).
- strih-snv: PL1 = `strih_lx_pl1_watts <firmware µW>` = max(55 W spec base, the firmware's own
  package-0 long_term constraint read at provisioning through the envelope's identity gather). The
  issue-1357 review read **80 W** live on strih-snv (23.9.2026). The envelope reads and pins the
  **MMIO** zone only (`intel-rapl-mmio:*`; the MSR zone is ALSO named `package-0` and can differ), so
  strih keeps whatever the MMIO package-0 long_term reads -- 80 W if that is where the review's number
  came from; the step-11 echo prints `firmware <uW>`, confirm it at the conversion. Pinning the 55 W
  spec base under the firmware would cut the cutter's sustained power by a third (the imag 25 W-clamp
  starvation class). A RE-RUN reads back our own pin, or the guard's step-down on a hot box, so a
  stepped-down read (guard state `stepped`) is discarded and the `IMAG_PL1_W` already baked into
  `imag-power-envelope.service` (`strih_lx_baked_pl1_watts`) is a floor too. The guard step-down is
  `strih_lx_pl1_stepdown_watts` (45 W), passed as `obs_box_power_envelope`'s third argument.
  Overrides: `STRIH_LX_PL1_W`, `STRIH_LX_PL1_STEPDOWN_W`.

## strih-snv conversion (supervisor runbook)

1. Stop OBS (`strih-obs-stop.sh`), then run `setup-strih.sh` from a checkout (it copies the
   power-envelope tools from the repo). The kiosk item purges GNOME and switches the display manager
   to lightdm, so the running GNOME session will not survive it — never re-run it expecting the
   GNOME desktop to keep working; reboot right after it finishes. Its final step only REPORTS the
   verify while `strih_lx_reboot_pending` (lowlatency drop-in present, no running `preempt=full`).
2. Reboot once: the kernel, PRIME nvidia-primary and the lightdm -> openbox Xorg session all take
   effect together. The lowlatency config meta is pinned to the installed generic-hwe version, so
   the boot stays on the running HWE kernel. Confirm `nvidia-smi` and `prime-select query` = nvidia after the boot. OBS starts from
   `~/.config/openbox/autostart` via `strih-obs.service`; the autostart pins both outputs to
   1920x1080@60 (`--auto` only as a fallback).
3. Run `verify-strih.sh`: every `(baseline:*)` row must be PASS, including `rtprio`
   (setup-strih removed the leftover grant; the reviewer found it still present on the box).

Live conversion results (strih-snv, 23.9.2026, first kiosk boot on 7.0.0-31 + `preempt=full`):

- Every `(baseline:*)` row and the then-separate item 33 (rtprio-off, now the baseline `rtprio` row) PASS; OBS on the RTX via NVIDIA-primary Xorg,
  program `avg_frame_ms` ~19-20 `lagged=0`, MV 30 fps.
- **power-profiles-daemon 0.30 resets every core's governor to `powersave` when it starts** -- the
  first kiosk boot came up powersave. The max-performance item now stops + masks it and the perf row
  FAILs while it is enabled; `<BOX>-maxperf.sh` writes `platform_profile` itself.
- The kiosk's service-disable list turned **bluetooth** off, which dropped the operator's Bluetooth
  mouse. `obs_box_kiosk ... keep-bluetooth` is the strih-snv box fact (imag keeps the plain call). A
  paired + trusted mouse that stays `Connected: no` with the adapter powered is asleep / on another
  Easy-Switch channel -- a click reconnects it; nothing on the box side to fix.
- The lowlatency config meta must be installed at the INSTALLED generic-hwe version (an unpinned
  install pulled a newer HWE image and conflicted); `obs_box_lowlatency_kernel` pins it.
- MV projector on Xorg: iconified (`WM_STATE Iconic`) keeps `rendered_fps=30` (GNOME/XWayland fell to
  7 fps), and a 40-step drag-resize keeps program `lagged=0`. The `strih-mv-host` helper and the
  vendored child-host projector (both XWayland + PRIME workarounds) are retired on this baseline
  (issue 1357): the stock toplevel projector runs on every box.
- verify item 6 (dantesync offset) can FAIL `unstable` on the fleet NTP master: its upstream is an
  internet NTP server (`ntp_server` 162.159.200.1), so the spread tracks WAN jitter (dev1 saw ping
  mdev 1.6 ms to the same server at the same time). The PTP lock (`mode=LOCK`) is the fleet signal;
  compare against dev1's ping jitter to the upstream before treating it as a box regression.

## Router entry (moved from CLAUDE.md, issue 1552)

- The ONE shared OBS-box appliance baseline (issue 1357: imag's box-level provisioning moved verbatim into `scripts/lib/obs-box-baseline.sh` + `obs-box-kiosk.sh`, run by BOTH setup-imag.sh and setup-strih.sh with per-box facts as arguments -- openbox on plain Xorg, preempt=full, de-jitter, maxperf, power envelope, the PM QoS CPU idle wake-up latency bound (150 us holder unit, grader row `cstate` = unit + no deeper C-state entered in a 1 s sample); ONE grader `obs-box-baseline-verify.sh` for verify-imag/verify-strih; rtprio stays OFF; the strih-snv conversion runbook) → `.claude/rules/obs-box-baseline.md` (auto-loads on its `paths:`)
