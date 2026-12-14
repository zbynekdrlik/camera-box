# capture-loss-alert-watchdog — install note (issue 1592)

The dev1-side pager (`scripts/capture-loss-alert-watchdog.sh`) for camera frames lost at a cambox
INPUT (HDMI -> grabber -> V4L2). At the 12.12.2026 Poprad concert cam1 lost 7, cam3 21 and cam4 (the
Teradek) 65 captured frames; each camera counted them on its `:8896/video.json` and nobody read the
counters until the next day. Owner: a live loss must be seen during the service, per camera per 10 min,
and only when it is non-zero.

- **Cameras:** every camera a venue fact file lists, both venues, at its dev1 address
  (`python3 scripts/capture_loss_decision.py roster`, read through `dantesync_fleet.camera_rows`).
- **Read:** `GET http://<camera>:8896/video.json`, curl `--max-time 5`, HTTP only (never ssh).
- **Grade** (`scripts/capture_loss_decision.py`): the growth of the counters since the previous pass's
  read. A grown `capture_dropped` / `capture_corrupted` = ONE Slovak page line for that camera (a grown
  `capture_lost` is named beside them, but alone it never pages: a healthy camera's slot crossing adds
  one); a quiet window sends nothing; a camera-box restart (a new `run_id`) or a counter that went back
  re-bases without a page; a read in the first 60 s of a start, an unreadable or a foreign page keeps
  the base and never pages. A page that was not sent keeps the base, so the next pass pages it again.
- **Delivery:** `airuleset.py notify --dedup-key page:capture-loss-<cam>:<10-min bucket>` (the page:
  class the owner's phone policy lets through). Detection only.
- **State:** `~/.local/state/camera-box/capture-loss-alert.state` (the dry run keeps its own
  `capture-loss-alert-dryrun.state`).

## Install (supervisor, dev1)

The cameras need the camera-box release that serves the counters (every camera-box since issue 1540
does; the issue-1592 keys are not needed by this pager).

```bash
scripts/capture-loss-alert-watchdog.sh --dry-run   # BASELINE per camera, no page
# >= 1 min later, a second dry run: CLEAN (or a WOULD page line naming a real loss)
scripts/capture-loss-alert-watchdog.sh --dry-run
cp systemd/capture-loss-alert-watchdog.{service,timer} ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now capture-loss-alert-watchdog.timer
```

Then read its first pass (`.claude/rules/dev1-systemd-user-unit-hardening.md`):
`journalctl --user -u capture-loss-alert-watchdog.service --since -15min` must show `pass end` and
`Finished`, never `status=203/EXEC`. The timer is on `scripts/lib/watchdog-roster.sh`, so the
"development" handover check reports it when it is off.
