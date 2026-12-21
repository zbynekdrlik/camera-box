---
paths:
  - "vendor/distroav/src/jxs-source.cpp"
  - "vendor/distroav/src/jxs-source-decide.h"
  - "tests/distroav_jxs_source_1387.rs"
  - "tests/jxs_strih_build_1387.rs"
  - "vendor/distroav/src/jxs-output.cpp"
  - "vendor/distroav/src/jxs-output-decide.h"
  - "vendor/distroav/src/genlock-emit-timecode.h"
  - "tests/distroav_jxs_output_1387.rs"
  - "vendor/distroav/src/jxs-state-table.h"
  - "vendor/obs-studio/frontend/widgets/GenlockJxs*"
  - "vendor/obs-studio/frontend/components/SourceTreeItem.*"
  - "tests/genlock_jxs_state_parity_1387.rs"
  - "tests/genlock_jxs_indicator_1387.rs"
  - "scripts/lib/strih-jxs-verify.sh"
  - "tests/python/test_strih_jxs_verify_1387.py"
  - "scripts/lib/cambox-jxs-target.sh"
  - "scripts/lib/strih-jxs-provision.sh"
  - "scripts/obs_jxs_inputs.py"
  - "tests/python/test_cambox_jxs_target_1387.py"
  - "tests/python/test_cambox_jxs_jumbo_1543.py"
  - "tests/python/test_jxs_receiver_rmem_1543.py"
  - "tests/python/test_strih_jxs_provision_1387.py"
  - "scripts/lib/event-jxs-facet.sh"
  - "tests/python/test_event_assert_jxs_1387.py"
  - "tests/python/test_cambox_preview_cap_1387.py"
  - "tests/python/test_obs_jxs_inputs_1387.py"
  - "scripts/lib/jxs-mapping-enforce.sh"
  - "tests/distroav_jxs_pick_1387.rs"
  - "tests/python/test_jxs_camera_pick_1387.py"
  - "scripts/lib/program-inputs.sh"
  - "tests/python/test_program_inputs_1387.py"
  - "scripts/jxs_link_continuity.py"
  - "scripts/lib/jxs-link-continuity.sh"
  - "scripts/e2e_report_jxs_link.py"
  - "tests/python/test_jxs_link_continuity_1387.py"
  - "tests/python/test_jxs_link_continuity_e2e_1387.py"
  - "tests/python/test_e2e_report_jxs_link_1387.py"
  - "tests/python/jxs_link_fakes_1387.py"
  - "scripts/vstack-release.pin"
---

# The cambox JPEG XS link (issue 1387, slices 1, 1b, 2 + 3, and the in-OBS indicator)

A higher-quality camera picture than NDI's SpeedHQ, BESIDE NDI (never instead of it, owner
decision 6488036928). Slice 1 = the cambox sender + a receive/measure tool; slice 2 = the strih OBS
source `camera_box_jxs_source` (section "Slice 2" below); slice 3 = the strih PROGRAM to stream-snv
through the DistroAV output `camera_box_jxs_output` (section "Slice 3" below). imag stays on NDI.

## The owner's binding choices (do not re-open them)

- Codec: JPEG XS, SVT-JPEG-XS, ~4 bpp (~500 Mb/s at 1080p60), latency profile, decomp_v 2
  (measured on the N100: comments 6489509200, 6489539657; approved 6489868243).
- Transport (6489239017): our own UDP, 16-byte header, NO RTP, no retransmission, no jitter
  buffer, each slice on the wire the moment it is encoded, at line rate, UDP GSO. Pacing at
  500 Mb/s measured ~24.5 ms vs 15.6 ms at line rate: never pace a CAMBOX (1 GbE into the strih's
  10 GbE, no port steps the burst down). The ONE exception is a link that steps DOWN on the way:
  the strih program output (10 GbE) to stream-snv (1 GbE) loses slices at line rate, so it paces.
  **Since 29.10.2026 (owner, ROZHODNUTÉ 6509641172 + 6510039271) the pace is AUTOMATIC, from the
  receiver's link speed, never a hand-set number** (section "The automatic pace" below): a
  receiver as fast as the sender (a cambox to strih) keeps line rate, so the owner's camera choice
  holds by construction; `CAMERA_BOX_JXS_PACE_MBPS` / `jxs_pace_mbps` > 0 is only an override.
- No hardware change: the camboxes stay on 1 GbE.
- **30 fps, the strih grid** (owner decision 29.10.2026, slice 1b): only the frames on the strih
  30 fps grid go over JPEG XS; NDI stays at 60 fps, unchanged. The encode budget is 33.3 ms.
- **bpp is automatic** (owner decision 6495938345: the highest quality the box encodes in time
  AND the strih takes, low overhead): `CAMERA_BOX_JXS_BPP_MIN` / `_MAX` (default 4..=8, ~500 Mb/s
  at 30 fps = the owner's 1 GbE budget); `CAMERA_BOX_JXS_BPP` set alone pins a fixed bpp (auto
  off). See "The automatic bpp" below.

## Where things are

- **The crates (issue 1487).** The modules of this rule live in `vstack:jxs/link` (crate `camera-box-jxs`), the
  shared `affinity`, `irq_offload`, `genlock_grid` and the `CAM<N>` parser in `vstack:rig/core` (crate `rig-core`).
  The FFI crates depend on those two, never on `camera-box`, so the OBS build needs no appliance code
  (`cargo tree -p jxs-recv-ffi` shows no camera-box). `vstack:cambox/src/lib.rs` re-exports every module at its old path.
  These crates' unit tests run in vstack's CI, never here (`.claude/rules/vstack-pin.md`). The `jxs`
  feature is forwarded by the root.
  A crate that logs for the camera-box binary must be named in `vstack:cambox/src/log_filter.rs`: a target is a module
  path, so a crate left out is filtered out silently, WARNs included (`vstack:cambox/tests/log_filter_1487.rs`).
- **Wire format: `vstack:jxs/link/src/jxs_link.rs` module doc is THE definition.** 16 bytes LE: magic `0x4A`,
  version 1, camera id (`CAM<N>`), timecode (56 bits, 100 ns since the epoch, the SAME genlock
  timecode the NDI frame carries), slice index (0 = the picture header packet), slice count, byte
  offset in the slice (u16), slice length (u16). Datagrams <= 1472 bytes (no IP fragmentation; 8972 behind the jumbo permission, issue 1543).
  A 1080p frame = 69 packets (`packets_per_frame`: header + one per 16-line slice); the
  encoder's `slice_height` is set to the SAME 16 (`svt_jpegxs_sys::SLICE_HEIGHT_LINES`, pinned
  equal by `vstack:cambox/tests/jxs_loopback_1387.rs`).
- **Codec: `vstack:jxs/sys`** (crate `svt-jpegxs-sys`). `build.rs` builds `vstack:vendor/svt-jpeg-xs` (pinned
  commit in its `CAMERA-BOX-VENDOR.md`) with cmake, static, Release, no LTO, no -march=native,
  output in `OUT_DIR`. `csrc/jxs_shim.c` includes the real headers and exposes scalars only, so
  Rust never re-declares an SVT struct. `Encoder::encode_frame` returns after the frame's last
  packet (one frame in flight: the tests and the probe); the sender uses the pipelined session
  (`session.rs`, below).
