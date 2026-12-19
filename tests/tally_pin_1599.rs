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
        // tally v0.1.3 (PP's ESP32-C3 lights, tally#2): one more board, two more images
        (
            "TALLY_FIRMWARE_ESP32C3_BIN_SHA256",
            "tally-firmware-esp32c3.bin".into(),
        ),
        (
            "TALLY_FIRMWARE_ESP32C3_OTA_BIN_SHA256",
            "tally-firmware-esp32c3-ota.bin".into(),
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
        .contains("TALLY_WANT=\"$(cambox_tally_want_sha \"$HERE/..\" \"$CAMERA_NAME\")\""));
}

/// The value between `start` and the next `end` on the first line of `text` holding `start`.
fn between(text: &str, start: &str, end: &str, what: &str) -> String {
    let line = text
        .lines()
        .find(|l| l.contains(start))
        .unwrap_or_else(|| panic!("{what}: no line holds {start:?}"));
    let rest = &line[line.find(start).unwrap() + start.len()..];
    rest[..rest.find(end).unwrap_or(rest.len())].to_string()
}

/// The pinned service tarball, proved against the pin and unpacked into `dir`.
fn unpack_pinned_service(dir: &std::path::Path) {
    let tag = pin("TALLY_RELEASE_TAG");
    let asset = format!("tally-service-{tag}.tar.gz");
    let tb = dir.join(&asset);
    let st = Command::new("curl")
        .args(["-fsSL", "--max-time", "120", "-o"])
        .arg(&tb)
        .arg(format!(
            "https://github.com/zbynekdrlik/tally/releases/download/{tag}/{asset}"
        ))
        .status()
        .expect("curl");
    assert!(st.success(), "download {asset}");
    let sum = Command::new("sha256sum")
        .arg(&tb)
        .output()
        .expect("sha256sum");
    let got = String::from_utf8(sum.stdout).expect("utf-8");
    assert_eq!(
        got.split_whitespace().next(),
        Some(pin("TALLY_SERVICE_TARBALL_SHA256").as_str()),
        "{asset} is not the pinned bytes"
    );
    let x = dir.join("svc");
    std::fs::create_dir_all(&x).unwrap();
    let st = Command::new("tar")
        .arg("-xzf")
        .arg(&tb)
        .arg("-C")
        .arg(&x)
        .status()
        .expect("tar");
    assert!(st.success(), "unpack {asset}");
}

/// Issue 1599 review: camera-box installs the release's files at ITS paths (setup-device, setup-strih)
/// and writes the credential + the firmware dir the release's code reads. Nothing else pins that the
/// pinned units and scripts still point there, so a tally release that moved one of them fails here
/// before the bump reaches a box.
#[test]
fn the_pinned_units_and_scripts_read_the_paths_camera_box_installs_to() {
    let bin = between(
        &read("scripts/lib/cambox-tally.sh"),
        "CAMBOX_TALLY_BIN_PATH=\"",
        "\"",
        "cambox-tally.sh",
    );
    let strih = read("scripts/lib/strih-tally.sh");
    let prefix = between(&strih, "${STRIH_TALLY_PREFIX:-", "}", "strih-tally.sh");
    let default_file = between(
        &strih,
        "${STRIH_TALLY_DEFAULT_FILE:-",
        "}",
        "strih-tally.sh",
    );
    let fw = read("scripts/lib/tally-firmware.sh");
    let fw_dir = between(&fw, "TALLY_FW_DIR=\"", "\"", "tally-firmware.sh");
    let conf = between(&fw, "TALLY_FW_CONF=\"", "\"", "tally-firmware.sh");
    assert_eq!(bin, "/usr/local/sbin/cambox-tally");
    assert_eq!(prefix, "/usr/local/lib/camera-box");

    let dir = tempfile::tempdir().expect("tempdir");
    unpack_pinned_service(dir.path());
    let svc = dir.path().join("svc");
    let file = |rel: &str| {
        std::fs::read_to_string(svc.join(rel))
            .unwrap_or_else(|e| panic!("the release's {rel}: {e}"))
    };
    let cambox_unit = file("systemd/cambox-tally.service");
    let strih_tpl = file("systemd/strih-tally.service.in");
    let mdns_unit = file("systemd/strih-tally-mdns.service");

    let exec = between(&cambox_unit, "ExecStart=", "\n", "cambox-tally.service");
    assert!(
        exec.split_whitespace().any(|w| w == bin),
        "cambox-tally.service runs {exec:?}, camera-box installs the helper as {bin}"
    );
    let exec = between(&strih_tpl, "ExecStart=", "\n", "strih-tally.service.in");
    let py = format!("{prefix}/strih_tally.py");
    assert!(
        exec.split_whitespace().any(|w| w == py),
        "strih-tally.service.in runs {exec:?}, camera-box installs {py}"
    );
    let cred = format!("LoadCredential=tally-wifi:{conf}");
    for (name, unit) in [
        ("cambox-tally.service", &cambox_unit),
        ("strih-tally.service.in", &strih_tpl),
    ] {
        assert!(
            unit.lines().any(|l| l == cred),
            "{name} has no {cred:?}: camera-box writes the credential to {conf}"
        );
    }
    // setup-strih fills exactly ONE `User=@USER@` line; a second spelling (a comment) would survive
    assert_eq!(
        strih_tpl.lines().filter(|l| *l == "User=@USER@").count(),
        1,
        "strih-tally.service.in: one User=@USER@ line"
    );
    assert_eq!(
        strih_tpl.matches("@USER@").count(),
        1,
        "strih-tally.service.in spells @USER@ only on its User= line"
    );
    // the mDNS unit reads camera-box's default file and the key strih_tally_default_text writes
    assert!(
        mdns_unit
            .lines()
            .any(|l| l == format!("EnvironmentFile={default_file}")),
        "strih-tally-mdns.service does not read {default_file}"
    );
    assert!(
        strih.contains("printf 'STRIH_TALLY_IP=%s\\n'") && mdns_unit.contains("${STRIH_TALLY_IP}"),
        "strih-tally-mdns.service does not announce the STRIH_TALLY_IP camera-box writes"
    );
    // both services read the firmware from the dir camera-box installs it to
    let cambox_py = file("scripts/cambox_tally.py");
    let cambox_default = between(
        &cambox_py,
        "\"--firmware-dir\", default=\"",
        "\"",
        "cambox_tally.py",
    );
    assert_eq!(
        cambox_default, fw_dir,
        "cambox_tally.py --firmware-dir default"
    );
    let strih_py = file("scripts/strih_tally.py");
    let strih_default = between(&strih_py, "FIRMWARE_DIR = \"", "\"", "strih_tally.py");
    assert_eq!(strih_default, fw_dir, "strih_tally.py FIRMWARE_DIR");
}

