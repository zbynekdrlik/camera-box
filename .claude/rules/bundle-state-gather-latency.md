---
paths:
  - "scripts/bundle-state-server.py"
  - "scripts/bundle_state_gather.py"
  - "scripts/bundle_state_*.py"
  - "scripts/lib/bundle-state-files.sh"
  - "scripts/lib/bundle-state-files.txt"
  - "scripts/run-bundle-state-server.ps1"
  - "tests/python/test_bundle_state_gather.py"
  - "tests/python/test_bundle_state_server_log.py"
  - "tests/python/test_bundle_state_server_port4455.py"
  - "tests/python/test_bundle_state_split_1386.py"
  - "tests/python/test_bundle_state_files_1386.py"
  - "tests/python/test_bundle_state_windows_split_1386.py"
  - "tests/python/test_bundle_state_*_1567.py"
  - "tests/python/test_linux_obs_readers_no_ssh_1567.py"
---

# bundle-state gather latency + caching (#1222)

## One background snapshot on Linux, `?fresh=1` after a change (issue 1567)

- `bundle_state_snapshot.SnapshotCollector` gathers every 60 s (`--snapshot-every-s`); every GET of
  `/bundle-state.json` is served from it with `snapshot_age_s` (since the gather BEGAN) and
  `snapshot_epoch` (its identity). Every other `*_age_s` in the body is as of the snapshot.
- Older than 3 intervals (180 s) = 503. `curl -f` then fails, so every reader takes its unreadable path
  and the bundle-state watchdog restarts the server. `fetch_bundle_json` refuses an over-age body too.
- **A read that follows a change asks `?fresh=1`**: a gather begun after the request, under the one gather
  lock (E2E version gate, self-heal, A/V apply guard, strih deploy verify, verify-imag; pinned by
  `test_bundle_state_fresh_consumers_1567.py`). A poller never does. An older server ignores the query
  and gathers per request.
- Windows default is 0: no thread, a gather per request, the payload unchanged (the cg OBS box has the
  lowest priority; a standing gather there would be new load).
- Linux-only facets for the dev1 readers: `genlock_audit_lines`, `strih_obs_service`,
  `dsync_version_output`. **A standing dev1 reader never logs in to a Linux OBS box**
  (`test_linux_obs_readers_no_ssh_1567.py`): need something new there = a facet here.

## File layout + the ONE deployed file list (issue 1386)

- **`bundle_state_gather` is the only import name.** The server, `scripts/lib/av-soak.sh`,
  `recording-e2e.sh`'s free-space check and the tests import it. It holds `build_bundle_state` over
  `BUNDLE_STATE_KEYS` (the served key order) and an explicit `__all__` that re-exports the facet
  modules. It appends its own directory to `sys.path`, so a caller that loads it by file path still
  resolves the siblings.
- **The facet modules** (flat in `scripts/`, never imported directly):
  - `bundle_state_log`: the bounded read, in-log time helpers, the timestamped tail, box clock +
    log-head age.
  - `bundle_state_genlock`: banner, fps, genlock markers, the `genlock_lock` facet, render + relock.
  - `bundle_state_audio`: ts_lag, reference band, buffered_ms, the mixer.
  - `bundle_state_vban`: the obs-vban pacer loss.
  - `bundle_state_av_offset`: the dock offset trend, live age, quality.
  - `bundle_state_host`: install scans, NDI latency CSV, tasklist / VB-Matrix, AHK, record dir,
    build sha, byte sha256, the OBS handle count (issue 1406: the pure SystemProcessInformation
    parser + the Linux `/proc` fd read; `.claude/rules/obs-handles-watchdog.md`).
