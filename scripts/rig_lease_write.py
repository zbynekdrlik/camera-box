#!/usr/bin/env python3
"""issue 1432 -- the authenticated WRITE side of the dev1 rig lease, for a holder on another host.

WHY: restreamer's OBS-streaming CI runs on the stream box (`[self-hosted, windows, stream-lan]`) and
could only READ the lease (GET :8890/rig-lease.json, issue 1277). It never TOOK it, so its 45-min CI
stream on 14.10.2026 23:33 was invisible to camera-box as a holder: the release E2E saw only an
anonymous `outputActive=true` and died after its 30-min busy budget. This module is the logic behind
three POST routes on scripts/rig-lease-server.py:

  POST /rig-lease/acquire    {repo, run_id, run_url, job, max_hold_s, reason[, resources]}
                             (legacy, issue 1580 below: expected_secs 60..5400 instead of the two)
       200 {acquired: true, lease_id, holder, expected_release_at, reclaimed, resources,
            max_hold_s, reason, legacy}
       resources (issue 1450): the rig resources the holder touches, a list or a CSV string of the
       atoms / groups of scripts/rig-lease-resources.txt (a CSV string avoids PowerShell 5.1 turning
       a one-element array into a scalar). Absent / null = the whole rig (no `resources` in
       holder.json, `resources: null` in the reply); an unknown, empty or non-string value = 400.
       409 {acquired: false, holder, heartbeat_age_s, queue_position, queue[, queued]}
                             (someone else holds a live lease, or another acquirer is ahead in line)
       403 {acquired: false, error: "booking_required", ceiling_s, window, max_hold_s}   (issue 1580)
  POST /rig-lease/heartbeat  {lease_id}    every 30 s
       200 {refreshed: true, expected_release_at}  -- the declared release, never moved (issue 1580)
       404 {error: "not_holder"}   409 {error: "over_hold"}   503 {error: "lease_io"}
  POST /rig-lease/release    {lease_id}    idempotent
       200 {released: true|false}

  POST /rig-lease/extend     {lease_id, max_hold_s, reason}    (issue 1580)
       200 {extended: true|false, expected_release_at, max_hold_s}
       403 {extended: false, error: "extend_not_granted", ceiling_s, window, max_hold_s}   (an ask, recorded)
       404 {error: "not_holder"}

  400 on bad input, 401 without a valid `Authorization: Bearer <token>`.

issue 1580 (owner 7.12.2026: camera-box manages the rig; no hold without camera-box's consent, a
known duration and a reason; problem fixes have priority):
  - The acquire DECLARES its hold: `max_hold_s` (60..14400) + `reason` (one printable line). Up to the
    repo's ceiling (scripts/rig_lease_booking.py: restreamer 4500, songplayer 1800, else 900) that is
    camera-box's standing consent; past it the acquire needs a camera-box booking, else 403
    {acquired: false, error: "booking_required", ceiling_s, max_hold_s}, recorded as an ask.
  - LEGACY acquire (no `max_hold_s`; restreamer and songplayer until they send it): `expected_secs`
    60..5400 as before, CLAMPED to the ceiling, reason "(legacy acquire: no reason declared)", and the
    reply carries `legacy: true`. Refusing it would fail every peer rig job from the server's restart
    on (both peers treat anything but 200 / 409 as a hard job failure).
  - The declared release = now + the hold, written as `declared_hold_s` + `reason` + `max_hold_s` in
    holder.json; a heartbeat never moves it (scripts/rig_lease_refresh.py), past it the heartbeat is
    over_hold. A longer hold is an extend: inside the ceiling or with a booking, else 403 + an ask.
  - The line (scripts/rig_lease_queue.py): an acquire that cannot take the rig holds a ticket
    (beaten by its own retries); only the HEAD of the fresh line gets the free rig, and a waiting
    camera-box gate is always the head. A 409 carries `queue_position` + `queue` (+ `queued`, the head).

The lock itself is NEVER reimplemented here: every write runs the existing functions of
scripts/lib/rig-lease.sh (rig_lease_acquire / rig_lease_refresh_if_mine / rig_lease_release) in a
`bash` subprocess, arguments as argv only, with RIG_LEASE_DIR set to the server's lease dir. So the
mkdir lock, the stale reclaim and the issue-857 atomic release stay ONE implementation.

A remote holder is written with extra holder.json keys (rig_lease_write_holder's optional env):
  lease_id         a random 128-bit hex token, returned only to the acquirer, never served on GET
  stale_secs       180: it beats every 30 s, so 3 min of silence makes it reclaimable
  max_hold_s       the declared hold: the hold CEILING the heartbeat enforces (issue 1383)
  declared_hold_s  the same declared hold (issue 1580): the release is never rolled
  reason           why it holds the rig (issue 1580)
Its declared release is now + the declared hold (issue 1580; it was the issue-1432 rolling
look-ahead of min(expected_secs, 900), which slid forward on every beat). A camera-box gate that
meets a holder whose release lies past its wait budget fails fast with the holder and the time.

Auth: the bearer is compared (hmac.compare_digest) with the stripped content of a token file
(`RIG_LEASE_TOKEN_FILE`, default ~/.config/camera-box/rig-lease-token). The file must be a regular
file owned by this user with no group/other permission bits; anything else -- absent, empty, wrong
mode -- refuses EVERY write (401). The token is read per request, so rotating it needs no restart.
"""
from __future__ import annotations

