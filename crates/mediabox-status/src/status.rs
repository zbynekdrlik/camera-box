//! `GET /api/status` of the machine service (dcontroller's rig-service contract v2, sections 1-4):
//! `app: "machine"`, `contract: 2`, `machine: {name, addresses}` from the identity file, `state: "on"`,
//! `switchable: false`, and `services: [{id, app, status_url, ...}]`: every rig service the box can run
//! (from the manifest), also those that are off or down. Each service judges its own health and owns
//! its own on/off; this service judges only what belongs to no single service: its identity and
//! manifest, and whether each listed service is installed and running.
//!
//! [`assemble_service`] and [`box_health`] are pure (gathered facts in, the status out) and unit-tested;
//! [`gather_service`] / [`machine_status`] do the reads.

use crate::identity;
use crate::manifest::{self, ServiceDef, VersionSource};
use crate::probe::{self, Health};
use crate::systemd::{self, UnitProps};
use crate::Config;
use serde::Serialize;
use serde_json::Value;

/// The rig-service contract version this status follows.
pub const CONTRACT: u32 = 2;
/// The contract's `app` of the machine service (section 4).
pub const APP: &str = "machine";

/// One problem the agent sees, with how bad it is.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Problem {
    pub severity: Health,
    pub text: String,
}

impl Problem {
    pub fn warn(text: impl Into<String>) -> Self {
        Problem {
            severity: Health::Warn,
            text: text.into(),
        }
    }
    pub fn bad(text: impl Into<String>) -> Self {
        Problem {
            severity: Health::Bad,
            text: text.into(),
        }
    }
}

/// What was read about one service.
#[derive(Debug, Clone)]
pub struct ServiceFacts {
    pub def: ServiceDef,
    /// One per `def.units`, same order.
    pub units: Vec<Result<UnitProps, String>>,
    /// Its own status document; `None` = not read (no status, not running, or the agent itself).
    pub status: Option<Result<Value, String>>,
    pub version: Result<String, String>,
}

/// A unit as systemd reports it (`load` / `enabled` / `active` are its `LoadState`, `UnitFileState`,
/// `ActiveState`; `unknown` when unreadable).
#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct UnitView {
    pub name: String,
    pub load: String,
    pub enabled: String,
    pub active: String,
}

