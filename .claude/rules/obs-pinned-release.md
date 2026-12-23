---
paths:
  - "scripts/obs-release.pin"
  - "tests/support/obs_src.rs"
  - "tests/python/obs_src.py"
  - "scripts/lib/obs-release.sh"
  - "scripts/lib/strih-snv-deploy.sh"
  - "scripts/lib/genlock-windows-pin.sh"
  - "tests/python/test_obs_release_windows_1505.py"
  - "scripts/deploy-genlock-fleet.sh"
  - "scripts/lib/e2e-linux-bytes.sh"
  - "scripts/lib/version-integrity-vendor-pin.sh"
  - "tests/obs_pin_1487.rs"
  - "tests/python/test_obs_release_1487.py"
  - "tests/verify_strih_drm_scanout_marker_1504.rs"
---

# The OBS boxes run a pinned release of the forked OBS (issues 1487 + 1505)

`zbynekdrlik/obs` owns the forked OBS (its release workflow + `docs/HANDOVER.md`). camera-box pins a
release, installs it on the Linux OBS boxes (every obs-fleet `linux-genlock` row with a fact file:
strih-snv, stream-snv, strih-pp, stream-pp) and on the Windows OBS boxes (resolume-snv, and
resolume-pp + grading-pp when home), and grades them against the pin. An OBS change goes to the obs
project; camera-box moves the pin. There is no copy of the sources and no OBS build here since issue
1599: a `vendor/obs-studio|distroav|obs-vban|av-sync-dock/…` path in a rule or a test is that path in the
obs repository at the pinned tag (`obs_src::path` in Rust tests, `obs_src.path` in pytest: cargo's checkout).

- **To move the pin, also:** the `obs-rig` tag in `Cargo.toml` + `cargo update -p obs-rig`, and the four
  files listed in `tests/obs_pin_1487.rs` copied again when it says they differ. Then the parity tests run
  against the new sources; a text check that fails on a rewrite is brought up to date after reading that
  the behaviour is still there.

- **One pin:** `scripts/obs-release.pin`: the tag, the commit, the sha256 of the strih tarball
  (`obs-strih-linux-x86_64-<tag>.tar.zst`) and of its `BUNDLE_MANIFEST.json` (the release publishes no
  `.sha256` for the manifest), plus the OBS / DistroAV versions drift-guard grades a Linux box against.
- **`scripts/lib/obs-release.sh`:** `obs_release_bundle ROOT DEST` fetches by the exact tag into
  `<tree>/obs-release/<tag>/` (git-ignored, a cached tarball needs no network), proves the tarball
  against the pin AND its `.sha256`, the manifest against the pin (the tarball's own copy must be the
  same bytes), unpacks with `zstd -dc | tar -xf -` (unix modes kept), and checks every manifest file's
  sha256, the required files (`bin/obs`, `libobs.so.30`, `RUNTIME_PACKAGES.txt`, `STRIH_BUILD_FLAGS.txt`,
  `dante-input.so`, the two markers) and that `GENLOCK_BUILD_SHA.txt` + `OBS_RELEASE.txt` + the manifest's
  `release` block name the pinned tag + commit. Any failure removes DEST. No fallback, ever.
- **The deploy** (`deploy-genlock-fleet.sh` -> `strih_lx_prepare`): the setup-strih boxes take the pin's
  commit as their canonical SHA (never the anchor run's); `--run-id` is optional for a Linux-only run
  (the fleet log names `obs-<tag>`). `genlock_stats_abi_stage` writes the manifest's stats pair. The
  read-back adds the `OBS_RELEASE.txt` tag to the marker + libobs bytes + render tick + MainPID settle +
  `:8899` checks.
- **setup-strih from a checkout:** `STRIH_LX_BUNDLE_SRC=pin` fetches + installs the pinned release; unset
  still installs no OBS (the "few steps on a live box" path).
- **The gates:** `e2e-linux-bytes.sh` grades a Linux box's bytes against the PINNED manifest (a box on
  another commit gets no manifest: UNKNOWN, refused); the vendor-pin alarm reads a box on the pin commit
  as OK without touching `vendor/`; drift-guard's `--compare strih_linux=1` takes the OBS / DistroAV
  versions from the pin. The cross-box parity still compares the boxes' markers.
- **The Windows boxes take the release's Windows zip (issue 1505).** The pin also carries
  `OBS_RELEASE_WINDOWS_SHA256` (`obs-windows-x64-<tag>.zip`) and `OBS_RELEASE_WINDOWS_MANIFEST_SHA256`
  (`WINDOWS_MANIFEST.json`). Their `.sha256` files read `<sha> *<name>` (git-bash); the first token is the
  hash. `obs_release_windows_bundle ROOT DEST` is the `obs_release_bundle` twin: fetch by tag, the zip
  proved against the pin AND its `.sha256`, the manifest against the pin, `unzip`, the zip's own
  `BUNDLE_MANIFEST.json` must be the pinned manifest's bytes, every manifest file, the Windows required
  files (`obs64.exe`, `obs.dll`, distroav / obs-vban / vlc-video, the two markers), the markers naming tag
  + commit. Any failure removes DEST; there is no other source.
  - The zip's layout is the old windows-genlock `stage/` one (`bin/64bit`, `data`, `obs-plugins/64bit`,
    markers, `BUNDLE_MANIFEST.json`), so the ONE Windows program `build_windows_deploy_program` reads
    the unzipped tree unchanged (obs.dll verify, distroav to ProgramData + verify, obs-vban/vlc-video).
  - The routing is `scripts/lib/genlock-windows-pin.sh` (the deploy script is at its line budget):
    `fleet_win_split` sends every Windows box to the zip (a pin without one refuses it); its markers name the pin
    commit, `--run-id` / `--sha` are needed only for imag, `--fast` is refused (exit 2: the release ships
    the full bundle only), the stats pair comes from the pinned manifest only when its release block
    names the pin (plan mode reads it from `--stage`; another release = the marker is removed), and the
    fleet log records the pinned boxes as `obs-<tag>`.
  - STEP 0 of a pinned box names the cached, sha-proved zip `<tree>/obs-release/<tag>/obs-windows-x64-<tag>.zip`
    (`fleet_win_bundle_source`): scp it to `C:\stage-genlock-<commit>`, check its sha256 on the box, `Expand-Archive`
    it there (the zip's root is the stage layout). The unzipped tree the plan verified is a mktemp dir, gone on exit.
    Then the deploy `.ps1` and the `launch-obs-genlock.sh --box resolume-snv --force` `.ps1` run by `-File`
    (resolume-snv on v0.4.28, 13.11.2026: every DLL byte-verified, one obs64 in session 1, `:8899` LOCKED).
  - A pin WITHOUT the two fields REFUSES every Windows box by name (`fleet_win_split` rc 3: "the pin
    carries no Windows zip"), in plan and execute mode, before any box is touched; it never falls back
    to another build. An imag-only run is unaffected.
- **camera-box's own Windows build is RETIRED (issue 1505, 14.11.2026)**, after resolume-snv ran the
  pinned zip and was read back (13.11.2026). Gone: `windows-genlock.yml`, `windows-genlock-fast.yml`,
  `windows-manifest-gate.yml`, the planner's non-pin Windows branch (`fleet_windows_workflow` /
  `fleet_windows_artifact`), the E2E's Windows FAST/FULL manifest auto-source
  (`manifest_autosource_fetch_win_full`, `win_manifest_pair_*`; an operator can still pass
  `VERSION_GATE_MANIFEST` / `VERSION_GATE_ALT_MANIFEST`) and every pwsh lock-step mirror those
  workflows carried. `--fast` is refused for a Windows box, and issue 1522 removed what that made
  unreachable: the FAST deploy program, its stats-ABI gate (0f) (`genlock_fast_abi_*`), the refusal
  branch of `genlock_stats_abi_resolve` and their tests; `build_windows_deploy_program` refuses a
  fast MODE with rc 2.
- **Deploy-test fixtures carry the Windows zip too:** `tests/python/obs_release_fake_1487.py`
  (`fake_obs_pin_env`, `fake_obs_release_env`) and the strih-snv execute harness
  (`fake_windows_zip` in `tests/deploy_genlock_fleet_strih_lx_exec_1317.rs`) build a pin that names
  one, so a test listing a Windows box is not refused. A test of the refusal strips the
  `OBS_RELEASE_WINDOWS_*` lines (`STUB_NO_WIN_ZIP=1` in the Rust harness).
## The Windows half may lag: its own tag + commit (issue 1569, owner 1.12.2026)

Owner: the Linux OBS release must not wait on the Windows build (the Windows CI run attaches its zip
later). The pin may carry `OBS_RELEASE_WINDOWS_TAG` + `OBS_RELEASE_WINDOWS_COMMIT` (a PAIR, or neither):
- `obs_pin_windows_tag` / `obs_pin_windows_commit` (`scripts/lib/obs-release.sh`) read them; without the
  pair they are the Linux tag + commit (every pin before this change). Half a pair or a malformed value
  is rc 1 by name, never the Linux value.
- `obs_release_windows_bundle` fetches, caches (`obs-release/<windows tag>/`) and verifies the zip under
  the Windows release (`_obs_release_get`'s optional TAG argument); the deploy planner writes the Windows
  commit into a Windows box's markers and stage dir (`win_sha` in deploy-genlock-fleet.sh), and the note,
  bundle label/source and fleet log line of `genlock-windows-pin.sh` name the Windows release.
- `OBS_RELEASE_WINDOWS_SHA256` / `_MANIFEST_SHA256` stay the hashes of THAT release's assets.
- `tests/obs_pin_1487.rs` reads the Windows assets from the Windows tag; `tests/python/test_obs_pin_split_1569.py`.
- **Bump the Linux half alone:** add the pair with the OLD tag + commit (keep the two Windows sha256),
  then change the Linux keys. When the Windows zip of the new release is out, set the pair to the new
  tag + commit (or drop it) with its two sha256, and deploy the Windows boxes.

## Bumping the pin

1. The tag, the commit, the two strih sha256 (`.sha256` of the tarball, `sha256sum BUNDLE_MANIFEST.json`),
   the two Windows sha256 (`.sha256` of the zip and of `WINDOWS_MANIFEST.json`),
   the manifest's `release.versions` obs-studio / distroav, and `OBS_RELEASE_DSTACK_VERSION` = the dstack
   `plugins/dante-input/ffi/Cargo.lock` locks at the commit (issue 1485: dtray's `--print` threshold,
   `scripts/lib/dtray.sh`).
2. `cargo test --test obs_pin_1487` reads the release over HTTPS and fails until every value holds.
3. Deploy: `scripts/deploy-genlock-fleet.sh --boxes strih-snv` (then stream-snv, the PP boxes when home).

## Tests of the OBS sources live in the obs repo (issues 1504, 1505, 1599)

obs's CI job `vendored-tests` runs every test whose subject is the OBS / DistroAV / plugin source; a
`obs:tests/vendored/tests/<name>.rs` or `obs:tests/c/<file>` in these rules points there, and a source
change belongs there with its test. camera-box keeps a test only when it checks something of ours against
those sources: our scripts, a parity with `camera_box::` (the pinned vcapture), or a log line one of our
readers parses (`tests/program_render_audit_emit.rs`, `tests/verify_strih_drm_scanout_marker_1504.rs`).
The notes about changing the sources went to obs too (obs issue 196).

## Router entry (moved from CLAUDE.md, issue 1552)

- The forked OBS on the Linux AND Windows OBS boxes = a pinned release of `zbynekdrlik/obs` (issue 1487: `scripts/obs-release.pin` + `scripts/lib/obs-release.sh`, the tarball proved against the pin + its .sha256, every manifest file checked, the markers naming tag + commit, no fallback; the setup-strih deploy, the Linux bytes gate, the vendor-pin alarm and drift-guard versions read the pin; issue 1505: the Windows boxes take its Windows zip, a pin without it refuses them, camera-box's own windows-genlock build is retired) -> `.claude/rules/obs-pinned-release.md` (auto-loads on its `paths:`)