import hmac
import json
import os
import re
import secrets
import stat
import subprocess
import sys
from datetime import datetime, timedelta, timezone

import rig_lease_booking as rlb
import rig_lease_queue as rlq
import rig_lease_refresh as rlh
import rig_lease_resources as rlr
import rig_lease_state as rls

LIB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "lib", "rig-lease.sh")

MAX_BODY = 4096
REMOTE_STALE_SECS = 180
LOOKAHEAD_S = 900
MIN_EXPECTED_S = 60
MAX_EXPECTED_S = 5400
BASH_TIMEOUT_S = 30

WRITE_PATHS = ("/rig-lease/acquire", "/rig-lease/heartbeat", "/rig-lease/release", "/rig-lease/extend")

_REPO = re.compile(r"[A-Za-z0-9._-]{1,64}/[A-Za-z0-9._-]{1,100}", re.ASCII)
_RUN_ID = re.compile(r"[A-Za-z0-9._-]{1,64}", re.ASCII)
_JOB = re.compile(r"[A-Za-z0-9 ._:/()-]{1,100}", re.ASCII)
_RUN_URL = re.compile(r"https://[!-~]{1,300}", re.ASCII)
_LEASE_ID = re.compile(r"[0-9a-f]{32}", re.ASCII)


class Reply(Exception):
    """A finished HTTP answer: status + JSON payload."""

    def __init__(self, status: int, payload: dict, note: str = ""):
        super().__init__(status)
        self.status = status
        self.payload = payload
        self.note = note  # issue 1580: the requester, for the server's one log line per POST


def default_token_file() -> str:
    raw = os.environ.get("RIG_LEASE_TOKEN_FILE", "")
    return raw or os.path.join(os.path.expanduser("~"), ".config", "camera-box", "rig-lease-token")


def read_token(path: str) -> str | None:
    """The configured token, or None when the file is unusable (every write is then refused)."""
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    except OSError:
        return None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid() or st.st_mode & 0o077:
            return None
        data = os.read(fd, 4096)
    finally:
        os.close(fd)
    token = data.decode("utf-8", "replace").strip()
    return token or None


def authorized(header: str | None, token_file: str) -> bool:
    token = read_token(token_file)
    if token is None or not header or not header.startswith("Bearer "):
        return False
    return hmac.compare_digest(header[len("Bearer "):].strip().encode(), token.encode())


