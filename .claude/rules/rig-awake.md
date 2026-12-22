---
paths:
  - "scripts/rig-awake.sh"
  - "systemd/*rig-awake*"
  - "scripts/lib/mediabox-status.sh"
  - "scripts/setup-*.sh"
  - "scripts/lib/obs-box-baseline*.sh"
  - "systemd/*cpu-latency*"
---

# No rig box sleeps or saves power (issue 1614)

## Router entry

No rig box sleeps or saves power: `rig-awake` on every box, live check

## The rule

Owner, 16.12.2026: nothing on any rig box may sleep or save energy (CPU, USB, PCIe, disk, network, audio)
without a concrete exception from the owner. A power limit, a "quiet" profile or an idle bound is never added
on our own.

- `scripts/rig-awake.sh` is the ONE place that switches it off and the ONE check (`apply` / `check`). It is
  installed with the machine service (`scripts/lib/mediabox-status.sh`), so setup-device, setup-strih and
  `mediabox-status-deploy.sh` all bring it, and `rig-awake.service` runs it at every boot.
- `rig-awake.service` is a unit of `mediabox-status`: a box that can sleep is `failed` there, a problem on
  `:8893/api/status`. The read-back of verify-device / verify-strih / the deploy runs `rig-awake check` live.
- A governor that reads `performance` proves NOTHING: on 16.12.2026 every camera had it, and cpu3 (capture)
  idled at 700 MHz in C6-C10. Read `scaling_min_freq`, `cpuidle/state*/disable`, the links.
- PCIe: read the link register, not `pcie_aspm/parameters/policy`. The cameras' BIOS keeps ASPM
  ("FADT indicates ASPM is unsupported, using BIOS configuration"): the policy cannot be written and the
  links save power all the same. `lspci` / `setpci` are not on the cameras; the script reads PCI config space.
- Every C-state is off except the plain halt C1 (owner, 16.12.2026: "normalne vzdy ked je moznost tak c-states v biose
  vypnem a nespekulujem!!"): a BIOS with C-states off leaves exactly that. C1E and deeper never come back because they are
  "only microseconds"; a hot box gets cooling, not a C-state. C1 off as well makes an idle thread busy-wait and take part
  of its core from the other thread: strih-snv's intercom had 7.7 / 6.3 bad seconds a minute against 4.0 / 3.0.

- **A driver may write its power control AFTER the boot run** (cam2 failed the boots of 17.12. and 20.12.2026: the sound
  driver sets `auto` at the end of its start, after its bind event). `apply` repeats up to 5 passes, and a late sound card
  restarts the unit through the udev rule. A failed `rig-awake.service` after a boot names the knob; look for its driver.
- **The N100 / N150 long-term power limit is at least 15 W** (vstack#97): the N150's firmware says 10 W and a loaded
  camera sat on it. Raised only; a higher limit and every other CPU stay as the firmware set them.

## The owner's exceptions (issue 1553, owner 18.12.2026)

- An exception lives ONLY as a box fact: `MEDIABOX_POWER_EXCEPTIONS=<word>` in `scripts/mediabox-boxes/<box>.env`,
  with the owner's date and reason in a comment above it. The words rig-awake knows are `POWER_EXCEPTIONS` in
  `scripts/mediabox_manifest.py`; a new word needs the owner's ruling, then both places.
- mediabox-status stages `/etc/rig-awake.conf` on every box (an empty one = no exception); rig-awake applies and
  checks from it. Today: stream-pp `amd-gpu-auto` (its APU shares 20 W; GPU forced high starved the CPU and the
  USB rig card missed packets, 9/9 rounds against 0/6 on auto). The CPU rules stay.
