#!/usr/bin/env python3
"""The PURE readers and deciders for what the lip-sync measurement on dev2 wrote (issues 813, 1331, 1591).

avsync_status.py (dev2's status page, which dcontroller alarms from) and avsync_report.py (the report of a
session) take them from here. No ssh, no OBS, no I/O. Everything fails CLOSED: a missing or unreadable fact is
not fresh, not present, no alarm. The dev1 pager that called this file is gone since 28.12.2026 (issue 1642).

The audio LEVEL, not the verdict text, tells a silent line from a song without a speaking face: both print
UNMEASURABLE, but digital silence reads about -91 dB and the marker about -5 dB (17.8.2026).

What a record says (avsync-measure-dev2.sh + av_sync_measure.py):
  "no-signal: <reason>"                                  the clip could not be taken
  "measured: db=<X> [stamp] AV offset ... <sentence>"    a reading
  "measured: db=<X> [stamp] UNMEASURABLE window (...)"   no face; valid when db >= -60, else the line is silent
  "measured: db=<X> TIMEOUT: ..."                        the measurement hangs
"""

import re

# A record older than this is not fresh: 20 min, what an operator can live with during an event.
STALE_S_DEFAULT = 1200

# Audio-presence floor (dB). At or above this the measurement audio is PRESENT; strictly below it the
# chain is silent -- mirrors scripts/lib/audio-presence-preflight.sh (digital silence ~-91 dB, a live
# QPSK marker ~-5 dB; -60 sits with wide margin between the two).
AUDIO_PRESENT_DB = -60.0

# #1331 offset ALERT arm. Page when the SyncNet-measured A/V offset is out of band during a LIVE
# stream. OFFSET_ALARM_MS_DEFAULT mirrors av_sync_measure.py's operator threshold (its
# `--threshold-ms default=30`, owner ruling 17.9.2026 / issue 1333 -- one A/V tolerance 30 ms
# everywhere); that value lives there ONLY as an argparse default, not an
# importable named constant, and importing av_sync_measure.py pulls torch/obs_phase2 (absent on
# dev1), so the value is cross-referenced here, never imported. OFFSET_CONF_FLOOR is the QUALITY
# gate the production-critical re-ping doctrine requires (watchdog-notify-dedup.md, the 16.9 storm
# caveat): a verdict below it is unreliable and MUST NOT page. It mirrors av_sync_measure.py's
# CONF_MIN=4.0 -- SyncNet's own usability floor below which a window has no reliable face/lip lock
# (the 2026-07-26 conf-3.6 garbage era falls under it); the healthy pinned-asset baseline reads ~8.
OFFSET_ALARM_MS_DEFAULT = 30
OFFSET_CONF_FLOOR = 4.0

_DB_RE = re.compile(r"\bdb=(-?\d+(?:\.\d+)?)\b")
# The exact verdict shape av_sync_measure.py prints (scripts/av_sync_measure.py:422):
#   f"[{stamp}] AV offset {offset_frames:+d} fr ({offset_ms:+d} ms) conf {conf:.1f} :: {verdict}"
# Capture the ms value (what the operator's 2ME PGM latency knob turns) and the SyncNet confidence.
_OFFSET_RE = re.compile(
    r"AV offset\s+[+-]?\d+\s+fr\s+\(\s*([+-]?\d+)\s*ms\s*\)\s+conf\s+(-?\d+(?:\.\d+)?)"
)


# ---------------------------------------------------------------------------
# Pure sub-deciders.
# ---------------------------------------------------------------------------


def heartbeat_fresh(epoch, now, stale_s):
    """PURE: is the heartbeat epoch within [now-stale_s, now]? Fail-CLOSED -- a missing/non-numeric
    epoch/now/stale, a negative age (future stamp -> clock skew/corrupt), or an age past the window
    all return False. Mirrors scripts/lib/avsync-heartbeat.sh's avsync_heartbeat_is_stale contract."""
    try:
        e = int(epoch)
        n = int(now)
        s = int(stale_s)
    except (TypeError, ValueError):
        return False
    age = n - e
    return 0 <= age <= s


def is_measured_heartbeat(status):
    """PURE: does the status start with the 'measured: ' prefix avsync-watchdog.ps1 writes when the
    grab SUCCEEDED and a measurement ran? A successful grab means the RTMP relay was serving, i.e.
    the stream is publishing -- so a fresh 'measured:' heartbeat is itself proof the stream is LIVE,
    independent of any OBS-WS read (the #3 robustness point)."""
    return bool(status) and str(status).strip().startswith("measured: ")


def is_no_signal_heartbeat(status):
    """PURE: does the status start with 'no-signal:' -- the grab FAILED (dead relay / stream down /
    stale clip, per the #814 freshness gate)? Distinct from a stale heartbeat (the process is still
    alive and writing, it just has nothing to measure)."""
    return bool(status) and str(status).strip().startswith("no-signal:")


