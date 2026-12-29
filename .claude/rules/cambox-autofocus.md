---
paths:
  - "scripts/autofocus-release.pin"
  - "scripts/cambox-autofocus-deploy.sh"
  - "scripts/lib/cambox-autofocus.sh"
  - "tests/python/test_cambox_autofocus_1634.py"
---

# autofocus on a camera box = a pinned release (issue 1634)

The project `zbynekdrlik/autofocus` owns the program, its unit and its tests. camera-box pins, installs and
checks it. No autofocus code here.

- **The pin** `scripts/autofocus-release.pin`: tag, commit, the sha256 of the two release assets, and
  `AUTOFOCUS_CAMERAS`, the cameras that carry it (all seven since 27.12.2026), and `AUTOFOCUS_RELAYS`: the shading relay of cam1, cam3 and cam4 runs on
  the Orange camN-shading, so each gets the drop-in `relay.conf` with `--relay`. Another version or camera = a pin edit.
- **A new release:** move tag + commit + sha256 (`gh release view <tag> -R zbynekdrlik/autofocus --json assets`),
  commit, then `scripts/cambox-autofocus-deploy.sh --apply --box cam5`. It takes the rig lease of the venue's
  cameras and refuses while strih or stream records or streams.
- **The open microphones (issue 1725):** `AUTOFOCUS_MICROPHONES` (SNV: cam2, cam3, cam5) hear them from fohmixer's hub. Such a
  camera needs the key file and the drop-in `fohmixer.conf`; the deploy writes both when it gets `AUTOFOCUS_FOHMIXER_KEY` (through
  `airuleset.py secret exec`) and `AUTOFOCUS_FOHMIXER` (the address, fohmixer gives it, never in this public repository). Without
  them it leaves what is there, and verify-device fails a camera that has none (a rebuilt one).
- **Stop before the swap.** Replacing the running binary leaves the old file deleted but open, and `/` refuses
  to go back to ro (20.12.2026, ~2 min rw). The live program stops the service before its one rw window.
- **The switch belongs to the operator** (peaking button, its page, dcontroller). The deploy keeps it: the
  on/off is in the StateDirectory on the persistent partition (`cambox-state.sh`). A first install is off.
- setup-device `[autofocus]` installs it on a listed camera; verify-device `(bh)` grades bytes, unit, enabled,
  running and the version of `:8797/api/status`. The on/off is shown, never graded.

## Router entry

- autofocus on a cambox = a pinned release of `zbynekdrlik/autofocus` (issue 1634) → `.claude/rules/cambox-autofocus.md`
