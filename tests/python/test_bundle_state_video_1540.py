"""Issue 1540 slice 1: the per-connection video counters of one OBS box (`:8899/video-connections.json`).

The follower reads only the new bytes of the newest OBS log on each call, keeps cumulative genlock /
dante counters as their newest value, sums the per-5-s JPEG XS windows, starts over on a new log
file, and moves a connection's `counters_since` when its cumulative counter goes backwards.
"""
import datetime as _dt
import json
import os
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
sys.path.insert(0, str(REPO / "scripts"))
import pytest

import bundle_state_video as bsv

AUD = ("{t}: genlock-fifo audit 'JXS cam3 src': received={r} consumed=10 underruns={u} holds=0 relocks=0 "
       "dropped_due=2 late_holds=0 locked=1 depth=2 latency_ms=41 (x)\n")
SRC = ("{t}: [distroav] jxs-source 'JXS cam3 src': fps=30.00 frames=150 lost_slices={l} concealed={c} "
       "undecodable=0 decoder_opens=1 camera=3 link_mbps=10000 (issue 1387)\n")
OUT = ("{t}: [distroav] jxs-output 'camera-box JPEG XS program': fps=30.00 frames=150 dropped_busy={d} "
       "offered=150 taken=150 encode_ms_avg/max=28.18/34.43 (issue 1387)\n")
DAN = "{t}: dante-input status: clock=media rx_packets={p} rx_loss=0 rx_gaps=0 rx_holes={h} underruns=0 (x)\n"


def _log(d, name="2026-11-21 02-43-11.txt"):
    p = d / name
    p.write_text("")
    return p


def _dir(d, name):
    (d / name).mkdir()
    return d / name


def _append(p, text):
    with open(p, "a") as f:
        f.write(text)
    t = time.time() + len(text)
    os.utime(p, (t, t))


def _conn(snap, name):
    c = [x for x in snap["connections"] if x["sink_input"] == name]
    assert len(c) == 1, snap
    return c[0]


def test_counters_accumulate_across_reads(tmp_path):
    p = _log(tmp_path)
    f = bsv.VideoFollower("strih-snv")
    _append(p, AUD.format(t="02:44:00.000", r=150, u=0) + SRC.format(t="02:44:00.100", l=2, c=1)
            + OUT.format(t="02:44:00.200", d=3) + DAN.format(t="02:44:00.300", p=1000, h=0))
    f.update(str(tmp_path))
    _append(p, AUD.format(t="02:44:05.000", r=300, u=1) + SRC.format(t="02:44:05.100", l=0, c=0)
            + OUT.format(t="02:44:05.200", d=0) + DAN.format(t="02:44:05.300", p=2000, h=64))
    f.update(str(tmp_path))
    s = f.snapshot()
    assert s["schema"] == 1 and s["node"] == "strih-snv" and s["kind"] == "obs"
    assert s["run_id"] == "2026-11-21 02-43-11.txt" and s["run_start"].startswith("2026-11-21T02:43:11")
    c = _conn(s, "JXS cam3 src")
    assert c["source"] == "cam3" and c["kind"] == "jxs" and c["direction"] == "in"
    assert c["frames_received"] == 300 and c["frames_duplicated"] == 1 and c["latency_ms"] == 41
    assert c["slices_lost"] == 2 and c["slices_concealed"] == 1 and c["jxs_frames"] == 300
    assert c["counters_since"].startswith("2026-11-21T02:44:00")
    o = _conn(s, "camera-box JPEG XS program")
    assert o["direction"] == "out" and o["jxs_dropped_busy"] == 3 and o["jxs_frames"] == 300
    dn = _conn(s, "dante-input")
    assert dn["kind"] == "dante" and dn["rx_packets"] == 2000 and dn["rx_holes"] == 64
    assert "frames_duplicated" not in dn
    json.dumps(s)


def test_a_partial_last_line_waits_for_its_newline(tmp_path):
    p = _log(tmp_path)
    f = bsv.VideoFollower("x")
    line = OUT.format(t="02:44:00.200", d=5)
    _append(p, line[:40])
    f.update(str(tmp_path))
    assert f.snapshot()["connections"] == []
    _append(p, line[40:])
    f.update(str(tmp_path))
    assert _conn(f.snapshot(), "camera-box JPEG XS program")["jxs_dropped_busy"] == 5


