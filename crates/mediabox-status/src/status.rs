//! `GET /api/status`: the machine with its addresses and services, each with its state, its own health
//! and version, and the agent's verdict over all of it (`health` + `problems`).
//!
//! [`assemble_service`] and [`box_health`] are pure (gathered facts in, the status out) and unit-tested;
//! [`gather_service`] / [`machine_status`] do the reads.

use crate::addresses::{self, Address};
use crate::manifest::{self, ServiceDef, VersionSource};
use crate::probe::{self, Health};
use crate::systemd::{self, UnitProps, UnitState};
use crate::Config;
use serde::Serialize;
use serde_json::Value;

/// The status document schema (`schema` in `GET /api/status`).
pub const STATUS_SCHEMA: u32 = 1;
pub const APP: &str = "mediabox-status";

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

#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct UnitView {
    pub name: String,
    pub state: UnitState,
    pub active: String,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct ServiceStatus {
    pub id: String,
    pub app: String,
    pub version: Option<String>,
    /// The main unit's on/off state (`on`, `off`, `absent`, `unknown`).
    pub state: UnitState,
    /// The main unit's `ActiveState` (`active`, `inactive`, `failed`, ...).
    pub active: String,
    /// The service's own health from its status; `null` when it was not read or judges nothing.
    pub health: Option<Health>,
    pub status_url: Option<String>,
    pub switchable: bool,
    pub units: Vec<UnitView>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub status_error: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct MachineView {
    pub name: String,
    pub venue: Option<String>,
    pub lan_address: Option<String>,
    pub addresses: Vec<Address>,
    pub services: Vec<ServiceStatus>,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct StatusDoc {
    pub schema: u32,
    pub app: &'static str,
    pub version: &'static str,
    pub run_id: String,
    pub health: Health,
    pub problems: Vec<String>,
    pub machine: MachineView,
}

fn running(active: &str) -> bool {
    matches!(active, "active" | "activating" | "reloading")
}

/// Pure: the service's status line and the problems it shows.
pub fn assemble_service(f: &ServiceFacts) -> (ServiceStatus, Vec<Problem>) {
    let id = &f.def.id;
    let mut problems = Vec::new();
    let units: Vec<UnitView> = f
        .def
        .units
        .iter()
        .zip(&f.units)
        .map(|(name, r)| match r {
            Ok(p) => UnitView {
                name: name.clone(),
                state: systemd::unit_state(p),
                active: p.active_state.clone(),
            },
            Err(e) => {
                problems.push(Problem::bad(format!("{id}: cannot read {name}: {e}")));
                UnitView {
                    name: name.clone(),
                    state: UnitState::Unknown,
                    active: "unknown".into(),
                }
            }
        })
        .collect();
    let main = units.first().cloned().unwrap_or(UnitView {
        name: String::new(),
        state: UnitState::Unknown,
        active: "unknown".into(),
    });
    let main_read = f.units.first().is_some_and(|r| r.is_ok());
    if main_read {
        match main.state {
            UnitState::Absent => problems.push(Problem::bad(format!(
                "{id}: {} is not installed on this box",
                main.name
            ))),
            UnitState::Unknown => {
                if let Some(Ok(p)) = f.units.first() {
                    problems.push(Problem::warn(format!(
                        "{id}: {} has an unclear state (LoadState={}, UnitFileState={})",
                        main.name, p.load_state, p.unit_file_state
                    )));
                }
            }
            UnitState::On => match main.active.as_str() {
                "active" => {}
                "activating" | "reloading" => problems.push(Problem::warn(format!(
                    "{id}: switched on, {} is {}",
                    main.name, main.active
                ))),
                other => problems.push(Problem::bad(format!(
                    "{id}: switched on but {} is {other}",
                    main.name
                ))),
            },
            UnitState::Off => {
                if running(&main.active) {
                    problems.push(Problem::warn(format!(
                        "{id}: switched off but {} still runs ({})",
                        main.name, main.active
                    )));
                }
            }
        }
        for (u, r) in units.iter().zip(&f.units).skip(1) {
            if r.is_ok() && u.state != main.state {
                problems.push(Problem::warn(format!(
                    "{id}: {} is {}, its main unit {} is {}",
                    u.name,
                    u.state.as_str(),
                    main.name,
                    main.state.as_str()
                )));
            }
        }
    }
    let mut health = None;
    let mut status_error = None;
    match &f.status {
        Some(Ok(v)) => {
            health = probe::health_of(v);
            let theirs: Vec<String> = v
                .get("problems")
                .and_then(Value::as_array)
                .map(|a| {
                    a.iter()
                        .filter_map(Value::as_str)
                        .take(3)
                        .map(str::to_string)
                        .collect()
                })
                .unwrap_or_default();
            let said = if theirs.is_empty() {
                String::new()
            } else {
                format!(": {}", theirs.join("; "))
            };
            match health {
                Some(Health::Bad) => {
                    problems.push(Problem::bad(format!("{id} reports health bad{said}")))
                }
                Some(Health::Warn) => {
                    problems.push(Problem::warn(format!("{id} reports health warn{said}")))
                }
                _ => {}
            }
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
    let version = f.version.as_ref().ok().cloned();
    if let Err(e) = &f.version {
        if main.state == UnitState::On && main.active == "active" {
            problems.push(Problem::warn(format!("{id}: its version is unknown: {e}")));
        }
    }
    let s = ServiceStatus {
        id: id.clone(),
        app: f.def.app.clone(),
        version,
        state: main.state,
        active: main.active,
        health,
        status_url: f.def.status_url.clone(),
        switchable: f.def.switchable,
        units,
        status_error,
    };
    (s, problems)
}

/// Pure: a read-only box whose root does not read `ro` (an rw window is open, or it is stuck
/// writable: the issue-1405 state), or whose root mode is unreadable.
pub fn root_problem(
    machine: &str,
    declared: manifest::RootDecl,
    mode: &crate::rootfs::RootMode,
) -> Option<Problem> {
    use crate::rootfs::RootMode;
    match (declared, mode) {
        (manifest::RootDecl::Ro, RootMode::Rw) => Some(Problem::warn(format!(
            "the root of {machine} reads rw although it runs read-only: an rw window is open, or the \
             root is stuck writable (find the writer: fuser -vm /)"
        ))),
        (_, RootMode::Unknown(why)) => Some(Problem::warn(format!(
            "the root's mount mode is unreadable: {why}"
        ))),
        _ => None,
    }
}

/// Pure: the worst severity, `ok` without problems.
pub fn box_health(problems: &[Problem]) -> Health {
    problems
        .iter()
        .map(|p| p.severity)
        .max()
        .unwrap_or(Health::Ok)
}

/// Read one service: its units, then (only when it is switched on and running) its own status, then
/// its version.
pub async fn gather_service(def: ServiceDef) -> ServiceFacts {
    let user = def.user.clone();
    let mut units = Vec::with_capacity(def.units.len());
    for u in &def.units {
        units.push(systemd::show(user.as_deref(), u).await);
    }
    let main_running = matches!(units.first(), Some(Ok(p))
        if systemd::unit_state(p) == UnitState::On && running(&p.active_state));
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
pub async fn gather_services(defs: &[ServiceDef]) -> Vec<ServiceFacts> {
    let mut set = tokio::task::JoinSet::new();
    for (i, d) in defs.iter().cloned().enumerate() {
        set.spawn(async move { (i, gather_service(d).await) });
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
pub async fn services_status(defs: &[ServiceDef]) -> (Vec<ServiceStatus>, Vec<Problem>) {
    let mut services = Vec::new();
    let mut problems = Vec::new();
    for f in gather_services(defs).await {
        let (s, p) = assemble_service(&f);
        services.push(s);
        problems.extend(p);
    }
    (services, problems)
}

fn hostname() -> String {
    std::fs::read_to_string("/proc/sys/kernel/hostname")
        .map(|s| s.trim().to_string())
        .unwrap_or_else(|_| "unknown".to_string())
}

/// The whole `GET /api/status` document.
pub async fn machine_status(cfg: &Config, run_id: &str) -> StatusDoc {
    let mut problems = Vec::new();
    let manifest = manifest::load(&cfg.manifest_path);
    let (name, venue, lan, services) = match &manifest {
        Ok(m) => {
            let (services, p) = services_status(&m.services).await;
            problems.extend(p);
            (
                m.machine.clone(),
                Some(m.venue.clone()),
                Some(m.lan_address.clone()),
                services,
            )
        }
        Err(e) => {
            problems.push(Problem::bad(e.clone()));
            (hostname(), None, None, Vec::new())
        }
    };
    if let Ok(m) = &manifest {
        if let Some(p) = root_problem(&m.machine, m.root, &crate::rootfs::read_root_mode().await) {
            problems.push(p);
        }
    }
    let addresses = match addresses::read().await {
        Ok(a) => a,
        Err(e) => {
            problems.push(Problem::warn(format!("cannot read the addresses: {e}")));
            Vec::new()
        }
    };
    if let Err(e) = crate::token::load(&cfg.token_path) {
        problems.push(Problem::warn(format!(
            "switching is not set up on this box: {e}"
        )));
    }
    let health = box_health(&problems);
    tracing::debug!(health = health.as_str(), problems = ?problems, "status");
    StatusDoc {
        schema: STATUS_SCHEMA,
        app: APP,
        version: crate::version::SELF_VERSION,
        run_id: run_id.to_string(),
        health,
        problems: problems.into_iter().map(|p| p.text).collect(),
        machine: MachineView {
            name,
            venue,
            lan_address: lan,
            addresses,
            services,
        },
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
            switchable: true,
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
    fn a_healthy_running_service() {
        let f = facts(
            vec![props("loaded", "active", "enabled")],
            Some(Ok(json!({"health": "ok", "version": "1.0.0"}))),
        );
        let (s, p) = assemble_service(&f);
        assert!(p.is_empty(), "{p:?}");
        assert_eq!(s.state, UnitState::On);
        assert_eq!(s.active, "active");
        assert_eq!(s.health, Some(Health::Ok));
        assert_eq!(s.version.as_deref(), Some("1.0.0"));
        assert_eq!(
            s.status_url.as_deref(),
            Some("http://10.0.0.5:9000/api/status")
        );
        assert!(s.switchable);
        let j = serde_json::to_value(&s).unwrap();
        assert_eq!(j["state"], "on");
        assert_eq!(j["health"], "ok");
        assert!(j.get("status_error").is_none());
    }

    #[test]
    fn a_switched_off_service_is_listed_without_a_problem() {
        let mut f = facts(vec![props("masked", "inactive", "masked")], None);
        f.version = Err("its status was not read".into());
        let (s, p) = assemble_service(&f);
        assert!(p.is_empty(), "{p:?}");
        assert_eq!(s.state, UnitState::Off);
        assert_eq!(s.health, None);
        assert_eq!(s.version, None);
        assert_eq!(serde_json::to_value(&s).unwrap()["state"], "off");
    }

    #[test]
    fn the_problems_and_their_weight() {
        let cases: Vec<(ServiceFacts, Health, &str)> = vec![
            (
                facts(vec![props("loaded", "failed", "enabled")], None),
                Health::Bad,
                "switched on but u0.service is failed",
            ),
            (
                facts(vec![props("loaded", "activating", "enabled")], None),
                Health::Warn,
                "u0.service is activating",
            ),
            (
                facts(vec![props("loaded", "active", "disabled")], None),
                Health::Warn,
                "switched off but u0.service still runs",
            ),
            (
                facts(vec![props("not-found", "inactive", "")], None),
                Health::Bad,
                "u0.service is not installed",
            ),
            (
                facts(vec![props("error", "inactive", "bad")], None),
                Health::Warn,
                "unclear state",
            ),
            (
                facts(vec![Err("Failed to connect to bus".into())], None),
                Health::Bad,
                "cannot read u0.service: Failed to connect to bus",
            ),
            (
                facts(
                    vec![props("loaded", "active", "enabled")],
                    Some(Err("connect 10.0.0.5:9000: refused".into())),
                ),
                Health::Warn,
                "its status http://10.0.0.5:9000/api/status is unreadable: connect",
            ),
            (
                facts(
                    vec![props("loaded", "active", "enabled")],
                    Some(Ok(
                        json!({"health": "bad", "problems": ["no source", "x", "y", "z"]}),
                    )),
                ),
                Health::Bad,
                "svc reports health bad: no source; x; y",
            ),
            (
                facts(
                    vec![props("loaded", "active", "enabled")],
                    Some(Ok(json!({"healthy": false}))),
                ),
                Health::Bad,
                "svc reports health bad",
            ),
            (
                facts(
                    vec![props("loaded", "active", "enabled")],
                    Some(Ok(json!({"health": "warn"}))),
                ),
                Health::Warn,
                "svc reports health warn",
            ),
            (
                facts(
                    vec![
                        props("loaded", "active", "enabled"),
                        props("masked", "inactive", "masked"),
                    ],
                    None,
                ),
                Health::Warn,
                "u1.service is off, its main unit u0.service is on",
            ),
        ];
        for (f, want, needle) in cases {
            let (_, p) = assemble_service(&f);
            assert_eq!(box_health(&p), want, "{needle}: {p:?}");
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
    fn an_unknown_version_is_a_problem_only_while_it_runs() {
        let mut f = facts(vec![props("loaded", "active", "enabled")], None);
        f.version = Err("dsync printed no version".into());
        let (s, p) = assemble_service(&f);
        assert_eq!(s.version, None);
        assert_eq!(box_health(&p), Health::Warn);
        assert!(texts(&p)[0].contains("its version is unknown: dsync printed no version"));
        let mut f = facts(vec![props("loaded", "inactive", "disabled")], None);
        f.version = Err("x".into());
        assert!(assemble_service(&f).1.is_empty());
        let mut f = facts(vec![props("loaded", "active", "disabled")], None);
        f.version = Err("x".into());
        assert_eq!(
            texts(&assemble_service(&f).1),
            ["svc: switched off but u0.service still runs (active)"],
            "a switched-off service's version is no problem, even while it still runs"
        );
    }

    #[test]
    fn a_read_only_box_with_a_writable_root_is_a_problem() {
        use crate::manifest::RootDecl;
        use crate::rootfs::RootMode;
        assert_eq!(root_problem("cam2", RootDecl::Ro, &RootMode::Ro), None);
        assert_eq!(root_problem("strih-snv", RootDecl::Rw, &RootMode::Rw), None);
        assert_eq!(root_problem("strih-snv", RootDecl::Rw, &RootMode::Ro), None);
        let p = root_problem("cam2", RootDecl::Ro, &RootMode::Rw).unwrap();
        assert_eq!(p.severity, Health::Warn);
        assert!(p
            .text
            .contains("the root of cam2 reads rw although it runs read-only"));
        let p = root_problem("cam2", RootDecl::Rw, &RootMode::Unknown("x".into())).unwrap();
        assert!(p.text.contains("unreadable: x"));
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
