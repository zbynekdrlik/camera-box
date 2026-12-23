"""issue 1553 -- the release test's A/V value against the stream OBS dock's, over the same recording."""
import json
import pathlib
import subprocess
import sys

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))

import av_dock_compare as adc  # noqa: E402
import e2e_discord_report as report  # noqa: E402
import e2e_report_av_dock as rep  # noqa: E402

LOG = "2026-12-23 05-06-27.txt"


def _line(offset, locked="yes", state="LIVE"):
    # the field order of obs v0.4.107's line, read from stream-snv on 23.12.2026
    tail = "" if offset is None else f" offset_ms={offset} matched=358 mad_ms=8.6"
    return (f"05:31:20.441: [obs-audio-video-sync-dock] av-sync-dock: diag video_frames=1 locked={locked} "
            f"state={state} decode_dropped=0 audio_publish_max_us=11{tail}")


def _run(tmp_path, lines, recording=-6.5, start=100, stop=None, first=95, stop_name=LOG):
    base = tmp_path / "program-audio-continuity"
    stop = first + len(lines) - 1 if stop is None else stop
    pathlib.Path(f"{base}-start.mark").write_text(f"{LOG}\t{start}\n")
    pathlib.Path(f"{base}-stop.mark").write_text(f"{stop_name}\t{stop}\n")
    pathlib.Path(f"{base}-log.from").write_text(f"{first}\n")
    pathlib.Path(f"{base}-log.txt").write_text("\n".join(lines) + "\n")
    v = tmp_path / "verdict.json"
    v.write_text(json.dumps({"overall_pass": True, "all_cambox_av_sync": {"residual_median_ms": recording}}))
    p = subprocess.run(["bash", "-c", 'set -euo pipefail; . "$1/lib/av-dock-compare.sh"; '
                        'if av_dock_compare_gate "$1" "$2" "$3"; then echo GATE=0; else echo GATE=1; fi',
                        "_", str(REPO / "scripts"), str(tmp_path), str(v)],
                       capture_output=True, text=True, timeout=60)
    assert p.returncode == 0, p.stderr
    verdict = json.loads(v.read_text())
    return verdict[adc.KEY], "GATE=0" in p.stdout, verdict


def test_the_stored_test_of_23_12_agrees(tmp_path):
    block, ok, verdict = _run(tmp_path, ["x"] * 5 + [_line(o) for o in (-19.7, -18.0, -17.6, -16.2, -15.1, -14.0)])
    assert ok and block["verdict"] == "PASS" and block["dock_ms"] == -16.9 and block["difference_ms"] == 10.4
    assert report._run_passed(verdict) is True
    assert "súhlasia" in rep.section(verdict) and rep.summary_label(verdict) is None


def test_the_contradiction_of_17_12_fails_the_run(tmp_path):
    block, ok, verdict = _run(tmp_path, ["x"] * 5 + [_line(33.5)] * 8)
    assert not ok and block["verdict"] == "FAIL" and block["difference_ms"] == 40.0
    assert report._run_passed(verdict) is False
    assert "PROTIREČIA" in rep.summary_label(verdict)


def test_the_limit_itself_passes_and_a_tenth_more_fails():
    assert adc.decide(0.0, 6, [30.0] * 6)["verdict"] == "PASS"
    assert adc.decide(0.0, 6, [-30.1] * 6)["verdict"] == "FAIL"


def test_only_lines_inside_the_recording_count(tmp_path):
    lines = [_line(500.0)] * 5 + [_line(-7.0)] * 6 + [_line(500.0)] * 9
    block, ok, _ = _run(tmp_path, lines, start=100, stop=105, first=95)
    assert ok and block["dock_lines"] == 6 and block["dock_ms"] == -7.0


def test_a_dock_that_was_not_locked_is_unknown_and_red(tmp_path):
    for line in (_line(-7.0, locked="no"), _line(-7.0, state="STALE"), _line("n/a")):
        block, ok, verdict = _run(tmp_path, ["x"] * 5 + [line] * 9)
        assert not ok and block["verdict"] == "UNKNOWN" and block["dock_ms"] is None
        assert "NEOVERENÉ" in rep.summary_label(verdict)


def test_an_older_obs_without_the_value_is_said_and_does_not_fail(tmp_path):
    block, ok, verdict = _run(tmp_path, ["x"] * 5 + [_line(None)] * 9)
    assert ok and block["verdict"] == "SKIP" and "neporovnané" in rep.section(verdict)
    assert report._run_passed(verdict) is True


def test_no_recording_value_a_restart_or_a_missing_log_is_red(tmp_path):
    good = ["x"] * 5 + [_line(-7.0)] * 9
    assert _run(tmp_path, good, recording=None)[1] is False
    block, ok, _ = _run(tmp_path, good, stop_name="2026-12-23 08-02-05.txt")
    assert not ok and "restarted" in block["reason"]
    v = tmp_path / "v2.json"
    v.write_text(json.dumps({"all_cambox_av_sync": {"residual_median_ms": 1.0}}))
    assert adc.main(["--dir", str(tmp_path / "none"), "--verdict-json", str(v)]) == 1
    assert json.loads(v.read_text())[adc.KEY]["verdict"] == "UNKNOWN"


def test_both_paths_of_the_release_test_run_it_after_the_log_was_copied():
    s = (REPO / "scripts/recording-e2e.sh").read_text()
    call = 'if ! av_dock_compare_gate "$HERE" "$OUTDIR" "$REPORT_JSON"; then [ "$GATE" -ne 0 ] || GATE=1; fi'
    copy = 'if ! program_audio_continuity_gate "$HERE" "$STREAM" "$OUTDIR" "$REPORT_JSON"'
    assert s.count(call) == s.count(copy) == 2
    first, second = s.index(copy), s.rindex(copy)
    assert first < s.index(call) < second < s.rindex(call)
