---
paths:
  - "scripts/intercom-release.pin"
  - "scripts/lib/strih-intercom-release.sh"
  - "scripts/lib/strih-intercom-hub-unit.sh"
  - "scripts/lib/strih-interkom-public.sh"
  - "tests/fixtures/intercom_pinned/**"
  - "tests/intercom_pin_1487.rs"
---

# The intercom is a pinned release (issue 1487, airuleset#1280)

The intercom lives in `zbynekdrlik/intercom`: the hub, its unit, the routing TOMLs, the PWA, the
converter, their tests and their rules (`strih-intercom*.md`). camera-box pins a release, installs it on
the boxes and keeps the glue: `strih-intercom-hub-unit.sh`, `strih-interkom-public.sh`,
`strih-janus-remove.sh` (issue 1487: v1.9.43 removed Janus, step 14 takes it off a box), the interkom nginx conf. A hub or routing change goes to the intercom project.

- **One pin:** `scripts/intercom-release.pin` (tag + tarball sha256). Root `Cargo.toml`'s `intercom-vban`
  git tag must equal it (`tests/intercom_pin_1487.rs`).
- **A second pin, the 2.x hub beside vswitcher:** `scripts/intercom-vswitcher-release.pin`. It has TWO sums, the hub's and
  `INTERCOM_PHONE_SHA256`; move both. The hub of the first pin runs only while OBS cuts.
- **The bundle** `intercom-hub-linux-amd64.tar.gz` carries the binary, the unit, the four TOMLs and (since v1.9.26) the strih role's tray `intercom-tray`, an OPTIONAL member (`STRIH_INTERCOM_OPTIONAL_FILES`: placed when present, never required by the hub install; installed by step 16d, `.claude/rules/strih-session-apps.md` issue 1542).
  `--check-config` makes TOML and binary a pair, so step 13 installs all three from one directory,
  `<tree>/intercom-release/<tag>/` (git-ignored).
- **`strih_intercom_release_ensure`:** by the exact tag only; the sha256 must equal the pin AND the
  release's `.sha256`; the binary's `--version` must equal the tag. No fallback, ever: a stale hub is
  issue 1467's silent FOH. A tarball already in the tree needs no network.
- **Who fetches:** the strih deploy on dev1, into its staged tree (the box needs no network for it); else
  setup-strih from a checkout, before step 12 (the purge decision reads the routing file).
- **Another installed version:** replaced by rename (a running hub stays on its old inode), the old one
  kept as `intercom-hub.pre-<version>`. A running hub is
  try-restarted by setup-strih right after step 16i only when its install changed (issue 1485, 4.11.2026:
  v1.9.13 installed, the old process kept running): the fingerprint of binary, unit, drop-ins and TOMLs
  against the record of what the running invocation was started on, else the one from before step 12
  (`strih_intercom_hub_restart_if_changed`), then the crash-loop probe;
  unchanged = never touched, stopped = the 13-hub-live start. The strih deploy's read-back FAILs a running
  hub (`/api/version` on the box) that is not the pin's version on a strih-role box.
- **verify item 16:** the running hub (else `<bin>.version`) against the pin, a difference = a NOTE with
  the reinstall line. Plus the capability row (ROZHODNUTÉ 6628785864, 4.11.2026: the hub's dstack device
  follows Dante PTP in process on UDP 319): once the pin's `INTERCOM_RELEASE_DSTACK_VERSION` >= v0.6.23 the
  unit must grant EXACTLY `AmbientCapabilities=CAP_NET_BIND_SERVICE` + `CapabilityBoundingSet=CAP_NET_BIND_SERVICE`
  and the binary no file capability (the intercom project, 4.11.2026: its release 1.9.12's unit, once the
  pin moves to it); missing or any other capability FAILs, below the
  threshold a NOTE. No camera-box drop-in may set either key or `SecureBits=` (an empty one resets the list and
  takes 319 away; pinned by `tests/python/test_strih_dante_ptp_1485.py`). Plus `(intercom-dante) media clock`
  (`scripts/lib/strih-dante-ptp.sh`, `.claude/rules/strih-dante-input.md`). The dsync service stays the only
  writer of the system clock (`audio-clock-map.md`).
