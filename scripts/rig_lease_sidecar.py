#!/usr/bin/env python3
"""issue 1580 -- the small JSON files that live BESIDE the rig lease dir: one lock, one atomic write.

The FIFO line (`<lease dir>-queue.json`, scripts/rig_lease_queue.py) and camera-box's bookings
(`<lease dir>-bookings.json`, scripts/rig_lease_booking.py) are written by more than one process:
rig-busy-gate.sh's queue CLI, the dev1 rig-lease-server's write routes and the booking CLI. Each
read-modify-write takes an exclusive `fcntl.flock` on `<file>.lock`, and every write is a temp file in
the same directory + `os.replace`, so a reader without the lock (the GET view) sees the old or the new
complete file, never a torn one. Never inside the lease dir: its mere existence reads held=true.

issue 1603 (dcontroller#259 step 2): they sit beside the lockdir in dev1's `/var/lib/rig-lease`, which
two accounts share through a per-uid ACL (airuleset#1485): camera-box's gate and booking CLI write as
newlevel, the lease server as dcontroller. So a file is trusted by `rig_lease_trust` (this account's,
root's, or the other account's in a dir no outsider can write), never by its uid alone; a symlink, a
non-regular file or a world-writable file is never trusted (refused, one stderr line), and in sticky
`/var/tmp` (the old place, where dev1 runs other accounts' CI runners) another account's file stays
refused. Under a default ACL the create mode, not the umask, sets the mask that caps the other
account's entry, so the lock and every written file are created `0o660` (a `0600` file would lock the
other account out); outside a default ACL the writer's umask still narrows that mode.
"""
from __future__ import annotations

import contextlib
import fcntl
import json
import os
import secrets
import sys

import rig_lease_trust as rlt

_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)
# O_NONBLOCK: an open of a planted FIFO returns at once (then fails the regular-file check) instead of
# blocking until a writer appears -- which would hang the server's write lock and the gate's beat.
_OPEN_FLAGS = os.O_CLOEXEC | _NOFOLLOW | os.O_NONBLOCK
# issue 1603: the CREATE mode of the lock and of every written file. In the shared parent its group bits
# become the ACL mask (0600 would give the other lease account nothing); elsewhere the umask narrows it.
# Never a world bit.
SHARED_FILE_MODE = 0o660


def _trusted(fd: int, path: str) -> str:
    """'' when the open file may be trusted (rig_lease_trust: a regular, not world-writable file of this
    account or root, or of another account in a dir no outsider can write), else why not."""
    return rlt.opened_file_problem(fd, path) or ""


def beside(lease_dir: str, suffix: str) -> str:
    """`<lease dir><suffix>`: next to the lease dir, never inside it."""
    return lease_dir.rstrip("/") + suffix


@contextlib.contextmanager
def locked(path: str):
    """Hold an exclusive flock on `<path>.lock` (created 0660, see SHARED_FILE_MODE) for the block."""
    fd = os.open(path + ".lock", os.O_RDWR | os.O_CREAT | _OPEN_FLAGS, SHARED_FILE_MODE)
    try:
        why = _trusted(fd, path + ".lock")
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
        why = _trusted(fd, path)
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
    """Replace `path` atomically (temp file in the same dir + rename). The temp is created O_EXCL with
    SHARED_FILE_MODE (not mkstemp's fixed 0600), so in the shared parent the other lease account can
    read the result and elsewhere the writer's umask applies."""
    tmp = os.path.join(os.path.dirname(path) or ".", f".{os.path.basename(path)}.{secrets.token_hex(8)}")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_CLOEXEC | _NOFOLLOW, SHARED_FILE_MODE)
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
