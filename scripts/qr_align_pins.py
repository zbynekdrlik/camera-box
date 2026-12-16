#!/usr/bin/env python3
"""#1003 -- floor-3 per-run camera aligner: measure the SIMULTANEOUS painter-QR spread across the
on-air strih inputs, derive floor-3 pins, apply, RE-MEASURE, and FAIL the run if it cannot align.

The owner's binding rework mandate (issue 1003, ODMIETNUTÉ + REVERTNUTÉ, 2026-08-20):
  1. The NAJPOMALŠIA (max-transport) camera gets pin 3 (floor); the others get 3 + their RELATIVE
     delivery delta. Alignment compensates only RELATIVE differences -- never absolute depth (the
     rejected 90/160/184 added ~180 ms of needless chain latency).
  2. Deltas must be RE-DERIVED robustly -- many simultaneous rounds, MEDIAN per camera, excluding
     undecodable / underrun outlier rounds (the rejected MEQ single delivery-p50 sample baked in a
     degraded cam1 grabber; a 94 ms delta between identical cards on one switch is nonsense).
  3. cam4 is on-air, so it MUST be in the alignment set (the offline-ack "outside-measured-set"
     covers only the E2E measurement sweep, NOT production alignment).
  4. Alignment is an AUTOMATIC per-run process: measure -> align (floor 3) -> verify -> FAIL if it
     cannot align.

WHY the painter QR is the signal, and why gen_ts_ns is exact:
  The painter QR wire string is `P{run_id}.{frame_id}.{gen_ts_ns}.{crc32}` (vstack:cambox/src/probe/payload.rs).
  ONE camera is optically split to every cam box, so the SAME painted frame reaches all boxes; a
  SIMULTANEOUS barrier `GetSourceScreenshot` of every strih input decodes a DIFFERENT frame per box,
  and gen_ts_ns (the painter's own per-frame emission timestamp, IDENTICAL across boxes for a given
  frame) encodes each box's delivery latency EXACTLY: a box showing an older gen_ts_ns is more
  delayed by that ns difference -- no frame-rate assumption. frame_id spread <= 1 is the owner's
  "ak spravím screenshot, musím vidieť rovnaké monotonic a time v KAŽDOM QR" parity gate.

The floor-3 model: each camera's on-air LATENCY is the age of the painter frame it shows at its
latch instant, latency_i = (t_send_i - gen_ts_ns_i) (t_send = dev1 monotonic ns at request-send;
the barrier equalizes it, and round_deltas compensates the residual stagger cross-clock-safely, the
mv-skew-measurement.md model). m_i = current_pin_i - latency_i; the MAX-transport camera (slowest
chain that owes it to transport, not to its own pin) has the MIN m_i. new_pin_i = 3 + (m_i -
min_k m_k): the min-m camera floors to 3, every other gets 3 + its relative delta, so total latency
equalizes at the MINIMUM (relative-only, never deep). Medianed across rounds for robustness; a
median delta above a sanity bound = a degraded/underrun card -> FAIL rather than ship a deep pin.

DOMAINS (never crossed): this tool writes ONLY the strih per-source genlock_latency_ms_src pins for
the align set it is given. The stream `NDI 2ME PGM` hold (operator A/V-align domain) and imag's 3 ms
floor are NEVER touched -- they are simply never in the align set. Writes go through
apply_latency_pins.apply_pins (read-back-verified, fail-loud, idempotent).

Tier-0: the pure functions (pick_painter_tick, frame_id_spread, round_deltas, robust_deltas,
floor3_pins, sanity_ok, alignment_ok, and the #1160/#1161 outlier-tolerant stable-tail decision
_stable_tail / _stable_tail_start / measure_tail_status) do NO I/O and are unit-tested with no rig
(tests/python/test_qr_align_pins_1003
.py + test_qr_align_tail_1160.py). cv2/threading/obs plumbing is imported LOCALLY inside the live
functions so the pure logic (and its tests) never need a display or a rig.

CLI:
    qr_align_pins.py --host <strih-snv> --sources "NDI cam1,NDI cam2,NDI cam3,NDI cam4" # DRY-RUN
    qr_align_pins.py --host <strih-snv> --sources "..." --execute                       # ALIGN
"""
from __future__ import annotations

import argparse
import collections
import json
import os
import statistics
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

# parse_payload is the PURE, CRC-validating painter-QR decoder already used by mv_skew_snapshot --
# reuse it (never a second copy). mv_skew_snapshot imports cv2/numpy LOCALLY, so this import is safe
# for the pure tests (no display needed).
from mv_skew_snapshot import dominant_run_id, parse_payload  # noqa: E402

DEFAULT_MIN_VALID_ROUNDS = 5
DEFAULT_MIN_PARITY_ROUNDS = 3  # full rounds needed to CONFIRM already-aligned (cheaper than re-derive)
DEFAULT_PARITY_TOL_IDS = 1
# #1160 -- measure to a STABLE TAIL, never the post-restart convergence transient. The rig backlog
# (issue 1145) drains at ~0.3 frame/s, so a fresh restart / receiver reconnect / burn toggle leaves
# a camera MINUTES over the align bound while it catches up; a fixed window judged mid-drain aborts a
# rig whose steady state is healthy seconds later. Keep measuring until the last K rounds are MUTUALLY
# stable (their cross-camera spreads within STABLE_TOL of each other -- the pairwise form, which
# subsumes round-to-round <=1 AND rejects a slow monotonic ramp), then judge the tail ONLY. All the
# verdict thresholds (66 ms sanity, <=1-id parity, min-valid/parity rounds) are UNCHANGED, applied to
# the tail. All calibration, live-re-measurable like the other consts.
# #1161 -- measurement-window ROBUSTNESS: a HEALTHY rig with no convergence transient is stationary
# noise around a center (2-3) with occasional near-band 4/5/1 blips; the width-1 CLEAN band kept
# truncating the stable suffix on every blip, so the tail formed late and the 90 s window ended before
# 5 clean rounds accrued (a healthy rig wrongly FAILED, live E2E 32568491541). Fix: the stable tail is
# now OUTLIER-TOLERANT (a lone near-band spread blip is SKIPPED, not a RESET -- see
# STABLE_OUTLIER_TOL below) and the window is EXTENDED (150 s / 40 rounds) so a late tail (or a real
# issue-1145 backlog transient) has room for a transient-drain + 5 CLEAN rounds. The LENGTH strictness
# is UNCHANGED: min_valid=5 is judged on CLEAN (in-band) rounds only, an outlier NEVER counts toward
# it; a converging backlog / degraded grabber / sawtooth still FAILS (magnitude + count bounds).
DEFAULT_STABLE_TAIL_ROUNDS = 3    # K: consecutive mutually-stable rounds that prove convergence
DEFAULT_STABLE_TOL_IDS = 1        # the tight CLEAN band: in-band spreads lie within this many ids
# #1161 -- a noisy-but-STATIONARY rig (center 2-3, occasional near-band 4/5/1 blips) must not have its
# stable suffix truncated by every ordinary blip. A round that widens the CLEAN band beyond
# STABLE_TOL is a SKIPPABLE outlier (the span continues across it; it never extends the band and never
# counts as a clean round) iff it is within STABLE_OUTLIER_TOL ids of the band AND outliers stay a
# STRICT MINORITY of clean rounds. A FAR outlier (a convergence transient / large swing) or a
# high-frequency near-band cycle is NOT absorbed -> the suffix STOPS, so a degraded rig still FAILS.
DEFAULT_STABLE_OUTLIER_TOL_IDS = 2  # a skippable outlier must be within this many ids of the clean band
DEFAULT_MEASURE_BUDGET_S = 150.0  # total wall-clock bound on the measure phase (never runs away)
DEFAULT_MAX_MEASURE_ROUNDS = 40   # hard round cap (secondary bound; ~3.75 s/round => ~150 s at ~40)
# A median relative delta above this = a degraded/underrun card, NOT a real inter-card difference:
# FAIL rather than ship a deep pin. Must be BELOW the owner's cited "94 ms between identical cards is
# nonsense" (a 100 ms default would silently re-enable the exact rejected deep-pin behavior). 66 ms
# = ~2 frames @30fps -- rejects a 94 ms degraded-card blowout while passing legitimate floor-3
# deltas (the owner's "1-2 frame real spread"; the supervisor's live cam3 delta was ~42 ms).
DEFAULT_MAX_DELTA_MS = 66.0
# #1161 -- the ABSOLUTE achievable-latency ceiling (distinct from the cross-camera SPREAD bound
# above). Floor-aware pins bring the faster cameras UP to the SLOWEST camera's NATURAL arrival
# transport floor -- adding NO net chain latency beyond the physical floor (unlike the rejected
# deep 90/160/184 pins, which deepened the chain PAST its floor). But if that floor is itself so
# high that aligning needs a pin beyond this budget, the transport is the problem, not the
# alignment -> FAIL LOUD (never deep-pin, never widen the bound). 94 ms = the owner's cited
# "94 ms between identical cards is nonsense" line (~3 canvas frames @30fps); the live rig sits
# well under it (arrival floors ~59-76 ms).
DEFAULT_MAX_ABS_LATENCY_MS = 94
DEFAULT_FLOOR_MS = 3          # imag-min-latency floor; the slowest strih camera anchors here
# #1253 -- an arrival floor derived from fewer than this many audit samples is one source-frame off
# (run 1899055119's phantom cam3 "84" = 67 + 16.7 came from samples=2). arrival_floors_from_jitter
# DROPS a floor whose explicit samples < this (mirrors the "omit malformed, never fabricate" rule);
# a MISSING samples count is trusted (only an explicit low count is the known phantom).
MIN_FLOOR_SAMPLES = 3
# #1252 -- the N=2 (60-into-30) lock-phase quantum. The strih canvas is 30 fps and each source is
# 60 fps, so which of the 2 source frames a canvas frame latches shifts a camera's measured present
# age by an integer number of SOURCE frames; over a short (N=2) audit the mean can read one source
# frame off. A cross-camera present-age SPREAD at or below this quantum is presentation-phase jitter
# around zero (the frame_id tail shows the "slowest" camera alternately AHEAD and behind), NOT a real
# transport lag, and the pin lever provably CANNOT close it: the lever only ADDS delay so it can only
# GROW a sub-frame spread (post_residual = pre_residual + pin_delta, proven live on run 1899055119),
# there is no consistent slowest camera to pin against, no pin can go below the 3 ms floor to pull a
# camera earlier, and the measurement itself carries the same +/- one-source-frame quantum so a
# "correction" could not be verified. So a spread within one source frame + hysteresis is
# ALREADY-ALIGNED at the floor-3 achievable limit and must apply NO above-floor pins. This is NOT a
# widening of the same-frame parity bar -- it suppresses the ABOVE-FLOOR PIN PLAN when its own input
# is a sub-frame phantom, and it applies BELOW the 66 ms degraded-grabber sanity bound (a real
# >= 2-source-frame misalignment, or a degraded card, is never quantum-suppressed). 1.5 source frames
# is the discriminator: a spread that rounds to <= 1 source frame is the quantum, >= 2 is real.
SOURCE_FRAME_MS = 1000.0 / 60.0                      # ~16.667 ms (one 60 fps source frame)
DEFAULT_ALIGNED_QUANTUM_MS = 1.5 * SOURCE_FRAME_MS   # ~25.0 ms cross-camera spread = still aligned

# issue 1168 RE-TIGHTEN: the transient/quantum budget that splits the BUDGET-BOUND branch (a run whose
# additive alignment target exceeds the 94 ms ceiling) into a report-only soft-release (residual WITHIN
# the budget -- the issue-1161 behaviour, preserved) vs a HARD-FAIL (residual BEYOND it).
# DATA-CITED against the GATED QUANTITY -- the barrier present-age residual `report_only_residual_ms`
# (`worst` from round_deltas), NOT the jitter-audit floor spread (a DIFFERENT instrument that reads
# WIDER; see qr-align.md "Mining the align STATUS"). Every reachable green pull_request E2E run is
# status=budget-bound with this residual at CONSISTENTLY ~2 source frames (~33 ms -- the N=2 60->30
# lock-phase QUANTUM, issue 1252): live CI 33513175938/33472532087/33464013809 = 33.6/33.2/33.4 ms
# (max 33.6; reproduce with `gh api repos/zbynekdrlik/camera-box/actions/jobs/<jid>/logs | grep -a
# report_only_residual_ms`). So 45 ms sits a full source frame ABOVE the observed gated residual band
# (max 33.6 + ~11 ms headroom, so NO clean run false-fails) and BELOW 3 source frames (~50 ms) and the
# 4-source-frame 66 ms spread sanity -> a HARD-FAIL ONLY on a residual >= ~3 source frames, a
# genuinely-worse cross-camera misalignment neither the quantum nor the observed floor lottery explains.
# CONTEXT (corroborating, NOT the gated quantity): the full-fleet arrival-floor spread is ~8 ms median /
# ~49 ms run-level MAX over the clean regime (`arrival_floor_decompose.py --multi --only-uniform
# --min-cameras 7`, 29 runs 2026-08-28..09-01) -- that ~49 ms is the FLOOR spread incl cam2 + transient
# DQBUF episodes, a wider instrument than the barrier residual, so it does NOT imply a 49 ms gated
# residual (the gated barrier residual stays bounded at ~2 frames; cam2 is the widest floor and is
# EXCLUDED from the align gate entirely, issue 1216). RE-ARMABLE: a future ticket LOWERS this toward
# the <=1-id parity gate once the N=2 quantum ITSELF is addressed (floor reduction alone does NOT shrink
# it -- the residual anti-correlates with the floor). --align-retighten-budget-ms overrides it either way.
DEFAULT_ALIGN_RETIGHTEN_BUDGET_MS = 45.0
DEFAULT_WIDTH = 1920
DEFAULT_HEIGHT = 1080
DEFAULT_SETTLE_S = 4.0        # let the genlock FIFO re-lock after a pin change before re-measuring
# #1209 -- undecodable-round screenshot persistence: at most this many PNGs saved PER CAMERA (a
# 30-round all-fail run must not dump 30 full-res PNGs per camera). Over-cap occurrences are COUNTED
# (surfaced in the summary) but not written. A bounded diagnostic aid, never a disk hazard.
DEFAULT_SCREENSHOT_SAVE_CAP = 8

# The reserved node-burn run_ids -- a MIRROR of vstack:cambox/src/probe/recording.rs::NODE_BURN_RUN_IDS
# (BURN_RUN_ID_* in vstack:cambox/src/probe/recording_latency.rs; keep in sync -- they are load-bearing consts,
# not tunables). The measurement burn (vendor/distroav/src/ndi-burn-filter.cpp) emits its QR in the
# BYTE-IDENTICAL painter wire format `P{run_id}.{frame_id}.{gen_ts_ns}.{crc}`, differing ONLY in
# run_id (derived from the host role: strih=911002 on EVERY strih input, stream=911004, imag=911003,
# plus the per-camera capture burns). So a "filter by payload SHAPE" cannot tell a burn from the
# painter; the discriminator is the run_id. Under E2E the align step runs after the burns are added,
# so the strih burn (911002) rides every screenshot alongside the painter dual-QR and would hijack
# run_id auto-detect / the decode recovery-ladder guard unless excluded here (#1159).
NODE_BURN_RUN_IDS = frozenset({
    911001,  # BURN_RUN_ID_CAM1
    911002,  # BURN_RUN_ID_STRIH
    911003,  # BURN_RUN_ID_IMAG
    911004,  # BURN_RUN_ID_STREAM
    911007,  # BURN_RUN_ID_CAM4
    911008,  # BURN_RUN_ID_CAM3
    911009,  # BURN_RUN_ID_CAM2
    911010,  # BURN_RUN_ID_CAM5
    911011,  # BURN_RUN_ID_CAM6
    911012,  # BURN_RUN_ID_CAM7
    # issue 1196: AUX_TICK_RUN_ID -- the PAINTED aux Vernier tick pair (bottom burn-gap QRs,
    # gen_ts_ns = 0). Not a burn, but it shares the painter wire format, is UNIVERSAL on every
    # screenshot (painted content), and its id is far below the ~1.8e9 epoch -- without this
    # entry it would win painter_run_id's smallest-id tie-break (the exact #1159 class) and its
    # constant gen_ts_ns=0 would poison the alignment spread math.
    911013,  # AUX_TICK_RUN_ID (painted aux tick pair, tick-excluded like the burns)
    # #1301: the CG chain (SongPlayer-originated content). Both can ride into a strih screenshot
    # during a CG_CHAIN run; being reserved node-burn ids (id far below the painter's ~1.8e9 epoch),
    # they must never win painter_run_id's smallest-id tie-break.
    911014,  # BURN_RUN_ID_SONGPLAYER (CG-chain origin)
    911015,  # BURN_RUN_ID_CG (cg OBS hop)
    # issue 1404: the measurement clip's painted dual-QR (scripts/gen_measurement_clip.py), played
    # by SongPlayer / the cg OBS in a CG segment; a reserved id, never the painter.
    911016,  # MEASUREMENT_CLIP_RUN_ID (CG-segment origin)
})


class AlignmentImpossible(SystemExit):
    """Raised when the run CANNOT be aligned (too few decodable rounds, or a delta beyond the
    sanity bound). A SystemExit subclass so the CLI exits non-zero and the E2E step ABORTS with a
    named per-camera reason -- never a silent proceed on a misaligned rig."""