- **`StateDirectory=intercom-hub`** in the released unit: `/var/lib/intercom-hub/dlink.toml` keeps what Dante
  Controller sets. The drop-in's `DynamicUser=no` + `User=` make it owned by the operator.

## The hub's site.toml (issue 1579, intercom#69)

Hub >= v1.9.50 answers every `PUT /api/config` with 403 unless `/etc/intercom-hub/site.toml` names the
controllers allowed to write it: `[control] controllers = ["<dcontroller's server>"]` = the venue companion
PC, the box fact `STRIH_COMPANION_HOST` (strih-snv 10.77.9.205, strih-pp 10.77.8.205). The file is kept out
of the public intercom repo, so setup-strih step 13 writes it (`strih_intercom_hub_site_install`, 0644,
compare-then-rewrite) and verify item 16's `(hub-site)` row FAILs a missing or different file. It is a
`*.toml` beside the routing file, so the install fingerprint restarts a running hub when it changes.

## Bumping the pin

1. `scripts/intercom-release.pin`: the tag and the new tarball's sha256, and `INTERCOM_RELEASE_DSTACK_VERSION`
   = the dstack the tag's Cargo.lock locks (issue 1485: dtray's `--print` NOTE/FAIL threshold reads it,
   `scripts/lib/dtray.sh`); `Cargo.toml` tag; `cargo update -p intercom-vban`.
2. Copy the four TOMLs and the unit into `tests/fixtures/intercom_pinned/`.
3. `cargo test --test intercom_pin_1487`: it reads cargo's git checkout of the tag and fails until the
   copy, the TURN credential contract and the Dante ports all hold at the tag (since v1.9.68 the hub has no
   HDMI audio leg and no copy of the drm-output audio match rule; the strih-pp vestibule plays through
   dstack's dlisten, verify item 9's `(vestibule)` row, intercom#85). A routing change moves the golden's `intercom-toml` sha:
   update `tests/fixtures/strih_box_1361/strih-snv.golden` IN THE SAME COMMIT and run
   `cargo test --test strih_box_facts_1361` (the v1.9.43 pin commit missed it, issue 1487; both strih
   TOMLs' shas are also in `tests/python/test_intercom_tray_1542.py`).
4. Python tests that grade camera-box logic against a routing file read that pinned copy.
5. Installing a hub-only bump on a RUNNING strih (issue 1566, v1.9.55/v1.9.56, 11.12.2026): a full
   `deploy-genlock-fleet.sh` / setup-strih run stops OBS, so a hub release whose routing files did not
   change goes on alone. Stage `scripts/` from the pushed commit in a fresh dir on the box and run, as
   root, a script that sources `scripts/lib/strih-intercom-release.sh`, then `strih_intercom_release_ensure`
   (the verified bundle), `<bundle>/intercom-hub --check-config --config /etc/intercom-hub/intercom.toml`,
   `strih_intercom_hub_binary_install /usr/local/bin/intercom-hub <bundle> <tree>`, `systemctl restart
   intercom-hub` and read `:8790/api/version` back. The intercom tray is NOT part of this; it waits for
   the next setup-strih run. Keep the rig lease 5 min after the hub restart: the restart costs the strih
   program a couple of lagged render frames, and the next E2E's stream-output preflight grades the LAST
   300 s (`scope=box_only covered=300s`), so a lease released at once let restreamer's run 48851697088
   (11.12.2026) fail on `render lagged 2 frames` from the 19:51:45 v1.9.57 restart.

## The cambox intercom service is a SEPARATE pin (issue 1566)

The camboxes' `intercom-cambox` service has its own pin, `scripts/cambox-intercom-release.pin`
(`intercom-cambox-linux-amd64.tar.gz`, v1.9.60 since camera-box 1.8.37), separate from this hub pin. Moving one
never moves the other; its staging, deploy and verify are in `cambox-intercom-service.md`.

## Router entry (moved from CLAUDE.md, issue 1552)

- The intercom = a pinned release of `zbynekdrlik/intercom` (issue 1487: `scripts/intercom-release.pin` + the cargo git tag, the verified bundle in `<tree>/intercom-release/<tag>/`, no fallback, verify item 16 against the pin, the bump steps; hub internals + their rules live in that repo; the cambox `camN` wire contract stays byte-identical) → `.claude/rules/intercom-pinned-release.md` (auto-loads on its `paths:`)
