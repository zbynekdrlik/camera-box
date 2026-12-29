//! #872 — every place that stops the PERMANENT `cam2-painter.service` must first arm an ON-BOX
//! dead-man timer that restarts it, and `cleanup()` must disarm that timer.
//!
//! ## The bug
//!
//! `scripts/recording-e2e.sh` stops the #863 always-on painter in three places (`_cam2_prep` on
//! both branches of the ALL_CAMBOX split, and the `[3/8]` fb0-free step) and restarts it in
//! exactly one: `cleanup()`, the bash `EXIT` trap. A SIGKILLed run never runs that trap, so the
//! painter stays stopped and cam2's interkom return monitor goes dark indefinitely. This is not a
//! rare path — `full-path-e2e.yml`'s concurrency group is `cancel-in-progress: true`, so ANY push
//! to `dev` cancels an in-flight hardware run. Live on 2026-07-29: stopped at 21:31:56, found
//! `inactive`/`enabled` at 01:03 — 3.5 hours dark across three subsequent runs.
//!
//! ## The fix
//!
//! Arm `systemd-run --on-active=<N>min --unit=cam2-painter-deadman systemctl start cam2-painter`
//! on the box BEFORE stopping the unit, and disarm it in `cleanup()` next to the existing start.
//! Normal exit is unchanged; a killed run self-heals on the box with no dev1 involvement.
//!
//! Bounding matters (the #869 lesson): each arm of the branch must be checked inside its OWN byte
//! range, or the sibling arm's correct call satisfies the assertion vacuously.

use std::fs;
use std::path::PathBuf;

/// The dead-man must never fire while a run is genuinely still in progress. Two guards:
/// the delay comfortably exceeds the longest run, AND the action refuses to start the permanent
/// painter while the harness's own `frame-probe` still owns the framebuffer. Without the second,
/// a run that outlives the delay gets TWO painters on one /dev/fb0 under different run-ids —
/// verbatim the #440 artifact the stop exists to prevent.
#[test]
fn deadman_refuses_to_start_the_painter_while_a_frame_probe_is_running_872() {
    let p = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("scripts/lib/cam2-painter-deadman.sh");
    let s = fs::read_to_string(&p).unwrap_or_else(|e| panic!("read {}: {e}", p.display()));
    assert!(
        s.contains("pgrep -x frame-probe"),
        "#872: the dead-man action must check for a live frame-probe before starting the \
         permanent painter, or a run outliving the delay gets two painters on one framebuffer"
    );
    let guard = s
        .find("pgrep -x frame-probe")
        .expect("#872: expected the frame-probe guard");
    let start = s
        .find("systemctl start cam2-painter'")
        .expect("#872: expected the guarded start inside the dead-man action");
    assert!(
        guard < start,
        "#872: the frame-probe check must precede the start (guard {guard}, start {start})"
    );
}

/// SUPERSEDED BY #1072 (2026-08-15). This test previously asserted `mins >= 60`, because the
/// dead-man was a ONE-SHOT `--on-active` timer whose ONLY protection against firing mid-run was a
/// delay longer than the longest run. #1072 replaced that with a PERIODIC re-fire (`--on-unit-active`)
/// on a SHORT (~5-min) window: mid-run safety now comes ENTIRELY from the `pgrep -x frame-probe`
/// guard (verified by `deadman_refuses_to_start_the_painter_while_a_frame_probe_is_running_872`
/// above — every periodic fire during a live run is a no-op because the harness's own frame-probe
/// is running the whole run), and the short window is what lets a SIGKILLed run's standing painter
/// recover within ~5 min instead of up to 90. So the invariant flips: the window must now be SHORT,
/// and the periodic + guard combination is what keeps it safe. Kept in this file (renamed) so the
/// old >=60 rule cannot silently return.
#[test]
fn deadman_window_is_short_and_made_safe_by_the_periodic_guard_1072() {
    let p = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("scripts/lib/cam2-painter-deadman.sh");
    let s = fs::read_to_string(&p).unwrap_or_else(|e| panic!("read {}: {e}", p.display()));
    let line = s
        .lines()
        .find(|l| l.starts_with("CAM2_PAINTER_DEADMAN_MINUTES="))
        .expect("#872/#1072: expected the window default");
    let mins: u32 = line
        .split(":-")
        .nth(1)
        .and_then(|t| t.trim_end_matches("}\"").trim_end_matches('}').parse().ok())
        .unwrap_or_else(|| panic!("#1072: could not parse the window from {line:?}"));
    assert!(
        mins <= 5,
        "#1072: the dead-man window is now a SHORT periodic re-fire ({mins} min) so a standing \
         TEST painter is never dark longer than ~5 min; mid-run safety is the pgrep guard, not a \
         long delay. The old #872 `>= 60` one-shot rule is superseded."
    );
    assert!(
        s.contains("--on-unit-active"),
        "#1072: a short window is ONLY safe as a PERIODIC re-fire (--on-unit-active) — a short \
         one-shot would fire once and could not recover a run killed after it already fired"
    );
}
