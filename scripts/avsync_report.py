#!/usr/bin/env python3
"""#1331 -- the VERIFIED A/V-sync SESSION report as ONE pure, single-source-of-truth decider.

WHY THIS FILE EXISTS (owner request 18.9.2026): on 17.9. a 90-minute live produced only TWO raw
one-clip messages on Discord (one at conf 3.2, below the SyncNet usability floor), with no statement
that anything was VERIFIED and no aggregation. The owner asked: the live A/V measurement must report
that it VERIFIED (measured continuously across the whole broadcast) and whether it FITS (a median
verdict), not a lone unaggregated clip.

The measurer (scripts/avsync-measure-dev2.sh, dev2, ~90 s cadence) now appends EVERY pass's heartbeat
record to a per-day TSV (`~/avsync/measurements-<YYYY-MM-DD>.tsv`, `<epoch>\\t<status>`). The dev1
watchdog (scripts/avsync-heartbeat-alert-watchdog.sh, ~5 min cadence) fetches those rows and hands
them to THIS decider, which aggregates a live SESSION and returns the Discord messages to post plus
the new report state. The raw one-clip forward (maybe_forward_verdict) is REPLACED by this report.

Architecture: PURE (no ssh, no I/O beyond the CLI wrapper) -- the "pure decision library" shape of
scripts/avsync_lineup.py / scripts/avsync_freshness.py. `decide(rows, state, now_epoch)` takes the
already-fetched rows + the previous report state and returns `(messages, new_state)`; it is
IDEMPOTENT -- calling it again with the same rows emits nothing new. The confidence floor and the
in-band alarm threshold are IMPORTED from avsync_lineup.py (never retyped -- one source of truth).

Vocabulary (from avsync-watchdog.ps1 / av_sync_measure.py, verified in avsync_lineup.py's header):
  a ROW is `<epoch>\\t<status>`; a MEASURED row's status starts with "measured: " (grab succeeded);
  a CONFIDENT clip parses "AV offset ±N fr (±X ms) conf C" with C >= OFFSET_CONF_FLOOR (4.0);
  everything else in a session (UNMEASURABLE band/graphics windows, low-conf clips) is "nemerateľné".

Issue 1441 (owner 28.10.2026: "nech to nebol spam ale len podstatne hlasky"): the 20-min PERIODIC
post and the 1st-clip START post are gone. A session posts at most:
  FIRST VERDICT -- once, the first time the 20-min window holds >= 3 confident clips;
  CHANGE        -- each SEDÍ<->NESEDÍ flip after that, once, and (issue 1591) a still wrong A/V once
                   more after the operator changed the delay, with the new target;
  BLIND         -- (issue 1591) once per delay change that nobody could measure for WINDOW_S; the next verdict
                   is then posted even if unchanged. Without a change it stays silent: songs with no speaking
                   face last longer than that at every service (28.10.2026: over an hour);
  END           -- one summary when the session stops.
And only a PRODUCTION session posts at all (`production`: the caller's per-pass reading of the
venue -- SNV = rig EVENT mode, PP = every measured session, since the measurer only gets a clip
while stream-pp streams). A session latches production once any pass inside it read "yes" or
"unknown" (an unreadable mode never silences a real broadcast); a session that only ever read "no"
(SNV TEST-mode development streams) posts nothing, not even its END.

CLI: avsync_report.py --state <json file> --rows <tsv file> [--now EPOCH] [--knob-input NAME]
  [--pins-state FILE --pins-box BOX] [--production yes|no|unknown]
  Reads the rows TSV + the JSON state, prints one message per line (UTF-8), REWRITES the state file
  in place, exits 0. A missing/garbled state file starts fresh; a missing rows file = no rows.
"""

import argparse
import json
import math
import os
import sys
from datetime import datetime

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

# Single source of truth for the confidence floor + the in-band threshold + the offset parser --
# imported from the #813 decider, NEVER retyped (a divergence here would grade clips differently
# from the run-time alarm arm that shares the same heartbeats).
from avsync_lineup import (  # noqa: E402
    KNOB_SETTLE_S,
    OFFSET_ALARM_MS_DEFAULT,
    OFFSET_CONF_FLOOR,
    is_measured_heartbeat,
    knob_advice,
    parse_offset,
)
from obs_onair_change import read_pin  # noqa: E402

try:
    from zoneinfo import ZoneInfo

    _TZ = ZoneInfo("Europe/Bratislava")
except Exception:  # pragma: no cover -- no tzdata: fall back to naive local time (still HH:MM)
    _TZ = None

