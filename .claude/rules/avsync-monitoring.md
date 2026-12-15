---
paths:
  - "scripts/avsync-watchdog.ps1"
  - "scripts/avsync-vlc-monitor.ps1"
  - "scripts/avsync-keepalive.ps1"
  - "scripts/avsync-watchdog-install.sh"
  - "scripts/avsync-heartbeat-alert-watchdog.sh"
  - "scripts/lib/avsync-heartbeat.sh"
  - "systemd/avsync-heartbeat-alert-watchdog*"
  - "scripts/avsync-lineup-alert-watchdog.sh"
  - "scripts/avsync_lineup.py"
  - "systemd/avsync-lineup-alert-watchdog*"
  - "scripts/av_sync_apply_guard.py"
  - "scripts/lib/av-sync-apply-guard.sh"
  - "scripts/avsync-measure-dev2.sh"
  - "scripts/lib/avsync-measure.sh"
  - "scripts/avsync-dev2-install.sh"
  - "systemd/avsync-measure-dev2*"
  - "scripts/lib/avsync-venues.sh"
  - "scripts/avsync_report.py"
---

# Stream-box avsync watchdog + VLC monitor + dev1 heartbeat alert (#812/#807)

> The Linux stream-role twin of `avsync-vlc-monitor.ps1` (the operator hears the restreamer's local RTMP)
> is `strih-stream-monitor.service`, provisioned by setup-strih (issue 1436):
> `.claude/rules/stream-headphone-monitor.md`. Keep the two the same design: the encoded stream from the
> restreamer, only while one runs.

Windows-side long-running loops on the stream box (10.77.9.204) that measure A/V sync and let an
operator listen to the program audio, plus the dev1-side alert that watches both for silence.
Distinct from `.claude/rules/imag-obs-supervision.md` (a DIFFERENT box, OBS process supervision,
not a measurement/monitor pair) — the topology below generalizes that file's dev1-side-alerting
principle to an arbitrary heartbeat FILE rather than a process/WebSocket probe.

## Task Scheduler has no `Restart=on-failure` — the idiom is a periodic idempotent keep-alive check

Unlike systemd, Windows Task Scheduler cannot automatically restart a crashed/hung process tied to
one of its own triggers. `scripts/obs-self-heal-install.sh` (#411) established the repo's answer
for OBS itself: a Repetition-triggered task running a check-and-relaunch script. `scripts/
avsync-keepalive.ps1` (#812/#807) reuses the SAME idiom but far simpler — since restarting IS the
only recovery action needed here (no GPU-cause branching, no AHK-race ordering, no destructive
reboot path), a bespoke Rust `decide()` state machine like OBS self-heal's would be
disproportionate. Match on the process's **CommandLine** via `Get-CimInstance Win32_Process
-Filter "Name='powershell.exe'" | Where-Object { $_.CommandLine -like "*<script-name>*" }`, never
just the process name — several unrelated `powershell.exe` instances can be running at once
(including the keep-alive check's own invocation), and only the CommandLine substring
disambiguates which script a given process is actually running.

## Generalizing the dev1-side alert topology from a PROCESS/WS probe to an arbitrary heartbeat FILE

`scripts/imag-obs-alert-watchdog.sh` (#882) and `scripts/obs-liveness-watchdog.sh` (#391) already
established: a remote appliance/Windows box has no `~/devel/airuleset` checkout and no Discord
credentials, so the alert MUST fire from dev1. Both of those probe a live process/WebSocket state.
`scripts/avsync-heartbeat-alert-watchdog.sh` generalizes the SAME topology to polling an on-box
**heartbeat FILE** instead — any future "does this Windows/Linux process still write its own
liveness file" need can reuse this shape directly: a one-line `<epoch_seconds>\t<status>` file
written by the monitored process on every pass, read remotely, staleness-checked purely
(`scripts/lib/avsync-heartbeat.sh`'s `avsync_heartbeat_is_stale` — missing/corrupt data is ALWAYS
treated as stale, never defaults to "fresh"), and alerted via the EXISTING `scripts/lib/
obs-watchdog-decision.sh` confirm/throttle functions (never invent a second confirm/throttle
mechanism just because the probe shape changed).

**Reading multiple remote files in ONE ssh round-trip on a Windows box (cmd.exe default shell,
confirmed live via `ssh ... "echo %COMSPEC%"` → `cmd.exe`, NOT bash/powershell):**

```
type "<path1>" 2>nul & echo <UNIQUE_SEPARATOR> & type "<path2>" 2>nul
```

`2>nul` swallows a missing file's error so a not-yet-written heartbeat produces an EMPTY segment
(never a false "ssh failed" reading); `&` (not `&&`) unconditionally runs the next segment
regardless of the previous command's exit code, so one missing file never hides the other's
content. Split the combined output on the separator with `sed -n '1,/^SEP$/p' | sed '$d'` (before)
/ `sed -n '/^SEP$/,$p' | sed '1d'` (after). Reusable for any future "read N status files from one
Windows box in one ssh call" need instead of N separate ssh round-trips.

## Bounding an external call so it can never wedge the loop — pick the mechanism by what needs killing

Two different bounding mechanisms were used deliberately, not interchangeably:

- **`Start-Process -PassThru` + `$proc.WaitForExit(ms)` + `Stop-Process -Id $proc.Id -Force`** —
  used in `avsync-watchdog.ps1`'s `Invoke-Measurement` for the python `av_sync_measure.py` call.
  Gives a DIRECT process handle to the real child process, so a force-kill on timeout actually
  terminates the right PID. The root incident's own evidence ("two orphan python PIDs...consistent
  with a hung av_sync_measure.py") is exactly what a job-based wrapper risks reproducing: `Start-
  Job`'s background job runs in a SEPARATE child `powershell.exe` process, and `Stop-Job` stops
  that wrapper without a guarantee the wrapper's own child (the real python.exe) dies with it.
- **`Start-Job` + `Wait-Job -Timeout` + `Stop-Job`/`Remove-Job`** — used in `avsync-vlc-monitor.ps1`'s
  `Test-RtmpPublishing` for a short `ffprobe` check. Fine here because ffprobe is a single
  short-lived leaf process with no meaningful grandchild-orphan risk, and the job form is simpler
  to write for a "return a value or false on timeout" one-shot check.

Pick `Start-Process`+`WaitForExit`+`Stop-Process -Id` whenever the bounded call is (a) a python/
long-running interpreter that could itself spawn or block indefinitely, or (b) anything where an
orphaned grandchild process would be a real operational problem (stale processes accumulating
across many restarts, as the live incident showed). Reach for the simpler `Start-Job`/`Wait-Job`
shape only for short, leaf, no-grandchild external calls.

## A commit message merely MENTIONING another issue number can block the CURRENT commit

Extends the top-level CLAUDE.md's existing GOTCHA on this (originally documented for #855/#836):
hit AGAIN twice in the #812/#807 session, writing `(see #814's grab-freshness gate)` and `(reusing
the #391 pure confirm/throttle lib)` in commit-message PROSE — both blocked by
`block-commit-without-design.sh` demanding a design comment on #814/#391 (unrelated, already-closed
tickets, cited only for context). Same fix as documented at the top level: write "issue 814"/"issue
391" (no `#`) instead, or reference the RULE/PATTERN by name instead of the ticket number. Two
separate hits in one session confirms this is worth checking proactively — before writing ANY
commit message that cites a past ticket for context, scan it for a bare `#<digits>` first.

## Live-verify defects found post-merge (#968) — never trust a fixture that sanitizes the real wire shape

Three genuine defects shipped in the #812/#807 PR (#967) and were only caught by the supervisor's
LIVE post-merge deploy verification, not by the (green) test suite — each is its own reusable
lesson for this file's scripts:

1. **`echo TEXT & next` on cmd.exe includes the trailing SPACE before `&` as part of TEXT, and
   every remote line arrives CRLF-terminated over ssh — never exact-line-match a cmd.exe-echoed
   marker without stripping `\r` and tolerating trailing whitespace first.**
   `avsync_heartbeat_extract_segment()`'s sed anchors were an exact `^SEP$` match; the real
   separator line printed as `---AVSYNC-HB-SEP--- \r\n` (note the space before the CR) never
   matched it. The pre-968 behavioral test fixture emitted clean LF-only output with no trailing
   space and never caught this — **a test fixture for a cmd.exe-driven probe must byte-match the
   REAL captured shape (CRLF + any incidental trailing space from the shell's own `&`-splitting),
   not a hand-typed "clean" approximation.** Fix: normalize once, at the top of the parsing
   function — strip every `\r` byte, then tolerate `[[:space:]]*` before the end-of-line anchor.
2. **`Where-Object { $_.CommandLine -like "*<bare-script-name>*" }` matches ANY process whose
   command-line TEXT merely QUOTES that filename — not just a process actually RUNNING it.** Live
   incident (2026-08-03): a diagnostic MCP powershell whose command text contained the literal
   `watchdog.ps1` inside an unrelated `Get-CimInstance` filter string was counted as "the watchdog
   already running", masking a genuinely dead process. Fix: match must require the FULL invocation
   — the `-File` flag immediately adjacent to the exact (regex-escaped) script PATH, e.g.
   `-match "-File\s+\"?$([regex]::Escape($scriptPath))\"?"` — never a bare filename substring, and
   never just the full path alone without the `-File` anchor either (a path could still appear in
   unrelated log/print text).
3. **An unquoted heredoc (`cat <<PLAN`, needed for `${var}` interpolation) executes EVERY unescaped
   backtick pair in its body, including ones meant purely as prose emphasis** — same class as the
   top-level CLAUDE.md's `git commit -m` backtick GOTCHA, just inside a heredoc instead of a commit
   message. A missed `` `task-name` `` (vs. the correctly-escaped `` \`task-name\` `` used
   elsewhere in the SAME heredoc) silently deletes that text from the printed output and prints
   `line N: task-name: command not found` to stderr. **Before trusting "it must be fine, most of
   the backticks in this heredoc are already escaped" — grep every backtick in the heredoc body
   individually**; a partially-fixed heredoc (some escaped, some not) is exactly what shipped here.
   A regression test for this class should assert BOTH that a real run produces EMPTY stderr AND
   that specific backtick-quoted phrases survive verbatim in the output — a bare "does the plan
   still mention the task name" check can pass trivially even when ONE occurrence was deleted, as
   long as ANOTHER (already-escaped) mention of the same name exists elsewhere in the same output.

## Discord delivery: the bot cannot mint webhooks — the DURABLE path is a dev1-side bot-API forward, not the webhook file

`avsync-watchdog.ps1`'s original design reads a Discord webhook URL from an uncommitted local file
on the stream box (`C:\avsync\discord-webhook.txt`) and lets `av_sync_measure.py` POST directly to
it. This has **no self-service path to ever get populated**: the `claude_robot` bot has no
`MANAGE_WEBHOOKS` permission guild-wide (confirmed live via `POST /channels/.../webhooks` →
`Missing Permissions`), so nobody running as that bot identity can ever mint the webhook URL the
file is supposed to contain. The webhook-file mechanism stays wired as a harmless optional
fallback (a human can still paste a URL there by hand), but it is NOT the delivery path this repo
relies on.

**Incident that motivated the fix (issue 968, discovered 2026-08-03):** on 2026-07-26 the user WAS
actually receiving real A/V-sync verdict messages (`📐 A/V-sync meranie: [...] :: ... -> ZNIZ '2ME
PGM' latency o 80`) in the `alerts-snv` Discord thread (thread id `1373592666733940816`, parent
channel `🔥poznamky-live`, guild NewLevelMedia) — but they were posted by a **live agent-session
loop**, not a durable service. The moment that session ended, delivery silently died with no
trace. This is the SAME class of failure `.claude/rules/imag-obs-supervision.md`'s dev1-side-
alerting topology already exists to prevent (a remote box/process cannot durably self-report), and
the fix is the SAME shape: `scripts/avsync-heartbeat-alert-watchdog.sh`'s `maybe_forward_verdict`
now forwards a genuinely NEW measured misalignment verdict (a `"measured: "` heartbeat status
carrying a ZNIZ/ZVYS recommendation — silence when in sync, message when misaligned, mirroring
`av_sync_measure.py`'s own threshold semantics) directly from the dev1 systemd timer via a bot-API
POST, using the SAME `Authorization: Bot <token>` + `User-Agent: DiscordBot (...)` header shape
`~/devel/airuleset/notify/*.py`'s own `_post_discord`/`_discord_api` use (never invent a second
convention) — read at runtime from the local uncommitted `~/.claude/channels/discord/.env`
(`AVSYNC_DISCORD_ENV` env-overridable for tests), never committed. Only the channel/thread IDs
(not secrets) are committed to the repo. State (which epoch was last forwarded) persists via the
SAME state-file mechanism the confirm/throttle legs already use, so a repeated pass with the SAME
epoch never double-posts, and `--dry-run` still advances that state (mirrors `process_leg`'s own
convention — only the actual POST is skipped, never the bookkeeping).

# Measurement-line GO/NO-GO + stream-state-bound liveness alarm (#813)

`scripts/avsync_lineup.py` (PURE decider, mirror of `avsync_freshness.py`/`event_assert.py`) +
`scripts/avsync-lineup-alert-watchdog.sh` (dev1 timer, two modes: default run-time liveness pass +
`--assert` one-shot pre-event GO/NO-GO). Distinct from the `#812` heartbeat watchdog above: that one
alarms on heartbeat STALENESS only + unconditionally; this one binds to STREAM state and the audio
CONTENT, catching a live-stream-but-dead-line that a fresh heartbeat hides.

## The content-liveness signal is the audio dB — NOT the SyncNet verdict text (the whole #813 bug)

The first cut classified "is the measurement valid" from the heartbeat STATUS text and keyed on
`unknown`/`candidates: 0`. **That string is the E2E `recording-verdict --av-sync` path's vocabulary,
NOT what writes the on-box heartbeat.** `avsync-watchdog.ps1` writes `measured: <last line of
av_sync_measure.py>`, and `av_sync_measure.py` (verified: ZERO hits for `unknown`/`candidates`)
prints `[stamp] UNMEASURABLE window (...)` for silent/undecodable content and `[stamp] AV offset ...
:: A/V sync OK / ZNIZ / ZVYS` for a real reading. So the decider was classifying a case reality
never produces, and the tests were green against a fabricated string — a review caught it, not the
suite. **Two durable lessons:**

1. **When a dev1 decider classifies an on-box producer's output, verify the ACTUAL producer's
   vocabulary** (`grep` the real `print(...)`/`Write-Heartbeat` source), never a similar-looking
   string from a DIFFERENT path. The E2E recording-verdict and the SyncNet watchdog are two separate
   measurement paths with two separate output vocabularies.
2. **`UNMEASURABLE` cannot distinguish SILENT AUDIO from a normal no-face band/graphics segment** —
   av_sync_measure.py prints it for BOTH ("band/graphics segments are expected to skip"). The only
   signal that distinguishes the 2026-08-17 silent-chain incident from an ordinary band segment is
   the audio LEVEL in dB (digital silence ~-91 dB vs a live QPSK marker ~-5 dB — the
   `audio-presence-preflight.sh` -60 dB floor). `avsync-watchdog.ps1` now prefixes the heartbeat with
   `db=<max_volume>` (ffmpeg volumedetect on the SAME clip already grabbed each pass — no second grab,
   no fourth measurement path), and `avsync_lineup.py` classifies content-liveness on `db >= -60`.

## A fresh `measured:` heartbeat IMPLIES the stream is publishing — don't make the alarm depend on the OBS-WS read for the content-death case

The ps1's grab only SUCCEEDS when the RTMP relay is serving, i.e. the stream is live (the `#814`
freshness gate guarantees the clip is fresh). So a fresh `measured:` heartbeat is itself proof the
stream is publishing — the liveness alarm pages on silent audio (`db < -60`) WITHOUT needing an
`obs_phase2.py stream-status` read at all. The OBS-WS `outputActive` read only gates the AMBIGUOUS
cases (a `no-signal:` heartbeat = grab failed, or a STALE heartbeat = process dead), where the stream
might be legitimately off. This matters because the WS read is easily mis-configured to fail (an
empty password defaults to `None` -> SUPPRESSED forever -> an inert alarm); keying the headline case
off the heartbeat instead of the WS read makes the alarm robust to that. `--assert` still REQUIRES
the WS read to return a definite True/False (a `None` = NO-GO), so a mis-set password is caught
before the event rather than silently muting the alarm during it. Default the OBS-WS password to
`OBS_WS_PASSWORD` (rig-mode.sh's convention), never an empty string.

## Two shell gotchas this watchdog hit (both cost a debug/CI cycle)

- **A sourced lib's `set -euo pipefail` LEAKS `-e` into the caller, and `set -uo pipefail` does NOT
  clear it.** `avsync-heartbeat.sh` sets `-euo pipefail`; sourcing it turns `-e` ON in the watchdog.
  A `var="$(python3 decider ...)"` where the decider legitimately exits non-zero (a preflight NO-GO,
  exit 1) then ABORTS the whole pass at the ASSIGNMENT — before the verdict is ever printed and
  before the fail-loud alert fires (observed: `--assert` NO-GO produced EMPTY stdout + no alert).
  Fix: explicit `set +e -uo pipefail` after the sources (`set -uo pipefail` alone only turns options
  ON). This is ci-testing-gotchas.md's leaked-`set -e` note, applied to the `var="$(gate)"` shape.
- **The `avsync-watchdog.ps1` log line `"LIVE :: $out"` is a static test anchor**
  (`harness_avsync_watchdog_812.rs` does `body.find("LIVE :: $out")`). Appending to it is safe only if
  the exact prefix survives — `"LIVE :: $out (db=$db)"` keeps it. But a NEW COMMENT that spells out
  the literal anchor string creates an EARLIER occurrence that `.find()` grabs first (the self-
  collision class the top-level CLAUDE.md documents, hit again here). Reword any comment near that
  line to not contain the anchor string; verify `grep -c 'LIVE :: \$out' scripts/avsync-watchdog.ps1`
  is 1 before trusting the harness.

## Throttle the alarm on a COARSE stamp-free signature, never the timestamped heartbeat text

The decider emits a coarse `sig=` token (`no-audio`/`wedged`/`stale`/`no-signal`/`ok`/etc.); the
watchdog throttles on `lineup:$sig`. Building the signature from the raw heartbeat status (which
carries a `[stamp]` that changes every ~90 s) would change the signature every pass and defeat
`obs_watchdog_alert_throttle` into re-paging every 5 min instead of ~1 h — the same trap the `#812`
sibling avoids with its stable `"${leg}:stale"` token.

## Offset ALERT arm — "hlásenia do Discordu počas live" (#1331)

The stream box can never post to Discord itself (`discord-webhook.txt` absent; the default
`airuleset.py notify` route does not exist on Windows), so a measured A/V *rozladenie* during a live
stream reached nobody. `run_offset_pass` closes that: it runs as a SECOND decide/alert pass right
after `run_liveness_pass`, **on the SAME gathered facts** (`HEARTBEAT_*` + `STREAM_ACTIVE_JSON` are
globals set by the liveness pass — no second ssh/OBS-WS fetch), through the pure
`avsync_lineup.py offset` decider, with its OWN state keys (`offset_confirm`/`offset_alert_sig`/
`offset_alert_passes`, never touching the liveness arm's `lineup_*`). The liveness + preflight arms
are byte-identical (unchanged `fire_notify`, stable keys); only the new arm was added.

**What PAGES (🚨):** the stream is LIVE (`outputActive` true) **and** the heartbeat is FRESH +
measured + non-wedged **and** the SyncNet confidence is `>= OFFSET_CONF_FLOOR` (4.0, the quality
gate) **and** `|offset_ms| >= OFFSET_ALARM_MS` (30, owner ruling 17.9.2026 / issue 1333). The alert text carries offset + conf + the
knob advice already in the verdict (since issue 1459 the venue's program audio sync offset, below).

**What is SUPPRESSED (never a false page):** stream off / unreadable (`not-live`), stale heartbeat
(`stale`, owned by the liveness arm), no-signal / TIMEOUT (`not-measured`), an UNMEASURABLE
band/graphics window with no offset verdict (`no-verdict`), and — critically — a LOW-confidence
verdict (`low-conf`): the 2026-07-26 `conf 3.6` garbage era must never page; the healthy pinned-asset
baseline reads ~8. Fail-CLOSED on any missing/garbled fact.

**Dedup-key class = PRODUCTION-CRITICAL time-bucketed** (`fire_offset_notify` →
`watchdog_notify_key "avsync-offset-stream"` → `avsync-offset-stream-<bucket>`). An on-air A/V
rozladenie is the same production-critical A/V-sync-MEASUREMENT class as `av-step-alert-watchdog.sh`'s
absolute-offset BAND arm (`.claude/rules/watchdog-notify-dedup.md`, issue 1308/1319), so it re-pings
"dokolečka" while it persists rather than card-editing forever. The re-ping doctrine's
quality-gated-input requirement is met by `OFFSET_CONF_FLOOR` (a low-conf verdict is log-only). The
file is allowlisted in `test_notify_dedup_key_sweep_1206.py`; only the offset line buckets — the
liveness/preflight arms keep STABLE keys. `OFFSET_ALARM_MS` / `OFFSET_CONF_FLOOR` cross-reference
`av_sync_measure.py`'s `--threshold-ms default=30` and `CONF_MIN=4.0` (that module can't be imported
on dev1 — it pulls torch/obs_phase2 — so the values are documented, not imported).

## Fail LOUD on a missing tool — a dev1 alarm must never fail OPEN on a tooling gap

`require_tools sshpass ssh python3 jq` (+ `curl` for a non-dry `--assert`) runs first: a missing jq
would otherwise yield empty facts -> the decider's `json.load` errors (swallowed by `2>/dev/null`)
-> `action=""` -> no alarm AND the pending state resets, i.e. a silent mute. Mirror the sibling dev1
watchdogs' fail-loud-by-name discipline.

## Verifying the v1 A/V-sync meter is ALIVE in production — read-only agent-session recipe (#801)

"Is the SyncNet av-sync daemon actually running on the stream box?" is answered read-only from an
AGENT session via the `win-stream-snv` MCP (never ssh for a Windows box in an agent session —
`win-ssh-vs-mcp.md`), safe even while a Full-path E2E rerun is in flight:

- `TaskList` / `Get-ScheduledTaskInfo avsync-keepalive` → `LastResult=0` + a recent `LastRunTime`
  (runs every ~5 min). `avsync-keepalive.log` tail shows `watchdog.ps1 already running (pid N) - no-op`
  AND `avsync-vlc-monitor.ps1 already running (pid N) - no-op` — that no-op pair IS the liveness proof
  (the keep-alive found both loops alive). A relaunch line instead means it just restarted one.
- Heartbeat files `avsync-watchdog-heartbeat.txt` / `avsync-vlc-monitor-heartbeat.txt` fresh (mtime
  within a few min) confirm the loops are writing.
- **There is NO separate `av_sync_measure.py --loop` process, and NO srt://:9998 tap** — the
  production wiring is `watchdog.ps1` (deployed from `scripts/avsync-watchdog.ps1`) grabbing from
  `rtmp://127.0.0.1:1234/live/obs-e2e-test` and calling `av_sync_measure.py --media` one-shot. So
  `ListProcesses python` shows restreamer/MCP/bundle-state python, NOT the meter — do NOT read that
  absence as "the daemon is down". Judge liveness by the keepalive task + heartbeats, not a python PID.
- `watchdog.log` reading `NO-SIGNAL - no verdict (ffmpeg rc=-5 (relay/stream down))` when no event is
  live is NORMAL healthy self-skip (nothing to measure off-air), not a fault — same as the `#814`
  no-signal semantics above. A GAP would be a STALE heartbeat (process dead) or `avsync-keepalive`
  `LastResult != 0`.

## The #856 rig-wide A/V controller HOLDs an apply computed from an unstable audio timeline (#1265)

`recording-e2e.sh`'s #856 controller (`av_sync_combine_offsets.py` → `av_sync_calibrate.py --apply`
in `cleanup()`) auto-tunes `NDI 2ME PGM`'s genlock latency toward the median of THIS run's measured
per-camera A/V offsets. On 2026-09-01 the stream box's reference source `mbc` ts_lag went bimodal
(107↔180 ms flap), which shifted the measured residual to −77/−126 ms with a rig-wide-CONSISTENT
(small-spread) shape — so the combiner's only guards (<2-measured-cams / >100 ms-spread) both passed
and the controller walked the pin 926→976 toward noise. The #1265 STABILITY GUARD holds it instead:

- **Pure decision `scripts/av_sync_apply_guard.py`** (`hold_reason(...)`, pytest) HOLDs on ANY
  of: (1) the run's stream `mbc` ts_lag band is DRIFTING
  (`.claude/rules/audio-lag-watchdog.md` band arm, gathered at `[8/8g]`) — a supplementary
  "defer tuning while the timeline is unstable" hold, NOT the residual explanation; (2)
  `|residual_median_ms|` beyond a ±60 ms sanity ceiling (green series ±33; the bad runs −77/−111/−126)
  — checked **REGARDLESS of the band** (a flat/HEALTHY band still measured −111.5, a real upstream
  step; band-scoping was rejected); or (3) `|proposed − last_applied| > 90 ms` vs
  `~/.camera-box/av-sync-last.json` — an anti-oscillation guard. **But (2) and (3) are SUSTAINED-gated
  (supervisor 2026-09-02, the #1265b 🔴 fix):** every run's residual is persisted to
  `~/.camera-box/av-sync-residual-last.json`, and a step confirmed by a 2nd consecutive run (prev
  fresh ≤ 24 h AND agrees within 33 ms) STANDS DOWN (2)/(3) so the apply proceeds — the ±50 ms/run
  clamp bounds each step, so a GENUINE sustained upstream step converges instead of being held forever
  (the un-appliable-forever inversion of the #856 "gate aligns, never the operator" contract). A first
  anomalous / disagreeing / stale-prev run still HOLDs (outlier protection); (1) is SUSTAINED-independent.
  The residual EARLY-WARNING (before the E2E runs) is the separate upstream-step detector, issue 1267.
- **Sourced lib `scripts/lib/av-sync-apply-guard.sh`** (#675) does the I/O gather (verdict residual,
  last-applied offset, the stream band verdict) + the persist, all `set -euo pipefail`-safe (it runs
  in the `cleanup()` EXIT trap, so every function ALWAYS returns 0 — the #1133 class).
- **Composition (`recording-e2e.sh cleanup()`):** the guard block sits AFTER the #358/#691 stream
  teardown restore and BEFORE the byte-unchanged #856 apply `if` (`.claude/rules/recording-e2e-cleanup-composition.md`).
  A HOLD clears `AV_SYNC_APPLY_OFFSET_MS` (skipping the apply) with a loud log + a per-run
  `av-sync-apply-hold-<run>.txt` AND a durable `~/.camera-box/av-sync-apply-hold-last.txt` reason
  (the per-run copy is swept); a landed apply COPIES the calibrate full-schema success file to the
  dev1 reference (preserving `applied_latency_ms` — a live data contract, not a rewritten
  offset-only schema) for the next run's jump baseline. When the guard says proceed, #856 is
  byte-identical.
- **Tests:** `pytest tests/python/test_av_sync_apply_guard_1265.py` (the predicate) +
  `tests/harness_av_sync_apply_guard_1265.rs` / `tests/harness_recording_e2e_av_sync_guard_1265.rs`
  (the sourced lib + the wiring).

## The #856 controller has a FIXED LOOP GAIN 0.4 — the plant gain is ~2.31, so gain 1 diverges (#1265)

The guard above protects against a one-run OUTLIER, but it CANNOT stabilize a loop whose gain > 1.
The #856 controller applied `-residual` (loop gain 1) directly, and the measured PLANT gain is
**~2.31 ms of residual per ms of `NDI 2ME PGM` pin** — collinear across three consecutive green
runs (read from the verdict JSONs, `all_cambox_av_sync.residual_median_ms`):

| run | pin | residual | slope |
|---|---|---|---|
| .613 | 925 | −33.6 | — |
| .614 | 960 | +47.4 | (925→960) +81.0/+35 = **2.31** |
| .615 | 913 | −61.4 | (960→913) −108.8/−47 = **2.31** |

So the EFFECTIVE loop gain was 1×2.31 = 2.31 > 1, and the pin oscillated with GROWING amplitude
(|33.6| → |47.4| → |61.4|), never converging. The physics of the 2.31 slope is UNKNOWN (mbc
`audio_ts_lag_ms` was stable at ~86, strih delivery pins identical, stream OBS not relaunched —
so it is neither the strih pin nor the mbc lag bundle-state measures) — but it does not need to be
known to stabilize the loop, only bounded away from 1.

- **The fix (Prístup 1):** a FIXED loop gain (default **0.4**, env `AV_SYNC_LOOP_GAIN`, a value in
  (0, 1]; non-numeric / ≤0 / >1 → default 0.4 with a loud log line). The combined offset is DAMPED
  `combined × gain` at `[8/8g]` (pure `scripts/av_sync_loop_gain.py::damped_offset`, pytest,
  via the `av_sync_apply_loop_gain` sourced helper) — BEFORE the #1265 guard sees `proposed_offset`
  AND before the ±50/run clamp — so the effective loop gain is 0.4×2.31 = **0.92 < 1** and the loop
  converges (error ×0.076/run: 913 + 0.4×61.4 = **938 ≈ the predicted null 940**; even if the plant
  gain were really 1 it converges at 0.6/run). One constant, robust to the unknown slope in both
  directions, no history dependence.
- **Where the gain applies (topology):** measure (verdict) → combine (median,
  `av_sync_combine_offsets.py`) → **GAIN (`av_sync_loop_gain.py`, at `[8/8g]`)** → guard
  (`av_sync_apply_guard.py`, UNCHANGED — its jump-vs-last now sees the damped value) → ±50 clamp
  (`av_sync_calibrate.py::required_delay_ms`, UNCHANGED) → apply → persist. The `cleanup()`
  composition (`recording-e2e-cleanup-composition.md`) is NOT reordered — only the offset VALUE
  changes and the calibrate call gains logging/persist args. **NOTE the guard sees the DAMPED
  value:** its jump-vs-last (condition 3, 90 ms) and its ±60 residual ceiling now compare a value
  scaled by the gain, so at gain 0.4 the 90 ms jump threshold is effectively 90 ms of DAMPED offset
  ≈ 225 ms of RAW combined — condition 3 is therefore near-unreachable in normal operation (within
  the ±60 raw ceiling, |Δdamped| ≤ 48 < 90), which is CORRECT: the gain IS the anti-oscillation term
  now, and condition 3 is a residual backstop for a huge sustained swing. (The SUSTAINED check and
  the residual ceiling still key on the RAW residual from the verdict JSON, unaffected by the gain.)
- **Persist + observability:** `av-sync-last.json` gains `loop_gain` + `combined_offset_ms_raw`
  (ADDED keys — the existing `source`/`offset_ms`/`applied_latency_ms`/`ts` contract is unchanged;
  `offset_ms` is the DAMPED applied value). `av_sync_calibrate.py` emits ONE grep-able line at apply
  time — `[av-sync] gain: combined=<raw> gain=<g> damped=<d> clamped=<c> pin <A> -> <B>` — while the
  `[av-sync] SET '…' genlock_latency_ms_src: A -> B` line other consumers grep stays byte-identical.
- **History corpus (Prístup 2 prep, REJECTED for now):** the adaptive slope estimator needs ≥ 5
  points; this lane STARTS collecting them into the append-only `~/.camera-box/av-sync-history.jsonl`
  (`scripts/av_sync_history.py`, pytest; via the `av_sync_append_history` sourced helper,
  written LAST in the #856 `cleanup()` block after the applied-offset persist): one JSON object per
  run — run_id, ts, pin_at_measure, residual_median_ms, residual_spread_ms, proposed_offset_ms,
  loop_gain, combined_offset_ms_raw, and EITHER applied_pin (a proceed) OR held+hold_reason. It is a
  no-op when a run produced no measurement (residual-last is a prior run's), append-only, never
  truncating, dir/file-tolerant.
- **Tests:** `pytest tests/python/test_av_sync_loop_gain.py` (gain math + validation + the
  pin-913→938 scenario) + `test_av_sync_history.py` (the append) + the loop-gain/persist/log-line
  additions in `test_av_sync_calibrate.py`; `tests/harness_recording_e2e_av_sync_loop_gain_1265.rs`
  guards the wiring.

# Stream-box measurement RETIRED → dev2 GPU measurer (#1331)

**The SyncNet A/V-sync MEASUREMENT no longer runs on the stream box. It runs on dev2 (GPU).** The
stream box's Windows tasks `avsync-watchdog` / `avsync-keepalive` / `avsync-vlc-monitor` stay
DISABLED and are the retirement's subject, not its mechanism.

**Why (the numbers, 17.9.2026):** measuring on the ENCODING stream laptop during a live stream
loaded its CPU/GPU and rozhadzovalo A/V — `program-render-audit lagged>0` in 19/24/28 windows over
10 min (5/7 after a pause), plus two audio-buffer STEP events (18:52, ~19:08). So on 17.9. 19:19
the two stream tasks were DISABLED and dev1's `avsync-lineup-alert-watchdog.timer` STOPPED. The
only safe amount of ML load on the encoding box during live is ZERO.

**The topology now (contract unchanged, only the HOST + heartbeat SOURCE moved):**
`stream OBS → restreamer xiu RTMP (0.0.0.0:1234, LAN-pullable) → dev2 ffmpeg 35 s clip → SyncNet
(CUDA) → ~/.camera-box/avsync-watchdog-heartbeat-<venue>.txt (dev2, per venue since issue 1441) → dev1 watchdogs (ssh cat) →
avsync_lineup.py → Discord`. The heartbeat LINE contract (`<epoch>\t<status>` with the exact
`measured: db=… …` / `no-signal: …` shapes) and the whole dev1 alerting/forward logic are
BYTE-identical to the stream-box path — only the host + transport changed.

- **The measurer:** `scripts/avsync-measure-dev2.sh` — ONE pass per invocation (a `systemd --user`
  timer, the template `systemd/avsync-measure-dev2@.{service,timer}` since issue 1441 (one per venue), `OnUnitInactiveSec=90s`, drives cadence, no
  loop). Pure parts (status-line composition, freshness-reason, clip path, the ffmpeg encode argv
  as SINGLE SOURCE OF TRUTH vs `avsync-watchdog.ps1:99`) live in `scripts/lib/avsync-measure.sh`
  (`run_sourced` pytest `tests/python/test_avsync_measure_dev2.py`). It runs `av_sync_measure.py`
  under a 180 s `timeout` cap and writes the heartbeat ATOMICALLY. NO Discord here — delivery is
  the dev1 watchdogs' job.
- **Provisioning:** `scripts/avsync-dev2-install.sh` (idempotent, `--check` read-only / `--install`)
  runs ON dev1, pushes to dev2 over KEY auth (never a password): rsyncs `syncnet_python` + weights +
  the measurer's python deps, builds `~/avsync/venv --system-site-packages` (reuses the dev2 system
  cu128 torch/cv2/scipy/numpy stack; only `scenedetect` + `python_speech_features` are pip-added),
  installs+enables the timer. dev2 needs `loginctl enable-linger newlevel` for a headless user timer.
- **dev1 heartbeat SOURCE selection:** `scripts/lib/avsync-heartbeat.sh` now selects by
  `AVSYNC_HEARTBEAT_HOST` — **`dev2` (default): Linux `cat` over plain KEY-auth ssh (no sshpass, no
  password)**; `stream`: the retired Windows `type`+sshpass probe (kept as fallback). Both
  `avsync-lineup-alert-watchdog.sh` and `avsync-heartbeat-alert-watchdog.sh` build the ssh call from
  `avsync_heartbeat_ssh_prefix_argv` + `avsync_heartbeat_remote_cmd`. dev2 has NO VLC-monitor
  heartbeat, so `avsync_heartbeat_has_vlc_leg` is false for `dev2` → the dev1 vlc leg SKIPs (never a
  false stale-page); `require_tools sshpass` in the lineup watchdog is now conditional on the stream
  host. The existing Rust behavioral harnesses (`harness_avsync_heartbeat_alert_watchdog.rs` /
  `harness_avsync_lineup_alert_watchdog.rs`) that stub a fake `sshpass` binary are PINNED to
  `AVSYNC_HEARTBEAT_HOST=stream` (they exercise the retired path); the dev2 host selection is unit-
  tested in `tests/python/test_avsync_heartbeat_host.py`.
- **Retiring the stream tasks:** `scripts/avsync-watchdog-install.sh --retire` (planner) prints the
  `schtasks /Change /TN <task> /DISABLE` plan for `avsync-watchdog`/`avsync-keepalive`/
  `avsync-vlc-monitor` (single-sourced in `avsync_disable_stream_tasks_cmds`). Tasks are DISABLED,
  never DELETED — re-enable them only if the dev2 measurer is ever unavailable.

## GOTCHA (#1331 review) — moving `av_sync_measure.py` to a NEW box makes it PING DISCORD ITSELF

`av_sync_measure.py`'s DEFAULT alert delivery (`deliver_alert → notify_airuleset`, fired whenever
`|offset| >= --threshold-ms`, default 60ms) shells out to `AIRULESET_NOTIFY` (default
`~/devel/airuleset/airuleset.py`). The retired stream-box `avsync-watchdog.ps1` gated Discord behind
an opt-in webhook FILE, so moving the measurement to dev2 — which HAS `~/devel/airuleset/airuleset.py`
installed — silently turned that gate into a live self-ping: on exactly the desync events the system
cares about, dev2 would post to Discord itself, DUPLICATING the dev1 watchdog alert and violating the
"NO Discord on dev2 — delivery is the dev1 watchdogs' job" contract + the owner's near-zero-Discord rule.
The measurer SHELL had no Discord; the measurement PASS did. **Fix, and the rule for moving ANY
av_sync_measure.py / airuleset-notify-capable tool to a box where delivery is NOT that box's job:
neutralize it with `AIRULESET_NOTIFY=<empty script>` on the subprocess** — `avsync-measure-dev2.sh`'s
`run_measure` runs it with `AIRULESET_NOTIFY="$MEASURE_NOTIFY_BIN"` (default `/dev/null` → `python3
/dev/null notify …` is a no-op) and never passes `--webhook`. Do NOT rely on `airuleset.py` being absent
on the target — it is present on every managed box. A fresh-context review caught this; a self-review
missed it.

## GOTCHA (#1331) — a NEW default `AVSYNC_HEARTBEAT_HOST` breaks the fake-`sshpass` harnesses

The behavioral Rust harnesses (`harness_avsync_{heartbeat,lineup}_alert_watchdog.rs`) stub a fake
`sshpass` BINARY on PATH and run `main()`. Flipping the default heartbeat host to `dev2` (plain key-auth
`ssh`, no sshpass, no vlc leg) means a default-host run would bypass the fake `sshpass` and attempt a
REAL, reachable ssh to dev2 (non-hermetic) AND skip the vlc leg. Fix: PIN those harnesses to
`AVSYNC_HEARTBEAT_HOST=stream` (they exercise the retired path — the pin preserves intent, it does not
hide a regression) and cover the NEW default with its own tests (the pure host-selection funcs in
`tests/python/test_avsync_heartbeat_host.py` + one behavioral harness case stubbing a fake `ssh` with
host=dev2, asserting the leg is read and vlc SKIPed). General rule: when you flip a default that selects
a transport, pin every existing transport-stubbing test to the OLD default and give the NEW default its
own coverage — never leave the production default untested.

## Verified A/V report for the whole broadcast (issue 1331)

**The owner's ask (18.9.2026):** a live A/V-sync measurement must report that it VERIFIED (measured
continuously across the whole broadcast) and whether it FITS (a median verdict) — not a lone
unaggregated clip. On 17.9. a 90-minute live produced only TWO raw Discord messages, one at
`conf 3.2` (below the SyncNet usability floor `OFFSET_CONF_FLOOR`=4.0), with no "overené / sedí"
statement and no aggregation.

**Why the raw one-clip forward was removed.** The old `maybe_forward_verdict()` (issue 968) forwarded
the LAST heartbeat line to Discord on the dev1 5-min timer only when it matched `ZNIZ|ZVYS` (a
misalignment), with NO confidence gate. Against a ~90 s measurement cadence sampled once per 5 min
this reached Discord at most once per three clips, never showed an "A/V sync OK" verdict, and had no
verification statement — so a 90-minute live looked like "two measurements". It is REPLACED (not
supplemented) by the verified-SESSION report below; the separate `offset` ALARM arm
(`avsync_lineup.py` — a single confident out-of-band clip during a live → page) is untouched.

**The per-day durable log on dev2.** The heartbeat file holds only the LAST pass (overwritten every
~90 s), so `scripts/avsync-measure-dev2.sh` now ALSO appends every pass's `<epoch>\t<status>` record
as one row to `~/avsync/measurements-<venue>-<YYYY-MM-DD>.tsv` (per venue since issue 1441; the day is the LOCAL date of the pass epoch;
a single-`printf` atomic append; NEVER fatal — a failed append costs the report one sample, the
heartbeat contract is unchanged). The path + row builders (`avsync_measure_log_path` /
`avsync_measure_log_line`, the row byte-identical to the heartbeat record) live in the PURE
`scripts/lib/avsync-measure.sh`; the append I/O (`avsync_measure_append_day_log`) is in the
orchestrator.

**The session decider `scripts/avsync_report.py` (pure, the #1199 decider shape).**
`decide(rows, state, now_epoch) -> (messages, new_state)`, no I/O beyond the CLI wrapper. It IMPORTS
`OFFSET_CONF_FLOOR` (4.0) + `OFFSET_ALARM_MS_DEFAULT` (30) + `parse_offset` + `is_measured_heartbeat`
from `avsync_lineup.py` (single source of truth, never retyped). A SESSION starts at the first
`measured:` row after ≥ 600 s without one and ends when no `measured:` row follows for ≥ 600 s; a
clip is CONFIDENT when its status parses `AV offset ±N fr (±X ms) conf C` with `C ≥ floor` (a
`conf 3.2` clip is "nemerateľné", a `conf 5.4` clip is a verdict); the WINDOW verdict = the median
offset of the confident clips in the last 1200 s, needing ≥ 3 clips, SEDÍ when `|median| ≤ 30 ms`
else NESEDÍ with the operator sentence (`knob_advice`, issue 1591, below). `decide` is IDEMPOTENT — a re-run with the same rows emits nothing new (the
persisted state dedups). Times are Europe/Bratislava local.

**The message kinds (Slovak, phone-readable, each `📐 A/V …`), since issue 1441 (owner 28.10.2026:
"nech to nebol spam ale len podstatne hlasky ktore niecomu pomahaju"):**
- **FIRST VERDICT** — once, the first time the 20-min window holds ≥ 3 confident clips:
  `📐 A/V overené HH:MM (vysielanie): <the one sentence, issue 1591>`.
- **CHANGE** — each SEDÍ↔NESEDÍ flip after that, once; and a still wrong A/V once more after the
  operator changed the delay (the new target, issue 1591).
- **END** — at session end, only when the session posted a verdict or ran at least one window
  (a few-minute blip before the real broadcast has none):
  `📐 A/V počas vysielania HH:MM–HH:MM: obraz a zvuk sedeli.` / `… zvuk meškal za obrazom o X ms.`
- The 1st-clip START and the 20-min PERIODIC are gone (they were 52 of the 62 posts in 48 h).

**Only a production posts (issue 1441).** `scripts/lib/avsync-production.sh` decides per venue:
the rig venue (`AVSYNC_RIG_MODE_VENUE`, snv) by the cam2 painter rig mode (EVENT = yes, TEST = no),
every other venue (and snv when cam2 is unreadable) by its stream box streaming; `AVSYNC_PRODUCTION`
overrides (tests). The report passes `--production` to the decider, which latches a session as a
production once any pass inside it read yes/unknown (unknown never silences a broadcast); a session
read only as `no` posts nothing, not even its END. The same reading gates the heartbeat legs (a
confirmed stale leg in development logs `never a page`) and the lineup liveness + offset alarms
(an ALARM in development is downgraded to SUPPRESSED). The heartbeat page key is STABLE
(`avsync-<venue>-heartbeat-<leg>`, one page per incident). Replay of the real 26.–28.10. rows
(`tests/fixtures/avsync_report_1441/`): the PP event = 3 posts (NESEDÍ 40 ms, the change to SEDÍ
after the 140→100 ms fix, the END), the SNV TEST streams = 0 (57 before).

Low-confidence / UNMEASURABLE / no-signal rows are never verdicts, only counted (K nemerateľných).

**The dev1 `report` pass.** `scripts/avsync-heartbeat-alert-watchdog.sh` gained a `report` pass after
the heartbeat legs: fetch the rows newer than the cursor from dev2 over the existing key-auth ssh
(`AVSYNC_REPORT_FETCH_CMD` is the fetch seam the dry-run tests stub; else `ssh newlevel@<host>` cats
today's + yesterday's day files), run `avsync_report.py`, and post each returned line with the
EXISTING `post_discord_verdict` bot-API path (the ONE dev1-side delivery mechanism — never a second
Discord path; `--dry-run` logs `WOULD post`). The pass runs regardless of the heartbeat-leg probe
result (its fetch is independent). Volume is ~5–7 messages per 90-minute live (start, 4 periodic,
end, a change) BY DESIGN — the owner asked to SEE continuity — and the idempotent decider never
re-posts a repeated state. **Delivery is TRANSACTIONAL:** the decider runs against a COPY of the
report state, and the advanced state is committed to `avsync-report-state.json` only AFTER every
message in the pass was DELIVERED (`post_discord_verdict` returns 0 iff HTTP 200); a failed POST
DISCARDS the advanced state so the next pass re-derives + re-emits (a transient Discord outage never
permanently drops a verified message — the owner's original complaint), and `--dry-run` works on the
discarded copy so it never mutates the production state.

**Supervisor redeploy step.** Refresh the dev2 measurer with `scripts/avsync-dev2-install.sh
--install` on dev2 (it picks up the appended day-log write); the dev1
`avsync-heartbeat-alert-watchdog` unit picks up the new script + `report` pass on its next timer
pass — no unit change needed. Acceptance is the next live (the ticket stays `ops-wait`).

**Shared benefit.** The same session decider gives issue 1032 its per-live table of confident
SyncNet clips (the cross-check evidence) for free, and the per-day TSV on dev2 is the durable record
the E2E / av-step watchdogs can correlate against.

### GOTCHA (issue 1331) — removing a bash function from a watchdog ORPHANS its Rust harness tests + helpers → dead_code under CI clippy `-D warnings`

Deleting `maybe_forward_verdict` from `scripts/avsync-heartbeat-alert-watchdog.sh` (its Rust tests
in `tests/harness_avsync_heartbeat_alert_watchdog.rs` source the script and call the function
directly) means those tests must go too — and their removal cascades: any harness helper/const/
struct-field used ONLY by the deleted tests (`MEASURED_ZNIZ_BODY`, `run_main_with_fake_curl`,
`discord_last_call`) becomes `dead_code`, which CI's `cargo clippy --all-targets -D warnings` fails.
The net that catches it WITHOUT compiling: after the deletions, for EVERY remaining `fn`/`const`/
struct-field in the harness `grep -cE '\bNAME\b' <file>` must be ≥ 2 (definition + ≥ 1 use); a
helper left at 1 is dead. Keep a helper only if a SURVIVING test uses it (`discord_call_count` stayed
— `dry_run_never_calls_notify` still asserts it; `discord_last_call` went — nothing did).

### GOTCHA (issue 1331) — a new `report` pass makes the EXISTING behavioral harness tests invoke the fake `python3`/`ssh` stubs, inflating `notify_call_count`

The dev1 watchdog's behavioral Rust tests stub a fake `sshpass`/`ssh` (returning a heartbeat body)
AND a fake `python3` (logging `CALLED` to the notify marker) on PATH. Adding a `report` pass that,
by default, ssh-fetches rows (the fake ssh returns the heartbeat body as "rows") and then runs
`python3 avsync_report.py` (the fake python3 intercepts) silently INFLATES `notify_call_count`,
breaking `both_legs_fresh_never_alerts` etc. Fix: neutralize the report pass in every non-report
test via the `AVSYNC_REPORT_FETCH_CMD=true` seam (a `true` fetch → no rows → the pass returns before
touching python) — added as a DEFAULT in the shared `run_bash_body_with_env`, AND explicitly in the
two tests that build their OWN `Command` (`empty_probe_output_...`, `dev2_host_reads_...`). General
rule: when a watchdog gains a NEW pass that shells out, add an env seam that no-ops it and set that
seam in every pre-existing behavioral test that isn't testing the new pass.

# One measurement + one pair of alarms PER VENUE (issue 1441)

Owner rulings 15.10.2026 (issue 1441): one unified PP/SNV solution ("pozadujem aby sa budovalo jednotne
riesenie pp/snv ... aj lipsync ai detektor za stream obs"), Linux is the standard ("linux je main
standard"). The SyncNet measurement, its heartbeat alarm and its line-up/offset alarm now cover every
venue's stream, SNV and PP today, from ONE table.

## The venue table -- `scripts/lib/avsync-venues.sh`

- One row per venue, `venue|box|host|key`. Accessors: `avsync_venue_rtmp_url`, `avsync_venue_ws_host`,
  `avsync_venue_box`, `avsync_venue_label` (`SNV`/`PP`), `avsync_venue_heartbeat_file`,
  `avsync_venue_video_input` (issue 1591, below), `avsync_selected_venues` (`AVSYNC_VENUES`
  narrows), `avsync_watchdog_venues HOST`.
- **Derived, never typed.** A Linux stream box = a fact file `scripts/strih-boxes/<box>.env` with
  `STRIH_ROLE=stream` (venue = `STRIH_VENUE`, stream key = the box name, the issue-1436 convention). It
  is parsed with the loader's own `strih_box_parse_file`, never sourced. The hand-built Windows
  stream-snv is the ONE declared row (`snv|stream-snv|obs-e2e-test`) until it moves to the Linux stream
  role; its fact file then wins and the stale declared row is named on stderr.
- **The host is the obs-fleet row host, NOT `STRIH_IP`.** `stream-pp.env` `STRIH_IP=10.77.8.204` is
  the on-box address: :1234 / :4455 answer on it from neither dev1 nor dev2 (measured 15.10.2026),
  while `stream-pp.remote.lan` (10.76.8.204 through companion-pp) answers from both. The fleet row is the
  repo's single "how a dev box dials a box" source (`.claude/rules/obs-fleet-list.md`).
- RTMP endpoint convention `rtmp://<host>:1234/live/<key>` (`AVSYNC_RTMP_PORT` / `AVSYNC_RTMP_APP`):
  SNV = `rtmp://10.77.9.204:1234/live/obs-e2e-test` (byte-identical to the old fixed URL), PP =
  `rtmp://stream-pp.remote.lan:1234/live/stream-pp`.
- `AVSYNC_VENUE_TABLE` overrides the whole table (test / ops seam, like `OBS_FLEET`). Every row is
  validated with spelled-out ASCII sets; a malformed row is dropped with a named stderr line. A new
  venue = a stream-role fact file + an obs-fleet row, no edit here.
- **Derive it once per pass:** `avsync_venue_table_load` (in the caller's own shell, never inside
  `$(...)`) caches the rows for the inputs they came from; every later accessor reuses them, also in a
  subshell, so its warnings print once. The watchdogs, the measurer and the installer call it.
- `AVSYNC_VENUES` is split with `read -a` (never glob-expanded: a `*` names no venue).

## dev2: one template instance per venue

- `avsync-measure-dev2.sh --venue <venue>` (default `snv`, the old single unit's venue) via the
  template `systemd/avsync-measure-dev2@.{service,timer}` (`@snv`, `@pp`; 90 s `OnUnitInactiveSec`,
  `TimeoutStartSec=600` = grab + a wait for the other venue + its own run).
- Per-venue files: heartbeat `~/.camera-box/avsync-watchdog-heartbeat-<venue>.txt`, clip
  `live-clip-<venue>.mp4` (a shared clip name would let one instance grab over the other's), day log
  `~/avsync/measurements-<venue>-<day>.tsv` (two venues' broadcasts must never merge into one report
  session).
- **One SyncNet run at a time on dev2:** `run_measure` takes the shared flock
  (`avsync_measure_lock_path`, in the clip dir), waiting up to the 180 s cap for the other venue's run;
  past that the heartbeat carries `ERROR: SyncNet lock busy ...` (never two models on the GPU at once).
  The lock fd is inherited by the python run, so a run outliving the function still holds it. A
  missing `flock` is an ERROR status, never a silent unlocked run (`--check` probes it).
- **SNV compatibility symlink:** the legacy venue writing its default heartbeat keeps
  `~/.camera-box/avsync-watchdog-heartbeat.txt` as an atomic relative symlink to its per-venue file
  (replacing a regular file the old unit left), so a dev1 watchdog that predates issue 1441 keeps
  reading SNV during the rollout. An explicit `--heartbeat` path never gets one. Remove it (and
  `AVSYNC_LEGACY_HEARTBEAT_VENUE`'s link role) once dev1 runs the venue-aware watchdogs everywhere.
- `scripts/avsync-dev2-install.sh --install` ships the measurer + `LIB_FILES` (avsync-measure,
  avsync-venues, obs-fleet, strih-box-facts) + `scripts/strih-boxes/*.env`, retires the single
  `avsync-measure-dev2.timer` (disable + unit files removed) and enables one timer per venue
  (`dev2_enable_remote_cmd`). Adding a venue = re-run `--install`.

## dev1: both watchdogs loop the venues

- `avsync-heartbeat-alert-watchdog.sh` and `avsync-lineup-alert-watchdog.sh` run their pass once per
  `avsync_watchdog_venues` venue (the retired Windows `stream` host = the legacy venue only).
- **AWAY:** a venue whose stream box fails `obs_fleet_poll_now` (a traveling box that is not home) is
  logged `<venue>: AWAY ... never a page`; its heartbeat and stream state are not read (the issue-1001
  doctrine). Its pending confirm/throttle state stays as it is for when the box returns, so the first
  ALARM pass after the return can act at once. stream-snv is `always`, stream-pp `traveling`.
- **The REPORT pass runs for an AWAY venue too** (review round 1): it reads only dev2's day logs, and a
  traveling box shut down right after its broadcast is AWAY by the time the END message is due (600 s
  without a measured row). Gating it would deliver the END days later, with old times.
- **A table that watches less than it must PAGES** (`avsync_venue_table_problem`): nothing selected,
  or (with no `AVSYNC_VENUES` narrowing) no legacy-venue row. The heartbeat watchdog pages it once
  under the stable key `avsync-venue-table`; the lineup watchdog only logs it. A production-critical
  alarm never fails open by silently watching nothing.
  The lineup `--assert` is NO-GO on a table problem (review round 2: never GO on the venues left
  while one goes unwatched). The table cache is never inherited: sourcing the lib unsets it.
- **The legacy venue falls back to the old single files on dev2:** its heartbeat read is
  `{ cat <per-venue> || cat ~/.camera-box/avsync-watchdog-heartbeat.txt; }`
  (`avsync_venue_dev2_legacy_heartbeat_remote_path`), and its report reads the old
  `measurements-<day>.tsv` too (the decider sorts and dedups rows by epoch). So SNV never pages stale
  whichever of dev1 / dev2 is upgraded first. PP has no old file.
- **The report state moves once:** the legacy venue seeds its work copy from the pre-issue-1441
  `AVSYNC_REPORT_STATE_FILE` while `<base>-snv.json` does not exist, and removes the old file only
  after the per-venue file was committed (`--dry-run` never moves it). No START re-post on the rollout.
- Env knobs that changed meaning: `STREAM_OBS_WS_HOST` is no longer read (each venue's OBS-WS host
  comes from the table); `AVSYNC_HB_DEV2_WATCHDOG_PATH` is only the default of a no-venue caller of
  `avsync_heartbeat_linux_probe_cmd`; `STREAM_IP` (the retired Windows host) defaults to the legacy
  venue's table host. No dev1 unit or drop-in set any of them (checked 15.10.2026).
- **Keys:** state `<venue>_<leg>_*`, `<venue>_lineup_*`, `<venue>_offset_*`; report state
  `<AVSYNC_REPORT_STATE_FILE base>-<venue>.json`; dedup `avsync-<venue>-heartbeat-<leg>` (bucketed),
  `avsync-<venue>-lineup-liveness`, `avsync-<venue>-offset-stream` (bucketed),
  `avsync-<venue>-lineup-preflight-nogo`. The SNV keys changed once on the rollout (one fresh card).
- **Every page and report post names the venue** (`[PP]`, `[SNV] 📐 A/V overené ...`).
- `--assert` sends ONE Discord test-ping and grades every home venue (`[SNV] GO ...` /
  `[PP] NO-GO ...`); exit 1 on any NO-GO or when no venue's box is home.
- The report fetch seam `AVSYNC_REPORT_FETCH_CMD` receives the venue as `$1`.

## Rollout order (supervisor) -- dev2 FIRST, before the merge reaches dev1's checkout

The dev1 units run straight from `~/devel/camera-box`, which fast-forwards at session start. SNV is
safe in either order (the fallback above). PP is not: with the PP box home, a dev1 that reads
`avsync-watchdog-heartbeat-pp.txt` before dev2's `@pp` instance wrote it pages PP stale
(production-critical, re-pinged). So run `scripts/avsync-dev2-install.sh --install` from the lane
branch (or right at the merge), see one heartbeat per venue on dev2 (~2 min), then let dev1 pick up
the new watchdogs. A live read-only `--dry-run` with scratch state files (`AVSYNC_*_STATE_FILE`)
before dev2 was installed showed both venues stale (15.10.2026, before the SNV fallback existed).

**Measured content can be older than the heartbeat.** The freshness gate runs on the grab, BEFORE a
pass may wait up to the 180 s cap for the other venue's SyncNet run, so the clip a heartbeat reports
can be ~3.5 min old when both venues measure at once. The verdict line's own `[stamp]` is the
measurement time.

## Tests

`tests/python/test_avsync_venues_1441.py` (the table), `test_avsync_measure_venue_1441.py` (the
measurer per venue, the symlink, the flock, the template, the installer),
`test_avsync_watchdogs_venues_1441.py` (both watchdogs, a fake dev2 `ssh` answering per venue from the
remote command, `OBS_FLEET_HOME` pinning which traveling box is home). The Rust behavioral harnesses
pin `AVSYNC_HEARTBEAT_HOST=stream` (legacy venue only) or the PP box away, so they stay off the network.

# The A/V message = one sentence, the knob is the program VIDEO delay (issue 1591)

On 12.12.2026 the operator read `ZNIZ 'mbc' sync offset o 120` and moved the program video delay the
wrong way on air (893 -> 773). The issue-1459 audio knob is gone: the audio keeps its delay for the
sample resend reserve, the operator always turns `JXS PGM src`.

- **The text** (`knob_advice(offset_ms, knob_input, current_ms)`, byte-identical in `av_sync_measure.py`
  (standalone on dev2) and `avsync_lineup.py`, which `avsync_report.py` imports):
  `Zvuk mešká za obrazom o 120 ms: na stream OBS treba PRIDAŤ 120 ms oneskorenia obrazu „JXS PGM src“,
  z 893 ms na 1013 ms.` / `Obraz mešká za zvukom o 80 ms: … UBRAŤ 80 ms …, z 893 ms na 813 ms.`
- **The sign:** SyncNet `offset = vshift - argmin`, image i matches audio i - offset: + = audio leads, - =
  the sound is late. A larger `genlock_latency_ms` shows an OLDER frame = the picture later. So
  `target = current - offset`. Never edit it without `tests/python/test_avsync_message_1591.py`.
- **No guessed target:** the current value comes from the OBS pager state (`obs_onair_change.read_pin`,
  `--pins-state/--pins-box`, obs-loss-watchdog.md). Not readable or older than 5 min = the message says
  so and gives only the change; a target outside 3..2000 ms is never proposed.
- **A clip from before a delay change never counts** (`KNOB_SETTLE_S` 240 s after the last change: the
  dev2 record is written after the grab and SyncNet). Old clips + the new value would ask for 1133
  after a correct 893 -> 1013. Same rule in the report, the END and the lineup offset alarm.
- **The knob input** = `avsync_venue_video_input VENUE`: `JXS PGM src` when the box fact
  `STRIH_JXS_PROGRAM_PORT` is a port, else `NDI 2ME PGM`. dev2 prints the same sentence without a value
  (it cannot know it); dev1 never copies the dev2 text.
- "neistota" is added only when the window's clips spread over more than 80 ms (two SyncNet frames).
- **Rollout:** re-run `scripts/avsync-dev2-install.sh --install` from the merged checkout (it ships the
  measurer, `av_sync_measure.py`, the libs and the fact files; the template unit needs no change).
  Until then dev2 logs the old text; no dev1 message uses it.
- Tests: `tests/python/test_avsync_message_1591.py` (text, sign), `test_avsync_knob_advice_1459.py` (plumbing).
- **Sourcing the measurer in a test:** `avsync-measure-dev2.sh` parses its own argv even when sourced,
  so a `bash -c 'script' harness A B` that passes values as positional args must take them first and
  `set --` before the `.` line (else `unknown arg`, exit 2).

## Router entry (moved from CLAUDE.md, issue 1552)

- Stream-box avsync watchdog + VLC monitor + dev1 heartbeat alert (Task Scheduler keep-alive idiom, generalizing the dev1-side alert topology to a heartbeat FILE, the multi-file-one-ssh-call `type ... & echo SEP & type ...` trick, bounding an external call by what needs killing, #812/#807; issue 1441: the dev2 SyncNet measurer + both dev1 alarms PER VENUE from the ONE table `scripts/lib/avsync-venues.sh` -- stream-role fact files + the declared Windows stream-snv row, dial host = the obs-fleet row never STRIH_IP, template `avsync-measure-dev2@<venue>`, one SyncNet run at a time (flock), SNV legacy heartbeat symlink, AWAY venue never pages, `avsync-<venue>-` keys, dev2 installed BEFORE dev1) → `.claude/rules/avsync-monitoring.md` (auto-loads on its `paths:`)
