---
paths:
  - "scripts/rig_pin_conformance.py"
  - "scripts/lib/rig-pin-conformance.sh"
  - "tests/python/test_rig_pin_conformance_1588.py"
  - "scripts/shading-release-boxes.txt"
  - "scripts/cambox-intercom-release.pin"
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
- By hand from dev1: `bash -c '. scripts/lib/rig-pin-conformance.sh; rig_pin_conformance_gate scripts
  newlevel "$(obs_fleet_host strih-snv)" newlevel newlevel "$(obs_fleet_host stream-snv)" newlevel newlevel ""'` (read-only, no lease needed).

## What it grades (`scripts/rig_pin_conformance.py`, pure; the lib only reads)

| App | Box | Pin (its existing reader, never a copy) | Read on the box |
|---|---|---|---|
| camera-box | every cambox | origin/main's Cargo.toml OR the checkout's (the issue-875 pair) | installed binary `--version` |
| dsync | every box | `dantesync_install_pinned_version` | `dsync --version`, else the pre-rename `dantesync` |
| bkshading-relay | every cambox | `shading_pin_version_for_box <camN>` (per box) | installed binary; never provisioned = NOTE |
| intercom-cambox | a camera whose `CAMERA_INTERCOM_MODES` line is `service` | `cambox_intercom_build_for` (release, or the TEST build's commit) | installed binary |
| bkshading-service | the strih | `shading_pin_version_for_box <strih fact box>` | the RUNNING `127.0.0.1:8770/api/version`, else the binary |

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
