//! #1259: a PowerShell command sent over ssh goes as `-EncodedCommand` (base64 of UTF-16LE), because cmd.exe,
//! the default shell of Win32-OpenSSH, mangles the quotes and pipes of a plain `-Command "..."`. These check the
//! shared helper `scripts/lib/ps-encoded.sh`. The Python sites of scripts/rig-health-audit.py are covered by
//! tests/python/test_rig_health_audit_encoded_1259.py, because Python cannot source a bash lib.

use std::path::PathBuf;
use std::process::Command;

fn manifest_dir() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR"))
}

/// Source `script_rel` and run `call`, returning its stdout.
fn stdout_of(script_rel: &str, call: &str) -> String {
    let script = manifest_dir().join(script_rel);
    let bash = format!("set -uo pipefail\n. \"{}\"\n{}\n", script.display(), call);
    let out = Command::new("bash")
        .arg("-c")
        .arg(&bash)
        .output()
        .expect("run bash");
    String::from_utf8_lossy(&out.stdout).trim().to_string()
}

#[test]
fn ps_encoded_command_round_trips_arbitrary_powershell_1259() {
    let sample =
        "gc (gci $env:APPDATA\\x | sort LastWriteTime | select -last 1).FullName -Tail 400";
    let inv = stdout_of(
        "scripts/lib/ps-encoded.sh",
        &format!("ps_encoded_command '{sample}'"),
    );
    assert!(
        !inv.is_empty(),
        "#1259: ps_encoded_command must print a base64 blob (the shared helper is missing/empty)"
    );
    let decoded = Command::new("bash")
        .arg("-c")
        .arg(format!(
            "printf '%s' '{inv}' | base64 -d | iconv -f UTF-16LE -t UTF-8"
        ))
        .output()
        .expect("decode");
    let back = String::from_utf8_lossy(&decoded.stdout).to_string();
    assert_eq!(
        back, sample,
        "#1259: ps_encoded_command must base64-UTF16LE-encode its input so it round-trips exactly \
         (pipes/$/backslashes carried through)."
    );
}

#[test]
fn ps_clamp_numeric_guards_the_tail_count_1259() {
    // A bare non-negative integer passes through; empty / non-digit / negative / decimal -> default.
    // This is the guard the 5 watchdogs apply to $OBS_LOG_TAIL before it enters the encoded payload.
    let cases = [
        ("800", "1200", "800"),
        ("", "1200", "1200"),
        ("800; Remove-Item C:\\evil", "1200", "1200"),
        ("-5", "1200", "1200"),
        ("12.5", "1200", "1200"),
    ];
    for (val, def, want) in cases {
        let got = stdout_of(
            "scripts/lib/ps-encoded.sh",
            &format!("ps_clamp_numeric '{val}' {def}"),
        );
        assert_eq!(
            got, want,
            "ps_clamp_numeric '{val}' {def} must clamp to {want}"
        );
    }
}
