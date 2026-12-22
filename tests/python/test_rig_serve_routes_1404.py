"""issue 1404 / 1603 -- the serve dir of scripts/rig_serve_files.py, where the marker mirror writes cam2's QPSK
marker log for dcontroller's lease server (:8890, tested there)."""
from __future__ import annotations

import os
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / "scripts"))

import rig_serve_files as rsf  # noqa: E402


def test_default_serve_dir_is_in_the_shared_lease_parent(monkeypatch):
    """issue 1603 (dcontroller#259 step 2): the account's runtime dir is 0700, so the other lease
    account could not read the mirrored file there; the serve dir sits beside the lockdir in
    /var/lib/rig-lease (the units name the tmpfs twin /run/rig-lease/serve)."""
    monkeypatch.delenv(rsf.SERVE_DIR_ENV, raising=False)
    monkeypatch.setenv("XDG_RUNTIME_DIR", "/run/user/4242")
    assert rsf.default_serve_dir() == "/var/lib/rig-lease/serve"


def test_default_serve_dir_is_not_inside_the_default_lease_dir(monkeypatch):
    monkeypatch.delenv(rsf.SERVE_DIR_ENV, raising=False)
    monkeypatch.delenv("RIG_LEASE_DIR", raising=False)
    serve = pathlib.PurePosixPath(rsf.default_serve_dir())
    lease = pathlib.PurePosixPath(rsf.default_lease_dir())
    assert serve != lease
    assert lease not in serve.parents


def test_serve_dir_env_override(monkeypatch, tmp_path):
    monkeypatch.setenv(rsf.SERVE_DIR_ENV, str(tmp_path))
    assert rsf.default_serve_dir() == str(tmp_path)


def test_an_empty_lease_dir_means_the_default(monkeypatch):
    """An EMPTY RIG_LEASE_DIR means the default everywhere, as in scripts/lib/rig-lease.sh's
    `${RIG_LEASE_DIR:-/var/lib/rig-lease/lock}` -- never a cwd-relative empty path."""
    monkeypatch.setenv("RIG_LEASE_DIR", "")
    assert rsf.DEFAULT_LEASE_DIR == "/var/lib/rig-lease/lock"
    assert rsf.default_lease_dir() == "/var/lib/rig-lease/lock"


def test_serve_dir_problem_refuses_the_lease_dir_and_anything_inside_it(tmp_path):
    lease = tmp_path / "rig-lease"
    assert rsf.serve_dir_problem(str(lease), str(lease))
    assert rsf.serve_dir_problem(str(lease / "serve"), str(lease))
    assert rsf.serve_dir_problem(str(tmp_path / "rig-lease-serve"), str(lease)) is None


def test_serve_dir_problem_refuses_a_dir_others_can_write(tmp_path):
    d = tmp_path / "shared"
    d.mkdir()
    os.chmod(d, 0o777)
    assert "writable" in rsf.serve_dir_problem(str(d), str(tmp_path / "rig-lease"))
    os.chmod(d, 0o700)
    assert rsf.serve_dir_problem(str(d), str(tmp_path / "rig-lease")) is None


def test_ensure_serve_dir_creates_a_private_dir(tmp_path):
    d = tmp_path / "a" / "rig-lease-serve"
    rsf.ensure_serve_dir(str(d), str(tmp_path / "rig-lease"))
    assert d.is_dir()
    assert (d.stat().st_mode & 0o077) == 0
