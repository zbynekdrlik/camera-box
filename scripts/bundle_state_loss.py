#!/usr/bin/env python3
"""Issue 1553 -- where a box lost the data it received, with the time (owner 17.12.2026).

Received data passes three places before a program has it, and each has its own counter:
  card         the network card dropped it: the PC did not empty the card in time (ethtool: rx_missed and its like)
  kernel       the kernel's own backlog was full (/proc/net/softnet_stat, 2nd column)
  queue        the program did not read its socket in time (/proc/net/snmp Udp RcvbufErrors, every program)
  queue_video  of those, the JPEG XS sockets (/proc/net/udp `drops` of UDP 7000-7199)
What none of them counts was lost before the box (the sender or the switch), and what the program lost after its queue is
in the link's own counters (`jxs_dropped_unread`, `jxs_undecodable`).

One sample every PERIOD_S: the small /proc files and one read of the card's counters. A change becomes an event with its
time and one journal line; a quiet box writes nothing. The event also names how busy the PC was since the sample before
(`busy_pct`) and the programs behind it (`top`, percent of the whole PC, by name), because the service of 16.12.2026 left no
record of that. The totals count from the server's start (`since`). A number that
cannot be read is named in `unread`, never shown as 0. Served inside `:8899/video-connections.json` as `loss_stages`.
Linux only. Ships in the :8899 server tree declared in `scripts/lib/bundle-state-files.txt`.
"""
from __future__ import annotations

import array
import collections
import datetime as _dt
import os
import socket
import struct
import threading
import time

try:
    import fcntl
except ImportError:  # Windows: the server loads this module and never starts it
    fcntl = None

PERIOD_S = 10
KEEP_EVENTS = 200
VIDEO_PORTS = range(7000, 7200)
TOP_PROGRAMS, TOP_MIN_PCT = 6, 2
PLACES = ("card", "kernel", "queue", "queue_video")
# r8152: rx_missed; atlantic: InDroppedDma; ixgbe / igc: the other two
CARD_COUNTERS = ("rx_missed", "InDroppedDma", "rx_missed_errors", "rx_no_dma_resources")

_SIOCETHTOOL = 0x8946
_GSSET_INFO, _GSTRINGS, _GSTATS = 0x37, 0x1B, 0x1D
_SS_STATS, _NAME = 1, 32


def card_lost(stats):
    """The packets the card itself dropped, from its named counters; None when it names none of ours."""
    got = [stats[k] for k in CARD_COUNTERS if k in stats]
    return sum(got) if got else None


