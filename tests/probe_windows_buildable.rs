//! #193 — the recording decode runs ON the box that holds the recording, never downloaded to slow dev1
//! (the root of the download + OOM #187 + disk-drain), so CI must publish a Windows recording-verdict.
//!
//! Issue 1599: the program is the pinned vstack release's, built and tested for Windows there. The
//! `windows-probe` job proves its sha256 and that it runs on Windows.

use std::fs;

fn read(p: &str) -> String {
    let path = format!("{}/{}", env!("CARGO_MANIFEST_DIR"), p);
    fs::read_to_string(&path).unwrap_or_else(|e| panic!("read {path}: {e}"))
}

/// The `probe-tools-windows-amd64` artifact is the one the harness uploads to the stream box to decode
/// the recording in place (#193). A structural guard on ci.yml so the job can't be silently dropped.
#[test]
fn ci_publishes_the_windows_probe_artifact() {
    let ci = read(".github/workflows/ci.yml");
    assert!(
        ci.contains("probe-tools-windows-amd64"),
        "#193: ci.yml must upload the `probe-tools-windows-amd64` artifact (the Windows \
         recording-verdict the harness runs ON stream.lan)."
    );
    assert!(
        ci.contains("recording-verdict") && ci.contains("windows"),
        "#193: ci.yml must run recording-verdict on a Windows runner."
    );
    // issue 1599: the programs are the pinned release's, proven by sha256.
    assert!(
        ci.contains("capture_release_fetch . windows dist-win"),
        "issue 1599: the Windows job must publish the pinned Windows tools."
    );
}
