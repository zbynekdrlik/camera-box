---
paths:
  - "scripts/program_audio.py"
  - "scripts/foreign_audio_trace.py"
  - "scripts/stream_audio_inventory.py"
  - "scripts/program_audio_ndi.py"
  - "scripts/program_audio_sampler.py"
  - "scripts/program_audio_cg.py"
  - "scripts/program_audio_cg_corr.py"
  - "scripts/program_audio_cg_advisory.py"
  - "tests/python/test_program_audio_cg_advisory_1553.py"
  - "scripts/program_audio_ndi_url.py"
  - "tests/python/test_program_audio_cg_corr_1404.py"
  - "tests/python/test_program_audio_ndi_url_1404.py"
  - "scripts/program_audio_capture.py"
  - "scripts/program_audio_http.py"
  - "scripts/lib/strih-program-audio.sh"
  - "scripts/lib/program-audio-mode.sh"
  - "scripts/program_audio_guard.py"
  - "scripts/program_audio_marker.py"
  - "scripts/program_audio_marker_calibrate.py"
  - "scripts/qpsk_guard_shim.cpp"
  - "scripts/build-qpsk-guard-shim.sh"
  - "scripts/rig_serve_files.py"
  - "scripts/rig-marker-mirror.sh"
  - "scripts/rig_marker_mirror.py"
  - "systemd/program-audio-sampler.*"
  - "systemd/rig-marker-mirror.*"
  - "tests/python/test_program_audio_1404.py"
  - "tests/python/test_program_audio_guard_1404.py"
  - "tests/python/test_program_audio_marker_1404.py"
  - "tests/python/test_program_audio_timeline_1404.py"
  - "tests/python/test_program_audio_bridge_1404.py"
  - "tests/python/qpsk_guard_shim_1404.py"
  - "tests/python/test_rig_marker_mirror_1404.py"
  - "tests/python/test_rig_serve_routes_1404.py"
  - "tests/python/test_program_audio_capture_1404.py"
  - "tests/python/test_program_audio_datestep_1404.py"
  - "tests/python/test_program_audio_http_1404.py"
  - "tests/python/test_strih_program_audio_1404.py"
  - "tests/python/test_program_audio_cg_1404.py"
  - "tests/python/test_program_audio_cg_fleet_1404.py"
  - "tests/python/test_program_audio_cg_main_1404.py"
---

# The stream program-audio guard + the cam2 marker mirror (issue 1404)

