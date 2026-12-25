"""issue 1565 part 2: the delete DECISION of scripts/strih-recordings-keep.sh (owner 29.11.2026: both
strih boxes keep only the last two operator recordings; ROZHODNUTE after the review the same day: count
SERVICE DAYS, never files. Second ROZHODNUTE: a service day needs one unbroken recording chain).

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
        mtime = _epoch(name[:19]) + 5400      # 90 min
    return "%s %s %s %s.0000000000 %s" % (kind, ident, size, mtime, name)


def plan(records, keep="2", now=NOW, setup=""):
    """-> (rc, {name: row kind}, stderr, the raw rows). SETUP: bash run after the script is sourced."""
    env = dict(os.environ, TZ="America/New_York", TZDIR="/nowhere")
    r = subprocess.run(
        ["bash", "-c", 'set -euo pipefail; . "$1"; shift; ' + setup + '\nrc=0; srk_plan "$@" || rc=$?; '
                       'printf "%s\\0" "$rc" ${SRK_PLAN[@]+"${SRK_PLAN[@]}"}', "t", str(SCRIPT), str(now), keep, *records],
        capture_output=True, timeout=60, env=env)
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
    # the recording of the cutoff day ends on the next date
    recs = [rec("2026-11-22 09-00-00.mkv"), rec("2026-11-25 20-00-00.mkv", mtime=_epoch("2026-11-26 02-00-00")),
            rec("2026-11-26 08-00-00.mkv", size=2 * GIB), rec(NINE[-1])]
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
    (rec("2026-11-13 10-00-00.mkv", mtime=_epoch("2026-11-13 10-00-00") - 61), "not after its start"),
    (rec("2026-11-13 10-00-00.mkv", mtime=_epoch("2026-11-13 10-00-00") - 1), "not after its start"),
    (rec("2026-11-13 10-00-00.mkv", mtime=_epoch("2026-11-13 10-00-00")), "not after its start"),
    (rec("2026-11-13 10-00-00.mkv", mtime=_epoch("2026-11-13 10-00-00") + 86401), "does not match"),
    (rec("2026-11-28 12-00-00.mkv", mtime=_epoch("2026-11-29 11-00-00")), "overlap"),
    (rec("2026-11-28 12-00-00.mkv", mtime=_epoch(NINE[-1][:19]) + 5400), "overlap"),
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
    for delta in (1, 86400):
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
         str(SCRIPT), str(NOW), "2", rec("2026-02-30 10-00-00.mkv", mtime=NOW - 90000)],     # ends after that start
        capture_output=True, text=True, timeout=60)
    assert r.stdout.strip() == "rc=1 rows=0" and "is not a real calendar time" in r.stderr, r.stdout + r.stderr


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


def parts(date, start, count, minutes=15, size=2 * GIB, gap=0):
    """COUNT recordings of MINUTES each; each one starts GAP seconds after the end of the one before."""
    t = datetime.datetime.strptime("%s %s" % (date, start), "%Y-%m-%d %H-%M-%S")
    out = []
    for i in range(count):
        stem = (t + datetime.timedelta(seconds=(minutes * 60 + gap) * i)).strftime("%Y-%m-%d %H-%M-%S")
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
    late = rec("2026-11-25 23-59-59.mkv", size=GIB, mtime=_epoch("2026-11-26 01-00-00"))
    days = [service("2026-11-25"), late, service("2026-11-29")]
    early = rec("2026-11-25 00-00-00.mkv", size=GIB, mtime=_epoch("2026-11-25 01-00-00"))
    before = rec("2026-11-24 23-00-00.mkv", size=GIB, mtime=_epoch("2026-11-24 23-50-00"))
    assert deleted([before, early] + days) == ["2026-11-24 23-00-00.mkv"]
    early = rec("2026-11-25 00-10-00.mkv", size=GIB, mtime=_epoch("2026-11-25 01-00-00"))
    before = rec("2026-11-24 23-59-59.mkv", size=GIB, mtime=_epoch("2026-11-25 00-00-00"))
    assert deleted([before, early] + days) == ["2026-11-24 23-59-59.mkv"]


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


BASE = ["2026-11-15", "2026-11-18", "2026-11-22"]


def counts(records):
    """Do these recordings (25.11. or 29.11.2026) make one more service day, and so push out 18.11.?"""
    got = deleted([service(d) for d in BASE] + records)
    assert got in (["2026-11-15 09-58-00.mkv"], ["2026-11-15 09-58-00.mkv", "2026-11-18 17-58-00.mkv"]), got
    return len(got) == 2


TEST_DAYS = [("2026-11-29", "07-30-00"), ("2026-11-25", "15-30-00")]     # a Sunday / Wednesday without a service


@pytest.mark.parametrize("date,first", TEST_DAYS)
@pytest.mark.parametrize("count,size,minutes,gap,want", [
    # gaps above 120 s: never a chain, whatever the number, size and length of the parts
    (8, 1600, 8, 121, False), (8, 1600, 14, 121, False),            # two VBAN benches of 4 x 1.6 GB
    (5, 2240, 8, 121, False), (5, 2240, 14, 121, False),            # 5 x 2.24 GB
    (17, 1100, 8, 121, False), (17, 1100, 14, 121, False),          # 17 x 1.1 GB
    (4, 5000, 30, 121, False),                                      # 30 min E2E recordings
    # gaps of 120 s or less: they COUNT as soon as 75 min and 10 GB are reached (accepted, documented)
    # (a gap below 0 is an overlap)
    (8, 1600, 14, -1, True), (8, 1600, 14, -30, True), (17, 1100, 8, -30, True), (4, 5000, 30, -30, True),
    (8, 1600, 8, -30, False), (5, 2240, 14, -30, False),
    (8, 1600, 8, 120, True), (8, 1600, 14, 120, True), (8, 1600, 14, 0, True),
    (5, 2240, 14, 120, True), (17, 1100, 8, 120, True), (17, 1100, 14, 0, True), (4, 5000, 30, 120, True),
    # ... and not before: too short, or too small
    (8, 1600, 8, 0, False), (5, 2240, 8, 120, False), (5, 2240, 14, 0, False), (2, 6000, 30, 120, False),
    (4, 1600, 30, 120, False),
])
def test_test_recordings_count_only_as_one_unbroken_chain(date, first, count, size, minutes, gap, want):
    assert counts(parts(date, first, count, minutes=minutes, size=size * 10 ** 6, gap=gap)) is want


@pytest.mark.parametrize("date,first", TEST_DAYS)
def test_ACCEPTED_RISK_a_long_recording_without_a_service_counts_and_pushes_out_a_service(date, first):
    """Accepted and documented (ROZHODNUTE 29.11.2026): one long forgotten recording, or a rehearsal of
    11 GB, can't be told from a service. It counts, and the oldest kept service may then be deleted."""
    start = _epoch("%s %s" % (date, first))
    for size, minutes in ((60 * GB, 300), (11 * GB, 80)):
        assert counts([rec("%s %s.mkv" % (date, first), size=size, mtime=start + minutes * 60)])


