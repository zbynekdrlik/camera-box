---
paths:
  - "scripts/program_audio.py"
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

## Why spectral, not a level bar

The owner rule (issue 1404 comment 6016489928): nothing copyrighted on YouTube. A level bar cannot
tell the loud healthy QPSK marker from music. The marker (carrier 442 Hz) and its room sit in
200–800 Hz, so the verdict is the share of energy OUTSIDE that band:
- the FFT is per channel and the channel POWERS are summed. Never a mono downmix: the marker is on
  L and R ~10 ms apart, and an anti-phase pair would cancel to zero;
- the level gates SILENT;
- a NaN/Inf sample is UNKNOWN.

**The declared measurement tone lines** (`MEASUREMENT_TONE_LINES_HZ = (1000.0,)`, ±3 Hz) are
removed before measuring, from the level and from both sides of the share.
- The plan's Task 5 CG clip plays the QPSK marker over a −30 dBFS 1 kHz bed. Marker + bed read
  84 % outside the band, which would make every CG session stop itself.
- Why not count the bed as measurement: the louder bed would then dilute foreign content under it.
- A bed-only program reads SILENT.
- The Task 5 generator must import this constant.

## Calibration (6.10.2026) — the constants in `scripts/program_audio.py`, pinned by the tests

| Audio | windows | outside_band_pct | rms dBFS | verdict |
|---|---|---|---|---|
| Session recordings rec2/rec3a/rec3b/session (48 k stereo) | 1851 | 9.1 … 25.3 (p99 23.7) | −37.0 … −34.9 | MEASUREMENT |
| LIVE stream program via NDI (`STREAM-SNV (stream)`) | 15 + 11 | 12.4 … 22.1 | −35.9 … −35.5 | MEASUREMENT |
| LIVE SongPlayer program via NDI (`RESOLUME-SNV (SP-program)`, music) | 8 | 87.6 … 94.0 | −15.4 … −14.6 | FOREIGN |
| Generated white / pink / speech-shaped noise | — | 97.6 / 81.2 / 42.2 | (−20) | FOREIGN |

`FOREIGN_OUTSIDE_BAND_PCT = 30` (4.7 points over the measurement maximum) and
`SILENT_RMS_DBFS = −60` (23 dB under the quietest measurement window).

Known limits:
- **Quiet foreign content is missed.** Foreign content mixed well BELOW the measurement level is
  not caught: pink noise at −6 dB under it reads 26.2 % (at −3 dB, 32.3 %, caught). Music at
  program level is ~20 dB over the measurement and reads ~90 %.
- **In-band music mixed UNDER a marker that still decodes reads MEASUREMENT.** The chain stands and
  the share stays in band. The measurement-clip-only rule for SongPlayer and the cg OBS (plan
  Task 5) is the control for it.
- **Both limits bit live on 3.11.2026** (a CG song under the marker, 13.6-21.3 %, claimed by
  Content ID). The control for audio from the CG chain is now the CG arm (next section), never a
  re-tuned share threshold: the claimed windows sat inside the real measurement range.

Re-calibrate only from real program audio. Use `analyse()` over 2 s windows of a stream recording
or of a live NDI receive, and never tune the threshold to pass a single run.

## The CG arm: the sampler listens to the CG chain itself (the 3.11.2026 Content ID claim)

"Praise - Elevation Worship" (SME) was claimed on the E2E VOD "camera-box E2E 138687756"
(2.11.2026 22:24-22:31Z). The song was played on the CG box (resolume-snv: Arena + SongPlayer + the cg
OBS) outside the E2E and reached the stream program `mbc` 15-20 dB under the cam2 marker; every window
read MEASUREMENT (design comment on issue 1404, 3.11.2026). Owner rule: only the cam2 sync signal may
reach the stream. `scripts/program_audio_cg.py`:
- **The one declaration.** The CG box `CG_BOX_DEFAULT` = `resolume-snv` (env `PROGRAM_AUDIO_CG_BOX`,
  a fleet name), its audio-carrying NDI outputs `CG_NDI_OUTPUTS` = `SP-program` (SongPlayer's program
  sender) + `cg-obs` (the cg OBS output), the NDI machine name = the row's declared computer name in
  `OBS_FLEET_IDENTITY` (`RESOLUME-SNV`). So the sources are `RESOLUME-SNV (SP-program)` and
  `RESOLUME-SNV (cg-obs)`. `PROGRAM_AUDIO_CG_SOURCES` (`|`-separated full names) overrides for ops and
  tests. A box with no declared computer name is FATAL at start (UNKNOWN + exit 1), never a guess.
  The cg OBS's third output `RESOLUME-SNV (CG OVERLAY)` is NOT declared: read 3.11.2026 it connects
  and delivers no audio frame at all, so it would read unreceivable for good.
