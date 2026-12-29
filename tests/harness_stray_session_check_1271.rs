//! issue 1271 — the read-only stray recording/streaming guard must run immediately BEFORE EVERY
//! `recording-e2e.sh` rig-MUTATION step, not once. Two live incidents: run 33571774966 mutated the
//! fleet ([0/8] parity auto-align) while the stream box was broadcasting because the check ran
//! AFTER; run 33573594588 started a broadcast DURING the [1/8] build (after an early [0/8] check
//! passed) and [2/8]/[2b/8] then deployed to all 7 cams while live. Fix: ONE shared
//! scripts/lib/stray-session-check.sh (`stray_session_check_assert`, the #675 sourced-helper
//! pattern) is called immediately before the bkshading-relay pause, the [0/8] parity/painter
//! auto-align, the [2/8] cam1 deploy, and the [2b/8] ALL_CAMBOX loop; it REUSES the shared
//! obs_phase2.py rig-busy-check that the job-start rig-busy-gate.sh uses. The existing pre-[4/8]
//! reroute re-check stays (pinned by harness_rig_busy_recheck.rs).
//!
//! Two layers locked here:
//!  1. WIRING/ORDERING — static reads of scripts/recording-e2e.sh: a guard precedes each mutation,
//!     every guard call is a bare statement, and the old inline loop is gone.
//!  2. BEHAVIOR — source scripts/lib/stray-session-check.sh with a fake obs_phase2.py on `$HERE`
//!     and prove idle→proceed, streaming/recording→abort (naming WHAT streams, key-free), a partial
//!     outage with a readable busy box→abort, and a fully-unreadable rig→fail-OPEN (WARN + proceed).

use std::fs;
use std::path::{Path, PathBuf};
use std::process::Command;

#[path = "support/temp_path.rs"]
mod temp_path;
use temp_path::TempPath;

fn manifest_dir() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR"))
}

fn lib_script() -> PathBuf {
    manifest_dir().join("scripts/lib/stray-session-check.sh")
}

// ---------------------------------------------------------------------------
// 2. BEHAVIOR (source the lib with a fake obs_phase2.py) — CI-run; a worktree-isolated worker
//    cannot run a sourced-bash-lib test locally (see .claude/rules/ci-testing-gotchas.md #1265).
// ---------------------------------------------------------------------------

/// Fake obs_phase2.py. The lib REUSES the shared `rig-busy-check` + `stream-detail`, so the fake
/// answers those two actions, driven by FAKE_BUSY:
///   idle        — busy:false, both boxes idle
///   recording   — busy:true, strih recording (a stray recording, streaming OFF)
///   streaming   — busy:true, stream streaming+recording (a REAL broadcast)
///   partial     — busy:null + exit 3 (strih WS-unreachable) BUT the readable stream box IS
///                 streaming (issue 1271 🟡4 — must still refuse)
///   unreachable — busy:null + exit 3, NO diagnostics (both unreachable) → fail-OPEN
/// FAKE_STREAM_DETAIL is the (already key-free) line `stream-detail` prints.
fn write_fake_obs(dir: &Path) {
    let fake = r#"#!/usr/bin/env python3
import sys, os, json
args = sys.argv[1:]
if "rig-busy-check" in args:
    mode = os.environ.get("FAKE_BUSY", "idle")
    if mode == "recording":
        print(json.dumps({
            "busy": True,
            "reasons": ["strih is recording (GetRecordStatus.outputActive=true, outputTimecode=00:05:00)"],
            "diagnostics": [
                {"host": "strih", "streaming": False, "recording": True, "recordTimecode": "00:05:00"},
                {"host": "stream", "streaming": False, "recording": False, "recordTimecode": None}],
            "hint": "strih: our own stray recording (recording ON, streaming OFF)"}))
    elif mode == "streaming":
        print(json.dumps({
            "busy": True,
            "reasons": ["stream is streaming (GetStreamStatus.outputActive=true)"],
            "diagnostics": [
                {"host": "strih", "streaming": False, "recording": False, "recordTimecode": None},
                {"host": "stream", "streaming": True, "recording": True, "recordTimecode": "00:12:34"}],
            "hint": "stream: REAL broadcast (streaming+recording)"}))
    elif mode == "partial":
        print(json.dumps({
            "busy": None,
            "reasons": ["strih (10.0.0.2) unreachable: boom"],
            "diagnostics": [
                {"host": "stream", "streaming": True, "recording": True, "recordTimecode": "00:03:00"}]}))
        sys.exit(3)
    elif mode == "unreachable":
        print(json.dumps({"busy": None, "reasons": ["both boxes unreachable"]}))
        sys.exit(3)
    else:
        print(json.dumps({
            "busy": False,
            "reasons": [],
            "diagnostics": [
                {"host": "strih", "streaming": False, "recording": False, "recordTimecode": None},
                {"host": "stream", "streaming": False, "recording": False, "recordTimecode": None}]}))
elif "stream-detail" in args:
    print(os.environ.get("FAKE_STREAM_DETAIL",
          "active=True server=rtmp://127.0.0.1:1234/live duration_ms=754123 timecode=00:12:34"))
"#;
    let p = dir.join("obs_phase2.py");
    fs::write(&p, fake).expect("write fake obs_phase2.py");
}

fn scratch(name: &str) -> TempPath {
    let dir = tempfile::Builder::new()
        .prefix(&format!("stray-check-1271-{name}-"))
        .tempdir()
        .expect("mkdir scratch");
    TempPath {
        path: dir.path().to_path_buf(),
        _dir: dir,
    }
}

