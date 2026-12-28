# camera-box

This repository sets up, deploys and tests the camera rig of a church's live production: the Linux boxes behind the cameras, the OBS computers, their common clock (genlock) and the intercom. A mistake here is seen and heard by everybody watching the service, so the measure is zero lost frames and picture and sound in step, proven on the real rig.

Most programs come from other repositories as pinned releases, and a bug in one is fixed there, never here: the capture program and the measuring tools from `vstack` (a `vstack:<path>` in a text is a path there), the forked OBS from `obs` (`vendor/obs-studio/…`, `vendor/distroav/…`, `vendor/obs-vban/…`, `vendor/av-sync-dock/…` are paths there), the intercom, shading and tally from their own repositories, the clock from `dsync` (formerly DanteSync). This repository holds the scripts, units, the tests, and one Rust program, `crates/mediabox-status`.

## The rig

- **cam1 to cam7** (10.77.9.61 to .67): a small Linux box per camera that turns HDMI into NDI and carries the cameraman's intercom and preview.
- **strih-snv**: the Linux box where vswitcher cuts the picture (OBS is the way back), and the clock master of the fleet. **stream-snv**: the Linux OBS that streams and records. **resolume-snv**: the Windows PC for graphics (no OBS on it any more), often away.
- A second set in the other venue: strih-pp, stream-pp, resolume-pp, grading-pp.
- **dev1**: runs the watchdogs and the CI runner that drives the rig.

Fleet facts live in `scripts/lib/obs-fleet.sh`, `scripts/camera-set.sh` and `rig-fleet.txt`; take addresses from there, not from memory. **Never delete `targets.md`**, the list of all machines. It has been deleted by mistake several times during clean-ups.

Change the rig only under our own rig lease (`scripts/lib/rig-lease.sh`; a refused lease means stop), and check that no broadcast is running. A check from minutes ago is not enough, because broadcasts have started in between.

The lease does not know the two Ableton sets on the hall's sound computer `foh-snv`. Nothing here plays sound from them; before a session does, or restarts something there, it takes dcontroller's lock by hand (`band-live`, `master-live`, both for a restart), reads it every 10 s and gives it back: https://github.com/zbynekdrlik/dcontroller/blob/main/docs/work-locks.md. The sound engineer comes first.

## Build, test, deploy

```bash
cargo fmt --all --check
cargo clippy --workspace --all-targets -- -D warnings
cargo nextest run
python3 -m pytest tests/python/<file>
```

- The root package holds only tests. A failing test binary makes `cargo test` skip the rest, so run the whole suite again after every fix.
- CI publishes the pinned camera program and its tools as artifacts; deploys and E2E runs use those, never a local build. A merge to `main` deploys to the cameras through the CI job `deploy-fleet`.
- To change the camera program or a measuring tool, change vstack, then move the pin `scripts/capture-release.pin`.
- The required check `full-path` drives the real rig and judges the recordings. For a new verdict on a pushed commit use `gh run rerun <id of the pull_request run>`. `gh workflow run` gives a green result that measured nothing.
- A deploy worked when the box reports the pinned version and its feed is measured good; `.claude/skills/ops` has the checks.

## Rules for every ticket

- The version is a clean `X.Y.Z` in the root `Cargo.toml`, above `main`: a fix raises the last number, a new function the middle one, a big rebuild the first; every merge to `main` becomes a release → `release-versions.md`
- `fix: #N` or `close #N` in any commit, title or text closes issue N at the merge, even with "not" before it; write `fix(#N):` or `issue N`, and never the bare number of another ticket → `commit-message-gotchas.md`
- A message with a backtick, `$` or `%` goes through a quoted heredoc (`<<'EOF'`), never a double-quoted `-m` → `commit-message-gotchas.md`
- The checkout on dev1 is shared: commit named paths, never `git add -A`; branch a worktree from `origin/dev` → `shared-checkout-worktrees.md`
- `gh pr merge` and `gh pr edit` fail in this repository; use `gh api .../pulls/<N>/merge` and PATCH, never `--admin`; post design and review comments with a standalone `gh issue comment <N> --body-file` (a design needs `Triage:`, `Approach 1/2/3`, a trade-off and `Architektúra:`) → `gh-cli-gotchas.md`
- Tests look for literal text in `scripts/recording-e2e.sh` and `scripts/rig-mode.sh`; add behaviour through a sourced helper → `static-anchor-tests.md`
- A new shell script has `set -euo pipefail` in its first 15 lines; a helper embedded through `$(...)` ends with `;` → `shell-script-gotchas.md`

