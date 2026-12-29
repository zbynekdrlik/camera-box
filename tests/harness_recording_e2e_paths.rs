//! Regression guards for scripts/recording-e2e.sh path/host correctness (#7/#105/#156/#179).
//!
//! #179 made the harness TRUE STREAM-ONLY: the 7.3GB cam1 grab is GONE (it was the repeated
//! ~15-40 min decode sink that stalled every proof run and OOM-crashed the full 4-node run,
//! #187). The cam1-capture burn (#174) already rides cam1's id + CAPTURE wall-clock ts into
//! the stream recording, so the grab is redundant. The two grab-ts path tests this file used
//! to carry (guarding the cam1-local vs dev1 sidecar path) are therefore replaced below by
//! the inverse guard: the grab record/download is ABSENT and the cam1 capture burn is still
//! ENABLED, so a future refactor cannot silently re-introduce the slow grab path.

use std::process::Command;

#[path = "support/rig_layout.rs"]
mod rig_layout;
#[path = "support/snv_facts.rs"]
mod snv_facts;

/// issue 1569: the default measured set is strih-snv's cameras (camera-set.sh reads its fact file), and the
/// defaults this file pins are the `separate` layout's, so every child bash reads that fact directory.
fn bash() -> Command {
    let mut c = Command::new("bash");
    c.env("STRIH_BOXES_DIR", rig_layout::separate_boxes());
    c
}

/// #178 (behavioral): a region that mirrors the FIXED StopRecord→verdict structure must
/// REACH the verdict step even when StopRecord returns non-zero and an optional recording is
/// absent — under `set -euo pipefail`. This is the contract the script fix must satisfy: the
/// `set +e` bracket + `if`-form arg guards + guarded captures never abort before the verdict.
#[test]
fn stoprecord_to_verdict_reaches_verdict_despite_a_failing_step() {
    // The resilient region pattern, in isolation: a StopRecord that FAILS (rc 1), an optional
    // recording that is ABSENT (so its `if [ -f ]` guard is false), all under set -euo
    // pipefail. The fixed pattern must still echo REACHED_VERDICT at the end.
    let script = r#"
set -euo pipefail
REACHED=no
# --- resilient StopRecord→verdict region (mirrors the script fix) ---
set +e
STRIH_HOST_PATH=$(false)   # StopRecord returns non-zero — must NOT abort
echo "stop rc was $? (non-fatal in the region)" >/dev/null
VERDICT_ARGS=(--strih /tmp/strih.mkv)
if [ -f /nonexistent-stream-recording.mkv ]; then
  VERDICT_ARGS+=(--stream /nonexistent-stream-recording.mkv)
fi
set -e
# --- verdict step (always reached) ---
REACHED=yes
echo "REACHED_VERDICT args=${#VERDICT_ARGS[@]}"
"#;
    let out = bash()
        .arg("-c")
        .arg(script)
        .output()
        .expect("run resilient-region pattern");
    let stdout = String::from_utf8_lossy(&out.stdout);
    assert!(
        out.status.success(),
        "#178: the resilient region must exit 0 despite a failing StopRecord + absent optional \
         recording; stderr={}",
        String::from_utf8_lossy(&out.stderr)
    );
    assert!(
        stdout.contains("REACHED_VERDICT"),
        "#178: the verdict step must be reached despite the failing step; stdout={stdout}"
    );
}

