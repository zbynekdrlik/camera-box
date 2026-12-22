"""Issue 1575 -- the stream-output verdict in the EVENT contract (event_assert item `stream_output`) and in
the E2E `[0/8]` preflight, both read through scripts/lib/event-stream-output-facet.sh: one HTTP GET per
OBS box from its :8899 server, graded on dev1 by stream_output_verdict.py. No ssh, no OBS-WebSocket.
"""
import json
import os
import pathlib
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

REPO = pathlib.Path(__file__).resolve().parents[2]
SCRIPTS = REPO / "scripts"
LIB = SCRIPTS / "lib" / "event-stream-output-facet.sh"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import event_assert as ea  # noqa: E402

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from test_stream_output_verdict_1575 import NOW, _clean  # noqa: E402

PASS = {"verdict": "PASS", "scope": "box_only", "reasons": []}


# --- the contract item --------------------------------------------------------------------------------------

def test_the_item_is_the_last_of_the_fixed_order():
    assert ea.ITEM_ORDER[-1] == "stream_output" and "stream_output" in ea.ITEM_LABELS_SK


def test_both_boxes_pass():
    assert ea.stream_output_ok({"strih": PASS, "stream": dict(PASS, scope="end_to_end")}) is True
    assert ea.stream_output_detail({"strih": PASS, "stream": PASS}) == ""


def test_a_fail_or_unknown_box_fails_and_is_named():
    so = {"strih": PASS, "stream": {"verdict": "FAIL", "reasons": ["render: render lagged 2 frames", "gpu: x", "z"]}}
    assert ea.stream_output_ok(so) is False
    assert ea.stream_output_detail(so) == "stream: FAIL -- render: render lagged 2 frames; gpu: x"
    assert ea.stream_output_ok({"strih": PASS, "stream": {"verdict": "UNKNOWN"}}) is False


def test_an_absent_verdict_never_passes_the_contract():
    # the E2E's opt-in ABSENT (a server not redeployed yet) is NOT accepted before an event
    assert ea.stream_output_ok({"strih": PASS, "stream": {"verdict": "ABSENT"}}) is False


def test_unread_or_missing_boxes_fail_closed_1225():
    for facet in (None, {}, {"strih": PASS}, {"strih": PASS, "stream": None}, "x", []):
        assert ea.stream_output_ok(facet) is False, facet
        assert ea.stream_output_detail(facet), facet


def test_the_aggregate_names_the_item():
    results = ea.compute_item_results({"stream_output": {"strih": PASS, "stream": None}})
    assert results["stream_output"] is False
    assert "stream_output" in ea.aggregate(results)[1]


# --- the lib, run for real under the caller's strict mode ---------------------------------------------------

class _Serve:
    def __init__(self, routes):
        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                status, body = routes.get(self.path, (404, b""))
                self.send_response(status)
                self.end_headers()
                self.wfile.write(body)

        self.srv = HTTPServer(("127.0.0.1", 0), H)
        self.port = str(self.srv.server_address[1])
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()


def _window(**patch):
    p = _clean()
    p["now_epoch"] = NOW
    for k, v in patch.items():
        p[k] = v
    return json.dumps(p).encode()


def _lib(body, *args, port="9", settle="0"):
    script = 'set -euo pipefail\n. "$1"\nshift\n' + body
    env = dict(os.environ, EVENT_STREAM_OUTPUT_PORT=port, EVENT_STREAM_OUTPUT_TIMEOUT="20",
               EVENT_STREAM_OUTPUT_SETTLE_S=settle, EVENT_STREAM_OUTPUT_POLL_S="1")
    return subprocess.run(["bash", "-c", script, "harness", str(LIB), *args],
                          capture_output=True, text=True, timeout=60, env=env)


