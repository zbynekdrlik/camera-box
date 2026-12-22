//! #1060 — dev1-side fresh-OBS-start burn-reconcile watchdog
//! (scripts/obs-burn-reconcile-watchdog.sh + scripts/lib/obs-burn-reconcile-decision.sh).
//!
//! Background: issue 1057 closed the burn-resurrection window for the DELIBERATE dev1-driven
//! relaunch (launch-obs-genlock.sh's PLAN now directs a post-launch obs_burn_filter.py sweep-off).
//! Still open — the UNATTENDED strih/stream OBS start paths (box boot autostart, NL_STARTUP.ahk
//! obs64 auto-respawn, the issue-411 self-heal Task-Scheduler relaunch, all reusing
//! launch-obs-genlock.sh's emitted PowerShell which never touches the burn), where a saved
//! genlock_burn=true reloads onto the LIVE program and there is no on-box python/WS client to
//! clear it. This ONE dev1 watchdog covers all three at once because it keys on the OBS RESTART
//! (renderTotalFrames reset over the SAME WS obs_burn_filter speaks), not on which path caused it.
//!
//! Pure-shell / content tests — no rig, no real OBS/WS, no ssh. The pure decision lib is sourced
//! and its truth table asserted directly (mirrors harness_obs_session_watchdog_979.rs's style +
//! scripts/lib/obs-watchdog-decision.sh's own test discipline).

use std::path::PathBuf;
use std::process::Command;
#[path = "support/snv_facts.rs"]
mod snv_facts;
use snv_facts::snv;

fn manifest_dir() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR"))
}

fn read(rel: &str) -> String {
    let p = manifest_dir().join(rel);
    std::fs::read_to_string(&p).unwrap_or_else(|e| panic!("read {}: {e}", p.display()))
}

const WATCHDOG: &str = "scripts/obs-burn-reconcile-watchdog.sh";
const DECISION_LIB: &str = "scripts/lib/obs-burn-reconcile-decision.sh";
const SERVICE_UNIT: &str = "systemd/obs-burn-reconcile-watchdog.service";
const TIMER_UNIT: &str = "systemd/obs-burn-reconcile-watchdog.timer";
const README: &str = "systemd/obs-burn-reconcile-watchdog.README.md";

// ================================================================================================
// Pure decision lib: source it and assert the full truth table (the CI-side twin of
// tests/python/test_obs_burn_reconcile_decision.py).
// ================================================================================================

fn decide(fresh: u8, coordinated: u8, burn: u8) -> String {
    let lib = manifest_dir().join(DECISION_LIB);
    let script = format!(
        "set -uo pipefail\n. \"{}\"\nobs_burn_reconcile_decide {fresh} {coordinated} {burn}\n",
        lib.display()
    );
    let out = Command::new("bash")
        .arg("-c")
        .arg(&script)
        .output()
        .expect("run decide");
    assert!(
        out.status.success(),
        "decide exited nonzero: {}",
        String::from_utf8_lossy(&out.stderr)
    );
    String::from_utf8_lossy(&out.stdout).trim().to_string()
}

fn is_fresh_start(prev: &str, cur: &str) -> i32 {
    let lib = manifest_dir().join(DECISION_LIB);
    let script = format!(
        "set -uo pipefail\n. \"{}\"\nobs_burn_reconcile_is_fresh_start \"{prev}\" \"{cur}\"\n",
        lib.display()
    );
    Command::new("bash")
        .arg("-c")
        .arg(&script)
        .status()
        .expect("run is_fresh_start")
        .code()
        .unwrap_or(-1)
}

#[test]
fn not_a_fresh_start_is_always_noop() {
    // The KEY guard: a persistent TEST-mode burn (no restart) is never cleared, regardless of
    // coordination or whether a burn is present.
    for coord in [0u8, 1] {
        for burn in [0u8, 1] {
            assert_eq!(decide(0, coord, burn), "NOOP", "coord={coord} burn={burn}");
        }
    }
}

