"""issue 1565 part 2: the facts, the units and the install of the keep-last-two rule.

The real libs run under the callers' `set -euo pipefail`; the install root, the timer stamp directory
and the files' owner are the lib's seams, `systemctl` is a fake on PATH that keeps the enabled / active
state and logs every call (for a timer start also the age of its Persistent stamp at that moment).
"""
import os
import pathlib
import re
import shutil
import subprocess
import time

import pytest

REPO = pathlib.Path(__file__).resolve().parents[2]
SCRIPTS = REPO / "scripts"
BOXES = SCRIPTS / "strih-boxes"
LIB = SCRIPTS / "lib" / "strih-recordings-keep.sh"
SERVICE_IN = REPO / "systemd" / "strih-recordings-keep.service.in"
TIMER = REPO / "systemd" / "strih-recordings-keep.timer"
STRIH, STREAM = ("strih-snv", "strih-pp"), ("stream-snv", "stream-pp")
SVC, TMR = "strih-recordings-keep.service", "strih-recordings-keep.timer"
LIBDIR = "usr/local/lib/camera-box/recordings-keep"
FILES = [LIBDIR + "/strih-recordings-keep.sh", LIBDIR + "/strih_recordings_guard.py", LIBDIR + "/obs_phase2.py",
         "etc/camera-box/strih-recordings-keep.conf", "etc/systemd/system/" + SVC, "etc/systemd/system/" + TMR]

FAKE_SYSTEMCTL = r'''#!/usr/bin/env python3
import os, sys, time
S = os.environ["FAKE_S"]
a = [x for x in sys.argv[1:] if x not in ("-q", "--quiet")]
def flag(kind, unit): return os.path.join(S, kind + "-" + unit)
def has(kind, unit): return os.path.exists(flag(kind, unit))
line = " ".join(sys.argv[1:])
if a[0] == "start":
    stamp = os.environ["STRIH_REC_KEEP_STAMP_DIR"] + "/stamp-" + a[1]
    line += " stamp-age=%s" % (int(time.time() - os.stat(stamp).st_mtime) if os.path.exists(stamp) else "none")
if a[0] in ("start", "enable"):
    line += " files=%d" % sum(os.path.exists(os.path.join(os.environ["STRIH_REC_KEEP_ROOT"], f))
                              for f in os.environ["FAKE_FILES"].split(":"))
with open(S + "/log", "a") as f: f.write(line + "\n")
if os.environ.get("FAKE_FAIL") == a[0]: sys.exit(1)
if a[0] == "is-enabled":
    print("enabled" if has("enabled", a[1]) else "disabled"); sys.exit(0 if has("enabled", a[1]) else 1)
if a[0] == "is-active":
    print("active" if has("active", a[1]) else "inactive"); sys.exit(0 if has("active", a[1]) else 3)
for u in a[1:]:
    if a[0] == "enable": open(flag("enabled", u), "w").close()
    if a[0] == "start": open(flag("active", u), "w").close()
    if a[0] == "disable" and has("enabled", u): os.unlink(flag("enabled", u))
    if a[0] == "stop" and has("active", u): os.unlink(flag("active", u))
'''


