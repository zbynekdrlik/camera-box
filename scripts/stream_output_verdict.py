#!/usr/bin/env python3
"""Issue 1575 -- the live "stream output zero-loss" verdict: what LEAVES the stream OBS and what each
consumer receives, graded over a sliding window of minutes.

Owner 6.12.2026: "nemame ziadne meranie overovanie za stream obs aj ked aj tam je napojenych viacero
citacov ako je restreamer/vlc". On 5.12 the stream output stuttered ~18 min (render lagged 1831 frames,
`JXS PGM src` relocked 174x / dropped 1920, GPU capped at 780 MHz) while every check read the input side.

This module is PURE: `grade(payload)` takes the window the on-box collector
(scripts/bundle_state_output.py, served at `:8899/stream-output.json`) keeps in memory and returns the
verdict. The server embeds the verdict in the payload; dev1 consumers (rig-mode.sh event, the E2E
`[0/8]` preflight) re-grade the fetched window with the SAME function (`check --url`), so the grading
never lives in two places.

Stages (each `ok` / `fault` / `unknown` / `idle` / `n/a`):
  render         program-render-audit windows: lagged > 0, render_fps under target, avg over the frame budget
  program_input  the stream program input(s) while they receive: relocks / underruns / dropped_due /
                 late_holds / backward_regime_ticks deltas, JPEG XS lost / concealed / undecodable slices,
                 a source restart
  gpu            any clock-event throttle reason active, or not P0 under load (issue 1569 ROZHODNUTE)
  audio          the `#800 mix` mixed_late count rose (an audible hole in the mix)
  restreamer     restreamer's own ingest counters: arrival gaps, source-ts jumps / dropped frames,
                 a publisher reconnect, a restreamer restart -- idle while nothing is published
  vlc            the stream monitor's VLC: lost pictures / audio buffers, demux corrupted / discontinuity
                 -- idle while it is not playing

  ndi_output     OBS's NDI output(s): a frame it was handed and did not send (issue 1553) -- idle while no
                 receiver is connected; quiet or offered no frames while received = unknown
  encoders       frames OBS rendered that never reached an encoder (`skipped=` of program-render-audit, obs
                 v0.4.107): missing from the stream or the recording. An OBS without the count = unknown
  network        the network card of the box: it left the bus (a USB card, 17.12.2026) or lost its link

Verdict: FAIL when any stage is `fault`; else UNKNOWN when any graded stage is `unknown` or the window
covers less than MIN_WINDOW_S; else PASS. `scope` is `end_to_end` only when restreamer AND vlc are `ok`
(the stream is live and both consumers received it clean); otherwise `box_only` -- never claim the stream
"clean" from a box_only PASS (the report rule, .claude/rules/stream-output-verdict.md).

CLI (dev1):
  stream_output_verdict.py check --url http://<box>:8899/stream-output.json [--require-end-to-end]
stdout = one JSON line (the verdict); exit 0 PASS, 1 FAIL, 2 UNKNOWN (also: unreachable, bad JSON, and a
box_only PASS under --require-end-to-end). A 404 (the server answers but does not serve the window: the
live counter is missing, e.g. a tree not redeployed) is a FAIL, exit 1 (issue 1553, owner 8.12.2026: a
feature counts only with its live counter present).
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.request

SCHEMA = 1
WINDOW_S = 300.0                 # the sliding window the collector keeps (minutes, never one 10 s read)
MIN_WINDOW_S = 120.0             # a shorter covered window is UNKNOWN
OBS_START_SETTLE_S = 60.0        # owner 1.12.2026: an OBS start is not counted, only the settled state
RENDER_FPS_SLACK = 0.5           # render_fps this far under target_fps = the render fell behind
PROGRAM_INPUTS = ("JXS PGM src", "NDI 2ME PGM")   # the stream box's program feeds (one is active)
AUDIT_LOSS_FIELDS = ("relocks", "underruns", "dropped_due", "late_holds", "backward_regime_ticks")
JXS_LOSS_FIELDS = ("lost_slices", "concealed", "undecodable")
GPU_THROTTLE_REASONS = ("sw_power_cap", "sw_thermal_slowdown", "hw_slowdown", "hw_thermal_slowdown",
                        "hw_power_brake_slowdown")
# ROZHODNUTE 7.12.2026 (issue 1569): real throttling is graded, never the P-state label. A laptop driver keeps
# P4 at low load with a high clock (strih-snv 2107 of 3090 MHz at 25 %) and takes P0 by itself at ~30 %; the
# 5.12 failure was 780 of 3105 MHz under load (a quarter of the max).
GPU_LOAD_PCT = 10                # "under load": the graphics clock is only graded above this
GPU_MIN_CLOCK_FRACTION = 0.5     # under load, a graphics clock below this share of the GPU's own max = a fault
RESTREAMER_LOSS_FIELDS = ("arrival_gaps", "source_ts_jumps", "dropped_frames")
VLC_LOSS_FIELDS = ("lostpictures", "lostabuffers", "demuxcorrupted", "demuxdiscontinuity")
NDI_OUTPUT_QUIET_S = 30.0        # OBS writes an output's line every 5 s
STAGES = ("render", "program_input", "gpu", "audio", "restreamer", "vlc", "ndi_output", "encoders", "network")

OK, FAULT, UNKNOWN, IDLE, NA = "ok", "fault", "unknown", "idle", "n/a"


def _stage(status, detail):
    return {"status": status, "detail": detail}


def _num(v, default=0.0):
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def _rows(rows, lo):
    """The rows of a list at or after epoch LO, in time order (a non-dict / time-less row is dropped)."""
    out = [r for r in (rows or []) if isinstance(r, dict) and _num(r.get("t"), -1.0) >= lo]
    return sorted(out, key=lambda r: _num(r.get("t")))


def _rises(rows, field):
    """The total rise of a CUMULATIVE counter over consecutive rows; a counter that goes backwards is a
    restart: counting continues from the lower value. Returns (rise, restarts)."""
    rise, restarts, prev = 0, 0, None
    for r in rows:
        if field not in r or r[field] is None:
            continue
        v = _num(r[field])
        if prev is not None:
            if v < prev:
                restarts += 1
            else:
                rise += v - prev
        prev = v
    return int(rise), restarts


def grade_render(rows):
    if not rows:
        return _stage(UNKNOWN, "no program-render-audit line in the window")
    lagged = sum(int(_num(r.get("lagged"))) for r in rows)
    slow = [r for r in rows if _num(r.get("render_fps")) < _num(r.get("target_fps")) - RENDER_FPS_SLACK]
    over = [r for r in rows
            if _num(r.get("target_fps")) > 0 and _num(r.get("avg_frame_ms")) > 1000.0 / _num(r.get("target_fps"))]
    faults = []
    if lagged:
        faults.append(f"render lagged {lagged} frames")
    if slow:
        worst = min(slow, key=lambda r: _num(r.get("render_fps")))
        faults.append(f"render_fps {worst.get('render_fps')} < target {worst.get('target_fps')} in {len(slow)} window(s)")
    if over:
        worst = max(over, key=lambda r: _num(r.get("avg_frame_ms")))
        faults.append(f"avg_frame_ms {worst.get('avg_frame_ms')} over the frame budget in {len(over)} window(s)")
    if faults:
        return _stage(FAULT, "; ".join(faults))
    return _stage(OK, f"{len(rows)} render windows, lagged 0")


def grade_program_input(inputs, jxs, lo):
    faults, active = [], []
    for name in PROGRAM_INPUTS:
        rows = _rows((inputs or {}).get(name), lo)
        received, restarts = _rises(rows, "received")
        if len(rows) < 2 or (received == 0 and not restarts):
            continue
        active.append(name)
        if restarts:
            faults.append(f"'{name}' restarted {restarts}x")
        for field in AUDIT_LOSS_FIELDS:
            d, _ = _rises(rows, field)
            if d:
                faults.append(f"'{name}' {field} +{d}")
        jrows = _rows((jxs or {}).get(name), lo)
        for field in JXS_LOSS_FIELDS:
            s = sum(int(_num(r.get(field))) for r in jrows)
            if s:
                faults.append(f"'{name}' {field} {s}")
    if faults:
        return _stage(FAULT, "; ".join(faults))
    if not active:
        return _stage(UNKNOWN, f"no program input ({', '.join(PROGRAM_INPUTS)}) received frames in the window")
    return _stage(OK, f"{', '.join(active)}: 0 relocks/underruns/drops/late holds")


def grade_gpu(rows):
    good = [r for r in rows if r.get("ok")]
    if rows and all(r.get("absent") for r in rows):
        return _stage(NA, "no NVIDIA GPU on this box")
    if not good:
        err = next((r.get("error") for r in reversed(rows) if r.get("error")), "no GPU read in the window")
        return _stage(UNKNOWN, f"GPU state unread: {err}")
    faults, unproven = [], []
    for r in good:
        active = [x for x in (r.get("reasons") or []) if x in GPU_THROTTLE_REASONS]
        clock, clock_max = _num(r.get("clock_mhz")), _num(r.get("clock_max_mhz"))
        if active:
            faults.append(f"{r.get('pstate')} {r.get('clock_mhz')} MHz capped by {'+'.join(active)}")
        elif r.get("idle") or _num(r.get("util_pct")) < GPU_LOAD_PCT:
            continue   # the driver's own Idle reason (issue 1575, 7.12.2026): scanout only, not a load
        elif clock_max <= 0:
            unproven.append(f"{r.get('pstate')} {r.get('clock_mhz')} MHz under load, max clock unread")
        elif clock < GPU_MIN_CLOCK_FRACTION * clock_max:
            faults.append(f"{r.get('pstate')} {r.get('clock_mhz')} of {r.get('clock_max_mhz')} MHz under load "
                          f"({r.get('util_pct')} %), below half of its max")
    if faults:
        return _stage(FAULT, f"{len(faults)}/{len(good)} reads: {faults[-1]}")
    if unproven:
        return _stage(UNKNOWN, f"{len(unproven)}/{len(good)} reads: {unproven[-1]}")
    last = good[-1]
    return _stage(OK, f"{len(good)} reads, {last.get('pstate')} {last.get('clock_mhz')} MHz, no throttle reason")


def grade_audio(rows):
    if len(rows) < 2:
        return _stage(UNKNOWN, f"{len(rows)} `#800 mix` line(s) in the window, need 2")
    late, _ = _rises(rows, "mixed_late")
    if late:
        return _stage(FAULT, f"audio mix mixed_late +{late} (a member re-anchored = an audible hole)")
    return _stage(OK, f"{len(rows)} mix lines, mixed_late +0")


def grade_restreamer(rows):
    good = [r for r in rows if r.get("ok")]
    if not good:
        err = next((r.get("error") for r in reversed(rows) if r.get("error")), "no read in the window")
        return _stage(UNKNOWN, f"restreamer status unread: {err}")
    faults, restarted = [], False
    for field in RESTREAMER_LOSS_FIELDS:
        d, restarts = _rises(good, field)
        restarted = restarted or restarts > 0
        if d:
            faults.append(f"{field} +{d}")
    states = [bool(r.get("connected")) for r in good]
    if restarted and any(states):
        faults.append("restreamer restarted (its counters went back) while receiving")
    seen, dropped = False, False
    for s in states:
        if s and dropped:
            faults.append("the publisher dropped and reconnected")
            break
        seen = seen or s
        dropped = dropped or (seen and not s)
    if faults:
        return _stage(FAULT, "; ".join(faults))
    if any(states) and not states[-1]:
        # a stop inside the window: a deliberate end or a loss -- never a pass until the window is clear
        return _stage(UNKNOWN, "the publisher stopped inside the window (a deliberate stop or a loss)")
    if not states[-1]:
        return _stage(IDLE, "nothing is published to restreamer")
    return _stage(OK, f"{len(good)} reads, receiving, 0 gaps / jumps / dropped frames")


def grade_vlc(rows, restreamer_rows=()):
    good = [r for r in rows if r.get("ok")]
    if not good:
        err = next((r.get("error") for r in reversed(rows) if r.get("error")), "no read in the window")
        return _stage(UNKNOWN, f"VLC monitor state unread: {err}")
    pub = [r for r in restreamer_rows if r.get("ok")]
    published_throughout = bool(pub) and all(r.get("connected") for r in pub)
    faults, broke = {}, 0
    for a, b in zip(good, good[1:]):
        if a.get("state") != "playing" or b.get("state") != "playing" or a.get("starts") != b.get("starts"):
            # A VLC that leaves `playing` or restarts while the stream stayed published lost the stream
            # (the operator hears the hole); with the publisher gone the restreamer stage owns it.
            if a.get("state") == "playing" and published_throughout:
                broke += 1
            continue
        sa, sb = a.get("stats") or {}, b.get("stats") or {}
        for field in VLC_LOSS_FIELDS:
            d = _num(sb.get(field)) - _num(sa.get(field))
            if d > 0:
                faults[field] = faults.get(field, 0) + int(d)
    if broke:
        faults["stopped or restarted while published"] = broke
    if faults:
        return _stage(FAULT, "VLC " + ", ".join(f"{k} +{v}" for k, v in sorted(faults.items())))
    if good[-1].get("state") != "playing":
        return _stage(IDLE, f"VLC is {good[-1].get('state') or '?'}, not playing")
    return _stage(OK, f"{len(good)} reads, playing, 0 lost pictures / audio buffers / demux errors")


def grade_ndi_output(outputs, lo, now):
    """OUTPUTS: {name: the rows of its `genlock-ndi-output audit` lines}. `dropped` = offered and never sent."""
    faults, unknown, received = [], [], []
    for name, all_rows in sorted((outputs or {}).items()):
        rows = _rows(all_rows, lo)
        if not rows:
            continue
        dropped, _ = _rises(rows, "dropped")
        if dropped:
            faults.append(f"'{name}' dropped +{dropped}")
        count = int(_num(rows[-1].get("connections")))
        if count < 1:
            continue
        received.append(f"'{name}' {count} receiver{'s' if count > 1 else ''}")
        quiet = now - _num(rows[-1].get("t"))
        if quiet > NDI_OUTPUT_QUIET_S:
            unknown.append(f"'{name}' was received and is silent for {quiet:.0f} s (stopped, or OBS hangs)")
        elif len(rows) < 2:
            unknown.append(f"'{name}': 1 line in the window, need 2")
        elif not _rises(rows, "offered")[0]:
            unknown.append(f"'{name}' is offered no frames")
    if faults:
        return _stage(FAULT, "NDI output " + ", ".join(faults))
    if unknown:
        return _stage(UNKNOWN, "NDI output " + "; ".join(unknown))
    if not received:
        return _stage(IDLE, "nobody receives an NDI output of this OBS")
    return _stage(OK, ", ".join(received) + ", 0 frames dropped")


def grade_encoders(rows):
    counted = [r for r in rows if r.get("skipped") is not None]
    if not counted:
        return _stage(UNKNOWN, "OBS writes no count of the frames its encoders missed (before v0.4.107)")
    skipped = sum(int(_num(r["skipped"])) for r in counted)
    if skipped:
        return _stage(FAULT, f"{skipped} frames never reached an encoder (the stream or the recording lacks them)")
    return _stage(OK, f"{len(counted)} render windows, 0 frames skipped before an encoder")


def network_drops(rows):
    """[(t, card, what)] of the reads in time order. WHAT: "back" = the card left the bus and is there again (a new
    ifindex), "link" = its link was lost, "gone" = it is not there now."""
    drops, prev, gone = [], None, None
    for r in rows:
        if not r.get("ok"):
            gone = r["t"] if gone is None and prev else gone
            continue
        if prev:
            if r.get("ifindex") != prev.get("ifindex") or r.get("iface") != prev.get("iface"):
                drops.append((r["t"], prev["iface"], "back"))
            elif gone is not None or _num(r.get("carrier_changes")) > _num(prev.get("carrier_changes")):
                drops.append((r["t"], prev["iface"], "link"))
        prev, gone = r, None
    if gone is not None:
        drops.append((gone, prev["iface"], "gone"))
    return drops


def grade_network(rows):
    if rows and all(r.get("absent") for r in rows):
        return _stage(NA, "no network card to read on this box")
    if not any(r.get("ok") for r in rows):
        err = next((r.get("error") for r in reversed(rows) if r.get("error")), "no read in the window")
        return _stage(UNKNOWN, f"network card unread: {err}")
    drops = network_drops(rows)
    if not drops:
        last = [r for r in rows if r.get("ok")][-1]
        return _stage(OK, f"{len(rows)} reads, {last['iface']} never dropped")
    said = []
    for what, text in (("back", "left the computer and came back"), ("link", "lost its link")):
        cards = [card for _, card, w in drops if w == what]
        if cards:
            said.append(f"{cards[-1]} {text} {len(cards)}x")
    said += [f"{card} is gone" for _, card, w in drops if w == "gone"]
    return _stage(FAULT, "; ".join(said))


def grade(payload, now=None):
    """The verdict dict for one collector payload (see the module doc)."""
    if not isinstance(payload, dict):
        return {"schema": SCHEMA, "verdict": "UNKNOWN", "scope": "box_only", "pass": False,
                "reasons": ["no stream-output payload"], "stages": {}}
    now = _num(payload.get("now_epoch"), time.time()) if now is None else now
    window = _num(payload.get("window_s"), WINDOW_S)
    lo = now - window
    covered = min(window, now - _num(payload.get("collector_start_epoch"), now))
    settled = max(lo, _num(payload.get("run_start_epoch"), 0.0) + OBS_START_SETTLE_S)
    stream_role = payload.get("role") == "stream"
    stages = {
        "render": grade_render(_rows(payload.get("render"), settled)),
        "program_input": (grade_program_input(payload.get("inputs"), payload.get("jxs"), settled)
                          if stream_role else _stage(NA, "not the stream box")),
        "gpu": grade_gpu(_rows(payload.get("gpu"), lo)),
        "audio": grade_audio(_rows(payload.get("mix"), settled)),
        "restreamer": (grade_restreamer(_rows(payload.get("restreamer"), lo))
                       if stream_role else _stage(NA, "not the stream box")),
        "vlc": grade_vlc(_rows(payload.get("vlc"), lo), _rows(payload.get("restreamer"), lo)) if stream_role else _stage(NA, "not the stream box"),
        "ndi_output": grade_ndi_output(payload.get("ndi_output"), settled, now),
        "encoders": grade_encoders(_rows(payload.get("render"), settled)),
        "network": grade_network(_rows(payload.get("network"), lo)),
    }
    faults = [f"{k}: {v['detail']}" for k, v in stages.items() if v["status"] == FAULT]
    unknowns = [f"{k}: {v['detail']}" for k, v in stages.items() if v["status"] == UNKNOWN]
    if covered < MIN_WINDOW_S:
        unknowns.insert(0, f"window covers {covered:.0f} s < {MIN_WINDOW_S:.0f} s (collector started recently)")
    verdict = "FAIL" if faults else "UNKNOWN" if unknowns else "PASS"
    e2e = stages["restreamer"]["status"] == OK and stages["vlc"]["status"] == OK
    return {"schema": SCHEMA, "verdict": verdict, "pass": verdict == "PASS",
            "scope": "end_to_end" if e2e else "box_only", "window_s": window,
            "covered_s": round(max(covered, 0.0)), "node": payload.get("node"),
            "reasons": faults + unknowns, "stages": stages}


def exit_code(verdict, require_end_to_end=False):
    if verdict.get("verdict") == "PASS":
        return 0 if (verdict.get("scope") == "end_to_end" or not require_end_to_end) else 2
    return 1 if verdict.get("verdict") == "FAIL" else 2


def fetch(url, timeout=10.0):
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check", help="fetch a box's window and grade it")
    c.add_argument("--url", required=True)
    c.add_argument("--timeout", type=float, default=10.0)
    c.add_argument("--require-end-to-end", action="store_true",
                   help="a box_only PASS (nothing streamed) exits 2")
    g = sub.add_parser("grade", help="grade a payload JSON file (- = stdin)")
    g.add_argument("path")
    a = ap.parse_args(argv)
    if a.cmd == "check":
        try:
            payload = fetch(a.url, a.timeout)
        except urllib.error.HTTPError as e:
            if e.code == 404:
                # issue 1553: the server answers but serves no stream-output window, so the live
                # counter is missing: a FAIL (final, no settle wait), never an opt-in note.
                print(json.dumps({"schema": SCHEMA, "verdict": "FAIL", "pass": False, "scope": "box_only",
                                  "reasons": [f"{a.url} 404: the server does not serve the stream-output "
                                              "window (redeploy the bundle-state server tree)"],
                                  "stages": {}}))
                return 1
            print(json.dumps({"schema": SCHEMA, "verdict": "UNKNOWN", "pass": False, "scope": "box_only",
                              "reasons": [f"{a.url} unreadable: HTTP {e.code}"], "stages": {}}))
            return 2
        except (urllib.error.URLError, OSError, ValueError) as e:
            print(json.dumps({"schema": SCHEMA, "verdict": "UNKNOWN", "pass": False, "scope": "box_only",
                              "reasons": [f"{a.url} unreadable: {e}"], "stages": {}}))
            return 2
        v = grade(payload)
        print(json.dumps(v))
        return exit_code(v, a.require_end_to_end)
    text = sys.stdin.read() if a.path == "-" else open(a.path, encoding="utf-8").read()
    v = grade(json.loads(text))
    print(json.dumps(v))
    return exit_code(v)


if __name__ == "__main__":
    sys.exit(main())