- **strih-snv finds them by mDNS** (the sampler's private empty NDI config): `avahi-browse -tpr
  _ndi._tcp` on strih-snv, 3.11.2026, lists `RESOLUME-SNV (SP-program)` :5961, `(cg-obs)` :5962 and
  `(CG OVERLAY)` :5963 at 10.77.9.201 (and 10.77.7.107). After a deploy, read the endpoint's `cg`
  block: both sources must show `connections` 1 and a small `audio_age_s`.
- **The receivers:** one more audio-only `NdiAudioReceiver` per source (the same binding, mDNS only),
  created before the stream one in `main()` through `program_audio_cg.open_arm` (a failed receiver
  closes the ones before it), started inside the run's `try`, and stopped + closed by `close_arm`
  (a receiver whose capture thread is still in the SDK call is never closed). The wiring is pinned
  by `tests/python/test_program_audio_cg_main_1404.py` with fakes for every SDK piece. Each runs in its own `CgSourceMonitor` thread that only
  captures and keeps each block's level with its arrival time. Read live from dev1 on 3.11.2026
  (8 s, read-only): both senders deliver audio frames continuously (190 / 51 frames), SP-program
  -35.1 dBFS, cg-obs -10.3 dBFS at that moment.
- **The level** is the LOUDEST NDI block over the trailing 2 s (`block_level_dbfs` = 10 log10 of the
  block's mean square over every sample and channel), not the stream-side `analyse()` level: no tone
  line is removed (the measurement clip's 1 kHz bed is CG audio too) and a short phrase cannot hide in
  a window average.
- **The decision** (`overlay`, pure), applied by the sampler to EVERY window it writes, the no-audio
  UNKNOWN included:
  - any source HEARD at or over `program_audio.SILENT_RMS_DBFS` (-60, never retyped) and not MEASURED
    absent from the stream program (the in-program test, the next section) -> FOREIGN,
    reason `cg-audio: '<source>' at <x> dBFS -- the CG box ... carries audio ...`, home or away
    (review): audio the sampler really receives is on this LAN, the home probe reads only the cg
    OBS's OBS-WS (SongPlayer can play while that OBS is down) and lags up to 30 s. The sampler's
    `write()` latches every FOREIGN, so the guard keeps exit 1 for its latch hold (30 s). A stream
    FOREIGN that already has a reason keeps it;
  - the CG box away -> the not-receivable rule below is not graded (`cg.graded` false, `status`
    `away`), the window otherwise unchanged;
  - home (or not probed yet: counted as home, fail closed) and a source with no audio block for `CG_NO_AUDIO_S` (5 s = the sampler's
    `NO_AUDIO_TIMEOUT_S`), an error frame / a broken capture, or a non-finite sample -> UNKNOWN over a
    MEASUREMENT/SILENT window (`cg source not receivable while the CG box ... is home`), never over a
    stream FOREIGN or UNKNOWN;
  - otherwise the window's verdict and reason byte for byte.
- **Home = `obs_fleet_is_home` semantics**, through the python twin in `scripts/obs_fleet_table.py`
  (`fleet_is_home`: the `OBS_FLEET_HOME` force-list, `always` / `retired` / `traveling` = resolves AND
  OBS-WS :4455 answers; parity with the bash lib pinned by `tests/python/test_program_audio_cg_fleet_1404.py`
  through the lib's resolve/probe seams, which the twin reads too: `OBS_FLEET_RESOLVE_CMD`,
  `OBS_FLEET_STATUS_PROBE_CMD`). A `HomeProbe` thread probes every 30 s, so a DNS lookup or a
  TCP connect never stalls the consumer. Away at an event = not graded: the CG box then is not on our
  LAN, so its audio cannot be on our mbc either. No identity check (`obs_fleet_poll_now`'s ssh
  `hostname`) here: the probe runs every 30 s on a production box.
- **The payload** carries the additive `cg` block (`box`, `home`, `graded`, `status` =
  `silent` / `cg-audio` / `unreceivable` / `away`, `silent_below_dbfs`, one entry per source with
  `level_dbfs`, `audio_age_s`, `connections`[, `error`]); without a CG arm (`run(cg=None)`, the loop
  tests and the calibration CLI) no payload has a `cg` key.
- **The guard** needs no new exit path: FOREIGN is exit 1, UNKNOWN exit 2. Its line now also shows the
  sampler's FOREIGN reason (`reason=cg-audio: ...`); a spectral FOREIGN has none, so that line is
  unchanged. The av-gate session start (`youtube_leg_e2e.py do_start`) refuses and the live watch
  (`do_watch`) stops the broadcast on it: pinned through the REAL guard over payloads the REAL loop
  wrote (`tests/python/test_program_audio_cg_1404.py`).
- **Install:** setup-strih step 16e ships `program_audio_cg.py`, `obs_fleet_table.py` and
  `scripts/lib/obs-fleet.sh` (DATA: the twin parses its `OBS_FLEET` and `OBS_FLEET_IDENTITY` blocks)
  in the checkout layout; the closure test pins it.
- **Consequence to keep in mind:** a measurement clip PLAYED on SongPlayer (the issue-1404 Task 5
  clip, the opt-in CG_CHAIN profile) is CG audio too. Since the in-program test (next section) it
  reads FOREIGN `cg-audio` only when it reaches the stream program, which is exactly a CG segment
  carrying the clip on YouTube. Such a segment needs a decision on the ticket first, never a quiet
  exemption here.

## The CG arm's in-program test (the refinement after the owner cleaned mbc, 3.11.2026)

The strict arm refused every YouTube stage while the CG box played anything. On 3.11.2026 the owner
cleaned mbc ("mbc upravene aby bol len meraci signal"), and the program then carried only the marker
(rms -44.9 dBFS, 15.0 % outside the band). The CG still played (cg-obs -9.8 dBFS), so every window
read FOREIGN `cg-audio`. `scripts/program_audio_cg_corr.py` now asks whether a heard CG source is
IN the program.

- **The measure.** The normalized cross-correlation of each CG source (its mono channel mean)
  against EACH channel of the received program (`STREAM-SNV (stream)`, the same sampler), best
  channel wins.
  - Both sides are resampled to 8 kHz by FFT and PRE-WHITENED: each spectrum is divided by its own
    magnitude smoothed over 40 Hz. That removes the music's tilt and the FOH EQ, and makes the null
    close to white noise.
  - Both sides are band-limited to 800-3500 Hz. The bottom edge is the top of the marker band
    (`program_audio.BAND_LO_HZ..BAND_HI_HZ`, notched from both sides), so the marker never
    correlates, and no mains hum or bass is shared by accident. The top edge keeps coherence under a
    sample-clock mismatch: a mix +50 ppm off moved the median NCC 0.21 -> 0.17.
  - The program segment takes a FULL Hann window. With 50 ms tapers, its loud in-band marker cut at
    the edges leaked an edge pattern that made two INDEPENDENT markers correlate at 0.40-0.43 (a CG
    playing the measurement clip would have read PRESENT). The CG keeps 50 ms tapers so every lag of
    the range sees it at full weight.
- **The lag range is `LAG_MIN_MS=-1000 .. LAG_MAX_MS=+3000`,** on the NDI sender timestamps of both
  sides (both boxes run the fleet dantesync). Review round 1 widened it from -500..+1500.
  - The +3000 ms end: the CG -> FOH/mbc -> Dante or VBAN -> stream OBS path. That is the stream
    OBS's audio buffering plus mbc's A/V offset, or through the strih program (`2ME PGM`, ~1 s
    genlock hold) both OBS buffers, with margin.
  - The real lag was NEVER measured: the CG did not reach the program once the sampler could hear
    the CG. A lag outside the range is not searched and reads ABSENT. Whitened peaks are one sample
    wide, so an "edge of the range = UNDECIDED" rule would catch nothing.
  - Measure the real lag the first time a CG source reads PRESENT (`lag_ms` in the payload), and
    narrow the range only from that.
  - The -1000 ms end: a CG NDI copy stamped after its physical output (the cg OBS's buffering grows
    128-362 ms), plus margin.
  - The program segment (`PROGRAM_SEGMENT_S` 4 s) is the newest one whose CG counterpart over the
    whole range is already buffered. It must end within `MAX_SEGMENT_AGE_S` (3 s) of the newest
    program audio.
  - Bounded rings: the program in the consumer (`run()`, fed in `place()` at each frame's timeline
    stamp, real frames only) and each CG source in its `CgSourceMonitor` (mono), `RING_S` = 10 s by
    stamp, and capped at `RING_MAX_SAMPLES` (`RING_S` x 192 kHz), so a frozen or backward sender
    stamp cannot grow a ring.
- **The decision.** It is computed only for a source heard at or over -60 dBFS.
  - The peak is taken by MAGNITUDE (review round 1). A console channel with its polarity flipped, a
    miswired balanced cable or an inverting hop put the song in with the sign flipped, and a signed
    maximum read that ABSENT. `ncc` keeps its sign (negative = inverted).
  - The decision table (`judge` per window, then `confirm`):

    | peak \|NCC\| | earlier window at its lag (any kind, \|ncc\| >= 0.04, last 2, <= 5 s) | reads |
    |---|---|---|
    | >= `STRONG_NCC` 0.12 | not needed | PRESENT -> FOREIGN |
    | `DETECT_NCC` 0.07 .. 0.12 | yes | PRESENT -> FOREIGN |
    | `DETECT_NCC` 0.07 .. 0.12 | no | ABSENT `unconfirmed` |
    | < 0.07 | -- | ABSENT |
    | not computable | -- | UNDECIDED -> FOREIGN (fail closed) |

  - PRESENT -> FOREIGN, with the ncc and lag in the reason.
  - **Confirmed across windows** (`confirm`, E2E 41742028800, 4.11.2026): ten isolated windows read
    PRESENT at |ncc| 0.071-0.083 with lags that jumped (+2734 / -998 / +623 ms) while mbc carried only the
    marker -- the live null reaches past 0.07 on the busy rig, the 990-window dev1 null did not. A real
    CG in the program correlates at ONE lag window after window (the 4 s segments overlap by 2 s). So a
    PRESENT with |ncc| >= `STRONG_NCC` 0.12 counts at once; a weaker one only when one of the same
    source's last `CONFIRM_WINDOWS` (2) earlier raw windows, ended at most `CONFIRM_SPAN_S` (5 s)
    before it, peaked within `LAG_AGREE_MS` 5 ms of its lag: a PRESENT, or an ABSENT at |ncc| >=
    `AGREE_FLOOR_NCC` 0.04 whose segment does NOT overlap this one (>= `PROGRAM_SEGMENT_S` 4 s apart:
    the next window shares 2 s of program, so a null peak can repeat at its lag); else it reads ABSENT
    `unconfirmed`.
    - **Why any kind (review of 3662dfa599):** keyed on a previous PRESENT, a song whose |ncc| at its
      one lag went 0.09 / 0.05 / 0.08 / 0.06 / 0.10 never read FOREIGN: each ABSENT window broke the
      chain. Now the third window reads FOREIGN (the first, 4 s back, vouches), and an ABSENT 4 s
      back vouches too.
    - **The memory** (`remember`, kept per source in `CgArm.state`): the computed windows with their
      judged segment end (`Correlation.seg_end`). A window on a segment already held replaces it and
      never agrees with itself, so a frozen program ring (the sampler's no-audio UNKNOWN path calls the
      arm every window) or a repeated read never self-confirms. An UNDECIDED carries no lag and is not
      kept (it is FOREIGN on its own). A quiet window (the source under the silence bar) keeps the
      memory: a song passage under the bar is the loudness twin of the ABSENT dip, and the memory
      ages by the segment end stamps anyway. Every source forgets it when the arm runs without a
      program ring.
    - **The null chance of a same-lag agreement:** a null window peaks at a uniform lag of the 32001
      lags of -1000..+3000 ms at 8 kHz; +-5 ms is 81 of them, p = 0.0025 per independent earlier
      window. Only the window 4 s back is independent (disjoint segment); the overlapping one vouches
      only as a PRESENT (the old rule's exposure). Measured on the 4.11.2026 long null (below): 15 of
      992 windows at |ncc| >= 0.04 (1.5 %) = ~4e-5 per weak null PRESENT; at the live weak-PRESENT rate
      of E2E 41742028800 (10 in ~120 windows) ~3e-6 per window, ~0.1 % of 300-window runs. WORST case
      (the busy rig's null clearing the floor every time, unmeasured: that run kept no per-window
      ncc/lag): 0.0025 per weak PRESENT, ~2e-4 per window, ~6 % of 300-window runs. If a live replay
      shows the vouching rate over ~1 %, raise `AGREE_FLOOR_NCC`; never lower it without one.
    - Cost: a CG under ~-20 dB in the program is caught one or two windows (2-4 s) later; the synthetic
      song 24 dB under the marker is caught within its first three windows on advancing rings.
    - Tests: `tests/python/test_program_audio_cg_confirm_1404.py` (the shapes, the floor, the span, the
      window count, a frozen ring, the forget branches, an UNDECIDED between two PRESENT windows).
  - ABSENT -> no FOREIGN from that source; the payload source shows `in_program` ABSENT and the
    block status reads `not-in-program`.
  - UNDECIDED -> today's strict FOREIGN, with `not proven absent from the stream program (<why>)`
    (fail closed). That covers: no sender stamp on the newest frame, too little audio buffered (a
    sampler start, a CG that just started), a CG behind the program by > 3 s, segment coverage
    < 95 %, the CG segment < `MIN_CG_DBFS` -80 dBFS (an effectively empty segment; it was -50 until
    E2E 41703531109 on 3.11.2026, where an idle SongPlayer at -52 dBFS read UNDECIDED and the strict
    arm stopped a clean YouTube stage: the CG is digital and the NCC level-independent), a digitally
    silent program, < -90 dBFS in the correlation band, and a non-finite sample.
  - Any exception in the correlation (`program_audio_cg._correlate`) is UNDECIDED `correlation failed:
    <exc>`, never a crash of the consumer loop. A raising ring push in a CG capture thread is that
    source's error (it reads unreceivable), never a dead thread.
  - A bridged program hole leaves the 4 s segment under 95 % covered once it passes ~200 ms, so that
    window is UNDECIDED (strict FOREIGN while the CG plays). That is fail-closed, so it costs at most
    a false refusal.
  - A silent CG keeps today's behaviour (the not-receivable rule while home). A source with no
    correlation at all (`CgArm.state()` without a program ring) is the strict rule.
- **Calibration (3.11.2026, dev1, random offsets).** Read-only NDI receivers, 60-70 s each: the live
  stream program from dev1, cg-obs on strih-snv (from dev1 its VLAN route delivered only ~360 ms
  bursts every 2 s), SP-program from dev1.
  - Null, over the -1000..+3000 ms range by |NCC|: live CG against the live program (the CG absent
    by the cleanup) and against the committed clip, 90 trials: peak 0.026-0.045. Theory:
    1/sqrt(2 x 2700 Hz x 4 s) = 0.0068 per lag.
  - Detection: the same live cg-obs mixed 18 dB under the program level, 600 ms late: 0.117-0.313
    (median 0.19). 24 dB under: median 0.12, min 0.026 in a quiet passage. 50 ppm fast: median
    0.16. `DETECT_NCC` 0.07 = 1.6 x the null maximum.
  - The LONG live null (review round 2): 600 s of the live stream program and the live SP-program
    read together from dev1 at their real sender stamps, every 2 s window, plus the CG shifted by
    60/120/180 s: 990 windows ABSENT (2 UNDECIDED: the CG segment under -50 dBFS), |NCC| p50 0.030,
    p99.9 0.042, max 0.043, none at or over 0.07. One E2E grades a few hundred windows, so the margin
    holds against false refusals. Recipe: `~/.claude/work-products/issue-1404-cg-corr/` (probe
    `probe_sp.py`, `longnull.py`; `longnull2.py` adds the level scaling and replays `confirm`).
  - **The -80..-50 dBFS band (review finding 4, 4.11.2026 02:26-02:36 UTC):** the same recipe again,
    600 s each of `STREAM-SNV (stream)` and `RESOLUME-SNV (SP-program)` from dev1 at nice 19, 992
    windows (the CG shifted by 0/60/120/180 s). SP-program was NOT idle then (window level p5 -43.1,
    p50 -39.3 dBFS), so the idle -52..-60 dBFS signal itself was not caught; each window's CG was
    then scaled to -60, -70 and -80 dBFS:
    - at its own level, -60 and -70 dBFS: 992 ABSENT, |ncc| p50 0.031, p99 0.042, p99.9 0.045, max
      0.046, none >= 0.07, none confirmed (the whitened NCC is level-independent while the band
      clears `MIN_BAND_DBFS`);
    - at -80 dBFS: 444 ABSENT, 548 UNDECIDED (533 the CG segment under `MIN_CG_DBFS`, a hair under
      the window's -80.0; 15 no band energy over -90 dBFS), so the floor's edge fails closed;
    - so no false PRESENT anywhere in the band and the floor stays at -80. Not covered: the real
      noise floor of an idle sender (dither, a gate) at -70 differs from a scaled song; catch an idle
      SP-program with `probe_sp.py` before lowering anything.
  - Clock-rate mismatch was measured at +50 ppm only. A larger crystal error loses coherence over
    the 4 s segment first in the top of the band.
  - Known limit: a passage more than ~24 dB under the program level can read ABSENT in one window.
    A strong PRESENT (>= 0.12), or a weak one an earlier window confirms at its lag, latches the
    guard's 30 s hold, and a song has louder passages, so the 3.11 shape (15-20 dB under the marker)
    is caught.
  - Re-calibrate only from real audio: two audio-only probe receivers (`program_audio_ndi`, nice 19)
    record `np.save` arrays and stamps; slices then go through `judge` as frames. Never tune the
    threshold to pass one run.
- **Cost:** ~32 ms of CPU per heard CG source per 2 s window on dev1 (one thread), only while it
  is heard. Both CG sources playing: ~3 % of one core.
  - Never a BLAS call (`np.dot`): its OpenBLAS worker threads spun to 15x that CPU under load.
  - The program is whitened again for each CG source. Computing it once per window would halve the
    cost if it is ever needed.
- **Tests:** `tests/python/test_program_audio_cg_corr_1404.py`.
  - The synthetic incident: a QPSK-like marker 200-800 Hz plus a room floor plus a music-like signal
    18 dB under the marker, 600 ms late = PRESENT; absent = ABSENT. Every lag of the range is found.
  - The committed real clip with the song = PRESENT; its null stays under 0.75 x the threshold.
  - Each UNDECIDED cause, the rings, the overlay and the payload, and the loop handing the arm the
    program's own frames.

## The CG arm is ADVISORY while the program tree and the mbc proof hold (issue 1553, ROZHODNUTÉ 25.11.2026)

Owner ruling (issue 1553 comment 7174499060), from the findings 7174372378 + 7174384065: stream-snv's
program tree (`Development` = `PRO` nested + `JXS PGM src`) has ONE audio input, `mbc`, so CG audio can
reach the stream only through the mbc mix, and fohmixer can prove that mix carries HAND 1 sync only.
Goal: SongPlayer no longer needs blanking for YouTube/FB tests. `scripts/program_audio_cg_advisory.py`:
- **(a) the program tree**, over OBS-WS read-only through `obs_phase2._conn` / `_rpc` (its
  production-scene guard) over ONE session kept open between reads (`ProgramTreeReader`; a failure
  closes it, the next read reconnects; the probe's stop shuts it for good, so no read in flight
  reconnects; a session per read would log ~5,800 connect/close pairs a day
  on the broadcast box): GetCurrentProgramScene, GetSceneItemList / GetGroupSceneItemList descending
  nested scenes and groups, ENABLED items only, plus GetSpecialInputs (the global audio devices mix into
  every output) and the transitions (GetCurrentSceneTransition and the program scene's own
  GetSceneSceneTransitionOverride, its kind from GetSceneTransitionList; a kind outside OBS's built-in
  silent ones, a stinger, reads as another audible input). Known limit: during a cut the OUTGOING scene's inputs stay in the
  mix for the transition's length. An input is audible when GetInputAudioTracks has a track on (mixers != 0) and
  GetInputMute is false; an input without audio answers request code 604 (not audible); any other error
  = unreadable. Holds when no audible input but the program-audio input = STRIH_PROGRAM_AUDIO_INPUT of
  the stream box's fact file (`PROGRAM_AUDIO_STREAM_BOX`, default stream-snv -> `mbc`), never a literal.
  Read every 15 s, valid 45 s (`TREE_INTERVAL_S` / `TREE_MAX_AGE_S`). An answer is as old as its
  read's START (a slow read never looks fresh).
- **(b) the mbc proof**: fohmixer's `GET /api/mbc/stream-proof` on the FOH hub (fohmixer issue 267,
  LAN only, `Authorization: Bearer <the hub's automation token>`, JSON `{ok, ts, open, hand1_sync_only,
  outputs, age_ms}`, `ok:false` + `reason` when it cannot read). Holds on `ok` true AND `hand1_sync_only`
  true. Read at most once a minute (`MBC_PROOF_INTERVAL_S` 60, a failed attempt counts), the answer
  cached; its age = our read's age + the hub's `age_ms` (the hub caches one walk per 30 s), valid
  150 s (`MBC_PROOF_MAX_AGE_S`: two missed reads + the hub's cache). A missing / negative /
  non-numeric `age_ms` is unreadable.
- **Config** in the sampler's env file `~/.config/camera-box/program-audio-sampler.env`:
  `PROGRAM_AUDIO_MBC_PROOF_URL` + `PROGRAM_AUDIO_MBC_PROOF_TOKEN_FILE` (a 0600 file holding the token,
  read per request; never in git, argv or a log). Either absent = NO probe = the strict arm exactly as
  before (one `CG arm strict (no ... configured ...)` start line). `PROGRAM_AUDIO_STREAM_OBS_PASSWORD`
  (default none: the rig runs no auth).
- **The decision** (`decide`, pure; `AdvisoryProbe` thread like `HomeProbe`, owned by `CgArm`):
  both hold -> `program_audio_cg.overlay` returns the window's OWN verdict and reason (no FOREIGN, no
  UNKNOWN, no latch); `pcg.suppressed` names what the strict arm would have made of it. A stream-side
  spectral FOREIGN / UNKNOWN is never touched. Either proof unreadable, stale or false -> the strict arm,
  byte for byte. A failed read REPLACES the last good one (strict at once). Any exception in a read
  (a `SystemExit` from obs_phase2 included) is an unreadable reading, and a probe thread that died reads
  strict (`cg strict (the advisory probe thread stopped)`). fohmixer's `reason` / `open` text is cleaned
  of control characters and cut to 120 characters before our log and payload.
- **Visible:** the payload's `cg.advisory` = `{applies, text, suppressed, tree_age_s, mbc_proof_age_s}`
  (only with a probe configured); the sampler logs each change (advisory on, strict with why, a
  suppression starting / ending), never per window; the guard line appends
  `cg advisory (mbc proof: hand1 sync only, program tree: mbc only)` and
  `-- strict would be <V>: <reason>` when the arm would have acted, on a fresh PASSING line only (never
  a stale or refusing one). The note is display only.
- **Install:** setup-strih step 16e adds `python3-websocket`, the probe, `dantesync_fleet.py` (the fact
  parser, `fact_file`), `obs_phase2.py` with its lazy imports and every stream-role fact file (DATA:
  `PROGRAM_AUDIO_STREAM_BOX` picks one; the closure test derives them from STRIH_ROLE=stream). A
  missing websocket-client reads unreadable (strict), never a dead thread.
- **Tests:** `tests/python/test_program_audio_cg_advisory_1553.py`, fakes only (an in-process
  `obs_phase2` module, a patched `urlopen`), green under `unshare -n`.
- **After deploy:** set the two env values once fohmixer's endpoint exists, try-restart the sampler,
  read the start line and the endpoint's `cg.advisory` (`applies` true with SongPlayer playing). Not
  yet read live: that stream-snv's tree reads `mbc` only to this probe (`NDI 2ME PGM` nested in `PRO`
  is hidden + muted per the 25.11 collection read; if it ever reads audible the arm just stays strict).

## Each sampler receiver is pinned to an on-link address (SP-program connections 0, 3.11.2026)

- **What was found.** avahi on strih-snv lists every RESOLUME-SNV source twice: on enp7s0 at
  10.77.9.201, and on the issue-1485 audio-VLAN leg enp7s0.70 at 10.77.7.107.
  - The leg keeps 10.77.7.0/24 in routing table 70 only (`ip route get 10.77.7.107` = via 10.77.8.1).
  - libndi (mDNS through avahi) picks one address when the receiver is created and never re-picks.
    The sampler's SP-program receiver sat in SYN-SENT to 10.77.7.107:5961 for 3 h (connections 0;
    the CG arm UNKNOWN once cg-obs went quiet). Fresh probes took .201 four times out of five.
  - The pick also happens on a RECONNECT. At 16:51 the cg-obs connection (connected to .201 at
    -13.5 dBFS) dropped and came back in SYN-SENT to 10.77.7.107:5962. The endpoint read UNKNOWN
    `'RESOLUME-SNV (cg-obs)' no audio for 1807.1 s (connections=0)` while both senders were
    announced and resolume.lan:4455 answered.
  - The stream receiver never hits this: `STREAM-SNV (stream)` has one record, on the rig NIC.
  - The strih OBS is not affected: its extra-IP discovery list resolves at 10.77.9.201.
- **The fix.** `scripts/program_audio_ndi_url.py` `PinnedReceiver`, used for EVERY sampler receiver
  through `open_receiver` in `main()`.
  - It parses `avahi-browse -tpr _ndi._tcp` (decimal `\DDD` escapes) and keeps the records whose
    address the MAIN table reaches on-link (`ip -4 -o route get` with no ` via `).
  - It creates the receiver with `p_url_address` = `<ip>:<port>`, the name kept. With no on-link
    record it falls back to the name, exactly as before.
  - After `REPIN_AFTER_S` (15 s) without a connection it re-resolves, at most every 15 s. A new URL
    re-creates the receiver in the capture thread; `connections()` shares the lock. A failed create
    keeps the old receiver.
  - Still no connection after `RECREATE_AFTER_S` (60 s) at the SAME url: it re-creates the receiver
    there anyway, at most every 60 s. Each re-create is one `NDI receiver '<name>' re-created after
    N s without a connection at <url>` line.
  - After `RECREATE_FRUITLESS_MAX` (3) re-creates without a connection (the CG box away, the sender
    off), the re-creates and the avahi browse back off to every `RECREATE_BACKOFF_S` (300 s). A
    connection resets it. A failed create counts as an attempt (review round 1: it was retried on
    every capture call).
  - `PROGRAM_AUDIO_NDI_PIN=0` creates every receiver by name only (the tests' conftest sets it, so no
    test reads dev1's live avahi; a rollback).
- **SongPlayer's sender when idle.** It delivers audio frames continuously: 68 s read from dev1,
  2050 frames, no timestamp gap, -36..-55 dBFS. So the 5 s no-audio rule does not misfire once
  SP-program is received.
- **After deploy, read the endpoint's `cg` block.** Both sources must show `connections` 1, and the
  journal must show one `NDI receiver '<name>' created at 10.77.9.201:<port>` line per CG source.
- **A guard run against a sampler older than the CG arm** still reads the old payload (no `cg`
  block) as before: the arm protects only once the sampler on strih-snv runs this code (setup-strih
  step 16e try-restarts it). Read the endpoint's `cg` block after a deploy.

## MEASUREMENT needs the QPSK marker itself (ROZHODNUTÉ 6026577906 + 6026826572)

The spectral share is necessary, not sufficient: a soft chord or a melody inside 200–800 Hz has
almost nothing outside the band (Design-question 6026559236). The only property unique to the
measurement is the cam2 QPSK marker. So MEASUREMENT = the spectral condition on the current 2 s
window AND a timecode chain of at least `MARKER_CHAIN_MIN` = 4 markers over the trailing 4 s of
contiguous non-silent audio, read per channel (never a downmix), best channel.

**The decoder is the dock's own**, never a third copy. `scripts/qpsk_guard_shim.cpp` is a thin C ABI
(`qpsk_guard_decode_channel`) over `cb_scan_markers` in
`vendor/av-sync-dock/src/camera-box-marker-scan.hpp`, the C++ port pinned to `vstack:av/marker/src/qpsk_marker.rs`.
- It runs with the dock's constants: 442 Hz, c = 1, threshold 0.35. They match `rig60()`,
  `DOCK_QPSK_THRESHOLD` and the painter log's `# qpsk-params` line, pinned by a test.
