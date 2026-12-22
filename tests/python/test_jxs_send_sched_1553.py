"""Issue 1553, the line "OBS boxes grant RLIMIT_NICE, JXS sender priority + send slice (vstack#45)".

The strih's JPEG XS program sender (`jxs-send`, one packet thread) waited ~4.9 ms of every frame on the run
queue (vstack#45). vstack v0.1.27+ / obs v0.4.72+ (obs#124) take `send_nice`, `send_slice_100us`,
`send_fifo_prio` from jxs-output.json. camera-box:
- two box facts on the strih role, the same on SNV and PP: STRIH_JXS_SEND_NICE=-5, STRIH_JXS_SEND_SLICE_100US=3
  (`none` on the stream role);
- setup-strih step 6 writes them (+ send_fifo_prio 0: issue 1357, rtprio stays off), the RLIMIT_NICE grant
  /etc/security/limits.d/95-<box>-jxs-send-nice.conf, and raises the RUNNING user manager with prlimit;
- verify item 49 grades the file, the grant, and the LIVE counter (owner 8.12.2026): the running OBS's RLIMIT_NICE
  and the running jxs-send thread's prio / policy / se.slice in /proc.
The knob names are obs v0.4.82's (jxs-output.cpp PROP_SEND_*, read at the pinned tag 9.12.2026)."""
import json
import os
import stat
import subprocess
from pathlib import Path

import pytest
# issue 1584: stream-snv's address is read from its fact (the SNV renumber), never typed here.
from snv_facts_1584 import STREAM_SNV  # noqa: E402

REPO = Path(__file__).resolve().parent.parent.parent
SCRIPTS = REPO / "scripts"
BOXES = SCRIPTS / "strih-boxes"
PROVISION = SCRIPTS / "lib" / "strih-provision.sh"
BASELINE = SCRIPTS / "lib" / "obs-box-baseline.sh"
SCHED = SCRIPTS / "lib" / "strih-jxs-send-sched.sh"
USER = subprocess.run(["id", "-un"], capture_output=True, text=True).stdout.strip()
GROUP = subprocess.run(["id", "-gn"], capture_output=True, text=True).stdout.strip()


def _fact(box, key):
    for line in (BOXES / f"{box}.env").read_text().splitlines():
        if line.startswith(key + "="):
            return line.split("=", 1)[1]
    raise KeyError(key)


def _bash(body, *args, env=None, baseline=False):
    pre = "set -euo pipefail\n" + f'. "{PROVISION}"\n'
    if baseline:
        pre += f'fail() {{ echo "FAIL: $*" >&2; exit 1; }}\n. "{BASELINE}"\n'
    e = dict(os.environ)
    e.update(env or {})
    return subprocess.run(["bash", "-c", pre + body, "harness", *map(str, args)], capture_output=True, text=True,
                          cwd=str(REPO), env=e, timeout=120)


# --- the facts -----------------------------------------------------------------------------------------------

def test_both_strihs_declare_the_same_sender_scheduling_and_the_streams_none():
    for box in ("strih-snv", "strih-pp"):
        assert (_fact(box, "STRIH_JXS_SEND_NICE"), _fact(box, "STRIH_JXS_SEND_SLICE_100US")) == ("-5", "3"), box
    for box in ("stream-snv", "stream-pp"):
        assert (_fact(box, "STRIH_JXS_SEND_NICE"), _fact(box, "STRIH_JXS_SEND_SLICE_100US")) == ("none", "none")


@pytest.mark.parametrize("nice, sl, role, ok", [
    ("-5", "3", "strih", True), ("0", "0", "strih", True), ("-20", "255", "strih", True), ("19", "1", "strih", True),
    ("none", "none", "stream", True),
    ("-21", "3", "strih", False), ("20", "3", "strih", False), ("-5", "256", "strih", False),
    ("-05", "3", "strih", False), ("-5", "03", "strih", False), ("five", "3", "strih", False),
    ("٥", "3", "strih", False), ("none", "3", "strih", False), ("-5", "none", "strih", False),
    ("-5", "3", "stream", False), ("none", "0", "stream", False),
])
def test_the_validator(nice, sl, role, ok):
    r = _bash('strih_box_jxs_send_facts_ok "$1" "$2" "$3" "p: "', nice, sl, role)
    assert (r.returncode == 0) == ok, (nice, sl, role, r.stderr)
    if not ok:
        assert r.stderr.startswith("p: STRIH_JXS_SEND_"), r.stderr