/// Issue 1606: the rig-service contract v2 (tally v0.1.1, tally#5) is part of what camera-box installs.
/// The pinned release must carry `scripts/rig_contract.py` (both services import it), its options must
/// be the ones the installers write onto the units (`--machine-name`, `--machine-address`,
/// `--state-file`) and its port the one verify reads; the units must still be the shape the installers
/// rewrite (ONE `ExecStart=` with no machine of its own; the cambox unit's `StateDirectory=` +
/// `DynamicUser=yes` that camera-box's read-only-root drop-in clears). A release that moves any of it
/// fails here before the bump reaches a box.
#[test]
fn the_pinned_release_carries_the_v2_contract_the_installers_write() {
    let strih = read("scripts/lib/strih-tally.sh");
    let prefix = between(&strih, "${STRIH_TALLY_PREFIX:-", "}", "strih-tally.sh");

    let dir = tempfile::tempdir().expect("tempdir");
    unpack_pinned_service(dir.path());
    let svc = dir.path().join("svc");
    let file = |rel: &str| {
        std::fs::read_to_string(svc.join(rel))
            .unwrap_or_else(|e| panic!("the release's {rel}: {e}"))
    };
    let contract = file("scripts/rig_contract.py");
    for opt in [
        "\"--machine-name\"",
        "\"--machine-address\"",
        "\"--state-file\"",
        "\"--api-port\"",
    ] {
        assert!(
            contract.contains(opt),
            "rig_contract.py has no {opt} option: the installers write it"
        );
    }
    assert!(
        contract.contains("DEFAULT_PORT = 9247"),
        "rig_contract.py's API port moved: verify reads :9247"
    );
    assert!(
        contract.contains("MACHINE_FILE = \"/etc/mediabox/machine.json\""),
        "rig_contract.py no longer reads mediabox's /etc/mediabox/machine.json first"
    );
    assert!(
        file("scripts/strih_tally.py")
            .lines()
            .any(|l| l == "import rig_contract"),
        "strih_tally.py imports rig_contract from beside itself (camera-box installs both flat)"
    );
    let cambox_py = file("scripts/cambox_tally.py");
    let lib_dir = between(&cambox_py, "LIB_DIR = \"", "\"", "cambox_tally.py");
    assert_eq!(
        lib_dir, prefix,
        "cambox_tally.py reads rig_contract from {lib_dir}"
    );
    let contract_path = between(
        &read("scripts/lib/cambox-tally.sh"),
        "CAMBOX_TALLY_CONTRACT_PATH=\"",
        "\"",
        "cambox-tally.sh",
    );
    assert_eq!(
        contract_path,
        format!("{lib_dir}/rig_contract.py"),
        "camera-box installs the cambox's rig_contract.py where cambox_tally.py looks for it"
    );

    let cambox_unit = file("systemd/cambox-tally.service");
    let strih_tpl = file("systemd/strih-tally.service.in");
    for (name, unit) in [
        ("cambox-tally.service", &cambox_unit),
        ("strih-tally.service.in", &strih_tpl),
    ] {
        let execs: Vec<&str> = unit
            .lines()
            .filter(|l| l.starts_with("ExecStart="))
            .collect();
        assert_eq!(execs.len(), 1, "{name}: ONE ExecStart= line ({execs:?})");
        assert!(
            !execs[0].trim_end().ends_with('\\'),
            "{name}: its ExecStart= continues on the next line: camera-box appends to that line only"
        );
        for opt in ["--machine-name", "--machine-address", "--state-file"] {
            assert!(
                !execs[0].contains(opt),
                "{name} sets {opt} itself: camera-box would give it twice"
            );
        }
    }
    assert_eq!(
        cambox_unit
            .lines()
            .filter(|l| *l == "StateDirectory=cambox-tally")
            .count(),
        1,
        "cambox-tally.service: the StateDirectory camera-box's ro-root drop-in clears"
    );
    assert!(
        cambox_unit.lines().any(|l| l == "DynamicUser=yes"),
        "cambox-tally.service: DynamicUser=yes (its state dir would be /var/lib/private on the ro root)"
    );
    assert!(
        strih_tpl.lines().any(|l| l == "StateDirectory=strih-tally"),
        "strih-tally.service.in: StateDirectory=strih-tally keeps the off on the strih"
    );
}
