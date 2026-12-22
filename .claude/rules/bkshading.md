---
paths:
  - "scripts/bkshading-*"
  - "scripts/lib/bkshading-*"
  - "scripts/lib/ci-run-resolve.sh"
  - "systemd/bkshading-*"
---

# bkshading — remote camera shading control (issue 808)

The code, its tests and the rules about them live in `zbynekdrlik/shading` since issue 1487; here is the
deploy, provisioning and rig side. The release camera-box runs: `.claude/rules/shading-pinned-release.md`.

A multiplatform Rust **service** (`bkshading`, runs on the strih PC — Windows first, Linux later)
that aggregates per-camera **relays** into ONE operator web panel; and a cambox/SBC **relay**
(`bkshading-relay`) that drives a Blackmagic camera over USB-PTP via the `gphoto2` CLI. Shared
crate `bkshading-proto` holds the wire types + the byte-verified PTP mapping (ported 1:1 from the
dev2 MVP `pybridge/mapping.py`). Owner architecture: issue 808 comments 5355836067 / 5356048130 /
5356062847 (2026-08-20).

The full text of this rule is in `.claude/rules-reference/bkshading.md`, which is not loaded automatically: before you change this area, grep that file for the topic, or take the line number from the index, and read that section there.

## Index of the full text (line number: section)

