"""Issue 1404 (main design 6387919956, parts b + c) -- the YouTube stage measures on dev2.

scripts/youtube_leg_e2e.py `prefetch` (started in the background right after the stream StopRecord)
pulls the stream recording from the stream box STRAIGHT to the measurement host and decodes its tick
map there while the E2E merges and YouTube processes the VOD; `measure` then runs the verdict tool ON
the host (the early map is in its cache: only the VOD is decoded after the VOD wait), brings back only
the verdict JSON + the tick maps, and deletes the host's stage dir (the videos with it). Pinned with
the fakes of youtube_leg_e2e_fakes_1404.py (a fake ssh that RUNS the remote bash under a fake dev2
home, stubs for the tool and the pull):
  - the pull goes stream box -> host, the password on ssh's stdin (never in an argv), nothing to dev1;
  - an early pull or decode that failed is done again once in the normal path, and recorded;
  - an unreachable host is UNKNOWN by name, never a measurement on dev1;
  - every remote step is bounded (a tool that runs over is UNKNOWN, its process group killed, the
    stage dir deleted); a prefetch still running is waited for, and `purge` stops it;
  - a killed run's day-old stage dir is swept.
"""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest
# issue 1584: stream-snv's address is read from its fact (the SNV renumber), never typed here.
from snv_facts_1584 import STREAM_SNV  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_youtube_leg_e2e_1404 import (PASS_RESULT, STREAM_PATH, TOOL, _measure_inputs, _state,  # noqa: E402
                                       _stopped, scripted_fakes)

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))
import youtube_leg_host as ylh  # noqa: E402

STREAM_BOX_LOGIN = "fake-login-words-of-the-test"
STREAM_HOST = STREAM_SNV


@pytest.fixture
def fk(tmp_path):
    return scripted_fakes(tmp_path)


def _env(fk):
    return dict(fk.env, AV_GATE_SSH_PASSWORD=STREAM_BOX_LOGIN, FAKE_SECRET=STREAM_BOX_LOGIN)


def _run(fk, d, *args, timeout=120):
    return subprocess.run([sys.executable, str(TOOL), "--dir", str(d), "--host", STREAM_HOST, "--user", "newlevel",
                           *args], capture_output=True, text=True, env=_env(fk), timeout=timeout)


def _spawn(fk, d, *args):
    """The background prefetch, as scripts/lib/youtube-leg.sh starts it (its pid in prefetch.pid)."""
    p = subprocess.Popen([sys.executable, str(TOOL), "--dir", str(d), "--host", STREAM_HOST, "--user", "newlevel",
                          *args], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=_env(fk))
    (Path(d) / "prefetch.pid").write_text(str(p.pid))
    return p


def _stage(fk, tmp_path):
    return fk.home / "youtube-leg-1404" / tmp_path.name


def _no_secret_anywhere(fk):
    log = (fk.d / "calls.log").read_text()
    assert STREAM_BOX_LOGIN not in log
    assert all(c[2] == "-" for c in fk.calls() if c[0] == "ssh")  # never in ssh's argv
    assert all(c[3] == "-" for c in fk.calls() if c[0] == "sshpass")  # never in sshpass's argv


def _videos_on_dev1(d):
    return [p for p in Path(d).rglob("*") if p.suffix in (".mkv", ".mp4")]


def test_prefetch_pulls_the_recording_straight_to_the_host_and_decodes_it_there(fk, tmp_path):
    d = _stopped(fk, tmp_path)
    fk.stream_file(STREAM_PATH)
    r = _run(fk, d, "prefetch", "--stream-path", STREAM_PATH)
    assert r.returncode == 0, r.stdout + r.stderr
    pre = _state(d)["prefetch"]
    assert pre["pulled"] is True and pre["decode_rc"] == 0 and pre["host"] == "newlevel@dev2", pre
    stage = _stage(fk, tmp_path)
    assert (stage / "stream-recording.mkv").read_bytes() == b"a stream recording"
    assert (stage / "verdict" / "ticks-rec-1.tsv").exists()
    assert sorted(p.name for p in (stage / "code").iterdir()) == sorted(ylh.TOOL_FILES)
    assert [c for c in fk.calls() if c[0] == "sshpass"] == [
        ["sshpass", f"newlevel@{STREAM_HOST}:{STREAM_PATH}", "pw", "-"]]  # stream box -> host, password arrived
    prime = [c for c in fk.calls() if c[0] == "prime"][0]
    assert prime[1] == f"{stage}/code/youtube_leg_verdict.py"
    assert prime[prime.index("--prime-ticks") + 1] == f"{stage}/stream-recording.mkv"
    assert prime[prime.index("--out") + 1] == f"{stage}/verdict"
    assert prime[prime.index("--workers") + 1] == str(ylh.DEFAULT_WORKERS)
    assert not list(stage.glob("*.pid"))  # every bounded step cleared its group's pid
    assert not _videos_on_dev1(d)
    _no_secret_anywhere(fk)


