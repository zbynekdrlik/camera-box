//! The agent end to end (issue 1602): the real binary on a free port, the real HTTP API, stub
//! `systemctl` / `mount` / `findmnt` / `sync` / `ip` / `getent` first on its PATH (see `common`).

mod common;

use common::{closed_port, status_server, FakeBox, TOKEN};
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
fn healthy_box(root: &str) -> FakeBox {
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
        root,
        &format!("http://{cap}/video.json"),
        &format!("http://{ic}/api/status"),
    );
    b.write_manifest(&m);
    b.set_root(root);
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

fn ids_states(services: &Value) -> Vec<(String, String)> {
    services
        .as_array()
        .unwrap()
        .iter()
        .map(|s| {
            (
                s["id"].as_str().unwrap().to_string(),
                s["state"].as_str().unwrap().to_string(),
            )
        })
        .collect()
}

#[test]
fn status_names_the_machine_its_addresses_and_every_service() {
    let b = healthy_box("rw");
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
fn a_switched_off_service_is_listed_off() {
    let b = healthy_box("rw");
    let (code, _) = b.put("/api/services/capture", Some(TOKEN), r#"{"state":"off"}"#);
    assert_eq!(code, 202);
    let (_, doc) = b.get("/api/status");
    let cap = service(&doc, "capture");
    assert_eq!(cap["state"], "off");
    assert_eq!(cap["active"], "inactive");
    assert_eq!(cap["health"], Value::Null, "not read while off");
    assert_eq!(doc["health"], "ok", "off is no problem: {doc}");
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
fn a_missing_token_file_is_a_warning() {
    let b = healthy_box("rw");
    std::fs::remove_file(b.path().join("switch-token")).unwrap();
    let (_, doc) = b.get("/api/status");
    assert_eq!(doc["health"], "warn");
    assert!(doc["problems"][0]
        .as_str()
        .unwrap()
        .contains("switching is not set up"));
}

#[test]
fn machines_lists_the_venue() {
    let b = healthy_box("rw");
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

#[test]
fn off_on_a_writable_root_stops_disables_masks_and_reads_back() {
    let b = healthy_box("rw");
    b.clear_log();
    let (code, doc) = b.put("/api/services/capture", Some(TOKEN), r#"{"state":"off"}"#);
    assert_eq!(code, 202, "{doc}");
    assert_eq!(doc["service"], "capture");
    assert_eq!(doc["before"], "on");
    assert_eq!(doc["asked"], "off");
    assert_eq!(doc["after"], "off");
    assert_eq!(doc["changed"], true);
    assert_eq!(doc["window"], false);
    let states = ids_states(&doc["services"]);
    assert!(
        states.contains(&("capture".into(), "off".into())),
        "{states:?}"
    );
    assert!(
        states.contains(&("dsync".into(), "on".into())),
        "{states:?}"
    );
    assert_eq!(
        b.changes(),
        [
            "systemctl stop capture.service root=rw",
            "systemctl disable --no-reload capture.service root=rw",
            "systemctl daemon-reload root=rw",
        ]
    );
    let link = b.control_dir().join(CAPTURE);
    assert_eq!(
        std::fs::read_link(&link).unwrap(),
        std::path::Path::new("/dev/null")
    );
    assert_eq!(b.unit_json("system", CAPTURE)["active"], "inactive");
    let log = b.agent_log();
    let line = log
        .lines()
        .find(|l| l.contains("service switch"))
        .unwrap_or_else(|| panic!("no change line in {log}"));
    for part in [
        "caller=127.0.0.1:",
        "service=capture",
        "before=on",
        "asked=off",
        "after=off",
        "result=ok",
    ] {
        assert!(line.contains(part), "{part} in {line}");
    }
    assert!(!log.contains(TOKEN), "the token is never logged");
}

#[test]
fn on_on_a_writable_root_unmasks_enables_and_starts() {
    let mut b = FakeBox::new();
    b.add_user("operator");
    b.unit("system", CAPTURE, false, "inactive");
    b.masked(&b.control_dir(), "system", CAPTURE);
    let cap = status_server(r#"{"version":"1.8.33","health":"ok"}"#);
    b.write_manifest(&manifest(
        &b,
        "rw",
        &format!("http://{cap}/v"),
        &format!("http://{cap}/i"),
    ));
    b.start();
    let (_, before) = b.get("/api/status");
    assert_eq!(service(&before, "capture")["state"], "off");
    b.clear_log();
    let (code, doc) = b.put("/api/services/capture", Some(TOKEN), r#"{"state":"on"}"#);
    assert_eq!(code, 202, "{doc}");
    assert_eq!(
        (doc["before"].as_str(), doc["after"].as_str()),
        (Some("off"), Some("on"))
    );
    assert_eq!(
        b.changes(),
        [
            "systemctl unmask --no-reload capture.service root=rw",
            "systemctl enable --no-reload capture.service root=rw",
            "systemctl daemon-reload root=rw",
            "systemctl start capture.service root=rw",
        ]
    );
    assert!(
        std::fs::symlink_metadata(b.control_dir().join(CAPTURE)).is_err(),
        "mask removed"
    );
    assert_eq!(b.unit_json("system", CAPTURE)["active"], "active");
    let (_, after) = b.get("/api/status");
    assert_eq!(service(&after, "capture")["version"], "1.8.33");
}

#[test]
fn off_on_a_read_only_root_changes_only_inside_the_verified_window() {
    let b = healthy_box("ro");
    b.clear_log();
    let (code, doc) = b.put("/api/services/capture", Some(TOKEN), r#"{"state":"off"}"#);
    assert_eq!(code, 202, "{doc}");
    assert_eq!(doc["window"], true);
    assert_eq!(doc["after"], "off");
    assert_eq!(
        b.changes(),
        [
            "systemctl stop capture.service root=ro",
            "mount -o remount,rw / root=ro",
            "systemctl disable --no-reload capture.service root=rw",
            "sync -f / root=rw",
            "mount -o remount,ro / root=rw",
            "systemctl daemon-reload root=ro",
        ]
    );
    let log = b.log();
    let close = log
        .iter()
        .position(|l| l.starts_with("mount -o remount,ro"))
        .unwrap();
    assert!(
        log[close + 1..]
            .iter()
            .any(|l| l.starts_with("findmnt -no OPTIONS / root=ro")),
        "the close is verified by reading the mode back: {log:?}"
    );
    assert_eq!(b.root(), "ro");
    assert!(
        b.control_dir().join(CAPTURE).symlink_metadata().is_ok(),
        "mask written in the window"
    );
}

#[test]
fn on_on_a_read_only_root_starts_only_after_the_verified_close() {
    let mut b = FakeBox::new();
    b.add_user("operator");
    b.unit("system", CAPTURE, false, "inactive");
    b.masked(&b.control_dir(), "system", CAPTURE);
    b.write_manifest(&manifest(
        &b,
        "ro",
        "http://127.0.0.1:1/v",
        "http://127.0.0.1:1/i",
    ));
    b.set_root("ro");
    b.start();
    let (code, doc) = b.put("/api/services/capture", Some(TOKEN), r#"{"state":"on"}"#);
    assert_eq!(code, 202, "{doc}");
    assert_eq!(doc["window"], true);
    assert_eq!(
        b.changes(),
        [
            "mount -o remount,rw / root=ro",
            "systemctl unmask --no-reload capture.service root=rw",
            "systemctl enable --no-reload capture.service root=rw",
            "sync -f / root=rw",
            "mount -o remount,ro / root=rw",
            "systemctl daemon-reload root=ro",
            "systemctl start capture.service root=ro",
        ]
    );
    assert!(
        !b.log()
            .iter()
            .any(|l| l.starts_with("systemctl start") && l.ends_with("root=rw")),
        "nothing starts on a writable root"
    );
    assert_eq!(b.root(), "ro");
}

#[test]
fn a_failed_close_is_loud_and_starts_nothing() {
    for knob in ["ro_busy", "ro_lies"] {
        let mut b = FakeBox::new();
        b.add_user("operator");
        b.unit("system", CAPTURE, false, "inactive");
        b.masked(&b.control_dir(), "system", CAPTURE);
        b.write_manifest(&manifest(
            &b,
            "ro",
            "http://127.0.0.1:1/v",
            "http://127.0.0.1:1/i",
        ));
        b.set_root("ro");
        b.knob(knob, "1");
        b.start();
        let (code, doc) = b.put("/api/services/capture", Some(TOKEN), r#"{"state":"on"}"#);
        assert_eq!(code, 500, "{knob}: {doc}");
        let err = doc["error"].as_str().unwrap();
        assert!(
            err.contains("the root is NOT read-only after the rw window"),
            "{knob}: {err}"
        );
        assert!(err.contains("findmnt reads rw"), "{knob}: {err}");
        assert!(err.contains("nothing was started"), "{knob}: {err}");
        if knob == "ro_busy" {
            assert!(err.contains("mount point is busy"), "{err}");
        }
        assert!(
            !b.log().iter().any(|l| l.starts_with("systemctl start")),
            "{knob}: {:?}",
            b.log()
        );
        assert!(
            b.agent_log().contains("the root is NOT read-only"),
            "{knob}: logged"
        );
        assert!(doc["services"].is_array(), "the state is still read back");
    }
}

#[test]
fn a_refused_rw_remount_changes_nothing() {
    let mut b = FakeBox::new();
    b.add_user("operator");
    b.unit("system", CAPTURE, false, "inactive");
    b.masked(&b.control_dir(), "system", CAPTURE);
    b.write_manifest(&manifest(
        &b,
        "ro",
        "http://127.0.0.1:1/v",
        "http://127.0.0.1:1/i",
    ));
    b.set_root("ro");
    b.knob("rw_refuse", "1");
    b.start();
    b.clear_log();
    let (code, doc) = b.put("/api/services/capture", Some(TOKEN), r#"{"state":"on"}"#);
    assert_eq!(code, 500, "{doc}");
    assert!(
        doc["error"]
            .as_str()
            .unwrap()
            .contains("refused the rw remount"),
        "{doc}"
    );
    assert_eq!(b.changes(), ["mount -o remount,rw / root=ro"]);
    assert_eq!(doc["after"], "off");
}

#[test]
fn a_failed_step_inside_the_window_still_closes_it() {
    let b = healthy_box("ro");
    b.knob("fail-disable", "1");
    let (code, doc) = b.put("/api/services/capture", Some(TOKEN), r#"{"state":"off"}"#);
    assert_eq!(code, 500, "{doc}");
    assert!(
        doc["error"].as_str().unwrap().contains("injected failure"),
        "{doc}"
    );
    assert_eq!(b.root(), "ro", "the window was closed");
    assert!(b.log().iter().any(|l| l.starts_with("mount -o remount,ro")));
}

#[test]
fn an_unreadable_root_mode_changes_nothing() {
    // findmnt failing silently, and findmnt printing "ro" but exiting 1: neither is trusted.
    for knob in ["findmnt_fail", "findmnt_rc"] {
        let b = healthy_box("ro");
        b.knob(knob, "1");
        b.clear_log();
        let (code, doc) = b.put("/api/services/capture", Some(TOKEN), r#"{"state":"off"}"#);
        assert_eq!(code, 500, "{knob}: {doc}");
        assert!(
            doc["error"]
                .as_str()
                .unwrap()
                .contains("mount mode is unreadable"),
            "{knob}: {doc}"
        );
        assert_eq!(b.changes(), Vec::<String>::new(), "{knob}");
    }
}

#[test]
fn a_service_already_where_asked_opens_no_window() {
    let mut b = FakeBox::new();
    b.add_user("operator");
    b.unit("system", CAPTURE, false, "inactive");
    b.masked(&b.control_dir(), "system", CAPTURE);
    b.write_manifest(&manifest(
        &b,
        "ro",
        "http://127.0.0.1:1/v",
        "http://127.0.0.1:1/i",
    ));
    b.set_root("ro");
    b.start();
    b.clear_log();
    let (code, doc) = b.put("/api/services/capture", Some(TOKEN), r#"{"state":"off"}"#);
    assert_eq!(code, 202, "{doc}");
    assert_eq!(doc["changed"], false);
    assert_eq!(doc["window"], false);
    assert_eq!(b.changes(), Vec::<String>::new());
}

#[test]
fn a_user_unit_is_switched_in_its_users_manager() {
    let b = healthy_box("rw");
    b.clear_log();
    let (code, doc) = b.put("/api/services/obs", Some(TOKEN), r#"{"state":"off"}"#);
    assert_eq!(code, 202, "{doc}");
    assert_eq!(
        b.changes(),
        [
            "systemctl --user -M operator@ stop strih-obs.service root=rw",
            "systemctl --user -M operator@ disable --no-reload strih-obs.service root=rw",
            "systemctl --user -M operator@ daemon-reload root=rw",
        ]
    );
    let link = b.user_control_dir("operator").join("strih-obs.service");
    assert_eq!(
        std::fs::read_link(&link).unwrap(),
        std::path::Path::new("/dev/null")
    );
    let (code, doc) = b.put("/api/services/obs", Some(TOKEN), r#"{"state":"on"}"#);
    assert_eq!(code, 202, "{doc}");
    assert!(link.symlink_metadata().is_err());
    assert_eq!(
        b.unit_json("user-operator", "strih-obs.service")["active"],
        "active"
    );
}

#[test]
fn a_multi_unit_service_switches_every_unit() {
    let b = healthy_box("rw");
    b.clear_log();
    let (code, doc) = b.put("/api/services/relay", Some(TOKEN), r#"{"state":"off"}"#);
    assert_eq!(code, 202, "{doc}");
    assert_eq!(
        b.changes(),
        [
            "systemctl stop relay-mdns.service root=rw",
            "systemctl stop relay.service root=rw",
            "systemctl disable --no-reload relay.service root=rw",
            "systemctl disable --no-reload relay-mdns.service root=rw",
            "systemctl daemon-reload root=rw",
        ]
    );
    for u in ["relay.service", "relay-mdns.service"] {
        assert!(b.control_dir().join(u).symlink_metadata().is_ok(), "{u}");
    }
}

#[test]
fn the_refusals() {
    let b = healthy_box("rw");
    let off = r#"{"state":"off"}"#;
    let cases: [(&str, Option<&str>, &str, u16, &str); 6] = [
        ("capture", None, off, 401, "needs the rig's bearer token"),
        (
            "capture",
            Some("wrong-token-0123456789"),
            off,
            401,
            "not this rig's",
        ),
        (
            "nope",
            Some(TOKEN),
            off,
            404,
            "cam5 has no service \"nope\"",
        ),
        ("dsync", Some(TOKEN), off, 422, "dsync is not switchable"),
        (
            "mediabox-status",
            Some(TOKEN),
            off,
            422,
            "is not switchable",
        ),
        (
            "capture",
            Some(TOKEN),
            r#"{"state":"pause"}"#,
            400,
            "neither",
        ),
    ];
    b.clear_log();
    for (id, token, body, want, needle) in cases {
        let (code, doc) = b.put(&format!("/api/services/{id}"), token, body);
        assert_eq!(code, want, "{id}: {doc}");
        let err = doc["error"]
            .as_str()
            .unwrap_or_else(|| panic!("{id}: {doc}"));
        assert!(err.contains(needle), "{id}: {err}");
        assert_eq!(doc.as_object().unwrap().len(), 1, "only the error: {doc}");
    }
    assert_eq!(
        b.changes(),
        Vec::<String>::new(),
        "a refusal changes nothing"
    );
    let (code, _) = b.put("/api/services/capture", Some(TOKEN), "not json");
    assert_eq!(code, 400);
    assert!(b.agent_log().contains("switch refused"));
}

#[test]
fn an_exposed_token_file_refuses_every_switch() {
    use std::os::unix::fs::PermissionsExt;
    let b = healthy_box("rw");
    std::fs::set_permissions(
        b.path().join("switch-token"),
        std::fs::Permissions::from_mode(0o644),
    )
    .unwrap();
    let (code, doc) = b.put("/api/services/capture", Some(TOKEN), r#"{"state":"off"}"#);
    assert_eq!(code, 503, "{doc}");
    assert!(doc["error"].as_str().unwrap().contains("mode 644"), "{doc}");
}

#[test]
fn a_second_change_while_one_runs_is_refused_not_queued() {
    let b = healthy_box("rw");
    b.knob("stop_sleep", "2");
    b.clear_log();
    let addr = b.addr.unwrap();
    let first = std::thread::spawn(move || {
        common::http(
            addr,
            "PUT",
            "/api/services/capture",
            &[&format!("Authorization: Bearer {TOKEN}")],
            r#"{"state":"off"}"#,
        )
    });
    b.wait_log("systemctl stop capture.service");
    let (code, doc) = b.put("/api/services/relay", Some(TOKEN), r#"{"state":"off"}"#);
    assert_eq!(code, 409, "{doc}");
    assert!(doc["error"]
        .as_str()
        .unwrap()
        .contains("another change is still running on cam5"));
    let (code, _) = first.join().unwrap();
    assert_eq!(code, 202);
    assert!(
        !b.changes().iter().any(|l| l.contains("relay")),
        "the second one never ran: {:?}",
        b.changes()
    );
    let (code, _) = b.put("/api/services/relay", Some(TOKEN), r#"{"state":"off"}"#);
    assert_eq!(code, 202, "free again afterwards");
}

#[test]
fn a_change_that_does_not_read_back_is_an_error() {
    let mut b = FakeBox::new();
    b.add_user("operator");
    b.unit("system", CAPTURE, false, "inactive");
    b.write_manifest(&manifest(
        &b,
        "rw",
        "http://127.0.0.1:1/v",
        "http://127.0.0.1:1/i",
    ));
    b.knob("noop-enable", "1");
    b.start();
    let (code, doc) = b.put("/api/services/capture", Some(TOKEN), r#"{"state":"on"}"#);
    assert_eq!(code, 500, "{doc}");
    assert_eq!(doc["after"], "off");
    assert!(
        doc["error"]
            .as_str()
            .unwrap()
            .contains("every step returned ok, yet capture reads off, not on"),
        "{doc}"
    );
    assert!(b.agent_log().contains("result=failed"), "{}", b.agent_log());
}

#[test]
fn a_caller_that_hangs_up_mid_window_never_leaves_the_root_writable() {
    use std::io::Write;
    let b = healthy_box("ro");
    b.knob("disable_sleep", "1");
    b.clear_log();
    let body = r#"{"state":"off"}"#;
    let mut s = std::net::TcpStream::connect(b.addr.unwrap()).unwrap();
    write!(
        s,
        "PUT /api/services/capture HTTP/1.1\r\nHost: x\r\nAuthorization: Bearer {TOKEN}\r\n\
         Content-Type: application/json\r\nContent-Length: {}\r\n\r\n{body}",
        body.len()
    )
    .unwrap();
    b.wait_log("systemctl disable --no-reload capture.service root=rw");
    drop(s); // the caller hangs up while the window is open
    b.wait_log("systemctl daemon-reload");
    assert_eq!(b.root(), "ro", "the window was closed: {:?}", b.log());
    assert!(
        b.log().iter().any(|l| l.starts_with("mount -o remount,ro")),
        "{:?}",
        b.log()
    );
    let t0 = std::time::Instant::now();
    while !b.agent_log().contains("service switch") {
        assert!(
            t0.elapsed().as_secs() < 10,
            "no change line: {}",
            b.agent_log()
        );
        std::thread::sleep(std::time::Duration::from_millis(20));
    }
    assert!(
        b.control_dir().join(CAPTURE).symlink_metadata().is_ok(),
        "the off landed"
    );
}

#[test]
fn a_sigterm_mid_window_lets_the_change_finish_first() {
    use std::io::Write;
    let mut b = healthy_box("ro");
    b.knob("disable_sleep", "1");
    b.clear_log();
    let body = r#"{"state":"off"}"#;
    let mut s = std::net::TcpStream::connect(b.addr.unwrap()).unwrap();
    write!(
        s,
        "PUT /api/services/capture HTTP/1.1\r\nHost: x\r\nAuthorization: Bearer {TOKEN}\r\n\
         Content-Type: application/json\r\nContent-Length: {}\r\n\r\n{body}",
        body.len()
    )
    .unwrap();
    b.wait_log("systemctl disable --no-reload capture.service root=rw");
    // The caller is gone (no request in flight for the graceful shutdown to wait on) and the agent
    // is told to stop while the window is open.
    drop(s);
    std::thread::sleep(std::time::Duration::from_millis(100));
    let pid = b.agent.as_ref().unwrap().id().to_string();
    let killed = std::process::Command::new("kill")
        .args(["-TERM", &pid])
        .status()
        .unwrap();
    assert!(killed.success());
    let status = b.agent.as_mut().unwrap().wait().unwrap();
    assert!(
        status.success(),
        "a clean exit after the change: {status:?}"
    );
    assert_eq!(
        b.root(),
        "ro",
        "the window was closed before exiting: {:?}",
        b.log()
    );
    assert!(b
        .log()
        .iter()
        .any(|l| l.starts_with("systemctl daemon-reload")));
    assert!(
        b.agent_log().contains("service switch"),
        "{}",
        b.agent_log()
    );
}

#[test]
fn a_read_only_box_whose_root_reads_writable_is_reported_and_refuses_a_switch() {
    let mut b = FakeBox::new();
    b.add_user("operator");
    b.unit("system", CAPTURE, true, "active");
    b.write_manifest(&manifest(
        &b,
        "ro",
        "http://127.0.0.1:1/v",
        "http://127.0.0.1:1/i",
    ));
    b.set_root("rw"); // as if a deploy's rw window were open
    b.start();
    let (_, doc) = b.get("/api/status");
    assert!(
        doc["problems"]
            .to_string()
            .contains("the root of cam5 reads rw although it runs read-only"),
        "{doc}"
    );
    b.clear_log();
    let (code, doc) = b.put("/api/services/capture", Some(TOKEN), r#"{"state":"off"}"#);
    assert_eq!(code, 409, "{doc}");
    assert!(
        doc["error"]
            .as_str()
            .unwrap()
            .contains("another rw window is open"),
        "{doc}"
    );
    assert_eq!(doc.as_object().unwrap().len(), 1, "only the error: {doc}");
    assert_eq!(b.changes(), Vec::<String>::new(), "nothing touched");
    assert_eq!(b.root(), "rw", "never closed under someone else's window");
}

#[test]
fn off_of_a_disabled_but_unmasked_unit_still_masks_it() {
    let mut b = FakeBox::new();
    b.add_user("operator");
    b.unit("system", CAPTURE, false, "inactive");
    b.write_manifest(&manifest(
        &b,
        "rw",
        "http://127.0.0.1:1/v",
        "http://127.0.0.1:1/i",
    ));
    b.start();
    let (code, doc) = b.put("/api/services/capture", Some(TOKEN), r#"{"state":"off"}"#);
    assert_eq!(code, 202, "{doc}");
    assert_eq!(doc["changed"], true, "disabled is not masked: {doc}");
    let link = b.control_dir().join(CAPTURE);
    assert_eq!(
        std::fs::read_link(&link).unwrap(),
        std::path::Path::new("/dev/null")
    );
    assert!(b
        .log()
        .iter()
        .any(|l| l.starts_with("systemctl daemon-reload")));
}

#[test]
fn a_failed_rw_remount_that_left_the_root_writable_is_closed_again() {
    let b = healthy_box("ro");
    b.knob("rw_lies", "1");
    b.clear_log();
    let (code, doc) = b.put("/api/services/capture", Some(TOKEN), r#"{"state":"off"}"#);
    assert_eq!(code, 500, "{doc}");
    let err = doc["error"].as_str().unwrap();
    assert!(err.contains("refused the rw remount"), "{err}");
    assert!(
        err.contains("the root read rw anyway and was closed again"),
        "{err}"
    );
    assert_eq!(b.root(), "ro", "{:?}", b.log());
    assert!(
        !b.changes()
            .iter()
            .any(|l| l.contains("disable") || l.contains("start ")),
        "nothing changed inside: {:?}",
        b.changes()
    );
}

#[test]
fn on_with_the_unit_files_already_in_place_opens_no_window() {
    let mut b = FakeBox::new();
    b.add_user("operator");
    b.unit("system", CAPTURE, true, "failed");
    b.write_manifest(&manifest(
        &b,
        "ro",
        "http://127.0.0.1:1/v",
        "http://127.0.0.1:1/i",
    ));
    b.set_root("ro");
    b.start();
    b.clear_log();
    let (code, doc) = b.put("/api/services/capture", Some(TOKEN), r#"{"state":"on"}"#);
    assert_eq!(code, 202, "{doc}");
    assert_eq!(doc["window"], false, "{doc}");
    assert_eq!(b.changes(), ["systemctl start capture.service root=ro"]);
}

#[test]
fn a_failed_close_names_the_writers_and_reloads_nothing() {
    let mut b = FakeBox::new();
    b.add_user("operator");
    b.unit("system", CAPTURE, false, "inactive");
    b.masked(&b.control_dir(), "system", CAPTURE);
    b.write_manifest(&manifest(
        &b,
        "ro",
        "http://127.0.0.1:1/v",
        "http://127.0.0.1:1/i",
    ));
    b.set_root("ro");
    b.knob("ro_busy", "1");
    b.knob(
        "fuser_out",
        "                     USER        PID ACCESS COMMAND\n\
         /:                   root     kernel mount /\n\
         \x20                    root          1 .rce. systemd\n\
         \x20                    1000       4242 F.... rogue-writer\n",
    );
    b.start();
    b.clear_log();
    let (code, doc) = b.put("/api/services/capture", Some(TOKEN), r#"{"state":"on"}"#);
    assert_eq!(code, 500, "{doc}");
    let err = doc["error"].as_str().unwrap();
    assert!(err.contains("writers: rogue-writer[4242]"), "{err}");
    assert!(err.contains("deleted-but-open:"), "{err}");
    assert!(!err.contains("systemd[1]"), "a reader is no writer: {err}");
    let log = b.log();
    let close = log
        .iter()
        .position(|l| l.starts_with("mount -o remount,ro"))
        .unwrap();
    assert!(
        !log[close..]
            .iter()
            .any(|l| l.contains("daemon-reload") || l.contains(" start ")),
        "nothing after a failed close: {log:?}"
    );
}

#[test]
fn a_failed_close_without_fuser_says_so() {
    let mut b = FakeBox::new();
    b.add_user("operator");
    b.unit("system", CAPTURE, false, "inactive");
    b.masked(&b.control_dir(), "system", CAPTURE);
    b.write_manifest(&manifest(
        &b,
        "ro",
        "http://127.0.0.1:1/v",
        "http://127.0.0.1:1/i",
    ));
    b.set_root("ro");
    b.knob("ro_busy", "1");
    b.start();
    let (code, doc) = b.put("/api/services/capture", Some(TOKEN), r#"{"state":"on"}"#);
    assert_eq!(code, 500, "{doc}");
    assert!(
        doc["error"]
            .as_str()
            .unwrap()
            .contains("fuser printed no listing"),
        "{doc}"
    );
}