#[test]
fn fresh_start_but_coordinated_defers() {
    assert_eq!(decide(1, 1, 0), "DEFER");
    assert_eq!(decide(1, 1, 1), "DEFER");
}

#[test]
fn fresh_start_uncoordinated_with_burn_sweeps() {
    assert_eq!(decide(1, 0, 1), "SWEEP");
}

#[test]
fn fresh_start_uncoordinated_no_burn_is_clean() {
    assert_eq!(decide(1, 0, 0), "CLEAN");
}

#[test]
fn fresh_start_detection_tracks_render_total_frames_reset() {
    assert_eq!(
        is_fresh_start("", "5000"),
        1,
        "unknown baseline => seed only, NEVER a restart (invariant-#1 safety)"
    );
    assert_eq!(
        is_fresh_start("notanumber", "5000"),
        1,
        "corrupt baseline => seed only, never a restart"
    );
    assert_eq!(
        is_fresh_start("500000", "1200"),
        0,
        "counter reset => restart"
    );
    assert_eq!(
        is_fresh_start("1200", "500000"),
        1,
        "monotone climb => same session"
    );
    assert_eq!(
        is_fresh_start("500000", "500000"),
        1,
        "steady => same session"
    );
    assert_eq!(
        is_fresh_start("500000", ""),
        1,
        "unreadable current => not provably fresh"
    );
}

// ================================================================================================
// Content / wiring: ONE shared mechanism — never a second detector, never a hand-rolled WS client.
// ================================================================================================

#[test]
fn watchdog_uses_the_pure_decision_lib_never_inlined_logic() {
    let body = read(WATCHDOG);
    assert!(
        body.contains("lib/obs-burn-reconcile-decision.sh"),
        "must source the pure decision lib (obs_burn_reconcile_decide / _is_fresh_start)"
    );
    assert!(
        body.contains("obs_burn_reconcile_decide"),
        "must route the sweep/defer/noop decision through the pure function, not inline if/else"
    );
}

#[test]
fn watchdog_reuses_existing_coordination_primitives_never_a_new_one() {
    let body = read(WATCHDOG);
    // Issue 1394 review round 2: the "is the rig driven right now" read is ONE shared function in
    // rig-heartbeat.sh (rig_held_reason), built from the #281 heartbeat and the #830 lease; the
    // watchdog and scripts/cambox-ro-units-apply.sh both call it instead of two copies.
    assert!(
        body.contains("lib/rig-heartbeat.sh") && body.contains("rig_held_reason"),
        "coordination must reuse the shared rig-held read (rig_held_reason), never a new signal"
    );
    assert!(
        body.contains("lib/rig-lease.sh"),
        "coordination must ALSO honor the #830 rig lease (a live CI gate holding the rig)"
    );
    let lib = read("scripts/lib/rig-heartbeat.sh");
    let start = lib
        .find("rig_held_reason() {")
        .expect("rig-heartbeat.sh defines rig_held_reason");
    let held = &lib[start..start + lib[start..].find("\n}\n").expect("function end")];
    assert!(
        held.contains("rig_heartbeat_active") && held.contains("rig_lease_atom_holder"),
        "rig_held_reason must read the #281 rig-active heartbeat AND the #830 rig lease: {held}"
    );
}

#[test]
fn watchdog_routes_all_burn_and_ws_interaction_through_obs_burn_filter() {
    let body = read(WATCHDOG);
    // The fresh-start signal, the burn presence check, and the clear ALL go through the ONE
    // existing WS/enumerator tool — never a hand-rolled on-box WS client (issue 866 rejected that).
    assert!(
        body.contains("obs_burn_filter.py"),
        "must use obs_burn_filter.py"
    );
    assert!(
        body.contains("session-probe"),
        "fresh-start signal via obs_burn_filter session-probe"
    );
    assert!(
        body.contains("sweep-check"),
        "burn presence via obs_burn_filter sweep-check"
    );
    assert!(
        body.contains("sweep-off"),
        "the clear via obs_burn_filter sweep-off (#938/#1011)"
    );
}

