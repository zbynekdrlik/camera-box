"""issue 1565 part 2: the delete DECISION of scripts/strih-recordings-keep.sh (owner 29.11.2026: both
strih boxes keep only the last two operator recordings; ROZHODNUTE after the review the same day: count
SERVICE DAYS, never files, so parts of one service and test recordings can't push out a service).

`srk_plan NOW KEEP RECORD...` is the pure plan: one record per directory entry (`<type> <dev:ino>
<size> <mtime> <name>`, what `find` prints), the rows in SRK_PLAN. A row is DELETE only on a positive
proof; anything odd refuses the whole plan (rc 1, no rows). The real script is sourced under
`set -euo pipefail`; records reach bash as ARGUMENTS, so a name may hold any byte but NUL.
"""
import datetime
import pathlib
import re
import os
import subprocess
from zoneinfo import ZoneInfo

import pytest

REPO = pathlib.Path(__file__).resolve().parents[2]
SCRIPT = REPO / "scripts" / "strih-recordings-keep.sh"
RETENTION = REPO / "scripts" / "strih-recordings-retention.sh"
GIB = 1 << 30
GB = 10 ** 9
ZONE = ZoneInfo("Europe/Bratislava")
NOW = int(datetime.datetime(2026, 11, 30, 5, 30, tzinfo=ZONE).timestamp())


def _epoch(stem, fold=0):
    return int(datetime.datetime.strptime(stem, "%Y-%m-%d %H-%M-%S").replace(tzinfo=ZONE, fold=fold).timestamp())


def rec(name, size=20 * GIB, mtime=None, kind="f", ident="1:1"):
    if mtime is None:
        mtime = _epoch(name[:19]) + 3600
    return "%s %s %s %s.0000000000 %s" % (kind, ident, size, mtime, name)


def plan(records, keep="2", now=NOW):
    """-> (rc, {name: row kind}, stderr, the raw rows)."""
    r = subprocess.run(
        ["bash", "-c", 'set -euo pipefail; . "$1"; shift; rc=0; srk_plan "$@" || rc=$?; '
                       'printf "%s\\0" "$rc" ${SRK_PLAN[@]+"${SRK_PLAN[@]}"}', "t", str(SCRIPT), str(now), keep, *records],
        capture_output=True, timeout=60, env=dict(os.environ, TZ="America/New_York", TZDIR="/nowhere"))
    assert r.returncode == 0, r.stderr.decode()
    parts = r.stdout.decode("utf-8", "surrogateescape").split("\0")[:-1]
    rows = [p.split(" ", 4) for p in parts[1:]]
    return int(parts[0]), {row[4]: row[0] for row in rows}, r.stderr.decode(), rows


NINE = ["2026-11-01 09-58-00.mkv", "2026-11-04 17-58-00.mkv", "2026-11-08 09-58-00.mkv", "2026-11-11 17-58-00.mkv",
        "2026-11-15 09-58-00.mkv", "2026-11-18 17-58-00.mkv", "2026-11-22 09-58-00.mkv", "2026-11-25 17-58-30.mkv",
        "2026-11-29 09-58-29.mkv"]


def test_two_of_nine_are_kept_whatever_the_listing_order():
    for records in (NINE, NINE[::-1], NINE[4:] + NINE[:4]):
        rc, got, err, rows = plan([rec(n) for n in records])
        assert rc == 0, err
        assert [n for n in NINE if got[n] == "KEEP"] == NINE[-2:]
        assert [n for n in NINE if got[n] == "DELETE"] == NINE[:-2]
        # oldest first: an interrupted run has removed the oldest ones
        assert [r[4] for r in rows if r[0] == "DELETE"] == NINE[:-2]


@pytest.mark.parametrize("keep,kept", [("2", 2), ("3", 3), ("8", 8), ("9", 9), ("10", 9), ("99", 9)])
def test_exactly_the_keep_count_of_service_days_is_kept(keep, kept):
    rc, got, err, _ = plan([rec(n) for n in NINE], keep=keep)
    assert rc == 0, err
    assert sum(v == "KEEP" for v in got.values()) == kept
    assert sum(v == "DELETE" for v in got.values()) == 9 - kept


