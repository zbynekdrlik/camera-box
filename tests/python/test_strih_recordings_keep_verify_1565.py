"""issue 1565 part 2: verify-strih item 50, the grade of the keep-last-two rule.

The box is the one the real install writes (test_strih_recordings_keep_setup_1565). `systemctl` is that
fake plus canned `show` answers, and the --status read is either canned text or the REAL script on a
real directory. Every unreadable value must be a FAIL.
"""
import pathlib
import re
import shutil
import sys

import pytest

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import test_strih_recordings_keep_setup_1565 as S  # noqa: E402

VERIFY = S.SCRIPTS / "verify-strih.sh"
GB = 10 ** 9
RAN_OK = {"ActiveState": "inactive", "SubState": "dead", "Result": "success", "ExecMainStatus": "0",
          "ExecMainStartTimestampMonotonic": "123456"}
STATUS = {"dir": "/srv/_REC", "keep": "2", "service_days": "2", "largest_day": str(25 * GB), "plan": "ok",
          "delete": "0", "free": str(133 * GB)}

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


class Box(S.Rig):
    def __init__(self, tmp, **kw):
        super().__init__(tmp, **kw)
        f = tmp / "bin" / "systemctl"
        f.write_text(f.read_text().replace('if a[0] == "is-enabled":', SHOW + 'if a[0] == "is-enabled":', 1))
        self.show(**RAN_OK)
        self.status(**STATUS)
        r = self.install()
        assert r.returncode == 0, r.stderr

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
    assert box.kinds() == GOOD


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
    (box.s / "python").unlink()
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
    ({"free": str(45 * GB)}, "PASS"),                                            # max(45, 25 + 20)
    ({"free": str(45 * GB - 1)}, "FAIL"),
    ({"largest_day": str(60 * GB), "free": str(80 * GB)}, "PASS"),
    ({"largest_day": str(60 * GB), "free": str(80 * GB - 1)}, "FAIL"),
    ({"largest_day": str(25 * GB + 1), "free": str(45 * GB)}, "FAIL"),
    ({"largest_day": str(13 * GB), "free": str(45 * GB)}, "PASS"),               # never below 45 GB
    ({"largest_day": str(13 * GB), "free": str(45 * GB - 1)}, "FAIL"),
    ({"largest_day": str(13 * GB), "free": str(33 * GB)}, "FAIL"),
    ({"service_days": "0", "largest_day": "0", "free": str(45 * GB)}, "PASS"),   # no service day: 45 GB
    ({"service_days": "0", "largest_day": "0", "free": str(45 * GB - 1)}, "FAIL"),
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
    box.status(**dict(STATUS, **change))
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
    ("2", {"service_days": "5", "delete": "3"}, "FAIL", "overdue"),
    ("2", {"service_days": "5", "delete": "0"}, "FAIL", "overdue"),
    ("2", {"service_days": "40", "delete": "90"}, "FAIL", "overdue"),
    ("5", {"service_days": "7", "delete": "2"}, "NOTE", "2 recording"),
    ("5", {"service_days": "8", "delete": "3"}, "FAIL", "overdue"),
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
    out = real.run("--status").stdout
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