def test_the_lib_reads_each_box_over_http_into_one_json(tmp_path):
    # The verdict CLI re-grades with ITS clock: a window ending at NOW (long ago) reads stale. So serve a
    # window shifted to the real present.
    import time
    shift = time.time() - NOW
    p = _clean()
    for k in ("now_epoch", "collector_start_epoch", "run_start_epoch"):
        p[k] += shift
    for series in ("render", "mix", "gpu", "restreamer", "vlc"):
        for r in p[series]:
            r["t"] += shift
    for per in (p["inputs"], p["jxs"]):
        for rows in per.values():
            for r in rows:
                r["t"] += shift
    bad = json.loads(json.dumps(p))
    bad["render"][-1]["lagged"] = 5
    srv = _Serve({"/stream-output.json": (200, json.dumps(p).encode())})
    srv_bad = _Serve({"/stream-output.json": (200, json.dumps(bad).encode())})
    try:
        good = _lib('event_stream_output_json "$1" strih 127.0.0.1 gone 192.0.2.1\n', str(SCRIPTS), port=srv.port)
        fail = _lib('event_stream_output_json "$1" stream 127.0.0.1\n', str(SCRIPTS), port=srv_bad.port)
    finally:
        srv.close()
        srv_bad.close()
    assert good.returncode == 0 and fail.returncode == 0, good.stderr + fail.stderr
    out = json.loads(good.stdout.strip().splitlines()[-1])
    assert set(out) == {"strih", "gone"}, out
    assert out["strih"]["verdict"] == "PASS", out
    assert out["gone"]["verdict"] == "UNKNOWN", out
    assert json.loads(fail.stdout)["stream"]["verdict"] == "FAIL"
    assert ea.stream_output_ok({"strih": out["strih"], "stream": json.loads(fail.stdout)["stream"]}) is False
    assert ea.stream_output_ok({"strih": out["strih"], "stream": out["strih"]}) is True


def test_the_gate_fails_an_unreachable_box():
    dead = _lib('if event_stream_output_gate "$1" strih 192.0.2.1; then echo RC=0; else echo "RC=$?"; fi\n',
                str(SCRIPTS))
    assert "strih: stream output UNKNOWN" in dead.stdout and "RC=1" in dead.stdout, dead.stdout


class _Sequence:
    """A :8899 server whose window FILLS: the first N answers are a short window, then a full one."""

    def __init__(self, short, full, n_short):
        outer = self
        self.count = 0

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                outer.count += 1
                body = short if outer.count <= n_short else full
                self.send_response(200)
                self.end_headers()
                self.wfile.write(body)

        self.srv = HTTPServer(("127.0.0.1", 0), H)
        self.port = str(self.srv.server_address[1])
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()


def _present(p):
    """Shift a fixture window (ending at NOW) to the real present, so the CLI's own clock grades it."""
    import time
    shift = time.time() - NOW
    for k in ("now_epoch", "collector_start_epoch", "run_start_epoch"):
        p[k] += shift
    for series in ("render", "mix", "gpu", "restreamer", "vlc"):
        for r in p[series]:
            r["t"] += shift
    for per in (p["inputs"], p["jxs"]):
        for rows in per.values():
            for r in rows:
                r["t"] += shift
    return p


def test_the_gate_waits_while_the_window_fills_then_grades():
    full = _present(_clean())
    short = json.loads(json.dumps(full))
    short["collector_start_epoch"] = short["now_epoch"] - 30  # the server restarted 30 s ago
    srv = _Sequence(json.dumps(short).encode(), json.dumps(full).encode(), n_short=2)
    try:
        r = _lib('if event_stream_output_gate "$1" stream 127.0.0.1; then echo RC=0; else echo "RC=$?"; fi\n',
                 str(SCRIPTS), port=srv.port, settle="10")
    finally:
        srv.close()
    assert "RC=0" in r.stdout and r.stdout.count("still filling (UNKNOWN)") == 2, r.stdout
    assert srv.count == 3