def test_a_fact_file_with_a_bad_value_refuses_to_load(tmp_path):
    d = tmp_path / "boxes"
    d.mkdir()
    for f in BOXES.glob("*.env"):
        (d / f.name).write_text(f.read_text())
    t = (d / "strih-snv.env").read_text()
    assert t.count("STRIH_JXS_SEND_NICE=-5\n") == 1
    (d / "strih-snv.env").write_text(t.replace("STRIH_JXS_SEND_NICE=-5\n", "STRIH_JXS_SEND_NICE=-30\n"))
    r = _bash('strih_box_load strih-snv', env={"STRIH_BOXES_DIR": str(d)})
    assert r.returncode != 0 and "STRIH_JXS_SEND_NICE '-30'" in r.stderr, r.stderr


# --- the grant ------------------------------------------------------------------------------------------------

def test_the_grant_text_is_soft_and_hard_and_only_for_a_negative_nice():
    r = _bash('strih_jxs_send_nice_grant_text newlevel -5')
    assert r.stdout.splitlines()[-1] == "newlevel   -   nice   -5", r.stdout
    assert "issue 1357" in r.stdout and "rtprio" not in r.stdout.splitlines()[-1]
    for nice in ("0", "3", "none", ""):
        assert _bash('strih_jxs_send_nice_grant_text newlevel "$1"', nice).stdout == "", nice


def _fakes(tmp_path, have="0 0", pid="4242", prlimit_rc=0):
    """A fake id / systemctl / prlimit on PATH: logs every prlimit call, answers MainPID PID and the limit HAVE."""
    b = tmp_path / "fakebin"
    b.mkdir(exist_ok=True)
    log = tmp_path / "prlimit.log"
    (b / "systemctl").write_text(f'#!/bin/bash\n[ "$*" = "show -p MainPID --value user@1000.service" ] && echo {pid}\n')
    (b / "id").write_text('#!/bin/bash\n[ "$1" = -u ] && echo 1000\n')
    (b / "prlimit").write_text(f'#!/bin/bash\necho "$*" >> {log}\ncase "$*" in *--output*) echo "   {have}" ;; '
                               f'*) exit {prlimit_rc} ;; esac\n')
    for f in b.iterdir():
        f.chmod(0o755)
    # the grant is root:root on a box; a non-root test writes it as its own user through the same writer
    return {"PATH": f"{b}:{os.environ['PATH']}", "STRIH_JXS_LIMITS_DIR": str(tmp_path / "limits.d"),
            "STRIH_JXS_GRANT_OWNER": f"{USER}:{GROUP}"}, log


def _apply(tmp_path, box="strih-snv", **kw):
    env, log = _fakes(tmp_path, **kw)
    r = _bash('strih_box_load "$1" >/dev/null\nstrih_jxs_send_nice_grant_apply "$2"', box, "newlevel", env=env,
              baseline=True)
    return r, tmp_path / "limits.d" / f"95-{box}-jxs-send-nice.conf", log


def test_step6_writes_the_grant_and_raises_the_running_user_manager(tmp_path):
    r, f, log = _apply(tmp_path)
    assert r.returncode == 0, r.stderr
    assert f.read_text().splitlines()[-1] == "newlevel   -   nice   -5"
    assert stat.S_IMODE(f.stat().st_mode) == 0o644
    assert "written" in r.stdout, r.stdout
    calls = log.read_text().splitlines()
    assert calls == ["--pid 4242 --nice --noheadings --output SOFT,HARD", "--pid 4242 --nice=25:25"], calls
    assert "raised user@1000.service (pid 4242) RLIMIT_NICE" in r.stdout and "next start" in r.stdout
    # a re-run: the file is unchanged and a manager that already holds it is never touched again
    log.unlink()
    r, f, log = _apply(tmp_path, have="25 25")
    assert "unchanged" in r.stdout and "already holds RLIMIT_NICE 25/25" in r.stdout, r.stdout
    assert log.read_text().splitlines() == ["--pid 4242 --nice --noheadings --output SOFT,HARD"]


@pytest.mark.parametrize("have", ["40 40", "unlimited unlimited", "25 unlimited"])
def test_a_manager_at_or_above_the_grant_is_never_touched(tmp_path, have):
    r, _, log = _apply(tmp_path, have=have)
    assert r.returncode == 0 and "already holds" in r.stdout, r.stdout
    assert not any("--nice=" in c for c in log.read_text().splitlines())


@pytest.mark.parametrize("have, raise_to", [("0 40", "25:40"), ("0 unlimited", "25:unlimited"), ("0 0", "25:25"),
                                            ("garbage", "25:25")])
