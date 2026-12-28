"""Issue 1372: camera-box's dantesync consumers must grade the dantesync 1.9.0 clock discipline.

WHY: dantesync 1.9.0 (dantesync#117) made `ptp_phase_lock` the default discipline -- the rate comes
from the PTP tick only, phase slew is not used (`phase_slew_enabled=false`), and
`clock_discipline="legacy"` restores the old behaviour. The NTP master (`date_authority=master`)
now lets the fleet date sit up to `date_step_bound_ms` (50) off UTC and then makes a coordinated
fleet step (dantesync#88). Every camera-box consumer still graded the pre-1.9.0 discipline, so
the E2E `[0/8]` gate refused (rc=20, every node `PHASE-SLEW DISABLED`) and verify-strih check 6
failed the master's `(date authority, ...)` journal line against the 2 ms UTC bound.

The fix (main's design, issue 1372 comment 5840555837, Approach 1) is ONE discipline classifier
and ONE date-master verdict, bash in scripts/clock-offset-guard.sh + a python twin in
scripts/dantesync_fleet.py, pinned by ONE shared table
(tests/fixtures/dantesync_clock_discipline_1372.tsv) whose @ rows are /status captured read-only
from the live 1.9.0 fleet. Every consumer calls them; none re-parses.

Tier-0: bash is driven through `subprocess.run(["bash", <file>])` (no cargo).
"""
import importlib.util
import json
import os
import pathlib
import subprocess
import sys
import time

import pytest
# issue 1584: stream-snv's address is read from its fact (the SNV renumber), never typed here.
from snv_facts_1584 import STREAM_SNV  # noqa: E402

_ROOT = pathlib.Path(__file__).resolve().parents[2]
_GUARD = _ROOT / "scripts" / "clock-offset-guard.sh"
_GATE = _ROOT / "scripts" / "dantesync-gate.sh"
_MAINT = _ROOT / "scripts" / "dantesync-maintenance-gate.sh"
_TSV = _ROOT / "tests" / "fixtures" / "dantesync_clock_discipline_1372.tsv"
_STATUS = _ROOT / "tests" / "fixtures" / "dantesync_status_1372"
_CFG = pathlib.Path(__file__).resolve().parent / "fixtures" / "dantesync_config_1372"
_MARGIN_US = 1000
_LIVE_GM = "10.77.9.230"

_spec = importlib.util.spec_from_file_location("dantesync_fleet", _ROOT / "scripts" / "dantesync_fleet.py")
df = importlib.util.module_from_spec(_spec)
sys.modules["dantesync_fleet"] = df
_spec.loader.exec_module(df)

_pspec = importlib.util.spec_from_file_location(
    "dantesync_config_patch", _ROOT / "scripts" / "dantesync_config_patch.py")
dcp = importlib.util.module_from_spec(_pspec)
_pspec.loader.exec_module(dcp)

_CLEAN = ("DANTESYNC_FLEET", "OBS_FLEET", "OBS_FLEET_HOME", "DANTESYNC_AUDIO_GM_HOST",
          "RIG_GRANDMASTER_HOST", "RIG_GRANDMASTER_IP", "DANTESYNC_GATE_GM_ENFORCE",
          "DANTESYNC_GATE_PHASE_SLEW_ENFORCE", "DANTESYNC_NTP_MASTER_NAME",
          "DANTESYNC_DEADBAND_MARGIN_US", "CLOCK_GUARD_BOUND_US", "DANTESYNC_STABILITY_US",
          "DANTESYNC_DATE_MARGIN_US", "DANTESYNC_DATE_MICRO_BOUND_MS", "DANTESYNC_DATE_DAILY_BOUND_MS",
          "DANTESYNC_DATE_NOW_S")
# The table's "now" (DANTESYNC_DATE_NOW_S) for the dantesync 1.12.0 daily-mode rows:
# 2026-09-27T09:30:00Z. Every other row ignores it.
_NOW_S = 1790501400


def _env(**over):
    env = {k: v for k, v in os.environ.items() if k not in _CLEAN}
    env.update(over)
    return env


def _table():
    for line in _TSV.read_text().splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        case, status, klass, date_verdict, unlocked, journal_grade = line.split("\t")
        if status.startswith("@"):
            status = (_ROOT / status[1:]).read_text()
        yield case, status, klass, date_verdict, unlocked, journal_grade


def _rows():
    return [pytest.param(status, klass, date_verdict, unlocked, id=case)
            for case, status, klass, date_verdict, unlocked, _ in _table()]


def _journal_rows():
    """(status, journal_grade): the journal path's date grade of a `(date authority, ..., step bound
    50000us)` line when that node's /status is the row (margin 1000 us, micro bound 5 ms)."""
    return [pytest.param(status, journal_grade, id=case)
            for case, status, _, _, _, journal_grade in _table()]


def _sourced(tmp_path, body, **env):
    """Source clock-offset-guard.sh (its own source-guard defines only the pure functions) and run
    BODY with errexit off, so an rc-returning check can be captured."""
    script = tmp_path / "run.sh"
    script.write_text(f"set -euo pipefail\n. '{_GUARD}'\nset +e\n{body}\n")
    return subprocess.run(["bash", str(script)], capture_output=True, text=True, env=_env(**env))


def _bash_call(tmp_path, fn, status, *args):
    (tmp_path / "status.json").write_text(status)
    extra = " ".join(f"'{a}'" for a in args)
    r = _sourced(tmp_path, f'S="$(cat "{tmp_path / "status.json"}")"\n{fn} "$S" {extra}; echo',
                 DANTESYNC_DATE_NOW_S=str(_NOW_S))
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


# ---------------------------------------------------------------------------------------------
# the ONE classifier + the ONE date-master verdict, bash and python pinned by the same table
# ---------------------------------------------------------------------------------------------

@pytest.mark.parametrize("status,klass,date_verdict,unlocked", _rows())
def test_bash_classifier_matches_the_table(tmp_path, status, klass, date_verdict, unlocked):
    assert _bash_call(tmp_path, "clock_discipline_class", status) == klass


@pytest.mark.parametrize("status,klass,date_verdict,unlocked", _rows())
def test_python_classifier_matches_the_table(status, klass, date_verdict, unlocked):
    assert df.classify_clock_discipline(json.loads(status)) == klass


@pytest.mark.parametrize("status,klass,date_verdict,unlocked", _rows())
def test_bash_date_master_verdict_matches_the_table(tmp_path, status, klass, date_verdict, unlocked):
    assert _bash_call(tmp_path, "date_master_verdict", status, _MARGIN_US) == date_verdict


@pytest.mark.parametrize("status,klass,date_verdict,unlocked", _rows())
def test_python_date_master_verdict_matches_the_table(monkeypatch, status, klass, date_verdict, unlocked):
    monkeypatch.setenv("DANTESYNC_DATE_NOW_S", str(_NOW_S))
    assert df.date_master_verdict(json.loads(status), _MARGIN_US) == date_verdict


@pytest.mark.parametrize("status,klass,date_verdict,unlocked", _rows())
def test_bash_unlocked_helper_matches_the_table(tmp_path, status, klass, date_verdict, unlocked):
    """The named PTP-PHASE UNLOCKED state is part of the ONE classifier module, never re-derived
    from the raw fields by a consumer (review finding on the first GREEN)."""
    assert _bash_call(tmp_path, "clock_discipline_unlocked", status) == unlocked


@pytest.mark.parametrize("status,klass,date_verdict,unlocked", _rows())
def test_python_unlocked_helper_matches_the_table(status, klass, date_verdict, unlocked):
    assert df.clock_discipline_unlocked(json.loads(status)) is (unlocked == "yes")


def test_the_table_covers_every_class_and_verdict():
    rows = [p.values for p in _rows()]
    assert {r[1] for r in rows} == {"PTP_PHASE_LOCK", "LEGACY_SLEW", "LEGACY_NO_SLEW", "UNKNOWN"}
    assert {r[2] for r in rows} == {"none", "ok", "out", "paused", "unknown"}
    assert {r[3] for r in rows} == {"yes", "no"}


def test_the_classifier_lives_in_its_own_lib_sourced_by_the_guard():
    """clock-offset-guard.sh was already ~2000 lines; the issue-1372 group is its own lib, sourced by
    the guard so every consumer that sources the guard gets it unchanged."""
    lib = (_ROOT / "scripts" / "lib" / "dantesync-clock-discipline.sh").read_text()
    guard = _GUARD.read_text()
    for fn in ("clock_discipline_class()", "clock_discipline_unlocked()", "clock_discipline_check()",
               "date_master_verdict()", "date_master_check()", "dantesync_journal_clock_verdict()"):
        assert fn + " {" in lib and fn + " {" not in guard, fn
    assert "lib/dantesync-clock-discipline.sh" in guard


def test_python_twin_accepts_the_raw_json_text_too():
    text = (_STATUS / "stream-slave-1.9.0.json").read_text()
    assert df.classify_clock_discipline(text) == "PTP_PHASE_LOCK"
    assert df.classify_clock_discipline("not json") == "UNKNOWN"
    assert df.date_master_verdict("", _MARGIN_US) == "none"


# ---------------------------------------------------------------------------------------------
# the check line every consumer prints (name + rc)
# ---------------------------------------------------------------------------------------------

