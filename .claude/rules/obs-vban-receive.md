---
paths:
  - "scripts/lib/strih-dante-leg.sh"
  - "scripts/lib/strih-dante-leg-filter.sh"
  - "scripts/dstack-leg-filter.pin"
  - "tests/python/test_dante_leg_generic_filter_1519.py"
  - "tests/python/test_vban_leg_nic_to_vlan_1495.py"
  - "tests/python/test_vban_leg_move_1495.py"
  - "scripts/lib/strih-vban-leg-move.sh"
  - "vendor/obs-vban/src/vban-source.c"
  - "vendor/obs-vban/src/vban-receive-timeline.h"
  - "vendor/obs-vban/src/vban-conceal.h"
  - "vendor/obs-vban/src/vban-sample-io.h"
  - "scripts/program_audio_vban.py"
  - "scripts/lib/strih-program-vban.sh"
  - "tests/python/test_stream_role_vban_1439.py"
  - "scripts/program_audio_continuity.py"
  - "scripts/lib/program-audio-continuity.sh"
  - "scripts/e2e_report_program_audio.py"
  - "tests/python/test_program_audio_continuity*.py"
  - "tests/python/test_e2e_discord_report_program_audio_1439.py"
  - "scripts/lib/strih-vban-leg.sh"
  - "tests/python/test_vban_leg_1439.py"
  - "tests/python/vban_leg_fakes_1439.py"
  - "scripts/strih-boxes/*.env"
---

# obs-vban receive side: the VBAN program straight into OBS (issue 1439)

Owner 22.10.2026, on the stream-pp pops: "Nesuhlasim s tym interkom hubom na stream nb - naco tam je
dalsia vrstva?". Design revision 6338127636: on the STREAM role the console's VBAN program (lv1's
`stream` to stream-pp UDP 6980) goes straight into the vendored obs-vban SOURCE. No intercom hub, no
PipeWire. Phase 2 (addendum 6338457001) does the same on the STRIH role by the same facts: strih-snv's
`ASIO zvuk` takes the console's `strih-obs` on UDP 6981 and the hub's `program_out` is gone (section
"The strih role (phase 2)" below).

## The receive timeline (`vban-receive-timeline.h` <-> `obs:tests/vendored/tests/support/vban_receive_timeline.rs`)

Stock 0.3.1 stamped every packet `arrival - length`, so the sender's network jitter reached an OBS
that mixes at 0 ms audio buffering: a late packet was re-anchored by OBS, and that was a click. A
`nuFrame` gap was padded with COPIES of the next packet, back-dated by the whole gap per copy (2+
lost packets landed on audio already delivered).

- **Anchor:** the first packet's stamp = arrival - length + R. R = the fixed "Receive Buffer (ms)"
  setting (`receive_buffer_ms`, default 40, clamped 10..500), read at create/update only, NEVER adapted
  at runtime (the owner's rule). A different R re-anchors once (counted, `reason=config`).
- **The latency is set ONCE per anchor, then held (ROZHODNUTÉ 6343922049 + 6345255813; the owner:
  OBS never changes its latency after sync, no exceptions):**
  - the anchor is the EARLIEST arrival of the first second: a packet whose END position is within one
    second of the anchor packet's start and that arrived earlier against the line moves the line to
    the anchor it would give (carried back by the line's own arithmetic, so a packet ON the line never
    moves it by a rounding ns). After that second the phase is fixed;
  - **the hold (round 4, option B):** that first second is never EMITTED. The anchor, every full
    re-anchor and every packet ending within the window are `HOLD` events (they refine and fold, no
    slot is filled); the first in-time packet past it starts the stretch's output, already on the final
    line, so libobs never sees a stamp step (it appends a step under 70 ms, `TS_SMOOTHING_THRESHOLD`,
    and its stamp-basis ASRC would walk the error out at <= 300 ppm, `ASRC_MAX_PPM`). Slots lost
    before it are not sent (libobs has nothing from the source yet). Cost: ~1 s of silence at OBS start
    and after each full re-anchor;
  - **the lead-in (review round 5):** a stretch's output always starts with an in-time packet (review
    round 6: a late packet before it is dropped and counted with nothing sent -- a fill there was a
    first output whose stamp had passed, and a hiccup ending a re-anchor's hold started the stretch
    6-36 ms late). Before its slot the worker sends `Due::LeadIn`: silence from the worker's own now
    + the 2 ms margin (review round 5: a mix tick between the worker's clock read and the handover
    must never find the lead-in behind its window -- with no encoder running that grows the whole
    mix's buffering) up to that slot's stamp, stamped to end exactly there (none when less than one
    frame is left). Why: a stretch's first chunk lands far from where the source's previous audio
    ended. Past 2 s (`MAX_TS_VAR`) libobs RESETS the source's timing (`reset_audio_timing`,
    `source_output_audio_data`) and puts that chunk at the instant it ARRIVED, whatever its stamp;
    under 2 s (a starve after a ~1 s outage or delay step: the gap is about the outage, the worker's
    second of silence covered the rest) the source was cleared and the chunk is placed at its stamp.
    Without a lead-in the new stretch once started one R early (bench: 10.0 ms realized against a
    40.4 ms stamp latency after a 1.5 s outage, then a 30.5 ms walk). With it the output lands on its
    stamp either way;
  - only the RATE is followed: the phase term joins the step only while `|stamp - (fit + R)|` is over
    R/4 (the dead band), then at the old 5 ppm per bucket until back inside;
  - before the fit the outlier reference is the anchored line - R (no longer the first packet's
    arrival, which may itself have come at the end of a gap);
  - effective R = max(R, one packet + 10 ms), fixed at the anchor; the source logs ONE `obs-vban
    receive buffer:` warning per (R, effective R) pair.
