#!/usr/bin/env python3
"""issue 1580 (owner 7.12.2026) -- camera-box manages the rig: the FIFO line for the rig lease.

On 7.12.2026 restreamer's HTTP acquire took the free rig twice within seconds while camera-box's
release E2E had been waiting 10-30 min; both E2E runs timed out without a test. Whoever polled first
won the rig.

Every acquirer that waits holds ONE ticket in `<lease dir>-queue.json` (beside the lease, never inside
it: the dir's mere existence reads held=true):
  - `rig-busy-gate.sh` beats its ticket before every wait sleep (a camera-box ticket = `priority`);
  - `rig_lease_write.acquire` (the HTTP route restreamer and songplayer use) beats the acquirer's own
    ticket on every attempt, so a peer's 30 s retries keep it fresh.
A ticket is FRESH for FRESH_S (three missed gate polls, six missed peer retries) after its last beat;
a stale one is dropped at the next write, and a beat more than SKEW_S in the future is not fresh.
The line's order: camera-box tickets first, then each group by its first ask (`since`), ties in
arrival order. The HTTP acquire lets only the HEAD through; the winner's ticket is removed, and an
empty line removes the file. Between two waiting camera-box gates the order is display only: a gate
takes the lockdir directly (rig_lease_acquire), so they race by poll.

The file: `{"tickets": [...], <the head ticket's repo, run_id, run_url, job, since, beat>}`. The
top-level fields keep the 7.12 single-ticket shape for a reader still on that code; a 7.12 file (no
`tickets`) reads as one camera-box ticket. Writes go through scripts/rig_lease_sidecar.py (flock +
atomic replace).

CLI (called by rig-busy-gate.sh):
  rig_lease_queue.py beat  <lease_dir> <repo> <run_id> <run_url> <job> [<reason> <max_hold_s>]
  rig_lease_queue.py clear <lease_dir> <run_id>
  rig_lease_queue.py list  <lease_dir>
"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timezone

import rig_lease_sidecar as rsc
import rig_lease_state as rls

FRESH_S = 180
SKEW_S = 30   # a beat stamped further in the future than this is not fresh (the writers share dev1's clock)
_FIELDS = ("repo", "run_id", "run_url", "job", "since", "beat")


def queue_path(lease_dir: str) -> str:
    return rsc.beside(lease_dir, "-queue.json")


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


def _tickets(data) -> list:
    """The stored tickets in stored order; a 7.12 single-ticket file is one camera-box ticket."""
    if not isinstance(data, dict):
        return []
    stored = data.get("tickets")
    if isinstance(stored, list):
        return [t for t in stored if isinstance(t, dict) and t.get("repo") and t.get("run_id")]
    if data.get("repo") and data.get("run_id"):
        return [dict({k: data.get(k) for k in _FIELDS}, priority=True)]
    return []


def _fresh(ticket: dict, now: datetime) -> bool:
    beat_at = rls.parse_ts(ticket.get("beat"))
    return beat_at is not None and -SKEW_S <= (now - beat_at).total_seconds() <= FRESH_S


def ordered(tickets: list, now: datetime) -> list:
    """The fresh tickets in admission order: camera-box (priority) first, then by first ask; a stable
    sort keeps arrival order between tickets of the same second."""
    def key(t):
        since = rls.parse_ts(t.get("since")) or rls.parse_ts(t.get("beat")) or now
        return (0 if t.get("priority") is True else 1, since)
    return sorted((t for t in tickets if _fresh(t, now)), key=key)


def _is(ticket: dict, repo, run_id) -> bool:
    return ticket.get("run_id") == run_id and (repo is None or ticket.get("repo") == repo)


def _store(lease_dir: str, tickets: list, now: datetime) -> None:
    live = ordered(tickets, now)
    path = queue_path(lease_dir)
    if not live:
        rsc.remove(path)
        return
    data = {k: live[0].get(k) for k in _FIELDS}
    data["tickets"] = live
    rsc.write_json(path, data)


def beat(lease_dir: str, repo: str, run_id: str, run_url: str, job: str, now: datetime | None = None, *,
         priority: bool = True, reason: str = "", max_hold_s: int | None = None) -> None:
    """Write (or refresh) this run's ticket; the first `since` of the same run stays, and so does its
    place among tickets of the same second."""
    now = now or _utcnow()
    path = queue_path(lease_dir)
    with rsc.locked(path):
        tickets = _tickets(rsc.read_json(path, "queue ticket"))
        ticket = {"repo": repo, "run_id": run_id, "run_url": run_url, "job": job,
                  "since": rls.format_ts(now), "beat": rls.format_ts(now), "priority": bool(priority)}
        if reason:
            ticket["reason"] = reason
        if isinstance(max_hold_s, int) and not isinstance(max_hold_s, bool) and max_hold_s > 0:
            ticket["max_hold_s"] = max_hold_s
        for i, old in enumerate(tickets):
            if _is(old, repo, run_id):
                ticket["since"] = old.get("since") or ticket["since"]
                tickets[i] = ticket
                break
        else:
            tickets.append(ticket)
        _store(lease_dir, tickets, now)


def clear(lease_dir: str, run_id: str, repo: str | None = None, now: datetime | None = None) -> None:
    """Remove this run's ticket (of `repo` when given); another run's ticket is never touched."""
    path = queue_path(lease_dir)
    with rsc.locked(path):
        tickets = _tickets(rsc.read_json(path, "queue ticket"))
        keep = [t for t in tickets if not _is(t, repo, run_id)]
        if len(keep) != len(tickets):
            _store(lease_dir, keep, now or _utcnow())


def _entry(position: int, t: dict) -> dict:
    e = {"position": position}
    e.update({k: t.get(k) for k in _FIELDS})
    e.update({"priority": t.get("priority") is True, "reason": t.get("reason"), "max_hold_s": t.get("max_hold_s")})
    return e


def queue(lease_dir: str, now: datetime | None = None) -> list:
    """The fresh line, head first: [{position, repo, run_id, run_url, job, since, beat, priority,
    reason, max_hold_s}]. Read without the lock (the file is only ever replaced whole)."""
    now = now or _utcnow()
    line = ordered(_tickets(rsc.read_json(queue_path(lease_dir), "queue ticket")), now)
    return [_entry(i + 1, t) for i, t in enumerate(line)]


def waiter(lease_dir: str, now: datetime | None = None):
    """The head of the fresh line ({repo, run_id, run_url, job, since, beat}) or None."""
    line = queue(lease_dir, now)
    return {k: line[0][k] for k in _FIELDS} if line else None


def position(line: list, repo: str, run_id: str):
    """1-based place of (repo, run_id) in a `queue()` answer, or None."""
    return next((e["position"] for e in line if e["repo"] == repo and e["run_id"] == run_id), None)


def main(argv) -> int:
    if len(argv) in (7, 9) and argv[1] == "beat":
        reason, hold = (argv[7], argv[8]) if len(argv) == 9 else ("", "")
        beat(argv[2], argv[3], argv[4], argv[5], argv[6], reason=reason,
             max_hold_s=int(hold) if hold.isascii() and hold.isdigit() else None)
        return 0
    if len(argv) == 4 and argv[1] == "clear":
        clear(argv[2], argv[3])
        return 0
    if len(argv) == 3 and argv[1] == "list":
        print(json.dumps(queue(argv[2])))
        return 0
    print(__doc__.split("CLI (called by rig-busy-gate.sh):", 1)[1].rstrip(), file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