@pytest.mark.parametrize("status,rc,needle", [
    (json.dumps({"clock_discipline": "ptp_phase_lock", "ptp_phase_locked": True, "ptp_phase_error_us": 11.2}),
     0, "CLOCK PTP-PHASE-LOCK"),
    (json.dumps({"phase_slew_enabled": True}), 0, "PHASE-SLEW ENABLED"),
    (json.dumps({"phase_slew_enabled": False}), 2, "PHASE-SLEW DISABLED"),
    (json.dumps({"clock_discipline": "legacy", "phase_slew_enabled": False}), 2, "PHASE-SLEW DISABLED"),
    (json.dumps({"clock_discipline": "ptp_phase_lock", "ptp_phase_locked": False}), 2, "PTP-PHASE UNLOCKED"),
    (json.dumps({"clock_discipline": "ptp_phase_lock"}), 3, "CLOCK-DISCIPLINE UNKNOWN"),
    (json.dumps({"mode": "LOCK"}), 3, "PHASE-SLEW UNKNOWN"),
    ("", 3, "CLOCK-DISCIPLINE UNKNOWN"),
])
def test_clock_discipline_check_names_the_state_and_returns_its_rc(tmp_path, status, rc, needle):
    (tmp_path / "s.json").write_text(status)
    r = _sourced(tmp_path, f'clock_discipline_check node "$(cat "{tmp_path / "s.json"}")"; echo "rc=$?"')
    assert r.returncode == 0, r.stderr
    assert needle in r.stdout and f"rc={rc}" in r.stdout, r.stdout


@pytest.mark.parametrize("status,rc,needle", [
    ('{"date_authority":"master","date_offset_error_ms":-25.217,"date_step_bound_ms":50.0}', 0, "DATE MASTER OK"),
    ('{"date_authority":"master","date_offset_error_ms":-60.0,"date_step_bound_ms":50.0}', 2, "DATE MASTER OUT"),
    ('{"date_authority":"master","date_offset_error_ms":null,"date_step_bound_ms":50.0}', 3, "DATE MASTER UNKNOWN"),
])
def test_date_master_check_names_the_verdict(tmp_path, status, rc, needle):
    (tmp_path / "s.json").write_text(status)
    r = _sourced(tmp_path, f'date_master_check strih "$(cat "{tmp_path / "s.json"}")" 1000; echo "rc=$?"')
    assert needle in r.stdout and f"rc={rc}" in r.stdout, r.stdout


def test_date_master_check_is_silent_on_a_non_master(tmp_path):
    (tmp_path / "s.json").write_text((_STATUS / "stream-slave-1.9.0.json").read_text())
    r = _sourced(tmp_path, f'date_master_check stream "$(cat "{tmp_path / "s.json"}")" 1000; echo "rc=$?"')
    assert r.stdout.strip() == "rc=0", r.stdout


def test_date_master_effective_bound(tmp_path):
    master = (_STATUS / "strih-snv-master-1.9.0.json").read_text()
    slave = (_STATUS / "stream-slave-1.9.0.json").read_text()
    assert _bash_call(tmp_path, "date_master_effective_bound_us", master, 2000, 1000) == "51000"
    assert _bash_call(tmp_path, "date_master_effective_bound_us", slave, 2000, 1000) == "2000"


# ---------------------------------------------------------------------------------------------
# dantesync 1.11.0 (PR 121): the master holds the fleet date within ~2-3 ms by 500 us
# micro-corrections, so a master that carries date_correction_falling_behind is graded on the
# micro bound (DANTESYNC_DATE_MICRO_BOUND_MS, default 5) + margin; a 1.9.0/1.10.0 master keeps the
# step-bound grade (issue 1372, main's design comment 5846047309, Approach 1)
# ---------------------------------------------------------------------------------------------

_MICRO = ('{"date_authority":"master","date_offset_error_ms":%s,"date_step_bound_ms":50.0,'
          '"date_correction_falling_behind":%s,"date_micro_paused":%s}')


def test_date_master_effective_bound_on_a_1_11_0_master_is_the_micro_bound(tmp_path):
    master = (_STATUS / "strih-snv-master-1.11.1.json").read_text()
    slave = (_STATUS / "stream-slave-1.11.1.json").read_text()
    assert _bash_call(tmp_path, "date_master_effective_bound_us", master, 2000, 1000) == "6000"
    assert _bash_call(tmp_path, "date_master_effective_bound_us", master, 8000, 1000) == "8000"
    assert _bash_call(tmp_path, "date_master_effective_bound_us", slave, 2000, 1000) == "2000"


@pytest.mark.parametrize("micro_ms,err_ms,want", [
    ("2", "-2.9", "ok"), ("2", "-3.1", "out"), ("1.5", "2.5", "ok"), ("10", "-28.776", "out"),
    ("0", "-0.1", "unknown"), ("-1", "-0.1", "unknown"), ("abc", "-0.1", "unknown"),
    ("", "-5.9", "ok"), ("", "-6.1", "out"),
])
def test_micro_bound_is_the_one_env_knob_on_both_twins(tmp_path, monkeypatch, micro_ms, err_ms, want):
    status = _MICRO % (err_ms, "false", "false")
    (tmp_path / "s.json").write_text(status)
    r = _sourced(tmp_path, f'date_master_verdict "$(cat "{tmp_path / "s.json"}")" 1000; echo',
                 DANTESYNC_DATE_MICRO_BOUND_MS=micro_ms)
    assert r.stdout.strip() == want, r.stdout + r.stderr
    monkeypatch.setenv("DANTESYNC_DATE_MICRO_BOUND_MS", micro_ms)
    assert df.date_master_verdict(json.loads(status), _MARGIN_US) == want


def test_micro_bound_multi_line_env_is_unreadable_on_both_twins(tmp_path, monkeypatch):
    """Review round 1: a line-based grep shape check let `5<newline>abc` through in bash while
    python's fullmatch rejected it."""
    status = _MICRO % ("-0.1", "false", "false")
    (tmp_path / "s.json").write_text(status)
    r = _sourced(tmp_path, f'date_master_verdict "$(cat "{tmp_path / "s.json"}")" 1000; echo',
                 DANTESYNC_DATE_MICRO_BOUND_MS="5\nabc")
    assert r.stdout.strip() == "unknown", r.stdout + r.stderr
    monkeypatch.setenv("DANTESYNC_DATE_MICRO_BOUND_MS", "5\nabc")
    assert df.date_master_verdict(json.loads(status), _MARGIN_US) == "unknown"


def test_an_explicit_empty_micro_bound_argument_is_the_default_on_both_twins(tmp_path):
    """Review round 1: bash `${3:-...}` reads an explicit "" as the default; python must too."""
    status = _MICRO % ("-5.9", "false", "false")
    assert _bash_call(tmp_path, "date_master_verdict", status, _MARGIN_US, "") == "ok"
    assert df.date_master_verdict(json.loads(status), _MARGIN_US, "") == "ok"


def test_micro_bound_never_touches_a_pre_1_11_0_master(tmp_path, monkeypatch):
    status = '{"date_authority":"master","date_offset_error_ms":-28.8,"date_step_bound_ms":50.0}'
    (tmp_path / "s.json").write_text(status)
    r = _sourced(tmp_path, f'date_master_verdict "$(cat "{tmp_path / "s.json"}")" 1000; echo',
                 DANTESYNC_DATE_MICRO_BOUND_MS="abc")
    assert r.stdout.strip() == "ok", r.stdout + r.stderr
    monkeypatch.setenv("DANTESYNC_DATE_MICRO_BOUND_MS", "abc")
    assert df.date_master_verdict(json.loads(status), _MARGIN_US) == "ok"


@pytest.mark.parametrize("err,behind,paused,rc,needles", [
    ("-2.14", "false", "false", 0, ["DATE MASTER OK", "micro bound 5ms"]),
    ("-7.0", "false", "false", 2, ["DATE MASTER OUT", "micro bound 5ms"]),
    ("-3.0", "true", "false", 2, ["DATE MASTER OUT", "date_correction_falling_behind=true"]),
    ("-1.0", "false", "true", 4, ["DATE MASTER PAUSED", "date_micro_paused=true", "no UTC reading"]),
    ("null", "false", "false", 3, ["DATE MASTER UNKNOWN"]),
])
def test_date_master_check_names_the_1_11_0_verdict(tmp_path, err, behind, paused, rc, needles):
    (tmp_path / "s.json").write_text(_MICRO % (err, behind, paused))
    r = _sourced(tmp_path, f'date_master_check strih "$(cat "{tmp_path / "s.json"}")" 1000; echo "rc=$?"')
    assert f"rc={rc}" in r.stdout, r.stdout + r.stderr
    for needle in needles:
        assert needle in r.stdout, r.stdout


def test_date_master_check_keeps_the_step_bound_line_for_a_1_10_0_master(tmp_path):
    (tmp_path / "s.json").write_text(
        '{"date_authority":"master","date_offset_error_ms":-28.8,"date_step_bound_ms":50.0,"date_slew_active":false}')
    r = _sourced(tmp_path, f'date_master_check strih "$(cat "{tmp_path / "s.json"}")" 1000; echo "rc=$?"')
    assert "DATE MASTER OK" in r.stdout and "step bound 50.0ms" in r.stdout and "rc=0" in r.stdout, r.stdout


