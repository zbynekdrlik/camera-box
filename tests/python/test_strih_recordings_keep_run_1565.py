"""issue 1565 part 2: the whole run of scripts/strih-recordings-keep.sh on real directories.

The REAL script is sourced by a small harness that replaces only its probe functions (the clock, the
uptime, the uid and home, the OBS process count, the OBS websocket read); the listing, the plan, the lock,
the open-file check and the delete are the real ones, on sparse 1 GiB files. That is the only way in:
the script reads no environment variable (last tests).
"""
import ast
import datetime
import os
import pathlib
import re
import signal
import stat
import subprocess
import sys
import time
from zoneinfo import ZoneInfo

import pytest

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from test_strih_recordings_keep_guard_1565 import Holder  # noqa: E402

REPO = HERE.parents[1]
SCRIPT = REPO / "scripts" / "strih-recordings-keep.sh"
GIB = 1 << 30
BIG = 11 * 10 ** 9          # with its 90 min, one recording of this size makes its Sunday / Wednesday a service day
ZONE = ZoneInfo("Europe/Bratislava")


def at(h, m=0, sec=0, day=30, month=11):
    return int(datetime.datetime(2026, month, day, h, m, sec, tzinfo=ZONE).timestamp())


NOW = at(5, 30)
GB = 10 ** 9
NAMES = ["2026-11-15 09-58-00.mkv", "2026-11-18 17-58-00.mkv", "2026-11-22 09-58-00.mkv",
         "2026-11-25 17-58-30.mkv", "2026-11-29 09-58-29.mkv"]
OLD, KEPT = NAMES[:3], NAMES[3:]

HARNESS = r'''
set -euo pipefail
. "$SCRIPT_UNDER_TEST"
REAL_COUNT="$(declare -f srk_obs_count)"
REAL_FREE="$(declare -f srk_free_bytes)"
SRK_CONF="$T_ROOT/keep.conf"
srk_now() { printf '%s\n' "$T_NOW"; }
srk_uptime_s() { printf '7200\n'; }
srk_home() { printf '%s\n' "$T_ROOT/home"; }
srk_obs_count() { printf '1\n'; }
srk_obs_ws() { echo ws >> "$T_ROOT/ws.log"; printf 'idle\n'; }
srk_obs_dir() { [ "$1" = "$T_ROOT/_REC" ]; }
srk_vs() { printf 'off\n'; }
srk_free_bytes() { echo 0; }        # a full disk, and no plan of events: everything that may go, goes
srk_next_hours() { return 1; }
srk_pictures() { printf '3\n'; }
srk_vs_dir() { [ "$1" = "$T_ROOT/_REC" ]; }
eval "$T_HOOK"
srk_main "$@"
'''


def _epoch(stem):
    return int(datetime.datetime.strptime(stem, "%Y-%m-%d %H-%M-%S").replace(tzinfo=ZONE).timestamp())


def put(d, name, size=BIG, mtime=None):
    p = d / name
    with open(p, "wb") as f:
        f.truncate(size)
    m = mtime if mtime is not None else (_epoch(name[:19]) + 5400)
    os.utime(p, (m, m))
    return p


class Box:
    def __init__(self, root, names=NAMES):
        self.root = root
        self.rec = root / "_REC"
        self.rec.mkdir()
        self.profile = root / "home" / ".config" / "obs-studio" / "basic" / "profiles" / "strih-zz"
        self.profile.mkdir(parents=True)
        (root / "home" / ".config" / "obs-studio" / "user.ini").write_text("[Basic]\nProfileDir=strih-zz\n")
        self.record_dir(self.rec)
        (root / "keep.conf").write_text("STRIH_RECORDINGS_KEEP=2\n")
        for n in names:
            put(self.rec, n)
        # what must survive every run: an E2E file, a foreign name, a hidden file, a directory, a symlink
        put(self.rec, "2026-11-01 03-00-00.mkv", size=500 << 20)
        put(self.rec, "strih700105.mkv", mtime=NOW - 90000)
        put(self.rec, ".hidden", size=3, mtime=NOW - 90000)
        put(self.rec, "-rf", size=3, mtime=NOW - 90000)
        put(self.rec, "odd\n* name", size=3, mtime=NOW - 90000)
        (self.rec / "2026-10-01 10-00-00.mkv").mkdir()
        os.symlink(put(root, "2026-10-02 10-00-00.mkv"), self.rec / "2026-10-02 10-00-00.mkv")
        self.other = sorted(set(os.listdir(self.rec)) - set(names))

    def record_dir(self, value):
        (self.profile / "basic.ini").write_text("[Output]\nMode=Advanced\n[AdvOut]\nRecFilePath=%s\n" % value)

    def env(self, hook, now=NOW):
        return dict(os.environ, TZ="America/New_York", TZDIR="/nowhere", SCRIPT_UNDER_TEST=str(SCRIPT), T_ROOT=str(self.root), T_NOW=str(now), T_HOOK=hook)

    def run(self, *args, hook="", now=NOW):
        return subprocess.run(["bash", "-c", HARNESS, "harness", *args], env=self.env(hook, now),
                              capture_output=True, text=True, timeout=120)

    def left(self):
        """The recordings still there; everything else must always be untouched."""
        got = set(os.listdir(self.rec))
        assert sorted(got - set(NAMES)) == self.other
        assert (self.root / "2026-10-02 10-00-00.mkv").stat().st_size == BIG
        return [n for n in NAMES if n in got]

    def ws_reads(self):
        p = self.root / "ws.log"
        return len(p.read_text().split()) if p.exists() else 0


@pytest.fixture
def box(tmp_path):
    return Box(tmp_path)


# --- dry run and execute -----------------------------------------------------------------------------------

CHECKS = ["keep-count", "clock", "directory", "plan", "service-window", "time-window", "uptime", "quiet-hour", "obs",
          "obs-record-dir", "open-files", "lock"]


def checks(r):
    rows = re.findall(r"^CHECK ([a-z-]+): (ok|HELD|FAIL|NOT RUN|outside)(?: \((.*)\))?$", r.stdout, re.M)
    assert [x[0] for x in rows] == CHECKS, r.stdout      # every check, by name, always
    return {name: state for name, state, _ in rows}


ALL_OK = dict.fromkeys(CHECKS, "ok")


def test_the_default_is_a_dry_run_that_deletes_nothing(box):
    r = box.run()
    assert r.returncode == 0, r.stderr
    assert box.left() == NAMES
    for n in OLD:
        assert re.search(r"^ *DELETE .*%s$" % re.escape(n), r.stdout, re.M), r.stdout
    for n in KEPT:
        assert re.search(r"^ *KEEP .*%s$" % re.escape(n), r.stdout, re.M), r.stdout
    assert "5 service days" in r.stdout and "cutoff 2026-11-25" in r.stdout
    assert "DRY RUN" in r.stdout and "nothing deleted" in r.stdout
    assert checks(r) == ALL_OK


def test_a_dry_run_runs_every_check_even_with_nothing_to_delete(tmp_path):
    box = Box(tmp_path, names=KEPT)
    r = box.run()
    assert r.returncode == 0 and checks(r) == ALL_OK and box.ws_reads() == 1
    assert "nothing to delete" in r.stdout
    with Holder("read", box.rec / KEPT[0]):
        r = box.run()
    assert r.returncode == 3 and checks(r) == dict(ALL_OK, **{"open-files": "HELD"}), r.stdout


DRY = {
    "keep-count": ('SRK_CONF="$T_ROOT/none"', {"keep-count": "FAIL", "plan": "NOT RUN"}, 1),
    "clock": ("srk_now() { return 1; }", {"clock": "FAIL", "plan": "NOT RUN", "service-window": "NOT RUN", "time-window": "NOT RUN", "quiet-hour": "NOT RUN"}, 1),
    "directory": ("srk_fs_type() { echo nfs; }", {"directory": "FAIL", "plan": "NOT RUN", "quiet-hour": "NOT RUN",
                                                  "obs-record-dir": "NOT RUN", "open-files": "NOT RUN", "lock": "NOT RUN"}, 1),
    "listing": ("find() { return 1; }", {"plan": "FAIL", "quiet-hour": "NOT RUN"}, 1),
    "plan": ('truncate -s 11GB "$T_ROOT/_REC/2026-11-29 09-58-29.mp4"; touch -d "@$((T_NOW - 70000))" "$T_ROOT/_REC/2026-11-29 09-58-29.mp4"',
             {"plan": "FAIL"}, 1),
    "time-window": ('SRK_ZONEFILE=/nowhere', {"plan": "FAIL", "service-window": "FAIL", "time-window": "FAIL"}, 1),
    "uptime": ("srk_uptime_s() { echo 5; }", {"uptime": "HELD"}, 3),
    "quiet-hour": ('touch -d "@$((T_NOW - 5))" "$T_ROOT/_REC/.hidden"', {"quiet-hour": "HELD"}, 3),
    "obs": ("srk_obs_ws() { return 1; }", {"obs": "FAIL"}, 1),
    "obs-held": ("srk_obs_ws() { echo replay-buffer; }", {"obs": "HELD"}, 3),
    "obs-record-dir": ("srk_obs_dir() { return 1; }", {"obs-record-dir": "FAIL"}, 1),
    "open-files": ('chmod 0 "$T_ROOT/_REC/.hidden"', {"open-files": "FAIL"}, 1),
    "lock": ("flock() { return 1; }", {"lock": "FAIL"}, 1),
    "lock-held": ("flock() { return 75; }", {"lock": "HELD"}, 3),
    "one-fails-then-one-is-held": ("srk_obs_ws() { return 1; }; flock() { return 75; }", {"obs": "FAIL", "lock": "HELD"}, 1),
    "one-fails-one-is-held": ("srk_uptime_s() { echo 5; }; srk_obs_ws() { return 1; }", {"uptime": "HELD", "obs": "FAIL"}, 1),
}


