//! Reading a service's OWN status (its health and, where it carries one, its version) over HTTP.
//!
//! Plain `http://` on the box (the LAN address or the loopback), one GET, a hard timeout and a size
//! cap. Any failure is an `Err` with the reason: an unreadable status is a problem the agent reports,
//! never a crash and never a guess.

use http_body_util::{BodyExt, Empty, Limited};
use hyper::body::Bytes;
use hyper::{Request, Uri};
use hyper_util::rt::TokioIo;
use serde::Serialize;
use serde_json::Value;
use std::time::Duration;

/// How long one status read may take, connect to last byte.
pub const PROBE_TIMEOUT: Duration = Duration::from_millis(1500);
/// A status document larger than this is refused.
const MAX_BODY: usize = 1 << 20;

/// A health as the rig-service contract spells it.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Serialize)]
#[serde(rename_all = "lowercase")]
pub enum Health {
    Ok,
    Warn,
    Bad,
}

impl Health {
    pub fn as_str(self) -> &'static str {
        match self {
            Health::Ok => "ok",
            Health::Warn => "warn",
            Health::Bad => "bad",
        }
    }
}

/// The service's own health: the contract's `health` (`ok|warn|bad`), else a `healthy` boolean
/// (the intercom cambox service's status), else none (the service does not judge itself).
pub fn health_of(v: &Value) -> Option<Health> {
    match v.get("health").and_then(Value::as_str) {
        Some("ok") => return Some(Health::Ok),
        Some("warn") => return Some(Health::Warn),
        Some("bad") => return Some(Health::Bad),
        _ => {}
    }
    v.get("healthy")
        .and_then(Value::as_bool)
        .map(|h| if h { Health::Ok } else { Health::Bad })
}

/// The `version` string of a status document (non-empty), else none.
pub fn version_of(v: &Value) -> Option<String> {
    v.get("version")
        .and_then(Value::as_str)
        .map(str::trim)
        .filter(|s| !s.is_empty())
        .map(str::to_string)
}

/// GET URL and parse its JSON body, within TIMEOUT.
pub async fn get_json(url: &str, timeout: Duration) -> Result<Value, String> {
    match tokio::time::timeout(timeout, get_json_inner(url)).await {
        Ok(r) => r,
        Err(_) => Err(format!("no answer within {} ms", timeout.as_millis())),
    }
}

async fn get_json_inner(url: &str) -> Result<Value, String> {
    let uri: Uri = url.parse().map_err(|e| format!("bad URL {url}: {e}"))?;
    if uri.scheme_str() != Some("http") {
        return Err(format!("{url}: only http:// is read"));
    }
    let host = uri.host().ok_or_else(|| format!("{url}: no host"))?;
    let port = uri.port_u16().unwrap_or(80);
    let stream = tokio::net::TcpStream::connect((host, port))
        .await
        .map_err(|e| format!("connect {host}:{port}: {e}"))?;
    let (mut sender, conn) = hyper::client::conn::http1::handshake(TokioIo::new(stream))
        .await
        .map_err(|e| format!("http handshake: {e}"))?;
    let conn_task = tokio::spawn(async move {
        if let Err(e) = conn.await {
            tracing::debug!(error = %e, "status connection ended with an error");
        }
    });
    let path = uri.path_and_query().map_or("/", |p| p.as_str());
    let req = Request::get(path)
        .header(hyper::header::HOST, format!("{host}:{port}"))
        .header(hyper::header::ACCEPT, "application/json")
        .header(hyper::header::CONNECTION, "close")
        .body(Empty::<Bytes>::new())
        .map_err(|e| format!("request: {e}"))?;
    let result = async {
        let resp = sender
            .send_request(req)
            .await
            .map_err(|e| format!("request: {e}"))?;
        let status = resp.status();
        let body = Limited::new(resp.into_body(), MAX_BODY)
            .collect()
            .await
            .map_err(|e| format!("body: {e}"))?
            .to_bytes();
        if !status.is_success() {
            return Err(format!("HTTP {status}"));
        }
        serde_json::from_slice::<Value>(&body).map_err(|e| format!("not JSON: {e}"))
    }
    .await;
    conn_task.abort();
    result
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn the_services_own_health() {
        assert_eq!(health_of(&json!({"health": "ok"})), Some(Health::Ok));
        assert_eq!(health_of(&json!({"health": "warn"})), Some(Health::Warn));
        assert_eq!(health_of(&json!({"health": "bad"})), Some(Health::Bad));
        assert_eq!(health_of(&json!({"healthy": true})), Some(Health::Ok));
        assert_eq!(health_of(&json!({"healthy": false})), Some(Health::Bad));
        assert_eq!(
            health_of(&json!({"health": "bad", "healthy": true})),
            Some(Health::Bad)
        );
        assert_eq!(health_of(&json!({"health": "great"})), None);
        assert_eq!(health_of(&json!({"schema": 1})), None);
        assert!(Health::Bad > Health::Warn && Health::Warn > Health::Ok);
        assert_eq!(Health::Warn.as_str(), "warn");
    }

    #[test]
    fn the_status_version() {
        assert_eq!(
            version_of(&json!({"version": "1.8.33"})).as_deref(),
            Some("1.8.33")
        );
        assert_eq!(version_of(&json!({"version": "  "})), None);
        assert_eq!(version_of(&json!({"version": 3})), None);
        assert_eq!(version_of(&json!({})), None);
    }

    #[tokio::test]
    async fn an_unreachable_or_wrong_url_is_an_error() {
        // Bind then drop: the port is (almost certainly) closed.
        let port = std::net::TcpListener::bind("127.0.0.1:0")
            .unwrap()
            .local_addr()
            .unwrap()
            .port();
        let e = get_json(&format!("http://127.0.0.1:{port}/x"), PROBE_TIMEOUT)
            .await
            .unwrap_err();
        assert!(e.contains("connect"), "{e}");
        let e = get_json("https://127.0.0.1/x", PROBE_TIMEOUT)
            .await
            .unwrap_err();
        assert!(e.contains("only http"), "{e}");
    }
}
