# obs-change-alert-watchdog: install note (issue 1591)

The dev1-side pager (`scripts/obs-change-alert-watchdog.py`) pages once when an input latency or the program
audio sync offset of a strih / stream OBS changes during a production (`page:obs-change-<box>`). Lost
pictures, sound and clocks are dcontroller's pages (issue 1642).

It reads `GET http://<box>:8899/video-connections.json` (HTTP only) of every `scripts/strih-boxes/*.env` box
at its OBS_FLEET row host. Override: `OBS_CHANGE_BOXES="name|host ..."`. The audio offset needs one OBS-WS
read per box; an OBS whose WebSocket asks for a password needs `OBS_WS_PASSWORD` in a drop-in
`EnvironmentFile=` (without it the audio part logs "not read", the latency part works).

```bash
ln -sf ~/devel/mediabox/systemd/obs-change-alert-watchdog.service ~/.config/systemd/user/
ln -sf ~/devel/mediabox/systemd/obs-change-alert-watchdog.timer ~/.config/systemd/user/
systemctl --user daemon-reload
~/devel/mediabox/scripts/obs-change-alert-watchdog.py --dry-run     # one pass, sends + writes nothing
systemctl --user enable --now obs-change-alert-watchdog.timer
```

State: `~/.local/state/camera-box/obs-change-alert-watchdog.json` (delete it to start from new values).
Rules: `.claude/rules/obs-change-watchdog.md`. Test: `python3 -m pytest tests/python/test_onair_change_1591.py`.
