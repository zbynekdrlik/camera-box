#!/usr/bin/env python3
"""issue 1603 (dcontroller#259 step 2) -- which files beside the rig lease this account may trust.

The lease lives in dev1's `/var/lib/rig-lease` (airuleset#1485): `root:root 0770` with a per-uid ACL
(`user:newlevel:rwx`, `user:dcontroller:rwx`, the same as default entries, `other::---`). Two
accounts write there: camera-box's scripts as newlevel and the lease server as dcontroller. So a side
file (`lock-queue.json`, `lock-bookings.json` and their `.lock`) or the mirrored marker file in the
serve dir may belong to either account, and "only this uid's files" no longer works.

The rule: a file of ANOTHER account is trusted only where no outsider can have put it --
  * it is a regular file and not world-writable;
  * its directory is not world-writable, its group bits grant no plain group write (with an access
    ACL the group bits are the ACL mask, which the dir's owner set; without one they are a real group,
    any member of which could write), and it is owned by this account or root -- or it is owned by
    another account, carries an ACL, and sits in a parent this account or root owns that is not
    world-writable and has a default ACL (the dir inherited the parent's deliberate sharing, as the
    serve dir does when newlevel creates it in `/var/lib/rig-lease`).
This account's own files and root's are trusted (a world-writable file never is). Refused, among
others: another account's file in sticky `/var/tmp` (the lease's old place), in `/home/<someone>`
(root owns `/home` but shares nothing by ACL) or in a plain group dir such as `/var/local`.

camera-box's copy of dcontroller's `rig/lease/rig_lease_trust.py` (lane fc7aefc, reviewed there): both
lease accounts decide by the same rule until camera-box consumes dcontroller's pinned lease client.
stdlib only; the ACL is read as the xattr (`os.getxattr`), no acl tools.
"""
from __future__ import annotations

import errno
import os
import stat

ROOT_UID = 0
ACCESS_ACL = "system.posix_acl_access"
DEFAULT_ACL = "system.posix_acl_default"
# getxattr says "no such ACL" with these; anything else (EACCES, ...) is a real error.
_NO_ACL = {errno.ENODATA, errno.ENOTSUP, errno.EOPNOTSUPP}


def _trusted_owner(uid: int, me: int) -> bool:
    return uid in (me, ROOT_UID)


def _world_writable(st: os.stat_result) -> bool:
    return bool(st.st_mode & stat.S_IWOTH)


def has_acl(path: str, name: str = ACCESS_ACL) -> bool:
    """True when PATH carries the extended POSIX ACL NAME (access or default). Raises OSError on
    anything but "none" (a read error must never read as a private dir)."""
    try:
        os.getxattr(path, name)
    except OSError as exc:
        if exc.errno in _NO_ACL:
            return False
        raise
    return True


def dir_problem(st: os.stat_result, parent_st: os.stat_result | None, me: int, *, acl: bool,
                parent_default_acl: bool) -> str | None:
    """Why files in a directory may come from an outsider, else None. ST and ACL describe the
    directory, PARENT_ST and PARENT_DEFAULT_ACL its parent. The reason reads after the directory's
    name ("... is writable by every account")."""
    if not stat.S_ISDIR(st.st_mode):
        return "is not a directory"
    mode = stat.S_IMODE(st.st_mode)
    if _world_writable(st):
        return f"is writable by every account (mode {mode:o})"
    if st.st_mode & stat.S_IWGRP and not acl:
        return f"is writable by its group (gid {st.st_gid}, mode {mode:o}, no ACL): any member could write it"
    if _trusted_owner(st.st_uid, me):
        return None
    if (acl and parent_st is not None and parent_default_acl and _trusted_owner(parent_st.st_uid, me)
            and not _world_writable(parent_st)):
        return None
    return (f"is owned by uid {st.st_uid} and was not made in a parent this account or root shares "
            "by a default ACL")


def path_dir_problem(path: str, me: int | None = None) -> str | None:
    """`dir_problem` of the directory PATH (symlinks resolved), read from the filesystem now. A read
    error is a problem (fail closed)."""
    me = os.geteuid() if me is None else me
    real = os.path.realpath(path)
    parent = os.path.dirname(real)
    try:
        st = os.stat(real)
        acl = has_acl(real)
        parent_st = os.stat(parent) if parent != real else None
        parent_default_acl = parent_st is not None and has_acl(parent, DEFAULT_ACL)
    except OSError as exc:
        return f"cannot be read ({exc.strerror or exc})"
    return dir_problem(st, parent_st, me, acl=acl, parent_default_acl=parent_default_acl)


def file_problem(st: os.stat_result, dir_reason: str | None, me: int) -> str | None:
    """Why a file (stat ST) must not be trusted, else None. DIR_REASON is `dir_problem` of the
    directory it sits in (None = no outsider can write there); it matters only for another account's
    file."""
    if not stat.S_ISREG(st.st_mode):
        return "not a regular file"
    if _world_writable(st):
        return "world-writable"
    if _trusted_owner(st.st_uid, me) or dir_reason is None:
        return None
    return f"owned by uid {st.st_uid}, not this account, in a directory that {dir_reason}"


def opened_file_problem(fd: int, path: str, me: int | None = None) -> str | None:
    """`file_problem` of the file open on FD at PATH. Its directory is read only for another
    account's regular file (this account's own and root's never need it)."""
    me = os.geteuid() if me is None else me
    st = os.fstat(fd)
    dir_reason = None
    if stat.S_ISREG(st.st_mode) and not _trusted_owner(st.st_uid, me):
        dir_reason = path_dir_problem(os.path.dirname(os.path.abspath(path)), me)
    return file_problem(st, dir_reason, me)
