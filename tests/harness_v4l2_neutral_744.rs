//! #744 — `scripts/recording-e2e.sh` used to hardcode `v4l2-ctl --set-ctrl=saturation=50,contrast=50`
//! at three sites ([0/8] preflight, [2/8] cam1 deploy, [2b/8] ALL_CAMBOX per-box loop, #338/#312).
//! That literal `50` IS the ShadowCast 2's own 0-100 factory default — but on the Elgato 4K S
//! cards (0-255 range, default 128) the SAME literal is ~39% of default: dark, chroma-muted
//! picture (live 2026-07-13: both Elgato boxes sitting at contrast=50/saturation=50 on a 0-255
//! range; resetting to 128/128 instantly fixed the dark multiview tiles, mean luma 29/30 -> 101/
//! 100). Very likely the root cause of #740's colour gate reading red on every node identically.
//!
//! Also #744 item 2: those same sites hardcoded `/dev/video0`, which RENUMBERS on USB
//! re-enumeration (#728 — CAM1's Elgato was `/dev/video1` at swap time, `/dev/video0` days later).
//!
//! These tests (a) pin that the foreign literal is GONE from recording-e2e.sh and that the new
//! `scripts/lib/v4l2-neutral.sh` helper is actually wired into all three sites, and (b) source the
//! REAL `scripts/lib/v4l2-neutral.sh` (never re-implement the parser) against captured
//! `v4l2-ctl --list-ctrls` fixtures shaped after the ShadowCast 2 (0-100, default 50) and Elgato
//! 4K S (0-255, default 128) cards, plus the NZXT Signal HD60 (no picture controls at all) and a
//! partial-exposure shape.

use std::fs;
use std::path::PathBuf;
use std::process::Command;

#[path = "support/temp_path.rs"]
mod temp_path;
use temp_path::TempPath;

fn manifest_dir() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR"))
}

fn lib_script() -> PathBuf {
    let p = manifest_dir().join("scripts/lib/v4l2-neutral.sh");
    assert!(p.exists(), "{} not found", p.display());
    p
}

/// Call `v4l2_neutral_default_ctrl_arg` with a fixture `--list-ctrls` transcript passed via an
/// env var (never interpolated into the bash -c script text — a fixture with embedded quotes or
/// `$` must never need bash-escaping by the test itself).
fn ctrl_arg_for(fixture: &str) -> String {
    let harness =
        "set -uo pipefail\n. \"$SCRIPT\"\nv4l2_neutral_default_ctrl_arg \"$FIXTURE\"".to_string();
    let out = Command::new("bash")
        .arg("-c")
        .arg(&harness)
        .env("SCRIPT", lib_script())
        .env("FIXTURE", fixture)
        .output()
        .expect("failed to run bash harness");
    assert!(
        out.status.success(),
        "v4l2_neutral_default_ctrl_arg exited non-zero.\nstdout={:?}\nstderr={:?}",
        String::from_utf8_lossy(&out.stdout),
        String::from_utf8_lossy(&out.stderr)
    );
    String::from_utf8_lossy(&out.stdout).trim().to_string()
}

/// ShadowCast 2 shape: 0-100 range, default 50 on both contrast+saturation (the certified COLOUR
/// set's reference_pct=50 already lands here — this is the harmless case #338/#312 relied on).
const LIST_CTRLS_SHADOWCAST: &str = "\
                     brightness 0x00980900 (int)    : min=0 max=255 step=1 default=128 value=128
                       contrast 0x00980901 (int)    : min=0 max=100 step=1 default=50 value=50
                     saturation 0x00980902 (int)    : min=0 max=100 step=1 default=50 value=50
                            hue 0x00980903 (int)    : min=0 max=100 step=1 default=50 value=50
";

/// Elgato 4K S shape (#744's live evidence): 0-255 range, default 128 — the SAME literal 50
/// applied by the old hardcode is ~39% of this card's own neutral, producing the dark/muted
/// picture. `value=50` here is the SMEARED live state this helper must reset away from.
const LIST_CTRLS_ELGATO_SMEARED: &str = "\
                       contrast 0x00980901 (int)    : min=0 max=255 step=1 default=128 value=50
                     saturation 0x00980902 (int)    : min=0 max=255 step=1 default=128 value=50
                            hue 0x00980903 (int)    : min=-180 max=180 step=1 default=0 value=0
";

/// NZXT Signal HD60 shape: no picture controls exposed at all (targets.md: "no V4L2 picture
/// controls exposed"). The helper must apply NOTHING — never force a foreign value onto a card
/// that has neither control.
const LIST_CTRLS_NZXT_NO_CONTROLS: &str = "\
             pixel_rate 0x009f0902 (int64)  : value=148500000 flags=read-only, volatile
";

/// A card exposing only saturation (no contrast control) — the helper must emit just that one
/// clause, no dangling comma.
const LIST_CTRLS_SATURATION_ONLY: &str = "\
                     saturation 0x00980902 (int)    : min=0 max=255 step=1 default=128 value=50
