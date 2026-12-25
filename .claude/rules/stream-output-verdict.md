---
paths:
  - "scripts/stream_output_verdict.py"
  - "scripts/bundle_state_output.py"
  - "scripts/bundle_state_status.py"
  - "scripts/bundle_state_watch.py"
  - "scripts/bundle-state-server.py"
  - "scripts/lib/event-stream-output-facet.sh"
  - "scripts/event_assert.py"
  - "tests/python/test_stream_output_verdict_1575.py"
  - "tests/python/test_bundle_state_output_1575.py"
  - "tests/python/test_bundle_state_status_1600.py"
  - "tests/python/test_event_stream_output_1575.py"
---

# The live stream-output zero-loss verdict (issue 1575)

Owner, 6.12.2026: on 5.12 the stream output stuttered ~18 min (render `lagged` 1831 frames, `JXS PGM src`
relocked 174x and dropped 1920, the GPU capped at 780 MHz) while every check read the input side clean.
"Clean" was claimed from inputs. The rule since: **never report the stream (or an event) clean without
this verdict, and an end-to-end claim needs `scope: end_to_end`** (a box that streams nothing reads
`box_only`).

## Pieces

- `scripts/stream_output_verdict.py` -- PURE grading (`grade(payload)`), the CLI `check --url` /
  `grade PATH`. Exit 0 PASS, 1 FAIL, 2 UNKNOWN (and 2 for a box_only PASS under
  `--require-end-to-end`). A 404 (no window served = no live counter) is `FAIL`, exit 1 (issue 1553).