- **The server-side modules** (flat in `scripts/`, imported by the server DIRECTLY, never through
  the facade and never re-exported by it):
  - `bundle_state_windows`: the Windows-only identity readers and their process-lifetime caches:
    the :4455 owner (netstat PID probe + PID-keyed CIM resolve), the ONE tasklist read and its
    OBS / VB-Matrix parsers, the VB-Matrix start time (PID-keyed CIM), the AHK text, and the
    shortcut + NDI runtime (file-stat-keyed PowerShell). They spawn subprocesses and hold state,
    which is why they are not facets.
  - `bundle_state_serverlog`: the ONE timestamped stdout `log()` the server and those readers
    share (the hyphenated server cannot be imported back by a sibling).
  - `bundle_state_video` (issue 1540): `GET /video-connections.json` for dcontroller. A STATEFUL
    log follower held on `_State.video`: the newest log's path + byte offset + running totals, only
    the new bytes read per request, a new log file = a new run. At the server's start it reads only
    the log's last 1 MiB plus the inputs' start lines from the first 2 MiB (issue 1589: strih-snv's
    log was 256 MB on 11.12.2026, and the old start read it whole); a log that appears later is read
    from its start. The genlock audit + dante counters are cumulative (newest value, `counters_since`
    moves when one goes backwards); the JPEG XS `jxs-source` / `jxs-output` lines are per 5-s window
    and summed since the first window SEEN (`counters_since`). Each JPEG XS record also carries its
    newest window's quality (issue 1589): `bpp`, `fps`, the input's receiver cap `bpp_cap` (0 = no
    limit), the output's `bpp_auto` + `encode_ms_avg/max`, `quality_detail`
    (`4 bpp (cap 4) · 30.0 fps · lost 0/5 s`), `quality_health` (bad: no window yet, older than 20 s,
    or 0 fps; warn: loss in the newest window or under 27 fps; a cap alone is ok) and
    `quality_problems`. It never goes through the bounded read: the 5 MB tail covers only ~110 min
    of a session.
  - `bundle_state_video_nodes` (issue 1540 slice 3): `GET /video-nodes.json`, the box's venue node
    list for dcontroller (`bundle_state_video.nodes_payload`, 404 for a box in no venue). It is a
    GENERATED pure-data module: `scripts/video_nodes.py` builds it from the strih fact files +
    camera_resolve + OBS_FLEET (through `dantesync_fleet`'s readers). After ANY change to a fact
    file's hostname / IP / venue / role / cameras, a camera_resolve IP or an OBS_FLEET row, run
    `python3 scripts/video_nodes.py --write` and commit the module (`test_video_nodes_1540.py`
    fails while it is stale), then redeploy the server tree to publish it.
  - `bundle_state_status` (issue 1600): `GET /api/status`, fed by the issue-1575 collector's pass
    (`stream-output-verdict.md`).
  - The server keeps the orchestration (`_windows_*_facets`) and calls the readers through its OWN
    globals, and re-exports every reader, parser and cache its tests reach as `bss.<name>`.
  - **A `bss.<name>` patch reaches ONLY the calls the server itself makes:** the readers
    `_windows_*_facets` calls, and the server's own `log` calls. A call made inside
    `bundle_state_windows` resolves in that module, for example `port4455_owner` →
    `_port4455_owning_pid` → `_parse_netstat_listening_pid`, `obs_process_list` → `tasklist_csv` +
    `_parse_tasklist_obs_process_names`, `vb_matrix_process_list` → `tasklist_csv`, and every
    reader's own `log` WARNING. Patch `bundle_state_windows.<name>` for those; a `bss.<name>` patch there is a
    silent no-op.
  - The caches are the same dict objects in both modules: reset them IN PLACE (item assignment or
    `.update`), never rebind the name.
  - Tests patch `bss.subprocess.run`: `subprocess` is one process-wide module object, so that
    reaches every reader. That is why the server keeps `import subprocess`.
- **A new facet goes into its family module and into `__all__`.** A new function in a module must
  be called through a name the server reaches (`bsg.<name>`): the server tests monkeypatch
  `bss.bsg.<name>`, which only reaches calls made through the facade.
- **The server's `gather_bundle_state` only sequences named helpers** (`_parse_log_facets` over the
  genlock / audio / A/V-offset families, `_gather_ndi_inputs_or_empty`, `_windows_identity_facets`
  behind the ONE `IS_WINDOWS` gate). Each returns a dict of `build_bundle_state` keywords, so a new
  facet never touches an order-sensitive tuple.
