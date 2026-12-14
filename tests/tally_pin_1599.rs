//! Issue 1599: the contract with the pinned tally release.
//!
//! `scripts/tally-release.pin` says which release of zbynekdrlik/tally the boxes run. The tally repo is
//! no dependency of this workspace, so these tests read the release and the tag over HTTPS with curl:
//! a pin bump fails here until every pinned sha256, the commit and the firmware version hold at the new
//! tag. No network = a FAILED test, never a skip.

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
    read("scripts/tally-release.pin")
        .lines()
        .find_map(|l| l.strip_prefix(&format!("{key}=")))
        .unwrap_or_else(|| panic!("no {key} in scripts/tally-release.pin"))
        .to_string()
}

fn fetch(url: &str) -> String {
    let out = Command::new("curl")
        .args(["-fsSL", "--max-time", "60", url])
        .output()
        .expect("curl");
    assert!(
        out.status.success(),
        "{url}: {}",
        String::from_utf8_lossy(&out.stderr)
    );
    String::from_utf8(out.stdout).expect("utf-8")
}

/// Every asset camera-box installs, by its pin key (the tarballs are named by the tag).
fn assets() -> Vec<(&'static str, String)> {
    let tag = pin("TALLY_RELEASE_TAG");
    vec![
        (
            "TALLY_FIRMWARE_TARBALL_SHA256",
            format!("tally-firmware-{tag}.tar.gz"),
        ),
        (
            "TALLY_SERVICE_TARBALL_SHA256",
            format!("tally-service-{tag}.tar.gz"),
        ),
        ("TALLY_FIRMWARE_BIN_SHA256", "tally-firmware.bin".into()),
        (
            "TALLY_FIRMWARE_ESP32S3_BIN_SHA256",
            "tally-firmware-esp32s3.bin".into(),
        ),
        (
            "TALLY_FIRMWARE_ESP32S3_OTA_BIN_SHA256",
            "tally-firmware-esp32s3-ota.bin".into(),
        ),
    ]
}

#[test]
fn the_pin_carries_a_tag_a_commit_every_asset_and_the_firmware_version() {
    let tag = pin("TALLY_RELEASE_TAG");
    let v = tag.strip_prefix('v').expect("a vX.Y.Z tag");
    assert_eq!(v.split('.').count(), 3, "{tag}");
    let commit = pin("TALLY_RELEASE_COMMIT");
    assert!(
        commit.len() == 40 && commit.chars().all(|c| c.is_ascii_hexdigit()),
        "{commit}"
    );
    for (key, _) in assets() {
        let sha = pin(key);
        assert!(
            sha.len() == 64 && sha.chars().all(|c| c.is_ascii_hexdigit()),
            "{key}"
        );
    }
    assert!(pin("TALLY_FIRMWARE_VERSION").parse::<u32>().is_ok());
}

#[test]
fn every_pinned_sha256_is_the_releases_own() {
    let tag = pin("TALLY_RELEASE_TAG");
    let sums = fetch(&format!(
        "https://github.com/zbynekdrlik/tally/releases/download/{tag}/SHA256SUMS"
    ));
    for (key, asset) in assets() {
        let line = format!("{}  {asset}", pin(key));
        assert!(
            sums.lines().any(|l| l.trim() == line),
            "{asset}: refresh scripts/tally-release.pin from the release's SHA256SUMS:\n{sums}"
        );
    }
}

#[test]
fn the_tag_is_the_pinned_commit_and_carries_the_pinned_firmware_version() {
    let tag = pin("TALLY_RELEASE_TAG");
    let commit = pin("TALLY_RELEASE_COMMIT");
    let out = Command::new("git")
        .args([
            "ls-remote",
            "https://github.com/zbynekdrlik/tally",
            &format!("refs/tags/{tag}"),
            &format!("refs/tags/{tag}^{{}}"),
        ])
        .output()
        .expect("git ls-remote");
    assert!(
        out.status.success(),
        "{}",
        String::from_utf8_lossy(&out.stderr)
    );
    let refs = String::from_utf8(out.stdout).expect("utf-8");
    // a lightweight tag names the commit itself, an annotated one names it on its ^{} line
    let peeled = refs
        .lines()
        .find(|l| l.ends_with("^{}"))
        .or_else(|| refs.lines().next())
        .unwrap_or_else(|| panic!("no tag {tag} in zbynekdrlik/tally"));
    assert!(peeled.starts_with(&commit), "{tag} is not {commit}: {refs}");
    let fw = fetch(&format!(
        "https://raw.githubusercontent.com/zbynekdrlik/tally/{commit}/tally/esp/FIRMWARE_VERSION"
    ));
    assert_eq!(
        fw.trim(),
        pin("TALLY_FIRMWARE_VERSION"),
        "the firmware version moved: refresh the pin"
    );
}

#[test]
fn every_install_path_takes_the_pinned_release() {
    for f in [
        "scripts/lib/tally-firmware.sh",
        "scripts/lib/strih-tally.sh",
        "scripts/lib/cambox-tally.sh",
        "scripts/cambox-tally-deploy.sh",
        "scripts/lib/strih-snv-deploy.sh",
        "scripts/tally-set-id.sh",
    ] {
        let s = read(f);
        assert!(
            s.contains("tally-release.sh")
                || s.contains("tally-firmware.sh")
                || s.contains("cambox-tally.sh"),
            "{f} reaches the lib"
        );
        assert!(!s.contains("gh run download"), "{f}: a CI artifact");
        assert!(
            !s.contains("TALLY_FIRMWARE_DIR"),
            "{f}: a hand-given firmware dir"
        );
        assert!(!s.contains("tally/esp/"), "{f}: this tree's firmware");
    }
    assert!(read("scripts/lib/strih-snv-deploy.sh").contains("tally_release_ensure \"$w/repo\""));
    assert!(read("scripts/setup-device.sh").contains("cambox_tally_install \"$HERE/..\""));
    assert!(read("scripts/verify-device.sh")
        .contains("TALLY_WANT=\"$(cambox_tally_want_sha \"$HERE/..\")\""));
}
