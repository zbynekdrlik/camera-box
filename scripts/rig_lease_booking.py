#!/usr/bin/env python3
"""issue 1580 (owner 7.12.2026) -- camera-box's consent for a rig hold: ceilings, bookings, asks.

Owner, 7.12.2026: camera-box is the rig's manager; no project holds the rig without camera-box's
consent and a known duration and reason. That evening restreamer held it 65 min, and nobody could
tell why or until when.

  - CEILINGS_S is camera-box's STANDING consent per repo: a hold up to it needs nothing more.
    restreamer 4500 s (75 min: its e2e-obs-youtube-test runs 49-52 min plus the deploy restart,
    60-65 min typical, ~75 max, restreamer's own answer on the ticket), songplayer 1800 s (its
    e2e-resolume / deploy-resolume jobs held 17-18 min on 7.12.2026), any other repo 900 s.
  - WINDOWS is the time of day a repo may hold the rig at all (owner 15.12.2026: restreamer only
    00:00-07:00 local, so the rig is free whenever somebody is at it). A hold that starts outside it,
    or would end after it, needs a BOOKING like a hold past the ceiling does.
  - A longer hold needs a BOOKING, which only camera-box grants: the `grant` CLI below, run on dev1
    (never an HTTP route: the write routes' bearer token is shared with the peers). A booking names a
    repo, optionally one run, a max hold and an expiry; the first run that uses it owns it.
  - A refused acquire or extend is recorded as an ASK (repo, run, wanted hold, reason), so camera-box
    sees it on GET /rig-lease.json and can grant it.

The file `<lease dir>-bookings.json` (beside the lease dir, never inside it) holds
`{"bookings": [...], "asks": [...]}`, written through scripts/rig_lease_sidecar.py.

CLI (camera-box only, on dev1; `--lease-dir` defaults to $RIG_LEASE_DIR or /var/lib/rig-lease/lock):
  rig_lease_booking.py grant  --repo OWNER/NAME --max-hold-s N --reason TEXT [--run-id ID] [--valid-for-s S]
  rig_lease_booking.py revoke <booking id>
  rig_lease_booking.py list
"""
from __future__ import annotations

import argparse
import json
import os
import re
import secrets
import sys
from datetime import datetime, timedelta, timezone
from typing import NamedTuple
from zoneinfo import ZoneInfo

import rig_lease_sidecar as rsc
import rig_lease_state as rls

CEILINGS_S = {"zbynekdrlik/restreamer": 4500, "zbynekdrlik/songplayer": 1800}
DEFAULT_CEILING_S = 900
WINDOWS = {"zbynekdrlik/restreamer": (0, 7)}   # whole local hours: [from, to) the rig may be held
WINDOW_TZ = "Europe/Bratislava"
MIN_HOLD_S = 60
MAX_HOLD_S = 14400            # no hold, booked or not, past 4 h
DEFAULT_VALID_S = 86400
MAX_VALID_S = 7 * 86400
ASK_KEEP_S = 3600
ASK_MAX = 20
REASON_MAX = 200
LEGACY_REASON = "(legacy acquire: no reason declared)"

_REPO = re.compile(r"[A-Za-z0-9._-]{1,64}/[A-Za-z0-9._-]{1,100}", re.ASCII)
_RUN_ID = re.compile(r"[A-Za-z0-9._-]{1,64}", re.ASCII)


class Admission(NamedTuple):
    ok: bool
    booking: dict | None   # the booking that admits it, None when the ceiling does (or nothing)
    ceiling_s: int


def bookings_path(lease_dir: str) -> str:
    return rsc.beside(lease_dir, "-bookings.json")


def ceiling_s(repo: str) -> int:
    return CEILINGS_S.get(repo, DEFAULT_CEILING_S)


def window_text(repo: str) -> str | None:
    """"00:00-07:00 Europe/Bratislava", or None for a repo that may hold the rig at any hour."""
    window = WINDOWS.get(repo)
    return None if window is None else f"{window[0]:02d}:00-{window[1]:02d}:00 {WINDOW_TZ}"


def in_window(repo: str, start: datetime, hold_s: int, now: datetime) -> bool:
    """Does the whole hold [start, start + hold_s] lie inside the repo's window, and is it open now?
    The end is measured against the window's end on the day it started, so no hold spans two nights."""
    window = WINDOWS.get(repo)
    if window is None:
        return True
    try:
        zone = ZoneInfo(WINDOW_TZ)
    except (OSError, KeyError, ValueError) as exc:   # ZoneInfoNotFoundError is a KeyError
        print(f"[rig-lease] time zone {WINDOW_TZ} unreadable, {repo} needs a booking: {exc}", file=sys.stderr)
        return False
    local = start.astimezone(zone)
    opens, closes = (local.replace(hour=h, minute=0, second=0, microsecond=0) for h in window)
    return opens <= local and max(start + timedelta(seconds=hold_s), now) <= closes


