"""Issue 1563 -- the rig check of a venue without a painter (PP): links, sound, versions and load over a window.

The bad case is stream-pp on 16.12.2026 (issue 1553): the resend read "on" with a 7 ms reserve, every check was green and
1226 pictures of the service were damaged."""
import copy
import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent.parent
spec = importlib.util.spec_from_file_location("rig_links_check", ROOT / "scripts" / "rig_links_check.py")
rlc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rlc)

PINS = {"obs": "v0.4.90", "dsync": "1.35.26", "vcapture": "1.9.16", "intercom-cambox": "1.9.66"}


def _jxs(name, frames, **kw):
    c = {"id": f"jxs:x:{name}", "kind": "jxs", "direction": "in", "sink_input": name, "counters_since": "2026-12-16T21:15:20+01:00",
         "jxs_frames": frames, "jxs_lost_slices": 0, "jxs_concealed": 0, "jxs_undecodable": 0, "underruns": 0,
         "resend_hold_ms": 27, "jxs_asked_datagrams": 0, "jxs_recovered": 0, "jxs_too_late": 0, "bpp": 8.0, "fps": 30.0}
    c.update(kw)
    return c


def _dante(packets, **kw):
    c = {"id": "dante:x:dante-input", "kind": "dante", "direction": "in", "sink_input": "dante-input",
         "counters_since": "2026-12-16T21:15:20+01:00", "rx_packets": packets, "rx_loss": 0, "rx_gaps": 0, "underruns": 0}
    c.update(kw)
    return c


def _snap(frames, packets, cams=("cam6",)):
    s = {"strih": {"connections": [_jxs("JXS cam6 src", frames), _dante(packets)], "versions": {"obs": "v0.4.90", "dsync": "1.35.26"}},
         "stream": {"connections": [_jxs("JXS PGM src", frames, resend_hold_ms=70), _dante(packets)],
                    "versions": {"obs": "v0.4.90", "dsync": "1.35.26"}},
         "load": {"streaming": True, "recording": True}, "cams": {}}
    for c in cams:
        s["cams"][c] = {"capture_frames": frames * 2, "capture_lost": 0, "capture_dropped": 0, "capture_corrupted": 0,
                        "counters_since": "x", "versions": {"vcapture": "1.9.16+ga596ba0dfb", "intercom-cambox": "1.9.66", "dsync": "1.35.26"}}
    return s


def _grade(a, b, minutes=10):
    return rlc.grade(a, b, minutes, PINS, cameras=["cam6"])


def _clean():
    return _snap(1000, 10000), _snap(19000, 190000)


def test_a_clean_loaded_window_passes():
    r = _grade(*_clean())
    assert r["pass"] is True and not r["fails"], r


def test_the_service_of_16_12_2026_fails():
    a, b = _clean()
    pgm = b["stream"]["connections"][0]
    pgm.update(jxs_lost_slices=105, jxs_concealed=14, resend_hold_ms=7, jxs_asked_datagrams=12, jxs_too_late=40)
    b["stream"]["connections"][1].update(rx_loss=160, rx_gaps=5)
    r = _grade(a, b)
    text = "\n".join(r["fails"])
    assert r["pass"] is False
    for what in ("JXS PGM src: 14 damaged pictures", "resend reserve 7 ms", "stream sound: 160 samples lost"):
        assert what in text, text


def test_data_recovered_in_time_is_reported_not_failed():
    a, b = _clean()
    b["stream"]["connections"][0].update(jxs_asked_datagrams=300, jxs_recovered=300)
    r = _grade(a, b)
    assert r["pass"] is True and any("300 recovered" in n for n in r["notes"]), r


@pytest.mark.parametrize("load", [{"streaming": False, "recording": True}, {"streaming": True, "recording": False}, {}])
def test_no_load_is_no_pass(load):
    a, b = _clean()
    b["load"] = load
    r = _grade(a, b)
    assert r["pass"] is False and any("no load" in f for f in r["fails"]), r


def test_what_was_not_read_fails_by_name():
    a, b = _clean()
    b["cams"] = {}
    b["strih"]["connections"] = [c for c in b["strih"]["connections"] if c["kind"] != "jxs"]
    del b["stream"]["connections"][1]["rx_loss"]
    text = "\n".join(_grade(a, b)["fails"])
    for what in ("cam6: not read", "JXS cam6 src: not read", "stream sound: rx_loss not published"):
        assert what in text, text


def test_a_restart_inside_the_window_fails():
    a, b = _clean()
    b["stream"]["connections"][0].update(jxs_frames=50, counters_since="2026-12-17T07:00:00+01:00")
    assert any("restarted" in f for f in _grade(a, b)["fails"])


def test_a_link_that_stood_still_fails():
    a, b = _clean()
    b["strih"]["connections"][0]["jxs_frames"] = a["strih"]["connections"][0]["jxs_frames"] + 100
    assert any("JXS cam6 src" in f and "frames" in f for f in _grade(a, b)["fails"])


def test_a_version_off_its_pin_fails():
    a, b = _clean()
    b["stream"]["versions"]["obs"] = "v0.4.89"
    assert any("stream obs v0.4.89, pinned v0.4.90" in f for f in _grade(a, b)["fails"])


def test_single_lost_captures_are_a_note_and_many_a_fail():
    a, b = _clean()
    b["cams"]["cam6"]["capture_lost"] = 2
    assert _grade(a, b)["pass"] is True
    b["cams"]["cam6"]["capture_lost"] = 60
    assert any("cam6: 60 captured frames lost" in f for f in _grade(a, b)["fails"])


def test_a_resend_switched_off_is_named():
    a, b = _clean()
    b["stream"]["connections"][0]["resend_hold_ms"] = 0
    assert any("resend is off" in f for f in _grade(a, b)["fails"])


def test_the_pins_come_from_the_pin_files():
    p = rlc.pins()
    assert p["obs"].startswith("v") and p["obs"].count(".") == 2 and p["dsync"].count(".") == 2 and p["vcapture"] and p["intercom-cambox"] and p["intercom-hub"]


def test_the_venue_comes_from_the_box_facts():
    v = rlc.venue("pp")
    assert v["cameras"] == ["cam1", "cam4", "cam6", "cam7"] and v["strih"] != v["stream"]
    json.dumps(copy.deepcopy(v))
