"""Issue 1575 -- the on-box stream-output collector (scripts/bundle_state_output.py) and its `:8899` route.

The collector reads only cheap local sources (the NEW lines of the newest OBS log, restreamer's local
status, the stream monitor's state file, a bounded nvidia-smi), keeps a sliding window in memory and
serves it with the verdict. No ssh, no OBS-WebSocket (pinned below), and it reports its own cost.
"""
import json
import os
import pathlib
import socket
import subprocess
import sys
import time
import urllib.request

_REPO = pathlib.Path(__file__).resolve().parents[2]
_SCRIPTS = _REPO / "scripts"
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))

import bundle_state_output as bso  # noqa: E402
import bundle_state_video as bsv  # noqa: E402

LOG_NAME = "2026-12-05 08-00-00.txt"
RENDER = "{t}: program-render-audit: render_fps={f} target_fps=60.00 avg_frame_ms=4.20 lagged={l} total=300 skipped={x}\n"
AUDIT = ("{t}: genlock-fifo audit 'JXS PGM src': received={r} consumed={r} underruns=0 holds=0 overruns=0 "
         "backward_steps=0 dropped_due={d} relocks={k} late_holds=6 locked=1 depth=2 latency_ms=41 (x)\n")
OTHER = ("{t}: genlock-fifo audit 'Zaloha kamera': received={r} consumed={r} underruns=0 holds=0 relocks=9 "
         "dropped_due=999 late_holds=0 locked=1 depth=2 (x)\n")
SRC = "{t}: [distroav] jxs-source 'JXS PGM src': fps=30.00 frames=150 lost_slices={s} concealed=0 undecodable=0\n"
MIX = "{t}: audio-telemetry #800 mix: frozen=0 mixed_late={m}\n"


def _epoch(hms):
    h, m, s = (int(x) for x in hms.split(":"))
    import datetime as dt
    return dt.datetime(2026, 12, 5, h, m, s).astimezone().timestamp()


def _ts(sec):
    """The in-log HH:MM:SS.mmm of 08:00:00 + SEC."""
    return time.strftime("%H:%M:%S", time.gmtime(8 * 3600 + sec)) + ".000"


def _write_log(d, lines, name=LOG_NAME):
    p = d / name
    with open(p, "a") as f:
        f.write("".join(lines))
    return p


def _session(d, start, end, lagged_at=None, relock_at=None, skipped_at=None):
    lines = []
    for sec in range(start, end, 5):
        t = _ts(sec)
        lines.append(RENDER.format(t=t, f="60.00", l=2 if sec == lagged_at else 0,
                                   x=4 if sec == skipped_at else 0))
        k = 3 if relock_at is not None and sec >= relock_at else 2
        lines.append(AUDIT.format(t=t, r=1000 + sec * 30, d=0, k=k))
        lines.append(OTHER.format(t=t, r=1000 + sec * 60))
        lines.append(SRC.format(t=t, s=0))
        if sec % 60 == 0:
            lines.append(MIX.format(t=t, m=3))
    return _write_log(d, lines)


def _vlc_file(d, now):
    """The stream monitor's state file, fresh: VLC waiting (nothing streamed), zero loss counters."""
    f = d / "strih-stream-monitor.json"
    f.write_text(json.dumps({"state": "waiting", "starts": 1, "updated_epoch_s": now, "vlc_stats": {}}))
    return str(f)


def _collector(d, now, gpu=None, restreamer=None, vlc_file=None, network=None):
    network = network or (lambda: {"ok": True, "iface": "rig0", "ifindex": 4, "carrier_changes": 2})
    gpu = gpu or (lambda: {"ok": True, "pstate": "P0", "clock_mhz": 1950, "clock_max_mhz": 3105, "util_pct": 40,
                           "reasons": []})
    restreamer = restreamer or (lambda url: {"ok": True, "connected": False, "arrival_gaps": 0,
                                             "source_ts_jumps": 0, "dropped_frames": 0})
    clock = {"now": now}
    vlc_file = _vlc_file(d, now) if vlc_file is None else vlc_file
    c = bso.OutputCollector("stream-snv", str(d), vlc_state_file=vlc_file, gpu_reader=gpu,
                            restreamer_reader=restreamer, network_reader=network, clock=lambda: clock["now"])
    c.started = now - 3600
    return c, clock


