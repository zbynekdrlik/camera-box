"""Issue 1540 slice 1 -- the per-connection video counters of one OBS box for dcontroller.

`GET :8899/video-connections.json` (bundle-state-server.py) serves `VideoFollower.snapshot()`, and
`GET :8899/video-nodes.json` serves `nodes_payload()` (slice 3: the box's venue node list, from the
module scripts/video_nodes.py generates).
The counters exist only in the OBS log, in three shapes:

  * `genlock-fifo audit '<input>': received= underruns= relocks= dropped_due= latency_ms= ...`
    every 5 s, CUMULATIVE since the source started;
  * `[distroav] jxs-source '<input>': frames= lost_slices= concealed= undecodable= camera=N ...`
    and `[distroav] jxs-output '<output>': frames= dropped_busy= ...` -- PER 5-s WINDOW;
  * `dante-input status: rx_packets= rx_loss= rx_holes= underruns= ...` -- CUMULATIVE.

The log grows ~45 KB/min, so the gather's bounded tail never covers a whole session. The follower
therefore keeps the newest log's path + byte offset + running totals, reads only the new bytes on
each call, and starts over on a new log file (a new OBS run). At its start it reads only the log's
last VIDEO_START_TAIL_BYTES plus the inputs' start lines from the first VIDEO_HEAD_BYTES (issue 1589:
never a whole-log read on a broadcast box); a log that appears later is read from its start. A
cumulative `received` that goes backwards is a source restart: that connection's `counters_since`
moves to that line. Per-window JPEG XS counters are summed since the connection's first window SEEN,
which `counters_since` names. Each JPEG XS connection also carries its newest window's quality
(issue 1589: `bpp`, `fps`, `bpp_cap`, `bpp_auto`, `encode_ms_*`, `quality_detail`, `quality_health`).
An NDI input's `source` + `label` = the machine and the full NDI name of its receiver's newest start
line (issue 1671).

Raw counters keep their log names; the derived names of the draft contract (frames_duplicated =
underruns, frames_received = received / frames) are added only where they are exact. Pure except
for the file reads in `update`; never raises on a bad line (it is skipped).
"""
from __future__ import annotations

import copy
import datetime as _dt
import glob
import json
import os
import re
import socket
import threading

import bundle_state_video_nodes  # the GENERATED venue -> nodes list (scripts/video_nodes.py)

SCHEMA = 1

_TS = re.compile(r"^(\d\d):(\d\d):(\d\d)(?:\.(\d+))?: ")
_FIELD = re.compile(r"(?:^|\s)([a-z_0-9]+)=(-?\d+(?:\.\d+)?)(?=\s|$)")
_AUDIT = re.compile(r"genlock-fifo audit '([^']+)':")
AUDIT_LINES_TAIL = 800   # the log lines the dev1 frozen-input watchdog looks back over


def genlock_audit_lines(log_text):
    """issue 1567: the newest raw audit line of every input among the log's last AUDIT_LINES_TAIL lines,
    in log order -- what the dev1 frozen-input watchdog reads instead of an ssh login. None (the facet is
    omitted, like every other one) when there is none."""
    newest = {}
    for line in log_text.splitlines()[-AUDIT_LINES_TAIL:]:
        m = _AUDIT.search(line)
        if m:
            newest.pop(m.group(1), None)
            newest[m.group(1)] = line
    return list(newest.values()) or None
