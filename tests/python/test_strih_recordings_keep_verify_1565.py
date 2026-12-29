"""issue 1565 part 2: verify-strih item 50, the grade of the keep-last-two rule.

The box is the one the real install writes (test_strih_recordings_keep_setup_1565). `systemctl` is that
fake plus canned `show` answers, and the --status read is either canned text or the REAL script on a
real directory. Every unreadable value must be a FAIL.
"""
import atexit
import functools
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile

import pytest

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import test_strih_recordings_keep_setup_1565 as S  # noqa: E402
# issue 1584: the SNV boxes' addresses are read from their facts (the renumber), never typed here.
from snv_facts_1584 import STRIH_SNV as STRIH  # noqa: E402

VERIFY = S.SCRIPTS / "verify-strih.sh"
GB = 10 ** 9
RAN_OK = {"ActiveState": "inactive", "SubState": "dead", "Result": "success", "ExecMainStatus": "0",
          "ExecMainStartTimestampMonotonic": "123456"}
STATUS = {"dir": "/srv/_REC", "keep": "2", "service_days": "2", "largest_day": str(25 * GB), "plan": "ok",
          "delete": "0", "free": str(133 * GB), "need": str(45 * GB), "after": str(133 * GB),
          "overdue": "no"}

SHOW = r'''
if a[0] == "show" and "FAKE_GRADE" in os.environ:
    unit = a[-1]
    if os.environ.get("FAKE_SHOW_FAIL") == unit: sys.exit(1)
    if "Result" in a:
        sys.stdout.write(open(S + "/show-" + unit).read()); sys.exit(0)
    if "ActiveState" not in a:
        p = S + "/load-" + unit
        print("LoadState=" + (open(p).read() if os.path.exists(p) else "not-found")); sys.exit(0)
'''


@functools.lru_cache(maxsize=None)
def _installed(box):
    """The root that the REAL install writes for BOX, built once per test process: one install takes about
    half a second, and almost every test here starts from the same one. Each test gets its own copy."""
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="keep-1565-"))
    atexit.register(shutil.rmtree, tmp, ignore_errors=True)
    rig = S.Rig(tmp, box=box)
    r = rig.install()
    assert r.returncode == 0, r.stderr
    return rig.root


class Box(S.Rig):
    def __init__(self, tmp, **kw):
        super().__init__(tmp, **kw)
        self.root.rmdir()
        shutil.copytree(_installed(self.box), self.root, symlinks=True)     # keeps the modes
        f = tmp / "bin" / "systemctl"
        f.write_text(f.read_text().replace('if a[0] == "is-enabled":', SHOW + 'if a[0] == "is-enabled":', 1))
        self.show(**RAN_OK)
        self.status(**STATUS)

    def on(self):
        r = self.bash('strih_box_load "$1" >/dev/null; strih_recordings_keep_turn_on', self.box)
        assert r.returncode == 0 and self.is_on(), r.stderr

    def show(self, **kv):
        (self.s / ("show-" + S.SVC)).write_text("".join("%s=%s\n" % i for i in kv.items()))

    def status(self, text=None, rc=0, **kv):
        f = self.tmp / "status"
        body = text if text is not None else "".join("%s=%s\n" % i for i in kv.items())
        f.write_text("#!/bin/sh\ncat <<'X'\n%s\nX\necho 'ERROR: the reason' >&2\nexit %d\n" % (body.rstrip("\n"), rc))
        f.chmod(0o755)
        self.env["STRIH_REC_KEEP_STATUS_CMD"] = str(f)

    def grade(self, **env):
        r = self.bash('ok() { echo "PASS $1"; }; bad() { echo "FAIL $1"; }; note() { echo "NOTE $1"; }\n'
                      'strih_box_load "$1" >/dev/null; strih_recordings_keep_grade_report "$2" operator; echo "rc=$?"',
                      self.box, S.REPO, FAKE_GRADE="1", **env)
        assert r.returncode == 0 and r.stdout.endswith("rc=0\n"), (r.stdout, r.stderr)
        rows = {}
        for line in r.stdout.splitlines()[:-1]:
            m = re.match(r"(PASS|FAIL|NOTE) \((rec-keep[a-z-]*)\) (.+)", line)
            assert m and m.group(2) not in rows, r.stdout
            rows[m.group(2)] = (m.group(1), m.group(3))
        return rows

    def kinds(self, **env):
        return {k: v[0] for k, v in self.grade(**env).items()}


