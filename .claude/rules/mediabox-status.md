---
paths:
  - "crates/mediabox-status/**"
  - "scripts/mediabox_manifest.py"
  - "scripts/mediabox-boxes/**"
  - "scripts/mediabox-services/**"
  - "systemd/mediabox-status.service"
  - "tests/python/test_mediabox_manifest_1602.py"
  - "scripts/mediabox-status-deploy.sh"
  - "scripts/lib/mediabox-status.sh"
  - "scripts/mediabox_status_grade.py"
  - "scripts/mediabox-dante-lease.py"
  - "tests/python/test_mediabox_status_install_1602.py"
---

# The machine service `mediabox-status` + its box facts (issue 1602)

One agent per media box (camera boxes, the OBS boxes, new media boxes such as `mediabox-besiedka-snv`)
on `:8893`: the MACHINE SERVICE of dcontroller's rig-service contract v2, section 4 (contract: dcontroller
`docs/rig-service-contract.md`, posted on issue 1602 as comment 7710998959; camera-box's answer 7711038781).
It names the machine and lists every rig service the box can run, also those that are off or down.

**cam2's intercom reads `inactive` without a problem in TEST mode** (issue 1666): its own condition holds it back
while the test picture has the sound card, and systemd says so (`ConditionResult=no` with a
`ConditionTimestamp`; without that time nobody started the unit since the boot, a problem, issue 1668). systemd judges a condition
only at a start, so TEST asks for one after it stopped the service. A program that parks a service another way
needs that start too, or the machine reads `warn`.