@pytest.mark.parametrize("names", [NAMES, KEPT])
@pytest.mark.parametrize("name", sorted(DRY))
def test_a_dry_run_names_the_failed_check_runs_the_others_and_fails(tmp_path, name, names):
    hook, want, rc = DRY[name]
    box = Box(tmp_path, names=names)
    r = box.run(hook=hook)
    assert checks(r) == dict(ALL_OK, **want), (r.stdout, r.stderr)
    assert r.returncode == rc
    assert set(os.listdir(box.rec)) >= set(names)


@pytest.mark.parametrize("now,state", [(at(4, 59, 59), "outside"), (at(12), "outside"), (at(5), "ok"), (at(7), "outside")])
def test_a_dry_run_reports_the_window_but_a_run_at_noon_is_no_failure(box, now, state):
    r = box.run(now=now)
    assert r.returncode == 0 and checks(r) == dict(ALL_OK, **{"time-window": state}), (r.stdout, r.stderr)


def test_execute_deletes_exactly_the_planned_files_oldest_first(box):
    r = box.run("--execute")
    assert r.returncode == 0, r.stderr
    assert box.left() == KEPT
    assert re.findall(r"^ *deleted .*?(2026.*)$", r.stdout, re.M) == OLD
    assert box.ws_reads() == 3                # read again before every single delete
    # the journal gets the recordings and a count, not every other file in each run (a held one repeats)
    assert "IGNORE" not in r.stdout and "%d other entries" % len(box.other) in r.stdout
    assert "IGNORE" in box.run().stdout


def test_a_second_execute_has_nothing_to_do_and_asks_obs_nothing(box):
    assert box.run("--execute").returncode == 0
    before = box.ws_reads()
    r = box.run("--execute", hook="srk_obs_count() { echo no >> \"$T_ROOT/ws.log\"; return 1; }")
    assert r.returncode == 0 and "nothing to delete" in r.stdout, (r.stdout, r.stderr)
    assert box.left() == KEPT and box.ws_reads() == before


def test_the_keep_count_is_the_files(box):
    (box.root / "keep.conf").write_text("STRIH_RECORDINGS_KEEP=4\n")
    assert box.run("--execute").returncode == 0
    assert box.left() == NAMES[1:]


@pytest.mark.parametrize("text", [None, "", "STRIH_RECORDINGS_KEEP=1\n", "STRIH_RECORDINGS_KEEP=none\n",
                                  "STRIH_RECORDINGS_KEEP=2\nSTRIH_RECORDINGS_KEEP=3\n", "KEEP=2\n", "2\n",
                                  "STRIH_RECORDINGS_KEEP=2\nx\n", "STRIH_RECORDINGS_KEEP=$(touch pwned)2\n"])
def test_a_missing_or_odd_keep_count_deletes_nothing(box, text):
    conf = box.root / "keep.conf"
    conf.unlink()
    if text is not None:
        conf.write_text(text)
    r = box.run("--execute")
    assert r.returncode == 1 and "STRIH_RECORDINGS_KEEP" in r.stderr, r.stderr
    assert box.left() == NAMES


@pytest.mark.parametrize("args", [
    ("--delete",), ("--execute", "--execute"), ("--execute", "--status"), ("--keep", "2"), ("",), ("dry-run",),
    ("--any-time",), ("--any-time", "--status"), ("--any-time", "--report"), ("--execute", "--report"),
    ("--status", "--report"), ("--execute", "--any-time", "--any-time"), ("--any-time", "--help"),
    ("--execute", "--any-time=1"), ("--execute", "--any"), ("--execute --any-time",)])
def test_an_unknown_or_combined_argument_is_usage(box, args):
    r = box.run(*args)
    assert r.returncode == 2, (r.stdout, r.stderr)
    assert box.left() == NAMES


# --- each stop condition ------------------------------------------------------------------------------------

STOPS = {
    "recording": ("srk_obs_ws() { echo recording; }", 3, "OBS is recording"),
    "streaming": ("srk_obs_ws() { echo streaming; }", 3, "OBS is streaming"),
    "replay-buffer": ("srk_obs_ws() { echo replay-buffer; }", 3, "OBS is replay-buffer"),
    "record-dir-differs": ("srk_obs_dir() { return 1; }", 1, "record"),
    "lock-error": ("flock() { return 1; }", 1, "cannot lock"),
    "lock-no-tool": ("flock() { return 127; }", 1, "cannot lock"),
    "pgrep-usage-error": ("eval \"$REAL_COUNT\"; pgrep() { echo 1; return 2; }", 1, "OBS processes"),
    "pgrep-fatal-error": ("eval \"$REAL_COUNT\"; pgrep() { echo 1; return 3; }", 1, "OBS processes"),
    "pgrep-missing": ("eval \"$REAL_COUNT\"; pgrep() { echo 1; return 127; }", 1, "OBS processes"),
    "pgrep-none": ("eval \"$REAL_COUNT\"; pgrep() { echo 0; return 1; }", 3, "OBS is not running"),
    "zone-missing": ("SRK_ZONEFILE=/nowhere", 1, "time"),
    "zone-is-utc": ("SRK_ZONEFILE=/usr/share/zoneinfo/UTC", 1, "time"),
    "zone-date-failed": ("date() { return 1; }; srk_now() { echo \"$T_NOW\"; }", 1, "time"),
    "zone-other-epoch": ("date() { echo '5 +0100 1 2026-11-30 05-30-00'; }; srk_now() { echo \"$T_NOW\"; }", 1, "time"),
    "clock-odd": ("srk_now() { echo soon; }", 1, "clock"),
    "ws-unreadable": ("srk_obs_ws() { return 1; }", 1, "cannot be read"),
    "ws-empty": ("srk_obs_ws() { :; }", 1, "cannot be read"),
    "ws-odd": ("srk_obs_ws() { echo 'idle?'; }", 1, "cannot be read"),
    "ws-idle-but-failed": ("srk_obs_ws() { echo idle; return 1; }", 1, "cannot be read"),
    "obs-off": ("srk_obs_count() { echo 0; }", 3, "OBS is not running"),
    "vs-recording": ("srk_obs_count() { echo 0; }; srk_vs() { echo recording; }", 3, "vswitcher is recording"),
    "vs-unreadable": ("srk_obs_count() { echo 0; }; srk_vs() { echo idle; return 1; }", 1, "vswitcher cannot be read"),
    "vs-odd": ("srk_obs_count() { echo 0; }; srk_vs() { :; }", 1, "vswitcher cannot be read"),
    "vs-dir-differs": ("srk_obs_count() { echo 0; }; srk_vs() { echo idle; }; srk_vs_dir() { return 1; }", 1, "vswitcher records into"),
    "two-obs": ("srk_obs_count() { echo 2; }", 1, "2 OBS processes"),
    "obs-count-unreadable": ("srk_obs_count() { return 1; }", 1, "OBS processes"),
    "obs-count-odd": ("srk_obs_count() { echo 1x; }", 1, "OBS processes"),
    "just-booted": ("srk_uptime_s() { echo 3599; }", 3, "booted"),
    "uptime-unreadable": ("srk_uptime_s() { return 1; }", 1, "uptime"),
    "uptime-odd": ("srk_uptime_s() { echo; }", 1, "uptime"),
    "clock-unreadable": ("srk_now() { return 1; }", 1, "clock"),
    "root": ("srk_uid() { echo 0; }", 1, "root"),
    "uid-unreadable": ("srk_uid() { return 1; }", 1, "uid"),
    "not-the-owner": ("srk_uid() { echo 4242; }", 1, "owner"),
    "network-filesystem": ("srk_fs_type() { echo nfs; }", 1, "local"),
    "filesystem-unreadable": ("srk_fs_type() { return 1; }", 1, "local"),
    "home-unreadable": ("srk_home() { return 1; }", 1, "home"),
    "listing-failed": ("find() { printf 'f 1:1 5 5.0000000000 x\\0'; return 1; }", 1, "list"),
}


def test_with_no_obs_an_idle_vswitcher_answers_and_obs_is_never_asked(box):
    """issue 1656: a strih that vswitcher cuts keeps its two services too."""
    r = box.run("--execute", hook="srk_obs_count() { echo 0; }; srk_vs() { echo idle; }; srk_obs_dir() { return 1; }")
    assert r.returncode == 0, (r.stdout, r.stderr)
    assert box.left() == KEPT and box.ws_reads() == 0


@pytest.mark.parametrize("name", sorted(STOPS))
def test_each_stop_condition_alone_deletes_nothing(box, name):
    hook, rc, why = STOPS[name]
    r = box.run("--execute", hook=hook)
    assert box.left() == NAMES
    assert r.returncode == rc, (r.stdout, r.stderr)
    assert why in r.stderr, r.stderr


@pytest.mark.parametrize("name", sorted(STOPS))
def test_any_time_skips_none_of_them(box, name):
    """At noon, where --any-time is what lets the run start: every other condition still stops it."""
    hook, rc, why = STOPS[name]
    r = box.run("--execute", "--any-time", hook=hook, now=at(12))
    assert box.left() == NAMES, name
    assert r.returncode == rc and why in r.stderr, (r.returncode, r.stderr)


# --- the time window -----------------------------------------------------------------------------------------

WINDOW = [(at(4, 59, 59), False), (at(5), True), (at(5, 30), True), (at(6, 49, 59), True), (at(6, 50), False),
          (at(6, 59, 59), False), (at(7), False), (at(12), False), (at(0), False), (at(23, 59, 59, day=29), False)]


@pytest.mark.parametrize("now,inside", WINDOW)
def test_a_run_deletes_only_from_five_to_seven_with_time_left_for_the_guard(box, now, inside):
    r = box.run("--execute", now=now)
    assert (r.returncode, box.left()) == ((0, KEPT) if inside else (3, NAMES)), r.stderr
    assert inside or "05:00" in r.stderr