def card_stats(nic):
    """{name: value} of `ethtool -S NIC` (the same ioctl, no process started)."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        def call(buf):
            fcntl.ioctl(s, _SIOCETHTOOL, struct.pack("16sP", nic.encode(), buf.buffer_info()[0]))
        info = array.array("B", struct.pack("IIQI", _GSSET_INFO, 0, 1 << _SS_STATS, 0))
        call(info)
        n = struct.unpack_from("IIQI", info)[3]
        names = array.array("B", struct.pack("III", _GSTRINGS, _SS_STATS, n) + bytes(n * _NAME))
        call(names)
        vals = array.array("B", struct.pack("II", _GSTATS, n) + bytes(n * 8))
        call(vals)
    raw = names.tobytes()[12:]
    return {raw[i * _NAME:(i + 1) * _NAME].split(b"\0")[0].decode(): struct.unpack_from("Q", vals, 8 + i * 8)[0] for i in range(n)}


def _read_card(nic):
    try:
        return card_lost(card_stats(nic))
    except OSError:
        return None


class LossStages:
    def __init__(self, proc="/proc", card=_read_card, log=print):
        self.proc, self.card, self.log = proc, card, log
        self.lock = threading.Lock()
        self.last, self.lost = {}, dict.fromkeys(PLACES)
        self.cpu = None  # the sample before: (busy ticks, all ticks, {(pid, name): ticks})
        self.events = collections.deque(maxlen=KEEP_EVENTS)
        self.since = self.read_at = self.nic = None
        self.unread = []

    def _lines(self, name):
        with open(f"{self.proc}/net/{name}", encoding="ascii", errors="replace") as f:
            return f.read().splitlines()

    def _nic(self):
        return next((f[0] for f in (ln.split() for ln in self._lines("route")[1:]) if len(f) > 1 and f[1] == "00000000"), None)

    def _kernel(self):
        return sum(int(ln.split()[1], 16) for ln in self._lines("softnet_stat"))

    def _queue(self):
        head, vals = (ln.split() for ln in self._lines("snmp") if ln.startswith("Udp:"))
        return int(vals[head.index("RcvbufErrors")])

    def _queue_video(self):
        rows = (ln.split() for ln in self._lines("udp")[1:])
        return sum(int(r[-1]) for r in rows if int(r[1].rsplit(":", 1)[1], 16) in VIDEO_PORTS)

    def _now(self):
        out = {}
        try:
            self.nic = self._nic()
        except (OSError, ValueError):
            self.nic = None
        out["card"] = self.card(self.nic) if self.nic else None
        for place, fn in (("kernel", self._kernel), ("queue", self._queue), ("queue_video", self._queue_video)):
            try:
                out[place] = fn()
            except (OSError, ValueError, IndexError):
                out[place] = None
        return out

    def _cpu(self):
        with open(f"{self.proc}/stat", encoding="ascii") as f:
            v = [int(x) for x in f.readline().split()[1:9]]
        ticks = {}
        for pid in filter(str.isdigit, os.listdir(self.proc)):
            try:
                with open(f"{self.proc}/{pid}/stat", encoding="utf-8", errors="replace") as f:
                    head, rest = f.read().rsplit(")", 1)
            except (OSError, ValueError):
                continue  # it ended since the listing
            f14 = rest.split()
            ticks[(pid, head.split("(", 1)[1])] = int(f14[11]) + int(f14[12])
        return sum(v) - v[3] - v[4], sum(v), ticks

    def _load(self):
        """{"busy_pct", "top"} since the sample before; {} while there is none or it cannot be read."""
        before = self.cpu
        try:
            self.cpu = self._cpu()
        except (OSError, ValueError, IndexError):
            self.cpu = None
        if before is None or self.cpu is None or self.cpu[1] <= before[1]:
            return {}
        span = self.cpu[1] - before[1]
        by_name = collections.Counter()
        for key, n in self.cpu[2].items():
            by_name[key[1]] += max(0, n - before[2].get(key, 0))
        top = [(name, round(100 * n / span)) for name, n in by_name.most_common(TOP_PROGRAMS)]
        return {"busy_pct": round(100 * (self.cpu[0] - before[0]) / span), "top": [f"{n} {p}" for n, p in top if p >= TOP_MIN_PCT]}

    def sample(self, at):
        now, load = self._now(), self._load()
        with self.lock:
            self.since, self.read_at = self.since or at, at
            self.unread = [p for p in PLACES if now[p] is None]
            event = {}
            for p in PLACES:
                v = now[p]
                if v is None:
                    continue
                if p not in self.last:
                    self.lost[p] = 0
                else:  # a smaller number is a counter that started over: its whole value is new
                    d = v - self.last[p] if v >= self.last[p] else v
                    self.lost[p] += d
                    if d:
                        event[p] = d
                self.last[p] = v
            if event:
                self.events.append({"at": at, **event, **load})
        if event:
            why = f"; PC busy {load['busy_pct']} %: {', '.join(load['top'])}" if load else ""
            self.log("received data lost: " + ", ".join(f"{k} +{v}" for k, v in event.items()) + f" (nic {self.nic}{why})")

    def snapshot(self):
        with self.lock:
            return {"nic": self.nic, "since": self.since, "read_at": self.read_at, "lost": dict(self.lost),
                    "unread": list(self.unread), "events": [dict(e) for e in self.events]}


def start(log):
    """The sampler in its own thread; returns the LossStages to serve."""
    stages = LossStages(log=log)

    def run():
        while True:
            stages.sample(_dt.datetime.now().astimezone().isoformat(timespec="seconds"))
            time.sleep(PERIOD_S)

    threading.Thread(target=run, name="loss-stages", daemon=True).start()
    return stages
