#!/usr/bin/env python3
"""issue 1485: the Dante program input's continuity over the E2E recording window (strih-snv).

The strih program audio comes into OBS through the `dante_input` source (the obs release's
dante-input.so, a dstack dlink device; its name is the box fact, issue 1570). The device logs one status line every 10 s
(`plugins/dante-input/ffi/src/status.rs` in zbynekdrlik/obs, the obs#1 log contract):

  dante-input status: clock=media holdover=0 gm=<hex>|none polls=N re_anchors=N rx_packets=N rx_loss=N
    rx_gaps=N rx_late=N socket_drops=N blocks=N underruns=N overruns=N delivered_frames=N rx_holes=N
    rx_written_late=N late_blocks=N rebootstraps=N max_process_us=N   (the last five since obs v0.3.0)
    obs_dropped=N max_obs_us=N                                         (since obs v0.4.0: obs_dropped is loss)

Counters are totals since the device started. Audio has the same zero-loss bar as video (ROZHODNUTE
6359382787): over the window from the last status line at or before the START mark to the SECOND status
line after the STOP mark (every block up to the stop is counted by then: the first one can land right
after the stop), any increase of a counter that means audio other than FOH sent FAILs: rx_loss,
rx_holes, underruns (skipped blocks), rx_gaps, socket_drops, rebootstraps, rx_written_late, re_anchors
(the obs project's field meanings, 3.11.2026). rx_late, overruns and late_blocks are timing only and are
reported, never graded: a late packet that cost samples shows in rx_written_late and rx_holes. A line
from a release before v0.3.0 has no rx_holes and reads UNKNOWN. A status line FAILs too, and so does a status line in the window that reads clock=free or holdover=1 (the
device left the media clock), and a `dante-input error:` line in the window. UNKNOWN fails too: no
opening line, a counter that went backwards or a `dante-input start:` inside the window (the device
restarted), delivered_frames that did not move (no audio reached OBS). Owner 18.11.2026: a gated counter
already above 0 on the opening line = a loss EARLIER in this OBS session, FAIL too (`session`).

Owner 1.12.2026 (issue 1569): an OBS START is not counted, only the stabilised working state. The
`session` check measures from the END of the OBS start settle, not from the device start: its baseline is
the gated counters on the first status line at or after the device start (the last `dante-input start:`
line at or before the window) + SETTLE_S (the whole-session video gate's 60 s,
scripts/genlock_session_continuity.py). A loss inside the settle is reported (`start_settle`, "in the OBS
start settle (not graded, owner 1.12.2026)"), never graded; a loss after it FAILs as before. The start
comes from the slice or from `--head-log` (the log's first `dante-input start:` / `status:` lines,
`grep -n` numbered, read by the gate because the slice starts 2000 lines before the window). No start
line, no settle line in the reads, or a settle counter above the opening line (an unseen restart) =
today's strict device-start baseline, named in `start_settle.strict`; a window opening inside the settle
(the E2E never does) = UNKNOWN. Pure; the CLI reads a log slice.

The verdict folds into the E2E's `program_audio_continuity` block (scripts/lib/program-audio-continuity.sh),
so the report and the gate need no second key: `--fold-into BLOCK` writes the Dante result under
`strih_dante` and makes the block's verdict the worse of the two.

issue 1495: the stream box (stream-snv) takes its program from its own Dante device the
same way; `--box stream --device NAME` grades the STREAM OBS log slice and folds the result under
`stream_dante` with `stream Dante:` reasons. The defaults (`strih`, `strih-obs`) are
the issue-1485 run (strih-snv); the E2E always passes `--device` from the box facts, a label only.
"""
import argparse
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from genlock_session_continuity import SETTLE_S  # noqa: E402  the ONE OBS start settle (owner 1.12.2026)

STATUS_MARKER = "dante-input status:"
# Report-only timing signals (issue 1485): the device's re-anchor after a late wake, and dlink's
# once-a-second pump WARN (dstack v0.6.25+). A WARN that lost blocks also raises `rebootstraps` (gated).
TIMING_MARKER = "dante-input timing:"
PUMP_WARN_MARKER = "engine pump lost or overran blocks"
GATED = ("rx_loss", "rx_holes", "underruns", "rx_gaps", "socket_drops", "rebootstraps", "rx_written_late",
         "re_anchors", "obs_dropped")
