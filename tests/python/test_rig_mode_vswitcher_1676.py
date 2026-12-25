"""issue 1676: with vswitcher cutting on the strih, TEST, EVENT and the event contract read vswitcher, not an OBS
that is switched off. The API is served by a real HTTP server here, with the documents of vswitcher's docs/API.md."""

import json
import os
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
sys.path.insert(0, str(SCRIPTS))

import event_assert  # noqa: E402

RIG_MODE = (SCRIPTS / "rig-mode.sh").read_text()
HELPER = SCRIPTS / "lib" / "rig-mode-vswitcher.sh"


def _camera(name, received, **kw):
    return {"camera": name, "way": "jpeg-xs", "signal": "ok", "received": received, "lost": 0, "damaged": 0, **kw}


class Vswitcher:
    """What the strih answers. `cameras` grows by 30 pictures with every read, as a camera that sends."""

    def __init__(self):
        self.status = {"app": "vswitcher", "state": "on", "health": "ok", "problems": []}
        self.state = {"program": "cam2", "recording": {"active": False}, "cameraRecordings": {}, "measurementCode": False,
                      "recorder": {"disk": {"freeGb": 333, "minutesLeft": 1920}}}
        self.cameras = {c: _camera(c, 100) for c in ("cam2", "cam3", "cam5")}
        self.dead = set()
        self.performance = {"seconds": [{"longestMs": 6.0, "missed": 0}] * 60, "missed": 0}
        self.posts = []

    def get(self, path):
        if path == "/api/status":
            return self.status
        if self.status["state"] != "on":
            return None
        if path == "/api/v1/cameras":
            for name, c in self.cameras.items():
                c["received"] += 0 if name in self.dead else 30
            return list(self.cameras.values())
        return {"/api/v1/state": self.state, "/api/v1/performance": self.performance}.get(path)