- **Sender: `vstack:jxs/link/src/jxs_send.rs` + `vstack:jxs/link/src/jxs_send/handoff.rs` (slice 1b).**
  - `JxsSender::start_from_env` reads `CAMERA_BOX_JXS_TARGET`; unset = `None`, nothing exists.
    **A target that cannot connect yet is retried, never given up (1.11.2026 SNV event):** the
    camboxes booted before their network, the socket's `connect` failed with `Network is
    unreachable` and the link stayed off for good, every strih camera black on JPEG XS while NDI
    recovered. Now the cambox entry (`start_retrying` -> `JxsLink`) tries once at start as before;
    on a failure other than `Unsupported` (IPv6, `connect_error_retries`) a `jxs-connect` thread
    tries again every `CONNECT_RETRY` (1 s). That thread pins itself OFF the capture core first
    (`pin_off_capture_core`: vcapture.service starts the process on core 3, and the encoder
    threads it spawns on connect start from its mask), logs a WARN on the first failure, each other
    error text once (at most 8, `RetryLog`) and `still retrying (N tries, no connect yet)` every 600
    tries (10 min), and an INFO `connected after N tries` before the usual "link ON" line. Until then
    `JxsLink::offer` skips the frame (one channel read, never a wait); NDI and the capture never
    wait for it. The C ABI and the tests keep the one-try `start*` calls.
    The bpp mode comes from `parse_bpp_mode` (`CAMERA_BOX_JXS_BPP` = fixed, a whole number
    1..=12, a refused value keeps a FIXED 4; else auto between `_MIN`/`_MAX`, each refused bound
    keeps its default, a floor above the ceiling keeps 4..=8; every refusal WARNs). 12 is the most
    a 16-line 1080p slice fits in the 16-bit slice length. `CAMERA_BOX_JXS_FIFO_PRIO`
    (`parse_fifo_prio`, 1..=89, unset/0/off = SCHED_OTHER) is the opt-in encoder SCHED_FIFO.
  - **Which frames:** `jxs_link::on_jxs_grid(timecode, emit_fps)` floors the frame's genlock
    timecode on the per-second emit grid (`genlock_grid::per_second_floor`) and keeps it only when
    that stamp is also a point of the 30 fps grid: the EVEN 60 fps slots (`floor(2j/60 s)` ==
    `floor(j/30 s)`, the same integer). Never a frame counter: a dropped capture costs only its own
    frame and a second boundary never shifts the parity. Genlock off (emit 0) floors on an assumed
    60 fps grid; an emit rate at or below 30 sends every frame.
  - **A skipped 30 fps slot is filled (`jxs_link::jxs_fill_slot`, the 1.11.2026 night soak).** A
    camera slower than the grid skips one 60 fps slot per edge crossing (cam2: `src_ppm` -420, a
    crossing about every 40 s, an EVEN skip about every 80 s; also a hidden drop or a busy-dropped
    even frame), and NDI gets one starvation
    repeat of the CURRENT frame on it. The hand-off sees only the current frame, so a skipped EVEN
    slot left the link without a frame and strih repeated the previous one (`stamp_gap` +
    `late_holds` on `JXS camN src`, one repeated frame on the program; 6 copies in 22 soak windows).
    Now the odd-slot frame right after such a hole is sent stamped on it, like the NDI repeat, but
    only when the last frame the hand-off TOOK (`Stats::last_taken_100ns`) is the 30 fps point
    right before the hole: a start, a longer hole, a re-latch or a clock step back never fills (a
    forward step of about two emit slots that lands on an odd slot right after a taken even frame
    does fill, exactly as the NDI gap fill does). The filled frame reaches strih ~16.7 ms later
    against its stamp than a normal one (inside the 100 ms grid age). `slot_fills=` on the 5 s
    line counts the fills that were taken. `handoff_age` is sampled against the frame's OWN stamp,
    so a fill keeps the documented `handoff_age - capture_age` split. A busy-dropped even frame
    whose fill also finds no picture adds 2 to `dropped_busy` for one missing 30 fps point (the auto
    bpp reacts to any drop in a second, so only the line's count changes).
    Known limits: a two-slot hole that ends on an EVEN frame (slots 4 and 5 skipped, frame 6: a
    hidden drop plus a crossing) leaves slot 4 unfilled (filling it would need a second conversion
    and a second picture from one capture); a clock step back of about one slot right after a fill
    can offer the hole's slot again, which goes out as a duplicate stamp the receiver drops
    (benign, very rare).
  - **Hand-off BEFORE the NDI send:** main.rs calls `jxs.offer(&JxsFrame { .., timecode_100ns:
    capture_timecode_100ns, emit_fps: send_fps })` right after the timecode is fixed
    (`note_emitted_stamp_100ns`) and BEFORE the #1242 stagger sleep and every `emit_one`
    (`vstack:cambox/tests/jxs_wiring_1387.rs` pins the order; slice 1 had it after the send, a deliberate
    change). The capture thread converts the YUYV frame straight into one of `FRAMES_IN_FLIGHT`
    (2) reusable planar `Picture`s (AVX2, no separate copy) and queues it; with both in use the
    frame is `dropped_busy`. Never blocks. Its cost lands inside the stagger offset (the sleep
    shrinks by it), so the NDI send time of every camera but CAM1 (offset 0) is unchanged; CAM1's
    NDI send moves by the conversion (~0.25 ms on dev1, more on the N150).
  - **Burn mode: JPEG XS carries the BURNED frame (issue 1387 slice 1a).** In the E2E's probe
    build with `CAMERA_BOX_BURN_RUN_ID` the NDI sender lives on the `cam1-burn` thread; the link
    moves there with it (`let burn_jxs_link = jxs_sender.take();`, probe-only), so the capture
    loop's raw offer finds `None`. The capture thread stamps the CURRENT frame's job with a
    `probe::burn_jxs::BurnJxsOffer` (the production offer's timecode, `send_fps` and raw capture
    instant) right before `emit_one(capture_timecode_100ns)`; a starvation repeat's job carries
    none (NDI-only, as in production). The burn thread runs `burn_then_offer_jxs`: the QR into the
    job's buffer, then `offer` of that same buffer, then the NDI send. Production (no burn) is
    byte-identical. Pinned by `vstack:cambox/tests/jxs_burn_1387.rs` (the burned QR decodes from the picture
    the real decoder rebuilds over loopback) and the main.rs anchors in
    `vstack:cambox/tests/jxs_wiring_1387.rs`. In burn mode the hand-off runs after the #1242 stagger sleep, the
    ring and the QR draw, so `handoff_age_ms` / `capture_age_ms` read that much later than in
    production; the timecode and the 30 fps choice are the same.
  - **AVX2 conversion** (`jxs_link::planar`): four 32-byte loads per 64 pixels, `packus` of the
    low bytes (Y) and the high bytes (chroma), split once more into U and V, `permute4x64(0,2,1,3)`
    restoring the lane order; the scalar loop does the tail; runtime-detected
    (`is_x86_feature_detected!`, std caches it). Bit-exact with the scalar one over every byte
    value on every YUYV position, every tail, padded strides, a guard byte past each plane.
  - **Two threads** pinned to the encoder's EXPLICIT core set: the off-capture cores of the #1198
    split (`affinity::off_capture_split`; a cambox: [0, 1], capture 3 and its IRQ core 2 never),
    or `CAMERA_BOX_JXS_CORES` (a cpulist) when it lies inside them (else WARN and the default).
    One slice-pack thread per core, 1..=4 (`slice_threads_for`). `jxs-feed` opens the encoder (its
    threads inherit the set) and submits each picture at once; `jxs-send` reads each frame's
    packets as they come out and sends every slice with GSO, then returns the picture.
  - **The pipelined session** (`vstack:jxs/sys/src/session.rs`, `open_pipelined`): `EncoderInput::submit`
    moves a picture INTO the session (the library reads its planes, writes its bitstream);
    `EncoderOutput::recv_frame` returns it after its last packet. The library allows it: a 10-deep
    input FIFO, the final stage re-orders output by frame number. `abandon` closes after a codec
    error and returns every held picture; the feeder re-opens and resubmits that frame once.
    `EncoderOutput` is `Send` but NOT `Sync` (a compile-time proof in session.rs): only one
    thread reads packets and may close the handle. `MAX_IN_FLIGHT` (8) stays below the library's
    10-deep input FIFO (const-asserted): `submit` holds the session lock across the BLOCKING
    `send_picture`, so a full FIFO would deadlock against `recv_frame`.
    **`threads_num` 0 meant ONE slice-pack thread**
    (latency profile: `pack_stage_threads_num = MAX(1, threads_num - 2)`): slice 1 packed all 68
    slices of a frame serially, the 16.9 ms live encode. `with_slice_threads(n)` sets n + 2.
  - The status line every 5 s: `jxs send: fps= bpp= auto= bpp_reason= frames= slices= bytes=
    dropped_busy= in_flight=max/cap convert_ms_avg/max= handoff_age_ms_avg/min/max=
    capture_age_ms_avg/min/max= first_slice_ms_avg/max= encode_ms_avg/max= send_errors=
    encode_errors= report_age_s= reports= pace_mbps= wire_ms_avg/max= pace_src= rx_link_mbps=
    tx_link_mbps= path= cong_pct= queue_ms= fec_sent= fec_repaired= slot_fills= (issue 1387)`
    (`pace_mbps` 0 = line rate; `wire_ms` = a whole frame's first send -> its last send returned,
    see "Send pacing"; the rest: "The automatic pace", "Early congestion control", "FEC").
  - **`handoff_age_ms` / `capture_age_ms`** (coordinator request 29.10, the cam5 sawtooth: the
    receiver's first arrival after the timecode wandered 21-39 ms, ~+3.5 ms per 5 s then a reset,
    while the capture phase tracker was locked at +18 ppm): the wall clock (`CLOCK_REALTIME`, the
    dantesync-disciplined clock the genlock timecode is stamped on, read with
    `jxs_recv::realtime_100ns`) minus the frame's TIMECODE / minus its RAW capture instant
    (`JxsFrame::capture_realtime_100ns` = `genlock_stamp::capture_realtime_100ns(V4L2 stamp,
    offset)`, built in the hand-off literal; NOT main.rs's `capture_realtime_100ns` variable,
    which is the phase tracker's SLOT MIDDLE while `phase_lock=stamp`; 0 = unknown = no capture
    sample), at the moment the capture thread hands a grid frame to `JxsHandoff::offer` (a
    busy-dropped one too), avg/min/max per window, `-/-/-` with none. The timecode is the
    emit-grid boundary AT OR BEFORE the stamp instant (`genlock_emit_timecode_100ns` floors), so
    `handoff_age - capture_age` = the raw capture's phase against its stamped slot (0..16.7 ms at
    60 fps; a little outside it near an edge under the tracker's 500 us hysteresis), and
    `capture_age` alone = capture -> hand-off (V4L2 queue residence, the emit gate). An 18 ms
    sawtooth in `handoff_age` with a flat `capture_age` is the slot phase sliding; one in
    `capture_age` sits in the queue/gate; both flat = after the hand-off (encode, send, network,
    receiver). Pure stat `jxs_link::HandoffAge` + `handoff_age_100ns`; the capture thread only
    `try_lock`s the one `Mutex<[HandoffAge; 2]>` (a sample is skipped, never waited for; no
    allocation).
  - `bpp` = the bpp of the session whose
    frames went out last; `bpp_reason` the last change's reason (`-` = none yet);
    `report_age_s` seconds since the last receiver report (`-` = never one: the auto bpp holds).
    `in_flight` counts a frame from its submit to its last packet; `first_slice_ms` = the converted
    frame queued -> its first packet sent; `encode_ms` = submit -> last packet SENT, so it
    INCLUDES a send that blocks on a full socket/qdisc (the 29.10 8 bpp "55.8 ms" was that, not
    the codec: see "Encoder cost" below).
  - **Wedge alarm:** the status line lives on `jxs-send`, the thread a hung `get_packet` would
    stop. So `jxs-send` stamps a progress clock every loop turn and every packet, and `jxs-feed`
    checks it every 500 ms: a frame in flight with no packet for 2 s (`encoder_wedged`,
    `WEDGE_MS`) logs ONE `CRITICAL jxs send: encoder wedged -- N frame(s) in flight, no packet for
    X ms` line (and one when packets flow again). Alert-only, never an exit: NDI is untouched.
    Dropping the hand-off waits at most 2 s for its threads, then leaves them detached.
  - **`SO_MARK 0x1387` (`JXS_SOCKET_MARK`, issue 1387, the egress-pacing exemption):** the cambox
    egress pacing (issue 1242) caps every flow at 400 Mb/s in an `fq`. That capped this link too (live
    29.10: a 23 ms slice spread at 4 bpp, 33 ms at 6 bpp, a 162 ms backlog at 8 bpp). The pacing's
    root is now a `prio` whose `fw` filter on this mark sends the flow to an unpaced class at line
    rate (`.claude/rules/cambox-egress-pacing.md`). The mark is set in `JxsSocket::connect`, so it
    exists only while the link is on. It needs CAP_NET_ADMIN or CAP_NET_RAW (vcapture.service
    runs as root); a refused mark logs one WARN with the errno, and the "link ON" line reads
    `egress mark NONE: paced with NDI`. The unit test reads the capability from `CapEff`, and an
    unprivileged run must see EPERM (proof the setsockopt was attempted).
  - `UDP_SEGMENT` (GSO) is a socket option: one `send` per slice (up to 40 datagrams per send).
    A GSO send that fails with EIO (no checksum offload) or EINVAL switches the socket to one send
    per datagram for good (and clears the option), logged once. IPv4 only: the 1472-byte datagram
    is the IPv4 budget of a 1500 MTU (an IPv6 target is refused at start). `encode_errors=` counts
    frames not encoded or not sent whole; a geometry the encoder refuses at a bpp is logged once
    and never re-opened per frame at that bpp (another bpp tries it again); the packet thread is
    told only when a step was pending (it cancels the step, no back-off), else the feeder's
    ERROR line is the whole report.
- **Send pacing (`vstack:jxs/link/src/jxs_link/pace.rs` pure schedule, `vstack:jxs/link/src/jxs_send/pacing.rs` clock;
  slice-3 live finding, comment 6507194583).** `SenderOptions::pace_mbps` (0 = line rate,
  today's behaviour), else 100..=100000 Mb/s (`check_pace_mbps`).
  - **Why app-level:** `SO_MAX_PACING_RATE` is enforced only by the `fq` qdisc (and TCP's own
    pacing, which UDP lacks); strih-snv's root qdisc is `fq_codel`, which ignores it. `SO_TXTIME`
    needs an `etf` qdisc. So `JxsSocket::send_slice_paced` asks the schedule for each send's
    departure and waits for it with an absolute `clock_nanosleep(CLOCK_MONOTONIC)`, on the
    `jxs-send` thread only. The encoder never waits (its packets are already coded into the
    frame's own bitstream), nor does the caller (`offer` / `cbjxs_send_frame` copy and return; a
    pace too low for the frame rate shows as `dropped_busy`). The thread's timer slack goes to
    1 ns while it paces (`PR_SET_TIMERSLACK`; the default 50 us is a quarter of one send).
  - **The schedule (`PaceSchedule`):** counted in WIRE bytes, each datagram's payload + 66
    (UDP/IPv4/Ethernet/FCS/preamble/IFG), so `pace_mbps` compares with the port speed. Exact:
    `anchor + ceil(bits x 1000 / mbps)`, nothing rounded per send, so no drift over a frame or
    a day. A send ready later than due keeps at most HALF a burst of its lateness as credit (a
    50 us late wake catches up fully, pinned by `a_thread_that_wakes_late_every_time_keeps_the_rate`);
    more than half a burst moves the schedule later; more than one burst (`tolerance_ns`) = the
    link was idle and the schedule restarts at that instant.
  - **Bounded bursts:** while pacing one GSO send carries at most `PACE_BURST_SEGMENTS` (16)
    datagrams (24608 wire bytes, ~0.22 ms at 900 Mb/s); a longer slice is split into such
    groups (`send_ranges`). With the credit, at most 1.5 groups (~37 KB) ever reach the switch
    faster than the pace (`after_a_late_send_at_most_half_a_burst_follows_back_to_back`; review
    round 1: a full-tolerance credit let two whole groups go back to back). Line rate keeps the
    40-datagram sends.
  - **Budget:** a 1080p frame at 900 Mb/s takes 9.8 ms at 4 bpp, 19.7 at 8, 29.4 at 12 (pinned
    by `a_frame_at_900_mbps_finishes_within_the_30_fps_budget_up_to_12_bpp`), under 33.3 ms.
  - **The status line's `encode_ms` includes the paced wire time** (it always included the
    send), but the AUTO BPP does not see it: `send_slice_paced` reports the time the schedule held
    the sends back (`SliceSent::paced_ns`) and the controller gets `pace::codec_ms` = encode minus
    that. Otherwise the climb rule (p99 < 60 % of 33.3 ms, judged at the level BELOW the step)
    would cap the bpp by the pace: at 800 Mb/s 7 bpp alone is ~19 ms of wire (review round 1). A
    pace too slow for the frames backs them up into `dropped_busy`, which steps the bpp down on its
    own. `wire_ms_avg/max` = first send -> last send returned per whole frame (`wire_frames`
    divides); at line rate it is the encoder's slice span, not the wire. Known limit: when frame
    N+1 is submitted while the sending thread still paces frame N (libobs catching up after a
    lag, or ~12 bpp at 900 Mb/s), N's tail lands in N+1's `encode_ms` but not in its paced wait,
    so the auto bpp sees that one frame as slower than its codec; rare at the default 8 bpp max.
  - Settings: the cambox `CAMERA_BOX_JXS_PACE_MBPS`, the C ABI's `cbjxs_send_config.pace_mbps`,
    the strih output's `jxs_pace_mbps`: **0 (the default everywhere) = automatic** (below), a
    value 100..=100000 = that rate, fixed (a refused env value WARNs and keeps automatic). The
    "link ON" line names it (`send paced automatically (90% of the receiver's link ...)` / `send
    paced at 800 Mb/s of wire, at most 16 datagrams per send`).
- **The automatic pace (`vstack:jxs/link/src/jxs_link/pace_auto.rs` pure, `vstack:jxs/link/src/jxs_send/pace_control.rs` on the
  packet thread; owner 29.10.2026: "nesmie to stáť na sieťovom tuningu", "aby zmeny co urobis pre
  snv fungovali aj v pp ak tam maju ine sietovky").**
  - **Where the speeds come from (`vstack:jxs/link/src/jxs_link/link_speed.rs`).** The RECEIVER names the
    interface each datagram arrives on (`IP_PKTINFO` on its socket -> `ipi_ifindex` ->
    `if_indextoname`) and reads `/sys/class/net/<if>/speed` once per report; `-1` / `EINVAL` (down,
    Wi-Fi, a tunnel, loopback) = unknown, and a virtual device (VLAN, bond, bridge, macvlan) with
    no speed of its own takes the slowest known `lower_*` device (depth <= 4, a loop ends unknown).
    It sends the speed in report v2 (`link_mbps`, 0 = unknown). The SENDER reads its own the same
    way from the interface that holds its connected socket's local address (`getifaddrs`), re-read
    once a second.
  - **The decision (`pace_auto::decide`), in order:** an explicit setting wins; a receiver link
    SLOWER than the sender's own (or the own unknown) = pace at 90 % of it (`LINK_PACE_PERCENT`;
    1 GbE -> 900, the rate the 29.10.2026 23:35 live run carried at 8 bpp with 0 lost slices over
    112 windows; 2.5 GbE -> 2250); as fast or faster = line rate; no receiver link yet (no report,
    or a version-1 receiver) = the SAFE START, the frame spread: the frame's own wire bits over half
    the frame interval (~579 Mb/s at 4 bpp 1080p30, FEC included; from the frame, never a guessed
    link), never
    above the own link (then line rate). Then the congestion factor (below), never on a fixed pace.
  - **Every change is ONE log line** `jxs send: pace A -> B Mb/s of wire (<source>; receiver link X
    Mb/s, own link Y Mb/s on <if>; ...)` and takes effect at the next frame boundary (a new
    `PaceSchedule`). The status lines carry `pace_src=` (`fixed` | `receiver-link` | `line-rate` |
    `start-spread` | `congestion`) `rx_link_mbps=` `tx_link_mbps=`.
  - A 1 GbE cambox paces its FIRST second at the frame spread (~579 Mb/s at 4 bpp), then the
    strih's first report (10 GbE) puts it at line rate. A v1 receiver (not upgraded) leaves the
    sender at the frame spread for good.
- **DSCP (issue 1387 item 4):** every JPEG XS datagram and every receiver report leaves with
  `IP_TOS` 0x88 = DSCP AF41 (34, `JXS_IP_TOS` / `JXS_DSCP`, RFC 4594 / RFC 8837 interactive video),
  set on both sockets beside `SO_MARK 0x1387`. Not EF: the voice class, which a strict-priority
  switch queue would serve at the cost of every other flow under 500 Mb/s of video. A marking only:
  a switch that trusts DSCP queues the link apart, one that does not ignores it (the MikroTik chain's
  trust is not configured by this repo). Read back on a box: `ss -tuie` does not show it; a capture
  (`tcpdump -v -c1 udp port 7100`) prints `tos 0x88`.
- **Receive: `vstack:jxs/link/src/jxs_recv.rs` + `vstack:jxs/link/src/jxs_link/assembler.rs`.** `recvmmsg` + `UDP_GRO` +
  `SO_TIMESTAMPNS` + `IP_PKTINFO` (the arriving interface, `last_ifindex`). The assembler hands each packet on as soon as everything before it in its
  frame is complete; it finalizes a frame (missing packets = lost) when the NEXT frame is complete
  or a third frame arrives. `DecodeSink` replaces a lost packet with the SAME index of the
  previous frame (JPEG XS slices are independently coded), so loss costs a stale stripe, never a
  stall. SVT's decoder init needs one WHOLE frame (the header packet alone is "too short"), so the
  decoder opens on the first complete frame. A timecode more than 50 ms behind the last finished
  frame is a clock step (the nightly dantesync date step is ~200 ms): the open frames are ended
  (missing packets as lost) and the stream starts over. One assembler = one sender: a datagram
  whose camera id differs from its frame's is refused, and the probe takes one camera
  (`--camera N`, else the first heard; the rest count as `foreign=`).
- **Never wait on the SVT decoder without a bound.** In packet mode the library answers a corrupt
  slice by emitting an (error) frame at once and returning OK; every further packet of that frame
  queues another one until its pools (3 decoder instances) run dry and `send_packet` blocks for
  good. The deterministic signal: before the last packet the library answers `Fed::NeedMore`,
  so `Fed::Taken` there means it gave the frame up; `DecodeSink` fails the frame on it at once,
  then also polls `poll_frame()` (anything out early = failed). A failed frame is never fed
  further, its packets are never a concealment source, and the decoder reopens from the next
  whole frame (a lost packet of that frame is concealed when the previous one is known). The last
  packet must answer `Fed::Taken` (`NeedMore` there = a corrupt frame), and `finish_frame` takes a
  timeout (200 ms, sleeping 100 us per look). Pinned by `a_garbled_slice_is_seen_before_the_frame_ends_and_never_blocks`
  (vstack:jxs/sys) and `a_garbled_slice_costs_that_frame_and_the_next_one_decodes` (loopback), both run on
  a thread with a deadline so a regression fails instead of wedging the suite.
- **A bpp change reopens the decoder at the changed picture header** (live 29.10.2026: every auto
  step 4 -> 5 cost an undecodable frame, `the frame ended before its last packet`, the receiver
  reported it as a loss about the new bpp and the controller stepped straight back, so auto bpp
  never climbed). A bpp change keeps the geometry and the packet count (69 at 1080p at EVERY
  bpp), so a count-only restart never fires. The header packet (index 0, 110 bytes) carries the
  codestream length `Lcod` (bytes 12..16: 172800 at 4 bpp, 216000 at 5, 345600 at 8 for
  320x1080); SVT's packet-mode decoder sizes its frame from the header it was opened with, so a
  frame of another size ends early (up) or waits past its end (down). `DecodeSink` keeps the
  LAST header packet that arrived (`last_header`) and compares every arriving one with it,
  whether a decoder is open or not (review round 1: checked only while open, a bpp change right
  after a frame the decoder gave up on went unseen, and a lost slice in the first new-bpp frame
  was concealed with an old-bpp slice: that frame DECODED from a mix of two bpps, a garbled
  picture reported as good). A changed header drops an open decoder AND the concealment source
  (the old bpp's slices have other sizes); the decoder opens from that whole frame, the same
  bounded path as the first frame (that one frame decodes after its last packet instead of
  slice by slice). `header_changes` counts every header change; `jxs-recv-probe` prints
  `decoder reopened at N new picture header(s) (a sender bpp change)` once per window.
  A slice lost in the FIRST frame at a new bpp has no concealment source: that frame is
  undecodable and reported (a real loss). A header packet lost in exactly that frame is concealed
  with the old header and the frame fails (counted); the next header resets.
  **"A steady stream never reopens" rests on a constant header per bpp:** the default rate
  control (1) codes every frame to exactly `Lcod`, so the header packet is byte-identical frame to
  frame (dumped from the real encoder, ramp content). A codec setting that let `Lcod` vary per
  frame would reopen EVERY frame (decode after the last packet, no concealment); the probe's
  reopen line would show it climbing with the frame count. Pinned by
  `a_bpp_change_mid_stream_decodes_every_frame_with_no_loss` (4 -> 5 -> 8 -> 6 -> 4, every frame
  decodes, 0 lost, 0 undecodable),
  `after_a_bpp_change_every_picture_is_its_own_and_a_loss_is_concealed_from_the_new_bpp` (one
  reopen, every picture its own, the hole in the 2nd new-bpp frame shows the 1st one's decode),
  `a_loss_in_the_first_frame_at_a_new_bpp_is_never_concealed_from_the_old_bpp` and
  `a_bpp_change_after_a_failed_frame_never_conceals_from_the_old_bpp`; mutating out the
  concealment reset or the decoder drop fails two of them each.
- **Every SVT init is serialized** (a mutex in the shim): the library fills its run-time CPU
  dispatch tables at the first init through a plain static flag, and two inits at once race on it
  (stdout `Error: ... Pointer "..." is set before!`, seen with parallel tests).
- `Yuv422Planes` fields are private and `Encoder::encode_frame` re-checks the planes against the
  opened geometry before the FFI call (the C side reads by that geometry). `Decoder::open`
  refuses a declared picture over 7680x4320 (the size comes from the network).
- **Probe: `jxs-recv-probe`** (`--features jxs`, CI uploads it in `probe-tools-linux-amd64`). Since
  slice 2 it is a thin caller of `jxs_recv::JxsReceiver` (below); its output lines are unchanged.

## Slice 2: the strih OBS source (design 6500573353)

### The one receive loop: `jxs_recv::JxsReceiver` (`vstack:jxs/link/src/jxs_recv/receiver.rs`, feature `jxs`)

- socket -> assembler -> `DecodeSink` -> decoded frames, the per-window statistics, and the receiver
  report sent once a second to the address the slices came from. `jxs-recv-probe` and the OBS source
  both run it, so the probe's numbers describe what OBS receives.
- `poll(timeout)` returns the next decoded frame, borrowed until the next call; a zero timeout
  still receives once. Frames queue up to `MAX_READY_FRAMES` (3); past that the OLDEST is dropped and
  counted (`dropped_unread`), so a slow caller gets the newest pictures. The socket is read only
  inside `poll`: between two polls the kernel buffer holds what arrives (the OBS source logs the
  granted size). A frame the decoder gave up on never reaches the caller: it is counted and reported
  to the sender as a loss.
- `set_max_bpp` changes only the report's cap. A reopen would drop the decoder AND restart the
  report `seq` at 0, which the sender's `AutoBpp` reads as reordered reports for up to
  `REORDER_WINDOW` of them (review round 1 of slice 2).
- `take_last_error` hands out the newest decoder error and the newest failed report send (`report
  to <addr>: ...`), each once; the probe prints it with its window line (`jxs recv: last error:`).
- The decoder callback writes into an `Arc<Mutex<Outbox>>` (uncontended, one thread) only so the
  receiver is `Send` (a compile-time assertion in receiver.rs): the OBS source may open it on one
  thread and poll on another.

### The C ABI: `vstack:jxs/recv-ffi` (`staticlib` + `rlib`)

- `include/camera_box_jxs.h` is written by hand. `tests/abi.rs` compiles it with `cc` and pins every
  struct size + field offset against the Rust `#[repr(C)]` twins, and pins that the header declares
  exactly the functions `vstack:cambox/src/lib.rs` exports (each `#[no_mangle]`).
- Calls: `cbjxs_open(port, camera, max_bpp, err, err_len)` (0.0.0.0; camera 0 = the first heard;
  max_bpp 0 = no limit, sent in every report), `cbjxs_next_frame(rx, timeout_ms, &frame)` (1 / 0 /
  -1 socket error / -2 NULL or a panic), `cbjxs_set_max_bpp` (the report's cap, no reopen),
  `cbjxs_set_late_ms` (ABI 4, live 31.10.2026: the bound past which a decoded frame counts as late
  in the report; the source sets `cb_jxs_late_ms(genlock latency)` = the latency, never under
  100 ms, at every open and on a latency change, no reopen -- a 1087 ms strih program input on
  stream-snv read 100 ms as late and stepped the program link down to 4-6 bpp),
  `cbjxs_recv_buffer_bytes`, `cbjxs_get_stats`, `cbjxs_take_error`, `cbjxs_local_port`,
  `cbjxs_abi_version` (`CBJXS_ABI_VERSION` 2 since slice 3's `cbjxs_frame.chroma`, 3 since
  `cbjxs_stats.link_mbps` + `fec_repaired`, 4 since `cbjxs_set_late_ms`; bump it on any struct
  or signature change), and
  `cbjxs_close`. The stats call is `cbjxs_get_stats`: C cannot have a function named like the
  `cbjxs_stats` typedef. The frame's planes stay valid until the next `next_frame` / `close`.
- No panic crosses into C (`catch_unwind`). A panic poisons the receiver: `-2` from then on, close it.
- **GOTCHA -- SVT's nasm objects carry no `.note.GNU-stack`.** A shared object linking them asks for
  an EXECUTABLE stack (`readelf -lW` GNU_STACK `RWE`), and glibc 2.41+ (the Ubuntu 26.04 strih box)
  refuses to dlopen that. The DistroAV link therefore carries `-z noexecstack`, plus
  `--exclude-libs` so no Rust or SVT symbol is exported from the plugin. `tests/abi.rs` links the
  static library into a `-z defs` shared object with those flags and asserts GNU_STACK `RW` and an
  `nm -D` export list of only the test's own symbol. The deployed `camera-box` BINARY links the same
  objects and also has an executable stack (an executable, so it still runs; a hardening follow-up).
- The static library's native libraries (`rustc --print native-static-libs`, measured 29.10.2026):
  `-lpthread -lm -ldl -lasound -lgcc_s -lutil -lrt -lc`. Since issue 1487 the archive no longer
  carries the camera-box crate, so `-lasound` is gone.

### The DistroAV source: `vendor/distroav/src/jxs-source.cpp`, kind `camera_box_jxs_source`

- A receiver thread (`jxs-source`) opens the FFI, polls it every 100 ms (`JXS_POLL_MS`) and hands each
  frame to `obs_source_output_video` as `VIDEO_FORMAT_I422`, BT.709 limited range, with
  `timestamp = timecode_100ns x 100` (`cb_jxs_timestamp_ns`): the stamp the NDI source hands over, so
  `genlock_is_wallclock_ts` engages the genlock FIFO and the per-second grid, and libobs writes the
  input's own `genlock-fifo audit '<name>'` line (the existing `jitter_audit` parser reads it, pinned).
- Settings: `jxs_port` (default 7000), `jxs_camera` (0 = the first heard), `jxs_max_bpp` (0 = no
  limit, max 12; a change only moves the report's cap), and the genlock whitelist keys of ndi-source
  that apply: `genlock_fifo` (default ON), `genlock_latency_ms_src` (3..2000, default 3). They reach
  libobs through the same runtime-resolved exports (`obs_source_set_genlock_fifo` / `_latency_ms`).
  None of the NDI-only forced keys (`ndi_sync`, `ndi_bw_mode`, ...) exist here.
- **No `genlock_burn` on this source** (review round 1): the burn sweeps (`obs_burn_filter.py`
  sweep-check / sweep-off, the EVENT contract, the leak guards) enumerate `ndi_source` inputs only,
  so a burn left on here would escape all of them and burn on the strih program. A measurement burn
  on the JPEG XS input needs the sweeps extended first.
- `obs_source_set_genlock_connected` follows the frames on EVERY path (no frame for 3 s = not
  connected, also while the port stays taken or the socket fails). The thread starts from `true`
  (libobs' default), so a source no sender has reached is pushed to "not connected" at once.
- `update()` runs on the GRAPHICS thread (an async video source, the issue-1320 lesson): it only
  stores the settings and bumps a generation counter; a changed port / camera reopens the receiver
  on its own thread, a changed max bpp goes into the next report (`cbjxs_set_max_bpp`). `destroy()` stops and joins the thread (at most one poll + one decode).
  A failed open (port taken) logs once and retries every second; a socket error reopens.
- Logs (`[distroav] ` prefixed):
  - `jxs-source '<name>': listening on UDP P (camera C, 0 = the first heard; max bpp M, 0 = no limit; receive buffer B bytes) -- JPEG XS on the genlock FIFO, the receiver report back to the sender (ABI 2) (issue 1387)`
    (B below ~4 MB on strih-snv = raise `net.core.rmem_max`: a 1080p frame is ~2 MB at 8 bpp)
  - every 5 s: `jxs-source '<name>': fps= frames= lost_slices= concealed= undecodable= reopens=
    decoder_reopens= bpp= reports= report_errors= dropped_unread= foreign= camera= link_mbps=
    fec_repaired= (issue 1387)` (`link_mbps` = the receiving interface's speed the report carries)
    (`bpp` = the window's payload bits per pixel, the bpp the camera sends; `reopens` = socket
    reopens; `decoder_reopens` = picture-header changes, one per sender bpp step)
  - `frames arriving` / `not connected -- no frame for 3 s (or none yet)`, `max bpp A -> B (0 = no
    limit), sent in the next report`, `cannot listen on UDP P: ...`, `receiver failed (rc): ... --
    reopening`, `last error: ...`.
  The marker `jxs-source '` is not a substring of any `genlock-` line (pinned: the parser reads None).
- **Built ONLY by the strih Linux variant** (`linux-genlock.yml` `linux-genlock-build-strih`): CMake
  option `CAMERA_BOX_JXS_SOURCE` (OFF by default) + `CAMERA_BOX_JXS_FFI_LIB` / `_INCLUDE` /
  `_NATIVE_LIBS`; the registration in `plugin-main.cpp` is under `#ifdef CAMERA_BOX_JXS_SOURCE`.
  Windows DistroAV, the imag full build and the compile-check compile it out: the receiver is
  Linux-only (`recvmmsg`, GRO), the Windows strih is retired, and those builds have no Rust. The job
  installs `nasm libclang-dev` + `dtolnay/rust-toolchain@stable`, runs
  `cargo rustc --locked --release -p jxs-recv-ffi --crate-type staticlib -- --print native-static-libs`
  in a clone of the pinned vstack tag, hands
  the list to CMake through `$GITHUB_ENV`, and refuses a `distroav.so` without `camera_box_jxs_source`
  or with GNU_STACK other than `RW`. A change to `scripts/vstack-release.pin` or `Cargo.toml` re-runs the strih build. vstack's CI lints and
  tests `jxs-recv-ffi`.
- `jxs_resolve` repeats ndi-source.cpp's `resolve_obs_export` (dlsym) on purpose: that one is
  `static` in ndi-source.cpp and carries the `_WIN32` branch (it sat under the windows-genlock*.yml
  pwsh anchors until issue 1505); sharing it would touch the Windows builds for a Linux-only source.
- Tests: `vstack:cambox/tests/jxs_receiver_1387.rs` (the receiver over real UDP), `vstack:jxs/recv-ffi/tests/{abi,loopback}.rs`
  (the ABI pins; the real encoder -> the C ABI, timecode + PSNR + the report reaching the sender),
  `tests/distroav_jxs_source_1387.rs` (the decide header's truth table compiled as shipped, a g++
  `-fsyntax-only -Werror` of the whole source against the vendored libobs headers + a stub
  `obsconfig.h`, the anchors), `tests/jxs_strih_build_1387.rs` (the CI wiring).

### Live acceptance (supervisor runbook; strih-snv, cam5, rig TEST mode)

1. CI green, then the FULL strih bundle deploy on strih-snv (`deploy-genlock-fleet.sh`, strih-snv
   arm). The OBS log must show `Plugin features registered: camera-box JPEG XS source (issue 1387)`.
   If OBS refuses to load `distroav.so` with `cannot enable executable stack`, the noexecstack link
   flag did not apply: stop and read the job's GNU_STACK check.
2. Stop any `jxs-recv-probe` still listening on the port (the source cannot bind a taken port; it
   logs `cannot listen on UDP 7000: ... Address already in use` and retries every second).
3. Add the source on strih-snv over OBS-WS (no auth on :4455), from dev1, with the repo's client
   (`obs_phase2._conn` + `_rpc`, so the production-scene guard applies). Put it in a NEW scene, never
   in an operator scene:
   ```python
   import sys; sys.path.insert(0, "scripts"); import obs_phase2 as o
   ws = o._conn("10.77.9.202")
   o._rpc(ws, "CreateScene", {"sceneName": "JXS cam5"})
   o._rpc(ws, "CreateInput", {"sceneName": "JXS cam5", "inputName": "JXS cam5 src",
          "inputKind": "camera_box_jxs_source",
          "inputSettings": {"jxs_port": 7000, "jxs_camera": 5, "jxs_max_bpp": 0,
                            "genlock_fifo": True, "genlock_latency_ms_src": 3}})
   o._rpc(ws, "GetInputSettings", {"inputName": "JXS cam5 src"})   # read the keys back (an input cannot share its scene's name: code 601)
   ```
   The OBS log shows the `listening on UDP 7000` line.
4. On cam5, the slice-1 runtime drop-in with `CAMERA_BOX_JXS_TARGET=10.77.9.202:7000` (rule section
   "Live acceptance" above, step 2) and the deploy's restart.
5. Program: in Studio Mode put `JXS cam5` on the preview, then cut it to the strih program (never
   the stream box, never `PRO`). The OBS log must show `frames arriving`.
6. Grade:
   - `jxs-source 'JXS cam5 src': fps=30.00` every 5 s, `lost_slices=0 undecodable=0 dropped_unread=0`;
   - `genlock-fifo audit 'JXS cam5 src'` clean for 10 min: no `underruns` / `relocks` / `late_holds` /
     `backward_steps` growth (`genlock-jitter-report` reads the log). The JPEG XS input is a 30 fps
     source on the 30 fps strih canvas, so it should take the N==1 pin-derived-depth path (unverified until this run)
     (`genlock-n1-pin-derived-depth.md`), not the N>=2 grid conveyor the 60 fps NDI camera inputs
     take: read `n1_grows=` and the depth it settles on;
   - the cambox's `jxs send: bpp A -> B` lines climb 4 -> 8 within ~1 min while the source reports
     (`reports=5` per window on the source, `report_age_s` < 3 on the sender), and the source's
     `bpp=` reads 8.00; then `jxs_max_bpp` 6 over WS must step the sender down to 6 (`receiver-cap`);
   - a strih screenshot (`GetSourceScreenshot` of `JXS cam5 src` and of `NDI cam5`, same moment, PNG)
     compared with the detail metric + a crop for the owner (the slice-0 comparison method).
7. Leave nothing behind unasked: the `JXS cam5` scene stays only if the owner wants it on the
   program; remove the cambox drop-in (step 4 of the slice-1 runbook) when the run is over.

### The measurement burn on a JPEG XS input (live 31.10.2026, design 6543355618)

The JPEG XS source carries `genlock_burn` like ndi-source (default off, applied live through the
runtime-resolved `obs_source_set_genlock_burn`; the QR burn filter reads the parent's flag). It is
safe only because the ONE burn enumeration `obs_burn_filter.BURN_INPUT_KINDS` lists
`camera_box_jxs_source` next to `ndi_source`: sweep-check / sweep-off, the EVENT contract and the
E2E restore see a JPEG XS burn. Never add a burn-carrying input kind without adding it to that set.
The soak measures the JPEG XS path by itself on a JPEG XS venue (the box facts, section "The E2E,
rig-mode TEST and the soak measure the JPEG XS path" below); `AV_SOAK_STRIH_INPUT_FMT` +
`STREAM_PROG_SOURCE` still override it (the restart matrix inherits both from its environment).

### Slice 2 known limits

- **Not proven before the strih build ran:** that DistroAV links with the static library on the
  ubuntu-26.04 runner (the native-library list there, `libclang-dev` for bindgen), that OBS loads the
  plugin, and the whole live acceptance above. The gate proves the decisions, the syntax against the
  vendored headers, the ABI, the static library's PIC + noexecstack link, and the FFI end to end.
- The source sets genlock "connected" from frames only; it has no sender-presence signal like NDI's
  connection count.
- One source = one camera = one UDP port. A second camera needs a second source on another port and
  that camera's `CAMERA_BOX_JXS_TARGET` pointing at it.

## Slice 3: the strih program -> stream over JPEG XS (design 6504997031)

The strih PROGRAM goes to stream-snv at JPEG XS quality; the stream box first received it BESIDE `NDI 2ME PGM` (owner decision 5:
NDI stays), superseded by the owner decision of 31.10.2026 ("One camera, one receive" below). One sender, one receiver: the cambox sender and the slice-2 source, nothing new on the
wire.

### The codec takes 4:2:0 and 4:4:4 (shared code, not a copy)

- `vstack:jxs/sys`: `ChromaFormat` (`Yuv420` / `Yuv422` / `Yuv444`); `Yuv422Planes` became `YuvPlanes`
  (`new` = 4:2:2, `with_chroma`). The shim's `cbjxs_enc_settings.chroma` (`CBJXS_CHROMA_*`, the
  shim's own codes, never the library's enum values) picks the SVT colour format; the encoder's
  chroma rows halve at 4:2:0; `cbjxs_chroma_of_format` maps a decoded stream's format, and the
  decoder opens 4:2:0 / 4:2:2 / 4:4:4 (anything else is refused). `EncoderSettings::with_chroma`;
  a geometry the sampling cannot take (odd height at 4:2:0) is refused before the library sees it.
- **The packet count does not change:** a 4:2:0 frame is the header + one packet per 16 LUMA lines
  too (69 at 1080p), measured with the real encoder (`a_420_or_444_picture_encodes_and_decodes_as_itself`,
  the 1080p loopback).
- The receiver's plane pool is chroma-aware (a 4:2:0 frame never lands in a pooled 4:2:2 buffer).

### The sender: a raw planar intake beside the YUYV one (`vstack:jxs/link/src/jxs_send/raw.rs` + `handoff.rs`)

- `JxsHandoff::offer_raw(&RawFrame)`: `RawLayout` I420 / I422 / I444 / NV12 (NV12 = 4:2:0 with U V
  interleaved, split on the copy). The caller's thread copies the planes into a free picture
  (`jxs_link::copy_plane` / `split_interleaved`, row padding dropped) and queues it. Never blocks:
  `Offered::Busy` (dropped_busy), `OffGrid` (the 30 fps grid of a faster caller), `Refused` (a
  geometry or stride that does not fit, `encode_errors`). The YUYV `offer` is unchanged.
- The feeder's sessions are keyed on (width, height, chroma): a new sampling opens a new session.
- `JxsSender::start_link(LinkConfig)`: a link with a given stream id, cores (empty = every online
  core, `affinity::online_cores`) and NO egress mark (`JxsSocket::connect_with(_, false)`: only a
  cambox has the issue-1242 egress pacing it exempts the flow from; the "link ON" line says
  `egress mark not used`).
- The status line gained `reports=` (receiver reports read in the window, at the end before
  `(issue 1387)`); the packet thread also publishes each finished window (`take_window`, once per
  window) for a caller with its own log.

### The C ABI: `vstack:jxs/send-ffi` (an rlib, carried INSIDE `libjxs_recv_ffi.a`)

- `include/camera_box_jxs_send.h` (by hand; `tests/abi.rs` pins every size, offset, constant and
  exported name): `cbjxs_send_open(cfg)` (target, cores, emit_fps, stream_id, bpp_min/max: 0 = the
  sender's 4 / 8, min == max = fixed; ABI 2: `pace_mbps`, 0 = line rate, a value outside
  100..=100000 refuses the open by name), `cbjxs_send_frame` (1 taken / 0 busy or off-grid / -1 refused
  / -2 NULL or a panic), `cbjxs_send_get_stats` (1 = a window not handed out before),
  `cbjxs_send_take_error`, `cbjxs_send_close` (bounded ~2 s), `cbjxs_send_abi_version` (2 since the send pacing: the
  config's `pace_mbps` + `reserved2`, the stats' `pace_mbps`, `wire_ms_avg`, `wire_ms_max`; **3**
  since 29.10.2026: `pace_mbps` 0 = automatic, the stats' `pace_source` (`CBJXS_SEND_PACE_*`, was
  `reserved2`), `rx_link_mbps`, `own_link_mbps`, `path_state` (`CBJXS_SEND_PATH_*`),
  `congestion_pct`, `queue_delay_us`, `fec_sent`, `fec_repaired`),
  `cbjxs_send_set_log` (the sender's tracing lines, INFO and above, one line per call, into the
  caller's log; a process-global subscriber, installed once).
- **ONE Rust archive in DistroAV.** `jxs-recv-ffi` depends on `jxs-send-ffi` (`pub use
  jxs_send_ffi;`), so `libjxs_recv_ffi.a` defines both ABIs. Two Rust static libraries in one
  shared object would each carry std, the JPEG XS crate and a second SVT-JPEG-XS (duplicate
  symbols, two codec init states). The recv-ffi `tests/abi.rs` links a `-z defs` shared object that
  calls every `cbjxs_send_*` from that one archive; the strih CI job `nm`s the archive for
  `cbjxs_send_open` & co. before CMake runs.
- The receive ABI went to 2: `cbjxs_frame.chroma` (`CBJXS_CHROMA_420` 1 / `_422` 2 / `_444` 3, the
  same numbers as `CBJXS_SEND_I420` / `_I422` / `_I444`; the byte came from `reserved`, the layout is
  unchanged). The source maps it to `VIDEO_FORMAT_I420` / `I422` / `I444` and never hands libobs an
  unknown sampling (`jxs_video_format`).
- Tests: `vstack:jxs/send-ffi/tests/{abi,log}.rs`, `vstack:jxs/recv-ffi/tests/send_loopback.rs` (1080p NV12 + I420
  through BOTH C ABIs and the real encoder: every frame arrives as 4:2:0, timecode carried, 0 lost
  slices, PSNR >= 40 dB per plane, the receiver's reports counted in the sender's window).

### The DistroAV output: `vendor/distroav/src/jxs-output.cpp`, kind `camera_box_jxs_output`

- `raw_video` on libobs' video output thread, the program canvas in its own format (NV12 / I420 /
  I422 / I444; another canvas format refuses to start, named), and only a BT.709 limited-range
  canvas (what the receiving source shows; an sRGB canvas counts, libobs converts it with the 709
  matrix; `cb_jxs_out_colour_ok`, refused by name otherwise).
- **The stamp:** each frame gets `genlock_emit_timecode_100ns(o->framerate)`, the NDI output's ONE
  stamp FUNCTION (it lost its `static` in ndi-output.cpp and is declared in
  `genlock-emit-timecode.h`; the #78 / #1009 anchored lines stay byte-identical, and the genlock-grid
  parity gate still lifts `genlock_floor_boundary_100ns` from ndi-output.cpp). It is read at this
  output's callback, which libobs runs after the NDI output's on the same thread, so near a slot
  edge the JPEG XS copy can carry the next slot's stamp: the same function, not always the same
  value as `NDI 2ME PGM`'s frame. Two callbacks inside one slot (libobs catching up after a lag)
  would carry the same stamp, which the receiver drops as a duplicate unseen; the output skips the
  second and counts it (`stamp_dup=`, `cb_jxs_out_stamp_fresh`). Only a frame the sender TOOK claims
  its slot, so after a busy drop the slot's next frame may still go. A stamp BEHIND the last one (a
  wall-clock step back, the nightly date step) still goes: the receiver resyncs on it.
- It hands the frame to `cbjxs_send_frame` (one copy, never a wait); with both pictures in use the
  frame is dropped and counted.
- It registers as a wall-stamping genlock sender (`obs_output_set_genlock_wall_stamping`) while it
  runs. A failed capture start closes the sender (the #1185 leak class). `stop` ends the data
  capture, then closes the sender. libobs ends the capture on ITS OWN thread
  (`end_data_capture_thread`), so a `raw_video` can still run after `obs_output_end_data_capture`
  returns: `tx_mutex` + `tx = nullptr` are what keep it off a closed sender (keep both); destroy is
  safe because `obs_output_destroy` joins that thread.
- Settings: `jxs_target` (host:port, IPv4), `jxs_stream_id` (1..255, default 100: outside the CAM
  range), `jxs_pace_mbps` (**default 0 = automatic since 29.10.2026**, see "The automatic pace";
  the history of the 900 default follows: strih-snv sends on 10 GbE and stream-snv, the only
  target today, receives on a 1 GbE port whose switch buffer dropped the tail of every line-rate
  slice burst, `lost_slices` 1-15 in 10 of 21 windows of the slice-3 run, so the auto bpp held at
  4; 900 carries even 12 bpp in time (29.4 ms); the port's other traffic, `NDI 2ME PGM` and the
  rest, read 108 Mb/s on stream-snv's enp56s0 (rx_bytes over 10 s, 29.10.2026, JPEG XS off). That
  is an average: NDI leaves strih's 10 GbE NIC frame by frame, so each NDI frame reaches the 1 GbE
  port as a ~100-200 KB burst, and while a JPEG XS frame is on the wire at 900 Mb/s only ~100 Mb/s
  drains it, so a ~100-200 KB queue can sit at that port for ~15-18 ms of each frame (review
  round 2; a smooth 108 Mb/s would have been ~20 KB). Whether the switch holds that is NOT known
  from any average: only the live run's `lost_slices=0` in every window over 10 min proves 900;
  else 800, then 700 (the switch's tx-drop counter on stream's port, read during that run, names
  the cause); 0 = line rate, the
  `cb_jxs_out_pace_mbps` clamp keeps any other value inside 100..100000, so a start never fails on
  it; a 10 GbE receiver can take 0 or a higher pace), `jxs_bpp_min` / `jxs_bpp_max` (0 = 4 / 8;
  equal = fixed), `jxs_cores` (a cpulist, empty =
  every core). They apply at the next start.
- **Started from a settings file, driven over obs-websocket.** obs-websocket 5 can `StartOutput` /
  `StopOutput` / `SetOutputSettings` / `GetOutputStatus` an EXISTING output, but has no request
  that creates one. So the plugin creates the named output `camera-box JPEG XS program` at
  FINISHED_LOADING (after the NDI outputs) from `<module config>/jxs-output.json` =
  `~/.config/obs-studio/plugin_config/distroav/jxs-output.json`, and starts it only when that file
  says `"enabled": true` (no file = created with defaults, not started). It is stopped and released
  at OBS_FRONTEND_EVENT_EXIT and PROFILE_CHANGING (a video reset refuses active outputs), and
  re-created at PROFILE_CHANGED. Only the strih Linux build has it (`#ifdef CAMERA_BOX_JXS_SOURCE`,
  the same CMake option as the source, plus `CAMERA_BOX_JXS_SEND_FFI_INCLUDE`).
- Logs (`[distroav] ` prefixed):
  - `jxs-output: 'camera-box JPEG XS program' created from <path> (read|absent: defaults; enabled=, target '...')`
  - `jxs-output 'camera-box JPEG XS program': started -- the program WxH NV12 at 30.00 fps to <target> (stream id 100, bpp 0..0, ...)`
  - every 5 s: `jxs-output '<name>': fps= frames= dropped_busy= offered= taken= not_taken= refused=
    stamp_dup= encode_ms_avg/max= first_slice_ms_avg= copy_ms_avg/max= bpp= auto= reports=
    report_age_s= send_errors= encode_errors= pace_mbps= wire_ms_avg/max= pace_src= rx_link_mbps=
    tx_link_mbps= path= cong_pct= queue_ms= fec_sent= fec_repaired= (issue 1387)` (`copy_ms` =
    the copy on libobs' video
    thread; `report_age_s` -1.0 = never a report; the window's raw_video counters reset when the
    sender publishes one)
  - the sender's own lines prefixed `jxs-output: ` (`jxs send: link ON ...`, `encoder open 1920x1080
    4:2:0, ...`, every `bpp A -> B`, the wedge CRITICAL); its own 5 s `jxs send: fps=` line is NOT
    forwarded (`cb_jxs_out_forward_line`), the output's line replaces it.
- Tests: `tests/distroav_jxs_output_1387.rs` (the decide header's truth table, a g++
  `-fsyntax-only -Werror` of the output AND the source against the vendored libobs + both FFI
  headers, the anchors: the one stamp, the format map, start / stop order, the settings-file start,
  the frontend lifecycle, the CMake block, the CI wiring, the source's format map).

### Live acceptance (supervisor runbook; strih-snv -> stream-snv, rig TEST mode)

1. CI green, then the FULL strih bundle deploy on BOTH Linux OBS boxes (strih-snv and stream-snv run
   the same bundle). Each OBS log must show `Plugin features registered: camera-box JPEG XS program
   output (issue 1387)` and the `jxs-output: '...' created from ...` line.
2. **Measure strih's encode cost first** (the design's precondition): on strih-snv, from /dev/shm,
   `jxs-encode-bench` at 1080p 30 fps on the cores the output will use (it cannot take NV12; its
   4:2:2 figure is an upper bound of the 4:2:0 one), next to the running OBS. Pick `jxs_cores` from
   it only if the default (every core) shows contention with OBS's render/encode threads.
3. **The receiver on stream-snv** (over OBS-WS from dev1 with the repo's client, never a scene the
   stream program shows; Studio Mode, never `PRO` on program):
   ```python
   import sys; sys.path.insert(0, "scripts"); import obs_phase2 as o
   ws = o._conn("10.77.9.204")
   o._rpc(ws, "CreateScene", {"sceneName": "JXS PGM"})
   o._rpc(ws, "CreateInput", {"sceneName": "JXS PGM", "inputName": "JXS PGM src",
          "inputKind": "camera_box_jxs_source",
          "inputSettings": {"jxs_port": 7100, "jxs_camera": 100, "jxs_max_bpp": 0,
                            "genlock_fifo": True, "genlock_latency_ms_src": <the NDI 2ME PGM pin>}})
   ```
   Its log: `jxs-source 'JXS PGM src': listening on UDP 7100 (camera 100, ...; receive buffer B bytes)`
   (B is 128 MiB on a box with the OBS baseline's `net.core.rmem_max`). The genlock latency: start
   from the `NDI 2ME PGM` input's `genlock_latency_ms_src` (read it with `GetInputSettings`), so both
   copies of the program sit at the same depth.
4. **The output on strih-snv:** write the settings file (ssh, as the OBS user), then start it over
   WS without an OBS restart:
   ```bash
   ssh newlevel@10.77.9.202 'mkdir -p ~/.config/obs-studio/plugin_config/distroav && cat > ~/.config/obs-studio/plugin_config/distroav/jxs-output.json' <<'JSON'
   {"enabled": true, "jxs_target": "10.77.9.204:7100", "jxs_stream_id": 100, "jxs_bpp_min": 0, "jxs_bpp_max": 0, "jxs_cores": "", "jxs_pace_mbps": 0}
   JSON
   ```
   ```python
   ws = o._conn("10.77.9.202")
   o._rpc(ws, "SetOutputSettings", {"outputName": "camera-box JPEG XS program",
          "outputSettings": {"jxs_target": "10.77.9.204:7100", "jxs_stream_id": 100}})
   o._rpc(ws, "StartOutput", {"outputName": "camera-box JPEG XS program"})
   o._rpc(ws, "GetOutputStatus", {"outputName": "camera-box JPEG XS program"})   # outputActive: true
   ```
   **`jxs_pace_mbps`:** 0 = automatic (a file without the key gets the same default): the
   output paces to 90 % of the link stream-snv reports (`pace_src=receiver-link rx_link_mbps=1000
   pace_mbps=900`). A file still carrying the old `900` runs a FIXED 900 (`pace_src=fixed`):
   set it to 0. Change it in the file AND with `SetOutputSettings {"jxs_pace_mbps": N}`, then
   `StopOutput` + `StartOutput` (settings apply at the next start). The started line and the sender's
   `link ON` line name the pace; every status line carries `pace_mbps=900 wire_ms_avg/max=`. If
   stream still shows `lost_slices` > 0 at 900, step down (800, 700) before suspecting anything
   else; `wire_ms_max` must stay under ~30 ms at the bpp the link climbs to.
   The file makes it start by itself at every later OBS start; `"enabled": false` (or deleting the
   file) and `StopOutput` turn it off. **The file is the only persistent store:** the plugin
   re-creates the output from it at every OBS start and every profile change, so a setting changed
   only over WS (`SetOutputSettings`) is lost then. Write the file first, then the WS call. strih's log: `started -- the program 1920x1080 NV12 at 30.00
   fps to 10.77.9.204:7100`, then `jxs-output: jxs send: link ON ...` and `encoder open 1920x1080 4:2:0`.
5. Put `JXS PGM` on stream's PREVIEW (Studio Mode) and read it; never cut it to the stream program
   unasked.
6. **Grade** (10 min):
   - strih: `jxs-output '...': fps=30.00` every 5 s, `dropped_busy=0`, `refused=0`, `encode_ms_avg`
     well under 33.3, `copy_ms_avg/max` (the cost on libobs' video thread: well under 1 ms at 1080p
     NV12), `reports=5` per window, `report_age_s` < 3; the `jxs send: bpp A -> B` lines climb 4 -> 8;
     strih-snv CPU (`top -H -p <obs pid>` for the `jxs-feed` / `jxs-send` / SVT worker threads, and
     the box total) before and after the start; the `genlock-ndi-output audit` lines of the NDI
     outputs unchanged (`dropped=0`, `max_send_wait_ms` as before);
   - the pacing: strih `pace_mbps=900`, `wire_ms_avg` ~10 ms at 4 bpp / ~20 ms at 8 bpp; on stream
     `lost_slices=0` in EVERY window (the slice-3 line-rate run: 10 of 21 windows lost 1-15) and the
     auto bpp climbing to 8;
   - stream: `jxs-source 'JXS PGM src': fps=30.00`, `lost_slices=0 undecodable=0 dropped_unread=0`,
     `bpp=8.00` once the auto bpp has climbed, `decoder_reopens` = one per sender bpp step;
   - `genlock-fifo audit 'JXS PGM src'` clean for 10 min (no `underruns` / `relocks` /
     `late_holds` / `backward_steps` growth, `genlock-jitter-report`), and its `ts_head_skew_ms`
     close to `NDI 2ME PGM`'s;
   - a `GetSourceScreenshot` of `JXS PGM src` and of `NDI 2ME PGM` at the same moment (PNG), the
     detail metric + a crop for the owner (the slice-0 comparison method).
7. Leave nothing behind unasked: `StopOutput` + `"enabled": false` in the file, and remove the `JXS
   PGM` scene on stream, unless the owner wants the link to stay up.

### Slice 3 known limits

- **Not proven before the strih build ran:** the DistroAV link of the output (the archive's sender
  symbols are checked by `nm` in CI and by the recv-ffi shared-object test), that OBS creates and
  starts it, the strih encode cost, and the whole live acceptance above.
- The copy into the picture runs on libobs' video output thread (one 1080p NV12 frame: ~3 MB read,
  the chroma split), like the NDI output's own work there; `copy_ms` on the status line measures it.
- The stamp is taken when libobs hands the frame to the output, like the NDI output's, not at the
  render tick: near a slot edge the two copies of one program frame can carry stamps one slot apart
  (above). Stamping from the frame's own render time (`video_data.timestamp` mapped to the wall
  clock) would make them equal; it would also stop sharing the NDI output's stamp function.
- The colour space is checked at start only (a canvas change needs a profile change, which
  re-creates the output).
- `jxs-encode-bench` codes 4:2:2 only; the strih cost of 4:2:0 is read from the live status line.
- One output, one target. A second receiver needs a second output (not built).

## The in-OBS JPEG XS indicator + the per-source transport tag (design 6506884476)

Owner request 29.10.2026: an indicator in the OBS status bar "like genlock" that says JPEG XS mode
is on, and per source whether it comes over NDI or JPEG XS.

### The state table and its proc handler (DistroAV, strih Linux build only)

- `vendor/distroav/src/jxs-state-table.h` (C++17, std only): ONE process-wide table, one row per
  publisher keyed on its own pointer -- `set_entry` (kind, name, detail), `note_frame(now)`,
  `publish_window(fps x100, bpp x100, lost, undecodable, dropped, errors, report age ms)`, `remove`,
  `json(now)`. One mutex; `json` copies the rows under it, then sorts (kind, then name) and builds
  `{"v":1,"entries":[{"kind":"input"|"output","name","detail","age_ms","window","fps_x100",
  "bpp_x100","lost","undecodable","dropped","errors","report_age_ms"}]}` (age_ms -1 = no frame yet,
  0 when the clock reads before the frame; names are JSON-escaped, every byte that is not part of
  well-formed UTF-8 becomes `?`, and a counter above INT64_MAX (a wrapped window delta) is clamped:
  the frontend parses with jansson, which rejects both).
- **The accessor is `inline`, never `static inline`** (`cb_jxs_state()`, a function-local static): a
  `static` one gives jxs-source.cpp and jxs-output.cpp a table EACH and the indicator would see only
  half of the rows. The gate links two translation units and checks they share it.
- Fill points: the source creates its row at the thread start (so a source no sender reaches reads
  DOWN, not absent), refreshes name + `UDP <port>, camera <id>` at every open and window, notes each
  frame handed to libobs, publishes each 5 s window (lost slices, undecodable, dropped_unread,
  report_errors) and removes the row when its thread ends. The output creates its row at a
  successful start (`to <target>`), notes each frame the sender TOOK (under `tx_mutex`, then the
  table mutex; the reader takes only the table mutex), publishes each window (dropped_busy, send +
  encode errors -- `encode_errors` already counts a refused picture --, the receiver report age) and removes the row at stop. An output that
  exists but is not running is not in the table.
- `camera_box_jxs_state_register()` (jxs-source.cpp, called from `obs_module_load` under the same
  `#ifdef CAMERA_BOX_JXS_SOURCE`): `proc_handler_add(obs_get_proc_handler(), "void
  camera_box_jxs_state(out string json)", ...)`, one log line `jxs-state-proc: camera_box_jxs_state
  registered on the global proc handler`. libobs' proc handler is the existing plugin-to-frontend
  channel: no new link, and a build without the source (the Windows bundle, imag) simply has no such
  procedure; `proc_handler_call` then returns false silently and the indicator reads OFF.

### The decision and the widget (frontend, every build)

- **Authority** `vstack:rig/core/src/genlock_jxs_state.rs`; **C port** `vendor/obs-studio/frontend/widgets/GenlockJxsState.hpp`
  (pure C, compiled whole as C11 AND C++17 by `tests/genlock_jxs_state_parity_1387.rs` over 8192 row
  vectors and 2025 count vectors, plus the names, the tags and the constants).
- A row: DOWN with no frame for `JXS_DOWN_AGE_MS` (3000, the source's own not-connected bound) or none
  yet; DEGRADED when its last window ran below `JXS_MIN_FPS_X100` (2700 = 90 % of the 30 fps link),
  lost / undecodable / dropped / errors > 0, or (the output) its receiver report is missing or older
  than `JXS_REPORT_MAX_AGE_MS` (3000, the auto bpp's hold bound); before the first window only the age
  counts.
- The box: OFF with no row; DOWN = an output down > every input down; DEGRADED = some input down >
  an output degraded > an input degraded; else OK.
- `widgets/GenlockJxsReport.{hpp,cpp}` (plain std C++, compiled and replayed as shipped by
  `tests/genlock_jxs_indicator_1387.rs`): rows in, the label, colour, tooltip, the row behind the
  reason (the first in table order) and the `jxs-state:` line out. Labels: `JPEG XS: off` (grey
  `#95a5a6`), `JPEG XS: 1 in / 1 out, 8 bpp` (green; `6-8 bpp` for a spread, no bpp before a
  window), `JPEG XS: DEGRADED input losing: <row> (2 in / 0 out)` (amber), `JPEG XS: DOWN program
  output sends nothing: <row> (...)` (red) -- the LOCK widget's colours. The tooltip lists every row:
  last frame age, fps, bpp, lost slices / undecodable (input), dropped, errors, the receiver report
  age (output), its health.
- `widgets/GenlockJxsWidget.{hpp,cpp}`: a QLabel with its own always-on 1 Hz QTimer (a lambda
  connect, no meta-object macro, no moc), added by `OBSBasicStatusBar`'s constructor right after the
  LOCK label (`addPermanentWidget(jxsWidget, 0)`); `OBSBasicStatusBar.cpp` (already ~1600 lines) only
  creates it. It reads the table with `proc_handler_call` + `obs_data_create_from_json`, shows the
  report, and logs ONE `jxs-state: state=<S> reason=<key> inputs=N down=N degraded=N outputs=N
  down=N degraded=N entry='<row>'|- (issue 1387)` line on a change of state, reason or row. The
  `jxs-state:` / `jxs-state-proc:` markers collide with no other log family (pinned).
- The JSON keys the widget reads are pinned equal to the keys the table writes.
- **A table that answered but did not parse reads amber, never OFF** (`table_unreadable`, label
  `JPEG XS: DEGRADED table unreadable (see the OBS log)`): `obs_data_create_from_json` returns an
  EMPTY object on a parse error, never NULL, so the widget checks the schema key `v`.
- The change key of the `jxs-state:` line is `genlock_jxs_log_due` in the report (tested), not in
  the Qt file.

### The per-source transport tag (Sources dock)

- `components/SourceTreeItem.cpp`: a small separate QLabel AFTER the name, `NDI` (grey) for
  `ndi_source`, `JPEG XS` (blue) for `camera_box_jxs_source`, chosen by the source's UNVERSIONED ID
  through `genlock_jxs_transport_tag` (the parity-gated header), never by name. Dimmed with the name
  when the item is hidden.
- Why this surface: the name label's text is what the rename editor starts from
  (`new QLineEdit(label->text())`), so a suffix there would be written into the name on rename; a
  per-type icon is a libobs `OBS_ICON_TYPE_*` + theme-asset change and shows only with the dock's
  icons on. The tag needs neither and shows icons on or off.

### Tests, mirrors, deploy

- `tests/genlock_jxs_state_parity_1387.rs` (C11 + C++17 vs Rust), `tests/genlock_jxs_indicator_1387.rs`
  (the table driver incl. concurrent writers and the two-TU share, the report replay graded by the
  Rust authority, the anchors, the JSON keys, the log family, the pwsh steps). The existing
  `tests/distroav_jxs_output_1387.rs` g++ `-fsyntax-only` of jxs-source.cpp / jxs-output.cpp covers
  the proc handler and the fill points against the real libobs headers.
- Until issue 1505 both `windows-genlock{,-fast}.yml` carried `Assert the JPEG XS indicator + per-source transport tag
  present (issue 1387)`: one `(file, squished needle)` table; the Rust test pins every row of it.
  Run locally with the portable pwsh (`~/.local/pwsh74/pwsh -File` on the step text from a script).
- The Qt TUs (`GenlockJxsWidget.cpp`, `OBSBasicStatusBar.cpp`, `SourceTreeItem.cpp`) compile first on
  CI; locally they pass `g++ -fsyntax-only` with the four-stub recipe of
  `vendored-obs-frontend-crash-safety.md` (not in `cargo test`: the runners have no Qt 6 headers).
- **Deploy: the FULL bundle** (a frontend change, `obs64` / `obs` + `distroav.so`), SNV first.
  Live check after it: strih-snv's status bar reads `JPEG XS: ...` right of the LOCK label, the log
  carries `jxs-state-proc: ... registered` and a `jxs-state:` line; the `NDI` / `JPEG XS` tags show
  in the Sources dock; a Windows box (stream on Windows, resolume) reads `JPEG XS: off`.
- Known limits: `JXS_MIN_FPS_X100` is absolute (27 fps), so it assumes the 30 fps link the owner
  fixed: a 25 fps canvas would read DEGRADED for good; a source created but never reached reads DOWN (red) until a sender reaches it or it
  is removed; the window counters hold for 5 s, so a single lossy window reads DEGRADED for one window;
  the proc handler is registered once at module load and never removed (libobs has no removal), safe
  because the frontend's status bar is gone before modules unload.

**The codec time the auto bpp judges (live 31.10.2026):** `jxs_link::pace::CodecClock` on the
sender's packet loop = the time from the frame's submit to its FIRST packet plus every wait for the
encoder's NEXT packet; the sender's own work on a packet (send calls, pace sleeps) is never counted.
The old `encode_ms - paced_ns` subtracted only the pace SLEEPS: on strih-snv's program link at 8 bpp
into stream's 1 GbE port the send span is ~21-23 ms and the send calls between sleeps read as codec
time (~20 ms against a codec that the on-box `jxs-encode-bench` measured at p99 10.44 ms), so the
link never had the 60 % headroom to climb past 6-7. An encoder slower than the link still reads slow
(its waits count); a link too slow for the frames shows as `dropped_busy`. `codec_ms` stays as the
fallback for a frame with no packet. Test: `the_codec_time_counts_only_the_waits_for_the_encoder_never_the_send_work`.


## The program encoder runs on the OBS mask (issue 1569, the strih CPU map)

- The output's threads (jxe-pack x4, jxs-send, jxs-feed, jxe-init, jxe-final) take `jxs_cores`, and the sender
  reads an EMPTY value as every online CPU, so they escape OBS's own taskset. Live strih-snv 1.12.2026 with
  `2-14`: jxs-send ran on the IRQ-only CPUs 2-3 (~39 % softirq), the paced send (~94 % of the 33.3 ms
  interval) slowed, `first_slice_ms_avg` 57 vs 10 ms, and `dropped_busy` lost 6-430 program frames per 10 min.
  On `4-15` (16:21, a Stop/StartOutput): 1 in 10 min, first slice 4.3 ms.
- setup-strih step 6 writes `jxs_cores` = the first line of `/etc/strih-isolated-cpus.conf` (seam
  `STRIH_JXS_OBS_MASK_FILE`, `strih_jxs_obs_mask`; `strih_jxs_output_render`'s 5th argument). No mask file yet
  (a first run: step 11 writes it) keeps the operator's value. verify `(jxs-cores)` FAILs any other value while
  the mask file exists. The running output takes it at its next start.

## The automatic bpp (issue 1387, owner decision 6495938345)

- **The back channel: ONE 56-byte receiver report per second** (`jxs_link::ReceiverReport`,
  layout in the `vstack:jxs/link/src/jxs_link.rs` module doc next to the slice datagram: magic `'R'`, version 2,
  camera id, max bpp, seq, frames, lost slices, late frames, decode p99 us, last timecode, then
  link speed, delay MEAN (i32), delay spread, arrival span p50, FEC repaired, 4 reserved bytes;
  version 2 was 48 bytes for a few never-deployed commits of this lane, the version byte did not
  move). A 32-byte version 1 (slices 1-3) is
  still read, its version-2 fields unknown. **Cutover:** an OLD sender drops a v2 report as
  `BadVersion`, so a new receiver (the OBS bundle) with an old cambox holds that cambox's auto bpp
  at its floor until camera-box is upgraded too; deploy the camboxes with the same release. The
  receiver sends it from its LISTENING socket to the address the slices came from
  (`JxsRecvSocket::recv_batch_from` names it, `send_report` sends it); the sender's socket is
  connected, so only that receiver reaches it (`JxsSocket::take_report`: non-blocking, newest of
  this camera, garbage and queued ICMP errors skipped, at most 64 datagrams per call).
  `jxs-recv-probe` sends it (`--max-bpp`, `--late-ms` default 100, `--no-report`; `reports=` on its
  status line). The slice-2 OBS source must send the same report, or the auto bpp holds at its floor.
- **The controller is pure: `vstack:jxs/link/src/jxs_auto_bpp.rs` `AutoBpp`** (crate root, default features,
  every rule unit-tested), ticked once per second on `jxs-send` (`handoff.rs` `BppControl`) with
  the second's frames, encode p99 (submit -> last packet sent), `dropped_busy` (a separate
  per-tick counter, `Stats::dropped_tick`) and encode errors. `AutoBppConfig::new(min, max)`:
  - DOWN one step AT ONCE: a dropped frame, encode p99 > 90 % of 33.3 ms, or a report of lost
    slices / late frames about the CURRENT bpp. "About the current bpp" = the report's newest
    timecode >= the timecode of the first frame sent at it (`applied`), so a report about frames
    of a bpp already left steps nothing; one report acts once (its seq). A receiver cap below the
    current bpp steps straight to it (clamped to the floor).
  - UP one step after 10 clean seconds in a row: frames sent, encode p99 < 60 % of the budget,
    nothing dropped, no encode error, a FRESH (<= 3 s) clean report about the current bpp. Never
    above `max` or the receiver's cap. One unclean second, or a second whose report is not yet
    about the current bpp, restarts the count. One report counts for ONE clean second (its seq
    must move on; a receiver reporting slower than the tick is not credited twice).
  - A report with no frame says nothing about the bpp (no timecode to tie a loss to): the
    receiver counts an undecodable frame as a frame with its timecode and its loss, so a link
    losing whole frames still steps down. A report whose seq is at most `REORDER_WINDOW` (16)
    below the newest is a late (reordered) datagram and is dropped; further below = a restarted
    receiver, which clears the acted/counted seqs.
  - NO report for 3 s: hold, both ways (never climb blind; a silent receiver also never steps
    the sender down).
  - Back-off: every step down from level L doubles the clean run needed to climb back to L
    (10, 20, 40 ... capped at 300 s); 1800 clean REPORTS below it (30 min from a receiver
    reporting every second) halve it again. A session refused AT that bpp counts as a failure of
    it (`Job::Refused { penalize: true }`); a refused frame geometry only cancels the pending
    step (`penalize: false`, `AutoBpp::cancelled`). A receiver CAP adds no back-off (it is the receiver's
    policy, not a failure of the levels above it). `jxs_auto_bpp::LEVELS` (33) bounds the tracked
    levels; `MAX_BPP` (12) is const-asserted below it.
  - Reading the reports consumes the ICMP "port unreachable" a dead receiver queues on the
    connected socket; `JxsSocket::take_read_errors` adds those to `send_errors=`, so a receiver
    that is not listening still shows there.
  - While a step is being applied nothing else is decided (`Hold::Pending`).
  - **DOWN one step at once on the congestion controller's ask** (`Second::congested`,
    `StepReason::Congestion`, `congestion` in the bpp line): the receiver's queue grew before any
    loss (section "Early congestion control" below). It counts against the level like a loss, and
    such a second is never clean.
- **How a step reaches the encoder: a NEW session, swapped at a frame boundary.** SVT-JPEG-XS has
  no call that changes the bpp of a live session (`svt_jpeg_xs_encoder_init` reads it once). The
  packet thread writes the wanted bpp into an `AtomicU32`; the feeder (`Sessions::prepare`) opens
  a session at it BETWEEN two frames (after a submit, or on its 500 ms idle turn), and
  `Sessions::ensure` swaps it in before the next submit: a `Job::Session { output, bpp }` goes
  into the ordered job queue, so every frame of the old session is sent before the packet thread
  switches, and the old session closes then. Measured on cam5: open 0.2-0.7 ms, close 0.1 ms.
  A refused open sends `Job::Refused`, the controller stays and backs off. Pinned end to end by
  `the_auto_bpp_climbs_on_clean_reports_and_falls_on_a_loss_without_losing_a_frame` (the real
  encoder, a fake receiver: 4 -> 5 on clean reports, back to 4 on a loss, every handed-over frame
  arrives whole).
- Each change logs ONE INFO line: `jxs send: bpp 6 -> 7 (clean-10s; second: frames=30
  encode_p99_ms=14.80 dropped_busy=0 encode_errors=0) (issue 1387)`. The "link ON" line names the
  mode (`auto bpp 4..=8 (starts at 4, ...)` or `6 bpp (fixed by CAMERA_BOX_JXS_BPP, auto off)`).

## Early congestion control: delay before loss (issue 1387 item 2, owner 29.10.2026)

Owner (comment 6509906102): "nech je teda nase riesenie sota a nech aj nieco znesie a vie sa
nejako obnovit rozchodit. Aby sa mi nestalo ze ... otvori nejake video na stream pc a sa mu
saturne prijem a zacne padat video spoj/kvalita zo strih pc." The WebRTC GCC / L4S principle:
react to a GROWING QUEUE, before the switch buffer overflows.

- **The receiver's signal (`vstack:jxs/link/src/jxs_link/congestion_meter.rs`, pure),** per report period, into
  report v2:
  - `delay_mean_us` (i32): per frame `d` = first datagram arrival - genlock timecode, the
    period's MEAN (review round 2: a p50 of a sawtooth jumps by the whole slot when the sets of the
    two ends differ by one frame, a mean by that one frame over 30); `delay_spread_us`: its p90 -
    p10, DIAGNOSTIC only (no decision reads it); `span_p50_us`: p50 of last - first arrival over the
    period's WHOLE frames. The arrivals are on the wall clock MINUS its own steps (`WallSteps`:
    `CLOCK_REALTIME - CLOCK_MONOTONIC` moves only on a dantesync step), so a step on the receiver
    never reads as delay.
  - `d` also holds the SENDER's own delay before its first send: on a cambox the capture's phase
    in its 60 fps emit slot (the timecode is the slot boundary), a sawtooth that wanders 0..16.7 ms
    and jumps a slot at an edge (the live cam5 `handoff_age` 21-39 ms). The receiver cannot remove
    it (review round 1 of item 2), so:
- **The sender's half (`PathDelay` in `vstack:jxs/link/src/jxs_congestion.rs`):** its own first-send delay per
  frame (`PaceControl::on_first_send`, wall minus steps, its own `WallSteps`) over the timecodes
  the report's second covers; path = the receiver's mean - its own mean = the path delay + the
  clock offset, constant on a quiet path; the queue = the path above its minimum over the last 30
  reports. **A sender wall step** (the nightly fleet date step) moves the timecode and not the own
  delay, so it cancels per frame, but around it the receiver's frames of a period and the sender's
  timecode window (newest - 1 s, newest] are not the same frames, and the means disagree by up to
  the step (review round 3: 2 false congestion steps a night in the bench). So each own delay
  carries a step EPOCH, bumped when the sender's OWN `WallSteps` value (read with each first send,
  `on_first_send(tc, wall - steps, steps)`) moves more than 1 ms between two frames -- every
  dantesync step, however small, never an encoder stall (a first version inferred it from a 50 ms
  jump of the own delay: it missed a 25-50 ms step, a 5-10 ms false queue, and fired on stalls) --
  and a report is judged only when its window is one epoch AND the same epoch as the previous
  report's window: the step report and the one after it (about three after a backward step, while
  the window still reaches pre-step frames) are UNJUDGED, and the very first report after a start
  too. An unjudged report HOLDS the congestion control (`PathReport::delay_unjudged`: state hold,
  the clean run neither grows nor restarts; counted as clean it would raise the pace during a real
  queue). A duplicated report datagram is handled once. A path 100 ms above the base starts over,
  a BACKSTOP only. Review round 2 REMOVED a rule that
  moved the base on a "tight" jump over 3 ms: a real queue that drains at once (the download
  stops) then left a phantom queue as big as the drain, and a queue that appears at once was
  hidden. Small steps never reach `PathDelay` (both ends subtract `WallSteps`).
