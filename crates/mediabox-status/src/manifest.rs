//! The services manifest, `/etc/mediabox/services.json` (issue 1602).
//!
//! Written by `scripts/mediabox_manifest.py` from the box facts (`scripts/mediabox-services/*.env`,
//! `scripts/mediabox-boxes/*.env`); `tests/manifest_from_facts.rs` runs that generator over the real
//! facts and loads every manifest it writes through [`parse`], so the writer and this reader cannot
//! drift. The agent re-reads the file on every request, so a manifest rewritten by setup takes effect
//! without a restart.
//!
//! Every value that reaches a command line is validated here: a unit name never starts with `-`
//! (systemctl would read it as an option), a user name is a plain login, a version command is an
//! absolute path.

use serde::{Deserialize, Serialize};
use std::collections::HashSet;
use std::path::Path;

/// The manifest schema this agent reads.
pub const SCHEMA: u32 = 1;

#[derive(Debug, Clone, PartialEq, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub struct Manifest {
    pub schema: u32,
    #[serde(default)]
    pub generated_by: Option<String>,
    /// The box's node name (`cam2`, `strih-snv`, `mediabox-besiedka-snv`).
    pub machine: String,
    pub venue: String,
    /// The box's LAN (control) address the status URLs are built on.
    pub lan_address: String,
    /// How the box's root filesystem runs (a camera box: read-only).
    pub root: RootDecl,
    pub services: Vec<ServiceDef>,
    /// The venue's boxes, this one included (`GET /api/machines`).
    pub machines: Vec<MachineRef>,
}

#[derive(Debug, Clone, PartialEq, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub struct ServiceDef {
    /// The stable id (the manifest key, the `PUT /api/services/<id>` path).
    pub id: String,
    pub app: String,
    /// The systemd units; the FIRST is the main unit (its state is the service's state).
    pub units: Vec<String>,
    /// `None` = the system manager; `Some(user)` = that user's manager (`systemctl --user -M user@`).
    pub user: Option<String>,
    pub switchable: bool,
    /// Where dcontroller's Map reads the service's own status (`None`: loopback-only or none).
    pub status_url: Option<String>,
    /// Where the agent reads it (the LAN URL, or `127.0.0.1` for a loopback-only status).
    pub probe_url: Option<String>,
    pub version: VersionSource,
}

/// How a service's version is read.
#[derive(Debug, Clone, PartialEq, Eq, Deserialize, Serialize)]
#[serde(tag = "from", rename_all = "lowercase", deny_unknown_fields)]
pub enum VersionSource {
    /// The `version` field of its status JSON.
    Status,
    /// The agent's own build.
    #[serde(rename = "self")]
    SelfBuild,
    /// The last word of the first line the command prints.
    Command { argv: Vec<String> },
    /// The `key=` line's value of the file, or its first line when `key` is `None`.
    File { path: String, key: Option<String> },
}

/// The box's declared root mode (`MEDIABOX_ROOT`).
#[derive(Debug, Clone, Copy, PartialEq, Eq, Deserialize, Serialize)]
#[serde(rename_all = "lowercase")]
pub enum RootDecl {
    Ro,
    Rw,
}

#[derive(Debug, Clone, PartialEq, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub struct MachineRef {
    pub name: String,
    pub status_url: String,
}

impl Manifest {
    pub fn service(&self, id: &str) -> Option<&ServiceDef> {
        self.services.iter().find(|s| s.id == id)
    }
}

/// Read and validate the manifest file.
pub fn load(path: &Path) -> Result<Manifest, String> {
    let text = std::fs::read_to_string(path)
        .map_err(|e| format!("cannot read the manifest {}: {e}", path.display()))?;
    parse(&text).map_err(|e| format!("the manifest {} is invalid: {e}", path.display()))
}

/// Parse and validate manifest JSON.
pub fn parse(text: &str) -> Result<Manifest, String> {
    let m: Manifest = serde_json::from_str(text).map_err(|e| e.to_string())?;
    validate(&m)?;
    Ok(m)
}

fn is_word(s: &str) -> bool {
    let mut chars = s.chars();
    matches!(chars.next(), Some(c) if c.is_ascii_lowercase() || c.is_ascii_digit())
        && chars.all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || c == '-')
}

/// A systemd unit name the agent may pass to systemctl: `<name>.<type>`, never a leading `-`.
pub fn is_unit_name(s: &str) -> bool {
    let Some((name, kind)) = s.rsplit_once('.') else {
        return false;
    };
    matches!(kind, "service" | "socket" | "timer" | "path" | "target")
        && name
            .chars()
            .next()
            .is_some_and(|c| c.is_ascii_alphanumeric() || c == '_')
        && name
            .chars()
            .all(|c| c.is_ascii_alphanumeric() || "@._:-".contains(c))
}

fn is_user_name(s: &str) -> bool {
    let mut chars = s.chars();
    matches!(chars.next(), Some(c) if c.is_ascii_lowercase() || c == '_')
        && chars.all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || c == '_' || c == '-')
}

