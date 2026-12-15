"""Issue 1589 (owner 11.12.2026): the JPEG XS quality of each link on `:8899/video-connections.json`.

Owner, verbatim: "chcem v dcontroloeri vidiet aka kvalita tecie v jpegxs streame". The OBS box's
follower already reads every `jxs-source` / `jxs-output` 5 s window line for the loss counters; each
JPEG XS connection now also carries the NEWEST window's quality: `bpp`, `fps`, the receiver cap an
input reports (`bpp_cap`, from its `listening on UDP` / `max bpp A -> B` line, 0 = no limit), the
program output's `bpp_auto` and `encode_ms_avg` / `encode_ms_max`, and a readable `quality_detail`
with its `quality_health` / `quality_problems` for the map.

The window and start lines below are copied from strih-snv's live OBS log of 11.12.2026 (obs fork
v0.4.82, ABI 9), so the parse is graded against what the deployed build writes.
"""
import datetime as dt
import os
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
sys.path.insert(0, str(REPO / "scripts"))
import bundle_state_video as bsv

LOG = "2026-12-11 09-54-24.txt"
# cam3: the camera strih-snv declares over JPEG XS in BOTH rig layouts (issue 1569); the follower lists only
# declared inputs, so a camera one layout leaves off this strih reads as no connection at all.
LISTEN = ("09:54:25.885: [distroav] jxs-source 'JXS cam3 src': listening on UDP 7003 (camera 3, 0 = the "
          "first heard; max bpp 4, 0 = no limit; receive buffer 33554432 bytes) -- JPEG XS on the genlock "
          "FIFO, the receiver report back to the sender (ABI 9) (issue 1387)\n")
SRC = ("{t}: [distroav] jxs-source 'JXS cam3 src': fps={fps} frames={frames} lost_slices={l} concealed={c} "
       "undecodable={u} reopens=0 decoder_reopens=0 bpp={bpp} reports=5 report_errors=0 dropped_unread=0 "
       "foreign=0 foreign_sender=0 camera=3 link_mbps=2500 jumbo_dgrams=0 probes=0 hold_ms=800 "
       "max_missing_dgrams=0 asked_datagrams=0 asked_slices=0 asked_again=0 recovered=0 too_late=0 "
       "requests_sent=0 frames_skipped=0 decoder_opens=0 fec_repaired=0 (issue 1387)\n")
OUT = ("{t}: [distroav] jxs-output 'camera-box JPEG XS program': fps={fps} frames={frames} dropped_busy={d} "
       "offered=151 taken=151 not_taken=0 refused=0 stamp_dup=0 encode_ms_avg/max={avg}/{mx} "
       "first_slice_ms_avg=0.62 copy_ms_avg/max=1.59/3.87 bpp={bpp} auto={auto} reports=5 report_age_s=0.4 "
       "send_errors=0 encode_errors=0 pace_mbps=557 wire_ms_avg/max=28.15/34.50 pace_src=frame-spread "
       "rx_link_mbps=2500 tx_link_mbps=10000 path=clean cong_pct=100 queue_ms=0.0 fec_sent=20536 "
       "fec_repaired=0 resend_requests=0 resent=0 resend_missed=0 resend_capped=0 resend_fails=0 "
       "pace_credit_sends=6537 pace_restarts=139 pace_late_us_max=1956.8 pace_train_bytes_max=54854 "
       "datagram=1472 jumbo=off jumbo_ups=0 jumbo_downs=0 jumbo_down=- probes=0/0 (issue 1387)\n")
CAP_STEP = ("{t}: [distroav] jxs-source 'JXS cam3 src': max bpp 4 -> {to} (0 = no limit), sent in the next "
            "report (issue 1387)\n")


def _src(t, fps="30.03", frames=151, l=0, c=0, u=0, bpp="4.00"):
    return SRC.format(t=t, fps=fps, frames=frames, l=l, c=c, u=u, bpp=bpp)


def _out(t, fps="30.02", frames=151, d=0, avg="28.58", mx="34.65", bpp=6, auto="on"):
    return OUT.format(t=t, fps=fps, frames=frames, d=d, avg=avg, mx=mx, bpp=bpp, auto=auto)