- **The sender's controller (`vstack:jxs/link/src/jxs_congestion.rs`, pure, crate root like `jxs_auto_bpp.rs`),**
  owned by `PaceControl`, one decision per new report seq:
  - **overuse** = queue > 4 ms, or (only while PACED: at line rate the sender's own NIC is the
    bottleneck by construction, and on a cambox NDI leaves ahead of JPEG XS in the egress priority
    band, review round 2) the STRETCH (arrival span - send span) GROWN over its own quiet base by
    more than max(1.5 ms, 15 % of the send span). **The base** = the stretch's minimum over that
    bpp's reports of the last 30 STEADY seconds (`STRETCH_BASE_S`; kept per bpp, since the offset
    depends on the frame against the encoder's span; steady time = the time since the first report
    minus the time after an overuse, so a persistent bottleneck never ages its own evidence out
    while a level left in quiet times re-learns its base, that first report recorded, not judged).
    The safe start's frame-spread reports are neither judged nor recorded (`StretchMode::Skip`: its
    stretch is a base the receiver-link pace never reaches again; mutating it to `Base` fails the
    live-pattern bench). Reports under the congestion factor's cut pace ARE recorded: the base is a
    minimum, so their smaller stretch keeps the judgement sensitive while a download lasts (not
    recording them cost the download bench 30 lossy frames instead of 1, 29 after 70 s), and no
    sawtooth follows the recovery (no pace change after 200 s). Live 30.10.2026 (the coordinator's run
    of the merged lane, strih-snv -> stream-snv, auto pace): the two spans were measured at
    different points -- an encoder-bound send (~11.5-12.2 ms) and the program's NDI frame sharing
    stream's 1 GbE port once a frame -- and read 1.6-2.0 ms apart report after report with the
    queue at 0.0-0.1 ms and nothing lost; judged raw against the 1.75 ms bound it read "overuse"
    every ~8 s, sawed the pace 900 -> 738 and asked the auto bpp down each time: the bpp stayed at 4.
    **The quiet ENVELOPE (live 31.10.2026, the first end-to-end run):** the NDI frame lands at a
    different point of the JPEG XS frame each second, so the stretch is not constant but varies
    report to report by up to the burst's own time on the port (~3 ms for a 400 KB frame); over the
    minimum an ordinary report crossed the bound (39 overuses in 7 min, the pace 900 -> 720, the
    link at 4 bpp). A stretch now reads overuse only when it is ALSO more than `ENVELOPE_MARGIN_US`
    (0.5 ms) above its level's envelope = the largest stretch of the level's last 30 FULL-pace
    reports. Fed only at factor 1 (so a download's cut-pace reports never widen it), kept by count
    and never aged (a level left during a download still has it). The bench's
    `cross_burst_wander_us` scenarios (the burst moves each second, splitmix64) pin both halves: the
    varying burst alone reaches 8 bpp with no congestion step, and with the download it still steps
    at 63 s and recovers to 8 bpp / 900; every older scenario's outcome is unchanged.
    The send span = max(`wire_ms` p50 over its last 30 frames, the
    frame's wire bytes over its OWN link: a 1 GbE cambox's NIC needs ~19 ms for an 8 bpp frame its
    encoder hands over in ~14 ms, never a stretched path). Or a lost slice. Then the pace
    factor x0.85 at once (floor 50 %, and `pace_auto` never paces below a frame's own need: its rate
    + 10 %), and a DELAY overuse asks the auto bpp for one step (`StepReason::Congestion`), at most
    once per 1 s. A loss alone never asks (the auto bpp steps on the loss report itself);
  - **clean** = queue < 1.5 ms, no stretch, no loss: after 5 clean reports the factor climbs 5 %
    per clean report back to 100 %; the bpp climbs back through the auto bpp's own clean seconds;
  - between them: hold. A version-1 receiver (no delay fields): unknown, hold.
  - The factor applies to a PACED automatic pace only: never to a line-rate sender (a cambox into
    the faster strih: the owner's "never pace a cambox" holds, the congestion acts through the bpp
    alone) and never to a fixed `pace_mbps` (review round 1).
  - One log line per factor change or new overuse: `jxs send: path overuse (queue_ms=6.1
    span_rx/tx_ms=26.0/20.0 lost_slices=0) -- pace factor 85 %, asks the auto bpp for a step down
    (issue 1387)`. Status lines: `path=` (`unknown` | `clean` | `hold` | `overuse`) `cong_pct=`
    `queue_ms=`; the C ABI 3 stats carry `path_state` / `congestion_pct` / `queue_delay_us`.
- **The bench (`vstack:jxs/link/src/jxs_congestion_bench.rs`, test only)** runs the real meter, report window,
  `PaceControl` and `AutoBpp` over a modelled path (FEC parity included): a 10 GbE sender, the
  receiver's 1 GbE drop-tail port with a 1 MB buffer, the receiver's clock 3 s ahead and 20 ppm
  fast, and a download that ramps 0 -> 600 Mb/s at 60..65 s, holds to 120 s and stops
  (unresponsive: harsher than TCP). With the delay signal: the first step at 63.0 s, the first
  lost datagram at 65.0 s, ONE lossy frame in the whole download (4.8 % of its datagrams), the
  bpp down to 4, back to 8 bpp and the 900 receiver-link pace afterwards. Without it (a v1
  receiver): 87 lossy frames, still losing after 70 s, at 6 bpp when the 130 s run ends. A third
  scenario runs a 1 GbE cambox at line rate into the 10 GbE strih with the phase sawtooth and
  +-5 ms receiver steps (removed by the meter's `WallSteps` except in the one frame that arrives
  across the step): 0 congestion steps, 8 bpp, never paced. A fourth runs the quiet paced strih
  path with SENDER date steps of +200 ms and -200 ms mid-report: 0 congestion steps, 8 bpp, 900.
  A fifth is the live 30.10.2026 pattern: an 11.8 ms encoder-bound send and a 250 KB NDI burst at
  stream's port near each frame's end (the old raw rule there: bpp 4 all run, a 72-change pace
  sawtooth; now 8 bpp within the first minute, 900, no pace change after 30 s, 0 congestion
  steps). A sixth adds the download to it: at 8 bpp the burst holds a quarter of the 1 MB buffer
  each frame, so the path overflows within ~1 s of the ramp (a version-1 receiver:
  134 lossy frames, still losing after 70 s, pinned by its own test); with the signal the first
  step comes before the first loss, 55 lossy frames, none after 70 s, back to 8 bpp and 900, no
  pace change after 200 s. The trade-off, stated: the OLD raw rule lost none there, because its
  false overuse had held the link at 4 bpp with a permanent sawtooth all along. A seventh grows
  the burst 50 -> 250 KB at 90 s (the program from black to cameras): no congestion step, 8 bpp,
  900, settled. In the download the
  first datagram's queue barely moves (0.60 -> 0.62 ms) while the stretch grows 1.6 -> 4.3 ms: the
  GROWN stretch is the early signal, so it still asks the auto bpp; only a stretch at its base
  never does. An eighth grows the burst past the bound (50 -> 600 KB at 90 s): 2 congestion
  steps, then the 8-bpp base re-learns after 30 steady seconds and the link settles at 8 bpp and
  900 (with the base aged by count only, it and the re-learn unit test fail). The defaults were tuned on it: at
  25 % stretch and two reports before the bpp ask the loss came first; with a 2 s settle between
  asks it cost 49 lossy frames.
- **Known limits:** stepping down through levels during a download, a level climbed through more
  than 30 steady seconds earlier has no base: its first report is judged on the queue and loss
  only, and the next ones against a base learnt under the congestion (the bench shows no harm: 55
  lossy frames with the burst, 2 congestion steps); the signal is one report a second, so a queue that fills in under a second
  (a burst far larger than the port buffer) still costs a loss first (the FEC below repairs an
  isolated one); the queuing delay uses the FIRST datagram of a frame, which a queue that drains
  between frames does not delay (the span stretch catches that case); the bench's cross traffic
  does not back off as TCP does, so live adaptation should be gentler than the bench.

## FEC with no added latency (issue 1387 item 3, `vstack:jxs/link/src/jxs_link/fec.rs`)

- **One XOR parity datagram per group of up to 12 datagrams of a slice** (`FEC_GROUP`): ~9-10 %
  more wire (9.1 % at 4 bpp 1080p, 9.5 % at 8, 9.4 % at 12). The parity datagram is the slice
  header with magic `0x46` (`'F'`), `offset` = the group's first datagram's byte offset, the slice's
  `slice_len`; its payload = the XOR of the group's payloads, zero-padded to the longest. Every
  parity of a slice is 1472 bytes but the last, so a slice's parities are ONE GSO send.
- **The sender** (`handoff.rs`) sends the parities right after each slice through the same paced
  send (`build_parity` + `send_slice_paced`), counted as `fec_sent=`.
- **The receiver** (`FecRepair` in `JxsReceiver::receive_once`) XORs every datagram of the taken
  camera into its group (a duplicate never twice) and, the moment a group with its parity misses
  exactly ONE datagram, rebuilds it whole (header from the slice's own fields, payload length from
  `slice_len`) and hands it to the assembler like a received one, before the assembler gives the
  frame up (it waits for the next frame): no added latency, no retransmission. Two losses in one
  group stay lost and are concealed as before. Groups of the 3 newest timecodes are kept; a
  timecode more than 50 ms behind every kept one (the assembler's `RESYNC_BACKWARD_100NS`, the
  nightly date step) clears them and starts over, so the repair never stops for a clock step back
  (review round 2).
  `fec_repaired=` on the `jxs recv:` line, the OBS source's 5 s line, report v2 bytes 44..48, the
  sender's `fec_repaired=` (from the reports) and both C ABI 3 stats; a datagram with the parity
  magic that is not a valid parity counts as `fec_malformed=`.
- **Compatibility:** an old receiver drops a parity as bad magic (its `malformed=` grows, nothing
  else changes); an old sender sends none. A test or tool that reads the sender's raw datagrams with
  `PacketHeader::decode` must skip `d[0] == FEC_MAGIC` (the loopback tests do).
- Tests: `fec.rs` (every single loss in every position of slices 0..30 KB, parity before or after,
  two losses, duplicates, bad parities, eviction), `vstack:cambox/tests/jxs_receiver_1387.rs`
  `a_lost_datagram_is_rebuilt_from_the_fec_parity_and_the_frame_decodes_whole` (the real receiver
  over UDP, the real codec, one datagram dropped per frame: 0 lost slices, PSNR untouched).

## verify-strih item 49: a running JPEG XS source loses nothing (issue 1387 item 5)

`scripts/lib/strih-jxs-verify.sh` (sourced through `strih-provision.sh`; verify-strih gained ONE
line, `strih_jxs_verify_row "$LOG"`). It reads the running OBS log's `jxs-source '<name>': fps=...
lost_slices=N ...` window lines. A source whose newest line is at most 30 s older than the log's
newest timestamped line is RUNNING: any `lost_slices` > 0 summed over its last 12 windows (1 min)
FAILs naming it; a clean one PASSes; a source that stopped writing and no source at all are NOTEs.
The OBS indicator reads DEGRADED from the same counters. Pytest:
`tests/python/test_strih_jxs_verify_1387.py` (the lines rendered from the SHIPPED C format string).

## A dead program output after a reboot is caught (4.11.2026, issue 1387)

strih-snv rebooted at 20:48; `strih-obs.service` started OBS 4 s before the 10 GbE rig NIC had a
carrier, the output logged `cannot start the sender ... Network is unreachable` / `did not start`
once, and stream-snv's program stayed black ~30 min. No check noticed: nobody runs verify after a
reboot, and the stream's `JXS PGM src` kept writing `fps=0.00 frames=0 lost_slices=0` windows, which
item 49 read as PASS.
- **The launcher waits for the rig address:** `strih_wait_rig_address` in `strih-obs-start.sh` polls
  `ip -o -4 addr show` for ` <STRIH_IP>/` (the dantesync ExecStartPre condition) AND `ip -4 route show`
  for its connected route (` src <STRIH_IP> `: NetworkManager adds a noprefixroute address before the
  route, and ENETUNREACH is a missing route) once a second, at most
  `STRIH_RIG_NET_WAIT_S` (120 s), before OBS launches; a timeout is a WARN and OBS starts anyway. The
  IP comes from the box-facts drop-in (`STRIH_RIG_IP`). A `--user` unit cannot order on the system
  `network-online.target`, so the launcher waits itself.
- **verify item 49 (same line):** `(obs-net-wait)` = the drop-in byte for byte; `(jxs-output-start)`
  (strih role, enabled jxs-output.json) = the newest of `started --` / `did not start:` / obs v0.4.14's
  `cannot start the sender to ... -- retried every 2 s` (INACTIVE while it retries) / `-- the sender is
  restarted`: only `started --` passes; the lost-slices row FAILs a running source whose newest window
  has `frames=0`.
- **The deploy read-back** carries `jxs=off|started|failed|retrying|restarting|pending`
  (`strih_lx_remote_jxs_state_cmd`, the log newer than the start marker); `strih_lx_deploy_verdict`'s
  12th argument refuses all but `off` / `started`, so the poll waits for the start.
- The handover `jxs` item already read the stream side (a stream link at frames=0 = FORGOT).
- Limits: the v0.4.14 retry / restart lines in the tests are typed from the obs project's note, not
  rendered from a shipped source (the vendored `jxs-output.cpp` predates them): render them from the
  release's format strings when `scripts/obs-release.pin` reaches v0.4.14. `(obs-net-wait)` grades the
  drop-in FILE, not the loaded unit environment (a missing `daemon-reload` reads PASS). A box away from
  its declared venue never sees its STRIH_IP and waits the full bound at every OBS start (fail-open).
  frames=0 FAILs a declared camera input whose cambox is off: one receive, no backup, the EVENT
  `jxs_live` rule.
- Tests: `tests/python/test_strih_obs_net_wait_1387.py`.

## The EVENT contract grades every JPEG XS link (1.11.2026, item `jxs_live`)

- **Why:** on the SNV event morning the cameras were moved and rebooted after the rig was set up,
  their JPEG XS senders stayed off, and the strih camera scenes were black on air for ~8 min while
  every contract item read clean (the NDI items were fine, just not on program).
- `scripts/lib/event-jxs-facet.sh` reads, per broadcast box (strih + stream), the last 1 MiB of the
  newest OBS log at nice 19 (`tail -c`, a seek) and returns its last 40 `jxs-source` / `jxs-output`
  5 s window lines plus the log's newest timestamp. Never a whole-log read: the owner's 1.11.2026
  rule (an ssh read of the 100+ MB log on strih dropped frames on the program link).
- `scripts/event_assert.py` `jxs_live_ok`: every link's newest window carries frames and is at most
  `JXS_WINDOW_MAX_AGE_S` (20 s) older than the log's newest line (a midnight wrap is mod 86400). An
  unread box, a box without a window line or head, or a malformed facet FAILS (#1225). The detail
  names the link (`strih: 'JXS cam5 src' 0 snimok`).
- Do not grade the `jxs-state:` indicator line here: it is logged only on a CHANGE, so a bounded tail
  usually does not hold it.
- **Only the links the box facts declare are graded (issue 1569, 2.12.2026).** The joint rig's EVENT
  contract read FAILED on `JXS cam2 src` / `JXS cam5 src` 0 frames: the inputs of the cameras JOINT_OFF
  leaves out, idle by design. rig-mode passes the facet through `event_jxs_declared_add JSON STRIH_IP
  STREAM_IP` (dev1, this checkout's facts, no box contacted): each box a fact file of its role declares at
  that address gains `declared` = its `JXS camN src` inputs (+ the strih's program output when it has a
  target; the name read from `obs_jxs_inputs.OUTPUT_NAME`) or `JXS PGM src`. `jxs_live_ok` then grades
  exactly those: an undeclared idle input passes, a declared link with no window line FAILS by name
  (`bez okna (ziadny riadok v logu)`), a malformed list fails closed. No fact file at the address, or a
  render error, leaves the facet as it was (the stricter grade-every-link rule). Replayed offline on the
  live facet of 2.12.2026 15:1x: old rule FAIL on cam2/cam5, new rule PASS on the five cameras + output +
  `JXS PGM src`.
- Tests: `tests/python/test_event_assert_jxs_1387.py` (the decision, the gather with a fake
  sshpass, the remote command run against a 1.2 MB fake log).

## The sender retries a target it cannot reach yet (1.11.2026)

- At boot camera-box starts before the network; the old sender failed `connect` once (ENETUNREACH)
  and the link stayed off until a service restart. `start_retrying` / `JxsLink` retry every
  `CONNECT_RETRY` (1 s) on a `jxs-connect` thread pinned off the capture core, log each error kind
  once and `connected after N tries`; only `Unsupported` (an IPv6 target) stops it.
- Live proof: a camera that boots with the new binary logs `connected after N tries` and then
  `jxs send: fps=30`.

## The cameraman HDMI preview is capped at 1080p (1.11.2026)

- cam5's operator monitor prefers 3840x2160@60 in its EDID, which its link cannot carry ("no
  signal"). setup-device STEP 10 puts `video=1920x1080@60` on the kernel cmdline (a global `video=`
  applies to every connector); verify-device `(az)` grades the running cmdline and the fb0 size.
  It takes effect at the next power-on, never a remote reboot. The runtime stopgap before that is an
  `edid_override` (debugfs) with a 1080p EDID plus a connector re-detect, lost at reboot.

## The JPEG XS path is PROVISIONED from the box facts (issue 1387, owner: no hand state)

Until 31.10.2026 the whole path was hand state: the cambox target in a `/run` drop-in (gone at a
reboot), the strih inputs' 36 ms pin only in the running OBS (the saved collection read 3), the strih
`jxs-output.json` hand-written, the stream `JXS PGM src` created over WS. Now every value is a FACT and
everything else is derived.

**The four facts** (`scripts/strih-boxes/<box>.env`, validated by `strih_box_jxs_facts_ok` in the loader):

| Fact | Role | strih-snv / stream-snv | PP boxes |
|---|---|---|---|
| `STRIH_JXS_CAMERAS` | strih: `N:PORT` per camera on the link, N in STRIH_CAMERAS, each N and port once | `2:7002 3:7003 5:7000` (the live ports, kept) | strih-pp `1:7001 4:7004 6:7006 7:7007` |
| `STRIH_JXS_CAMERA_PIN_MS` | strih: their genlock pin, 3..2000 (the jxs-source clamp) | `70` since 9.12.2026 (ROZHODNUTE 6546700019's 100 ms grid age `36` plus the owner's one more frame, 2.12.2026 "zdvihni", issue 1553: a 133.3 ms grid age; its A/V is aligned by the AUDIO, ROZHODNUTE 7553152348: the strih's own `STRIH_PROGRAM_AUDIO_SYNC_MS` 34 and its stream box's +34, never a smaller stream pin or resend reserve) | strih-pp `70` in `separate` (+ its offset 34, stream-pp's 277 -> 311), `none` in `joint`: `scripts/rig_layout.py` writes all of them |
| `STRIH_JXS_CAMERA_MAX_BPP` | strih: the camera inputs' receiver bpp cap (`jxs_max_bpp` in the seed manifest, sent in every receiver report), 0 = no cap, at most 12 (`CB_JXS_MAX_BPP_LIMIT`: above it jxs-source reads "no limit"); `none` exactly when `STRIH_JXS_CAMERAS` is; the program input always 0 | `0` in `separate` (issue 1589, owner 13.12.2026: the sender's automatic steps each camera); `4` in `joint` (`rig_layout.JOINT_CAMERA_MAX_BPP`, issue 1569 audit, owner 1.12.2026: six cameras climbed to 5-8 bpp, which strih-snv's CPU cannot decode; at 4 they hold 4.00 with 0 slice loss) | strih-pp `0` in `separate`, `none` in `joint` (no cameras) |
| `STRIH_JXS_PROGRAM_PORT` | stream: the UDP port `JXS PGM src` listens on | `7100` | stream-pp `7100` |
| `STRIH_JXS_CAMERA_RESEND` | strih: the camera link's resend switch (`on` / `off`, `none` without cameras; the reserve is derived from the camera pin, issue 1553) | strih-snv `on` (70 -> 27 ms) | strih-pp `on` in `separate`, `none` in `joint` |
| `STRIH_JXS_PROGRAM_PIN_MS` | stream: its genlock pin = the stream A/V pin | `1054` on stream-snv (read live 1.11.2026; re-measured values are this one line) | stream-pp `3` (its NDI program pin, read 18.11.2026: PP aligns A/V by a faster picture) |

A value is `none` exactly when its partner is; the camera facts are `none` on the stream role and the
program facts `none` on the strih role. **PP moved to JPEG XS on 18.11.2026** (issue 1535, owner: "Mozes to prepinat"):
cameras and program together, a mixed venue is refused everywhere.

**The cambox (`scripts/lib/cambox-jxs-target.sh`).**
- `cambox_jxs_target camN` = the venue strih's `STRIH_IP` + the camera's port, or `none`. It rides the
  ONE camera -> venue-strih lookup of issue 1394: `_remote_log_strih_row` (remote-logging.sh) prints a
  third field, the camera's `STRIH_JXS_CAMERAS` port (`strih_box_jxs_port_of`) or `none`.
- setup-device resolves it right after the log sink (fail when none resolves) and STEP 7 writes
  `/etc/systemd/system/vcapture.service.d/jxs.conf` (`[Service]` + `Environment=CAMERA_BOX_JXS_TARGET=...`)
  next to genlock.conf, enable-only; a camera that stays NDI only gets the file REMOVED. The name equals
  the runtime file's, so `/etc` masks `/run` for the same name.
- verify-device `(ay)` (after `(ak)`, before `(ax)`): the file byte-identical to the renderer (or absent
  for `none`), the LOADED unit environment's last `CAMERA_BOX_JXS_TARGET` (a missing daemon-reload, an
  overriding drop-in), the RUNNING camera-box's `/proc/<MainPID>/environ`, and no `/run` drop-in that
  sets it. A target on a camera its venue does not declare FAILs (hand state). Unread = FAIL.
- **A live box: `bash scripts/lib/cambox-jxs-target.sh --apply-program camN`** piped into
  `sshpass ... ssh -o UserKnownHostsFile=/dev/null root@<box> bash -s`. It reads first (PLAN line), writes
  or removes the drop-in inside ONE rw window closed by `ro_window_close_cmds` (`.claude/rules/ro-window.md`),
  then after the close removes the `/run` drop-ins that set the variable, daemon-reloads, RESTARTS
  camera-box only when its running target differs (a ~3 s camera outage; never a start of a stopped
  camera-box) and reads back the loaded + running target. A busy root fails by name and reloads /
  restarts nothing. Since issue 1569 (owner 8.12.2026) the declared target is `strih.lan:<port>`, so the first
  apply on every live camera still running `10.77.x.202:<port>` restarts camera-box ONCE (~3 s without that
  camera on the strih): roll it out with no E2E holding the rig lease, then verify-device (ay) + (ak).
- **`strih.lan` must answer IPv4 first (issue 1569, deep review 9.12.2026).** vstack's `JxsSocket` connects
  the FIRST getaddrinfo address and never retries an IPv6 one, so an AAAA answer ordered first keeps the
  link off until camera-box restarts. verify-device (ak) reads `getent ahosts strih.lan` and FAILs it.
- **The E2E burn unit copies the loaded target** (`cambox_jxs_burn_setenv_resolve_cmd`): it passes exactly
  IPv4:port or `strih.lan:<digits>`; any other host is refused, so the burn unit would send NDI only.
- Tests: `tests/python/test_cambox_jxs_target_1387.py` (the resolver over the real and synthetic fact
  files, the drop-in, the gather + verdict on the fake box, `(ay)` executed, the apply on the issue-1407
  fake read-only-root box with a systemctl wrapper modelling the loaded and running environment).

**The jumbo datagram permission (issue 1543, vstack v0.1.35 = vstack#58).**
- `CAMERA_BOX_JXS_DATAGRAM` is a PERMISSION, not a setting: unset or 1472 = today's sender (1472-byte
  datagrams, no probe, the wire byte-identical); 8972 = the sender may TRY 8972-byte datagrams behind a
  DF probe ('P', answered 'A' by a receiver on recv C ABI 9; re-probed every 10 s) and falls back to
  1472 on its own on a lost probe, EMSGSIZE or a loss (back-off 60 s .. 10 min). A receiver on an older
  ABI never answers, so the sender stays on 1472. The receiver needs no setting.
- **The ONE declaration** is `CAMBOX_JXS_JUMBO_SET` in `scripts/lib/cambox-jxs-target.sh` (space-separated
  `camN`, EMPTY committed: owner 8.12.2026, jumbo only where an A/B proved it helps). A lasting choice
  edits the default inside `${CAMBOX_JXS_JUMBO_SET-...}`. An environment value wins, for a one-camera A/B
  through setup-device or `--apply-program`; verify-device must then run with the SAME value, or `(ay)`
  FAILs the camera as hand state (the FAIL line names the set it used). `cambox_jxs_datagram camN` -> 8972
  / 1472; anything but camN words (in the set or as the argument) refuses (rc 1), never a guess.
- The drop-in of a listed camera with a target gains `Environment=CAMERA_BOX_JXS_DATAGRAM=8972` (plus a
  comment line); a 1472 camera's drop-in is byte-identical to the issue-1387 one (no sha churn on the live
  boxes). A `none` camera wants 1472 whatever the set says.
- `(ay)` also grades the loaded and running datagram (unset reads as 1472): a hand 8972 on an undeclared
  camera FAILs, and a runtime drop-in that sets either variable is hand state. `--apply-program` restarts
  camera-box when only the datagram differs (`restarted camera-box (A -> A) (datagram 1472 -> 8972)`) and
  reads both back.
- `:8896/video.json`'s jxs record carries `datagram`, `jumbo_state` (off/try/on, the vstack status-line
  words), `jumbo_ups`, `jumbo_downs`, `jumbo_down_last` (probe-lost / send-refused / loss),
  `probes_sent`, `probes_answered` (`.claude/rules/cambox-video-stats.md`).
- **Cost (vstack#58 table):** 8972-byte datagrams with the per-slice FEC cost +13 to 60 % wire bytes per
  frame (fewer, bigger FEC groups); the packet rate falls ~4x. That is what the A/B must weigh against the
  receivers' rx DMA drops.
- **Needs end to end MTU 9000:** the cambox NIC, every switch on the path (l2mtu + interface/bridge mtu)
  and the strih NIC. Read 8.12.2026: every NIC runs 1500 and no SNV switch sets an mtu (RouterOS CRS3xx
  default l2mtu 1592), so today the probe fails and every camera stays on 1472 even if listed.
- **The receivers need the strih OBS fork on vstack v0.1.35 (recv C ABI 9)** for the probe answer, and
  `net.core.rmem_max` >= 16 MiB (already 128 MiB from the shared OBS-box tuning, pinned by
  `tests/python/test_jxs_receiver_rmem_1543.py`).
- The E2E burn unit (`cambox_jxs_burn_setenv_resolve_cmd`, scripts/lib/program-inputs.sh) copies an 8972
  datagram from the loaded unit as a second `--setenv` word next to the target, so an E2E A/B measures
  what production sends (tests/python/test_program_inputs_1387.py).
- Tests: `tests/python/test_cambox_jxs_jumbo_1543.py` (the declaration, the drop-in, the gather + verdict
  and the apply on the fake read-only-root box whose systemctl models every Environment= assignment;
  each branch proved by a hand mutant).

**The workstation boxes (`scripts/lib/strih-jxs-provision.sh`, sourced by strih-provision.sh).**
- setup-strih step 6, ONE call (`strih_jxs_provision`, setup-strih is at its 1000-line budget):
  - installs `scripts/obs_jxs_inputs.py` to `/usr/local/bin` and renders `/opt/camera-box/jxs-seed.json`
    (`strih_jxs_seed_manifest_json`): `JXS camN src` per camera (scene `JXS camN`, port, camera N, the
    camera pin, `genlock_fifo` + `genlock_grid` ON, `jxs_max_bpp` 0 = full quality) on the strih role,
    (issue 1561: the program entry also carries `"label": "<venue strih STRIH_NDI_PREFIX> program"`,
    `strih_jxs_program_label`; the obs Kamera list shows it (obs#134, `STRIH-SNV program (UDP 7100)`), the
    seeder ignores it, the bundle-state node read reports it as the connection's `label` beside `source` =
    the venue strih NODE (issue 1569: dcontroller draws the map line from `source`, so a label there would
    be a phantom node, like `cam100` was); camera entries carry none)
    `JXS PGM src` (scene `JXS PGM`, the program port, camera = `STRIH_JXS_PROGRAM_STREAM_ID` 100 =
    `CB_JXS_OUT_STREAM_ID_DEFAULT`, the program pin, grid OFF) on the stream role; none declared = no
    manifest;
  - strih role: upserts `~/.config/obs-studio/plugin_config/distroav/jxs-output.json` = enabled +
    `jxs_target` = the VENUE's stream box (the stream-role fact file of the same `STRIH_VENUE`: its
    `STRIH_IP` + `STRIH_JXS_PROGRAM_PORT`, `strih_jxs_program_target`) + `jxs_stream_id` 100. The
    operator's `jxs_bpp_*` / `jxs_pace_mbps` and any other key are KEPT (`jxs_cores` = the OBS mask since issue 1569,
    below); the render of the
    live file is the live file byte-for-byte (147 bytes). A `jxs_cores` the removed issue-1485 Dante CPU
    reservation derived (it still equals its `jxs_cores_derived` record) is reset to `""` and the record
    dropped (`strih-dante-input.md`). Root works in the user's tree, so a symlinked
    file is REFUSED, every read is O_NOFOLLOW + a regular-file check, and an unparseable file is moved
    aside with `mv -T` (never copied through a planted link), then rewritten. A venue with no program
    port gets an ENABLED file disabled (`"enabled": false`, every other key kept) so setup converges to
    what verify grades; anything else is left alone. Written through `obs_box_write_if_changed` as the
    desktop user, 0644. The plugin reads it at the next OBS start.
- `strih-obs-start.sh` runs `obs_jxs_inputs.py --bootstrap` after the strih_scenes seed when the
  manifest exists, best effort (a WARN never stops OBS):
  - an existing JPEG XS input gets ONE `SetInputSettings` overlay of the declared keys that differ
    (update-only; a matching input is a pure read). A `jxs_port` + `jxs_camera` pair that names ANOTHER
    declared camera is the operator's pick and is kept (section "The Kamera list" below);
  - an ABSENT input is created in its own holding scene `JXS camN` / `JXS PGM` (the slice-2/3 runbook
    shape), never in an operator scene: `Cam N`, `Moderatori`, `MULTIVIEW` and `PRO` are the operator's
    arrangement, and no tool writes the production scene;
  - an input of another kind under the declared name is never touched (reported);
  - `genlock_burn` is never written (the burn sweeps own it, TEST mode turns it on);
  - nothing is written while OBS streams or records, or when that cannot be read (`obs_live`): a
    latency never changes on air (owner rule); at the launch nothing is live yet;
  - **pin ownership:** the declared pin is the FACT. A tool that writes another pin onto a JPEG XS
    input over WS (an E2E measurement profile with `STREAM_PROG_SOURCE="JXS PGM src"`, a hand
    calibration) is reverted at the next OBS start; a new pin is a fact change.
- verify-strih item 49 gained `strih_jxs_config_verify_row "$USER_HOME"` (one line):
  - `(jxs-seed)`: the installed manifest = the facts' render, the installed seeder = the checkout's;
  - `(jxs-inputs)` + `(jxs-place)`: `obs_jxs_inputs.py --verify` against the FACTS' render over
    obs-websocket (verify-strih's `WS_HOST`; `STRIH_JXS_OBS_PORT` is the test seam): every declared
    input present, of the kind, the declared settings (EFFECTIVE = the kind's defaults under the explicit
    ones: a live input whose `genlock_grid` sits at its default true reads on); a report-only NOTE names
    the scenes it is shown in; an unreachable websocket is a NOTE only while no obs process runs
    (`strih_operator_obs_running`, the studio-mode row's rule), else a FAIL;
  - `(jxs-output-live)` (strih role, `--output-target`): the RUNNING `camera-box JPEG XS program` output
    exists, is active and runs the derived target + stream id (`GetOutputStatus` / `GetOutputSettings`):
    a stopped output or a WS re-target lives in OBS only, the file cannot show it;
  - `(jxs-output)` (strih role): the file reads `enabled true`, the derived target, stream id 100; a
    hand-enabled file on a venue that declares no program FAILs (setup step 6 disables it).
- Read-only check of the live boxes on 31.10.2026: `obs_jxs_inputs.py --verify` from dev1 against
  strih-snv and stream-snv PASSes every input with the declared facts, so the first setup-strih run there
  is a pure read for the inputs; jxs-output.json on strih-snv loses its issue-1485 derived `jxs_cores`
  (+ `jxs_cores_derived`) once, then reads `unchanged`.
- Tests: `tests/python/test_strih_jxs_provision_1387.py` (the facts + validator, the manifest, the
  program target, the output render, step 6 end to end on temp paths, the verify rows, the wiring and
  budgets), `tests/python/test_obs_jxs_inputs_1387.py` (the seeder against a fake obs-websocket, the
  kind and keys pinned to jxs-source.cpp).

### Supervisor apply (the lane was code-only)

1. Camboxes cam2 / cam3 / cam5 (no E2E holding the rig lease, never a reboot):
   `prog="$(mktemp)"; bash scripts/lib/cambox-jxs-target.sh --apply-program camN > "$prog"` (read it: the
   target is baked in), then `sshpass -p "$DEVICE_ROOT_PW" ssh -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null root@<camN> bash -s < "$prog"`
   -> `PLAN (...): ... drop-in write; runtime drop-ins: .../jxs.conf; camera-box runs 10.77.9.202:700N`,
   the verified close, `removed the runtime drop-in`, `camera-box already runs the declared target -- not
   restarted`, `READBACK (...): OK`. A `NOTE: ... also sets ...` line names any other hand knob the removed
   runtime file carried (a slice-1 `CAMERA_BOX_JXS_BPP` etc.): it is dropped with it. `rm -f "$prog"`.
   Then `./scripts/verify-device.sh CAMn`: `(ay)` PASS.
2. strih-snv + stream-snv: the next genlock deploy runs setup-strih (or `sudo ./scripts/setup-strih.sh
   --box <box>` from a checkout): step 6 prints `jxs-seed.json written` and, the first time,
   `jxs-output.json written` on strih-snv (the issue-1485 derived `jxs_cores` reset to every CPU;
   `unchanged` after that; the running output takes it at its next Stop/StartOutput). The inputs are healed at the next OBS start (a pure read on the live state: every live
   input already matches); a hand `python3 /usr/local/bin/obs_jxs_inputs.py --bootstrap` refuses every
   write while OBS streams or records. The saved collection gets the 36 ms pin when OBS next saves it
   (on exit).
3. `sudo ./scripts/verify-strih.sh --box <box>`: `(jxs-seed)`, `(jxs-inputs)` and (strih) `(jxs-output-live)`
   + `(jxs-output)` PASS.
4. After the stream A/V re-measure: change `STRIH_JXS_PROGRAM_PIN_MS` in `stream-snv.env`, merge, re-run
   setup-strih on stream-snv, restart its OBS while it is off air (the pin is written at the launch,
   never on air); never a WS-only pin change (the seeder heals it back at the next OBS start).

## Every JPEG XS input takes only its declared sender (issue 1561, obs#134 / vstack#47)

Owner 28.11.2026: the stream's program must come from strih, "nie zo vzduchu nejaka cudna camera 100". vstack v0.1.28
(receiver ABI 8) drops every datagram from another address than the receiver's expected sender (`cbjxs_set_sender`) and
counts it (`foreign_sender`); obs v0.4.77 hands it the source setting `jxs_sender` (IPv4, "" = any) and logs it.

- **The fact:** each seed manifest entry carries `settings.jxs_sender` (`_strih_jxs_entry`'s SENDER, from
  `scripts/lib/strih-jxs-sender.sh`): the program input = the venue strih's `STRIH_IP` (`strih_jxs_program_sender`
  over `strih_jxs_venue_strih_fact`, rc 1 by name for a venue with no strih or two: never a guessed sender); a camera
  input = `strih_jxs_camera_sender`, behind the switch below: with it `on` = its cambox's `camera_resolve` address (the
  static IP setup-device STEP 2 gives the box; the PP LAN 10.77.8.0/23 holds the cameras' 10.77.9.6N too, dev1's
  10.76.x is a NAT view), rc 1 by name for a camera camera_resolve does not know (camera-set.sh is sourced in a subshell
  with an explicit set: no NOTE, no fact read); with it `off` = "" (any sender). `obs_jxs_inputs.py` has one string key (`STRING_KEYS`): `parse_manifest`
  takes an ASCII dotted IPv4 (not 0.0.0.0) or "", `setting_diffs` grades it, the launch seed heals it, `(jxs-inputs)`
  FAILs a missing or wrong one. The summary row ends `sender <ip>` / `any sender`.
- **The camera binding ships ON since obs v0.4.86: the box fact `STRIH_JXS_CAMERA_SENDER_BIND`** (`on` | `off`, the last
  key of the fact list, validated in `strih_box_jxs_link_facts_ok`). It was `off` from 10.12. to 16.12.2026 because an
  older obs moved only the port and the camera on a Kamera pick, so the picked camera stayed black. `off`: the strih
  camera inputs render `jxs_sender: ""`, the launch seed and rig-mode's `--enforce-mapping` write it over an address, and
  the `(jxs-sender)` row is a NOTE (FAIL while the running OBS still takes one address only). Set it only for an obs
  before v0.4.86. The stream's program input has no pick and keeps its binding whatever the fact says.
- **The pick:** obs's Kamera list writes `jxs_port`, `jxs_camera` and the picked manifest entry's `jxs_sender`. Seen live on
  strih-snv 16.12.2026 in the source's window: CAM5 -> CAM3 moved the address 10.77.9.65 -> 10.77.9.63 with the picture,
  Cancel put CAM5 back. An input that shows another declared camera wants THAT camera's sender (`wanted_settings`), so
  the launch seed keeps a pick, and `--enforce-mapping` (rig-mode TEST / EVENT) puts the declared triple back
  (`MAPPING_KEYS`, lines `... on CAM2 (UDP 7002) from 10.77.9.62`).
- **The live counter + gate (owner 8.12.2026: a feature works only with a live counter showing it ON and a gate that
  FAILs when it is off):** verify item 49's `(jxs-sender)` row per declared input (`strih_jxs_sender_verify_row`, on
  the item-49 config line). The newest `jxs-source '<name>': takes datagrams only from <ip> (vstack#47, obs#134)` line of
  the running OBS log must name the sender the input must take (a `from any sender` line, another address, a newer
  `sender "..." refused` line or no line FAILs), and `foreign_sender` summed over the input's last `STRIH_JXS_WINDOWS`
  (12) window lines must be 0. The sender it must take is its declared one, or, while its newest window's `camera=`
  is ANOTHER declared camera (a pick the launch seed healed), that camera's declared sender: a healed pick PASSes
  naming the pick, a live one FAILs. A window line without `foreign_sender=` (an OBS before v0.4.77) FAILs; an input
  that writes no window line is a NOTE (the lost-slices row grades it); an input the facts give "" is a NOTE. The log
  is read ONCE for every input: `strih_jxs_lost_summary`'s mode `sender` (strih-jxs-verify.sh) appends
  `<foreign>|<binding>|<camera>` to its `frames` fields, the lost-slices row's own pass and rules.
- **The node read** (`bundle_state_video.JXS_SRC_SUMMED`) sums `foreign_sender` into the connection's
  `jxs_foreign_sender`: the counter on `:8899/video-connections.json`. The loss pager (`obs_loss_decision.py`) does not
  gate it: a dropped stranger's datagram costs our picture nothing.
- **The E2E continuity gates do not gate it** (`INPUT_GATED` / `JXS_GATED` keep `foreign`): their fixtures render the
  window lines from the vendored C, which predates the key, so a gated token there would read every fixture UNKNOWN.
- **Rollout (supervisor, off air, one box at a time):** the live inputs carry no `jxs_sender` until the launch seed
  runs with the new manifest, so after the merge `(jxs-inputs)` and the E2E `[4i/8jxs]` preflight FAIL until it has.
  1. **Prove each sender address BEFORE arming** (a filter armed with a wrong address blacks a broadcast input): on
     the stream box `sudo timeout 10 tcpdump -p -n -c1 -i <rig nic> udp dst port <STRIH_JXS_PROGRAM_PORT>` (`-p`: no
     promiscuous mode on a broadcast NIC, the datagrams are unicast to the box) must show the
     source = its venue strih's `STRIH_IP`; on the strih (only once the camera binding is switched `on`) the same per `STRIH_JXS_CAMERAS` port must show that
     cambox's `camera_resolve` address. A mismatch is a fact to fix first, never an armed filter.
  2. setup-strih step 6 on EVERY box (the stream boxes too), then an OBS restart there: the launch seed writes
     `jxs_sender`. rig-mode TEST / EVENT's `--enforce-mapping` writes it on the STRIH only (`jxs_mapping_enforce` dials
     STRIH_IP); the stream's `JXS PGM src` is healed only by its own step 6 + OBS restart (or a hand
     `obs_jxs_inputs.py --bootstrap` off air). The release E2E's `[4i/8jxs]` therefore needs step 6 on the stream box
     from the release head first.
  3. verify-strih item 49 on each box: `(jxs-inputs)` + `(jxs-sender)` PASS.
