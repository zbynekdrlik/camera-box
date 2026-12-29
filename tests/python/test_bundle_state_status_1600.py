"""Issue 1600 -- `GET :8899/api/status`, the rig-service contract status of an OBS box.

scripts/bundle_state_status.py judges the OBS from what the issue-1575 collector already read (the new lines
of the newest OBS log): no read of its own besides two small local files, never in the request. The tests run
the real collector over a real log file whose mtime follows the fake clock.
"""
import datetime as dt
import importlib.util
import json
import os
import pathlib
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from types import SimpleNamespace

import pytest

_REPO = pathlib.Path(__file__).resolve().parents[2]
_SCRIPTS = _REPO / "scripts"
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))

import bundle_state_output as bso  # noqa: E402
import bundle_state_status as bst  # noqa: E402

CONTRACT_KEYS = {"app", "version", "run_id", "health", "problems", "contract", "machine", "state", "switchable"}
T0 = dt.datetime(2026, 12, 5, 8, 0, 0).astimezone().timestamp()
LOG = "2026-12-05 08-00-00.txt"


class Box:
    """One OBS box: its log directory, the real collector and a fake clock (seconds after 08:00:00)."""

    def __init__(self, tmp_path, node="strih-snv", log=LOG):
        self.dir = tmp_path / "logs"
        self.dir.mkdir(parents=True)
        self.file = self.dir / log
        self.now = 0.0
        (tmp_path / "OBS_RELEASE.txt").write_text("tag=v0.4.82\ncommit=abc\n")
        self.identity = tmp_path / "machine.json"
        self.identity.write_text(json.dumps({"name": node, "venue": "snv", "addresses": ["192.0.2.22"],
                                             "dante": "none"}))
        self.make = lambda: bso.OutputCollector(
            node, str(self.dir), vlc_state_file="", gpu_reader=lambda: {"ok": False, "error": "x"},
            restreamer_reader=lambda u: {"ok": False, "error": "x"}, clock=lambda: T0 + self.now,
            release_file=str(tmp_path / "OBS_RELEASE.txt"), identity_file=str(self.identity))
        self.c = self.make()

    def write(self, sec, *lines):
        stamp = dt.datetime.fromtimestamp(T0 + sec).strftime("%H:%M:%S.000")
        with open(self.file, "a") as f:
            f.write("".join(f"{stamp}: {line}\n" for line in lines))
        os.utime(self.file, (T0 + sec, T0 + sec))

    def sample(self, now=None):
        self.now = self.now if now is None else now
        self.c.sample()
        return self.status()

    def status(self, now=None):
        self.now = self.now if now is None else now
        return self.c.status.document(T0 + self.now)

    def run(self, start, end, *lines):
        """OBS writing LINES every 5 s in [START, END), sampled every 10 s; the status at END."""
        doc = None
        for sec in range(start, end, 5):
            self.write(sec, *(x(sec) if callable(x) else x for x in lines))
            if sec % 10 == 5:
                doc = self.sample(sec + 1)
        return doc


def render(fps="30.00", lagged=0, ms="4.20"):
    return (f"program-render-audit: render_fps={fps} target_fps=30.00 avg_frame_ms={ms} lagged={lagged} total=150")


def jxs(name, cam, frames=150, lost=0):
    return (f"[distroav] jxs-source '{name}': fps={frames / 5:.2f} frames={frames} lost_slices={lost} concealed=0 "
            f"undecodable=0 reopens=0 bpp=4.00 dropped_unread=0 foreign=0 camera={cam} (issue 1387)")


def audit(name, received):
    return (f"genlock-fifo audit '{name}': received={received} consumed=1 underruns=0 relocks=0 dropped_due=0 "
            "late_holds=0 latency_ms=70 (x)")


CAMS = [jxs("JXS cam2 src", 2), jxs("JXS cam3 src", 3), jxs("JXS cam5 src", 5)]


# --- ok ------------------------------------------------------------------------------------------------------

def test_a_healthy_strih_is_ok_and_carries_the_contract_fields_only(tmp_path):
    doc = Box(tmp_path).run(0, 120, render(), *CAMS)
    assert doc == {"app": "obs", "version": "v0.4.82", "run_id": LOG, "health": "ok", "problems": [], "contract": 2,
                   "machine": {"name": "strih-snv", "addresses": ["192.0.2.22"]}, "state": "on", "switchable": False}
    assert set(doc) == CONTRACT_KEYS


