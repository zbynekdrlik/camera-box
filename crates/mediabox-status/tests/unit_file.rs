//! The agent's systemd unit (`systemd/mediabox-status.service`, issue 1602) runs the binary with the
//! paths and port the code uses, restarts always, and keeps the HOST mount namespace (the ro window must
//! remount and read the box's own root, never a private view of it).

use mediabox_status::{
    DEFAULT_LISTEN, DEFAULT_MANIFEST, DEFAULT_SYSTEM_CONTROL_DIR, DEFAULT_TOKEN_FILE,
};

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
    assert_eq!(flag("--token-file"), Some(DEFAULT_TOKEN_FILE));
    assert_eq!(
        flag("--system-control-dir"),
        Some(DEFAULT_SYSTEM_CONTROL_DIR)
    );
    assert!(d.contains(&("Restart".into(), "always".into())));
    assert!(d.contains(&("TimeoutStopSec".into(), "300".into())));
    assert!(d.contains(&("User".into(), "root".into())));
    assert!(d.contains(&("WantedBy".into(), "multi-user.target".into())));
}

#[test]
fn the_unit_keeps_the_host_mount_namespace_and_never_realtime() {
    let d = directives(&unit());
    for (k, _) in &d {
        for banned in [
            "ProtectSystem",
            "ProtectHome",
            "PrivateTmp",
            "PrivateDevices",
            "ReadWritePaths",
            "ReadOnlyPaths",
            "InaccessiblePaths",
            "TemporaryFileSystem",
            "BindPaths",
            "BindReadOnlyPaths",
            "PrivateMounts",
            "ProtectKernelTunables",
            "ProtectKernelModules",
            "ProtectKernelLogs",
            "ProtectControlGroups",
            "ProtectProc",
            "ProcSubset",
            "RootDirectory",
            "RootImage",
            "MountFlags",
            "RestrictNamespaces",
            "CPUSchedulingPolicy",
        ] {
            assert_ne!(
                k, banned,
                "{banned} would break the ro window or the switch"
            );
        }
    }
    assert!(d.contains(&("NoNewPrivileges".into(), "yes".into())));
    assert!(d.contains(&("Nice".into(), "19".into())));
}
