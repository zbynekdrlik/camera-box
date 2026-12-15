---
paths:
  - "scripts/av-restart-matrix.sh"
  - "scripts/lib/av-restart-matrix.sh"
  - "scripts/lib/av-restart-matrix-plan.sh"
  - "scripts/av_restart_matrix_decision.py"
  - "tests/python/test_av_restart_matrix_decision_1367.py"
  - "tests/python/test_av_restart_matrix_orchestrator_1367.py"
  - "tests/python/test_av_soak_lease_inherit_1367.py"
  - "tests/python/test_av_restart_matrix_stream_lx_1474.py"
---

# The restart matrix (issue 1367) -- restart one component, measure the stream output, 3/3

Owner goal (24.9.2026): after EVERY restart the stream output's A/V offset is right by itself and
the cameras stay in sync, with no manual step. Acceptance: for each restart kind, the stream output
meets the A/V and spread bounds within the settle time, 3/3 repeats. The matrix measures only.

## The pieces

| File | Role |
|---|---|
| `scripts/av-restart-matrix.sh` | orchestrator: `--plan` (DEFAULT, touches nothing), `--run`, `--report DIR`, `--stop-leftovers DIR` (the unit's ExecStopPost) |
| `scripts/lib/av-restart-matrix.sh` | pure builders shared by plan AND run: every restart / health / leave-running remote text, the health predicate, the default cambox (`av_matrix_default_cambox`), the window argv, the soak's slot, the window outcome/note, the stream supervisor step |
| `scripts/lib/av-restart-matrix-plan.sh` | the `--plan` printout: a view of the orchestrator's resolved configuration (reads its globals), printed with the same builders `--run` executes |
| `scripts/av_restart_matrix_decision.py` | pure decision: `record` (one matrix.tsv step), `grade-window` (one window, the baseline gate), `report` (kinds 3/3 + baseline; exit 0 PASS / 1 FAIL / 2 UNKNOWN / 3 input error) |
| `scripts/av-soak.sh --lease-run-id` + `--lease-repo` | the soak's one opt-in: a window under a lease its caller holds -- verified and refreshed with the merged holder keep-alive (`rig_lease_refresh_if_mine`, the caller's repo + run id, the caller's exported `RIG_LEASE_MAX_HOLD_SECS`), never acquired or released; recording.state names no lease |
| `scripts/lib/av-soak.sh` `av_soak_rig_busy_settled` | the ONE retried rig-busy read the soak's slots/cleanup, its `--stop-leftovers` and the matrix share (with `av_soak_broadcast_of`) |

## The contract

- **Every window IS the soak** (`av-soak.sh --run --hours 0 --lease-run-id <matrix lease>`): its
  reads-before-writes setup, ONE strih-program sweep recorded on strih +
  stream, the in-place decodes, the merge, its cleanup that a signal cannot cut short. Never extract
  or copy that step: `run_slot` is bound to the soak's setup/cleanup state. All soak rules apply to
  each window (`.claude/rules/av-soak.md`): TEST mode and the `Development` stream program are
  preconditions, never a pin/offset/correction/scene switch.
- **The lease is the matrix's** (repo `camera-box-av-restart-matrix`) for the whole run.
  - Kept alive with the merged holder primitive `rig_lease_refresh_if_mine` (issue 1383) every <=
    `AV_MATRIX_KEEPALIVE_S` (10 s), also while a window runs: only a holder.json naming this repo +
    run id is refreshed; `expected_release_at` rolls forward. Not ours any more, or past the hold
    ceiling -> exit 5; a filesystem error is retried at the next beat. A hand-run soak window
    under `--lease-run-id` whose caller exported no ceiling uses the lease lib's default, and logs it.
  - `RIG_LEASE_MAX_HOLD_SECS` = the whole run's estimate, EXPORTED: the ceiling counts from the
    matrix's `acquired_at`, so a window must beat under the matrix's ceiling, never its own
    (`slot + 30 min`), or the second window would stop beating the lease.
  - Each window's issue-281 refresher (`rig_heartbeat_start av-soak <repo> <run id>`) also beats
    the matrix lease. The matrix runs no heartbeat of its own (nested refreshers share one pidfile).
    The burn-reconcile watchdog defers on the lease alone.
- **One window lasts the soak's own slot** (`av_matrix_soak_slot_s`: `AV_SOAK_SLOT_SECS`, else the
  default read from the `SLOT_S=` line of `scripts/av-soak.sh`, the single source) + 600 s setup and
  cleanup. The ceiling and the plan's numbers follow it; no window length is typed in the matrix.
