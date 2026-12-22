---
paths:
  - "tests/genlock_relock_selection_parity.rs"
  - "vendor/obs-studio/libobs/obs-source.c"
  - "tests/genlock_shallow_depth_wiring_1367.rs"
  - "tests/genlock_shallow_depth_parity_1367.rs"
  - "tests/genlock_shallow_sticky_parity_1367.rs"
  - "tests/genlock_n1_lift/mod.rs"
---

# The N==1 PIN-DERIVED DEPTH (issue 1367) — one depth after every restart

The full text of this rule is in `.claude/rules-reference/genlock-n1-pin-derived-depth.md`, which is not loaded automatically: before you change this area, grep that file for the topic, or take the line number from the index, and read that section there.

## Index of the full text (line number: section)

- 5: What and where
- 34: The four things that went wrong first (do not undo them)
- 60: Known limits (measured)
- 75: Verification recipe
- 90: Live acceptance (supervisor)
- 97: The SHALLOW per-lock depth (ROZHODNUTÉ 5827497952)
  - 99: **Why.** A shallow N==1 source (resolume `sp-*_video`, strih-snv `CG-obs`, pin 3 ms, base 1) is never deep, so the pin rule above never…
  - 105: **The rule.** After each LOCK, measure the ARRIVAL FLOOR (the ROUNDED age of the newest queued frame at the tick's SCHEDULED instant…
    - 123: What carries it (do not undo):
    - 124: The rounded floor, not a raw `ceil`.
    - 130: Sampled at the PRESENT TAIL only
    - 135: Relock = ACQUIRE (`genlock_shallow_relock = boundary == 0` at the top of the tick) or a GAP RESYNC whose missing-stamp gap is ≥ 1 s
    - 141: A rising arrival re-measures without a relock
    - 145: An N==1 source with no depth, no window and no cap opens a window by itself
    - 147: Deep sources keep the pin rule.
    - 157: The #859 queue-length drain stays out while D governs
    - 160: **imag (item 4):** libobs has no box identity (imag and strih share input names), so the box declares it: `setup-imag.sh` step 13 writes…
    - 177: Observability: one `genlock-shallow-lock '<src>': depth_frames= floor_max_frames= base_frames= latch_floor_frames= spread_frames= rejects=…
- 183: The latch never latches an outlier (design 5830750134)
  - 185: **Why.** Live 25.9.2026 12:01:17 on resolume: a SongPlayer song change pushed `sp-slow_video`'s arrival floor to 11 frames inside the…
    - 202: What carries it (do not undo):
    - 203: The cap is sized from the live healthy latches
    - 206: The spread bound is 1, not 2.
    - 209: The histogram is cleared on the window's FIRST sample
    - 211: A clamped latch under a genuinely slow arrival must not churn
    - 214: The downward watches are LATCHED-only.
    - 217: (d) keeps "a new lock applies at once"
    - 221: Bench (`vstack:cambox/src/genlock_shallow_av_bench.rs`, `Scenario::burst` = +300 ms on the frames after the sender restart): a 150 ms / 1 s…
  - 230: Known limit (review round 1): an unreachable D has no two-clock bench case.
  - 237: Live acceptance (supervisor).
  - 241: **Verification.** Authority + the grid-bench port + the two-clock A/V bench: the `genlock_grid`, `genlock_backlog`, `genlock_n1_depth`…
  - 259: Bench pitfalls (issue 1367 review rounds 2-3 — both were shipped once and caught later).
  - 269: The grid-bench port carries the rule
  - 275: Live acceptance (supervisor).
- 281: A skipped stamp never shortens D — the GAP hold (design 5833339163)
  - 283: **Why.** Live resolume 25.9.2026 15:29: a SongPlayer song change + operator scene switches made the sender skip stamps on `sp-slow_video`…
  - 313: Known limit (review round 1).
  - 321: **Bench** (`genlock_shallow_av_bench.rs`, `Scenario::song_change` = for 12 s skip 1 / 2 / 3 stamps every 500 ms on the 40–64 ms feed): RED…
  - 331: Live acceptance (supervisor).
- 337: The latch budgets the receive-time arrival lag (ROZHODNUTÉ 5842640404, re-baseline 5842656021)
  - 339: **Why.** Acceptance read 5842599404 (resolume, after songplayer 147 made idle == playing path): every song start still logged…
    - 354: What carries it (do not undo):
    - 355: No budget on a min-latency (imag) box (ROZHODNUTÉ 5842848307, option 2 of Design-question 5842838431).
    - 362: **ONE budget constant.** The 15 ms `GENLOCK_N2_JITTER_BUDGET_NS` of the N>=2 conveyor (#1354), no second shallow-only constant; the parity…
    - 364: The histogram reads the budgeted floor, the watch reads the raw one.
    - 367: **Monotone in the lag**, so the histogram's p90 of the budgeted bins IS the budgeted p90 lag.
    - 368: The lag is the LAST RECEIVED frame's
    - 375: A lock made while content plays latches on the content lag.
    - 378: The `wanted_frames=` report mixes floors on a clamped latch.
  - 382: Re-baseline (ROZHODNUTÉ 5842656021).
  - 389: **Bench** (`genlock_shallow_av_bench.rs`, `song_start(idle, content, D)` = the lag band steps at 1500 s): 24–26 -> 35–37 ms latches D 3 on…
  - 401: Live acceptance (supervisor).
- 408: An idle re-lock keeps the STICKY content floor (design 5844353368)
  - 410: **Why.** Acceptance read on the budget slice (resolume log `2026-09-26 09-29-12.txt`): the OBS start at 09:29:22 latched `sp-slow_video` D…
    - 426: What carries it (do not undo):
    - 427: Observed exactly like the latch measures.
    - 432: "Audio flowing" = the hold mode is `timecode`.
    - 436: Decay: one frame per 30 min
    - 439: **In-process only.** bzalloc'd 0, never persisted; no relock / flush / pin-change seam clears it (the wiring gate pins…
    - 443: The latch LIMITS the sticky input to `base + N1_SHALLOW_MAX_EXTRA_FRAMES − 1` (review round 1).
    - 448: **Unchanged:** the clamp (base + 3), the imag min-latency cap, the rise / fell / unreachable / relocks watches.
    - 451: Observability: `genlock-shallow-lock … rejects= sticky_floor_frames= wanted_frames= …` — a latch whose `depth_frames` is above…
  - 456: **Bench** (`genlock_shallow_av_bench.rs` `Scenario.songs` + `content_ms`, the scenario in its child `genlock_shallow_av_bench_sticky.rs`…
  - 472: Live acceptance (supervisor).
- 477: Router entry (moved from CLAUDE.md, issue 1552)

<!-- rules-split 1ffe56dc c560e309 49f8a018 9ce6bc9e 90b9bd53 39c66176 fc452870 b43d33ef c0205b4c 1887ad4b 739f416b 3cd831a6 f8ff04e9 128095a2 c10b88e4 6f2ee94c d3d2ad5c bb7d3539 f0b5284a a816e8ab e20c5a67 79685267 5b04ef61 e732917f cba0abc4 815b31a2 ff9b7026 9c7f8c2f -->

## Newest sections, in full

## The latch budgets the receive-time arrival lag (ROZHODNUTÉ 5842640404, re-baseline 5842656021)

**Why.** Acceptance read 5842599404 (resolume, after songplayer 147 made idle == playing path):
every song start still logged `genlock-shallow-remeasure reason=rise`, ~3 s later a latch 2 -> 3
frames, `audio_slews` +1 and a +30 ms audio slew over ~35 s. SongPlayer's `send_video_async` costs
+8..11 ms more on playing content than on black, so real frames ARRIVE ~10 ms older while the stamps
do not move. The latch made on idle sat one frame short whenever the idle lag was within ~10 ms under
a frame edge. The tick-read floor cannot budget that: since the per-second grid it is whole frames
(`ceil(lag / interval)` ± 2 ms), and a budget on it adds a frame on EVERY source (the rejected
always-+1 approach) without even stopping the re-measure.

[… the earlier parts of this section are in the reference file]

- **ONE budget constant.** The 15 ms `GENLOCK_N2_JITTER_BUDGET_NS` of the N>=2 conveyor (#1354), no
  second shallow-only constant; the parity lift already lifts its `#define`.
- **The histogram reads the budgeted floor, the watch reads the raw one.** A raw tick floor at or
  over D is a rise of MORE than the budget: after a budgeted latch the margin to a `rise` is >= 15 ms
  by construction. If the watch read the budgeted floor the margin would be ~0 again.
- **Monotone in the lag**, so the histogram's p90 of the budgeted bins IS the budgeted p90 lag.
- **The lag is the LAST RECEIVED frame's**, which is the newest queued frame (the push appends
  under the lock the release tick reads it under). It includes the receive-thread wall read, so a
  `#797 slow output_video` stall (5–17 ms) enters it; the p90 over 90 ticks absorbs an occasional
  one, and a sustained one is exactly the arrival the budget covers. Every received frame overwrites
  it, so no other invalidation seam is needed. A wall step is not gated by `on_grid` here: the p90
  over 90 ticks absorbs a step's transient, and a lasting sender/receiver clock offset biases the
  receive lag and the raw tick floor alike.
