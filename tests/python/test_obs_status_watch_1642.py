"""issue 1642 -- the OBS status says what only its dev1 watchdogs knew: a lost lock, sound that falls behind or
stands, a sound-to-picture step, a relock storm, leaking handles, a slow multiview.

Real log lines (strih-snv / stream-snv, 22.12.2026) go through the real collector pass into the real document.
"""
import datetime as dt
import json
import sys
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parents[2]
_SCRIPTS = _REPO / "scripts"
for p in (str(_SCRIPTS), str(Path(__file__).parent)):
    if p not in sys.path:
        sys.path.insert(0, p)

import bundle_state_watch as bsw  # noqa: E402
from test_bundle_state_status_1600 import CAMS, T0, Box, jxs, render  # noqa: E402

PROGRAM = jxs("JXS PGM src", 100)


@pytest.fixture(autouse=True)
def no_real_obs(monkeypatch):
    monkeypatch.setattr(bsw.Watch.__init__, "__defaults__", (lambda: {},))


def lock(state="LOCKED", reason="none", off=()):
    inputs = [{"name": n, "locked": n not in off, "connected": True, "idle": False} for n in ("JXS cam2 src", "JXS cam3 src")]
    return "genlock-lock-json: " + json.dumps({"v": 8, "state": state, "reason": reason, "n_inputs": 2, "inputs": inputs})


def lag(ms, src="mbc"):
    return f"audio-telemetry #800 '{src}': ts_lag_ms={ms} buffered_ms=175 pending=0 timing_adjust_ms=0 mixed_late=0"


def stall(ticks=2813, over=0):
    return (f"audio-stall #1367: tick_gap_max_ms=27.0 callback_max_ms=2.1 ticks={ticks} ticks_over={over} tick_ms=21.3 "
            "wake_late_max_ms=0.2")


def mv(fps, monitor=1):
    return f"multiview-audit: monitor={monitor} divisor=1 rendered_fps={fps} target=30 floor=13.0 cx=2560 cy=1600"


def dock(offset, pin=893):
    return (f"[obs-audio-video-sync-dock] av-sync-dock: LOCK-CORRECT SUGGESTED genlock_latency_ms_src {pin} -> 911ms "
            f"(measured offset={offset}ms) source='JXS PGM src' [monitor-only]")


def strih(tmp_path, end, *lines):
    return Box(tmp_path).run(0, end, render(), *CAMS, *lines)


def said(doc):
    return doc["health"], doc["problems"]


def every(period, line):
    """LINE once per PERIOD seconds, else a line nobody reads."""
    return lambda sec: line(sec) if sec % period == 0 else "x"


def test_a_healthy_obs_with_every_line_says_nothing(tmp_path):
    doc = strih(tmp_path, 300, lock(), every(60, lambda s: lag(21)), every(60, lambda s: stall()), mv(30.0))
    assert said(doc) == ("ok", [])


def test_a_lost_lock_is_said_after_a_minute(tmp_path):
    def lost(s):
        return lock("DEGRADED", "input_unlocked", ("JXS cam3 src",)) if s >= 200 else lock()

    b = Box(tmp_path)
    assert said(b.run(0, 240, render(), *CAMS, lost)) == ("ok", [])
    assert said(b.run(240, 280, render(), *CAMS, lost)) == (
        "warn", ["OBS stratilo synchronizáciu obrazu: nedržia sa vstupy (JXS cam3 src)"])
    assert said(b.run(280, 300, render(), *CAMS, lock())) == ("ok", [])