## Playbook router

A rule loads by itself when a matching file is read. A test (`tests/python/test_claude_md_slim_1552.py`) checks that this list names the rule files and that this file stays under 20 KB; a new rule is one more name in its line.

Skills, open them yourself:

- Clock, deploying a device, recovering the rig → `.claude/skills/ops`
- Building a new camera box → `.claude/skills/provision`
- Capture settings → `.claude/skills/capture`, HDMI preview → `.claude/skills/display`
- Genlock in OBS, its one latency setting → `.claude/skills/genlock`
- Starting and recovering OBS → `.claude/skills/obs-ops`
- Measuring zero loss, test and event mode → `.claude/skills/e2e`
- Reading the QR codes in recordings → `.claude/skills/recording-decode`, sound against picture → `.claude/skills/av-sync`
- CI artifacts and notifications → `.claude/skills/ci`

Rules:

- Pins and releases → capture-pinned-release.md, vstack-pin.md, obs-pinned-release.md, intercom-pinned-release.md, shading-pinned-release.md, version-parity-treadmill-align.md, version-integrity-gate.md, historical-build-bisect.md, fleet-relay-upgrade.md
- CI and tests → ci-testing-gotchas.md, cargo-test-full-suite.md, e2e-rerun-not-workflow-dispatch.md, pattern-change-needs-decode-fixture.md, verdict-gate-seam-calibration.md, gate-allowance-restore-red-green.md, window-gate-tolerance-walkdown.md
- State of the rig → rig-state-inspection.md, targets-md-editing.md, camera-active-set.md, obs-fleet-list.md, rig-standing-services.md, rig-layout.md, rig-links-check.md, rig-status-page.md, rig-pin-conformance.md, early-gate-pin-doctrine.md, latency-pins-verify.md
- Not disturbing a broadcast → rig-mutation-broadcast-guard.md, rig-lease-http.md, rig-mode-event-gate.md, rig-dev-handover-check.md, event-assert-none-tolerance.md
- Camera box: capture → capture-phase-tracker.md, capture-selfheal-action-sequence.md, camera-test-settings.md, cambox-autofocus.md, grabber-stuck-selfheal.md, leg-health-frame-loss.md, splitter-port-health-watchdog.md, optical-chain-health-watchdog.md, optical-head-end-preflight.md
- Camera box: sending → jxs-link.md, genlock-emit-gate-pacing.md, emit-gate-skip-triage.md, cambox-egress-pacing.md, ndi-send-stagger.md, cambox-video-stats.md, cambox-tick-decodability.md
- Camera box: system → ro-window.md, provisioning-scripts.md, realtime-isolation.md, cambox-remote-logging.md, camera-box-deadman.md, cambox-parallel-restore.md, udev-device-ownership.md, cameraman-preview-source.md, vdisplay-install.md, mediabox-status.md, mediabox-helpers.md
- Intercom, shading, tally, vswitcher → cambox-intercom-service.md, bkshading.md, strih-tally.md, strih-https.md, strih-vswitcher.md
- cam2 test picture → cam2-painter-lifecycle.md, painter-pacing-attribution.md, mv-reverify-escalate.md, presenter-drm-selection.md, fb0-blank-on-teardown.md, burn-target-enumeration.md, burn-hold-uniqueness.md, burn-region-recovery.md, obs-burn-reconcile-watchdog.md
- Clock → dantesync-fleet.md, dantesync-fleet-upgrade.md, dantesync-clock-offset-gate.md, dantesync-clock-alert-watchdog.md, dantesync-version-reading.md, dsync-rename.md, resolume-dantesync.md, nic-swap-timesync-recovery.md, dscp-nft-provisioning.md
- Network → netcfg-rules.md, nic-standard.md, network-reach-watchdog.md, wake-on-lan.md, win-ssh-vs-mcp.md
- OBS boxes → obs-box-baseline.md, obs-box-baseline-win.md, obs-box-gpu-perf.md, obs-box-xfce.md, obs-box-panel.md, obs-launch-paths.md, obs-backup-retention.md, display-hotplug.md, rig-awake.md, power-cut.md, ps-log-byte-safety-extraction.md
- strih → strih-linux-provisioning.md, strih-session-apps.md, strih-operator.md, strih-cpu-map.md, strih-housekeeping.md, strih-dante-input.md, strih-pipewire-purge.md, strih-egress-pacing.md, strih-log-read.md, strih-autorecord-coupling.md, strih-recordings-keep.md, recording-verdict-on-strih-snv.md
- stream → stream-box-linux.md, stream-development-scene.md, stream-headphone-monitor.md, stream-operator-audio.md, stream-output-verdict.md, stream-output-stuck-watchdog.md, srt-tap-safety.md
- imag notebook and projection → imag-nb-provisioning.md, imag-obs-supervision.md, imag-display-path.md, imag-power-envelope.md, imag-record-encoder.md, imag-leg-report-only.md, imag-offline-ack.md, imag-ndi-active-set-policy.md, imag-ssh-remote-tool-preflight.md, obs-drm-output.md, obs-projector-vsync.md, projection-tap-tear-detect.md, drm-latency-measurement.md
- Graphics PC → resolume-cg-obs.md, cg-chain-verify.md, cg-overlay-preflight.md
- Genlock buffer → genlock-per-second-grid.md, genlock-n1-pin-derived-depth.md, genlock-n2-grid-conveyor.md, genlock-conveyor-jitter-budget.md, genlock-fifo-relabel.md, genlock-fifo-limit-cycle-diagnosis.md, genlock-hold-collapse-diagnosis.md, genlock-wall-step.md, genlock-settle-wait.md, genlock-render-tick-pin.md, arrival-floor-decompose.md, multi-source-window.md
- Genlock deploy, status, contract → genlock-fleet-deploy.md, genlock-lock-facet.md, genlock-lock-indicator.md, genlock-sender-contract.md, jitter-audit-parser.md, program-render-audit.md
- Changing OBS or NDI sources → distroav-receiver-lifecycle.md, obs-ws-lockdown-writes.md
- NDI names and discovery → ndi-discovery.md, ndi-name-recovery.md, ndi-portmap-watchdog.md
- Audio path → audio-clock-map.md, genlock-audio-pairing.md, genlock-audio-buffering-floor.md, program-audio-guard.md, program-audio-loss-path.md, audio-quality-measurement.md, asrc-bench-harness.md, asrc-residual-floor.md, vban-rate.md, vban-receiver-bench.md, obs-vban-pacing.md, obs-vban-receive.md
- Sound against picture → av-sync-dock-linux.md, av-sync-dock-twin-harness-testing.md, qpsk-marker-demod.md, av-audio-silent-discriminator.md, av-step-upstream-detector.md, avsync-monitoring.md, measurement-eq.md, qr-align.md, phase-sync-calibrator-testing.md, lipsync-cross-check-fold.md, lipsync-drm-playback.md
- E2E run and reports → recording-e2e-cleanup-composition.md, e2e-production-load.md, measurement-clip.md, recordings-retention.md, e2e-discord-report.md, e2e-failure-alert.md, youtube-leg-e2e-stage.md, youtube-leg-verdict.md, av-soak.md, av-restart-matrix.md
- E2E verdicts → genlock-session-continuity.md, frozen-cam-received-gate.md, self-heal-frozen-leg-attribution.md, gap-metric-reconciliation.md, residual-churn-attribution.md, missing-slot-pixels.md, switch-in-transient.md, cold-cut-gate.md, spread-threshold-consumers.md, e2e-latency-gate.md, optical-undecodable-floor-report-only.md, mv-skew-measurement.md
- Watchdogs: how to write one → watchdog-common.md, watchdog-notify-dedup.md, wedge-watchdog-pattern.md, dev1-systemd-user-unit-hardening.md, drift-guard-log-parsers.md
- Watchdogs: the existing ones → bundle-state-watchdog.md, bundle-state-gather-latency.md, obs-liveness-render-signal.md, obs-loss-watchdog.md, obs-handles-watchdog.md, render-freeze-watchdog.md, cadence-watchdog.md, mv-fps-watchdog.md, audio-lag-watchdog.md, audio-mixer-watchdog.md, program-audio-rx-watchdog.md, measurement-audio-watchdog.md

Older CLAUDE.md text: `.claude/rules-reference/claude-md-2026-12.md`
