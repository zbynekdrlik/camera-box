//! A fake media box for the integration tests: stub `systemctl`, `mount`, `findmnt`, `sync`, `ip` and
//! `getent` executables first on the agent's PATH, sharing ONE state directory. The agent really runs
//! (`CARGO_BIN_EXE_mediabox-status` on a free port) and really execs the stubs.
//!
//! State (`FAKE_BOX`):
//! - `root` = `ro` | `rw`; the directories under `rootfs/` (the system control dir, the users' homes)
//!   are made read-only (0555) while the root is `ro`, so a file write outside the rw window FAILS
//!   like it would on a read-only root;
//! - `units/<scope>/<unit>.json` = `{"enabled": bool, "active": "..."}` (scope `system` or
//!   `user-<name>`); no file = `LoadState=not-found`;
//! - a mask is what the agent writes: a `/dev/null` link in the scope's control directory. The unit-file
//!   state reads it from disk at once; the manager's `LoadState=masked` (and the refusal of a start)
//!   only after a `daemon-reload` (`loaded_masks/`), like systemd;
//! - `knobs/<name>` files inject failures: `rw_refuse`, `ro_busy`, `ro_lies`, `findmnt_fail`,
//!   `findmnt_rc` (prints the mode, exits 1), `<verb>_sleep` (seconds, e.g. `stop_sleep`),
//!   `fail-<verb>`, `noop-<verb>` (rc 0, nothing changed), `rw_lies` (the rw remount lands but
//!   exits 32), `fuser_out` (what the stub `fuser -vm /` prints on stderr);
//! - `log`: one line per stub call, `<tool> <args> root=<mode>`.
#![allow(dead_code)]

use std::fs;
use std::io::{BufRead, BufReader, Read, Write};
use std::net::{SocketAddr, TcpListener, TcpStream};
use std::os::unix::fs::PermissionsExt;
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::time::{Duration, Instant};

pub const TOKEN: &str = "rig-token-0123456789abcdef";

const SYSTEMCTL: &str = r#"#!/usr/bin/env python3
import json, os, sys, time
box = os.environ["FAKE_BOX"]
args = sys.argv[1:]
root = open(os.path.join(box, "root")).read().strip()
with open(os.path.join(box, "log"), "a") as f:
    f.write("systemctl " + " ".join(args) + " root=" + root + "\n")
user = None
scope = "system"
if args[:2] == ["--user", "-M"]:
    user = args[2].rstrip("@")
    scope = "user-" + user
    args = args[3:]
verb = args[0]
rest = [a for a in args[1:] if not a.startswith("-")]


def knob(name):
    return os.path.exists(os.path.join(box, "knobs", name))


def fail(msg, rc=1):
    sys.stderr.write(msg + "\n")
    sys.exit(rc)


def control_dir():
    if user is None:
        return os.path.join(box, "rootfs", "etc", "systemd", "system.control")
    return os.path.join(box, "rootfs", "home", user, ".config", "systemd", "user.control")


def unit_file(u):
    return os.path.join(box, "units", scope, u + ".json")


def masked_on_disk(u):
    p = os.path.join(control_dir(), u)
    return os.path.islink(p) and os.readlink(p) == "/dev/null"


def loaded_masked(u):
    return os.path.exists(os.path.join(box, "loaded_masks", scope, u))


if knob("fail-" + verb):
    fail("Failed to " + verb + ": injected failure")
if knob("noop-" + verb):
    sys.exit(0)
if verb == "show":
    props = args[args.index("-p") + 1].split(",")
    u = args[-1]
    if not os.path.exists(unit_file(u)):
        vals = {"LoadState": "not-found", "ActiveState": "inactive", "UnitFileState": ""}
    else:
        d = json.load(open(unit_file(u)))
        if masked_on_disk(u):
            ufs = "masked"
        else:
            ufs = "enabled" if d["enabled"] else "disabled"
        vals = {"LoadState": "masked" if loaded_masked(u) else "loaded",
                "ActiveState": d["active"], "UnitFileState": ufs}
    for p in props:
        print(p + "=" + vals.get(p, ""))
    sys.exit(0)
