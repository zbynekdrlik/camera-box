"""issue 1575 (7.12.2026): a GPU the driver itself reports IDLE is not "under load".

stream-snv 20:48: P8 210 of 3105 MHz, utilization.gpu 19 %, encoder 0 %, `Clocks Event Reasons: Idle
Active`, no throttle reason. That is the desktop scanout with nothing encoding (restreamer had just
stopped publishing); the release E2E [0/8] read it as "below half of its max under load" and stopped.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "scripts"))
import bundle_state_output as bso  # noqa: E402
import stream_output_verdict as sov  # noqa: E402

_NOT = ", ".join(["Not Active"] * len(sov.GPU_THROTTLE_REASONS))


def test_the_read_asks_the_driver_for_its_idle_reason():
    assert "clocks_event_reasons.gpu_idle" in bso._GPU_FIELDS


def test_parse_gpu_csv_carries_the_idle_reason():
    row = bso.parse_gpu_csv(f"P8, 210, 3105, 19, {_NOT}, Active\n")
    assert row["ok"] is True and row["idle"] is True and row["reasons"] == []
    busy = bso.parse_gpu_csv(f"P2, 780, 3105, 97, {_NOT}, Not Active\n")
    assert busy["ok"] is True and busy["idle"] is False


def test_an_idle_gpu_is_not_graded_as_under_load():
    idle = {"ok": True, "pstate": "P8", "clock_mhz": 210, "clock_max_mhz": 3105, "util_pct": 19,
            "reasons": [], "idle": True}
    assert sov.grade_gpu([idle] * 10)["status"] == sov.OK


def test_a_busy_gpu_at_a_low_clock_still_fails():
    slow = {"ok": True, "pstate": "P2", "clock_mhz": 780, "clock_max_mhz": 3105, "util_pct": 40,
            "reasons": [], "idle": False}
    assert sov.grade_gpu([slow])["status"] == sov.FAULT
