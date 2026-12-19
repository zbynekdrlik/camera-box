//! The pinned vstack sources, read from cargo's git checkouts (the root Cargo.toml depends on both
//! tags, so each whole tag is on disk). `tests/python/vstack_src.py` is the same lookup for pytest.
//! Use with `#[path = "support/vstack.rs"] mod vstack;`.
//!
//! Issue 1599: the deployed capture program is the release `scripts/capture-release.pin` names, so
//! that is the source a script or a vendored file is held to ([`read`], [`cambox`]). The strih OBS
//! build links its JPEG XS archive from `scripts/vstack-release.pin` ([`ffi_read`], [`ffi_path`]).

#![allow(dead_code)] // each test binary uses part of this file

use std::path::{Path, PathBuf};

const CAPTURE: (&str, &str) = ("scripts/capture-release.pin", "CAPTURE_RELEASE_COMMIT");
const FFI: (&str, &str) = ("scripts/vstack-release.pin", "VSTACK_RELEASE_COMMIT");

/// The value of KEY in the pin file FILE of this checkout.
pub fn pin(file: &str, key: &str) -> String {
    let p = Path::new(env!("CARGO_MANIFEST_DIR")).join(file);
    read_path(&p)
        .lines()
        .find_map(|l| l.strip_prefix(&format!("{key}=")))
        .unwrap_or_else(|| panic!("no {key} in {}", p.display()))
        .to_string()
}

/// `<cargo home>/git/checkouts/vstack-<hash>/<short commit>/`, the checkout of the pinned commit.
fn root((file, key): (&str, &str)) -> PathBuf {
    let commit = pin(file, key);
    let home = std::env::var("CARGO_HOME")
        .map(PathBuf::from)
        .unwrap_or_else(|_| PathBuf::from(std::env::var("HOME").unwrap()).join(".cargo"));
    let checkouts = home.join("git/checkouts");
    for db in std::fs::read_dir(&checkouts).expect("the cargo git checkouts") {
        let db = db.unwrap().path();
        if !db
            .file_name()
            .unwrap()
            .to_string_lossy()
            .starts_with("vstack-")
        {
            continue;
        }
        for co in std::fs::read_dir(&db).unwrap() {
            let dir = co.unwrap().path();
            let name = dir.file_name().unwrap().to_string_lossy().into_owned();
            if commit.starts_with(&name) && dir.join("rig/core/Cargo.toml").exists() {
                return dir;
            }
        }
    }
    panic!(
        "no checkout of vstack {commit} under {}",
        checkouts.display()
    );
}

/// The text of a file inside the pinned capture release's tag.
pub fn read(rel: &str) -> String {
    read_path(&root(CAPTURE).join(rel))
}

/// The text of a file of the capture program's crate (`cambox/` in vstack), e.g. `src/run.rs`.
pub fn cambox(rel: &str) -> String {
    read_path(&root(CAPTURE).join("vcapture").join(rel))
}

/// A path inside the tag the strih OBS build links.
pub fn ffi_path(rel: &str) -> PathBuf {
    root(FFI).join(rel)
}

/// The text of a file inside the tag the strih OBS build links.
pub fn ffi_read(rel: &str) -> String {
    read_path(&ffi_path(rel))
}

fn read_path(p: &Path) -> String {
    std::fs::read_to_string(p).unwrap_or_else(|e| panic!("{}: {e}", p.display()))
}
