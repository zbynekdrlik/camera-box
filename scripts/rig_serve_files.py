#!/usr/bin/env python3
"""issue 1404 -- the read-only file serving shared by the dev1 rig-lease server (:8890) and the
program-audio sampler's own endpoint on strih-snv (:8891), stdlib only.

The dev1 rig-lease server (`scripts/rig-lease-server.py`) serves one file from its SERVE dir:

  rig-qpsk-markers.csv  <- scripts/rig_marker_mirror.py (the --user service rig-marker-mirror,
                           one ssh `tail -F` stream from cam2): cam2's `/run/rig-qpsk-markers.csv`,
                           complete rows only. Restreamer's gate fetches it from
                           `http://dev1:8890/rig-qpsk-markers.csv` and never needs the fleet ssh
                           credentials.

The program-audio verdict (`program-audio.json`, the YouTube channel guard's input) is written and
served by the sampler itself on strih-snv (`scripts/program_audio_sampler.py` +
`scripts/program_audio_http.py`), from the sampler's own serve dir; it uses this module's
`program_audio_response`, `write_bytes_atomic`, `ensure_serve_dir` and `ReadOnlyHandler`. The dev1
route `http://dev1:8890/program-audio.json` was retired on 8.10.2026 (issue 1404).

The dev1 serve dir:
  * is `$RIG_LEASE_SERVE_DIR` (the server and the mirror alike), else `/var/lib/rig-lease/serve`
    (issue 1603, dcontroller#259 step 2), beside the lockdir in the parent two accounts share
    through a per-uid ACL (airuleset#1485): the lease server moves to the dcontroller account, the
    marker mirror stays camera-box's (newlevel); both units name it, as dcontroller's server unit
    does. It is on disk now, no longer tmpfs: the mirror's rewrites (a multi-MB file every 10 s)
    land on dev1's SSD. `/run/rig-lease` is the tmpfs twin with the same ACL that dcontroller asked
    airuleset for (airuleset#1485); moving the serve dir there is a later change on both sides
    together. It used to be the account's runtime dir (`/run/user/<uid>`, 0700), which the other
    account cannot read;
  * is NEVER the lease dir or inside it: the lease dir's mere existence means `held=true`
    (`scripts/rig_lease_state.py`), so a writer's `mkdir -p` there would fake a held lease;
  * is served only file by file, opened without following a symlink: a file is served when
    `rig_lease_trust` trusts it (this account's or root's, or the other lease account's in a dir no
    outsider can write; never a world-writable one). No account outside the lease can plant a file
    restreamer's gate would trust (the marker CSV); a symlink planted by the other account never
    serves this account's own files (its token).

This module is stdlib-only on purpose: the lease server is a coordination endpoint and must not
gain a numpy dependency (the sampler's analysis lives in `program_audio.py`).

`ReadOnlyHandler` is the one response framing of the two read-only servers: the dev1 rig-lease
server and the program-audio sampler's own endpoint (`program_audio_http.py`, host-agnostic;
issue 1404 design 6037613222).
"""
from __future__ import annotations

import json
import os
import stat
import tempfile
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler

import rig_lease_trust as rlt

SERVE_DIR_ENV = "RIG_LEASE_SERVE_DIR"
DEFAULT_LEASE_DIR = "/var/lib/rig-lease/lock"  # scripts/lib/rig-lease.sh: ${RIG_LEASE_DIR:-/var/lib/rig-lease/lock}
DEFAULT_SERVE_DIR = "/var/lib/rig-lease/serve"  # beside the lockdir, never inside it
# issue 1603: in a parent with a default ACL (dev1's /var/lib/rig-lease) the serve dir is
# shared with the other lease account, and the create mode's group bits become the ACL mask (0700 would
# lock it out). Anywhere else nobody else needs it: 0700, as before (0770 there would be a plain group
# that serve_dir_problem refuses). Never a world bit.
SERVE_DIR_MODE_SHARED = 0o770
SERVE_DIR_MODE_PRIVATE = 0o700
MARKERS_NAME = "rig-qpsk-markers.csv"
PROGRAM_AUDIO_NAME = "program-audio.json"
# O_NOFOLLOW: a symlink at a served name is an ELOOP error, never its target; O_NONBLOCK: a planted FIFO
# never blocks a server thread.
_READ_FLAGS = os.O_RDONLY | os.O_CLOEXEC | getattr(os, "O_NOFOLLOW", 0) | os.O_NONBLOCK


def runtime_serve_dir(env_var: str, name: str) -> str:
    """$<env_var>, else <name> in the user's runtime tmpfs dir ($XDG_RUNTIME_DIR, else
    /run/user/<uid>). The program-audio sampler's own serve dir on strih-snv."""
    if os.environ.get(env_var):
        return os.environ[env_var]
    runtime = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.geteuid()}"
    return os.path.join(runtime, name)


def default_serve_dir() -> str:
    """The dev1 lease server's (and the marker mirror's) serve dir: $RIG_LEASE_SERVE_DIR, else
    /var/lib/rig-lease/serve."""
    return os.environ.get(SERVE_DIR_ENV) or DEFAULT_SERVE_DIR


