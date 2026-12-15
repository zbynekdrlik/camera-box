---
paths:
  - "scripts/rig-lease-server.py"
  - "scripts/rig_lease_state.py"
  - "scripts/rig_lease_resources.py"
  - "scripts/rig-lease-resources.txt"
  - "scripts/rig_lease_write.py"
  - "tests/python/test_rig_lease_*_1450.py"
  - "scripts/lib/rig-lease.sh"
  - "systemd/rig-lease-server.*"
  - "tests/python/test_rig_lease_state_1277.py"
  - "tests/python/test_rig_lease_server_1277.py"
  - "scripts/lib/rig-heartbeat.sh"
  - "scripts/rig_lease_refresh.py"
  - "scripts/rig-busy-gate.sh"
  - "tests/python/test_rig_lease_refresh_1383.py"
  - "tests/python/test_rig_lease_refresh_races_1383.py"
  - "scripts/rig_serve_files.py"
  - "tests/python/test_rig_marker_mirror_1404.py"
  - "scripts/rig_lease_queue.py"
  - "scripts/rig_lease_booking.py"
  - "scripts/rig_lease_sidecar.py"
  - "scripts/rig_lease_trust.py"
  - "systemd/rig-marker-mirror.service"
  - "tests/python/test_rig_lease_*_1603.py"
  - "tests/python/test_rig_lease_*_1580.py"
---

# rig-lease HTTP exposure (#1277) — the read-only window onto the #830 lockdir for a foreign host

## The premise correction #1277 exists to fix

`scripts/lib/rig-lease.sh` (issue #830) implements the cross-repo rig lease as a `/var/tmp/`
lockdir, on the premise that both lease participants run on dev1's local filesystem. That is TRUE
for camera-box's own `full-path-e2e.yml` (`runs-on: [self-hosted, ..., dev1]`) but FALSE for
restreamer's OBS-driving E2E jobs (`e2e-obs-youtube-test`, `e2e-fb-push-stream-lan`,
`e2e-streaming-test`), which run `runs-on: [self-hosted, windows, stream-lan]` — the Windows
**stream box** (10.77.9.204), as a SYSTEM-level runner on an entirely different host/filesystem.
A lockdir under dev1's `/var/tmp/` is invisible there. `scripts/rig-lease-server.py` is the
read-only HTTP window onto the SAME lockdir that closes that gap without a new SSH credential
(see the issue's own design comment for the full root cause + the two rejected alternatives).

## JSON schema — `GET /rig-lease.json`

Computed FRESH from `RIG_LEASE_DIR` at every single request, never a cached/timer-refreshed
snapshot. Full mirror contract (which field is null under which condition) lives in
`scripts/rig_lease_state.py`'s own module doc — this table is the field-by-field consumer summary:

| Field | Type | Meaning |
|---|---|---|
| `schema` | int | always `1` -- never bumped (issue 1450 appends `lease_model`/`resources`/`groups` after these keys, below) |
| `now` | string | server's own UTC time, `YYYY-MM-DDTHH:MM:SSZ` |
| `held` | bool | `true` iff the lockdir (`/var/lib/rig-lease/lock/`, issue 1603) exists at all |
| `holder` | object or `null` | `{repo, run_id, run_url, job, acquired_at, expected_release_at}` — `null` when `held=false`, OR when `holder.json` is absent/unparseable (fail-closed: `held` stays `true` even then) |
| `heartbeat_age_s` | int or `null` | seconds since the heartbeat file's mtime; a HUGE sentinel (`999999999`) when the heartbeat file is missing; `null` only when `held=false`. A live holder beats it every ~30 s (issue 1383, the rolling keep-alive below) |
| `stale` | bool or `null` | `null` only when `held=false`. `true` when the heartbeat is too old (or missing), OR when `holder.json` itself is absent (unconditionally stale/reclaimable) |
| `expected_release_at` | string or `null` | copied from `holder.expected_release_at`; `null` when `holder` is `null` |
| `ttl_s` | int or `null` | `expected_release_at − now` in whole seconds — **may be negative** (an overdue holder that never released on time); `null` when `expected_release_at` is absent/unparseable/`holder` is `null`. A holder that DECLARES its hold (issue 1580: every HTTP holder and the camera-box gate) counts it down honestly; one that declares nothing rolls it to ≥ ~15 min on every beat (issue 1383) |

Appended after the v1 keys (issue 1450 / 1580, the v1 keys stay first and unchanged): `lease_model`,
then the holder's `reason`, `declared_hold_s` and `overdue` (all `null` when the view reads free;
`declared_hold_s` `null` for a holder that declares nothing), then `resources` / `groups`, and at the
end the line: `queue`, `bookings`, `asks` (the section "Since issue 1580 (part 2)" below).

## Box-scoped view: a holder declares its boxes, a reader asks for its own (issue 1450, slice A)

On 17.10.2026 SongPlayer's win-resolume deploy waited for a camera-box soak that never touches
win-resolume: the lease was one rig-wide mutex. Since issue 1450:
- **ONE resource table**, `scripts/rig-lease-resources.txt`: atoms `snv-cams strih-snv stream-snv
  imag resolume-snv pp-cams strih-pp stream-pp resolume-pp` (that order is canonical) and groups
  `snv-video` (snv-cams strih-snv stream-snv imag), `snv` (+ resolume-snv), `pp-video`, `pp`, `all`
  (reserved = every atom). It is parsed ONLY by `scripts/rig_lease_resources.py`; the bash lib calls
  its CLI (`rig_lease_resources_resolve`), the server and the write route import it.
- **A holder declares with `RIG_LEASE_RESOURCES`** (CSV of atoms/groups), read inside
  `rig_lease_acquire`. The resolved atoms go into holder.json `resources`. Empty/unset = the whole
  rig, written exactly as before (no `resources` key). An unknown name = rc 2 +
  `RIG_LEASE_BAD_RESOURCES=<names>` and NOTHING is swept, created or reclaimed. `rig-busy-gate.sh`
  checks it once up front: exit 45, `OUTCOME=RIG_LEASE_BAD_RESOURCES`, before any lease or OBS read.
  Its `RIG_LEASE_HELD_BY=… expected_release_at=` line is unchanged. A refresh keeps the key.
- **Slice A still has ONE lockdir**: two camera-box holders still exclude each other; only READERS
  became box-aware. Per-atom lockdirs, the fence and the flock transaction are slice C (the consult
  `~/.claude/work-products/camera-box-1450-lease-scoping-consult.md`).
