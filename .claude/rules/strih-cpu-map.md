---
paths:
  - "scripts/lib/strih-housekeeping.sh"
  - "scripts/strih-boxes/strih-snv.env"
  - "systemd/strih-nic-irq-*"
  - "scripts/lib/strih-app-cpus.sh"
  - "scripts/strih-boxes/stream-pp.env"
---

# strih-snv CPU map: the ONE placement plan (issue 1569, owner 1.12.2026)

The owner, 1.12.2026: for weeks the cores have been moved back and forth as if each move started from zero. Each move fixed one thing and broke another. So:

- This file is the only source for CPU / IRQ / thread placement on strih-snv.
- Read it before any placement change, including a live `taskset`.
- A move that repeats a failed row below is not made.
- Every move adds a row here with its date, ticket, reason and the measured effect before and after.
- dstack takes no placement decision for this box without this map.
- A move is accepted only after a read under service load of the moved program's own loss counter (the hub: `engine pump lost` seconds in its journal). Until then its row says **Provisional**. The 1.12. row failed for two weeks because only a quiet hour was read.

## Router entry

strih-snv CPU map -> strih-cpu-map.md

## Frozen (owner, 21.12.2026, issue 1637)

- **Thread priorities, cores and IRQs on the strih stay as they are at obs v0.4.90.** Months of switching them
  up and down only moved the loss between programs. A loss is fixed by less work, never by another order of the
  threads. A change here needs the owner's go and the rows below it builds on.
