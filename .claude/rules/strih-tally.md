---
paths:
  - "scripts/tally-release.pin"
  - "scripts/lib/tally-release.sh"
  - "scripts/lib/tally-firmware.sh"
  - "scripts/lib/strih-tally.sh"
  - "scripts/lib/cambox-tally.sh"
  - "scripts/cambox-tally-deploy.sh"
  - "scripts/tally-creds-exec.sh"
  - "scripts/tally-set-id.sh"
  - "tests/tally_pin_1599.rs"
  - "tests/python/tally_release_fake_1599.py"
  - "tests/python/test_strih_tally_*"
  - "tests/python/test_cambox_tally_*"
  - "tests/python/test_tally_*"
---

# The tally lights are a pinned release of zbynekdrlik/tally (issue 1599)

Owner, 14.12.2026: the project `tally` (zbynekdrlik/tally) develops the camera tally lights: the ESP
firmware (ESP8266 ring + ESP32-S3 matrix), `strih_tally.py` + `strih_tally_decision.py` (the :9240 relay,
the obs-websocket client, the OTA), `cambox_tally.py` (the light on a cambox USB), `tally-set-id-of.py`,
their units, tests, protocol and rules. camera-box (mediabox) installs a PINNED release on the boxes and
keeps only the install side. A change of the lights, the service or the protocol is a ticket on
zbynekdrlik/tally; camera-box moves the pin. The issues of the lights live there (the old 1578 / 1587).

## The pin and the release

`scripts/tally-release.pin`: `TALLY_RELEASE_TAG`, `TALLY_RELEASE_COMMIT`, the sha256 of the two tarballs
and of the three images, `TALLY_FIRMWARE_VERSION`.

| Asset | Holds | camera-box installs |
|---|---|---|
| `tally-firmware-<tag>.tar.gz` | `tally-firmware/`: the 3 images, `FIRMWARE_VERSION`, `flasher/` (+ `flasher/esp32s3/`) | `/usr/local/lib/camera-box/tally/` on every strih + cambox |
| `tally-firmware.bin`, `-esp32s3.bin`, `-esp32s3-ota.bin` | the same images on their own | pinned one by one: the tarball's images must carry them, verify reads the installed ones against them |
| `tally-service-<tag>.tar.gz` | `scripts/{strih_tally,strih_tally_decision,cambox_tally}.py`, `scripts/tally-set-id-of.py`, `systemd/{strih-tally.service.in,strih-tally-mdns.service,cambox-tally.service}` | strih: the two strih files + both units; cambox: `cambox_tally.py` as `/usr/local/sbin/cambox-tally` + its unit |
| `SHA256SUMS` | every asset above | the fetch proves each asset against it AND the pin |

- **`scripts/lib/tally-release.sh`:** `tally_release_fetch` by the exact tag into
  `<tree>/tally-release/<tag>/` (git-ignored); an asset already there that matches the pin needs no
  network. `tally_release_firmware ROOT DEST` also proves every extracted image against its pinned sha256
  and `FIRMWARE_VERSION` against the pin; `tally_release_service ROOT DEST` requires every
  `TALLY_SERVICE_FILES` entry. No fallback, ever: no CI artifact, no `TALLY_FIRMWARE_DIR`, no file of this
  tree. Seams: `TALLY_RELEASE_PIN_FILE`, `TALLY_RELEASE_URL` (tests: file://), `TALLY_RELEASE_CACHE`.
- **Extraction goes to the caller's temp dir**, never into the cache: a root setup-strih in the operator's
  staged tree leaves nothing root-owned there but the proved tarball. `_tally_extract` lists the tarball
  first and refuses, before unpacking, any entry that is not a plain file or a directory (a symlink, a
  hard link) or whose path is absolute or climbs out with `..`; tar's own error reaches stderr.
- **Who fetches:** the strih deploy on dev1 (`tally_release_ensure "$w/repo"`, so the box needs no
  network); setup-strih from a checkout; setup-device on the cambox (curl, the repo is public);
  `cambox-tally-deploy.sh`, verify-device (be) and `tally-set-id.sh` on dev1.

## Install + grade

- **strih role only** (`obs_box_step_applies 16f`, `scripts/lib/obs-box-role.sh`; never stream-pp).
- **setup-strih step 16f** (`strih_tally_install`): apt `python3-websockets python3-websocket
  avahi-utils` only when missing, an import preflight of `websockets.asyncio`, the release's two python
  files into `/usr/local/lib/camera-box` (flat, 0644), the unit from the release's template with its ONE
  `User=@USER@` line filled with the operator, the mDNS unit, and camera-box's own
  `/etc/default/strih-tally` (`STRIH_TALLY_IP` = the box fact `STRIH_IP`); each written only when it
  differs (`strih_session_apps_put`). Then daemon-reload after a write, `try-restart` of a unit whose
  files changed, `enable --now` of a unit not yet enabled, else `start`. NOT enable-only: tally is
  production function with no TEST/EVENT dependency. A release that cannot be read fails the step before
  any write. Then the firmware (`strih_tally_firmware_install`): the conf ALWAYS, then the pinned firmware
  dir; a firmware fetch failure is a WARNING (the lights work, they are only not updated).
- **verify-strih item 42** (`strih_tally_grade_report`, 6 rows): `(tally-units)` enabled + active + the
  installed files byte-equal to the pinned release's (`release-unreadable` when it cannot be read);
  `(tally-port)` /state answers with `obs_connected=true` and a mapped camera input; `(tally-mdns)`
  `atemrpi.local` resolves to this box's STRIH_IP only; `(tally-firmware)` the installed version + every
  image's sha256 = the pin's, the manifest of the whole firmware dir (`FWMANIFEST`, `TALLY_FW_MANIFEST_PIPE`:
  the flashers by bytes, nothing missing or extra) = the pinned dir's (`tally_fw_want`'s 6th field, which
  needs the release: the deploy stages it, else it is fetched once), the conf root 0600;
  `(tally-lights)` no duplicate id;
  `(tally-obs)` the service's program scene = OBS's own `GetCurrentProgramScene`.