- **GET `/rig-lease.json`**: `schema` stays **1** (restreamer fails OPEN on any other value:
  `rig-lease-wait.ps1:88`, `obs-ws.ps1:160`; pinned by a test) and every v1 key stays first and
  unchanged. Appended: `lease_model: 2`, `resources` (per atom: `held`, `via` `scoped`|`legacy`,
  `holder` (the v1 six fields), `declared`, `heartbeat_age_s`, `stale`, `expected_release_at`,
  `ttl_s`) and `groups`. A holder.json without a readable `resources` (absent, unparseable, an
  acquire in progress, a name this table does not know) covers ALL atoms (`via: legacy`).
- **GET `/rig-lease.json?resources=<csv>`**: the v1 keys for those atoms only (held iff the holder
  covers one of them, else the not-held shape) + `scope` + the per-atom map. An unknown or empty
  scope = the WHOLE-rig view + `scope_error` (fail-closed, never a 400: a consumer that gets an error
  fails open). A repeated `resources=` is joined; other parameters (`?t=1`) are ignored. An old server
  ignores the query and answers the whole rig, so a consumer can switch first. An unreadable table:
  the plain GET still answers the lockdir's own v1 state (+ `resources_error`, no per-atom map), so
  restreamer never waits on a free rig; a scoped GET fails closed (held + `scope_error`).
- **POST `/rig-lease/acquire`** takes an optional `resources`: a list or a CSV string (PowerShell
  5.1 turns a one-element array into a scalar). Absent/null = the whole rig; unknown, empty or not
  strings = 400 `field: resources`. The 200 reply carries `resources` (null when undeclared). The
  server always sets `RIG_LEASE_RESOURCES` for the bash call, so its own env never declares.

| Holder | Declares |
|---|---|
| full-path E2E gate step (`full-path-e2e.yml`) | `snv-video,resolume-snv` on every pull_request (recording) run, `snv-video` on a workflow_dispatch: issue 1509, the run's program-audio guard (issue 1421) fails it on SP-program audio, so SongPlayer must stay silent (12.11.2026 a songplayer deploy read the old CG-chain-only claim as free and played into run 43165398426). The cg OBS burn backstop (`cg_chain_backstop_sweep_off`) may remove a leftover burn on the cg OBS on any run |
| ci.yml "Take the shared rig lease" (SNV fleet deploy) | `snv-cams` (the other venues' deploy takes no lease) |
| `scripts/av-soak.sh`, `scripts/av-restart-matrix.sh` | `snv-video` (`RIG_LEASE_DECLARED`; the matrix's windows run under its lease) |
| `scripts/cambox-ro-units-apply.sh` | the `<venue>-cams` atom of each box it is given (`ro_units_lease_resources`, the venue via `remote_log_camera_venue` = the strih fact file of its log sink): `snv-cams`, `pp-cams` or both; `all` when a venue cannot be read |

A NEW holder declares on its acquire (`RIG_LEASE_RESOURCES="$X" rig_lease_acquire …`), and every
workflow step that runs the gate sets `RIG_LEASE_RESOURCES`; sweep tests refuse both gaps
(`tests/python/test_rig_lease_resources_1450.py`).
**Adoption:** SongPlayer's ci.yml already reads `?resources=resolume-snv` at its three gates (an old
server answers the whole rig there). restreamer is PENDING (restreamer#349): it should send
`resources: "snv-video"` (its YouTube jobs need cam2 + strih, issue 1432) and read
`RIG_LEASE_URL=…?resources=snv-video`; until then it reads and takes the whole rig. The running server
picks the view up only after a restart while `held=false`.

## The ROLLING keep-alive — a live holder always reads live (issue 1383)

Found 27.9.2026 22:15 UTC: a healthy release E2E read as "hung" to a peer session (`ttl_s -273`,
`heartbeat_age_s 2959`) — the lease heartbeat was touched only by `rig-busy-gate.sh` at acquire and
`expected_release_at` stayed acquire + 45 min (`RIG_LEASE_HOLD_SECS`) for a ~60-70 min run. Since
issue 1383 the holder keeps its own lease truthful from acquire to release:

- **One helper:** `rig_lease_refresh_if_mine <repo> <run_id>` (`scripts/lib/rig-lease.sh`, a thin
  wrapper over `scripts/rig_lease_refresh.py`). A beat bumps the lease `heartbeat` mtime and rolls
  `expected_release_at` to **max(current, now + `RIG_LEASE_LOOKAHEAD_SECS`)** (default 900 s) —
  never backward, so a holder that declared a longer run up front (the soak declares its whole run
  so a CI E2E fails fast) keeps that declaration. Return codes: 0 refreshed, 1 not ours, 2 an fs
  error, 3 past the hold ceiling.
- **Three beaters, so there is no unbeaten window:**
  1. `rig-busy-gate.sh` — its busy-wait beats through the helper, and on its success path it starts
     `rig_lease_keepalive_spawn`: a detached, lease-only loop (every `RIG_LEASE_KEEPALIVE_SEC`,
     default 30 s, all fds on `/dev/null`) that lives until the lease is released or goes foreign or
     the ceiling is reached, or after `RIG_LEASE_KEEPALIVE_MAX_ERRORS` (10) filesystem errors in a
     row; the runner's end-of-job orphan cleanup ends it at the latest. It covers
     the ~18 min between the acquire and the E2E's own refresher (the verdict-exe fetch step and the
     first preflight, measured on run 36351718907).
  2. The issue-281 refresher (`scripts/lib/rig-heartbeat.sh` `rig_heartbeat_start`) of
     `recording-e2e.sh` (unchanged — static-anchor minefield) and of `av-soak.sh`, at start and on
     every beat (`RIG_HEARTBEAT_REFRESH_SEC`, 30 s), AFTER its owner `kill -0` check. Its start beat
     prints one `[rig-heartbeat] lease keep-alive <repo>#<run_id>: RIG_LEASE_REFRESH=…` line on
     stderr, so a mismatched identity is visible in the run log.
  3. `av-soak.sh` itself at every slot start and in the between-slot wait (not ours → abort; past its
     window → abort with that reason; an fs error → logged, carry on).
- **A fourth holder, `scripts/cambox-ro-units-apply.sh --apply` (issue 1394),** takes the lease as
  `camera-box-ro-units-apply` + `ro-units-apply-<stamp>-<pid>` for its whole run (a root write on
  the camboxes, minutes per box) and gives it back on every exit. It declares the rolling look-ahead
  (`RIG_LEASE_LOOKAHEAD_SECS`, 900 s), never its whole run, so a CI E2E that starts meanwhile WAITS
  for the release instead of failing fast (the gate refuses a holder whose release lies past its
  1800 s wait budget). It beats only before each box, so while one box runs (the netconsole arm can
  wait minutes for dev1) its `heartbeat_age_s` reads minutes old although the holder is alive.
  restreamer's :8890 consumer waits its 900 s cap for any live holder, so an apply delays a
  restreamer stream E2E by up to ~15 min although it never touches OBS.
- **A fifth holder, ci.yml's post-merge "Deploy to camera fleet" job (issue 1432),** runs
  `scripts/rig-busy-gate.sh` with the run's `RIG_LEASE_*` before `deploy-fleet.sh` (it restarts
  camera-box on every active cambox) and releases with `rig-lease-release.sh` in an `always()` step
  right after the SNV deploy, before the other venues' deploy. On 15.10.2026 it restarted
  cam2/cam3/cam5 under restreamer's lease and the program-audio guard stopped restreamer's run.
  Any NEW CI job that touches the SNV rig takes the lease the same way
  (`tests/python/test_deploy_fleet_takes_rig_lease_1432.py`).
