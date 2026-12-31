"""issues 1459 + 1766: the verdict line of the measurer on dev2 keeps the shape its readers parse and names no setting."""

import pathlib
import sys
import types

_ROOT = pathlib.Path(__file__).resolve().parents[2]
_SCRIPTS = _ROOT / "scripts"
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))

import av_sync_measure  # noqa: E402


# ── av_sync_measure: the verdict line keeps its shape ─────────────────────────────────────


def _one(monkeypatch, tmp_path, capsys, offset_frames):
    media = tmp_path / "clip.mp4"
    media.write_bytes(b"x")
    monkeypatch.setattr(av_sync_measure, "measure", lambda *a, **k: [(offset_frames, 8.0, None)])
    monkeypatch.setattr(av_sync_measure, "deliver_alert", lambda *a, **k: None)
    args = types.SimpleNamespace(
        grab=None, media=str(media), calibration_log=None, threshold_ms=30,
        outer_loop=False, webhook=None,
    )
    rc = av_sync_measure.one_measurement(args, tmp_path)
    assert rc == 0
    return capsys.readouterr().out.strip().splitlines()[-1]


def test_verdict_line_keeps_its_parsed_shape(monkeypatch, tmp_path, capsys):
    line = _one(monkeypatch, tmp_path, capsys, 2)
    assert line.endswith("AV offset +2 fr (+80 ms) conf 8.0 :: Obraz mešká za zvukom o 80 ms.")


def test_verdict_line_for_late_sound(monkeypatch, tmp_path, capsys):
    line = _one(monkeypatch, tmp_path, capsys, -3)
    assert line.endswith(":: Zvuk mešká za obrazom o 120 ms.")
