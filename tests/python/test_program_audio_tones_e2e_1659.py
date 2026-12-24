"""issue 1659: the E2E switches cam2's quiet tones on before the recording, off after it, and judges both recordings.

The real lib with a small cam2 made here: `ssh` runs the text it gets on this computer, on files of this test.
"""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
LIB = REPO / "scripts/lib/program-audio-tones.sh"
E2E = REPO / "scripts/recording-e2e.sh"


@pytest.fixture
def rig(tmp_path):
    (tmp_path / "bin").mkdir()
    (tmp_path / "out").mkdir()

    def tool(name, body):
        p = tmp_path / "bin" / name
        p.write_text("#!/bin/bash\n%s\n" % body)
        p.chmod(0o755)

    tool("sshpass", 'while [ "$1" != ssh ]; do shift; done; exec "$@"')
    tool("ssh", 'echo "$*" >> "%s"; bash -c "${@: -1}"' % (tmp_path / "ssh.log"))
    judge = tmp_path / "here"
    judge.mkdir()

    def verdicts(**by_box):
        (judge / "program_audio_tones.py").write_text(
            "import json,sys\nd=%r\nk='strih' if 'strih' in sys.argv[1] else 'stream'\n"
            "print(json.dumps({'verdict':d[k],'channels':[{'verdict':d[k],'reason':'because','events':[]}]}))\n"
            "sys.exit({'PASS':0,'FAIL':1}.get(d[k],2))\n" % by_box)

    class Rig:
        dir, out, here = tmp_path, tmp_path / "out", judge
        request, log = tmp_path / "rig-pilot-tones", tmp_path / "rig-pilot-tones.csv"

        def run(self, script, **env):
            e = dict(os.environ, PATH="%s:%s" % (tmp_path / "bin", os.environ["PATH"]), CAM_PW="x",
                     PROGRAM_AUDIO_TONES_REQUEST=str(self.request), PROGRAM_AUDIO_TONES_LOG=str(self.log),
                     PROGRAM_AUDIO_TONES_WAIT_S="2", **env)
            return subprocess.run(["bash", "-c", 'set -euo pipefail\n. "%s"\n%s' % (LIB, script)],
                                  capture_output=True, text=True, env=e, timeout=60)

    r = Rig()
    r.verdicts, r.tool = verdicts, tool
    r.log.write_text("event,ts_ns,samples,detail\nstart,1,0,\non,2,0,old\noff,3,0,\n")
    return r


def painter(rig, row):
    """A painter that answers the next request with ROW."""
    return '( for _ in $(seq 40); do [ -s "%s" ] && { echo "%s" >> "%s"; break; }; sleep 0.05; done ) & ' % (
        rig.request, row, rig.log)


def test_on_waits_for_the_painters_own_row(rig):
    r = rig.run(painter(rig, "on,99,0,") + 'program_audio_tones_on 10.0.0.2 900')
    assert r.returncode == 0 and "tones are on" in r.stdout, r.stdout + r.stderr
    assert rig.request.read_text().split()[0] == "900"


@pytest.mark.parametrize("row", ["refused,99,0,bad", ""])
def test_a_refused_or_silent_painter_is_a_warning_and_leaves_no_request(rig, row):
    r = rig.run((painter(rig, row) if row else "") + 'program_audio_tones_on 10.0.0.2 900; echo rc=$?')
    assert "rc=0" in r.stdout and "WARNING" in r.stderr
    assert not rig.request.exists()


def test_off_removes_the_request_and_keeps_the_painters_rows(rig):
    rig.request.write_text("900\n")
    r = rig.run('program_audio_tones_off 10.0.0.2 "%s"' % rig.out)
    assert r.returncode == 0 and not rig.request.exists()
    assert "on,2,0,old" in (rig.out / "program-audio-tones.csv").read_text()


def gate(rig, strih="/rec/strih a.mkv", stream="/rec/stream.mp4", dante=0):
    (rig.out / "verdict.json").write_text('{"overall_pass": true}')
    (rig.here / "dante_loss_figures.py").write_text("import sys; sys.exit(%d)" % dante)
    r = rig.run('_program_audio_tones_fetch() { echo sound > "$3"; }\n'
                'program_audio_tones_gate "%s" 1.1.1.1 "%s" 2.2.2.2 "%s" "%s" "%s"' % (
                    rig.here, strih, stream, rig.out, rig.out / "verdict.json"))
    return r, json.loads((rig.out / "verdict.json").read_text())["program_audio_tones"]


