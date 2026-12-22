---
paths:
  - "scripts/setup-device.sh"
  - "scripts/create-usb-linux.sh"
  - "scripts/verify-device.sh"
  - "scripts/build-image.sh"
  - "scripts/lib/grub-fast-boot.sh"
  - "scripts/lib/rig-timezone.sh"
  - "tests/python/test_rig_timezone_1415.py"
  - "scripts/lib/ro-root.sh"
  - "scripts/lib/cambox-ro-units.sh"
  - "scripts/cambox-ro-units-apply.sh"
  - "tests/python/test_cambox_ro_units_1394.py"
  - "tests/setup_device_pure_functions.rs"
  - "tests/verify_device_pure_functions.rs"
---

# `setup-device.sh` / `verify-device.sh` — companion-script conventions (#863)

## The header comment list and `usage()`'s Checks block can DISAGREE — grep BOTH, trust neither alone (issue 1213)

The "document in three places" rule below assumes all three sites stay in lock-step, but they can
drift: `(x)` ffmpeg and `(x2)` mpv are documented in the top-of-file header "Checks (all must
pass)" comment list, but were NEVER added to `usage()`'s own heredoc Checks: doc block (found while
adding `(af)`, issue 1213) — `usage()` jumps straight from `(o)` to `(q)` with no `(x)`/`(x2)`
line. Two consequences: (1) `usage()`'s doc block ALONE is not proof a check does or doesn't exist
— always cross-check the header comment list AND grep the live-flow exec section directly before
concluding a letter is free or a check is missing; (2) when you find a gap like this while adding
your OWN new check, backfilling the missing older entry is optional polish, not required scope —
note it (as this entry does) rather than silently expanding your diff to fix unrelated drift.

## A provisioning fix is done only when the FLEET read-back passes (issue 1394)

A closed ticket whose fix is provisioning (`setup-device.sh`, `create-usb-linux.sh`, a cambox lib a
provisioner writes through) stays INCOMPLETE until every live cambox of BOTH venues carries it. On
30.9.2026 three closed P0/P1 fixes (issue 1309's persistent journal + ssh self-heal, issue 1311's
off-box logging, the issue-899 defect 2) were missing on cam5-cam7, and verify-device FAILed 5 of 7
boxes: setup-device had them, the fleet never got them.
- **The read-back:** `scripts/verify-fleet.sh` (SNV, `CAMERA_ACTIVE_SET` at the camera_resolve
  addresses) AND `scripts/verify-fleet.sh --venue pp` (the Poprad cameras at their 10.76.9.x venue
  address through companion-pp; verify-device.sh gets it in `VERIFY_DEVICE_IP`). Both must read
  `FLEET CONVERGED`; an offline box is SKIPPED, not passed.
- **Record the per-box result on the ticket** (PASS / FAIL with the failing check letters / SKIPPED)
  before it closes. A box that needs a physical step (a reflash for a partition, an UEFI entry) is
  listed per box as that step, never folded into a PASS.
- **Getting a live box there:** the in-place apply programs (`cambox-ro-units-apply.sh`,
  `cambox_zram_apply_program`, `cambox_hk_apply_program`, `ndi-discovery.sh --cambox-apply`) or a
  setup-device re-run, never a remote reboot (enable-only parts take effect at the next physical one).

## A cambox cable moved to its other NIC = re-run the live apply (15.11.2026, cam3)

dsync's unit pins `--interface <NIC>` (issue 1439) and waits for THAT NIC forever ("never another NIC"). cam3
came back from a reboot with its cable on enp3s0 instead of enp1s0: dsync ran on NTP only, its clock 228 s off,
and the release E2E's `[0/8]` clock gate refused (`NTP STALE` + `PTP DEGRADED`). Restarting dsync does NOT fix
it. The fix is `scripts/cambox-ro-units-apply.sh --apply --box <camN>` (it resolves the cabled NIC on the box and
rewrites the unit inside the ro window); the cold lock takes ~95 s, longer after a big NTP step, so its 150 s
read-back can FAIL while dsync is still acquiring -- read `/status` again (PROD / ptp / the rig GM).

## PP cameras from dev1: no ssh route on some days

`scripts/bkshading-deploy-relay.sh --host 10.77.9.6x` (and the 10.76.9.x companion-pp path) can have no route from
dev1 or strih-pp while the box still answers on its `linux-pp-camN` MCP. The fallback is the same pinned bytes
over MCP: download the release asset on the box, `sha256sum -c` against the pin, swap + env inside a
`ro_window_close_cmds` window (issue 1529, pp-cam6 15.11.2026).

## `setup-device.sh` never starts/restarts services live — it only writes files + `enable`s

Every STEP that touches a systemd unit (vcapture.service at STEP 7, cam2-painter.service at
STEP 3b, dsync.service, etc.) writes the unit/drop-in file and runs `systemctl daemon-reload`
+ `systemctl enable <unit>` — it never calls `systemctl start`/`restart`. The whole provisioning
run defers taking effect to the box's NEXT REBOOT (STEP 19's own summary literally tells the
operator to `reboot` at the end). **When adding a new provisioning STEP that installs a service,
follow this convention** — do not add a live `start`/`restart` call "to see it working sooner";
`scripts/verify-device.sh` is the dedicated POST-REBOOT acceptance gate and is where a fresh
install's liveness is actually proven (see its own header: "the fourth and final phase").

## Adding a NEW acceptance check to `verify-device.sh`? Insert it BEFORE check `(q)`, never after

`(q) .bak cruft drift` is the intentionally-LAST check before the `ALL CLEAR`/`VERIFY FAILED`
summary — `tests/verify_device_pure_functions.rs::check_q_is_wired_into_the_live_flow_as_a_
warning_never_a_fail` locates `(q)`'s implementation block via `rfind` and asserts it **runs to
end-of-file** (its own comment: "(q) is the LAST check before the summary, so the block runs to
end-of-file"). A new check appended AFTER `(q)` gets silently folded into that test's slice and
trips the "must never call `fail()`" assertion even though the new check legitimately calls
`fail()`. **Fix: always insert a new check block immediately BEFORE the `# (q) .bak cruft drift`
comment**, not after it — `(q)` must remain the true last check. Document the new check in
THREE places (all three exist for every existing letter): the top-of-file header comment's
"Checks (all must pass)" list, the `usage()` function's own `Checks:` doc block, and the
executable check itself.

## `cam2-painter.service` + camera-box display ownership (#863)

cam2 is the ONE fixed painter box (permanently excluded from `camera_strih_route()`). Its
`vcapture.service` carries a PERMANENT `vcapture.service.d/cam2-no-display.conf`
(`Environment=CAMERA_BOX_NO_DISPLAY=1`) so camera-box's own `--display` thread (a plain
`/dev/fb0` writer) never contests the framebuffer/DRM master with `cam2-painter.service` (a KMS
page-flip presenter, `presenter=auto` per `.claude/rules/presenter-drm-selection.md`). Both
services can be `active` simultaneously with zero conflict as long as this drop-in is present —
confirmed live (`fuser /dev/dri/cardN` held ONLY by `frame-probe`, camera-box still emitting
NDI). If you ever see BOTH trying to paint cam2's monitor, check this drop-in is still installed
before assuming a genuine regression in either binary.

## Two commented-out prose lines that legitimately compose to a false test failure