# ---------------------------------------------------------------------------
# PURE logic (no I/O, unit-tested with no rig)
# ---------------------------------------------------------------------------
def is_burn_run_id(run_id):
    """True when `run_id` is one of the reserved node-burn ids (NODE_BURN_RUN_IDS) -- a digitally
    burned QR (vendor/distroav/src/ndi-burn-filter.cpp), never the painter's optical dual-QR."""
    return run_id in NODE_BURN_RUN_IDS


def has_painter_payload(qr_texts):
    """True iff any decoded text is a VALID painter (NON-burn) QR. The measurement burn shares the
    exact painter wire format (`P{run_id}...`) but a fixed burn run_id, so a plain `startswith("P")`
    check is satisfied by a decoded BURN -- which made decode_qr_texts skip its upscale/threshold
    recovery pass while a missed painter QR was still recoverable (#1159). parse_payload validates
    CRC + shape; is_burn_run_id drops the burns."""
    for t in qr_texts:
        p = parse_payload(t)
        if p is not None and not is_burn_run_id(p[0]):
            return True
    return False


def painter_run_id(tick_maps):
    """The painter's universal run_id from per-screenshot {run_id: gen_ts_ns} maps, with the node
    BURNS excluded FIRST. The measurement burn shares the painter wire format but a fixed per-node
    run_id (NODE_BURN_RUN_IDS): under E2E the strih burn (911002) is present on EVERY on-air input,
    so it TIES the painter on screenshot-count -- and since dominant_run_id breaks ties to the
    SMALLEST id (911002 << the painter's ~1.8e9 epoch), the burn would win and be mistaken for the
    painter (#1159). Stripping the burn ids first leaves the painter (the only universal NON-burn
    run_id) to win unambiguously. Returns None when no non-burn run_id decoded anywhere."""
    filtered = [{r: g for r, g in m.items() if not is_burn_run_id(r)} for m in tick_maps]
    return dominant_run_id(filtered)


def format_round_table(rounds_ticks, sources, tail_start=None):
    """A per-round x per-camera decoded painter frame_id table (undecoded cell = '--') plus a
    per-camera 'decoded N/R' summary, for the FAIL diagnostics (#1159). It lets the operator tell
    "undecodable" (mostly '--') from "unstable spread" (decoded but scattered frame_ids) from "one
    dead camera" (one column all '--'). `rounds_ticks`: [{source: (frame_id, gen_ts_ns,
    t_send_ns) | None}]; only frame_id (index 0) is shown.

    When `tail_start` is given (#1160), a trailing 'used' column marks the STABLE-TAIL rounds
    (index >= tail_start) that the verdict was actually computed from -- ALL rounds are still
    printed, so the discarded convergence-transient rounds are visible too. `tail_start` None keeps
    the original format byte-for-byte (existing 2-arg callers/tests unchanged)."""
    mark = tail_start is not None
    short = [s.replace("NDI ", "") for s in sources]
    w = max([6] + [len(s) for s in short])
    header = " round | " + " | ".join(s.rjust(w) for s in short) + " | spread" + \
        (" | used" if mark else "")
    lines = ["[qr-align] per-round painter frame_id table (-- = undecoded):", header,
             "-" * len(header)]
    decoded = {s: 0 for s in sources}
    for r, rnd in enumerate(rounds_ticks):
        cells, fids = [], []
        for s in sources:
            tk = rnd.get(s) if rnd else None
            if tk is None:
                cells.append("--".rjust(w))
            else:
                decoded[s] += 1
                fids.append(tk[0])
                cells.append(str(tk[0]).rjust(w))
        spread = str(max(fids) - min(fids)) if len(fids) >= 2 else "n/a"
        used = (" | tail" if r >= tail_start else "") if mark else ""  # only tail rows are marked
        lines.append(f"{r:>6} | " + " | ".join(cells) + f" | {spread}" + used)
    n = len(rounds_ticks)
    lines.append("decoded per camera: " + "  ".join(f"{sh}={decoded[s]}/{n}"
                                                     for s, sh in zip(sources, short)))
    return "\n".join(lines)


def _emit_fail_diagnostics(rounds_ticks, sources, tail_start=None):
    """Print the per-round frame_id diagnostics table to stderr before an AlignmentImpossible abort
    (#1159), so every FAIL path carries the per-camera/per-round detail, not just the verdict. The
    #1160 `tail_start` marks which rounds fed the verdict (the stable tail)."""
    sys.stderr.write(format_round_table(rounds_ticks, sources, tail_start) + "\n")


def pick_painter_tick(qr_texts, run_id):
    """From one screenshot's decoded QR texts, return (frame_id, gen_ts_ns) of the MAX-frame_id
    painter payload matching `run_id` (the dual-QR "ber max" rule), or None when no valid matching
    payload decoded. CRC-bad / foreign-run / garbage QRs are dropped (parse_payload validates)."""
    best = None
    for text in qr_texts:
        p = parse_payload(text)
        if p is None:
            continue
        r, frame_id, gen_ts_ns = p
        if is_burn_run_id(r):
            continue  # a node burn shares the painter wire format; never latch it as a painter tick
        if r != run_id:
            continue
        if best is None or frame_id > best[0]:
            best = (frame_id, gen_ts_ns)
    return best


def frame_id_spread(round_ticks):
    """max-min frame_id over the DECODED cameras in one round, or None when fewer than two decoded
    (parity is unverifiable with <2 samples). `round_ticks`: {source: (frame_id, gen_ts_ns,
    t_send_ns)|None} -- only frame_id (index 0) is read here."""
    fids = [tk[0] for tk in round_ticks.values() if tk is not None]
    if len(fids) < 2:
        return None
    return max(fids) - min(fids)


def round_deltas(round_ticks, current_pins):
    """Per-round relative ms delta per camera. `round_ticks`: {source: (frame_id, gen_ts_ns,
    t_send_ns) | None}. Returns {source: d_i >= 0} or None when the round is INCOMPLETE (any camera
    undecoded, or any current pin unknown -- an incomplete round cannot give a full cross-camera
    spread, so it is excluded rather than half-measured).

    Each camera's on-air LATENCY is the age of the painter frame it shows at its own LATCH instant:
    `latency_i = (t_send_i - gen_ts_i)`. A barrier releases all four GetSourceScreenshot sends
    together, but the sends still stagger by a few thread-scheduling / graphics-thread-serialization
    ms, so a later-served camera latches a NEWER frame (higher gen_ts) and would look falsely
    "faster" -- the exact t_send-vs-latch trap `.claude/rules/mv-skew-measurement.md` documents. We
    compensate the SAME way: t_send (dev1 monotonic ns at request-send) is the frame's latch instant.
    Cross-clock safe: gen_ts is the painter's clock and t_send is dev1's, so we only ever take
    SAME-clock DIFFERENCES (gen_ts_i - g0 in painter ns; t_send_i - t0 in dev1 ns) -- the cross-clock
    offset cancels, exactly as mv_skew_snapshot.skew_sample_ms does. Both differences are small, so
    no catastrophic float cancellation. transport_i = latency_i - pin_i; m_i = pin_i - latency_i
    (the min-m camera is the MAX-transport / slowest); d_i = m_i - min(m)."""
    have = {}
    for src, tk in round_ticks.items():
        if tk is None:
            return None
        pin = current_pins.get(src)
        if pin is None:
            return None
        have[src] = (tk[1], tk[2], pin)  # (gen_ts_ns, t_send_ns, pin_ms)
    if not have:
        return None
    g0 = min(g for g, _t, _p in have.values())
    t0 = min(t for _g, t, _p in have.values())
    # latency_i (relative, ms) = (t_send_i - t0) - (gen_ts_i - g0); m_i = pin_i - latency_i
    m = {src: pin - (((t - t0) - (g - g0)) / 1e6) for src, (g, t, pin) in have.items()}
    m0 = min(m.values())
    return {src: v - m0 for src, v in m.items()}


def robust_deltas(rounds, current_pins, min_valid_rounds=DEFAULT_MIN_VALID_ROUNDS):
    """MEDIAN relative delta per camera over the VALID (fully-decoded) rounds. A round with any
    undecoded camera is dropped; a single underrun outlier round is absorbed by the median. Returns
    ({source: median_delta}, n_valid). Raises AlignmentImpossible when fewer than `min_valid_rounds`
    valid rounds exist -- the rig cannot be measured, so it must not be blindly "aligned"."""
    per_src = {}
    n_valid = 0
    for rnd in rounds:
        d = round_deltas(rnd, current_pins)
        if d is None:
            continue
        n_valid += 1
        for src, val in d.items():
            per_src.setdefault(src, []).append(val)
    if n_valid < min_valid_rounds:
        raise AlignmentImpossible(
            f"[qr-align] only {n_valid} fully-decodable measurement round(s) "
            f"(need >= {min_valid_rounds}) -- cannot measure the cross-camera spread; "
            "the painter QR is not reliably readable on every on-air strih input.")
    return {src: statistics.median(vals) for src, vals in per_src.items()}, n_valid


def _lag_table_from_deltas(deltas, n_valid, source_frame_ms):
    """PURE: turn cross-camera present-age deltas (d_i >= 0, fastest = max) into the measure-only
    frame-lag table {src: lag(int <= 0), 'spread_frames': int, 'rounds_used': int}. Re-anchor to the
    fastest so it reads 0 and every other reads how many whole SOURCE FRAMES it is BEHIND (<= 0) --
    the k re-init lever is per-frame."""
    fastest = max(deltas.values())
    lag = {src: int(round((deltas[src] - fastest) / source_frame_ms)) for src in deltas}
    spread = (max(lag.values()) - min(lag.values())) if lag else 0
    out = dict(lag)
    out["spread_frames"] = spread
    out["rounds_used"] = n_valid
    return out


def _last_complete_round_table(rounds_ticks, sources, source_frame_ms):
    """issue 1349: a best-effort measure-only table from the LAST round in which EVERY source
    decoded, for the case the stable tail never robustly converged within the budget. Returns None
    when not one complete round exists (the caller then reports the graceful error dict)."""
    for rt in reversed(rounds_ticks):
        if all(rt.get(s) is not None for s in sources):
            try:
                deltas, n_valid = robust_deltas([rt], {s: 0 for s in sources}, 1)
            except AlignmentImpossible:
                continue
            return _lag_table_from_deltas(deltas, n_valid, source_frame_ms)
    return None


def measure_only_table(rounds_ticks, tail_start, sources, *,
                       min_valid_rounds=DEFAULT_MIN_VALID_ROUNDS, source_frame_ms=SOURCE_FRAME_MS,
                       converged=True):
    """issue 1349 --measure-only: the per-source capture-lag TABLE in SOURCE FRAMES relative to the
    FASTEST source (0 = fastest, negative = frames behind), from a measured (rounds_ticks, tail_start)
    convergence. REUSES robust_deltas over the stable tail (t_send-compensated median present-age
    deltas at ZERO pins -- the SAME painter frame_id table the dry-run/quantum path reads), so
    measure-only converges EXACTLY as the dry-run does and forks no measurement code. The [4i/8align]
    re-init loop (scripts/lib/qr-align-reinit.sh) polls this to pick which laggard burn instance to
    re-init (each cambox's `k` is drawn at V4L2 open, so re-opening it re-draws k).

    Returns a FLAT dict {source: lag_frames(int <= 0), 'spread_frames': int, 'rounds_used': int,
    'converged': bool}. `converged` reflects whether the stable tail actually converged
    (measure_stable_tail's status.done) -- the loop treats an UN-converged table as measured-but-
    flagged, never an abort.

    issue 1349 unconverged fallback: when the tail is not robustly measurable (too few fully-decoded
    rounds within the budget), rather than a non-zero abort the re-init loop swallows (runs 3+5), fall
    back to the LAST complete round flagged converged:false. Only when NOT ONE complete round exists
    is it a graceful error dict {'error': str, 'spread_frames': None, 'rounds_used': int,
    'converged': False} -- still never raising."""
    tail = rounds_ticks[tail_start:] if tail_start is not None else rounds_ticks
    try:
        # {s: 0} deltas = the PURE cross-camera present-age spread (the painter frame_id table);
        # d_i >= 0 with the SLOWEST/behind camera anchored at 0 and the FASTEST at max.
        deltas, n_valid = robust_deltas(tail, {s: 0 for s in sources}, min_valid_rounds)
    except AlignmentImpossible as exc:
        fb = _last_complete_round_table(rounds_ticks, sources, source_frame_ms)
        if fb is None:
            return {"error": str(exc), "spread_frames": None, "rounds_used": len(tail),
                    "converged": False}
        fb["converged"] = False
        return fb
    out = _lag_table_from_deltas(deltas, n_valid, source_frame_ms)
    out["converged"] = bool(converged)
    return out


def floor3_pins(deltas, floor_ms=DEFAULT_FLOOR_MS):
    """The floor-3 pin plan from per-camera relative deltas: new_pin_i = round(floor + (d_i -
    min(d))). The min-delta (max-transport / slowest) camera floors to `floor`, every other gets
    floor + its relative delta -- so total latency equalizes at the MINIMUM (relative-only). Returns
    {source: pin_ms(int)} over EXACTLY the sources given (never an imag / stream-hold key -- the
    tool only ever knows the strih inputs it measured)."""
    if not deltas:
        return {}
    base = min(deltas.values())
    return {src: max(floor_ms, int(round(floor_ms + (d - base)))) for src, d in deltas.items()}


def within_aligned_quantum(deltas, quantum_ms=DEFAULT_ALIGNED_QUANTUM_MS):
    """#1252 -- True iff the cross-camera present-age SPREAD is within the N=2 lock-phase quantum, so
    the rig is ALREADY aligned to the floor-3 achievable limit and NO above-floor pins must be
    applied. `deltas`: {src: ms >= 0} the PURE cross-camera present-age spread (round_deltas over ZERO
    pins). The CALLER must pass PURE deltas on BOTH paths, never the pin-FOLDED deltas -- folded
    deltas can UNDER-read a real spread to ~0 when non-uniform leftover pins compensate the transport,
    masking a genuine misalignment as a quantum (#1252 review). Spread = max - min (coherent with
    sanity_ok's worst_delta_ms; robust to a median set not perfectly min-anchored). A spread within
    one source frame + hysteresis
    (default 1.5 source frames, ~25 ms) is presentation-phase jitter around zero that the pin lever
    CANNOT close (it only ADDS delay -> post = pre + pin_delta; no consistent slowest to pin against;
    no sub-floor pin to pull a camera earlier; the measurement itself carries the same quantum), so
    raising pins for it only DOUBLES the spread (run 1899055119). Empty -> False (nothing measured,
    never a fabricated aligned verdict). Does NOT widen the same-frame parity bar -- it suppresses the
    plan when its own input is a sub-frame phantom; a real >= 2-source-frame spread returns False and
    is planned normally (and a degraded grabber still FAILs the 66 ms sanity bound upstream)."""
    if not deltas:
        return False
    return (max(deltas.values()) - min(deltas.values())) < quantum_ms


# ---------------------------------------------------------------------------
# #1161 / #1253 -- the pin plan (ADDITIVE FIFO) + the arrival-floor audit for the budget check
# ---------------------------------------------------------------------------
# THE FIFO IS ADDITIVE (#1253, supersedes the #1161 max-model rationale):
#   The genlock FIFO is present_age = transport + pin, NOT max(pin, transport). Run 1899055119
#   proved it (supervisor-confirmed): applying a pin shifts the present age ADDITIVELY,
#   post_residual = pre_residual + pin_delta on every pinned camera. The old #1161 belief that
#   `floor(3) + delta` lands "below the arrival floor -> inert" was the max-model misdiagnosis this
#   fix removes -- under the additive FIFO EVERY pin adds hold, floor3 is not inert, and writing an
#   ABSOLUTE present-age target (arrival_floor_i + delta_i) as the pin OVERSHOOTS by the arrival-floor
#   baseline (the +83 ms doubling issue 1252/1253 observed). So the additive-correct plan ADDS the
#   present-age gap to the CURRENT pin: new_pin_i = current_pin_i + delta_i. The oldest-present camera
#   (delta 0) keeps its pin (floor after the two-phase reset); every younger camera is delayed by
#   exactly its present-age gap so all converge to the oldest present age (relative-only -- no net
#   chain latency beyond the physical floor).
# WHY the arrival-floor audit is STILL needed (only for the BUDGET CHECK now, not the pin value):
#   the additive plan aligns UP to the oldest present age. If THAT present age (= max arrival_floor)
#   exceeds the 94 ms ceiling, aligning is budget-impossible (pins only add; we cannot bring the
#   oldest camera down) -> the #1161/1168 BUDGET-BOUND soft-release. The resulting present age per
#   camera is `arrival_floor_i + delta_i`, so the budget test keeps that arithmetic (re-read as the
#   RESULTING present age, not the pin). The absolute floor is NOT measurable from the painter QR
#   (gen_ts CLOCK_REALTIME on the painter box, t_send dev1 CLOCK_MONOTONIC -- cross-clock, RELATIVE
#   deltas only); it comes from the strih genlock audit `latency_ms + mean_head_skew_ms` (the pin's
#   own DanteSync-synced OBS clock), reconstructed by the SAME prerecord_phase_calibrate helper.
def arrival_floors_from_jitter(jitter_json, sources, min_samples=MIN_FLOOR_SAMPLES, grid_inputs=None):
    """{src: arrival_floor_ms} for the given strih sources, from a `genlock-jitter-report --json`
    dict. arrival_floor = latency_ms + mean_head_skew_ms (the effective pin during the sampled
    window plus the SIGNED mean deviation of actual arrival from that pin's own schedule = the actual
    present age, in the pin's own OBS clock). Reuses prerecord_phase_calibrate.measured_by_camera /
    source_names_by_template (never a second copy of the reconstruction). A source absent or
    malformed in the jitter JSON is simply OMITTED -- never a fabricated floor; the caller FAILs loud
    (or falls back to floor3) if a FASTER camera lacks one.

    Issue 1367 slice D1b: a source in `grid_inputs` ({src: source_interval_ns}, the CONFIRMED D1
    grid inputs of the audit log the JSON was made from) presents the grid age of its pin exactly,
    so its floor is scripts/genlock_n2_grid.py's present age at `latency_ms` (66.7 at pin 3; the
    head skew is only the arrival-lag diagnostic -- the audit head sits one source frame older than
    the target). No `grid_inputs` -> latency + skew for every source, byte-for-byte as before.

    #1253 -- the samples=2 PHANTOM FLOOR is dropped at the source: a floor derived from fewer than
    `min_samples` audit samples is one source-frame off (run 1899055119's cam3 read 84 = 67 + 16.7
    from samples=2, a phantom "slowest"). A source whose EXPLICIT `samples` is below `min_samples` is
    OMITTED (same "omit, never fabricate" honesty as a malformed entry); a MISSING samples count (an
    older / partial report) is TRUSTED -- only an explicit low count is the known phantom. A grid
    input is NOT dropped (D1b review): the phantom is a HEAD-SKEW artefact, while the twin's age comes
    from the pin alone, which one audit line already states exactly -- dropping a faster grid camera
    would push align() onto the budget-unchecked, non-whole-frame floor3 fallback."""
    from prerecord_phase_calibrate import measured_by_camera, source_names_by_template
    by_cam = measured_by_camera(jitter_json, grid_inputs)       # {cam_num: present age (ms)}
    by_src = source_names_by_template(by_cam, "NDI cam{n}")     # {"NDI cam<N>": arrival_floor_ms}
    out = {}
    for s in sources:
        if s not in by_src:
            continue
        entry = jitter_json.get(s) if isinstance(jitter_json, dict) else None
        samples = entry.get("samples") if isinstance(entry, dict) else None
        if (isinstance(samples, (int, float)) and not isinstance(samples, bool)
                and samples < min_samples and not (grid_inputs and s in grid_inputs)):
            continue                                           # #1253 phantom-floor guard (head-skew only)
        out[s] = by_src[s]
    return out


