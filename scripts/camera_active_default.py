#!/usr/bin/env python3
"""Issue 1569: the DEFAULT measured camera set, read from the home strih's fact file.

The default CAMERA_ACTIVE_SET is the home strih's cameras (scripts/strih-boxes/strih-snv.env
STRIH_CAMERAS, as cam names), so the rig layout (scripts/rig_layout.py, `separate` or `joint`) decides it
through the one fact file every other consumer reads. scripts/camera-set.sh derives the bash default the
same way (_camera_set_home_cameras); the standalone python scripts that self-default CAMERA_ACTIVE_SET
(set-ndi-mapping.py, latency_pins_snapshot.py, phase_sync_calibrate.py, phase_sync_active_floor_check.py,
phase_sync_reanchor.py) call active_set_from_env() instead of carrying their own literal.

STRIH_BOXES_DIR overrides the fact directory (the test seam, as in scripts/lib/strih-box-facts.sh).
A missing file, a missing or repeated STRIH_CAMERAS line, `none` or a word that is not a camera number
raises: a default measured set is never guessed.
"""
from __future__ import annotations

import os
import re
from pathlib import Path

HOME_STRIH_BOX = "strih-snv"
_CAMERA_NUMBER = re.compile(r"[123456789][0123456789]{0,1}")


def facts_dir() -> Path:
    env = os.environ.get("STRIH_BOXES_DIR", "")
    return Path(env) if env else Path(__file__).resolve().parent / "strih-boxes"


def default_active_set() -> str:
    """`cam2 cam3 cam5` style: the home strih's STRIH_CAMERAS as cam names, in the file's order."""
    path = facts_dir() / f"{HOME_STRIH_BOX}.env"
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError as e:
        raise RuntimeError(f"camera_active_default: cannot read {path}: {e}") from e
    values = [line[len("STRIH_CAMERAS="):] for line in lines if line.startswith("STRIH_CAMERAS=")]
    if len(values) != 1:
        raise RuntimeError(f"camera_active_default: {path} has {len(values)} STRIH_CAMERAS lines, not 1")
    words = values[0].split()
    if not words or not all(_CAMERA_NUMBER.fullmatch(w) for w in words):
        raise RuntimeError(f"camera_active_default: {path} STRIH_CAMERAS '{values[0]}' names no camera "
                           "(the home strih must list its cameras)")
    return " ".join(f"cam{w}" for w in words)


def active_set_from_env() -> str:
    """$CAMERA_ACTIVE_SET when the caller exported it (even empty, as before), else the default."""
    env = os.environ.get("CAMERA_ACTIVE_SET")
    return env if env is not None else default_active_set()


if __name__ == "__main__":
    print(default_active_set())
