"""issue 1565 part 2: the whole run of scripts/strih-recordings-keep.sh on real directories.

The REAL script is sourced by a small harness that replaces only its probe functions (the clock, the
uptime, the uid and home, the OBS process count, the OBS websocket read); the listing, the plan, the lock,
the open-file check and the delete are the real ones, on sparse 1 GiB files. That is the only way in:
the script reads no environment variable (last tests).
"""
import datetime
import os
import pathlib
import re
import signal
import stat
import subprocess
import sys
import time

import pytest

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from test_strih_recordings_keep_guard_1565 import Holder  # noqa: E402

REPO = HERE.parents[1]
SCRIPT = REPO / "scripts" / "strih-recordings-keep.sh"
GIB = 1 << 30
NOW = int(datetime.datetime(2026, 11, 30, 5, 30).timestamp())
NAMES = ["2026-11-15 09-58-00.mkv", "2026-11-18 17-58-00.mkv", "2026-11-22 09-58-00.mkv",
         "2026-11-25 17-58-30.mkv", "2026-11-29 09-58-29.mkv"]
OLD, KEPT = NAMES[:3], NAMES[3:]

HARNESS = r'''
set -euo pipefail
. "$SCRIPT_UNDER_TEST"
SRK_CONF="$T_ROOT/keep.conf"
srk_now() { printf '%s\n' "$T_NOW"; }
srk_uptime_s() { printf '7200\n'; }
srk_home() { printf '%s\n' "$T_ROOT/home"; }
srk_obs_count() { printf '1\n'; }
srk_obs_ws() { echo ws >> "$T_ROOT/ws.log"; printf 'idle\n'; }
eval "$T_HOOK"
srk_main "$@"
'''


def _epoch(stem):
    return int(datetime.datetime.strptime(stem, "%Y-%m-%d %H-%M-%S").timestamp())


def put(d, name, size=GIB, mtime=None):
    p = d / name
    with open(p, "wb") as f:
        f.truncate(size)
    m = mtime if mtime is not None else (_epoch(name[:19]) + 3600)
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
        return dict(os.environ, SCRIPT_UNDER_TEST=str(SCRIPT), T_ROOT=str(self.root), T_NOW=str(now), T_HOOK=hook)

    def run(self, *args, hook="", now=NOW):
        return subprocess.run(["bash", "-c", HARNESS, "harness", *args], env=self.env(hook, now),
                              capture_output=True, text=True, timeout=120)

    def left(self):
        """The recordings still there; everything else must always be untouched."""
        got = set(os.listdir(self.rec))
        assert sorted(got - set(NAMES)) == self.other
        assert (self.root / "2026-10-02 10-00-00.mkv").stat().st_size == GIB
        return [n for n in NAMES if n in got]

    def ws_reads(self):
        p = self.root / "ws.log"
        return len(p.read_text().split()) if p.exists() else 0


@pytest.fixture
def box(tmp_path):
    return Box(tmp_path)


# --- dry run and execute -----------------------------------------------------------------------------------

def test_the_default_is_a_dry_run_that_deletes_nothing(box):
    r = box.run()
    assert r.returncode == 0, r.stderr
    assert box.left() == NAMES
    for n in OLD:
        assert re.search(r"^ *DELETE .*%s$" % re.escape(n), r.stdout, re.M), r.stdout
    for n in KEPT:
        assert re.search(r"^ *KEEP .*%s$" % re.escape(n), r.stdout, re.M), r.stdout
    assert "DRY RUN" in r.stdout and "nothing deleted" in r.stdout
    assert "a real run would start now" in r.stdout


def test_a_dry_run_names_what_would_stop_a_real_run(box):
    r = box.run(hook="srk_obs_ws() { echo recording; }")
    assert r.returncode == 0, r.stderr
    assert "a real run would stop: OBS is recording" in r.stdout
    assert box.left() == NAMES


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
    r = box.run("--execute", hook="srk_obs_count() { return 1; }")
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


