---
paths:
  - "scripts/dsk_overlay_check.py"
  - "scripts/lib/cg-overlay-preflight.sh"
  - "scripts/lib/obs-downstream-keyer.sh"
  - "scripts/qr_screenshot_check.py"
  - "tests/python/test_cg_overlay_preflight_1553.py"
---

# The [0/8] CG-overlay preflight (issue 1553, 11.12.2026)

E2E 48719607288 recorded 40 min with presenter's welcome slide keyed over the strih program; the
recording was undecodable. `recording-e2e.sh` now runs `cg_overlay_preflight_assert` in `[0/8]`, right
after the optical injection leg preflight, and refuses the run at minute 0.

- **A program-scene screenshot never shows a Downstream Keyer overlay.** The keyer (exeldro 0.4.4)
  renders on its own output channel (7 on strih-snv). `qr_screenshot_check.py` and every other
  GetSourceScreenshot of a scene are blind to it. Ask the plugin instead.
- **The read:** `CallVendorRequest` vendor `downstream-keyer`, request `get_downstream_keyers`,
  `requestData {"view_name": ""}` (the main view). `responseData.downstream_keyers[]` has `name` and
  `scene`: the CURRENTLY keyed scene, `""` when the keyer is off. `scenes[]` is the keyer's list, not
  what is on air. Live 11.12.2026: keyer `CG`, list `[CG bridge]`, excludes `Moderatori`.
- **The grade:** screenshot each keyed scene as PNG and count pixels with alpha > 8.
  obs-websocket clears to transparent, so a cleared presenter page reads 0.0 (checked live on
  'CG bridge', 11.12.2026). A share of 0.5 % or more refuses (rc 1). An unreadable keyer list or
  screenshot also refuses (rc 2, fail-closed).
- **The password** comes from `OBS_PASSWORD` in the environment, never argv. The seam for tests is
  `CG_OVERLAY_CHECK_CMD`.
- **A refusal is cleared by presenter** (its CG cleared, the after-event `PRESENTER CG TEST` ask), never
  by switching the keyer off ourselves: the operator's DSK setup is the operator's.
- **With vswitcher** this check has nothing to ask: `scripts/vswitcher-e2e.sh` reads the CG layers from vswitcher, takes
  them off for the recording and puts them back.