# A session boundary: a gap of this many seconds WITHOUT a measured row starts a new session and
# (after >= 1 measured row) ends the current one. 600 s = 10 min, comfortably above the ~90 s
# measurement cadence, so an ordinary between-clip gap never splits a live broadcast.
SESSION_GAP_S = 600
# The trailing window the first-verdict/change verdict is computed over (20 min).
WINDOW_S = 1200
# The window verdict needs at least this many CONFIDENT clips to be a real verdict (never a lone clip).
MIN_CONFIDENT = 3
# issue 1591: the p10..p90 spread above which the live message adds its "neistota" note (two 40 ms
# SyncNet frames; the 12.12.2026 window spread over 64 ms is ordinary).
WIDE_SPREAD_MS = 80

DEFAULT_STATE = {
    "session_start": None,       # epoch of the current session's first measured row (None = idle)
    "production": False,         # issue 1441: the current session was read as a production (latched)
    "last_measured_epoch": None, # epoch of the last measured row seen (session-end detection)
    "last_verdict": None,        # "SEDI" | "NESEDI" | None -- last DEFINITE window verdict POSTED
    "last_verdict_at": None,     # issue 1591: when it was posted (a later delay change re-posts NESEDI)
    "blind_at": None,            # issue 1591: when a delay change was last called unverified
    "end_posted": True,          # the END message has been posted for the current/last session
    # Observability only: the max row epoch processed so far. NOT consumed for dedup (idempotency
    # comes entirely from the session state machine above, which re-derives from all fetched rows);
    # it is available as a fetch cursor for a future "fetch only rows > cursor" optimization (review F3).
    "last_row_epoch": None,
}


def _hm(epoch):
    """HH:MM in Europe/Bratislava local time from a UNIX epoch."""
    if _TZ is not None:
        return datetime.fromtimestamp(int(epoch), _TZ).strftime("%H:%M")
    return datetime.fromtimestamp(int(epoch)).strftime("%H:%M")


def _percentile(sorted_vals, p):
    """PURE: the p-th percentile (0..100) of an already-sorted numeric list, linear interpolation
    between closest ranks (numpy's default 'linear' method). None for an empty list."""
    n = len(sorted_vals)
    if n == 0:
        return None
    if n == 1:
        return float(sorted_vals[0])
    k = (n - 1) * (p / 100.0)
    f = int(math.floor(k))
    c = int(math.ceil(k))
    if f == c:
        return float(sorted_vals[f])
    return sorted_vals[f] * (c - k) + sorted_vals[c] * (k - f)


def _median(vals):
    if not vals:
        return None
    return _percentile(sorted(vals), 50)


class _Row:
    __slots__ = ("epoch", "status", "measured", "offset_ms", "conf", "confident")

    def __init__(self, epoch, status):
        self.epoch = int(epoch)
        self.status = status
        self.measured = is_measured_heartbeat(status)
        self.offset_ms, self.conf = parse_offset(status)
        self.confident = (
            self.measured
            and self.offset_ms is not None
            and self.conf is not None
            and self.conf >= OFFSET_CONF_FLOOR
        )


def _parse_rows(rows):
    """PURE: coerce (epoch, status) pairs into sorted, epoch-deduped _Row objects (a later duplicate
    epoch wins -- overlapping fetches never double-count)."""
    by_epoch = {}
    for epoch, status in rows:
        try:
            e = int(epoch)
        except (TypeError, ValueError):
            continue
        by_epoch[e] = _Row(e, status)
    return [by_epoch[e] for e in sorted(by_epoch)]


def _split_sessions(measured_rows):
    """PURE: split measured rows (sorted by epoch) into sessions on a >= SESSION_GAP_S gap."""
    sessions = []
    cur = []
    for r in measured_rows:
        if cur and (r.epoch - cur[-1].epoch) >= SESSION_GAP_S:
            sessions.append(cur)
            cur = []
        cur.append(r)
    if cur:
        sessions.append(cur)
    return sessions


def _window_verdict(offsets):
    """PURE: (verdict, median) for a list of confident offsets in a window. verdict is
    "SEDI"/"NESEDI" when there are >= MIN_CONFIDENT clips, else None (median may still be returned
    for context, or None when there are no clips)."""
    med = _median(offsets)
    if len(offsets) < MIN_CONFIDENT:
        return None, med
    return ("SEDI" if abs(med) <= OFFSET_ALARM_MS_DEFAULT else "NESEDI"), med


def _after_change(rows, knob_since):
    """PURE (issue 1591): only the rows measured with the CURRENT delay. A clip from before the last
    change (plus the grab + SyncNet lag) must never be combined with the new value."""
    if knob_since is None:
        return rows
    return [r for r in rows if r.epoch >= knob_since + KNOB_SETTLE_S]