GOOD = {"rec-keep-install": "PASS", "rec-keep-client": "PASS", "rec-keep-timer": "PASS", "rec-keep-run": "PASS",
        "rec-keep-space": "PASS", "rec-keep-overdue": "PASS"}


@pytest.fixture
def box(tmp_path):
    return Box(tmp_path)


def test_a_healthy_box_passes_in_both_declared_states(box):
    assert box.kinds() == GOOD
    box.fact("STRIH_RECORDINGS_KEEP_TIMER", "enabled")
    assert box.install().returncode == 0
    assert box.kinds() == dict(GOOD, **{"rec-keep-timer": "FAIL"})      # installed, but not turned on yet
    box.on()
    assert box.kinds() == GOOD


@pytest.mark.parametrize("word,off,on", [
    ("ready", "NOTE", "FAIL"),          # setup: exactly off, never already on
    (None, "FAIL", "PASS"), ("", "FAIL", "PASS"), ("yes", "FAIL", "PASS"), ("Ready", "FAIL", "PASS"), ("ready ", "FAIL", "PASS")])
def test_only_setups_own_verification_wants_an_enabled_timer_to_be_off(box, word, off, on):
    env = {} if word is None else {"STRIH_REC_KEEP_SETUP": word}
    box.fact("STRIH_RECORDINGS_KEEP_TIMER", "enabled")
    assert box.install().returncode == 0
    state, text = box.grade(**env)["rec-keep-timer"]
    assert state == off and ("off and ready" in text) == (word == "ready"), text
    assert box.kinds(**env) == dict(GOOD, **{"rec-keep-timer": off})      # every other row is graded as always
    box.on()
    assert box.kinds(**env)["rec-keep-timer"] == on


@pytest.mark.parametrize("enabled,active,service", [(True, False, False), (False, True, False), (False, False, True)])
def test_in_setups_verification_half_off_still_fails(box, enabled, active, service):
    box.fact("STRIH_RECORDINGS_KEEP_TIMER", "enabled")
    assert box.install().returncode == 0
    box.on()
    if not enabled:
        (box.root / S.WANTS).unlink()
    if not active:
        (box.s / ("active-" + S.TMR)).unlink()
    if service:
        box.show(**dict(RAN_OK, ActiveState="activating", SubState="start"))
    assert box.kinds(STRIH_REC_KEEP_SETUP="ready")["rec-keep-timer"] == "FAIL"
    for verb in ("is-enabled", "is-active"):
        assert box.kinds(STRIH_REC_KEEP_SETUP="ready", FAKE_FAIL=verb)["rec-keep-timer"] == "FAIL", verb


def test_the_word_of_setup_changes_nothing_for_a_disabled_timer_or_a_stream_box(box, tmp_path):
    assert box.kinds(STRIH_REC_KEEP_SETUP="ready") == GOOD
    (tmp_path / "stream").mkdir()
    assert Box(tmp_path / "stream", box="stream-pp").kinds(STRIH_REC_KEEP_SETUP="ready") == {"rec-keep": "PASS"}


# --- installed files -----------------------------------------------------------------------------------------

@pytest.mark.parametrize("how", ["content", "mode", "missing", "symlink", "symlink-to-an-equal-file"])
@pytest.mark.parametrize("name", S.FILES)
def test_a_missing_or_different_file_fails(box, name, how):
    f = box.root / name
    if how == "content":
        f.write_bytes(f.read_bytes() + b"\n")
    elif how == "mode":
        f.chmod(0o600)
    else:
        copy = box.tmp / "copy"
        shutil.move(f, copy)
        if how == "symlink":
            f.symlink_to(copy)
        elif how != "missing":      # the target has the right content, mode and owner
            good = f.parent / "equal"
            shutil.copy2(copy, good)
            f.symlink_to(good)
    state, text = box.grade()["rec-keep-install"]
    assert state == "FAIL" and str(f) in text


