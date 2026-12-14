//! The HTTP API (axum): `GET /api/status`, `GET /api/machines`.

use crate::status;
use crate::Config;
use axum::extract::State;
use axum::http::StatusCode;
use axum::response::{IntoResponse, Response};
use axum::routing::get;
use axum::{Json, Router};
use serde_json::json;
use std::sync::Arc;

#[derive(Clone)]
pub struct AppState {
    pub cfg: Arc<Config>,
    pub run_id: Arc<str>,
}

pub fn router(state: AppState) -> Router {
    Router::new()
        .route("/api/status", get(get_status))
        .route("/api/machines", get(get_machines))
        .with_state(state)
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
            (StatusCode::SERVICE_UNAVAILABLE, Json(json!({ "error": e }))).into_response()
        }
    }
}
