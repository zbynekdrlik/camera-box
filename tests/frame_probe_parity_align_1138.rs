//! issue 1138 (mechanism half) — the cam2 frame-probe (steady-state painter) must never silently
//! LAG the current build: a pre-gate AUTO-ALIGN (the frame-probe sibling of the camera-box
//! `cambox_parity_align_before_gate`) deploys the candidate painter to cam2 every E2E run, so
//! pin+deploy advance together (orphan-PROOF), and the report-only [1/8] pin CONFIRMS it.
//!
//! The prior DETECTION + deploy-lib work merged report-only + DORMANT (no align, deployed only at
//! dev->main merge → the deployed painter drifted between merges, needing a MANUAL redeploy — the
//! live 2026-08-29 incident). These guards pin the mechanism so a refactor cannot silently un-wire
//! it again:
//!   (1) the pure align decision (`frame_probe_align_action`) grades cam2's deployed sha vs the
//!       candidate CI-artifact sha (NOCANDIDATE/UNKNOWN/NOACTIVE/OK/ALIGN, honours CAMBOX_OFFLINE_ACK);
//!   (2) the orchestrator (`frame_probe_parity_align_before_gate`) DEPLOYS on ALIGN, EXPORTS
//!       FRAME_PROBE_ALIGN_CI_BIN for the [1/8] pin, and SKIPS under the --no-main-pin soak;
//!   (3) `deploy-fleet.sh --frame-probe` WITHOUT --binary is a frame-probe-ONLY deploy (never a
//!       camera-box fleet deploy — the align must swap ONLY cam2's painter);
//!   (4) recording-e2e wires the align at [0/8] (before the [1/8] pin) and the [1/8] pin pins
//!       against FRAME_PROBE_ALIGN_CI_BIN.
//! Static-anchor + pure-lib + real-script-under-stubs guards only (Tier-0 #557: no cargo compile of
//! the shell under test).

use std::fs;
use std::path::PathBuf;
use std::process::Command;

fn manifest_dir() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR"))
}

fn read(rel: &str) -> String {
    let p = manifest_dir().join(rel);
    std::fs::read_to_string(&p).unwrap_or_else(|e| panic!("read {}: {e}", p.display()))
}

// ---------------------------------------------------------------------------
// (3) deploy-fleet.sh frame-probe-ONLY mode (--frame-probe WITHOUT --binary)
// ---------------------------------------------------------------------------

/// Run the REAL deploy-fleet.sh with `--frame-probe <fixture>` and NO --binary, under stubs, over
/// the given CAMERA_SET. `gh` FAILS loudly if invoked (a frame-probe-only deploy must NOT
/// download/deploy camera-box).
fn run_frame_probe_only_with_set(camera_set: &str) -> (bool, String) {
    let tmp = tempfile::tempdir().expect("tempdir");
    let bin = tmp.path().join("bin");
    fs::create_dir_all(&bin).unwrap();
    let fp = tmp.path().join("frame-probe-artifact");
    fs::write(&fp, b"FRAME-PROBE-ARTIFACT-1138\n").unwrap();

    let stub = |name: &str, body: &str| {
        let p = bin.join(name);
        fs::write(&p, body).unwrap();
        use std::os::unix::fs::PermissionsExt;
        let mut perm = fs::metadata(&p).unwrap().permissions();
        perm.set_mode(0o755);
        fs::set_permissions(&p, perm).unwrap();
    };
    stub("mount", "#!/usr/bin/env bash\nexit 0\n");
    stub("systemctl", "#!/usr/bin/env bash\nexit 0\n");
    // issue 1407: the swap's rw window closes through the shared verified close, which READS the
    // root mode — cam2's root reads read-only again (never the CI runner's own rw root).
    stub("findmnt", "#!/usr/bin/env bash\necho 'ro,relatime'\n");
    stub("sync", "#!/usr/bin/env bash\nexit 0\n");
    // issue 1407 (ROZHODNUTÉ 5996845165 Q2): the painter swap's rename is no longer `|| true`, and a
    // failure removes the sidecar. This harness runs the remote text on the HOST, so the box-side
    // `chmod` / `mv` / `rm` of a `/usr/local/bin/` path are no-op successes here (never the host's
    // own /usr/local/bin); any other path (the local artifact) goes to the real tool.
    for tool in ["chmod", "mv", "rm"] {
        stub(
            tool,
            &format!(
                "#!/usr/bin/env bash\ncase \"$*\" in */usr/local/bin/*) exit 0 ;; esac\ncommand -p {tool} \"$@\"\n"
            ),
        );
    }
    // The remote sha256sum must MATCH the local artifact so byte-verify passes. The local read is
    // on the artifact path; the remote read is on /usr/local/bin/frame-probe — return the same hash.
    stub("sha256sum", "#!/usr/bin/env bash\necho 'aaaa  '\"$1\"\n");
    // sshpass: drop `-p <pass>`, scp -> success, ssh -> execute the remote command through bash so
    // the mount/systemctl/sha256sum stubs run. Rewrite the absolute remote sha256sum path so the
    // PATH stub catches it consistently with the local read.
    stub(
        "sshpass",
        r#"#!/usr/bin/env bash
shift 2
mode="$1"; shift
if [ "$mode" = "scp" ]; then exit 0; fi
cmd="${@: -1}"
bash -c "$cmd"
"#,
    );
    // gh MUST NOT be called in frame-probe-only mode (no camera-box artifact download).
    stub(
        "gh",
        "#!/usr/bin/env bash\necho 'GH-CALLED-UNEXPECTEDLY' >&2\nexit 1\n",
    );

    let script = manifest_dir().join("scripts/deploy-fleet.sh");
    let path_env = format!(
        "{}:{}",
        bin.display(),
        std::env::var("PATH").unwrap_or_default()
    );
    let out = Command::new("bash")
        .arg(&script)
        .arg("--frame-probe")
        .arg(&fp)
        .env("PATH", &path_env)
        .env("CAMERA_SET", camera_set)
        .env("SSH_PASS", "x")
        .output()
        .expect("run deploy-fleet.sh frame-probe-only");
    (
        out.status.success(),
        format!(
            "{}{}",
            String::from_utf8_lossy(&out.stdout),
            String::from_utf8_lossy(&out.stderr)
        ),
    )
}

