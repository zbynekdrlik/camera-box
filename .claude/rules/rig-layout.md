---
paths:
  - "scripts/rig-layout.sh"
  - "scripts/rig_layout.py"
  - "scripts/strih-boxes/strih-*.env"
  - "scripts/bundle_state_video_nodes.py"
  - "scripts/camera-set.sh"
  - "scripts/camera_active_default.py"
  - "tests/python/rig_layout_tree_1569.py"
  - "tests/python/test_rig_layout_1569.py"
  - "tests/support/rig_layout.rs"
---

# Rig layout: which strih has which camera (issue 1569)

## Router entry

Rig layout switch: `scripts/rig-layout.sh show|check|set separate|joint` moves the camera facts between
strih-snv and strih-pp as one reversible change. It changes only the repository, never a box.

- `separate` = each strih has its own venue's cameras (strih-snv 2 3 5, strih-pp 1 4 6 7).
- `joint` = the cameras are on strih-snv and strih-pp has none. Every joint camera reaches strih-snv over
  JPEG XS (owner 1.12.2026, "AKE NDI KAMERY!!!": no joint camera over NDI, and one camera = one input): the
  moved cameras keep their ports (1:7001 4:7004 6:7006) and their camboxes send to strih-snv 10.77.9.202.
- `JOINT_OFF` in `scripts/rig_layout.py` = the cameras `joint` leaves out of EVERY list of both boxes. Its
  values so far:
  - `("2", "5")` now: 1.12.2026 ~17:20, "Na zajtra musia byt funkcne kamery 13467", and the Saturday
    12.12. set. For ~1 h on 10.12.2026 it was `("2", "3")` (cam5 in place of a powered-off cam3, owner
    "ked nemas cam3 tak zarad inu"); ~70 tests assume cam3 in the joint set, and cam3 came back on.
  - `("2",)`, six cameras for the 5.12 concert's 134567, was MEASURED on 2.12.2026 and failed under the event
    load. E2E 46836302239 read, on strih-snv:
    - program avg_frame_ms 28.4 (18.8 with five) and 209 lagged frames in 6 min;
    - ~2400 genlock FIFO underruns per JPEG XS input, and copies/gaps ~230 per 30 s window;
    - jxs-output encode 67 ms (34 with five), multiview 7 fps;
    - an 18.7 ms program-audio gap (the Dante pump starved).
    Six cameras need strih-snv's load cut first (issue 1569).
  - `("7",)` before both, "odober jednu kameru!": strih-snv cannot decode seven JPEG XS cameras.
- **To change `JOINT_OFF` on a joint tree**, go through `separate`. `set` refuses a tree that matches neither
  layout, which is what a joint tree becomes once the tuple changes. So: with the OLD tuple run
  `set separate`, then edit the tuple, then run `set joint`. cam2's PAINTER
  role (the direct test feed into the splitter, keyed off `PAINTER_IP`) does not need strih, so the E2E source
  becomes the first active strih-routable camera (cam1). Such a camera is
  on no strih: `cambox_jxs_target` gives `none` (no drop-in), the log-sink / venue / grandmaster lookups refuse
  it by name, it is no dsync fleet row and nothing measures or deploys it. Empty the tuple to bring it back
  with its relay and its JPEG XS port.

## The switch changes ONLY the repository

`set` edits files. It contacts no box, deploys nothing and commits nothing. After `set joint`, every box
still runs what it ran before, and each step on a box is separate and agreed first. **The conditions on the boxes
and the network (clock, date, DNS, capacity, OBS scenes, the E2E) are on
[issue 1569](https://github.com/zbynekdrlik/camera-box/issues/1569). Read them before anything is applied.**
A layout that passes `check` says nothing about whether the rig works.

- Run `set` in a worktree based on `origin/dev`, never in the main checkout on dev1: its timers read the fact
  files live, so they would follow the new layout at once. Review the diff and commit it like any change.
- Merging a layout does reach the boxes: the push to main deploys camera-box to every camera its facts
  list, and the dev1 timers follow the facts. So merge it when the cameras are where the layout says.
- Return with `set separate`. The result is byte-identical to the files before `set joint`.
- `show` exits 1 when the files are neither layout. `check` also runs the real loader, every lookup and the
  node list check.

## How it works

- **One table:** `SEPARATE` in `scripts/rig_layout.py`. `joint` is computed from it (`joint_of`): the cameras,
  their relays and their JPEG XS entries move unchanged (minus `JOINT_OFF`), strih-snv keeps its pin and dev1
  network, so nothing exists twice.
- **The camera bpp cap is the one joint-only value (issue 1589, owner 13.12.2026):** `joint_of` sets strih-snv's
  `STRIH_JXS_CAMERA_MAX_BPP` to `JOINT_CAMERA_MAX_BPP` (4, the issue-1569 audit: 5+ cameras at 5-8 bpp are more
  than strih-snv decodes); `separate` has no cap (0) on both strih boxes, so the sender's automatic (vstack
  `jxs_auto_bpp`: down at once on a dropped frame, slow encode, congestion or a receiver report of lost / late
  frames, up one bpp after 10 clean s; bounds 4..8 by default, `CAMERA_BOX_JXS_BPP_MIN/MAX` on the cambox) moves
  each camera by itself. A cap is only that automatic's ceiling.