def valid_hold(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and MIN_HOLD_S <= value <= MAX_HOLD_S


def valid_reason(value) -> bool:
    """A one-line, printable reason a person can read on the GET view."""
    return isinstance(value, str) and value.strip() != "" and len(value) <= REASON_MAX and value.isprintable()


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


def _load(lease_dir: str) -> dict:
    data = rsc.read_json(bookings_path(lease_dir), "bookings file") or {}
    return {key: [e for e in data.get(key, []) if isinstance(e, dict)] if isinstance(data.get(key), list) else []
            for key in ("bookings", "asks")}


def _live(booking: dict, now: datetime) -> bool:
    granted = rls.parse_ts(booking.get("granted_at"))
    until = rls.parse_ts(booking.get("expires_at"))
    return (granted is not None and until is not None and now < until
            and (until - granted).total_seconds() <= MAX_VALID_S)


def _usable(b: dict, repo: str, run_id: str, hold_s: int, now: datetime, in_hours: bool) -> bool:
    return (b.get("repo") == repo and _live(b, now) and valid_hold(b.get("max_hold_s"))
            and b["max_hold_s"] >= hold_s and b.get("run_id") in (None, "", run_id)
            and b.get("used_by") in (None, "", run_id) and (in_hours or b.get("outside_window") is True))


def _pick(bookings: list, repo: str, run_id: str, hold_s: int, now: datetime, in_hours: bool):
    """The booking that serves (repo, run_id, hold): one already this run's first, then the smallest.
    Outside the repo's window only a booking granted for that (`outside_window`) serves."""
    usable = [b for b in bookings if _usable(b, repo, run_id, hold_s, now, in_hours)]
    usable.sort(key=lambda b: (b.get("used_by") != run_id and b.get("run_id") != run_id, b["max_hold_s"]))
    return usable[0] if usable else None


def admit(lease_dir: str, repo: str, run_id: str, hold_s: int, now: datetime | None = None,
          start: datetime | None = None, span_s: int | None = None) -> Admission:
    """May (repo, run_id) hold the rig for hold_s seconds from `start` (default now; an extend passes its
    acquire)? Inside the ceiling and the repo's window always; else only with a usable booking.
    `span_s` = the longest the hold can really last when that is more than hold_s (a legacy acquire).
    Read-only: binding the booking is bind(), after the hold is really taken."""
    ceiling = ceiling_s(repo)
    now = now or _utcnow()
    in_hours = in_window(repo, start or now, max(hold_s, span_s or 0), now)
    if hold_s <= ceiling and in_hours:
        return Admission(True, None, ceiling)
    booking = _pick(_load(lease_dir)["bookings"], repo, run_id, hold_s, now, in_hours)
    return Admission(booking is not None, booking, ceiling)


def _recent(ask: dict, now: datetime) -> bool:
    at = rls.parse_ts(ask.get("at"))
    return at is not None and (now - at).total_seconds() <= ASK_KEEP_S


def _prune(data: dict, now: datetime) -> dict:
    """Drop expired bookings and asks older than ASK_KEEP_S (at most ASK_MAX asks kept, newest)."""
    asks = [a for a in data["asks"] if _recent(a, now)]
    return {"bookings": [b for b in data["bookings"] if _live(b, now)], "asks": asks[-ASK_MAX:]}


def _save(lease_dir: str, data: dict) -> None:
    if data["bookings"] or data["asks"]:
        rsc.write_json(bookings_path(lease_dir), data)
    else:
        rsc.remove(bookings_path(lease_dir))


def bind(lease_dir: str, repo: str, run_id: str, hold_s: int, now: datetime | None = None,
         start: datetime | None = None, span_s: int | None = None) -> bool:
    """Mark the booking that admitted this hold as used by run_id. False when none serves it any more."""
    now = now or _utcnow()
    path = bookings_path(lease_dir)
    with rsc.locked(path):
        data = _prune(_load(lease_dir), now)
        in_hours = in_window(repo, start or now, max(hold_s, span_s or 0), now)
        booking = _pick(data["bookings"], repo, run_id, hold_s, now, in_hours)
        if booking is None:
            return False
        if booking.get("used_by") != run_id:
            booking["used_by"] = run_id
            booking["used_at"] = rls.format_ts(now)
        _save(lease_dir, data)
        return True


def record_ask(lease_dir: str, *, repo: str, run_id: str, job: str, kind: str, max_hold_s: int,
               reason: str, now: datetime | None = None) -> None:
    """Remember a refused acquire / extend (the newest one per repo + run + kind)."""
    now = now or _utcnow()
    path = bookings_path(lease_dir)
    with rsc.locked(path):
        data = _prune(_load(lease_dir), now)
        data["asks"] = [a for a in data["asks"]
                        if (a.get("repo"), a.get("run_id"), a.get("kind")) != (repo, run_id, kind)]
        data["asks"].append({"repo": repo, "run_id": run_id, "job": job, "kind": kind, "max_hold_s": max_hold_s,
                             "ceiling_s": ceiling_s(repo), "window": window_text(repo), "reason": reason,
                             "at": rls.format_ts(now)})
        _save(lease_dir, _prune(data, now))


def grant(lease_dir: str, *, repo: str, max_hold_s: int, reason: str, valid_for_s: int = DEFAULT_VALID_S,
          run_id: str | None = None, outside_window: bool = False, now: datetime | None = None) -> dict:
    """camera-box grants a booking; the asks it answers (same repo, and the run when named) go away.
    It waives the ceiling; the repo's window only with `outside_window`.
    ValueError on anything it cannot honour."""
    if not isinstance(repo, str) or not _REPO.fullmatch(repo):
        raise ValueError("repo must be owner/name")
    if run_id is not None and (not isinstance(run_id, str) or not _RUN_ID.fullmatch(run_id)):
        raise ValueError("run_id must be a GitHub run id")
    if not valid_hold(max_hold_s):
        raise ValueError(f"max_hold_s must be an integer {MIN_HOLD_S}..{MAX_HOLD_S}")
    if not valid_reason(reason):
        raise ValueError(f"reason must be one printable line of at most {REASON_MAX} characters")
    if isinstance(valid_for_s, bool) or not isinstance(valid_for_s, int) or not 60 <= valid_for_s <= MAX_VALID_S:
        raise ValueError(f"valid_for_s must be an integer 60..{MAX_VALID_S}")
    now = now or _utcnow()
    booking = {"id": secrets.token_hex(4), "repo": repo, "run_id": run_id, "max_hold_s": max_hold_s,
               "reason": reason, "outside_window": outside_window, "granted_at": rls.format_ts(now),
               "expires_at": rls.format_ts(now + timedelta(seconds=valid_for_s)), "used_by": None}
    path = bookings_path(lease_dir)
    with rsc.locked(path):
        data = _prune(_load(lease_dir), now)
        data["bookings"].append(booking)
        data["asks"] = [a for a in data["asks"]
                        if not (a.get("repo") == repo and (run_id is None or a.get("run_id") == run_id)
                                and isinstance(a.get("max_hold_s"), int) and a["max_hold_s"] <= max_hold_s)]
        _save(lease_dir, data)
    return booking


def revoke(lease_dir: str, booking_id: str, now: datetime | None = None) -> bool:
    path = bookings_path(lease_dir)
    with rsc.locked(path):
        data = _prune(_load(lease_dir), now or _utcnow())
        keep = [b for b in data["bookings"] if b.get("id") != booking_id]
        found = len(keep) != len(data["bookings"])
        data["bookings"] = keep
        _save(lease_dir, data)
    return found


def view(lease_dir: str, now: datetime | None = None) -> dict:
    """{bookings: the live ones, asks: the recent ones} for GET /rig-lease.json. Never raises on a
    broken file (read as empty, one stderr line)."""
    return _prune(_load(lease_dir), now or _utcnow())


def _default_lease_dir() -> str:
    return os.environ.get("RIG_LEASE_DIR", "") or "/var/lib/rig-lease/lock"


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="issue 1580: camera-box's rig-lease bookings")
    sub = parser.add_subparsers(dest="cmd", required=True)
    for name in ("grant", "revoke", "list"):
        p = sub.add_parser(name)
        p.add_argument("--lease-dir", default=_default_lease_dir())
    g = sub.choices["grant"]
    g.add_argument("--repo", required=True)
    g.add_argument("--max-hold-s", type=int, required=True)
    g.add_argument("--reason", required=True)
    g.add_argument("--run-id")
    g.add_argument("--outside-window", action="store_true", help="also outside the repo's hours (WINDOWS)")
    g.add_argument("--valid-for-s", type=int, default=DEFAULT_VALID_S)
    sub.choices["revoke"].add_argument("booking_id")
    args = parser.parse_args(argv)
    if args.cmd == "grant":
        try:
            booking = grant(args.lease_dir, repo=args.repo, max_hold_s=args.max_hold_s, reason=args.reason,
                            valid_for_s=args.valid_for_s, run_id=args.run_id, outside_window=args.outside_window)
        except ValueError as exc:
            print(f"rig_lease_booking.py: refused: {exc}", file=sys.stderr)
            return 2
        if window_text(args.repo) and not args.outside_window:
            print(f"rig_lease_booking.py: {args.repo} still holds the rig only {window_text(args.repo)}; "
                  "a daytime booking needs --outside-window", file=sys.stderr)
        print(json.dumps(booking))
        return 0
    if args.cmd == "revoke":
        if not revoke(args.lease_dir, args.booking_id):
            print(f"rig_lease_booking.py: no live booking {args.booking_id}", file=sys.stderr)
            return 1
        return 0
    print(json.dumps(view(args.lease_dir)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