def test_a_wrong_owner_fails(box):
    state, text = box.grade(STRIH_REC_KEEP_OWNER="%s:daemon" % S._name("-un"))["rec-keep-install"]
    assert state == "FAIL" and all(str(box.root / f) in text for f in S.FILES)
    assert box.grade(STRIH_REC_KEEP_OWNER="root:%s" % S._name("-gn"))["rec-keep-install"][0] == "FAIL"


@pytest.mark.parametrize("part", ["", "usr", "usr/local", "usr/local/lib", "usr/local/lib/camera-box", S.LIBDIR, "etc",
                                  "etc/camera-box"])
@pytest.mark.parametrize("mode", [0o775, 0o757, 0o1777])
def test_a_directory_others_can_write_to_fails(box, part, mode):
    (box.root / part).chmod(mode)
    state, text = box.grade()["rec-keep-install"]
    assert state == "FAIL" and "writable" in text


@pytest.mark.parametrize("part", ["usr/local/lib/camera-box", "etc/camera-box"])
def test_a_symlinked_directory_fails(box, part):
    d = box.root / part
    d.rename(box.tmp / "real")
    d.symlink_to(box.tmp / "real")
    state, text = box.grade()["rec-keep-install"]
    assert state == "FAIL" and "%s is missing or a symlink" % d in text


def test_a_directory_of_another_owner_fails_by_itself(box):
    r = box.bash('STRIH_REC_KEEP_OWNER=daemon:daemon; strih_recordings_keep_unsafe_dirs')
    assert r.returncode == 0 and len(r.stdout.splitlines()) == 8 and "is not daemon's" in r.stdout, (r.stdout, r.stderr)
    assert box.bash("strih_recordings_keep_unsafe_dirs").stdout == ""


@pytest.mark.parametrize("env", [{"FAKE_IMPORT": "fails"}, {"FAKE_IMPORT": ""}, {"FAKE_IMPORT": "okay"},
                                 {"STRIH_REC_KEEP_PYTHON": "/nowhere"}])
def test_a_guard_that_cannot_import_its_client_fails(box, env):
    (box.s / "python").unlink(missing_ok=True)
    state, text = box.grade(**env)["rec-keep-client"]
    assert state == "FAIL" and "python3-websocket" in text
    if "FAKE_IMPORT" in env:
        assert (box.s / "python").read_text() == "-I -B %s import-check\n" % (box.root / S.FILES[1])


def test_a_checkout_that_cannot_be_read_fails(box, monkeypatch):
    monkeypatch.setattr(S, "REPO", box.tmp / "nowhere")
    assert box.kinds()["rec-keep-install"] == "FAIL"


@pytest.mark.parametrize("unit", [S.SVC, S.TMR])
def test_a_drop_in_fails(box, unit):
    d = box.root / "etc/systemd/system" / (unit + ".d")
    d.mkdir()
    (d / "x.conf").write_text("[Service]\n")
    state, text = box.grade()["rec-keep-install"]
    assert state == "FAIL" and "drop-in" in text


# --- the timer ---------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("declared", ["disabled", "enabled"])
@pytest.mark.parametrize("enabled", [False, True])
@pytest.mark.parametrize("active", [False, True])
def test_the_timer_must_be_exactly_in_its_declared_state(box, declared, enabled, active):
    box.fact("STRIH_RECORDINGS_KEEP_TIMER", declared)
    link = box.root / S.WANTS
    link.parent.mkdir(parents=True, exist_ok=True)
    link.unlink(missing_ok=True)
    if enabled:
        link.symlink_to("/etc/systemd/system/" + S.TMR)
    flag = box.s / ("active-" + S.TMR)
    flag.unlink(missing_ok=True)
    if active:
        flag.write_text("")
    want = declared == "enabled"
    assert box.kinds()["rec-keep-timer"] == ("PASS" if enabled == active == want else "FAIL")


@pytest.mark.parametrize("declared", ["disabled", "enabled"])
def test_an_unreadable_timer_state_fails(box, declared):
    box.fact("STRIH_RECORDINGS_KEEP_TIMER", declared)
    for verb in ("is-enabled", "is-active"):
        assert box.kinds(FAKE_FAIL=verb)["rec-keep-timer"] == "FAIL", verb