- **The deployed server tree is declared ONCE:** `scripts/lib/bundle-state-files.txt`, with the bash
  twin `BUNDLE_STATE_SERVER_FILES` in `scripts/lib/bundle-state-files.sh`.
  - setup-strih.sh step 9 and setup-imag.sh step 28 iterate the array.
  - The Windows runbook (`.claude/skills/genlock`) fetches the `.txt` and then each named file.
  - A new module goes into BOTH lists: `test_bundle_state_files_1386.py` pins them against the
    server's real module-level import closure, so a missing entry fails there.
  - A box missing one module serves no `:8899` at all: the server exits on the ImportError, and the
    Windows supervisor loop restarts it every 5 s. So redeploy the WHOLE list, never one changed file.
  - A re-run `try-restart`s the unit after the install (issue 1540): the server holds its modules in
    memory, so without it a deploy left the OLD tree serving (strih-snv/stream-snv 27.11: new files
    on disk, `/video-nodes.json` 404 from a server up since 24.11). A stopped server stays stopped.
  - Both setup scripts fetch the files from origin `dev` but take the list from the checkout, so
    after the install they run `python3 -I -B -c '…; import bundle_state_gather,
    bundle_state_windows'` against `/opt/camera-box` and `fail` on a partial tree. The facade
    alone no longer proves the tree complete (the server-side modules are outside it), and
    `test_bundle_state_files_1386.py` removes each listed module the check can load and
    requires it to fail, so a module a later change adds must be reachable from that import. `-I`
    keeps a caller's cwd (e.g. `scripts/`) off `sys.path`; `-B` keeps the root-run check from
    leaving a root-owned `__pycache__` in the tree. `-I` also drops the user site-packages, so the
    check imports only the stdlib-only modules (the gather and the server-side ones), never the
    server itself (`obs_phase2` needs `websocket`, a `pip --user` install on some boxes).
- **Proof of neutrality:** `test_bundle_state_split_1386.py` compares against a golden captured from
  the pre-split code (`fixtures/bundle_state_split_1386/golden.json`). It covers every parser over the
  recorded logs + one synthetic all-families log + their bounded reads, and the served JSON on both
  gather paths (key order included). Refresh it (`--write-golden`) only for an intended output
  change. The same file pins the file budgets: each module (the server-side ones too) at most 800
  lines, each function at most 100 own lines. The server (orchestration + HTTP only since slice D)
  is RATCHETED at its current size: a change that needs more room moves a responsibility out into
  a `bundle_state_*` module (listed in both file lists) instead of growing the server.
  `test_bundle_state_windows_split_1386.py` is slice D's proof: a golden captured from the pre-move
  code that runs the REAL readers with only `subprocess.run` scripted. It pins each reader's return
  value, subprocess argv + keyword arguments, log lines and the four caches over every cache and
  failure path, plus the served JSON on both gather paths through the real readers.

## Adding a facet the server gathers on its own (not from the log): the golden refresh recipe (issue 1406)

A new server-side gather (the `obs_handles*` facet reads the live process table) changes BOTH
goldens. Refresh them only after stubbing the new leaf in each harness:

- In `test_bundle_state_split_1386.py` `_server_env`, which STUBS the readers, patch the leaf to a
  fixed non-empty facet on both paths (`bss.windows_obs_handles`, `bss.bsg.linux_obs_handles`). The
  served JSON then proves the wiring on both gather paths.
