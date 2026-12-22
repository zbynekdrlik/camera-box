"""Issue 1567 -- the ONE background gather behind `GET :8899/bundle-state.json`.

A gather costs 1.2-1.6 s of CPU on an OBS box (the bounded log read parsed by every facet, plus OBS-WS),
and it used to run once per request: every dev1 watchdog, gate and status page bought its own. On a box
with a snapshot interval (Linux: DEFAULT_INTERVAL_S) one thread gathers on that cadence and every request
is answered from the last result:

  serve()            -> the last snapshot plus two flat string keys: `snapshot_age_s` (whole seconds since
                        its gather BEGAN) and `snapshot_epoch` (the wall time it began, the snapshot's
                        identity: two reads with the same value saw the same sample). Every other age in
                        the body (`*_age_s`, `age_s`) is as of the snapshot.
  serve(fresh=True)  -> `?fresh=1`: a gather that began AFTER this request arrived, under the same one
                        lock (requests waiting together share one). For a read that follows a change: the
                        E2E gates, a deploy's verify, an OBS restart. It renews the shared snapshot.
  SnapshotUnavailable -> the server answers 503. A snapshot older than STALE_INTERVALS intervals is never
                        served: `curl -f` fails, so every reader takes its "unreadable" path (UNKNOWN) and
                        the dev1 bundle-state watchdog sees the server down and restarts it.

A gather that raises is logged and counted; the thread goes on and the last good snapshot stays until it
is stale. The Windows boxes run without an interval: the server then gathers per request as before.
"""
from __future__ import annotations

import collections
import threading
import time

from bundle_state_serverlog import log

DEFAULT_INTERVAL_S = 60.0   # fewer gathers an hour than the ~80 requests that each paid for one
STALE_INTERVALS = 3
FRESH_WAIT_S = 25.0   # below the 30 s curl budget of the fresh readers (recording-e2e.sh, the self-heal)

Snapshot = collections.namedtuple("Snapshot", "payload started epoch")


class SnapshotUnavailable(Exception):
    """No snapshot this request may be answered from (stale, or the running gather never ended)."""


class SnapshotCollector:
    def __init__(self, gather, interval_s=DEFAULT_INTERVAL_S, clock=time.monotonic, wall=time.time,
                 fresh_wait_s=FRESH_WAIT_S):
        self.gather = gather
        self.interval_s = interval_s
        self.stale_after_s = STALE_INTERVALS * interval_s
        self.fresh_wait_s = fresh_wait_s
        self.clock = clock
        self.wall = wall
        self.lock = threading.Lock()   # the one gather lock: the thread and every fresh request
        self.snapshot = None           # replaced whole, so a reader never needs the lock
        self.errors = 0
        self.thread = None

    def _gather_locked(self):
        started, epoch = self.clock(), self.wall()
        self.snapshot = Snapshot(self.gather(), started, epoch)
        return self.snapshot

    def collect(self):
        """One gather of the background thread; raises what the gather raises."""
        with self.lock:
            return self._gather_locked()

    def _fresh(self, not_before):
        """A snapshot whose gather began after *not_before*, gathered here unless another one just was."""
        if not self.lock.acquire(timeout=self.fresh_wait_s):
            raise SnapshotUnavailable(f"the running gather did not end within {self.fresh_wait_s:g} s")
        try:
            snap = self.snapshot
            if snap is not None and snap.started > not_before:
                return snap
            return self._gather_locked()
        finally:
            self.lock.release()

    def serve(self, fresh=False):
        """The response body (a new dict). Raises SnapshotUnavailable, or what a fresh gather raises."""
        snap = self.snapshot
        if fresh or snap is None:      # no snapshot yet: the running first gather is good enough
            snap = self._fresh(self.clock() if fresh else float("-inf"))
        age = max(0.0, self.clock() - snap.started)
        if age > self.stale_after_s:
            raise SnapshotUnavailable(
                f"the snapshot is stale: {age:.0f} s old, limit {self.stale_after_s:g} s "
                f"({self.errors} failed gather(s) since the start)")
        return {**snap.payload, "snapshot_age_s": f"{age:.0f}", "snapshot_epoch": f"{snap.epoch:.3f}"}

    # -- the thread -------------------------------------------------------------------------------
    def run_forever(self, stop=None, wait=time.sleep):
        while stop is None or not stop.is_set():
            try:
                self.collect()
            except Exception as e:  # noqa: BLE001 - the collector must outlive any one bad gather
                self.errors += 1
                log(f"ERROR: bundle-state snapshot gather failed: {e!r}")
            wait(self.interval_s)

    def start(self):
        self.thread = threading.Thread(target=self.run_forever, name="bundle-state-snapshot", daemon=True)
        self.thread.start()
        log(f"bundle-state snapshot collector started (every {self.interval_s:g} s, "
            f"stale after {self.stale_after_s:g} s)")


def collector(gather, every_s):
    """The collector of the server's --snapshot-every-s, or None (0: a gather per request)."""
    return SnapshotCollector(gather, every_s) if every_s > 0 else None