NAMED = ("rx_late", "overruns", "late_blocks", "rx_packets", "blocks", "delivered_frames")
# issue 1508: obs v0.4.29 (dstack #278) appends `rx_reordered`; a reorder is NOT a loss (the late packet is
# played in its slot), so it is reported when both lines carry it and never gated; an older line lacks it.
# obs v0.4.30 (dstack v0.6.126) appends `start_holes`: the reads before a flow's first packet (the OBS-start
# burst), no longer in rx_holes; reported, never gated (the gate's window never contains an OBS start).
# obs v0.4.103 (dstack v0.6.322) appends `rx_resend_lost` / `rx_resend_recovered`: packets the network lost and
# those that came again in time. A recovered one costs no sound; one that did not come is in rx_loss (gated).
OPTIONAL = ("rx_reordered", "start_holes", "rx_resend_lost", "rx_resend_recovered")
_FIELD_RE = re.compile(r"(?:^|\s)([a-z_]+)=(\S+)")
_TS_RE = re.compile(r"^\d\d:\d\d:\d\d\.\d\d\d: ")
_CLOCK_RE = re.compile(r"^(\d\d):(\d\d):(\d\d\.\d\d\d): ")
_NUMBERED_RE = re.compile(r"^(\d+):(\d\d:\d\d:\d\d\.\d\d\d: .*)$")
START_MARKER = "dante-input start:"


def parse_status(line):
    """A `dante-input status:` line -> its fields {name: text}, else None."""
    i = line.find(STATUS_MARKER)
    if i < 0:
        return None
    return dict(_FIELD_RE.findall(line[i + len(STATUS_MARKER):].rstrip("\r\n")))


def _int(v):
    return int(v) if isinstance(v, str) and re.fullmatch(r"\d+", v) else None


def _text(line):
    m = _TS_RE.match(line)
    return (line[m.end():] if m else line).rstrip("\r\n")


def _secs(line):
    m = _CLOCK_RE.match(line)
    return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3)) if m else None


def _clock(line):
    return line[:12] if _CLOCK_RE.match(line) else "?"


def start_settle(known, opening_abs):
    """owner 1.12.2026: the session baseline at the end of the OBS start settle. `known` = {log line number:
    text} of the `dante-input start:` / `status:` lines read; `opening_abs` = the window's opening status
    line. -> (settle_abs, fields, None) | (None, None, why strict) | ("inside", None, why UNKNOWN)."""
    starts = [a for a, t in known.items() if START_MARKER in t and a <= opening_abs]
    if not starts:
        return None, None, "no `dante-input start:` line at or before the window in the read"
    s_abs = max(starts)
    # one device start prints several `start:` lines: the start is the first of the last run of them
    status_before = [a for a, t in known.items() if STATUS_MARKER in t and a < s_abs]
    prev = max(status_before) if status_before else 0
    s_abs = min(a for a in starts if a > prev)
    t0 = _secs(known[s_abs])
    if t0 is None:
        return None, None, f"the `dante-input start:` line has no time stamp: {_text(known[s_abs])}"
    for a in sorted(k for k in known if k > s_abs):
        f = parse_status(known[a])
        ts = _secs(known[a])
        if f is None or ts is None or (ts - t0) % 86400 < SETTLE_S:
            continue
        if a > opening_abs:
            break
        return a, f, None
    o_t = _secs(known.get(opening_abs, ""))
    if o_t is not None and (o_t - t0) % 86400 < SETTLE_S:
        return "inside", None, (f"the window opens inside the OBS start settle ({SETTLE_S:.0f} s after "
                                f"{_clock(known[s_abs])}): the E2E never starts a window there")
    return None, None, f"no status line {SETTLE_S:.0f} s after the device start ({_clock(known[s_abs])}) in the read"


def parse_head(lines):
    """`grep -n` lines (`N:HH:MM:SS.mmm: text`) -> {N: text}; anything else is ignored."""
    out = {}
    for l in lines or ():
        m = _NUMBERED_RE.match(l.rstrip("\r\n"))
        if m and (STATUS_MARKER in m.group(2) or START_MARKER in m.group(2)):
            out[int(m.group(1))] = m.group(2)
    return out