def test_the_role_comes_from_the_generated_node_list():
    assert bso.node_role("stream-snv") == "stream" and bso.node_role("strih-snv") == "strih"
    assert bso.node_role("dev1") is None


def test_a_clean_window_from_the_log_passes(tmp_path):
    _session(tmp_path, 0, 600)
    c, _ = _collector(tmp_path, _epoch("08:10:00"))
    c.sample()
    p = c.payload()
    assert p["verdict"]["verdict"] == "PASS", p["verdict"]
    # only the program inputs are kept: the 60->30 backup camera's structural drops never count
    assert set(p["inputs"]) == {"JXS PGM src"}
    assert len(p["render"]) >= 60 and p["collector"]["samples"] == 1


def test_an_unread_vlc_monitor_is_unknown_never_a_pass(tmp_path):
    _session(tmp_path, 0, 600)
    c, _ = _collector(tmp_path, _epoch("08:10:00"), vlc_file="")
    c.sample()
    v = c.payload()["verdict"]
    assert v["verdict"] == "UNKNOWN" and v["stages"]["vlc"]["status"] == "unknown", v


def test_a_lagged_render_in_the_window_fails(tmp_path):
    _session(tmp_path, 0, 600, lagged_at=450)
    c, _ = _collector(tmp_path, _epoch("08:10:00"))
    c.sample()
    assert "render lagged 2 frames" in c.payload()["verdict"]["stages"]["render"]["detail"]


def test_a_relock_of_the_program_input_fails(tmp_path):
    _session(tmp_path, 0, 600, relock_at=500)
    c, _ = _collector(tmp_path, _epoch("08:10:00"))
    c.sample()
    v = c.payload()["verdict"]
    assert v["verdict"] == "FAIL" and "relocks +1" in v["stages"]["program_input"]["detail"], v


NDI_OUT = ("{t}: [distroav] genlock-ndi-output audit 'stream': offered={o} sent={o} dropped={d} send_wait_ms=966.880 "
           "max_send_wait_ms=4.139 audio_sent=178082 audio_send_max_ms=0.740 audio_gap_max_ms=28.7 connections=1 (#874)\n")


def test_the_ndi_outputs_own_count_reaches_the_verdict_1553(tmp_path):
    _session(tmp_path, 0, 600)
    _write_log(tmp_path, [NDI_OUT.format(t=_ts(s), o=9000 + s * 30, d=0 if s < 500 else 2) for s in range(300, 600, 5)])
    c, _ = _collector(tmp_path, _epoch("08:10:00"))
    c.sample()
    p = c.payload()
    assert set(p["ndi_output"]) == {"stream"} and p["ndi_output"]["stream"][-1]["connections"] == 1
    assert p["verdict"]["verdict"] == "FAIL", p["verdict"]
    assert "'stream' dropped +2" in p["verdict"]["stages"]["ndi_output"]["detail"]


def test_only_new_lines_are_read_and_the_window_slides(tmp_path):
    _session(tmp_path, 0, 600, lagged_at=100)
    c, clock = _collector(tmp_path, _epoch("08:10:00"))
    c.sample()
    first = len(c.payload()["render"])
    _session(tmp_path, 600, 1200)
    clock["now"] = _epoch("08:20:00")
    c.sample()
    p = c.payload()
    assert p["verdict"]["stages"]["render"]["status"] == "ok"  # the 08:01:40 lag left the window
    assert all(r["t"] >= clock["now"] - bso.KEEP_S for r in p["render"])
    assert first <= len(p["render"]) <= 80


