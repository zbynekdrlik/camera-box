//! Issue 1487 + 1599: this repo pins one vstack tag and holds no copy of vstack's code.
//!
//! - `scripts/capture-release.pin`: the release of the capture program and its tools. The tests read
//!   its source and link its library, so the dev-dependency and the lock must name the same commit.

#[path = "support/vstack.rs"]
mod vstack;

use std::path::PathBuf;

const CAPTURE_PIN: &str = "scripts/capture-release.pin";

/// (dependency, pin file, tag key, commit key) of every vstack dependency.
const DEPS: [(&str, &str, &str, &str); 1] = [(
    // the package is `vcapture` since vstack v1.9.7 (issue 1599)
    "vcapture",
    CAPTURE_PIN,
    "CAPTURE_RELEASE_TAG",
    "CAPTURE_RELEASE_COMMIT",
)];

fn root() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR"))
}

fn read(rel: &str) -> String {
    let p = root().join(rel);
    std::fs::read_to_string(&p).unwrap_or_else(|e| panic!("{}: {e}", p.display()))
}

#[test]
fn every_vstack_dependency_carries_its_pins_tag() {
    let cargo = read("Cargo.toml");
    for (dep, file, tag, _) in DEPS {
        let want = format!(
            "{dep} = {{ git = \"https://github.com/zbynekdrlik/vstack\", tag = \"{}\"",
            vstack::pin(file, tag)
        );
        assert_eq!(cargo.matches(&want).count(), 1, "{dep} must be `{want}`");
    }
    assert_eq!(
        cargo.matches("github.com/zbynekdrlik/vstack").count(),
        DEPS.len(),
        "a vstack dependency outside the pinned list"
    );
}

#[test]
fn the_lock_resolves_every_tag_to_its_pinned_commit() {
    let lock = read("Cargo.lock");
    for (dep, file, tag, commit) in DEPS {
        let (tag, commit) = (vstack::pin(file, tag), vstack::pin(file, commit));
        assert_eq!(commit.len(), 40);
        let want = format!(
            "name = \"{dep}\"\nversion = \"{}\"\nsource = \"git+https://github.com/zbynekdrlik/vstack?tag={tag}#{commit}\"",
            tag.trim_start_matches('v')
        );
        assert_eq!(lock.matches(&want).count(), 1, "{want}");
    }
}

/// Issue 1599: the capture program and its tools are vstack's. This repo holds no copy of the code and
/// no target that could build one: the root package is `tests/` only.
#[test]
fn the_capture_code_left_this_repo() {
    for gone in [
        "src",
        "benches",
        "build.rs",
        "jxs",
        "rig",
        "vendor/svt-jpeg-xs",
        "vendor/obs-studio",
        "vendor/obs-vban",
    ] {
        assert!(!root().join(gone).exists(), "{gone} must be gone");
    }
    let cargo = read("Cargo.toml");
    for table in ["\n[lib]", "\n[[bin]]", "\n[[bench]]", "\n[dependencies]"] {
        assert!(!cargo.contains(table), "the root manifest has {table:?}");
    }
    for wf in std::fs::read_dir(root().join(".github/workflows")).unwrap() {
        let path = wf.unwrap().path();
        let text = std::fs::read_to_string(&path).unwrap();
        for build in ["--bin ", "--features probe", "cargo bench"] {
            assert!(!text.contains(build), "{}: {build:?}", path.display());
        }
    }
}

/// pytest reads constants from the pinned source, and that job compiles nothing.
#[test]
fn the_python_job_fetches_the_pinned_source() {
    let ci = read(".github/workflows/ci.yml");
    let job = &ci[ci.find("  python-tests:").unwrap()..ci.find("  build:").unwrap()];
    assert!(job.contains("run: cargo fetch"));
}