@pytest.mark.parametrize("date,rc", [
    ("%d +0100 1 2026-11-30 05-30-00", 0), ("%d +0200 1 2026-11-30 05-30-00", 0),
    ("%d +0000 1 2026-11-30 05-30-00", 1), ("5 +0100 1 2026-11-30 05-30-00", 1), ("", 1), ("%d +0100 1 2026-11-30 12-00-00", 3),
])
def test_the_window_check_alone_needs_an_answer_for_the_same_epoch(date, rc):
    r = subprocess.run(["bash", "-c", 'set -euo pipefail; . "$1"; a="$2"; SRK_NOW="$3"; '
                                      'date() { echo "$a"; }; rc=0; srk_gate_window || rc=$?; echo "$rc"',
                        "t", str(SCRIPT), date % NOW if "%d" in date else date, str(NOW)],
                       capture_output=True, text=True, timeout=60)
    assert r.stdout == "%d\n" % rc, (r.stdout, r.stderr)


def test_the_margin_covers_every_guard_call_of_one_turn_and_the_services_time_limit():
    text = SCRIPT.read_text()
    v = {k: int(re.search(r"^%s=(\d+)" % k, text, re.M).group(1))
         for k in ("SRK_WINDOW_MARGIN_S", "SRK_GUARD_TIMEOUT_S", "SRK_GUARD_KILL_S")}
    calls = len(re.findall(r"\{ srk_guard [a-z]", text))
    calls -= 2                                     # issue 1656: vs-state and vs-record-dir only instead of the two of OBS
    assert calls == 4                              # obs-state, obs-record-dir, open-check, delete
    assert v["SRK_WINDOW_MARGIN_S"] >= 2 * calls * (v["SRK_GUARD_TIMEOUT_S"] + v["SRK_GUARD_KILL_S"])
    unit = (REPO / "systemd" / "strih-recordings-keep.service.in").read_text()
    assert "TimeoutStartSec=%d\n" % v["SRK_WINDOW_MARGIN_S"] in unit


@pytest.mark.parametrize("month,day", [(3, 29), (10, 25), (7, 5)])
def test_the_window_is_local_time_in_summer_winter_and_on_both_dst_days(tmp_path, month, day):
    """The five names are in the past only for the autumn dates, so the run starts with no recordings."""
    box = Box(tmp_path, names=[])
    for n in os.listdir(box.rec):
        q = box.rec / n
        if q.is_file() and not q.is_symlink():
            q.unlink()
    for (h, m, sec), rc in (((4, 59, 59), 3), ((5, 0, 0), 0), ((6, 49, 59), 0), ((6, 50, 0), 3)):
        r = box.run("--execute", now=at(h, m, sec, day, month))
        assert r.returncode == rc, (h, m, sec, r.stdout, r.stderr)


def test_the_window_is_checked_again_before_every_delete(box):
    """The clock passes 06:50 after the first delete."""
    hook = r'''
eval "$(declare -f srk_delete | sed '1s/srk_delete/real_delete/')"
srk_delete() { real_delete "$@" || return $?; : > "$T_ROOT/late"; }
srk_now() { if [ -e "$T_ROOT/late" ]; then echo $((T_NOW + 1)); else echo "$T_NOW"; fi; }
'''
    r = box.run("--execute", hook=hook, now=at(6, 49, 59))
    assert r.returncode == 3 and "05:00" in r.stderr, r.stderr
    assert box.left() == NAMES[1:]


@pytest.mark.parametrize("args", [("--execute", "--any-time"), ("--any-time", "--execute")])
def test_any_time_skips_the_window_and_only_with_execute(box, args):
    assert box.run("--execute", now=at(12)).returncode == 3
    assert box.left() == NAMES
    assert box.run(*args, now=at(12)).returncode == 0
    assert box.left() == KEPT


def test_any_time_is_no_environment_variable_and_is_in_no_unit_and_no_install(box):
    for var in ("SRK_ANY_TIME", "ANY_TIME", "any_time", "any"):
        r = subprocess.run(["bash", "-c", HARNESS, "harness", "--execute"], env=dict(box.env("", at(12)), **{var: "1"}),
                           capture_output=True, text=True, timeout=120)
        assert r.returncode == 3 and box.left() == NAMES, var
    users = [f for d in ("systemd", "scripts/lib", "scripts") for f in (REPO / d).iterdir()
             if f.is_file() and f != SCRIPT and b"any-time" in f.read_bytes()]
    assert users == []
    assert "any-time" not in (REPO / "scripts" / "strih-boxes" / "strih-pp.env").read_text()


# --- never in a service window, not even with --any-time -----------------------------------------------------

# 29.11.2026 is a Sunday (07-14 h), 25.11. and 2.12. are Wednesdays (15-21 h). The margin before is 600 s.
SERVICE = [(at(6, 49, 59, 29), False), (at(6, 50, 0, 29), True), (at(7, 0, 0, 29), True), (at(13, 59, 59, 29), True),
           (at(14, 0, 0, 29), False), (at(14, 49, 59, 2, 12), False), (at(14, 50, 0, 2, 12), True),
           (at(15, 0, 0, 2, 12), True), (at(20, 59, 59, 2, 12), True), (at(21, 0, 0, 2, 12), False),
           (at(10, 0, 0, 2, 12), False), (at(18, 0, 0, 29), False), (at(10, 0, 0, 30), False), (at(18, 0, 0, 1, 12), False)]


def _older(box):
    """Only recordings from before all of these times: five service days, three of them to delete."""
    for n in NAMES:
        if n[:10] > "2026-11-25":
            (box.rec / n).unlink()
    put(box.rec, "2026-11-11 17-58-00.mkv")
    return ["2026-11-11 17-58-00.mkv"] + NAMES[:4]


@pytest.mark.parametrize("now,inside", SERVICE)
def test_any_time_is_refused_in_a_service_window_and_shortly_before_it(box, now, inside):
    before = _older(box)
    assert len(before) == 5
    r = box.run("--execute", "--any-time", now=now)
    left = [n for n in before if (box.rec / n).exists()]
    assert (r.returncode, left) == ((3, before) if inside else (0, before[-2:])), (r.stdout, r.stderr)
    assert inside == ("service window" in r.stderr)


def test_a_service_window_is_refused_before_anything_else_is_read(box):
    """Not even the keep count, the uptime, the profile or the directory is read."""
    (box.root / "keep.conf").unlink()
    (box.profile / "basic.ini").unlink()
    hook = 'for f in srk_uptime_s srk_home srk_uid srk_obs_count find flock; do eval "$f() { echo $f >> \\"$T_ROOT/read\\"; return 1; }"; done'
    r = box.run("--execute", "--any-time", hook=hook, now=at(10, 0, 0, 29))
    assert r.returncode == 3 and "service window" in r.stderr and "STRIH_RECORDINGS_KEEP" not in r.stderr, r.stderr
    assert not (box.root / "read").exists()
    (box.root / "keep.conf").write_text("STRIH_RECORDINGS_KEEP=2\n")
    assert box.run("--execute", "--any-time", hook=hook, now=at(12)).returncode == 1
    assert (box.root / "read").read_text() == "srk_uptime_s\n"


@pytest.mark.parametrize("first,later", [(at(6, 49, 59, 29), at(6, 50, 0, 29)), (at(6, 40, 0, 29), at(8, 0, 0, 29)),
                                         (at(14, 49, 59, 2, 12), at(14, 50, 0, 2, 12))])
def test_a_run_that_reaches_a_service_window_stops_before_the_next_delete(box, first, later):
    before = _older(box)
    hook = r'''
eval "$(declare -f srk_delete | sed '1s/srk_delete/real_delete/')"
srk_delete() { real_delete "$@" || return $?; : > "$T_ROOT/late"; }
srk_now() { if [ -e "$T_ROOT/late" ]; then echo %d; else echo "$T_NOW"; fi; }
''' % later
    r = box.run("--execute", "--any-time", hook=hook, now=first)
    assert r.returncode == 3 and "service window" in r.stderr, (r.stdout, r.stderr)
    assert [n for n in before if (box.rec / n).exists()] == before[1:]


def _service_gate(now, hook=""):
    r = subprocess.run(["bash", "-c", 'set -euo pipefail; . "$1"; SRK_NOW="$2"; ' + hook + '\nrc=0; srk_gate_service || rc=$?; echo "$rc"',
                        "t", str(SCRIPT), str(now)], capture_output=True, text=True, timeout=60,
                       env=dict(os.environ, TZ="America/New_York", TZDIR="/nowhere"))
    return r.stdout.strip()


@pytest.mark.parametrize("month,day", [(3, 29), (10, 25), (7, 5)])
def test_the_service_windows_are_local_time_on_both_dst_sundays(month, day):
    for (h, m, sec), rc in (((6, 49, 59), "0"), ((6, 50, 0), "3"), ((13, 59, 59), "3"), ((14, 0, 0), "0")):
        assert _service_gate(at(h, m, sec, day, month)) == rc, (h, m, sec)


def test_the_service_margin_is_real_time_over_a_clock_change():
    """A window from 03:00 on both DST Sundays. In March the clock jumps from 02:00 to 03:00, so 01:50 is
    10 min before it. In October 02:50 happens twice and only the second one is 10 min before it."""
    hook = 'SRK_SERVICE_WINDOWS=("7 030000 140000")'
    march, october = at(3, 0, 0, 29, 3), at(3, 0, 0, 25, 10)
    for start in (march, october):
        for before, rc in ((601, "0"), (600, "3"), (1, "3"), (0, "3"), (3600, "0")):
            assert _service_gate(start - before, hook) == rc, (start, before)


