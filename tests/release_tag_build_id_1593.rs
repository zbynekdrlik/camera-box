//! Issue 1593: `camera-box --version` names its build (`X.Y.Z+g<10 hex of the commit>`), and both
//! release checks must read that form. Release 1.8.31's main run refused its own tag with
//! `the built camera-box reports 1.8.31+g77cb6cb8c0, Cargo.toml says 1.8.31`, so v1.8.31 got no
//! tag and no GitHub Release.
//!
//! * `scripts/lib/release-version.sh` `release_binary_version_check` (the one check) and
//!   `release_tag_decision` (ci.yml `release-tag`) are run for real under `set -euo pipefail`;
//! * the release.yml step "The binary reports the tag's version" is cut out of the workflow and
//!   run for real against a stand-in binary.

use std::path::PathBuf;
use std::process::Command;

fn manifest_dir() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR"))
}

fn read(rel: &str) -> String {
    std::fs::read_to_string(manifest_dir().join(rel)).unwrap_or_else(|e| panic!("read {rel}: {e}"))
}

const LIB: &str = "scripts/lib/release-version.sh";
const MERGE: &str = "77cb6cb8c0e7f2476815816881219480b04ae3d9";
const OTHER: &str = "11939f642d7818770a0b264e7d57c2111fff6f4e";

/// Source the lib under the caller's `set -euo pipefail`, run `body` with `set +e`; values reach
/// bash as positional arguments, never inside the script text.
fn run_lib(body: &str, args: &[&str]) -> String {
    let harness = format!("set -euo pipefail\n. \"$LIB\"\nset +e\n{body}\n");
    let out = Command::new("bash")
        .arg("-c")
        .arg(&harness)
        .arg("harness")
        .args(args)
        .env("LIB", manifest_dir().join(LIB))
        .env("LC_ALL", "C.UTF-8")
        .output()
        .expect("run bash harness");
    let stderr = String::from_utf8_lossy(&out.stderr);
    assert!(
        out.status.success(),
        "harness exited non-zero: stdout={:?} stderr={stderr:?}",
        String::from_utf8_lossy(&out.stdout)
    );
    assert!(
        !stderr.contains("unbound variable"),
        "set -u tripped: {stderr}"
    );
    assert!(
        !stderr.contains("command not found"),
        "missing function: {stderr}"
    );
    String::from_utf8_lossy(&out.stdout).trim().to_string()
}

fn check(ver: &str, bin: &str, head: &str) -> String {
    run_lib(
        r#"out="$(release_binary_version_check "$1" "$2" "$3")"; echo "rc=$? $out""#,
        &[ver, bin, head],
    )
}

fn decide(ver: &str, bin: &str, tag_sha: &str, head: &str) -> String {
    run_lib(
        r#"out="$(release_tag_decision "$1" "$2" "$3" "$4")"; echo "rc=$? $out""#,
        &[ver, bin, tag_sha, head],
    )
}

#[test]
fn a_binary_built_from_the_merge_commit_passes_the_check() {
    assert_eq!(check("1.8.31", "1.8.31+g77cb6cb8c0", MERGE), "rc=0 OK");
}

#[test]
fn a_binary_that_names_no_commit_is_refused() {
    // Every build carries build.rs's `+g<commit>` since issue 1593, so a bare `X.Y.Z` is a binary whose
    // stamping regressed (or one from before 1593): its commit cannot be proven, so it is never released
    // (review of release 1.8.32, PR 1596 comment 7705291554).
    let out = check("1.8.31", "1.8.31", MERGE);
    assert!(
        out.starts_with("rc=1 FAIL:") && out.contains("names no commit"),
        "{out}"
    );
    let out = decide("1.8.31", "1.8.31", "", MERGE);
    assert!(
        out.starts_with("rc=1 FAIL:") && out.contains("names no commit"),
        "{out}"
    );
}