def floor_samples_sufficient(jitter_json, sources, min_samples=MIN_FLOOR_SAMPLES, grid_inputs=None):
    """#1168: True iff EVERY source in `sources` has an arrival floor in `jitter_json` that
    arrival_floors_from_jitter would KEEP -- i.e. present, well-formed, and NOT dropped as a phantom
    (explicit `samples < min_samples`). When it returns False the budget check WILL be skipped for a
    missing/phantom floor, so qr-align.sh re-fetches the post-reset audit ONCE more before letting
    align() fall back to the budget-unchecked plan (a transient thin window -- run 34973535496's cam4
    samples=2 -- must not be mistaken for a genuinely-unobtainable floor). Reuses
    arrival_floors_from_jitter's OWN drop semantics (no second copy): a MISSING samples count is
    trusted (kept), only an explicit low count is the known phantom. `grid_inputs` (issue 1367 D1b):
    a confirmed D1 grid input keeps its floor at any sample count, exactly as the floors do."""
    floors = arrival_floors_from_jitter(jitter_json, sources, min_samples, grid_inputs=grid_inputs)
    return all(s in floors for s in sources)


# --------------------------------------------------------------------------------------------------
# issue 1168 task 2/3 -- PRODUCTION per-box equalization + a re-tighten hard-fail on the JITTER-FLOOR
# instrument (distinct from the painter-QR barrier residual the budget-bound branch already tracks).
#
# WHY these are separate from the existing floor_aware_* plan: that plan drives off the PAINTER-QR
# barrier deltas (round_deltas), which read the sub-frame N=2 quantum as ~0 (issue 1252) and so apply
# NOTHING. The mining (15.9.) shows a STABLE ~13.7 ms median cross-camera spread on the JITTER-FLOOR
# instrument (arrival_floors_from_jitter = latency_ms + mean_head_skew_ms). These pure helpers reason
# about THAT instrument for the production-persistence + re-tighten questions issue 1168 asks.
#
# THE PHYSICS (issue 1049 narrative in vstack:rig/core/src/genlock_backlog.rs; live run 1899055119): the strih FIFO is
# a WHOLE-source-frame conveyor -- it moves a source's on-air age S only in interval/n = 16.667 ms
# (one 60 fps source frame) steps, so `S mod 16.667` is INVARIANT under every pin. A SUB-source-frame
# cross-camera spread is HARD to correct: a whole-frame hold OVERSHOOTS (adds a full frame past the
# anchor, does not land on a sub-frame gap) and a hold whose frac(pin/33.3) < 0.5 lands in the
# issue-998 limit-cycle band that DOUBLES the on-screen spread (run 1899055119). So
# floor_equalization_plan emits an above-floor pin ONLY when a whole-frame hold measurably REDUCES the
# OVERALL cross-camera spread AND clears both the 94 ms budget and the frac guard. For the ACTUAL
# 7-camera mining distribution it returns floor-only NOT because "a sub-frame deficit rounds to 0" (a
# 0.5-1.0-frame deficit rounds UP to a frame), but because the whole-frame overshoot PRESERVES the
# max-min: the freshest cameras round UP PAST the max-floor anchor while the mid-floor cameras
# (deficit < 0.5 frame) stay unpinned and remain the new minimum. The ~14 ms excess is grabber-owned
# (task 1) -- not a strih-pin lever.
# DIRECTION: equalizing means ADDING latency to the FRESHEST (min-floor) cameras to bring them UP to
# the OLDEST (max-floor) camera, which anchors at the floor -- the shipped floor_aware_partition
# direction, the MIRROR of the dispatch's inverted worked numbers.
DEFAULT_FLOOR_SPREAD_TOLERANCE_MS = 33.3   # ~one 30 fps canvas frame (see floor_spread_hard_fail)
CANVAS_FRAME_MS = 1000.0 / 30.0            # ~33.333 ms, one 30 fps strih canvas frame (issue-998 frac)


def _frac_of_canvas_frame(pin_ms):
    """The issue-998 fractional depth of a pin: `frac(pin_ms / 33.333)`. A value < 0.5 is the
    limit-cycle band (round undershoots ceil -> a drain drop + late-hold regain every ~2.3 s), which
    run 1899055119 showed DOUBLES the on-screen spread. Pure."""
    return (pin_ms / CANVAS_FRAME_MS) % 1.0


def cross_camera_floor_spread(arrival_floors):
    """The cross-camera present-age spread (max - min arrival floor), in ms. {} or a single source
    -> 0.0 (no spread to measure). Pure."""
    if not arrival_floors or len(arrival_floors) < 2:
        return 0.0
    vals = list(arrival_floors.values())
    return max(vals) - min(vals)


def floor_spread_hard_fail(spread_ms, tolerance_ms=DEFAULT_FLOOR_SPREAD_TOLERANCE_MS):
    """issue 1168 task 3 RE-TIGHTEN (jitter-floor axis): True iff the cross-camera arrival-floor
    spread EXCEEDS `tolerance_ms` -- a genuinely-worse per-box misalignment (>= ~one canvas frame) the
    pin conveyor CAN correct, not the sub-source-frame residual it cannot. A None spread (missing
    measurement) is honest-None -> False (NEVER fabricate a fail from an absent measurement).

    Tolerance = ~one 30 fps canvas frame (33.3 ms), NOT the dispatch's suggested 15 ms: the mining
    median spread is 13.7 ms with an 8.4 ms anchor run-level std, so a 15 ms bound would FALSE-FAIL
    routinely (13.7 + 8.4 = 22 ms), and below one source frame the spread is physically irreducible.
    One canvas frame matches the existing painter-QR budget-bound scale (45 ms) and marks the boundary
    where a whole-frame pin becomes an effective lever."""
    if spread_ms is None:
        return False
    return spread_ms > tolerance_ms


def floor_equalization_plan(arrival_floors, floor_ms=DEFAULT_FLOOR_MS, source_frame_ms=SOURCE_FRAME_MS,
                            max_abs_latency_ms=DEFAULT_MAX_ABS_LATENCY_MS,
                            sanity_ms=DEFAULT_MAX_DELTA_MS):
    """issue 1168 task 2: the DIRECTION-CORRECT per-box equalization plan from the JITTER arrival
    floors {src: present_age_ms}. Anchor = the OLDEST (max-floor) camera at `floor_ms`; each fresher
    camera would need `deficit = max_floor - floor_i` of ADDED latency to reach the common target. The
    strih FIFO adds only WHOLE source frames, so each deficit is rounded to the NEAREST whole source
    frame, and a pin is applied ONLY IF (a) the resulting configuration measurably REDUCES the OVERALL
    cross-camera spread, (b) it stays within `max_abs_latency_ms` (deep-pin doctrine), AND (c) it
    clears the issue-998 frac guard (`frac(pin/33.333) >= 0.5` -- a pin in the < 0.5 band limit-cycles
    and DOUBLES the on-screen spread). A sub-frame deficit (< 0.5 frame) rounds to 0 = no pin; a
    0.5-1.0-frame deficit rounds UP to a frame and is emitted only if it passes (a)-(c) (for the
    7-camera mining data the overshoot fails (a) -> floor-only). A spread beyond `sanity_ms` is a
    degraded grabber (not equalizable) -> floor-only.

    Returns (plan, meta):
      plan -- {src: pin_ms(int)}: `floor_ms` for the anchor + every camera a whole-frame hold does not
              help; `floor_ms + round(frames*source_frame_ms)` for a camera a hold reduces.
      meta -- {anchor, pre_spread_ms, post_spread_ms, reducible(bool), sub_frame_only(bool),
               added_latency_ms, reason}. Pure, Tier-0."""
    sources = list(arrival_floors)
    floor_plan = {s: int(floor_ms) for s in sources}
    if len(sources) < 2:
        return floor_plan, {"anchor": None, "pre_spread_ms": 0.0, "post_spread_ms": 0.0,
                            "reducible": False, "sub_frame_only": True, "added_latency_ms": 0.0,
                            "reason": "insufficient"}
    anchor = max(sources, key=lambda s: arrival_floors[s])   # the OLDEST (max-floor) camera
    target = arrival_floors[anchor]
    pre_spread = target - min(arrival_floors.values())
    if pre_spread > sanity_ms:
        return floor_plan, {"anchor": anchor, "pre_spread_ms": round(pre_spread, 2),
                            "post_spread_ms": round(pre_spread, 2), "reducible": False,
                            "sub_frame_only": False, "added_latency_ms": 0.0, "reason": "degraded"}
    # Candidate whole-source-frame holds (nearest), budget-clamped AND issue-998 frac-guarded.
    frames = {}
    sub_frame_only = True
    for s in sources:
        deficit = target - arrival_floors[s]
        f = int(round(deficit / source_frame_ms))
        if f != 0:
            sub_frame_only = False
        if arrival_floors[s] + f * source_frame_ms > max_abs_latency_ms:
            f = 0                                            # budget clamp: never deep-pin past the ceiling
        if f > 0:
            # issue-998 frac guard: an above-floor pin whose frac(pin/33.333) < 0.5 sits in the
            # limit-cycle band that DOUBLES the on-screen spread (run 1899055119) -- suppress it to the
            # floor rather than emit a pin that trades a smaller arithmetic spread for on-screen jitter.
            cand_pin = floor_ms + int(round(f * source_frame_ms))
            if _frac_of_canvas_frame(cand_pin) < 0.5:
                f = 0
        frames[s] = max(0, f)
    post_ages = {s: arrival_floors[s] + frames[s] * source_frame_ms for s in sources}
    post_spread = max(post_ages.values()) - min(post_ages.values())
    reducible = post_spread < pre_spread - 1e-9
    if not reducible:
        return floor_plan, {"anchor": anchor, "pre_spread_ms": round(pre_spread, 2),
                            "post_spread_ms": round(pre_spread, 2), "reducible": False,
                            "sub_frame_only": sub_frame_only, "added_latency_ms": 0.0,
                            "reason": "irreducible"}
    plan = {s: int(floor_ms + round(frames[s] * source_frame_ms)) for s in sources}
    added = sum(plan[s] - int(floor_ms) for s in sources)
    return plan, {"anchor": anchor, "pre_spread_ms": round(pre_spread, 2),
                  "post_spread_ms": round(post_spread, 2), "reducible": True,
                  "sub_frame_only": sub_frame_only, "added_latency_ms": float(added),
                  "reason": "equalized"}


def baseline_strih_block(applied_pins, sources, floor_ms=DEFAULT_FLOOR_MS):
    """issue 1168 task 2(b): the strih named-pin block to persist into latency-pins-baseline.json
    after a GREEN align -- every align source at its applied pin (`floor_ms` default), the shape
    latency_pins_verify.verify_box diffs the live pins against (report-only). Pure; the WRITER (the
    --persist-baseline CLI mode) prints it for a PR, never a runtime mutation of the tracked file (the
    baseline's own "update this file in a PR" convention)."""
    return {s: int(applied_pins.get(s, floor_ms)) for s in sources}


def _grid_hold_plan(hold, cur, floor_ms, source_interval_ns):
    """Issue 1367 slice D1b: the additive plan for a CONFIRMED D1 grid input. The grid moves a source
    only in whole source frames (a relative pin step of one source interval = one frame), and a
    non-whole `current_pin + hold` moves a pin-position-dependent number of them (pin 3 + 13 ms moves
    none, pin 16 + 1 ms a whole frame). So the hold is rounded to the nearest whole source frame k
    and the pin is `genlock_n2_grid.pin_for_frames(cur, k)` (checked through the twin). Returns
    (pin, base_age_ms, grid_hold_ms, resulting_age_ms): the twin's present age at the current pin, the
    hold the grid will really add (k frames) and the RESULTING present age at the planned pin -- so
    `base + hold = resulting` holds exactly for the over-budget arithmetic."""
    import genlock_n2_grid as n2
    frames = n2.frames_for_hold(hold, source_interval_ns)
    pin = max(floor_ms, n2.pin_for_frames(cur, frames, source_interval_ns))
    base_age = n2.present_age_ms(cur, source_interval_ns)
    resulting = n2.present_age_ms(pin, source_interval_ns)
    return pin, base_age, resulting - base_age, resulting


def floor_aware_partition(arrival_floors, deltas, floor_ms=DEFAULT_FLOOR_MS,
                          max_abs_latency_ms=DEFAULT_MAX_ABS_LATENCY_MS, current_pins=None,
                          grid_inputs=None):
    """The PURE core of the ADDITIVE plan (#1161 mechanism, #1253 additive fix) that PARTITIONS
    instead of raising -- returns ``(plan, over_budget, missing)`` so a caller can either HARD-FAIL
    (floor_aware_pins, below) or SOFT-RELEASE the BUDGET_BOUND case (align(), issue 1168's re-tighten
    path). #1253: the FIFO is ADDITIVE (present_age = transport + pin), so the plan ADDS each younger
    camera's present-age gap to its CURRENT pin (new_pin = current_pin + hold), never the old absolute
    arrival_floor + delta target -- see floor_aware_pins' docstring:
      * ``plan`` -- {src: pin_ms(int)}: the oldest-present camera (hold 0) at its current pin (floor_ms
        after the reset), every WITHIN-budget younger camera at ``current_pin + hold`` (clamped never
        sub-floor), and every OVER-budget younger camera CLAMPED to its current pin / the floor (a
        camera we cannot align within budget adds NO hold).
      * ``over_budget`` -- [(src, floor_i, hold, present_age_target)] younger cameras whose RESULTING
        present age (``arrival_floor_i + hold``) exceeds ``max_abs_latency_ms``.
      * ``missing`` -- [src] younger cameras with no arrival-floor measurement (the budget is
        unknowable without it).
    ``current_pins`` supplies the additive base (a source's current pin); a source unread defaults to
    ``floor_ms`` (the execute path resets to the floor first). ``floor_aware_pins`` wraps this and
    RAISES on ``missing``/``over_budget`` (the HARD-FAIL direction); ``align`` uses it directly to
    soft-release the budget-bound case.

    Issue 1367 slice D1b: a younger source in ``grid_inputs`` ({src: source_interval_ns}, the
    CONFIRMED D1 grid inputs) is planned on the grid (``_grid_hold_plan``): its hold rounds to whole
    source frames through the twin, and the budget tests the RESULTING present age at the planned pin
    (``genlock_n2_grid.present_age_ms``), not ``arrival_floor + hold`` -- on the grid the audit
    head reads one source frame older than the target, which over-read ~86 ms at pin 3. Its
    over_budget tuple is (src, the twin's age at the current pin, the grid hold, the resulting age).
    Every other source keeps the arithmetic below byte-for-byte."""
    plan = {}
    over_budget = []
    missing = []
    if not deltas:
        return plan, over_budget, missing
    base = min(deltas.values())          # the OLDEST-present (max present age / min hold-to-add) anchor
    for src, d in sorted(deltas.items()):
        hold = d - base
        # #1253 ADDITIVE FIFO (supervisor-confirmed from run 1899055119: post_residual = pre_residual
        # + pin_delta): present_age = transport + pin, NOT max(pin, transport). So the additive-correct
        # pin is `current_pin + hold`: the oldest-present camera (hold 0) keeps its pin, every younger
        # camera is delayed by exactly its present-age gap so all converge to the oldest present age.
        # current_pin defaults to floor_ms when unread (the execute path resets every pin to the floor
        # first). This SUBSUMES the old max-model "pin-dominated co-slowest don't-tear-down" case: the
        # oldest camera keeps its pin because its hold is 0, never a special branch.
        cur = current_pins.get(src) if current_pins else None
        if cur is None:
            cur = floor_ms
        if hold < 0.5:                   # oldest-present anchor -> add nothing, keep its (reset=floor) pin
            plan[src] = max(floor_ms, int(round(cur)))
            continue
        floor_i = arrival_floors.get(src)
        if floor_i is None:
            missing.append(src)          # a younger camera with no arrival floor -> the budget is unknowable
            continue
        if grid_inputs and src in grid_inputs:
            # issue 1367 D1b: a confirmed grid input -- whole source frames, the twin's resulting age.
            pin, base_age, grid_hold, resulting = _grid_hold_plan(
                hold, cur, floor_ms, grid_inputs[src])
            if resulting > max_abs_latency_ms:
                over_budget.append((src, base_age, grid_hold, resulting))
                plan[src] = max(floor_ms, int(round(cur)))
                continue
            plan[src] = pin
            continue
        # The RESULTING present age under the additive FIFO (current present age arrival_floor_i + the
        # added hold). This is what the budget ceiling bounds -- NOT the pin value (a within-sanity
        # spread keeps the pin itself well under 94; the concern is aligning UP to a too-old present age).
        present_age_target = floor_i + hold
        if present_age_target > max_abs_latency_ms:
            # #1161 over budget (additive form): aligning this camera to the oldest present age exceeds
            # the achievable-latency ceiling, and we cannot bring the oldest camera DOWN (pins only
            # add). Record it and add NO hold (keep the reset floor) -- the caller (floor_aware_pins)
            # RAISES on this, while align() SOFT-RELEASES it (BUDGET_BOUND).
            over_budget.append((src, floor_i, hold, present_age_target))
            plan[src] = max(floor_ms, int(round(cur)))
            continue
        plan[src] = max(floor_ms, int(round(cur + hold)))   # #1253 additive: current pin + hold (clamp: never sub-floor)
    return plan, over_budget, missing


