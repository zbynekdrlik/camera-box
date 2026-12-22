---
paths:
  - "scripts/lib/cambox-egress-pacing.sh"
---

# Per-camera NDI SEND stagger (#1242)

## Why it exists

All camboxes emit on the same 60 Hz genlock grid, and on the splitter rig they all capture the
SAME HDMI signal, so their frames reached the NDI SDK within ~1 ms of each other. Each 1080p60
SpeedHQ frame is ~300–350 KB; the seven trains cross the 10 G trunks together and converge on
strih-snv's ONE 2.5 GbE uplink (`foh1_video ether2`, a USB RTL8156 adapter). The switch tail-drops
whole packet runs (`tx-drop-queue1` of the switch port, read by mikrotik-nlm), and a ~2500-packet run
costs 2–5 cameras ~380 ms of video at once: strih `recv-timing` n≈277, genlock FIFO underruns
(repeats), then converge sheds (gaps). The evidence chain is on issue 1242, and the switch side is the
finding at the end of this file.

## What it does

`vstack:av/ndi/src/send_stagger.rs` (pure, std-only; in vstack's av-ndi since issue 1487, re-exported as `camera_box::send_stagger`):

- `camera_number_from_hostname("CAM7") == Some(7)`: the OS hostname set by `setup-device.sh` STEP 1.
  It is the same `gethostname(2)` value the NDI SDK publishes as the source's machine name. Anything
  else (`camera-box`, `CAM0`, `CAM1-lx`, >99) returns `None`.
- `slot_interval_us(genlock_fps, cap_num, cap_den)` is the SHORTER of the send and capture intervals.
  Genlock off returns 0.
- `send_offset_us(n, slot) = (n-1) × STAGGER_US`, clamped to `MAX_OFFSET_SLOT_PERCENT` (45 %) of
  the slot. `STAGGER_US = 1200`, so CAM1…CAM7 get 0, 1.2, … 7.2 ms.
- `plan(hostname, genlock_fps, cap_num, cap_den)` returns the offset plus the ONE startup line:
  - `NDI send stagger: camN offset=<us> us (#1242)` normally;
  - `... — genlock off, no emit grid to stagger` when genlock is off;
  - a WARN naming the hostname when there is no CAM<N> identity.
- `should_sleep(offset, frame_backlogged)` returns false when the frame came from an already
  non-empty V4L2 queue.
- `StaggerWindow` + `window_summary` give the per-5 s
  `#1242 send stagger: offset=… us, N slept / P past the offset / K skipped (frame already backlogged) …, max per-frame work W ms + offset O ms vs capture interval C ms, max oversleep X ms`
  line. `slept` counts only REAL sleeps; `past the offset` is a frame whose work already ate the
  whole offset. It is a WARN on:
  - `OVER BUDGET`: `W + O ≥ C`;
  - `OVERSLEEP`: `O + X ≥ ADDBACK_SOUND_FRACTION × C`, where the add-back stops being sound;
  - `MANY SKIPS`: at least `SKIP_WARN_PERCENT` (10 %) of the window skipped.
  An occasional skip is INFO: a bursty grabber hands over back-to-back frames even with plenty of
  margin.

`vstack:cambox/src/main.rs` `run_capture_loop` wires it in:

1. `plan()` at startup, logged once.
2. At the top of each loop iteration, BEFORE `process_frame`, it takes the previous sleep:
   `mem::take(&mut last_stagger_sleep_ms)`. A corrupted buffer never reaches the callback, so taking
   it inside the callback would pair it with the wrong dequeue.
3. `frame_backlogged = queue_had_frame`, where queue_had_frame is computed from
   `idle_wait_ms(dequeue, previous_sleep)`.
4. `stagger_anchor = Instant::now()` right after the decimation gate passes.
5. After `capture_timecode_100ns` and BEFORE the starvation-repeat loop + `emit_one`: if
   `should_sleep`, it sleeps `remaining_sleep(offset, anchor.elapsed())`; otherwise it counts a skip.
   This is ONE delay per iteration, and the same site covers the production zero-copy send and the
   probe burn ring hand-off.
6. A real sleep is recorded with its requested and measured ms (`note_slept`). A zero remaining
   sleep counts as `note_past_offset`.
7. After the last `emit_one`, it records the per-frame work (callback time minus the sleep).
   `window_summary` rides the 5 s Streaming report (only when the offset is non-zero).

## The arithmetic (re-check before changing STAGGER_US)

- **Wire time:** a cambox NIC is 1 GbE (live: cam1 `enp3s0` = 1000 Mb/s), so one frame takes
  2.4–2.8 ms on the wire.
- **Drain:** the 2.5 G egress drains one frame in ~1.0–1.1 ms.
- **Train rate:** with spacing `s` the train runs at about `wire_time / s × 1 Gb/s`. That stays at or
  below 2.5 Gb/s once `s ≥ 0.96–1.12 ms`. At 1.2 ms the train peaks at 2.0–2.33 Gb/s.
- **Upper bound:** the send is synchronous on the capture thread, which is also the only V4L2
  drainer. The sleep shortens the next dequeue, and the `idle_wait_ms` add-back only stays sound
  while the sleep is under `BUFFERED_DEQUEUE_FRACTION` (0.5) of a CAPTURE interval. That is why the
  clamp uses the shorter interval. `vstack:cambox/src/lib.rs` has `const _: () = assert!(...)` pins against the
  REAL fraction (the clamp below it, `ADDBACK_SOUND_FRACTION` equal to it; write the equality as
  `==`, since a `<= && >=` pair trips clippy `double_comparisons`). The measured sleep includes
  scheduler OVERSLEEP. CAM7's margin is 8.33 − 7.2 ≈ 1.1 ms, and the capture thread is SCHED_FIFO,
  so oversleep should be tens of µs. The 5 s line reports the worst one, and `OVERSLEEP` WARNs
  before the add-back breaks.
- **Fleet size:** seven cameras need `6 × s ≤ 7.5 ms`, so `s ≤ 1.25 ms`. More cameras on the same
  port would need a smaller `s`; otherwise the clamp makes the last cameras share the 7.5 ms slot.
- **Budget:** CAM7 must fit its per-frame work (hashes + conversion + the synchronous send) in
  16.67 − 7.2 ≈ 9.5 ms. The backlog skip keeps the stagger from pushing a behind loop further
  behind: a backlogged frame sends immediately and the skip is counted. The 5 s line shows the
  margin on every box; `OVER BUDGET` is the budget signal.

## Invariants — do not break

- **The timecode never moves.** It is computed BEFORE the sleep, and `vstack:av/ndi/src/ndi.rs` does not know about
  the stagger (`vstack:cambox/tests/harness_send_stagger_1242.rs` pins both).
- **The emit grid never moves.** `decimation_gate.poll(wall_clock_ns(), …)` runs before the anchor,
  and the next boundary never derives from the send instant. On a stamp-driven stream (issue 1367
  D2, `note_stamp_slot` staged before that same call) the gate decides on the tracked capture slot,
  which never reads a clock at all.
- **What DOES move is the arrival at strih:** up to 7.2 ms for CAM7. The per-run `[4i/8align]`
  (relative, floor-3 pins) re-equalises presentation. Until it has, the offset counts against the
  blocking delivery-spread budget (`SPREAD_THRESHOLD_MS`, 24 ms).
- **`gen_ts_ns` / the grab tee stay stamped at the emit instant, before the sleep.**
- **E2E blind spot:** in burn mode the capture thread only does `ring.submit` (the NDI encode runs on
  the burn thread). So an E2E run proves the send TIMING but NOT the production capture-loop budget.
  Read the production journal's 5 s stagger line for that.
- **Unaffected while the budget holds:** #944 emit-freeze (15 s), #945 capture wedge, #707 emit-1s
  buckets, the capture-stall WARN (the raw dequeue only gets shorter), and the self-heal triggers.
  A later camera showing `OVER BUDGET` plus new capture-dropped / `#1145` drains is the budget.
  Skips ALONE can also be grabber burstiness (back-to-back frames), so read them together with
  `OVER BUDGET` and the camera's own capture cadence.

## Verifying a change

`cargo test --lib send_stagger`, `cargo test --test harness_send_stagger_1242` (it reads only
`vstack:cambox/src/main.rs` / `vstack:av/ndi/src/ndi.rs` text) and `cargo clippy --all-targets -- -D warnings` (on #1242 clippy
caught a `double_comparisons` error in the first draft of the lib.rs equality pin).

## Live acceptance (supervisor)

1. Deploy the camera-box binary to the fleet (never a cambox reboot).
2. Read each box's startup line: `journalctl -u vcapture | grep 'NDI send stagger'`.
3. Read CAM7's 5 s `#1242 send stagger:` line: no `OVER BUDGET` / `OVERSLEEP` / `MANY SKIPS`, and
   note the margin (`W + O` vs `C`) and the worst oversleep. Check that its `Streaming:` captured
   fps / capture-dropped are unchanged.
4. Compare the `foh1_video ether2` `tx-drop-queue1-packet` delta over 30 min against the pre-change
   rate (31 bursts / 9.3 min, max +2552). It should be near zero.
5. Run two release E2E runs with no multi-frame copies/gaps burst.
6. Expect the `[4i/8align]` strih pins to shift by up to ~7 ms, since CAM7 is now the latest arrival.

## issue 1242 — the send stagger is the software half that stays

The owner ruling of 24.9.2026 also cut the burst itself (strih-snv connected a camera's full input
only while it was shown; the multiview rendered low-bandwidth twins). That half was REMOVED on
28.9.2026 on owner order: the strih-snv uplink is fixed in hardware (5 GbE, then 10 GbE), so every
strih camera input is connected at full bandwidth again. The send stagger stays.

## Router entry (moved from CLAUDE.md, issue 1552)

- Per-camera NDI SEND stagger (`vstack:av/ndi/src/send_stagger.rs`: camN hands its frame to the NDI SDK (N-1)×1.2 ms after the emit gate so the seven per-tick bursts stop overflowing the strih-snv 2.5 GbE `foh1_video ether2` port; N from the OS hostname CAM<N> via one pure `plan()`, clamped to 45 % of the SHORTER of the send/capture interval; timecode + emit grid untouched; the sleep is added back into the buffered-queue dequeue signal via `idle_wait_ms` (taken BEFORE the dequeue); a backlogged frame skips the sleep; the per-5 s `#1242 send stagger:` budget line; the E2E burn path proves send timing but NOT the production capture-loop budget; the 1 GbE wire-time vs 2.5 G drain arithmetic + the live acceptance steps; issue 1242) → `.claude/rules/ndi-send-stagger.md` (auto-loads on its `paths:`)

## Finding (issue 1242, 23.9.2026): the strih-snv 2.5 G uplink tail-drops the genlocked camera burst

`foh1_video ether2` → strih-snv (USB RTL8156, 2.5 Gb/s) carries all seven ~170 Mb/s NDI camera
streams. Genlock makes every sender emit its ~350 KB frame on the SAME 60 Hz boundary, so the frames
arrive together over the 10 G trunks and overflow the CRS310 egress queue. Measured: dq1 3.79 M packets
(5.5 GB) on that port, vs **0** lifetime drops on the old Windows strih's 10 G DAC port
(`foh2_video sfp-sfpplus2`, 73.9 G packets). A burst of ~2500 dropped packets is NOT recovered by
NDI's reliable UDP: the affected receivers get no video for ~380 ms (`recv-timing #797` n≈277 on
2–5 inputs AT ONCE, `cap_max` 66–100 ms = the 100 ms SDK capture timeout). The genlock FIFO then
underruns (burn-id repeats) and converge-sheds. These are the multi-frame residual windows (CAM7 11/11,
CAM4 10/10). Smaller bursts (≤~650 pkts) cost no frames. The cure is uplink capacity (a faster NIC
into a 10 G port), not a receiver/FIFO parameter. The strih-snv host itself drops nothing
(UDP `RcvbufErrors`=0, softnet drops 0).

