---
paths:
  - "crates/mediabox-status/**"
  - "scripts/mediabox_manifest.py"
  - "scripts/mediabox-boxes/**"
  - "scripts/mediabox-services/**"
  - "systemd/mediabox-status.service"
  - "tests/python/test_mediabox_manifest_1602.py"
---

# The machine service `mediabox-status` + its box facts (issue 1602)

One agent per media box (camera boxes, the OBS boxes, new media boxes such as `mediabox-besiedka-snv`)
on `:8893`: the MACHINE SERVICE of dcontroller's rig-service contract v2, section 4 (contract: dcontroller
`docs/rig-service-contract.md`, posted on issue 1602 as comment 7710998959; camera-box's answer 7711038781).
It names the machine and lists every rig service the box can run, also those that are off or down.

**It switches nothing.** The owner ruled on 14.12.2026 (airuleset#1484) that each service owns its own
on/off (contract section 3: `state`, `PUT /api/state` on the service itself). An earlier cut of this lane
switched units through systemctl with an rw window; it was removed. Never add unit switching here: a
service's on/off request goes to that service's project.

## The facts and the two generated files

- `scripts/mediabox-services/<id>.env`: one file per SERVICE (the stem is its stable id): `SERVICE_APP`,
  `SERVICE_UNITS` (first = main unit), `SERVICE_SCOPE` (`system` | `user:<name>`), `SERVICE_STATUS`
  (`none` | `lan:<port><path>` | `local:<port><path>` = loopback only, no `status_url`),
  `SERVICE_VERSION` (`status` | `self` | `command:<abs> [args]` | `file:<abs> [key]`). The machine
  service's own fact says `SERVICE_APP=machine`. No fact says whether a service is on.
- `scripts/mediabox-boxes/<name>.env`: one file per BOX: `MEDIABOX_NAME` (= stem = rig name),
  `MEDIABOX_VENUE`, `MEDIABOX_LAN_IP`, `MEDIABOX_DANTE_IP` (`none` | `dhcp` | an IPv4),
  `MEDIABOX_SERVICES` (must include `mediabox-status`).
- The strih-boxes grammar (parsed, never sourced; every key required; unsafe characters refused).
- `scripts/mediabox_manifest.py --box NAME --out-dir DIR` writes `DIR/services.json` (the manifest) and
  `DIR/machine.json` (the identity of contract section 2, `{name, venue, addresses}`); setup copies both to
  `/etc/mediabox/`. `--print services|machine`, `--all-dir DIR` (`DIR/<name>/`), `--check`.
- **The Dante side is DHCP** on every box that has one (the owner's rule; `STRIH_PROGRAM_VBAN_LEG_ADDR
  dhcp:`), so `MEDIABOX_DANTE_IP=dhcp` and the identity file holds only the LAN address there. A fixed
  Dante address in the facts is written into `addresses`.
- **Parity tests** pin the new facts to the old ones: an OBS box's address / venue / hostname / Dante side =
  `scripts/strih-boxes/<box>.env`; a camera's address = `camera_resolve`, its venue = the strih whose
  `STRIH_CAMERAS` lists it; `intercom-cambox` exactly where `CAMERA_INTERCOM_MODES` says `service`; every
  `cambox-relay@` a strih names is on that camera. Changing one of those facts means changing both.
- `crates/mediabox-status/tests/manifest_from_facts.rs` runs the generator over the real facts into the
  agent's own readers (`manifest.rs`, `identity.rs`), so writer and readers cannot drift.
- `mediabox-besiedka-snv`'s address is its DHCP lease until the network gives it a fixed one.

## The API (contract v2)

- `GET /api/status`: `app: "machine"`, `version`, `run_id`, `health` + `problems`, `contract: 2`,
  `machine: {name, addresses}` ONLY from `/etc/mediabox/machine.json` (`--identity`; missing or invalid =
  health bad naming the file, `machine: null`, never a hostname), `state: "on"`, `switchable: false`,
  `services: [{id, app, status_url, active, state, health, version, units, status_error?}]`. `state` /
  `health` are the service's OWN word from its status. The manifest and identity are re-read per request.
- The machine judges only what belongs to no single service: identity + manifest readable (bad), a
  manifest written for another machine, a listed unit not installed, a unit not running while it starts at
  boot, a running service whose status is unreadable (warn). A service the box does not start (disabled /
  masked) and that is not running is listed without a problem.
- `GET /api/machines`: the bare `[{name, status_url}]` of the venue (503 `{"error"}` without a manifest).
- `PUT /api/state`: always 400 `{"error"}` (switchable: false).
- Section 1's floor: `GET /api/config` = `{}` with ETag `"machine-config-empty"`; `PUT /api/config` with
  that `If-Match` and `{}` = 200 `{}`, another or no `If-Match` = 412, any field = 400; `GET /api/schema`
  allows nothing; `GET /api/sources` = `{"errors": []}`.

## The unit

`systemd/mediabox-status.service`: root only so `systemctl --user -M <user>@ show` can read the operator's
OBS user unit (it asks the system manager for a transient bridge). Everything else is reading, so the
sandbox is read-only (`ProtectSystem=strict`, `ProtectHome=read-only`, `PrivateTmp`, `PrivateDevices`, the
kernel / cgroup / clock / hostname protections, `RestrictNamespaces`, `NoNewPrivileges`), nice 19, no
realtime. `tests/unit_file.rs` pins the flags and the sandbox.

## Tests

- Python: `tests/python/test_mediabox_manifest_1602.py` (the real facts, the parity, both generated files,
  every refusal).
- Rust: `cargo test -p mediabox-status` (a bare root `cargo test` selects only the appliance). The
  integration tests run the REAL binary on a free port with a python3 stub `systemctl` (it answers only
  `show`; anything else fails) first on its PATH (`tests/common/mod.rs`), the identity file and the
  manifest in a temp dir. The harness stops the agent with SIGTERM (under `cargo llvm-cov` the binary's
  profile is written only on a clean exit).
- CI: Lint `Clippy (mediabox-status)`, Test `Run tests (mediabox-status)`, Coverage
  `Coverage (mediabox-status)` (its own `--fail-under-lines`), Build uploads `mediabox-status-linux-amd64`;
  the on-demand mutation job runs the crate separately (its package has no `probe` / `jxs` features).

## Router entry

- The media-box machine service `mediabox-status` (issue 1602: rig-service contract v2 section 4 on `:8893`, `app: machine`, the identity file `/etc/mediabox/machine.json` + the services manifest generated from `scripts/mediabox-boxes/` + `scripts/mediabox-services/`, switches nothing) → `.claude/rules/mediabox-status.md` (auto-loads on its `paths:`)
