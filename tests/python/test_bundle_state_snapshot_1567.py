"""issue 1567 -- the :8899 bundle state is ONE background snapshot, not a gather per request.

Every GET of /bundle-state.json used to run a whole gather (1.2-1.6 s of CPU on the box), so a dozen dev1
watchdogs and gates each bought their own. On a Linux OBS box one collector thread gathers once a minute and
every GET is served from its last snapshot, with the snapshot's age. Pinned here:
  * many GETs = no extra gather; the body carries `snapshot_age_s` + `snapshot_epoch`;
  * a gather that raises never ends the thread and never replaces the last good snapshot;
  * a snapshot older than the stale bound is a 503 (every `curl -f` reader then reads UNKNOWN), never an
    old body that looks current;
  * `?fresh=1` (the E2E and deploy reads that follow a change) gathers under the SAME one lock and never
    returns a snapshot whose gather began before the request arrived;
  * with no snapshot interval (the Windows boxes' default) the server gathers per request, unchanged.

Offline: a fake gather and a fake clock; the HTTP tests bind 127.0.0.1 on a free port.
"""
import importlib.util
import json
import pathlib
import sys
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from types import SimpleNamespace

import pytest

_SCRIPTS = pathlib.Path(__file__).resolve().parents[2] / "scripts"
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))

import bundle_state_snapshot as snap  # noqa: E402

_SPEC = importlib.util.spec_from_file_location("bundle_state_server_snapshot_1567",
                                               _SCRIPTS / "bundle-state-server.py")
bss = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(bss)


class Clock:
    def __init__(self, t=1000.0):
        self.t = t

    def __call__(self):
        return self.t


class Gather:
    """Counts its runs; `cost` seconds of the fake clock pass during one; `fail` makes it raise."""

    def __init__(self, clock, cost=0.0):
        self.clock, self.cost, self.n, self.fail = clock, cost, 0, False

    def __call__(self):
        self.n += 1
        self.clock.t += self.cost
        if self.fail:
            raise RuntimeError("gather broke")
        return {"n": str(self.n)}


def _collector(cost=0.0, **kw):
    clock = Clock()
    gather = Gather(clock, cost)
    return snap.SnapshotCollector(gather, 30.0, clock=clock, wall=lambda: 1750000000.25, **kw), gather, clock


# --- the collector -------------------------------------------------------------------------------

def test_many_reads_of_one_snapshot_run_one_gather():
    col, gather, clock = _collector()
    col.collect()
    for _ in range(20):
        clock.t += 1.0
        assert col.serve()["n"] == "1"
    assert gather.n == 1


def test_the_body_carries_the_age_since_the_gather_began_and_the_snapshot_identity():
    col, _gather, clock = _collector(cost=2.0)
    col.collect()
    clock.t += 10.0
    body = col.serve()
    assert body["snapshot_age_s"] == "12"           # the data is as old as the START of its gather
    assert body["snapshot_epoch"] == "1750000000.250"
    assert list(body)[0] == "n", "the gathered keys keep their places; the two keys are appended"


def test_the_served_body_is_a_copy():
    col, _gather, _clock = _collector()
    col.collect()
    col.serve()["n"] = "changed"
    assert col.serve()["n"] == "1"


def test_a_read_before_the_first_snapshot_gathers_instead_of_failing():
    col, gather, _clock = _collector()
    assert col.serve()["n"] == "1"
    assert gather.n == 1


def test_a_stale_snapshot_is_refused_never_served_as_current():
    col, gather, clock = _collector()
    col.collect()
    clock.t += 90.0
    assert col.serve()["n"] == "1"
    clock.t += 0.5
    with pytest.raises(snap.SnapshotUnavailable) as e:
        col.serve()
    assert "stale" in str(e.value)
    assert gather.n == 1, "a stale read must not start a gather of its own"


def test_a_gather_error_keeps_the_thread_and_the_last_snapshot():
    col, gather, _clock = _collector()
    stop = threading.Event()
    passes = []

    def wait(_s):
        passes.append(col.errors)
        gather.fail = len(passes) == 1     # pass 1 good, pass 2 raises, pass 3 good
        if len(passes) == 2:
            assert col.serve()["n"] == "1", "the last good snapshot stays"
        if len(passes) == 3:
            stop.set()
    col.run_forever(stop, wait=wait)
    assert passes == [0, 1, 1]
    assert gather.n == 3
    assert col.serve()["n"] == "3"


def test_fresh_gathers_again_and_renews_the_shared_snapshot():
    col, gather, clock = _collector()
    col.collect()
    clock.t += 5.0
    assert col.serve(fresh=True)["n"] == "2"
    assert col.serve()["n"] == "2"
    assert gather.n == 2


def test_fresh_never_returns_a_gather_that_began_before_the_request():
    # The background gather is running (began before a setting changed); a fresh read arrives, waits for
    # the one lock, and must then gather AGAIN: the running one may have read the old state.
    started, go = threading.Event(), threading.Event()
    runs = []

    def gather():
        runs.append(threading.current_thread().name)
        if len(runs) == 1:
            started.set()
            assert go.wait(10)
        return {"n": str(len(runs))}
    col = snap.SnapshotCollector(gather, 30.0)
    bg = threading.Thread(target=col.collect, name="bg")
    bg.start()
    assert started.wait(10)
    out = []
    reader = threading.Thread(target=lambda: out.append(col.serve(fresh=True)), name="fresh")
    reader.start()
    reader.join(0.2)
    assert reader.is_alive() and runs == ["bg"], "one gather at a time"
    go.set()
    bg.join(10)
    reader.join(10)
    assert runs == ["bg", "fresh"] and out[0]["n"] == "2"


