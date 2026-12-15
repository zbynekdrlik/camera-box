"""Issue 1584 review: a box address that is missing fails BY NAME, never as an empty host passed on.

The lane moved every SNV PC address to its fact (the obs-fleet row, the strih box fact files). An `OBS_FLEET`
override is a whole table, so a test or ops table can lack a row. Every consumer that read the row used to
hand an EMPTY address on when it was missing: a mbc silence alarm that never fires (`WS_HOST=""`), an ssh to
`newlevel@`, a Windows-only planner whose class gate let `""` through, a decode that dials nobody.

What this pins (each case runs the real script or lib against a fleet table WITHOUT the row it needs):
  * the shared class gate refuses an empty host;
  * the avsync installer, the measurement-audio watchdog, rig-mode, the two verdict entry points and the avsync
    heartbeat transport stop with a named error and dial nothing;
  * the report-only genlock audit snapshot and the frozen-input watchdog name the missing row and read nothing
    with an empty host (both stay fail-open: a watchdog keeps watching, a report omits its section);
  * a static Dante leg (`static:<addr>/24`, SNV only) is refused on the rig address and in the rig /24, the same
    as the bare VBAN-leg address always was.
"""
import os
import subprocess
import sys
from pathlib import Path

import pytest
# issue 1584: stream-snv's address is read from its fact (the SNV renumber), never typed here.
from snv_facts_1584 import STREAM_SNV  # noqa: E402

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
SCRIPTS = ROOT / "scripts"
sys.path.insert(0, str(HERE))
import test_dante_leg_static_1584 as st  # noqa: E402

ONLY_STRIH = "strih-snv|10.77.9.202|linux-genlock|always"
ONLY_STREAM = f"stream-snv|{STREAM_SNV}|linux-genlock|always"

_SCRUB = ("OBS_FLEET", "OBS_FLEET_HOME", "STRIH_IP", "STREAM_IP", "STRIH", "STREAM", "STREAM_BOX", "STRIH_LX_BOX",
          "STREAM_LX_BOX", "STRIH_BOX", "STRIH_HOST", "STREAM_HOST", "MEASUREMENT_AUDIO_WS_HOST",
          "MEASUREMENT_AUDIO_FETCH_CMD", "GENLOCK_AUDIT_SNAPSHOT_READER_CMD", "AVSYNC_HEARTBEAT_HOST",
          "FROZEN_INPUT_RECEIVER", "FROZEN_INPUT_SENDER", "FROZEN_INPUT_STRIH_HOST", "FROZEN_INPUT_STREAM_HOST",
          "FROZEN_INPUT_SOURCES", "FROZEN_INPUT_ENUMERATE", "FROZEN_INPUT_PROBE_CMD", "FROZEN_INPUT_ENUMERATE_CMD",
          "FROZEN_INPUT_ALERT_STATE_FILE", "STRIH_BOXES_DIR", "E2E_PROGRAM_PATH", "CAMERA_STRIH_JXS_SET",
          "STRIH_PROG_SOURCE", "STREAM_PROG_SOURCE")

# a box tool that must never run: it logs its argv and fails
_DIAL = '#!/usr/bin/env bash\nprintf "%s %s\\n" "$(basename "$0")" "$*" >> "$DIAL_LOG"\nexit 1\n'


def _exe(path, body):
    path.write_text(body)
    path.chmod(0o755)
    return path


def _bin(tmp_path):
    b = tmp_path / "bin"
    b.mkdir()
    for tool in ("sshpass", "ssh", "scp"):
        _exe(b / tool, _DIAL)
    return b


def _env(tmp_path, extra):
    e = {k: v for k, v in os.environ.items() if k not in _SCRUB}
    e["PATH"] = "%s:%s" % (_bin(tmp_path), os.environ["PATH"])
    e["DIAL_LOG"] = str(tmp_path / "dial.log")
    e.update(extra)
    return e


def _run(tmp_path, argv, extra):
    return subprocess.run([str(a) for a in argv], capture_output=True, text=True, timeout=120,
                          env=_env(tmp_path, extra), cwd=str(ROOT))


def _bash(tmp_path, script, args, extra):
    # every value reaches the script as a positional argument, never inside its text
    return _run(tmp_path, ["bash", "-c", "set -uo pipefail\n" + script, "harness", *args], extra)


def _dialed(tmp_path):
    log = tmp_path / "dial.log"
    return log.read_text() if log.exists() else ""


# --- a static Dante leg on the rig network ---------------------------------------------------------------------

@pytest.mark.parametrize("value", ["static:10.77.9.202/24", "static:10.77.9.50/24"])
def test_the_loader_refuses_a_static_dante_leg_on_the_rig_network(tmp_path, value):
    # strih-snv's STRIH_IP is 10.77.9.202: the leg's address may be neither it nor a host of its /24 (the table-70
    # rule `from <addr>` would then claim the box's rig traffic)
    r = st._load(tmp_path, value=value)
    assert r.returncode != 0 and "STRIH_IP" in r.stderr and value in r.stderr, (value, r.stderr)