- It returns each CRC-valid word as (start sample, index) and decides nothing.
- `scripts/build-qpsk-guard-shim.sh` builds it with g++ (no cargo) into
  `~/.local/lib/camera-box/libqpsk-guard-shim.so` (override: `QPSK_GUARD_SHIM`).
- `scripts/program_audio_marker.py` loads it with ctypes.

**A raw CRC-valid word is not a marker.** Preamble + zero nibble + CRC-4 is only 12 bits per screen
pass, and in-band tonal audio passes the screen at thousands of positions. A raw count of ≥ 2 per
window passed held chords (75/300 windows) and band-limited noise (297/300). The rule, per channel,
in `program_audio.py` (`marker_candidates`, `marker_chain`, `span_markers`):
1. **Merge one marker's re-hits.** Same-index words less than 0.25 s apart are one marker.
2. **Drop repeating indices.** An index whose words lie 0.25 s or more apart is dropped entirely.
   - The emitter's index is frame_id mod 256 at 60 fps, so it wraps every 256/60 = 4.27 s, longer
     than the span. That is why `MARKER_SPAN_S` must stay < 4.27 s (pinned).
   - Decided on the whole index, never by chaining re-hits: a dense run of one index (every 70 ms)
     spans more than 0.25 s and is dropped, not merged into one marker.
   - Without this step a held tremolo chord read a chain of 4 window after window (each dense
     same-index run crosses any 60/s line once; 6026817074).