def _follow(tmp_path, text, node="strih-snv"):
    p = tmp_path / LOG
    p.write_text(text)
    t = time.time()
    os.utime(p, (t, t))
    f = bsv.VideoFollower(node)
    f.update(str(tmp_path))
    return f


def _at(hms):
    h, m, s = (int(x) for x in hms.split(":"))
    return dt.datetime(2026, 12, 11, h, m, s).astimezone()


def _conn(snap, name):
    c = [x for x in snap["connections"] if x["sink_input"] == name]
    assert len(c) == 1, snap
    return c[0]


def test_an_input_carries_its_newest_window_and_its_receiver_cap(tmp_path):
    f = _follow(tmp_path, LISTEN + _src("19:12:02.911", bpp="5.00") + _src("19:12:07.911"))
    c = _conn(f.snapshot(now=_at("19:12:10")), "JXS cam3 src")
    assert (c["bpp"], c["fps"], c["bpp_cap"]) == (4.0, 30.03, 4), c
    assert c["quality_at"].startswith("2026-12-11T19:12:07.911"), c
    assert c["quality_detail"] == "4 bpp (cap 4) · 30.0 fps · lost 0/5 s", c
    assert (c["quality_health"], c["quality_problems"]) == ("ok", []), c
    assert "bpp_auto" not in c and "encode_ms_avg" not in c
    # The start line still opens the connection where it did before (issue 1540's counters_since).
    assert c["counters_since"].startswith("2026-12-11T09:54:25.885"), c
    assert c["jxs_frames"] == 302 and c["slices_lost"] == 0


def test_a_cap_change_is_followed_and_0_reads_no_cap(tmp_path):
    f = _follow(tmp_path, LISTEN + CAP_STEP.format(t="10:00:00.000", to=6) + _src("10:00:05.000", bpp="6.00"))
    c = _conn(f.snapshot(now=_at("10:00:06")), "JXS cam3 src")
    assert c["bpp_cap"] == 6 and c["quality_detail"].startswith("6 bpp (cap 6) · "), c
    f = _follow(tmp_path, LISTEN + CAP_STEP.format(t="10:00:00.000", to=0) + _src("10:00:05.000", bpp="7.50"))
    c = _conn(f.snapshot(now=_at("10:00:06")), "JXS cam3 src")
    assert c["bpp_cap"] == 0 and c["quality_detail"].startswith("7.5 bpp (no cap) · "), c


def test_an_input_seen_without_its_start_line_has_no_cap_field(tmp_path):
    f = _follow(tmp_path, _src("10:00:05.000"))
    c = _conn(f.snapshot(now=_at("10:00:06")), "JXS cam3 src")
    assert "bpp_cap" not in c and c["quality_detail"].startswith("4 bpp · 30.0 fps"), c


def test_the_program_output_carries_bpp_auto_and_the_encode_time(tmp_path):
    f = _follow(tmp_path, _out("19:12:05.480", bpp=8) + _out("19:12:10.479"))
    o = _conn(f.snapshot(now=_at("19:12:12")), "camera-box JPEG XS program")
    assert (o["bpp"], o["fps"], o["bpp_auto"]) == (6, 30.02, True), o
    assert (o["encode_ms_avg"], o["encode_ms_max"]) == (28.58, 34.65), o
    assert o["quality_detail"] == "6 bpp (auto) · 30.0 fps · encode 28.6/34.6 ms · dropped 0/5 s", o
    assert o["quality_health"] == "ok" and "bpp_cap" not in o
    f = _follow(tmp_path, _out("19:12:10.479", auto="off", bpp=8))
    o = _conn(f.snapshot(now=_at("19:12:12")), "camera-box JPEG XS program")
    assert o["bpp_auto"] is False and o["quality_detail"].startswith("8 bpp (fixed) · "), o


