"""Issue 1575 -- the PURE stream-output zero-loss verdict (scripts/stream_output_verdict.py).

Owner 6.12.2026: on 5.12 the stream output stuttered ~18 min (render lagged 1831 frames, `JXS PGM src`
relocked 174x / dropped 1920, the GPU capped at 780 MHz) while every check read the input side clean.
The verdict grades a sliding WINDOW of minutes per stage and goes red the moment any stage shows a lost
or late frame or an audio hole; an unread stage or a short window is UNKNOWN, never a pass.
"""
import json
import pathlib
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

_SCRIPTS = pathlib.Path(__file__).resolve().parents[2] / "scripts"
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))

import stream_output_verdict as sov  # noqa: E402

NOW = 1_800_000_000.0


def _series(n, step, **fields):
    """N rows ending at NOW, STEP seconds apart; a callable field value gets the row index."""
    return [dict(t=NOW - (n - 1 - i) * step, **{k: (v(i) if callable(v) else v) for k, v in fields.items()})
            for i in range(n)]


def _clean(role="stream", streaming=False):
    """A window that passes every stage: 300 s of collector, the OBS run started long ago."""
    p = {"schema": 1, "node": f"{role}-snv", "role": role, "now_epoch": NOW, "window_s": 300.0,
         "collector_start_epoch": NOW - 3600, "run_start_epoch": NOW - 7200,
         "render": _series(60, 5, render_fps=60.0, target_fps=60.0, avg_frame_ms=4.1, lagged=0, skipped=0),
         "network": _series(30, 10, ok=True, iface="rig0", ifindex=4, carrier_changes=2),
         "mix": _series(5, 60, frozen=0, mixed_late=3),
         "gpu": _series(10, 30, ok=True, pstate="P0", clock_mhz=1950, clock_max_mhz=3105, util_pct=40, reasons=[]),
         "inputs": {}, "jxs": {}, "restreamer": [], "vlc": []}
    if role == "stream":
        p["inputs"] = {"JXS PGM src": _series(60, 5, received=lambda i: 1000 + 150 * i, relocks=2, underruns=0,
                                              dropped_due=0, late_holds=6, backward_regime_ticks=0)}
        p["jxs"] = {"JXS PGM src": _series(60, 5, lost_slices=0, concealed=0, undecodable=0)}
        p["restreamer"] = _series(30, 10, ok=True, connected=streaming, arrival_gaps=4, source_ts_jumps=1,
                                  dropped_frames=12, arrival_gap_max_ms=320)
        p["vlc"] = _series(30, 10, ok=True, state="playing" if streaming else "waiting", starts=2,
                           stats={"lostpictures": 7, "lostabuffers": 1, "demuxcorrupted": 0,
                                  "demuxdiscontinuity": 0})
    return p


def _grade(p):
    return sov.grade(p, now=NOW)


def test_a_clean_idle_stream_box_passes_box_only():
    v = _grade(_clean())
    assert v["verdict"] == "PASS" and v["scope"] == "box_only", v
    assert v["stages"]["restreamer"]["status"] == "idle" and v["stages"]["vlc"]["status"] == "idle"


def test_a_clean_streaming_box_passes_end_to_end():
    v = _grade(_clean(streaming=True))
    assert v["verdict"] == "PASS" and v["scope"] == "end_to_end", v


def test_a_strih_box_grades_render_gpu_audio_only():
    v = _grade(_clean(role="strih"))
    assert v["verdict"] == "PASS", v
    assert {k for k, s in v["stages"].items() if s["status"] == "n/a"} == {"program_input", "restreamer", "vlc"}


def test_one_lagged_render_window_fails():
    p = _clean()
    p["render"][-3]["lagged"] = 2
    v = _grade(p)
    assert v["verdict"] == "FAIL" and "render lagged 2 frames" in v["stages"]["render"]["detail"], v