def unknown_block(reason, retryable=False, device="strih-obs"):
    return {"verdict": "UNKNOWN", "pass": False, "device": device, "counters": {}, "failures": [],
            "unknown_reasons": [reason], "retryable": retryable, "error_lines": []}


def decide(lines, start_idx, end_idx, device="strih-obs", first_line=1, head=None):
    """`lines`: the log text from some line on (log line `first_line`); `start_idx` / `end_idx`: the index of
    the first line written after the window START / STOP mark (the marks are line counts); `head`: the
    log's first start / status lines, `grep -n` numbered (owner 1.12.2026: the OBS start settle)."""
    status = [(i, parse_status(l)) for i, l in enumerate(lines) if STATUS_MARKER in l]
    status = [(i, f) for i, f in status if f is not None]
    opening = [(i, f) for i, f in status if i < start_idx]
    after = [(i, f) for i, f in status if i >= end_idx]
    if not opening:
        return unknown_block("no `dante-input status:` line at or before the window start: the device "
                             "was not running (no ~/.camera-box/dante-input.toml, or its start failed)",
                             device=device)
    if len(after) < 2:
        return unknown_block("the closing `dante-input status:` line (the second one after the stop) is "
                             "not in the log yet", retryable=True, device=device)
    o_i, before = opening[-1]
    c_i, closing = after[1]
    res = {"verdict": "PASS", "pass": True, "device": device, "counters": {}, "failures": [],
           "unknown_reasons": [], "retryable": False, "error_lines": [],
           "interval": {"from": _text(lines[o_i])[:12], "to": _text(lines[c_i])[:12]},
           "report_only": {"timing_lines": 0, "pump_warn_lines": 0}}
    for i in range(o_i + 1, c_i + 1):
        t = _text(lines[i])
        if TIMING_MARKER in t:
            res["report_only"]["timing_lines"] += 1
        if PUMP_WARN_MARKER in t:
            res["report_only"]["pump_warn_lines"] += 1
        if "dante-input start:" in t:
            res["unknown_reasons"].append(f"the device restarted inside the window: {t}")
        if "dante-input error:" in t:
            res["error_lines"].append(t)
    for i, f in status:
        if o_i <= i <= c_i:
            if f.get("clock") != "media":
                res["failures"].append(f"clock={f.get('clock')} (not on the dsync media clock): {_text(lines[i])}")
                break
            if f.get("holdover") != "0":
                res["failures"].append(f"holdover={f.get('holdover')} (the clock poller lost the grandmaster): {_text(lines[i])}")
                break
    for k in GATED + NAMED:
        b, a = _int(before.get(k)), _int(closing.get(k))
        if b is None or a is None:
            res["unknown_reasons"].append(f"`{k}=` is not readable on both sides of the window")
            continue
        if a < b:
            res["unknown_reasons"].append(f"`{k}` went backwards ({b} -> {a}): the device restarted")
            continue
        res["counters"][k] = {"before": b, "after": a, "delta": a - b}
        if k in GATED and a > b:
            res["failures"].append(f"{k} +{a - b}")
    # owner 18.11.2026: the counters are totals since the device started (0 at an OBS start), so a loss
    # EARLIER in this OBS session shows on the opening line -- a rig that lost audio between two E2E
    # windows is not a green rig. Counted once: a window delta is graded above, the session part here.
    # owner 1.12.2026: an OBS START is not counted -- the baseline is the end of the start settle.
    res["session"] = {}
    known = parse_head(head)
    known.update({first_line + i: l for i, l in enumerate(lines) if STATUS_MARKER in l or START_MARKER in l})
    o_abs = first_line + o_i
    s_abs, settle, why = start_settle(known, o_abs)
    st = res["start_settle"] = {"settle_s": SETTLE_S, "counters": {}}
    if s_abs == "inside":
        res["unknown_reasons"].append(why)
        settle = None
    elif settle is not None:
        burst = {k: _int(settle.get(k)) for k in GATED}
        back = [k for k in GATED if burst[k] is not None and _int(before.get(k)) is not None
                and burst[k] > _int(before.get(k))]
        if back:
            why = (f"`{back[0]}` went backwards from the settle line to the window's opening line "
                   f"({burst[back[0]]} -> {_int(before.get(back[0]))}): the device restarted unseen")
            settle = None
        else:
            st["settle_line"] = _clock(known[s_abs])
            st["counters"] = {k: v for k, v in burst.items() if v}
    if settle is None:
        st["strict"] = why
    for k in GATED:
        b = _int(before.get(k))
        if not b:
            continue
        if settle is not None:
            d = b - (_int(settle.get(k)) or 0)
            if d > 0:
                res["session"][k] = d
                res["failures"].append(f"{k} +{d} earlier in this OBS session, after its start settle "
                                       f"({st['settle_line']} .. {_clock(lines[o_i])})")
        else:
            res["session"][k] = b
            res["failures"].append(f"{k}={b} earlier in this OBS session (the device's total since it started)")
    for k in OPTIONAL:
        ob, oa = _int(before.get(k)), _int(closing.get(k))
        if ob is not None and oa is not None and oa >= ob:
            res["counters"][k] = {"before": ob, "after": oa, "delta": oa - ob}
    if res["counters"].get("delivered_frames", {}).get("delta", 1) == 0:
        res["unknown_reasons"].append("delivered_frames did not move: no Dante audio reached OBS in the window")
    if res["error_lines"]:
        res["failures"].append(f"{len(res['error_lines'])} `dante-input error:` line(s) in the window")
    if res["failures"]:
        res["verdict"], res["pass"] = "FAIL", False
    elif res["unknown_reasons"]:
        res["verdict"], res["pass"] = "UNKNOWN", False
    return res