def test_an_obs_closed_on_purpose_is_off_and_ok(tmp_path):
    b = Box(tmp_path)
    b.run(0, 120, render(), *CAMS)
    b.write(121, "==== Shutting down ==================================================")
    doc = b.sample(126)
    assert (doc["state"], doc["health"], doc["problems"]) == ("off", "ok", [])
    doc = b.sample(7200)
    assert (doc["state"], doc["health"]) == ("off", "ok")
    # a server started later reads the same from the log's tail
    b.c = b.make()
    doc = b.sample(7300)
    assert (doc["state"], doc["health"]) == ("off", "ok")


def test_a_camera_outside_the_layout_is_not_judged(tmp_path):
    doc = Box(tmp_path).run(0, 120, render(), *CAMS, jxs("JXS cam7 src", 7, frames=0), jxs("cudzia", 7, frames=0))
    assert (doc["health"], doc["problems"]) == ("ok", [])


def test_a_strih_without_cameras_is_ok(tmp_path, monkeypatch):
    venues = {"pp": [{"name": "strih-pp", "kind": "obs", "role": "strih"}]}
    monkeypatch.setattr(bst.bundle_state_video_nodes, "VENUES", venues)
    doc = Box(tmp_path, node="strih-pp").run(0, 120, render(), jxs("JXS cam1 src", 1, frames=0))
    assert (doc["health"], doc["problems"]) == ("ok", [])


# --- warn ----------------------------------------------------------------------------------------------------

def test_a_starting_obs_is_warn_not_bad(tmp_path):
    doc = Box(tmp_path).run(0, 30, render(lagged=40))
    assert (doc["state"], doc["health"]) == ("on", "warn")
    assert doc["problems"] == ["OBS práve štartuje, stav sa ešte zisťuje"]


def test_a_dropped_render_frame_is_warn_for_a_minute(tmp_path):
    b = Box(tmp_path)
    b.run(0, 100, render(), *CAMS)
    doc = b.run(100, 110, render(lagged=3), *CAMS)
    assert doc["health"] == "warn" and doc["problems"] == ["OBS nestíha obraz programu, zahodené snímky za poslednú minútu: 6"]
    assert b.run(110, 200, render(), *CAMS)["health"] == "ok"


def test_a_slow_render_is_warn_and_a_collapsed_one_bad(tmp_path):
    b = Box(tmp_path)
    doc = b.run(0, 100, render(fps="27.10"), *CAMS)
    assert doc["health"] == "warn" and "27.1 z 30 snímok za sekundu" in doc["problems"][0]
    doc = b.run(100, 130, render(fps="9.00"), *CAMS)
    assert doc["health"] == "bad" and "9 z 30 snímok za sekundu" in doc["problems"][0]


def test_a_frame_over_the_budget_is_warn(tmp_path):
    doc = Box(tmp_path).run(0, 100, render(ms="36.00"), *CAMS)
    assert doc["health"] == "warn" and "36 ms" in doc["problems"][0]


def test_a_camera_that_never_delivered_is_warn(tmp_path):
    doc = Box(tmp_path).run(0, 120, render(), *CAMS[:2], jxs("JXS cam5 src", 0, frames=0), audit("JXS cam5 src", 0))
    assert doc["health"] == "warn"
    assert doc["problems"] == ["Kamera cam5: neposiela obraz (je vypnutá alebo nevysiela)"]


def test_loss_is_warn_for_a_minute_and_counts_every_window(tmp_path):
    b = Box(tmp_path)
    b.run(0, 100, render(), *CAMS)
    # the loss is in a window that is not the newest one when the pass reads it
    b.write(100, render(), jxs("JXS cam3 src", 3, lost=12))
    b.write(105, render(), *CAMS)
    doc = b.sample(106)
    assert doc["health"] == "warn" and doc["problems"] == ["Kamera cam3: poškodený obraz, chyby za poslednú minútu: 12"]
    assert b.run(110, 200, render(), *CAMS)["health"] == "ok"


def test_a_slow_camera_is_warn(tmp_path):
    doc = Box(tmp_path).run(0, 100, render(), *CAMS[:2], jxs("JXS cam5 src", 5, frames=100))
    assert doc["health"] == "warn" and doc["problems"] == ["Kamera cam5: len 20 snímok za sekundu"]