def floor_aware_pins(arrival_floors, deltas, floor_ms=DEFAULT_FLOOR_MS,
                     max_abs_latency_ms=DEFAULT_MAX_ABS_LATENCY_MS, current_pins=None,
                     grid_inputs=None):
    """The ADDITIVE pin plan (#1161 mechanism, #1253 additive fix). `deltas`: {src: ms >= 0} the PURE
    cross-camera present-age gap (the hold to add to bring each camera UP to the oldest present age;
    the oldest anchors to ~0 -- from round_deltas over ZERO pins, so the cross-clock offset still
    cancels). `arrival_floors`: {src: ms} the ABSOLUTE per-source present age (latency_ms +
    mean_head_skew_ms) -- used ONLY for the budget check, not the pin value. `current_pins`: {src: ms}
    each source's current pin (the additive base; a source unread defaults to floor_ms -- the execute
    path resets to the floor first). Returns {src: pin_ms(int)}: the oldest-present (min-delta) camera
    -> its current pin (floor_ms after the reset); every younger camera -> round(current_pin_i +
    delta_i) so the ADDITIVE FIFO delays it by exactly its present-age gap and all converge to the
    oldest present age (relative-only, no net latency beyond the physical floor). #1253: this REPLACES
    the old absolute target round(arrival_floor_i + delta_i), which OVERSHOT under the additive FIFO
    (present_age = transport + pin, so writing the target as the pin adds it on top of the transport).

    FAILs loud (AlignmentImpossible) if a younger camera's RESULTING present age (arrival_floor_i +
    delta_i) exceeds max_abs_latency_ms -- aligning UP to the oldest present age would blow the
    achievable-latency budget and the oldest camera cannot be brought down (pins only add); NEVER
    silently deep-pins, NEVER widens the bound. Also FAILs if a younger camera has no arrival-floor
    measurement (the budget is unknowable). The over-budget/missing DETECTION is shared with align()'s
    BUDGET_BOUND soft-release via floor_aware_partition (same computation, one copy); this wrapper is
    the HARD-FAIL direction. `grid_inputs` (issue 1367 D1b): the confirmed D1 grid inputs, planned
    and budgeted on the grid twin exactly as floor_aware_partition documents."""
    if not deltas:
        return {}
    plan, over_budget, missing = floor_aware_partition(
        arrival_floors, deltas, floor_ms, max_abs_latency_ms, current_pins, grid_inputs)
    if missing:
        raise AlignmentImpossible(
            "[qr-align] #1253 cannot budget-check the additive plan for "
            + ", ".join(repr(s) for s in missing) + ": no arrival-floor measurement (the strih "
            "genlock audit head_skew is required to know the RESULTING present age vs the 94 ms "
            "ceiling). Provide --jitter-json.")
    if over_budget:
        raise AlignmentImpossible(
            "[qr-align] #1161 cannot align within the latency budget: "
            + over_budget_arithmetic(over_budget, max_abs_latency_ms)
            + " -- the transport floor is too high to align within the budget; investigate the "
            "transport floor, do NOT raise the bound (gate-strictness doctrine).")
    return plan


def over_budget_arithmetic(over_budget, max_abs_latency_ms=DEFAULT_MAX_ABS_LATENCY_MS):
    """The per-camera `arrival floor Xms + delta Yms = Zms > bound Bms` phrase list (joined) for an
    over_budget partition -- shared by floor_aware_pins' hard-fail message and budget_bound_report's
    soft-release block so the arithmetic reads identically in both."""
    return "; ".join(
        f"{s!r} arrival floor {fl:.0f}ms + delta {hl:.0f}ms = {t:.0f}ms > bound "
        f"{max_abs_latency_ms:.0f}ms" for s, fl, hl, t in over_budget)


def budget_bound_report(over_budget, residual_ms, max_abs_latency_ms=DEFAULT_MAX_ABS_LATENCY_MS):
    """The LOUD, named report-only block for the BUDGET_BOUND soft-release (#1161 / issue 1168). Names
    each over-budget faster camera's `arrival_floor + delta = target > bound` arithmetic, then the
    surviving cross-camera spread as a REPORT-ONLY RESIDUAL tracked in issue 1168. The run PASSES only
    because the correction is physically budget-impossible (a pin above the ceiling is forbidden by the
    deep-pin doctrine) -- NOT because the residual is acceptable, and NO bound is widened."""
    return (
        "[qr-align] #1161 BUDGET-BOUND SOFT-RELEASE: the tail is STABLE + within the spread sanity, "
        "but the alignment correction is physically budget-impossible: "
        + over_budget_arithmetic(over_budget, max_abs_latency_ms)
        + " -- correcting these needs a pin above the achievable-latency ceiling (the deep-pin "
        "doctrine forbids it), so NO alignment pin is applied and the align set stays at its natural "
        f"floor. REPORT-ONLY RESIDUAL: cross-camera spread ~{residual_ms:.0f}ms survives (within the "
        "transient budget) -- tracked in issue 1168. The run PROCEEDS (exit 0); the residual is NOT "
        "accepted as aligned, and no bound is widened.")


def budget_bound_verdict(residual_ms, retighten_budget_ms=DEFAULT_ALIGN_RETIGHTEN_BUDGET_MS):
    """issue 1168 RE-TIGHTEN. A BUDGET-BOUND run (>=1 faster camera's additive alignment target
    exceeds the 94 ms ceiling) is NO LONGER an unconditional soft-release -- it splits by whether the
    surviving cross-camera residual is within the transient/quantum budget:
    - residual <= budget -> "report-only": the residual is the structural N=2 lock-phase quantum
      (~2 source frames ~33 ms, issue 1252) + the observed per-box floor lottery (clean-regime max
      ~37 ms across 29 runs); SOFT-RELEASE, exit 0 (the issue-1161 behaviour, preserved for the band).
    - residual > budget -> "hard-fail": the residual is BEYOND the observed quantum+transient band
      (>= ~3 source frames), a genuinely-worse cross-camera misalignment the quantum/floor lottery
      does NOT explain; ABORT the run (the issue-1168 re-tighten).
    PURE (no I/O), Tier-0-testable. A None residual (missing measurement) is treated as report-only --
    NEVER fabricate a fail from an absent measurement (the honest-None discipline)."""
    if residual_ms is None:
        return "report-only"
    return "hard-fail" if residual_ms > retighten_budget_ms else "report-only"


def budget_bound_hard_fail_report(over_budget, residual_ms, retighten_budget_ms,
                                  max_abs_latency_ms=DEFAULT_MAX_ABS_LATENCY_MS):
    """The LOUD, named ABORT block for the issue-1168 RE-TIGHTEN hard-fail: a BUDGET-BOUND residual
    that EXCEEDS the transient budget. Reuses over_budget_arithmetic so the per-camera arithmetic
    reads identically to the soft-release block, then states the residual vs the budget in source
    frames (the discriminator) -- this is a genuinely-worse misalignment, NOT the tolerated quantum."""
    frames = residual_ms / SOURCE_FRAME_MS
    return (
        "[qr-align] #1168 RE-TIGHTEN HARD-FAIL: the alignment is budget-impossible AND the surviving "
        f"cross-camera residual {residual_ms:.1f} ms ({frames:.1f} source frames) EXCEEDS the transient "
        f"budget {retighten_budget_ms:.0f} ms -- beyond the ~2-frame N=2 60->30 lock-phase quantum "
        "(issue 1252) and the observed clean-regime floor lottery, so this is a genuinely-worse "
        "cross-camera misalignment, NOT the tolerated quantum: "
        + over_budget_arithmetic(over_budget, max_abs_latency_ms)
        + ". Investigate the per-box arrival floor / cambox grabber (issue 1168); do NOT widen this "
        "budget or the 94 ms ceiling. The run is ABORTED.")


def floor_aware_stuck_abort_reason(plan, arrival_floors, post_pins, post_deltas,
                                   floor_ms=DEFAULT_FLOOR_MS):
    """The #1161/#1253 abort reason for the ADDITIVE plan path: additive hold pins were applied
    (read-back confirmed) but the re-measured tail STILL stayed off-parity -- so the FIFO did not add
    the requested hold additively (post != pre + pin_delta). Names each RAISED source (pin above the
    runtime floor = got hold added) with its pin and residual, then points at the two live-only causes
    (the sibling genlock build not deployed on strih, or a mid-run transport-floor shift). NEVER widens
    the same-frame parity bar -- the run still FAILS."""
    parts = []
    for src in sorted(plan):
        fl = arrival_floors.get(src)
        if fl is None or plan[src] <= floor_ms:
            continue
        resid = post_deltas.get(src) if isinstance(post_deltas, dict) else None
        rtxt = "" if resid is None else f", residual {resid} ms"
        parts.append(f"{src!r} pinned to {plan[src]} ms (arrival floor {fl:.0f} ms, "
                     f"read-back {post_pins.get(src)} ms{rtxt})")
    return (
        "[qr-align] #1253 applied ADDITIVE hold pins " + str(plan) + " but the re-measured tail "
        "STABILIZED off-parity: " + "; ".join(parts) + ". The pins were applied (read-back confirmed) "
        "but the residual did not close -- so under the ADDITIVE FIFO the presented frame did not move "
        "by the added hold (post != pre + pin_delta). Live-only causes: the sibling genlock build that "
        "moves the frame is not deployed on strih, OR the transport floor shifted mid-run. Parity "
        "tolerance is NOT widened; the run FAILS the owner's same-frame bar.")


def sanity_ok(deltas, max_delta_ms=DEFAULT_MAX_DELTA_MS):
    """(ok, slowest_source, widest_source, worst_ms): the cross-camera spread (max-min delta) must
    be <= max_delta_ms. A spread beyond it is a degraded/underrun card, not a real inter-card
    difference (the owner's "94 ms between identical cards is nonsense") -- FAIL rather than ship a
    deep pin. Both ends are named so the abort does not wrongly blame a healthy camera: `slowest`
    is the min-delta (max-transport) camera that anchors to the floor -- a degraded grabber ADDS
    latency, so it is usually THIS one; `widest` is the max-delta camera (the biggest gap from the
    slowest). worst_ms is the spread (widest_delta - slowest_delta)."""
    if not deltas:
        return True, None, None, 0.0
    slowest_src = min(deltas, key=lambda s: deltas[s])
    widest_src = max(deltas, key=lambda s: deltas[s])
    worst = deltas[widest_src] - deltas[slowest_src]
    return (worst <= max_delta_ms), slowest_src, widest_src, worst


# ---------------------------------------------------------------------------
# #1161 / #1253 -- WHY a hold-pin apply can STILL leave a residual, and how to
# attribute it. Under the ADDITIVE FIFO (present_age = transport + pin, #1253) a
# pin increase SHOULD deepen the hold (post = pre + pin_delta). So if the config
# pin moved (read-back confirmed) but the presented frame did NOT, that is a
# live-only ANOMALY -- the frame-mover is not present on the box:
#   * the sibling genlock build that actually moves the frame on a pin RISE
#     (#1003's Stage-2 ACQUIRE bracketing gate in genlock-C, gated on #1004) is
#     not deployed on strih, OR
#   * the transport floor shifted mid-run.
# (Historically #1161 read this as "a pin increase is structurally inert" under
# a max(pin, transport) model; run 1899055119 DISPROVED that -- the FIFO is
# additive -- so a non-moving frame after a confirmed pin rise is an anomaly to
# fix on the box, not an expected structural limit.) These pure helpers let
# align() ATTRIBUTE the residual precisely (instead of a generic "did NOT hold")
# and emit before/after telemetry -- WITHOUT widening the owner's same-frame bar.
# ---------------------------------------------------------------------------
def pins_requiring_more_hold(pre_pins, plan, min_increase_ms=1):
    """{source: increase_ms} for every planned source whose pin EXCEEDS its pre-apply pin by at
    least `min_increase_ms` -- i.e. the sources the plan asks the genlock FIFO to hold LONGER
    (present an OLDER frame). Under the additive FIFO this SHOULD move the frame; a non-empty result
    on a persistent post-apply residual means the frame did NOT move despite a confirmed pin rise
    (the live-only anomaly, see the module note above). A source with an unknown pre-pin is skipped
    (its delta cannot be computed) -- never fabricated."""
    out = {}
    for src, want in plan.items():
        pre = pre_pins.get(src)
        if pre is None:
            continue
        if want - pre >= min_increase_ms:
            out[src] = want - pre
    return out


def _delta_str(deltas, src):
    """A residual-delta cell for the telemetry/report: 'n/a' when the map is absent (unverifiable
    round set) or the source is missing, else the value with trailing zeros trimmed."""
    v = deltas.get(src) if isinstance(deltas, dict) else None
    return "n/a" if v is None else f"{v:g}"


def format_pin_apply_report(pre_pins, post_pins, pre_deltas, post_deltas, inert):
    """Before/after per-source apply telemetry (#1161 item 4): each source's config pin
    (pre -> read-back) and its cross-camera residual delta (pre -> post), with a HOLD-INERT tag on
    every source the plan asked to ADD hold (`inert`). It makes visible WHERE a pin increase went --
    the config moved (read-back), the presented frame did not (the residual did not close). Pure; the
    caller prints it on the abort path."""
    srcs = set(pre_pins) | set(post_pins) | (set(inert) if inert else set())
    lines = ["[qr-align] pin apply before -> after (config pin | cross-camera residual ms):"]
    for src in sorted(srcs):
        pre, post = pre_pins.get(src), post_pins.get(src)
        tag = (f"  HOLD-INERT (wanted +{inert[src]} ms, frame did not move)"
               if inert and src in inert else "")
        lines.append(
            f"  {src!r}: pin {pre}ms -> {post}ms (read-back); "
            f"residual {_delta_str(pre_deltas, src)} -> {_delta_str(post_deltas, src)} ms{tag}")
    return "\n".join(lines)


def hold_inert_abort_reason(inert, post_pins, post_deltas):
    """The PRECISE #1161/#1253 abort reason: a STABILIZED tail stayed off-parity after the plan asked
    one or more sources to ADD hold (`inert` = pins_requiring_more_hold) and the pin rose (read-back
    confirmed) but the frame did NOT move. Under the additive FIFO a pin increase SHOULD deepen the
    hold, so this is a live-only anomaly (the frame-mover build is not on the box, or the transport
    floor shifted). Names each source with its requested increase, its read-back-confirmed live pin
    (so this is provably NOT a WS write failure -- the config DID take), and its residual, then points
    at the owning fix. Callers use this ONLY when `inert` is non-empty and the tail stabilized but
    failed parity -- it NEVER widens tolerance, the run still FAILS the owner's same-frame bar."""
    parts = []
    for src in sorted(inert, key=lambda s: (-inert[s], s)):
        resid = post_deltas.get(src) if isinstance(post_deltas, dict) else None
        rtxt = "" if resid is None else f", residual {resid} ms"
        parts.append(f"{src!r} wanted +{inert[src]} ms hold "
                     f"(pin now {post_pins.get(src)} ms, read-back confirmed{rtxt})")
    return (
        "[qr-align] the re-measured tail STABILIZED but stayed off-parity because the genlock FIFO "
        "did NOT add the requested hold: " + "; ".join(parts) + ". Under the ADDITIVE FIFO "
        "(present_age = transport + pin; post = pre + pin_delta) a pin increase SHOULD deepen the "
        "hold, so a pin that MOVED (read-back confirmed) but a frame that did NOT is a live-only "
        "anomaly: the sibling genlock build that moves the frame on a pin rise (issue 1003's Stage-2 "
        "ACQUIRE bracketing gate, a genlock-C change gated on issue 1004) is not deployed on strih, "
        "OR the transport floor shifted mid-run -- NOT the aligner. Parity tolerance is NOT widened, "
        "the run FAILS the owner's same-frame bar.")


