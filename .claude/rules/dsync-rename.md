---
paths:
  - "scripts/lib/dsync-swap.sh"
  - "scripts/lib/dsync-release.sh"
  - "scripts/lib/dantesync-install.sh"
  - "scripts/lib/dantesync-rollback.sh"
  - "scripts/lib/dantesync-tray-upgrade.sh"
  - "scripts/dantesync-fleet-upgrade.sh"
  - "tests/python/test_dsync_swap_1487.py"
---

# dantesync became dsync: the fleet swap (issue 1487, dsync 1.25.0, owner: no PC carries a mix)

dsync (`zbynekdrlik/dsync`, the source of the dstack project's clock) renamed everything in 1.25.0:
binary `dsync`, unit `dsync.service`, Windows service `dsync`, `C:\Program Files\dsync`, pipe
`\\.\pipe\dsync`, state `/etc/dsync` (`C:\ProgramData\dsync`), tray `dsync-tray`, the assets
`dsync-*`. `/status` stays on :8898 and `config.json` keys are unchanged.

## What is called what

- **Renamed:** every name that exists on a box or in a release.
- **Kept, deliberately (churn, no value):** every `dantesync_*` function, `DANTESYNC_*` variable
  (`DANTESYNC_VERSION_PIN` is named in dsync's own rollout doc), `STRIH_DANTESYNC_*`, the
  `dantesync-*.sh` script names, the fleet credential file `dantesync-fleet.env`, camera-box's own
  `dantesync-dscp` unit and `dantesync_dscp` nft table, the `dantesync-clock-alert-watchdog` unit,
  and the av-restart-matrix kind `dantesync`.
- **The old names stay ONLY as the legacy side of the swap:** `scripts/lib/dsync-swap.sh`,
  `dantesync_install_retire_legacy`, `strih_session_apps_retire_legacy_tray`, the fallback version
  reads, and the drift check's legacy config path.

## The pin

`DANTESYNC_VERSION_PIN` in the version gate, plus the four asset shas in
`scripts/lib/dsync-release.sh`: bump them together (a test pins them equal). A release asset replaced
after the pin is refused even with a matching `.sha256`. setup-imag now installs the pin too (it
took `releases/latest`).

## The state dir: rename, never copy

dsync resolves it once at start: `/etc/dsync` when it exists, else `/etc/dantesync` IN PLACE, else it
creates `/etc/dsync`. So `mv` is the whole migration. A leftover `/etc/dsync` keeps what it has and
takes only what it lacks (a near-empty new dir would hide the old config). The date master's
`date-offset.json` has the same format since 1.15 and is restored when under a day old, so the swap's
restart does not step the fleet date: followers hold, then re-join the same seq.

## The swap on a live node (the upgrader, `dantesync_linux_upgrade_cmd`)

1. Verify the sha (dev1 against the pin, the box against the staged `.sha256`) before anything stops.
2. Inside the rw window: stop + disable dantesync, rename the state dir, derive `dsync.service` and
   its drop-ins from the node's OWN unit (`sed`, so its arguments stay), install the binary, enable.
3. The verified `ro_window_close_cmds` close, daemon-reload, restart dsync, read the version.
4. The orchestrator verifies the node. Only then does `finalize_node` remove the old binary, unit and
   drop-ins in a second verified window. It also runs on a node already on the target, so an
   interrupted roll finishes on the next one, and a clean node opens no window.

Until step 4 the way back is whole: a failed start self-heals by the reverse swap, a failed verify
rolls back the same way (`dsync_linux_swap_back_sh`). The legacy state is read ON THE BOX:
`dantesync.service` present and `dsync.service` absent.

The derived unit is byte-identical to what `strih_dantesync_unit_text` renders (test-pinned), or the
next genlock deploy would read the unit as changed and restart the date master.

Windows mirrors it: the old service is stopped + Disabled, the state dir renamed (a rename that
fails is a `STATE-WARNING`, dsync then uses it in place), `dsync` created from the old service's own
binary path, and the finalize deletes the old service, install dir and autostart entries and points
the HKLM Run `DsyncTray` entry at the new tray. Failing the rollback path, a dsync tray stays
installed and shows no clock until the service is back on dsync (the pipe name changed).

## Provisioning

`dantesync_install_retire_legacy` (setup-strih through `dantesync_install`, setup-device, setup-imag):
the verified binary first, then the old service out and the state dir renamed, on a writable root.
setup-device stays enable-only, except that it starts dsync when it stopped a running dantesync
(`DSYNC_RETIRED_ACTIVE`): a live box must not lose its clock until a reboot. Step 16d removes the Linux
tray's old unit, binary and release record.

## Scope

`DSYNC_SELF_UPGRADED_NODES` (dsync upgrades, camera-box only grades and reads the version into a
report-only `SELF-BEHIND` gate section + a handover `pozor:` note) held mbc + fohabl from 12.11 to
15.11.2026. It is GONE with every consumer (below): no node sits in that middle state any more, a node
goes from graded-by-dsync straight to handed over. Its history: on 9.11.2026 mbc ran 1.27.3 below the
pin 1.28.0 and silenced the stream-snv program ~20 min with the version printed nowhere, which is
why that section existed; now dsync owns mbc's version and its own paging.

**12.11.2026, dsync#179 (design 6837165923): dsync GRADES its nodes itself** (a dev1 user timer reads
:8898 every 60 s on mbc, fohabl, iem-snv, companion-snv, alex-nb, resolume-pp and pages through airuleset
notify). So camera-box splits them three ways (`dantesync-fleet.md`, "The nodes dsync owns"):
iem-snv + companion-snv are no rows any more (dsync grades + upgrades them; `DSYNC_FLEET_HANDED_OVER`);
alex-nb + resolume-pp stay rows that the upgrader rolls and the version gate pins (dsync cannot log in
there until airuleset#1311), but `DSYNC_GRADED_NODES` drops them from every grader; alex-nb left
`DSYNC_SELF_UPGRADED_NODES`, so camera-box rolls it again.

**15.11.2026: dsync upgrades resolume-pp itself** (over MCP, v1.35.4), on top of grading it; dsync is
the only writer there. camera-box hands it over completely: no fleet row (no roll, no pin, no drift
read, no clock watchdog), off `DSYNC_GRADED_NODES` (alex-nb stays), and `resolume-pp.remote.lan` joined
`DSYNC_FLEET_HANDED_OVER`, so the version gate's outside-fleet scan names it `HANDED-OVER`. Its
obs-fleet row (issue 1426) is unrelated and stays.

**15.11.2026, the same day: dsync takes mbc + fohabl completely** (dsync confirmed it grades both and
upgrades them). No fleet rows (no roll, no pin, no report-only version row, no drift read, no clock
watchdog), and their row addresses `10.77.7.232 10.77.7.30` joined `DSYNC_FLEET_HANDED_OVER`. With them
went `DSYNC_SELF_UPGRADED_NODES` and its consumers (the version gate's `-- nodes dsync upgrades itself`
section and `dantesync_self_upgraded_verdict`, the handover `pozor:` note, the upgrader's NOT ROLLED
skip, the fleet-parity watchdog's `self-upgraded below the pin` log line). alex-nb STAYS a row: dsync
still cannot reach it, so camera-box rolls + pins it and `DSYNC_GRADED_NODES=alex-nb` keeps it off
camera-box's graders.

**resolume-snv** moved on 2.11.2026 by dsync's own `install.ps1`, once. That is not a path: only
camera-box moves rig boxes. It reads SAME at the new location, so the upgrader only checks its tray
and runs a finalize with nothing to do, and the gates read `C:\Program Files\dsync`.

## The roll

Since 1.23 `is_locked` and LOCK/NANO need the phase within 50 us. A first start has no `drift.json`:
PROD -> LOCK 30-40 s, then 30-55 s to `[41]`, so ~95 s. `GATE_WAIT_TRIES` is 20 (120 s), measured from
dsync's rollout doc, not a loosened gate. A read-only cambox can never keep a `drift.json`
or `config.json.last-good`, so every restart there is a cold lock and logs the failed write.

The canary default skips an NTP master and the rest puts the masters last (dsync's
`docs/release-rollout.md`). A mixed fleet is safe during the roll: a 1.20 reader takes the 120-byte
DSYX reply in its 256-byte buffer, and both singleton locks mean a dantesync and a dsync never run
together.

`/status` 1.20 -> 1.27 is additive: `config_state`, `freq_seed_ppm`, `freq_seed_source`,
`ptp_interface`, `ptp_interface_configured`, `ptp_interface_ip`, `ptp_phase_boot_reseed_ppm`,
`ptp_phase_engaged_on_ppm`, `state_dir`. The date-master fields the gates grade are unchanged.
`/status.state_dir` shows which directory a node really runs on.

## Tests

`tests/python/test_dsync_swap_1487.py` RUNS the emitted Linux programs on a fake root (paths mapped,
stub `systemctl`/`mount`/`findmnt` logging the root mode), and pins the Windows text.

## Router entry (moved from CLAUDE.md, issue 1552)

- dantesync became dsync (issue 1487: dsync 1.25.0 renamed the binary, unit, service and state dir; `scripts/lib/dsync-swap.sh` = the swap: state dir RENAMED so the date master keeps its date-offset.json, the unit derived from the node's own, the old install removed only after the node verified; the pinned shas in `scripts/lib/dsync-release.sh`; a node dsync owns is no fleet row (mbc + fohabl since 15.11.2026, the self-upgraded middle state removed); which `dantesync` names stay and why; the ~95 s cold lock) → `.claude/rules/dsync-rename.md` (auto-loads on its `paths:`)