Two read-only endpoints:
- **The cam2 marker mirror is a dev1 endpoint** next to the rig lease on :8890.
  dcontroller's `rig-lease-server.py` serves it from its SERVE dir (`scripts/rig_serve_files.py`):
  `$RIG_LEASE_SERVE_DIR` (the units: `/run/rig-lease/serve`, shared by ACL with the dcontroller lease
  server since issue 1603; code default `/var/lib/rig-lease/serve`).
  - **tmpfs:** the mirror rewrites a multi-MB file every 10 s, which must not wear the SSD.
  - **Only the two lease accounts write there** (the `/run/rig-lease` ACL, airuleset#1485): a file is
    served only when `scripts/rig_lease_trust.py` trusts it, never through a symlink
    (`.claude/rules/rig-lease-http.md`, "The shared lease dir").
  - **Never the lease dir or inside it:** the lease dir's existence means `held=true`.
- **The program-audio verdict is served by the sampler itself on stream-snv** (issue 1637)
  (`http://<stream-snv>:8891/program-audio.json`, "The host" below). Its serve dir is its own
  `$XDG_RUNTIME_DIR/program-audio-sampler` (override `$PROGRAM_AUDIO_SERVE_DIR`), never the lease
  server's. The dev1 copy was retired on 8.10.2026 (design 6054654255): the dev1 unit file is
  deleted, and once the dev1 lease server runs this code (a restart while `held=false`, the
  README's post-merge step) it answers its plain 404 for `/program-audio.json`, so a stale file
  left in its serve dir never reads as a live verdict.

| Route | Writer | Contract |
|---|---|---|
| dev1 `:8890/rig-qpsk-markers.csv` | `rig-marker-mirror` `--user` service (`scripts/rig-marker-mirror.sh` → `rig_marker_mirror.py`) | cam2's `/run/rig-qpsk-markers.csv`, complete rows; `text/csv`; `X-Mirror-Age-S` = seconds since new rows last arrived; 404 absent |
| stream-snv `:8891/program-audio.json` | the `program-audio-sampler` `--user` service on stream-snv, which serves it itself | `{schema, ts_utc, age_s, verdict, rms_dbfs, outside_band_pct, window_s, source, last_foreign_ts_utc, last_foreign_age_s, markers_decoded, marker_chain, holes_bridged, bridged_ms, queue_drops, lag_ms, sender_stalls[, cg][, reason]}` (`cg`: the CG arm's block, below); both ages recomputed by the endpoint per request; the two marker counts are null without a full marker span; `holes_bridged`/`bridged_ms` count the bridged holes, `queue_drops` the frames the sampler's own capture queue dropped and `sender_stalls` the sender stalls the look-ahead found, since the sampler started (null while it is not sampling); `lag_ms` = how long the block that completed the judged window waited in the capture queue before the consumer took it (the consumer's backlog, the window's own ~17–85 ms of processing on top; null with no window); 404 absent; unreadable or foreign-owned = UNKNOWN |

The consumer CLI is `scripts/program_audio_guard.py`, used by both YouTube gates (camera-box and
restreamer issue 357):
- exit 0: MEASUREMENT or SILENT, fresh (within `--max-age`), and no FOREIGN window within `--latch-s`.
  A MEASUREMENT must also carry a numeric `marker_chain`: one without it comes from a sampler older
  than the marker requirement and exits 2;
- exit 1: FOREIGN. That includes a stale FOREIGN, and a clean current window when a FOREIGN window
  ended within `--latch-s` (default 30 s, its own hold, longer than `--max-age`): a gate that polls
  at least every ~25 s (a 10 s poll plus the guard's runtime has margin) never misses one;
- exit 2: UNKNOWN, stale (more than 1 s in the future counts as stale), unreachable, or a broken
  HTTP response (fail closed).

It prints one line: `program-audio verdict=<V> rms=<x> outside_band=<y>% age=<s> markers=<n> chain=<c>[ reason=…]`.
Consumers act on the exit code; the line is for logs and people.

The full text of this rule is in `.claude/rules-reference/program-audio-guard.md`, which is not loaded automatically: before you change this area, grep that file for the topic, or take the line number from the index, and read that section there.


## Where does a foreign sound come from (issue 1553)

`python3 scripts/foreign_audio_trace.py` (read-only, ~12 s) names the hop: a stream OBS input besides `mbc`, the
graphics PC, an open mbc channel (from fohmixer's proof), or the measurement channel itself. The E2E runs it
by itself when it refuses the program. rc 0 = clean, 1 = a hop is named, 2 = a needed reading is missing.

## Index of the full text (line number: section)

- 42: Why spectral, not a level bar
- 60: Calibration (6.10.2026) — the constants in `scripts/program_audio.py`, pinned by the tests
- 86: The CG arm: the sampler listens to the CG chain itself (the 3.11.2026 Content ID claim)
  - 93: **The one declaration.** The CG box `CG_BOX_DEFAULT` = `resolume-snv` (env `PROGRAM_AUDIO_CG_BOX`, a fleet name), its audio-carrying NDI…
  - 101: strih-snv finds them by mDNS
  - 105: **The receivers:** one more audio-only `NdiAudioReceiver` per source (the same binding, mDNS only), created before the stream one in…
  - 113: **The level** is the LOUDEST NDI block over the trailing 2 s (`block_level_dbfs` = 10 log10 of the block's mean square over every sample…
  - 117: **The decision** (`overlay`, pure), applied by the sampler to EVERY window it writes, the no-audio UNKNOWN included: - any source HEARD at…
  - 133: Home = `obs_fleet_is_home` semantics
  - 141: **The payload** carries the additive `cg` block (`box`, `home`, `graded`, `status` = `silent` / `cg-audio` / `unreceivable` / `away`…
  - 145: **The guard** needs no new exit path: FOREIGN is exit 1, UNKNOWN exit 2.
  - 150: **Install:** setup-strih step 16e ships `program_audio_cg.py`, `obs_fleet_table.py` and `scripts/lib/obs-fleet.sh` (DATA: the twin parses…
  - 153: Consequence to keep in mind:
- 159: The CG arm's in-program test (the refinement after the owner cleaned mbc, 3.11.2026)
  - 167: **The measure.** The normalized cross-correlation of each CG source (its mono channel mean) against EACH channel of the received program…
  - 181: The lag range is `LAG_MIN_MS=-1000 .. LAG_MAX_MS=+3000`,
  - 200: **The decision.** It is computed only for a source heard at or over -60 dBFS. - The peak is taken by MAGNITUDE (review round 1).
  - 267: Calibration (3.11.2026, dev1, random offsets).
  - 304: **Cost:** ~32 ms of CPU per heard CG source per 2 s window on dev1 (one thread), only while it is heard.
  - 309: **Tests:** `tests/python/test_program_audio_cg_corr_1404.py`. - The synthetic incident: a QPSK-like marker 200-800 Hz plus a room floor…
- 316: The CG arm is ADVISORY while the program tree and the mbc proof hold (issue 1553, ROZHODNUTÉ 25.11.2026)
  - 322: **(a) the program tree**, over OBS-WS read-only through `obs_phase2._conn` / `_rpc` (its production-scene guard) over ONE session kept open…
  - 337: **(b) the mbc proof**: fohmixer's `GET /api/mbc/stream-proof` on the FOH hub (fohmixer issue 267, LAN only, `Authorization: Bearer <the…
  - 344: **Config** in the sampler's env file `~/.config/camera-box/program-audio-sampler.env`: `PROGRAM_AUDIO_MBC_PROOF_URL` +…
  - 349: **The decision** (`decide`, pure; `AdvisoryProbe` thread like `HomeProbe`, owned by `CgArm`): both hold -> `program_audio_cg.overlay`…
  - 357: **Visible:** the payload's `cg.advisory` = `{applies, text, suppressed, tree_age_s, mbc_proof_age_s}` (only with a probe configured); the…
  - 363: **Install:** setup-strih step 16e adds `python3-websocket`, the probe, `dantesync_fleet.py` (the fact parser, `fact_file`), `obs_phase2.py`…
  - 367: **Tests:** `tests/python/test_program_audio_cg_advisory_1553.py`, fakes only (an in-process `obs_phase2` module, a patched `urlopen`)…
  - 369: **After deploy:** set the two env values once fohmixer's endpoint exists, try-restart the sampler, read the start line and the endpoint's…
- 374: Each sampler receiver is pinned to an on-link address (SP-program connections 0, 3.11.2026)
  - 376: **What was found.** avahi on strih-snv lists every RESOLUME-SNV source twice: on enp7s0 at 10.77.9.201, and on the issue-1485 audio-VLAN…
  - 388: **The fix.** `scripts/program_audio_ndi_url.py` `PinnedReceiver`, used for EVERY sampler receiver through `open_receiver` in `main()`. - It…
  - 406: SongPlayer's sender when idle.
  - 409: After deploy, read the endpoint's `cg` block.
  - 411: A guard run against a sampler older than the CG arm
- 415: MEASUREMENT needs the QPSK marker itself (ROZHODNUTÉ 6026577906 + 6026826572)
  - 423: The decoder is the dock's own
  - 433: A raw CRC-valid word is not a marker.
  - 449: **Calibration (7.10.2026)**, through the real sampler loop and the real shim: `scripts/program_audio_marker_calibrate.py` (exit 1 on a…
  - 463: The sampler (`program_audio_sampler.py`):
    - 467: **Warm-up.** Until 4 s of audio arrived since the start, a span restart or a format change, nothing reads MEASUREMENT.
    - 472: The span restarts on a hole in the SENDER's audio timeline, never on dev1's arrival time
    - 627: A chain cut short by bridged audio is never FOREIGN on its own
    - 641: **The capture thread** (design 6037613222; `scripts/program_audio_capture.py`, pinned by…
    - 708: The sender-stall look-ahead
    - 770: A SILENT window empties the span.
    - 773: A missing or unloadable shim
    - 777: A shim built from other sources
    - 779: A MEASUREMENT without `marker_chain` is refused twice.
    - 787: **Install order matters.** The build renames the new library over the old one, never writes it in place: a running sampler keeps its mapped…
    - 789: **Cost:** ~70 ms of decode per 2 s window (4 s stereo span at 48 kHz) plus the FFT.
- 791: The marker mirror: ONE ssh connection, never a login per pass
  - 798: The replay is counted, never guessed.
  - 812: **Name following.** `-F` follows the name through a painter restart (`File::create` = truncate + a new `# qpsk-params` header, which…
  - 814: **No leftover tail.** `--pid=$PPID` (the sshd session) ends the remote tail when the connection drops.
  - 816: **Writes.** Only complete rows are kept, written by temp + rename at most every 10 s and only when something changed.
  - 818: **Rig away = no mirroring.** Before each connection the mirror pings cam2.
  - 827: **Reconnects.** A dropped connection logs `ERROR` with ssh's stderr and backs off 10 → 300 s (back to 10 s after a connection that lived…
  - 831: **Memory.** The copy grows with the painter session (~5 MB a day) in RAM and on tmpfs; cam2 holds the same file in its own tmpfs, and a…
  - 834: **The password** goes through `sshpass -e` (`$SSHPASS`), never argv.
- 837: Traps
- 857: The host: stream-snv since 22.12.2026 (issue 1637), its own endpoint :8891
  - 866: The owner rejected dev1 for the sampler (shared, loaded by other projects' CI: "naozaj to musi bezat tu na dev1?!").
  - 870: Its own read-only endpoint
  - 884: The dev1 copy is retired (8.10.2026, design 6054654255).
  - 894: **The unit** `systemd/program-audio-sampler.strih-snv.service` (a TEMPLATE) is installed as the operator's `--user`…
  - 928: Provisioning = setup-strih step 16e
  - 942: **verify-strih item 41** (`strih_program_audio_grade_report`, 3 rows): files + unit + enabled; the shim current; the unit's state against…
  - 959: **rig-mode.sh** (`scripts/lib/program-audio-mode.sh`, sourced; one call each, after the relay step): TEST leaves the marker, clears a…
  - 969: The shared read-only handler drops an idle client after 10 s
  - 971: **strih-snv's stack:** Python 3.14.4 and apt's numpy 2.3.5 (dev1: 3.12 + 2.4.6).
  - 974: strih-snv's USB 5 GbE NIC still has rx_missed bursts (issue 1242 / 1387): NDI rides TCP/RUDP, so they show as late bursts, which the…
- 977: Router entry (moved from CLAUDE.md, issue 1552)

<!-- rules-split b01914db 21c7bfb5 f811f430 2218b1d6 484b661e 17d56fb3 3425b334 31ba706d 1905f99c b70f0688 b269fa51 9ce6bc9e d4c3c319 b55dcbb4 0d26d371 063de7c9 065dea32 c183fe74 ff9b7026 e6108dfc -->

## Newest sections, in full

## The host: stream-snv since 22.12.2026 (issue 1637), its own endpoint :8891

[… the earlier parts of this section are in the reference file]

- **Provisioning = setup-strih step 16e** (`scripts/lib/strih-program-audio.sh`, as root):
  - apt `python3-numpy` only when missing, then an `import numpy` preflight;
  - the sampler's import closure + the shim's C++ source, its two vendored headers and the build
    script into `/usr/local/lib/camera-box` in the checkout layout (pinned against the real import
    closure by a test), each written only when it differs. The sampler compares the decoder it loads
    with those sources, and the build script builds from them;
  - the shim built AS THE OPERATOR (`sudo -u newlevel env HOME=…`) into the default
    `~/.local/lib/camera-box/libqpsk-guard-shim.so`, only when missing / unloadable / built from other
    sources. A library in the operator's home is never loaded as root (the state check runs as the
    operator too);
  - the rendered unit written only when it differs, `enable`, a daemon-reload when the unit changed, a
    `try-restart` when anything changed. NEVER a start (enable-only).
  - newlevel has no passwordless sudo on strih-snv: everything root goes through setup-strih itself.
    The firewall is off; no ufw rule is added.
- **verify-strih item 41** (`strih_program_audio_grade_report`, 3 rows): files + unit + enabled; the
  shim current; the unit's state against the TEST marker:
  - the state is re-read up to 3 x (1 s apart) while it is in a transition: a starting sampler
    settles, a crash loop (`activating`, auto-restart) stays and is a FAIL. `failed` is a FAIL. An
    EMPTY answer (the operator's user manager unreachable) reads `unreadable`, a FAIL naming linger;
  - running WITHOUT the TEST marker = a FAIL (review round 4): EVENT mode, yet running -- rig-mode.sh
    event's stop failed or timed out, or the marker was removed by hand;
  - running in TEST mode = its endpoint must answer a FRESH verdict at the port/bind of its env file
    (`PROGRAM_AUDIO_HTTP_PORT` / `_BIND`, parsed like systemd reads it -- whitespace around `=`
    dropped, never sourced; a wildcard bind read on 127.0.0.1), read up to 3 x (a grade right after
    step 16e's try-restart, before the bind). Fresh = the guard's own window, -1 s <= `age_s` <= 10 s
    (`STRIH_PROGRAM_AUDIO_FUTURE_TOLERANCE_S` / `_MAX_AGE_S`, pinned to `program_audio_guard`'s
    `NEGATIVE_AGE_TOLERANCE_S` / `DEFAULT_MAX_AGE_S`): strih-snv is the dantesync date master, so a grade
    right after its nightly step can read a verdict slightly in the future. A running sampler with
    port 0 is a FAIL;
  - down WITH the TEST marker = a FAIL; down without it = a NOTE (EVENT mode, or never put in TEST
    mode: setup-strih's own step 17 runs right after an enable-only install).
- **rig-mode.sh** (`scripts/lib/program-audio-mode.sh`, sourced; one call each, after the relay step):
  TEST leaves the marker, clears a failed state (`reset-failed`: a crash loop that hit StartLimitBurst
  refuses the next start for up to 300 s), `systemctl --user start`s the unit and reads its state 2 s
  later (a Type=simple unit reads active the moment it is forked, so a sampler that dies on import
  would pass an immediate read); EVENT removes the marker, stops it and clears a failed state (`stop`
  leaves a failed unit failed, which item 41 would FAIL in EVENT mode). Over plain ssh as the operator
  (`sshpass … timeout … ssh`, `UserKnownHostsFile=/dev/null`; a plain ssh command gets
  `XDG_RUNTIME_DIR=/run/user/1000` on strih-snv); report-only: a WARNING naming the state, never
  rig-mode's exit status (a stopped sampler fails closed for its consumers). A Windows strih is one
  SKIP line.
- **The shared read-only handler drops an idle client after 10 s** (`ReadOnlyHandler.timeout`): the
  endpoint listens on 0.0.0.0 on a production box with no firewall; the lease server gets it too.
- **strih-snv's stack:** Python 3.14.4 and apt's numpy 2.3.5 (dev1: 3.12 + 2.4.6). The sampler suites
  and the marker calibration (bar a min chain 6, bar b unchanged) also pass under Python 3.14.2 +
  numpy 2.3.5 on dev1 (`uv run --no-project --python 3.14 --with numpy==2.3.5 --with pytest`).
- strih-snv's USB 5 GbE NIC still has rx_missed bursts (issue 1242 / 1387): NDI rides TCP/RUDP, so they
  show as late bursts, which the sender-timeline logic keeps.

## Router entry (moved from CLAUDE.md, issue 1552)

- stream program-audio guard (strih-snv) + dev1 cam2 marker-log mirror (issue 1404: the YouTube channel guard — `program_audio_sampler.py` receives `STREAM-SNV (stream)` audio-only over a ctypes libndi binding (the in-repo NDI receiver is video-only; private empty NDI_CONFIG_DIR = mDNS only), classifies every 2 s by the share of energy OUTSIDE the 200–800 Hz marker band (per-channel powers summed, never a downmix; the declared 1 kHz measurement tone line removed first) + a level gate: MEASUREMENT / FOREIGN ≥ 30 % / SILENT < −60 dBFS / UNKNOWN, calibrated on 1851 real measurement windows (max 25.3 %) and live SongPlayer music (88–94 %); MEASUREMENT also needs the cam2 QPSK marker (a timecode chain ≥ 4 over the trailing 4 s, repeating indices dropped) from the dock's decoder via the g++-built `scripts/qpsk_guard_shim.cpp`; the marker span restarts on a hole in the SENDER's NDI audio timestamps, not on the host's arrival time (a late burst from a starved sampler keeps it, a fleet date step matched to the host's own wall step is no hole at all; the 1 s arrival gap only for a frame without a timestamp; a capture thread only captures + queues; a short chain over bridged audio reads UNKNOWN, never FOREIGN; the sampler serves its own :8891 endpoint and moved to strih-snv: an E-core --user unit at normal priority, setup-strih step 16e, verify-strih item 41, rig-mode TEST starts / EVENT stops it; the consumers switched, so the dev1 :8890 route and the dev1 unit are gone, issue 1404 8.10.2026), and a spectral FOREIGN reads FOREIGN in the warm-up too; a FOREIGN latch; `program_audio_guard.py` exit 0/1/2 fail-closed, server-side ages; the mirror is ONE long-lived ssh `tail -c +1 -F` stream (a cam2 login writes 11 lines into its persistent stick journal — never a login per pass; a counted replay, paused while the rig is away on the mobile link, RTT > 20 ms); the mirror's serve dir `$XDG_RUNTIME_DIR/rig-lease-serve`, the sampler's its own `$XDG_RUNTIME_DIR/program-audio-sampler`; the dev1 mirror unit ships disabled) → `.claude/rules/program-audio-guard.md` (auto-loads on its `paths:`)