@pytest.mark.parametrize("verdict", [":", "echo odd", "echo PASS", 'echo "PASS x"; return 1', "return 1"])
def test_a_timer_verdict_that_cannot_be_read_is_one_counted_fail(box, verdict):
    r = box.bash('FAILS=0; ok() { echo "PASS $1"; }; note() { echo "NOTE $1"; }; bad() { echo "FAIL $1"; FAILS=$((FAILS + 1)); }\n'
                 '_strih_rec_keep_timer_verdict() { %s; }\n_strih_rec_keep_grade_timer enabled x; echo "FAILS=$FAILS"' % verdict)
    assert r.returncode == 0 and r.stdout.startswith("FAIL (rec-keep-timer)") and r.stdout.endswith("\nFAILS=1\n"), (r.stdout, r.stderr)


def test_a_service_that_still_runs_fails_with_the_timer_disabled(box):
    box.show(**dict(RAN_OK, ActiveState="activating", SubState="start"))
    assert box.kinds()["rec-keep-timer"] == "FAIL"


# --- the last run ------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("change,want", [
    ({}, "PASS"),
    ({"ExecMainStatus": "3"}, "NOTE"),
    ({"ActiveState": "activating", "SubState": "start"}, "NOTE"),
    ({"ActiveState": "activating", "SubState": "auto-restart"}, "FAIL"),
    ({"ExecMainStartTimestampMonotonic": "0"}, "NOTE"),
    ({"ExecMainStatus": "1", "Result": "exit-code", "ActiveState": "failed"}, "FAIL"),
    ({"ExecMainStatus": "0", "Result": "timeout", "ActiveState": "failed"}, "FAIL"),
    ({"ExecMainStatus": "3", "Result": "timeout"}, "FAIL"),
    ({"ExecMainStatus": "1"}, "FAIL"),
    ({"Result": "start-limit-hit", "ExecMainStartTimestampMonotonic": "0"}, "FAIL"),
    ({"ActiveState": "failed", "ExecMainStartTimestampMonotonic": "0"}, "FAIL"),
    ({"ActiveState": "failed", "SubState": "start", "Result": "resources"}, "FAIL"),
    ({"Result": ""}, "FAIL"),
    ({"ExecMainStatus": ""}, "FAIL"),
    ({"ExecMainStartTimestampMonotonic": ""}, "FAIL"),
    ({"ExecMainStartTimestampMonotonic": "n/a"}, "FAIL"),
    ({"ActiveState": ""}, "FAIL"),
])
def test_the_last_run_is_graded(box, change, want):
    box.fact("STRIH_RECORDINGS_KEEP_TIMER", "enabled")
    assert box.install().returncode == 0
    box.show(**dict(RAN_OK, **change))
    assert box.kinds()["rec-keep-run"] == want


def test_an_unreadable_last_run_fails(box):
    assert box.kinds(FAKE_SHOW_FAIL=S.SVC)["rec-keep-run"] == "FAIL"
    (box.s / ("show-" + S.SVC)).write_text("")
    assert box.kinds()["rec-keep-run"] == "FAIL"


# --- room for the next recording -----------------------------------------------------------------------------------

