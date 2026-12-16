"""Issue 1580 -- the release E2E gives the rig back before the YouTube measurement: `handover` brings
everything the measurement needs off the stream box, recording-e2e.sh then restores the rig and frees
the lease, and the gate measures on dev2. The outside steps are the issue-1404 fakes."""
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_youtube_leg_e2e_1404 import PASS_RESULT, STREAM_PATH, _measure_inputs, _run, _state  # noqa: E402
from test_youtube_leg_inpoint_1387 import CAPTURE, INPUT_RESULT, _fakes, _stopped_with_tap  # noqa: E402

import youtube_leg_e2e as yle  # noqa: E402

REPO = Path(__file__).resolve().parents[2]
E2E = REPO / "scripts/recording-e2e.sh"
LIB = REPO / "scripts/lib/youtube-leg.sh"
RIG_STEPS = ("sshpass", "session", "obs", "tap")  # everything that reaches the stream box


def _handed_over(fk, tmp_path):
    d = _stopped_with_tap(fk, tmp_path)
    fk.stream_file(STREAM_PATH)
    assert _run(fk, d, "prefetch", "--stream-path", STREAM_PATH).returncode == 0
    return d, _run(fk, d, "handover", "--stream-path", STREAM_PATH)


def test_after_the_handover_the_measurement_touches_nothing_on_the_rig(tmp_path):
    fk = _fakes(tmp_path)
    d, r = _handed_over(fk, tmp_path)
    assert r.returncode == 0, r.stdout + r.stderr
    st = _state(d)
    assert st["handed_over"] and st["capture_on_host"] and st["vod_id"] and st["tap"]["purged"]
    before = len(fk.calls())
    fk.script("verdict", "verdict", 0, PASS_RESULT)
    fk.script("verdict", "verdict", 1, INPUT_RESULT)
    args, verdict = _measure_inputs(tmp_path, fk)
    r = _run(fk, d, *args)
    assert r.returncode == 0, r.stdout + r.stderr
    assert not [c for c in fk.calls()[before:] if c[0] in RIG_STEPS]
    b = json.loads(verdict.read_text())["youtube_leg"]
    assert b["pass"] is True and b["points"]["restreamer_input"]["measured"] is True
    assert fk.host_stage_dirs() == []


def test_no_vod_keeps_the_rig(tmp_path):
    fk = _fakes(tmp_path)
    (fk.d / "session.wait-done.q").unlink()
    fk.script("session", "wait-done", 1, {"ok": False, "reason": "still processing"})
    d, r = _handed_over(fk, tmp_path)
    assert r.returncode == 1 and _state(d)["handed_over"] is False
    assert "the rig is kept during the measurement: no YouTube VOD: still processing" in r.stdout + json.dumps(_state(d))


def test_a_recording_that_never_reached_the_host_keeps_the_rig(tmp_path):
    fk = _fakes(tmp_path)
    d = _stopped_with_tap(fk, tmp_path)
    assert _run(fk, d, "handover", "--stream-path", STREAM_PATH).returncode == 1
    assert not _state(d)["handed_over"] and not any(CAPTURE in " ".join(c) for c in fk.calls() if c[0] == "sshpass")


def test_the_e2e_restores_the_rig_and_frees_the_lease_between_the_last_rig_read_and_the_gate():
    s = E2E.read_text()
    hand = s.index('if youtube_leg_handover "$HERE"')
    gate = s.index('youtube_leg_gate "$HERE"')
    body = s[hand:gate]
    assert body.index("\n      cleanup\n") < body.index("set -euo pipefail") < body.index("rig-lease-release.sh")
    for last in ("jxs_link_continuity_gate", "genlock_session_continuity_gate", "av_sync_stream_band_verdict",
                 "latency_pins_snapshot.py", "mv_skew_snapshot.py", "missing_slot_pixels_run"):
        assert s.index(last + (' "' if not last.endswith(".py") else '"'), s.index("MERGE_ARGS[@]}\" || GATE")) < hand, last


def _lib(tmp_path, body, rc=0):
    """The real lib; its python step is a recorder that answers `handover` with rc."""
    (tmp_path / "youtube-leg").mkdir(exist_ok=True)
    (tmp_path / "youtube-leg/state.json").write_text("{}")
    log = tmp_path / "calls"
    py = tmp_path / "py.py"
    py.write_text(f"import sys\nopen({str(log)!r},'a').write(' '.join(sys.argv[1:])+'\\n')\n"
                  f"sys.exit({rc} if 'handover' in sys.argv else 0)\n")
    r = subprocess.run(["bash", "-c", 'set -euo pipefail; . "$1"; O="$2"\n' + body + "\nwait", "t", str(LIB), str(tmp_path)],
                       capture_output=True, text=True,
                       env=dict(os.environ, YOUTUBE_LEG_E2E_PY=str(py), E2E_EXECUTE_VERDICT="1"))
    assert r.returncode == 0, r.stderr
    return [ln.split("--user u ")[-1] for ln in log.read_text().splitlines()], r.stdout