_JXS_SRC = re.compile(r"jxs-source '([^']+)':")
_JXS_OUT = re.compile(r"jxs-output '([^']+)':")
_CAM_INPUT = re.compile(r"^JXS (cam\d+) src$")
# Issue 1589 (owner 11.12.2026: "chcem v dcontroloeri vidiet aka kvalita tecie v jpegxs streame"): the
# receiver cap an input reports, from its start line (`listening on UDP P (camera C, ...; max bpp M, 0 =
# no limit; ...`) or a change (`max bpp A -> B (0 = no limit)`), and the program output's encode time
# + auto flag, whose values the numeric field pattern does not read.
_JXS_CAP = re.compile(r"jxs-source '([^']+)': (?:listening on UDP \d+ \([^;]*; max bpp (\d+),|max bpp \d+ -> (\d+) )")
# Issue 1671: which sender an NDI input is set to, from DistroAV's line at every start of its receiver.
_NDI_SENDER = re.compile(r"Started Receiver Thread for OBS source: '(.+)' and NDI Source Name: ((\S+) \(.+\))'?\s*$")
_ENCODE_MS = re.compile(r"(?:^|\s)encode_ms_avg/max=(\d+(?:\.\d+)?)/(\d+(?:\.\d+)?)(?=\s|$)")
_AUTO = re.compile(r"(?:^|\s)auto=(on|off)(?=\s|$)")
QUALITY_MAX_AGE_S = 20  # a newest window older than this = a dead link (event_assert's JXS_WINDOW_MAX_AGE_S)
QUALITY_MIN_FPS = 27.0  # 90 % of the 30 fps link (the OBS JPEG XS indicator's JXS_MIN_FPS_X100)
# Never a whole-log read on a broadcast box (owner 1.11.2026; strih-snv's log was 256 MB on 11.12.): the
# follower starts at the log's tail like the issue-1575 output collector, and reads only the head's
# start lines (the inputs' cap) from at most VIDEO_HEAD_BYTES.
VIDEO_START_TAIL_BYTES = 1024 * 1024
VIDEO_HEAD_BYTES = 2 * 1024 * 1024


def venue_cameras(node, venues=None):
    """Issue 1569 (owner 6.12.2026): the camboxes of NODE's venue, or None when NODE is in no venue.
    A strih keeps the other venue's JPEG XS inputs for the next joint event; they are not reported."""
    venues = bundle_state_video_nodes.VENUES if venues is None else venues
    for nodes in venues.values():
        if any(n.get("name") == node for n in nodes):
            return {n["name"] for n in nodes if n.get("kind") == "cambox"}
    return None


PROGRAM_CAMERA_ID = 100  # the strih program's JPEG XS id (port 7100), not a camera


def source_of(node, camera, venues=None):
    """The node a JPEG XS input comes from: camN, or for the program id the strih of NODE's venue
    (dcontroller draws the line from this name; "cam100" was a phantom node, 6.12.2026)."""
    if camera == PROGRAM_CAMERA_ID:
        venues = bundle_state_video_nodes.VENUES if venues is None else venues
        for nodes in venues.values():
            if any(n.get("name") == node for n in nodes):
                for n in nodes:
                    if n.get("role") == "strih":
                        return n["name"]
    return f"cam{camera}"


def reported(node, name, venues=None):
    """False only for a `JXS camN src` input whose camN is not a cambox of NODE's venue."""
    m = _CAM_INPUT.match(name)
    cams = venue_cameras(node, venues)
    return not (m and cams is not None and m.group(1) not in cams)
_LOG_NAME = re.compile(r"(\d{4})-(\d\d)-(\d\d) (\d\d)-(\d\d)-(\d\d)")

# The per-window JPEG XS counters that are summed since the connection's first window. foreign_sender (issue
# 1561, obs v0.4.77+): datagrams from another address than the input's jxs_sender, dropped by the receiver.
JXS_SRC_SUMMED = ("frames", "lost_slices", "concealed", "undecodable", "fec_repaired", "dropped_unread", "foreign_sender")
JXS_OUT_SUMMED = ("frames", "dropped_busy", "offered", "taken", "not_taken", "send_errors", "encode_errors")
# issue 1553 (owner 16.12.2026): the resend counters of both ends, for dcontroller. Summed like the ones above, but a key
# exists only once a window line carried its number: an older build names none and a sender with the resend off prints
# `-`, and neither may read as 0 lost / 0 recovered.
# frames_skipped = pictures of which no packet came; dropped_unread above = pictures that came and OBS did not take in time.
JXS_SRC_RESEND = ("asked_datagrams", "asked_slices", "recovered", "too_late", "requests_sent", "frames_skipped")
JXS_OUT_RESEND = ("resend_requests", "resent", "resend_missed", "resend_capped")
# The cumulative genlock audit + dante counters reported as the newest value.
AUDIT_KEPT = ("received", "underruns", "relocks", "dropped_due", "late_holds", "overruns", "latency_ms")
DANTE_KEPT = ("rx_packets", "rx_loss", "rx_gaps", "rx_holes", "underruns", "overruns", "rebootstraps", "re_anchors")


def node_name():
    """This box's node name: BUNDLE_STATE_NODE_NAME when set (tests, a box whose hostname is not its
    fleet name), else the short hostname (= the strih fact file's STRIH_HOSTNAME)."""
    return os.environ.get("BUNDLE_STATE_NODE_NAME") or socket.gethostname().split(".")[0]


