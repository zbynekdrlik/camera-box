#!/usr/bin/env python3
"""Issue 1624 -- a YouTube ingest death inside the measured recording, and 0 lost / repeated frames around it.

restreamer's av-gate session can cut one live ingest of "e2e rtmp" (`primary` or `backup`), the death of
17.12.2026 (restreamer issue 467). The stage's watch does it once per ingest during the recording. The
judged windows leave out the seconds around each camera cut, so TILES are judged beside them: windows that
follow each other without a hole from the first camera cut to the end of the last segment. Their inner
borders lie in the middle of the segments, so every camera cut is inside a tile. The painter never restarts
in the E2E and a tick the rig itself repeated cancels out, so a tile over a cut is judged like any window
(three stored release runs of 21. and 22.12.2026: 0 dup / 0 skip / 0 unjudged over the whole 301 s).

Pure logic, shared by the orchestrator (dev1) and the verdict tool (the measurement host).
"""
INGESTS = ("primary", "backup")
TILE_TAIL_S = 2.0      # the last tile ends before the StopStream
# How long before a cut the pictures were captured that it hits: restreamer sends behind its 120 s buffer. Measured
# 122 to 126 s (23.12.2026, both deaths) and 126 to 130 s (22.12.2026, restreamer issue 476), with room on both sides.
SENT_BEHIND_S = (110.0, 135.0)
BORDER_SLACK_S = 0.01  # two tiles whose borders differ by less have no hole between them


def parse_plan(text):
    """'primary:90,backup:190' -> [(ingest, seconds after the recording start)]; '' -> []."""
    out = []
    for part in filter(None, (p.strip() for p in (text or "").split(","))):
        ingest, _, at = part.partition(":")
        if ingest not in INGESTS:
            raise ValueError(f"unknown ingest {ingest!r} in the fault plan (one of {', '.join(INGESTS)})")
        out.append((ingest, float(at)))
    return out


def due(plan, faults, record_start, now):
    """The next planned ingest whose time has come and which was not tried yet, or None."""
    tried = {f.get("ingest") for f in faults or []}
    return next((i for i, at in plan if i not in tried and now >= record_start + at), None)


def tiles_from_schedule(schedule, tail_s=TILE_TAIL_S):
    """[(name, start_s, end_s)] without a hole over the whole sweep; the inner borders are mid-segment."""
    if not schedule:
        return []
    seg = [(int(w["start_ns"]) / 1e9, int(w["end_ns"]) / 1e9) for w in schedule]
    borders = [seg[0][0]] + [(a + b) / 2 for a, b in seg[1:-1]] + [seg[-1][1] - tail_s]
    return [(f"t{k + 1:02d}", a, b) for k, (a, b) in enumerate(zip(borders, borders[1:]))]


def plan_problems(planned, faults):
    """Why the planned faults did not all happen (each one makes the leg UNKNOWN: nothing was proven)."""
    done = {f.get("ingest"): f for f in faults or []}
    out = []
    for ingest in planned or []:
        f = done.get(ingest)
        if f is None:
            out.append(f"the planned death of the {ingest} ingest never ran")
        elif not f.get("ok"):
            out.append(f"the planned death of the {ingest} ingest failed: {f.get('reason') or 'no reason given'}")
    return out


def around(tiles, utc):
    """The indices of the tiles with the pictures that were being sent at `utc` ([] when a part was not judged)."""
    a, b = utc - SENT_BEHIND_S[1], utc - SENT_BEHIND_S[0]
    if not tiles or a < tiles[0]["start_utc"] or b > tiles[-1]["end_utc"]:
        return []
    return [i for i, t in enumerate(tiles) if t["start_utc"] < b and t["end_utc"] > a]


def judge(tiles, faults, findings):
    """([(kind, message)], the faults with the tiles around them and their counts).

    `tiles` = [{name, start_utc, end_utc, dupskip}] in time order, `faults` = [(ingest, utc)], `findings` =
    the verdict tool's own per-window dup/skip rule (name, dupskip block) -> [(kind, message)]."""
    out, rows = [], []
    for prev, t in zip(tiles, tiles[1:]):
        if abs(t["start_utc"] - prev["end_utc"]) > BORDER_SLACK_S:
            out.append(("UNKNOWN", f"a hole between the tiles {prev['name']} and {t['name']}: not every frame was judged"))
    near = {}
    for ingest, utc in faults:
        idx = around(tiles, utc)
        row = {"ingest": ingest, "utc": utc, "tiles": [tiles[i]["name"] for i in idx], "dup": None, "skip": None}
        counts = [tiles[i]["dupskip"] for i in idx]
        if idx and all(c.get("dup") is not None and c.get("skip") is not None for c in counts):
            row.update(dup=sum(c["dup"] for c in counts), skip=sum(c["skip"] for c in counts))
        if not idx:
            out.append(("UNKNOWN", f"the pictures sent at the death of the {ingest} ingest lie outside the judged recording"))
        for i in idx:
            near.setdefault(i, []).append(ingest)
        rows.append(row)
    if faults and not tiles:
        out.append(("UNKNOWN", "an ingest was cut but no tile was judged"))
    for i, t in enumerate(tiles):
        where = f"{t['name']}" + (f" (the {' and '.join(near[i])} ingest died while this was sent)" if i in near else "")
        out += findings(where, t["dupskip"])
    return out, rows
