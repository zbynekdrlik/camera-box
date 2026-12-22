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

The full text of this rule is in `.claude/rules-reference/obs-vban-receive.md`, which is not loaded automatically: before you change this area, grep that file for the topic, or take the line number from the index, and read that section there.

## Index of the full text (line number: section)

- 12: The receive timeline (`vban-receive-timeline.h` <-> `obs:tests/vendored/tests/support/vban_receive_timeline.rs`)
  - 19: **Anchor:** the first packet's stamp = arrival - length + R.
  - 22: The latency is set ONCE per anchor, then held (ROZHODNUTÉ 6343922049 + 6345255813; the owner: OBS never changes its latency after sync, no…
  - 56: The playout deadline (round 5, ROZHODNUTÉ 6347872706, Option B):
  - 94: The worker in the source (`vban-source.c`):
  - 120: **Fit:** least squares of arrival over the packet's END sample position, in one-second buckets, 64 s window, used from 10 buckets.
  - 123: **Stamps:** `stamp(pos) = base + T(pos - base_pos)`, T scaled by `1 + step_ppb/1e9`.
  - 129: **Loss:** a slot whose packet is not stored at its deadline = one slot at that deadline, stamped on the same line (once the stretch emits)…
  - 131: Reorder (ROZHODNUTÉ 6352253147 item (a), 23.10.2026).
  - 151: Concealment (ROZHODNUTÉ 6352253147 item (b); the run limit raised from 2 to 3 on 23.10.2026 from a 5-min wire capture on stream-snv: the…
  - 175: Late = lost (round 4; the round-3 late shift is withdrawn as a runtime latency change):
  - 185: Re-anchor (one counted event, then the hold):
  - 194: In-time packets never re-anchor (round 4):
  - 199: `lost` counts every slot whose packet was missing at its deadline
  - 204: The loss line is logged by the playout worker when the run ends
  - 219: **Bench** (`obs:tests/vendored/tests/support/vban_receive_timeline_bench.rs`): a two-clock sender at +-50 ppm, 5..7 ms bursts, gaps of…
  - 260: **Known limit, pinned:** before the fit the line runs at the nominal rate, then slews to it at 5 ppm per bucket, so the held latency moves…
  - 263: The pre-fit outlier reference is the anchored line - R (kept despite review round 3):
- 268: The E2E's BLOCKING program-audio continuity gate (ROZHODNUTÉ 6359382787)
  - 274: A concealed slot is a LOST slot.
  - 277: **The decision** is the pure `scripts/program_audio_continuity.py` (pytest `tests/python/test_program_audio_continuity_1439.py`, over a…
  - 308: **The E2E side** is `scripts/lib/program-audio-continuity.sh` (pytest `tests/python/test_program_audio_continuity_e2e_1439.py`)…
  - 320: **The report** (`scripts/e2e_report_program_audio.py`): a FAIL or UNKNOWN block turns the summary and the full report RED even when the…
  - 322: **Live proof so far:** the transport was run read-only against stream-snv on 23.10.2026 (a 25 s window, PASS, `lost 242 -> 242`, the retry…
  - 326: Follow-up candidate (review round 1):
  - 330: **Known limits:** the window spans the two status lines around it (up to ~10 s before the start and 10-20 s after the stop), so a loss…
- 334: The status lines (OBS log, prefixed `[obs-vban] ` by the plugin's blog macro)
  - 352: `obs-vban receive: ` stays on exactly ONE log line (the wiring test pins it): every other line uses another prefix (`anchored:`…
  - 364: The status line is written by the receive callback, so it stops when packets stop.
  - 368: R is lifted to one packet + 10 ms
  - 371: **A hostname `ip_from`** is resolved asynchronously by `vban_udp_set_host`, after the update's last reset, so the new host's first packets…
  - 374: **Thread safety:** the callback runs on the per-port `vban-r-<port>` thread under `dev->mutex`; the timeline and the store are shared with…
  - 379: A reconfiguration (another port / stream / host) asks for the new timeline BEFORE the new sender is let in
  - 383: **A failed bind is final:** `vban-udp-thread.c` logs `[obs-vban] Failed to bind port P` and its thread exits, no retry.
- 387: The stream role (setup / seed / verify)
  - 389: **Facts** (issue 1536, 18.11.2026: both PP boxes take Dante now, so every deployed box declares `none`; the values below are the VBAN…
  - 401: **stream-snv (issue 1462):** a Linux stream box like stream-pp since 22.10.2026. mbc.lan sends the SNV program as VBAN `stream`, 24-bit PCM…
  - 413: **Seed:** the stream manifest carries `program_audio_vban`; `strih_scenes.py` switches `Zvuk z mixu` through…
  - 425: A replace never removes the old input first (issue 1495, live stream-snv 9.11.2026).
  - 450: **Collection port:** the `stream-pp` preset converts the program input to the same source (`--program-audio-vban PORT:STREAM:MS` / `none`)…
  - 455: No hub on the stream role:
  - 473: Windows (review round 1):
  - 480: **Rollout (supervisor):** the strih bundle with obs-vban (linux-genlock.yml strih variant stages `obs-vban.so`), then setup-strih on…
  - 484: stream-snv's 80 ms (supervisor):
- 490: The strih role (phase 2, addendum 6338457001 + inputs 6361250274)
  - 497: **One design, facts only.** The same four facts as the stream role.
  - 508: The hub forwards nothing into OBS.
  - 513: R = 30 ms (low: the strih path's latency against double sound, owner 22.10.2026).
  - 518: **96 kHz:** `obs:tests/vendored/tests/vban_source_96k_1439.rs` runs `strih-obs`'s exact shape through the shipped source (the lift driver's…
  - 521: The leftover `strih-program` null sink + loopback
  - 523: **Rollout (supervisor):** the strih bundle with obs-vban, setup-strih on strih-snv with OBS stopped (step 13 installs the new hub TOML; a…
  - 530: strih-pp (issue 1439, design 6385519443, 24.10.2026; the VBAN rollback shape since issue 1536)
- 556: The VBAN-only leg: a second NIC or a tagged VLAN on the audio VLAN (ROZHODNUTÉ 6360417876)
  - 568: **Facts** (`scripts/lib/strih-box-facts.sh`): `STRIH_PROGRAM_VBAN_LEG` = `mac:<MAC>` (a second NIC; stream-snv `mac:00:e0:4c:68:01:85`, the…
  - 575: Why a /32 + a policy route.
  - 580: **The filter** `table inet vban_dante70` (`/etc/nftables.d/vban-dante70.nft`, loaded by its own oneshot `vban-dante70-filter.service`…
  - 590: **ARP sysctls** `arp_ignore=1` / `arp_announce=2` in `/etc/sysctl.d/60-vban-dante70.conf`, in the SLASH form…
  - 595: **The NM profile** `vban-dante70` (`ethernet` pinned by interface name, or `vlan` with `vlan.parent` = the rig NIC from `strih_lx_rig_nic`…
  - 602: HARD trap, the vlan kind (supervisor 23.10.2026): the Aquantia `atlantic` driver RESETS the rig link for ~8 s
  - 620: **Verify** (`strih_vban_leg_grade`, item 9, after the role branch, every role): `(vban-leg)` interface (the MAC's NIC / the VLAN on the rig…
  - 627: **setup** (`strih_vban_leg_install`, step 13 after the role branch): filter, sysctl, then the profile, so the leg never holds its address…
  - 630: **Tests:** `tests/python/test_vban_leg_1439.py` with the fakes of `vban_leg_fakes_1439.py` (nmcli keeps saved vs APPLIED profiles; `ip`…
  - 635: Live state when codified (23.10.2026):
- 640: A leg moves from a second NIC to a VLAN: the kind transition (issue 1495, stream-snv 9.11.2026)
  - 647: ONLY after the VLAN came up and read back (`_strih_vban_leg_live_problems` clean) is the old profile deleted, then the VLAN is read back…
  - 651: A VLAN that does not come up leaves the old leg untouched (program audio keeps flowing).
  - 652: The old leg is never unfiltered: BEFORE the main table moves to the VLAN, `_strih_vban_leg_retiring_filter` loads the same ruleset rendered…
  - 659: verify's leftover row on a VLAN leg also FAILs a default route through a retired NIC (the drop-in's NIC below); another interface's default…
  - 661: A VLAN created THIS run that does not read back is DELETED again (`_strih_vban_leg_rollback_new_vlan`), but only on a vlan leg and only…
  - 665: The retired NIC is LINK-DOWN and unmanaged, never parked under a profile
  - 693: The leg address is announced after a change
  - 702: A profile whose name nmcli cannot read fails the scan (rc 1), never "not ours".
  - 703: A `vban-dante70` ethernet profile bound to the rig NIC is never touched (a WARN; verify FAILs it).
  - 704: verify item 9 `(vban-leg) leftover`: the leg address on any other interface, and on a vlan leg any ethernet `vban-dante70` profile left…
  - 706: The first-VLAN warning names the atlantic reset as one driver's behaviour; r8169 showed none (the wait ends with the "no reset on this NIC"…
  - 708: Tests: `tests/python/test_vban_leg_nic_to_vlan_1495.py` + `test_vban_leg_move_1495.py` (the retired NIC's link, the announce, the hub…
- 713: The Dante variant of the leg (issue 1485, strih-snv; stream-snv since issue 1495)
  - 722: A Dante box WITHOUT a leg (issue 1536, dstack 18.11.2026: written for PP's flat 10.77.8.0/23 before its new switch arrived the same day; no…
  - 730: PP on its new switch (issue 1536, 18.11.2026): VLAN 70 legs, SNV's shape.
  - 743: **The address:** a real `/24` with `ipv4.route-table=70`: NetworkManager puts the connected route in table 70, so only sockets bound to the…
  - 747: SNV: a STATIC address in the OS (issue 1584, owner 9.12.2026, comment 7561943431; PP stays DHCP).
  - 757: The address is a DHCP lease, never a fixed one (issue 1553, owner HARD rule 30.11.2026, comments 7288560339 / 7288585461: every PC's Dante…
  - 785: **Applied live** by `connection modify` + `device reapply`, like every profile change: no VLAN create, no link change, a refused reapply…
  - 787: The filter = dstack's GENERIC Dante-leg filter, a pinned artifact (issue 1519, dstack #264, the owner's decision relayed 13.11.2026: "Dante…
  - 842: History (issues 1485-1517, replaced by issue 1519):
  - 847: PTP in process (ROZHODNUTÉ 6628785864, owner 4.11.2026):
  - 854: Nothing but Dante on a Dante leg (issue 1507, dstack two-networks):
  - 858: `rp_filter=2` on the leg:
  - 860: Address conflict detection is off on the leg (`ipv4.dad-timeout 0`, issue 1495, live 9.11.2026):
  - 864: A leg profile change is a `device reapply`, and a RUNNING dstack device does not survive it
  - 877: Unproven until the first live run:
  - 882: **Known limit, unmeasured:** libndi sends its own mDNS from every interface; with 5353 open it can reach the audio VLAN from the leg…
  - 885: The phones' ICE candidates on a box with a leg (issue 1499, then issue 1487).
- 892: Verify
- 918: Traps met building it
  - 920: Rendering a log line in a pytest from the shipped C format string
  - 925: A log read against `wc -l` marks splits on `\n` only.
  - 927: A C driver that `#include`s the shipped `.c` must stub `bmemdup` too (libobs `bstrdup` is an inline over it), and generate…
  - 929: The lift harness's log lines carry the `[obs-vban] ` macro prefix: match it.
  - 930: A 32+ character spelled-out character set (`ABC...xyz0123456789._-`) is blocked as a secret at `git add`: build it from…
  - 932: Parity coverage: random event scripts that re-anchor too often never reach a valid fit; a boundary-hit counter test (17 counters, every one…
  - 934: The source driver (`obs:tests/vendored/tests/support/vban_source_driver_1439.c`) is baked into the Rust test binary at COMPILE time…
  - 938: Driver tokens (review round 5): `NU:NOW:VALUE` a packet, `NU:NOW:VALUE:FRAMES` one of another size, `stall` = the worker takes no look…
  - 944: Never `println!` a bench `Run` with `--nocapture`: its Debug prints every emitted record (MBs per run).
  - 947: In the obs repo, `rustfmt tests/vendored/tests/support/vban_receive_timeline.rs` formats every `#[path]` child too (the bench, its `wake`…
- 950: Router entry (moved from CLAUDE.md, issue 1552)
  - 952: obs-vban RECEIVE side + the stream role's program audio (issue 1439, design 6338127636: the console's VBAN straight into the OBS obs-vban…
  - 953: The Dante variant of the audio-VLAN leg (issue 1485, strih-snv + stream-snv; issue 1495: a `mac:` leg moving to `vlan:` is retired only…
  - 954: The VBAN-only leg on the console's audio VLAN (ROZHODNUTÉ 6360417876, issue 1439: fact `STRIH_PROGRAM_VBAN_LEG` = `mac:<MAC>` a second NIC…

<!-- rules-split 436acc46 6e475149 feb43495 9ce6bc9e b3d06e8e 75656220 ff9b7026 7f19f97d d0ffeb13 1e35e4eb -->

## Newest sections, in full

## Traps met building it

[… the earlier parts of this section are in the reference file]

- Never `println!` a bench `Run` with `--nocapture`: its Debug prints every emitted record (MBs per
  run). For numbers, copy `src/vban_receive_timeline*.rs` to a scratch dir, append a test that prints
  the compact fields, and run that copy.
- In the obs repo, `rustfmt tests/vendored/tests/support/vban_receive_timeline.rs` formats every `#[path]` child too (the bench, its `wake`
  child, the tests, the worker model).

## Router entry (moved from CLAUDE.md, issue 1552)

- obs-vban RECEIVE side + the stream role's program audio (issue 1439, design 6338127636: the console's VBAN straight into the OBS obs-vban SOURCE, no hub, no PipeWire; the receive timeline -- anchor = the earliest arrival of the first second - length + the fixed Receive Buffer R (default 40 ms, read at create/update only, lifted to one packet + 10 ms with one warning), then the latency HELD: nothing emitted for the anchor's first second (the hold, so libobs never sees a stamp step, ROZHODNUTÉ 6345255813) and the stretch's first output (always an in-time packet: nothing is filled before it) preceded by a LEAD-IN of silence from the worker's now + the 2 ms margin to its stamp (past 2 s off its previous end libobs places a chunk at its arrival, under 2 s a cleared source at its stamp: on its stamp either way), a 64 s least-squares fit of the sender's clock, late outliers not folded, only the RATE followed (<= 5 ppm/step, +-500 ppm), a phase term only outside a +-R/4 dead band (ROZHODNUTÉ 6343922049), stamps never jump, the genlock ASRC on the stamp basis; a lost packet = one slot, CONCEALED when its run is at most 3 slots between two received packets (the previous packet, raised-cosine crossfaded in from the last sample and out to the next packet, decided at the deadline from what is stored then, `vban-conceal.h`, ROZHODNUTÉ 6352253147 b) else silence, a REORDERED packet whose slot is still ahead is stored and played in it (a 64-index arrival mask, never folded, the store kept in slot order), a loss counted and logged by the worker when its slot goes out (`reordered=` / `concealed=` on the status line, ROZHODNUTÉ 6352253147 a); the source emits on its own clock by every slot's DEADLINE (stamp - 2 ms), never on a packet's arrival (ROZHODNUTÉ 6347872706: a playout worker thread per source on the fitted sender-rate line; the deadline is the DECISION point -- a stored packet goes out at the worker's next look, <= 5 ms after it arrived, a missing slot's silence at its deadline, review round 5 -- spawned at the end of update(), stopped + joined at its start and in destroy before the timeline is read or freed, update() under its own mutex, Linux timer slack 1 ns, the lock held only for a decision and a copy, `emit_late_ms=` + `emit_missed=` (slots handed after their stamp, verify item 9 FAILs) on the status line; one shared worker model for the unit Rig and the bench, a bench of a LATE worker), so a late packet = LOST (dropped, its slot already out as silence, the line never moves) and every loss / hiccup holds the realized latency, with or without an encoder, the mix buffering never grows; R per box from the facts (stream-snv 80 ms: mbc's gaps reached 52 ms under production load; stream-pp 40 ms); one counted re-anchor (then the hold) per starve (no packet in time for 1 s on our clock: outage / pause / delay step) / backward / >2 s index jump / format (a varying packet size is not supported: its line names the change, once per status period) / R / fit event; `fit=frozen` when nothing folds for 3 s; the bench replays the worker at its deadlines into a libobs model (both timestamp domains, the 2 s reset, the clear of a stopped source, the no-encoder buffering growth) and grades the realized latency; pure `vban-receive-timeline.h` <-> `obs:tests/vendored/tests/support/vban_receive_timeline.rs` + the parity gate + the two-clock bench + the shipped-`vban-source.c` lift; the `obs-vban receive:` 10 s status line; the Linux strih bundle stages `obs-vban.so`; the facts STRIH_PROGRAM_VBAN_* + STRIH_PROGRAM_AUDIO_INPUT (stream-pp `Zvuk z mixu`, stream-snv `mbc`: mbc.lan's 24-bit 239-frame `stream` to UDP 6980, issue 1462); `scripts/program_audio_vban.py` switches that input keeping the operator's mixer state; setup step 13 moves a stream-role hub aside, verify items 9 / 16 / 34; ROZHODNUTÉ 6359382787: the full-path E2E's BLOCKING program-audio continuity gate `scripts/lib/program-audio-continuity.sh` over the pure `scripts/program_audio_continuity.py` -- the obs-vban status deltas, a buffering-guard line, the ASRC jumps over the recording window read from the stream OBS log between two line marks, a concealed slot is a LOST slot, UNKNOWN fails, the report renders it via `scripts/e2e_report_program_audio.py`) -> `.claude/rules/obs-vban-receive.md` (auto-loads on its `paths:`)
- The Dante variant of the audio-VLAN leg (issue 1485, strih-snv + stream-snv; issue 1495: a `mac:` leg moving to `vlan:` is retired only after the VLAN reads back, filtered meanwhile, fact `STRIH_DANTE_DEVICES`: a real /24 whose connected route stays in table 70, loose rp_filter, applied by reapply with no link change; issue 1519: the filter is dstack's GENERIC pinned dante-leg.nft + its notrack companion (scripts/dstack-leg-filter.pin, fetched by tag, one oneshot, our vban_dante70 table removed after it reads back, avahi deny-interfaces, no leg VBAN, devices `name=arc:cmc:flows` with no RX range) → `.claude/rules/obs-vban-receive.md` (auto-loads on its `paths:`)
- The VBAN-only leg on the console's audio VLAN (ROZHODNUTÉ 6360417876, issue 1439: fact `STRIH_PROGRAM_VBAN_LEG` = `mac:<MAC>` a second NIC (stream-snv) | `vlan:<id>` a tagged VLAN on the rig NIC (strih-snv) | none; a /32 + one policy route for ping replies, the `vban_dante70` nft table (only the sender's VBAN + ping in, echo replies out) by its own oneshot, the slash-form ARP sysctls; the atlantic link-reset trap: a VLAN is created only when absent, never re-created or bounced; setup-strih step 13 / verify-strih item 9 after the role branch) -> `.claude/rules/obs-vban-receive.md` (auto-loads on its `paths:`)
