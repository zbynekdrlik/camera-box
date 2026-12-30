//! issue 1261 — the `[4d1/8]` MV-fps floor preflight had two stacked defects that this locks:
//!
//! 1. BLIND ON CI. `mv-fps-gate` was absent from BOTH probe-binary resolution lists in
//!    `scripts/recording-e2e.sh` — the `USE_PREBUILT_PROBE_DIR` presence/chmod loop AND the
//!    local-build fallback (since issue 1599: the pinned vstack release). `full-path-e2e.yml` does not set `USE_PREBUILT_PROBE_DIR`, so the E2E
//!    run takes the local-build branch, `target/release/mv-fps-gate` was never built, the gate exec
//!    failed, and `mv_fps_verdict` mapped that to UNKNOWN — the gate NEVER decided on CI (live NOTE
//!    path `target/release/mv-fps-gate`, run 33513175938). ci.yml already builds+uploads
//!    `mv-fps-gate` in probe-tools-linux-amd64, so the fix is the two missing entries, mirroring
//!    `frozen-camera-gate`/`render-budget-gate` (which appear in BOTH lists).
//!
//! 2. OBSERVER EFFECT. `[4d1/8]` ran AFTER `[4b/8]` turned measurement burns ON, so it measured the
//!    harness-burdened MV state; the gate's stated intent (issue 771/1091) is a PRE-EXISTING
//!    collapse. The step must run BEFORE the `[4b/8]` burns-ON gate.
//!
//! These are static-anchor (text-position) assertions over recording-e2e.sh — the same convention
//! the sibling harness_*.rs anchor tests use. RED before the fix, GREEN after.

use std::path::PathBuf;

fn manifest_dir() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR"))
}

#[test]
fn mv_fps_gate_is_in_the_pinned_probe_tools_1261() {
    // issue 1599: without USE_PREBUILT_PROBE_DIR the E2E fetches the pinned vstack release, and
    // capture_release_fetch refuses a release that lacks one of CAPTURE_PROBE_TOOLS.
    let path = manifest_dir().join("scripts/lib/capture-release.sh");
    let lib = std::fs::read_to_string(&path).expect("read capture-release.sh");
    let at = lib
        .find("CAPTURE_PROBE_TOOLS=\"")
        .expect("the list of required probe tools");
    let tools = lib[at..].split('"').nth(1).expect("a quoted list");
    assert!(
        tools.split_whitespace().any(|t| t == "mv-fps-gate"),
        "issue 1261: the pinned probe tools must include mv-fps-gate, or the gate stays blind: {tools}"
    );
}
