#!/usr/bin/env python3
"""Issue 1553 -- what the network card, the kernel and the program queues of the OBS boxes lost during the recording.

Reads each box's `:8899/video-connections.json` `loss_stages` (scripts/bundle_state_loss.py: every loss with its time)
once, after the recording, and keeps the events between the JPEG XS link gate's two window marks. REPORT-ONLY by the
owner's rule: data sent again in time is no loss, and what stayed missing already fails the JPEG XS link gate and the
program-audio gate. This names WHERE the loss was: a red link with a quiet card was lost before the box. A box that
cannot be read is named, never shown as 0.

  e2e_wire_loss.py --dir OUTDIR --box strih=HOST --box stream=HOST [--verdict-json F]      exit 0 always (report-only)
"""
import argparse
import datetime as dt
import json
import os
import sys
import urllib.request

KEY = "wire_loss"
PLACES = {"card": "network card", "kernel": "kernel backlog", "queue": "program queue"}
SLACK_S = 11  # the box samples every 10 s: an event is stamped up to one period after its loss
DAY_S = 86400


def _sod(text):
    h, m, s = text.split(":")
    return int(h) * 3600 + int(m) * 60 + float(s)


def in_window(at, start, stop):
    """Is the event's local time of day between the two marks (HH:MM:SS.mmm, also over midnight)?"""
    t = dt.datetime.fromisoformat(at)
    off = (t.hour * 3600 + t.minute * 60 + t.second - _sod(start)) % DAY_S
    return off <= (_sod(stop) - _sod(start)) % DAY_S + SLACK_S


def judge(stages, start, stop):
    """One box: {lost: {place: n}, events, unread} over the window, or {error}."""
    if not isinstance(stages, dict) or not isinstance(stages.get("lost"), dict):
        return {"error": "the box serves no loss counters"}
    since = stages.get("since")
    now = dt.datetime.fromisoformat(stages["read_at"]) if stages.get("read_at") else None
    if not since or now is None:
        return {"error": "the box's counters carry no time"}
    age = (now.hour * 3600 + now.minute * 60 + now.second - _sod(start)) % DAY_S
    if dt.timedelta(seconds=age) > dt.timedelta(hours=12):
        return {"error": f"the last read of the counters ({stages['read_at']}) is older than the recording"}
    if dt.datetime.fromisoformat(since) > now - dt.timedelta(seconds=age):
        return {"error": f"the counters started at {since}, inside or after the recording"}
    ev = [e for e in stages.get("events") or []
          if now - dt.datetime.fromisoformat(e["at"]) < dt.timedelta(hours=12) and in_window(e["at"], start, stop)]
    return {"lost": {p: sum(int(e.get(p) or 0) for e in ev) for p in PLACES}, "events": ev,
            "unread": stages.get("unread") or []}


def lines(block):
    out = []
    for box, r in block.items():
        if r.get("error"):
            out.append(f"{box}: NOT READ ({r['error']})")
            continue
        lost = ", ".join(f"{PLACES[p]} {n}" for p, n in r["lost"].items())
        out.append(f"{box}: packets lost inside the PC: {lost}"
                   + (f"; not readable: {', '.join(map(str, r['unread']))}" if r["unread"] else ""))
        out += [f"  {e['at']} " + " ".join(f"{k}={e[k]}" for k in (*PLACES, "busy_pct", "top") if e.get(k))
                for e in r["events"][:10]]
    return out


def _marks(d, role):
    got = []
    for label in ("start", "stop"):
        with open(os.path.join(d, f"jxs-link-continuity-{role}-{label}.mark")) as f:
            got.append(f.read().rstrip("\n").split("\t")[2])
    if not all(got):
        raise ValueError("a window mark carries no time")
    return got


def read_box(d, role, host, port):
    try:
        start, stop = _marks(d, role)
        with urllib.request.urlopen(f"http://{host}:{port}/video-connections.json", timeout=10) as r:
            return judge(json.load(r).get("loss_stages"), start, stop)
    except (OSError, ValueError, IndexError, KeyError, TypeError, AttributeError) as e:
        return {"error": f"{type(e).__name__}: {e}"}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dir", required=True)
    ap.add_argument("--box", action="append", default=[], help="ROLE=HOST")
    ap.add_argument("--port", type=int, default=8899)
    ap.add_argument("--verdict-json", default="")
    a = ap.parse_args(argv)
    block = {role: read_box(a.dir, role, host, a.port) for role, host in (b.split("=", 1) for b in a.box)}
    for line in lines(block):
        print(line)
    if a.verdict_json and os.path.isfile(a.verdict_json):
        with open(a.verdict_json) as f:
            v = json.load(f)
        v[KEY] = block
        with open(a.verdict_json + ".tmp", "w") as f:
            json.dump(v, f, indent=1)
        os.replace(a.verdict_json + ".tmp", a.verdict_json)
    return 0


if __name__ == "__main__":
    sys.exit(main())
