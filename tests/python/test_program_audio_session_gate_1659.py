"""issue 1659: the release test refuses, before it records, an OBS session that has already lost sound.

The gate at the end counts the whole session (owner 18.11.2026). On 25.12.2026 stream-snv's OBS had run since the
morning before, two installs on the sender had left holes in it, and the run went red 90 minutes later for that alone.
The lines are that session's own (tests/fixtures/program_audio_continuity_1439/stream-snv-2026-12-2*)."""
import re
import subprocess
from pathlib import Path

import pytest
from snv_facts_1584 import STREAM_SNV, STRIH_SNV

REPO = Path(__file__).resolve().parents[2]
LIB = REPO / "scripts/lib/program-audio-continuity.sh"
FIX = REPO / "tests/fixtures/program_audio_continuity_1439"
HEAD = (FIX / "stream-snv-2026-12-24-head.txt").read_text()
LOST = (FIX / "stream-snv-2026-12-25-status.txt").read_text()
CLEAN = re.sub(r"\b(rx_holes|underruns|rebootstraps)=\d+", r"\1=0", LOST)


def _reader(path, lines, start=HEAD):
    log, head = path.with_suffix(".log"), path.with_suffix(".head")
    log.write_text("x\n" * 3000 + lines)
    head.write_text(start)
    path.write_text(f"""#!/usr/bin/env bash
case "$1" in
  mark) printf '2026-12-24 05-38-13.txt\\t%s\\n' "$(wc -l < '{log}')" ;;
  count) wc -l < '{log}' ;;
  dantehead) cat '{head}' ;;
  slice) printf '#newest\\t2026-12-24 05-38-13.txt\\n'; tail -n +"$4" '{log}' ;;
  since) tail -n +"$(($3 + 1))" '{log}' ;;
esac
""")
    path.chmod(0o755)
    return path


def _gate(tmp_path, stream, strih, start=HEAD):
    r = subprocess.run(
        ["bash", "-c", f'set -euo pipefail\n. "{REPO}/scripts/lib/obs-fleet.sh"\n. "{LIB}"\n'
                       f'rc=0; program_audio_session_gate "{REPO}/scripts" {STREAM_SNV} {STRIH_SNV} || rc=$?; echo "rc=$rc"'],
        capture_output=True, text=True, timeout=60,
        env={"PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": str(tmp_path),
             "PROGRAM_AUDIO_CONTINUITY_READ_CMD": str(_reader(tmp_path / "a", stream, start)),
             "PROGRAM_AUDIO_CONTINUITY_STRIH_READ_CMD": str(_reader(tmp_path / "b", strih))})
    assert r.returncode == 0, r.stderr
    return r


@pytest.mark.parametrize("stream,strih,host", [(LOST, CLEAN, STREAM_SNV), (CLEAN, LOST, STRIH_SNV)],
                         ids=["stream", "strih"])
def test_a_session_that_lost_sound_stops_the_run_and_names_the_box(tmp_path, stream, strih, host):
    r = _gate(tmp_path, stream, strih)
    assert "rc=1" in r.stdout
    err = [ln for ln in r.stderr.splitlines() if ln.startswith("ERROR")]
    assert len(err) == 1 and f"restart OBS on {host}" in err[0]
    assert "rx_holes=+1293760" in err[0] and "underruns=+44" in err[0] and "rebootstraps=+5" in err[0]


def test_two_clean_sessions_go_on(tmp_path):
    r = _gate(tmp_path, CLEAN, CLEAN)
    assert "rc=0" in r.stdout and r.stderr == "" and r.stdout.count("no sound lost") == 2


def test_the_start_of_obs_is_not_counted(tmp_path):
    """Owner 1.12.2026 (issue 1569): what is lost inside the 60 s start settle is no loss of the session."""
    start = re.sub(r"\brx_holes=\d+", "rx_holes=1293760", HEAD)
    only_start = re.sub(r"\b(underruns|rebootstraps)=\d+", r"\1=0", LOST)
    assert "rc=0" in _gate(tmp_path, only_start, CLEAN, start).stdout


def test_a_head_that_ends_inside_the_start_is_no_clean_session(tmp_path):
    """The last line must not become the baseline it is compared with."""
    short = "".join(HEAD.splitlines(keepends=True)[:12])
    r = _gate(tmp_path, LOST, CLEAN, short)
    assert "rc=1" in r.stdout and "rx_holes=+1293760" in r.stderr
    assert "rc=0" in _gate(tmp_path, CLEAN, CLEAN, short).stdout


def test_a_log_that_cannot_be_read_warns_and_goes_on(tmp_path):
    r = _gate(tmp_path, "nothing of the device\n", CLEAN)
    assert "rc=0" in r.stdout and "WARNING" in r.stderr and "the gate at the end decides" in r.stderr


def test_the_run_asks_before_it_records():
    t = (REPO / "scripts/recording-e2e.sh").read_text()
    call = 'program_audio_session_gate "$HERE" "$STREAM" "$STRIH" || exit 1'
    assert t.count(call) == 1
    assert t.index("rig_pin_conformance_gate \"$HERE\"") < t.index(call) < t.index("\nyoutube_leg_start ")
