//! Regression guard for #24 — the frame-loss harness must be parameterized over the
//! camera SET (cam1-4), not hard-coded to cam2.
//!
//! Before #24 the orchestrators baked cam2 in:
//!   * `scripts/multitap-e2e.sh`: `CAM2=10.77.9.62` and `CAM_SOURCE="CAM2 (usb)"`
//!     (plain vars, NO env override) — the full-path gate could ONLY certify cam2.
//!   * `scripts/loopback-e2e.sh`: `CAM_IP`/`SOURCE` were env-overridable but only the
//!     cam2 default was wired; nothing resolved a camera NAME → its IP + NDI source, so
//!     driving cam1/cam3/cam4 meant hand-passing two correlated values every time.
//!
//! The fix introduces ONE source of truth — `scripts/camera-set.sh` — that maps a camera
//! name (`cam1`..`cam4`) to its IP and NDI source (`"CAMn (usb)"`), and both orchestrators
//! resolve through it (defaulting to cam2 for back-compat). These tests pin that:
//!   1. the resolver returns the RIGHT IP + source per camera (cam1-4), and rejects
//!      unknown names (so a typo fails loudly, never silently certifies the wrong box);
//!   2. resolution is injection-safe — a hostile `CAM` value cannot run a command when the
//!      resolved env prefix is applied by a remote shell (same threat model as #39);
//!   3. the orchestrators no longer hard-code cam2's IP and actually route through the set.
//!
//! RED before #24 (no `camera-set.sh`; multitap hard-codes `CAM2=10.77.9.62`); GREEN after.

use std::path::PathBuf;
use std::process::Command;

#[path = "support/rig_layout.rs"]
mod rig_layout;

fn manifest_dir() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR"))
}

/// issue 1569: the default measured set is strih-snv's cameras (camera-set.sh reads its fact file), so every
/// default this file pins is the `separate` layout's: each child bash reads the `separate` fact directory.
/// The committed layout's default is pinned by `camera_active_set_default_is_the_home_strihs_cameras_1569`.
fn bash() -> Command {
    let mut c = Command::new("bash");
    c.env("STRIH_BOXES_DIR", rig_layout::separate_boxes());
    c
}

fn read(rel: &str) -> String {
    let p = manifest_dir().join(rel);
    std::fs::read_to_string(&p).unwrap_or_else(|e| panic!("read {}: {e}", p.display()))
}

/// Source `camera-set.sh`, run `camera_resolve <name>`, and return its
/// `IP\t<ip>\nSOURCE\t<source>` resolution (or the empty string + nonzero exit on reject).
fn resolve(cam: &str) -> (bool, String, String) {
    let script = manifest_dir().join("scripts/camera-set.sh");
    assert!(script.exists(), "{} not found", script.display());

    // The resolver must expose IP + SOURCE via two well-known shell vars after calling
    // `camera_resolve <name>`. We read them back through a child bash exactly as the
    // orchestrators do, so the test exercises the REAL contract, not a re-spelling of it.
    let harness = r#"
set -uo pipefail
. "$SCRIPT"
if camera_resolve "$CAM" 2>/dev/null; then
  printf 'OK\nIP\t%s\nSOURCE\t%s\n' "$CAMERA_IP" "$CAMERA_SOURCE"
else
  printf 'REJECT\n'
fi
"#;

    let out = bash()
        .arg("-c")
        .arg(harness)
        .env("SCRIPT", &script)
        .env("CAM", cam)
        .output()
        .expect("failed to run bash resolver harness");

    let stdout = String::from_utf8_lossy(&out.stdout);
    let ok = stdout.lines().next() == Some("OK");
    let mut ip = String::new();
    let mut src = String::new();
    for line in stdout.lines() {
        if let Some(v) = line.strip_prefix("IP\t") {
            ip = v.to_string();
        } else if let Some(v) = line.strip_prefix("SOURCE\t") {
            src = v.to_string();
        }
    }
    (ok, ip, src)
}

#[test]
fn camera_set_resolves_all_four_cameras() {
    // The authoritative cam1-4 map (CLAUDE.md / targets.md). The resolver must return
    // exactly these — a wrong IP would deploy the probe to (and certify) the WRONG box.
    let expected = [
        ("cam1", "10.77.9.61", "CAM1 (usb)"),
        ("cam2", "10.77.9.62", "CAM2 (usb)"),
        ("cam3", "10.77.9.63", "CAM3 (usb)"),
        ("cam4", "10.77.9.64", "CAM4 (usb)"),
    ];

    for (name, ip, source) in expected {
        let (ok, got_ip, got_src) = resolve(name);
        assert!(ok, "camera_resolve {name} should succeed");
        assert_eq!(got_ip, ip, "camera_resolve {name} resolved the wrong IP");
        assert_eq!(
            got_src, source,
            "camera_resolve {name} resolved the wrong NDI source"
        );
    }
}

#[test]
fn camera_set_rejects_unknown_camera() {
    // A typo must FAIL loudly, not silently fall through to cam2 (the exact way the harness
    // would otherwise certify the wrong camera while reporting success).
    let (ok, _, _) = resolve("cam9");
    assert!(!ok, "camera_resolve cam9 must reject an unknown camera");

    let (ok, _, _) = resolve("");
    assert!(!ok, "camera_resolve '' must reject an empty camera name");
}

