"""issue 1761: the opening picture has no sound, so its silence is no fault of the broadcast.

One whole pass of the measurer over a clip that ffmpeg makes here, with a stream computer that really answers over HTTP
(streamer) or does not. The SyncNet run is a stand-in: it needs the GPU of dev2.
"""
import http.server
import json
import os
import subprocess
import sys
import threading
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
import avsync_program_scene as scene  # noqa: E402
import avsync_status  # noqa: E402


@pytest.mark.parametrize("db,shows,said", [
    (-91.0, "PRE", "PRE"), (-91.0, "post", "POST"), (-60.1, "pre", "PRE"),
    (-91.0, "PRO", None), (-91.0, "Development", None), (-91.0, None, None), (-91.0, "PREDICTION", None),
    (-12.0, "PRE", None), (None, "PRE", None)])   # a clip with sound is measured, an unreadable one stays a fault
def test_only_silence_under_the_opening_or_closing_picture_is_meant(db, shows, said):
    reason = scene.silence_meant(db, shows)
    assert (reason is None) if said is None else (said in reason and "sound" in reason)


class _State(http.server.BaseHTTPRequestHandler):
    program = "pre"

    def do_GET(self):  # noqa: N802
        body = json.dumps({"program": type(self).program}).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_a):
        pass


@pytest.fixture
def streamer():
    srv = http.server.HTTPServer(("127.0.0.1", 0), _State)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv.server_port
    srv.shutdown()


def _pass(tmp_path, port, sound):
    source = "sine=frequency=440" if sound else "anullsrc"
    clip = tmp_path / "made.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=s=64x36:r=25", "-f", "lavfi", "-i", source,
                    "-t", "31", "-c:v", "libx264", "-preset", "ultrafast", "-g", "25", "-c:a", "aac", str(clip)], check=True)
    ran = tmp_path / "ran"
    (tmp_path / "syncnet.py").write_text("open(%r, 'w').close()\nprint('[x] UNMEASURABLE window')\n" % str(ran))
    beat = tmp_path / "beat.txt"
    env = {"PATH": os.environ["PATH"], "HOME": str(tmp_path), "XDG_RUNTIME_DIR": str(tmp_path),
           "AVSYNC_VENUE_TABLE": "pp|stream-pp|127.0.0.1|stream", "AVSYNC_MEASURE_GRAB_URL": str(clip),
           "AVSYNC_MEASURE_FFMPEG": str(_ffmpeg(tmp_path)), "AVSYNC_MEASURE_HEARTBEAT": str(beat),
           "AVSYNC_MEASURE_FRESHNESS": str(ROOT / "scripts/avsync_freshness.py"), "AVSYNC_MEASURE_PYTHON": sys.executable,
           "AVSYNC_MEASURE_SCRIPT": str(tmp_path / "syncnet.py"),
           "AVSYNC_MEASURE_SCENE": str(ROOT / "scripts/avsync_program_scene.py"), "AVSYNC_SCENE_STREAMER_PORT": str(port),
           "AVSYNC_SCENE_OBS_PORT": "9"}
    r = subprocess.run(["bash", str(ROOT / "scripts/avsync-measure-dev2.sh"), "--venue", "pp"], env=env, capture_output=True,
                       text=True, timeout=90)
    assert r.returncode == 0, r.stderr
    epoch, _, status = beat.read_text().strip().partition("\t")
    return status, avsync_status.judge("pp", int(epoch), status, int(epoch) + 5)[0], ran.exists()


def _ffmpeg(tmp_path):
    """ffmpeg without `-rw_timeout`, which only a network source knows."""
    p = tmp_path / "ffmpeg-file"
    p.write_text('#!/bin/bash\na=()\nwhile [ $# -gt 0 ]; do if [ "$1" = -rw_timeout ]; then shift 2; else a+=("$1"); shift; fi; done\n'
                 'exec ffmpeg "${a[@]}"\n')
    p.chmod(0o755)
    return p


@pytest.mark.parametrize("program,sound,health,measured", [
    ("pre", False, "ok", False), ("pro", False, "bad", True), ("pre", True, "ok", True), (None, False, "bad", True)])
def test_a_whole_pass(tmp_path, streamer, program, sound, health, measured):
    _State.program = program
    port = 9 if program is None else streamer
    status, got, ran = _pass(tmp_path, port, sound)
    assert (got, ran) == (health, measured), status
    assert status.startswith("measured: " if measured else "no-signal: "), status
