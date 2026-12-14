//! The generated files and the agent agree (issue 1602): `scripts/mediabox_manifest.py` runs over the
//! repo's REAL box facts, and every manifest and identity file it writes loads through the agent's own
//! readers.

use mediabox_status::manifest::VersionSource;
use mediabox_status::{identity, manifest};
use std::path::PathBuf;
use std::process::Command;

fn repo() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .join("../..")
        .canonicalize()
        .unwrap()
}

#[test]
fn every_generated_manifest_and_identity_loads_in_the_agent() {
    let out = tempfile::tempdir().unwrap();
    let r = Command::new("python3")
        .arg(repo().join("scripts/mediabox_manifest.py"))
        .arg("--all-dir")
        .arg(out.path())
        .output()
        .expect("python3 runs the generator");
    assert!(r.status.success(), "{}", String::from_utf8_lossy(&r.stderr));
    let mut names = Vec::new();
    for e in std::fs::read_dir(out.path()).unwrap() {
        let dir = e.unwrap().path();
        let stem = dir.file_name().unwrap().to_str().unwrap().to_string();
        let m = manifest::load(&dir.join("services.json")).unwrap_or_else(|e| panic!("{e}"));
        let id = identity::load(&dir.join("machine.json")).unwrap_or_else(|e| panic!("{e}"));
        assert_eq!(m.machine, stem);
        assert_eq!(id.name, stem, "the identity names the box by its rig name");
        assert!(
            m.machines.iter().any(|x| x.name == id.name),
            "{stem}: its own venue lists it"
        );
        let agent = m
            .service("mediabox-status")
            .expect("every box runs the machine service");
        assert_eq!(agent.app, "machine");
        assert_eq!(agent.version, VersionSource::SelfBuild);
        assert_eq!(
            agent.status_url.as_deref(),
            Some(format!("http://{}:8893/api/status", id.addresses[0]).as_str()),
            "{stem}: the first identity address is the LAN address the URLs are built on"
        );
        assert!(m.service("dsync").is_some(), "{stem}");
        names.push(stem);
    }
    names.sort();
    for want in ["cam2", "mediabox-besiedka-snv", "strih-snv", "stream-pp"] {
        assert!(names.iter().any(|n| n == want), "{want} in {names:?}");
    }
}