- **The default cambox** is the first soak camera that is not cam2 (`av_matrix_default_cambox`);
  the dantesync node follows unless `--dantesync-node` names one. Every strih camera input is
  always connected (the connect-on-show park was removed 28.9.2026), so a cambox restart is always
  seen live by its strih receiver -- no receiver state is read or recorded.
- **Before every mutation** (the baseline window, each restart):
  - the lease is still this run's (lost -> exit 5, the other run's lease left alone; the heartbeat
    is only ever bumped while the lease is ours);
  - `stray_session_check_assert` AND a proven idle rig (`av_soak_rig_busy_settled` |
    `av_soak_broadcast_of` = idle, an unreadable read retried `AV_SOAK_BROADCAST_READS` x
    `AV_SOAK_BROADCAST_RETRY_S`). Busy / live / unreadable -> nothing is restarted (exit 4 before
    any change, 5 after);
  - TEST mode: the stream program is `Development` and the cam2 painter emits (the soak's own probe
    builders). A DEFINITE change (another program scene, `active=inactive`) before any change =
    exit 4; after one, the run ends with its report as "left TEST mode". An unreadable or silent
    painter is retried like the idle proof and, if it stays so, ends the run as unreadable -- one ssh
    blip is never a mode change.
- **One service restart per step, never a reboot.**
  - `strih-obs` reuses `mv_reverify_obs_restart_linux_cmd`: the unit-installed guard and a
    BLOCKING restart, so the old OBS is gone before the health read. `MV_REVERIFY_NO_UNIT` means
    not performed.
  - `cambox` / `dantesync` run `systemctl restart <unit>` as root on one camera.
  - `cambox` / `dantesync` first echo `AV_MATRIX_INVOCATION_BEFORE=<the unit's InvocationID>`. A
    restart counts only on its positive marker; no marker (ssh/auth/timeout) = not performed.
- **Healthy** (bounded `--healthy-timeout-secs`, polled; time to healthy = dev1 restart instant ->
  first healthy read):
  - `strih-obs`: unit active AND the OBS WebSocket answers.
  - `cambox`: active AND a NEW systemd invocation (not the one the restart replaced) AND >= 1 of
    ITS `Streaming:` lines (`journalctl _SYSTEMD_INVOCATION_ID=`). A `--since <epoch>` read counted
    the old process's last lines (a line every 5 s) and read healthy at once.
  - `dantesync`: `:8898/status` -> `dantesync_clock_decision.py analyze` = OK on the rig
    grandmaster (it must resolve, else `--run` refuses).
  - `stream-obs`: the WebSocket answers on the `Development` program scene (on both platforms). On
    Windows `--force` kills obs64, which does not save on the way out, so the relaunch restores the
    last SAVED program scene; another scene FAILS the repeat at once (no settle with it on air, no
    window) and the supervisor is told to set it back. The matrix never switches a scene.
