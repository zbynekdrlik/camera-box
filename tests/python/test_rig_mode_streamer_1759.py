"""issue 1759: with streamer on the stream computer, TEST, EVENT and the event contract read streamer, not an OBS that is
switched off. The API is served by a real HTTP server here, with the documents of streamer's docs/API.md."""

import json
import os
import struct
import subprocess
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
sys.path.insert(0, str(SCRIPTS))

import event_assert  # noqa: E402
import streamer_rig_facts as F  # noqa: E402

RIG_MODE = (SCRIPTS / "rig-mode.sh").read_text()
HELPER = SCRIPTS / "lib" / "rig-mode-streamer.sh"
NOW_MS = 1_798_560_000_000


class Streamer:
    """What the stream computer answers. The strih's picture grows by 90 with every read unless it is gone."""

    def __init__(self):
        self.status = {"app": "streamer", "state": "on", "health": "ok", "problems": []}
        self.state = {"program": "pre", "preview": "pro", "alerts": [], "recording": {"on": False, "state": "off"},
                      "broadcast": {"on": False, "state": "off"}}
        self.inputs = {"sinceMs": 1, "picture": {"signal": "ok", "received": 100, "latencyMs": 893},
                       "sound": {"signal": "ok", "lost": 0}}
        self.outputs = {"sinceMs": 1, "pictures": {"made": 100, "leftOut": 0}, "recording": {"freeBytes": 150 * 10**9},
                        "ndi": {"signal": "ok"}, "dante": {"signal": "ok"}}
        self.gone = False
        self.refuses = False
        self.posts = []

    def get(self, path):
        if path == "/api/v1/inputs" and not self.gone:
            self.inputs["picture"]["received"] += 90
        return {"/api/status": self.status, "/api/v1/state": self.state, "/api/v1/inputs": self.inputs,
                "/api/v1/outputs": self.outputs}.get(path)


@pytest.fixture
def box():
    v = Streamer()

    class Handler(BaseHTTPRequestHandler):
        def _send(self, doc, code=200):
            body = json.dumps(doc).encode()
            self.send_response(503 if doc is None else code)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            self._send(v.get(self.path))

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            v.posts.append((self.path, body))
            if v.refuses:
                return self._send({"error": {"code": "people_only"}}, 403)
            what = self.path.rsplit("/", 1)[1]
            if "on" in body:
                v.state[what]["on"] = body["on"]
            else:
                if what == "program":
                    v.state["preview"] = v.state["program"]
                v.state[what] = body["source"]
            self._send({})

        def log_message(self, *_):
            pass

    srv = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    v.port = srv.server_port
    yield v
    srv.shutdown()


def _facts(v, now_ms=NOW_MS, qr=None):
    return F.event_facts(F.read(F.Api("127.0.0.1", v.port), 0), {"streamer PRO": []} if qr is None else qr, now_ms)


def _run(v, *args):
    return subprocess.run([sys.executable, str(SCRIPTS / "streamer_rig_facts.py"), *args, "--host", "127.0.0.1", "--port",
                           str(v.port), "--between", "0"], capture_output=True, text=True)


def test_a_streamer_that_is_ready_passes_every_item_of_the_contract(box):
    f = _facts(box)
    assert event_assert.jxs_live_ok({"stream": f["jxs"]})
    assert f["output"] == {"verdict": "PASS", "reasons": []}
    assert event_assert.no_recordings_ok(f["recordings"]) and event_assert.pixel_proof_ok(f["qr"])
    assert event_assert.latency_calibrated_ok(f["latency_ms"], "893")
    assert event_assert.recording_space_ok({"strih": 10**12, "stream": f["free_bytes"]})


def test_no_picture_of_the_strih_fails_by_name(box):
    box.gone = True
    jxs = {"stream": _facts(box)["jxs"]}
    assert not event_assert.jxs_live_ok(jxs) and "PGM" in event_assert.jxs_live_detail(jxs)
    r = _run(box, "picture")
    assert r.returncode == 1 and "no picture" in r.stderr


@pytest.mark.parametrize("change,word", [
    (lambda v: v.status.update(health="bad", problems=["the card is gone"]), "the card is gone"),
    (lambda v: v.state["alerts"].append({"code": "disk_low", "text": "Málo miesta"}), "Málo miesta"),
    (lambda v: v.inputs["sound"].update(signal="lost"), "sound"),
    (lambda v: v.outputs["dante"].update(signal="lost"), "dante"),
    (lambda v: v.outputs["pictures"].update(leftOut=1, leftOutAtMs=NOW_MS - 240_000), "240"),
])
def test_a_streamer_in_trouble_fails_the_output_item(box, change, word):
    change(box)
    out = _facts(box)["output"]
    assert out["verdict"] == "FAIL" and word in " ".join(out["reasons"])


