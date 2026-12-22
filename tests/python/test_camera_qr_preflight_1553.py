"""issue 1553 -- the [0/8] camera QR preflight: a camera that does not film the QR screen refuses the run at minute 0.
22.12.2026: cam5 filmed the stage; the run would have failed only after its 40-min recording."""
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
import camera_qr_preflight as c  # noqa: E402

A, B = "JXS cam2 src", "JXS cam5 src"


def _shots(*rounds):
    """rounds: per round the set of inputs whose picture holds a painter QR."""
    calls = []

    def shoot(sources):
        calls.append(list(sources))
        good = rounds[min(len(calls), len(rounds)) - 1]
        return {s: s in good for s in sources}
    return shoot, calls


def test_every_camera_read_passes_and_stops_early():
    shoot, calls = _shots({A}, {B})
    assert c.read_cameras([A, B], shoot, rounds=8, pause_s=0) == {A: True, B: True}
    assert calls == [[A, B], [B]]  # a camera already read is not read again


def test_one_blind_camera_is_named_after_every_round():
    shoot, calls = _shots({A})
    seen = c.read_cameras([A, B], shoot, rounds=8, pause_s=0)
    assert len(calls) == 8
    rc, line = c.verdict(seen)
    assert rc == 1 and B in line and A not in line


def test_no_camera_reads_a_qr_says_nothing_about_the_aim():
    # the standing painter may be off (EVENT mode): the harness starts its own one later
    rc, line = c.verdict({A: False, B: False})
    assert rc == 0 and line.startswith("NOTE")


def test_all_read_is_ok():
    rc, line = c.verdict({A: True, B: True})
    assert rc == 0 and line.startswith("ok")


def test_a_burn_alone_is_not_the_painter(monkeypatch):
    import qr_align_pins as q
    burn, painter = "P911013.920568.0.2938699840", "P1797925709.920567.1797941051843997808.1082075605"
    monkeypatch.setattr(q, "barrier_screenshot",
                        lambda s, h, p, w, hh: {A: ([burn, painter], 1), B: ([burn], 1)})
    assert c.obs_shooter("192.0.2.1", "")([A, B]) == {A: True, B: False}


def _lib(tmp_path, rc, text):
    fake = tmp_path / "check"
    fake.write_text(f"#!/bin/sh\necho \"$*\" > {tmp_path}/args\necho '{text}'\nexit {rc}\n")
    fake.chmod(0o755)
    return subprocess.run(
        ["bash", "-c", f'. "{ROOT}/scripts/lib/camera-qr-preflight.sh"; CAMERA_QR_CHECK_CMD="{fake}" '
                       f'camera_qr_preflight_assert 192.0.2.1 "{A},{B}" "{ROOT}/scripts"'],
        capture_output=True, text=True, timeout=30)


@pytest.mark.parametrize("rc,want", [(0, 0), (1, 1), (2, 0)])
def test_only_a_proven_blind_camera_refuses(tmp_path, rc, want):
    r = _lib(tmp_path, rc, f"line of {B}")
    assert r.returncode == want, r.stderr
    assert B in r.stdout
    assert f"--host 192.0.2.1 --inputs {A},{B}" in (tmp_path / "args").read_text()
    if rc == 2:
        assert "NOTE" in r.stderr


def test_the_e2e_runs_it_before_any_deploy():
    src = (ROOT / "scripts/recording-e2e.sh").read_text()
    call = src.index('camera_qr_preflight_assert "$STRIH"')
    assert src.index('optical_preflight_assert "$CAM1_IP"') < call < src.index('echo "[2/8]')
    assert ". \"$HERE/lib/camera-qr-preflight.sh\"" in src