def test_a_new_log_is_a_new_run(tmp_path):
    _session(tmp_path, 0, 600, relock_at=0)
    c, clock = _collector(tmp_path, _epoch("08:10:00"))
    c.sample()
    newer = _write_log(tmp_path, [RENDER.format(t="08:10:05.000", f="60.00", l=0, x=0)], name="2026-12-05 08-10-02.txt")
    os.utime(newer, (time.time() + 5, time.time() + 5))
    clock["now"] = _epoch("08:10:10")
    c.sample()
    p = c.payload()
    assert p["inputs"] == {} and len(p["render"]) == 1
    assert p["run_id"] == "2026-12-05 08-10-02.txt" and p["run_start_epoch"] == _epoch("08:10:02")


def test_the_first_read_of_a_long_log_starts_at_the_tail(tmp_path, monkeypatch):
    monkeypatch.setattr(bso, "START_TAIL_BYTES", 4096)
    _session(tmp_path, 0, 3000)
    c = bso.OutputCollector("stream-snv", str(tmp_path), vlc_state_file="", gpu_reader=lambda: {"ok": False},
                            restreamer_reader=lambda u: {"ok": False}, clock=lambda: _epoch("08:50:00"))
    c.sample()
    rows = c.payload()["render"]
    assert rows and rows[0]["t"] > _epoch("08:45:00")  # nothing from the start of the session was read


def test_a_log_that_started_yesterday_is_dated_by_the_wall_clock(tmp_path):
    # read from a tail start, the clock never saw the midnight: the rows still land at "now"
    _write_log(tmp_path, [RENDER.format(t="00:05:00.000", f="60.00", l=0, x=0)], name="2026-12-04 22-00-00.txt")
    now = _epoch("00:05:05") + 0  # 5.12 00:05:05
    c = bso.OutputCollector("stream-snv", str(tmp_path), vlc_state_file="", gpu_reader=lambda: {"ok": False},
                            restreamer_reader=lambda u: {"ok": False}, clock=lambda: now)
    c.sample()
    assert abs(c.payload()["render"][0]["t"] - (now - 5)) < 1


def test_the_gpu_is_read_every_thirty_seconds_only(tmp_path):
    calls = []
    _session(tmp_path, 0, 60)
    c, clock = _collector(tmp_path, _epoch("08:01:00"), gpu=lambda: calls.append(1) or {"ok": False, "error": "x"})
    for step in range(6):
        clock["now"] = _epoch("08:01:00") + step * 10
        c.sample()
    assert len(calls) == 2


def test_a_strih_box_reads_no_consumer(tmp_path):
    _session(tmp_path, 0, 60)
    c = bso.OutputCollector("strih-snv", str(tmp_path), vlc_state_file="", gpu_reader=lambda: {"ok": False},
                            restreamer_reader=lambda u: (_ for _ in ()).throw(AssertionError("read")),
                            clock=lambda: _epoch("08:01:00"))
    c.sample()
    assert c.payload()["restreamer"] == []


def test_parse_gpu_csv_names_the_active_throttle_reasons():
    row = bso.parse_gpu_csv("P2, 780, 3105, 97, Active, Not Active, Not Active, Not Active, Not Active\n")
    assert row == {"ok": True, "pstate": "P2", "clock_mhz": 780, "clock_max_mhz": 3105, "util_pct": 97,
                   "reasons": ["sw_power_cap"]}
    # the old 8-column shape (no clocks.max.gr) is not read as a row
    assert bso.parse_gpu_csv("P2, 780, 97, Active, Not Active, Not Active, Not Active, Not Active\n")["ok"] is False
    assert bso.parse_gpu_csv("garbage")["ok"] is False
    assert bso.parse_gpu_csv("")["ok"] is False


