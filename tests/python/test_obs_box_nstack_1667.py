"""issue 1667: the stream computer takes NDI from our own library (nstack); setup writes it, verify reads it."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))


def run(tmp_path, body, role="stream", maps=""):
    (tmp_path / "maps").write_text(maps)
    prog = f"""set -euo pipefail
. {REPO}/scripts/lib/obs-box-nstack.sh
strih_box_fact() {{ case "$1" in STRIH_ROLE) echo {role} ;; STRIH_IP) echo 192.0.2.24 ;; *) return 1 ;; esac; }}
warn() {{ echo "WARN|$*"; }}; ok() {{ echo "OK|$*"; }}; bad() {{ echo "BAD|$*"; }}
sudo() {{ echo "SUDO|$*"; }}
{body}"""
    env = dict(os.environ, OBS_BOX_NSTACK_ROOT=str(tmp_path), OBS_BOX_NSTACK_MAPS=str(tmp_path / "maps"))
    return subprocess.run(["bash", "-c", prog], capture_output=True, text=True, env=env, timeout=30)


def library(tmp_path):
    lib = tmp_path / "usr/lib/nstack/libnstack.so"
    lib.parent.mkdir(parents=True)
    lib.write_text("x")
    ndi_config(tmp_path).parent.mkdir(parents=True)
    ndi_config(tmp_path).write_text(json.dumps({"ndi": {"networks": {"ips": "192.0.2.22"}}}))


def ndi_config(tmp_path):
    return tmp_path / "home/.ndi/ndi-config.v1.json"


def install(tmp_path, role="stream"):
    me = subprocess.run(["id", "-un"], capture_output=True, text=True, check=True).stdout.strip()
    return run(tmp_path, f"obs_box_nstack_install {tmp_path}/home {me}", role)


def test_install_gives_obs_and_the_sound_guard_our_library_and_restarts_nothing(tmp_path):
    library(tmp_path)
    r = install(tmp_path)
    assert r.returncode == 0, r.stderr
    link = tmp_path / "usr/lib/nstack/ndi/libndi.so.6"
    assert link.is_symlink() and link.resolve() == tmp_path / "usr/lib/nstack/libnstack.so"
    units = tmp_path / "home/.config/systemd/user"
    assert "Environment=NDI_RUNTIME_DIR_V6=/usr/lib/nstack/ndi" in (units / "strih-obs.service.d/20-nstack.conf").read_text()
    assert "Environment=NDI_LIB_PATH=/usr/lib/nstack/libnstack.so" in (
        units / "program-audio-sampler.service.d/20-nstack.conf").read_text()
    assert "restart" not in r.stdout


@pytest.mark.parametrize("role,lib", (("stream", False), ("strih", True)))
def test_a_box_without_the_file_or_of_another_role_is_left_alone(tmp_path, role, lib):
    if lib:
        library(tmp_path)
    r = install(tmp_path, role)
    assert r.returncode == 0, r.stderr
    assert not (tmp_path / "home/.config").exists()
    assert not lib or "adapters" not in ndi_config(tmp_path).read_text()
    assert ("WARN|" in r.stdout) == (role == "stream")


VERIFY = "obs_box_nstack_verify_row {}/home 42"


def test_verify_passes_when_obs_runs_on_it(tmp_path):
    library(tmp_path)
    install(tmp_path)
    r = run(tmp_path, VERIFY.format(tmp_path), maps="7f00 r-xp /usr/lib/nstack/libnstack.so\n")
    assert r.stdout.startswith("OK|(nstack)"), r.stdout + r.stderr


@pytest.mark.parametrize("maps", ("7f00 r-xp /usr/lib/ndi/libndi.so.6.3.2\n", ""))
def test_verify_fails_when_obs_loaded_another_library_or_none(tmp_path, maps):
    library(tmp_path)
    install(tmp_path)
    r = run(tmp_path, VERIFY.format(tmp_path), maps=maps)
    assert r.stdout.startswith("BAD|(nstack)"), r.stdout + r.stderr


def test_verify_fails_when_a_drop_in_is_gone(tmp_path):
    library(tmp_path)
    install(tmp_path)
    (tmp_path / "home/.config/systemd/user/strih-obs.service.d/20-nstack.conf").unlink()
    r = run(tmp_path, VERIFY.format(tmp_path), maps="7f00 r-xp /usr/lib/nstack/libnstack.so\n")
    assert r.stdout.startswith("BAD|(nstack)"), r.stdout + r.stderr


def test_ndi_leaves_the_network_of_dante_alone(tmp_path):
    """OBS may send on the Dante leg, so our library is told the one network it may use."""
    library(tmp_path)
    assert install(tmp_path).returncode == 0
    assert json.loads(ndi_config(tmp_path).read_text()) == {
        "ndi": {"networks": {"ips": "192.0.2.22"}, "adapters": {"allowed": ["192.0.2.24"]}}}
    ndi_config(tmp_path).write_text(json.dumps({"ndi": {"networks": {"ips": "192.0.2.22"}}}))
    r = run(tmp_path, VERIFY.format(tmp_path), maps="7f00 r-xp /usr/lib/nstack/libnstack.so\n")
    assert r.stdout.startswith("BAD|(nstack)") and "only network" in r.stdout, r.stdout + r.stderr


def test_verify_only_notes_a_stream_box_without_the_file(tmp_path):
    r = run(tmp_path, VERIFY.format(tmp_path))
    assert r.returncode == 0 and r.stdout.startswith("NOTE (nstack)"), r.stdout + r.stderr


def test_setup_and_verify_call_it():
    assert "obs_box_nstack_install " in (REPO / "scripts/setup-strih.sh").read_text()
    assert "obs_box_nstack_verify_row " in (REPO / "scripts/verify-strih.sh").read_text()


@pytest.mark.parametrize("ndi,kept", (
    ({"networks": {"ips": "192.0.2.22"}, "adapters": {"allowed": ["192.0.2.24"]}}, {"adapters": {"allowed": ["192.0.2.24"]}}),
    ({"networks": {"ips": "192.0.2.22"}}, None), (None, None)))
def test_the_sound_guard_keeps_the_one_network_and_no_address_of_a_sender(tmp_path, monkeypatch, ndi, kept):
    """It finds sources by mDNS alone (issue 1404), but on the network that NDI may use here."""
    import program_audio_sampler as sampler
    if ndi:
        ndi_config(tmp_path).parent.mkdir(parents=True)
        ndi_config(tmp_path).write_text(json.dumps({"ndi": ndi}))
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setattr(sampler.tempfile, "mkdtemp", lambda prefix: str(tmp_path / "own"))
    (tmp_path / "own").mkdir()
    own = Path(sampler.private_ndi_config_dir()) / "ndi-config.v1.json"
    assert (json.loads(own.read_text()) if own.exists() else None) == (kept and {"ndi": kept})