fn run_frame_probe_only() -> (bool, String) {
    run_frame_probe_only_with_set("cam2")
}

#[test]
fn deploy_fleet_frame_probe_only_mode_deploys_painter_without_camera_box() {
    let (ok, out) = run_frame_probe_only();
    assert!(
        ok,
        "deploy-fleet.sh --frame-probe (no --binary) must succeed in frame-probe-only mode; out:\n{out}"
    );
    assert!(
        !out.contains("GH-CALLED-UNEXPECTEDLY"),
        "frame-probe-only mode must NOT download/deploy camera-box (gh must not be called); out:\n{out}"
    );
    assert!(
        !out.contains("Deploying camera-box"),
        "frame-probe-only mode must NOT run the camera-box fleet deploy; out:\n{out}"
    );
    // review 1138 (🔵-4): require the byte-verify PROOF the swap actually happened, not the summary
    // banner (which also prints on the silent-skip path) — and assert the skip path did NOT run.
    assert!(
        out.contains("frame-probe byte-verify OK"),
        "frame-probe-only mode must actually swap + byte-verify the cam2 painter; out:\n{out}"
    );
    assert!(
        !out.contains("skipping cam2-painter deploy"),
        "frame-probe-only mode must NOT silent-skip the painter deploy; out:\n{out}"
    );
}

#[test]
fn deploy_fleet_frame_probe_only_fails_loud_when_cam2_not_in_set() {
    // review 1138 (🟡-1): the ONLY job of frame-probe-only mode is the cam2 painter deploy — a run
    // whose CAMERA_SET excludes cam2 must FAIL LOUD, never print the success banner over a skip.
    let (ok, out) = run_frame_probe_only_with_set("cam1 cam3");
    assert!(
        !ok,
        "frame-probe-only with cam2 NOT in the set must exit non-zero (no false success); out:\n{out}"
    );
    assert!(
        out.contains("cam2 (the painter) not in CAMERA_SET"),
        "frame-probe-only must name the cam2-not-in-set failure; out:\n{out}"
    );
    assert!(
        !out.contains("FRAME-PROBE DEPLOYED"),
        "frame-probe-only must NOT print the success banner when nothing was deployed; out:\n{out}"
    );
}

#[test]
fn deploy_fleet_frame_probe_only_uses_the_892_lifecycle() {
    // review 1138 (🔵-5): prove the frame-probe-only BRANCH calls deploy_frame_probe_to_painter
    // (the #892 enable-state-preserving lifecycle) — anchor on the branch condition and require the
    // call within a bounded window after it, not a bare file-wide `.contains` (which matches the
    // pre-existing function definition regardless of the branch).
    let s = read("scripts/deploy-fleet.sh");
    let branch = s
        .find(r#"if [ -n "$FRAME_PROBE_BIN" ] && [ -z "$BINARY" ] && [ -z "$RUN_ID" ]; then"#)
        .expect("#1138: deploy-fleet.sh must have the frame-probe-only branch condition");
    let window = &s[branch..(branch + 700).min(s.len())];
    assert!(
        window.contains("deploy_frame_probe_to_painter"),
        "#1138: the frame-probe-only branch must call deploy_frame_probe_to_painter (the #892 \
         lifecycle); window={window:?}"
    );
    // The branch must hard-check cam2 membership so a skip cannot report false success.
    assert!(
        window.contains("cam2 (the painter) not in CAMERA_SET"),
        "#1138 (review): the frame-probe-only branch must FAIL LOUD when cam2 is not in CAMERA_SET; \
         window={window:?}"
    );
    // The #892 decision itself lives in the deploy function (guards enable --now).
    assert!(
        s.contains("frame_probe_restore_enable_decision"),
        "#1138: the deploy must use the #892 enable-state-preserving decision"
    );
}