def test_a_render_under_target_fps_fails():
    p = _clean()
    p["render"][10]["render_fps"] = 58.0
    assert _grade(p)["stages"]["render"]["status"] == "fault"


def test_an_avg_frame_time_over_the_budget_fails():
    p = _clean()
    p["render"][10]["avg_frame_ms"] = 17.5
    assert _grade(p)["stages"]["render"]["status"] == "fault"


def test_a_program_input_relock_in_the_window_fails():
    p = _clean()
    for r in p["inputs"]["JXS PGM src"][40:]:
        r["relocks"] = 3
    v = _grade(p)
    assert v["verdict"] == "FAIL" and "'JXS PGM src' relocks +1" in v["stages"]["program_input"]["detail"], v


def test_dropped_due_and_jxs_lost_slices_fail():
    p = _clean()
    for r in p["inputs"]["JXS PGM src"][50:]:
        r["dropped_due"] = 1920
    p["jxs"]["JXS PGM src"][20]["lost_slices"] = 4
    d = _grade(p)["stages"]["program_input"]["detail"]
    assert "dropped_due +1920" in d and "lost_slices 4" in d, d


def test_the_cumulative_counters_old_value_alone_is_not_a_fault():
    # relocks=2 / late_holds=6 for the whole window (counted before it) never fail
    assert _grade(_clean())["stages"]["program_input"]["status"] == "ok"


def test_a_program_input_source_restart_fails():
    p = _clean()
    for r in p["inputs"]["JXS PGM src"][30:]:
        r["received"] -= 5000
    assert "restarted 1x" in _grade(p)["stages"]["program_input"]["detail"]


def test_no_program_input_receiving_is_unknown_not_a_pass():
    p = _clean()
    for r in p["inputs"]["JXS PGM src"]:
        r["received"] = 1000
    v = _grade(p)
    assert v["verdict"] == "UNKNOWN" and v["stages"]["program_input"]["status"] == "unknown", v


def test_a_capped_gpu_fails_1569():
    p = _clean()
    p["gpu"][-1].update(pstate="P2", clock_mhz=780, reasons=["sw_power_cap"])
    v = _grade(p)
    assert v["verdict"] == "FAIL" and "780 MHz capped by sw_power_cap" in v["stages"]["gpu"]["detail"], v


def test_a_gpu_at_a_low_clock_under_load_fails_with_no_reason_named():
    """The 5.12.2026 shape without its reason bits: 780 MHz of 3105 at 30 % load."""
    p = _clean()
    p["gpu"][3].update(pstate="P3", clock_mhz=780, util_pct=30)
    v = _grade(p)
    assert v["stages"]["gpu"]["status"] == "fault", v
    assert "780 of 3105 MHz under load (30 %), below half of its max" in v["stages"]["gpu"]["detail"], v


def test_a_low_load_p4_at_a_high_clock_is_fine_1569():
    """strih-snv 7.12.2026: P4 2107 of 3090 MHz at 25 %, nothing caps it (ROZHODNUTE issuecomment-7477228961)."""
    p = _clean()
    for r in p["gpu"]:
        r.update(pstate="P4", clock_mhz=2107, clock_max_mhz=3090, util_pct=25)
    assert _grade(p)["stages"]["gpu"]["status"] == "ok"


def test_a_row_without_the_max_clock_under_load_is_unknown_never_ok():
    """An old :8899 server (no clocks.max.gr) cannot prove the clock: never a pass."""
    p = _clean()
    for r in p["gpu"]:
        r.pop("clock_max_mhz")
    v = _grade(p)
    assert v["stages"]["gpu"]["status"] == "unknown" and "max clock" in v["stages"]["gpu"]["detail"], v


def test_an_idle_gpu_in_p8_is_fine():
    p = _clean()
    p["gpu"][3].update(pstate="P8", util_pct=0)
    assert _grade(p)["stages"]["gpu"]["status"] == "ok"


