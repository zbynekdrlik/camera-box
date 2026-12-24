"""Issue 1659 -- the steady-tone verdict on the recorded program audio.

The E2E was green while mbc lost samples: it read counters of the OBS inputs, never the sound. While the
test records, cam2 plays two quiet steady tones under its marker, and scripts/program_audio_tones.py must
find every hole, repeat or jump in them, name its time, and never pass a track without the tones.

Tier-0: numpy + ffmpeg, no rig.
"""
import json
import pathlib
import subprocess
import sys
import wave

import numpy as np
import pytest

SCRIPTS = pathlib.Path(__file__).resolve().parents[2] / "scripts"
sys.path.insert(0, str(SCRIPTS))

import program_audio_tones as pt

FS = 48000
LEVEL = 10 ** (-30 / 20)


def marker(n, rng, every_s=0.5):
    """cam2's QPSK marker: ten 442 Hz symbols, smoothed at the symbol edges, twice a second."""
    out = np.zeros(n)
    length = int(10 / 442 * FS)
    t = np.arange(length) / FS * 442
    frac = t % 1
    env = np.where(frac < .25, .5 - .5 * np.cos(frac / .25 * np.pi),
                   np.where(frac > .75, .5 - .5 * np.cos((1 - frac) / .25 * np.pi), 1.0))
    for s in range(FS // 4, n - length, int(every_s * FS)):
        phase = rng.integers(0, 4, 10)[np.minimum(t.astype(int), 9)] * np.pi / 2
        out[s:s + length] = .5 * env * np.sin(2 * np.pi * t + phase)
    return out


def track(seconds=20.0, level=LEVEL, noise_db=-75.0, seed=3, edit=None, tones=pt.TONES_HZ):
    """The recorded program as the rig gave it on 24.12.2026: cam2's sound card wanders by up to 150 ppm, a limiter
    takes 10 dB off the tones at each marker; `edit` is applied to that, then the analogue noise."""
    rng = np.random.default_rng(seed)
    n = int(seconds * FS)
    t = np.arange(n) / FS
    t = t + 1e-6 * (3000 * np.sin(2 * np.pi * t / 60) / 6.3 * 3 + 3 * np.sin(2 * np.pi * 9 * t))
    marks = marker(n, rng)
    since = (np.arange(n) - FS // 4) % (FS // 2) / FS
    limiter = 10 ** (-10 / 20 * np.where(np.arange(n) >= FS // 4, np.exp(-since / .08), 0.0))
    x = limiter * sum(level * np.sin(2 * np.pi * f * t + i) for i, f in enumerate(tones)) + marks
    if edit is not None:
        x = edit(x)
    return x + 10 ** (noise_db / 20) * rng.standard_normal(len(x))


def hole(at_s, samples):
    def edit(x):
        x = x.copy()
        a = int(at_s * FS)
        x[a:a + samples] = 0
        return x
    return edit


def drop(at_s, samples):
    a = int(at_s * FS)
    return lambda x: np.concatenate([x[:a], x[a + samples:]])


def repeat(at_s, samples):
    a = int(at_s * FS)
    return lambda x: np.concatenate([x[:a], x[a - samples:a], x[a:]])


def test_a_clean_track_passes():
    v = pt.judge(track(60))
    assert v["verdict"] == "PASS", v
    assert v["events"] == [] and v["coverage"] > pt.MIN_COVERAGE


@pytest.mark.parametrize("samples", [5, 12, 48, 256, 4800, 48000])
def test_a_hole_fails_and_is_named(samples):
    v = pt.judge(track(edit=hole(8.45, samples)))
    assert v["verdict"] == "FAIL", v
    assert abs(v["events"][0]["at_s"] - 8.45) < 0.03


@pytest.mark.parametrize("edit", [drop, repeat])
@pytest.mark.parametrize("samples", [1, 16, 48, 96, 192, 256, 480, 960])
def test_a_lost_or_repeated_block_without_silence_fails(edit, samples):
    v = pt.judge(track(edit=edit(8.45, samples)))
    assert v["verdict"] == "FAIL", v
    assert abs(v["events"][0]["at_s"] - 8.45) < 0.03


def test_the_round_frequencies_would_hide_a_block_of_96_samples():
    """Why the pair is 17527 / 18428: 17500 and 18500 repeat together every 96 samples."""
    n = np.array(sorted({b * k for b in (48, 64, 128) for k in range(1, 1920 // b + 1)})) / FS

    def trace(tones):
        return min(np.sqrt(sum(np.abs(np.exp(2j * np.pi * f * n) - 1) ** 2 for f in tones)))
    assert trace((17500, 18500)) < 1e-9
    assert trace(pt.TONES_HZ) > 1.1 * pt.STEP_MIN


@pytest.mark.parametrize("edit", [hole(8.257, 960), drop(8.257, 256)])
def test_a_big_fault_under_the_marker_fails(edit):
    """The marker sounds from 8.25 s on: clicks are not judged there, a hole and a big step are."""
    v = pt.judge(track(edit=edit))
    assert v["verdict"] == "FAIL" and abs(v["events"][0]["at_s"] - 8.257) < 0.03, v


def test_no_tones_is_never_a_pass():
    v = pt.judge(track(level=0.0))
    assert v["verdict"] == "UNKNOWN" and "tone" in v["reason"]


def test_one_missing_tone_is_never_a_pass():
    v = pt.judge(track(tones=(pt.TONES_HZ[0],)))
    assert v["verdict"] == "UNKNOWN"


def test_tones_that_stop_half_way_fail():
    v = pt.judge(track(edit=lambda x: np.concatenate([x[:10 * FS], np.zeros(10 * FS)])))
    assert v["verdict"] == "FAIL"


def test_a_covered_track_is_never_a_pass():
    """Loud foreign sound in the marker's band hides the tones' faults: not measured, so not passed."""
    n = 20 * FS
    loud = .3 * np.sin(2 * np.pi * 500 * np.arange(n) / FS)
    v = pt.judge(track() + loud)
    assert v["verdict"] != "PASS"


def write_wav(path, chans):
    data = np.stack(chans, 1)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(len(chans))
        w.setsampwidth(2)
        w.setframerate(FS)
        w.writeframes((np.clip(data, -1, 1) * 32767).astype("<i2").tobytes())


def run_cli(path, *extra):
    r = subprocess.run([sys.executable, str(SCRIPTS / "program_audio_tones.py"), str(path), *extra],
                       capture_output=True, text=True, check=False)
    return r.returncode, json.loads(r.stdout.strip().splitlines()[-1])


def test_the_recording_codec_keeps_the_fault_and_the_clean_track(tmp_path):
    clean, bad = track(30), track(30, edit=hole(14.45, 12))
    for name, right, want in (("clean", clean, 0), ("bad", bad, 1)):
        write_wav(tmp_path / f"{name}.wav", [clean, right])
        subprocess.run(["ffmpeg", "-v", "error", "-i", str(tmp_path / f"{name}.wav"), "-c:a", "aac", "-b:a", "320k",
                        str(tmp_path / f"{name}.mp4")], check=True)
        rc, doc = run_cli(tmp_path / f"{name}.mp4")
        assert rc == want, doc
    # the fault is only on the right channel: each channel is judged alone, never a mix of both
    assert [c["verdict"] for c in doc["channels"]] == ["PASS", "FAIL"]


def test_an_unreadable_file_is_unknown(tmp_path):
    rc, doc = run_cli(tmp_path / "none.mp4")
    assert rc == 2 and doc["verdict"] == "UNKNOWN"
