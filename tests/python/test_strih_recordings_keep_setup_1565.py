"""issue 1565 part 2: the facts, the units and the install of the keep-last-two rule.

The real libs run under the callers' `set -euo pipefail`; the install root, the files' owner and the
python that imports the OBS client are the lib's seams. `systemctl` is a fake on PATH: "enabled" is the
REAL wants link under the install root (what a reboot reads), "active" is a flag file that a reboot
clears. It logs every call and can fail, half-succeed, or kill the install after its Nth call.
"""
import os
import pathlib
import re
import shutil
import signal
import subprocess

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
CONF = "etc/camera-box/strih-recordings-keep.conf"
WANTS = "etc/systemd/system/timers.target.wants/" + TMR
FILES = [LIBDIR + "/strih-recordings-keep.sh", LIBDIR + "/strih_recordings_guard.py", LIBDIR + "/obs_phase2.py",
         "etc/systemd/system/" + SVC, "etc/systemd/system/" + TMR, CONF]

FAKE_SYSTEMCTL = r'''#!/usr/bin/env python3
import os, signal, sys
S, ROOT = os.environ["FAKE_S"], os.environ["STRIH_REC_KEEP_ROOT"]
TMR = "strih-recordings-keep.timer"
WANTS = ROOT + "/etc/systemd/system/timers.target.wants/" + TMR
a = [x for x in sys.argv[1:] if x not in ("-q", "--quiet")]
def active(unit): return os.path.join(S, "active-" + unit)
def unit_file(unit): return ROOT + "/etc/systemd/system/" + unit
def on(unit): return os.path.exists(active(unit))
files = sum(os.path.lexists(os.path.join(ROOT, f)) for f in os.environ["FAKE_FILES"].split(":"))
with open(S + "/log", "a") as f: f.write(" ".join(sys.argv[1:]) + " files=%d\n" % files)
calls = len(open(S + "/log").read().splitlines())
def crash(when):
    # the install's main shell, never the $( ) subshell a read runs in
    if os.environ.get("FAKE_KILL_AT") == "%s-%d" % (when, calls):
        os.kill(int(os.environ["FAKE_MAIN"]), signal.SIGKILL); sys.exit(1)
def done(rc=0):
    crash("after")
    sys.exit(rc)
crash("before")
fail = os.environ.get("FAKE_FAIL") == a[0]
if fail and not os.environ.get("FAKE_PARTIAL"): done(1)
if a[0] == "is-enabled":
    print("enabled" if os.path.lexists(WANTS) else "disabled"); done(0 if os.path.lexists(WANTS) else 1)
if a[0] == "is-active":
    print("active" if on(a[1]) else "inactive"); done(0 if on(a[1]) else 3)
if a[0] == "show":
    u = a[-1]
    known = os.path.exists(unit_file(u)) or os.path.exists(S + "/loaded-" + u)
    print("LoadState=" + ("loaded" if known else "not-found"))
    print("ActiveState=" + ("active" if on(u) else "inactive")); done()
for u in a[1:]:
    if a[0] == "enable":
        os.makedirs(os.path.dirname(WANTS), exist_ok=True)
        if not os.path.lexists(WANTS): os.symlink("/etc/systemd/system/" + u, WANTS)
    if a[0] == "start": open(active(u), "w").close()
    if a[0] == "disable" and os.path.lexists(WANTS): os.unlink(WANTS)
    if a[0] == "stop" and on(u): os.unlink(active(u))
done(1 if fail else 0)
'''

FAKE_PYTHON = r'''#!/usr/bin/env python3
import os, sys
with open(os.environ["FAKE_S"] + "/python", "a") as f: f.write(" ".join(sys.argv[1:]) + "\n")
if os.environ.get("FAKE_IMPORT") == "fails":
    sys.stderr.write("NOT PROVEN: the OBS client cannot be imported: no websocket\n"); sys.exit(1)
print(os.environ.get("FAKE_IMPORT", "ok"))
'''


FAKE_VERIFY = r'''#!/bin/bash
# the final verification: what it was told, and whether the rule was on while it ran
echo "$* setup=${STRIH_REC_KEEP_SETUP-unset} on=$([ -L "$STRIH_REC_KEEP_ROOT/$FAKE_WANTS" ] || [ -e "$FAKE_S/active-strih-recordings-keep.timer" ] && echo yes || echo no) keep=$(cat "$STRIH_REC_KEEP_ROOT/$FAKE_CONF" 2>&1)" >> "$FAKE_S/verify"
exit "${FAKE_VERIFY_RC:-0}"
'''


