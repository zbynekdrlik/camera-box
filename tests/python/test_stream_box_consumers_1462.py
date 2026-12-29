"""issue 1462 -- the Windows-only stream-box steps of rig-mode.sh and recording-e2e.sh, now chosen by
the box's fleet class (scripts/lib/stream-box.sh). Each test RUNS the real code: rig-mode.sh is
sourced (its #901 checks sit above the source guard), a recording-e2e.sh step is cut out between two
count-1 anchors and run under the caller's `set -euo pipefail`. Behind them a fake `sshpass` plays the
stream box (tests/python/stream_box_fakes_1462.py) and a PATH `python3` fakes only obs_phase2.py
(anything else runs the real interpreter), so nothing leaves this host. Linux = the default fleet
(stream-snv is linux-genlock); Windows = an OBS_FLEET override, which must keep the PowerShell text.
Tier-0: no rig, no network, no cargo.
"""
import json
import os
import pathlib
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from stream_box_fakes_1462 import calls, ffmpeg_calls, make_rig  # noqa: E402
import vban_leg_fakes_1439 as fk  # noqa: E402
# issue 1584: strih-snv's address is read from its fact (the SNV renumber), never typed here.
from snv_facts_1584 import STRIH_SNV, STREAM_SNV  # noqa: E402

REPO = pathlib.Path(__file__).resolve().parents[2]
SCRIPTS = REPO / "scripts"
RIG = SCRIPTS / "rig-mode.sh"
STRIH_ROW = f"strih-snv|{STRIH_SNV}|linux-genlock|always"
WIN_STREAM_FLEET = STRIH_ROW + f"\nstream-snv|{STREAM_SNV}|windows-genlock|always"
REC_LX = "/home/newlevel/2026-10-23 01-23-45.mkv"
REC_WIN = "C:\\Users\\newlevel\\Videos\\2026-10-23 01-23-45.mkv"

# PATH python3: fakes obs_phase2.py (record start / stop / status, mbc-input-check) and logs its
# argv; anything else is the real interpreter.
_PY = r'''
import json, os, sys
a = sys.argv[1:]
if a and a[0].endswith("obs_phase2.py"):
    with open(os.environ["FAKE_PY_LOG"], "a") as f:
        f.write(json.dumps(a[1:]) + "\n")
    if "record" in a and "stop" in a:
        print(os.environ.get("FAKE_REC_PATH", ""))
    elif "record" in a and "status" in a:
        sys.exit(int(os.environ.get("FAKE_WS_RC", "0")))
    elif "mbc-input-check" in a:
        print("PASS: fake mbc check")
        sys.exit(int(os.environ.get("FAKE_MBC_RC", "0")))
    sys.exit(0)
os.execv(sys.executable, [sys.executable] + a)
'''


def _rig(tmp_path):
    rig = make_rig(tmp_path)
    py = rig["dev1"] / "python3"
    py.write_text("#!%s\n%s" % (sys.executable, _PY))
    py.chmod(0o755)
    rig["py_log"] = tmp_path / "py.log"
    rig["env"]["FAKE_PY_LOG"] = str(rig["py_log"])
    return rig


def _py_calls(rig):
    p = rig["py_log"]
    return [json.loads(x) for x in p.read_text().splitlines()] if p.exists() else []


def _drive(tmp_path, rig, text, env=None):
    e = dict(rig["env"])
    e.update(env or {})
    driver = tmp_path / "driver.sh"
    driver.write_text(text)
    return subprocess.run(["bash", str(driver)], capture_output=True, text=True, env=e, cwd=str(REPO), timeout=120)


# --- rig-mode.sh #901 item 2: the mbc transport -----------------------------------------------------

def _rig_mode(tmp_path, rig, body, env=None):
    return _drive(tmp_path, rig, 'set -euo pipefail\n. "%s"\nsleep() { :; }\n%s\n' % (RIG, body), env)


