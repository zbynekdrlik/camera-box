# rig-lease-server — install note (#1277)

> issue 1584: `<strih-snv>` / `<stream-snv>` = that box's address from its fleet fact (`. scripts/lib/obs-fleet.sh; obs_fleet_host strih-snv`), `<mbc>` = mbc's Dante address (`DSYNC_FLEET_HANDED_OVER`, scripts/lib/dantesync-fleet.sh); never a typed address.

Read-only HTTP exposure of the #830 cross-repo rig lease (`/var/lib/rig-lease/lock/`, issue 1603) on dev1, port
**8890**. It exists because `scripts/lib/rig-lease.sh`'s lockdir contract assumes both lease
participants run ON dev1's local filesystem — true for camera-box's own `full-path-e2e.yml`
runner, **false** for restreamer's OBS-driving E2E jobs, which run on the Windows **stream box**
(stream-snv) as a SYSTEM-level self-hosted runner: a different host that can never see dev1's
local lockdir at all. This server is the read-only window restreamer's pre-`StartStream` check
needs (restreamer#349) — no new SSH credential, no new lease participant, GET-only.

Full consumer contract for restreamer's own runner: `.claude/rules/rig-lease-http.md`.

## Unlike the alert-watchdog units in this directory, this one ships intended to run ENABLED

Every other `*-alert-watchdog.service`/`.timer` pair in this directory ships **disabled by
default** — an alert's absence merely delays a Discord notification. This is different: it is a
**coordination endpoint**, not an alarm. Without it, restreamer's pre-`StartStream` check has no
way to see whether camera-box currently holds the rig lease and must fail OPEN (proceed
regardless) — the exact race #830/#1277 exist to close. The supervisor still performs the actual
`enable --now` at integration (this ticket's own worker never installs/enables/starts anything);
this note documents the INTENDED end state, not something already done.

## The write routes (issue 1432) -- token install

Since issue 1432 the server also has three AUTHENTICATED write routes, `POST /rig-lease/acquire`,
`/heartbeat` and `/release`, so restreamer's stream-box runner TAKES the lease instead of only
reading it (contract: restreamer#349 comment 6179376408, logic: `scripts/rig_lease_write.py`, the
lock itself stays `scripts/lib/rig-lease.sh`). Every write needs `Authorization: Bearer <token>`,
checked against a token file; with no usable token file every write is a 401 (the reads are
unchanged). Install the token once on dev1, never printing it:

```bash
install -d -m 0700 ~/.config/camera-box
umask 077; python3 -c 'import secrets; print(secrets.token_urlsafe(32))' > ~/.config/camera-box/rig-lease-token
chmod 0600 ~/.config/camera-box/rig-lease-token
# the same value as the restreamer repo secret, from stdin (never argv):
gh secret set RIG_LEASE_TOKEN -R zbynekdrlik/restreamer < ~/.config/camera-box/rig-lease-token
systemctl --user restart rig-lease-server.service   # only while held=false
journalctl --user -u rig-lease-server -n 3          # the start line ends "writes=enabled"
```

The token is read per request, so rotating it needs no restart. The file must be owned by the
server's user with no group/other bits, or the server refuses every write.

## Why the GET route has no auth

The payload is `held` (bool) + `holder` (repo/run_id/job/timestamps) + a TTL number — nothing
secret (the issue's own explicit call). A remote holder's `lease_id` (its write capability) is never
part of it.

## Supervisor install + live-verify procedure

```bash
# 1. Manual smoke test — confirm the server serves BOTH shapes correctly before installing the unit:
python3 scripts/rig-lease-server.py --bind 127.0.0.1 --port 18890 &
curl -sS http://127.0.0.1:18890/rig-lease.json   # genuinely free lockdir -> {"held": false, ...}
curl -sS http://127.0.0.1:18890/healthz          # -> ok
kill %1

# 2. Install the --user unit (dev1) — REQUIRES linger enabled, or the unit stops the moment the
#    installing user's last login session ends (a --user manager without linger is torn down on
#    logout). Confirm/enable it once:
loginctl show-user "$USER" -p Linger   # must read "Linger=yes"; if not:
sudo loginctl enable-linger "$USER"
mkdir -p ~/.config/systemd/user
cp systemd/rig-lease-server.service ~/.config/systemd/user/
systemctl --user daemon-reload

# 3. Live-verify BEFORE (or right after) enabling:
systemctl --user start rig-lease-server.service
curl -sS http://dev1:8890/rig-lease.json   # LAN by NAME — the path restreamer's stream-box runner uses (never a literal LAN IP, it drifts)
curl -sS http://100.104.8.125:8890/rig-lease.json # tailscale (if reachable from wherever you check)
journalctl --user -u rig-lease-server -n 30

# 4. Enable it to survive reboots:
systemctl --user enable rig-lease-server.service
systemctl --user is-enabled rig-lease-server.service   # -> enabled

# 5. Confirm the LIVE lease transition is visible (proves "computed fresh per request", never a
#    stale cached snapshot) — during an actual E2E run holding the lease:
curl -sS http://dev1:8890/rig-lease.json   # before: held=false
#   ... start a full-path-e2e.yml run (or scripts/rig-busy-gate.sh acquire manually) ...
curl -sS http://dev1:8890/rig-lease.json   # during: held=true, holder={...}, stale=false
```

## Issue 1404: one more read-only route

The server also serves `/rig-qpsk-markers.csv` from `--serve-dir` (`$RIG_LEASE_SERVE_DIR`: the unit
sets `/run/rig-lease/serve`, the code default is `/var/lib/rig-lease/serve`; never the lease dir). It
still writes nothing: another dev1 unit writes that file (`rig-marker-mirror.README.md`).

## Issue 1603: the lease moves to the dcontroller account

The lease lives in `/var/lib/rig-lease/lock`, a parent the two lease accounts share through a per-uid
ACL (airuleset#1485), and this unit is stopped and disabled at the cutover, when dcontroller's own
lease server takes `:8890` (same port, same URL). What changed, the landing order and the cutover
runbook (with the held-lease read-back across the two accounts): `.claude/rules/rig-lease-http.md`,
"The shared lease dir".

`/program-audio.json` is not served here any more: the dev1 route was retired on 8.10.2026, and the
server answers 404 for it once it is restarted on that code (`program-audio-sampler.README.md`,
the post-merge step). The program-audio sampler runs on strih-snv and serves
`http://<strih-snv>:8891/program-audio.json` itself (`program-audio-sampler.README.md`).

Picking up a route change needs a `systemctl --user restart rig-lease-server.service`, done while
`/rig-lease.json` reads `held=false`.

## Issue 1580: consent, declared hold, the FIFO line -- the post-merge step

The acquire declares `max_hold_s` + `reason` (a legacy `expected_secs` body is clamped to the repo's
ceiling), a heartbeat never moves the release, `POST /rig-lease/extend` is the fourth write route,
and the GET appends `reason`, `declared_hold_s`, `overdue`, `queue`, `bookings`, `asks`
(`.claude/rules/rig-lease-http.md`, "Since issue 1580 (part 2)"). No new token, no unit change.

```bash
# on dev1, once the merge is in ~/devel/camera-box, while held=false:
curl -s http://127.0.0.1:8890/rig-lease.json | python3 -c 'import json,sys; print(json.load(sys.stdin)["held"])'  # False
systemctl --user restart rig-lease-server.service
until curl -sf http://127.0.0.1:8890/healthz >/dev/null; do sleep 1; done   # Type=simple: wait for the bind
curl -s http://127.0.0.1:8890/rig-lease.json | python3 -c 'import json,sys; d=json.load(sys.stdin); print([k for k in ("reason","declared_hold_s","overdue","queue","bookings","asks") if k in d])'
python3 ~/devel/camera-box/scripts/rig_lease_booking.py list   # {"bookings": [], "asks": [...]}
```

A booking for a hold past a repo's ceiling is a camera-box decision, granted on dev1 only (never an
HTTP route; the token is shared with the peers). Example, not part of the step above:
`python3 ~/devel/camera-box/scripts/rig_lease_booking.py grant --repo <owner/name> --max-hold-s <s>
--reason "<why>" [--run-id <run>] [--valid-for-s <s>]`; `revoke <id>` takes it back.

Transition: a gate on the older code (a main-based checkout until the release carrying this change
merges) rewrites the queue file with its one ticket and drops the peers' tickets; the new server
reads that file as one camera-box ticket, so camera-box still goes first.

## What this does NOT do

- It does **not** write anything — no lease acquire/release/reclaim. `scripts/lib/rig-lease.sh`
  (via `scripts/rig-busy-gate.sh`) stays the SOLE writer of `/var/lib/rig-lease/lock/`; this server is a
  pure read window onto that same lockdir.
- It does **not** make restreamer a lease *participant* — restreamer never acquires or holds this
  lease. Its own "currently streaming" state is what protects the REVERSE direction
  (camera-box → restreamer), unchanged by this ticket.
- It does **not** run `RIG_LEASE_RUN_STATUS_CMD` (the bash lease's optional external
  "is the holder's run still alive" checker, unset in every real deployment) — the HTTP mirror's
  staleness verdict rests on the heartbeat age alone. See `scripts/rig_lease_state.py`'s own module
  doc for the full mirror contract.
- It does **not** provide real mount-namespace isolation on dev1 today — see the unit file's own
  `VERIFIED-INERT ON DEV1 TODAY` comment above `NoNewPrivileges=`/`PrivateTmp=`/`ProtectHome=`:
  under this box's current `--user`-unit + kernel-policy combination, systemd silently skips
  namespacing rather than failing the unit, so those directives are currently declared intent, not
  an active guarantee (re-verify against the live kernel policy before relying on them).

## Known cross-unit gotcha — `~/.config/environment.d/*.conf` is GLOBAL, not per-unit

Any file under `~/.config/environment.d/` (including this unit's own `rig-lease-server.conf`, if
you ever create one) is ingested by the systemd **user manager itself** at login and applied to
**every** `--user` unit on this box, not just this one — the SAME mechanism the sibling
`bundle-state-alert-watchdog.README.md` documents. If you add a `RIG_LEASE_DIR` override there to
point this server at a non-default lockdir (e.g. for a local test), it will ALSO leak into every
other `--user` unit dev1 runs, including any that happens to read the same-named variable for an
unrelated purpose. Prefer the unit's own `EnvironmentFile=` (already wired to
`rig-lease-server.conf` specifically) or the CLI flags for anything that must stay scoped to this
one service.

## Tunables (env, override via `~/.config/environment.d/rig-lease-server.conf` or the unit's own
`EnvironmentFile=`)

| Var | Default | Meaning |
|---|---|---|
| `RIG_LEASE_DIR` | `/var/lib/rig-lease/lock` (the unit sets it) | the SAME lockdir `scripts/lib/rig-lease.sh` reads/writes — must never diverge |
| `RIG_LEASE_SERVE_DIR` | `/var/lib/rig-lease/serve` (the unit: `/run/rig-lease/serve`) | the marker file's dir, the SAME one `rig-marker-mirror.service` names |
| `RIG_LEASE_STALE_SECS` | `5400` | heartbeat-staleness threshold — must match `scripts/rig-busy-gate.sh`'s own default (locked by a pytest lock-step test) |

CLI flags (`--bind`/`--port`/`--lease-dir`/`--stale-secs`) always override the env; see
`scripts/rig-lease-server.py --help`.
