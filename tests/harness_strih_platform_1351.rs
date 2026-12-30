//! issue 1351 — after the M4 cut-over (strih role moved from the Windows STRIH-SNV PC to the
//! Linux notebook strih-snv, 10.77.9.202, `strih-obs.service` on GNOME/Wayland), the full-path E2E
//! gate must learn a per-box strih PLATFORM (`scripts/lib/strih-platform.sh`) and branch its two
//! Windows-only touch-points in `scripts/recording-e2e.sh`: the `[0/8]` obs64/AHK
//! session-visibility gate, and the `[8/8a]` strih record-extraction path (a NEW Linux sibling,
//! `scripts/recording-verdict-on-strih-snv.sh`, mirroring recording-verdict-on-imag.sh's
//! always-execute plain-ssh shape). The Windows path stays byte-identical (parallel-run
//! tolerant) — this file's negative-anchor tests pin that.
//!
//! Design-by: main (issue 1351, comment 5751246658) — Approach 1.

use std::path::PathBuf;
use std::process::Command;
#[path = "support/snv_facts.rs"]
mod snv_facts;
use snv_facts::snv;

fn manifest_dir() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR"))
}

fn lib_script() -> PathBuf {
    let s = manifest_dir().join("scripts/lib/strih-platform.sh");
    assert!(s.exists(), "{} not found", s.display());
    s
}

/// Run `body` with extra env vars set, source the lib, return stdout.
fn run_sourced_env(body: &str, envs: &[(&str, &str)]) -> std::process::Output {
    let harness = format!("set -uo pipefail\n. \"$SCRIPT\"\n{body}");
    let mut cmd = Command::new("bash");
    cmd.arg("-c").arg(&harness).env("SCRIPT", lib_script());
    for (k, v) in envs {
        cmd.env(k, v);
    }
    cmd.output().expect("failed to run bash harness")
}

// ================================================================================================
// strih_platform — pure resolver.
// ================================================================================================

#[test]
fn strih_lx_ip_resolves_to_linux() {
    let out = run_sourced_env(&snv("strih_platform @STRIH_SNV@"), &[]);
    assert!(out.status.success());
    assert_eq!(String::from_utf8_lossy(&out.stdout), "linux");
}

#[test]
fn an_unknown_host_defaults_to_windows() {
    let out = run_sourced_env("strih_platform 10.77.9.99", &[]);
    assert!(out.status.success());
    assert_eq!(String::from_utf8_lossy(&out.stdout), "windows");
}

#[test]
fn empty_host_defaults_to_windows() {
    let out = run_sourced_env("strih_platform ''", &[]);
    assert!(out.status.success());
    assert_eq!(String::from_utf8_lossy(&out.stdout), "windows");
}

#[test]
fn strih_platform_env_override_wins_even_for_the_lx_ip() {
    // an explicit STRIH_PLATFORM=windows must win outright, even against the known strih-snv IP —
    // this is the escape hatch for testing/rollback the design calls for.
    let out = run_sourced_env(
        &snv("strih_platform @STRIH_SNV@"),
        &[("STRIH_PLATFORM", "windows")],
    );
    assert!(out.status.success());
    assert_eq!(String::from_utf8_lossy(&out.stdout), "windows");
}

#[test]
fn strih_platform_env_override_can_force_linux_for_any_host() {
    let out = run_sourced_env("strih_platform 10.77.9.99", &[("STRIH_PLATFORM", "linux")]);
    assert!(out.status.success());
    assert_eq!(String::from_utf8_lossy(&out.stdout), "linux");
}

#[test]
fn a_garbage_env_value_is_ignored_never_aborts_a_live_run() {
    // A typo'd env value must fall through to the normal host-based resolution, never abort.
    let out = run_sourced_env(
        &snv("strih_platform @STRIH_SNV@"),
        &[("STRIH_PLATFORM", "bogus")],
    );
    assert!(
        out.status.success(),
        "a garbage STRIH_PLATFORM value must never abort: {:?}",
        String::from_utf8_lossy(&out.stderr)
    );
    assert_eq!(String::from_utf8_lossy(&out.stdout), "linux");
}

#[test]
fn strih_lx_host_env_can_repoint_the_known_linux_address() {
    let out = run_sourced_env(
        "strih_platform 10.99.99.99",
        &[("STRIH_LX_HOST", "10.99.99.99")],
    );
    assert!(out.status.success());
    assert_eq!(String::from_utf8_lossy(&out.stdout), "linux");
}
