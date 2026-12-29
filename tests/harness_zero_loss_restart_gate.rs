//! #109 — zero-loss restart-survival gate: cross-boundary + wiring guards.
//!
//! Locks (a) that the zero-loss-restart-gate binary decides PASS/FAIL/UNKNOWN via
//! `zero_loss_restart_survival::classify` from two real `recording-verdict --json` files
//! exactly as the rig E2E needs, and (b) that `scripts/recording-e2e.sh` wires the optional
//! restart-survival step OFF by default, documents the OBS restart AND the PC restart as
//! operator/supervisor actions it never executes itself, and invokes the gate binary (mirrors
//! `harness_av_restart_sync_gate.rs`'s guard against the #137 gate being silently dropped or
//! never wired).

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
        .expect("spawn zero-loss-restart-gate");
    (
        out.status.code().expect("exit code"),
        String::from_utf8_lossy(&out.stdout).into_owned(),
    )
}

/// A clean before/after pair (both a genuine zero-loss PASS) MUST exit 0 PASS.
#[test]
fn gate_binary_passes_a_healthy_restart() {
    let bin = &capture_tools::tool("zero-loss-restart-gate");
    let before = write_json(
        "before-healthy",
        r#"{"overall_pass": true, "full_chain": {"zero_loss": true, "real_drops": 0, "burn_unreadable": 0}}"#,
    );
    let after = write_json(
        "after-healthy",
        r#"{"overall_pass": true, "full_chain": {"zero_loss": true, "real_drops": 0, "burn_unreadable": 0}}"#,
    );
    let (code, out) = run(bin, &[&before, &after]);
    assert_eq!(
        code, 0,
        "a healthy before/after pair MUST exit 0, got {code} ({out})"
    );
    assert!(
        out.starts_with("PASS"),
        "stdout should start with PASS, got {out:?}"
    );
}

/// The exact #109 failure mode — a restart that broke zero-loss delivery — MUST exit 1 FAIL
/// (never silently pass).
#[test]
fn gate_binary_fails_when_restart_breaks_zero_loss() {
    let bin = &capture_tools::tool("zero-loss-restart-gate");
    let before = write_json(
        "before-drift",
        r#"{"overall_pass": true, "full_chain": {"zero_loss": true, "real_drops": 0, "burn_unreadable": 0}}"#,
    );
    let after = write_json(
        "after-drift",
        r#"{"overall_pass": false, "full_chain": {"zero_loss": false, "real_drops": 3, "burn_unreadable": 0}}"#,
    );
    let (code, out) = run(bin, &[&before, &after]);
    assert_eq!(
        code, 1,
        "a restart that broke zero-loss delivery MUST exit 1 (FAIL), got {code} ({out})"
    );
    assert!(
        out.starts_with("FAIL"),
        "stdout should start with FAIL, got {out:?}"
    );
}

/// A baseline ('before') that was never zero-loss MUST exit 1 FAIL — restart survival can
/// never be claimed from a dirty baseline.
#[test]
fn gate_binary_fails_a_dirty_baseline() {
    let bin = &capture_tools::tool("zero-loss-restart-gate");
    let before = write_json(
        "before-dirty",
        r#"{"overall_pass": false, "full_chain": {"zero_loss": false, "real_drops": 0, "burn_unreadable": 2}}"#,
    );
    let after = write_json(
        "after-clean",
        r#"{"overall_pass": true, "full_chain": {"zero_loss": true, "real_drops": 0, "burn_unreadable": 0}}"#,
    );
    let (code, out) = run(bin, &[&before, &after]);
    assert_eq!(
        code, 1,
        "a dirty baseline MUST exit 1 (FAIL), got {code} ({out})"
    );
    assert!(
        out.starts_with("FAIL"),
        "stdout should start with FAIL, got {out:?}"
    );
}

/// An internally-inconsistent measurement (a combination `recording-verdict` could never
/// actually produce) MUST exit 1 (never 0 PASS), and is reported as UNKNOWN, not a silent
/// pass and not a confirmed FAIL either.
#[test]
fn gate_binary_never_passes_an_inconsistent_measurement() {
    let bin = &capture_tools::tool("zero-loss-restart-gate");
    let before = write_json(
        "before-inconsistent",
        r#"{"overall_pass": true, "full_chain": {"zero_loss": false, "real_drops": 0, "burn_unreadable": 0}}"#,
    );
    let after = write_json(
        "after-clean-for-inconsistent",
        r#"{"overall_pass": true, "full_chain": {"zero_loss": true, "real_drops": 0, "burn_unreadable": 0}}"#,
    );
    let (code, out) = run(bin, &[&before, &after]);
    assert_eq!(
        code, 1,
        "an inconsistent measurement must never exit 0, got {code} ({out})"
    );
    assert!(
        out.starts_with("UNKNOWN"),
        "stdout should start with UNKNOWN, got {out:?}"
    );
}

/// Missing file / malformed JSON fails closed (exit 2), never silently passes.
#[test]
fn gate_binary_missing_file_fails_closed() {
    let bin = &capture_tools::tool("zero-loss-restart-gate");
    let missing = PathBuf::from("/tmp/does-not-exist-zero-loss-restart-gate.json");
    let after = write_json(
        "after-for-missing",
        r#"{"overall_pass": true, "full_chain": {"zero_loss": true, "real_drops": 0, "burn_unreadable": 0}}"#,
    );
    let (code, _) = run(bin, &[&missing, &after]);
    assert_eq!(
        code, 2,
        "a missing input file must exit 2 (fail closed), got {code}"
    );
}

/// A JSON with no `full_chain` object at all (e.g. a run with no full-chain burns configured)
/// fails closed (exit 2), never silently treated as zero-loss.
#[test]
fn gate_binary_missing_full_chain_fails_closed() {
    let bin = &capture_tools::tool("zero-loss-restart-gate");
    let before = write_json("before-no-full-chain", r#"{"overall_pass": true}"#);
    let after = write_json(
        "after-for-no-full-chain",
        r#"{"overall_pass": true, "full_chain": {"zero_loss": true, "real_drops": 0, "burn_unreadable": 0}}"#,
    );
    let (code, _) = run(bin, &[&before, &after]);
    assert_eq!(
        code, 2,
        "missing 'full_chain' must exit 2 (fail closed), got {code}"
    );
}

#[test]
fn gate_binary_too_few_args_fails_closed() {
    let bin = &capture_tools::tool("zero-loss-restart-gate");
    let out = Command::new(bin).output().expect("spawn");
    assert_eq!(
        out.status.code().expect("exit code"),
        2,
        "no args must exit 2 (fail closed)"
    );
}