**It switches nothing.** The owner ruled on 14.12.2026 (airuleset#1484) that each service owns its own
on/off (contract section 3: `state`, `PUT /api/state` on the service itself). An earlier cut of this lane
switched units through systemctl with an rw window; it was removed. Never add unit switching here: a
service's on/off request goes to that service's project.

## The facts and the two generated files

- `scripts/mediabox-services/<id>.env`: one file per SERVICE (the stem is its stable id): `SERVICE_APP`,
  `SERVICE_UNITS` (first = main unit), `SERVICE_SCOPE` (`system` | `user:<name>`), `SERVICE_STATUS`
  (`none` | `lan:<port><path>` | `local:<port><path>` = loopback only). Every status is the
  `probe_url` (what the machine service reads); only a LAN `/api/status` (the contract's status:
  vdisplay, strih-tally, `obs` on `:8899` since issue 1600, the machine service) is also the `status_url` dcontroller reads,
  `SERVICE_VERSION` (`status` | `self` | `command:<abs> [args]` | `file:<abs> [key]`). The machine
  service's own fact says `SERVICE_APP=machine`. No fact says whether a service is on.
- `scripts/mediabox-boxes/<name>.env`: one file per BOX: `MEDIABOX_NAME` (= stem = rig name),
  `MEDIABOX_VENUE`, `MEDIABOX_LAN_IP` (`strih-fact` on an OBS box = the `STRIH_IP` of its
  `scripts/strih-boxes/<name>.env`: issue 1584's guard `tests/python/test_fleet_address_literals_1584.py` allows an SNV PC
  address only on its fact line, so never copy it here; the crate's fixtures use 192.0.2.x for the same reason), `MEDIABOX_DANTE_IP` (`none` | `dhcp` | an IPv4),
  `MEDIABOX_SERVICES` (must include `mediabox-status`).
- **A display box also carries its network** (issue 1598): `MEDIABOX_LAN_MAC`, `_LAN_PREFIX`, `_LAN_GATEWAY`, `_LAN_DNS`
  (all or none) and, with a fixed `MEDIABOX_DANTE_IP`, `MEDIABOX_DANTE_VLAN` + `_DANTE_PREFIX`. `--print net` gives them
  to `scripts/mediabox-net.sh` (`vdisplay-install.md`). Refused on a `camera-box` or `obs` box. Its Dante address goes
  into `machine.json` (`dante: fixed`, `dante_address`, the second of `addresses`), so a box installed before the fact
  changed FAILs the status verify until `mediabox-status-deploy.sh --apply`.
- `dlisten` (dstack's Dante player, `:8711`) is only DECLARED here: dstack installs it and owns its on/off.
- The strih-boxes grammar (parsed, never sourced; every key required; unsafe characters refused).
- `scripts/mediabox_manifest.py --box NAME --out-dir DIR` writes `DIR/services.json` (the manifest) and
  `DIR/machine.json` (the identity of contract section 2, `{name, venue, addresses}` plus `dante`:
  `none` | `dhcp` | `fixed` and `dante_address` when known); setup copies both to `/etc/mediabox/`.
  `--print services|machine`, `--all-dir DIR` (`DIR/<name>/`), `--check`.
- **The Dante side comes from the strih fact** (`MEDIABOX_DANTE_IP=strih-fact` on the four OBS boxes reads
  `STRIH_PROGRAM_VBAN_LEG_ADDR`: `static:<ip>/<len>` = that fixed address (strih-snv since the issue-1584
  renumber), `dhcp:<net>` = dhcp, `none` = none). A DHCP leg (`dhcp:`) gives `MEDIABOX_DANTE_IP=dhcp`, the identity says `"dante": "dhcp"` with no address, and the
  machine service reports `warn` ("names no Dante address although <box> has a Dante leg") until the
  address is there. The lease hook puts it there (section "Installing it"). Never build it into the agent
  (the identity file is the one source). A
  fixed Dante address in the facts is written into `addresses` and `dante_address`.
- **Parity tests** pin the new facts to the old ones: an OBS box's address / venue / hostname / Dante side =
  `scripts/strih-boxes/<box>.env`; a camera's address = `camera_resolve`, its venue = the strih whose
  `STRIH_CAMERAS` lists it; `intercom-cambox` exactly where `CAMERA_INTERCOM_MODES` says `service`; every
  `cambox-relay@` a strih names is on that camera. Changing one of those facts means changing both.
- `crates/mediabox-status/tests/manifest_from_facts.rs` runs the generator over the real facts into the
  agent's own readers (`manifest.rs`, `identity.rs`), so writer and readers cannot drift.
- `mediabox-besiedka-snv`'s address is the fixed `10.77.9.27` the network gave it (mikrotik-nlm issue 17, 14.12.2026); `scripts/mediabox-net.sh` writes it.

## The API (contract v2)

- `GET /api/status`: `app: "machine"`, `version`, `run_id`, `health` + `problems`, `contract: 2`,
  `machine: {name, addresses}` ONLY from `/etc/mediabox/machine.json` (`--identity`; missing or invalid =
  health bad naming the file, `machine: null`, never a hostname), `state: "on"`, `switchable: false`,
  `services: [{id, app, status_url, probe_url, active, state, health, version, units, status_error?}]`.
  `state` / `health` are the service's OWN word from its status. The manifest and identity are re-read
  per gather.
- `network: {<card>: {link, speed_mbit, duplex}}` (issue 1649): the wired cards from sysfs, `null` = not known.
  Speed and duplex are read again only when `carrier_changes` or the card's index moved, because each read
  asks the driver (USB traffic on stream-snv). The expected speed is dcontroller's site fact, never judged here.
- **A read is bounded and shared**: every system unit is read in ONE `systemctl show -p ... u1 u2 ...`
  (1.5 s; when the batch fails for any reason but a timeout, e.g. a unit systemctl refuses, every unit is
  re-read on its own, concurrently, so only that one is unreadable); each service's own reads (user units
  on the blocking pool, its status probe 1.5 s, its version command 1.5 s) run beside it under a 2 s
  deadline per service, so a stalled service, a hung file or a stalled systemd never holds the status (it
  reads "timed out" / "no answer within" / "read timed out after 2000 ms").
- **The gather runs detached** (`tokio::spawn`) and stores its document in the cache itself; readers
  await it through a watch channel. A reader that hangs up (a short-timeout poller) never cancels it, and
  the document is served again for 1.5 s (`CACHE_TTL`). Parallel readers share ONE gather.
- **The journal hears changes only** (`crate::changelog`): at `info` (the unit's level) a "service
  changed" line when a service's facts change, a "machine changed" line when the health or problems change,
  a "status summary" every 10 min. A camera box keeps its journal in a 20M RAM store (`log-diet.sh`); the
  per-read detail is `debug`, on demand (a drop-in `Environment=RUST_LOG=debug`).
- **A user unit is read from files, never through its user manager**: `systemctl --user -M <user>@` is
  a `systemd-run` + PAM login session (pam_motd, lastlog / wtmp, a logind session) on every call.
  `crate::userunit` takes the uid and home from `/etc/passwd`, the unit file from the user unit search
  path (`/dev/null` = masked), enabled from a `*.wants` / `*.requires` link, active from its cgroup's
  `populated` under `user@<uid>.service` (no `failed` that way). `--fs-root` (env `MEDIABOX_FS_ROOT`) is
  the tests' seam.
- **The operator's home is not readable to the agent, on purpose kept so.** Measured live 14.12.2026
  through the fleet: `/home/newlevel` is 0750 on strih-snv and strih-pp, and `~/.config` is 0700 on
  strih-snv, so no group drop-in can open it to the unprivileged agent. DECIDED: the OBS user unit's
  `load` / `enabled` read `unknown` (never a guess, never a machine problem); its `active` still comes from
  the world-readable cgroup. OBS's own health is OBS's contract status (`:8899/api/status`), and an OBS that does not answer
  is shown unreachable by dcontroller (contract section 7). Never widen the home's modes for this.
- The machine judges only what belongs to no single service: identity + manifest readable (bad), a
  manifest written for another machine, a listed unit not installed, a unit not running while it starts at
  boot (`enabled` / `enabled-runtime` only: a static, indirect, linked, alias, generated or transient unit
  starts when something pulls it in), a running service whose status is unreadable (warn). A service the box does not start (disabled /
  masked / held back by its own condition) and that is not running is listed without a problem.
- **Never judge a camera here** (issue 1600): grading `:8896/video.json` in this agent would be guessing another
  service's health. camera-box serves its own `GET /api/status` on `:8896` (vstack repo), then its fact changes.
- `GET /api/machines`: the bare `[{name, status_url}]` of the venue (503 `{"error"}` without a manifest).
- `PUT /api/state`: always 400 `{"error"}` (switchable: false).
- Section 1's floor: `GET /api/config` = `{}` with ETag `"machine-config-empty"`; `PUT /api/config` with
  that `If-Match` or `If-Match: *` (RFC 9110: the empty config always exists) and `{}` = 200 `{}`,
  another or no `If-Match` = 412, any field = 400; `GET /api/schema` allows nothing; `GET /api/sources` =
  `{"errors": []}`.

## The unit

`systemd/mediabox-status.service`: the static user `mediabox-status` (`systemd/mediabox-status.sysusers`; never
`DynamicUser`: dbus-daemon closes a dynamic user's connection, read on every box 15.12.2026) with an empty `CapabilityBoundingSet`: it only
reads (a `systemctl show` property read over the system bus needs no privilege, the user unit comes from
files), and a version command named in the manifest runs unprivileged too (absolute paths only,
`manifest.rs`). The sandbox is read-only (`ProtectSystem=strict`, `ProtectHome=read-only`, `PrivateTmp`,
`PrivateDevices`, the kernel / cgroup / clock / hostname protections, `RestrictNamespaces`,
`NoNewPrivileges`), nice 19, no realtime. `tests/unit_file.rs` pins the flags, the sandbox, non-root and
no capability. Every box has the system bus (avahi-daemon needs dbus, `create-usb-linux.sh`).
`RUST_LOG=info`. On the OBS boxes it is a task-CPU pin (`STRIH_HOUSEKEEPING_PIN_UNITS`,
`strih-housekeeping.md`; a box it is not installed on yet reads a NOTE); on a camera box the cambox
manager's CPUAffinity drop-in places it. The binary exits directly once the server stopped (a runtime
drop would wait for a read hung on its file).

## Installing it (step 4, 15.12.2026)

- **A computer of `scripts/mediabox-install-boxes.txt` brings it itself** (issue 1791): the bundle carries the binary of the
  same CI run, whose version is the bundle's; `mediabox_status_changes` and the version on `:8893` judge it. The command below
  is for a first install, a repair and every other box.
- **One live command for every kind of box:**
  `scripts/mediabox-status-deploy.sh --plan|--apply|--verify --box NAME [--run ID | --branch main|dev | --binary PATH]`.
  The address and login are the box's dsync fleet row. The unit and the facts are HEAD's (`git archive`). The
  binary is the CI artifact `mediabox-status-linux-amd64`; a run of any other branch is refused.
- **One on-box program** (`mediabox_status_program`, `scripts/lib/mediabox-status.sh`): it compares every file,
  writes only what differs, and restarts only on a change (`RESULT-BOX: changed=none` on an unchanged box). It
  reads the root mode: `ro` = one rw window with the shared verified close. The service is stopped BEFORE the
  first write whenever systemd knows it, never by `is-active`: a replaced running binary keeps the read-only
  root open, and a crash-looping agent reads `activating`.
- `/etc/mediabox/mediabox-status.release` records the binary's sha256 and its source (run, branch, commit).
- `--apply` on a camera box (`<venue>-cams`) or an OBS box (the box's own atom) takes the rig lease and refuses
  while strih or stream records or streams; `--force-live` skips both. A display box is no rig resource.
- **Setup:** `setup-device.sh` `[mediabox-status]` writes + enables, never starts (an agent
  whose binary changes is stopped and starts at the next boot); `setup-strih.sh` 16n runs the
  live program. Both fetch AND check the binary before they install anything
  (setup-device before the rw remount, setup-strih right after its recordings rule is off) and install that file: `--mediabox-status-binary` /
  `MEDIABOX_STATUS_BINARY`, else gh + `GH_TOKEN`, else the installed, recorded binary stays. A fresh box without
  gh needs the file staged from dev1, or (an OBS box) the deploy command first.
- **Verify:** `verify-device.sh` (bf), `verify-strih.sh` 46 and `--verify` share ONE grader,
  `scripts/mediabox_status_grade.py`. It asks the BOX for every unit of every service the fact declares, never
  the agent: a unit that is not installed is a FAIL naming the service and the unit. Declaring a service in
  `scripts/mediabox-boxes/` therefore fails verify until it is installed. `dsync` and `mediabox-status` are never
  switched off (`ALWAYS_ON`): masked or not active is a FAIL. Another masked unit, a home the login may not read
  and the agent's own warnings are NOTEs; "every declared service is installed" needs every unit `loaded`.
- **A lost ssh ends nothing on the box** (1.8.35 review; `mediabox-dsync.sh` too): the on-box program ignores
  HUP/INT/TERM/PIPE and tees into `/run/mediabox-status-install.<pid>.log` (`/run/mediabox-dsync.<pid>.log`);
  a first `systemctl enable` prints a line, which used to kill it inside the rw window. The CLI's rc 255 leaves
  the stage on the box. Every new on-box program with a window needs the same two lines.
- **The Dante lease hook** `62-mediabox-dante-lease` (`scripts/mediabox-dante-lease.py`, a NetworkManager
  dispatcher script) is installed only where the strih fact says `dhcp:<net>`. It puts the one address the box
  holds in that subnet into `machine.json`. The install and the grader compare the identity WITHOUT that
  address, so a lease is neither a change nor a drift.
- **tally reads `machine.json`:** tally v0.1.1 (`strih-tally`, `cambox-tally`) reads it ONCE at its start, and the
  file wins over the unit's `--machine-*` flags. Both come from the same generator, so the name and the LAN
  address stay the same; on a DHCP Dante box the file adds the leased address. The install never restarts
  tally: it takes the file at its next start, and a changed fact or lease also only then.

## Tests

- Install: `tests/python/test_mediabox_status_install_1602.py` (the real program, gather, grader, CLI and hook on
  the issue-1407 fake box).
- Python: `tests/python/test_mediabox_manifest_1602.py` (the real facts, the parity, both generated files,
  every refusal).
- Rust: `cargo test -p mediabox-status` (a bare root `cargo test` selects only the appliance). The
  integration tests run the REAL binary on a free port with a python3 stub `systemctl` (it answers only
  `show` of system units, refuses `--user` / `-M` / `--machine`, can stall) and a recording
  `systemd-run` stub first on its PATH (`tests/common/mod.rs`), the identity file and the manifest in a
  temp dir, and a fake filesystem root (passwd, the operator's unit files, the cgroup tree). The fake box
  also has a status server that never answers and a hanging version command. The harness stops the
  agent with SIGTERM (under `cargo llvm-cov` the binary's profile is written only on a clean exit).
- CI: Lint `Clippy (mediabox-status)`, Test `Run tests (mediabox-status)`, Coverage
  `Coverage (mediabox-status)` (its own `--fail-under-lines`), Build uploads `mediabox-status-linux-amd64`;
  the on-demand mutation job runs the crate separately (its package has no `probe` / `jxs` features).

## Router entry

- The media-box machine service `mediabox-status` (issue 1602: rig-service contract v2 section 4 on `:8893`, `app: machine`, the identity file `/etc/mediabox/machine.json` + the services manifest generated from `scripts/mediabox-boxes/` + `scripts/mediabox-services/`, switches nothing, unprivileged, a user unit read from files, bounded + shared reads; `mediabox-status-deploy.sh` installs it on any box kind, verify FAILs a declared service that is not installed) → `.claude/rules/mediabox-status.md` (auto-loads on its `paths:`)
