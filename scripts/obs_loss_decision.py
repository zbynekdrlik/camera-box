"""issue 1553 -- the pure decision core of the dev1 OBS loss pager (scripts/obs-loss-alert-watchdog.py).

The 22.11.2026 service lost JPEG XS slices on every PP camera for hours, and the only loss read was
done by hand in an interactive session that ran out mid-service. Every OBS box already serves its
per-connection loss counters over HTTP (`GET :8899/video-connections.json`, scripts/
bundle_state_video.py): cumulative per connection since `counters_since`, the OBS run named by
`run_id`. This module turns two successive reads of one box into pages, with no I/O:

  * LOSS = the DELTA of the loss counters of an INPUT connection since the previous read:
      jxs   jxs_lost_slices, jxs_concealed, jxs_undecodable, jxs_dropped_unread, relocks
      dante rx_loss, rx_holes, rebootstraps
      ndi   relocks (the genlock FIFO relocked)
    `underruns` / `dropped_due` are not loss: an input whose source is off underruns every frame.
  * RESTART = a new `run_id`, a changed `counters_since` or a counter that went backwards: the
    connection is re-baselined, never paged for the reset.
  * SETTLE (owner 1.12.2026: an OBS start is not counted, only the settled state): a delta counts
    only when the read it is measured FROM was taken at least SETTLE_S after the OBS run start and
    after the connection's own `counters_since` (box clock against box clock).
  * EPISODE per box: the first loss opens one and pages; loss that goes on pages again at most once
    per REPAGE_S (production-critical: the owner hears it while it lasts, watchdog-notify-dedup.md);
    QUIET_S without loss closes it with a machine-channel RECOVERY line (never a page, rule 2). A page
    that could not be delivered is retried on the next pass (`last_page` moves only when the caller
    confirms the send), and an episode whose first page never went out does not close.
  * UNREACHABLE: a GRADED box (an `always` row, or a `traveling` row that is home -- its OBS-WS
    answers) whose endpoint fails UNREACH_CONFIRM passes in a row pages once per outage; a box never
    seen answering pages only after UNREACH_NEVER_SEEN passes. A traveling box that is not home is
    AWAY, log only, and its failure count restarts (the obs-fleet convention, obs-fleet-list.md).

`step()` returns (new_state, actions). An action is ("log", line) or ("page", kind, check, body):
kind "loss" / "unreachable" names what the caller records once the send succeeded
(`mark_paged(state, kind, now)`). The check is the airuleset `page:<check>` name ([a-z0-9][a-z0-9.-]*).
`valid_state()` tells a state entry this module wrote from a damaged one.
"""
from __future__ import annotations

import copy
import datetime as _dt
import re
from dataclasses import dataclass

LOSS_FIELDS = {
    "jxs": ("jxs_lost_slices", "jxs_concealed", "jxs_undecodable", "jxs_dropped_unread", "relocks"),
    "dante": ("rx_loss", "rx_holes", "rebootstraps"),
    "ndi": ("relocks",),
}
# what a loss on that kind of connection means for the operator (the page text is Slovak)
_KIND_WORD = {"jxs": "obrazu", "ndi": "obrazu", "dante": "zvuku"}
_SHORT = {"jxs_lost_slices": "lost_slices", "jxs_concealed": "concealed", "jxs_undecodable": "undecodable",
          "jxs_dropped_unread": "dropped_unread"}
_CHECK_BAD = re.compile(r"[^abcdefghijklmnopqrstuvwxyz0123456789.-]+")


@dataclass(frozen=True)
class Config:
    settle_s: float = 60.0
    quiet_s: float = 600.0
    repage_s: float = 600.0
    unreach_confirm: int = 2
    unreach_never_seen: int = 10


def fresh_state() -> dict:
    return {"run_id": None, "conns": {},
            "reach": {"ok_seen": False, "fails": 0, "down_since": None, "paged": False},
            "episode": None}


