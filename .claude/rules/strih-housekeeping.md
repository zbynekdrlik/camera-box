---
paths:
  - "scripts/lib/strih-housekeeping.sh"
  - "scripts/lib/strih-nic-irq.sh"
  - "scripts/lib/obs-box-background.sh"
  - "systemd/strih-nic-irq-affinity.service"
  - "systemd/strih-nic-irq-rebalance.*"
  - "scripts/strih-obs-start.sh"
  - "tests/python/test_strih_housekeeping_1425.py"
  - "tests/python/test_strih_nic_irq_task_cpu_1425.py"
---

# Housekeeping off the OBS CPUs on a strih box (issue 1425, design 7106973291)

OBS runs on the CPUs in `/etc/strih-isolated-cpus.conf` (strih-snv 4-15). Everything else that wakes up
often belongs on the rest: the box fact `STRIH_HOUSEKEEPING_CPUS` (strih-snv `0-3`, strih-pp `0-1,8-9`,
stream-pp `0-1`, stream-snv `0-1,12-19`). It must equal online minus the OBS mask (`obs_box_background_cpus`);
verify `(hk-cpus)` FAILs otherwise.

## The OBS mask follows the fact (ROZHODNUTE 7183885100, 26.11.2026)

Two CPUs could not carry strih-snv's atlantic RX softirq (9 MSI vectors, ~105k IRQ/s under the E2E load):
any rate-based placement went stale when flows re-hashed (CPU 1 49 % soft, time_squeeze ~85-145/s,
InDroppedDma +15k, Dante holes). So the fact now DRIVES the mask:
- `obs_box_cpu_affinity BOX [HOUSEKEEPING]` (shared baseline, step 11): with the 2nd argument the mask =
  `obs_box_obs_mask_from_housekeeping PLAN ONLINE HK` (`obs-box-background.sh`, pure): `none` = the
  topology plan; else HK must be a cpulist inside online (`/sys/devices/system/cpu/online`, seam
  `OBS_BOX_ONLINE_CPUS`) that leaves a non-empty mask, and when online minus HK is the plan's own CPU set the
  PLAN STRING is written byte for byte, otherwise the compressed complement (strih-snv `0-3` -> `4-15`).
  An argument passed EMPTY (setup-strih's `"$(strih_lx_housekeeping_cpus)"` when the fact cannot be read)
  fails; imag passes none and stays topology-only.
- **Nothing else moves:** stream-pp and stream-snv write exactly today's file (the plan string byte for
  byte); `tests/python/test_obs_mask_from_housekeeping_1425.py` proves it over each box's fact + topology.
  strih-pp moved with the IRQ-only placement (below): its old `1,9,2,10,...` plan file becomes `2-7,10-15`.
- **Consumers on strih-snv** (all derive, none changed): the IRQ CPUs 0-3 (the oneshot's
  `@STRIH_HOUSEKEEPING_IRQ_CPUS@`, the 1361 golden's `IRQ_CPUS` default), RSS count 4 (atlantic ignores
  it), the task CPU 0 (rustdesk, the display watch, the launcher file, the slice), the slice exclude 1-3,
  the sampler's `CPUAffinity=4-15`, the on-box decode's `taskset -c 4-15`.
- **Whole cores (supervisor decision on the lane review's SMT finding):** the ruling first named 0-2 /
  3-15, but strih-snv's SMT pairs are adjacent, so CPU 2 would share a physical core with OBS CPU 3 and
  its RX softirq would run beside an OBS thread's sibling (the issue-1387 SMT fence grades only the
  background slice, so no verify row would see it). The set is therefore `0-3`: two whole cores, OBS
  on 4-15 (six whole cores). A housekeeping set must be whole SMT pairs on a box with SMT, and at least
  two of them on a strih box (`test_every_strih_housekeeping_set_is_two_or_more_whole_smt_cores`).
- **strih-pp, the same rule on N,N+8 numbering (26.11.2026):** its fact was `0,8` (one core). Since the
  IRQ-only placement that left CPU 8 alone for both ixgbe RX queues (4 PP cameras over JPEG XS + the
  program). It is now `0-1,8-9` (cores 0 and 1): task CPU 0, IRQ-only CPUs `1,8-9` (placement + slice
  exclude), IRQ CPUs `0-1,8-9`, RSS count 4 (was 2), OBS mask `2-7,10-15` (12 threads, was 14). The
  program-audio sampler is off there (`STRIH_PROGRAM_AUDIO_SAMPLER=off`), so no sampler mask moves.
- The mechanics tests of `test_strih_housekeeping_1425.py` model a two-CPU set: they run on a copy of the
  fact files with strih-snv at 0-1 (`SCENARIO_BOXES`).

