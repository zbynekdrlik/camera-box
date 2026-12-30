//! #328 — recording-e2e.sh cleanup() must FREE the cam capture devices even if OBS teardown hangs.
//!
//! ## The bug (RUN_ID 312001)
//!
//! The #312 all-cambox run hung ~28 min on `obs_phase2.py prod-scene --host <stream>`; on SIGINT
//! the cleanup trap ran `obs_phase2.py teardown --host <stream>` which ALSO hung on the same stream
//! WS path. Because the OBS teardown ran BEFORE — and with no bound — the cam restore, the trap
//! never reached the cam1 device restore, so cam1's `/tmp/camera-box-burn-*` binary kept holding
//! /dev/video0 and the prod camera-box crash-looped ("Device or resource busy"). A stuck OBS op
//! must NEVER leave a cam box's capture device held.
//!
//! ## The fix these tests lock (static read of the shell script — no rig, no ssh)
//!
//! cleanup() (1) runs the cam1/cam2 DEVICE restore FIRST, before the OBS record-stop/teardown, so
//! freeing /dev/video0 is never gated behind a hung OBS op, and (2) wraps every blocking
//! obs_phase2/obs_burn_filter invocation in `timeout` so even a hung OBS op cannot block the trap.
//! Same PURE-string model as tests/harness_rig_test_dropin_cleanup.rs: read the real script, assert
//! ordering + structure.

/// Pure regex-behavior lock (no rig, no ssh): the widened pattern matches BOTH real target forms
/// (cam1's plain `camera-box-burn-<run_id>` AND the camname-infixed
/// `camera-box-burn-<camname>-<run_id>`) while STILL not matching the literal invoking pkill
/// argument text itself -- preserving the #626 self-match fix (immediately after the hyphen in
/// the invoking text is the regex's own `[` bracket character, never a letter or digit).
#[test]
fn widened_pattern_matches_both_burn_naming_forms_but_not_the_invoking_command() {
    use std::io::Write;
    use std::process::{Command, Stdio};
    let matches = |haystack: &str| -> bool {
        let mut child = Command::new("grep")
            .arg("-qE")
            .arg("camera-box-burn-[a-z0-9]")
            .stdin(Stdio::piped())
            .spawn()
            .expect("spawn grep");
        child
            .stdin
            .take()
            .expect("grep stdin")
            .write_all(haystack.as_bytes())
            .expect("write to grep stdin");
        child.wait().expect("wait for grep").success()
    };
    assert!(
        matches("root 123 /tmp/camera-box-burn-1783530925"),
        "cam1's plain form must match"
    );
    assert!(
        matches("root 123 /tmp/camera-box-burn-cam3-1783530925"),
        "cam3/4/5/6/cam2's camname-infixed form must match"
    );
    assert!(
        !matches("pkill -9 -f 'camera-box-burn-[a-z0-9]' 2>/dev/null"),
        "the pattern must NOT self-match the invoking pkill argument's own literal text \
         (the #626 self-match property must be preserved by the widened pattern)"
    );
}