@pytest.mark.parametrize("hook", ["SRK_ZONEFILE=/nowhere", "date() { return 1; }", "date() { echo '5 +0100 1 2026-11-30 12-00-00'; }",
                                  'date() { if [ "$2" = "@%d" ]; then command date "$@"; else return 1; fi; }' % NOW])
def test_an_unreadable_local_time_is_never_outside_a_service_window(hook):
    assert _service_gate(NOW, hook) == "1"


def test_a_dry_run_in_a_service_window_says_so(box):
    for n in NAMES[-1:]:
        (box.rec / n).unlink()
    r = box.run(now=at(10, 0, 0, 29))
    assert r.returncode == 3 and checks(r) == dict(ALL_OK, **{"service-window": "HELD", "time-window": "outside"}), r.stdout


# --- signals -------------------------------------------------------------------------------------------------

SLOW_GUARD = r'''
import os, subprocess, sys, time
root, real = os.environ.get("T_ROOT") or os.path.dirname(os.path.abspath(__file__)), %r
if sys.argv[1] == %r:
    with open(root + "/in-guard", "a") as f:
        f.write("x")
    end = time.time() + 30
    while not os.path.exists(root + "/go") and time.time() < end:
        time.sleep(0.02)
sys.exit(subprocess.run(["/usr/bin/python3", "-I", "-B", real] + sys.argv[1:]).returncode)
'''


def _default_signals():
    # a parent started with `&` or nohup ignores some of them, and bash can't trap what it inherits ignored
    for s in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        signal.signal(s, signal.SIG_DFL)