def test_a_picture_left_out_long_ago_does_not_count(box):
    box.outputs["pictures"].update(leftOut=1, leftOutAtMs=NOW_MS - 3_600_000)
    assert _facts(box)["output"]["verdict"] == "PASS"


def test_no_answer_fails_every_item(box):
    box.status["state"] = "off"
    f = json.loads(_run(box, "event").stdout)
    assert f["output"]["verdict"] == "UNKNOWN" and f["free_bytes"] is None
    assert not event_assert.jxs_live_ok({"stream": f["jxs"]}) and not event_assert.no_recordings_ok(f["recordings"])
    assert not event_assert.pixel_proof_ok(f["qr"]) and not event_assert.latency_calibrated_ok(f["latency_ms"], 893)


def test_a_picture_that_cannot_be_read_is_no_clean_picture(box):
    """The fake box has no live view: the fact is "not checked"."""
    f = json.loads(_run(box, "event").stdout)
    assert f["qr"] == {"streamer": None} and not event_assert.pixel_proof_ok(f["qr"])
    assert f["output"]["verdict"] == "PASS"


def test_what_a_test_left_is_ended_and_what_people_have_is_named(box):
    box.state["broadcast"]["on"] = box.state["recording"]["on"] = True
    r = _run(box, "stop-recordings")
    assert r.returncode == 0, r.stderr
    assert box.posts == [("/api/v1/broadcast", {"on": False}), ("/api/v1/recording", {"on": False})]
    box.state["recording"]["on"] = box.refuses = True
    r = _run(box, "stop-recordings")
    assert r.returncode == 1 and "stream:record" in r.stderr


@pytest.mark.parametrize("program,preview,asked", [
    ("test", "pre", [("/api/v1/program", {"source": "pre", "kind": "cut"}), ("/api/v1/preview", {"source": "post"})]),
    ("post", "test", [("/api/v1/preview", {"source": "pre"})]),
    ("pre", "pro", []), ("pro", "pre", [])])
def test_the_test_picture_goes_off_the_air_and_out_of_the_preview(box, program, preview, asked):
    """Found on 2.1.2027: with its QR code it was still there the evening before a service."""
    box.state.update(program=program, preview=preview)
    r = _run(box, "stop-recordings")
    assert (r.returncode, box.posts) == (0, asked), r.stderr
    assert "test" not in (box.state["program"], box.state["preview"])


def test_a_test_picture_that_does_not_go_is_said(box):
    box.state.update(program="test", preview="pre")
    box.refuses = True
    r = _run(box, "stop-recordings")
    assert r.returncode == 1 and "TEST is still" in r.stderr


def _message(flags, stream, old_s=0.0):
    """A picture of the live view that was due OLD_S seconds before it was encoded (the head of wstack-view, format 1)."""
    encoded = 1_798_915_106_340_000_000
    return bytes([1, 1, flags, 1]) + bytes(12) + struct.pack("<qq", encoded - int(old_s * 1e9), encoded) + stream


@pytest.mark.parametrize("messages,wanted", [
    ([bytes([2, 1, 5]), _message(0, b"part"), _message(1, b"whole")], b"whole"),
    # seen on 2.1.2027: the first one was 17 s old, the last picture that somebody else had watched
    ([_message(1, b"old", 17), _message(0, b"+old", 16), _message(0, b"+now"), _message(0, b"+next")], b"old+old+now")])
def test_the_live_view_is_read_up_to_a_picture_of_now(monkeypatch, messages, wanted):
    left = list(messages)
    ws = type("Ws", (), {"recv": lambda _: left.pop(0), "close": lambda _: left.append("closed")})()
    monkeypatch.setitem(sys.modules, "websocket", type("M", (), {"create_connection": staticmethod(lambda *a, **k: ws)}))
    assert F.key_picture("h", 1, "/api/v1/view") == wanted and left[-1] == "closed"