@pytest.mark.parametrize("count", [0, 1, 2])
def test_nothing_is_deleted_with_at_most_two_recordings(count):
    rc, got, err, _ = plan([rec(n) for n in NINE[:count]])
    assert rc == 0, err
    assert list(got.values()) == ["KEEP"] * count


@pytest.mark.parametrize("keep", ["", "0", "1", "-2", "+2", "02", "08", "100", "2.0", "0x2", "two", " 2", "2 ", "2\n",
                                  "99999999999999999999", "٢"])
def test_a_bad_keep_count_refuses(keep):
    rc, got, err, _ = plan([rec(n) for n in NINE], keep=keep)
    assert rc != 0 and got == {}
    assert "STRIH_RECORDINGS_KEEP" in err


@pytest.mark.parametrize("now", ["", "x", "-5", "1e9", "99999999999999999999"])
def test_an_unreadable_clock_refuses(now):
    rc, got, err, _ = plan([rec(n) for n in NINE], now=now)
    assert rc != 0 and got == {}, err


def test_the_cutoff_is_the_name_never_the_mtime():
    # the mtimes keep the order of the names (anything else refuses), but put a kept day on another date
    recs = [rec("2026-11-22 09-00-00.mkv"), rec("2026-11-25 20-00-00.mkv", mtime=_epoch("2026-11-26 12-00-00")),
            rec("2026-11-26 08-00-00.mkv", size=2 * GIB, mtime=_epoch("2026-11-26 13-00-00")), rec(NINE[-1])]
    rc, got, err, _ = plan(recs)
    assert rc == 0, err
    assert list(got.values()).count("DELETE") == 1 and got["2026-11-22 09-00-00.mkv"] == "DELETE"


def test_the_size_floor_is_exactly_one_gib():
    old = "2026-11-01 09-58-00.mkv"
    rest = [rec(n) for n in NINE[-2:]]
    assert plan([rec(old, size=GIB)] + rest)[1][old] == "DELETE"
    assert plan([rec(old, size=GIB - 1)] + rest)[1][old] == "IGNORE"
    # a small (E2E) file is no service, however late it is
    rc, got, _, _ = plan([rec(n) for n in NINE[-3:]] + [rec("2026-11-29 23-00-00.mkv", size=500 << 20)])
    assert rc == 0
    assert [got[n] for n in NINE[-3:]] == ["DELETE", "KEEP", "KEEP"]


@pytest.mark.parametrize("name", [
    "strih700105.mkv", "2026-11-01 09-58-00.mkv.part", "2026-11-01 09-58-00 (2).mkv", "2026-11-01 09-58-00.MKV",
    "2026-11-01 09-58-00.avi", "2026-11-01_09-58-00.mkv", " 2026-11-01 09-58-00.mkv", "x2026-11-01 09-58-00.mkv",
    "-rf", "--execute", "*", "2026-11-01 09-58-0?.mkv", "a\nb.mkv", "2026-11-01 09-58-00.mkv\n",
    "\n2026-11-01 09-58-00.mkv", "$(touch pwned).mkv", "tab\there", "\udcff\udcfe.mkv",
    "２026-11-01 09-58-00.mkv", "2026-11-01 09-58-00xmkv",
])
def test_any_other_name_is_ignored(name):
    rc, got, err, _ = plan([rec(name, mtime=NOW - 99999)] + [rec(n) for n in NINE])
    assert rc == 0, err
    assert got[name] == "IGNORE"
    assert sum(v == "DELETE" for v in got.values()) == 7


@pytest.mark.parametrize("kind", ["d", "l", "p", "s", "b", "c", "U"])
def test_anything_but_a_regular_file_is_ignored(kind):
    # a symlink / directory with a recording's name is neither deleted nor counted as a kept recording
    rc, got, err, _ = plan([rec(NINE[0], kind=kind), rec("2026-11-29 20-00-00.mkv", kind=kind)] + [rec(n) for n in NINE[-3:]])
    assert rc == 0, err
    assert got[NINE[0]] == got["2026-11-29 20-00-00.mkv"] == "IGNORE"
    assert [got[n] for n in NINE[-3:]] == ["DELETE", "KEEP", "KEEP"]


