"""issue 1459 + 1591: the A/V advice names the venue's knob, wired from the venue table to both
messages. issue 1459 named the program AUDIO sync offset; issue 1591 (owner 12.12.2026) made it the
program VIDEO input's delay (`JXS PGM src`): the audio keeps its delay for the sample resend reserve.

The venue table (scripts/lib/avsync-venues.sh avsync_venue_video_input) names the input, the dev2
measurer hands it to av_sync_measure.py as `--knob-input`, the dev1 report pass to avsync_report.py.
The text itself (both signs, the target) is pinned by test_avsync_message_1591.py.
"""

import json
import os
import pathlib
import subprocess
import sys
import types

_ROOT = pathlib.Path(__file__).resolve().parents[2]
_SCRIPTS = _ROOT / "scripts"
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))

import av_sync_measure  # noqa: E402
import avsync_report as ar  # noqa: E402

_VENUES = _SCRIPTS / "lib" / "avsync-venues.sh"
_MEASURER = _SCRIPTS / "avsync-measure-dev2.sh"
_WATCHDOG = _SCRIPTS / "avsync-heartbeat-alert-watchdog.sh"

def _bash(script, args=(), env_extra=None):
    env = {"PATH": "/usr/bin:/bin", "HOME": "/nonexistent-home-1459"}
    if env_extra:
        env.update(env_extra)
    proc = subprocess.run(
        ["bash", "-c", script, "harness", *args], env=env, capture_output=True, text=True
    )
    return proc


# ── av_sync_measure: the verdict line carries the knob input ─────────────────────────────────────


def _one(monkeypatch, tmp_path, capsys, offset_frames, knob):
    media = tmp_path / "clip.mp4"
    media.write_bytes(b"x")
    monkeypatch.setattr(av_sync_measure, "measure", lambda *a, **k: [(offset_frames, 8.0, None)])
    monkeypatch.setattr(av_sync_measure, "deliver_alert", lambda *a, **k: None)
    args = types.SimpleNamespace(
        grab=None, media=str(media), calibration_log=None, threshold_ms=30,
        outer_loop=False, webhook=None,
    )
    if knob is not None:
        args.knob_input = knob
    rc = av_sync_measure.one_measurement(args, tmp_path)
    assert rc == 0
    return capsys.readouterr().out.strip().splitlines()[-1]


def test_verdict_line_keeps_its_parsed_shape_and_names_the_knob(monkeypatch, tmp_path, capsys):
    line = _one(monkeypatch, tmp_path, capsys, 2, "JXS PGM src")
    assert "AV offset +2 fr (+80 ms) conf 8.0 :: Obraz mešká za zvukom o 80 ms" in line
    assert "UBRAŤ 80 ms oneskorenia obrazu „JXS PGM src“" in line


def test_verdict_line_for_late_sound(monkeypatch, tmp_path, capsys):
    line = _one(monkeypatch, tmp_path, capsys, -3, None)
    assert ":: Zvuk mešká za obrazom o 120 ms" in line and "PRIDAŤ 120 ms oneskorenia obrazu" in line


def test_measure_cli_accepts_knob_input():
    # The flag parses (the run then stops at the missing syncnet repo, before any measurement).
    proc = subprocess.run(
        [sys.executable, str(_SCRIPTS / "av_sync_measure.py"), "--media", "/nonexistent-1459",
         "--repo", "/nonexistent-repo-1459", "--knob-input", "mbc"],
        capture_output=True, text=True,
    )
    assert "unrecognized arguments" not in proc.stderr, proc.stderr
    assert "syncnet_python repo not found" in (proc.stderr + proc.stdout)


# ── avsync_report: the NESEDÍ advice carries the knob input ──────────────────────────────────────


def _measured(offset_ms, conf=6.0):
    fr = offset_ms // 40
    return (
        "measured: db=-5.0 [2026-10-26 19:00:59] AV offset {:+d} fr ({:+d} ms) conf {:.1f}"
        " :: x".format(fr, offset_ms, conf)
    )


