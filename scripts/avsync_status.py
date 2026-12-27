#!/usr/bin/env python3
"""Issue 1642 -- `GET /api/status` of the lip-sync measurement on dev2, dcontroller's rig-service contract 2.

scripts/avsync-measure-dev2.sh writes one line per venue and pass, `<epoch>\\t<status>`, to
~/.camera-box/avsync-watchdog-heartbeat-<venue>.txt. `document` reads those lines at request time and judges
them with avsync_lineup's own deciders (the ones the dev1 watchdogs page with):

  * no pass for STALE_S (also: no file)       -> warn, the measurement does not run
  * `no-signal:` (the stream cannot be read)  -> nothing to judge: a venue that does not stream looks the same
  * a measured clip with silent audio, or a wedged pass -> bad
  * a confident offset out of the band         -> bad; an unusable or in-band clip -> ok

A clip can only be measured while the stream runs, so a fresh measured line needs no other proof of "live".
`GET /rows/<venue>` is the venue's day logs of yesterday and today, `<epoch>\\t<status>` per line, for the
session report of the dev1 watchdog (scripts/avsync-heartbeat-alert-watchdog.sh).

Read-only: it starts nothing, measures nothing and opens no connection.
"""
from __future__ import annotations

import argparse
import json
import os
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import avsync_lineup as lineup

PORT = 9898         # on dev2 8880 + 8888 belong to other projects; 8898 is dsync on every box
STALE_S = 900       # a pass every ~90 s, at most 600 s long (the unit's TimeoutStartSec)
_RANK = {"ok": 0, "warn": 1, "bad": 2}


def read_line(path):
    """(epoch, status) of a heartbeat file, (None, "") when it is missing or unreadable."""
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            epoch, _, status = fh.read().strip().partition("\t")
        return int(epoch), status
    except (OSError, ValueError):
        return None, ""


def judge(venue, epoch, status, now):
    """(health, problem or None, the venue's own fields)."""
    age = None if epoch is None else int(now - epoch)
    offset, conf = lineup.parse_offset(status)
    fields = {"epoch": epoch, "age_s": age, "offset_ms": offset, "confidence": conf, "last": status or None}
    name = venue.upper()
    if not lineup.heartbeat_fresh(epoch, now, STALE_S):
        since = "nikdy nebežalo" if age is None else f"nebeží už {age // 60} min"
        return "warn", f"{name}: meranie zvuku proti perám {since}", fields
    if not lineup.is_measured_heartbeat(status):
        return "ok", None, fields
    facts = {"heartbeat_epoch": epoch, "heartbeat_status": status, "now": now, "stale_s": STALE_S,
             "stream_output_active": True}
    if lineup.status_is_wedged(status):
        return "bad", f"{name}: meranie zvuku proti perám sa zaseklo", fields
    if not lineup.audio_present(status):
        return "bad", f"{name}: vysielanie nemá zvuk", fields
    if lineup.offset_alarm(facts)[0] == "ALARM":
        return "bad", f"{name}: {lineup.knob_advice(offset)}", fields
    return "ok", None, fields


def document(directory, venues, version, run_id, machine, now):
    health, problems, detail = "ok", [], {}
    for venue in venues:
        h, problem, fields = judge(
            venue, *read_line(os.path.join(directory, f"avsync-watchdog-heartbeat-{venue}.txt")), now)
        own = [problem] if problem else []
        detail[venue] = {"health": h, "problems": own, **fields}  # dcontroller alarms per venue
        problems += own
        health = max(health, h, key=_RANK.__getitem__)
    return {"app": "lipsync", "version": version, "run_id": run_id, "health": health, "problems": problems,
            "contract": 2, "machine": machine, "state": "on", "switchable": False, "venues": detail}


def day_rows(directory, venue, now):
    """The lines of measurements-<venue>-<day>.tsv of yesterday and today; a missing file has none."""
    out = b""
    for t in (now - 86400, now):
        day = time.strftime("%Y-%m-%d", time.localtime(t))
        try:
            with open(os.path.join(directory, f"measurements-{venue}-{day}.tsv"), "rb") as fh:
                out += fh.read()
        except FileNotFoundError:
            pass
    return out


def make_handler(build, venues=(), rows=None):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            path = self.path.split("?")[0]
            if path == "/api/status":
                body, kind = json.dumps(build(), ensure_ascii=False).encode(), "application/json"
            elif path.startswith("/rows/") and path[len("/rows/"):] in venues:
                body, kind = rows(path[len("/rows/"):]), "text/tab-separated-values"
            else:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", f"{kind}; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_args):
            """dcontroller asks every few seconds; a request is no event."""

    return Handler


def main(argv=None):
    p = argparse.ArgumentParser(description="GET /api/status of the lip-sync measurement")
    p.add_argument("--venue", action="append", required=True)
    p.add_argument("--machine-name", required=True)
    p.add_argument("--machine-address", action="append", required=True)
    p.add_argument("--version", required=True)
    p.add_argument("--dir", default=os.path.expanduser("~/.camera-box"))
    p.add_argument("--rows-dir", default=os.path.expanduser("~/avsync"))
    p.add_argument("--port", type=int, default=PORT)
    a = p.parse_args(argv)
    run_id = f"{os.getpid()}-{int(time.time())}"
    machine = {"name": a.machine_name, "addresses": a.machine_address}
    httpd = ThreadingHTTPServer(("0.0.0.0", a.port), make_handler(
        lambda: document(a.dir, a.venue, a.version, run_id, machine, time.time()),
        a.venue, lambda venue: day_rows(a.rows_dir, venue, time.time())))
    print(f"lipsync status on :{a.port}, venues {' '.join(a.venue)}", flush=True)
    httpd.serve_forever()


if __name__ == "__main__":
    main()
