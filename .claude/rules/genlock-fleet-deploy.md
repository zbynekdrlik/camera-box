---
paths:
  - "scripts/deploy-genlock-fleet.sh"
  - "scripts/lib/genlock-markers.sh"
  - "scripts/lib/genlock-stats-abi.sh"
  - "scripts/lib/genlock-fleet-boxes.sh"
  - "scripts/lib/strih-snv-deploy.sh"
  - "scripts/lib/genlock-plugin-deploy.sh"
  - "scripts/lib/obs-clean-close-win.sh"
  - "scripts/lib/mv-reverify-escalate.sh"
---

**Line budget (issue 1372):** `tests/deploy_genlock_fleet.rs` pins `deploy-genlock-fleet.sh` under
1000 lines. The FULL-mode plugin PowerShell blocks (distroav to its ProgramData load path, the paced
obs-vban and, since issue 1425, vlc-video backups + byte-verifies) live in `scripts/lib/genlock-plugin-deploy.sh` as pure printers
(`genlock_plugin_backup_ps` / `genlock_plugin_deploy_ps`); add a new plugin's block there,
never inline in the main script. The stats-ABI blocks live in `scripts/lib/genlock-stats-abi.sh`
for the same reason (issue 1302), and since issue 1426 the box list itself (`fleet_normalize_boxes`,
`fleet_deploy_order`) lives in `scripts/lib/genlock-fleet-boxes.sh` and the per-box Linux apply loop
(`strih_lx_apply_all`) in `scripts/lib/strih-snv-deploy.sh`, and since issue 1505 the Windows
pinned-zip routing in `scripts/lib/genlock-windows-pin.sh`; the script sits at 946 lines (issue 1522).

## Every full deploy records the frontend's stats ABI (issue 1302, design 6028838843, ROZHODNUTÉ 6030159870)

The frontend (obs64.exe / `bin/obs`) allocates `struct obs_genlock_stats` AND `struct
obs_genlock_output_stats` on its stack and passes no size to `obs_source_get_genlock_stats` /
`obs_output_get_genlock_stats`, so a library that fills a bigger struct than its frontend knows writes
past the frontend's copy and OBS crashes. Live 7.10.2026: stream ran a stats-v3 build after a FAST
(obs.dll-only) deploy while dev carried v4.

**There is no FAST deploy any more (issues 1505 + 1522).** The pinned obs release ships the full
bundle only, so `--fast` is refused for a Windows box (exit 2, `fleet_win_pin_mode_ok`), and issue 1522
removed what that made unreachable: the obs.dll-only copy step, the step-(0f) stats-ABI gate
(`genlock_fast_abi_gate_ps`) with its bash reference decision (`genlock_fast_abi_verdict`), the FAST
branches of the plugin and stats printers, and the rc-3 refusal of `genlock_stats_abi_resolve`.
`build_windows_deploy_program` still takes MODE (every caller passes it) and REFUSES anything but
`full` by name with rc 2 and no program. Every deploy now ships the frontend with the library, so the
pair is RECORDED next to the build, never compared at deploy time. The `--fast` flag remains (the
Linux boxes and imag deploy their full bundle whatever it says).

- **The ABI is a PAIR: both struct versions.** The planner carries it as ONE value
  `<stats>:<output_stats>` (e.g. `4:1`; `genlock_stats_abi_is_pair`). The box marker
  `GENLOCK_STATS_ABI.txt` holds it as two lines: the stats version, then `output_stats=<N>`.
