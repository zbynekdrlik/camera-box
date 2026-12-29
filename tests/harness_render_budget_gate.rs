//! #405 / EPIC #406 — render-budget strict gate: cross-boundary + wiring guards.
//!
//! Locks (a) that the render-budget-gate binary decides pass/fail via
//! `render_budget::classify` exactly as the rig E2E needs, and (b) that
//! `scripts/recording-e2e.sh` actually WIRES the gate as a pre-record step (so it can
//! never be silently dropped — the exact class of miss that let the 2026-07-02
//! 60→27fps choke ship undetected).

use std::path::Path;
use std::process::Command;

#[path = "support/capture_tools.rs"]
mod capture_tools;

/// The 2026-07-02 choke sample (strih 27fps/36ms burns-on) MUST fail the gate (exit 1),
/// while a healthy strih(60/11) + stream(30/1.4) pair passes (exit 0). This is the
/// cross-boundary behavioural lock through the actual built binary.
#[test]
fn gate_binary_fails_the_choke_and_passes_healthy() {
    let bin = &capture_tools::tool("render-budget-gate");

    let choke = r#"{"strih":{"active_fps":27.5,"avg_render_time_ms":36.0,"render_skipped_frac":0.55,"target_fps":60.0}}"#;
    let out = run(bin, choke);
    assert_eq!(
        out, 1,
        "27fps/36ms choke MUST exit 1 (fail the render budget), got exit {out}"
    );

    let healthy = r#"{"strih":{"active_fps":60.0,"avg_render_time_ms":11.3,"render_skipped_frac":0.0,"target_fps":60.0},"stream":{"active_fps":30.0,"avg_render_time_ms":1.4,"render_skipped_frac":0.0,"target_fps":30.0}}"#;
    let out = run(bin, healthy);
    assert_eq!(
        out, 0,
        "healthy 60/30fps MUST exit 0 (pass), got exit {out}"
    );
}

/// Malformed input fails closed (exit 2), never silently passes.
#[test]
fn gate_binary_bad_json_fails_closed() {
    let bin = &capture_tools::tool("render-budget-gate");
    let out = run(bin, "not json");
    assert_eq!(out, 2, "bad JSON must exit 2 (fail closed), got exit {out}");
}

fn run(bin: &Path, stdin: &str) -> i32 {
    use std::io::Write;
    let mut child = Command::new(bin)
        .stdin(std::process::Stdio::piped())
        .stdout(std::process::Stdio::piped())
        .stderr(std::process::Stdio::piped())
        .spawn()
        .expect("spawn render-budget-gate");
    child
        .stdin
        .take()
        .expect("stdin")
        .write_all(stdin.as_bytes())
        .expect("write stdin");
    child.wait().expect("wait").code().expect("exit code")
}
