"""Issue 1561 -- the on/off of this box's OBS behind its one contract address (:8899, dcontroller#260).

The switching is obs-rig's (the pinned obs release, loopback only, systemd/obs-rig.service): it keeps the state
file and starts / stops strih-obs.service. This side reads its word once per collector pass and hands it a
`PUT /api/state` unchanged, so dcontroller finds the picture's health and the switch at one address. The box's
settings (issue 1644: obs-rig's `/api/config` and `/api/schema`) pass through byte for byte.
"""
from __future__ import annotations

import http.client
import json
import os
import subprocess
import threading

from bundle_state_serverlog import log

READ_TIMEOUT_S = 2.0
PUT_TIMEOUT_S = 130.0   # obs-rig bounds its systemctl call at 120 s and always answers after it
START_GRACE_S = 60.0    # an OBS switched on needs a moment until its new log exists
MAX_BODY = 4096
MAX_CONFIG_BODY = 65536
CONFIG_READS = ("/api/config", "/api/schema")
CONFIG_TIMEOUT_S = 30.0  # obs-rig reads / writes each input over obs-websocket and reads it back
STATES = ("on", "off")
STREAM_PROGRAM = "/usr/local/bin/stream-program"   # issue 1759: only a stream computer has it (streamer beside OBS)
STREAM_PROGRAM_TIMEOUT_S = 240.0
WAY_BACK_SAID_S = 600.0   # so long the health says that it failed, or until the next press
RETURNING = "Vysielanie sa vracia zo streamera na OBS"


def wants_on(body):
    try:
        want = json.loads(body)
    except ValueError:
        return False
    return isinstance(want, dict) and want.get("state") == "on"


class Switch:
    """obs-rig at ADDR. `state` = its last word, None while it does not answer; `active` = the OBS unit it reads."""

    def __init__(self, addr):
        self.addr, self.state, self.active, self.changed_at = addr, None, None, 0.0
        self.returning, self.failed, self._lock = False, None, threading.Lock()   # issue 1759; failed = (when, text)

    def _ask(self, method, path, timeout, body=None, headers=None):
        conn = http.client.HTTPConnection(self.addr, timeout=timeout)
        try:
            conn.request(method, path, body=body, headers=headers or {})
            answer = conn.getresponse()
            return answer.status, json.loads(answer.read(65536))
        finally:
            conn.close()

    def config(self, method, path, headers, body=None, caller="-"):
        """(code, raw body, headers) of obs-rig's settings API, unchanged: a reader compares the ETag, a refused
        change names its field in the body."""
        send = {k: headers[k] for k in ("If-Match", "Authorization") if headers.get(k)}
        if body is not None:
            send.update({"Content-Type": "application/json", "User-Agent": caller})
        conn = http.client.HTTPConnection(self.addr, timeout=CONFIG_TIMEOUT_S)
        try:
            conn.request(method, path, body=body, headers=send)
            answer = conn.getresponse()
            code, raw = answer.status, answer.read()
            back = {k: answer.getheader(k) for k in ("Content-Type", "ETag") if answer.getheader(k)}
        except (OSError, http.client.HTTPException) as e:
            log(f"obs settings: {method} {path}: obs-rig at {self.addr} gave no answer: {e!r}")
            return 503, json.dumps({"error": f"obs-rig, the settings of this OBS, gave no answer: {e}"}).encode(), {
                "Content-Type": "application/json"}
        finally:
            conn.close()
        if body is not None:
            log(f"obs settings: change asked by {caller}: {len(body)} bytes, answer={code}")
        return code, raw, back

    def poll(self, now):
        before, unit = self.state, None
        try:
            code, doc = self._ask("GET", "/api/status", READ_TIMEOUT_S)
            state = doc.get("state") if code == 200 and isinstance(doc, dict) else None
            unit = doc.get("obs") if state else None
        except (OSError, ValueError, http.client.HTTPException):
            state = None
        self.state = state if state in STATES else None
        self.active = unit.get("active") if isinstance(unit, dict) else None
        if before == "on" and self.state == "off":  # by streamer's side of the box, not by this page
            self.changed_at = now
        if self.state != before:
            log(f"obs switch: obs-rig at {self.addr} says {self.state or 'nothing (no answer)'}")

    def _from_streamer(self, caller, clock):
        """issue 1759: "on" is the way back from streamer, which holds OBS back while it runs. In a thread of its own:
        it takes until OBS broadcasts, and dcontroller waits 10 s for an answer. It switches obs-rig itself."""
        try:
            r = subprocess.run([STREAM_PROGRAM, "obs"], capture_output=True, text=True, timeout=STREAM_PROGRAM_TIMEOUT_S,
                               check=False)
            rc, said = r.returncode, " | ".join((r.stdout + r.stderr).split("\n")).strip(" |")
        except (OSError, subprocess.TimeoutExpired) as e:
            rc, said = 1, f"stream-program: {e}"
        log(f"obs switch: way back to OBS asked by {caller}: rc={rc} {said}")
        with self._lock:
            if rc in (0, 4):
                self.changed_at, self.state = clock(), "on"
            if rc == 4:
                self.failed = (clock(), "OBS beží bez vysielania, treba ho v OBS spustiť")
            elif rc != 0:
                self.failed = (clock(), f"Návrat zo streamera na OBS sa nepodaril: {said[-300:]}")
            self.returning = False

    def put(self, body, caller, clock):
        """(code, obs-rig's answer) of one change; CLOCK dates an accepted one after it is
        done: a collector pass during the stop saw an OBS that was still closing."""
        on = wants_on(body)
        with self._lock:
            if self.returning:
                return (202, {"state": "on"}) if on else (409, {"error": RETURNING})
            self.failed = None
            if on and os.path.exists(STREAM_PROGRAM):
                self.returning = True
                threading.Thread(target=self._from_streamer, args=(caller, clock), daemon=True).start()
                return 202, {"state": "on"}
        try:
            code, doc = self._ask("PUT", "/api/state", PUT_TIMEOUT_S, body,
                                  {"Content-Type": "application/json", "User-Agent": caller})
        except (OSError, ValueError, http.client.HTTPException) as e:
            log(f"obs switch: change asked by {caller}: obs-rig at {self.addr} gave no answer: {e!r}")
            return 503, {"error": f"obs-rig, the switch of this OBS, gave no answer: {e}"}
        log(f"obs switch: change asked by {caller}: body={body[:100]!r} answer={code}")
        if code == 202 and isinstance(doc, dict) and doc.get("state") in STATES:
            self.changed_at, self.state = clock(), doc["state"]
        return code, doc