@pytest.mark.parametrize("ext", ["mkv", "mp4", "mov"])
def test_the_three_containers_are_recordings(ext):
    old = "2026-11-01 09-58-00." + ext
    assert plan([rec(old)] + [rec(n) for n in NINE[-2:]])[1][old] == "DELETE"


@pytest.mark.parametrize("bad,why", [
    (rec("2026-02-30 10-00-00.mkv", mtime=NOW - 99999), "calendar"),
    (rec("2026-13-01 10-00-00.mkv", mtime=NOW - 99999), "calendar"),
    (rec("2026-00-10 10-00-00.mkv", mtime=NOW - 99999), "calendar"),
    (rec("2026-11-01 24-00-00.mkv", mtime=NOW - 99999), "calendar"),
    (rec("2026-11-01 10-60-00.mkv", mtime=NOW - 99999), "calendar"),
    (rec("2026-11-01 10-00-60.mkv", mtime=NOW - 99999), "calendar"),
    (rec("2025-02-29 10-00-00.mkv", mtime=NOW - 99999), "calendar"),
    (rec("2026-11-30 05-30-01.mkv", mtime=NOW), "future"),
    (rec("2026-11-29 12-00-00.mkv", mtime=NOW + 1), "future"),
    (rec("2026-11-01 09-58-00.mp4"), "same start"),
    (rec("2026-11-13 10-00-00.mkv", mtime=_epoch("2026-11-13 10-00-00") - 61), "does not match"),
    (rec("2026-11-13 10-00-00.mkv", mtime=_epoch("2026-11-13 10-00-00") + 86401), "does not match"),
    (rec("2026-11-28 12-00-00.mkv", mtime=_epoch("2026-11-29 11-00-00")), "different order"),
    (rec("2026-11-28 12-00-00.mkv", mtime=_epoch(NINE[-1][:19]) + 3600), "different order"),
    ("f 1:1 notasize 5.0 2026-11-10 10-00-00.mkv", "unreadable"),
    ("f 1:1 5 2026-11-10 10-00-00.mkv", "unreadable"),
    ("f 1:1 99999999999999999999 5.0 x", "unreadable"),
    ("f 1:1 1234567890123456 5.0000000000 x", "unreadable"),
    ("f 1 5 5.0 x", "unreadable"),
    ("", "unreadable"),
])
def test_odd_input_refuses_the_whole_plan(bad, why):
    for records in ([bad] + [rec(n) for n in NINE], [rec(n) for n in NINE] + [bad]):
        rc, got, err, _ = plan(records)
        assert rc != 0 and got == {}, (bad, got)
        assert why in err, err


def test_the_mtime_limits_themselves_are_accepted():
    for delta in (-60, 86400):
        n = "2026-11-13 10-00-00.mkv"
        rc, got, err, _ = plan([rec(n, mtime=_epoch(n[:19]) + delta)] + [rec(x) for x in NINE[-2:]])
        assert rc == 0 and got[n] == "DELETE", err


def test_a_tie_of_a_recording_and_a_small_file_is_no_tie():
    rc, got, err, _ = plan([rec(n) for n in NINE[-3:]] + [rec(NINE[-3][:-3] + "mp4", size=GIB - 1)])
    assert rc == 0, err
    assert got[NINE[-3]] == "DELETE"


def test_a_failing_date_command_refuses():
    r = subprocess.run(
        ["bash", "-c", 'set -euo pipefail; . "$1"; shift; date() { return 1; }; rc=0; srk_plan "$@" || rc=$?; '
                       'echo "rc=$rc rows=${#SRK_PLAN[@]}"', "t", str(SCRIPT), str(NOW), "2", *[rec(n) for n in NINE]],
        capture_output=True, text=True, timeout=60)
    assert r.stdout.strip() == "rc=1 rows=0", r.stdout + r.stderr