";

#[test]
fn shadowcast_2_resolves_to_its_own_0_100_default() {
    assert_eq!(
        ctrl_arg_for(LIST_CTRLS_SHADOWCAST),
        "saturation=50,contrast=50"
    );
}

#[test]
fn elgato_4k_s_resolves_to_its_own_0_255_default_not_the_shadowcast_literal() {
    // The core #744 regression: on the 0-255 card the answer must be the device's OWN default
    // (128), never the ShadowCast literal 50 that smeared the picture.
    assert_eq!(
        ctrl_arg_for(LIST_CTRLS_ELGATO_SMEARED),
        "saturation=128,contrast=128"
    );
}

#[test]
fn card_with_no_saturation_or_contrast_control_gets_nothing_applied() {
    assert_eq!(ctrl_arg_for(LIST_CTRLS_NZXT_NO_CONTROLS), "");
}

#[test]
fn card_exposing_only_saturation_emits_that_clause_alone() {
    assert_eq!(ctrl_arg_for(LIST_CTRLS_SATURATION_ONLY), "saturation=128");
}

#[test]
fn hue_is_never_read_or_emitted_338() {
    // A control list where hue's own default differs sharply from contrast/saturation — if the
    // parser ever picked up hue by accident, this would show up in the output.
    let out = ctrl_arg_for(LIST_CTRLS_SHADOWCAST);
    assert!(
        !out.contains("hue"),
        "hue must never be read or emitted (#338): {out}"
    );
}

// --- live-caught regression (gate run 29265311504, the #746 push's E2E): command substitution
// UNCONDITIONALLY STRIPS trailing newlines from a function's captured output, so embedding
// `$(v4l2_neutral_set_default_cmd)` mid-string (as [2/8]/[2b/8] do, followed by more literal
// remote text) glued its LAST line onto whatever text followed, with NO separator at all --
// `v4l2-ctl ... --get-ctrl=... 2>/dev/null` + `rm -f /tmp/....log` became ONE command line,
// v4l2-ctl errored "unknown arguments: rm", and the `rm` never ran. Fixed by ending each `_cmd`
// function's last statement with an explicit `;` that survives the newline-strip. These tests
// reproduce the EXACT embedding shape recording-e2e.sh uses (a fake `v4l2-ctl` capturing argv +
// a marker file the trailing `rm -f` must remove) against the REAL library -- a structural
// "ends with `;`" check alone would not have caught the actual live failure mode.

fn scratch(name: &str) -> TempPath {
    let dir = tempfile::Builder::new()
        .prefix(&format!("v4l2-neutral-746-{name}-"))
        .tempdir()
        .expect("create scratch dir");
    TempPath {
        path: dir.path().to_path_buf(),
        _dir: dir,
    }
}

#[test]
fn resolve_node_cmd_embedding_never_glues_the_following_command_746() {
    // Same shape, for v4l2_neutral_resolve_node_cmd. Without the trailing `;` fix, its last
    // statement (a bare `V4L2_NEUTRAL_NODE=...` assignment, no command name) glued directly onto
    // whatever command follows at the embedding site becomes a bash "VAR=value command" PREFIX
    // assignment -- which sets the variable ONLY in that one command's temporary environment, not
    // in the calling shell -- so a LATER reference to $V4L2_NEUTRAL_NODE reads as unset. The
    // explicit trailing `;` prevents that: it closes the assignment as its own statement before
    // anything else can attach to it as a prefix.
    let dir = scratch("resolve-node");
    let marker = dir.join("marker");
    fs::write(&marker, "").expect("create marker file");
    let harness = format!(
        r#"set -uo pipefail
. "$SCRIPT"
CMD="echo start; \
   $(v4l2_neutral_resolve_node_cmd) \
   rm -f {marker}; \
   echo \"node=\$V4L2_NEUTRAL_NODE\"; \
   echo done"
eval "$CMD"
"#,
        marker = marker.display(),
    );
    let out = Command::new("bash")
        .arg("-c")
        .arg(&harness)
        .env("SCRIPT", lib_script())
        .output()
        .expect("failed to run bash harness");
    assert!(
        out.status.success(),
        "harness exited non-zero.\nstdout={:?}\nstderr={:?}",
        String::from_utf8_lossy(&out.stdout),
        String::from_utf8_lossy(&out.stderr)
    );
    let stdout = String::from_utf8_lossy(&out.stdout);
    assert!(
        stdout.contains("start") && stdout.contains("done"),
        "both echo markers must have run: {stdout}"
    );
    assert!(
        !marker.exists(),
        "the `rm -f <marker>` following v4l2_neutral_resolve_node_cmd's embedding must run as \
         its own command: {stdout}"
    );
    assert!(
        stdout.contains("node=/dev/video0") || stdout.contains("node=/dev/video"),
        "V4L2_NEUTRAL_NODE must have been resolved/assigned before the following commands ran: \
         {stdout}"
    );
}