- **setup-device [tally-usb]** (`cambox_tally_install "$HERE/.."` + `cambox_tally_firmware_install
  "$HERE/.."`): the release's helper + unit, enable-only (the reboot starts it), the conf always, the
  firmware a WARNING on a fetch failure. **verify-device (be)**: `/usr/local/sbin/cambox-tally` and
  `/etc/systemd/system/cambox-tally.service` sha256 = the release's (`cambox_tally_want_sha` prints both;
  `SHA` + `UNITSHA` lines), enabled + active, the firmware graded like item 42 (`tally_fw_want` +
  `tally_fw_verdict`); an unreadable pin is a FAIL by name. The release is read only after the box
  answered over ssh (an unreachable box never fetches it).
- **`scripts/cambox-tally-deploy.sh --plan|--apply --box camN`**: one LIVE cambox. It takes the
  COMMITTED pin (`git show HEAD:scripts/tally-release.pin`; a working-tree pin that differs is named in a
  NOTE and does not deploy, a checkout without a committed pin is refused): an uncommitted pin edit by
  another session in the shared dev1 checkout never reaches a camera. It stages the
  release's helper + unit + firmware over one tar, stops the service, ONE rw window
  (`cambox_tally_live_program`), the verified ro close, start after it; the secrets travel in the stdin
  program text. No rig lease (only cambox-tally restarts). The read-back is the (be) grade.
- **The live program embeds `tally_fw_src_ok` / `tally_fw_install` by `declare -f`**: it also needs
  `declare -p TALLY_FW_IMAGES`, or the box gets no image (`tally_fw_src_ok` refuses an unset list).
- **setup-strih.sh and verify-strih.sh are at their 1000-line budget:** step 16f / item 42 stay one gate +
  one lib call each.

## Secrets

- `/etc/camera-box/tally-wifi.conf` (root 0600, `tally_fw_conf_write`, values from the env only, never
  argv) is read by both units through `LoadCredential=tally-wifi:` (the file always exists: a missing
  source fails the unit). The strih needs only `OTA=`; a cambox all three.
- On dev1 the values come from the vault through `scripts/tally-creds-exec.sh` (the OTA password is
  derived from the WiFi password, so it is no extra secret):
  `airuleset.py secret exec --file ~/.secrets/rig-wifi-ssid --env TS -- airuleset.py secret exec --file
  ~/.secrets/rig-wifi-password --env TP -- scripts/tally-creds-exec.sh scripts/cambox-tally-deploy.sh
  --apply --box cam3`; setup-strih takes it as `sudo --preserve-env=CAMBOX_TALLY_WIFI_OTA ./scripts/setup-strih.sh ...`.