def setup_text():
    """The REAL lines of setup-strih.sh: the first off, step 16m's call, and everything from step 17 on."""
    s = (SCRIPTS / "setup-strih.sh").read_text()
    off = [x for x in s.splitlines() if x.startswith("strih_recordings_keep_off || fail ")]
    put = [x for x in s.splitlines() if x.startswith('strih_recordings_keep_install "${HERE}/.." "$DESKTOP_USER" || fail ')]
    assert len(off) == len(put) == 1, (off, put)
    return off[0], put[0], s[s.index("\nstep 17 ") + 1:]


class Rig:
    def __init__(self, tmp, box="strih-pp", timer="disabled"):
        os.umask(0o022)      # like CI: the directory checks refuse what dev1's 002 makes group-writable
        self.tmp, self.box = tmp, box
        self.root, self.s, self.boxes, bindir = tmp / "root", tmp / "s", tmp / "boxes", tmp / "bin"
        for d in (self.root, self.s, bindir):
            d.mkdir()
            d.chmod(0o755)
        shutil.copytree(BOXES, self.boxes)
        for name, text in (("systemctl", FAKE_SYSTEMCTL), ("keep-python", FAKE_PYTHON)):
            f = bindir / name
            f.write_text(text)
            f.chmod(0o755)
        self.env = dict(os.environ, PATH="%s:%s" % (bindir, os.environ["PATH"]), FAKE_S=str(self.s),
                        FAKE_FILES=":".join(FILES), STRIH_BOXES_DIR=str(self.boxes),
                        STRIH_REC_KEEP_ROOT=str(self.root), STRIH_REC_KEEP_PYTHON=str(bindir / "keep-python"),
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
            ["bash", "-c", 'set -euo pipefail\numask 022\nexport FAKE_MAIN=$$\nfail() { echo "FAIL: $1" >&2; exit 1; }\n. "$1"\n. "$2"\nshift 2\n' + body,
             "t", str(SCRIPTS / "lib" / "strih-box-facts.sh"), str(SCRIPTS / "lib" / "strih-provision.sh"),
             *[str(a) for a in args]], env=dict(self.env, **env), capture_output=True, text=True, timeout=120)

    def install(self, user="operator", repo=REPO, pre="", **env):
        (self.s / "log").unlink(missing_ok=True)
        return self.bash('strih_box_load "$1" >/dev/null; %s\nstrih_recordings_keep_install "$2" "$3" || exit 7' % pre,
                         self.box, repo, user, **env)

    def checkout(self):
        """A checkout with the real files of the rule, and the fake final verification."""
        tree = self.tmp / "checkout"
        if not tree.exists():
            for d in ("scripts", "systemd"):
                (tree / d).mkdir(parents=True)
            for f in ("strih-recordings-keep.sh", "strih_recordings_guard.py", "obs_phase2.py"):
                shutil.copy(SCRIPTS / f, tree / "scripts" / f)
            for f in (SERVICE_IN, TIMER):
                shutil.copy(f, tree / "systemd" / f.name)
            f = tree / "scripts" / "verify-strih.sh"
            f.write_text(FAKE_VERIFY)
            f.chmod(0o755)
        return tree

    def setup(self, user="operator", repo=None, pre="", between="", **env):
        """Setup's own lines, in setup's own order, under its own strict mode."""
        off, put, final = setup_text()
        for name in ("log", "verify"):
            (self.s / name).unlink(missing_ok=True)
        return self.bash('GREEN="" NC="" TOTAL_STEPS=17 HERE="$2/scripts" DESKTOP_USER="$3" STRIH_FACT_BOX="$1" BOX_NAME="$1"\n'
                         'step() { echo "step $1"; }; warn() { echo "WARN $1"; }\n'
                         'strih_lx_reboot_pending() { [ "${FAKE_PENDING:-}" = 1 ]; }\n'
                         'strih_box_load "$1" >/dev/null\n%s\n%s\n%s\n%s\n%s' % (pre, off, between, put, final),
                         self.box, repo or self.checkout(), user, FAKE_WANTS=WANTS, FAKE_CONF=CONF, **env)

    def verified(self):
        p = self.s / "verify"
        return p.read_text() if p.exists() else ""

    def turned_on(self):
        self.fact("STRIH_RECORDINGS_KEEP_TIMER", "enabled")
        r = self.setup()
        assert r.returncode == 0, r.stderr
        assert self.is_on()
        return self

    def log(self):
        p = self.s / "log"
        return [x.rsplit(" files=", 1)[0] for x in p.read_text().splitlines()] if p.exists() else []

    def changes(self):
        return [x for x in self.log() if not x.startswith(("is-", "show "))]

    def enabled(self):
        return os.path.lexists(self.root / WANTS)

    def active(self, unit=TMR):
        return (self.s / ("active-" + unit)).exists()

    def is_on(self):
        return self.enabled() and self.active() and (self.root / CONF).is_file()

    def assert_off(self, active_may_stay=False):
        assert not self.enabled(), "a reboot would start the timer"
        assert not os.path.lexists(self.root / CONF), "the script could still read a keep count"
        assert active_may_stay or not (self.active() or self.active(SVC)), "still active"