def test_read_gpu_runs_a_bounded_niced_nvidia_smi(tmp_path, monkeypatch):
    fake = tmp_path / "nvidia-smi"
    fake.write_text("#!/bin/sh\necho 'P0, 1950, 3105, 40, Not Active, Not Active, Not Active, Not Active, Not Active'\n")
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}:{os.environ['PATH']}")
    seen = {}

    def run(cmd, **kw):
        seen["cmd"], seen["kw"] = cmd, kw
        return subprocess.run(cmd, **kw)

    row = bso.read_gpu(run=run)
    assert row["ok"] and row["pstate"] == "P0"
    assert seen["cmd"][:3] == ["nice", "-n", "19"] and seen["kw"]["timeout"] == bso.GPU_TIMEOUT_S
    assert "--query-gpu=pstate,clocks.gr,clocks.max.gr,utilization.gpu," in seen["cmd"][4], seen["cmd"]
    fake.write_text("#!/bin/sh\necho 'Failed to initialize NVML: Driver/library version mismatch'\nexit 18\n")
    row = bso.read_gpu()
    assert row["ok"] is False and "version mismatch" in row["error"]


def test_restreamer_status_live_shape():
    body = {"inpoint": {"state": "connected", "details": {"rtmp_connected": True, "ingest_gaps": {
        "arrival_gaps": 2, "arrival_gap_max_ms": 410, "arrival_gap_total_ms": 700, "source_ts_jumps": 1,
        "dropped_frames": 3, "frame_interval_us": 33333}}}}
    row = bso.parse_restreamer_status(body)
    assert row == {"ok": True, "connected": True, "arrival_gaps": 2, "source_ts_jumps": 1, "dropped_frames": 3,
                   "arrival_gap_max_ms": 410}
    assert bso.parse_restreamer_status({"inpoint": {}})["ok"] is False


def test_read_vlc_takes_the_monitors_counters_and_refuses_a_stale_file(tmp_path):
    f = tmp_path / "strih-stream-monitor.json"
    f.write_text(json.dumps({"state": "playing", "starts": 2, "updated_epoch_s": 1000.0,
                             "vlc_stats": {"lostpictures": 3}}))
    assert bso.read_vlc(str(f), 1010.0) == {"ok": True, "state": "playing", "starts": 2,
                                            "stats": {"lostpictures": 3}}
    assert "monitor not running" in bso.read_vlc(str(f), 1100.0)["error"]
    assert bso.read_vlc(str(tmp_path / "none.json"), 1.0)["ok"] is False


def test_a_failing_pass_never_kills_the_sampler(tmp_path, monkeypatch):
    import threading
    monkeypatch.setattr(bso, "SAMPLE_S", 0.01)
    c = bso.OutputCollector("stream-snv", str(tmp_path), vlc_state_file="", gpu_reader=lambda: 1 / 0,
                            restreamer_reader=lambda u: {"ok": False})
    stop = threading.Event()
    t = threading.Thread(target=c.run_forever, args=(stop,))
    t.start()
    time.sleep(0.2)
    stop.set()
    t.join(5)
    assert c.errors >= 1 and not t.is_alive()


def test_the_collector_is_passive_by_construction():
    """Owner rules (issue 1567 direction): no ssh, no OBS-WebSocket from the collector."""
    text = (_SCRIPTS / "bundle_state_output.py").read_text()
    code = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))
    body = code.split('"""', 2)[2]  # past the module doc
    for banned in ("obs_phase2", "websocket", "sshpass", "\"ssh\"", "'ssh'", "4455"):
        assert banned not in body, banned


def test_the_modules_are_in_both_deployed_file_lists():
    for name in ("bundle_state_output.py", "stream_output_verdict.py"):
        assert name in (_SCRIPTS / "lib" / "bundle-state-files.txt").read_text().split()
        assert name in (_SCRIPTS / "lib" / "bundle-state-files.sh").read_text()


