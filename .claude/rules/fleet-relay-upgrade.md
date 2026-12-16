---
paths:
  - "scripts/deploy-fleet.sh"
  - "scripts/lib/bkshading-relay-version.sh"
  - "scripts/rig-dev-handover-check.sh"
  - "scripts/rig_dev_handover_decision.py"
  - "scripts/lib/camera-box-parity-align.sh"
---

# The fleet upgrade also upgrades the bkshading relay (issue 1452)

Owner, 29.10.2026: "nechapem ako tam moze byt nejaka stara verzia ved vcera pred eventom som ziadal
aby sa spravili upgrady!". `deploy-fleet.sh` updated camera-box and the cam2 painter, never the
relay: every cambox ran an old relay (dev.755-810) at the 28.10 event and cam7's shading did not set
values. Now ONE fleet upgrade brings camera-box AND the pinned relay (issue 1487,
`.claude/rules/shading-pinned-release.md`).

## What `deploy-fleet.sh` does with the relay

- **Source = each box's shading pin** (issue 1452: `scripts/shading-release-boxes.txt`, the REST relay
  only where the camera serves REST). Every pin the set needs is fetched before any box is touched,
  whatever the camera-box source (`--run`, `--binary`); each box is graded against its own pin and the
  relay deploy gets `--box camN`. No verified relay = nothing deployed; `--no-relay` deploys
  camera-box alone and needs no release.
- **The swap is `scripts/bkshading-deploy-relay.sh --host <ip> --binary <relay>`, per box, as a
  subprocess.** Never a copy of it: it owns the rig-lease preflight, the rig-busy guard, the relay
  stop + previous-state restore, the staged copy + atomic rename, the byte-verify and the verified ro
  close (`ro-window.md`).