def valid_state(st) -> bool:
    """True when ST has the shape fresh_state() / step() write (a damaged entry is reset, not run)."""
    try:
        r, conns, ep = st["reach"], st["conns"], st["episode"]
        down = r["down_since"]
        ok = (isinstance(r, dict) and isinstance(r["fails"], int) and isinstance(r["ok_seen"], bool)
              and isinstance(r["paged"], bool) and isinstance(conns, dict)
              and (isinstance(down, (int, float)) if (r["fails"] > 0 or r["paged"]) else down is None)
              and all(isinstance(c, dict) and isinstance(c["counters"], dict) and "since" in c
                      and "read_at" in c
                      and all(type(v) is int for v in c["counters"].values()) for c in conns.values()))
        if ok and ep is not None:
            ok = (isinstance(ep, dict) and isinstance(ep["totals"], dict) and isinstance(ep["labels"], dict)
                  and isinstance(ep["kinds"], list) and all(k in _KIND_WORD for k in ep["kinds"])
                  and all(isinstance(ep[k], (int, float)) for k in ("start", "last_loss"))
                  and (ep["last_page"] is None or isinstance(ep["last_page"], (int, float))))
        return bool(ok) and "run_id" in st
    except (KeyError, TypeError, AttributeError):
        return False


def parse_ts(value):
    """An ISO-8601 timestamp with offset -> epoch seconds; None for a missing/unparseable value."""
    if not isinstance(value, str) or not value:
        return None
    try:
        ts = _dt.datetime.fromisoformat(value)
    except ValueError:
        return None
    if ts.tzinfo is None:
        return None
    return ts.timestamp()


def check_name(box: str, suffix: str = "") -> str:
    """The airuleset page check name for BOX: lower case, anything outside [a-z0-9.-] -> '-', at
    most 64 characters with SUFFIX kept whole (a long box name is cut, never the suffix)."""
    room = 64 - len("obs-loss-") - len(suffix)
    part = _CHECK_BAD.sub("-", box.lower()).strip("-")[:room].rstrip("-")
    return f"obs-loss-{part}{suffix}"


def _counters(conn: dict) -> dict:
    out = {}
    for field in LOSS_FIELDS[conn["kind"]]:
        v = conn.get(field)
        if isinstance(v, int) and not isinstance(v, bool):
            out[field] = v
    return out


def _label(cid: str, conns_meta: dict) -> str:
    return conns_meta.get(cid) or cid


def _fmt_deltas(deltas: dict, meta: dict) -> str:
    parts = []
    for cid in sorted(deltas):
        fields = ", ".join(f"{_SHORT.get(f, f)} +{n}" for f, n in sorted(deltas[cid].items()))
        parts.append(f"{_label(cid, meta)}: {fields}")
    return "; ".join(parts)


def _what(kinds: set) -> str:
    words = sorted({_KIND_WORD[k] for k in kinds}, key=lambda w: w != "obrazu")
    return " aj ".join(words)


def _clock(epoch: float, tz) -> str:
    return _dt.datetime.fromtimestamp(epoch, tz).strftime("%d.%m. %H:%M:%S")


def mark_paged(state: dict, kind: str, now: float) -> None:
    """Record a DELIVERED page (the caller calls it after the send succeeded)."""
    if kind == "loss" and state.get("episode") is not None:
        state["episode"]["last_page"] = now
    elif kind == "unreachable":
        state["reach"]["paged"] = True


def _close_quiet_episode(st: dict, box: str, now: float, cfg: Config, tz, actions: list) -> None:
    ep = st["episode"]
    if ep is not None and ep["last_page"] is not None and now - ep["last_loss"] >= cfg.quiet_s:
        actions.append(("log", f"RECOVERY: {box} no loss for {int(now - ep['last_loss'])} s since "
                               f"{_clock(ep['last_loss'], tz)} -- episode from {_clock(ep['start'], tz)} "
                               f"closed, totals {_fmt_deltas(ep['totals'], ep.get('labels', {}))} "
                               f"(machine-channel only, issue 1553)"))
        st["episode"] = None


def _unreachable(st, box, graded, error, now, cfg, tz, actions):
    r = st["reach"]
    if not graded:
        actions.append(("log", f"{box}: AWAY (traveling box not home: {error}) -- no page"))
        r.update({"fails": 0, "down_since": None, "paged": False})
        return
    r["fails"] += 1
    if r["down_since"] is None:
        r["down_since"] = now
    need = cfg.unreach_confirm if r["ok_seen"] else cfg.unreach_never_seen
    if r["fails"] < need:
        actions.append(("log", f"{box}: unreadable pass {r['fails']}/{need} ({error})"))
        return
    if r["paged"]:
        actions.append(("log", f"{box}: still unreachable ({error}), already paged"))
        return
    body = (f"🚨 {box}: :8899/video-connections.json sa nedá prečítať od {_clock(r['down_since'], tz)} "
            f"({error}) -- stráženie strát obrazu a zvuku tohto boxu je slepé (issue 1553)")
    actions.append(("page", "unreachable", check_name(box, "-unreachable"), body))


