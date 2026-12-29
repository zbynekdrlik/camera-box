//! #703 — the required merge gate must ACTUALLY COMPUTE the zero-loss/A/V verdict, never just
//! print a plan and `exit 0`. This file locks the fix's four pieces (behavioral where possible,
//! structural where a live rig/ssh would otherwise be needed — same discipline as the rest of
//! this repo's harness test suite):
//!
//! 1. `scripts/lib/win-ssh-exec.sh` — the shared ssh/scp helpers (PowerShell `-EncodedCommand`
//!    base64/UTF-16LE encoding is a PURE function, tested behaviorally with no network).
//! 2. `scripts/recording-verdict-on-strih.sh` / `-on-stream.sh` — the new `--execute` mode that
//!    ACTUALLY ssh/scp's instead of only printing a plan (opt-in; default behavior unchanged).
//! 3. `scripts/recording-e2e.sh` — `E2E_EXECUTE_VERDICT=1` wiring: fail loud on a missing
//!    `WIN_VERDICT_EXE_LOCAL`, launch strih+stream extracts in PARALLEL (backgrounded), wait for
//!    both, then ACTUALLY RUN the merge and make the script's own exit code the merge's exit
//!    code (never a bare `exit 0` once real execution happened).
//! 4. `.github/workflows/full-path-e2e.yml` — the Windows-artifact fetch step, `E2E_EXECUTE_VERDICT`
//!    wired into the recording step's env, the fail-closed structural guard (verdict JSON exists
//!    + `overall_pass=true`), and the artifact-upload path scoped to THIS run's own RUN_ID.

use std::fs;
use std::path::PathBuf;
use std::process::Command;

fn manifest_dir() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR"))
}

fn read(rel: &str) -> String {
    let path = manifest_dir().join(rel);
    fs::read_to_string(&path).unwrap_or_else(|e| panic!("read {}: {e}", path.display()))
}

// ---------------------------------------------------------------------------------------------
// scripts/lib/win-ssh-exec.sh
// ---------------------------------------------------------------------------------------------

#[test]
fn win_ssh_exec_lib_exists_and_defines_the_expected_helpers() {
    let s = read("scripts/lib/win-ssh-exec.sh");
    for func in [
        "win_ssh_ps_encoded_command",
        "win_ssh_run",
        "win_ssh_download",
    ] {
        assert!(
            s.contains(&format!("{func}()")),
            "#703: scripts/lib/win-ssh-exec.sh must define {func}()"
        );
    }
    // sshpass/ssh/scp — not a win-* MCP directive (this lib EXECUTES, it never prints a plan).
    assert!(
        s.contains("sshpass"),
        "#703: must use sshpass (targets.md password auth)"
    );
    assert!(
        !s.contains("FileUpload") && !s.contains("FileDownload"),
        "#703: win-ssh-exec.sh executes directly — it must never print an MCP plan directive"
    );
}

/// The library must be safely sourceable with NO side effects (no network call, no exit) — the
/// per-box scripts source it unconditionally at file scope, even when only being sourced by a
/// test to call `build_onbox_command`.
#[test]
fn win_ssh_exec_lib_is_sourceable_without_side_effects() {
    let out = Command::new("bash")
        .arg("-c")
        .arg(". \"$1\"; echo SOURCED_OK")
        .arg("bash")
        .arg(manifest_dir().join("scripts/lib/win-ssh-exec.sh"))
        .output()
        .expect("source win-ssh-exec.sh");
    assert!(
        out.status.success(),
        "#703: sourcing win-ssh-exec.sh must not error: stderr={}",
        String::from_utf8_lossy(&out.stderr)
    );
    assert!(String::from_utf8_lossy(&out.stdout).contains("SOURCED_OK"));
}