def alignment_ok(round_ticks, tol_frame_ids=DEFAULT_PARITY_TOL_IDS):
    """The owner's parity gate: True iff the round's frame_id spread <= tol_frame_ids. An
    unverifiable round (fewer than two decoded -> spread None) is NOT a pass -- parity must be
    PROVEN, never assumed."""
    spread = frame_id_spread(round_ticks)
    if spread is None:
        return False
    return spread <= tol_frame_ids


# ---------------------------------------------------------------------------
# #1160 -- stable-tail measurement (PURE decision; no I/O, unit-tested with no rig)
# ---------------------------------------------------------------------------
# The measure loop's stop decision. `tail_start` indexes the first round of the STABLE TAIL that the
# verdict is computed from (rounds_ticks[tail_start:]); None when no stable tail exists yet.
TailStatus = collections.namedtuple("TailStatus", "done reason tail_start")


def _is_full_round(round_ticks, sources):
    """True iff EVERY align source decoded a painter tick this round (a FULL round). Stability is
    judged over full rounds only, so a decode-miss round never widens/narrows a spread comparison
    against a different camera set (it simply breaks the contiguous stable suffix). Mirrors the
    full-round predicate _full_round_parity uses."""
    return bool(round_ticks) and len(round_ticks) == len(sources) and \
        all(round_ticks.get(s) is not None for s in sources)


def _stable_tail(rounds_ticks, sources, stable_tail_rounds, stable_tol_ids,
                 stable_outlier_tol_ids=DEFAULT_STABLE_OUTLIER_TOL_IDS):
    """The OUTLIER-TOLERANT stable-tail decision (#1160 + #1161). Returns
    ``(start_or_None, clean_count)``:

    Walking backward from the LAST round, maintain a TIGHT CLEAN band ``[lo,hi]`` (``hi-lo <=
    stable_tol_ids``) over the in-band rounds only, and count CLEAN (in-band) rounds. A round that
    would widen the clean band beyond ``stable_tol_ids`` is an OUTLIER CANDIDATE; it is SKIPPED (the
    span continues across it, it never extends the band and never counts as a clean round) iff BOTH
    (a) MAGNITUDE: it is within ``stable_outlier_tol_ids`` ids of the clean band (a NEAR-band blip --
    a measurement-cadence hiccup / phase jitter -- never a FAR convergence transient or large swing);
    and (b) COUNT: after skipping it, outliers stay STRICTLY FEWER than clean rounds (the in-band core
    stays the majority). Any FAR / over-budget out-of-band round, or a non-FULL round (a decode-miss
    makes parity unverifiable that round), STOPS the walk. ``start`` is the earliest round of the span
    (which may include skipped outliers); ``clean_count`` is the number of CLEAN rounds in it.

    Returns ``(None, clean_count)`` when ``clean_count < stable_tail_rounds`` (K) -- the tail has too
    few genuinely-in-band rounds to be called stable. Gating on the CLEAN count (never the span length)
    is what keeps the min-valid=5 LENGTH strictness intact while tolerating a lone blip, and what keeps
    the #1160 invariants: a slow monotonic ramp (1,2,3) cannot sustain K clean in-band rounds (each
    step leaves the width-1 band); a converging backlog's FAR transient is magnitude-rejected (never
    absorbed); a degraded-grabber sawtooth's large swings are magnitude-rejected and a near-band
    high-frequency 2-cycle is count-rejected -- so an unstable rig still yields clean < K -> None."""
    n = len(rounds_ticks)
    lo = hi = None
    clean = 0
    outliers = 0
    start = n
    for i in range(n - 1, -1, -1):
        r = rounds_ticks[i]
        if not _is_full_round(r, sources):
            break
        sp = frame_id_spread(r)
        if sp is None:  # defensive: a full round of >=2 cams always has a spread
            break
        nlo = sp if lo is None else min(lo, sp)
        nhi = sp if hi is None else max(hi, sp)
        if nhi - nlo <= stable_tol_ids:  # in-band -> extend the clean band, count it
            lo, hi, clean, start = nlo, nhi, clean + 1, i
        else:
            # Out-of-band. SKIP it (near-band blip) only if it stays close to the band AND the clean
            # core stays the strict majority; otherwise the walk STOPS (a far transient / an
            # unstable swing must never be absorbed as noise).
            dev = max(sp - hi, lo - sp)  # distance outside the clean band (band already seeded here)
            if dev <= stable_outlier_tol_ids and (outliers + 1) < clean:
                outliers += 1
                start = i
            else:
                break
    return (start, clean) if clean >= stable_tail_rounds else (None, clean)


def _stable_tail_start(rounds_ticks, sources, stable_tail_rounds, stable_tol_ids,
                       stable_outlier_tol_ids=DEFAULT_STABLE_OUTLIER_TOL_IDS):
    """The start index of the maximal contiguous STABLE-TAIL span ending at the LAST round (the
    outlier-tolerant #1161 form -- see `_stable_tail`), or None when the span has fewer than
    `stable_tail_rounds` (K) CLEAN in-band rounds. Thin wrapper over `_stable_tail` (one algorithm,
    no mirror-drift)."""
    return _stable_tail(rounds_ticks, sources, stable_tail_rounds, stable_tol_ids,
                        stable_outlier_tol_ids)[0]


def measure_tail_status(rounds_ticks, sources, *, stable_tail_rounds, stable_tol_ids,
                        parity_tol_ids, min_parity_rounds, min_valid_rounds,
                        stable_outlier_tol_ids=DEFAULT_STABLE_OUTLIER_TOL_IDS):
    """Decide, from the rounds accumulated so far, whether the measure phase can STOP and which
    STABLE-TAIL rounds the verdict should use. Returns a TailStatus:
      - "converged-aligned": the last K rounds are mutually stable AND already at parity (median
        spread <= parity_tol over >= min_parity_rounds full rounds) -> STOP, PASS-fast. Needs only
        K clean rounds; min_valid_rounds is NOT required (no re-derive).
      - "converged-stable": the tail is mutually stable but NOT at parity (a static residual delta
        floor-3 pins can fix) AND has >= min_valid_rounds CLEAN rounds -> STOP, re-derive from tail.
      - "stable-need-more": the tail is stable but not aligned and has too few CLEAN rounds to
        re-derive robustly -> keep measuring (the unchanged min-valid-rounds threshold applied to
        the tail's CLEAN rounds).
      - "unstable": the last K rounds are not mutually stable -> keep measuring.
    All the verdict thresholds are UNCHANGED here -- this only chooses WHEN to stop and WHICH rounds
    to judge (the tail), never weakening a gate. #1161: the tail is OUTLIER-TOLERANT (a lone near-band
    blip is skipped), so `min_valid_rounds` is judged on the CLEAN (in-band) count, never the span
    length -- an outlier round never counts toward the 5, so the LENGTH strictness is unchanged."""
    start, clean = _stable_tail(rounds_ticks, sources, stable_tail_rounds, stable_tol_ids,
                                stable_outlier_tol_ids)
    if start is None:
        return TailStatus(False, "unstable", None)
    tail = rounds_ticks[start:]
    _med, aligned = _full_round_parity(tail, sources, parity_tol_ids, min_parity_rounds)
    if aligned:
        return TailStatus(True, "converged-aligned", start)
    if clean >= min_valid_rounds:
        return TailStatus(True, "converged-stable", start)
    return TailStatus(False, "stable-need-more", start)


# ---------------------------------------------------------------------------
# LIVE decode (cv2 + a preprocessing fallback for raw 1920px reads)
# ---------------------------------------------------------------------------
def decode_qr_texts(png_bytes):
    """Every QR text in a PNG's bytes. cv2.detectAndDecodeMulti first; if it yields NO painter-shaped
    payload, retry on a 2x-upscaled, autocontrast-stretched, threshold-swept copy (110/130/150) --
    raw 1920px screenshots are sometimes missed by cv2's multi-detector. If STILL nothing
    painter-shaped decoded (#1239: monitor-filmed moire/screen-door aliasing breaks the sharpening
    ladder above), fall through a moire-AVERAGING ladder instead: half-res+Otsu, medianBlur(5)+Otsu,
    third-res+Otsu, then an L/R-crop+medianBlur+2x+Otsu last resort. Returns a de-duplicated list of
    decoded strings (possibly empty). Errors are logged, never silently swallowed."""
    import cv2
    import numpy as np

    arr = np.frombuffer(png_bytes, dtype=np.uint8)
    img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
    if img is None:
        return []
    detector = cv2.QRCodeDetector()
    found_texts = set()

    def _collect(mat):
        try:
            ok, decoded, _pts, _straight = detector.detectAndDecodeMulti(mat)
        except cv2.error as exc:  # noqa: BLE001 -- logged, never silent; a bad frame is a miss
            sys.stderr.write(f"WARNING: qr_align decode: cv2 error: {exc}\n")
            return
        if ok:
            for t in decoded:
                if t:
                    found_texts.add(t)

    _collect(img)
    # If nothing painter-shaped decoded, try the preprocessing ladder before giving up on this shot.
    if not has_painter_payload(found_texts):
        gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
        up = cv2.resize(gray, None, fx=2.0, fy=2.0, interpolation=cv2.INTER_CUBIC)
        # autocontrast stretch
        lo, hi = int(up.min()), int(up.max())
        if hi > lo:
            up = ((up.astype(np.float32) - lo) * (255.0 / (hi - lo))).clip(0, 255).astype(np.uint8)
        _collect(cv2.cvtColor(up, cv2.COLOR_GRAY2BGR))
        for thr in (110, 130, 150):
            _bw = cv2.threshold(up, thr, 255, cv2.THRESH_BINARY)[1]
            _collect(cv2.cvtColor(_bw, cv2.COLOR_GRAY2BGR))
            if has_painter_payload(found_texts):
                break

    # #1239: monitor-filmed moire/screen-door aliasing (photographing an LCD off-axis through the
    # cam2 optical loop) breaks cv2's binarizer on the big optical painter QR even after the
    # sharpening ladder above -- measured 0/29 recovered on a real undecodable-round fixture set
    # (tests/fixtures/qr-align-moire-1239/). Sharpening amplifies the interference; these four
    # passes AVERAGE it away instead, in order of measured effectiveness. Each only runs while
    # nothing painter-shaped has decoded yet, so the common (already-decodable) case pays none of
    # this extra cv2 work.
    if not has_painter_payload(found_texts):
        gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)

        # 1) half-res downscale + Otsu -- the single biggest win (20/29 fixture first-hits).
        # INTER_AREA is an area-averaging resize mode: it suppresses the moire period instead of
        # re-sharpening the alias the way INTER_CUBIC/LINEAR would.
        half = cv2.resize(gray, None, fx=0.5, fy=0.5, interpolation=cv2.INTER_AREA)
        _bw = cv2.threshold(half, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)[1]
        _collect(cv2.cvtColor(_bw, cv2.COLOR_GRAY2BGR))

    if not has_painter_payload(found_texts):
        # 2) medianBlur(5) + Otsu -- a nonlinear low-pass at full resolution recovers a few more
        # (7/29) that the downscale alone missed.
        blurred = cv2.medianBlur(gray, 5)
        _bw = cv2.threshold(blurred, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)[1]
        _collect(cv2.cvtColor(_bw, cv2.COLOR_GRAY2BGR))

    if not has_painter_payload(found_texts):
        # 3) third-res downscale + Otsu -- a coarser averaging step for the rare frame the two
        # passes above still miss (1/29).
        third = cv2.resize(gray, None, fx=1.0 / 3.0, fy=1.0 / 3.0, interpolation=cv2.INTER_AREA)
        _bw = cv2.threshold(third, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)[1]
        _collect(cv2.cvtColor(_bw, cv2.COLOR_GRAY2BGR))

    if not has_painter_payload(found_texts):
        # 4) L/R half-crop + medianBlur(5) + 2x upscale + Otsu -- last resort for a QR that only
        # partially survives the interference. Upper 72% keeps the code above any lower-third
        # caption/burn-in; the two halves (0-42% / 55-100% width) are tried separately since the
        # multiview layout places two painter tiles side by side and one quadrant sometimes reads
        # cleaner alone than the full-width crop would.
        h, w = gray.shape[:2]
        top = int(h * 0.72)
        for lo_frac, hi_frac in ((0.0, 0.42), (0.55, 1.0)):
            x0, x1 = int(w * lo_frac), int(w * hi_frac)
            crop = gray[0:top, x0:x1]
            crop_blur = cv2.medianBlur(crop, 5)
            crop_up = cv2.resize(crop_blur, None, fx=2.0, fy=2.0, interpolation=cv2.INTER_CUBIC)
            _bw = cv2.threshold(crop_up, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)[1]
            _collect(cv2.cvtColor(_bw, cv2.COLOR_GRAY2BGR))
            if has_painter_payload(found_texts):
                break

    return list(found_texts)


def _extract_png_bytes(image_data):
    """OBS GetSourceScreenshot.imageData (bare base64 or 'data:image/png;base64,...') -> raw PNG
    bytes, or None. Mirrors mv_skew_snapshot / obs_phase2 parsing."""
    import base64
    if not image_data:
        return None
    b64 = image_data.split(",", 1)[1] if image_data.startswith("data:") else image_data
    return base64.b64decode(b64)


def _sanitize_source_name(src):
    """A filesystem-safe slug for a source name ('NDI cam3' -> 'NDI_cam3'): every non-alnum char
    maps to '_'. Never empty ('' -> 'src') so the filename is always well-formed."""
    return "".join(c if c.isalnum() else "_" for c in (src or "")) or "src"


class ScreenshotSaver:
    """#1209: persists the raw PNG of an UNDECODABLE alignment screenshot, so a reproducible
    [4i/8align] abort can be root-caused from the actual pixels (barrier_screenshot otherwise decodes
    the screenshot then DISCARDS the bytes, leaving nothing to inspect after the fact). A per-run
    diagnostic:

      * DISABLED when `directory` is None -> every method is a no-op, so the align gate's decode
        logic, verdict, and exit codes stay BYTE-IDENTICAL when persistence is off (the default in
        all existing callers/tests).
      * BOUNDED: at most `cap` PNGs are written PER CAMERA (a 30-round all-fail run must not dump 30
        full-res PNGs per camera); over-cap occurrences are COUNTED (surfaced in summary()) but not
        written.
      * FAIL-SAFE: any I/O error is logged to stderr and swallowed -- save() NEVER raises, so a save
        failure can never break a measurement round.

    Thread-safe: barrier_screenshot saves from one thread PER SOURCE, so an internal lock guards the
    per-camera counters and the write."""

    def __init__(self, directory, cap=DEFAULT_SCREENSHOT_SAVE_CAP):
        import threading
        self.dir = directory
        self.cap = cap
        self._saved = {}       # src -> count actually written (also the next round<N> index)
        self._over_cap = {}    # src -> count skipped because the per-camera cap was reached
        self._errors = 0       # save failures (logged + swallowed)
        self._lock = threading.Lock()

    def save(self, src, png_bytes):
        """Persist `png_bytes` as align-undecodable-<sanitized src>-round<N>.png (N = this camera's
        monotonic save index, so measure + verify phases never collide). Returns the path written, or
        None when disabled / png missing / over the per-camera cap / on any I/O error. Never raises."""
        if self.dir is None or png_bytes is None:
            return None
        try:
            with self._lock:
                n = self._saved.get(src, 0)
                if n >= self.cap:
                    self._over_cap[src] = self._over_cap.get(src, 0) + 1
                    return None
                os.makedirs(self.dir, exist_ok=True)
                path = os.path.join(
                    self.dir, f"align-undecodable-{_sanitize_source_name(src)}-round{n}.png")
                with open(path, "wb") as fh:
                    fh.write(png_bytes)
                self._saved[src] = n + 1     # count only a SUCCESSFUL write (honest counts)
            return path
        except Exception as exc:  # noqa: BLE001 -- logged, NEVER propagated (a save must not break a round)
            with self._lock:
                self._errors += 1
            sys.stderr.write(
                f"WARNING: qr_align: could not persist undecodable screenshot for {src!r}: {exc}\n")
            return None

    def summary(self):
        """A one-line run-log summary (near the 'decoded per camera:' diagnostics): how many
        failing-round screenshots were saved, WHERE, and any over-cap / error counts -- so the CI log
        points a post-mortem straight at the pixels. Names the dir even when nothing was saved."""
        if self.dir is None:
            return "[qr-align] #1209 undecodable-screenshot persistence disabled (no --screenshot-dir)."
        total = sum(self._saved.values())
        if total == 0 and not self._over_cap and not self._errors:
            return (f"[qr-align] #1209 no undecodable-round screenshots persisted "
                    f"(every round decoded); dir {self.dir!r}.")
        per = ", ".join(
            f"{s}={self._saved.get(s, 0)}"
            + (f"(+{self._over_cap[s]} over cap)" if self._over_cap.get(s) else "")
            for s in sorted(set(self._saved) | set(self._over_cap)))
        err = f"; {self._errors} save error(s)" if self._errors else ""
        return (f"[qr-align] #1209 saved {total} undecodable-round screenshot(s) to {self.dir!r} "
                f"(cap {self.cap}/camera): {per}{err}")


