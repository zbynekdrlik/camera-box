"""issue 1777: on a stream computer where streamer makes the broadcast, verify-strih grades streamer and does not
take the OBS that is off on purpose for a fault. The real libraries; what they read is made here."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_dtray_1485 as D  # noqa: E402
import test_obs_box_nstack_1667 as N  # noqa: E402
import test_strih_session_apps_1399 as A  # noqa: E402

REPO = Path(__file__).resolve().parents[2]
VERIFY = (REPO / "scripts/verify-strih.sh").read_text()
ROWS = 'ok() { echo "OK $*"; }; bad() { echo "BAD $*"; }; note() { echo "NOTE $*"; }\n'


def _sh(lib, body, **env):
    r = subprocess.run(["bash", "-c", 'set -euo pipefail\n. "%s/scripts/lib/%s"\n%s%s' % (REPO, lib, ROWS, body)],
                       capture_output=True, text=True, env=dict(os.environ, **env), timeout=60)
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


STATUS = {"state": "on", "version": "1.0.3", "health": "ok", "problems": []}


@pytest.mark.parametrize("change,want", [
    ({}, "OK (streamer-live) v1.0.3 makes the broadcast, no problem told"),
    ({"version": "1.0.2"}, "BAD (streamer-live) runs v1.0.2, the pin is v1.0.3"),
    ({"state": "off"}, "BAD (streamer-live) it is chosen and switched off"),
    ({"health": "error", "problems": ["no picture", "no sound"]}, "BAD (streamer-live) v1.0.3 says error: no picture; no sound"),
    (None, "BAD (streamer-live) no status on http://127.0.0.1:8785/api/status")])
def test_streamer_itself_is_graded(change, want):
    doc = "" if change is None else json.dumps({**STATUS, **change})
    assert _sh("stream-streamer.sh", 'stream_streamer_live_grade "$DOC" v1.0.3', DOC=doc).startswith(want)


@pytest.mark.parametrize("bits,kbit,want", [
    ("42000000", 42000, "OK (streamer-rate)"), ("42000000", 19000, "BAD (streamer-rate) its picture has 19000 kbit/s, the fact says 42000"),
    ("none", 19000, "OK (streamer-rate)"), ("42000000", None, "BAD (streamer-rate)")])
def test_the_rate_of_the_running_engine_is_graded(bits, kbit, want):   # issue 1794
    doc = "" if kbit is None else json.dumps({"encoding": {"picture": {"kbit": kbit}}})
    assert _sh("stream-streamer.sh", 'stream_streamer_rate_grade "$DOC" "$BITS"', DOC=doc, BITS=bits).startswith(want)
    assert "stream_streamer_rate_grade " in VERIFY


def test_it_is_the_choice_of_stream_program_that_counts(tmp_path):
    ask = 'if stream_streamer_chosen "%s"; then echo yes; else echo no; fi' % tmp_path
    assert _sh("stream-streamer.sh", ask) == "no"
    wants = tmp_path / ".config/systemd/user/default.target.wants"
    wants.mkdir(parents=True)
    (wants / "streamer.target").symlink_to("../streamer.target")
    assert _sh("stream-streamer.sh", ask) == "yes"


def test_the_switch_of_obs_may_be_off():
    grade = "strih_obs_rig_grade '{\"state\": \"off\", \"version\": \"1.3.0\"}' v1.3.0"
    assert _sh("strih-obs-rig.sh", grade, CUTTER="streamer") == \
        "OK (obs-rig) v1.3.0 answers, OBS is switched off because streamer makes the picture"
    assert _sh("strih-obs-rig.sh", grade, CUTTER="obs").startswith("BAD (obs-rig)")


def test_the_development_scene_of_obs_is_not_asked_for(tmp_path):
    (tmp_path / "stream_dev_safe.py").write_text("raise SystemExit('a traceback')\n")
    body = 'strih_lx_stream_dev_scene() { echo nested-pro; }\nobs_box_stream_dev_grade "%s"' % tmp_path
    off = _sh("obs-box-role.sh", body, CUTTER="streamer").splitlines()
    assert off[-1].startswith("NOTE (dev-scene) not graded") and not [x for x in off if x.startswith("BAD")]
    assert "BAD (dev-scene)" in _sh("obs-box-role.sh", body, CUTTER="obs")


def test_the_library_of_an_obs_that_is_off_is_not_asked_for(tmp_path):
    N.library(tmp_path)
    N.install(tmp_path)
    row = "CUTTER=streamer; obs_box_nstack_verify_row %s/home ''" % tmp_path
    assert N.run(tmp_path, row).stdout.startswith("OK|(nstack)")
    (tmp_path / "home/.config/systemd/user/strih-obs.service.d/20-nstack.conf").unlink()
    assert N.run(tmp_path, row).stdout.startswith("BAD|(nstack)")       # the files stay graded


def test_the_tray_misses_only_the_device_of_obs(tmp_path, monkeypatch):
    pins = dict(ic="v0.6.13", obs="v0.6.19")
    monkeypatch.setenv("CUTTER", "streamer")
    row = D._row(tmp_path / "a", D.SNV, D.PRINT_MISSING, **pins)
    assert row.startswith("NOTE|(dtray-devices)") and "strih-obs" in row and "streamer" in row, row
    row = D._row(tmp_path / "b", D.SNV, "dstack: no devices on this PC\n", **pins)
    assert row.startswith("FAIL|(dtray-devices)") and "strih-snv-intercom(not listed)" in row, row


def test_the_keeper_of_the_browser_sources_waits_for_obs(tmp_path, monkeypatch):
    home, bindir = A.F.installed_home(tmp_path)
    monkeypatch.setenv("CUTTER", "streamer")
    A.F.watch_state(tmp_path / "run")
    A.F.keeper_state(tmp_path / "run", connected=False)
    rows = A._grade(tmp_path, home, bindir, tmp_path / "run", wmctrl=A.WIN)
    assert A.F.row(rows, "browser-keeper-pass").startswith("NOTE|(browser-keeper-pass)"), rows


def test_verify_asks_and_leaves_out_the_rows_of_a_running_obs():
    assert 'elif stream_streamer_chosen "$USER_HOME"; then CUTTER=streamer; fi' in VERIFY
    assert "stream_streamer_live_grade " in VERIFY and "streamer is chosen and OBS runs next to it" in VERIFY
    for row in ('[ "$CUTTER" != obs ] || { tcp_open "$WS_HOST" 4455', '[ "$CUTTER" != obs ] || obs_release_running_row',
                'if [ "$CUTTER" != obs ]; then\n  note "program audio of OBS'):
        assert row in VERIFY, row
    assert len(VERIFY.splitlines()) <= 1000
