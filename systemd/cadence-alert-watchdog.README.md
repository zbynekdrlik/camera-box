# cadence-alert-watchdog (#794, issue 1567): install / verify / enable

DEV1-side non-60 source-cadence alert. Every 5 min it reads each active camera's own counter page
(`http://<camera>:8896/video.json`, HTTP only, never ssh), measures its captured frame rate and pages when
the rate sits sustained outside 60 +/- 3 fps, e.g. a camera left on 50 fps. It changes nothing on the rig.

What counts as wrong / unknown, and the blind spot (a grabber that pads 50 to 60 by duplication):
`.claude/rules/cadence-watchdog.md`.

## Verify from dev1 (read-only)

```bash
cd ~/devel/camera-box
scripts/cadence-alert-watchdog.sh --dry-run
# Pass 1 seeds every active camera (UNKNOWN). Run it again after 60 s or more: each camera of
# CAMERA_ACTIVE_SET reads `fps=... win=... -> OK`; a camera outside the set reads SKIP.
```

The dry run keeps its own state file. Offline: `CADENCE_CAMERAS="cam3|x"` + `CADENCE_FETCH_CMD=<cmd>` (run
as `<cmd> <addr>`, its stdout is the page).

## Install / enable (dev1, user timer)

```bash
cp ~/devel/camera-box/systemd/cadence-alert-watchdog.service ~/.config/systemd/user/
cp ~/devel/camera-box/systemd/cadence-alert-watchdog.timer   ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now cadence-alert-watchdog.timer
systemctl --user list-timers | grep cadence
```

## Config knobs (all env-overridable)

| Env | Default | Meaning |
|---|---|---|
| `CAMERA_ACTIVE_SET` | the home venue's cameras (`scripts/camera-set.sh`) | the cameras that are read |
| `CADENCE_EXPECTED_FPS` | `60` | the healthy rate |
| `CADENCE_TOLERANCE_FPS` | `3` | WRONG outside [57,63]; 59.94 is in-band |
| `CADENCE_MIN_WINDOW_S` | `60` | windows shorter than this are UNKNOWN |
| `CADENCE_MAX_WINDOW_S` | `21600` | an older base is dropped, not graded |
| `CADENCE_ALERT_CONFIRM_THRESHOLD` | `2` | consecutive WRONG passes before paging |
| `CADENCE_ALERT_THROTTLE_PASSES` | `6` | re-alert every ~30 min at the 5-min timer |
| `CADENCE_TAP_BROKEN_THRESHOLD` | `24` | passes a camera answers without usable counters before one warning (~2 h) |
