//! The manifest's writer and reader agree (issue 1602): `scripts/mediabox_manifest.py` runs over the
//! repo's REAL box facts and every manifest it writes loads through the agent's own parser.

use mediabox_status::manifest::{self, RootDecl, VersionSource};
use std::path::PathBuf;
use std::process::Command;

fn repo() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .join("../..")
        .canonicalize()
        .unwrap()
}

#[test]
fn every_generated_manifest_loads_in_the_agent() {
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
        let p = dir.join("services.json");
        let m = manifest::load(&p).unwrap_or_else(|e| panic!("{e}"));
        let stem = dir.file_name().unwrap().to_str().unwrap().to_string();
        assert_eq!(m.machine, stem);
        assert!(
            m.machines.iter().any(|x| x.name == m.machine),
            "{stem}: its own venue lists it"
        );
        let agent = m
            .service("mediabox-status")
            .expect("every box runs the agent");
        assert!(!agent.switchable);
        assert_eq!(agent.version, VersionSource::SelfBuild);
        assert_eq!(
            agent.status_url.as_deref(),
            Some(format!("http://{}:8893/api/status", m.lan_address).as_str())
        );
        assert!(m.service("dsync").is_some_and(|d| !d.switchable), "{stem}");
        let camera = stem.starts_with("cam") && stem[3..].chars().all(|c| c.is_ascii_digit());
        assert_eq!(
            m.root,
            if camera { RootDecl::Ro } else { RootDecl::Rw },
            "{stem}"
        );
        names.push(stem);
    }
    names.sort();
    for want in ["cam2", "mediabox-besiedka-snv", "strih-snv", "stream-pp"] {
        assert!(names.iter().any(|n| n == want), "{want} in {names:?}");
    }
}
