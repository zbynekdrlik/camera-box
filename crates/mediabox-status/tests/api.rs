//! The agent end to end (issue 1602): the real binary on a free port, the real HTTP API, stub
//! `systemctl` / `mount` / `findmnt` / `sync` / `ip` / `getent` first on its PATH (see `common`).

mod common;

use common::{closed_port, status_server, FakeBox};
use serde_json::{json, Value};

const CAPTURE: &str = "capture.service";

/// A cambox-like manifest: capture (status: version + health), an intercom-like loopback service
/// (`healthy`), a relay with a `--version` command, an OBS-like user unit with a marker file, dsync (not
/// switchable) and the agent itself.
fn manifest(b: &FakeBox, root: &str, capture_status: &str, ic_status: &str) -> Value {
    let relay_v = b.version_cmd("relay", "bkshading-relay 0.9.1");
    let dsync_v = b.version_cmd("dsync", "dantesync 1.25.0");
    let marker = b.path().join("OBS_RELEASE.txt");
    std::fs::write(&marker, "tag=v0.4.82\ncommit=abc\n").unwrap();
    json!({
        "schema": 1,
        "generated_by": "test",
        "machine": "cam5",
        "venue": "snv",
        "lan_address": "10.77.9.65",
        "root": root,
        "services": [
            {"id": "capture", "app": "camera-box", "units": [CAPTURE], "user": null,
             "switchable": true, "status_url": "http://10.77.9.65:8896/video.json",
             "probe_url": capture_status, "version": {"from": "status"}},
            {"id": "intercom-cambox", "app": "intercom", "units": ["intercom-cambox.service"],
             "user": null, "switchable": true, "status_url": null, "probe_url": ic_status,
             "version": {"from": "status"}},
            {"id": "relay", "app": "bkshading-relay", "units": ["relay.service", "relay-mdns.service"],
             "user": null, "switchable": true, "status_url": null, "probe_url": null,
             "version": {"from": "command", "argv": [relay_v, "--version"]}},
            {"id": "obs", "app": "obs", "units": ["strih-obs.service"], "user": "operator",
             "switchable": true, "status_url": null, "probe_url": null,
             "version": {"from": "file", "path": marker.display().to_string(), "key": "tag"}},
            {"id": "dsync", "app": "dsync", "units": ["dsync.service"], "user": null,
             "switchable": false, "status_url": null, "probe_url": null,
             "version": {"from": "command", "argv": [dsync_v, "--version"]}},
            {"id": "mediabox-status", "app": "mediabox-status", "units": ["mediabox-status.service"],
             "user": null, "switchable": false, "status_url": "http://10.77.9.65:8893/api/status",
             "probe_url": "http://10.77.9.65:8893/api/status", "version": {"from": "self"}}
        ],
        "machines": [
            {"name": "cam5", "status_url": "http://10.77.9.65:8893/api/status"},
            {"name": "strih-snv", "status_url": "http://10.77.9.202:8893/api/status"}
        ]
    })
}

/// A healthy box: every switchable service on and running, obs on, the root as given.
fn healthy_box() -> FakeBox {
    let mut b = FakeBox::new();
    b.add_user("operator");
    for u in [
        CAPTURE,
        "intercom-cambox.service",
        "relay.service",
        "relay-mdns.service",
        "dsync.service",
        "mediabox-status.service",
    ] {
        b.unit("system", u, true, "active");
    }
    b.unit("user-operator", "strih-obs.service", true, "active");
    let cap = status_server(r#"{"schema":1,"version":"1.8.33","health":"ok","node":"cam5"}"#);
    let ic = status_server(r#"{"schema_version":1,"healthy":true,"version":"1.9.58"}"#);
    let m = manifest(
        &b,
        "rw",
        &format!("http://{cap}/video.json"),
        &format!("http://{ic}/api/status"),
    );
    b.write_manifest(&m);
    b.start();
    b
}

fn service<'a>(doc: &'a Value, id: &str) -> &'a Value {
    doc["machine"]["services"]
        .as_array()
        .unwrap()
        .iter()
        .find(|s| s["id"] == id)
        .unwrap_or_else(|| panic!("no {id} in {doc}"))
}

