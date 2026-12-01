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
- `joint` = all seven cameras are on strih-snv and strih-pp has none. Every camera keeps the ONE input it
  reaches strih-snv on (owner 1.11.2026, "one camera = one input"): cameras 2, 3 and 5 over JPEG XS, the moved
  cameras 1, 4, 6 and 7 over NDI (the live rig of 30.11.2026), so their JPEG XS entries do not move and their
  camboxes get no JPEG XS target (setup-device removes the drop-in).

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

- **One table:** `SEPARATE` in `scripts/rig_layout.py`. `joint` is computed from it: the cameras and their relays
  move unchanged, strih-snv keeps its own JPEG XS cameras, pin and dev1 network, so nothing exists twice.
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

## The measured set follows the layout

`CAMERA_ACTIVE_SET` defaults to strih-snv's `STRIH_CAMERAS` (as cam names), READ from the fact file:
`_camera_set_home_cameras` in `scripts/camera-set.sh`, `scripts/camera_active_default.py` for the five standalone
python scripts. So `separate` measures cam2 cam3 cam5 and `joint` all seven, with cam5 (the test camera's
USB-C) as the source in both; the E2E, the ci.yml deploy, `deploy-fleet.sh` and `verify-fleet.sh` cover exactly
the home rig's cameras. In `joint` no other venue lists a camera, so the away-venue deploy and the version
gate's `--other-venues` rows have nothing to do.

- A missing or malformed home fact file leaves the default EMPTY with a `camera-set:` line (most code that
  sources camera-set.sh never uses the set); every consumer of the set refuses an empty one by name.
- A camera that has no picture leaves the measured set through `CAMERA_MEASURE_EXCLUDE` (issue 1547), never
  by a layout edit.
- **The E2E on a mixed venue** (`scripts/lib/program-inputs.sh`): the strih declares JPEG XS cameras and the
  stream a JPEG XS program, so the path is `jxs`; `CAMERA_STRIH_JXS_SET` names cam2 cam3 cam5 and
  `camera_strih_input` gives every other camera `NDI camN`. The NDI-only pin steps (the #900 re-anchor, the
  floor-3 align) are skipped on the `jxs` path, so the NDI cameras keep the pins they have (a latency never
  changes at run time either).

## Tests

Either layout can be the committed one, and CI must pass on both:

- A test of both layouts uses `boxes_as(layout, directory)` (`tests/python/rig_layout_tree_1569.py`).
- A test that fixes the `separate` cameras carries `@pytest.mark.separate_layout`, or in Rust passes
  `rig_layout::separate_boxes()` as `STRIH_BOXES_DIR`. While `separate` is committed, both use the committed
  files and replace nothing.
- To run a test file in `joint`, copy the repository, run `rig-layout.sh --root <copy> set joint`, then run the
  tests in the copy. For cargo, use a separate `CARGO_TARGET_DIR` and `touch` the copied `.rs` files. With a
  shared target directory cargo reuses the test binaries of the first path, so the run tests the wrong tree.