def _free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def test_the_server_serves_the_window_from_memory(tmp_path):
    _session(tmp_path, 0, 60)
    stub = tmp_path / "bin"
    stub.mkdir()
    (stub / "nvidia-smi").write_text(f"#!{sys.executable}\nprint('P0, 1950, 3105, 40, Not Active, Not Active, "
                                     "Not Active, Not Active, Not Active')\n")
    (stub / "nvidia-smi").chmod(0o755)
    port = _free_port()
    env = dict(os.environ, PATH=str(stub), BUNDLE_STATE_NODE_NAME="stream-snv",
               BUNDLE_STATE_RESTREAMER_URL="http://192.0.2.1:9/api/v1/status", XDG_RUNTIME_DIR=str(tmp_path))
    proc = subprocess.Popen([sys.executable, str(_SCRIPTS / "bundle-state-server.py"), "--port", str(port),
                             "--obs-log-dir", str(tmp_path / "logs-none")],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env)
    try:
        body = None
        for _ in range(60):
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/stream-output.json", timeout=2) as r:
                    body = json.loads(r.read())
                if body["collector"]["samples"] >= 1:
                    break
            except OSError:
                pass
            time.sleep(0.2)
        assert body is not None and body["node"] == "stream-snv" and body["role"] == "stream"
        assert body["gpu"][0]["pstate"] == "P0"
        assert body["restreamer"][0]["ok"] is False
        # a collector up for seconds can never PASS: a window of minutes, never a 10 s read
        assert body["verdict"]["verdict"] in ("UNKNOWN", "FAIL")
        assert "sample_ms_max" in body["collector"]
    finally:
        proc.terminate()
        proc.wait(timeout=10)


def test_a_server_whose_collector_is_not_started_answers_503(tmp_path):
    """The route before main() set the collector: 503, which the CLI reads as UNKNOWN (never a pass)."""
    import importlib.util
    import threading
    from http.server import ThreadingHTTPServer
    from types import SimpleNamespace
    import urllib.error

    spec = importlib.util.spec_from_file_location("bss_1575", _SCRIPTS / "bundle-state-server.py")
    bss = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(bss)
    state = bss._State()
    assert state.output is None
    srv = ThreadingHTTPServer(("127.0.0.1", 0), bss.make_handler(SimpleNamespace(obs_log_dir=str(tmp_path)), state))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        url = f"http://127.0.0.1:{srv.server_address[1]}/stream-output.json"
        try:
            urllib.request.urlopen(url, timeout=5)
            code = 200
        except urllib.error.HTTPError as e:
            code = e.code
        cli = subprocess.run([sys.executable, str(_SCRIPTS / "stream_output_verdict.py"), "check", "--url", url],
                             capture_output=True, text=True, timeout=30)
    finally:
        srv.shutdown()
        srv.server_close()
    assert code == 503
    assert cli.returncode == 2 and json.loads(cli.stdout)["verdict"] == "UNKNOWN"


def test_the_log_cursor_reads_appended_lines_once(tmp_path):
    p = tmp_path / LOG_NAME
    p.write_text("a\nb")
    cur = bsv.LogCursor()
    assert cur.read(str(tmp_path)) == (True, ["a"])
    with open(p, "a") as f:
        f.write("c\nd\n")
    assert cur.read(str(tmp_path)) == (False, ["bc", "d"])
    assert cur.read(str(tmp_path)) == (False, [])


def _fake_pci(root, *devices):
    """A /sys tree with one PCI device per (vendor, class) pair."""
    for i, (vendor, cls) in enumerate(devices):
        d = root / "bus" / "pci" / "devices" / f"0000:0{i}:00.0"
        d.mkdir(parents=True)
        (d / "vendor").write_text(vendor + "\n")
        (d / "class").write_text(cls + "\n")
    return str(root)


def test_read_gpu_names_a_box_without_an_nvidia_gpu_absent(tmp_path, monkeypatch):
    """stream-pp, 7.12.2026: AMD only, no nvidia-smi. That is no GPU to grade, never an unread one."""
    monkeypatch.setenv("PATH", str(tmp_path / "empty-bin"))
    sysfs = _fake_pci(tmp_path / "amd", ("0x1002", "0x030000"), ("0x10de", "0x040300"))   # an NVIDIA audio fn only
    row = bso.read_gpu(sysfs=sysfs)
    assert row["ok"] is False and row.get("absent") is True, row