- **The stream OBS kind is picked by the stream box's fleet class** (`av_matrix_stream_obs_mode
  HOST` -> `restart` | `supervisor`, through `stream_box_platform`; issue 1474, the main's decision
  recorded on that ticket). `--plan`, `--run` and cleanup all read the one `STREAM_OBS_MODE`.
- **On the Linux stream-snv it is AUTOMATIC:** `av_matrix_restart_remote_cmd stream-obs` is the
  SAME `mv_reverify_obs_restart_linux_cmd` text as the strih-obs kind (stream-snv runs the same
  `strih-obs.service` appliance unit), sent over plain ssh with `STREAM_USER` / `STREAM_PW` and
  graded with the strih-obs markers (`MV_REVERIFY_NO_UNIT` = not performed). The healthy wait is
  still the Development program scene, bounded by `--healthy-timeout-secs`. No supervisor step, no
  confirm file, and no supervisor wait in the lease's hold ceiling. Cleanup runs the unit's
  `is-active || start` on the stream box and grades its `active=` (not active = a named WARNING),
  then waits up to `AV_MATRIX_CLEANUP_WS_WAIT_S` (30 s) for the WebSocket, since that start may have
  just launched OBS; an OBS that still does not answer prints the Linux restart line (`stream_box_obs_restart_hint`), never the Windows planner, which
  refuses a Linux box (exit 2). On Linux a unit stop is a SIGTERM, which saves the collection, so
  the restart keeps the runtime writes.
- **On a Windows stream box it is a SUPERVISOR step** (the text below is byte-identical; the
  orchestrator suite pins it under a Windows `OBS_FLEET` override; checked read-only 28.9.2026,
  win-stream-snv `Get-ScheduledTask`):
  - The canonical launch is `OBS Studio.lnk` -> `obs-guarded-launch.ps1` (the issue-786 gate).
  - Every interactive-token OBS task there (`OBSCorrect`, `Start OBS`, `Start OBS Studio`,
    `StartOBS`, `YTPlayStartOBS`, `OBSStream` = `--startstreaming`!) launches a bare `obs64.exe`.
  - ssh lands in session 0 (a GUI launch is banned), and `schtasks /it` is a dead end.
  - So the run writes `<run-dir>/supervisor-step-stream-obs-rN.txt`: run `launch-obs-genlock.sh
    --box stream --force` in the win-stream-snv MCP Shell, then `date +%s >
    <run-dir>/confirm-stream-obs-rN`.
  - The run waits `--supervisor-timeout-secs` (1800) for that file, then grades the repeat like the
    others. No confirmation = not performed (UNKNOWN) and the run stops.
  - Never wire one of those tasks in instead: they bypass the guarded launch.
- **Grading is POINTWISE** (one window = one sample; the soak's `evaluate` needs a series):
  - The soak's CSV row: the measured `av_<cam>_ms` against `av_expected_ms` within
    `AV_OFFSET_GATE_TOLERANCE_MS` (inclusive).
  - The graded spread (default `av_spread_ms`) within `SPREAD_THRESHOLD_MS`.
  - `loss_<cam>_pass`, `cont_overall_pass`, and the required strih/stream hop burns.
  - The bounds are read by `av_soak_decision.load_gate_bounds`. Missing evidence is UNKNOWN; a
    breach wins.
- **Step outcomes:**
  - `measured` -> the window's grade. A soak exit 0-2 is `measured` only with a CSV row.
  - `not_healthy` and `restart_failed` -> FAIL, and the run stops.
  - `not_performed`, `window_stopped` (the soak ended the window without a measurement: it left
    TEST mode, a low record volume), `window_refused` (soak exit 4) and `window_aborted` ->
    UNKNOWN; the run stops, or aborts (exit 5) for an aborted window. Only the soak's own usage
    error (exit 3) before any restart is a refusal (4); any other window failure (a kill) is 5.
  - A kind is PASS only 3/3. The matrix is FAIL on any FAIL (baseline included), PASS only when the
    baseline and every kind pass.
  - A baseline that is not PASS stops the run before any restart (`--keep-going` restarts anyway).
- **Cleanup** (signals ignored):
  - A running window gets SIGTERM and its own cleanup is waited for (it is recorded as
    `window_aborted`; a window that had already ended keeps its real outcome). Any background job a
    signal left untracked is also TERMed and waited for.
  - Every restarted kind (`<run-dir>/restarted`) is left running: `is-active || start` (the Linux
    stream box's unit too). The stream OBS is then read, and its restart line is printed when it
    does not answer (the Linux unit restart, or the Windows supervisor relaunch).
  - Then the report, then the lease is released. It is KEPT while a window's `recording.state`
    still flags a recording: run `--stop-leftovers <run-dir>`, which runs `av-soak.sh
    --stop-leftovers` per such window and then releases the matrix's own lease, holder-checked.

## Known limits (this slice)

- The owner's "power cycle of any box" is not a kind: a remote cambox reboot is banned, so a power
  cycle is a physical step at the rig.
- `dantesync` restarts only a CAMERA node (root ssh, the camera credential).
  - strih-snv needs sudo.
  - A Windows node needs `Restart-Service` over ssh plus the tray.
  - Both would be additive kinds later.

## Runbook (SUPERVISOR -- the lane never touches the rig)

Preconditions:
- TEST mode (`bash scripts/rig-mode.sh test`).
- The lease is free: `curl -s http://dev1:8890/rig-lease.json` -> `"held": false`. A soak
  or an E2E holds it otherwise.
