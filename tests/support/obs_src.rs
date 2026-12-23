//! The sources of the OBS the rig runs: the pinned obs release (`scripts/obs-release.pin`), read from
//! cargo's git checkout of its tag (the root Cargo.toml depends on it). `tests/python/obs_src.py` is the
//! same lookup for pytest. Use with `#[path = "support/obs_src.rs"] mod obs_src;`.
//!
//! Issue 1599: this repository has no copy of OBS. A path under `vendor/obs-studio`, `vendor/distroav`,
//! `vendor/obs-vban` or `vendor/av-sync-dock` is a path in the obs repository.

#![allow(dead_code)] // each test binary uses part of this file

use std::path::{Path, PathBuf};

const OBS_TREES: [&str; 4] = [
    "vendor/obs-studio",
    "vendor/distroav",
    "vendor/obs-vban",
    "vendor/av-sync-dock",
];

fn here() -> &'static Path {
    Path::new(env!("CARGO_MANIFEST_DIR"))
}

/// `<cargo home>/git/checkouts/obs-<hash>/<short commit>/`, the checkout of the pinned commit.
pub fn root() -> PathBuf {
    let pin = here().join("scripts/obs-release.pin");
    let text = std::fs::read_to_string(&pin).expect("scripts/obs-release.pin");
    let commit = text
        .lines()
        .find_map(|l| l.strip_prefix("OBS_RELEASE_COMMIT="))
        .expect("OBS_RELEASE_COMMIT in scripts/obs-release.pin");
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
            .starts_with("obs-")
        {
            continue;
        }
        for co in std::fs::read_dir(&db).unwrap() {
            let dir = co.unwrap().path();
            let name = dir.file_name().unwrap().to_string_lossy().into_owned();
            if commit.starts_with(&name) && dir.join("vendor/obs-studio/libobs/obs.h").exists() {
                return dir;
            }
        }
    }
    panic!(
        "no checkout of obs {commit} under {}: run `cargo fetch`",
        checkouts.display()
    );
}

/// REL in the pinned obs release when it names one of its trees, else in this repository.
pub fn path(rel: impl AsRef<Path>) -> PathBuf {
    let rel = rel.as_ref();
    if OBS_TREES.iter().any(|t| rel.starts_with(t)) {
        root().join(rel)
    } else {
        here().join(rel)
    }
}
