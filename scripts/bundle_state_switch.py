"""Issue 1561 -- the on/off of this box's OBS behind its one contract address (:8899, dcontroller#260).

The switching is obs-rig's (the pinned obs release, loopback only, systemd/obs-rig.service): it keeps the state
file and starts / stops strih-obs.service. This side reads its word once per collector pass and hands it a
`PUT /api/state` unchanged, so dcontroller finds the picture's health and the switch at one address. The box's
settings (issue 1644: obs-rig's `/api/config` and `/api/schema`) pass through byte for byte.
"""
from __future__ import annotations

import http.client
import json

from bundle_state_serverlog import log

READ_TIMEOUT_S = 2.0
PUT_TIMEOUT_S = 130.0   # obs-rig bounds its systemctl call at 120 s and always answers after it
START_GRACE_S = 60.0    # an OBS switched on needs a moment until its new log exists
MAX_BODY = 4096
MAX_CONFIG_BODY = 65536
CONFIG_READS = ("/api/config", "/api/schema")
CONFIG_TIMEOUT_S = 30.0  # obs-rig reads / writes each input over obs-websocket and reads it back
STATES = ("on", "off")


class Switch:
    """obs-rig at ADDR. `state` = its last word, None while it does not answer; `active` = the OBS unit it reads."""

    def __init__(self, addr):
        self.addr, self.state, self.active, self.changed_at = addr, None, None, 0.0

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

    def poll(self):
        before, unit = self.state, None
        try:
            code, doc = self._ask("GET", "/api/status", READ_TIMEOUT_S)
            state = doc.get("state") if code == 200 and isinstance(doc, dict) else None
            unit = doc.get("obs") if state else None
        except (OSError, ValueError, http.client.HTTPException):
            state = None
        self.state = state if state in STATES else None
        self.active = unit.get("active") if isinstance(unit, dict) else None
        if self.state != before:
            log(f"obs switch: obs-rig at {self.addr} says {self.state or 'nothing (no answer)'}")

    def put(self, body, caller, clock):
        """(code, obs-rig's answer) of one change; CLOCK dates an accepted one after it is
        done: a collector pass during the stop saw an OBS that was still closing."""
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
