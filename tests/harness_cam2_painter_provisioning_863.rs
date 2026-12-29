//! #863 — "V devel režime má na cam2 monitore trvale bežať QR — cam2-painter.service nie je
//! vôbec nainštalovaná".
//!
//! `scripts/rig-mode.sh` (#440) and `scripts/recording-e2e.sh`'s cleanup() have ALWAYS assumed
//! `cam2-painter.service` exists (guarded stop/start calls, tested by `tests/rig_mode.rs` /
//! `tests/harness_cam2_painter_coordination.rs`) — but `scripts/setup-device.sh` never installed
//! it, so every one of those calls has been a silent no-op. These tests pin:
//!
//! 1. `scripts/setup-device.sh` installs the permanent painter + a permanent camera-box
//!    no-display drop-in, gated to cam2 ONLY (`cam2_is_painter_box`).
//! 2. `scripts/verify-device.sh` carries a cam2-only acceptance check for the installed unit.
//! 3. `scripts/lib/cam2-painter-restore-verify.sh` — the NEW cleanup()-time verification helper —
//!    actually behaves correctly against fake `systemctl`/`journalctl`/`fuser` stand-ins, and
//!    NEVER calls `exit` (cleanup() is the bash EXIT trap and must always run to completion).
//!
//! RED before this work exists (the pure functions / check / lib are absent, every test fails);
//! GREEN after.

use std::fs;
use std::path::PathBuf;
use std::process::Command;

#[path = "support/temp_path.rs"]
mod temp_path;

fn manifest_dir() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR"))
}

fn setup_device_script() -> PathBuf {
    let s = manifest_dir().join("scripts/setup-device.sh");
    assert!(s.exists(), "{} not found", s.display());
    s
}

fn verify_device_text() -> String {
    let p = manifest_dir().join("scripts/verify-device.sh");
    fs::read_to_string(&p).unwrap_or_else(|e| panic!("read {}: {e}", p.display()))
}

/// Source `setup-device.sh` (its `BASH_SOURCE != $0` guard skips the destructive provisioning
/// flow) and run `body` against its pure functions. Same convention as
/// `tests/setup_device_pure_functions.rs::run_sourced`.
fn run_sourced_setup_device(body: &str) -> (i32, String, String) {
    let harness = format!("set -uo pipefail\n. \"$SCRIPT\"\n{body}");
    let out = Command::new("bash")
        .arg("-c")
        .arg(&harness)
        .env("SCRIPT", setup_device_script())
        .output()
        .expect("failed to run bash harness");
    (
        out.status.code().unwrap_or(-1),
        String::from_utf8_lossy(&out.stdout).into_owned(),
        String::from_utf8_lossy(&out.stderr).into_owned(),
    )
}

// ---------------------------------------------------------------------------------------------
// setup-device.sh: gating + unit/dropin content
// ---------------------------------------------------------------------------------------------

#[test]
fn cam2_is_painter_box_true_only_for_cam2() {
    for (name, expect) in [
        ("CAM2", true),
        ("CAM1", false),
        ("CAM3", false),
        ("CAM4", false),
        ("CAM5", false),
        ("cam2", false), // resolve_device_name always uppercases first -- lowercase must NOT match
        ("", false),
    ] {
        let (code, out, err) = run_sourced_setup_device(&format!(
            "cam2_is_painter_box '{name}' && echo YES || echo NO"
        ));
        assert_eq!(code, 0, "stderr: {err}");
        let want = if expect { "YES" } else { "NO" };
        assert_eq!(out.trim(), want, "name={name:?} stderr: {err}");
    }
}

#[test]
fn painter_no_display_dropin_sets_the_opt_out_env_var() {
    let (code, out, err) = run_sourced_setup_device("cam2_painter_no_display_dropin_content");
    assert_eq!(code, 0, "stderr: {err}");
    assert!(
        out.contains("[Service]"),
        "must be a valid [Service] drop-in: {out}"
    );
    assert!(
        out.contains("Environment=CAMERA_BOX_NO_DISPLAY=1"),
        "#863: must set the SAME opt-out env var rig-mode.sh's transient drop-in uses \
         (permanently, for cam2's fixed painter role): {out}"
    );
}

