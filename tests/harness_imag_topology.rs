//! #462 (EPIC #466 Topology v2, Phase 4 script integration) — imag-nb as a THIRD recorded+decoded
//! node in `scripts/recording-e2e.sh` + `scripts/render-budget-gate.py`'s docstring example.
//!
//! The recording-verdict SIDE (`--imag`, the 6th NodeSpec, `imag_capture_fps`, the optical-AND-burn
//! gate) was already wired by #461/#463 — these guards lock the SCRIPT wiring that was genuinely
//! missing: the [0/8] reachability preflight, the [4d/8] render-budget-gate call site, the
//! [5/8]..[8/8] record→decode→merge pipeline, and the shared BURN_TARGETS safety array. Pure static
//! (`fs::read_to_string` + substring/ordering asserts) — mirrors harness_recording_e2e_paths.rs and
//! harness_render_budget_gate.rs's style; no OBS, no ssh, no live rig.

use std::fs;

fn read(p: &str) -> String {
    let path = format!("{}/{}", env!("CARGO_MANIFEST_DIR"), p);
    fs::read_to_string(&path).unwrap_or_else(|e| panic!("read {path}: {e}"))
}

/// #526: pin the VERIFIED physical camera <-> NDI-name mapping. Live-checked 2026-07-05 (all 6
/// boxes up): box 10.77.9.61 -> "CAM1 (usb)" ... .66 -> "CAM6 (usb)" — a clean 1:1 by box number,
/// so the multiview tile order (scene list MV Cam 1..6) matches the physical camera numbering the
/// cutter expects. Guard the 1:1 binding in imag_scenes.py so a silent reorder can't drift it.
#[test]
fn imag_scenes_pins_verified_1to1_camera_mapping_526() {
    let s = read("scripts/imag_scenes.py");
    assert!(
        s.contains(r#"f"CAM{n} (usb)""#),
        "#526: imag_scenes.py must bind each scene 1:1 to \"CAM{{n}} (usb)\" (the verified \
         physical box-number mapping)."
    );
    assert!(
        s.contains(r#"f"MV Cam {n}""#),
        "#526: the low-bw twin scenes must be named \"MV Cam {{n}}\" so the multiview tile order \
         = physical camera order 1..6."
    );
    assert!(
        s.contains("VERIFIED physical camera") && s.contains("10.77.9.61"),
        "#526: the verified box<->NDI mapping must be documented in imag_scenes.py so the pin is \
         auditable (not a bare magic 1:1)."
    );
}

/// #502/#847: imag must run on a named ADVANCED profile with a native-1080p60 mkv recording, not
/// the naive default Simple profile (x264 @ 6 Mbps 'Stream' quality, which softens the E2E
/// QR/burns). imag records its own program for the topology-v2 verdict, so the recording must be
/// native-resolution + high quality. Verified live 2026-07-05: produces a 1920x1080@60 h264-NVENC
/// .mkv on the INCUMBENT (RTX 5050) box.
///
/// #847 SUPERSEDES this test's original premise: the recording encoder is no longer a hardcoded
/// `obs_nvenc_h264_tex` literal -- the replacement notebook (10.77.9.187, Intel iGPU only) never
/// initializes NVENC, so a hardcoded-NVENC seed silently produced 0-byte recordings there (live-
/// diagnosed, see the #847 issue). `seed_profile()` now takes `has_discrete_nvidia` and derives
/// the encoder via `select_rec_encoder()`: NVENC when a discrete NVIDIA GPU is present (byte-for-
/// byte unchanged for the incumbent box); since #1143 the selection delegates to the Tier-0 pure
/// `imag_record_encoder.choose_record_encoder` (VAAPI-texture default on the Intel bundle,
/// x264 fallback) -- NEVER qsv
/// (live-tested and confirmed unreliable on this hardware/build, see the #847 design comment).
/// Pin the NEW hardware-aware contract instead of the old hardcoded one.
#[test]
fn imag_scenes_seeds_advanced_hardware_aware_recording_profile_847() {
    let s = read("scripts/imag_scenes.py");
    for needle in [
        r#""profileName": "imag-60fps""#,
        r#"("Output", "Mode", "Advanced")"#,
        r#"("AdvOut", "RecEncoder", rec_encoder)"#,
        r#"("AdvOut", "RecRescale", "false")"#,
        r#"("AdvOut", "RecFormat2", "mkv")"#,
        "rec_encoder = select_rec_encoder(has_discrete_nvidia)",
        "def select_rec_encoder(has_discrete_nvidia: bool, available_encoders=None) -> str:",
        "return imag_record_encoder.choose_record_encoder(has_discrete_nvidia, available_encoders)",
    ] {
        assert!(
            s.contains(needle),
            "#847: imag_scenes.py must contain `{needle}` (Advanced, hardware-aware-encoder, \
             native-1080p mkv recording profile, applied before the scene seed)"
        );
    }
    // Never qsv as an actual RecEncoder VALUE (a quoted string literal) -- live-tested and
    // confirmed unreliable on this hardware/build (MFX_ERR_UNSUPPORTED at Init()); shipping it
    // would silently reproduce the exact zero-bytes failure #847 exists to fix. The design-
    // rationale comment above mentions the bare (unquoted) name "obs_qsv11_v2" for context, which
    // is fine -- only a QUOTED literal (something the code could actually return/assign) is banned.
    assert!(
        !s.contains("\"obs_qsv11"),
        "#847: imag_scenes.py must never select a qsv encoder id as a string literal -- \
         live-proven unreliable on 10.77.9.187"
    );
}