/// One entry of `services`: the contract's `id`, `app`, `status_url`, then what this service read
/// about it (a reader ignores fields it does not know).
#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct ServiceStatus {
    pub id: String,
    pub app: String,
    /// Where the service's own status is (`null`: a loopback-only status, or none).
    pub status_url: Option<String>,
    /// The main unit's `ActiveState` (`active`, `inactive`, `failed`, ...; `unknown` when unreadable).
    pub active: String,
    /// The service's own `state` (contract section 3) when its status says it.
    pub state: Option<String>,
    /// The service's own health from its status; `null` when not read or not judged.
    pub health: Option<Health>,
    pub version: Option<String>,
    pub units: Vec<UnitView>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub status_error: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct MachineView {
    pub name: String,
    pub addresses: Vec<String>,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct StatusDoc {
    pub app: &'static str,
    pub version: &'static str,
    pub run_id: String,
    pub health: Health,
    pub problems: Vec<String>,
    pub contract: u32,
    /// From the identity file only; `null` when it is missing or invalid (never a guessed name).
    pub machine: Option<MachineView>,
    pub state: &'static str,
    pub switchable: bool,
    pub services: Vec<ServiceStatus>,
}

fn running(active: &str) -> bool {
    matches!(active, "active" | "activating" | "reloading")
}

/// A unit-file state that starts the unit at boot (or a unit without an enable state of its own).
fn starts_at_boot(unit_file_state: &str) -> bool {
    matches!(
        unit_file_state,
        "enabled"
            | "enabled-runtime"
            | "static"
            | "indirect"
            | "alias"
            | "linked"
            | "linked-runtime"
            | "generated"
            | "transient"
    )
}

/// Pure: the service's entry and the problems it shows the machine. A service the box does not start
/// (disabled, masked) and that is not running is listed without a problem: whether a service is on
/// is its own business. Not installed, crashed or stopped while it starts at boot, or an unreadable
/// status while it runs: those are the machine's problems (warn).
pub fn assemble_service(f: &ServiceFacts) -> (ServiceStatus, Vec<Problem>) {
    let id = &f.def.id;
    let mut problems = Vec::new();
    let units: Vec<UnitView> = f
        .def
        .units
        .iter()
        .zip(&f.units)
        .map(|(name, r)| match r {
            Ok(p) => {
                if p.load_state == "not-found" {
                    problems.push(Problem::warn(format!("{id}: {name} is not installed")));
                } else if starts_at_boot(&p.unit_file_state) && !running(&p.active_state) {
                    problems.push(Problem::warn(format!(
                        "{id}: {name} is {} although it starts at boot ({})",
                        p.active_state, p.unit_file_state
                    )));
                }
                UnitView {
                    name: name.clone(),
                    load: p.load_state.clone(),
                    enabled: p.unit_file_state.clone(),
                    active: p.active_state.clone(),
                }
            }
            Err(e) => {
                problems.push(Problem::warn(format!("{id}: cannot read {name}: {e}")));
                UnitView {
                    name: name.clone(),
                    load: "unknown".into(),
                    enabled: "unknown".into(),
                    active: "unknown".into(),
                }
            }
        })
        .collect();
    let active = units
        .first()
        .map_or_else(|| "unknown".to_string(), |u| u.active.clone());
    let (mut health, mut state, mut status_error) = (None, None, None);
    match &f.status {
        Some(Ok(v)) => {
            health = probe::health_of(v);
            state = v
                .get("state")
                .and_then(Value::as_str)
                .filter(|s| matches!(*s, "on" | "off"))
                .map(str::to_string);
        }
        Some(Err(e)) => {
            let url = f.def.probe_url.as_deref().unwrap_or("?");
            problems.push(Problem::warn(format!(
                "{id}: its status {url} is unreadable: {e}"
            )));
            status_error = Some(e.clone());
        }
        None => {}
    }
    let s = ServiceStatus {
        id: id.clone(),
        app: f.def.app.clone(),
        status_url: f.def.status_url.clone(),
        active,
        state,
        health,
        version: f.version.as_ref().ok().cloned(),
        units,
        status_error,
    };
    (s, problems)
}

/// Pure: the worst severity, `ok` without problems.
pub fn box_health(problems: &[Problem]) -> Health {
    problems
        .iter()
        .map(|p| p.severity)
        .max()
        .unwrap_or(Health::Ok)
}

/// Read one service: its units, then (only while its main unit runs) its own status, then its version.
pub async fn gather_service(def: ServiceDef, fs_root: std::path::PathBuf) -> ServiceFacts {
    let mut units = Vec::with_capacity(def.units.len());
    for u in &def.units {
        units.push(match &def.user {
            None => systemd::show(u).await,
            Some(user) => crate::userunit::read(&fs_root, user, u),
        });
    }
    let main_running = matches!(units.first(), Some(Ok(p)) if running(&p.active_state));
    let status = match (&def.probe_url, &def.version) {
        (_, VersionSource::SelfBuild) => None,
        (Some(url), _) if main_running => Some(probe::get_json(url, probe::PROBE_TIMEOUT).await),
        _ => None,
    };
    let version =
        crate::version::read(&def.version, status.as_ref().and_then(|s| s.as_ref().ok())).await;
    tracing::debug!(
        service = %def.id,
        units = ?units,
        status_read = status.as_ref().map(|s| s.is_ok()),
        version = ?version,
        "service read"
    );
    ServiceFacts {
        def,
        units,
        status,
        version,
    }
}

/// Read every service concurrently, in manifest order.
pub async fn gather_services(defs: &[ServiceDef], fs_root: &std::path::Path) -> Vec<ServiceFacts> {
    let mut set = tokio::task::JoinSet::new();
    for (i, d) in defs.iter().cloned().enumerate() {
        let root = fs_root.to_path_buf();
        set.spawn(async move { (i, gather_service(d, root).await) });
    }
    let mut out: Vec<Option<ServiceFacts>> = vec![None; defs.len()];
    while let Some(joined) = set.join_next().await {
        match joined {
            Ok((i, f)) => out[i] = Some(f),
            Err(e) => tracing::error!(error = %e, "a service read task failed"),
        }
    }
    out.into_iter()
        .zip(defs)
        .map(|(f, d)| {
            f.unwrap_or_else(|| ServiceFacts {
                def: d.clone(),
                units: d
                    .units
                    .iter()
                    .map(|_| Err("the read task failed".to_string()))
                    .collect(),
                status: None,
                version: Err("the read task failed".to_string()),
            })
        })
        .collect()
}

/// The services of a manifest as status lines + their problems.
pub async fn services_status(
    defs: &[ServiceDef],
    fs_root: &std::path::Path,
) -> (Vec<ServiceStatus>, Vec<Problem>) {
    let mut services = Vec::new();
    let mut problems = Vec::new();
    for f in gather_services(defs, fs_root).await {
        let (s, p) = assemble_service(&f);
        services.push(s);
        problems.extend(p);
    }
    (services, problems)
}

/// The whole `GET /api/status` document (contract v2 sections 1-4).
pub async fn machine_status(cfg: &Config, run_id: &str) -> StatusDoc {
    let mut problems = Vec::new();
    let identity = match identity::load(&cfg.identity_path) {
        Ok(id) => Some(id),
        Err(e) => {
            problems.push(Problem::bad(format!(
                "{e}; the machine has no name until setup writes it"
            )));
            None
        }
    };
    let services = match manifest::load(&cfg.manifest_path) {
        Ok(m) => {
            if let Some(id) = &identity {
                if id.name != m.machine {
                    problems.push(Problem::warn(format!(
                        "the services manifest was written for {}, the identity file names {}",
                        m.machine, id.name
                    )));
                }
            }
            let (services, p) = services_status(&m.services, &cfg.fs_root).await;
            problems.extend(p);
            services
        }
        Err(e) => {
            problems.push(Problem::bad(format!(
                "{e}; this machine's services cannot be listed"
            )));
            Vec::new()
        }
    };
    let health = box_health(&problems);
    tracing::debug!(health = health.as_str(), problems = ?problems, "status");
    StatusDoc {
        app: APP,
        version: crate::version::SELF_VERSION,
        run_id: run_id.to_string(),
        health,
        problems: problems.into_iter().map(|p| p.text).collect(),
        contract: CONTRACT,
        machine: identity.map(|id| MachineView {
            name: id.name,
            addresses: id.addresses,
        }),
        state: "on",
        switchable: false,
        services,
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn def(units: &[&str]) -> ServiceDef {
        ServiceDef {
            id: "svc".into(),
            app: "app".into(),
            units: units.iter().map(|u| u.to_string()).collect(),
            user: None,
            status_url: Some("http://10.0.0.5:9000/api/status".into()),
            probe_url: Some("http://10.0.0.5:9000/api/status".into()),
            version: VersionSource::Status,
        }
    }

    fn props(load: &str, active: &str, file: &str) -> Result<UnitProps, String> {
        Ok(UnitProps {
            load_state: load.into(),
            active_state: active.into(),
            unit_file_state: file.into(),
        })
    }

    fn facts(
        units: Vec<Result<UnitProps, String>>,
        status: Option<Result<Value, String>>,
    ) -> ServiceFacts {
        let names: Vec<String> = (0..units.len()).map(|i| format!("u{i}.service")).collect();
        let refs: Vec<&str> = names.iter().map(String::as_str).collect();
        ServiceFacts {
            def: def(&refs),
            units,
            status,
            version: Ok("1.0.0".into()),
        }
    }

    fn texts(p: &[Problem]) -> Vec<String> {
        p.iter().map(|p| p.text.clone()).collect()
    }

    #[test]
    fn a_running_service_has_the_contract_fields_and_its_own_word() {
        let f = facts(
            vec![props("loaded", "active", "enabled")],
            Some(Ok(
                json!({"health": "warn", "state": "off", "version": "1.0.0"}),
            )),
        );
        let (s, p) = assemble_service(&f);
        assert!(p.is_empty(), "its own warn is its own: {p:?}");
        let j = serde_json::to_value(&s).unwrap();
        assert_eq!(j["id"], "svc");
        assert_eq!(j["app"], "app");
        assert_eq!(j["status_url"], "http://10.0.0.5:9000/api/status");
        assert_eq!(j["active"], "active");
        assert_eq!(j["state"], "off", "the service's own section-3 state");
        assert_eq!(j["health"], "warn");
        assert_eq!(j["version"], "1.0.0");
        assert_eq!(
            j["units"],
            json!([{"name": "u0.service", "load": "loaded", "enabled": "enabled", "active": "active"}])
        );
        assert!(j.get("status_error").is_none());
    }

    #[test]
    fn a_service_the_box_does_not_start_is_listed_without_a_problem() {
        for file in ["disabled", "masked"] {
            let mut f = facts(vec![props("loaded", "inactive", file)], None);
            f.version = Err("its status was not read".into());
            let (s, p) = assemble_service(&f);
            assert!(p.is_empty(), "{file}: {p:?}");
            assert_eq!(s.active, "inactive");
            assert_eq!(
                (s.health, s.state.as_deref(), s.version.as_deref()),
                (None, None, None)
            );
        }
    }

    #[test]
    fn the_machines_problems_are_warnings() {
        let cases: Vec<(ServiceFacts, &str)> = vec![
            (
                facts(vec![props("not-found", "inactive", "")], None),
                "svc: u0.service is not installed",
            ),
            (
                facts(vec![props("loaded", "failed", "enabled")], None),
                "svc: u0.service is failed although it starts at boot (enabled)",
            ),
            (
                facts(vec![props("loaded", "inactive", "static")], None),
                "u0.service is inactive although it starts at boot (static)",
            ),
            (
                facts(vec![Err("Failed to connect to bus".into())], None),
                "svc: cannot read u0.service: Failed to connect to bus",
            ),
            (
                facts(
                    vec![props("loaded", "active", "enabled")],
                    Some(Err("connect 10.0.0.5:9000: refused".into())),
                ),
                "svc: its status http://10.0.0.5:9000/api/status is unreadable: connect",
            ),
            (
                facts(
                    vec![
                        props("loaded", "active", "enabled"),
                        props("loaded", "failed", "enabled"),
                    ],
                    None,
                ),
                "svc: u1.service is failed",
            ),
        ];
        for (f, needle) in cases {
            let (_, p) = assemble_service(&f);
            assert_eq!(box_health(&p), Health::Warn, "{needle}: {p:?}");
            assert!(
                texts(&p).iter().any(|t| t.contains(needle)),
                "{needle}: {p:?}"
            );
        }
    }

    #[test]
    fn an_unreadable_status_is_named_on_the_service_too() {
        let f = facts(
            vec![props("loaded", "active", "enabled")],
            Some(Err("no answer within 1500 ms".into())),
        );
        let (s, _) = assemble_service(&f);
        assert_eq!(s.status_error.as_deref(), Some("no answer within 1500 ms"));
        assert_eq!(s.health, None);
    }

    #[test]
    fn a_state_that_is_not_on_or_off_is_not_taken() {
        let f = facts(
            vec![props("loaded", "active", "enabled")],
            Some(Ok(json!({"state": "paused"}))),
        );
        assert_eq!(assemble_service(&f).0.state, None);
        let f = facts(
            vec![props("loaded", "active", "enabled")],
            Some(Ok(json!({"state": "on"}))),
        );
        assert_eq!(assemble_service(&f).0.state.as_deref(), Some("on"));
    }

    #[test]
    fn a_service_without_units_reads_unknown() {
        let mut f = facts(vec![], None);
        f.def.units.clear();
        assert_eq!(assemble_service(&f).0.active, "unknown");
    }

    #[test]
    fn box_health_is_the_worst() {
        assert_eq!(box_health(&[]), Health::Ok);
        assert_eq!(box_health(&[Problem::warn("a")]), Health::Warn);
        assert_eq!(
            box_health(&[Problem::warn("a"), Problem::bad("b"), Problem::warn("c")]),
            Health::Bad
        );
    }
}