def test_an_input_that_stopped_reporting_is_warn(tmp_path):
    b = Box(tmp_path)
    b.run(0, 100, render(), *CAMS)
    doc = b.run(100, 150, render(), *CAMS[:2])
    assert doc["health"] == "warn" and doc["problems"] == ["Kamera cam5: vstup v OBS prestal hlásiť stav"]


# --- bad ----------------------------------------------------------------------------------------------------

def test_a_crashed_obs_is_bad_and_its_restart_recovers(tmp_path):
    b = Box(tmp_path)
    b.run(0, 120, render(), *CAMS)
    doc = b.sample(160)
    assert (doc["state"], doc["health"]) == ("on", "bad")
    assert doc["problems"] == ["OBS nebeží alebo zamrzlo: nič nezapísalo už 45 s"]
    b.file = b.dir / "2026-12-05 08-03-00.txt"
    doc = b.run(180, 200, render())
    assert doc["health"] == "warn" and doc["run_id"] == "2026-12-05 08-03-00.txt"
    assert b.run(200, 300, render(), *CAMS)["health"] == "ok"


def test_a_dead_render_under_a_live_log_is_bad(tmp_path):
    b = Box(tmp_path)
    b.run(0, 100, render(), *CAMS)
    doc = b.run(100, 150, *CAMS)
    assert doc["health"] == "bad" and "nevykresľuje program" in doc["problems"][0]


def test_a_camera_lost_during_the_run_is_bad(tmp_path):
    b = Box(tmp_path)
    b.run(0, 100, render(), *CAMS)
    doc = b.run(100, 120, render(), *CAMS[:2], jxs("JXS cam5 src", 5, frames=0))
    assert doc["health"] == "bad" and doc["problems"] == ["Kamera cam5: obraz vypadol"]


def test_a_loss_before_the_servers_start_is_known_from_the_cumulative_audit(tmp_path):
    doc = Box(tmp_path).run(0, 100, render(), *CAMS[:2], audit("JXS cam5 src", 9000), jxs("JXS cam5 src", 5, frames=0))
    assert doc["health"] == "bad" and doc["problems"] == ["Kamera cam5: obraz vypadol"]


def test_the_stream_names_its_program_by_the_strih(tmp_path):
    b = Box(tmp_path, node="stream-snv")
    b.run(0, 100, render(), jxs("JXS PGM src", 100))
    doc = b.run(100, 120, render(), jxs("JXS PGM src", 100, frames=0))
    assert doc["health"] == "bad" and doc["problems"] == ["Program zo strih-snv: obraz vypadol"]


def test_bad_wins_over_warn_and_both_are_named_worst_first(tmp_path):
    b = Box(tmp_path)
    b.run(0, 100, render(), *CAMS)
    doc = b.run(100, 120, render(lagged=1), *CAMS[:2], jxs("JXS cam5 src", 5, frames=0))
    assert doc["health"] == "bad" and len(doc["problems"]) == 2 and doc["problems"][0].startswith("Kamera cam5")


# --- what could not be read is never ok ------------------------------------------------------------------------

def test_before_the_first_pass_and_without_a_log_it_is_warn(tmp_path):
    b = Box(tmp_path)
    assert b.status()["health"] == "warn" and b.status()["problems"]
    doc = b.sample(10)
    assert doc["health"] == "warn" and "Záznam" in doc["problems"][0] and doc["run_id"] is None


def test_a_log_dead_before_the_server_started_is_warn(tmp_path):
    b = Box(tmp_path)
    b.write(0, render(), *CAMS)
    for now in (600, 86400 + 2, 86400 * 3 + 2):  # also at the same time of day, days later
        doc = b.sample(now)
        assert (doc["state"], doc["health"]) == ("on", "warn"), doc
        assert doc["problems"] == ["OBS nebeží a naposledy sa nevyplo riadne"]


def test_no_render_line_is_warn(tmp_path):
    doc = Box(tmp_path).run(0, 120, *CAMS)
    assert doc["health"] == "warn" and "vykresľovanie" in doc["problems"][0]


@pytest.mark.parametrize("node,word", [("strih-snv", "kamery"), ("stream-snv", "programu")])
def test_no_jpeg_xs_input_where_one_belongs_is_warn(tmp_path, node, word):
    doc = Box(tmp_path, node=node).run(0, 120, render())
    assert doc["health"] == "warn" and word in doc["problems"][0]


