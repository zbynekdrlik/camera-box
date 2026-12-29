---
paths:
  - "scripts/lib/av-soak.sh"
  - "scripts/av_soak_rig_state.py"
  - "scripts/lib/av-soak-leftovers.sh"
  - "tests/python/test_av_soak_rig_state_1367.py"
---

# What is left of the 8 h soak (issue 1367): the helpers the benches use

The soak itself recorded through OBS on the strih, which no longer cuts, and went with the old release test
(12/2026, issue 1642). dcontroller has no long soak; one would be written there.

- `scripts/lib/av-soak.sh`: the free-space read of the record volume, the ONE retried rig-busy read
  (`av_soak_rig_busy_settled`, `av_soak_broadcast_of`). Used by `vban-receiver-bench.sh` and
  `background-load-bench.sh`.
- `scripts/av_soak_rig_state.py`: pure decisions over one `rig-busy-check` read: `broadcast` (live / unknown /
  idle) and `leftovers` (which flagged recording is provably the bench's own).
- `scripts/lib/av-soak-leftovers.sh`: stops what a dead bench left recording and releases its lease. It never
  stops a recording it cannot prove to be its own, and nothing while a broadcast is live or unreadable.