def test_fresh_requests_waiting_together_share_one_gather():
    started, go = threading.Event(), threading.Event()
    runs = []

    def gather():
        runs.append(1)
        if len(runs) == 1:
            started.set()
            assert go.wait(10)
        return {"n": str(len(runs))}
    col = snap.SnapshotCollector(gather, 30.0)
    bg = threading.Thread(target=col.collect)
    bg.start()
    assert started.wait(10)
    out = []
    readers = [threading.Thread(target=lambda: out.append(col.serve(fresh=True)["n"])) for _ in range(4)]
    for r in readers:
        r.start()
    for r in readers:
        r.join(0.2)
    go.set()
    for t in [bg, *readers]:
        t.join(10)
    assert out == ["2"] * 4 and len(runs) == 2


def test_a_plain_read_during_the_first_gather_waits_for_it_and_starts_no_second_one():
    started, go = threading.Event(), threading.Event()
    runs = []

    def gather():
        runs.append(1)
        started.set()
        assert go.wait(10)
        return {"n": str(len(runs))}
    col = snap.SnapshotCollector(gather, 30.0)
    bg = threading.Thread(target=col.collect)
    bg.start()
    assert started.wait(10)
    out = []
    reader = threading.Thread(target=lambda: out.append(col.serve()["n"]))
    reader.start()
    reader.join(0.2)
    go.set()
    bg.join(10)
    reader.join(10)
    assert out == ["1"] and len(runs) == 1


def test_fresh_is_refused_when_the_running_gather_hangs():
    col, _gather, _clock = _collector(fresh_wait_s=0.05)
    assert col.lock.acquire()
    try:
        with pytest.raises(snap.SnapshotUnavailable):
            col.serve(fresh=True)
    finally:
        col.lock.release()


# --- the HTTP surface ----------------------------------------------------------------------------

@pytest.fixture
def server(tmp_path, monkeypatch):
    calls = []

    def gather(*_a, **_k):
        calls.append(1)
        if getattr(gather, "fail", False):
            raise RuntimeError("gather broke")
        return {"obs_version": str(len(calls))}
    monkeypatch.setattr(bss, "gather_bundle_state", gather)
    args = bss.parse_args(["--obs-log-dir", str(tmp_path), "--snapshot-every-s", "30"])
    state = bss._State()
    srv = ThreadingHTTPServer(("127.0.0.1", 0), bss.make_handler(args, state))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield SimpleNamespace(url=f"http://127.0.0.1:{srv.server_address[1]}", state=state, calls=calls,
                          gather=gather, args=args)
    srv.shutdown()
    srv.server_close()


def _get(url):
    with urllib.request.urlopen(url, timeout=10) as r:
        return json.loads(r.read())


def _status(url):
    with pytest.raises(urllib.error.HTTPError) as e:
        urllib.request.urlopen(url, timeout=10)
    return e.value.code


def test_http_gets_share_the_snapshot_and_fresh_forces_a_gather(server):
    server.state.snapshot = bss.snapshot_collector(server.args)
    server.state.snapshot.collect()
    url = server.url + "/bundle-state.json"
    bodies = [_get(url) for _ in range(3)]
    assert [b["obs_version"] for b in bodies] == ["1", "1", "1"]
    assert all(b["snapshot_age_s"] == "0" and float(b["snapshot_epoch"]) > 0 for b in bodies)
    assert _get(url + "?fresh=1")["obs_version"] == "2"
    assert _get(url)["obs_version"] == "2"
    assert len(server.calls) == 2


def test_http_a_stale_snapshot_is_503_and_a_failed_fresh_gather_500(server):
    col = server.state.snapshot = bss.snapshot_collector(server.args)
    col.collect()
    col.clock = lambda: col.snapshot.started + 181.0
    assert _status(server.url + "/bundle-state.json") == 503
    server.gather.fail = True
    assert _status(server.url + "/bundle-state.json?fresh=1") == 500


def test_http_without_a_collector_every_get_gathers_and_the_body_is_unchanged(server):
    assert server.state.snapshot is None
    assert _get(server.url + "/bundle-state.json") == {"obs_version": "1"}
    assert _get(server.url + "/bundle-state.json?fresh=1") == {"obs_version": "2"}


def test_the_default_is_one_minute_on_linux_and_per_request_on_windows(monkeypatch):
    monkeypatch.setattr(bss, "IS_WINDOWS", False)
    args = bss.parse_args([])
    assert args.snapshot_every_s == 60.0
    col = bss.snapshot_collector(args)
    assert (col.interval_s, col.stale_after_s) == (60.0, 180.0)
    monkeypatch.setattr(bss, "IS_WINDOWS", True)
    args = bss.parse_args([])
    assert args.snapshot_every_s == 0
    assert bss.snapshot_collector(args) is None


def test_main_starts_the_collector_thread():
    src = (_SCRIPTS / "bundle-state-server.py").read_text(encoding="utf-8")
    main = src[src.index("def main("):]
    assert "state.snapshot = snapshot_collector(args)" in main
    assert main.index("state.snapshot.start()") < main.index("serve_forever()")
