---
paths:
  - "scripts/cambox-intercom.sh"
  - "scripts/cambox-intercom-deploy.sh"
  - "scripts/lib/cambox-intercom.sh"
  - "scripts/lib/cambox-intercom-switch.sh"
  - "scripts/lib/cambox-intercom-release.sh"
  - "scripts/cambox-intercom-*.pin"
  - "scripts/lib/rig-test-feed.sh"
  - "tests/python/cambox_intercom_fakes_1566.py"
  - "tests/python/test_cambox_intercom*_1566.py"
---

# Which program is a cambox's intercom (issue 1566)

The intercom project (`zbynekdrlik/intercom`, its issue 55) owns the separate cambox intercom service:
code, tests, releases, config schema. camera-box only declares the mode, pins, installs, switches and
checks it. **No new intercom audio, VBAN or receiver code here.** The in-program intercom stays until the
service is proven over several events.

**Stage 2 (owner approved the ~13 ms added latency, 6.12.2026):** `service` is available. The fleet
pins intercom `v1.9.46` (`intercom-cambox-linux-amd64.tar.gz`; `scripts/cambox-intercom-release.pin` is the truth). A camera goes to `service` only by its
line in `CAMERA_INTERCOM_MODES` plus `scripts/cambox-intercom-deploy.sh --apply --box camN` (live) or
setup-device (provision).

## The declared mode

- `CAMERA_INTERCOM_MODES` in `scripts/camera-set.sh`: one line for EVERY camera, `in-program`,
  `service` or `off`. Read it only through `cambox_intercom_mode`.
- There is no default. One missing, unknown or duplicate line makes the WHOLE table invalid, for every
  camera. The environment can't change it. A new camera in `camera_resolve` needs its line too.
- `service` and `off` have `vcapture.service.d/intercom-mode.conf` (`CAMERA_BOX_INTERCOM=off`). On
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
- `live`: `scripts/cambox-intercom-deploy.sh --plan|--apply --box camN` is the ONE live path (below).
  `scripts/cambox-intercom.sh --program camN` prints the program for `in-program`/`off` only; for a
  `service` camera it refuses and names the deploy script (the program needs the staged package).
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

It's a temporary stop and never changes the mode (cam2 is `service` since 17.12.2026, as every camera; owner 12.12.2026). On a cam2 declared `in-program` or `off`, rig-mode's
commands are byte-identical to before. TEST decides the mode FIRST: an invalid table ends the remote script before anything is written or
removed. On `service`:
- TEST writes its usual drop-in, then stops the service and proves both are released. The service stays
  enabled; its own condition drop-in (`intercom-cambox.service.d/camera-box-rig-direct.conf`) keeps it
  stopped, even after a reboot, while the rig's file exists. A new pin still comes: `mediabox-install` changes the files only
  (phase `provision` in its own window, issue 1791).
- EVENT starts it only after the painter stopped and camera-box restarted, only on a box that was really
  switched to `service`, and proves it. A failure counts in `_cam_restore_rc` (the issue-868 shape).
  TEST on the optical feed brings the service back the same way.
- verify (bc) accepts the rig's stop only on cam2.

## The pin and the TEST build (`scripts/lib/cambox-intercom-release.sh`)

Without a pin everything refuses. Never commit a placeholder.
- `scripts/cambox-intercom-release.pin`: the exact tag + sha256 (v1.9.46 since 7.12.2026; its unit added `LimitRTPRIO=10`, the real-time allowance below). The release's own
  `.sha256` must match. Moving the pin = both lines, from the release's own `.sha256`, never typed.
- `scripts/cambox-intercom-test-build.pin`: ONE camera, the GitHub run id, the full commit, the sha256
  (owner 30.11.2026: a pre-release build for one camera). Only that camera may get it. While BOTH files
  exist every camera is refused, so a TEST build never wins silently over the release. The run must be a successful run of exactly that commit. A bad file is refused for every
  camera. verify and the plan name it as a TEST build.

## Staging the package (`cambox_intercom_stage`)

- Every package member must be a flat regular file (`./` prefix allowed, and the `./` root entry of a
  `tar -C dir .` package is skipped); a directory, a symlink or a hardlink is refused, and both
  `intercom-cambox` and `intercom-cambox.service` must be there. Other flat files the release ships
  (README.md, the example TOML, button-vectors.json, status-sample.json) are allowed; only the two are
  unpacked and staged.
- The deploy sources `obs-fleet.sh` + `remote-logging.sh`: the rig-busy guard dials the camera's own venue
  strih/stream from the fleet list (`STRIH_HOST`/`STREAM_HOST` override it, each on its own; without the
  fleet lib every camera was refused, 7.12.2026). A camera no strih lists (cam2 the painter, cam5 in the
  joint layout) is guarded by the home venue's strih/stream (issue 1588, 11.12.2026: cam2's then in-program
  switch was refused); it still needs `--ip` for the dial.