class Rig:
    def __init__(self, tmp, box="strih-pp", timer="disabled"):
        self.tmp, self.box = tmp, box
        self.root, self.s, self.stamps = tmp / "root", tmp / "s", tmp / "stamps"
        self.boxes, bindir = tmp / "boxes", tmp / "bin"
        for d in (self.root, self.s, bindir):
            d.mkdir()
        shutil.copytree(BOXES, self.boxes)
        f = bindir / "systemctl"
        f.write_text(FAKE_SYSTEMCTL)
        f.chmod(0o755)
        self.env = dict(os.environ, PATH="%s:%s" % (bindir, os.environ["PATH"]), FAKE_S=str(self.s),
                        FAKE_FILES=":".join(FILES), STRIH_BOXES_DIR=str(self.boxes),
                        STRIH_REC_KEEP_ROOT=str(self.root), STRIH_REC_KEEP_STAMP_DIR=str(self.stamps),
                        STRIH_REC_KEEP_OWNER="%s:%s" % (_name("-un"), _name("-gn")))
        if timer != "disabled":
            self.fact("STRIH_RECORDINGS_KEEP_TIMER", timer)

    def fact(self, key, value, box=None):
        p = self.boxes / ("%s.env" % (box or self.box))
        text, n = re.subn(r"^%s=.*$" % key, lambda _m: "%s=%s" % (key, value), p.read_text(), flags=re.M)
        assert n == 1
        p.write_text(text)

    def bash(self, body, *args, **env):
        return subprocess.run(
            ["bash", "-c", 'set -euo pipefail\nfail() { echo "FAIL: $1" >&2; exit 1; }\n. "$1"\n. "$2"\nshift 2\n' + body,
             "t", str(SCRIPTS / "lib" / "strih-box-facts.sh"), str(SCRIPTS / "lib" / "strih-provision.sh"),
             *[str(a) for a in args]], env=dict(self.env, **env), capture_output=True, text=True, timeout=120)

    def install(self, user="operator", repo=REPO, **env):
        (self.s / "log").unlink(missing_ok=True)
        return self.bash('strih_box_load "$1" >/dev/null; strih_recordings_keep_install "$2" "$3" || exit 7',
                         self.box, repo, user, **env)

    def log(self):
        p = self.s / "log"
        return p.read_text().splitlines() if p.exists() else []

    def changes(self):
        return [x for x in self.log() if not x.startswith("is-")]

    def state(self):
        return tuple((self.s / ("%s-%s" % (k, TMR))).exists() for k in ("enabled", "active"))


def _name(flag):
    return subprocess.run(["id", flag], capture_output=True, text=True, check=True).stdout.strip()


@pytest.fixture
def rig(tmp_path):
    return Rig(tmp_path)


# --- the facts -----------------------------------------------------------------------------------------------

def test_both_strih_boxes_keep_two_with_the_timer_disabled_and_no_stream_box_has_the_rule(rig):
    for box in STRIH + STREAM:
        r = rig.bash('strih_box_load "$1" >/dev/null; strih_recordings_keep_count; echo; strih_recordings_keep_timer', box)
        assert r.returncode == 0, (box, r.stderr)
        assert r.stdout.split() == (["2", "disabled"] if box in STRIH else ["none", "none"]), box


@pytest.mark.parametrize("box,key,value,ok", [
    ("strih-pp", "STRIH_RECORDINGS_KEEP", "3", True),
    ("strih-pp", "STRIH_RECORDINGS_KEEP", "99", True),
    ("strih-pp", "STRIH_RECORDINGS_KEEP_TIMER", "enabled", True),
    *[("strih-pp", "STRIH_RECORDINGS_KEEP", v, False)
      for v in ("", "none", "0", "1", "02", "100", "-2", "2.5", "two", "٢")],
    *[("strih-pp", "STRIH_RECORDINGS_KEEP_TIMER", v, False) for v in ("", "none", "on", "Enabled", "yes")],
    ("stream-pp", "STRIH_RECORDINGS_KEEP", "2", False),
    ("stream-pp", "STRIH_RECORDINGS_KEEP_TIMER", "disabled", False),
    ("stream-pp", "STRIH_RECORDINGS_KEEP_TIMER", "enabled", False),
])
def test_the_loader_takes_only_valid_facts_for_the_role(rig, box, key, value, ok):
    rig.fact(key, value, box)
    r = rig.bash('strih_box_load "$1"', box)
    assert (r.returncode == 0) == ok, (r.returncode, r.stderr)
    assert ok or key in r.stderr, r.stderr