def test_rig_mode_grades_the_linux_stream_box_mbc_as_the_vban_source(tmp_path):
    # stream-snv's VBAN rollback shape (issue 1495 moved it to Dante: the next test)
    import vban_leg_fakes_1439 as fk
    rig = _rig(tmp_path)
    p = _rig_mode(tmp_path, rig, "verify_mbc_dante_transport; echo AFTER", env={"STRIH_BOXES_DIR": fk.pre_1495_boxes_dir()})
    assert p.returncode == 0, p.stderr
    assert "AFTER" in p.stdout
    (argv,) = [c for c in _py_calls(rig) if c[:1] == ["mbc-input-check"]]
    assert argv[argv.index("--host") + 1] == STREAM_SNV and argv[argv.index("--input") + 1] == "mbc"
    assert argv[argv.index("--vban-stream") + 1] == "stream" and argv[argv.index("--vban-port") + 1] == "6980"


def test_rig_mode_grades_a_dante_stream_box_mbc_as_the_dante_input(tmp_path):
    # issue 1495: the real stream-snv takes its program from its Dante device (stream-snv-obs, issue 1570)
    rig = _rig(tmp_path)
    p = _rig_mode(tmp_path, rig, "verify_mbc_dante_transport; echo AFTER")
    assert p.returncode == 0, p.stderr
    assert "AFTER" in p.stdout and "Dante-input check" in p.stdout and "'stream-snv-obs'" in p.stdout
    (argv,) = [c for c in _py_calls(rig) if c[:1] == ["mbc-input-check"]]
    assert argv[argv.index("--host") + 1] == STREAM_SNV and argv[argv.index("--input") + 1] == "mbc"
    assert argv[argv.index("--dante-device") + 1] == "stream-snv-obs"
    assert "--vban-stream" not in argv and "--vban-port" not in argv


def test_rig_mode_a_failed_dante_input_check_ends_test(tmp_path):
    rig = _rig(tmp_path)
    p = _rig_mode(tmp_path, rig, "verify_mbc_dante_transport; echo AFTER", env={"FAKE_MBC_RC": "1"})
    assert p.returncode != 0 and "AFTER" not in p.stdout
    assert [c for c in _py_calls(rig) if c[:1] == ["mbc-input-check"] and "--dante-device" in c]


def test_rig_mode_keeps_the_dante_check_on_a_windows_stream_box(tmp_path):
    rig = _rig(tmp_path)
    p = _rig_mode(tmp_path, rig, "verify_mbc_dante_transport; echo AFTER", env={"OBS_FLEET": WIN_STREAM_FLEET})
    assert p.returncode == 0, p.stderr
    (argv,) = [c for c in _py_calls(rig) if c[:1] == ["mbc-input-check"]]
    assert "--vban-stream" not in argv and "--vban-port" not in argv
    assert "mbc Dante-transport check (device bound + unmuted)" in p.stdout


def test_rig_mode_a_failed_mbc_check_still_ends_test(tmp_path):
    rig = _rig(tmp_path)
    p = _rig_mode(tmp_path, rig, "verify_mbc_dante_transport; echo AFTER", env={"FAKE_MBC_RC": "1"})
    assert p.returncode != 0 and "AFTER" not in p.stdout


def test_rig_mode_refuses_an_input_name_the_box_facts_do_not_declare(tmp_path):
    rig = _rig(tmp_path)
    p = _rig_mode(tmp_path, rig, "verify_mbc_dante_transport; echo AFTER", env={"MBC_INPUT_NAME": "Zvuk z mixu"})
    assert p.returncode != 0 and "AFTER" not in p.stdout
    assert "'Zvuk z mixu'" in p.stderr and "'mbc'" in p.stderr and "STRIH_PROGRAM_AUDIO_INPUT" in p.stderr
    assert not [c for c in _py_calls(rig) if c[:1] == ["mbc-input-check"]]


def test_rig_mode_takes_an_input_name_with_spaces_from_the_facts(tmp_path):
    # stream-pp's program-audio input is `Zvuk z mixu`: the name comes last in the expectation and
    # reaches the check whole
    rig = _rig(tmp_path)
    # issue 1536: stream-pp takes Dante now; its VBAN rollback shape keeps the spaced-name case
    # issue 1584 review: rig-mode refuses a fleet table without strih-snv, so the override carries its row
    env = {"OBS_FLEET": STRIH_ROW + "\nstream-pp|10.77.8.204|linux-genlock|always", "STREAM_IP": "10.77.8.204",
           "MBC_INPUT_NAME": "Zvuk z mixu", "STRIH_BOXES_DIR": fk.pp_pre_1536_boxes_dir()}
    p = _rig_mode(tmp_path, rig, "verify_mbc_dante_transport; echo AFTER", env=env)
    assert p.returncode == 0, p.stderr
    (argv,) = [c for c in _py_calls(rig) if c[:1] == ["mbc-input-check"]]
    assert argv[argv.index("--input") + 1] == "Zvuk z mixu"
    assert argv[argv.index("--vban-stream") + 1] == "stream" and argv[argv.index("--vban-port") + 1] == "6980"


