---
paths:
  - "scripts/cambox-intercom.sh"
  - "scripts/lib/cambox-intercom.sh"
  - "scripts/lib/cambox-intercom-switch.sh"
  - "scripts/lib/cambox-intercom-release.sh"
  - "scripts/cambox-intercom-*.pin"
  - "scripts/lib/rig-test-feed.sh"
  - "src/intercom_target.rs"
  - "tests/python/cambox_intercom_fakes_1566.py"
  - "tests/python/test_cambox_intercom*_1566.py"
---

# Which program is a cambox's intercom (issue 1566)

The intercom project (`zbynekdrlik/intercom`, its issue 55) owns the separate cambox intercom service:
code, tests, releases, config schema. camera-box only declares the mode, pins, installs, switches and
checks it. **No new intercom audio, VBAN or receiver code here.** The in-program intercom stays until the
service is proven over several events.

**Stage 1 (this code) changes nothing on a camera.** Every camera is `in-program`. `service` is refused
by setup and the CLI before any write, and verify FAILs on it, whatever is pinned.

## The declared mode

- `CAMERA_INTERCOM_MODES` in `scripts/camera-set.sh`: one line for EVERY camera, `in-program`,
  `service` or `off`. Read it only through `cambox_intercom_mode`.
- There is no default. One missing, unknown or duplicate line makes the WHOLE table invalid, for every
  camera. The environment can't change it. A new camera in `camera_resolve` needs its line too.
- `service` and `off` have `camera-box.service.d/intercom-mode.conf` (`CAMERA_BOX_INTERCOM=off`). On
  `in-program` that file must not exist.
- **How the drop-ins combine:** systemd sorts them by file name and the last assignment wins. Only
  `intercom-mode.conf` and the rig's `zz-rig-direct-intercom-off.conf` (issue 1482) may set the variable,
  both to `off`, so removing the rig's file leaves the declared mode.
  `CAMERA_BOX_INTERCOM_TARGET` is another variable. The switch refuses any other drop-in that sets it,
  and verify FAILs on it.

## Who holds the card and UDP 6980

- `owner_pid` in an ALSA status file is the TASK that opened the PCM, often a thread. Map it through
  `Tgid` in `/proc/<owner_pid>/status` and compare it with the unit's `MainPID`. **Never compare names.**
- The card is free only when EVERY playback and capture substream of card `HID` reads `closed`.
- "Owns it" means the port, and playback and capture both open, by that one process.
- `ss` must print its header, or an `ss` that failed would read as a free port.
- Anything unreadable or in an unknown format is a failure, never "free".
- **verify (bc)** reads a box that doesn't fit its mode 3 times, 3 s apart, and one fitting read passes.
  So a short gap (a playback self-heal re-open, the 2 s restart, a DNS wait that ends) passes, and
  (bc) FAILs when the in-program intercom is not steadily running, including while camera-box waits for
  the headset card or for DNS. Every read is reported. A mode it can't grade is read once.
- **A free read proves nothing while the service's unit is active or activating.** It holds neither
  during its 2 s retry wait and can take both again at any moment. Order: stop the unit, prove its process
  GONE (PID + start time, so a reused PID doesn't count), then check. To `service`, camera-box's
  old process must be gone and the new one running with `off` before the check.

## The switch program (`scripts/lib/cambox-intercom-switch.sh`)

One generator with two phases. The on-box steps are real functions, emitted with `declare -f`, so the
tests run what a camera runs.
- `live`: `scripts/cambox-intercom.sh --program camN` prints it. The CLI never contacts a camera. Run it
  off air in an agreed window: when the value changes, camera-box restarts and the picture drops.
- `provision`: setup-device STEP 7 runs it in setup's own rw window. It only writes files and
  enables/disables; the next boot takes it. Setup refuses when the intercom service runs on the box.

The live order is in that file's header: checks, the service down and gone, ONE rw window (the saved
copy, then the files), reload, camera-box proven, then the service proven, then the read-back.
- The service is disabled BEFORE the camera-box drop-in goes, and enabled only AFTER it exists: a
  power cut can't boot two owners. `enable`/`disable` use `--no-reload`.
- The saved copy is in `/usr/local/lib/intercom-cambox/previous`.
- Exit codes: 0 done and read back, 1 refused with nothing changed, 3 failed but rolled back and read
  back, **4 failed and NOT rolled back** (nothing more is started; the holders are named).
- A camera whose files and processes fit no declared mode is `mixed`, which includes a crashed
  service. It may go to `in-program` or `off`, never to `service`, and after a failure there's no mode
  to go back to.
