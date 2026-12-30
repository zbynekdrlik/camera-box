#!/usr/bin/env bash
# airuleset:script-ok source-only pure-function file (no side effects), mirrors the sibling
# scripts/lib/ndi-alive.sh convention which is also `set -euo pipefail`-free for the same reason.
#
# scripts/lib/capture-rate-guard.sh — shared "capture-delivery-rate defective" journal signal
# (#656 prevention item 2).
#
# The appliance's OWN capture loop (vstack:av/capture/src/capture_rate_health.rs + its vstack:cambox/src/main.rs call site)
# already logs a WARN naming #656 once a camera's captured fps has sustained a deviation from
# its negotiated capture rate (>1% for most grabber models; #685 widens this to >9% for
# ShadowCast 2 specifically, since that model's own USB output clock free-runs even against its
# own HDMI input, producing a characteristic quantized-rate wobble that isn't a real defect) for
# CAPTURE_RATE_WARN_WINDOWS (6) consecutive 5s report windows — the exact #656 root cause (cam1's
# ShadowCast 2 silently delivering ~64fps instead of its negotiated 60.000fps, producing a
# persistent ~4Hz content-duplicate judder that was only caught after the fact via tick-pattern
# archaeology on a full recording). Rather than re-deriving the fps math a SECOND time in bash (a
# copy that could drift from the Rust decision, including the per-model tolerance), this preflight
# simply GREPS the source camera's recent journal for that WARN (the grep pattern below matches on
# the "#656 capture-delivery-rate DEFECTIVE" substring only — it does not care which tolerance
# fired it) before a doomed 30-minute E2E run gets kicked off.
#
# Source-only: this file defines pure functions and performs no side effects on its own.

# capture_rate_journalctl_cmd INVOCATION_ID [LINES] -> the REMOTE journalctl command text that
# reads ONLY the CURRENT vcapture.service process instance's log lines (scoped via
# _SYSTEMD_INVOCATION_ID), falling back to the OLD unscoped "-u camera-box -n LINES" form when
# INVOCATION_ID is empty (systemctl show failed/unavailable -- never silently skip the whole
# preflight just because the invocation id couldn't be read). LINES defaults to 200 (the original
# recording-e2e.sh call site passes only the invocation id and is unaffected by this default).
#
# WHY (#693): `journalctl -u <unit>` spans ACROSS service restarts -- it is NOT scoped to the
# CURRENTLY RUNNING process. Live-diagnosed 2026-07-11: cam1's vcapture.service was bounced by
# an earlier gate run's routine cleanup() restart; the OLD process instance's #656 DEFECTIVE WARN
# (logged 2s BEFORE the restart) was still inside the NEW instance's "-n 200" lookback window and
# false-failed the preflight even though the new process's own captured rate was already healthy
# (59.8-59.9fps, confirmed live). Same journal-freshness bug class already fixed for DanteSync
# journal reads (#550/#591/#595/#607, and #686 today) -- a journal-window check with no
# freshness/process-instance boundary can read a stale line and false-fail a currently-healthy
# node. `_SYSTEMD_INVOCATION_ID=<uuid>` (the running unit's own InvocationID, from `systemctl show
# -p InvocationID --value camera-box`) restricts journalctl to ONLY that exact process instance's
# lines -- a WARN from a killed prior instance can never leak into the lookback window again.
#
# #694: deploy-fleet.sh / verify-device.sh / upgrade-fleet-ndi.sh have the SAME exposure but read
# 200- or 300-line windows for their own emit-ok/FATAL/acceptance checks -- the optional LINES arg
# lets every caller reuse this ONE scoped builder instead of duplicating the scoping logic per
# script with a hardcoded line count.
#
# Pure string builder (no ssh, no I/O) -- the caller substitutes INVOCATION_ID (already resolved
# over ssh) locally, so this is directly unit-testable without a live rig.
capture_rate_journalctl_cmd() {
  local invocation_id="${1:-}" lines="${2:-200}"
  if [ -n "$invocation_id" ]; then
    printf 'journalctl _SYSTEMD_INVOCATION_ID=%s --no-pager -n %s 2>/dev/null' "$invocation_id" "$lines"
  else
    printf 'journalctl -u vcapture --no-pager -n %s 2>/dev/null' "$lines"
  fi
}

