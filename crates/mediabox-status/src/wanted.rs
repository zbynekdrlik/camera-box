//! Which versions this computer should run, and whether it does (issue 1791).
//!
//! A release carries the list (`scripts/mediabox_wanted.py`, made from the pins). The box fetches the one
//! of the release it should follow to [`FILE`]; this module compares it with what the services say of
//! themselves. It only looks: nothing is installed from here, and a program that is behind is no problem
//! of the machine's health.

use crate::status::ServiceStatus;
use serde::{Deserialize, Serialize};
use std::collections::BTreeMap;
use std::path::Path;

pub const SCHEMA: u32 = 1;
/// Under the filesystem root; in `/run`, because the root of a camera box is read-only.
pub const FILE: &str = "run/mediabox-update/wanted.json";
/// What the last run of `mediabox-install` did, on a computer that installs by itself (`scripts/mediabox_install.py`).
pub const LAST_RUN: &str = "run/mediabox-install/last.json";

#[derive(Debug, Deserialize)]
struct List {
    schema: u32,
    release: String,
    boxes: BTreeMap<String, BoxList>,
}

#[derive(Debug, Deserialize)]
struct BoxList {
    programs: BTreeMap<String, String>,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
#[serde(rename_all = "lowercase")]
pub enum Standing {
    /// It runs the version of the release.
    Right,
    /// It runs another one.
    Other,
    /// It did not say its version.
    Unknown,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct Program {
    pub id: String,
    pub runs: Option<String>,
    pub wanted: String,
    pub standing: Standing,
}

/// The `update` part of the status.
#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct Update {
    pub release: Option<String>,
    pub programs: Vec<Program>,
    /// Why there is no comparison, although a list lies here.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub error: Option<String>,
    /// The last run of `mediabox-install` as it wrote it; absent where nothing installs by itself.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub last_run: Option<serde_json::Value>,
}

/// An unreadable one is said, never taken for none.
fn last_run(fs_root: &Path) -> Option<serde_json::Value> {
    let error = |e: String| serde_json::json!({ "error": e });
    match std::fs::read_to_string(fs_root.join(LAST_RUN)) {
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => None,
        Err(e) => Some(error(format!("the last run cannot be read: {e}"))),
        Ok(text) => Some(
            serde_json::from_str(&text)
                .unwrap_or_else(|e| error(format!("the last run is unreadable: {e}"))),
        ),
    }
}

/// `v1.14.3` and `2.13.2+g0d91afe3ec` name the releases 1.14.3 and 2.13.2.
fn release_number(version: &str) -> &str {
    let v = version.strip_prefix('v').unwrap_or(version);
    v.split_once('+').map_or(v, |(number, _)| number)
}

/// Pure: the list against what the services say. `Err` says why it cannot be compared.
pub fn compare(text: &str, machine: &str, services: &[ServiceStatus]) -> Result<Update, String> {
    let list: List =
        serde_json::from_str(text).map_err(|e| format!("the list is unreadable: {e}"))?;
    if list.schema != SCHEMA {
        return Err(format!(
            "the list has schema {}, this program reads {SCHEMA}",
            list.schema
        ));
    }
    let mine = list
        .boxes
        .get(machine)
        .ok_or_else(|| format!("release {} does not know {machine}", list.release))?;
    let programs = mine
        .programs
        .iter()
        .map(|(id, wanted)| {
            let runs = services
                .iter()
                .find(|s| s.id == *id)
                .and_then(|s| s.version.clone());
            let standing = match &runs {
                None => Standing::Unknown,
                Some(v) if release_number(v) == release_number(wanted) => Standing::Right,
                Some(_) => Standing::Other,
            };
            Program {
                id: id.clone(),
                runs,
                wanted: wanted.clone(),
                standing,
            }
        })
        .collect();
    Ok(Update {
        release: Some(list.release),
        programs,
        error: None,
        last_run: None,
    })
}

/// The comparison of this box; `None` while no list was fetched.
pub fn read(fs_root: &Path, machine: Option<&str>, services: &[ServiceStatus]) -> Option<Update> {
    let last_run = last_run(fs_root);
    let result = match std::fs::read_to_string(fs_root.join(FILE)) {
        Err(e) if e.kind() == std::io::ErrorKind::NotFound && last_run.is_none() => return None,
        Err(e) => Err(format!("the list cannot be read: {e}")),
        Ok(text) => match machine {
            Some(name) => compare(&text, name, services),
            None => Err("this machine has no name".to_string()),
        },
    };
    let update = result.unwrap_or_else(|e| Update {
        release: None,
        programs: Vec::new(),
        error: Some(e),
        last_run: None,
    });
    Some(Update { last_run, ..update })
}

#[cfg(test)]
mod tests {
    use super::*;

