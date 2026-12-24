---
paths:
  - "scripts/lib/rig-lease.sh"
  - "scripts/rig-live*"
  - "scripts/lib/rig-heartbeat.sh"
  - "scripts/rig-busy-gate.sh"
  - "scripts/rig_serve_files.py"
  - "scripts/rig_lease_trust.py"
  - "scripts/rig_marker_mirror.py"
  - "systemd/rig-marker-mirror.*"
  - "tests/python/test_rig_l*"
  - "tests/python/rig_live_1599.py"
---

# The rig lease: dcontroller's client and server, camera-box a caller (issue 1599, dcontroller#293)

dcontroller owns the lease: the client (`rig/lib/rig-lease.sh`), its python modules, the resources table and
the HTTP server on dev1 :8890 (`/rig-lease.json`, the write routes, the queue, the bookings). Their contract,
races and tests live in its `rig/lease/PROVENANCE.md` and `rig/tests/`. A lease bug or need = a dcontroller
ticket, never a change here. The history of the time camera-box owned it: `git log -- .claude/rules/rig-lease-http.md`.

## How camera-box loads it

- `scripts/rig-live.pin` = the release tag + the sha256 of every file the client loads. Move it with
  `scripts/rig-live-pin.sh <tag>` (never by hand).
- `scripts/lib/rig-lease.sh` copies the pinned files from `/opt/rig-live/<tag>` into
  `~/.cache/camera-box/rig-live/<tag>-<hash>`, checks the hashes and sources the COPY. A missing or changed
  file = one line on stderr and rc 1. Never `current`, never a fallback: dcontroller's account can write
  `/opt/rig-live`, and an update there must not change what camera-box runs.
- A GitHub runner has no `/opt/rig-live`: `scripts/rig-live-fetch.sh` downloads the tag (`ci.yml`).
- Tests import the modules through `tests/python/rig_live_1599.py`.

## What a caller must know

- **Several holders at once.** A run that declares `RIG_LEASE_RESOURCES` shares the rig with holders of other
  boxes; none declared = the whole rig. So the top `holder.json` is NOT "the holder": ask
  `rig_lease_atom_holder <atom|group> [<own run id>]` (0 held by another, 1 free or own, 2 unknown name,
  3 dir unusable, 4 I/O error), or `rig_held_reason [stale] [own run] [resources]`, which adds the issue-281
  heartbeat and reads anything unreadable as held.
- `rig_lease_acquire`: 0 taken, 1 held (`RIG_LEASE_HELD_BY=`), 2 bad resources, 3 dir unusable, 4 I/O error.
  The gate's exits: 44 held, 45 bad resources, 46 dir unusable, 47 I/O error.
- **A hold of more than 115 minutes exports `RIG_LEASE_MAX_HOLD_SECS` before the acquire** (at most 14400, as
  `av-soak.sh` does). Without it the keepalive's refresh is refused past 6900 s, it ends without a word and the
  lease goes to the next one while the run is still going (24.12.2026, a 4 h run).
- Release by run id (`rig_lease_release "$RID"`); other holders keep their part.
- A re-run of the same GitHub run id reclaims its dead attempt's lease (issue 1548).
- The lockdir `/var/lib/rig-lease/lock` is shared with the dcontroller account by a default ACL: create with
  open modes, never `0600`, never a `umask`; never `mkdir` the parent (issue 1603).

## The cam2 marker log (issue 1404)

camera-box's `rig-marker-mirror` writes `rig-qpsk-markers.csv` into `/run/rig-lease/serve`; the server serves it
at `/rig-qpsk-markers.csv`. The serve dir is never the lease dir or inside it (its existence = held). A symlink
at the name is never followed; `scripts/rig_lease_trust.py` + `scripts/rig_serve_files.py` stay here because the
mirror and the program-audio endpoint use them. Runbook: `systemd/rig-marker-mirror.README.md`.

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

## Router entry (moved from CLAUDE.md, issue 1552)

- The rig lease = dcontroller's pinned client, sourced as a checked copy (`scripts/rig-live.pin`); several holders at once, ask `rig_lease_atom_holder`; the cam2 marker log; giving a peer a rig window → `.claude/rules/rig-lease-http.md` (auto-loads on its `paths:`)

## The fleet gateway honours the lease (remoteos-mcp#165, 22.12.2026)

A fleet `Call` to strih-snv, stream-snv, strih-pp or stream-pp is refused while ANOTHER project holds that box in the
lease. A peer working in a window under camera-box's lease is refused too: tell it to give a reason per call
(`override_rig_lease` in `Call`, or `remoteos-call --override-rig-lease "<reason>"`). camera-box itself never
overrides a foreign lease: a refused lease means stop.
