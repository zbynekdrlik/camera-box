"""Issue 1553 (11.12.2026): the [0/8] CG-overlay preflight.

E2E 48719607288 recorded 40 minutes with presenter's welcome slide keyed over the strih program by the
Downstream Keyer; the recording was undecodable. The keyer renders on its own output channel, so no
program-scene screenshot shows it: scripts/dsk_overlay_check.py asks the keyer what it keys and counts
the visible (alpha) pixels of that scene. These tests drive the real decision code on generated PNGs;
only the OBS-WS reads (an external service) are replaced by callables."""

import base64
import pathlib
import subprocess
import sys

import cv2
import numpy as np
import pytest

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))
import dsk_overlay_check as d

LIB = REPO / "scripts/lib/cg-overlay-preflight.sh"


def _png(w=64, h=36, opaque_cols=0, channels=4):
    img = np.zeros((h, w, channels), dtype=np.uint8)
    if channels == 4 and opaque_cols:
        img[:, :opaque_cols] = (255, 255, 255, 255)
    ok, buf = cv2.imencode(".png", img)
    assert ok
    return "data:image/png;base64," + base64.b64encode(buf.tobytes()).decode()


def _keyers(*pairs):
    return {"downstream_keyers_channel": 7,
            "downstream_keyers": [{"name": n, "scene": s, "scenes": [{"name": s}] if s else []} for n, s in pairs]}


def test_keyed_scenes_lists_only_the_keyers_that_key_a_scene():
    assert d.keyed_scenes(_keyers(("CG", "CG bridge"), ("Spare", ""))) == [("CG", "CG bridge")]


@pytest.mark.parametrize("resp", [None, {}, {"downstream_keyers": "x"}, {"downstream_keyers": [1]}])
def test_an_unreadable_keyer_list_raises(resp):
    with pytest.raises(TypeError):
        d.keyed_scenes(resp)


def test_a_transparent_scene_is_zero_visible():
    assert d.visible_share(d.png_bytes(_png())) == 0.0


def test_a_slide_covering_a_quarter_reads_a_quarter_visible():
    assert d.visible_share(d.png_bytes(_png(w=64, opaque_cols=16))) == pytest.approx(0.25)


def test_a_screenshot_without_alpha_cannot_tell_and_raises():
    with pytest.raises(ValueError, match="alpha"):
        d.visible_share(d.png_bytes(_png(channels=3)))


def test_a_cleared_cg_passes():
    rc, lines = d.check(lambda: _keyers(("CG", "CG bridge")), lambda s: _png())
    assert rc == 0, lines
    assert "'CG bridge'" in lines[0] and "clear" in lines[0]


def test_no_keyed_scene_passes():
    rc, lines = d.check(lambda: _keyers(("CG", "")), lambda s: pytest.fail("no screenshot without a keyed scene"))
    assert rc == 0 and "nothing over the program" in lines[0]


def test_a_slide_on_air_refuses_naming_the_keyer_and_the_scene():
    # The 11.12.2026 run: presenter's welcome slide filled the keyed 'CG bridge' scene.
    rc, lines = d.check(lambda: _keyers(("CG", "CG bridge")), lambda s: _png(w=64, opaque_cols=64))
    assert rc == 1
    assert "keyer 'CG'" in lines[0] and "'CG bridge'" in lines[0] and "100.0 %" in lines[0]


def test_a_small_logo_below_the_threshold_passes_but_one_at_it_refuses():
    small = d.check(lambda: _keyers(("CG", "CG bridge")), lambda s: _png(w=1000, h=1, opaque_cols=4))
    at = d.check(lambda: _keyers(("CG", "CG bridge")), lambda s: _png(w=1000, h=1, opaque_cols=5))
    assert small[0] == 0 and at[0] == 1


def test_an_unreadable_keyer_list_or_screenshot_fails_closed():
    def boom():
        raise RuntimeError("CallVendorRequest failed: vendor not found")
    assert d.check(boom, lambda s: _png())[0] == 2
    assert d.check(lambda: _keyers(("CG", "CG bridge")), lambda s: "")[0] == 2


def test_an_overlay_beats_an_unreadable_second_scene():
    shots = {"CG bridge": _png(w=64, opaque_cols=64), "Lower third": ""}
    rc, _ = d.check(lambda: _keyers(("CG", "CG bridge"), ("LT", "Lower third")), shots.__getitem__)
    assert rc == 1


def _lib(stub_rc, tmp_path, extra=None):
    stub = tmp_path / "stub.sh"
    stub.write_text(f"#!/bin/bash\necho \"stub args: $*\"\nexit {stub_rc}\n")
    stub.chmod(0o755)
    env = {"PATH": "/usr/bin:/bin", "CG_OVERLAY_CHECK_CMD": str(stub), **(extra or {})}
    body = (f'set -euo pipefail\n. "{LIB}"\n'
            'cg_overlay_preflight_assert 10.77.9.202 "$PWD" && echo RC=0 || echo RC=$?')
    return subprocess.run(["bash", "-c", body], cwd=REPO, env=env, capture_output=True, text=True,
                          timeout=60, check=False)


@pytest.mark.parametrize("stub_rc,want", [(0, "RC=0"), (1, "RC=1"), (2, "RC=1"), (124, "RC=1")])
def test_the_lib_refuses_an_overlay_and_any_unreadable_read(tmp_path, stub_rc, want):
    r = _lib(stub_rc, tmp_path)
    assert want in r.stdout, (r.stdout, r.stderr)
    assert "stub args: --host 10.77.9.202" in r.stdout
    if stub_rc == 1:
        assert "a CG is keyed over the strih program" in r.stderr
    elif stub_rc:
        assert "cannot tell what is keyed over the program" in r.stderr


def test_the_e2e_runs_the_preflight_in_0_8_before_any_deploy():
    src = (REPO / "scripts/recording-e2e.sh").read_text()
    assert '. "$HERE/lib/cg-overlay-preflight.sh"' in src
    call = src.index('cg_overlay_preflight_assert "$STRIH" "$HERE" || exit 1')
    assert src.index('echo "[0/8] reachability preflight') < call < src.index('echo "[0/8] DanteSync NTP+PTP gate')


def test_a_crash_of_the_check_is_unreadable_never_an_overlay(tmp_path):
    # review 11.12.2026: an uncaught exception (here obs_phase2 missing beside the script) exited 1, which
    # the lib reports as "a CG is keyed over the strih program" -- the operator is sent to the wrong fix.
    lone = tmp_path / "dsk_overlay_check.py"
    lone.write_text((REPO / "scripts" / "dsk_overlay_check.py").read_text())
    r = subprocess.run([sys.executable, "-I", str(lone), "--host", "192.0.2.1"], capture_output=True,
                       text=True, timeout=60, check=False)
    assert r.returncode == 2, (r.returncode, r.stdout, r.stderr)
    assert "cg-overlay:" in r.stdout