def test_measure_after_a_prefetch_decodes_only_the_vod_and_brings_back_only_the_verdict(fk, tmp_path):
    d = _stopped(fk, tmp_path)
    args, verdict = _measure_inputs(tmp_path, fk)
    assert _run(fk, d, "prefetch", "--stream-path", STREAM_PATH).returncode == 0
    fk.script("verdict", "verdict", 0, PASS_RESULT)
    r = _run(fk, d, *args)
    assert r.returncode == 0, r.stdout + r.stderr
    names = fk.names()
    assert (names.count("sshpass"), names.count("prime"), names.count("verdict")) == (1, 1, 1)
    assert sorted(p.name for p in (Path(d) / "verdict").iterdir()) == [
        "ticks-rec-1.tsv", "ticks-rec-1.tsv.reads.json", "ticks-vod.tsv", "youtube-leg-verdict.json"]
    assert fk.host_stage_dirs() == []  # the host's stage dir is gone, the videos with it
    assert not _videos_on_dev1(d)
    b = json.loads(verdict.read_text())["youtube_leg"]
    assert b["verdict"] == "PASS" and b["measure_host"] == "newlevel@dev2"
    assert b["early"]["pulled"] is True and b["early"]["decode_rc"] == 0
    assert not b["early"].get("retried_pull") and not b["early"].get("retried_decode")
    assert b["decode_reads"]["ticks-rec-1.tsv"]["known"] == 1
    assert any("is deleted" in e for e in b["events"])
    _no_secret_anywhere(fk)


def test_an_early_pull_that_failed_is_done_again_once(fk, tmp_path):
    d = _stopped(fk, tmp_path)
    args, verdict = _measure_inputs(tmp_path, fk)
    fk.fail_one_pull()
    assert _run(fk, d, "prefetch", "--stream-path", STREAM_PATH).returncode == 0
    pre = _state(d)["prefetch"]
    assert not pre.get("pulled") and "pull" in pre["reason"] and "Connection closed" in pre["reason"]
    assert "prime" not in fk.names()  # nothing to decode
    fk.script("verdict", "verdict", 0, PASS_RESULT)
    assert _run(fk, d, *args).returncode == 0
    assert fk.names().count("sshpass") == 2
    b = json.loads(verdict.read_text())["youtube_leg"]
    assert b["verdict"] == "PASS" and b["early"]["retried_pull"] is True and b["early"]["retried_decode"] is True
    assert any("pulling it now (the one retry)" in e for e in b["events"])


def test_an_early_decode_that_failed_is_done_again_by_the_verdict_run(fk, tmp_path):
    d = _stopped(fk, tmp_path)
    args, verdict = _measure_inputs(tmp_path, fk)
    fk.script("prime", "prime", 2, None)
    assert _run(fk, d, "prefetch", "--stream-path", STREAM_PATH).returncode == 0
    pre = _state(d)["prefetch"]
    assert pre["pulled"] is True and pre["decode_rc"] == 2 and "early decode failed" in pre["reason"]
    fk.script("verdict", "verdict", 0, PASS_RESULT)
    assert _run(fk, d, *args).returncode == 0
    b = json.loads(verdict.read_text())["youtube_leg"]
    assert b["verdict"] == "PASS" and b["early"]["retried_decode"] is True and not b["early"].get("retried_pull")
    assert any("decodes the recording again (the one retry)" in e for e in b["events"])
    assert fk.names().count("sshpass") == 1  # the recording was already there