def audio_db_from_status(status):
    """PURE: extract the `db=<float>` reading avsync-watchdog.ps1 prefixes onto a measured heartbeat.
    Returns the float, or None when absent/unreadable/malformed (an old heartbeat, a 'db=unreadable'
    volumedetect failure, or a no-signal line) -- None is treated as NOT PRESENT downstream
    (fail-CLOSED: never assume audio is present when we can't read its level)."""
    if not status:
        return None
    m = _DB_RE.search(str(status))
    if not m:
        return None
    try:
        return float(m.group(1))
    except (TypeError, ValueError):
        return None


def audio_present(status, floor_db=AUDIO_PRESENT_DB):
    """PURE: is the measurement audio present (db >= floor)? Fail-CLOSED: an unreadable/absent db is
    NOT present. Strict '<' for silence mirrors audio_preflight_is_silent (exactly at the floor =
    audible)."""
    db = audio_db_from_status(status)
    return db is not None and db >= floor_db


def status_is_wedged(status):
    """PURE: a 'measured: ... TIMEOUT: ...' status -- av_sync_measure.py was force-killed at 180s,
    the watchdog loop is wedged. INVALID reading."""
    return bool(status) and "timeout" in str(status).lower()


def stream_is_live(output_active):
    """PURE: normalize an outputActive fact to True / False / None(unknown). None (unreadable OBS-WS
    probe) is DISTINCT from False so the caller can treat 'OBS unreachable' differently from 'stream
    genuinely off'."""
    if output_active is None:
        return None
    if isinstance(output_active, bool):
        return output_active
    v = str(output_active).strip().lower()
    if v in ("true", "1", "yes", "active", "on"):
        return True
    if v in ("false", "0", "no", "inactive", "off"):
        return False
    return None


# ---------------------------------------------------------------------------
# Decision surface 3 -- the run-time OFFSET alarm (#1331): page when a CONFIDENT SyncNet A/V offset
# is out of band during a LIVE stream. Distinct from liveness_alarm (which asks "is the line ALIVE
# / audio present?"); this asks "is the live program actually IN SYNC?".
# ---------------------------------------------------------------------------


def parse_offset(status):
    """PURE: parse '(±M ms) conf X' out of a measured heartbeat -> (offset_ms:int, conf:float), or
    (None, None) when absent/garbled (an UNMEASURABLE band segment, a no-signal/TIMEOUT line, a
    corrupt status, empty/None). Reads the ms value av_sync_measure.py prints (offset_frames *
    FRAME_MS) directly, plus the SyncNet confidence. Fail-CLOSED: any parse failure yields
    (None, None) so the caller can never page on a garbled reading."""
    if not status:
        return (None, None)
    m = _OFFSET_RE.search(str(status))
    if not m:
        return (None, None)
    try:
        return (int(m.group(1)), float(m.group(2)))
    except (TypeError, ValueError):
        return (None, None)


# issue 1591: a clip is graded this long after the program delay changed -- the dev2 pass writes its
# record only after the grab and the SyncNet run, so an earlier record may hold the OLD delay.
KNOB_SETTLE_S = 240


def knob_advice(offset_ms, knob_input=None, current_ms=None):
    """PURE (issue 1591): what is wrong and what to do, one plain Slovak sentence. offset_ms is the
    SyncNet sign: + = audio leads (the picture is late), - = the sound is late. The knob is the stream
    program VIDEO delay (knob_input, e.g. `JXS PGM src`): a larger value shows an older frame, so the
    picture comes later. Sound late by N -> PRIDAT N, picture late by N -> UBRAT N, target = current -
    offset. Without a current value (dev2 never reads it) it gives only the change; a target outside the knob's 3..2000 ms is
    never proposed. Byte-identical in av_sync_measure.py (a standalone file on dev2) and
    avsync_lineup.py (tests/python/test_avsync_message_1591.py)."""
    m = int(round(offset_ms))
    if m == 0:
        return "Obraz a zvuk sedia, nič nemeň."
    n = abs(m)
    wrong = "{} o {} ms".format("Obraz mešká za zvukom" if m > 0 else "Zvuk mešká za obrazom", n)
    knob = "oneskorenia obrazu „{}“".format(knob_input) if knob_input else "oneskorenia obrazu programu"
    change = "{}: na stream OBS treba {} {} ms {}".format(wrong, "UBRAŤ" if m > 0 else "PRIDAŤ", n, knob)
    if current_ms is None:
        return change + (" z terajšej hodnoty." if m > 0 else " k terajšej hodnote.")
    target = int(current_ms) - m
    if not 3 <= target <= 2000:
        return "{}: terajšia hodnota {} je {} ms a o toľko sa zmeniť nedá, nemeň ju a zavolaj technika.".format(
            wrong, knob, int(current_ms))
    return "{}, z {} ms na {} ms.".format(change, int(current_ms), target)


