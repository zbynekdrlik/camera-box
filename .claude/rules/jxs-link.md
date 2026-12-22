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

The full text of this rule is in `.claude/rules-reference/jxs-link.md`, which is not loaded automatically: before you change this area, grep that file for the topic, or take the line number from the index, and read that section there.


**The rig test names a loss inside the PC (issue 1553, report-only):** after the link gate `scripts/e2e_wire_loss.py`
prints `[wire-loss]` lines and the verdict's `wire_loss` block: what the card, the kernel and the program queues of both
OBS boxes lost in the recording window, with the time. A red link with zeros there was lost before the box.

## Index of the full text (line number: section)

- 10: The owner's binding choices (do not re-open them)
- 31: Where things are
  - 33: **The crates (issue 1487).** The modules of this rule live in `vstack:jxs/link` (crate `camera-box-jxs`), the shared `affinity`…
  - 41: Wire format: `vstack:jxs/link/src/jxs_link.rs` module doc is THE definition.
  - 48: **Codec: `vstack:jxs/sys`** (crate `svt-jpegxs-sys`).
  - 54: Sender: `vstack:jxs/link/src/jxs_send.rs` + `vstack:jxs/link/src/jxs_send/handoff.rs` (slice 1b).
  - 202: Send pacing (`vstack:jxs/link/src/jxs_link/pace.rs` pure schedule, `vstack:jxs/link/src/jxs_send/pacing.rs` clock; slice-3 live finding…
  - 244: The automatic pace (`vstack:jxs/link/src/jxs_link/pace_auto.rs` pure, `vstack:jxs/link/src/jxs_send/pace_control.rs` on the packet thread…
  - 270: DSCP (issue 1387 item 4):
  - 277: Receive: `vstack:jxs/link/src/jxs_recv.rs` + `vstack:jxs/link/src/jxs_link/assembler.rs`.
  - 288: Never wait on the SVT decoder without a bound.
  - 300: A bpp change reopens the decoder at the changed picture header
  - 332: Every SVT init is serialized
  - 335: `Yuv422Planes` fields are private and `Encoder::encode_frame` re-checks the planes against the opened geometry before the FFI call (the C…
  - 338: **Probe: `jxs-recv-probe`** (`--features jxs`, CI uploads it in `probe-tools-linux-amd64`).
- 341: Slice 2: the strih OBS source (design 6500573353)
  - 343: The one receive loop: `jxs_recv::JxsReceiver` (`vstack:jxs/link/src/jxs_recv/receiver.rs`, feature `jxs`)
  - 363: The C ABI: `vstack:jxs/recv-ffi` (`staticlib` + `rlib`)
  - 393: The DistroAV source: `vendor/distroav/src/jxs-source.cpp`, kind `camera_box_jxs_source`
  - 448: Live acceptance (supervisor runbook; strih-snv, cam5, rig TEST mode)
  - 489: The measurement burn on a JPEG XS input (live 31.10.2026, design 6543355618)
  - 500: Slice 2 known limits
- 511: Slice 3: the strih program -> stream over JPEG XS (design 6504997031)
  - 517: The codec takes 4:2:0 and 4:4:4 (shared code, not a copy)
  - 530: The sender: a raw planar intake beside the YUYV one (`vstack:jxs/link/src/jxs_send/raw.rs` + `handoff.rs`)
  - 546: The C ABI: `vstack:jxs/send-ffi` (an rlib, carried INSIDE `libjxs_recv_ffi.a`)
  - 574: The DistroAV output: `vendor/distroav/src/jxs-output.cpp`, kind `camera_box_jxs_output`
    - 576: `raw_video` on libobs' video output thread, the program canvas in its own format (NV12 / I420 / I422 / I444; another canvas format refuses…
    - 580: **The stamp:** each frame gets `genlock_emit_timecode_100ns(o->framerate)`, the NDI output's ONE stamp FUNCTION (it lost its `static` in…
    - 591: It hands the frame to `cbjxs_send_frame` (one copy, never a wait); with both pictures in use the frame is dropped and counted.
    - 593: It registers as a wall-stamping genlock sender (`obs_output_set_genlock_wall_stamping`) while it runs.
    - 599: Settings: `jxs_target` (host:port, IPv4), `jxs_stream_id` (1..255, default 100: outside the CAM range), `jxs_pace_mbps` (**default 0 =…
    - 617: Started from a settings file, driven over obs-websocket.
    - 626: Logs (`[distroav] ` prefixed): - `jxs-output: 'camera-box JPEG XS program' created from <path> (read|absent: defaults; enabled=, target…
    - 639: Tests: `tests/distroav_jxs_output_1387.rs` (the decide header's truth table, a g++ `-fsyntax-only -Werror` of the output AND the source…
  - 644: Live acceptance (supervisor runbook; strih-snv -> stream-snv, rig TEST mode)
    - 646: CI green, then the FULL strih bundle deploy on BOTH Linux OBS boxes (strih-snv and stream-snv run the same bundle).
    - 649: Measure strih's encode cost first
    - 653: The receiver on stream-snv
    - 668: **The output on strih-snv:** write the settings file (ssh, as the OBS user), then start it over WS without an OBS restart:
    - 695: Put `JXS PGM` on stream's PREVIEW (Studio Mode) and read it; never cut it to the stream program unasked.
    - 697: **Grade** (10 min): - strih: `jxs-output '...': fps=30.00` every 5 s, `dropped_busy=0`, `refused=0`, `encode_ms_avg` well under 33.3…
    - 714: Leave nothing behind unasked: `StopOutput` + `"enabled": false` in the file, and remove the `JXS PGM` scene on stream, unless the owner…
  - 717: Slice 3 known limits
- 733: The in-OBS JPEG XS indicator + the per-source transport tag (design 6506884476)
  - 738: The state table and its proc handler (DistroAV, strih Linux build only)
  - 767: The decision and the widget (frontend, every build)
  - 801: The per-source transport tag (Sources dock)
  - 812: Tests, mirrors, deploy
- 846: The program encoder runs on the OBS mask (issue 1569, the strih CPU map)
- 858: The automatic bpp (issue 1387, owner decision 6495938345)
  - 860: The back channel: ONE 56-byte receiver report per second
  - 875: The controller is pure: `vstack:jxs/link/src/jxs_auto_bpp.rs` `AutoBpp`
  - 911: How a step reaches the encoder: a NEW session, swapped at a frame boundary.
  - 922: Each change logs ONE INFO line: `jxs send: bpp 6 -> 7 (clean-10s; second: frames=30 encode_p99_ms=14.80 dropped_busy=0 encode_errors=0)…
- 926: Early congestion control: delay before loss (issue 1387 item 2, owner 29.10.2026)
  - 933: The receiver's signal (`vstack:jxs/link/src/jxs_link/congestion_meter.rs`, pure),
  - 946: The sender's half (`PathDelay` in `vstack:jxs/link/src/jxs_congestion.rs`):
  - 968: The sender's controller (`vstack:jxs/link/src/jxs_congestion.rs`, pure, crate root like `jxs_auto_bpp.rs`),
  - 1016: The bench (`vstack:jxs/link/src/jxs_congestion_bench.rs`, test only)
  - 1046: **Known limits:** stepping down through levels during a download, a level climbed through more than 30 steady seconds earlier has no base…
- 1055: FEC with no added latency (issue 1387 item 3, `vstack:jxs/link/src/jxs_link/fec.rs`)
- 1084: verify-strih item 49: a running JPEG XS source loses nothing (issue 1387 item 5)
- 1094: A dead program output after a reboot is caught (4.11.2026, issue 1387)
- 1126: The EVENT contract grades every JPEG XS link (1.11.2026, item `jxs_live`)
- 1155: The sender retries a target it cannot reach yet (1.11.2026)
- 1164: The cameraman HDMI preview is capped at 1080p (1.11.2026)
- 1172: The JPEG XS path is PROVISIONED from the box facts (issue 1387, owner: no hand state)
  - 1179: **The four facts** (`scripts/strih-boxes/<box>.env`, validated by `strih_box_jxs_facts_ok` in the loader):
  - 1194: The cambox (`scripts/lib/cambox-jxs-target.sh`).
  - 1224: The jumbo datagram permission (issue 1543, vstack v0.1.35 = vstack#58).
  - 1262: The workstation boxes (`scripts/lib/strih-jxs-provision.sh`, sourced by strih-provision.sh).
    - 1263: setup-strih step 6, ONE call (`strih_jxs_provision`, setup-strih is at its 1000-line budget): - installs `scripts/obs_jxs_inputs.py` to…
    - 1288: `strih-obs-start.sh` runs `obs_jxs_inputs.py --bootstrap` after the strih_scenes seed when the manifest exists, best effort (a WARN never…
    - 1303: verify-strih item 49 gained `strih_jxs_config_verify_row "$USER_HOME"` (one line): - `(jxs-seed)`: the installed manifest = the facts'…
    - 1316: Read-only check of the live boxes on 31.10.2026: `obs_jxs_inputs.py --verify` from dev1 against strih-snv and stream-snv PASSes every input…
    - 1320: Tests: `tests/python/test_strih_jxs_provision_1387.py` (the facts + validator, the manifest, the program target, the output render, step 6…
  - 1325: Supervisor apply (the lane was code-only)
- 1348: Every JPEG XS input takes only its declared sender (issue 1561, obs#134 / vstack#47)
  - 1354: **The fact:** each seed manifest entry carries `settings.jxs_sender` (`_strih_jxs_entry`'s SENDER, from `scripts/lib/strih-jxs-sender.sh`)…
  - 1363: The camera binding ships ON since obs v0.4.86: the box fact `STRIH_JXS_CAMERA_SENDER_BIND`
  - 1369: **The pick:** obs's Kamera list writes `jxs_port`, `jxs_camera` and the picked manifest entry's `jxs_sender`.
  - 1374: The live counter + gate (owner 8.12.2026: a feature works only with a live counter showing it ON and a gate that FAILs when it is off):
  - 1385: **The node read** (`bundle_state_video.JXS_SRC_SUMMED`) sums `foreign_sender` into the connection's `jxs_foreign_sender`: the counter on…
  - 1388: The E2E continuity gates do not gate it
  - 1390: Rollout (supervisor, off air, one box at a time):
  - 1403: A renumber now couples the boxes
  - 1407: Tests: `tests/python/test_jxs_sender_1561.py`.
- 1409: The program sender's priority + EEVDF slice (issue 1553, vstack#45 / obs#124)
- 1453: The Kamera list: the operator picks the camera (owner 1.11.2026, design 6558038959)
- 1503: The E2E, rig-mode TEST and the soak measure the JPEG XS path (design 6558387590, its slice 1b)
  - 1508: ONE resolver, the facts decide
  - 1520: **The one naming rule** `strih_jxs_input_name` lives in `strih-box-facts.sh` (moved from strih-jxs-provision.sh; the seed manifest still…
  - 1526: **recording-e2e.sh:** the resolve right after `STRIH_LX_GATE_PREFIX` (exit 2 on a refusal, before any rig mutation), together with…
  - 1564: **rig-mode.sh:** the resolve sits between `STREAM_IP=` and `STRIH_PROG_SOURCE=` (above the source guard), so TEST burns follow the JPEG XS…
  - 1569: **av-soak.sh:** resolves once (`die 3` on a refusal); each camera's input is `camera_strih_input` unless `AV_SOAK_STRIH_INPUT_FMT` is set…
  - 1571: **Stays NDI on purpose:** the issue-399 NDI mapping, the NDI cadence heal, the #924 per-input burn clears (the `sweep-off` covers JPEG XS)…
  - 1573: **Testing gotcha:** never `strih_box_known | grep -qxF` under a caller's pipefail: grep's early exit SIGPIPEs the lister and a found box…
  - 1576: Tests: `tests/python/test_program_inputs_1387.py` (every function under `set -euo pipefail`, the resolver over real + edited fact files…
  - 1579: Live acceptance (supervisor, SNV, TEST mode):
- 1585: The E2E's BLOCKING JPEG XS link continuity gate (design 6558387590, its slice 2)
  - 1591: **The decision** is the pure `scripts/jxs_link_continuity.py` (pytest `tests/python/test_jxs_link_continuity_1387.py`, every line rendered…
  - 1616: **The E2E side** is `scripts/lib/jxs-link-continuity.sh` (pytest `tests/python/test_jxs_link_continuity_e2e_1387.py`: a fake READ_CMD RUNS…
  - 1638: **The report** (`scripts/e2e_report_jxs_link.py`, pytest `tests/python/test_e2e_report_jxs_link_1387.py`): `_run_passed` reads the block…
  - 1642: The 703 byte window (merge -> `exit "$GATE"`): 12608 of 14000 bytes after this gate.
  - 1643: **Known limits:** the camera senders' own `jxs send` counters are not read (one more ssh per camera); a whole frame whose every datagram…
  - 1649: Live acceptance (supervisor, SNV, TEST mode):
- 1654: Design 6558387590 slice 3: the report, the handover check and the frozen-input watchdog follow the resolver
- 1681: Supervisor runbook: the saturation test (owner scenario, strih-snv -> stream-snv)
- 1715: Encoder cost on the N150 (29.10.2026, comment 6496253608)
- 1770: Build gotchas
- 1783: Testing gotchas (auto bpp)
- 1795: Testing gotchas (congestion control, four review rounds)
- 1808: Testing gotchas (send pacing)
- 1820: Testing gotchas (slice 2)
- 1834: Testing gotchas (the indicator)
- 1849: Testing gotchas (slice 1b)
- 1863: The dev1 budget (slice 1b, 29.10.2026, Ryzen 7 5800X, encoder pinned to cores 0-1)
- 1879: Live acceptance (supervisor; one SNV cambox, rig TEST mode)
- 1920: Known limits (slices 1 + 1b)
- 1943: One camera, one receive (owner 1.11.2026)
  - 1952: The stream program too (owner 31.10.2026, issue 1387 comment 6543644987; issue 1553).
- 1977: The StopRecord frame (owner 2.11.2026)
- 2005: The program link's resend reserve (issue 1553, ROZHODNUTE 7522032124)
- 2047: The camera link's resend reserve (issue 1553, vstack#64 in vstack v0.1.40)
- 2089: Router entry (moved from CLAUDE.md, issue 1552)

<!-- rules-split b944b98f 717bc5a0 5e32f6ca 9ce6bc9e 09075727 3a37942d 4125f6a9 aede0a0e 6c270d0a 8875389b 8c204df1 7d74950a 7a2eced1 eb2bb193 26820674 ff9b7026 32ce8657 -->

## Newest sections, in full

## The program link's resend reserve (issue 1553, ROZHODNUTE 7522032124)

[… the earlier parts of this section are in the reference file]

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
- **A saved config wins over `jxs.conf` (issue 1643, vcapture v1.9.25):** `PUT :8896/api/config` keeps the target in
  `/var/lib/private/vcapture/config.json`; `vcapture.service.d/state.conf` opens that place. `(ay)` still proves the
  drop-in, and names a saved target in its OK line without judging it. Back to the drop-in = remove the saved file.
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