- The soak's 0600 env file `~/.config/camera-box/av-soak.env` with `CAM_PW`, `STREAM_USER`,
  `STREAM_PW`, `STRIH_USER`, `STRIH_PW`.
- The CI artifacts of the commit under test (the same download as `.claude/rules/av-soak.md`).

```bash
cd ~/devel/camera-box
SHA=$(git rev-parse HEAD)
RUN=$(gh run list --workflow ci.yml --json databaseId,headSha,conclusion \
  --jq ".[] | select(.headSha==\"$SHA\" and .conclusion==\"success\") | .databaseId" | head -1)
A=$HOME/.camera-box/av-soak/ci-$RUN
gh run download "$RUN" -n probe-tools-linux-amd64 --dir "$A/linux"
gh run download "$RUN" -n probe-tools-windows-amd64 --dir "$A/win"
chmod +x "$A/linux/recording-verdict"
bash scripts/av-restart-matrix.sh --plan          # review; touches nothing

D=$HOME/.camera-box/av-restart-matrix/$(date -u +%Y%m%dT%H%MZ)
systemd-run --user --unit=av-restart-matrix --collect -p TimeoutStopSec=20min \
  -p EnvironmentFile=$HOME/.config/camera-box/av-soak.env \
  -p ExecStopPost="/bin/bash $HOME/devel/camera-box/scripts/av-restart-matrix.sh --stop-leftovers $D" \
  --working-directory=$HOME/devel/camera-box \
  bash scripts/av-restart-matrix.sh --run --run-dir "$D" \
  --probe-bin-dir "$A/linux" --win-verdict-exe "$A/win/recording-verdict.exe"
journalctl --user -u av-restart-matrix -f          # a Windows stream box: SUPERVISOR STEP lines for stream-obs
cat "$D/report.txt"; bash scripts/av-restart-matrix.sh --report "$D"
```

- 1 + kinds x repeats windows (13 by default), each up to the soak's slot (1200 s today) + 600 s,
  plus healthy + settle per restart (and, on a Windows stream box only, up to 30 min per stream-obs
  supervisor step): plan for 5-6 h. The plan prints the window bound and the lease's hold ceiling.
- On the Linux stream-snv every kind is automatic. `--kinds stream-obs` alone runs only the stream
  OBS kind.
- Windows stream box only: on a stream-obs `SUPERVISOR STEP`, run the printed program in the
  win-stream-snv MCP Shell, then `date +%s > $D/confirm-stream-obs-rN`.
- Stop: `touch $D/STOP` (ends before the next restart, with the report) or `systemctl --user stop
  av-restart-matrix`.