def _name(flag):
    return subprocess.run(["id", flag], capture_output=True, text=True, check=True).stdout.strip()


@pytest.fixture
def rig(tmp_path):
    return Rig(tmp_path)


# --- the facts -----------------------------------------------------------------------------------------------

def test_both_strih_boxes_keep_two_the_timer_is_on_at_snv_only_and_no_stream_box_has_the_rule(rig):
    for box in STRIH + STREAM:
        r = rig.bash('strih_box_load "$1" >/dev/null; strih_recordings_keep_count; echo; strih_recordings_keep_timer', box)
        assert r.returncode == 0, (box, r.stderr)
        assert r.stdout.split() == {"strih-snv": ["2", "enabled"], "strih-pp": ["2", "disabled"]}.get(box, ["none", "none"]), box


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
    assert u["TimeoutStartSec"] == ["600"]
    assert u["NoNewPrivileges"] == ["yes"] and u["CapabilityBoundingSet"] == [""] and u["ProtectSystem"] == ["full"]
    # a held run (exit 3) is no failure; nothing is ever tried again before the next night
    assert u["Type"] == ["oneshot"] and u["SuccessExitStatus"] == ["3"]
    assert not [k for k in u if k.startswith("Restart") or k.startswith("StartLimit")]
    assert not {"Environment", "EnvironmentFile", "PassEnvironment", "WantedBy", "ExecStartPre", "ExecStartPost",
                "RemainAfterExit", "RuntimeMaxSec"} & set(u)
    text = SERVICE_IN.read_text() + TIMER.read_text()
    assert "Restart" not in text and "any-time" not in text and text.count("Persistent") == 1


def test_the_timer_is_one_fixed_night_time_away_from_the_other_night_jobs():
    u = _ini(TIMER)
    assert u["OnCalendar"] == ["*-*-* 05:30:00"]
    assert u["Persistent"] == ["false"] and u["Unit"] == [SVC] and u["WantedBy"] == ["timers.target"]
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
    assert (rig.root / CONF).read_text() == "STRIH_RECORDINGS_KEEP=2\n"
    assert (rig.root / FILES[3]).read_text() == SERVICE_IN.read_text().replace("@USER@", "operator")
    assert (rig.root / FILES[4]).read_bytes() == TIMER.read_bytes()
    modes = ["%o" % ((rig.root / f).stat().st_mode & 0o777) for f in FILES]
    assert modes == ["755", "644", "644", "644", "644", "644"]
    assert rig.changes() == ["daemon-reload"]        # nothing enabled, nothing started
    assert not rig.enabled() and not rig.active()
    assert "disabled" in r.stdout


def test_an_unchanged_re_run_keeps_the_files_and_the_declared_state(rig):
    for timer in ("disabled", "enabled"):
        rig.fact("STRIH_RECORDINGS_KEEP_TIMER", timer)
        assert rig.setup().returncode == 0
        before = [(rig.root / f).stat().st_mtime_ns for f in FILES[:5]]
        assert rig.setup().returncode == 0
        assert [(rig.root / f).stat().st_mtime_ns for f in FILES[:5]] == before
        assert rig.is_on() if timer == "enabled" else not (rig.enabled() or rig.active())
        assert (rig.root / CONF).is_file()
        assert not [x for x in rig.changes() if x.startswith("start") and SVC in x]    # never the service