def maybe_save_undecodable_screenshot(saver, src, png_bytes, qr_texts):
    """#1209 gate: persist `png_bytes` ONLY when the screenshot decoded NO valid painter (non-burn)
    QR -- the '--' case that makes an align round undecodable for this camera. `saver` None (the
    default everywhere persistence is not requested) makes this a total no-op, so behaviour + exit
    codes are byte-identical when off. A frame that DID decode a painter QR (has_painter_payload
    True) is readable and never persisted; a frame that decoded nothing, or only a node burn, IS the
    diagnostic target and IS persisted. Returns the saved path or None. Never raises."""
    if saver is None or png_bytes is None:
        return None
    if has_painter_payload(qr_texts):
        return None
    return saver.save(src, png_bytes)


def barrier_screenshot(sources, host, password, width, height, saver=None):
    """ONE simultaneous round: a dedicated WS connection per source, all released together on a
    threading.Barrier so the GetSourceScreenshot requests leave with minimal send skew. Returns
    {source: (qr_texts, t_send_ns)} -- `t_send_ns` is dev1's monotonic clock captured JUST BEFORE
    that source's RPC send (the frame's latch instant; round_deltas compensates the residual
    stagger, see mv-skew-measurement.md). An empty texts list = decoded nothing. If fewer than two
    connections open, returns {} (a barrier needs >= 1 party AND a spread needs >= 2 cameras)."""
    import threading
    import time
    import obs_phase2

    if len(sources) < 1:
        return {}
    conns = {}
    results = {src: ([], None) for src in sources}
    for src in sources:
        conns[src] = obs_phase2._conn(host, password)
    try:
        # Barrier with a timeout so a stuck connection can never wedge the whole round forever.
        barrier = threading.Barrier(len(sources))

        def _shoot(src):
            ws = conns[src]
            try:
                barrier.wait(timeout=15.0)
            except threading.BrokenBarrierError:
                sys.stderr.write(f"WARNING: qr_align: barrier broke before {src!r} shot\n")
                return
            t_send = time.monotonic_ns()
            try:
                res = obs_phase2._rpc(
                    ws, "GetSourceScreenshot",
                    {"sourceName": src, "imageFormat": "png",
                     "imageWidth": width, "imageHeight": height},
                    ignore_err=True)
            except Exception as exc:  # noqa: BLE001 -- per-source miss, logged, never abort
                sys.stderr.write(f"WARNING: qr_align: screenshot {src!r}: {exc}\n")
                results[src] = ([], t_send)
                return
            png = _extract_png_bytes(res.get("imageData") if isinstance(res, dict) else None)
            texts = decode_qr_texts(png) if png is not None else []
            # #1209: persist the raw PNG when this shot decoded no painter QR (an undecodable round
            # for this camera), so a reproducible [4i/8align] abort can be root-caused from the
            # pixels. No-op + never raises when saver is None (persistence off) or the save fails.
            maybe_save_undecodable_screenshot(saver, src, png, texts)
            results[src] = (texts, t_send)

        threads = [threading.Thread(target=_shoot, args=(src,)) for src in sources]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
    finally:
        for ws in conns.values():
            try:
                ws.close()
            except Exception as exc:  # noqa: BLE001 -- logged, never silent (script-failure-policy)
                sys.stderr.write(f"WARNING: qr_align: ws.close() failed: {exc}\n")
    return results


def measure_stable_tail(sources, host, password, *, width, height, run_id=None,
                        stable_tail_rounds=DEFAULT_STABLE_TAIL_ROUNDS,
                        stable_tol_ids=DEFAULT_STABLE_TOL_IDS,
                        stable_outlier_tol_ids=DEFAULT_STABLE_OUTLIER_TOL_IDS,
                        parity_tol_ids=DEFAULT_PARITY_TOL_IDS,
                        min_parity_rounds=DEFAULT_MIN_PARITY_ROUNDS,
                        min_valid_rounds=DEFAULT_MIN_VALID_ROUNDS,
                        budget_s=DEFAULT_MEASURE_BUDGET_S,
                        max_rounds=DEFAULT_MAX_MEASURE_ROUNDS,
                        inter_round_s=0.15, saver=None):
    """Barrier-screenshot round by round until the cross-camera spread has STABILIZED to a judgeable
    tail (#1160), or the time/round budget is hit. After each round measure_tail_status decides
    whether we can stop (converged-aligned / converged-stable) and which rounds are the stable tail.
    The source ORDER is ROTATED each round so no camera is systematically served first/last (residual
    render-order bias averages out, on top of round_deltas' t_send compensation). The painter run_id
    is auto-detected (present on the MOST cameras) unless pinned. Returns (rounds_ticks, run_id,
    TailStatus) -- ALL measured rounds (so the diagnostics table shows the discarded transient too),
    the resolved run_id, and the final stop decision (its tail_start indexes the stable tail)."""
    import time

    n = len(sources)
    raw = []
    rounds_ticks, rid = [], run_id
    status = TailStatus(False, "unstable", None)
    t0 = time.monotonic()
    r = 0
    while True:
        order = sources[r % n:] + sources[:r % n] if n else sources
        # #1209: keep the OLD call shape when persistence is off (saver None) so the call is
        # byte-identical to before -- any existing caller / monkeypatched barrier stub is unaffected;
        # only pass the saver when actually persisting undecodable rounds.
        if saver is not None:
            raw.append(barrier_screenshot(order, host, password, width, height, saver=saver))
        else:
            raw.append(barrier_screenshot(order, host, password, width, height))
        r += 1
        rounds_ticks, rid = ticks_from_raw(raw, run_id)
        status = measure_tail_status(
            rounds_ticks, sources, stable_tail_rounds=stable_tail_rounds,
            stable_tol_ids=stable_tol_ids, stable_outlier_tol_ids=stable_outlier_tol_ids,
            parity_tol_ids=parity_tol_ids,
            min_parity_rounds=min_parity_rounds, min_valid_rounds=min_valid_rounds)
        if status.done:
            break
        if r >= max_rounds or (time.monotonic() - t0) >= budget_s:
            break
        if inter_round_s:
            time.sleep(inter_round_s)
    return rounds_ticks, rid, status


def ticks_from_raw(raw, run_id=None):
    """PURE: resolve the painter run_id (when unset) and map each round's decoded screenshots to
    {source: (frame_id, gen_ts_ns, t_send_ns) | None}. `raw` is a list of rounds, each
    {source: (qr_texts, t_send_ns)}. Extracted from the measure loop (measure_stable_tail) so the
    run_id-resolution + tick-selection path is Tier-0 testable with synthetic decoded-text lists
    (no rig, no cv2)."""
    from mv_skew_snapshot import tick_map
    if run_id is None:
        maps = [tick_map(texts) for shot in raw for (texts, _t) in shot.values()]
        run_id = painter_run_id(maps)  # #1159: exclude node burns so a burn never wins run_id
    rounds_ticks = []
    for shot in raw:
        rnd = {}
        for src, (texts, t_send) in shot.items():
            tk = pick_painter_tick(texts, run_id) if run_id is not None else None
            rnd[src] = (tk[0], tk[1], t_send) if (tk is not None and t_send is not None) else None
        rounds_ticks.append(rnd)
    return rounds_ticks, run_id


def read_current_pins(sources, host, password):
    """{source: current genlock_latency_ms_src (int) | None} read live over WS."""
    import obs_phase2
    ws = obs_phase2._conn(host, password)
    try:
        return {src: obs_phase2.read_current_pin(ws, src) for src in sources}
    finally:
        ws.close()


def reset_pins_to_floor(sources, host, password, floor_ms=DEFAULT_FLOOR_MS):
    """#1161 two-phase reset PHASE 0: force every align source's genlock_latency_ms_src to `floor_ms`
    (read-back verified via apply_latency_pins.apply_pins), so that AFTER a settle the strih genlock
    audit reads each source's present age AT THE FLOOR (transport + floor) instead of an inflated
    pin-held one. WHY: a prior aligned run leaves the pins elevated and they PERSIST across runs; under
    the additive FIFO (#1253) the audit `latency_ms + mean_head_skew_ms` (present age = transport +
    pin) is INFLATED by an elevated pin, so re-planning off it would ratchet cross-run latency upward.
    Resetting every pin to the floor first makes the re-fetched audit a clean transport + floor
    baseline (and returns the oldest camera to the floor every run). The caller (qr-align.sh) resets
    -> settles -> RE-FETCHES the audit -> then runs the additive plan. Returns the number of sources
    reset. Idempotent (a source already at the floor is re-set to the same value; read-back-verified)."""
    from apply_latency_pins import apply_pins
    import obs_phase2
    plan = {src: floor_ms for src in sources}
    ws = obs_phase2._conn(host, password)
    try:
        apply_pins(ws, plan, True)
    finally:
        ws.close()
    return len(plan)


def restore_pins(pins_to_restore, host, password, floor_ms=DEFAULT_FLOOR_MS):
    """#1168: restore the given per-source strih pins to explicit values over WS, read-back verified
    via apply_latency_pins.apply_pins -- the SAME writer the aligner + two-phase reset use (no #795
    name mangle). `pins_to_restore`: {src: ms|None}; a None (a never-read pre-align pin -- an absent
    genlock_latency_ms_src reads honest-None and its effective value is the build floor) is coerced to
    `floor_ms`. Returns the applied {src: ms}. Raises on a connect / read-back failure (the caller
    decides fatality; align()'s abort path treats it as best-effort so the ORIGINAL abort reason is
    never masked)."""
    from apply_latency_pins import apply_pins
    import obs_phase2
    plan = {s: (int(v) if v is not None else floor_ms) for s, v in pins_to_restore.items()}
    ws = obs_phase2._conn(host, password)
    try:
        return apply_pins(ws, plan, True)
    finally:
        ws.close()


def _restore_after_abort(plan, current_pins, host, password, floor_ms):
    """#1168: best-effort LOUD restore of the plan's sources back to their PRE-align pins after an
    aborted [4i/8align] apply, so the rig is never left on the partial plan pins (run 34973535496).
    Restores EXACTLY the sources the plan wrote, to `current_pins` (read at align()'s start = the
    post-reset floor state on the two-phase path). NEVER raises: a restore failure is logged LOUD but
    must not mask WHY the run aborted (the caller re-raises the original AlignmentImpossible)."""
    to_restore = {s: current_pins.get(s) for s in plan}
    try:
        restored = restore_pins(to_restore, host, password, floor_ms)
        sys.stderr.write(
            f"[qr-align] #1168 ABORT restore: reverted the strih align pins to their pre-align "
            f"values {restored} (the run is still ABORTED -- see the reason above).\n")
    except BaseException as e:  # noqa: BLE001 -- apply_pins signals its fail-loud read-back mismatch
        # as SystemExit (a BaseException, NOT Exception), so catch BaseException here: a restore
        # failure is logged, NEVER masks WHY the run aborted (the caller re-raises the ORIGINAL
        # AlignmentImpossible). The run still aborts non-zero either way, so gate-safety is intact.
        sys.stderr.write(
            f"WARNING: [qr-align] #1168 could NOT restore the strih align pins after the abort "
            f"({e}); the rig may be left on the partial plan pins {plan} -- restore by hand "
            f"(apply_latency_pins.py --box strih --host {host} --pins '<pre-align json>').\n")


def _full_round_parity(rounds_ticks, sources, tol_frame_ids, min_parity_rounds):
    """Parity over FULL rounds only (every align source decoded), which is what proves ALL cameras
    (incl. cam4) are aligned. Returns (median_spread|None, aligned_bool). aligned iff there are
    >= min_parity_rounds full rounds AND their median frame_id spread <= tol. Confirming alignment
    needs FEWER rounds than re-deriving pins, so a rig aligned on a few full rounds is not aborted
    just because robust_deltas' larger min_valid_rounds is not met (#1003 review finding)."""
    full = [r for r in rounds_ticks if r and all(v is not None for v in r.values())
            and len(r) == len(sources)]
    if len(full) < min_parity_rounds:
        return None, False
    med = statistics.median([frame_id_spread(r) for r in full])
    return med, (med <= tol_frame_ids)


