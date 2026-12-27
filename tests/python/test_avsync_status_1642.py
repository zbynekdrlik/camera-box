"""Issue 1642: the lip-sync measurement of dev2 answers GET /api/status (rig-service contract 2)."""
import json
import os
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
import avsync_status as st  # noqa: E402

NOW = 1_797_764_300
MACHINE = {"name": "dev2", "addresses": ["10.77.9.12"]}
CLIP = "measured: db=-4.6 [2026-12-20 11:56:22] AV offset {} fr ({} ms) conf {} :: text"


def _doc(tmp_path, **lines):
    for venue, line in lines.items():
        (tmp_path / f"avsync-watchdog-heartbeat-{venue}.txt").write_text(line + "\n")
    return st.document(str(tmp_path), list(lines) or ["snv"], "1.8.43", "7-1", MACHINE, NOW)


@pytest.mark.parametrize("age,status,health,word", [
    (60, "no-signal: grab failed: ffmpeg rc=251 (relay/stream down)", "ok", None),
    (60, CLIP.format("+0", "+0", "6.4"), "ok", None),
    (60, CLIP.format("-1", "-40", "5.6"), "bad", "Zvuk mešká za obrazom o 40 ms"),
    (60, CLIP.format("+2", "+80", "5.6"), "bad", "Obraz mešká za zvukom o 80 ms"),
    (60, CLIP.format("+2", "+80", "3.1"), "ok", None),  # no reliable face lock: never judged
    (60, "measured: db=-2.0 [x] UNMEASURABLE window (best confidence 0.0 < 4.0)", "ok", None),
    (60, "measured: db=-91.0 [x] UNMEASURABLE window (best confidence 0.0 < 4.0)", "bad", "nemá zvuk"),
    (60, "measured: db=-4.0 TIMEOUT: killed", "bad", "zaseklo"),
    (1200, "no-signal: grab failed", "warn", "nebeží už 20 min"),
    (-60, "no-signal: grab failed", "warn", "nebeží"),
])
def test_one_venue(tmp_path, age, status, health, word):
    d = _doc(tmp_path, snv=f"{NOW - age}\t{status}")
    assert d["health"] == health
    assert (d["problems"] == []) if word is None else (word in d["problems"][0] and d["problems"][0].startswith("SNV: "))


def test_the_worst_venue_wins_and_each_keeps_its_own_reading(tmp_path):
    d = _doc(tmp_path, snv=f"{NOW - 30}\t" + CLIP.format("-1", "-40", "5.6"), pp=f"{NOW - 9000}\tno-signal: x")
    assert d["health"] == "bad" and len(d["problems"]) == 2
    assert d["venues"]["snv"] == {"health": "bad", "problems": [d["problems"][0]], "epoch": NOW - 30, "age_s": 30, "offset_ms": -40, "confidence": 5.6,
                                  "last": CLIP.format("-1", "-40", "5.6")}
    assert d["venues"]["pp"]["age_s"] == 9000
    assert (d["venues"]["pp"]["health"], d["venues"]["pp"]["problems"]) == ("warn", [d["problems"][1]])


def test_a_venue_without_a_fault_says_ok_itself(tmp_path):
    d = _doc(tmp_path, snv=f"{NOW - 30}\tno-signal: x", pp=f"{NOW - 9000}\tno-signal: x")
    assert (d["venues"]["snv"]["health"], d["venues"]["snv"]["problems"]) == ("ok", [])


def test_a_measurement_that_never_ran_is_named(tmp_path):
    d = _doc(tmp_path)
    assert d["health"] == "warn" and "nikdy nebežalo" in d["problems"][0]


def test_the_rows_are_yesterdays_and_todays_log_of_that_venue_only(tmp_path):
    day = lambda t: time.strftime("%Y-%m-%d", time.localtime(t))
    for venue, t, text in (("snv", NOW - 2 * 86400, "old\n"), ("snv", NOW - 86400, "1\ta\n"), ("snv", NOW, "2\tb\n"),
                           ("pp", NOW, "3\tc\n")):
        (tmp_path / f"measurements-{venue}-{day(t)}.tsv").write_text(text)
    assert st.day_rows(str(tmp_path), "snv", NOW) == b"1\ta\n2\tb\n"
    assert st.day_rows(str(tmp_path / "none"), "snv", NOW) == b""


def test_the_answer_over_http_is_contract_2():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), st.make_handler(lambda: st.document(
        "/nonexistent", ["snv"], "1.8.43", "7-1", MACHINE, NOW), ["snv"], lambda venue: f"1\t{venue}\n".encode()))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_port}"
    try:
        d = json.load(urllib.request.urlopen(base + "/api/status", timeout=5))
        assert {k: d[k] for k in ("app", "version", "contract", "machine", "state", "switchable")} == {
            "app": "lipsync", "version": "1.8.43", "contract": 2, "machine": MACHINE, "state": "on",
            "switchable": False}
        assert urllib.request.urlopen(base + "/rows/snv", timeout=5).read() == b"1\tsnv\n"
        for path in ("/other", "/rows/pp", "/rows/../snv", "/rows/"):
            with pytest.raises(urllib.error.HTTPError):
                urllib.request.urlopen(base + path, timeout=5)
    finally:
        srv.shutdown()


def test_the_installer_ships_the_server_with_everything_it_imports(tmp_path):
    """Exactly the installer's PY_FILES, alone in a directory, can start the server."""
    line = next(ln for ln in (ROOT / "scripts/avsync-dev2-install.sh").read_text().splitlines()
                if ln.startswith("PY_FILES=("))
    names = line[len("PY_FILES=("):-1].split()
    assert "avsync_status.py" in names
    for n in names:
        (tmp_path / n).write_bytes((ROOT / "scripts" / n).read_bytes())
    r = subprocess.run([sys.executable, "-B", "avsync_status.py", "--help"], cwd=tmp_path, capture_output=True,
                       text=True, env={**os.environ, "PYTHONPATH": ""})
    assert r.returncode == 0, r.stderr


def test_the_installer_renders_the_unit():
    r = subprocess.run(["bash", "-c", ". scripts/avsync-dev2-install.sh; avsync_status_unit"], cwd=ROOT,
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    line = next(ln for ln in r.stdout.splitlines() if ln.startswith("ExecStart="))
    assert "@" not in line and "--venue snv" in line and "--venue pp" in line
    assert "--machine-name dev2" in line and "--machine-address 10.77.9.12" in line and "--version " in line