def test_a_date_command_that_normalises_an_impossible_date_refuses():
    r = subprocess.run(
        ["bash", "-c", 'set -euo pipefail; . "$1"; shift; date() { echo "%d +0100 7 2026-03-02 10-00-00"; }; rc=0; '
                       'srk_plan "$@" || rc=$?; echo "rc=$rc rows=${#SRK_PLAN[@]}"' % (NOW - 99999), "t",
         str(SCRIPT), str(NOW), "2", rec("2026-02-30 10-00-00.mkv", mtime=NOW - 99999)],
        capture_output=True, text=True, timeout=60)
    assert r.stdout.strip() == "rc=1 rows=0", r.stdout + r.stderr


def test_a_date_command_that_fails_after_a_good_answer_refuses():
    out, err = _with('date() { command date "$@"; return 1; }')
    assert out == "rc=1 rows=0", out + err


@pytest.mark.parametrize("answer", ["", "5", "x +0100 7 2026-11-29 09-58-29", "5 +0100 8 2026-11-29 09-58-29",
                                    "5 0100 7 2026-11-29 09-58-29", "5 +0100 7 2026-11-29 09:58:29", "5 +0100 7 2026-11-29 09-58-29 x"])
def test_an_odd_answer_of_date_refuses(answer):
    out, err = _with("date() { echo '%s'; }" % answer, [rec(NINE[-1])])
    assert out == "rc=1 rows=0", out + err


# --- service days, not files (ROZHODNUTE 29.11.2026) -----------------------------------------------------

SUN = ["2026-11-01", "2026-11-08", "2026-11-15", "2026-11-22", "2026-11-29"]
WED = ["2026-11-04", "2026-11-11", "2026-11-18", "2026-11-25"]


def service(date, size=20 * GIB):
    return rec("%s %s.mkv" % (date, "09-58-00" if date in SUN else "17-58-00"), size=size)


def deleted(records, keep="2", now=NOW):
    rc, got, err, _ = plan(records, keep, now)
    assert rc == 0, err
    return sorted(n for n, k in got.items() if k == "DELETE")


def parts(date, start, count, minutes=15, size=2 * GIB):
    t = datetime.datetime.strptime("%s %s" % (date, start), "%Y-%m-%d %H-%M-%S")
    out = []
    for i in range(count):
        stem = (t + datetime.timedelta(minutes=minutes * i)).strftime("%Y-%m-%d %H-%M-%S")
        out.append(rec(stem + ".mkv", size=size, mtime=_epoch(stem) + minutes * 60))
    return out


def test_fifteen_minute_parts_of_one_service_never_push_out_another():
    old, last = parts("2026-11-25", "17-45-00", 9), parts("2026-11-29", "09-45-00", 10)
    assert deleted(old + last) == []
    gone = parts("2026-11-22", "09-45-00", 10)
    assert deleted(gone + old + last) == sorted(r.split(" ", 4)[4] for r in gone)


def test_a_stopped_and_restarted_service_is_one_day_and_every_part_stays():
    # 18.11.2026 on stream-pp: 17:58 2.3 GB and 18:14 12.9 GB
    two = [rec("2026-11-18 17-58-00.mkv", size=2300 * 10 ** 6, mtime=_epoch("2026-11-18 18-13-00")),
           rec("2026-11-18 18-14-00.mkv", size=12900 * 10 ** 6)]
    three = [rec("2026-11-22 09-00-00.mkv", size=5 * GB, mtime=_epoch("2026-11-22 09-30-00")),
             rec("2026-11-22 09-31-00.mkv", size=3 * GB, mtime=_epoch("2026-11-22 10-00-00")),
             rec("2026-11-22 10-01-00.mkv", size=3 * GB)]
    assert deleted(two + three) == []
    assert deleted([service("2026-11-15")] + two + three) == ["2026-11-15 09-58-00.mkv"]