if verb == "daemon-reload":
    d = os.path.join(box, "loaded_masks", scope)
    os.makedirs(d, exist_ok=True)
    for f in os.listdir(d):
        os.remove(os.path.join(d, f))
    cd = control_dir()
    if os.path.isdir(cd):
        for u in os.listdir(cd):
            if masked_on_disk(u):
                open(os.path.join(d, u), "w").close()
    sys.exit(0)
u = rest[0]
if not os.path.exists(unit_file(u)):
    fail("Failed to " + verb + " " + u + ": Unit " + u + " not found.", 5)
d = json.load(open(unit_file(u)))
p = os.path.join(box, "knobs", verb + "_sleep")
if os.path.exists(p):
    time.sleep(float(open(p).read().strip()))
if verb in ("enable", "disable", "unmask"):
    if root == "ro":
        fail("Failed to " + verb + " unit: Read-only file system")
    if verb == "enable":
        if masked_on_disk(u):
            fail("Failed to enable unit: Unit file " + u + " is masked.")
        d["enabled"] = True
    elif verb == "disable":
        d["enabled"] = False
elif verb == "stop":
    d["active"] = "inactive"
elif verb == "start":
    if loaded_masked(u):
        fail("Failed to start " + u + ": Unit " + u + " is masked.")
    d["active"] = "active"
else:
    fail("fake systemctl: unknown verb " + verb)
json.dump(d, open(unit_file(u), "w"))
"#;

const MOUNT: &str = r#"#!/usr/bin/env python3
import os, sys
box = os.environ["FAKE_BOX"]
args = " ".join(sys.argv[1:])
root = open(os.path.join(box, "root")).read().strip()
with open(os.path.join(box, "log"), "a") as f:
    f.write("mount " + args + " root=" + root + "\n")


def knob(name):
    return os.path.exists(os.path.join(box, "knobs", name))


def set_root(mode):
    open(os.path.join(box, "root"), "w").write(mode + "\n")
    for dirpath, dirnames, _ in os.walk(os.path.join(box, "rootfs")):
        os.chmod(dirpath, 0o755 if mode == "rw" else 0o555)


if args == "-o remount,rw /":
    if knob("rw_refuse"):
        sys.stderr.write("mount: /: cannot remount read-write, is write-protected.\n")
        sys.exit(32)
    set_root("rw")
    if knob("rw_lies"):
        sys.stderr.write("mount: /: timed out\n")
        sys.exit(32)
elif args == "-o remount,ro /":
    if knob("ro_busy"):
        sys.stderr.write("mount: /: mount point is busy.\n")
        sys.exit(32)
    if knob("ro_lies"):
        sys.exit(0)
    set_root("ro")
else:
    sys.stderr.write("fake mount: unexpected " + args + "\n")
    sys.exit(1)
"#;

const FINDMNT: &str = r#"#!/usr/bin/env python3
import os, sys
box = os.environ["FAKE_BOX"]
root = open(os.path.join(box, "root")).read().strip()
with open(os.path.join(box, "log"), "a") as f:
    f.write("findmnt " + " ".join(sys.argv[1:]) + " root=" + root + "\n")
if os.path.exists(os.path.join(box, "knobs", "findmnt_fail")):
    sys.exit(1)
print(root + ",relatime")
if os.path.exists(os.path.join(box, "knobs", "findmnt_rc")):
    sys.exit(1)
"#;

const SYNC: &str = r#"#!/usr/bin/env python3
import os, sys
box = os.environ["FAKE_BOX"]
root = open(os.path.join(box, "root")).read().strip()
with open(os.path.join(box, "log"), "a") as f:
    f.write("sync " + " ".join(sys.argv[1:]) + " root=" + root + "\n")
"#;

const FUSER: &str = r#"#!/usr/bin/env python3
import os, sys
box = os.environ["FAKE_BOX"]
p = os.path.join(box, "knobs", "fuser_out")
if not os.path.exists(p):
    sys.exit(1)
sys.stderr.write(open(p).read())
"#;

