//! #758 [0/8]/[1/8] preflight — two more items the user demanded after finding the fused gate
//! caught neither an imag render regression nor a missing MV render-divisor capability BEFORE
//! burning a run ("ako to ze to nezachytili preflight testy!!!! — because they didn't exist"):
//!
//! 1. imag RENDER-HEALTH: with the Multiview projector verified OPEN (the earlier #758 item),
//!    the PROGRAM compositor must still hold its OWN 60fps frame budget BEFORE any recording
//!    starts. Reuses the EXISTING #405 `render-budget-gate.py` + `render-budget-gate` Rust
//!    binary (`render_budget::classify`) rather than inventing a parallel threshold — its own
//!    60fps calibration (2fps tolerance, 1000/60≈16.67ms budget) already IS the "activeFps >= 58
//!    / averageFrameRenderTime < 16.7ms" bar from the spec. Checked across SEVERAL independent
//!    windows (never one averaged window) so a transient dip cannot be averaged away.
//! 2. MV render-DIVISOR CAPABILITY (a #756 follow-up item): whether the deployed imag frontend
//!    binary was actually built with the #276/#278 multiview render-divisor decouple symbol
//!    (`obs_display_set_render_divisor`) — the same read-only `nm -D -u` check
//!    `scripts/setup-imag.sh` already runs at provisioning time (#499). Originally WARN-only (a
//!    believed "known gap": the log-marker grep this ticket's original investigation used found
//!    zero #276/#278/divisor/multiview lines — but no such log line has EVER existed anywhere in
//!    the vendored source, so that was never real evidence). **#756 (2026-07-15) flipped this to
//!    FAIL-by-default**: a direct `nm -D -u` against the live imag frontend proves the symbol
//!    genuinely IS referenced — see `tests/harness_projector_count_756.rs` for the full
//!    investigation (the real render-health defect was 7 stray accumulated Multiview/Program
//!    projector windows, unrelated to the divisor mechanism itself, also fixed there).
//!    `IMAG_DIVISOR_CAPABILITY_FAIL` now defaults to `"1"`.
//! 3. imag STUDIO MODE must be OFF (a live finding discovered WHILE proving item 1 against the
//!    real rig): Studio Mode must be ON on EVERY broadcast box, imag included (user hard rule
//!    2026-07-15 — without Studio the multiview Preview cell is dead). `obs_phase2.py
//!    ensure-studio-mode-on` ALWAYS (idempotently) turns it ON on imag before render-health is
//!    measured, so the measurement reflects the PRODUCTION state (this INVERTS the former #758
//!    force-OFF step: the old Studio-ON render collapse was the pre-#767 distroav.so receiver
//!    churn, fixed by the keep-alive build — imag measures 60fps/1.8ms with Studio ON now).
//!
//! Structural, source-text assertions (same discipline as the rest of this repo's harness suite
//! — see tests/harness_e2e_execute_verdict_703.rs) since both items are read-only preflight
//! probes against LIVE OBS-WS / a live imag SSH host that only the rig itself can exercise
//! end-to-end.

use std::fs;
use std::path::PathBuf;

fn manifest_dir() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR"))
}

#[test]
fn obs_phase2_defines_and_wires_ensure_studio_mode_on() {
    let s = fs::read_to_string(manifest_dir().join("scripts/obs_phase2.py"))
        .expect("read scripts/obs_phase2.py");
    assert!(
        s.contains("def ensure_studio_mode_on(a):"),
        "#767: obs_phase2.py must define ensure_studio_mode_on"
    );
    assert!(
        s.contains("\"ensure-studio-mode-on\": ensure_studio_mode_on"),
        "#767: ensure_studio_mode_on must be wired into the subcommand dispatch table"
    );
    assert!(
        s.contains("GetStudioModeEnabled") && s.contains("SetStudioModeEnabled"),
        "#767: ensure_studio_mode_on must read THEN conditionally set Studio Mode (idempotent, \
         never an unconditional write)"
    );
}