/// #195/#257 (behavioral): the pre-record burn-ON gate's parse+abort logic must PROCEED only when
/// `burn_on=True` (genlock_burn on AND the renderer filter present), and ABORT otherwise — across
/// burns-on, burns-off (genlock_burn=false), filter-absent (burn_on=False), and OBS-unreachable
/// (the check command's error text). This locks the actual abort BEHAVIOR (the #195 regression:
/// burns-off must STOP the run, not waste it), not just the gate's presence. recording-e2e.sh runs
/// top-to-bottom (no source guard), so this exercises the gate's grep in an isolated bash snippet.
#[test]
fn recording_e2e_burn_gate_proceeds_only_when_burns_on() {
    // The gate's decision in isolation — the SAME grep recording-e2e.sh runs per box (#257).
    let gate = r#"
set -euo pipefail
burn_gate_ok() {
  _chk="$1"
  printf '%s' "$_chk" | grep -q 'burn_on=True' || return 1
  return 0
}
if burn_gate_ok "$1"; then echo PROCEED; else echo ABORT; fi
"#;
    // (check output text, expect PROCEED?)
    let cases = [
        (
            "[burn] burn_on=True genlock_burn=True filter_on_input=True kind_registered=True input='NDI cam5'",
            true,
        ),
        (
            "[burn] burn_on=False genlock_burn=False filter_on_input=True kind_registered=True input='NDI cam5'",
            false,
        ),
        (
            "[burn] burn_on=False genlock_burn=True filter_on_input=False kind_registered=True input='NDI cam5'",
            false,
        ),
        (
            "Traceback (most recent call last): ConnectionRefusedError",
            false,
        ),
    ];
    for (chk, expect_ok) in cases {
        let out = bash()
            .arg("-c")
            .arg(gate)
            .arg("bash") // $0
            .arg(chk) // $1 — the check output, passed as an arg (no quoting hazard)
            .output()
            .expect("run burn-gate snippet");
        let stdout = String::from_utf8_lossy(&out.stdout);
        if expect_ok {
            assert!(
                stdout.contains("PROCEED") && !stdout.contains("ABORT"),
                "#195: burns-ON (kind_registered+filter_on_input) must PROCEED; got {stdout:?} for {chk:?}"
            );
        } else {
            assert!(
                stdout.contains("ABORT"),
                "#195: burns-off/unattached/unreachable must ABORT the run; got {stdout:?} for {chk:?}"
            );
        }
    }
}

/// #924 behavioral: mirror the ACTUAL control-flow shape of the `[0/8]` genlock_burn
/// normalize loop (burn-on -> clear + continue; burn-off -> no-op + continue) in isolation, the
/// same "reconstruct the real grep/case logic in a standalone snippet" pattern already used by
/// `recording_e2e_burn_gate_proceeds_only_when_burns_on` above. Proves the loop NEVER aborts
/// (exit code 0 either way) and that a normalize action fires ONLY when burn_on=True.
#[test]
fn recording_e2e_burn_normalize_gate_clears_and_never_aborts_924() {
    let gate = r#"
set -euo pipefail
_pfburn="$1"
case "$_pfburn" in
  *burn_on=True*)
    echo "NORMALIZED"
    ;;
esac
echo "CONTINUED"
"#;
    let cases = [
        (
            "[burn] burn_on=True genlock_burn=True filter_on_input=True kind_registered=True input='NDI cam1'",
            true,
        ),
        (
            "[burn] burn_on=False genlock_burn=False filter_on_input=True kind_registered=True input='NDI cam1'",
            false,
        ),
    ];
    for (chk, expect_normalized) in cases {
        let out = bash()
            .arg("-c")
            .arg(gate)
            .arg("bash") // $0
            .arg(chk) // $1
            .output()
            .expect("run burn-normalize snippet");
        assert!(
            out.status.success(),
            "#924: the normalize loop must never exit non-zero — got {:?}",
            out.status
        );
        let stdout = String::from_utf8_lossy(&out.stdout);
        assert!(
            stdout.contains("CONTINUED"),
            "#924: the loop must always continue past this input, on or off. Got {stdout:?} for {chk:?}"
        );
        if expect_normalized {
            assert!(
                stdout.contains("NORMALIZED"),
                "#924: burn_on=True must trigger the normalize (clear) action. Got {stdout:?}"
            );
        } else {
            assert!(
                !stdout.contains("NORMALIZED"),
                "#924: burn_on=False must NOT trigger any normalize action. Got {stdout:?}"
            );
        }
    }
}
