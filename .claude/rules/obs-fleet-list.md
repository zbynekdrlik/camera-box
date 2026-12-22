---
paths:
  - "scripts/lib/obs-fleet.sh"
  - "scripts/lib/strih-platform.sh"
  - "scripts/obs_fleet_table.py"
  - "tests/python/test_strih_windows_remnants_1317.py"
  - "scripts/audio-lag-alert-watchdog.sh"
  - "scripts/av-step-alert-watchdog.sh"
  - "scripts/bundle-state-alert-watchdog.sh"
  - "scripts/network-reach-alert-watchdog.sh"
  - "scripts/vb-matrix-alert-watchdog.sh"
  - "scripts/obs-liveness-watchdog.sh"
  - "scripts/genlock-lock-alert-watchdog.sh"
  - "scripts/render-freeze-alert-watchdog.sh"
  - "scripts/audio-mixer-alert-watchdog.sh"
  - "scripts/obs-handles-alert-watchdog.sh"
  - "scripts/dantesync-clock-alert-watchdog.sh"
  - "scripts/obs-session-watchdog.sh"
  - "scripts/obs-burn-reconcile-watchdog.sh"
  - "scripts/rig-restore-watchdog.sh"
---

# OBS_FLEET — the ONE declared list of managed broadcast-OBS boxes (#1296)