def test_a_new_log_file_is_a_new_run(tmp_path):
    p = _log(tmp_path)
    f = bsv.VideoFollower("x")
    _append(p, OUT.format(t="02:44:00.200", d=5))
    f.update(str(tmp_path))
    q = _log(tmp_path, "2026-11-21 03-10-00.txt")
    _append(q, OUT.format(t="03:10:05.000", d=1))
    f.update(str(tmp_path))
    s = f.snapshot()
    assert s["run_id"] == "2026-11-21 03-10-00.txt"
    assert _conn(s, "camera-box JPEG XS program")["jxs_dropped_busy"] == 1


def test_a_source_restart_moves_counters_since(tmp_path):
    p = _log(tmp_path)
    f = bsv.VideoFollower("x")
    _append(p, AUD.format(t="02:44:00.000", r=900, u=0) + AUD.format(t="02:44:05.000", r=30, u=0))
    f.update(str(tmp_path))
    c = _conn(f.snapshot(), "JXS cam3 src")
    assert c["frames_received"] == 30 and c["counters_since"].startswith("2026-11-21T02:44:05")


def test_midnight_rolls_the_date(tmp_path):
    p = _log(tmp_path, "2026-11-21 23-59-00.txt")
    f = bsv.VideoFollower("x")
    _append(p, AUD.format(t="23:59:58.000", r=10, u=0) + AUD.format(t="00:00:03.000", r=5, u=0))
    f.update(str(tmp_path))
    assert _conn(f.snapshot(), "JXS cam3 src")["counters_since"].startswith("2026-11-22T00:00:03")


def test_garbage_lines_are_skipped_and_no_log_is_empty(tmp_path):
    f = bsv.VideoFollower("x")
    f.update(str(tmp_path))
    s = f.snapshot()
    assert s["connections"] == [] and s["run_id"] is None
    p = _log(tmp_path)
    _append(p, "02:44:00.000: jxs-output 'x': nonsense\n\xff\xfe broken\n")
    f.update(str(tmp_path))
    assert f.snapshot()["connections"] == []


