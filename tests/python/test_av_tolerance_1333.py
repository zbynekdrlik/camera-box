"""issue 1333 (owner ruling 17.9.2026 „av tolerancia ma byt 30ms!!!") — pins the ONE A/V
tolerance = 30 ms across every python consumer of the A/V verdict, and pins that the Discord
report classifies the A/V gate from the verdict's OWN recorded gate_pass / gate_tolerance_ms,
never re-deriving pass from the tolerance.

Mechanical half (plan items 1 + 3) only. The crate-root Rust authority
(`AV_OFFSET_GATE_TOLERANCE_MS = 30.0`) is pinned by `vstack:cambox/src/av_window.rs`'s own unit test
`tolerance_is_owner_ruling_30ms_1333` (CI-run). Here we pin the python side:

  - the live offset ALERT default (`avsync_lineup.OFFSET_ALARM_MS_DEFAULT`, issue 1331) = 30,
  - the operator measurement default (`av_sync_measure.py --threshold-ms default`) = 30,
    read from SOURCE TEXT because importing av_sync_measure.py pulls torch/obs_phase2 (absent on
    dev1) — the same reason avsync_lineup.py cross-references, never imports, that value,
  - both thresholds are EQUAL (one tolerance everywhere), and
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


def _measure_threshold_default():
    """The argparse default of av_sync_measure.py's --threshold-ms, read from source text
    (the module cannot be imported on dev1 — it pulls torch/obs_phase2)."""
    src = (_SCRIPTS / "av_sync_measure.py").read_text(encoding="utf-8")
    m = re.search(r'add_argument\(\s*"--threshold-ms"\s*,\s*type=int\s*,\s*default=(\d+)\s*\)', src)
    assert m, "could not find the --threshold-ms argparse default in av_sync_measure.py"
    return int(m.group(1))


# --- the single tolerance = 30 ms across every live-alert consumer -----------------------------


def test_lineup_offset_alarm_default_is_owner_ruling_30ms():
    assert al.OFFSET_ALARM_MS_DEFAULT == OWNER_RULING_TOLERANCE_MS


def test_measure_threshold_default_is_owner_ruling_30ms():
    assert _measure_threshold_default() == OWNER_RULING_TOLERANCE_MS


def test_both_live_thresholds_are_equal_one_tolerance_everywhere():
    # avsync_lineup.py cannot import av_sync_measure.py on dev1, so equality is pinned by the
    # source text — the design's explicit single-source contract for the live thresholds.
    assert (
        al.OFFSET_ALARM_MS_DEFAULT
        == _measure_threshold_default()
        == OWNER_RULING_TOLERANCE_MS
    )


# --- the report classifies from the verdict's OWN gate_pass / gate_tolerance_ms ----------------