- **The way back needs a working hub name.** The in-program intercom resolves its target before it
  opens the card. If DNS fails, it can't own the card, and the way back to `in-program` rolls back.
- A failed saved copy is cleaned up (the older one put back). Whatever can't be is named, and the
  refusal then never says "nothing was changed".
- It refuses when camera-box isn't running (an E2E or a deploy may have it stopped), when the root is
  writable, and while the rig's direct feed is on.

## The rig's TEST direct feed (issue 1482)

It's a temporary stop and never changes the mode. On a cam2 declared `in-program` or `off`, rig-mode's
commands are byte-identical to before. TEST decides the mode FIRST: an invalid table, or `service` in
stage 1, ends the remote script before anything is written or removed. On `service` (stage 2):
- TEST writes its usual drop-in, then stops the service and proves both are released. The service stays
  enabled; its own condition drop-in (`intercom-cambox.service.d/camera-box-rig-direct.conf`) keeps it
  stopped, even after a reboot, while the rig's file exists.
- EVENT starts it only after the painter stopped and camera-box restarted, only on a box that was really
  switched to `service`, and proves it. A failure counts in `_cam_restore_rc` (the issue-868 shape).
  TEST on the optical feed brings the service back the same way.
- verify (bc) accepts the rig's stop only on cam2.

## The pin and the TEST build (`scripts/lib/cambox-intercom-release.sh`)

Neither file exists yet, and then everything refuses. Never commit a placeholder.
- `scripts/cambox-intercom-release.pin`: the exact tag + sha256. The release's own `.sha256` must match.
- `scripts/cambox-intercom-test-build.pin`: ONE camera, the GitHub run id, the full commit, the sha256
  (owner 30.11.2026: a pre-release build for one camera). Only that camera may get it. While BOTH files
  exist every camera is refused, so a TEST build never wins silently over the release. The run must be a successful run of exactly that commit. A bad file is refused for every
  camera. verify and the plan name it as a TEST build.

## Stage 2 (waits for intercom's final schema, status JSON, vectors and build)

- [ ] check every name at the top of `scripts/lib/cambox-intercom.sh` against the pinned build: the unit,
  the program and its path, the `--check-config` arguments, the config path, the service's exit codes
- [ ] unpack the package, check `--version` (with the commit for a TEST build), stage the files in an
  exec-capable tmpfs (`/run` is noexec) and pass their sha256 to the program
- [ ] write the config from box facts and declare the status port (checked free on the whole fleet).
  Each camera has exactly ONE configured hub and sends no duplicate traffic (owner, 30.11.2026): no hub
  list, no normal/joint distinction in verify. Code the fields only from intercom's final schema
- [ ] setup and the CLI for `service`, then remove the refusal in `cambox_intercom_mode_available`
- [ ] verify (bc) for `service`: the version and sha256, the config check, the unit (CPU set, nice, user,
  no real-time priority), the owners, the status JSON. The program's read-back needs the status too
- [ ] the real-time check of the unit covers `CPUSchedulingPolicy=fifo|rr`, `CPUSchedulingPriority=`,
  `LimitRTPRIO=` and `AmbientCapabilities` with `CAP_SYS_NICE` (or `~`) in the unit file only. Also check
  the drop-ins the package ships and the merged unit on the box (`systemctl show`)
- [ ] TEST on the optical feed resumes the service inside the camera-box switch, BEFORE the painter
  launch: check that order (the marker plays on HDMI there) before a `service` cam2 is used in TEST
- [ ] **the E2E burn units:** a transient `camera-box-burn-*` unit doesn't read camera-box's drop-ins, so
  it would start the in-program intercom beside the service. Every burn site in `recording-e2e.sh` and
  `loopback-e2e.sh` must pass `CAMERA_BOX_INTERCOM=off` on a camera that isn't `in-program` (today only
  cam2 in the direct feed does). **Needed before any measured camera is declared `service` or `off`**
- [ ] the preview button on intercom's vectors (the classifier is unchanged until then)
- [ ] the measured added latency goes to the owner BEFORE any camera is switched
- [ ] the first camera: both directions, every rollback, the headset, the button, 0 lost picture frames

## Router entry

- Which program is a cambox's intercom: the declared mode per camera (in-program / service / off), the
  switch program and its rollback, the pin and the one-camera TEST build, verify (bc), the rig's TEST
  direct feed (issue 1566) → `.claude/rules/cambox-intercom-service.md` (auto-loads on its `paths:`)
