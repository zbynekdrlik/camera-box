---
paths:
  - "scripts/lib/nic-standard.sh"
  - "scripts/lib/dstack-pinned.sh"
  - "scripts/dstack-nic-standard.pin"
  - "scripts/setup-device.sh"
  - "scripts/verify-device.sh"
  - "tests/python/*nic_standard*"
  - "tests/fixtures/nic_standard_1577/*"
---

# dstack's ONE NIC standard on every camera-box Linux box (issue 1577, dstack#465)

Owner 20.11.2026: one NIC setting for every project ("nie ze co projekt to ine nastavenie"). camera-box
holds NO NIC value and NO NIC setter of its own. The values are dstack's `docs/nic-standard.json`, the
setter is dstack's `tools/linux/nic-standard-apply.py`, the grade is dstack's
`tools/linux/nic-standard-check.py`; all three are pinned in `scripts/dstack-nic-standard.pin` (tag,
commit, version, three sha256). v11 (tag v0.6.254): EEE off and pause rx/tx off on every wired NIC
(`every_nic`, Linux), except a NIC named `--no-dante` keeps an AUTONEGOTIATED pause (a forced pause is
still turned off). The pause question of issue 1234 (cam5/6/7 behind the QNAP aggregator) was answered
by dstack with `--no-dante` (issuecomment-7469784221).

## The pieces

- **Fetch + prove:** `nic_standard_ensure ROOT` fetches the three files by the exact tag into
  `<root>/dstack-release/<tag>/` and proves the pinned sha256 (the shared `dstack_pinned_fetch` in
  `scripts/lib/dstack-pinned.sh`). No fallback. The strih deploy stages them on dev1 (the box needs no
  network); `deploy_genlock_fleet` tests mirror all three.
- **Install:** `nic_standard_install ROOT ROLE` (ROLE = `cambox` | `obs-box`, anything else rc 1 before
  a write) puts the three files (0644) in ONE folder, `/usr/local/lib/camera-box/nic-standard/` (the
  setter imports the checker from its own folder), the role's launcher `/usr/local/sbin/nic-standard-apply`
  (0755, `nic_standard_launcher_text ROLE`) and the udev add rule `70-nic-standard.rules`; it removes the
  retired `70-obs-box-eee-off.rules`. Every write goes through `obs_box_write_if_changed[_rendered]`.
- **The launcher** derives the `--no-dante` list at RUN time (`nic_standard_no_dante ROLE SYSROOT`,
  sysfs root `${NIC_STANDARD_SYS:-/sys}`) and execs
  `python3 -I nic-standard-apply.py --standard nic-standard.json --no-dante ... "$@"`. obs-box: no
  `--no-dante` (every OBS-box NIC may carry a Dante leg). cambox: every onboard port from the existing
  fact `cambox_lan_nics` (scripts/lib/cambox-dsync-unit.sh, every `enp*` with a device link; a cambox
  has no Dante leg). No onboard port found = no `--no-dante` (the strict standard).
- **Where it runs:** the udev add rule, the networkd-dispatcher hook and the OBS boxes' rc.local call the
  launcher with no interface (a whole-box run; `nic_standard_hook_cmd` prints `<launcher> || true`), and
  setup's `nic_standard_apply_now` runs `--dry-run` first (output prefixed `nic-standard (plan):`, a
  `WARN` line = an UP link may reset), then the apply. rc 2 (standard unreadable / refused) is fatal; any
  other non-zero is a WARNING, and the verify row FAILs it.
- **Grade:** `nic_standard_gather_snippet ROOT ROLE` (read-only, over ssh) + the pure
  `nic_standard_verdict`: OK only for the three pinned files, the launcher byte-identical to THIS role's
  render (an OBS-box launcher on a cambox FAILs), the byte-identical rule, and dstack's checker exit 0
  run with the SAME `--no-dante` list (one function, embedded by `declare -f` in both). OBS boxes: row
  `nic-standard` (verify-strih item 32, verify-imag (bb)). Camboxes: verify-device `(bd)`.