@pytest.mark.parametrize("seconds,frac,want", [
    (4499, "0000000000", False), (4499, "9999999999", False), (4500, "0000000000", True), (4501, "0000000000", True)])
def test_a_chain_lasts_at_least_75_minutes_to_the_fraction(seconds, frac, want):
    n = "2026-11-25 17-58-00.mkv"
    end = _epoch(n[:19]) + seconds
    assert counts(["f 1:1 %d %d.%s %s" % (20 * GB, end, frac, n)]) is want
    # two parts with a gap: the length is the last end minus the first start, gaps included
    a = rec(n, size=10 * GB, mtime=_epoch(n[:19]) + 1800)
    assert counts([a, "f 1:1 %d %d.%s 2026-11-25 18-29-00.mkv" % (10 * GB, end, frac)]) is want


@pytest.mark.parametrize("before,frac,want", [
    (119, "0000000000", True), (120, "0000000000", True), (120, "0000000001", True),    # 119.99..9 s
    (121, "0000000001", False), (121, "9999999999", False), (121, "0000000000", False)])
def test_the_gap_in_a_chain_is_at_most_120_seconds_to_the_fraction(before, frac, want):
    """The end is BEFORE seconds before the next name, plus the fraction: a gap of 120.0000000001 s or
    more breaks the chain. 121 s minus any fraction is still more than 120."""
    b = "2026-11-25 18-45-00.mkv"
    a = "f 1:1 %d %d.%s 2026-11-25 18-00-00.mkv" % (6 * GB, _epoch(b[:19]) - before, frac)
    assert counts([a, rec(b, size=6 * GB, mtime=_epoch(b[:19]) + 3600)]) is want