@pytest.mark.parametrize("change,want", [
    ({"free": str(45 * GB)}, "PASS"),
    ({"free": str(45 * GB - 1)}, "FAIL"),
    ({"need": str(80 * GB), "free": str(80 * GB)}, "PASS"),
    ({"need": str(80 * GB), "free": str(80 * GB - 1)}, "FAIL"),
    ({"need": "0%d" % (80 * GB), "free": "00%d" % (80 * GB)}, "PASS"),            # zero-padded is decimal
    ({"need": "080000000000", "free": "079999999999"}, "FAIL"),
    ({"need": "0%d" % (80 * GB), "free": "00%d" % (80 * GB - 1)}, "FAIL"),
    ({"service_days": "0", "largest_day": "0"}, "PASS"),
    ({"service_days": "08", "largest_day": "0000000000"}, "FAIL"),
    ({"need": ""}, "FAIL"),
    ({"need": "some"}, "FAIL"),
    ({"need": "0"}, "FAIL"),
    ({"overdue": ""}, "FAIL"),
    ({"overdue": "maybe"}, "FAIL"),
    ({"plan": "refused"}, "FAIL"),
    ({"plan": ""}, "FAIL"),
    ({"free": ""}, "FAIL"),
    ({"free": "lots"}, "FAIL"),
    ({"free": "-1"}, "FAIL"),
    ({"free": "99999999999999999999999"}, "FAIL"),
    ({"largest_day": ""}, "FAIL"),
    ({"largest_day": "0"}, "FAIL"),
    ({"service_days": ""}, "FAIL"),
    ({"service_days": "x"}, "FAIL"),
    ({"dir": ""}, "FAIL"),
    ({"keep": "5"}, "FAIL"),
    ({"delete": ""}, "FAIL"),
])
def test_the_free_space_must_hold_the_next_service(box, change, want):
    box.status(**dict(STATUS, **{"after": change.get("free", STATUS["free"]), **change}))
    state, text = box.grade()["rec-keep-space"]
    assert state == want, text


@pytest.mark.parametrize("after,want", [
    (str(45 * GB), "NOTE"), ("0%d" % (45 * GB), "NOTE"), (str(45 * GB - 1), "FAIL"), ("", "FAIL"), ("some", "FAIL")])
def test_room_that_the_next_run_makes_is_a_note(box, after, want):
    box.status(**dict(STATUS, free=str(9 * GB), delete="3", after=after))
    state, text = box.grade()["rec-keep-space"]
    assert state == want, text


# --- overdue deletes --------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("timer", ["disabled", "enabled"])
@pytest.mark.parametrize("keep,change,want,word", [
    ("2", {"service_days": "0", "largest_day": "0"}, "PASS", "nothing"),
    ("2", {"service_days": "2"}, "PASS", "nothing"),
    ("2", {"service_days": "3", "delete": "1"}, "NOTE", "1 recording"),
    ("2", {"service_days": "4", "delete": "17"}, "NOTE", "17 recording"),
    ("2", {"service_days": "2", "delete": "3"}, "NOTE", "3 recording"),     # tests older than the cutoff
    ("2", {"service_days": "5", "delete": "3", "overdue": "yes"}, "FAIL", "overdue"),
    ("2", {"service_days": "5", "delete": "0", "overdue": "yes"}, "FAIL", "overdue"),
    ("2", {"service_days": "40", "delete": "90", "overdue": "yes"}, "FAIL", "overdue"),
    ("5", {"service_days": "7", "delete": "2"}, "NOTE", "2 recording"),
    ("5", {"service_days": "8", "delete": "3", "overdue": "yes"}, "FAIL", "overdue"),
    ("2", {"plan": "refused", "service_days": "0", "largest_day": "0"}, "FAIL", "plan"),
    ("2", {"plan": ""}, "FAIL", "plan"),
    ("2", {"service_days": ""}, "FAIL", "read"),
    ("2", {"service_days": "-1"}, "FAIL", "read"),
    ("2", {"delete": ""}, "FAIL", "read"),
    ("2", {"delete": "some"}, "FAIL", "read"),
    ("2", {"keep": "9", "service_days": "8"}, "FAIL", "keep count"),
])
def test_too_many_service_days_fail_whatever_the_timer_says(box, timer, keep, change, want, word):
    box.fact("STRIH_RECORDINGS_KEEP", keep)
    box.fact("STRIH_RECORDINGS_KEEP_TIMER", timer)
    assert box.install().returncode == 0
    box.status(**dict(STATUS, keep=keep, **{k: v for k, v in change.items() if k != "keep"}))
    if "keep" in change:
        box.status(**dict(STATUS, **change))
    state, text = box.grade()["rec-keep-overdue"]
    assert state == want and word in text, (state, text)