`scripts/lib/obs-fleet.sh` is the single source of truth for the managed broadcast-OBS fleet the
dev1-side mechanisms watch + version-check — the direct analogue of `scripts/camera-set.sh` /
`CAMERA_ACTIVE_SET` (`.claude/rules/camera-active-set.md`) for the OBS boxes. Before #1296 the fleet
membership was duplicated as SIX independent literals (the five `BOXES="${X_BOXES:-…}"` defaults in
`audio-lag`/`av-step`/`bundle-state`/`network-reach`/`vb-matrix-alert-watchdog.sh`, plus
`obs-liveness-watchdog.sh`'s hardcoded `STRIH_HOST`/`STREAM_HOST` `--box` pair), so registering a new
box (RESOLUME-SNV) meant editing six files. Now every watchdog DERIVES its default from the lib and a
new box is ONE table edit.

The full text of this rule is in `.claude/rules-reference/obs-fleet-list.md`, which is not loaded automatically: before you change this area, grep that file for the topic, or take the line number from the index, and read that section there.

## Index of the full text (line number: section)

- 14: The table + the three entry points
- 34: Invariants that bite
  - 36: Every facet default is byte-pinned
  - 40: The env override (`X_BOXES=`) must stay authoritative
  - 43: resolume is a TRAVELING box — never false-page it while away.
  - 52: obs-liveness collision residual (#1296 review, narrow + supervisor-gated).
  - 62: resolume's host is the HOSTNAME `resolume.lan`, not a pinned IP
  - 66: The lib is source-only (no `set -euo pipefail`, the `# airuleset:script-ok` convention)
- 70: Box names carry the venue: `<role>-<venue>` (issue 1414, owner 12.10.2026)
  - 78: **The rename's consumers:** every name-keyed arm (bundle-state ssh creds, burn-reconcile / rig-restore host overrides, obs-liveness…
  - 84: ONE declared transition alias table
  - 92: Role tokens are NOT fleet names and stay as they are:
  - 97: The forced-table audit keys on the box CLASS
  - 99: **The Windows hostnames** (`STREAM`, `RESOLUME-SNV`) and the MCP server names are a separate live step; the repo's `linux-strih-snv` MCP…
- 102: The production strih is strih-snv at .202 — the Windows strih row is gone (issue 1317, M4)
  - 110: The Windows `strih` row is REMOVED, not flipped to `retired`.
  - 115: strih-snv keeps its own NAME
  - 118: Static-literal consumers naming the box were edited in the same change:
  - 123: Per-facet decision (by each facet's PREMISE — a platform-neutral read joins, a Windows-only one does not):
  - 145: `obs_fleet_facet_members ndi-portmap` = `strih-snv`: `scripts/ndi-portmap-audit.sh` consumes the member NAME only and refuses any member…
  - 148: The per-box watchdogs that used to dial a literal `strih` now derive from the list too (issue 1317 part 2).
  - 160: rig-restore's UNREADABLE count is roster-relative and FAIL-CLOSED
  - 164: The obs-session watchdog is ENABLED and now pages resolume while home
  - 169: The probe is CLASS-picked in the consumer, not only by facet policy (issue 1474).
  - 183: `obs_fleet_poll_now` checks WHICH machine answers (issue 1357, closes the .201 collision residual in code).
  - 196: `obs_fleet_poll_now <name>` is the traveling/retired gate for a NEW per-box loop
  - 205: State keys follow the fleet NAME.
  - 208: Live proof (23.9.2026, read-only `--dry-run`, scratch state files, cams blackholed):
  - 212: The strih-snv DIAL default elsewhere is the fleet host too.
  - 217: issue 1361: the strih row is PINNED to the strih box fact file, not computed from it.
  - 224: The Windows-strih planner arms are RETIRED too (issue 1317 part 3).
  - 232: `obs_fleet_class_for_host <host-or-ip>` + `obs_fleet_refuse_linux_target <host> <tool>` are the ONE class gate a Windows-only dev1 tool…
  - 238: ONE alias-aware authority (issue 1317 part 4): `obs_fleet_name_for_host`.
  - 256: Live proof (23.9.2026, read-only `--dry-run` sweep):
- 262: The Poprad rows (issue 1412)
- 286: The last Windows-strih remnants — retired in issue 1317 part 4 (23.9.2026)
  - 291: mv-reverify escalation restart
  - 294: phase/av-sync calibrate push plans
  - 296: rig-dev-handover-check.sh
  - 300: recording-e2e.sh `[8/8]` text
  - 308: **AHK defaults**: `ahk_resolve_and_relaunch_ps` has NO default script (rc 2 + named stderr without one) and `build_launch_program` defaults…
  - 311: **NIC self-heal watcher** (issue 1199: installer, watcher `.ps1`, decision mirror, its pytest, its rule): REMOVED with the PC — history…
  - 314: Still open (followup candidates, not done):
- 321: Scope beyond the watchdogs
- 332: The `retired` home-check state (issue 1316) — a box that is GONE but whose ROLE returns
- 352: An SNV PC address is a FACT, never a literal (issue 1584, the SNV renumber)
  - 366: **Readers:** bash `obs_fleet_host <box>` (lazy-source `scripts/lib/obs-fleet.sh` with `command -v obs_fleet_host || . .../obs-fleet.sh`)…
  - 372: A missing row fails BY NAME, never as an empty host (the lane review).
  - 383: Every other default follows the same shape (the issue-1584 checklist line):
  - 402: **The guard** `tests/python/test_fleet_address_literals_1584.py`: every address of the renumber table (old AND new) may appear only on its…
  - 411: Tests that pin today's VALUE
  - 413: A test reads the box's address from its fact
  - 422: The stream-snv flip (one PC, like strih-snv's `7150dcbfe0`):
  - 432: Not covered by camera-box:
- 435: Router entry (moved from CLAUDE.md, issue 1552)

<!-- rules-split cd359103 80f2ebe6 fdd30642 9ce6bc9e 99481874 2d656164 ff99604d ca545c7d dc465059 62993338 43cb73ef 4e8759ae 5fbd1ccf cdacb5c5 a1a24e1a af062fda a598bf17 ff54eaff bcd569ba 32bb8260 a742df02 f340dfbd 0bd5b932 decbe3e6 1c30559a e9486430 50e0ad70 6b068175 e578b1da 54e974a6 ff9b7026 4a41a22f e82150a5 -->

## Newest sections, in full

## The last Windows-strih remnants — retired in issue 1317 part 4 (23.9.2026)

[… the earlier parts of this section are in the reference file]

- **rig-dev-handover-check.sh**: the dantesync version item routes strih through the gate's
  `--linux` arm on strih-snv -- since issue 1372 via the gate's `--fleet` (strih-snv is a `linux` row in
  `scripts/lib/dantesync-fleet.sh`); `strih_dantesync_nodes` lost its only caller and was removed.
  recording-e2e.sh's `[0/8]` gate keeps its inline routing (issue 1351).
- **recording-e2e.sh `[8/8]` text**: banner via `strih_access_label`, planner hand-off via
  `strih_planner_holder_note`, and the pull-back note + all three #652 cleanup plans are a
  `strih_platform` split whose linux branch calls a `strih_lx_*` helper (exact-path `rm -f --` over
  ssh, never a glob; the remote command is ONE double-quoted argument with the path single-quoted
  inside, because the printed line is parsed TWICE — the local paste and ssh's remote shell — and an
  OBS default filename carries a space). **The Windows literals stay INLINE in the else-branch** — Rust static-anchor
  tests pin `FileDownload $STRIH_PIXELS_WIN` and `Remove-Item -Force -LiteralPath '${STRIH_HOST_PATH`
  inside recording-e2e.sh itself, so moving them into a helper would break those pins.
- **AHK defaults**: `ahk_resolve_and_relaunch_ps` has NO default script (rc 2 + named stderr
  without one) and `build_launch_program` defaults to `has_ahk=0`; every box-facing caller passes the
  box's identity from `scripts/lib/genlock-fleet-boxes.sh`.
- **NIC self-heal watcher** (issue 1199: installer, watcher `.ps1`, decision mirror, its pytest, its
  rule): REMOVED with the PC — history only. strih-snv has no on-box self-heal; the dev1 reach
  watchdog is the only outage signal.
- **Still open (followup candidates, not done):** a Linux recordings-retention executor for strih-snv
  `/srv/_REC`; the strih-snv port of the zero-loss restart mode (refused on Linux up front by
  `strih_zero_loss_restart_preflight`; issue 1361 routed its banner, holder and OBS-restart text
  through `strih_access_label` / `strih_obs_restart_hint`, and only the byte-pinned Windows
  pull-back line keeps its win-strih text);
  the strih-snv execute arm of deploy-genlock-fleet.

## Scope beyond the watchdogs

- `scripts/version-integrity-gate.sh` — `--win-state-report-only NAME=FILE` surfaces RESOLUME-SNV as
  an informational row that NEVER enters the pass/fail roll-up (it stays OUT of the `[0/8]` blocking
  set; `targets.md`). Pinned by `tests/version_integrity_gate.rs`.
- `scripts/rig-health-audit.py` — `grade_resolume_bundle`/`check_resolume` render resolume's genlock
  build + bundle-state facets WHEN PRESENT (omitted when away), never graded for rate (the issue-787
  exemption stays), never FAIL/WARN. Pinned by `tests/python/test_rig_health_audit_resolume_1296.py`.
- The ON-BOX `:8899` BundleStateServer install on RESOLUME-SNV (Scheduled Task) is a SUPERVISOR rig
  step — see the `resolume-snv` section of `.claude/skills/ops/SKILL.md` + `targets.md`.

## The `retired` home-check state (issue 1316) — a box that is GONE but whose ROLE returns

imag-nb was returned to the owner 16.9.2026 (10.77.9.182 dark). Its `OBS_FLEET` row is now
`imag|10.77.9.182|linux-genlock|retired` — a THIRD home-check state beside `always`/`traveling`:

- `obs_fleet_is_home imag` → FALSE (a `retired) return 1` arm), so every watchdog that gates on
  `obs_fleet_is_home` (genlock-lock, etc.) skips it — a paging facet can NEVER page the dead box.
- `obs_fleet_boxes <facet>` EXCLUDES a retired member CENTRALLY (a `home-check == retired` skip in
  the loop), so `genlock-lock` drops from `strih stream imag resolume` to `strih stream resolume`
  with NO per-consumer edit. `obs_fleet_facet_members genlock-lock` still LISTS imag (the policy is
  unchanged); the exclusion is the `retired` filter, so re-provisioning is a ONE-WORD flip of the
  row's home-check back to `always` — the box re-enters every facet automatically.
- The ROW + its `obs_fleet_host`/`obs_fleet_class` fact lookups STAY (history + the re-provisioning
  target). Pinned by `harness_obs_fleet_list_1296.rs`
  (`fleet_retired_box_is_never_home_1316`, `fleet_boxes_genlock_lock_excludes_retired_imag_1316`).
- The static-literal rosters that do NOT derive from `obs_fleet_boxes` were edited separately
  (issue 1316): `network-reach`/`bundle-state` `REFERENCE_HOSTS` dropped the dead `.182` anchor;
  `dantesync-clock` `DANTE_CLOCK_OBS_NODES` + `mv-fps` `MV_FPS_BOXES` + `deploy-genlock-fleet`'s
  empty `--boxes` default dropped imag (imag stays a valid EXPLICIT deploy target).

## An SNV PC address is a FACT, never a literal (issue 1584, the SNV renumber)

The owner gives the SNV PCs new fixed addresses one PC at a time (remoteos-mcp#162). So every address
lives on ONE fact line and every consumer reads it:

| Box | The fact | Mirror (pinned equal) |
|---|---|---|
| strih-snv / stream-snv LAN | `STRIH_IP` in `scripts/strih-boxes/<box>.env` | its `OBS_FLEET` row (the issue-1361 loader refuses a mismatch) |
| strih-snv / stream-snv Dante leg | `STRIH_PROGRAM_VBAN_LEG_ADDR` (`dhcp:<subnet>` or `static:<addr>/24`, `obs-vban-receive.md`) | none |
| resolume-snv LAN + Dante | its `win_net_layout_declared` block (`scripts/lib/win-net-layout.sh`; the NDI allow-list derives from the LAN value) | its `OBS_FLEET` row once it dials an address (today `resolume.lan`) |
| companion-snv | `STRIH_COMPANION_HOST` in both SNV fact files | each other (one value per venue) |
| mbc (Dante) | its entry in `DSYNC_FLEET_HANDED_OVER` (`scripts/lib/dantesync-fleet.sh`) | none |
| dev1 | none: the lease host is resolved from `dev1.local` (`scripts/lib/obs-box-lease-host.sh`) | |

- **Readers:** bash `obs_fleet_host <box>` (lazy-source `scripts/lib/obs-fleet.sh` with
  `command -v obs_fleet_host || . .../obs-fleet.sh`); python `scripts/obs_fleet_table.py`
  `fleet_host()` / `fleet_name_for_host()` (a file installed ALONE on a box imports it lazily, inside the
  code path that needs it: `obs_phase2.py`'s `fleet:<box>` argparse default). A dev1 unit names the BOX
  (`FROZEN_INPUT_RECEIVER=strih|strih-snv`, resolved every pass), so a flip needs no unit reinstall.
  Docstrings / `--help` / README examples write `<strih-snv>` (the box's fleet address).
- **A missing row fails BY NAME, never as an empty host (the lane review).** `OBS_FLEET` replaces the
  whole table, so an override can lack the row, and a bare `$(obs_fleet_host X)` default then hands `""`
  on (ssh `newlevel@`, a mbc alarm on `:4455` that never fires, a Windows plan for no box). Resolve a
  default that must exist through `obs_fleet_host_required <box> <tool> [OVERRIDE_VAR]`: the host, or
  rc 1 + one stderr line naming the box and the variable. A fatal consumer stops (`|| exit 2`; rig-mode
  `: "${STRIH_IP:?...}"` right after its lookup; the measurement-audio watchdog's `require_tools`); a
  report-only or watchdog consumer names it and reads nothing (the genlock audit snapshot, frozen-input
  keeps its NDI defaults). Never `local X="${X:-$(...)}"` (it masks the status) and never
  `2>/dev/null || true` on a lookup a consumer dials. `obs_fleet_refuse_linux_target ""` refuses (an
  empty host is never "not a Linux box"). Pinned by `tests/python/test_fleet_host_fail_closed_1584.py`;
  a test override that runs one of these consumers carries the row (`test_stream_box_consumers_1462.py`).
- **Every other default follows the same shape (the issue-1584 checklist line):** capture the override
  (`X="${X:-}"`), then `[ -n "$X" ] || X="$(obs_fleet_host_required <box> <tool> X)" || <stop>`.
  - A `set -euo pipefail` tool stops with exit 2/3 (`rig-dev-handover-check`, `rig-busy-gate` before
    the lease, `av-soak`, `av-restart-matrix`, `background-load-bench`, `vban-receiver-bench`,
    `measurement-chain-latency`, recording-e2e.sh's STRIH/STREAM); a bare `${X:-$(obs_fleet_host ...)}`
    there died with rc 1 and NO message (the failing substitution is the assignment's status).
  - `lipsync-test-mode` looks the stream box up in `start` only when the arrival verify runs (`stop`
    needs none).
  - A `set -uo pipefail` watchdog ends the lookup with `|| X=""` (or `|| :` for a `name|ip` spec,
    which leaves the address field empty) and names the miss: a single-box watchdog refuses the pass
    FATAL rc 3 (asio-starve), a multi-box one SKIPs the box by name (obs-liveness,
    mv-fps; no box left = a named "no box with an address" line, the probe not run), an OBS-WS leg
    reads unknown (optical-chain, cg-bridge).
  - The relay deploy's guard pair (`bkshading-deploy-relay.sh`, no `--box`) looks each box up on its
    own line, exit 1: one assignment of two substitutions takes the LAST one's status, so a missing
    strih row let the live-broadcast guard read the stream box alone.
  - The helper names the two misses apart: `has no '<box>' row` / `'s '<box>' row has no address`.
  - Pinned by `tests/python/test_fleet_host_required_consumers_1584.py` (each script run against an
    override without the row, the box tools faked).
- **The guard** `tests/python/test_fleet_address_literals_1584.py`: every address of the renumber table
  (old AND new) may appear only on its fact line, in `targets.md`, in an artifact generated from the
  facts (`scripts/ndi-discovery/ndi-config.v1.json`, the `.ps1` `-Ips` default, `bundle_state_video_nodes.py`,
  `ndi-portmap-baseline.json`), the WoL table rows, or `tests/**`. Markdown + `docs/` are a ratchet: a
  per-file count (`tests/fixtures/fleet_address_literals_1584/doc_baseline.txt`) that may only fall.
  `tests/**` has its own list (`TEST_GUARDED`, the stream-snv prep 15.12.2026): stream-snv's old AND
  new LAN address and strih-snv's current one appear only in a `TEST_ALLOWED` file with its reason (the
  guard's table, the dated mbc meter capture, the two strih-snv goldens); a stale pardon fails too.
  The WoL `strih` / `stream` rows are pinned equal to the boxes' `STRIH_IP`.
- **Tests that pin today's VALUE** (a facet byte-pin, a parse default) move with the fact in the
  window: run the suites after the flip and update them in the same change.
- **A test reads the box's address from its fact** (strih-snv's flip, 14.12.2026): python
  `tests/python/snv_facts_1584.py` (`STRIH_SNV`, `STREAM_SNV`, `box_fact()`), Rust
  `tests/support/snv_facts.rs` (`strih_snv()`, `stream_snv()`, `snv("...@STRIH_SNV@...")`). For a
  `TEST_GUARDED` address a fixture reads the fact too (a WoL table, a JXS target, a log line: byte-identical
  today, so what it checks is unchanged); one that only renders an opaque string takes TEST-NET
  `192.0.2.x` (the JXS display fixtures). In a const / `&'static str` context use a function or a
  `LazyLock<String>` (`tests/dantesync_gate.rs`). Other old addresses in pure-function fixtures may stay.
  A golden is re-rendered by its tool (`tests/fixtures/strih_box_1361/render.sh`, the 1426 plan via the
  test's `_plan`), never hand-typed.
- **The stream-snv flip (one PC, like strih-snv's `7150dcbfe0`):** `STRIH_IP` in `stream-snv.env` + its
  `OBS_FLEET` row (the pair the loader pins), then the generated mirrors: `python3 scripts/video_nodes.py
  --write`, the NDI discovery JSON + the `.ps1` `-Ips` default (from `ndi-discovery.sh`), the WoL `stream`
  row and `targets.md` (`ndi-portmap-baseline.json` lists only strih-snv's sender: it stays). No test
  edit: in a scratch tree those 7 files moved and the touched suites passed (python 3120, Rust 572).
  `STRIH_IP` alone is not a flip: the loader refuses the stale `OBS_FLEET` row (175 tests fail on that
  refusal). The WoL `stream` MAC was read on the Windows-era box (2026-08-17); live-read the Linux rig
  NIC in the window.
  The DHCP-leg tests replay strih-snv's pre-1584 DHCP shape (`vban_leg_fakes_1439.STRIH_SNV_PRE_1584`); an
  SNV static leg vs PP's DHCP leg is a recorded venue difference (`venue-parity-exceptions.txt`).
- **Not covered by camera-box:** restreamer's own guard (`scripts/ci/program-audio-guard.ps1`) types the
  sampler URL with strih-snv's address; tell restreamer before strih-snv's window.

## Router entry (moved from CLAUDE.md, issue 1552)

- `OBS_FLEET` — the ONE declared managed-OBS-box list (`scripts/lib/obs-fleet.sh`, the camera-set.sh analogue): `obs_fleet_boxes <facet>` derives every watchdog's `BOXES=` default (byte-compatible env override); `obs_fleet_is_home` is the RESOLUME-SNV traveling-box gate (OBS-WS :4455 not dantesync :8898, issue 811); report-only in version-integrity/rig-health (issue 787 rate-exempt); the production strih is `strih-snv|10.77.9.202|linux-genlock|always` (Windows strih row REMOVED at M4), per-facet membership by premise + class-resolved Windows-only actions (bundle-state restart, obs-liveness recovery) — issue 1317; #1296 → `.claude/rules/obs-fleet-list.md` (auto-loads on its `paths:`)
- "Is this address the Linux strih?" (the ONE alias-aware authority `obs_fleet_name_for_host` behind both the Windows-tool class gate and `strih_platform`, class-keyed — `strih.lan` still resolves to .202; python twin `scripts/obs_fleet_table.py`) + the retired Windows-strih remnant inventory (the #1199 NIC watcher REMOVED with the PC; issue 1317 part 4) → `.claude/rules/obs-fleet-list.md` (auto-loads on its `paths:`)