def test_nothing_from_the_cutoff_date_is_deleted_whatever_its_time_or_size():
    early = rec("2026-11-25 00-00-00.mkv", size=GIB, mtime=_epoch("2026-11-25 01-00-00"))
    late = rec("2026-11-25 23-59-59.mkv", size=GIB, mtime=_epoch("2026-11-26 01-00-00"))
    before = rec("2026-11-24 23-59-59.mkv", size=GIB, mtime=_epoch("2026-11-25 00-30-00"))
    assert deleted([before, early, service("2026-11-25"), late, service("2026-11-29")]) == ["2026-11-24 23-59-59.mkv"]


def test_a_recording_over_midnight_belongs_to_the_day_it_started():
    night = rec("2026-11-28 23-30-00.mkv", mtime=_epoch("2026-11-29 08-30-00"))
    # its nine hours reach into the Sunday window, but it started on a Saturday
    assert deleted([service("2026-11-22"), service("2026-11-25"), night]) == []
    assert deleted([service("2026-11-18"), service("2026-11-22"), service("2026-11-25"), night]) == ["2026-11-18 17-58-00.mkv"]
    over = rec("2026-11-25 20-59-59.mkv", mtime=_epoch("2026-11-26 04-00-00"))
    assert deleted([service("2026-11-18"), service("2026-11-22"), over]) == ["2026-11-18 17-58-00.mkv"]


@pytest.mark.parametrize("date,first", [
    ("2026-11-29", "14-30-00"), ("2026-11-29", "02-00-00"), ("2026-11-25", "10-00-00"), ("2026-11-25", "21-00-00"),
    ("2026-11-24", "09-58-00"), ("2026-11-26", "17-58-00"), ("2026-11-27", "17-58-00"), ("2026-11-28", "09-58-00"),
])
def test_bench_and_e2e_files_never_push_out_a_service(date, first):
    """4 x 1.6 GB of the VBAN bench and several E2E files, outside the windows or on another weekday."""
    base = [service(d) for d in ("2026-11-15", "2026-11-18", "2026-11-22")]
    bench = parts(date, first, 4, minutes=5, size=1600 * 10 ** 6)
    e2e = parts(date, "23-00-00", 5, minutes=5, size=500 * 10 ** 6)
    assert deleted(base) == ["2026-11-15 09-58-00.mkv"]
    assert deleted(base + bench + e2e) == ["2026-11-15 09-58-00.mkv"]
    # even far more than a service's size, as long as it didn't start in a window
    assert deleted(base + parts(date, first, 4, minutes=5, size=9 * GB)) == ["2026-11-15 09-58-00.mkv"]


def test_a_bench_inside_a_service_window_is_too_small_to_count():
    base = [service(d) for d in ("2026-11-15", "2026-11-18", "2026-11-22")]
    assert deleted(base + parts("2026-11-29", "10-00-00", 4, minutes=5, size=1600 * 10 ** 6)) == ["2026-11-15 09-58-00.mkv"]


def test_an_event_on_another_weekday_is_no_service_and_goes_once_it_is_older():
    event = rec("2026-11-20 18-00-00.mkv", size=40 * GIB)      # a Friday
    assert deleted([event, service("2026-11-22")]) == []
    assert deleted([service("2026-11-18"), event, service("2026-11-22")]) == []
    assert deleted([event, service("2026-11-22"), service("2026-11-25")]) == ["2026-11-20 18-00-00.mkv"]


@pytest.mark.parametrize("days", [[], ["2026-11-29"]])
def test_with_fewer_than_n_service_days_nothing_is_deleted(days):
    tests = [r for d in ("2026-11-02", "2026-11-03", "2026-11-05", "2026-11-06") for r in parts(d, "10-00-00", 3)]
    assert deleted(tests + [service(d) for d in days]) == []