def test_the_loader_still_takes_a_static_dante_leg_off_the_rig_network(tmp_path):
    r = st._load(tmp_path, value="static:10.77.7.22/24")
    assert r.returncode == 0, r.stderr


# --- the shared class gate ---------------------------------------------------------------------------------------

def test_the_linux_class_gate_refuses_an_empty_host(tmp_path):
    r = _bash(tmp_path, '. "$1"; obs_fleet_refuse_linux_target "" some-tool.sh; echo "rc=$?"',
              [SCRIPTS / "lib" / "obs-fleet.sh"], {})
    assert "rc=1" in r.stdout and "some-tool.sh" in r.stderr and "empty" in r.stderr, (r.stdout, r.stderr)


def test_the_linux_class_gate_still_passes_a_windows_address(tmp_path):
    r = _bash(tmp_path, '. "$1"; obs_fleet_refuse_linux_target 192.0.2.10 some-tool.sh; echo "rc=$?"',
              [SCRIPTS / "lib" / "obs-fleet.sh"], {})
    assert "rc=0" in r.stdout and r.stderr == "", (r.stdout, r.stderr)


@pytest.mark.parametrize("args", [(), ("--retire",)])
def test_the_avsync_installer_refuses_a_fleet_without_the_stream_box(tmp_path, args):
    r = _run(tmp_path, ["bash", SCRIPTS / "avsync-watchdog-install.sh", *args], {"OBS_FLEET": ONLY_STRIH})
    assert r.returncode != 0, r.stdout
    assert "=====" not in r.stdout and "schtasks" not in r.stdout, r.stdout
    assert "stream-snv" in r.stderr and "fleet" in r.stderr, r.stderr


# --- the measurement-audio watchdog -----------------------------------------------------------------------------

def test_the_measurement_audio_watchdog_fails_loud_without_a_stream_host(tmp_path):
    fetch = _exe(tmp_path / "fetch.sh", '#!/usr/bin/env bash\nprintf "[%s]\\n" "$1" >> "$FETCH_LOG"\nexit 1\n')
    extra = {"OBS_FLEET": ONLY_STRIH, "MEASUREMENT_AUDIO_FETCH_CMD": str(fetch), "FETCH_LOG": str(tmp_path / "f.log"),
             "MEASUREMENT_AUDIO_ALERT_STATE_DIR": str(tmp_path), "AIRULESET_NOTIFY": "/dev/null"}
    r = _run(tmp_path, ["bash", SCRIPTS / "measurement-audio-alert-watchdog.sh", "--dry-run"], extra)
    assert r.returncode != 0, r.stderr
    assert "FATAL" in r.stderr and "stream-snv" in r.stderr and "MEASUREMENT_AUDIO_WS_HOST" in r.stderr, r.stderr
    assert not (tmp_path / "f.log").exists(), "the meter was read with no host"
    assert _dialed(tmp_path) == ""


# --- rig-mode -------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("fleet, box, var", [(ONLY_STREAM, "strih-snv", "STRIH_IP"),
                                             (ONLY_STRIH, "stream-snv", "STREAM_IP")])
def test_rig_mode_refuses_a_fleet_without_its_box_by_name(tmp_path, fleet, box, var):
    r = _bash(tmp_path, 'p="$1"; set --; . "$p"; echo SOURCED', [SCRIPTS / "rig-mode.sh"], {"OBS_FLEET": fleet})
    assert r.returncode != 0 and "SOURCED" not in r.stdout, (r.stdout, r.stderr)
    assert box in r.stderr and var in r.stderr, r.stderr


def test_rig_mode_takes_an_explicit_address_when_the_fleet_lacks_the_row(tmp_path):
    r = _bash(tmp_path, 'p="$1"; set --; . "$p"; echo "SOURCED $STRIH_IP"', [SCRIPTS / "rig-mode.sh"],
              {"OBS_FLEET": ONLY_STREAM, "STRIH_IP": "10.77.9.202"})
    assert r.returncode == 0 and "SOURCED 10.77.9.202" in r.stdout, (r.stdout, r.stderr)


# --- the report-only genlock audit snapshot ---------------------------------------------------------------------