def send_raw(h, code, body, headers):
    """obs-rig's answer through the request handler H, unchanged."""
    h.send_response(code)
    for k, v in headers.items():
        h.send_header(k, v)
    h.send_header("Content-Length", str(len(body)))
    h.end_headers()
    h.wfile.write(body)


def serve_put(h, switch, output):
    """One PUT of the :8899 handler H: the on/off (issue 1561) or the settings (issue 1644) of OBS."""
    try:
        length = int(h.headers.get("Content-Length") or 0)
    except ValueError:
        length = -1
    # read first: an unread body resets the answer
    body = h.rfile.read(min(max(length, 0), MAX_CONFIG_BODY + 1))
    caller = "%s (%s) user=%s via :8899" % (
        h.address_string(), h.headers.get("User-Agent", "-")[:80],
        h.headers.get("X-Dcontroller-User", "-")[:40])
    caller = caller.encode("ascii", "replace").decode()
    if h.path == "/api/config" and switch is not None:
        if 0 < length <= MAX_CONFIG_BODY:
            send_raw(h, *switch.config("PUT", h.path, h.headers, body, caller))
        else:
            h._send_json({"error": "the body must be the settings, at most %d bytes"
                                      % MAX_CONFIG_BODY}, 400)
    elif h.path != "/api/state":
        h._send_json({"error": "only /api/state and, with obs-rig, /api/config take a PUT"}, 404)
    elif not 0 < length <= MAX_BODY:
        h._send_json({"error": "the body must be {\"state\": \"on\"|\"off\"}"}, 400)
    elif switch is None:
        h._send_json({"error": "this OBS has no remote switch"}, 400)
    else:
        code, answer = switch.put(body, caller, output.clock)
        h._send_json(output.status_document() if code == 202 else answer, code)
