//! Issue 1487: the contract with the pinned obs release (zbynekdrlik/obs).
//!
//! `scripts/obs-release.pin` says which release the Linux OBS boxes run. These tests read the
//! release over HTTPS with curl: a pin bump fails here until every pinned value holds at the new
//! tag. No network = a FAILED test, never a skip.

#[path = "support/obs_src.rs"]
mod obs_src;

use std::path::PathBuf;
use std::process::Command;

fn root() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR"))
}

fn read(rel: &str) -> String {
    let p = root().join(rel);
    std::fs::read_to_string(&p).unwrap_or_else(|e| panic!("read {}: {e}", p.display()))
}

fn pin(key: &str) -> String {
    read("scripts/obs-release.pin")
        .lines()
        .find_map(|l| l.strip_prefix(&format!("{key}=")))
        .unwrap_or_else(|| panic!("no {key} in the pin file"))
        .to_string()
}

/// Issue 1569: the Windows half may name its own release (OBS_RELEASE_WINDOWS_TAG + _COMMIT, a pair);
/// without the pair it is the Linux release.
fn windows_pin(key: &str, linux_key: &str) -> String {
    read("scripts/obs-release.pin")
        .lines()
        .find_map(|l| l.strip_prefix(&format!("{key}=")))
        .map(str::to_string)
        .unwrap_or_else(|| pin(linux_key))
}

fn fetch(url: &str) -> Vec<u8> {
    let out = Command::new("curl")
        .args(["-fsSL", "--max-time", "120", url])
        .output()
        .expect("curl");
    assert!(
        out.status.success(),
        "{url}: {}",
        String::from_utf8_lossy(&out.stderr)
    );
    out.stdout
}

fn asset(name: &str) -> Vec<u8> {
    asset_of(&pin("OBS_RELEASE_TAG"), name)
}

fn asset_of(tag: &str, name: &str) -> Vec<u8> {
    fetch(&format!(
        "https://github.com/zbynekdrlik/obs/releases/download/{tag}/{name}"
    ))
}

fn sha256(bytes: &[u8]) -> String {
    let dir = tempfile::tempdir().unwrap();
    let f = dir.path().join("blob");
    std::fs::write(&f, bytes).unwrap();
    let out = Command::new("sha256sum")
        .arg(&f)
        .output()
        .expect("sha256sum");
    String::from_utf8(out.stdout).unwrap()[..64].to_string()
}

#[test]
fn the_pin_carries_a_tag_a_commit_and_both_sha256() {
    let tag = pin("OBS_RELEASE_TAG");
    let v = tag.strip_prefix('v').expect("a vX.Y.Z tag");
    assert_eq!(v.split('.').count(), 3, "{tag}");
    assert_eq!(pin("OBS_RELEASE_COMMIT").len(), 40);
    assert_eq!(pin("OBS_RELEASE_STRIH_SHA256").len(), 64);
    assert_eq!(pin("OBS_RELEASE_MANIFEST_SHA256").len(), 64);
}

#[test]
fn the_pinned_tarball_sha256_is_the_releases_own() {
    let tag = pin("OBS_RELEASE_TAG");
    let name = format!("obs-strih-linux-x86_64-{tag}.tar.zst");
    let side = String::from_utf8(asset(&format!("{name}.sha256"))).unwrap();
    assert_eq!(
        side.trim(),
        format!("{}  {name}", pin("OBS_RELEASE_STRIH_SHA256")),
        "refresh scripts/obs-release.pin"
    );
}

#[test]
fn the_release_names_the_pinned_tag_and_commit() {
    let text = String::from_utf8(asset("OBS_RELEASE.txt")).unwrap();
    assert!(
        text.lines()
            .any(|l| l == format!("tag={}", pin("OBS_RELEASE_TAG"))),
        "{text}"
    );
    assert!(
        text.lines()
            .any(|l| l == format!("commit={}", pin("OBS_RELEASE_COMMIT"))),
        "{text}"
    );
}