_RANK = {"PASS": 0, "UNKNOWN": 1, "FAIL": 2}


def session_so_far(lines, head=None):
    """issue 1659: what this OBS session has lost up to now, before a run starts, by the rule `decide` applies to it at
    the end: the last status line of `lines` against the end of the OBS start settle (`head` = parse_head's). ->
    ({counter: lost}, last clock) | (None, why)."""
    last = [l for l in lines if parse_status(l) is not None]
    if not last:
        return None, "no `dante-input status:` line in the read"
    end = max(head or {0: ""}) + len(lines) + 1
    known = dict(head or {})
    known[end] = last[-1]
    at, base, _ = start_settle(known, end)
    now = parse_status(last[-1])
    if at == end and (_int(now.get("delivered_frames")) or 0) > 2 * SETTLE_S * 48000:
        base = None   # the head ends inside the settle: the last line is no baseline of itself, count from the start
    lost = {k: (_int(now.get(k)) or 0) - (_int((base or {}).get(k)) or 0) for k in GATED}
    return {k: v for k, v in lost.items() if v > 0}, _clock(last[-1])


def fold(block, dante, box="strih"):
    """The E2E block with the Dante result folded in: `<box>_dante` = the result, the verdict the worse
    of the two, the Dante failures / unknowns named with a `<box> Dante:` prefix (the report lists them)."""
    out = dict(block or {})
    out[f"{box}_dante"] = dante
    if dante.get("verdict") != "PASS":
        out["failures"] = list(out.get("failures") or []) + [f"{box} Dante: {f}" for f in dante.get("failures") or []]
        out["unknown_reasons"] = list(out.get("unknown_reasons") or []) + [
            f"{box} Dante: {u}" for u in dante.get("unknown_reasons") or []]
        v = max((out.get("verdict") or "UNKNOWN", dante.get("verdict") or "UNKNOWN"), key=lambda x: _RANK.get(x, 1))
        out["verdict"], out["pass"] = v, v == "PASS"
    out.setdefault("gates_overall_pass", True)
    return out