def nodes_payload(node, venues=None, now=None):
    """Issue 1540 slice 3, `GET /video-nodes.json`: the node list of the venue NODE belongs to, or
    None when NODE is in no venue (the server answers 404, never an empty list that reads as "no
    nodes"). VENUES defaults to the generated bundle_state_video_nodes.VENUES; the result is a copy."""
    venues = bundle_state_video_nodes.VENUES if venues is None else venues
    now = now or _dt.datetime.now().astimezone()
    for venue in sorted(venues):
        if any(n.get("name") == node for n in venues[venue]):
            return {"schema": SCHEMA, "venue": venue, "node": node,
                    "read_at": now.isoformat(timespec="seconds"), "nodes": copy.deepcopy(venues[venue])}
    return None


def _fields(text):
    out = {}
    for k, v in _FIELD.findall(text):
        out[k] = float(v) if "." in v else int(v)
    return out


def run_start_of(log_path):
    """The OBS run's start from the log file name (`YYYY-MM-DD HH-MM-SS.txt`, local time), ISO with
    the box's UTC offset; None when the name has another shape."""
    m = _LOG_NAME.search(os.path.basename(log_path or ""))
    if not m:
        return None
    y, mo, d, h, mi, s = (int(x) for x in m.groups())
    return _dt.datetime(y, mo, d, h, mi, s).astimezone().isoformat(timespec="seconds")


class _Clock:
    """In-log `HH:MM:SS.mmm` -> ISO local time, the date from the log name, rolled over at midnight."""

    def __init__(self, log_path):
        m = _LOG_NAME.search(os.path.basename(log_path or ""))
        self.base = _dt.date(*(int(x) for x in m.groups()[:3])) if m else None
        self.days = 0
        self.last = None

    def when(self, line):
        """The line's local datetime (aware), None for a line without a time or a log without a date."""
        m = _TS.match(line)
        if not m or self.base is None:
            return None
        h, mi, s = int(m.group(1)), int(m.group(2)), int(m.group(3))
        frac = int((m.group(4) or "0")[:6].ljust(6, "0"))
        sod = h * 3600 + mi * 60 + s
        if self.last is not None and sod + 43200 < self.last:
            self.days += 1
        self.last = sod
        return _dt.datetime.combine(self.base + _dt.timedelta(days=self.days),
                                    _dt.time(h, mi, s, frac)).astimezone()

    def start_at_tail(self, lines, written):
        """Issue 1600: LINES are a log's tail (it was not read from its start), last WRITTEN (epoch): set the
        day of the first one, or every line after a midnight the tail does not show is dated a day back."""
        sods = [int(m.group(1)) * 3600 + int(m.group(2)) * 60 + int(m.group(3))
                for m in map(_TS.match, lines) if m]
        if not sods or self.base is None:
            return
        end = _dt.datetime.fromtimestamp(written)
        # the last line's own day: within half a day of the file's write time
        last = end.date() + _dt.timedelta(
            days=round((end.hour * 3600 + end.minute * 60 + end.second - sods[-1]) / 86400))
        crossed = sum(b + 43200 < a for a, b in zip(sods, sods[1:]))
        self.days = max(0, (last - self.base).days - crossed)

    def iso(self, line):
        t = self.when(line)
        return t.isoformat(timespec="milliseconds") if t is not None else None