@pytest.mark.parametrize("index", range(6))
def test_every_run_turns_it_off_first_then_writes_then_verifies_then_turns_it_on(rig, index):
    rig.turned_on()
    f = rig.root / FILES[index]
    want = f.read_bytes()
    f.write_text("old\n")
    r = rig.setup(pre="real=\"$(declare -f strih_recordings_keep_render | sed '1s/.*/real_render()/')\"; eval \"$real\"; "
                        "strih_recordings_keep_render() { echo \"render ${4##*/}\" >> \"$FAKE_S/log\"; real_render \"$@\"; }")
    assert r.returncode == 0, r.stderr
    assert f.read_bytes() == want and rig.is_on()
    assert rig.verified() == "--box strih-pp setup=ready on=no keep=STRIH_RECORDINGS_KEEP=2\n"
    assert r.stdout.splitlines()[-1].endswith("setup complete ===") and "timer enabled" in r.stdout.splitlines()[-2]
    log = [x for x in rig.log() if not x.startswith(("is-", "show "))]
    first_render = next(i for i, x in enumerate(log) if x.startswith("render"))
    last_render = max(i for i, x in enumerate(log) if x.startswith("render"))
    off = ["disable " + TMR, "stop " + TMR, "stop " + SVC]
    assert log[:first_render] == off * 2, log          # before step 1, and again in step 16m
    assert log[last_render + 1:] == ["enable " + TMR, "start " + TMR], log
    assert "daemon-reload" in log[first_render:last_render] and log[last_render] == "render strih-recordings-keep.conf"


def test_the_disabled_fact_turns_a_running_timer_and_its_service_off(rig):
    rig.turned_on()
    (rig.s / ("active-" + SVC)).write_text("")
    rig.fact("STRIH_RECORDINGS_KEEP_TIMER", "disabled")
    r = rig.setup()
    assert r.returncode == 0, r.stderr
    assert not (rig.enabled() or rig.active() or rig.active(SVC))
    assert not [x for x in rig.changes() if x.split()[0] in ("enable", "start")] and (rig.root / CONF).is_file()


def test_the_install_step_alone_never_turns_it_on(rig):
    rig.fact("STRIH_RECORDINGS_KEEP_TIMER", "enabled")
    r = rig.install()
    assert r.returncode == 0 and "installed and off" in r.stdout, (r.stdout, r.stderr)
    assert not rig.enabled() and not rig.active() and (rig.root / CONF).is_file()
    assert not [x for x in rig.changes() if x.split()[0] in ("enable", "start")]


@pytest.mark.parametrize("how", ["failed", "pending", "pending-failed", "missing", "not-executable"])
def test_without_a_passed_final_verification_it_stays_off(rig, how):
    """Off and proven off, and nothing enabled it since. The keep count stays, so verify and the status
    command still work: a deploy runs setup with OBS stopped, where the verification can fail."""
    rig.turned_on()
    v = rig.checkout() / "scripts" / "verify-strih.sh"
    env = {"FAKE_VERIFY_RC": "1"} if how.endswith("failed") else {}
    if how.startswith("pending"):
        env["FAKE_PENDING"] = "1"
    if how == "missing":
        v.unlink()
    if how == "not-executable":
        v.chmod(0o644)
    r = rig.setup(**env)
    assert r.returncode == (1 if how == "failed" else 0), (r.stdout, r.stderr)
    assert ("verify-strih.sh acceptance gate did not pass" in r.stderr) == (how == "failed")
    assert not rig.enabled() and not rig.active() and not rig.active(SVC)
    assert not [x for x in rig.changes() if x.split()[0] in ("enable", "start")]
    assert (rig.root / CONF).is_file()
    if how != "failed":
        assert "the recordings timer stays off" in r.stdout, r.stdout
    if how.startswith(("failed", "pending")):
        assert rig.verified() == "--box strih-pp setup=ready on=no keep=STRIH_RECORDINGS_KEEP=2\n"


def test_a_failure_between_the_first_step_and_the_install_leaves_it_off(rig):
    rig.turned_on()
    r = rig.setup(between='fail "step 5 broke"')
    assert r.returncode == 1 and "step 5 broke" in r.stderr and rig.verified() == ""
    rig.assert_off()


@pytest.mark.parametrize("key", ["STRIH_RECORDINGS_KEEP", "STRIH_RECORDINGS_KEEP_TIMER"])
def test_turning_it_on_with_an_unreadable_fact_turns_it_off(rig, key):
    """Called alone, with the rule already on: in a whole setup run step 16m fails first."""
    rig.turned_on()
    fact = {"STRIH_RECORDINGS_KEEP": "strih_recordings_keep_count", "STRIH_RECORDINGS_KEEP_TIMER": "strih_recordings_keep_timer"}[key]
    r = rig.bash('strih_box_load "$1" >/dev/null\n%s() { return 1; }\nstrih_recordings_keep_turn_on || exit 7' % fact, rig.box)
    assert r.returncode == 7 and "cannot be read" in r.stderr, (r.stdout, r.stderr)
    rig.assert_off()