def offset_alarm(facts):
    """PURE: returns (action, reason, sig) with action in {"OK", "ALARM", "SUPPRESSED"} and `sig` a
    COARSE stamp-free signature the caller throttles on -- same contract as liveness_alarm.

    ALARM iff ALL hold: the stream is LIVE (outputActive True), the heartbeat is FRESH, it is a
    measured (grab succeeded) non-wedged reading carrying a PARSEABLE offset verdict, the SyncNet
    confidence is at/above the floor (the QUALITY gate), AND |offset| >= the threshold. Everything
    else is SUPPRESSED (never a false page), gated in this order so each SUPPRESSED reason is honest:
      - stream not LIVE (off, or unreadable=None) -> the offset arm evaluates only during a live
        stream; off/unknown is owned by the liveness arm's stream gate.
      - heartbeat STALE -> the reading is not current; staleness is the liveness arm's job.
      - not a measured/non-wedged heartbeat (no-signal / TIMEOUT) -> nothing to grade; liveness owns it.
      - no parseable offset (an UNMEASURABLE band/graphics window) -> nothing to rozladit.
      - LOW confidence (< floor) -> unreliable verdict (the 2026-07-26 conf-3.6 garbage) -> never page.
      - |offset| < threshold -> in band -> OK.
    Fail-CLOSED throughout: a missing/garbled fact yields SUPPRESSED, never ALARM."""
    threshold = facts.get("offset_alarm_ms", OFFSET_ALARM_MS_DEFAULT)
    try:
        threshold = abs(float(threshold))
    except (TypeError, ValueError):
        threshold = float(OFFSET_ALARM_MS_DEFAULT)
    conf_floor = facts.get("offset_conf_floor", OFFSET_CONF_FLOOR)
    try:
        conf_floor = float(conf_floor)
    except (TypeError, ValueError):
        conf_floor = OFFSET_CONF_FLOOR

    status = facts.get("heartbeat_status", "")
    live = stream_is_live(facts.get("stream_output_active"))
    fresh = heartbeat_fresh(facts.get("heartbeat_epoch"), facts.get("now"),
                            facts.get("stale_s", STALE_S_DEFAULT))

    if live is not True:
        return ("SUPPRESSED",
                "stream nevysiela alebo sa stav neda precitat -- offset alarm sa vyhodnocuje len "
                "pocas ZIVEHO streamu",
                "not-live")
    if not fresh:
        return ("SUPPRESSED",
                "heartbeat nie je cerstvy -- offset nie je aktualny (staleness riesi liveness arm)",
                "stale")
    if not is_measured_heartbeat(status) or status_is_wedged(status):
        return ("SUPPRESSED",
                "ziadne cerstve meranie (no-signal / TIMEOUT) -- offset arm nema co hodnotit "
                "(riesi liveness arm)",
                "not-measured")
    # A silent measured heartbeat is the liveness arm's no-audio case -- the offset arm DEFERS so the
    # two arms stay strictly mutually exclusive (a confident SyncNet offset against digital silence is
    # self-contradictory anyway: SyncNet emits UNMEASURABLE with no face/lip lock there, which
    # parse_offset already rejects below -- this gate closes the synthetic silent+verdict double-page).
    if not audio_present(status):
        return ("SUPPRESSED",
                "meracia audio linka je TICHA -- rozladenie neposudzujem, no-audio riesi liveness arm",
                "silent")
    offset_ms, conf = parse_offset(status)
    if offset_ms is None or conf is None:
        return ("SUPPRESSED",
                "okno bez offset verdiktu (band/graphics segment) -- nie je co rozladit",
                "no-verdict")
    if conf < conf_floor:
        return ("SUPPRESSED",
                "meranie ma nizku spolahlivost (conf {:g} < {:g}) -- verdikt nie je doveryhodny".format(
                    conf, conf_floor),
                "low-conf")
    if abs(offset_ms) < threshold:
        return ("OK",
                "A/V je v tolerancii (offset {:+d} ms < {:g} ms, conf {:g})".format(
                    offset_ms, threshold, conf),
                "ok")
    since = facts.get("knob_since")
    if since is not None and facts.get("heartbeat_epoch") < since + KNOB_SETTLE_S:
        return ("SUPPRESSED",
                "oneskorenie obrazu sa prave zmenilo -- toto meranie je este z doby pred zmenou",
                "knob-changed")
    # the operator sentence is made here, never copied from the dev2 record: dev2 does not know the
    # current delay (and may still run an older text).
    reason = knob_advice(offset_ms, facts.get("knob_input"), facts.get("knob_ms"))
    return ("ALARM", reason, "offset")