- **Checklist for a NEW holder script** (both items were review-round-4 findings on the apply,
  reproduced):
  - Declare `expected_release_at` = now + the look-ahead and keep it rolling with
    `rig_lease_refresh_if_mine`, unless you WANT a CI E2E to fail fast (the soak does). The gate
    fails fast (exit 44) on any holder whose release lies past its 1800 s wait budget.
  - Store the run id the cleanup releases BEFORE calling `rig_lease_acquire`, never from its result.
    On a TERM, bash finishes the `$(rig_lease_acquire …)` substitution (the holder gets written) and
    only then runs the trap, so an id set after it leaves a live lease nobody releases. Releasing an
    id that never became the holder is safe: `rig_lease_release` checks the run_id.
- **The hold CEILING keeps the #830 "never a permanent deadlock" backstop:** no beat past
  `acquired_at + RIG_LEASE_MAX_HOLD_SECS` (default 6900 s = `full-path-e2e.yml`'s `timeout-minutes:
  115` since issue 1404's YouTube stage + issue 1551's pre-roll, lock-stepped by a test; the soak sets its declared run window). An unparseable `acquired_at`
  is refused. So "alive" means "within its declared hold", not merely "the process still exists": a
  stuck-but-alive holder stops being beaten and ages into the `RIG_LEASE_STALE_SECS` reclaim.
- **How a beater knows the lease is its own:** holder.json `repo` + `run_id` must equal the identity
  it was started with — explicit arguments (the soak: `camera-box-av-soak` + its
  `av-soak-<stamp>-<pid>`; the gate: its own `RIG_LEASE_REPO`/`RIG_LEASE_RUN_ID`), else for the
  refresher the same env precedence the gate uses (`RIG_LEASE_REPO`/`RIG_LEASE_RUN_ID`, else
  `GITHUB_REPOSITORY`/`GITHUB_RUN_ID` — the E2E step (`exec bash scripts/recording-e2e.sh`) carries
  the run id the gate step took the lease for), but WITHOUT the gate's local fallback
  (`camera-box-local`/`local-<pid>`): an empty identity never touches the lease.
- **Safety of the write:** ONE python process anchored on a directory FD of the lease dir. A missing
  lease dir, a missing/corrupt `holder.json`, a foreign holder or an empty identity is a no-op that
  creates nothing (a foreign heartbeat never moves, a released lease is never re-created);
  `holder.json` is replaced by an O_EXCL temp + rename (the :8890 reader sees the old or the new
  complete file); the heartbeat and the temp are opened O_NOFOLLOW. Just before the rename,
  holder.json is re-read (a concurrent reclaim wins) and the lease path is checked to still name the
  directory the FD was opened on (a concurrent release, #857, or a release + a peer's new acquire,
  wins; the write only ever lands in the detached copy). The remaining window between those checks
  and the rename is microseconds and unreachable while the holder beats (a reclaim needs a heartbeat
  stale for 5400 s). The re-read guard, the same-directory check, the ceiling, the never-backward
  roll, the O_NOFOLLOW heartbeat and the keep-alive exits have tests that a scratch-copy mutation
  run kills (`tests/python/test_rig_lease_refresh_races_1383.py`, `…_1383.py`); O_EXCL/O_NOFOLLOW on
  the temp are defence in depth only (the same-name unlink just before the open masks them in a
  test).

**What a consumer reads during a live run:** `held=true` and `heartbeat_age_s` ≤ ~30 s once the
gate's keep-alive or the E2E refresher beats (≤ ~60 s while the gate is still in its busy-wait,
which beats once per poll, `RIG_BUSY_GATE_SLEEP_SECS` 60 s). A holder that DECLARES its hold (issue
1580: the full-path gate 5400 s, every HTTP holder) shows `declared_hold_s` + `reason`, an
`expected_release_at` that never moves, and `ttl_s` counting down to 0. Past it, it reads
`overdue: true` while its heartbeat ceiling still lets it beat: the gate's 6900 s, a legacy HTTP
holder's own `expected_secs`. An HTTP holder that sent `max_hold_s` has its ceiling AT its declared
hold: it must extend before the hold runs out, or its heartbeat answers 409 over_hold and its lease
goes stale 180 s later. A holder that declares nothing (av-soak, ro-units-apply) shows the larger of its declared
release and the rolling look-ahead (≈ 870-900 s once the look-ahead wins), NOT the run's end time. The
run ends when `held` goes `false`. A held lease whose heartbeat is many minutes old is a dead holder
or one past its hold ceiling — reclaimable once `stale` flips — not a long step; the one exception is
the `camera-box-ro-units-apply` holder above, which beats only once per box. Supervisor live check
during a release E2E: read `curl -s http://127.0.0.1:8890/rig-lease.json` once right after the Rig-busy
gate step (since issue 1580 the verdict-exe fetch step runs BEFORE it, outside the lease, so a read
during the fetch is `held=false`) and once past minute 45: both reads show `declared_hold_s` 5400, the
`reason`, the SAME `expected_release_at`, `heartbeat_age_s` < 60, `overdue` false, and `ttl_s` ≈ 5400
minus the time since the acquire; the E2E job log carries the gate's `RIG_LEASE_KEEPALIVE=started
pid=…` line and the refresher's `lease keep-alive …: RIG_LEASE_REFRESH=refreshed …` line.

## Consumer contract for restreamer#349 (the OTHER repo's own implementation)

Before every `StartStream`, restreamer's stream-box runner does:

```powershell
try {
    $lease = Invoke-RestMethod -Uri "http://dev1:8890/rig-lease.json" -TimeoutSec 5
} catch {
    # connection refused / timeout -> PROCEED + log. Fail-OPEN: an endpoint that is down is NOT
    # the same as camera-box holding the rig, and camera-box's OWN OBS-state gate
    # (rig-busy-gate.sh) already protects the OPPOSITE direction. Never block a real E2E run on
    # this server's own liveness.
    Write-Warning "rig-lease-server unreachable — proceeding without a lease check"
    return
}

if ($lease.held -and -not $lease.stale) {
    # A LIVE camera-box holder. Wait with a BOUNDED budget, then re-poll once — never an
    # unbounded wait. min(ttl_s + grace, budget) mirrors the #657 self-heal doctrine: never a
    # permanent block, always a bounded worst case. CLAMP THE LOWER BOUND TO 0: an overdue holder
    # (a fresh heartbeat but a PAST expected_release_at) yields a NEGATIVE ttl_s, and
    # Start-Sleep -Seconds rejects a negative value outright (throws, uncaught here) — the exact
    # opposite of this block's own fail-open intent. ttl_s can also be $null (holder.json present
    # but its own expected_release_at is missing/unparseable) — PowerShell arithmetic treats $null
    # as 0, so the ?? below is defensive belt-and-braces, not strictly required.
    $waitSec = [Math]::Max(0, [Math]::Min((($lease.ttl_s ?? 0) + 60), 900))
    Start-Sleep -Seconds $waitSec
    # NOTE (issue 1383): a live camera-box holder rolls ttl_s to ~900 s on every beat, so ttl_s no
    # longer predicts the release; this wait simply hits the 900 s cap before the re-poll.
    # re-poll once more; if STILL held-and-fresh, proceed anyway logging the override rather than
    # blocking forever — camera-box's own gate is the hard backstop for the reverse direction.
}
elseif ($lease.held -and $lease.stale) {
    # A stale/reclaimable lease (heartbeat too old, or the holder's holder.json never got
    # written) — PROCEED. This is the #657 self-heal doctrine: a stale lease is treated as
    # abandoned, never a permanent deadlock.
}
else {
    # held=false -> genuinely free. Proceed.
}
```

**SUPERSEDED by issue 1432 for restreamer's writes:** on 14.10.2026 a 45-min restreamer CI stream
at night was invisible to camera-box as a holder (it only read the lease), so restreamer now TAKES
the lease through the write routes below. The read contract above stays for any other consumer.

## The write routes (issue 1432) -- a remote holder takes the lease

`POST /rig-lease/acquire | heartbeat | release` on the same server, contract posted on restreamer#349
(comment 6179376408), logic in `scripts/rig_lease_write.py`, the lock itself ONLY
`scripts/lib/rig-lease.sh` (run in a `bash` subprocess, argv only, `RIG_LEASE_DIR` = the server's).

- **Auth:** `Authorization: Bearer <token>`, `hmac.compare_digest` against
  `~/.config/camera-box/rig-lease-token` (`RIG_LEASE_TOKEN_FILE` / `--token-file`), read per request.
  The file must be a regular file owned by the server's user with no group/other bits; absent, empty
  or wrong mode = every write is a 401. The same value is the restreamer secret `RIG_LEASE_TOKEN`.
- **acquire** `{repo, run_id, run_url, job, max_hold_s, reason}` (issue 1580; a legacy body sends
  `expected_secs` 60..5400 instead): 200 `{acquired, lease_id, holder, expected_release_at,
  reclaimed, resources, max_hold_s, reason, legacy}` / 409 `{acquired:false, holder,
  heartbeat_age_s, queue_position, queue[, queued]}` / 403 `booking_required` / 400 / 401. Declared
  release = now + the declared hold (it was the rolling now + min(expected_secs, 900) until issue
  1580, which slid on every beat).
- **heartbeat** `{lease_id}` every 30 s: `rig_lease_refresh_if_mine` with
  `RIG_LEASE_MAX_HOLD_SECS = max_hold_s`: 200 `{refreshed, expected_release_at}` (the release is
  never moved, issue 1580) / 404 not_holder / 409 over_hold (past acquired_at + the declared hold) /
  503 lease_io.
- **extend** `{lease_id, max_hold_s, reason}` (issue 1580): the section below.
- **release** `{lease_id}`: idempotent 200 `{released: true|false}`; a foreign id never removes the
  holder (`rig_lease_release` by run_id, after the lease_id check).
- **Per-holder fields** (`rig_lease_write_holder`'s optional env; unset = the six keys exactly as
  before): `lease_id` (128-bit hex, NEVER served on GET: `_HOLDER_FIELDS` stays the six),
  `stale_secs` 180, `max_hold_s`. `rig_lease_is_stale` and `rig_lease_state.holder_stale_secs`
  grade a positive-integer `stale_secs` over the caller's threshold, so a silent remote holder is
  reclaimable after 3 min; camera-box's own holders keep 5400 s.
- Writes are serialized per server (a lock) on top of the lockdir mkdir; every POST logs one line
  with the status and `repo#run_id`, never the token or the lease_id.
- Tests: `tests/python/test_rig_lease_write_1432.py` (the real server + the real bash lib on a temp
  lease dir, a random token per test session).
- Live: the token install + restart is in `systemd/rig-lease-server.README.md`; restart only while
  `held=false`.

### Since issue 1580: a waiting camera-box run is first in line

Owner 7.12.2026: camera-box manages the rig. That day restreamer's HTTP acquire took the free rig
twice within seconds (19:39:09, 21:02:31) while camera-box's release E2E had waited 10-30 min; both
runs timed out untested. Now `rig-busy-gate.sh` beats a queue ticket (`scripts/rig_lease_queue.py`,
`<lease dir>-queue.json`, beside the lease, never inside it) before every wait sleep, and clears it
once it holds. `rig_lease_write.acquire` answers 409 with `queued: {repo, run_id, run_url, job,
since, beat}` to every other repo while the ticket is fresh (`FRESH_S` 180 s); a dead gate stops
beating and its ticket goes stale. Only the HTTP route (restreamer, songplayer) is refused: camera-box's
own holders take the lockdir directly. The running server picks it up after a restart while `held=false`.
Tests: `tests/python/test_rig_lease_queue_1580.py`.

### Since issue 1580 (part 2): camera-box's consent, the declared hold, the FIFO line

Owner 7.12.2026 (ROZHODNUTÉ on the ticket): camera-box is the rig's manager; nobody holds the rig
without camera-box's consent, a known duration and a reason; problem fixes have priority. That
evening restreamer held the rig 65 min with an `expected_release_at` that slid on every heartbeat.
- **Consent = `scripts/rig_lease_booking.py`.** `CEILINGS_S` is the standing consent per repo
  (restreamer 4500 s = its own 75 min answer on the ticket, songplayer 1800 s = its 17-18 min holds of
  7.12, any other 900 s). **`WINDOWS` (owner 15.12.2026): restreamer holds the rig only 00:00-07:00
  local time**; a hold that starts outside it or would end after 07:00 is refused like one past the
  ceiling, with `window` in the 403 and the ask. A booking with `--outside-window` is the one way past it,
  only on the owner's word. A longer hold needs a BOOKING: `python3 scripts/rig_lease_booking.py grant
  --repo <owner/name> --max-hold-s N --reason "…" [--run-id ID] [--valid-for-s S] [--outside-window]` on dev1 (`list`,
  `revoke <id>`). Never an HTTP grant route: the bearer token is shared with the peers. The side files
  sit in the shared sticky `/var/tmp`, so a file, lock, symlink or FIFO (opened `O_NONBLOCK`) another
  dev1 account planted, or a world-writable one, is never trusted (`scripts/rig_lease_sidecar.py`: read as empty, one stderr line;
  a planted lock = no ticket, logged). The first run
  that uses a booking owns it (`used_by`); its own extends stay admitted. A refused acquire or extend
  is an ASK (repo, run, kind, wanted hold, reason), kept 1 h, shown on GET; a grant removes the asks
  it answers. File: `<lease dir>-bookings.json`.
- **The acquire declares** `max_hold_s` (60..14400) + `reason` (one printable line, <= 200 chars).
  Past the ceiling without a booking: 403 `{error: booking_required, ceiling_s, max_hold_s}` + an ask,
  nothing queued, nothing locked. **Legacy hand-over:** a body without `max_hold_s` (restreamer's
  `rig-lease-hold.ps1` and songplayer's `rig_lease_hold.py` both send `expected_secs` 5400 today) is
  accepted: its DECLARED release is clamped to the ceiling, reason `(legacy acquire: no reason
  declared)`, reply `legacy: true`, but its heartbeat ceiling (`max_hold_s`) stays the `expected_secs`
  it sent, so a run past the ceiling reads `overdue` instead of losing its lease mid-stream
  (restreamer's ci.yml budgets ~79 min in the lease for its worst case). Refusing it would fail every
  peer rig job (both fail hard on anything but 200 / 409). Drop the legacy path once both peers send
  the new fields.
- **No sliding.** holder.json carries `declared_hold_s` + `reason` (`rig_lease_write_holder`'s
  `RIG_LEASE_HOLDER_DECLARED_HOLD_SECS` / `RIG_LEASE_HOLDER_REASON`); `scripts/rig_lease_refresh.py`
  beats such a holder (heartbeat mtime, the ceiling) but never moves its release. A holder that
  declares nothing (av-soak, ro-units-apply, the intercom / NIC apply tools) keeps the rolling
  look-ahead. `overdue` = held and `ttl_s` < 0. There is no Discord path for the lease: `overdue` and
  `asks` on the JSON are the signal.
- **Extend** `POST /rig-lease/extend {lease_id, max_hold_s (the new TOTAL from acquire), reason}`:
  200 `{extended: true, expected_release_at, max_hold_s}` inside the ceiling or with a booking (the
  release = acquired_at + the new hold, written by `rig_lease_refresh.set_hold` through the dir-FD
  temp+rename writer; `max_hold_s` is never lowered), 200 `{extended: false}` for a hold not longer
  than the current DECLARED one, 403
  `extend_not_granted` + an ask otherwise, 404 not_holder.
- **The FIFO line** (`scripts/rig_lease_queue.py`, `<lease dir>-queue.json` under a flock on
  `<file>.lock`, written by `scripts/rig_lease_sidecar.py`): every HTTP acquire that cannot take the
  rig beats its own ticket (its 30 s retries keep it fresh, `FRESH_S` 180). Order: camera-box gate
  tickets (`priority`) first, then by first ask. Only the HEAD gets the free rig; a 409 carries
  `queue_position` + `queue` + `queued` (the head). The winner's ticket goes; an empty line removes
  the file. A 403 `booking_required` removes the acquirer's ticket (a peer stops on it). A beat more than
  `SKEW_S` 30 s in the future is not fresh. The top-level fields mirror the head, so a server on the
  7.12 code keeps refusing other repos while camera-box waits. The other way round does NOT hold: a
  gate on the 7.12 code rewrites the whole file with its one ticket and drops the peers' tickets, so
  the transition lasts until every gate runs this code. A running holder is never preempted. Two
  waiting camera-box gates are both first in line, but between them the order is NOT enforced: a gate
  takes the lockdir directly, so they race by poll (the jobs that run the gate rarely wait at once:
  the hardware concurrency group serializes the E2E jobs, the deploy job runs after a merge).
- **The camera-box gate** declares `RIG_LEASE_HOLD_SECS` + `RIG_LEASE_REASON` at each acquire attempt
  (never once before a long wait), beats its ticket with them and clears it on every exit (a
  fail-fast or a cancel no longer keeps the peers out for 180 s). `full-path-e2e.yml` declares 5400 s
  (its green release runs of 9.12.2026 held the rig 79-84 min) and takes the lease only AFTER the
  windows-probe CI poll (the gate step follows the fetch step). A declared release is an UPPER bound
  (a holder may free the rig earlier), so the gate waits its budget while the release lies within the
  budget + `RIG_LEASE_FAILFAST_SLACK_SECS` (900 s), and fails fast (exit 44, the holder and the time)
  only beyond it: against restreamer's clamped 75 min that is any gate that arrives after minute 30.
  The POST log line names the requester (`by <repo>#<run_id> hold=<s>[ legacy]`).
  No Discord path exists for an overdue holder or an ask yet: `overdue` and `asks` on the JSON are
  the signal until a dev1 watchdog reads them.
- Tests: `tests/python/test_rig_lease_booking_1580.py`, `…_fifo_1580.py`, `…_declared_hold_1580.py`,
  `tests/python/test_full_path_lease_after_ci_poll_1580.py`. Live: restart the server while
  `held=false` (`systemd/rig-lease-server.README.md`).

### Since issue 1548: a re-run reclaims its own earlier attempt's lease

A GitHub re-run keeps its run id. When the runner host dies mid-run (dev1 rebooted twice on
21.11.2026), the dead attempt's holder kept a fresh-enough heartbeat and an in-progress run, so
the next attempt waited its whole 1800 s and failed `RIG_LEASE_HELD`. `rig_lease_acquire` now
reclaims a holder whose `repo` + `run_id` equal the caller's (`RIG_LEASE_RECLAIMED` + a
`RIG LEASE SAME RUN RECLAIM` warning) before the stale test. GitHub never runs two attempts of one
run at once; a local caller's id is `local-<pid>`. Any other holder is unchanged
(`tests/python/test_rig_lease_same_run_reclaim_1548.py`).

