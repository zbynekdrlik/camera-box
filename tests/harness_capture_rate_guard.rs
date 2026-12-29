//! Regression guard for `scripts/lib/capture-rate-guard.sh` (#656 prevention item 2) — the
//! shared "source camera's captured fps has sustained a real rate defect" journal signal, and
//! its wiring into `scripts/recording-e2e.sh`'s preflight (before any deploy/record step, so a
//! doomed 30-minute E2E run is never even started against a defective grabber).

use std::path::PathBuf;
use std::process::Command;

fn lib_script() -> PathBuf {
    let p = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("scripts/lib/capture-rate-guard.sh");
    assert!(p.exists(), "{} not found", p.display());
    p
}

/// Source the shared lib and run `body`, returning stdout. Asserts the harness itself exited 0.
fn run_sourced(body: &str) -> String {
    let harness = format!("set -uo pipefail\n. \"$SCRIPT\"\n{body}");
    let out = Command::new("bash")
        .arg("-c")
        .arg(&harness)
        .env("SCRIPT", lib_script())
        .output()
        .expect("failed to run bash harness");
    assert!(
        out.status.success(),
        "sourced harness exited non-zero.\nstdout={:?}\nstderr={:?}",
        String::from_utf8_lossy(&out.stdout),
        String::from_utf8_lossy(&out.stderr)
    );
    String::from_utf8_lossy(&out.stdout).into_owned()
}

// ---------------------------------------------------------------------------------------------
// #693 — `journalctl -u vcapture -n 200` spans ACROSS service restarts (not scoped to the
// CURRENTLY RUNNING process). Live incident 2026-07-11: a routine cleanup() restart bounced
// cam1's vcapture.service; the OLD process instance's stale #656 DEFECTIVE WARN (logged 2s
// before the restart) was still inside the NEW instance's 200-line lookback and false-failed the
// required merge gate's preflight even though the new process's own captured rate was already
// healthy. Same journal-freshness bug class already fixed for DanteSync reads (#550/#591/#595/
// #607/#686). Fix: scope the read to the CURRENT process instance via
// `_SYSTEMD_INVOCATION_ID=<uuid>` (from `systemctl show -p InvocationID --value vcapture`).
// ---------------------------------------------------------------------------------------------

#[test]
fn capture_rate_journalctl_cmd_scopes_to_the_given_invocation_id() {
    let out = run_sourced("capture_rate_journalctl_cmd 'abc-123-def'");
    let cmd = out.trim();
    assert!(
        cmd.contains("_SYSTEMD_INVOCATION_ID=abc-123-def"),
        "#693: with a non-empty invocation id, the journalctl command must scope to it \
         (_SYSTEMD_INVOCATION_ID=<id>) so a stale line from a KILLED prior instance can never \
         leak into the lookback window. Got: {cmd}"
    );
    assert!(
        !cmd.contains("-u vcapture"),
        "#693: an invocation-id-scoped read must not ALSO use the unscoped -u camera-box form \
         (that would defeat the scoping). Got: {cmd}"
    );
}

#[test]
fn capture_rate_journalctl_cmd_falls_back_to_the_unscoped_unit_read_when_invocation_id_is_empty() {
    // systemctl show can fail/return empty (e.g. an older systemd, a transient SSH hiccup) --
    // never silently skip the WHOLE preflight just because the invocation id couldn't be read.
    let out = run_sourced("capture_rate_journalctl_cmd ''");
    let cmd = out.trim();
    assert!(
        cmd.contains("-u vcapture"),
        "#693: with an empty invocation id, must fall back to the original -u camera-box form \
         (never silently produce no command at all). Got: {cmd}"
    );
}

// ---------------------------------------------------------------------------------------------
// #694 — deploy-fleet.sh, verify-device.sh, and upgrade-fleet-ndi.sh have the SAME
// stale-journal-across-restart exposure #693 fixed for recording-e2e.sh's preflight, but each
// reads a DIFFERENT lookback window (200 or 300 lines) than the hardcoded "-n 200" this function
// originally emitted. Extend it with an optional LINES arg (default 200, so the existing
// recording-e2e.sh call site — which passes only the invocation id — is unaffected) so every
// caller can reuse ONE scoped-journalctl builder instead of duplicating the scoping logic.
// ---------------------------------------------------------------------------------------------

#[test]
fn capture_rate_journalctl_cmd_defaults_to_200_lines_when_lines_arg_omitted() {
    let out = run_sourced("capture_rate_journalctl_cmd 'abc-123'");
    let cmd = out.trim();
    assert!(
        cmd.contains("-n 200"),
        "#694: omitting the LINES arg must default to the original -n 200 behavior. Got: {cmd}"
    );
}

#[test]
fn capture_rate_journalctl_cmd_accepts_a_custom_line_count_scoped() {
    let out = run_sourced("capture_rate_journalctl_cmd 'abc-123' 300");
    let cmd = out.trim();
    assert!(
        cmd.contains("_SYSTEMD_INVOCATION_ID=abc-123"),
        "#694: a custom line count must not lose the invocation-id scoping. Got: {cmd}"
    );
    assert!(
        cmd.contains("-n 300"),
        "#694: passing 300 as the LINES arg must produce '-n 300', not the hardcoded default. \
         Got: {cmd}"
    );
    assert!(
        !cmd.contains("-n 200"),
        "#694: a custom line count must replace, not append to, the default. Got: {cmd}"
    );
}

#[test]
fn capture_rate_journalctl_cmd_accepts_a_custom_line_count_unscoped_fallback() {
    let out = run_sourced("capture_rate_journalctl_cmd '' 300");
    let cmd = out.trim();
    assert!(
        cmd.contains("-u vcapture"),
        "#694: an empty invocation id must still fall back to the unscoped -u camera-box form \
         even with a custom line count. Got: {cmd}"
    );
    assert!(
        cmd.contains("-n 300"),
        "#694: the unscoped fallback must also honor a custom line count. Got: {cmd}"
    );
}

#[test]
fn capture_rate_journalctl_cmd_output_is_valid_remote_shell() {
    let out = run_sourced("capture_rate_journalctl_cmd 'abc-123'");
    let checker = Command::new("bash")
        .arg("-n")
        .arg("-c")
        .arg(out.trim())
        .output()
        .expect("run bash -n");
    assert!(
        checker.status.success(),
        "#693: capture_rate_journalctl_cmd's output must be syntactically valid shell text"
    );
}