@pytest.mark.parametrize("size,want", [(10 * GB - 1, False), (10 * GB, True)])
def test_a_chain_has_at_least_ten_gigabytes_and_two_broken_chains_never_add_up(size, want):
    n = "2026-11-25 17-00-00"
    assert counts([rec(n + ".mkv", size=size)]) is want
    # each half is long enough or big enough, but never both, and the break is 10 min
    a = rec(n + ".mkv", size=size - 4 * GB)
    assert not counts([a, rec("2026-11-25 18-40-00.mkv", size=9 * GB)])


def test_a_file_below_one_gib_joins_no_chain():
    a = rec("2026-11-25 17-00-00.mkv", size=6 * GB, mtime=_epoch("2026-11-25 17-40-00"))
    b = rec("2026-11-25 17-50-00.mkv", size=6 * GB, mtime=_epoch("2026-11-25 18-40-00"))
    for size, want in ((GIB - 1, False), (GIB, True)):
        bridge = rec("2026-11-25 17-40-30.mkv", size=size, mtime=_epoch("2026-11-25 17-49-30"))
        assert counts([a, bridge, b]) is want


@pytest.mark.parametrize("start,want", [
    ("14-59-59", False), ("15-00-00", True), ("20-59-59", True), ("21-00-00", False)])
def test_the_first_part_of_the_whole_chain_must_start_in_the_window(start, want):
    """A chain that starts just before the window doesn't count, although its later parts start inside.
    One that starts inside counts, although it ends after the window."""
    assert counts(parts("2026-11-25", start, 8, minutes=14, size=2 * GB, gap=60)) is want


def test_a_chain_from_before_the_window_hides_nothing_of_another_chain_of_that_day():
    early = parts("2026-11-29", "06-30-00", 6, minutes=20, size=2 * GB)
    assert not counts(early)
    assert counts(early + [rec("2026-11-29 09-58-00.mkv")])


def test_a_service_split_by_a_longer_gap_does_not_count_and_more_is_kept():
    a = rec("2026-11-25 17-58-00.mkv", size=8 * GB, mtime=_epoch("2026-11-25 18-40-00"))
    for start, want in (("18-42-00", True), ("18-42-01", False)):
        b = rec("2026-11-25 %s.mkv" % start, size=8 * GB, mtime=_epoch("2026-11-25 19-30-00"))
        assert counts([a, b]) is want


def test_a_chain_over_midnight_counts_for_its_first_date_and_is_never_cut_in_two():
    # a Wednesday chain that ends on Thursday: the cutoff is Wednesday, and both dates stay
    night = parts("2026-11-18", "20-30-00", 5, minutes=60, size=3 * GB)
    assert [r.split(" ", 4)[4][:10] for r in night].count("2026-11-19") == 1
    assert deleted(night + [service("2026-11-22")]) == []
    assert deleted(night + [service("2026-11-15"), service("2026-11-22")]) == ["2026-11-15 09-58-00.mkv"]
    # it reaches 10 GB only after midnight: the service day, and so the cutoff, is still the Wednesday
    late = parts("2026-11-18", "20-30-00", 5, minutes=60, size=2200 * 10 ** 6)
    morning = rec("2026-11-18 08-00-00.mkv", size=2 * GIB)
    assert deleted([rec("2026-11-17 08-00-00.mkv", size=2 * GIB), morning] + late + [service("2026-11-22")]) == ["2026-11-17 08-00-00.mkv"]
    # a Saturday chain that runs into the cutoff Sunday: its Saturday part stays with the Sunday part
    for gap, want in ((0, []), (3600, ["2026-11-21 23-00-00.mkv"])):
        chain = parts("2026-11-21", "23-00-00", 2, minutes=60, size=3 * GB, gap=gap)
        assert deleted(chain + [service("2026-11-22"), service("2026-11-25")]) == want
    # and all of it goes once its last part is older than the cutoff
    chain = parts("2026-11-21", "23-00-00", 2, minutes=60, size=3 * GB)
    assert len(deleted(chain + [service("2026-11-25"), service("2026-11-29")])) == 2