@pytest.mark.parametrize("total,counts", [(10 * GB - 1, False), (10 * GB, True), (10 * GB + 1, True)])
def test_a_service_day_needs_ten_decimal_gigabytes_started_in_the_window(total, counts):
    base = [service("2026-11-18"), service("2026-11-22")]
    two = [rec("2026-11-25 17-00-00.mkv", size=4 * GB, mtime=_epoch("2026-11-25 17-50-00")),
           rec("2026-11-25 18-00-00.mkv", size=total - 4 * GB)]
    want = ["2026-11-18 17-58-00.mkv"] if counts else []
    assert deleted(base + two) == want
    # what started outside the window, or is below 1 GiB, adds nothing
    extra = [rec("2026-11-25 14-59-59.mkv", size=50 * GB, mtime=_epoch("2026-11-25 16-00-00")),
             rec("2026-11-25 19-30-00.mkv", size=GIB - 1, mtime=_epoch("2026-11-25 20-00-00"))]
    assert deleted(base + two + extra) == want


@pytest.mark.parametrize("stem,counts", [
    ("2026-11-29 06-59-59", False), ("2026-11-29 07-00-00", True), ("2026-11-29 13-59-59", True), ("2026-11-29 14-00-00", False),
    ("2026-11-25 14-59-59", False), ("2026-11-25 15-00-00", True), ("2026-11-25 20-59-59", True), ("2026-11-25 21-00-00", False),
    ("2026-11-25 09-58-00", False), ("2026-11-29 17-58-00", False), ("2026-11-28 09-58-00", False), ("2026-11-26 17-58-00", False),
])
def test_the_service_windows_to_the_second(stem, counts):
    base = [service("2026-11-18"), service("2026-11-22")]
    assert deleted(base + [rec(stem + ".mkv")]) == (["2026-11-18 17-58-00.mkv"] if counts else [])


def test_ignored_files_never_change_what_is_deleted():
    base = [service(d) for d in SUN + WED]
    want = deleted(base)
    assert len(want) == 7
    noise = [rec("2026-11-29 12-00-00 (2).mkv", mtime=NOW - 9999), rec("2026-11-25 19-00-00 (3).mkv", mtime=NOW - 9999),
             rec("2026-11-29 12-00-00.mkv", size=GIB - 1), rec("2026-11-25 18-30-00.mp4", size=GIB - 1),
             rec("2026-11-29 12-30-00.mkv", kind="l"), rec("2026-11-29 12-30-00.mov", kind="d"),
             rec("2026-11-29 12-00-00.avi", size=90 * GIB), rec("strih700105.mkv", size=90 * GIB, mtime=NOW - 1),
             rec("2026-02-30 10-00-00.mkv", size=GIB - 1, mtime=1), rec("2099-01-04 10-00-00.mkv", size=5, mtime=NOW + 999999),
             rec("2026-11-08 09-58-00.mp4", size=GIB - 1, mtime=5)]
    for one in noise:
        assert deleted(base + [one]) == want, one
        assert deleted([one] + base) == want, one
    assert deleted(base + noise) == want


def test_the_same_date_may_be_out_of_mtime_order():
    """One date always shares one fate, so its order inside the day decides nothing."""
    a = rec("2026-11-22 09-00-00.mkv", mtime=_epoch("2026-11-22 12-00-00"))
    b = rec("2026-11-22 10-00-00.mkv", mtime=_epoch("2026-11-22 11-00-00"))
    c = rec("2026-11-22 11-30-00.mkv", mtime=_epoch("2026-11-22 12-00-00"))
    assert deleted([a, b, c, service("2026-11-25"), service("2026-11-29")]) == sorted(
        r.split(" ", 4)[4] for r in (a, b, c))


