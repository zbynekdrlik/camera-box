#!/usr/bin/env python3
"""issue 1553 (ROZHODNUTE 18.12.2026: one truth for the A/V) -- the release test's own A/V value against
the A/V-sync dock of the stream OBS, over the same recording. A disagreement fails the run.

  recording  `all_cambox_av_sync.residual_median_ms` of the verdict JSON (recording-verdict)
  dock       the median `offset_ms` of the `av-sync-dock: diag` lines between the two window marks, read
             from the log copy the program-audio gate made (scripts/lib/program-audio-continuity.sh)

LIMIT_MS = 30: libobs rounds the start of a recording by up to 10.7 ms either way (obs#192) and the test
picture's display walks through one 60 Hz refresh, 16.7 ms. The contradiction this exists for was 40 ms.

An OBS older than v0.4.105 writes no `offset_ms`: verdict SKIP, said in the report. Dock lines without
one usable value, a missing recording value or missing marks: UNKNOWN, which fails like FAIL.

CLI: av_dock_compare.py --dir OUTDIR --verdict-json FILE   rc 0 = PASS or SKIP, 1 = FAIL or UNKNOWN
     (the block goes into FILE as `av_dock_compare`).
"""
import argparse
import json
import os
import re
import statistics
import sys

import program_audio_continuity as pac

KEY = "av_dock_compare"
LIMIT_MS = 30.0
MIN_LINES = 6            # one minute of the dock's 10 s lines
_OFFSET = re.compile(r"av-sync-dock: diag .*\boffset_ms=(\S+)")


def dock_offsets(text, first_line, start_line, end_line):
    """(number of dock lines with the field in the window, [usable offsets]). `first_line` is the log's
    line number of the text's first line; the window is start_line..end_line, both inclusive."""
    seen, vals = 0, []
    for n, line in enumerate(text.splitlines(), first_line):
        if not start_line <= n <= end_line:
            continue
        m = _OFFSET.search(line)
        if not m:
            continue
        seen += 1
        if " locked=yes " not in line or " state=LIVE " not in line:
            continue
        if re.fullmatch(r"-?\d+(\.\d+)?", m.group(1)):
            vals.append(float(m.group(1)))
    return seen, vals


def decide(recording_ms, seen, offsets):
    res = {"recording_ms": recording_ms, "dock_ms": None, "dock_lines": len(offsets), "limit_ms": LIMIT_MS,
           "gates_overall_pass": True, "reason": ""}

    def out(verdict, reason=""):
        return dict(res, verdict=verdict, reason=reason, **{"pass": verdict in ("PASS", "SKIP")})

    if not seen:
        return out("SKIP", "this OBS writes no dock offset into its log (obs older than v0.4.105)")
    if len(offsets) < MIN_LINES:
        return out("UNKNOWN", f"the dock had a value in only {len(offsets)} of its {seen} lines")
    res["dock_ms"] = round(statistics.median(offsets), 1)
    if recording_ms is None:
        return out("UNKNOWN", "the recording has no A/V value to compare with")
    res["difference_ms"] = round(abs(recording_ms - res["dock_ms"]), 1)
    if res["difference_ms"] > LIMIT_MS:
        return out("FAIL", f"the two differ by {res['difference_ms']} ms")
    return out("PASS")


def _mark(path):
    """(the OBS log's name, its line count) of a window mark."""
    with open(path, encoding="utf-8") as f:
        name, count = f.readline().rstrip("\n").split("\t")
    return name, int(count)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--dir", required=True)
    ap.add_argument("--verdict-json", required=True)
    a = ap.parse_args(argv)
    with open(a.verdict_json, encoding="utf-8") as f:
        value = (json.load(f).get("all_cambox_av_sync") or {}).get("residual_median_ms")
    base = os.path.join(a.dir, "program-audio-continuity")
    try:
        (name, start), (stop_name, end) = _mark(base + "-start.mark"), _mark(base + "-stop.mark")
        if name != stop_name:
            raise ValueError("OBS restarted while recording")
        with open(base + "-log.from", encoding="utf-8") as f:
            first = int(f.read())
        with open(base + "-log.txt", encoding="utf-8", errors="replace") as f:
            res = decide(value, *dock_offsets(f.read(), first, start, end))
    except (OSError, ValueError) as e:
        res = dict(decide(value, 1, []), reason=f"the stream OBS log of the recording was not read ({e})")
    pac.merge_into(a.verdict_json, res, KEY)
    print(f"[av-dock] {res['verdict']}: recording {res['recording_ms']} ms, dock {res['dock_ms']} ms "
          f"({res['dock_lines']} lines), limit {LIMIT_MS:g} ms {res['reason']}".rstrip())
    return 0 if res["pass"] else 1


if __name__ == "__main__":
    sys.exit(main())