@pytest.fixture
def strih():
    v = Vswitcher()

    class Handler(BaseHTTPRequestHandler):
        def _send(self, doc):
            body = json.dumps(doc).encode()
            self.send_response(503 if doc is None else 200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            self._send(v.get(self.path))

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            v.posts.append((self.path, body))
            if self.path == "/api/v1/recording":
                v.state["recording"]["active"] = body["active"]
            else:
                v.state["cameraRecordings"].pop(self.path.rsplit("/", 1)[1], None)
            self._send({})

        def log_message(self, *_):
            pass

    srv = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    v.port = srv.server_port
    yield v
    srv.shutdown()


def _facts(v, *args):
    return subprocess.run([sys.executable, str(SCRIPTS / "vswitcher_rig_facts.py"), *args, "--host", "127.0.0.1", "--port",
                           str(v.port), "--between", "0"], capture_output=True, text=True)


def _event(v):
    r = _facts(v, "event", "--cameras", "cam2 cam3 cam5")
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def test_a_strih_that_is_ready_passes_every_item_of_the_contract(strih):
    f = _event(strih)
    assert event_assert.jxs_live_ok({"strih": f["jxs"]})
    assert f["output"]["verdict"] == "PASS" and f["output"]["reasons"] == []
    assert event_assert.burns_off_ok(f["burns"]) and event_assert.no_recordings_ok(f["recordings"])
    assert event_assert.ndi_mapping_ok(f["mismatches"])
    assert f["free_bytes"] == 333 * 10**9


def test_the_room_for_the_recording_comes_from_vswitcher(strih):
    """The rehearsal of 25.12.2026: the :8899 page asks the OBS where it records, and that OBS is off."""
    room = lambda: event_assert.recording_space_ok({"strih": _event(strih)["free_bytes"], "stream": 10**12})  # noqa: E731
    assert room()
    strih.state["recorder"]["disk"]["freeGb"] = 40
    assert not room()
    del strih.state["recorder"]["disk"]
    assert not room()
    assert "$v.free_bytes" in _function("event_mode_assert")


def test_a_camera_without_pictures_fails_by_name(strih):
    strih.dead.add("cam3")
    jxs = {"strih": _event(strih)["jxs"]}
    assert not event_assert.jxs_live_ok(jxs)
    assert "cam3" in event_assert.jxs_live_detail(jxs) and "cam2" not in event_assert.jxs_live_detail(jxs)


def test_a_camera_that_is_not_there_fails(strih):
    del strih.cameras["cam5"]
    jxs = {"strih": _event(strih)["jxs"]}
    assert not event_assert.jxs_live_ok(jxs) and "cam5" in event_assert.jxs_live_detail(jxs)


def test_a_camera_over_ndi_is_a_wrong_mapping(strih):
    strih.cameras["cam5"]["way"] = "ndi"
    assert _event(strih)["mismatches"] == ["cam5: ndi"]


@pytest.mark.parametrize("change,word", [
    (lambda v: v.status.update(health="bad", problems=["the card is gone"]), "the card is gone"),
    (lambda v: v.performance["seconds"].__setitem__(5, {"longestMs": 48.0, "missed": 2}), "2"),
])
def test_a_strih_in_trouble_fails_the_output_item(strih, change, word):
    change(strih)
    out = _event(strih)["output"]
    assert out["verdict"] == "FAIL" and word in " ".join(out["reasons"])


def test_a_picture_missed_minutes_ago_still_counts_and_an_old_one_does_not(strih):
    from datetime import datetime, timedelta, timezone
    now = datetime.now(timezone.utc)
    strih.performance.update(missed=1, missedAt=(now - timedelta(minutes=4)).isoformat())
    assert _event(strih)["output"]["verdict"] == "FAIL"
    strih.performance["missedAt"] = (now - timedelta(hours=2)).isoformat()
    assert _event(strih)["output"]["verdict"] == "PASS"


def test_a_recording_and_the_measuring_code_are_named(strih):
    strih.state["recording"]["active"] = True
    strih.state["cameraRecordings"] = {"cam2": {"active": True}}
    strih.state["measurementCode"] = True
    f = _event(strih)
    assert f["recordings"] == {"strih:record": True, "strih:record cam2": True}
    assert f["burns"] == {"strih:measurement-code": True}


def test_no_answer_fails_every_item(strih):
    strih.status["state"] = "off"
    f = _event(strih)
    assert f["output"]["verdict"] == "UNKNOWN" and f["free_bytes"] is None
    assert not event_assert.jxs_live_ok({"strih": f["jxs"]})
    assert not event_assert.burns_off_ok(f["burns"]) and not event_assert.no_recordings_ok(f["recordings"])
    assert not event_assert.ndi_mapping_ok(f["mismatches"])


def test_stop_ends_the_recordings_and_reads_it_back(strih):
    strih.state["recording"]["active"] = True
    strih.state["cameraRecordings"] = {"cam2": {"active": True}}
    r = _facts(strih, "stop-recordings")
    assert r.returncode == 0, r.stderr
    assert strih.posts == [("/api/v1/recording", {"active": False}), ("/api/v1/recording/cam2", {"active": False})]


def test_the_picture_check_of_test_mode(strih):
    assert _facts(strih, "picture", "--cameras", "cam2 cam3 cam5").returncode == 0
    strih.dead.add("cam2")
    r = _facts(strih, "picture", "--cameras", "cam2 cam3 cam5")
    assert r.returncode == 1 and "cam2" in r.stderr


def _sh(v, code):
    return subprocess.run(["bash", "-euo", "pipefail", "-c", f'. "{HELPER}"\n{code}'], capture_output=True, text=True,
                          env={**os.environ, "STRIH_VSWITCHER_PORT": str(v.port)})


def test_who_cuts_is_asked_of_the_box(strih):
    ask = 'strih_cutter_resolve 127.0.0.1 >&2; echo "$STRIH_CUTTER"; strih_vswitcher && echo yes || echo no'
    assert _sh(strih, ask).stdout.split() == ["vswitcher", "yes"]
    strih.status["state"] = "off"
    assert _sh(strih, ask).stdout.split() == ["obs", "no"]


def test_a_strih_that_does_not_answer_is_judged_as_an_obs(strih):
    r = _sh(strih, 'STRIH_VSWITCHER_PORT=9 strih_cutter_resolve 127.0.0.1 >&2; echo "$STRIH_CUTTER"')
    assert r.stdout.strip() == "obs" and r.returncode == 0


def _function(name):
    return RIG_MODE.split(f"\n{name}() {{\n", 1)[1].split("\n}\n", 1)[0]


@pytest.mark.parametrize("name", ["do_test", "do_event", "event_mode_assert"])
def test_every_way_into_the_script_asks_who_cuts(name):
    assert "strih_cutter_resolve" in _function(name)


@pytest.mark.parametrize("cutter,boxes", [("vswitcher", ["stream", "imag"]), ("obs", ["strih", "stream", "imag"])])
def test_the_burns_leave_the_strih_out(cutter, boxes):
    body = "obs_burn_targets() {\n" + _function("obs_burn_targets") + "\n}\n"
    code = f"""set -u; . "{HELPER}"; STRIH_CUTTER={cutter}
STRIH_IP=s STREAM_IP=t IMAG_IP=i STRIH_PROG_SOURCE=a STREAM_PROG_SOURCE=b IMAG_PROG_SOURCE=c
{body}obs_burn_targets | cut -d'|' -f3"""
    r = subprocess.run(["bash", "-c", code], capture_output=True, text=True)
    assert r.stdout.split() == boxes, r.stderr


@pytest.mark.parametrize("name", ["stop_stray_recordings", "enforce_strih_ndi_mapping", "resolve_and_burn_rendered_inputs",
                                  "verify_optical_qr_visible"])
def test_the_steps_that_drive_the_obs_of_the_strih_know_vswitcher(name):
    assert "strih_vswitcher" in _function(name)