def test_a_failed_partial_or_empty_status_read_fails(box):
    box.status(**STATUS, rc=1)
    state, text = box.grade()["rec-keep-space"]
    assert state == "FAIL" and "the reason" in text
    assert box.kinds()["rec-keep-overdue"] == "FAIL"
    for text in ("", "free=%d" % (500 * GB), "\n".join("%s=%s" % i for i in STATUS.items() if i[0] != "free")):
        box.status(text=text)
        got = box.kinds()
        assert got["rec-keep-space"] == got["rec-keep-overdue"] == "FAIL", text
    box.env["STRIH_REC_KEEP_STATUS_CMD"] = str(box.tmp / "none")
    assert box.kinds()["rec-keep-space"] == "FAIL"


def test_the_real_status_output_is_what_the_grader_reads(box, tmp_path):
    import test_strih_recordings_keep_run_1565 as R
    (tmp_path / "rig").mkdir()
    real = R.Box(tmp_path / "rig")
    out = real.run("--status", now=R.at(12, 1, day=1, month=12)).stdout       # two days after the last service
    box.status(text=re.sub(r"(?m)^free=.*$", "free=%d" % (45 * GB - 1), out))
    rows = box.grade()
    state, text = rows["rec-keep-space"]
    assert state == "FAIL" and str(real.rec) in text
    assert rows["rec-keep-overdue"][0] == "FAIL" and "5 service days" in rows["rec-keep-overdue"][1]
    (real.rec / R.NAMES[0]).unlink()
    box.status(text=re.sub(r"(?m)^free=.*$", "free=%d" % (45 * GB), real.run("--status").stdout))
    rows = box.grade()
    assert rows["rec-keep-space"][0] == "PASS"
    assert rows["rec-keep-overdue"][0] == "NOTE" and "2 recording" in rows["rec-keep-overdue"][1]


def test_another_user_reads_the_status_through_a_bounded_sudo_that_never_asks(box):
    """verify-strih runs as root, the recordings are the operator's: `sudo -n -u USER -- script --status`."""
    del box.env["STRIH_REC_KEEP_STATUS_CMD"]
    log = box.tmp / "called"
    for tool in ("sudo", "timeout"):
        f = box.tmp / "bin" / tool
        f.write_text('#!/bin/sh\necho "%s $*" >> %s\n%s\n' % (tool, log, "exit 1" if tool == "sudo" else 'shift; exec "$@"'))
        f.chmod(0o755)
    rows = box.grade()                     # the user is `operator`, not the one who runs this test
    script = "%s --status" % (box.root / S.FILES[0])
    calls = [x for x in log.read_text().splitlines() if "--status" in x]
    assert calls == ["timeout 30 sudo -n -u operator -- " + script, "sudo -n -u operator -- " + script]
    assert rows["rec-keep-space"][0] == rows["rec-keep-overdue"][0] == "FAIL"


def test_by_default_the_status_is_read_by_the_installed_script_as_the_operator(box):
    del box.env["STRIH_REC_KEEP_STATUS_CMD"]
    f = box.root / S.FILES[0]
    f.write_text("#!/bin/sh\necho \"$(id -un) $*\" >> %s\nexit 1\n" % (box.tmp / "called"))
    r = box.bash('ok() { :; }; bad() { :; }; note() { :; }; strih_box_load "$1" >/dev/null; '
                 'strih_recordings_keep_grade_report "$2" "$3"', box.box, S.REPO, S._name("-un"))
    assert r.returncode == 0, r.stderr
    assert (box.tmp / "called").read_text() == "%s --status\n" % S._name("-un")


# --- a stream box ------------------------------------------------------------------------------------------------

def test_a_clean_stream_box_passes(tmp_path):
    assert Box(tmp_path, box="stream-snv").kinds() == {"rec-keep": "PASS"}


@pytest.mark.parametrize("name", S.FILES)
def test_any_installed_file_fails_on_a_stream_box(tmp_path, name):
    box = Box(tmp_path, box="stream-snv")
    (box.root / name).parent.mkdir(parents=True, exist_ok=True)
    (box.root / name).write_text("x\n")
    state, text = box.grade()["rec-keep"]
    assert state == "FAIL" and name in text


@pytest.mark.parametrize("unit", [S.SVC, S.TMR])
def test_a_unit_systemd_knows_or_cannot_read_fails_on_a_stream_box(tmp_path, unit):
    box = Box(tmp_path, box="stream-pp")
    assert box.kinds(FAKE_SHOW_FAIL=unit) == {"rec-keep": "FAIL"}
    (box.s / ("load-" + unit)).write_text("masked")
    state, text = box.grade()["rec-keep"]
    assert state == "FAIL" and unit in text


