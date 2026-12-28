#!/usr/bin/env python3
"""The ONE reader of a camera's `:8896/video.json` and of the camera roster for the dev1 watchdogs (issue 1592).

The capture-loss pager this file was written for went on 27.12.2026: dcontroller raises that alarm now
(issue 1642). The cadence pager (scripts/cadence-alert-watchdog.sh, issue 1567) reads through it:

  sample --cam C     the page body on stdin -> the camera's frame counter and the time it last moved
  roster             `camN|<dev1 address>` per layout camera of both venues (dantesync_fleet.camera_rows)

A read less than SETTLE_S after `run_start` is SETTLING (the owner's 1.12.2026 rule: a start is not counted).
"""
from __future__ import annotations

import argparse
import calendar
import importlib.util
import json
import re
import sys
import time
from pathlib import Path

_SCRIPTS = Path(__file__).resolve().parent
COUNTERS = (("lost", "capture_lost"), ("dropped", "capture_dropped"), ("corrupted", "capture_corrupted"))
SETTLE_S = 60
_RUN_ID_RE = re.compile(r"[0-9A-Za-z:._-]{0,128}")


def _count(v):
    return v if isinstance(v, int) and not isinstance(v, bool) and v >= 0 else None


def _reading(cam: str, doc):
    """DOC -> (run_id, {lost, dropped, corrupted}) or the reason it is not this camera's usable page."""
    if not isinstance(doc, dict):
        return "not a JSON object"
    if doc.get("schema") != 1:
        return f"schema {doc.get('schema')!r}, expected 1"
    if str(doc.get("node", "")).casefold() != cam.casefold():
        return f"answered as node {doc.get('node')!r}, not {cam!r}"
    counts = {k: _count(doc.get(field)) for k, field in COUNTERS}
    missing = [field for k, field in COUNTERS if counts[k] is None]
    if missing:
        return f"no usable {', '.join(missing)}"
    run = doc.get("run_id") or ""
    # the run id goes into the key=value output and the state file: a plain token only
    if not isinstance(run, str) or not _RUN_ID_RE.fullmatch(run):
        return "no usable run_id"
    return (run, counts)


def _utc_epoch(text):
    """`2026-12-12T17:00:00Z` (camera-box's rfc3339_utc) -> unix seconds, None when not that shape."""
    try:
        return calendar.timegm(time.strptime(text, "%Y-%m-%dT%H:%M:%SZ"))
    except (TypeError, ValueError):
        return None


def settling(doc) -> bool:
    """Was this read taken less than SETTLE_S after the camera-box start (both times from the box's own
    clock)? An unreadable time is never settling (the read is graded)."""
    start, read = _utc_epoch(doc.get("run_start")), _utc_epoch(doc.get("read_at"))
    return start is not None and read is not None and 0 <= read - start < SETTLE_S


def frame_sample(cam: str, doc) -> dict:
    """DOC -> {state, run, frames, epoch, why}: `capture_frames` and `capture_window_at`, the two values
    camera-box writes at the same 5-s fold (`read_at` is the moment of the request, up to 5 s later).
    state: OK / SETTLING (the first SETTLE_S of a run) / NO_WINDOW (nothing captured yet) / INVALID."""
    out = {"state": "INVALID", "run": "", "frames": "", "epoch": "", "why": ""}
    reading = _reading(cam, doc)
    if isinstance(reading, str):
        return {**out, "why": reading}
    frames, at = _count(doc.get("capture_frames")), doc.get("capture_window_at", "")
    if at is None:
        return {**out, "state": "NO_WINDOW"}
    epoch = _utc_epoch(at)
    if frames is None or epoch is None:
        return {**out, "why": "no usable capture_frames / capture_window_at"}
    if settling(doc):
        return {**out, "state": "SETTLING"}
    return {**out, "state": "OK", "run": reading[0], "frames": frames, "epoch": epoch}


def roster() -> list:
    """`camN|<dev1 address>` for every camera a venue fact file lists, both venues (the one reader:
    scripts/dantesync_fleet.py camera_rows). Raises on a broken fact, like that reader."""
    spec = importlib.util.spec_from_file_location("dantesync_fleet", _SCRIPTS / "dantesync_fleet.py")
    dsf = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(dsf)
    return ["|".join(row.split("|")[:2]) for row in dsf.camera_rows()]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("sample").add_argument("--cam", required=True)
    sub.add_parser("roster")
    args = ap.parse_args(argv)
    if args.cmd == "roster":
        for line in roster():
            print(line)
        return 0
    try:
        doc = json.loads(sys.stdin.read())
    except ValueError:
        doc = "unparsable"
    for k, v in frame_sample(args.cam, doc).items():
        print(f"{k}={v}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