def test_the_genlock_audit_snapshot_names_a_missing_strih_row_and_reads_nothing(tmp_path):
    reader = _exe(tmp_path / "reader.sh",
                  "#!/usr/bin/env bash\nprintf '[%s]\\n' \"$1\" >> \"$READ_LOG\"\n"
                  "printf \"%s\\n\" \"00:00:01.000: genlock-fifo audit 'NDI cam3': received=10 holds=1\"\n")
    out = tmp_path / "before.txt"
    r = _bash(tmp_path, 'set -e; . "$1"; genlock_audit_snapshot_capture before "$2"; echo "RC=$?"',
              [SCRIPTS / "lib" / "genlock-audit-snapshot.sh", out],
              {"OBS_FLEET": ONLY_STREAM, "GENLOCK_AUDIT_SNAPSHOT_READER_CMD": str(reader),
               "READ_LOG": str(tmp_path / "read.log")})
    assert "RC=0" in r.stdout, (r.stdout, r.stderr)  # report-only: fail-open
    assert not (tmp_path / "read.log").exists(), "the strih log was read with no host"
    assert not out.exists()
    assert "strih-snv" in r.stderr and "STRIH" in r.stderr, r.stderr


# --- the avsync heartbeat transport (the retired Windows stream path) -------------------------------------------

def test_the_avsync_stream_prefix_refuses_a_missing_stream_row(tmp_path):
    r = _bash(tmp_path,
              '. "$1"; if out="$(avsync_heartbeat_ssh_prefix_argv stream)"; then echo RC=0; else echo "RC=$?"; fi; '
              'printf "OUT=%s\\n" "$out"',
              [SCRIPTS / "lib" / "avsync-heartbeat.sh"], {"OBS_FLEET": ONLY_STRIH})
    assert "RC=1" in r.stdout and "@" not in r.stdout, (r.stdout, r.stderr)
    assert "stream-snv" in r.stderr and "STREAM_IP" in r.stderr, r.stderr


# --- the two verdict entry points -------------------------------------------------------------------------------

def test_the_stream_verdict_refuses_a_fleet_without_the_stream_box(tmp_path):
    r = _run(tmp_path, ["bash", SCRIPTS / "recording-verdict-on-stream.sh", "--stream-rec", r"C:\x.mkv"],
             {"OBS_FLEET": ONLY_STRIH})
    assert r.returncode != 0 and "stream box:" not in r.stdout, (r.stdout, r.stderr)
    assert "stream-snv" in r.stderr and "STREAM_BOX" in r.stderr, r.stderr


def test_the_strih_snv_verdict_refuses_a_fleet_without_the_strih_box(tmp_path):
    exe = _exe(tmp_path / "recording-verdict", "#!/bin/sh\nexit 0\n")
    r = _run(tmp_path, ["bash", SCRIPTS / "recording-verdict-on-strih-snv.sh", "--rec", "/home/newlevel/x.mkv",
                        "--verdict-bin", exe, "--local-out-dir", tmp_path / "out"], {"OBS_FLEET": ONLY_STREAM})
    assert r.returncode != 0, (r.stdout, r.stderr)
    assert _dialed(tmp_path) == "", "the recording was pulled from no host"
    assert "strih-snv" in r.stderr and "STRIH_LX_BOX" in r.stderr, r.stderr


# --- the frozen-input watchdog ----------------------------------------------------------------------------------

def _frozen(tmp_path, extra):
    probe = _exe(tmp_path / "probe.sh", "#!/usr/bin/env bash\nexit 0\n")
    state = tmp_path / "state"
    state.mkdir()
    base = {"FROZEN_INPUT_PROBE_CMD": str(probe), "FROZEN_INPUT_ENUMERATE_CMD": str(probe),
            "AIRULESET_NOTIFY": "/dev/null", "FROZEN_INPUT_ALERT_STATE_DIR": str(state),
            "FROZEN_INPUT_ALERT_STATE_FILE": str(state / "wd.state"),
            "FROZEN_INPUT_NETREACH_STATE_FILE": str(state / "netreach.state")}
    base.update(extra)
    return _run(tmp_path, ["bash", SCRIPTS / "frozen-input-alert-watchdog.sh", "--dry-run"], base)


def test_the_frozen_input_watchdog_names_a_missing_row_and_never_resolves_an_empty_host(tmp_path):
    r = _frozen(tmp_path, {"OBS_FLEET": ONLY_STREAM})  # the stream receiver; its strih default has no row
    assert r.returncode == 0, r.stderr  # a watchdog keeps watching
    assert "strih  /" not in r.stderr, "the box facts were resolved with an empty strih host:\n" + r.stderr
    assert "strih-snv" in r.stderr and "FROZEN_INPUT_STRIH_HOST" in r.stderr, r.stderr
    assert "pass end" in r.stderr


def test_the_frozen_input_watchdog_takes_an_explicit_host_without_the_row(tmp_path):
    r = _frozen(tmp_path, {"OBS_FLEET": ONLY_STREAM, "FROZEN_INPUT_STRIH_HOST": "10.77.9.202"})
    assert r.returncode == 0, r.stderr
    assert "no 'strih-snv' row" not in r.stderr and "strih  /" not in r.stderr, r.stderr
