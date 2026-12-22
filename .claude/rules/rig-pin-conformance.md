---
paths:
  - "scripts/rig_pin_conformance.py"
  - "scripts/lib/rig-pin-conformance.sh"
  - "tests/python/test_rig_pin_conformance_1588.py"
  - "scripts/shading-release-boxes.txt"
  - "scripts/cambox-intercom-release.pin"
  - "tests/python/test_rig_input_conformance_1592.py"
---

# The rig pin conformance gate (issue 1588, owner 10.12.2026)

Owner, verbatim: "mame dohodnute pin verzie appiek v rigu a ked sa ide do eventu tak zistim ze nic z toho
neplati ... uplne sa ignoruju camboxy". At the 10.12 SNV rehearsal cam2/cam5 ran camera-box 1.8.25, cam5's
relay and the strih shading service were off their pins and Cam 2 / Cam 5 were black, while every gate
read green: each derived its boxes from CAMERA_ACTIVE_SET (the repo said `joint`, cam2/cam5 off) and none
graded the relay / intercom / service pins or a scene's sender. Design: issue comment 7599126122.

## Where it runs

- `rig-mode.sh event`: `rig_pin_conformance_event_check "$here"` at the end of the EVENT-assert phase.
  A FAIL sets `EVENT_ASSERT_PASS=1` (the switch exits 1; its RESULT line reads "CONTRACT FAILED") and
  puts one Slovak line on TOP of the owner's Discord confirmation. It never stops the switch half-way.
- `recording-e2e.sh` preflight: `rig_pin_conformance_gate ... || exit 1` right after the camera-box and
  painter parity aligns (the measured set is on the candidate by then).
- By hand from dev1: `bash -c '. scripts/lib/obs-fleet.sh; . scripts/lib/rig-pin-conformance.sh; rig_pin_conformance_gate scripts
  newlevel "$(obs_fleet_host strih-snv)" newlevel newlevel "$(obs_fleet_host stream-snv)" newlevel newlevel ""'` (read-only, no lease needed;
  without `obs-fleet.sh` the `obs_fleet_host` calls expand to nothing and the gate FAILs "no strih address was given").

## What it grades (`scripts/rig_pin_conformance.py`, pure; the lib only reads)

