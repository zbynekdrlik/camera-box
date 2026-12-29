---
paths:
  - "scripts/lib/bundle-state-health.sh"
  - "scripts/lib/bundle-state-selfheal.sh"
  - "tests/harness_bundle_state_*.rs"
---

# A dead `:8899` status server of an OBS box: who notices, who restarts it

- **The alarm is dcontroller's** (`silent:<box>`, proven on the rig 25.12.2026, both venues). The dev1 watchdog
  of issue 732 is gone since 28.12.2026 (issue 1642).
- **The server restarts by itself:** `strih-bundle-state-server.service` has `Restart=on-failure`.
- **The release test repairs a dead one before it refuses** (`bundle_state_selfheal_fetch`, #817), with the ONE
  restart command `bundle_state_restart_remote_cmd [class]`. On Linux its `list-units` guard is load-bearing:
  `systemctl --user restart '<pattern>'` exits 0 when the pattern matches NOTHING, so without it a missing unit
  reads as a good restart. Test it with a `systemctl` stand-in that logs to a FILE; an echo would feed `grep -q`.
- Read the server from dev1 with `curl http://<box>:8899/bundle-state.json` (200 and a JSON body), not only the port:
  a hung server still listens.