class LogCursor:
    """The newest `*.txt` OBS log of a directory, read incrementally: `read(log_dir)` returns
    `(new_run, lines)` -- the complete lines appended since the last call (the whole file on the first
    call or after a new / truncated file, which is `new_run`). An unfinished last line waits for its
    newline. Shared by the issue-1540 video follower and the issue-1575 output collector, so neither
    ever reads a whole log twice. Not thread-safe: each owner holds its own lock.

    `start_tail_bytes` (the output collector): the FIRST read of the log this cursor met at start starts
    that many bytes before its end (the cut line is dropped), so a 100+ MB session log is never read
    whole on a broadcast box; a log that appears later (an OBS restart) is read from its start."""

    def __init__(self, start_tail_bytes=None):
        self.path = None
        self.offset = 0
        self.partial = b""
        self.start_tail_bytes = start_tail_bytes
        self.cut_start = False  # issue 1589: this run's first read started at the tail, not at byte 0
        self.started = False
        self.drop_first = False

    def read(self, log_dir):
        try:
            cands = glob.glob(os.path.join(log_dir, "*.txt"))
            if not cands:
                return False, []
            newest = max(cands, key=os.path.getmtime)
            new_run = newest != self.path
            size = os.path.getsize(newest)
            cut = False
            if new_run or size < self.offset:  # a new log, or one truncated in place: start over
                self.path, self.offset, self.partial, new_run = newest, 0, b"", True
                # Every new run, not only the first read: a log that is already past the tail when first
                # seen (the newest file flipped back to an old session) is never read whole.
                if self.start_tail_bytes is not None and size > self.start_tail_bytes:
                    self.offset, cut = size - self.start_tail_bytes, True
                self.cut_start = cut
            self.started = True
            with open(newest, "rb") as fh:
                fh.seek(self.offset)
                data = fh.read(size - self.offset)
        except OSError:
            return False, []
        self.offset += len(data)
        parts = (self.partial + data).split(b"\n")
        self.partial = parts.pop()
        self.drop_first = self.drop_first or cut
        if self.drop_first and parts:
            parts.pop(0)  # the line the tail start cut in half
            self.drop_first = False
        return new_run, [raw.decode("utf-8", errors="replace").rstrip("\r") for raw in parts]


JXS_SEED_MANIFEST = "/opt/camera-box/jxs-seed.json"


def seed_labels(path):
    """{input name: label} of the JPEG XS seed manifest's entries that carry a `label` (issue 1561). An
    absent, unreadable or malformed file is {} (the connection then carries no `label`)."""
    try:
        with open(path, encoding="utf-8") as f:
            inputs = json.load(f).get("inputs", [])
    except (OSError, ValueError, AttributeError):
        return {}
    out = {}
    for e in inputs if isinstance(inputs, list) else []:
        if isinstance(e, dict) and isinstance(e.get("name"), str) and isinstance(e.get("label"), str) and e["label"]:
            out[e["name"]] = e["label"]
    return out