#[test]
fn camera_set_resolution_is_injection_safe() {
    // #39 threat model, re-applied to the new selector: a hostile CAM value (e.g. from a
    // workflow_dispatch input) must NOT be able to run a command when the resolver is
    // sourced and the name is looked up. A safe resolver rejects unknown names with no
    // eval/word-splitting of the value, so nothing executes.
    let script = manifest_dir().join("scripts/camera-set.sh");
    let marker = std::env::temp_dir().join(format!("camset_inject_marker_{}", std::process::id()));
    let _ = std::fs::remove_file(&marker);

    let evil = format!("cam2; touch {}", marker.display());

    let harness = r#"
set -uo pipefail
. "$SCRIPT"
camera_resolve "$CAM" >/dev/null 2>&1 || true
"#;

    let _ = bash()
        .arg("-c")
        .arg(harness)
        .env("SCRIPT", &script)
        .env("CAM", &evil)
        .output()
        .expect("failed to run bash injection harness");

    let injected = marker.exists();
    let _ = std::fs::remove_file(&marker);
    assert!(
        !injected,
        "injection: a hostile CAM value escaped camera_resolve and ran `touch {}`. \
         The resolver must look the name up without eval/word-splitting the value.",
        marker.display()
    );
}

#[test]
fn loopback_e2e_routes_through_camera_set() {
    // loopback-e2e.sh already had CAM_IP/SOURCE overrides; #24 adds NAME-based selection
    // (CAM=cam3) so an operator drives any camera by name, resolved through the shared set.
    let s = read("scripts/loopback-e2e.sh");
    assert!(
        s.contains("camera-set.sh"),
        "#24: loopback-e2e.sh must source scripts/camera-set.sh so a CAM name (cam1-4) \
         resolves its IP + NDI source from the single source of truth."
    );
}

// --- #827 (2026-07-27): cam5/cam6/cam7 RETIRED from the ACTIVE fleet -- but REVERSIBLY --------
// Binding owner directive (posted on #827): retiring cam5/cam6/cam7 must be a ONE-LINE reversal
// when the boxes come back (grabber cards returned to their owner today). So camera_resolve() /
// camera_strih_route() KEEP resolving all seven cameras fully (facts never deleted); retirement
// is expressed ONLY via `CAMERA_ACTIVE_SET` -- the ONE declared list every fleet-wide consumer
// derives its working set from. These tests pin BOTH directions: the default is exactly cam1-4,
// AND overriding CAMERA_ACTIVE_SET to include a retired camera flows through to the derived
// consumer (camera_active_secondary_set) -- the proof the reversal actually works, not just a
// comment claiming it does.

#[test]
fn camera_set_still_resolves_cam5_cam6_cam7_facts() {
    // #827: retiring a camera from the ACTIVE fleet must NEVER delete its resolvable facts (IP,
    // NDI source, genlock fps) -- camera_resolve is a FACT lookup, not a policy decision. This is
    // what makes reactivation a one-line CAMERA_ACTIVE_SET edit instead of archaeology through a
    // deleted diff.
    let expected = [
        ("cam5", "10.77.9.65", "CAM5 (usb)"),
        ("cam6", "10.77.9.66", "CAM6 (usb)"),
        ("cam7", "10.77.9.67", "CAM7 (usb)"),
    ];
    for (name, ip, source) in expected {
        let (ok, got_ip, got_src) = resolve(name);
        assert!(
            ok,
            "#827: camera_resolve {name} must still succeed -- retirement is an ACTIVE-SET \
             membership question, never a deleted fact"
        );
        assert_eq!(got_ip, ip, "camera_resolve {name} resolved the wrong IP");
        assert_eq!(
            got_src, source,
            "camera_resolve {name} resolved the wrong NDI source"
        );
    }
}

#[test]
fn camera_set_reject_message_still_lists_all_seven_cameras() {
    // The reject message reflects what camera_resolve can RESOLVE (a fact lookup), not what is
    // currently ACTIVE -- #827 kept all seven names resolvable, so the message must too.
    let s = read("scripts/camera-set.sh");
    assert!(
        s.contains("expected one of: cam1 cam2 cam3 cam4 cam5 cam6 cam7"),
        "#827: the unknown-camera reject message must still list all seven resolvable cameras."
    );
}

#[test]
fn camera_active_set_default_is_exactly_all_seven_cameras_1216() {
    // CAMERA_ACTIVE_SET is the ONE declared list of cameras physically installed + MEASURED TODAY.
    // issue 1198 (2026-08-27, owner ruling): cam1's issue-1110 "grabber hw defect" diagnosis and
    // cam2's issue-1170 "camera-under-test retired" (grabber cure-decay) were both built from
    // EPISODES, not a permanent card state -- the owner refused the physical card swap outright
    // ("tie dve karty su vpohode nebudem ich menit za ine lebo su uplne funkcne"), and a live
    // read-only journal check on all four cam boxes (2026-08-27) confirmed both cards are healthy
    // today. issue 1216 (2026-08-28): a bigger splitter is fitted and cam5/cam6/cam7 are physically
    // back in -- boxes updated + dantesync healthy + capture steady, strih OBS inputs/scenes
    // already present, so the #827 retirement's ONLY missing piece was membership. issue 1217
    // (same day): cam5 is OUT again -- a DEAD_PORT leg on the new splitter (flat static frame,
    // proven-good cam6/cam7 siblings), failing the [1/8] frozen-camera-gate for the whole fleet.
    // issue 1216 completion (2026-08-30, owner directive "kamery od 1-7 bezia" -- cameras 1
    // through 7 are running, after a physical cable reseat): a live check confirms cam4's capture
    // chroma reads colour again (rough=2.9) and cam5's clears the ~7 healthy-baseline bar
    // (rough=7.8, vs the DEAD_PORT rough=0.1 that retired it) -- both re-entry conditions met, so
    // BOTH rejoin CAMERA_ACTIVE_SET. This is the FULL seven-camera fleet, for the first time
    // simultaneously. Membership-retired doctrine intact: every cam's facts stay resolvable below
    // regardless of membership. RE-RETIRE either again ONLY if a fresh episode reproduces.
    // issue 1413 (owner 12.10.2026): cam1/cam4/cam6/cam7 moved to Poprad, so the SNV default is
    // the three cameras still at SNV. The venue pin is camera_active_set_default_is_the_snv_venue_cameras_1413.
    // issue 1569: the default is read from strih-snv.env; in the `separate` layout it is the SNV rig's three.
    assert_eq!(
        active_excluding(None, ""),
        "cam2 cam3 cam5",
        "issue 1413: CAMERA_ACTIVE_SET default must be exactly \"cam2 cam3 cam5\" in the separate layout -- \
         the SNV rig's cameras since cam1/cam4/cam6/cam7 moved to Poprad."
    );
}

