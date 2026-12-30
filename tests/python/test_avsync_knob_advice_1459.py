"""issues 1459 + 1591 + 1766: the measurer's verdict line, and what the report pass on dev1 is given.

The measurer on dev2 names no setting any more (issue 1766). The report still gets the venue's program
video input (avsync_venue_video_input): from the pager's state it takes only WHEN that delay or the sound's
last changed, so that clips from before never count. The sentence is pinned by test_avsync_message_1591.py.
"""

import json
import os
import pathlib
import subprocess
import sys
import types

import pytest

_ROOT = pathlib.Path(__file__).resolve().parents[2]
_SCRIPTS = _ROOT / "scripts"
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))

import av_sync_measure  # noqa: E402

_VENUES = _SCRIPTS / "lib" / "avsync-venues.sh"
_WATCHDOG = _SCRIPTS / "avsync-report-post.sh"


# ── av_sync_measure: the verdict line carries the knob input ─────────────────────────────────────


def _one(monkeypatch, tmp_path, capsys, offset_frames):
    media = tmp_path / "clip.mp4"
    media.write_bytes(b"x")
    monkeypatch.setattr(av_sync_measure, "measure", lambda *a, **k: [(offset_frames, 8.0, None)])
    monkeypatch.setattr(av_sync_measure, "deliver_alert", lambda *a, **k: None)
    args = types.SimpleNamespace(
        grab=None, media=str(media), calibration_log=None, threshold_ms=30,
        outer_loop=False, webhook=None,
    )
    rc = av_sync_measure.one_measurement(args, tmp_path)
    assert rc == 0
    return capsys.readouterr().out.strip().splitlines()[-1]


def test_verdict_line_keeps_its_parsed_shape(monkeypatch, tmp_path, capsys):
    line = _one(monkeypatch, tmp_path, capsys, 2)
    assert line.endswith("AV offset +2 fr (+80 ms) conf 8.0 :: Obraz mešká za zvukom o 80 ms.")


def test_verdict_line_for_late_sound(monkeypatch, tmp_path, capsys):
    line = _one(monkeypatch, tmp_path, capsys, -3)
    assert line.endswith(":: Zvuk mešká za obrazom o 120 ms.")


# ── avsync_report: the sentence, and the time of the last change ──────────────────────────────────────


def _measured(offset_ms, conf=6.0):
    fr = offset_ms // 40
    return (
        "measured: db=-5.0 [2026-10-26 19:00:59] AV offset {:+d} fr ({:+d} ms) conf {:.1f}"
        " :: x".format(fr, offset_ms, conf)
    )


@pytest.mark.parametrize("sound_moved,out", [(9999, ": Zvuk mešká za obrazom o 120 ms.\n"), (60, "")])
def test_report_cli_forgets_the_clips_from_before_the_sound_was_moved(tmp_path, sound_moved, out):
    """issue 1766: dcontroller's button moves the SOUND, the pager's state knows when."""
    start = 1_800_000_000
    now = start + 1201
    rows = tmp_path / "rows.tsv"
    rows.write_text("".join(f"{start + i * 90}\t{_measured(-120)}\n" for i in range(13)))
    pins = tmp_path / "pager.json"
    pins.write_text(json.dumps({"version": 1, "boxes": {}, "pins": {"stream-snv": {
        "run_id": "a", "own": False, "pending": [], "last_page": None, "read_at": now - 30,
        "values": {"latency:JXS PGM src": {"value": 893, "since": start - 9999, "read_at": now - 30},
                   "audio:Zvuk z mixu": {"value": 67, "since": now - sound_moved, "read_at": now - 30}}}}}))
    proc = subprocess.run(
        [sys.executable, str(_SCRIPTS / "avsync_report.py"), "--state", str(tmp_path / "state.json"),
         "--rows", str(rows), "--now", str(now), "--knob-input", "JXS PGM src",
         "--pins-state", str(pins), "--pins-box", "stream-snv"], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.endswith(out) and bool(proc.stdout) == bool(out), proc.stdout


# ── the dev1 report pass hands the venue's knob input to the decider ─────────────────────────────


def _watchdog_report_argv(tmp_path, extra=None):
    fake = tmp_path / "fake_report.py"
    fake.write_text("import sys\nprint('ARGV ' + ' | '.join(sys.argv[1:]))\n")
    env = {
        "PATH": "/usr/bin:/bin",
        "HOME": os.environ.get("HOME", str(tmp_path)),
        "AVSYNC_VENUES": "pp",
        "AVSYNC_REPORT_STATE_FILE": str(tmp_path / "report-state.json"),
        "AVSYNC_REPORT_SCRIPT": str(fake),
        "AVSYNC_REPORT_FETCH_CMD": "printf '1\\tmeasured: x\\n'",
        # pp forced AWAY (no live probe): the report pass still runs for an away venue.
        "OBS_FLEET_HOME": "stream-snv",
    }
    env.update(extra or {})
    proc = subprocess.run(
        ["bash", str(_WATCHDOG), "--dry-run"], env=env, capture_output=True, text=True
    )
    assert proc.returncode == 0, proc.stderr
    argv = [ln for ln in proc.stderr.splitlines() if "WOULD post report message" in ln]
    assert len(argv) == 1, proc.stderr
    return argv[0]


def test_watchdog_report_pass_passes_the_venue_knob_input(tmp_path):
    line = _watchdog_report_argv(tmp_path)
    assert "--knob-input | JXS PGM src" in line
    assert "--pins-box | stream-pp" in line and "--pins-state | " in line


def test_watchdog_report_pass_without_a_knob_input_passes_no_flag(tmp_path):
    # A venue whose stream box has no fact file (a declared Windows row): no --knob-input, the report
    # still runs under the watchdog's `set -u` with an empty argument array.
    facts = tmp_path / "facts"
    facts.mkdir()
    line = _watchdog_report_argv(tmp_path, {
        "STRIH_BOXES_DIR": str(facts),
        "AVSYNC_DECLARED_STREAM_VENUES": "pp|stream-pp|stream-pp",
    })
    assert "--knob-input" not in line, line
    assert "--state" in line and "--rows" in line, line