def test_a_raise_lifts_the_soft_limit_and_never_lowers_the_hard_one(tmp_path, have, raise_to):
    r, _, log = _apply(tmp_path, have=have)
    assert r.returncode == 0 and f"-> {raise_to}" in r.stdout, r.stdout
    assert log.read_text().splitlines()[-1] == f"--pid 4242 --nice={raise_to}"


def test_a_refused_raise_is_a_warning_and_the_file_still_lands(tmp_path):
    r, f, _ = _apply(tmp_path, prlimit_rc=1)
    assert r.returncode == 0 and "WARN: could not raise" in r.stdout and f.exists(), r.stdout


def test_no_running_manager_is_a_note(tmp_path):
    r, f, log = _apply(tmp_path, pid="0")
    assert r.returncode == 0 and f.exists() and "runs no manager now" in r.stdout, r.stdout
    assert not log.exists()


def test_the_stream_box_gets_the_obs_thread_grant_1637(tmp_path):
    # issue 1637: obs v0.4.91+ runs its Dante / JPEG XS / graphics / encoder threads at nice -5 on EVERY OBS box;
    # the stream role (STRIH_JXS_SEND_NICE none) used to get no grant and lose ours, so stream-snv refused them all.
    (tmp_path / "limits.d").mkdir()
    other = tmp_path / "limits.d" / "90-other.conf"
    other.write_text("y\n")
    for box in ("stream-snv", "stream-pp"):
        r, f, log = _apply(tmp_path, box=box)
        assert r.returncode == 0, r.stderr
        assert f.read_text().splitlines()[-1] == "newlevel   -   nice   -5", (box, r.stdout)
        assert log.read_text().splitlines()[-1] == "--pid 4242 --nice=25:25", box
        log.unlink()
    assert other.read_text() == "y\n"


@pytest.mark.parametrize("send, want", [("-5", "-5"), ("none", "-5"), ("0", "-5"), ("3", "-5"), ("-10", "-10"),
                                        ("-4", "-5"), ("", "-5")])
def test_the_grant_is_the_lower_of_the_obs_thread_nice_and_the_sender_nice_1637(send, want):
    assert _bash('strih_obs_nice_grant_nice "$1"', send).stdout.strip() == want, send
    assert _bash('printf %s "$STRIH_OBS_THREAD_NICE"').stdout == "-5"


def test_the_grant_text_names_the_obs_threads_1637():
    t = _bash('strih_jxs_send_nice_grant_text newlevel -5').stdout
    assert "issue 1637" in t and "thread_nice" in t and "encoder_nice" in t, t


# --- the output file ------------------------------------------------------------------------------------------

def test_the_render_writes_the_send_keys_and_fifo_stays_off(tmp_path):
    f = tmp_path / "jxs-output.json"
    f.write_text('{"send_fifo_prio": 50, "jxs_pace_mbps": 0}')
    out = json.loads(_bash(f'strih_jxs_output_render "$1" {STREAM_SNV}:7100 100 "" "" 800 64 -5 3', f).stdout)
    assert (out["send_nice"], out["send_slice_100us"], out["send_fifo_prio"]) == (-5, 3, 0), out
    # without the facts (the stream role, an old caller) the keys stay as they are; disable never writes them
    out = json.loads(_bash(f'strih_jxs_output_render "$1" {STREAM_SNV}:7100 100', f).stdout)
    assert "send_nice" not in out and out["send_fifo_prio"] == 50
    out = json.loads(_bash('strih_jxs_output_render "$1" none 0 disable "" "" "" -5 3', f).stdout)
    assert "send_nice" not in out and out["send_fifo_prio"] == 50


# --- the verify rows over a fake /proc -------------------------------------------------------------------------

def _proc(tmp_path, nice_limit=25, threads=((7001, "jxs-send", 0, 115, 300000), (7002, "jxs-feed", 0, 120, 2800000))):
    p = tmp_path / "proc" / "555"
    (p / "task").mkdir(parents=True)
    (p / "limits").write_text("Limit                     Soft Limit           Hard Limit           Units     \n"
                              f"Max nice priority         {nice_limit}                   {nice_limit}                    \n")
    for tid, comm, pol, prio, sl in threads:
        t = p / "task" / str(tid)
        t.mkdir()
        (t / "comm").write_text(comm + "\n")
        (t / "sched").write_text(f"{comm} ({tid}, #threads: 30)\n" + "-" * 60 + "\n"
                                 f"policy                                       :                    {pol}\n"
                                 f"prio                                         :                  {prio}\n"
                                 f"se.slice                                     :              {sl}\n")
    return tmp_path / "proc"


