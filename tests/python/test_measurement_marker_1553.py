"""issue 1553 (11.12.2026): the measurement-audio watchdog must page a MISSING sync marker, not only silence.

From 10.12. 22:43 to 11.12. 06:09 the watchdog logged `verdict=PRESENT peak_db=-25.7` every minute while
the program-audio guard on stream-snv (:8891/program-audio.json) read FOREIGN with 0 markers decoded: the
marker cable's 3.5 mm jack was out of cam2 and the mbc feed carried another open channel (Hand4). A level
cannot tell a marker from a foreign signal; the guard's decode can. In TEST mode the watchdog therefore also
reads the guard: MEASUREMENT = marker OK; a fresh FOREIGN or SILENT = the marker is missing -> page after the
usual 2-pass confirm; a stale, unreadable or UNKNOWN guard read = no reading, hold (never a page).
"""
import json
import os
import pathlib
import stat
import subprocess
import sys

_REPO = pathlib.Path(__file__).resolve().parents[2]
_WATCHDOG = _REPO / "scripts" / "measurement-audio-alert-watchdog.sh"
sys.path.insert(0, str(_REPO / "scripts"))
import measurement_audio_decision as mad  # noqa: E402

_FOREIGN = {"verdict": "FOREIGN", "age_s": 1.5, "rms_dbfs": -44.4, "markers_decoded": 0, "marker_chain": 0,
            "cg": {"advisory": {"text": "cg strict (mbc proof: not hand1 sync only (open ['Hand1sync #', 'Hand4 #']), "
                                        "program tree: mbc only)"}}}
_OK = {"verdict": "MEASUREMENT", "age_s": 0.8, "rms_dbfs": -23.4, "markers_decoded": 8, "marker_chain": 8}


def test_measurement_is_marker_ok():
    assert mad.marker_verdict(json.dumps(_OK))[0] == "MARKER_OK"


def test_a_fresh_foreign_read_is_a_missing_marker_naming_the_open_channels():
    verdict, reason = mad.marker_verdict(json.dumps(_FOREIGN))
    assert verdict == "NO_MARKER"
    assert "FOREIGN" in reason and "markers 0" in reason and "Hand4" in reason, reason


def test_a_fresh_silent_read_is_a_missing_marker():
    # the sampler's real SILENT payload: MarkerSpan.push clears the span on a silent window, so both counts
    # are null (review 11.12.2026: a `markers_decoded: 0` SILENT read never occurs)
    silent = {**_OK, "verdict": "SILENT", "rms_dbfs": -75.0, "markers_decoded": None, "marker_chain": None}
    assert mad.marker_verdict(json.dumps(silent))[0] == "NO_MARKER"


def test_a_foreign_read_whose_marker_still_decodes_is_no_missing_marker():
    # live 11.12. 09:54:40, the stream OBS restarting: FOREIGN only because the guard could not read the
    # program tree, 7 markers decoded -- the marker is there, so this arm must not call it missing
    assert mad.marker_verdict(json.dumps({**_FOREIGN, "markers_decoded": 7, "marker_chain": 7}))[0] == "MARKER_OK"
    # no full marker span yet (both counts null) is no reading
    assert mad.marker_verdict(json.dumps({**_FOREIGN, "markers_decoded": None, "marker_chain": None}))[0] == "UNKNOWN"


def test_a_foreign_read_with_stray_marker_words_but_no_chain_is_a_missing_marker():
    # review 11.12.2026: in-band audio (music, noise on an open Hand4) yields CRC-valid marker words now and
    # then, so markers_decoded > 0 with the jack out of cam2. Only a chain of MARKER_CHAIN_MIN consecutive
    # markers is the sync marker; the raw word count is diagnostics.
    jack_out = {**_FOREIGN, "markers_decoded": 3, "marker_chain": 0}
    assert mad.marker_verdict(json.dumps(jack_out))[0] == "NO_MARKER"
    short = {**_FOREIGN, "markers_decoded": 5, "marker_chain": 3}
    assert mad.marker_verdict(json.dumps(short))[0] == "NO_MARKER"


def test_the_chain_minimum_is_the_samplers_own():
    import program_audio
    assert mad.MARKER_CHAIN_MIN == program_audio.MARKER_CHAIN_MIN


def test_stale_unknown_and_garbage_reads_hold():
    assert mad.marker_verdict(json.dumps({**_FOREIGN, "age_s": 120}))[0] == "UNKNOWN"
    assert mad.marker_verdict(json.dumps({**_FOREIGN, "verdict": "UNKNOWN"}))[0] == "UNKNOWN"
    assert mad.marker_verdict(json.dumps({**_FOREIGN, "age_s": None}))[0] == "UNKNOWN"
    assert mad.marker_verdict("")[0] == "UNKNOWN"
    assert mad.marker_verdict("not json")[0] == "UNKNOWN"
    assert mad.marker_verdict("[1, 2]")[0] == "UNKNOWN"


def test_the_cli_reads_the_guard_json_on_stdin():
    r = subprocess.run([sys.executable, str(_REPO / "scripts" / "measurement_audio_decision.py"), "marker"],
                       input=json.dumps(_FOREIGN), capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    assert "verdict=NO_MARKER" in r.stdout and "reason=" in r.stdout, r.stdout


def _exe(path, text):
    path.write_text(text)
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return path


def _run(tmp_path, guard):
    """One dry-run pass with a loud level (PRESENT) and the given guard JSON; the rig-mode probe fails
    (UNKNOWN = proceed as TEST). The state dir persists between calls, so two calls = two passes."""
    bindir = tmp_path / "bin"
    bindir.mkdir(exist_ok=True)
    _exe(bindir / "sshpass", "#!/usr/bin/env bash\nexit 255\n")
    fetch = _exe(tmp_path / "fetch.sh", "#!/usr/bin/env bash\nprintf 'meter_present=1\\npeak_db=-25.7\\n'\n")
    (tmp_path / "guard.json").write_text(json.dumps(guard))
    gfetch = _exe(tmp_path / "guard.sh", f"#!/usr/bin/env bash\ncat '{tmp_path / 'guard.json'}'\n")
    env = dict(os.environ)
    env.update({
        "PATH": f"{bindir}:{os.environ['PATH']}",
        "MEASUREMENT_AUDIO_FETCH_CMD": str(fetch),
        "MEASUREMENT_MARKER_GUARD_FETCH_CMD": str(gfetch),
        "MEASUREMENT_AUDIO_ALERT_STATE_DIR": str(tmp_path),
        "MEASUREMENT_AUDIO_WS_HOST": "192.0.2.1",
        "RIG_MODE_PROBE_TIMEOUT": "2",
    })
    return subprocess.run(["bash", str(_WATCHDOG), "--dry-run"], capture_output=True, text=True,
                          env=env, timeout=60)


def test_the_watchdog_pages_a_missing_marker_while_the_level_reads_present(tmp_path):
    first = _run(tmp_path, _FOREIGN)
    second = _run(tmp_path, _FOREIGN)
    out = first.stderr + second.stderr
    assert second.returncode == 0, out
    assert "verdict=PRESENT" in out, out          # the level arm alone would have stayed quiet
    assert "marker (issue 1553): verdict=NO_MARKER" in out, out
    assert "WOULD" in second.stderr and "marker" in second.stderr.lower(), second.stderr
    assert "Hand4" in second.stderr, second.stderr


def test_a_healthy_marker_never_pages(tmp_path):
    out = _run(tmp_path, _OK).stderr + _run(tmp_path, _OK).stderr
    assert "marker (issue 1553): verdict=MARKER_OK" in out, out
    assert "NO_MARKER" not in out, out
