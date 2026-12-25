"""issue 1591 -- a delay change on air that nobody could measure is said, not passed over.

12.12.2026: every window after 17:21 was unmeasurable (no usable face), the delay was changed wrongly at
17:31-17:36, and the report kept silent.
"""
import pathlib
import sys

_SCRIPTS = pathlib.Path(__file__).resolve().parents[2] / "scripts"
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))

import avsync_report as ar  # noqa: E402

BASE = 1_800_000_000
STEP = 90


def _clip(offset_ms):
    return f"measured: db=-5.0 [x] AV offset {offset_ms // 40:+d} fr ({offset_ms:+d} ms) conf 6.0 :: x"


BLIND = "measured: db=-23.0 [x] UNMEASURABLE window (best confidence 1.2 < 3.0)"


def _rows(*parts):
    """[(status, minutes)] in a row -> the measurer's rows, one per 90 s."""
    out, t = [], BASE
    for status, minutes in parts:
        for _ in range(minutes * 60 // STEP):
            out.append((t, status))
            t += STEP
    return out


def _replay(rows, production="yes", change_at=None):
    st, posts = {}, []
    for now in range(rows[0][0], rows[-1][0] + 1800, 300):
        since = change_at if change_at is not None and now >= change_at else None
        msgs, st = ar.decide([r for r in rows if r[0] <= now], st, now, production=production,
                             knob_input="NDI strih", knob_ms=893, knob_since=since)
        posts += [((now - BASE) // 60, m) for m in msgs]
    return posts


def test_a_delay_change_nobody_could_measure_is_said_once():
    posts = _replay(_rows((_clip(0), 30), (BLIND, 100)), change_at=BASE + 40 * 60)
    said = [p for p in posts if "nedá overiť" in p[1]]
    assert len(said) == 1, posts
    minute, text = said[0]
    assert 64 <= minute < 70  # the change + 4 min to settle + the 20 min window
    assert f"zmenu oneskorenia z {ar._hm(BASE + 40 * 60)}" in text and "žiadne spoľahlivé meranie" in text


def test_a_broadcast_without_a_change_stays_quiet_however_long_nobody_speaks():
    # songs with no speaking face: 28.10.2026 had more than an hour of them before the first verdict
    posts = _replay(_rows((BLIND, 90)))
    assert len(posts) == 1 and "počas vysielania" in posts[0][1], posts


def test_a_change_from_before_the_broadcast_is_not_said():
    posts = _replay(_rows((BLIND, 90)), change_at=BASE - 60)
    assert [m for _, m in posts if "nedá overiť" in m] == []


def test_the_next_verdict_is_said_even_when_it_is_the_same():
    posts = _replay(_rows((_clip(0), 30), (BLIND, 60), (_clip(0), 60)), change_at=BASE + 40 * 60)
    live = [m for _, m in posts if "počas vysielania" not in m]
    assert len(live) == 3, posts
    assert "sedia" in live[0] and "nedá overiť" in live[1]
    assert "znova sa dá merať" in live[2] and "sedia" in live[2]


def test_a_measured_change_says_no_blind():
    posts = _replay(_rows((_clip(0), 120)), change_at=BASE + 40 * 60)
    assert [m for _, m in posts if "nedá overiť" in m] == []


def test_a_development_session_says_nothing():
    assert _replay(_rows((BLIND, 90)), production="no", change_at=BASE + 10 * 60) == []


def test_an_old_state_file_without_the_new_key_still_works():
    old = {k: v for k, v in ar.DEFAULT_STATE.items() if k != "blind_at"}
    msgs, st = ar.decide(_rows((BLIND, 60)), old, BASE + 3540, production="yes", knob_since=BASE + 600)
    assert len(msgs) == 1 and st["blind_at"] == BASE + 3540
