//! A fake media box for the integration tests: a stub `systemctl` first on the agent's PATH (it only
//! answers `show` of system units: the agent reads, never changes, and never opens a user manager), a
//! stub `systemd-run` that only records a call, the manifest and the identity file in a temp dir, and a
//! fake filesystem root (`MEDIABOX_FS_ROOT`) holding `/etc/passwd`, the operator's user unit files and
//! the cgroup tree the agent reads a user unit from. The agent really runs
//! (`CARGO_BIN_EXE_mediabox-status` on a free port) and really execs the stubs.
//!
//! State (`FAKE_BOX`): `units/system/<unit>.json` = `{"enabled": bool, "active": "..."}` (no file =
//! `LoadState=not-found`); `log`: one line per stub call.
#![allow(dead_code)]

use std::fs;
use std::io::{BufRead, BufReader, Read, Write};
use std::net::{SocketAddr, TcpListener, TcpStream};
use std::os::unix::fs::PermissionsExt;
use std::path::Path;
use std::process::{Child, Command, Stdio};
use std::time::{Duration, Instant};

const SYSTEMCTL: &str = r#"#!/usr/bin/env python3
import json, os, sys
box = os.environ["FAKE_BOX"]
args = sys.argv[1:]
with open(os.path.join(box, "log"), "a") as f:
    f.write("systemctl " + " ".join(args) + "\n")
if any(a in ("--user", "-M", "--machine") or a.startswith("--machine=") for a in args):
    sys.stderr.write("fake systemctl: a user manager is never asked (it opens a PAM login)\n")
    sys.exit(1)
if os.path.exists(os.path.join(box, "show_sleep")):
    import time
    time.sleep(float(open(os.path.join(box, "show_sleep")).read()))
if not args or args[0] != "show":
    sys.stderr.write("fake systemctl: the agent only reads, got " + " ".join(args) + "\n")
    sys.exit(1)
props = args[args.index("-p") + 1].split(",")
units = [a for a in args[args.index("-p") + 2:]]
refused = os.path.join(box, "refuse_units")
if os.path.exists(refused):
    for u in units:
        if u in open(refused).read().split():
            sys.stderr.write("Failed to get properties: Unit name " + u + " is not valid.\n")
            sys.exit(1)
blocks = []
for u in units:
    p = os.path.join(box, "units", "system", u + ".json")
    if not os.path.exists(p):
        vals = {"Id": u, "LoadState": "not-found", "ActiveState": "inactive", "UnitFileState": ""}
    else:
        d = json.load(open(p))
        vals = {"Id": u, "LoadState": "loaded", "ActiveState": d["active"],
                "UnitFileState": "enabled" if d["enabled"] else "disabled"}
    blocks.append("\n".join(k + "=" + vals.get(k, "") for k in props))
print("\n\n".join(blocks))
"#;

const SYSTEMD_RUN: &str = r#"#!/usr/bin/env python3
import os, sys
box = os.environ["FAKE_BOX"]
with open(os.path.join(box, "log"), "a") as f:
    f.write("systemd-run " + " ".join(sys.argv[1:]) + "\n")
sys.exit(1)
"#;

fn write_exec(path: &Path, text: &str) {
    fs::write(path, text).unwrap();
    fs::set_permissions(path, fs::Permissions::from_mode(0o755)).unwrap();
}

/// A fake box directory with its stubs, state and a running agent.
pub struct FakeBox {
    pub dir: tempfile::TempDir,
    pub agent: Option<Child>,
    pub addr: Option<SocketAddr>,
}