def align(sources, host, password, *, execute, stable_tail_rounds, stable_tol_ids, min_valid_rounds,
          min_parity_rounds, max_delta_ms, parity_tol_ids, floor_ms, width, height,
          measure_budget_s, max_measure_rounds, settle_s,
          stable_outlier_tol_ids=DEFAULT_STABLE_OUTLIER_TOL_IDS,
          jitter_json=None, max_abs_latency_ms=DEFAULT_MAX_ABS_LATENCY_MS,
          retighten_budget_ms=DEFAULT_ALIGN_RETIGHTEN_BUDGET_MS, saver=None, grid_inputs=None):
    """The full per-run alignment: measure to a STABLE TAIL (#1160) -> (already aligned? PASS) ->
    FLOOR-AWARE plan from the tail (#1161) -> sanity -> apply (execute) -> settle -> RE-MEASURE to a
    stable tail -> PASS iff parity holds. The verdict is always computed from the stabilized tail,
    never the post-restart convergence transient; every threshold (66 ms spread sanity, <=1-id
    parity, min-valid/parity rounds) is UNCHANGED, applied to the tail.

    #1161/#1253: when `jitter_json` (the strih `genlock-jitter-report --json` per-source measurement)
    is given, the plan ADDS each younger camera's present-age gap to its current pin (new_pin =
    current_pin + delta, the additive-correct fix -- the FIFO is present_age = transport + pin) and
    uses the arrival floors ONLY to budget-check the RESULTING present age (arrival_floor_i + delta_i),
    FAILing loud if that exceeds `max_abs_latency_ms`. Without it the plan falls back to the floor3
    plan (floor + delta -- under the additive FIFO this aligns on the reset path, but does NO budget
    check) with a loud warning. Returns a result dict; raises AlignmentImpossible on an un-measurable
    / never-stabilizing / un-sane / un-alignable / still-misaligned rig.

    Issue 1367 slice D1b: `grid_inputs` ({src: source_interval_ns}, the confirmed D1 grid inputs of
    the audit log `jitter_json` was made from -- main's `--strih-log`) puts those sources' arrival
    floors and plan on the grid twin (scripts/genlock_n2_grid.py): the floor is the grid present age
    of the pin, a hold becomes whole source frames and the budget tests the RESULTING present age.
    None / {} = the head-skew arithmetic for every source, byte-for-byte."""
    import time
    from apply_latency_pins import apply_pins

    current_pins = read_current_pins(sources, host, password)
    rounds_ticks, run_id, status = measure_stable_tail(
        sources, host, password, width=width, height=height, run_id=None,
        stable_tail_rounds=stable_tail_rounds, stable_tol_ids=stable_tol_ids,
        stable_outlier_tol_ids=stable_outlier_tol_ids,
        parity_tol_ids=parity_tol_ids, min_parity_rounds=min_parity_rounds,
        min_valid_rounds=min_valid_rounds, budget_s=measure_budget_s, max_rounds=max_measure_rounds,
        saver=saver)
    tail_start = status.tail_start
    tail = rounds_ticks[tail_start:] if tail_start is not None else rounds_ticks
    pre_spread, pre_ok = _full_round_parity(tail, sources, parity_tol_ids, min_parity_rounds)

    result = {
        "sources": sources, "run_id": run_id, "current_pins": current_pins,
        "measure_rounds_total": len(rounds_ticks), "tail_rounds": len(tail),
        "tail_start_index": tail_start, "stable": status.done, "measure_reason": status.reason,
        "pre_spread_ids": pre_spread, "execute": execute,
    }

    if run_id is None:
        _emit_fail_diagnostics(rounds_ticks, sources, tail_start)  # all "--" = nothing decoded
        raise AlignmentImpossible(
            "[qr-align] no painter QR decoded on the on-air strih inputs -- cannot measure "
            f"alignment (sources={sources}). Is the painter running and every input on-air?")

    # #1160: the cross-camera spread never STABILIZED within the budget -- a converging backlog that
    # never settles (a degraded / over-rate grabber, issue 1145). FAIL with the full table (marking
    # the last stable rounds, if any) rather than judge a transient or an unstable window.
    if not status.done:
        _emit_fail_diagnostics(rounds_ticks, sources, tail_start)
        # The two never-done reasons need different prose (a hardcoded "not mutually stable" lies for
        # the stable-need-more branch, where the tail IS stable but had too few clean rounds).
        why = (f"the last {stable_tail_rounds} rounds are not mutually stable (<= {stable_tol_ids} id)"
               if status.reason == "unstable"
               else f"the tail is mutually stable but never accumulated {min_valid_rounds} clean "
                    "(fully-decoded) rounds to re-derive the pins from")
        raise AlignmentImpossible(
            f"[qr-align] the cross-camera spread did not STABILIZE within {measure_budget_s:.0f}s "
            f"/{len(rounds_ticks)} rounds -- {why} (status {status.reason!r}), so no steady-state "
            "tail could be measured. A converging backlog that never settles is a degraded / "
            "over-rate grabber (issue 1145). Per-round table above (the last stable rounds, if "
            "any, marked 'tail').")

    # From here the verdict is judged over the STABLE TAIL only.
    # ALREADY ALIGNED: confirmed on the tail -> return WITHOUT requiring robust_deltas (which would
    # raise on a rig that IS aligned but has fewer full tail rounds than min_valid_rounds -- the
    # confirm bar is deliberately lower than the re-derive bar, #1003 review finding).
    if pre_ok:
        result["status"] = "already-aligned"
        result["plan"] = {}
        try:
            deltas, n_valid = robust_deltas(tail, current_pins, min_valid_rounds)
            result["median_deltas_ms"] = {s: round(v, 2) for s, v in deltas.items()}
            result["valid_rounds"] = n_valid
        except AlignmentImpossible as exc:  # best-effort report; the rig is already proven aligned
            sys.stderr.write(
                f"NOTE: qr_align: already-aligned; per-camera delta report skipped ({exc})\n")
        return result

    # NOT aligned but STABLE -> re-derive to align FROM THE TAIL; robust_deltas raises if the tail is
    # un-measurable (min_valid_rounds unchanged, applied to the tail).
    try:
        deltas, n_valid = robust_deltas(tail, current_pins, min_valid_rounds)
    except AlignmentImpossible:
        _emit_fail_diagnostics(rounds_ticks, sources, tail_start)  # per-camera/per-round on abort
        raise
    result["median_deltas_ms"] = {s: round(v, 2) for s, v in deltas.items()}
    result["valid_rounds"] = n_valid

    # #1161/#1253 ADDITIVE plan basis. Resolve the per-source arrival floors from the strih audit and
    # the PURE cross-camera present-age deltas (round_deltas over ZERO pins -- cross-clock-safe, the
    # hold to add). A PARTIAL audit (a FASTER camera missing its floor) degrades GRACEFULLY to the
    # budget-unchecked floor+delta fallback (loud warning; the verify re-measure still FAILs a genuine
    # misalignment) -- a partial fetch must never be strictly worse than no fetch (#1161 review).
    arrival_floors = (arrival_floors_from_jitter(jitter_json, sources, grid_inputs=grid_inputs)
                      if jitter_json else {})
    pure_deltas = None
    if arrival_floors:
        pure_deltas, _pdn = robust_deltas(tail, {s: 0 for s in sources}, min_valid_rounds)
        pbase = min(pure_deltas.values())
        faster_missing = [s for s in sources
                          if pure_deltas.get(s, 0.0) - pbase >= 0.5 and s not in arrival_floors]
        if faster_missing:
            sys.stderr.write(
                "WARNING: [qr-align] #1253 partial arrival-floor audit -- faster camera(s) "
                + ", ".join(repr(s) for s in faster_missing) + " missing a floor; falling back to "
                "the budget-unchecked floor+delta plan rather than aborting the run.\n")
            arrival_floors, pure_deltas = {}, None
    result["arrival_floors_ms"] = {s: round(v, 1) for s, v in arrival_floors.items()}
    grid_used = sorted(s for s in arrival_floors if grid_inputs and s in grid_inputs)
    if grid_used:
        # issue 1367 D1b: name the model the floors below come from (and keep the head skew visible
        # only as the labelled arrival-lag diagnostic -- the audit head is one frame older than the
        # grid target, so latency + skew would over-read ~86 ms at pin 3).
        result["n2_grid_inputs"] = grid_used
        result["n2_grid_head_skew_ms"] = {
            s: round(float(jitter_json[s]["mean_head_skew_ms"]), 1) for s in grid_used}
        sys.stderr.write(
            f"[qr-align] issue 1367 D1: N>=2 grid inputs {grid_used} -> arrival floor = the grid "
            "present age of the pin (vstack:rig/core/src/genlock_n2_grid.rs twin), holds in whole source frames, "
            "budget on the RESULTING present age; mean_head_skew_ms is only the arrival-lag "
            "diagnostic (the audit head is one source frame older than the target).\n")
    # issue 1168 task 3 (REPORT-ONLY): surface the JITTER-FLOOR cross-camera spread + the re-tighten
    # verdict alongside the painter-QR residual, on every floor-aware path. Report-only here (NO
    # abort) -- the hard-fail arm lives in the --equalization-plan diagnostic + a future env arm,
    # pending the grabber-vs-pin decision (the issue-1168 sub-frame finding). Adds keys only.
    if arrival_floors:
        _floor_spread = cross_camera_floor_spread(arrival_floors)
        result["floor_spread_ms"] = round(_floor_spread, 2)
        result["floor_spread_retighten_hard_fail"] = floor_spread_hard_fail(_floor_spread)

    # #1161 review: the SPREAD sanity gates the PURE present-age spread when floors are available --
    # the pin-FOLDED deltas over-read by ~the pin elevation from a pinned steady state and would
    # spuriously FAIL a legit drift as a "degraded grabber". SAME 66 ms bound, correct metric; the
    # folded-delta sanity stays for the no-floors fallback (behaviour there unchanged).
    sanity_deltas = pure_deltas if arrival_floors else deltas
    result["sanity_deltas_ms"] = {s: round(v, 2) for s, v in sanity_deltas.items()}
    ok, slowest_src, widest_src, worst = sanity_ok(sanity_deltas, max_delta_ms)
    result["slowest_source"] = slowest_src
    result["worst_source"] = widest_src
    result["worst_delta_ms"] = round(worst, 2)
    if not ok:
        _emit_fail_diagnostics(rounds_ticks, sources, tail_start)
        # #1161 review: print the JUDGED map (sanity_deltas) -- on the floor-aware path that is the
        # PURE present-age spread, NOT the pin-FOLDED median (which over-reads from a pinned state and
        # would mislead the "degraded grabber" diagnosis the owner reads).
        raise AlignmentImpossible(
            f"[qr-align] cannot align: cross-camera spread {worst:.1f} ms exceeds the "
            f"{max_delta_ms:.0f} ms sanity bound -- a degraded/underrun grabber, not a real "
            f"inter-card delta (the slowest camera {slowest_src!r} floors to {floor_ms}ms; the "
            f"widest gap is on {widest_src!r}; the anomaly is most likely the slowest card). "
            f"Per-camera deltas (ms off the slowest): {result['sanity_deltas_ms']}.")

    # #1252 QUANTUM GATE (full rationale: the SOURCE_FRAME_MS / DEFAULT_ALIGNED_QUANTUM_MS constant
    # block above). If the PURE cross-camera present-age spread is within the N=2 lock-phase quantum,
    # the rig is already aligned at the floor-3 limit and the pin lever cannot close it -> apply
    # NOTHING and PASS, BEFORE any plan. Placed AFTER the 66 ms sanity gate (a degraded grabber FAILs
    # first). Gate on PURE deltas on BOTH paths: pure_deltas on the floor-aware path, a zero-pin
    # recompute on the fallback -- the pin-FOLDED deltas can UNDER-read a real spread to ~0 when
    # non-uniform leftover pins compensate the transport, masking a genuine misalignment (#1252 review).
    quantum_deltas = (pure_deltas if arrival_floors
                      else robust_deltas(tail, {s: 0 for s in sources}, min_valid_rounds)[0])
    if within_aligned_quantum(quantum_deltas):
        result["status"] = "already-aligned-quantum"
        result["plan"] = {}
        result["aligned_quantum_ms"] = round(DEFAULT_ALIGNED_QUANTUM_MS, 1)
        result["present_age_spread_ms"] = round(
            max(quantum_deltas.values()) - min(quantum_deltas.values()), 2)
        sys.stderr.write(
            f"[qr-align] #1252 ALREADY ALIGNED at the floor-3 quantum: cross-camera present-age "
            f"spread {result['present_age_spread_ms']:.1f} ms is within the N=2 60-into-30 lock-phase "
            f"quantum ({DEFAULT_ALIGNED_QUANTUM_MS:.1f} ms). The pin lever cannot close a "
            "sub-source-frame quantum; applying above-floor pins would only DOUBLE the spread (run "
            "1899055119). No pins applied; same-frame parity bar NOT widened.\n")
        return result

    # ADDITIVE PLAN (#1253): ADD each younger camera's present-age gap to its current pin (new_pin =
    # current_pin + delta) so the additive FIFO delays it into parity; the oldest-present camera keeps
    # its (reset=floor) pin. arrival_floors are used ONLY to budget-check the resulting present age.
    # No floors -> the floor3 (floor+delta) fallback, which also aligns under additive but is
    # budget-unchecked.
    if arrival_floors:
        result["present_age_deltas_ms"] = {s: round(v, 2) for s, v in pure_deltas.items()}
        plan, over_budget, missing = floor_aware_partition(
            arrival_floors, pure_deltas, floor_ms, max_abs_latency_ms, current_pins=current_pins,
            grid_inputs=grid_inputs)
        if missing:  # pragma: no cover -- unreachable unless the faster_missing invariant breaks
            # `missing` is provably empty here: the faster_missing pre-check above already cleared
            # arrival_floors (-> the floor3 fallback) for the IDENTICAL "a faster camera lacks a
            # floor" condition floor_aware_partition uses. Guard it defensively (a broken invariant
            # fails loud, never silently omits a camera from the plan) with a DISTINCT internal
            # message -- never re-duplicate floor_aware_pins' user-facing missing-abort wording,
            # which would silently drift from it (#1161 review).
            _emit_fail_diagnostics(rounds_ticks, sources, tail_start)
            raise AlignmentImpossible(
                "[qr-align] #1161 internal invariant: faster camera(s) "
                + ", ".join(repr(s) for s in missing) + " reached the floor-aware partition with no "
                "arrival floor (the faster_missing pre-check should have fallen back to floor3 first).")
        if over_budget:
            # #1161 BUDGET-BOUND SOFT-RELEASE (issue 1168). The tail is STABLE and within the spread
            # sanity (both proven above), but >=1 faster camera's alignment target exceeds the
            # achievable-latency ceiling -- the per-box arrival-floor difference is physically
            # budget-impossible to correct (a pin above the ceiling is forbidden by the deep-pin
            # doctrine). This is NOT a defect (an unstable / degraded-card tail FAILs above); it is the
            # CONSTANT cross-camera per-box floor offset issue 1168 tracks. Apply NOTHING (the align set
            # already sits at its natural floor after the two-phase reset), persist the residual into
            # the result JSON + emit a loud named marker, and PASS (exit 0) so the E2E proceeds. Owner
            # revision 2026-07-31 ("zelený gate najprv, pritvrdenie cez tickety") + the supervisor's
            # judgment: a stable, budget-impossible tail passes with a report-only residual; re-tighten
            # is issue 1168. NO within-budget partial apply -- the existing verify model requires FULL
            # cross-camera parity (never true while an over-budget camera stays at its floor), so a
            # partial apply cannot be certified by it; and applying nothing cannot mask a HOLD-INERT
            # defect (that FAIL stays fully intact on the within-budget-correctable path below).
            result["status"] = "budget-bound"
            result["budget_bound"] = True
            result["plan"] = {}
            result["over_budget"] = [
                {"source": s, "arrival_floor_ms": round(fl, 1), "delta_ms": round(hl, 1),
                 "target_ms": round(t, 1), "bound_ms": max_abs_latency_ms}
                for s, fl, hl, t in over_budget]
            result["report_only_residual_ms"] = round(worst, 1)
            result["retighten_budget_ms"] = retighten_budget_ms
            # issue 1168 RE-TIGHTEN: split the budget-bound branch by whether the surviving residual is
            # within the transient/quantum budget. WITHIN -> the issue-1161 soft-release (report-only,
            # exit 0). BEYOND -> a genuinely-worse cross-camera misalignment (>= ~3 source frames, not
            # the tolerated N=2 quantum) -> HARD-FAIL via AlignmentImpossible (the SAME abort mechanism
            # every other hard-fail path uses; the per-round table aids the post-mortem). Never widens
            # the 66 ms sanity or the 94 ms ceiling.
            if budget_bound_verdict(worst, retighten_budget_ms) == "hard-fail":
                _emit_fail_diagnostics(rounds_ticks, sources, tail_start)
                raise AlignmentImpossible(
                    budget_bound_hard_fail_report(over_budget, worst, retighten_budget_ms,
                                                  max_abs_latency_ms))
            # Report-only: the loud budget_bound_report() marker below + the persisted over_budget
            # / report_only_residual_ms JSON fully surface the residual; the per-round frame_id table
            # (_emit_fail_diagnostics) is a FAIL-path debugging aid, not emitted on this PASS (#1161 review).
            sys.stderr.write(budget_bound_report(over_budget, worst, max_abs_latency_ms) + "\n")
            return result
    else:
        note = ("partial/unusable arrival-floor audit" if jitter_json
                else "no per-source arrival-floor measurement (--jitter-json absent)")
        sys.stderr.write(
            f"WARNING: [qr-align] #1253 {note} -- falling back to the floor+delta plan (additive: it "
            "still aligns, but with NO budget check against the 94 ms ceiling). The two-phase "
            "reset+audit (qr-align.sh) enables the budget-checked plan.\n")
        plan = floor3_pins(deltas, floor_ms)
    result["plan"] = plan

    if not execute:
        result["status"] = "plan-only"
        return result

    import obs_phase2
    ws = obs_phase2._conn(host, password)
    try:
        result["applied"] = apply_pins(ws, plan, True)
    finally:
        ws.close()

    # #1168: from the moment apply_pins wrote the plan above, ANY abort (the AlignmentImpossible
    # "camera alignment FAILED (rc=1)" branch, or an unexpected error) must RESTORE the strih pins
    # this step overwrote back to their pre-align values (current_pins, read at align()'s start =
    # the post-reset floor on the two-phase path) so the rig is never left on the partial plan pins
    # (run 34973535496: cam1 20 / cam4 19 / cam5-7 36/36/37 left DIRTY, restored by hand). The
    # two-phase reset already floored the #900 re-anchor pins BEFORE this run, and cleanup()'s
    # `teardown --host STRIH` restores only the stream-hold / measurement-eq snapshots (obs_phase2.py
    # ~line 600 / _MEASUREMENT_EQ_STATE_KEY), NEVER the aligner's pins -- so this is the only restore
    # path for them. Best-effort + LOUD: a restore failure re-raises the ORIGINAL abort reason.
    try:
        time.sleep(settle_s)
        # Re-measure to a STABLE TAIL too, so a pin-change transient is not re-caught (#1160).
        verify_ticks, _, vstatus = measure_stable_tail(
            sources, host, password, width=width, height=height, run_id=run_id,
            stable_tail_rounds=stable_tail_rounds, stable_tol_ids=stable_tol_ids,
            stable_outlier_tol_ids=stable_outlier_tol_ids,
            parity_tol_ids=parity_tol_ids, min_parity_rounds=min_parity_rounds,
            min_valid_rounds=min_valid_rounds, budget_s=measure_budget_s, max_rounds=max_measure_rounds,
            saver=saver)
        vtail_start = vstatus.tail_start
        vtail = verify_ticks[vtail_start:] if vtail_start is not None else verify_ticks
        post_spread, post_ok = _full_round_parity(vtail, sources, parity_tol_ids, min_parity_rounds)
        result["post_spread_ids"] = post_spread
        result["verify_stable"] = vstatus.done
        if not (vstatus.done and post_ok):
            # Name the still-offending cameras (post-apply per-camera deltas over the verify tail).
            post_pins = read_current_pins(sources, host, password)
            post_deltas = {}
            for rnd in vtail:
                d = round_deltas(rnd, post_pins)
                if d:
                    for s, v in d.items():
                        post_deltas.setdefault(s, []).append(v)
            named = {s: round(statistics.median(v), 1) for s, v in post_deltas.items()} if post_deltas \
                else "unverifiable"
            # #1161: which sources did the plan ask to ADD hold (the direction the FIFO cannot execute
            # on a live pin change)? A non-empty set on a STABILIZED-but-off-parity tail is WHY the
            # residual did not close -- the config pin moved (read-back confirmed) but the presented
            # frame did not. Record it + emit before/after telemetry so the operator sees where the pin
            # went (item 4), then attribute the abort precisely rather than a generic "did NOT hold".
            inert = pins_requiring_more_hold(current_pins, plan)
            result["post_residual_deltas_ms"] = named
            result["hold_inert_ms"] = inert
            sys.stderr.write(format_pin_apply_report(
                current_pins, post_pins, result.get("median_deltas_ms"), named, inert) + "\n")
            _emit_fail_diagnostics(verify_ticks, sources, vtail_start)  # the RE-MEASURED rounds
            if vstatus.done and inert:
                # The tail STABILIZED but stayed off-parity, and the plan raised pins. Attribute
                # PRECISELY by WHICH plan was applied, never the generic "did NOT hold" (which reads as
                # flakiness/settle and sends the next worker chasing ruled-out hypotheses). Parity
                # tolerance is NOT widened either way.
                if arrival_floors:
                    # #1253 additive path: additive hold pins were applied (read-back confirmed) but the
                    # residual did not close -- so under the ADDITIVE FIFO the frame did not move by the
                    # added hold (the frame-mover build is not deployed on strih, or the transport floor
                    # shifted mid-run).
                    raise AlignmentImpossible(
                        floor_aware_stuck_abort_reason(plan, arrival_floors, post_pins, named, floor_ms))
                # Fallback path (no arrival-floor measurement): the floor3 hold pins were applied but the
                # frame did not move -- the pre-fix generic hold-inert attribution (issue 1003 Stage-2).
                raise AlignmentImpossible(hold_inert_abort_reason(inert, post_pins, named))
            why = ("did not STABILIZE" if not vstatus.done
                   else f"stabilized at frame_id spread {post_spread} (> {parity_tol_ids})")
            raise AlignmentImpossible(
                f"[qr-align] applied floor-3 pins {plan} but the re-measured tail {why} -- alignment "
                f"did NOT hold. Per-camera residual deltas (ms): {named}.")
        result["status"] = "aligned"
        return result
    except BaseException:
        _restore_after_abort(plan, current_pins, host, password, floor_ms)
        raise


