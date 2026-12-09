"""Issue 1553 (the 8.12.2026 audit, row "GPU / stream-output gate"): a box whose :8899 server answers 404
on /stream-output.json has no live stream-output counter, so the stream output is unproven. Owner rule
(8.12.2026): a feature counts as working only with its live counter present, and a gate that FAILs when
it is missing. Since 1575's rollout both SNV boxes serve the route (audit: 200 on strih-snv + stream-snv),
so the E2E [0/8] opt-in NOTE is retired: a 404 is a FAIL, at once (no settle wait), everywhere.
"""
import json
import os
import pathlib
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

REPO = pathlib.Path(__file__).resolve().parents[2]
SCRIPTS = REPO / "scripts"
LIB = SCRIPTS / "lib" / "event-stream-output-facet.sh"


class _Serve404:
    def __init__(self):
        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                self.send_response(404)
                self.end_headers()

        self.srv = HTTPServer(("127.0.0.1", 0), H)
        self.port = str(self.srv.server_address[1])
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()


def test_the_cli_grades_a_404_fail_and_names_the_missing_counter():
    s = _Serve404()
    try:
        r = subprocess.run([sys.executable, str(SCRIPTS / "stream_output_verdict.py"), "check", "--url",
                            f"http://127.0.0.1:{s.port}/stream-output.json"],
                           capture_output=True, text=True, timeout=30)
    finally:
        s.close()
    v = json.loads(r.stdout)
    assert r.returncode == 1 and v["verdict"] == "FAIL" and v["pass"] is False, (r.stdout, r.stderr)
    assert "404" in v["reasons"][0] and "stream-output" in v["reasons"][0], v


def test_the_cli_has_no_absent_opt_in_any_more():
    r = subprocess.run([sys.executable, str(SCRIPTS / "stream_output_verdict.py"), "check", "--url",
                        "http://192.0.2.1:9/stream-output.json", "--absent-ok"],
                       capture_output=True, text=True, timeout=30)
    assert r.returncode == 2 and "unrecognized arguments: --absent-ok" in r.stderr, (r.stdout, r.stderr)


def test_the_e2e_gate_fails_a_404_box_at_once_never_a_note():
    srv = _Serve404()
    script = ('set -euo pipefail\n. "$1"\nshift\n'
              'if event_stream_output_gate "$1" strih 127.0.0.1 stream 127.0.0.1; then echo RC=0; '
              'else echo "RC=$?"; fi\n')
    # a long settle: a 404 read as UNKNOWN would re-read for 60 s; a FAIL is final at once
    env = dict(os.environ, EVENT_STREAM_OUTPUT_PORT=srv.port, EVENT_STREAM_OUTPUT_TIMEOUT="20",
               EVENT_STREAM_OUTPUT_SETTLE_S="60", EVENT_STREAM_OUTPUT_POLL_S="20")
    t0 = time.monotonic()
    try:
        r = subprocess.run(["bash", "-c", script, "harness", str(LIB), str(SCRIPTS)],
                           capture_output=True, text=True, timeout=120, env=env)
    finally:
        srv.close()
    took = time.monotonic() - t0
    assert "RC=1" in r.stdout, (r.stdout, r.stderr)
    assert "strih: stream output FAIL" in r.stdout and "stream: stream output FAIL" in r.stdout, r.stdout
    assert "NOTE" not in r.stdout and "ABSENT" not in r.stdout, r.stdout
    assert "re-read" not in r.stdout and took < 15, (took, r.stdout)


def test_the_lib_carries_no_absent_opt_in():
    s = LIB.read_text()
    assert "ABSENT_OK" not in s and "absent-ok" not in s and "ABSENT*" not in s