#[test]
fn the_check_refuses_another_version_another_commit_or_no_commit() {
    let out = check("1.8.31", "1.8.30+g77cb6cb8c0", MERGE);
    assert!(
        out.starts_with("rc=1 FAIL:") && out.contains("reports 1.8.30+g77cb6cb8c0"),
        "{out}"
    );
    let out = check("1.8.31", "1.8.31+g11939f642d", MERGE);
    assert!(
        out.starts_with("rc=1 FAIL:") && out.contains("1.8.31+g11939f642d") && out.contains(MERGE),
        "a binary built from another commit must never be released under this merge: {out}"
    );
    let out = check("1.8.31", "1.8.31+nogit", MERGE);
    assert!(
        out.starts_with("rc=1 FAIL:"),
        "a build with no commit: {out}"
    );
    let out = check("1.8.31", "1.8.31+g77cb6cb8c0", "");
    assert!(
        out.starts_with("rc=1 FAIL:"),
        "no commit to check against: {out}"
    );
    let out = check("1.8.31", "", MERGE);
    assert!(
        out.starts_with("rc=1 FAIL:") && out.contains("<unreadable>"),
        "{out}"
    );
    // the release part is compared whole, never as a prefix
    let out = check("1.8.3", "1.8.31+g77cb6cb8c0", MERGE);
    assert!(out.starts_with("rc=1 FAIL:"), "{out}");
}

#[test]
fn the_tag_decision_tags_the_1_8_31_merge_it_refused() {
    // the exact values of release 1.8.31's refused main run (49189398817)
    assert_eq!(
        decide("1.8.31", "1.8.31+g77cb6cb8c0", "", MERGE),
        "rc=0 CREATE"
    );
    assert_eq!(
        decide("1.8.31", "1.8.31+g77cb6cb8c0", MERGE, MERGE),
        "rc=0 EXISTS"
    );
    let out = decide("1.8.31", "1.8.31+g11939f642d", "", MERGE);
    assert!(out.starts_with("rc=1 FAIL:"), "{out}");
    let out = decide("1.8.31", "1.8.31+g77cb6cb8c0", OTHER, MERGE);
    assert!(
        out.starts_with("rc=1 FAIL:") && out.contains("next patch"),
        "a tag on another commit stays a loud FAIL: {out}"
    );
}

/// The `run: |` body of release.yml's step `name`, dedented.
fn release_yml_step(name: &str) -> String {
    let rel = read(".github/workflows/release.yml");
    let head = format!("- name: {name}\n");
    let start = rel
        .find(&head)
        .unwrap_or_else(|| panic!("release.yml has no step {name:?}"));
    let step = &rel[start..];
    let run = step.find("run: |\n").expect("the step has a run block") + "run: |\n".len();
    let body = &step[run..];
    let end = body.find("\n      - name:").unwrap_or(body.len());
    body[..end]
        .lines()
        .map(|l| l.strip_prefix("          ").unwrap_or(l.trim_start()))
        .collect::<Vec<_>>()
        .join("\n")
}

/// Run the release.yml version step in a scratch dir holding a stand-in
/// `target/release/camera-box` that prints `camera-box <version>`.
fn run_release_step(tag: &str, version: &str, sha: &str) -> (bool, String) {
    let body = release_yml_step("The binary reports the tag's version");
    let dir = tempfile::tempdir().expect("tempdir");
    std::fs::create_dir_all(dir.path().join("target/release")).unwrap();
    let bin = dir.path().join("target/release/camera-box");
    std::fs::write(
        &bin,
        "#!/bin/sh\nprintf 'camera-box %s\\n' \"$FAKE_VERSION\"\n",
    )
    .unwrap();
    std::os::unix::fs::symlink(manifest_dir().join("scripts"), dir.path().join("scripts")).unwrap();
    let out = Command::new("bash")
        .arg("-c")
        .arg(&body)
        .current_dir(dir.path())
        .env("TAG", tag)
        .env("GITHUB_SHA", sha)
        .env("FAKE_VERSION", version)
        .output()
        .expect("run the release.yml step");
    let text = format!(
        "{}{}",
        String::from_utf8_lossy(&out.stdout),
        String::from_utf8_lossy(&out.stderr)
    );
    (out.status.success(), text)
}

#[test]
fn release_yml_publishes_a_binary_that_names_its_commit() {
    let (ok, text) = run_release_step("v1.8.31", "1.8.31+g77cb6cb8c0", MERGE);
    assert!(
        ok,
        "release.yml must accept the build of the tagged commit: {text}"
    );
}

#[test]
fn release_yml_refuses_a_binary_of_another_version_or_commit() {
    let (ok, text) = run_release_step("v1.8.31", "1.8.30+g77cb6cb8c0", MERGE);
    assert!(!ok && text.contains("::error::"), "{text}");
    let (ok, text) = run_release_step("v1.8.31", "1.8.31+g11939f642d", MERGE);
    assert!(!ok && text.contains("::error::"), "{text}");
    let (ok, text) = run_release_step("v1.8.31", "1.8.31+nogit", MERGE);
    assert!(!ok && text.contains("::error::"), "{text}");
}