### Since issue 1432: a lockdir with no holder.json is held for 10 s, then reclaimable

`rig_lease_is_stale` (bash) and `rig_lease_state` (python, the GET view) treat a lockdir without
`holder.json` as an acquire in progress until it is `RIG_LEASE_NOHOLDER_GRACE_SECS` (default 10, one
override for both) old; only after that is it a crashed acquire's leftover and reclaimable. Before,
it was stale at once, so the dev1 HTTP acquire could reclaim a lockdir a camera-box gate had just
made (both then believed they held the rig; reproduced in review). The section below describes the
old window, which this closes for the absent-holder case.

**Still open, pre-existing (found in the issue-1432 review, not introduced by it):** two acquirers
that BOTH judge the same old holder stale in the same ~100 ms can both reclaim it, and the later
write wins (`rig_lease_write_holder` rewrites holder.json in place). A rename-aside reclaim like the
issue-857 release would close it, but it needs a compare of the aside's identity with the holder
that was judged stale, or a fresh lease can be moved aside. Reachable only when a stale lease meets
two acquirers at once.

### Known, INHERITED race — a fresh acquire's few-millisecond "absent holder.json" window

`scripts/lib/rig-lease.sh::rig_lease_write_holder` is NOT atomic: it `mkdir`s the lockdir (or reuses
an existing one on reclaim), THEN writes `holder.json`, THEN touches `heartbeat` — three separate
syscalls, not one transaction. A GET landing in the few-millisecond window between the `mkdir` and
the `holder.json` write sees `held=true, holder=null, stale=true` (an absent holder.json is treated
as unconditionally stale/reclaimable, per this server's own fail-closed contract) — so restreamer
could proceed into a lease that is, in fact, being actively (re)acquired at that exact instant. This
race is **inherited from `rig-lease.sh`'s own pre-existing acquire path** (the SAME window already
exists for a fellow camera-box gate calling `rig_lease_acquire` concurrently with another) — #1277's
HTTP mirror does not introduce it, and does not widen it beyond what the bash implementation already
tolerates. Given its consequence is a rare, few-millisecond race with a low-severity outcome
(two acquires landing within milliseconds of each other, not a corruption), fixing it would mean
changing `rig-lease.sh`'s own write ordering (e.g. write-to-temp-then-rename before the `mkdir`
becomes externally visible) — a change to the ALREADY-SHIPPED, heavily-tested #830 acquire/release
protocol, out of scope for this ticket. Tracked here as a known, accepted, pre-existing limitation
rather than silently ignored.