- **Every full-bundle deploy the planner drives records the frontend's pair** in
  `GENLOCK_STATS_ABI.txt` next to `GENLOCK_BUILD_SHA.txt`:
  - The Windows program removes it at step (3c), right before the copy (`genlock_stats_abi_clear_ps`;
    fail-closed, `-ErrorAction Stop`, so a marker it cannot remove stops the program before the copy),
    so a copy that fails half way never names the new frontend's pair.
  - It writes the new pair at step (5b) (`genlock_stats_abi_marker_ps PAIR`, after the other markers,
    through `Write-MarkerAtomic` with a two-element array: one CRLF line each). A Windows box takes the
    pair from the pinned release's manifest (`fleet_win_pin_stats_abi`, only when its release block
    names the pin).
  - The Linux legs write it through `genlock_write_markers`' 5th argument, the pair. The imag program
    passes it. strih-snv gets it as `bundle/GENLOCK_STATS_ABI.txt` in the marker format, staged by the
    planner after `strih_lx_prepare` (`genlock_stats_abi_stage`, the pinned manifest's pair).
    `setup-strih.sh` reads it back from the STAGE with `genlock_stats_abi_pair_from_marker` (it sources
    `genlock-stats-abi.sh`), never from `/opt/obs-genlock`, which still holds the previous deploy's marker.
  - `setup-imag.sh`'s inline copy of `genlock_write_markers` does the same, behaviour for behaviour
    (pinned by the pytest); its own provisioning install cannot name the pair, so it REMOVES the marker.
  - Anything but a complete pair (a bare stats version too) removes the marker, with a note: a marker
    never names one struct alone.
- **imag's pair comes from its anchor build's own obs.h.** `genlock_stats_abi_resolve SHA REPO [FETCH]`
  reads `vendor/obs-studio/libobs/obs.h` AT the deployed commit from the checkout's object store (`show
  <sha>:<path>`, plan AND execute mode, before any box is touched) and takes the ONE
  `#define OBS_GENLOCK_STATS_VERSION` and the ONE `#define OBS_GENLOCK_OUTPUT_STATS_VERSION`. It is
  called only for `anchor_rest` (imag: every other OBS box is on the pinned release).
  - Execute mode first fetches that ONE commit from origin when the stats define is unreadable (the
    commit is not in the checkout). Full 40-hex SHA only, `GIT_TERMINAL_PROMPT=0`, 120 s bound, git's
    own message kept on stderr when it fails. Plan mode never fetches, so a test's short SHA never
    reaches the network.
  - Still unreadable (a missing / duplicate / malformed define, named in the message): a WARNING, the
    pair is "" and the imag program REMOVES the box's marker. It never refuses a run (always rc 0).
- **The marker reader is locale-independent** (review round 1 of issue 1302).
  `genlock_stats_abi_pair_from_marker` / `_genlock_stats_abi_marker_fields` split on LF, strip the
  explicit ASCII set ` \t\r\v\f` inside a line, skip blank lines, require line 1 a version and line 2
  `output_stats=<version>` (case-sensitive), no third line, and read a NUL byte as `?` (bash `read`
  would drop it silently); an unreadable stdin reads as no marker, never an abort of its caller. Every
  bash `=~` pattern spells its sets out (`[123456789][0123456789]{0,8}`; the hex SHA set and the
  define-name letters likewise): a bracket RANGE such as `[1-9]` follows the locale's collation, and
  under en_US.UTF-8 it also matches Arabic-Indic, superscript and fullwidth digits; a pytest refuses
  any `X-Y` range inside a bracket on a bash `=~` line of the stats-ABI code. A pair that reaches the
  builders is validated first, so a quote in an operator `--sha` never reaches either program.
- **A struct change must bump its version** (the rule in obs.h's comment). The marker records versions,
  so the pytest pins each struct's body (comments stripped, the first 16 hex digits of its sha256) to
  its version: a field change without a bump fails CI.
- **Tests:** `tests/python/test_genlock_stats_abi_1302.py`:
  - the reader (the repo's obs.h, a throwaway two-commit repo whose working tree differs), the marker
    reader over its vectors (whitespace, CRLF, a lone CR, malformed lines, non-ASCII digits, NUL bytes);
  - the FULL program for stream + resolume: (3c) before the copy and RUN in pwsh against a read-only
    directory (fail-closed), (5b) after the build-SHA marker or the removal for an unknown pair, the
    (5b) writer run in pwsh and read back by the bash reader as the same pair, a pwsh parse + PS-7-only
    token scan of every program; the fast program and the (0f) gate gone, a fast MODE refused rc 2;
  - the `--plan` CLI (imag's pair from obs.h, an unreadable one warned + removed), the execute-mode
    order and the Linux legs (the writer, the staged file, the read-back, the round trip to the
    install dir).

  A harness that runs bash with a variable value passes it as an ARGUMENT (`"$1"`), never inside
  the script text: the first draft interpolated an injection vector and its own `rm -rf /` ran (GNU
  rm refused the root). Injection vectors print `INJECTED`, never a destructive command.

# One canonical genlock deploy path across the whole rig (#789 bod 4 + bod 5)

`scripts/deploy-genlock-fleet.sh` is the SINGLE entry point for deploying the OBS genlock build to
strih + stream + imag from ONE anchor CI run id. Before it, each box had its own uncommitted path
(strih/stream = the prose runbook in `.claude/rules/rig-state-inspection.md §5`; imag =
`setup-imag.sh`) from THREE separate workflows/run-ids, so imag routinely lagged and refused the
Full-path E2E at the `genlock_parity` preflight (the recurring #923/#932 pain).

## The shape (a PLANNER + bounded ssh-executor, same as `launch-obs-genlock.sh`)

- **No `--plan` = EXECUTE, on every arm.** `--yes` only confirms the box-backup RETENTION deletions;
  leaving it out never makes a dry run. `deploy-genlock-fleet.sh --boxes strih-pp` (no `--plan`)
  stopped strih-pp's OBS, ran setup-strih and restarted OBS on 11.11.2026 00:14 when a plan was
  intended. To read the plan, pass `--plan --run-id ... --sha ... --stage ...` explicitly.

- Pure builder functions emit each box's program; unit-tested by sourcing (`tests/deploy_genlock_fleet.rs`).
- **Windows (resolume) is EMIT-ONLY** — a bash script cannot drive the `win-*` MCP
  (`win-ssh-vs-mcp` HARD rule), so it PRINTS the PowerShell program the agent pastes into the box's
  MCP Shell. **imag and strih-snv are Linux** (file copy + CLI = Context B), so execute mode actually
  ssh-deploys them (strih-snv: `scripts/lib/strih-snv-deploy.sh`, issue 1317 part 6 — below).
- `--plan --run-id <id> --sha <headSha> --stage <dir> [--full|--fast] [--boxes …]` prints the whole
  plan offline (no network) — this is the tested surface. Execute mode (`--run-id …`) resolves
  + downloads + deploys live (supervisor-driven; the download/scp/ssh glue is untestable offline).

## The strih is strih-snv; the Windows `strih` arm is RETIRED (issue 1317 part 3, M4 cut-over 20.9.2026)

The STRIH-SNV Windows PC is gone and 10.77.9.202 is the Linux strih-snv. So:

- **Default fleet = `strih-snv,stream`** (canonical order `strih-snv,stream,imag,resolume`). `--boxes
  strih` is REFUSED by name ("RETIRED … the strih is strih-snv"), and every per-box Windows function
  (`fleet_box_mcp` / `fleet_box_ip` / `fleet_box_ahk_script` / `fleet_box_ahk_prefer`) returns 2 for
  it. `build_windows_deploy_program BOX … HAS_AHK=1` for a box with no AHK identity is a loud rc 2 —
  it used to fall back silently to the retired strih's `D:\_APPS` path.
- **The per-box constant table lives in `scripts/lib/genlock-fleet-boxes.sh`**, sourced by this
  script AND `launch-obs-genlock.sh` + `obs-self-heal-install.sh` (three copies of the MCP/IP/AHK
  facts before). Addresses + the AHK fact come from `scripts/lib/obs-fleet.sh` (`obs_fleet_host`,
  `obs_fleet_has_ahk`); imag keeps its `imag` ssh alias. Registering a box = one lib edit + its fleet
  row. The move was byte-neutral for stream / resolume / imag (plan output diffed identical, full +
  fast); keep `tests/deploy_genlock_fleet.rs`'s `per_box_table_lives_in_the_shared_lib_1317` green
  (no inline redefinition, no `win-strih` / `.202` in the lib, deploy script < 1000 lines).
- **The strih-snv plan is `emit_strih_lx_plan`, NOT `emit_imag_plan`.** The old arm printed the imag
  program under a `box=imag` header — it restarts `imag-obs.service`, a unit strih-snv does not have,
  so it would have failed AFTER installing bytes. strih-snv installs the strih FULL artifact
  (`obs-genlock-linux-x86_64-strih`, also under `--fast` — fast is Windows-only) into `/usr` through
  `setup-strih.sh` (release-parity gate, runtime packages, /usr prefix, chrome-sandbox) and is
  supervised by `strih-obs.service`. **Every plan line is a `#` comment** (the issue-1295 saved-.ps1
  parse rule holds for a mixed plan).

## The PP Linux boxes take the SAME arm (issue 1426) — dial the fleet NAME, an away box is AWAY

Before issue 1426 the planner knew only strih-snv / stream-snv / imag / resolume-snv, so the 13.10.2026
PP roll was done by hand and strih-pp went back to an older build the next day with nothing noticing
until the fleet-parity watchdog. Now:

- **Which boxes take the Linux arm:** every obs-fleet `linux-genlock` row that has a fact file
  `scripts/strih-boxes/<box>.env` (`fleet_box_runs_setup_strih`): strih-snv, strih-pp, stream-pp.
  imag is linux-genlock with no fact file and keeps its own setup-imag path. A new venue's Linux OBS
  box is one fleet row + one fact file; no planner edit.
- **Order + default:** `fleet_deploy_order` = the setup-strih boxes in fleet row order, then
  stream-snv, imag, resolume-snv, resolume-pp, grading-pp. The default `--boxes` stays
  `strih-snv,stream-snv`; the PP boxes are named explicitly (`--boxes strih-pp,stream-pp`).
- **The PP Windows boxes (issue 1505):** resolume-pp (`win-resolume-pp`, `resolume-pp.remote.lan`, AHK `guard`,
  title profile `cg`) and grading-pp (`win-grading-pp`, the PP grading notebook, computer name
  NOTEBOOKASUS, no DNS name from dev1 so its fleet row dials `10.76.8.62`, AHK `0`, NO title check: its
  obs64 title reads the projector `Projektor - Program`). Both are explicit-only, take the pinned zip
  through the one Windows program, and get a generic STEP -1 identity line
  (`fleet_box_identity_confirm_note`: confirm `$env:COMPUTERNAME` = the `OBS_FLEET_IDENTITY` name in
  the box's MCP Shell). Adding another Windows box = its fleet row + its arm in `fleet_box_mcp` /
  `fleet_box_ip` / `fleet_deploy_order` + the two `case` lists in deploy-genlock-fleet.sh.
  **grading-pp loads DistroAV from `Program Files\obs-plugins\64bit`** (no ProgramData copy, read
  15.11.2026). The program handles that on any Windows box (next section's step 6e).
- **Dial the fleet NAME, never the venue IP.** A PP box is dialled at its obs-fleet row host
  (`strih-pp.remote.lan` / `stream-pp.remote.lan`, which dev1 reaches through companion-pp), via `fleet_box_ip`. The
  fact file's `STRIH_IP` (10.77.8.x) is the box's address on its own venue LAN and is not routable from
  dev1 (the avsync-venues rule). A `traveling` row must dial a plain DNS name that is NOT an
  address (`strih_lx_dial_host_check` / `strih_lx_is_dns_name`, spelled-out ASCII sets): a row that
  holds an IP is refused with exit 3 naming the box. strih-snv (`always`) keeps the dotted-IPv4 rule
  and its `STRIH_LX_IP` override. `STRIH_LX_IP` never applies to a PP box.
- **One download + one tree, per-box everything else.** `strih_lx_prepare ... <boxes>` resolves EVERY
  box (dial host, the venue guard hosts, the fact-file hostname, its own `run-setup.<box>.sh`) before
  any box is touched, downloads the strih FULL artifact once and archives the tree once. `strih_lx_apply
  SHA BOX` copies that box's runner to `repo/run-setup.sh` and runs the unchanged steps with
  `setup-strih.sh --box <box>` / `verify-strih.sh --box <box>`; every error reads `[<box> <step>]`.
- **The rig-busy guard reads the box's VENUE** (`strih_lx_guard_hosts`): the venue is the fact file's
  `STRIH_VENUE`; its strih is the box itself when its `STRIH_ROLE` is strih (the dial host, so the
  strih-snv override is read where it is dialled), else the venue's one strih-role fact file
  (`strih_lx_venue_strih_box`) at its fleet host; its stream is the ONE venue table's
  `avsync_venue_host` (a stream-role fact file, else the declared Windows stream-snv). strih-snv reads
  exactly what it read before (its dial IP + 10.77.9.204); both PP boxes read `strih-pp.remote.lan` +
  `stream-pp.remote.lan`. Every fact read goes through `strih_box_parse_file` (`strih_lx_fact`, also used by
  `strih_lx_tree_check`); the plan and the execute arm read the same checkout's fact files.
- **Plan == execute routing:** both pick the Linux arm with `fleet_box_runs_setup_strih` first, so a
  box that later gains a fact file can never get the Windows plan and the Linux execute.
- **AWAY, never a failure:** a `traveling` box whose identity ssh does not connect (rc 255 = ssh could
  not connect or resolve, rc 124 = the bound) prints one `AWAY: [<box>] ...` line and is skipped
  (`strih_lx_apply` rc 6, nothing changed, no fleet-log line); the other boxes go on and the run exits
  0. Any other ssh failure (a wrong password is sshpass rc 5) is still a named exit 4. An `always` box
  (strih-snv) that does not answer stays exit 4.
- **Exit 5 stops only that box:** `strih_lx_apply_all` logs each box the moment it is known (`<box>` or
  `<box>:accept-failed`), goes on with the next Linux box after an acceptance failure, and returns 5
  at the end; the non-Linux boxes (Windows programs, imag) are WITHHELD with the same NOTE as before.
  Any exit 4 still stops the whole run at once.
- **The SNV output is byte-identical.** `tests/fixtures/deploy_genlock_fleet_plan_strih_snv_1426.txt`
  is the `--plan --boxes strih-snv` output captured from origin/dev before the change (date masked,
  HOME=/home/newlevel). Before merging the change every SNV box set (strih-snv, strih-snv,stream-snv,
  the full SNV fleet, full and fast, stdout + stderr) was diffed identical.
- **Tests:** `tests/python/test_deploy_genlock_fleet_pp_1426.py` (the golden, the PP plan per box, the
  order, unknown / undeployable boxes, and the execute arm with host-aware stubs: both PP boxes dialled
  by name with the PP venue guard, an AWAY box skipped, an unreachable strih-snv still exit 4, an
  acceptance failure on one box). The stub `ssh` answers `hostname` with the dialled host minus `.lan`.

Live (supervisor, never a worker): roll strih-pp + stream-pp to the anchor build with
`scripts/deploy-genlock-fleet.sh --run-id <anchor> --boxes strih-pp,stream-pp`; the fleet-parity
watchdog then reads no PP outlier.

## strih-snv EXECUTE arm (issue 1317 part 6) — `scripts/lib/strih-snv-deploy.sh`

`deploy-genlock-fleet.sh --run-id <id> --boxes strih-snv` deploys the production strih end to end;
it replaced the supervisor's ad-hoc scratch script, which twice failed half-silently (the box's
`/tmp` is a 7.5 GB tmpfs, each stage ~2.2 GB, rsync died `Disk quota exceeded` rc 11 and the old
build kept running with nothing refusing). The arm is a sourced lib (the deploy script has a
< 1000-line budget pinned by `per_box_table_lives_in_the_shared_lib_1317`), and the `--plan` arm
prints the SAME remote-command builders (`strih_lx_plan_steps`). Each failure =
`ERROR: [strih-snv <step>] failed (rc=N): …`; a failed strih-snv writes NO fleet-log line.

**Two phases — every requested box resolves BEFORE any box changes.** `strih_lx_prepare` (exit 3, box
untouched) runs before the Windows and imag resolution; `strih_lx_apply` (exit 4) runs after them and
before the imag ssh deploy. A default `strih-snv,stream` run with no Windows build at the SHA can
therefore never leave the production strih on a different commit than stream (genlock_parity).
The Windows paste-programs are printed only AFTER strih-snv VERIFIED (nobody pastes stream while the
strih apply can still fail), and the verified strih-snv gets its OWN fleet-log line at once (the rest
of the fleet is logged at the end), so a later imag failure never hides the strih deploy.

1. **prepare** — the `linux-genlock.yml` run at the anchor SHA; the artifact is REFUSED unless its
   `GENLOCK_BUILD_SHA.txt` is the canonical SHA and its `BUNDLE_MANIFEST.json` carries the
   `lib/x86_64-linux-gnu/libobs.so.30` sha256 (the read-back needs it). The dial host must be a dotted
   IPv4 (`strih_lx_is_ipv4`; the fleet row is one, a DNS name is refused, a
   flag-shaped / mistyped override is refused). The box's OWN address is not the dial host: since
   issue 1361 setup-strih.sh reads it from the box's fact file, so the runner exports no STRIH_LX_IP.
   The provisioning tree is the COMMITTED `scripts/ systemd/` + `vendor/realtek-r8152` (the
   rig NIC driver source setup-strih step 1b builds through DKMS, issue 1391) + every
   `STRIH_PROGRAM_AUDIO_FILES` entry outside those dirs (the two vendored av-sync-dock headers the
   step-16e decoder shim builds from, issue 1404) of the checkout (the archive of HEAD — uncommitted
   edits never ship) + a generated `run-setup.sh`. The ONE list is `strih_lx_tree_paths`: a new
   file setup-strih reads outside `scripts/` goes into it, or the deploy fails mid-install after the
   OBS stop (live 8.10.2026: step 16e, `camera-box-audio.hpp not found`). The tree must carry
   `scripts/strih-boxes/strih-snv.env` plus the intercom routing file that fact file's
   `STRIH_INTERCOM_CONFIG` names (read with sed, never sourced on dev1); it is the checkout's tree,
   not the bundle's SHA (a scripts-only fix never triggers a genlock build; setup-strih.sh is box
   config — the same split as imag's `genlock-markers.sh`). Token: `STRIH_LX_GH_TOKEN` (read-only)
   else `gh auth token`.
2. **preflight** — the box's `hostname` must equal the fact file's `STRIH_HOSTNAME` (a dial override
   that reaches another box would otherwise be provisioned AS strih-snv: its hostname, IP, NTP-master role), and no previous `setup-strih.sh` may still run (`pgrep -x`): the sweep
   would delete the stage it is reading and a second installer would race it. LAST, immediately
   before the first mutation: the shared rig-busy guard `stray_session_check_assert` at the strih-snv
   dial IP + the obs-fleet stream host — strih or stream streaming/recording = exit 4 naming what is
   live, nothing changed (`.claude/rules/rig-mutation-broadcast-guard.md`, third caller). The SAME
   guard runs again right before step 5's stop (exit 4 in step `stop`, OBS NOT stopped). prepare
   resolves its inputs (stream host, the `obs_phase2.py` dir via `STRIH_LX_OBS_PHASE2_DIR`, the
   guard's presence, `python3`) so a missing one is exit 3 before the box is touched.
3. **sweep** — `mkdir` + `touch` the stage FIRST (it is then the newest `genlock-stage-*`), then the
   EXISTING `obs-backup-retention.sh --local-sweep` decision with **`--stages-only`** (added here: the
   dated rollback backups are never touched), keep-runs 1 / keep-days 0, **as the operator** (the
   stage dirs are the operator's; no sudo, so no password line ever reaches a shell), fed the script
   from the committed tree, at the deploy's own host. The deploying stage is re-checked; any other
   stage dir still present is a loud WARNING (the rsync is the hard gate).
4. **stage** — `rsync -a --delete --timeout=120` bundle → `/tmp/genlock-stage-<sha>/bundle/`, tree →
   `…/repo/` (ONE per-sha dir the next sweep removes whole; the old fixed `/tmp/strih-snv-deploy-repo`
   is gone). **OBS is still running** — an rsync failure exits 4 BEFORE anything is stopped.
   **A redeploy at the SAME obs pin reuses that stage dir (issue 1515).** setup-strih (root) puts the
   box's OWN per-box release pins into `repo/shading-release/` etc. (strih-snv's REST shading pin), so
   the repo rsync protects `/shading-release/` `/intercom-release/` `/obs-release/` from `--delete`
   (`strih_lx_repo_rsync_filters`; without it: rc 23, live 13.11.2026), and the root child hands
   `repo/` back with `chown -R --reference=<stage>` before `setup-strih.rc`, so the operator's sweep
   can remove the stage later. A MANUAL `sudo verify-strih.sh` from the stage tree must run as
   `sudo env PYTHONDONTWRITEBYTECODE=1 ./scripts/verify-strih.sh --box <box>` (the deploy's own does):
   without it root writes `scripts/__pycache__` into the stage and the next same-pin deploy fails at
   `[stage]` rc 23 again (live stream-snv 13.11.2026). A pytest of rsync behaviour needs stand-in files of DIFFERENT lengths:
   rsync's quick check skips equal size + same-second mtime, and a same-user 0555 dir is no stand-in for
   root ownership (rsync makes a dir it owns writable before deleting in it).
5. **stop** — delegated to `/usr/local/bin/strih-obs-stop.sh` (plain mode = `systemctl --user stop`,
   so the unit `ExecStop` runs and `Restart=on-failure` stays quiet) + a bounded wait for the unit AND
   every `obs`. The deploy itself sends no signal; the stop code's own SIGTERM → grace → SIGKILL ladder
   is the unit's contract. Not stopped in 30 s = exit 4, nothing installed, best-effort start.
6. **setup** — `sudo -k -S … bash <stage>/repo/run-setup.sh`, stdin = the sudo password line then
   `ghtoken:<token>`. The runner reads the token line (skipping a password line a NOPASSWD sudo left
   unread), writes `GH_TOKEN STRIH_LX_BUNDLE_SRC=<stage>/bundle` (+ `CAM_PW` / `STRIH_NDI_PEER` when
   set) into a 0600 `<stage>/.runner.env`, and re-execs itself as a SYSTEM transient unit
   (`systemd-run --unit=strih-snv-setup-<epoch> --collect`) to run `setup-strih.sh --box strih-snv`
   DIRECTLY (the explicit fact-file box, issue 1361) and write `<stage>/setup-strih.rc`; the child
   sources the env file and deletes it at once; dev1 polls the rc
   (default 45 min). An ssh drop cannot kill the install mid-apt; the token is never an argv.
   **Never `setsid nohup` (issue 1411):** setsid leaves the child in the ssh session scope under
   `user-1000.slice`; on a FRESH box step 11's desktop purge ends the last GUI session, systemd stops
   the user slice and kills setup-strih mid-apt with no rc (new strih notebook, 11.10.2026 --
   journal `session-N.scope: Killing process … (setup-strih.sh) with signal SIGTERM`). A killed
   apt leaves dpkg half-configured: `dpkg --configure -a` before the re-run. **OBS is never started over a still-running installer**: a launch whose ssh returned
   non-zero while setup-strih.sh runs is THIS deploy's detached installer (the preflight saw none), so
   the deploy follows it through the rc poll (WARNING, not a failure — never the strih left dark); an
   rc timeout with the installer still running (or the box unreachable) is exit 4 "wait for
   setup-strih.rc" without a start; a genuine failure (rc != 0, or no installer running) gets the log
   tail + a best-effort start + exit 4; a failed launch with the box UNREACHABLE (installer state
   unknown) is exit 4 at once, no start, no 45-min poll. setup-strih's pending-reboot warning (rc 0)
   is printed as a NOTE — the grep is keyed on that warning's own box-agnostic text (`, then run
   verify-strih`; the line reads `reboot <box>, then run verify-strih.sh --box <box>`, a test pins it
   in setup-strih.sh), never on "next boot", which the baseline prints on routine lines every run. A
   settle time the observable read-back window `(polls - 1) x secs` cannot outlast is refused in
   prepare (exit 3).
7. **start + verify** — touch `<stage>/obs-start.marker`, start the unit, then the issue-1399 session apps
   (`STRIH_SESSION_APP_UNITS`, setup-strih installs them enable-only; the remote rc stays OBS's, an app
   that does not start is a WARNING, `.claude/rules/strih-session-apps.md`), then poll (default 24 x 10 s)
   and REFUSE unless the polls pass `strih_lx_deploy_verdict` (marker == canonical,
   installed `libobs.so.30` sha256 == the manifest's — the BYTES, not only the marker, since `:8899`
   serves the same marker file — unit `active`, `render tick ENABLED` in an OBS log newer than the
   start marker, `:8899 genlock_build_sha` == canonical, and since issue 1485 on a strih-role box the RUNNING intercom
   hub's `/api/version` (read on the box at 127.0.0.1:8790) == the intercom pin's version, and since
   issue 1387 the JPEG XS program output `jxs=off|started` -- an enabled output that failed, retries,
   restarts or has not started yet keeps the poll refusing, `jxs-link.md`, and since issue 1425 the
   started OBS's `abuf=` = FIXED at the box fact `STRIH_AUDIO_BUFFERING_MS`, `genlock-audio-buffering-floor.md`) AND `strih_lx_stable_verdict` holds the SAME
   non-zero MainPID and NRestarts from the first good poll for `STRIH_LX_VERIFY_SETTLE_SECS` (default
   90 s; a bad poll restarts the window). A `Type=simple` unit reads `active` between crash-loop
   restarts, and the one crash loop seen on this box (the CEF trap) cycled every ~60 s, so neither a
   single `active` read nor two adjacent 10 s polls prove the new OBS runs. The tick grep is
   `LC_ALL=C grep -a` like every other render-tick reader. The dial host must be four octets 0..255
   (`strih_lx_is_ipv4`).

Every ssh is `sshpass -p … timeout ${STRIH_LX_SSH_TIMEOUT:-180} ssh …` (`timeout` INSIDE sshpass so
the password prompt still reaches sshpass's pty).

Tests: `tests/deploy_genlock_fleet_strih_lx_exec_1317.rs` runs the REAL script with `gh` / `sshpass` /
`ssh` / `rsync` / `curl` stubbed on PATH (the ssh stub dispatches on the remote command text — keep
the step commands' distinguishing substrings: `pgrep -x setup-strih.sh`, `--local-sweep`, `LEFTOVER`,
`setup-strih.rc`, `run-setup.sh`, `, then run verify-strih`, `setup-strih.log`, `strih-obs-stop.sh`,
`GENLOCK_BUILD_SHA.txt`, `--user start`), plus the generated runner (root check stripped for the test)
and `--stages-only` on real temp dirs. A test SHA must stay SHORT hex — a 40-hex literal trips the
secret-staging hook. Remaining supervisor step after a green execute: the WS filter-enum survival
check (printed as ACCEPTANCE in the plan); after a reboot-pending run, `verify-strih.sh --box strih-snv`
after the reboot.

## GOTCHA — setup-strih.sh's own final gate FAILS while the deploy has OBS stopped (issue 1317 part 6)

`setup-strih.sh` step 17 runs `verify-strih.sh --box <box>` and, when no reboot is pending (the live
box boots `preempt=full`, so none is), `fail`s on it. The deploy stops OBS BEFORE setup (the libs are
replaced under a running OBS otherwise), so verify item 1 "OBS running" and the :4455 item always fail
there → setup exits 1 after EVERY install step succeeded (the old scratch script never noticed: it
ignored the rc). The arm therefore accepts exactly that failure — rc 1 AND the step-17 line `verify-
strih.sh acceptance gate did not pass` among the log's last lines (`fail()` exits at the first
failure, so nothing else failed) — starts OBS, passes the read-back, and then runs `sudo
verify-strih.sh --box strih-snv` from the staged tree ITSELF as the acceptance gate. Its failure is
**exit 5**, not 4 — the new build IS installed, running and read back; verify-strih grades the whole
box, incl. items no deploy changes (e.g. the dantesync offset item on the NTP master) — the error lists
the verify FAIL lines and the fleet log records `strih-snv:accept-failed`. A read-only root run of
verify-strih.sh on the healthy box (24.9.2026) was ALL CLEAR in 9 s (inside the 180 s ssh bound). A test pins the gate text in setup-strih.sh. The clean fix is a deploy mode in
setup-strih.sh that skips step 17 (it belongs to the provisioning lane) — returned as a follow-up
candidate in the part-6 LANE-RETURN; until then do NOT "fix" the arm by ignoring setup's rc.

## Same-SHA anchor resolution — only imag takes an anchor build now

Since issue 1487 (Linux OBS boxes) and issue 1505 (Windows OBS boxes) every OBS box except imag
deploys the pinned obs release (`.claude/rules/obs-pinned-release.md`); camera-box's own
`windows-genlock*.yml` build is retired and a pin without the Windows zip refuses a Windows box.
`--run-id` is the ANCHOR for imag only: its `headSha` is read, then `fleet_pick_run_at_sha` picks the
SUCCESSFUL `linux-genlock.yml` run AT THAT SAME SHA (`gh run list --json databaseId,headSha,conclusion
| fleet_pick_run_at_sha SHA`). No run at the SHA fails loud (build it first — the tag-dispatch recipe
in `rig-state-inspection.md`'s #923 note). A run without imag needs no `--run-id`.

## GOTCHA — a Windows deploy that stops AHK MUST restart it (verified) BEFORE handing off to `launch-obs-genlock.sh`

strih runs the `NL_STARTUP.ahk` (`AutoHotkey64`) watchdog that respawns obs64 via the `.lnk`. A deploy
must stop AHK for the robocopy (else it re-locks `data\`/`obs-plugins\` mid-copy → robocopy exit ≥ 8).
But **`launch-obs-genlock.sh` only restarts AHK it stopped ITSELF** (`if ($ahkStopped)`), and its #978
session gate then HARD-FAILS `exit 8` on `AutoHotkey64 count != 1`. So a deploy program that stops AHK
and defers the restart to `launch` leaves strih with NO watchdog AND makes the STEP-2 launch fail —
the two-step "one deploy path" breaks on the one box that has the watchdog. **Fix: the deploy program
restarts AHK itself, VERIFIED, before exiting** — reuse the ONE shared `scripts/lib/ahk-watchdog.sh`
`ahk_resolve_and_relaunch_ps` helper `launch` uses (never a fork; sets `$ahkRelaunchVerified`), fail
loud (`exit 9`) if it doesn't come back. This leaves AHK count==1 so `launch`'s gate passes.

**Superseded for resolume (issue 1372, owner ruling "ale ahk nespustaj"):** the only AHK box left is
resolume, and its watcher is the OWNER's. The planner now passes HAS_AHK=`guard`
(`fleet_box_ahk_mode`): step (1) stops AutoHotkey64 only if it is running, step (8) only logs the
count (`#1372 AHK REPORT`), and the launch's AutoHotkey64 gate is report-only too, so nothing
fails when it is off. Since issue 1627 the step-(1) stop records the watcher it stopped and the STEP-2
relaunch starts it again (verified); a watcher that was off stays off. The HAS_AHK=1 contract above still describes the
builders' managed mode, which no planner chooses any more. Full detail:
`.claude/rules/resolume-cg-obs.md`.

## imag deploy = the WHOLE bundle, never a hand-picked subset (issue 1026)

The imag leg ships the ENTIRE linux bundle (`cp -a lib/x86_64-linux-gnu/.` incl EVERY
`obs-plugins/*.so` + the frontend + `share/obs/`), NOT the 4-file libobs/distroav/frontend/opengl set
that `setup-imag.sh` step 12 installs — a stale `obs-plugins/*.so` over a new `libobs.so.30` is a
latent SIGSEGV (`.claude/rules/rig-state-inspection.md §5b`, issue 1026). It sha256-verifies the
staged bytes vs `BUNDLE_MANIFEST.json` before install, checks BOTH the libobs and libobs-opengl SONAME,
and directs the mandatory post-restart WS filter-enum survival check
(`obs_burn_filter.py check` from dev1).

## Marker helper is ONE source of truth (bod 4)

`scripts/lib/genlock-markers.sh` (`genlock_write_markers` — atomic temp-then-rename of
`GENLOCK_BUILD_SHA.txt` + `DISTROAV_BUILD_SHA.txt` + `DEPLOYED_AT`, and since issue 1302 the optional
5th argument's `GENLOCK_STATS_ABI.txt`, removed when that argument is empty or malformed) is shared. `setup-imag.sh` carries
a behaviorally-identical INLINE copy (it ships standalone to the box, so it cannot source the sibling
lib) locked by a byte-parity test. Retention (`genlock_retention_delete_plan`, keep newest N=3) is
PLAN-ONLY by default (`--yes` gates actual deletion; the deploy never silently `rm`s a backup).

## GOTCHA — DistroAV loads ONLY from ProgramData; the FULL deploy ships + byte-verifies it there (#1115)

OBS loads DistroAV EXCLUSIVELY from `C:\ProgramData\obs-studio\plugins\distroav\bin\64bit\
distroav.dll` — NEVER from `C:\Program Files\obs-studio\obs-plugins\64bit\distroav.dll` (that path is
absent on the boxes; a copy there is a shadow `drift-guard.sh` #124 flags). The FULL `copy_block`
therefore `/XF distroav.dll` on the Program-Files obs-plugins robocopy — that exclusion STAYS. What
`build_windows_deploy_program` FULL mode ALSO does (the `(6b)` block, #1115 / Option A): explicit
path-mapped `Copy-Item` of the staged bundle's `obs-plugins\64bit\distroav.dll` → the ProgramData
load path, a `distroav.dll.pre-789` backup alongside `obs.dll.pre-789`, and a fail-closed sha256
verify of the DEPLOYED ProgramData DLL against the manifest's distroav entry (mirrors the obs.dll
verify). Every Windows deploy is a FULL one (issue 1522 removed the obs.dll-only FAST program).

- **ONE DistroAV per OBS (issue 1505, step 6e).** A box whose DistroAV lives only in Program Files
  (grading-pp, read 15.11.2026: the 14.10 setup moved the stock ProgramData one to a backup) gets the
  ProgramData install CREATED by step 6b from the bundle (the DLL + the bundle's
  `data\obs-plugins\distroav` tree, refused with exit 4 before anything is created when the bundle has
  none; an existing install's data tree stays unmanaged); a box with no DistroAV anywhere is still
  refused. The leftover list is `@(@(...) | Where-Object ...)` so an empty result counts 0 on PS 5.1 too. Step 6e then MOVES a leftover `Program Files\obs-studio\
  obs-plugins\64bit\distroav.dll` (+ `.pdb`) into the deploy's dated backup dir as
  `<name>.programfiles.pre-789`, judged by the files (leftover gone, backup there), never by the cmdlet
  alone (pwsh 7 left a failed cross-dir move silent). A failed move = exit 4 before the relaunch step,
  the leftover untouched. Then the read-back `READBACK distroav copies=N programdata=… programfiles=…`
  requires exactly the ProgramData copy (any `distroav.dll` left under `obs-plugins` = exit 4). No
  leftover = one logged no-op line (resolume-snv). Tests RUN the emitted block in pwsh 7:
  `tests/python/test_deploy_distroav_leftover_1505.py` (the block is INLINED into the harness: an
  `exit` in a dot-sourced file only leaves that file).
- **DLL-scoped on purpose.** The `distroav\data\` tree is NOT mirrored: the byte-parity gate hashes
  only the DLL, and DistroAV data is stable across genlock rebuilds at the pinned 6.2.1. The
  bundle→ProgramData layout is NOT 1:1 (bundle `obs-plugins/64bit/distroav.dll` + `data/obs-plugins/
  distroav/`; on-box `plugins\distroav\bin\64bit\` + `plugins\distroav\data\`) — so it is an
  EXPLICIT one-DLL path map, never a bulk `robocopy` of the wrong tree.
- **The three-layer facet:** deploy writes the ProgramData DLL → `bundle-state-server.py` hashes the
  distroav FIRST-located copy (= ProgramData, since Program Files carries no shadow) into
  `distroav_dll_sha256` → `drift-guard.sh --compare` matches it to the manifest's `obs-plugins/64bit/
  distroav.dll` BY BASENAME. So Option A makes the gathered ProgramData sha equal the manifest sha.
- **Runtime ENABLE of the distroav compare is separate (issue 1100 / issue 1082 ENFORCE):** the gate
  used to auto-source the FAST obs.dll-only manifest, so distroav read SKIPPED at runtime. Issue 1505
  retired that Windows FAST/FULL manifest auto-source (an operator still passes
  `VERSION_GATE_MANIFEST` / `VERSION_GATE_ALT_MANIFEST`); an obs.dll-only manifest given there still
  reads distroav SKIPPED, by design.

## imag post-swap restart HANDS OFF to imag-obs.service — never a raw setsid/nohup launch (#789 residual)

The imag leg's step (7) restarts OBS THROUGH the durable systemd USER unit, never a session-tied
raw launch. The first live fleet run (2026-08-18) `setsid nohup … imag-obs-start.sh &`'d OBS OUTSIDE
the `imag-obs.service` cgroup (no `Restart=on-failure`, `ExecStop=` bypassed, the launch tied to the
ssh session) — it died in ~21s and needed a hand `systemctl --user restart`. That is exactly the
`imag-obs-supervision.md` "never launch obs directly with setsid/nohup" trap, in the deploy leg. The
corrected shape (mirrors the strih AHK stop→verify→relaunch ordering):

- **The unit is a USER unit — reach its bus from the root deploy program via
  `sudo -u <user> env XDG_RUNTIME_DIR=/run/user/$(id -u <user>) systemctl --user …`.** Use `env` to
  set `XDG_RUNTIME_DIR`, NOT a bare `sudo -u u XDG_RUNTIME_DIR=… systemctl` — sudo's `env_reset`
  policy can strip a command-line `VAR=val`, and a stripped `XDG_RUNTIME_DIR` silently loses the
  user bus (`Failed to connect to bus`) and re-creates the unsupervised-launch failure. `env` sets
  it in the child, bypassing sudo's env filtering entirely (issue 998 is the ssh half of the same
  user-bus requirement).
- **Order: `systemctl --user stop` → `pkill -9 -x obs` (kill any stray from a prior raw-launch
  deploy; safe once the unit is stopped) → clear sentinels → `reset-failed` → `systemctl --user
  restart`.** The stop-then-pkill kills the OLD obs (old libobs still mapped, #912 stop-race) before
  the fresh supervised start; the idempotent guard in `imag-obs-start.sh` (`if pgrep -x obs; exit 0`)
  means a surviving stray would make the unit's ExecStart a no-op and leave it unsupervised, so the
  pkill is load-bearing, not decoration.
- **Verify three things, fail-loud `exit 4` on any miss:** `systemctl --user is-active` (bounded
  poll), the running obs pid actually sits inside the `imag-obs.service` cgroup
  (`grep imag-obs.service /proc/<pid>/cgroup` — the verify-imag.sh issue-1015 discriminator: systemd
  bookkeeping can say active while the real obs sits outside the cgroup), and the render-tick log
  (`/tmp/imag-obs-start.log` reaching `OK: OBS bezi`, the imag analogue of the Windows render-tick
  verify). Read the log only PAST the pre-restart `wc -l` line count so a stale `OK: OBS bezi` from a
  previous start cannot false-pass.
- The emitted-program assertions live in `tests/deploy_genlock_fleet.rs`
  (`imag_program_restarts_through_the_systemd_unit_not_a_raw_launch_789`) — a `!contains("setsid")`
  / `!contains("nohup")` negative anchor, so keep those words out of the emitted step's own comments.

## GOTCHA — the STREAM box also needs a keep-alive stop→verified-restart contract (scheduled tasks, not AHK) (#1140)

The AHK contract above (stop→verified-restart) covers strih's `NL_STARTUP.ahk` respawn watcher. The
STREAM box has the SAME hazard through a DIFFERENT mechanism: Task-Scheduler keep-alive job(s) that
respawn obs64 mid-copy → the deploy program stops obs64, a keep-alive task fires seconds later, the
running obs64 re-locks `bin\64bit`, and the robocopy dies on ERROR 32 sharing violations (deploy exit
4). Live incident 2026-08-19 (`build_windows_deploy_program` STREAM), worked around manually
(disable → deploy → enable). The fix mirrors the AHK contract for scheduled tasks:

- `fleet_box_keepalive_tasks BOX` (a per-box constant next to `fleet_box_has_ahk`) is the SINGLE
  configurable source of the OBS keep-alive task names to disable — CURATED, never all of a box's
  ~nine scheduled tasks. stream → `avsync-keepalive camera-box-obs-self-heal-stream`; other boxes → none.
- **Root cause precision (do NOT mis-attribute):** `avsync-keepalive` (~10 min, #812) does NOT
  respawn obs64 — its `Ensure-Running` only relaunches the two avsync monitor `.ps1` scripts
  (`watchdog.ps1`, `avsync-vlc-monitor.ps1`). The ACTUAL obs64 respawner is
  `camera-box-obs-self-heal-stream` (#411, `--interval-min 2`, relaunches OBS via
  `build_launch_program`), so BOTH are listed even though the incident named only avsync-keepalive.
- The emitted program (steps `# (1b)` disable / `# (8b)` verified restore) disables+restores ONLY a
  task that is PRESENT AND ENABLED (reads `Scheduled Task State:` from `schtasks /Query … /FO LIST /V`),
  so a deliberately-disabled task (obs-self-heal ships DISABLED) is never re-enabled. Runtime state
  (which tasks were disabled) lives in the PowerShell `$disabledKeepAlive` array, exactly as AHK's own
  restart tracks `$ahkRelaunchVerified`. Every fail path exits `10` (loud): a disable failure of an
  enabled task, an UNREADABLE task state (never fail-OPEN — that silently drops the protection = the
  exact incident), and a restore-miss. Disable also `schtasks /End`s any in-flight instance (parity
  with AHK's `Stop-Process`). The `Scheduled Task State:` parse is EN-locale-dependent, consistent
  with every other schtasks parse in the repo — the fail-loud-on-unreadable path surfaces it instead
  of hiding it.
- Assertions: `tests/deploy_genlock_fleet.rs` `windows_stream_disables_and_restores_obs_keepalive_tasks_1140`
  + `fleet_box_keepalive_tasks_lists_stream_obs_keepalives_1140`, driven purely by box name (the
  builder computes the list from `$box`, no new arg).

## GOTCHA — the static-anchor self-collision class ALSO bites `deploy-genlock-fleet.sh`'s own emitted-program tests (#1140)

The top-level CLAUDE.md documents the `.find()`/`!contains()` anchor-collision class for
`recording-e2e.sh` / `rig-mode.sh`. It applies IDENTICALLY to `build_windows_deploy_program`'s emitted
PowerShell: `tests/deploy_genlock_fleet.rs` asserts both POSITIVE (`p.contains("robocopy")`) and
NEGATIVE (since issue 1522 `windows_program_refuses_fast_mode_and_carries_no_fast_gate_1522`'s
`!full.contains(...)` list, e.g. `(0f)`, `obs.dll ONLY`) anchors on the emitted program TEXT —
including comments. Adding a NEW comment to a keep-alive/AHK/copy block that merely SPELLS a word an
existing negative anchor forbids breaks that test even though the code is correct. Live (issue 1140,
when a FAST program still existed): a `# (1b)` comment saying "mid-robocopy" put the literal
`robocopy` into the (comment-carrying) fast-mode stream program and broke its `!p.contains("robocopy")`
anchor. Before adding a comment near
any emitted block, grep the test file for `!p.contains(` / `!stream.contains(` and keep those words out
of the comment (reworded to "during the byte copy"). New `# (1b)`/`# (8b)`-style step markers must also
be UNIQUE in the emitted program (`grep -c` = 1) so an ordering `.find()` anchor can't latch the wrong one.

## GOTCHA — `cp -a "$SRC/." "$DST/"` into a SYSTEM dir stamps the source dir's perms/owner onto $DST (#1236)

The imag leg installs the whole bundle with `cp -a "$BUNDLE/lib/x86_64-linux-gnu/." "$LIBDIR/"`.
GNU `cp -a` with the `src/.` operand copies the CONTENTS **and** applies the SOURCE directory's own
mode+ownership onto the DESTINATION. `$BUNDLE` is an scp'd `mktemp -d` (0700, owned newlevel), so on
the 2026-08-31 fleet deploy of 3eb21b2ed `/usr/lib/x86_64-linux-gnu` itself became
`drwx------ newlevel:newlevel` and the installed libs landed `0600/0700 root:root` → user-run OBS
died with `cannot open shared object file: libobs.so.30`, `imag-obs.service` flapped, and the
supervised-restart verify correctly refused (exit 4). The 2026-08-26 deploys did NOT hit it — the
trigger is the staging dir's own perms, which vary with how CI/scp left them, so the fix must hold
REGARDLESS of them.

**The fix (keep `cp -a`, NORMALIZE after + fail-closed ASSERT — never a whole-libdir sweep):**
`cp -a` STAYS (the issue-1026 whole-bundle contract + its `tests/deploy_genlock_fleet.rs` anchor
`cp -a "$BUNDLE/lib/x86_64-linux-gnu/."`). After it: reset `$LIBDIR` root:root 0755, then walk the
BUNDLE source tree (`find . -mindepth 1 -printf '%P\0'`, NUL-safe) and per installed path set
`chown root:root` + dirs 0755 / files `a+rX` (a 0700 rwx lib → 0755, a 0600 data file → 0644, both
world-readable; `a+rX` never makes a non-exec file exec). The `share/obs` install (same `cp -a src/.`
shape) gets the same treatment. Then a fail-closed `(3b)` assert (`assert_installed_perms SRC DST`)
walks the same set and refuses the restart (`exit 4`) unless `$LIBDIR` is root:root 0755 and every
installed path is root:root with dirs o+rx / files o+r — same fail-loud spirit as the SONAME/manifest
guards. Scope to the just-installed set (walk the bundle tree), NOT `chown -R`/`chmod -R` over the
whole `/usr/lib/x86_64-linux-gnu` (thousands of unrelated distro files).

**`setup-imag.sh` step 12 does NOT share this defect** — its hot-swap uses per-file
`install -m 0644/0755 -o root -g root "$BUNDLE_LIBOBS" "$LIBOBS_REAL"` (deterministic mode+owner,
never stamps the containing dir); its only `cp -a` uses are single-FILE backup copies (no `src/.`
operand). Any FUTURE per-file `install` → `cp -a src/.` change there would reintroduce the class.

**Test note:** `tests/deploy_genlock_fleet.rs` asserts the EMITTED-program TEXT (`build_imag_deploy_program`), so
prove RED→GREEN by sourcing the script and grepping the builder's emitted text. The emitted program uses an
UNQUOTED `cat <<EOS` heredoc — escape every emitted `$` as `\$` and use NO backticks/`$(...)` in comments (they
substitute at emit time); `\0` in `-printf '%P\0'` passes through untouched. Verify the EMITTED program with `bash -n`.

## Report-only per-box forced-table AUDIO/yuv audit preflight (#1303 part 4)

`deploy-genlock-fleet.sh` emits a REPORT-ONLY audit step BEFORE STEP 0 of every box's plan
(`emit_forced_table_audit_preflight BOX HOST`, `#`-comment guidance like the resolume STEP -1
identity note). It exists because the fork's certified `GENLOCK_FORCED_SETTINGS` values were read
off a CAMERA input, so a genlock build onboarded onto a PROGRAM-audio box (cg OBS: `sp-*`/`cg`/music
inputs) silently shipped `ndi_audio=false` and only surfaced on air (2026-09-13 event morning,
#1295/#1303). The preflight directs the supervisor to enumerate the box's live NDI inputs over
OBS-WS (reusing `latency_pins_verify.py`'s `_conn` + `GetInputList` + `GetInputSettings`) as a
`name<TAB>ndi_audio<TAB>yuv_range<TAB>yuv_colorspace` TSV and pipe it into the classifier
`scripts/lib/genlock-forced-table-audit.sh`'s `genlock_forced_table_audit BOX`, then act on every
`MISMATCH-*` row (and any yuv NOTE) over OBS-WS BEFORE the swap.

- **The classifier is a byte-for-byte bash REPLICA of the canonical Rust table**
  `vstack:cambox/src/genlock_forced_table_audit.rs` (the `cg-chain-verify.sh` shell-replica-pinned-to-Rust idiom);
  `tests/genlock_forced_table_audit_1303.rs` pins the two together over an 88-vector parity set, so
  a change to the per-box-class expectations must land in BOTH (the parity test fails otherwise).
- **Report-only, never a gate.** The preflight prints and never writes; the audit function ALWAYS
  returns 0 even on a mismatch, so it can never block a deploy (the ticket's own hard constraint,
  and the "inform, don't force" / "latency is the operator's A/V-align domain" repo rules — an
  operator's legitimate per-source `ndi_audio`/`yuv` choice must not be overridden by the deploy).
- **The emit step + the `--plan` tail invariant are anchored** by
  `tests/deploy_genlock_fleet.rs`: `plan_emits_forced_table_audit_preflight_before_step0_1303`
  (one preflight per box, before STEP 0, references the classifier, "NEVER writes and NEVER gates")
  and — for the sibling issue-1295 planner nit — `plan_last_nonempty_line_is_exit_0_and_no_bare_log_record_1295`
  (a saved `--plan` .ps1 is parsed whole in file mode, so the plan ends on a clean `exit 0` and the
  fleet-log record is emitted as a `#`-comment, never a bare trailing tab record that breaks the
  parse).

## A dev push CANCELS every in-flight run on ancestor commits — dispatch the genlock builds LAST (16.9.2026)

The airuleset `post-push-ci-cleanup` hook cancels every run whose commit is an ancestor of the new dev HEAD, regardless of workflow — including the three manually dispatched genlock builds (`gh workflow run "Windows genlock build …"/"… FAST …"/"Linux genlock build …" --ref dev`) that a harness-only follow-up push does NOT re-trigger (the `paths:` filters skip it). 15.9.2026: ~45 min of bundle builds on cfb59a9cf died to a scripts-only push. Batch rule: integrate + push every ready lane FIRST, then dispatch the builds ONCE, then HOLD further dev pushes (cherry-pick returned lanes locally, push after the bundle is downloaded). A push to `dev` never cancels `main` runs (main's merge commits are not ancestors of dev).

After every fleet relaunch, re-run `scripts/ndi-portmap-audit.sh --check`: the sender-output pin (issue 1185) re-orders strih's NDI ports on relaunch, so the checked-in baseline goes stale and the dev1 port-map watchdog pages (14 pages 15./16.9.) — `--capture` + commit the baseline as part of the deploy sitting.

## The Windows deploy closes OBS CLEANLY so runtime WS writes persist (issue 1367)

**The persistence finding.** A setting written over obs-websocket (`SetInputSettings`,
`SetInputAudioSyncOffset`: the #856 A/V apply, the latency pins) changes OBS RUNTIME only. It reaches
the scene-collection JSON at OBS's next save, and a clean exit always saves
(`OBSBasic::closeEvent` -> `closeWindow()` -> `saveAll()`). A `Stop-Process -Force` skips that save,
so the relaunch reloads the last SAVED values. Live: 23.9.2026 the stream pin 987 / `mbc` +2 came back
as 976 / +29 after a FAST deploy; 6.10.2026 runtime `mbc` sync 37 ms vs saved 29 ms
(`Stream_Obs.json`), and the 30.9 runtime pin 1020 most likely came back as the saved 1040 behind the
+48 ms rig A/V shift (issue 1367 comment 6013239473).

**What the deploy program does now** (one shared lib, `scripts/lib/obs-clean-close-win.sh`, the same
bytes for stream and resolume; design comment 6014590298):

- **(0a)**, before ANY change on the box (before the power plan, the AutoHotkey64 stop, the
  keep-alive disable): defines the on-box obs-websocket client (`ClientWebSocket`, Windows PowerShell
  5.1, `ws://127.0.0.1:4455`, rpc v1, no event subscriptions) and reads GetStreamStatus +
  GetRecordStatus. A live stream = `clean close REFUSED`, **exit 12**, nothing changed. :4455
  unreadable while obs64 runs = a named WARNING and the deploy goes on (the rig-busy guard's rule:
  refuse what it can READ as live). A password is answered only when the Hello asks, from the box's
  own `plugin_config\obs-websocket\config.json`. obs64 is counted LIVE only (`Get-CcLiveObs`:
  not `HasExited`, threads > 0), so a stale handle of an exited obs64 (the 12.9.2026 resolume
  case) neither counts as a second OBS nor keeps the close waiting.
- **(1c)**, only on a box with keep-alive tasks (stream): `Invoke-CcRefusalRestore`, which
  re-enables the tasks step (1b) disabled. The step-(2) refusal calls it when it is defined.
- **(2)**: re-read right before the close (a stream that started since (0a) = exit 12, after the
  (1c) hook). A running recording gets StopRecord + a GetRecordStatus confirm (30 s). Then, when the
  ONE live obs64 in the program's own session shows OBS's own window in front (title `OBS ...`;
  `UpdateTitleBar` always starts it so), `CloseMainWindow()`, waited up to
  `$ccCloseTimeoutMs = 45000`: `clean close OK in N ms '<title>'`. WM_CLOSE goes to the front
  unowned window, so a projector in front is never sent it (it would close the projector, wait out
  the 45 s and log a false `timed out -- forcing`; closing a projector saves nothing, so the
  relaunch would restore it). The old `Get-Process obs64,obs-browser-page | Stop-Process -Force` runs only
  inside `if ($ccForce)`, after one of five named lines: wrong obs64 count / session, `has no main
  window`, `shows '<title>' in front, not the OBS main window`, `did not take the close (disabled
  behind a modal dialog)`, `clean close timed out -- forcing`. A clean exit only sweeps leftover
  obs-browser-page processes.
- **(2b)**, REPORT-ONLY, after the stop: from the active collection (`user.ini`
  `SceneCollectionFile=`, OBS 32 stores it WITH `.json`; else `global.ini`) every `ndi_source`'s saved
  `genlock_latency_ms_src` (absent = the build default) and every source with `mixers != 0` (libobs
  saves 0 for a source without audio) with its saved `sync` in ms. Any failure is one `read-back
  UNREAD` line, never an exit.

**Limits, stated:**

- The close needs the INTERACTIVE session. The win-* MCP Shell is session 1 (read live on stream and
  resolume), so WM_CLOSE reaches the window; a program run over plain ssh (session 0) gets the named
  force line. 6.10.2026 a MANUAL WM_CLOSE of stream OBS in the interactive session exited in 6.6 s;
  this program's own close first runs live at the next deploy (its OK / timeout lines are the proof).
- A stream it cannot READ is not protected: with :4455 down (e.g. the 18.9 regenerated config with
  `server_enabled false`) a streaming OBS asks to confirm the exit, the 45 s bound runs out and the
  named force kills it under the stream, the same as before this change.
- The MCP Shell timeout for the program is now >= 360 s (the plan says so): the close may wait 30 s
  for a recording and 45 s for OBS on top of the copy.
- OBS asks to confirm the exit when `ConfirmOnExit` is set and an output is still active (replay
  buffer, virtual camera, a recording that would not stop). Nobody answers it, so the 45 s bound runs
  out and the named force follows, and the runtime writes are lost THAT time. After a deploy whose log
  shows a `-- forcing` line, read the live pin + `mbc` offset over WS and re-apply
  `~/.camera-box/av-sync-last.json`'s `applied_latency_ms` / `audio_offset_ms` (read back) before
  the next E2E, as before. A `clean close OK` deploy needs no re-apply: compare the (2b) lines with
  the values read before the deploy.
- **`scripts/lib/mv-reverify-escalate.sh` stays a force-kill.** It restarts strih OBS headless over
  ssh (session 0 cannot post WM_CLOSE to a session-1 window, issue 958) and this OBS build has no
  `ExitOBS` request, so that escalation still loses unsaved runtime writes. Since issue 1317 it acts
  only on a Windows strih. strih-snv restarts through its systemd unit, and a SIGTERM on Linux runs
  `OBSApp::processSigTerm` -> `saveAll()` before `quit()` (`vendor/obs-studio/frontend/OBSApp.cpp`),
  so the Linux boxes keep their runtime writes on a unit stop or restart.
- Other obs64 force-kills that still skip the save: `scripts/launch-obs-genlock.sh --force` on a
  RUNNING OBS (its stop before the relaunch) and `scripts/obs-guarded-launch.ps1`. In the deploy flow
  OBS is already down at the STEP-2 relaunch, so nothing is lost there; a standalone `--force`
  relaunch still needs the save-trigger checklist in `rig-state-inspection.md` (issue 1333).

**Tests** (`tests/python/test_deploy_clean_close_win_1367.py`, CI's `pytest tests/python`): the
emitted program for stream + resolume, FULL only since issue 1522 (order, the 45 s bound, the force only in the
named branch, the (1c) hook on stream only, the read-back, one shared fragment), a pwsh parse of
every program, a token scan banning the syntax pwsh 7 accepts and Windows PowerShell 5.1 rejects
(`&&` `||` `??` `?.` the ternary), and the fragment RUN in pwsh against a stdlib fake obs-websocket
(`tests/python/obs_ws_fake_1367.py`) and a fake `obs64` (a copy of `sleep`). pwsh on Linux has no
OBS window, so the runs shadow `Get-Process` with a function (the stub-function pattern of
`tests/pwsh/run_dantesync_tray_swap_1372.sh`) that returns only the test's OWN fake with a scripted
`MainWindowTitle` + `CloseMainWindow`: a clean exit (SIGTERM, never a SIGKILL, done well under the
bound), a hang (bound shortened by the test, then the named force), no window, a projector in front,
a refused close, a stream that starts between the (0a) and (2) reads (the REAL (1c) hook runs over a
`schtasks` stand-in on PATH), and what a Windows box can list next to OBS: its own pid still listed
after the exit, a 0-thread obs64 sibling, a `HasExited` that throws. 21 mutants of the lib and the
planner are killed (the commit messages list them).

**A throwing property getter reads as `$null` in PowerShell (non-strict), it does not abort.** An
access-denied `HasExited` therefore counts the process as live and nothing ends the program, even
under `$ErrorActionPreference = 'Stop'` (read on the stream box under Windows PowerShell 5.1 and in
pwsh 7, 6.10.2026). The live filter keeps the repo's `-not $_.HasExited -and $_.Threads.Count -gt
0` idiom; the thread count from the process snapshot still rules out a dead handle.

**PowerShell trap the run caught:** an awaited void Task's `.GetAwaiter().GetResult()` returns a
`VoidTaskResult` object in PowerShell. Unassigned, it lands in the function's output, so a function
that returned the socket returned an array. Assign every such call to `$null`.

**Live read-only check of the fragment** (no close, no kill): build a `.ps1` from the (0a) and (2b)
blocks only, write it with the win-* MCP FileWrite to the box's `%TEMP%`, run it with `powershell
-NoProfile -ExecutionPolicy Bypass -File`, then delete it. 6.10.2026 it read `streaming=False
recording=False` and printed the saved pins and sync on both stream and resolume (Windows PowerShell
5.1.26100).

## Lookups in the emitted remote programs must fail through a NAMED line (issue 1367)

The on-box imag program runs `set -euo pipefail`, so a failing `$(id -u "$U")` or
`$(getent passwd "$U" | cut -d: -f6)` exits SILENTLY before any guard after it. Swallow the rc and
guard with a named FAIL on the same line: `X="\$(… || true)"; [ -n "\$X" ] || { echo "#789 IMAG
FAIL: …" >&2; exit 4; }` (`\$` inside the unquoted `EOS` heredoc). Resolve the desktop user and home
ONCE (step 5a) and reuse them — never a hardcoded `/home/<user>`. The script has a < 1000-line
test budget (it sits at 999), so a new step must trim elsewhere.

## `Write-Error …; exit N` never exits N in the Windows deploy program (issue 1357)

`build_windows_deploy_program` starts with `$ErrorActionPreference = 'Stop'`. Under Stop,
`Write-Error` throws a terminating error, so the `exit N` after it never runs and the program ends
with PowerShell's generic failure code, not N. It still fails loud and early, so the existing
`exit 2/4/9/10` lines are safe, but a caller or test that keys on the NUMBER sees the wrong one.
A new step that needs its own exit code prints the failure with `Write-Host "..." -ForegroundColor
Red` and then `exit N` (the issue-1357 power-plan step 0b, `scripts/lib/obs-box-baseline-win.sh`).

## The stage rsync is bandwidth-capped (21.11.2026)

Staging the ~2 GB bundle at full speed made strih-pp's four JPEG XS camera inputs lose slices for the
whole transfer (01:39-01:52, 0 before and after): the rsync competed with the cameras on the box's rig
NIC. `_strih_lx_rsync` passes `--bwlimit=${STRIH_LX_RSYNC_BWLIMIT:-12500}` (KiB/s, ~100 Mbit/s, a
bundle in ~3 min); the plan printer shows the same flag. A deploy must never cost a live picture.

## Router entry (moved from CLAUDE.md, issue 1552)

- One canonical genlock deploy path across the whole rig from ONE anchor CI run id (`scripts/deploy-genlock-fleet.sh` planner: same-SHA cross-workflow resolution; Windows EMIT-only via win-* MCP, imag ssh; the strih-snv EXECUTE arm `scripts/lib/strih-snv-deploy.sh` (sweep stale stages via obs-backup-retention --local-sweep keeping the deploying one, stage BEFORE the graceful stop, `setup-strih.sh --box strih-snv` detached with the GH token on stdin only and never an OBS start over a running installer, fail-closed read-back of marker + installed libobs bytes + render tick + a MainPID/NRestarts held for a settle time + :8899; prepare/apply split so every box resolves before strih-snv changes, Windows programs printed after the verified strih; plan == execute builders; issue 1317 part 6); the AHK stop→restart-verified-BEFORE-launch contract (managed mode only — superseded for resolume by the issue-1372 guard mode, which stops AHK only when it runs and, since issue 1627, records it and starts it again after the launch); imag ships the WHOLE bundle per issue 1026; the shared `genlock_write_markers` marker helper + print-only retention, #789; issue 1367: the Windows deploy refuses a live stream it can read over obs-websocket before any change, then closes OBS CLEANLY (StopRecord + CloseMainWindow, 45 s, force only as the named fallback, `scripts/lib/obs-clean-close-win.sh`) so runtime WS writes persist; the mv-reverify escalation stays a force-kill; issue 1302: every full deploy records the frontend's two genlock stats struct versions in `GENLOCK_STATS_ABI.txt` (the stats version, then `output_stats=<N>`), from the pinned release's manifest (imag: its build's own obs.h), `scripts/lib/genlock-stats-abi.sh`; issue 1522 removed the unreachable Windows `--fast` program and its step-(0f) gate; issue 1426: strih-pp + stream-pp take the same Linux arm with their own box name, dialled by their fleet NAME never the venue STRIH_IP, a traveling box that does not answer is AWAY and skipped, an acceptance failure stops only that box) → `.claude/rules/genlock-fleet-deploy.md` (auto-loads on its `paths:`)
