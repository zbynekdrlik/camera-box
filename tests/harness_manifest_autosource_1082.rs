//! Behavioral guard for `scripts/lib/manifest-autosource.sh` (#1082) — the best-effort layer that
//! makes the `[0/8]` version-integrity gate's byte facet a genuine POINTER to CI truth: it
//! auto-sources each box's CI-authoritative BUNDLE_MANIFEST for its OWN marker SHA and gathers imag's
//! deployed `.so` sha256s over ssh, so the gate compares DEPLOYED bytes (not just the hand-written
//! GENLOCK_BUILD_SHA marker) against the manifest.
//!
//! Everything here is BEST-EFFORT: a fetch/gather failure yields `""` so the caller omits the arg and
//! the gate facet stays DORMANT (opt-in) — never a spurious refuse. `gh run download` and the imag
//! ssh gather are isolated behind env-overridable command seams (#836 executable-fixture), so this
//! whole path is proven offline with NO gh, NO ssh, NO network.

use std::io::Write;
use std::path::PathBuf;
use std::process::Command;

fn manifest_dir() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR"))
}

fn lib() -> PathBuf {
    let p = manifest_dir().join("scripts/lib/manifest-autosource.sh");
    assert!(p.exists(), "{} not found", p.display());
    p
}

/// Source the lib (its `set +e` is applied by the harness after the source, mirroring the gate's own
/// run_sourced) and run `body`, returning stdout. extra_env threads the #836 fixture seams.
fn run_sourced(body: &str, extra_env: &[(&str, &str)]) -> String {
    let harness = format!("set -uo pipefail\n. \"$LIB\"\nset +e\n{body}");
    let mut cmd = Command::new("bash");
    cmd.arg("-c").arg(&harness).env("LIB", lib());
    for (k, v) in extra_env {
        cmd.env(k, v);
    }
    let out = cmd.output().expect("run bash harness");
    assert!(
        out.status.success(),
        "sourced harness exited non-zero.\nstdout={:?}\nstderr={:?}",
        String::from_utf8_lossy(&out.stdout),
        String::from_utf8_lossy(&out.stderr)
    );
    String::from_utf8_lossy(&out.stdout).into_owned()
}

fn tmpdir() -> PathBuf {
    let d = std::env::temp_dir().join(format!("mas-test-{}-{}", std::process::id(), rand_suffix()));
    std::fs::create_dir_all(&d).unwrap();
    d
}

fn rand_suffix() -> u128 {
    std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .unwrap()
        .as_nanos()
}

fn write_file(dir: &std::path::Path, name: &str, body: &str) -> PathBuf {
    let p = dir.join(name);
    let mut f = std::fs::File::create(&p).unwrap();
    f.write_all(body.as_bytes()).unwrap();
    p
}

#[test]
fn manifest_autosource_state_has_key_gates_on_a_nonempty_value() {
    let dir = tmpdir();
    let with = write_file(
        &dir,
        "with.json",
        "{\"obs_dll_sha256\":\"deadbeefcafebabe0000000000000000000000000000000000000000deadbeef\"}",
    );
    let without = write_file(&dir, "without.json", "{\"obs_version\":\"32.1.2\"}");
    let empty = write_file(&dir, "empty.json", "{\"obs_dll_sha256\":\"\"}");
    let out_with = run_sourced(
        "manifest_autosource_state_has_key \"$F\" obs_dll_sha256 && echo YES || echo NO",
        &[("F", with.to_str().unwrap())],
    );
    let out_without = run_sourced(
        "manifest_autosource_state_has_key \"$F\" obs_dll_sha256 && echo YES || echo NO",
        &[("F", without.to_str().unwrap())],
    );
    let out_empty = run_sourced(
        "manifest_autosource_state_has_key \"$F\" obs_dll_sha256 && echo YES || echo NO",
        &[("F", empty.to_str().unwrap())],
    );
    assert_eq!(
        out_with.trim(),
        "YES",
        "a box reporting the byte key -> auto-source engages"
    );
    assert_eq!(
        out_without.trim(),
        "NO",
        "a box NOT reporting the key -> stay dormant"
    );
    assert_eq!(
        out_empty.trim(),
        "NO",
        "an EMPTY key value must not count as reported (would flip obs_dll_sha256 UNKNOWN)"
    );
    let _ = std::fs::remove_dir_all(&dir);
}
