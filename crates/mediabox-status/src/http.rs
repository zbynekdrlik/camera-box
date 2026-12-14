//! The HTTP API (axum) of the machine service, dcontroller's rig-service contract v2:
//!
//! - `GET /api/status`: section 1 + 2 + 3 + 4 (`crate::status`);
//! - `GET /api/machines`: `[{name, status_url}]`, the venue's machines from the manifest (section 4);
//! - `PUT /api/state`: always 400: this service is `switchable: false` (section 3); each service owns
//!   its own on/off;
//! - `GET /api/config` (with an `ETag`), `PUT /api/config` (`If-Match`; 412 stale, 400 refused),
//!   `GET /api/schema`, `GET /api/sources`: section 1's floor. The machine service has no setting, so its
//!   config is the empty object, its schema allows nothing and it has no picker list.

use crate::status;
use crate::Config;
use axum::body::Bytes;
use axum::extract::{ConnectInfo, State};
use axum::http::{header, HeaderMap, StatusCode};
use axum::response::{IntoResponse, Response};
use axum::routing::{get, put};
use axum::{Json, Router};
use serde_json::{json, Value};
use std::net::SocketAddr;
use std::sync::Arc;

/// How long a status document is served again before the next gather.
pub const CACHE_TTL: std::time::Duration = std::time::Duration::from_millis(1500);

/// The ETag of the one config the machine service has (`{}`).
pub const CONFIG_ETAG: &str = "\"machine-config-empty\"";

#[derive(Clone)]
pub struct AppState {
    pub cfg: Arc<Config>,
    pub run_id: Arc<str>,
    /// The last status document and when it was read. Its lock is held across a gather, so parallel
    /// readers share ONE in-flight gather and then its document, for [`CACHE_TTL`].
    pub cache: Arc<tokio::sync::Mutex<Option<(std::time::Instant, status::StatusDoc)>>>,
}

impl AppState {
    pub fn new(cfg: Config, run_id: Arc<str>) -> Self {
        AppState {
            cfg: Arc::new(cfg),
            run_id,
            cache: Arc::new(tokio::sync::Mutex::new(None)),
        }
    }
}

pub fn router(state: AppState) -> Router {
    Router::new()
        .route("/api/status", get(get_status))
        .route("/api/machines", get(get_machines))
        .route("/api/state", put(put_state))
        .route("/api/config", get(get_config).put(put_config))
        .route("/api/schema", get(get_schema))
        .route("/api/sources", get(get_sources))
        .with_state(state)
}

fn error(code: StatusCode, text: impl Into<String>) -> Response {
    (code, Json(json!({ "error": text.into() }))).into_response()
}

async fn get_status(State(st): State<AppState>) -> Response {
    let mut slot = st.cache.lock().await;
    if let Some((at, doc)) = slot.as_ref() {
        if at.elapsed() < CACHE_TTL {
            return Json(doc.clone()).into_response();
        }
    }
    let doc = status::machine_status(&st.cfg, &st.run_id).await;
    *slot = Some((std::time::Instant::now(), doc.clone()));
    tracing::debug!(
        health = doc.health.as_str(),
        problems = doc.problems.len(),
        "GET /api/status"
    );
    Json(doc).into_response()
}

async fn get_machines(State(st): State<AppState>) -> Response {
    match crate::manifest::load(&st.cfg.manifest_path) {
        Ok(m) => Json(m.machines).into_response(),
        Err(e) => {
            tracing::error!(error = %e, "GET /api/machines: no manifest");
            error(StatusCode::SERVICE_UNAVAILABLE, e)
        }
    }
}

async fn put_state(ConnectInfo(caller): ConnectInfo<SocketAddr>, body: Bytes) -> Response {
    tracing::warn!(%caller, body_len = body.len(), "PUT /api/state refused: the machine service is not switchable");
    error(
        StatusCode::BAD_REQUEST,
        "the machine service is not switchable (switchable: false): it lists this machine's \
         services; switch a service through its own PUT /api/state",
    )
}

fn with_etag(body: Value) -> Response {
    ([(header::ETAG, CONFIG_ETAG)], Json(body)).into_response()
}

async fn get_config() -> Response {
    with_etag(json!({}))
}

/// Pure: `PUT /api/config` of a service whose config is the empty object. `Ok` = the applied config.
pub fn decide_config(if_match: Option<&str>, body: &[u8]) -> Result<Value, (StatusCode, String)> {
    // `*` = any current representation (RFC 9110), and the empty config always exists.
    if !matches!(if_match.map(str::trim), Some(CONFIG_ETAG) | Some("*")) {
        return Err((
            StatusCode::PRECONDITION_FAILED,
            format!(
                "If-Match {} is not the config's ETag {CONFIG_ETAG}: read GET /api/config first",
                if_match.unwrap_or("(none)")
            ),
        ));
    }
    let v: Value = serde_json::from_slice(body).map_err(|e| {
        (
            StatusCode::BAD_REQUEST,
            format!("the config must be a JSON object: {e}"),
        )
    })?;
    let Some(obj) = v.as_object() else {
        return Err((
            StatusCode::BAD_REQUEST,
            "the config must be a JSON object".to_string(),
        ));
    };
    if let Some(field) = obj.keys().next() {
        return Err((
            StatusCode::BAD_REQUEST,
            format!("{field} is not a setting: the machine service has none"),
        ));
    }
    Ok(json!({}))
}

async fn put_config(
    ConnectInfo(caller): ConnectInfo<SocketAddr>,
    headers: HeaderMap,
    body: Bytes,
) -> Response {
    let if_match = headers.get(header::IF_MATCH).and_then(|v| v.to_str().ok());
    match decide_config(if_match, &body) {
        Ok(applied) => {
            tracing::info!(%caller, "PUT /api/config applied (the empty config: nothing changed)");
            with_etag(applied)
        }
        Err((code, text)) => {
            tracing::warn!(%caller, status = code.as_u16(), reason = %text, "PUT /api/config refused");
            error(code, text)
        }
    }
}

async fn get_schema() -> Response {
    Json(json!({
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "title": "machine",
        "description": "The machine service has no setting.",
        "type": "object",
        "properties": {},
        "additionalProperties": false
    }))
    .into_response()
}

async fn get_sources() -> Response {
    Json(json!({ "errors": [] })).into_response()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_empty_config_is_the_only_one() {
        assert_eq!(decide_config(Some(CONFIG_ETAG), b"{}"), Ok(json!({})));
        // RFC 9110: `If-Match: *` holds whenever the resource has a current representation, and the
        // empty config always exists.
        assert_eq!(decide_config(Some("*"), b"{}"), Ok(json!({})));
        let (c, _) = decide_config(Some("*"), b"{\"x\":1}").unwrap_err();
        assert_eq!(c.as_u16(), 400, "a match still checks the body");
        assert_eq!(
            decide_config(Some(&format!(" {CONFIG_ETAG} ")), b" {} "),
            Ok(json!({}))
        );
        for (if_match, body, code, needle) in [
            (None, &b"{}"[..], 412, "(none)"),
            (Some("\"stale\""), b"{}", 412, "\"stale\""),
            (Some(CONFIG_ETAG), b"{\"x\":1}", 400, "x is not a setting"),
            (Some(CONFIG_ETAG), b"[]", 400, "must be a JSON object"),
            (Some(CONFIG_ETAG), b"nope", 400, "must be a JSON object"),
        ] {
            let (c, text) = decide_config(if_match, body).unwrap_err();
            assert_eq!(c.as_u16(), code, "{if_match:?} {body:?}");
            assert!(text.contains(needle), "{text}");
        }
    }
}
