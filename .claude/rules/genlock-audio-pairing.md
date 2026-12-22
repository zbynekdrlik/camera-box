---
paths:
  - "vendor/obs-studio/libobs/obs-audio.c"
  - "vendor/obs-studio/libobs/media-io/audio-io.c"
  - "tests/genlock_audio_pairing_parity.rs"
  - "tests/genlock_audio_timecode_placement_1367.rs"
  - "scripts/lib/genlock-forced-table-audit.sh"
  - "tests/genlock_forced_table_audit_1303.rs"
  - "tests/genlock_audio_step_hold_parity_1381.rs"
  - "tests/genlock_audio_step_hold_wiring_1381.rs"
  - "tests/genlock_audio_pairing_lift/mod.rs"
  - "tests/genlock_audio_relabel_pending_parity_1381.rs"
  - "tests/genlock_audio_stamp_basis_wiring_1425.rs"
  - "tests/genlock_audio_asrc_basis_parity_1425.rs"
  - "tests/asrc_compensator_stamp_parity_1425.rs"
---

# Receiver-side AUDIO genlock parity (#1303)

The owner directive (2026-09-13): genlock must lock BOTH audio and video. The video leg was
already genlocked (the FIFO holds every frame to `present_ts = wall_now − latency_ms`); #1303 makes
the AUDIO leg a first-class genlocked signal with the same evidence bar.

The full text of this rule is in `.claude/rules-reference/genlock-audio-pairing.md`, which is not loaded automatically: before you change this area, grep that file for the topic, or take the line number from the index, and read that section there.

## Index of the full text (line number: section)