def test_rig_mode_refuses_a_linux_stream_box_without_facts_before_any_read(tmp_path):
    rig = _rig(tmp_path)
    p = _rig_mode(tmp_path, rig, "verify_mbc_dante_transport; echo AFTER",
                  env={"OBS_FLEET": STRIH_ROW + "\nstream-zz|192.0.2.10|linux-genlock|always", "STREAM_IP": "192.0.2.10"})
    assert p.returncode != 0 and "AFTER" not in p.stdout
    assert "stream-zz" in p.stderr
    assert not [c for c in _py_calls(rig) if c[:1] == ["mbc-input-check"]]


# --- rig-mode.sh #901 item 1: the measurement-audio arrival -----------------------------------------

_AUDIO_ENV = {"AUDIO_CHAIN_PROBE_SECS": "0", "AUDIO_CHAIN_PARSE_RETRIES": "1", "STREAM_PW": "s3cret"}


def test_rig_mode_reads_the_level_on_the_linux_stream_box_with_bash(tmp_path):
    rig = _rig(tmp_path)
    p = _rig_mode(tmp_path, rig, "verify_measurement_audio_arrives; echo AFTER",
                  env=dict(_AUDIO_ENV, FAKE_REC_PATH=REC_LX, FAKE_MAX_DB="-12.3"))
    assert p.returncode == 0, p.stderr
    assert "AUDIBLE (max_volume -12.3 dB" in p.stdout and "AFTER" in p.stdout
    (ff,) = ffmpeg_calls(rig)
    assert ff[ff.index("-i") + 1] == REC_LX
    c = calls(rig)
    assert all("ps" not in x for x in c), "no PowerShell to a Linux box"
    assert [x["target"] for x in c] == [f"newlevel@{STREAM_SNV}"] * 2
    assert c[1]["remote"] == "rm -f -- '%s'" % REC_LX


def test_rig_mode_a_dead_chain_on_the_linux_box_still_fails_test(tmp_path):
    rig = _rig(tmp_path)
    p = _rig_mode(tmp_path, rig, "verify_measurement_audio_arrives; echo AFTER",
                  env=dict(_AUDIO_ENV, FAKE_REC_PATH=REC_LX, FAKE_MAX_DB="-91.0"))
    assert p.returncode != 0 and "AFTER" not in p.stdout
    assert "-91.0" in p.stderr


def test_rig_mode_keeps_the_powershell_text_on_a_windows_stream_box(tmp_path):
    rig = _rig(tmp_path)
    p = _rig_mode(tmp_path, rig, "verify_measurement_audio_arrives; echo AFTER",
                  env=dict(_AUDIO_ENV, OBS_FLEET=WIN_STREAM_FLEET, FAKE_REC_PATH=REC_WIN,
                           FAKE_WIN_REPLY="[Parsed_volumedetect_0 @ 0x1] max_volume: -12.3 dB\r\n"))
    assert p.returncode == 0, p.stderr
    assert "AUDIBLE (max_volume -12.3 dB" in p.stdout
    ps = [x["ps"] for x in calls(rig)]
    assert ps == ['ffmpeg -hide_banner -nostats -i "%s" -af volumedetect -f null NUL 2>&1' % REC_WIN,
                  'Remove-Item -Force -ErrorAction SilentlyContinue -LiteralPath "%s"' % REC_WIN]
    assert ffmpeg_calls(rig) == []


# --- recording-e2e.sh steps, cut out and run --------------------------------------------------------


# --- recording-e2e.sh [0/8]: the stream session-visibility gate -------------------------------------


# --- recording-e2e.sh [0/8]: the dantesync version-parity routing -----------------------------------


# --- the bundle-state self-heal class ---------------------------------------------------------------


# --- the two scripts source the lib -----------------------------------------------------------------