def test_turning_it_on_checks_the_timer_with_verifys_own_verdict(rig):
    """Enabled and started without an error, but systemd says something else: off again. Verify's row and
    this check use one verdict, and no row printer runs in a subshell (its FAIL would not be counted)."""
    lib = LIB.read_text()
    assert lib.count('"$(_strih_rec_keep_timer_verdict ') == 2
    rig.fact("STRIH_RECORDINGS_KEEP_TIMER", "enabled")
    for verdict in ('echo "FAIL (rec-keep-timer) as verify would say"', ':', 'echo "NOTE x"', 'echo "PASS x"; return 1',
                    'echo "PASS x"; echo "FAIL y"', '[ "$1" = ready ] && echo "PASS x"', 'echo "PASSED x"', 'echo PASS'):
        pre = "_strih_rec_keep_timer_verdict() { %s; }" % verdict
        r = rig.setup(pre=pre)
        assert r.returncode == 1 and "turned off again" in r.stderr, (pre, r.stdout, r.stderr)
        assert "setup complete" not in r.stdout
        assert [x for x in rig.changes() if x.startswith("start")]
        rig.assert_off()
    r = rig.setup(STRIH_REC_KEEP_SETUP="ready")        # setup's own word for its verify changes nothing here
    assert r.returncode == 0 and rig.is_on(), r.stderr


def test_a_wants_link_left_behind_by_a_deleted_unit_is_removed_before_anything_is_written(rig):
    link = rig.root / WANTS
    link.parent.mkdir(parents=True)
    link.symlink_to("/etc/systemd/system/" + TMR)
    rig.install(repo=rig.tmp / "nowhere")
    rig.assert_off()
    link.symlink_to("/etc/systemd/system/" + TMR)
    assert rig.install().returncode == 0
    assert not rig.enabled()


# Every step of a run that turns the rule on, broken one at a time. "stop" and "show" may leave the timer
# active until the next boot, but the missing keep count already stops the script.
STEPS = {
    "disable": dict(FAKE_FAIL="disable"),
    "disable-half-done": dict(FAKE_FAIL="disable", FAKE_PARTIAL="1"),
    "stop": dict(FAKE_FAIL="stop"),
    "stop-half-done": dict(FAKE_FAIL="stop", FAKE_PARTIAL="1"),
    "show": dict(FAKE_FAIL="show"),
    "facts": dict(pre="strih_box_fact() { return 1; }"),
    "render": dict(user="root"),
    "render-missing-source": dict(repo="nowhere"),
    "directory": dict(STRIH_REC_KEEP_OWNER="root:root"),
    "daemon-reload": dict(FAKE_FAIL="daemon-reload"),
    "import": dict(FAKE_IMPORT="fails"),
    "import-odd": dict(FAKE_IMPORT=""),
    "import-no-python": dict(STRIH_REC_KEEP_PYTHON="/nowhere/python3"),
    "is-enabled": dict(FAKE_FAIL="is-enabled"),
    "is-active": dict(FAKE_FAIL="is-active"),
    "enable": dict(FAKE_FAIL="enable"),
    "enable-half-done": dict(FAKE_FAIL="enable", FAKE_PARTIAL="1"),
    "start": dict(FAKE_FAIL="start"),
    "start-half-done": dict(FAKE_FAIL="start", FAKE_PARTIAL="1"),
}


@pytest.mark.parametrize("was_on", [False, True])
@pytest.mark.parametrize("step", sorted(STEPS))
def test_a_failure_at_any_step_ends_turned_off(rig, step, was_on):
    if was_on:
        rig.turned_on()
        (rig.root / FILES[0]).write_text("old\n")
    rig.fact("STRIH_RECORDINGS_KEEP_TIMER", "enabled")
    kw = dict(STEPS[step])
    if kw.get("repo"):
        kw["repo"] = rig.tmp / kw["repo"]
    r = rig.setup(**kw)
    if not was_on and step.split("-")[0] in ("disable", "stop"):
        assert r.returncode == 0       # a fresh box has nothing to disable or stop
        return
    assert r.returncode == 1, (r.stdout, r.stderr)
    assert "strih-recordings-keep" in r.stderr
    rig.assert_off(active_may_stay=step in ("stop", "show"))


@pytest.mark.parametrize("index", range(6))
def test_a_file_that_cannot_be_written_ends_turned_off(rig, index):
    rig.turned_on()
    f = rig.root / FILES[index]
    f.unlink()
    f.mkdir()
    (f / "x").write_text("")
    r = rig.setup()
    assert r.returncode != 0, r.stdout
    assert not rig.enabled() and not rig.active()
    assert index == 5 or not (rig.root / CONF).exists()