def test_the_version_pin_is_the_release_this_date_grading_implements():
    body = (_ROOT / "scripts" / "dantesync-version-gate.sh").read_text()
    # 1.19.0 (dantesync#134 fast boot sync) keeps every date field this grading reads; it adds
    # ntp_server_unsynchronized only. 1.20.0 (dantesync#136, the time server + NTP burst on their own
    # threads) changes no /status field. 1.35.25 adds the rig-service contract on /api/status, 1.35.26 a follower's
    # bridge over a PTP outage and the membership refresh: no date field, no step rule. 1.35.27 keeps the board clock in step,
    # 1.35.29 the PTP membership beside a second follower, 2.0.1 the lock on a new grandmaster
    assert 'DANTESYNC_VERSION_PIN="${DANTESYNC_VERSION_PIN:-2.0.1}"' in body


# ---------------------------------------------------------------------------------------------
# the journal path (verify-strih check 6, the verify-imag fallback): the master's
# `(date authority, ...)` line is graded on its own step bound, never the 2 ms UTC bound
# ---------------------------------------------------------------------------------------------

def _journal(*offsets, tail=""):
    lines = []
    for i, off in enumerate(offsets):
        lines.append(f"2026-09-26T08:00:{i * 10:02d}+02:00 strih-snv dantesync[1]: [NTP] offset:{off}{tail}")
    return "\n".join(lines) + "\n"


def _date_line(off_us, bound_us=50000):
    return f"{off_us:+d}us (date authority, fleet line {off_us:+d}us, step bound {bound_us}us)"


def test_journal_step_bound_is_read_from_the_date_authority_line(tmp_path):
    j = _journal(_date_line(-25217), _date_line(-25230))
    assert _bash_call(tmp_path, "date_step_bound_us_from_journal", j) == "50000"
    assert _bash_call(tmp_path, "date_step_bound_us_from_journal", _journal("+228us (threshold:810us, adaptive)")) == ""


@pytest.mark.parametrize("journal,want", [
    (_journal(_date_line(-25217), _date_line(-25230), _date_line(-25240)), "ok"),
    (_journal(_date_line(-49000), _date_line(+50900)), "ok"),
    (_journal(_date_line(-52000), _date_line(-52100), _date_line(-52200)), "drift"),
    (_journal(_date_line(-25217, 20000), _date_line(-25230, 20000)), "drift"),
    (_journal("-25217us (threshold:810us, adaptive)", "-25230us (threshold:810us, adaptive)"), "drift"),
    (_journal("+228us (threshold:810us, adaptive)", "+240us (threshold:810us, adaptive)"), "ok"),
    ("", "absent"),
])
def test_dantesync_journal_clock_verdict(tmp_path, journal, want):
    (tmp_path / "j.log").write_text(journal)
    r = _sourced(tmp_path, f'dantesync_journal_clock_verdict "$(cat "{tmp_path / "j.log"}")" 300 2000 2000 1000')
    assert r.stdout.strip() == want, r.stdout + r.stderr


def test_verify_strih_check_6_grades_the_date_master_through_the_shared_verdict():
    body = (_ROOT / "scripts" / "verify-strih.sh").read_text()
    assert 'dantesync_journal_clock_verdict "$DS_JOURNAL"' in body
    assert 'case "$(dantesync_offset_verdict "$DS_JOURNAL"' not in body


def test_verify_imag_grades_the_discipline_and_the_date_master():
    body = (_ROOT / "scripts" / "verify-imag.sh").read_text()
    assert 'clock_discipline_check imag "$DS_HTTP_STATUS"' in body
    assert 'date_master_effective_bound_us "$DS_HTTP_STATUS"' in body
    assert 'date_master_check imag "$DS_HTTP_STATUS"' in body
    assert 'dantesync_journal_clock_verdict "$DS_JOURNAL"' in body
    assert "phase_slew_check imag" not in body


# ---------------------------------------------------------------------------------------------
# the journal path grades a date master by the capability its OWN /status reports (issue 1372,
# main's design comment 5847562945, part b): a micro-capable 1.11.x master's journal is graded on
# the micro bound + margin and the falling_behind/paused flags; without a readable /status the
# journal keeps the step bound and every printed line names that
# ---------------------------------------------------------------------------------------------

_LIVE_MASTER_1_11 = _STATUS / "strih-snv-master-1.11.1.json"
_LIVE_MASTER_1_9 = _STATUS / "strih-snv-master-1.9.0.json"


@pytest.mark.parametrize("status,journal_grade", _journal_rows())
def test_bash_journal_date_grade_matches_the_table(tmp_path, status, journal_grade):
    (tmp_path / "status.json").write_text(status)
    r = _sourced(tmp_path, f'journal_date_grade_from_step 50000 1000 "$(cat "{tmp_path / "status.json"}")"; echo',
                 DANTESYNC_DATE_NOW_S=str(_NOW_S))
    assert r.stdout.strip() == journal_grade, r.stdout + r.stderr


@pytest.mark.parametrize("status,journal_grade", _journal_rows())
def test_python_journal_date_grade_matches_the_table(monkeypatch, status, journal_grade):
    monkeypatch.setenv("DANTESYNC_DATE_NOW_S", str(_NOW_S))
    assert df.journal_date_grade(50000, _MARGIN_US, json.loads(status)) == journal_grade


def test_the_table_covers_every_journal_grade():
    grades = {p.values[1].split(":")[0] for p in _journal_rows()}
    assert grades == {"micro", "step", "step-unread", "out", "paused", "unknown",
                      "daily", "daily-out", "daily-unknown"}


@pytest.mark.parametrize("step,margin,micro,want", [
    ("0", "1000", "", "none"), ("", "1000", "", "none"), ("abc", "1000", "", "none"),
    ("50000", "", "", "none"), ("50000", "-1", "", "none"), ("50000", "1000", "0", "unknown"),
    ("50000", "1000", "2", "micro:3000"), ("50000", "0", "", "micro:5000"),
    ("50000", "1000", "abc", "unknown"),
    # review round 1: the margin is capped at 15 digits like the step (bash int64 would wrap)
    ("50000", "999999999999999", "", "micro:1000000000004999"), ("50000", "9999999999999999", "", "none"),
])
def test_journal_date_grade_edge_inputs_agree_on_both_twins(tmp_path, step, margin, micro, want):
    master = _LIVE_MASTER_1_11.read_text()
    (tmp_path / "s.json").write_text(master)
    r = _sourced(tmp_path, f'journal_date_grade_from_step "{step}" "{margin}" "$(cat "{tmp_path / "s.json"}")" "{micro}"; echo')
    assert r.stdout.strip() == want, r.stdout + r.stderr
    assert df.journal_date_grade(step, margin, master, micro) == want


def test_journal_date_grade_unreadable_status_and_env_knob_on_both_twins(tmp_path, monkeypatch):
    master = _LIVE_MASTER_1_11.read_text()
    assert df.journal_date_grade(50000, _MARGIN_US, "") == "step-unread:51000"
    assert df.journal_date_grade(50000, _MARGIN_US, "not json") == "step-unread:51000"
    assert _bash_call(tmp_path, "journal_date_grade_from_step 50000 1000", "") == "step-unread:51000"
    monkeypatch.setenv("DANTESYNC_DATE_MICRO_BOUND_MS", "3")
    assert df.journal_date_grade(50000, _MARGIN_US, master) == "micro:4000"
    (tmp_path / "s.json").write_text(master)
    r = _sourced(tmp_path, f'journal_date_grade_from_step 50000 1000 "$(cat "{tmp_path / "s.json"}")"; echo',
                 DANTESYNC_DATE_MICRO_BOUND_MS="3")
    assert r.stdout.strip() == "micro:4000", r.stdout + r.stderr


def _journal_verdict(tmp_path, journal, status=None, **env):
    (tmp_path / "j.log").write_text(journal)
    arg = ""
    if status is not None:
        (tmp_path / "s.json").write_text(status)
        arg = f' "$(cat "{tmp_path / "s.json"}")"'
    r = _sourced(tmp_path, f'dantesync_journal_clock_verdict "$(cat "{tmp_path / "j.log"}")" 300 2000 2000 1000{arg}; echo',
                 **env)
    return r.stdout.strip()


def _micro_status(**edits):
    s = json.loads(_LIVE_MASTER_1_11.read_text())
    s.update(edits)
    return json.dumps(s)


@pytest.mark.parametrize("offsets,status,want", [
    # the 1.9.0 live master error (-28.776 ms): a micro-capable master is OUT of 5 ms + 1 ms ...
    ((-28776, -28780, -28770), "micro", "drift"),
    # ... the same journal WITHOUT a readable /status keeps the step bound (named, below) ...
    ((-28776, -28780, -28770), None, "ok"),
    ((-28776, -28780, -28770), "", "ok"),
    # ... and a readable pre-1.11 master /status keeps it too
    ((-28776, -28780, -28770), "1.9.0", "ok"),
    # a 1.11.x master on its line
    ((-2140, -1900, 471), "micro", "ok"),
    ((-6000, -6000, -6000), "micro", "ok"),
    ((-6001, -6002, -6003), "micro", "drift"),
    # the median decides, the spread is not graded for a date master (a micro step moves every sample)
    ((-5900, 5900, 400), "micro", "ok"),
])
def test_journal_verdict_grades_the_master_on_its_status_capability(tmp_path, offsets, status, want):
    journal = _journal(*(_date_line(o) for o in offsets))
    st = {"micro": _LIVE_MASTER_1_11.read_text(), "1.9.0": _LIVE_MASTER_1_9.read_text()}.get(status, status)
    assert _journal_verdict(tmp_path, journal, st) == want