def _grid_inputs_from_cli(strih_log):
    """Issue 1367 slice D1b: the confirmed D1 grid inputs of `--strih-log` ({src:
    source_interval_ns}), or None. An unreadable log WARNS and keeps the head-skew arithmetic (the
    pre-D1 behaviour, never an abort). A log with grid inputs reads GENLOCK_N2_AGE_BASE_NS from the
    vendored C right away, so a missing constant fails CLOSED before any measurement or pin write."""
    if not strih_log:
        return None
    import genlock_n2_grid
    try:
        grid = genlock_n2_grid.read_grid_inputs(strih_log)
    except OSError as exc:
        sys.stderr.write(
            f"WARNING: [qr-align] issue 1367 could not read --strih-log {strih_log!r} ({exc}) -- "
            "every source keeps the latency + head-skew arrival floor.\n")
        return None
    if grid:
        try:
            genlock_n2_grid.load_age_base_ns()
        except genlock_n2_grid.N2GridConstantError as exc:
            raise SystemExit(f"[qr-align] issue 1367 N>=2 grid twin: {exc}") from exc
    return grid


def main(argv=None):
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--host", required=True)
    ap.add_argument("--password", default=os.environ.get("OBS_PASSWORD", ""))
    ap.add_argument("--sources", required=True,
                    help="comma-separated strih inputs to align, e.g. 'NDI cam1,NDI cam2,NDI cam4'")
    # #1160 stable-tail measurement knobs (replace the old fixed --rounds / --verify-rounds):
    ap.add_argument("--stable-tail-rounds", type=int, default=DEFAULT_STABLE_TAIL_ROUNDS,
                    help="K: consecutive mutually-stable rounds that prove convergence (#1160)")
    ap.add_argument("--stable-tol-ids", type=int, default=DEFAULT_STABLE_TOL_IDS,
                    help="the tight CLEAN band: in-band tail spreads within this many frame_ids (#1160)")
    ap.add_argument("--stable-outlier-tol-ids", type=int, default=DEFAULT_STABLE_OUTLIER_TOL_IDS,
                    help="a lone near-band spread blip within this many ids of the clean band is "
                         "SKIPPED, not a reset -- outlier-tolerant stable tail (#1161)")
    ap.add_argument("--measure-budget-s", type=float, default=DEFAULT_MEASURE_BUDGET_S,
                    help="total wall-clock bound on the measure phase (#1160)")
    ap.add_argument("--max-measure-rounds", type=int, default=DEFAULT_MAX_MEASURE_ROUNDS,
                    help="hard round cap on the measure phase (#1160)")
    ap.add_argument("--min-valid-rounds", type=int, default=DEFAULT_MIN_VALID_ROUNDS)
    ap.add_argument("--min-parity-rounds", type=int, default=DEFAULT_MIN_PARITY_ROUNDS)
    ap.add_argument("--max-delta-ms", type=float, default=DEFAULT_MAX_DELTA_MS)
    ap.add_argument("--parity-tol-ids", type=int, default=DEFAULT_PARITY_TOL_IDS)
    ap.add_argument("--floor-ms", type=int, default=DEFAULT_FLOOR_MS)
    ap.add_argument("--width", type=int, default=DEFAULT_WIDTH)
    ap.add_argument("--height", type=int, default=DEFAULT_HEIGHT)
    ap.add_argument("--settle-s", type=float, default=DEFAULT_SETTLE_S)
    # #1161/#1253: the strih genlock audit (genlock-jitter-report --json) that supplies each source's
    # ABSOLUTE arrival present age (latency_ms + mean_head_skew_ms), used to BUDGET-CHECK the additive
    # plan against the 94 ms ceiling. Without it the plan still aligns (floor+delta) but budget-unchecked.
    ap.add_argument("--jitter-json", default=None,
                    help="genlock-jitter-report --json file (strih audit) -> per-source arrival "
                         "floor for the #1253 additive plan's budget check; without it, budget-unchecked")
    # issue 1367 slice D1b: the raw strih audit window --jitter-json was made from. The inputs it
    # confirms as D1 grid inputs (n2_early= on every line + N >= 2) read the grid twin's present age.
    ap.add_argument("--strih-log", default=None,
                    help="issue 1367 D1b: the raw strih audit log --jitter-json was made from; its "
                         "confirmed N>=2 grid inputs use the grid present age of the pin (whole-frame "
                         "holds, budget on the resulting age). Absent/unreadable -> latency + skew.")
    ap.add_argument("--max-abs-latency-ms", type=float, default=DEFAULT_MAX_ABS_LATENCY_MS,
                    help="#1161 absolute achievable-latency ceiling; a target above it FAILs loud "
                         "(transport floor too high) rather than deep-pinning (default 94)")
    ap.add_argument("--align-retighten-budget-ms", type=float,
                    default=DEFAULT_ALIGN_RETIGHTEN_BUDGET_MS,
                    help="issue 1168 re-tighten: a BUDGET-BOUND surviving residual ABOVE this HARD-FAILs "
                         "the run; at/below it soft-releases (report-only). Default = the observed "
                         "~2-source-frame N=2 quantum band + headroom; LOWER it toward the parity gate "
                         "as the quantum improves (default 45). A value >= --max-delta-ms disarms the "
                         "re-tighten (the spread sanity gate aborts first) -- a WARNING is emitted then.")
    # #1209: persist the raw PNG of any UNDECODABLE align screenshot into this dir (the caller passes
    # the run dir, e.g. recording-e2e's OUTDIR -- the same "caller supplies a path" convention as
    # --jitter-json), so a reproducible [4i/8align] abort can be root-caused from pixels. Absent =
    # persistence off (byte-identical gate behaviour + exit codes).
    ap.add_argument("--screenshot-dir", default=None,
                    help="#1209 dir to persist undecodable-round screenshots into (default: off)")
    ap.add_argument("--screenshot-cap", type=int, default=DEFAULT_SCREENSHOT_SAVE_CAP,
                    help="#1209 max undecodable-round PNGs saved PER CAMERA (default %(default)s; "
                         "over-cap occurrences are counted, not written)")
    ap.add_argument("--reset-to-floor", action="store_true",
                    help="#1161 two-phase reset PHASE 0: force every --sources pin to --floor-ms and "
                         "exit (the caller settles + re-fetches the audit so floors are TRUE "
                         "transports). Mutually exclusive with the measure/plan/--execute flow.")
    ap.add_argument("--floor-samples-ok", action="store_true",
                    help="#1168: read --jitter-json and EXIT 0 iff every --sources arrival floor is "
                         "well-sampled (>= MIN_FLOOR_SAMPLES), else EXIT 1 -- the sufficiency check "
                         "qr-align.sh gates a bounded audit RE-FETCH on before the budget-unchecked "
                         "fallback. Read-only; mutually exclusive with the measure/plan/--execute flow.")
    ap.add_argument("--equalization-plan", action="store_true",
                    help="#1168 task 2/3 DIAGNOSTIC: read --jitter-json, print the per-box "
                         "equalization plan + meta (anchor/pre/post spread/reducible), the "
                         "cross-camera floor spread and the re-tighten hard-fail verdict as JSON, and "
                         "exit 0. Read-only; mutually exclusive with the measure/plan/--execute flow.")
    ap.add_argument("--persist-baseline", action="store_true",
                    help="#1168 task 2(b): with --equalization-plan, ALSO print the strih baseline "
                         "block to persist in latency-pins-baseline.json via a PR. For the current "
                         "sub-frame data this is floor-3 (a documented no-op).")
    ap.add_argument("--execute", action="store_true",
                    help="APPLY the floor-aware pins (default: DRY-RUN -- measure + plan, write nothing)")
    ap.add_argument("--measure-only", action="store_true",
                    help="issue 1349: converge the stable tail EXACTLY as the dry-run does, then "
                         "print ONLY a JSON object of per-source capture-lag in SOURCE FRAMES "
                         "relative to the fastest (0 = fastest, negative = frames behind) + "
                         "spread_frames + rounds_used, and EXIT 0 writing NOTHING to OBS. The "
                         "[4i/8align] re-init loop polls this. Read-only; mutually exclusive with "
                         "the plan/--execute flow.")
    a = ap.parse_args(argv)

    sources = [s.strip() for s in a.sources.split(",") if s.strip()]
    if not sources:
        raise SystemExit("[qr-align] --sources is empty")
    grid_inputs = _grid_inputs_from_cli(a.strih_log)

    # issue 1168 review 🔵: a re-tighten budget >= the spread sanity DISARMS the hard-fail (the 66 ms
    # sanity gate aborts first, so the budget-bound hard-fail branch is unreachable). Warn LOUD rather
    # than silently claim "a residual above it hard-fails".
    if a.align_retighten_budget_ms >= a.max_delta_ms:
        sys.stderr.write(
            f"WARNING: [qr-align] #1168 --align-retighten-budget-ms {a.align_retighten_budget_ms:.0f} >= "
            f"--max-delta-ms {a.max_delta_ms:.0f}: the re-tighten hard-fail is DISARMED (the spread sanity "
            "gate aborts a wider spread first, so no budget-bound residual can exceed this budget).\n")

    if a.measure_only:
        # issue 1349: measure-only -- converge the stable tail with the SAME measurement path the
        # dry-run uses, then print the per-source frame-lag table. Write NOTHING (no pins): only the
        # read-only barrier screenshots inside measure_stable_tail touch the WS. saver=None (a bare
        # measure persists no screenshots). Mutually exclusive with the measure/plan/--execute flow.
        rounds_ticks, _run_id, status = measure_stable_tail(
            sources, a.host, a.password, width=a.width, height=a.height, run_id=None,
            stable_tail_rounds=a.stable_tail_rounds, stable_tol_ids=a.stable_tol_ids,
            stable_outlier_tol_ids=a.stable_outlier_tol_ids, parity_tol_ids=a.parity_tol_ids,
            min_parity_rounds=a.min_parity_rounds, min_valid_rounds=a.min_valid_rounds,
            budget_s=a.measure_budget_s, max_rounds=a.max_measure_rounds)
        table = measure_only_table(rounds_ticks, status.tail_start, sources,
                                   min_valid_rounds=a.min_valid_rounds,
                                   converged=status.done)
        print(json.dumps(table, default=str))
        return 0

    if a.reset_to_floor:
        n = reset_pins_to_floor(sources, a.host, a.password, a.floor_ms)
        print(f"[qr-align] #1161 reset {n} source(s) to the {a.floor_ms} ms floor "
              "(settle + re-fetch the audit before the floor-aware plan).", file=sys.stderr)
        return 0

    if a.floor_samples_ok:
        # #1168: read-only sufficiency check on the post-reset audit -> exit 0 (well-sampled) / 1
        # (a floor is missing or a phantom) / 2 (no/unreadable --jitter-json). qr-align.sh gates a
        # bounded re-fetch on a non-zero exit.
        if not a.jitter_json:
            print("[qr-align] #1168 --floor-samples-ok requires --jitter-json", file=sys.stderr)
            return 2
        try:
            with open(a.jitter_json, encoding="utf-8") as f:
                jj = json.load(f)
        except (OSError, ValueError) as exc:
            print(f"[qr-align] #1168 --floor-samples-ok: could not read --jitter-json "
                  f"{a.jitter_json!r} ({exc})", file=sys.stderr)
            return 2
        ok = floor_samples_sufficient(jj, sources, grid_inputs=grid_inputs)
        print(f"[qr-align] #1168 arrival-floor audit samples "
              f"{'SUFFICIENT' if ok else 'INSUFFICIENT (>=1 align source missing a well-sampled floor)'} "
              f"for {sources}", file=sys.stderr)
        return 0 if ok else 1

    if a.equalization_plan:
        # #1168 task 2/3 DIAGNOSTIC (read-only): print the per-box equalization plan + the jitter-floor
        # spread + the re-tighten verdict from --jitter-json. NEVER writes a pin; the supervisor uses
        # this to decide the grabber-vs-pin lever (issue 1168 sub-frame finding).
        if not a.jitter_json:
            print("[qr-align] #1168 --equalization-plan requires --jitter-json", file=sys.stderr)
            return 2
        try:
            with open(a.jitter_json, encoding="utf-8") as f:
                jj = json.load(f)
        except (OSError, ValueError) as exc:
            print(f"[qr-align] #1168 --equalization-plan: could not read --jitter-json "
                  f"{a.jitter_json!r} ({exc})", file=sys.stderr)
            return 2
        floors = arrival_floors_from_jitter(jj, sources, grid_inputs=grid_inputs)
        plan, meta = floor_equalization_plan(
            floors, a.floor_ms, max_abs_latency_ms=a.max_abs_latency_ms, sanity_ms=a.max_delta_ms)
        spread = cross_camera_floor_spread(floors)
        payload = {
            "arrival_floors_ms": {s: round(v, 1) for s, v in floors.items()},
            "plan": plan,
            "floor_spread_ms": round(spread, 2),
            "floor_spread_hard_fail": floor_spread_hard_fail(spread),
            "floor_spread_tolerance_ms": DEFAULT_FLOOR_SPREAD_TOLERANCE_MS,
            **meta,
        }
        if a.persist_baseline:
            payload["baseline_strih_block"] = baseline_strih_block(plan, sources, a.floor_ms)
        print(json.dumps(payload, default=str))
        return 0

    jitter_json = None
    if a.jitter_json:
        try:
            with open(a.jitter_json, encoding="utf-8") as f:
                jitter_json = json.load(f)
        except (OSError, ValueError) as exc:  # unreadable / malformed -> fall back, logged loudly
            sys.stderr.write(
                f"WARNING: [qr-align] #1253 could not read --jitter-json {a.jitter_json!r} "
                f"({exc}) -- proceeding without arrival-floor measurement (budget-unchecked fallback).\n")

    # #1209: a screenshot persister for undecodable align rounds (None = off, byte-identical gate).
    saver = ScreenshotSaver(a.screenshot_dir, a.screenshot_cap) if a.screenshot_dir else None
    try:
        result = align(
            sources, a.host, a.password,
            execute=a.execute, stable_tail_rounds=a.stable_tail_rounds,
            stable_tol_ids=a.stable_tol_ids, stable_outlier_tol_ids=a.stable_outlier_tol_ids,
            min_valid_rounds=a.min_valid_rounds, min_parity_rounds=a.min_parity_rounds,
            max_delta_ms=a.max_delta_ms, parity_tol_ids=a.parity_tol_ids, floor_ms=a.floor_ms,
            width=a.width, height=a.height, measure_budget_s=a.measure_budget_s,
            max_measure_rounds=a.max_measure_rounds, settle_s=a.settle_s,
            jitter_json=jitter_json, max_abs_latency_ms=a.max_abs_latency_ms,
            retighten_budget_ms=a.align_retighten_budget_ms, saver=saver,
            grid_inputs=grid_inputs)
    finally:
        # #1209: surface the persisted-screenshot summary on BOTH the success and the
        # AlignmentImpossible abort paths (near the 'decoded per camera:' diagnostics), so the run
        # log points a post-mortem straight at the pixels.
        if saver is not None:
            sys.stderr.write(saver.summary() + "\n")

    print(json.dumps(result, default=str))
    status = result.get("status")
    tail = (f"stable tail {result.get('tail_rounds')}/{result.get('measure_rounds_total')} rounds, "
            f"{result.get('measure_reason')}")
    if status == "already-aligned":
        print(f"[qr-align] host={a.host} ALREADY ALIGNED (spread {result['pre_spread_ids']} id; "
              f"{tail}).", file=sys.stderr)
    elif status == "already-aligned-quantum":
        # #1252: the cross-camera present-age spread is within the N=2 lock-phase quantum -> already
        # aligned to the floor-3 achievable limit; no pins applied, exit 0 (the E2E proceeds).
        print(f"[qr-align] host={a.host} ALREADY ALIGNED at the floor-3 quantum (present-age spread "
              f"{result.get('present_age_spread_ms')} ms < {result.get('aligned_quantum_ms')} ms = "
              f"one source frame + hysteresis; {tail}); no pins applied.", file=sys.stderr)
    elif status == "plan-only":
        print(f"[qr-align] host={a.host} DRY-RUN floor-3 plan (spread {result['pre_spread_ids']} id; "
              f"{tail} -> would set {result['plan']}); re-run with --execute to apply.",
              file=sys.stderr)
    elif status == "aligned":
        print(f"[qr-align] host={a.host} ALIGNED: set {result['plan']}, re-measured spread "
              f"{result['post_spread_ids']} id (<= {a.parity_tol_ids}); {tail}.", file=sys.stderr)
    elif status == "budget-bound":
        # #1161 / issue 1168: the correction is physically budget-impossible AND the surviving residual
        # is WITHIN the transient budget (a residual ABOVE it now HARD-FAILs via AlignmentImpossible and
        # never reaches here) -> PASS with a report-only residual, exit 0 (the E2E proceeds). The JSON
        # above carries over_budget + report_only_residual_ms + retighten_budget_ms.
        over = ", ".join(o["source"] for o in result.get("over_budget", []))
        print(f"[qr-align] host={a.host} BUDGET-BOUND (issue 1168): correction budget-impossible for "
              f"{over} (target > {a.max_abs_latency_ms:.0f}ms ceiling); no pins applied, report-only "
              f"residual ~{result.get('report_only_residual_ms')} ms survives WITHIN the "
              f"{a.align_retighten_budget_ms:.0f} ms transient budget (issue 1168 re-tighten: a residual "
              f"ABOVE it hard-fails); {tail}.",
              file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