class VideoFollower:
    """Follows the newest OBS log in a directory; `update` + `snapshot` are thread-safe."""

    def __init__(self, node, start_tail_bytes=VIDEO_START_TAIL_BYTES, head_bytes=VIDEO_HEAD_BYTES,
                 seed_path=None):
        self.node = node
        self.start_tail_bytes = start_tail_bytes
        self.head_bytes = head_bytes
        self.lock = threading.Lock()
        # issue 1561: the input -> label map of the box's JPEG XS seed manifest (the program input says what
        # it is, `STRIH-SNV program`, never the stream id `cam100`): the connection's `label`, beside its
        # `source` = the NODE it comes from (issue 1569: dcontroller draws the line from that name, so a
        # label there would be a phantom node). Re-read with every new OBS log (the launch seeder applies
        # the manifest at each OBS start), a missing file = none.
        self.seed_path = seed_path or os.environ.get("BUNDLE_STATE_JXS_SEED", JXS_SEED_MANIFEST)
        self._reset(None)

    def _reset(self, path):
        self.cursor = LogCursor(start_tail_bytes=self.start_tail_bytes)
        self.path = path
        self.clock = _Clock(path)
        self.conns = {}
        self.senders = {}  # NDI input -> (node, full NDI name), issue 1671
        self.labels = seed_labels(self.seed_path)

    def _conn(self, key, **base):
        c = self.conns.get(key)
        if c is None:
            c = dict(base)
            c["counters"] = {}
            self.conns[key] = c
        return c

    def feed_line(self, line):
        """One complete log line (no newline)."""
        if self._note_sender(line):
            return
        t = self.clock.iso(line)
        m = _AUDIT.search(line)
        if m:
            name = m.group(1)
            f = _fields(line[m.end():])
            if "received" not in f:
                return
            c = self._conn(("in", name), sink_input=name, direction="in",
                           kind="jxs" if name.startswith("JXS ") else "ndi")
            prev = c["counters"].get("received")
            if prev is None or f["received"] < prev:
                c["counters_since"] = t
            for k in AUDIT_KEPT:
                if k in f:
                    c["counters"][k] = f[k]
            return
        m = _JXS_SRC.search(line)
        if m:
            name = m.group(1)
            f = _fields(line[m.end():])
            c = self._conn(("in", name), sink_input=name, direction="in", kind="jxs")
            c.setdefault("counters_since", t)
            c.setdefault("jxs_since", t)
            for k in JXS_SRC_SUMMED:
                c["counters"]["jxs_" + k] = c["counters"].get("jxs_" + k, 0) + int(f.get(k, 0))
            _sum_present(c["counters"], f, JXS_SRC_RESEND)
            if "hold_ms" in f:  # the receiver's reserve for a resend, 0 = off (the newest window's)
                c["counters"]["resend_hold_ms"] = int(f["hold_ms"])
            if "camera" in f:
                c["source"] = source_of(self.node, int(f["camera"]))
                if self.labels.get(name):
                    c["label"] = self.labels[name]
            if "decoder_opens" in f:
                c["counters"]["decoder_opens"] = int(f["decoder_opens"])
            self._note_cap(line)
            if "fps" in f:
                c["quality"] = _window_quality(f, self.clock.when(line), line,
                                               ("lost_slices", "concealed", "undecodable"))
            return
        m = _JXS_OUT.search(line)
        if m:
            name = m.group(1)
            f = _fields(line[m.end():])
            if "frames" not in f:
                return
            c = self._conn(("out", name), sink_input=name, direction="out", kind="jxs")
            c.setdefault("counters_since", t)
            for k in JXS_OUT_SUMMED:
                c["counters"]["jxs_" + k] = c["counters"].get("jxs_" + k, 0) + int(f.get(k, 0))
            _sum_present(c["counters"], f, JXS_OUT_RESEND)
            c["quality"] = _window_quality(f, self.clock.when(line), line, ("dropped_busy", "refused"))
            return
        if "dante-input status:" in line:
            f = _fields(line[line.index("dante-input status:"):])
            if "rx_packets" not in f:
                return
            c = self._conn(("in", "dante-input"), sink_input="dante-input", direction="in", kind="dante")
            prev = c["counters"].get("rx_packets")
            if prev is None or f["rx_packets"] < prev:
                c["counters_since"] = t
            for k in DANTE_KEPT:
                if k in f:
                    c["counters"][k] = f[k]

    def update(self, log_dir):
        """Read the new lines of the newest *.txt log in LOG_DIR (LogCursor); a new file = a new run."""
        with self.lock:
            new_run, lines = self.cursor.read(log_dir)
            if new_run:
                cursor = self.cursor
                self._reset(cursor.path)
                self.cursor = cursor
                if cursor.cut_start:
                    for line in _head_lines(cursor.path, self.head_bytes):
                        self._note_cap(line)
                        self._note_sender(line)
                    try:
                        self.clock.start_at_tail(lines, os.path.getmtime(cursor.path))
                    except OSError:
                        pass  # the log was removed under the read: the next pass starts over
            for line in lines:
                self.feed_line(line)

    def _note_sender(self, line):
        """Issue 1671: the machine an NDI input receives from. Opens no record: an input is reported once
        its audit line is there. A start line without a name keeps the last known sender."""
        m = _NDI_SENDER.search(line)
        if m:
            self.senders[m.group(1)] = (m.group(3).lower(), m.group(2))
        return bool(m)

    def _note_cap(self, line):
        """Issue 1589: an input's receiver cap from its start / change line. Opens no counting: a cap read
        from the head of a long log never moves `counters_since`."""
        m = _JXS_CAP.search(line)
        if m:
            name = m.group(1)
            self._conn(("in", name), sink_input=name, direction="in", kind="jxs")["bpp_cap"] = \
                int(m.group(2) if m.group(2) is not None else m.group(3))

    def snapshot(self, now=None):
        now = now or _dt.datetime.now().astimezone()
        with self.lock:
            conns = []
            for (direction, name), c in sorted(self.conns.items()):
                if not reported(self.node, name):
                    continue
                rec = {"id": f"{c['kind']}:{self.node}:{name}", "sink": self.node,
                       "sink_input": name, "kind": c["kind"], "direction": direction,
                       "counters_since": c.get("counters_since")}
                if c["kind"] == "ndi" and name in self.senders:
                    rec["source"], rec["label"] = self.senders[name]
                if "source" in c:
                    rec["source"] = c["source"]
                if "label" in c:
                    rec["label"] = c["label"]
                cnt = dict(c["counters"])
                rec.update(cnt)
                if "received" in cnt:
                    rec["frames_received"] = cnt["received"]
                if "underruns" in cnt and c["kind"] != "dante":
                    rec["frames_duplicated"] = cnt["underruns"]
                if "jxs_lost_slices" in cnt:
                    rec["slices_lost"] = cnt["jxs_lost_slices"]
                    rec["slices_concealed"] = cnt["jxs_concealed"]
                if c["kind"] == "jxs":
                    rec.update(quality_fields(c, direction, now))
                conns.append(rec)
            return {"schema": SCHEMA, "node": self.node, "kind": "obs",
                    "read_at": now.isoformat(timespec="seconds"),
                    "run_start": run_start_of(self.path), "run_id": os.path.basename(self.path or "") or None,
                    "connections": conns}