const IP: &str = r#"#!/usr/bin/env python3
import os, sys
box = os.environ["FAKE_BOX"]
if sys.argv[1:] != ["-j", "addr", "show"]:
    sys.stderr.write("fake ip: unexpected " + " ".join(sys.argv[1:]) + "\n")
    sys.exit(1)
sys.stdout.write(open(os.path.join(box, "ip.json")).read())
"#;

const GETENT: &str = r#"#!/usr/bin/env python3
import os, sys
box = os.environ["FAKE_BOX"]
if len(sys.argv) != 3 or sys.argv[1] != "passwd":
    sys.exit(1)
user = sys.argv[2]
if not os.path.isdir(os.path.join(box, "rootfs", "home", user)):
    sys.exit(2)
print("%s:x:%d:%d::%s:/bin/bash" % (user, os.getuid(), os.getgid(),
                                    os.path.join(box, "rootfs", "home", user)))
"#;

pub const IP_JSON: &str = r#"[
 {"ifindex":1,"ifname":"lo","addr_info":[{"family":"inet","local":"127.0.0.1","prefixlen":8,"scope":"host"}]},
 {"ifindex":2,"ifname":"enp1s0","addr_info":[{"family":"inet","local":"10.77.9.65","prefixlen":23,"scope":"global"}]},
 {"ifindex":3,"ifname":"rig0.70","addr_info":[{"family":"inet","local":"10.77.7.115","prefixlen":24,"scope":"global"}]}
]"#;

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
            "knobs",
            "units/system",
            "loaded_masks/system",
            "rootfs/etc/systemd",
            "versions",
        ] {
            fs::create_dir_all(p.join(d)).unwrap();
        }
        for (name, text) in [
            ("systemctl", SYSTEMCTL),
            ("mount", MOUNT),
            ("findmnt", FINDMNT),
            ("sync", SYNC),
            ("ip", IP),
            ("getent", GETENT),
            ("fuser", FUSER),
        ] {
            write_exec(&p.join("bin").join(name), text);
        }
        fs::write(p.join("root"), "rw\n").unwrap();
        fs::write(p.join("log"), "").unwrap();
        fs::write(p.join("ip.json"), IP_JSON).unwrap();
        let tok = p.join("switch-token");
        fs::write(&tok, format!("{TOKEN}\n")).unwrap();
        fs::set_permissions(&tok, fs::Permissions::from_mode(0o600)).unwrap();
        FakeBox {
            dir,
            agent: None,
            addr: None,
        }
    }

    pub fn path(&self) -> &Path {
        self.dir.path()
    }

    pub fn control_dir(&self) -> PathBuf {
        self.path().join("rootfs/etc/systemd/system.control")
    }

    pub fn user_control_dir(&self, user: &str) -> PathBuf {
        self.path()
            .join(format!("rootfs/home/{user}/.config/systemd/user.control"))
    }

    /// A user with a home on the fake root (for a user-scope service).
    pub fn add_user(&self, user: &str) {
        fs::create_dir_all(
            self.path()
                .join(format!("rootfs/home/{user}/.config/systemd/user")),
        )
        .unwrap();
        fs::create_dir_all(self.path().join(format!("units/user-{user}"))).unwrap();
        fs::create_dir_all(self.path().join(format!("loaded_masks/user-{user}"))).unwrap();
    }

    /// Put a unit on the box (scope `system` or `user-<name>`).
    pub fn unit(&self, scope: &str, unit: &str, enabled: bool, active: &str) {
        fs::write(
            self.path().join(format!("units/{scope}/{unit}.json")),
            format!(r#"{{"enabled": {enabled}, "active": "{active}"}}"#),
        )
        .unwrap();
    }

    pub fn unit_json(&self, scope: &str, unit: &str) -> serde_json::Value {
        serde_json::from_str(
            &fs::read_to_string(self.path().join(format!("units/{scope}/{unit}.json"))).unwrap(),
        )
        .unwrap()
    }

    /// Pre-mask a unit the way the agent does (link + loaded by a reload).
    pub fn masked(&self, control: &Path, scope: &str, unit: &str) {
        fs::create_dir_all(control).unwrap();
        std::os::unix::fs::symlink("/dev/null", control.join(unit)).unwrap();
        fs::write(self.path().join(format!("loaded_masks/{scope}/{unit}")), "").unwrap();
    }

    /// Set the root mode (and the rootfs directories' writability with it).
    pub fn set_root(&self, mode: &str) {
        fs::write(self.path().join("root"), format!("{mode}\n")).unwrap();
        let perm = if mode == "rw" { 0o755 } else { 0o555 };
        let mut stack = vec![self.path().join("rootfs")];
        while let Some(d) = stack.pop() {
            for e in fs::read_dir(&d).unwrap() {
                let e = e.unwrap();
                if e.file_type().unwrap().is_dir() {
                    stack.push(e.path());
                }
            }
            fs::set_permissions(&d, fs::Permissions::from_mode(perm)).unwrap();
        }
    }

    pub fn root(&self) -> String {
        fs::read_to_string(self.path().join("root"))
            .unwrap()
            .trim()
            .to_string()
    }

    pub fn knob(&self, name: &str, value: &str) {
        fs::write(self.path().join("knobs").join(name), value).unwrap();
    }

    pub fn log(&self) -> Vec<String> {
        fs::read_to_string(self.path().join("log"))
            .unwrap()
            .lines()
            .map(str::to_string)
            .collect()
    }

    /// The log without the read-only calls (show / findmnt / ip).
    pub fn changes(&self) -> Vec<String> {
        self.log()
            .into_iter()
            .filter(|l| !l.contains(" show -p ") && !l.starts_with("findmnt "))
            .collect()
    }

    pub fn clear_log(&self) {
        fs::write(self.path().join("log"), "").unwrap();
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

    pub fn write_manifest(&self, json: &serde_json::Value) {
        fs::write(self.path().join("services.json"), json.to_string()).unwrap();
    }

    /// Start the agent on a free loopback port, PATH = the stubs first.
    pub fn start(&mut self) {
        let p = self.path().to_path_buf();
        // Fixed under rootfs so the root mode governs it; created before any read-only setting.
        let path = format!(
            "{}:{}",
            p.join("bin").display(),
            std::env::var("PATH").unwrap_or_default()
        );
        let log = fs::File::create(p.join("agent.log")).unwrap();
        let mut child = Command::new(env!("CARGO_BIN_EXE_mediabox-status"))
            .args(["--listen", "127.0.0.1:0", "--manifest"])
            .arg(p.join("services.json"))
            .arg("--token-file")
            .arg(p.join("switch-token"))
            .arg("--system-control-dir")
            .arg(self.control_dir())
            .env("PATH", path)
            .env("FAKE_BOX", &p)
            .env("RUST_LOG", "debug")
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
        http(self.addr.unwrap(), "GET", path, &[], "")
    }

    pub fn put(&self, path: &str, token: Option<&str>, body: &str) -> (u16, serde_json::Value) {
        let auth = token.map(|t| format!("Authorization: Bearer {t}"));
        let headers: Vec<&str> = auth.iter().map(String::as_str).collect();
        http(self.addr.unwrap(), "PUT", path, &headers, body)
    }

    /// Wait until a log line contains NEEDLE.
    pub fn wait_log(&self, needle: &str) {
        let t0 = Instant::now();
        while !self.log().iter().any(|l| l.contains(needle)) {
            assert!(
                t0.elapsed() < Duration::from_secs(10),
                "no {needle:?} in {:?}",
                self.log()
            );
            std::thread::sleep(Duration::from_millis(20));
        }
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
        // Make every directory writable again so the temp dir can be removed.
        self.set_root("rw");
    }
}

/// One HTTP/1.0 request; (status, JSON body).
pub fn http(
    addr: SocketAddr,
    method: &str,
    path: &str,
    headers: &[&str],
    body: &str,
) -> (u16, serde_json::Value) {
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
    (code, json)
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

/// A port nothing listens on.
pub fn closed_port() -> u16 {
    TcpListener::bind("127.0.0.1:0")
        .unwrap()
        .local_addr()
        .unwrap()
        .port()
}
