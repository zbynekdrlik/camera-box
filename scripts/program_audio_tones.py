#!/usr/bin/env python3
"""Issue 1659 -- does the recorded program hold every sample of the sound that cam2 sent?

While the E2E records, cam2 plays two quiet steady tones (TONES_HZ) under its QPSK marker. Their course is
known for every sample, so whatever a box on the way does to the sound (FOH, mbc, the network, OBS) shows in
the recording, also when that box sends its hole on in a gapless flow:

  click  a short burst outside the tones: samples replaced by silence or by something else;
  step   the tones go on from another place: samples lost or repeated;
  gone   the tones are missing for a while: a long hole.

The pair is not round on purpose. 17500 and 18500 Hz repeat together every 96 samples, so a lost block of 96,
192 or 480 samples would leave no trace; the smallest trace of TONES_HZ over every block size in use (multiples of
48, 64 and 128 samples up to 40 ms) is above STEP_MIN (a test pins it).

The first recording on the rig (24.12.2026) set the limits. cam2's USB sound card follows the USB clock, so its
speed wanders by up to 150 ppm: a step is measured against the turn just before and after it, never against the
whole track. The marker (442 Hz, 23 ms twice a second) is loud: a limiter on the way takes 10 dB off the tones and
lets them back within 0.2 s, so only a drop far below that is `gone`; around the marker clicks are not judged and
only a big step counts. `coverage` says how much was measured in full. Each channel is judged alone.

Verdict: PASS; FAIL = an event; UNKNOWN = not measurable (no tones, too weak, too little coverage, unreadable
file). The E2E treats UNKNOWN as a failure. A hole of 2 samples (0.04 ms) is mostly found, not always.

CLI: program_audio_tones.py FILE [--stream K] [--channels N] -> one JSON line; exit 0 PASS, 1 FAIL, 2 UNKNOWN.
"""
import argparse
import functools
import json
import os
import sys

import numpy as np

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from vban_sine_continuity import AnalysisError, read_channel

FS = 48000
TONES_HZ = (17527, 18428)
CHUNK = 20 * FS           # analysed per 20 s, with PAD on both sides
PAD = FS // 2
EDGE = FS // 4            # the filter's ends of the file are not judged
CLICK_BAND_HZ = (8000.0, 16500.0)   # above the marker's tail, below the tones
NOTCH_HZ = 100.0          # a soft notch per tone: a sharp one would ring 100 ms around a step
CLICK_WIN = 48
CLICK_DB = 20.0           # a click is this far above the chunk's own median
HOP = 8                   # steps are looked for every 0.17 ms
STEP_WIN = 160            # 1/300 s: the other tone, 901 Hz away, averages out over it (3.003 turns)
STEP_LAG = 88             # the tone's phase is read this far before and after: 3.7 ms apart
NOISE_WIN = 320
NOISE_OFF_HZ = 450        # the noise line: 3 turns of NOISE_WIN from both tones
STEP_MIN = 0.38           # |change of the unit phasors|, both tones together; the wander alone reached 0.30
STEP_MIN_MARKER = 1.3     # around the marker, where the wander alone reached 0.89
GONE_DB = -20.0           # against the tone's own level; the limiter takes 10 dB
MIN_LEVEL_DB = -60.0      # a tone weaker than this in the recording is not a measurement
MIN_SNR_DB = 12.0         # a tone against the noise of a STEP_WIN window
MARKER_BAND_HZ = (200.0, 900.0)
MARKER_DB = -40.0
MARKER_PAD = int(0.03 * FS)
MIN_COVERAGE = 0.7        # the marker takes 21 %
MERGE_S = 0.05
EVENT_LIMIT = 50


def _moving_mean(x, w):
    """The mean of x over w samples centred on each sample (zeros beyond the ends)."""
    c = np.concatenate([np.zeros(1, x.dtype), np.cumsum(x)])
    out = np.zeros(len(x), x.dtype)
    h = w // 2
    out[h:len(x) - w + h + 1] = (c[w:] - c[:-w]) / w
    return out


def _widen(mask, pad):
    return _moving_mean(mask.astype(float), 2 * pad + 1) > 0.25 / (2 * pad + 1)


def _db(p):
    return 10.0 * np.log10(np.maximum(p, 1e-20))


def _tone_levels(x):
    """The level in dBFS of each tone (the upper quartile of 7 ms windows, so a tone that stops half way still
    has one), and of a line beside it (the noise), from one second out of every five."""
    rows = {f: ([], []) for f in TONES_HZ}
    t = np.arange(FS) / FS
    for a in range(EDGE, len(x) - FS - EDGE + 1, 5 * FS):
        part = x[a:a + FS]
        for f in TONES_HZ:
            for i, g in enumerate((f, f + NOISE_OFF_HZ)):
                z = (part * np.exp(-2j * np.pi * g * t)).reshape(-1, NOISE_WIN).mean(1)
                rows[f][i].append(2.0 * np.abs(z))
    return [tuple(20.0 * np.log10(max(float(np.percentile(np.concatenate(r), 75)), 1e-10)) for r in rows[f])
            for f in TONES_HZ]


@functools.lru_cache(maxsize=4)
def _filters(n):
    """(marker band, click band without the tones, the two mixers) for a chunk of n samples."""
    fr = np.fft.rfftfreq(n, 1.0 / FS)
    low = (fr > MARKER_BAND_HZ[0]) & (fr < MARKER_BAND_HZ[1])
    keep = ((fr > CLICK_BAND_HZ[0]) & (fr < CLICK_BAND_HZ[1])).astype(float)
    for f in TONES_HZ:
        keep *= -np.expm1(-((fr - f) / NOTCH_HZ) ** 2)
    t = np.arange(n) / FS
    return low, keep, [np.exp(-2j * np.pi * f * t) for f in TONES_HZ]