- **The relay phase runs after the camera-box loop (and the painter), over every box that answered**
  (`REACHED`). One ssh read per box gives both versions and the root's mount options
  (`bkshading_relay_versions_cmd`):
  - `relay=absent` (no binary, no unit file) = "not installed": reported in the summary, never a
    failure, nothing is installed there (setup-device / `bkshading-provision-relay.sh` own that);
  - a box whose root does not READ `ro` now (`ro_root_mount_mode`) gets no relay deploy and a
    FAILED `camN-relay(not deployed: the root is not verified read-only)`: nothing more is written
    to a writable root. It is read, never inferred from a FAILED label (review round 1: the cam2
    painter's failed close is recorded as `cam2-painter(root-…)`, which a `cam2(root-` match missed);
  - a box already on the pin is left alone (no relay stop, no remount);
  - a relay failure is a FAILED entry, the next box still runs, the exit folds it (the issue-868
    pattern): `camN-relay(rig lease held by another run: not upgraded)` (rc 6),
    `camN-relay(deploy-failed rc N)`, `camN-relay(version=X)` (read back after the deploy).
- `--binary` together with `--run` still fetches that run's relay (a temp dir is made for it).
- **The final summary line names every box:** `FLEET ALIGNED: … ; versions: cam2 camera-box=1.8.2
  relay=1.8.2, cam3 camera-box=1.8.2 relay=not installed` (also on NOT FULLY ALIGNED and `--venue`).
- **`--no-relay`** = camera-box only, the versions still read. Its one caller is the E2E `[0/8]`
  parity align (`cambox_align_deploy`): that E2E holds the rig lease and pauses the relay on the
  measurement boxes, and its job is the camera-box parity the gate grades. A bisect (`--run` of an
  old run) brings the relay of that run too; an old run without the artifact needs `--no-relay`.
- **Frame-probe-only mode** (`--frame-probe` alone) never touches the relay.

## The lease: the caller's own run goes through

The post-merge ci.yml deploy job takes the rig lease itself (`rig-busy-gate.sh`) before
`deploy-fleet.sh`. `bkshading-deploy-relay.sh`'s lease preflight (issue 1371, exit 6) therefore
accepts a live lease whose holder is the caller's OWN identity: `rig_lease_held_by` (rig-lease.sh)
against `RIG_LEASE_REPO`/`RIG_LEASE_RUN_ID`, else `GITHUB_REPOSITORY`/`GITHUB_RUN_ID` (the same
defaults rig-busy-gate.sh writes). An operator shell has neither, so a foreign holder still refuses.
`--force-live` still never bypasses a lease.

**An away venue (`--venue pp`) is judged on its own boxes** (review round 1). The relay deploy gets
`STRIH_HOST`/`STREAM_HOST` = `obs_fleet_host strih-<venue>` / `stream-<venue>` (a PP broadcast
refuses a PP relay; an SNV one does not), and `BKSHADING_DEPLOY_LEASE_RESOURCE=<venue>-cams`: a live
holder whose declared issue-1450 `resources` do not name it (restreamer on `snv-cams`) does not
block, one that names it or declares none (the whole rig) still refuses (`rig_lease_holder_covers`,
unreadable holder.json = covered, fail-closed). The post-merge job releases the SNV lease before the
venue step, so without this an SNV holder taking the lease in that gap turned the job red. Issue 1538: a standalone `bkshading-deploy-relay.sh --box <cam>` with no explicit resource derives the same `<venue>-cams` from the camera's venue (`remote_log_camera_venue`), so songplayer's `resolume-snv` lease no longer blocks a PP relay; a camera with no venue keeps the whole-rig refusal.

## Scope: camboxes only

The handheld SBC (arm64, registered via `register:<id>`) is not a cambox: it is not in any
`CAMERA_SET` and stays out of `deploy-fleet`. Its relay is `bkshading-deploy-relay.sh --host <sbc>
--arch arm64`; the board itself is installed by shading (its repo, since v0.2.29).

## The readiness row (rig-dev-handover-check item 15, shading)

`probe_shading` prints a SECOND line per box: `camN (ip): camera-box=X relay=Y ->
verdict=RELAY-…` from `bkshading_relay_version_verdict`, read in the SAME ssh call as the unit state
(a down box costs one ConnectTimeout). Graded against THAT box's camera-box OR origin/main's release
(`bkshading_relay_main_version_from_cargo` of `git show origin/main:Cargo.toml`): the [0/8] align
puts a dev candidate camera-box (main + one patch) on the boxes with `--no-relay`, and a relay on
main's release next to it is not forgotten (review round 1: it read RELAY-STALE after every dev E2E):
- `RELAY-STALE` (versions differ) and `RELAY-MISSING` (unit without binary) are FORGOT, even while
  the relay is off in TEST mode: an old relay must show before an event;
- `RELAY-CURRENT`, `RELAY-NONE`, `RELAY-UNKNOWN` are neutral, so a TEST-mode all-off fleet stays
  UNKNOWN (never a false OK).
The `shading` item's `forgot_token_msgs` names the fix per forgot token (deploy-fleet for a stale
relay, the issue-1309 restart for SHADING-DEAD). Chosen over the version-integrity gate: that gate
grades the OBS boxes, while this probe already ssh's every active cambox for its relay.

Accepted cost: the ci.yml `deploy-fleet` job now `needs: bkshading` (the relay artifact), so that
job's panel Playwright E2E sits in front of every post-merge camera-box deploy.

Tests: `tests/python/test_deploy_fleet_relay_1452.py` (deploy-fleet run whole on the issue-1407 fake
box with a fake `sshpass`; plant an old relay at `fs/usr/local/bin/bkshading-relay`, an active one
via `state/active-bkshading-relay.service`; a foreign / own lease via `RIG_LEASE_DIR`).

## Router entry (moved from CLAUDE.md, issue 1552)

- Fleet upgrade = camera-box AND the pinned bkshading relay (issue 1452 + 1487: `deploy-fleet.sh`'s relay phase through `bkshading-deploy-relay.sh`, "not installed" never a failure, a box on the pin left alone, relay failures in FAILED, every box's two versions on the last line, `--no-relay` only for the [0/8] parity align, the caller's own rig lease goes through; the handheld SBC stays out; rig-dev-handover's shading item FORGOTs a relay off the shading pin) → `.claude/rules/fleet-relay-upgrade.md` (auto-loads on its `paths:`)
