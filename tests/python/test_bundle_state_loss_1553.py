"""Issue 1553 (owner 17.12.2026: "musi byt jasne ci sa stratili framy lebo sa nestihli spracovat alebo sa nestihli prijat"):
the box says WHERE it lost received data, with the time: the network card, the kernel, or the queue the program reads."""
import importlib.util
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
spec = importlib.util.spec_from_file_location("bundle_state_loss", ROOT / "scripts" / "bundle_state_loss.py")
bsl = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bsl)

ROUTE = "Iface\tDestination\tGateway\nrig0.70\t00074D0A\t00000000\nrig0\t00000000\t01084D0A\n"
SNMP = "Udp: InDatagrams NoPorts InErrors OutDatagrams RcvbufErrors SndbufErrors\nUdp: 100 0 7 5 {q} 0\n"
UDP = ("  sl  local_address rem_address   st tx_queue rx_queue tr tm->when retrnsmt   uid  timeout inode ref pointer drops\n"
       "  10: 00000000:1BBC 00000000:0000 07 00000000:00000000 00:00000000 00000000  1000        0 1 2 0 {v}\n"
       "  11: 00000000:759C 00000000:0000 07 00000000:00000000 00:00000000 00000000  1000        0 1 2 0 5\n")
SOFT = "00063a22 {a:08x} 00000012 0\n111d1e5f 00000000 000001b2 0\n"


def _proc(tmp_path, q=0, v=0, a=0):
    n = tmp_path / "net"
    n.mkdir(exist_ok=True)
    (n / "route").write_text(ROUTE)
    (n / "snmp").write_text(SNMP.format(q=q))
    (n / "udp").write_text(UDP.format(v=v))
    (n / "softnet_stat").write_text(SOFT.format(a=a))
    return str(tmp_path)


def _stages(tmp_path, card):
    return bsl.LossStages(proc=_proc(tmp_path), card=lambda nic: card["n"] if nic == "rig0" else None, log=card["log"].append)


def test_each_place_is_counted_apart_with_its_time(tmp_path):
    card = {"n": 1000, "log": []}
    s = _stages(tmp_path, card)
    s.sample("2026-12-17T08:00:00+01:00")
    assert s.snapshot()["events"] == [] and s.snapshot()["lost"] == {"card": 0, "kernel": 0, "queue": 0, "queue_video": 0}
    card["n"] = 1227
    s.sample("2026-12-17T08:00:10+01:00")
    _proc(tmp_path, q=60, v=50, a=3)
    s.sample("2026-12-17T08:00:20+01:00")
    got = s.snapshot()
    assert got["lost"] == {"card": 227, "kernel": 3, "queue": 60, "queue_video": 50}
    assert got["events"] == [{"at": "2026-12-17T08:00:10+01:00", "card": 227},
                             {"at": "2026-12-17T08:00:20+01:00", "kernel": 3, "queue": 60, "queue_video": 50}]
    assert got["since"] == "2026-12-17T08:00:00+01:00" and got["nic"] == "rig0" and got["read_at"] == "2026-12-17T08:00:20+01:00"
    assert len(card["log"]) == 2 and "card +227" in card["log"][0]
    json.dumps(got)


def test_a_number_that_cannot_be_read_is_unknown_never_zero(tmp_path):
    s = bsl.LossStages(proc=_proc(tmp_path), card=lambda nic: None, log=lambda m: None)
    s.sample("t0"), s.sample("t1")
    assert s.snapshot()["lost"]["card"] is None
    (tmp_path / "net" / "snmp").unlink()
    s.sample("t2")
    assert s.snapshot()["lost"]["queue"] == 0, "the total read so far stays, a failed read adds nothing"
    assert s.snapshot()["unread"] == ["card", "queue"]


def test_a_restarted_program_or_driver_starts_its_counter_over(tmp_path):
    card = {"n": 500, "log": []}
    s = _stages(tmp_path, card)
    _proc(tmp_path, v=40)
    s.sample("t0")
    card["n"] = 3
    _proc(tmp_path, v=2)
    s.sample("t1")
    assert s.snapshot()["lost"] == {"card": 3, "kernel": 0, "queue": 0, "queue_video": 2}


def test_the_event_list_is_bounded(tmp_path):
    card = {"n": 0, "log": []}
    s = _stages(tmp_path, card)
    s.sample("t")
    for i in range(500):
        card["n"] += 1
        s.sample(f"t{i}")
    assert len(s.snapshot()["events"]) == bsl.KEEP_EVENTS and s.snapshot()["lost"]["card"] == 500


def test_the_card_counter_names_of_our_cards():
    assert bsl.card_lost({"rx_missed": 5, "rx_packets": 9}) == 5
    assert bsl.card_lost({"InDroppedDma": 7, "InUCast": 1}) == 7
    assert bsl.card_lost({"rx_missed_errors": 2, "rx_no_dma_resources": 3}) == 5
    assert bsl.card_lost({"rx_packets": 9}) is None


def test_the_server_ships_starts_and_serves_it():
    assert "bundle_state_loss.py" in (ROOT / "scripts/lib/bundle-state-files.txt").read_text().split()
    src = (ROOT / "scripts/bundle-state-server.py").read_text()
    assert "bundle_state_loss.start(" in src and '"loss_stages"' in src


def _procs(tmp_path, ticks, idle):
    (tmp_path / "stat").write_text(f"cpu  {sum(ticks.values())} 0 0 {idle} 0 0 0 0 0 0\ncpu0 1 0 0 1 0 0 0 0 0 0\n")
    for i, (name, n) in enumerate(ticks.items(), 100):
        d = tmp_path / str(i)
        d.mkdir(exist_ok=True)
        (d / "stat").write_text(f"{i} ({name}) S 1 1 1 0 -1 0 0 0 0 0 {n} 0 0 0 20 0 1 0 5 0 0\n")


def test_an_event_names_the_load_and_the_programs_behind_it(tmp_path):
    """The service of 16.12.2026 left no record of what loaded the PC, so "why on Wednesday and not on Sunday" had no answer."""
    card = {"n": 0, "log": []}
    s = _stages(tmp_path, card)
    _procs(tmp_path, {"obs": 1000, "chrome (gpu)": 500, "vlc": 10}, idle=4000)
    s.sample("t0")
    card["n"] = 9
    _procs(tmp_path, {"obs": 1400, "chrome (gpu)": 700, "vlc": 11}, idle=4399)
    s.sample("t1")
    e = s.snapshot()["events"][0]
    assert e["busy_pct"] == 60 and e["top"] == ["obs 40", "chrome (gpu) 20"], e
    assert "busy 60 %" in card["log"][0] and "obs 40" in card["log"][0]


def test_a_box_without_the_process_files_still_counts(tmp_path):
    card = {"n": 0, "log": []}
    s = _stages(tmp_path, card)
    s.sample("t0")
    card["n"] = 9
    s.sample("t1")
    assert s.snapshot()["events"] == [{"at": "t1", "card": 9}]