## Why LAN, not tailscale, is the PRIMARY path here (an exception to "address by tailscale")

The global `machine-identities.md` rule says address dev1 by tailscale, not LAN IP, because the
LAN IP drifts when equipment travels to events. That rule assumes the CONSUMER has a tailscale
address to prefer. Here it does not: the stream box (10.77.9.204) has **no tailscale interface at
all** (verified before this was designed — `Test-NetConnection` to dev1's LAN address on port 22 succeeded
over LAN from the stream box; tailscale was never in the picture). So the LAN path is the one
restreamer's runner actually uses, addressed by the NAME `http://dev1:8890/` (it resolves on the rig LAN
from the stream box), never a literal LAN IP: dev1's DHCP address drifted from 10.77.9.103 to 10.77.9.109,
and restreamer's fail-open consumer then silently never waited (found 5.10.2026, issue 1404). Tested from
stream.lan on 5.10.2026: `dev1` OK, `10.77.9.109` OK, tailscale times out, `dev1.lan` does not resolve; `http://100.104.8.125:8890/` (tailscale) is
served identically and stays available for any OTHER consumer that does have a tailscale address.

## Port choice

**8890.** Port 8898 is already claimed on dev1 by dev1's OWN `dantesync` daemon (dev1 is a
clock-sync fleet participant like every other box, per `.claude/rules/dantesync-version-reading.md`
— `dsync --version` is on dev1's own PATH), which serves the SAME `/status` HTTP endpoint every
fleet box does (see `.claude/rules/dantesync-clock-offset-gate.md`); live-verified while writing
this: `curl http://127.0.0.1:8898/status` on dev1 returns a real dantesync JSON status blob
(`mode: LOCK`, `gm_source_ip: 10.77.9.184`), and `ss -ltnp` shows `0.0.0.0:8898 LISTEN`. Port 8899
is the Windows `BundleStateServer` (a completely different protocol, on a different host —
strih/stream, not dev1). Reusing either would either collide with a live service or invite
confusion between two different lease-shaped endpoints on the same box.