def test_an_unreadable_gpu_is_unknown():
    p = _clean()
    p["gpu"] = _series(3, 30, ok=False, error="nvidia-smi rc 18: Driver/library version mismatch")
    v = _grade(p)
    assert v["verdict"] == "UNKNOWN" and "version mismatch" in v["stages"]["gpu"]["detail"], v


def test_a_mixed_late_rise_fails_audio():
    p = _clean()
    p["mix"][-1]["mixed_late"] = 4
    assert "mixed_late +1" in _grade(p)["stages"]["audio"]["detail"]


def test_a_new_audio_session_lowering_mixed_late_is_not_a_fault():
    p = _clean()
    for r in p["mix"][3:]:
        r["mixed_late"] = 0
    assert _grade(p)["stages"]["audio"]["status"] == "ok"


def test_restreamer_arrival_gaps_and_dropped_frames_fail():
    p = _clean(streaming=True)
    p["restreamer"][-1].update(arrival_gaps=5, dropped_frames=40)
    d = _grade(p)["stages"]["restreamer"]["detail"]
    assert "arrival_gaps +1" in d and "dropped_frames +28" in d, d


def test_a_publisher_reconnect_fails():
    p = _clean(streaming=True)
    p["restreamer"][12]["connected"] = False
    assert "reconnected" in _grade(p)["stages"]["restreamer"]["detail"]


def test_a_publisher_that_drops_and_stays_down_is_never_a_pass():
    p = _clean(streaming=True)
    for r in p["restreamer"][20:]:
        r["connected"] = False
    v = _grade(p)
    assert v["verdict"] == "UNKNOWN" and v["stages"]["restreamer"]["status"] == "unknown", v


def test_a_vlc_that_stops_while_the_stream_stays_published_fails():
    p = _clean(streaming=True)
    for r in p["vlc"][25:]:
        r["state"] = "stopped"
    v = _grade(p)
    assert v["verdict"] == "FAIL" and "stopped or restarted while published +1" in v["stages"]["vlc"]["detail"], v


def test_a_vlc_restart_while_the_stream_stays_published_fails():
    p = _clean(streaming=True)
    for r in p["vlc"][25:]:
        r["starts"] = 3
    assert _grade(p)["stages"]["vlc"]["status"] == "fault"


def test_a_stream_that_only_starts_in_the_window_is_not_a_reconnect():
    p = _clean()
    for r in p["restreamer"][20:]:
        r["connected"] = True
    assert _grade(p)["stages"]["restreamer"]["status"] == "ok"


def _ndi(n=60, dropped=0, connections=1, **kw):
    return {"stream": _series(n, 5, offered=lambda i: 9000 + 150 * i, sent=lambda i: 9000 + 150 * i,
                              dropped=dropped, connections=connections, **kw)}


def test_a_received_ndi_output_without_a_drop_is_ok_1553():
    p = _clean()
    p["ndi_output"] = _ndi(dropped=5)  # an old count alone is no fault
    v = _grade(p)
    assert v["verdict"] == "PASS" and v["stages"]["ndi_output"]["status"] == "ok", v
    assert "1 receiver" in v["stages"]["ndi_output"]["detail"]


def test_a_dropped_frame_of_the_ndi_output_fails_1553():
    p = _clean()
    p["ndi_output"] = _ndi(dropped=lambda i: 0 if i < 40 else 3)
    v = _grade(p)
    assert v["verdict"] == "FAIL" and "'stream' dropped +3" in v["stages"]["ndi_output"]["detail"], v


def test_an_ndi_output_nobody_receives_or_none_at_all_is_idle_1553():
    p = _clean()
    assert _grade(p)["stages"]["ndi_output"]["status"] == "idle"
    p["ndi_output"] = _ndi(connections=0)
    v = _grade(p)
    assert v["verdict"] == "PASS" and v["stages"]["ndi_output"]["status"] == "idle", v