def test_both_recordings_whole_pass(rig):
    rig.verdicts(strih="PASS", stream="PASS")
    r, block = gate(rig)
    assert r.returncode == 0, r.stderr
    assert block["verdict"] == "PASS" and set(block["recordings"]) == {"strih", "stream"}


@pytest.mark.parametrize("strih,stream,want", [("PASS", "FAIL", "FAIL"), ("FAIL", "PASS", "FAIL"), ("UNKNOWN", "PASS", "UNKNOWN")])
def test_anything_else_fails_the_run_and_names_the_recording(rig, strih, stream, want):
    rig.verdicts(strih=strih, stream=stream)
    r, block = gate(rig)
    assert r.returncode == 1 and block["verdict"] == want
    assert ("strih" if strih != "PASS" else "stream") in r.stdout


def test_a_missing_recording_fails_the_run(rig):
    rig.verdicts(strih="PASS", stream="PASS")
    r, block = gate(rig, stream="")
    assert r.returncode == 1 and block["verdict"] == "UNKNOWN"


def test_a_lost_block_on_mbc_or_foh_fails_the_run_with_whole_recordings(rig):
    rig.verdicts(strih="PASS", stream="PASS")
    r, block = gate(rig, dante=1)
    assert r.returncode == 1 and block["verdict"] == "PASS"


def test_the_marks_ask_both_devices_and_a_failed_read_does_not_stop_the_run(rig):
    (rig.here / "dante_loss_figures.py").write_text("import sys; print(sys.argv[1:]); sys.exit(3)")
    r = rig.run('dante_loss_mark "%s" "%s" after; echo went on' % (rig.here, rig.out), DANTE_LOSS_SETTLE_S="0")
    assert "went on" in r.stdout and "dante-loss-after.json" in r.stdout and "WARNING" in r.stderr
    assert "mbc-snv=mbc.lan/" in r.stdout and "band-snv=fohabl.lan/" in r.stdout


def test_a_hole_of_cam2s_own_card_is_named(rig):
    rig.verdicts(strih="FAIL", stream="FAIL")
    (rig.out / "program-audio-tones.csv").write_text("event,ts_ns,samples,detail\nunderrun,5,480,\n")
    _, block = gate(rig)
    assert block["cam2_underruns"] == 1


def test_the_e2e_uses_it():
    s = E2E.read_text()
    on, rec = s.index('program_audio_tones_on "$PAINTER_IP"'), s.index("\npython3 \"$HERE/obs_phase2.py\" record --host \"$STRIH\"  --action start")
    assert on < rec < s.index("STREAM_HOST_PATH=$(", rec) < s.index('program_audio_tones_off "$PAINTER_IP" "$OUTDIR"')
    cleanup = s[s.index("#649 StopRecord FIRST"):s.index("#281 Fix#3: clear the rig-active heartbeat")]
    assert "program_audio_tones_off" in cleanup
    before, after = (s.index('\ndante_loss_mark "$HERE" "$OUTDIR" %s' % w) for w in ("before", "after"))
    assert before < rec < s.index("STREAM_HOST_PATH=$(", rec) < after
    assert s.count("if ! program_audio_tones_gate ") == 2   # the execute path and the legacy one


def test_the_report_names_a_hole_and_makes_the_run_red():
    sys.path.insert(0, str(REPO / "scripts"))
    import e2e_report_program_audio as rep
    ok = {"verdict": "PASS", "channels": [{"verdict": "PASS", "events": []}]}
    bad = {"verdict": "FAIL", "channels": [{"verdict": "FAIL", "events": [{"t": 1.0}, {"t": 2.0}]}]}
    red = {"program_audio_tones": {"verdict": "FAIL", "recordings": {"strih": ok, "stream": bad}, "cam2_underruns": 0}}
    assert rep.blocks(red) and "nahrávka streamu: 2 dier" in rep.summary_label(red) and "strihu" not in rep.summary_label(red)
    green = {"program_audio_tones": {"verdict": "PASS", "recordings": {"strih": ok, "stream": ok}}}
    assert not rep.blocks(green) and rep.summary_label(green) is None and "PASS" in rep.section(green)
    assert not rep.blocks({}) and rep.section({}) is None
