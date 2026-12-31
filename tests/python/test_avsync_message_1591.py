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

BASE = 1_800_000_000
IMPLS = [av_sync_measure.offset_sentence, al.offset_sentence]


def clip(offset_ms, conf=6.0):
    return "measured: db=-5.0 [x] AV offset {:+d} fr ({:+d} ms) conf {:.1f} :: x".format(
        offset_ms // 40, offset_ms, conf)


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
    assert inspect.getsource(av_sync_measure.offset_sentence) == inspect.getsource(al.offset_sentence)


# --- the offset verdict of the status page -------------------------------------------------------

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
    assert reason == al.offset_sentence(offset)


def test_the_alarm_is_silent_on_a_clip_from_before_the_change():
    action, _, sig = al.offset_alarm(facts(-120, knob_since=BASE - 60))
    assert (action, sig) == ("SUPPRESSED", "knob-changed")


def test_the_alarm_without_a_known_last_change_still_pages():
    action, reason, _ = al.offset_alarm(facts(-120, knob_since=None))
    assert action == "ALARM" and reason == "Zvuk mešká za obrazom o 120 ms."
