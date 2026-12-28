---
paths:
  - "scripts/lib/strih-vban-leg.sh"
  - "scripts/lib/strih-dante-leg.sh"
  - "scripts/lib/strih-intercom-release.sh"
  - "scripts/intercom-release.pin"
---

# The audio clock-domain + latency map (issue 1461)

Owner, 22.10.2026: the genlock rules for samples and frames hold for EVERY audio path, and the
intercom and the strih OBS must run at low, fixed latency, or the cans or the vestibule hear the
sound twice. The rules for every audio path:

- A clock-domain crossing is done by a RESAMPLER (the genlock ASRC). It is never done by inserting
  or dropping samples.
- Every latency is fixed from the start and never adapted at runtime.
- Wherever two paths reach the same ears, the difference is stated and budgeted.

**Before any audio change, write its clocks, its crossings and its latencies into this map, in
the same PR.** "Measured" means a live read (named, dated). "Computed" means derived from the code
constants named here. Never present a computed number as measured.

## The clocks

| Clock | What runs on it |
|---|---|
| FLEET | `CLOCK_MONOTONIC` rate-disciplined by dantesync (PTP via the Dante grandmaster). The hub's mix grid, both OBS audio paths, the camboxes' own disciplined clocks. |
| DANTE | The console / Dante network sample clock (mbc, lv1, fohabl's Dante side). On the PTP grandmaster the fleet follows. Its VBAN *packets* still leave on the sender PC's own timing. |
| CAMBOX ADC | A cambox headset's USB audio crystal (cam1 measured ~+540 ppm, `capture 48026 samp/s`, 19.9.2026). |
| DANTE MEDIA (dlink) | The media time of a dstack device: PTP ns = `CLOCK_MONOTONIC` + k, k read from the system clocks (`crates/dstack/src/clock.rs`). So it is the FLEET clock, on the one grandmaster the fleet follows. Since ROZHODNUTÉ 6628785864 (owner 4.11.2026, dstack v0.6.23 `ClockSource::Linked`) each device follows Dante PTP IN PROCESS: dsync's follower on UDP 319/320 (the hub: its unit's CAP_NET_BIND_SERVICE; the strih OBS: the sysctl `ip_unprivileged_port_start = 319`), and falls back to the dsync service's clock when the follower is not locked or did not start. The dsync service stays the only writer of the system clock and the clock of the rest of the box. Graded: the `media clock` rows (`source=Internal`, `.claude/rules/strih-dante-input.md`). |
| CARD | The cutters' USB card crystal: the MiniFuse 4 (strih-snv), the Yamaha MG-XU (strih-pp). |
| HDMI | The HDMI audio clock of the strih-pp vestibule output (the GPU's HDA codec). |
| BROWSER | A phone's WebRTC / Opus clock. Since intercom v1.9.43 (issue 1487) the phones join the hub's OWN WebRTC leg at both venues (`webrtc_leg` / `webrtc_room`, media on UDP 6992, Cloudflare TURN credentials from the hub's `/api/ice`); there is no Janus on any box. |

## The hub's crossings (`hub/` in the intercom repo, the mix runs on FLEET at 256 frames / 5.33 ms)

| Crossing | What does it | Status |
|---|---|---|
| VBAN ingress (fohabl, lv1, mbc, cam1-7) | `asrc` resampler in `vban_jitter::NetworkFill`: 32 taps x 128 phases, ratio = the 64 s least-squares rate, +-1000 ppm (cam1's ADC +540 ppm is inside). | DONE (lane 1). Replaced the issue-1401 single-frame servo. |
| Card CAPTURE (the cutters' mics) | The same resampler leg (`JitterBuffer::card_capture`). | DONE (lane 1). Before: no rate handling at all, only a cap trim. |
| Card PLAYBACK (the cutters' cans, aplay) | `asrc` egress resampler in `pipe_fill::PipeFillControl` + `EgressQueue`: each write renders the hub blocks to the card-clock frame count; the ratio = the inverse 64 s least-squares slope of aplay's consumed frames (written minus the measured fill), +-1000 ppm. | DONE (lane 2). Replaced the issue-1401 single-frame `pipe_drift_servo`. |
| HDMI PLAYBACK (strih-pp vestibule, aplay) | The same egress resampler. | DONE (lane 2). |
| `pw-cat` PLAYBACK (a hub `program_out` to OBS) | The same egress resampler (pw-cat reads 1024-frame graph quanta). The PipeWire graph is driven by the card or a dummy driver. | DONE (lane 2). No deployed box uses it since 24.10.2026: strih-pp's program goes obs-vban (issue 1439). |
| Phones (in-hub WebRTC) egress | `phone_pacing::PacedRing` (`RING_TARGET_FRAMES`, a `NetworkFill` resampler leg: pushes timed before the lock, one 960-frame frame rendered per 20 ms tick) -> Opus per phone. | DONE (lane 2; the Janus leg's ring, kept by v1.9.43). |
| Phones (in-hub WebRTC) ingress | One `PacedRing` per phone's mic (`webrtc_room::PHONE_MIC_TARGET_FRAMES`, cap 120 ms, a mic silent 500 ms re-primes), mixed as the `phones` participant. | DONE (intercom v1.9.42/v1.9.43, replaced the Janus room mix). |
| The hub's alive pip (each camera's headset card) | A short tone at -30 dBFS every 10 s, mixed into what the hub sends each camera (on at PP; intercom read 18.12.2026: it reaches each card at -15.2 dBFS), so a card's level proves the hub -> card path with nobody talking. | The intercom's (issue 1487 split); read, never set, by camera-box. |
| VBAN egress to the camboxes | No crossing at the hub: one packet per hub block. The cambox's own receive buffer (`vstack:cambox/src/intercom.rs`) crosses into its headset ADC clock. | Not mapped by this ticket (cambox side). |

**The resampler leg's fixed latencies** (the hub's ingress, computed):

| Leg | Target | Cap | Source |
|---|---|---|---|
| cambox (cam1-7) | 768 frames = **16.0 ms** | 9 blocks | TOML `target_ms = 16.0` |
| program feed (fohabl, lv1, mbc) | 1792 frames = **37.3 ms** | 13 blocks | TOML `target_ms = 37.33` |
| card capture (cutters) | 2048 frames = **42.7 ms** | 32 blocks | TOML `target_ms = 42.67` |
| phones (each phone's mic ring) | 2048 frames = **42.7 ms** | 120 ms | `webrtc_room::PHONE_MIC_TARGET_FRAMES` / `PHONE_MIC_CAP_FRAMES` |

**The resampler egress's fixed latencies** (computed; the setpoint is the pipe's 1 s
time-weighted fill, plus the queue's 16-frame look-ahead, 0.33 ms):

| Egress | Setpoint | + reader buffer | Dead band | Source |
|---|---|---|---|---|
| aplay card / HDMI pipe | 640 frames = **13.3 ms** | ALSA buffer kept full 1024 (21.3 ms) + the period aplay holds 256 (5.3 ms) | +-480 | `pipe_setpoint_for(256, 256)`, `alsa_card::ALSA_CARD_PERIODS`, `hdmi_audio::ALSA_HDMI_*` |
| pw-cat pipe (a hub `program_out`; none deployed) | 1792 frames = **37.3 ms** | one graph quantum 1024 (21.3 ms) | +-448 | `pipe_setpoint(256)` |
| phones egress ring | 1920 frames = **40 ms** | the browser's WebRTC jitter buffer | +-480 | `phone_pacing::RING_TARGET_FRAMES` |

- A spawn keeps the depth its first read's phase and the walk before its first fit gave it
  (benches: within 133 frames of the setpoint for pw-cat, 183 for aplay) for its whole run, inside
  the dead band; nothing adapts it. A refill (a starved pw-cat) re-primes to the same depth. The
  dead band is a quarter of the leg's fixed latency (setpoint + reader buffer), not of the pipe
  alone: for aplay the design's quarter of 640 (160) sat inside the +-128 its period reads ride
  plus a spawn's +-128 phase, and the phase term chased the read phase (a deviation flagged for the
  main on issue 1461).
- Benches (computed on the models, dev1 24.10.2026): pw-cat depth within 133 of 1792, aplay within
  183 of 640, the ratio within 0.5 / 4.6 ppm of the reader's clock, no refill / trim / starved read
  at 0 / +-50 / +-200 ppm.
- CPU, measured on dev1 (24.10.2026, `-C opt-level=3`, load ~7): the 6-channel card playback 107 us
  per 5.33 ms block (2.0 % of one core, on its `alsa-play` thread), a 2-channel aplay / pw-cat pipe
  37 us (0.7 %), the phones ring (then the Janus ring) 12 us per 20 ms pop.

- The target is the pre-pop depth ahead of the read point: the time from a frame's arrival to its
  turn in the mix.
- The resampler's 16-frame look-ahead comes out of the underrun margin, not on top of the latency.
- Read at start only. An underrun re-primes to the SAME target. Above the cap one counted resync.
- A lost hub tick is read past.
- The card capture's 2048 frames are the issue-1345 ring's two `pw-cat` bursts, kept by lane 1. The
  deployed `alsa` adapter's `arecord` delivers 256-frame periods, so 3-4 blocks is likely enough
  there: lower `target_ms` once the live capture jitter is read. That is 21-27 ms less on the
  cutters -> cameramen path (42.7 ms down to 21.3 or 16.0 ms).
- CPU, measured on dev1 (24.10.2026, `-C opt-level=3`): all 11 strih-snv legs playing, 17 rendered
  channels (a fanned mono cambox renders once), take 154 us of the 5.33 ms block = 2.9 % of one
  core. That runs on the hub-mix thread under the jitter lock; every push stamps its arrival
  before it takes the lock.

## strih-snv (the SNV cutting box, `STRIH_ROLE=strih`)

No sound server on this box (issue 1440): every path below is ALSA hw PCMs, VBAN or obs-vban; nothing
between the hub, the cutters' card and OBS can add a buffer or a crossing (`.claude/rules/strih-pipewire-purge.md`).

| Path | Source clock -> crossings -> listener | Fixed latency at the listener (computed) |
|---|---|---|
| Program into the strih OBS (issue 1485, from the pinned obs release v0.2.0 on; v0.3.0 since 3.11.2026) | FOH Dante TX (`foh-card-snv`, `PA 0DB L` / `R` since 20.12.2026; names in the untracked site file) at 96 kHz on DANTE -> dlink RX device `strih-snv-obs` on VLAN 70 (`enp7s0.70`) on DANTE MEDIA = FLEET -> dlink 2:1 to 48 kHz -> `dante_input` source -> OBS mix (FLEET). No resampler: the same grandmaster on both ends (below) | dlink's DEFAULT device latency (the TOML writes no `latency_ms` since dstack v0.6.28: 15 ms, P = 13.042 ms RX-only 96/48 by dstack's notice; 10 ms on the releases before it) + the OBS genlock audio path. Before (VBAN): R = 30 ms |
| Program into the strih OBS (before issue 1485, rollback) | FOH console `strih-obs` VBAN (port 6981, VLAN 70) -> obs-vban receive timeline (sender rate fitted, fixed R) -> OBS mix (FLEET) | R = **30 ms** (`STRIH_PROGRAM_VBAN_RESERVE_MS`) + the OBS genlock audio path (`.claude/rules/obs-vban-receive.md`) |
| Program in the cutters' cans | `fohabl-strih` (96 kHz, decimated) and `lv1-strih` VBAN -> hub program legs (resampler) -> mix -> card playback pipe (egress resampler) -> MiniFuse | 37.3 ms + the aplay pipe 640 frames (13.3 ms) + the look-ahead 0.3 ms + the ALSA buffer kept full 1024 (21.3 ms) + the period aplay holds 256 (5.3 ms) = **~77.5 ms** |
| Cameramen -> cutters' cans | cambox ADC VBAN -> hub cambox leg (resampler) -> mix -> card playback | 16 ms + ~40 ms = **~56 ms** (+ the cambox's own capture buffering, not mapped) |
| Cutters' mics -> cameramen | MiniFuse capture (arecord, period 256) -> hub card leg (resampler) -> mix -> VBAN `camN` -> the cambox's receive buffer | 5.3 ms + 42.7 ms + the cambox side (not mapped) |
| Phones <-> everyone | phone mic (BROWSER) -> the hub's own WebRTC leg (UDP 6992, TURN when needed) -> the phone's mic ring (2048 frames, 42.7 ms) -> mix; mix -> phones ring (1920 frames, 40 ms) -> Opus -> WebRTC jitter buffer | the hub's part: **42.7 ms** in, **40 ms** out (+ the browser's buffer and the network, not mapped) |
| YouTube / recordings | Not on strih-snv: the stream box below. The strih OBS records its own program (the path above). | as above |

## strih-pp (the PP cutting box, `STRIH_ROLE=strih`)

No sound server on this box once setup-strih step 12 runs (issue 1440, by the same derived condition as
strih-snv since 24.10.2026). lv1 sends two streams: `strih-obs` to OBS on 6981, `strih` to the hub on 6980.

| Path | Source clock -> crossings -> listener | Fixed latency (computed) |
|---|---|---|
| Program into the strih OBS (issue 1536, PP's new switch, 18.11.2026) | dsg (SoundGrid<->Dante bridge, VLAN 70, 96 kHz) TX 1/2 on DANTE -> dlink RX device `strih-obs` on the VLAN 70 leg on DANTE MEDIA = FLEET (the box's dsync follows the same Dante GM 10.77.7.200, whose PTP the PP switch also copies onto the LAN: one clock domain at PP) -> dlink 96 -> 48 kHz -> `dante_input` source `ASIO zvuk` -> OBS mix (FLEET). No ASRC crossing (one grandmaster, computed as on strih-snv) | (a) 1 ms + (b) 12.041666 ms = P **13.042 ms** + the source's timeline. Computed, not measured. Before (VBAN, the rollback): R = 40 ms, so the program reaches the mix ~27 ms EARLIER: the A/V re-read is part of the change |
| Program into the strih OBS (before issue 1536, rollback) | lv1 VBAN `strih-obs` (48 kHz, 103-frame packets, UDP 6981, straight to the rig NIC) -> obs-vban receive timeline (sender rate fitted, fixed R) -> OBS mix (FLEET). No hub, no PipeWire (issue 1439, 24.10.2026; before: hub `program_out` -> pw-cat -> PipeWire, ~96 ms) | R = **40 ms** (`STRIH_PROGRAM_VBAN_RESERVE_MS`) + the OBS genlock audio path |
| Vestibule TV (HDMI-1 -> SDI) | lv1 -> hub program leg -> mix -> aplay HDMI pipe (egress resampler) | 37.3 ms + 13.3 ms + 0.3 ms + 21.3 ms + 5.3 ms + `hdmi_delay_ms` 0 = **~77.5 ms** + the Blackmagic converter and the TV |
| Program in the cutters' cans | lv1 -> hub program leg -> mix -> MG-XU playback (aplay, egress resampler) | ~77.5 ms (the same chain as the SNV cans) |
| Cameramen (cam1-7, issue 1431) <-> cutters, phones | as on strih-snv | as on strih-snv |

## stream-snv / stream-pp (`STRIH_ROLE=stream`: YouTube + the recordings)

| Path | Source clock -> crossings -> listener | Fixed latency (computed) |
|---|---|---|
| Program into the stream OBS (stream-snv, issue 1495, ONE NIC) | smixer-snv Dante TX (device 3 on mbc, since 26.12.2026; Live's mbc-snv, the way back: dstack 0.6.55, the stream mix, channels `STREAM L` / `STREAM R` since 20.12.2026; names in the untracked site file) at 96 kHz on DANTE -> dlink RX device `stream-snv-obs` on VLAN 70 TAGGED on the rig NIC (`enp56s0.70`) on DANTE MEDIA = FLEET (in-process PTP follower, the dsync service's clock as fallback) -> dlink `Rated` 96 -> 48 kHz -> the `dante_input` source `mbc` -> OBS mix (FLEET) -> YouTube + the recording. No ASRC crossing (one grandmaster both ends, computed as on strih-snv below) | The named terms (obs v0.4.27, issues 1510 + 1513, section below): (a) 1 ms + (b) 12.041666 ms = P **13.042 ms**, the same as before the terms + the source's timeline (stated by the obs project). Computed, not measured. No hub. |
| Program into the stream OBS (stream-snv, before issue 1495, rollback) | mbc.lan VBAN `stream` (24-bit, 239-frame packets, USB-C NIC on VLAN 70 until 9.11.2026) -> obs-vban receive timeline -> OBS mix (FLEET) | R = **80 ms** (`STRIH_PROGRAM_VBAN_RESERVE_MS`). |
| Program into the stream OBS (stream-pp, issue 1536) | dsg TX 1/2 (VLAN 70, DANTE) -> dlink RX `stream-obs` on the VLAN 70 leg (DANTE MEDIA = FLEET, dsync on the same GM over the LAN) -> 96 -> 48 kHz -> `dante_input` source `Zvuk z mixu` -> OBS -> YouTube + the recording. No ASRC crossing | P **13.042 ms** (1 + 12.041666) + the source's timeline, computed; ~27 ms earlier than VBAN R 40: the stream A/V re-read is part of the change |
| Program into the stream OBS (stream-pp, before issue 1536, rollback) | lv1 VBAN `stream` -> obs-vban -> OBS -> YouTube + the recording | R = **40 ms** |
| Program OUT to Dante (stream-snv, issue 1513, owner yes 12.11.2026) | OBS program mix track 1 (FLEET, the YouTube mix) -> the TX FIFO (the app buffer) -> dlink's ASRC player (OBS clock -> DANTE MEDIA, <= 300 ppm) -> dlink TX converter 48 -> 96 kHz -> `stream-snv-obs` TX `PGM L` / `PGM R` on VLAN 70 (DANTE) -> mbc-snv RX 5/6 (mbc Live) | **~42.3 ms** to mbc's playout, computed by dstack, not measured (section below) |
| Headphone monitor (stream role) | the restreamer's RTMP -> ffmpeg -> relay -> PipeWire `stream-operator-headphones` | not a fixed path (monitoring only; `.claude/rules/stream-headphone-monitor.md`) |

The picture reaches YouTube over NDI from the strih box. The A/V alignment there is the genlock's
job (`OBS_GENLOCK_LATENCY_MS`, the av-sync dock), never a hub setting.

## Dante on strih-snv (issue 1485, VLAN 70, `STRIH_DANTE_DEVICES`)

Owner 2.11.2026: each application carries its own Dante device, no shared memory and no forwarding;
strih-snv only, VBAN stays on every box and PP gets no Dante (superseded: stream-snv since issue 1495, the PP boxes since issue 1536). Not deployed yet: the OBS row goes live with
the obs release v0.2.0 deploy + the site file on strih-snv (issue 1487); live on strih-snv since 3.11.2026, v0.3.0 the first release whose counters can prove zero loss.

| Path | Source clock -> crossings -> listener | Fixed latency (computed) |
|---|---|---|
| dasio TX -> hub device `strih-snv-intercom` (`foh_dante`) | DANTE -> dlink RX on DANTE MEDIA (= FLEET by the code above) -> hub resampler leg -> mix | device latency 10 ms (dlink's `LATENCY_NS`) + the hub's leg, stated by the intercom project |
| FOH TX (`foh-card-snv`) -> OBS device `strih-snv-obs` (obs release v0.4.28, `plugins/dante-input`, dstack v0.6.118: the RX flow ports the fixed block of the device slot in 29800-31847, issue 1519) | DANTE 96 kHz -> dlink RX on DANTE MEDIA (= FLEET) -> dlink `Rated` sinc 96 -> 48 kHz (dstack #90; `network_rate = 96000`, no `sample_rate`; the start line reads `device_rate=96000 converts=true`) -> the `dante_input` source on OBS's mix (FLEET) | Since obs v0.4.27 the NAMED terms from the box facts (section "The named Dante latency terms" below): (a) network 1 ms + (b) receive buffer 12.041666 ms = P **13.042 ms**, exactly the earlier default's P (15 ms budget - 1.333 ms block - 0.625 ms converter), the 96 -> 48 converter's RX delay **0.625 ms**; the start line `dante-input start: latency split dante_latency_ns=` reads the realized P (verify item 9 grades it against (a) + (b)). Before v0.4.27: no key, dlink's default (15 ms since dstack v0.6.28, 10 ms before). + the source's timeline, stated by the obs project |

- **The device's own PTP (ROZHODNUTÉ 6628785864, 4.11.2026, with the intercom + obs pins on dstack v0.6.23):**
  each device's media time comes from its in-process follower of the Dante grandmaster on the leg (UDP
  319/320 on 224.0.1.129), like a DVS; the dsync-disciplined system clock is only its fallback. So the RX
  clock is the TX's own PTP, not the box clock. Not measured yet: the supervisor measures the Dante path
  (rx_loss, holes, re_anchors) before and after the switch.
- **Crossing:** by the code, TX and RX are on one grandmaster, so no clock domain is crossed. That is
  computed from dstack's source and dstack#20, nothing here is measured. mbc and strih-snv reported the
  same `gm_uuid` over 40 s (finding 6562170531); that read does not prove the rate match. Measure
  before VBAN goes.
- **The OBS path (issue 1485, written before the code change):** one clock end to end. The FOH TX and the
  dlink RX both run on the Dante grandmaster's media clock; dlink's media time is `CLOCK_MONOTONIC` + k
  (dsync-disciplined, the FLEET clock); OBS mixes on that same disciplined clock. So the only rate change
  is the exact 2:1 decimation 96 -> 48 kHz (an integer ratio, no asynchronous resampler, never a dropped
  or inserted sample). The fixed latency is the device's P = (a) + (b) from the box facts (since obs v0.4.27,
  issue 1510; before it dlink's default 15 ms budget), set once at OBS start and never adapted; camera-box
  writes no `latency_ms` (the release refuses it). Graded: verify-strih item 9 `(program-dante)` (clock=media, holdover 0, the counters) and
  the E2E program-audio gate over the recording window (any rx_loss / rx_holes / underruns / rx_gaps /
  socket_drops / rebootstraps / rx_written_late / obs_dropped increase = FAIL, unknown = FAIL; rx_late, overruns and
  late_blocks are timing only, the obs project's meanings, `.claude/rules/strih-dante-input.md`). Computed from the obs release's source and the TOML, not
  measured: the first live run states the measured A/V offset change against the VBAN R = 30 ms.
- **No CPU pinning (dstack v0.6.28, owner ruling relayed by dstack issue 1, 4.11.2026):** the dlink pump
  `dstack-engine` wakes every 0.33 ms, and a late block is a skipped block (a lost slot on that path), so
  its scheduling is part of the path's loss budget. The 4.11.2026 answer was a reserved CPU per engine
  (OBS 15, the hub 14). The owner ruled CPU-core pinning out for dlink apps (nobody can guard cores on
  every PC); dstack v0.6.28 raises dlink's default budget to 15 ms with a 6 ms pump margin instead and
  removed `pump_cpu` / `io_cpu` / `rx_cpu`. camera-box writes no reservation and removes the old one
  (`scripts/lib/strih-dante-cpu-leftovers.sh`, `.claude/rules/strih-dante-input.md`).
- **Budget:** against the strih program's R = 30 ms (VBAN today) the 15 ms device latency is the smaller
  term, but neither total is known until the two projects state their source timelines. No double-sound
  row is added until the paths exist.

## Dante on stream-snv (issue 1495, owner 9.11.2026: "prechod stream na dlink v obs" + "jeden ethernet")

The same design as strih-snv (the program device is the box's one `*-obs` device: `stream-snv-obs`, `stream-obs`
until the SNV line of issue 1570), no hub on the box.

- **Clocks:** mbc-snv TX (DANTE, the audio grandmaster mbc follows) and the `stream-snv-obs` RX (DANTE MEDIA =
  FLEET by dstack's code) on one grandmaster: no clock domain crossed, only the exact 2:1 96 -> 48 kHz.
  Computed from the strih-snv analysis above, not measured on this box.
- **Latency change:** obs-vban R = 80 ms -> dlink's default 15 ms: the program audio reaches the stream mix
  ~65 ms EARLIER than with VBAN (computed). The stream picture is unchanged, so the stream A/V offset moves
  by about that: the E2E A/V gate re-measures it after the switch, and the compensation is part of the
  change (owner 31.10.2026: an approved latency change includes its A/V alignment).
- **Leg:** VLAN 70 tagged on the onboard r8169 rig NIC (`enp56s0.70`), a DHCP /24 lease (issue 1553) with
  `ipv4.route-table 70` (the Dante variant of `obs-vban-receive.md`); the USB-C NIC leg is retired by setup.
- **Graded:** verify-strih item 9 `(program-dante)` (the device `stream-snv-obs`), rig-mode TEST #901 item 2 (the
  `mbc` input is the `dante_input` kind, unmuted), and the E2E program-audio continuity gate folds the
  device's counters from the STREAM OBS log (`stream_dante`, `stream Dante:` reasons).

## The named Dante latency terms + stream-snv-obs's program TX (issues 1510 + 1513, obs v0.4.27 / dstack 244)

Owner (issue 1510, 12.11.2026): never one 15 ms black box; every Dante device states its latency as named
terms, and no buffer or latency change without consent. dstack 244 (owner-approved model):

| Term | Who sets it | strih-snv-obs (strih-snv) | stream-snv-obs (stream-snv) |
|---|---|---|---|
| (a) network latency: Dante Controller's latency of the device's subscriptions | box fact `STRIH_DANTE_NETWORK_LATENCY_MS` -> TOML `network_latency_ms` | 1 ms | 1 ms |
| (b) receive buffer: this PC's room for the RX thread's wake + pass | box fact `STRIH_DANTE_RECEIVE_BUFFER_MS` -> TOML `receive_buffer_ms` | 12.041666 ms | **22.041666 ms** (issue 1553: +10 ms = the mbc-snv resend reserve, owner 8.12.2026) |
| P = (a) + (b): the Dante latency (Dante Controller's column; (d) below is OBS-side, not part of P) | computed | **13.041666 ms** | **23.041666 ms** (issue 1553; its A/V compensation is the mbc sync offset 123 -> 113) |
| (c) app hand-off RX: the 96 -> 48 converter + the OBS hand-off | computed by dlink (`rx_path_ns`) | converter 0.625 ms + the source's timeline | same |
| (d) RX hand-off margin (issue 1425, obs#96, obs v0.4.61): every RX chunk stamped this much after dlink's play time, so a chunk handed late still makes OBS's FIXED 0 ms mix | box fact `STRIH_DANTE_RX_STAMP_MARGIN_MS` -> TOML `rx_stamp_margin_ms` | **10 ms** | none (0) |

- P is exactly the RX latency both devices ran with before the terms (no latency change). Sizing (b)
  from measurement comes later, from the status line's `wake_delay_*` and the per-flow
  `network_latency_min_us` / `_p99_us` / `_max_us` (verify item 9 NOTEs them, report-only, wherever
  the OBS log carries them: not yet read on a box); any change
  of (a) or (b) is an owner decision.
- **(d) the RX hand-off margin (issue 1425, design 7107436350):** program audio reaches the strih-snv
  mix 10 ms LATER (computed, not measured). Evidence (obs#96, 23.11.2026, strih-snv on obs v0.4.61
  without it, 2 h): `late_to_mix` +60 (~0.58/min, even), min_lead p50 +1.6 ms, worst **-7.0 ms**, 167 of
  753 windows below 0; a chunk handed after its tick's end is sat out of the FIXED mix = a ~21 ms gap.
  The worst lead sits inside 10 ms with 3 ms headroom. The A/V compensation is part of the change (the
  release E2E's A/V residual re-reads the program pin). Not a raise of (b): (b) moves P and the RX
  deadline, the late chunks were stamp-vs-tick. Graded by verify item 9: the TOML line vs the fact, and
  obs's start line `dante-input start: every RX chunk is stamped X ms after dlink's play time` (printed
  only for a non-zero margin) vs the fact; `none` = neither line, `0` = the TOML line and no start line.
- **stream-snv-obs's TX (issue 1513):** OBS's program mix (track 1, the YouTube mix, on FLEET) -> the TX
  FIFO = the app buffer **22.667 ms** (OBS's 1024-frame chunk 21.333 ms + one pump block 1.333 ms) ->
  dlink's ASRC player steers OBS's clock onto DANTE MEDIA (<= 300 ppm, <= 5 ppm/s: the one clock
  crossing of this path) -> the work margin W **6 ms** -> the TX converter 48 -> 96 kHz **0.635 ms** ->
  P **13.042 ms** -> mbc-snv RX 5/6 playout. Total **~42.3 ms** OBS program to mbc's playout, computed
  by dstack (the start line `dante-input start: TX of OBS track 1 ... obs_to_wire_ns=` prints the OBS to
  wire part), NOT measured. TOML `tx = ["PGM L", "PGM R"]`, `tx_track = 1` (facts
  `STRIH_DANTE_TX` / `_TX_TRACK`).
- **Why (b) is written with the TX:** a device with a TX and no (b) is sized for both directions and
  dlink would lower P to 8.365 ms, an unapproved RX latency drop. The loader refuses a TX without (b).
- **Graded** (verify item 9 `(program-dante)`): the TOML terms vs the facts, the `latency split
  dante_latency_ns` vs (a) + (b) (within 1 us), on stream-snv-obs the TX start line + `tx_priming=0`,
  `tx_played` advancing (~48000/s; off-rate = NOTE), `tx_underruns` / `tx_recentres` / `tx_overflows`
  flat over the window; on strih-snv-obs `tx_track=0`.

## Where two paths meet one listener (the double-sound budget)

| Listener | The two paths | Difference today (computed) | Allowed |
|---|---|---|---|
| Vestibule (strih-pp) | the hall's live sound vs the TV's HDMI audio | the TV is ~77.5 ms + converter + TV behind the console | Owner HARD rule (14.10.2026): the vestibule audio is never delayed further, and A/V there is fixed by speeding the picture up. The chain is now fixed (lane 2); lowering it is a smaller program target or ALSA buffer, an owner decision. |
| Cutters' cans (both boxes) | the program in the cans vs the room / foldback sound the cutter also hears | ~77.5 ms | Not ruled by the owner yet. Rule of thumb: under ~10 ms reads as one sound (comb filtering), over ~30 ms as an echo. The owner asked for "low/zero latency" there. Open: a smaller cans path (program target, ALSA buffer), an owner decision. |
| Cameramen | the cutter's voice in the headset vs the cutter shouting in the hall | ~48 ms + the cambox side | Not ruled. Same rule of thumb. |
| Stream program vs picture | obs-vban R vs the NDI picture's genlock pin | aligned by the av-sync dock / the genlock pins | The E2E A/V gate (`AV_OFFSET_GATE_TOLERANCE_MS`). |

## Measured vs computed

Every number in the tables above is **computed** from the constants named in the cells
(`vban_jitter`, `pipe_fill::pipe_setpoint_for`, `hdmi_audio::ALSA_HDMI_*`,
`alsa_card::ALSA_CARD_PERIODS`, the box facts in `scripts/strih-boxes/*.env`, the hub TOMLs).

The live reads so far:

- strih-snv hub 1.7.0-dev.822, 24.10.2026: `fohabl` `servo_drops: 908` (the single-frame
  crossing lane 1 removes), target 1536.
- strih-snv hub 1.7.0-dev.826, 24.10.2026: `cutters` `local_audio` `pipe_servo_drops: 71,
  pipe_servo_repeats: 516`, `pipe_depth_frames` 617 vs `pipe_setpoint_frames` 640 (the
  single-frame egress crossing lane 2 removes); `phones` ingress `overruns: 10` (the local-capture
  trims lane 2 removes).
- The FOH sender's largest gap: 27.6 ms (4.10.2026).
- mbc's gaps up to 52 ms under production load (`.claude/rules/obs-vban-receive.md`).

After a hub deploy with lane 1, read on `/api/state` each leg's `rate_ppm` and its
`asrc_phase_frames`, plus `underruns` / `resyncs` flat. The status line shows the same per leg as
`asrc=<leg>:rate_ppm=..:asrc_phase_frames=..:underruns=..:resyncs=..`.

After a hub deploy with lane 2, read each egress leg's `local_audio` facet: `pipe_rate_ppm`
settled at its reader's clock within a minute (the MiniFuse cans a few ppm to tens of ppm,
negative = the card runs fast), `pipe_rate_fit_ppm` next to it, `pipe_setpoint_frames` 640 (aplay)
or 1792 (pw-cat), `pipe_depth_frames` inside the dead band and not moving over the run,
`pipe_refills` / `pipe_trims` flat, and no `pipe_servo_*` key left. The phones: the `phones`
participant now carries a `jitter` facet (its ingress resampler leg) and an `asrc=phones:..`
status-line group; the phones egress `tx_underflows` / `tx_overflow_trims` stay flat.

## The alive pip (intercom v1.9.42+, intercom#36, owner 6.12.2026)

The hub mixes a soft tone into every LISTENER leg so a cameraman hears that the intercom still runs
(a suspended iPhone page or a dead cambox headphone output sounds like a quiet rig):

- **Who gets it:** each cambox VBAN return and the `phones` participant only. The cutters, the
  program, the HDMI leg, the Dante device and the speakers never do (`pip::is_listener`).
- **Shape:** a 1 kHz sine, 60 ms long, 10 ms raised-cosine fades, -30 dBFS peak, every 10 s on the
  hub block clock (1875 blocks of 256 frames); every listener gets the same samples in the same block.
- **Switch:** `POST 127.0.0.1:8791/api/pip` (the cutters' level page, loopback only), stored beside the
  level sliders, ON when nothing is stored. Turn it off there live; no restart.
- It adds no latency and no crossing: it is summed into the listener's mix block.

## Router entry (moved from CLAUDE.md, issue 1552)

- Audio clock-domain + latency map (issue 1461, owner 22.10.2026: genlock for every audio path): every path's source clock, each crossing and what does it (the hub's `asrc` resampler on the VBAN legs + the card capture: Kaiser sinc 32 taps x 128 phases, ratio = the 64 s least-squares rate of each packet's arrival on the hub clock, followed at 5 ppm/s, a phase term only outside +-1/4 of the fixed target, +-1000 ppm; since lane 2 also the egress pipes (aplay card + HDMI, pw-cat; the ratio from the reader's consumed frames, the dead band a quarter of setpoint + reader buffer) and the phones' rings, the hub's own WebRTC leg since intercom v1.9.43; the alive pip on listener legs), each hop's fixed latency, the total at every listener per box (strih-snv, strih-pp, stream-snv, stream-pp) and the double-sound budget; computed vs measured named; every audio change states its clocks, crossings and latencies there first → `.claude/rules/audio-clock-map.md` (auto-loads on its `paths:`)
