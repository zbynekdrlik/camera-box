//! The agent's systemd unit (`systemd/mediabox-status.service`, issue 1602) runs the binary with the
//! paths and port the code uses, restarts always, and is sandboxed as the read-only service it is: it
//! switches nothing, so it gets a read-only filesystem and no realtime.

use mediabox_status::{DEFAULT_LISTEN, DEFAULT_MANIFEST};

fn unit() -> String {
    std::fs::read_to_string(concat!(
        env!("CARGO_MANIFEST_DIR"),
        "/../../systemd/mediabox-status.service"
    ))
    .unwrap()
}

fn directives(text: &str) -> Vec<(String, String)> {
    text.lines()
        .map(str::trim)
        .filter(|l| !l.starts_with('#') && !l.starts_with('['))
        .filter_map(|l| l.split_once('='))
        .map(|(k, v)| (k.trim().to_string(), v.trim().to_string()))
        .collect()
}

#[test]
fn the_unit_runs_the_agent_with_its_own_defaults() {
    let d = directives(&unit());
    let exec: Vec<&str> = d
        .iter()
        .filter(|(k, _)| k == "ExecStart")
        .map(|(_, v)| v.as_str())
        .collect();
    assert_eq!(exec.len(), 1, "{exec:?}");
    let argv: Vec<&str> = exec[0].split_whitespace().collect();
    assert_eq!(argv[0], "/usr/local/bin/mediabox-status");
    let flag = |f: &str| argv.iter().position(|a| *a == f).map(|i| argv[i + 1]);
    assert_eq!(flag("--listen"), Some(DEFAULT_LISTEN));
    assert_eq!(flag("--manifest"), Some(DEFAULT_MANIFEST));
    assert_eq!(argv.len(), 5, "only --listen and --manifest: {argv:?}");
    assert!(d.contains(&("Restart".into(), "always".into())));
    // A status read every few seconds; a camera box's journal lives in a 20M RAM store: info by default,
    // debug only on demand.
    assert!(
        d.contains(&("Environment".into(), "RUST_LOG=info".into())),
        "{d:?}"
    );
    assert!(d.contains(&("WantedBy".into(), "multi-user.target".into())));
}

#[test]
fn the_unit_is_a_read_only_sandbox_and_never_realtime() {
    let d = directives(&unit());
    for (k, v) in [
        ("ProtectSystem", "strict"),
        ("ProtectHome", "read-only"),
        ("PrivateTmp", "yes"),
        ("PrivateDevices", "yes"),
        ("NoNewPrivileges", "yes"),
        ("RestrictNamespaces", "yes"),
        ("RestrictRealtime", "yes"),
        ("Nice", "19"),
    ] {
        assert!(d.contains(&(k.into(), v.into())), "{k}={v}");
    }
    for (k, _) in &d {
        for banned in [
            "ReadWritePaths",
            "CPUSchedulingPolicy",
            "AmbientCapabilities",
            "StateDirectory",
        ] {
            assert_ne!(k, banned, "a read-only status service needs no {banned}");
        }
    }
}

#[test]
fn the_unit_runs_unprivileged_without_any_capability() {
    // Root + AF_UNIX could reach PID 1's D-Bus; the only reason for root was the user-manager bridge,
    // gone with the file-based user-unit read. systemctl show of system units needs no privilege, and
    // a version command named in the manifest runs as this unprivileged user too. A static user, never
    // DynamicUser: dbus-daemon closes a dynamic user's connection, so every unit read failed (15.12.2026).
    let d = directives(&unit());
    assert!(
        d.contains(&("User".into(), "mediabox-status".into())),
        "{d:?}"
    );
    assert!(d.iter().all(|(k, _)| k != "DynamicUser"), "{d:?}");
    let caps: Vec<&str> = d
        .iter()
        .filter(|(k, _)| k == "CapabilityBoundingSet")
        .map(|(_, v)| v.as_str())
        .collect();
    assert_eq!(caps, [""], "an empty bounding set: no capability at all");
}
