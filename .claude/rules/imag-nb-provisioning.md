---
paths:
  - "scripts/install-imag-nb.sh"
  - "scripts/setup-imag.sh"
  - "scripts/verify-imag.sh"
  - "scripts/imag-obs-start.sh"
  - "scripts/imag-obs-stop.sh"
  - "scripts/obs_phase2.py"
  - "scripts/imag_scenes.py"
  - "tests/install_imag_nb_pure_functions.rs"
  - "tests/setup_imag_hardware_agnostic.rs"
  - "tests/setup_imag_guards.rs"
  - "tests/setup_imag_pure_functions.rs"
  - "tests/verify_imag_pure_functions.rs"
  - "tests/harness_imag_obs_start_stop_840.rs"
  - "tests/harness_imag_intel_display_841.rs"
  - "scripts/lib/imag-gpu-guard.sh"
  - "tests/harness_imag_gpu_guard.rs"
  - "tests/harness_imag_mem_guard_845.rs"
---

# Replacing the imag notebook — install the OS, provision it, then VERIFY it (#791 / #815 / #816 / #821)

> **Issue 1357:** setup-imag.sh's box-level steps (2, 4-9, 14, 15, 22, 25, 26) now call the shared
> `scripts/lib/obs-box-baseline.sh` (moved there verbatim, run by setup-strih.sh too), and verify-imag
> check `(bb)` runs the shared grader. Edit those steps in the lib, not in setup-imag.sh — see
> `.claude/rules/obs-box-baseline.md`.

> **Addresses — read this before chasing any IP in this file.** Since the **2026-07-29 IP swap**
> (user directive) the imag ROLE permanently owns **`10.77.9.182`**: the replacement notebook was
> moved ONTO that address and the retired original was moved OFF it to `10.77.9.189` (OBS stopped,
> autostart disabled). The point is that a box swap must never again drift the address every
> script, MCP and operator has memorised. **Every `10.77.9.187` in this file is HISTORICAL** — that
> was the replacement's temporary address between 2026-07-27 and the swap; the live findings
> recorded against it still stand, only the number moved. Never hardcode either address: resolve
> the active box through `scripts/imag-host.sh` (`IMAG_HOST_ACTIVE`, facts for BOTH boxes).

Three scripts, in this order. None of it is manual work; a notebook swap is repo tooling.

```
1. INSTALL OS   scripts/install-imag-nb.sh --target-disk /dev/nvme0n1 --ip <addr> --yes
                (run FROM the box's own Ubuntu desktop live-USB, as root)
2. REBOOT       into the installed system (NVRAM entry is written + set first)
3. PROVISION    IMAG_IP=<addr> sudo -E ./setup-imag.sh --yes        (on the box)
4. VERIFY       scripts/verify-imag.sh                              (from dev1, #821)
```

**Driving step 3 from dev1 over a plain (no-tty) ssh call:** `sudo` cannot prompt, so a bare
`ssh newlevel@imag "sudo env … bash /tmp/setup-imag.sh --yes"` fails with `a terminal is
required to read the password`. Use `echo <pw> | sudo -S env GENLOCK_RUN_ID=<run> CAM_PW=…
GH_TOKEN=$(gh auth token) bash /tmp/setup-imag.sh --yes` (password via stdin) — confirmed live
on the 2026-08-01 hot-swap passes. After ANY hot-swap, still verify the obs process START TIME
is newer than the swap (`ps -o pid,lstart -C obs`) per the #912 restart-race gotcha.