HAND = 'youtube_leg_handover /x 2.2.2.2 u p "$O" /r.mkv && echo FREE || echo KEPT\n'
CLEAN = 'youtube_leg_cleanup_stop /x 2.2.2.2 u p "$O"\n'
LATE = 'youtube_leg_late_purge /x 2.2.2.2 u "$O"\n'


def test_cleanup_after_a_handover_keeps_the_hosts_recording_and_a_cancelled_gate_purges_it(tmp_path):
    calls, out = _lib(tmp_path, HAND + CLEAN + LATE + LATE)
    assert "FREE" in out
    assert [c.split()[-1] for c in calls[1:]] == ["purge-tap", "purge"]  # the second late purge is a no-op


def test_a_signal_inside_the_gate_purges_at_once(tmp_path):
    (tmp_path / "youtube-leg").mkdir()
    (tmp_path / "youtube-leg/state.json").write_text("{}")
    log, py = tmp_path / "calls", tmp_path / "py.py"
    py.write_text(f"import sys,time\nopen({str(log)!r},'a').write(sys.argv[-1]+' '+str('measure' in sys.argv)+'\\n')\n"
                  "time.sleep(60 if 'measure' in sys.argv else 0)\n")
    body = ('set -euo pipefail; . "$1"; O="$2"; cleanup() { youtube_leg_late_purge /x 2.2.2.2 u "$O"; }\n'
            "trap cleanup EXIT HUP INT TERM; YOUTUBE_LEG_HANDED_OVER=1\n"
            'youtube_leg_gate /x 2.2.2.2 u p "$O" r /r.mkv m s b || echo RED\necho WENT-ON')
    p = subprocess.Popen(["bash", "-c", body, "t", str(LIB), str(tmp_path)], stdout=subprocess.PIPE, text=True,
                         env=dict(os.environ, YOUTUBE_LEG_E2E_PY=str(py), E2E_EXECUTE_VERDICT="1"))
    end = time.monotonic() + 20
    while not (log.exists() and "True" in log.read_text()) and time.monotonic() < end:
        time.sleep(0.05)
    t0 = time.monotonic()
    p.send_signal(signal.SIGTERM)
    out, _ = p.communicate(timeout=30)
    assert time.monotonic() - t0 < 10 and p.returncode == 143 and "WENT-ON" not in out
    while "purge" not in log.read_text() and time.monotonic() < end:
        time.sleep(0.05)
    assert log.read_text().splitlines()[-1] == "purge False"


def test_the_handover_waits_for_the_pull_never_for_the_decode(tmp_path, monkeypatch):
    class Stage:
        reads = 0

        def read(self):
            self.reads += 1
            return {"prefetch": {"pulled": self.reads >= 3}}
    st = Stage()
    monkeypatch.setattr(yle, "_prefetch_pid", lambda s: 4242)
    monkeypatch.setattr(yle, "_alive", lambda pid: True)  # the decode runs on for ever
    monkeypatch.setattr(yle, "PREFETCH_POLL_S", 0)
    yle._await_pull(st)
    assert st.reads == 3


def test_only_the_ci_jobs_own_lease_is_released_early():
    line = next(ln for ln in E2E.read_text().splitlines() if 'bash "$HERE/rig-lease-release.sh"' in ln)
    assert line.strip().startswith('[ -z "${GITHUB_RUN_ID:-}" ] || bash')


def test_nothing_after_the_gate_names_a_rig_box_but_the_printed_cleanup_plan():
    s = E2E.read_text()
    tail = s[s.index("\n", s.index('youtube_leg_gate "$HERE"')):]
    tail = tail[:tail.index('exit "$GATE"')]
    bad = [ln for ln in tail.splitlines() if not ln.strip().startswith(("#", "echo "))
           and any(x in ln for x in ('"$STRIH"', '"$STREAM"', '"$IMAG_IP"', "ssh ", "scp "))
           and not any(x in ln for x in ("_recording_cleanup_note", "strih_platform", "stream_box_platform"))]
    assert not bad, bad


def test_a_kept_rig_cleans_up_as_before(tmp_path):
    calls, out = _lib(tmp_path, HAND + CLEAN + LATE, rc=1)
    assert "KEPT" in out and "purge" in [c.split()[-1] for c in calls]