def _diff_connections(st, box, read, cfg, actions):
    """Re-baseline what restarted, return ({conn id: {field: delta}}, {conn id: label}, kinds)."""
    read_at = parse_ts(read.get("read_at"))
    run_start = parse_ts(read.get("run_start"))
    if read.get("run_id") != st["run_id"]:
        if st["run_id"] is not None:
            actions.append(("log", f"{box}: new OBS run {read.get('run_id')!r} (was {st['run_id']!r}) "
                                   f"-- re-baselined, the reset is not loss"))
        st["conns"] = {}
        st["run_id"] = read.get("run_id")
    old = st["conns"]
    new, deltas, labels, kinds = {}, {}, {}, set()
    for conn in read.get("connections", []):
        if not isinstance(conn, dict) or conn.get("direction") != "in" or conn.get("kind") not in LOSS_FIELDS:
            continue
        cid = conn.get("id")
        if not isinstance(cid, str):
            continue
        cur = _counters(conn)
        since = conn.get("counters_since")
        new[cid] = {"since": since, "read_at": read.get("read_at"), "counters": cur}
        base = old.get(cid)
        if base is None:
            continue
        if base["since"] != since or any(cur.get(f, 0) < v for f, v in base["counters"].items()):
            actions.append(("log", f"{box}: {cid} restarted (counters_since {base['since']} -> {since}) "
                                   f"-- re-baselined"))
            continue
        # a field absent from the base (first seen now) becomes its base, never a whole-run delta
        d = {f: v - base["counters"][f] for f, v in cur.items()
             if f in base["counters"] and v - base["counters"][f] > 0}
        if not d:
            continue
        base_at = parse_ts(base["read_at"])
        since_at = parse_ts(since)
        settled = (base_at is not None and read_at is not None
                   and (run_start is None or base_at >= run_start + cfg.settle_s)
                   and (since_at is None or base_at >= since_at + cfg.settle_s))
        if not settled:
            actions.append(("log", f"{box}: {cid} {d} inside the {int(cfg.settle_s)} s start window -- "
                                   f"not counted (owner 1.12.2026)"))
            continue
        deltas[cid] = d
        labels[cid] = conn.get("sink_input") or cid
        kinds.add(conn["kind"])
    st["conns"] = new
    return deltas, labels, kinds


def step(prev, read, error, now: float, box: str, graded: bool, cfg: Config, tz) -> tuple:
    """One pass for one box. READ is the parsed endpoint JSON, or None with ERROR (a reason string)
    when it could not be read; GRADED says an unreadable box pages (an `always` row, or a traveling
    row that is home). Returns (new_state, actions); PREV is never modified."""
    st = copy.deepcopy(prev) if prev else fresh_state()
    actions: list = []
    if read is None:
        _unreachable(st, box, graded, error, now, cfg, tz, actions)
        return st, actions
    r = st["reach"]
    if r["paged"]:
        actions.append(("log", f"RECOVERY: {box} answers again (down since {_clock(r['down_since'], tz)}) "
                               f"-- machine-channel only (issue 1553)"))
    st["reach"] = {"ok_seen": True, "fails": 0, "down_since": None, "paged": False}
    deltas, labels, kinds = _diff_connections(st, box, read, cfg, actions)
    if deltas:
        ep = st["episode"]
        if ep is None:
            ep = st["episode"] = {"start": now, "last_loss": now, "totals": {}, "labels": {},
                                  "kinds": [], "last_page": None}
        else:
            actions.append(("log", f"{box}: loss continues in the episode from {_clock(ep['start'], tz)}: "
                                   f"{_fmt_deltas(deltas, labels)}"))
        ep["last_loss"] = now
        ep["labels"].update(labels)
        ep["kinds"] = sorted(set(ep["kinds"]) | kinds)
        for cid, d in deltas.items():
            tot = ep["totals"].setdefault(cid, {})
            for f, n in d.items():
                tot[f] = tot.get(f, 0) + n
    else:
        _close_quiet_episode(st, box, now, cfg, tz, actions)
    ep = st["episode"]
    if ep is not None and (ep["last_page"] is None or (deltas and now - ep["last_page"] >= cfg.repage_s)):
        again = "" if ep["last_page"] is None else f"stále trvá, posledná strata {_clock(ep['last_loss'], tz)}; "
        body = (f"🚨 {box}: strata {_what(set(ep['kinds']))} od {_clock(ep['start'], tz)} -- {again}"
                f"spolu {_fmt_deltas(ep['totals'], ep['labels'])} (issue 1553)")
        actions.append(("page", "loss", check_name(box), body))
    return st, actions