def parse_body(raw: bytes) -> dict:
    try:
        body = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise Reply(400, {"error": "bad_json"})
    if not isinstance(body, dict):
        raise Reply(400, {"error": "bad_json"})
    return body


def _field(body: dict, name: str, pattern: re.Pattern) -> str:
    value = body.get(name)
    if not isinstance(value, str) or not pattern.fullmatch(value):
        raise Reply(400, {"error": "bad_field", "field": name})
    return value


def _expected_secs(body: dict) -> int:
    value = body.get("expected_secs")
    if isinstance(value, bool) or not isinstance(value, int) or not MIN_EXPECTED_S <= value <= MAX_EXPECTED_S:
        raise Reply(400, {"error": "bad_field", "field": "expected_secs"})
    return value


def _reason(body: dict) -> str:
    value = body.get("reason")
    if not rlb.valid_reason(value):
        raise Reply(400, {"error": "bad_field", "field": "reason"})
    return value.strip()


def _hold(body: dict) -> int:
    value = body.get("max_hold_s")
    if not rlb.valid_hold(value):
        raise Reply(400, {"error": "bad_field", "field": "max_hold_s"})
    return value


def _declared(body: dict, repo: str):
    """issue 1580: -> (declared hold, heartbeat ceiling, reason, legacy). A body with `max_hold_s` must
    carry a reason, and its hold is both. One without it is a LEGACY acquire: its declared release is
    clamped to the repo's ceiling, but the heartbeat ceiling stays the `expected_secs` it sent, so a run
    that outlives the ceiling reads overdue instead of losing its lease mid-stream (restreamer's own
    ci.yml budgets ~79 min in the lease for its worst case)."""
    if body.get("max_hold_s") is not None:
        hold = _hold(body)
        return hold, hold, _reason(body), False
    expected = _expected_secs(body)
    reason = _reason(body) if body.get("reason") is not None else rlb.LEGACY_REASON
    return min(expected, rlb.ceiling_s(repo)), expected, reason, True


def _resources(body: dict) -> str:
    """issue 1450: the declared `resources` as the CSV RIG_LEASE_RESOURCES carries to the bash lib;
    "" = undeclared (the whole rig). 400 on anything the table cannot resolve."""
    value = body.get("resources")
    if value is None:
        return ""
    if isinstance(value, str):
        names = rlr.split_names(value)
    elif isinstance(value, list) and all(isinstance(v, str) for v in value):
        names = [n for v in value for n in rlr.split_names(v)]
    else:
        raise Reply(400, {"error": "bad_field", "field": "resources"})
    if not names:
        raise Reply(400, {"error": "bad_field", "field": "resources"})
    try:
        rlr.resolve(names, rlr.load_table())
    except rlr.UnknownResources as exc:
        raise Reply(400, {"error": "bad_field", "field": "resources", "unknown": exc.names})
    except rlr.TableError as exc:
        raise Reply(503, {"error": "lease_io", "detail": "resource table: %s" % exc})
    return ",".join(names)


