---
paths:
  - "scripts/audio_mixer_decision.py"
  - "tests/python/test_audio_mixer_*_1381.py"
  - "tests/python/test_audio_mixer_*_1385.py"
  - "tests/fixtures/audio_mixer_1381/**"
  - "tests/python/test_audio_mix_late_1460.py"
---

> **No pager on dev1 any more (issue 1642, 28.12.2026):** the timer `audio-mixer-alert-watchdog` is removed and its script is gone too.
> The box's own status `:8899/api/status` says the fault (`scripts/bundle_state_watch.py`) and dcontroller raises the alarm
> `obs:<box>`. What follows about passes, confirms and pages is history; the log lines, parsers and limits are in use.

# dev1 audio-mixer / VBAN-loss alert watchdog (issue 1381)

On 27.9.2026 the resolume cg OBS audio mixer left real time from 06:00 local and both obs-vban
outputs to FOH lost audio for over an hour. Nothing paged; FOH heard it at 06:56. Both signals were
in the OBS log. This watchdog pages on them. Same dev1 family as render-freeze (issue 1320) and
audio-lag (issue 1226): box facets on `:8899`, a pure python decision, a bash orchestrator reusing
`obs-watchdog-decision.sh`.

**Since 5.10.2026 the cg OBS sends NO VBAN** (owner directive, songplayer issue 221: cg OBS is only
the NDI input "OBS manual" into SongPlayer; FOH plays SongPlayer's own VBAN). Its two VBAN Lua
scripts are loaded with `lua_autostart=false`, so no `obs-vban pacing:` line and no `vban_pacer_*`
facet exist on resolume, and the VBAN arm reads UNKNOWN there by design ("no VBAN output on this box
-- holding, no page"). The MIXER arm still watches the cg OBS. The VBAN arm comes back by itself
if a box sends VBAN again.

## The signals

| Facet group (gather) | Log line | Arm | Pages |
|---|---|---|---|
| `audio_mixer_ticks` / `_ticks_over` / `_tick_ms` / `_window_ms` / `_age_s` + `obs_log_head_age_s` | `audio-stall #1367: ... ticks=N ticks_over=M tick_ms=21.3` (obs-audio.c, one per dump) | MIXER | BEHIND: `abs(ticks - 2812.5) > 5`; OVERLOADED: `ticks_over > 30`; STALLED: dump age > 180 s AND log head age <= 60 s (issue 1385) |
| `vban_pacer_loss_events` / `_loss_ms` / `_loss_dest` / `vban_pacer_age_s` | `[obs-vban] obs-vban pacing: ...` (every 10 s per output) | VBAN | VBAN_LOSS: any loss counter moved in the window |
| `audio_buffering_ms` / `_start_ms` / `_source` / `_age_s` | `audio-telemetry #800: total_buffering=N ms` (every 60 s) + the reset block's `buffering type:` line (obs.c) / the genlock floor line before issue 1425 / `ABOVE the floor` lines (obs-audio.c) | BUFFERING | RAISED: at least one mixer tick above the session start (issue 1381, the section below) |
| `audio_mix_mixed_late` / `_frozen` / `_age_s` | `audio-telemetry #800 mix: frozen=F mixed_late=N` (every 60 s, cumulative since the audio reset) | MIX-LATE | LATE: N rose since the count the watchdog stored; after a lower N (a new audio session) the stored count is 0 (issue 1460, the section below) |

Both are parsed from the TAIL of the #1222 bounded read, in the server's one `obs_log_parse`
tuple (appended at the END; the unpack is order-sensitive). Omit-when-empty: a box with no dump yet
or no VBAN output reads UNKNOWN, never a fake 0.

## The mixer count is graded AS DUMPED — never rescaled by the log interval

The dump is written by the first audio callback past 60 s on the audio thread's own disciplined
clock (`t800_now`), then its counters reset. So `ticks` IS the per-minute rate (1024 frames at
48 kHz = 2812.5 real time; the expected rate comes from `tick_ms`, so a 44.1 kHz box is graded on
its own rate and an unknown tick length is UNKNOWN).

- **Do NOT divide by the interval between two log lines.** Those timestamps are the wall clock, and
  dantesync steps it: the real 27.9 control log reads 03:59:13.844 → 04:00:14.037 (60.193 s) at the
  02:00 UTC nightly date step while ticks=2813. Rescaling read 2804/min, a false BEHIND in a clean
  window (the replay caught it; commit 3b7dd91fd corrected the test). `audio_mixer_window_ms` stays
  a facet for the log line only.
- **A normal OBS start never pages.** The first dump after start is partial (`ticks=1`,
  `tick_gap_max_ms=0.0`), so the facet needs TWO dumps in the tail. One dump → absent → UNKNOWN.
- A genuine stall still moves the count: a stall across the dump boundary reads short in one window
  and a surplus in the next, both BEHIND. A surplus IS the mixer catching up (27.9: 3857 at 08:00).
- **A stopped audio thread pages STALLED (issue 1385); without proof OBS is still logging it stays
  STALE, log-only.** See the next section.

## STALLED = the dump is old AND the log head is live NOW (issue 1385)

A stopped audio thread stops dumping while the rest of OBS keeps logging. On a box without an
obs-vban output (stream, strih-snv) nothing else in this watchdog sees it, so STALLED pages it
through the same arm as BEHIND (2-pass confirm, `watchdog_notify_key "audio-mixer-<box>"`, the
arm + box throttle signature).

- **The dump age alone is not enough.** `audio_mixer_age_s` is measured behind the LOG HEAD, like
  every `*_age_s` facet on `:8899`. When OBS dies or hangs the log stops, and the ages freeze at
  whatever they were, so a stale dump on a dead OBS would page forever. obs-liveness /
  bundle-state own a dead OBS; this watchdog must not double-page it.
- **The proof is `obs_log_head_age_s`** (`bundle_state_gather.obs_log_head_age_s_from_log`): the
  box's own local wall clock minus the newest timestamped line of the tail. OBS stamps every line
  with its local `HH:MM:SS.mmm`, and the gather runs on the same box, so it is one clock; the server
  reads it right AFTER the log (`local_seconds_of_day`). A genlock OBS logs every ~5 s
  (program-render-audit), so a live log head is a few seconds old. STALLED needs <= 60 s
  (`AUDIO_MIXER_LOG_LIVE_S`).
- **Facets that looked like proof but are not** (read live on 28.9, read-only):
  `program_render_lagged_age_s` is the age of the WORST `lagged` window in the tail, not recency —
  772 s on strih-snv and 1287 s on resolume, both healthy. `ndi_input_latency` (the one OBS-WS fact)
  is absent on resolume, `obs_process_count` is Windows-only. Neither says the log advances.
- **Date-less log, and why STALE RESETS the mixer confirm.** "Now" is read after the log, so a
  head AHEAD of it can only be a wall-clock step back: up to 10 s (`LOG_HEAD_CLOCK_SLACK_S`) it reads
  0, further ahead it is a previous day's line (+24 h, not live). A log dead for a whole number of
  days still reads live for about 70 s once a day, so at most ONE pass a day reads STALLED (on
  roughly a quarter of the days, as the timer phase drifts). The 2-pass confirm alone does NOT stop
  that: the fleet rule holds a confirm across SKIP / UNKNOWN / STALE, so two such days, however far
  apart, confirmed a page on a dead OBS (review round 1, reproduced through the real bash dry-run).
  So the mixer arm's STALE resets its confirm (`reset_arm_confirm`; the alert state is left alone),
  while SKIP / UNKNOWN still hold. Pinned by the 3-day frozen-log replay (one false-live pass every
  day, python model + the real bash) and the STALLED -> STALE -> STALLED dry-run. Keep slack +
  `LOG_LIVE_S` below the 300 s timer period.
- **A frozen log never grades its old counts.** When the log head is more than `LOG_FROZEN_S`
  (180 s) old -- wider than the 60 s live bound, so a quiet but live log still grades -- the mixer
  reads STALE even when its last dump is fresh behind that head. Before this, a dead OBS whose last
  dump graded BEHIND paged every hour for as long as it stayed dead. With the facet absent (an older
  gather) grading is unchanged. The bound is FIXED, not `AUDIO_MIXER_STALE_AFTER_S`: slack 10 s +
  180 s stays below the 300 s pass, so a date-less log dead for days grades its last counts on one
  pass a day at most (review round 2: an override past ~290 s would have let two passes page).
- **Stated residual:** a hung OBS whose last dump was healthy now reads STALE, not HEALTHY, so the
  hang no longer clears the arm's throttle; a restarted OBS that goes straight to BEHIND waits up to
  the 12-pass throttle. UNKNOWN (a fresh start) already behaved this way.

## The whole mixer arm rests on one clock premise -- guarded (issue 1385 review round 2)

STALLED, the frozen-log STALE and therefore BEHIND / OVERLOADED all read `obs_log_head_age_s`,
which assumes OBS's log stamps (`localtime` in `frontend/obs-main.cpp` `CurrentTimeString`) and
the gather's `time.localtime()` share ONE time zone. Two processes on one box share the system zone
unless one of them carries its own `TZ` (the Windows `BundleStateServer` task's environment is not
in the repo). If they disagree, a LIVE log reads about k x 3600 s old on every pass, every mixer
verdict reads STALE and resets the confirm: the arm is blind, silently.

- **The guard (`classify_log_clock`, pure):** a frozen log's head ages WITH the wall clock between
  two passes; a live log reads young. A head that reads older than `LOG_FROZEN_S` on both passes yet
  aged less than half the pass gap is a log that ADVANCES with its stamps off the gather clock ->
  MISMATCH. The zone offset cancels in the difference, so any offset is caught. A frozen log's daily
  date wrap (a huge negative change) is OK; passes closer than 60 s or further than 600 s apart are
  UNKNOWN. The orchestrator keeps the previous head age + pass epoch per box in its state file
  (`AUDIO_MIXER_NOW_EPOCH` is the test seam for the pass time).
- **The observer effect (review round 3).** Every `:8899` request opens a local OBS WebSocket
  connection AFTER the log read (`gather_ndi_inputs`), and obs-websocket logs it at INFO. So a hung
  OBS whose render and audio threads are stuck but whose WebSocket thread runs reads about one pass
  gap old on every pass -- the same "advances yet reads old" shape as a zone offset. MISMATCH
  therefore also needs both heads within a minute of a whole quarter hour (zone offsets are whole
  quarter hours, 86400 is one too), and the gap bound is 600 s, so a self-written head (at most one
  gap old) can never sit near 900 s. Such a hang reads STALE and is obs-liveness territory.
- **Accepted double page:** the same connect lines can also MAKE the STALLED proof. When another
  `:8899` consumer fetched a few seconds before this pass, a hung OBS with a live WebSocket thread
  reads live and pages STALLED while obs-liveness pages the hang. The audio really is silent, so
  the page is true; two effects of one fault, as with BEHIND + VBAN_LOSS.
- **MISMATCH pages ONCE** after the 2-pass confirm, `⚠️` with a STABLE key
  `audio-mixer-clock-<box>` (a config fault, not an on-air one, so no time-bucketed re-ping); OK
  clears it with a machine-channel RECOVERY line; UNKNOWN holds.
- **Hard acceptance before the timer is enabled:** after the supervisor redeploys the gather, read
  `obs_log_head_age_s` on strih-snv, stream and resolume (`curl -s http://<box>:8899/bundle-state.json`):
  it must read 0-15 s on each. A reading near a whole number of hours is the zone mismatch -- fix the
  service's environment before enabling the timer, never raise `LOG_LIVE_S` / `LOG_FROZEN_S`.
- **STALLED is decided FIRST, from the age alone.** A stale dump's counts describe a minute long
  gone, so the old counts are not graded (a stale BEHIND dump reads STALLED). A tick length of an
  unknown sample rate does not hide it either.
- **A long session keeps paging.** A 5 MB tail spans about 33-60 min on these boxes (~5-9 MB/h), so
  a thread dead longer than that would lose its last dumps from the tail and decay to UNKNOWN,
  ending the time-bucketed re-ping. For a bounded read whose HEAD slice holds a dump (this build
  dumps), a tail with fewer than two dumps reports only `audio_mixer_age_s`: the newest tail dump's
  age, or the whole tail span when none is left (a lower bound, so the page says "aspoň N s"). A
  whole-file log (a normal start) and a build without the probe (no dump anywhere) stay absent.
- **One throttle for the whole mixer arm (a stated choice).** STALLED shares the `audio-mixer:<box>`
  throttle signature with BEHIND / OVERLOADED, as the design says: a mixer that goes BEHIND and then
  stops is one incident, so the escalation to silence can wait up to the 12-pass throttle (the owner
  already has the BEHIND page for that box). A per-verdict signature would re-page on every
  BEHIND <-> STALLED flip of a flapping thread.
- **On resolume a stopped thread pages twice, through two arms (accepted).** Its VBAN pacer keeps
  logging, so the pacer's underflows page VBAN_LOSS while STALLED pages the mixer arm. Same accepted
  shape as BEHIND + VBAN_LOSS in issue 1381: two different effects of one fault, both on air.
- **A normal OBS start never stalls.** Fewer than two dumps in a whole-file log = the whole facet
  absent = UNKNOWN. An audio thread that dies before its second dump in a fresh log is therefore
  not paged here (a stated residual: the start dump count is absent at a normal start too, so no
  facet tells the two apart).
- **The gather must be redeployed** to strih-snv, stream and resolume (the bundle-state server tree,
  every file in `scripts/lib/bundle-state-files.txt` since issue 1386, same steps as issue 1381's
  facets). Until then `obs_log_head_age_s` is absent and the
  verdict stays STALE, log-only — never a false page.

### Why audio-lag keeps its STALE log-only

`scripts/audio_lag_decision.py` gets the same payload, so the new facet is available to it, but it
must not page a stopped thread too:

- The `audio-telemetry #800 '<src>'` lines print only for a source with an audio timeline or
  buffered audio (`obs-audio.c`, `if (tsrc->audio_ts || tsrc->audio_input_buf[0].size)`). Every
  source going idle stops them with a HEALTHY audio thread, so their staleness is not proof of a
  stopped thread.
- When the thread does stop, the `#800` lines and the `audio-stall #1367` dump stop TOGETHER — they
  are written by the same 60 s block of `audio_callback`. A second pager on it would double-page
  one fault. This watchdog's STALLED is the one pager for a stopped audio thread.

## BUFFERING = the mix buffering ratcheted above its session start (issue 1381, design 6201780920)

On 15.10.2026 a 432 ms stall of the stream-snv audio callback made libobs add 85 ms of mix
buffering (85 -> 170 ms, `ABOVE the floor ... (source: pre-fotky video)`), and the whole stream
output stayed 85 ms later until the OBS restart at 21:28. The MIXER arm read HEALTHY on every pass:
it grades only the newest 60 s dump, and a stall that catches up leaves the tick counts near
nominal. The lasting, audible effect is the buffering, so this third arm pages it.

- **Gather** (`audio_buffering_from_log`, `bundle_state_audio.py`, the shared `tail=`):
  - `audio_buffering_ms` = the newest `#800` `total_buffering=` in the tail that comes AFTER the
    tail's newest SESSION MARKER (a floor line, or since issue 1425 slice 3 the reset block's
    `buffering type:  dynamically increasing from 0 ms (genlock floor, issue 1425)` line): a total
    logged before it, or the session's first line before the first tick, is not the current
    buffering; none = the whole facet absent -> UNKNOWN;
  - `audio_buffering_start_ms` (`_session_start_ms`) = for the NEWEST session marker, in the tail or
    else the head slice (both print in a session's first minute, so a long session keeps them in the
    head; an audio reset prints new ones): a floor line's value (an issue-1367 build), or for a
    floorless build the first `#800` total at least `AUDIO_BUFFERING_SETTLE_S` (30 s) after the
    `buffering type:` line, zero included: by then the launch's own startup race is done,
    so the launch draw is the start and a later raise reads RAISED. A session younger than that
    reports no start (UNKNOWN). With no marker at all, only a WHOLE-FILE read falls back to its first
    NON-ZERO `#800` total; a bounded read reports no start, because its tail's first total can be an
    old raise (review round 1). **The first `#800` line of a session can read
    `total_buffering=0 ms (ticks=0/45)`** (printed before the first tick), so it is never a start
    value; `tests/python/test_audio_buffering_start_1425.py` pins the floorless shapes;
  - `audio_buffering_source` = the newest `ABOVE the floor ... (source: <name>)` line in the bounded
    read (the source ends the line since issue 1425 slice 3; the parser takes the old `; ASRC level
    band` tail too). **The `#800` `buffering_source=` reads `-` on every live line, also after a raise**, so it
    is only a fallback when it names something. A raise whose ABOVE line left both slices of a long
    session has no source: the page says so, never a guess;
  - `audio_buffering_age_s` = the newest `#800` line's age behind the log head.
- **Decision** (`classify_buffering`): RAISED when the raise is at least one mixer tick, counted in
  WHOLE ticks (`round(delta / tick) >= 1`). libobs truncates the totals to whole ms (4 ticks = 85,
  5 ticks = 106), so a one-tick raise reads 21 ms, under the 21.3 ms tick: a plain `delta >= tick`
  would miss it. The tick comes from the mixer facet's `audio_mixer_tick_ms` when it is a known
  sample rate, else the shortest known tick (`buffering_tick_ms`, derived from
  `AUDIO_OUTPUT_FRAMES` and the rates, never a literal). STALE when the `#800` line is older than
  `AUDIO_MIXER_STALE_AFTER_S` or the log head is frozen (> 180 s, the mixer arm's bound); a lower
  value than the start (an audio reset) is HEALTHY.
- **Watchdog:** the third arm, state prefix and key base `audio-buffering`: 2-pass confirm, the
  arm + box throttle, `watchdog_notify_key "audio-buffering-<box>"` (production-critical, on air
  until a restart), STALE resets the confirm (the date-less-log rule above), HEALTHY = one
  machine-channel RECOVERY line. The ratchet only ends with an OBS restart, so the recovery IS that
  restart. The page says the OBS output audio is now N ms later until an OBS restart and names the
  source (or that its line left the log tail).
- **resolume:** a media / `NDI test` start ON PROGRAM can still grow the cg OBS buffering
  (`genlock-audio-buffering-floor.md`; the mix guard stops only hidden and late-entering sources),
  and the arm would page it: the delay is real on the cg output until a restart. Read-only on
  15.10.2026 (review round 1): the six resolume OBS sessions since 7.10 (incl. the 141 MB 8.10 event
  day) each carry exactly one floor line (14.10: line 79, deep in the 2 MB head), no
  `ABOVE the floor` line, and a newest `#800` of 85 ms, so the arm would not have paged resolume
  once. If such a page ever turns out to be a legitimate media start, the fix is an
  `audio-buffering` obs-fleet facet without resolume, not a change to the decision.
- **Deploy:** the facet is new on the `:8899` gather, so the bundle-state server tree must be
  redeployed on stream-snv, strih-snv and resolume (supervisor step, every file of
  `scripts/lib/bundle-state-files.txt`). Until then the facet is absent and the arm reads UNKNOWN.
- Test: `tests/python/test_audio_mixer_buffering_1381.py` -- the parser over the real 15.10 lines
  (the `#800` line rendered from the C format string), the truth table, and the real bash watchdog
  through `AUDIO_MIXER_FETCH_CMD` (RAISED twice -> one page, HEALTHY -> one RECOVERY line, the
  time-bucketed key read from a fake notify).

## MIX-LATE = the mix-wide MIXED_LATE count rose since the last pass (issue 1460, design 6480263478)

libobs logs `audio-telemetry #800 mix: frozen=<0|1> mixed_late=<N>` once a minute (obs-audio.c, the
`#800` block). N is cumulative since the audio reset: every rise is a mix member that fell behind the
frozen mix window and was re-anchored (`MIXED_LATE`, an audible hole; `genlock-audio-buffering-floor.md`).
Before this arm only the E2E (`program_audio_continuity.py`) and verify item 48 read it.

- **Gather** (`audio_mix_late_from_log`, `bundle_state_audio.py`, the shared `tail=`): the newest
  `#800 mix:` line in the tail -> `audio_mix_mixed_late` / `audio_mix_frozen` / `audio_mix_age_s`
  (age behind the log head). Omit-when-empty; "0" is a reading. The server maps the tuple through
  `bsg.AUDIO_MIX_LATE_KEYS` on ONE line of `_audio_log_facets` (the server's line count unchanged).
- **Decision** (`classify_mix_late(now, prev, age_s, reachable, stale_s)`): SKIP unreachable;
  UNKNOWN no line; STALE line older than the mixer arm's stale bound (180 s); BASELINE no stored
  count, or a LOWER one (a new audio session zeroed it); LATE now > prev; HEALTHY now == prev.
  `analyze` takes `prev_mix_late` (CLI `--prev-mix-late`) and prints `mix_late_verdict` / `mix_late` /
  `mix_late_prev` / `mix_frozen` / `mix_late_age_s`.
- **Watchdog** (`handle_mix_late`): state key `<box>_mix_late_prev`, prefix `audio-mix-late`, key base
  `audio-mixer-mixlate` (`watchdog_notify_key`, production-critical). A rise is a ONE-PASS edge, and
  a HEALTHY pass resets the 2-pass confirm, so on a LATE pass the stored count KEEPS its pre-rise
  value until the confirm has paged: the second pass still reads LATE and one real event pages (ticket
  comment 6480298631). HEALTHY / a first BASELINE / a confirmed page store the current count; SKIP /
  UNKNOWN / STALE leave it (STALE also resets the confirm, the date-less-log rule above).
- **A lower count = a new audio session (review round 1).** Its count started at 0 at the reset, so
  every one of its events is a hole nobody was paged about: the watchdog stores 0 (not the new count)
  and leaves the confirm as it is, so the next pass reads LATE against 0 and pages. A count that
  reset to exactly 0 reads HEALTHY next. Stated residuals (review round 2): a rise seen only before
  the reset is not paged when the new session is clean; a storm that survives an OBS restart while the arm is
  throttled stays one incident (up to the 12-pass window).
- **Session identity (the review residual, closed in the issue-1460 follow-up):** `audio_mix_session`
  (the stamp of the newest audio-reset `buffering type:` line) is stored per box; a changed one grades
  the new session from 0 even when its count is equal or higher, and `handle_arm` returns whether it
  acted (the arm no longer reads its confirm key). Details: `.claude/rules/program-audio-rx-watchdog.md`.
- **Paging cadence.** A count that rises on CONSECUTIVE passes is one incident under the arm + box
  throttle (12 passes). The first UNCHANGED pass after a page is HEALTHY: one machine-channel
  RECOVERY line and the throttle cleared, so the next separate rise pages again (two passes later,
  a fresh time-bucketed key). Every separate MIXED_LATE episode is a real audible hole, so that is
  intended.
- **Deploy:** a new `:8899` facet -> redeploy the bundle-state server tree on every audio-mixer box
  (every file of `scripts/lib/bundle-state-files.txt`). Until then the arm reads UNKNOWN, never a page.
- **Test:** `tests/python/test_audio_mix_late_1460.py` (the parser over lines rendered from the C
  format string, the truth table, and the real bash watchdog through `AUDIO_MIXER_FETCH_CMD`:
  BASELINE -> LATE held -> page once -> HEALTHY recovery, a lower count re-baselines, STALE resets the
  confirm, the time-bucketed key read from a fake notify). The issue-1386 goldens carry it: two
  `#800 mix:` lines in `all_families.txt`; the served JSON gained only the three keys. One golden value
  moved for an input reason: `bounded:concat`'s age-only `audio_mixer_age_s` 646 -> 645, the tail cut
  shifted by the two inserted lines (the age is the whole tail span there).

## VBAN loss = counter increase inside a 660 s window, per destination

The pacer counters are cumulative since the output thread started, so the gather reports how much
they grew over the last `VBAN_LOSS_WINDOW_S` (660 s = two 5-min passes plus timer slack; one burst
survives the 2-pass confirm, the render-freeze freshness shape). Stateless on the box.

- **Loss counters.** Shipped issue-1372 line: `underflows` + `overflows` + `trims` (each is audio
  gone: a ≥ 64 ms wire gap or dropped samples). Fixed-timeline line (the pacer lane, adds `dest=`):
  `discontinuities` + `repays` + `resyncs` as events, `silence_ms` + `discarded_ms` as `loss_ms`.
  **`late_sends` is NOT a loss** — late but complete audio, and it climbs ~200/s after an in-grace
  buffering hole (the pacer rule's known consequence). Counting it would page every growth step of
  resolume's legitimate 85 → 362 ms buffering.
- **A `dest=` line (the fixed-timeline pacer) is keyed on destination + stream**
  (`10.77.7.106:6980/cg`): a VBAN receiver port takes many streams, so a destination alone is not
  a sender (review round 3: two clean senders to one port read 160 events). The key is presumed
  one sender: its loss is the plain delta against its previous line, counted from the key's
  second line, and a counter that went down is a sender restart whose new counts (the thread
  starts at 0) are losses since the restart. The premise is CHECKED: two lines of the key
  closer than `VBAN_MULTI_SENDER_GAP_S` (8 s; one sender logs every >= 10 s) mean several
  senders share it (e.g. fohabl.lan and lv1.lan resolving to one PC at a venue; resolume sends
  both outputs as stream `cg`), and the key's lines are replayed through the tuple method below.
  Never an over-count; the old thread's last counts before a restart may be missed.
- **The shipped line has no destination and the two resolume outputs print identical-looking lines,
  so an output's identity cannot be recovered from it.** A first cut split them into per-output
  tracks by monotone continuation; review round 1 showed it false-paging on a clean log (outputs
  whose logging phases are 5-10 s apart, or a common pause > 25 s: the second output's first line
  continued the first output's track and their counter gap read as 65-130 events). The legacy key
  now works on NEW COUNTER TUPLES: the counters only grow on a loss, so a loss is a tuple never
  seen before for that key that dominates (every counter >=) one seen earlier, counted against the
  nearest such tuple. A clean output repeats its own tuple and adds nothing; a restarted output
  starts at 0 and dominates nothing it has not shown. The known tuples are kept in LAST-SEEN order
  (a repeat moves to the end), so each live output's own value stays among the newest 64 searched
  (review round 2: first-seen order inflated one underflow to 327 after 80 periods of the other
  output growing).
- **The legacy key's first `VBAN_BASELINE_S` (20.5 s = two logging periods) in the tail only
  seeds.** Each output logs every 10.0-10.2 s, so within two periods every output has shown its
  current counters even with a line late or a forward wall step (round 2: a one-period seed read
  65 false events for a second output first logging at +10.6 s). A loss inside the seed is not
  counted.
- **Legacy residuals (stated, pinned by `test_legacy_collision_under_count_is_documented`):** a
  step that lands on a tuple already seen for the key (one output reaching the other output's
  current counters) is not counted, and a step's size may be taken from the other output's
  tuple. The count can therefore be LOWER than the true growth, never higher: on the real 27.9
  06:02 shape it counts 11 of 21. A sustained fault still pages (the replay onset does); an
  isolated single step onto the other output's value does not. The only over-count case is a
  second output whose first line in the tail comes more than two periods after the first, which
  needs the tail to start inside a logging stall of the whole pacer. A multi-sender `dest=` key
  uses the same method and carries the same residuals; a one-sender `dest=` key has none of them.
  The fixed-timeline line replaces the shipped one with the pacer fix of this same issue.
- `vban_pacer_loss_dest` = the worst key (events first, then ms): `ip:port/stream` on the new line
  (e.g. `10.77.7.106:6980/cg`),
  `stream=<name>` on the shipped one. There is no live-output count: it cannot be derived honestly
  from the destination-less line.
- The server timestamp-parses the tail ONCE (`timestamped_tail_lines`) and hands it to both
  parsers (`tail=`), so the two facets add one pass over the bounded tail, not two.
- Timestamps become positions by FILE ORDER (`_file_order_elapsed`): a step back of more than 12 h
  is a midnight wrap, a smaller one is two threads logging out of order (counted as 0). Unlike a
  single head-vs-line gap, this stays right across several midnights in one tail.

## Replay acceptance on the real 27.9 log (tests/fixtures/audio_mixer_1381/)

Four gzip excerpts (every `audio-stall` + `obs-vban` line, CRLF as on the box, cut read-only with
Select-String from `2026-09-26 16-35-04.txt` and `2026-09-27 19-49-08.txt` on RESOLUME-SNV):
03:00–04:15 control, 05:40–06:30 onset, a normal start 19:49–19:57, and the clean window
20:00–20:45 after the 716 deploy. `test_audio_mixer_replay_1381.py` sweeps every 20 s pass phase:
the three quiet windows never grade a paging verdict; the onset pages VBAN_LOSS by the second pass
after 06:00:14 (≤ 06:10) and the mixer arm by 06:16 (the onset alternates 22/36/12/43/10 late ticks
per minute before 06:05, so a phase on the quiet minutes confirms later). The same replay also runs
through the REAL bash watchdog `--dry-run` via `AUDIO_MIXER_FETCH_CMD`.

`test_audio_mixer_stalled_1385.py` cuts the control window to a stopped thread: every
`audio-stall` line after 03:30:00 removed while the pacer keeps logging (the resolume shape of a
dead audio thread; the pacer thread is separate). The replay gives each pass the box clock = the
pass time. Every pass phase reads STALLED from ~03:32:30 on and pages by the second pass after it;
the real bash `--dry-run` fires exactly one `alert_now=1` STALLED in the window. The same cut with
OBS dying at 03:45 reads STALE from 03:46 on, and a log with no other advancing line never pages.
The quiet windows and the real onset (the mixer kept dumping while it fell behind) never read
STALLED. A stream-shaped variant (the same real dumps, no obs-vban line, a synthetic
`program-render-audit` line every 5 s keeping the log moving -- the stream / strih-snv case) pages
once through the real bash dry-run for box `stream`. Two frozen logs replayed for 3 days (a stopped
thread, and the onset frozen at 06:20 on a BEHIND dump) never page.

The other boxes, read-only on 27.9/28.9: the stream box's current log (19:57–00:20, 263 full
dumps) read ticks=2813 and ticks_over=0 in every dump and has no obs-vban line (VBAN arm UNKNOWN);
strih-snv's current log (196 dumps, review round 1) read ticks=2813 with ticks_over <= 1.

### Refreshing or extending the replay fixtures (read-only)

- Cut the excerpt ON the box, never download a whole event-day log (226 MB): win-resolume MCP
  `Select-String -Path <log> -Pattern 'audio-stall #1367|obs-vban pacing'`, keep a time window by
  the `HH:MM:SS.mmm` prefix, `Set-Content -Encoding ascii` into `%TEMP%` (13-15 s per pass over
  226 MB). The logs live under `C:\Users\Resolume\AppData\Roaming\obs-studio\logs`; an event-day
  file spans two dates, so pick the day by the first `00:0` line after the start.
- Pull it with `scp -O` over the rig LAN. From a worktree lane the guard refuses an inline
  `sshpass` with a runtime variable and any `eval`, so put the pull in a script FILE (Write tool)
  that takes the password from `$DEVICE_PW` into
  `SSHPASS`, runs `sshpass -e scp -O ...`, and never prints it; run it as `bash /abs/script.sh`.
- Store it as gzip with `mtime=0` (python `gzip.GzipFile(..., mtime=0)`) so a re-cut of the same
  lines is byte-identical, and keep the CRLF line endings of the box.
- A log excerpt must be one contiguous window per file: a gap between two windows makes the next
  dump's window span the gap.

## Watchdog shape

- Roster: obs-fleet facet `audio-mixer` = strih-snv stream resolume (`obs_fleet_boxes audio-mixer`,
  env override `AUDIO_MIXER_BOXES`); resolume is polled only while home (`obs_fleet_poll_now`).
- PRODUCTION-CRITICAL (issue 1308): all four arms time-bucket their key —
  `watchdog_notify_key "audio-mixer-<box>"` / `"vban-loss-<box>"` / `"audio-buffering-<box>"` /
  `"audio-mixer-mixlate-<box>"` (issue 1460) — and the file is on the
  `_PRODUCTION_CRITICAL_TIME_BUCKETED` allowlist. The throttle signature is arm + box, never the
  verdict, so a BEHIND ↔ OVERLOADED flip of one fault is not a new incident. Throttle 12 passes (~1 h).
- DETECTION ONLY, recovery log-only, ships DISABLED; the timer is on `scripts/lib/watchdog-roster.sh`
  so the handover check reports it until the supervisor enables it. Steps:
  `systemd/audio-mixer-alert-watchdog.README.md` (deploy the new bundle-state server files to the
  boxes FIRST — the watchdog reads UNKNOWN until the facets are served).

## Verify

`python3 -m pytest tests/python/test_audio_mixer_*_1381.py tests/python/test_audio_mixer_*_1385.py tests/python/test_notify_dedup_key_sweep_1206.py`
(gather, decision, replay incl. the bash dry-run, fleet wiring) + `bash -n` / `shellcheck -S warning`
on the watchdog, and `cargo test --test harness_obs_fleet_list_1296`.

## File size

Issue 1386 split `bundle_state_gather.py` into facet-family modules: the mixer parser lives in
`bundle_state_audio.py`, the pacer in `bundle_state_vban.py`, and both are still imported as
`bundle_state_gather.<name>`. Every installer ships the server tree from ONE declared list,
`scripts/lib/bundle-state-files.sh` + `.txt` (see `bundle-state-gather-latency.md`).

## Router entry (moved from CLAUDE.md, issue 1552)

- OBS audio MIXER off real time + obs-vban SENDER loss alert (dev1-side watchdog, issue 1381: the 27.9 resolume cg OBS event morning -- mixer behind from 06:00, FOH VBAN dropouts heard 55 min later, nothing paged): `audio_mixer_*` = the newest complete `audio-stall #1367` dump, graded AS DUMPED (the dump is 60 s on the audio thread's own clock; never rescaled by the wall-clock log interval -- the 02:00 UTC dantesync date step read 60.193 s), BEHIND `abs(ticks - 2812.5) > 5` incl. surplus, OVERLOADED `ticks_over > 30`, a lone partial start dump = UNKNOWN; `vban_pacer_*` = per-destination loss-counter increase in the last 660 s (shipped line underflows/overflows/trims -- two identical outputs, no dest, so a loss is a counter tuple never seen before that dominates an earlier one in last-seen order, the key's first two logging periods only seed, a step onto the other output's value is a stated under-count; fixed-timeline line discontinuities/repays/resyncs + silence/discarded ms keyed on dest=+stream, a plain per-line delta with a restart counted from zero while the key is one sender -- two lines under 8 s apart fall back to the tuple method; `late_sends` is NOT loss); file-order positions; pure `audio_mixer_decision.py` + `audio-mixer-alert-watchdog.sh` (obs-fleet `audio-mixer` facet, resolume home-gated, PRODUCTION-CRITICAL time-bucketed keys, `AUDIO_MIXER_FETCH_CMD` replay seam, ships DISABLED); issue 1385: STALLED pages a stopped audio thread = dump > 180 s old AND the log head <= 60 s old on the box's own clock (`obs_log_head_age_s`, the one "OBS is logging now" proof -- every other `*_age_s` is behind the log head), without it STALE log-only, a frozen log (head > 180 s, fixed) never grades its counts, STALE resets the mixer confirm (a date-less dead log reads live once a day), a once-per-incident CLOCK page when the log advances yet reads old (OBS vs gather time zone), the dump age survives the 5 MB tail; the real-27.9 replay fixtures → `.claude/rules/audio-mixer-watchdog.md` (auto-loads on its `paths:`)