- Afterwards `bash scripts/rig-mode.sh test` re-asserts TEST mode, because a restarted OBS may have
  lost a saved TEST burn:
  - the stream relaunch plan directs a burn sweep-off;
  - the burn-reconcile watchdog sweeps a resurrected burn once the lease is released.
- Post `$D/report.txt` on issue 1367.

## Verification

`python3 -m pytest tests/python/test_av_restart_matrix_decision_1367.py
tests/python/test_av_restart_matrix_orchestrator_1367.py tests/python/test_av_soak_lease_inherit_1367.py
tests/python/test_av_restart_matrix_stream_lx_1474.py`
plus the soak's own three files and the lease keep-alive's two (`test_rig_lease_refresh_*_1383.py`).
The orchestrator suite runs on a Windows-stream `OBS_FLEET` override (the supervisor step); the
`_1474` file drops it (the default fleet's Linux stream-snv: the automatic restart, the cleanup
start + Linux line, the plan, the hold ceiling without a supervisor wait, the shared hint helper).
The fakes:
- the orchestrator test fakes the window (`AV_MATRIX_SOAK`) with a script that writes the soak's
  REAL CSV row via `av_soak_decision.row_from_verdict`, checks the matrix's lease identity (run id
  + repo), logs the hold ceiling it inherited, and honours SIGTERM (its cleanup takes time);
- `obs_phase2.py` (`AV_SOAK_OBS_DIR`), `sshpass` + `curl` on PATH -- the fake `sshpass` refuses a
  call without `-e` / `SSHPASS` or with the password in argv, and RUNS nothing: it answers each remote
  text by its content (restart, health by invocation, painter probe) and fails any other text, so a
  strih OBS log read would fail the run;
- a tmp `RIG_LEASE_DIR`, never the real `/var/lib/rig-lease/lock`.

The lease-inherit tests reuse the soak's own `rig` fixture; their lease helper stamps `acquired_at`
at test time (the hold ceiling counts from it -- a fixed date goes stale as the clock moves). `bash -n` and `shellcheck -S warning`
on the three scripts (never `-x`).

## Router entry (moved from CLAUDE.md, issue 1552)

- The stream-output RESTART MATRIX (issue 1367: `scripts/av-restart-matrix.sh` -- `--plan` default touches nothing, `--run` holds its own rig lease (`camera-box-av-restart-matrix`, heartbeat every <= 10 s also while a window runs), the rig-busy guard + a proven idle rig before every mutation, one baseline window then per kind x 3: restart ONE component (strih-snv `strih-obs.service` via the existing blocking restart; `systemctl restart camera-box` / `dantesync` on one camera, never a reboot; the stream OBS is a SUPERVISOR step -- every interactive-token OBS task on the stream box launches a bare obs64.exe, never the guarded .lnk path -- waited for through `<run-dir>/confirm-stream-obs-rN`), bounded healthy wait (time to healthy recorded; cambox = a NEW systemd invocation's Streaming: lines; stream = the Development program scene, another scene fails at once), settle, ONE window = the soak itself (`av-soak.sh --run --hours 0 --lease-run-id`, never a copy); the lease still ours + TEST mode (Development + the painter) before every mutation, a window the soak stopped is never a measurement; pure `scripts/av_restart_matrix_decision.py` grades each window POINTWISE from the soak's CSV row with the soak's bound reader, each kind PASS only 3/3; the default cambox is the first soak camera that is not cam2; the lease kept alive with `rig_lease_refresh_if_mine` under the exported whole-run `RIG_LEASE_MAX_HOLD_SECS` (each window refreshes the caller's lease via `--lease-run-id` + `--lease-repo`); one window = the soak's own slot read from av-soak.sh + 600 s; cleanup waits for a running window, leaves every restarted component running, keeps the lease while a window may have left a recording (`--stop-leftovers`); the supervisor runbook) → `.claude/rules/av-restart-matrix.md` (auto-loads on its `paths:`)