fn is_abs_path(s: &str) -> bool {
    s.starts_with('/') && !s.contains('\0') && !s.split('/').any(|p| p == "..")
}

fn is_http_url(s: &str) -> bool {
    s.strip_prefix("http://")
        .is_some_and(|rest| !rest.is_empty() && !rest.starts_with('/'))
}

fn validate(m: &Manifest) -> Result<(), String> {
    if m.schema != SCHEMA {
        return Err(format!(
            "schema {} (this agent reads schema {SCHEMA})",
            m.schema
        ));
    }
    if !is_word(&m.machine) {
        return Err(format!("machine {:?} is not a node name", m.machine));
    }
    if !is_word(&m.venue) {
        return Err(format!("venue {:?} is not a word", m.venue));
    }
    let mut ids = HashSet::new();
    for s in &m.services {
        if !is_word(&s.id) {
            return Err(format!("service id {:?} is not a word", s.id));
        }
        if !ids.insert(s.id.as_str()) {
            return Err(format!("service id {:?} is listed twice", s.id));
        }
        if s.units.is_empty() {
            return Err(format!("{}: no unit", s.id));
        }
        if let Some(bad) = s.units.iter().find(|u| !is_unit_name(u)) {
            return Err(format!("{}: {bad:?} is not a unit name", s.id));
        }
        if let Some(user) = &s.user {
            if !is_user_name(user) {
                return Err(format!("{}: user {user:?} is not a login name", s.id));
            }
        }
        for (what, url) in [("status_url", &s.status_url), ("probe_url", &s.probe_url)] {
            if let Some(u) = url {
                if !is_http_url(u) {
                    return Err(format!("{}: {what} {u:?} is not an http:// URL", s.id));
                }
            }
        }
        match &s.version {
            VersionSource::Status if s.probe_url.is_none() => {
                return Err(format!(
                    "{}: its version is read from its status, but it has none",
                    s.id
                ));
            }
            VersionSource::Command { argv } if argv.first().is_none_or(|p| !is_abs_path(p)) => {
                return Err(format!(
                    "{}: the version command must start with an absolute path",
                    s.id
                ));
            }
            VersionSource::File { path, .. } if !is_abs_path(path) => {
                return Err(format!(
                    "{}: the version file {path:?} is not an absolute path",
                    s.id
                ));
            }
            _ => {}
        }
    }
    for machine in &m.machines {
        if !is_word(&machine.name) || !is_http_url(&machine.status_url) {
            return Err(format!("venue machine {machine:?} is malformed"));
        }
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    pub(crate) const SAMPLE: &str = r#"{
      "schema": 1,
      "generated_by": "scripts/mediabox_manifest.py",
      "machine": "cam5",
      "venue": "snv",
      "lan_address": "10.77.9.65",
      "root": "ro",
      "services": [
        {"id": "camera-box", "app": "camera-box", "units": ["camera-box.service"], "user": null,
         "switchable": true, "status_url": "http://10.77.9.65:8896/video.json",
         "probe_url": "http://10.77.9.65:8896/video.json", "version": {"from": "status"}},
        {"id": "obs", "app": "obs", "units": ["strih-obs.service"], "user": "newlevel",
         "switchable": true, "status_url": null, "probe_url": null,
         "version": {"from": "file", "path": "/opt/obs-genlock/OBS_RELEASE.txt", "key": "tag"}},
        {"id": "dsync", "app": "dsync", "units": ["dsync.service"], "user": null,
         "switchable": false, "status_url": "http://10.77.9.65:8898/status",
         "probe_url": "http://10.77.9.65:8898/status",
         "version": {"from": "command", "argv": ["/usr/local/bin/dsync", "--version"]}},
        {"id": "mediabox-status", "app": "mediabox-status", "units": ["mediabox-status.service"],
         "user": null, "switchable": false, "status_url": "http://10.77.9.65:8893/api/status",
         "probe_url": "http://10.77.9.65:8893/api/status", "version": {"from": "self"}}
      ],
      "machines": [{"name": "cam5", "status_url": "http://10.77.9.65:8893/api/status"}]
    }"#;

    fn with(edit: impl FnOnce(&mut serde_json::Value)) -> Result<Manifest, String> {
        let mut v: serde_json::Value = serde_json::from_str(SAMPLE).unwrap();
        edit(&mut v);
        parse(&v.to_string())
    }

    #[test]
    fn a_generated_manifest_parses() {
        let m = parse(SAMPLE).unwrap();
        assert_eq!(m.machine, "cam5");
        assert_eq!(m.root, RootDecl::Ro);
        assert_eq!(m.services.len(), 4);
        let obs = m.service("obs").unwrap();
        assert_eq!(obs.user.as_deref(), Some("newlevel"));
        assert_eq!(
            obs.version,
            VersionSource::File {
                path: "/opt/obs-genlock/OBS_RELEASE.txt".into(),
                key: Some("tag".into())
            }
        );
        assert_eq!(
            m.service("dsync").unwrap().version,
            VersionSource::Command {
                argv: vec!["/usr/local/bin/dsync".into(), "--version".into()]
            }
        );
        assert_eq!(
            m.service("mediabox-status").unwrap().version,
            VersionSource::SelfBuild
        );
        assert!(m.service("nope").is_none());
    }

    #[test]
    fn an_unknown_field_or_schema_is_refused() {
        let e = with(|v| v["colour"] = "red".into()).unwrap_err();
        assert!(e.contains("unknown field"), "{e}");
        let e = with(|v| v["services"][0]["extra"] = 1.into()).unwrap_err();
        assert!(e.contains("unknown field"), "{e}");
        let e = with(|v| v["schema"] = 2.into()).unwrap_err();
        assert!(e.contains("schema 2"), "{e}");
        let e = with(|v| v["root"] = "readonly".into()).unwrap_err();
        assert!(e.contains("unknown variant"), "{e}");
        let e = with(|v| {
            v.as_object_mut().unwrap().remove("root");
        })
        .unwrap_err();
        assert!(e.contains("missing field `root`"), "{e}");
    }

    #[test]
    fn values_that_reach_a_command_line_are_validated() {
        type Edit = fn(&mut serde_json::Value);
        let cases: [(&str, Edit); 9] = [
            ("not a unit name", |v| {
                v["services"][0]["units"][0] = "-camera-box.service".into()
            }),
            ("not a unit name", |v| {
                v["services"][0]["units"][0] = "camera-box".into()
            }),
            ("not a unit name", |v| {
                v["services"][0]["units"][0] = "a b.service".into()
            }),
            ("no unit", |v| {
                v["services"][0]["units"] = serde_json::json!([])
            }),
            ("not a login name", |v| {
                v["services"][1]["user"] = "-root".into()
            }),
            ("absolute path", |v| {
                v["services"][2]["version"]["argv"][0] = "dsync".into()
            }),
            ("not an absolute path", |v| {
                v["services"][1]["version"]["path"] = "OBS_RELEASE.txt".into()
            }),
            ("not an http:// URL", |v| {
                v["services"][0]["probe_url"] = "file:///etc/passwd".into()
            }),
            ("listed twice", |v| {
                v["services"][1]["id"] = "camera-box".into()
            }),
        ];
        for (needle, edit) in cases {
            let e = with(edit).unwrap_err();
            assert!(e.contains(needle), "{needle}: {e}");
        }
    }

    #[test]
    fn a_status_version_needs_a_status_to_read() {
        let e = with(|v| v["services"][0]["probe_url"] = serde_json::Value::Null).unwrap_err();
        assert!(e.contains("has none"), "{e}");
    }

    #[test]
    fn names_and_machines_are_words() {
        assert!(with(|v| v["machine"] = "Cam 5".into()).is_err());
        assert!(with(|v| v["venue"] = "".into()).is_err());
        assert!(with(|v| v["machines"][0]["status_url"] = "ftp://x".into()).is_err());
        assert!(with(|v| v["services"][0]["id"] = "Camera".into()).is_err());
    }

    #[test]
    fn unit_name_grammar() {
        for ok in [
            "camera-box.service",
            "strih-tally-mdns.service",
            "user@1000.service",
            "dsync.timer",
            "_x.socket",
        ] {
            assert!(is_unit_name(ok), "{ok}");
        }
        for bad in [
            "",
            ".service",
            "-x.service",
            "x.mount",
            "x",
            "x y.service",
            "x;y.service",
        ] {
            assert!(!is_unit_name(bad), "{bad}");
        }
    }

    #[test]
    fn user_name_and_url_grammar() {
        for ok in ["newlevel", "op_1", "op-2", "_svc", "a"] {
            assert!(is_user_name(ok), "{ok}");
        }
        for bad in ["", "Op", "op.x", "op x", "-op", "1op", "op@"] {
            assert!(!is_user_name(bad), "{bad}");
        }
        for ok in ["http://10.0.0.5:8893/api/status", "http://h"] {
            assert!(is_http_url(ok), "{ok}");
        }
        for bad in [
            "http://",
            "http:///x",
            "https://h/x",
            "file:///etc/passwd",
            "h/x",
        ] {
            assert!(!is_http_url(bad), "{bad}");
        }
    }

    #[test]
    fn load_names_the_file_it_could_not_read() {
        let e = load(Path::new("/nonexistent/services.json")).unwrap_err();
        assert!(e.contains("/nonexistent/services.json"), "{e}");
        let dir = tempfile::tempdir().unwrap();
        let p = dir.path().join("services.json");
        std::fs::write(&p, "{").unwrap();
        let e = load(&p).unwrap_err();
        assert!(e.contains("is invalid"), "{e}");
        std::fs::write(&p, SAMPLE).unwrap();
        assert_eq!(load(&p).unwrap().machine, "cam5");
    }
}