#[test]
fn watchdog_fails_closed_on_an_unenumerable_box() {
    let body = read(WATCHDOG);
    // A failed GetInputList (sweep-check exit 2 = SWEEP_ENUM_FAILED) must NOT read as "clean" — an
    // out-of-set burn would be invisible (burn-target-enumeration rule, guard class #246/#844).
    assert!(
        body.contains("SWEEP_ENUM_FAILED") || body.contains("== 2") || body.contains("-eq 2"),
        "must handle sweep-check's enum-failure (exit 2) fail-closed, never as clean"
    );
}

#[test]
fn watchdog_fires_through_the_same_airuleset_notify_path() {
    let body = read(WATCHDOG);
    assert!(
        body.contains("airuleset.py") && body.contains("notify --body"),
        "must alert through the SAME airuleset.py notify path #391/#979 use"
    );
}

#[test]
fn watchdog_state_file_default_is_its_own() {
    let body = read(WATCHDOG);
    assert!(
        body.contains("camera-box-obs-burn-reconcile-watchdog.state"),
        "must use its OWN default state file, distinct from #391/#979's — it persists the \
         per-box renderTotalFrames baseline, not their confirm/throttle counters"
    );
}

#[test]
fn watchdog_baseline_is_durable_not_tmpfs() {
    let body = read(WATCHDOG);
    // #1060 review 🟡: the baseline must survive a dev1 reboot. A tmpfs baseline
    // (XDG_RUNTIME_DIR / /tmp) is wiped on reboot -> the first post-reboot pass reads prev="",
    // which combined with "unknown => fresh" would false-clear a persistent TEST burn. It lives in
    // the durable ~/.camera-box, never a runtime/tmp dir.
    assert!(
        body.contains("$HOME/.camera-box"),
        "the renderTotalFrames baseline must persist in the durable ~/.camera-box, not tmpfs"
    );
    assert!(
        !body.contains("XDG_RUNTIME_DIR") && !body.contains("STATE_DIR:-/tmp"),
        "must NOT default the state dir to tmpfs (a dev1 reboot would wipe the baseline)"
    );
}

#[test]
fn watchdog_retries_an_unresolved_burn() {
    let body = read(WATCHDOG);
    // #1060 review 🔵: a sweep-off that does not fully clear (or a fresh reconcile deferred to a
    // live gate, or an enum failure) must self-heal — it marks the box `unresolved` and retries on
    // later passes until read-back confirms clean, rather than leaving a burn on the LIVE program
    // with only a one-time alert.
    assert!(
        body.contains("_unresolved"),
        "must persist a per-box unresolved-burn flag so a partially-failed sweep self-heals"
    );
}

#[test]
fn watchdog_supports_dry_run() {
    let body = read(WATCHDOG);
    assert!(
        body.contains("--dry-run") && body.contains("DRY_RUN"),
        "must support --dry-run (measure + decide + LOG only, never sweep/alert) for live-verify"
    );
}

// ================================================================================================
// systemd units: committed but SHIP DISABLED (supervisor installs + live-verifies), same as
// #391/#979.
// ================================================================================================

#[test]
fn service_unit_execs_the_watchdog_script() {
    let svc = read(SERVICE_UNIT);
    assert!(
        svc.contains("obs-burn-reconcile-watchdog.sh"),
        "ExecStart must run the watchdog"
    );
    assert!(
        svc.contains("Type=oneshot"),
        "one measure/decide/reconcile pass per timer tick"
    );
}

