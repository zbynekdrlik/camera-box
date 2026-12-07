---
paths:
  - "scripts/lib/nic-standard.sh"
  - "scripts/lib/dstack-pinned.sh"
  - "scripts/nic_standard_apply.py"
  - "scripts/dstack-nic-standard.pin"
  - "scripts/setup-device.sh"
  - "scripts/verify-device.sh"
  - "tests/python/*nic_standard*"
---

# dstack's ONE NIC standard on every camera-box Linux box (issue 1577, dstack#465)

Owner 20.11.2026: one NIC setting for every project ("nie ze co projekt to ine nastavenie"). camera-box
holds NO NIC value of its own. The values are dstack's `docs/nic-standard.json`; the grade is dstack's
`tools/linux/nic-standard-check.py`; both pinned in `scripts/dstack-nic-standard.pin` (tag, commit, the
two sha256). v10 (tag v0.6.253): EEE off and pause rx/tx off on EVERY wired NIC (`every_nic`, Linux).

## The pieces

- **Fetch + prove:** `nic_standard_ensure ROOT` fetches both files by the exact tag into
  `<root>/dstack-release/<tag>/` and proves the pinned sha256 (the shared `dstack_pinned_fetch` in
  `scripts/lib/dstack-pinned.sh`, also used by the leg filter). No fallback. The strih deploy stages them
  on dev1, so the box needs no network.
- **Install:** `nic_standard_install ROOT` writes the standard + checker (0644) under
  `/usr/local/lib/camera-box/nic-standard/`, the setter `scripts/nic_standard_apply.py` as
  `/usr/local/sbin/nic-standard-apply` (0755), and the udev add rule `70-nic-standard.rules`; it removes
  the retired EEE-only `70-obs-box-eee-off.rules`. Every write goes through `obs_box_write_if_changed`.
- **The setter** reads the INSTALLED standard and changes only a wired NIC that reads outside it
  (`--set-eee IF eee off`, `-A IF rx off tx off`); an in-standard NIC is never touched. A rule key it has
  no setter for exits 2 naming the key: a question for dstack, never a silent pass. `--dry-run` prints the
  plan, and a change on an UP link is flagged (a pause change renegotiates the link).
- **Where it runs:** the udev add rule (boot coldplug + every USB re-attach, before the link is up), the
  networkd-dispatcher hook (`nic_standard_hook_cmd '"$IFACE"'`), the OBS boxes' rc.local, and setup's
  immediate `nic_standard_apply_now` (dry run first, then the apply).
- **Grade:** `nic_standard_gather_snippet` (read-only, runs over ssh) + the pure `nic_standard_verdict`:
  OK only for the pinned files + the repo's setter + the byte-identical rule + dstack's checker exit 0
  (its FAIL lines are the detail, `|` mapped to `/`). OBS boxes: grader row `nic-standard` (verify-strih
  item 32, verify-imag (bb)). Camboxes: verify-device `(bd)`.

## A value change

A value change is a dstack change + a pin bump here (tag, commit, both sha256), never an edit of the lib
or the setter. Refresh the fixtures (`tests/fixtures/nic_standard_1577/`) from the new tag.

## Open with dstack (issue 1577)

- Atlantic (strih-snv, 10 GbE AQC113) and ixgbe (strih-pp) have no NIC entry: only `every_nic` decides
  their pause. The atlantic NIC reset for ~8 s on its first VLAN filter add (23.10.2026); apply with OBS
  stopped and read `nic-standard-apply --dry-run` first.
- Issue 1234 measured pause ON 8-14x better for cam5/6/7 behind the unmanaged QNAP aggregator.
  `every_nic` says off; the cambox change is its own commit so it can be held until dstack rules.

## Tests

`tests/python/test_nic_standard_apply_1577.py` (the setter on fake sysfs + ethtool),
`test_nic_standard_lib_1577.py` (fetch, install, gather, verdict under `set -euo pipefail`),
`test_verify_device_nic_standard_1577.py` (the real (bd) slice), the `nic-standard` rows in
`tests/obs_box_baseline_1357.rs`, the wiring anchors in `setup_imag_guards.rs` and
`setup_device_provisioner_hardening.rs`.

## Router entry

- dstack NIC standard → `.claude/rules/nic-standard.md`
