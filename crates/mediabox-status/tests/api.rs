//! The machine service end to end (issue 1602, dcontroller's rig-service contract v2 sections 1-4): the
//! real binary on a free port, the real HTTP API, a stub `systemctl` first on its PATH (see `common`).

mod common;

use common::{closed_port, silent_server, status_server, FakeBox};
use serde_json::{json, Value};

const IDENTITY: &str =
    r#"{"name": "cam5", "venue": "snv", "addresses": ["10.77.9.65", "192.0.2.115"]}"#;

/// A cambox-like manifest: capture (its status says version + health + state), an intercom-like
/// loopback service (`healthy`), a relay with a `--version` command and two units, an OBS-like user unit
/// with a marker file, dsync, and the machine service itself.
fn manifest(b: &FakeBox, capture_status: &str, ic_status: &str) -> Value {
    let relay_v = b.version_cmd("relay", "bkshading-relay 0.9.1");
    let dsync_v = b.version_cmd("dsync", "dantesync 1.25.0");
    let marker = b.path().join("OBS_RELEASE.txt");
    std::fs::write(&marker, "tag=v0.4.82\ncommit=abc\n").unwrap();
    json!({
        "schema": 1,
        "generated_by": "test",
        "machine": "cam5",
        "services": [
            {"id": "capture", "app": "camera-box", "units": ["capture.service"], "user": null,
             "status_url": "http://10.77.9.65:8896/video.json",
             "probe_url": capture_status, "version": {"from": "status"}},
            {"id": "intercom-cambox", "app": "intercom", "units": ["intercom-cambox.service"],
             "user": null, "status_url": null, "probe_url": ic_status,
             "version": {"from": "status"}},
            {"id": "relay", "app": "bkshading-relay", "units": ["relay.service", "relay-mdns.service"],
             "user": null, "status_url": null, "probe_url": null,
             "version": {"from": "command", "argv": [relay_v, "--version"]}},
            {"id": "obs", "app": "obs", "units": ["strih-obs.service"], "user": "operator",
             "status_url": null, "probe_url": null,
             "version": {"from": "file", "path": marker.display().to_string(), "key": "tag"}},
            {"id": "dsync", "app": "dsync", "units": ["dsync.service"], "user": null,
             "status_url": null, "probe_url": null,
             "version": {"from": "command", "argv": [dsync_v, "--version"]}},
            {"id": "mediabox-status", "app": "machine", "units": ["mediabox-status.service"],
             "user": null, "status_url": "http://10.77.9.65:8893/api/status",
             "probe_url": "http://10.77.9.65:8893/api/status", "version": {"from": "self"}}
        ],
        "machines": [
            {"name": "cam5", "status_url": "http://10.77.9.65:8893/api/status"},
            {"name": "strih-snv", "status_url": "http://192.0.2.202:8893/api/status"}
        ]
    })
}

/// Every unit installed and running, the identity file in place.
fn healthy_box() -> FakeBox {
    let mut b = FakeBox::new();
    b.add_user("operator");
    for u in [
        "capture.service",
        "intercom-cambox.service",
        "relay.service",
        "relay-mdns.service",
        "dsync.service",
        "mediabox-status.service",
    ] {
        b.unit("system", u, true, "active");
    }
    b.user_unit("operator", "strih-obs.service", true, true);
    let cap = status_server(r#"{"version":"1.8.33","health":"ok","state":"off","node":"cam5"}"#);
    let ic = status_server(r#"{"schema_version":1,"healthy":true,"version":"1.9.58"}"#);
    let m = manifest(
        &b,
        &format!("http://{cap}/video.json"),
        &format!("http://{ic}/api/status"),
    );
    b.write_manifest(&m);
    b.write_identity(IDENTITY);
    b.start();
    b
}

/// The capture's probe_url as the manifest on the box gives it.
fn capture_probe(b: &FakeBox) -> Value {
    let m: Value =
        serde_json::from_str(&std::fs::read_to_string(b.path().join("services.json")).unwrap())
            .unwrap();
    m["services"][0]["probe_url"].clone()
}

fn service<'a>(doc: &'a Value, id: &str) -> &'a Value {
    doc["services"]
        .as_array()
        .unwrap()
        .iter()
        .find(|s| s["id"] == id)
        .unwrap_or_else(|| panic!("no {id} in {doc}"))
}

