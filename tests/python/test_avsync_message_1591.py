"""issue 1591 -- the A/V verifier message is one plain Slovak sentence a tired operator acts on
correctly. On 12.12.2026 the operator read "ZNIZ 'mbc' sync offset o 120" and moved the program video
delay the wrong way on air.

THE SIGN (the dangerous part), from the two sides of the code:
  * measured: SyncNet offset = vshift - argmin, image i matches audio i - offset. So +N = the matching
    audio is EARLIER in the clip = audio leads (the picture is late); -N = the sound is late.
  * applied: libobs shows an OLDER frame for a larger genlock_latency_ms = the picture comes LATER.
  so the sound late by N -> ADD N ms of picture delay; the picture late by N -> REMOVE N ms."""
import inspect
import pathlib
import re
import sys

import pytest

import obs_src

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
import av_sync_measure  # noqa: E402
import avsync_lineup as al  # noqa: E402
import avsync_report as ar  # noqa: E402

KNOB = "JXS PGM src"
BASE = 1_800_000_000
JARGON = re.compile(r"p10|p90|sync offset|ZNIZ|ZVYS|ZNÍŽ|ZVÝŠ|mbc|medián|latency", re.I)
IMPLS = [av_sync_measure.knob_advice, ar.knob_advice]


def clip(offset_ms, conf=6.0):
    return "measured: db=-5.0 [x] AV offset {:+d} fr ({:+d} ms) conf {:.1f} :: x".format(
        offset_ms // 40, offset_ms, conf)


def rows(offset, n=5, start=BASE):
    return [(start + i * 90, clip(offset)) for i in range(n)]


# --- the sign ------------------------------------------------------------------------------------

@pytest.mark.parametrize("advice", IMPLS)
def test_the_sound_is_late_so_picture_delay_is_added(advice):
    assert advice(-120, KNOB, 893) == (
        "Zvuk mešká za obrazom o 120 ms: na stream OBS treba PRIDAŤ 120 ms oneskorenia obrazu "
        "„JXS PGM src“, z 893 ms na 1013 ms.")


@pytest.mark.parametrize("advice", IMPLS)
def test_the_picture_is_late_so_picture_delay_is_removed(advice):
    assert advice(80, KNOB, 893) == (
        "Obraz mešká za zvukom o 80 ms: na stream OBS treba UBRAŤ 80 ms oneskorenia obrazu "
        "„JXS PGM src“, z 893 ms na 813 ms.")


@pytest.mark.parametrize("offset", [-200, -120, -40, 40, 80, 200])
def test_applying_the_target_brings_the_measured_offset_to_zero(offset):
    # the model of both sides: more picture delay moves the picture later = the SyncNet offset up
    text = ar.knob_advice(offset, KNOB, 893)
    target = int(re.search(r"na (\d+) ms\.$", text).group(1))
    assert offset + (target - 893) == 0


def test_the_measuring_side_still_has_the_sign_the_message_is_built_on():
    src = (ROOT / "scripts" / "av_sync_measure.py").read_text()
    assert re.search(r"SyncNet offset \+N frames\s+= audio LEADS video", src)


def test_the_applying_side_shows_an_older_frame_for_a_larger_latency():
    src = obs_src.path("vendor/obs-studio/libobs/obs.h").read_text()
    doc = " ".join(src.split("obs_source_set_genlock_latency_ms")[0][-2500:].replace("*", " ").split())
    assert "genlock-disciplined VIDEO DELAY" in doc
    assert "push the program video back to line up with late audio" in doc


# --- never a guessed target ----------------------------------------------------------------------

@pytest.mark.parametrize("advice", IMPLS)
@pytest.mark.parametrize("offset,verb", [(-120, "PRIDAŤ"), (120, "UBRAŤ")])
def test_without_a_value_only_the_change_is_given(advice, offset, verb):
    text = advice(offset, KNOB, None)
    assert f"{verb} 120 ms oneskorenia obrazu „JXS PGM src“" in text
    assert "z terajšej hodnoty" in text or "k terajšej hodnote" in text
    assert re.findall(r"\d+ ms", text) == ["120 ms", "120 ms"]


@pytest.mark.parametrize("advice", IMPLS)
@pytest.mark.parametrize("offset,current", [(120, 100), (98, 100), (-400, 1700)])
def test_a_target_outside_the_knob_range_is_never_proposed(advice, offset, current):
    text = advice(offset, KNOB, current)
    assert "PRIDAŤ" not in text and "UBRAŤ" not in text and " na " not in text.split(":", 1)[1]
    assert f"{current} ms" in text and "nemeň" in text


@pytest.mark.parametrize("advice", IMPLS)
def test_the_range_ends_are_usable(advice):
    assert "z 100 ms na 3 ms" in advice(97, KNOB, 100)
    assert "z 1900 ms na 2000 ms" in advice(-100, KNOB, 1900)


def test_no_jargon_in_any_form():
    for offset in (-120, 80, 0):
        for cur in (893, None, 50):
            text = ar.knob_advice(offset, KNOB, cur)
            assert not JARGON.search(text), text
            assert "\n" not in text


def test_one_text_in_both_files():
    assert inspect.getsource(av_sync_measure.knob_advice) == inspect.getsource(ar.knob_advice)


# --- the report ----------------------------------------------------------------------------------

def decide(r, st, now, ms=893, since=BASE - 10_000, **kw):
    return ar.decide(r, st, now, knob_input=KNOB, knob_ms=ms, knob_since=since, **kw)


@pytest.mark.parametrize("offset,tail", [(-120, "z 893 ms na 1013 ms."), (80, "z 893 ms na 813 ms.")])
def test_the_first_verdict_is_the_one_sentence(offset, tail):
    msgs, _ = decide(rows(offset), {}, BASE + 400)
    assert len(msgs) == 1 and msgs[0].endswith(tail) and not JARGON.search(msgs[0]), msgs
    assert msgs[0].startswith("📐 A/V overené ")


def test_in_sync_tells_the_operator_to_touch_nothing():
    msgs, _ = decide(rows(0), {}, BASE + 400)
    assert msgs[0].endswith("obraz a zvuk sedia, nič nemeň.")


def test_a_wide_spread_adds_a_short_uncertainty_note_a_narrow_one_does_not():
    wide = [(BASE + i * 90, clip(o)) for i, o in enumerate((-280, -200, -120, -120, -40))]
    msgs, _ = decide(wide, {}, BASE + 400)
    assert "neistota" in msgs[0] and not JARGON.search(msgs[0])
    real = [(BASE + i * 90, clip(o)) for i, o in enumerate((-160, -120, -120, -120, -80))]
    assert "neistota" not in decide(real, {}, BASE + 400)[0][0]


def test_clips_from_before_a_delay_change_are_never_added_to_the_new_value():
    # 893 -> 1013 was right; with the old -120 clips the message would ask for 1133
    r = rows(-120, 8)
    change = BASE + 8 * 90
    msgs, st = decide(r, {}, change + 60, ms=1013, since=change)
    assert msgs == []
    r += rows(0, 5, change + ar.KNOB_SETTLE_S)
    msgs, _ = decide(r, st, change + ar.KNOB_SETTLE_S + 400, ms=1013, since=change)
    assert len(msgs) == 1 and "sedia" in msgs[0]


def test_a_wrong_way_change_is_told_again_with_the_new_target():
    r = rows(-120, 8)
    _, st = decide(r, {}, BASE + 700)
    change = BASE + 800
    r += rows(-240, 5, change + ar.KNOB_SETTLE_S)
    now = change + ar.KNOB_SETTLE_S + 400
    msgs, st = decide(r, st, now, ms=773, since=change)
    assert len(msgs) == 1 and "PRIDAŤ 240 ms" in msgs[0] and msgs[0].endswith("z 773 ms na 1013 ms.")
    assert decide(r, st, now + 60, ms=773, since=change)[0] == []


def test_the_end_gives_no_target_when_the_value_changed_after_the_broadcast():
    r = rows(-120, 20)
    end = r[-1][0]
    msgs, _ = decide(r, {}, end + 700, ms=500, since=end + 300)
    assert len(msgs) == 1 and "zvuk meškal za obrazom o 120 ms" in msgs[0]
    assert "PRIDAŤ" not in msgs[0] and "500" not in msgs[0]


def test_the_end_after_a_change_in_the_middle_judges_only_the_later_clips():
    r = rows(-120, 20)
    change = r[-1][0]
    r += rows(0, 20, change + ar.KNOB_SETTLE_S)
    msgs, _ = decide(r, {}, r[-1][0] + 700, ms=1013, since=change)
    assert len(msgs) == 1 and "sedeli" in msgs[0]


# --- the on-air offset alarm of the lineup watchdog ----------------------------------------------

def facts(offset, **kw):
    f = {"stream_output_active": True, "heartbeat_epoch": BASE, "now": BASE + 60, "stale_s": 1200,
         "heartbeat_status": clip(offset), "offset_alarm_ms": 30, "offset_conf_floor": 4.0,
         "knob_input": KNOB, "knob_ms": 893, "knob_since": BASE - 10_000}
    f.update(kw)
    return f


@pytest.mark.parametrize("offset", [-120, 80])
def test_the_alarm_carries_the_same_sentence_not_the_dev2_text(offset):
    action, reason, sig = al.offset_alarm(facts(offset))
    assert (action, sig) == ("ALARM", "offset")
    assert reason == ar.knob_advice(offset, KNOB, 893)


def test_the_alarm_is_silent_on_a_clip_from_before_the_change():
    action, _, sig = al.offset_alarm(facts(-120, knob_since=BASE - 60, knob_ms=1013))
    assert (action, sig) == ("SUPPRESSED", "knob-changed")


def test_the_alarm_without_a_readable_value_still_pages():
    action, reason, _ = al.offset_alarm(facts(-120, knob_ms=None, knob_since=None))
    assert action == "ALARM" and "k terajšej hodnote" in reason


# --- the venue table: the knob is the program VIDEO input ----------------------------------------

def _video_input(venue, env=None):
    import subprocess
    return subprocess.run(
        ["bash", "-c", 'set -euo pipefail; . "$1"; avsync_venue_video_input "$2"', "t",
         str(ROOT / "scripts" / "lib" / "avsync-venues.sh"), venue],
        capture_output=True, text=True, env=dict({"PATH": "/usr/bin:/bin", "HOME": "/nonexistent"}, **(env or {})))


def test_the_knob_is_the_program_video_input_at_both_venues():
    assert _video_input("snv").stdout == KNOB
    assert _video_input("pp").stdout == KNOB


def test_a_box_whose_program_comes_over_ndi_names_the_ndi_input(tmp_path):
    (tmp_path / "stream-snv.env").write_text(
        "STRIH_HOSTNAME=stream-snv\nSTRIH_IP=10.99.0.4\nSTRIH_ROLE=stream\nSTRIH_VENUE=snv\n"
        "STRIH_JXS_PROGRAM_PORT=none\n")
    assert _video_input("snv", {"STRIH_BOXES_DIR": str(tmp_path)}).stdout == "NDI 2ME PGM"


def test_an_unknown_venue_fails_closed():
    p = _video_input("zz")
    assert p.returncode != 0 and p.stdout == ""


@pytest.mark.parametrize("advice", IMPLS)
def test_without_the_current_value_the_change_is_said_against_it(advice):
    """27.12.2026: the measurement on dev2 never reads the delay, and its sentence said that reading it failed."""
    late, early = advice(-80, KNOB), advice(80, KNOB)
    assert late.endswith("PRIDAŤ 80 ms oneskorenia obrazu „{}“ k terajšej hodnote.".format(KNOB))
    assert early.endswith("UBRAŤ 80 ms oneskorenia obrazu „{}“ z terajšej hodnoty.".format(KNOB))
    assert "nepodarilo" not in late + early