def test_two_dates_out_of_mtime_order_refuse_even_by_a_tenth_of_a_microsecond():
    a, b = "2026-11-28 23-00-00.mkv", "2026-11-29 01-00-00.mkv"
    t = _epoch("2026-11-29 02-00-00")
    for fa, fb, ok in (("0000000001", "0000000000", False), ("0000000000", "0000000000", False), ("0000000000", "0000000001", True)):
        recs = ["f 1:1 %d %d.%s %s" % (2 * GIB, t, fa, a), "f 1:1 %d %d.%s %s" % (2 * GIB, t, fb, b)]
        for order in (recs, recs[::-1]):
            rc, got, err, _ = plan(order + [service("2026-11-15"), service("2026-11-18"), service("2026-11-22")])
            assert (rc == 0) == ok, (fa, fb, err)
    # dates that are not neighbours in the listing either: every older day against every newer one
    far = rec("2026-11-27 23-00-00.mkv", size=2 * GIB, mtime=_epoch("2026-11-28 22-59-00"))
    mid = rec("2026-11-28 08-00-00.mkv", size=2 * GIB, mtime=_epoch("2026-11-28 23-30-00"))
    last = rec("2026-11-29 00-10-00.mkv", size=2 * GIB, mtime=_epoch("2026-11-28 22-59-30") + 4300)
    assert plan([far, mid, last])[0] == 0
    last = rec("2026-11-28 22-00-00.mkv", size=2 * GIB, mtime=_epoch("2026-11-28 22-58-00"))
    assert plan([far, mid, last])[0] != 0


def test_a_newer_date_must_be_later_than_every_file_of_an_older_one():
    """The last file of the older date is early enough, its first file isn't."""
    a1 = rec("2026-11-28 22-00-00.mkv", mtime=_epoch("2026-11-29 03-00-00"))
    a2 = rec("2026-11-28 22-30-00.mkv", mtime=_epoch("2026-11-29 01-00-00"))
    b = rec("2026-11-29 00-30-00.mkv", mtime=_epoch("2026-11-29 02-00-00"))
    for recs in ([a1, a2, b], [b, a2, a1]):
        rc, got, err, _ = plan(recs)
        assert rc != 0 and got == {} and "different order" in err, err
    assert plan([a2, b])[0] == 0


def test_a_remux_pair_refuses_because_it_would_count_twice():
    half = rec("2026-11-29 10-00-00.mkv", size=6 * GB)
    rc, got, err, _ = plan([service("2026-11-18"), service("2026-11-22"), service("2026-11-25"), half,
                            rec("2026-11-29 10-00-00.mp4", size=6 * GB)])
    assert rc != 0 and got == {} and "same start" in err and "another directory" in err, err


# --- daylight saving time -----------------------------------------------------------------------------------

@pytest.mark.parametrize("sunday,wednesday", [("2026-03-29", "2026-04-01"), ("2026-10-25", "2026-10-28")])
def test_the_dates_and_windows_are_right_on_both_dst_days(sunday, wednesday):
    now = _epoch(wednesday + " 23-59-00") + 86400
    older = rec("%s 09-58-00.mkv" % (datetime.date.fromisoformat(sunday) - datetime.timedelta(days=7)))
    for start in ("07-00-00", "13-59-59"):
        assert deleted([older, rec("%s %s.mkv" % (sunday, start)), rec(wednesday + " 17-58-00.mkv")], now=now) == [
            older.split(" ", 4)[4]]
    for start in ("06-59-59", "14-00-00"):
        assert deleted([older, rec("%s %s.mkv" % (sunday, start)), rec(wednesday + " 17-58-00.mkv")], now=now) == []


def test_a_name_in_the_skipped_hour_refuses():
    rc, got, err, _ = plan([rec("2026-03-29 02-30-00.mkv", mtime=_epoch("2026-03-29 04-00-00"))])
    assert rc != 0 and got == {} and "calendar" in err


def test_a_name_in_the_repeated_hour_is_read_as_the_second_pass():
    """02:30 on 25.10.2026 happens twice and the name can't say which. It is read as the LATER one, so a
    recording of the first pass that ended within the hour looks older than its name: the run refuses."""
    n = "2026-10-25 02-30-00.mkv"
    now = _epoch("2026-11-05 05-30-00")
    later = [rec("2026-10-28 17-58-00.mkv"), rec("2026-11-01 09-58-00.mkv")]
    second, first = _epoch(n[:19], fold=1), _epoch(n[:19], fold=0)
    assert second - first == 3600
    assert deleted([rec(n, mtime=second + 1200)] + later, now=now) == [n]
    assert deleted([rec(n, mtime=first + 5400)] + later, now=now) == [n]
    rc, got, err, _ = plan([rec(n, mtime=first + 1200)] + later, now=now)
    assert rc != 0 and got == {} and "does not match" in err, err


