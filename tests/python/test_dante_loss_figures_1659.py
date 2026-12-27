"""issue 1659: the rig test reads how much sound the devices on mbc and FOH lost while it recorded.

The answering device here is a real UDP socket that speaks dstack's version 1 layout.
"""
import json
import socket
import struct
import subprocess
import sys
import threading
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
sys.path.insert(0, str(SCRIPTS))
import dante_loss_figures as dl  # noqa: E402

ID = bytes.fromhex("00000a4d07200001")
OTHER = bytes.fromhex("00000a4d07200002")


def figures(**kw):
    return dict({k: 0 for k in dl.FIELDS}, run_start_unix_ms=5, rx_packets=1000, tx_packets=1000, engine=1, app=1,
                sequence=1) | kw


def reply(f, device_id=ID, version=1):
    body = struct.pack(">HBBI", version, f["engine"], f["app"], f["sequence"]) + b"".join(
        struct.pack(">Q", f[k]) for k in dl.FIELDS)
    return struct.pack(">HHHH", 0xFFFF, 32 + len(body), 1, 0) + device_id + b"Audinate" + bytes.fromhex(
        "072ad5ba00000000") + body


@pytest.fixture
def device():
    """A device that answers every request with `answers`, one datagram each."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind(("127.0.0.1", 0))
    s.settimeout(10)
    asked, answers = [], []

    def run():
        while True:
            try:
                data, who = s.recvfrom(100)
            except OSError:
                return
            if data == b"end":
                return
            asked.append(data)
            for a in answers:
                s.sendto(a, who)
    t = threading.Thread(target=run, daemon=True)
    t.start()
    yield s.getsockname()[1], asked, answers
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as q:
        q.sendto(b"end", s.getsockname())
    t.join(5)
    s.close()


def test_it_reads_the_asked_device_and_skips_its_neighbour(device):
    port, asked, answers = device
    answers += [reply(figures(rx_gaps=99), OTHER), reply(figures(rx_gaps=3, app_late=7))]
    got = dl.ask("localhost", ID, port=port)
    assert (got["rx_gaps"], got["app_late"], got["rx_packets"]) == (3, 7, 1000)
    assert asked[0] == bytes.fromhex("ffff002000010000" + "00" * 8 + "417564696e617465" + "0731d5bb00000000")


def test_a_silent_device_and_another_version_are_notes_not_numbers(device):
    port, _, answers = device
    assert "no answer" in dl.read(["a=127.0.0.1/" + ID.hex()], wait=0.2, port=port)["a"]["error"]
    answers.append(reply(figures(), version=2))
    assert "another version" in dl.read(["a=127.0.0.1/" + ID.hex()], wait=2, port=port)["a"]["error"]


def judge(**after):
    return dl.compare({"d": figures()}, {"d": figures(rx_packets=2000) | after})["devices"]["d"]


@pytest.mark.parametrize("key", dl.LOSSES)
def test_every_loss_fails(key):
    d = judge(**{key: 1})
    assert d["verdict"] == "FAIL" and key in d["reason"]


@pytest.mark.parametrize("after, why", [
    ({"run_start_unix_ms": 6}, "started again"), ({"rx_packets": 1000}, "received nothing"),
    ({"app_startup_missed": 1}, "Ableton started"), ({"app": 0}, "no counts"), ({"error": "no answer"}, "no answer"),
])
def test_what_proves_nothing_is_no_pass(after, why):
    d = judge(**after)
    assert d["verdict"] == "UNKNOWN" and why in d["reason"]


def test_a_clean_window_passes_and_a_loss_elsewhere_still_fails():
    clean, lost = figures(rx_packets=2000), figures(rx_packets=2000, app_missed=2)
    assert dl.compare({"a": figures()}, {"a": clean})["verdict"] == "PASS"
    assert dl.compare({"a": figures(), "b": figures()}, {"a": clean, "b": lost})["verdict"] == "FAIL"
    assert dl.compare({"a": figures(), "b": figures()}, {"a": clean})["verdict"] == "UNKNOWN"
    assert dl.compare({}, {})["verdict"] == "UNKNOWN"


def test_a_program_without_counts_of_its_own_is_judged_by_the_rest():
    """issue 1599: smixer hands dstack no app counts yet (smixer#46); only the device named for it may lack them."""
    def j(**after):
        return dl.compare({"d": figures(app=0)}, {"d": figures(app=0, rx_packets=2000) | after}, no_app=["d"])["devices"]["d"]
    d = j()
    assert d["verdict"] == "PASS" and "no counts" in d["reason"], "the report says what was not judged"
    assert j(rx_gaps=1)["verdict"] == "FAIL" and j(engine_missed=1)["verdict"] == "FAIL"
    assert j(app=1, app_missed=2)["verdict"] == "FAIL", "its counts are judged as soon as they come"
    assert j(rx_packets=1000)["verdict"] == "UNKNOWN"
    other = dl.compare({"e": figures(app=0)}, {"e": figures(app=0, rx_packets=2000)}, no_app=["d"])
    assert other["verdict"] == "UNKNOWN"


def test_the_verdict_file_keeps_its_other_blocks(tmp_path):
    (tmp_path / "a").write_text(json.dumps({"d": figures()}))
    (tmp_path / "b").write_text(json.dumps({"d": figures(rx_packets=2000)}))
    (tmp_path / "v").write_text('{"overall_pass": true}')

    def run(b):
        r = subprocess.run([sys.executable, str(SCRIPTS / "dante_loss_figures.py"), "compare", str(tmp_path / "a"),
                            str(b), "--verdict", str(tmp_path / "v"), "--no-app", "other"], capture_output=True, text=True, timeout=30)
        return r.returncode, json.loads((tmp_path / "v").read_text())
    rc, doc = run(tmp_path / "b")
    assert rc == 0 and doc["overall_pass"] and doc["dante_loss"]["pass"] and doc["dante_loss"]["gates_overall_pass"]
    rc, doc = run(tmp_path / "missing")
    assert rc == 1 and doc["dante_loss"]["pass"] is False


def test_the_report_says_it():
    import e2e_report_program_audio as rep
    red = {"dante_loss": {"verdict": "FAIL", "devices": {"mbc-snv": {"verdict": "FAIL", "reason": "app_late +2"},
                                                         "band-snv": {"verdict": "PASS", "reason": ""}}}}
    assert rep.blocks(red) and "mbc-snv: app_late +2" in rep.summary_label(red) and "band" not in rep.summary_label(red)
    green = {"dante_loss": {"verdict": "PASS", "devices": {"mbc-snv": {"verdict": "PASS", "reason": ""}}}}
    assert not rep.blocks(green) and rep.summary_label(green) is None and "nič sa nestratilo" in rep.section(green)
