"""#24 — regression guard: recording-e2e.sh's ALL_CAMBOX default sweep MUST stay consistent with
the CANONICAL strih NDI-input->camera ACTIVE mapping (set-ndi-mapping.py active_map(), #399/#827).

The strih scene names ("Cam 1"/"Cam 3"/"Cam 5") are the SAME inversion as the NDI input labels
they show (.claude/skills/genlock/SKILL.md "strih NDI Input -> Camera Mapping (INVERTED)"): scene
"Cam N" renders input "NDI camN". #399 remapped 'Cam 1' from CAM4 to CAM3 *after*
recording-e2e.sh's sweep default was written, silently leaving the default WRONG (it would
attribute CAM3's frames to the "CAM4" label in the switch-schedule) and leaving CAM3 excluded from
zero-loss coverage even though its earlier exclusion reason (#301, cam3 SSH down) has since closed
— exactly the kind of hand-written-literal drift this test exists to catch.

#827 (2026-07-27, binding owner directive): BOTH sources of truth now DERIVE from the SAME
CAMERA_ACTIVE_SET (scripts/camera-set.sh) instead of a hardcoded literal, so a retirement is
membership-only and flows back into BOTH the mapping AND the sweep the moment CAMERA_ACTIVE_SET is
widened, with zero code changes -- issue 1216 (2026-08-28) is the actual proof: cam5/cam6/cam7,
retired in #827 (grabber cards returned, boxes powered off), are back in the default active set
now that a bigger splitter is fitted and the boxes are physically wired back in. Because
recording-e2e.sh's own CAMBOX_SWEEP default is now a bash command-substitution expression (not
static text), this test RESOLVES it for real by sourcing camera-set.sh and letting bash evaluate
it -- never regex-scraping a literal that no longer exists.
"""
import importlib.util
import re
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).parent
SCRIPTS = HERE.parent.parent / "scripts"

sys.path.insert(0, str(SCRIPTS))


def _load_set_ndi_mapping():
    """set-ndi-mapping.py's pure helpers are stdlib at import time (websocket-client is imported
    lazily, inside the WS helpers) — safe to load directly, no rig/OBS needed."""
    spec = importlib.util.spec_from_file_location("set_ndi_mapping", SCRIPTS / "set-ndi-mapping.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _camera_label(ndi_sender):
    """'CAM3 (usb)' -> 'CAM3' — the CAMBOX_SWEEP label format has no '(usb)' suffix."""
    return ndi_sender.split(" ", 1)[0]


def _scene_to_camera_from_active_map(active_set=None):
    """Derive {"Cam N": "CAMx"} from active_map()'s `NDI camN -> CAMx (usb)` pins (#827: filtered
    to CAMERA_ACTIVE_SET, not the full historical fact table), using the documented inversion
    (scene "Cam N" renders input "NDI camN" — same label, same N)."""
    m = _load_set_ndi_mapping()
    out = {}
    for ndi_input, sender in m.active_map(active_set):
        match = re.fullmatch(r"NDI cam(\d+)", ndi_input)
        assert match, f"unexpected NDI input label in active_map(): {ndi_input!r}"
        out[f"Cam {match.group(1)}"] = _camera_label(sender)
    return out


@pytest.mark.separate_layout  # issue 1569: the default set is strih-snv's cameras
def test_default_active_set_is_exactly_the_full_seven_camera_fleet_1216():
    """#827: cam5/cam6/cam7 were retired. #947: cam4 retired. #939 (2026-08-13): cam3
    re-activated. issue 1198 (2026-08-27, owner ruling): cam1 (#1110 "hardware-defective") and
    cam2 (#1170 "camera-under-test retired") are RESTORED -- both diagnoses were built from
    EPISODES, not a permanent card state, and a live journal check on all four cam boxes confirmed
    both cards are healthy today; the owner refused the physical swap outright. issue 1216
    (2026-08-28): a bigger splitter is fitted and cam5/cam6/cam7 are physically back in too.
    issue 1217 (same day): cam5 drops back out again -- a DEAD_PORT leg on the new splitter
    (flat static frame, siblings cam6/cam7 read colour). issue 1216 completion (2026-08-30,
    owner directive "kamery od 1-7 bezia" -- cameras 1 through 7 are running, after a physical
    cable reseat): a live check confirms cam4's capture chroma reads colour again (rough=2.9)
    and cam5's clears the ~7 healthy-baseline bar (rough=7.8, vs the DEAD_PORT rough=0.1 that
    retired it) -- BOTH rejoin CAMERA_ACTIVE_SET, so today's declared active (measured) fleet is
    the FULL seven cameras, for the first time simultaneously."""
    # issue 1413 (2026-10-12): cam1/cam4/cam6/cam7 moved to Poprad, the SNV default is cam2 cam3 cam5.
    canonical = _scene_to_camera_from_active_map()
    assert set(canonical.values()) == {"CAM2", "CAM3", "CAM5"}, canonical