def _chunk_faults(x, levels):
    """(faults, usable) for a padded chunk: per sample the kind of fault (0 none, 1 click, 2 step, 3 gone)."""
    n = len(x)
    low_band, keep, mixers = _filters(n)
    spec = np.fft.rfft(x)
    low = np.fft.irfft(spec * low_band, n)
    usable = ~_widen(_db(2.0 * _moving_mean(low * low, NOISE_WIN)) > MARKER_DB, MARKER_PAD)
    rest = np.fft.irfft(spec * keep, n)
    power = _db(_moving_mean(rest * rest, CLICK_WIN))
    faults = np.zeros(n, dtype=np.int8)
    if usable.any():
        faults[power > np.median(power[usable]) + CLICK_DB] = 1
    d = STEP_LAG // HOP
    side = 4 * d              # clear of the windows of the step itself
    change = np.zeros(len(range(0, n, HOP)))
    lost = np.zeros(len(change), bool)
    for mixer, (level, _noise) in zip(mixers, levels):
        z = _moving_mean(x * mixer, STEP_WIN)[::HOP]
        gone = 2.0 * np.abs(z) < 10 ** ((level + GONE_DB) / 20.0)
        turn = np.ones(len(z), complex)
        turn[d:-d] = z[2 * d:] * np.conj(z[:-2 * d])
        turn /= np.maximum(np.abs(turn), 1e-20)
        around = np.ones(len(z), complex)
        around[side:-side] = turn[:-2 * side] + turn[2 * side:]
        around /= np.maximum(np.abs(around), 1e-20)
        change += np.where(_widen(gone, side + d), 0.0, np.abs(turn * np.conj(around) - 1.0) ** 2)
        lost |= gone
    full = usable[::HOP]
    step = np.sqrt(change) > np.where(full, STEP_MIN, STEP_MIN_MARKER)
    faults[~usable] = 0
    at = np.flatnonzero(step) * HOP
    faults[at[faults[at] == 0]] = 2
    faults[np.flatnonzero(lost) * HOP] = 3
    return faults, usable


KINDS = {1: "click", 2: "step", 3: "gone"}


def judge(x):
    """The verdict on one channel (float samples at 48 kHz)."""
    x = np.asarray(x, dtype=float)
    out = {"verdict": "UNKNOWN", "reason": "", "events": [], "event_count": 0, "coverage": 0.0,
           "seconds": round(len(x) / FS, 2), "tone_dbfs": [], "noise_dbfs": []}
    if len(x) < 4 * FS:
        out["reason"] = "the track is shorter than 4 s"
        return out
    levels = _tone_levels(x)
    out["tone_dbfs"] = [round(float(a), 1) for a, _ in levels]
    out["noise_dbfs"] = [round(float(b), 1) for _, b in levels]
    for f, (level, noise) in zip(TONES_HZ, levels):
        if level < MIN_LEVEL_DB or level - noise < MIN_SNR_DB:
            out["reason"] = f"the {f} Hz tone is not in the track ({level:.1f} dBFS, noise {noise:.1f})"
            return out
    marks, used, total = [], 0, 0
    for start in range(EDGE, len(x) - EDGE, CHUNK):
        end = min(start + CHUNK, len(x) - EDGE)
        a, b = max(0, start - PAD), min(len(x), end + PAD)
        faults, usable = _chunk_faults(x[a:b], levels)
        faults, usable = faults[start - a:end - a], usable[start - a:end - a]
        total += end - start
        used += int(usable.sum())
        where = np.flatnonzero(faults)
        marks.extend(zip((where + start).tolist(), faults[where].tolist()))
    events = []
    for pos, kind in marks:
        at = pos / FS
        if events and at - events[-1]["end_s"] <= MERGE_S:
            events[-1]["end_s"] = at
            events[-1]["kinds"].add(KINDS[kind])
        else:
            events.append({"at_s": at, "end_s": at, "kinds": {KINDS[kind]}})
    out["coverage"] = round(used / total, 4)
    out["event_count"] = len(events)
    out["events"] = [{"at_s": round(e["at_s"], 3), "end_s": round(e["end_s"], 3), "kinds": sorted(e["kinds"])}
                     for e in events[:EVENT_LIMIT]]
    if events:
        out["verdict"] = "FAIL"
        out["reason"] = f"{len(events)} fault(s) in the steady tones, the first at {events[0]['at_s']:.3f} s"
    elif out["coverage"] < MIN_COVERAGE:
        out["reason"] = f"only {out['coverage']:.1%} of the track could be measured"
    else:
        out["verdict"] = "PASS"
    return out


def judge_file(path, stream=0, channels=2):
    rows = []
    for c in range(channels):
        try:
            rows.append(judge(read_channel(path, stream, c)))
        except AnalysisError as e:
            rows.append({"verdict": "UNKNOWN", "reason": str(e), "events": []})
    order = [r["verdict"] for r in rows]
    verdict = "FAIL" if "FAIL" in order else "PASS" if order and set(order) == {"PASS"} else "UNKNOWN"
    return {"verdict": verdict, "channels": rows}


def main(argv=None):
    ap = argparse.ArgumentParser(description="the steady-tone verdict on a recording (issue 1659)")
    ap.add_argument("file")
    ap.add_argument("--stream", type=int, default=0)
    ap.add_argument("--channels", type=int, default=2)
    a = ap.parse_args(argv)
    doc = judge_file(a.file, a.stream, a.channels)
    print(json.dumps(doc))
    return {"PASS": 0, "FAIL": 1}.get(doc["verdict"], 2)


if __name__ == "__main__":
    sys.exit(main())
