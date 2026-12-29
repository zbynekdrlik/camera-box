//! #682 — recording-e2e.sh never set imag's program scene to the camera under test. Whatever a
//! PRIOR session left on imag's program silently decided which camera imag's leg measured.
//!
//! ## The bug (live incident, 2026-07-11)
//!
//! The CAM=cam1 dedicated cert (RUN_ID 1573931971) FAILed its imag leg purely from test setup:
//! imag's program scene was still 'Cam 4' (leftover from the prior #674 restart experiment), so
//! the recording carried NDI CAM4 -- the 911003 burn configured on 'NDI CAM1' was absent
//! (fail-closed #585) while the cam1->strih->stream chain itself was ZERO loss end-to-end.
//!
//! ## The fix these tests lock (static read of the shell script + the new pure lib -- no rig,
//! no ssh, no live OBS)
//!
//! recording-e2e.sh now sources scripts/lib/imag-scene-route.sh (the SINGLE SOURCE OF TRUTH for
//! camera-name -> imag-scene-name, "cam1" -> "Cam 1" etc — the SAME "Cam {n}" pattern
//! imag_scenes.py itself seeds), saves imag's CURRENT program scene before routing it to the
//! camera-under-test's own scene (failing loud — via obs_phase2.py's existing `switch` non-black
//! self-check — if that scene is missing/dead), and restores the saved scene in cleanup(). Same
//! "no existing anchor line changes" discipline as the sibling `harness_recording_e2e_*` tests
//! (the #675 prevention pattern) — this is a pure ADDITION, not an edit of an existing line.

use std::process::Command;

fn lib_path() -> String {
    format!(
        "{}/scripts/lib/imag-scene-route.sh",
        env!("CARGO_MANIFEST_DIR")
    )
}

// --- pure function: imag_scene_for_camera (no ssh, no OBS, no rig) --------------------------

#[test]
fn imag_scene_for_camera_maps_1to1_by_camera_number() {
    for (cam, want) in [
        ("cam1", "Cam 1"),
        ("cam2", "Cam 2"),
        ("cam3", "Cam 3"),
        ("cam4", "Cam 4"),
        ("cam5", "Cam 5"),
        ("cam6", "Cam 6"),
    ] {
        let out = Command::new("bash")
            .arg("-c")
            .arg(format!(
                "set -euo pipefail; . '{}'; imag_scene_for_camera '{cam}'",
                lib_path()
            ))
            .output()
            .expect("run bash");
        assert!(
            out.status.success(),
            "#682: imag_scene_for_camera({cam}) must succeed. stderr={}",
            String::from_utf8_lossy(&out.stderr)
        );
        assert_eq!(
            String::from_utf8_lossy(&out.stdout),
            want,
            "#682: imag_scene_for_camera({cam}) must print '{want}' (imag_scenes.py's own \
             f\"Cam {{n}}\" pattern, verified live 2026-07-11)"
        );
    }
}

#[test]
fn imag_scene_for_camera_rejects_an_unknown_name() {
    let out = Command::new("bash")
        .arg("-c")
        .arg(format!(
            "set -uo pipefail; . '{}'; imag_scene_for_camera 'cam99'",
            lib_path()
        ))
        .output()
        .expect("run bash");
    assert!(
        !out.status.success(),
        "#682: imag_scene_for_camera must FAIL LOUD on an unknown camera name, never guess a scene"
    );
    assert!(
        String::from_utf8_lossy(&out.stdout).is_empty(),
        "#682: an unknown camera name must print no scene name at all"
    );
}

// --- pure function: imag_source_for_camera (#1135 — sibling of imag_scene_for_camera) -------

/// #1135: imag_source_for_camera maps a resolved source camera name to imag-nb's OWN NDI input
/// name ("cam1" -> "NDI CAM1", "cam3" -> "NDI CAM3", ...) — the SAME 1:1 pin imag_scenes.py seeds
/// (f"NDI CAM{n}"). rig-mode.sh derives IMAG_PROG_SOURCE off this so the imag burn target follows
/// the resolved source role, never a hard-pinned 'NDI CAM1'.
#[test]
fn imag_source_for_camera_maps_1to1_by_camera_number_1135() {
    for (cam, want) in [
        ("cam1", "NDI CAM1"),
        ("cam2", "NDI CAM2"),
        ("cam3", "NDI CAM3"),
        ("cam4", "NDI CAM4"),
        ("cam5", "NDI CAM5"),
        ("cam6", "NDI CAM6"),
    ] {
        let out = Command::new("bash")
            .arg("-c")
            .arg(format!(
                "set -euo pipefail; . '{}'; imag_source_for_camera '{cam}'",
                lib_path()
            ))
            .output()
            .expect("run bash");
        assert!(
            out.status.success(),
            "#1135: imag_source_for_camera({cam}) must succeed. stderr={}",
            String::from_utf8_lossy(&out.stderr)
        );
        assert_eq!(
            String::from_utf8_lossy(&out.stdout),
            want,
            "#1135: imag_source_for_camera({cam}) must print '{want}' (imag_scenes.py's own \
             f\"NDI CAM{{n}}\" 1:1 pin)"
        );
    }
}

#[test]
fn imag_source_for_camera_rejects_an_unknown_name_1135() {
    let out = Command::new("bash")
        .arg("-c")
        .arg(format!(
            "set -uo pipefail; . '{}'; imag_source_for_camera 'cam99'",
            lib_path()
        ))
        .output()
        .expect("run bash");
    assert!(
        !out.status.success(),
        "#1135: imag_source_for_camera must FAIL LOUD on an unknown camera name, never guess an input"
    );
    assert!(
        String::from_utf8_lossy(&out.stdout).is_empty(),
        "#1135: an unknown camera name must print no NDI input name at all"
    );
}