**Step 4 is MANDATORY — no imag box is ever reported "ready" without its output.** #821: the
replacement notebook (.187) was once reported "verified booted from disk" on the strength of the
installer's OWN claim of success, when it was in fact still on gdm3 with a login prompt — no
autologin, no openbox kiosk, no OBS. `verify-imag.sh` re-derives every fact fresh over SSH/network
AFTER steps 1-3 (kernel/cmdline, lightdm+autologin, OBS log + `:4455`, the OBS base-version pin,
NDI runtime pin, dantesync PTP lock + FRESH offset + the SAME grandmaster as the rest of the rig
(#834), the #791 operator scaffolding, and — as part of its own checks — seeds scenes/Multiview
and opens both projectors via `scripts/imag_scenes.py` / `scripts/obs_phase2.py` (no separate
manual "SCENES" step is needed any more; `verify-imag.sh` runs them itself and fails loud if either
comes back short). See `scripts/verify-imag.sh`'s own header comment for the full checks list.

The full text of this rule is in `.claude/rules-reference/imag-nb-provisioning.md`, which is not loaded automatically: before you change this area, grep that file for the topic, or take the line number from the index, and read that section there.

**No bundle for imag since issue 1599.** `linux-genlock.yml`, which `setup-imag.sh` and the imag branch of
`deploy-genlock-fleet.sh` download from, is gone. When the role returns on a new device (planned for 2027),
its OBS step first has to install the pinned obs release, like the strih boxes (`obs-pinned-release.md`).

## Index of the full text (line number: section)

- 47: The install-layer facts (live-verified 2026-07-27 on a 24.04.2 desktop ISO)
- 71: The six things a FRESH box exposes that the incumbent never did (live, .187, 2026-07-27)
  - 77: **The kernel line (#819).** `install-imag-nb.sh` must install `linux-generic-hwe-24.04`, not `linux-generic` — the imag role runs HWE, step…
  - 80: Holding a NOT-installed package is not a no-op (#820).
  - 85: A missing TOOL is not a failed check (#822).
  - 91: usrmerge breaks literal path compares (#823).
  - 95: The OBS base version must MATCH the genlock build (#824).
  - 103: `systemctl --user` needs a user bus the fresh box does not have yet (#1182).
  - 123: A healthy fresh box, post-reboot: `uname -r` on the HWE line, `/proc/cmdline` carrying `preempt=full` and **NO** `isolcpus=`/`nohz_full=`…
- 131: setup-imag.sh is hardware-agnostic — do not re-introduce a literal (#816)
- 158: `printf … | consumer` where the consumer EXITS EARLY is a latent SIGPIPE-under-pipefail footgun — feed from a here-string instead (#1047)
  - 170: Fix: `imag_pick_ndi_peer <<<"$probe"`
  - 174: General rule for these scripts:
  - 180: Deterministically testing a SIGPIPE-under-pipefail race against these sourced scripts
- 198: Editing these scripts: the anchor-collision rule applies here too
  - 205: Adding a new `step N`/bumping `TOTAL_STEPS` touches THREE test files, not one (#791, 2026-08-18).
  - 215: The `imag-maxperf` trio (`imag-maxperf.service` + `/usr/local/sbin/imag-maxperf.sh` + `99-imag-maxperf-pm.rules`, issue 756) IS now…
  - 227: A NEGATIVE anchor (`!body.contains(...)` / "must NOT") is tripped by ADDING a matching string, not by duplicating one — grep for it…
  - 248: Confirmed again (#842, 2026-07-28) — a NEW EXPLANATORY COMMENT can be the collision, not just code.
- 261: Operator PARITY is a SEPARATE concern from system parity (#791)
- 273: Getting a canonical scene collection JSON: pull it from the LIVE box, never hand-author it
- 292: Generating a Qt `DockState`/`geometry` blob OFF-RIG: Xvfb + openbox + a disposable stock OBS
- 323: `block-sensitive-staging.sh` false-positives on long base64/JSON payloads — bypass, don't strip
- 333: `verify-imag.sh`/similar checks can OPEN what they OWN — audit checks used from TWO callers separately (#840)
- 346: Verify a captured-output PARSER against the REAL current output text, never an assumed format (#843)
- 358: OBS-log grep misses are locale + input-source + byte-position sensitive — `LC_ALL=C grep -a` via a here-string (#1183/#1184)
- 383: `wmctrl -c` substring-closes the MAIN OBS window safely — Projector titles never collide (#840)
- 396: `imag-obs-start.sh`/`imag-obs-stop.sh` were NEVER provisioned by setup-imag.sh (#840)
- 406: A "port the NVIDIA setting to Intel" idea MUST be live-tested, never shipped from the analogy alone (#841)
  - 423: The check that actually proves an xorg driver option took effect: grep `Xorg.0.log` for `(WW) ... Option "X" is not used` AFTER restarting…
  - 438: The genuinely-applicable Intel/i915 counterpart to `GPUPowerMizerMode=1` turned out to be real and IS the fix that shipped:
- 447: The #841 lesson generalizes past SETTINGS to CHECKS/GATES too — search `nvidia`/`nvidia-smi` repo-wide after any dGPU-swap-adjacent ticket…
  - 456: The fix pattern, reusable for any future NVIDIA-only check found this way:
  - 474: #845's own live investigation, as a worked example of step 3:
  - 483: After landing a fix like this, grep the WHOLE repo for the same literal
- 497: A config value written over the websocket does NOT take effect on an already-running OBS — it needs a RESTART (#847)
- 526: `isolcpus=`/`nohz_full=` on the kernel cmdline is a scheduler footgun for a MULTI-threaded process — affinity masks alone are safe (#784…
  - 528: This is a REPEAT regression — read it before touching CPU isolation/affinity on this box again.
  - 540: **Why it recurred:** #784 found the defect and hand-deleted `/etc/default/grub.d/98-imag-isolation.cfg` directly on the LIVE box (.182) — a…
  - 551: The fix that shipped (#842):
  - 562: Two independent acceptance-gate checks now guard this (`scripts/verify-imag.sh`, run at the MANDATORY step-4 VERIFY phase of every…
  - 572: If a future SCHED_FIFO-class realtime thread genuinely needs kernel-level tick support
- 582: New `verify-imag.sh` checks MUST run BEFORE any check that restarts/replaces OBS (#884)
- 600: `verify-imag.sh` used to HANG FOREVER on every run — FIXED by #890 (bounded service restart)
  - 602: RESOLVED (#890, commits `eb61d544e` RED / `bf11ee2e5` GREEN / `6796e14d4` review-fix).
  - 611: The fix + the reusable lesson (a REPEATABLE pattern for any verify/probe script):
- 633: A reading taken RIGHT AFTER rapid consecutive OBS restarts can be transiently wrong — reread once settled before trusting it or filing it
- 648: #858 — the RemoteOS MCP control-channel agent is PROVISIONED by setup-imag.sh (step 23)
- 681: Projector openers must be COUNT-FIRST — the SEEDER dedups, not just the gate (#769)
  - 690: `imag_scenes.py::projector(obs, host)` is count-first (#769):
  - 696: KEEP NEWEST, never keep-oldest + re-fullscreen
  - 700: wmctrl local vs remote, mirroring `_lspci_query_local`/`_lspci_query_remote` + `_is_local_host`:
  - 706: The GATE keeps its OWN post-hoc heal:
  - 710: The pure decision (`projector_window_ids` / `projector_strays_to_close`) is extracted for an offline `wmctrl`-fixture pytest…
- 712: Stopping the SUPERVISED OBS gracefully FROM setup-imag.sh's ROOT context (step 12, #785)
- 731: Anchor trick: adding a SECOND wait-for-death loop near the swap-kill loop (#785, #784/#842 anchor)
- 743: `cat > "$USER_HOME/.config/openbox/menu.xml"` is NOT caught by the #841 xorg.conf.d ban (#785)
- 754: The #785 menu is only REACHABLE if rc.xml binds the desktop right-click to it — verify ASSERTS it, never rewrites operator rc.xml (#1095)
  - 763: Design (b) — ASSERT-ONLY, never provision/rewrite rc.xml.
  - 774: Read the EFFECTIVE rc.xml, not a fixed path.
  - 779: `grep -P` is fine in a verify-imag.sh helper — it runs LOCALLY on dev1, not on the box.
- 788: #1299 — imag's `:8899` bundle-state server is provisioned by `setup-imag.sh` (step 28)
  - 795: **What it installs.** The CANONICAL `scripts/bundle-state-server.py` runs on imag under `systemd/imag-bundle-state-server.service` (a…
  - 802: ENABLE-ONLY — the supervisor starts it once.
  - 809: The Linux degrade gate lives in the server, not the gather module.
  - 820: **Acceptance.** `verify-imag.sh` check `(ba)` (runs BEFORE check `(o)`'s OBS restart, per the #884 ordering rule): the unit is…
- 826: Running a repo pure fn INSIDE the chroot: `declare -f` serialization + the comment-in-heredoc negative-anchor trap (issue 1317)
  - 834: In `configure_in_chroot()`, BEFORE the `cat > … <<CHROOT` heredoc: `local kernel_meta_fn; kernel_meta_fn="$(declare -f…
  - 836: The heredoc is UNQUOTED (`<<CHROOT`), so put `${kernel_meta_fn}` on its own line to inject the function TEXT, and escape every RUNTIME `$`…
  - 839: Why it is sound: bash expands `${kernel_meta_fn}` ONCE; the substituted function text (with its own `$1`/`$version_id`) is NOT re-scanned…
  - 844: The trap that cost two rewrites:
  - 855: 26.04 live sticks carry `cdrom.sources` — the installer drops it before apt (issue 1317).
- 869: Router entry (moved from CLAUDE.md, issue 1552)

<!-- rules-split e4f87808 e6ed6d27 66f1a078 69a8e7c1 cc3b250a 57b4dc30 7130e822 4cf4a4f8 9ce6bc9e 91ee8d58 f9d6367c ef939963 5d4b0c63 ce948a49 0f8cf07a 63934329 477092ec d3d8489e 1b6819b7 193faa2a abc09799 3def6434 ec6b7448 ff9b7026 d154a65e -->

## Newest sections, in full

## The #785 menu is only REACHABLE if rc.xml binds the desktop right-click to it — verify ASSERTS it, never rewrites operator rc.xml (#1095)

[… the earlier parts of this section are in the reference file]

- **`grep -P` is fine in a verify-imag.sh helper — it runs LOCALLY on dev1, not on the box.** The
  helper flattens the ssh-read rc.xml text and uses `grep -oP`/`-qP` (PCRE2) to scope the match to
  the `<context name="Root">` block (so a `root-menu` named only in a keybind, or a Root right-click
  bound to a different menu, does NOT falsely pass; `[\x22\x27]` tolerates both attribute quote
  styles). GOTCHA when TESTING such a helper: on dev1 the interactive `grep` is a **ugrep wrapper
  FUNCTION** (Claude Code shell integration), but `/usr/bin/grep` is GNU grep 3.11 and CI runs GNU
  grep — verify your exact patterns under `/usr/bin/grep` (GNU), not only the interactive wrapper.
  Both provide -P/PCRE2 and agreed here, but the wrapper is not what the deployed script or CI runs.

## #1299 — imag's `:8899` bundle-state server is provisioned by `setup-imag.sh` (step 28)

imag is listed in `scripts/lib/obs-fleet.sh`'s `genlock-lock` facet fleet (`strih stream imag
resolume`), but had NO `:8899` bundle-state server, so `scripts/genlock-lock-alert-watchdog.sh`
SKIPped it every pass (`:8899 not fetchable`) and an imag genlock LOCK loss was never paged. Step
28 closes that hole:

- **What it installs.** The CANONICAL `scripts/bundle-state-server.py` runs on imag under
  `systemd/imag-bundle-state-server.service` (a `--user` unit). The server and every sibling module
  it imports (since issue 1386 the ONE declared list `scripts/lib/bundle-state-files.sh`) install
  TOGETHER under `/opt/camera-box` so the server's sibling imports resolve; the unit's ExecStart
  passes imag's flags: `--port 8899 --obs-host 127.0.0.1 --obs-log-dir %h/.config/obs-studio/logs
  --genlock-build-sha-file /opt/obs-genlock/GENLOCK_BUILD_SHA.txt` (imag's OBS-WS has NO password,
  so `OBS_PASSWORD` is left unset → `""`).
- **ENABLE-ONLY — the supervisor starts it once.** Like every other `setup-imag.sh` unit
  (`provisioning-scripts.md`), step 28 `daemon-reload`s + `systemctl --user enable`s the unit but
  NEVER `--now`-starts it, with the same #1182 bus-alive-vs-deferred-`graphical-session.target.wants`
  symlink fallback as step 21. It comes up on the next kiosk boot (the wants-symlink); to validate
  immediately the supervisor runs `systemctl --user start imag-bundle-state-server.service` once,
  then the dry-run acceptance (`GENLOCK_LOCK_FETCH_CMD` fixture, then a live
  `scripts/genlock-lock-alert-watchdog.sh --dry-run` expecting a real imag verdict instead of SKIP).
- **The Linux degrade gate lives in the server, not the gather module.** Every Windows-only IDENTITY
  gather (native `tasklist`/`netstat`/CIM process reads → `obs_process_count`/`vb_matrix_*`,
  ProgramData `distroav_dll_*`/`obs_dll` byte hashes, `obs_installs`, the AHK/shortcut Start-Menu
  paths, the PowerShell NDI-runtime read) is gated behind `IS_WINDOWS = os.name == "nt"` at the
  gather boundary in `bundle-state-server.py`; on Linux they are SKIPPED (no Windows-only subprocess,
  no per-request WARNING) and `build_bundle_state` omits every empty facet. `genlock_build_sha` is a
  cross-platform file read lifted OUT of the gate so it keeps serving alongside
  `obs_version`/`genlock_lock`/`audio_ts_lag_*`/record-dir-stats. `scripts/bundle_state_gather.py`
  needed NO change — it holds no Windows-only subprocess gather (its `distroav_dll_paths` /
  `obs_installs_under` / `component_sha256` are pure glob/file reads the gate simply never calls on
  Linux). On Windows the gate is a no-op → served payload byte-identical.
- **Acceptance.** `verify-imag.sh` check `(ba)` (runs BEFORE check `(o)`'s OBS restart, per the #884
  ordering rule): the unit is enabled+active, `:8899` is listening, and `/bundle-state.json` carries
  `genlock_build_sha` (the pure `imag_bundle_state_facet_ok` helper). Step 28 is at the END of the
  script (`TOTAL_STEPS` 27→28, bumped in the three pinning test literals in lock-step — never
  renumber, per the anchor-collision rule above).

## Running a repo pure fn INSIDE the chroot: `declare -f` serialization + the comment-in-heredoc negative-anchor trap (issue 1317)

`install-imag-nb.sh` derives the kernel meta package from the target's OWN release
(`imag_kernel_meta_package VERSION_ID AVAILABLE`, issue 1317) — a decision that must run INSIDE the
chroot (it reads the target's `/etc/os-release` and `apt-cache pkgnames` AFTER the chroot's own
`apt-get update`), yet stay the SINGLE source of truth the unit tests exercise (no inlined copy).
The clean pattern for "run a repo pure bash fn inside the chroot":

- In `configure_in_chroot()`, BEFORE the `cat > … <<CHROOT` heredoc:
  `local kernel_meta_fn; kernel_meta_fn="$(declare -f imag_kernel_meta_package)"`.
- The heredoc is UNQUOTED (`<<CHROOT`), so put `${kernel_meta_fn}` on its own line to inject the
  function TEXT, and escape every RUNTIME `$` as `\$` (`\$( . /etc/os-release; printf … )`,
  `\$(apt-cache pkgnames linux-generic …)`, `\$(imag_kernel_meta_package "\$version_id" …)`).
- Why it is sound: bash expands `${kernel_meta_fn}` ONCE; the substituted function text (with its own
  `$1`/`$version_id`) is NOT re-scanned, so the fn body stays literal for chroot-runtime. Verify by
  RENDERING the chroot script (python: extract the fn + reconstruct the derivation lines) and
  `bash -n` it — `bash -n` on the OUTER script does NOT check heredoc-body syntax.

**The trap that cost two rewrites:** a `tests/install_imag_nb_pure_functions.rs` test asserts
`!declare_f_of("configure_in_chroot").contains("linux-generic-hwe-24.04")` (the hardcoded noble
literal must be GONE). **A COMMENT you write INSIDE the chroot heredoc is part of
`declare -f configure_in_chroot`'s output** — so an explanatory comment that merely MENTIONS the
banned literal (e.g. "24.04 -> linux-generic-hwe-24.04, 26.04 -> …") trips that negative anchor even
though the CODE is correct. This is the #779/#832 negative-anchor class, one level in: the anchor
sweep for POSITIVE collisions won't catch it. Fix: write chroot-heredoc comments with placeholders
(`linux-generic-hwe-<VERSION_ID>` / `<rel>`), never the exact banned release literal. The FILE
HEADER comment (outside `configure_in_chroot`) MAY carry the literal freely — the test reads only the
function's `declare -f` output, not the whole file.

**26.04 live sticks carry `cdrom.sources` — the installer drops it before apt (issue 1317).** The
Ubuntu 26.04 live layers ship `/etc/apt/sources.list.d/cdrom.sources` (deb822,
`URIs: file:///cdrom`, `Suites: resolute`) and `copy_rootfs` copies it into the target; inside the
chroot `/cdrom` is not mounted, so `apt-get update` aborts with
`E: The repository 'file:/cdrom resolute Release' does not have a Release file` and the whole chroot
configuration dies before the openssh/grub install (the 24.04 ISO did not carry that file, so this is
a 26.04-only trap). The pure `imag_apt_drop_cdrom_sources <etc-apt-dir>` helper — serialized into the
chroot via the SAME `declare -f` pattern as the kernel-meta fn and called on `/etc/apt` as the FIRST
apt-touching step — removes every `*.sources` whose `URIs:` line points at `file:///cdrom` (or
`cdrom:`) and strips `deb cdrom:` / `deb-src cdrom:` lines from a classic `sources.list`, leaving the
archive sources byte-identical. It is idempotent (exit 0 when nothing matched) and fails loud only on
a missing dir; the anchor-test's call string must appear exactly once and must sit BEFORE the apt
update in `declare -f configure_in_chroot`.

## Router entry (moved from CLAUDE.md, issue 1552)

- imag-nb swap (install-imag-nb.sh → setup-imag.sh → verify-imag.sh acceptance gate, #821; derived CPU/GPU/IP) → `.claude/rules/imag-nb-provisioning.md` (auto-loads on its `paths:`)