def default_lease_dir() -> str:
    """An EMPTY $RIG_LEASE_DIR means the default, exactly like the bash lease library."""
    return os.environ.get("RIG_LEASE_DIR") or DEFAULT_LEASE_DIR


def serve_dir_inside_lease(serve_dir: str, lease_dir: str) -> str | None:
    """A reason when `serve_dir` is the lease dir or lies inside it, else None."""
    serve = os.path.realpath(serve_dir)
    lease = os.path.realpath(lease_dir)
    if serve == lease or serve.startswith(lease + os.sep):
        return (f"serve dir {serve_dir} is (inside) the lease dir {lease_dir} -- "
                "its existence means held=true")
    return None


def owned_by_me(st: os.stat_result) -> bool:
    return st.st_uid == os.geteuid()


def serve_dir_problem(serve_dir: str, lease_dir: str) -> str | None:
    """Why a WRITER must not use `serve_dir` (inside the lease dir; an existing path that is not a
    directory, or one an account outside the lease could write: `rig_lease_trust.dir_problem`), else
    None. issue 1603: group bits (the ACL mask of the shared parent) and an owner that is the other
    lease account are fine; a plain group-writable or a world-writable dir never is."""
    inside = serve_dir_inside_lease(serve_dir, lease_dir)
    if inside:
        return inside
    if not os.path.lexists(serve_dir):
        return None
    problem = rlt.path_dir_problem(serve_dir)
    return f"serve dir {serve_dir} {problem}" if problem else None


def ensure_serve_dir(serve_dir: str, lease_dir: str) -> None:
    """Create `serve_dir` if missing (SERVE_DIR_MODE_SHARED under a parent with a default ACL, else
    SERVE_DIR_MODE_PRIVATE); raise ValueError with the reason when it is unusable."""
    problem = serve_dir_problem(serve_dir, lease_dir)
    if problem:
        raise ValueError(problem)
    if not os.path.isdir(serve_dir):
        parent = os.path.dirname(os.path.abspath(serve_dir))
        os.makedirs(parent, exist_ok=True)
        shared = rlt.has_acl(parent, rlt.DEFAULT_ACL)
        os.makedirs(serve_dir, mode=SERVE_DIR_MODE_SHARED if shared else SERVE_DIR_MODE_PRIVATE, exist_ok=True)
    problem = serve_dir_problem(serve_dir, lease_dir)
    if problem:
        raise ValueError(problem)


def format_ts_utc(dt: datetime) -> str:
    """`2026-10-06T19:30:02.123Z` -- UTC, millisecond resolution."""
    dt = dt.astimezone(timezone.utc)
    return dt.strftime("%Y-%m-%dT%H:%M:%S.") + f"{dt.microsecond // 1000:03d}Z"


