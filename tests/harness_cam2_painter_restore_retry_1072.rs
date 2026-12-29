//! #1072 — E2E cleanup repeatedly left `cam2-painter.service` DEAD, killing later gate runs at
//! the `[0/8]` preflight ("optical injection leg DEAD"). Three previously-separate seams are
//! hardened here, each with its own regression test:
//!
//!   1. **cleanup restore = RETRY + fail-loud + CONDITIONAL dead-man disarm.** The old restore was
//!      a one-shot `systemctl start cam2-painter 2>/dev/null || true` whose failure was swallowed,
//!      followed by an UNCONDITIONAL `cam2_painter_deadman_disarm_cmds` — so a failed restore left
//!      the painter dead AND tore down the on-box self-heal net. The retry (a new #675 sourced-lib
//!      builder) tries again, fails LOUD, and the disarm is now guarded by the retry's success flag
//!      so a failed restore leaves the dead-man ARMED.
//!   2. **dead-man window unified to a PERIODIC ~5-min re-fire.** The old one-shot `--on-active=90min`
//!      left a SIGKILLed run's painter dark for up to 90 min. A periodic timer (`--on-unit-active`)
//!      with a ~5-min window re-fires until the painter is back; the existing `pgrep -x frame-probe`
//!      guard keeps every fire a no-op during a live run, so the short window never races the run.
//!   3. **[0/8] preflight makes EXACTLY ONE self-heal `systemctl start` + re-probe before refusing**
//!      (fail-closed): a standing painter a previous run left dead is given one recovery attempt
//!      instead of wasting the run outright.

use std::fs;
use std::path::PathBuf;

fn root() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR"))
}

fn read(rel: &str) -> String {
    let p = root().join(rel);
    fs::read_to_string(&p).unwrap_or_else(|e| panic!("read {}: {e}", p.display()))
}

// ---------------------------------------------------------------------------------------------
// (2) dead-man: PERIODIC re-fire, short window, guard retained.
// ---------------------------------------------------------------------------------------------

#[test]
fn deadman_is_a_periodic_refire_timer_1072() {
    let s = read("scripts/lib/cam2-painter-deadman.sh");
    assert!(
        s.contains("--on-unit-active"),
        "#1072: the dead-man must be a PERIODIC timer (systemd-run --on-unit-active) so it \
         re-fires and heals a standing painter within the window on ANY exit path — a one-shot \
         --on-active fires once and cannot recover a run killed after it already fired"
    );
}

#[test]
fn deadman_window_is_short_enough_for_a_5min_recovery_1072() {
    let s = read("scripts/lib/cam2-painter-deadman.sh");
    let line = s
        .lines()
        .find(|l| l.starts_with("CAM2_PAINTER_DEADMAN_MINUTES="))
        .expect("#1072: expected the window default");
    let mins: u32 = line
        .split(":-")
        .nth(1)
        .and_then(|t| t.trim_end_matches("}\"").trim_end_matches('}').parse().ok())
        .unwrap_or_else(|| panic!("#1072: could not parse the window from {line:?}"));
    assert!(
        mins <= 5,
        "#1072: a standing TEST painter must never be dark longer than ~5 min; the periodic \
         dead-man window is {mins} min. Mid-run safety comes from the pgrep-frame-probe guard \
         (a periodic fire during a live run is a no-op), NOT from a long one-shot delay."
    );
}

#[test]
fn deadman_keeps_the_frame_probe_guard_1072() {
    let s = read("scripts/lib/cam2-painter-deadman.sh");
    assert!(
        s.contains("pgrep -x frame-probe"),
        "#1072: shortening the window to ~5 min relies on the pgrep guard to no-op every fire \
         during a live run (frame-probe is running the whole run) — it must stay, or a periodic \
         fire mid-run would start a second painter (#440)"
    );
}