def test_an_unreachable_measurement_host_is_unknown_by_name_never_a_measurement_on_dev1(fk, tmp_path):
    d = _stopped(fk, tmp_path)
    args, verdict = _measure_inputs(tmp_path, fk)
    fk.host_down()
    assert _run(fk, d, "prefetch", "--stream-path", STREAM_PATH).returncode == 0
    assert _state(d)["prefetch"]["unreachable"] is True
    assert _run(fk, d, *args).returncode == 1
    b = json.loads(verdict.read_text())["youtube_leg"]
    assert b["verdict"] == "UNKNOWN"
    assert "the measurement host newlevel@dev2 is unreachable" in b["reasons"][0], b["reasons"]
    assert not {"verdict", "prime", "sshpass"} & set(fk.names())  # nothing measured anywhere
    assert not (Path(d) / "verdict" / "youtube-leg-verdict.json").exists()
    assert any("could NOT be deleted" in e for e in b["events"])


def test_a_verdict_tool_that_runs_over_its_bound_is_unknown_and_its_stage_is_deleted(fk, tmp_path):
    d = _stopped(fk, tmp_path)
    args, verdict = _measure_inputs(tmp_path, fk)
    assert _run(fk, d, "prefetch", "--stream-path", STREAM_PATH).returncode == 0
    fk.script("verdict", "verdict", 0, {"sleep": 30})
    t0 = time.monotonic()
    assert _run(fk, d, *args, "--tool-timeout", "2").returncode == 1
    assert time.monotonic() - t0 < 25  # the host's own `timeout` ended it, not the fake's sleep
    b = json.loads(verdict.read_text())["youtube_leg"]
    assert b["verdict"] == "UNKNOWN" and b["reasons"] == ["the YouTube-leg verdict tool ran over 2 s"]
    # what the run did finish still comes back for the diagnosis (the early tick map + its counters)
    assert (Path(d) / "verdict" / "ticks-rec-1.tsv").exists()
    assert b["decode_reads"]["ticks-rec-1.tsv"]["known"] == 1
    assert fk.host_stage_dirs() == []


def test_measure_waits_for_an_early_decode_still_running(fk, tmp_path):
    d = _stopped(fk, tmp_path)
    args, verdict = _measure_inputs(tmp_path, fk)
    fk.script("prime", "prime", 0, {"sleep": 3})
    p = _spawn(fk, d, "prefetch", "--stream-path", STREAM_PATH)
    deadline = time.monotonic() + 30
    while "prime" not in fk.names() and time.monotonic() < deadline:  # the decode is running
        time.sleep(0.1)
    fk.script("verdict", "verdict", 0, PASS_RESULT)
    assert _run(fk, d, *args).returncode == 0
    assert p.wait(timeout=10) == 0
    b = json.loads(verdict.read_text())["youtube_leg"]
    assert any("waiting for the early decode" in e for e in b["events"])
    assert b["early"]["decode_rc"] == 0 and not b["early"].get("retried_decode")
    assert fk.names().count("prime") == 1 and fk.names().count("verdict") == 1


def _alive_under(path):
    """Processes whose command line names `path` (the fake host's stubs)."""
    found = []
    for pid in os.listdir("/proc"):
        if pid.isdigit():
            try:
                with open(f"/proc/{pid}/cmdline", "rb") as f:
                    if str(path).encode() in f.read():
                        found.append(int(pid))
            except OSError:
                continue
    return found


def test_purge_stops_a_running_prefetch_and_deletes_the_host_stage(fk, tmp_path):
    d = _stopped(fk, tmp_path)
    fk.stream_file(STREAM_PATH)
    fk.script("prime", "prime", 0, {"sleep": 60})
    p = _spawn(fk, d, "prefetch", "--stream-path", STREAM_PATH)
    stage = _stage(fk, tmp_path)
    deadline = time.monotonic() + 30
    while not (stage / "prime.pid").exists() and time.monotonic() < deadline:
        time.sleep(0.1)
    assert (stage / "prime.pid").exists()
    r = _run(fk, d, "purge")
    assert r.returncode == 0, r.stdout + r.stderr
    assert p.wait(timeout=20) is not None
    assert fk.host_stage_dirs() == []
    deadline = time.monotonic() + 10
    while _alive_under(fk.home / ".local" / "bin" / "python3") and time.monotonic() < deadline:
        time.sleep(0.2)
    assert _alive_under(fk.home / ".local" / "bin" / "python3") == []  # the remote decode group is gone
    # the cleanup TERMs the group first, so the tool's own handler kills its children (yt-dlp, the
    # probe: each in its own session, out of reach of the group KILL)
    assert (fk.d / "remote-term").read_text() == "prime\n"