@pytest.mark.parametrize("edits,want", [
    ({"date_correction_falling_behind": True}, "falling_behind"),
    ({"date_correction_falling_behind": True, "date_micro_paused": True}, "falling_behind"),
    ({"date_micro_paused": True}, "paused"),
    ({"date_micro_paused": None}, "unknown"),
    ({"date_correction_falling_behind": "false"}, "unknown"),
])
def test_journal_verdict_reads_the_falling_behind_and_paused_flags(tmp_path, edits, want):
    journal = _journal(_date_line(-2140), _date_line(-1900), _date_line(471))
    assert _journal_verdict(tmp_path, journal, _micro_status(**edits)) == want


def test_journal_verdict_of_an_ordinary_client_line_ignores_the_status(tmp_path):
    journal = _journal("+228us (threshold:810us, adaptive)", "+240us (threshold:810us, adaptive)")
    assert _journal_verdict(tmp_path, journal, _micro_status(date_correction_falling_behind=True)) == "ok"
    far = _journal("-25217us (threshold:810us, adaptive)", "-25230us (threshold:810us, adaptive)")
    assert _journal_verdict(tmp_path, far, _LIVE_MASTER_1_11.read_text()) == "drift"


def test_journal_micro_bound_is_the_one_env_knob(tmp_path):
    journal = _journal(_date_line(-3500), _date_line(-3600), _date_line(-3550))
    status = _LIVE_MASTER_1_11.read_text()
    assert _journal_verdict(tmp_path, journal, status) == "ok"
    assert _journal_verdict(tmp_path, journal, status, DANTESYNC_DATE_MICRO_BOUND_MS="2") == "drift"


def _journal_note(tmp_path, journal, status=None):
    (tmp_path / "j.log").write_text(journal)
    arg = ""
    if status is not None:
        (tmp_path / "s.json").write_text(status)
        arg = f' "$(cat "{tmp_path / "s.json"}")"'
    r = _sourced(tmp_path, f'dantesync_journal_date_note "$(cat "{tmp_path / "j.log"}")" 1000{arg}; echo')
    return r.stdout.strip()


@pytest.mark.parametrize("status,needles", [
    ("micro", ["micro bound 5ms", "6000us", "median-only", "micro-capable"]),
    (None, ["step bound 50000us", "51000us", "no readable /status"]),
    ("", ["step bound 50000us", "no readable /status"]),
    ("1.9.0", ["step bound 50000us", "51000us", "not a micro-capable"]),
    ("falling", ["date_correction_falling_behind=true"]),
    ("paused", ["date_micro_paused=true"]),
    ("unknown", ["unreadable"]),
])
def test_journal_date_note_names_what_the_master_was_graded_on(tmp_path, status, needles):
    journal = _journal(_date_line(-2140), _date_line(-1900))
    st = {"micro": _LIVE_MASTER_1_11.read_text(), "1.9.0": _LIVE_MASTER_1_9.read_text(),
          "falling": _micro_status(date_correction_falling_behind=True),
          "paused": _micro_status(date_micro_paused=True),
          "unknown": _micro_status(date_micro_paused=None)}.get(status, status)
    note = _journal_note(tmp_path, journal, st)
    for needle in needles:
        assert needle in note, (needle, note)


def test_journal_date_note_and_bound_are_empty_for_an_ordinary_line(tmp_path):
    journal = _journal("+228us (threshold:810us, adaptive)")
    status = _LIVE_MASTER_1_11.read_text()
    assert _journal_note(tmp_path, journal, status) == ""
    (tmp_path / "j.log").write_text(journal)
    r = _sourced(tmp_path, f'dantesync_journal_date_bound_us "$(cat "{tmp_path / "j.log"}")" 1000 "$(cat "{tmp_path / "s.json"}")"; echo')
    assert r.stdout.strip() == "", r.stdout + r.stderr


def test_journal_date_bound_follows_the_status_capability(tmp_path):
    (tmp_path / "j.log").write_text(_journal(_date_line(-2140)))
    (tmp_path / "s.json").write_text(_LIVE_MASTER_1_11.read_text())
    r = _sourced(tmp_path, f'J="$(cat "{tmp_path / "j.log"}")"; S="$(cat "{tmp_path / "s.json"}")"\n'
                           'echo "M=[$(dantesync_journal_date_bound_us "$J" 1000 "$S")]"\n'
                           'echo "U=[$(dantesync_journal_date_bound_us "$J" 1000)]"')
    assert "M=[6000]" in r.stdout and "U=[51000]" in r.stdout, r.stdout + r.stderr


def test_verify_strih_check_6_grades_the_master_journal_by_its_own_status():
    body = (_ROOT / "scripts" / "verify-strih.sh").read_text()
    start = body.index("# 6) dantesync unit ACTIVE")
    check6 = body[start:body.index("# 7) bundle-state :8899.")]
    assert 'DS_CLOCK_STATUS="$(curl -s --max-time 4 http://127.0.0.1:8898/status' in check6
    assert 'dantesync_journal_date_note "$DS_JOURNAL" "$DATE_MASTER_MARGIN_US" "$DS_CLOCK_STATUS"' in check6
    assert '"$DATE_MASTER_MARGIN_US" "$DS_CLOCK_STATUS")" in' in check6
    for arm in ("falling_behind)", "paused)", "unknown)"):
        assert arm in check6, arm


def test_gate_journal_fallback_names_the_step_bound_without_a_status(tmp_path):
    """The gate falls back to the journal only when HTTP /status is unreachable, so its date master
    is graded on the step bound and the line says why."""
    j = tmp_path / "strih-snv.log"
    j.write_text(_journal(_date_line(-25217), _date_line(-25230), _date_line(-25240))
                 + "2026-09-26T08:00:30+02:00 strih-snv dantesync[1]: [PTP] LOCK  Drift: 12ns/s\n")
    args = ["--linux", "strih-snv=10.77.9.202", "--ntp-master", "", "--samples", "1",
            "--min-distinct", "1", "--window-s", "0"]
    code, out, err = _gate(args, DANTESYNC_GATE_LINUX_HTTP_STRIH_SNV="/nonexistent-1372",
                           DANTESYNC_GATE_LINUX_JOURNAL_STRIH_SNV=str(j))
    assert code == 0, out + err
    assert "no readable /status" in out, out


# ---------------------------------------------------------------------------------------------
# the enforced E2E gate (dantesync-gate.sh) on live-captured 1.9.0 /status
# ---------------------------------------------------------------------------------------------

def _fresh(tmp_path, name, src, **edits):
    """A single-read DANTESYNC_GATE_WIN_HTTP_<NAME> fixture: a captured /status with its timestamps
    moved to now (the gate grades freshness against its own `date +%s`), plus EDITS."""
    s = json.loads(src.read_text()) if isinstance(src, pathlib.Path) else dict(src)
    now = int(time.time())
    s["updated_ts"] = now
    if "ntp_updated_ts" in s:
        s["ntp_updated_ts"] = now - 1
        s["ntp_age_s"] = 1
    for k, v in edits.items():
        if k.startswith("drop_"):
            s.pop(k[5:], None)
        else:
            s[k] = v
    p = tmp_path / f"{name}.json"
    p.write_text(json.dumps(s))
    return p


def _gate(args, **env):
    full = {"RIG_GRANDMASTER_IP": _LIVE_GM, "DANTESYNC_GATE_GM_ENFORCE": "1",
            "DANTESYNC_GATE_PHASE_SLEW_ENFORCE": "1"}
    full.update(env)
    r = subprocess.run([str(_GATE), *args], capture_output=True, text=True, cwd=str(_ROOT), env=_env(**full))
    return r.returncode, r.stdout, r.stderr


_STREAM_ONLY = ["--linux", "", "--win-http", f"stream={STREAM_SNV}", "--ntp-master", "",
                "--samples", "1", "--min-distinct", "1", "--window-s", "0"]
_MASTER_ONLY = ["--linux", "", "--win-http", "strih=10.77.9.202", "--ntp-master", "strih",
                "--samples", "1", "--min-distinct", "1", "--window-s", "0"]


def test_gate_passes_the_live_1_9_0_slave_under_enforce(tmp_path):
    p = _fresh(tmp_path, "stream", _STATUS / "stream-slave-1.9.0.json")
    code, out, err = _gate(_STREAM_ONLY, DANTESYNC_GATE_WIN_HTTP_STREAM=str(p))
    assert code == 0, out + err
    assert "CLOCK PTP-PHASE-LOCK" in out and "GATE PASS" in out


def test_gate_passes_the_live_1_9_0_master_on_its_date_bound(tmp_path):
    p = _fresh(tmp_path, "strih", _STATUS / "strih-snv-master-1.9.0.json")
    code, out, err = _gate(_MASTER_ONLY, DANTESYNC_GATE_WIN_HTTP_STRIH=str(p))
    assert code == 0, out + err
    assert "DATE MASTER OK" in out and "CLOCK PTP-PHASE-LOCK" in out


