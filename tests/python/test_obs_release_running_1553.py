"""issue 1553 -- verify-strih FAILs when the RUNNING OBS is not the pinned obs release, or cannot be read."""
import json
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SHA = "6d7ed2639698330993ff05e3c6102a8c4f0e97a6"


def _row(tmp_path, state):
    (tmp_path / "scripts").mkdir(exist_ok=True)
    (tmp_path / "scripts/obs-release.pin").write_text(f"OBS_RELEASE_TAG=v0.4.100\nOBS_RELEASE_COMMIT={SHA}\n")
    f = tmp_path / "state.json"
    if state is not None:
        f.write_text(state)
    return subprocess.run(
        ["bash", "-c", 'ok(){ echo "PASS $1"; }; bad(){ echo "FAIL $1"; }; '
                       f'. "{ROOT}/scripts/lib/obs-release.sh"; obs_release_running_row "{tmp_path}" "file://{f}"'],
        capture_output=True, text=True, timeout=30).stdout


def test_the_pinned_build_passes(tmp_path):
    out = _row(tmp_path, json.dumps({"genlock_build_sha": SHA}))
    assert out.startswith("PASS (obs-pin)") and "v0.4.100" in out


@pytest.mark.parametrize("state", [json.dumps({"genlock_build_sha": "a" * 40}), json.dumps({"genlock_build_sha": ""}),
                                   json.dumps({"obs_version": "32.2.0"}), "not json", None])
def test_another_or_an_unreadable_build_fails(tmp_path, state):
    assert _row(tmp_path, state).startswith("FAIL (obs-pin)")


def test_verify_strih_grades_it():
    src = (ROOT / "scripts/verify-strih.sh").read_text()
    assert '. "${HERE}/lib/obs-release.sh"' in src
    assert 'obs_release_running_row "${HERE}/.." "http://${WS_HOST}:8899/bundle-state.json"' in src