@pytest.mark.parametrize("timer", ["disabled", "enabled"])
def test_a_complete_rule_on_a_stream_box_is_refused(rig, timer):
    rig.fact("STRIH_RECORDINGS_KEEP", "2", "stream-snv")
    rig.fact("STRIH_RECORDINGS_KEEP_TIMER", timer, "stream-snv")
    r = rig.bash('strih_box_load "$1"', "stream-snv")
    assert r.returncode != 0 and "STRIH_RECORDINGS_KEEP" in r.stderr, r.stderr


# --- the units -----------------------------------------------------------------------------------------------

def _ini(path):
    out = {}
    for line in path.read_text().splitlines():
        if "=" in line and not line.startswith("#"):
            k, v = line.split("=", 1)
            out.setdefault(k, []).append(v)
    return out


def test_the_service_runs_as_the_operator_in_the_background_slice_with_a_time_limit():
    u = _ini(SERVICE_IN)
    assert u["User"] == ["@USER@"]
    assert u["ExecStart"] == ["/%s/strih-recordings-keep.sh --execute" % LIBDIR]
    assert u["Slice"] == ["rig-background.slice"]
    assert u["Nice"] == ["19"] and u["IOSchedulingClass"] == ["idle"]
    assert u["RuntimeMaxSec"] == ["10min"]
    assert u["NoNewPrivileges"] == ["yes"] and u["CapabilityBoundingSet"] == [""]
    # a held run (exit 3) is no failure and is tried again; a failed one (exit 1) stays failed for verify
    assert u["Type"] == ["exec"] and u["SuccessExitStatus"] == ["3"]
    assert u["RestartForceExitStatus"] == ["3"] and u["RestartSec"] == ["30min"] and "Restart" not in u
    assert not {"Environment", "EnvironmentFile", "PassEnvironment", "WantedBy", "ExecStartPre"} & set(u)


def test_the_timer_is_one_fixed_night_time_away_from_the_other_night_jobs():
    u = _ini(TIMER)
    assert u["OnCalendar"] == ["*-*-* 05:30:00"]
    assert u["Persistent"] == ["true"] and u["Unit"] == [SVC] and u["WantedBy"] == ["timers.target"]
    assert not [k for k in u if k.startswith("On") and k != "OnCalendar"]
    # local time: the dsync date step is 02:00 UTC = 03:00 or 04:00, apt-daily-upgrade is 04:00
    assert "OnCalendar=*-*-* 04:00" in (SCRIPTS / "lib" / "obs-box-kiosk.sh").read_text()


def test_systemd_accepts_both_units(tmp_path):
    svc = SERVICE_IN.read_text().replace("@USER@", _name("-un")).replace(
        "/%s/strih-recordings-keep.sh" % LIBDIR, "/bin/true")
    (tmp_path / SVC).write_text(svc)
    (tmp_path / TMR).write_text(TIMER.read_text())
    r = subprocess.run(["systemd-analyze", "verify", "--man=no", "--recursive-errors=no",
                        str(tmp_path / TMR), str(tmp_path / SVC)], capture_output=True, text=True, timeout=60)
    assert "strih-recordings-keep" not in r.stderr, r.stderr


# --- the install -----------------------------------------------------------------------------------------------

def test_a_fresh_install_writes_every_file_and_leaves_the_timer_disabled(rig):
    r = rig.install()
    assert r.returncode == 0, r.stderr
    for f in FILES:
        assert (rig.root / f).is_file(), f
    assert (rig.root / FILES[0]).read_bytes() == (SCRIPTS / "strih-recordings-keep.sh").read_bytes()
    assert (rig.root / FILES[1]).read_bytes() == (SCRIPTS / "strih_recordings_guard.py").read_bytes()
    assert (rig.root / FILES[2]).read_bytes() == (SCRIPTS / "obs_phase2.py").read_bytes()
    assert (rig.root / FILES[3]).read_text() == "STRIH_RECORDINGS_KEEP=2\n"
    assert (rig.root / FILES[4]).read_text() == SERVICE_IN.read_text().replace("@USER@", "operator")
    assert (rig.root / FILES[5]).read_bytes() == TIMER.read_bytes()
    modes = ["%o" % ((rig.root / f).stat().st_mode & 0o777) for f in FILES]
    assert modes == ["755", "644", "644", "644", "644", "644"]
    assert rig.changes() == ["daemon-reload"]        # nothing enabled, nothing started
    assert rig.state() == (False, False)
    assert "disabled" in r.stdout


