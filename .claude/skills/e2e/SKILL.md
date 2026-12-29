---
name: e2e
description: Test and event mode of the rig (rig-mode.sh), the QR painter on cam2, and where the release test of the whole path runs (dcontroller). Load when switching the rig, checking for lost frames, or making a zero-loss claim.
---

# Measuring the rig

**The release test runs at dcontroller** (since 2.4.1, 12/2026): it records the program on both boxes, sends it to
YouTube, reads every frame and every audio sample, and holds the rig for about 30 minutes. Text:
https://github.com/zbynekdrlik/dcontroller/blob/main/rig/README.md. A release of this repository waits for its
verdict (`scripts/release_test_gate.py`, job `release-test` in `ci.yml`). It measures what RUNS on the rig, so
deploy first. Our old test (`recording-e2e.sh`, `full-path-e2e.yml`, the soak, the restart matrix) is gone; the
names in the texts below explain why a thing is as it is. The reading of the pictures belongs to vstack.

- **Bar:** zero lost and zero repeated frames, zero lost audio samples, picture and sound in step. Judged from
  the RECORDING of the program, never from a tap of the network.
- A quick look without a test: the counters of the boxes over HTTP (`:8899` status of the OBS boxes, vswitcher
  `/api/status`, `:8893` of a camera), read twice and compared.
- A measurement never costs a frame: no ssh and no journal read on a camera while it is measured or on air.

## Rig TEST / EVENT Mode Switch (#247) — `scripts/rig-mode.sh`

THE deterministic, single-source-of-truth switch between TEST mode (QR/E2E measurement) and EVENT
mode (clean prod broadcast). Replaces the ad-hoc, context-dependent switching that caused #246 — a
burn left ON in the prod **Machine** env painted QR on the LIVE broadcast, and genlock left in a test
state. The settings below are PINNED in the script; do NOT improvise them.

Run from dev1 (ssh to the cam boxes is ALLOWED; ssh to strih/stream also WORKS as of #701, but
driving/verifying a live GUI OBS action is exactly what the win-* MCP is for, so the OBS side
is PRINTED as the exact step to paste into the box's win-* MCP Shell — the WS burn toggle
`obs_burn_filter.py add|remove` and, only if OBS is wedged, the env-free
`launch-obs-genlock.sh --box {strih|stream} --force` relaunch):

```bash
scripts/rig-mode.sh test     # rig INTO test mode (paint QR + print OBS burns-ON step)
scripts/rig-mode.sh event    # rig BACK to clean broadcast (stop QR + print OBS burns-OFF step)
```