**Sender-side mitigation (the chosen fix, issue 1242):** each cambox now hands its frame to the NDI
SDK `(N-1) × 1.2 ms` after its emit gate, so the seven trains no longer arrive together. The emit
grid and the timecode are unchanged. The mechanism, arithmetic and live acceptance are in
`.claude/rules/ndi-send-stagger.md`. This dq1 sampler is the acceptance instrument: compare the 30-min
delta against the 31 bursts / 9.3 min baseline above. A faster uplink stays the fallback if the
stagger is not enough.

Discriminator recipe for the next "late-arrival burst on strih" question:
1. One recv-timing shortfall on ≥2 inputs in the SAME 5-s interval, with no sender-side emit deficit
   (burn log `Streaming:` 300 sent) = transport. One input only, with low cap_max = that sender
   restarting/stalling.
2. Sample `:put [/interface ethernet get ether2 tx-drop-queue1-packet]` (dq1, the counter the audit
   uses) on 10.77.9.4 at ~1 Hz alongside the strih-snv OBS log. The shortfall second should hold the
   big drop burst. On 23.9. every ether2 drop was in queue1, so the total `tx-drop-packet` counter read
   the same.
3. On strih-snv (read-only): `/proc/net/snmp` Udp `RcvbufErrors` and `/proc/net/softnet_stat` col 2.
   Nonzero would mean the receive side itself is too slow. Zero means the loss is upstream.

## Router entry (moved from CLAUDE.md, issue 1552)
