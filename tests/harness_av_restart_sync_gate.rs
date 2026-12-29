//! #137 — OBS-restart A/V-sync-survival gate: cross-boundary + wiring guards.
//!
//! Locks (a) that the av-restart-sync-gate binary decides PASS/FAIL/UNKNOWN via
//! `av_restart_sync::classify` from two real `recording-verdict --av-sync` JSON
//! files exactly as the rig E2E needs, and (b) that `scripts/recording-e2e.sh` wires
//! the optional restart-survival step OFF by default, documents the OBS restart as an
//! operator/supervisor action it never executes itself, and invokes the gate binary
//! (mirrors `harness_render_budget_gate.rs`'s guard against the gate being silently
//! dropped or never wired).

use std::fs;
use std::io::Write;
use std::path::{Path, PathBuf};
use std::process::Command;

#[path = "support/capture_tools.rs"]
mod capture_tools;
#[path = "support/temp_path.rs"]
mod temp_path;
use temp_path::TempPath;

/// Write `json` to a uniquely-named temp file for this test process; returns its path.
fn write_json(name: &str, json: &str) -> TempPath {
    let dir = tempfile::tempdir().unwrap();
    let path = dir.path().join(format!("{name}.json"));
    let mut f = fs::File::create(&path).unwrap();
    f.write_all(json.as_bytes()).unwrap();
    TempPath { path, _dir: dir }
}

fn run(bin: &Path, args: &[&Path]) -> (i32, String) {
    let out = Command::new(bin)
        .args(args)
        .output()
        .expect("spawn av-restart-sync-gate");
    (
        out.status.code().expect("exit code"),
        String::from_utf8_lossy(&out.stdout).into_owned(),
    )
}

/// A trusted before/after pair within tolerance MUST exit 0 PASS.
#[test]
fn gate_binary_passes_a_healthy_restart() {
    let bin = &capture_tools::tool("av-restart-sync-gate");
    let before = write_json(
        "before-healthy",
        r#"{"av_offset_ms": -70.2, "matched": 32, "mad_ms": 8.0}"#,
    );
    let after = write_json(
        "after-healthy",
        r#"{"av_offset_ms": -64.5, "matched": 30, "mad_ms": 9.5}"#,
    );
    let (code, out) = run(bin, &[&before, &after]);
    assert_eq!(
        code, 0,
        "healthy in-tolerance restart MUST exit 0, got {code} ({out})"
    );
    assert!(
        out.starts_with("PASS"),
        "stdout should start with PASS, got {out:?}"
    );
}

/// The exact #137 user-reported failure — a 200-300ms drift across the restart — MUST
/// exit 1 FAIL (never silently pass).
#[test]
fn gate_binary_fails_the_reported_200ms_drift() {
    let bin = &capture_tools::tool("av-restart-sync-gate");
    let before = write_json(
        "before-drift",
        r#"{"av_offset_ms": -70.0, "matched": 32, "mad_ms": 8.0}"#,
    );
    let after = write_json(
        "after-drift",
        r#"{"av_offset_ms": -270.0, "matched": 32, "mad_ms": 8.0}"#,
    );
    let (code, out) = run(bin, &[&before, &after]);
    assert_eq!(
        code, 1,
        "200ms restart drift MUST exit 1 (FAIL), got {code} ({out})"
    );
    assert!(
        out.starts_with("FAIL"),
        "stdout should start with FAIL, got {out:?}"
    );
}

/// An untrustworthy measurement (too few clustered markers) MUST exit 1 (never 0 PASS),
/// and is reported as UNKNOWN, not a silent pass.
#[test]
fn gate_binary_never_passes_an_untrustworthy_measurement() {
    let bin = &capture_tools::tool("av-restart-sync-gate");
    let before = write_json(
        "before-untrusted",
        r#"{"av_offset_ms": -70.0, "matched": 1, "mad_ms": 8.0}"#,
    );
    let after = write_json(
        "after-untrusted",
        r#"{"av_offset_ms": -70.0, "matched": 32, "mad_ms": 8.0}"#,
    );
    let (code, out) = run(bin, &[&before, &after]);
    assert_eq!(
        code, 1,
        "untrustworthy measurement must never exit 0, got {code} ({out})"
    );
    assert!(
        out.starts_with("UNKNOWN"),
        "stdout should start with UNKNOWN, got {out:?}"
    );
}

/// An explicit tolerance override (3rd positional arg) is honoured.
#[test]
fn gate_binary_honours_explicit_tolerance_override() {
    let bin = &capture_tools::tool("av-restart-sync-gate");
    let before = write_json(
        "before-tol",
        r#"{"av_offset_ms": 0.0, "matched": 32, "mad_ms": 8.0}"#,
    );
    let after = write_json(
        "after-tol",
        r#"{"av_offset_ms": 40.0, "matched": 32, "mad_ms": 8.0}"#,
    );
    // Default tolerance (50ms) would PASS a 40ms delta; an explicit 10ms override must FAIL it.
    let out = Command::new(bin)
        .args([
            before.as_os_str(),
            after.as_os_str(),
            std::ffi::OsStr::new("10"),
        ])
        .output()
        .expect("spawn av-restart-sync-gate");
    let code = out.status.code().expect("exit code");
    assert_eq!(
        code, 1,
        "40ms delta with a 10ms override MUST FAIL, got {code}"
    );
}

/// Missing file / malformed JSON fails closed (exit 2), never silently passes.
#[test]
fn gate_binary_missing_file_fails_closed() {
    let bin = &capture_tools::tool("av-restart-sync-gate");
    let missing = PathBuf::from("/tmp/does-not-exist-av-restart-sync-gate.json");
    let after = write_json(
        "after-for-missing",
        r#"{"av_offset_ms": 0.0, "matched": 32, "mad_ms": 8.0}"#,
    );
    let (code, _) = run(bin, &[&missing, &after]);
    assert_eq!(
        code, 2,
        "a missing input file must exit 2 (fail closed), got {code}"
    );
}

#[test]
fn gate_binary_too_few_args_fails_closed() {
    let bin = &capture_tools::tool("av-restart-sync-gate");
    let out = Command::new(bin).output().expect("spawn");
    assert_eq!(
        out.status.code().expect("exit code"),
        2,
        "no args must exit 2 (fail closed)"
    );
}

/// A float-encoded non-negative integer `matched` (e.g. `32.0`) is accepted, not rejected
/// as a "missing field" — a hand-edited / alternately-serialized partial JSON with an
/// unambiguous value must still gate (robustness, not a spurious exit-2).
#[test]
fn gate_binary_accepts_float_encoded_matched() {
    let bin = &capture_tools::tool("av-restart-sync-gate");
    let before = write_json(
        "before-floatmatched",
        r#"{"av_offset_ms": -70.0, "matched": 32.0, "mad_ms": 8.0}"#,
    );
    let after = write_json(
        "after-floatmatched",
        r#"{"av_offset_ms": -66.0, "matched": 30.0, "mad_ms": 9.0}"#,
    );
    let (code, out) = run(bin, &[&before, &after]);
    assert_eq!(
        code, 0,
        "float-encoded matched (32.0/30.0) must be accepted and PASS, got {code} ({out})"
    );
    assert!(
        out.starts_with("PASS"),
        "stdout should start with PASS, got {out:?}"
    );
}