def test_a_stage_without_the_stream_path_is_unknown_by_name(fk, tmp_path):
    d = _stopped(fk, tmp_path)
    args, verdict = _measure_inputs(tmp_path, fk)
    args[args.index("--stream-path") + 1] = ""
    assert _run(fk, d, *args).returncode == 1
    assert "path on the stream box is unknown" in json.loads(verdict.read_text())["youtube_leg"]["reasons"][0]


def test_a_day_old_stage_dir_of_a_killed_run_is_swept(fk, tmp_path):
    d = _stopped(fk, tmp_path)
    fk.stream_file(STREAM_PATH)
    old = fk.home / "youtube-leg-1404" / "recording-e2e-111"
    (old / "verdict").mkdir(parents=True)
    (old / "stream-recording.mkv").write_bytes(b"left behind")
    two_days = time.time() - 2 * 86400
    os.utime(old, (two_days, two_days))
    fresh = fk.home / "youtube-leg-1404" / "recording-e2e-222"
    fresh.mkdir()
    assert _run(fk, d, "prefetch", "--stream-path", STREAM_PATH).returncode == 0
    assert fk.host_stage_dirs() == sorted(["recording-e2e-222", tmp_path.name])
    assert fresh.exists()


def test_the_stage_key_is_the_run_dir_name_sanitized():
    assert ylh.stage_key("/tmp/recording-e2e-1843801084/youtube-leg") == "recording-e2e-1843801084"
    assert ylh.stage_key("/tmp/a b;$(x)/youtube-leg") == "a_b___x_"
    assert ylh.stage_key("/tmp/../youtube-leg") == "stage"


# ------------------------------------------------------------------ review round 1


def test_a_stream_box_dev2_cannot_reach_is_never_read_as_dev2_unreachable(fk, tmp_path):
    d = _stopped(fk, tmp_path)
    fk.stream_file(STREAM_PATH)
    fk.fail_one_pull(rc=255)  # scp's own exit when the stream box does not answer
    assert _run(fk, d, "prefetch", "--stream-path", STREAM_PATH).returncode == 0
    pre = _state(d)["prefetch"]
    assert not pre.get("unreachable") and not pre.get("pulled")
    assert "measurement host newlevel@dev2 is unreachable" not in pre["reason"]
    assert "stream recording pull" in pre["reason"] and "exit 255" in pre["reason"]


def test_a_reused_prefetch_pid_is_never_waited_for_or_signalled(fk, tmp_path):
    d = _stopped(fk, tmp_path)
    args, verdict = _measure_inputs(tmp_path, fk)
    stranger = subprocess.Popen(["sleep", "60"])  # an unrelated process that got the old pid
    try:
        (Path(d) / "prefetch.pid").write_text(str(stranger.pid))
        fk.script("verdict", "verdict", 0, PASS_RESULT)
        t0 = time.monotonic()
        assert _run(fk, d, *args).returncode == 0
        assert time.monotonic() - t0 < 30
        assert stranger.poll() is None  # never signalled
        b = json.loads(verdict.read_text())["youtube_leg"]
        assert not any("waiting for the early decode" in e or "was still running" in e for e in b["events"])
    finally:
        stranger.kill()
        stranger.wait()


def test_a_finished_prefetch_removes_its_pid_file(fk, tmp_path):
    d = _stopped(fk, tmp_path)
    fk.stream_file(STREAM_PATH)
    p = _spawn(fk, d, "prefetch", "--stream-path", STREAM_PATH)
    assert p.wait(timeout=60) == 0
    assert not (Path(d) / "prefetch.pid").exists()


def test_a_windows_class_stream_box_is_refused_by_name(fk, tmp_path):
    d = _stopped(fk, tmp_path)
    args, verdict = _measure_inputs(tmp_path, fk)
    assert _run(fk, d, "--stream-platform", "windows", "prefetch", "--stream-path", STREAM_PATH).returncode == 0
    assert "Windows-class" in _state(d)["prefetch"]["reason"]
    assert "sshpass" not in fk.names()
    assert _run(fk, d, "--stream-platform", "windows", *args).returncode == 1
    b = json.loads(verdict.read_text())["youtube_leg"]
    assert b["verdict"] == "UNKNOWN" and "Windows-class" in b["reasons"][0]
    assert "verdict" not in fk.names()