/// The manifest is pinned by sha256 (the release publishes no .sha256 for it); its release block names
/// the tag + commit, and the OBS + DistroAV versions drift-guard grades a Linux box against are its own.
#[test]
fn the_pinned_manifest_is_the_releases_and_carries_the_pinned_versions() {
    let bytes = asset("BUNDLE_MANIFEST.json");
    assert_eq!(
        sha256(&bytes),
        pin("OBS_RELEASE_MANIFEST_SHA256"),
        "refresh OBS_RELEASE_MANIFEST_SHA256"
    );
    let v: serde_json::Value = serde_json::from_slice(&bytes).expect("json");
    let rel = &v["release"];
    assert_eq!(rel["obs_tag"], pin("OBS_RELEASE_TAG").as_str());
    assert_eq!(rel["obs_commit"], pin("OBS_RELEASE_COMMIT").as_str());
    assert_eq!(
        rel["versions"]["obs-studio"],
        pin("OBS_RELEASE_OBS_STUDIO_VERSION").as_str()
    );
    assert_eq!(
        rel["versions"]["distroav"],
        pin("OBS_RELEASE_DISTROAV_VERSION").as_str()
    );
    let files = v["files"].as_array().expect("files");
    for want in [
        "bin/obs",
        "lib/x86_64-linux-gnu/libobs.so.30",
        "lib/x86_64-linux-gnu/obs-plugins/dante-input.so",
        "lib/x86_64-linux-gnu/obs-plugins/obs-vban.so",
        "RUNTIME_PACKAGES.txt",
        "STRIH_BUILD_FLAGS.txt",
    ] {
        assert!(
            files.iter().any(|f| f["path"] == want),
            "the release has no {want}"
        );
    }
    for k in ["genlock_stats_version", "genlock_output_stats_version"] {
        assert!(rel[k].as_u64().unwrap_or(0) > 0, "{k}");
    }
}

/// Issue 1505: the Windows OBS boxes take the pinned release's Windows zip. Its sha256 is the release's
/// own `.sha256` (the git-bash `<sha> *<name>` form), and the manifest is pinned by sha256: its release
/// block names the tag + commit and lists the files the Windows deploy program byte-verifies.
#[test]
fn the_pinned_windows_zip_and_manifest_are_the_releases() {
    let tag = windows_pin("OBS_RELEASE_WINDOWS_TAG", "OBS_RELEASE_TAG");
    let commit = windows_pin("OBS_RELEASE_WINDOWS_COMMIT", "OBS_RELEASE_COMMIT");
    let name = format!("obs-windows-x64-{tag}.zip");
    let side = String::from_utf8(asset_of(&tag, &format!("{name}.sha256"))).unwrap();
    assert_eq!(
        side.trim(),
        format!("{} *{name}", pin("OBS_RELEASE_WINDOWS_SHA256")),
        "refresh OBS_RELEASE_WINDOWS_SHA256"
    );
    let bytes = asset_of(&tag, "WINDOWS_MANIFEST.json");
    assert_eq!(
        sha256(&bytes),
        pin("OBS_RELEASE_WINDOWS_MANIFEST_SHA256"),
        "refresh OBS_RELEASE_WINDOWS_MANIFEST_SHA256"
    );
    let man_side = String::from_utf8(asset_of(&tag, "WINDOWS_MANIFEST.json.sha256")).unwrap();
    assert_eq!(
        man_side.trim(),
        format!(
            "{} *WINDOWS_MANIFEST.json",
            pin("OBS_RELEASE_WINDOWS_MANIFEST_SHA256")
        )
    );
    let v: serde_json::Value = serde_json::from_slice(&bytes).expect("json");
    let rel = &v["release"];
    assert_eq!(rel["obs_tag"], tag.as_str());
    assert_eq!(rel["obs_commit"], commit.as_str());
    assert_eq!(
        rel["versions"]["obs-studio"],
        pin("OBS_RELEASE_OBS_STUDIO_VERSION").as_str()
    );
    assert_eq!(
        rel["versions"]["distroav"],
        pin("OBS_RELEASE_DISTROAV_VERSION").as_str()
    );
    let files = v["files"].as_array().expect("files");
    for want in [
        "bin/64bit/obs64.exe",
        "bin/64bit/obs.dll",
        "obs-plugins/64bit/distroav.dll",
        "obs-plugins/64bit/obs-vban.dll",
        "obs-plugins/64bit/vlc-video.dll",
        "GENLOCK_BUILD_SHA.txt",
        "OBS_RELEASE.txt",
    ] {
        assert!(
            files.iter().any(|f| f["path"] == want),
            "the Windows release has no {want}"
        );
    }
    for k in ["genlock_stats_version", "genlock_output_stats_version"] {
        assert!(rel[k].as_u64().unwrap_or(0) > 0, "{k}");
    }
}