def test_an_unchanged_re_run_touches_nothing(rig):
    for timer in ("disabled", "enabled"):
        rig.fact("STRIH_RECORDINGS_KEEP_TIMER", timer)
        assert rig.install().returncode == 0
        before = [(rig.root / f).stat().st_mtime_ns for f in FILES]
        stamps = [p.stat().st_mtime_ns for p in rig.tmp.glob("stamps/*")]
        assert rig.install().returncode == 0
        assert rig.changes() == [], timer
        assert [(rig.root / f).stat().st_mtime_ns for f in FILES] == before
        assert [p.stat().st_mtime_ns for p in rig.tmp.glob("stamps/*")] == stamps
        assert rig.state() == ((True, True) if timer == "enabled" else (False, False))


def _stale_stamp(rig):
    rig.stamps.mkdir(exist_ok=True)
    p = rig.stamps / ("stamp-" + TMR)
    p.write_text("")
    os.utime(p, (time.time() - 30 * 86400,) * 2)
    return p


@pytest.mark.parametrize("stale", [False, True])
def test_enabling_never_catches_up_a_missed_night(rig, stale):
    """A Persistent timer started with an old stamp fires at once: the stamp is now before the start."""
    assert rig.install().returncode == 0
    if stale:
        _stale_stamp(rig)
    rig.fact("STRIH_RECORDINGS_KEEP_TIMER", "enabled")
    r = rig.install()
    assert r.returncode == 0, r.stderr
    starts = [x for x in rig.log() if x.startswith("start ")]
    assert len(starts) == 1, rig.log()
    m = re.fullmatch(r"start %s stamp-age=(\d+) files=6" % re.escape(TMR), starts[0])
    assert m and int(m.group(1)) < 60, starts
    assert rig.state() == (True, True)
    assert not [x for x in rig.log() if SVC in x and not x.startswith(("stop", "is-"))]   # never the service


@pytest.mark.parametrize("index", range(6))
def test_a_changed_file_is_replaced_with_the_timer_stopped_and_the_stamp_fresh(rig, index):
    rig.fact("STRIH_RECORDINGS_KEEP_TIMER", "enabled")
    assert rig.install().returncode == 0
    f = rig.root / FILES[index]
    want = f.read_bytes()
    f.write_text("old\n")
    _stale_stamp(rig)
    assert rig.install().returncode == 0
    assert f.read_bytes() == want
    log = rig.changes()
    stop = next(i for i, x in enumerate(log) if x.startswith("stop") and TMR in x and SVC in x)
    start = next(i for i, x in enumerate(log) if x.startswith("start"))
    assert stop < log.index("daemon-reload") < start, log
    assert int(re.search(r"stamp-age=(\d+)", log[start]).group(1)) < 60
    assert rig.state() == (True, True)


def test_the_disabled_fact_turns_a_running_timer_and_its_retry_off(rig):
    rig.fact("STRIH_RECORDINGS_KEEP_TIMER", "enabled")
    assert rig.install().returncode == 0
    rig.fact("STRIH_RECORDINGS_KEEP_TIMER", "disabled")
    assert rig.install().returncode == 0
    assert rig.state() == (False, False)
    assert any(x.startswith("stop") and SVC in x for x in rig.changes())   # also a run waiting for its retry


