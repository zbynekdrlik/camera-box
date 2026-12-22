---
paths:
  - "scripts/deploy-genlock-fleet.sh"
  - "scripts/launch-obs-genlock.sh"
  - "scripts/lib/ahk-watchdog.sh"
  - "scripts/lib/genlock-fleet-boxes.sh"
  - "scripts/lib/obs-fleet.sh"
  - "scripts/program_audio_cg.py"
---

# The graphics OBS on resolume-snv is retired (issue 1647)

Owner, 22.12.2026 (songplayer#415): "obs uz sa nepouziva cize moze byt vypnute", receivers: "neberie
nikto!". It was closed that evening and must not be started again: with it running the LED wall showed
uneven pictures.

- `OBS_FLEET_NO_OBS` in `scripts/lib/obs-fleet.sh` is the one fact. Such a box keeps only the facets that
  watch the PC (`OBS_FLEET_PC_FACETS`), and the deploy and launch scripts refuse it with exit 2.
- **"Home" for it is the dsync port 8898, not OBS-WS 4455.** With 4455 the clock watchdog called the
  running PC away and stopped watching its clock.
- The strih's graphics come from SongPlayer directly (`CG-obs` input, sender `RESOLUME-SNV (SP-program)`).
- resolume-pp and grading-pp still have an OBS, so the Windows arms stay. Their tests set
  `OBS_FLEET_NO_OBS=""` to drive those arms through the resolume-snv row.
- **AutoHotkey (issues 1372 + 1627).** Our tooling stops a watcher only when it runs, records it, starts
  again exactly what it stopped, and never starts one the owner left off. `NL_STARTUP.ahk` holds a
  credential: never read, print or copy its body.

The old runbook of that OBS: `.claude/rules-reference/resolume-cg-obs.md`; the burn roles 911014/911015 in
the verdict tool and the removed `CG_CHAIN` rig-test profile: `.claude/rules-reference/cg-burn-node-role.md`.