- The unpacked program's `--version` must read `intercom-cambox <pin without v> (<commit>)` (a TEST build:
  ends `(<commit>)`), and `--check-config --config <file>` must accept the camera's rendered config.
  Both run the downloaded program HERE (dev1, or wherever verify/deploy runs), under `timeout 10`, only
  after its package matched the pinned sha256.
- The released unit runs EXACTLY `/usr/local/bin/intercom-cambox --config /etc/intercom-cambox/config.toml`;
  the switch program refuses a staged unit with any other `ExecStart`.
- The config: `stream_name` = the camera, `hub = "strih.lan"` (the same target as camera-box's own
  `[intercom] target`, a parity test pins both), the status page on the camera LAN address, port 8793 (issue 1566), card `HID`, the
  button on. ONE hub per camera, no hub list (owner, 30.11.2026).
- Facts printed: `bin=`, `unit=`, `conf=` (sha256) and `version=`. verify (bc) and the switch program grade
  against them; verify without them FAILs ("the pinned intercom-cambox package could not be read").

## verify (bc) for `service`

The installed program, unit and config match the staged sha256s; the rig condition drop-in is present;
the program's version and config check; the loaded unit has `Nice=10`, `CPUSchedulingPolicy=0`,
`LimitRTPRIO` 0..10, `DynamicUser=yes`; the RUNNING main thread is SCHED_OTHER with rt_priority 0 and EVERY
thread (`/proc/<pid>/task/*`, stat fields 40 and 41, so a unit property cannot hide a thread that raised
itself) is SCHED_OTHER or one `audio` / one `vban-rx` thread at SCHED_FIFO 1..10, each on PID 1's housekeeping CPUs
(issue 1367); the status
page reads schema 1, healthy, the camera's stream name and the pinned version; the service alone holds the
card and UDP 6980 and camera-box runs with `CAMERA_BOX_INTERCOM=off`.
Switched off by its own on/off (issue 1602) the service runs, its page reads healthy and its top-level `state` is
`off`: then the card and UDP 6980 must both be free (`ok-off`; a deploy accepts the same, `_cic_service_off`).
An on/off that would be lost at a reboot (`IC_STATE`: `/var/lib/private` not on the persistent partition) FAILs.

## The real-time allowance: the `audio` thread at SCHED_FIFO <= 10 (7.12.2026)