- **Under load the multiview's fps and the JPEG XS quality give way.** That is the feature, not a fault. The
  program picture and sound and the camera inputs never do; `Grading` / `interkom` go before the multiview (obs#155).

## The box

AMD Ryzen 7 250 (Zen 4, Hawk Point), 8 cores / 16 threads. The SMT pairs are (0,1) (2,3) ... (14,15). Kernel cmdline isolation: see realtime-isolation.md.

## Current map (1.12.2026, 6 JPEG XS cameras)

| CPUs | Role | Measured load |
|---|---|---|
| 0 | Task CPU: rustdesk, display watch, OBS launcher, rig-background.slice, nvidia-powerd + systemd-logind + dbus + mediabox-status (the issue-1569 pins, the machine service since issue 1602: `50-camera-box-housekeeping.conf` CPUAffinity=0 only, no Nice, never restarted; setup step 11b moves a running unit in place, verify `(hk-pin)`), dstack's reads (SCHED_IDLE, nice 19, idle I/O) | ~67 % |
| 0-1 | intercom-hub since 16.12.2026 (fact `STRIH_INTERCOM_HUB_CPUS`, strih-pp: `task`), ~40 % of a core | CPU 0 60 %, CPU 1 54 % busy |
| 1 | Dante RX: VLAN 70 -> queue 1 (IRQ 135, ~19k pkt/s), out of RSS (issue 1569, strih-housekeeping.md "The reserved Dante RX queue") | read after the next E2E |
| 2-3 | IRQ-only: the other 8 vectors of the rig NIC enp7s0, placed by load (02:17: ~80k + ~68k pkt/s) | read after the next E2E |
| 4-15 | OBS alone. No helper of ours computes here, whatever its nice value: the program-audio sampler did (nice 10, ~0.3 s every 2 s) and 41 of 49 five-second windows held a late camera frame, 0 of 49 while it was stopped (issue 1637, 22.12.2026) | ~65 % busy |

The jxs-output program encoder threads run on the OBS mask 4-15 (`jxs_cores`, setup step 6 + verify `(jxs-cores)` since 1.12.2026; before: 2-14, on the IRQ CPUs 2-3).

## stream-pp: programs off the network card's core (issue 1553, 17.12.2026)

The stream PC's rig card is a USB one (RTL8156B) with ONE interrupt. It sits on one of the housekeeping CPUs, which one
moves with the re-balance (stream-pp CPU 1 of 0-1; stream-snv CPU 1 of 0-1,12-19, read 17.12.2026), so programs stay off
EVERY housekeeping CPU's core: stream-pp and stream-snv both 2-11. Off air, stream + recording, moving picture, 130 s per row, `rx_missed` = what the card dropped itself:

| Extra load | PC busy | Programs | rx_missed | damaged pictures |
|---|---|---|---|---|
| none, control room shown, C1 on or off | 23-27 % | anywhere | 0 | 0 |
| 3 memory-heavy threads (a service: 56-65 %) | 72 % | anywhere | 227 | 8 (1040 datagrams were resent in time) |
| the same | 72 % | off CPUs 0-1 | 0 | 0 |
| 4 threads | 85 % | off CPUs 0-1 | 852 | OBS itself falls to 25 fps |

- The same was measured on 29.11.2026 (A/B/A, ~6.7 x fewer losses) and not made a setting: it came back on 16.12.2026.
- The setting: `scripts/lib/strih-app-cpus.sh`, `[Manager] CPUAffinity=` (every program from the next boot), verify `(hk-apps)`.
  The first version (17.12.2026 morning) took only the LAST housekeeping CPU's core: right on stream-pp by chance, on
  stream-snv it freed CPU 19 and left the card's CPU 1 to the programs.
  Never `AllowedCPUs=` on `user.slice`: our own units pinned to CPU 0 / 1 then fail to start (215/CPUAFFINITY).
- Above about 85 % the PC is too small whatever the placement: keep the load down (one control room, no second browser).

## Attempt history

| Date | Ticket | Change | Effect |
|---|---|---|---|
| <=23.11 | 1425 | Everything on 0-1 | Dante rx holes: the RX softirq ran beside the program-audio sampler |
| 23.11 | 1425 | All NIC IRQs alone on CPU 1 | CPU 1 at 86 % softirq, InDroppedDma 3146, dlink rx_loss 528 -> 800 in 2 min |
| 24.11 | 1425 | Housekeeping 0-3, IRQs spread by load including task CPU 0 | CPU 0 at 43 % softirq beside the tasks, ~750 InDroppedDma / 25 min |
| 24.11 | 1425 | Live `ethtool -G enp7s0 rx 8184` | The NIC did not come back. Never again live |
| 26.11 | 1425 | IRQ-only CPUs 1-3, plus a re-place after every OBS start | Current IRQ placement |
| 27.11 | 1425 | Weight by per-queue packets, not IRQ rate | cpu3 50.8 % softirq stack-up fixed |
| 28.11 | 1425 | Periodic skew check (every 5 min, 25 %) | time_squeeze +44577 -> +4911 / 10 min |
| 28.11 | 1425 | netdev_budget 300 -> 600 A/B | No gain, reverted (the squeeze follows the softirq load) |
| 16.-19.11 | dstack#326 | The pump drains the sockets itself (no RX thread). No pin, no RT | strih-obs rx_written_late=0, rx_holes flat 18.11 14:34 -> 19.11 13:01. Cost (#526): the drain is long when it shares CPUs with the softirq |
| 23.11 | dstack#302 | 200 us EEVDF slice on the media threads (stream-snv) | Held on stream-snv. strih-snv: not read |
| 1.12 07:38 | 1569, dstack#526 | intercom-hub from floating 0-15 (so also 1-3) to CPU 0 | Before: late packets in each of 14 hours (pump 10-46 ms behind). After: 0 late packets 07:38-09:02. **Failed** (read 16.12., intercom#92): seconds with lost pump blocks per day, 10.-16.12.: 17470 / 10946 / 12603 / 2584 / 3139 / 8195 / 23038 |
| 1.12 07:38 | 1569 | nvidia-powerd, logind, dbus to CPU 0 (taskset) | OBS CPUs 4-15 idle 31.6 -> ~35 % |
| 1.12 16:21 | 1569 | jxs-output `jxs_cores` 2-14 -> 4-15 (off the IRQ-only CPUs 2-3) | dropped_busy 60 / 21 min -> 1 / 10 min, first_slice_ms 11.0 -> 4.3, encode_ms 42.2 -> 33.8; CPUs 2-3 softirq unchanged ~39 % |
| 1.12 16:15 | 1569 | The four CPU-0 pins persisted (housekeeping lib, not a new placement) | The same placement survives a reboot / a unit restart; the hand hub drop-in `60-camera-box-cpu.conf` is replaced |
| 2.12 (before 01:55) | 1569, dstack#526 | ntuple udp4 dst-port rules per camera | Refused: atlantic has no L3/L4 ntuple (EOPNOTSUPP). Nothing changed |
| 2.12 01:55 | 1569, dstack#526 | VLAN 70 -> queue 1 (filter rule), RSS weight `1 0 1 1 1 1 1 1`, IRQ 135 alone on CPU 1, the rest over 2-3 | Applied live. Before: dsg flows 2-4 ms late at the kernel stamp while a camera queue shared the Dante CPU. After (dstack, quiet minutes 01:43-01:55 vs 01:59-02:22, network_latency p99 / max in us): hub<-dsg 740-1080 / 1773-2553 -> 680-700 / 1132-1772, hub<-band 240-740 / 1923-3178 -> 200 / 882-1328, strih-obs<-dsg 760-1080 / 1754-2644 -> 680-700 / 1001-1769; 0 loss, no holes, no rx_late. Through the camera reconnect burst of the v0.4.74 deploy (02:47-02:53, both OBS restarted): 0 late on every strih Dante flow, worst packet per minute hub<-dsg 1.0-1.5 ms, strih-obs<-dsg 1.0-1.6 ms, pump missed 0 (before the reservation the same burst went to 14.9-17.3 ms and lost 1100+ packets per flow; dstack#526 table). The 01:55:29 skew check moved it back (by load), so the timer was stopped until the code reserved the queue (3dd2355230, installed 02:17, timer back on) |
| 16.12 13:18 | 1425, intercom#92 | intercom-hub from CPU 0 to 0-1 (moved in place) | 3 JXS cameras, 10 s reads, run-queue wait: pump (dstack-engine) 19.7 -> 4.0 %, dlink-rx 17.0 -> 5.1 %, alsa-play 18.4 -> 4.8 %. Before: 479 s with lost pump blocks per 10 min. intercom, 13:19-13:28: 29 missed blocks against 29 294 in the 20 min before, 0 RX holes. **Provisional**: CPU 1 is also the Dante RX softirq CPU (IRQ 135), close to the failed row of <=23.11. Accepted only after a read under service load (intercom adds it here after the next strih-snv production) |
| 17.12 10:00-21:00 | 1425, intercom#92 | none: the service-load read of the row above (hub 1.9.63 on 0-1, P 26 ms, W 15 ms, OBS ~760 % CPU, load 9-13) | **FAILED under service load.** 13:00-21:00: 16 136 pump blocks missed (21.5 s of sound) in 640 separate seconds, all `cause=late`; worst hour 14:00 with 4638 blocks, 260 re-bootstraps, 130 ms behind. 90 % of those seconds were under 32 ms late. Far better than CPU 0 alone (29 294 in 20 min). No RX holes from the Yamaha. No placement change asked: the way out is the hub's work margin (`work_margin_ms` 42.67, ~28 ms more delay of the FOH program in the cutters' headphones), an owner decision in intercom#92 |
| 20.12 | 1637, obs#164 | obs v0.4.91: the JPEG XS input threads (`jxs-source`, `jxs-recv`, `jxd-*`) at nice -5 (`jxs_nice`, default -5), RLIMIT_NICE from the issue-1553 grant | No read of its own: v0.4.92 replaced it the same evening |
| 20.12 21:56 | 1637, obs#163 | obs v0.4.92: also the graphics thread at -5 | E2E 50684821266 FAIL: strih Dante pump `missed=12` twice (the pump at nice 0 behind the -5 threads), copies CAM2 1/1, CAM3 2/2, CAM5 4/4, YouTube `lag_jumps 1` (camera-box#1553 comment 7896331327) |
| 21.12 01:38 | 1637, obs#163 | obs v0.4.93: also dlink's pump / RX / TX / PTP / device / mDNS threads and the `dante-input-obs` feeder at -5 (`thread_nice`) | E2E 50703576211 attempt 1 FAIL: the program sender `dropped_busy` 5, copies on CAM5 / CAM3 (comment 7899366791; obs read 7899479852) |
| 21.12 03:21-04:2x | 1553 (vstack A/B) | the JPEG XS inputs back to `jxs_nice` 0 over OBS-WS, everything else as v0.4.93; restored to -5 afterwards | The drops moved side: sender `dropped_busy` 0, but inputs `dropped_unread` 7 / 5 / 4, `underruns` +16 / +15 / +6, camera copies up to 7/7. The stream-snv Dante input lost 11456 frames at 02:39:42 (from mbc-snv) in the same run (comment 7900677339) |
| 21.12 04:42 | 1637, obs#163 | obs v0.4.94: also the program encoder threads (`jxe-*`, `jxs-feed`, `jxs-open`) at -5 (`encoder_nice`) | E2E 50724350032 FAIL: sender `dropped_busy` 4, copies CAM3 2/2 + 1/1 + 1/1, strih inputs `underruns` cam2 +3 / cam3 +3; strih Dante 0 missed; YouTube, A/V offset and spread PASS. stream-snv's Dante pump `missed=9 cause=late behind_max_us=11614` at 04:59:32: its OBS held RLIMIT_NICE 0, every -5 refused (comment 7902304849; obs read 7902415270: with all threads at -5 the nice only picks which side drops) |
| 21.12 06:26 | 1637 | stream-snv: the RLIMIT_NICE grant (95-stream-snv-jxs-send-nice.conf, nice -5) + the user-manager raise, OBS restarted; the code grants every OBS box | stream OBS threads (graphics, dante-input, dlink, dstack-*, jxs-source, jxd-*) read nice -5, no `refused`. Effect on the stream Dante pump: read after the next E2E (with obs v0.4.95, which only logs the sender's slowest frame) |
| 21.12 12:20 | 1637, vstack#117 | obs v0.4.96: the program sender holds 8 pictures (was 3) | E2E 50789322096 FAIL: `dropped_busy` 2 (v0.4.95: 8), 1 camera window; stream Dante 0 late. obs read (obs#163 comments 7912536882, 7912610168): v0.4.90 had no sender stall in 46 h, every release from v0.4.91 / v0.4.92 on has. **The priority changes of v0.4.91-v0.4.94 are FAILED: they come out, see Frozen** |
| 21.12 20:23 | 1637, obs#163 | obs v0.4.97: the thread priorities back at v0.4.90's state, + vstack v1.9.22 (cameras on vcapture v1.9.22) | E2E 50883483422 FAIL, but not on the sender: `dropped_busy` 0. Left on the camera -> strih leg: strih inputs `dropped_unread` cam2 2 / cam3 0 / cam5 1, `underruns` +67 / +67 (last green 50464927680, v0.4.90 + v1.9.15: 0 / 0 / 0 and +8 / +8), camera windows 3/10 over the allowance. Asked obs + vstack which side changed (comment 7926343944); no placement change |
| 22.12 00:58 | 1425 | the lid switch taken from systemd-logind (rig-awake udev rule); no thread or core moved | under a closed lid logind re-checked it after every event: 16.0 % of CPU 0 -> 0.2 % |
| 22.12 01:02 | 1425, dstack#526 | an XPS map: every CPU sends on the tx queues other than the Dante queue 1 (register-free, no IRQ or thread moved) | With no map the kernel hashes each sender onto any of 8 tx queues at every OBS start; since the start of 21.12. 20:30 the program picture sat on queue 1 and its completions ran on CPU 1: softirq 16.7 % -> 1.3 %. The hub's seconds with lost blocks: 18 in 00:48-00:59, 0 in 01:02-01:11 |
| 22.12 | 1425 | none for programs or IRQs: our own IRQ placement oneshots (`strih-nic-irq-rebalance[-check].service`) on the task CPU at nice 10, as every other helper of ours | Unpinned, they ran on any CPU, also 2-3. Two of the four card losses of 19.-22.12. (+1541, +1079 packets) fell inside a check that read one of CPUs 2-3 at 157-169k pkt/s. **Provisional**: that the check's processes caused them is not proven |
| 25.12 | 1680, vswitcher#56 | no thread or core moved: `CPUQuota=60%` for `rustdesk.service` on the task CPU 0 (its 51- drop-in) | Before: a RustDesk session left CPU 0 0.84 % idle, `strih-display-watch` and the starting `strih-satellite-watch` stood in the kernel with a lock, the program made no picture for 185 s. After, with three endless processes in its cgroup for 30 s: the group 60 % of the core, CPU 0 34 % idle, `xrandr` there 47 ms, 0 program slots missed |
| 31.12 09:22 | 1775, intercom#148 | no thread or core moved: `dleg.slice` `CPUWeight=1000` on strih-snv as on strih-pp (owner's yes 31.12.2026; every box of the role strih) | Before, 30.12. 10:00 to 31.12. 09:22: 17 lines "passes were late", worst 55 ms, while RustDesk's `pgrep`/`ps`/`loginctl` held CPU 0. After, 31.12. 09:23 to 1.1. 09:37 with the New Year service in it: 0 lines, no block missed |

Capacity fact, not a placement: 7 JPEG XS cameras do not fit (CPU-bound, issue 1569 audit). The joint rig runs 6.
