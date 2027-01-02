#!/usr/bin/env python3
"""issue 1759: what streamer says of a stream computer that it has, in the shapes the rig tools already judge.

    event             the facts of the EVENT contract (scripts/event_assert.py) as one JSON object
    picture           rc 0 = the picture and the sound of the strih come and streamer keeps up; else the reasons
    stop-recordings   ends a broadcast and a recording that a test left, then takes TEST off the air and out of the
                      preview (PRE and POST, as streamer's first start has them), and reads it back. What people have is
                      refused by streamer itself, and is named here. PRO is never asked for.

The API is streamer's docs/API.md. The pictures are one key picture of each of its live views (the messages of
wstack-view, format 1): what goes out, and the preview with the small sources. No answer never passes."""

import argparse
import json
import struct
import subprocess
import sys
import time

from vswitcher_rig_facts import Api

# address -> its size and where each part lies, as streamer's docs/API.md and crates/st-api/src/view.rs say (from 1.1.0)
VIEWS = {"/api/v1/view/program": ((1920, 1080), {"program": (0, 0, 1920, 1080)}),
         "/api/v1/view": ((1280, 900), {"preview": (0, 0, 1280, 720), "PRO": (320, 720, 320, 180)})}
HEAD = 32               # PICTURE_HEAD in wstack-view's message.rs: at 16 when the picture was due, at 24 when it was encoded
FRESH_NS = 2 * 10**9
MISSED_WINDOW_S = 300   # as long as the window of an OBS box's stream-output.json


def key_picture(host, port, way):
    """The H.264 bytes of the live view WAY from its first whole picture to the first one that is of now. The one that
    comes first can be the last that somebody else watched, minutes old, and only the next ones are new."""
    import websocket
    ws = websocket.create_connection(f"ws://{host}:{port}{way}", timeout=5)
    stream = b""
    try:
        until = time.monotonic() + 10
        while time.monotonic() < until:
            m = ws.recv()
            if not isinstance(m, bytes) or len(m) <= HEAD or m[:2] != b"\x01\x01" or not (stream or m[2] & 1):
                continue
            stream += m[HEAD:]
            due_ns, encoded_ns = struct.unpack_from("<qq", m, 16)
            if encoded_ns - due_ns < FRESH_NS:
                return stream
    finally:
        ws.close()
    raise ValueError("no picture of now within 10 s")


def codes(stream, size, parts):
    """{part: [the QR codes in it]} of the last picture of STREAM."""
    import cv2
    import numpy as np
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", "-", "-fps_mode", "passthrough", "-pix_fmt", "bgr24", "-f", "rawvideo", "-"],
                         input=stream, capture_output=True, check=True, timeout=20).stdout
    frame = size[0] * size[1] * 3
    if not raw or len(raw) % frame:
        raise ValueError(f"{len(raw)} bytes are no pictures of {size[0]}x{size[1]}")
    img = np.frombuffer(raw[-frame:], np.uint8).reshape(size[1], size[0], 3)
    out = {}
    for name, (x, y, w, h) in parts.items():
        part = img[y:y + h, x:x + w]
        if w < 1280:
            part = cv2.resize(part, (1280, 720), interpolation=cv2.INTER_CUBIC)
        found, texts, _, _ = cv2.QRCodeDetector().detectAndDecodeMulti(part)
        # A code that is seen and cannot be read is a code on the air all the same.
        out[f"streamer {name}"] = [t or "?" for t in texts] if found else []
    return out


def pictures(host, port):
    """The codes in every part of every live view."""
    return {part: found for way, (size, parts) in VIEWS.items()
            for part, found in codes(key_picture(host, port, way), size, parts).items()}


def read(api, between):
    """Every page once and what comes twice, `between` seconds apart; None when streamer does not have the computer."""
    try:
        status = api.get("/api/status")
        if status.get("app") != "streamer" or status.get("state") != "on":
            return None
        first = api.get("/api/v1/inputs")
        time.sleep(between)
        return {"status": status, "first": first, "second": api.get("/api/v1/inputs"),
                "state": api.get("/api/v1/state"), "outputs": api.get("/api/v1/outputs")}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None


def came(doc):
    """Pictures of the strih between the two reads; None when the part that makes the picture began anew."""
    a, b = doc["first"], doc["second"]
    return b["picture"]["received"] - a["picture"]["received"] if a["sinceMs"] == b["sinceMs"] else None