**Deploy (supervisor), strih-pp, off-production -- ONE live link drop is implied:** ixgbe HAS channel control,
so the first run of the oneshot script after setup does `ethtool -L <nic> combined 4` (2 -> 4) = a ring re-init
= the rig link drops once (the script logs `carrier_changes A -> B`). The udev rule (count 4 at `add`) only
covers the NEXT boot. Every live trigger before that runs the -L: the NM `up` hook, the 5-min boot timer, the
OBS-start re-balance 180 s after an OBS start, a hand restart. So never leave it to the next OBS start (a
production OBS restart would then drop the link 180 s later): stop OBS, `sudo ./scripts/setup-strih.sh --box
strih-pp` (step 11 writes `/etc/strih-isolated-cpus.conf` = `2-7,10-15`, the slice keeps `AllowedCPUs=0` with
exclude `1,8-9`, the oneshot script + udev rule for 0-1,8-9 / count 4), then deliberately `sudo systemctl
restart strih-nic-irq-affinity.service` (the one drop, then the IRQs spread over 1,8-9; or reboot instead: the
udev rule sets 4 at `add`, before the link is up), then start OBS (`taskset -cp $(pgrep -xo obs)` =
2-7,10-15). Read back `ethtool -l <nic>` combined 4, each rig-NIC IRQ's `smp_affinity_list` in 1,8-9, `mpstat
-P 1,8,9 10 1` %soft, verify item 16. Not read from this lane: the ixgbe channel maximum on that NIC
(`ethtool -l` pre-set max; 4 is expected well under it). Rollback: the fact back to `0,8` + the same steps
(again one drop, 4 -> 2).

**Deploy (supervisor), strih-snv, off-production:** stop OBS (`systemctl --user stop strih-obs.service`,
the genlock deploy does it), `sudo ./scripts/setup-strih.sh --box strih-snv` (step 11 writes
`/etc/strih-isolated-cpus.conf` = `4-15`, the slice moves to `AllowedCPUs=0` (slice exclude 1-3), the oneshot
script + udev rule are re-rendered for 0-3 (RSS count 4; atlantic ignores it), the sampler unit gets
`CPUAffinity=4-15` and is try-restarted), then
`sudo systemctl restart strih-nic-irq-affinity.service` (the IRQs spread over 0-3 by the 2 s rate sample:
run it under load, or the 180 s OBS-start re-balance places them), then start OBS
(`systemctl --user start strih-obs.service`: the launcher's taskset pin 4-15). Read back:
`cat /etc/strih-isolated-cpus.conf` = `4-15`, `taskset -cp $(pgrep -xo obs)` = 4-15, every rig-NIC IRQ's
`smp_affinity_list` in 0-3, `systemctl show -p AllowedCPUs rig-background.slice` = 0,
`mpstat -P 0,1,2,3 10 1` %soft, verify item 16 (`(hk-cpus)` PASS) and item 32
(`background`). Rollback: the fact back to `0-1` + the same steps.

## The spread: the rig NIC IRQs over every housekeeping CPU by load (design 7119179275, 24.11.2026)

History: everything on 0-1 gave dstack's first rx holes (the RX softirq waited next to the program-audio
sampler at up to 83 % of a core); the next split (design 7116063669) put all IRQs alone on CPU 1, and one
CPU could not carry them: CPU 1 ~86 % softirq (ksoftirqd/1 ~67 %), `time_squeeze` +~110/s, enp7s0
`InDroppedDma` 3146, dlink rx_loss 528 -> 800 in 2 min, CPU 0 ~55 % idle. Per-IRQ rates then: 136 17.0k/s,
140 9.5k/s, 137 7.2k/s, 138 4.0k/s, 134 3.9k/s, the rest < 0.3k/s. The ONE fact now reads:
- `strih_housekeeping_irq_cpus [CPUS]` = EVERY CPU of the set, canonical (strih-snv `0-1`): the oneshot's
  `@STRIH_HOUSEKEEPING_IRQ_CPUS@` (env override `STRIH_HOUSEKEEPING_IRQ_CPUS`), the RSS count (oneshot +
  udev rule = 2 on strih-snv; atlantic has no channel control, so a no-op there);
- `strih_housekeeping_task_cpus [CPUS]` = the FIRST CPU (strih-snv `0`): rustdesk + the display watch
  drop-ins, `/etc/strih-housekeeping-cpus.conf` (the launcher's own move), `rig-background.slice`;
- a one-CPU set gives that CPU to both; `none` gives `none` to both. Pure halves:
  `obs_box_cpulist_canon` / `obs_box_cpulist_first` in `obs-box-background.sh`.
- **The placement (the oneshot):** it samples `/proc/interrupts` over `IRQ_RATE_SAMPLE_S` (2 s, a whole
  number of seconds or FATAL; 0 in tests = the delta of two reads) and puts each IRQ on ONE CPU, greedily:
  heaviest first to the CPU with the least assigned rate, ties to the lower CPU. **Only the IRQ-only
  CPUs take IRQs (finding 26.11.2026):** the placement set is `@STRIH_HOUSEKEEPING_IRQ_ONLY_CPUS@` =
  `strih_housekeeping_slice_exclude` (env override `STRIH_HOUSEKEEPING_IRQ_ONLY_CPUS`; a list that is not a
  cpulist or not inside the IRQ CPUs is FATAL), the whole IRQ set only when it is `none` (a one-CPU set).
  Live: ties-to-lower put IRQ 139 (12k/s) on the task CPU 0 of strih-snv's 0-3, beside rustdesk, the
  display watch, the launcher and the slice: CPU 0 43 % softirq, time_squeeze ~5/s, ~750 InDroppedDma in
  25 min, CPU 1 at 1.5 %. Per box: strih-snv 1-3 (RSS count 4, ignored by atlantic), strih-pp 1,8-9 (ixgbe RSS
  count 4 = the IRQ CPU count: 4 queues + the link vector over 3 placement CPUs; the 2 -> 4 change is a link
  drop, see the strih-pp deploy below), stream-pp 1 and stream-snv 1,12-19 (the USB xhci IRQ moves 0 -> 1). An IRQ on the task CPU
  is misplaced, so the idle sample below moves it too. RSS count, the udev rule and `(hk-irq)` still
  read the whole IRQ set. The mechanics tests pass `STRIH_HOUSEKEEPING_IRQ_ONLY_CPUS=none`; the
  placement set is pinned by `tests/python/test_strih_nic_irq_task_cpu_1425.py`. **An idle sample keeps
  the placement (finding 26.11.2026):** a total under `IRQ_LOAD_MIN_PER_S` (default 20000/s, env
  override, a whole number or FATAL; loaded reads were ~120k/s and ~42k/s) is no load to balance by. A
  genlock deploy stops OBS, and a run in that window (the NM `up` hook, a hand restart) sampled tiny,
  wrong-ordered rates and put 7 of 9 heavy queues on CPU 0 (time_squeeze ~117/s, InDroppedDma 4501 ->
  32451, Dante holes, release E2E red). Under the floor every IRQ already on ONE housekeeping CPU keeps
  it (logged `kept`, never written), and only an IRQ outside the set goes to the CPU holding the fewest
  IRQs, in IRQ order, ties to the lower CPU: at boot nothing is kept, so that is the round-robin in IRQ
  order. setup-strih step 11b is enable-only (never restarts the oneshot), so the fix lives in the
  script, where every trigger runs it. An IRQ with no `/proc/interrupts` row counts as rate 0 (logged). It
  logs each IRQ's rate and CPU and the assigned load per CPU, and writes an affinity ONLY when it differs
  (every move costs a short loss burst, measured 24.11.2026). The placement holds until the next run (boot,
  NM `up`, the re-balance below); a later traffic change can unbalance it, the `(hk-softnet)` NOTE shows that.
- **The weight is the queue's packets, not its IRQs (design 7228337095, 27.11.2026).** A queue busy in NAPI
  polling raises few IRQs for many packets: strih-snv Q0 carried 97.5k pkt/s on 13.4k IRQ/s, the IRQ-rate
  greedy stacked Q5 beside it, cpu3 50.8 % softirq with all the time_squeeze. On a loaded sample the oneshot
  reads `ethtool -S` `Queue[N] InPackets` + `OutPackets` over the same window; with Q queues and Q <= the
  IRQ count, the first Q IRQs in MSI order (IRQ 134+i = Queue[i] on atlantic, proven live; the last vector
  is the link) take the queue's pkt/s, the rest keep their IRQ rate. The log says which weight it used
  (`weight: per-queue packets ...` / `weight: IRQ rate (...)`). ixgbe (strih-pp) names its counters
  `rx_queue_N_packets`, so it keeps the IRQ-rate weight. The load floor stays on the IRQ total.
  Tests: never pin the exact ethtool call list; the no-ring-reinit check is "no `-L`".
- **The delayed re-balance (design 7119686502):** at boot no traffic flows, so the oneshot's sample reads
  every rate 0 and places round-robin. `strih-nic-irq-rebalance.timer` (`OnBootSec=5min`, no `Persistent`,
  `WantedBy=timers.target`) starts `strih-nic-irq-rebalance.service` (`Type=oneshot`, NO RemainAfterExit,
  no `[Install]`, the same script, `After=strih-nic-irq-affinity.service`) ONCE per boot, when the strih
  OBS pulls the cameras + the program. Their text is `strih_housekeeping_rebalance_{service,timer}_text`
  in the housekeeping lib, byte-identical to the committed `systemd/` files (parity test), carrying our
  header line. `strih_housekeeping_install` writes them if changed (daemon-reload then) and ENABLES the
  timer when it is not (never started: it fires at the next boot); `none` disables + stops our timer and
  removes both (header-checked). Rejected: a periodic re-balance (each move is a loss burst, no hysteresis
  data); delaying the boot oneshot (it must take the IRQs off the OBS CPUs at boot). Trade-off: a boot whose
  rig carries no traffic 5 min later keeps the round-robin until the next NM `up` or a hand restart (since
  the 26.11.2026 load floor that run keeps the boot placement instead of balancing on tiny rates, and an
  idle run never repairs a bad placement: only a run under load does).
- **The periodic skew check (design 7235012847, 28.11.2026):** flows also change WITHOUT an OBS restart (a
  cambox restart from a CI fleet deploy, the E2E teardown, a rig-mode switch), so the OBS-start map goes
  stale (28.11: the 02:49 map read cpu3 60.8 %soft, time_squeeze +44577/10 min at 06:15; a re-place on the
  current rates took it to +4911). `strih-nic-irq-rebalance-check.timer` (OnActiveSec=10min: from the timer's own start, so setup never fires the OLD script,
  OnUnitActiveSec=5min, enabled + STARTED by step 11b) runs `strih-nic-irq-rebalance-check.service`
  = the same script with `IRQ_SKEW_PCT=25`. It samples as usual, sums the rates per CPU of the CURRENT map,
  and moves only when that busiest CPU is over the greedy target's busiest by more than 25 %, or when an IRQ
  is off the housekeeping CPUs. Otherwise it logs `skew check: ... -- kept, nothing moved` and exits 0. A
  sample under IRQ_LOAD_MIN_PER_S never moves anything (the low-load branch). The 06:37 re-place cost no
  Dante hole (dante-input rx_holes + rx_late flat), which retires the old "every move costs a loss burst, so
  never periodic" reason. `(hk-rebalance-check)`: both units as rendered, the timer enabled + active, the last
  run's result (none yet this boot = NOTE).
- **The re-place after every OBS start (design 7182688018, 26.11.2026):** a rate-based placement is valid
  only for the flow set it measured. The atlantic RSS hash puts each NDI / JPEG XS / Dante flow on a queue,
  and an OBS restart re-creates every flow, so the heavy queues move (26.11: the deploy's OBS restart left 7
  of 9 loaded IRQs on CPU 0, time_squeeze ~117/s, InDroppedDma +28k, Dante holes). The OBS launcher, right
  after its own housekeeping move, runs `sudo -n /usr/bin/systemctl restart --no-block
  strih-nic-irq-rebalance-obs.timer` (`strih_launcher_irq_rebalance_arm`; only with a housekeeping CPU list
  and the timer file; a refusal is one WARN line, never fatal to OBS). That root timer (`OnActiveSec=180s`,
  `AccuracySec=1s`, the SAME `strih-nic-irq-rebalance.service`, no `[Install]`) fires once 180 s later; a
  restart re-arms it, so an OBS crash loop ends in ONE move. The one sudoers line
  `/etc/sudoers.d/strih-nic-irq-rebalance-obs` (0440, our header, `visudo -cf` before the write, the house
  pattern of obs-box-background.sh) allows exactly that command. `strih_housekeeping_rebalance_install`
  writes both (text `strih_housekeeping_rebalance_obs_text` = the committed `systemd/` file, parity test),
  never starts the timer; `none` stops it and removes both (header-checked). Rejected: a polkit
  `manage-units` rule (the repo's cross-user root pattern is the sudoers line), a root poll of the OBS start
  time (a second OBS-identity detector). Trade-off: a boot places up to twice under load (OBS start + 180 s,
  the 5-min timer); each run writes only an IRQ whose target differs, and the idle floor keeps a map when
  no load flows. Takes effect at the next OBS start after setup.
- **Rejected:** irqbalance with the OBS CPUs banned (it rebalances every ~10 s, and each move measured
  rx_loss +144 / ~29 JXS lost_slices per camera); CPU 1 alone with RPS/GRO tuning (unmeasured on atlantic, no
  headroom at 86 %).
- **The slice:** `obs_box_background_cpus ONLINE OBS [EXCLUDE]` keeps EXCLUDE out. EXCLUDE =
  `strih_housekeeping_slice_exclude` = the IRQ CPUs that are not task CPUs (strih-snv `1`, the IRQ-only
  CPUs; `none` for a one-CPU set, which would otherwise leave the slice no CPU). setup-strih reads it once
  (`HK_SLICE_EXCL`, fail-loud) and passes it as `obs_box_background_slice`'s 3rd argument; verify-strih (a
  FAIL row when unreadable) as the baseline gather's 5th (`BG_EXCLUDE`, the `bg_exclude` key,
  `obs_box_background_grade`'s 18th): the baseline `background` row then wants exactly the task CPU. imag
  passes nothing (unchanged).
- **The sampler** left strih-snv for stream-snv's E-cores (issue 1637). It is not in the slice: it is the operator's `--user` unit with its own `CPUAffinity=`
  (`strih_program_audio_cpus`). On a box with housekeeping CPUs it is the OBS mask
  (`/etc/strih-isolated-cpus.conf`, strih-snv 2-15: 14 CPUs with ~9 idle) with `Nice=10`
  (`strih_program_audio_nice`, the line rendered right under `CPUAffinity=`), so it never shares a CPU
  with the RX softirq again. The earlier "nice 10 cost it audio" finding (program-audio-guard rule) was
  measured on dev1, whose CPUs other projects' CI loaded; here nice 10 only yields to OBS on CPUs that are
  mostly idle. The housekeeping lib must be loaded (setup + verify); a `none` box keeps the E-cores / the
  background set at normal priority.
- Trade-off: two Zen 5 cores carry the RX softirq; the tasks share CPU 0 (with its IRQs) at nice 10.
- **The E2E on-box recording decode is not in the slice either** (finding 7178516822): on a box with
  `/etc/strih-housekeeping-cpus.conf` it runs on the OBS mask under SCHED_IDLE + nice 19 + ionice idle
  (`LOWPRIO_SNIPPET`, `.claude/rules/recording-verdict-on-strih-snv.md`); the slice's one task CPU gave it
  one CPU beside the RX softirq.

## The reserved Dante RX queue (issue 1569, dstack#526, 2.12.2026)

dstack measured the dsg flows into strih-snv (intercom, strih-obs) 2-4 ms late at the kernel receive stamp
whenever a JPEG XS camera queue shared the Dante queue's CPU. The camera senders use ephemeral UDP source
ports, so every camera restart re-hashes a camera onto any RSS queue, and no load-based placement can keep
it off. atlantic has no L3/L4 ntuple (`ethtool -N ... flow-type udp4` = EOPNOTSUPP, read 2.12.2026), but it
takes a VLAN filter rule with a queue action, and every Dante flow arrives on the leg VLAN.

- **The oneshot step (3b)** runs on a PCIe rig NIC when the box's leg is `vlan:N`
  (`STRIH_PROGRAM_VBAN_LEG`, rendered into `@STRIH_DANTE_RX_VLAN@` by `_strih_nic_irq_dante_vlan_of_leg`;
  override `STRIH_DANTE_RX_VLAN`, 1..4094 or `none`, anything else FATAL):
  - `ethtool -N <nic> flow-type ether vlan N m 0xf000 action 1 loc 0`, only when `ethtool -n` lists no
    such rule; a FOREIGN rule at location 0 is left alone (no reservation);
  - `ethtool -X <nic> weight 1 0 1 1 ...` (one weight per ring from the `-x` header), only when the RSS
    table lists queue 1;
  - queue 1's IRQ (MSI order: IRQ 134+i = queue i on atlantic) goes alone on the FIRST placement CPU
    (strih-snv CPU 1); every other IRQ is placed by load over the rest (2-3), also in the idle branch;
  - the skew check re-places when the Dante IRQ is not on its CPU or another IRQ shares it, whatever the
    load numbers say (a balanced-by-load map that breaks the reservation is still wrong).
  - **the send side (issue 1425, 22.12.2026):** `queues/tx-*/xps_cpus` = every CPU on every tx queue but queue 1 (0).
    With no map a sender is hashed onto any tx queue at each start; the program picture on tx queue 1 put its
    completions on the Dante CPU (one OBS start in eight). An interrupt handles BOTH directions of its queue.
  - Both NIC writes are register writes in the aq driver (no ring re-init; applied live 2.12.2026
    01:55 while the rig ran). Never `-G` (the 24.11 GOTCHA below).
- **Refusals keep the plain placement:** one placement CPU (stream-pp), a USB NIC (no msi_irqs), fewer
  rings than queue 1 needs, a refused/unread rule or table. Each is one log line and the state below.
- **The outcome file** `/run/strih-nic-dante-queue.state` (seam `STRIH_NIC_DANTE_STATE`):
  `reserved vlan=70 queue=1 irq=135 cpu=1` or `none <why>`. verify item 16 `(hk-dante-queue)`
  (`strih_housekeeping_dante_queue_row`): reserved = the rule listed, queue 1 out of RSS, its IRQ alone on
  its CPU (PASS, else FAIL naming which); `none` = NOTE; no file = FAIL (the oneshot did not run this boot).
  verify writes nothing. "Alone" is about IRQs only: since 16.12.2026 strih-snv's intercom hub may also run on
  that CPU (fact `STRIH_INTERCOM_HUB_CPUS=0-1`, provisional until read under service load, strih-cpu-map.md).
- **Boot order:** the VLAN interface may come up after the parent's NM `up` hook ran; a refused rule then
  heals at the next run (the 5-min skew check, the OBS-start re-place), which re-runs step (3b).
- Tests: `tests/python/test_strih_nic_dante_queue_1569.py` (an atlantic model of `-n/-N/-x/-X`).
- The strih-pp ixgbe and the stream boxes run the same code; whether their driver takes the VLAN rule is
  read from their state file after the next deploy, never assumed.

## RustDesk's hourly server restart is held (issue 1569, E2E 46799934329, 2.12.2026)

The finding that started it: in E2E 46799934329, the CAM4 window's copies=2 gaps=2 came from ONE strih
graphics loop at 05:26:53.500. That loop took 112 ms wall, 100.82 ms of it in the display stage, and
88 ms off CPU, so `lagged=2` and the program lost 2 frames.

- **The cause is RustDesk's hourly restart.** RustDesk 1.4.9's service restarts its `--server` (and with
  it the `--tray`) every 3600 s. This is hard-coded in `src/platform/linux.rs` `should_start_server`, and
  no option turns it off. The restart before that stall was at 05:26:48.8.
- **The same signature, three times on 2.12.2026:**
  - 01:26:46, a lag (restart at 01:26:42);
  - 05:26:53, a 2-frame lag under the event load;
  - 06:26:53, a 50 ms loop without load.
- **The hold.** `should_start_server` skips the restart while `ps aux` shows a line holding
  "`<its exe> --cm`". setup step 11b therefore writes a second drop-in,
  `rustdesk.service.d/51-camera-box-rustdesk-hold.conf` (`strih_housekeeping_rustdesk_hold_text`).
  - Its `ExecStartPost=-/bin/bash -c 'exec -a "/usr/share/rustdesk/rustdesk --cm-hold" /bin/sleep infinity & disown'`
    keeps such a line in the unit's own cgroup, so the hold starts and stops with the unit.
  - **GOTCHA, name the RESOLVED binary.** `get_cm()` formats `current_exe` (`/proc/self/exe`).
    `/usr/bin/rustdesk` is the .deb's symlink to `/usr/share/rustdesk/rustdesk`, so a hold named after
    the symlink is never seen. The first deploy named the symlink, and verify (reading the real exe)
    failed it. Reading `/proc/<root pid>/exe` needs root: a non-root `readlink` prints nothing.
  - The leading `-` means a failed hold never fails the RustDesk start.
  - The same drop-in holds `CPUQuota=60%` (issue 1680): a session that fills the task CPU stops the program,
    because the other tasks there can stand in the kernel with a lock that every core waits for.
  - **GOTCHA, the same drop-in resets `PIDFile=`.** The .deb unit sets `PIDFile=/run/rustdesk.pid` on a
    `Type=simple` service, and RustDesk never writes that file. With any `ExecStartPost`, systemd then
    waits in start-post for the file until the start timeout and kills the unit.
    - Live: the first deploy, 2.12.2026 06:42:50-06:44:20, logged "start-post operation timed out" and
      remote access was down ~2 min. It was restored by removing the drop-in.
    - Reproduced on a user unit of the same shape: `failed` with the ExecStartPost alone, `active` with
      `PIDFile=` reset.
- **It changes nothing else in RustDesk.** RustDesk's code kills processes by pattern only for `--cm-no-ui`,
  `--server` and `--tray`, and finds its own processes by their real exe. A display change still restarts
  the server.
  - The unit's own `ExecStop` (`pkill -f "rustdesk --"`) ends the hold on a stop, as intended.
  - The one cost: a closed session no longer triggers the 60 s cleanup restart either.
- **The hold is tied to the pin.** It reads 1.4.9's `get_cm()` and `should_start_server`.
  `test_the_hold_is_pinned_together_with_the_rustdesk_release_it_reads` fails on a `strih_rustdesk_version`
  bump: re-read both at the new tag, then move the pin there.
- **No `$` or `%` in the ExecStartPost line.** systemd expands both before bash runs the line, while the
  tests' `shlex` parse does not. A test refuses either character.
- **Removing the hold** (a `none` box) reloads even when the CPU drop-in is absent or foreign. The running
  hold then lasts until rustdesk.service next restarts.
- **Setup:** the hold rides the CPU drop-in's reload and restart. One `restart rustdesk.service` is what
  RustDesk did every hour anyway; it drops a connected remote session once. A `none` box removes the
  file, but only when it is ours (header-checked).
- **verify `(hk-rustdesk-hold)`** (`strih_housekeeping_rustdesk_hold_row`) checks:
  - the file is present and as rendered;
  - the RUNNING service's real exe (`/proc/<MainPID>/exe`) plus ` --cm` starts some process's argv[0]
    (bash `read -d ''`, no fork per pid). A whole-cmdline grep counts ITSELF: the string is in its own
    arguments. The first deploy's check read its own grep as the hold;
  - rustdesk.service down reads as a NOTE.
- **Tests:** `tests/python/test_strih_rustdesk_hold_1569.py`.
- **This is a mitigation, not the fix.** Any X client can stall the program the same way; the fix is
  obs's. With v0.4.75 the stall-probe names the blocking call, and the follow-up is to present the
  displays off the graphics thread (obs#132).

## What moves, and how

- **Which NIC: the ONE rule of `strih_lx_rig_nic`, in the oneshot too (strih-pp 27.11.2026).** Override,
  else the ONE `STRIH_NIC_DRIVER` interface, else (none, OR more than one: strih-pp's dual-port ixgbe X520,
  enp5s0f0 + enp5s0f1) the interface carrying STRIH_IP. Before, the oneshot died `multiple ixgbe NICs --
  set STRIH_NIC_IFACE` while dsync / verify resolved enp5s0f1, so RSS stayed 16 and `(hk-rss)`/`(hk-irq)`
  FAILed. None or two interfaces carrying the IP is FATAL. Never pin a per-box `STRIH_NIC_IFACE` for a
  multi-port card. Tests: `tests/python/test_strih_nic_irq_multi_port_1425.py` (fake two-port sysfs + fake
  `ip`, parity with `strih_lx_rig_nic`).
- **The rig NIC's IRQs + RSS** -- the step-11b oneshot (`strih-nic-irq-affinity.service`, the script from
  `_strih_nic_irq_affinity_script_template` in `scripts/lib/strih-nic-irq.sh`), generalised, never a second
  unit. With housekeeping CPUs: `ethtool -L <nic> combined <count>` ONLY when the current count differs,
  then every IRQ in `/sys/class/net/<nic>/device/msi_irqs`, read AFTER the change (the driver re-requests
  its vectors), pinned and read back as a CPU set; every IRQ tried, then one FATAL naming the failures.
  **A driver with no channel control** (atlantic on strih-snv, 23.11.2026: `ethtool -l` = `netlink error:
  Operation not supported`) keeps its queues (logged, `(hk-rss)` a NOTE) and only its IRQs move; an MSI
  vector listed in msi_irqs with no `/proc/irq/<n>` entry (143 there, never requested) is skipped. A
  USB NIC (no msi_irqs) gets its xhci IRQ pinned and RSS left alone. `none` = the issue-1317 E-core xhci
  placement, unchanged. Step 11b runs on any box with housekeeping CPUs (`obs_box_step_applies 11b`).
- **`ethtool -L` is a ring re-init = a link drop (the issue-1411 atlantic class).** So a udev rule
  (`71-strih-housekeeping-rss.rules`, `DRIVERS==<STRIH_NIC_DRIVER>`, `TEST=="device/msi_irqs"`) sets the count
  at `add`, while the link is still down; the boot oneshot's check is then a no-op. The script logs
  `carrier_changes A -> B` around any -L it does (waiting up to `CARRIER_WAIT_S`, 5 s, for the late drop).
  A verify hint that restarts the oneshot is off-production only.
- **A link reset re-requests the IRQs with the driver's own affinity.** The NetworkManager dispatcher hook
  `60-strih-housekeeping-irq` re-runs the oneshot's script on `up` of a NIC of the fact driver (a VLAN has
  no device/driver link and is skipped).
- **No `net.core.netdev_budget_usecs` change** (dropped 23.11.2026): kernel 7.0 at HZ 1000 refuses anything
  below 2000 us with EINVAL (`sysctl -w` 500 / 1001..1999 read on strih-snv 7.0.0-38), and the box already
  runs 2000. A leftover `/etc/sysctl.d/60-strih-housekeeping.conf` of ours is removed; `(hk-sysctl)` FAILs it
  and otherwise reports the running value.
- **No `net.core.netdev_budget` change either** (measured 28.11.2026 on strih-snv, design 7234507614 then
  reverted): 10-min A/B on the same IRQ map gave time_squeeze +4665 at 300 vs +4911 at 600 (balanced map),
  +44577 vs +43286 (stale map). The squeeze follows the per-CPU softirq LOAD (the time budget), not the
  packet budget, so the lever is the IRQ balance itself: a re-place on the current rates took the stale
  map's +44577 down to +4911.
- `CPUAffinity=<cpus>` + `Nice=10` drop-ins: `rustdesk.service` (system) and `strih-display-watch.service`
  (the operator's `--user` unit). A RUNNING unit whose drop-in changed is restarted; a stopped or
  not-yet-installed one (rustdesk is step 16b, the display watch 16d) is never started.
- **The stat / grep / tail loop dstack's exec snoop saw is ours:** `strih_obs_shutdown_watch` in
  `strih-obs-start.sh` (issue 1512), run by the launcher = `strih-obs.service`'s MainPID. The launcher reads
  `/etc/strih-housekeeping-cpus.conf` and moves ITSELF (`taskset -cp` + `renice --priority 10`, `-n` fallback)
  right before the watch, after OBS was forked, so OBS keeps its own mask. Takes effect at the next OBS start.
- `none` removes ours (header-checked: our header on line 1, or line 2 after `#!/bin/sh`); a foreign file of
  the name is named and left; the live budget stays until the next boot.