@pytest.mark.parametrize("args", [("--delete",), ("--execute", "--execute"), ("--execute", "--status"), ("--keep", "2"), ("",)])
def test_an_unknown_or_combined_argument_is_usage(box, args):
    r = box.run(*args)
    assert r.returncode == 2, (r.stdout, r.stderr)
    assert box.left() == NAMES


# --- each stop condition ------------------------------------------------------------------------------------

STOPS = {
    "recording": ("srk_obs_ws() { echo recording; }", 3, "OBS is recording"),
    "streaming": ("srk_obs_ws() { echo streaming; }", 3, "OBS is streaming"),
    "ws-unreadable": ("srk_obs_ws() { return 1; }", 1, "cannot be read"),
    "ws-empty": ("srk_obs_ws() { :; }", 1, "cannot be read"),
    "ws-odd": ("srk_obs_ws() { echo 'idle?'; }", 1, "cannot be read"),
    "ws-idle-but-failed": ("srk_obs_ws() { echo idle; return 1; }", 1, "cannot be read"),
    "obs-off": ("srk_obs_count() { echo 0; }", 3, "OBS is not running"),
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


@pytest.mark.parametrize("name", sorted(STOPS))
def test_each_stop_condition_alone_deletes_nothing(box, name):
    hook, rc, why = STOPS[name]
    r = box.run("--execute", hook=hook)
    assert box.left() == NAMES
    assert r.returncode == rc, (r.stdout, r.stderr)
    assert why in r.stderr, r.stderr


def test_exactly_one_hour_of_uptime_is_enough(box):
    assert box.run("--execute", hook="srk_uptime_s() { echo 3600; }").returncode == 0
    assert box.left() == KEPT


@pytest.mark.parametrize("name", [".hidden", "strih700105.mkv", "2026-11-01 03-00-00.mkv", KEPT[-1]])
def test_any_file_changed_within_the_hour_stops_the_run(box, name):
    p = box.rec / name
    now = NOW if name != KEPT[-1] else _epoch(KEPT[-1][:19]) + 7200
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
        r = box.run("--execute")
        assert r.returncode == 1 and "ERROR" in r.stderr, (value, r.stdout, r.stderr)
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


def test_an_unreadable_directory_is_refused(box):
    box.rec.chmod(0o300)
    try:
        r = box.run("--execute")
    finally:
        box.rec.chmod(0o755)
    assert r.returncode == 1, (r.stdout, r.stderr)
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
    'mv "$f" "$T_ROOT/moved"; truncate -s 1G "$f"; touch -r "$T_ROOT/moved" "$f"',    # replaced, same size + mtime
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
srk_delete() { real_delete "$@" || return $?; mv %s "$T_ROOT/moved"; truncate -s 1G %s; touch -r "$T_ROOT/moved" %s; }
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
    assert box.left() == NAMES and (box.root / "moved").stat().st_size == GIB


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
    assert all((box.rec / n).stat().st_size == GIB for n in NAMES[1:])
    (box.root / "ws.log").unlink()
    assert box.run("--execute").returncode == 0
    assert box.left() == KEPT


# --- --status, what verify-strih reads -------------------------------------------------------------------------

def _status(r):
    assert r.returncode == 0, r.stderr
    return dict(line.split("=", 1) for line in r.stdout.splitlines())


def test_status_reports_the_directory_the_largest_recording_and_the_free_space(box):
    put(box.rec, OLD[0], size=7 * GIB)
    put(box.rec, "bigger-but-foreign.mkv", size=9 * GIB, mtime=NOW - 90000)
    box.other = sorted(box.other + ["bigger-but-foreign.mkv"])
    s = _status(box.run("--status"))
    assert s["dir"] == str(box.rec)
    assert s["recordings"] == "5" and s["largest"] == str(7 * GIB)
    assert s["plan"] == "ok" and s["delete"] == "3" and s["keep"] == "2"
    st = os.statvfs(box.rec)
    assert abs(int(s["free"]) - st.f_bavail * st.f_frsize) < 2 << 30
    assert box.left() == NAMES and box.ws_reads() == 0


def test_status_with_no_recording_and_with_a_plan_that_refuses(box):
    for n in NAMES:
        (box.rec / n).unlink()
    s = _status(box.run("--status"))
    assert (s["recordings"], s["largest"], s["plan"]) == ("0", "0", "ok")
    put(box.rec, KEPT[0])
    put(box.rec, KEPT[0][:-3] + "mp4")
    s = _status(box.run("--status"))
    assert s["plan"] == "refused" and s["recordings"] == "2" and s["largest"] == str(GIB)


@pytest.mark.parametrize("hook", ["srk_free_bytes() { return 1; }", "srk_free_bytes() { echo lots; }",
                                  "srk_home() { return 1; }", "find() { return 1; }"])
def test_status_fails_when_anything_is_unreadable(box, hook):
    r = box.run("--status", hook=hook)
    assert r.returncode == 1, r.stdout


# --- no way in from the environment --------------------------------------------------------------------------

def test_the_script_reads_no_environment_and_ignores_injected_functions(tmp_path):
    text = SCRIPT.read_text()
    assert text.splitlines()[0] == "#!/bin/bash -p"
    assert SCRIPT.stat().st_mode & stat.S_IXUSR
    code = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))
    assigned = set(re.findall(r"^(?:export )?([A-Z][A-Z0-9_]*)=", code, re.M)) | {"PATH"}
    assigned |= set(re.findall(r"\b((?:SRK|R)_[A-Z_]+)=", code))
    read = set(re.findall(r"\$\{?#?([A-Z][A-Z0-9_]*)", code))
    assert read - assigned <= {"BASH_SOURCE", "BASH_REMATCH"}, read - assigned
    assert not re.findall(r"\$\{[A-Z][A-Z0-9_]*:?[-=+?]", code)   # no "from the environment, else a default"
    assert "-I" in re.search(r"^srk_guard\(\).*", text, re.M).group(0)
    mark = tmp_path / "ran"
    (tmp_path / "env.sh").write_text("touch %s\n" % mark)
    for tool in ("date", "find", "python3", "stat", "flock"):
        f = tmp_path / tool
        f.write_text("#!/bin/sh\ntouch %s\n" % mark)
        f.chmod(0o755)
    r = subprocess.run([str(SCRIPT), "--execute"], capture_output=True, text=True, timeout=60, env={
        "PATH": "%s:/usr/bin:/bin" % tmp_path, "HOME": str(tmp_path), "BASH_ENV": str(tmp_path / "env.sh"),
        "BASH_FUNC_srk_main%%": "() { touch %s; }" % mark, "BASH_FUNC_date%%": "() { touch %s; }" % mark,
        "SRK_CONF": str(tmp_path / "keep.conf"), "SRK_QUIET_S": "0"})
    assert not mark.exists()
    assert r.returncode == 1 and "/etc/camera-box/strih-recordings-keep.conf" in r.stderr, (r.returncode, r.stderr)


def test_the_real_probes_read_this_machine():
    r = subprocess.run(["bash", "-c", 'set -euo pipefail; . "$1"; srk_now; srk_uptime_s; srk_uid; srk_home; '
                                      'srk_fs_type /; srk_free_bytes /; srk_obs_count', "t", str(SCRIPT)],
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    now, up, uid, home, fs, free, obs = r.stdout.splitlines()
    assert abs(int(now) - time.time()) < 60
    assert 0 < int(up) <= float(pathlib.Path("/proc/uptime").read_text().split()[0]) + 1
    assert int(uid) == os.getuid()
    assert home == __import__("pwd").getpwuid(os.getuid()).pw_dir
    assert fs and int(free) > 0 and obs.isdigit()


def test_help_names_the_three_modes(box):
    r = box.run("--help")
    assert r.returncode == 0
    for word in ("--execute", "--status", "dry run"):
        assert word in r.stdout