def trouble(doc, now_ms):
    out = []
    if doc["status"].get("health") != "ok":
        out.append("streamer: " + ("; ".join(str(p) for p in doc["status"].get("problems") or []) or "health is not ok"))
    out += [a.get("text") or a["code"] for a in doc["state"].get("alerts") or []]
    out += [f"the {part} of the strih: {doc['second'][part]['signal']}" for part in ("picture", "sound")
            if doc["second"][part]["signal"] != "ok"]
    at = doc["outputs"]["pictures"].get("leftOutAtMs")
    if at and now_ms - at < MISSED_WINDOW_S * 1000:
        out.append(f"a picture was left out {int((now_ms - at) / 1000)} s ago")
    out += [f"{way}: {doc['outputs'][way]['signal']}" for way in ("ndi", "dante")
            if way in doc["outputs"] and doc["outputs"][way]["signal"] != "ok"]
    return out


def recordings(state):
    return {"stream:record": bool(state["recording"]["on"]), "stream:stream": bool(state["broadcast"]["on"])}


def event_facts(doc, qr, now_ms):
    if doc is None:
        return {"qr": {"streamer": None}, "jxs": None, "latency_ms": None, "free_bytes": None, "program": "",
                "recordings": {"stream:record": True, "stream:stream": True},
                "output": {"verdict": "UNKNOWN", "reasons": ["streamer does not answer"]}}
    reasons = trouble(doc, now_ms)
    return {"qr": qr, "jxs": {"streamer": {"PGM": came(doc)}}, "latency_ms": doc["second"]["picture"].get("latencyMs"),
            "free_bytes": (doc["outputs"].get("recording") or {}).get("freeBytes"), "program": doc["state"]["program"],
            "recordings": recordings(doc["state"]),
            "output": {"verdict": "FAIL" if reasons else "PASS", "reasons": reasons}}


def leave_test(api):
    state = api.get("/api/v1/state")
    try:
        if state["program"] == "test":
            api.post("/api/v1/program", {"source": "pre", "kind": "cut"})
            state = api.get("/api/v1/state")
        if state["preview"] == "test":
            api.post("/api/v1/preview", {"source": "pre" if state["program"] == "post" else "post"})
    except OSError as e:
        print(f"streamer refused: {e}", file=sys.stderr)
    state = api.get("/api/v1/state")
    if "test" in (state["program"], state["preview"]):
        sys.exit(f"TEST is still there: program {state['program']}, preview {state['preview']}")
    print(f"program {state['program']}, preview {state['preview']}")


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("action", choices=("event", "picture", "stop-recordings"))
    p.add_argument("--host", required=True)
    p.add_argument("--port", type=int, default=8785)
    p.add_argument("--between", type=float, default=3.0, help="seconds between the two reads of what comes")
    a = p.parse_args(argv)
    api = Api(a.host, a.port)
    if a.action == "stop-recordings":
        for name, way in (("stream:stream", "broadcast"), ("stream:record", "recording")):
            if recordings(api.get("/api/v1/state"))[name]:
                try:
                    api.post(f"/api/v1/{way}", {"on": False})
                    print(f"stopped: {name}")
                except OSError as e:
                    print(f"{name} was not stopped: {e}", file=sys.stderr)
        left = [n for n, on in recordings(api.get("/api/v1/state")).items() if on]
        if left:
            sys.exit(f"still on: {', '.join(left)}")
        print("no broadcast and no recording runs")
        leave_test(api)
        return
    doc = read(api, a.between)
    now_ms = time.time() * 1000
    if a.action == "event":
        qr = {"streamer": None}
        if doc is not None:
            try:
                qr = pictures(a.host, a.port)
            except Exception as e:  # noqa: BLE001 -- whatever is wrong with the picture, the fact is "not checked" and fails
                print(f"the picture of streamer could not be read: {e}", file=sys.stderr)
        print(json.dumps(event_facts(doc, qr, now_ms)))
        return
    if doc is None:
        sys.exit("streamer does not answer")
    bad = trouble(doc, now_ms) + ([] if (came(doc) or 0) > 0 else ["no picture of the strih comes"])
    if bad:
        sys.exit("; ".join(bad))
    print(f"the picture and the sound of the strih come, program {doc['state']['program']}")


if __name__ == "__main__":
    main()