impl FakeBox {
    pub fn new() -> FakeBox {
        let dir = tempfile::tempdir().unwrap();
        let p = dir.path();
        for d in [
            "bin",
            "units/system",
            "versions",
            "root/etc",
            "root/sys/fs/cgroup",
            "root/sys/class/net/rig0/device",
        ] {
            fs::create_dir_all(p.join(d)).unwrap();
        }
        fs::write(
            p.join("root/etc/passwd"),
            "root:x:0:0:root:/root:/bin/bash\n",
        )
        .unwrap();
        for (file, text) in [
            ("ifindex", "2"),
            ("carrier", "1"),
            ("carrier_changes", "1"),
            ("speed", "1000"),
            ("duplex", "full"),
        ] {
            fs::write(p.join("root/sys/class/net/rig0").join(file), text).unwrap();
        }
        write_exec(&p.join("bin").join("systemctl"), SYSTEMCTL);
        write_exec(&p.join("bin").join("systemd-run"), SYSTEMD_RUN);
        fs::write(p.join("log"), "").unwrap();
        FakeBox {
            dir,
            agent: None,
            addr: None,
        }
    }

    pub fn path(&self) -> &Path {
        self.dir.path()
    }

    /// The fake filesystem root the agent reads passwd, home and cgroup files under.
    pub fn fs_root(&self) -> std::path::PathBuf {
        self.path().join("root")
    }

    /// A login user (uid 1000) with a home on the fake root.
    pub fn add_user(&self, user: &str) {
        let r = self.fs_root();
        let mut passwd = fs::read_to_string(r.join("etc/passwd")).unwrap();
        passwd.push_str(&format!("{user}:x:1000:1000::/home/{user}:/bin/bash\n"));
        fs::write(r.join("etc/passwd"), passwd).unwrap();
        fs::create_dir_all(r.join(format!("home/{user}/.config/systemd/user"))).unwrap();
    }

    /// A user unit as setup installs it: the unit file in ~/.config/systemd/user, enabled = a
    /// graphical-session.target.wants link, running = its cgroup under the user manager is populated.
    pub fn user_unit(&self, user: &str, unit: &str, enabled: bool, running: bool) {
        let r = self.fs_root();
        let dir = r.join(format!("home/{user}/.config/systemd/user"));
        fs::write(dir.join(unit), "[Service]\nExecStart=/bin/true\n").unwrap();
        if enabled {
            let wants = dir.join("graphical-session.target.wants");
            fs::create_dir_all(&wants).unwrap();
            std::os::unix::fs::symlink(dir.join(unit), wants.join(unit)).unwrap();
        }
        let cg = r.join(format!(
            "sys/fs/cgroup/user.slice/user-1000.slice/user@1000.service/app.slice/{unit}"
        ));
        fs::create_dir_all(&cg).unwrap();
        fs::write(
            cg.join("cgroup.events"),
            format!("populated {}\nfrozen 0\n", u8::from(running)),
        )
        .unwrap();
    }

