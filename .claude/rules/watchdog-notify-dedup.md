---
paths:
  - "scripts/*-watchdog.sh"
  - "scripts/av_sync_measure.py"
  - "systemd/**"
  - "tests/python/test_no_discord_1778.py"
---

# Nothing in this repository sends a message (issue 1778)

The owner, 31.12.2026: Discord gets only an outage of a customer's Odoo and picture or sound lost during a planned
event. The second is dcontroller's (`lost-<venue>`), so no script, unit or CI job here sends anything, neither by a
webhook nor through `airuleset.py notify`. `tests/python/test_no_discord_1778.py` checks it.

- A check prints its result: `log "ALERT: ..."` and the exit status. Who runs it reads that.
- A state somebody must see belongs on a page: the box's own status page, or dcontroller, which reads it.
- Something the owner must do is a ticket with `needs-owner-action`.
- The watchdog scripts that are left have no timer. They are run by hand or by another check.
- Older rules and the text in `.claude/rules-reference/` still speak of a page, a dedup key, `watchdog_notify_key`,
  a time-bucketed re-ping and `test_notify_dedup_key_sweep_1206.py`. All of that is gone.

What stays true for every check that judges by itself: never feed the verdict a value that only grows since the start
(use a rate over a window), give an estimate its own quality gate and read LOW_QUALITY when it fails, and take a
checked-in baseline anew in the same sitting as the deploy that moves it. On 16.9.2026 three inputs that broke this
made 135 false alarms in one night.