def _rows(tmp_path, file_keys=(-5, 3, 0), grant=True, proc=None, pid="555", fn="strih_jxs_send_sched_rows",
          box="strih-snv"):
    f = tmp_path / "jxs-output.json"
    d = {"enabled": True, "jxs_target": f"{STREAM_SNV}:7100", "jxs_stream_id": 100}
    if file_keys is not None:
        d.update(zip(("send_nice", "send_slice_100us", "send_fifo_prio"), file_keys))
    f.write_text(json.dumps(d))
    lim = tmp_path / "limits.d"
    lim.mkdir(exist_ok=True)
    g = lim / f"95-{box}-jxs-send-nice.conf"
    if grant:
        g.write_text(_bash('strih_jxs_send_nice_grant_text newlevel -5').stdout)
    env = {"STRIH_JXS_LIMITS_DIR": str(lim), "STRIH_JXS_PROC": str(proc or _proc(tmp_path)),
           "STRIH_JXS_OBS_PID": pid}
    r = _bash('ok() { echo "PASS $1"; }\nbad() { echo "FAIL $1"; }\nnote() { echo "NOTE $1"; }\n'
              f'strih_box_load {box} >/dev/null\n{fn} "$1" newlevel\necho DONE', f, env=env)
    assert r.returncode == 0 and r.stdout.rstrip().endswith("DONE"), (r.stdout, r.stderr)
    assert "unbound variable" not in r.stderr, r.stderr
    return [ln for ln in r.stdout.splitlines() if ln != "DONE"]


def test_a_provisioned_strih_with_the_live_sender_at_its_scheduling_passes(tmp_path):
    rows = _rows(tmp_path)
    assert [r.split(" ", 2)[:2] for r in rows] == [["PASS", "(jxs-send-sched)"], ["PASS", "(jxs-send-live)"]], rows
    assert "1 running jxs-send thread(s) at nice -5, EEVDF slice 300 us, SCHED_OTHER" in rows[1]


@pytest.mark.parametrize("keys, why", [(None, "'- - -'"), ((-5, 3, 50), "'-5 3 50'"), ((0, 3, 0), "'0 3 0'"),
                                       ((-5, 0, 0), "'-5 0 0'")])
def test_the_file_row_fails_a_missing_or_other_value(tmp_path, keys, why):
    rows = _rows(tmp_path, file_keys=keys)
    assert rows[0].startswith("FAIL (jxs-send-sched)") and why in rows[0], rows


# --- issue 1637: the grant + the running OBS's RLIMIT_NICE on EVERY role ----------------------------------------

def _nice_rows(tmp_path, box, **kw):
    return _rows(tmp_path, fn="strih_obs_nice_rows", box=box, **kw)


@pytest.mark.parametrize("box", ["strih-snv", "stream-snv", "strih-pp", "stream-pp"])
def test_a_granted_box_with_obs_at_its_limit_passes_1637(tmp_path, box):
    rows = _nice_rows(tmp_path, box)
    assert [r.split(" ", 2)[:2] for r in rows] == [["PASS", "(obs-nice-grant)"], ["PASS", "(obs-nice-live)"]], rows
    assert "nice -5" in rows[0] and "RLIMIT_NICE 25" in rows[1], rows


@pytest.mark.parametrize("box", ["strih-snv", "stream-snv"])
def test_a_missing_grant_fails_1637(tmp_path, box):
    rows = _nice_rows(tmp_path, box, grant=False)
    assert rows[0].startswith("FAIL (obs-nice-grant)") and "missing or differs" in rows[0], rows


def test_an_unlimited_obs_limit_passes_the_live_row(tmp_path):
    rows = _nice_rows(tmp_path, "stream-snv", proc=_proc(tmp_path, nice_limit="unlimited"))
    assert rows[-1].startswith("PASS (obs-nice-live)") and not any(r.startswith("FAIL") for r in rows), rows


def test_no_obs_is_a_note_for_the_limit_1637(tmp_path):
    rows = _nice_rows(tmp_path, "stream-snv", pid="")
    assert rows[-1].startswith("NOTE (obs-nice-live) no obs process"), rows


def test_item_49_grades_the_obs_nice_on_every_role_1637():
    v = (SCRIPTS / "verify-strih.sh").read_text()
    assert v.count('strih_obs_nice_rows "$USER_HOME"') == 1
    line = next(ln for ln in v.splitlines() if 'strih_obs_nice_rows "$USER_HOME"' in ln)
    assert "# 49)" in line and not line.lstrip().startswith(("if", "[")), line