@pytest.mark.parametrize("group", [False, True])
@pytest.mark.parametrize("sig", [signal.SIGINT, signal.SIGTERM, signal.SIGHUP])
@pytest.mark.parametrize("call", ["open-check", "delete"])
def test_a_signal_during_a_guard_call_stops_before_the_next_delete(box, sig, group, call):
    """A real signal while the real `timeout` waits for the guard: to bash alone (systemd, kill) or to its
    whole process group (Ctrl-C in a terminal). `timeout` puts the guard into a group of its own, so the
    guard always finishes: a delete that has started is completed, and nothing more is deleted."""
    slow = box.root / "slow_guard.py"
    slow.write_text(SLOW_GUARD % (str(SCRIPT.parent / "strih_recordings_guard.py"), call))
    p = subprocess.Popen(["bash", "-c", HARNESS, "harness", "--execute"], env=box.env('SRK_GUARD="$T_ROOT/slow_guard.py"'),
                         start_new_session=True, preexec_fn=_default_signals,
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    end = time.time() + 30
    while not (box.root / "in-guard").exists() and p.poll() is None and time.time() < end:
        time.sleep(0.02)
    assert p.poll() is None, p.communicate()
    (os.killpg if group else os.kill)(p.pid, sig)
    time.sleep(0.3)
    assert p.poll() is None, "bash left the guard running alone"
    (box.root / "go").write_text("")
    out, err = p.communicate(timeout=60)
    assert p.returncode == 3 and "stopped by SIG%s" % sig.name[3:] in err, (p.returncode, out, err)
    assert box.left() == (NAMES[1:] if call == "delete" else NAMES)
    assert (box.root / "in-guard").read_text() == "x"
    if call == "delete":
        assert "%s was deleted" % NAMES[0] in err
    (box.root / "go").unlink()
    assert box.run("--execute").returncode == 0       # the lock is free again
    assert box.left() == KEPT


# --- at most three deletes per run ----------------------------------------------------------------------------

MORE = ["2026-11-01 09-58-00.mkv", "2026-11-04 17-58-00.mkv", "2026-11-08 09-58-00.mkv", "2026-11-11 17-58-00.mkv"]


def _deletes(r):
    return re.findall(r"^ *deleted .*?(2026.*)$", r.stdout, re.M)


def test_one_run_deletes_at_most_three_and_says_how_many_wait(box):
    for n in MORE:
        put(box.rec, n)
    gone = MORE + OLD                            # seven recordings to delete, oldest first
    need = "SRK_MIN_FREE_BYTES=900000000000"     # all seven are needed
    for batch, rest in ((gone[:3], 4), (gone[3:6], 1), (gone[6:], 0)):
        assert "delete=%d\n" % (rest + len(batch)) in box.run("--status", hook=need).stdout    # every pending one, not the limit
        before = box.ws_reads()
        r = box.run("--execute", hook=need)
        assert r.returncode == 0 and _deletes(r) == batch, (r.stdout, r.stderr)
        assert box.ws_reads() - before == len(batch)        # nothing is asked for what must wait
        assert ("%d recording(s) wait for the next run" % rest in r.stdout) == (rest > 0), r.stdout
        assert ("wait for the next run" in r.stdout) == (rest > 0)
    assert box.left() == KEPT


def test_exactly_three_leave_nothing_waiting_and_any_time_has_the_same_limit(box):
    put(box.rec, MORE[0])
    r = box.run("--execute", "--any-time", now=at(12))
    assert r.returncode == 0 and _deletes(r) == [MORE[0]] + OLD[:2] and "1 recording(s) wait" in r.stdout, r.stdout
    assert box.left() == OLD[2:] + KEPT


def test_the_limit_is_a_constant_and_fewer_is_fewer(box):
    assert "\nSRK_MAX_DELETES=3 " in SCRIPT.read_text()
    r = box.run("--execute", hook="SRK_MAX_DELETES=1")
    assert r.returncode == 0 and _deletes(r) == OLD[:1] and "2 recording(s) wait" in r.stdout, r.stdout


def test_a_partly_deleted_day_neither_moves_the_cutoff_nor_is_forgotten(tmp_path):
    """Six parts of the oldest day: after three deletes it's no service day any more, and the rest still goes."""
    names = ["2026-11-18 %s.mkv" % t for t in ("17-00-00", "17-15-00", "17-30-00", "17-45-00", "18-00-00", "18-15-00")]
    box = Box(tmp_path, names=KEPT)
    for n in names:
        put(box.rec, n, size=2 * GIB, mtime=_epoch(n[:19]) + 900)
    for batch, days in ((names[:3], 3), (names[3:], 2)):
        assert "service_days=%d\n" % days in box.run("--status").stdout
        assert _deletes(box.run("--execute")) == batch
    assert box.left() == KEPT


# --- a paused or suspended run --------------------------------------------------------------------------------

def test_a_turn_that_takes_too_long_deletes_nothing(box):
    r = box.run("--execute", hook="SRK_MAX_TURN_S=1; srk_open_check() { sleep 2.2; }")
    assert r.returncode == 3 and "paused or too slow" in r.stderr and "longer than 1 s" in r.stderr, r.stderr
    assert box.left() == NAMES


def test_the_time_limit_starts_before_the_listing_of_each_turn(box):
    """A pause in the listing of the second turn stops that delete: the time starts before it, per turn."""
    hook = r'''
SRK_MAX_TURN_S=2
find() { echo x >> "$T_ROOT/lists"; if [ "$(wc -l < "$T_ROOT/lists")" -eq 3 ]; then sleep 3.2; fi; command find "$@"; }
'''
    r = box.run("--execute", hook=hook)
    assert r.returncode == 3 and "paused or too slow" in r.stderr, r.stderr
    assert box.left() == NAMES[1:]


def test_each_turn_gets_its_own_start_time(box):
    """Three deletes, plus the last turn that finds nothing to delete: four readings of the boot clock."""
    hook = r'''
eval "$(declare -f srk_boottime | sed '1s/srk_boottime/real_boottime/')"
srk_boottime() { echo x >> "$T_ROOT/boot"; real_boottime; }
'''
    assert box.run("--execute", hook=hook).returncode == 0
    assert box.left() == KEPT
    assert (box.root / "boot").read_text() == "x\n" * 4


@pytest.mark.parametrize("pause,left", [(0, KEPT), (7, NAMES)])
def test_a_run_that_is_stopped_and_resumed_deletes_nothing(box, pause, left):
    """SIGSTOP is what Ctrl-Z (SIGTSTP) does to a shell. It is stopped after its last check, before the delete."""
    hook = r'''
SRK_MAX_TURN_S=5
srk_open_check() { srk_guard open-check "$1" >/dev/null || return $?; if [ ! -e "$T_ROOT/go" ]; then : > "$T_ROOT/here"
  while [ ! -e "$T_ROOT/go" ]; do sleep 0.05; done; fi; }
'''
    p = subprocess.Popen(["bash", "-c", HARNESS, "harness", "--execute"], env=box.env(hook), start_new_session=True,
                         preexec_fn=_default_signals, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    end = time.time() + 30
    while not (box.root / "here").exists() and p.poll() is None and time.time() < end:
        time.sleep(0.02)
    os.killpg(p.pid, signal.SIGSTOP)
    (box.root / "go").write_text("")
    time.sleep(pause)
    os.killpg(p.pid, signal.SIGCONT)
    out, err = p.communicate(timeout=60)
    assert box.left() == left, (out, err)
    assert p.returncode == (3 if pause else 0) and ("paused or too slow" in err) == bool(pause), (out, err)


@pytest.mark.parametrize("hook", ["srk_boottime() { return 1; }", "srk_boottime() { echo soon; }", "srk_boottime() { :; }",
                                  "srk_boottime() { echo 5; return 1; }"])
def test_an_unreadable_boot_clock_deletes_nothing(box, hook):
    r = box.run("--execute", hook=hook)
    assert r.returncode == 1 and "boot clock" in r.stderr, r.stderr
    assert box.left() == NAMES


def test_exactly_one_hour_of_uptime_is_enough(box):
    assert box.run("--execute", hook="srk_uptime_s() { echo 3600; }").returncode == 0
    assert box.left() == KEPT


@pytest.mark.parametrize("name", [".hidden", "strih700105.mkv", "2026-11-01 03-00-00.mkv", KEPT[-1]])
def test_any_file_changed_within_the_hour_stops_the_run(box, name):
    p = box.rec / name
    now = NOW
    os.utime(p, (now - 3599,) * 2)
    r = box.run("--execute", now=now)
    assert r.returncode == 3 and "changed" in r.stderr, (r.stdout, r.stderr)
    assert box.left() == NAMES
    os.utime(p, (now - 3600,) * 2)
    for n in os.listdir(box.rec):   # the hour is over for every file, at this "now" too
        q = box.rec / n
        if q.is_file() and not q.is_symlink():
            assert q.stat().st_mtime <= now - 3600
    assert box.run("--execute", now=now).returncode == 0
    assert box.left() == KEPT


def test_a_file_from_the_future_stops_the_run(box):
    os.utime(box.rec / ".hidden", (NOW + 5,) * 2)
    r = box.run("--execute")
    assert r.returncode == 1 and "future" in r.stderr, r.stderr
    assert box.left() == NAMES


@pytest.mark.parametrize("how", ["read", "write", "mmap"])
@pytest.mark.parametrize("name", [OLD[0], KEPT[0], "2026-11-01 03-00-00.mkv", ".hidden"])
def test_any_open_file_in_the_directory_stops_the_run(box, name, how):
    if how == "mmap" and name == ".hidden":
        (box.rec / name).write_bytes(b"x" * 8192)
        os.utime(box.rec / name, (NOW - 90000,) * 2)
    with Holder(how, box.rec / name):
        r = box.run("--execute")
    assert r.returncode == 3 and "open" in r.stderr, (r.stdout, r.stderr)
    assert box.left() == NAMES


def test_a_file_whose_use_cannot_be_checked_stops_the_run(box):
    (box.rec / ".hidden").chmod(0)
    r = box.run("--execute")
    assert r.returncode == 1 and ".hidden" in r.stderr, (r.stdout, r.stderr)
    assert box.left() == NAMES


def test_odd_recordings_stop_the_run(box):
    put(box.rec, KEPT[0][:-3] + "mp4")
    box.other = sorted(box.other + [KEPT[0][:-3] + "mp4"])
    r = box.run("--execute")
    assert r.returncode == 1 and "same start" in r.stderr, r.stderr
    assert box.left() == NAMES


# --- the record directory ------------------------------------------------------------------------------------

def test_a_symlinked_relative_missing_or_unresolvable_directory_is_refused(box):
    os.symlink(box.rec, box.root / "link")
    (box.root / "via").symlink_to(box.root)
    for value in (box.root / "link", box.root / "via" / "_REC", box.root / "none", "_REC", ".", box.root / "keep.conf",
                  "%s/../_REC" % box.rec):
        box.record_dir(value)
        r = box.run("--execute", hook="srk_obs_dir() { :; }")    # the OBS check would refuse a symlink too
        assert r.returncode == 1 and "record directory" in r.stderr, (value, r.stdout, r.stderr)
        assert box.left() == NAMES
    (box.profile / "basic.ini").unlink()
    assert box.run("--execute").returncode == 1
    (box.profile.parents[2] / "user.ini").unlink()
    r = box.run("--execute")
    assert r.returncode == 1 and "active OBS profile" in r.stderr
    assert box.left() == NAMES


def test_a_trailing_slash_is_the_same_directory(box):
    box.record_dir("%s/" % box.rec)
    assert box.run("--execute").returncode == 0
    assert box.left() == KEPT


def test_the_listing_does_not_trust_bashs_wait(box):
    """bash's `wait "$!"` returned -1 for 3 of 107600 fresh shells although find had exited 0 (dev1, loaded)."""
    r = box.run("--execute", hook="wait() { return 255; }")
    assert r.returncode == 0, r.stderr
    assert box.left() == KEPT


@pytest.mark.parametrize("find", [
    'command find "$@"; return 1',                                        # complete, but failed
    'command find "$@" | head -c -1; return 0',                           # the last record is cut off
    'command find "$@" | head -c 60; return 0',
    'kill -KILL "$BASHPID"',                                              # nothing at all, not even a status
    'command find "$@"; kill -KILL "$BASHPID"',                           # every record, but no status
    'command find "$@"; printf "rc=0\\0"; kill -KILL "$BASHPID"; ',
])
def test_a_failed_or_cut_off_listing_is_refused(box, find):
    if "printf" in find:      # a file named like the status record can't stand in for it
        find = find.replace('printf "rc=0\\0"', 'printf "f 1:1 5 5.0000000000 rc=0\\0"')
    r = box.run("--execute", hook="find() { %s; }" % find.rstrip("; "))
    assert r.returncode == 1 and "list" in r.stderr, (r.returncode, r.stderr)
    assert box.left() == NAMES


def test_a_file_named_like_the_listing_status_is_just_a_file(box):
    put(box.rec, "rc=0", size=3, mtime=NOW - 90000)
    put(box.rec, "rc=1", size=3, mtime=NOW - 90000)
    box.other = sorted(box.other + ["rc=0", "rc=1"])
    assert box.run("--execute").returncode == 0
    assert box.left() == KEPT


@pytest.mark.parametrize("mode", [0o300, 0o500, 0o600])
def test_a_directory_without_full_access_is_refused_before_it_is_listed(box, mode):
    box.rec.chmod(mode)
    try:
        r = box.run("--execute")
    finally:
        box.rec.chmod(0o755)
    assert r.returncode == 1 and "no full access" in r.stderr, (r.stdout, r.stderr)
    assert box.left() == NAMES


def test_a_second_run_is_held_by_the_lock(box):
    with subprocess.Popen(["flock", str(box.rec), "sh", "-c", "echo locked; cat >/dev/null"],
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as p:
        assert p.stdout.readline() == "locked\n"
        r = box.run("--execute")
        p.communicate("")
    assert r.returncode == 3 and "another run" in r.stderr, (r.stdout, r.stderr)
    assert box.left() == NAMES
    assert box.run("--execute").returncode == 0


# --- checked again before each delete --------------------------------------------------------------------------

def _second_read(then):
    """A websocket read that answers idle, and runs THEN on the second read (before the second delete)."""
    return ('srk_obs_ws() { echo ws >> "$T_ROOT/ws.log"; if [ "$(wc -l < "$T_ROOT/ws.log")" -ge 2 ]; then %s; fi; echo idle; }'
            % then)


def test_a_recording_that_starts_between_two_deletes_stops_the_rest(box):
    r = box.run("--execute", hook=_second_read("echo recording; return 0"))
    assert r.returncode == 3 and "OBS is recording" in r.stderr
    assert box.left() == NAMES[1:]


def test_an_unreadable_status_between_two_deletes_stops_the_rest(box):
    r = box.run("--execute", hook=_second_read("return 1"))
    assert r.returncode == 1
    assert box.left() == NAMES[1:]


def test_a_file_opened_between_two_deletes_stops_the_rest(box):
    then = ('if [ ! -e "$T_ROOT/held" ]; then exec 7<"$T_ROOT/_REC/%s"; sleep 5 <&7 >/dev/null 2>&1 & : > "$T_ROOT/held"; fi'
            % KEPT[0])
    r = box.run("--execute", hook=_second_read(then))
    assert r.returncode == 3 and "open" in r.stderr, (r.stdout, r.stderr)
    assert box.left() == NAMES[1:]


def test_a_new_file_between_two_deletes_stops_the_rest(box):
    hook = r'''
eval "$(declare -f srk_delete | sed '1s/srk_delete/real_delete/')"
srk_delete() { real_delete "$@" || return $?; : > "$T_ROOT/_REC/new.mkv"; touch -d "@$T_NOW" "$T_ROOT/_REC/new.mkv"; }
'''
    box.other = sorted(box.other + ["new.mkv"])
    r = box.run("--execute", hook=hook)
    assert r.returncode == 3 and "changed" in r.stderr, (r.stdout, r.stderr)
    assert box.left() == NAMES[1:]


@pytest.mark.parametrize("change", [
    'mv "$f" "$T_ROOT/moved"; truncate -r "$T_ROOT/moved" "$f"; touch -r "$T_ROOT/moved" "$f"',    # replaced, same size + mtime
    'touch -r "$f" "$T_ROOT/ref"; truncate -s +1 "$f"; touch -r "$T_ROOT/ref" "$f"',  # grown, same mtime
    'touch -d "$(stat -c %y "$f") + 1 second" "$f"',                                  # touched
])
def test_a_planned_file_that_is_not_the_same_any_more_is_never_deleted(box, change):
    """Changed after the listing that planned it, right before its delete."""
    hook = r'''
eval "$(declare -f srk_delete | sed '1s/srk_delete/real_delete/')"
srk_delete() { local f="$T_ROOT/_REC/%s"; %s; real_delete "$@"; }
''' % (OLD[0], change)
    r = box.run("--execute", hook=hook)
    assert r.returncode == 1 and "changed since the plan" in r.stderr, (r.stdout, r.stderr)
    assert box.left() == NAMES


def test_a_file_replaced_before_its_own_turn_is_never_deleted(box):
    """Changed after the first plan, before a LATER listing: the new file was never planned."""
    f = '"$T_ROOT/_REC/%s"' % OLD[1]
    hook = r'''
eval "$(declare -f srk_delete | sed '1s/srk_delete/real_delete/')"
srk_delete() { real_delete "$@" || return $?; mv %s "$T_ROOT/moved"; truncate -r "$T_ROOT/moved" %s; touch -r "$T_ROOT/moved" %s; }
''' % (f, f, f)
    r = box.run("--execute", hook=hook)
    assert r.returncode == 1 and "not the planned file" in r.stderr, (r.stdout, r.stderr)
    assert box.left() == NAMES[1:]


def test_when_kept_recordings_disappear_the_remaining_ones_are_kept(box):
    hook = r'''
eval "$(declare -f srk_delete | sed '1s/srk_delete/real_delete/')"
srk_delete() { real_delete "$@" || return $?; mv "$T_ROOT/_REC/%s" "$T_ROOT/_REC/%s" "$T_ROOT"; }
''' % tuple(KEPT)
    r = box.run("--execute", hook=hook)
    assert r.returncode == 0, r.stderr
    assert box.left() == OLD[1:]           # two are left, so nothing more may go


def test_a_symlink_that_takes_a_planned_name_is_never_followed(box):
    hook = r'''
eval "$(declare -f srk_delete | sed '1s/srk_delete/real_delete/')"
srk_delete() { mv "$T_ROOT/_REC/%s" "$T_ROOT/moved"; ln -s "$T_ROOT/moved" "$T_ROOT/_REC/%s"; real_delete "$@"; }
''' % (OLD[0], OLD[0])
    r = box.run("--execute", hook=hook)
    assert r.returncode == 1, (r.stdout, r.stderr)
    assert box.left() == NAMES and (box.root / "moved").stat().st_size == BIG


def test_a_delete_that_reports_success_but_left_the_file_is_an_error(box):
    r = box.run("--execute", hook="srk_delete() { return 0; }")
    assert r.returncode == 1 and "still there" in r.stderr, (r.stdout, r.stderr)
    assert box.left() == NAMES


def test_a_killed_run_leaves_whole_files_and_no_lock(box):
    hook = _second_read('echo $BASHPID > "$T_ROOT/waiting"; sleep 60')
    p = subprocess.Popen(["bash", "-c", HARNESS, "harness", "--execute"], env=box.env(hook), start_new_session=True,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    deadline = time.time() + 60
    while not (box.root / "waiting").exists() and p.poll() is None and time.time() < deadline:
        time.sleep(0.05)
    os.killpg(p.pid, signal.SIGKILL)
    assert p.wait() == -signal.SIGKILL
    assert box.left() == NAMES[1:]
    assert all((box.rec / n).stat().st_size == BIG for n in NAMES[1:])
    (box.root / "ws.log").unlink()
    assert box.run("--execute").returncode == 0
    assert box.left() == KEPT


# --- --status, what verify-strih reads -------------------------------------------------------------------------

def _status(r):
    assert r.returncode == 0, r.stderr
    return dict(line.split("=", 1) for line in r.stdout.splitlines())


def test_status_reports_the_largest_service_day_with_all_its_parts_and_the_free_space(box):
    put(box.rec, "bigger-but-foreign.mkv", size=90 * GIB, mtime=NOW - 90000)
    put(box.rec, "2026-11-24 10-00-00.mkv", size=90 * GIB)          # a Tuesday is no service day
    # the parts of 25.11.: one before the window, one in it, one below 1 GiB
    put(box.rec, "2026-11-25 14-00-00.mkv", size=5 * GIB)
    put(box.rec, "2026-11-25 20-00-00.mkv", size=7 * GIB)
    put(box.rec, "2026-11-25 21-30-00.mkv", size=GIB - 1)
    box.other = sorted(set(os.listdir(box.rec)) - set(NAMES))
    s = _status(box.run("--status", hook='eval "$REAL_FREE"'))
    assert s["dir"] == str(box.rec)
    assert s["service_days"] == "5" and s["largest_day"] == str(BIG + 12 * GIB)
    assert s["plan"] == "ok" and s["keep"] == "2"
    st = os.statvfs(box.rec)
    assert abs(int(s["free"]) - st.f_bavail * st.f_frsize) < 2 << 30
    assert box.left() == NAMES and box.ws_reads() == 0


def test_status_with_no_recording_and_with_a_plan_that_refuses(box):
    for n in NAMES:
        (box.rec / n).unlink()
    s = _status(box.run("--status"))
    assert (s["service_days"], s["largest_day"], s["plan"], s["delete"]) == ("0", "0", "ok", "0")
    put(box.rec, KEPT[0])
    put(box.rec, KEPT[0][:-3] + "mp4")
    s = _status(box.run("--status"))
    assert s["plan"] == "refused" and s["service_days"] == "0" and s["delete"] == "0"


@pytest.mark.parametrize("mode", ["--status", "--report"])
@pytest.mark.parametrize("hook", ["srk_free_bytes() { return 1; }", "srk_free_bytes() { echo lots; }",
                                  "srk_home() { return 1; }", "srk_uid() { echo 0; }", 'SRK_CONF="$T_ROOT/none"'])
def test_status_and_report_fail_when_anything_is_unreadable(box, hook, mode):
    r = box.run(mode, hook=hook)
    assert r.returncode == 1 and "STATUS OK" not in r.stdout, r.stdout
    assert (r.stdout == "") if mode == "--status" else r.stdout.startswith("STATUS UNKNOWN"), r.stdout


@pytest.mark.parametrize("largest,want", [
    (0, 45 * GB), (13 * GB, 45 * GB), (25 * GB - 1, 45 * GB), (25 * GB, 45 * GB), (25 * GB + 1, 45 * GB + 1), (60 * GB, 80 * GB)])
def test_the_space_needed_is_the_largest_day_plus_20_gb_and_at_least_45(largest, want):
    r = subprocess.run(["bash", "-c", 'set -euo pipefail; . "$1"; srk_need "$2"', "t", str(SCRIPT), str(largest)],
                       capture_output=True, text=True, timeout=60)
    assert r.stdout == "%d\n" % want, r.stderr


FREE = "srk_free_bytes() { echo %d; }"


@pytest.mark.parametrize("names,free,now,overdue", [
    (5, 0, NOW, "no"), (5, 0, at(11, 59, day=1, month=12), "no"), (5, 0, at(12, 1, day=1, month=12), "yes"),
    (5, 45 * GB, at(12, 1, day=1, month=12), "no"),                    # there is room, so nothing waits
    (2, 0, at(12, 1, day=1, month=12), "no"), (0, 0, NOW, "no")])
def test_deletes_that_wait_two_days_after_the_last_service_are_overdue(tmp_path, names, free, now, overdue):
    box = Box(tmp_path, names=NAMES[5 - names:] if names else [])
    assert _status(box.run("--status", hook=FREE % free, now=now))["overdue"] == overdue


# --- issue 1726: the recordings stay while there is room ---------------------------------------------------------

HOURS = "; srk_next_hours() { echo %s; }"


@pytest.mark.parametrize("free,gone", [
    (45 * GB, 0), (45 * GB - 1, 1), (34 * GB, 1), (34 * GB - 1, 2), (23 * GB, 2), (23 * GB - 1, 3), (0, 3)])
def test_only_the_oldest_recordings_that_the_next_service_needs_are_planned(box, free, gone):
    s = _status(box.run("--status", hook=FREE % free))
    assert (s["delete"], s["after"]) == (str(gone), str(free + gone * BIG))
    r = box.run(hook=FREE % free)
    assert re.findall(r"^  DELETE +\d+ bytes  (.*)$", r.stdout, re.M) == OLD[:gone]
    kept = [n for n in re.findall(r"^  KEEP +\d+ bytes  (.*)$", r.stdout, re.M)]
    assert kept == sorted(NAMES[gone:], reverse=True)


def test_a_run_stops_as_soon_as_there_is_room(box):
    """The free space grows with each delete; the last two services stay on a disk that is too small."""
    grows = 'srk_free_bytes() { echo $(( %d + (5 - $(ls "$1" | grep -c "^2026-11-[12][0-9] [01]")) * 11000000000 )); }'
    put(box.rec, "2026-11-01 03-00-00.mkv", size=500 << 20)
    r = box.run("--execute", hook=grows % (30 * GB))
    assert r.returncode == 0, r.stderr
    assert box.left() == NAMES[2:], r.stdout
    assert box.run("--execute", hook=grows % (30 * GB)).returncode == 0 and box.left() == NAMES[2:]
    assert box.run("--execute", hook=FREE % 0).returncode == 0 and box.left() == KEPT
    assert box.run("--execute", hook=FREE % 0).returncode == 0 and box.left() == KEPT


@pytest.mark.parametrize("hours,need", [
    ("7", 2384 * GB // 10), ("1", 512 * GB // 10), ("24", 7688 * GB // 10),
    ("0", 45 * GB), ("25", 45 * GB), ("07", 45 * GB), ("-3", 45 * GB), ("soon", 45 * GB), ("''", 45 * GB)])
def test_the_planned_hours_of_the_next_service_say_what_it_needs(box, hours, need):
    assert _status(box.run("--status", hook=FREE % 0 + HOURS % hours))["need"] == str(need)


@pytest.mark.parametrize("pictures,need", [("1", 928 * GB // 10), ("2", 1656 * GB // 10), ("0", 45 * GB), ("", 45 * GB)])
def test_only_what_the_switcher_records_here_counts(box, pictures, need):
    hook = FREE % 0 + HOURS % 7 + "; srk_pictures() { echo %s; }" % pictures
    assert _status(box.run("--status", hook=hook))["need"] == str(need)
    assert _status(box.run("--status", hook=FREE % 0 + HOURS % 7 + "; srk_pictures() { return 1; }"))["need"] == str(45 * GB)


@pytest.mark.parametrize("answer,want", [
    ('{"recordWithProgram": []}', "1\n"), ('{"recordWithProgram": ["cam5", "cam3"]}', "3\n"),
    ('{"recordWithProgram": "cam5"}', "\n"), ("{}", ""), ("", "")])
def test_the_recorded_pictures_are_read_from_the_settings(answer, want):
    r = subprocess.run(["bash", "-c", '. "$1"; curl() { printf "%s" "$ANSWER"; }; srk_pictures', "t", str(SCRIPT)],
                       env={**os.environ, "ANSWER": answer}, capture_output=True, text=True, timeout=60)
    assert r.stdout == want


def test_the_plan_of_events_is_asked_once_in_a_run(box):
    ask = '; srk_next_hours() { echo x >> "$T_ROOT/asked"; return 1; }'
    assert box.run("--execute", hook=FREE % 0 + ask).returncode == 0
    assert box.left() == KEPT and (box.root / "asked").read_text() == "x\n"


@pytest.mark.parametrize("answer,want", [
    ('{"next": {"start": 1798732800, "end": 1798758000}}', "7\n"), ('{"next": {"start": 0, "end": 5400}}', "2\n"),
    ('{"next": null}', ""), ("<html>", ""), ("", "")])
def test_the_hours_are_read_out_of_the_plan_and_rounded_up(answer, want):
    r = subprocess.run(["bash", "-c", '. "$1"; curl() { printf "%s" "$ANSWER"; }; srk_next_hours', "t", str(SCRIPT)],
                       env={**os.environ, "ANSWER": answer}, capture_output=True, text=True, timeout=60)
    assert r.stdout == want and (r.returncode == 0) == bool(want)


def test_a_free_space_that_cannot_be_read_deletes_nothing(box):
    for hook in ("srk_free_bytes() { return 1; }", "srk_free_bytes() { echo lots; }"):
        assert box.run("--execute", hook=hook).returncode == 1 and box.left() == NAMES
        assert "CHECK plan: FAIL" in box.run(hook=hook).stdout


def test_the_report_shows_every_counted_day_and_is_ok(tmp_path):
    box = Box(tmp_path, names=NAMES[1:])
    put(box.rec, "2026-11-25 20-00-00.mkv", size=7 * GB)                # the same day
    put(box.rec, "2026-11-28 10-00-00.mkv", size=30 * GB)               # a Saturday doesn't count
    r = box.run("--report", hook=FREE % (30 * GB))
    assert r.returncode == 0, (r.stdout, r.stderr)
    lines = r.stdout.splitlines()
    assert re.findall(r"^  service day (.*)$", r.stdout, re.M) == [
        "2026-11-29  11.0 GB", "2026-11-25  18.0 GB", "2026-11-22  11.0 GB", "2026-11-18  11.0 GB"]
    assert "keep at least 2" in lines[0] and str(box.rec) in lines[0]
    assert re.findall(r"^  pending delete: (.*)$", r.stdout, re.M) == ["2026-11-18 17-58-00.mkv  11.0 GB", "2026-11-22 09-58-00.mkv  11.0 GB"]
    assert "  2 recording(s) wait for a delete, overdue: no" in lines
    assert ("  free: 30.0 GB, needed for the next service: 45.0 GB (as the largest service day, the plan of events or "
            "vswitcher does not answer), free after the deletes: 52.0 GB") in lines
    assert lines[-1] == "STATUS OK"


def test_the_report_names_every_problem(box):
    r = box.run("--report", hook=FREE % (12 * GB - 1), now=at(12, 1, day=1, month=12))
    assert r.returncode == 1 and r.stdout.count("STATUS") == 1, r.stdout
    last = r.stdout.splitlines()[-1]
    assert last.startswith("STATUS PROBLEM: ") and "overdue" in last and "free space" in last, last
    (box.rec / NAMES[0]).unlink()
    assert box.run("--report", hook=FREE % (45 * GB)).returncode == 0
    for hook, words in ((FREE % (23 * GB - 1), ["free space"]), ("find() { return 1; }; " + FREE % (99 * GB), ["plan"])):
        r = box.run("--report", hook=hook)
        last = r.stdout.splitlines()[-1]
        assert r.returncode == 1 and last.startswith("STATUS PROBLEM: "), r.stdout
        assert [w for w in ("overdue", "free space", "plan") if w in last] == words, last


@pytest.mark.parametrize("mode", ["--status", "--report"])
def test_status_and_report_only_read_and_are_safe_next_to_a_running_service(box, mode):
    """In a service window, with a recording that runs, right after a boot: no lease, no lock, no OBS."""
    p = put(box.rec, "2026-12-02 17-58-00.mkv", size=2 * GIB, mtime=at(18, 30, 0, 2, 12))
    bad = " ".join("%s() { echo %s >> \"$T_ROOT/used\"; return 1; };" % (f, f) for f in (
        "srk_guard", "srk_obs_ws", "srk_obs_dir", "srk_obs_count", "srk_open_check", "srk_delete", "srk_lock", "flock",
        "srk_uptime_s", "srk_gates", "pgrep"))
    with Holder("write", p):
        r = box.run(mode, hook=bad + FREE % (9 * GB), now=at(18, 31, 0, 2, 12))
    assert not (box.root / "used").exists()
    assert "largest_day=%d" % BIG in r.stdout if mode == "--status" else "STATUS PROBLEM: " in r.stdout, r.stdout
    assert box.rec.exists() and all((box.rec / n).exists() for n in NAMES)


def test_what_a_day_recorded_after_midnight_belongs_to_its_size(tmp_path):
    box = Box(tmp_path, names=[])
    put(box.rec, "2026-11-25 20-00-00.mkv", size=BIG, mtime=_epoch("2026-11-25 23-30-00"))
    put(box.rec, "2026-11-25 23-30-00.mkv", size=3 * GB, mtime=_epoch("2026-11-26 00-10-00"))
    put(box.rec, "2026-11-26 00-10-00.mkv", size=5 * GB, mtime=_epoch("2026-11-26 01-00-00"))
    assert _status(box.run("--status"))["largest_day"] == str(BIG + 8 * GB)
    assert "2026-11-25  19.0 GB" in box.run("--report").stdout


# --- no way in from the environment --------------------------------------------------------------------------

def test_the_script_reads_no_environment():
    text = SCRIPT.read_text()
    assert text.splitlines()[0] == "#!/bin/bash -p"
    assert SCRIPT.stat().st_mode & stat.S_IXUSR
    code = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))
    assigned = set(re.findall(r"^(?:export )?([A-Z][A-Z0-9_]*)=", code, re.M)) | {"PATH"}
    assigned |= set(re.findall(r"\b((?:SRK|R)_[A-Z_]+)=", code))
    read = set(re.findall(r"\$\{?#?([A-Z][A-Z0-9_]*)", code))
    assert read - assigned <= {"BASH_SOURCE", "BASH_REMATCH"}, read - assigned
    assert not re.findall(r"\$\{[A-Z][A-Z0-9_]*:?[-=+?]", code)   # no "from the environment, else a default"
    guard = re.search(r"^srk_guard\(\) \{.*?^\}", text, re.M | re.S).group(0)
    assert "env -i " in guard and "/usr/bin/python3 -I -B" in guard     # no proxy variable reaches the OBS client


# A COPY of the script that can't reach anything real: its own config path, its own guard, and its
# own home. The REAL script and an installed one are never started with --execute (last test).
COPIES = {
    "SRK_CONF=/etc/camera-box/strih-recordings-keep.conf": 'SRK_CONF="@ROOT@/keep.conf"',
    'SRK_GUARD="$(dirname "${BASH_SOURCE[0]}")/strih_recordings_guard.py"': 'SRK_GUARD="@ROOT@/no-guard.py"',
    'srk_home() { getent passwd "$(srk_uid)" | cut -d: -f6; }': 'srk_home() { echo "@ROOT@/home"; }',
    "srk_now() { date +%s; }": "srk_now() { date -d @@NOW@ +%s; }",
    # the copy must not read the test machine's own uptime: a CI runner booted < 60 min ago is HELD there,
    # before the OBS check these tests run up to (CI run 47764816645, uptime 3529 s)
    "srk_uptime_s() { srk_boottime; }": "srk_uptime_s() { echo 7200; }",
    # a full disk, so there is something to delete; no plan of events and no vswitcher
    "srk_free_bytes() {\n": "srk_free_bytes() { echo 0; }\nsrk_free_bytes_real() {\n",
    "SRK_PLAN_URL=https://dcontroller.newlevel.media/api/events": "SRK_PLAN_URL=http://127.0.0.1:1/",
    "SRK_VS_SETTINGS_URL=http://127.0.0.1:8780/api/v1/settings": "SRK_VS_SETTINGS_URL=http://127.0.0.1:1/",
}


def _copy(box, change=lambda text: text):
    text = SCRIPT.read_text()
    for old, new in COPIES.items():
        assert text.count(old) == 1, old
        text = text.replace(old, new.replace("@ROOT@", str(box.root)).replace("@NOW@", str(NOW)))
    assert "/etc/camera-box" not in "".join(x for x in text.splitlines() if not x.startswith("#"))
    f = box.root / "copy.sh"
    f.write_text(change(text))
    f.chmod(0o755)
    return f


def _run_copy(box, change=lambda text: text):
    """--execute with a fake of every tool the script calls FIRST on the caller's PATH, and with exported
    functions. Each fake says that it ran. The PATH in the script must lead to the real tools instead."""
    mark, fakes = box.root / "ran", box.root / "fakes"
    fakes.mkdir()
    (box.root / "env.sh").write_text("echo BASH_ENV >> %s\n" % mark)
    for tool in ("date", "find", "stat", "flock", "realpath", "id", "awk", "cat", "timeout", "pgrep"):
        f = fakes / tool
        f.write_text('#!/bin/sh\necho %s >> %s\nPATH=/usr/sbin:/usr/bin:/sbin:/bin exec %s "$@"\n' % (tool, mark, tool))
        f.chmod(0o755)
    r = subprocess.run([str(_copy(box, change)), "--execute"], capture_output=True, text=True, timeout=60, env={
        "PATH": "%s:/usr/bin:/bin" % fakes, "HOME": str(box.root), "BASH_ENV": str(box.root / "env.sh"),
        "BASH_FUNC_srk_main%%": "() { echo srk_main >> " + str(mark) + "; }",
        "BASH_FUNC_date%%": "() { echo function-date >> " + str(mark) + "; command date \"$@\"; }",
        "SRK_CONF": "/nowhere", "SRK_QUIET_S": "0", "SRK_ANY_TIME": "1"})
    return r, set(mark.read_text().split()) if mark.exists() else set()


def test_a_run_uses_the_fixed_path_and_ignores_injected_functions(box):
    """It gets as far as the OBS check, which can't pass on a machine without OBS or without the guard."""
    r, ran = _run_copy(box)
    assert ran == set(), ran
    assert r.returncode in (1, 3) and "DELETE" in r.stdout and "OBS" in r.stderr, (r.stdout, r.stderr)
    assert box.left() == NAMES


def test_without_the_fixed_path_the_fakes_would_run(box):
    """The test above must be able to fail: the same run without the PATH line, and below without -p."""
    r, ran = _run_copy(box, lambda t: t.replace("export LC_ALL=C PATH=/usr/sbin:/usr/bin:/sbin:/bin\n", "export LC_ALL=C\n", 1))
    assert {"date", "find", "stat", "flock", "realpath", "id", "awk", "cat", "pgrep"} <= ran, ran
    assert box.left() == NAMES


def test_without_bash_p_the_injected_code_would_run(box):
    r, ran = _run_copy(box, lambda t: t.replace("#!/bin/bash -p\n", "#!/bin/bash\n", 1))
    assert {"BASH_ENV", "function-date"} <= ran, ran
    assert box.left() == NAMES


def test_the_real_probes_read_this_machine():
    r = subprocess.run(["bash", "-c", 'set -euo pipefail; . "$1"; srk_now; srk_uptime_s; srk_boottime; srk_uid; srk_home; '
                                      'srk_fs_type /; srk_free_bytes /; srk_obs_count', "t", str(SCRIPT)],
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    now, up, boot, uid, home, fs, free, obs = r.stdout.splitlines()
    assert 0 <= int(time.clock_gettime(time.CLOCK_BOOTTIME)) - int(boot) < 60
    assert abs(int(now) - time.time()) < 60
    assert 0 < int(up) <= float(pathlib.Path("/proc/uptime").read_text().split()[0]) + 1
    assert int(uid) == os.getuid()
    assert home == __import__("pwd").getpwuid(os.getuid()).pw_dir
    assert fs and int(free) > 0 and obs.isdigit()


def test_only_processes_named_exactly_obs_are_counted(tmp_path):
    """Real processes with real names, as children of this test only."""
    procs = []
    count = 'set -euo pipefail; . "$1"; pgrep() { command pgrep -P "$KIDS_OF" "$@"; }; srk_obs_count'
    try:
        for name, want in (("obs-browser-pa", "0"), ("myobs", "0"), ("obs", "1"), ("obs", "2")):
            exe = tmp_path / name
            if not exe.exists():
                # A copy of bash, never of `sleep`: on a runner whose coreutils is ONE multi-call binary the
                # applet follows the executable's file name, so a copied `sleep` named `obs` exits at once
                # ("coreutils: unknown program", CI 14.12.2026). `; :` keeps bash from exec'ing the sleep.
                exe.write_bytes(pathlib.Path("/bin/bash").resolve().read_bytes())
                exe.chmod(0o755)
            # its own session, so the finally below kills the forked `sleep` too, never leaving it orphaned
            procs.append(subprocess.Popen([name, "-c", "sleep 60; :"], executable=str(exe), start_new_session=True))
            # the kernel names the process (comm) inside execve, after a vfork parent may already run on
            comm, deadline = "", time.time() + 5
            while time.time() < deadline:
                comm = pathlib.Path("/proc/%d/comm" % procs[-1].pid).read_text().strip()
                if comm == name[:15]:
                    break
                time.sleep(0.01)
            assert comm == name[:15] and procs[-1].poll() is None, (name, comm, procs[-1].poll())
            r = subprocess.run(["bash", "-c", count, "t", str(SCRIPT)], capture_output=True, text=True, timeout=60,
                               env=dict(os.environ, KIDS_OF=str(os.getpid())))
            assert (r.returncode, r.stdout) == (0, want + "\n"), (name, r.stderr)
    finally:
        for p in procs:
            os.killpg(p.pid, signal.SIGKILL)
            p.wait()


def test_a_guard_that_ignores_the_time_limit_is_killed(box):
    (box.root / "stuck.py").write_text("import signal, time\nsignal.signal(signal.SIGTERM, signal.SIG_IGN)\ntime.sleep(60)\n")
    start = time.time()
    r = subprocess.run(["bash", "-c", 'set -euo pipefail; . "$1"; SRK_GUARD="$2"; SRK_GUARD_TIMEOUT_S=1; SRK_GUARD_KILL_S=1; '
                                      'rc=0; srk_guard || rc=$?; echo "$rc"', "t", str(SCRIPT), str(box.root / "stuck.py")],
                       capture_output=True, text=True, timeout=50)
    assert r.stdout == "137\n" and time.time() - start < 30, (r.stdout, r.stderr)


@pytest.mark.parametrize("out,want", [("10 4096", "40960"), ("010 4096", "40960"), ("0000000008 04096", "32768"),
                                      ("09 1", "9"), ("0 4096", "0"), ("", None), ("10", None), ("-1 4096", None), ("0x10 4096", None)])
def test_a_zero_padded_free_space_is_decimal_and_an_odd_one_is_refused(out, want):
    r = subprocess.run(["bash", "-c", 'set -euo pipefail; . "$1"; a="$2"; stat() { printf "%s\\n" "$a"; }; srk_free_bytes /',
                        "t", str(SCRIPT), out], capture_output=True, text=True, timeout=60)
    assert (r.returncode == 0, r.stdout) == (want is not None, "%s\n" % want if want is not None else ""), r.stderr


def test_the_guard_gets_no_environment(box):
    (box.root / "env_guard.py").write_text("import os; print(sorted(os.environ))\n")
    r = subprocess.run(["bash", "-c", 'set -euo pipefail; . "$1"; SRK_GUARD="$2"; srk_guard', "t", str(SCRIPT),
                        str(box.root / "env_guard.py")], capture_output=True, text=True, timeout=60,
                       env=dict(os.environ, http_proxy="http://127.0.0.1:1", no_proxy="x", PYTHONPATH="/x", OBS_OP_TIMEOUT_S="0"))
    assert r.returncode == 0, r.stderr
    assert set(eval(r.stdout)) <= {"LC_ALL", "PATH", "LC_CTYPE"}, r.stdout


def test_help_names_the_modes(box):
    r = box.run("--help")
    assert r.returncode == 0
    for word in ("--execute", "--status", "--report", "--any-time", "dry run", "service day"):
        assert word in r.stdout


# --- no test starts the real script with --execute -------------------------------------------------------------

REAL = re.compile(r"\bSCRIPTS?\b|\bFILES\b|\bLIBDIR\b|strih-recordings-keep\.sh")
SHELL = re.compile(r"'(/usr)?(/bin/)?(ba|da)?sh'")
TEXT = re.compile(r"""(strih-recordings-keep\.sh|\$[1-9@]|\$\{?[A-Z_]+\}?)["']*[ ]+--execute""")


def _starts_of_the_real_script(source):
    """Every argument list whose PROGRAM (or whose file for a shell) is the repo's or an installed script,
    with --execute or with arguments that can't be read here, and every shell text that starts it. The
    harnesses only SOURCE it: that starts nothing, the source guard returns first."""
    found = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, (ast.List, ast.Tuple)) and node.elts:
            items = [ast.unparse(x) for x in node.elts]
            while len(items) > 1 and (SHELL.fullmatch(items[0]) or items[0] in ("'env'", "'sudo'", "'timeout'", "'-n'")):
                items = items[1:]
            snippet = items[0][0] in "'\"" and "(" in items[0]      # a piece of code in a list, not a program
            if not snippet and REAL.search(items[0]) and any("--execute" in x or x.startswith("*") for x in items[1:]):
                found.append(ast.unparse(node))
        elif isinstance(node, ast.Constant) and isinstance(node.value, str) and TEXT.search(node.value):
            found.append(node.value)
    return found


def test_no_test_starts_the_real_or_an_installed_script_with_execute():
    files = sorted(HERE.glob("test_strih_recordings_keep_*_1565.py"))
    assert len(files) == 5
    unit = "/%s/strih-recordings-keep.sh " + "--execute"      # what the unit's ExecStart must say; nothing runs it
    for f in files:
        assert [x for x in _starts_of_the_real_script(f.read_text()) if x != unit] == [], f.name


BAD_TEXT = "--execute"


@pytest.mark.parametrize("bad", [
    'run([str(SCRIPT), "--execute"])', 'run((SCRIPT, "--execute", "--any-time"))', 'run(["bash", str(SCRIPT), "--execute"])',
    'run(["/bin/sh", str(S.SCRIPTS / "x.sh"), "--execute"])', 'run([str(box.root / S.FILES[0]), "--execute"])',
    'run([str(SCRIPT), *args])', 'run(["sudo", "-n", str(SCRIPT), "--execute"])', 'run(["sh", LIBDIR + "/x.sh", "--execute"])',
    'run("scripts/strih-recordings-keep.sh %s", shell=True)' % BAD_TEXT,
    """run(["bash", "-c", '"$1" %s', "t", str(SCRIPT)])""" % BAD_TEXT,
    """run(["bash", "-c", 'true\\n"$SCRIPT_UNDER_TEST" %s', "t"])""" % BAD_TEXT])
def test_the_guard_test_finds_each_way_to_start_it(bad):
    assert _starts_of_the_real_script(bad), bad


@pytest.mark.parametrize("good", [
    'run(["bash", "-c", HARNESS, "harness", "--execute"])', 'run([str(_copy(box)), "--execute"])', 'box.run("--execute")',
    'run([str(SCRIPT), "--help"])', """["run([SCRIPT, 1])", "--execute"]"""])
def test_the_guard_test_allows_the_harness_and_the_copy(good):
    assert _starts_of_the_real_script(good) == []