- **A renumber now couples the boxes** (issue 1584 moves the SNV PCs to new fixed addresses): the stream's program
  filter follows its venue strih's `STRIH_IP`, a strih's camera filters follow `camera_resolve`. Renumber a strih =
  re-seed its stream box (step 6 + OBS restart) in the same window, or the stream program stays black; renumber a
  cambox = re-seed its strih the same way. Write that step into the renumber runbook.
- Tests: `tests/python/test_jxs_sender_1561.py`.

## The program sender's priority + EEVDF slice (issue 1553, vstack#45 / obs#124)

The strih's program output sends on ONE packet thread, `jxs-send`; on strih-snv it waited ~4.9 ms of every frame on the
run queue (vstack#45; a manual `nice -5` cut the wait 14.6 % -> 7.9 %, dropped_busy 1 -> 0). Owner ROZHODNUTE
1.12.2026: these boxes must get the most out of the hardware, so the box grants the privilege.
`scripts/lib/strih-jxs-send-sched.sh`:

- **Two facts** (strih role; `none` on the stream role, the same on SNV and PP): `STRIH_JXS_SEND_NICE=-5`,
  `STRIH_JXS_SEND_SLICE_100US=3` (0.3 ms, vstack#45's suggested start). Validated by `strih_box_jxs_send_facts_ok`
  (`scripts/lib/strih-box-jxs-resend-facts.sh`: nice -20..19, slice 0..255, digit sets spelled out).
- **Step 6** writes `send_nice`, `send_slice_100us` and `send_fifo_prio: 0` into jxs-output.json
  (`strih_jxs_output_render`'s 8th + 9th arguments; FIFO stays 0: issue 1357, rtprio OFF on every box; obs reads the
  three keys at the output's start and names them on its `started --` line). Then `strih_jxs_send_nice_grant_apply`
  (on EVERY role, so a stream box loses our file): `/etc/security/limits.d/95-<box>-jxs-send-nice.conf` =
  `<user>   -   nice   -5` (soft = hard, root:root 0644 through the baseline's ONE writer `obs_box_write_if_changed`;
  never matches the retired `95-*-genlock-rtprio.conf` glob), and `prlimit --pid <user@<uid> MainPID>
  --nice=25:<hard>` (the soft limit up to 20 - nice, the hard one kept when it already holds that: a raise never
  lowers a limit; `unlimited` counts as enough; a failure is a WARN). Why both: OBS is the `--user`
  unit strih-obs.service, so it inherits `user@<uid>.service`'s limits, which pam_limits (the systemd-user PAM stack)
  sets only when that manager starts (boot: the operator lingers, the strih-linux-provisioning GOTCHA 2); the prlimit
  raise lets the next OBS start take it without a reboot. Seams `STRIH_JXS_LIMITS_DIR` (defaults to the baseline's
  `OBS_BOX_LIMITS_DIR`), `STRIH_JXS_USER_MANAGER_PID`, `STRIH_JXS_GRANT_OWNER`. The loader checks every JPEG XS link
  fact through one call, `strih_box_jxs_link_facts_ok`.
- **Verify item 49** (`strih_jxs_send_sched_rows`, strih role with an enabled output, beside `(jxs-cores)` /
  `(jxs-resend)`): `(jxs-send-sched)` the file's three keys = the facts / 0; `(jxs-send-grant)` the grant = its
  render (for the home owner); `(jxs-send-live)` = the LIVE counter: the running OBS's `Max nice priority` >= 20 - nice,
  and every `jxs-send` thread (`/proc/<obs>/task/*/comm`) at `policy 0`, `prio` 120 + nice and `se.slice` = slice x
  100000 ns in its `sched` file. No jxs-send thread while OBS runs FAILs; no OBS is a NOTE. Seams `STRIH_JXS_PROC`,
  `STRIH_JXS_OBS_PID`. The sender's own lines (`jxs-output: jxs send: jxs-send nice -5 (vstack#45)`, `... EEVDF slice
  300 us (vstack#45)`, or a WARN naming a refusal) are in the OBS log for a human read.
- **Supervisor apply (after the release, both strih boxes, off air):** setup-strih step 6 (prints the grant written
  and `raised user@1000.service ... RLIMIT_NICE`), then restart strih-obs.service, then verify-strih item 49: the three
  `(jxs-send-*)` rows PASS. An OBS restarted before the raise FAILs `(jxs-send-live)` with its RLIMIT_NICE named.
- Tests: `tests/python/test_jxs_send_sched_1553.py` (fake id / systemctl / prlimit on PATH, a fake /proc tree).
- **Every OBS box gets the grant (issue 1637).** obs v0.4.91+ raises its own threads to nice -5 on EVERY box (Dante
  `thread_nice`, the JPEG XS source `jxs_nice`, the graphics thread, v0.4.94 the encoder `encoder_nice`). With the grant
  tied to `STRIH_JXS_SEND_NICE` (`none` on the stream role) stream-snv's OBS ran at RLIMIT_NICE 0 and refused them all
  (E2E 50724350032: its Dante pump missed 9 blocks late, strih at -5 none). The grant now allows the lower of the lib
  constant `STRIH_OBS_THREAD_NICE` (-5, moves with the obs pin, never a box fact) and a numeric send nice
  (`strih_obs_nice_grant_nice`), same file, every role. Verify item 49's `(obs-nice-grant)` + `(obs-nice-live)`
  (`strih_obs_nice_rows "$USER_HOME"`, every role) grade the file and the running OBS's limit; the strih-only
  `(jxs-send-sched)` + `(jxs-send-live)` keep the file keys and the live jxs-send thread. A box takes it at its next
  OBS start after step 6 (the prlimit raise of the running user manager).

## The Kamera list: the operator picks the camera (owner 1.11.2026, design 6558038959)

Owner: "to co sa dalo povodne v obs vybrat ze ktory ndi stream do ktorej sceny tak teraz to uz nejde".

- **The list.** `camera_box_jxs_source` has a first property `jxs_pick` "Kamera" (string list). Items:
  - one per camera `/opt/camera-box/jxs-seed.json` declares, label `CAM<N> (UDP <port>)`, value
    `<port>:<camera>`;
  - then `Vlastné (UDP port a Camera id nižšie)` (value `custom`), which leaves the two raw numbers to
    the operator.
  Picking a camera writes `jxs_port` + `jxs_camera` (its modified callback, then a refresh). The
  receiver reads only the pair, so `jxs_pick` is a view of it.
- **Why the pick is re-derived when the properties open.** `obs_source_properties` runs every modified
  callback once with the input's settings right after `get_properties`. A stale pick (the pair was
  changed by the seeder, rig-mode or a WS write) would write its old pair back on a mere open.
  - The properties view also applies the FIRST item on its own when the stored value is not in the
    list (`AddList`, `idx == -1`).
  - So `jxs_pick_list` sets the pick from the pair first: the pair's value when it is listed, else
    `custom` (`cb_jxs_pick_shown`). The shown value is always an item of the list.
- **The pure helpers** (`jxs-source-decide.h`): `cb_jxs_pick_value` / `_label` / `_parse` / `_shown`.
  The parse takes exactly `<port>:<camera>`: ASCII digits, no sign, no leading zero, a digit cap,
  port 1..65535, camera 0..255.
- **The manifest** is read with `obs_data_create_from_json_file`. A missing or unparseable file gives
  only the custom entry, never a crash. A pair is listed once.
- **Limit (by design).** A UDP port binds one input, so two inputs on one camera leave the second one
  black. Its state-table row then reads `UDP <p>, camera <c>: cannot listen (<error>)` in the status
  bar tooltip. One camera in two scenes = the same input added to both scenes.
- **The seeder.** `--bootstrap` keeps a pair that is ANOTHER declared camera's (`picked_camera`). It
  heals an undeclared or mixed pair and every other key. `--verify` adds a `(jxs-pick)` NOTE (never a
  FAIL) naming the camera shown, its declared one, and any other input on the same port.
- **rig-mode puts the 1:1 mapping back** (the NDI issue-399 parity). TEST and EVENT call
  `jxs_mapping_enforce <mode> "$STRIH_IP" "$OBS_WS_PASSWORD"` (`scripts/lib/jxs-mapping-enforce.sh`)
  right after the strih NDI mapping.
  - The lib finds the strih-ROLE fact file whose `STRIH_IP` is that address and renders its manifest
    with `strih_jxs_seed_manifest_json` (dev1 has no `/opt/camera-box`).
  - It then runs `obs_jxs_inputs.py --enforce-mapping`: ONE overlay of the pair keys that differ, a
    read-back, nothing while OBS streams or records, no create and no other key.
  - Exit codes: 3 = a mapping not proven, 1 = OBS unreachable, 2 = a bad manifest.
  - No strih at the address, or a strih that declares none, is a NOTE and rc 0.
  - The rc is recorded (`_jxsmap_rc`), warned by name and folded into the exit: an EVENT RESULT line,
    the Discord ⚠️ line `nastavenie JPEG XS kamier na strihu`, and a TEST RESULT line before the
    "WHOLE CHAIN" verdict.
- **Tests.**
  - `tests/distroav_jxs_pick_1387.rs`: the helpers' truth table, and the dropdown block LIFTED out of
    the source and run against a fake libobs `obs_data` (every reference released), plus the anchors.
  - `tests/python/test_jxs_camera_pick_1387.py`: the seeder, verify, enforce + CLI, the lib with a
    fake seeder, and the mode bodies through the issue-1407 harness.
- **Deploy:** a vendored DistroAV change, so the FULL strih bundle on strih-snv. Then check by hand:
  open a `JXS camN src` properties dialog, read the list, pick another camera, and read the
  `listening on UDP` line in the OBS log.

## The E2E, rig-mode TEST and the soak measure the JPEG XS path (design 6558387590, its slice 1b)

The full-path E2E had never run on the JPEG XS rig: its burns, pins and checks named `NDI camN` /
`NDI 2ME PGM`, which are not on air there (the scenes show `JXS camN src` / `JXS PGM src`).

- **ONE resolver, the facts decide** (`scripts/lib/program-inputs.sh`, `program_inputs_resolve STRIH
  STREAM [SOURCE_CAM]`). The host -> box is `obs_fleet_name_for_host` + a fact file named after it.
  - The strih's `STRIH_JXS_CAMERAS` covers EVERY `STRIH_CAMERAS` camera and the stream declares a
    `STRIH_JXS_PROGRAM_PORT` -> `E2E_PROGRAM_PATH=jxs`, `CAMERA_STRIH_JXS_SET` (cam names),
    `STRIH_PROG_SOURCE` (`JXS camN src` of the source camera), `STREAM_PROG_SOURCE` (`JXS PGM src`),
    plus `PROGRAM_INPUTS_STRIH_BOX` / `_STREAM_BOX` / `_STREAM_PIN_MS`.
  - Neither box declares JPEG XS (PP, a Windows box with no fact file) -> `ndi`: nothing preset, the
    callers' own NDI defaults fire, every list byte-identical.
  - Anything between (an NDI camera beside JPEG XS ones, a JPEG XS strih with a stream that receives
    no JPEG XS program, the reverse) is a MIXED venue: refused, naming the cameras / the box.
  - Each variable is set only when UNSET (an env override wins); an `E2E_PROGRAM_PATH` the facts
    contradict refuses. `program_path_ndi` is true when nothing resolved (the pre-1387 shape).
- **The one naming rule** `strih_jxs_input_name` lives in `strih-box-facts.sh` (moved from
  strih-jxs-provision.sh; the seed manifest still uses it). camera-set.sh's `camera_strih_input camN`
  returns the JPEG XS name for a camera in `CAMERA_STRIH_JXS_SET`, else `NDI camN`; the four CSV
  helpers (`camera_active_ndi_sources_csv`, `camera_align_ndi_sources_csv`, both `_excluding_csv`)
  follow it under their old names, so the frozen gate, the settle-wait, the freeze watch and the
  sweeps read the measured inputs.
- **recording-e2e.sh:** the resolve right after `STRIH_LX_GATE_PREFIX` (exit 2 on a refusal, before
  any rig mutation), together with `program_inputs_refuse_ndi_only_optins` (`COLD_CUT_BYPASS_CAM`,
  `MEASUREMENT_EQ=1`, `PRERECORD_PHASE_CALIBRATE=1` refuse on JPEG XS: their pins are facts);
  - both temporary burn units get the camera's own target: `cambox_jxs_burn_setenv_resolve_cmd` reads
    the LOADED camera-box unit's `CAMERA_BOX_JXS_TARGET` (the facts' jxs.conf) into
    `\$CAMBOX_JXS_BURN_SETENV` next to `\$CPU_AFFINITY_BURN_PROPERTY` (IPv4:port only, else a
    WARNING and NDI only), so the burned frame reaches strih over JPEG XS (the burn thread's offer is
    slice 1a);
  - the all-camera burn targets use `camera_strih_input`;
  - the NDI pin steps (the #900 re-anchor, the #893 floor gate, the floor-3 align) carry
    `&& program_path_ndi`;
  - **`[4i/8jxs]`** (`program_inputs_jxs_preflight`, BLOCKING on JPEG XS): `obs_jxs_inputs.py
    --verify` against the facts' manifest (rendered on dev1 with `strih_jxs_seed_manifest_json`) on
    strih + stream, `--output-target` (the venue's program target, stream id 100) on the strih. A
    FAIL row, an unreachable websocket NOTE and a `(jxs-pick)` NOTE (a camera off its declared input:
    the run would measure the wrong camera; `rig-mode.sh test` puts it back) abort; `(jxs-place)` is
    fine. Then (b) `qr_align_pins.py --measure-only` over the active cameras' JPEG XS inputs, saved to
    `jxs-measure-<RUN_ID>.json` and graded COMMON / SPREAD / UNKNOWN -- **REPORT-ONLY**: the measure
    counts 60 fps painter frames while a JPEG XS camera input runs on the 30 fps grid, and no rig run
    has shown how it reads there yet;
  - `program_inputs_rendered_verify` (BLOCKING, before StartRecord, the issue-1204 pattern): the strih
    program scene, every ALL_CAMBOX sweep scene and the stream program scene must render the measured
    input (`obs_phase2.py program-rendered-input --scene`, which descends `Development` -> `PRO`);
    every scene is read before it fails;
  - the #856 A/V apply on JPEG XS is a RECOMMENDATION (`program_inputs_av_pin_hold`, right after the
    issue-1482 feed hold in cleanup): the #1333 split of the FULL raw residual (gain 1.0) from the two
    stream facts, printed as `STRIH_JXS_PROGRAM_PIN_MS=<whole frames>` + `STRIH_PROGRAM_AUDIO_SYNC_MS=<the
    sub-frame rest>` (stderr + `av-sync-jxs-pin-recommendation-<RUN>.txt`), `AV_SYNC_APPLY_OFFSET_MS`
    cleared with a HOLD reason; never a runtime pin OR mbc write (release E2E 47830510677, 7.12.2026,
    wrote mbc 123 -> 94 through the old sub-frame branch). Applying it = the fact change + setup-strih
    on the stream box + an OBS restart off air (runbook step 4 above);
  - the frozen-gate heredoc gets the measured CSV as a 5th argument; a JPEG XS input has no
    `ndi_source_name`, so the painter box is excluded by its CAMERA number (`CAM2 (usb)` -> cam2);
    `frozen-camera-gate.py` maps `JXS camN src` to `Cam N` for its warm-up.
  - mv-reverify: `mv_reverify_input` / `mv_reverify_ndi_cures` (mv-reverify-escalate.sh); detection
    and the received= escalation probe read the measured input; the reattach, the proactive reset and
    the finder heal-wait (NDI `ndi_source_name` cures) are skipped on a JPEG XS input; the strih OBS
    restart stays.
- **rig-mode.sh:** the resolve sits between `STREAM_IP=` and `STRIH_PROG_SOURCE=` (above the source
  guard), so TEST burns follow the JPEG XS inputs; a refusal is a WARNING and the NDI defaults stay
  (an EVENT switch must still run). EVENT item 6 reads `$STREAM_PROG_SOURCE` against the box fact
  `STRIH_JXS_PROGRAM_PIN_MS` on JPEG XS (av-sync-last.json on NDI). `jxs_live` and
  `jxs_mapping_enforce` are unchanged.
- **av-soak.sh:** resolves once (`die 3` on a refusal); each camera's input is `camera_strih_input`
  unless `AV_SOAK_STRIH_INPUT_FMT` is set; `STREAM_PROG_SOURCE` still overrides.
- **Stays NDI on purpose:** the issue-399 NDI mapping, the NDI cadence heal, the #924 per-input burn
  clears (the `sweep-off` covers JPEG XS) and imag -- the backup path's health.
- **Testing gotcha:** never `strih_box_known | grep -qxF` under a caller's pipefail: grep's early
  exit SIGPIPEs the lister and a found box reads as missing (a parallel-run flake; the test pads the
  fact dir with 8000 names to make it certain). The lib tests a file instead.
- Tests: `tests/python/test_program_inputs_1387.py` (every function under `set -euo pipefail`, the
  resolver over real + edited fact files, fakes for obs_jxs_inputs / qr_align_pins / obs_phase2 /
  systemctl / systemd-run, the frozen heredoc run, rig-mode sourced, the e2e wiring).
- **Live acceptance (supervisor, SNV, TEST mode):** the E2E log reads `[program-inputs] ... the jxs
  path`, one `[jxs-burn] camN: the burn unit sends JPEG XS to <strih>:<port>` per camera, the
  `[4i/8jxs]` PASS rows, the `(b) REPORT-ONLY` verdict (record it: flipping (b) to blocking needs it),
  four `[rendered-inputs]` lines, and the strih + stream recordings decode the camera burns +
  911002 / 911004. Open: (b) blocking.

## The E2E's BLOCKING JPEG XS link continuity gate (design 6558387590, its slice 2)

Every JPEG XS link the run measures must lose nothing over the recording window, the
program-audio continuity gate's shape (`obs-vban-receive.md`). A concealed slice is a LOST slice
(the owner's 23.10.2026 audio ruling): concealment hides it on screen, never in the verdict.

- **The decision** is the pure `scripts/jxs_link_continuity.py` (pytest
  `tests/python/test_jxs_link_continuity_1387.py`, every line rendered from the SHIPPED C format
  strings by `tests/python/jxs_link_fakes_1387.py`). Per link, from the 5 s window lines (every count
  a per-window DELTA):
  - which windows count: the first written after the START byte mark through the first written at
    or after the STOP mark (the window straddling each edge is counted: one window of slack);
  - inputs (`jxs-source '<name>'`): `lost_slices + concealed + undecodable + dropped_unread + foreign`
    must be 0, and `reopens` 0 (a reopen restarts the receiver's counters: what came before it was
    never counted);
  - the strih program output (`jxs-output 'camera-box JPEG XS program'`, the name imported from
    `obs_jxs_inputs.OUTPUT_NAME`): `dropped_busy + not_taken + refused + send_errors + encode_errors`
    must be 0;
  - coverage: no counted window with `frames=0`; no gap over `GAP_MAX_S` (one period + 1 s) between
    two window lines from the last one before the start to the closing one; a link with no window
    before the start may begin up to one window late, one with no closing window (once the log went
    on) may end up to one window early; a hole event of the link inside the window FAILS (`not
    connected`, `receiver failed`, `listening on UDP`, `cannot listen`, `settings changed --
    reopening`; the output's `started --`, `stopped`, `cannot start the sender`, `did not start`);
  - report-only: `fec_repaired` (rebuilt, nothing lost), `decoder_reopens` (a bpp step), `reports`,
    `report_errors`, the output's `stamp_dup` / `offered` / `taken` / `fec_sent`, the lowest fps;
  - UNKNOWN (fails the run): no window line of the link in the window (the link is missing), a gated
    token absent, an unreadable box, a missing mark, a new log after the start (OBS restarted), a log
    shorter than the stop mark. `retryable` = the closing window is not in the log yet.
  The block `jxs_link_continuity` = every link's result; FAIL wins over UNKNOWN, PASS only when all
  passed. Midnight is the program-audio module's `file_order_times`.
- **The E2E side** is `scripts/lib/jxs-link-continuity.sh` (pytest
  `tests/python/test_jxs_link_continuity_e2e_1387.py`: a fake READ_CMD RUNS the real remote text in a
  fake home per host). Both functions do nothing on the NDI path (`program_path_ndi`).
  - `jxs_link_continuity_mark start|stop DIR STRIH STREAM` sits right after each program-audio mark;
    per box `<newest log name>\t<size in bytes>\t<newest HH:MM:SS.mmm>`, fail-open (a missing mark is
    UNKNOWN at the gate).
  - `jxs_link_continuity_gate HERE STRIH STREAM DIR VERDICT` in BOTH tails right after the YouTube gate
    line, folded `if ! ...; then [ "$GATE" -ne 0 ] || GATE=1; fi`. It reads per box the bytes
    `[start - LOOKBACK, stop + CLOSE)` (256 KiB each by default), merges the block into the verdict
    JSON and retries (bounded, 60 s) while a closing window is not in the log yet.
  - **BOUNDED, never a whole-log read** (owner 1.11.2026): a mark is `stat -c %s` + a 64 KiB `tail -c`
    seek, never `wc -l` (the line-count readers `strih_log_line_count` / the program-audio mark scan the
    whole file on the box); the read is `nice -n 19 tail -c +N | head -c LEN | grep -a -b` of the JPEG XS
    lines, so only those lines and their byte offsets leave the box. A read cut mid-line (the first
    line at a nonzero FROM, the last one at the cap or at the file's end) is dropped.
  - Transport: `stream_box_exec` for BOTH boxes (plain ssh by the obs-fleet class), `timeout`-bounded;
    a Windows-class box is UNKNOWN before any contact (no JPEG XS there). Credentials
    STRIH_USER/STRIH_PW, STREAM_USER/STREAM_PW.
  - Measured inputs: ALL_CAMBOX = every active camera on `CAMERA_STRIH_JXS_SET`
    (`camera_active_excluding "$PREFLIGHT_EXCLUDED_CAMS"` + `camera_strih_input`, cam2 included: its
    burn unit sends JPEG XS too); single camera = `STRIH_PROG_SOURCE`; stream = `STREAM_PROG_SOURCE`.
    No input resolved on a box = UNKNOWN.
- **The report** (`scripts/e2e_report_jxs_link.py`, pytest `tests/python/test_e2e_report_jxs_link_1387.py`):
  `_run_passed` reads the block; the summary names each failing link (`strih vstup 'JXS cam3 src':
  concealed +1 (zamaskované = STRATENÉ)`) or `NEOVERENÉ = ZLYHANIE`; the full report has a
  `📡 Kontinuita JPEG XS liniek` section with one line per link. A PASS block keeps the 3-line PASS.
- The 703 byte window (merge -> `exit "$GATE"`): 12608 of 14000 bytes after this gate.
- **Known limits:** the camera senders' own `jxs send` counters are not read (one more ssh per camera);
  a whole frame whose every datagram was lost never reaches the assembler, so no input counter sees it
  (the genlock FIFO's `stamp_gap` does); `not_taken` also counts an OFF-GRID frame, so a strih canvas
  above 30 fps would read every second frame as a loss (strih-snv runs 30 fps); `stamp_dup` (two
  frames in one slot after a render lag: the slot before had none) is report-only; a reopen just
  before the start reads as a gap into the first counted window (conservative).
- **Live acceptance (supervisor, SNV, TEST mode):** the E2E log reads two `[jxs-link] ... window start
  mark = byte N` lines (strih + stream) before `[5/8]`, two `stop` lines after StopRecord, and after the
  merge `JPEG XS link continuity: PASS` with one line per camera link, the output and `JXS PGM src`;
  the verdict JSON carries `jxs_link_continuity`.

## Design 6558387590 slice 3: the report, the handover check and the frozen-input watchdog follow the resolver

- **The report** (`e2e_discord_report.py`): recording-e2e.sh hands what the resolver set through the
  existing `e2e_discord_report_send` call (args 8-11: `${E2E_PROGRAM_PATH:-ndi}`, the strih + stream
  program inputs, `PROGRAM_INPUTS_STREAM_PIN_MS`; the sender drops an unknown path, a composer usage
  error would cost the whole report). The full report gets a `Merané vstupy (cesta JPEG XS|NDI)` header
  line, `Video sync JPEG XS kamier`, and the stream hold line names the input the pins snapshot READ
  (`latency_pins_snapshot.py --stream-input`, recorded as `stream_hold_source`): on the JPEG XS path it
  is graded against the fact `STRIH_JXS_PROGRAM_PIN_MS`, never av-sync-last.json (the NDI pin's record).
  The per-camera strih cell reads `strih NDI záloha=` there (the snapshot still reads the `NDI camN`
  backups; the JPEG XS camera pin is the one fact). A caller that passes nothing renders as before; the
  phone summary never changes. Tests: `tests/python/test_e2e_report_inputs_1387.py`.
- **The handover check** (`rig-dev-handover-check.sh` item `jxs`, `.claude/rules/rig-dev-handover-check.md`):
  `program_inputs_jxs_box_rows` (program-inputs.sh, sharing `_program_inputs_verify_run` with the
  [4i/8jxs] grade) runs `obs_jxs_inputs.py --verify` against each box's facts render (strih + its program
  output, stream) -> raw rows, or ONE `NONE` row for a box that declares no JPEG XS (never dialled); then
  the EVENT facet (`event_jxs_windows_json`, bounded) on the declaring boxes only. FAIL / `(jxs-pick)` /
  a dead or stale link = FORGOT naming it; unreachable / unread / malformed = UNKNOWN. Tests:
  `tests/python/test_rig_dev_handover_jxs_1387.py`.
- **The frozen-input watchdog** (`.claude/rules/frozen-input-watchdog.md`): its stream instance watches
  the resolved `JXS PGM src`, its strih instance always watches every declared `JXS camN src` beside the
  enumeration (`frozen_input_watch_list`). Tests: `tests/python/test_frozen_input_jxs_1387.py`.
- **Since:** the strih instance's cure text names the JPEG XS cure first (77304b7bb1), and each pass
  reads the receiver log ONCE at nice 19 (`frozen-input-watchdog.md`, issue 1387).
- **Open:** the per-camera strih pins in the report are the NDI backups' (a JPEG XS per-camera pin read
  would need the naming rule in python).

## Supervisor runbook: the saturation test (owner scenario, strih-snv -> stream-snv)

Prerequisite: the FULL strih bundle on strih-snv AND stream-snv from the same CI run (send + receive
ABI 3, report v2), the link up per the slice-3 runbook with `"jxs_pace_mbps": 0` (or the key absent)
in `jxs-output.json`, and the auto bpp settled at 8 (`bpp=8`, `path=clean`, `cong_pct=100`,
`pace_src=receiver-link rx_link_mbps=1000 pace_mbps=900` on strih; `link_mbps=1000` on the stream
source line). Then:

1. On stream-snv start an iperf3 server: `iperf3 -s -1 -p 5299` (one client, then it exits).
2. From dev1 (another port of the rig switch) send INTO stream-snv, which fills stream's receive
   port like a download on the stream PC: `iperf3 -c 10.77.9.204 -p 5299 -t 60 -b 400M`, then
   (restart the server) the same without `-b` for 60 s (TCP saturates the port). A UDP flood
   (`-u -b 700M`) is the harsh, unresponsive case of the bench.
   iperf3 is NOT installed on strih-snv / stream-snv (30.10.2026) and the appliance gets no extra
   package for a test: run a one-shot python TCP sink on stream-snv instead (`socket` bind :5299,
   accept one client, `recv(1 << 20)` until EOF, print bytes/s; started with `nohup` in the MCP
   shell, exits after the client) and a python `sendall` loop of 1 MiB buffers for 60 s on dev1.
   The 30.10.2026 run measured 365 Mb/s alongside the ~600 Mb/s link: one concealed slice at the
   onset, then bpp 8 -> 6 with no further loss, back to 8 about 70 s after the end.
3. Watch, each 5 s window:
   - strih `jxs-output` line: `path=overuse` lines appear and the `jxs send: path overuse ...`
     log line, `cong_pct` drops, `jxs send: bpp 8 -> 7 (congestion; ...)` steps BEFORE any
     `lost_slices` on stream; `fec_repaired` counts the isolated losses it rebuilt;
   - stream `jxs-source 'JXS PGM src'` line: `fps=30.00` the whole time (the picture never goes
     black or freezes), `lost_slices` 0 or a few early windows only, `fec_repaired=`;
   - the stream OBS status bar may read `JPEG XS: DEGRADED` in a lossy window.
4. Stop iperf3. Within ~1-3 min: `path=clean`, `cong_pct=100`, `pace_mbps=900`, and the bpp lines
   climb back to 8 (`clean-20s` steps: each congestion step doubled that level's clean run).
5. `sudo ./scripts/verify-strih.sh --box stream-snv` item 49: `(jxs) 'JXS PGM src': lost_slices=0`
   once a clean minute has passed.
6. Record on the ticket: the iperf3 rate, the first `path overuse` time vs the first `lost_slices`,
   the lowest bpp, fps through the run, and the recovery time. A PP test (strih-pp 2.5 GbE ->
   stream-pp) reads `rx_link_mbps` from its own receiver: no setting to change.

## Encoder cost on the N150 (29.10.2026, comment 6496253608)

`jxs-encode-bench` (`--features jxs`, `vstack:cambox/src/bin/jxs-encode-bench.rs`) runs the sender's own
pipelined session with NO socket, paced at 30 fps or saturated, and prints encode p50/p99/max per
bpp plus the session open/close cost. It touches no device; on a cambox run it from /dev/shm next
to the running camera-box (never stop camera-box for it). Its content is synthetic: `noise`
(every pixel detailed, the entropy coder's worst case) or `smooth`, or `--yuv422p FILE`.

| cam5 N150, cores 0-1, 2 slice threads | 4 bpp | 6 | 8 | 10 | 12 |
|---|---|---|---|---|---|
| noise, 30 fps, p50/p99 ms | 11.5/12.3 | 13.0/14.0 | 13.8/14.8 | 13.4/14.4 | 13.1/13.9 |
| smooth, 30 fps, p50/p99 ms | 9.9/10.4 | 10.2/11.0 | 10.1/10.8 | 10.2/11.2 | 10.1/10.9 |
| noise, saturated fps | 80.8 | 72.8 | 69.5 | - | 71.0 |

- 8 bpp on ONE core: 24.2/25.3 ms. So bpp is NOT the N150's CPU limit up to 12; the 1 GbE wire
  is (8 bpp = ~500 Mb/s, 12 = ~750 Mb/s plus NDI).
- **The 29.10 live "8 bpp = 55.8 ms, 23 fps" was the 400 Mb/s egress pacing**: the live wire read
  381 Mb/s = 23 x 2.07 MB x 8, the send blocked on the paced queue and `encode_ms` includes the
  send. The `SO_MARK 0x1387` exemption removes it.
- The library's knobs (`EncoderTuning`, `None` = its default; the shim passes them through and
  `the_coding_knobs_reach_the_library` proves a bad value is refused by the library): rate
  control 0/2/3, vertical prediction 1/2 and uniform quantization each cost 0.3-1.3 ms more;
  sign handling fast/full doubles the cost; significance coding off saves ~1 ms but codes less
  efficiently. The defaults (rc 1, signs 0, sigf 1, vpred 0, deadzone) stay.
- SCHED_FIFO 50 on an idle core pair: 13.5/14.0 ms vs 13.8/14.8 SCHED_OTHER.
- **The library itself must never set a realtime policy (live 31.10.2026).** Upstream
  `svt_jxs_create_thread` raised every worker to SCHED_FIFO 99 when `geteuid() == 0`; camera-box runs
  as root, so until the vendored patch (CAMERA-BOX-VENDOR.md, pinned by
  `the_vendored_codec_never_raises_its_workers_to_a_realtime_policy`) the cambox encoder ran ABOVE the
  capture thread (four `jxs-feed` threads FF 99 in `ps -L` on cam5, verify-device `(ah)` FAIL on
  cam2/3/5). Every root-run `jxs-encode-bench` number before that patch (the N150 table below, its
  "SCHED_OTHER" row included) was measured with FIFO 99 workers. OBS runs as the desktop user, so the
  strih program output was never affected.
- **The encoder SCHED_FIFO is OPT-IN** (`CAMERA_BOX_JXS_FIFO_PRIO`, `affinity::JXS_ENCODER_FIFO_PRIORITY`
  = 50 is the suggested value, below the capture's 90). The feeder raises itself with
  `affinity::set_current_thread_fifo_inherited` (FIFO WITHOUT reset-on-fork) right before it opens
  a session, so the library's worker threads (created inside the open) inherit it: the ONE
  deliberate exception to the reset-on-fork rule, documented in affinity.rs. `jxs-send` takes the
  same priority (`raise_fifo`) WITH reset-on-fork (`affinity::set_current_thread_fifo_reset_on_fork`,
  it spawns nothing to pass it to): a FIFO encoder beside a SCHED_OTHER packet thread on the same
  cores would delay the previous frame's slices. Why opt-in: (1) the measured gain on an idle
  pair is ~0.8 ms at p99 and the budget has 2x headroom; (2) it puts 6 more SCHED_FIFO threads
  into camera-box (`jxs-feed`, `jxs-send`, 2 slice + init + final), and while a prepared session
  waits for its swap its 4 workers double that, all over verify-device `(ah)`'s ceiling of 4, so
  making it the default needs `(ah)` to count the `jxs-feed`/`jxs-send`-named threads apart (the
  workers carry the feeder's name, inherited) -- a live A/B with the HDMI preview running decides
  it first.
- **The HDMI preview cannot move off the encoder cores without touching capture:** on the 4-core
  cambox core 3 is capture, core 2 the reserved capture-IRQ core that must stay quiet (issues
  1198 / 1367 measured drops with the preview there); 0-1 are the only general cores. Read live
  on cam5 (JXS off, no monitor): capture + every `ndis:*` NDI send thread run on core 3, only four
  light camera-box threads on 0-1, and the preview skips rendering without a monitor. With a
  monitor plugged in, its NDI receive + scale share 0-1 with the encoder; the FIFO opt-in is the
  lever, measured live.

## Build gotchas

- The `jxs` feature needs cmake >= 3.10 and **nasm >= 2.14**. Since issue 1599 only
  vstack's CI and linux-genlock build it (`vstack:cambox/tests/jxs_wiring_1387.rs` pins vstack's). dev1 has no system nasm: point
  `ASM_NASM` at one (an extracted `nasm_*.deb` works) for any `--all-features` / `--features jxs`
  cargo run. A default `cargo build` needs neither.
- The deployed `camera-box-linux-amd64` is vstack's `--features jxs` release build; the fetch refuses one
  without the encoder (`capture-pinned-release.md`).
- The upstream CMake writes its outputs into `<source>/Bin` unless `CMAKE_OUTPUT_DIRECTORY` is
  overridden: `vstack:jxs/sys/csrc/CMakeLists.txt` does, so the vendored tree stays clean.
- A worktree lane cannot type a path containing the word `Source` into a Bash command (the
  isolation guard reads it as `source`): copy/list vendor files from a python script file.

## Testing gotchas (auto bpp)

- **A new `JxsFrame` field goes AFTER `emit_fps` in main.rs's hand-off literal.**
  `vstack:cambox/tests/jxs_wiring_1387.rs` reads only the 400 bytes after `jxs.offer(` for the timecode and
  `emit_fps: send_fps`; a field inserted before them pushed `emit_fps` out of the window.
- **main.rs's `capture_realtime_100ns` is not the capture instant while `phase_lock=stamp`**: it
  is the phase tracker's slot middle (`capture_phase::stamp_instant_100ns`). Anything that needs
  the real capture time builds it from `info.capture_monotonic_100ns` with
  `genlock_stamp::capture_realtime_100ns` (the round-3 review 🔴 of `capture_age_ms`).
- **The live `encode_ms` includes the send.** A paced or full socket shows up there as "encode
  time"; measure the codec alone with `jxs-encode-bench` before calling a bpp a CPU limit.

## Testing gotchas (congestion control, four review rounds)

- **Every congestion-signal test feeds the two ends DIFFERENT frame sets.** The receiver's report
  covers the frames that arrived in its period, the sender's own window is a timecode interval
  around the newest one; they are never the same frames. A test with aligned sets passed the
  p50 (round 2), the jump rebase (round 2) and the date step (round 3) and hid each bug: offset
  the receiver's set by one frame and put the event (a slot crossing, a step) inside a report.
- **Model a clock step where the code reads it:** the receiver's step goes through its
  `WallSteps` (only the frame that arrives across it keeps it), the SENDER's step moves the
  timecode and the own `WallSteps` value, never the own delay (`tx_steps` in the bench).
- **A withheld signal is not a clean one.** Anything the sender declines to judge must HOLD the
  controller (both streaks untouched), never feed its "clean" path.

## Testing gotchas (send pacing)

- **Time a paced send on the SENDING side, with the schedule's own clock.** A reader thread's
  `recv()` return time is late whenever it is descheduled, so a receive-side spread can read
  shorter than the schedule and fail a correct pacer. `monotonic_ns()` before the first send and
  after the last bounds `t1 - t0 >= last departure` exactly (`vstack:jxs/link/src/jxs_send/pacing.rs`).
- **A test of the WIRING must fail without it.** Run the pacing through the real packet thread
  (`vstack:jxs/recv-ffi/tests/send_loopback.rs` at 300 Mb/s, the sender's own `wire_ms_avg`) and mutate the
  call site to `None` once: the wire time must drop below the bound (it read 1.96 vs 26.39 ms).
- **Leave a paced frame headroom against the test's frame spacing** (70 ms for ~29 ms of wire): a
  loaded runner wakes each send late, and two frames backed up read as `dropped_busy`.

## Testing gotchas (slice 2)

- **A test build never uplifts the static library.** `cargo test -p jxs-recv-ffi` leaves it at
  `target/<profile>/deps/libjxs_recv_ffi-<hash>.a`, not `target/<profile>/libjxs_recv_ffi.a`;
  `tests/abi.rs` takes the newest `deps/libjxs_recv_ffi-*.a` next to its own binary.
  `cargo rustc --release -p jxs-recv-ffi --crate-type staticlib -- --print native-static-libs` (the
  strih job's command) does write `target/release/libjxs_recv_ffi.a` and prints the native libs.
- **The DistroAV source gates read the source files at RUN time.** Editing `jxs-source.cpp` or
  `jxs-source-decide.h` while a full `cargo test` is still running fails those tests for the wrong
  reason. Re-run the full suite after the edits.
- The g++ `-fsyntax-only` of `jxs-source.cpp` needs only a two-define stub `obsconfig.h` plus the
  vendored libobs, `vendor/distroav/src` and `vstack:jxs/recv-ffi/include` (it uses `plugin-support.h`'s
  `obs_log`, never the generated `.c`), so it runs in `cargo test` on every push.

## Testing gotchas (the indicator)

- **A squished anchor that spans a wrapped C comment breaks on the comment's ` * ` continuation.**
  `squish()` keeps the `*` that starts a `/* ... */` continuation line, so a needle copied across
  the line break never matches. Anchor on the code around a comment (`*/ jxsWidget = new ...`), or
  on code only.
- **A test that bans a word in a header also reads its comments.** `!hpp.contains("Q_OBJECT")`
  failed on the header's own "No Q_OBJECT" explanation; write such comments without the banned word.
- **`obs_data_create_from_json` never returns NULL for bad JSON**: it returns an empty object and
  logs LOG_ERROR (obs-data.c). A reader that must tell "no table" from "broken table" checks a key
  it always writes (`v` here).
- **A header-only accessor with a function-local static must be `inline`, not `static inline`**,
  or every translation unit gets its own instance. Prove it by linking two TUs that each return
  the address (`tests/genlock_jxs_indicator_1387.rs`).

## Testing gotchas (slice 1b)

- **A debug test races a RELEASE-built codec.** `build.rs` always builds SVT-JPEG-XS Release, while
  the Rust side (the AVX2 conversion included) runs unoptimised under `cargo test`. A 1080p frame
  can then finish encoding before the next one is converted, so "two frames in flight" never
  happens. The in-flight test converts both frames into an `unstarted()` hand-off FIRST, then calls
  `start_threads`: the feeder submits them microseconds apart whatever the build.
- **A loopback receiver drops a whole-frame burst** with the default receive buffer (two 1080p
  frames are ~2 MB). Set `SO_RCVBUF` to 4 MB (dev1's `net.core.rmem_max`) or use smaller frames.
- **Benching:** a throwaway `examples/` file in the worktree, run as
  `cargo build --release --features jxs --example <name>` with `CAMERA_BOX_JXS_CORES=0-1` so the
  encoder gets the cambox's two cores; delete it before committing and before clippy
  `--all-targets`.

## The dev1 budget (slice 1b, 29.10.2026, Ryzen 7 5800X, encoder pinned to cores 0-1)

A throwaway release bench drove the real `JxsSender` to a loopback receiver with 1080p frames.

| | result |
|---|---|
| YUYV -> planar, 1080p | scalar 1.92 ms, AVX2 0.095 ms in cache (0.23-0.27 ms in the live loop), memcpy 0.08 ms |
| 30 fps live shape, 4 / 6 / 8 bpp | fps 30.0, dropped_busy 0, encode 6.6-7.5 ms avg (max 15), first slice 0.32-0.40 ms avg after the hand-off |
| 8 bpp, ONE core | encode 13.8 ms avg (max 19.5), still 30.0 fps |
| saturation, 2 cores, 8 bpp | 154-161 fps, in_flight 2/2 |
| saturation, 1 core, 8 bpp | 80 fps, in_flight 2/2 |

The encode time hardly depends on bpp (4 -> 8: +0.5 ms). The N150 runs a core at roughly half a
5800X core (slice 0: 15.4 ms per frame on ONE slice thread on the N100), so expect ~14-16 ms on
its two cores against the 33.3 ms budget. The first `offer` allocates the picture (~2 ms, once).

## Live acceptance (supervisor; one SNV cambox, rig TEST mode)

1. On strih-snv (or dev1): `jxs-recv-probe --listen 0.0.0.0:7000 --window-s 5`.
2. On the cambox: a RUNTIME drop-in (gone at reboot), then the deploy's restart:
   `systemctl edit --runtime vcapture` -> `[Service]` `Environment=CAMERA_BOX_JXS_TARGET=<strih ip>:7000`.
   Optional in the same drop-in: `Environment=CAMERA_BOX_JXS_BPP=8` (pins 8, auto off) OR
   `Environment=CAMERA_BOX_JXS_BPP_MAX=10` (auto, default 4..=8), `Environment=CAMERA_BOX_JXS_FIFO_PRIO=50`
   (the encoder FIFO A/B) and `Environment=CAMERA_BOX_JXS_CORES=0-1` (must lie inside the
   off-capture cores).
   Journal: `jxs send: link ON to ... (UDP GSO on, egress mark 0x1387: line rate past the NDI
   pacing, ...) -- JPEG XS auto bpp 4..=8 (starts at 4, ...) at 30 fps ...,
   encoder on cores [0, 1] with 2 slice threads (SCHED_OTHER) (capture core Some(3), capture-IRQ
   core Some(2) untouched)`, `encoder open 1920x1080, <bpp> bpp, ..., opened in X ms`, then every
   5 s the status line above, and one `jxs send: bpp A -> B (<reason>; ...)` line per change.
   The auto bpp climbs one step per 10 clean s only while the probe reports (`report_age_s` < 3).
3. Grade: the `Streaming:` line still 60.0 sent with no capture drop; `fps=30.0`, `frames` ~150
   per 5 s, `dropped_busy=0`, `in_flight` max 1-2 of 2, `encode_ms_avg` well under 33.3,
   `first_slice_ms_avg` under ~1 ms; `send_errors=0`; ~250 Mb/s at 4 bpp (~500 at 8) on the
   wire; camera-box CPU; the #1242 stagger line (`max per-frame work` now includes the
   conversion); the probe's `fps=30.00 lost_slices=0` over 10 min, `latency_ms_p50/p99/max`
   (target: near the encode time, slice 1 was 50 ms), `spread_ms`; `--dump-png 3 --dump-skip 300`
   vs the same frame over NDI (detail metric + a crop). Repeat at 6 and 8 bpp. Auto: start the
   probe, read the `bpp A -> B` lines climb 4 -> 8 within ~1 min, then `bpp=8 auto=on`, `fps=30.0`,
   `dropped_busy=0`; `--no-report` on the probe must leave it holding; `--max-bpp 6` must step it
   down to 6 at once (`receiver-cap`).
4. Remove the drop-in and restart: the link is off, the NDI path is byte-identical.

**Before the issue-1387 egress rerun:** the cambox must carry the classful egress tree. Bring it there
with the live apply program in `.claude/rules/cambox-egress-pacing.md` (runbook step 4: one rw window
closed by the verified ro close, then the unit restart and a graded read-back). Read it back on the
box while the link runs:
- `tc filter show dev <if>` -> `... fw ... handle 0x1387 classid 1:2`;
- `tc -s qdisc show dev <if>` -> the `pfifo 20: parent 1:2` `Sent` bytes grow ~250 Mb/s at 4 bpp,
  while the `fq 10: parent 1:1` still counts `throttled` (NDI paced as before);
- the journal's "link ON" line says `egress mark 0x1387`.

Grade the rerun at 4 and 6 bpp. The probe's `spread_ms_p50` should drop from 23 / 33 ms to the
line-rate ~8-12 ms. `first_arrival_ms` should stop wandering. The latency p50 should approach
~15-20 ms. If the spread stays at the paced value, the mark is missing: check the WARN line, then the
`1:2` counters.

## Known limits (slices 1 + 1b)

- **The even slot is the strih's frame only at the production pin.** The strih N==2 conveyor
  presents `grid_floor(T - 50 ms - pin)` (`genlock-n2-grid-conveyor.md`): even 60 fps slots for a
  pin of 1..16 ms (production 3), ODD slots for 17..33 ms. A camera re-pinned past 16 ms by the
  `[4i/8align]` step would put the other frame of each pair on the strih program than the one
  JPEG XS carries; the slice-2 OBS source picks its own frame anyway.
- CAM1 (stagger offset 0) sends its NDI frame ~one conversion later than before (~0.25 ms on dev1).
- The first frame after a geometry change allocates its pictures on the capture thread (~2 ms,
  once).
- One receiver per cambox; only YUYV captures are sent (another format logs one WARN).
- A frame whose slice count (a geometry change) or picture header packet (a bpp change) differs
  from the decoder's restarts it; that frame decodes after its last packet, not slice by slice.
- In burn mode (the E2E's temporary probe unit) NDI and JPEG XS both carry the burned frame
  (slice 1a, "Burn mode" above); the temporary unit gets the camera's own
  `CAMERA_BOX_JXS_TARGET` from its loaded camera-box unit (slice 1b,
  `cambox_jxs_burn_setenv_resolve_cmd`).
- `SO_SNDBUF` asks for 4 MB; the kernel caps it at `net.core.wmem_max` (the "link ON" line logs
  what was granted). A frame is ~1.04 MB, so a small grant makes `send` block the `jxs-send`
  thread (never the capture thread) until the NIC drains it.
- The PNG dump is a stored-deflate writer in `vstack:jxs/link/src/jxs_link/png.rs` (no compression, no
  dependency): the probe needs only the `jxs` feature, not the probe feature's `image` crate.

## One camera, one receive (owner 1.11.2026)

"musi byt bud jedno alebo druhe a nie ze obdiva": a camera in `STRIH_JXS_CAMERAS` normally has no NDI receive, there is
no standing backup receiver (a shown one is the exception, below). `obs_jxs_inputs.py --bootstrap` (every OBS start) clears `NDI cam<N>`'s `ndi_source_name`, never on air
and never while a scene shows that input (the owner's 30.11.2026 decision below);
`--verify` FAILs a twin that still receives (`(jxs-one-input)`, verify item 49); `set-ndi-mapping.py` drops those
cameras from its default map by the box facts, so no mapping, heal or rig-mode run re-arms them. Measured: the three
idle receivers cost 4.3 ms of the 33 ms render budget (26.7 -> 22.4 ms, 1.11.2026).

**The stream program too (owner 31.10.2026, issue 1387 comment 6543644987; issue 1553).** With `JXS PGM src` declared,
the seeder clears the sender of `NDI 2ME PGM` AND sets `ndi_audio: false`, in one write; the input stays as the backup.
- The audio key matters: it defaults to true, and the genlock LOCK check pairs the audio of every audio-enabled
  input. By the code, with no video measurement the offset is 0 minus the pin, and only over 33 ms is DEGRADED: a
  pin of about 1 s is over it, the 3 ms pin isn't. Once video was measured, the kept value is used instead. With
  `ndi_audio: false` the check skips the input.
- Doubt is never a PASS or a write: an unreadable list or input, a twin of another kind, or a JPEG XS input that
  isn't usable (also when this OBS lacks its kind: libobs keeps a placeholder under the same id). For the program
  twin and for a camera twin with a sender also an unreadable scene or group, or a scene that shows the twin, also
  inside a group. For the program twin also an old spelling of its name. Verify FAILs, the seeder refuses. The
  handover check has its own advice for a shown input, because an OBS start and rig-mode keep it.
- **NDI stays usable (owner 30.11.2026, "A").** A camera's NDI input that has a sender and that a scene shows
  (enabled) is the operator's emergency source: an OBS start keeps it, and verify FAILs so it isn't forgotten. The
  camera may then be received both ways. A camera's NDI input no scene shows is stopped; a shown one without a
  sender is fine.
- The E2E session gate grades inputs with audit lines. Turning a receiver off in a running OBS adds underruns
  there; an input without a sender since the OBS start had none (strih-pp, 30.11.2026). The seeder itself can be
  that stop, on the first start after the change or after a collection restore. When the launch log says it stopped
  a twin, check its audit underruns before an E2E; if they grow, restart OBS cleanly off air (the saved sender is
  empty by then).
- Never use `obs_phase2.py idle-receiver` for this: it also turns `genlock_fifo` off, which `strih_scenes.py` FAILs.
  On stream-pp (30.11.2026, pin 3 ms), turning the FIFO back on with no sender after video had been received was
  followed by `DEGRADED / audio_pairing`
  until the sender was restored.

## The StopRecord frame (owner 2.11.2026)

Recording on strih stays NVENC. Tearing it down at StopRecord costs the program one frame (`lagged=1`, `dropped_busy=1`):
3 of 3 stops with NVENC, 0 of 3 with x264, not the graphics lock (holds of 0.01-3.9 ms did not cure it, that fix was
reverted). It does not happen during production, so `jxs_link_continuity.py` accepts at most 1 `dropped_busy` / `not_taken`
over the output's last two windows together (the stop mark comes ~2 s after StopRecord) and reports it as `stop_transient`. The counter stays in the block; everything else
stays RED. The root stays open on the ticket.

**The cause, measured 4.11.2026 (bpftrace on libobs, obs-nvenc and libcuda, 11 tex cycles):** the
TEXTURE NVENC encoder (`obs_nvenc_hevc_tex`) makes the libobs GL context current on a FRESH thread at
both ends: the new `obs gpu encode` thread at StartRecord, the output's stop thread (`audio-io`) inside
`stop_gpu_encode` at StopRecord. On the NVIDIA driver that first `glXMakeContextCurrent` on a thread
takes 52-60 ms, and libobs does it holding the graphics mutex, so the render thread waits ~55 ms
(`GS_ENTER` 51-60 ms on `libobs: graphic`), lags one frame, and libobs hands the output that frame twice
back to back while the previous one still encodes. Stops lagged 8 of 8, the output dropped at 7 of 8;
the start drop is the same stall, rarer (3 of 4 release E2Es, 0 of 11 bench starts). The earlier
"holds of 0.01-3.9 ms" were the holder's time inside the lock; the stall is the MakeCurrent inside
`gs_enter_context` before the hold starts. Each drop also stepped the auto bpp down.

**The fix in this repo:** the strih role records with `obs_nvenc_hevc_soft` (the CUDA NVENC encoder of
the same plugin, hidden in the encoder list, kept by the Settings dialog): the same NVENC hardware and
settings, fed the NV12 program frames libobs already makes for the raw outputs, no GL context. Measured:
6 of 6 cycles + a 180 s recording with 0 dropped_busy and no lag at a stop, recording at 30.00 fps;
the output's `copy_ms_avg` rose ~0.4 ms while recording. Left: the CUDA context create (~150-200 ms at
the start, on the UI thread) slows the render's own MakeCurrent and lagged 1 of 7 starts with no drop.
The libobs-side fix (keep a warm gpu-encode thread, run the gpu-encode free on the graphics thread)
belongs to the obs project. Once a release E2E shows no stop drop, `stop_transient` can go.

## The program link's resend reserve (issue 1553, ROZHODNUTE 7522032124)

Owner rule 30.11.2026: lost data on a link with an approved reserve is re-requested and resent. The
strih -> stream program link's reserve R lives INSIDE the stream box's program pin (the A/V alignment
delay exists anyway), so it adds no latency.
- **R is derived, never a fact:** `strih_jxs_resend_hold_from_pin` (scripts/lib/strih-box-jxs-resend-facts.sh)
  = pin - one frame (33.333 ms) - decode + margin (60 ms), rounded, floor 0, cap 1000 (obs clamps
  `resend_hold_ms` / `jxs_hold_ms` at 1000). stream-snv 893 -> 800, stream-pp 163 -> 70. A strih camera
  pin change never moves it: its A/V is the audio offsets' (issue 1553, ROZHODNUTE 7553152348).
- **ONE switch, on the stream box:** `STRIH_JXS_PROGRAM_RESEND` = on | off on the stream role, `none` on
  the strih (the validator is role-aware). The strih reads the switch and the pin from its venue's stream
  fact file (`strih_jxs_program_target resend` / `pin`), so the two ends can never hold different
  reserves. `strih_jxs_program_resend_hold` gives R on both ends (`none` with no program link, 0 = off).
- **Where it lands:** the strih's jxs-output.json `resend_hold_ms` R + `resend_cap` 512 (setup-strih
  step 6); the stream's `JXS PGM src` `jxs_hold_ms` R (the seed manifest). The camera inputs hold the
  camera link's own reserve (the next section).
- **Off** writes `resend_hold_ms` 0 and REMOVES `resend_cap`: the render takes the value `drop` for a key
  to delete (an empty / `none` value keeps the key as it is).
- **verify item 49:** `(jxs-resend)` grades the strih's file (R + 512, or `0 -` when off: a cap left on an
  off sender FAILs); `(jxs-hold)` grades the stream's running `JXS PGM src` `hold_ms=` and is silent on the
  strih role.
- The vendored jxs-source.cpp predates the pinned obs release's `jxs_hold_ms` (`NEWER_THAN_VENDOR` in
  the key pin test); the release has it.
- **"On" is not "works" (stream-pp, 16.12.2026, owner).** With the pin at 100 the reserve was 7 ms: the resend read on,
  verify passed (7 = 7), and an hour of the service lost 631 pictures (1564 slices asked, 1567 too late). So R under one
  program frame (34 ms) is refused by both ends and by verify (`strih_jxs_program_hold_of_pin`). A reserve is the
  smallest that works (70 ms here); SNV's 800 comes from mbc's latency and is never copied.
- **The cap is sized to the burst:** 679 of 743 damaged pictures were in windows where one frame missed more than 64
  datagrams, so the program link's cap is 512 (`STRIH_JXS_PROGRAM_RESEND_CAP`); the camera link keeps 64.
- `:8899/video-connections.json` carries it per link for dcontroller (`scripts/bundle_state_video.py`): receiver
  `resend_hold_ms`, `jxs_asked_datagrams`, `jxs_asked_slices`, `jxs_recovered`, `jxs_too_late`, `jxs_requests_sent`,
  `jxs_frames_skipped` (pictures of which nothing came; `jxs_dropped_unread` = pictures that came and OBS took too late);
  sender `jxs_resend_requests`, `jxs_resent`, `jxs_resend_missed`, `jxs_resend_capped`. Summed since `counters_since`; a key
  is absent while the log names no number (older build, resend off), never 0.
- **Where was it lost?** The same page's `loss_stages` (`scripts/bundle_state_loss.py`, every Linux OBS box) counts what the
  box itself dropped, with the time: `card` (the PC did not empty the network card in time), `kernel`, `queue` (a program
  did not read its socket in time), `queue_video` (the JPEG XS ones of them). A loss that none of them shows happened
  before the box. Read it before naming a cause: on 16.12.2026 the totals had no times and the cause was guessed three times.
- Judge it on the live window line of `JXS PGM src`: `asked_slices` / `recovered` / `too_late` / `concealed`, and the
  sender's `resent` / `resend_capped`.
- Tests: `tests/python/test_jxs_resend_1553.py`.

## The camera link's resend reserve (issue 1553, vstack#64 in vstack v0.1.40)

The owner's rule for the program link, on the camera -> strih link: lost datagrams are asked again and
resent. A feature counts as working only with a LIVE counter showing it ON and a gate that FAILs when it
is off. vstack v0.1.40's `JxsSender::start_from_env` (the cambox entry) reads
`CAMERA_BOX_JXS_RESEND_HOLD_MS` (unset / 0 = off, over 1000 cut to 1000 with a WARN) and
`CAMERA_BOX_JXS_RESEND_CAP` (unset / 0 = 64, 0..=4096). The `jxs send:` status line's `resend_requests=
resent= resend_missed= resend_capped= resend_fails=` are numbers while the sender resends, `-` while not.
- **R is derived from the strih's camera pin by the program link's rule:** the program input runs the
  genlock grid OFF, so its budget is its pin; the camera inputs run the per-second grid, whose
  stamp-to-present floor is `GENLOCK_N2_AGE_BASE_NS` (50 ms) + the pin (then rounded up to a whole
  frame). `strih_jxs_camera_resend_hold_of` = `strih_jxs_resend_hold_from_pin (50 + pin)`: 70 -> 27 ms,
  the old 36 -> 0. So the owner's one more frame (2.12.2026 "zdvihni") is exactly this reserve.
  `STRIH_JXS_CAMERA_AGE_BASE_MS` is pinned to the vendored libobs define by pytest.
- **ONE switch, on the strih (the receiver):** `STRIH_JXS_CAMERA_RESEND` = on | off on a strih that
  declares `STRIH_JXS_CAMERAS`, `none` otherwise (stream boxes, a strih without cameras). A rig-layout
  fact (`scripts/rig_layout.py` KEYS): strih-pp `on` in `separate`, `none` in `joint`. Off = 0 on both
  ends.
- **The receiver:** every `JXS camN src` in the strih's seed manifest gets `jxs_hold_ms` R
  (`strih_jxs_camera_resend_hold`); `(jxs-inputs)` grades the running input's setting, and verify item 49
  `(jxs-hold)` grades each declared camera input's newest window line `hold_ms=R`
  (`strih_jxs_camera_hold_verify_row`, the strih role only; a camera with no window line is a NOTE).
- **The sender:** `cambox_jxs_resend_hold camN` reads the SAME R from the camera's venue strih fact file
  (the issue-1394 row of `_remote_log_strih_row` carries that file's camera pin and switch), so the two
  ends never disagree. setup-device resolves it with the target and STEP 7 writes
  `Environment=CAMERA_BOX_JXS_RESEND_HOLD_MS=R` + `Environment=CAMERA_BOX_JXS_RESEND_CAP=64` (+ a comment
  line) into jxs.conf; R 0 / none adds nothing, so the issue-1387 / 1543 files stay byte for byte.
  `--apply-program camN` writes it on a live box and restarts camera-box when only the running hold or
  cap differs (`(resend hold+cap 0 - -> 27 64)`), then reads both back.
- **The gate, verify-device `(ay)`:** the drop-in sha (it includes the lines), the loaded and running
  hold + cap (unset = 0 / no cap), a runtime drop-in setting either is hand state, and the LIVE counters:
  the gather reads the newest `jxs send: fps=` line of the RUNNING process (its InvocationID's journal,
  the last 600 lines) and its five resend fields. A declared R > 0 FAILs `-` (the sender does not resend:
  a binary built before vstack v0.1.40, or the hold not loaded) and no live line (the link not connected
  yet, the journal unreadable); a declared 0 FAILs live numbers. A camera with no target is not graded on
  it (no sender without a target).
- **The E2E burn unit** copies the loaded hold + cap (`cambox_jxs_burn_setenv_resolve_cmd`), so the
  measured link resends like production.
- Tests: `tests/python/test_jxs_camera_resend_1553.py` (the facts, the derivation, the vstack constants
  and status-line text read from the pinned tag, the manifest, the verify rows, the drop-in, the gather +
  verdict on the issue-1543 fake box with a fake journal, the apply, the callers, the burn unit).

## Router entry (moved from CLAUDE.md, issue 1552)

- The cambox JPEG XS link beside NDI (issue 1387 slice 1: the vendored SVT-JPEG-XS built by `vstack:jxs/sys` behind the `jxs` feature (cmake + nasm, the deployed artifact carries it), the off-by-default `jxs-send` thread fed after the NDI send (`CAMERA_BOX_JXS_TARGET`), the 16-byte UDP wire format in `vstack:jxs/link/src/jxs_link.rs`, slice-by-slice GSO sends, the `jxs-recv-probe` recvmmsg+GRO receiver with previous-frame concealment, the live acceptance runbook; the automatic bpp: the 32-byte 1/s receiver report + the pure `vstack:jxs/link/src/jxs_auto_bpp.rs` controller, a bpp change = a new session swapped at a frame boundary; `jxs-encode-bench` and the N150 encoder-cost table, the opt-in encoder SCHED_FIFO; slice 2: the strih OBS source `camera_box_jxs_source` in vendored DistroAV over the `vstack:jxs/recv-ffi` C ABI (the one receive loop `jxs_recv::JxsReceiver`), built only by the strih Linux variant, its live runbook; slice 3: the strih PROGRAM to stream-snv through the DistroAV output `camera_box_jxs_output` (the NDI output's one genlock emit stamp, the canvas coded as 4:2:0 / 4:4:4 as it is, the `vstack:jxs/send-ffi` C ABI over the one sender carried inside `libjxs_recv_ffi.a`, created from `jxs-output.json` and driven by obs-websocket Start/StopOutput), its live runbook) → `.claude/rules/jxs-link.md` (auto-loads on its `paths:`)
