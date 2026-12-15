"""issue 1580 (owner 15.12.2026): restreamer uses the rig only at night, 00:00-07:00 local time.

Owner: "navrhujem aby restreamer mohol robit svoje veci len od 00:00 do 7:00 v noci lebo stale ked sme
pri rigu a chceme nieco robit tak napises ze nemozme lebo restreamer prave nieco dlhe hodiny musi riesit".
The lease itself refuses a hold that starts or ends outside the window; a camera-box booking is the
one way past it. The real write logic runs against the real bash lock on a temp lease dir.
"""
from __future__ import annotations

import json
import pathlib
import sys
from datetime import datetime, timezone

import pytest

SCRIPTS = pathlib.Path(__file__).resolve().parents[2] / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import rig_lease_booking as rlb  # noqa: E402
import rig_lease_write as rlw  # noqa: E402

RESTREAMER = "zbynekdrlik/restreamer"
WINDOW = "00:00-07:00 Europe/Bratislava"


def _utc(text):
    return datetime.strptime(text, "%Y-%m-%d %H:%M").replace(tzinfo=timezone.utc)


def _acquire(lease, now, **over):
    body = {"repo": RESTREAMER, "run_id": "7", "run_url": "https://github.com/zbynekdrlik/restreamer/actions/runs/7",
            "job": "e2e-obs-youtube-test", "max_hold_s": 3600, "reason": "e2e of PR 451"}
    body.update(over)
    return rlw.acquire(str(lease), {k: v for k, v in body.items() if v is not None}, 1800, now)


# CET is UTC+1, CEST is UTC+2: the same local night in both
@pytest.mark.parametrize("now,hold,ok", [
    ("2026-12-15 22:59", 3600, False),   # 23:59 local
    ("2026-12-15 23:00", 3600, True),    # 00:00
    ("2026-12-16 05:00", 3600, True),    # 06:00, ends 07:00 exactly
    ("2026-12-16 05:01", 3600, False),   # would end 07:01
    ("2026-12-16 06:00", 60, False),     # 07:00 is day
    ("2026-12-16 12:00", 60, False),
    ("2026-07-15 22:00", 3600, True),    # 00:00 summer time
    ("2026-07-16 04:30", 3600, False),   # 06:30 summer time, ends 07:30
])
def test_restreamer_holds_only_inside_the_night(tmp_path, now, hold, ok):
    assert rlb.admit(str(tmp_path / "lock"), RESTREAMER, "7", hold, _utc(now)).ok is ok


@pytest.mark.parametrize("repo", ["zbynekdrlik/camera-box", "zbynekdrlik/songplayer"])
def test_no_other_project_has_a_window(tmp_path, repo):
    assert rlb.admit(str(tmp_path / "lock"), repo, "7", 600, _utc("2026-12-16 12:00")).ok


def test_a_daytime_acquire_is_refused_names_the_window_and_is_recorded_as_an_ask(tmp_path):
    lease = tmp_path / "lock"
    now = datetime.now(timezone.utc).replace(hour=11, minute=0, second=0, microsecond=0)
    reply = _acquire(lease, now)
    assert (reply.status, reply.payload["error"], reply.payload["window"]) == (403, "booking_required", WINDOW)
    assert not lease.exists()
    (ask,) = rlb.view(str(lease), now)["asks"]
    assert (ask["repo"], ask["kind"], ask["window"]) == (RESTREAMER, "acquire", WINDOW)


def test_a_legacy_daytime_acquire_is_refused_too(tmp_path):
    reply = _acquire(tmp_path / "lock", _utc("2026-12-16 12:00"), max_hold_s=None, reason=None, expected_secs=5400)
    assert (reply.status, reply.payload["window"]) == (403, WINDOW)


def test_a_camera_box_booking_opens_the_day_for_a_hold_inside_the_ceiling(tmp_path):
    lease = tmp_path / "lock"
    now = datetime.now(timezone.utc).replace(hour=11, minute=0, second=0, microsecond=0)
    rlb.grant(str(lease), repo=RESTREAMER, max_hold_s=3600, reason="owner allowed it",
              outside_window=True, now=now)
    reply = _acquire(lease, now)
    assert reply.status == 200, reply.payload
    (booking,) = json.loads(pathlib.Path(rlb.bookings_path(str(lease))).read_text())["bookings"]
    assert booking["used_by"] == "7"


def test_an_extend_is_judged_from_the_acquire_not_from_the_moment_it_asks(tmp_path):
    lease = str(tmp_path / "lock")
    start = _utc("2026-12-16 05:00")                       # 06:00 local
    asked = _utc("2026-12-16 05:50")
    assert rlb.admit(lease, RESTREAMER, "7", 3600, asked, start=start).ok        # ends 07:00
    assert not rlb.admit(lease, RESTREAMER, "7", 4200, asked, start=start).ok    # ends 07:10


def test_an_unreadable_time_zone_refuses(tmp_path, monkeypatch):
    monkeypatch.setattr(rlb, "WINDOW_TZ", "No/Such_Zone")
    assert not rlb.admit(str(tmp_path / "lock"), RESTREAMER, "7", 600, _utc("2026-12-16 00:30")).ok


def test_a_booking_for_a_long_night_never_opens_the_day(tmp_path):
    """Granted in the evening, valid 24 h: it waives the ceiling, the window only when it says so."""
    lease = str(tmp_path / "lock")
    rlb.grant(lease, repo=RESTREAMER, max_hold_s=7200, reason="long soak tonight", now=_utc("2026-12-15 19:00"))
    assert rlb.admit(lease, RESTREAMER, "7", 7200, _utc("2026-12-16 00:30")).ok
    assert not rlb.admit(lease, RESTREAMER, "7", 3600, _utc("2026-12-16 11:00")).ok
    assert not rlb.admit(lease, RESTREAMER, "7", 7200, _utc("2026-12-16 05:00")).ok   # ends 08:00


def test_a_daytime_booking_is_bound_to_the_run_that_used_it(tmp_path):
    lease, now = str(tmp_path / "lock"), _utc("2026-12-16 11:00")
    rlb.grant(lease, repo=RESTREAMER, max_hold_s=7200, reason="night", now=now)
    day = rlb.grant(lease, repo=RESTREAMER, max_hold_s=7200, reason="day", outside_window=True, now=now)
    assert rlb.bind(lease, RESTREAMER, "7", 3600, now)
    used = {b["id"]: b["used_by"] for b in rlb.view(lease, now)["bookings"]}
    assert used[day["id"]] == "7" and list(used.values()).count("7") == 1


def test_the_grant_command_says_when_the_window_still_holds(tmp_path, capsys):
    base = ["grant", "--lease-dir", str(tmp_path / "lock"), "--repo", RESTREAMER, "--max-hold-s", "7200",
            "--reason", "long soak"]
    assert rlb.main(base) == 0
    said = capsys.readouterr()
    assert WINDOW in said.err and "--outside-window" in said.err
    assert json.loads(said.out)["outside_window"] is False
    assert rlb.main(base + ["--outside-window"]) == 0
    said = capsys.readouterr()
    assert said.err == "" and json.loads(said.out)["outside_window"] is True


@pytest.mark.parametrize("now,status", [("2026-12-16 04:45", 403), ("2026-12-16 04:30", 200)])
def test_a_legacy_acquire_is_judged_on_the_time_it_can_really_hold(tmp_path, now, status):
    """05:45 local + expected_secs 5400 = 07:15: its heartbeat may keep the lease that long."""
    reply = _acquire(tmp_path / "lock", _utc(now), max_hold_s=None, reason=None, expected_secs=5400)
    assert reply.status == status, reply.payload
