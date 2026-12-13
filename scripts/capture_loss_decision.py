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
  BASELINE     no base yet                                         new base, no page
  RESTART      another run_id (camera-box restarted: counters 0)   new base, no page
  REBASE       a counter went back on the same run                 new base, no page
  LOSS         any counter grew since the base                     new base, ONE page line
  CLEAN        nothing grew                                         new base, no page
The input is a STEP of cumulative counters between two reads (the quality-gated-input rule of
watchdog-notify-dedup.md: never a since-start quantity on its own).

CLI (the watchdog's I/O stays in bash):
  analyze --cam C --reachable 0|1 --now EPOCH [--base-run R --base-lost N --base-dropped N
          --base-corrupted N --base-epoch EPOCH]    the page body on stdin -> key=value lines
  roster                                            `camN|<dev1 address>` per layout camera of
                                                    both venues (dantesync_fleet.camera_rows)
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import sys
from pathlib import Path

_SCRIPTS = Path(__file__).resolve().parent
COUNTERS = (("lost", "capture_lost"), ("dropped", "capture_dropped"), ("corrupted", "capture_corrupted"))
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
    return (str(doc.get("run_id") or ""), counts)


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
    if not any(deltas.values()):
        out["verdict"] = "CLEAN"
        return out
    minutes = max(1, round((now - int(base.get("epoch") or now)) / 60))
    out.update(verdict="LOSS", minutes=minutes, page=page_text(cam, deltas, minutes))
    return out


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
    sub.add_parser("roster")
    args = ap.parse_args(argv)
    if args.cmd == "roster":
        for line in roster():
            print(line)
        return 0
    doc = None
    if args.reachable:
        try:
            doc = json.loads(sys.stdin.read())
        except ValueError:
            doc = "unparsable"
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