If a comment you add near an existing `systemctl ... cam2-painter` call ALSO contains the
literal words "systemctl" and "cam2-painter" (even split across an English sentence, e.g. "the
PERMANENT cam2-painter.service ... systemctl start cam2-painter"), it trips
`tests/harness_cam2_painter_coordination.rs`'s `cam2_painter_stop_and_start_are_best_effort_
guarded` — that test scans EVERY line of `recording-e2e.sh` containing both substrings and
demands a `|| true`/`2>/dev/null` guard, comments included. Reword so the two literal substrings
never land on the same line (e.g. "...came back active + painting after cleanup() restarts it
below..." instead of quoting the actual command in the same sentence).

## Adding a new `vcapture.service.d` drop-in + its `verify-device.sh` acceptance check (#1087)

To bake a NEW env drop-in into provisioning AND prove it takes effect, follow the (e) genlock pattern
(historical worked example: the retired (z) publish-30p check, `CAMERA_BOX_PUBLISH_30P=1`, removed with
the 30p stream by issue 1342; the live drop-in + check pair is `genlock.conf` + `(e)`. Issue 1342's
`ndi-discovery.conf` drop-in was taken OFF the camboxes again by issue 1389 -- a cambox is an mDNS-only
NDI receiver -- and its `(an)` check now grades that absence: a lib verdict over ONE gathered ssh block
instead of a journal marker):

- **`setup-device.sh` write**: put the `cat > .../<name>.conf` heredoc INSIDE STEP 7, right beside the
  `genlock.conf` write — it shares STEP 7's existing `mkdir` + `daemon-reload` + `enable camera-box`,
  keeping every `vcapture.service.d` drop-in write co-located. Do NOT add a separate late step: a step
  after STEP 18 writes to a read-only root (STEP 18 flips root ro) and fails. Use `<< 'EOF'` (quoted) for
  a literal env drop-in and confirm byte-faithfulness by hashing the live fleet file
  (`sha256sum` on a box) against the heredoc body.
- **Drop-in-value parser** (pure, sourced + unit-tested): mirror `genlock_dropin_fps` EXACTLY —
  `printf '%s\n' "$1" | grep -oE 'ENV_VAR=[0-9]+' | tail -1 | cut -d= -f2 || true`. The trailing `|| true`
  is mandatory (the #458 footgun: a no-match `grep|tail|cut` fails under `pipefail` even though
  `tail`/`cut` succeed on empty input, and a bare `X="$(parser ...)"` caller must never abort).
- **"Feature actually running" facet**: don't stop at the drop-in file — prove the feature is LIVE by
  reusing the `CB_JOURNAL` already gathered in check (c) (the InvocationID-scoped last-300-lines read)
  and grepping it for the feature's own recurring journal marker. Use `grep -cE 'markerA|markerB' || true`
  (a COUNT; caller tests `!= "0"`) — **NEVER `grep -q`**: `-q` closes the pipe on first match, which can
  SIGPIPE the upstream `printf` and, under `pipefail`, return non-zero even on a real match. `grep -c`
  reads all input (no early close), so it is SIGPIPE-safe.
- **Exec block**: insert it BEFORE the `# (q) .bak cruft drift` block (the (q)-last rule above), follow
  the (e) shape (`rc=0; X="$(ssh_box "cat ...")" || rc=$?`), and FAIL on EVERY non-success path (missing
  / wrong-value drop-in, unreadable journal, drop-in-present-but-not-publishing — e.g. an old binary that
  predates the feature). Document the new letter in all THREE places (header Checks list, `usage()` Checks
  block, executable block).
- The next free check letter is whatever the header/usage/exec sequence has NOT used (they are NOT strictly
  alphabetical in file order); grep the three lists rather than assume. A letter cited only in a
  `setup-device.sh` comment ("verified by verify-device.sh's (N) check") is not proof the check exists —
  confirm against `verify-device.sh` itself. Once the single letters (a)-(z) are exhausted, the scheme is
  TWO-CHAR: (aa) was the #782 interkom check, (ab) the #1066 remoteos-mcp check, and so on.

## Mirroring an imag `setup-imag.sh` provisioning STEP into `setup-device.sh` (#1066)

`setup-imag.sh` and `setup-device.sh` provision the SAME agents on different box classes, so a step
added to one is often wanted on the other (#1066 mirrored setup-imag.sh's remoteos-mcp step 23 —
issue 858 — into setup-device.sh). Two adaptations are NOT optional copy-paste:

- **Use a lettered sub-step, not a renumber.** setup-imag.sh uses numbered `step N` + a bumped
  `TOTAL_STEPS`; setup-device.sh's numbered backbone (STEP 1..19) is anchored by
  `tests/setup_device_pure_functions.rs` / `setup_device_provisioner_hardening.rs` (`STEP 18:
  Configure read-only`, the `[19/` summary, restore_root_mode-after-STEP-18). Add the mirror as a
  lettered sub-step in the STEP 3b idiom (`# STEP Nb: …` + a `[Nb]` banner, NO `/${TOTAL_STEPS}`,
  TOTAL_STEPS unchanged) so nothing renumbers. Place it in the rw window — after its natural
  predecessor and BEFORE STEP 18's ro-root flip (an installer that writes /usr+/etc fails on a ro
  root).
- **Prefer ONE shared lib over a mirrored copy.** Since issue 1361 the remoteos-mcp step is a single
  call on every box camera-box installs it on (`remoteos_mcp_install "$(remoteos_mcp_headless_user)"
  headless enable-only` here -- the existing unit's account, else SUDO_USER on a fresh box, else root --
  `... desktop restart` in setup-imag, all from `scripts/lib/remoteos-mcp.sh`; setup-strih stopped
  installing it in issue 1479 -- remoteos-mcp owns the agent on the OBS boxes -- and only reads it with
  `remoteos_mcp_owned_verdict`); the POLICY argument carries the box-class difference below instead of
  two drifting step bodies.
- **Gate on `is-enabled`, not imag's `is-active`.** setup-device.sh is enable-only / defer-to-reboot
  (never live-start); assert the durable reboot-survival property with a LITERAL
  `is-enabled == enabled` compare (`--quiet`'s exit code passes for a `static` unit with no
  `[Install]`). Prove the LIVE runtime state (`is-active` + a listening port) in the paired
  verify-device.sh `(ab)`-style check, which runs post-reboot — that is where a cam-box install's
  liveness belongs (see its own header: "the fourth and final phase").

## A WARN-using check inserted before (q) trips the (aa)-hard-gate test, which slices [aa..q] (#899)

The `(q)`-last invariant above keeps `(q)` physically last, but a SECOND slice-based test also
spans multiple checks: `tests/verify_device_pure_functions.rs::check_aa_fails_on_each_drift_facet`
sliced the (aa) block as `&live_flow[aa..q]` — from the `# (aa)` marker all the way to the `# (q)`
marker — then asserted `!aa_block.contains("warn \"")` (the (aa) interkom check must FAIL, never
merely warn, on a drift). That slice silently folds in EVERY check between (aa) and (q). It stayed
green only because the intervening checks ((ab) remoteos) used `fail`/`ok` exclusively — so the
FIRST check inserted between (aa) and (q) that legitimately uses `warn "` (the #899 `(ac)`
realtime-isolation drift check, which is WARN-only by design) tripped the assertion. **Fix: scope
that slice to the (aa) block ALONE** — end it at the NEXT check boundary
(`live_flow[aa..].find("\n# (ab) ")`), not at `(q)`. This is the same over-slice class as the
`(q)`-last rule, but for a different test whose window happens to span from (aa) to (q). When
adding ANY new check that can `warn` (a report-only / informational check) before `(q)`, grep the
test file for slices bounded by `# (q)` / `.bak cruft drift` and confirm your new WARN lines don't
fall inside a `!...contains("warn \"")` window; narrow the offending slice to its own check block.

## "Before (q)" is not enough: pytest EXECUTES two slices of verify-device.sh (issue 1242)