def test_of_several_pictures_the_last_one_is_read():
    """A stream that begins with an old picture: only what it shows at its end counts."""
    way = "/api/v1/view/program"
    for first, last, seen in (("program", None, []), (None, "program", ["a code"])):
        with tempfile.TemporaryDirectory() as d:
            for n, put in enumerate((first, last)):
                Path(d, f"{n}.png").write_bytes(_picture(way, put))
            stream = subprocess.run(["ffmpeg", "-v", "error", "-i", f"{d}/%d.png", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-f", "h264", "-"],
                                    capture_output=True, check=True).stdout
        assert len(F.codes(stream, *F.VIEWS[way])["streamer program"]) == len(seen)


def _picture(way, put):
    """The live picture WAY with a QR code painted into its part PUT (None = without one), as an encoded picture."""
    import cv2
    import numpy as np
    import qrcode
    (width, height), parts = F.VIEWS[way]
    img = np.full((height, width, 3), 90, np.uint8)
    if put:
        x, y, _, h = parts[put]
        code = np.array(qrcode.make("P1798637190.348576.1798643000242419127.2950764658").convert("L"))
        side = h * 7 // 10
        code = cv2.resize(code, (side, side), interpolation=cv2.INTER_AREA)
        img[y + 10:y + 10 + side, x + 10:x + 10 + side] = code[:, :, None]
    return cv2.imencode(".png", img)[1].tobytes()


def test_the_pictures_are_those_of_the_pinned_streamer():
    """docs/API.md of streamer 1.1.0: what goes out is a picture of its own."""
    assert {way: size for way, (size, _) in F.VIEWS.items()} == {"/api/v1/view/program": (1920, 1080), "/api/v1/view": (1280, 900)}


@pytest.mark.parametrize("put", ["program", "preview", "PRO", None])
def test_a_code_is_found_in_the_part_that_shows_it(put, monkeypatch):
    monkeypatch.setattr(F, "key_picture", lambda host, port, way: _picture(way, put if put in F.VIEWS[way][1] else None))
    found = F.pictures("h", 1)
    assert set(found) == {"streamer program", "streamer preview", "streamer PRO"}
    assert [k for k, v in found.items() if v] == ([f"streamer {put}"] if put else [])
    assert event_assert.pixel_proof_ok(found) is (put is None)


def _sh(v, code):
    return subprocess.run(["bash", "-euo", "pipefail", "-c", f'. "{HELPER}"\n{code}'], capture_output=True, text=True,
                          env={**os.environ, "STREAMER_PORT": str(v.port)})


def test_who_makes_the_broadcast_is_asked_of_the_box(box):
    ask = 'stream_program_resolve 127.0.0.1 >&2; echo "$STREAM_PROGRAM"; stream_streamer && echo yes || echo no'
    assert _sh(box, ask).stdout.split() == ["streamer", "yes"]
    box.status["state"] = "off"
    assert _sh(box, ask).stdout.split() == ["obs", "no"]
    assert _sh(box, f"STREAMER_PORT=9; {ask}").stdout.split() == ["obs", "no"]


def _function(name):
    return RIG_MODE.split(f"\n{name}() {{\n", 1)[1].split("\n}\n", 1)[0]


@pytest.mark.parametrize("name", ["do_test", "do_event", "event_mode_assert"])
def test_every_way_into_the_script_asks_who_has_the_computer(name):
    assert "stream_program_resolve" in _function(name)


@pytest.mark.parametrize("program,boxes", [("streamer", ["strih", "imag"]), ("obs", ["strih", "stream", "imag"])])
def test_the_burns_leave_the_stream_out(program, boxes):
    body = "obs_burn_targets() {\n" + _function("obs_burn_targets") + "\n}\n"
    code = f"""set -u; . "{HELPER}"; strih_vswitcher() {{ false; }}; STREAM_PROGRAM={program}
STRIH_IP=s STREAM_IP=t IMAG_IP=i STRIH_PROG_SOURCE=a STREAM_PROG_SOURCE=b IMAG_PROG_SOURCE=c
{body}obs_burn_targets | cut -d'|' -f3"""
    r = subprocess.run(["bash", "-c", code], capture_output=True, text=True)
    assert r.stdout.split() == boxes, r.stderr


@pytest.mark.parametrize("name", ["stray_recording_targets", "stop_stray_recordings", "verify_stream_program_dev",
                                  "resolve_and_burn_rendered_inputs", "verify_optical_qr_visible", "verify_mbc_dante_transport",
                                  "verify_measurement_audio_arrives", "park_stream_program_dev"])
def test_the_steps_that_drive_the_obs_of_the_stream_know_streamer(name):
    assert "stream_streamer" in _function(name)


@pytest.mark.parametrize("fact", ["qr", "recordings", "latency_ms", "program", "jxs", "output", "free_bytes"])
def test_the_contract_takes_every_fact_from_streamer(fact):
    body = _function("event_mode_assert")
    assert "$str_json" in body and (f"$v.{fact}" in body or f"'.{fact}" in body)
