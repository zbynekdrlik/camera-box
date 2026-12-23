---
paths:
  - "scripts/lib/strih-vswitcher.sh"
  - "scripts/vswitcher-release.pin"
  - "scripts/mediabox-services/vswitcher.env"
  - "tests/python/test_strih_vswitcher_1656.py"
---

# vswitcher on a strih (issue 1656)

vswitcher (its own repository) takes over from OBS. The first part only puts it on the box: setup-strih step 16o
installs, verify-strih item 51 grades, nothing is enabled or started.

- **OBS and vswitcher never run together**: both take the camera ports, the connector and the program's target.
  Starting `vswitcher.target` by hand on a strih where OBS runs disturbs the picture.
- **The options come from the facts OBS uses.** A new camera or port is changed there, not in `engine.env`; the
  next setup run overwrites the file. vswitcher's own settings live in `~/.local/state/vswitcher`, which no
  script of ours touches.
- **dtray does not expect the `*-vswitcher` Dante device** (`dtray_expected_devices`), because it does not run
  while OBS cuts. When vswitcher becomes the program that cuts, that exception goes.
- **Moving the pin:** tag, commit and the archive's sha256 in `scripts/vswitcher-release.pin`. When the release
  has a new unit, add it to `VSWITCHER_UNITS`; read its INSTALL.md for new options.
- The page answers 502 while `vswitcher-server` does not run. That is a NOTE in verify-strih, not a fault.