def test_read_gpu_without_nvidia_smi_on_an_nvidia_box_stays_an_error(tmp_path, monkeypatch):
    """A lost driver package on an NVIDIA box is a fault to see, never a quiet n/a."""
    monkeypatch.setenv("PATH", str(tmp_path / "empty-bin"))
    sysfs = _fake_pci(tmp_path / "nv", ("0x1002", "0x030000"), ("0x10de", "0x030000"))
    row = bso.read_gpu(sysfs=sysfs)
    assert row["ok"] is False and not row.get("absent") and "nvidia-smi not found" in row["error"], row


# -- issue 1553: the frames that never reached an encoder, and the network card ---------------------------


def test_the_skipped_frames_of_the_render_line_reach_the_verdict_1553(tmp_path):
    _session(tmp_path, 0, 600, skipped_at=450)
    c, _ = _collector(tmp_path, _epoch("08:10:00"))
    c.sample()
    v = c.payload()["verdict"]
    assert v["verdict"] == "FAIL" and "4 frames never reached an encoder" in v["stages"]["encoders"]["detail"], v


def test_a_render_line_of_an_older_obs_has_no_skipped_count_1553(tmp_path):
    _write_log(tmp_path, [RENDER.format(t="08:00:05.000", f="60.00", l=0, x=0).replace(" skipped=0", "")])
    c, _ = _collector(tmp_path, _epoch("08:01:00"))
    c.sample()
    row = c.series["render"][-1]
    assert row["lagged"] == 0 and row["skipped"] is None


def _net(d, route, ifindex="4", carrier="2"):
    (d / "proc" / "net").mkdir(parents=True, exist_ok=True)
    (d / "proc" / "net" / "route").write_text("Iface\tDestination\tGateway\n" + route)
    card = d / "sys" / "class" / "net" / "rig0"
    card.mkdir(parents=True, exist_ok=True)
    (card / "ifindex").write_text(ifindex + "\n")
    (card / "carrier_changes").write_text(carrier + "\n")
    return {"proc": str(d / "proc"), "sysfs": str(d / "sys")}


def test_the_network_card_is_the_one_of_the_default_route_1553(tmp_path):
    roots = _net(tmp_path, "rig0.70\t00074D0A\t00000000\nrig0\t00000000\t01084D0A\n")
    assert bso.read_network(**roots) == {"ok": True, "iface": "rig0", "ifindex": 4, "carrier_changes": 2}
    roots = _net(tmp_path, "rig0\t00084D0A\t00000000\n")
    assert bso.read_network(**roots) == {"ok": False, "error": "no default route"}
    assert bso.read_network(proc=str(tmp_path / "none"), sysfs="/x")["absent"] is True


def test_a_card_that_left_the_bus_is_in_the_verdict_and_in_the_status_1553(tmp_path):
    _session(tmp_path, 0, 600)
    card = {"ok": True, "iface": "rig0", "ifindex": 4, "carrier_changes": 2}
    c, clock = _collector(tmp_path, _epoch("08:09:00"), network=lambda: dict(card))
    c.sample()
    assert not any("ieťov" in p for p in c.status_document()["problems"])
    card["ifindex"] = 9
    clock["now"] = _epoch("08:09:50")
    c.sample()
    assert "came back 1x" in c.payload()["verdict"]["stages"]["network"]["detail"]
    doc = c.status_document()
    assert doc["health"] == "warn", doc
    assert "Sieťová karta rig0 sa odpojila od počítača a vrátila sa" in doc["problems"], doc
    clock["now"] = _epoch("08:09:50") + 700
    c.sample()
    assert not any("ieťov" in p for p in c.status_document()["problems"])