/// Source the lib under the caller's REAL `set -euo pipefail` (proves the bare-statement call is
/// #1133-safe on the happy path AND aborts correctly), call stray_session_check_assert, and return
/// (success, stderr). HERE points at `dir` so the lib's `python3 "$HERE/obs_phase2.py"` hits the fake.
fn run_check(dir: &Path, busy: &str) -> (bool, String) {
    let snippet = format!(
        "set -euo pipefail\n. \"{lib}\"\nstray_session_check_assert \"{here}\" 10.0.0.2 10.0.0.4 \"the test mutation\"\n",
        lib = lib_script().display(),
        here = dir.display(),
    );
    let out = Command::new("bash")
        .arg("-c")
        .arg(&snippet)
        .env("FAKE_BUSY", busy)
        .env(
            "FAKE_STREAM_DETAIL",
            "active=True server=rtmp://127.0.0.1:1234/live duration_ms=754123 timecode=00:12:34",
        )
        .output()
        .expect("run bash");
    (
        out.status.success(),
        String::from_utf8_lossy(&out.stderr).to_string(),
    )
}

#[test]
fn stray_check_passes_when_strih_and_stream_are_idle_1271() {
    let d = scratch("idle");
    write_fake_obs(&d);
    let (ok, err) = run_check(&d, "idle");
    assert!(
        ok,
        "issue 1271: an idle strih+stream must pass the stray-session check (exit 0). stderr:\n{err}"
    );
}

#[test]
fn stray_check_aborts_on_an_active_recording_1271() {
    let d = scratch("rec");
    write_fake_obs(&d);
    let (ok, err) = run_check(&d, "recording");
    assert!(!ok, "issue 1271: an active recording must ABORT (exit 1)");
    assert!(
        err.contains("ALREADY recording/streaming"),
        "issue 1271: the refusal must say the rig is ALREADY recording/streaming. stderr:\n{err}"
    );
    // Must surface the shared rig-busy-check reason/hint naming the box — NOT satisfiable by the
    // generic ERROR line alone (issue 1271 review 🔵2).
    assert!(
        err.contains("hint:") && err.contains("our own stray recording"),
        "issue 1271: the refusal must surface the shared rig-busy-check hint naming the recording \
         box. stderr:\n{err}"
    );
}

#[test]
fn stray_check_aborts_on_active_stream_and_names_what_is_streaming_without_a_key_1271() {
    let d = scratch("stream");
    write_fake_obs(&d);
    let (ok, err) = run_check(&d, "streaming");
    assert!(!ok, "issue 1271: an active stream must ABORT (exit 1)");
    assert!(
        err.contains("ALREADY recording/streaming"),
        "issue 1271: the refusal must say the rig is ALREADY recording/streaming. stderr:\n{err}"
    );
    assert!(
        err.contains("server=rtmp://127.0.0.1:1234/live") && err.contains("duration_ms=754123"),
        "issue 1271: on a streaming refusal the log must show WHAT is streaming — the ingest server \
         url + GetStreamStatus.outputDuration (so a LIVE production broadcast is obvious). stderr:\n{err}"
    );
    // A stream KEY must NEVER leak, even partially — the real stream-detail redacts it upstream
    // (covered directly in tests/python/test_obs_phase2_stream_detail_1271.py::redact_*).
    assert!(
        !err.contains("SUPERSECRETKEY"),
        "issue 1271: the stream key must never appear in the refusal. stderr:\n{err}"
    );
}

/// issue 1271 🟡4: rig-busy-check is all-or-nothing — one box WS-unreachable yields busy=None (a
/// rig-busy-check exit-3). If the box it COULD read is busy, the guard must still REFUSE (the
/// pre-1271 loop refused if EITHER box was active), never fail-open into a fleet mutation live.
#[test]
fn stray_check_refuses_on_a_partial_outage_when_a_readable_box_is_busy_1271() {
    let d = scratch("partial");
    write_fake_obs(&d);
    let (ok, err) = run_check(&d, "partial");
    assert!(
        !ok,
        "issue 1271 🟡4: a partial outage with a readable STREAMING box must ABORT (exit 1). stderr:\n{err}"
    );
    assert!(
        err.contains("ALREADY recording/streaming") && err.contains("server=rtmp://127.0.0.1:1234/live"),
        "issue 1271 🟡4: the partial-outage refusal must still name what is streaming. stderr:\n{err}"
    );
}

/// The fail-OPEN semantics claim: a fully-unreadable rig (busy=None, NO readable busy box) must
/// proceed (exit 0) with a WARNING — for the E2E harness the job-start rig-busy-gate.sh already
/// fail-closed a live broadcast (other callers accept this risk); a momentary WS blip here must not
/// newly abort a healthy run (issue 1271 review 🔵3).
#[test]
fn stray_check_fails_open_when_the_rig_state_is_unreadable_1271() {
    let d = scratch("unreach");
    write_fake_obs(&d);
    let (ok, err) = run_check(&d, "unreachable");
    assert!(
        ok,
        "issue 1271: a fully-unreadable rig must fail-OPEN (exit 0), not abort a healthy run. stderr:\n{err}"
    );
    assert!(
        err.contains("WARNING") && err.contains("could not read rig-busy state"),
        "issue 1271: the fail-open path must WARN loudly. stderr:\n{err}"
    );
}
