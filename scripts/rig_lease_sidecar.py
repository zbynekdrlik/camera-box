#!/usr/bin/env python3
"""issue 1580 -- the small JSON files that live BESIDE the rig lease dir: one lock, one atomic write.

The FIFO line (`<lease dir>-queue.json`, scripts/rig_lease_queue.py) and camera-box's bookings
(`<lease dir>-bookings.json`, scripts/rig_lease_booking.py) are written by more than one process:
rig-busy-gate.sh's queue CLI, the dev1 rig-lease-server's write routes and the booking CLI. Each
read-modify-write takes an exclusive `fcntl.flock` on `<file>.lock`, and every write is a temp file in
the same directory + `os.replace`, so a reader without the lock (the GET view) sees the old or the new
complete file, never a torn one. Never inside the lease dir: its mere existence reads held=true.
"""
from __future__ import annotations

import contextlib
import fcntl
import json
import os
import sys
import tempfile

_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)


def beside(lease_dir: str, suffix: str) -> str:
    """`<lease dir><suffix>`: next to the lease dir, never inside it."""
    return lease_dir.rstrip("/") + suffix


@contextlib.contextmanager
def locked(path: str):
    """Hold an exclusive flock on `<path>.lock` (created 0600) for the block."""
    fd = os.open(path + ".lock", os.O_RDWR | os.O_CREAT | os.O_CLOEXEC | _NOFOLLOW, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def read_json(path: str, what: str):
    """The parsed object, or None when the file is absent. An unreadable or non-object file is one
    stderr line and None: a broken side file never takes the lease server or a gate down."""
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as exc:
        print(f"[rig-lease] unreadable {what} {path}: {exc} -- read as empty", file=sys.stderr)
        return None
    if not isinstance(data, dict):
        print(f"[rig-lease] {what} {path} is not a JSON object -- read as empty", file=sys.stderr)
        return None
    return data


def write_json(path: str, data: dict) -> None:
    """Replace `path` atomically (temp file in the same dir + rename)."""
    fd, tmp = tempfile.mkstemp(prefix="." + os.path.basename(path) + ".", dir=os.path.dirname(path) or ".")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def remove(path: str) -> None:
    """Unlink `path`; an absent file is the normal case (nothing to remove)."""
    with contextlib.suppress(FileNotFoundError):
        os.unlink(path)