def _free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def test_the_server_serves_the_route(tmp_path):
    p = _log(tmp_path)
    _append(p, OUT.format(t="02:44:00.200", d=2))
    port = _free_port()
    proc = subprocess.Popen([sys.executable, str(REPO / "scripts" / "bundle-state-server.py"), "--port", str(port),
                             "--obs-log-dir", str(tmp_path)],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        body = None
        for _ in range(50):
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/video-connections.json", timeout=2) as r:
                    body = json.loads(r.read())
                break
            except OSError:
                time.sleep(0.2)
        assert body is not None
        assert body["schema"] == 1
        assert _conn(body, "camera-box JPEG XS program")["jxs_dropped_busy"] == 2
    finally:
        proc.terminate()
        proc.wait(timeout=10)


def test_the_module_is_in_both_deployed_file_lists():
    assert "bundle_state_video.py" in (REPO / "scripts" / "lib" / "bundle-state-files.txt").read_text().split()
    assert "bundle_state_video.py" in (REPO / "scripts" / "lib" / "bundle-state-files.sh").read_text()


def test_a_camera_input_of_the_other_venue_is_not_reported_1569(tmp_path):
    """Owner 6.12.2026: strih-snv keeps the joint rig's JPEG XS inputs of the PP cameras (ready for the
    next joint event), but the map must show only this venue's cameras. A `JXS camN src` whose camN is
    not a node of this box's venue is left out; this venue's camera and non-camera inputs stay.
    The generated node table follows the committed rig layout (issue 1569): in `separate` cam1 is a
    Poprad camera, in `joint` strih-snv has cam1 and cam2 is on no strih."""
    from rig_layout_tree_1569 import committed_layout
    separate = committed_layout() == "separate"
    foreign = "cam1" if separate else "cam2"
    p = _log(tmp_path)
    _append(p, SRC.format(t="08:00:00.000", l=0, c=0))
    _append(p, SRC.replace("cam3", foreign).format(t="08:00:00.000", l=0, c=0))
    _append(p, AUD.replace("JXS cam3 src", "CG-obs").format(t="08:00:00.000", r=10, u=0))
    f = bsv.VideoFollower("strih-snv")
    f.update(str(tmp_path))
    names = sorted(c["sink_input"] for c in f.snapshot()["connections"])
    assert names == ["CG-obs", "JXS cam3 src"], names
    if separate:
        g = bsv.VideoFollower("strih-pp")
        g.update(str(tmp_path))
        names = sorted(c["sink_input"] for c in g.snapshot()["connections"])
        assert names == ["CG-obs", "JXS cam1 src"], names


def test_the_program_input_names_the_venue_strih_as_its_source_1569(tmp_path):
    """dcontroller 6.12.2026: the stream box's `JXS PGM src` carries camera=100 (the program id),
    which the map drew as a node "cam100". Its source is the venue's strih, the box that sends it."""
    p = _log(tmp_path)
    _append(p, SRC.replace("JXS cam3 src", "JXS PGM src").replace("camera=3", "camera=100")
            .format(t="08:00:00.000", l=0, c=0))
    for stream, strih in (("stream-snv", "strih-snv"), ("stream-pp", "strih-pp")):
        f = bsv.VideoFollower(stream)
        f.update(str(tmp_path))
        assert _conn(f.snapshot(), "JXS PGM src")["source"] == strih


@pytest.mark.parametrize("last,days", [("02:00:05", 1), ("00:00:03", 1), ("02:00:05", 2), ("23:59:58", 0)])
def test_a_server_started_on_a_log_of_an_earlier_day_dates_its_tail_by_the_file(tmp_path, last, days):
    # issue 1600: the tail start never sees the midnight the log crossed before it, so every window was dated a
    # day back and dcontroller's map showed healthy cameras as bad ("no window line for 86400 s")
    end = _dt.datetime(2026, 12, 14) + _dt.timedelta(days=days, hours=int(last[:2]), minutes=int(last[3:5]),
                                                     seconds=int(last[6:]))
    log = tmp_path / "2026-12-14 18-00-00.txt"
    rows = [f"{(end - _dt.timedelta(seconds=5 * n)):%H:%M:%S}.000: [distroav] jxs-source 'JXS cam5 src': "
            "frames=150 lost_slices=0 concealed=0 undecodable=0 camera=5 fps=30.0 bpp=8.0" for n in range(9, -1, -1)]
    log.write_text("18:00:00.000: start\n" * 400 + "\n".join(rows) + "\n")
    os.utime(log, (end.timestamp() + 1, end.timestamp() + 1))
    f = bsv.VideoFollower("strih-snv", start_tail_bytes=sum(len(r) + 1 for r in rows) + 5, head_bytes=100)
    f.update(str(tmp_path))
    conn = [c for c in f.snapshot(end.astimezone() + _dt.timedelta(seconds=2))["connections"]][0]
    assert conn["quality_health"] == "ok", conn
    assert conn["quality_at"] == end.astimezone().isoformat(timespec="milliseconds"), conn


# issue 1553 (owner 16.12.2026: "ako to ze stale nevidim nikde v dcontroloeri info, ze sa tie framy pokusal resend
# zachranit"): the link publishes what the OBS log says about its resends. Lines as read on stream-pp / strih-pp.
RESEND_SRC = ("{t}: [distroav] jxs-source 'JXS PGM src': fps=29.96 frames=150 lost_slices=0 concealed=0 undecodable=0 "
              "camera=100 hold_ms=70 max_missing_dgrams=142 asked_datagrams=142 asked_slices=13 asked_again=0 "
              "recovered=140 too_late=1 requests_sent=2 fec_repaired=0 (issue 1387)\n")
RESEND_OUT = ("{t}: [distroav] jxs-output 'camera-box JPEG XS program': fps=30.00 frames=150 dropped_busy=0 "
              "resend_requests={r} resent={s} resend_missed={m} resend_capped={c} resend_fails=0 (issue 1387)\n")


def _resend_snap(tmp_path, *lines):
    p = _log(tmp_path)
    f = bsv.VideoFollower("stream-pp")
    _append(p, "".join(lines))
    f.update(str(tmp_path))
    return f.snapshot()


def test_a_link_publishes_its_resends(tmp_path):
    s = _resend_snap(tmp_path, RESEND_SRC.format(t="19:04:20.647"), RESEND_SRC.format(t="19:04:25.647"),
                     RESEND_OUT.format(t="19:04:20.706", r=2, s=142, m=0, c=0),
                     RESEND_OUT.format(t="19:04:25.706", r=1, s=8, m=3, c=4))
    src, out = _conn(s, "JXS PGM src"), _conn(s, "camera-box JPEG XS program")
    assert {k: src[k] for k in ("resend_hold_ms", "jxs_asked_datagrams", "jxs_asked_slices", "jxs_recovered",
                                "jxs_too_late", "jxs_requests_sent")} == {
        "resend_hold_ms": 70, "jxs_asked_datagrams": 284, "jxs_asked_slices": 26, "jxs_recovered": 280,
        "jxs_too_late": 2, "jxs_requests_sent": 4}
    assert {k: out[k] for k in ("jxs_resend_requests", "jxs_resent", "jxs_resend_missed", "jxs_resend_capped")} == {
        "jxs_resend_requests": 3, "jxs_resent": 150, "jxs_resend_missed": 3, "jxs_resend_capped": 4}


def test_a_link_publishes_the_pictures_of_which_nothing_came(tmp_path):
    """Owner 17.12.2026: lost on receiving or not processed in time? `dropped_unread` is the second, `frames_skipped` the
    first for a whole picture (stream-pp 08:41:15: 5 and 8 in one window while the card counted 33 packets)."""
    line = RESEND_SRC.replace("requests_sent=2", "requests_sent=10 frames_skipped=5").replace("camera=100", "dropped_unread=8 camera=100")
    c = _conn(_resend_snap(tmp_path, line.format(t="08:41:15.899"), line.format(t="08:41:20.899")), "JXS PGM src")
    assert (c["jxs_frames_skipped"], c["jxs_dropped_unread"]) == (10, 16), c
    old = _conn(_resend_snap(_dir(tmp_path, "old"), RESEND_SRC.format(t="08:41:15.899")), "JXS PGM src")
    assert "jxs_frames_skipped" not in old, old


def test_a_link_whose_log_names_no_resend_publishes_none(tmp_path):
    """An older build's window, or a sender with the resend off (`-`): the keys are absent, never a false 0."""
    s = _resend_snap(tmp_path, SRC.format(t="19:04:20.647", l=0, c=0).replace("cam3 src", "PGM src"),
                     RESEND_OUT.format(t="19:04:20.706", r="-", s="-", m="-", c="-"))
    assert len(s["connections"]) == 2
    for c in s["connections"]:
        assert not [k for k in c if "resen" in k or "asked" in k or "recovered" in k or "too_late" in k], c


# Issue 1671: an NDI input names the machine that sends it, from DistroAV's receiver start line.
RCV = ("08:43:57.283: [distroav] 'Started Receiver Thread for OBS source: '{i}' and NDI Source Name: "
       "{n}'\n")
NDI = "{t}: genlock-fifo audit '{i}': received={r} consumed=10 underruns=0 latency_ms=3 (x)\n"


def test_an_ndi_input_names_its_sender_1671(tmp_path):
    p = _log(tmp_path, "2026-12-25 08-43-56.txt")
    f = bsv.VideoFollower("strih-snv")
    _append(p, RCV.format(i="CG-obs", n="RESOLUME-SNV (SP-program)")
            + RCV.format(i="PGM", n="STRIH-SNV (2ME PGM)") + NDI.format(t="08:44:02.000", i="CG-obs", r=150))
    f.update(str(tmp_path))
    snap = f.snapshot()
    c = _conn(snap, "CG-obs")
    assert (c["kind"], c["source"], c["label"]) == ("ndi", "resolume-snv", "RESOLUME-SNV (SP-program)")
    assert [x["sink_input"] for x in snap["connections"]] == ["CG-obs"], "a start line opens no record"
    # the input is set to another sender, then to none: the last known one stays
    _append(p, RCV.format(i="CG-obs", n="STRIH-SNV (2ME PGM)"))
    f.update(str(tmp_path))
    assert _conn(f.snapshot(), "CG-obs")["source"] == "strih-snv"
    _append(p, RCV.format(i="CG-obs", n=""))
    f.update(str(tmp_path))
    assert _conn(f.snapshot(), "CG-obs")["source"] == "strih-snv"


def test_the_sender_is_read_from_the_head_of_a_long_log_1671(tmp_path):
    p = _log(tmp_path, "2026-12-25 08-43-56.txt")
    head = RCV.format(i="Zaloha kamera", n="STRIH-SNV (2ME PGM)")
    tail = NDI.format(t="09:10:00.000", i="Zaloha kamera", r=150)
    _append(p, head + "09:00:00.000: filler\n" * 200 + tail)
    f = bsv.VideoFollower("stream-snv", start_tail_bytes=len(tail) + 40, head_bytes=len(head) + 30)
    f.update(str(tmp_path))
    assert _conn(f.snapshot(), "Zaloha kamera")["source"] == "strih-snv"
