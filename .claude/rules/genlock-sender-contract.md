---
paths:
  - "vendor/distroav/src/ndi-output.cpp"
  - "vendor/distroav/src/ndi-source.cpp"
---

# Genlocked NDI sender contract (`docs/genlock-sender-contract.md`)

The normative, external-facing spec for what ANY NDI sender (SongPlayer, the `cg` OBS, a future
sender) MUST do to lock to the fleet clock lives in **`docs/genlock-sender-contract.md`** (issue
1294). The files this rule scopes are the camera-box **reference implementation** that contract
points at — if you change the stamp, pacing, or sender behaviour here, the contract's cited
facts must stay true, so re-read the contract before editing.

The load-bearing invariants the contract pins to this code (keep them honest):

- **Timecode = FLOOR boundary, 100 ns since the Unix epoch — never ceil, never
  `NDIlib_send_timecode_synthesize`, never 0, never a monotonic counter.** `floor_boundary_100ns`
  (`vstack:rig/core/src/genlock_stamp.rs` since issue 1487) and its #1009 doctrine comment; `genlock_emit_timecode_100ns`
  (`vstack:rig/core/src/genlock_stamp.rs`); the OBS-as-sender twin `genlock_emit_timecode_100ns` /
  `genlock_floor_boundary_100ns` (`vendor/distroav/src/ndi-output.cpp`). A ceil/future stamp
  trips the receiver's issue-147 backward-step guard (the 2026-08-07 −900 ms collapse, #1009).
- **The grid is the PER-SECOND grid** — slot `k` of whole second `S` is `S + floor(k·1 s/fps)`
  (contract §3/§4, corrected in #1355 from a `k · interval`-from-1970 wording that contradicted
  this very reference code). The receiver deadline + render tick use the same grid since #1355
  (`vstack:rig/core/src/genlock_grid.rs` ↔ `obs-genlock-grid.h`); rig-core's tests (`vstack:rig/core/src/genlock_stamp.rs`) pin `floor_boundary_100ns`
  == `genlock_grid::per_second_floor` over a day. A sender stamping `k · interval_100ns` from 1970 walks 1 µs/s at 30 fps (4 µs/s at 60 — a
  whole frame in ~0.4 days); check SongPlayer + the cg OBS against contract §4.
- **A locked 1:1 camera stamps + paces its TRACKED slot** (issue 1367 slice D2,
  `vstack:av/capture/src/capture_phase.rs`, `.claude/rules/capture-phase-tracker.md`): the floor of the slot middle
  from the smoothed capture phase, up to 500 us after the smoothed capture instant and still before
  the emit instant, and the gate decides on that same slot (contract §4 + §5 say so). Seeding and
  over-rate cameras keep the raw capture stamp + poll-time gate.
- **A wall-clock STEP reaches a camera's stamps within one frame** (issue 1372, ROZHODNUTÉ
  6033853074): the capture loop maps every capture through `genlock_stamp::StampOffset`, fed one
  bracketed mono/wall/mono read per captured frame; a move of 2 ms or more is adopted in that frame,
  so camera-box stamps the stepped wall like an OBS sender that floors the wall at emit (contract
  §1). The old 100-frame-only re-sample left the stamps up to 1.67 s in the old epoch.
- **Sender create `clock_video=false, clock_audio=false`** (`vstack:av/ndi/src/ndi.rs`) — the app owns cadence,
  never the NDI SDK's free-running clock.
- **Pacing on the SAME per-second grid as the stamps** (#1355 step 3 — before it the emit gate
  paced on `now % interval` from 1970, 40 ns/s off the stamps at 60 fps) — one frame per boundary,
  catch-up `GENLOCK_MAX_CATCHUP_INTERVALS` ≤ 8 grid slots, grid-resync beyond, backward-step
  re-latch, starvation repeat with the NEW boundary timecode (`vstack:cambox/src/genlock_pacing.rs`:
  `genlock_emit_gate` / `genlock_latched_boundary` / `genlock_advance_boundary` /
  `starvation_repeat_timecode_100ns`, all over `vstack:rig/core/src/genlock_grid.rs`).
- **Audio timecode = raw wall clock, no snap** (`vendor/distroav/src/ndi-output.cpp`), delivered
  at real-time rate; the receiver ASRC paces by arrival rate, not sender audio timecodes.
- **Receiver side** (why all of the above matters): DistroAV maps the forced
  `PROP_SYNC_NDI_SOURCE_TIMECODE` ×100 → `obs_source_frame.timestamp`
  (`vendor/distroav/src/ndi-source.cpp`); ts-aligned release engages only for an epoch-ns
  wall-clock timestamp (`genlock_is_wallclock_ts`), releasing at
  `present_ts = wall_now − latency_ms` (`vendor/obs-studio/libobs/obs-source.c`). A non-wall-clock
  stamp falls back to the weak fixed-depth count gate (`genlock_decide`, ~300 ms / 9-frame
  cross-source spread).

Acceptance is ground truth on the RECEIVER's `genlock-fifo audit` counters, not the sender's own
— the verdict is `vstack:cambox/src/resolume_playback.rs` `evaluate()` over the `vstack:cambox/src/jitter_audit.rs`-parsed
counters (±20 ms `ts_head_skew_ms`, zero `underruns`/`dropped_due`/`relocks`/`late_holds`/
`backward_steps`). See `.claude/rules/jitter-audit-parser.md` for the parser itself.

## Router entry (moved from CLAUDE.md, issue 1552)

- Genlocked NDI SENDER contract — the normative RFC-2119 spec ANY external sender (SongPlayer, the `cg` OBS, future senders) must meet to lock to the fleet clock: FLOOR-boundary 100ns-epoch `timecode` (never ceil/synthesize/0/monotonic), `clock_video=clock_audio=false`, epoch-grid pacing (catch-up ≤8 / resync / re-latch / starvation-repeat), audio raw-wall-clock timecode at real-time rate, 1Hz lock-state observability, acceptance = receiver `genlock-fifo audit` ground truth (±20ms skew, zero pathology deltas ≥1h). The camera-box `src/` + vendored OBS/DistroAV are the cited reference implementation (issue 1294) → `docs/genlock-sender-contract.md`; its keep-in-sync pointer → `.claude/rules/genlock-sender-contract.md` (auto-loads on its `paths:`)