def test_the_gate_wait_is_bounded_and_a_lasting_unknown_fails():
    short = _present(_clean())
    short["collector_start_epoch"] = short["now_epoch"] - 30
    srv = _Sequence(json.dumps(short).encode(), b"", n_short=10**6)
    try:
        r = _lib('if event_stream_output_gate "$1" stream 127.0.0.1; then echo RC=0; else echo "RC=$?"; fi\n',
                 str(SCRIPTS), port=srv.port, settle="3")
    finally:
        srv.close()
    assert "RC=1" in r.stdout and r.stdout.count("still filling") == 3 and srv.count == 4, r.stdout


def test_a_fail_is_final_without_waiting():
    bad = _present(_clean())
    bad["render"][-1]["lagged"] = 1
    srv = _Sequence(json.dumps(bad).encode(), b"", n_short=10**6)
    try:
        r = _lib('if event_stream_output_gate "$1" stream 127.0.0.1; then echo RC=0; else echo "RC=$?"; fi\n',
                 str(SCRIPTS), port=srv.port, settle="30")
    finally:
        srv.close()
    assert "RC=1" in r.stdout and "still filling" not in r.stdout and srv.count == 1, r.stdout


def test_the_lib_survives_a_missing_verdict_script_as_null():
    r = _lib('event_stream_output_json "$1" strih 127.0.0.1\n', "/nonexistent")
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout) == {"strih": None}


# --- the wiring -----------------------------------------------------------------------------------------------

def test_rig_mode_event_reads_the_facet_into_the_facts():
    s = (SCRIPTS / "rig-mode.sh").read_text()
    assert s.count('. "$RIG_MODE_DIR/lib/event-stream-output-facet.sh"') == 1
    call = 'so_json="$(event_stream_output_json "$here" strih "$STRIH_IP" stream "$STREAM_IP")"'
    assert s.count(call) == 1
    assert s.count('--argjson stream_output "$so_json"') == 1 and s.count("stream_output: $stream_output,") == 1
    # read after the JPEG XS facet and before the facts are assembled
    assert s.index('echo "    [jpeg-xs] $jxs_json"') < s.index(call) < s.index('--argjson stream_output "$so_json"')
    assert "ABSENT_OK" not in s  # the contract never accepts a server without the window


def test_the_e2e_preflight_runs_the_gate_before_the_dantesync_gate():
    s = (SCRIPTS / "recording-e2e.sh").read_text()
    assert s.count('. "$HERE/lib/event-stream-output-facet.sh"') == 1
    gate = 'event_stream_output_gate "$HERE" strih "$STRIH" stream "$STREAM" || exit 1'
    assert s.count(gate) == 1
    assert s.index('"$HERE/netcfg-rules.sh" --venue snv || echo "NETCFG-RULES-REPORT-ONLY') < s.index(gate) < s.index("DanteSync NTP+PTP precondition gate")
    assert s.index('. "$HERE/lib/event-stream-output-facet.sh"') < s.index(gate)


def test_the_lib_is_passive():
    text = LIB.read_text()
    code = "\n".join(ln for ln in text.splitlines() if not ln.lstrip().startswith("#"))
    for banned in ("ssh", "obs_phase2", "4455", "websocket"):
        assert banned not in code, banned


# --- issue 1565: free space on the recordings volume, from the same :8899 server ------------------------------

def test_the_free_space_facet_reads_both_boxes_and_an_unread_one_is_null():
    class Stats(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            body = b'{"total_bytes": 1, "file_count": 1, "oldest_mtime": 1.0, "free_bytes": 110107213824}'
            self.send_response(200 if self.path == "/record-dir-stats.json" else 404)
            self.end_headers()
            self.wfile.write(body if self.path == "/record-dir-stats.json" else b"")

        def log_message(self, *a):
            pass

    srv = HTTPServer(("127.0.0.1", 0), Stats)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        r = _lib('event_recording_space_json strih 127.0.0.1 gone 192.0.2.1\n', "-", port=srv.server_port)
    finally:
        srv.shutdown()
        srv.server_close()
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout) == {"strih": 110107213824, "gone": None}