def parse_ts_utc(value) -> datetime | None:
    """Parse `format_ts_utc`'s form (or a whole-second `...Z`); None for anything else."""
    if not isinstance(value, str) or not value.endswith("Z"):
        return None
    for fmt in ("%Y-%m-%dT%H:%M:%S.%fZ", "%Y-%m-%dT%H:%M:%SZ"):
        try:
            return datetime.strptime(value, fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            continue  # try the next accepted form; no form matching returns None below
    return None


def write_bytes_atomic(path: str, data: bytes, mode: int = 0o644) -> None:
    """Write `data` to `path` via a temp file in the SAME directory + fsync + rename, so a reader
    (the lease server) sees the old complete file or the new complete file, never a partial one.
    The temp file is removed on any failure; the error propagates (fail loud)."""
    directory = os.path.dirname(os.path.abspath(path))
    fd, tmp = tempfile.mkstemp(prefix=f".{os.path.basename(path)}.", dir=directory)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        if os.path.lexists(tmp):
            os.unlink(tmp)
        raise


def read_mirror(path: str, now_epoch: float) -> tuple[bytes, int] | None:
    """The mirrored file's bytes + its age in whole seconds (now - mtime = since the mirror last
    received new rows), or None while it is absent or not trusted (`rig_lease_trust`: world-writable,
    or another account's in a dir an outsider could write). Bytes, owner and mtime come from the SAME
    open file (fstat), so a concurrent rename cannot mix two files. It is opened O_NOFOLLOW (a symlink
    is an ELOOP OSError, never its target) and O_NONBLOCK (a planted FIFO never blocks). Any other
    OSError (a symlink, a directory or another non-regular file in its place, a permission error)
    propagates to the caller."""
    try:
        fd = os.open(path, _READ_FLAGS)
    except FileNotFoundError:
        return None  # absent: the server answers 404 (the documented contract)
    try:
        # every check on the raw fd: os.fdopen of a directory raises without closing the fd it got,
        # and the unattended server would leak one per GET
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise OSError(f"{path} is not a regular file")
        if rlt.opened_file_problem(fd, path):
            return None
        with os.fdopen(os.dup(fd), "rb") as fh:
            data = fh.read()
    finally:
        os.close(fd)
    return data, max(0, int(now_epoch - st.st_mtime))


def _unknown(reason: str) -> dict:
    return {
        "schema": 1, "ts_utc": None, "age_s": None, "verdict": "UNKNOWN", "rms_dbfs": None,
        "outside_band_pct": None, "window_s": None, "last_foreign_ts_utc": None,
        "last_foreign_age_s": None, "reason": reason,
    }


def _age(now: datetime, value) -> float | None:
    ts = parse_ts_utc(value)
    return None if ts is None else round((now - ts).total_seconds(), 1)


def program_audio_response(path: str, now: datetime) -> dict | None:
    """The program-audio payload as served by the sampler's own endpoint: `age_s` and
    `last_foreign_age_s` recomputed at request time from the payload's own `ts_utc` /
    `last_foreign_ts_utc` (one clock, the serving host's, so a consumer on another host never
    compares two clocks, and a sampler that stopped writing reads stale,
    never fresh). None while the file is absent. Anything else that is not a payload this user
    wrote (an OS error, not JSON, another owner) is served FAIL-CLOSED as UNKNOWN with `age_s`
    null; an unparseable `ts_utc` keeps the verdict with `age_s` null (a consumer reads stale). A
    MEASUREMENT without a marker chain (a sampler older than the issue-1404 marker requirement) is
    served as UNKNOWN with its ages kept."""
    try:
        with open(path, "rb") as fh:
            st = os.fstat(fh.fileno())
            raw = fh.read()
    except FileNotFoundError:
        return None  # absent: the server answers 404 (the documented contract)
    except OSError as exc:
        return _unknown(f"program-audio.json unreadable: {exc}")
    if not owned_by_me(st):
        return _unknown(f"program-audio.json has another owner (uid {st.st_uid}) -- not trusted")
    try:
        payload = json.loads(raw)
        if not isinstance(payload, dict):
            raise ValueError("not a JSON object")
    except ValueError as exc:
        return _unknown(f"program-audio.json unreadable: {exc}")
    payload["age_s"] = _age(now, payload.get("ts_utc"))
    payload["last_foreign_age_s"] = _age(now, payload.get("last_foreign_ts_utc"))
    if payload.get("verdict") == "MEASUREMENT" and not _is_count(payload.get("marker_chain")):
        # issue 1404 (ROZHODNUTÉ 6026826572): MEASUREMENT needs the QPSK marker chain. Without one
        # the payload comes from a sampler older than that requirement (it keeps running after a
        # pull until restarted). Refused HERE, in the one endpoint every consumer reads (the
        # camera-box guard and restreamer's own reader); the ages stay, so a stale reading still
        # reads stale.
        payload["verdict"] = "UNKNOWN"
        payload["reason"] = ("MEASUREMENT without a marker chain (a sampler older than the marker "
                             "requirement -- build the QPSK shim and restart program-audio-sampler)")
    return payload


def _is_count(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool) and v >= 0


class ReadOnlyHandler(BaseHTTPRequestHandler):
    """The response framing both read-only servers share (the dev1 rig-lease server and the
    program-audio sampler's own endpoint): GET and HEAD route through ONE `_handle()` the subclass
    defines (so the two can never drift on which paths exist; HEAD suppresses only the body), a
    query string is stripped before matching, and any other method is the base class's 501 -- never
    a write. A subclass sets `server_version` and `log_message`."""

    # Suppress the interpreter version from the Server: response header (BaseHTTPRequestHandler's
    # version_string() concatenates server_version + " " + sys_version) -- no reason to advertise
    # the exact Python patch version to an unauthenticated caller.
    sys_version = ""
    # A client that connects and sends nothing (or stalls mid-request) is dropped after this many
    # seconds instead of holding a server thread forever: both servers listen on 0.0.0.0, the
    # sampler's on a production box with no firewall (issue 1404 review round 3).
    timeout = 10

    def _handle(self):  # pragma: no cover -- every subclass defines its routes
        raise NotImplementedError

    def _request_path(self) -> str:
        # Strip a query string before matching -- `GET /rig-lease.json?t=1` (a common client-side
        # cache-buster) must still hit the real route, not fall through to 404 (which would make
        # restreamer's consumer contract fail-open and silently drop the lease check).
        return self.path.split("?", 1)[0]

    def _send(self, status: int, content_type: str, body: bytes, *, no_store: bool = False,
              extra_headers: tuple = ()) -> None:
        # The WHOLE response (status line + headers + body) is wrapped in ONE try/except -- a
        # client that disconnects between send_response() and end_headers() would otherwise raise
        # an unguarded BrokenPipeError/ConnectionResetError (only the body write used to be
        # guarded), which socketserver logs as a traceback even though it is not a real fault.
        try:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            if no_store:
                self.send_header("Cache-Control", "no-store")
            for name, value in extra_headers:
                self.send_header(name, value)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):  # airuleset:script-ok a client hang-up mid-response is not a server fault
            return

    def do_GET(self):
        self._handle()

    def do_HEAD(self):
        # A cheap liveness probe an external checker can use without paying for a JSON body --
        # routes through the SAME path matching as do_GET (_handle() suppresses the body write via
        # self.command == "HEAD" inside _send()), so the two can never drift on which paths are
        # recognized.
        self._handle()