- **A light stores ONE WiFi:** change the cambox `tally-wifi.conf` AT or AFTER the AP switch, never
  before (before, every USB light takes the new password and loses its WiFi fallback). A changed conf
  reaches the lights only after `cambox-tally` restarts (the deploy restarts it).

## Operating

- **Deploy order after a pin bump:** the camboxes together with the strih (`fleet-relay-upgrade.md`): an
  older cambox helper may read a newer light's VERSION as no answer and recovery-flash it.
- **Move a WiFi light to another camera by its letter:** `scripts/tally-set-id.sh [--strih <box>]
  <letter> <n>` (default strih-snv) runs the pinned release's `tally-set-id-of.py` from a temp dir with
  `--host` = the fleet table's address of that strih (the tool requires it), as `python3 -P`: the tool
  imports websocket-client, which lives only in dev1's user site (`-I` hides it). A light its cambox
  drives over USB keeps the cambox's number.
- **A second device answering `atemrpi.local` on the venue LAN breaks old lights** (they may dial it):
  `(tally-mdns)` names the other address; the old WsTally host must stay off, or be renamed. Newer
  firmware dials `tally.lan` = the venue's strih on both routers.
- **The lights are NOT under the event freeze** (owner 12.12.2026): fix them live during a service. A
  broken light plugged into a cambox is recovered from the image already on the cambox; only a NEW pin
  must reach strih + camboxes. Reaching an away rig is remoteos's job (zbynekdrlik/remoteos-mcp#170);
  dev1's `~/.ssh/config` ProxyJump through companion-snv's tailscale address is camera-box's interim
  for its own headless ssh. Over mobile data keep transfers small (a pin's assets, never video).
- Check live: `curl -s http://<strih>:9240/state` while switching scenes; `journalctl -u strih-tally -n
  50`; `sudo ./scripts/verify-strih.sh --box <box>` (item 42: six PASS rows);
  `scripts/verify-device.sh CAMn` (be).

## Bumping the pin

1. `scripts/tally-release.pin`: the tag, its commit, the five sha256 from the release's `SHA256SUMS`
   (recompute them from the downloaded assets too: they must agree), `TALLY_FIRMWARE_VERSION` from the
   firmware tarball's `FIRMWARE_VERSION`.
2. `cargo test --test tally_pin_1599` reads the release's `SHA256SUMS`, the tag's commit
   (`git ls-remote`) and `tally/esp/FIRMWARE_VERSION` at that commit over HTTPS: it fails until the pin
   holds. It also unpacks the pinned service tarball and checks the units and scripts still read the paths
   camera-box installs to (the helper path, `<prefix>/strih_tally.py`, the credential file, one
   `User=@USER@`, the default file + `STRIH_TALLY_IP`, both firmware-dir defaults = `TALLY_FW_DIR`). A commit touching the pin needs `# airuleset:secret-ok <public sha256 pins of a public tally
   release>` on `git add` / `git commit`.
3. Read the release notes: a new service file, a changed unit name or a changed tool argument is a
   camera-box change too (`TALLY_SERVICE_FILES`, the install, the grade).

## Tests (pytest, no network)

`tests/python/tally_release_fake_1599.py` serves a whole release from file:// (`fake_release_env`):
`test_tally_release_1599.py` (the fetch, the proofs, no fallback, `tally-set-id.sh`),
`test_tally_moved_1599.py` (the moved code stays out, no CI firmware job, the strih deploy stages the
release), `test_tally_firmware_lib_1578.py`, `test_strih_tally_install_1417.py`,
`test_cambox_tally_firmware_install_1578.py`, `test_cambox_tally_deploy_1578.py` (the live program on the
issue-1407 fake ro box), `test_tally_creds_exec_1578.py`, `test_tally_libs_source_only_1578.py`.

## Router entry (moved from CLAUDE.md, issue 1552)

- Tally lights = a pinned release of `zbynekdrlik/tally` (issue 1599: `scripts/tally-release.pin` + `scripts/lib/tally-release.sh`, the firmware + strih-tally + cambox-tally installed only from it, proved by sha256 against the pin and the release's SHA256SUMS, no fallback; setup-strih step 16f + verify-strih item 42 on the strih role, setup-device [tally-usb] + verify-device (be) on a cambox, `scripts/cambox-tally-deploy.sh` for a live cambox, `scripts/tally-creds-exec.sh` for the WiFi/OTA credentials, `scripts/tally-set-id.sh` to move a WiFi light; code, protocol and releases live in that repo) → `.claude/rules/strih-tally.md` (auto-loads on its `paths:`)
