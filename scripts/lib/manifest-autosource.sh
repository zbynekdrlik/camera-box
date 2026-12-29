#!/usr/bin/env bash
# airuleset:script-ok source-only lib (defines pure functions only, no top-level statements) --
# same source-only convention as scripts/lib/bundle-state-selfheal.sh / cbox-burn-log-persist.sh:
# sourcing this file runs it in the CALLER's shell, so `set -euo pipefail` here would leak into the
# caller (recording-e2e.sh, whose [0/8] gate MUST survive a failed per-box fetch). The caller owns
# its own strict mode; every function here is best-effort and returns 0.
#
# scripts/lib/manifest-autosource.sh -- #1082: make the [0/8] version-integrity gate's byte facet a
# genuine POINTER to CI truth. #770 wired the byte-vs-manifest COMPARE + the Windows on-box gather
# but left the marker (GENLOCK_BUILD_SHA.txt) as the only cross-box signal; this lib supplies the two
# deferred live-side pieces:
#   1. AUTO-SOURCE each box's CI-authoritative BUNDLE_MANIFEST for its OWN marker SHA X
#      (imag: linux-genlock.yml / obs-genlock-linux-x86_64 -- the setup-imag.sh recipe; the Windows
#      FAST/FULL pair went with camera-box's own Windows build, issue 1505), so the gate compares
#      DEPLOYED bytes against the build the marker claims, closing the WHOLESALE-wrong-bundle case.
#   2. GATHER imag's deployed .so sha256s over ssh (imag is NOT a --win-state bundle-state box; its
#      bytes have no other path into the gate) for the new --imag-bytes facet.
#
# ALL best-effort: a fetch/gather failure yields "" so the caller OMITS the arg. What an omitted arg
# means is the GATE's call: the imag byte facet (ENFORCED since #1100) and the Linux boxes'
# linux_so_bytes row (issue 1474) read it as UNKNOWN and refuse. `gh run download` + the imag ssh gather are isolated behind
# env-overridable command seams (MANIFEST_AUTOSOURCE_CMD, #836 executable-fixture) so the whole path
# is offline-testable with no gh/ssh/network (tests/harness_manifest_autosource_1082.rs).

# linux_obs_box_byte_paths -> issue 1474: the files of the strih-variant linux bundle (the one
# setup-strih.sh installs into /usr on strih-snv, stream-snv, strih-pp, stream-pp) whose bytes carry
# our code, manifest-relative, one per line: libobs (the genlock core), the frontend API, DistroAV,
# obs-vban, the A/V-sync dock, and the frontend itself (bin/obs). The ONE list: the gather hashes
# exactly these and the gate's linux_so_bytes row requires every one of them.
linux_obs_box_byte_paths() {
  printf '%s\n' lib/x86_64-linux-gnu/libobs.so.30 lib/x86_64-linux-gnu/libobs-frontend-api.so.30 \
    lib/x86_64-linux-gnu/obs-plugins/distroav.so lib/x86_64-linux-gnu/obs-plugins/obs-vban.so \
    lib/x86_64-linux-gnu/obs-plugins/obs-audio-video-sync-dock.so bin/obs
}

# linux_obs_box_bundle_artifact -> the linux-genlock.yml artifact a setup-strih box is deployed from
# (deploy-genlock-fleet.sh's fleet_linux_bundle_artifact_for, pinned equal by the issue-1474 test), so
# the gate grades the box against the manifest of the bundle the deploy installed.
linux_obs_box_bundle_artifact() {
  echo obs-genlock-linux-x86_64-strih
}

# manifest_autosource_state_has_key FILE KEY -> exit 0 iff the flat JSON state FILE carries KEY with a
# NON-EMPTY string value. The Windows manifest auto-source gates on this for obs_dll_sha256: supplying
# a manifest when the box does NOT yet report the deployed obs.dll sha would flip obs_dll_sha256 to
# UNKNOWN (drift-guard compare of a manifest sha vs an empty observed) -> a spurious gate-blocking
# refuse. So the auto-source stays fully dormant until the #770 on-box byte gather is live (the
# ENFORCE precondition). An empty value ("obs_dll_sha256":"") must NOT count as reported.
manifest_autosource_state_has_key() {
  local file="$1" key="$2"
  [ -f "$file" ] || return 1
  grep -qE "\"${key}\"[[:space:]]*:[[:space:]]*\"[^\"]" "$file" 2>/dev/null
}