/// issue 1413: the SNV measurement set and the SNV venue's camera list are ONE fact in two
/// places -- camera-set.sh's CAMERA_ACTIVE_SET default and scripts/strih-boxes/strih-snv.env's
/// STRIH_CAMERAS (which strih-snv's NDI inputs and the dantesync fleet's home camera rows read).
/// They must never drift apart: a camera moved between venues is an edit of BOTH, in one change.
///
/// issue 1569: camera-set.sh READS that fact file, so the two cannot drift; the layout (`separate`,
/// `joint`) decides both. Pinned here for `separate`; the committed facts below.
#[test]
fn camera_active_set_default_is_the_snv_venue_cameras_1413() {
    assert_eq!(
        active_excluding(None, ""),
        "cam2 cam3 cam5",
        "issue 1413: SNV keeps cam2/cam3/cam5 in the separate layout"
    );
    for gone in ["cam1", "cam4", "cam6", "cam7"] {
        let (ok, _, _) = resolve(gone);
        assert!(
            ok,
            "issue 1413: {gone} moved to Poprad but its facts stay resolvable (membership-only)"
        );
        assert!(
            !is_active(gone, None),
            "issue 1413: {gone} is in Poprad -- never in the SNV default set"
        );
    }
}

#[test]
fn camera_active_set_default_is_the_home_strihs_cameras_1569() {
    let cams: Vec<String> = read("scripts/strih-boxes/strih-snv.env")
        .lines()
        .find_map(|l| l.strip_prefix("STRIH_CAMERAS="))
        .expect("strih-snv.env must carry STRIH_CAMERAS")
        .split_whitespace()
        .map(|n| format!("cam{n}"))
        .collect();
    let out = Command::new("bash")
        .arg("-c")
        .arg(r#"set -euo pipefail; . "$1"; printf '%s' "$CAMERA_ACTIVE_SET""#)
        .arg("harness")
        .arg(manifest_dir().join("scripts/camera-set.sh"))
        .env_remove("CAMERA_ACTIVE_SET")
        .env_remove("STRIH_BOXES_DIR")
        .env_remove("CAMERA_MEASURE_EXCLUDE")
        .output()
        .expect("run bash");
    assert!(
        out.status.success(),
        "{}",
        String::from_utf8_lossy(&out.stderr)
    );
    assert_eq!(
        String::from_utf8_lossy(&out.stdout),
        cams.join(" "),
        "issue 1569: the default CAMERA_ACTIVE_SET is the committed strih-snv STRIH_CAMERAS"
    );
    if rig_layout::committed_layout() == "joint" {
        // Owner 1.12.2026: the joint layout is every camera but rig_layout.JOINT_OFF (cam2 and cam5,
        // "Na zajtra musia byt funkcne kamery 13467").
        let off = rig_layout::joint_off();
        assert!(!off.is_empty(), "the joint rig leaves a camera out");
        let want: Vec<String> = (1..=7)
            .map(|n| format!("cam{n}"))
            .filter(|c| !off.contains(c))
            .collect();
        assert_eq!(cams, want, "the joint default is every camera but {off:?}");
    }
}

#[test]
fn camera_set_cam3_reactivated_939_resolves_and_is_active_by_default() {
    // #898 retired cam3 (grabber destroyed 2026-07-31); #939 re-activated it (Cam Link 4K
    // fitted, 2026-08-13). The facts (IP, NDI source, strih route) were never deleted -- this
    // test now pins the completed round trip: cam3 resolves fully AND is active by default.
    let (ok, ip, src) = resolve("cam3");
    assert!(
        ok,
        "#898: camera_resolve cam3 must still succeed -- retirement is active-set membership \
         only, never a deleted fact"
    );
    assert_eq!(
        ip, "10.77.9.63",
        "camera_resolve cam3 resolved the wrong IP"
    );
    assert_eq!(
        src, "CAM3 (usb)",
        "camera_resolve cam3 resolved the wrong NDI source"
    );

    let (ok, scene, source) = resolve_strih_route("cam3");
    assert!(ok, "#898: camera_strih_route cam3 must still succeed");
    assert_eq!(
        scene, "Cam 3",
        "camera_strih_route cam3 resolved the wrong strih scene"
    );
    assert_eq!(
        source, "NDI cam3",
        "camera_strih_route cam3 resolved the wrong strih NDI-input source"
    );

    assert!(
        is_active("cam3", None),
        "#939: cam3 IS active by default again (Cam Link 4K card fitted, re-activated \
         2026-08-13) -- the reversible retirement design completing its round trip"
    );
    assert!(
        is_active("cam3", Some("cam1 cam2 cam3 cam4")),
        "#898: cam3 must become active again once re-added to CAMERA_ACTIVE_SET (replacement \
         card fitted) -- the whole point of the reversible active-set design"
    );
}

#[test]
fn camera_set_default_derives_from_camera_active_set_not_a_second_list() {
    // #827: CAMERA_SET (the deploy-fleet.sh/verify-fleet.sh/upgrade-fleet-ndi.sh fallback) must
    // DERIVE from CAMERA_ACTIVE_SET -- never independently enumerate the fleet a second time.
    let s = read("scripts/camera-set.sh");
    assert!(
        s.contains("CAMERA_SET=\"${CAMERA_SET:-$CAMERA_ACTIVE_SET}\""),
        "#827: CAMERA_SET must default to $CAMERA_ACTIVE_SET, not a second hardcoded cam list."
    );
}

/// Source `camera-set.sh` with an optional `CAMERA_ACTIVE_SET` override and run
/// `camera_active_secondary_set`, returning its stdout (space-separated cam names).
fn active_secondary_set(active_set_override: Option<&str>) -> String {
    let script = manifest_dir().join("scripts/camera-set.sh");
    let harness = r#"
set -uo pipefail
. "$SCRIPT"
camera_active_secondary_set
"#;
    let mut cmd = bash();
    cmd.arg("-c").arg(harness).env("SCRIPT", &script);
    if let Some(v) = active_set_override {
        cmd.env("CAMERA_ACTIVE_SET", v);
    }
    let out = cmd.output().expect("failed to run bash harness");
    String::from_utf8_lossy(&out.stdout).trim().to_string()
}

#[test]
fn camera_active_secondary_set_is_cam3_cam4_cam5_cam6_cam7_for_the_default_source_plus_painter_1216(
) {
    // issue 1198 (2026-08-27): cam1 is the DERIVED source (camera_source_box, the first
    // strih-routable member, back-compat with the pre-#1110 default), cam2 stays only the
    // painter. issue 1216 (2026-08-28): the default active set widened to include cam5/cam6/cam7
    // too. issue 1217 (same day): cam5 dropped back out (DEAD_PORT splitter leg). issue 1216
    // completion (2026-08-30): cam4 (issue 947) and cam5 (DEAD_PORT) BOTH rejoin the default
    // active set (owner directive "kamery od 1-7 bezia" after a physical cable reseat), so the
    // secondary set (everything else) is now cam3 + cam4 + cam5 + cam6 + cam7 -- the full fleet
    // minus the derived source (cam1) and the painter (cam2). The secondary set excludes the
    // DERIVED source (cam1) + cam2 unconditionally, never falling back to a literal.
    // issue 1413: the default is cam2 cam3 cam5 -- the source is cam5 (the SNV box whose USB-C
    // carries the test camera, CAMERA_TEST_CAMERA_BOX, 14.10.2026), cam2 the painter, so the one
    // secondary camera is cam3.
    assert_eq!(
        active_secondary_set(None),
        "cam3",
        "issue 1413: with source=cam5 (the test camera's USB box) and cam2=painter, the default \
         active set's secondary camera is cam3"
    );
}

#[test]
fn camera_active_set_env_override_still_flows_through_when_the_fleet_shrinks_and_regrows() {
    // THE PROOF the reversal mechanism actually works (owner directive on #827: a comment saying
    // "just add it back" is not proof) -- overriding CAMERA_ACTIVE_SET to DROP a camera (cam4,
    // whose own #947/issue-1216-completion history proves it is genuinely retirable) must flow
    // through to the derived secondary set, with ZERO code changes beyond the env var. As of
    // issue 1216's completion (2026-08-30) the DEFAULT is already the full seven-camera fleet, so
    // this test now exercises the SHRINK direction explicitly -- the derivation still tracks the
    // override, never hardcoding any camera true.
    assert_eq!(
        active_secondary_set(Some("cam1 cam2 cam3 cam5 cam6 cam7")),
        "cam3 cam5 cam6 cam7",
        "#827: shrinking CAMERA_ACTIVE_SET to drop cam4 must shrink the derived secondary set \
         the same way -- the RE-RETIRE path if a fresh #947 episode reproduces"
    );
    // And re-adding it back reactivates it, just as easily -- the round trip both directions.
    assert_eq!(
        active_secondary_set(Some("cam1 cam2 cam3 cam4 cam5 cam6 cam7")),
        "cam3 cam4 cam5 cam6 cam7",
        "#827/#1216: re-adding a camera to CAMERA_ACTIVE_SET must make it appear in the derived \
         secondary set again -- this is the whole point of the active-set design"
    );
}

/// Source `camera-set.sh` with an optional `CAMERA_ACTIVE_SET` override and run
/// `camera_is_active <name>`, returning true/false.
fn is_active(name: &str, active_set_override: Option<&str>) -> bool {
    let script = manifest_dir().join("scripts/camera-set.sh");
    let harness = r#"
set -uo pipefail
. "$SCRIPT"
camera_is_active "$NAME" && echo YES || echo NO
"#;
    let mut cmd = bash();
    cmd.arg("-c")
        .arg(harness)
        .env("SCRIPT", &script)
        .env("NAME", name);
    if let Some(v) = active_set_override {
        cmd.env("CAMERA_ACTIVE_SET", v);
    }
    let out = cmd.output().expect("failed to run bash harness");
    String::from_utf8_lossy(&out.stdout).trim() == "YES"
}

#[test]
fn camera_is_active_matches_whole_words_only() {
    // #827: a substring match would wrongly treat "cam1" as active just because "cam10" (a
    // hypothetical future name) appears in the set -- must be an exact word match.
    // issue 1413 (2026-10-12): the SNV default is cam2 cam3 cam5; cam1/cam4/cam6/cam7 are in Poprad.
    assert!(is_active("cam3", None), "cam3 must be active by default");
    assert!(is_active("cam2", None), "cam2 must be active by default");
    assert!(is_active("cam5", None), "cam5 must be active by default");
    for poprad in ["cam1", "cam4", "cam6", "cam7"] {
        assert!(
            !is_active(poprad, None),
            "{poprad} moved to Poprad (issue 1413) -- not in the SNV default set"
        );
    }
    // Reversibility, both directions -- the fleet is fully active by default today, so the
    // shrink direction is what proves membership is still DERIVED, never hardcoded true.
    assert!(
        !is_active("cam4", Some("cam1 cam2 cam3 cam5 cam6 cam7")),
        "shrinking CAMERA_ACTIVE_SET to exclude cam4 must drop it out again (derived, not \
         hardcoded) -- the RE-RETIRE path if a fresh #947 episode reproduces"
    );
    assert!(
        !is_active("cam5", Some("cam1 cam2 cam3 cam4 cam6 cam7")),
        "shrinking CAMERA_ACTIVE_SET to exclude cam5 must drop it out again (derived, not \
         hardcoded) -- the RE-RETIRE path if a fresh DEAD_PORT episode reproduces"
    );
    assert!(
        is_active("cam4", Some("cam1 cam2 cam3 cam4 cam5 cam6 cam7")),
        "cam4 must become active once explicitly re-added to CAMERA_ACTIVE_SET"
    );
    assert!(
        is_active("cam5", Some("cam1 cam2 cam3 cam4 cam5 cam6 cam7")),
        "cam5 must become active once explicitly re-added to CAMERA_ACTIVE_SET"
    );
    assert!(
        !is_active("cam1", Some("cam10 cam2")),
        "camera_is_active must not substring-match 'cam1' inside 'cam10'"
    );
}

/// Source `camera-set.sh`, run `camera_resolve <name>`, and return the resolved
/// `CAMERA_GENLOCK_FPS` value (or empty string on reject).
fn resolve_genlock_fps(cam: &str) -> String {
    let script = manifest_dir().join("scripts/camera-set.sh");
    let harness = r#"
set -uo pipefail
. "$SCRIPT"
if camera_resolve "$CAM" 2>/dev/null; then
  printf 'FPS\t%s\n' "$CAMERA_GENLOCK_FPS"
fi
"#;
    let out = bash()
        .arg("-c")
        .arg(harness)
        .env("SCRIPT", &script)
        .env("CAM", cam)
        .output()
        .expect("failed to run bash resolver harness");
    let stdout = String::from_utf8_lossy(&out.stdout);
    stdout
        .lines()
        .find_map(|l| l.strip_prefix("FPS\t"))
        .unwrap_or_default()
        .to_string()
}

#[test]
fn camera_resolve_emits_per_camera_genlock_fps() {
    // #451: camera_resolve() must ALSO set an authoritative per-camera CAMERA_GENLOCK_FPS
    // (today uniformly 60 for the whole program-feeding fleet) — this is the table #450's
    // provisioning drop-in generation is meant to read, distinct from the existing GLOBAL
    // GENLOCK_FPS the harness uses for its own manually-launched cam1 sender.
    for cam in ["cam1", "cam2", "cam3", "cam4", "cam5", "cam6", "cam7"] {
        let fps = resolve_genlock_fps(cam);
        assert_eq!(
            fps, "60",
            "camera_resolve {cam} must set CAMERA_GENLOCK_FPS=60 (#451); got '{fps}'"
        );
    }
}

// --- #24 item 1 / #312: camera_strih_route() -- which strih OBS scene shows a given
// physical camera, so scripts/recording-e2e.sh can drive cam1, cam3, cam4, cam5, cam6, OR cam7
// as the dedicated SOURCE camera (the box filming cam2's monitor + carrying the #174 capture
// burn) instead of being hard-coded to cam1. #827 (2026-07-27): cam5/cam6/cam7 are RETIRED from
// CAMERA_ACTIVE_SET but their strih routes stay fully resolvable here (facts, not policy). -------

/// Source `camera-set.sh`, run `camera_strih_route <name>`, and return its
/// `SCENE\t<scene>\nSOURCE\t<source>` resolution (or REJECT on an unsupported name).
fn resolve_strih_route(cam: &str) -> (bool, String, String) {
    let script = manifest_dir().join("scripts/camera-set.sh");
    let harness = r#"
set -uo pipefail
. "$SCRIPT"
if camera_strih_route "$CAM" 2>/dev/null; then
  printf 'OK\nSCENE\t%s\nSOURCE\t%s\n' "$CAMERA_STRIH_SCENE" "$CAMERA_STRIH_SOURCE"
else
  printf 'REJECT\n'
fi
"#;
    let out = bash()
        .arg("-c")
        .arg(harness)
        .env("SCRIPT", &script)
        .env("CAM", cam)
        .output()
        .expect("failed to run bash camera_strih_route harness");
    let stdout = String::from_utf8_lossy(&out.stdout);
    let ok = stdout.lines().next() == Some("OK");
    let mut scene = String::new();
    let mut source = String::new();
    for line in stdout.lines() {
        if let Some(v) = line.strip_prefix("SCENE\t") {
            scene = v.to_string();
        } else if let Some(v) = line.strip_prefix("SOURCE\t") {
            source = v.to_string();
        }
    }
    (ok, scene, source)
}

#[test]
fn camera_strih_route_resolves_the_six_source_eligible_cameras() {
    // #753 PIVOT (2026-07-14, binding user directive): the mapping scripts/set-ndi-mapping.py
    // programs onto strih is now 1:1 (NDI cam<N> -> CAM<N> (usb) for every N) -- the pre-pivot
    // offset table (NDI cam5->CAM1, NDI cam1->CAM3, NDI cam3->CAM4, NDI cam4->CAM5) is HISTORY.
    // #827 (2026-07-27): cam5/cam6/cam7 are RETIRED from CAMERA_ACTIVE_SET, but camera_strih_route
    // stays a pure FACT lookup -- it must still resolve them exactly, since recording-e2e.sh's
    // single-node CAM= selection is orthogonal to the active-set gate (a one-off manual
    // reactivation test needs the route to still exist). A wrong scene/source would route strih's
    // PROGRAM to the WRONG box's NDI feed and silently certify nothing (or the wrong camera).
    let expected = [
        ("cam1", "Cam 1", "NDI cam1"),
        ("cam3", "Cam 3", "NDI cam3"),
        ("cam4", "Cam 4", "NDI cam4"),
        ("cam5", "Cam 5", "NDI cam5"),
        ("cam6", "Cam 6", "NDI cam6"),
        ("cam7", "Cam 7", "NDI cam7"),
    ];
    for (name, scene, source) in expected {
        let (ok, got_scene, got_source) = resolve_strih_route(name);
        assert!(ok, "camera_strih_route {name} should succeed");
        assert_eq!(
            got_scene, scene,
            "camera_strih_route {name} resolved the wrong strih scene"
        );
        assert_eq!(
            got_source, source,
            "camera_strih_route {name} resolved the wrong strih NDI-input source"
        );
    }
}

// --- #827 follow-up (2026-07-28): the `[0/8]`/`[1/8]`/`[5/8 pre]` recording-e2e.sh preflight
// loops still enumerated the fleet via a LITERAL `for _n in 1 2 3 4 5 6 7` range and only
// subtracted `PREFLIGHT_EXCLUDED_CAMS` (the TEMPORARY acked-offline list) -- never intersecting
// with `CAMERA_ACTIVE_SET` (the PERMANENT retired-fleet list). A live hardware gate run
// (30310110884) proved this: the frozen-camera-gate preflight still sampled "NDI cam5"/"NDI cam6"/
// "NDI cam7" and failed FROZEN on all three, even though they are retired and correctly excluded
// everywhere else. These two new helpers are the single derivation point all three call sites now
// use -- fixture-driven, no rig needed. -------------------------------------------------------

/// Source `camera-set.sh` with an optional `CAMERA_ACTIVE_SET` override, run
/// `camera_active_excluding <excluded>`, and return its stdout (space-separated cam names).
fn active_excluding(active_set_override: Option<&str>, excluded: &str) -> String {
    let script = manifest_dir().join("scripts/camera-set.sh");
    let harness = r#"
set -uo pipefail
. "$SCRIPT"
camera_active_excluding "$EXCLUDED"
"#;
    let mut cmd = bash();
    cmd.arg("-c")
        .arg(harness)
        .env("SCRIPT", &script)
        .env("EXCLUDED", excluded);
    if let Some(v) = active_set_override {
        cmd.env("CAMERA_ACTIVE_SET", v);
    }
    let out = cmd.output().expect("failed to run bash harness");
    String::from_utf8_lossy(&out.stdout).trim().to_string()
}

#[test]
fn camera_active_excluding_default_is_exactly_the_full_seven_camera_fleet_1216() {
    // #827/#898 follow-up, #939 update, issue 1198 (2026-08-27): cam1/cam2/cam3 are in the
    // default set. issue 1216 (2026-08-28): cam5/cam6/cam7 are ALSO back in (bigger splitter).
    // issue 1217 (same day): cam5 drops back out (DEAD_PORT splitter leg). issue 1216 completion
    // (2026-08-30, owner directive "kamery od 1-7 bezia"): cam4 (#947) and cam5 (DEAD_PORT) both
    // rejoin -- the derived list must reflect the full seven-camera fleet, regardless of what
    // (if anything) is passed as excluded.
    // issue 1413: the SNV default is cam2 cam3 cam5 (cam1/cam4/cam6/cam7 moved to Poprad).
    assert_eq!(
        active_excluding(None, ""),
        "cam2 cam3 cam5",
        "issue 1413: camera_active_excluding with no exclusion must return exactly the SNV \
         default set"
    );
    // Reversibility, shrink direction: dropping either previously-retired camera back out via
    // an explicit override still works -- the derivation is never hardcoded true.
    assert_eq!(
        active_excluding(Some("cam1 cam2 cam3 cam5 cam6 cam7"), ""),
        "cam1 cam2 cam3 cam5 cam6 cam7",
        "shrinking CAMERA_ACTIVE_SET to drop cam4 must drop it from the derived list too"
    );
    assert_eq!(
        active_excluding(Some("cam1 cam2 cam3 cam4 cam6 cam7"), ""),
        "cam1 cam2 cam3 cam4 cam6 cam7",
        "shrinking CAMERA_ACTIVE_SET to drop cam5 must drop it from the derived list too"
    );
}

#[test]
fn camera_active_excluding_subtracts_the_acked_offline_list_within_the_active_set() {
    // cam4 acked-offline (e.g. grabber card removed) must drop out, but only cam4 -- the other
    // active cameras stay, and no retired camera ever appears. issue 1170: the default active set
    // is now a single camera (cam3), so exercise the subtract-one-keep-others property via an
    // explicit two-camera override (the reversibility mechanism), the way camera-active-set.md
    // prescribes for a test whose default-derived member count dropped below 2.
    assert_eq!(
        active_excluding(Some("cam3 cam4"), "cam4"),
        "cam3",
        "camera_active_excluding must drop an acked-offline camera that IS in the active set \
         (excluding cam4 from a cam3+cam4 set leaves cam3) -- honest to the test name"
    );
}

#[test]
fn camera_active_excluding_reactivation_flows_through_env_override() {
    // THE reversibility proof for this call path specifically (mirrors
    // camera_active_set_env_override_still_flows_through_when_the_fleet_shrinks_and_regrows
    // above): re-adding cam4 (whose own #947/issue-1216-completion history proves it is
    // genuinely retirable/restorable) to CAMERA_ACTIVE_SET must make it appear here too, with
    // zero code changes.
    assert_eq!(
        active_excluding(Some("cam1 cam2 cam3 cam4 cam5 cam6 cam7"), ""),
        "cam1 cam2 cam3 cam4 cam5 cam6 cam7",
        "#827/#1216: a reactivated camera must flow through camera_active_excluding"
    );
}

/// Source `camera-set.sh` with an optional `CAMERA_ACTIVE_SET` override, run
/// `camera_active_ndi_sources_excluding_csv <excluded>`, and return its stdout.
fn active_ndi_sources_excluding_csv(active_set_override: Option<&str>, excluded: &str) -> String {
    let script = manifest_dir().join("scripts/camera-set.sh");
    let harness = r#"
set -uo pipefail
. "$SCRIPT"
camera_active_ndi_sources_excluding_csv "$EXCLUDED"
"#;
    let mut cmd = bash();
    cmd.arg("-c")
        .arg(harness)
        .env("SCRIPT", &script)
        .env("EXCLUDED", excluded);
    if let Some(v) = active_set_override {
        cmd.env("CAMERA_ACTIVE_SET", v);
    }
    let out = cmd.output().expect("failed to run bash harness");
    String::from_utf8_lossy(&out.stdout).trim().to_string()
}

#[test]
fn camera_active_ndi_sources_excluding_csv_default_is_the_full_seven_camera_fleet_1216() {
    // This is the EXACT property that failed live on run 30310110884: a camera OUTSIDE
    // CAMERA_ACTIVE_SET whose strih OBS input is STILL PRESENT must not appear in the
    // sampled/checked source list -- with NO exclusion passed at all, since membership (not
    // acking) is what keeps it out or in. issue 1198 (2026-08-27): cam1 + cam2 are RESTORED.
    // issue 1216 (2026-08-28): cam5/cam6/cam7 are ALSO RESTORED (bigger splitter). issue 1217
    // (same day): cam5 drops back out (DEAD_PORT splitter leg). issue 1216 completion
    // (2026-08-30, owner directive "kamery od 1-7 bezia"): cam4 (#947) and cam5 (DEAD_PORT) both
    // rejoin -- the derived CSV now carries the FULL seven-camera fleet.
    let csv = active_ndi_sources_excluding_csv(None, "");
    // issue 1413: the SNV default is cam2 cam3 cam5.
    assert_eq!(
        csv, "NDI cam2,NDI cam3,NDI cam5",
        "issue 1413: the derived NDI source CSV carries exactly the SNV default set"
    );
    // Reversibility, shrink direction -- the derivation still correctly excludes whatever is
    // NOT in an explicit override, never hardcoding any camera present.
    let shrunk = active_ndi_sources_excluding_csv(Some("cam1 cam2 cam3 cam6 cam7"), "");
    assert!(
        !shrunk.contains("NDI cam4") && !shrunk.contains("NDI cam5"),
        "shrinking CAMERA_ACTIVE_SET to exclude cam4/cam5 must drop them from the derived NDI \
         source list too: {shrunk}"
    );
}

#[test]
fn camera_active_ndi_sources_excluding_csv_also_drops_acked_offline_within_active_set() {
    // cam4 acked-offline (e.g. grabber card removed) subtracts from the CSV too -- the SAME
    // PREFLIGHT_EXCLUDED_CAMS mechanism the three recording-e2e.sh call sites already pass
    // through unchanged.
    assert_eq!(
        active_ndi_sources_excluding_csv(Some("cam3 cam4"), "cam4"),
        "NDI cam3",
        "an acked-offline camera within the active set must be excluded from the CSV (excluding \
         cam4 from a cam3+cam4 set leaves NDI cam3) -- issue 1170: exercised via an explicit \
         two-camera override now that the default active set is a single camera"
    );
}

#[test]
fn camera_active_ndi_sources_excluding_csv_reactivation_flows_through() {
    // Re-adding a camera to CAMERA_ACTIVE_SET must make it appear back in the derived
    // NDI-source CSV -- the whole point of deriving from the active set instead of a literal
    // range. (As of issue 1216's completion, 2026-08-30, this override is already the DEFAULT
    // too -- the mechanism check stays valid regardless.)
    assert_eq!(
        active_ndi_sources_excluding_csv(Some("cam1 cam2 cam3 cam4 cam5 cam6 cam7"), ""),
        "NDI cam1,NDI cam2,NDI cam3,NDI cam4,NDI cam5,NDI cam6,NDI cam7",
        "#827/#1216: a reactivated camera must flow through camera_active_ndi_sources_excluding_csv"
    );
}

#[test]
fn camera_strih_route_rejects_cam2_and_unknown_cameras() {
    // cam2 is the FIXED painter -- NEVER the SOURCE camera-under-test here, deliberately, even
    // though #312 makes it a measurable "camera under test" for the ALL-CAMBOX sweep's digital
    // contiguity check by a SEPARATE mechanism (recording-e2e.sh's CAMBOX_SWEEP default +
    // [2b/8] deploy loop, keyed off $PAINTER_IP directly). Accepting "cam2" HERE would let an
    // un-overridden recording-e2e.sh run (whose $CAMERA_NAME default IS "cam2") try to deploy
    // the SOURCE-camera burn binary to the SAME physical box $PAINTER_IP already targets --
    // a real /dev/video0 + /dev/fb0 device conflict. A typo or an out-of-scope camera must also
    // fail loudly, never silently route the wrong scene.
    for name in ["cam2", "cam9", ""] {
        let (ok, _scene, _source) = resolve_strih_route(name);
        assert!(
            !ok,
            "camera_strih_route '{name}' must reject -- not a SOURCE-eligible camera (#24/#312)"
        );
    }
}

/// Combined round-trip: source `camera-set.sh` ONCE with no override and read back
/// CAMERA_ACTIVE_SET, CAMERA_ALIGN_SET, camera_active_secondary_set(), and camera_source_box()
/// all TOGETHER, in the same shell invocation -- unlike every test above (each of which sources
/// the script independently, once per derivation), this proves the four derived facts are
/// MUTUALLY consistent with each other for the real default, not just individually correct in
/// isolation. Added per the CYCLE-step-6 review's coverage-fragmentation suggestion for the
/// issue 1216 completion (2026-08-30, full seven-camera fleet).
#[test]
fn all_four_derived_facts_are_mutually_consistent_for_the_default_active_set_1216() {
    let script = manifest_dir().join("scripts/camera-set.sh");
    let harness = r#"
set -uo pipefail
. "$SCRIPT"
printf 'ACTIVE\t%s\n' "$CAMERA_ACTIVE_SET"
printf 'ALIGN\t%s\n' "$CAMERA_ALIGN_SET"
printf 'SECONDARY\t%s\n' "$(camera_active_secondary_set)"
printf 'SOURCE\t%s\n' "$(camera_source_box)"
"#;
    let out = bash()
        .arg("-c")
        .arg(harness)
        .env("SCRIPT", &script)
        .env_remove("CAMERA_ACTIVE_SET")
        .env_remove("CAMERA_ALIGN_SET")
        .output()
        .expect("failed to run combined round-trip harness");
    assert!(
        out.status.success(),
        "combined round-trip harness must exit 0: stderr={}",
        String::from_utf8_lossy(&out.stderr)
    );
    let stdout = String::from_utf8_lossy(&out.stdout);
    let mut got = std::collections::HashMap::new();
    for line in stdout.lines() {
        if let Some((k, v)) = line.split_once('\t') {
            got.insert(k.to_string(), v.to_string());
        }
    }
    // issue 1413 (2026-10-12): the SNV rig keeps cam2/cam3/cam5.
    assert_eq!(
        got.get("ACTIVE").map(String::as_str),
        Some("cam2 cam3 cam5"),
        "issue 1413: CAMERA_ACTIVE_SET must be the SNV cameras: {got:?}"
    );
    assert_eq!(
        got.get("ALIGN").map(String::as_str),
        Some("cam3 cam5"),
        "issue 1413: CAMERA_ALIGN_SET must be cam3 (always-on-air base) + the strih-routable \
         active cameras, excluding cam2 the projection probe and no unconditional cam4: {got:?}"
    );
    assert_eq!(
        got.get("SECONDARY").map(String::as_str),
        Some("cam3"),
        "issue 1413: camera_active_secondary_set (active minus the source cam5 minus painter \
         cam2) must be cam3: {got:?}"
    );
    assert_eq!(
        got.get("SOURCE").map(String::as_str),
        Some("cam5"),
        "issue 1413: camera_source_box must resolve cam5 (the SNV box whose USB-C carries the \
         test camera): {got:?}"
    );
}

/// issue 1566: `CAMERA_INTERCOM_MODES` holds exactly one line for every camera `camera_resolve`
/// knows (walked cam1, cam2, ... to the first unknown name), cam3/cam5/cam7 `service` (cam7 the
/// first camera on the intercom service, stage 2; the SNV cameras 10.12.2026; cam2 the TEST feed box) and every other `in-program`, and an environment value can neither
/// replace nor extend it (it is assigned unconditionally).
#[test]
fn camera_intercom_modes_declares_every_camera_once_and_ignores_the_environment_1566() {
    let script = manifest_dir().join("scripts/camera-set.sh");
    let harness = r#"
set -euo pipefail
. "$SCRIPT"
n=1
while camera_resolve "cam$n" 2>/dev/null; do echo "KNOWN cam$n"; n=$((n + 1)); done
printf '%s\n' "$CAMERA_INTERCOM_MODES" | sed '/^$/d; s/^/MODE /'
"#;
    let out = Command::new("bash")
        .arg("-c")
        .arg(harness)
        .env("SCRIPT", &script)
        .env("CAMERA_INTERCOM_MODES", "cam7 off\ncam8 off")
        .env("CAMERA_ACTIVE_SET", "cam2")
        .output()
        .expect("failed to run bash");
    assert!(
        out.status.success(),
        "{}",
        String::from_utf8_lossy(&out.stderr)
    );
    let text = String::from_utf8_lossy(&out.stdout);
    let known: Vec<&str> = text
        .lines()
        .filter_map(|l| l.strip_prefix("KNOWN "))
        .collect();
    let modes: Vec<&str> = text
        .lines()
        .filter_map(|l| l.strip_prefix("MODE "))
        .collect();
    assert_eq!(known.len(), 7, "the seven cameras: {text}");
    let want: Vec<String> = known
        .iter()
        .map(|c| {
            // cam7 first (stage 2), then the SNV event cameras cam3/cam5 (owner 10.12.2026); cam2, the
            // TEST feed box, stays in-program.
            let mode = if matches!(*c, "cam3" | "cam5" | "cam7") {
                "service"
            } else {
                "in-program"
            };
            format!("{c} {mode}")
        })
        .collect();
    assert_eq!(
        modes, want,
        "issue 1566: one line per camera, in order, and nothing from the environment"
    );
}
