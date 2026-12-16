# obs-session-watchdog — install note (#979)

> issue 1584: `<strih-snv>` / `<stream-snv>` = that box's address from its fleet fact (`. scripts/lib/obs-fleet.sh; obs_fleet_host strih-snv`), `<mbc>` = mbc's Dante address (`DSYNC_FLEET_HANDED_OVER`, scripts/lib/dantesync-fleet.sh); never a typed address.

The obs64/AHK Windows-session-visibility watchdog (`scripts/obs-session-watchdog.sh`) is the
CONTINUOUS sibling of #977's per-PR E2E gate preflight, and closes issue 958's real gap: a
session-0 `obs64` (launched via ssh+`Invoke-CimMethod`) is fully healthy on OBS WebSocket, NDI, and
the OBS log — completely invisible to the operator on the console — yet #977's gate only fires on
a push. The real incident sat like this for **~3.5 hours** before the user found it manually. This
watchdog polls each Windows genlock OBS box over `win_ssh_run` (`scripts/lib/win-ssh-exec.sh`, #703)
on a **dev1 systemd --user timer**, reusing the SAME session-visibility probe #977/#978 use
(`scripts/lib/obs-session-visibility.sh`). The roster is the `scripts/lib/obs-fleet.sh`
`obs-session` facet = strih-snv <strih-snv> + stream-snv <stream-snv> + resolume `resolume.lan`
while home. **Since issue 1474 the probe is picked by fleet class:** a linux-genlock box (strih-snv,
stream-snv) gets the recording-e2e `[0/8]` Linux check instead -- `systemctl --user is-active
strih-obs.service` word of the box's `:8899` snapshot (issue 1567: never an ssh login) plus a bounded obs-websocket round-trip
(`scripts/lib/strih-platform.sh`) -- and never the PowerShell probe. A dead obs-websocket is
`obs-liveness-watchdog.sh`'s page (same boxes, same unit-restart recovery), so this watchdog decides
nothing then; it pages only OBS answering on :4455 while `strih-obs.service` is not active (an OBS
outside its supervisor, not the operator's kiosk instance), with the plain-ssh
`systemctl --user restart strih-obs.service` recovery. All boxes share the SAME
`#391 obs_watchdog_confirm`/`obs_watchdog_alert_throttle` decision logic
(`scripts/lib/obs-watchdog-decision.sh`) — no second/third mechanism anywhere in this stack.

## Auto-recover design decision — DETECT + ALERT automatically, RECOVERY is agent-driven

Same precedent as `scripts/obs-liveness-watchdog.sh` (#391) and `scripts/imag-obs-alert-
watchdog.sh` (#882): the win-* MCP is agent-only, so a dev1 systemd timer cannot itself drive a GUI
relaunch. This watchdog **detects** a confirmed invisibility automatically and **alerts** the owner
via Discord, embedding the exact ready-to-run recovery command:
`bash scripts/launch-obs-genlock.sh --box <box> --force` (paste the printed PowerShell program into
the box's win-strih / win-stream-snv MCP Shell — the SAME wrapper #978 hardened to self-verify
session visibility on every future launch).

## It ships DISABLED by default — on purpose

These units are committed but **NOT installed and NOT enabled** by this repo. Before this watchdog
ever runs unattended, the **SUPERVISOR** must install it, **live-verify** it (a genuine session-0
obs64/AHK alerts, a healthy box never false-positives), and only then enable the timer. Do **not**
enable it as part of merging the PR.

## Conservative gates (why it won't spam false alerts)

- Requires **2 consecutive confirmations** (`OBS_SESSION_WATCHDOG_CONFIRM_THRESHOLD`, default 2)
  before alerting — one transient ssh/probe hiccup is observe-only, never an alert.
- A visible read on any pass **resets** that box's confirm counter to 0.
- Once confirmed, repeat alerts for the SAME persisting condition are throttled to once every
  `OBS_SESSION_WATCHDOG_ALERT_THROTTLE_PASSES` passes (default 10, ≈50 min at the 5-min timer
  cadence) — a changed condition (e.g. escalating from a session-0 obs64 to a missing AHK) always
  re-alerts immediately regardless of the throttle.
- An **empty ssh probe (connectivity failure) is logged and skipped for that pass, never treated
  as a false INVISIBLE alert** — the fleet's own `[0/8]` reachability preflight is the authority
  for connectivity, not this watchdog (same explicit precedent as #882).

## Supervisor install + live-verify procedure

```bash
# 1. Dry-run a single pass — measure + decide + LOG only, NEVER alert:
scripts/obs-session-watchdog.sh --dry-run        # inspect the per-box probe + decision

# 2. Install the --user units (dev1):
mkdir -p ~/.config/systemd/user
cp systemd/obs-session-watchdog.service ~/.config/systemd/user/
cp systemd/obs-session-watchdog.timer   ~/.config/systemd/user/
# stream/resolume ssh creds default to targets.md's "SSH: newlevel/newlevel"; override if needed:
#   mkdir -p ~/.config/environment.d
#   printf 'RESOLUME_SNV_PW=...\nSTREAM_SNV_PW=...\n' > ~/.config/environment.d/obs-session-watchdog.conf
systemctl --user daemon-reload

# 3. Live-verify BEFORE enabling the timer:
#    a) with BOTH boxes healthy (session=1, visible window) -> a manual pass must NOT alert:
systemctl --user start obs-session-watchdog.service ; journalctl --user -u obs-session-watchdog -n 50
#    b) simulate a genuine session-0 relaunch on ONE box (e.g. via the documented ssh+CIM recipe,
#       agent-driven, then restore via launch-obs-genlock.sh --force afterward) -> two consecutive
#       passes must alert with the correct box + reason + recovery command.

# 4. Only after both checks pass, enable the recurring timer:
systemctl --user enable --now obs-session-watchdog.timer
systemctl --user list-timers | grep obs-session-watchdog

# Disable later:
systemctl --user disable --now obs-session-watchdog.timer
```

## Tunables (env, override in the unit or environment.d)

| Var | Default | Meaning |
|---|---|---|
| `OBS_SESSION_WATCHDOG_CONFIRM_THRESHOLD` | `2` | consecutive invisible readings before alerting |
| `OBS_SESSION_WATCHDOG_ALERT_THROTTLE_PASSES` | `10` | passes between repeat alerts for the same condition |
| `OBS_SESSION_WATCHDOG_BOXES` | the obs-fleet `obs-session` facet (`strih-snv\|<strih-snv> stream-snv\|<stream-snv> resolume-snv\|resolume.lan`) | roster override (`name\|host` pairs; a name with no windows-genlock / linux-genlock fleet row is skipped) |
| `OBS_SESSION_CURL_TIMEOUT` | `10` | the Linux unit probe's bound: an HTTP read of the box's `:8899` snapshot (issue 1567) |
| `OBS_SESSION_OBS_PHASE2_DIR` | the script's own dir | where `obs_phase2.py` (the Linux obs-websocket round-trip) is read from -- a test seam |
| `<NAME>_HOST` (e.g. `STREAM_SNV_HOST`, `RESOLUME_SNV_HOST`; the names follow the issue-1414 box names) | the roster's host | per-box address override; `<NAME>` = the fleet name upper-cased, every non-alphanumeric turned into `_` |
| `<NAME>_USER` / `<NAME>_PW` (e.g. `STREAM_SNV_PW`, `RESOLUME_SNV_PW`) | `OBS_SESSION_DEFAULT_USER` / `OBS_SESSION_DEFAULT_PW` | per-box ssh creds (same `<NAME>` rule) |
| `OBS_SESSION_DEFAULT_USER` / `OBS_SESSION_DEFAULT_PW` | `newlevel` / `newlevel` | fleet-wide ssh login (targets.md) for a box with no per-box override |
| `OBS_SESSION_WATCHDOG_STATE_FILE` | `$XDG_RUNTIME_DIR/camera-box-obs-session-watchdog.state` | per-box confirm/throttle state — deliberately DIFFERENT from #391's own state file, since both key on the same box names |