def test_a_received_ndi_output_that_goes_quiet_is_never_a_pass_1553():
    p = _clean()
    p["ndi_output"] = {"stream": [r for r in _ndi()["stream"] if r["t"] < NOW - 60]}
    v = _grade(p)
    assert v["verdict"] == "UNKNOWN" and "silent for 65 s" in v["stages"]["ndi_output"]["detail"], v


def test_an_ndi_output_that_is_offered_no_frames_is_unknown_1553():
    p = _clean()
    p["ndi_output"] = {"stream": _series(60, 5, offered=9000, sent=9000, dropped=0, connections=1)}
    assert _grade(p)["stages"]["ndi_output"]["status"] == "unknown"


def test_an_unread_restreamer_is_unknown():
    p = _clean()
    p["restreamer"] = _series(3, 10, ok=False, error="connection refused")
    assert _grade(p)["stages"]["restreamer"]["status"] == "unknown"


def test_vlc_lost_pictures_while_playing_fail():
    p = _clean(streaming=True)
    for r in p["vlc"][25:]:
        r["stats"] = dict(r["stats"], lostpictures=9)
    v = _grade(p)
    assert v["verdict"] == "FAIL" and "lostpictures +2" in v["stages"]["vlc"]["detail"], v


def test_a_vlc_restart_resets_its_counters_without_a_fault():
    # the operator closed VLC with nothing published: its counters start over, nothing was lost
    p = _clean(streaming=True)
    for r in p["restreamer"][20:]:
        r["connected"] = False
    for r in p["restreamer"][27:]:
        r["connected"] = True
    for r in p["vlc"][25:]:
        r["starts"] = 3
        r["stats"] = dict(r["stats"], lostpictures=0)
    assert _grade(p)["stages"]["vlc"]["status"] == "ok"


def test_a_short_window_is_unknown_never_a_ten_second_read():
    p = _clean()
    p["collector_start_epoch"] = NOW - 60
    v = _grade(p)
    assert v["verdict"] == "UNKNOWN" and "window covers 60 s" in v["reasons"][0], v


def test_the_first_minute_after_an_obs_start_is_not_counted():
    p = _clean()
    p["run_start_epoch"] = NOW - 200
    for r in p["render"]:
        if r["t"] < NOW - 150:
            r["lagged"] = 50
    assert _grade(p)["stages"]["render"]["status"] == "ok"


def test_rows_older_than_the_window_are_not_counted():
    p = _clean()
    p["render"].insert(0, dict(t=NOW - 400, render_fps=10.0, target_fps=60.0, avg_frame_ms=90.0, lagged=99))
    assert _grade(p)["stages"]["render"]["status"] == "ok"


def test_a_fault_outranks_an_unknown():
    p = _clean()
    p["gpu"] = []
    p["render"][5]["lagged"] = 1
    assert _grade(p)["verdict"] == "FAIL"


def test_a_non_dict_payload_is_unknown():
    assert sov.grade(None)["verdict"] == "UNKNOWN"


def test_exit_codes():
    assert sov.exit_code({"verdict": "PASS", "scope": "box_only"}) == 0
    assert sov.exit_code({"verdict": "PASS", "scope": "box_only"}, require_end_to_end=True) == 2
    assert sov.exit_code({"verdict": "FAIL"}) == 1
    assert sov.exit_code({"verdict": "UNKNOWN"}) == 2


class _Serve:
    def __init__(self, status, body):
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                self.send_response(outer.status)
                self.end_headers()
                self.wfile.write(outer.body)

        self.status, self.body = status, body
        self.srv = HTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}/stream-output.json"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()


def _cli(*args):
    return subprocess.run([sys.executable, str(_SCRIPTS / "stream_output_verdict.py"), *args],
                          capture_output=True, text=True, timeout=30)