@pytest.mark.parametrize("when", ["before", "after"])
def test_a_crash_at_any_call_then_a_reboot_never_runs_half_an_install(tmp_path, when):
    """SIGKILL right before or after each systemctl call of a run that replaces a file, then a reboot.
    Until `disable` has happened the old install is whole and unchanged; after `enable` the new one is
    (everything has succeeded by then). In between: off."""
    finished = False
    seen = set()
    for n in range(1, 40):
        d = tmp_path / str(n)
        d.mkdir()
        rig = Rig(d)
        rig.turned_on()
        (rig.root / FILES[0]).write_text("the old version\n")
        old = [(rig.root / f).read_bytes() for f in FILES]
        new = [(SCRIPTS / "strih-recordings-keep.sh").read_bytes()] + old[1:]
        r = rig.setup(FAKE_KILL_AT="%s-%d" % (when, n))
        for flag in rig.s.glob("active-*"):     # the reboot
            flag.unlink()
        if r.returncode == 0:
            finished = True
            assert rig.enabled() and n == len(rig.log()) + 1
            break
        assert r.returncode == -signal.SIGKILL, (n, r.stderr)
        happened = {x.split()[0] for x in (rig.log() if when == "after" else rig.log()[:-1])}
        now = [(rig.root / f).read_bytes() if (rig.root / f).is_file() else None for f in FILES]
        if "enable" in happened:
            assert now == new and rig.enabled(), n
            seen.add("enabled")
        elif "disable" in happened:
            assert not rig.enabled(), (n, rig.log())
            seen.add("off")
        else:
            assert now == old and rig.enabled(), (n, rig.log())
            seen.add("before")
    assert finished and seen == {"off", "enabled"} | ({"before"} if when == "before" else set()), seen


def test_the_import_check_runs_the_installed_guard_isolated_before_the_keep_count_exists(rig):
    r = rig.install(FAKE_IMPORT="fails")
    assert r.returncode == 7 and "no websocket" in r.stderr and "python3-websocket" in r.stderr, r.stderr
    assert (rig.s / "python").read_text() == "-I -B %s import-check\n" % (rig.root / FILES[1])
    rig.assert_off()


# --- the directories -------------------------------------------------------------------------------------------

@pytest.mark.parametrize("part", ["", "usr", "usr/local", "usr/local/lib", "etc"])
@pytest.mark.parametrize("mode", [0o775, 0o757, 0o1777])
def test_a_parent_others_can_write_to_is_refused_and_never_changed(rig, part, mode):
    rig.turned_on()
    d = rig.root / part
    d.chmod(mode)
    r = rig.install()
    assert r.returncode == 7 and "writable" in r.stderr, r.stderr
    assert (d.stat().st_mode & 0o7777) == mode
    rig.assert_off()


@pytest.mark.parametrize("part", ["usr/local/lib/camera-box", LIBDIR, "etc/camera-box"])
def test_our_own_directories_are_repaired(rig, part):
    assert rig.install().returncode == 0
    (rig.root / part).chmod(0o777)
    assert rig.install().returncode == 0
    assert (rig.root / part).stat().st_mode & 0o7777 == 0o755


@pytest.mark.parametrize("part", ["usr/local/lib", "usr/local/lib/camera-box", LIBDIR, "etc/camera-box"])
def test_a_symlinked_directory_is_refused(rig, part):
    d = rig.root / part
    d.parent.mkdir(parents=True, exist_ok=True)
    elsewhere = rig.tmp / "elsewhere"
    elsewhere.mkdir()
    elsewhere.chmod(0o750)
    d.symlink_to(elsewhere)
    r = rig.install()
    assert r.returncode == 7 and str(d) in r.stderr, r.stderr
    assert list(elsewhere.iterdir()) == [] and elsewhere.stat().st_mode & 0o7777 == 0o750   # its target is untouched
    rig.assert_off()


# --- the operator, the checkout, a stream box --------------------------------------------------------------------