def test_a_grant_with_the_right_text_but_another_mode_is_rewritten(tmp_path):
    _, f, _ = _apply(tmp_path)
    f.chmod(0o600)
    r, f, _ = _apply(tmp_path, have="25 25")
    assert "written" in r.stdout and stat.S_IMODE(f.stat().st_mode) == 0o644, r.stdout


def test_the_loader_names_every_refused_link_fact_in_one_call():
    r = _bash('strih_box_jxs_link_facts_ok stream "none" "maybe" "none" "-5" "3" "sometimes" "p: "')
    assert r.returncode != 0
    assert "p: STRIH_JXS_PROGRAM_RESEND 'maybe'" in r.stderr and "p: STRIH_JXS_SEND_NICE '-5'" in r.stderr, r.stderr
    assert "p: STRIH_JXS_SEND_SLICE_100US '3'" in r.stderr, r.stderr
    assert "p: STRIH_JXS_CAMERA_SENDER_BIND 'sometimes'" in r.stderr, r.stderr  # issue 1561
    assert _bash('strih_box_jxs_link_facts_ok strih "1:7001" "none" "on" "-5" "3" "off" "p: "').returncode == 0


@pytest.mark.parametrize("box", ["strih-snv", "stream-snv"])
def test_an_obs_started_before_the_grant_fails_the_live_row(tmp_path, box):
    rows = _nice_rows(tmp_path, box, proc=_proc(tmp_path, nice_limit=0))
    assert any(r.startswith("FAIL (obs-nice-live) the running OBS (pid 555) holds RLIMIT_NICE '0', below 25")
               for r in rows), rows


@pytest.mark.parametrize("thread, why", [
    ((7001, "jxs-send", 0, 120, 300000), "prio 120, not 115"),
    ((7001, "jxs-send", 0, 115, 2800000), "se.slice 2800000 ns, not 300000"),
    ((7001, "jxs-send", 1, 115, 300000), "policy 1, not SCHED_OTHER"),
])
def test_a_live_sender_off_its_scheduling_fails(tmp_path, thread, why):
    rows = _rows(tmp_path, proc=_proc(tmp_path, threads=(thread,)))
    assert rows[-1].startswith("FAIL (jxs-send-live)") and why in rows[-1], rows


def test_no_sender_thread_fails_and_no_obs_is_a_note(tmp_path):
    rows = _rows(tmp_path, proc=_proc(tmp_path, threads=((7002, "jxs-feed", 0, 120, 2800000),)))
    assert rows[-1].startswith("FAIL (jxs-send-live)") and "no jxs-send thread" in rows[-1], rows
    sub = tmp_path / "obs-down"
    sub.mkdir()
    rows = _rows(sub, pid="")
    assert rows[-1].startswith("NOTE (jxs-send-live) no obs process"), rows


def test_the_stream_box_is_not_graded():
    r = _bash('ok() { echo "PASS $1"; }\nbad() { echo "FAIL $1"; }\nnote() { echo "NOTE $1"; }\n'
              'strih_box_load stream-snv >/dev/null\nstrih_jxs_send_sched_rows /nonexistent newlevel')
    assert r.stdout.startswith("NOTE (jxs-send-sched) this box declares no"), r.stdout


# --- the wiring -----------------------------------------------------------------------------------------------

def test_step6_and_item_49_call_the_lib_and_the_scripts_stay_within_budget():
    prov = (SCRIPTS / "lib" / "strih-jxs-provision.sh").read_text()
    assert prov.count('strih_jxs_send_nice_grant_apply "$user"') == 1
    # the desktop user the grant names = the owner of its home (setup's DESKTOP_USER, whose home verify reads)
    assert prov.count('strih_jxs_send_sched_rows "$file" "$(stat -c %U "$home" 2>/dev/null || true)"') == 1
    body = prov[prov.index("strih_jxs_provision() {"):prov.index("_strih_jxs_output_state() {")]
    assert body.index('strih_jxs_send_nice_grant_apply "$user"') < body.index('!= strih ]; then')
    for name in ("setup-strih.sh", "verify-strih.sh"):
        assert len((SCRIPTS / name).read_text().splitlines()) <= 1000, name
    assert "shellcheck source=scripts/lib/strih-jxs-send-sched.sh" in prov
    assert "obs_box_rtprio_off" not in SCHED.read_text()
    # the grant never matches the retired rtprio grant's glob (obs_box_rtprio_off removes 95-*-genlock-rtprio.conf)
    assert not _bash('strih_box_load strih-snv >/dev/null\nstrih_jxs_send_nice_grant_path').stdout.strip().endswith(
        "-genlock-rtprio.conf")