- **The playout deadline (round 5, ROZHODNUTÉ 6347872706, Option B):** the source emits on its OWN
  clock, by every slot's deadline, never on a packet's arrival.
  - The receive callback only decides (`vban_recv_packet`: HOLD / PACKET / LATE / STALE / a new anchor)
    and stores an in-time PACKET for its slot (`d.pos`). It never outputs; it only wakes an IDLE worker.
  - A playout WORKER thread per source (`vban-src-out`) calls `vban_recv_due(now, store head)` until it
    says NONE. Every slot is one packet's length; its deadline is `stamp - VBAN_RECV_DEADLINE_MARGIN_MS`
    (2 ms).
  - **The deadline is the DECISION point, never the handover time (fresh-context review of round 5,
    finding 1).** Handing every slot over exactly at its deadline made the 2 ms margin the worker's
    whole wake-jitter budget: a SCHED_OTHER thread (rtprio stays off on the OBS boxes) waking later
    handed the slot after its window was mixed, libobs marked the source pending and played everything
    after it one window (21.3 ms) later, uncounted. Now a slot whose packet is the store's head goes out
    at the worker's look, however early (`late_ns` negative); while the slot's packet is missing the
    worker looks again after at most `VBAN_RECV_POLL_MS` (5 ms), its deadline being the last look,
    where the slot goes out as silence of exactly one slot (counted `lost`). An in-time packet reaches
    libobs at most 5 ms after it arrived, about R before its stamp; only a lost slot's silence, and a
    packet arriving within one look of its deadline, depend on the worker waking within the margin.
  - The deadlines run on the stamp line, i.e. the fitted SENDER rate, so libobs gets one continuous
    stamp sequence: while the worker wakes within the margin it never underruns, never clears the
    source and never grows the mix's buffering (the window holding a stamp is mixed at its end).
  - `missed` (the status line's `emit_missed`) counts the slots handed to libobs after their own stamp:
    the worker woke later than the margin. Conservative: a slot 1 ms after its stamp usually still makes
    its window (libobs mixes it at its end). Verify item 9 FAILs on it. The known limit is pinned in
    the bench: a worker 25 ms late moves the realized latency 32 ms, every such slot counted.
  - The margin comes out of R's budget: a packet is in time with up to R - one packet - 2 ms of delay
    over the earliest arrival. It stays 2 ms: stream-pp's budget is R 40 - 5.3 - lv1's worst 29 ms gap
    = 5.7 ms, no room for more without raising its R. Size it from `emit_late_ms` / `emit_missed` read
    on the box under load (the OBS log's status lines). `emit_late_ms` is the window's latest slot
    against its deadline: negative while stored packets go out ahead (about -28 ms on a clean stream
    at R 40), a positive value is a lost slot's silence late by the worker's wake jitter.
  - A stretch STARVES once a slot's deadline is more than `PERSIST_S` (1 s) after the last in-time
    arrival: the worker emits nothing more, and the next packet re-anchors.
  - Another packet size re-anchors as `format` (a slot is one packet, and a lost slot's length and
    the slot positions come from that one size): a sender whose packet size VARIES is not supported.
    Its re-anchor line names the change (`frames 256 -> 128, rate .., ch ..`) and is written at most
    once per status period with the count it did not write (review round 5, finding 3).
  - A slot still to go out when the fit rebases the line at the next packet's start is read back along
    the line (`stamp_at` before `base_pos`: within ~0.2 us of the old line, far under a sample).
- **The worker in the source (`vban-source.c`):**
  - One `pthread_mutex` guards the timeline, the store (a `util/deque.h` of `struct vban_src_slot`
    headers + planes, at most 4096 packets: a packet that does not fit is dropped and logged once,
    `obs-vban receive store:`), the stream's sample format (the silence's) and the idle flag.
  - The store is in SLOT order (ROZHODNUTÉ 6352253147 (a)): an in-order packet is appended; a
    reordered one goes in by turning every stored packet once through the deque (`s->rot`, rare, at
    most ~R / one packet entries, no allocation once grown), so the worker's head is always the next
    stored slot and `vban_recv_due` keeps its `(has_head, head_pos)` API.
  - The lock is held only for a decision and a copy: the worker calls `obs_source_output_audio` after
    it, and the receive side logs from a snapshot after it.
  - The worker sleeps to its next look with `os_sleepto_ns` (absolute on the OBS clock: the earlier of
    the slot's deadline and 5 ms on, never more than 20 ms at a time so a stop is prompt). While idle
    (no stretch emitting) it waits on `worker_wake` (100 ms), which a stored packet signals. On Linux it
    sets its timer slack to 1 ns (`prctl(PR_SET_TIMERSLACK)`), so the kernel does not batch its looks by
    the default 50 us. Windows `os_sleepto_ns` spins the last 1-2 ms of every sleep: no Windows box runs
    the receive source; if one ever does, give the worker the sender's high-resolution waitable timer
    (the obs-vban pacing rule).
  - It is spawned at the END of `update()`, and stopped and JOINED at its start and in `destroy()`:
    after the UDP callback is removed, before the summary reads the timeline and before anything is
    freed. Each stop logs `obs-vban receive worker: source '<input>' stopped (update|destroy)`.
    `update()` runs whole under its own `update_mutex` (review round 5, finding 5): the UI thread and
    the obs-websocket thread can both call it, and two calls must never join one worker twice.
  - `VBAN_SRC_SPAWN_WORKER` / `VBAN_SRC_JOIN_WORKER` are the test seam: the lift-and-run driver runs
    `vban_src_worker_step` on simulated time, or the real thread with `thread`.
  - The real-thread driver run is clean under ThreadSanitizer (`cc -fsanitize=thread -pthread`, run
    under `setarch -R`).
- **Fit:** least squares of arrival over the packet's END sample position, in one-second buckets,
  64 s window, used from 10 buckets. A packet more than 10 ms late against the reference line is not
  folded (a gap's delayed packets never pull the line late).
- **Stamps:** `stamp(pos) = base + T(pos - base_pos)`, T scaled by `1 + step_ppb/1e9`. Per fitted
  bucket the step moves toward `fit_ppb` (+ `clamp(phase / 20 s, +-100 ppm)` only outside the dead band)
  by at most 5 ppm, clamped +-500 ppm, rebased on every change: emitted stamps never jump. The genlock
  ASRC (`basis=stamp`) resamples the sender's rate to the mix (pinned: the lifted
  `genlock_audio_asrc_placement` returns STAMP for the source's direct stamps; nothing in obs-vban
  touches asrc / genlock_fifo / monitoring).
- **Loss:** a slot whose packet is not stored at its deadline = one slot at that deadline, stamped on
  the same line (once the stretch emits), counted `lost`: CONCEALED or silence (below).
- **Reorder (ROZHODNUTÉ 6352253147 item (a), 23.10.2026).** Live on stream-snv (R 80) `lost=107
  stale=40` in 55 min: a router reorder delivered packet n right behind n + 1, the timeline dropped
  n as stale while its slot was ~80 ms ahead, and the slot went out as silence.
  - The timeline keeps `recv_mask`: bit j = the packet j indexes behind `last_nu` came (the
    anchor sets bit 0, every in-order packet shifts it by its index step and sets bit 0).
  - A packet 1..63 behind `last_nu` whose bit is clear, whose slot `next_pos - (back + 1) x frames`
    is still `>= emit_pos` (the worker has not handed it out), in an emitting stretch that has not
    starved (no packet in time for `PERSIST_S`), is `VBAN_RECV_REORDER` / `Event::Reorder`: stored
    for that slot and played in it, counted `reordered`.
  - A reorder never moves the line, the fit, `last_nu`, `next_pos` or `last_intime_ns`: it is never
    folded (its arrival is out of order; a fold before a bucket's first packet would also wrap the
    bucket's unsigned offsets). Pinned: a stream with reorders leaves the timeline bit-identical to
    the same stream without them.
  - STALE stays for a duplicate (its bit is set), a packet whose slot already went out, one exactly
    `STALE_PACKETS` (64) behind (beyond the mask), one in the hold (nothing emitted yet) and one in a
    starved stretch; never a re-anchor. Before round 1 one swapped pair restarted the timeline.
  - The bench (`..._bench_reorder.rs`): adjacent packets swapped every 97 on the jittered sender at
    -6.5 ppm. R 80: every overtaken packet played, 0 lost, 0 stale, the latency held. R 40: 2 of 575
    reorders stale -- the overtaken packet of the one that ENDS a 30 ms gap is past its own deadline
    when that one arrives (R 40 leaves ~2.7 ms there) -- each one lost slot, never a re-anchor.
- **Concealment (ROZHODNUTÉ 6352253147 item (b); the run limit raised from 2 to 3 on 23.10.2026 from a
  5-min wire capture on stream-snv: the network loses packets in bursts of 1-3).**
  - The decision (`vban_recv_due` / `Timeline::due`): a slot missing at its deadline is `CONCEAL`
    when the slot before it went out with audio (`prev_audio`: its packet, or a concealment of this
    same run) and the store's head -- the next stored packet; the store is in slot order and holds
    only slots at or after `emit_pos` -- is `next` slots on with `conceal_run + next <=
    VBAN_RECV_CONCEAL_MAX_SLOTS` (3); `toward_next` when it is the very next slot. Else `SILENCE`.
  - Decided from what is stored AT the deadline, never waiting for a later packet. With R 80 the next
    packet is normally stored ~75 ms ahead, so both fades are known. A run that starts as silence stays
    silence (`prev_audio` false), and the limit holds whatever head the caller hands in (the run so far
    is counted, not only the distance).
  - The math (`vban-conceal.h` <-> `obs:tests/vendored/tests/support/vban_conceal.rs`, C-vs-Rust bit for bit in
    `obs:tests/vendored/tests/vban_conceal_parity_1439.rs`): the previous packet's samples, faded IN over 1 ms (at most a
    quarter slot, at least one frame) from the last sample handed to libobs on that channel (held), and
    -- `toward_next` -- OUT over the last 1 ms toward the next packet's first sample. Raised cosine
    `0.5 - 0.5 cos(pi (i + 1) / (n + 1))`, no libm (a Taylor cos on [0, pi/4] and sin on [pi/4, pi/2],
    8 terms each, 1.2e-15 off). A concealed run never steps more than the signal's own step plus the
    fade slope `pi / (2 (n + 1))` over the gap it bridges (pinned on sines of 100 Hz-6 kHz).
  - Timing is untouched: a concealed slot has the slot's frames and stamp; only its CONTENT differs.
  - The source: each stored packet caches its first frame per channel (`first[]` in the slot header);
    the worker keeps the last packet it handed out (`s->out` and `s->prev` swap, no copy) and its last
    frame per channel (`tail[]`), and builds the slot in that packet's OWN sample format through
    `vban-sample-io.h` (the five formats the callback hands over, rounded half away from zero and
    clamped) -- libobs resets the resampler and the genlock ASRC at every format change.
- **Late = lost (round 4; the round-3 late shift is withdrawn as a runtime latency change):** a fixed
  latency is a fixed jitter buffer. A packet whose slot already went out (as silence, at its deadline)
  is a `LATE` event: dropped and counted in `late`; before the stretch's first output, a packet past
  its deadline is. The stamps, the fit and the line stay where the anchor put them.
  - **The late fill of rounds 4-6 is gone.** The arrival-driven source sent a late or lost slot's
    silence when the next packet came, after libobs had underrun at 0 ms buffering. That cost +1 or +2
    mix windows (21.3 / 42.7 ms) for a 40-90 ms loss or hiccup, and with no encoder running a cleared
    source grew the whole mix's buffering by the outage (+455 / +861 ms for 500 / 900 ms).
  - With the deadline, every row holds the realized latency within 0.6 ms, with and without an encoder,
    and the buffering never grows (bench below).
- **Re-anchor (one counted event, then the hold):** a STARVE -- no packet in time for `PERSIST_S` (1 s)
  on OUR clock: any packet arriving more than that after the last in-time packet did (`last_intime_ns`;
  an outage, a sender pause, every packet late on a delay step), late or not, with nothing filled
  after the fact (`reason=starve`; review round 4: the first version counted the sender's positions
  and only on a late packet, so a 1.5 s outage filled 1.5 s of silence behind libobs' label and a
  pause cost a second of drops) -- an index further behind (a sender restart), an index jump > 2 s
  of audio while the packets keep arriving (a sender restart), another rate / channel count / R, or a
  fit that cannot hold (rate beyond +-500 ppm, stamps more than R off `fit + R`). The re-anchoring
  packet is the new anchor; the line restarts at the new earliest arrival + R.
- **In-time packets never re-anchor (round 4):** the 3-s fold-starve re-anchor is gone (it re-anchored
  audio still in time). Packets that stay in time but sit more than 10 ms above the fit (an on-time
  delay level step of ~10-30 ms at R 40) stop folding, so the fit holds its last rate and level
  instead of following; nothing walks and nothing re-anchors. The status line then says
  `fit=frozen` (nothing folded for `FROZEN_S` = 3 s while the fit is valid) and verify item 9 NOTEs it.
- **`lost` counts every slot whose packet was missing at its deadline** (round 5; ROZHODNUTÉ
  6352253147): whether it never came or came `late` afterwards, concealed or silent. `concealed` counts
  the concealed ones, `silence_ms` only the real silence. A slot lost inside the hold, or before the
  stretch's first output, is never sent and never counted. A late packet before the first output is
  counted in `late` (its `late:` line says nothing was filled).
- **The loss line is logged by the playout worker when the run ends** (ROZHODNUTÉ 6352253147 (a)):
  one `missing N packet(s) before frame F -- concealed: ...` / `-- silence for those slots` line per
  run of slots that went out without their packet, at the slot of the packet that ends it (or `before
  the stretch ended` when the stretch starves). Never at gap detection: a gap a reorder fills is no
  loss. A run is concealed or silent as a whole (the timeline decides it at its first slot).
  - The worker WRITES the lines only once `vban_recv_due` says nothing more is due at that look (up
    to 4 runs per look, then a count): the packet that ends a run is decided about one slot + the
    2 ms margin before its stamp, and a log write can stall (the OBS log's lock, a flush, journald).
    `emit_missed` is computed before any write, so it could not show such a stall (the fresh-context
    review of this change; pinned with the lift driver's `logs=` count on each `out` line).
  - Known limits (review): a reorder dropped on a FULL store (4096 packets: only a worker stalled
    for ~20 s) is still counted `reordered` -- its slot is counted `lost` at its deadline; and each
    reorder turns the whole store through the deque under the lock -- ~16 entries at R 80, up to the
    4096-packet cap with a stalled worker (a slot ring by position would make it O(1) if that ever
    matters).
- **Bench** (`obs:tests/vendored/tests/support/vban_receive_timeline_bench.rs`): a two-clock sender at +-50 ppm, 5..7 ms bursts, gaps
  of 5..30 ms every ~400 ms, receive-thread wake jitter.
  - **What it runs:** the replay runs the source as shipped. The receive decision, then the playout
    worker of `obs:tests/vendored/tests/support/vban_receive_timeline_worker_model.rs` -- ONE model shared with the unit tests' `Rig`
    (review round 5): it wakes only at the times it scheduled itself, or idle when a packet is stored,
    and the bench can make every wake late (`WakeLate`: a fixed part + a u^4 tail) -- into the libobs
    model `Obs`. The parity test keeps its own driver: it mirrors the C test driver line for line.
  - **What `Obs` models:** the stamp-domain 70 ms snap, the system-domain 70 ms append, the
    `MAX_TS_VAR` (2 s) reset that places a chunk at its arrival, the kept partial remainder of an
    underrun, the clear of a stopped source, the 300 ppm stamp-basis ASRC, and (round 5) the
    NO-ENCODER growth of the whole mix's buffering for a chunk behind the window (`replay_with(..,
    no_encoder)`).
  - **What it grades:** the stamp AND the REALIZED latency per anchor over the whole run after the
    hold, every anchor at its own stamp latency (+-1 ms), the buffering never grown, every missing
    slot's silence one slot.
  - Main runs: zero late, zero re-anchors at R = 40 ms over 10 min (stamp - arrival at least 3.8 ms, so
    every packet beats its deadline), the fitted rate within ~1.5 ppm, held within 0.87 ms at
    +-50 ppm, 0.29 ms at 0 ppm.
  - The round-2 reviewer's 25 ms first-gap case: realized 40.4-40.6 ms, held within 0.13 ms at 0 ppm
    and 0.72 ms at +-50 ppm (round 3 emitted the first second: 59.9 ms realized, then 19.3 ms of walk).
  - **The acceptance (ROZHODNUTÉ 6347872706), each with the encoder running and not:**
    - a loss of 40 / 60 / 80 / 90 / 500 / 900 ms: 0 re-anchors, one slot of silence per lost packet,
      realized held within 0.29 ms;
    - the 90 ms one-off hiccup: 11-12 late drops, 0 re-anchors, held within 0.52 ms;
    - the 90 ms persistent delay step: 170 late drops, exactly ONE re-anchor, the new stretch at the
      old latency + 90.0 ms and at its own stamp latency, held within 0.51 ms;
    - every run: the mix buffering stays 0.
  - A 90 ms hiccup that ends a re-anchor's hold (950 / 965 / 980 ms after it): the stretch realizes its
    stamp latency within 0.02 ms (it was 6-36 ms off before round 6).
  - A 1.5 s outage or sender pause: the worker keeps the line with ~181 silent slots (a second), then
    the starve; ONE re-anchor; the lead-in puts the new stretch on its stamp; held within 0.51 ms.
  - At R = 20 ms the same sender drops late packets (never a re-anchor): the test that the bench can
    fail.
  - **A late worker (`obs:tests/vendored/tests/support/vban_receive_timeline_bench_wake.rs`, review round 5):** every acceptance row
    above (loss 40-900 ms, the hiccup, the step) and the 50 ppm sender with 30 ms gaps, with EVERY wake
    up to 1.9 ms late (inside the margin), encoder running and not: the same numbers, nothing missed.
    stream-snv's R 80 against the same sender with every wake up to 15 ms late: held within 0.81 ms,
    nothing missed (a worker that held each packet to its deadline put every one behind its window).
    The known limit: every wake 3 ms late on a 60 ms loss = 14 slots after their stamps (the 12 lost
    slots + 2 packets that arrived within one look of their own stamps), all counted, the latency
    held; 25 ms late = 464 counted, the realized latency moved 32 ms.
- **Known limit, pinned:** before the fit the line runs at the nominal rate, then slews to it at 5 ppm
  per bucket, so the held latency moves ~ the sender's ppm x 20 s: within 1 ms to ~+-55 ppm, 1.9-2.0 ms
  at +-100 ppm (`known_limit_a_100_ppm_sender_moves_the_held_stamp_latency_about_2_ms_1439`).
- **The pre-fit outlier reference is the anchored line - R (kept despite review round 3):** on a
  bufferbloat sawtooth (delay ramping 0 -> 30 ms every 5 s) it starves the fit more often than the old
  first-packet reference, but with the old reference the 25 ms first-gap case breaks the +-1 ms bound
  (the gap's packets fold into the first fit).

## The E2E's BLOCKING program-audio continuity gate (ROZHODNUTÉ 6359382787)

Owner 23.10.2026, verbatim: "A tiez tak ako pri obraze je poziadavka na zero loss tak aj pri zvuku je
poziadavka na zero flrame loss v e2e, cize hovorit ze veci su ok ked rozne zamaskujes audio vypadky je
uplne zle! Vobec by taky stav nemal dat zelenu e2e na rigu v snv!!!"

- **A concealed slot is a LOST slot.** Concealment (above) stays only as the on-air safety net so a
  loss is not a click; it never makes a run green, and every report names concealed slots as lost
  (verify item 9's counters note: `N slot(s) LOST: K concealed (a concealed slot is still lost ...)`).
- **The decision** is the pure `scripts/program_audio_continuity.py` (pytest
  `tests/python/test_program_audio_continuity_1439.py`, over a REAL stream-snv log excerpt in
  `tests/fixtures/program_audio_continuity_1439/` plus lines rendered from the shipped C format strings).
  It reads the stream box's OBS log between two LINE MARKS (the log's line count at the window start and
  stop):
  - the status-line DELTA of `lost`, `late`, `re_anchors`, `stale`, `emit_missed` (the last status line
    of the input at/before the start against the first one at least one status period, 10 s, after
    the stop -- every slot up to the stop is decided by then). `concealed` is named as a subset of
    `lost`. An older build is graded on the tokens it prints, the rest named `not_graded`;
  - a `buffering-guard: '<input>' ...` line inside the counter interval (any reason: not mixed,
    entered late, `MIXED_LATE`);
  - the `asrc: source '<input>'` `place_jumps` / `steps` delta (60 s lines, the last at/before the
    start against the first after the stop);
  - the per-source `audio-telemetry #800 '<input>': ... mixed_late=N` delta (60 s, same bracket).
    **The guard line alone is not enough (review round 1):** `genlock_mix_guard_log_due` logs a
    source's later events at most once a minute, so a MIXED_LATE storm that began just before the
    window logged its line THERE and its in-window events never reach a line in the window. The
    NOT_MIXED / entered-late reasons have no counter; their line stays the gate (an entry logs at
    once);
  - a re-init inside the window (`obs-vban receive worker: source '<input>' stopped`, `obs-vban
    receive anchored:` -- the first anchor only, a re-anchor logs `re-anchor:`) is UNKNOWN: every
    counter restarts, so a source younger than the window shows no backwards step;
  - the mix-wide `#800 mix: mixed_late=` delta is REPORTED only (it counts every mix member).
  Any delta or guard line = FAIL. No status line on either side, a counter that went backwards (OBS
  restarted, the source reconfigured), a token on one side only, a missing ASRC / telemetry line =
  UNKNOWN, which fails the run. `retryable` = "the closing line is not in the log yet" (never when
  the OPENING line is missing: waiting cannot bring it; `opening_missing` asks the gate to read once
  more from 10 x the lookback, never the whole log: tens of MB on a multi-day session, review round 2).
  - **Line numbering = newlines only** (`text.split("\n")`), like `wc -l` / `tail -n +N` on the box.
    `str.splitlines()` also splits on `\f`, a lone `\r`, `\x1c`.. -- a form feed in one OBS line
    moved the marks a line early and read a 4-slot loss as PASS (review round 1).
- **The E2E side** is `scripts/lib/program-audio-continuity.sh` (pytest
  `tests/python/test_program_audio_continuity_e2e_1439.py`): `program_audio_continuity_mark start|stop`
  right before the StartRecord banner and right after the StopRecord block (fail-open: a missing mark
  makes the gate UNKNOWN, never aborts the recording), `program_audio_continuity_gate` after the merge
  in both verdict paths, folded `if ! ...; then [ "$GATE" -ne 0 ] || GATE=1; fi` (never lowers a red
  gate). It reads the log from 2000 lines before the start mark through `stream_box_exec` (bash over
  plain ssh on Linux, PowerShell on Windows, `timeout`-bounded), waits up to 90 s for the closing lines,
  merges the block into the verdict JSON as `program_audio_continuity` and prints it. The input comes
  from the box facts (`stream_mbc_vban_expect`: stream-snv `mbc`); a Windows stream box (Dante `mbc`, no
  obs-vban source) is graded on the guard + ASRC + mixed_late checks with `obs_vban: n/a ...` in the
  block. A block the merge could not write into the verdict JSON is a loud `ERROR ... the E2E report
  will NOT show it` line (the run's exit is red either way).
- **The report** (`scripts/e2e_report_program_audio.py`): a FAIL or UNKNOWN block turns the summary
  and the full report RED even when the merge passed (`_run_passed`); see `e2e-discord-report.md`.
- **Live proof so far:** the transport was run read-only against stream-snv on 23.10.2026 (a 25 s
  window, PASS, `lost 242 -> 242`, the retry path waited for the ASRC line). The full SNV E2E still
  refuses earlier at the `[0/8]` version-integrity gate on the Linux stream box (issue 1462 comment
  6354889903), so the gate is unproven end to end until that run gets past `[0/8]`.
- **Follow-up candidate (review round 1):** the "newest log + line mark + read from a line" texts
  repeat what `strih_log_remote_cmd` (`strih-log-read.sh`) does for the strih box; a platform-
  parametrized `mark` op in one shared reader would also give the genlock-audit BEFORE/AFTER window
  its OBS-restart detection.
- **Known limits:** the window spans the two status lines around it (up to ~10 s before the start and
  10-20 s after the stop), so a loss there fails the run too -- conservative, never a miss. The STOP mark
  is taken after the strih genlock-audit read (a few seconds after StopRecord): the window only grows.

## The status lines (OBS log, prefixed `[obs-vban] ` by the plugin's blog macro)

```
obs-vban receive anchored: source '<input>' frame=N rate=48000 ch=2 receive_buffer_ms=R -- holding its first second
obs-vban receive emitting: source '<input>' frame=N margin_ms=X after the first second's hold -- every slot goes out by 2 ms before its stamp
obs-vban receive: received=N lost=N late=N re_anchors=N stale=N reordered=N concealed=N silence_ms=X max_late_ms=X sender_ppm=X phase_ms=X fit=locked|acquiring|frozen emit_late_ms=X emit_missed=N receive_buffer_ms=R rate=N ch=N port=P stream='S' source='<input>'
obs-vban receive late: source '<input>' frame=N late_ms=X -- dropped, its slot went out without it, on the anchored line (late=N)
obs-vban receive re-anchor: source '<input>' reason=starve|backward|jump|format|config|fit frame=N starve_ms=X re_anchors=N late=N -- holding its first second
obs-vban receive re-anchor: ... reason=format ... -- holding its first second (frames 256 -> 128, rate 48000 -> 48000, ch 2 -> 2: a varying packet size is not supported; N more not logged in the last period)
obs-vban receive buffer: source '<input>' receive_buffer_ms=R is not above one packet (X ms) + 10 ms: using X ms
obs-vban receive worker: source '<input>' stopped (update|destroy)
obs-vban receive store: source '<input>' frame=N -- full (4096 packets): the playout worker is not emitting, the packet is dropped
source '<input>': missing N packet(s) before frame F -- concealed: the previous packet repeated, crossfaded
source '<input>': missing N packet(s) before frame F -- silence for those slots
source '<input>': missing N packet(s) before the stretch ended -- silence for those slots
source '<input>': received N packets, lost N (N concealed), late N, reordered N, stale N, N re-anchor(s)
```

`obs-vban receive: ` stays on exactly ONE log line (the wiring test pins it): every other line uses
another prefix (`anchored:`, `emitting:`, `late:`, `re-anchor:`, `buffer:`). `late:` is logged once
per run of late packets (the counter counts each one); `reason=starve` on a re-anchor means no packet
came in time for a second, and `starve_ms` says how long (0 for every other reason). `fit=frozen` on the
status line: nothing folded for 3 s while the fit is valid. `max_late_ms` includes the dropped late
packets and the reorders. `reordered` counts the reorders played in their slot, `concealed` the lost
slots that went out concealed (a subset of `lost`; `silence_ms` is the silence only). `emit_late_ms` (round 5) is the window's latest slot against its deadline (negative while
stored packets go out ahead of it; positive = a lost slot's silence late by the worker's wake jitter,
which must stay under the 2 ms margin). `emit_missed` counts the slots handed after their own stamp
since the source started (verify item 9 FAILs on it). A `format` re-anchor line is written at most
once per status period.

The status line is written by the receive callback, so it stops when packets stop. Counters are
cumulative since the source was created (a port / stream / host change re-inits them). `max_late_ms`
is the window's largest arrival - stamp of an on-time packet: about -(R - one packet) + jitter when
healthy (the stamp is the packet's START, its arrival its END: -34.7 ms at R 40, 256 frames, 48 kHz).
- **R is lifted to one packet + 10 ms** (round 3; review round 2 found that the real margin is R minus
  the packet's length, so R no longer than a packet re-anchored every packet). The rig's 48 kHz 256-frame
  packets with R = 40 are unaffected; mbc's 239-frame packets (4.98 ms) too.
- **A hostname `ip_from`** is resolved asynchronously by `vban_udp_set_host`, after the update's
  last reset, so the new host's first packets can land on the old timeline. The stream role uses
  `ip_from ""` (any host); give a host as an IP if one is ever set.
- **Thread safety:** the callback runs on the per-port `vban-r-<port>` thread under `dev->mutex`; the
  timeline and the store are shared with the playout worker under `s->mutex` (round 5). The status line
  takes the stream name from the PACKET header
  (`%.*s`, 16 bytes), never `s->stream_name` (the UI thread's, which `update()` frees), and the port
  from an atomic copy.
- **A reconfiguration (another port / stream / host) asks for the new timeline BEFORE the new sender
  is let in** (review round 1; set after only, its first packet could land on the old timeline as lost
  slots), and again after. `obs:tests/vendored/tests/vban_source_loss_1439.rs` reads the pending reset at each UDP
  registration call.
- **A failed bind is final:** `vban-udp-thread.c` logs `[obs-vban] Failed to bind port P` and its
  thread exits, no retry. A hub still holding 6980 when OBS starts = no program audio until OBS
  restarts with the port free. verify item 9 names it.

## The stream role (setup / seed / verify)

- **Facts** (issue 1536, 18.11.2026: both PP boxes take Dante now, so every deployed box declares `none`;
  the values below are the VBAN rollback shapes): `STRIH_PROGRAM_VBAN_STREAMS` / `_PORT` / `_RESERVE_MS`:
  stream-pp `stream` / `6980` / `40`, stream-snv `stream` / `6980` / `80` (finding 6348583939: mbc's gaps reached 52 ms under the
  22.10.2026 production load, lv1's are 26-29 ms; R - one packet - the 2 ms deadline margin must sit
  above the sender's worst gap, pinned by the pytest); strih-snv `strih-obs` / `6981` / `30` (phase 2), strih-pp `strih-obs` / `6981` / `40` (24.10.2026,
  lv1 straight to the rig NIC, R = lv1's proven stream-pp value);
  the loader takes on the strih role all four program facts or all four `none`, and refuses a stream
  role without exactly ONE stream). `none` is a sentinel, never a stream name.
  `STRIH_PROGRAM_AUDIO_INPUT` (issue 1462) names the OBS program-audio input per box: stream-pp
  `Zvuk z mixu`, stream-snv `mbc` (the SNV stream tooling keys on it), strih-snv `ASIO zvuk`, strih-pp `ASIO zvuk`. The seed
  manifest, verify item 9 (`strih_program_vban_grade`'s default NAME), the stream-monitor row and the
  Development-scene guard read it; never a role constant.
- **stream-snv (issue 1462):** a Linux stream box like stream-pp since 22.10.2026. mbc.lan sends the SNV
  program as VBAN `stream`, 24-bit PCM (format byte 0x02), 48 kHz stereo, 239 frames per packet, to
  UDP 6980: the source decodes it (pinned by `obs:tests/vendored/tests/vban_source_loss_1439.rs`). Its OBS input `mbc`
  read as the obs-vban source on 23.10.2026 (`stream_name` `stream`, port 6980, R 80; the setup step 13
  hub removal and the launch seed's switch from the earlier hub-fed capture had run), and mbc.lan
  must keep sending to 6980. The collection port has no `stream-snv` preset
  (the box's collection already exists; the launch seed switches `mbc` with the 80 ms fact). An `mbc`
  that is ALREADY an obs-vban input keeps its operator R (verify item 9 NOTEs the difference): set
  `receive_buffer_ms` to 80 in its properties. rig-mode TEST's `#901 item 2` grades this source there
  (kind + the facts' stream and port, unmuted; `obs_phase2.py mbc-input-check --vban-stream --vban-port`,
  the decision `program_audio_vban.mbc_vban_transport_problem`), never the Dante device
  (`stream-box-linux.md`).
- **Seed:** the stream manifest carries `program_audio_vban`; `strih_scenes.py` switches `Zvuk z mixu`
  through `scripts/program_audio_vban.py` (installed next to it by setup step 6; the launch preflight
  imports it). A replace reads the operator state first and puts back scenes (each at the old item's
  index; hidden items stay hidden, never a scene it was not in), volume, mute, monitoring, tracks,
  balance, sync offset and filters (index order, disabled ones stay disabled). An input already of
  the vban kind is never rewritten (a difference from the facts is only named). `GetInputKindList`
  without the vban kind (a bundle without the plugin) = nothing removed. An unreadable manifest block
  = the input untouched, never turned back into the pulse capture. Every create (`input_create_verified`)
  first waits, bounded (30 x 0.1 s), for the name to be free, reads the result back from
  `GetInputList`, and tries once more. An input OBS never lists as the wanted kind is a loud
  `replace FAILED (was ...)` / `create FAILED` naming what OBS lists, with nothing put back onto it:
  restart OBS and the launch seed runs again. verify item 9 FAILs the kind too.
- **A replace never removes the old input first (issue 1495, live stream-snv 9.11.2026).** A removed
  OBS source stays listed and keeps its NAME until its last strong reference goes
  (`obs_source_remove` only marks it; `obs_get_source_by_name` and `GetInputList` still find it), and
  the av-sync dock re-looks `mbc` up by name every 5 s and KEEPS what it finds (issue 1470's held
  reference), a removed source included: the old `mbc` lingered until an OBS restart, CreateInput
  refused the name, and the remove-first replace had already taken the program audio off every scene.
  `input_recreate` now: `SetInputName` old -> `<name> (seed replace N)` (read back), CreateInput the new
  one with a HIDDEN item in each scene the old one was in (+ the state, `SetSceneItemIndex` to the old
  index), `RemoveInput` the aside one, then at once show the items that were visible (a one-request
  gap, never a double sound). Monitoring and the `audio_monitor` filters (the operator's headphones:
  they play whatever the items show) are put back only AFTER the old input is gone, the program filters
  before (review rounds 1-2). A replace whose wanted kind changed after an interrupted one takes the
  state from the aside that still holds scene items, not from the half-made `<name>`, and removes that
  aside together with the renamed half before the show (never played beside the new input, round 3). A refused create renames the old input back (`kept the old input`); a refused
  rename removes nothing. The next launch seed RESUMES from an aside input that still holds scene items
  when `<name>` is absent (OBS died mid-replace: the state comes from it, never a fresh create in the
  program scene); a removed aside a holder keeps (listed, in no scene) is never a resume source. Next
  to a matching `<name>`, an aside with scene items FINISHES the replace (`<name>` gets an item in each
  of its scenes, the state, the visibility, then the aside goes: a replace that died after its create
  left `<name>` hidden), any other aside is removed; after a successful replace the stale asides are
  removed. An aside input a holder still keeps after its remove is named in the status (`still lingers
  as`), never a failure. Unchanged limits: a second item of the input in one scene and an item inside a
  group are not seen by `input_state_read` (lost at the replace). The dock side (treat a removed source
  as absent) is the obs project's. Tests: `tests/python/test_program_audio_replace_1495.py` (a fake OBS
  whose dock re-pins by name).
- **Collection port:** the `stream-pp` preset converts the program input to the same source
  (`--program-audio-vban PORT:STREAM:MS` / `none`); the collection keeps the mixer keys on the object.
  Every OTHER VBAN receive source is dropped with a DROP line on every preset (review round 2: the
  strih bundle loads obs-vban, so a dormant Windows one would come alive and bind a UDP port the hub
  or the program source needs); `--keep-kind net.nagater.obs-vban.source` keeps them.
- **No hub on the stream role:** `obs_box_step_applies 13` skips step 13 there and calls
  `strih_intercom_hub_remove` (stop + disable, then unit, drop-in dir, binary and `/etc/intercom-hub`
  MOVED to `/var/lib/camera-box/intercom-hub-removed/<UTC stamp>/<abs path>`, daemon-reload;
  idempotent). The hub's two drop-ins (NDI_CONFIG_DIR, local audio) are written by step 13's hub branch
  only, so the stream role gets none. Verify item 16 = `strih_intercom_hub_absent_grade`
  (FAIL while a hub file or a running unit is left), item 34 NOTEs the absent hub drop-in, item 9 =
  `strih_program_vban_grade` (the kind, the bind, port + stream vs the facts, `received` advancing over
  12 s, R vs the fact as a NOTE, loss counters as a NOTE, `emit_missed` > 0 as a FAIL naming the
  vban-src-out thread; a status line without the token, from an older build, is not graded on it; the
  counters note says how many of the lost slots were concealed and how many went out as silence, the
  live row names `reordered=`; an older line without those tokens names nothing for them);
  the per-channel row (issue 1439, 25.10.2026: strih-snv's program had its right channel empty and item 9
  passed): `strih_program_vban_channels_row` reads OBS's own per-channel meter of the input over 3 s
  (`measurement_audio_meter_probe.py --per-channel`, pure `channel_balance`): a channel under -90 dBFS
  while another is over -60 FAILs naming it, a quiet program NOTEs; the grader tests feed it through
  `STRIH_PROGRAM_VBAN_CHANNELS_FILE`;
  the hub-only rows of item 9 (the program
  rx, the hub's HDMI leg, the MiniFuse talkback) run only in its hub branch.
- **Windows (review round 1):** both Windows genlock builds compiled the same `vban-source.c` (since
  issue 1505 the Windows bytes are the pinned obs release's Windows zip), so a
  FULL deploy changes every Windows OBS's VBAN SOURCE too (R more latency, loss = silence). Read
  each Windows box's collections for `net.nagater.obs-vban.source` before that deploy (not read yet).
  The same for strih-snv / strih-pp (review round 2): their bundle loads `obs-vban.so` now, and a
  dormant VBAN source in a ported collection would come alive and could take the hub's UDP port
  (`grep -l net.nagater.obs-vban ~/.config/obs-studio/basic/scenes/*.json` on the box, read-only).
- **Rollout (supervisor):** the strih bundle with obs-vban (linux-genlock.yml strih variant stages
  `obs-vban.so`), then setup-strih on stream-pp with OBS stopped (the genlock deploy stops it), then
  start OBS: the seed switches `Zvuk z mixu`. A setup re-run with OBS RUNNING removes the hub under a
  live pulse input: restart OBS right after. lv1 must be sending `stream` to stream-pp:6980.
- **stream-snv's 80 ms (supervisor):** an `mbc` that is already an obs-vban input keeps its operator R:
  set `receive_buffer_ms` to 80 in its properties (one counted `reason=config` re-anchor, then the
  hold), read `receive_buffer_ms=80` back on the next status line, then re-measure the program A/V
  offset -- R 80 plays the program audio ~40 ms later than R 40 did. After the deploy read
  `emit_missed=0` and `emit_late_ms` on the status lines (verify item 9 grades the first).

## The strih role (phase 2, addendum 6338457001 + inputs 6361250274)

Owner: "interkom-hub ma byt separatna vec, nema nic preposielat do strih obs". The FOH console (fohabl,
10.77.7.30) sends the strih program as its OWN VBAN stream `strih-obs` (96 kHz, 239 frames per packet,
2 ch, PCM24, ~400 packets/s) over the VLAN-70 leg to strih-snv UDP 6981; `fohabl-strih` stays on 6980
for the hub (one UDP port has one receiver). The console-side setting is the owner's, never provisioning.

- **One design, facts only.** The same four facts as the stream role. The loader takes, on the strih
  role, all four set or all four `none` (a hub-fed strih; none is deployed since strih-pp took lv1's
  `strih-obs`, 24.10.2026). Every consumer follows the facts, never the role:
  - the seed: ONE renderer `strih_lx_program_audio_vban_json` (strih-provision.sh) for both manifests;
    the strih manifest carries `program_audio_input` + `program_audio_vban` when the facts declare them
    (a hub-fed strih's manifest is byte-identical), and the role-free seeder switches `ASIO zvuk` from
    the pulse capture to the obs-vban source keeping the operator's mixer state (no monitoring change,
    no pulse-capture forbid: those stay stream-role manifest keys);
  - verify item 9: `strih_program_vban_declared` (strih-program-vban.sh) picks `strih_program_vban_grade`
    on every box that declares the stream; the strih-program sink / pulse / hub-rx verdict only on a
    hub-fed box; the hub's HDMI legs + the MiniFuse note on every hub box (`obs_box_step_applies 13`).
- **The hub forwards nothing into OBS.** The converter (now in the intercom repo) drops VASIO8 (the
  Windows OBS `ASIO zvuk` capture) and its 4 points: the strih-snv TOML has no `program_out` (14
  participants, 212 points; fohabl/lv1 keep their cutters / speakers points and channel counts).
  `tests/python/test_strih_role_vban_1439.py` pins it per box: a strih box that declares a program
  VBAN stream has no `program_out` in its `STRIH_INTERCOM_CONFIG`, a hub-fed one still has one.
- **R = 30 ms (low: the strih path's latency against double sound, owner 22.10.2026).** First set
  to 20 ms from the hub's `fohabl` `max_gap_ms_10min` 11.4-11.5 ms on the same leg. The first live run
  at 20 ms (23.10.2026 22:59:48, 23 s after the OBS start) dropped one packet 1.5 ms past its deadline
  (one 2.5 ms silence slot) and read `max_late_ms` -5 to -7 in the steady state, so R went to 30. The
  pytest pins the in-time window (R - the 2 ms margin) >= 20 + 1.5 + 5 ms and R <= 30.
- **96 kHz:** `obs:tests/vendored/tests/vban_source_96k_1439.rs` runs `strih-obs`'s exact shape through the shipped
  source (the lift driver's `sr=N` token = the VBAN rate index): every output at 96 kHz, contiguous on
  the 96 kHz clock, the lead-in = R on that clock, 24-bit samples whole, one loss one concealed slot.
- **The leftover `strih-program` null sink + loopback** on a box whose program is VBAN: issue 1440
  removes them (and PipeWire itself) on such a strih box, `.claude/rules/strih-pipewire-purge.md`.
- **Rollout (supervisor):** the strih bundle with obs-vban, setup-strih on strih-snv with OBS stopped
  (step 13 installs the new hub TOML; a running hub is never restarted, so `systemctl restart
  intercom-hub`), then start OBS. Read `obs-vban receive: ... rate=96000 ... receive_buffer_ms=30 ...
  port=6981 stream='strih-obs' source='ASIO zvuk'` with `emit_missed=0`, verify item 9, and the hub's
  `/api/state` without `program_out`. The OBS input must be live before the hub TOML loses
  `program_out` (otherwise a gap in the program audio).

### strih-pp (issue 1439, design 6385519443, 24.10.2026; the VBAN rollback shape since issue 1536)

- **What lv1 sends** (tcpdump on strih-pp, 24.10.2026 ~16:45, read by the main): lv1 10.77.8.230 sends
  `strih-obs` to 10.77.8.202:6981 (48 kHz, 103 frames per packet, 2 ch, PCM16, ~460 packets/s) and
  `strih` to :6980 for the hub (the cutters' MG-XU cans + the vestibule HDMI).
- **Facts:** `strih-obs` / 6981 / R 40 / `ASIO zvuk`, no VBAN-only leg (`_LEG` / `_LEG_ADDR` /
  `_SENDER` = none, like stream-pp's lv1). R 40 is lv1's proven stream-pp value (lost 0, ~27 ms spare);
  the pytest pins R - one 103-frame packet - the 2 ms margin above lv1's worst gap (29 ms) and R <= 40.
  That gap was read on lv1's 256-frame `stream` to stream-pp, NOT on the 103-frame `strih-obs`: the
  first production read (below) is what proves it for this stream.
- **The collection port** (`obs_collection_port.py --preset strih-pp`) converts `ASIO zvuk` to the same
  obs-vban source (strih-obs / 6981 / 40), pinned to the facts by the pytest.
- **The hub TOML** lost `program_out` (adapter pipewire, the `strih-program` sink) and its two lv1 points:
  8 participants, 74 points. So the issue-1440 condition reads PURGE for strih-pp too.
- **Rollout (supervisor, the order matters):**
  1. the strih bundle with obs-vban on strih-pp (the genlock deploy stops OBS, runs setup-strih: step 6
     the seed manifest, step 12 the PipeWire purge, step 13 the hub TOML + the no-pipewire hub drop-in);
  2. start OBS: the seed switches `ASIO zvuk` to obs-vban; read `obs-vban receive: ... rate=48000 ...
     receive_buffer_ms=40 ... port=6981 stream='strih-obs' source='ASIO zvuk'` with `emit_missed=0`;
  3. only then `systemctl restart intercom-hub` onto the new TOML and drop-in;
  4. the host reboot clears the still-running PipeWire processes (owner approval first);
  5. verify-strih items 9 (program-vban + the card and HDMI legs), 9b (six rows), 16;
  6. after the first production on it, read the `obs-vban receive:` status lines for `lost=`, `late=`,
     `concealed=`, `emit_missed=` and `max_late_ms` (the in-time budget R - one packet - 2 ms = 35.9 ms):
     a loss there means R 40 is too low for `strih-obs`, a finding for the main, never a silent raise.

## The VBAN-only leg: a second NIC or a tagged VLAN on the audio VLAN (ROZHODNUTÉ 6360417876)

Owner 23.10.2026 ~10:00, verbatim: "na stream-snv je druha sietovka usb-c 2.5gbits a ta je pripojena do
vlan 70 audio siete, vies nastavit aby na stream bola ta sietovka na 10.77.7.204 a islo cez nu iba ten
vbani nic ine aby cez nu ani nic ine neodchadazlo, vsetko ostatne streamy ndi video internet naech ide
ce tu sietovku klasicku"; ping allowed "aby sme mali aspon nejake info ze to bezi". mbc's VBAN used to
cross the venue router (VLAN 70 -> 89), which delivered it late and reordered (finding 6352601026: mbc
sent every frame, the ROUTED copy lost them). The owner then pointed mbc's `stream` at 10.77.7.204
himself: **the mbc retarget is owner-side, never provisioning.** At 10:31 the supervisor added the
same leg on strih-snv as VLAN 70 TAGGED on the rig NIC (foh2 `sfp-sfpplus2`: VLAN 89 untagged PVID,
VLAN 70 tagged, `frame-types=admit-all`; the switch side is the supervisor's, never provisioning).

- **Facts** (`scripts/lib/strih-box-facts.sh`): `STRIH_PROGRAM_VBAN_LEG` = `mac:<MAC>` (a second NIC;
  stream-snv `mac:00:e0:4c:68:01:85`, the USB-C r8152 `enx00e04c680185`) | `vlan:<id>` (a tagged VLAN
  on the rig NIC; strih-snv `vlan:70` = `enp7s0.70`) | `none`; `STRIH_PROGRAM_VBAN_LEG_ADDR` = the box's
  address on it, a /32 (stream-snv .204 before issue 1495) or with Dante devices `dhcp:<subnet>`, a DHCP /24 (issue 1553, the section below); `STRIH_PROGRAM_VBAN_SENDER` = the console (stream-snv
  mbc.lan 10.77.7.232) or `none` = the leg passes only ping (strih-snv until the phase-2 senders exist).
  The loader refuses a malformed MAC / VLAN id (1..4094), an address that is not IPv4 or is STRIH_IP, a
  sender outside the address's /24, and a sender without `STRIH_PROGRAM_VBAN_PORT`. Every role.
- **Why a /32 + a policy route.** A /24 on the leg would put a connected 10.77.7.0/24 route in main,
  and anything to the audio VLAN (dantesync, mDNS, a ping from the box) would leave through it. The /32
  has no connected route; one route `10.77.7.0/24 table=70` + rule `priority 100 from <addr> table 70`
  sends only replies FROM the leg's address (the echo replies) back through it. No gateway,
  never-default, ignore auto routes/DNS, IPv6 off: the rig NIC keeps the only default route.
- **The filter** `table inet vban_dante70` (`/etc/nftables.d/vban-dante70.nft`, loaded by its own
  oneshot `vban-dante70-filter.service` before network-pre, never the distro nftables.service, never
  `flush ruleset`; the `table` / `delete table` atomic replace of `dscp-nft.sh`): in on the leg only the
  sender's VBAN to the port + echo requests, out only echo replies, everything else dropped and
  counted. ARP is not IP and still answers (the owner's ARP check from Ableton-FOH). With a sender, one
  more input rule only COUNTS the sender's packets to the VBAN port arriving on any OTHER interface
  (`iifname != leg iifname != lo ip saddr <sender>`; a routed packet keeps its source, so another box's
  VBAN to the same port is never blamed on the console): verify's proof that nothing comes routed. dantesync stays
  on video-clock.lan (gm_allowlist) and never sees audio-VLAN PTP (the input drop); avahi is never
  touched (the output drop keeps mDNS off the leg; an avahi restart risks the NDI sender announcement).
- **ARP sysctls** `arp_ignore=1` / `arp_announce=2` in `/etc/sysctl.d/60-vban-dante70.conf`, in the
  SLASH form (`net/ipv4/conf/enp7s0.70/arp_ignore`): a VLAN name carries a dot, which the dotted form
  would read as a path separator. systemd's `99-systemd.rules` re-runs `systemd-sysctl
  --prefix=/net/ipv4/conf/$name` on every net-device add, so the file applies at boot, on a USB re-plug
  and when NM creates the VLAN.
- **The NM profile** `vban-dante70` (`ethernet` pinned by interface name, or `vlan` with `vlan.parent`
  = the rig NIC from `strih_lx_rig_nic` + `vlan.id`). A changed profile is `nmcli connection modify` +
  `nmcli device reapply` (in place, no link bounce); only `connection.id` / `connection.autoconnect`
  changes skip the reapply. The mac kind adopts the profile already on the NIC (a fresh install brings
  it up by DHCP with a SECOND default route) and deletes every other one on it; a refused reapply
  falls back to `connection up` (the leg is not the ssh link). The interface is resolved by the MAC of
  a PHYSICAL NIC (one with a `device` link), so a VLAN twin sharing the MAC is never taken for it.
- **HARD trap, the vlan kind (supervisor 23.10.2026): the Aquantia `atlantic` driver RESETS the rig
  link for ~8 s** (`link change old 10000 new 0`, carrier lost) the FIRST time a VLAN enters its HW
  filter (`8021q: adding VLAN 0 to HW filter`): NDI, PTP and the ssh session on a production box drop.
  So setup creates the VLAN connection ONLY when absent, prints a loud `WARNING ... ~8 s` first,
  creates it DOWN (`connection.autoconnect no`, so no autoconnect races a second activation), brings it
  up exactly once (no `ifname`: the device does not exist before that activation), sets autoconnect
  yes, then waits for the reset to COME AND GO: `carrier_changes` of the rig NIC read before the up must
  rise by 2+ (down + up) with carrier and the default route back (atlantic reports the drop up to ~1 s
  late and NetworkManager holds the route a moment longer, so the first read can look healthy);
  bounded by `STRIH_VBAN_LEG_LINK_WAIT_S` (30 s, WARN), a NIC whose counter never moves within
  `STRIH_VBAN_LEG_RESET_SEEN_S` (10 s) with its link up gets one NOTE. A failed first up is NEVER armed
  (autoconnect stays off: NetworkManager would activate it later, mid-setup) and fails by name; an
  unreadable active-connection list fails by name, never read as "not active". It NEVER deletes, re-creates, brings down or up again an
  existing VLAN profile: a refused reapply FAILS by name, an inactive existing VLAN profile FAILS before
  anything is modified ("up it in a maintenance window": merely arming its autoconnect makes
  NetworkManager activate it at once, the unannounced reset), an identity change (`vlan.parent`, `vlan.id`, the interface name) is
  refused untouched, and a second ACTIVE VLAN profile is only named. The ACTIVE profile is always the
  kept one, whatever its name. Verify is read-only and never touches the link.
- **Verify** (`strih_vban_leg_grade`, item 9, after the role branch, every role): `(vban-leg)`
  interface (the MAC's NIC / the VLAN on the rig NIC exists), profile (every property, one profile),
  routes (exactly the /32, no default or main-table route through the leg, the rule, the table-70
  route), arp, filter (the live table = the file, unit enabled + active), then over 3 s
  (`STRIH_VBAN_LEG_WAIT_S`) the accept counter MUST grow ("is the console sending stream ... to
  <addr>:<port>?") and the off-leg counter must NOT; no sender = one NOTE, ping only. Run it as root
  (nft).
- **setup** (`strih_vban_leg_install`, step 13 after the role branch): filter, sysctl, then the
  profile, so the leg never holds its address unfiltered; then the live read-back (address, routes).
  An absent NIC fails by its MAC with nothing changed; an uncabled one is a WARN.
- **Tests:** `tests/python/test_vban_leg_1439.py` with the fakes of `vban_leg_fakes_1439.py`
  (nmcli keeps saved vs APPLIED profiles; `ip` derives from the applied one; `nft -f` lists the loaded
  file in the nft 1.0.9 shape, pinned byte for byte to a netns render and to the live strih-snv
  table). The fixtures under `tests/fixtures/vban_leg_1439/` are a throwaway-netns render and the two
  live tables read on 23.10.2026.
- **Live state when codified (23.10.2026):** both boxes match the profile; their tables and sysctls are
  NOT persistent until setup-strih runs (no `/etc/nftables.d`, no drop-in); stream-snv's live table
  lacks the off-leg counter, so verify FAILs `(vban-leg) filter` there until then. On stream-snv the
  run touches no NM state; on strih-snv neither (the VLAN exists): no link reset on either.

## A leg moves from a second NIC to a VLAN: the kind transition (issue 1495, stream-snv 9.11.2026)

Owner 9.11.2026: "stream nb sa ma prerobit na jeden ethernet" (after the USB-C NIC dropped off the bus on
8.11, ~58 min without program audio). stream-snv's leg became `vlan:70` on the onboard r8169 rig NIC
(`enp56s0.70`), the switch port (foh2_video ether4) carrying VLAN 89 untagged + 70 tagged, admit-all (set by
the supervisor). The scan of a vlan leg lists only `vlan` profiles, so the old ETHERNET `vban-dante70` on the
USB NIC stayed invisible; the lib now retires it (`_strih_vban_leg_nic_legs` / `_retire_nic_legs`):
- ONLY after the VLAN came up and read back (`_strih_vban_leg_live_problems` clean) is the old profile
  deleted, then the VLAN is read back again (one `device reapply` restores a routing rule the old profile's
  deactivation took with it; still wrong = rc 1). The seconds between the read-back and the delete are the
  only time two interfaces carry the address.
- A VLAN that does not come up leaves the old leg untouched (program audio keeps flowing).
- The old leg is never unfiltered: BEFORE the main table moves to the VLAN, `_strih_vban_leg_retiring_filter`
  loads the same ruleset rendered for the old NIC as its own live table `inet vban_dante70_retiring` (only
  while an ACTIVE NIC leg carries the address, `_strih_vban_leg_carrying_nic_leg`: 0 found / 1 none / 2
  unreadable, and unreadable refuses the step with nothing changed); it is deleted once the old leg is
  retired. On a failure path it stays until the next good run (known limit: it is live only, so a reboot in
  between leaves the old leg unfiltered; the failure message says to re-run setup before any reboot, and
  verify's leftover row FAILs that box).
- verify's leftover row on a VLAN leg also FAILs a default route through a retired NIC (the drop-in's NIC
  below); another interface's default route (a venue WiFi) is never this row's.
- A VLAN created THIS run that does not read back is DELETED again (`_strih_vban_leg_rollback_new_vlan`), but
  only on a vlan leg and only while an ACTIVE NIC leg still carries the address: ONE interface on the address
  again, setup fails by name, the next run creates the VLAN anew. With no such NIC leg (the 8.11 shape: the USB
  NIC gone, its profile inactive) the VLAN stays, it is the only leg. A `mac:` leg is never rolled back.
- **The retired NIC is LINK-DOWN and unmanaged, never parked under a profile** (`scripts/lib/strih-vban-leg-move.sh`,
  live 9.11.2026 19:00Z: the first cut parked it under `vban-dante70-retired` with no address, an ACTIVE profile kept
  the link admin UP on the switch (VLAN 70 untagged), mbc kept its ARP entry for .204 = the old MAC and sent the
  Dante stream there for ~65 min of silent program; fixed by hand with `nmcli device disconnect` + `ip link set down`).
  Retirement now: `nmcli device disconnect <nic>` (blocks its autoconnect) BEFORE the profile delete, then
  `_strih_vban_leg_retire_down`: a NetworkManager drop-in `/etc/NetworkManager/conf.d/90-vban-dante70-retired.conf`
  (`[device-vban-dante70-retired]`, `match-device=interface-name:<nic>;mac:<mac>`, `managed=0`; entries are added,
  never dropped), `nmcli general reload conf` + `nmcli device set <nic> managed no`, `ip link set dev <nic> down`.
  - Why durable: NetworkManager.conf(5) `managed` in a `[device-*]` section (on 1.46+, above udev rules): an
    unmanaged device is never activated, not at an NM restart, not at boot, where the kernel creates every
    interface DOWN; with no NM device there is no automatic DHCP profile either, so no parking profile is needed.
    Known limit: anything outside NetworkManager that ups it (a hand `ip link set up`, a networkd config) does;
    verify catches it. NOT read on a box yet (the manpage only): after the first setup run on stream-snv, restart
    NetworkManager and then reboot, and read `nmcli -g GENERAL.STATE device show <nic>` = `unmanaged` and IFF_UP
    clear in `/sys/class/net/<nic>/flags` after each (or verify item 9's leftover row).
  - A `mac:` leg back on a retired NIC (the rollback to the USB NIC) takes its entries out of the drop-in first
    (`_strih_vban_leg_unretire`: rewrite or remove, `general reload conf`, `device set <nic> managed yes`); else
    NetworkManager refuses its activation as strictly unmanaged. Handed back, NetworkManager may bring its
    automatic DHCP profile up on the port for a moment; the `mac:` apply then adopts that profile as the leg's
    (the mac kind's adopt rule), so it converges in the same run.
  - A failed link-down fails the step only after the leg is restored (the retiring filter deleted, the shared
    rule reapplied, the announce sent): the old profile is already gone at that point.
  - Never the rig NIC: refused by name AND by MAC (a VLAN shares its parent's MAC).
  - Every run (`_strih_vban_leg_retired_upkeep`, a vlan leg): a 9.11 `vban-dante70-retired` profile is deleted
    (device disconnected first) and its NIC retired down; a retired NIC whose link is up again is taken down.
  - verify `(vban-leg) leftover` FAILs a retired NIC (the drop-in's, or a parking profile's) whose link is admin UP
    (sysfs `flags` IFF_UP; `up` / `unreadable` FAIL), a parking profile left, and a default route through it; the
    OK row names `the retired NIC <nic> unmanaged + link down`. An unplugged retired NIC is not graded.
- **The leg address is announced after a change** (`_strih_vban_leg_announce`): iputils
  `arping -q -U -c 2 -I <leg> <addr>` (unsolicited ARP requests, source = target = the leg address, bounded by
  `timeout 10`) once the changed leg READ BACK (created, brought up or reapplied this run), and once after a
  retirement (also after the per-run cleanup of a 9.11 parking profile / a retired NIC that came up again; that
  cleanup is NOT a leg change: it never touches the leg address, so it restarts no hub). Why: the leg runs `ipv4.dad-timeout 0`, so NetworkManager announces nothing, and the kernel's
  `arp_notify` fires at NETDEV_UP, before NM adds the address. Never on the rig NIC or STRIH_IP. No arping =
  `iputils-arping` installed (not on stream-snv on 9.11.2026); a non-iputils arping (Habets', other flags) or a
  failed send = a WARN (a neighbour then waits for its ARP entry to expire). An unchanged leg announces nothing.
  `arping -U` exits 0 after sending, 2 on a down interface (checked in a netns on dev1).
- A profile whose name nmcli cannot read fails the scan (rc 1), never "not ours".
- A `vban-dante70` ethernet profile bound to the rig NIC is never touched (a WARN; verify FAILs it).
- verify item 9 `(vban-leg) leftover`: the leg address on any other interface, and on a vlan leg any
  ethernet `vban-dante70` profile left, FAIL.
- The first-VLAN warning names the atlantic reset as one driver's behaviour; r8169 showed none (the wait
  ends with the "no reset on this NIC" NOTE after `STRIH_VBAN_LEG_RESET_SEEN_S`).
- Tests: `tests/python/test_vban_leg_nic_to_vlan_1495.py` + `test_vban_leg_move_1495.py` (the retired NIC's link,
  the announce, the hub restart; the fakes model the sysfs link flags, NM's activation bringing a link up,
  `device disconnect` / `device set managed`, an iputils `arping`, `pgrep`). The `mac:` tests of `test_vban_leg_1439.py` run on
  a copy of the facts with stream-snv in its pre-1495 shape (`vban_leg_fakes_1439.pre_1495_boxes`).

## The Dante variant of the leg (issue 1485, strih-snv; stream-snv since issue 1495)

Owner 2.11.2026: each application is its own Dante device; PP got no Dante then. Since issue 1536
(18.11.2026, PP's new switch + dsg) every OBS box declares its program device: strih-snv (+ the hub's),
stream-snv, strih-pp, stream-pp (issue 1570: strih-snv-obs, stream-snv-obs, strih-pp-obs, stream-pp-obs; `name=arc:cmc:flows`, space-joined; issue
1519 dropped the `rxfirst-rxlast` part). The loader refuses malformed ports, a port used twice, an ARC port
outside dstack's slots 4440-4471, and a leg VBAN sender on a Dante box. A box with
`none` renders byte-identically to the section above (pinned). `scripts/lib/strih-dante-leg.sh`.

- **A Dante box WITHOUT a leg (issue 1536, dstack 18.11.2026: written for PP's flat 10.77.8.0/23 before its
  new switch arrived the same day; no deployed box has this shape now, it stays the generic case):** `STRIH_DANTE_DEVICES` with `STRIH_PROGRAM_VBAN_LEG=none` loads. The devices run on the rig
  NIC (`_strih_dante_input_iface` -> `strih_lx_rig_nic`), and NOTHING of this section applies there: dstack's
  dante-leg.nft must never load on the shared LAN NIC (it would cut the box's LAN), so
  `strih_dante_leg_declared` is false without a leg, `strih_vban_leg_install` SKIPs and verify item 9's leg
  grade is one NOTE. A leg filter left from an earlier leg keeps today's behaviour (not removed by the SKIP).
  Moving to the VLAN later = only the leg facts (`vlan:<id>` + the /24 address). Tests:
  `tests/python/test_strih_dante_legless_1536.py`.
- **PP on its new switch (issue 1536, 18.11.2026): VLAN 70 legs, SNV's shape.** strih-pp `vlan:70`
  (`enp5s0f1.70`), stream-pp (`rig0.70`: its USB RTL8156 `enx6c1ff7618e74` is renamed
  rig0 by the issue-1502 fact `STRIH_NIC_RENAME`, a 15-character name has no room for `.70`), one `<role>-obs`
  device each (the program from dsg, the SoundGrid<->Dante bridge), the terms 1 / 12.041666, no TX; strih-pp's
  hub also carries its own device `strih-pp-intercom=4442:8802:4457` (dstack slot 2, never SNV's slot 1;
  intercom#32, its TOML is the intercom project's), so item 16's `(intercom-dante)` rows run there. `STRIH_DANTE_GM=10.77.7.200` ("dante-ptp" on VLAN 70); the PP switch also copies its
  PTP reaches the untagged LAN only through the router's igmp-proxy, and the switch drops the 224.0.1.129 membership
  260 s after each join (dstack #487, 28.11.2026: a re-join every ~271 s, ~205/day). So dsync binds the Dante VLAN
  (`--interface <rig NIC>.70`, `strih_dantesync_rig_nic`) wherever `STRIH_DANTE_GM_ADDR` is in the leg's /24.
  SNV (GM on the LAN, `STRIH_DANTE_GM_ADDR=none`) keeps the rig NIC. Tests:
  `tests/python/test_pp_dante_leg_1536.py`; the VBAN-shape tests run the PP boxes in their pre-1536 rollback
  shape (`vban_leg_fakes_1439.PP_PRE_1536`, `pp_pre_1536_boxes_dir`).

- **The address:** a real `/24` with `ipv4.route-table=70`: NetworkManager puts the connected route in table
  70, so only sockets bound to the leg's address reach it (`from <subnet> lookup 70`), and main stays free of
  10.77.7.0/24. A plain /24 in main would pull the dantesync NTP replies to mbc and fohabl (source = the rig
  address) onto the leg, into the output drop. The explicit `ipv4.routes` goes.
- **SNV: a STATIC address in the OS (issue 1584, owner 9.12.2026, comment 7561943431; PP stays DHCP).** The fact's
  third form `static:<A.B.C.D>/24` (the loader: a Dante leg of an `snv` box only, ASCII digits, no leading zero, a
  host of its /24, never the rig address `STRIH_IP` nor a host of its /24; a bare address stays refused, so a grep
  tells the two forms apart). `strih_vban_leg_addr_norm`
  turns it into the bare address for every leg reader, so the leg takes the static branch of the profile:
  `ipv4.method manual`, exactly `<addr>/24`, the rule `from <addr> table 70`, route-table 70, metric 900,
  never-default, no routes / DNS, dad-timeout 0, IPv6 off; verify item 9 grades that address (a DHCP leg or another
  address FAILs). dsync's VLAN bind and the program-vban hint read the /24 / the address. The SNV facts stay on
  `dhcp:` until each PC's renumber window flips its one line; the flip is a profile change = a reapply = the hub
  restart + the OBS-restart WARNING below. Tests: `tests/python/test_dante_leg_static_1584.py`.
- **The address is a DHCP lease, never a fixed one (issue 1553, owner HARD rule 30.11.2026, comments 7288560339 /
  7288585461: every PC's Dante leg is DHCP).** The fact `STRIH_PROGRAM_VBAN_LEG_ADDR` of a Dante box is
  `dhcp:10.77.7.0/24` (the subnet, never a host; the loader refuses a static address there, and `dhcp:` on a
  VBAN-only leg, whose console unicasts to a fixed /32). The profile: `ipv4.method auto`, no `ipv4.addresses`,
  `ipv4.dhcp-client-id mac`, the rule `priority 100 from 10.77.7.0/24 table 70`; route-table 70, metric 900,
  never-default, no auto routes / DNS, dad-timeout 0, IPv6 off unchanged. verify item 9 FAILs `manual` or a
  static address (the profile row) and wants exactly one /24 lease in the subnet (the routes row names it). Every
  consumer reads the lease or the subnet, never a fact host: the gratuitous ARP (no lease = a NOTE), the wsdd
  row, the leftover row (any address of the subnet elsewhere), dsync's VLAN bind (the subnet vs the GM), the
  program-vban hint (STRIH_IP). No lease = setup's read-back fails by name (`is the audio VLAN's DHCP server
  answering?`). Tests: `tests/python/test_dante_leg_dhcp_1553.py`; the fake DHCP server of
  `vban_leg_fakes_1439.py` gives a Dante leg 10.77.7.115/24 unless the test's `dhcp` state names another lease
  (`""` = no answer), and `dhcp_after {dev: N}` = the first N address reads find no lease yet.
  - **The lease wait (review round 1):** `connection up` / `device reapply` return before the DHCP answer, so
    both read-backs (after the apply, after a NIC-leg retirement) first run `_strih_vban_leg_await_lease`
    (`strih-dante-leg.sh`, bounded by `STRIH_VBAN_LEG_LEASE_WAIT_S`, 30 s; a test that wants no lease sets it
    to 1 or 2). A test without it would read every healthy first migration as "no lease".
  - **The address can change.** The first reapply moves the leg from its old fixed .202 / .204 to a lease
    (another address); a later lease may differ too (`dhcp-client-id mac`: a new NIC = a new client). The
    reapply is a leg change, so `strih_vban_leg_after_change` restarts a running hub and WARNs to restart OBS
    (the Dante devices stall on an address change, section below). Nothing keys on the address: Dante
    discovers by mDNS.
  - **The whole subnet belongs to the leg:** the leftover row FAILs any 10.77.7.x address on another
    interface of a DHCP-leg box.
  - **The NIC-switch program** (`strih_nic_rename_switch_program`) announces the address `NEW.VLAN_ID` holds
    after the switch, read live; its LEG_ADDR argument is only named in the log.
  - **A VBAN-rollback test shape** (no Dante devices) must set `STRIH_PROGRAM_VBAN_LEG_ADDR` back to a /32
    (the loader refuses `dhcp:` there), next to `STRIH_DANTE_DEVICES=none`.
- **Applied live** by `connection modify` + `device reapply`, like every profile change: no VLAN create, no
  link change, a refused reapply fails by name (`test_the_live_32_moves_to_the_24_by_reapply_...`).
- **The filter = dstack's GENERIC Dante-leg filter, a pinned artifact (issue 1519, dstack #264, the owner's
  decision relayed 13.11.2026: "Dante works on switch-on, one identical filter on every PC").**
  `scripts/lib/strih-dante-leg-filter.sh`. Every dstack device binds fixed ports from its slot (dstack >=
  0.6.117: slot k receives on 29800+64k..+31, sends from the next 32), so the file names no device.
  - **A test fixture never types the leg-filter tag** (the strih-snv deploy tests' file:// mirror read a literal v0.6.119 and broke CI at the v0.6.129 bump, run 43584925476): it reads `DSTACK_LEG_FILTER_TAG` from the pin.
  - **The pin** `scripts/dstack-leg-filter.pin`: the tag (v0.6.299, issue 1618, dstack#609: UDP out only to Dante ports, our answers and DHCP; v0.6.141, issue 1531: + the query-only cap of 10/s before the 50/s mDNS out limit, dstack#288 step 2; v0.6.129 issue 1524 added the 50/s), its COMMIT (c764708e for v0.6.299; read
    `refs/tags/<tag>^{}`: the bare ref is the annotated TAG object, not a commit), the sha256 of `tools/linux/dante-leg.nft` and
    `tools/linux/dante-leg-notrack.nft`. `strih_dante_leg_filter_ensure ROOT` fetches both by the exact tag
    (raw.githubusercontent) into `<tree>/dstack-release/<tag>/` (git-ignored), proves each against the pin,
    no fallback; a `file://` base is copied (tests, a local mirror). The strih deploy fills it in its staged
    tree on dev1 (`strih-snv-deploy.sh`, rsync-protected like the other release caches), so the box needs no
    network.
  - **setup step 13** (`strih_dante_leg_filter_apply`, from `_strih_vban_leg_filter_apply` on a Dante box):
    both files to `/etc/dstack/` (0644, read back against the pin), ONE oneshot `dstack-dante-leg-filter.service`
    (before network-pre) loading them in dstack's order (`nft -D dante_leg=<leg> -f dante-leg.nft`, then the
    notrack file), the live tables read back against a render of the same files in a throwaway network
    namespace (`unshare -n`, as root; `nft list` normalized: trimmed, counters dropped). THEN our old
    `inet vban_dante70` table, its unit and its file go (`_strih_dante_leg_old_table_remove`; a failed
    generic load leaves ours, the leg is never unfiltered). Then avahi's `deny-interfaces=<leg>` in
    `/etc/avahi/avahi-daemon.conf` `[server]` (an active list is extended, else one line after the header).
  - **avahi is never restarted by setup** (the NDI announcement): the deny takes effect at avahi's next start
    (the supervisor restarts avahi-daemon with OBS stopped, or the box reboots). The old table's avahi uid drop
    went with the table; deny-interfaces replaces it, and until avahi restarts it still announces on the leg,
    so verify's `(dante-leg) avahi` row FAILs that state (review round 1).
  - **Stateful, but conntrack only on the leg:** dante-leg.nft uses `ct state established,related`; the
    notrack file's raw chains (priority -300) mark every packet NOT on the leg untracked, so the NDI / JPEG XS
    on the rig NIC never enter conntrack. Load the notrack file only on a box with no NAT and no other
    stateful firewall (both SNV boxes checked 13.11.2026: no docker / libvirt / firewalld / ufw rules, no
    masquerade; nf_conntrack was not even loaded). Setup re-checks it every run
    (`strih_dante_leg_nat_problems`: a masquerade / snat / dnat outside dstack's tables, ufw ENABLED=yes in
    /etc/ufw/ufw.conf -- ufw.service reads active even when disabled -- or an active firewalld) and then
    changes nothing; verify item 9's `(dante-leg) nat` row FAILs it.
  - **What it admits on the leg:** Dante's ports + the flow range 29800-31879 (incl. PTP 319/320, 4321,
    4440-4486, 5353, 8700-8708, 8800-8831, 14336-14591), the multicast groups, mDNS answers to the ephemeral
    ports, DHCP answers, icmp/igmp, ssh + the MCP agent (22, 8092: issue 1517 covered), established
    replies; everything else dropped. Out: established, udp/icmp/igmp, tcp to 22/8092.
  - **VBAN on the Dante leg is retired:** a drop in any nft table is final, so no VBAN accept of ours could
    pass; the loader refuses a leg VBAN sender on a Dante box (strih-snv measured 0 packets from 10.77.7.30
    on its leg).
  - **verify item 9** (`strih_dante_leg_filter_grade`, called by `strih_vban_leg_grade` after the rp_filter
    row, which then returns: no VBAN counter rows on a Dante leg): `(dante-leg) files` (the two installed
    files = the pin), `(dante-leg) filter` (both live tables = the netns render of the installed files, the
    unit = its render, enabled + active; run as root; an empty render never passes), `(dante-leg) avahi` (the
    deny; FAIL while avahi runs from before the file), `(dante-leg) nat`, `(dante-leg) old table` (FAIL on a
    live `vban_dante70`, its unit enabled, or either file left).
  - **A box that drops its Dante devices** (a VBAN rollback) loads the issue-1439 table again and removes
    a leftover generic filter (`strih_dante_leg_filter_remove`: unit, both tables, both files).
  - **The issue-1495 retiring filter** (an old NIC leg during a NIC-to-VLAN move) renders the plain
    ping-only table: the generic table is keyed on ONE leg name.
  - **Tests:** `tests/python/test_dante_leg_generic_filter_1519.py`. The fake nft of
    `vban_leg_fakes_1439.py` loads `-D dante_leg=<iface>` from the real nft 1.0.9 netns render
    `tests/fixtures/dstack_leg_1519/netns-render-zzleg0.70.txt` (made with `sudo -n unshare -n` on dev1,
    leg `zzleg0.70`, substituted per test); a fake `unshare -n` gives the fake nft an empty netns; a unit
    listed in the state's `unit_files` runs its ExecStart lines through the fake nft. Bump the pin: the
    tag, the commit, both sha256, re-render the fixture the same way.
- **History (issues 1485-1517, replaced by issue 1519):** the per-box stateless `inet vban_dante70` rules:
  the devices' ports + the RX range, the peers' slot ranges by SOURCE port to the ephemeral range (issue
  1508), the TX ephemeral keepalive rule (issue 1513), ssh/MCP from the /24 (issue 1517), the PTP group rule
  behind `strih_dante_ptp_leg_open`, the avahi uid drop. "No conntrack, its hooks would see every NDI
  packet" is answered by the notrack file.
- **PTP in process (ROZHODNUTÉ 6628785864, owner 4.11.2026):** the dstack devices follow Dante PTP themselves
  (dsync's follower in dstack v0.6.23: UDP 319 + 320 on INADDR_ANY, joined to 224.0.1.129 on the leg, receive
  only). dstack's generic filter admits 319/320 on the leg. The dsync service stays the only writer
  of the system clock. Linux's default `IP_MULTICAST_ALL` also hands the group to dsync's own
  INADDR_ANY:319 sockets; by its config its gm_allowlist keeps it on video-clock.lan (NOT measured with the
  audio grandmaster's packets arriving: read dsync's `/status` grandmaster after the first deploy; the clock
  watchdog pages a foreign one). Who may bind 319: `.claude/rules/strih-dante-input.md`.
- **Nothing but Dante on a Dante leg (issue 1507, dstack two-networks):** the /24 profile declares
  `ipv4.route-metric 900`, and the install purges `wsdd` (gvfsd starts it in a desktop session; it bound UDP
  3702 on 10.77.7.204 on stream-snv) after an `apt-get -s` read that refuses any other removal. Both land at
  the next setup run (a profile change is a reapply: never live under a running stream-obs).
- **`rp_filter=2` on the leg:** an inbound multicast's reverse lookup has no `from` match and resolves
  through the rig NIC.
- **Address conflict detection is off on the leg (`ipv4.dad-timeout 0`, issue 1495, live 9.11.2026):** the
  NIC-to-VLAN handover brings the VLAN up while the old NIC leg still holds the SAME address on the same
  L2, and NetworkManager's ACD refused it ("IP address 10.77.7.204 cannot be configured because it is
  already in use in the network by host 00:E0:4C:68:01:85"). The fake nmcli models that refusal.
- **A leg profile change is a `device reapply`, and a RUNNING dstack device does not survive it**
  (strih-snv, 9.11.2026 19:04): the reapply briefly takes the address away, the hub's `strih-snv-intercom`
  then logged `info packet could not be sent: No such device (os error 19)` every 0.25 s and its
  subscriptions stayed `pending` until `systemctl restart intercom-hub` (OBS's `strih-obs` was restarted
  by the deploy anyway). So the leg lib records every change it makes (create, up, reapply, the transition's
  retirement) in `STRIH_VBAN_LEG_CHANGED`, and setup step 13 runs `strih_vban_leg_after_change` right after
  `strih_vban_leg_install` (also when the install failed after touching the leg): a RUNNING `intercom-hub` is
  `systemctl try-restart`ed (never a start), the crash-loop probe runs (a loop fails setup by name), the running
  install is recorded (`strih_intercom_hub_record_loaded`, so the post-16i restart fires again only for a later
  hub file change), one line names the reason. Here, not after 16i: a later step that fails would leave the hub
  stalled. A running OBS on a Dante-program box gets one WARNING naming its device and
  `systemctl --user restart strih-obs.service` (never restarted by setup; the genlock deploy stops OBS before
  setup, so a deploy never prints it). An unchanged leg restarts nothing.
- **Unproven until the first live run:** `man nm-settings-nmcli` says `ipv4.route-table` affects device-routes
  too, but the fake NetworkManager assumes it, so the
  first reapply on strih-snv is the proof: `ip route show table 70` carries the /24, main does not, and the
  address reads `noprefixroute`. The change is a brief gap in .202, so run it with OBS stopped; the hub's VBAN
  can lose packets.
- **Known limit, unmeasured:** libndi sends its own mDNS from every interface; with 5353 open it can reach
  the audio VLAN from the leg address (read with tcpdump on the leg). Its NDI TCP stays dropped.

- **The phones' ICE candidates on a box with a leg (issue 1499, then issue 1487).** Issue 1499 pinned
  Janus to the LAN address with a managed `ice_enforce_list` block (`scripts/janus_ice_cfg.py`,
  `(janus-ice)` row in item 9). Intercom v1.9.43 removed Janus; the phones now join the hub's own WebRTC
  leg, which advertises only the host candidates of its own config (`webrtc_leg`, the intercom project's
  TOML), never the leg VLAN. The tool, its lib and the row are gone; setup step 14 deletes the old
  janus.jcfg (`scripts/lib/strih-janus-remove.sh`).

## Verify

- The Rust authority, its unit tests, the bench and the parity gates below live in obs since issue 1505
  (`obs:tests/vendored`); run them there. The unit tests + the bench run in the debug profile like CI,
  where an unsigned underflow panics; an `-O` build wraps it silently (round 3 shipped two GREEN
  commits that only passed under `-O`). Where the C header wraps, the Rust twin uses `wrapping_sub`,
  and test arrivals are monotonic like the real receive thread.
- `obs:tests/vendored/tests/vban_receive_timeline_parity_1439.rs` (the C-vs-Rust trace, bit-for-bit doubles under
  `-ffp-contract=off`), `obs:tests/vendored/tests/vban_receive_wiring_1439.rs` (the ASRC lift, the source wiring and the workflow pins; split
  out in review round 1, both share `obs:tests/vendored/tests/support/vban_c_1439.rs`) and `obs:tests/vendored/tests/vban_source_loss_1439.rs`
  (the SHIPPED `vban-source.c` lifted into a C driver with libobs stubs: loss = silence, contiguous
  stamps, the status line's fields).
- The plugin sources: `gcc -std=gnu11 -fsyntax-only -Wall -Wextra -Wformat=2 -Werror` with a generated
  `plugin-macros.generated.h` + a two-define `obsconfig.h` (the pacing rule's recipe).
- ROZHODNUTÉ 6352253147: `obs:tests/vendored/tests/support/vban_conceal.rs` (the math), `obs:tests/vendored/tests/vban_conceal_parity_1439.rs`,
  `obs:tests/vendored/tests/vban_source_reorder_1439.rs` and `obs:tests/vendored/tests/vban_source_conceal_1439.rs` (the shipped source through the lift driver, whose `out`
  line carries each output's `mid=` and `last=` sample and `logs=`, the plugin's log lines written
  before it, atomic: both threads log). The real-thread driver with a reorder and
  short losses in it runs clean under ThreadSanitizer.
- The mutation pass of the reorder + concealment change (29 hand mutants on a scratch copy, the
  decisions edited identically in C and Rust; the store's insert-at-front mutant came from the
  review): 28 killed. The survivor -- not updating `tail[]` after a
  concealed slot -- is equivalent for every packet of 2+ frames (such a slot ends on the repeat
  itself unless it fades toward the packet that ends the run); kept for 1-frame packets.
- `pytest tests/python/test_stream_role_vban_1439.py` (facts, seed, port, hub removal, item 9/16).

## Traps met building it

- **Rendering a log line in a pytest from the shipped C format string** (the continuity gate's
  `_c_format`): substitute `" PRIu64 "` / `" PRId64 "` on the WHOLE source before searching the
  head and the closing `",` -- a format that ENDS in `PRIu64,` (the per-source `#800` line) needs its
  own `"\s*PRI[ud]64\s*,` -> `d",` rule, or the search runs on into the next call. A head must not
  end in a quote that the substitution removes (`received=%"` becomes `received=%d`).
- **A log read against `wc -l` marks splits on `\n` only.** `str.splitlines()` also splits on `\f`,
  a lone `\r`, `\x1c`-`\x1e`, `\x85`, ` /9` and moves every later index.
- A C driver that `#include`s the shipped `.c` must stub `bmemdup` too (libobs `bstrdup` is an inline
  over it), and generate `plugin-macros.generated.h` from the `.h.in`.
- The lift harness's log lines carry the `[obs-vban] ` macro prefix: match it.
- A 32+ character spelled-out character set (`ABC...xyz0123456789._-`) is blocked as a secret at
  `git add`: build it from `string.ascii_letters + string.digits` (python) or short bash locals.
- Parity coverage: random event scripts that re-anchor too often never reach a valid fit; a
  boundary-hit counter test (17 counters, every one >= 1) keeps the gate from going blind.
- The source driver (`obs:tests/vendored/tests/support/vban_source_driver_1439.c`) is baked into the Rust test binary at
  COMPILE time (`include_str!`): after editing it, recompile the test binary, or the old driver runs.
  The shipped `vban-source.c` and the header are read at RUN time, so a RED can be checked against
  the committed twins with `git stash push -- <twin files>`, the same compiled binary, `git stash pop`.
- Driver tokens (review round 5): `NU:NOW:VALUE` a packet, `NU:NOW:VALUE:FRAMES` one of another size,
  `stall` = the worker takes no look before the next packet (every slot it owes goes out at that
  arrival), `port=` / `name=` / `host=` / `buffer=` an update, `thread` (2nd argument) the real thread
  on the real clock. Simulated time wakes the worker ONLY at its own scheduled times or on the idle
  signal, like the shipped thread: a driver that ran the worker at every arrival would hand stored
  packets "on arrival" and hide a regression.
- Never `println!` a bench `Run` with `--nocapture`: its Debug prints every emitted record (MBs per
  run). For numbers, copy `src/vban_receive_timeline*.rs` to a scratch dir, append a test that prints
  the compact fields, and run that copy.
- In the obs repo, `rustfmt tests/vendored/tests/support/vban_receive_timeline.rs` formats every `#[path]` child too (the bench, its `wake`
  child, the tests, the worker model).

## Router entry (moved from CLAUDE.md, issue 1552)

- obs-vban RECEIVE side + the stream role's program audio (issue 1439, design 6338127636: the console's VBAN straight into the OBS obs-vban SOURCE, no hub, no PipeWire; the receive timeline -- anchor = the earliest arrival of the first second - length + the fixed Receive Buffer R (default 40 ms, read at create/update only, lifted to one packet + 10 ms with one warning), then the latency HELD: nothing emitted for the anchor's first second (the hold, so libobs never sees a stamp step, ROZHODNUTÉ 6345255813) and the stretch's first output (always an in-time packet: nothing is filled before it) preceded by a LEAD-IN of silence from the worker's now + the 2 ms margin to its stamp (past 2 s off its previous end libobs places a chunk at its arrival, under 2 s a cleared source at its stamp: on its stamp either way), a 64 s least-squares fit of the sender's clock, late outliers not folded, only the RATE followed (<= 5 ppm/step, +-500 ppm), a phase term only outside a +-R/4 dead band (ROZHODNUTÉ 6343922049), stamps never jump, the genlock ASRC on the stamp basis; a lost packet = one slot, CONCEALED when its run is at most 3 slots between two received packets (the previous packet, raised-cosine crossfaded in from the last sample and out to the next packet, decided at the deadline from what is stored then, `vban-conceal.h`, ROZHODNUTÉ 6352253147 b) else silence, a REORDERED packet whose slot is still ahead is stored and played in it (a 64-index arrival mask, never folded, the store kept in slot order), a loss counted and logged by the worker when its slot goes out (`reordered=` / `concealed=` on the status line, ROZHODNUTÉ 6352253147 a); the source emits on its own clock by every slot's DEADLINE (stamp - 2 ms), never on a packet's arrival (ROZHODNUTÉ 6347872706: a playout worker thread per source on the fitted sender-rate line; the deadline is the DECISION point -- a stored packet goes out at the worker's next look, <= 5 ms after it arrived, a missing slot's silence at its deadline, review round 5 -- spawned at the end of update(), stopped + joined at its start and in destroy before the timeline is read or freed, update() under its own mutex, Linux timer slack 1 ns, the lock held only for a decision and a copy, `emit_late_ms=` + `emit_missed=` (slots handed after their stamp, verify item 9 FAILs) on the status line; one shared worker model for the unit Rig and the bench, a bench of a LATE worker), so a late packet = LOST (dropped, its slot already out as silence, the line never moves) and every loss / hiccup holds the realized latency, with or without an encoder, the mix buffering never grows; R per box from the facts (stream-snv 80 ms: mbc's gaps reached 52 ms under production load; stream-pp 40 ms); one counted re-anchor (then the hold) per starve (no packet in time for 1 s on our clock: outage / pause / delay step) / backward / >2 s index jump / format (a varying packet size is not supported: its line names the change, once per status period) / R / fit event; `fit=frozen` when nothing folds for 3 s; the bench replays the worker at its deadlines into a libobs model (both timestamp domains, the 2 s reset, the clear of a stopped source, the no-encoder buffering growth) and grades the realized latency; pure `vban-receive-timeline.h` <-> `obs:tests/vendored/tests/support/vban_receive_timeline.rs` + the parity gate + the two-clock bench + the shipped-`vban-source.c` lift; the `obs-vban receive:` 10 s status line; the Linux strih bundle stages `obs-vban.so`; the facts STRIH_PROGRAM_VBAN_* + STRIH_PROGRAM_AUDIO_INPUT (stream-pp `Zvuk z mixu`, stream-snv `mbc`: mbc.lan's 24-bit 239-frame `stream` to UDP 6980, issue 1462); `scripts/program_audio_vban.py` switches that input keeping the operator's mixer state; setup step 13 moves a stream-role hub aside, verify items 9 / 16 / 34; ROZHODNUTÉ 6359382787: the full-path E2E's BLOCKING program-audio continuity gate `scripts/lib/program-audio-continuity.sh` over the pure `scripts/program_audio_continuity.py` -- the obs-vban status deltas, a buffering-guard line, the ASRC jumps over the recording window read from the stream OBS log between two line marks, a concealed slot is a LOST slot, UNKNOWN fails, the report renders it via `scripts/e2e_report_program_audio.py`) -> `.claude/rules/obs-vban-receive.md` (auto-loads on its `paths:`)
- The Dante variant of the audio-VLAN leg (issue 1485, strih-snv + stream-snv; issue 1495: a `mac:` leg moving to `vlan:` is retired only after the VLAN reads back, filtered meanwhile, fact `STRIH_DANTE_DEVICES`: a real /24 whose connected route stays in table 70, loose rp_filter, applied by reapply with no link change; issue 1519: the filter is dstack's GENERIC pinned dante-leg.nft + its notrack companion (scripts/dstack-leg-filter.pin, fetched by tag, one oneshot, our vban_dante70 table removed after it reads back, avahi deny-interfaces, no leg VBAN, devices `name=arc:cmc:flows` with no RX range) → `.claude/rules/obs-vban-receive.md` (auto-loads on its `paths:`)
- The VBAN-only leg on the console's audio VLAN (ROZHODNUTÉ 6360417876, issue 1439: fact `STRIH_PROGRAM_VBAN_LEG` = `mac:<MAC>` a second NIC (stream-snv) | `vlan:<id>` a tagged VLAN on the rig NIC (strih-snv) | none; a /32 + one policy route for ping replies, the `vban_dante70` nft table (only the sender's VBAN + ping in, echo replies out) by its own oneshot, the slash-form ARP sysctls; the atlantic link-reset trap: a VLAN is created only when absent, never re-created or bounced; setup-strih step 13 / verify-strih item 9 after the role branch) -> `.claude/rules/obs-vban-receive.md` (auto-loads on its `paths:`)
