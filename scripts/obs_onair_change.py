#!/usr/bin/env python3
"""issue 1591 -- an on-air change of an OBS latency or of the program audio sync offset.

On 12.12.2026 the operator moved the live program video delay the wrong way (893 -> 773 -> 873 -> 833
ms) and nobody was told. The dev1 pager scripts/obs-change-alert-watchdog.py reads every strih / stream
OBS once a minute anyway; this module compares what it read with the previous pass:

  * `latency:<input>` -- the genlock latency of every video INPUT, already in the served
    `:8899/video-connections.json` (`latency_ms`, from the 5 s genlock-fifo audit line);
  * `audio:<input>` -- the sync offset of the box's program audio input (fact
    STRIH_PROGRAM_AUDIO_INPUT). libobs logs nothing when it changes, so it is one read-only OBS-WS
    request per pass (`read-audio` below, the caller bounds it).

`observe()` is the pure diff. A change counts only inside ONE OBS run (a restart or a deploy has a new
`run_id` and re-bases the values) and only when the rig was not held by us at this read or since the
value was last read (an E2E that puts a pin back and releases the lease between two reads). Both are kept
PER VALUE: an input missing from the first read of a new run, or of the first read after our own work,
is a baseline when it comes back. Whether the venue is in a
production is asked by the caller, and only once a change was found.

A found change waits in `pending` until its page was delivered. airuleset lets one page per check
through per 10-min bucket, so `page_due()` holds a second change until the next bucket; the page then
lists every step.

The state (`pins` of the pager's state file) is also where the two avsync watchdogs get the CURRENT
program video delay for their message (`read_pin`), with the time it last changed: clips measured
before that change must never be combined with the new value.

Nothing here writes to an OBS.

CLI: obs_onair_change.py read-audio --host H --input NAME   -> the offset in ms on stdout, exit 1 when
it cannot be read. The OBS-WS password comes from OBS_WS_PASSWORD / OBS_PASSWORD (may be absent).
"""
from __future__ import annotations

import argparse
import copy
import datetime as _dt
import json
import os
import sys

# the pager runs every 60 s; a value not read for this long is not "current" any more
PIN_FRESH_S = 300
# airuleset: one page per check per this many seconds (its key bucket is epoch // 600)
PAGE_BUCKET_S = 600
_WHAT = {"latency": "oneskorenie obrazu", "audio": "oneskorenie zvuku"}


def _int(value):
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _num(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def watched(read: dict, audio_input, audio_ms) -> dict:
    """{key: ms} of one box read. A value that was not read is absent, never 0."""
    out = {}
    for conn in read.get("connections", []):
        if not isinstance(conn, dict) or conn.get("direction") != "in" or conn.get("kind") not in ("jxs", "ndi"):
            continue
        ms, name = _int(conn.get("latency_ms")), conn.get("sink_input")
        if ms is not None and isinstance(name, str) and name:
            out[f"latency:{name}"] = ms
    if audio_input and _int(audio_ms) is not None:
        out[f"audio:{audio_input}"] = audio_ms
    return out


def valid(st) -> bool:
    """True when ST has the shape observe() writes."""
    try:
        return (isinstance(st["own"], bool) and "run_id" in st and _num(st["read_at"])
                and (st["last_page"] is None or _num(st["last_page"]))
                and all(type(v["value"]) is int and _num(v["since"]) and _num(v["read_at"])
                        and "run_id" in v and isinstance(v["own"], bool)
                        for v in st["values"].values())
                and all(isinstance(c["key"], str) and c["key"].split(":", 1)[0] in _WHAT
                        and type(c["old"]) is int and type(c["new"]) is int and _num(c["at"])
                        for c in st["pending"]))
    except (KeyError, TypeError, AttributeError):
        return False


def observe(prev, run_id, values: dict, now: float, own: bool) -> tuple:
    """-> (new state, [{key, old, new, at}] changes made by somebody else). PREV is never modified."""
    st = copy.deepcopy(prev) if prev else {"run_id": run_id, "own": own, "read_at": now, "values": {},
                                           "pending": [], "last_page": None}
    found = []
    if own:  # an unread value may be changed by us right now
        for old in st["values"].values():
            old["own"] = True
    for key, value in values.items():
        old = st["values"].get(key)
        if old is None or old["value"] != value:
            if old is not None and old["run_id"] == run_id and not own and not old["own"]:
                found.append({"key": key, "old": old["value"], "new": value, "at": now})
            st["values"][key] = {"value": value, "since": now, "read_at": now, "run_id": run_id, "own": own}
        else:
            old.update({"read_at": now, "run_id": run_id, "own": own})
    st.update({"run_id": run_id, "own": own, "read_at": now})
    return st, found


def page_due(st: dict, now: float) -> bool:
    return bool(st["pending"]) and (st["last_page"] is None
                                    or int(now) // PAGE_BUCKET_S != int(st["last_page"]) // PAGE_BUCKET_S)


def mark_paged(st: dict, now: float) -> None:
    """The caller calls it after the send succeeded."""
    st["pending"], st["last_page"] = [], now


def check_name(box: str) -> str:
    return f"obs-change-{box.lower()}"


def page_body(box: str, venue: str, pending: list, tz) -> str:
    steps = []
    for c in pending:
        kind, name = c["key"].split(":", 1)
        clock = _dt.datetime.fromtimestamp(c["at"], tz).strftime("%H:%M")
        steps.append(f"o {clock} {_WHAT[kind]} „{name}“ z {c['old']} ms na {c['new']} ms")
    return (f"🚨 [{venue.upper()}] {box}: počas vysielania niekto zmenil nastavenie v OBS -- "
            f"{'; '.join(steps)} (issue 1591)")


def read_pin(path, box, name, now: float) -> tuple:
    """(current ms or None, epoch of the last change or None) of video input NAME on BOX, from the
    pager's state file. The change is the later of this delay's and the program audio offset's: both
    move the A/V, so a clip from before either is no base for a target. An old read gives no value. Never raises: the message then says the value could
    not be read, the A/V alarm itself must not depend on this file."""
    try:
        with open(path, encoding="utf-8") as fh:
            values = json.load(fh)["pins"][box]["values"]
        entry = values[f"latency:{name}"]
        value, read_at = entry["value"], entry["read_at"]
        since = max([entry["since"]] + [v["since"] for k, v in values.items() if k.startswith("audio:")])
        if type(value) is not int or not _num(since) or not _num(read_at):
            return None, None
        # abs: the pager may write its read a moment after the caller took its clock
        return (value if abs(now - read_at) <= PIN_FRESH_S else None), since
    except (OSError, ValueError, KeyError, TypeError):
        return None, None


def read_audio(host: str, name: str) -> int:
    """One read-only OBS-WS request."""
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import obs_phase2

    ws = obs_phase2._conn(host, os.environ.get("OBS_WS_PASSWORD") or os.environ.get("OBS_PASSWORD") or "")
    try:
        return int(obs_phase2._rpc(ws, "GetInputAudioSyncOffset", {"inputName": name},
                                   timeout_s=3)["inputAudioSyncOffset"])
    finally:
        ws.close()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="mode", required=True)
    ra = sub.add_parser("read-audio")
    ra.add_argument("--host", required=True)
    ra.add_argument("--input", required=True)
    a = ap.parse_args(argv)
    print(read_audio(a.host, a.input))
    return 0


if __name__ == "__main__":
    sys.exit(main())
