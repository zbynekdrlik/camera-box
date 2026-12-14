//! The HTTP API (axum): `GET /api/status`, `GET /api/machines`, `PUT /api/services/{id}`.

use crate::status::{self, ServiceStatus};
use crate::switch::{self, Refusal};
use crate::systemd::UnitState;
use crate::Config;
use axum::body::Bytes;
use axum::extract::{ConnectInfo, Path, State};
use axum::http::{HeaderMap, StatusCode};
use axum::response::{IntoResponse, Response};
use axum::routing::{get, put};
use axum::{Json, Router};
use serde_json::json;
use std::net::SocketAddr;
use std::sync::Arc;
use tokio::sync::Mutex;

#[derive(Clone)]
pub struct AppState {
    pub cfg: Arc<Config>,
    /// One change at a time on this box; a second one is refused (409), never queued.
    pub change: Arc<Mutex<()>>,
    pub run_id: Arc<str>,
}

pub fn router(state: AppState) -> Router {
    Router::new()
        .route("/api/status", get(get_status))
        .route("/api/machines", get(get_machines))
        .route("/api/services/{id}", put(put_service))
        .with_state(state)
}

fn refusal(r: Refusal) -> Response {
    (r.status, Json(json!({ "error": r.error }))).into_response()
}

async fn get_status(State(st): State<AppState>) -> Response {
    let doc = status::machine_status(&st.cfg, &st.run_id).await;
    tracing::debug!(
        health = doc.health.as_str(),
        problems = doc.problems.len(),
        "GET /api/status"
    );
    Json(doc).into_response()
}

async fn get_machines(State(st): State<AppState>) -> Response {
    match crate::manifest::load(&st.cfg.manifest_path) {
        Ok(m) => Json(json!({
            "schema": status::STATUS_SCHEMA,
            "machine": m.machine,
            "venue": m.venue,
            "machines": m.machines,
        }))
        .into_response(),
        Err(e) => {
            tracing::error!(error = %e, "GET /api/machines: no manifest");
            refusal(Refusal {
                status: StatusCode::SERVICE_UNAVAILABLE,
                error: e,
            })
        }
    }
}

fn state_of(services: &[ServiceStatus], id: &str) -> &'static str {
    services
        .iter()
        .find(|s| s.id == id)
        .map_or("unknown", |s| s.state.as_str())
}

async fn put_service(
    State(st): State<AppState>,
    ConnectInfo(caller): ConnectInfo<SocketAddr>,
    Path(id): Path<String>,
    headers: HeaderMap,
    body: Bytes,
) -> Response {
    let auth = headers
        .get(axum::http::header::AUTHORIZATION)
        .and_then(|v| v.to_str().ok());
    let token = crate::token::load(&st.cfg.token_path);
    if let Err(r) = switch::authorize(auth, token.as_deref().map_err(String::as_str)) {
        tracing::warn!(%caller, service = %id, status = r.status.as_u16(), reason = %r.error, "switch refused");
        return refusal(r);
    }
    let manifest = match crate::manifest::load(&st.cfg.manifest_path) {
        Ok(m) => m,
        Err(e) => {
            tracing::error!(%caller, service = %id, error = %e, "switch refused: no manifest");
            return refusal(Refusal {
                status: StatusCode::SERVICE_UNAVAILABLE,
                error: e,
            });
        }
    };
    let (svc, want) = match switch::decide(&manifest, &id, &body) {
        Ok((svc, want)) => (svc.clone(), want),
        Err(r) => {
            tracing::warn!(%caller, service = %id, status = r.status.as_u16(), reason = %r.error, "switch refused");
            return refusal(r);
        }
    };
    let Ok(guard) = st.change.clone().try_lock_owned() else {
        let r = Refusal {
            status: StatusCode::CONFLICT,
            error: format!(
                "another change is still running on {}; try again when it has finished (never queued)",
                manifest.machine
            ),
        };
        tracing::warn!(%caller, service = %id, asked = want.as_str(), "switch refused: another change runs");
        return refusal(r);
    };
    // The change runs in its own task that owns the lock: hyper drops this handler when the caller
    // hangs up, and a switch cancelled between the rw remount and the verified close would leave a
    // read-only box writable. The task always finishes (window closed, read back, logged).
    let dirs = switch::MaskDirs {
        system: st.cfg.system_control_dir.clone(),
    };
    let task = tokio::spawn(async move {
        let _guard = guard;
        run_switch(caller, manifest, svc, want, dirs).await
    });
    match task.await {
        Ok((code, doc)) => (code, Json(doc)).into_response(),
        Err(e) => {
            tracing::error!(%caller, service = %id, error = %e, "switch task failed");
            refusal(Refusal {
                status: StatusCode::INTERNAL_SERVER_ERROR,
                error: format!(
                    "the switch task failed: {e}; read GET /api/status for the box's state"
                ),
            })
        }
    }
}

/// The change itself (read before, apply unless settled, read back, ONE log line), run to the end.
async fn run_switch(
    caller: SocketAddr,
    manifest: crate::manifest::Manifest,
    svc: crate::manifest::ServiceDef,
    want: switch::Want,
    dirs: switch::MaskDirs,
) -> (StatusCode, serde_json::Value) {
    let id = svc.id.clone();
    let before_facts = status::gather_service(svc.clone()).await;
    let (before_status, _) = status::assemble_service(&before_facts);
    let before = before_status.state.as_str();
    let units: Vec<(UnitState, String)> = before_status
        .units
        .iter()
        .map(|u| (u.state, u.active.clone()))
        .collect();
    let settled = switch::settled(&units, want);
    if !settled && manifest.root == crate::manifest::RootDecl::Ro {
        if let crate::rootfs::RootMode::Rw = crate::rootfs::read_root_mode().await {
            let error = format!(
                "the root of {} reads rw although it runs read-only: another rw window is open (a \
                 deploy?) or the root is stuck writable; nothing was changed, try again once it reads ro",
                manifest.machine
            );
            tracing::warn!(%caller, service = %id, asked = want.as_str(), reason = %error, "switch refused");
            return (StatusCode::CONFLICT, json!({ "error": error }));
        }
    }
    let applied = if settled {
        None
    } else {
        Some(switch::apply(&svc, want, &dirs).await)
    };
    let (services, _) = status::services_status(&manifest.services).await;
    let after = state_of(&services, &id);
    let changed = applied.is_some();
    let window = applied.as_ref().is_some_and(|a| a.window);
    let error = match applied.and_then(|a| a.error) {
        Some(e) => Some(e),
        None if after != want.as_str() => Some(format!(
            "every step returned ok, yet {id} reads {after}, not {}",
            want.as_str()
        )),
        None => None,
    };
    match &error {
        None => tracing::info!(
            %caller, service = %id, before = %before, asked = %want.as_str(), after = %after, changed, window,
            result = %"ok", "service switch"
        ),
        Some(e) => tracing::error!(
            %caller, service = %id, before = %before, asked = %want.as_str(), after = %after, changed, window,
            result = %"failed", error = %e, "service switch"
        ),
    }
    let mut doc = json!({
        "service": id,
        "asked": want.as_str(),
        "before": before,
        "after": after,
        "changed": changed,
        "window": window,
        "services": services,
    });
    match error {
        None => (StatusCode::ACCEPTED, doc),
        Some(e) => {
            doc["error"] = json!(e);
            (StatusCode::INTERNAL_SERVER_ERROR, doc)
        }
    }
}
