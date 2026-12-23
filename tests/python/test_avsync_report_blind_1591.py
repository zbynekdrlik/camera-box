"""issue 1591 -- a production whose sound and picture nobody can measure is said, not passed over.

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


def test_a_production_nobody_can_measure_is_said_once_while_it_runs():
    posts = _replay(_rows((BLIND, 90)))
    assert len(posts) == 1, posts
    minute, text = posts[0]
    assert minute == 20
    assert "nedá overiť" in text and "žiadne spoľahlivé meranie" in text and "naposledy" not in text


def test_the_last_verified_time_is_named_when_the_measuring_stops():
    posts = _replay(_rows((_clip(0), 30), (BLIND, 60)))
    assert len(posts) == 3, posts
    assert "sedia" in posts[0][1]
    assert "nedá overiť" in posts[1][1] and f"naposledy overené {ar._hm(BASE + posts[0][0] * 60)}" in posts[1][1]
    assert posts[1][0] >= 45
    assert "počas vysielania" in posts[2][1]


def test_a_delay_change_nobody_could_measure_is_said_again():
    posts = _replay(_rows((_clip(0), 30), (BLIND, 90)), change_at=BASE + 70 * 60)
    blind = [p for p in posts if "nedá overiť" in p[1]]
    assert len(blind) == 2, posts
    assert blind[1][0] >= 90 and "po zmene oneskorenia" in blind[1][1]


def test_the_same_verdict_is_said_again_after_a_blind_stretch_and_then_never():
    posts = _replay(_rows((_clip(0), 30), (BLIND, 40), (_clip(0), 40), (BLIND, 40)))
    live = [m for _, m in posts if "počas vysielania" not in m]
    assert ["sedia" in live[0], "nedá overiť" in live[1], "znova sa dá merať" in live[2]] == [True] * 3, posts
    assert len(live) == 3, posts


def test_a_development_session_and_a_short_one_say_nothing():
    assert _replay(_rows((BLIND, 90)), production="no") == []
    assert _replay(_rows((BLIND, 12))) == []


def test_an_old_state_file_without_the_new_keys_still_works():
    old = {k: v for k, v in ar.DEFAULT_STATE.items() if not k.startswith("blind")}
    msgs, st = ar.decide(_rows((BLIND, 30)), old, BASE + 1740, production="yes")
    assert len(msgs) == 1 and set(ar.DEFAULT_STATE) <= set(st)