3. **Count the chain.** The most remaining markers, ≥ 0.25 s apart, on one line
   `idx_j − idx_i ≡ round(60·Δt)` (mod 256, ±2).
4. **Decide.** MEASUREMENT needs chain ≥ 4; below = FOREIGN; no chain = UNKNOWN.

**Calibration (7.10.2026)**, through the real sampler loop and the real shim:
`scripts/program_audio_marker_calibrate.py` (exit 1 on a failed bar).

| Bar | Audio | Result |
|---|---|---|
| (a) real: chain ≥ MIN + 2, 0 FOREIGN | rec2 / rec3a / rec3b / session, 1847 judged windows | chain 6–8, minimum 6 (rec3b at 292 s, committed as `tests/fixtures/program_audio_1404/rec3b-290s-stereo-48k.flac`) |
| (a) | Task 1 fixtures, 51 judged windows | minimum 6 (`s3-A-vod`, the first span after the stream began) |
| (b) synthetic in-band: a FOREIGN in every 3 consecutive windows | 50 trials × 10 windows, −30 and −15 dBFS | worst chain held over 3 windows: chords 1, tremolo chords 1, melody 1, band-limited noise 3 |

The tests run bar (a) on the fixtures + the committed clip, and bar (b) on 3 trials per class and
level. Re-run the full calibration after any decoder or rule change:
`python3 scripts/program_audio_marker_calibrate.py --real <the four recordings> --synthetic-trials 50`
(`--classes` splits the synthetic run; each class takes ~1.5 min on dev1).

**The sampler (`program_audio_sampler.py`):** the rules below were found and measured while the
sampler ran on dev1 (until 8.10.2026; strih-snv serving since 7.10.2026), so their text says "dev1". Since then it runs only on
strih-snv, where "dev1's wall step" and "dev1's arrival time" mean strih-snv's own; strih-snv is the
fleet's date master.
- **Warm-up.** Until 4 s of audio arrived since the start, a span restart or a format change,
  nothing reads MEASUREMENT. A window whose spectrum alone says FOREIGN (`spectral_foreign`: level
  ≥ −60 dBFS and ≥ 30 % outside the band) reads FOREIGN and starts the latch (ROZHODNUTÉ 6027706292
  item 1: only MEASUREMENT needs the marker chain). Every other warm-up window, SILENT included,
  reads UNKNOWN.
