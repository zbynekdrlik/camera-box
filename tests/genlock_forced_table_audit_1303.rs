//! #1303 part 4 — the report-only per-box-class certified-table AUDIO-parity audit.
//!
//! Two halves, both Tier-0 (no rig, no compiled binary at runtime beyond the crate itself). The
//! Rust API classification tests over `camera_box::genlock_forced_table_audit` assert concrete
//! verdicts for each expectation class and both mismatch directions, so each can FAIL. The
//! sourced-bash replica `scripts/lib/genlock-forced-table-audit.sh` gets print-shape tests
//! (run_sourced style, like tests/harness_cg_chain_verify_1300.rs), plus a PARITY gate pinning the
//! bash verdict to the Rust `audio_verdict` over a fixed vector set so the two can never drift.

use camera_box::genlock_forced_table_audit::{
    any_mismatch, audit_box, classify, expected_audio, AudioExpectation, AudioVerdict, BoxClass,
    NdiInput,
};

fn input(name: &str, ndi_audio: bool, yuv_range: &str) -> NdiInput {
    NdiInput {
        name: name.to_string(),
        ndi_audio,
        yuv_range: yuv_range.to_string(),
        yuv_colorspace: String::new(),
    }
}

// ---- Rust API classification (each can FAIL) --------------------------------------------------

#[test]
fn rust_program_source_audio_off_is_the_live_defect() {
    let a = classify(
        BoxClass::Resolume,
        &input("sp-slow_video", false, "partial"),
    );
    assert_eq!(a.expected, AudioExpectation::ExpectedAudio);
    assert_eq!(a.verdict, AudioVerdict::MismatchProgramSilent);
    assert!(
        a.yuv_partial_on_program,
        "forced-partial program source -> yuv advisory"
    );
}

#[test]
fn rust_camera_audio_on_is_a_mismatch_but_silent_is_ok() {
    assert_eq!(
        classify(BoxClass::Strih, &input("CAM2 (usb)", true, "")).verdict,
        AudioVerdict::MismatchCameraAudible
    );
    assert_eq!(
        classify(BoxClass::Strih, &input("CAM2 (usb)", false, "")).verdict,
        AudioVerdict::Ok
    );
}

#[test]
fn rust_box_defaults_split_camera_chain_vs_cg() {
    assert_eq!(
        expected_audio(BoxClass::Imag, "odd"),
        AudioExpectation::ExpectedSilent
    );
    assert_eq!(
        expected_audio(BoxClass::Resolume, "odd"),
        AudioExpectation::ExpectedAudio
    );
}

#[test]
fn rust_any_mismatch_summary() {
    let clean = audit_box(BoxClass::Resolume, &[input("sp-fast_video", true, "full")]);
    assert!(!any_mismatch(&clean));
    let dirty = audit_box(BoxClass::Resolume, &[input("sp-fast_video", false, "full")]);
    assert!(any_mismatch(&dirty));
}

// ---- Certified per-box table (#1303 owner ruling 2026-09-15) -----------------------------------
//
// „žiadny — zvuk na strih/stream ide cez Dante, NDI audio ostáva vypnuté" — program audio over NDI
// exists on the cg OBS (resolume) ONLY; strih/stream/imag carry the mastered mix over Dante/ASIO, so
// EVERY NDI input there is silent and NDI audio ENABLED on any of them is the double-audio defect.
// These vectors are the live deploy-preflight rows (must grade OK), the inverse (audible on a silent
// box = a mismatch), and the resolume program/camera pins.

#[test]
fn certified_strih_stream_program_rows_are_ok_1303() {
    // The FALSE MISMATCH-PROGRAM-SILENT rows from the 15.9 12:08 preflight whose inputs still exist
    // (issue 1380: the stream music input was removed on 27.9.2026): with NDI audio OFF on a
    // strih/stream program input, the certified table grades OK (Dante carries the audio).
    assert_eq!(
        classify(BoxClass::Strih, &input("cg", false, "")).verdict,
        AudioVerdict::Ok
    );
    assert_eq!(
        classify(BoxClass::Strih, &input("NDI 2ME PGM (mv)", false, "")).verdict,
        AudioVerdict::Ok
    );
    assert_eq!(
        classify(BoxClass::Stream, &input("NDI 2ME PGM", false, "")).verdict,
        AudioVerdict::Ok
    );
    assert_eq!(
        classify(BoxClass::Stream, &input("NDIA cg stream", false, "")).verdict,
        AudioVerdict::Ok
    );
}

#[test]
fn certified_audible_on_a_silent_box_is_a_mismatch_1303() {
    // The inverse: NDI audio ENABLED on a strih/stream input is the double-audio hazard the owner
    // named -> a mismatch (not OK). (The specific MISMATCH-AUDIBLE token is pinned in the GREEN
    // variant test + the parity gate.)
    assert!(
        classify(BoxClass::Stream, &input("NDIA cg stream", true, ""))
            .verdict
            .is_mismatch()
    );
    assert!(classify(BoxClass::Strih, &input("cg", true, ""))
        .verdict
        .is_mismatch());
}

#[test]
fn certified_resolume_is_the_only_program_audio_box_1303() {
    // resolume keeps the program->audio / camera->silent table.
    assert_eq!(
        classify(BoxClass::Resolume, &input("sp-fast_video", true, "")).verdict,
        AudioVerdict::Ok
    );
    assert_eq!(
        classify(BoxClass::Resolume, &input("sp-fast_video", false, "")).verdict,
        AudioVerdict::MismatchProgramSilent
    );
    assert_eq!(
        classify(BoxClass::Resolume, &input("NDI cam1", true, "")).verdict,
        AudioVerdict::MismatchCameraAudible
    );
}

#[test]
fn certified_yuv_advisory_covers_program_video_on_dante_fed_boxes_1303() {
    // A forced `yuv_range=partial` on a program VIDEO input still colour-shifts a full-range sender
    // regardless of audio routing, so the report-only yuv advisory must fire on strih/stream/imag
    // program inputs too (their audio is silent now), not only on resolume — it is a VIDEO concern,
    // decoupled from the audio expectation.
    assert!(classify(BoxClass::Strih, &input("cg", false, "partial")).yuv_partial_on_program);
    assert!(
        classify(BoxClass::Stream, &input("NDI 2ME PGM", false, "partial")).yuv_partial_on_program
    );
    // a camera at partial is still NOT flagged (partial is the correct camera range).
    assert!(
        !classify(BoxClass::Strih, &input("CAM3 (usb)", false, "partial")).yuv_partial_on_program
    );
    // resolume program input unchanged.
    assert!(
        classify(BoxClass::Resolume, &input("sp-slow_video", true, "partial"))
            .yuv_partial_on_program
    );
}
