#!/usr/bin/env python3
"""issue 1553 -- does every measured camera film the QR screen? One read of the strih's camera inputs, before a run.

The verdict compares the cameras with each other: one camera that reads a painter QR proves the painter is on
the screen, so another one that reads none in every round is not aimed at it (22.12.2026: cam5 filmed the
stage). When no camera reads one, nothing is said about the aim: the standing painter may be off (EVENT mode)
and the harness starts its own later. Screenshots + decoding are qr_align_pins', never a second reader.

Exit 0 = ok or nothing to say, 1 = a camera does not film the QR screen, 2 = OBS could not be read."""

import argparse
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


def read_cameras(inputs, shoot, *, rounds, pause_s):
    """{input: a painter QR was read in some round}; an input already read is not read again."""
    seen = {s: False for s in inputs}
    for i in range(rounds):
        left = [s for s in inputs if not seen[s]]
        if not left:
            break
        if i:
            time.sleep(pause_s)
        for s, ok in shoot(left).items():
            seen[s] = seen[s] or ok
    return seen


def verdict(seen):
    blind = [s for s, ok in seen.items() if not ok]
    if not blind:
        return 0, "ok: every measured camera films the QR screen (%s)" % ", ".join(seen)
    if len(blind) == len(seen):
        return 0, "NOTE: no camera shows a painter QR -- the standing painter may be off, the aim is not judged"
    return 1, "no painter QR in the picture of: %s (the other cameras read it, so the screen is on)" % ", ".join(blind)


def obs_shooter(host, password):
    import qr_align_pins as q

    def shoot(sources):
        shots = q.barrier_screenshot(sources, host, password, 1920, 1080)
        return {s: q.has_painter_payload(texts) for s, (texts, _t) in shots.items()}
    return shoot


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--host", required=True)
    ap.add_argument("--inputs", required=True, help="comma-separated strih inputs")
    ap.add_argument("--password", default=os.environ.get("OBS_PASSWORD", ""))
    ap.add_argument("--rounds", type=int, default=8)
    a = ap.parse_args()
    inputs = [s for s in a.inputs.split(",") if s]
    try:
        seen = read_cameras(inputs, obs_shooter(a.host, a.password), rounds=a.rounds, pause_s=1.0)
    except Exception as e:  # noqa: BLE001 -- an unreadable OBS is its own verdict (exit 2), never a traceback
        print("OBS on %s could not be read: %s" % (a.host, e))
        return 2
    rc, line = verdict(seen)
    print(line)
    return rc


if __name__ == "__main__":
    sys.exit(main())