- **The span restarts on a hole in the SENDER's audio timeline, never on dev1's arrival time**
  (design 6030385284, Approach 1; `frame_continues` in `program_audio.py`, pinned by
  `tests/python/test_program_audio_timeline_1404.py`).
  - Why: the old rule (no audio block for over 1 s) read 57 spurious `MEASUREMENT -> UNKNOWN` in 6 h
    on 7.10.2026, all `receive gap of 1.0–2.0 s` while worktree lanes loaded dev1. The sampler was
    starved and the NDI SDK handed the queued audio over in one late burst; nothing was lost.
    Restreamer's watchdog stops a YouTube session on 2 consecutive UNKNOWN polls or 3 within 60 s.
  - The rule: every NDI audio frame carries the SDK `timestamp` (100 ns, the sender's submission
    time). `expected = prev_timestamp + prev_samples / sample_rate`. Within ± (one frame + 20 ms)
    = ±41.3 ms at 1024 samples / 48 kHz it CONTINUES, whatever the arrival gap (logged as a
    `late burst … the marker span is kept`). Farther off it is a DISCONTINUITY and the window and
    span restart (`audio timeline discontinuity: the frame sits +X ms off …`).
  - It also closes the old reverse hole: audio LOST while blocks kept arriving under 1 s apart was
    stitched into one span and could read one false FOREIGN (review of 6027557132: 4 of 762 cut
    clips). A lost stretch longer than the tolerance now moves the timestamps and restarts the
    span. A shorter one is still stitched: one missing frame (21.3 ms) always, two or three when the
    sender's jitter pulls the next stamp back inside 41.3 ms. The lane's review probe cut 1–3 frame
    holes into the three real fixtures (45 positions per case, exact and jittered stamps, the real
    decoder shim): 0 FOREIGN windows. A frame the sampler drops itself (sample rate ≤ 0) is such a
    hole too.
  - **A hole up to 250 ms AHEAD of the timeline is BRIDGED, never a restart** (design 6036098516,
    Approach 1; `HOLE_BRIDGE_MAX_MS`, `frame_continues` returns `Continuity(kind, missing_samples)`,
    pinned by `tests/python/test_program_audio_bridge_1404.py`).
    - Why: on 7.10.2026 11:30–12:35 the journal held 55 discontinuities, all POSITIVE, 42 of them
      +41.4…+52.6 ms = two NDI frames (2048 samples) plus send jitter, arrival gap 0.1 s, never
      answered by a negative step. The receiver dropped frames while dev1 was loaded, and every hole
      cost a 4 s warm-up (`timeline_breaks=33 UNKNOWN=22` in one summary); restreamer's watchdog
      stopped its YouTube gate on it (dev CI 37602415434).
    - The rule: tolerance < offset ≤ 250 ms → `round(offset·sr)` zero samples go through the window
      accumulator before the frame and the span is kept (one `audio timeline hole: … bridged with N
      zero samples (X ms), the marker span is kept` line). Behind the timeline beyond the tolerance
      (an overlap, a backward jump), a hole over 250 ms, a sample-rate change at the hole and an
      undefined timestamp restart as before. The bridged frame's offset is a hole, never jitter, so
      it stays out of `max_offset_ms`.
    - **The chain is decoded over the REAL samples only.** The accumulator and `MarkerSpan` carry a
      real-sample mask; `decode_real_samples` hands the decoder each delivered stretch on its own and
      moves the word times to their timeline place, so the zeros (and the edges next to them) can
      never add a word. Probe before the change: decoding the zero-filled span found words starting
      inside the zeros (4 in one chord trial) and a chain one higher than the delivered stretches in
      3 of 40 in-band trials. A span with no bridge decodes in ONE call as before, so the bars cannot
      move (re-run 7.10.2026: bar a 1847 windows min 6, bar b chords/tremolo/melody 1, bandnoise 3).
    - **The level is the delivered samples' own** (`analyse(samples, sr, real)`, review round 1).
      Over the window with its zeros the level falls (a 250 ms hole = −0.58 dB, two thirds zeros
      = −4.8 dB), and quiet broadband music just over the −60 dBFS bar read SILENT, which the gate
      passes. A window with nothing delivered is UNKNOWN.
    - **The spectral share stays a ratio of the delivered signal.** Zeros add no energy to either
      side. Music windows with 2–11-frame holes or two thirds zeros keep their share within 5 points
      (pink ~80 %, speech-shaped ~42 %, all over the bar).
    - **Residual: a hole can lift a REAL measurement window over the bar (a false FOREIGN).** The
      measurement's in-band energy comes in marker bursts (a decoded word every ~0.5 s), so a hole
      that removes a burst raises the share of what was delivered. Random positions on the full
      rec3b + rec2 recordings, 5340 window cases each: one 2-frame hole crossed the bar 3 times
      (worst 32.8 %), two holes in one window 8 times (worst 53 %). A 5 ms fade of the hole edges
      gave 2 and 10: a fade does not lower the rate (in one case, rec3b window 64, the edge step alone
      carried the window over the bar, 32.8 % -> 29.3 % faded), so no fade is applied. Before the
      bridge the window holding a hole was never judged (the span restarted, UNKNOWN). Reported on
      the Design-question thread (6036260703) next to the date step.
    - Restreamer's safety checks, pinned: BROADBAND music (pink) arriving before, across or after a
      bridged hole reads FOREIGN in the same window and starts the latch with the same payload as
      without the hole; music two thirds bridged zeros never reads MEASUREMENT and the decoder never
      sees a bridged sample. An in-band chord (FOREIGN only through a short chain) now reads UNKNOWN
      while its span holds bridged audio and FOREIGN at most two windows later: the rule-A
      trade-off below (ROZHODNUTÉ 6037765523), never MEASUREMENT.
    - Replay of the 55 live offsets as real holes (frames dropped, the rest as send jitter) through
      the real decoder on rec2 and session (20 min each): 49 bridged, 6 UNKNOWN (only the holes over
      250 ms: 256.3, 337.8, 357.6, 543.0, 556.2, 571.7 ms), 0 FOREIGN, minimum chain 7.
    - **A FORWARD timestamp step with no sample lost** (Design-question 6036260703) pushed every later
      marker round(60·δ) indices off the line when bridged: +50…+250 ms on the committed clip gave
      2 FOREIGN windows, minimum chain 3. The fleet date step is now matched to dev1's own wall step
      (DATE_STEP, below), and a sender stall by the look-ahead (below).
  - Fallback: only when a timestamp is undefined (`INT64_MAX` = `NDIlib_recv_timestamp_undefined`,
    or ≤ 0) the old arrival rule applies (`RECEIVE_GAP_S` = 1 s, logged `receive gap of … (no NDI
    sender timestamp …)`). An NDI error frame still restarts the span unconditionally (stricter
    than the fallback; 0 error frames in the 6 h live journal).
  - The 10-minute summary counts `timeline_breaks`, `late_bursts` and `receive_gaps` (fallback only),
    and reports `max_offset_ms`: the largest |offset| of a frame that continued, i.e. the sender's
    jitter against the 41.3 ms tolerance (the margin to watch), then `holes_bridged` and
    `bridged_ms`; a restart after an NDI error frame shows as `error_frames`. Each restart, each
    late burst and each bridge also logs one line. Since design 6037613222 the line also carries
    `queue_drops`, `max_lag_ms` and `date_steps`, and since the look-ahead `sender_stalls` and
    `max_stall_ms` (all between `bad_rate_frames` and `timeline_breaks`, so the older field anchors
    keep their neighbours). A held frame's decision lands in the interval in which the look-ahead
    decides it (up to 4 frames later).
  - STEP 0 (7.10.2026): a second, read-only sampler instance (private serve dir) took the live
    `STREAM-SNV (stream)` for 25 min while dev1 ran test suites and the marker calibration.
    70 304 frames (comment 6030714990):
    - the one arrival gap over 1 s (1.25 s; the old loop logged `receive gap of 1.2 s` and
      `MEASUREMENT -> UNKNOWN`) sat +0.87 ms on the timeline, and the burst after it delivered
      1259 ms of audio within 50 ms: nothing lost;
    - all 14 gaps of 0.5–0.96 s and all 140 over 0.2 s were on the timeline;
    - the submission jitter reached −21.1 / +24.5 ms (p99 11.7 ms) against the ±41.3 ms
      tolerance: no false discontinuity in 70 302 continuous pairs;
    - ONE real hole was off it: +199.8 ms with a 0.19 s arrival gap. Its frames were never
      delivered, the old rule stitched across it, and the stream OBS log shows nothing at that
      moment, so where they were lost is not known;
    - the SDK `timestamp` and the sender's `timecode` agree to 2 µs: both are its wall clock at
      submission (`vendor/distroav/src/ndi-output.cpp`, `genlock_wall_now_100ns`);
    - a second 20-min run of the NEW loop on the live sender (56 250 frames): jitter up to 29.5 ms
      (p99 18.2, so the margin to 41.3 ms is ~12 ms: watch `max_offset_ms`), 0 timeline breaks,
      0 receive gaps, 599 MEASUREMENT windows and only the start-up UNKNOWN.
    A probe can reuse the scratch recipe: subclass `NdiAudioReceiver.capture` to log
    `frame.timestamp`, run `program_audio_sampler.run` with a private serve dir, never the live
    one, and never restart the live unit for it.
  - **A dantesync date step is DATE_STEP, never a hole** (design 6037613222; `frame_continues(...,
    wall_steps=...)`, `WallSteps`, pinned by `tests/python/test_program_audio_datestep_1404.py`).
    - dev1 runs the same fleet dantesync as the stream box (both followers, the same announced
      `date_offset_seq`), so dev1's own wall clock steps at the same instant. On strih-snv, the
      date MASTER, its own wall step is announced together with the stream box's follower step.
    - The capture path reads dev1's wall-minus-monotonic offset with every block: ONE bracketed read
      (`read_wall_offset_ns`: monotonic, wall, monotonic; the wall placed at the middle; a bracket over
      1 ms is retried 3 times, else no reading). Frequency slewing moves both clocks alike, so the
      offset changes only on a STEP; a change of 5 ms or more between two readings is a dev1 step.
    - A FORWARD timestamp jump over the tolerance that matches a forward dev1 step of the same size
      (±20 ms), seen within the last 2 s, is a DATE_STEP: no zeros, no restart; the next frame is
      judged against the stepped one, so the timeline is re-based. One dev1 step excuses one jump
      (it is consumed). A `audio timeline date step: … nothing lost` line, `date_steps` in the summary.
    - Without a matching dev1 step (dev1's dantesync missed it, or stepped more than 2 s earlier, or
      the sender's jump came first) the rules stay: a forward jump up to 250 ms is bridged, a larger
      one or a backward one restarts the span (one UNKNOWN, never FOREIGN).
    - Only FORWARD jumps (the design). A backward date step still costs one warm-up.
    - The match only looks BACK: dev1 must have stepped before the first stepped frame arrives (the
      stream box and dev1 step at the same announced instant, the frame then needs the network and
      the SDK). If dev1 steps later, or corrects its date by slewing / micro-steps instead (its
      `/status` shows `date_slew_active` / `date_micro_active`), the jump falls back to the bridge or
      a restart. Confirm the order at the next nightly step before calling DATE_STEP live: the
      journal's `timeline date step` line, never a `bridged with` line, at the step time.
    - The two windows whose span holds a DATE_STEP count as holed for the short-chain rule below:
      the ±20 ms match can absorb a small real loss (one frame plus negative jitter).
    - Micro-corrections of a few ms stay inside the tolerance.
  - Residual limits: a sender stall whose catch-up frames do not bring the timeline back within the
    tolerance in 4 frames (a stall of ~150 ms or more) is bridged as a hole of its smallest offset
    although nothing was lost (a holed span, rule A); a sender with no timestamps falls back to the
    arrival rule and its old limit.
  - **Test trap: a fake decoder must follow the stretch it is handed.** With a bridge in the span
    the decoder is called once per delivered stretch, and `FixedChain` returns the same 8 words for
    every call, so the copies collide on rule 2 and a measurement span reads FOREIGN. Loop tests
    with a bridge use `_TimelineMarkers` (markers written into channel 0 at ~−100 dBFS on the
    sender timeline, read back where the sampler puts them) or the real shim.
  - **Test trap: a hole exactly AT a limit is decided by the stamps' floor rounding.** 1024-sample
    frames at 48 kHz are 213 333.3 units of 100 ns, so a test hole meant as "+250.0 ms" lands a few
    units over or under the limit depending on the frame index (one landed as a discontinuity).
    Pin a boundary with 4800-sample frames (exactly 1 000 000 units), and keep loop tests a little
    inside it (249 ms).
  - Tests: the fakes use a local `_Block` with a timestamp field, so they exercise the loop, not the
    binding; `pan.AudioBlock` defaults `timestamp` to undefined, so an old fake (2 fields) runs the
    arrival fallback. `program_audio_marker_calibrate.py` stamps its blocks on a continuous
    timeline, so the bars run the same path as the service.
  - **Trap: the tolerance scales with the block size.** The committed fixtures
    (`tests/fixtures/youtube_leg_1404/*.flac`) are 16 kHz MONO, not the live 48 kHz stereo. The old
    sampler tests feed 1600-sample blocks = 100 ms frames, so the tolerance there is 120 ms and a
    50 ms date step would read as continuous. The timeline tests use `sr // 50` (20 ms) blocks, so
    the tolerance (40 ms) matches the live 41.3 ms, and 6 s is a whole block count.
  - The previous-frame rule and the `max_offset_ms` bookkeeping are pinned by mutants: judging with
    the current block's size, a break feeding the max, a dropped `abs`, no reset, and late bursts
    left out each fail a test.
- **A chain cut short by bridged audio is never FOREIGN on its own** (ROZHODNUTÉ 6037765523,
  restreamer run 37602415434; `classify(..., holed=True)`).
  - When the trailing span holds bridged samples (a bridged hole or a queue drop) and the spectrum
    is measurement-like, a chain under 4 reads UNKNOWN with the reason `marker chain N < 4 over a
    span holding X ms of bridged audio -- … never FOREIGN on its own`. A spectral FOREIGN stays
    immediate, holed or not.
  - The live case: 14:17:37 `MEASUREMENT -> FOREIGN … marker_chain=3` after 16 "holes" of
    +41…+54 ms in 13 s. Replayed on the committed clip through the real decoder: the STALL shape
    (below) gives 3 FOREIGN windows with chain 3 before, 3 UNKNOWN after; the same 16 holes as REAL
    loss give chain 4–8 and no FOREIGN either way.
  - Trade-off, accepted by the owner: an in-band chord during a holed span reads UNKNOWN instead of
    FOREIGN, and FOREIGN comes once the 4 s span no longer holds the bridged audio (at most two
    windows later). Every consumer fails closed on UNKNOWN; restreamer stops on 2 consecutive
    UNKNOWN or 3 within 60 s. Broadband music keeps its same-window FOREIGN.
- **The capture thread** (design 6037613222; `scripts/program_audio_capture.py`, pinned by
  `tests/python/test_program_audio_capture_1404.py`).
  - Why: the single loop called `NDIlib_recv_capture_v3` and did the window work (FFT, ctypes decode,
    JSON writes) in one thread. Under load it stopped calling the capture for up to 2 s, and the
    SDK, which holds about 1.3 s of audio, dropped the oldest.
  - The thread only blocks in the capture call (ctypes releases the GIL), stamps the arrival time and
    the dev1 wall offset, and appends to a queue bounded at 10 s of audio. It never runs the FFT, the
    decode or a write (a test spies the thread names). The consumer is the old loop, unchanged except
    that it takes items from the queue.
  - A full queue drops the NEW frame and counts it (`queue_drops`, summary + JSON). The drop rides on
    the next queued AUDIO block (never an error item or an empty block: the consumer does not judge
    those, so the hole would be lost), and the consumer reads it as a hole of exactly the dropped
    audio: a BRIDGE of those samples up to 250 ms, or of the whole offset when the timestamps show
    more missing; a span restart beyond 250 ms or behind the dropped audio. It is logged
    `queue overflow: N frames (X ms) dropped by the sampler's own capture queue -- …`. Every branch
    is pinned in the pure decision, including a drop with send jitter (bridged with exactly the
    dropped samples, never round(offset·sr)). Without timestamps a drop is bridged too, but an
    arrival gap over 1 s still takes the arrival-fallback restart.
  - An NDI error frame is queued as an error item (the span restarts as before), and the thread waits
    one capture timeout. Any other exception in the capture call is handed to the consumer, whose
    next get raises it, so the sampler exits non-zero and systemd restarts it (never a live consumer
    reading "no audio" forever).
  - Shutdown: SIGTERM sets the flag, the consumer returns, `CaptureThread.stop()` waits for the thread
    to leave the SDK call, and only then is the receiver closed (destroying it under a running
    capture would crash the SDK; if the thread is still inside after the join, the receiver is left
    to the process exit). The JSON then reads UNKNOWN `sampler stopped` as before.
  - `max_lag_ms` in the summary is the oldest captured item the consumer took (its backlog), and
    `lag_ms` in the JSON is the lag of the window it judges: a consumer that falls behind its 10 s
    queue never passes for a fresh one (`ts_utc` is the write time). The arrival gaps (late bursts)
    are now the capture thread's own.
  - `run(capture=None)` (the calibration CLI and every loop test) keeps the capture call in the loop
    through `SyncCapture`, the same items without a thread, so the bars and the loop tests run the
    same consumer deterministically. It reads NO wall clock unless `wall_offset` is passed: a real
    dantesync step during a test or a calibration run must never turn a bridge into a date step.
  - **STEP 0 (7.10.2026, Design-question 6037861831):** two read-only probes on the live
    `STREAM-SNV (stream)`, private serve dirs, side by side at nice 10, 720 s under the natural load
    (load avg 6–18, other projects' CI). Single loop: 5 losses from its own starvation (arrival
    gaps 1.74–2.03 s, 362–826 ms lost each, a span restart each); capture thread: 0 (its largest
    gap between two captures 0.51 s). Both also saw 2 losses at the same moments (418/579 ms and
    224/449 ms): a whole-process stall that also starved the SDK's own threads. The receiver holds
    more than one thread of its own (`ndir:audio`, `ndir:reconn` ×N for the RUDP connections).
  - **CPU priority (STEP 0 run 2, comment 6038303132).** Four busy loops at nice 0 in the lanes' own
    cgroup, 600 s, three capture-thread probes side by side: nice 10 lost audio 13 times (7.2 s, 9 of
    them its own), nice 0 and nice 0 + `CPUWeight=1000` 4 times each (2.9–3.1 s), and those 4 were ONE
    box-wide event that hit every receiver on dev1 at once, the live unit included (+1638.5 ms at
    12:48:10Z; dev1 IO pressure, 4.7 GB swap in use; the stream OBS log quiet). So `Nice=10` is
    gone from the unit; that is the measured cure.
    - **No host tuning (coordinator, 7.10.2026): the unit runs the sampler at NORMAL priority** (no
      `Nice=`, no `CPUWeight=`). A `--user` unit cannot lower nice on dev1 anyway (`systemd-run
      --user -p Nice=-5` runs at nice 0 with no error, RLIMIT_NICE 0), and on strih-snv a CPUWeight
      would rank the sampler ahead of OBS in the same slice. The sampler logs one start line,
      `scheduling nice=N cpus=<list> cpu.weight=W` (a WARNING only at a positive nice).
    - A `--user` CPUWeight competes only inside the user's own slice; against other users' load the
      passive run's capture thread at nice 10 had no loss of its own.
    - A system unit with a realtime capture thread was weighed and not taken: the remaining losses
      are box-wide, and the SDK's own receive threads (`ndir:*`) stall with them. The real answer
      to dev1's load was the move to strih-snv (below).
  - **Most "holes" are not lost audio: a SENDER stall.** 20 of the 22 forward steps over the
    tolerance in the 720 s run were identical in all three receivers (both probes and the live
    unit, to 0.1 ms) and each was followed by two frames at −21.1 ms: the cumulative offset returns
    to within ±1.1 ms. The stream OBS stamps an NDI audio frame with its wall clock at SUBMISSION;
    its audio thread stalls ~64 ms (`audio-stall #1367: tick_gap_max_ms=58…68` every minute) and
    then submits three frames back to back. The bridge inserts ~43 ms of zeros for audio that was
    never lost, and every later marker sits 2.6 indices off the line. That is the 14:17:37 false
    FOREIGN. Rule A alone turned it into UNKNOWN, which did NOT end the YouTube stop: the live
    pattern replayed read `U U M M M M U M U U M` (two UNKNOWN in a row, three within ~20 s), enough
    for restreamer's 2-consecutive / 3-within-60 s rule. The look-ahead (next section) ends it.
- **The sender-stall look-ahead** (ROZHODNUTÉ on issue 1404, the answer to Design-question
  6037861831; `program_audio.resolve_ahead` + `program_audio_sampler.HeldFrames`, pinned by
  `tests/python/test_program_audio_stall_1404.py`).
  - A frame more than the tolerance AHEAD of the timeline (beyond any known queue drop), with no
    matching dev1 wall step and no format change, is HELD (`judge_continuity` kind `ahead`), and so
    are up to `STALL_LOOKAHEAD_FRAMES` = 4 frames after it (~85 ms).
  - Each held frame's CUMULATIVE offset is measured against the frame before the step: its stamp
    minus (that frame's stamp + its duration + every held frame before it + the first frame's known
    drop). Summed as integer differences: a live stamp (~1.8e16) does not fit a float exactly.
  - The first held frame back at or under the tolerance decides at once: a SENDER STALL. Nothing
    lost: no zeros (only the first frame's known queue drop), the span kept, `sender_stalls` +1
    (summary + JSON) and `max_stall_ms`. The frames before it are filed at their TIMELINE place,
    never at their late stamps, so the next frame is judged against the timeline (a +100 ms stall
    spread over three frames is one stall, never a −58 ms backward jump). A live stall (+42/−21/−21)
    decides at its first follower, so it costs no wait. No log line per stall (~2 a minute live);
    the summary carries them.
  - None back after 4 followers: the hole = the SMALLEST cumulative offset. Up to 250 ms (with the
    known drop) a BRIDGE of exactly that (`audio timeline hole: the frame sits +X ms ahead … the
    smallest offset +H ms is the hole … bridged with N zero samples`), else a restart (`audio
    timeline discontinuity: … the smallest offset over the next N frame(s) …`). A late-stamped frame after a real loss is filed at
    its place behind the hole, so the zeros are the lost audio, never the late stamp's offset.
  - Every held frame is decided, never lost: a frame that cannot join (a known queue drop, another
    rate or channel count, no stamp) decides the held ones first with what arrived (`complete`), and
    so do a quiet capture poll, an NDI error frame (the held audio belongs to the old span) and the
    loop's stop.
  - The window holding a stall is NOT holed (no zeros), so rule A never touches it: the in-band chord
    around a stall reads FOREIGN in the same window as without it (restreamer's safety test). Rule A
    and the spectral FOREIGN are unchanged.
  - Evidence (7.10.2026): the STEP-0 probes' recorded stamps replayed through the real loop: the
    capture-thread probe's 20 forward steps under 250 ms are 20 sender stalls, 0 zeros (its 2 losses
    of 417/448 ms still restart); the in-loop probe at nice 10 reads 19 stalls, 3 bridges, 5 restarts
    (its own starvation). The live 16-step pattern replayed on the committed clip through the real
    decoder reads MEASUREMENT in every window after the warm-up (was `U U M M M M U M U U M`).
    Calibration unchanged: bar a minimum chain 6, bar b chords/tremolo/melody 1, band noise 3.
  - **Residual: a real 2-frame loss can read as a stall.** A 2-frame loss (42.7 ms) is only 1.3 ms
    over the tolerance, so a follower stamped 1.3 ms early brings it "back". Cut into the real STEP-0
    stamps (fresh-context review), 16.4 % / 37.0 % of 2-frame losses read as a stall (the old
    one-frame rule stitched 8.9 % / 20.3 % the same way), 3-frame losses 0 %. Such a loss gets no
    zeros and its span is not holed, so rule A does not cover it, and no `bridged with` line names
    it. Consequence probe: 2- and 3-frame losses every 4.5 s cut into rec2 / rec3a / rec3b / session
    (1841 windows per run), stamped with the live capture-thread probe's jitter and stalls, through
    the real decoder: 0 FOREIGN, 0 UNKNOWN after the warm-up, minimum chain 4; the pre-look-ahead
    code read 1 FOREIGN (session, 3-frame) and 1 UNKNOWN (rec3b) on the same input.
  - `max_offset_ms` counts a stall's catch-up frame with its offset against the TIMELINE (up to
    the tolerance), while the stalled frames themselves go to `max_stall_ms`: a large stall can
    raise `max_offset_ms` towards 41.3 ms without any jitter.
  - Tests that changed on purpose: a 2-frame hole with a 5 ms late stamp bridges 42.7 ms (was
    47.7); a loop test whose summary boundary fell on a held frame moves it to the 5th frame after
    the hole; a test whose music ended within a few samples of a window boundary got more music
    (exact bridges no longer pad the timeline); the holed-UNKNOWN reason test now uses an in-band
    chord with real losses and pins its 4 holed windows.
  - The limits are pinned to the 100 ns unit with 4800-sample frames (1 000 000 units each); re-held
    groups, a queue drop or a channel change after a held frame, and a frame 300 ms late are pinned
    by scripted runs, and so are the glue's own steps (a follower with no stamp never joins, the
    first frame's known drop reaches resolve_ahead, zeros only before the first held frame, each
    frame taken in once). 22
    mutants (flushes, stamps, limits, the join rules, the re-feed, the glue) all fail a test.
  - A bridge after the look-ahead is the smallest offset, so a follower stamped early shortens it
    by its jitter (a 64 ms loss with followers 8 ms early bridges 56 ms): the later markers sit that
    much early. One marker index is 16.7 ms and the chain allows +-2 (33 ms); live jitter reaches
    p99 18.2 ms (about 1.1 index), max 29.5 ms (about 1.8). The consequence probe above (live jitter
    and stalls, 2- and 3-frame losses) read 0 FOREIGN, 0 UNKNOWN, minimum chain 4.
