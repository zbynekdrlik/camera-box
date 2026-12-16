"""issue 1593: every reader of `camera-box --version` copes with the `+build` metadata.

`camera-box --version` prints `camera-box 1.8.31+g0123456789` now (vstack:cambox/tests/build_id_1593.rs). The
regex readers (the version gate, the E2E parity align) stop at `+` and read the release; the
last-token readers (verify-device's format check, the pin gate's camera-box row) must accept the
build and the pin gate shows it next to the version.
"""

import importlib.util
import subprocess
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
LINE = "camera-box 1.8.31+g0123456789"


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _bash(script, *args):
    return subprocess.run(
        ["bash", "-c", script, "harness", *args], capture_output=True, text=True, check=False
    )


def test_the_version_gate_still_reads_the_release_part():
    r = _bash(
        'set -euo pipefail; . "$1" >/dev/null 2>&1 || true; set +e; camera_box_version_from_version_output "$2"',
        str(SCRIPTS / "camera-box-version-gate.sh"),
        LINE,
    )
    assert r.stdout.strip() == "1.8.31", r


def test_the_parity_align_still_reads_the_release_part():
    r = _bash(
        'set -euo pipefail; . "$1"; cambox_align_version_from_output "$2"',
        str(SCRIPTS / "lib" / "camera-box-parity-align.sh"),
        LINE,
    )
    assert r.stdout.strip() == "1.8.31", r


def _vd_format(value):
    text = (SCRIPTS / "verify-device.sh").read_text()
    start = text.index("version_is_valid_format() {")
    end = text.index("\n}\n", start) + 3
    return _bash('set -euo pipefail; eval "$1"; version_is_valid_format "$2"', text[start:end], value)


def test_verify_device_accepts_a_build_and_still_rejects_junk():
    for good in ("1.8.31", "1.8.31+g0123456789", "1.8.31+nogit", "1.7.0-dev.12"):
        assert _vd_format(good).returncode == 0, good
    for bad in ("1.8.31+", "1.8.31+g01$(id)", "1.8.31+g0 1", "v1.8.31", ""):
        assert _vd_format(bad).returncode != 0, bad


def test_the_pin_gate_reads_the_version_and_shows_the_build():
    m = _load("rig_pin_conformance_1593", SCRIPTS / "rig_pin_conformance.py")
    assert m.live_of("camera-box", "1.8.31+g0123456789") == ("ok", "1.8.31", "g0123456789")
    assert m.live_of("camera-box", "1.8.31") == ("ok", "1.8.31", None)
    assert m.live_of("camera-box", "1.8.31+") == ("unreadable", None, None)
    row = m.grade_app("cam3", "camera-box", ["1.8.31"], None, "1.8.31+g0123456789")
    assert "PASS" in str(row) and "g0123456789" in str(row), row