- 15: Non-negotiables (owner decisions)
  - 16: Transports are USB-relay / SBC-relay / ethernet-REST ONLY — NEVER Bluetooth.
  - 21: Camera list is config-driven (`shading:bkshading/service/bkshading.example.toml`): a camera is a record (id, transport, address, optional…
  - 24: The panel lists the box's OWN venue cameras (`STRIH_CAMERAS`; owner 26.10.2026: "ale v pp urcite nie je 7 kamier!!!" -- strih-snv 2 3 5…
  - 33: Issue 1431 (joint event: `strih.lan` is the ONE switch): every cambox relay registers itself, and both strih boxes declare all seven…
  - 57: `relay/src/transport.rs` is split
  - 60: Relay transport = shell out to the `gphoto2` CLI behind the `CameraTransport`-style trait (NOT a `libgphoto2` FFI binding — the trait keeps…
- 76: Service DEPLOY path onto strih (Windows) — issue 808 (repeatable, mirrors the relay canon)
  - 78: Retired default (issue 1317 part 3):
    - 84: The service exe is the pinned release's `bkshading-service-windows-amd64.exe`.
    - 91: Transport = the recordings-retention style:
    - 95: Keep-alive, NOT Task Scheduler RestartCount:
    - 101: Config is seeded ONLY IF absent
    - 105: Two verify gotchas hardened by the #808 review (reusable for ANY Windows-service deploy here):
    - 115: UNVERIFIED (supervisor rig step):
- 121: Service DEPLOY path onto strih (Linux notebook strih-snv) — issue 1353 (the post-M4 sibling of the Windows path)
  - 131: The panel web assets are EMBEDDED in the binary
  - 134: NO cambox relay repoint is needed to migrate the service to another strih.
  - 140: Config seeded ONLY IF absent
  - 144: `systemctl enable` ONLY — never start from the installer
  - 150: GOTCHA — `/api/state` is the RELAY's endpoint, not the SERVICE's
  - 156: GOTCHA — the `ss -tlnp` owner-extraction trailing-quote trap
  - 162: UNVERIFIED (supervisor rig steps):
- 167: E2E harness must PAUSE the relay on the two measurement-critical camboxes (issue 808, live evidence)
  - 181: The fix is `scripts/lib/bkshading-e2e-pause.sh`
  - 189: Do not conflate this with the M3 preflight check
  - 192: This is deliberately its OWN, dedicated ssh call — never spliced into the existing `CAMBOX_PARALLEL_*` device-restore group
  - 198: The CANCELLED-run case — a persistent ON-BOX marker, not just the in-memory was-active var (issue 1278)
    - 200: The pause/restore pair above has a gap the runner's own kill semantics create: a CANCELLED (`gh run cancel`) or otherwise KILLED run never…
      - 212: The fix: a persistent marker file ON THE BOX
      - 217: `bkshading_e2e_pause_stop_cmds` now treats EITHER `systemctl is-active` OR an already-existing marker file as was-active=1
      - 222: `bkshading_e2e_pause_restore_cmds`'s "1" branch clears the marker ONLY in the SUCCESS path
      - 235: No `scripts/recording-e2e.sh` edit at all
      - 244: Not done here (optional per the ticket, not required for the fix): a dev1 watchdog that notices a stale marker with no live E2E run holding…
- 251: The relay lifecycle is EVENT-ONLY on the rig — `rig-mode.sh test` stops+disables it, `event` starts it (issue 1311)
  - 253: Two boot sticks died in 24h (cam1 13.9., cam2 14.9.) on exactly the two boxes with a shading camera on the SAME USB3 root hub as the boot…
    - 261: `rig-mode.sh test` STOPS + DISABLES `bkshading-relay`; `rig-mode.sh event` ENABLES + STARTS it
    - 273: This makes the issue-808 E2E pause/restore a TRUE no-op in TEST mode:
    - 278: It also removes the issue-1229 gphoto2 polling noise from every measurement
    - 281: Distinct from the deploy/ops gate below
  - 287: A box on the REST relay pin is never stopped (issue 1452, owner 10.11.2026)
- 300: A manual interim `systemctl stop bkshading-relay` is NEVER auto-restored — not even by `Restart=on-failure` (issue 1228 TERM-origin finding)
  - 302: Root cause of the 29.8.-30.8. cam1 incident (relay found dead a full day after it was stopped):
  - 313: The lesson generalizes past this one incident: a DELIBERATE `systemctl stop` is never auto-recovered by `Restart=on-failure`, by design…
  - 337: Why this "SIGTERM is always clean" fact applies cleanly to `bkshading-relay` specifically — verified against its own source, not just…
- 354: E2E `[0/8]` camera pre-run auto-check reads `/api/state` — shutter+iso+aperture, NOT focus/exposure-MODE (issue 808 shutter half + issue…
  - 362: What is measurable from `/api/state`, and what is NOT.
  - 375: Report-only python3-safety pattern (reuse for any python3-backed preflight lib).
  - 383: Extending it is anchor-safe by construction.
  - 388: Its ENFORCING sibling (issue 1371) is a different step: do not merge them.
- 395: shading v0.2.x = the REST relay, chosen per box (issue 1452)
- 403: The fleet upgrade carries the relay (issue 1452)
- 410: NEVER deploy OR restart a cambox relay during production — the deploy tool is now rig-busy gated (2026-09-13 escalation, issue 1229)
  - 412: The 2026-09-13 escalation, past the capture-dip class this ticket started on:
  - 421: The doctrine (both halves now enforced in the deploy tool):
- 445: Every cambox gets the relay from setup-device; the relay deploy stops, restores and fails loud (issue 808, 25.9.2026)
  - 447: **The finding:** the 24.9 M.2 re-provisioning of cam1-4 left NO relay on them (no unit, no binary, no gphoto2).
    - 454: **ONE install body:** `scripts/lib/bkshading-relay-provision.sh` (gphoto2 + env derived from the camera-box drop-ins + unit + optional…
    - 463: setup-device enable-state follows `--rig-mode` (default `test`):
    - 472: The relay binary on a cambox:
    - 477: **verify-device `(ao)`** grades binary + byte-matching unit + env + gphoto2 + the mode's enable-state.
    - 483: The deploy's relay state:
    - 490: Every exit after the box is touched restores it:
    - 505: The ro remount is checked
    - 520: Run resolution is ONE shared resolver:
- 570: LAN HTTPS front — PRIMARY full-PWA path (issue 808, owner ruling 17.9.2026)
  - 577: **Topology:** browser (strih/stream/mobile on the LAN) → DNS `shading.newlevel.media` = `10.77.9.200` (dev1 LAN, **DNS-only / not…
  - 582: **Reproduce it on dev1:** `scripts/dev1-shading-https-install.sh --install` (idempotent) and `--check` (report-only: packages, DNS answer…
  - 591: Cloudflare pieces (dev1, NOT committed):
  - 596: GOTCHA — negative DNS cache:
  - 599: GOTCHA — h2 vs WebSocket:
  - 606: Rejected alternative — cloudflared tunnel
- 612: Relay + service LOGGING is on by default, and gphoto2 shell-outs are BOUNDED (issue 1309, 15.9.2026)
  - 621: The relay logs EVERY gphoto2 command at info through ONE centralised seam
  - 628: gphoto2 shell-outs are BOUNDED.
  - 637: The service logs every `PUT /api/params`
  - 641: **verify-device `(am)`** HARD-FAILs a box that RUNS the relay if the LIVE unit's `TasksMax` > 512 (the #1309 blast-radius ceiling, already…
  - 646: **rig-dev-handover-check** gains a `shading` item (`rig_dev_handover_decision.py` + a read-only per-cambox ssh+curl probe in the…
- 652: Service redeploy on strih: the installer's start dies with the ssh session — relaunch via the keep-alive task (16.9.2026)
- 656: Router entry (moved from CLAUDE.md, issue 1552)

<!-- rules-split 7c80cf63 df787423 39bdd9f9 0d1c3d14 d907a3ae c87edd32 aa5eb51b 235c091b 48d3c913 709c5f75 4972fdd3 3e873cf3 1768f0d3 4cac2ec0 d052bf94 8d576af6 dff24cd9 c4ef43f1 50c349d7 48caf5ad ff9b7026 95ba9fca -->

## Newest sections, in full

## LAN HTTPS front — PRIMARY full-PWA path (issue 808, owner ruling 17.9.2026)

The owner ruled 17.9.2026: HTTPS **áno, ale cez lokálnu sieť, nie cez internet** — a trusted-cert
HTTPS origin, but traffic stays on the LAN, never through the internet. So the full PWA install
from any LAN PC/mobile now comes from a **dev1 nginx TLS reverse proxy on a PUBLIC DNS NAME that
resolves to dev1's PRIVATE LAN IP** — never the cloudflared tunnel.

- **Topology:** browser (strih/stream/mobile on the LAN) → DNS `shading.newlevel.media` =
  `10.77.9.200` (dev1 LAN, **DNS-only / not proxied**) → dev1 nginx `:443` (Let's Encrypt cert via
  DNS-01) → `http://strih.lan:8770` (the bkshading panel). Traffic never leaves the LAN; the
  internet is used **only** for the DNS lookup and the ACME cert renewal (the rig on an event has
  mobile data for those).
- **Reproduce it on dev1:** `scripts/dev1-shading-https-install.sh --install` (idempotent) and
  `--check` (report-only: packages, DNS answer, cert presence, nginx site enabled + `nginx -t`,
  `curl` 200 on the manifest). The committed nginx site is `scripts/nginx/shading.newlevel.media.conf`
  (== the lib's default render — a drift-guard test pins the equality). The pure decisions (site
  render, certbot argv, deploy hook, cloudflare.ini, --check verdict) live in
  `scripts/lib/shading-https.sh` and are tested by `tests/python/test_shading_https_install_808.py`.
  Flags: `--hostname` / `--upstream` / `--lan-ip` / `--email` (live defaults baked in), `--dry-run`
  (rehearse the DNS record step). The installer needs privilege for `/etc` writes; the owner/
  supervisor runs it on dev1 (never a lane worker).
- **Cloudflare pieces (dev1, NOT committed):** the DNS A record is created via the airuleset
  `cli_cloudflare_dns` API client (zone token `~/.secrets/cloudflare-newlevel`); the certbot DNS-01
  credentials live in `/etc/letsencrypt/cloudflare.ini` (root:600, token copied from that secret
  file — NEVER printed, NEVER committed); `certbot.timer` renews and the deploy hook
  `/etc/letsencrypt/renewal-hooks/deploy/nginx-reload.sh` reloads nginx.
- **GOTCHA — negative DNS cache:** never query the public name BEFORE the A record exists. A failed
  lookup poisons resolver negative caches for the zone SOA minimum (**1800 s**). `--install` creates
  the record FIRST; run `--check` (which queries) only after.
- **GOTCHA — h2 vs WebSocket:** the panel pushes live state over WS, and browsers speak WS over
  **HTTP/1.1** (the proxy uses `proxy_http_version 1.1` + `Upgrade`/`Connection` passthrough; the
  supervisor's live dev1 stand-up confirmed `/ws` → 101). Over HTTP/2 the `Upgrade` handshake is
  rejected 400 — so a raw `curl --http2` WS
  probe returns 400 while a real browser (which negotiates 1.1 for the WS) works. Test WS with an
  HTTP/1.1 client, not `curl` over h2. nginx 1.24 has NO `http2 on;` directive — the http2 flag rides
  on `listen 443 ssl http2;`.
- **Rejected alternative — cloudflared tunnel** (`scripts/bkshading-provision-cloudflared.sh`, kept
  for reference): the owner rejected any internet path 17.9.2026 (every request would leave the LAN
  and come back). The provisioning script + its systemd unit stay in the repo as the optional
  alternative, but the LAN HTTPS front above is the canonical path.


## Relay + service LOGGING is on by default, and gphoto2 shell-outs are BOUNDED (issue 1309, 15.9.2026)

The 2026-09-13/15 half-dead-cambox class lands right after bkshading-relay activity, and each time
it was undiagnosable: the relay emitted ZERO journal lines on a RUNNING unit (`journalctl -u
bkshading-relay -b` = 0 — its subscriber defaulted to info but nothing logged per command), and the
strih service logged NOTHING for a `PUT /api/params` while spamming `WARN relay unreachable` every
2 s (365 KB/run). The 15.9. escalation was "shading crashol po dvoch zdvihnutiach clony" — two
aperture SETs = two gphoto2 shell-outs. The fix makes the whole chain reconstructible + bounded:

- **The relay logs EVERY gphoto2 command at info through ONE centralised seam** `Gphoto2Cli::run`
  (`shading:bkshading/relay/src/transport.rs`): kind (detect/read/set), param + value, the exact argv, rc,
  duration_ms, and on failure the stderr tail — one structured line per command. Startup logs the
  camera-detect result; `note_online_transition` logs one line per camera online/offline FLIP. The
  `Gphoto2Runner` TRAIT is deliberately untouched (the logging + timeout live only in the real
  `Gphoto2Cli`), so every fake-runner unit test stays green in shape. Reads stay cached (issue 1229),
  so info volume is ~3 lines per real read cycle (once per 10 s floor), never per-poll.
- **gphoto2 shell-outs are BOUNDED.** `run_with_timeout` gives every command a hard 8 s timeout
  (`GPHOTO2_TIMEOUT`) that KILLS + reaps the child (stdout/stderr drained on threads so a large
  output can't deadlock the wait) — a gphoto2 hung on a busy USB-PTP device can no longer hold the
  serialized camera lock forever. SET and READ already serialise through the one `read_cache` mutex
  (no parallel fork); on top of that a pure single-flight `SetQueue` (`bkshading-proto`) coalesces a
  burst of SETs latest-wins: the first runs, concurrent SETs fold into `pending`, the in-flight
  worker drains the coalesced latest — so "raising the aperture twice" NEVER forks a second gphoto2.
  `apply()` is unchanged (existing `apply(&req)==count` tests stay green); the HTTP handler calls the
  new `submit()`, which returns `Applied(n)` or `Coalesced` (`202 {"coalesced":true}`).
- **The service logs every `PUT /api/params`** (`forward_set`: id/params/status/latency_ms, error
  body on failure), and the per-poll `relay unreachable` WARN is DOWNGRADED to `debug`; reachability
  is now logged ONCE per transition (`monitor::reach_transitions`, mirroring `fps_alert_transitions`)
  + a 5-min heartbeat count in the pump — so a chronic-down relay is visible without the spam.
- **verify-device `(am)`** HARD-FAILs a box that RUNS the relay if the LIVE unit's `TasksMax` > 512
  (the #1309 blast-radius ceiling, already in the unit) OR an ACTIVE relay emits zero info journal
  lines this boot (an old binary predating info-by-default logging). Relay absent = `na`;
  disabled/inactive (the TEST-mode default per the lifecycle section above) skips the log assertion.
  Pure `relay_blast_radius_verdict`/`relay_tasksmax_within_ceiling`, inserted BEFORE `(q)`.
- **rig-dev-handover-check** gains a `shading` item (`rig_dev_handover_decision.py` + a read-only
  per-cambox ssh+curl probe in the orchestrator): SHADING-ON (enabled+active+online) = OK,
  SHADING-DEAD (enabled but crashed) = FORGOT (the crash class), SHADING-OFF (disabled = the dev
  default) / SHADING-NO-CAMERA / SHADING-UNREACHABLE = neutral → UNKNOWN. So "shading is off on
  cam1" is reported, never discovered, and an all-disabled dev fleet never false-forgots.

## Service redeploy on strih: the installer's start dies with the ssh session — relaunch via the keep-alive task (16.9.2026)

`scripts/bkshading-deploy-service.sh --execute` copies the exe, registers the `bkshading-service` keep-alive task and starts the service from the ssh session; Windows OpenSSH tears that process down at disconnect (the same job-object physics as OBS-over-ssh, issue 859), so 60 s later there is no process and no `:8770` listener while the script printed `OK … Listening`. Recovery = `schtasks /run /tn bkshading-service` over ssh (session-agnostic; the task launches the exe detached) → `keep-alive: bkshading service was not running - relaunched`; verify from dev1 with `curl :8770/api/version`. The relay on a cambox is unaffected (systemd unit). Followup for the script: start via the task, verify from a SECOND connection.

## Router entry (moved from CLAUDE.md, issue 1552)

- bkshading deploy + operation here (service + cambox/SBC relay provisioning, USB/USB-Eth only never BT, #808) → `.claude/rules/bkshading.md` (auto-loads on its `paths:`)