def test_unreadable_facts_fail(box):
    r = box.bash('bad() { echo "FAIL $1"; }; strih_box_fact() { return 1; }; strih_recordings_keep_grade_report "$1" operator',
                 S.REPO)
    assert r.returncode == 0 and r.stdout.startswith("FAIL (rec-keep)"), (r.stdout, r.stderr)


# --- cheap, and wired ------------------------------------------------------------------------------------------------

def test_verify_runs_the_grader_once_and_stays_in_its_line_budget():
    v = VERIFY.read_text()
    assert v.count('strih_recordings_keep_grade_report "${HERE}/.." "${STRIH_LX_USER:-newlevel}" || bad "') == 1
    assert len(v.splitlines()) <= 1000


def test_the_status_is_read_once_for_both_rows(box):
    f = box.tmp / "status"
    f.write_text(f.read_text().replace("#!/bin/sh\n", "#!/bin/sh\necho x >> %s\n" % (box.tmp / "reads")))
    assert box.kinds() == GOOD
    assert (box.tmp / "reads").read_text() == "x\n"


def test_nothing_in_the_check_reads_recordings_or_walks_a_tree():
    code = "\n".join(line for line in S.LIB.read_text().splitlines() if not line.lstrip().startswith("#"))
    for word in ("du ", "find ", "sha256sum", "md5sum", "open-check", "--execute"):
        assert word not in code, word
    script = (S.SCRIPTS / "strih-recordings-keep.sh").read_text()
    status = script[script.index("srk_status() {"):script.index("srk_main() {")]
    assert "srk_gates" not in status and "srk_open_check" not in status and "srk_obs_ws" not in status
    assert "-maxdepth 1" in script and script.count("$(du") == 0


# --- the status command on dev1 (scripts/strih-recordings-status.sh), never with a real box ---------------------

STATUS_SH = S.SCRIPTS / "strih-recordings-status.sh"
REPORT = "keep rule: /srv/_REC, keep 2\n  service day 2026-11-29  25.2 GB\n"


def _remote(tmp, out="", rc=0, args=("--box", "strih-pp"), body="", **env):
    """The wrapper with fake `sshpass`, `ssh` and `timeout`, which log how they were called."""
    tools = tmp / "tools"
    tools.mkdir(exist_ok=True)
    (tmp / "out").write_text(out)
    for name, text in (("sshpass", 'echo "sshpass $*" >> "$T/log"; echo "pw=$SSHPASS" >> "$T/log"; shift; exec "$@"'),
                       ("timeout", 'echo "timeout $1 $2 $3" >> "$T/log"; shift 3; exec "$@"'),
                       ("ssh", 'echo "ssh $*" >> "$T/log"; cat > "$T/stdin"; %s\ncat "$T/out"; exit %d' % (body, rc))):
        f = tools / name
        f.write_text("#!/bin/sh\n%s\n" % text)
        f.chmod(0o755)
    full = dict(os.environ, PATH="%s:%s" % (tools, os.environ["PATH"]), T=str(tmp), LINUX_BOX_PW="fake-box-word")
    for k in ("LINUX_BOX_USER", "OBS_FLEET"):
        full.pop(k, None)
    full.update(env)
    (tmp / "log").unlink(missing_ok=True)
    r = subprocess.run(["bash", str(STATUS_SH), *args], env=full, capture_output=True, text=True, timeout=60)
    return r, (tmp / "log").read_text() if (tmp / "log").exists() else ""


