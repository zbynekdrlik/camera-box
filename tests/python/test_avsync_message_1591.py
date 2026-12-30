"""issues 1591 + 1766 -- the A/V verifier message is one plain Slovak sentence that says what is wrong and
nothing else. On 12.12.2026 the operator read "ZNIZ 'mbc' sync offset o 120" and moved the program video
delay the wrong way on air; issue 1591 then advised the picture's delay with a target. Since 30.12.2026
dcontroller has a button that moves the SOUND (dcontroller issue 457): an advice beside it would be done twice.

THE SIGN: SyncNet offset = vshift - argmin, image i matches audio i - offset. So +N = the matching audio
is EARLIER in the clip = the picture is late; -N = the sound is late."""
import inspect
import pathlib
import re
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
import av_sync_measure  # noqa: E402
import avsync_lineup as al  # noqa: E402
import avsync_report as ar  # noqa: E402

BASE = 1_800_000_000
JARGON = re.compile(r"p10|p90|sync offset|ZNIZ|ZVYS|ZNÍŽ|ZVÝŠ|mbc|medián|latency|PRIDA|UBRA|treba|nemeň|JXS", re.I)
IMPLS = [av_sync_measure.offset_sentence, ar.offset_sentence]


def clip(offset_ms, conf=6.0):
    return "measured: db=-5.0 [x] AV offset {:+d} fr ({:+d} ms) conf {:.1f} :: x".format(
        offset_ms // 40, offset_ms, conf)


def rows(offset, n=5, start=BASE):
    return [(start + i * 90, clip(offset)) for i in range(n)]


# --- the sentence --------------------------------------------------------------------------------

@pytest.mark.parametrize("sentence", IMPLS)
def test_it_says_which_of_the_two_is_late_and_by_how_much(sentence):
    assert sentence(-120) == "Zvuk mešká za obrazom o 120 ms."
    assert sentence(80) == "Obraz mešká za zvukom o 80 ms."
    assert sentence(0) == "Obraz a zvuk sedia."


def test_the_measuring_side_still_has_the_sign_the_message_is_built_on():
    src = (ROOT / "scripts" / "av_sync_measure.py").read_text()
    assert re.search(r"SyncNet offset \+N frames\s+= audio LEADS video", src)


def test_one_text_in_both_files():
    assert inspect.getsource(av_sync_measure.offset_sentence) == inspect.getsource(ar.offset_sentence)


# --- the report ----------------------------------------------------------------------------------

def decide(r, st, now, since=BASE - 10_000, **kw):
    return ar.decide(r, st, now, knob_since=since, **kw)


@pytest.mark.parametrize("offset,tail", [(-120, ": Zvuk mešká za obrazom o 120 ms."), (80, ": Obraz mešká za zvukom o 80 ms.")])
def test_the_first_verdict_is_the_one_sentence(offset, tail):
    msgs, _ = decide(rows(offset), {}, BASE + 400)
    assert len(msgs) == 1 and msgs[0].endswith(tail) and not JARGON.search(msgs[0]), msgs
    assert msgs[0].startswith("📐 A/V overené ")


def test_in_sync_is_said_in_one_short_sentence():
    msgs, _ = decide(rows(0), {}, BASE + 400)
    assert msgs[0].endswith(": Obraz a zvuk sedia.")


def test_a_wide_spread_adds_a_short_uncertainty_note_a_narrow_one_does_not():
    wide = [(BASE + i * 90, clip(o)) for i, o in enumerate((-280, -200, -120, -120, -40))]
    msgs, _ = decide(wide, {}, BASE + 400)
    assert "neistota" in msgs[0] and not JARGON.search(msgs[0])
    real = [(BASE + i * 90, clip(o)) for i, o in enumerate((-160, -120, -120, -120, -80))]
    assert "neistota" not in decide(real, {}, BASE + 400)[0][0]


def test_clips_from_before_a_delay_change_are_never_added_to_the_new_value():
    # the button moved the sound and it fits now; the old -120 clips must not say otherwise
    r = rows(-120, 8)
    change = BASE + 8 * 90
    msgs, st = decide(r, {}, change + 60, since=change)
    assert msgs == []
    r += rows(0, 5, change + ar.KNOB_SETTLE_S)
    msgs, _ = decide(r, st, change + ar.KNOB_SETTLE_S + 400, since=change)
    assert len(msgs) == 1 and "sedia" in msgs[0]


def test_a_wrong_way_change_is_told_again():
    r = rows(-120, 8)
    _, st = decide(r, {}, BASE + 700)
    change = BASE + 800
    r += rows(-240, 5, change + ar.KNOB_SETTLE_S)
    now = change + ar.KNOB_SETTLE_S + 400
    msgs, st = decide(r, st, now, since=change)
    assert len(msgs) == 1 and msgs[0].endswith("stále nesedí: Zvuk mešká za obrazom o 240 ms.")
    assert decide(r, st, now + 60, since=change)[0] == []


def test_the_end_judges_the_broadcast_when_the_value_changed_after_it():
    r = rows(-120, 20)
    end = r[-1][0]
    msgs, _ = decide(r, {}, end + 700, since=end + 300)
    assert len(msgs) == 1 and "zvuk meškal za obrazom o 120 ms" in msgs[0]


def test_the_end_after_a_change_in_the_middle_judges_only_the_later_clips():
    r = rows(-120, 20)
    change = r[-1][0]
    r += rows(0, 20, change + ar.KNOB_SETTLE_S)
    msgs, _ = decide(r, {}, r[-1][0] + 700, since=change)
    assert len(msgs) == 1 and "sedeli" in msgs[0]


# --- the on-air offset alarm of the lineup watchdog ----------------------------------------------

def facts(offset, **kw):
    f = {"stream_output_active": True, "heartbeat_epoch": BASE, "now": BASE + 60, "stale_s": 1200,
         "heartbeat_status": clip(offset), "offset_alarm_ms": 30, "offset_conf_floor": 4.0,
         "knob_since": BASE - 10_000}
    f.update(kw)
    return f


@pytest.mark.parametrize("offset", [-120, 80])
def test_the_alarm_carries_the_same_sentence_not_the_dev2_text(offset):
    action, reason, sig = al.offset_alarm(facts(offset))
    assert (action, sig) == ("ALARM", "offset")
    assert reason == ar.offset_sentence(offset)


def test_the_alarm_is_silent_on_a_clip_from_before_the_change():
    action, _, sig = al.offset_alarm(facts(-120, knob_since=BASE - 60))
    assert (action, sig) == ("SUPPRESSED", "knob-changed")


def test_the_alarm_without_a_known_last_change_still_pages():
    action, reason, _ = al.offset_alarm(facts(-120, knob_since=None))
    assert action == "ALARM" and reason == "Zvuk mešká za obrazom o 120 ms."


# --- the venue table: the knob is the program VIDEO input ----------------------------------------

def _video_input(venue, env=None):
    import subprocess
    return subprocess.run(
        ["bash", "-c", 'set -euo pipefail; . "$1"; avsync_venue_video_input "$2"', "t",
         str(ROOT / "scripts" / "lib" / "avsync-venues.sh"), venue],
        capture_output=True, text=True, env=dict({"PATH": "/usr/bin:/bin", "HOME": "/nonexistent"}, **(env or {})))


def test_the_knob_is_the_program_video_input_at_both_venues():
    assert _video_input("snv").stdout == "JXS PGM src"
    assert _video_input("pp").stdout == "JXS PGM src"


def test_a_box_whose_program_comes_over_ndi_names_the_ndi_input(tmp_path):
    (tmp_path / "stream-snv.env").write_text(
        "STRIH_HOSTNAME=stream-snv\nSTRIH_IP=10.99.0.4\nSTRIH_ROLE=stream\nSTRIH_VENUE=snv\n"
        "STRIH_JXS_PROGRAM_PORT=none\n")
    assert _video_input("snv", {"STRIH_BOXES_DIR": str(tmp_path)}).stdout == "NDI 2ME PGM"


def test_an_unknown_venue_fails_closed():
    p = _video_input("zz")
    assert p.returncode != 0 and p.stdout == ""