def test_gate_grades_the_date_master_on_date_step_bound_not_the_deadband(tmp_path):
    """Before this fix the master only passed by accident, through the 51 ms deadband widening. A
    master that stops reporting ntp_deadband_us is still graded on its date step bound."""
    p = _fresh(tmp_path, "strih", _STATUS / "strih-snv-master-1.9.0.json",
               drop_ntp_deadband_us=None, drop_ntp_step_threshold_us=None)
    code, out, err = _gate(_MASTER_ONLY, DANTESYNC_GATE_WIN_HTTP_STRIH=str(p))
    assert code == 0, out + err
    assert "DATE MASTER OK" in out


def test_gate_fails_a_date_master_past_its_step_bound(tmp_path):
    p = _fresh(tmp_path, "strih", _STATUS / "strih-snv-master-1.9.0.json",
               ntp_offset_us=-60000, date_offset_error_ms=-60.0)
    code, out, err = _gate(_MASTER_ONLY, DANTESYNC_GATE_WIN_HTTP_STRIH=str(p))
    assert code == 20, out + err
    assert "DATE MASTER OUT" in out


def test_gate_fails_a_date_master_whose_date_is_out_while_its_median_is_in_bound(tmp_path):
    """Isolates the date rc fold: ntp_offset_us stays in the median bound, only
    date_offset_error_ms is past step bound + margin."""
    p = _fresh(tmp_path, "strih", _STATUS / "strih-snv-master-1.9.0.json", date_offset_error_ms=-60.0)
    code, out, err = _gate(_MASTER_ONLY, DANTESYNC_GATE_WIN_HTTP_STRIH=str(p))
    assert code == 20, out + err
    assert "DATE MASTER OUT" in out


@pytest.mark.parametrize("field", ["date_offset_error_ms", "date_step_bound_ms"])
def test_gate_is_incomplete_when_the_date_master_fields_are_unreadable(tmp_path, field):
    """A master with a null date error or step bound is UNKNOWN (11), and its median keeps the
    #1021/#1119 widening instead of failing DRIFT on the bare 2 ms bound (review finding)."""
    p = _fresh(tmp_path, "strih", _STATUS / "strih-snv-master-1.9.0.json", **{field: None})
    code, out, err = _gate(_MASTER_ONLY, DANTESYNC_GATE_WIN_HTTP_STRIH=str(p))
    assert code == 11, out + err
    assert "DATE MASTER UNKNOWN" in out
    assert "DRIFT" not in out


def test_gate_never_grades_the_date_of_a_stale_master(tmp_path):
    p = _fresh(tmp_path, "strih", _STATUS / "strih-snv-master-1.9.0.json",
               ntp_failed=True, date_offset_error_ms=-60.0)
    code, out, err = _gate(_MASTER_ONLY, DANTESYNC_GATE_WIN_HTTP_STRIH=str(p))
    assert code == 11, out + err
    assert "DATE MASTER" not in out


def test_gate_date_margin_is_the_one_shared_knob(tmp_path):
    """DANTESYNC_DATE_MARGIN_US is the ONE date margin every consumer reads (the gate, verify-imag,
    verify-strih); the gate's deadband margin no longer doubles as it."""
    p = _fresh(tmp_path, "strih", _STATUS / "strih-snv-master-1.9.0.json", date_offset_error_ms=-50.5)
    code, out, err = _gate(_MASTER_ONLY, DANTESYNC_GATE_WIN_HTTP_STRIH=str(p))
    assert code == 0, out + err
    code, out, err = _gate(_MASTER_ONLY, DANTESYNC_GATE_WIN_HTTP_STRIH=str(p), DANTESYNC_DATE_MARGIN_US="0")
    assert code == 20, out + err
    assert "DATE MASTER OUT" in out
    for script in ("verify-imag.sh", "verify-strih.sh"):
        body = (_ROOT / "scripts" / script).read_text()
        assert "DATE_MASTER_MARGIN_US" in body and "IMAG_CLOCK_DATE_MARGIN_US" not in body, script


def test_gate_passes_a_1_11_0_master_on_its_micro_bound(tmp_path):
    p = _fresh(tmp_path, "strih", _STATUS / "strih-snv-master-1.11.1.json")
    code, out, err = _gate(_MASTER_ONLY, DANTESYNC_GATE_WIN_HTTP_STRIH=str(p))
    assert code == 0, out + err
    assert "DATE MASTER OK" in out and "micro bound 5ms" in out
    assert "bound 6000us" in out, out


def test_gate_fails_a_1_11_0_master_that_sits_inside_the_old_step_bound(tmp_path):
    """The 1.9.0 live master error (-28.776 ms) passed the 50 ms step bound; a 1.11.0 master holds
    the date to ~2-3 ms, so the same error is a master that stopped correcting."""
    p = _fresh(tmp_path, "strih", _STATUS / "strih-snv-master-1.11.1.json",
               ntp_offset_us=-28776, date_offset_error_ms=-28.776)
    code, out, err = _gate(_MASTER_ONLY, DANTESYNC_GATE_WIN_HTTP_STRIH=str(p))
    assert code == 20, out + err
    assert "DATE MASTER OUT" in out


def test_gate_fails_a_1_11_0_master_falling_behind(tmp_path):
    p = _fresh(tmp_path, "strih", _STATUS / "strih-snv-master-1.11.1.json",
               date_correction_falling_behind=True)
    code, out, err = _gate(_MASTER_ONLY, DANTESYNC_GATE_WIN_HTTP_STRIH=str(p))
    assert code == 20, out + err
    assert "DATE MASTER OUT" in out and "falling_behind" in out


def test_gate_refuses_a_1_11_0_master_whose_micro_corrections_are_paused(tmp_path):
    """Paused is WARN-level in the report consumers but fail-closed in the E2E [0/8] gate: the
    master has no UTC reading, so the fleet date is unverified (INCOMPLETE, 11)."""
    p = _fresh(tmp_path, "strih", _STATUS / "strih-snv-master-1.11.1.json", date_micro_paused=True)
    code, out, err = _gate(_MASTER_ONLY, DANTESYNC_GATE_WIN_HTTP_STRIH=str(p))
    assert code == 11, out + err
    assert "DATE MASTER PAUSED" in out


def test_gate_passes_the_1_11_0_slave(tmp_path):
    p = _fresh(tmp_path, "stream", _STATUS / "stream-slave-1.11.1.json")
    code, out, err = _gate(_STREAM_ONLY, DANTESYNC_GATE_WIN_HTTP_STREAM=str(p))
    assert code == 0, out + err
    assert "DATE MASTER" not in out


def test_verify_imag_reports_a_paused_date_master_as_a_warning():
    body = (_ROOT / "scripts" / "verify-imag.sh").read_text()
    start = body.index('if [ "$rc_date" -eq 4 ]; then')
    branch = body[start:body.index("elif", start)]
    assert 'warn "' in branch and 'fail "' not in branch, branch
    assert "date_micro_paused" in branch


def test_gate_help_documents_the_micro_bound():
    code, out, err = _gate(["--help"])
    assert "DANTESYNC_DATE_MICRO_BOUND_MS" in out + err and "DATE MASTER PAUSED" in out + err


def test_gate_journal_fallback_grades_a_date_master_line_on_its_step_bound(tmp_path):
    """The gate's linux journal FALLBACK (HTTP down) goes through the shared journal verdict too."""
    j = tmp_path / "strih-snv.log"
    j.write_text(_journal(_date_line(-25217), _date_line(-25230), _date_line(-25240))
                 + "2026-09-26T08:00:30+02:00 strih-snv dantesync[1]: [PTP] LOCK  Drift: 12ns/s\n")
    args = ["--linux", "strih-snv=10.77.9.202", "--ntp-master", "", "--samples", "1",
            "--min-distinct", "1", "--window-s", "0"]
    code, out, err = _gate(args, DANTESYNC_GATE_LINUX_HTTP_STRIH_SNV="/nonexistent-1372",
                           DANTESYNC_GATE_LINUX_JOURNAL_STRIH_SNV=str(j))
    assert "NTP OK" in out and "date master step bound 50000us" in out, out + err
    assert code == 0, out + err


def test_gate_fails_a_phase_lock_node_that_is_not_phase_locked_by_name(tmp_path):
    p = _fresh(tmp_path, "stream", _STATUS / "stream-slave-1.9.0.json", ptp_phase_locked=False)
    code, out, err = _gate(_STREAM_ONLY, DANTESYNC_GATE_WIN_HTTP_STREAM=str(p))
    assert code == 20, out + err
    assert "PTP-PHASE UNLOCKED" in out


def test_gate_still_fails_a_legacy_node_without_slew(tmp_path):
    p = _fresh(tmp_path, "stream", _STATUS / "legacy-no-slew-1.8.52.json")
    code, out, err = _gate(_STREAM_ONLY, DANTESYNC_GATE_WIN_HTTP_STREAM=str(p))
    assert code == 20, out + err
    assert "PHASE-SLEW DISABLED" in out