@pytest.mark.parametrize("user", ["root", "", "bad user", "x\nUser=root", "-x"])
def test_a_bad_operator_name_is_refused(rig, user):
    r = rig.install(user=user)
    assert r.returncode != 0
    assert not (rig.root / FILES[3]).exists() and rig.changes() == []
    rig.assert_off()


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
    (rig.root / WANTS).parent.mkdir(parents=True)
    (rig.root / WANTS).symlink_to("/etc/systemd/system/" + TMR)
    for u in (TMR, SVC):
        (rig.s / ("active-" + u)).write_text("")
    r = rig.install()
    assert r.returncode == 0, r.stderr
    rig.assert_off()
    assert rig.changes()[-1] == "daemon-reload"
    assert not any((rig.root / f).exists() for f in FILES)


def test_nothing_of_the_old_catch_up_is_left():
    text = LIB.read_text() + SERVICE_IN.read_text() + TIMER.read_text()
    text = text.lower().replace("no catch-up", "").replace("execmainstarttimestampmonotonic", "")
    for word in ("stamp", "restartforce", "restartsec", "catch", "retry"):
        assert word not in text, word


# --- the wiring --------------------------------------------------------------------------------------------------

def test_setup_turns_it_off_before_anything_else_and_on_as_its_last_action():
    s = (SCRIPTS / "setup-strih.sh").read_text()
    off, _put, final = setup_text()
    lines = [x for x in s.splitlines() if x.strip() and not x.lstrip().startswith("#")]
    root = next(i for i, x in enumerate(lines) if x.startswith('[ "${EUID:-$(id -u)}" -eq 0 ] || fail'))
    assert lines[root + 1] == off and s.index(off) < s.index("\nobs_box_apt_lock_timeout") < s.index("\nstep 1 ")
    code = [x.strip() for x in final.splitlines() if x.strip() and not x.lstrip().startswith("#")]
    on = [i for i, x in enumerate(code) if "strih_recordings_keep_turn_on" in x]
    assert s.count("strih_recordings_keep_turn_on") == 1 and len(on) == 1
    assert code[on[0]].startswith("strih_recordings_keep_turn_on || fail ")
    assert 'verify-strih.sh" --box "$STRIH_FACT_BOX" || fail ' in code[on[0] - 1]
    # after it: the end of both ifs, the warning of the other branch, and the last line
    assert [x.split()[0] for x in code[on[0] + 1:]] == ["fi", "else", "warn", "fi", "echo"]
    assert s.count("STRIH_REC_KEEP_SETUP=ready ") == 2 and "export STRIH_REC_KEEP_SETUP" not in s
    users = [f.name for f in SCRIPTS.rglob("*.sh") if "STRIH_REC_KEEP_SETUP" in f.read_text()]
    assert sorted(users) == ["setup-strih.sh", "strih-accept.sh", "strih-recordings-keep.sh"]


# --- the acceptance after a deploy or a reboot (scripts/strih-accept.sh) -------------------------------------------

def _accept(rig, *args, uid="0", **env):
    """The real strih-accept.sh beside a fake verify-strih.sh, on RIG's fake box."""
    d = rig.tmp / "accept"
    if not d.exists():
        d.mkdir()
        (d / "lib").symlink_to(SCRIPTS / "lib")
        shutil.copy(SCRIPTS / "strih-accept.sh", d / "strih-accept.sh")
        (d / "verify-strih.sh").write_text(FAKE_VERIFY)
        (d / "verify-strih.sh").chmod(0o755)
        (rig.tmp / "bin" / "id").write_text('#!/bin/bash\n[ "$*" = -u ] && { echo "${FAKE_UID:-0}"; exit 0; }\nexec /usr/bin/id "$@"\n')
        (rig.tmp / "bin" / "id").chmod(0o755)
    (rig.s / "verify").unlink(missing_ok=True)
    r = subprocess.run(["bash", str(d / "strih-accept.sh"), *(args or ("--box", rig.box))], capture_output=True, text=True,
                       timeout=120, env=dict(rig.env, FAKE_UID=uid, FAKE_WANTS=WANTS.lstrip("/"), FAKE_CONF=CONF.lstrip("/"), **env))
    seen = rig.s / "verify"
    return r, (seen.read_text().splitlines() if seen.exists() else [])


def _timer_on(rig):
    return os.path.lexists(rig.root / WANTS.lstrip("/")) and (rig.s / "active-strih-recordings-keep.timer").exists()


def test_the_acceptance_turns_the_rule_on_only_after_a_passed_verification(tmp_path):
    rig = Rig(tmp_path, timer="enabled")
    assert rig.install().returncode == 0 and not _timer_on(rig)
    r, seen = _accept(rig, FAKE_VERIFY_RC="1")
    assert r.returncode == 1 and not _timer_on(rig), r.stdout + r.stderr
    r, seen = _accept(rig)
    assert r.returncode == 0 and _timer_on(rig), r.stdout + r.stderr
    assert len(seen) == 1 and seen[0].startswith("--box strih-pp setup=ready on=no keep="), seen
    # run again on an accepted box: the plain grade, nothing is switched
    r, seen = _accept(rig)
    assert r.returncode == 0 and _timer_on(rig) and " setup=unset on=yes " in seen[0], (r.stderr, seen)