- **A camera fact changed by hand** (a port, a relay, a camera moved for good) changes the table in the
  same commit. Otherwise the files are neither layout, `set` refuses and
  `test_the_committed_facts_are_exactly_one_layout_and_check_passes` fails. In `joint`, change the
  table, and make the same change in the fact files.
- **What a switch writes:** the values of `KEYS` in the two fact files, the program audio offset
  `AUDIO_KEY` (`STRIH_PROGRAM_AUDIO_SYNC_MS`) of both strih boxes and of stream-pp (issue 1553: a strih
  with cameras = 34, their pin's added frame; stream-pp 311 in `separate`, 277 in `joint`), stream-snv's
  program picture pin `PIN_KEY` (893 in `separate`, 1026 in `joint`: the joint sound goes through dsg and was
  120 ms later on air, 12.12.2026; a new A/V calibration of 893 changes the table too;
  the E2E marker goes by XLR, not through dsg, so `rig-layout.sh marker-lag` adds those 133 ms to the A/V gate's target, -46 to 87) and the
  generated `scripts/bundle_state_video_nodes.py`. Every other byte stays, comments too. A comment
  beside a switched line describes both layouts or `separate`.
- **Order:** check the current state -> plan -> check the complete result with the repository's own tools on
  a temporary copy -> replace the files one by one. A failed write or an interrupt restores the old files. Only
  a kill -9 or a power loss can leave a mix: `show` then says neither, and git restores the files.

## A strih without cameras

- The loader accepts `STRIH_CAMERAS=none` on the strih role only when `STRIH_CAMERA_DEV1_NET`,
  `STRIH_JXS_CAMERAS`, `STRIH_JXS_CAMERA_PIN_MS` and `STRIH_BKSHADING_RELAYS` are all `none`.
- It gives no camera, log sender, JPEG XS input or shading block, not even the `visiting` ones. Its program link
  to the stream box stays. `--venue` runs for a venue without cameras refuse by name and dial nothing.
- `strih_box_load` reads one file at a time. A camera listed by two strih files is refused by the lookups
  (`_remote_log_strih_row`, `_dantesync_fleet_camera_rows`, `dantesync_fleet.py`, `video_nodes.py`) and by `check`.
- The boxes keep some seeds they already have, for example `/etc/bkshading/bkshading.toml`. A switch never rewrites
  them, and neither does setup.

## The measured set follows the layout

`CAMERA_ACTIVE_SET` defaults to strih-snv's `STRIH_CAMERAS` (as cam names), READ from the fact file:
`_camera_set_home_cameras` in `scripts/camera-set.sh`, `scripts/camera_active_default.py` for the five standalone
python scripts. So `separate` measures cam2 cam3 cam5 and `joint` strih-snv's cameras (cam1 cam3 cam4 cam6
cam7 while `JOINT_OFF` is 2 5). The source is cam5 (the test camera's USB-C) while it is measured, else the
first strih-routable camera (cam1 in today's `joint`), and a test derives it the same way; the E2E, the ci.yml deploy,
`deploy-fleet.sh` and `verify-fleet.sh` cover exactly the home rig's cameras. In `joint` no other venue lists a camera, so the away-venue deploy and the version
gate's `--other-venues` rows have nothing to do.

- A missing or malformed home fact file leaves the default EMPTY with a `camera-set:` line (most code that
  sources camera-set.sh never uses the set); every consumer of the set refuses an empty one by name.
- A camera that has no picture leaves the measured set through `CAMERA_MEASURE_EXCLUDE` (issue 1547), never
  by a layout edit. `JOINT_OFF` is for an owner ruling that a camera is not part of the joint rig (cam2 and
  cam5, 1.12.2026): a healthy reachable box cannot be acked offline in `rig-fleet.txt` (the ack reads stale).
- In `joint` the cam2 PAINTER is outside the default set, so the post-merge `deploy-fleet.sh --frame-probe`
  skips it ("cam2 not in set") and the E2E neither version-gates nor redeploys cam2's camera-box: the painter
  stays on the build the fleet last gave it.
- **The E2E on the `jxs` path** (`scripts/lib/program-inputs.sh`): the strih declares JPEG XS cameras and the
  stream a JPEG XS program, so the path is `jxs`; `CAMERA_STRIH_JXS_SET` names the strih's JPEG XS cameras
  (cam2 cam3 cam5 in `separate`, every listed camera in `joint`) and `camera_strih_input` gives a camera the
  strih does not take over JPEG XS its `NDI camN`. In `joint` there is no such camera. The NDI-only pin steps
  (the #900 re-anchor, the floor-3 align) are skipped on the `jxs` path (a latency never changes at run time
  either).

## Tests

Either layout can be the committed one, and CI must pass on both:

- A test of both layouts uses `boxes_as(layout, directory)` (`tests/python/rig_layout_tree_1569.py`). A test
  that counts the rig's cameras from the committed files takes `committed_off()` from there (the cameras the
  committed layout leaves on no strih) and asserts those are refused or absent, never just drops them.
- A test that fixes the `separate` cameras carries `@pytest.mark.separate_layout`, or in Rust passes
  `rig_layout::separate_boxes()` as `STRIH_BOXES_DIR`. While `separate` is committed, both use the committed
  files and replace nothing.
- To run a test file in `joint`, copy the repository, run `rig-layout.sh --root <copy> set joint`, then run the
  tests in the copy. For cargo, use a separate `CARGO_TARGET_DIR` and `touch` the copied `.rs` files. With a
  shared target directory cargo reuses the test binaries of the first path, so the run tests the wrong tree.