def test_a_tool_killed_before_its_bound_is_named_killed_not_ran_over(fk, tmp_path):
    d = _stopped(fk, tmp_path)
    args, verdict = _measure_inputs(tmp_path, fk)
    fk.script("verdict", "verdict", 137, None)  # SIGKILLed (the OOM killer), well inside the bound
    assert _run(fk, d, *args).returncode == 1
    b = json.loads(verdict.read_text())["youtube_leg"]
    assert b["verdict"] == "UNKNOWN"
    assert "killed (exit 137)" in b["reasons"][0] and "ran over" not in b["reasons"][0]


# --- issue 1534: a red YouTube verdict keeps its evidence on the host -----------------------------

def _fail_result():
    r = json.loads(json.dumps(PASS_RESULT))
    r["overall"] = "FAIL"
    r["windows"][0]["audio"]["lag_jumps"] = 1
    return r


def test_a_red_verdict_keeps_the_vod_and_the_capture_outside_the_swept_stage(fk, tmp_path):
    d = _stopped(fk, tmp_path)
    args, _ = _measure_inputs(tmp_path, fk)
    assert _run(fk, d, "prefetch", "--stream-path", STREAM_PATH).returncode == 0
    fk.script("verdict", "verdict", 1, _fail_result())
    r = _run(fk, d, *args)
    assert r.returncode == 1, r.stdout + r.stderr
    assert fk.host_stage_dirs() == []  # the stage itself still goes
    kept = fk.home / "youtube-leg-evidence" / tmp_path.name
    assert (kept / "vod-AbCdEfGhIjK.mp4").read_text() == "a video"
    assert not _videos_on_dev1(d)


def test_a_green_verdict_keeps_nothing(fk, tmp_path):
    d = _stopped(fk, tmp_path)
    args, _ = _measure_inputs(tmp_path, fk)
    assert _run(fk, d, "prefetch", "--stream-path", STREAM_PATH).returncode == 0
    fk.script("verdict", "verdict", 0, PASS_RESULT)
    assert _run(fk, d, *args).returncode == 0
    assert not (fk.home / "youtube-leg-evidence").exists()


def test_the_host_keeps_only_the_newest_evidence_runs(fk, tmp_path, monkeypatch):
    base = fk.home / "youtube-leg-evidence"
    for i, name in enumerate(("old-a", "old-b", "old-c", "old-d")):
        p = base / name
        p.mkdir(parents=True)
        (p / "vod-x.mp4").write_text("v")
        os.utime(p, (1000 + i, 1000 + i))
    for k, v in fk.env.items():
        monkeypatch.setenv(k, v)
    h = ylh.Host("newlevel@dev2", "new-run")
    h.root = str(fk.home / "youtube-leg-1404" / "new-run")
    Path(h.root, "verdict").mkdir(parents=True)
    Path(h.root, "verdict", "vod-y.mp4").write_text("v")
    Path(h.root, "inpoint-capture.mkv").write_text("c")
    kept = h.keep_evidence()
    assert sorted(kept) == ["inpoint-capture.mkv", "vod-y.mp4"]
    assert sorted(p.name for p in base.iterdir()) == ["new-run", "old-c", "old-d"]


def test_the_kept_capture_name_is_the_one_the_point_pulls():
    import youtube_leg_points as ylp
    assert ylh.CAPTURE_FILE == ylp.CAPTURE_NAME


def test_by_default_it_measures_on_this_machine_without_ssh(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("YOUTUBE_LEG_SSH_CMD", "/nonexistent/ssh")
    h = ylh.Host(key="run-1")
    h.check()
    assert h.root == f"{tmp_path}/youtube-leg-1404/run-1"
    h._put({"a.txt": __file__}, "in", "a file")
    assert h.has("in/a.txt")
    r = h.run(h._bounded("step", "bash -c 'exit 255'", 5), 20, "a step")
    assert r.returncode == 254, "a step's own 255 is no unreachable host"
    h.cleanup()
    assert not Path(h.root).exists()