def test_the_recordings_found_on_strih_pp_all_count():
    """The issue's nine services, 1.11. to 29.11.2026. Wednesdays had 13.1 to 17.2 GB and Sundays 21.4 to
    25.2 GB. Two names are exact; the others and all the ends are plausible, not read from the box."""
    recs = []
    for n in NINE:
        sunday = n[:10] in SUN
        size = {"2026-11-25": 17.2, "2026-11-29": 25.2}.get(n[:10], 21.4 if sunday else 13.1)
        recs.append(rec(n, size=int(size * GB), mtime=_epoch(n[:19]) + (9000 if sunday else 6000)))
    rc, got, err, _ = plan(recs, keep="9")
    assert rc == 0 and set(got.values()) == {"KEEP"}, err
    for keep in range(2, 9):
        assert deleted(recs, keep=str(keep)) == NINE[:9 - keep]


@pytest.mark.parametrize("start,first", [("2026-10-25 01-30-00", "+0200"), ("2026-03-29 01-30-00", "+0100")])
def test_a_chain_over_the_clock_change_is_measured_in_real_seconds(start, first):
    """01:30 to 04:00 local is 3.5 h in October and 1.5 h in March. The window is moved over it for this test."""
    end = _epoch(start[:11] + "04-00-00")
    assert end - _epoch(start) == (12600 if first == "+0200" else 5400)
    later = datetime.date.fromisoformat(start[:10])
    recs = [rec("%s 17-58-00.mkv" % (later - datetime.timedelta(days=4))), rec(start + ".mkv", mtime=end),
            rec("%s 17-58-00.mkv" % (later + datetime.timedelta(days=3)))]
    for limit, rows in ((end - _epoch(start), 1), (end - _epoch(start) + 1, 0)):
        out, err = _with('SRK_SERVICE_WINDOWS=("7 000000 140000" "3 150000 210000"); SRK_CHAIN_MIN_S=%d\n'
                         'trap \'printf "%%s\\n" ${SRK_PLAN[@]+"${SRK_PLAN[@]}"} | grep -c ^DELETE || true\' EXIT' % limit,
                         recs, now=end + 10 * 86400)
        # with the two 90 min recordings below a limit of 3.5 h only the long one could count
        want = rows if limit <= 5400 else 0
        assert out.splitlines() == ["rc=0 rows=3", str(want)], (out, err)


