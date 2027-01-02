---
paths:
  - "scripts/capture-release.pin"
  - "scripts/lib/capture-release.sh"
  - "scripts/nstack-release.pin"
  - "scripts/lib/nstack-release.sh"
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

- **A camera of `scripts/mediabox-install-boxes.txt` installs the pin itself** (issue 1791, `mediabox-install`, every 15 min). To
  stop it there: `systemctl stop mediabox-install.timer`; what it did is in `/run/mediabox-install/last.json` and under
  `update` on `:8893`. A version you put there by hand that is not the pin of `candidate` is replaced by the pinned one. Putting
  the program itself on a camera the first time (then it follows its bundle, and a broken one is not taken or
  its former one, `mediabox-install.former`, does the run: `updater` in `last.json`): a `git archive HEAD scripts systemd` unpacked in `/run` there, then
  `bash scripts/mediabox-install-rows.sh self camN`.
  The intercom, the tally light, autofocus and shading's relay install themselves the same way with their own installers; one
  that is off or disabled waits. They never get a secret: a first install, a new WiFi password or the microphones' key still goes
  through their deploy script. The machine service comes last, out of the bundle itself, and is judged by its version and files
  alone; like every program it needs one version that was seen well there first. cam2's intercom gets only its files during TEST; the first run that finds it running judges it.

- `scripts/deploy-fleet.sh` with no `--binary` installs the artifact of the **main** head's ci.yml run, i.e. main's pin.
  While dev's pin is ahead of main (a release PR not merged yet) that is an OLDER vcapture: 21.12.2026 cam5 went
  1.9.19 -> 1.9.15 for ~3 min. Deploy dev's pin this way:
  `bash -c '. scripts/lib/capture-release.sh; capture_release_fetch "$PWD" linux "$1"' _ <dir>` then
  `CAMERA_SET=camN scripts/deploy-fleet.sh --binary <dir>/vcapture --no-relay`, and check the `version a -> b` line.
- **When vstack raises the version byte of the picture's datagram** (`VERSION` in `jxs_link.rs`, 1 so far), pin it in two releases:
  first the receivers that read both (vswitcher, streamer), then vcapture. The computers install at different hours, and a
  camera's link can read `ok` while the strih cannot decode it (issue 1791).
- **NDI output off (vcapture 2.1.0, issue 1599):** `PUT :8896/api/config` with `"ndi": {"output": false}` beside the keys that
  are there; the camera saves it, `/api/status` says `ndi_output: false`, and `verify-device` (h) then wants no NDI source on avahi.
  SNV cameras run so (owner 25.12.2026), after `[preview] ndi = false` is possible in shading 1.1.0; Poprad runs so too.
- **From vcapture 2.3.0 NDI is our own library and nothing else** (issue 1694): its file `/usr/lib/nstack/libnstack.so` lies there
  BEFORE the install (never put it into this public repository). `scripts/nstack-release.pin` names it; setup-device and the row
  `nstack` of mediabox-install fetch it with the computer's own key (`scripts/lib/nstack-release.sh`, issue 1791). A key nobody
  registered yet waits, its public half stands in `:8893` `update.last_run.programs.nstack.why`: airuleset registers it. Without it the camera goes on, but has no NDI and no
  operator picture over NDI; `/api/status` says why. `ndi.library` is read and ignored. Poprad has 1.9.x until its package of
  issue 1441: a vcapture older than 1.9.43 refuses a settings file with an `ndi` key.