#[test]
fn the_status_is_the_contract_v2_machine_service() {
    let b = healthy_box();
    let (code, doc) = b.get("/api/status");
    assert_eq!(code, 200);
    // section 1
    assert_eq!(doc["app"], "machine");
    assert_eq!(doc["version"], env!("CARGO_PKG_VERSION"));
    assert!(doc["run_id"].as_str().is_some_and(|r| !r.is_empty()));
    assert_eq!(doc["health"], "ok", "{doc}");
    assert_eq!(doc["problems"], json!([]));
    // section 2: the machine, from the identity file only
    assert_eq!(doc["contract"], 2);
    assert_eq!(
        doc["machine"],
        json!({"name": "cam5", "addresses": ["10.77.9.65", "192.0.2.115"]})
    );
    // section 3: on, never switchable
    assert_eq!(doc["state"], "on");
    assert_eq!(doc["switchable"], false);
    // issue 1649: the wired cards by name, so a reader can point at /network/rig0/duplex
    assert_eq!(
        doc["network"],
        json!({"rig0": {"link": "up", "speed_mbit": 1000, "duplex": "full"}})
    );
    // section 4: every service with id, app, status_url
    let ids: Vec<&str> = doc["services"]
        .as_array()
        .unwrap()
        .iter()
        .map(|s| s["id"].as_str().unwrap())
        .collect();
    assert_eq!(
        ids,
        [
            "capture",
            "intercom-cambox",
            "relay",
            "obs",
            "dsync",
            "mediabox-status"
        ]
    );
    for s in doc["services"].as_array().unwrap() {
        for field in ["id", "app", "status_url"] {
            assert!(s.get(field).is_some(), "{field} in {s}");
        }
    }
    let cap = service(&doc, "capture");
    assert_eq!(cap["app"], "camera-box");
    assert_eq!(cap["status_url"], "http://10.77.9.65:8896/video.json");
    assert_eq!(
        cap["probe_url"],
        capture_probe(&b),
        "the URL the machine service reads shows its host:port"
    );
    assert_eq!(cap["active"], "active");
    assert_eq!(cap["state"], "off", "the service's own word");
    assert_eq!(cap["health"], "ok");
    assert_eq!(cap["version"], "1.8.33");
    let ic = service(&doc, "intercom-cambox");
    assert_eq!(ic["health"], "ok", "healthy: true");
    assert_eq!(
        ic["status_url"],
        Value::Null,
        "a loopback status is not named"
    );
    assert_eq!(service(&doc, "relay")["version"], "0.9.1");
    assert_eq!(service(&doc, "relay")["units"].as_array().unwrap().len(), 2);
    assert_eq!(service(&doc, "obs")["version"], "v0.4.82");
    assert_eq!(service(&doc, "dsync")["version"], "1.25.0");
    let me = service(&doc, "mediabox-status");
    assert_eq!(me["app"], "machine");
    assert_eq!(me["version"], env!("CARGO_PKG_VERSION"));
    assert!(
        b.log().iter().all(|l| l.starts_with("systemctl show ")),
        "the machine service only reads, through systemctl show: {:?}",
        b.log()
    );
}

/// issue 1791: what this computer should run, beside what it runs; being behind is no fault of its health.
#[test]
fn the_list_of_a_release_is_compared_with_what_runs() {
    let b = healthy_box();
    let dir = b.fs_root().join("run/mediabox-update");
    std::fs::create_dir_all(&dir).unwrap();
    let list = json!({"schema": 1, "release": "2.9.0", "boxes": {"cam5": {"venue": "snv",
        "programs": {"capture": "1.8.33", "relay": "1.0.0"}, "not_pinned": ["dsync"]}}});
    std::fs::write(dir.join("wanted.json"), list.to_string()).unwrap();
    let (_, doc) = b.get("/api/status");
    assert_eq!(
        doc["update"],
        json!({"release": "2.9.0", "programs": [
            {"id": "capture", "runs": "1.8.33", "wanted": "1.8.33", "standing": "right"},
            {"id": "relay", "runs": "0.9.1", "wanted": "1.0.0", "standing": "other"},
        ]})
    );
    assert_eq!(doc["health"], "ok", "{doc}");
}