    fn service(id: &str, version: Option<&str>) -> ServiceStatus {
        ServiceStatus {
            id: id.into(),
            app: id.into(),
            status_url: None,
            probe_url: None,
            active: "active".into(),
            state: None,
            health: None,
            version: version.map(str::to_string),
            units: vec![],
            status_error: None,
        }
    }

    const LIST: &str = r#"{"schema":1,"release":"2.9.0","boxes":{"cam2":{"venue":"snv",
        "programs":{"vcapture":"2.13.2","bkshading-relay":"1.14.0","intercom-cambox":"2.0.11","obs":"1.3.0"},
        "not_pinned":["dsync"]}}}"#;

    #[test]
    fn it_says_of_each_program_whether_it_is_the_wanted_one() {
        let services = [
            service("vcapture", Some("2.13.2+g0d91afe3ec")),
            service("obs", Some("v1.3.0")),
            service("bkshading-relay", Some("1.13.0")),
            service("intercom-cambox", None),
            service("dsync", Some("2.0.1")),
        ];
        let u = compare(LIST, "cam2", &services).unwrap();
        assert_eq!(u.release.as_deref(), Some("2.9.0"));
        let standing: Vec<_> = u
            .programs
            .iter()
            .map(|p| (p.id.as_str(), p.standing))
            .collect();
        assert_eq!(
            standing,
            [
                ("bkshading-relay", Standing::Other),
                ("intercom-cambox", Standing::Unknown),
                ("obs", Standing::Right),
                ("vcapture", Standing::Right),
            ],
            "and not a word about dsync, which no pin names"
        );
    }

    #[test]
    fn a_longer_number_is_another_version() {
        let u = compare(LIST, "cam2", &[service("vcapture", Some("2.13.20"))]).unwrap();
        let p = u.programs.iter().find(|p| p.id == "vcapture").unwrap();
        assert_eq!(p.standing, Standing::Other);
    }

    #[test]
    fn a_list_that_does_not_fit_is_an_error_and_never_a_right() {
        assert!(compare(LIST, "cam9", &[])
            .unwrap_err()
            .contains("does not know cam9"));
        let other = LIST.replace("\"schema\":1", "\"schema\":2");
        assert!(compare(&other, "cam2", &[])
            .unwrap_err()
            .contains("schema 2"));
        assert!(compare("{", "cam2", &[])
            .unwrap_err()
            .contains("unreadable"));
    }

    #[test]
    fn the_last_install_is_shown_and_a_broken_record_is_said() {
        let root = tempfile::tempdir().unwrap();
        let file = root.path().join(LAST_RUN);
        std::fs::create_dir_all(file.parent().unwrap()).unwrap();
        std::fs::write(&file, r#"{"programs":{"vswitcher":{"result":"back"}}}"#).unwrap();
        let u = read(root.path(), Some("strih-snv"), &[]).unwrap();
        assert_eq!(
            u.last_run.unwrap()["programs"]["vswitcher"]["result"],
            "back"
        );
        std::fs::write(&file, "{").unwrap();
        let u = read(root.path(), Some("strih-snv"), &[]).unwrap();
        assert!(u.last_run.unwrap()["error"]
            .as_str()
            .unwrap()
            .contains("unreadable"));
    }

    #[test]
    fn without_a_list_nothing_is_said_and_a_broken_one_is() {
        let root = tempfile::tempdir().unwrap();
        assert_eq!(read(root.path(), Some("cam2"), &[]), None);
        let file = root.path().join(FILE);
        std::fs::create_dir_all(file.parent().unwrap()).unwrap();
        std::fs::write(&file, LIST).unwrap();
        assert_eq!(
            read(root.path(), Some("cam2"), &[]).unwrap().programs.len(),
            4
        );
        assert!(read(root.path(), None, &[]).unwrap().error.is_some());
        std::fs::write(&file, "nothing").unwrap();
        let u = read(root.path(), Some("cam2"), &[]).unwrap();
        assert!(u.release.is_none() && u.error.is_some());
    }
}
