---
paths:
  - "scripts/rig-layout.sh"
  - "scripts/rig_layout.py"
  - "scripts/strih-boxes/strih-*.env"
  - "scripts/bundle_state_video_nodes.py"
  - "scripts/camera-set.sh"
  - "tests/python/rig_layout_tree_1569.py"
  - "tests/python/test_rig_layout_1569.py"
  - "tests/support/rig_layout.rs"
---

# Rig layout: which strih has which camera (issue 1569)

## Router entry

Rig layout switch: `scripts/rig-layout.sh show|check|set separate|joint` moves the camera facts between
strih-snv and strih-pp as one reversible change. It changes only the repository, never a box.

- `separate` = each strih has its own venue's cameras (strih-snv 2 3 5, strih-pp 1 4 6 7).
- `joint` = all seven cameras are on strih-snv and strih-pp has none.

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

- **One table:** `SEPARATE` in `scripts/rig_layout.py`. `joint` is computed from it: every entry moves
  unchanged, so a port, a relay, an address or a pin exists once. `joint_of` refuses when the two boxes' camera
  pins differ, because the move would then change a pin.
- **A camera fact changed by hand** (a port, a relay, a camera moved for good) changes the table in the
  same commit. Otherwise the files are neither layout, `set` refuses and
  `test_the_committed_facts_are_exactly_one_layout_and_check_passes` fails. In `joint`, change the
  table, and make the same change in the fact files.
- **What a switch writes:** the values of `KEYS` in the two fact files and the generated
  `scripts/bundle_state_video_nodes.py`. Every other byte stays, comments too. A comment beside a
  switched line describes `separate`.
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

## The measured set is NOT part of the layout

`CAMERA_ACTIVE_SET` (camera-set.sh and its mirrors) stays `cam2 cam3 cam5` in both layouts. The E2E measures
the cameras on the splitter, and which ones those are on the joint rig is a separate decision. The pin test
(`camera_active_set_default_is_the_snv_venue_cameras_1413`) makes one exception: in exactly `joint`, the
default equals strih-snv's `separate` cameras.

So in `joint` four cameras are on the home rig but outside the measured set, and no `--venue` covers them.
`dantesync_fleet_home_unmeasured` names them (none in `separate`). The ci.yml deploy, the default
`deploy-fleet.sh` and `verify-fleet.sh`, and the version gate's report-only rows add them. A caller's own
`CAMERA_SET` / `CAMERA_ACTIVE_SET` is used as given. A new tool that means "every camera on the home rig"
uses this helper too, never `CAMERA_ACTIVE_SET` alone.

## Tests

Either layout can be the committed one, and CI must pass on both:

- A test of both layouts uses `boxes_as(layout, directory)` (`tests/python/rig_layout_tree_1569.py`).
- A test that fixes the `separate` cameras carries `@pytest.mark.separate_layout`, or in Rust passes
  `rig_layout::separate_boxes()` as `STRIH_BOXES_DIR`. While `separate` is committed, both use the committed
  files and replace nothing.
- To run a test file in `joint`, copy the repository, run `rig-layout.sh --root <copy> set joint`, then run the
  tests in the copy. For cargo, use a separate `CARGO_TARGET_DIR` and `touch` the copied `.rs` files. With a
  shared target directory cargo reuses the test binaries of the first path, so the run tests the wrong tree.