#[test]
fn an_off_or_down_service_is_still_listed() {
    let mut b = FakeBox::new();
    b.add_user("operator");
    b.unit("system", "capture.service", true, "failed");
    b.unit("system", "intercom-cambox.service", false, "inactive");
    b.unit("system", "dsync.service", true, "active");
    b.unit("system", "mediabox-status.service", true, "active");
    let dead = format!("http://127.0.0.1:{}/video.json", closed_port());
    b.write_manifest(&manifest(&b, &dead, &dead));
    b.write_identity(IDENTITY);
    b.start();
    let (code, doc) = b.get("/api/status");
    assert_eq!(code, 200);
    assert_eq!(doc["services"].as_array().unwrap().len(), 6, "all listed");
    assert_eq!(service(&doc, "capture")["active"], "failed");
    assert_eq!(service(&doc, "intercom-cambox")["active"], "inactive");
    assert_eq!(service(&doc, "relay")["units"][0]["load"], "not-found");
    assert_eq!(doc["health"], "warn", "{doc}");
    let problems = doc["problems"].to_string();
    for needle in [
        "capture: capture.service is failed although it starts at boot (enabled)",
        "relay: relay.service is not installed",
        "obs: strih-obs.service is not installed",
    ] {
        assert!(problems.contains(needle), "{needle} in {problems}");
    }
    assert!(
        !problems.contains("intercom-cambox"),
        "a service the box does not start is no problem: {problems}"
    );
    assert!(
        !problems.contains("unreadable"),
        "a down service is not probed"
    );
}

#[test]
fn an_unreadable_status_is_a_problem_never_a_crash() {
    let mut b = FakeBox::new();
    b.add_user("operator");
    for u in ["capture.service", "intercom-cambox.service"] {
        b.unit("system", u, true, "active");
    }
    let dead = format!("http://127.0.0.1:{}/video.json", closed_port());
    let ic = status_server("not json");
    b.write_manifest(&manifest(&b, &dead, &format!("http://{ic}/api/status")));
    b.write_identity(IDENTITY);
    b.start();
    let (code, doc) = b.get("/api/status");
    assert_eq!(code, 200);
    assert_eq!(doc["health"], "warn", "{doc}");
    let problems = doc["problems"].to_string();
    assert!(
        problems.contains(&format!("capture: its status {dead} is unreadable")),
        "{problems}"
    );
    assert!(problems.contains("not JSON"), "{problems}");
    assert!(service(&doc, "capture")["status_error"].as_str().is_some());
    let (code, _) = b.get("/api/status");
    assert_eq!(code, 200, "still serving");
}