- In `test_bundle_state_windows_split_1386.py` `_served_steps`, which runs the REAL readers, fake only
  the I/O leaf so it reads nothing: `bsw.system_process_information` -> `None`, and
  `functools.partial(bsg.linux_obs_handles, "<tmp>/no-proc")`. Never let a golden read the test host's
  own `/proc`: a box running OBS would change the capture.
- Refresh both with `--write-golden`, then prove the change is additive against the pre-change
  golden (`git show <base>:…/golden.json`). For every `server` case: old keys + the new keys == new,
  in order. The nested `genlock_lock` is attached AFTER `build_bundle_state`, so the new flat keys
  land before it, not last. `cases`, `host` and `build_bundle_state` must be unchanged; the timing
  keys only gain the new `_timed` name. The windows golden should change only in its
  `gather timing:` lines.

**A new LOG facet the recorded logs never print (issue 1460):** add its line(s) to the synthetic
`fixtures/bundle_state_split_1386/all_families.txt` at an existing timestamp gap (never as the newest
line, which would move every head-age facet), add the parser to `_facets` as a NEW key, refresh both
goldens and diff old vs new. Expect `text_sha256` / `timestamped_tail_lines` to change for the cases
holding that text, and the inserted bytes to move the `bounded:concat` head/tail cut: an age-only
facet there can shift by a second (issue 1460: `audio_mixer_age_s` 646 -> 645). Name every such
input-caused change on the ticket; any other value change is a behaviour change. Keep the inserted
lines in TIME order with their neighbours: a line older than the one before it is a step back that
`_file_order_elapsed` reads as 0, which shifts every later position and the head (issue 1460: lines
at 00:24:20-50 inserted before a 00:24:10 line moved the head +40 s and changed six age facets).

The strih/stream `:8899` server (`scripts/bundle-state-server.py` + pure parsers/builders behind
`scripts/bundle_state_gather.py`) feeds `recording-e2e.sh`'s `[0/8]` version-integrity gate via
`curl --max-time 30`. Two facets grow expensive with real-world session length and had to be
bounded/cached — the SAME lesson applies to any future facet added here: **never let a per-request
gather cost scale with something that grows unbounded over a session (log size, process count,
uptime), and never let a per-request external call (PowerShell/WMI/SSH) run unconditionally when
its result rarely changes.**

## Bounded log read — `bsg.read_bounded_log_text()`

`newest_obs_log_text()` used to read the WHOLE current OBS log on every request; five
`*_from_log` parsers then re-scanned it whole. A ~75 MB, ~13h session log cost ~19s
(~0.25 s/MB), on top of everything else, blowing the gate's 30s budget. Fixed by reading only a
HEAD slice (`LOG_HEAD_BYTES`, 2 MiB — the startup banner, where obs_version/distroav_version/
output_fps/genlock_wall_clock/the first genlock_capability markers all sit) + a TAIL slice
(`LOG_TAIL_BYTES`, 5 MiB — the newest state), joined by `LOG_BOUNDED_READ_SEPARATOR` when the file
exceeds head+tail; a smaller file is returned whole, unmodified.

**Adding a NEW `*_from_log` facet:** confirm it lives in the head (startup-once) or the tail
(newest-state) — a fact only ever printed in the MIDDLE of a growing log is invisible to this
scheme and would need the bounds widened or a new sampling strategy.

