"""issue 1539: verify-strih reads the hub's headset proof (intercom issue 53), so a camera whose headset
stays silent is seen before the event, not by the cameraman."""
import json
import pathlib
import subprocess

import pytest

REPO = pathlib.Path(__file__).resolve().parents[2]
LIB = REPO / "scripts/lib/strih-intercom-hub-unit.sh"


def cam(name, state, tone=None, **kw):
    reported = state != "no_proof"
    return {"name": name, "headset": {"state": state, "reported": reported, "tone": tone, **kw}}


def grade(tmp_path, doc):
    f = tmp_path / "levels.json"
    f.write_text(doc if isinstance(doc, str) else json.dumps(doc))
    r = subprocess.run(
        ["bash", "-c", 'set -euo pipefail; ok() { echo "OK $*"; }; bad() { echo "BAD $*"; }; note() { echo "NOTE $*"; }\n'
         f'. {LIB}; strih_intercom_hub_headset_grade http://127.0.0.1:1/api/levels; echo END'],
        capture_output=True, text=True, env={"PATH": "/usr/bin:/bin", "STRIH_HUB_LEVELS_FILE": str(f)})
    assert r.returncode == 0, r.stderr
    lines = r.stdout.splitlines()
    assert lines[-1] == "END"
    return lines[:-1]


def test_every_reporting_headset_plays_is_ok(tmp_path):
    rows = grade(tmp_path, {"cameras": [cam("cam1", "ok"), cam("cam7", "ok", {"result": "heard"})]})
    assert len(rows) == 1 and rows[0].startswith("OK ")
    assert "cam1" in rows[0] and "cam7 (test tone heard)" in rows[0]


@pytest.mark.parametrize("bad_cam, why", [
    (cam("cam5", "silent_while_fed", silent_while_fed_s=40), "silent_while_fed"),
    (cam("cam5", "ok", {"result": "not_heard"}), "not_heard"),
    (cam("cam5", "ok", {"result": "no_report"}), "no_report"),
    (cam("cam5", "a_new_state"), "a_new_state"),
])
def test_a_silent_headset_fails_and_names_the_camera(tmp_path, bad_cam, why):
    rows = grade(tmp_path, {"cameras": [cam("cam3", "ok"), bad_cam]})
    assert [r for r in rows if r.startswith("BAD ") and "cam5" in r and why in r and "cam3" not in r], rows


def test_a_camera_that_is_off_or_never_reported_is_a_note_not_a_proof(tmp_path):
    rows = grade(tmp_path, {"cameras": [cam("cam2", "no_proof"), cam("cam4", "reports_stopped"), cam("cam6", "gone")]})
    assert len(rows) == 1 and rows[0].startswith("NOTE ")
    assert all(c in rows[0] for c in ("cam2", "cam4", "cam6")), rows
    assert "its intercom service is stopped" in rows[0], "a crashed service must not read as a camera that is off"


@pytest.mark.parametrize("doc", ["", "not json", {"levels": []}, {"cameras": []}, {"cameras": [{"name": "cam1"}]}, {"cameras": [7]}])
def test_an_unreadable_proof_fails(tmp_path, doc):
    rows = grade(tmp_path, doc)
    assert len(rows) == 1 and rows[0].startswith("BAD "), rows


def test_verify_strih_reads_it_on_the_live_hub_only():
    text = (REPO / "scripts/verify-strih.sh").read_text()
    line = [l for l in text.splitlines() if "strih_intercom_hub_headset_grade" in l]
    assert len(line) == 1 and '[ "$IH_ACT" != active ] || ' in line[0]
    assert "http://127.0.0.1:8791/api/levels" in line[0]
