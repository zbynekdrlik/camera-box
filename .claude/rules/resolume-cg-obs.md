---
paths:
  - "scripts/deploy-genlock-fleet.sh"
  - "scripts/launch-obs-genlock.sh"
  - "scripts/lib/ahk-watchdog.sh"
  - "scripts/lib/genlock-fleet-boxes.sh"
  - "scripts/lib/obs-fleet.sh"
  - "scripts/program_audio_cg.py"
---

# The graphics PC of SNV: songs-snv, without an OBS (issues 1647, 1599)

resolume-snv was sold on 31.12.2026 (dcontroller issue 464). SongPlayer and Arena run on `songs-snv`, which belongs to
songplayer: no login, install or restart from here. Arena's picture goes to the wall through vdisplay on cam3.

Owner, 22.12.2026 (songplayer#415): "obs uz sa nepouziva cize moze byt vypnute", receivers: "neberie
nikto!". An OBS beside Arena made the LED wall uneven, so none is started on songs-snv either.

- `OBS_FLEET_NO_OBS` in `scripts/lib/obs-fleet.sh` is the one fact. Such a box keeps only the facets that
  concern the PC (`OBS_FLEET_PC_FACETS`; for songs-snv only `ndi-sender`), and the deploy and launch scripts refuse it with exit 2.
- The strih's graphics come from SongPlayer directly (`CG-obs` input, sender `SONGS-SNV (SP-program)`).
- resolume-pp and grading-pp still have an OBS, so the Windows arms stay. `--box resolume` means
  nothing any more, name the box.
- **AutoHotkey (issues 1372 + 1627).** Our tooling stops a watcher only when it runs, records it, starts
  again exactly what it stopped, and never starts one the owner left off. `NL_STARTUP.ahk` holds a
  credential: never read, print or copy its body.

The old runbook of that OBS: `.claude/rules-reference/resolume-cg-obs.md`; the burn roles 911014/911015 in
the verdict tool and the removed `CG_CHAIN` rig-test profile: `.claude/rules-reference/cg-burn-node-role.md`.
