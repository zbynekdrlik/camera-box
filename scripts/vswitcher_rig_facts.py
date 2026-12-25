#!/usr/bin/env python3
"""issue 1676: what vswitcher says of a strih that it cuts, in the shapes the rig tools already judge.

    event --cameras "cam2 cam3"    the facts of the EVENT contract (scripts/event_assert.py) as one JSON object
    picture --cameras "cam2 cam3"  rc 0 = every camera comes over JPEG XS and vswitcher keeps up; else the reasons
    stop-recordings                ends every recording and reads it back

The API is vswitcher's docs/API.md. Only a few HTTP reads, nothing runs on the strih. No answer never passes."""

import argparse
import json
import sys
import time
import urllib.request
from datetime import datetime, timedelta, timezone

MISSED_WINDOW = timedelta(minutes=5)  # as long as the window of an OBS box's stream-output.json


class Api:
    def __init__(self, host, port):
        self.base = f"http://{host}:{port}"

    def get(self, path):
        with urllib.request.urlopen(self.base + path, timeout=5) as r:
            return json.load(r)

    def post(self, path, body):
        req = urllib.request.Request(self.base + path, json.dumps(body).encode(),
                                     {"Content-Type": "application/json", "x-client": "camera-box"})
        urllib.request.urlopen(req, timeout=5).close()


def read(api, between):
    """Every page once and the cameras twice, `between` seconds apart; None when vswitcher does not cut or answer."""
    try:
        status = api.get("/api/status")
        if status.get("state") != "on":
            return None
        first = {c["camera"]: c for c in api.get("/api/v1/cameras")}
        time.sleep(between)
        return {"status": status, "first": first, "second": {c["camera"]: c for c in api.get("/api/v1/cameras")},
                "state": api.get("/api/v1/state"), "performance": api.get("/api/v1/performance")}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None


def camera_pictures(doc, cameras):
    """{camera: pictures that came between the two reads, None = vswitcher does not have the camera}."""
    return {c: doc["second"][c]["received"] - doc["first"][c]["received"] if c in doc["first"] and c in doc["second"] else None
            for c in cameras}


def recordings(state):
    out = {"strih:record": bool(state["recording"]["active"])}
    out.update({f"strih:record {c}": bool(r["active"]) for c, r in state.get("cameraRecordings", {}).items()})
    return out


def free_bytes(state):
    """The room on the disk of the recordings, None when vswitcher does not say."""
    gb = ((state.get("recorder") or {}).get("disk") or {}).get("freeGb")
    return None if gb is None else int(gb * 10**9)


def trouble(doc, now):
    """Why vswitcher does not keep up; empty when all is well."""
    out = []
    if doc["status"].get("health") != "ok":
        out.append("vswitcher: " + ("; ".join(str(p) for p in doc["status"].get("problems") or []) or "health is not ok"))
    perf = doc["performance"]
    missed = sum(s["missed"] for s in perf["seconds"])
    at = perf.get("missedAt")
    if missed:
        out.append(f"{missed} pictures of the program missed in the last minute")
    elif at and now - datetime.fromisoformat(at) < MISSED_WINDOW:
        out.append(f"a picture of the program was missed at {at}")
    return out


def event_facts(doc, cameras, now):
    if doc is None:
        return {"jxs": None, "mismatches": ["vswitcher does not answer"], "free_bytes": None, "burns": {"strih:measurement-code": True},
                "recordings": {"strih:record": True}, "output": {"verdict": "UNKNOWN", "reasons": ["vswitcher does not answer"]}}
    reasons = trouble(doc, now)
    return {"jxs": {"vswitcher": camera_pictures(doc, cameras)},
            "mismatches": [f"{c}: {doc['second'][c]['way']}" for c in cameras
                           if c in doc["second"] and doc["second"][c]["way"] != "jpeg-xs"],
            "burns": {"strih:measurement-code": doc["state"].get("measurementCode") is not False},
            "recordings": recordings(doc["state"]),
            "free_bytes": free_bytes(doc["state"]),
            "output": {"verdict": "FAIL" if reasons else "PASS", "reasons": reasons}}


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("action", choices=("event", "picture", "stop-recordings"))
    p.add_argument("--host", required=True)
    p.add_argument("--port", type=int, default=8780)
    p.add_argument("--cameras", default="")
    p.add_argument("--between", type=float, default=3.0, help="seconds between the two reads of the cameras")
    a = p.parse_args(argv)
    api = Api(a.host, a.port)
    if a.action == "stop-recordings":
        for name, active in recordings(api.get("/api/v1/state")).items():
            if active:
                camera = name.partition(" ")[2]
                api.post("/api/v1/recording" + (f"/{camera}" if camera else ""), {"active": False})
                print(f"stopped: {name}")
        left = [n for n, active in recordings(api.get("/api/v1/state")).items() if active]
        if left:
            sys.exit(f"still recording: {', '.join(left)}")
        print("no recording runs")
        return
    cameras = a.cameras.split()
    doc = read(api, a.between)
    now = datetime.now(timezone.utc)
    if a.action == "event":
        print(json.dumps(event_facts(doc, cameras, now)))
        return
    if doc is None:
        sys.exit("vswitcher does not answer")
    bad = trouble(doc, now) + [f"{c}: no picture" for c, n in camera_pictures(doc, cameras).items() if not n or n <= 0]
    if bad:
        sys.exit("; ".join(bad))
    print(f"every camera comes ({' '.join(cameras)}), program {doc['state']['program']}")


if __name__ == "__main__":
    main()
