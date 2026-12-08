#!/usr/bin/env python3
"""issue 1580 (owner 7.12.2026) -- camera-box manages the rig: a waiting camera-box run is first in line.

On 7.12.2026 restreamer's HTTP acquire took the free rig twice within seconds while camera-box's
release E2E had been waiting 10-30 min; both E2E runs timed out without a test. Whoever polled first
won the rig.

While `rig-busy-gate.sh` waits on a held lease it beats ONE queue ticket beside the lease
(`<lease dir>-queue.json`, never inside the lease dir: the dir's mere existence reads held=true).
`rig_lease_write.acquire` (the HTTP route restreamer and songplayer use) refuses every other repo
with a 409 while that ticket is fresh (FRESH_S, three missed gate polls). The gate clears its ticket
once it holds the lease; a gate that died stops beating and its ticket goes stale on its own.

CLI (called by rig-busy-gate.sh):
  rig_lease_queue.py beat  <lease_dir> <repo> <run_id> <run_url> <job>
  rig_lease_queue.py clear <lease_dir> <run_id>
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
from datetime import datetime, timezone

import rig_lease_state as rls

FRESH_S = 180
_FIELDS = ("repo", "run_id", "run_url", "job", "since", "beat")


def queue_path(lease_dir: str) -> str:
    return lease_dir.rstrip("/") + "-queue.json"


def _read(lease_dir: str):
    path = queue_path(lease_dir)
    if not os.path.exists(path):
        return None
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError) as exc:
        print(f"[rig-lease-queue] unreadable ticket {path}: {exc} -- read as no waiter", file=sys.stderr)
        return None
    return data if isinstance(data, dict) else None


def beat(lease_dir: str, repo: str, run_id: str, run_url: str, job: str, now: datetime | None = None) -> None:
    """Write (or refresh) the waiting run's ticket atomically; the first `since` of the same run stays."""
    now = now or datetime.now(timezone.utc)
    old = _read(lease_dir)
    since = old.get("since") if old and old.get("run_id") == run_id and old.get("repo") == repo else None
    ticket = {"repo": repo, "run_id": run_id, "run_url": run_url, "job": job,
              "since": since or rls.format_ts(now), "beat": rls.format_ts(now)}
    path = queue_path(lease_dir)
    fd, tmp = tempfile.mkstemp(prefix=".rig-lease-queue.", dir=os.path.dirname(path) or ".")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(ticket, f)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def clear(lease_dir: str, run_id: str) -> None:
    """Remove the ticket only when it is this run's own."""
    old = _read(lease_dir)
    if old and old.get("run_id") == run_id and os.path.exists(queue_path(lease_dir)):
        os.unlink(queue_path(lease_dir))


def waiter(lease_dir: str, now: datetime | None = None):
    """The fresh waiting ticket ({repo, run_id, run_url, job, since, beat}) or None."""
    now = now or datetime.now(timezone.utc)
    t = _read(lease_dir)
    if not t:
        return None
    beat_at = rls.parse_ts(t.get("beat"))
    if beat_at is None or (now - beat_at).total_seconds() > FRESH_S:
        return None
    return {k: t.get(k) for k in _FIELDS}


def main(argv) -> int:
    if len(argv) == 7 and argv[1] == "beat":
        beat(argv[2], argv[3], argv[4], argv[5], argv[6])
        return 0
    if len(argv) == 4 and argv[1] == "clear":
        clear(argv[2], argv[3])
        return 0
    print(__doc__.split("CLI (called by rig-busy-gate.sh):", 1)[1].rstrip(), file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
