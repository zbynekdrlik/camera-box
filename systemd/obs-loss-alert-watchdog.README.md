# obs-loss-alert-watchdog — install note (issue 1553)

The dev1-side pager (`scripts/obs-loss-alert-watchdog.py`, pure core `scripts/obs_loss_decision.py`)
pages Discord when an OBS box of EITHER venue loses picture or audio packets. On 22.11.2026 every PP
camera lost JPEG XS slices for hours and the only monitor was a hand read in an interactive session
that ran out mid-service. This runs every 60 s on its own, no session needed.

## What it reads

`GET http://<box>:8899/video-connections.json` (bundle-state-server.py, issue 1540) — HTTP only, never
ssh to a broadcast box (issue 1567). Boxes: every `scripts/strih-boxes/*.env` STRIH_HOSTNAME, dialled
at its OBS_FLEET row host (PP: `*.remote.lan`, issue 1576). Override: `OBS_LOSS_BOXES="name|host|home ..."`.

## What pages

- **Loss** = the DELTA since the previous pass of an INPUT connection's loss counters: JPEG XS
  `jxs_lost_slices` / `jxs_concealed` / `jxs_undecodable` / `jxs_dropped_unread`, Dante `rx_loss` /
  `rx_holes` / `rebootstraps`, genlock `relocks`. `underruns` (an input whose source is off) is not loss.
- **Per loss episode per box** (`page:obs-loss-<box>`): the first loss pages, loss that goes on
  pages again every 10 min; the episode closes after 10 quiet minutes with a log-only RECOVERY line,
  so the next loss pages again.
- **Unreadable**: an `always` box (strih-snv, stream-snv), or a `traveling` PP box that is home (its
  OBS-WS :4455 answers), whose endpoint fails 2 passes pages once per outage
  (`page:obs-loss-<box>-unreachable`; 10 passes for a box never seen answering). A PP box that is not
  home is AWAY, log only. A read from another `node` than the box name is refused.
- **Never counted**: a new OBS run (`run_id`) or a connection restart (`counters_since`, a counter
  going down) re-baselines; a delta measured from a read taken less than 60 s after the OBS start or
  the connection start is not counted (owner 1.12.2026).

Pages use the airuleset `page:` class (the owner policy lets it through; one page per check per 10 min).
Both rig modes; no EVENT gate.

## On-air change (issue 1591)

The same pass pages once when an input latency or the program audio sync offset of a strih / stream OBS
changes during a production (`page:obs-change-<box>`). The audio offset needs one OBS-WS read per box;
an OBS whose WebSocket asks for a password needs `OBS_WS_PASSWORD` in a drop-in `EnvironmentFile=`
(without it the audio part logs "not read", the latency part works).

## Install (dev1, user units)

```bash
ln -sf ~/devel/camera-box/systemd/obs-loss-alert-watchdog.service ~/.config/systemd/user/
ln -sf ~/devel/camera-box/systemd/obs-loss-alert-watchdog.timer ~/.config/systemd/user/
systemctl --user daemon-reload
~/devel/camera-box/scripts/obs-loss-alert-watchdog.py --dry-run     # one pass, sends + writes nothing
systemctl --user enable --now obs-loss-alert-watchdog.timer
journalctl --user -u obs-loss-alert-watchdog.service --since -10min  # must show "pass end"
```

State: `~/.local/state/camera-box/obs-loss-alert-watchdog.json` (delete it to re-baseline every box).
Rules + rationale: `.claude/rules/obs-loss-watchdog.md`. Test: `python3 -m pytest tests/python/test_obs_loss_pager_1553.py`.