## GOTCHA: a live `ethtool -G` on the atlantic rig NIC took strih-snv off the network (24.11.2026)

Under E2E load the AQC113 (`atlantic`, RX ring 2048 of 8184, rx-usecs 112) dropped at DMA level:
InDroppedDma went from 3272 to 30178, and the strih Dante input lost packets that never reached its
socket. dstack confirmed the cause in the NIC, not in the Dante RX path. A boot-oneshot step that
raised the ring to the pre-set maximum was written and applied live (09:38 local). After
`ethtool -G enp7s0 rx 8184` the NIC did not come back (ARP INCOMPLETE for 8+ minutes). It was
reverted before any deploy. Never change the atlantic ring on a live rig NIC again until the failure
is understood on the box's console. Keep the ring out of the NM profile too (the issue-1411 flap
loop). The drop finding stays open on issue 1425.

## Verify item 16 (`strih_housekeeping_grade_report`)

`(hk-cpus)` (also the launcher's file = the task CPUs), `(hk-rss)` (current combined = the IRQ CPU
count), `(hk-irq)` (every rig-NIC IRQ's `smp_affinity_list` = exactly ONE CPU of the housekeeping set:
placement only, the balance is traffic-dependent and never graded), `(hk-irq-task)` (REPORT-ONLY NOTE, only while IRQ-only CPUs exist: an IRQ on the task CPU, a stale placement the next run under load moves), `(hk-hooks)` (the udev rule + the executable hook as rendered), `(hk-rx)`
(FAIL when the driver's own missed counter grows over `STRIH_HOUSEKEEPING_SAMPLE_S`, issue 1553; rx_dropped is only printed), `(hk-softnet)`
(REPORT-ONLY NOTE over the SAME sample: each housekeeping CPU's `time_squeeze` increase from
`/proc/net/softnet_stat` -- one row per CPU, column 3 hex, column 13 the CPU id, else the row index -- and
the NIC's `InDroppedDma` increase from `ethtool -S`, named "not exposed" when the driver has none), `(hk-sysctl)`
(our leftover drop-in FAILs, else the running value), `(hk-slice)` (`systemctl show -p AllowedCPUs
rig-background.slice` names no IRQ-only CPU; empty / unread FAILs), `(hk-unit)` for rustdesk, the display watch
and the launcher: the RUNNING main process's `Cpus_allowed_list` = the task CPUs + nice (`/proc/<pid>/stat` field 19, read after the last `) `). A unit not running
FAILs; OBS down is a NOTE for the launcher row. `(hk-unit) sampler`: the running program-audio sampler on
the OBS mask at nice 10; not running (EVENT mode) is a NOTE. `(hk-pin)` (issue 1569; the CPUs are the task CPU, for intercom-hub the fact `STRIH_INTERCOM_HUB_CPUS`, `strih_housekeeping_pin_cpus`): intercom-hub, nvidia-powerd, systemd-logind, dbus and (issue 1602) mediabox-status each carry `50-camera-box-housekeeping.conf` = our header + `CPUAffinity=<its CPUs>` (no Nice; missing or drifted FAILs) and the running main process sits on them (any nice; not running is a NOTE); the 1.12.2026 hand drop-in `intercom-hub.service.d/60-camera-box-cpu.conf` still present FAILs. Setup never restarts these (a dbus/logind restart ends the operator session, a hub restart drops the intercom): a changed drop-in moves every pid of the unit's cgroup in place (`taskset -a -cp`, seam `STRIH_HOUSEKEEPING_CGROUP`). `(hk-rebalance)`: both re-balance units as rendered
(drift FAILs), the timer enabled (FAILs otherwise), and the service's run this boot from `systemctl show -p
ExecMainStartTimestampMonotonic -p Result -p ExecMainStatus` (systemd keeps it per boot): success + exit 0 =
PASS, a failed run FAILs naming `journalctl -b -u strih-nic-irq-rebalance.service`; not run yet (0) is
graded by the timer's `ActiveState/SubState`: `active/waiting` a NOTE (it runs at 5 min), `inactive/*` a
NOTE when the timer file is newer than the boot (`btime` of `/proc/stat`: setup enables without starting, so
the boot it was installed in never runs it), a FAIL when it predates the boot, anything else
(`active/elapsed`, unreadable) FAILs: the timer fired and the service never ran. `none` also
`reset-failed`s a removed service. `(hk-obs-rebalance)`: the OBS-start timer as rendered, `sudo -n -l` (as root
`-U <user>`) allows the operator the exact arm command, then the service's `ExecMainStartTimestampMonotonic` vs
the operator's `strih-obs.service` `ActiveEnterTimestampMonotonic` (one CLOCK_MONOTONIC): a run at or after the
current OBS start = PASS on success + exit 0 (any run counts, the 5-min boot timer's too), a run still
`activating` = NOTE, else FAIL; none yet with the timer `active/waiting|running` armed after that start = NOTE
(it runs 180 s after it); the timer `active/elapsed` after that start with no service run = FAIL (journalctl of
both); the timer file written after that start (`btime` + the start's monotonic, setup on a running OBS) = NOTE,
graded at the next start; otherwise FAIL (the launcher's `could not arm` WARN in /tmp/strih-obs-start.log); OBS
not running = NOTE; an unreadable stamp FAILs. The sudo check as root asks `-U <operator>` (seam
`STRIH_SESSION_APPS_EUID`).

## Deploy (supervisor)

Off-production (the -L drops the rig link once on the date master; schedule it like a dantesync change):
setup-strih (writes everything; enable-only for the oneshot), then `systemctl restart
strih-nic-irq-affinity.service` once (the IRQs spread over 0-1 by a 2 s rate sample; atlantic keeps its queues), restart OBS
for the launcher row, then verify-strih item 16. The spread's own deploy (from the CPU-1 split): setup-strih leaves the slice, the two
drop-ins and the launcher file unchanged (still CPU 0), rewrites the udev rule (count 2; atlantic ignores it) and the
oneshot script; the sampler
unit is rewritten (`CPUAffinity=2-15` + `Nice=10`, design 7119179275) and try-restarted when it runs; the IRQs move at the oneshot restart (or
the next NM `up`), the launcher at the next OBS start. Read before/after: `grep . /proc/irq/*/smp_affinity_list` for the NIC's IRQs, `ethtool
-l <nic>`, `sysctl net.core.netdev_budget_usecs`, `ethtool -S <nic> | grep -iE 'miss|InDroppedDma'`, `carrier_changes`, each
unit's `Cpus_allowed_list`, the oneshot's journal (`journalctl -u strih-nic-irq-affinity` = each IRQ's rate + CPU),
`mpstat -P 0,1 10 1` (%soft per CPU) and `/proc/net/softnet_stat` column 3 (or verify's `(hk-softnet)` NOTE). The re-balance deploy: setup-strih writes the two units and enables the
timer (nothing starts, nothing moves); it first runs at the next boot (`journalctl -b -u
strih-nic-irq-rebalance.service` = each IRQ's rate + CPU then; `systemctl list-timers strih-nic-irq-rebalance.timer`
before), `(hk-rebalance)` reads a NOTE until then.

## Known limit

Not read on the box from this lane: whether atlantic reapplies an affinity hint on a later open, and the
journal of the oneshot / hook at the first boot with the rule (an `RSS queues N -> 2` line there = the
udev rule did not take effect at add). No lock serialises the placement script: an NM `up` around the 5-min
re-balance (or the boot oneshot) can run two placements at once, both writing `smp_affinity` (each writes
only an IRQ whose target differs; the last run wins).

Tests: `tests/python/test_strih_housekeeping_1425.py`. A sampled read (the oneshot's /proc/interrupts rate,
the `(hk-softnet)` softnet_stat / InDroppedDma deltas) is tested with a `sleep` stub first on PATH
(`SWAP_SLEEP`) that copies an "after" fixture over the file being read: the code's own sleep becomes the
moment the counters move, with no extra env seam and no wall-clock wait. Write greedy expectations from a
hand-run of the algorithm (ties to the lower CPU decide the light IRQs).

## The periodic IRQ check is parked while the output counts (issue 1629)

On 19.12.2026 the 5-min check moved two IRQs under 168780 pkt/s and Dante lost packets for 0.7 s. So
`scripts/lib/irq-check-park.sh` runs the check once and stops its timer at the `rig-mode.sh event` switch and
before the E2E's StartRecord; `rig-mode.sh test` and the E2E cleanup start it again and read it back. The
timer stays enabled: a box rebooted in EVENT mode checks again until the next switch. PP has no mode switch:
source the lib and call `irq_check_park` / `irq_check_rearm` with the two PP addresses.

## Router entry (moved from CLAUDE.md, issue 1552)

- Housekeeping off the OBS CPUs on a strih box (issue 1425: box fact `STRIH_HOUSEKEEPING_CPUS`, strih-snv 0-1; the step-11b oneshot cuts RSS + places every rig-NIC IRQ on ONE housekeeping CPU, balanced by a 2 s rate sample (design 7119179275), the tasks + slice on the first CPU, the program-audio sampler on the OBS mask at nice 10, a udev rule sets RSS at add so no link drop after boot, an NM up hook re-pins, `strih-nic-irq-rebalance.timer` re-balances once 5 min after boot (design 7119686502, verify `(hk-rebalance)`); no netdev_budget_usecs change (kernel 7.0 refuses < 2000); rustdesk + display-watch drop-ins; the launcher moves its own shutdown watch; verify item 16 `(hk-*)` rows) → `.claude/rules/strih-housekeeping.md` (auto-loads on its `paths:`)