- **A SILENT window empties the span.** The next non-silent window holds only its own markers, so it
  reads UNKNOWN ("marker span") until the span is full again. Without this a silence→measurement
  start read a short chain and could latch a false FOREIGN.
- **A missing or unloadable shim** = UNKNOWN + exit 1 before the NDI receiver is created, like a
  missing libndi. A decode error on one window = UNKNOWN for that window. The path is made absolute
  before dlopen: a bare name (`QPSK_GUARD_SHIM=libm.so.6`) would make dlopen search the system
  library paths and load a different file than the one checked (review round 1).
- **A shim built from other sources** (sha256 of the shim + the two headers, embedded at build
  time) still loads, with a WARNING asking for a rebuild.
- **A MEASUREMENT without `marker_chain` is refused twice.** After a pull, an old sampler process
  keeps writing spectral-only MEASUREMENT until it restarts.
  - The sampler's own endpoint (`rig_serve_files.program_audio_response`) serves it as UNKNOWN
    with its ages kept. That is the one place every reader sees, restreamer's own reader included
    (review round 1).
  - The camera-box guard also refuses it (exit 2), for an endpoint that still runs the old code.
  - On strih-snv, setup-strih step 16e rebuilds the shim when its sources changed and try-restarts
    the sampler, so a redeploy picks up the new code.