def test_a_thursday_event_is_a_service_day():
    """The SNV event is every Thursday, live 19:00-21:00 (owner 16.12.2026); 22.12.2026 strih-snv held those of
    10.12. and 17.12. beside the Sundays, and only the Sundays counted."""
    thursday = [service("2026-11-19"), service("2026-11-26")]
    assert deleted([service("2026-11-15")] + thursday + [service("2026-11-22")]) == [
        "2026-11-15 09-58-00.mkv", "2026-11-19 17-58-00.mkv"]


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
    two = [rec("2026-11-25 17-00-00.mkv", size=4 * GB, mtime=_epoch("2026-11-25 17-59-00")),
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
    ("2026-11-25 09-58-00", False), ("2026-11-29 17-58-00", False), ("2026-11-28 09-58-00", False), ("2026-11-26 17-58-00", True), ("2026-11-27 17-58-00", False),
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


def test_an_overlap_of_more_than_30_seconds_refuses_to_the_fraction():
    """The end (mtime) against the next NAME, which is a whole second. 30 s itself is still allowed."""
    a, b = "2026-11-28 22-00-00.mkv", "2026-11-28 23-00-00.mkv"
    t = _epoch(b[:19])
    tail = rec(b, size=2 * GIB)
    for sec, frac, ok in ((0, "0000000000", True), (0, "0000000001", True), (29, "9999999999", True), (30, "0000000000", True),
                          (30, "0000000001", False), (31, "0000000000", False), (999, "0000000000", False)):
        recs = ["f 1:1 %d %d.%s %s" % (2 * GIB, t + sec, frac, a), tail]
        for order in (recs, recs[::-1]):
            rc, got, err, _ = plan(order + [service("2026-11-15"), service("2026-11-18"), service("2026-11-22")])
            assert (rc == 0) == ok, (sec, frac, err)
            assert ok or (got == {} and "overlap" in err and a in err and b in err), err


def test_a_part_must_end_after_the_one_before_by_any_fraction():
    """Also inside the 30 s, and an equal end refuses too: it can't be two parts of one recording."""
    a, b = "2026-11-28 22-00-00.mkv", "2026-11-28 23-00-00.mkv"
    t = _epoch(b[:19])
    for sec, frac, ok in ((19, "9999999999", False), (20, "4999999999", False), (20, "5000000000", False),
                          (20, "5000000001", True), (21, "0000000000", True)):
        rc, got, err, _ = plan(["f 1:1 %d %d.5000000000 %s" % (2 * GIB, t + 20, a), "f 1:1 %d %d.%s %s" % (2 * GIB, t + sec, frac, b)])
        assert (rc == 0) == ok, (sec, frac, err)
        assert ok or (got == {} and "does not end after" in err and a in err and b in err), err


def test_the_end_of_a_recording_must_be_after_its_start_by_any_fraction():
    n = "2026-11-28 22-00-00.mkv"
    for sec, frac, ok in ((0, "0000000000", False), (0, "0000000001", True), (-1, "9999999999", False)):
        rc, got, err, _ = plan(["f 1:1 %d %d.%s %s" % (2 * GIB, _epoch(n[:19]) + sec, frac, n)])
        assert (rc == 0) == ok, (sec, frac, err)
        assert ok or (got == {} and "not after its start" in err), err


def test_test_recordings_that_overlap_more_refuse():
    for count, size, minutes in ((8, 1600, 14), (5, 2240, 14), (17, 1100, 8)):
        rc, got, err, _ = plan([service(d) for d in BASE] + parts("2026-11-29", "07-30-00", count, minutes, size * 10 ** 6, gap=-31))
        assert rc != 0 and got == {} and "overlap" in err, err


def test_an_overlap_with_an_ignored_file_is_no_overlap():
    small = rec("2026-11-29 10-30-00.mkv", size=GIB - 1)
    assert deleted([service("2026-11-22"), service("2026-11-25"), service("2026-11-29"), small]) == ["2026-11-22 09-58-00.mkv"]


def split(date, start, count, minutes, size, over):
    """An auto-split recording: each part starts on time, and ends OVER seconds (a float) after the next start."""
    out = []
    for r in parts(date, start, count, minutes=minutes, size=size):
        kind, ident, sz, mtime, name = r.split(" ", 4)
        ns = int(mtime.split(".")[0]) * 10 ** 9 + int(over * 10 ** 9)
        out.append("%s %s %s %d.%09d0 %s" % (kind, ident, sz, ns // 10 ** 9, ns % 10 ** 9, name))
    return out


@pytest.mark.parametrize("over", [0, 0.25, 1.75, 29.5, 30])
def test_an_automatic_obs_split_counts_as_one_day_and_every_part_is_kept(over):
    """OBS 32.2 names the next part BEFORE it closes the old one, so a small overlap is expected. That was
    read in the upstream source, and not measured on a real split recording."""
    for date, start in (("2026-11-25", "17-58-00"), ("2026-11-29", "09-58-00")):
        for count, minutes in ((3, 30), (6, 15)):
            assert counts(split(date, start, count, minutes, 12 * GB // count, over))
    days = split("2026-11-25", "17-58-00", 6, 15, 3 * GB, over) + split("2026-11-29", "09-58-00", 10, 15, 3 * GB, over)
    assert deleted(days) == []
    assert deleted([service("2026-11-22")] + days) == ["2026-11-22 09-58-00.mkv"]


def test_an_overlap_in_the_middle_of_a_split_still_refuses():
    good = split("2026-11-25", "17-58-00", 6, 15, 3 * GB, 2)
    bad = good[:3] + [split("2026-11-25", "17-58-00", 6, 15, 3 * GB, 30.5)[3]] + good[4:]
    rc, got, err, _ = plan([service(d) for d in BASE] + bad)
    assert rc != 0 and got == {} and "overlap" in err, err


def test_the_overlap_is_not_counted_twice_in_the_length():
    """Three parts that each last 25:20: added up they are 76 min, but first start to last end is 75:20 - 20 s."""
    n = "2026-11-25 17-58-00"
    for end, want in ((4499, False), (4500, True)):
        recs = [rec(n + ".mkv", size=4 * GB, mtime=_epoch(n) + 1520), rec("2026-11-25 18-23-00.mkv", size=4 * GB, mtime=_epoch(n) + 3020),
                rec("2026-11-25 18-48-00.mkv", size=4 * GB, mtime=_epoch(n) + end)]
        assert counts(recs) is want


def test_a_small_overlap_joins_across_a_window_edge_and_across_midnight():
    """Joined parts are ONE chain, and its first part alone decides its window and its date."""
    big = rec("2026-11-25 15-00-00.mkv")
    for start, end, want in (("14-30-00", "15-00-20", False), ("14-30-00", "14-57-59", True)):
        first = rec("2026-11-25 %s.mkv" % start, size=2 * GB, mtime=_epoch("2026-11-25 " + end))
        assert counts([first, big]) is want
    # a Saturday recording that ends 20 s into a Sunday one: both keep the Sunday's fate
    sat = rec("2026-11-21 23-00-00.mkv", size=3 * GB, mtime=_epoch("2026-11-22 00-00-20"))
    sun = rec("2026-11-22 00-00-00.mkv", size=3 * GB, mtime=_epoch("2026-11-22 01-00-00"))
    assert deleted([sat, sun, service("2026-11-22"), service("2026-11-25")]) == []
    assert deleted([sat, sun, service("2026-11-25"), service("2026-11-29")]) == [sat.split(" ", 4)[4], sun.split(" ", 4)[4]]


def test_a_copied_or_restored_mtime_refuses():
    """A restored or copied file gets the time of the copy, and reaches into a later recording."""
    copied = rec("2026-11-25 17-58-00.mkv", mtime=_epoch("2026-11-26 10-00-00"))
    other = rec("2026-11-26 09-00-00.mkv", size=2 * GIB)
    rc, got, err, _ = plan([service("2026-11-18"), service("2026-11-22"), copied, other])
    assert rc != 0 and got == {} and "overlap" in err, err
    rc, got, err, _ = plan([service("2026-11-18"), service("2026-11-22"),
                            rec("2026-11-25 17-58-00.mkv", mtime=_epoch("2026-11-29 10-00-00"))])
    assert rc != 0 and got == {} and "does not match" in err, err


def test_a_remux_alone_with_a_later_mtime_is_the_documented_gap():
    """A remux whose original is gone, within a day and before any later recording: its length can't be
    told from its name and mtime, so a 30 min recording of 11 GB reads as 3 h and COUNTS. Accepted and
    documented (.claude/rules/strih-recordings-keep.md): a person compares the counted days."""
    real = rec("2026-11-25 17-58-00.mkv", size=11 * GB, mtime=_epoch("2026-11-25 17-58-00") + 1800)
    remux = rec("2026-11-25 17-58-00.mp4", size=11 * GB, mtime=_epoch("2026-11-25 17-58-00") + 10800)
    assert not counts([real])
    assert counts([remux])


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
    assert rc != 0 and got == {} and "not after its start" in err, err



# A `date` that reads an offset-less local time in the repeated hour as the FIRST pass (+0200), the way
# the CI runner's date did (issue 1565, CI run 47665211638); every other call goes to the real date. A
# function in the test's own shell (the script pins PATH), like the probe replacements of the run tests.
FIRST_PASS_DATE = r'''
date() {
  local -a args=("$@"); local i s e
  for i in "${!args[@]}"; do
    if [ "${args[$i]}" = "-d" ]; then
      s="${args[$((i + 1))]}"
      if [[ "$s" =~ ^[0-9]{4}-[0-9]{2}-[0-9]{2}\ [0-9]{2}:[0-9]{2}:[0-9]{2}$ ]]; then
        e="$(command date -d "$s +0200" +%s)"
        if [ "$(command date -d "@$e" '+%Y-%m-%d %H:%M:%S')" = "$s" ]; then args[$((i + 1))]="@$e"; fi
      fi
    fi
  done
  command date "${args[@]}"
}
'''


def test_the_repeated_hour_is_the_second_pass_whatever_date_picks():
    """date's own choice in the repeated hour differs between machines (dev1: the second pass, the CI
    runner: the first). The plan must not depend on it: 02:30 on 25.10.2026 is ALWAYS the later pass."""
    n = "2026-10-25 02-30-00.mkv"
    now = _epoch("2026-11-05 05-30-00")
    later = [rec("2026-10-28 17-58-00.mkv"), rec("2026-11-01 09-58-00.mkv")]
    first = _epoch(n[:19], fold=0)
    rc, got, err, _ = plan([rec(n, mtime=first + 1200)] + later, now=now, setup=FIRST_PASS_DATE)
    assert rc != 0 and got == {} and "not after its start" in err, err
    # the stand-in changes nothing outside the repeated hour
    assert plan([rec(x) for x in NINE], setup=FIRST_PASS_DATE)[:2] == plan([rec(x) for x in NINE])[:2]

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
    assert 'SRK_SERVICE_WINDOWS=("7 070000 140000" "3 150000 210000" "4 150000 210000")' in code
    assert "SRK_SERVICE_DAY_BYTES=10000000000" in code
    # 070000 is also the end of the delete window, its own constant
    assert "SRK_CHAIN_MIN_S=4500 " in code and "SRK_CHAIN_GAP_S=120 " in code and "SRK_CHAIN_OVERLAP_S=30\n" in code
    for literal, n in (("070000", 2), ("140000", 1), ("150000", 2), ("210000", 2), ("10000000000", 1), ("4500", 1)):
        assert len(re.findall(r"(?<!\d)%s(?!\d)" % literal, code)) == n, literal      # whole numbers only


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


# --- a camera's own file, `<date> <time> camN.mkv` (vswitcher#6): it follows the services, it never makes one

def cam(stem, number="2", size=20 * GIB, mtime=None):
    return rec("%s cam%s.mkv" % (stem, number), size=size, mtime=mtime)


def test_a_cameras_file_goes_and_stays_with_the_programs_of_its_day():
    cams = [cam(n[:19], c) for n in NINE for c in ("2", "3", "12")]
    rc, got, err, rows = plan([rec(n) for n in NINE] + cams)
    assert rc == 0, err
    for n in NINE:
        want = "KEEP" if n in NINE[-2:] else "DELETE"
        assert [got[n]] + [got["%s cam%s.mkv" % (n[:19], c)] for c in ("2", "3", "12")] == [want] * 4
    gone = [r[4][:19] for r in rows if r[0] == "DELETE"]
    assert gone == sorted(gone)      # still oldest first


def test_cameras_files_alone_are_no_service_and_never_push_one_out():
    late = [cam("2026-11-29 19-00-00"), cam("2026-11-26 17-58-00", "3")]      # Sunday evening, a Thursday event
    rc, got, err, _ = plan([rec(n) for n in NINE[-3:]] + late)
    assert rc == 0, err
    assert [got[n] for n in NINE[-3:]] == ["DELETE", "KEEP", "KEEP"]
    assert [got[r.split(" ", 4)[4]] for r in late] == ["KEEP", "KEEP"]
    # without a cutoff nothing goes
    rc, got, err, _ = plan([cam(n[:19]) for n in NINE] + [rec(NINE[-1])])
    assert rc == 0 and set(got.values()) == {"KEEP"}, err


def test_a_cameras_file_joins_no_chain_and_fills_no_gap():
    # two pieces of 45 min with 10 min between them: the camera ran through, the service still does not count
    pieces = [rec("2026-11-29 09-00-00.mkv", mtime=_epoch("2026-11-29 09-45-00")),
              rec("2026-11-29 09-55-00.mkv", mtime=_epoch("2026-11-29 10-40-00"))]
    rc, got, err, _ = plan([rec(n) for n in NINE[-4:-1]] + pieces + [cam("2026-11-29 09-00-00", mtime=_epoch("2026-11-29 10-40-00"))])
    assert rc == 0, err
    assert [got[n] for n in NINE[-4:-1]] == ["DELETE", "KEEP", "KEEP"]


def test_a_cameras_file_that_reaches_a_kept_program_stays():
    first = "2026-11-25 17-58-30"                              # the oldest kept program
    base = [rec(n) for n in NINE]
    for end, want in ((_epoch(first) - 1, "DELETE"), (_epoch(first), "KEEP"), (_epoch(first) + 60, "KEEP")):
        rc, got, err, _ = plan(base + [cam("2026-11-25 16-00-00", mtime=end)])
        assert rc == 0, err
        # the date of the cutoff itself is always kept
        assert got["2026-11-25 16-00-00 cam2.mkv"] == "KEEP"
        rc, got, err, _ = plan(base + [cam("2026-11-24 20-00-00", mtime=end)])
        assert rc == 0, err
        assert got["2026-11-24 20-00-00 cam2.mkv"] == want


def test_a_cameras_file_of_a_kept_chain_over_midnight_stays():
    # the kept program chain starts the day before the cutoff date only by its first part
    chain = [rec("2026-11-25 20-00-00.mkv", mtime=_epoch("2026-11-25 23-59-00")),
             rec("2026-11-26 00-00-00.mkv", mtime=_epoch("2026-11-26 01-00-00"))]
    rc, got, err, _ = plan([rec(NINE[0]), rec(NINE[-1])] + chain + [cam("2026-11-25 20-00-00"), cam(NINE[0][:19])])
    assert rc == 0, err
    assert got["2026-11-25 20-00-00 cam2.mkv"] == "KEEP"
    assert got[NINE[0][:19] + " cam2.mkv"] == "DELETE"


@pytest.mark.parametrize("name", [
    "2026-11-01 09-58-00 cam.mkv", "2026-11-01 09-58-00 cam0.mkv", "2026-11-01 09-58-00 cam02.mkv",
    "2026-11-01 09-58-00 cam100.mkv", "2026-11-01 09-58-00 CAM2.mkv", "2026-11-01 09-58-00  cam2.mkv",
    "2026-11-01 09-58-00 cam2 .mkv", "2026-11-01 09-58-00_cam2.mkv", "2026-11-01 09-58-00 cam2.mkv.part",
    "2026-11-01 09-58-00 cam2 (2).mkv", "2026-11-01 09-58-00 cam٢.mkv",
])
def test_an_odd_cameras_name_is_ignored(name):
    rc, got, err, _ = plan([rec(name, mtime=NOW - 99999)] + [rec(n) for n in NINE])
    assert rc == 0, err
    assert got[name] == "IGNORE"


def test_a_small_cameras_file_is_ignored_and_an_odd_time_refuses():
    small = cam("2026-11-01 09-58-00", size=GIB - 1)
    assert plan([small] + [rec(n) for n in NINE])[1]["2026-11-01 09-58-00 cam2.mkv"] == "IGNORE"
    for bad, why in ((cam("2026-02-30 10-00-00", mtime=NOW - 99999), "calendar"),
                     (cam("2026-11-29 12-00-00", mtime=NOW + 1), "future"),
                     (cam("2026-11-13 10-00-00", mtime=_epoch("2026-11-13 10-00-00") + 86401), "does not match")):
        rc, got, err, _ = plan([bad] + [rec(n) for n in NINE])
        assert rc != 0 and got == {} and why in err


def test_the_e2e_sweep_never_touches_a_cameras_file():
    text = RETENTION.read_text()
    allow = re.search(r"^RR_ALLOW_RE='(.*)'$", text, re.M).group(1)
    r = subprocess.run(["bash", "-c", '[[ "$1" =~ $2 ]]', "t", "2026-11-01 09-58-00 cam2.mkv", allow])
    assert r.returncode == 1
    assert subprocess.run(["bash", "-c", '[[ "$1" =~ $2 ]]', "t", "2026-11-01 09-58-00.mkv", allow]).returncode == 0