- **A lock made while content plays latches on the content lag.** D depends on what the sender is
  doing at the lock (the bench's 18–20 ms content relock is D 3 while its 7–9 ms idle locks are D 2);
  the rise watch only ever moves D up past the budget, never back down while latched.
- **The `wanted_frames=` report mixes floors on a clamped latch.** Past the clamp it falls back to the
  RAW window max (`floor_max_frames`) when that asks for more than the budgeted p90; otherwise it is
  the budgeted `base + p90 + 1`. Report-only.

**Re-baseline (ROZHODNUTÉ 5842656021).** A feed whose p90 lag sits within 15 ms under a frame edge
latches one frame deeper — the feeds a content change would push across it: `NDI test` (22–31 ms)
D 2 -> 3, `sp-slow` (40–64 ms) D 3 -> 4 (100 -> 133 ms, audio follows), the 40–64 ms transient and
song-change cases re-baselined with it. `cg-obs` (28–40 ms, D 3), the 50–80 ms straddle (D 4) and
the restart-band case are unchanged; the 28–40 -> 70–95 ms rise now re-latches onto the base + 3
clamp (reported `capped`). A band far under the edge pays nothing: idle 8 ms stays D 2.

**Bench** (`genlock_shallow_av_bench.rs`, `song_start(idle, content, D)` = the lag band steps at
1500 s): 24–26 -> 35–37 ms latches D 3 on idle, 0 re-measures (`Run.latches` = 3), 0 slews;
7–9 -> 18–20 ms keeps the idle locks on D 2 through the song start (the sender-restart lock made ON the
18–20 ms content lag is 3 — 20 + 15 ms crosses the edge, the same formula); 7–9 -> 59–61 ms
re-measures once onto D 4 and slews once. Parity: latch-floor vectors at both edges, two intervals,
a degenerate interval and the saturation, plus a tick sequence whose latch floor differs from the
raw floor (latched `… 3 4`), then a marker window on the raw floor (`… 2`). Marker path: a 60p unit
case (8 ms lag: raw 1, budgeted 2) latches D 2 governed with the marker and D 3 without; the 30p
two-clock bench at 24–26 ms keeps D 2, never `capped`, on the marker and D 3 without. C mutation
sweep: 9/9 RED (histogram / window max / watch reading the wrong floor, the marker condition dropped
either way or inverted, no ceil, no budget, degenerate interval, saturation).

**Live acceptance (supervisor).** Full-bundle deploy on resolume. Across >= 2 song starts: no
`genlock-shallow-remeasure`, `shallow_latches=` flat, `audio_slews=` flat, `audio_pairing_offset_ms`
0; `sp-*_video` latch lines show `latch_floor_frames=` one over the raw `floor_max_frames=` where the
idle lag is within 15 ms of an edge. On imag (the marker) the latch shows no budget:
`latch_floor_frames=` equals the raw floor, `shallow_capped=0`, D 2 governed; the cap still reports a
genuinely slow input (raw floor over base).

## An idle re-lock keeps the STICKY content floor (design 5844353368)

**Why.** Acceptance read on the budget slice (resolume log `2026-09-26 09-29-12.txt`): the OBS start
at 09:29:22 latched `sp-slow_video` D 4 on playing content (`latch_floor_frames=3`); the idle
SongPlayer re-lock at 09:33:23 re-latched every `sp-*` on black frames at D 2
(`latch_floor_frames=1`); each song start then re-measured (`reason=rise` at 09:34:48 / 09:36:50 /
09:38:20) and slewed the audio. A per-lock latch taken on idle cannot represent content, and every
sender re-lock (song change, E2E restart, reconnect) reset it to the idle level. The idle→content
lag jump is > 15–20 ms (receive-side decode scales with content), beyond the arrival-jitter budget.

| Piece | Rust (`vstack:rig/core/src/genlock_n1_depth.rs`) | C (`obs-source.c`) |
|---|---|---|
| state | `ShallowSticky` (floor, seen instant, block ticks, block histogram) | `genlock_shallow_sticky_{frames,seen_ns,obs_ticks,obs_hist}` (obs-internal.h) |
| observe / decay / clear | `n1_shallow_sticky_track(&mut ShallowSticky, &ShallowTick, audio_flowing, tick_wall)` | `genlock_n1_shallow_sticky_track` (in the lifted N==1 block) |
| decay | `N1_SHALLOW_STICKY_DECAY_NS` (30 min) | `GENLOCK_N1_SHALLOW_STICKY_DECAY_NS` |
| latch reads it | `ShallowTick.sticky_floor_frames`, limited to `base + 2`: D = `max(base, p90, sticky) + 1` | the `sticky_floor_frames` scalar of `genlock_n1_shallow_track` |
| audio flowing | the bench `Fifo.audio_flowing` (the A/V bench: audio leg mode `Timecode`) | `source->genlock_audio_hold_mode == GENLOCK_AUDIO_HOLD_TIMECODE` |

What carries it (do not undo):
- **Observed exactly like the latch measures.** A 90-tick on-grid block of the BUDGETED latch floor
  while the audio flows, read at its p90. It counts only with a p90 − p10 spread within one frame
  (a transient never becomes sticky), a p90 above base (a floor at base asks for nothing — every
  deep source; a pin lowered from a deep value never inherits it) and under the over-clamp bin. A counting block at or above the floor
  raises it or resets its decay clock; a relock or an audio-less tick restarts the block.
- **"Audio flowing" = the hold mode is `timecode`.** libobs has no silence detector; live the mode is
  `timecode` across idle and playing. The floor is a MAX, so an idle block never raises it; it only
  refreshes the clock where the idle lag genuinely sits at that level. A video-only source (cameras)
  never reaches `timecode`, so it keeps no sticky floor and behaves exactly as before.
- **Decay: one frame per 30 min** of scheduled-tick wall time without an observation at the level (a
  wall stepped back never decays it). A genuinely faster sender recovers its shallower D at its next
  lock after the decay.
- **In-process only.** bzalloc'd 0, never persisted; no relock / flush / pin-change seam clears it
  (the wiring gate pins `source->genlock_shallow_sticky_frames =` at 0 occurrences). An OBS restart
  starts without it, so the first song after an OBS start may still re-measure once. An N>=2 tick
  and the min-latency (imag) box clear it (no sticky floor, no budget on the marker box).
- **The latch LIMITS the sticky input to `base + N1_SHALLOW_MAX_EXTRA_FRAMES − 1` (review round 1).**
  The floor is absolute frames, so one recorded at a HIGHER pin would ask for a D over the base + 3
  clamp once the pin is lowered: a capped latch whose `fell` watch re-measures every window until the
  floor decays. Limited, a sticky floor alone never caps a latch (D ≤ base + 3, uncapped); the
  measured p90 keeps its own clamp + report.
- **Unchanged:** the clamp (base + 3), the imag min-latency cap, the rise / fell / unreachable /
  relocks watches. The rise watch still reads the RAW tick floor against D.

Observability: `genlock-shallow-lock … rejects= sticky_floor_frames= wanted_frames= …` — a latch
whose `depth_frames` is above `latch_floor_frames + 1` with `sticky_floor_frames=` at `depth − 1`
is the sticky floor holding the content depth through an idle lock. `wanted_frames=` stays the p90
floor's own ask; `sticky_floor_frames=` is the unlimited floor (0 on the imag marker).

**Bench** (`genlock_shallow_av_bench.rs` `Scenario.songs` + `content_ms`, the scenario in its child
`genlock_shallow_av_bench_sticky.rs`; each song end is a 1.5 s
sender stamp gap = a relock on the idle feed): idle 8–12 ms, three songs at 40–50 ms before the OBS
restart. RED (no sticky): latched `[2, 3, 2, 3, 2, 3, 2, 2, 2]`, 6 audio slews. GREEN: `[2, 3, 3, 3,
3, 2, 2]` (one re-measure at the first song, the three idle re-locks keep D 3), 1 slew, 0 steps.
Every other shallow bench scenario is unchanged with the audio flowing. Parity: the tracker sequence
adds an idle relock over a sticky floor (3), the marker ignoring it (2) and a sticky floor past the
clamp limited to D 4 UNCAPPED (the last latch must not be capped); the sticky sequence
(`tests/genlock_shallow_sticky_parity_1367.rs`) covers the audio / relock / on-grid gates, a spread-2
block whose p90 is UNDER the clamp (review round 1: the earlier transient blocks all sat in the
over-clamp bin, so the spread gate was only caught by `-Werror` on the unused `low`), the base /
over-clamp exclusions, a burst the p90 ignores, the exact decay boundary, a refresh at the level, a
stepped-back wall and both clears. C mutation sweep 19/19 RED, the spread gate now by behaviour
(`<= MAX_SPREAD + 1`, `(void)low`); a dropped `relock`/`on_grid` gate still dies on the harness
`-Werror` unused parameter.

**Live acceptance (supervisor).** Full-bundle deploy on resolume, then the songplayer song-start E2E:
at most one `genlock-shallow-remeasure` per `sp-*` source per OBS session, `audio_slews=` flat on the
second and later song starts, idle re-lock lines with `sticky_floor_frames=` > `latch_floor_frames=`,
and the songplayer A/V gate measurable.

## Router entry (moved from CLAUDE.md, issue 1552)

- N==1 PIN-DERIVED DEPTH (issue 1367: a deep N==1 input like the stream `NDI 2ME PGM` settles on `base + 1` frames after EVERY restart — `base = ceil((pin − 1 µs)/interval)`; shed/hold one frame on the ROUNDED presented age read at the render tick's SCHEDULED instant (`video_time`, never the processing wall — `video_sleep` catches late ticks up), deep sources only, and only while that scheduled tick is within 2 ms of the grid (a wall-clock step slews back 2 ms/tick); `genlock_phase_converge_due` untouched, the SOURCE wrapper routes N==1; `n1_grows=` audit field; the early-phase and queue-length-drain limits; the mutation recipe; a SHALLOW N==1 source (cg feed at 3 ms) latches `max(base, rounded arrival floor) + 1` per LOCK (ACQUIRE / ≥ 1 s GAP RESYNC / pin change) over 90 on-grid present ticks and is held there by the same hold/shed with the #859 drain kept out, the imag min-latency marker `~/.camera-box/genlock-min-latency` caps it at base + 1 and reports it, the `genlock-shallow-lock` line + `shallow_depth=` tokens, the `genlock_shallow_av_bench.rs` two-clock bench, ROZHODNUTÉ 5827497952; design 5830750134: the latch reads the window's p90 not its max, a >1-frame p10–p90 spread re-measures (bounded), D is clamped to base + 3 and reported, an unreachable D / a backlog relock storm re-measures, the shed never chases a D the arrival cannot supply, the audio hold follows the realized delay under the same lock, `genlock-shallow-remeasure` reason lines; design 5833339163: a GAP RESYNC HOLDS a governed shallow source until the post-gap head is D old — a skipped sender stamp (song change) never puts the video under D, unless the head is already duplicated behind it (the late-label residual); ROZHODNUTÉ 5842640404: the latch histogram reads the RECEIVE-time arrival lag + the 15 ms jitter budget (`genlock_rx_arrival_lag_ns`), the rise/fell watch keeps the raw tick floor; ROZHODNUTÉ 5842848307: no budget on the min-latency (imag) box; design 5844353368: a per-source STICKY content floor (the p90 budgeted latch floor of a 90-tick block observed while the audio hold mode is timecode, spread/base/over-clamp-guarded, decays one frame per 30 min, in-process, none on the imag marker) — a lock latches `max(p90, sticky) + 1`, so an idle SongPlayer re-lock keeps the song depth and later song starts never re-measure or slew the audio) → `.claude/rules/genlock-n1-pin-derived-depth.md` (auto-loads on its `paths:`)