`tests/python/test_bkshading_relay_gaps_808.py` runs the `(ao)..(an)` slice, and
`tests/python/test_ndi_discovery_1342.py` runs the `(an)..(q)` slice, each sourcing ONLY its own lib
under `set -euo pipefail` with stubbed `ok`/`fail`/`ssh_box`. Both also assert `'warn "' not in` their
block. A new check inserted anywhere between `(ao)` and `(q)` therefore breaks them: its lib function
is undefined in their harness, and a `warn` trips the assertion. Insert a new check earlier (the
issue-1242 `(ap)` sits right after `(ae)`), and grep `tests/python` for `find("\n# (` slices before
picking the spot. `(aq)` (#1394, GRUB fast boot) now sits after `(am)`, before `(ao)`. `(ar)` (#1394,
the read-only-root unit set) sits after `(ak)`, before `(al)`. Also keep a new check out of
`(aq)..(ao)`: `tests/python/test_grub_fast_boot_1394.py` executes that slice, and out of `(ar)..(al)`:
`tests/python/test_cambox_ro_units_1394.py` executes that one. `(as)` (issue 1415, the rig time zone)
therefore sits after `(ak)`, BEFORE `(ar)`. `(at)` (issue 1428, the zram swap) sits after `(ak)`,
before `(as)` (`test_rig_timezone_1415.py` EXECUTES `(as)..(ar)`). `(au)` (issue 1367, the housekeeping
cpus) sits after `(ak)`, before `(at)` (`test_cambox_zram_1428.py` takes `(at)..(as)` as its block).
`(av)` (issue 1446, display GPU driven) sits after `(ak)`, before `(au)`
(`tests/python/test_display_gpu_1446.py` executes the `(av)..(au)` block). `(aw)` (issue 1446, the
fleet kernel line) sits after `(ak)`, before `(av)` (`tests/python/test_kernel_line_1446.py`
executes `(aw)` up to the next `\n# (` marker, and `(ak)`'s own pytest slice still ends at the next
marker, now `(aw)`). `(ax)` (issue 1431, which strih the cambox follows: `strih.lan` resolved on the
box must be a strih-role fact file's STRIH_IP, `scripts/lib/strih-follow.sh`) sits after `(ak)`, before
`(aw)` (`tests/python/test_strih_follow_1431.py` executes `(ax)` up to the next `\n# (` marker, so no
comment line inside a check block may START with a check marker). `(ay)` (issue 1387, the JPEG XS
link target, `scripts/lib/cambox-jxs-target.sh`) sits after `(ak)`, before `(ax)`
(`tests/python/test_cambox_jxs_target_1387.py` executes `(ay)` up to the next `\n# (` marker). `(az)`
(issue 1387, the cameraman preview capped at 1080p: `video=1920x1080@60` on the running cmdline, fb0 at
most 1920x1080) sits after `(ak)`, before `(ay)` (`tests/python/test_cambox_preview_cap_1387.py`
executes `(az)` up to the next marker). `(ba)` (issue 1439, dsync's PTP NIC: `/status` configured AND
joined == the LAN NIC, the unit's ExecStart carrying `--interface <NIC>`, `scripts/lib/cambox-dsync-unit.sh`)
sits after `(ak)`, before `(az)` (`tests/python/test_cambox_dsync_interface_1439.py` executes `(ba)` up to
the next marker, so its comment lines never START with `# (`: a parenthesised aside cut the first
draft's slice). `(bb)` (issue 1452, the camera's USB-C link file + networkd + no route/DNS on an enx*
link, `scripts/lib/bkshading-camera-link.sh`) sits after `(ak)`, before `(ba)`
(`tests/python/test_shading_rest_1452.py` executes `(bb)` up to the next marker). `(bc)` (issue 1566,
the declared intercom mode, `scripts/lib/cambox-intercom.sh`) sits after `(ak)`, before `(bb)`
(`tests/python/test_cambox_intercom_1566.py` executes `(bc)` up to the next marker); the next free
letter is `(bd)`.

## Every cambox flow sets the rig time zone through ONE lib, never timedatectl (issue 1415)

`scripts/lib/rig-timezone.sh` declares `RIG_TIMEZONE` (Europe/Bratislava). setup-device.sh STEP 1
(inside the rw window `ensure_root_writable` opens before it; tzdata installed when the zoneinfo file
is missing) and create-usb-linux.sh (tzdata in the chroot install, then `rig_timezone_apply
"$MOUNT_ROOT"` host-side right after the chroot run) write the `/etc/localtime` symlink +
`/etc/timezone`. verify-device `(as)` reads `readlink /etc/localtime` over ssh and FAILs any other zone.
Never `timedatectl set-timezone` on a cambox: systemd-timedated keeps its own mount namespace from a
read-only boot, so it fails with "Read-only file system" even inside a correct rw window, and
`timedatectl show -p Timezone` then reports the new zone while the link still points at UTC (live
12.10.2026). The OBS boxes get the same lib through the baseline item `obs_box_timezone`
(`.claude/rules/obs-box-baseline.md`). build-image.sh (the ro-root+overlay image) does not set it: a
box built from it is provisioned by setup-device.sh, whose STEP 1 does.
- There is no in-place apply tool for a live cambox: every live cambox was put on the zone by hand on
  12.10.2026 (supervisor, inside a verified rw window), and every future one gets it from setup-device
  STEP 1. A live box `(as)` FAILs: write the link inside a window closed with `ro_window_close_cmds`
  (`.claude/rules/ro-window.md`) or re-run setup-device.sh. A running process keeps the zone it
  loaded until it restarts.

## Two-char check-letter scheme is now at (ac) (#899)

The single letters (a)-(z) are exhausted; the two-char scheme continues (aa) interkom (#782),
(ab) remoteos-mcp (#1066), **(ac) realtime-isolation drift (#899, WARN-only)**. Grep the header /
usage / exec lists for the next free two-char letter (they are NOT in file order) rather than
assume — a letter cited only in a `setup-device.sh` comment is not proof the check exists.

## The netplan LAN stanza must match the NIC by NAME (`enp*`), never `driver: "*"` (#1155)

Both netplan writers — `setup-device.sh` STEP 2 (static IP) and `create-usb-linux.sh`'s chroot
base image (DHCP) — write `/etc/netplan/01-netcfg.yaml`. The LAN stanza is pinned to
`match: name: "enp*"` (the PCI NIC), **never** `match: driver: "*"`.

**Why (live incident 2026-08-20, cam1):** netplan's `driver: "*"` glob claims EVERY driver-backed
link. When a camera is plugged into a cam box over USB (the bkshading architecture, issue 808), it
enumerates as a USB CDC-NCM ethernet device (`enx<MAC>`, driver `cdc_ncm`) and matched the same
stanza — so it inherited the box's static IP `10.77.9.61/23` **plus a duplicate default route**.
dantesync's PTP multicast join (224.0.1.129) then bound the camera link instead of the real NIC
`enp3s0`, and the box went PTP-deaf for ~5 h: free-running crystal, `[NTP] Stepped +12ms` every
~4 min, every clock gate FAIL, and every E2E verdict after the plug-in carried clock-caused CAM1
gaps that are NOT content regressions. The whole dantesync 1.8.50/1.8.51 canary chain was misread
as a servo regression before the duplicate-IP link was found. **The bkshading lane plugs a camera
into EVERY cam box over USB, so this trap fires on each box the moment the camera is connected.**

- **The discriminator:** PCI/onboard NICs enumerate as `enp*` (`enp3s0` on the current fleet); USB
  CDC-NCM camera links enumerate as `enx<MAC>`. `match: name: "enp*"` includes the former and
  structurally excludes the latter. netplan `match: name:` takes a SINGLE shell glob (no
  `enp*`-OR-`eno*` in one stanza), so the tight `enp*` glob is the correct minimal pin for this
  all-PCI-NIC fleet. A future box whose onboard NIC enumerates as `eno*` would need the pin
  widened — but that is not the current fleet, and widening on speculation is wrong.
- **Do NOT rename the stanza** (`all-ethernet`) or change anything else in the block — only the
  `match:` key. This is the exact minimal edit the owner applied by hand to cam1 (backup at
  `/root/netplan-backup-01-netcfg.yaml.bak`).
- **`verify-device.sh` guards it (check `(ad)`):** FAILs if the installed netplan still matches the
  driver wildcard (`netplan_driver_wildcard_count`), or if two interfaces carry the box IP
  (`interfaces_sharing_ip` over `ip -br addr` — the live proof the trap has not fired). Both pure
  fns are `run_sourced`-tested; the static-anchor test
  `both_netplan_writers_pin_lan_stanza_to_enp_never_driver_wildcard` pins both writers.
- **The dedicated camera-link stanza** (its own subnet / link-local, no default route) belongs to
  the bkshading lane (issue 808), not the LAN pin — it is complementary, not a substitute for the
  pin above.

## `setup-device.sh` re-run on an already-booted box: TWO separate root-writable defects, both live (#1289)

Re-provisioning cam5/cam6/cam7 (they rejoined `CAMERA_ACTIVE_SET` after being retired, so they
never got the newer STEPs `setup-device.sh` grew in the meantime) exposed the SAME "root must be
writable BEFORE the first mutating action" class twice in one run, at two different layers:

1. **The rw-remount CALL ran too late.** `ensure_root_writable()` (issue 599) is defined near the
   top of the file but was CALLED right before STEP 15 — the point issue 599 cared about
   (apt-get/dpkg/systemctl). It never accounted for STEP 1 through STEP 14 (hostname, netplan, the
   binary install, NDI/ALSA/config/systemd/GRUB/sysctl writes) ALSO writing under `/etc`/`/usr`
   BEFORE that point. On a first-provisioning run root is naturally rw so this never showed; on an
   in-place re-run against an already-booted **read-only** appliance, STEP 1's hostname write (no
   `|| true` guard) is the FIRST filesystem write in the whole script and aborted with `Read-only
   file system` before ANY remount logic ran. **Fix: move the bare call to right after the confirm
   prompt, before the pre-flight curl-install block — i.e. before the first write of any kind.**
   `restore_root_mode()` stays exactly where it was (after STEP 18).

2. **A `curl -o` download can straight-up truncate a RUNNING binary in place.** Once (1) was fixed
   and root stayed writable for the whole run, the SAME re-run died again at STEP 17:
   `curl -fsSL "$DANTESYNC_URL" -o /usr/local/bin/dsync` while `dsync.service` was ACTIVE
   and had that exact path open — the kernel refuses to open a currently-EXECUTING file for write
   (`ETXTBSY`), so curl failed and `fail()` aborted, even though the release URL itself answered
   200. The IDENTICAL shape existed in STEP 3's camera-box URL branch and STEP 3b's frame-probe URL
   branch (cam2-only) — only the LOCAL-path / CI-artifact branches were already safe, because they
   use `install -m 0755 src dest`: `install`'s default behavior replaces the destination via a NEW
   inode (unlink-then-create), which is safe over a running executable (the OLD inode stays open
   under the still-running process until it exits), unlike `curl -o`'s truncate-in-place onto the
   SAME inode. **Fix: download to a `mktemp` temp file, verify it non-empty (`[ -s "$tmp" ]`), then
   `install -m 0755 "$tmp" dest`, `rm -f "$tmp"` — never `curl ... -o /usr/local/bin/<name>`
   anywhere in this script.** STEP 17 additionally SKIPS the download entirely when
   `/usr/local/bin/dsync --version` already reports the release URL's own tag (parsed from the
   URL path, `.../releases/download/vX.Y.Z/...`, via `grep -oE '/v[0-9]+\.[0-9]+\.[0-9]+/' | tr -d
   '/v'`) — an idempotent re-run then never touches the live binary/service at all, per
   `.claude/rules/dantesync-version-reading.md`'s `dsync --version`-answers-everywhere finding.

**The general lesson for ANY future STEP that installs/replaces an executable this script (or
`setup-imag.sh`) might be re-run against on an already-provisioned box: `install -m 0755 src dest`
after downloading to a temp file, never a direct `curl -o`/`wget -O` onto the live path.** A
first-provisioning run can't tell you this is wrong (root is rw, nothing is running yet) — only a
genuine in-place re-run against a live box exercises it, which is exactly why both of these sat
latent since #599 (defect 1) and since the binary was first curl-installed (defect 2) until cam5/
cam6/cam7's actual re-provisioning surfaced them, one after the other, in the SAME live run
(2026-09-03 11:52–11:56Z).

**The SAME defect existed in `setup-imag.sh`'s own dantesync install — ported the identical fix,
plus one edge case unique to that script (#1289 follow-up).** `setup-imag.sh` had the exact same
`curl -fsSL "$DANTESYNC_URL" -o /usr/local/bin/dsync` shape, AND its cam1-fallback `scp -O`
branch wrote straight onto the live path too (a `curl`-family sibling: `scp -O` also truncates its
destination in place). Fixed identically (temp file + `install -m 0755`, both branches). **The
edge case:** `setup-imag.sh`'s pre-existing gate was `if [ ! -x /usr/local/bin/dsync ]` — a
DELIBERATELY lenient "already there, don't even try the network" skip, because imag sits on a
notebook with other network interfaces and "a re-provision cannot fail solely because GitHub is
unreachable from imag's network" (the file's own pre-existing comment). A naive port of
setup-device.sh's version-compare skip (`-n TARGET_VERSION && CURRENT = TARGET`) REGRESSED this:
when the release URL fetch fails, `TARGET_VERSION` comes back empty, so the compare is false and
the script falls into download-or-fallback-or-fail even for a box with a perfectly good dantesync
already running — either an unwanted scp copy over the live binary, or a hard fail if `CAM_PW`
happens to be unset. **Fix: `[ -x dantesync ] && { [ -z TARGET_VERSION ] || [ CURRENT = TARGET ]
}`** — keep what's there whenever the target could not be determined (restores the old lenient
behavior) OR when it's known to already match (the new version-aware behavior); only reinstall
when the binary is missing or the version is KNOWN to differ. **The general lesson: when porting a
fix from one script to a "similar" sibling, diff the GATING CONDITION too, not just the unsafe
write — a stricter script's fail-loud-on-unreachable premise (setup-device.sh's `[ -n
"$DANTESYNC_URL" ] || fail ...`, unconditional) does not automatically hold in a sibling that was
deliberately written to tolerate the same failure differently.**