def test_gate_passes_a_legacy_node_with_slew(tmp_path):
    p = _fresh(tmp_path, "stream", _STATUS / "legacy-slew-1.8.52.json")
    code, out, err = _gate(_STREAM_ONLY, DANTESYNC_GATE_WIN_HTTP_STREAM=str(p))
    assert code == 0, out + err
    assert "PHASE-SLEW ENABLED" in out


def test_gate_is_incomplete_on_an_unreadable_discipline(tmp_path):
    p = _fresh(tmp_path, "stream", _STATUS / "stream-slave-1.9.0.json", clock_discipline="foo")
    code, out, err = _gate(_STREAM_ONLY, DANTESYNC_GATE_WIN_HTTP_STREAM=str(p))
    assert code == 11, out + err
    assert "CLOCK-DISCIPLINE UNKNOWN" in out


def test_gate_discipline_check_stays_report_only_without_enforce(tmp_path):
    p = _fresh(tmp_path, "stream", _STATUS / "stream-slave-1.9.0.json", ptp_phase_locked=False)
    code, out, err = _gate(_STREAM_ONLY, DANTESYNC_GATE_WIN_HTTP_STREAM=str(p),
                           DANTESYNC_GATE_PHASE_SLEW_ENFORCE="0")
    assert code == 0, out + err
    assert "PTP-PHASE UNLOCKED" in out


# ---------------------------------------------------------------------------------------------
# dantesync 1.12.0 (PR 123): the NIGHTLY date step. A master in date_correction_mode "daily"
# corrects nothing by day and is graded on its schedule + the daily bound (issue 1372, main's
# design comment 5850538767, Approach 1). The 1.12.0 fixtures are synthesized until the roll.
# ---------------------------------------------------------------------------------------------

_LIVE_MASTER_1_12 = _STATUS / "strih-snv-master-1.12.0.json"
_LIVE_SLAVE_1_12 = _STATUS / "stream-slave-1.12.0.json"


def _daily_status(**edits):
    s = json.loads(_LIVE_MASTER_1_12.read_text())
    s.update(edits)
    return json.dumps(s)


def _utc(epoch):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(epoch))


def test_date_master_effective_bound_on_a_daily_master_is_the_daily_bound(tmp_path):
    master = _LIVE_MASTER_1_12.read_text()
    slave = _LIVE_SLAVE_1_12.read_text()
    assert _bash_call(tmp_path, "date_master_effective_bound_us", master, 2000, 1000) == "3001000"
    assert _bash_call(tmp_path, "date_master_effective_bound_us", master, 5000000, 1000) == "5000000"
    assert _bash_call(tmp_path, "date_master_effective_bound_us", slave, 2000, 1000) == "2000"


def test_the_daily_grading_lives_in_its_own_lib_sourced_by_the_clock_discipline_lib():
    """Review round 1 (structure): the nightly-mode grading is its own lib, so the clock-discipline
    lib does not grow past its size budget with every new dantesync correction mode."""
    daily = (_ROOT / "scripts" / "lib" / "dantesync-date-daily.sh").read_text()
    lib = (_ROOT / "scripts" / "lib" / "dantesync-clock-discipline.sh").read_text()
    for fn in ("date_master_now_s()", "date_master_mode_class()", "_date_daily_next_state()",
               "_date_daily_last_state()", "_date_master_daily_verdict()", "_date_master_daily_check()"):
        assert fn + " {" in daily and fn + " {" not in lib, fn
    assert '/dantesync-date-daily.sh"' in lib
    assert len(lib.splitlines()) < 700 and len(daily.splitlines()) < 400


def test_an_unknown_mode_master_keeps_the_daily_bound_so_its_median_is_not_a_false_drift(tmp_path):
    """Review round 1: a master with an unknown date_correction_mode reads DATE MASTER UNKNOWN, so
    its median (a day's drift, whatever the mode means) must not fall to the 2 ms / #1021 bound."""
    weekly = _daily_status(date_correction_mode="weekly")
    assert _bash_call(tmp_path, "date_master_effective_bound_us", weekly, 2000, 1000) == "3001000"


@pytest.mark.parametrize("daily_ms,err_ms,want,bound", [
    ("", 2999.0, "ok", "3001000"), ("", 3001.5, "out", "3001000"),
    ("2000", 1999.0, "ok", "2001000"), ("2000", 2001.5, "out", "2001000"), ("2.5", 2.4, "ok", "3500"),
    ("0", 1.0, "unknown", "2000"), ("abc", 1.0, "unknown", "2000"), ("-1", 1.0, "unknown", "2000"),
    ("5\nabc", 1.0, "unknown", "2000"),
])
def test_daily_bound_is_the_one_env_knob_on_both_twins(tmp_path, monkeypatch, daily_ms, err_ms, want, bound):
    status = _daily_status(date_offset_error_ms=err_ms)
    (tmp_path / "s.json").write_text(status)
    r = _sourced(tmp_path, f'S="$(cat "{tmp_path / "s.json"}")"\n'
                           'date_master_verdict "$S" 1000; echo; date_master_effective_bound_us "$S" 2000 1000; echo',
                 DANTESYNC_DATE_DAILY_BOUND_MS=daily_ms, DANTESYNC_DATE_NOW_S=str(_NOW_S))
    assert r.stdout.split() == [want, bound], r.stdout + r.stderr
    monkeypatch.setenv("DANTESYNC_DATE_DAILY_BOUND_MS", daily_ms)
    monkeypatch.setenv("DANTESYNC_DATE_NOW_S", str(_NOW_S))
    assert df.date_master_verdict(json.loads(status), _MARGIN_US) == want


@pytest.mark.parametrize("now,want", [
    (str(_NOW_S), "ok"),
    (str(_NOW_S + 86400), "out"),        # a day later: the schedule is past, the last step stale
    (str(_NOW_S - 86400), "out"),        # a day earlier: the next window is too far ahead
    ("abc", "unknown"), ("-5", "unknown"), ("1790501400.5", "unknown"),
])
def test_now_is_the_one_env_seam_on_both_twins(tmp_path, monkeypatch, now, want):
    status = _LIVE_MASTER_1_12.read_text()
    (tmp_path / "s.json").write_text(status)
    r = _sourced(tmp_path, f'date_master_verdict "$(cat "{tmp_path / "s.json"}")" 1000; echo',
                 DANTESYNC_DATE_NOW_S=now)
    assert r.stdout.strip() == want, r.stdout + r.stderr
    monkeypatch.setenv("DANTESYNC_DATE_NOW_S", now)
    assert df.date_master_verdict(json.loads(status), _MARGIN_US) == want


def test_the_pure_daily_decision_never_reads_the_clock(tmp_path, monkeypatch):
    """The design's rule: "now" is an argument of the pure decision, read once by the public
    wrapper. A `date` that fails without -d (bash) and a time.time that raises (python) prove it."""
    status = _LIVE_MASTER_1_12.read_text()
    (tmp_path / "s.json").write_text(status)
    mark = tmp_path / "clock-read"
    # A marker FILE, not stderr: the wrapper silences the clock read's stderr (`date +%s 2>/dev/null`).
    shadow = (f'date() {{ case "$*" in *-d*) command date "$@" ;; *) : > "{mark}"; return 1 ;; esac; }}\n'
              f'S="$(cat "{tmp_path / "s.json"}")"\n')
    r = _sourced(tmp_path, shadow + '_date_master_daily_verdict "$S" 1000 3000 1790501400; echo')
    assert r.stdout.strip() == "ok" and not mark.exists(), r.stdout + r.stderr
    r = _sourced(tmp_path, shadow + 'date_master_verdict "$S" 1000; echo')
    assert mark.exists(), r.stdout + r.stderr   # the wrapper is where the clock is read

    def boom():
        raise AssertionError("the pure daily decision read the clock")
    monkeypatch.setattr(df.time, "time", boom)
    assert df._date_master_daily_verdict(json.loads(status), _MARGIN_US, "3000", _NOW_S) == "ok"


@pytest.mark.parametrize("edits,rc,needles", [
    ({}, 0, ["DATE MASTER OK", "daily mode", "412.5ms off UTC <= daily bound 3000ms + 1000us margin",
             "next nightly window 2026-09-28T02:00:00Z", "last nightly step -1523.4ms at 1790474400"]),
    ({"date_daily_last_step_ts": None, "date_daily_last_step_ms": None}, 0,
     ["DATE MASTER OK", "NOTE: no nightly step seen since the master started"]),
    ({"date_offset_error_ms": 3500.0}, 2, ["DATE MASTER OUT", "3500.0ms off UTC > daily bound 3000ms"]),
    ({"date_daily_next_utc": None}, 2, ["DATE MASTER OUT", "no next nightly window"]),
    ({"date_daily_next_utc": "2026-09-27T02:00:00Z"}, 2,
     ["DATE MASTER OUT", "next nightly window 2026-09-27T02:00:00Z is 27000 s in the past: the nightly scheduler did not advance"]),
    ({"date_daily_next_utc": "2026-09-27T09:10:00Z"}, 2,
     ["DATE MASTER OUT", "next nightly window 2026-09-27T09:10:00Z is open and has not stepped yet"]),
    ({"date_daily_next_utc": "2026-09-29T02:00:00Z"}, 2,
     ["DATE MASTER OUT", "next nightly window 2026-09-29T02:00:00Z is more than 24 h 30 min ahead"]),
    ({"date_daily_last_step_ts": 1790407799}, 2,
     ["DATE MASTER OUT", "last nightly step at 1790407799 is not within the last 26 h"]),
    ({"date_daily_next_utc": "tomorrow"}, 3, ["DATE MASTER UNKNOWN", "date_daily_next_utc"]),
    ({"date_offset_error_ms": None}, 3, ["DATE MASTER UNKNOWN", "date_offset_error_ms"]),
    ({"date_correction_mode": "weekly"}, 3, ["DATE MASTER UNKNOWN", "date_correction_mode=weekly"]),
])
def test_date_master_check_names_the_daily_verdict(tmp_path, edits, rc, needles):
    (tmp_path / "s.json").write_text(_daily_status(**edits))
    r = _sourced(tmp_path, f'date_master_check strih "$(cat "{tmp_path / "s.json"}")" 1000; echo "rc=$?"',
                 DANTESYNC_DATE_NOW_S=str(_NOW_S))
    assert f"rc={rc}" in r.stdout, r.stdout + r.stderr
    for needle in needles:
        assert needle in r.stdout, (needle, r.stdout)