**TEST mode (pinned):**
- **cam2 (10.77.9.62):** free /dev/fb0 WITHOUT killing capture+emit (#291). cam2 does THREE
  independent things — DISPLAY (`--display` → /dev/fb0/HDMI), CAPTURE (/dev/video0) and EMIT (NDI to
  strih); ONLY display grabs fb0. So TEST mode installs a TRANSIENT systemd drop-in
  (`/run/systemd/system/vcapture.service.d/zz-rig-test-no-display.conf` — overrides ExecStart to
  run camera-box WITHOUT `--display`) then `daemon-reload` + `restart camera-box`: display output
  stops (fb0 freed) while capture+emit KEEP RUNNING → **cam2 stays a measurable camera in test mode**
  (the old `systemctl stop vcapture` killed all three and wrongly dropped cam2). The drop-in lives
  in /run (tmpfs) so a reboot auto-reverts; EVENT mode removes it. The unit's Restart=always now
  respawns the no-display command, so a restart can never re-grab fb0. → launch the painter
  `frame-probe --paint-only --dual-qr --qr-size 700 --paint-fps 60 --duration-secs N` (700px = the
  validated vernier; --paint-fps 60 matches the 60fps capture, #290), PID → `/run/rig-painter.pid`. Painter binary = `/usr/local/bin/frame-probe` from the CI
  `probe-tools-linux-amd64` artifact (`gh run download <run> -n probe-tools-linux-amd64` → scp to
  cam2); TEST mode **FAILS LOUD** if it is absent. For a measurement run add `PAINTER_EXTRA_FLAGS="--wall-clock --run-id <N>"`.
- **cam1 (10.77.9.61):** NOT reconfigured — runs its DEPLOYED service (already 30 fps / certified v4l2
  saturation=0 contrast=75), the recording convention.
- **strih + stream OBS:** the measurement burn is toggled ON over OBS WebSocket — **NO relaunch,
  NO env**: `rig-mode.sh test` runs `scripts/obs_burn_filter.py add` on both boxes (per-source
  `genlock_burn=true`; the QR EFFECT filter is always registered, the bool gates its render). The
  burn run_id is fixed by the box role — strih 911002 (bottom-left) / stream 911004 (bottom-right) —
  NOT env. Relaunch the box's OBS only if it is wedged or pass-through:
  `scripts/launch-obs-genlock.sh --box {strih|stream} --force` (env-free; genlock latency is the
  build const, floor 3 ms). Then confirm the stream program is the `Development` scene (issue 1380:
  the production scene `PRO` nested in it; owner hard rule: our tooling NEVER programs `PRO`, EVENT
  leaves the stream program alone — `.claude/rules/stream-development-scene.md`) + native-1080p
  recording (#225).

**EVENT mode (pinned — the #246 guard):**
- **cam2:** stop the painter via its PID file (NOT `pkill -f frame-probe` — a shell whose cmdline
  contains "frame-probe" would self-kill; `pkill -x frame-probe` is the safe fallback) → REMOVE the
  transient no-display drop-in TEST mode installed (#291) → `daemon-reload` + `restart camera-box`
  (a `restart`, not a bare `start`, since TEST mode reconfigured rather than stopped it) → verify
  active + `--display` restored (re-holds /dev/fb0).
- **strih + stream OBS:** the measurement burn is toggled OFF over OBS WebSocket — the #246 guard,
  **NO relaunch, NO env**: `rig-mode.sh event` runs `scripts/obs_burn_filter.py remove` on both
  boxes (per-source `genlock_burn=false`; the EFFECT filter stays registered, pass-through — no QR
  on the live broadcast). PROD genlock latency is the per-source DistroAV UI int (prod=3 ms),
  unchanged by the burn toggle.

**Burn run_ids are the single source of truth** in `vstack:cambox/src/probe/recording_latency.rs`
(`BURN_RUN_ID_STRIH=911002`, `BURN_RUN_ID_STREAM=911004`, `BURN_RUN_ID_CAM1=911001`), mirrored by
the box host role in `scripts/obs_burn_filter.py`. **Post-#257 there is NO `OBS_BURN_*` env at
all** — the burn is the per-source `genlock_burn` bool flipped over OBS WebSocket, so the old #246
`OBS_BURN_*`-in-Machine-scope contamination (a stray env surviving a reboot and painting QR on the
live broadcast) is structurally impossible. The #246 guard is now a WS-STATE read: EVENT mode
asserts `genlock_burn=false` on the program inputs (`obs_burn_filter.py check`) and the harness
cleanup verifies it. The cam-box root pw is `$CAM_PW` (dev-rig LAN default, as in the sibling e2e
scripts — override from your password store).

**EVENT-mode CONTRACT — the machine-checkable assert phase `rig-mode.sh event` now runs
AUTOMATICALLY (#721/#722/#723/#724 — no manual supervisor checklist to remember):**

The 2026-07-12 near-broadcast incident (#721): a worker left a painter running under a RENAMED
binary (a copy of `frame-probe` at `/usr/local/bin/cam2-painter`, `--duration-secs 86400`), and
`rig-mode.sh event` + a manual supervisor checklist BOTH said "clean" while a QR was live on air —
the user caught it by EYE. So EVENT mode no longer trusts a process/flag check or anyone's memory:
after the burn-off + painter-stop above, `do_event` runs the rig-test LEDGER cleanup then the
8-item `event_mode_assert` (→ `scripts/event_assert.py`, the pure decision; since issue 1380 it
also prints the stream program scene as a report-only line, never an item), fails LOUD on any
item, and posts a Slovak confirmation to the owner's Discord thread on BOTH pass AND fail (#724).
The two decisive additions this ticket demanded, which a supervisor must expect to see run:

- **Fleet paint-process sweep (item 1 — catches a RENAMED painter).** `event_mode_assert` runs a
  `pgrep -f -- --paint-only` count on EVERY fleet box (cam1 + cam2 + every camera in
  `camera_active_secondary_set`), via `scripts/lib/event-assert.sh::event_assert_fleet_check_cmds`.
  It is a PATTERN match (any `--paint-only` process), never a bare `frame-probe` name match, so a
  renamed binary CANNOT sail through; `event_assert.py::paint_processes_ok` fails the CONTRACT on
  ANY box reporting >0. (The pattern is base64-encoded in the remote script so the checking shell's
  own cmdline never self-matches — the `pkill -f` self-kill footgun this rig avoids everywhere.)
  The rig-test LEDGER cleanup (`event_mode_ledger_cleanup`, #723) additionally terminates every
  test-registered painter/burn/override — SIGTERM → bounded SIGKILL → the #660 clean-paint `/dev/fb0`
  fallback when a KILL was needed (clears a SIGKILLed painter's frozen DRM frame) — so a renamed
  binary can't hide from the KILL either.
- **PIXEL proof (item 2 — the decisive check the eye caught).** `scripts/qr_screenshot_check.py`
  screenshots strih's 4 canonical camera scenes ("Cam 1".."Cam 4") over OBS WS (`GetSourceScreenshot`)
  and QR-decodes the ACTUAL rendered pixels (`cv2.QRCodeDetector.detectAndDecodeMulti`).
  `event_assert.py::pixel_proof_ok` fails CLOSED — a screenshot/decode failure counts as FAIL, never
  "checked nothing, found nothing". Only reading the real pixels catches a QR genuinely on air.

The remaining 6 CONTRACT items: burns OFF on every measurement-burn target (the exhaustive
`obs_burn_filter.py sweep-check` across strih+stream+imag, fail-closed on an un-enumerable box); no
active recordings/streams on strih+stream; services healthy (all cameras active) + NO stray test
units (incl. the transient `cam2-painter-deadman*` timer, #1075 — a stray deadman resurrects the
painter on air within ~5 min); stream PGM latency == the calibrated value; NDI mapping correct
(#399); and test artifacts cleared. All 8 aggregate to one PASS/FAIL in `event_assert.py`.

## QR painter on/off for ANY frame-loss verification — USE rig-mode.sh (don't fumble it)

The dual-QR painter on cam2 is REQUIRED for every frame-loss / sync verification (it's the optical
tick the cameras film). Without it the cameras show only the operator view → NOTHING decodes (a
blank/operator capture is NOT "the QR is broken/overexposed" — the QR simply isn't painted).

- **Turn QR ON:**  `scripts/rig-mode.sh test`   → switches cam2 (.62) camera-box to no-display
  (frees /dev/fb0, KEEPS capture+emit — #291) + launches `frame-probe --paint-only --dual-qr
  --qr-size 700` + toggles the genlock_burn ON.
- **Turn QR OFF (back to broadcast):** `scripts/rig-mode.sh event` → stops the painter (pidfile),
  removes the no-display drop-in + restarts camera-box on cam2 (--display restored), burns OFF.
  ALWAYS run this before a live event.
- In TEST mode cam2 (.62) PAINTS the monitor on fb0 AND its camera-box stays running in no-display
  mode (still captures /dev/video0 + emits NDI — #291), instead of being fully stopped. So cam2 is
  no longer auto-dropped as a camera in test mode. Whether cam2's emitted NDI actually carries the
  vernier QR depends on the rig HW (its /dev/video0 ShadowCast seeing the painted monitor via the
  split HDMI) — confirm that on the rig (decode cam2's NDI for the QR); the switch alone does NOT
  prove it. cam1/3/4 also film the QR as before.

**GOTCHA — check the painter with `pgrep -x frame-probe` (EXACT name), NEVER `pgrep -f frame-probe`.**
`pgrep -f` matches the whole cmdline → it matches YOUR OWN shell/ssh command that contains the string
"frame-probe" → false "painter still running / respawning" readings (cost real time 2026-06-28; the
rig-mode script header warns about exactly this self-match). Use `pgrep -x frame-probe` or
`ps -C frame-probe` to see the REAL painter process.

**4-camera sync measurement (content alignment, not just FIFO phase):** QR painter ON → screenshot
the strih "Multiview" scene (all cams in ONE frame = simultaneous) at high res → zxing-decode each
camera's cam2 painter `frame_id` → equal frame_id across cameras = they captured the same painted
instant = synced. Proven 2026-06-28: cam1/3/4 13/14 rounds spread 0, max spread 2 frames, at uniform
3ms latency. cv2 QRCodeDetector is too weak for the filmed QR — use zxing-cpp (`pip install
--break-system-packages zxing-cpp`). head_skew from the genlock FIFO audit is NOT content alignment.

## TOPOLOGY FACT — ONE camera + HDMI splitter feeds ALL cam boxes the IDENTICAL signal (owner-corrected 2026-07-10)

The optical leg is: cam2 paints its monitor → **ONE physical camera** films that monitor → the
camera's output goes through an **HDMI splitter** → EVERY cam box's USB capture card receives the
IDENTICAL video signal. There are NOT separate cameras per box. Consequences:
- A "per-camera optical degradation" (one box decodes, another doesn't) is IMPOSSIBLE as optics —
  the difference is always in the BOX (USB capture card, delivery rate, decode). Never claim
  lenses/focus/optics for a per-box decode difference (the #642 mistake: "cam1+cam3 optical read
  degraded" was actually both boxes' ShadowCast USB grabbers over-delivering ~62-64fps instead of
  60, creating source-side duplicate/corrupt frames; fixed by remote USB reset — unbind →
  `authorized` 0→1 → rebind, no physical access needed).
- Capture-rate health check first: `journalctl -u vcapture | grep Streaming:` — captured fps
  must be ≈ the configured rate (60). Over-delivery (62-64fps) = defective USB grabber state →
  USB-reset it (#656 prevention adds an automatic WARN + E2E preflight for this).

## Reporting Scope — NEVER Claim Partial as Full

"Done/working" for camera-box = full source→endpoint path (cam→strih OBS→stream OBS→endpoint).
NEVER label a loopback or a single hop as "E2E done/working".
State exactly which node/hop a result covers and what it does NOT prove.

**Backlog as of 2026-06-09:** #7 capstone gate, #8 clock sync (ROOT blocker), #9 CI runner,
#11 60fps terminal bar, #20 cam2 drop, #21 strih→stream loss, #22 OBS cleanup,
#23 per-hop latency gate, #24 cam1/3/4 coverage, #25 notify-on-red, #26 audio scope.

File discovered work as GitHub issues immediately, without asking.

## GOTCHA — ad-hoc `record --action start` outside the harness MUST carry a bounded stop (2× live incident, 2026-07-10)

Both overnight "mystery" recordings that RIG_BUSY-deadlocked the #647 CI gate were OUR OWN: OBS
logs pinned each `Recording Start` to a WebSocket client from dev1 (10.77.9.165) — once during a
worker's live [0/8]-gate verification window (03:07), once at another worker's session start
(04:40). Nobody at the rig touches recording (owner's standing statement). `recording-e2e.sh`'s
cleanup trap now stops ONLY recordings the harness itself started (#649 flags) — which means an
AD-HOC `obs_phase2.py record --action start` (outside the harness) is covered by NOTHING. Rule:
never fire an ad-hoc StartRecord without an explicit bounded stop in the SAME session (foreground
sleep → StopRecord, or an armed re-check), and always StopRecord before ending a session that
started one. A leftover recording blocks every subsequent CI gate run as RIG_BUSY until someone
manually diagnoses it (rig-busy-gate.sh now prints per-box timecode + stray-vs-broadcast hints,
#649 item 3).

## obs_phase2 ops + cleanup MUST be timeout-bounded (#328) — a hung OBS op can strand a cam device

**`obs_phase2.py` `_rpc` had NO overall wall-clock deadline (the #328 ~28-min hang).** Its read loop
drains op-5 EVENTS until the matching op-7 response; while OBS renegotiates an NDI source it FLOODS
events, so every `recv()` keeps succeeding within the 10s socket timeout yet the response never
arrives → the loop spins forever (a healthy WS, not a dead one). Now bounded by **`OBS_OP_TIMEOUT_S`
(default 60s, env-overridable)** via the pure `_rpc_timed_out(elapsed, timeout)` helper; past the
deadline `_rpc` raises `TimeoutError` (fail loud — non-zero exit for prod-scene/setup/switch, caught
+warned inside teardown's best-effort guard). `ignore_err` suppresses a normal failed RPC but NEVER
the timeout (a hang is always fatal). If you add a legitimately-slow OBS op, raise the env knob — do
NOT remove the bound.

**`recording-e2e.sh` cleanup() FREES the cam capture devices FIRST, independent of OBS (#328/#281).**
The cam1/cam2 device restore (`pkill -9 -f 'camera-box-burn-'` → `rm -f /tmp/camera-box-burn-*` →
`systemctl restart vcapture`) leads cleanup(); the OBS record-stop/teardown runs AFTER, and EVERY
cam ssh + EVERY `obs_phase2.py`/`obs_burn_filter.py` call is wrapped in `timeout`
(`CLEANUP_SSH_TIMEOUT`=30s, `OBS_CLEANUP_TIMEOUT`=90s, env-overridable). Reason: in the #312 run the
OBS teardown ran first and hung, so the trap never reached the cam1 restore and the #174 burn binary
kept holding /dev/video0 → prod camera-box crash-looped ("Device or resource busy"). Guards:
`tests/harness_recording_e2e_cleanup_resilient.rs` (cam-free-before-OBS ordering + every OBS call
timeout-bounded + pkill -9), `tests/python/test_obs_phase2_timeout.py` (the pure deadline helper).
**Any NEW blocking obs-websocket/ssh call in a cleanup/trap MUST be timeout-wrapped and ordered after
the cam-device free.**

**GOTCHA — `gh run cancel` on an ALL_CAMBOX run can cut the cleanup trap off MID-LOOP, before it
reaches every cambox (2026-07-12, #709 dispatch).** The bounded-per-step timeout guards above
protect against a HUNG step, but a GitHub Actions **cancellation** kills the whole runner PROCESS
directly — it does not wait for a bash trap's SEQUENTIAL per-cambox loop (`pkill -9 -f
'camera-box-burn-'` → restart, once per active box in `CAMBOX_SWEEP`) to finish all six iterations.
Live incident: cancelling a redundant (docs-only, no new verification value) ALL_CAMBOX run mid-sweep
left `camera-box-burn-cam3/4/5/6` still holding their video devices and those four boxes'
`vcapture.service` crash-looping ("Device or resource busy") — cam1/cam2 were ALREADY restored
(cleanup had reached them before the cancel landed), the burns were left ON on every strih NDI input
(visible-QR risk on a live broadcast), and cam2's own `vcapture.service` was ALSO crash-looping on
`/dev/video1` from a stray `camera-box-burn-cam2-*`. **Whenever you cancel an ALL_CAMBOX (or any
multi-cambox) run, do NOT trust the cancellation to have finished cleanup — explicitly re-verify
EVERY cambox** (`ps aux | grep camera-box-burn` + `systemctl is-active vcapture` on all 6 boxes),
EVERY strih NDI input's burn state (`obs_burn_filter.py check` on `NDI cam1`..`NDI cam6`, not just
the default program source), and the rig-busy-check, before considering the rig clean. Fix pattern:
`pkill -9 -f 'camera-box-burn-'` + `rm -f /tmp/camera-box-burn-*` + `systemctl restart vcapture`
per stray box, `obs_burn_filter.py remove` per stray-burn input.

**#712 (2026-07-12) — the cam3/4/5/6 loop is now PARALLEL, shrinking (not eliminating) this
window.** `cleanup()`'s cam3/4/5/6 restore now backgrounds all 4 boxes' ssh restores at once and
waits for them via `scripts/lib/cambox-parallel-restore.sh`'s `cambox_parallel_wait_and_report`, so
the loop's wall-clock is bounded by the SLOWEST single box instead of the SUM of 4 (a real
functional timing proof lives in `tests/harness_cambox_parallel_restore_712.rs`). This makes a
cancellation landing mid-loop far less likely, but a SIGKILL can still land inside the shorter
window — the manual re-verify steps above (`ps aux`/`systemctl is-active`/`obs_burn_filter.py
check`/`rig-busy-check` on EVERY box) are still the correct backstop after any cancelled
ALL_CAMBOX run, never assume the parallelization alone makes cleanup atomic.

**#713 (2026-07-12) — extended to ALL 6 boxes (cam1 + the cam3/4/5/6 loop + cam2/painter, one
shared `CAMBOX_PARALLEL_PIDS`/`LABELS` group, ONE `cambox_parallel_wait_and_report` call at the
end) — but this ALSO concentrates more simultaneous outbound ssh sessions from dev1, and tripped
the pre-existing `#675` SSH-connection-contention condition on the very first live run after it
shipped (all 6 boxes hit "restore failed/timed out" within ~2s of the group launching — too fast
for a genuine 30s timeout, consistent with an immediate connection-level rejection, not 6
independent hangs).** The rig ended up fully healthy anyway — the SEPARATE, unaffected `#684`
FINAL-verify pass (sequential, still runs after the parallel group) caught every box not-yet-
active and its own `#675` one-retry mechanism recovered all 6. **Lesson for the next widening of
this parallel group (or any similar N-way ssh fan-out from dev1 to the cam fleet): concentrating
MORE simultaneous outbound connections trades a smaller cancellation-stranding window for a HIGHER
chance of tripping `#675`'s connection contention on a normal (non-cancelled) exit — both are real
trade-offs, not free.** Filed as `#715` (root cause + a stagger/sshd-limit fix are NOT yet
investigated — a fresh gate-run's cleanup log is the way to check: grep for `WARNING #712 ...
failed/timed out` immediately after `#328 FREE cam1/cam2 capture devices FIRST`; its absence, or a
much smaller fraction of boxes hitting it, is the signal a fix landed).

## `_assert_program_nonblack` can false-positive on dim (not black) production content — #677

`obs_phase2.py`'s `_assert_program_nonblack` (the [4/8] black-frame self-check before
StartRecord) uses `OBS_NONBLACK_MIN_MEAN=20` as its floor — but that floor was tuned for the
#312 dual-QR TEST monitor scene specifically ("mean ~105 when settled" per its own code comment).
Calling `prod-scene` against ordinary production camera content that happens to be legitimately
dim (mean < 20, but with real bright pixels — peak 231 observed) reports FALSE "renders BLACK"
and aborts the run naming an NDI/genlock problem that doesn't actually exist. Confirmed live
2026-07-11 while investigating #627: 3/3 `prod-scene` calls against the idle stream box's normal
'PRO' scene false-failed the black-check, while the recording that followed each false-fail was
a healthy ~11MB file. Not yet fixed (filed as #677) — if you hit "renders BLACK" during a normal
(non-dual-QR-monitor) run, don't assume the source is actually dead; check the reported
`mean=`/`peak=` values first.

## A recurring bug class: `journalctl -u <unit> -n N` reads across a service RESTART, false-failing a preflight/gate on a stale line

`journalctl -u <unit>` is NOT scoped to the currently-running process instance — it spans the
unit's WHOLE history, so a bare `-n N` lookback can still contain a WARN/error line from a PRIOR
process instance that was just killed by a routine restart. This exact bug has recurred FIVE+
times in this codebase, each time as "a currently-healthy node/box false-fails a gate because the
gate read a stale line": DanteSync journal reads (#550/#591/#595/#607), the #679 log-throttle
variant that hit the DanteSync PTP-lock POSITION comparison (#686), and — live, 2026-07-11 —
`recording-e2e.sh`'s `[0/8]` capture-rate preflight (#656/#693): cam1's `vcapture.service` was
bounced by a routine `cleanup()` restart, and the OLD process instance's `#656 DEFECTIVE` WARN
(logged 2s before the restart) was still inside the NEW instance's `-n 200` lookback and false-
failed the **required merge gate**, even though the new process's own captured rate was already
healthy (confirmed live via a fresh `journalctl` read).

**The fix pattern, once you hit this**: scope the read to the CURRENT process instance —
`systemctl show -p InvocationID --value <unit>` gives the running instance's UUID;
`journalctl _SYSTEMD_INVOCATION_ID=<uuid>` returns ONLY that instance's lines, so a stale line
from a killed prior instance can never leak in again (see `scripts/lib/capture-rate-guard.sh`'s
`capture_rate_journalctl_cmd`, and `scripts/dantesync-gate.sh`'s HTTP-status-first fix for the
DanteSync variant, which sidesteps the journal entirely by preferring dantesync#47's own
`:8898/status` network endpoint). **Three more call sites have the SAME theoretical exposure but
no live incident yet — filed as #694, not fixed**: `scripts/deploy-fleet.sh` (emit-ok + fatal
checks), `scripts/verify-device.sh` (device acceptance), `scripts/upgrade-fleet-ndi.sh` (emit-ok
+ fatal checks). If ANY of those ever false-fails on a stale line, this is the fix pattern.

## GOTCHA — `timeout CMD` cannot invoke a shell FUNCTION (only an executable)

`timeout SECS win_ssh_run ...` (or any `timeout`-wrapped call to a sourced bash function like
`win_ssh_run`/`win_ssh_upload` from `scripts/lib/win-ssh-exec.sh`) fails with `timeout: failed to
run command 'win_ssh_run': No such file or directory` — `timeout` `execvp()`s its argument
directly; it never goes through the calling shell, so a shell FUNCTION (not a file on `$PATH`) is
invisible to it. This bites specifically when adding a NEW bounded win_ssh_run call somewhere that
didn't have one before (confirmed live, #748, run 29281776692) — every EXISTING sibling call in
`recording-e2e.sh` either has no `timeout` wrapper, or already routes through the fix below.

**Fix:** wrap in `bash -c`, re-sourcing the lib INSIDE that subshell (so bash, not `execvp`,
resolves the function):
```bash
timeout "$T" bash -c '. "$1"; win_ssh_run "$2" "$3" "$4" "$5"' _ \
  "$HERE/lib/win-ssh-exec.sh" "$USER" "$PW" "$HOST" "$PS_CMD"
```
(positional args after the placeholder `_` land as `$1`.. inside the `bash -c` script — avoids
quoting hazards from interpolating them directly into the script string.)

## GOTCHA — OBS-WS `StopRecord`'s RPC reply can race the mp4 muxer's own finalize (moov atom)

`obs_phase2.py record --host <box> --action stop` returns as soon as the `StopRecord` WebSocket
RPC replies with the file path — this is NOT proof the mp4 is fully written. Reading the file
(e.g. `ffmpeg -i <path> -af volumedetect`) less than ~1s later can hit `moov atom not found` /
`Invalid data found when processing input` — the muxer hadn't finished writing the trailing moov
atom + closing the handle yet. This is INVISIBLE on the real ~300s recording (plenty of natural
delay before `[7/8]`'s later download/decode) but bites hard on any SHORT probe recording read
immediately after its own stop (confirmed live, #748's audio-presence preflight, run 29282790031).

**Fix — a BOUNDED RETRY on the read** (same shape as the `[4c/8]` frozen-camera gate's
reconnect-race retry), NOT a longer blind sleep before the first read (`no-timeout-band-aids.md`):
a transient finalize-race clears within 1-2 retries (a 3s settle between attempts is plenty,
live-verified); a genuine failure (ffmpeg missing, wrong path) fails identically on every attempt
and still surfaces the same operator message once attempts are exhausted — the retry never masks
a real problem, only absorbs the transient one.

## GOTCHA — latentná GRUB zmena sa aktivuje až REBOOTOM; isolcpus = single-core OBS (#784, 2026-07-15)

`/etc/default/grub.d/98-imag-isolation.cfg` (isolcpus=2-11, z #484 experimentu 4.7.). KOREKCIA
PO OVERENÍ BOOT HISTÓRIE: izolácia bola AKTÍVNA minimálne od 14.7. 21:31 (boot -5..-2 všetky s
isolcpus v cmdline) — box na nej "fungoval" celé dni, lebo ľahká architektúra (klonové MV bunky +
spiace mains) sa zmestila na JEDNO 4,5 GHz jadro a všetky metriky vyzerali zdravo. Kolaps
neprišiel aktiváciou míny rebootom, ale KOMBINÁCIOU: studený štart všetkých prijímačov na jednom
jadre (relock búrka) + následný same-source pokus (7×fullHD decode na to isté jadro). **isolcpus jadrá plánovač nebalancuje**, takže OBS s
`taskset -c 2-11` skončil s ~200 vláknami na JEDNOM jadre (cpu2) — full-bw NDI decode padol na
~24 fps/kameru, SDK fronta narástla na ~2 s lag; low-bw klony (lacný decode) pritom išli 60 fps.
Sieť/hodiny/GL/render metriky boli ČISTÉ — jediné priame tely: (1) `ps -L -o tid,comm,psr` →
všetky vlákna psr=rovnaké číslo; (2) susedné jadrá na 800 MHz pri "vyťaženom" procese;
(3) full-bw arrival « low-bw arrival na tom istom boxe. Diagnostika arrival rate: delta
`received=` z genlock-fifo audit riadkov za N sekúnd. Fix: cfg zmazaný + update-grub (definitívne
po ďalšom reboote); interim `taskset -a -pc <neizolované jadrá>` na bežiaci obs okamžite uvoľní.
**Pravidlo: isolcpus NIKDY pre viacvláknový proces s range maskou** — len s explicitným
per-vlákno pinovaním. Po KAŽDOM reboote rig boxu over `/proc/cmdline` proti očakávaniu
(drift-guard fazeta = #780 balík). A pri "reboot všetko rozbil": `ls -la /etc/default/grub.d/` —
mtime súborov prezradí míny čakajúce od posledného bootu.

## Graphics chain receiver-side verdict (#1300) — `scripts/cg-chain-verify.sh`

Reads the strih's SongPlayer input (`CG-obs`) from its OBS log and prints a table + PASS/FAIL (exit 3 on
FAIL). The graphics OBS hop is gone (issue 1647). Details: `.claude/rules/cg-chain-verify.md`.

```bash
export STRIH_PW=...                                  # the strih-snv ssh password (targets.md)
export CG_CHAIN_STRIH_SRC=CG-obs
export CG_CHAIN_STRIH_CMD='. "$HERE/lib/obs-fleet.sh"; . "$HERE/lib/strih-log-read.sh"; strih_log_tail "$(obs_fleet_host strih-snv)" newlevel "$STRIH_PW" 1500 30'
scripts/cg-chain-verify.sh                           # one window
scripts/cg-chain-verify.sh --soak-hours 24 --interval-s 300 --csv /tmp/cg-chain-soak.csv
```
