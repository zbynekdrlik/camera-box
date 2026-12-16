#!/usr/bin/env python3
"""issue 1592 -- the pure decision of the dev1 capture-loss pager (scripts/capture-loss-alert-watchdog.sh).

WHY (owner 12.12.2026, after the Poprad concert): cam1 lost 7, cam3 21 and cam4 (the Teradek) 65
captured frames during the production -- V4L2 corrupted / dropped buffers while the camera's HDMI
input re-synced -- and each camera counted them on its `:8896/video.json` (`capture_lost` /
`capture_dropped` / `capture_corrupted`, cumulative since the camera-box start). Nobody read them
until the next day. The owner: a live loss must be seen during the service, per camera per 10 min,
and only when it is non-zero (no flood).

One camera, one pass: the page read now against the base read kept in the watchdog's state.
  UNREACHABLE  no page read (the fetch failed)                    base kept, no page
  INVALID      not this camera's schema-1 page with the counters  base kept, no page
  SETTLING     read within SETTLE_S of the camera-box start        base kept, no page
  BASELINE     no base yet                                         new base, no page
  RESTART      another run_id (camera-box restarted: counters 0)   new base, no page
  REBASE       a counter went back on the same run                 new base, no page
  LOSS         capture_dropped or capture_corrupted grew           new base, ONE page line
  CLEAN        neither grew (capture_lost alone is never a page)   new base, no page
The input is a STEP of cumulative counters between two reads (the quality-gated-input rule of
watchdog-notify-dedup.md: never a since-start quantity on its own).

Only the DEVICE counters page (the lane review, recorded on issue 1592 for the supervisor): `capture_lost`
adds max(0, sent - captured) per 5-s window, and a healthy free-running camera slower than the genlock
grid emits one starvation repeat per slot crossing (~every 17 min, .claude/rules/capture-phase-tracker.md),
so it grows with no input fault: on 12.12 cam7 read 2 lost, 0 dropped, 0 corrupted, and the finding
graded its input clean. Every real burst of 12.12 grew the device counters (cam1 7 corrupted / 8 dropped,
cam3 18 / 18, cam4 97 / 99). A LOSS page still names a grown `capture_lost` beside them.

SETTLING (the owner's 1.12.2026 rule: a start is not counted; obs_loss_decision's 60 s window): the
counters are 0 until the first 5-s fold and the open itself may corrupt a buffer, so a read taken
less than SETTLE_S after `run_start` never becomes a base -- the next pass takes one.

CLI (the watchdog's I/O stays in bash):
  analyze --cam C --reachable 0|1 --now EPOCH [--base-run R --base-lost N --base-dropped N
          --base-corrupted N --base-epoch EPOCH]    the page body on stdin -> key=value lines
  sample --cam C                                    the page body on stdin -> the camera's frame counter
                                                    and the time it last moved, for the cadence pager
                                                    (scripts/cadence-alert-watchdog.sh, issue 1567)
  roster                                            `camN|<dev1 address>` per layout camera of
                                                    both venues (dantesync_fleet.camera_rows)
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
# The counters that page: the device's own (a V4L2 sequence gap, a buffer flagged corrupted).
PAGING = ("dropped", "corrupted")
SETTLE_S = 60
_RUN_ID_RE = re.compile(r"[0-9A-Za-z:._-]{0,128}")
# The Slovak words of the page, one per counter (genitive plural after a colon reads for any count).
WORDS = {"corrupted": "poškodených", "dropped": "zahodených", "lost": "chýbajúcich"}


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


def page_text(cam: str, deltas: dict, minutes: int) -> str:
    """ONE plain Slovak line for the owner's phone: the camera, the window and what grew."""
    parts = [f"{WORDS[k]}: {deltas[k]}" for k in ("corrupted", "dropped", "lost") if deltas[k] > 0]
    return (f"⚠️ Kamera {cam} stratila snímky na vstupe za posledných {minutes} min ({', '.join(parts)}). "
            "Je to pred sieťou: HDMI kábel, kamera, bezdrôtový link alebo grabber v camboxe.")


def decide(cam: str, doc, base, now: int) -> dict:
    """One camera, one pass -> {verdict, lost, dropped, corrupted (deltas), minutes, page, next, why}.
    `next` is the new base (None = keep the old one); `page` is "" unless the verdict is LOSS."""
    out = {"verdict": "", "lost": 0, "dropped": 0, "corrupted": 0, "minutes": 0, "page": "", "next": None,
           "why": ""}
    if doc is None:
        out["verdict"] = "UNREACHABLE"
        return out
    reading = _reading(cam, doc)
    if isinstance(reading, str):
        out.update(verdict="INVALID", why=reading)
        return out
    if settling(doc):
        out["verdict"] = "SETTLING"
        return out
    run, counts = reading
    nxt = {"run": run, **counts, "epoch": now}
    out["next"] = nxt
    if not base:
        out["verdict"] = "BASELINE"
        return out
    if base.get("run") != run:
        out["verdict"] = "RESTART"
        return out
    deltas = {k: counts[k] - int(base.get(k) or 0) for k, _ in COUNTERS}
    if any(d < 0 for d in deltas.values()):
        out["verdict"] = "REBASE"
        return out
    out.update(deltas)
    if not any(deltas[k] for k in PAGING):
        out["verdict"] = "CLEAN"
        return out
    minutes = max(1, round((now - int(base.get("epoch") or now)) / 60))
    out.update(verdict="LOSS", minutes=minutes, page=page_text(cam, deltas, minutes))
    return out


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


def _int_or_none(text):
    try:
        return int(text)
    except (TypeError, ValueError):
        return None


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("analyze")
    a.add_argument("--cam", required=True)
    a.add_argument("--reachable", type=int, choices=(0, 1), required=True)
    a.add_argument("--now", type=int, required=True)
    for k in ("run", "lost", "dropped", "corrupted", "epoch"):
        a.add_argument(f"--base-{k}", default="")
    sub.add_parser("sample").add_argument("--cam", required=True)
    sub.add_parser("roster")
    args = ap.parse_args(argv)
    if args.cmd == "roster":
        for line in roster():
            print(line)
        return 0
    doc = None
    if args.cmd == "sample" or args.reachable:
        try:
            doc = json.loads(sys.stdin.read())
        except ValueError:
            doc = "unparsable"
    if args.cmd == "sample":
        for k, v in frame_sample(args.cam, doc).items():
            print(f"{k}={v}")
        return 0
    base = None
    if args.base_run or args.base_epoch:
        base = {"run": args.base_run, "epoch": _int_or_none(args.base_epoch)}
        for k, _ in COUNTERS:
            base[k] = _int_or_none(getattr(args, f"base_{k}"))
        if base["epoch"] is None or any(base[k] is None for k, _ in COUNTERS):
            base = None  # a damaged base re-bases (no page), never a false delta
    r = decide(args.cam, doc, base, args.now)
    print(f"verdict={r['verdict']}")
    for k in ("lost", "dropped", "corrupted", "minutes"):
        print(f"{k}={r[k]}")
    print(f"why={r['why']}")
    nxt = r["next"]
    print(f"keep={0 if nxt else 1}")
    if nxt:
        for k in ("run", "lost", "dropped", "corrupted", "epoch"):
            print(f"next_{k}={nxt[k]}")
    print(f"page={r['page']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
