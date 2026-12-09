#!/usr/bin/env python3
"""issue 1580 -- the small JSON files that live BESIDE the rig lease dir: one lock, one atomic write.

The FIFO line (`<lease dir>-queue.json`, scripts/rig_lease_queue.py) and camera-box's bookings
(`<lease dir>-bookings.json`, scripts/rig_lease_booking.py) are written by more than one process:
rig-busy-gate.sh's queue CLI, the dev1 rig-lease-server's write routes and the booking CLI. Each
read-modify-write takes an exclusive `fcntl.flock` on `<file>.lock`, and every write is a temp file in
the same directory + `os.replace`, so a reader without the lock (the GET view) sees the old or the new
complete file, never a torn one. Never inside the lease dir: its mere existence reads held=true.

They sit in a shared, sticky dir (/var/tmp), and dev1 runs other accounts' CI runners: a file (or a
lock) another account planted, a symlink, or a world-writable file is never trusted (refused, one
stderr line), so nobody but this account can grant a booking or reorder the line.
"""
from __future__ import annotations

import contextlib
import fcntl
import json
import os
import stat
import sys
import tempfile

_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)
# O_NONBLOCK: an open of a planted FIFO returns at once (then fails the regular-file check) instead of
# blocking until a writer appears -- which would hang the server's write lock and the gate's beat.
_OPEN_FLAGS = os.O_CLOEXEC | _NOFOLLOW | os.O_NONBLOCK


def _trusted(fd: int) -> str:
    """'' when the open file is a regular file of this account that nobody else may write, else why not."""
    st = os.fstat(fd)
    if not stat.S_ISREG(st.st_mode):
        return "not a regular file"
    if st.st_uid != os.getuid():
        return f"owned by uid {st.st_uid}, not this account"
    if st.st_mode & 0o002:
        return "world-writable"
    return ""


def beside(lease_dir: str, suffix: str) -> str:
    """`<lease dir><suffix>`: next to the lease dir, never inside it."""
    return lease_dir.rstrip("/") + suffix


@contextlib.contextmanager
def locked(path: str):
    """Hold an exclusive flock on `<path>.lock` (created 0600) for the block."""
    fd = os.open(path + ".lock", os.O_RDWR | os.O_CREAT | _OPEN_FLAGS, 0o600)
    try:
        why = _trusted(fd)
        if why:
            raise PermissionError(f"lock {path}.lock refused: {why}")
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def read_json(path: str, what: str):
    """The parsed object, or None when the file is absent. An unreadable or non-object file is one
    stderr line and None: a broken side file never takes the lease server or a gate down."""
    try:
        fd = os.open(path, os.O_RDONLY | _OPEN_FLAGS)
    except FileNotFoundError:
        return None
    except OSError as exc:  # a symlink (ELOOP) or an unreadable file
        print(f"[rig-lease] unreadable {what} {path}: {exc} -- read as empty", file=sys.stderr)
        return None
    try:
        why = _trusted(fd)
        if why:
            print(f"[rig-lease] untrusted {what} {path}: {why} -- read as empty", file=sys.stderr)
            return None
        with os.fdopen(os.dup(fd), encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError) as exc:
        print(f"[rig-lease] unreadable {what} {path}: {exc} -- read as empty", file=sys.stderr)
        return None
    finally:
        os.close(fd)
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