## Rewriting a provisioning line that OTHER tests in the SAME file anchor on: run the WHOLE file + the old-vs-new literal sweep over EVERY test reading the script (#1289 CI round 2)

The #1289 STEP 17 rewrite retired the literal `curl ... -o /usr/local/bin/dsync`. The lane
added its own tests (all green) into `tests/setup_device_provisioner_hardening.rs` —
but TWO pre-existing tests in that SAME file (#591 / #597 "purge runs before the dantesync
install") anchored the install action on exactly that retired literal via
`first_noncomment_idx(&body, "-o /usr/local/bin/dsync").expect(...)`, so CI went red on a
file the lane had just edited, and nextest's fail-fast left 791 tests un-run behind the two
failures (the entire `setup_imag_guards.rs` binary among them). The occurrence-count anchor
discipline CLAUDE.md prescribes for `recording-e2e.sh`/`rig-mode.sh` applies to
`setup-device.sh`/`setup-imag.sh` IDENTICALLY — ~45 test files read them. Two cheap nets,
both required after ANY edit that rewrites (not merely appends to) a provisioning line:

1. **Run every test FILE you touched, whole, not just your new tests** (`cargo test --test <file>`).
2. **Old-vs-new literal-count sweep across EVERY test file that names the script** — extract each
   `"..."`/`r#"..."#` literal from every `tests/*.rs` matching `setup-(device|imag)\.sh`, count it
   in `git show <pre-edit-sha>:scripts/<script>` vs the working tree, and read every `1->0` hit:
   a POSITIVE anchor (`.expect`/`assert!(on_noncomment_line(...))`) that went to 0 is a
   guaranteed CI red; a NEGATIVE one (`assert!(!body.contains(...))`) going to 0 is the intended
   effect. (The #1289 sweep showed exactly two positive `1->0` hits — the two CI failures — and
   nothing else.) Re-anchor on the NEW install-action line (`install -m 0755 "$_<name>_dl_tmp"
   /usr/local/bin/<name>`), never on the download itself, which is now a temp path.

## The appliance has NO runtime-writable persistent location — persisting state needs a dedicated `nofail` partition (#1309)

Load-bearing fact for anything that must SURVIVE a reboot/power-cycle: the cam box is a READ-ONLY
root ext4 (STEP 18 fstab `/ ext4 ro`), `/var/log` + `/var/tmp` + `/var/cache` + `/var/spool` + `/tmp`
are all volatile **tmpfs**, and `/var/lib` (where the #369 grow-root marker lives) is on the `ro`
root — readable but NOT writable at runtime. `/root/.itmp` is writable only during PROVISIONING (the
rw window before STEP 18 flips root ro), never at runtime. vcapture.service itself only gets
`ReadWritePaths=/dev /sys /run` (all volatile). create-usb-linux.sh partitions ONLY EFI + root (root
took `100%` of the disk pre-#1309). So a journal / any state that must outlive a power-cycle CANNOT
live on the existing layout — it needs a **dedicated writable partition**.

The #1309 persistent-journal pattern (reusable for any future persistent-state need):
- **create-usb-linux.sh** carves the partition from the disk TAIL: root `mkpart "root" ext4 513MiB
  -513MiB` (leave 512MiB) + `mkpart "<label>" ext4 -513MiB 100%` + `mkfs.ext4 -L <label>`. Root is
  now NOT the last partition, so the #369 auto-grow-root service's growpart correctly REFUSES to
  expand it (its documented fault-tolerant "root not last → non-fatal skip" path) — no auto-grow
  conflict, no code change to grow-root needed.
- **The mount MUST be `nofail`** (`LABEL=<label> /mount ext4 rw,nofail,noatime,nosuid,nodev 0 2`) —
  a box WITHOUT the partition (an old box not yet reflashed) then still boots and the consumer falls
  back gracefully (for the journal: `Storage=persistent` writes to the `/var/log` tmpfs = volatile
  but harmless). `nofail` is what makes a partition/fstab change SAFE to ship without rig testing.
- **setup-device.sh** mounts it conditionally (`$(if blkid -L "<label>" …; then <fstab-line>; else
  echo "# reflash needed"; fi)` inside the STEP 18 fstab heredoc) — an already-flashed box gets the
  mount, an un-reflashed box gets a harmless comment, never an unmountable entry.
- **verify-device.sh** HARD-FAILs a still-volatile box (fstype tmpfs, not the real ext4) with a
  "reflash via create-usb-linux.sh" hint — the acceptance gate for a properly-provisioned box.
- **The fleet only gets it via a USB REFLASH** (create-usb), not a plain setup-device.sh re-run —
  because setup-device.sh cannot repartition a live disk non-destructively. That is the accepted
  reach model (cam1 was re-provisioned-from-scratch after the wedge anyway).

## A pure `scripts/lib/*.sh` whose logic must RUN on a box with no repo libs: generate a self-contained on-box script that EMBEDS the pure fns via `declare -f` (#1309)

The appliance has no checkout of this repo, so an on-box script (a systemd-timer target, a
self-heal) cannot `source` a `scripts/lib/*.sh` at runtime. Two ways the repo already handles this:
`camera_box_free_capture_device_script_content` PRINTS the whole script body from a function; #1309's
`mgmt_liveness_selfcheck_script` does the SAME but keeps ONE source of truth for the PURE logic by
**embedding the tested functions verbatim via `declare -f`** — `mgmt_liveness_selfcheck_script` cats
a header (constants) + `declare -f mgmt_liveness_banner_ok mgmt_liveness_decide
mgmt_liveness_snapshot_cmds` + a `<<'BODY'` I/O/state/action main that CALLS those embedded
functions. The pure fns are unit-tested (sourced-bash driver / a `run_sourced` Rust
harness); the on-box script embeds the EXACT tested definitions, so there is no drifting inlined
copy and no lib dependency on the box. setup-device.sh writes it enable-only (write files +
`daemon-reload` + `enable <timer>`, never a live `start`, in the rw window before STEP 18); a
verify-device check proves it post-reboot. Test the generated script's SHAPE (embeds the fn
names, has the key action lines) AND that it is valid bash (`bash -n` on the captured output).

## A NEW provisioned systemd unit that uses `StateDirectory=` (or writes under `/var/lib`) FAILS on the read-only root — only `/var/log|tmp|cache|spool` are tmpfs (#1311 review F2)

The cambox is a read-only-root appliance: STEP 18's fstab mounts ONLY `/var/log`, `/var/tmp`,
`/var/cache`, `/var/spool` (+ `/tmp`) as tmpfs; everything else — including `/var/lib` — is on the
`ro` root. So ANY unit you provision that needs a writable state path fails at every start on the
box even though it works on a normal box:

- A `StateDirectory=<name>` directive makes systemd `mkdir /var/lib/<name>` at each start → fails
  `ReadOnlyFileSystem` on the ro root, failing the whole unit. When you enable a stock upstream unit
  (or write your own) that carries one, either DROP it (empty `StateDirectory=` in a drop-in resets
  the list) and point the app's state at a `/run` (tmpfs) path instead, or bake a tmpfs mount for
  that path into STEP 18's fstab. `systemd-journal-upload` hit exactly this — the stock noble unit
  carries `StateDirectory=systemd/journal-upload`, cleared in `remote_log_journal_upload_dropin_content`
  with the cursor redirected to `/run` via `RuntimeDirectory` + `--save-state` (scripts/lib/remote-logging.sh).
  State that must SURVIVE A REBOOT (a service's on/off) goes through `scripts/lib/cambox-state.sh` (issue 1602):
  `cambox_state_write FSROOT <service>` in the rw window + `Wants=`/`After=cambox-state.service` in the
  service's drop-in, and its `StateDirectory=<service>` works as shipped, also under `DynamicUser=yes`.
  The unit binds a directory of the `cambox-journal` partition over `/var/lib/private`; without that
  partition it mounts a tmpfs, so no service stays down because of the journal's disk. Users: cambox-tally,
  intercom-cambox. The link `/var/lib/<service>` is made once at install time: systemd cannot make it on the
  ro root (exit 238).
- The same applies to any `--save-state`/cursor/pidfile/cache path a provisioned daemon writes: a
  default under `/var/lib` (or any non-tmpfs dir) is unwritable. Redirect it to `/run` (fine for
  runtime-only state — the box's whole point is that it may die) or add a tmpfs mount.

verify-device's acceptance check for such a unit should assert the redirect is in place (a
`--save-state=/run/...` / a cleared `StateDirectory=`), not just that the unit is enabled — an
enabled-but-start-failing unit is a silent hole (a check that gates only `is-enabled`, not the
ro-root-safe config, would pass a box whose service can never actually run).

## Five defects the M.2 migration hit (issue 1311) -- the rules they leave behind

- **A backtick inside an UNQUOTED heredoc runs as a command.** STEP 18's `cat > /etc/fstab <<
  FSTABEOF` must stay unquoted (it expands `ROOT_UUID` and two `$(...)`), so any backtick in its
  comment text is escaped as `` \` ``. verify-device.sh's `usage()` had the same bug and ran
  `v4l2-ctl --version` on `--help`. `tests/provisioning_defects_1311.rs` scans every unquoted heredoc
  in setup-device / verify-device / create-usb for an unescaped backtick.
- **Never trust `efibootmgr -c` without reading the entry back.** Both create-usb and STEP 17d call
  the ONE shared `efi_cam_box_ensure` in `scripts/lib/efi-boot-entry.sh`. It requires an `HD(...)`
  path (no `VenHw(`, loader `BOOTX64.EFI`) on the ESP PARTUUID that leads `BootOrder`, and repairs
  the entry. An unreadable `efibootmgr -v` FAILs with no write (never "no entry, create blind").
  create-usb exits on failure; STEP 17d only RECORDS it (`EFI_ENTRY_PROBLEM`) and STEP 19 refuses
  "Setup Complete" -- a fail before STEP 18 would leave a fresh box with no read-only fstab. This
  is stricter than before on purpose: a missing `efibootmgr` or an underivable root disk now also
  refuses "Setup Complete" (it used to be a yellow note). verify-device `(al)` grades the same path
  via `efi_entry_verdict <dump> <partuuid>` and FAILs when the `/boot/efi` PARTUUID is unreadable. Test it
  against the fake-NVRAM `efibootmgr` stub in that test file (`EFI_BOOTMGR_BIN`), never a real box.
- **`setup-device.sh --yes|-y`** is the non-interactive contract (`confirm_setup`). Do not pipe a `y`.
- **Every ssh in verify-device.sh, verify-fleet.sh and verify-imag.sh passes
  `-o UserKnownHostsFile=/dev/null`.** Otherwise a reflashed box's new host key reads as `ssh rc=255`.
- **Clock sanity runs before the first apt/curl.** Forward-only, from the Ubuntu archive `Date`
  header (curl, or bash `/dev/tcp` because the base image has no curl). Its pure functions and seams
  live above the source guard, so tests override the fetch, the clock read and the clock set.

## The bkshading relay is part of every cambox install (issue 808, 25.9.2026)

- `setup-device.sh` `[bkshading-relay]` (rw window, before STEP 18) installs the relay through the ONE
  lib `scripts/lib/bkshading-relay-provision.sh`. The enable-state follows `--rig-mode` (default
  `test`: the source box + cam2 installed DISABLED). The binary is the pinned shading release;
  a box that cannot reach it needs `--relay-binary <path|url>` (the pinned bytes); without one the step RECORDS `RELAY_PROBLEM` and STEP 19 refuses
  Setup Complete. Full detail: `.claude/rules/bkshading.md`.
- `verify-device.sh` `(ao)` grades it. **Never add a check between `(an)` and `(q)`:**
  `tests/python/test_ndi_discovery_1342.py` slices the `(an)` block up to `(q)` and EXECUTES it
  with only the ndi-discovery lib sourced, so any new block there runs inside that test and fails
  it (`command not found` / an unbound variable). The order is `(am)`, then `(aq)` (#1394), then
  `(ao)`, then `(an)`.

## A cambox boots straight to Linux: no GRUB menu and no countdown, in ANY image (#1394)

Owner ruling issuecomment-5913502328: cam6 sat in the GRUB menu with a 30 s countdown during a
reflash. The three settings (`GRUB_TIMEOUT=0`, `GRUB_TIMEOUT_STYLE=hidden`,
`GRUB_RECORDFAIL_TIMEOUT=0`) live in ONE lib, `scripts/lib/grub-fast-boot.sh`. Never retype them in
a script.

- **The recordfail timeout is the one that bites.** Ubuntu's `/etc/grub.d/00_header` renders
  `set timeout=${GRUB_RECORDFAIL_TIMEOUT:-30}` in the `if [ "${recordfail}" = 1 ]` branch. Every
  menuentry calls `recordfail`, which saves the flag into grubenv on every boot. Only
  `grub-common.service` clears it (`grub-editenv ... unset recordfail`), and every cambox image MASKS
  that unit. So every boot after the first takes that branch; no cut boot is needed. A
  `GRUB_TIMEOUT=0` alone never helps there. The branch sets only the timeout, and timeout 0 boots the
  default at once.
- **An empty value is not 0.** `set timeout=` (GRUB_TIMEOUT unset with a style) makes GRUB wait
  forever. The verdict shows it as `<empty>` and FAILs it, and grades every recordfail branch (two
  of them with `GRUB_BUTTON_CMOS_ADDRESS`) against the recordfail timeout.
- **Every image builder applies the lib to its `/etc/default/grub` before `update-grub`:**
  - `create-usb-linux.sh` copies the lib into the chroot (like `install-grub-efi.sh`), sources it
    and runs `grub_fast_boot_apply`. Its chroot verification grades the generated grub.cfg with
    `grub_fast_boot_cfg_verdict`, and a slow cfg fails the build.
  - `build-image.sh` does the same host-side, `error` on a slow cfg.
  - setup-device STEP 10 calls `grub_fast_boot_apply /etc/default/grub`.
  - The lib follows the issue-448 entries in `check_required_files` (issue 1446 appended
    `rt-kernel-plan.sh`, `ro-window.sh`, `ro-root.sh` after it): the issue-448 behavioural test
    builds a fixture with only `install-grub-efi.sh` present and expects the error to name
    `camera-box-grow-root.sh` first, so a new sibling always goes at the END of the list. A lib the
    chroot sources that itself lazy-sources siblings from `${BASH_SOURCE[0]%/*}` needs those
    siblings copied next to it in `/tmp` too (`rt-kernel-plan.sh` -> `ro-window.sh` -> `ro-root.sh`);
    `test_the_copied_libs_alone_source_in_a_chroot_tmp_and_name_the_line` proves the copies alone
    source under `set -e`.
- **`grub_fast_boot_apply` is set-or-append.** Every active `KEY=` line (leading blanks / `export`
  allowed, comments never) is rewritten, and a missing key is appended. An already-correct file is
  not written at all (same bytes, same mtime), and a rewrite keeps the inode and mode.
- **verify-device `(aq)` grades the GENERATED `/boot/grub/grub.cfg`, never `/etc/default/grub`.** A
  box whose `update-grub` never ran after an edit would lie. It FAILs if:
  - the recordfail branch is missing or not 0;
  - any other `set timeout=` is not 0 (this also catches the `recordfail_broken` EFI block);
  - any `set timeout_style=` is not `hidden`;
  - the cfg is empty or unreadable.
- **Fixtures** (`tests/fixtures/grub_fast_boot_1394/`): cam1's live cfg, and the timeout blocks
  Ubuntu's own `make_timeout` renders. Render a new shape by extracting `make_timeout` from dev1's
  `/etc/grub.d/00_header` and calling it with `verbose=` and `quick_boot=1` set. Never hand-type a
  grub.cfg shape.

## STEP 18's root line and tmpfs lines come from `scripts/lib/ro-root.sh` (issue 808)

The read-only canon lives ONCE in `scripts/lib/ro-root.sh`. STEP 18 calls `ro_root_root_line`
and `ro_root_tmpfs_line <path>` per line inside its own heredoc. The EFI line (from `fstab.bak`) and
the issue-1309 journal-partition line, which sits BETWEEN `/var/log` and `/var/tmp`, stay in STEP 18.
- **The written cambox fstab must stay byte-identical.** `tests/python/test_ro_root_808.py` lifts the
  heredoc, runs it with the lib, and compares it with `tests/fixtures/ro_root_fstab_808/`. A change to
  a tmpfs line goes into the LIB; regenerate the golden
  only for an intended change.
- **The lib must not use grep/awk/sed**: the issue-1311 heredoc test runs STEP 18 with `grep`
  stubbed out, and its harness sources the lib first.
- `root_mount_is_readonly` stays DEFINED in `setup-device.sh` (a Rust test pins the definition
  there) but calls the lib's `ro_root_mount_mode`. `verify-device.sh` keeps its own copy, because
  pytests EXECUTE slices of it without sourcing libs; the parity test pins that copy to the lib.

### The units a read-only root breaks: logrotate state, apt timers, netconsole retry (issue 1394)

Live 8.10.2026 every cambox read `systemctl is-system-running` = `degraded` with four failed units.
A unit that writes `/var/lib` fails on the read-only root at EVERY start (the `StateDirectory=`
section above), and a box that reads `degraded` hides real failures.
- **logrotate** keeps `/var/lib/logrotate/status` on the root: every 15-min pass (the issue-679 timer)
  failed exit 3, so `/var/log` was not rotated at all. The fix is the ro-root canon's drop-in
  (`ro_root_logrotate_dropin_service` = the base, `ro_root_logrotate_dropin_content` = the cambox file
  `logrotate.service.d/zz-camera-box-ro-root.conf`, `--state /run/logrotate.status`). setup-device
  writes it in the issue-679 block right after STEP 18's fstab, before that block's daemon-reload.
- **apt-daily(-upgrade)** exit 2 on every pass (`/var/lib/apt`), and a package upgrade re-enables a
  timer that is only DISABLED. STEP 15 MASKS the units of `ro_root_masked_apt_units` (also dpkg-db-backup and, since issue 1602,
  motd-news: a daemon-reload started it inside an open rw window and kept the root writable; fail-loud,
  after a best-effort `disable --now`). `apt-get` itself never goes through them, so STEP 16's
  installs are unaffected (and STEP 15 runs before STEP 16 anyway). No cambox provisioner types the
  four names: setup-device, build-image.sh (the overlay image), verify-device and the live apply read
  the one list (`test_no_cambox_provisioner_types_an_apt_unit_name`). The SBC does not use it yet.
- **cambox-netconsole** (issue 1311) was a oneshot with no `Restart=`, so one missed arm at boot kept
  it failed until the next boot (cam1 from 4.10.). It now has `Restart=on-failure` + `RestartSec=30`
  backing off to 10 min + `StartLimitIntervalSec=0` (`.claude/rules/cambox-remote-logging.md`).
- **verify-device `(ar)`** grades all of it through `scripts/lib/cambox-ro-units.sh`: the drop-in
  byte-for-byte AND loaded (`DropInPaths` names it), logrotate's last `Result` = success, each apt
  unit `masked` + `inactive` (a masked timer still running would elapse into its masked service and
  fail), the netconsole unit byte-identical with `Restart=on-failure` loaded. `(ak)` names a failed
  netconsole with its `Result`.
- **An already-provisioned box is brought up to date WITHOUT a setup-device re-run** by
  `scripts/cambox-ro-units-apply.sh --plan|--apply --box <name>` (or `--active` for
  `CAMERA_ACTIVE_SET`). The remote program writes inside ONE verified ro window
  (`.claude/rules/ro-window.md`, the sites table), the apt units stopped before it; then
  daemon-reload, reset-failed, one logrotate run, the netconsole restart, and an
  `is-system-running` = running read-back. A box without the issue-1311 unit gets a NOTE and no new unit (that box needs its
  setup-device re-run); the CLI's RESULT names it.
  - **Issue 1394 (the log sink):** the CLI resolves every box's venue strih sink
    (`remote_log_sink_ip`) before any box, and the same window re-points the issue-1311 logging files
    (`.claude/rules/cambox-remote-logging.md`); `--venue pp` dials the Poprad boxes at 10.76.9.x.
  - **It is a root write on a cambox, so `--apply` TAKES the rig lease for its whole run** (repo
    `camera-box-ro-units-apply`, a per-run id, released on EXIT/INT/TERM; a live foreign holder
    refuses the run before any box, a stale one is reclaimed). One box can take minutes (the
    netconsole arm waits for dev1), so a lease only READ once per run let an E2E start in between
    (review rounds 2-3, reproduced). Before EVERY box it also refuses (exit 1) while the rig is held
    otherwise (`rig_held_reason [stale] [own_run_id]` in `scripts/lib/rig-heartbeat.sh`: a fresh
    issue-281 heartbeat -- rig-mode.sh TEST takes no lease -- or a live lease that is not ours) or
    strih/stream record or stream (`stray_session_check_assert`, the shared rig-busy guard, run in a
    subshell so its `exit 1` returns to the CLI). A refusal mid-run stops before that box (never
    `continue`), and the RESULT names the boxes already done (`RESULT: in place on:`) and every
    untouched one. `--force-live` skips the lease and the guard loudly (supervisor-only). `--plan`
    runs no guard. A box named twice is applied once.
  - **The lease declares the rolling 15-min look-ahead, never the whole run** (review round 4,
    reproduced): `rig-busy-gate.sh` fails FAST (exit 44) on a holder whose `expected_release_at`
    lies past its 1800 s wait budget, so a "+60 min" declaration turned every full-path E2E that
    started during an apply red instead of making it wait. The per-box `rig_lease_refresh_if_mine`
    keeps rolling it. The run's lease id is set BEFORE the acquire, so a TERM while the holder is
    written still releases it. Holder notes for the :8890 consumers: `.claude/rules/rig-lease-http.md`.
  - **The RESULT tells two failures apart:** a box whose files landed but a step outside the rw
    window failed (the apt stop before it, the netconsole arm or a failed unit after it; named by its
    first `FAIL: [issue 1394]` line) and a box where the unit set did not land. A netconsole that cannot arm FAILS the box although
    `is-system-running` then reads running: a `Restart=on-failure` oneshot in auto-restart is
    `activating`, not `failed`.
  - **A failed unit is fixed by the apply, never by a setup-device re-run**: setup-device never runs
    `reset-failed`, and a cambox is never rebooted remotely. The `(ar)` hints say so.
  - **Tests point every rig input into tmp_path** (`RIG_LEASE_DIR`, `CAMERA_BOX_RIG_HEARTBEAT`,
    `CAMBOX_RO_UNITS_OBS_PHASE2_DIR` with a fake `obs_phase2.py`): on dev1 the real lease, heartbeat
    and OBS are live, on the CI runner there is no rig network.

### The image builders write through the same lib (issue 1400)

No script under `scripts/` except `ro-root.sh` may type an fstab-shaped tmpfs line for `/tmp`,
`/var/log`, `/var/tmp`, `/var/cache` or `/var/spool` (`tests/python/test_image_builder_fstab_1400.py`
scans every file, comment lines exempt; it also catches a whole fstab in ONE string literal after a
`\n` escape, `\t` separators, a `none` fs_spec and a trailing slash). Each builder keeps its fstab in a small PURE function
the test calls without root, with goldens in `tests/fixtures/image_builder_fstab_1400/`:
- **`create-usb-linux.sh`: `create_usb_first_boot_fstab ROOT_UUID EFI_UUID`** (tests call it through
  `CREATE_USB_SOURCE_ONLY=1`; clear the positional parameters before that `source`, the script's
  argument parser reads and shifts them). It writes the rw root line
  (`create_usb_first_boot_root_line`, rw until STEP 18: this fstab mounts only `/var/cache` as
  tmpfs, so a read-only root would leave `/tmp`, `/var/log`, `/var/tmp` and `/var/spool` unwritable
  on first boot), the EFI line, `ro_root_tmpfs_line /var/cache` and `log_diet_journal_fstab_line`.
  These lines are test-pinned, so a canon change shows up as a deliberate golden diff. STEP 18 copies
  the EFI line VERBATIM from this fstab (it greps `/boot/efi` out of `fstab.bak`), so that line's
  text is load-bearing. An empty UUID fails the build by name: the call is a plain function call
  with `|| error`, never a `$(...)` inside a heredoc, whose failure `set -e` ignores. A function
  called on the left of `||` runs its WHOLE body with errexit off, so its writes are chained with
  `&&`: otherwise a failed early write is masked by the status of a later successful one.
- **`build-image.sh`: `build_image_fstab_text`** (the script cannot be sourced: its top-level
  `trap cleanup EXIT` removes `/tmp/camera-box-build`, so the test lifts the function text). It writes
  the whole `ro_root_tmpfs_lines` set and NO root line: that image's `/` is the overlayfs
  `configure_overlay`'s initramfs hook assembles, and a `UUID=... / ext4 ro` entry would make
  systemd-remount-fs remount the overlay root read-only. If the overlay ever goes, revisit that
  decision (the test checks the overlay is still there).

## A cambox swaps to compressed RAM (issue 1428)

Owner 14.10.2026: every Linux box carries swap. The OBS boxes get a RAM-sized swapfile on their SSD
(`obs_box_swap`, `.claude/rules/obs-box-baseline.md`). A cambox root (an M.2 SATA SSD since the
issue-1311 migration; read 14.10.2026 on cam2/cam3/cam5) is mounted read-only, swapon refuses a file on
a read-only mount, and a swap partition would mean repartitioning (a reflash of every box), so its swap is
zram, in ONE lib, `scripts/lib/cambox-zram.sh`:
- `systemd-zram-generator` (Ubuntu's package, no maintainer scripts) + the drop-in
  `/etc/systemd/zram-generator.conf.d/camera-box.conf` (`zram-size = ram`, zstd, priority 100). The
  package's own `/etc/systemd/zram-generator.conf` is a conffile and is never edited, so an upgrade
  never asks a conffile question.
- setup-device `[zram-swap]` (rw window, before STEP 18) installs the package (fail-loud) and writes
  the drop-in; nothing is started, the generator brings the swap up at the next boot.
  create-usb installs the package in the chroot and writes the drop-in host-side.
- verify-device `(at)` grades: package installed, drop-in byte-identical, an active `/dev/zram*`
  swap of at least 90 % of RAM, and no swap on anything else (only zram is provisioned; anything else FAILs as drift).
- A live box gets it without a setup-device re-run through `cambox_zram_apply_program` (pipe it into
  `ssh root@<box> bash -s` while no E2E holds the rig lease): the apt install + the drop-in inside
  ONE verified rw window, then daemon-reload, `modprobe zram`, `systemctl start dev-zram0.swap` and a
  swapon read-back after the close. It is a supervisor step, like the 12.10 time-zone put-on.
- Tests: `tests/python/test_cambox_zram_1428.py` (the apply on the issue-1407 fake box, with
  dpkg-query / apt-get / modprobe / swapon fakes).

## systemd PID 1 and every unit stay off the capture-IRQ core (issue 1367)

The issue-1198 split reserves one general core for the capture xhci IRQ, but that only kept
camera-box's OWN threads off it. PID 1 and every unit it started still ran there, and a unit start
delayed the capture: on cam5 (15.10.2026) 65 of 102 capture-phase re-seeds landed within 1 s of a unit
start (chance 7.8 %). The 2-min `cambox-mgmt-selfcheck` timer and the looping `systemd-journal-upload`
were the starts. With PID 1 off the core: 2 re-seeds in 9 min, none near a unit start.
- `scripts/lib/cambox-housekeeping-cpus.sh` derives housekeeping = online - isolated - the reserved IRQ
  core (the highest remaining, the SAME rule as `affinity::select_irq_reserved_core`; 0,1 on the 4-core
  fleet) and writes `/etc/systemd/system.conf.d/60-camera-box-housekeeping-cpus.conf` (`[Manager]
  CPUAffinity=`). camera-box keeps its own `CPUAffinity=` drop-in; the burn units pass their own.
- setup-device `[housekeeping-cpus]` writes it in the rw window; verify-device `(au)` grades the drop-in
  AND PID 1's running mask (`/proc/1/status` `Cpus_allowed_list`).
- **systemd 255 applies the manager CPUAffinity to itself only at BOOT.** A `daemon-reexec` left PID 1
  on 0-2 (cam2/cam3, 15.10.2026). A live box is brought over by `cambox_hk_apply_program` (pipe it into
  `ssh root@<box> bash -s` while no E2E holds the lease): the drop-in inside one verified rw window, then
  `taskset -pc <set> 1` and a read-back. Every unit started after that inherits PID 1's mask (checked
  with a transient `systemd-run` unit). Applied live on cam2/cam3/cam5 on 15.10.2026.
- **The kernel's unbound workers run on the capture-IRQ core alone (issue 1639).** `uvcvideo` copies the USB
  card's pictures in them; behind dsync, the painter or the encoder on 0-1 the card re-times its picture (cam2:
  74 re-timings an hour on `7`, 38 on `4`). The `irq-affinity.conf` drop-in writes
  `/sys/devices/virtual/workqueue/cpumask` before every vcapture start, the same apply program sets it live, `(au)` grades it.
- A runtime A/B of every SERVICE restricted to 0-1 (PID 1 left alone) changed nothing: the trigger is
  PID 1's own work on a unit start, not the started service.
- Tests: `tests/python/test_cambox_housekeeping_cpus_1367.py`.

## vcapture goes first on the camera's CPU (issue 1629)

`scripts/lib/vcapture-cpu-weight.sh` writes two drop-ins from setup-device AND deploy-fleet:
`system.slice.d/cpu-weight.conf` (1000, against user.slice 100 = every ssh login) and
`vcapture.service.d/cpu-weight.conf` (10000, against its siblings' 100). vcapture's nice counts only inside
its own cgroup, so without them a login or a small job takes the CPU from the encoder. verify-device `(bi)`
reads the live cgroups and the files. `CPUWeight=idle` on ssh / user.slice was measured and brings nothing.
The weight does not protect against a deploy on the box: a deploy still costs 1-3 pictures.

## The cambox intercom mode in setup/verify (issue 1566)

setup-device's intercom STEP runs the provision phase of the cambox intercom switch: a `service` camera
stages the pinned `intercom-cambox` package from the camera-box tree (`$HERE/..`), installs program,
unit, config and the rig condition, enables the service and writes camera-box's `CAMERA_BOX_INTERCOM=off`
drop-in, all inside setup's rw window, nothing started. verify (bc) grades the mode against the same
staged facts. A LIVE camera goes through `scripts/cambox-intercom-deploy.sh`, never a setup re-run.
Detail: `cambox-intercom-service.md`.

## Router entry (moved from CLAUDE.md, issue 1552)

- `setup-device.sh`/`verify-device.sh` companion conventions (enable-only never live-start, the `(q)`-must-stay-last check ordering, cam2-painter display-ownership, #863; a provisioning fix is done only when `verify-fleet.sh` + `verify-fleet.sh --venue pp` pass on every box, issue 1394) → `.claude/rules/provisioning-scripts.md` (auto-loads on its `paths:`)
