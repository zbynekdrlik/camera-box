//! What the machine service writes to the journal at `info`: a service's line only when its facts
//! change, the machine's line only when its health or problems change, and a summary every
//! [`SUMMARY_EVERY`]. A status read every few seconds must not write a line per service each time: a
//! camera box keeps its journal in a 20M RAM store (`scripts/lib/log-diet.sh`). Everything per read
//! stays at `debug`, on demand.
//!
//! [`ChangeLog::observe`] is pure (a status document and the time in, the lines to write out);
//! [`emit`] writes them.

use crate::probe::Health;
use crate::status::{ServiceStatus, StatusDoc};
use std::collections::BTreeMap;
use std::time::{Duration, Instant};

/// How often the summary line is written while nothing changes.
pub const SUMMARY_EVERY: Duration = Duration::from_secs(600);

/// One line to write.
#[derive(Debug, Clone, PartialEq)]
pub enum Line {
    /// A service read for the first time, or read differently from the last time.
    Service(ServiceStatus),
    /// A service no longer in the manifest.
    ServiceGone(String),
    /// The machine's health or problems changed.
    Machine {
        health: Health,
        problems: Vec<String>,
    },
    Summary {
        health: Health,
        services: usize,
        problems: usize,
    },
}

/// The facts last written, per service and for the machine.
#[derive(Debug, Default)]
pub struct ChangeLog {
    services: BTreeMap<String, ServiceStatus>,
    machine: Option<(Health, Vec<String>)>,
    last_summary: Option<Instant>,
}

impl ChangeLog {
    /// Pure: the lines DOC (read at NOW) calls for, remembered so that the same facts write nothing.
    pub fn observe(&mut self, doc: &StatusDoc, now: Instant) -> Vec<Line> {
        let mut lines = Vec::new();
        for s in &doc.services {
            if self.services.get(&s.id) != Some(s) {
                self.services.insert(s.id.clone(), s.clone());
                lines.push(Line::Service(s.clone()));
            }
        }
        let gone: Vec<String> = self
            .services
            .keys()
            .filter(|id| !doc.services.iter().any(|s| &s.id == *id))
            .cloned()
            .collect();
        for id in gone {
            self.services.remove(&id);
            lines.push(Line::ServiceGone(id));
        }
        let machine = (doc.health, doc.problems.clone());
        if self.machine.as_ref() != Some(&machine) {
            lines.push(Line::Machine {
                health: machine.0,
                problems: machine.1.clone(),
            });
            self.machine = Some(machine);
        }
        if self
            .last_summary
            .is_none_or(|at| now.duration_since(at) >= SUMMARY_EVERY)
        {
            self.last_summary = Some(now);
            lines.push(Line::Summary {
                health: doc.health,
                services: doc.services.len(),
                problems: doc.problems.len(),
            });
        }
        lines
    }
}

/// Write LINES at `info`.
pub fn emit(lines: &[Line]) {
    for line in lines {
        match line {
            Line::Service(s) => tracing::info!(
                service = %s.id,
                app = %s.app,
                active = %s.active,
                state = %s.state.as_deref().unwrap_or("-"),
                health = %s.health.map_or("-", Health::as_str),
                version = %s.version.as_deref().unwrap_or("-"),
                status_error = %s.status_error.as_deref().unwrap_or("-"),
                "service changed"
            ),
            Line::ServiceGone(id) => {
                tracing::info!(service = %id, "service gone from the manifest")
            }
            Line::Machine { health, problems } => {
                tracing::info!(health = health.as_str(), ?problems, "machine changed")
            }
            Line::Summary {
                health,
                services,
                problems,
            } => tracing::info!(
                health = health.as_str(),
                services,
                problems,
                "status summary"
            ),
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn svc(id: &str, active: &str) -> ServiceStatus {
        ServiceStatus {
            id: id.into(),
            app: "app".into(),
            status_url: None,
            probe_url: None,
            active: active.into(),
            state: None,
            health: None,
            version: Some("1.0".into()),
            units: Vec::new(),
            status_error: None,
        }
    }

    fn doc(services: Vec<ServiceStatus>, health: Health, problems: &[&str]) -> StatusDoc {
        StatusDoc {
            app: "machine",
            version: "1",
            run_id: "r".into(),
            health,
            problems: problems.iter().map(|p| p.to_string()).collect(),
            contract: 2,
            machine: None,
            state: "on",
            switchable: false,
            network: Default::default(),
            services,
            update: None,
        }
    }

    fn kinds(lines: &[Line]) -> Vec<String> {
        lines
            .iter()
            .map(|l| match l {
                Line::Service(s) => format!("service {} {}", s.id, s.active),
                Line::ServiceGone(id) => format!("gone {id}"),
                Line::Machine { health, .. } => format!("machine {}", health.as_str()),
                Line::Summary { services, .. } => format!("summary {services}"),
            })
            .collect()
    }

    #[test]
    fn only_what_changed_is_written() {
        let mut log = ChangeLog::default();
        let t0 = Instant::now();
        let d = doc(
            vec![svc("a", "active"), svc("b", "active")],
            Health::Ok,
            &[],
        );
        assert_eq!(
            kinds(&log.observe(&d, t0)),
            [
                "service a active",
                "service b active",
                "machine ok",
                "summary 2"
            ]
        );
        assert!(
            log.observe(&d, t0 + Duration::from_secs(5)).is_empty(),
            "the same facts"
        );
        let d = doc(
            vec![svc("a", "active"), svc("b", "failed")],
            Health::Warn,
            &["b: b.service is failed"],
        );
        assert_eq!(
            kinds(&log.observe(&d, t0 + Duration::from_secs(10))),
            ["service b failed", "machine warn"]
        );
        let d = doc(
            vec![svc("a", "active")],
            Health::Warn,
            &["b: b.service is failed"],
        );
        assert_eq!(
            kinds(&log.observe(&d, t0 + Duration::from_secs(15))),
            ["gone b"]
        );
    }

    #[test]
    fn a_summary_every_ten_minutes_while_nothing_changes() {
        let mut log = ChangeLog::default();
        let t0 = Instant::now();
        let d = doc(vec![svc("a", "active")], Health::Ok, &[]);
        let _ = log.observe(&d, t0);
        assert!(log
            .observe(&d, t0 + SUMMARY_EVERY - Duration::from_secs(1))
            .is_empty());
        assert_eq!(kinds(&log.observe(&d, t0 + SUMMARY_EVERY)), ["summary 1"]);
        assert!(log
            .observe(&d, t0 + SUMMARY_EVERY + Duration::from_secs(1))
            .is_empty());
    }

    #[test]
    fn a_changed_problem_text_is_a_machine_change() {
        let mut log = ChangeLog::default();
        let t0 = Instant::now();
        let _ = log.observe(&doc(vec![], Health::Warn, &["x"]), t0);
        assert_eq!(
            kinds(&log.observe(&doc(vec![], Health::Warn, &["y"]), t0)),
            ["machine warn"]
        );
    }
}