def test_report_cli_passes_knob_input(tmp_path):
    start = 1_800_000_000
    rows = tmp_path / "rows.tsv"
    rows.write_text("".join(f"{start + i * 90}\t{_measured(-80)}\n" for i in range(15)))
    state = tmp_path / "state.json"
    proc = subprocess.run(
        [sys.executable, str(_SCRIPTS / "avsync_report.py"), "--state", str(state),
         "--rows", str(rows), "--now", str(start + 1201), "--knob-input", "JXS PGM src"],
        capture_output=True, text=True,
    )
    assert proc.returncode == 0, proc.stderr
    assert "PRIDAŤ 80 ms oneskorenia obrazu „JXS PGM src“" in proc.stdout, proc.stdout
    assert "k terajšej hodnote" in proc.stdout  # no value was given, and no read of it failed


def test_report_cli_reads_the_current_value_from_the_pager_state(tmp_path):
    start = 1_800_000_000
    now = start + 1201
    rows = tmp_path / "rows.tsv"
    rows.write_text("".join(f"{start + i * 90}\t{_measured(-120)}\n" for i in range(13)))
    pins = tmp_path / "pager.json"
    pins.write_text(json.dumps({"version": 1, "boxes": {}, "pins": {"stream-snv": {
        "run_id": "a", "own": False, "pending": [], "last_page": None, "read_at": now - 30,
        "values": {"latency:JXS PGM src": {"value": 893, "since": start - 9999, "read_at": now - 30}}}}}))
    proc = subprocess.run(
        [sys.executable, str(_SCRIPTS / "avsync_report.py"), "--state", str(tmp_path / "state.json"),
         "--rows", str(rows), "--now", str(now), "--knob-input", "JXS PGM src",
         "--pins-state", str(pins), "--pins-box", "stream-snv"], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr
    assert "z 893 ms na 1013 ms." in proc.stdout, proc.stdout


# ── the dev2 measurer passes the venue's knob input to av_sync_measure.py ────────────────────────


def _run_measure(tmp_path, knob):
    log = tmp_path / "py-argv.log"
    fake = tmp_path / "fake-python"
    fake.write_text(f'#!/bin/bash\nprintf "%s\\n" "$@" > "{log}"\necho ok\n')
    fake.chmod(0o755)
    body = (
        # the measurer parses its own argv when sourced: take ours first, then clear it.
        'set -euo pipefail\nscript="$1"; knob="$2"; set --\n. "$script"\n'
        f'PYTHON_BIN="{fake}"\nMEASURE_SCRIPT=/dev/null\n'
        f'LOCK_FILE="{tmp_path}/lock"\nLOCK_WAIT_S=2\nKNOB_INPUT="$knob"\n'
        "run_measure /dev/null >/dev/null\n"
    )
    p = _bash(body, (str(_MEASURER), knob), {"HOME": str(tmp_path)})
    assert p.returncode == 0, p.stderr
    return log.read_text().splitlines()


def test_measurer_passes_the_knob_input(tmp_path):
    argv = _run_measure(tmp_path, "Zvuk z mixu")
    assert "--knob-input" in argv
    assert argv[argv.index("--knob-input") + 1] == "Zvuk z mixu"


def test_measurer_without_a_knob_input_passes_no_flag(tmp_path):
    assert "--knob-input" not in _run_measure(tmp_path, "")


def test_measurer_resolves_the_knob_input_from_the_venue(tmp_path):
    body = (
        'set -euo pipefail\nscript="$1"; venue="$2"; set --\n. "$script"\nVENUE="$venue"\n'
        'avsync_venue_table_load\nresolve_venue_config\n'
        'printf "%s" "$KNOB_INPUT"\n'
    )
    p = _bash(body, (str(_MEASURER), "pp"), {"HOME": str(tmp_path)})
    assert p.returncode == 0, p.stderr
    assert p.stdout == "JXS PGM src"


# ── the dev1 report pass hands the venue's knob input to the decider ─────────────────────────────


def _watchdog_report_argv(tmp_path, extra=None):
    fake = tmp_path / "fake_report.py"
    fake.write_text("import sys\nprint('ARGV ' + ' | '.join(sys.argv[1:]))\n")
    env = {
        "PATH": "/usr/bin:/bin",
        "HOME": os.environ.get("HOME", str(tmp_path)),
        "AVSYNC_HEARTBEAT_HOST": "none",
        "AVSYNC_VENUES": "pp",
        "AVSYNC_HEARTBEAT_STATE_FILE": str(tmp_path / "hb.state"),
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