def _live_sentence(verdict, offsets, knob_input, knob_ms):
    """PURE: the one sentence of a live verdict + a short note when the clips disagree widely."""
    if verdict == "SEDI":
        return "obraz a zvuk sedia, nič nemeň."
    s = sorted(offsets)
    spread = _percentile(s, 90) - _percentile(s, 10)
    note = ""
    if spread > WIDE_SPREAD_MS:
        note = " (neistota: merania sa líšia o {} ms)".format(int(round(spread)))
    return knob_advice(_median(offsets), knob_input, knob_ms) + note


def _blind_message(now, knob_since, clips):
    """PURE (issue 1591): the delay changed and nobody has measured the result. CLIPS = the usable ones since."""
    return "📐 A/V {}: zmenu oneskorenia z {} sa nedá overiť, za {} minút {} spoľahlivé meranie " \
        "(nevidno tvár, ktorá hovorí). Skontroluj zvuk a obraz sám.".format(
            _hm(now), _hm(knob_since), WINDOW_S // 60, "príliš málo na" if clips else "žiadne")


def _end_message(session_rows, knob_since=None):
    """PURE: the end-of-broadcast summary, a fact with no knob advice (nobody is on air any more).
    A delay changed DURING the session leaves only the clips after it."""
    ss = session_rows[0].epoch
    se = session_rows[-1].epoch
    head = "📐 A/V počas vysielania {}–{}: ".format(_hm(ss), _hm(se))
    changed = knob_since is not None and ss < knob_since + KNOB_SETTLE_S and knob_since <= se
    confident = [r.offset_ms for r in (_after_change(session_rows, knob_since) if changed else session_rows)
                 if r.confident]
    verdict, median = _window_verdict(confident)
    if verdict is None:
        return head + "{} spoľahlivé meranie{}, bez verdiktu.".format(
            "príliš málo na" if confident else "žiadne", " po zmene oneskorenia" if changed else "")
    if verdict == "SEDI":
        return head + "obraz a zvuk sedeli."
    return head + "{} o {} ms.".format(
        "obraz meškal za zvukom" if median > 0 else "zvuk meškal za obrazom", abs(int(round(median))))


PRODUCTION_VALUES = ("yes", "no", "unknown")


def _end_worth_posting(session_rows, st):
    """PURE (issue 1441): the END summary of a production session is posted when the session posted a
    verdict, or ran at least one verdict window (WINDOW_S) without ever reaching one -- a long
    broadcast the measurement could not judge is worth one line; a few-minute blip before the real
    broadcast is not."""
    if not st["production"]:
        return False
    if st["last_verdict"] is not None:
        return True
    return session_rows[-1].epoch - session_rows[0].epoch >= WINDOW_S


def decide(rows, state, now_epoch, knob_input=None, production="yes", knob_ms=None, knob_since=None):
    """PURE: given the fetched rows [(epoch, status)...], the previous report state (a dict), and the
    evaluation time now_epoch, return (messages, new_state). IDEMPOTENT: a second call with the same
    rows and the returned state emits nothing new. See the module docstring for the message kinds.
    knob_input = the venue's stream program VIDEO input the advice names, knob_ms = its current delay
    (None = unreadable: the message gives only the change), knob_since = when that delay last changed
    (issue 1591: older clips do not count, and a verdict that still does not fit is told again with the
    new target). production (issue 1441) = this pass's reading of the venue: "yes",
    "no" or "unknown"; anything else is read as "unknown"."""
    st = dict(DEFAULT_STATE)
    if state:
        st.update({k: state.get(k, DEFAULT_STATE[k]) for k in DEFAULT_STATE})
    now = int(now_epoch)
    if production not in PRODUCTION_VALUES:
        production = "unknown"
    messages = []

    parsed = _parse_rows(rows)
    if parsed:
        st["last_row_epoch"] = parsed[-1].epoch
    measured = [r for r in parsed if r.measured]
    if not measured:
        return messages, st

    sessions = _split_sessions(measured)
    last_session = sessions[-1]
    ss = last_session[0].epoch
    se = last_session[-1].epoch
    live = (now - se) < SESSION_GAP_S

    # (1) A PREVIOUS session that ended without an END yet (a new session has since started).
    if st["session_start"] is not None and not st["end_posted"] and st["session_start"] != ss:
        prev = next((s for s in sessions if s[0].epoch == st["session_start"]), None)
        if prev is not None and _end_worth_posting(prev, st):
            messages.append(_end_message(prev, knob_since))
        st["end_posted"] = True

    # (2) Enter the current session's tracking on a session switch.
    first_look = st["session_start"] != ss
    if first_look:
        st["session_start"] = ss
        st["production"] = False
        st["last_verdict"] = None
        st["last_verdict_at"] = None
        st["blind_at"] = None
        st["end_posted"] = False
    st["last_measured_epoch"] = se

    # (3) Production latch: a pass DURING the live session that reads yes/unknown marks it. A
    # session first seen only after it ended (dev1 was down through it) takes this pass's reading,
    # the closest one there is.
    if production != "no" and (live or not st["end_posted"] and first_look):
        st["production"] = True

    if not live:
        # (4a) Session ended -> END (once), only for a production session.
        if not st["end_posted"]:
            if _end_worth_posting(last_session, st):
                messages.append(_end_message(last_session, knob_since))
            st["end_posted"] = True
        return messages, st

    if not st["production"]:
        return messages, st

    # (4b) Live production -> the FIRST verdict once, then each CHANGE once.
    window = [r for r in last_session if now - WINDOW_S <= r.epoch <= now]
    w_conf = [r.offset_ms for r in _after_change(window, knob_since) if r.confident]
    verdict, _med = _window_verdict(w_conf)
    again = (verdict == "NESEDI" and knob_since is not None and st["last_verdict_at"] is not None
             and knob_since > st["last_verdict_at"])
    if verdict is None:
        if (knob_since is not None and knob_since > ss and now - knob_since >= KNOB_SETTLE_S + WINDOW_S
                and (st["blind_at"] is None or knob_since > st["blind_at"])):
            messages.append(_blind_message(now, knob_since, len(w_conf)))
            st["blind_at"] = now
        return messages, st
    back = st["blind_at"] is not None and st["blind_at"] > (st["last_verdict_at"] or 0)
    if verdict == st["last_verdict"] and not again and not back:
        return messages, st
    if st["last_verdict"] is None:
        head = " (vysielanie)"
    elif verdict != st["last_verdict"]:
        head = ", verdikt sa zmenil"
    elif back:
        head = ", znova sa dá merať"
    else:
        head = ", po zmene oneskorenia to stále nesedí"
    messages.append("📐 A/V overené {}{}: {}".format(
        _hm(now), head, _live_sentence(verdict, w_conf, knob_input, knob_ms)))
    st["last_verdict_at"] = now
    st["last_verdict"] = verdict
    return messages, st


def _read_rows(path):
    rows = []
    if not path or not os.path.exists(path):
        return rows
    with open(path, "r", encoding="utf-8", errors="replace") as fh:
        for line in fh:
            line = line.rstrip("\n").rstrip("\r")
            if not line:
                continue
            parts = line.split("\t", 1)
            if len(parts) != 2:
                continue
            epoch, status = parts
            try:
                rows.append((int(epoch), status))
            except (TypeError, ValueError):
                continue
    return rows


def _read_state(path):
    if not path or not os.path.exists(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_state(path, state):
    tmp = "{}.tmp.{}".format(path, os.getpid())
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(state, fh, ensure_ascii=False, sort_keys=True)
    os.replace(tmp, path)


def main(argv=None):
    import time

    ap = argparse.ArgumentParser(description="#1331 verified A/V-sync session report decider")
    ap.add_argument("--state", required=True, help="path to the JSON report-state file (rewritten)")
    ap.add_argument("--rows", required=True, help="path to the TSV rows file (<epoch>\\t<status>)")
    ap.add_argument("--now", type=int, default=None, help="evaluation epoch (default: time.time())")
    ap.add_argument("--knob-input", default=None,
                    help="the venue's stream program video input, the knob the advice names")
    ap.add_argument("--pins-state", default=None,
                    help="issue 1591: the dev1 OBS pager state holding the knob's current value")
    ap.add_argument("--pins-box", default=None, help="the venue's stream box in that state")
    ap.add_argument("--production", default="yes", choices=PRODUCTION_VALUES,
                    help="issue 1441: is the venue in a production this pass "
                         "(no = development, nothing is posted for the session)")
    args = ap.parse_args(argv)

    now = args.now if args.now is not None else int(time.time())
    rows = _read_rows(args.rows)
    state = _read_state(args.state)
    knob_ms, knob_since = read_pin(args.pins_state, args.pins_box, args.knob_input, now)
    messages, new_state = decide(rows, state, now, knob_input=args.knob_input,
                                 production=args.production, knob_ms=knob_ms, knob_since=knob_since)
    for m in messages:
        sys.stdout.write(m + "\n")
    _write_state(args.state, new_state)
    return 0


if __name__ == "__main__":
    sys.exit(main())