**Keep `LOG_BOUNDED_READ_SEPARATOR` digit-free and free of every parser's own keyword tokens**
("OBS ", "DistroAV (Version", "video settings reset:", "genlock:") — a review pass caught it once
carrying the literal issue number, silently contradicting its own "no digits" doc comment (harmless
today only because every current parser's digit pattern is keyword-anchored). Verify with
`test_bounded_read_separator_matches_no_known_facet_pattern` before changing the separator text.

**The bounded read is BINARY** (`open(path, "rb")` + `errors="replace"` decode) — unlike the old
whole-file text-mode read, it does NOT translate a Windows CRLF line ending to a bare `\n`. Every
current parser tolerates this (`splitlines()` strips a trailing `\r`; no regex crosses a line
boundary) — `test_read_bounded_log_text_crlf_log_still_parses` locks it — but a NEW parser added
here must be re-checked against a CRLF fixture, not just an `\n`-only one.

## PID-keyed cache pattern — `port4455_owner()` / `_port4455_owning_pid()`

`port4455_owner()`'s single PowerShell round-trip (`Get-NetTCPConnection` + `Get-CimInstance
Win32_Process` + `Get-Item` VersionInfo) was regularly hitting its 15s subprocess timeout on EVERY
request (live strih evidence) — ~15s of the ~18.7s fresh-log baseline. Fixed with a module-level
cache (`_port4455_cache`, guarded by `_PORT4455_CACHE_LOCK = threading.Lock()` — needed because
`ThreadingHTTPServer` dispatches each request on its own thread, mirroring the existing `_State`
class's own lock-guarded pattern in this file) keyed by the CURRENT owning PID, read via a new
CHEAP `_port4455_owning_pid()` probe. The expensive full resolution only re-runs when the observed
PID changes.

**The cheap probe's own implementation matters — even a "cheap" query can be dominated by
INTERPRETER startup, not the query itself.** The probe was FIRST implemented as its own PowerShell
one-liner (`Get-NetTCPConnection`) — live post-deploy timing showed that command alone costing
~4.1s on strih, PLUS PowerShell's own interpreter cold-start (~5-10s under load), so the "cheap"
probe still cost ~10-15s per request there and the cache above never got a chance to help (a
lighter-loaded sibling box, stream, dropped to 1.3-1.8s with the SAME code). Replaced with
`netstat -ano` (a native C tool, no interpreter startup cost at all) parsed by a new PURE
`_parse_netstat_listening_pid(text, port)` — same signature, same "" contract, so
`port4455_owner()`'s cache logic never needed to know which probe implementation feeds it. **Lesson
for any future "cheap probe": prefer a native tool over a scripting-language one-liner when the
query itself is genuinely trivial — the interpreter startup can dominate the whole cost.**

**Never restrict a diagnostic subprocess's address-family/protocol filter unless you have proven
every real caller only ever binds that one family.** `netstat -p tcp` and `-p tcpv6` are DISTINCT
filters on Windows — `-p tcp` silently returns IPv4 rows ONLY, even though both families display
literally "TCP" in the Proto column when unfiltered. Passing it here would have made the probe
permanently blind to a listener bound on IPv6 (a silent regression to `""` forever — port4455_owner()
short-circuits straight to `("", "")` without even trying the WMI fallback — not merely a
performance cost). Caught by a gated review pass, not by inspection. Fix: pass NO `-p` filter and
let the PURE PARSER's own proto/state check do the real filtering (it already handles both address
families and skips UDP rows correctly).

**This pattern generalizes to any future per-request external-call facet in this server that is
expensive but rarely changes:** probe a cheap, fast-changing KEY every request; only pay for the
expensive resolution when the key differs from what is cached.

**Cache-lifecycle discipline a first-pass implementation missed, caught by the gated review pass —
apply this to ANY future cache added here:**
- **Never cache an empty/degenerate resolved value.** A full resolve that SUCCEEDS (exit 0) but
  returns nothing (the #1067 access-denied shape, a transient WMI flake) must NOT be written to
  the cache — caching it freezes the facet at empty for the rest of the process's cache lifetime
  instead of retrying on the next request, which is WORSE than the pre-fix uncached behavior.
- **Always clear the cache entry on a resolve FAILURE (exception), not just leave it standing.**
  Otherwise a later reuse of the SAME cache key (e.g. Windows PID recycling — a totally different
  process later gets the same PID) can serve an identity resolved long before the failure, under a
  key that has since changed meaning.

## Native tool over PowerShell one-liner — `obs_process_list()` / `_parse_tasklist_obs_process_names()`

`obs_process_list()` (feeds `bsg.obs_process_count_from_listing`) was a PowerShell `Get-Process
-Name 'obs*'` round-trip that regularly TIMED OUT at its own 15s ceiling under sustained OBS render
load — the exact interpreter-cold-start tax the port4455 netstat swap above already diagnosed on
this same box. Replaced with a native `tasklist /FO CSV /NH` subprocess, parsed by a PURE
`_parse_tasklist_obs_process_names()` that reproduces the OLD PowerShell output's exact contract
(newline-joined bare process names, `.exe` stripped) so `bsg.obs_process_count_from_listing` needed
ZERO changes downstream.

**Keep the "is this an OBS-shaped name" pattern in exactly ONE place: `bsg.OBS_PROCESS_NAME_RE`.**
A #1222c review caught this file's own tasklist parser carrying a private duplicate of the same
`obs<digits>` regex `bsg.obs_process_count_from_listing` already used — harmless today (filtering
twice with the identical pattern is a no-op) but a drift risk on a future rename. Any new facet
that needs this same "is this an OBS process name" check must import and reuse the shared constant,
never re-derive its own copy.

## File-stat-keyed process-lifetime cache — `resolve_shortcut()` / `ndi_runtime_version()`

Both facets resolve a value that is effectively STATIC between box changes — a Start-Menu `.lnk`'s
target only changes when an operator re-points it; an NDI runtime DLL's version only changes when
an SDK upgrade replaces the file itself — yet both were paying a full COM/PowerShell round-trip
(6.6s / 8.3s measured under OBS render load) on EVERY single request. Fixed with a process-lifetime
cache keyed by the TARGET FILE's own `(mtime_ns, size)` (a plain `os.stat()`, microseconds): a
changed stat re-resolves and re-caches; a file that cannot even be `stat()`'d skips BOTH the
cache-read check and the cache-write, so it keeps retrying every request rather than freezing on a
guessed value. Same never-cache-empty/never-cache-failure discipline as the PID-keyed cache above.

**When to reach for THIS pattern vs. the PID-keyed pattern above:** file-stat caching fits a facet
whose expensive resolve reads a FILE whose own mtime/size is a trustworthy freshness signal (a
shortcut, a DLL, a config file). The PID-keyed pattern fits a facet whose expensive resolve is tied
to a PROCESS identity that can be cheaply re-checked (a listening port's owning PID). Don't force
one shape onto the other's problem — e.g. don't file-stat-cache something with no backing file, and
don't PID-key something that has no owning process at all.

## Opt-in per-facet timing — `BUNDLE_STATE_TIMING=1`

`gather_bundle_state()`'s `_timed()` wrapper logs one `"gather timing: key=Xs ..."` line per
request when this env var is set — zero cost otherwise beyond a `perf_counter()` call per facet.
Use it live (redeploy + set the env + tail the server log) to find the NEXT bottleneck before
guessing; the ~18.7s fresh-log baseline had at least two independent culprits (the log read and
the port4455 WMI timeout) found only by measuring, not by inspection.

## Router entry (moved from CLAUDE.md, issue 1552)

- bundle-state SERVER internals — gather latency + caching (bounded head+tail log read vs session-length growth, the port4455 PID-keyed cache pattern + its never-cache-empty/always-clear-on-failure discipline, opt-in BUNDLE_STATE_TIMING instrumentation, #1222; issue 1386: `bundle_state_gather` = the import facade over the flat `bundle_state_*` facet modules, the Windows-only identity readers + their caches in the server-side `bundle_state_windows`, and the ONE declared deployed file list `scripts/lib/bundle-state-files.{sh,txt}` pinned to the server's imports) → `.claude/rules/bundle-state-gather-latency.md` (auto-loads on its `paths:`)