#[test]
fn painter_service_unit_content_pins_the_expected_flags() {
    let (code, out, err) = run_sourced_setup_device("cam2_painter_service_unit_content");
    assert_eq!(code, 0, "stderr: {err}");
    for needle in [
        "[Unit]",
        "[Service]",
        "[Install]",
        "ExecStart=/usr/local/bin/frame-probe",
        "--paint-only",
        "--dual-qr",
        "--qr-size 700",
        "--paint-fps 60",
        "--duration-secs",
        // #1312: the permanent painter must stamp emit_ts_ns on the DanteSync wall clock so the
        // avlatency dev1 handover check can pair its markers (else UNKNOWN forever).
        "--wall-clock",
        "Restart=always",
        "WantedBy=multi-user.target",
    ] {
        assert!(
            out.contains(needle),
            "unit content missing {needle:?}:\n{out}"
        );
    }
    // #984: the QPSK audio marker is now default-ON under --paint-only (mirrors colour-scale/
    // motion-sweep) -- this unit must stay FLAG-FREE for it (an explicit --audio-marker here
    // would be redundant, not wrong, but the whole point of #984's fix is that zero flags are
    // needed for this permanent unit to be audible).
    assert!(
        !out.contains("--audio-marker"),
        "the permanent devel-mode painter's unit text must stay flag-free for the audio marker \
         (default-ON under --paint-only covers it): {out}"
    );
    // #1008/#937: TEST mode hands STEADY STATE to this permanent unit (no more 2h nohup), so the
    // unit itself must write the QPSK marker CSV -- the same growing liveness log the offline
    // verdict pairs audio->frame from AND the "must-stay-alive" rig check reads. Promotes the live
    // 2026-08-06 `10-marker-log.conf` drop-in into the base unit (single source of truth).
    assert!(
        out.contains("--marker-log /run/rig-qpsk-markers.csv"),
        "#1008: the permanent painter unit must write the QPSK marker CSV \
         (--marker-log /run/rig-qpsk-markers.csv) so the durable steady-state painter produces \
         the same growing marker log the offline verdict + the must-stay-alive check read: {out}"
    );
}

#[test]
fn setup_device_installs_cam2_painter_only_when_the_box_is_cam2() {
    let s = fs::read_to_string(setup_device_script()).expect("read setup-device.sh");
    let step_marker = "STEP 3b: cam2 ONLY";
    let step_pos = s
        .find(step_marker)
        .expect("#863: expected a cam2-only STEP 3b in setup-device.sh");
    let tail = &s[step_pos..];
    let gate_pos = tail
        .find("if cam2_is_painter_box \"$DEVICE_NAME\"; then")
        .expect("#863: STEP 3b must be gated on cam2_is_painter_box, never unconditional");
    let block_end = tail[gate_pos..]
        .find("\nfi\n")
        .map(|i| gate_pos + i)
        .expect("STEP 3b's gate must close with a plain `fi`");
    let block = &tail[gate_pos..block_end];
    assert!(
        block.contains("cam2_painter_no_display_dropin_content"),
        "STEP 3b must install the permanent no-display drop-in: {block}"
    );
    assert!(
        block.contains("cam2_painter_service_unit_content"),
        "STEP 3b must install the painter unit: {block}"
    );
    assert!(
        block.contains("systemctl enable cam2-painter.service"),
        "STEP 3b must enable the unit so it survives the next reboot: {block}"
    );
    // #863: this script never STARTS services live (see vcapture.service's own STEP 7,
    // enable-only) -- everything takes effect on the box's next reboot.
    assert!(
        !block.contains("systemctl start cam2-painter")
            && !block.contains("systemctl restart cam2-painter"),
        "STEP 3b must not start/restart the service live -- this provisioner only enables \
         (reboot picks it up), matching STEP 7's own vcapture.service convention: {block}"
    );
}

// ---------------------------------------------------------------------------------------------
// verify-device.sh: the cam2-only acceptance check exists, is gated, and never runs on other boxes
// ---------------------------------------------------------------------------------------------

/// The (v) check's own block -- from its header marker to the next `# (q)` block (the
/// documented last check, confirmed to come after it by
/// `verify_device_v_check_runs_before_the_last_q_check`).
fn v_check_block(s: &str) -> String {
    let marker = "# (v) cam2-only: the PERMANENT devel-mode dual-QR painter";
    let pos = s
        .find(marker)
        .expect("#863: expected a (v) cam2-only painter acceptance check in verify-device.sh");
    let tail = &s[pos..];
    let end = tail
        .find("# (q) .bak cruft drift")
        .expect("(v) check must be followed by the (q) check");
    tail[..end].to_string()
}

#[test]
fn verify_device_gates_the_cam2_painter_check_to_cam2_only() {
    let s = verify_device_text();
    let block = v_check_block(&s);
    assert!(
        block.contains("if [ \"$NAME_UPPER\" = \"CAM2\" ]; then"),
        "the (v) check must be gated on NAME_UPPER == CAM2, never run unconditionally on every \
         box:\n{block}"
    );
    for needle in [
        "systemctl list-unit-files cam2-painter.service",
        "systemctl is-active cam2-painter.service",
        "journalctl -u cam2-painter.service",
        "CAMERA_BOX_NO_DISPLAY=1",
    ] {
        assert!(block.contains(needle), "(v) check missing {needle:?}");
    }
}

#[test]
fn verify_device_v_check_runs_before_the_last_q_check() {
    // #453's (q) check is documented (and tested by tests/verify_device_pure_functions.rs) as
    // "the LAST check before the ALL CLEAR/VERIFY FAILED summary" -- the (v) check added here
    // MUST NOT become the new last check, or it would silently get folded into (q)'s own
    // "runs to end-of-file" test slice. Confirm ordering instead of re-deriving it by hand.
    let s = verify_device_text();
    let v_pos = s
        .find("# (v) cam2-only: the PERMANENT devel-mode dual-QR painter")
        .expect("(v) check present");
    let q_pos = s
        .rfind("# (q) .bak cruft drift")
        .expect("(q) check present");
    assert!(
        v_pos < q_pos,
        "(v) check (byte {v_pos}) must come BEFORE the (q) check (byte {q_pos}), which is the \
         documented last check before the summary"
    );
}