## What the setter changes beyond EEE + pause

dstack's setter also sets the per-chip `adapters` entries of every UP Realtek NIC with an entry (without
`--all` it skips a Realtek NIC that is down): rtl8168 (cambox onboard `r8169`, `10ec:8168`) ring /
coalesce / PCI power. Every `-A` / `-G` / `-C` / `--set-eee` may renegotiate or reset that link; the
`--dry-run` prints a `WARN` per such step. Read it on a cambox before the first apply (the cambox
carries NDI + intercom on that port).

The r8152 (rtl8156b, the strih USB NICs) is shared with our own setup:
- dstack's setter writes the `k` (no-LPM) flag into the RUNTIME `/sys/module/usbcore/parameters/quirks`
  (keeping the other entries) and runs `ethtool -C` only on an r8152 with no carrier, never on a running
  link.
- `strih-nic-driver.sh` keeps owning the boot-time `usbcore.quirks` (grub drop-in) and the r8152
  coalescing on a running link. Both keep each other's entries.

The checker can still FAIL an UP rtl8156b on coalesce until that setup has run, and it grades the
rtl8168 firmware, which nothing sets. Those FAILs are real deviations, never a reason to narrow the
grade.

setup-device STEP 14 installs `ethtool` before the immediate apply: the cambox image does not bake it in
and STEP 16's package line runs later, and dstack's setter reads every NIC through it.

## Known gaps

- A NetworkManager NIC gets no networkd-dispatcher call: only the udev add / boot / setup apply.
- Coldplug can run the launcher once per NIC in parallel (each a whole-box run); the setter only sets a
  value that reads outside the standard, so a second run is a no-op.
- The coldplug rename race (cambox): a run that reads sysfs while another onboard port still carries its
  kernel `ethN` name leaves that port out of `--no-dante`, so its pause is set off; once renamed it reads
  "pause off", which the checker accepts, and the QNAP backpressure is gone until the next boot or
  setup. The window is small (the initramfs usually renames first). A cambox launcher that finds no
  `enp*` port at all prints one stderr (journal) line saying every pause is set off.
- A `--no-dante` name that is not a wired NIC makes dstack's setter FAIL and set nothing: the launcher
  derives the names from sysfs, so this only happens when a port vanishes between the read and the run.

## A value change

A value change is a dstack change + a pin bump here (tag, commit, version, three sha256), never an edit
of the lib. Refresh the fixtures (`tests/fixtures/nic_standard_1577/`) from the new tag.

## Open with dstack (issue 1577)

- Atlantic (strih-snv, 10 GbE AQC113) and ixgbe (strih-pp) have no NIC entry: only `every_nic` decides
  their pause. The atlantic NIC reset for ~8 s on its first VLAN filter add (23.10.2026); apply with OBS
  stopped and read the dry run first.

## Gotcha: a lib's source guard must name the PRIVATE write helper

`if ! declare -F obs_box_write_if_changed` in a lib reads to the issue-1474 call check
(`test_obs_box_write_rendered_1474.py`) as a call with no `|| return`. Guard on `_obs_box_write_text`, like
strih-housekeeping.sh and strih-recordings-keep.sh.

## Tests

`tests/python/test_nic_standard_apply_1577.py` (dstack's pinned setter + checker on fake sysfs + a
stateful fake ethtool: the `--no-dante` contract), `test_nic_standard_lib_1577.py` (fetch, install per
role, launcher argv, gather, verdict, apply_now under `set -euo pipefail`),
`test_verify_device_nic_standard_1577.py` (the real (bd) slice), the `nic-standard` rows in
`tests/obs_box_baseline_1357.rs`, the wiring anchors in `setup_imag_guards.rs` and
`setup_device_provisioner_hardening.rs`.

## Router entry

- dstack NIC standard → `.claude/rules/nic-standard.md`