/// `win_ssh_scp_source_path` — live-CI-run-discovered bug (2026-07-11, first real EXECUTE-mode
/// dispatch of this PR's own fix): `scp user@host:'C:\camera-box\...\x.json' dest` fails "No
/// such file or directory" even though the file genuinely exists on the box (live-reproduced on
/// strih); the IDENTICAL file via forward slashes (`C:/camera-box/.../x.json`) downloads fine.
/// win_ssh_download must convert backslashes before building the scp remote spec.
#[test]
fn win_ssh_scp_source_path_converts_backslashes_to_forward_slashes() {
    let out = Command::new("bash")
        .arg("-c")
        .arg(". \"$1\"; win_ssh_scp_source_path \"$2\"")
        .arg("bash")
        .arg(manifest_dir().join("scripts/lib/win-ssh-exec.sh"))
        .arg(r"C:\camera-box\verdict-out\strih-partial-12345.json")
        .output()
        .expect("run win_ssh_scp_source_path");
    assert!(out.status.success());
    assert_eq!(
        String::from_utf8_lossy(&out.stdout).trim(),
        "C:/camera-box/verdict-out/strih-partial-12345.json",
        "#703: win_ssh_scp_source_path must convert every backslash to a forward slash (the \
         live-verified scp-download fix)"
    );
}

#[test]
fn win_ssh_download_uses_the_converted_scp_source_path() {
    let s = read("scripts/lib/win-ssh-exec.sh");
    {
        let func = "win_ssh_download()";
        let fn_start = s
            .find(func)
            .unwrap_or_else(|| panic!("#703: {func} must be defined"));
        let fn_end = s[fn_start..]
            .find("\n}\n")
            .map(|i| fn_start + i)
            .unwrap_or_else(|| panic!("#703: {func} must have a closing brace"));
        let body = &s[fn_start..fn_end];
        assert!(
            body.contains("win_ssh_scp_source_path"),
            "#703: {func} must convert the remote path via win_ssh_scp_source_path before \
             building the scp remote spec (the live-verified backslash-download fix): {body}"
        );
    }
}

/// `win_ssh_ps_encoded_command` — the PowerShell `-EncodedCommand` base64/UTF-16LE encoder. Pure
/// string function, no network. Round-trips (decoded with the SAME `base64`/`iconv` coreutils
/// the production path relies on, not a Rust base64 crate — avoids adding a new dependency for
/// one test and exercises the exact tool chain that matters) to reproduce the EXACT original
/// command text, including a Windows path with a SPACE and embedded quotes (the documented
/// three-layer quoting hazard this function exists to sidestep).
#[test]
fn win_ssh_ps_encoded_command_round_trips_utf16le_base64() {
    let ps_cmd = r#"$env:RUST_LOG="info"; & "C:\camera-box\recording-verdict.exe" "--strih" "D:\_REC\2026-07-10 17-10-31.mkv""#;
    let out = Command::new("bash")
        .arg("-c")
        .arg(
            ". \"$1\"; enc=\"$(win_ssh_ps_encoded_command \"$2\")\"; \
             printf '%s' \"$enc\" | base64 -d | iconv -f UTF-16LE -t UTF-8",
        )
        .arg("bash")
        .arg(manifest_dir().join("scripts/lib/win-ssh-exec.sh"))
        .arg(ps_cmd)
        .output()
        .expect("run + round-trip win_ssh_ps_encoded_command");
    assert!(
        out.status.success(),
        "win_ssh_ps_encoded_command round-trip failed: {}",
        String::from_utf8_lossy(&out.stderr)
    );
    let decoded = String::from_utf8_lossy(&out.stdout);
    assert_eq!(
        decoded, ps_cmd,
        "#703: the EncodedCommand round-trip must reproduce the exact original PowerShell text \
         (including the space-bearing path) — this is a REPRESENTATIVE on-box command shape \
         (win_ssh_ps_encoded_command itself never inspects the text it encodes; issue 1260 \
         later added a PriorityClass statement to the REAL build_onbox_command output, which \
         this fixture intentionally leaves out to keep this test scoped to the encoder alone)"
    );
}