@pytest.mark.parametrize("margin", ["abc", "-1", "1.5", ""])
def test_a_daily_master_with_an_unreadable_margin_is_unknown_and_named(tmp_path, margin):
    """Review round 2: the daily path validates the margin itself (date_master_check hands it
    straight over), names it, and never lets bash arithmetic print errors."""
    status = _LIVE_MASTER_1_12.read_text()
    (tmp_path / "s.json").write_text(status)
    r = _sourced(tmp_path, f'S="$(cat "{tmp_path / "s.json"}")"\n'
                           f'_date_master_daily_verdict "$S" "{margin}" 3000 {_NOW_S}; echo\n'
                           f'date_master_check strih "$S" "{margin}"; echo "rc=$?"',
                 DANTESYNC_DATE_NOW_S=str(_NOW_S))
    lines = r.stdout.splitlines()
    assert lines[0] == "unknown", r.stdout + r.stderr
    assert "DATE MASTER UNKNOWN" in r.stdout and f"margin={margin}us unreadable" in r.stdout, r.stdout
    assert "rc=3" in r.stdout and r.stderr == "", r.stdout + r.stderr
    assert df._date_master_daily_verdict(json.loads(status), margin, "3000", _NOW_S) == "unknown"


@pytest.mark.parametrize("offsets,edits,want", [
    ((1500000, 1500100, 1499900), {}, "ok"),
    ((-3001000, -3001000, -3001000), {}, "ok"),
    ((3001001, 3001002, 3001003), {}, "drift"),
    ((1500000, 1500000, 1500000), {"date_daily_next_utc": None}, "date_out"),
    ((1500000, 1500000, 1500000), {"date_daily_last_step_ts": 1}, "date_out"),
    ((1500000, 1500000, 1500000), {"date_daily_next_utc": "x"}, "unknown"),
])
def test_journal_verdict_grades_a_daily_master_on_its_schedule_and_the_daily_bound(tmp_path, offsets, edits, want):
    journal = _journal(*(_date_line(o) for o in offsets))
    got = _journal_verdict(tmp_path, journal, _daily_status(**edits), DANTESYNC_DATE_NOW_S=str(_NOW_S))
    assert got == want


@pytest.mark.parametrize("edits,needles", [
    ({}, ["daily bound 3000ms", "3001000us", "median-only", "daily"]),
    ({"date_daily_next_utc": None}, ["nightly schedule", "no next nightly window"]),
    ({"date_daily_next_utc": "x"}, ["unreadable", "date_daily_next_utc"]),
    ({"date_correction_mode": "weekly"}, ["date_correction_mode=weekly", "UNKNOWN"]),
])
def test_journal_date_note_names_the_daily_grade(tmp_path, edits, needles):
    (tmp_path / "j.log").write_text(_journal(_date_line(1500000), _date_line(1500100)))
    (tmp_path / "s.json").write_text(_daily_status(**edits))
    r = _sourced(tmp_path, f'dantesync_journal_date_note "$(cat "{tmp_path / "j.log"}")" 1000 '
                           f'"$(cat "{tmp_path / "s.json"}")"; echo', DANTESYNC_DATE_NOW_S=str(_NOW_S))
    for needle in needles:
        assert needle in r.stdout, (needle, r.stdout + r.stderr)


def test_journal_date_note_of_an_unknown_mode_never_calls_it_daily_mode(tmp_path):
    """Review round 1: an unknown date_correction_mode is not the daily mode; its note says so."""
    (tmp_path / "j.log").write_text(_journal(_date_line(1500000)))
    (tmp_path / "s.json").write_text(_daily_status(date_correction_mode="weekly"))
    r = _sourced(tmp_path, f'dantesync_journal_date_note "$(cat "{tmp_path / "j.log"}")" 1000 '
                           f'"$(cat "{tmp_path / "s.json"}")"; echo', DANTESYNC_DATE_NOW_S=str(_NOW_S))
    assert "daily mode" not in r.stdout and "nightly schedule" not in r.stdout, r.stdout


def test_verify_strih_check_6_fails_a_daily_master_whose_schedule_is_dead():
    body = (_ROOT / "scripts" / "verify-strih.sh").read_text()
    check6 = body[body.index("# 6) dantesync unit ACTIVE"):body.index("# 7) bundle-state :8899.")]
    arm = check6[check6.index("date_out)") + len("date_out)"):]
    assert arm.split(";;")[0].strip().startswith("bad "), arm[:200]


def _daily_fresh(tmp_path, **edits):
    now = int(time.time())
    base = {"date_daily_next_utc": _utc(now + 6 * 3600), "date_daily_last_step_ts": now - 7 * 3600}
    base.update(edits)
    return _fresh(tmp_path, "strih", _LIVE_MASTER_1_12, **base)


def test_gate_passes_a_1_12_0_daily_master_on_its_daily_bound(tmp_path):
    code, out, err = _gate(_MASTER_ONLY, DANTESYNC_GATE_WIN_HTTP_STRIH=str(_daily_fresh(tmp_path)))
    assert code == 0, out + err
    assert "DATE MASTER OK" in out and "daily bound 3000ms" in out, out
    assert "bound 3001000us" in out, out


def test_gate_fails_a_daily_master_whose_nightly_window_is_past(tmp_path):
    p = _daily_fresh(tmp_path, date_daily_next_utc=_utc(int(time.time()) - 3600))
    code, out, err = _gate(_MASTER_ONLY, DANTESYNC_GATE_WIN_HTTP_STRIH=str(p))
    assert code == 20, out + err
    assert "DATE MASTER OUT" in out and "next nightly window" in out, out


def test_gate_fails_a_daily_master_whose_last_nightly_step_is_stale(tmp_path):
    p = _daily_fresh(tmp_path, date_daily_last_step_ts=int(time.time()) - 27 * 3600)
    code, out, err = _gate(_MASTER_ONLY, DANTESYNC_GATE_WIN_HTTP_STRIH=str(p))
    assert code == 20, out + err
    assert "DATE MASTER OUT" in out and "last nightly step" in out, out


def test_gate_fails_a_daily_master_past_its_daily_bound(tmp_path):
    p = _daily_fresh(tmp_path, ntp_offset_us=3500000, date_offset_error_ms=3500.0)
    code, out, err = _gate(_MASTER_ONLY, DANTESYNC_GATE_WIN_HTTP_STRIH=str(p))
    assert code == 20, out + err
    assert "DATE MASTER OUT" in out


def test_gate_is_incomplete_on_an_unreadable_nightly_schedule(tmp_path):
    p = _daily_fresh(tmp_path, date_daily_next_utc="tomorrow")
    code, out, err = _gate(_MASTER_ONLY, DANTESYNC_GATE_WIN_HTTP_STRIH=str(p))
    assert code == 11, out + err
    assert "DATE MASTER UNKNOWN" in out


def test_gate_is_incomplete_on_an_unknown_correction_mode(tmp_path):
    """Review round 1: an unknown date_correction_mode is UNKNOWN (11), never a false DRIFT (20) of
    the day's drift on the #1021 widening."""
    p = _daily_fresh(tmp_path, date_correction_mode="weekly")
    code, out, err = _gate(_MASTER_ONLY, DANTESYNC_GATE_WIN_HTTP_STRIH=str(p))
    assert code == 11, out + err
    assert "DATE MASTER UNKNOWN" in out and "DRIFT" not in out, out


def test_gate_names_an_unknown_mode_bound_without_calling_it_daily_mode(tmp_path):
    """Review round 2: the median note of an unknown-mode master says why it took the daily bound."""
    p = _daily_fresh(tmp_path, date_correction_mode="weekly")
    code, out, err = _gate(_MASTER_ONLY, DANTESYNC_GATE_WIN_HTTP_STRIH=str(p))
    assert "date_correction_mode=weekly is unknown" in out, out
    assert "daily mode: the fleet date drifts" not in out, out


def test_gate_is_incomplete_on_an_unreadable_daily_bound(tmp_path):
    """Review round 2: a typo in DANTESYNC_DATE_DAILY_BOUND_MS is UNKNOWN (11), never a false DRIFT
    (20) of a day's drift graded on the bare bound."""
    code, out, err = _gate(_MASTER_ONLY, DANTESYNC_GATE_WIN_HTTP_STRIH=str(_daily_fresh(tmp_path)),
                           DANTESYNC_DATE_DAILY_BOUND_MS="abc")
    assert code == 11, out + err
    assert "DATE MASTER UNKNOWN" in out and "daily bound abcms unreadable" in out, out


