"""issue 1565 part 2: the delete DECISION of scripts/strih-recordings-keep.sh (owner 29.11.2026: both
strih boxes keep only the last two operator recordings).

`srk_plan NOW KEEP RECORD...` is the pure plan: one record per directory entry (`<type> <dev:ino>
<size> <mtime> <name>`, what `find` prints), the rows in SRK_PLAN. A row is DELETE only on a positive
proof; anything odd refuses the whole plan (rc 1, no rows). The real script is sourced under
`set -euo pipefail`; records reach bash as ARGUMENTS, so a name may hold any byte but NUL.
"""
import datetime
import pathlib
import re
import subprocess

import pytest

REPO = pathlib.Path(__file__).resolve().parents[2]
SCRIPT = REPO / "scripts" / "strih-recordings-keep.sh"
RETENTION = REPO / "scripts" / "strih-recordings-retention.sh"
GIB = 1 << 30
NOW = int(datetime.datetime(2026, 11, 30, 5, 30).timestamp())


def _epoch(stem):
    return int(datetime.datetime.strptime(stem, "%Y-%m-%d %H-%M-%S").timestamp())


def rec(name, size=20 * GIB, mtime=None, kind="f", ident="1:1"):
    if mtime is None:
        mtime = _epoch(name[:19]) + 3600
    return "%s %s %s %s.0000000000 %s" % (kind, ident, size, mtime, name)


def plan(records, keep="2", now=NOW):
    """-> (rc, {name: row kind}, stderr, the raw rows)."""
    r = subprocess.run(
        ["bash", "-c", 'set -euo pipefail; . "$1"; shift; rc=0; srk_plan "$@" || rc=$?; '
                       'printf "%s\\0" "$rc" ${SRK_PLAN[@]+"${SRK_PLAN[@]}"}', "t", str(SCRIPT), str(now), keep, *records],
        capture_output=True, timeout=60)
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
def test_exactly_the_keep_count_is_kept(keep, kept):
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


def test_the_order_is_the_name_never_the_mtime():
    # the oldest by name was written to last (still inside its day), and must go
    names = ["2026-11-28 09-00-00.mkv", "2026-11-28 10-00-00.mkv", "2026-11-28 11-00-00.mkv"]
    recs = [rec(names[0], mtime=_epoch(names[0][:19]) + 80000), rec(names[1]), rec(names[2])]
    rc, got, err, _ = plan(recs)
    assert rc == 0, err
    assert got == {names[0]: "DELETE", names[1]: "KEEP", names[2]: "KEEP"}


def test_the_size_floor_is_exactly_one_gib():
    old = "2026-11-01 09-58-00.mkv"
    rest = [rec(n) for n in NINE[-2:]]
    assert plan([rec(old, size=GIB)] + rest)[1][old] == "DELETE"
    assert plan([rec(old, size=GIB - 1)] + rest)[1][old] == "IGNORE"
    # a small (E2E) file takes no keep slot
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
    (rec("2026-11-10 10-00-00.mkv", mtime=_epoch("2026-11-10 10-00-00") - 61), "does not match"),
    (rec("2026-11-10 10-00-00.mkv", mtime=_epoch("2026-11-10 10-00-00") + 86401), "does not match"),
    ("f 1:1 notasize 5.0 2026-11-10 10-00-00.mkv", "unreadable"),
    ("f 1:1 5 2026-11-10 10-00-00.mkv", "unreadable"),
    ("f 1:1 99999999999999999999 5.0 x", "unreadable"),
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
        n = "2026-11-10 10-00-00.mkv"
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
        ["bash", "-c", 'set -euo pipefail; . "$1"; shift; date() { echo "%d 2026-03-02 10-00-00"; }; rc=0; '
                       'srk_plan "$@" || rc=$?; echo "rc=$rc rows=${#SRK_PLAN[@]}"' % (NOW - 99999), "t",
         str(SCRIPT), str(NOW), "2", rec("2026-02-30 10-00-00.mkv", mtime=NOW - 99999)],
        capture_output=True, text=True, timeout=60)
    assert r.stdout.strip() == "rc=1 rows=0", r.stdout + r.stderr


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