def test_a_stale_cache_says_so_and_keeps_a_worse_health(tmp_path):
    b = Box(tmp_path)
    b.run(0, 120, render(), *CAMS)
    doc = b.status(now=116 + 100)
    assert doc["health"] == "warn" and doc["problems"] == ["Stav OBS je starý 100 s, meranie na počítači stojí"]
    b.run(120, 140, render(), *CAMS[:2], jxs("JXS cam5 src", 5, frames=0))
    doc = b.status(now=136 + 100)
    assert doc["health"] == "bad" and len(doc["problems"]) == 2


def test_a_failing_pass_ages_the_cache(tmp_path):
    b = Box(tmp_path)
    b.run(0, 120, render(), *CAMS)
    b.c.gpu_reader = lambda: 1 / 0
    b.now = 200
    with pytest.raises(ZeroDivisionError):
        b.c.sample()
    assert b.status()["health"] == "warn"


def test_a_log_started_yesterday_is_dated_right(tmp_path):
    b = Box(tmp_path, log="2026-12-04 20-00-00.txt")
    assert b.run(0, 60, render(), *CAMS)["health"] == "ok"


def test_a_missing_identity_or_release_file_is_null_never_a_guess(tmp_path):
    b = Box(tmp_path)
    b.identity.write_text("{broken")
    (tmp_path / "OBS_RELEASE.txt").unlink()
    doc = b.run(0, 120, render(), *CAMS)
    assert doc["machine"] is None and doc["version"] is None and doc["health"] == "ok"


# --- the server ----------------------------------------------------------------------------------------------

@pytest.fixture()
def server(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("bss_1600", _SCRIPTS / "bundle-state-server.py")
    bss = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(bss)

    def banned(*a, **k):
        raise AssertionError("the status must not gather")
    for name in ("gather_bundle_state", "gather_record_directory", "gather_ndi_inputs", "_conn"):
        monkeypatch.setattr(bss, name, banned)
    logged = []
    monkeypatch.setattr(bss, "log", logged.append)
    state = bss._State()
    srv = ThreadingHTTPServer(("127.0.0.1", 0), bss.make_handler(SimpleNamespace(obs_log_dir=str(tmp_path)), state))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield SimpleNamespace(state=state, logged=logged, url=f"http://127.0.0.1:{srv.server_address[1]}")
    srv.shutdown()
    srv.server_close()


def _get(url):
    try:
        with urllib.request.urlopen(url, timeout=3) as r:
            return r.status, r.headers.get("Content-Type"), r.read()
    except urllib.error.HTTPError as e:
        return e.code, None, e.read()


def test_the_route_answers_from_memory_even_while_a_pass_holds_the_lock(server, tmp_path):
    assert _get(server.url + "/api/status")[0] == 503  # the collector is not started yet
    b = Box(tmp_path)
    b.run(0, 120, render(), *CAMS)
    server.state.output = b.c
    with b.c.lock:
        t0 = time.monotonic()
        code, ctype, body = _get(server.url + "/api/status")
        assert time.monotonic() - t0 < 2
    assert code == 200 and ctype == "application/json"
    assert json.loads(body)["health"] == "ok"
    # dcontroller reads every 2 s: an answered read is no journal line on a broadcast box
    assert not [x for x in server.logged if "/api/status" in x and " 200 " in x]


def test_the_other_contract_paths_never_reach_obs(server):
    for path in ("/api/config", "/api/schema", "/api/sources"):
        assert _get(server.url + path)[0] == 404


def test_the_status_adds_no_reader_of_its_own():
    """The request and the feed spawn nothing, open no socket and read no log."""
    body = (_SCRIPTS / "bundle_state_status.py").read_text().split('"""', 2)[2]
    for word in ("subprocess", "socket", "urllib", "websocket", "obs_phase2", "Thread", "LogCursor", "glob"):
        assert word not in body, word


def test_the_module_is_deployed_and_the_machine_service_names_the_status():
    for twin in ("bundle-state-files.txt", "bundle-state-files.sh"):
        assert "bundle_state_status.py" in (_SCRIPTS / "lib" / twin).read_text()
    assert "SERVICE_STATUS=lan:8899/api/status" in (_SCRIPTS / "mediabox-services" / "obs.env").read_text().split()