- 9: The mechanism (three orthogonal pieces — don't conflate)
  - 11: **The audio HOLD (phase)** — since issue 1367 (Option 3) a `genlock_fifo` source's audio is PLACED at its NDI timecode + the video's…
  - 19: **The ASRC servo (rate)** — `media-io/asrc-compensator.{h,c}` (#803/#912/#1084) disciplines the audio sample-clock RATE (ppm) against…
  - 25: **Observability** — `obs_genlock_stats` (v2) + the `genlock-fifo audit` line carry `audio_enabled` / `audio_delay_ms` (the applied hold…
- 45: The pure decision + parity discipline
- 70: Verification
- 83: Issue 1367 (Option 3) — the audio follows the video's MEASURED delay
  - 85: **The defect.** A genlock FIFO presents the queue HEAD, so a frame reaches the program at `stamp + (tick − head stamp)` — the head's age…
  - 92: The decision (ROZHODNUTÉ on the ticket).
    - 100: Measure on the render thread at the PRESENT TAIL of `genlock_release_tick`
    - 124: Quantize with hysteresis, apply once settled.
    - 129: Place through the LIVE offset.
    - 136: A change SLEWS, never steps (ROZHODNUTÉ 5827497952 — superseded the immediate re-placement, which WAS the songplayer gate's 33 ms dropout).
    - 157: Withhold, then place once.
    - 163: A shallow N==1 source's audio follows its LATCHED per-lock depth
    - 168: **Between placements** packets append back to back, and the genlock ASRC (the rate servo disciplined against the wall clock plus its level…
    - 171: The pairing offset is a PROXY.
    - 183: **Health.** The audit's `audio_health=` uses `decide_audio_health` at half a frame (the program-source / ASRC-saturation inputs pass 0 at…
    - 192: Deep sources are unaffected in effect.
  - 197: A timeline reset must PLACE, and the pairing offset reads the SAMPLES (live 25.9.2026 12:31).
    - 207: `audio_push_back_allowed(push_back, timeline_reset, mode)`: an ACTIVE hold never appends right after the ingest reset its timeline in this…
    - 210: The ingest MEASURES every packet under `audio_buf_mutex`: `audio_actual_place_ns` (appended → the buffer end `audio_ts + buffered`; placed…
    - 223: The benches model OBS's append-after-reset (the `AudioLeg` used to re-place on every resync, which hid the defect); every bench with a…
    - 231: Known limit: rejects at the FIRST lock can outlast the withhold.
  - 237: Audio-thread stall probe (the FOH-click report, 25.9.2026).
  - 253: Issue 1381 -- the same line names WHAT took the time
    - 260: the maxima are independent (each may come from a different tick); `late_*` ties ONE event together: the tick with the worst…
    - 266: `sleep_over_max_ms` large = the OS woke the thread late from its sleep to the tick (it counts only ticks where the thread really slept);
    - 268: `lock_wait_max_ms` = a wait for audio-io's `input_mutex` (another thread connecting or disconnecting an audio output / encoder holds it);
    - 270: `tail_max_ms` = from the end of the output pass to the next sleep (libobs's profiler bookkeeping, the stop check);
    - 272: `out_cb_*` = the slowest single output callback: `output` (a raw-audio output, e.g. the NDI main output or the av-sync dock; `out_cb_param`…
  - 291: Lock-step anchors of THIS change
  - 301: **The two-clock bench** (`vstack:cambox/src/genlock_audio_pairing_bench.rs`, a test-only child): wall and QPC clocks with 300 ms of drift…
  - 312: The shallow two-clock bench
  - 338: Live acceptance (supervisor).
  - 348: The ASRC servo's own stretch drifts the TS-smoothing timeline (issue 1367 known limit, resolved for arrival sources by issue 1425 S4…
  - 356: The global audio buffering has no floor since issue 1425 slice 3.
- 363: Issue 1381 — the timecode audio across a WALL STEP: a per-source skew hold (design 5882391108)
  - 376: **The hold** (`audio_step_hold` in `vstack:rig/core/src/genlock_audio_step_hold.rs`, a path child re-exported by `genlock_audio_pairing`; C…
  - 383: The reference is the NOMINAL stamp age
  - 401: A sender that stepped FIRST is never held
  - 410: **Release.** The hold ends as `followed` when the held offset (moved by every stamp jump over 2 ms) is back within one packet of the live…
  - 415: A release whose residual exceeds one packet PLACES that packet
  - 422: **Frozen while holding.** The ASRC is not fed (`asrc_tc_have_prev = false`, so the first packet after the hold starts a fresh stamp pair).
  - 431: **The log:** one `genlock-audio-step-hold '<src>': step_ms= held_ms= released=followed|timeout|reset|relabel-pending residual_ms= holds=…
  - 439: **Known limit, not fixed.** The age test reads ONE packet's age against the smoothed nominal, so arrival jitter can release a small step…
  - 445: **Proof:** `tests/genlock_audio_step_hold_parity_1381.rs` drives the verbatim C and the Rust authority through one packet script.
  - 458: Deploy + live acceptance (supervisor).
  - 467: The compensator half (piece 1 re-seed, piece 3 backstop):
  - 470: Issue 1381 — a sender that RELABELS at the step is APPENDED (design 5900385541)
    - 476: a stamp jump of 70 ms or more failed `TS_SMOOTHING_THRESHOLD` in both domains, so the packet was PLACED r early, and r ms of queued audio…
    - 478: a jump over 2 s ran `handle_ts_jump`, which dropped the whole queued buffer, and the second `MAX_TS_VAR` branch ran `reset_audio_timing`.
    - 481: The skew hold cannot help: it moves the genlock term, not OBS's place-vs-append decision.
    - 483: **The decision.** `audio_relabel(stamp_jump, off_jump, packet, step_min)` in `vstack:rig/core/src/genlock_audio_step_hold.rs`, beside…
    - 488: **The two jumps.** `audio_step_relabel_jumps` reads them from the skew-hold state BEFORE the hold takes the packet: the stamp against the…
    - 495: **The ingest.** The hold mode, the hold and the live offset are now decided at the TOP of `source_output_audio_data`: the same values, and…
    - 505: **The log.** `relabels=` is appended to the `genlock-audio-step-hold` line (after `holds=`).
    - 510: Ordering limit (review round 1), resolved by slice 2 below.
    - 517: Finding (ticket comment 5900705310), resolved by slice 2 below.
    - 522: **Tests.** - The pure unit tests in `vstack:rig/core/src/genlock_audio_pairing_step_tests.rs`. - The relabel lines of…
    - 537: Deploy + live acceptance (supervisor).
  - 548: Issue 1381 slice 2 — every remainder on the slew, and a sender that stepped FIRST is a PENDING relabel (design 5901213031)
    - 550: (a) The remainder is booked on the placement slew.
    - 563: (b) The pending relabel is a hold of its own kind.
    - 615: Why the thresholds are stricter than "|J| ≥ 2 ms + continuous arrival"
    - 634: **Tests.** - The unit tests are in `vstack:rig/core/src/genlock_audio_pairing_pending_tests.rs`. - The parity test is…
    - 651: The log (review round 1).
    - 659: Deploy + live acceptance (supervisor).
  - 670: Issue 1381 slice 3 — a sender-first step of ONE slot (N = +1) is a pending relabel (design 5902870861, ROZHODNUTÉ 5902983227 + 5903945145)
    - 672: The stamp domain is 100 ns, not ns.
    - 680: Slice 2 missed the − 66 ns position.
    - 685: **The decision** (Rust `vstack:rig/core/src/genlock_audio_step_hold.rs` ↔ C `obs-source.c`, parity-gated): - `audio_relabel_pending` /…
    - 765: What keeps its slice-2 path, byte for byte.
    - 775: A one-slot pending this box never follows
    - 785: **Tests.** - Unit (`vstack:rig/core/src/genlock_audio_pairing_pending_slice3_tests.rs`, a `#[path]` child of the pending tests): the bound…
    - 827: Live acceptance (supervisor).
- 833: Issue 1425 (E2 slice 1, design 6205974120) — a directly stamped mixed source is judged by its OWN stamp
  - 835: **Why.** The arrival servo held a non-genlock mixed source (`mbc`, a PulseAudio input, a media clip) at the issue-1355 absolute depth (100…
    - 842: **The decision** (`vstack:rig/core/src/genlock_audio_pairing.rs` ↔ the lifted C block, parity-gated): `audio_asrc_placement(mode…
    - 849: **The wiring** (`source_output_audio_data`): the basis reads the local `genlock_direct_ts` (round 2, below); the compensator is handed the…
    - 857: Reading the `asrc:` line.
    - 862: **Not in this slice:** a sticky basis (the consult's "leave Stamp only after 8 non-direct packets").
    - 865: **Tests:** the unit table (`a_directly_stamped_mixed_source_is_judged_by_its_stamp_1425`); the parity gate…
    - 881: Round 2 (design 6206822792): a delivery STALL on an arrival-stamped source.
    - 902: A stall of 70 ms or more is not a transient.
    - 909: Live acceptance (supervisor).
- 921: Issue 1425 (E3 slice S4, design 6225701358) — a LOCKED arrival source is never re-placed by its stamps
  - 923: **Why.** Stream's `NL playlist` (stock `vlc-video`, an ARRIVAL-basis source: its stamps are `libvlc_clock()` relative to plugin load, not…
    - 932: **The decision** (`vstack:rig/core/src/genlock_audio_pairing.rs` ↔ the lifted C block, parity-gated): `audio_arrival_rebase(basis…
    - 939: **The wiring** (`source_output_audio_data`, through two helpers so the function does not grow)…
    - 953: **Conservative on purpose:** a direct-stamped source in the decoupled unbuffered branch (OBS re-latches its `timing_adjust` every packet)…
    - 956: **Unchanged:** an unlocked source (the launch alignment), a stopped one (`audio_ts` 0: OBS still places it, nothing counted), listen-only…
    - 958: A pause on an arrival source.
    - 962: Known limit (review round 1, raised to the main as a design question): a rebase continues the timelines but keeps `timing_adjust`.
    - 974: **Tests:** unit `vstack:rig/core/src/genlock_audio_pairing_arrival_tests.rs`; parity `tests/genlock_audio_asrc_basis_parity_1425.rs`…
    - 986: Live acceptance (supervisor), with S4v below:
- 991: LOCK-indicator audio DEGRADE term — audible-but-expected-silent (#1303 part 3b/c — DONE)
- 1006: LOCK-indicator audio DEGRADE term (#1303 part 3b — DONE)
- 1022: Per-box certified AUDIO table (#1303 part 4 — DONE)
  - 1024: The audit is NOT a name heuristic — it is a per-box CERTIFIED table.
  - 1048: Why a static table, not a live WS read or a data file:
  - 1055: Gotcha — narrowing the audit's classification can silently disable an advisory gated on it
- 1068: Deferred followups (NOT in the #1303 code lane)
- 1082: Router entry (moved from CLAUDE.md, issue 1552)
  - 1084: Receiver-side AUDIO genlock parity (#1303 — the audio leg made a first-class genlocked signal: the audio placed at…

<!-- rules-split 5a1e32fb 36ba5e12 4048a310 a6a9d623 07141aaf 23a2bbd2 73f2a9d9 4c501d14 3cf2a75d 27f58055 baa83423 7cb301e3 680e6c2c ff9b7026 41e823d1 -->

## Newest sections, in full

## Per-box certified AUDIO table (#1303 part 4 — DONE)

**The audit is NOT a name heuristic — it is a per-box CERTIFIED table.** Owner ruling 2026-09-15
15:10, verbatim: „žiadny — zvuk na strih/stream ide cez Dante, NDI audio ostáva vypnuté (odporúčam,
inak hrozí dvojitý zvuk)". Program audio over NDI exists on the cg OBS (RESOLUME-SNV) ONLY; on
strih/stream/imag the mastered mix arrives over Dante/ASIO (VB-Matrix, `mbc`), so NDI audio on ANY
input there would be DOUBLE audio in the mix.

| box | expected `ndi_audio` |
|---|---|
| **resolume** (cg OBS) | camera inputs → silent; `sp-*`/SongPlayer/`cg`/music program inputs (the 8 keys) → **audio**; any other input → audio (the cg-box default). The ONLY program-audio box. |
| **strih** / **stream** / **imag** | **EVERY** NDI input silent — cameras AND `cg` AND `2ME PGM` alike (the stream music input and its `hudba` key were removed 27.9.2026, issue 1380). Program audio comes from Dante/ASIO, never NDI. |

The classifier `vstack:cambox/src/genlock_forced_table_audit.rs` (canonical) + the byte-for-byte bash replica
`scripts/lib/genlock-forced-table-audit.sh` encode exactly this; `tests/genlock_forced_table_audit_1303.rs`
pins the two together over a fixed vector set (bash verdict == Rust `audio_verdict` for every
box×name×`ndi_audio`). That verdict parity is BLIND to the program key set (no verdict depends on
it), so `bash_program_key_set_matches_rust_1380` also pins the two program predicates
(`is_program_audio_input` / `is_program_video_input`) over names that each match ONE key only (one per key), so a key on
one side only goes RED there (issue 1380; mutation-proven for `hudba` and `vban`). Verdicts: `OK`, `MISMATCH-PROGRAM-SILENT` (a cg program source with audio off
— the #1295 event-morning defect), `MISMATCH-CAMERA-AUDIBLE` (a camera audible), and
`MISMATCH-AUDIBLE` (a NON-camera input audible on a Dante-fed silent box — the double-audio hazard;
added per the owner's own term). `deploy-genlock-fleet.sh` emits the report-only preflight
(`PREFLIGHT (report-only, #1303 part 4)`) that pipes the box's live `GetInputList`/`GetInputSettings`
TSV into the classifier BEFORE the swap; it NEVER writes and NEVER gates.

**Why a static table, not a live WS read or a data file:** the audit is emitted by the plan builder
as deterministic pre-swap guidance, so it must be pure (no live-box coupling) and self-contained (no
runtime file lookup); the owner handed down a FIXED per-box table, so a static two-replica table
pinned by the parity gate is exactly the right shape. The old heuristic assumed "a program input
carries audio on every box" and produced five false `MISMATCH-PROGRAM-SILENT` rows on strih/stream
— that assumption is now dead.

### Gotcha — narrowing the audit's classification can silently disable an advisory gated on it

`classify` derives TWO things: the audio verdict AND the report-only `yuv_range=partial` advisory.
The advisory was originally gated on `expected == ExpectedAudio`. When the certified-table change
flipped every strih/stream/imag input to `ExpectedSilent`, that advisory silently STOPPED firing
for those boxes' program VIDEO inputs (`cg`, `NDI 2ME PGM`) — a coverage loss a self-review missed
and a fresh-context review caught. The advisory is a VIDEO concern; keying it on the AUDIO
expectation coupled it to a table that legitimately changed. It is now decoupled via
`is_program_video_input(box, name)` (`!camera && (program_keyed || box==resolume)`), computed
independently of `expected_audio`. **General rule: when you NARROW a classification (more inputs
land in a "silent"/"off"/"excluded" bucket), audit every report-only NOTE/advisory/secondary
signal gated on the OLD classification — a `matches!(expected, …)`-style gate can silently go dark.**

## Deferred followups (NOT in the #1303 code lane)

- **Box-class-aware LIVE audio-mismatch** — surface the box-class-DEPENDENT cert-table cases in
  the LOCK indicator LIVE: a NON-camera input audible on a Dante-fed box (strih/stream/imag) and a
  program source SILENT on the cg box (resolume). Part 3c wired only the box-class-AGNOSTIC
  audible-camera subset (the widget has no box identity); a robust version needs a deploy-written
  box-role marker (read like `GENLOCK_BUILD_SHA.txt`). Already covered at DEPLOY time by the part-4
  preflight, so the live version is defense-in-depth.
- **Audio DEGRADE full taxonomy** — surface `decide_audio_health`'s AudioDisabledOnProgram +
  AsrcSaturated branches in the LOCK indicator; needs the widget to know is-program-source +
  per-source asrc-saturation, neither in `obs_genlock_stats` v2.
- Live A/V soak acceptance (±20 ms over 1 h, cg OBS `locked=1` + audio facet green) is a
  post-merge SUPERVISOR rig step — never rig-verified from the code lane.

## Router entry (moved from CLAUDE.md, issue 1552)

- Receiver-side AUDIO genlock parity (#1303 — the audio leg made a first-class genlocked signal: the audio placed at `source_output_audio_data` at its NDI timecode + the video's MEASURED stamp→present delay (the presented frame's age at the scheduled tick, EMA + half-frame hysteresis + settle-then-apply) through the LIVE wall→mono offset — a shallow source's audio follows its LATCHED per-lock depth, is WITHHELD until a delay is known (≤ 10 s, then the #1303 latency hold), and every hold change while playing is SLEWED through the ASRC resampler at 1000 ppm (steps booked out of the TS-smoothing timeline + into the level setpoint), never a step re-placement (issue 1367, ROZHODNUTÉ 5827497952); a >2 s timestamp jump's `handle_ts_jump` reset must PLACE an active hold, never append at the arrival instant (live 25.9.2026 12:31), and `audio_pairing_offset_ms` reads the MEASURED placement of the samples (`audio_place_err_ms=`); issue 1381: a wall step holds the pre-step offset (the skew hold) and a sender that RELABELS its stamps with the step is APPENDED (`genlock_audio_relabel`, the two jumps read against the offset the previous packet was mapped through: no 70 ms splice, no > 2 s buffer reset, every remainder repaid on the placement slew at 1000 ppm; a sender whose box stepped FIRST -- a stamp jump of a whole slot (forward from one packet - 100 ns, one NDI unit, so a one-slot N = +1 step on the sender's 100 ns grid counts; backward over one packet, so a duplicated slot and N = -1 never do), continuous arrival, the stamps' age moving AWAY over half a packet off (a late follow back toward the nominal does not count, and a stamp jump that follows a step this box released unmatched -- opposite sign, within one packet + 15 ms, 600 s -- is never a pending, ROZHODNUTÉ 5903945145), no offset jump -- is a PENDING relabel the skew hold keeps continuous until this box's own step follows within one packet, else J applied once at 10 s), plus the `audio-stall #1367:` mixer-tick probe in obs-audio.c, orthogonal to the ASRC rate servo; the pure `vstack:rig/core/src/genlock_audio_pairing.rs` decision + its contiguous static-inline C mirror block + parity gate + the two-clock bench; the audio facet in `obs_genlock_stats` v2 + the `genlock-fifo audit` line + jitter_audit; the cg-chain audio column; the 3-copy lock-step; deferred followups = the LOCK-indicator audio term + the per-box certified-table audit) → `.claude/rules/genlock-audio-pairing.md` (auto-loads on its `paths:`)