def test_the_status_command_shows_the_report_of_the_right_box(tmp_path):
    r, log = _remote(tmp_path, "strih-pp\n" + REPORT + "STATUS OK\n")
    assert r.returncode == 0 and r.stdout.endswith(REPORT + "STATUS OK\n") and "strih-pp" in r.stdout, (r.stdout, r.stderr)
    lines = log.splitlines()
    assert lines[0].startswith("sshpass -e timeout -k 5 40 ssh ") and lines[1] == "pw=fake-box-word"
    ssh = lines[-1]
    for part in ("StrictHostKeyChecking=no", "UserKnownHostsFile=/dev/null", "LogLevel=ERROR", "ConnectTimeout=10",
                 "newlevel@strih-pp.remote.lan"):
        assert part in ssh, ssh
    assert ssh.endswith("hostname -s && exec /%s --report" % S.FILES[0]), ssh
    assert "fake-box-word" not in "\n".join(x for x in lines if not x.startswith("pw="))      # never in argv
    assert (tmp_path / "stdin").read_text() == ""
    assert "--execute" not in STATUS_SH.read_text() and "any-time" not in STATUS_SH.read_text()


def test_the_status_command_shows_a_problem_and_fails(tmp_path):
    r, _ = _remote(tmp_path, "strih-pp\n" + REPORT + "STATUS PROBLEM: overdue\n", rc=1)
    assert r.returncode == 1 and r.stdout.endswith("STATUS PROBLEM: overdue\n") and "OK" not in r.stdout, r.stdout


@pytest.mark.parametrize("out,rc", [
    ("", 255), ("", 124), ("", 137), ("", 5), ("", 0), ("", 1),                          # unreachable, timeout, bad password
    ("strih-pp\n", 127), ("strih-pp\n", 0),                                             # not installed
    ("strih-pp\n" + REPORT, 0), ("strih-pp\n" + REPORT, 1), ("strih-pp\n" + REPORT, 255),        # cut off
    ("strih-pp\n" + REPORT + "STATUS OK\n", 255), ("strih-pp\n" + REPORT + "STATUS OK\n", 1),
    ("strih-pp\n" + REPORT + "STATUS OK", 124), ("strih-pp\n" + REPORT + "STATUS PROBLEM: x\n", 0),
    ("strih-pp\n" + REPORT + "STATUS OK\nmore\n", 0), ("strih-pp\nSTATUS UNKNOWN: no keep count\n", 1),
    ("strih-snv\n" + REPORT + "STATUS OK\n", 0), ("stream-pp\n" + REPORT + "STATUS PROBLEM: x\n", 1),    # another box
    (REPORT + "STATUS OK\n", 0), ("STRIH-PP\n" + REPORT + "STATUS OK\n", 0)])
def test_an_unreachable_wrong_or_incomplete_answer_is_unknown_and_never_ok(tmp_path, out, rc):
    r, _ = _remote(tmp_path, out, rc)
    assert r.returncode == 3, (r.stdout, r.stderr)
    assert "OK" not in r.stdout + r.stderr
    assert r.stdout.splitlines()[-1].startswith("STATUS UNKNOWN: strih-pp"), r.stdout


@pytest.mark.parametrize("args", [(), ("--box",), ("--box", ""), ("--box", "stream-pp"), ("--box", "stream-snv"),
                                  ("--box", "resolume-snv"), ("--box", "imag"), ("--box", "strih-xx"), ("--box", "strih"),
                                  ("--box", "strih-pp", "--execute"), ("strih-pp",), ("--box", "strih-pp;id"),
                                  ("--box", "strih-pp", "--box", "strih-snv"), ("--host", "strih-pp")])
def test_only_one_known_strih_box_is_asked(tmp_path, args):
    r, log = _remote(tmp_path, "strih-pp\nSTATUS OK\n", args=args)
    assert r.returncode == 2 and log == "" and "OK" not in r.stdout, (r.stdout, r.stderr)


def test_the_password_must_come_from_the_environment(tmp_path):
    r, log = _remote(tmp_path, "strih-pp\nSTATUS OK\n", LINUX_BOX_PW="")
    assert r.returncode == 2 and log == "" and "LINUX_BOX_PW" in r.stderr, (r.stdout, r.stderr)


def test_a_hung_box_is_given_up_on(tmp_path):
    r, log = _remote(tmp_path, "strih-snv\nSTATUS OK\n", args=("--box", "strih-snv"), LINUX_BOX_USER="op",
                     body='echo "args $*" > "$T/args"; exit 124')
    assert r.returncode == 3 and "124" in r.stdout and f" op@{STRIH} " in log, (r.stdout, log)