def test_a_disabled_box_stops_a_service_that_waits_for_its_retry(rig):
    assert rig.install().returncode == 0
    (rig.s / ("active-" + SVC)).write_text("")
    assert rig.install().returncode == 0
    assert not (rig.s / ("active-" + SVC)).exists()


@pytest.mark.parametrize("fail", ["stop", "daemon-reload", "enable", "start", "disable"])
def test_a_failing_systemctl_fails_the_step(rig, fail):
    rig.fact("STRIH_RECORDINGS_KEEP_TIMER", "enabled")
    if fail in ("stop", "disable"):
        assert rig.install().returncode == 0
        rig.fact("STRIH_RECORDINGS_KEEP_TIMER", "disabled")
    r = rig.install(FAKE_FAIL=fail)
    assert r.returncode == 7, (r.stdout, r.stderr)
    assert "recordings" in r.stderr


def test_a_stamp_that_cannot_be_written_never_starts_the_timer(rig):
    rig.fact("STRIH_RECORDINGS_KEEP_TIMER", "enabled")
    rig.stamps.write_text("not a directory")
    r = rig.install()
    assert r.returncode == 7 and "stamp" in r.stderr, r.stderr
    assert not [x for x in rig.log() if x.startswith("start")]


@pytest.mark.parametrize("user", ["root", "", "bad user", "x\nUser=root", "-x"])
def test_a_bad_operator_name_is_refused(rig, user):
    r = rig.install(user=user)
    assert r.returncode != 0
    assert not (rig.root / FILES[4]).exists() and rig.changes() == []


def test_a_checkout_without_a_file_installs_nothing(rig, tmp_path):
    repo = tmp_path / "repo"
    for f in ("scripts/strih-recordings-keep.sh", "scripts/obs_phase2.py", "systemd/" + SVC + ".in", "systemd/" + TMR):
        (repo / f).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(REPO / f, repo / f)
    r = rig.install(repo=repo)
    assert r.returncode == 7 and "strih_recordings_guard.py" in r.stderr, r.stderr
    assert not any((rig.root / f).exists() for f in FILES)


def test_a_stream_box_gets_nothing_and_loses_a_leftover(tmp_path):
    rig = Rig(tmp_path, box="stream-pp")
    r = rig.install()
    assert r.returncode == 0, r.stderr
    assert "SKIP" in r.stdout and rig.changes() == [] and not list(rig.root.rglob("*"))
    for f in FILES:
        (rig.root / f).parent.mkdir(parents=True, exist_ok=True)
        (rig.root / f).write_text("x\n")
    for k in ("enabled", "active"):
        (rig.s / ("%s-%s" % (k, TMR))).write_text("")
    r = rig.install()
    assert r.returncode == 0, r.stderr
    assert rig.state() == (False, False) and rig.changes()[-1] == "daemon-reload"
    assert not any((rig.root / f).exists() for f in FILES)


# --- the wiring --------------------------------------------------------------------------------------------------

def test_setup_runs_it_after_the_background_slice_and_before_the_verification():
    s = (SCRIPTS / "setup-strih.sh").read_text()
    call = 'strih_recordings_keep_install "${HERE}/.." "$DESKTOP_USER" || fail "'
    assert s.count(call) == 1
    assert s.index("obs_box_background_slice strih") < s.index(call) < s.index("\nstep 17 ")
    assert len(s.splitlines()) <= 1000
    p = (SCRIPTS / "lib" / "strih-provision.sh").read_text()
    assert '. "$(dirname "${BASH_SOURCE[0]}")/strih-recordings-keep.sh"' in p


def test_the_fact_files_say_how_the_timer_is_enabled():
    for box in STRIH:
        text = (BOXES / ("%s.env" % box)).read_text()
        before = text[:text.index("\nSTRIH_RECORDINGS_KEEP=")]
        assert "issue 1565" in before[-1500:] and "dry run" in before[-1500:], box