def test_a_window_with_loss_or_low_fps_warns_and_names_it(tmp_path):
    f = _follow(tmp_path, LISTEN + _src("10:00:05.000", l=2, c=1, u=1))
    c = _conn(f.snapshot(now=_at("10:00:06")), "JXS cam3 src")
    assert c["quality_health"] == "warn" and c["quality_detail"].endswith("lost 4/5 s"), c
    assert c["quality_problems"] == ["4 slices lost in the last 5 s window"], c
    f = _follow(tmp_path, LISTEN + _src("10:00:05.000", fps="25.00", frames=125))
    c = _conn(f.snapshot(now=_at("10:00:06")), "JXS cam3 src")
    assert c["quality_health"] == "warn" and c["quality_problems"] == ["25.0 fps, below 27"], c
    f = _follow(tmp_path, _out("10:00:05.000", d=3))
    o = _conn(f.snapshot(now=_at("10:00:06")), "camera-box JPEG XS program")
    assert o["quality_health"] == "warn" and o["quality_problems"] == ["3 frames dropped in the last 5 s window"], o


def test_no_frames_or_a_stale_window_is_bad(tmp_path):
    f = _follow(tmp_path, LISTEN + _src("10:00:05.000", fps="0.00", frames=0, bpp="0.00"))
    c = _conn(f.snapshot(now=_at("10:00:06")), "JXS cam3 src")
    assert c["quality_health"] == "bad" and c["quality_problems"] == ["no frames in the last 5 s window"], c
    f = _follow(tmp_path, LISTEN + _src("10:00:05.000"))
    c = _conn(f.snapshot(now=_at("10:00:40")), "JXS cam3 src")
    assert c["quality_health"] == "bad" and c["quality_problems"] == ["no window line for 35 s"], c
    f = _follow(tmp_path, LISTEN)
    c = _conn(f.snapshot(now=_at("10:00:40")), "JXS cam3 src")
    assert c["quality_health"] == "bad" and c["quality_problems"] == ["no window line yet"], c
    assert "bpp" not in c and c["quality_detail"] == "no window yet (cap 4)", c


def test_a_long_log_is_read_from_its_tail_and_the_cap_from_its_head(tmp_path):
    """Owner rule 1.11.2026: never a whole-log read on a broadcast box. strih-snv's log was 256 MB on
    11.12.; the follower used to read it whole at the server's start. It now starts at the log's tail
    (like the issue-1575 output collector) and reads only the head's start lines for the inputs' cap."""
    filler = "".join(f"09:55:{i % 60:02d}.000: [obs] filler line {i:06d} of the session\n" for i in range(800))
    text = LISTEN + _src("09:54:30.000", l=5) + filler + _src("19:12:02.911") + _src("19:12:07.911")
    (tmp_path / LOG).write_text(text)
    written = _at("19:12:08").timestamp()      # the tail's date comes from when the log was last written
    os.utime(tmp_path / LOG, (written, written))
    f = bsv.VideoFollower("strih-snv", start_tail_bytes=2 * len(_src("x")), head_bytes=len(LISTEN) + 200)
    f.update(str(tmp_path))
    c = _conn(f.snapshot(now=_at("19:12:10")), "JXS cam3 src")
    assert c["bpp_cap"] == 4, c                          # from the head's start line
    assert c["slices_lost"] == 0 and c["jxs_frames"] == 151, c   # the head's window is not summed
    assert c["counters_since"].startswith("2026-12-11T19:12:07.911"), c   # counting began at the tail
    names = [x["sink_input"] for x in f.snapshot(now=_at("19:12:10"))["connections"]]
    assert names == ["JXS cam3 src"], names


def test_the_server_follower_starts_bounded_by_default():
    f = bsv.VideoFollower("strih-snv")
    assert f.cursor.start_tail_bytes == bsv.VIDEO_START_TAIL_BYTES <= 4 * 1024 * 1024
    assert f.head_bytes == bsv.VIDEO_HEAD_BYTES <= 2 * 1024 * 1024


def test_ndi_and_dante_connections_carry_no_quality_fields(tmp_path):
    aud = ("10:00:05.000: genlock-fifo audit 'NDI cam4': received=150 consumed=10 underruns=0 holds=0 "
           "relocks=0 dropped_due=0 late_holds=0 locked=1 depth=2 latency_ms=41 (x)\n")
    dan = "10:00:05.000: dante-input status: clock=media rx_packets=10 rx_loss=0 rx_gaps=0 rx_holes=0 (x)\n"
    f = _follow(tmp_path, aud + dan)
    for c in f.snapshot(now=_at("10:00:06"))["connections"]:
        assert not any(k.startswith("quality") or k in ("bpp", "fps") for k in c), c