intercom v1.9.46's unit carries `LimitRTPRIO=10`: its ONE `audio` thread asks SCHED_FIFO 10 for itself.
At nice 10 under SCHED_OTHER the held 128-frame sidetone lead underran the headset 0..50 times per 10 s
(audible clicks; intercom#55, the owner wants his own voice back in ~10 ms). The supervisor agreed it
with intercom as a BOUNDED, graded allowance, never a blanket opening:
- **The ceiling is ONE constant:** `CAMBOX_INTERCOM_RTPRIO_MAX="10"` (and the thread names
  `CAMBOX_INTERCOM_RT_THREADS="audio vban-rx"`; `vban-rx` since v1.9.60: it holds the lock `audio` waits for) in `scripts/lib/cambox-intercom.sh`; the switch and verify read
  only that. 10 sits below every camera-box real-time thread (capture/emit FIFO 90, the painter 40,
  `realtime-isolation.md`), and the thread runs on the housekeeping cpus, never the isolated capture core.
- **The switch** (`_cic_unit_rt_ok`) reads the unit the way systemd does (a trailing `\` joins the next
  line, blanks around `=` do not count), accepts a staged unit whose only grant is `LimitRTPRIO=` 0..10
  (plain digits) and still refuses a fifo/rr `CPUSchedulingPolicy`, `CPUSchedulingPriority`,
  `cap_sys_nice` / `~` ambient capabilities, and any other LimitRTPRIO (11+, `infinity`, `soft:hard`, a
  leading zero, empty, a second line above 10).
- **verify (bc)** grades the loaded `LimitRTPRIO` <= 10, no `cap_sys_nice` in the loaded
  `AmbientCapabilities`, and every thread of the running service
  (`IC_SVC_TASKS` = `tid|comm|policy|rtprio|cpus`, `_cambox_intercom_thread_facts`): at most one
  real-time thread, named `audio`, SCHED_FIFO 1..10; a FIFO thread with another name, RR, above 10, two
  of them, or any thread whose cpus differ from PID 1's FAILs (equality on purpose, like the service's own
  `IC_SVC_CPUS` check: a thread pinned to a subset would be a new placement decision for this rule). An unreadable thread list never passes. Not graded while
  the rig's direct feed has the service stopped.
- **verify (ah)** counts the FIFO threads of camera-box's OWN process (`pgrep -x vcapture`, then
  `ps -L -p <pid>`), so the intercom thread neither pushes it over `rt_fifo_thread_ceiling` nor stands in
  for a camera-box thread that lost FIFO (pinned by `test_ah_counts_the_fifo_threads_of_camera_box_alone`).
  Never widen that read to the whole box.
- The generated switch program never spells the scheduler constants (a generator guard bans the
  literal), so its refusal reads "FIFO <= 10".
- Tests: `tests/python/test_cambox_intercom_rtprio_1566.py`; the fake camera models per-thread
  `/proc/<pid>/task/` dirs with knobs (`svc-audio-fifo10`, `-fifo11`, `-rr10`, `svc-worker-fifo5`,
  `svc-two-audio`, `svc-audio-cpu3`).

## The live deploy (`scripts/cambox-intercom-deploy.sh`)

- `--plan --box camN`: stages and checks the package HERE, prints the facts and the config, dials nothing.
- **The dial address is the camera's venue address** (7.12.2026: cam7 was dialed at its SNV address,
  "No route to host"): the camera's venue from the strih fact files (`remote_log_camera_venue`), its dev1
  address from `dantesync_fleet_venue_camera_rows` (a Poprad camera is `STRIH_CAMERA_DEV1_NET`.x =
  10.76.9.x, a home camera its `camera_resolve` address), the lookup `cambox-ro-units-apply.sh --venue`
  uses. A camera no venue lists is refused (exit 2) and names `--ip`; `--ip` overrides it.
- The dial, the rig guard and the live session live in `scripts/lib/cambox-live-target.sh`
  (`cambox_venue_dial`, `cambox_live_guard_take`, `cambox_live_session_init` / `cambox_live_ssh` /
  `cambox_live_stage_make` (the answer must read `/tmp/<name>.<6 ASCII letters or digits>`) /
  `cambox_live_run_program`, issue 1577), shared with `cambox-nic-standard-apply.sh`; never copy them.
- `--apply --box camN [--ip ADDR] [--force-live]`: takes the rig lease (repo
  `camera-box-intercom-deploy`), refuses on a held lease / fresh rig heartbeat / strih-stream recording,
  copies the three files to `/tmp/intercom-cambox-stage.XXXXXX` on the camera, runs the switch program
  (phase live) over `bash -s`, removes the stage on every exit. Exit codes = the program's (0/1/3/4), 2 =
  usage or the package could not be staged (nothing dialed).
- While the switch program runs, INT/TERM are ignored and its ssh runs in its own session (`setsid -w`):
  a Ctrl-C there would otherwise end the deploy under a program that keeps switching the camera, free the
  rig lease and delete its stage. The program always runs to its own end (done, refused or rolled back).
- The way back: change the line to `in-program` and run `--apply` again.

## The E2E burn units and loopback

A transient `camera-box-burn-*` unit and loopback's manual camera-box read no vcapture.service.d
drop-in. `scripts/lib/cambox-intercom-burn.sh` reads the LOADED unit's `CAMERA_BOX_INTERCOM` on the
box and passes `off` on (both burn sites in `recording-e2e.sh`, loopback through its remote env), so a
`service`/`off` camera (and cam2 in the TEST direct feed) never gets a second intercom. An unreadable
unit (systemctl fails, or an empty Environment of a unit that is not `loaded`) reads as off; a loaded unit
with no Environment keeps camera-box's default.

## Still open

- [ ] the first camera (cam7) live: both directions, every rollback, the headset, the button, 0 lost
  picture frames; then the others one by one
- [ ] the preview button on intercom's vectors (the classifier is unchanged until then)
- [ ] remove the in-binary intercom from camera-box only AFTER the service is proven live over several
  events (owner rule: camera-box only pins/installs/deploys)

## Router entry

- Which program is a cambox's intercom: the declared mode per camera (in-program / service / off), the
  switch program and its rollback, the pin and the one-camera TEST build, the package staging, verify
  (bc), the live deploy, the burn units, the rig's TEST direct feed (issue 1566) → `.claude/rules/cambox-intercom-service.md` (auto-loads on its `paths:`)

## Its on/off survives a reboot (issue 1602)

The config names `state_file = "/var/lib/intercom-cambox/state.json"` and the drop-in
`camera-box-rig-direct.conf` carries `StateDirectory=intercom-cambox` + `Wants=`/`After=cambox-state.service`
(`scripts/lib/cambox-state.sh`), so the service answers `switchable: true`. The key exists since intercom
v1.9.60; an older program refuses the config (exit 78), so the pin never goes below that. A rollback leaves
`cambox-state.service` in place: cambox-tally uses it too.