def test_the_check_cli_regrades_the_fetched_window():
    p = _clean()
    p["render"][5]["lagged"] = 3
    s = _Serve(200, json.dumps(p).encode())
    try:
        r = _cli("check", "--url", s.url)
    finally:
        s.close()
    assert r.returncode == 1 and json.loads(r.stdout)["verdict"] == "FAIL", (r.stdout, r.stderr)


def test_an_unreachable_server_is_unknown():
    r = _cli("check", "--url", "http://192.0.2.1:8899/stream-output.json", "--timeout", "1")
    assert r.returncode == 2 and json.loads(r.stdout)["verdict"] == "UNKNOWN"


def test_a_box_without_an_nvidia_gpu_grades_the_gpu_n_a():
    """stream-pp (AMD only): every read says absent, so the stage is n/a and never holds the verdict at UNKNOWN."""
    p = _clean()
    p["gpu"] = _series(10, 30, ok=False, absent=True, error="no NVIDIA GPU on this box")
    v = _grade(p)
    assert v["stages"]["gpu"]["status"] == "n/a", v
    assert v["verdict"] == "PASS", v


def test_one_absent_read_among_real_reads_is_not_n_a():
    p = _clean()
    p["gpu"][-1] = dict(t=NOW, ok=False, absent=True, error="no NVIDIA GPU on this box")
    assert _grade(p)["stages"]["gpu"]["status"] == "ok"


# -- issue 1553: the frames that never reached an encoder, and the network card ---------------------------


def test_frames_skipped_before_an_encoder_fail_1553():
    p = _clean()
    assert _grade(p)["stages"]["encoders"]["status"] == "ok"
    p["render"][20]["skipped"] = 3
    v = _grade(p)
    assert v["verdict"] == "FAIL" and "3 frames never reached an encoder" in v["stages"]["encoders"]["detail"], v
    assert v["stages"]["render"]["status"] == "ok"  # the render itself was on time


def test_an_obs_that_does_not_count_the_skipped_frames_is_unknown_1553():
    p = _clean()
    for r in p["render"]:
        r["skipped"] = None
    v = _grade(p)
    assert v["verdict"] == "UNKNOWN" and v["stages"]["encoders"]["status"] == "unknown", v


def test_a_network_card_that_left_the_bus_fails_1553():
    p = _clean()
    for r in p["network"][20:]:
        r.update(ifindex=9, carrier_changes=2)  # 17.12.2026: gone and back in the same second, a new device
    v = _grade(p)
    assert v["verdict"] == "FAIL" and "rig0 left the computer and came back 1x" in v["stages"]["network"]["detail"], v


def test_a_lost_link_and_a_missing_card_fail_1553():
    p = _clean()
    for r in p["network"][20:]:
        r["carrier_changes"] = 4
    assert "rig0 lost its link 1x" in _grade(p)["stages"]["network"]["detail"]
    p = _clean()
    p["network"][-1] = dict(t=NOW, ok=False, error="no default route")
    v = _grade(p)
    assert v["verdict"] == "FAIL" and "rig0 is gone" in v["stages"]["network"]["detail"], v


def test_a_card_that_went_away_and_came_back_between_two_reads_counts_once_1553():
    p = _clean()
    p["network"][20] = dict(t=p["network"][20]["t"], ok=False, error="no default route")
    for r in p["network"][21:]:
        r["ifindex"] = 9
    assert "came back 1x" in _grade(p)["stages"]["network"]["detail"]


def test_an_unread_card_is_unknown_and_none_to_read_is_not_graded_1553():
    p = _clean()
    p["network"] = []
    assert _grade(p)["stages"]["network"]["status"] == "unknown"
    p["network"] = _series(30, 10, ok=False, error="no default route")
    assert _grade(p)["stages"]["network"]["status"] == "unknown"
    p["network"] = _series(30, 10, ok=False, absent=True, error="not a Linux box")
    assert _grade(p)["stages"]["network"]["status"] == "n/a"