    /// Put a unit on the box (scope `system` or `user-<name>`).
    pub fn unit(&self, scope: &str, unit: &str, enabled: bool, active: &str) {
        fs::write(
            self.path().join(format!("units/{scope}/{unit}.json")),
            format!(r#"{{"enabled": {enabled}, "active": "{active}"}}"#),
        )
        .unwrap();
    }

    pub fn clear_log(&self) {
        fs::write(self.path().join("log"), "").unwrap();
    }

    /// Replace USER's UNIT cgroup.events with a FIFO nobody writes: any read of it blocks forever (a
    /// hung filesystem).
    pub fn wedge_user_unit_cgroup(&self, unit: &str) {
        let f = self.fs_root().join(format!(
            "sys/fs/cgroup/user.slice/user-1000.slice/user@1000.service/app.slice/{unit}/cgroup.events"
        ));
        fs::remove_file(&f).unwrap();
        assert!(Command::new("mkfifo").arg(&f).status().unwrap().success());
    }

    pub fn log(&self) -> Vec<String> {
        fs::read_to_string(self.path().join("log"))
            .unwrap()
            .lines()
            .map(str::to_string)
            .collect()
    }

    pub fn agent_log(&self) -> String {
        fs::read_to_string(self.path().join("agent.log")).unwrap_or_default()
    }

    /// A version command: an executable printing LINE.
    pub fn version_cmd(&self, name: &str, line: &str) -> String {
        let p = self.path().join("versions").join(name);
        write_exec(&p, &format!("#!/bin/sh\necho '{line}'\n"));
        p.display().to_string()
    }

    /// A version command that hangs for SECS seconds before it prints anything.
    pub fn version_cmd_hanging(&self, name: &str, secs: u32) -> String {
        let p = self.path().join("versions").join(name);
        write_exec(&p, &format!("#!/bin/sh\nsleep {secs}\necho 'x 1.0'\n"));
        p.display().to_string()
    }

    /// Make the stub `systemctl show` refuse every call that names UNIT (rc 1, like systemctl on a
    /// unit name it cannot take).
    pub fn refuse_unit(&self, unit: &str) {
        fs::write(self.path().join("refuse_units"), unit).unwrap();
    }

    /// Make the stub `systemctl show` sleep SECS seconds first (a stalled PID 1 / dbus).
    pub fn stall_systemctl(&self, secs: u32) {
        fs::write(self.path().join("show_sleep"), secs.to_string()).unwrap();
    }

    pub fn write_manifest(&self, json: &serde_json::Value) {
        fs::write(self.path().join("services.json"), json.to_string()).unwrap();
    }

    /// The machine identity file (`/etc/mediabox/machine.json`), raw text.
    pub fn write_identity(&self, text: &str) {
        fs::write(self.path().join("machine.json"), text).unwrap();
    }

    /// Start the agent on a free loopback port, PATH = the stubs first, logging at debug.
    pub fn start(&mut self) {
        self.start_logging("debug");
    }

    /// Start the agent with RUST_LOG = LEVEL (the unit's own level is `info`).
    pub fn start_logging(&mut self, level: &str) {
        let p = self.path().to_path_buf();
        let path = format!(
            "{}:{}",
            p.join("bin").display(),
            std::env::var("PATH").unwrap_or_default()
        );
        let log = fs::File::create(p.join("agent.log")).unwrap();
        let mut child = Command::new(env!("CARGO_BIN_EXE_mediabox-status"))
            .args(["--listen", "127.0.0.1:0", "--manifest"])
            .arg(p.join("services.json"))
            .arg("--identity")
            .arg(p.join("machine.json"))
            .env("PATH", path)
            .env("FAKE_BOX", &p)
            .env("MEDIABOX_FS_ROOT", p.join("root"))
            .env("RUST_LOG", level)
            .stdin(Stdio::null())
            .stdout(Stdio::piped())
            .stderr(Stdio::from(log))
            .spawn()
            .unwrap();
        let mut line = String::new();
        BufReader::new(child.stdout.take().unwrap())
            .read_line(&mut line)
            .unwrap();
        let addr = line
            .trim()
            .strip_prefix("mediabox-status listening on ")
            .unwrap_or_else(|| panic!("no listening line: {line:?} / {}", self.agent_log()))
            .parse()
            .unwrap();
        self.addr = Some(addr);
        self.agent = Some(child);
    }

    pub fn get(&self, path: &str) -> (u16, serde_json::Value) {
        http(self.addr.unwrap(), "GET", path, &[], "").0
    }

    pub fn put(&self, path: &str, headers: &[&str], body: &str) -> (u16, serde_json::Value) {
        http(self.addr.unwrap(), "PUT", path, headers, body).0
    }

    /// A GET's status, JSON body and raw response head (for its headers).
    pub fn get_with_head(&self, path: &str) -> ((u16, serde_json::Value), String) {
        http(self.addr.unwrap(), "GET", path, &[], "")
    }
}

impl Drop for FakeBox {
    fn drop(&mut self) {
        if let Some(mut c) = self.agent.take() {
            // SIGTERM first: the agent's own graceful stop (and, under cargo llvm-cov, the spawned
            // binary's coverage profile is written only on a clean exit). SIGKILL after 5 s.
            let _ = Command::new("kill")
                .args(["-TERM", &c.id().to_string()])
                .status();
            let t0 = Instant::now();
            while matches!(c.try_wait(), Ok(None)) && t0.elapsed() < Duration::from_secs(5) {
                std::thread::sleep(Duration::from_millis(20));
            }
            let _ = c.kill();
            let _ = c.wait();
        }
    }
}

/// One HTTP/1.0 request; ((status, JSON body), the response head).
pub fn http(
    addr: SocketAddr,
    method: &str,
    path: &str,
    headers: &[&str],
    body: &str,
) -> ((u16, serde_json::Value), String) {
    let mut s = TcpStream::connect(addr).unwrap();
    s.set_read_timeout(Some(Duration::from_secs(30))).unwrap();
    let mut req = format!("{method} {path} HTTP/1.0\r\nHost: {addr}\r\n");
    for h in headers {
        req.push_str(h);
        req.push_str("\r\n");
    }
    if !body.is_empty() || method == "PUT" {
        req.push_str("Content-Type: application/json\r\n");
        req.push_str(&format!("Content-Length: {}\r\n", body.len()));
    }
    req.push_str("\r\n");
    req.push_str(body);
    s.write_all(req.as_bytes()).unwrap();
    let mut resp = Vec::new();
    s.read_to_end(&mut resp).unwrap();
    let text = String::from_utf8_lossy(&resp).into_owned();
    let (head, body) = text.split_once("\r\n\r\n").expect("an HTTP response");
    let code: u16 = head.split_whitespace().nth(1).unwrap().parse().unwrap();
    let json = serde_json::from_str(body).unwrap_or(serde_json::Value::Null);
    ((code, json), head.to_string())
}

/// A service's own status endpoint: serves BODY at every path on a free loopback port.
pub fn status_server(body: &'static str) -> SocketAddr {
    let l = TcpListener::bind("127.0.0.1:0").unwrap();
    let addr = l.local_addr().unwrap();
    std::thread::spawn(move || {
        for s in l.incoming() {
            let Ok(mut s) = s else { continue };
            let mut buf = [0u8; 4096];
            let mut got = Vec::new();
            while !got.windows(4).any(|w| w == b"\r\n\r\n") {
                match s.read(&mut buf) {
                    Ok(0) | Err(_) => break,
                    Ok(n) => got.extend_from_slice(&buf[..n]),
                }
            }
            let resp = format!(
                "HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{body}",
                body.len()
            );
            let _ = s.write_all(resp.as_bytes());
        }
    });
    addr
}

/// A reader that gives up: sends a GET, waits at most WAIT for an answer, then hangs up (a poller
/// with a short timeout, `curl --max-time`). True when it got an answer in time.
pub fn get_and_hang_up(addr: SocketAddr, path: &str, wait: Duration) -> bool {
    let mut s = TcpStream::connect(addr).unwrap();
    s.set_read_timeout(Some(wait)).unwrap();
    s.write_all(format!("GET {path} HTTP/1.0\r\nHost: {addr}\r\n\r\n").as_bytes())
        .unwrap();
    let mut buf = [0u8; 64];
    matches!(s.read(&mut buf), Ok(n) if n > 0)
}

/// A service whose status port accepts and never answers.
pub fn silent_server() -> SocketAddr {
    let l = TcpListener::bind("127.0.0.1:0").unwrap();
    let addr = l.local_addr().unwrap();
    std::thread::spawn(move || {
        let mut held = Vec::new();
        for s in l.incoming().flatten() {
            held.push(s);
        }
    });
    addr
}

/// A port nothing listens on.
pub fn closed_port() -> u16 {
    TcpListener::bind("127.0.0.1:0")
        .unwrap()
        .local_addr()
        .unwrap()
        .port()
}
