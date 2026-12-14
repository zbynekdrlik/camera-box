---
paths:
  - "crates/mediabox-status/**"
  - "scripts/mediabox_manifest.py"
  - "scripts/mediabox-boxes/**"
  - "scripts/mediabox-services/**"
  - "systemd/mediabox-status.service"
  - "tests/python/test_mediabox_manifest_1602.py"
---

# The media-box agent `mediabox-status` + its services facts (issue 1602)

One agent per media box (camera boxes, the OBS boxes, new media boxes such as
`mediabox-besiedka-snv`) on `:8893`, for dcontroller's Map: the box's node name, every address,
every service with its state, and a switch per service. Design: issue 1602 comment 7709138907, the
Map's four additions accepted in 7709208480.

## The facts and the manifest

- `scripts/mediabox-services/<id>.env`: one file per SERVICE (the stem is its stable id): `SERVICE_APP`,
  `SERVICE_UNITS` (first = main unit), `SERVICE_SCOPE` (`system` | `user:<name>`), `SERVICE_STATUS`
  (`none` | `lan:<port><path>` | `local:<port><path>` = loopback only, no `status_url`),
  `SERVICE_VERSION` (`status` | `self` | `command:<abs> [args]` | `file:<abs> [key]`),
  `SERVICE_SWITCHABLE` (`no` for the agent and what keeps the box reachable or in time: dsync).
- `scripts/mediabox-boxes/<name>.env`: one file per BOX: `MEDIABOX_NAME` (= stem = node name),
  `MEDIABOX_VENUE`, `MEDIABOX_LAN_IP`, `MEDIABOX_SERVICES` (must include `mediabox-status`).
- The strih-boxes grammar (parsed, never sourced; every key required; unsafe characters refused).
- `scripts/mediabox_manifest.py --box NAME --out /etc/mediabox/services.json` writes one box's manifest
  (`--all-dir DIR` every box, `--check` validate only). Its reader is `crates/mediabox-status/src/manifest.rs`;
  `crates/mediabox-status/tests/manifest_from_facts.rs` runs the generator over the real facts into it.
- **Parity tests** pin the new facts to the old ones: an OBS box's address / venue / hostname =
  `scripts/strih-boxes/<box>.env`; a camera's address = `camera_resolve`, its venue = the strih whose
  `STRIH_CAMERAS` lists it; `intercom-cambox` exactly where `CAMERA_INTERCOM_MODES` says `service`; every
  `cambox-relay@` a strih names is on that camera. Changing one of those facts means changing both.
- `mediabox-besiedka-snv`'s address is its DHCP lease until the network gives it a fixed one.

## The agent

- `GET /api/status`: `schema`, `app`, `version`, `run_id`, `health` + `problems`, `machine` (`name`,
  `venue`, `lan_address`, `addresses` from `ip -j addr` minus loopback, `services[]`: `id`, `app`,
  `version`, `state` on|off|absent|unknown, `active`, `health` = the service's OWN (`health`, else a
  `healthy` bool), `status_url`, `switchable`, `units`). A switched-off service is listed and not
  probed. An unreadable status is a problem (warn), never a crash. The manifest and token file are
  re-read on every request.
- `GET /api/machines`: the venue's boxes from the manifest.
- `PUT /api/services/{id}` `{"state":"on"|"off"}`: 401 token, 404 unknown, 422 not switchable, 400 body,
  409 another change running (never queued), 503 no usable token file; 202 + `before`/`after`/`changed`/
  `window` + the read-back `services[]`; a failed step is a 500 naming it. One `service switch` log
  line per change (caller, service, before, asked, after, result).
- **GOTCHA: `systemctl mask` refuses a unit whose file is in the manager's config dir**
  (`/etc/systemd/system/camera-box.service`, the OBS user unit in `~/.config/systemd/user`):
  `Failed to mask unit: File ... already exists.` (`--force` would REPLACE the unit file). The agent
  masks with a `/dev/null` link in the CONTROL dir (`/etc/systemd/system.control/<unit>`,
  `~<user>/.config/systemd/user.control/<unit>`): systemd reads it as masked, the unit file is untouched,
  but `systemctl unmask` does NOT remove it. Switch on through the agent, or remove the link +
  `daemon-reload`. Verified on dev1's systemd 255 (user scope).
- **Read-only root = the ro-window doctrine** (`ro-window.md`): off = `stop` BEFORE the window, inside it
  only `disable --no-reload` + the mask link (on: link removed, `unmask --no-reload`, `enable --no-reload`),
  the close = `sync -f /`, `mount -o remount,ro /`, `findmnt` read back (only `ro` passes, no retry),
  `daemon-reload`, and `start` only after a verified close. A failed close starts nothing and is a loud
  500. An already-settled request opens no window.
- **The unit keeps the HOST mount namespace**: no ProtectSystem / ProtectHome / PrivateTmp / ReadWritePaths
  (each gives the service its own mount namespace, where the remount + `findmnt` act on the service's
  view of `/`). `tests/unit_file.rs` bans them.

## Tests

- Python: `tests/python/test_mediabox_manifest_1602.py` (the real facts, the parity, every refusal).
- Rust: `cargo test -p mediabox-status` (a bare root `cargo test` selects only the appliance). The
  integration tests run the REAL binary on a free port with python3 stubs (`systemctl`, `mount`,
  `findmnt`, `sync`, `ip`, `getent`) first on its PATH, sharing one fake box (`tests/common/mod.rs`): the
  stub `mount` makes the fake `rootfs/` read-only while the root reads `ro`, so a mask written outside
  the window fails; a mask is loaded (`LoadState=masked`, a start refused) only after `daemon-reload`.
- CI: Lint `Clippy (mediabox-status)`, Test `Run tests (mediabox-status)`, Build uploads
  `mediabox-status-linux-amd64`; the on-demand mutation job runs the crate separately (its package has no
  `probe` / `jxs` features).

## Router entry

- The media-box agent `mediabox-status` (issue 1602: `:8893` status + machines + the per-service switch, the services facts in `scripts/mediabox-services/` + `scripts/mediabox-boxes/`, the manifest generator, the control-dir mask, the ro window, the host mount namespace) → `.claude/rules/mediabox-status.md` (auto-loads on its `paths:`)
