---
paths:
  - "scripts/capture-release.pin"
  - "scripts/lib/capture-release.sh"
  - "tests/python/test_capture_release_1599.py"
  - "scripts/lib/camera-box-parity-align.sh"
  - "scripts/lib/frame-probe-parity-align.sh"
  - ".github/workflows/ci.yml"
  - ".github/workflows/release.yml"
---

# camera-box + its measuring tools = a pinned vstack release (issue 1599, vstack issue 72)

vstack develops and builds the capture program (`cambox/` in its workspace). This repo pins, proves
and installs it. A capture bug is a vstack issue, never a change here.

- **One pin:** `scripts/capture-release.pin` (tag, commit, one sha256 per asset), read only through
  `scripts/lib/capture-release.sh`. No "latest", no other build, no fallback.
- **This repo holds no source of it:** `src/`, the benches and the program's own tests left with issue
  1599. `tests/` compares our files with the pinned crate (`vstack-pin.md`).
- **CI builds none of it:** ci.yml `build` / `windows-probe` fetch + prove the assets and publish them
  under the old artifact names (`camera-box-linux-amd64`, `probe-tools-linux-amd64`,
  `probe-tools-windows-amd64`), so the deploy, the E2E and setup-device find them by run as before.
- **The E2E builds nothing:** `[1/8]` and loopback-e2e.sh fetch the pinned probe tools into
  `target/release`. A release without one of `CAPTURE_PROBE_TOOLS`, or a camera program without the
  JPEG XS encoder, is refused.
- **Two versions, on purpose:** `vcapture --version` is vstack's (`1.9.16+ga596ba0dfb`); this repo's
  release, its tag and `mediabox-status` keep the root `Cargo.toml` version. Never compare the two.
- **Who grades the fleet:** the version gate's main pin, the two [0/8] aligns, `--candidate-pin` and the
  rig pin gate read the capture pin. No pin file, or an unreadable one, is UNKNOWN: refused.
- **Moving the pin:** tag, commit and the five sha256 from the release's `.sha256` files, in one commit;
  with the tag of the `camera-box` dev-dependency in the root `Cargo.toml` and, when the program changed
  one, `scripts/av-gate-bounds.env`; then a full-path E2E (the [0/8] align installs the candidate on the measured cameras), then merge.
- The Windows job checks out with `core.autocrlf false`: git-bash reads the pin and the lib.

## Deploying the pin to a camera

- `scripts/deploy-fleet.sh` with no `--binary` installs the artifact of the **main** head's ci.yml run, i.e. main's pin.
  While dev's pin is ahead of main (a release PR not merged yet) that is an OLDER vcapture: 21.12.2026 cam5 went
  1.9.19 -> 1.9.15 for ~3 min. Deploy dev's pin this way:
  `bash -c '. scripts/lib/capture-release.sh; capture_release_fetch "$PWD" linux "$1"' _ <dir>` then
  `CAMERA_SET=camN scripts/deploy-fleet.sh --binary <dir>/vcapture --no-relay`, and check the `version a -> b` line.
- **A camera whose `/api/config` has an `ndi` key goes back to `sdk` before a vcapture older than 1.9.43 is installed**
  (issue 1663): the older program refuses a settings file with that key. `PUT :8896/api/config` with
  `"ndi": {"library": "sdk"}`, for 1.9.45 also `"monitor_library": "sdk"`. Since 24.12.2026 cam3 sends NDI with our library
  (`/usr/lib/nstack/libnstack.so`, installed by hand; never put that file into this public repository) and cam5's monitor reads with it.