def test_the_acceptance_repairs_a_timer_that_is_half_on(tmp_path):
    """Enabled but stopped (a `systemctl stop`): verify FAILs on it and names this script, so it must help."""
    rig = Rig(tmp_path, timer="enabled")
    assert rig.install().returncode == 0
    assert _accept(rig)[0].returncode == 0 and _timer_on(rig)
    (rig.s / f"active-{TMR}").unlink()
    r, seen = _accept(rig)
    assert r.returncode == 0 and _timer_on(rig), r.stdout + r.stderr
    assert len(seen) == 1 and " setup=ready on=no " in seen[0], seen


def test_the_acceptance_leaves_a_disabled_fact_and_a_stream_box_off(tmp_path):
    for box in ("strih-pp", "stream-pp"):
        d = tmp_path / box
        d.mkdir()
        rig = Rig(d, box=box)
        assert rig.install().returncode == 0
        r, seen = _accept(rig)
        assert r.returncode == 0 and len(seen) == 1 and not _timer_on(rig), r.stdout + r.stderr


def test_the_acceptance_needs_root_and_a_known_box(tmp_path):
    rig = Rig(tmp_path)
    r, seen = _accept(rig, uid="1000")
    assert r.returncode == 2 and "root" in r.stderr and seen == []
    r, seen = _accept(rig, "--box", "nobody")
    assert r.returncode == 2 and seen == []


def test_the_obs_deploy_and_the_reboot_note_name_the_acceptance():
    text = subprocess.run(["bash", "-c", '. "$1"; strih_lx_remote_accept_cmd /stage strih-pp', "t",
                           str(SCRIPTS / "lib" / "strih-snv-deploy.sh")], capture_output=True, text=True).stdout
    assert "'/stage/repo/scripts/strih-accept.sh' --box strih-pp" in text
    pending = next(x for x in (SCRIPTS / "setup-strih.sh").read_text().splitlines() if "takes effect at the NEXT boot" in x)
    assert "strih-accept.sh --box ${STRIH_FACT_BOX}" in pending


def test_only_one_function_enables_or_starts_the_timer():
    code = "\n".join(x for x in LIB.read_text().splitlines() if not x.lstrip().startswith("#"))
    on = re.search(r"^strih_recordings_keep_turn_on\(\) \{.*?^\}", code, re.M | re.S).group(0)
    for verb in ("systemctl enable", "systemctl start"):
        assert code.count(verb) == on.count(verb) == 1, verb


def test_setup_runs_it_after_the_background_slice_and_before_the_verification():
    s = (SCRIPTS / "setup-strih.sh").read_text()
    call = 'strih_recordings_keep_install "${HERE}/.." "$DESKTOP_USER" || fail "'
    assert s.count(call) == 1
    assert s.index("obs_box_background_slice strih") < s.index(call) < s.index("\nstep 17 ")
    assert len(s.splitlines()) <= 1000
    p = (SCRIPTS / "lib" / "strih-provision.sh").read_text()
    assert '. "$(dirname "${BASH_SOURCE[0]}")/strih-recordings-keep.sh"' in p


def test_the_fact_validator_lives_in_its_own_lib_that_every_user_of_the_loader_gets():
    lib = SCRIPTS / "lib" / "strih-box-recordings-facts.sh"
    facts = (SCRIPTS / "lib" / "strih-box-facts.sh").read_text()
    assert '. "$(dirname "${BASH_SOURCE[0]}")/strih-box-recordings-facts.sh"\n' in facts
    assert "STRIH_RECORDINGS_KEEP_TIMER" in lib.read_text()
    assert "STRIH_RECORDINGS_KEEP}:" not in facts and len(facts.splitlines()) <= 1000
    assert "strih-box-recordings-facts.sh" in (SCRIPTS / "avsync-dev2-install.sh").read_text()


def test_the_fact_files_say_how_the_timer_is_enabled():
    for box in STRIH:
        text = (BOXES / ("%s.env" % box)).read_text()
        before = text[:text.index("\nSTRIH_RECORDINGS_KEEP=")]
        assert "issue 1565" in before[-1500:] and "dry run" in before[-1500:], box