def summary_lines(res, box="strih"):
    head = f"{box} Dante program input '{res.get('device') or 'strih-obs'}': {res.get('verdict')}"
    iv = res.get("interval")
    if iv:
        head += f" (status lines {iv.get('from')} .. {iv.get('to')})"
    out = [head]
    c = res.get("counters") or {}
    if c:
        out.append("  deltas: " + " ".join(f"{k}={v['delta']}" for k, v in c.items()))
    if res.get("session"):
        out.append("  earlier in this OBS session: " + " ".join(f"{k}={v}" for k, v in res["session"].items()))
    ss = res.get("start_settle") or {}
    if ss.get("counters"):
        out.append("  in the OBS start settle (not graded, owner 1.12.2026): "
                   + " ".join(f"{k}={v}" for k, v in ss["counters"].items()))
    if ss.get("strict") and res.get("session"):   # named where it decides: a strict session loss
        out.append(f"  session measured from the device start (strict): {ss['strict']}")
    ro = res.get("report_only")
    if ro:
        out.append(f"  timing (report-only): {ro.get('timing_lines', 0)} `dante-input timing:` line(s), "
                   f"{ro.get('pump_warn_lines', 0)} pump WARN line(s)")
    for l in (res.get("error_lines") or [])[:10]:
        out.append(f"  error: {l}")
    out += [f"  FAIL: {f}" for f in res.get("failures") or []]
    out += [f"  UNKNOWN: {u}" for u in res.get("unknown_reasons") or []]
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--log", help="the strih OBS log slice (a file)")
    ap.add_argument("--first-line", type=int, default=1, help="the log line number of the slice's first line")
    ap.add_argument("--head-log", help="the log's first `dante-input start:` / `status:` lines, `grep -n` numbered "
                    "(owner 1.12.2026: the OBS start settle); absent = the slice only")
    ap.add_argument("--start-line", type=int, help="the log's line count at the window start")
    ap.add_argument("--end-line", type=int, help="the log's line count at the window end")
    ap.add_argument("--unknown", help="an UNKNOWN result with this reason (no log read)")
    ap.add_argument("--out", help="write the result JSON here")
    ap.add_argument("--fold-into", help="fold the result into this E2E program-audio block JSON (rewritten)")
    ap.add_argument("--box", choices=("strih", "stream"), default="strih",
                    help="whose OBS log this is (issue 1495: the stream box's own Dante device)")
    ap.add_argument("--device", default="strih-obs", help="the Dante device's name (the result's label)")
    ap.add_argument("--session", action="store_true", help="issue 1659: only what this OBS session lost up to the end "
                    "of --log; rc 1 = something, 0 = nothing, 2 = not readable")
    args = ap.parse_args(argv)
    if args.session:
        text = {}
        for key, path in (("log", args.log), ("head", args.head_log)):
            try:
                with open(path or "", encoding="utf-8", errors="replace") as f:
                    text[key] = f.read().split("\n")
            except OSError:
                text[key] = []
        lost, when = session_so_far(text["log"], parse_head(text["head"]))
        if lost is None:
            print(f"{args.box}: {when}")
            return 2
        if not lost:
            print(f"{args.box}: no sound lost in this OBS session up to {when}")
            return 0
        print(f"{args.box}: this OBS session has lost sound before the run (up to {when}): "
              + " ".join(f"{k}=+{v}" for k, v in lost.items()))
        return 1
    if args.unknown:
        res = unknown_block(args.unknown, device=args.device)
    elif not args.log or args.start_line is None or args.end_line is None:
        ap.error("--log, --start-line and --end-line are required (or --unknown)")
    else:
        try:
            with open(args.log, encoding="utf-8", errors="replace") as f:
                lines = f.read().split("\n")   # newlines only, like `wc -l` / `tail -n +N` on the box
        except OSError as e:
            res = unknown_block(f"the {args.box} log read failed: {e}", device=args.device)
        else:
            if lines and lines[-1] == "":
                lines.pop()
            head = None
            if args.head_log:
                try:
                    with open(args.head_log, encoding="utf-8", errors="replace") as f:
                        head = f.read().split("\n")
                except OSError:
                    head = None   # strict, named by start_settle.strict
            res = decide(lines, args.start_line - args.first_line + 1, args.end_line - args.first_line + 1,
                         device=args.device, first_line=args.first_line, head=head)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            json.dump(res, f, indent=2)
    if args.fold_into:
        try:
            with open(args.fold_into, encoding="utf-8") as f:
                block = json.load(f)
        except (OSError, ValueError):
            block = {"verdict": "UNKNOWN", "pass": False, "gates_overall_pass": True, "failures": [],
                     "unknown_reasons": ["the stream program-audio block was not readable"]}
        with open(args.fold_into, "w", encoding="utf-8") as f:
            json.dump(fold(block, res, box=args.box), f, indent=2)
    print("\n".join(summary_lines(res, box=args.box)))
    return {"PASS": 0, "FAIL": 1}.get(res["verdict"], 2)


if __name__ == "__main__":
    sys.exit(main())
