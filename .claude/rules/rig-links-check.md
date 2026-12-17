---
paths:
  - "scripts/rig_links_check.py"
  - "tests/python/test_rig_links_check_1563.py"
---

# The rig check of a venue without a painter (issue 1563)

`scripts/rig_links_check.py --venue pp --minutes 10 --drive` grades Poprad's rig over a loaded window: every camera link,
the program link, the sound into both PCs, the cameras' capture, every version against its pin. One PASS or FAIL.

- **When:** before every event at PP, as the last step after the last install on a PP box, off air, with the rig lease
  and no event active in restreamer (`--drive` streams into its local ingest only). A red or missing run = the rig is
  not ready, and the owner hears it in time to act.
- **What it reads:** two HTTP reads per box, at the ends of the window. Never add a loop or an ssh read.
- **Put moving pictures on the program:** a still scene (`POST`) loads the stream PC with half of what a service does
  (16.12.2026: two clean still tests beside a service that damaged 1226 pictures). Use `Development`; never `PRO`
  (the owner's scene).
- **Not graded:** what the picture shows, the sound against the picture, the YouTube recording. They are open lines of
  issue 1563. PP has no painter, splitter or `mbc`, so the release test (`recording-e2e.sh`) does not run there.
- A number that a box does not publish is a FAIL by name, never a pass.

## Router entry

- The rig check of a venue without a painter (PP): `scripts/rig_links_check.py`, its window, its load, its limits