#[test]
fn without_an_identity_file_the_machine_is_bad_and_never_guessed() {
    for (identity, needle) in [
        (None, "cannot read the machine identity file"),
        (Some("{"), "is invalid"),
        (
            Some(r#"{"name":"cam5","venue":"snv","addresses":["127.0.0.1"]}"#),
            "\"127.0.0.1\"",
        ),
    ] {
        let mut b = FakeBox::new();
        b.write_manifest(&manifest(
            &b,
            "http://127.0.0.1:1/v",
            "http://127.0.0.1:1/i",
        ));
        if let Some(text) = identity {
            b.write_identity(text);
        }
        b.start();
        let (code, doc) = b.get("/api/status");
        assert_eq!(code, 200);
        assert_eq!(doc["health"], "bad", "{doc}");
        assert_eq!(
            doc["machine"],
            Value::Null,
            "no name from the hostname: {doc}"
        );
        assert!(
            doc["problems"][0].as_str().unwrap().contains(needle),
            "{needle}: {doc}"
        );
        assert!(
            doc["problems"][0]
                .as_str()
                .unwrap()
                .contains("machine.json"),
            "the file is named: {doc}"
        );
        assert_eq!(doc["services"].as_array().unwrap().len(), 6, "still listed");
    }
}

#[test]
fn without_a_manifest_the_machine_is_bad_and_still_named() {
    let mut b = FakeBox::new();
    b.write_identity(IDENTITY);
    b.start();
    let (code, doc) = b.get("/api/status");
    assert_eq!(code, 200);
    assert_eq!(doc["health"], "bad");
    assert_eq!(doc["machine"]["name"], "cam5");
    assert!(doc["problems"][0]
        .as_str()
        .unwrap()
        .contains("cannot read the manifest"));
    assert_eq!(doc["services"], json!([]));
    let (code, body) = b.get("/api/machines");
    assert_eq!(code, 503);
    assert!(body["error"]
        .as_str()
        .unwrap()
        .contains("cannot read the manifest"));
}

#[test]
fn a_manifest_for_another_machine_is_a_warning() {
    let mut b = FakeBox::new();
    b.write_manifest(&manifest(
        &b,
        "http://127.0.0.1:1/v",
        "http://127.0.0.1:1/i",
    ));
    b.write_identity(r#"{"name":"cam6","venue":"pp","addresses":["10.77.9.66"]}"#);
    b.start();
    let (_, doc) = b.get("/api/status");
    assert_eq!(doc["machine"]["name"], "cam6", "the identity file wins");
    assert!(
        doc["problems"]
            .to_string()
            .contains("the services manifest was written for cam5, the identity file names cam6"),
        "{doc}"
    );
}

#[test]
fn machines_is_the_venue_list() {
    let b = healthy_box();
    let (code, doc) = b.get("/api/machines");
    assert_eq!(code, 200);
    assert_eq!(
        doc,
        json!([
            {"name": "cam5", "status_url": "http://10.77.9.65:8893/api/status"},
            {"name": "strih-snv", "status_url": "http://192.0.2.202:8893/api/status"}
        ])
    );
}

#[test]
fn put_state_is_refused_the_machine_service_is_not_switchable() {
    let b = healthy_box();
    for body in [r#"{"state":"off"}"#, r#"{"state":"on"}"#, "nonsense"] {
        let (code, doc) = b.put("/api/state", &[], body);
        assert_eq!(code, 400, "{body}: {doc}");
        assert!(
            doc["error"]
                .as_str()
                .unwrap()
                .contains("the machine service is not switchable"),
            "{doc}"
        );
        assert_eq!(doc.as_object().unwrap().len(), 1, "only the error: {doc}");
    }
    assert!(b.agent_log().contains("PUT /api/state refused"));
    assert!(
        b.log().iter().all(|l| l.contains(" show ")),
        "nothing was switched: {:?}",
        b.log()
    );
}

#[test]
fn the_empty_config_schema_and_sources() {
    let b = healthy_box();
    let ((code, cfg), head) = b.get_with_head("/api/config");
    assert_eq!(code, 200);
    assert_eq!(cfg, json!({}));
    let etag = head
        .lines()
        .find_map(|l| {
            l.split_once(':')
                .filter(|(k, _)| k.eq_ignore_ascii_case("etag"))
                .map(|(_, v)| v.trim().to_string())
        })
        .unwrap_or_else(|| panic!("an ETag: {head}"));
    let if_match = format!("If-Match: {etag}");
    let (code, doc) = b.put("/api/config", &[&if_match], "{}");
    assert_eq!((code, doc), (200, json!({})));
    let (code, doc) = b.put("/api/config", &["If-Match: \"old\""], "{}");
    assert_eq!(code, 412, "{doc}");
    let (code, doc) = b.put("/api/config", &[], "{}");
    assert_eq!(code, 412, "{doc}");
    let (code, doc) = b.put("/api/config", &[&if_match], r#"{"name":"x"}"#);
    assert_eq!(code, 400, "{doc}");
    assert!(doc["error"]
        .as_str()
        .unwrap()
        .starts_with("name is not a setting"));
    let (code, schema) = b.get("/api/schema");
    assert_eq!(code, 200);
    assert_eq!(schema["type"], "object");
    assert_eq!(schema["additionalProperties"], false);
    assert_eq!(schema["properties"], json!({}));
    let (code, sources) = b.get("/api/sources");
    assert_eq!((code, sources), (200, json!({"errors": []})));
}

#[test]
fn a_sigterm_stops_the_agent_cleanly() {
    let mut b = healthy_box();
    let pid = b.agent.as_ref().unwrap().id().to_string();
    let killed = std::process::Command::new("kill")
        .args(["-TERM", &pid])
        .status()
        .unwrap();
    assert!(killed.success());
    let status = b.agent.as_mut().unwrap().wait().unwrap();
    assert!(status.success(), "{status:?}");
    assert!(b.agent_log().contains("stopped"), "{}", b.agent_log());
}

#[test]
fn a_user_unit_is_read_from_its_files_without_any_login() {
    // `systemctl --user -M <user>@` is no read: libsystemd turns it into systemd-run + a PAM login
    // (pam_motd, lastlog / wtmp, a logind session) on every status read. The OBS user unit is read
    // from passwd, its unit files and its cgroup instead.
    let b = healthy_box();
    let (_, doc) = b.get("/api/status");
    let obs = service(&doc, "obs");
    assert_eq!(obs["active"], "active", "{obs}");
    assert_eq!(
        obs["units"],
        json!([{"name": "strih-obs.service", "load": "loaded", "enabled": "enabled", "active": "active"}])
    );
    for line in b.log() {
        for banned in ["--user", "-M", "--machine", "systemd-run"] {
            assert!(!line.contains(banned), "{banned} in {line}");
        }
    }
}

#[test]
fn a_user_unit_that_is_off_missing_or_down_reads_so() {
    let mut b = FakeBox::new();
    b.add_user("operator");
    b.user_unit("operator", "strih-obs.service", true, false);
    b.write_manifest(&manifest(
        &b,
        "http://127.0.0.1:1/v",
        "http://127.0.0.1:1/i",
    ));
    b.write_identity(IDENTITY);
    b.start();
    let (_, doc) = b.get("/api/status");
    let obs = service(&doc, "obs");
    assert_eq!(obs["active"], "inactive");
    assert!(
        doc["problems"]
            .to_string()
            .contains("obs: strih-obs.service is inactive although it starts at boot (enabled)"),
        "{doc}"
    );
    let mut b = FakeBox::new();
    b.add_user("operator");
    b.write_manifest(&manifest(
        &b,
        "http://127.0.0.1:1/v",
        "http://127.0.0.1:1/i",
    ));
    b.write_identity(IDENTITY);
    b.start();
    let (_, doc) = b.get("/api/status");
    assert_eq!(service(&doc, "obs")["units"][0]["load"], "not-found");
    assert!(doc["problems"]
        .to_string()
        .contains("obs: strih-obs.service is not installed"));
}

/// Every unit installed and running; the capture's status port never answers and the relay's
/// `--version` hangs.
fn stalled_box() -> FakeBox {
    let mut b = FakeBox::new();
    b.add_user("operator");
    for u in [
        "capture.service",
        "intercom-cambox.service",
        "relay.service",
        "relay-mdns.service",
        "dsync.service",
        "mediabox-status.service",
    ] {
        b.unit("system", u, true, "active");
    }
    b.user_unit("operator", "strih-obs.service", true, true);
    let silent = silent_server();
    let ic = status_server(r#"{"healthy":true,"version":"1.9.58"}"#);
    let mut m = manifest(
        &b,
        &format!("http://{silent}/video.json"),
        &format!("http://{ic}/api/status"),
    );
    m["services"][2]["version"]["argv"][0] = json!(b.version_cmd_hanging("relay-slow", 30));
    b.write_manifest(&m);
    b.write_identity(IDENTITY);
    b.start();
    b
}

#[test]
fn a_stalled_service_never_holds_the_status() {
    let b = stalled_box();
    let t0 = std::time::Instant::now();
    let (code, doc) = b.get("/api/status");
    let took = t0.elapsed();
    assert_eq!(code, 200);
    assert!(
        took < std::time::Duration::from_millis(2500),
        "answered after {took:?}"
    );
    let problems = doc["problems"].to_string();
    assert!(problems.contains("capture: its status"), "{problems}");
    assert!(problems.contains("no answer within"), "{problems}");
    assert_eq!(service(&doc, "relay")["version"], Value::Null);
    assert_eq!(
        service(&doc, "intercom-cambox")["health"],
        "ok",
        "the others are read"
    );
    assert_eq!(service(&doc, "dsync")["version"], "1.25.0");
}

#[test]
fn a_stalled_systemd_never_holds_the_status() {
    let b = healthy_box();
    b.stall_systemctl(30);
    let t0 = std::time::Instant::now();
    let (code, doc) = b.get("/api/status");
    let took = t0.elapsed();
    assert_eq!(code, 200);
    assert!(
        took < std::time::Duration::from_millis(2500),
        "answered after {took:?}"
    );
    assert_eq!(doc["health"], "warn", "{doc}");
    assert!(
        doc["problems"]
            .to_string()
            .contains("cannot read capture.service: systemctl timed out"),
        "{doc}"
    );
    assert_eq!(service(&doc, "capture")["active"], "unknown");
    assert_eq!(
        service(&doc, "obs")["active"],
        "active",
        "a user unit needs no systemctl"
    );
}

#[test]
fn one_systemctl_show_reads_every_system_unit() {
    let b = healthy_box();
    let _ = b.get("/api/status");
    let shows: Vec<String> = b
        .log()
        .into_iter()
        .filter(|l| l.starts_with("systemctl show "))
        .collect();
    assert_eq!(shows.len(), 1, "{shows:?}");
    for u in [
        "capture.service",
        "intercom-cambox.service",
        "relay.service",
        "relay-mdns.service",
        "dsync.service",
        "mediabox-status.service",
    ] {
        assert!(shows[0].contains(u), "{u} in {}", shows[0]);
    }
}

fn show_calls(b: &FakeBox) -> usize {
    b.log()
        .iter()
        .filter(|l| l.starts_with("systemctl show "))
        .count()
}

#[test]
fn parallel_reads_share_one_gather_and_a_short_cache() {
    let b = healthy_box();
    let addr = b.addr.unwrap();
    let readers: Vec<_> = (0..20)
        .map(|_| std::thread::spawn(move || common::http(addr, "GET", "/api/status", &[], "").0))
        .collect();
    let docs: Vec<Value> = readers
        .into_iter()
        .map(|r| {
            let (code, doc) = r.join().unwrap();
            assert_eq!(code, 200);
            doc
        })
        .collect();
    assert_eq!(
        show_calls(&b),
        1,
        "20 parallel reads, one gather: {:?}",
        b.log()
    );
    assert!(docs.iter().all(|d| d == &docs[0]), "one shared document");
    let (_, again) = b.get("/api/status");
    assert_eq!(
        again, docs[0],
        "a read within the cache time is the cached document"
    );
    assert_eq!(show_calls(&b), 1);
    std::thread::sleep(std::time::Duration::from_millis(1700));
    let _ = b.get("/api/status");
    assert_eq!(show_calls(&b), 2, "the cache expires: {:?}", b.log());
}

#[test]
fn a_dante_leg_without_its_address_in_the_identity_is_a_warning() {
    for (identity, warned) in [
        (
            r#"{"name":"strih-snv","venue":"snv","addresses":["192.0.2.202"],"dante":"dhcp"}"#,
            true,
        ),
        (
            r#"{"name":"strih-snv","venue":"snv","addresses":["192.0.2.202","192.0.2.115"],"dante":"dhcp","dante_address":"192.0.2.115"}"#,
            false,
        ),
        (
            r#"{"name":"strih-snv","venue":"snv","addresses":["192.0.2.202"],"dante":"none"}"#,
            false,
        ),
    ] {
        let mut b = FakeBox::new();
        b.write_manifest(
            &json!({"schema": 1, "machine": "strih-snv", "services": [], "machines": []}),
        );
        b.write_identity(identity);
        b.start();
        let (_, doc) = b.get("/api/status");
        let problems = doc["problems"].to_string();
        let named =
            problems.contains("names no Dante address although strih-snv has a Dante leg (dhcp)");
        assert_eq!(named, warned, "{identity}: {problems}");
        assert_eq!(doc["health"], if warned { "warn" } else { "ok" }, "{doc}");
        if !warned && identity.contains("dante_address") {
            assert_eq!(
                doc["machine"]["addresses"],
                json!(["192.0.2.202", "192.0.2.115"])
            );
        }
    }
}

#[test]
fn readers_that_hang_up_never_cancel_the_gather() {
    // A wedged service makes a gather take ~2 s. Pollers with a 0.3 s timeout hang up long before;
    // the gather must run on, cache its document, and the next reader gets it with no new gather.
    let b = stalled_box();
    let addr = b.addr.unwrap();
    b.clear_log();
    let pollers: Vec<_> = (0..6)
        .map(|_| {
            std::thread::spawn(move || {
                common::get_and_hang_up(addr, "/api/status", std::time::Duration::from_millis(300))
            })
        })
        .collect();
    for p in pollers {
        assert!(
            !p.join().unwrap(),
            "a 0.3 s poller cannot get the slow answer"
        );
    }
    std::thread::sleep(std::time::Duration::from_millis(2200));
    let t0 = std::time::Instant::now();
    let (code, doc) = b.get("/api/status");
    assert_eq!(code, 200);
    assert!(
        t0.elapsed() < std::time::Duration::from_millis(500),
        "served from the cache the hung-up gather filled: {:?}",
        t0.elapsed()
    );
    assert!(
        doc["problems"].to_string().contains("no answer within"),
        "{doc}"
    );
    assert_eq!(
        show_calls(&b),
        1,
        "one gather for all of them: {:?}",
        b.log()
    );
}

fn service_lines(b: &FakeBox) -> Vec<String> {
    b.agent_log()
        .lines()
        .filter(|l| l.contains("service changed"))
        .map(str::to_string)
        .collect()
}

#[test]
fn at_info_a_service_is_logged_only_when_its_facts_change() {
    // The camboxes keep their journal in RAM (20M, scripts/lib/log-diet.sh): a status read every few
    // seconds must not write a line per service each time.
    let mut b = FakeBox::new();
    b.add_user("operator");
    for u in [
        "capture.service",
        "dsync.service",
        "mediabox-status.service",
    ] {
        b.unit("system", u, true, "active");
    }
    b.write_manifest(&manifest(
        &b,
        "http://127.0.0.1:1/v",
        "http://127.0.0.1:1/i",
    ));
    b.write_identity(IDENTITY);
    b.start_logging("info");
    let wait = || std::thread::sleep(std::time::Duration::from_millis(1600));
    let _ = b.get("/api/status");
    let first = service_lines(&b);
    assert_eq!(first.len(), 6, "every service once: {first:?}");
    wait();
    let _ = b.get("/api/status");
    assert_eq!(
        service_lines(&b).len(),
        6,
        "nothing changed, nothing logged"
    );
    b.unit("system", "capture.service", true, "failed");
    wait();
    let _ = b.get("/api/status");
    let now = service_lines(&b);
    assert_eq!(now.len(), 7, "{now:?}");
    assert!(
        now[6].contains("service=capture") && now[6].contains("failed"),
        "{}",
        now[6]
    );
    assert!(
        !b.agent_log().contains("DEBUG"),
        "no debug line at info: {}",
        b.agent_log()
    );
}

#[test]
fn a_unit_systemctl_refuses_never_blinds_the_others() {
    // systemctl show fails the WHOLE call for one unit it cannot take; the agent then reads unit by
    // unit, so only that one is unreadable.
    let b = healthy_box();
    b.refuse_unit("relay-mdns.service");
    b.clear_log();
    let (_, doc) = b.get("/api/status");
    assert_eq!(service(&doc, "capture")["active"], "active", "{doc}");
    assert_eq!(service(&doc, "dsync")["active"], "active");
    assert_eq!(service(&doc, "relay")["units"][0]["active"], "active");
    assert_eq!(service(&doc, "relay")["units"][1]["active"], "unknown");
    assert!(
        doc["problems"]
            .to_string()
            .contains("relay: cannot read relay-mdns.service"),
        "{doc}"
    );
    assert_eq!(
        show_calls(&b),
        1 + 6,
        "the batch, then one per unit: {:?}",
        b.log()
    );
}

#[test]
fn a_hung_user_unit_read_never_holds_the_status() {
    // The user unit is read with blocking file calls; they must not run on the async workers, or a
    // hung read (a FIFO here, a hung filesystem on a box) stalls the gather past every deadline.
    let b = healthy_box();
    b.wedge_user_unit_cgroup("strih-obs.service");
    let answered = common::get_and_hang_up(
        b.addr.unwrap(),
        "/api/status",
        std::time::Duration::from_millis(2500),
    );
    assert!(
        answered,
        "the status answers within 2.5 s: {}",
        b.agent_log()
    );
    let (_, doc) = b.get("/api/status");
    assert_eq!(
        service(&doc, "obs")["units"][0]["active"],
        "unknown",
        "{doc}"
    );
    assert!(
        doc["problems"]
            .to_string()
            .contains("obs: cannot read strih-obs.service: read timed out after 2000 ms"),
        "{doc}"
    );
    assert_eq!(
        service(&doc, "capture")["active"],
        "active",
        "the others are read"
    );
}

#[test]
fn the_per_service_deadline_ends_a_read_that_never_finishes() {
    // Every other stall ends on its own bound (the probe's, the version command's, systemctl's); a
    // version marker file that is a FIFO nobody writes has none, so only SERVICE_DEADLINE ends it.
    let mut b = FakeBox::new();
    b.add_user("operator");
    b.unit("system", "capture.service", true, "active");
    let fifo = b.path().join("version-fifo");
    assert!(std::process::Command::new("mkfifo")
        .arg(&fifo)
        .status()
        .unwrap()
        .success());
    let cap = status_server(r#"{"health":"ok"}"#);
    let mut m = manifest(&b, &format!("http://{cap}/v"), "http://127.0.0.1:1/i");
    m["services"][0]["version"] =
        json!({"from": "file", "path": fifo.display().to_string(), "key": null});
    b.write_manifest(&m);
    b.write_identity(IDENTITY);
    b.start();
    let t0 = std::time::Instant::now();
    let (code, doc) = b.get("/api/status");
    let took = t0.elapsed();
    assert_eq!(code, 200);
    assert!(
        took < std::time::Duration::from_millis(2500),
        "answered after {took:?}"
    );
    assert!(
        took >= std::time::Duration::from_millis(1900),
        "it was the 2 s deadline that ended it: {took:?}"
    );
    assert!(
        doc["problems"]
            .to_string()
            .contains("read timed out after 2000 ms"),
        "{doc}"
    );
    assert_eq!(service(&doc, "capture")["version"], Value::Null);
}

#[test]
fn a_home_the_agent_may_not_read_leaves_obs_enablement_unknown_and_no_problem() {
    // Measured 14.12.2026: /home/newlevel is 0750 on strih-snv and strih-pp (~/.config 0700 on
    // strih-snv), so the unprivileged agent cannot read the user unit's files. Enablement stays
    // unknown, never a guess and never a machine problem; active still comes from the cgroup.
    use std::os::unix::fs::PermissionsExt;
    let mut b = FakeBox::new();
    b.add_user("operator");
    b.user_unit("operator", "strih-obs.service", true, true);
    b.unit("system", "mediabox-status.service", true, "active");
    b.write_manifest(&manifest(
        &b,
        "http://127.0.0.1:1/v",
        "http://127.0.0.1:1/i",
    ));
    b.write_identity(IDENTITY);
    let home = b.fs_root().join("home/operator");
    std::fs::set_permissions(&home, std::fs::Permissions::from_mode(0o000)).unwrap();
    b.start();
    let (_, doc) = b.get("/api/status");
    std::fs::set_permissions(&home, std::fs::Permissions::from_mode(0o755)).unwrap();
    let obs = service(&doc, "obs");
    assert_eq!(
        obs["units"],
        json!([{"name": "strih-obs.service", "load": "unknown", "enabled": "unknown", "active": "active"}]),
        "{obs}"
    );
    assert_eq!(obs["active"], "active");
    assert!(
        !doc["problems"].to_string().contains("obs"),
        "no machine problem for it: {doc}"
    );
}
