"""issue 1333 (owner ruling 17.9.2026 „av tolerancia ma byt 30ms!!!") — pins the ONE A/V
tolerance = 30 ms across every python consumer of the A/V verdict, and pins that the Discord
report classifies the A/V gate from the verdict's OWN recorded gate_pass / gate_tolerance_ms,
never re-deriving pass from the tolerance.

Mechanical half (plan items 1 + 3) only. The crate-root Rust authority
(`AV_OFFSET_GATE_TOLERANCE_MS = 30.0`) is pinned by `vstack:cambox/src/av_window.rs`'s own unit test
`tolerance_is_owner_ruling_30ms_1333` (CI-run). Here we pin the python side:

  - the live offset ALERT default (`avsync_lineup.OFFSET_ALARM_MS_DEFAULT`, issue 1331) = 30,
  - e2e_discord_report.py renders the tolerance + gate glyph straight from the verdict block,
    so a HISTORICAL captured verdict (recorded gate_tolerance_ms=90.0) still reports ±90 with its
    OWN recorded gate_pass, while a synthetic 30.0 verdict reports ±30 — the report never
    re-derives pass from the tolerance.
"""
import pathlib
import re
import sys

_SCRIPTS = pathlib.Path(__file__).resolve().parents[2] / "scripts"
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))

import avsync_lineup as al  # noqa: E402

OWNER_RULING_TOLERANCE_MS = 30


# --- the single tolerance = 30 ms across every live-alert consumer -----------------------------


def test_lineup_offset_alarm_default_is_owner_ruling_30ms():
    assert al.OFFSET_ALARM_MS_DEFAULT == OWNER_RULING_TOLERANCE_MS


# --- the report classifies from the verdict's OWN gate_pass / gate_tolerance_ms ----------------


