"""issue 1643 -- with cam3 excluded the align set is one camera: a phase between cameras needs two of them, so the
step says so and passes; it used to crash in the median of a spread that does not exist. No camera at all stays an error."""
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _run(sources, tmp_path):
    fake = tmp_path / "bin"
    fake.mkdir()
    (fake / "python3").write_text("#!/bin/sh\necho ALIGNER RAN\nexit 9\n")
    (fake / "python3").chmod(0o755)
    body = f'''. "{ROOT}/scripts/camera-set.sh"; . "{ROOT}/scripts/lib/qr-align.sh"
camera_align_ndi_sources_excluding_csv() {{ printf '%s' "{sources}"; }}
export QR_ALIGN_JITTER_JSON="{tmp_path}/none.json"
PATH="{fake}:$PATH" qr_align_run 192.0.2.1 pw'''
    return subprocess.run(["bash", "-c", body], capture_output=True, text=True, timeout=60)


def test_one_camera_has_nothing_to_align(tmp_path):
    r = _run("NDI cam5", tmp_path)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "NOTE: [qr-align]" in r.stdout and "NDI cam5" in r.stdout
    assert "ALIGNER RAN" not in r.stdout


def test_two_cameras_are_aligned_and_none_is_an_error(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    two = _run("NDI cam3,NDI cam5", tmp_path / "a")
    assert "ALIGNER RAN" in two.stdout and two.returncode != 0
    assert _run("", tmp_path / "b").returncode == 2