- `scripts/bundle_state_output.py` -- `OutputCollector`, a thread inside the `:8899` bundle-state server,
  served at `/stream-output.json` (the window + the server's own verdict). Every 10 s: the NEW lines of
  the newest OBS log (`bundle_state_video.LogCursor`, first read = the last 1 MiB), on the stream role
  the restreamer's local `127.0.0.1:8910/api/v1/status` and the stream monitor's state file
  (`%t/strih-stream-monitor.json`, its `vlc_stats`), and every 30 s one niced, 5 s-bounded `nvidia-smi`.
  Window 300 s in memory. The slow reads run outside the collector lock, so a request never waits on
  them. It reports its own cost (`collector.sample_ms_max`).
- `scripts/lib/event-stream-output-facet.sh` -- dev1 side: one HTTP GET per box, graded by the same CLI.
  `event_stream_output_json` feeds event_assert item `stream_output` (rig-mode.sh EVENT); the
  `event_stream_output_gate` is the E2E `[0/8]` preflight after the netcfg gate. It re-reads every 20 s
  while a box is UNKNOWN (a window still filling after an OBS / server restart), at most 240 s; a FAIL is
  final at once. The EVENT contract reads once (an event morning is long after any start).
- Consumers read the SNV strih + stream pair only today (rig-mode / E2E IPs); the collector itself runs
  on every OBS box of both venues. Grading the PP boxes and imag is an open line on issue 1575.

## Stages (FAIL on any lost/late frame or audio hole inside the window)

- render: any `program-render-audit` window with `lagged` > 0, fps under target - 0.5, or avg frame time
  over the frame budget.
- gpu: ANY active throttle reason (`sw_power_cap`, thermal, `hw_slowdown`, power brake) at ANY load --
  stricter than the issue-1569 "under load" wording on purpose: an OBS box GPU capped while idle is
  capped the moment the load comes; or, under load (util >= 10 %), a graphics clock below half of the GPU's
  own max (issue 1569, 7.12.2026: the P-state label is not graded). An unread nvidia-smi, or no max clock
  under load, = unknown.
- audio: `audio-telemetry #800 mix` `mixed_late` rising.
- program_input (stream role): `JXS PGM src` / `NDI 2ME PGM` -- an input whose `received` rises is
  active; relocks / underruns / dropped_due / late_holds / backward_regime_ticks rising, a counter
  restart, or JPEG XS lost_slices / concealed / undecodable in a window. No active input = unknown.
  Other inputs (the 60->30 backup camera drops by design) are never kept.
- restreamer (stream role): `ingest_gaps` arrival_gaps / source_ts_jumps / dropped_frames rising, or a
  publisher reconnect. A publisher that stopped inside the window = unknown (a deliberate stop or a loss,
  never a pass); never connected in the window = idle.
- vlc (stream role): lostpictures / lostabuffers / demuxcorrupted / demuxdiscontinuity rising between two
  `playing` reads of the same VLC start, or VLC leaving `playing` / restarting while restreamer read the
  stream published for the whole window. Not playing = idle.

- ndi_output (every box): OBS's `genlock-ndi-output audit` lines; `dropped` (offered and never sent) rising
  = fault. Received but quiet for 30 s, or offered no frames = unknown. No receiver or no output = idle.
- encoders (every box): `skipped=` of the `program-render-audit` line (obs v0.4.107, obs#188) = rendered frames
  that never reached an encoder, so the stream or the recording lacks them. A sender that blocks shows here too. An OBS
  without the count = unknown. The E2E still judges the recorded file.
- network (every box): the card of the default route, read once per 10 s pass. A new `ifindex` = it left the bus and
  came back (the USB card of stream-snv, 17.12.2026: ~10 s without picture, and every reach check passed again), a risen
  `carrier_changes` = the link was lost. Two drops within one pass read as one. No Linux routes = n/a.

Verdict: any fault = FAIL; else any unknown, or a window covering < 120 s = UNKNOWN; else PASS. The
first 60 s after an OBS start are not counted (`OBS_START_SETTLE_S`, owner 1.12.2026).

## The contract status `GET :8899/api/status` (issue 1600)

The OBS of the box under dcontroller's rig-service contract v2 (`app: "obs"`, the contract's fields only).
`scripts/bundle_state_status.py` `ObsStatus` is fed by the collector's pass with the lines it already read and
publishes one fact dict; the request judges it from memory, without a lock. Never add a read, a gather or an
OBS-WebSocket call for it: dcontroller reads every 2 s (an answered read is not logged, a health change is).

| Seen | state / health |
|---|---|
| `==== Shutting down` in the newest log (closed on purpose) | off / ok |
| the log silent > 30 s without it: seen live by this server / not | on / bad, warn |
| no readable log, no pass yet, the last pass > 45 s ago ("je starý") | warn at least |
| the first 60 s of an OBS run | warn |
| no `program-render-audit` for > 30 s, or under half of the target fps | bad |
| lagged frames, low fps or frame over budget in the last 60 s; no render line ever | warn |
| a JPEG XS input with 0 frames: it delivered in this OBS run / it never did | bad / warn |
| loss in the last 60 s, under 27 fps, or no window line for > 20 s | warn |
| no JPEG XS input at all on a stream box, or on a strih whose venue has cameras | warn |
| issue 1642 (`bundle_state_watch.py`, the limits are the watchdogs' `*_decision.py`): the lock lost for 60 s | bad (UNLOCKED) / warn |
| a sound source > 5 s behind, the mixer standing or off its rate / over 30 late blocks a minute | bad / warn |
| a relock storm in the last 10 min, a sound-to-picture step (stream), a multiview under its floor for a minute | warn |
| while OBS publishes to restreamer: the program digitally silent for 60 s / its sampler stopped or receiving nothing, a test burn in the picture | bad / warn |
| in EVENT mode the program's sound is NOT watched: `rig-mode.sh event` stops the sampler and removes its marker | nothing said |
| the network card dropped in the last 10 min / is not there | warn / bad |
| OBS's open files at the ceiling / growing on 3 reads in a row (one read per 5 min) | bad / warn |

- **On/off (issue 1561, camera-box 1.8.37):** `PUT :8899/api/state` goes unchanged to obs-rig (the pinned obs release's
  switch, user unit `obs-rig.service`, loopback :8897); `scripts/bundle_state_switch.py` polls it once per pass. A box
  without `--obs-rig` (imag, Windows) reports `switchable: false`. Switched off and not running = off / ok; switched
  off but running = bad; on but closed = warn, bad when its unit failed; obs-rig silent = warn. Facts read before a change are never judged against it.
- **Settings (issue 1644, obs v0.4.101):** `GET`/`PUT :8899/api/config` and `GET /api/schema` pass to obs-rig byte for
  byte (`ETag`, `If-Match`, `Authorization`). The launch seeders and verify-strih read their manifest through `obs-rig seeded`
  (`obs_rig_seed.seeded_text`), so a saved value outlives an OBS restart; a failing obs-rig = the plain seed + WARN.
  `--enforce-mapping` still restores the box facts. An input on its own box camera while a saved value moved it is healed
  to the saved value (a crash that lost the collection reads the same as a pick).
- `strih-obs.service.d/20-obs-rig.conf` (`ExecCondition`): only obs-rig's "off" (exit 1) holds OBS back. A missing or
  broken obs-rig lets it start. An OBS that "does not start" with no error: read `:8899/api/status` `state` first.
- OBS up is judged by its log, not its process. Log liveness = the file's mtime (in-log times carry no date).
- "Delivered" also comes from the cumulative `genlock-fifo audit` `received=`, so a server restart does not forget it.
- A camera outside the venue's node list (`bundle_state_video_nodes`) is not judged, by input name or by `camera=`.
- The program leaving a strih is judged on the stream box's input. A strih closed on purpose therefore reads bad on
  the stream box while its OBS still runs.
- `machine` comes only from `/etc/mediabox/machine.json` (null without it; the machine service grades that file).
- A camera box's own status belongs to camera-box's `:8896` (vstack repo), never to `mediabox-status`.
- The other `/api/...` paths answer 404 without the record-directory lookup (that one calls OBS-WebSocket).

## Gotchas

- The cumulative counters (`relocks=2` since the OBS start) are graded as RISES inside the window,
  never as absolute values; a value going DOWN is a restart (fault on an input, a new session for
  mixed_late).
- OBS log lines carry only HH:MM:SS: each row is dated to the day nearest the sampling wall clock, so a
  tail-started cursor across midnight lands right.
- A new OBS log = a new run: the input dicts are CLEARED (not their deques emptied), or a gone input
  stays as an empty key.
- PASSIVE by construction (pinned by tests): no ssh, no OBS-WebSocket, nothing written to OBS.
- A server tree not redeployed answers 404: that is a FAIL in the E2E gate and the EVENT contract alike,
  final at once (issue 1553, owner 8.12.2026: a feature counts only with its live counter present). The
  issue-1575 rollout opt-in (`--absent-ok` / ABSENT NOTE) is retired; both SNV boxes serve the route.