def _bash(lease_dir: str, script: str, args: list, extra_env: dict | None = None):
    env = dict(os.environ, RIG_LEASE_DIR=lease_dir)
    env.update(extra_env or {})
    try:
        return subprocess.run(
            ["bash", "-c", 'set -uo pipefail; . "$0"; ' + script, LIB, *args],
            capture_output=True, text=True, env=env, timeout=BASH_TIMEOUT_S,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise Reply(503, {"error": "lease_io", "detail": type(exc).__name__})


def _read_holder(lease_dir: str):
    try:
        with open(os.path.join(lease_dir, "holder.json"), encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _public_holder(holder: dict | None):
    if holder is None:
        return None
    return {field: holder.get(field) for field in rls._HOLDER_FIELDS}


def _line(lease_dir: str, repo: str, run_id: str, run_url: str, job: str, hold: int, reason: str,
          now: datetime) -> list:
    """Beat this acquirer's ticket and return the fresh line. A side-file error is logged and the
    line read as it stands: ordering fails open, the lock never does."""
    try:
        rlq.beat(lease_dir, repo, run_id, run_url, job, now=now, priority=False, reason=reason, max_hold_s=hold)
    except OSError as exc:
        print(f"[rig-lease] queue ticket for {repo}#{run_id} not written: {exc}", file=sys.stderr)
    return rlq.queue(lease_dir, now)


def _clear_ticket(lease_dir: str, repo: str, run_id: str) -> None:
    try:
        rlq.clear(lease_dir, run_id, repo)
    except OSError as exc:
        print(f"[rig-lease] queue ticket for {repo}#{run_id} not cleared: {exc}", file=sys.stderr)


def _bind(lease_dir: str, repo: str, run_id: str, hold: int, now: datetime, **span) -> None:
    """Mark the booking that admitted this hold as used; the hold is already taken, so a failure here
    is logged and never turns the answer into an error."""
    try:
        if not rlb.bind(lease_dir, repo, run_id, hold, now, **span):
            print(f"[rig-lease] WARNING: no booking left to bind to {repo}#{run_id} ({hold} s) -- "
                  "revoked or used meanwhile; the hold stands", file=sys.stderr)
    except OSError as exc:
        print(f"[rig-lease] WARNING: booking for {repo}#{run_id} not bound: {exc}", file=sys.stderr)


def _ask(lease_dir: str, **ask) -> None:
    try:
        rlb.record_ask(lease_dir, **ask)
    except OSError as exc:
        print(f"[rig-lease] ask of {ask.get('repo')}#{ask.get('run_id')} not recorded: {exc}", file=sys.stderr)


def _refused(lease_dir: str, stale_secs: int, line: list, repo: str, run_id: str, **extra) -> Reply:
    state = rls.lease_state(lease_dir, datetime.now(timezone.utc), stale_secs)
    payload = {"acquired": False, "holder": state.get("holder"), "heartbeat_age_s": state.get("heartbeat_age_s"),
               "queue_position": rlq.position(line, repo, run_id), "queue": line}
    payload.update(extra)
    return Reply(409, payload)


def acquire(lease_dir: str, body: dict, stale_secs: int, now: datetime | None = None) -> Reply:
    """POST /rig-lease/acquire -> its Reply (a bad field is a 400 Reply, never an exception)."""
    try:
        return _acquire(lease_dir, body, stale_secs, now)
    except Reply as reply:
        return reply


def _acquire(lease_dir: str, body: dict, stale_secs: int, now: datetime | None) -> Reply:
    repo = _field(body, "repo", _REPO)
    run_id = _field(body, "run_id", _RUN_ID)
    run_url = _field(body, "run_url", _RUN_URL)
    job = _field(body, "job", _JOB)
    hold, ceiling_hold, reason, legacy = _declared(body, repo)
    resources = _resources(body)
    now = now or datetime.now(timezone.utc)
    note = f"by {repo}#{run_id} hold={hold}s{' legacy' if legacy else ''}"
    # a legacy holder's heartbeat keeps the lease up to ceiling_hold: the window is judged on that
    admission = rlb.admit(lease_dir, repo, run_id, hold, now, span_s=ceiling_hold)
    if not admission.ok:
        _ask(lease_dir, repo=repo, run_id=run_id, job=job, kind="acquire", max_hold_s=hold, reason=reason, now=now)
        _clear_ticket(lease_dir, repo, run_id)  # a peer stops on a 403: its place must not block the line
        return Reply(403, {"acquired": False, "error": "booking_required", "ceiling_s": admission.ceiling_s,
                           "window": rlb.window_text(repo), "max_hold_s": hold}, note)
    line = _line(lease_dir, repo, run_id, run_url, job, hold, reason, now)
    head = line[0] if line else None
    if head is not None and (head["repo"], head["run_id"]) != (repo, run_id):
        # issue 1580: the head of the line gets the free rig, never whoever polls first; this
        # acquirer keeps its place and retries
        reply = _refused(lease_dir, stale_secs, line, repo, run_id,
                         queued={k: head[k] for k in ("repo", "run_id", "run_url", "job", "since", "beat")})
        reply.note = note
        return reply
    release_at = rls.format_ts(now + timedelta(seconds=hold))
    lease_id = secrets.token_hex(16)
    r = _bash(
        lease_dir, 'rig_lease_acquire "$@"',
        [repo, run_id, run_url, job, release_at, str(stale_secs)],
        {
            "RIG_LEASE_HOLDER_LEASE_ID": lease_id,
            "RIG_LEASE_HOLDER_STALE_SECS": str(REMOTE_STALE_SECS),
            "RIG_LEASE_HOLDER_MAX_HOLD_SECS": str(ceiling_hold),
            "RIG_LEASE_HOLDER_DECLARED_HOLD_SECS": str(hold),
            "RIG_LEASE_HOLDER_REASON": reason,
            # always set: the server's own env must never declare for a remote holder
            "RIG_LEASE_RESOURCES": resources,
        },
    )
    holder = _read_holder(lease_dir)
    if r.returncode == 0 and holder is not None and holder.get("lease_id") == lease_id:
        _clear_ticket(lease_dir, repo, run_id)
        if admission.booking is not None:
            _bind(lease_dir, repo, run_id, hold, now, span_s=ceiling_hold)
        return Reply(200, {
            "acquired": True,
            "lease_id": lease_id,
            "holder": _public_holder(holder),
            "expected_release_at": holder.get("expected_release_at"),
            "reclaimed": "RIG_LEASE_RECLAIMED" in r.stdout,
            "resources": holder.get("resources"),
            "max_hold_s": hold,
            "reason": reason,
            "legacy": legacy,
        }, note)
    if r.returncode == 1 and "RIG_LEASE_HELD_BY=" in r.stdout:
        reply = _refused(lease_dir, stale_secs, line, repo, run_id)
        reply.note = note
        return reply
    raise Reply(503, {"error": "lease_io", "detail": "acquire rc=%d" % r.returncode})


def _owned_holder(lease_dir: str, body: dict):
    lease_id = _field(body, "lease_id", _LEASE_ID)
    holder = _read_holder(lease_dir)
    if holder is None or not hmac.compare_digest(str(holder.get("lease_id", "")), lease_id):
        return None
    return holder


def heartbeat(lease_dir: str, body: dict) -> Reply:
    holder = _owned_holder(lease_dir, body)
    if holder is None:
        return Reply(404, {"error": "not_holder"})
    max_hold = holder.get("max_hold_s")
    if isinstance(max_hold, bool) or not isinstance(max_hold, int) or max_hold <= 0:
        max_hold = MAX_EXPECTED_S
    r = _bash(
        lease_dir, 'rig_lease_refresh_if_mine "$@"',
        [str(holder.get("repo", "")), str(holder.get("run_id", "")), str(LOOKAHEAD_S)],
        {"RIG_LEASE_MAX_HOLD_SECS": str(max_hold)},
    )
    if r.returncode == 0:
        match = re.search(r"expected_release_at=(\S+)", r.stdout)
        return Reply(200, {"refreshed": True, "expected_release_at": match.group(1) if match else None})
    if r.returncode == 1:
        return Reply(404, {"error": "not_holder"})
    if r.returncode == 3:
        return Reply(409, {"error": "over_hold"})
    raise Reply(503, {"error": "lease_io", "detail": "heartbeat rc=%d" % r.returncode})


def extend(lease_dir: str, body: dict, now: datetime | None = None) -> Reply:
    """issue 1580: the holder asks for a longer hold (`max_hold_s` = the new TOTAL from its acquire,
    so a retry never extends twice). Inside the ceiling, or with a camera-box booking, the release moves
    once; else 403 extend_not_granted and the ask is recorded for camera-box. Always a Reply."""
    try:
        return _extend(lease_dir, body, now)
    except Reply as reply:
        return reply


def _extend(lease_dir: str, body: dict, now: datetime | None) -> Reply:
    holder = _owned_holder(lease_dir, body)
    hold = _hold(body)
    reason = _reason(body)
    if holder is None:
        return Reply(404, {"error": "not_holder"})
    repo, run_id = str(holder.get("repo", "")), str(holder.get("run_id", ""))
    note = f"by {repo}#{run_id} hold={hold}s"
    # judged against the DECLARED hold (the release), never the heartbeat ceiling a legacy holder sent
    current = holder.get("declared_hold_s")
    if not (isinstance(current, int) and not isinstance(current, bool) and current > 0):
        current = holder.get("max_hold_s")
    if isinstance(current, int) and not isinstance(current, bool) and hold <= current:
        return Reply(200, {"extended": False, "expected_release_at": holder.get("expected_release_at"),
                           "max_hold_s": current}, note)
    now = now or datetime.now(timezone.utc)
    start = rls.parse_ts(holder.get("acquired_at"))
    admission = rlb.admit(lease_dir, repo, run_id, hold, now, start=start)
    if not admission.ok:
        _ask(lease_dir, repo=repo, run_id=run_id, job=str(holder.get("job", "")), kind="extend",
             max_hold_s=hold, reason=reason, now=now)
        return Reply(403, {"extended": False, "error": "extend_not_granted", "ceiling_s": admission.ceiling_s,
                           "window": rlb.window_text(repo), "max_hold_s": hold}, note)
    rc, status = rlh.set_hold(lease_dir, repo, run_id, hold, lease_id=str(holder.get("lease_id", "")))
    if rc == rlh.RC_NOT_OURS:
        return Reply(404, {"error": "not_holder"}, note)
    if rc != rlh.RC_REFRESHED:
        raise Reply(503, {"error": "lease_io", "detail": "extend %s" % status}, note)
    if admission.booking is not None:
        _bind(lease_dir, repo, run_id, hold, now, start=start)
    after = _read_holder(lease_dir) or {}
    return Reply(200, {"extended": True, "expected_release_at": after.get("expected_release_at"),
                       "max_hold_s": hold}, note)


def release(lease_dir: str, body: dict) -> Reply:
    holder = _owned_holder(lease_dir, body)
    if holder is None:
        return Reply(200, {"released": False})
    r = _bash(lease_dir, 'rig_lease_release "$@"',
              [str(holder.get("run_id", "")), str(holder.get("lease_id", ""))])
    if r.returncode != 0:
        raise Reply(503, {"error": "lease_io", "detail": "release rc=%d" % r.returncode})
    still = _read_holder(lease_dir)
    return Reply(200, {"released": still is None or still.get("lease_id") != holder.get("lease_id")})


def handle(path: str, auth_header: str | None, raw_body: bytes | None, lease_dir: str,
           stale_secs: int, token_file: str) -> Reply:
    """One POST: the route, the auth, the body, the operation. Never raises."""
    try:
        if path not in WRITE_PATHS:
            return Reply(404, {"error": "not_found"})
        if not authorized(auth_header, token_file):
            return Reply(401, {"error": "unauthorized"})
        if raw_body is None:
            return Reply(400, {"error": "bad_length"})
        body = parse_body(raw_body)
        if path == "/rig-lease/acquire":
            return acquire(lease_dir, body, stale_secs)
        if path == "/rig-lease/heartbeat":
            return heartbeat(lease_dir, body)
        if path == "/rig-lease/extend":
            return extend(lease_dir, body)
        return release(lease_dir, body)
    except Reply as reply:
        return reply
    except Exception as exc:  # an unreadable token file, an undecodable bash answer
        return Reply(503, {"error": "lease_io", "detail": type(exc).__name__})