def test_gate_passes_the_1_12_0_slave(tmp_path):
    p = _fresh(tmp_path, "stream", _LIVE_SLAVE_1_12)
    code, out, err = _gate(_STREAM_ONLY, DANTESYNC_GATE_WIN_HTTP_STREAM=str(p))
    assert code == 0, out + err
    assert "DATE MASTER" not in out


def test_gate_help_documents_the_daily_mode():
    code, out, err = _gate(["--help"])
    for needle in ("DANTESYNC_DATE_DAILY_BOUND_MS", "DANTESYNC_DATE_NOW_S", "date_correction_mode"):
        assert needle in out + err, needle


# ---------------------------------------------------------------------------------------------
# the maintenance gate (traveling resolume)
# ---------------------------------------------------------------------------------------------

def _maint(tmp_path, status):
    (tmp_path / "s.json").write_text(status)
    script = tmp_path / "m.sh"
    script.write_text(
        f"set -euo pipefail\n. '{_MAINT}'\nset +e\n"
        f'dantesync_maintenance_verdict resolume 1 "dantesync 1.9.0" "$(cat "{tmp_path / "s.json"}")" '
        f'1.9.0 120 2000; echo "rc=$?"\n')
    r = subprocess.run(["bash", str(script)], capture_output=True, text=True, env=_env())
    return r.stdout


def test_maintenance_gate_accepts_the_1_9_0_discipline(tmp_path):
    out = _maint(tmp_path, (_STATUS / "stream-slave-1.9.0.json").read_text())
    assert "clock ptp_phase_lock" in out and "rc=0" in out, out


def test_maintenance_gate_alarms_on_an_unlocked_phase_lock(tmp_path):
    s = json.loads((_STATUS / "stream-slave-1.9.0.json").read_text())
    s["ptp_phase_locked"] = False
    out = _maint(tmp_path, json.dumps(s))
    assert "ptp-phase UNLOCKED" in out and "rc=30" in out, out


# ---------------------------------------------------------------------------------------------
# the canonical config policy: clock_discipline absent-or-ptp_phase_lock, legacy = drift,
# phase_slew no longer a policy
# ---------------------------------------------------------------------------------------------

def _with_env(monkeypatch):
    for k in _CLEAN:
        monkeypatch.delenv(k, raising=False)


@pytest.mark.parametrize("name,role", [("cam1", "video"), ("stream-snv", "video"), ("strih-snv", "ntp-master")])
def test_the_live_configs_still_match_with_their_inert_phase_slew_key(name, role, monkeypatch):
    _with_env(monkeypatch)
    assert df.drift((_CFG / f"{name}.json").read_bytes(), role) == (df.OK, [])


@pytest.mark.parametrize("role", ["video", "audio", "ntp-master"])
def test_the_template_asserts_clock_discipline_not_phase_slew(role, monkeypatch):
    _with_env(monkeypatch)
    base = json.loads((_CFG / "strih-snv.json").read_text()) if role == "ntp-master" \
        else json.loads((_CFG / "stream-snv.json").read_text())
    if role == "audio":
        base["system"]["gm_allowlist"] = [df.role_gm_host("audio"), df.audio_gm_standby()]
    del base["system"]["phase_slew"]
    assert df.drift(json.dumps(base).encode(), role) == (df.OK, [])
    base["system"]["clock_discipline"] = "ptp_phase_lock"
    assert df.drift(json.dumps(base).encode(), role) == (df.OK, [])
    base["system"]["phase_slew"] = {"enabled": False}
    assert df.drift(json.dumps(base).encode(), role) == (df.OK, [])
    base["system"]["clock_discipline"] = "legacy"
    verdict, diffs = df.drift(json.dumps(base).encode(), role)
    assert verdict == df.DRIFT
    assert diffs == ['system.clock_discipline: "legacy" (canonical "ptp_phase_lock")']


# ---------------------------------------------------------------------------------------------
# the config patcher and the provisioning writers stop asserting phase_slew for 1.9.0
# ---------------------------------------------------------------------------------------------

def test_ignore_rule_takes_only_true(monkeypatch):
    _with_env(monkeypatch)
    with pytest.raises(ValueError):
        df.drift(b'{"system": {"phase_slew": {"enabled": true}}}', "video",
                 {"video": {"system": {"phase_slew": {"$ignore": False}}}})


def test_patcher_writes_the_1_9_0_discipline_and_leaves_phase_slew_alone():
    out = json.loads(dcp.patch_config(json.dumps({"ntp_server": "strih.lan"})))
    assert out["system"] == {"clock_discipline": "ptp_phase_lock"}
    legacy = json.loads(dcp.patch_config(json.dumps({"system": {"clock_discipline": "legacy",
                                                                "phase_slew": {"enabled": False}}})))
    assert legacy["system"]["clock_discipline"] == "ptp_phase_lock"
    assert legacy["system"]["phase_slew"] == {"enabled": False}


def test_patcher_legacy_mode_keeps_the_old_phase_slew_flip():
    out = json.loads(dcp.patch_config(json.dumps({}), legacy_phase_slew=True))
    assert out["system"] == {"phase_slew": {"enabled": True}}


@pytest.mark.parametrize("script", ["setup-device.sh", "setup-imag.sh"])
def test_provisioning_writes_the_1_9_0_discipline_not_phase_slew(script):
    body = (_ROOT / "scripts" / script).read_text()
    start = body.index("cat > /etc/dsync/config.json <<DANTECFGEOF")
    block = body[start:body.index("\nDANTECFGEOF\n", start)]
    assert '"clock_discipline": "ptp_phase_lock"' in block
    assert "phase_slew" not in block


# ---------------------------------------------------------------------------------------------
# dantesync 1.15.0 (dantesync issue 126): `holding` is a FOLLOWER. A follower whose master went
# silent keeps the adopted fleet date and reports date_authority "holding" +
# date_authority_hold_age_s. Every grader branches on == "master" only, so it already reads as a
# follower (main's design, issue comment 5908602207); these pin it, so a later edit can never make
# it a master or an error. The table rows above drive both twins; the tests below cover the
# consumers that do not read the table.
# ---------------------------------------------------------------------------------------------

_HOLDING_1_15 = _STATUS / "stream-slave-holding-1.15.0.json"


def test_the_holding_fixture_is_the_1_12_follower_plus_the_1_15_fields():
    holding = json.loads(_HOLDING_1_15.read_text())
    follower = json.loads(_LIVE_SLAVE_1_12.read_text())
    assert holding["date_authority"] == "holding" and holding["date_authority_hold_age_s"] == 42
    assert holding["date_offset_restored"] is False and holding["date_step_trigger_last"] == ""
    new = {"date_authority", "date_authority_hold_age_s", "date_offset_restored", "date_step_trigger_last"}
    assert {k: v for k, v in holding.items() if k not in new} == \
        {k: v for k, v in follower.items() if k != "date_authority"}
    rows = {case: (status, date_verdict, journal_grade)
            for case, status, _, date_verdict, _, journal_grade in _table()}
    status, date_verdict, journal_grade = rows["live_slave_holding_1_15_0"]
    assert json.loads(status)["date_authority"] == "holding"
    assert (date_verdict, journal_grade) == ("none", "step:51000")


def test_date_master_check_and_bound_treat_a_holding_follower_as_a_follower(tmp_path):
    (tmp_path / "s.json").write_text(_HOLDING_1_15.read_text())
    r = _sourced(tmp_path, f'date_master_check stream "$(cat "{tmp_path / "s.json"}")" 1000; echo "rc=$?"')
    assert r.stdout.strip() == "rc=0", r.stdout
    assert _bash_call(tmp_path, "date_authority_from_pipe_json", _HOLDING_1_15.read_text()) == "holding"
    assert _bash_call(tmp_path, "date_master_effective_bound_us", _HOLDING_1_15.read_text(), 2000, 1000) == "2000"


def test_gate_passes_the_1_15_0_holding_follower(tmp_path):
    p = _fresh(tmp_path, "stream", _HOLDING_1_15)
    code, out, err = _gate(_STREAM_ONLY, DANTESYNC_GATE_WIN_HTTP_STREAM=str(p))
    assert code == 0, out + err
    assert "CLOCK PTP-PHASE-LOCK" in out and "GATE PASS" in out
    assert "DATE MASTER" not in out, out


def test_the_clock_alert_decision_grades_a_holding_follower_like_a_follower():
    spec = importlib.util.spec_from_file_location("dantesync_clock_decision",
                                                  _ROOT / "scripts" / "dantesync_clock_decision.py")
    dcd = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(dcd)
    follower = _LIVE_SLAVE_1_12.read_text()
    now = json.loads(follower)["updated_ts"]
    got = dcd.analyze(_HOLDING_1_15.read_text(), 1, _LIVE_GM, now=now, freshness_s=60)
    assert got == dcd.analyze(follower, 1, _LIVE_GM, now=now, freshness_s=60)
    assert got["verdict"] == dcd.V_OK, got