# --- the time zone --------------------------------------------------------------------------------------------

def _with(setup, records=None, now=NOW):
    recs = records or [rec(n) for n in NINE]
    r = subprocess.run(["bash", "-c", 'set -euo pipefail; . "$1"; shift; ' + setup + '\nrc=0; srk_plan "$@" || rc=$?; '
                                      'echo "rc=$rc rows=${#SRK_PLAN[@]}"', "t", str(SCRIPT), str(now), "2", *recs],
                       capture_output=True, text=True, timeout=60)
    return r.stdout.strip(), r.stderr


@pytest.mark.parametrize("setup", [
    "SRK_ZONEFILE=/usr/share/zoneinfo/Europe/Nowhere", "SRK_ZONEFILE=/etc/passwd", "SRK_ZONEFILE=/usr/share/zoneinfo/UTC",
    "SRK_ZONEFILE=/usr/share/zoneinfo/Europe/London", "SRK_ZONEFILE=/usr/share/zoneinfo/Asia/Tokyo", "SRK_ZONEFILE=",
    "SRK_ZONEFILE=/usr/share/zoneinfo/Europe",
])
def test_a_missing_or_wrong_time_zone_refuses(setup):
    out, err = _with(setup)
    assert out == "rc=1 rows=0", out + err
    assert "calendar" in err or "time zone" in err, err


def test_a_zone_file_that_vanished_is_named_not_read_as_utc():
    assert "time zone" in _with("SRK_ZONEFILE=/usr/share/zoneinfo/Europe/Nowhere")[1]


def test_the_zone_is_the_rigs_one_declared_zone():
    script = SCRIPT.read_text()
    declared = re.search(r'^RIG_TIMEZONE="\$\{RIG_TIMEZONE:-([^}]+)\}"$',
                         (REPO / "scripts" / "lib" / "rig-timezone.sh").read_text(), re.M).group(1)
    assert "\nSRK_ZONEFILE=/usr/share/zoneinfo/%s\n" % declared in script and declared == "Europe/Bratislava"


def test_the_rule_is_named_constants_in_one_place():
    code = "\n".join(x for x in SCRIPT.read_text().splitlines() if not x.lstrip().startswith("#"))
    assert 'SRK_SERVICE_WINDOWS=("7 070000 140000" "3 150000 210000")' in code
    assert "SRK_SERVICE_DAY_BYTES=10000000000" in code
    # 070000 is also the end of the delete window, its own constant
    for literal, n in (("070000", 2), ("140000", 1), ("150000", 1), ("210000", 1), ("10000000000", 1)):
        assert code.count(literal) == n, literal


# --- shared with the E2E executor: copies that cannot drift (that script runs as `bash -s` on the box) ----

def _function(text, name):
    m = re.search(r"^%s\(\) \{\n.*?^\}$" % re.escape(name), text, re.M | re.S)
    assert m, name
    return m.group(0)


def test_the_profile_resolver_and_the_floor_are_the_e2e_executors():
    mine, theirs = SCRIPT.read_text(), RETENTION.read_text()
    floor = re.search(r"^RR_PRODUCTION_SIZE_FLOOR_BYTES=(\d+)$", theirs, re.M).group(1)
    assert "SRK_FLOOR_BYTES=%s\n" % floor in mine and int(floor) == GIB
    assert _function(mine, "rr_ini_get") == _function(theirs, "rr_ini_get")
    # this tool has no --record-dir to point at
    assert _function(mine, "rr_obs_profile_record_dir") == _function(theirs, "rr_obs_profile_record_dir").replace(
        " -- pass --record-dir", "")


def test_strict_mode_is_near_the_top():
    assert "set -euo pipefail" in SCRIPT.read_text().splitlines()[:15]