## Fail-open direction — restated, because it is easy to get backwards

The rig-lease HTTP server being unreachable/refused/timed-out is **restreamer's problem to
degrade gracefully around, never camera-box's problem to fix reactively**. The camera-box→
restreamer direction was ALREADY protected before #1277 (camera-box's `rig-busy-gate.sh` refuses
while stream OBS is streaming/recording) — this server only closes the REVERSE direction, and only
as an ADVISORY signal for restreamer to wait a bounded time. If this server is down, restreamer
proceeding anyway is the correct, documented behavior — it is not a silent hole, it is the explicit
design (Prístup 1's own trade-off statement: the server is new coordination surface, not a new
hard dependency either side must have to function at all).

## One more read-only route: the cam2 marker log (issue 1404)

The same server serves `GET/HEAD /rig-qpsk-markers.csv` (`text/csv`, `X-Mirror-Age-S`) from
`--serve-dir` (`$RIG_LEASE_SERVE_DIR`: the units set `/run/rig-lease/serve`, the code default is
`/var/lib/rig-lease/serve`, `scripts/rig_serve_files.py`; issue 1603). It is a 404 while its file is
absent, or when the server runs without a serve dir. A file is served only when
`scripts/rig_lease_trust.py` trusts it, and a symlink at its name is a 404, never its target ("The
shared lease dir" below).
- **The serve dir is NEVER the lease dir or inside it.** The lease dir's mere existence is
  `held=true`, so a writer's `mkdir -p` there would fake a held lease. `main()` refuses it; a
  bad owner/mode of the serve dir is checked per file, so it never stops the lease endpoint.
- **`/rig-lease.json`, `/healthz` and the 404 are byte-identical** with and without a serve dir,
  pinned to golden bytes captured from the pre-change server. The marker route sits after them in
  `_handle()`; `_send()` gained only an optional `extra_headers`. An empty `$RIG_LEASE_DIR` now
  means the default, as in `scripts/lib/rig-lease.sh` (`rsf.default_lease_dir()`).
- **The server stays stdlib-only.** The numpy analysis lives in the sampler, never here.
- **`/program-audio.json` is no dev1 route any more (retired 8.10.2026, design 6054654255).** The
  program-audio sampler moved to strih-snv and serves its own `:8891/program-audio.json`
  (`.claude/rules/program-audio-guard.md`, "The host"); every consumer reads that. Running this
  code (a restart while `held=false`, `systemd/program-audio-sampler.README.md` post-merge step),
  the dev1 server answers its plain 404 for the path even when an old payload sits in its serve dir
  (`test_the_dev1_server_no_longer_serves_program_audio`), and the dev1 sampler unit file is gone.
  The payload rules (ages per request, a chain-less MEASUREMENT = UNKNOWN) stay in
  `rig_serve_files.program_audio_response`, used by the sampler's endpoint.
- **Proving a retired file route live: read it while the stale file is still there.** Every file
  route here is already a 404 on the OLD code once its file is absent. A check that deletes the
  leftover first and then reads 404 passes whether or not the server was restarted. Order: restart
  (while `held=false`), wait for `/healthz` (the unit is `Type=simple`, the restart returns before
  it listens), read the route (want 404), then delete the file. On a re-run the file is gone and
  the 404 proves nothing (`systemd/program-audio-sampler.README.md`, the dev1 post-merge block).
- Writer, contract and runbook: `systemd/rig-marker-mirror.README.md`. The running unit picks up a
  change to the routes only after `systemctl --user restart rig-lease-server.service`; do it while
  `held=false`.

## The shared lease dir (issue 1603, dcontroller#259 step 2)

The lease server moves to the dcontroller account (dcontroller#259 step 2, agreed by camera-box
15.12.2026); camera-box's scripts keep taking the lease locally as newlevel. Since issue 1603 both
accounts share ONE place:

- **lockdir `/var/lib/rig-lease/lock`**: the default of `rig_lease_dir` (`scripts/lib/rig-lease.sh`),
  `rsf.DEFAULT_LEASE_DIR`, `rig_lease_booking._default_lease_dir` and the server; `rig-busy-gate.sh`
  reads its queue path through `rig_lease_dir`. The side files `lock-queue.json`,
  `lock-bookings.json` (+ `.lock`) and the release's `lock.releasing.<pid>` sit beside it.
  `RIG_LEASE_DIR` still overrides (every test points it at a temp dir).
- **the parent `/var/lib/rig-lease`** (airuleset#1485): `root:root 0770`, ACL `user:newlevel:rwx`,
  `user:dcontroller:rwx`, the same default entries, `other::---`, no sticky bit. Either account renames
  the other's lockdir aside and deletes its files (the inherited ACL). In sticky `/var/tmp` a lockdir of
  one account could not be removed by the other: a dead lease after the first crash.
- **the serve dir**: both units set `RIG_LEASE_SERVE_DIR=/run/rig-lease/serve`, the tmpfs twin with the
  same ACL (`/etc/tmpfiles.d/rig-lease.conf`, back after every boot; tmpfs: the mirror rewrites a
  multi-MB file every 10 s). The code default is `/var/lib/rig-lease/serve`, dcontroller's code default;
  the unit value wins.
- **Create MODES, not the umask.** Under a default ACL the kernel does not apply the umask: the group
  bits of the create mode become the ACL mask and cap the other account's entry. The shell writers
  create with open modes (`mkdir`, `touch`, `open(.., "w")`, `rig_lease_refresh.py` 0666); the side
  files `0660` (`rig_lease_sidecar.SHARED_FILE_MODE`, the JSON through an `O_EXCL` 0660 temp, never
  `mkstemp`'s fixed 0600); the serve dir `0770` under a default-ACL parent, else `0700`; the marker file
  `0644`. **Never create a lease file `0600` there**: it locks the other account out. No `umask`, no
  `UMask=`: they change nothing in the ACL dir.
- **Trust** (`scripts/rig_lease_trust.py`, camera-box's copy of dcontroller's reviewed module): this
  account's and root's files are trusted; another account's file only when it is a regular, not
  world-writable file in a dir no outsider can write (an access ACL or no group write, owned by this
  account / root, or by the other account inside a root-owned parent with a default ACL). Refused:
  sticky `/var/tmp`, `/home/<someone>`, a plain group dir, anything world-writable, an ACL read error.
  The serve dir never follows a symlink (`read_mirror` opens `O_NOFOLLOW`: a planted
  `rig-qpsk-markers.csv -> <token file>` is a 404); the mirror replaces such an entry at its first write.
- **An unusable parent refuses the acquire** (missing, not a dir, not writable): `RIG_LEASE_DIR_UNUSABLE=<parent>`,
  rc 3, nothing written; the gate stops at exit 46 (`OUTCOME=RIG_LEASE_DIR_UNUSABLE`). Never a `mkdir`
  of the parent (it would lack the shared ACL), never a fallback to `/var/tmp` (two lease places).
  Before issue 1603 such a parent read as a stale lease and the acquire printed `RIG_LEASE_RECLAIMED`
  with nothing written.

### The landing order (the one trap)

The running `rig-lease-server.service` and `rig-marker-mirror.service` keep the dirs they read at
start (`/var/tmp/rig-lease`, `$XDG_RUNTIME_DIR/rig-lease-serve`) until restarted, and their installed
unit files are COPIES in `~/.config/systemd/user/` without the new `Environment=` lines. So this code
reaches dev1 (the checkout the units run from, the runner's E2E) only in the cutover window, with no
lease held: a new-code gate holds `/var/lib/rig-lease/lock` while restreamer reads `/var/tmp/rig-lease`
through the old server; a mirror restarted on the new code before its unit is reinstalled writes
`/var/lib/rig-lease/serve` while the server reads the old place (the marker CSV is a 404).

### The cutover to the dcontroller account (camera-box's steps; dcontroller drives its own)

1. **Free and empty.** `curl -s http://dev1:8890/rig-lease.json`: `held=false`, `queue` empty. If
   camera-box holds it, release it on the OLD place:
   `RIG_LEASE_DIR=/var/tmp/rig-lease RIG_LEASE_RUN_ID=<holder run id> bash scripts/rig-lease-release.sh`
   (the new default no longer names it). Hold nothing new from here.
2. **The new code on dev1.** The release carrying issue 1603 is on main and in dev1's checkout;
   `getfacl -p /var/lib/rig-lease /run/rig-lease` shows both lease accounts `rwx` + the default entries.
3. **Stop and disable camera-box's server**: `systemctl --user disable --now rig-lease-server.service`.
   `:8890` is down until dcontroller's unit listens; restreamer fails open by contract ("Fail-open
   direction" above).
4. **Move the mirror**: `install -m 0600 systemd/rig-marker-mirror.service ~/.config/systemd/user/ &&
   systemctl --user daemon-reload && systemctl --user restart rig-marker-mirror.service`; then
   `systemctl --user show rig-marker-mirror.service -p Environment` names both dirs and
   `/run/rig-lease/serve/rig-qpsk-markers.csv` appears (`-rw-r--r--` + ACL) once cam2's painter writes.
5. **One peer message to dcontroller**: lease free, nothing queued, camera-box's server stopped and
   disabled, the mirror writes `/run/rig-lease/serve`. dcontroller installs and enables its unit on
   `:8890` (same port, same URL) and runs its read-backs.
6. **The held-lease read-back across the two accounts** (after dcontroller's unit listens; airuleset
   proved only an EMPTY lockdir removed across accounts):
   - **camera-box takes, dcontroller releases**: camera-box takes the lease through the real gate
     (`RIG_LEASE_REPO=zbynekdrlik/camera-box RIG_LEASE_RUN_ID=cutover-<stamp> RIG_LEASE_RUN_URL=<dcontroller#259 url>
     RIG_LEASE_JOB=cutover-readback RIG_BUSY_GATE_ITERATIONS=1 bash scripts/rig-busy-gate.sh`, in the
     background: its keep-alive beats). `GET /rig-lease.json` reads `held=true` with that holder (the
     dcontroller server reads newlevel's `holder.json` + heartbeat), and `GET /rig-qpsk-markers.csv` is
     200 (it reads newlevel's marker file). dcontroller then releases it AS dcontroller
     (`rig_lease_release cutover-<stamp>` with its client): `/var/lib/rig-lease` holds no `lock` and no
     `lock.releasing.*` afterwards, and the gate's keep-alive stops on its own (not ours any more).
   - **dcontroller takes, camera-box reclaims stale**: an authenticated HTTP acquire (restreamer's token,
     from dev1) creates the lockdir AS dcontroller (the holder declares `stale_secs` 180); no heartbeat
     follows. After 180 s a camera-box acquire (the gate, or `rig_lease_acquire`: the holder's own
     `stale_secs` decides) prints `RIG_LEASE_RECLAIMED` (newlevel rewrote dcontroller's `holder.json`
     and touched its heartbeat),
     then `rig_lease_release` removes the lockdir dcontroller made. `GET /rig-lease.json` reads
     `held=false`.
   - **the side files**: while one of the above holds the lease, a waiting camera-box gate's ticket shows
     in `queue`, and a `python3 scripts/rig_lease_booking.py grant ...` shows in `bookings` (dcontroller
     reads newlevel's `lock-queue.json` / `lock-bookings.json`).
   Each step's output goes on dcontroller#259 and camera-box's issue 1603.
7. **Leftovers** (camera-box's own files, after every read-back passed): `/var/tmp/rig-lease` (only
   when no holder), `/var/tmp/rig-lease-queue.json(.lock)`, `/var/tmp/rig-lease-bookings.json(.lock)`,
   `$XDG_RUNTIME_DIR/rig-lease-serve`.
8. **A failed read-back**: dcontroller stops its unit, camera-box runs
   `systemctl --user enable --now rig-lease-server.service` after reinstalling its unit
   (`install -m 0600 systemd/rig-lease-server.service ~/.config/systemd/user/ && systemctl --user daemon-reload`):
   it serves the shared dirs as newlevel, which works for one account alone. The finding goes on
   dcontroller#259.

## Supervisor install step

See `systemd/rig-lease-server.README.md` for the full install/verify/enable procedure. Summary:
this ships **intended to run ENABLED** (unlike every alert-watchdog unit in this repo, which ships
disabled) — install the `--user` unit, live-verify both the free and held shapes via curl on the
LAN address, then `systemctl --user enable rig-lease-server.service`. No Windows-side change is
made by this ticket; restreamer's own runner implements the consumer-contract PowerShell above in
ITS OWN repo (restreamer#349), not here.

## Giving a peer (vstack, intercom, ...) a rig window: under camera-box's own lease, never on a free read

9.12.2026 23:28: the lease read free and camera-box sent vstack "cam1 window open"; 23 s later
restreamer's HTTP acquire took the whole rig (`e2e-obs-youtube-test`) and the window had to be
withdrawn. A free read is no reservation. To give a window, take the lease first through the real
gate, which queues camera-box ahead of the HTTP acquirers:
`RIG_LEASE_REPO=zbynekdrlik/camera-box RIG_LEASE_RUN_ID=ops-<ticket>-<stamp> RIG_LEASE_RUN_URL=<ticket url>
RIG_LEASE_JOB=<what> RIG_LEASE_RESOURCES=<atoms> RIG_BUSY_GATE_ITERATIONS=<minutes> bash scripts/rig-busy-gate.sh`
(run in the background; its keep-alive holds the lease). Then tell the peer the holder
(`camera-box#ops-...`) so its own lease check proceeds, and release with `RIG_LEASE_RUN_ID=<the same id> bash scripts/rig-lease-release.sh`
once the peer reports "window closed".

## Testing note — a worktree worker cannot exercise the sourced-bash side locally

`scripts/rig_lease_state.py`'s staleness mirror is verified against `scripts/lib/rig-lease.sh`'s
OWN bash functions only by READING them (this repo's `ci-testing-gotchas.md` worktree-isolation
note: `bash -c '…source lib…'` is refused for a worktree-isolated worker). The pytest suite proves
the Python side's OWN behavior end-to-end (12 pure-decision tests + 5 real-server integration
tests against a genuine `ThreadingHTTPServer` on an ephemeral port via `http.client`) — a
cross-language parity harness (running BOTH the bash functions and the Python mirror against the
same fixture lockdir and diffing their verdicts) was considered out of scope for this ticket
(the mirror is a doc-comment-verified manual port, not a generated one) and is a reasonable
follow-up if the two ever need machine-verified lock-step parity beyond the one shared constant
(`RIG_LEASE_STALE_SECS`/`DEFAULT_STALE_SECS`) this ticket's tests already lock-step.

## Router entry (moved from CLAUDE.md, issue 1552)

- Rig lease read-only HTTP exposure on dev1 (:8890/rig-lease.json — the #830 same-machine premise is false for restreamer's stream-box runner; the restreamer#349 consumer contract, port choice, fail-open direction, PrivateTmp=no gotcha; issue 1383: a holder keeps ITS OWN lease live from acquire to release — `rig_lease_refresh_if_mine` (over `scripts/rig_lease_refresh.py`) bumps the heartbeat + rolls `expected_release_at` to max(current, now + 15 min), beaten by the gate's detached `rig_lease_keepalive_spawn` bridge, the issue-281 heartbeat refresher and the soak's slot loop; identity = the gate's RIG_LEASE_*/GITHUB_* env precedence (no local fallback) or explicit args; a hold CEILING (acquired_at + RIG_LEASE_MAX_HOLD_SECS = the job timeout) keeps the stale-reclaim backstop; dir-FD O_EXCL temp+rename write, never a foreign holder; issue 1404: the same server also serves `/rig-qpsk-markers.csv` from a separate serve dir, never the lease dir; `/program-audio.json` answers 404 once it runs the 8.10.2026 code, the verdict is served by strih-snv :8891; issue 1603: the lease lives in `/var/lib/rig-lease/lock`, shared by ACL with the dcontroller account (create modes, not the umask; `scripts/rig_lease_trust.py`; never a symlink served; an unusable parent = rc 3 / gate exit 46), the landing order and the cutover runbook) → `.claude/rules/rig-lease-http.md` (auto-loads on its `paths:`)