#[test]
fn timer_unit_is_installable_and_periodic() {
    let timer = read(TIMER_UNIT);
    assert!(timer.contains("OnUnitActiveSec="), "must fire periodically");
    assert!(
        timer.contains("[Install]") && timer.contains("WantedBy=timers.target"),
        "must be enableable as a --user timer"
    );
}

#[test]
fn readme_documents_ships_disabled_and_supervisor_verify() {
    let doc = read(README).to_lowercase();
    assert!(
        doc.contains("disabled"),
        "README must state it ships DISABLED"
    );
    assert!(
        doc.contains("supervisor") && doc.contains("live-verif"),
        "README must state the supervisor installs + live-verifies before enabling"
    );
}

// ================================================================================================
// issue 1317 (M4) -- the roster derives from the ONE fleet list (`burn-reconcile` facet), never a
// literal Windows `strih`. The watch is OBS-WebSocket only (GetStats renderTotalFrames + the
// obs_burn_filter sweeps), so the production Linux strih-snv keeps the coverage.
// ================================================================================================

/// Source the watchdog (main is guarded), stub `process_box` to print the box it was handed, run
/// `main`, and return the `BOX <name> <host>` lines (the pass log goes to stderr).
fn roster(env: &[(&str, &str)]) -> String {
    let mut cmd = Command::new("bash");
    cmd.arg("-c")
        .arg(". \"$SCRIPT\"\nprocess_box() { printf 'BOX %s %s\\n' \"$1\" \"$2\"; }\nmain")
        .env("SCRIPT", manifest_dir().join(WATCHDOG))
        .env_remove("STRIH_HOST")
        .env_remove("STREAM_HOST")
        .env_remove("OBS_BURN_RECONCILE_BOXES")
        .env_remove("OBS_FLEET")
        .env_remove("OBS_FLEET_HOME");
    for (k, v) in env {
        cmd.env(k, v);
    }
    let out = cmd.output().expect("run bash harness");
    assert!(
        out.status.success(),
        "main failed: {}",
        String::from_utf8_lossy(&out.stderr)
    );
    String::from_utf8_lossy(&out.stdout).trim().to_string()
}

#[test]
fn watchdog_roster_derives_from_the_burn_reconcile_fleet_facet_1317() {
    let body = read(WATCHDOG);
    assert!(
        body.contains("lib/obs-fleet.sh") && body.contains("obs_fleet_boxes burn-reconcile"),
        "the roster must derive from the obs-fleet `burn-reconcile` facet"
    );
    assert!(
        !body.contains("process_box strih"),
        "the literal Windows `strih` roster must be gone"
    );
    assert_eq!(
        roster(&[]),
        snv("BOX strih-snv @STRIH_SNV@\nBOX stream-snv @STREAM_SNV@"),
        "the default pass reconciles the production strih-snv + stream-snv"
    );
}

#[test]
fn watchdog_roster_keeps_the_host_and_roster_env_overrides_1317() {
    assert_eq!(
        roster(&[("STRIH_HOST", "192.0.2.11"), ("STREAM_HOST", "192.0.2.12")]),
        "BOX strih-snv 192.0.2.11\nBOX stream-snv 192.0.2.12",
        "STRIH_HOST keeps repointing the strih (now strih-snv), STREAM_HOST the stream-snv box"
    );
    assert_eq!(
        roster(&[("OBS_BURN_RECONCILE_BOXES", &snv("stream-snv|@STREAM_SNV@"))]),
        snv("BOX stream-snv @STREAM_SNV@"),
        "the roster override is authoritative"
    );
}

#[test]
fn watchdog_roster_skips_a_traveling_box_while_away_1317() {
    assert_eq!(
        roster(&[
            (
                "OBS_BURN_RECONCILE_BOXES",
                &snv("stream-snv|@STREAM_SNV@ resolume-snv|resolume.lan")
            ),
            ("OBS_FLEET_HOME", "nobody"),
        ]),
        snv("BOX stream-snv @STREAM_SNV@"),
        "a traveling box that is away is never probed"
    );
}
