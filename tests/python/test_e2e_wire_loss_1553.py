"""Issue 1553 -- the E2E names what the OBS boxes' card, kernel and queues lost during the recording (report-only)."""
import http.server
import json
import subprocess
import sys
import threading
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))
import e2e_wire_loss as ewl  # noqa: E402

START, STOP = "17:50:59.507", "17:56:27.893"


def _stages(*events, since="2026-12-22T16:45:38+01:00", read_at="2026-12-22T18:13:00+01:00"):
    return {"nic": "rig0", "since": since, "read_at": read_at, "unread": [],
            "lost": {"card": 999, "kernel": 0, "queue": 0, "queue_video": 0}, "events": list(events)}


def _ev(at, **kw):
    return {"at": f"2026-12-22T{at}+01:00", **kw}


def test_only_the_losses_of_the_recording_count():
    r = ewl.judge(_stages(_ev("17:49:00", card=5), _ev("17:52:10", card=26, busy_pct=18),
                          _ev("17:56:36", queue=2), _ev("18:01:00", card=7)), START, STOP)
    assert r["lost"] == {"card": 26, "kernel": 0, "queue": 2} and len(r["events"]) == 2
    text = "\n".join(ewl.lines({"stream": r}))
    assert "network card 26" in text and "17:52:10" in text


def test_a_window_over_midnight():
    assert ewl.in_window("2026-12-23T00:01:00+01:00", "23:58:00.000", "00:03:00.000")
    assert not ewl.in_window("2026-12-22T23:50:00+01:00", "23:58:00.000", "00:03:00.000")


@pytest.mark.parametrize("stages,needle", [
    (None, "serves no loss counters"),
    (_stages(since="2026-12-22T17:53:00+01:00"), "inside or after the recording"),
    (_stages(read_at="2026-12-22T17:40:00+01:00"), "older than the recording"),
    (_stages(read_at=None), "carry no time"),
])
def test_what_was_not_measured_is_named_and_never_zero(stages, needle):
    r = ewl.judge(stages, START, STOP)
    assert needle in r["error"] and "lost" not in r
    assert "NOT READ" in ewl.lines({"strih": r})[0]


def test_the_cli_reads_the_boxes_and_adds_its_block_to_the_verdict(tmp_path):
    body = json.dumps({"loss_stages": _stages(_ev("17:52:10", card=3))}).encode()

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    for label, t in (("start", START), ("stop", STOP)):
        (tmp_path / f"jxs-link-continuity-stream-{label}.mark").write_text(f"a.txt\t1\t{t}\n")
    verdict = tmp_path / "v.json"
    verdict.write_text('{"overall_pass": true}')
    try:
        r = subprocess.run([sys.executable, str(REPO / "scripts/e2e_wire_loss.py"), "--dir", str(tmp_path),
                            "--box", "stream=127.0.0.1", "--box", "strih=127.0.0.1",
                            "--port", str(srv.server_address[1]), "--verdict-json", str(verdict)],
                           capture_output=True, text=True, timeout=60)
    finally:
        srv.shutdown()
        srv.server_close()
    v = json.loads(verdict.read_text())
    assert r.returncode == 0 and v["overall_pass"] is True
    assert v["wire_loss"]["stream"]["lost"]["card"] == 3
    assert "FileNotFoundError" in v["wire_loss"]["strih"]["error"]  # no marks: named, never 0


def test_the_link_gate_prints_it_and_never_takes_its_exit():
    lib = (REPO / "scripts/lib/jxs-link-continuity.sh").read_text()
    call = lib[lib.index("e2e_wire_loss.py"):][:400]
    assert '--box "strih=$strih" --box "stream=$stream"' in call and "|| true" in call