/// Issue 1485: the dstack version the pinned release's dante_input runs (the dtray `--print` threshold
/// reads it from the pin, `scripts/lib/dtray.sh`) is the one the commit's FFI Cargo.lock locks: the RELEASE
/// TAG of its git source (`?tag=vX.Y.Z#`), the same kind of value as DTRAY_DEVICE_FIRST_DSTACK.
#[test]
fn the_pinned_dstack_version_is_the_releases_lock() {
    let url = format!(
        "https://raw.githubusercontent.com/zbynekdrlik/obs/{}/plugins/dante-input/ffi/Cargo.lock",
        pin("OBS_RELEASE_COMMIT")
    );
    let lock = String::from_utf8(fetch(&url)).unwrap();
    let have = lock
        .split("[[package]]")
        .find(|p| p.contains("\nname = \"dstack\"\n"))
        .and_then(|p| p.lines().find_map(|l| l.strip_prefix("source = \"")))
        .and_then(|src| src.split("?tag=").nth(1))
        .and_then(|t| t.split('#').next())
        .map(str::to_string)
        .expect("the release's Cargo.lock locks dstack");
    assert_eq!(
        have,
        pin("OBS_RELEASE_DSTACK_VERSION"),
        "OBS_RELEASE_DSTACK_VERSION must be the release's locked dstack"
    );
}

/// Issue 1599: the tests read the OBS sources from cargo's checkout of the pinned release, so the
/// dependency and the lock name that release.
#[test]
fn the_obs_sources_the_tests_read_are_the_pinned_release() {
    let (tag, commit) = (pin("OBS_RELEASE_TAG"), pin("OBS_RELEASE_COMMIT"));
    let dep =
        format!("obs-rig = {{ git = \"https://github.com/zbynekdrlik/obs\", tag = \"{tag}\" }}");
    assert_eq!(read("Cargo.toml").matches(&dep).count(), 1, "{dep}");
    let src = format!("source = \"git+https://github.com/zbynekdrlik/obs?tag={tag}#{commit}\"");
    assert_eq!(read("Cargo.lock").matches(&src).count(), 1, "{src}");
}

/// The files of the obs release that this repository carries, because a box install needs them on disk
/// (the guard shim of the program audio sampler, the NDI runtime download). Copies, never edited here.
#[test]
fn the_obs_files_a_box_install_needs_are_the_pinned_ones() {
    for rel in [
        "vendor/av-sync-dock/LICENSE",
        "vendor/av-sync-dock/src/camera-box-audio.hpp",
        "vendor/av-sync-dock/src/camera-box-marker-scan.hpp",
        "vendor/distroav/CI/libndi-get.sh",
    ] {
        let ours = std::fs::read(root().join(rel)).unwrap();
        let theirs = std::fs::read(obs_src::path(rel)).unwrap();
        assert!(
            ours == theirs,
            "{rel}: copy it from obs {} again",
            pin("OBS_RELEASE_TAG")
        );
    }
}