| App | Box | Pin (its existing reader, never a copy) | Read on the box |
|---|---|---|---|
| camera-box | every cambox | origin/main's `capture-release.pin` OR the checkout's (the issue-875 pair) | installed binary `--version` |
| dsync | every box | `dantesync_install_pinned_version` | `dsync --version`, else the pre-rename `dantesync` |
| bkshading-relay | every cambox | `shading_pin_version_for_box <camN>` (per box) | installed binary; never provisioned = NOTE |
| intercom-cambox | a camera whose `CAMERA_INTERCOM_MODES` line is `service` | `cambox_intercom_build_for` (release, or the TEST build's commit) | installed binary |
| bkshading-service | the strih | `shading_pin_version_for_box <strih fact box>` | the RUNNING `127.0.0.1:8770/api/version`, else the binary; a release newer than the pin = NOTE (issue 1612: shading deploys its panel itself, our pin never makes it wait; move the pin) |

- **Boxes:** every camera `camera_resolve` knows, dialed at its camera_resolve (home rig) address, plus the
  strih + stream the caller passes. ONE bounded ssh per box (`RIG_PIN_SSH_TIMEOUT`, 20 s), all in parallel.
- **The layout** = strih-snv's `STRIH_CAMERAS` + the caller's `CAMERA_ACTIVE_SET`, plus strih + stream. A
  box that does not answer is a FAIL inside it, a NOTE outside it or when acked offline (`CAMBOX_OFFLINE_ACK`
  / `rig-fleet.txt`). A box that ANSWERS has its pins graded whatever the layout says (the issue's rule).
- **Scenes:** every `Cam N` scene of the strih OBS needs a visible camera source, and EVERY visible camera
  source must deliver: a JPEG XS input a fresh window with frames (the EVENT contract's bounded log tail,
  `event_jxs_windows_json`, age bound `event_assert.JXS_WINDOW_MAX_AGE_S`), an NDI input a sender name.
  The stacking order is not graded (a dead source on top would show a frozen frame). A scene of a camera
  outside the layout (answering or not) or acknowledged offline has NOTE rows (next section).
- **A JPEG XS sender that may be starting** (no window / 0 frames / stale) is the python's exit 3: the lib
  re-reads the counters up to `RIG_PIN_SCENE_TRIES` (3) times, `RIG_PIN_SCENE_WAIT_S` (10 s) apart. The E2E's
  parity align can restart camera-box seconds before. Any other FAIL is final.
- **Fail closed:** an unreadable pin, plan, read or scene list, a missing strih / stream address, a scene
  read past `RIG_PIN_SCENE_READ_TIMEOUT` (90 s), and a strih that is not the home `strih-snv` (the camera
  addresses are the home rig's) are all FAILs, never a pass.

## The camera INPUT row (issue 1592)

The 12.12.2026 Poprad concert: cam4 came up on its Teradek receiver's 1280x720 @ 25 fps and cam1 / cam3
went black; every gate read green, none read the input. Every camera that ANSWERS now gets one
`(input) camN / capture` row from its own `:8896/video.json` (`.claude/rules/cambox-video-stats.md`):

- **The read:** `video=` in `rig_pin_read_cmd` -- `curl -fsS --max-time 3 http://127.0.0.1:8896/video.json`
  on the box, newlines stripped (`unreadable` = no answer, `no-curl` = no curl). Inside the existing
  ssh, so no second login and no dependency on the camera's port being routable from dev1. Every box
  runs it (strih / stream answer `unreadable`, never graded).
- **The grade** (`grade_input`, emitted by `grade_dir` after the box's pin rows): PASS only for
  `INPUT_WIDTH` x `INPUT_HEIGHT` = 1920x1080 at `INPUT_FPS_MIN..MAX` = 59.94..60.06 fps (the negotiated
  rate), a window at most `INPUT_WINDOW_MAX_AGE_S` (30 s) older than `read_at` (a page without a
  readable `read_at` FAILs), the window's MEASURED rate in `INPUT_WINDOW_FPS_MIN..MAX` = 55..65 (it
  jitters around 60, an over-rate grabber reads ~61.5; half rate is a broken input), and `black: false`.
  One fact beside the pins, not per box. Inside the layout every other case FAILs (an unreadable page,
  a camera-box without `capture_format` = a build before issue 1592, no window yet); outside it the same
  text is a NOTE, and so it is for a camera in the caller's `CAMERA_MEASURE_EXCLUDE` (issue 1547: the
  E2E took it out of measurement for having no picture; `rig_pin_plan` writes `excluded` into its plan;
  EVENT mode never sets it). A camera that did not answer gets no input row (its box row says so).
- **A camera-box that is starting heals** (the E2E's parity align may restart it seconds before): when
  every FAIL is an input with no window yet, a page that does not answer or a BLACK picture
  (`INPUT_HEALABLE`; the painter align blanks the monitor the cameras film while it swaps the painter:
  release E2E 49234799519 read cam2/cam3/cam5 black seven seconds after the swap), `boxes`
  exits 3 and `rig_pin_conformance_gate` re-reads the boxes, at most `RIG_PIN_SCENE_TRIES` reads
  `RIG_PIN_SCENE_WAIT_S` apart (the scene knobs). Any other FAIL is final; a clean rig reads each box once.
  The FIRST window of a run also holds the capture start-up (the window clock starts before the first
  dequeue), so a rate or black FAIL read less than `INPUT_FIRST_WINDOW_S` (12 s) after `run_start` is
  re-worded as the healable "no 5-s capture window yet past the camera-box start" and re-read; a wrong
  format never heals (it is known at the open).
- **The phone line:** an input FAIL reads `cam4: vstup 1280x720 @ 25 fps, treba 1920x1080 @ 60` /
  `cam1: čierny obraz na vstupe` / `cam2: vstup neposiela snímky` (a stale window) / `cam5: vstup má 30 snímok/s,
  treba 60` (a measured rate off the band) / `cam3: vstup sa nedá overiť`; the head names the input when only
  inputs failed, pins + inputs together read `Rig NIE JE pripravený na event (verzie appiek alebo vstup
  kamery)`, pins alone keep the issue-1588 head.
- **Until the fleet runs a camera-box with the issue-1592 keys**, every layout camera reads FAIL
  "serves no capture format": deploy the release to the camboxes before the next EVENT switch.
- Tests: `tests/python/test_rig_input_conformance_1592.py` (the pure grade, the bash gate on the
  issue-1588 fake rig, the read command run locally with a stub curl). The issue-1588 fake read carries
  a healthy `video=` line by default (`HEALTHY_INPUT` in `test_rig_pin_conformance_1588.py`), and its
  fake `sshpass` answers `<host>.read.<n>` for the n-th read of a host when present (`run_gate` takes a
  list of reads per host), which the re-read tests use.

## Cameras outside the layout (ROZHODNUTÉ 11.12.2026 on issue 1588)

- **Pins:** a box that ANSWERS is graded whatever the layout says (the issue's "never a skip" rule). In
  `joint`, cam2 (the TEST painter, the EVENT program monitor) and cam5 answer but are off every strih list,
  so nothing in the E2E deploys them: put them on the pins with `CAMERA_SET="cam2 cam5"
  scripts/deploy-fleet.sh --run <ci run>`. Its relay step guards a camera that no strih fact file lists
  with the home venue's strih/stream (`stray_session_hosts_for_home_camera`, issue 1588); a direct
  `bkshading-deploy-relay.sh --box cam5` still refuses it (issue 1506) unless STRIH_HOST/STREAM_HOST are set.
- **Scenes:** the `Cam N` scene of a camera outside the layout is a NOTE that names why (did not answer:
  not at this venue; answers: the event does not use it; acknowledged offline), never a FAIL. Owner,
  SNV event 10.12.2026: "ostatné kľudne môžu byť vypnuté". On the Saturday rig cam2 and cam5 both capture
  ~60 fps, so the capture cannot tell an unused camera from a used one.
- **A wrong layout stays visible:** the EVENT check adds one Slovak line at the END of the owner's
  confirmation naming the answering black cameras outside the layout (`rig_pin_conformance.py layout`,
  "Kamery mimo zapojenia, na strihu bez obrazu: Cam 2, Cam 5"), on a PASS and on a FAIL. The 10.12
  failure itself (cam2/cam5 used while the layout said `joint`) is still a FAIL through its pins.

## Limits

- camera-box is graded by its build (`X.Y.Z+g<commit>`), so a test build with a release's number FAILs too.
- camera-box, the relay, dsync and the intercom service are graded by their INSTALLED binaries: a binary
  replaced without a restart reads as the new version. The strih service is read from the running service.
- Not graded here: the forked OBS (version-integrity gate), the intercom hub, dtray, vstack/dstack pins.
- The home rig only: a Poprad strih passed in is refused, not graded.

## Tests

`tests/python/test_rig_pin_conformance_1588.py` (no rig): the pure grades, the bash gate end to end over
a fake `sshpass` answering per box address and a scene-facts file (`RIG_PIN_SCENE_FACTS`), a FIFO for the
scene-read bound, the EVENT check under errexit with the real Discord-note writer, the read command run
locally with stub `dsync` / `dantesync` / `curl`, and the two call sites. Seams:
`RIG_PIN_CAMERA_BOX_ACCEPT`, `RIG_PIN_SCENE_FACTS`, `RIG_PIN_SCENE_WAIT_S`, `RIG_PIN_SCENE_READ_TIMEOUT`,
`STRIH_BOXES_DIR`.

## Router entry

- Rig pin conformance gate (issue 1588: every pinned app on every answering rig box + every strih Cam N
  scene on a live source; rig-mode EVENT + the E2E preflight) → `.claude/rules/rig-pin-conformance.md`