def test_a_lost_clock_is_bad_and_a_recent_event_is_not_said_twice(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    assert said(strih(tmp_path / "a", 200, lock("UNLOCKED", "clock"))) == (
        "bad", ["OBS stratilo synchronizáciu obrazu: hodiny počítača nie sú zosynchronizované"])
    assert said(strih(tmp_path / "b", 200, lock("DEGRADED", "recent_event"))) == ("ok", [])


def test_sound_that_falls_behind_is_bad(tmp_path):
    # 30.8.2026: 24 s a minute behind, for a whole service
    doc = strih(tmp_path, 300, every(60, lambda s: lag(max(21, (s - 60) * 400))))
    assert said(doc) == ("bad", ["Zvuk mbc v OBS mešká 72 s"])


def test_a_slow_or_standing_mixer_is_bad(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    (tmp_path / "c").mkdir()
    doc = strih(tmp_path / "a", 300, every(60, lambda s: stall(ticks=2500 if s >= 180 else 2813)))
    assert said(doc) == ("bad", ["Zvuk v OBS nejde správnou rýchlosťou: 2500 blokov za minútu, má byť 2812"])
    doc = strih(tmp_path / "b", 300, every(60, lambda s: stall(over=45)))
    assert said(doc) == ("warn", ["OBS nestíha zvuk: 45 oneskorených blokov za poslednú minútu"])
    doc = strih(tmp_path / "c", 420, lambda s: stall() if s in (60, 120, 180) else "x")
    assert said(doc) == ("bad", ["Zvuk v OBS stojí už 236 s"])


def test_the_first_partial_minute_of_the_mixer_is_not_judged(tmp_path):
    assert said(strih(tmp_path, 110, lambda s: stall(ticks=1 if s == 0 else 900) if s in (0, 60) else "x")) == ("ok", [])


def test_a_relock_storm_is_said_and_ages_out(tmp_path):
    b = Box(tmp_path)
    b.run(0, 120, render(), *CAMS)
    b.write(120, *(["genlock-relock 'NDI cam3': #%d snapshot depth 9" % i for i in range(9)]))
    doc = b.run(125, 140, render(), *CAMS)
    assert doc["health"] == "warn" and len(doc["problems"]) == 1 and "zosynchronizoval" in doc["problems"][0]
    assert said(b.run(140, 740, render(), *CAMS)) == ("ok", [])


def test_a_sound_to_picture_step_is_said_on_the_stream_box_only(tmp_path):
    line = every(30, lambda s: dock(-17.7 if s < 1800 else 80.0))
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    doc = Box(tmp_path / "a", node="stream-snv").run(0, 2400, render(), PROGRAM, line)
    assert said(doc) == ("warn", ["Zvuk a obraz sa voči sebe posunuli o 98 ms"])
    assert said(strih(tmp_path / "b", 2400, line)) == ("ok", [])


def test_a_slow_multiview_is_said(tmp_path):
    doc = strih(tmp_path, 300, lambda s: mv(9.5 if s >= 200 else 30.0), mv(30.0, 2))
    assert said(doc) == ("warn", ["Multiview na monitore 1 je pomalý: 9.5 z 30 snímok za sekundu"])


def test_leaking_handles_are_said_after_three_growing_reads():
    count = {"n": 1000}

    def read():
        return {"obs_handles": str(count["n"]), "obs_handles_pid": "7", "obs_handles_run": "b:1",
                "obs_handles_limit": "524288"}

    w = bsw.Watch("strih", handles_reader=read)
    got = []
    for i in range(6):
        got.append(w._handles(1000.0 + 300 * i))
        count["n"] += 60000
    assert got[:3] == [None, None, None] and got[3][0] == "warn"
    count["n"] = 500000
    assert w._handles(4000.0)[0] == "bad"
    count["n"] = 1000  # the same process after a cleanup: a new reference, nothing to say
    assert w._handles(4300.0) is None


def test_a_restarted_obs_is_not_told_to_restart_again():
    count = {"n": 500000}
    w = bsw.Watch("strih", handles_reader=lambda: {"obs_handles": str(count["n"]), "obs_handles_pid": "7",
                                                   "obs_handles_run": "b:1", "obs_handles_limit": "524288"})
    assert w._handles(1000.0)[0] == "bad"
    count["n"] = 900
    w.new_run()
    assert w._handles(1070.0) is None


def test_the_file_count_is_read_once_in_five_minutes():
    calls = []
    w = bsw.Watch("strih", handles_reader=lambda: calls.append(1) or {})
    for t in range(0, 600, 10):
        w._handles(float(t))
    assert len(calls) == 2


def test_the_module_opens_nothing_of_its_own():
    body = (_SCRIPTS / "bundle_state_watch.py").read_text().split('"""', 2)[2]
    for word in ("subprocess", "socket", "urllib", "open(", "Thread", "LogCursor"):
        assert word not in body, word


BURN = ("[distroav] [burn] burned QR run_id=911004 frame_id=48900 gen_ts_ns=1797921888701112049 corner=bottom-right "
        "band_x=1578 band_cy=889 px=302 overlay (30.000 fps)")


def broadcast(tmp_path, rms, connected=True, burn_until=0, written_until=300, test_mode=True, extra=None):
    """300 s of the stream box; the program's level is RMS in the sampler's own file."""
    b = Box(tmp_path, node="stream-snv")
    path, marker = tmp_path / "program-audio.json", tmp_path / "sampler.test-mode"
    b.c.program_audio_file, b.c.program_audio_marker = str(path), str(marker)
    if test_mode:
        marker.write_text("")
    b.c.restreamer_reader = lambda u: {"ok": True, "connected": connected}
    for sec in range(0, 300, 10):
        if rms != "none" and sec <= written_until:
            stamp = dt.datetime.fromtimestamp(T0 + sec, dt.timezone.utc).isoformat().replace("+00:00", "Z")
            path.write_text(json.dumps({"ts_utc": stamp, "rms_dbfs": rms}))
        b.write(sec, render(), PROGRAM, *([BURN] if sec < burn_until else []), *([extra(sec)] if extra else []))
        doc = b.sample(sec + 1)
    return said(doc)


def test_a_broadcast_with_sound_says_nothing(tmp_path):
    assert broadcast(tmp_path, -23.5) == ("ok", [])


def test_a_broadcast_without_sound_is_bad(tmp_path):
    assert broadcast(tmp_path, -200.0) == ("bad", ["Vysielaný program nemá zvuk už 290 s"])


def test_silence_without_a_broadcast_is_no_problem(tmp_path):
    assert broadcast(tmp_path, -200.0, connected=False) == ("ok", [])


def test_a_dead_sampler_is_said_and_a_box_without_one_is_not(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    assert broadcast(tmp_path / "a", -23.5, written_until=100) == (
        "warn", ["Nevie sa, či má vysielaný program zvuk: jeho meranie nebeží"])
    assert broadcast(tmp_path / "b", "none") == ("ok", [])


def test_a_sampler_that_event_mode_switched_off_is_no_warning(tmp_path):
    assert broadcast(tmp_path, -23.5, written_until=100, test_mode=False) == ("ok", [])


def test_a_sampler_that_measures_nothing_is_said(tmp_path):
    assert broadcast(tmp_path, None) == ("warn", ["Nevie sa, či má vysielaný program zvuk: jeho meranie nič neprijíma"])


def test_a_test_burn_in_the_broadcast_is_said_and_only_there(tmp_path):
    for d in "abc":
        (tmp_path / d).mkdir()
    assert broadcast(tmp_path / "a", -23.5, burn_until=300) == ("warn", ["Vo vysielanom obraze je testovací kód"])
    assert broadcast(tmp_path / "b", -23.5, burn_until=300, connected=False) == ("ok", [])
    assert broadcast(tmp_path / "c", -23.5, burn_until=200) == ("ok", [])


def mix(peak):
    """obs v0.4.100 (obs#177): the program's peak and RMS end the Dante status line, one line per 10 s."""
    return every(10, lambda s: "[dante-input] dante-input status: rx_packets=1 rx_loss=0 underruns=0 "
                               f"mix_peak_dbfs={peak} mix_rms_dbfs={peak}")


def test_event_mode_without_a_sampler_hears_the_silence_in_obs_itself(tmp_path):
    for d in "abcd":
        (tmp_path / d).mkdir()
    event = {"written_until": 100, "test_mode": False}
    assert broadcast(tmp_path / "a", -23.5, extra=mix("-200.0"), **event) == (
        "bad", ["Vysielaný program nemá zvuk už 290 s"])
    assert broadcast(tmp_path / "b", -23.5, extra=mix("-23.1"), **event) == ("ok", [])
    assert broadcast(tmp_path / "c", -23.5, extra=mix("none"), **event) == (
        "warn", ["Nevie sa, či má vysielaný program zvuk: jeho meranie nič neprijíma"])
    assert broadcast(tmp_path / "d", -23.5, extra=mix("-200.0"), connected=False, **event) == ("ok", [])


def test_a_box_that_sends_no_dante_has_no_level_and_no_warning_1765(tmp_path):
    """stream-pp, 30.12.2026: OBS measures the level in its Dante sender only, without one it says `none` for ever."""
    def line(track, peak):
        return every(10, lambda s: f"[dante-input] dante-input status: rx_packets=1 tx_track={track} tx_played=0 "
                                   f"mix_peak_dbfs={peak} mix_rms_dbfs={peak}")
    for d in "abc":
        (tmp_path / d).mkdir()
    event = {"written_until": 100, "test_mode": False}
    assert broadcast(tmp_path / "a", -23.5, extra=line(0, "none"), **event) == ("ok", [])
    assert broadcast(tmp_path / "b", -23.5, extra=line(1, "none"), **event) == (
        "warn", ["Nevie sa, či má vysielaný program zvuk: jeho meranie nič neprijíma"])
    assert broadcast(tmp_path / "c", -23.5, extra=line(0, "-200.0"), **event) == (
        "bad", ["Vysielaný program nemá zvuk už 290 s"])


def test_a_level_line_that_stopped_is_said_and_an_older_obs_without_levels_is_not(tmp_path):
    for d in "ab":
        (tmp_path / d).mkdir()
    event = {"written_until": 100, "test_mode": False}
    ends = mix("-23.1")
    assert broadcast(tmp_path / "a", -23.5, extra=lambda s: ends(s) if s < 200 else "x", **event) == (
        "warn", ["Nevie sa, či má vysielaný program zvuk: jeho meranie nebeží"])
    old = every(10, lambda s: "[dante-input] dante-input status: rx_packets=1 rx_loss=0 underruns=0")
    assert broadcast(tmp_path / "b", -23.5, extra=old, **event) == ("ok", [])


# --- a hole in the program's sound (the mixer pager's `mixed_late` arm; dcontroller raises it from here) -------------


def mix_late(n):
    return f"audio-telemetry #800 mix: frozen=1 mixed_late={n}"


def test_a_hole_in_the_mix_is_said_for_five_minutes(tmp_path):
    late = every(60, lambda sec: mix_late(0 if sec < 240 else 2))
    assert said(strih(tmp_path / "a", 250, late)) == ("warn", ["Zvuk programu mal výpadok, počet: 2"])
    assert said(strih(tmp_path / "b", 600, late)) == ("ok", [])


def test_a_count_that_does_not_rise_is_no_hole(tmp_path):
    assert said(strih(tmp_path, 400, every(60, lambda sec: mix_late(3)))) == ("ok", [])


def test_a_count_that_starts_again_from_zero_counts_only_its_own_holes(tmp_path):
    late = every(60, lambda sec: mix_late(5 if sec < 240 else 0))
    assert said(strih(tmp_path / "a", 300, late)) == ("ok", [])
    late = every(60, lambda sec: mix_late(5 if sec < 240 else 1))
    assert said(strih(tmp_path / "b", 300, late)) == ("warn", ["Zvuk programu mal výpadok, počet: 1"])