#[test]
fn status_names_the_machine_its_addresses_and_every_service() {
    let b = healthy_box();
    let (code, doc) = b.get("/api/status");
    assert_eq!(code, 200);
    assert_eq!(doc["schema"], 1);
    assert_eq!(doc["app"], "mediabox-status");
    assert_eq!(doc["version"], env!("CARGO_PKG_VERSION"));
    assert!(doc["run_id"].as_str().is_some_and(|r| !r.is_empty()));
    assert_eq!(doc["health"], "ok", "{doc}");
    assert_eq!(doc["problems"], json!([]));
    let m = &doc["machine"];
    assert_eq!(m["name"], "cam5");
    assert_eq!(m["venue"], "snv");
    assert_eq!(m["lan_address"], "10.77.9.65");
    let addrs: Vec<&str> = m["addresses"]
        .as_array()
        .unwrap()
        .iter()
        .map(|a| a["address"].as_str().unwrap())
        .collect();
    assert_eq!(addrs, ["10.77.9.65", "10.77.7.115"], "loopback left out");

    let cap = service(&doc, "capture");
    assert_eq!(cap["app"], "camera-box");
    assert_eq!(cap["state"], "on");
    assert_eq!(cap["active"], "active");
    assert_eq!(cap["health"], "ok");
    assert_eq!(cap["version"], "1.8.33");
    assert_eq!(cap["switchable"], true);
    assert_eq!(cap["status_url"], "http://10.77.9.65:8896/video.json");
    let ic = service(&doc, "intercom-cambox");
    assert_eq!(ic["health"], "ok", "healthy: true");
    assert_eq!(ic["version"], "1.9.58");
    assert_eq!(
        ic["status_url"],
        Value::Null,
        "a loopback status is not named"
    );
    let relay = service(&doc, "relay");
    assert_eq!(relay["version"], "0.9.1");
    assert_eq!(relay["units"].as_array().unwrap().len(), 2);
    let obs = service(&doc, "obs");
    assert_eq!(obs["version"], "v0.4.82");
    assert_eq!(obs["state"], "on");
    let dsync = service(&doc, "dsync");
    assert_eq!(dsync["version"], "1.25.0");
    assert_eq!(dsync["switchable"], false);
    let me = service(&doc, "mediabox-status");
    assert_eq!(me["version"], env!("CARGO_PKG_VERSION"));
    assert!(
        b.log()
            .iter()
            .any(|l| l.contains("--user -M operator@ show")),
        "{:?}",
        b.log()
    );
}

#[test]
fn an_unreadable_status_is_a_problem_never_a_crash() {
    let mut b = FakeBox::new();
    b.add_user("operator");
    for u in [CAPTURE, "intercom-cambox.service", "dsync.service"] {
        b.unit("system", u, true, "active");
    }
    let dead = format!("http://127.0.0.1:{}/video.json", closed_port());
    let ic = status_server("not json");
    b.write_manifest(&manifest(
        &b,
        "rw",
        &dead,
        &format!("http://{ic}/api/status"),
    ));
    b.start();
    let (code, doc) = b.get("/api/status");
    assert_eq!(code, 200);
    assert_eq!(doc["health"], "bad", "{doc}");
    let problems = doc["problems"].to_string();
    assert!(
        problems.contains(&format!("capture: its status {dead} is unreadable")),
        "{problems}"
    );
    assert!(
        problems.contains("intercom-cambox: its status"),
        "{problems}"
    );
    assert!(problems.contains("not JSON"), "{problems}");
    assert!(
        problems.contains("relay: relay.service is not installed"),
        "{problems}"
    );
    assert!(service(&doc, "capture")["status_error"].as_str().is_some());
    assert_eq!(service(&doc, "relay")["state"], "absent");
    assert_eq!(service(&doc, "obs")["state"], "absent");
    let (code, _) = b.get("/api/status");
    assert_eq!(code, 200, "still serving");
}

#[test]
fn without_a_manifest_the_box_is_bad_and_still_answers() {
    let mut b = FakeBox::new();
    b.start();
    let (code, doc) = b.get("/api/status");
    assert_eq!(code, 200);
    assert_eq!(doc["health"], "bad");
    assert!(doc["problems"][0]
        .as_str()
        .unwrap()
        .contains("cannot read the manifest"));
    let host = std::fs::read_to_string("/proc/sys/kernel/hostname").unwrap();
    assert_eq!(doc["machine"]["name"], host.trim(), "named by its hostname");
    assert_eq!(doc["machine"]["services"], json!([]));
    let (code, body) = b.get("/api/machines");
    assert_eq!(code, 503);
    assert!(body["error"]
        .as_str()
        .unwrap()
        .contains("cannot read the manifest"));
}

#[test]
fn machines_lists_the_venue() {
    let b = healthy_box();
    let (code, doc) = b.get("/api/machines");
    assert_eq!(code, 200);
    assert_eq!(doc["machine"], "cam5");
    assert_eq!(doc["venue"], "snv");
    assert_eq!(
        doc["machines"],
        json!([
            {"name": "cam5", "status_url": "http://10.77.9.65:8893/api/status"},
            {"name": "strih-snv", "status_url": "http://10.77.9.202:8893/api/status"}
        ])
    );
}
