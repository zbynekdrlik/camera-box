"""issue 1593: the [0/8] auto-aligns accept a candidate build that names its commit.

`camera-box --version` (and `camera-box-probe --version`) print `camera-box X.Y.Z+g<10 hex>` since
4b399f42fc. Both aligns version-guarded the fetched CI artifact with a literal compare of the last
`--version` token against the Cargo.toml candidate `X.Y.Z`, so the release 1.8.31 E2E (run
49124594286 attempt 3) refused: `candidate version=1.8.31, newest ci.yml probe build=1.8.31+g3efd322dad
-- NOT deploying`. The guard now reads the release part AND requires the build to be the candidate's
own commit, which the version alone could never prove.
"""

import os
import pathlib
import stat
import subprocess

LIB = pathlib.Path(__file__).resolve().parents[2] / "scripts" / "lib"
SHA = "3efd322dad" + "0" * 30


def _pin(tmp_path, sha):
    """issue 1599: the build's commit is the pinned vstack release's"""
    p = tmp_path / "capture-release.pin"
    p.write_text("CAPTURE_RELEASE_TAG=v1.8.31\nCAPTURE_RELEASE_COMMIT=%s\n" % sha)
    return str(p)


def _fake_bin(tmp_path, name, line):
    p = tmp_path / name
    p.write_text("#!/bin/sh\necho '%s'\n" % line)
    p.chmod(p.stat().st_mode | stat.S_IXUSR)
    return p


def _frame_probe(tmp_path, version_line, sha=SHA):
    art = tmp_path / "art"
    art.mkdir()
    _fake_bin(art, "frame-probe", "frame-probe")
    _fake_bin(art, "camera-box-probe", version_line)
    env = dict(os.environ, FRAME_PROBE_ALIGN_ARTIFACT_DIR=str(art), FRAME_PROBE_ALIGN_CANDIDATE="1.8.31",
               CAPTURE_RELEASE_PIN_FILE=_pin(tmp_path, sha))
    r = subprocess.run(["bash", "-c", 'set -euo pipefail; . "$1"; frame_probe_align_resolve_ci_bin',
                        "harness", str(LIB / "frame-probe-parity-align.sh")],
                       capture_output=True, text=True, env=env, check=False)
    return r, art


def test_frame_probe_align_takes_the_candidate_build_of_its_own_commit():
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        r, art = _frame_probe(pathlib.Path(d), "camera-box 1.8.31+g3efd322dad")
        assert r.returncode == 0, r
        assert r.stdout.strip() == str(art / "frame-probe"), (r.stdout, r.stderr)


def test_frame_probe_align_refuses_a_build_of_another_commit():
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        r, _ = _frame_probe(pathlib.Path(d), "camera-box 1.8.31+g0123456789")
        assert r.stdout.strip() == "", (r.stdout, r.stderr)
        assert "NOT deploying" in r.stderr


def test_frame_probe_align_still_takes_a_build_without_a_commit():
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        r, art = _frame_probe(pathlib.Path(d), "camera-box 1.8.31")
        assert r.stdout.strip() == str(art / "frame-probe"), (r.stdout, r.stderr)


def _cambox_deploy(tmp_path, version_line, sha=SHA):
    cand = _fake_bin(tmp_path, "camera-box", version_line)
    log = tmp_path / "deploy.log"
    fleet = _fake_bin(tmp_path, "deploy-fleet.sh", "deployed")
    fleet.write_text('#!/bin/sh\necho "CAMERA_SET=$CAMERA_SET $*" >> "%s"\n' % log)
    env = dict(os.environ, CAMBOX_ALIGN_CANDIDATE_BIN=str(cand), CAMBOX_ALIGN_DEPLOY_FLEET=str(fleet),
               CAPTURE_RELEASE_PIN_FILE=_pin(tmp_path, sha))
    r = subprocess.run(["bash", "-c", 'set -euo pipefail; . "$1"; cambox_align_deploy 1.8.31 "cam2 cam3"',
                        "harness", str(LIB / "camera-box-parity-align.sh")],
                       capture_output=True, text=True, env=env, check=False)
    return r, log


def test_cambox_align_deploys_the_candidate_build_of_its_own_commit(tmp_path):
    r, log = _cambox_deploy(tmp_path, "camera-box 1.8.31+g3efd322dad")
    assert r.returncode == 0, (r.stdout, r.stderr)
    assert "CAMERA_SET=cam2 cam3" in log.read_text()


def test_cambox_align_refuses_a_build_of_another_commit(tmp_path):
    r, log = _cambox_deploy(tmp_path, "camera-box 1.8.31+g0123456789")
    assert r.returncode != 0
    assert not log.exists()


def test_cambox_align_still_deploys_a_build_without_a_commit(tmp_path):
    r, log = _cambox_deploy(tmp_path, "camera-box 1.8.31")
    assert r.returncode == 0, (r.stdout, r.stderr)
    assert log.exists()