- **Install order matters.** The build renames the new library over the old one, never writes it in
  place: a running sampler keeps its mapped copy (writing a mapped `.so` in place can SIGBUS it).
- **Cost:** ~70 ms of decode per 2 s window (4 s stereo span at 48 kHz) plus the FFT.

## The marker mirror: ONE ssh connection, never a login per pass

One cam2 login writes **11 lines** into cam2's PERSISTENT journal on its USB stick
(`Storage=persistent`, `SystemMaxUse=200M`, measured 6.10.2026). A 10 s scp timer would have
meant ~95 000 lines a day, and a full multi-MB copy every 10 s, over the metered link when the rig
is at a venue. So the mirror is a long-running service holding one
`ssh … exec tail -c +1 -F --pid=$PPID /run/rig-qpsk-markers.csv`:
- **The replay is counted, never guessed.** The remote prints the file size (`stat`, 0 when
  absent) before `tail -c +1`.
  - The replay is complete once that many bytes arrived, or once a second session header arrived
    (the painter restarted mid-replay).
  - Nothing is written before that: not after a stall, not when the connection dies or the service
    stops mid-replay. An idle-gap rule failed review: a 50 ms marker cadence leaves no gap at all.
  - A replay is cut only when no byte arrived for 60 s, or after the larger of 120 s and the
    announced size at 5 kB/s (the size-scaled cap ends the millisecond race of a file replaced
    between `stat` and the tail's open). A fixed 120 s cap re-downloaded the 2.7 MB log forever over
    the 20–65 kB/s venue link (review round 3).
  - A copy equal to, or a prefix of, the served file is not written, so a reconnect with no new
    rows keeps the served file and its age.
  - A new header that follows a half row on the same line (a truncation mid-row) starts the new
    session there.
- **Name following.** `-F` follows the name through a painter restart (`File::create` = truncate +
  a new `# qpsk-params` header, which restarts the copy) and through an EVENT purge + re-creation.
- **No leftover tail.** `--pid=$PPID` (the sshd session) ends the remote tail when the connection
  drops. Checked live: no leftover tail on cam2.
- **Writes.** Only complete rows are kept, written by temp + rename at most every 10 s and only when
  something changed. Live, about 63 bytes/s of new rows.
- **Rig away = no mirroring.** Before each connection the mirror pings cam2. An RTT over 20 ms is
  the rig at a venue behind tailscale over METERED mobile data (~70 ms; dev1 stays at church), so
  nothing is connected or replayed over that link (owner rule: no dev1↔rig transfers during events).
  It is logged once per state change. An unknown RTT still tries ssh. The probe is ICMP, never a
  TCP connect to :22, which would make sshd log a pre-auth line into cam2's stick journal.
  **dev1's ping needs its `cap_net_raw` file capability** (`net.ipv4.ping_group_range = 1 0`), so
  the mirror unit must NOT set `NoNewPrivileges` (it drops the capability: ping exits 2,
  'Operation not permitted'). A ping that cannot run is an `RttProbeError`, logged as `ERROR` once,
  never read as 'cam2 did not answer'. Pinned by a test; review round 4.
- **Reconnects.** A dropped connection logs `ERROR` with ssh's stderr and backs off
  10 → 300 s (back to 10 s after a connection that lived 300 s). The previous file is kept. The
  backoff is waited in 0.5 s slices: `time.sleep` resumes after SIGTERM, so one long sleep held a
  `systemctl stop` past its 90 s timeout. A failed write still stops the ssh process group.
- **Memory.** The copy grows with the painter session (~5 MB a day) in RAM and on tmpfs; cam2 holds
  the same file in its own tmpfs, and a painter restart starts it over. A line over 4096 bytes and
  bytes before the first session header are dropped and logged.
- **The password** goes through `sshpass -e` (`$SSHPASS`), never argv. A oneshot timer cannot hold
  a connection: systemd kills a ControlPersist master with the oneshot's cgroup.

## Traps

- **The NDI receiver is ctypes over `/usr/lib/ndi/libndi.so.6`.** The in-repo `vstack:av/ndi/src/ndi.rs`
  receiver is video-only (a NULL audio frame). Struct layouts come from the vendored SDK headers,
  pinned by a test.
- **The receiver is created BY NAME, audio-only.** It runs with a private, empty
  `NDI_CONFIG_DIR` (mDNS only, enforced in code; an extra-IP finder opens TCP discovery connections
  into senders, `.claude/rules/ndi-discovery.md`). Checked live: it still finds the sender.
- **Away at an event, the sampler finds nothing.** The rig sits behind tailscale, so the verdict is
  UNKNOWN and no audio crosses the mobile link.
- **The sampler writes UNKNOWN at every point it is not sampling:** at start, after 5 s without
  audio, when it cannot load libndi, and when it stops. A sample rate ≤ 0 is dropped (it once
  looped forever), and an NDI error frame sleeps instead of spinning.
- **Logging.** Both services log state changes, never per window or row. Private env files
  `~/.config/camera-box/*.env`, never the global `environment.d`.
- **Read-only on the rig.** Never play a test sound there (only the QPSK marker may sound):
  FOREIGN was verified live on the SongPlayer program sender, which already carries music.
- **Restart the lease server only while `held=false`.** `/rig-lease.json`, `/healthz` and the 404
  are pinned to golden bytes captured from the pre-change server.

## The host: stream-snv since 22.12.2026 (issue 1637), its own endpoint :8891

The sampler runs on stream-snv's E-cores 12-19 at nice 10. It left strih-snv because it made camera frames late
there: A/B, 4 min each, 41 of 49 five-second windows with it, 0 of 49 without it (the strih's own part 61 -> 11 ms).
Making it cheaper on the strih (no page faults, half the cycles) changed nothing: the box has one memory channel and
its OBS cores are full. stream.lan had been rejected on 7.10.2026 only because it ran Windows. strih-snv forwards :8891
(`program-audio-forward.socket`, by hand, temporary) until restreamer issue 475 is live. The history of the
strih-snv time (ROZHODNUTÉ 6039368611) follows; read "strih-snv" there as the box of that time.

The owner rejected dev1 for the sampler (shared, loaded by other projects' CI: "naozaj to musi bezat tu
na dev1?!"). It needs only NDI reach to `STREAM-SNV (stream)` and an HTTP endpoint, so it moves to
strih-snv (16 cores, the E-cores 12-15 nearly idle; stream.lan was rejected: a Windows port of the
shim + numpy next to restreamer's broadcast encoder).
- **Its own read-only endpoint** (`scripts/program_audio_http.py`, served from the sampler process):
  `GET/HEAD /program-audio.json` through `rig_serve_files.program_audio_response` (ages per request,
  foreign-owned / garbage / a chain-less MEASUREMENT = UNKNOWN), 404 while absent, `/healthz`,
  anything else 404, other methods 501. `--http-port` / `PROGRAM_AUDIO_HTTP_PORT` default **8891**
  (0 = none), `--http-bind` / `PROGRAM_AUDIO_HTTP_BIND` default 0.0.0.0, `--serve-dir` /
  `PROGRAM_AUDIO_SERVE_DIR` default `$XDG_RUNTIME_DIR/program-audio-sampler` (the sampler's own
  tmpfs dir, created 0700; never the dev1 lease server's `$RIG_LEASE_SERVE_DIR`). Routine requests
  are not logged.
  - **One response framing for both servers:** `rig_serve_files.ReadOnlyHandler` (GET/HEAD through one
    `_handle`, the query-string strip, `_send`, no Python version in `Server:`), moved verbatim out of
    `rig-lease-server.py`; the lease routes' golden bytes are unchanged.
  - **Bound after the receiver exists, stopped after the final UNKNOWN.** A port in use closes the
    receiver, writes UNKNOWN `sampler cannot serve http on …` and exits 1 (fail loud; systemd restarts).
  - Tests never bind the default port (`--http-port 0`, or a free ephemeral port).
- **The dev1 copy is retired (8.10.2026, design 6054654255).** The consumers read
  `http://10.77.9.202:8891/program-audio.json`: restreamer on main (its PRs 384 and 385) and the
  camera-box guard's `DEFAULT_URL`. So the dev1 `--user` unit file is deleted, the dev1 lease server
  answers its plain 404 for `/program-audio.json` (after its restart on this code: the README's
  post-merge step), and the sampler has no dev1 default left. The dev1 unit was disabled live the
  same day. A rollback to dev1 would revert this slice from its `[red]` commit (`test(#1404): [red]
  the dev1 program-audio path is gone: …`) on: the `[red]` tests, the `[green]` change, the review
  fixes and the docs (the test-retarget commit before it is green either way). It is never a live
  need: the owner ruled the sampler off dev1. Pinned: `test_the_dev1_sampler_unit_is_gone`,
  `test_the_dev1_server_no_longer_serves_program_audio`, `test_the_default_serve_dir_is_the_samplers_own`.
- **The unit** `systemd/program-audio-sampler.strih-snv.service` (a TEMPLATE) is installed as the
  operator's `--user` `program-audio-sampler.service`:
  - `CPUAffinity=` = `strih_program_audio_cpus` (issue 1485), never every CPU and never empty:
    - a box with housekeeping CPUs (`STRIH_HOUSEKEEPING_CPUS` not `none`, strih-snv; issue 1425 design
      7119179275): the OBS mask `/etc/strih-isolated-cpus.conf` (2-15) plus a `Nice=10` line
      (`strih_program_audio_nice`, rendered right under `CPUAffinity=`). The rig NIC IRQs now spread over
      every housekeeping CPU, and the sampler must never share one with the RX softirq again
      (`strih-housekeeping.md`). Read after the deploy: the Dante receive (dstack rx_holes / rebootstraps,
      the 1485 A/V finding below was the sampler at NORMAL priority on CPU 15) and the sampler's own
      `queue_drops` / `sender_stalls`; its start line now carries the positive-nice WARNING by design;
    - a hybrid box: its own `/sys/devices/cpu_atom/cpus`, read the way `strih_lx_lowprio_prefix`
      reads it;
    - no cpu_atom (the AMD strih-snv): the BACKGROUND set, `obs_box_background_cpus` = online minus
      `/etc/strih-isolated-cpus.conf` (the `rig-background.slice` set; strih-snv 0-1), off OBS's cores
      (the issue-1485 reserved Dante CPU it was also kept off is removed, `strih-dante-input.md`);
    - neither derivable (no OBS mask yet): step 16e FAILS by name and item 41 reads `unit=no-cpu-set`.
    - Why: the old rule dropped the line when cpu_atom was absent, so on strih-snv the sampler (with
      the CG receivers + correlation, ~11-20 % CPU) ran on 0-15. On CPU 15 it cost the dstack engine
      a rebootstrap in every 10-15 min window; moved live to 0-1 a 15.5-min window was clean (A/B
      3.11.2026, `strih-dante-input.md`).
    - Otherwise normal priority (no Nice/CPUWeight: never ahead of OBS). The "nice 10 costs it audio"
      finding below was measured on dev1, whose CPUs other projects' CI loaded; on the mostly idle OBS
      mask nice 10 only makes it yield to OBS.
  - `ExecCondition=/usr/bin/test -e %h/.config/camera-box/program-audio-sampler.test-mode`: an OPT-IN
    TEST marker (review round 3). Without it every start is skipped, so the sampler is DOWN by default:
    a fresh provisioning, and a reboot during a production (strih-snv lingers the user manager,
    `Linger=yes`), never start it. An opt-out EVENT marker would not exist before the first
    `rig-mode.sh event` with this code. strih-snv's `/usr/bin/test` is uutils; its exit 1 on a missing
    file was read live (systemd 259 there).
  - `ExecStart` runs the installed checkout-layout copy `/usr/local/lib/camera-box/scripts/…`;
    `WantedBy=default.target` (no X needed; a reboot in TEST mode brings it back).
  - No `After=network-online.target`: a user manager cannot see system targets (review round 4); the
    receiver waits for the source itself.
  - libndi: `/usr/local/lib/libndi.so.6` (strih-snv's NDI 6.3.2 runtime) is a lookup candidate.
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