def _head_lines(path, limit):
    """The complete lines of the first LIMIT bytes of PATH (a cut last line dropped); [] when unreadable."""
    try:
        with open(path, "rb") as fh:
            data = fh.read(limit)
    except (OSError, TypeError):
        return []
    parts = data.split(b"\n")
    if len(data) >= limit:
        parts = parts[:-1]
    return [raw.decode("utf-8", errors="replace").rstrip("\r") for raw in parts]


def _sum_present(counters, f, keys):
    """Add each window number of KEYS the line carries to its `jxs_` running sum; an absent one adds no key."""
    for k in keys:
        if k in f:
            counters["jxs_" + k] = counters.get("jxs_" + k, 0) + int(f[k])


def _window_quality(f, at, line, loss_keys):
    """Issue 1589: one JPEG XS 5 s window's quality (the newest replaces the one before)."""
    enc = _ENCODE_MS.search(line)
    auto = _AUTO.search(line)
    return {"at": at, "fps": f.get("fps"), "bpp": f.get("bpp"), "frames": int(f.get("frames", 0)),
            "lost": sum(int(f.get(k, 0)) for k in loss_keys),
            "encode": (float(enc.group(1)), float(enc.group(2))) if enc else None,
            "auto": (auto.group(1) == "on") if auto else None}


def quality_verdict(q, direction, now):
    """(health, problems) of a newest window: bad = stale or no frames, warn = loss or under 27 fps."""
    if q["at"] is not None and now is not None:
        age = (now - q["at"]).total_seconds()
        if age > QUALITY_MAX_AGE_S:
            return "bad", [f"no window line for {int(age)} s"]
    if not q["frames"] or not q["fps"]:
        return "bad", ["no frames in the last 5 s window"]
    problems = []
    if q["fps"] < QUALITY_MIN_FPS:
        problems.append(f"{q['fps']:.1f} fps, below {QUALITY_MIN_FPS:g}")
    if q["lost"]:
        what = "slices lost" if direction == "in" else "frames dropped"
        problems.append(f"{q['lost']} {what} in the last 5 s window")
    return ("warn" if problems else "ok"), problems


def quality_detail(q, cap, direction):
    """One readable line for the map: `4 bpp (cap 4) · 30.0 fps · lost 0/5 s`."""
    bpp = f"{q['bpp']:g} bpp" if q["bpp"] is not None else "bpp unknown"
    if direction == "in":
        mode = "" if cap is None else (f" (cap {cap})" if cap else " (no cap)")
    else:
        mode = {True: " (auto)", False: " (fixed)", None: ""}[q["auto"]]
    parts = [bpp + mode, f"{q['fps'] or 0:.1f} fps"]
    if q["encode"] is not None:
        parts.append("encode {:.1f}/{:.1f} ms".format(*q["encode"]))
    parts.append(("lost" if direction == "in" else "dropped") + f" {q['lost']}/5 s")
    return " · ".join(parts)


def quality_fields(c, direction, now):
    """Issue 1589: the quality keys of one JPEG XS connection record (`video-connections.json`)."""
    q, cap = c.get("quality"), c.get("bpp_cap")
    out = {"bpp_cap": cap} if direction == "in" and cap is not None else {}
    if q is None:
        out.update(quality_detail="no window yet" + (f" (cap {cap})" if cap is not None else ""),
                   quality_health="bad", quality_problems=["no window line yet"])
        return out
    out.update(bpp=q["bpp"], fps=q["fps"],
               quality_at=q["at"].isoformat(timespec="milliseconds") if q["at"] is not None else None)
    if direction == "out":
        out["bpp_auto"] = q["auto"]
        if q["encode"] is not None:
            out["encode_ms_avg"], out["encode_ms_max"] = q["encode"]
    health, problems = quality_verdict(q, direction, now)
    out.update(quality_detail=quality_detail(q, cap, direction), quality_health=health, quality_problems=problems)
    return out
