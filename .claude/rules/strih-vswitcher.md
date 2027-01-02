---
paths:
  - "scripts/lib/strih-vswitcher.sh"
  - "scripts/strih-cutter.sh"
  - "scripts/vswitcher-release.pin"
  - "scripts/lib/strih-intercom-vswitcher.sh"
  - "scripts/intercom-vswitcher-release.pin"
  - "scripts/lib/strih-bkshading-picture.sh"
  - "scripts/vswitcher_rig_facts.py"
  - "scripts/lib/rig-mode-vswitcher.sh"
  - "scripts/mediabox-services/vswitcher.env"
  - "tests/python/test_strih_vswitcher_1656.py"
---

# vswitcher on a strih (issue 1656)

vswitcher (its own repository) cuts strih-snv for good since 25.12.2026 (issue 1676); OBS stays installed there as the
way back. Setup only puts it on the box (setup-strih step 16o installs, verify-strih item 51 grades): it never changes
which program cuts, and a new version runs only after `systemctl --user restart vswitcher-server vswitcher-tray vswitcher.target`.

- **OBS and vswitcher never run together**: both take the camera ports, the connector and the program's target.
  The engine and the outputs refuse to start while OBS runs or is switched on, and OBS refuses while it is
  switched off (`PUT /api/state` at `:8899`, kept over a reboot). The change is one
  command on the strih, `strih-cutter obs|vswitcher|status`, never a bare `systemctl stop`: it goes back to OBS when
  vswitcher does not come up, and turns the camera lamps (`strih-tally`) over.
- **The options come from the facts OBS uses.** A new camera or port is changed there, not in `engine.env`; the
  next setup run overwrites the file. vswitcher's own settings live in `~/.local/state/vswitcher`, which no
  script of ours touches.
- **dtray expects the Dante device of the program that cuts** (`dtray_expected_devices`): a box whose facts name a
  `*-vswitcher` device does not expect its `*-obs`. With `strih-cutter obs` as the way back the tray misses vswitcher.
- **vswitcher alone deletes old recordings (issue 1732, owner 28. and 29.12.2026):** below `STRIH_RECORDINGS_KEEP_FREE_GB` free
  on `/srv/_REC`, at any hour, also while it records: the oldest first, whatever service it is of, and no more than
  needed. `none` = nothing is ever deleted. `recorder.disk` of `/api/v1/state` says what may go. Do not add a second
  program that deletes there; our nightly rule of issues 1565 and 1726 is gone. While OBS cuts, nothing deletes.
- **Moving the pin:** tag, commit and the archive's sha256 in `scripts/vswitcher-release.pin`. When the release
  has a new unit, add it to `VSWITCHER_UNITS`; read its INSTALL.md for new options.
- **The page and its icon run always, also while OBS cuts** (`VSWITCHER_ALWAYS`); a 502 is a fault. "On" pressed in
  the page starts `vswitcher.target`, so `strih-cutter obs` disables the parts too: next to OBS the target is empty.
- **While OBS is switched off the dev1 watchdogs leave it alone:** `fetch_bundle_json` refuses facts with
  `obs_switch` = `off`, and a watchdog that asks OBS itself calls `obs_switched_off` first. obs-liveness then judges
  vswitcher by `:8780/api/status`: `bad` is paged, and no answer only after it was seen on (OBS may be off with
  nobody cutting). verify-strih does the same once `vswitcher.target` is enabled (`strih_vswitcher_cuts`),
  and fails a camera of `STRIH_CAMERAS` that `/api/v1/cameras` does not call `ok`.
- **The intercom changes over too (issue 1658).** From v1.9.78 on its hub has the phones' picture from vswitcher only,
  before that from OBS only, so two pinned hubs lie on the strih and `strih-cutter` chooses with one drop-in
  (`60-vswitcher.conf`). A hub that does not run with vswitcher gives way to the one of OBS. An intercom release
  for vswitcher moves `scripts/intercom-vswitcher-release.pin`, not `intercom-release.pin`.
- **shading's `bkshading-picture` (issue 1660) is always on and waits for vswitcher.** It and the shading service speak
  only with their own release: when shading's own deploy of the service is ahead of our pin, it brings the program too.
  A shading pin of v0.2.55 or newer also needs `SHADING_PICTURE_LINUX_AMD64_SHA256`; without it nothing is installed.
- **The release test runs at dcontroller** (`release-test-gate.md`). After a change over, both ways, look at stream-snv's hidden
  source `Zaloha kamera`: it hung on the wrong NDI port with a vswitcher before 0.12.5.
- **TEST, EVENT and the event contract ask the strih who cuts** (issue 1676, `scripts/lib/rig-mode-vswitcher.sh`): with
  vswitcher on, the OBS steps of the strih fall away and `scripts/vswitcher_rig_facts.py` reads its API instead. The
  QR check then looks at the program that stream-snv receives. A strih that does not answer is treated as an OBS one
  and fails by name.
- **NDI in vswitcher comes through our own library** (issue 1669, vswitcher 1.1.0): `VSWITCHER_NDI=nstack` in `engine.env`,
  the private `/usr/lib/nstack/libnstack.so` of `scripts/nstack-release.pin` (setup-strih step 8, then it updates itself), and `ndi.adapters.allowed = [STRIH_IP]` in both
  NDI configs. OBS reads the user's one too, from its next start. The way back: take the line out, restart
  `vswitcher.target`. What vswitcher sends still goes through `/usr/lib/ndi`.

## The page in a window, the mode of a screen (issue 1760)

- `STRIH_VSWITCHER_PAGE_WINDOW=yes` (strih-pp only) adds `vswitcher-page-app.service` to the windows of step 16d. On 30.12.2026 vswitcher
  started it there by hand as a TRANSIENT unit of the same name, which hides the installed file: `systemctl --user stop` it before the first install.
- With that window the native one (`vswitcher-view.service`) stays disabled: `strih-cutter vswitcher` leaves it out, the grade fails on it.
- `STRIH_VSWITCHER_SCREEN_MODES` is for a screen behind a converter that loses the signal in its own mode.
- The sound of the vestibule TV is never delayed to fit the picture (owner 14.10.2026): the hall is heard there too.
