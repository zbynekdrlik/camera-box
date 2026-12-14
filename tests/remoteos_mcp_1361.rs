//! issue 1361 (slice: the fresh-install gaps, design comment 5830231872), G2 -- the ONE shared
//! RemoteOS MCP installer `scripts/lib/remoteos-mcp.sh`, used by setup-imag step 23 and setup-device
//! STEP 17b: the project's GitHub API tarball (the GH token on curl's STDIN, never argv)
//! pip-installed into `/opt/remoteos-mcp-venv`, the live strih-snv unit shape with the key in a 0600
//! EnvironmentFile, idempotent.
//!
//! issue 1479 (owner 14.12.2026, zbynekdrlik/remoteos-mcp#174): on the four OBS boxes remoteos-mcp
//! installs, keys and upgrades its agent itself, so setup-strih step 10 and verify-strih item 8 only
//! READ it through `remoteos_mcp_owned_verdict` (active, `/health` "status":"ok" + its version,
//! unauthenticated `/mcp` refused) -- the section headed "issue 1479" below.
//!
//! G1 lives in `tests/obs_box_baseline_1357.rs`; G3 + G4 in `tests/fresh_install_gaps_1361.rs`.
//!
//! Tier-0: sourced bash + PATH stubs (curl / apt-get / systemctl) + a fake venv, no root, no
//! network, no rig.

use std::fs;
use std::path::{Path, PathBuf};
use std::process::Command;

fn root() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR"))
}

fn read(rel: &str) -> String {
    let p = root().join(rel);
    fs::read_to_string(&p).unwrap_or_else(|e| panic!("issue 1361: read {}: {e}", p.display()))
}

const REMOTEOS_LIB: &str = "scripts/lib/remoteos-mcp.sh";

/// Source `lib` under the callers' strict mode and run `body` with `env`. (exit, stdout, stderr)
fn run(lib: &str, env: &[(&str, &str)], body: &str) -> (i32, String, String) {
    let harness = format!("set -euo pipefail\n. \"$LIB\"\n{body}");
    let mut cmd = Command::new("bash");
    cmd.arg("-c").arg(&harness).env("LIB", root().join(lib));
    for (k, v) in env {
        cmd.env(k, v);
    }
    let out = cmd.output().expect("run bash harness");
    (
        out.status.code().unwrap_or(-1),
        String::from_utf8_lossy(&out.stdout).into_owned(),
        String::from_utf8_lossy(&out.stderr).into_owned(),
    )
}

fn write_exec(path: &Path, text: &str) {
    use std::os::unix::fs::PermissionsExt;
    fs::write(path, text).unwrap();
    fs::set_permissions(path, fs::Permissions::from_mode(0o755)).unwrap();
}

fn on_code_line(body: &str, needle: &str) -> bool {
    body.lines()
        .any(|l| l.contains(needle) && !l.trim_start().starts_with('#'))
}

fn whoami() -> String {
    let out = Command::new("id").arg("-un").output().expect("id -un");
    String::from_utf8_lossy(&out.stdout).trim().to_string()
}

fn uid() -> String {
    let out = Command::new("id").arg("-u").output().expect("id -u");
    String::from_utf8_lossy(&out.stdout).trim().to_string()
}

// ------------------------------------------------------------------------------------------------
// G2 -- the shared remoteos-mcp installer: pure helpers
// ------------------------------------------------------------------------------------------------

#[test]
fn remoteos_lib_is_source_only_and_defines_its_api() {
    let (c, out, err) = run(
        REMOTEOS_LIB,
        &[],
        "for f in remoteos_mcp_install remoteos_mcp_verdict remoteos_mcp_unit_text \
         remoteos_mcp_env_text remoteos_mcp_config_json remoteos_mcp_resolve_key \
         remoteos_mcp_key_ok remoteos_mcp_key_from_config_text remoteos_mcp_key_from_unit_text \
         remoteos_mcp_fetch_source remoteos_mcp_source_url remoteos_mcp_venv_dir \
         remoteos_mcp_owned_verdict remoteos_mcp_health_body remoteos_mcp_unauth_code; do \
           type -t \"$f\" >/dev/null || echo \"MISSING $f\"; done",
    );
    assert_eq!(c, 0, "stderr={err}");
    assert!(out.is_empty(), "every function must be defined: {out}");
    assert!(err.is_empty(), "sourcing must be silent: {err}");
}

/// The desktop unit is the live strih-snv unit (read 25.9.2026) with ONE change: the key moved out of
/// the world-readable ExecStart into a 0600 EnvironmentFile (remoteos reads REMOTEOS_AUTH_KEY).
#[test]
fn remoteos_desktop_unit_is_the_live_strih_lx_shape_with_the_key_moved_out() {
    let (c, out, err) = run(
        REMOTEOS_LIB,
        &[],
        "remoteos_mcp_unit_text newlevel 1000 desktop",
    );
    assert_eq!(c, 0, "stderr={err}");
    let want = "[Unit]
Description=RemoteOS MCP control agent (camera-box scripts/lib/remoteos-mcp.sh, venv)
After=network.target graphical-session.target
Wants=network.target
[Service]
Type=simple
User=newlevel
Environment=DISPLAY=:0
Environment=XDG_RUNTIME_DIR=/run/user/1000
EnvironmentFile=/etc/remoteos-mcp/remoteos-mcp.env
ExecStart=/opt/remoteos-mcp-venv/bin/python -m remoteos --transport streamable-http --enable-all --host 0.0.0.0 --port 8092
Restart=always
RestartSec=5
StandardOutput=journal
StandardError=journal
[Install]
WantedBy=multi-user.target
";
    assert_eq!(out, want);
}

#[test]
fn remoteos_headless_unit_runs_as_root_without_a_display() {
    let (c, out, err) = run(REMOTEOS_LIB, &[], "remoteos_mcp_unit_text root 0 headless");
    assert_eq!(c, 0, "stderr={err}");
    assert!(out.contains("User=root\n"), "{out}");
    assert!(out.contains("After=network.target\n"), "{out}");
    assert!(
        !out.contains("DISPLAY") && !out.contains("XDG_RUNTIME_DIR") && !out.contains("graphical"),
        "{out}"
    );
    assert!(
        out.contains("EnvironmentFile=/etc/remoteos-mcp/remoteos-mcp.env\n"),
        "{out}"
    );
    assert!(!out.contains("--auth-key"), "{out}");
}

#[test]
fn remoteos_unit_text_refuses_bad_arguments() {
    for bad in [
        "remoteos_mcp_unit_text newlevel 1000 gui",
        "remoteos_mcp_unit_text '' 1000 desktop",
        "remoteos_mcp_unit_text 'a b' 1000 desktop",
        "remoteos_mcp_unit_text newlevel x1 desktop",
        "remoteos_mcp_unit_text newlevel '' headless",
    ] {
        let (c, out, _e) = run(REMOTEOS_LIB, &[], bad);
        assert_ne!(c, 0, "`{bad}` must refuse");
        assert!(out.is_empty(), "`{bad}` must print no unit: {out}");
    }
}

#[test]
fn remoteos_paths_follow_their_overrides() {
    let (c, out, err) = run(
        REMOTEOS_LIB,
        &[
            ("REMOTEOS_MCP_VENV", "/x/venv"),
            ("REMOTEOS_MCP_CONFIG_DIR", "/x/etc"),
        ],
        "remoteos_mcp_unit_text root 0 headless",
    );
    assert_eq!(c, 0, "stderr={err}");
    assert!(
        out.contains("ExecStart=/x/venv/bin/python -m remoteos "),
        "{out}"
    );
    assert!(
        out.contains("EnvironmentFile=/x/etc/remoteos-mcp.env\n"),
        "{out}"
    );
}

/// Review round 1: the source is PINNED to the commit the live strih-snv venv runs (pin-not-latest,
/// like the Downstream Keyer), so a deploy never silently installs whatever upstream `main` is.
#[test]
fn remoteos_source_is_the_github_api_tarball_of_the_pinned_commit() {
    let (_c, out, _e) = run(REMOTEOS_LIB, &[], "remoteos_mcp_source_url");
    assert_eq!(
        out,
        "https://api.github.com/repos/zbynekdrlik/remoteos-mcp/tarball/8b4ce58dbed08c366ecbd50a32ff66213b77a9ba"
    );
    let (_c, out, _e) = run(
        REMOTEOS_LIB,
        &[("REMOTEOS_MCP_REF", "v1.2")],
        "remoteos_mcp_source_url",
    );
    assert!(out.ends_with("/tarball/v1.2"), "{out}");
}

#[test]
fn remoteos_key_files_carry_the_key_in_the_upstream_shapes() {
    let (_c, out, _e) = run(REMOTEOS_LIB, &[], "remoteos_mcp_env_text abcDEF123");
    assert_eq!(out, "REMOTEOS_AUTH_KEY=abcDEF123\n");
    let (_c, out, _e) = run(REMOTEOS_LIB, &[], "remoteos_mcp_config_json abcDEF123");
    assert_eq!(
        out,
        "{\n  \"port\": 8092,\n  \"auth_key\": \"abcDEF123\",\n  \"host\": \"0.0.0.0\"\n}\n"
    );
}

#[test]
fn remoteos_key_is_read_back_from_config_json_and_a_legacy_unit() {
    let (_c, out, _e) = run(
        REMOTEOS_LIB,
        &[(
            "T",
            "{\n  \"port\": 8092,\n  \"auth_key\": \"Key42abc\",\n  \"host\": \"0.0.0.0\"\n}\n",
        )],
        "remoteos_mcp_key_from_config_text \"$T\"",
    );
    assert_eq!(out, "Key42abc");
    let (c, out, _e) = run(
        REMOTEOS_LIB,
        &[("T", "not json")],
        "remoteos_mcp_key_from_config_text \"$T\"",
    );
    assert_eq!((c, out.as_str()), (0, ""));
    let (_c, out, _e) = run(
        REMOTEOS_LIB,
        &[(
            "T",
            "[Service]\nExecStart=/opt/remoteos-mcp-venv/bin/python -m remoteos --transport streamable-http --enable-all --host 0.0.0.0 --port 8092 --auth-key LegacyKey9\nRestart=always\n",
        )],
        "remoteos_mcp_key_from_unit_text \"$T\"",
    );
    assert_eq!(out, "LegacyKey9");
    let (c, out, _e) = run(
        REMOTEOS_LIB,
        &[("T", "[Service]\nExecStart=/x -m remoteos\n")],
        "remoteos_mcp_key_from_unit_text \"$T\"",
    );
    assert_eq!((c, out.as_str()), (0, ""));
}

/// The key order (review round 1): REMOTEOS_MCP_AUTH_KEY, else a legacy unit's `--auth-key` (the key
/// the RUNNING service accepts, the one dev1's .mcp.json holds), else the EnvironmentFile, else
/// config.json, else nothing (the caller generates). A bad env key refuses; a bad on-box key is skipped.
#[test]
fn remoteos_key_resolution_order() {
    let cases: [(&str, i32, &str); 7] = [
        (
            "remoteos_mcp_resolve_key EnvKey1 UnitKey2 EfKey3 CfgKey4",
            0,
            "EnvKey1",
        ),
        (
            "remoteos_mcp_resolve_key '' UnitKey2 EfKey3 CfgKey4",
            0,
            "UnitKey2",
        ),
        ("remoteos_mcp_resolve_key '' '' EfKey3 CfgKey4", 0, "EfKey3"),
        ("remoteos_mcp_resolve_key '' '' '' CfgKey4", 0, "CfgKey4"),
        (
            "remoteos_mcp_resolve_key '' 'bad key!' '' CfgKey4",
            0,
            "CfgKey4",
        ),
        ("remoteos_mcp_resolve_key '' '' '' ''", 0, ""),
        ("remoteos_mcp_resolve_key 'bad$key' UnitKey2 '' ''", 2, ""),
    ];
    for (body, want_rc, want_out) in cases {
        let (c, out, _e) = run(REMOTEOS_LIB, &[], body);
        assert_eq!((c, out.as_str()), (want_rc, want_out), "`{body}`");
    }
}

#[test]
fn remoteos_key_is_read_back_from_the_environment_file() {
    let (_c, out, _e) = run(
        REMOTEOS_LIB,
        &[("T", "REMOTEOS_AUTH_KEY=EfKey3\n")],
        "remoteos_mcp_key_from_env_text \"$T\"",
    );
    assert_eq!(out, "EfKey3");
    let (c, out, _e) = run(
        REMOTEOS_LIB,
        &[("T", "OTHER=1\n")],
        "remoteos_mcp_key_from_env_text \"$T\"",
    );
    assert_eq!((c, out.as_str()), (0, ""));
}

// ------------------------------------------------------------------------------------------------
// G2 -- the orchestrator, end to end on stubs
// ------------------------------------------------------------------------------------------------

const CURL_STUB: &str = r#"#!/bin/bash
out=""; url=""; hstdin=0
args=("$@")
for ((i = 0; i < ${#args[@]}; i++)); do
  case "${args[$i]}" in
    -o) out="${args[$((i + 1))]}" ;;
    -H) if [ "${args[$((i + 1))]}" = "@-" ]; then hstdin=1; fi ;;
    http*) url="${args[$i]}" ;;
  esac
done
echo "CURL_ARGV: $*" >> "$STUB_LOG"
if [ "$hstdin" = 1 ]; then echo "CURL_STDIN: $(cat)" >> "$STUB_LOG"; fi
case " $* " in
  *" -w "*) printf '%s' "${FAKE_UNAUTH_CODE:-401}"; exit 0 ;;
esac
case "$url" in
  */tarball/*)
    if [ "${FAKE_CURL_FAIL:-0}" = 1 ]; then exit 22; fi
    cp "$FAKE_TARBALL" "$out"
    ;;
  *.deb)
    if [ "${FAKE_CURL_FAIL:-0}" = 1 ]; then exit 22; fi
    cp "$FAKE_DEB" "$out"
    ;;
esac
exit 0
"#;

const LOG_STUB: &str = r#"#!/bin/bash
echo "$(basename "$0"): $*" >> "$STUB_LOG"
if [ "$(basename "$0")" = systemctl ] && [ "${1:-}" = is-enabled ]; then echo "${FAKE_ENABLED:-enabled}"; fi
exit 0
"#;

/// The fake venv python: `-c 'import remoteos'` succeeds once pip ran (or `.importable` exists).
const VENV_PYTHON_STUB: &str = r#"#!/bin/bash
here="$(cd "$(dirname "$0")/.." && pwd)"
if [ "${1:-}" = -m ] && [ "${2:-}" = pip ]; then
  # pip runs under an env ALLOWLIST, so log next to the rig and read the failure flag from a file.
  log="$here/../stub.log"
  echo "PIP: ${PIP_CONSTRAINT:-} $*" >> "$log"
  echo "PIPENV: GH=${GH_TOKEN:-unset} KEY=${REMOTEOS_MCP_AUTH_KEY:-unset} CAM=${CAM_PW:-unset} STUB=${STUB_LOG:-unset}" >> "$log"
  echo "PIPPASS: PROXY=${HTTPS_PROXY:-unset} ALL=${ALL_PROXY:-unset} INDEX=${PIP_INDEX_URL:-unset} CERT=${PIP_CERT:-unset} CA=${CURL_CA_BUNDLE:-unset} HOME=${HOME:-unset}" >> "$log"
  if [ -f "$here/.pip-fail" ]; then exit 1; fi
  touch "$here/.importable"
  exit 0
fi
if [ "${1:-}" = -c ] && [ "${2:-}" = 'import remoteos' ]; then
  [ -f "$here/.importable" ]
  exit $?
fi
exit 0
"#;

struct Rig {
    _dir: tempfile::TempDir,
    base: PathBuf,
}

impl Rig {
    fn new() -> Rig {
        let dir = tempfile::tempdir().unwrap();
        let base = dir.path().to_path_buf();
        let bin = base.join("bin");
        fs::create_dir_all(&bin).unwrap();
        write_exec(&bin.join("curl"), CURL_STUB);
        for tool in ["apt-get", "systemctl"] {
            write_exec(&bin.join(tool), LOG_STUB);
        }
        let venv_bin = base.join("venv/bin");
        fs::create_dir_all(&venv_bin).unwrap();
        write_exec(&venv_bin.join("python"), VENV_PYTHON_STUB);
        fs::create_dir_all(base.join("etc")).unwrap();
        fs::create_dir_all(base.join("units")).unwrap();
        fs::create_dir_all(base.join("tmp")).unwrap();
        // The source tarball: one top dir that carries the commit, like the real API tarball.
        let src = base.join("srcbuild/zbynekdrlik-remoteos-mcp-abc1234");
        fs::create_dir_all(&src).unwrap();
        fs::write(
            src.join("pyproject.toml"),
            "[project]\nname = \"remoteos-mcp\"\n",
        )
        .unwrap();
        fs::write(src.join("constraints.txt"), "fastmcp==4.0.3\n").unwrap();
        let st = Command::new("tar")
            .arg("-czf")
            .arg(base.join("src.tgz"))
            .arg("-C")
            .arg(base.join("srcbuild"))
            .arg("zbynekdrlik-remoteos-mcp-abc1234")
            .status()
            .unwrap();
        assert!(st.success());
        fs::write(base.join("stub.log"), "").unwrap();
        Rig { _dir: dir, base }
    }

    fn env(&self) -> Vec<(String, String)> {
        let b = |p: &str| self.base.join(p).display().to_string();
        vec![
            (
                "PATH".into(),
                format!("{}:{}", b("bin"), std::env::var("PATH").unwrap()),
            ),
            ("STUB_LOG".into(), b("stub.log")),
            ("FAKE_TARBALL".into(), b("src.tgz")),
            ("REMOTEOS_MCP_VENV".into(), b("venv")),
            ("REMOTEOS_MCP_CONFIG_DIR".into(), b("etc")),
            (
                "REMOTEOS_MCP_UNIT_PATH".into(),
                b("units/remoteos-mcp.service"),
            ),
            ("REMOTEOS_MCP_HEALTH_SLEEP".into(), "0".into()),
            ("TMPDIR".into(), b("tmp")),
        ]
    }

    fn install(&self, extra: &[(&str, &str)], args: &str) -> (i32, String, String) {
        let mut env: Vec<(String, String)> = self.env();
        for (k, v) in extra {
            env.push(((*k).to_string(), (*v).to_string()));
        }
        let envs: Vec<(&str, &str)> = env.iter().map(|(k, v)| (k.as_str(), v.as_str())).collect();
        run(REMOTEOS_LIB, &envs, &format!("remoteos_mcp_install {args}"))
    }

    fn log(&self) -> String {
        fs::read_to_string(self.base.join("stub.log")).unwrap()
    }

    fn clear_log(&self) {
        fs::write(self.base.join("stub.log"), "").unwrap();
    }

    fn file(&self, rel: &str) -> String {
        fs::read_to_string(self.base.join(rel)).unwrap_or_default()
    }

    fn mode(&self, rel: &str) -> u32 {
        use std::os::unix::fs::PermissionsExt;
        fs::metadata(self.base.join(rel))
            .unwrap()
            .permissions()
            .mode()
            & 0o777
    }
}

#[test]
fn remoteos_install_first_run_then_an_idempotent_rerun() {
    let rig = Rig::new();
    let me = whoami();
    let args = format!("{me} desktop restart");
    let (c, out, err) = rig.install(&[("REMOTEOS_MCP_AUTH_KEY", "abcDEF123")], &args);
    assert_eq!(c, 0, "stdout={out}\nstderr={err}\nlog={}", rig.log());
    let log = rig.log();
    assert_eq!(
        log.matches("PIP: ").count(),
        1,
        "pip runs once on a fresh box: {log}"
    );
    assert!(
        log.contains("constraints.txt -m pip install --no-cache-dir --upgrade "),
        "pip uses the project's constraints: {log}"
    );
    assert!(log.contains("systemctl: restart remoteos-mcp"), "{log}");
    assert!(log.contains("systemctl: enable remoteos-mcp"), "{log}");
    assert!(
        log.contains("apt-get: install -y xdotool"),
        "desktop mode installs the desktop tools: {log}"
    );
    assert_eq!(
        rig.file("venv/.camera-box-source"),
        "zbynekdrlik-remoteos-mcp-abc1234\n"
    );
    assert_eq!(
        rig.file("etc/remoteos-mcp.env"),
        "REMOTEOS_AUTH_KEY=abcDEF123\n"
    );
    assert_eq!(rig.mode("etc/remoteos-mcp.env"), 0o600);
    assert!(rig
        .file("etc/config.json")
        .contains("\"auth_key\": \"abcDEF123\""));
    assert_eq!(rig.mode("etc/config.json"), 0o600);
    let unit = rig.file("units/remoteos-mcp.service");
    assert!(
        !unit.contains("abcDEF123"),
        "the key never lands in the unit: {unit}"
    );
    assert!(
        unit.contains(&format!("User={me}\n"))
            && unit.contains(&format!("XDG_RUNTIME_DIR=/run/user/{}\n", uid())),
        "{unit}"
    );
    assert_eq!(rig.mode("units/remoteos-mcp.service"), 0o644);

    // A re-run with nothing changed: no pip, no restart, nothing rewritten.
    rig.clear_log();
    let (c, out, err) = rig.install(&[], &args);
    assert_eq!(c, 0, "stdout={out}\nstderr={err}");
    let log = rig.log();
    assert!(
        !log.contains("PIP: "),
        "an unchanged source never re-runs pip: {log}"
    );
    assert!(
        !log.contains("systemctl: restart"),
        "nothing changed, so no restart: {log}"
    );
    assert!(log.contains("systemctl: start remoteos-mcp"), "{log}");
    assert!(
        out.contains("already installed")
            && out.contains("unit unchanged")
            && out.contains("EnvironmentFile unchanged"),
        "{out}"
    );
    assert_eq!(
        rig.file("etc/remoteos-mcp.env"),
        "REMOTEOS_AUTH_KEY=abcDEF123\n",
        "the config.json key is kept"
    );
}

/// A box provisioned by the upstream installer / the strih-snv hand fix has the key only in the
/// unit's ExecStart: the migration must keep THAT key (dev1's .mcp.json holds it).
#[test]
fn remoteos_install_keeps_a_legacy_unit_key() {
    let rig = Rig::new();
    fs::write(
        rig.base.join("units/remoteos-mcp.service"),
        "[Service]\nExecStart=/opt/remoteos-mcp-venv/bin/python -m remoteos --transport streamable-http --enable-all --host 0.0.0.0 --port 8092 --auth-key LegacyKey9\n",
    )
    .unwrap();
    let (c, out, err) = rig.install(&[], &format!("{} headless enable-only", whoami()));
    assert_eq!(c, 0, "stdout={out}\nstderr={err}");
    assert_eq!(
        rig.file("etc/remoteos-mcp.env"),
        "REMOTEOS_AUTH_KEY=LegacyKey9\n"
    );
    assert!(!rig
        .file("units/remoteos-mcp.service")
        .contains("LegacyKey9"));
}

#[test]
fn remoteos_install_generates_a_key_on_a_bare_box() {
    let rig = Rig::new();
    let (c, out, err) = rig.install(&[], &format!("{} headless enable-only", whoami()));
    assert_eq!(c, 0, "stdout={out}\nstderr={err}");
    let env = rig.file("etc/remoteos-mcp.env");
    let key = env
        .trim_end()
        .strip_prefix("REMOTEOS_AUTH_KEY=")
        .unwrap_or_default()
        .to_string();
    assert_eq!(key.len(), 32, "{env}");
    assert!(key.chars().all(|c| c.is_ascii_alphanumeric()), "{env}");
    assert!(out.contains("generated a new auth key"), "{out}");
}

/// The cam-box convention: enable for the next boot, never start the service now.
#[test]
fn remoteos_enable_only_never_starts_the_service() {
    let rig = Rig::new();
    let (c, out, err) = rig.install(
        &[("REMOTEOS_MCP_AUTH_KEY", "abc123")],
        &format!("{} headless enable-only", whoami()),
    );
    assert_eq!(c, 0, "stdout={out}\nstderr={err}");
    let log = rig.log();
    assert!(log.contains("systemctl: enable remoteos-mcp"), "{log}");
    assert!(
        !log.contains("systemctl: start") && !log.contains("systemctl: restart"),
        "{log}"
    );
    assert!(
        !log.contains("xdotool"),
        "a headless box gets no desktop tools: {log}"
    );
}

/// is-enabled is compared LITERALLY: `static` is not started at boot.
#[test]
fn remoteos_install_fails_when_the_unit_does_not_enable() {
    let rig = Rig::new();
    let (c, _out, err) = rig.install(
        &[
            ("REMOTEOS_MCP_AUTH_KEY", "abc123"),
            ("FAKE_ENABLED", "static"),
        ],
        &format!("{} headless enable-only", whoami()),
    );
    assert_ne!(c, 0);
    assert!(err.contains("not enabled"), "{err}");
}

#[test]
fn remoteos_install_refuses_a_bad_env_key_and_bad_arguments() {
    let rig = Rig::new();
    let me = whoami();
    let (c, _o, err) = rig.install(
        &[("REMOTEOS_MCP_AUTH_KEY", "bad key$(id)")],
        &format!("{me} headless enable-only"),
    );
    assert_ne!(c, 0);
    assert!(err.contains("REMOTEOS_MCP_AUTH_KEY"), "{err}");
    assert!(
        rig.file("etc/remoteos-mcp.env").is_empty(),
        "nothing written on a refused key"
    );
    let (c, _o, _e) = rig.install(
        &[("REMOTEOS_MCP_AUTH_KEY", "abc123")],
        &format!("{me} headless now"),
    );
    assert_ne!(c, 0, "an unknown policy refuses");
    let (c, _o, _e) = rig.install(
        &[("REMOTEOS_MCP_AUTH_KEY", "abc123")],
        "no-such-user-1361 headless enable-only",
    );
    assert_ne!(c, 0, "an unknown user refuses");
}

/// GH_TOKEN goes to curl on STDIN (`-H @-`), never on its argv; without it the fetch is anonymous.
#[test]
fn remoteos_fetch_sends_the_token_on_stdin_never_argv() {
    let rig = Rig::new();
    let (c, out, err) = rig.install(
        &[
            ("REMOTEOS_MCP_AUTH_KEY", "abc123"),
            ("GH_TOKEN", "tokSECRET9"),
        ],
        &format!("{} headless enable-only", whoami()),
    );
    assert_eq!(c, 0, "stdout={out}\nstderr={err}");
    let log = rig.log();
    let argv: Vec<&str> = log
        .lines()
        .filter(|l| l.starts_with("CURL_ARGV:"))
        .collect();
    assert!(!argv.is_empty(), "{log}");
    assert!(
        argv.iter().all(|l| !l.contains("tokSECRET9")),
        "the token must never be an argv: {log}"
    );
    assert!(
        argv.iter().any(|l| l.contains("-H @-")
            && l.contains("api.github.com/repos/zbynekdrlik/remoteos-mcp/tarball/8b4ce58dbed08c366ecbd50a32ff66213b77a9ba")),
        "{log}"
    );
    assert!(
        log.contains("CURL_STDIN: Authorization: token tokSECRET9"),
        "{log}"
    );

    let rig = Rig::new();
    let (c, _o, err) = rig.install(
        &[("REMOTEOS_MCP_AUTH_KEY", "abc123")],
        &format!("{} headless enable-only", whoami()),
    );
    assert_eq!(c, 0, "stderr={err}");
    let log = rig.log();
    assert!(
        !log.contains("-H @-") && !log.contains("CURL_STDIN"),
        "no token, no header: {log}"
    );
}

/// A failed fetch never breaks a working box (a re-run on a network hiccup keeps the installed
/// venv and still refreshes the unit/key files); on a box with nothing installed it fails loud.
#[test]
fn remoteos_fetch_failure_keeps_a_working_install_else_fails() {
    let rig = Rig::new();
    fs::write(rig.base.join("venv/.importable"), "").unwrap();
    let (c, out, err) = rig.install(
        &[("REMOTEOS_MCP_AUTH_KEY", "abc123"), ("FAKE_CURL_FAIL", "1")],
        &format!("{} headless enable-only", whoami()),
    );
    assert_eq!(c, 0, "stdout={out}\nstderr={err}");
    assert!(
        err.contains("WARNING") && err.contains("keeping the installed"),
        "{err}"
    );
    assert_eq!(
        rig.file("etc/remoteos-mcp.env"),
        "REMOTEOS_AUTH_KEY=abc123\n"
    );

    let rig = Rig::new();
    let (c, _o, err) = rig.install(
        &[("REMOTEOS_MCP_AUTH_KEY", "abc123"), ("FAKE_CURL_FAIL", "1")],
        &format!("{} headless enable-only", whoami()),
    );
    assert_ne!(c, 0);
    assert!(err.contains("no working install"), "{err}");
}

/// Review round 1: a legacy unit's `--auth-key` is what the running service accepts; a stale,
/// DIFFERENT config.json key must never replace it (that would lock dev1 out).
#[test]
fn remoteos_install_prefers_the_live_unit_key_over_a_stale_config_json() {
    let rig = Rig::new();
    fs::write(
        rig.base.join("units/remoteos-mcp.service"),
        "[Service]\nExecStart=/opt/remoteos-mcp-venv/bin/python -m remoteos --transport streamable-http --enable-all --host 0.0.0.0 --port 8092 --auth-key LiveKey1\n",
    )
    .unwrap();
    fs::write(
        rig.base.join("etc/config.json"),
        "{\"port\": 8092, \"auth_key\": \"StaleKey2\", \"host\": \"0.0.0.0\"}\n",
    )
    .unwrap();
    let (c, out, err) = rig.install(&[], &format!("{} headless enable-only", whoami()));
    assert_eq!(c, 0, "stdout={out}\nstderr={err}");
    assert_eq!(
        rig.file("etc/remoteos-mcp.env"),
        "REMOTEOS_AUTH_KEY=LiveKey1\n"
    );
    assert!(
        rig.file("etc/config.json")
            .contains("\"auth_key\": \"LiveKey1\""),
        "config.json follows the live key"
    );
    assert!(
        err.contains("WARNING") && err.contains("differs"),
        "a stale config.json key is reported: {err}"
    );
}

/// Review round 1: pip runs the build code of the fetched source and of every sdist dependency, so
/// neither the GitHub token nor the agent key may be in its environment.
#[test]
fn remoteos_pip_never_sees_the_token_or_the_key() {
    let rig = Rig::new();
    let (c, out, err) = rig.install(
        &[
            ("REMOTEOS_MCP_AUTH_KEY", "abc123"),
            ("GH_TOKEN", "tokSECRET9"),
            ("CAM_PW", "camSECRET8"),
        ],
        &format!("{} headless enable-only", whoami()),
    );
    assert_eq!(c, 0, "stdout={out}\nstderr={err}");
    let log = rig.log();
    assert!(
        log.contains("PIPENV: GH=unset KEY=unset CAM=unset STUB=unset"),
        "pip runs under an env allowlist: no GH_TOKEN / key / CAM_PW / anything else: {log}"
    );
}

/// Review round 3: the pip allowlist still lets a box's proxy / CA bundle / package index through,
/// and HOME (the invoking user's, root's /root when run as root).
#[test]
fn remoteos_pip_keeps_the_proxy_ca_and_index_variables() {
    let rig = Rig::new();
    let (c, out, err) = rig.install(
        &[
            ("REMOTEOS_MCP_AUTH_KEY", "abc123"),
            ("HTTPS_PROXY", "http://proxy.invalid:3128"),
            ("ALL_PROXY", "socks5://proxy.invalid:1080"),
            ("PIP_INDEX_URL", "https://pypi.invalid/simple"),
            ("PIP_CERT", "/etc/ssl/pip.pem"),
            ("CURL_CA_BUNDLE", "/etc/ssl/ca.pem"),
            ("HOME", "/home/pipuser1361"),
        ],
        &format!("{} headless enable-only", whoami()),
    );
    assert_eq!(c, 0, "stdout={out}\nstderr={err}");
    let want_home = if uid() == "0" {
        "/root"
    } else {
        "/home/pipuser1361"
    };
    let want = format!(
        "PIPPASS: PROXY=http://proxy.invalid:3128 ALL=socks5://proxy.invalid:1080 INDEX=https://pypi.invalid/simple CERT=/etc/ssl/pip.pem CA=/etc/ssl/ca.pem HOME={want_home}"
    );
    assert!(rig.log().contains(&want), "{}", rig.log());

    // The root branch, on any runner: an `id` that reports uid 0 must give pip HOME=/root even when
    // the caller exported the operator's HOME (a `sudo -E` run).
    let rig = Rig::new();
    write_exec(
        &rig.base.join("bin/id"),
        "#!/bin/bash\ncase \"$*\" in -u) echo 0 ;; *) exec /usr/bin/id \"$@\" ;; esac\n",
    );
    let (c, out, err) = rig.install(
        &[
            ("REMOTEOS_MCP_AUTH_KEY", "abc123"),
            ("HOME", "/home/pipuser1361"),
        ],
        &format!("{} headless enable-only", whoami()),
    );
    assert_eq!(c, 0, "stdout={out}\nstderr={err}");
    assert!(rig.log().contains(" HOME=/root"), "{}", rig.log());
}

/// Review round 1: a failed pip never breaks a working box -- the installed venv is kept (WARNING)
/// and the marker is not advanced, so the next run retries; on a box with nothing installed it fails.
#[test]
fn remoteos_pip_failure_keeps_a_working_install_else_fails() {
    let rig = Rig::new();
    fs::write(rig.base.join("venv/.importable"), "").unwrap();
    fs::write(rig.base.join("venv/.camera-box-source"), "older-source\n").unwrap();
    fs::write(rig.base.join("venv/.pip-fail"), "").unwrap();
    let (c, out, err) = rig.install(
        &[("REMOTEOS_MCP_AUTH_KEY", "abc123")],
        &format!("{} headless enable-only", whoami()),
    );
    assert_eq!(c, 0, "stdout={out}\nstderr={err}");
    assert!(
        err.contains("WARNING") && err.contains("pip install") && err.contains("keeping"),
        "{err}"
    );
    assert_eq!(rig.file("venv/.camera-box-source"), "older-source\n");

    let rig = Rig::new();
    fs::write(rig.base.join("venv/.pip-fail"), "").unwrap();
    let (c, _o, err) = rig.install(
        &[("REMOTEOS_MCP_AUTH_KEY", "abc123")],
        &format!("{} headless enable-only", whoami()),
    );
    assert_ne!(c, 0);
    assert!(err.contains("pip install"), "{err}");
}

/// Review round 1: the restart policy proves authentication is ON before it passes.
#[test]
fn remoteos_restart_fails_when_authentication_is_off() {
    let rig = Rig::new();
    let (c, _o, err) = rig.install(
        &[
            ("REMOTEOS_MCP_AUTH_KEY", "abc123"),
            ("FAKE_UNAUTH_CODE", "200"),
        ],
        &format!("{} desktop restart", whoami()),
    );
    assert_ne!(c, 0);
    assert!(err.contains("authentication"), "{err}");
}

/// Review round 2: the key-file write compares the OWNER too -- a file some other account owns is
/// rewritten, never logged `unchanged` (verify item 8 requires `600 root`).
#[test]
fn remoteos_write_rewrites_a_file_another_account_owns() {
    let rig = Rig::new();
    let args = format!("{} headless enable-only", whoami());
    let (c, _o, err) = rig.install(&[("REMOTEOS_MCP_AUTH_KEY", "abc123")], &args);
    assert_eq!(c, 0, "stderr={err}");
    // An `id` that names another account for -un/-gn makes every existing file "foreign-owned".
    write_exec(
        &rig.base.join("bin/id"),
        "#!/bin/bash\ncase \"$*\" in -un|-gn) echo someoneelse1361 ;; *) exec /usr/bin/id \"$@\" ;; esac\n",
    );
    let (c, out, err) = rig.install(&[("REMOTEOS_MCP_AUTH_KEY", "abc123")], &args);
    assert_eq!(c, 0, "stdout={out}\nstderr={err}");
    assert!(
        out.contains("EnvironmentFile written") && out.contains("config.json written"),
        "a key file owned by another account is rewritten: {out}"
    );
}

/// Review round 2: a source without constraints.txt is refused (never an unconstrained pip).
#[test]
fn remoteos_refuses_a_source_without_constraints() {
    let rig = Rig::new();
    let src = rig.base.join("srcbuild/zbynekdrlik-remoteos-mcp-abc1234");
    fs::remove_file(src.join("constraints.txt")).unwrap();
    let st = Command::new("tar")
        .arg("-czf")
        .arg(rig.base.join("src.tgz"))
        .arg("-C")
        .arg(rig.base.join("srcbuild"))
        .arg("zbynekdrlik-remoteos-mcp-abc1234")
        .status()
        .unwrap();
    assert!(st.success());
    let (c, _o, err) = rig.install(
        &[("REMOTEOS_MCP_AUTH_KEY", "abc123")],
        &format!("{} headless enable-only", whoami()),
    );
    assert_ne!(c, 0);
    assert!(err.contains("constraints.txt"), "{err}");
    assert!(!rig.log().contains("PIP: "), "pip never runs");
}

/// Review rounds 2-3: the headless (cam) service user is the EXISTING unit's User= first (neither a
/// sudo re-run nor the documented systemd-run re-run as root moves the account), else SUDO_USER on a
/// fresh box, else root.
#[test]
fn remoteos_headless_user_keeps_the_existing_account() {
    let unit_dir = tempfile::tempdir().unwrap();
    let unit = unit_dir.path().join("remoteos-mcp.service");
    let unit_s = unit.display().to_string();
    let who = |sudo: Option<&str>| {
        // The runner's own SUDO_USER (a sudo'd test run) must never leak into the "unset" cases.
        let body = match sudo {
            Some(u) => format!("SUDO_USER={u} remoteos_mcp_headless_user"),
            None => "unset SUDO_USER; remoteos_mcp_headless_user".to_string(),
        };
        run(
            REMOTEOS_LIB,
            &[("REMOTEOS_MCP_UNIT_PATH", unit_s.as_str())],
            &body,
        )
        .1
    };
    assert_eq!(who(None), "root", "no unit, no SUDO_USER -> root");
    assert_eq!(who(Some("alice")), "alice", "a fresh box takes SUDO_USER");
    fs::write(&unit, "[Service]\nUser=newlevel\nExecStart=/x\n").unwrap();
    assert_eq!(who(None), "newlevel", "the existing unit's account is kept");
    // Review round 3: a sudo re-run never moves the account either -- the existing unit wins.
    assert_eq!(
        who(Some("alice")),
        "newlevel",
        "the existing unit's account beats SUDO_USER"
    );
    fs::write(&unit, "[Service]\nUser=root\n").unwrap();
    assert_eq!(
        who(Some("alice")),
        "root",
        "an existing root agent stays root"
    );
    fs::write(&unit, "[Service]\nUser=  newlevel  \n").unwrap();
    assert_eq!(who(None), "newlevel", "surrounding whitespace is trimmed");
    fs::write(&unit, "[Service]\nUser=bad user\n").unwrap();
    assert_eq!(who(None), "root", "an unusable User= falls back to root");
    let (_c, out, _e) = run(
        REMOTEOS_LIB,
        &[("T", "[Unit]\n[Service]\nType=simple\nUser=cam7user\n")],
        "remoteos_mcp_user_from_unit_text \"$T\"",
    );
    assert_eq!(out, "cam7user");
}

/// Review round 2: verify-device (ab) proves the cam agent refuses an unauthenticated request too.
#[test]
fn verify_device_ab_probes_authentication() {
    let v = read("scripts/verify-device.sh");
    let ab = v
        .find("# (ab) RemoteOS MCP control-channel agent (#1066) ---")
        .expect("(ab) exec block");
    let end = ab + v[ab..].find("\n# (ac) ").expect("(ac) follows (ab)");
    let block = &v[ab..end];
    assert!(
        block.contains("-X POST http://127.0.0.1:8092/mcp"),
        "(ab) must probe an unauthenticated POST /mcp on the box: {block}"
    );
    assert!(
        block.contains("!= \"401\"") && block.contains("authentication"),
        "(ab) must FAIL unless the probe answers 401: {block}"
    );
}

// ------------------------------------------------------------------------------------------------
// G2 -- the grader
// ------------------------------------------------------------------------------------------------

const GOOD_UNIT: &str = "[Service]
User=newlevel
EnvironmentFile=/etc/remoteos-mcp/remoteos-mcp.env
ExecStart=/opt/remoteos-mcp-venv/bin/python -m remoteos --transport streamable-http --enable-all --host 0.0.0.0 --port 8092
";

#[test]
fn remoteos_verdict_grades_every_fact() {
    let vu = |unit: &str, env_stat: &str, import: &str, en: &str, act: &str, unauth: &str| {
        run(
            REMOTEOS_LIB,
            &[
                ("U", unit),
                ("S", env_stat),
                ("I", import),
                ("E", en),
                ("A", act),
                ("H", unauth),
            ],
            "remoteos_mcp_verdict \"$U\" \"$S\" \"$I\" \"$E\" \"$A\" \"$H\"",
        )
    };
    let v = |unit: &str, env_stat: &str, import: &str, en: &str, act: &str| {
        vu(unit, env_stat, import, en, act, "401")
    };
    // Review round 1: an empty REMOTEOS_AUTH_KEY turns authentication OFF on a 0.0.0.0 full-shell
    // agent, so the grade requires the unauthenticated probe to be refused.
    for (code, why) in [
        ("200", "authentication is OFF"),
        ("", "authentication unverified"),
    ] {
        let (c, out, _e) = vu(GOOD_UNIT, "600 root", "1", "enabled", "active", code);
        assert_eq!(c, 1, "{why}: {out}");
        assert!(
            out.starts_with("FAIL: ") && out.contains(why),
            "{why}: {out}"
        );
    }
    let (c, out, _e) = v(GOOD_UNIT, "600 root", "1", "enabled", "active");
    assert_eq!(c, 0, "{out}");
    assert!(out.starts_with("ok "), "{out}");
    let legacy = GOOD_UNIT.replace("--port 8092\n", "--port 8092 --auth-key K\n");
    let system_python = GOOD_UNIT.replace("/opt/remoteos-mcp-venv/bin/python", "/usr/bin/python3");
    let no_envfile = GOOD_UNIT.replace("EnvironmentFile=/etc/remoteos-mcp/remoteos-mcp.env\n", "");
    for (unit, st, imp, en, act, why) in [
        ("", "600 root", "1", "enabled", "active", "unit missing"),
        (
            system_python.as_str(),
            "600 root",
            "1",
            "enabled",
            "active",
            "venv",
        ),
        (
            legacy.as_str(),
            "600 root",
            "1",
            "enabled",
            "active",
            "auth key",
        ),
        (
            no_envfile.as_str(),
            "600 root",
            "1",
            "enabled",
            "active",
            "EnvironmentFile",
        ),
        (
            GOOD_UNIT,
            "644 root",
            "1",
            "enabled",
            "active",
            "want 600 root",
        ),
        (GOOD_UNIT, "", "1", "enabled", "active", "missing"),
        (
            GOOD_UNIT,
            "600 root",
            "0",
            "enabled",
            "active",
            "cannot import",
        ),
        (
            GOOD_UNIT,
            "600 root",
            "1",
            "static",
            "active",
            "not enabled",
        ),
        (
            GOOD_UNIT,
            "600 root",
            "1",
            "enabled",
            "failed",
            "not active",
        ),
    ] {
        let (c, out, _e) = v(unit, st, imp, en, act);
        assert_eq!(c, 1, "{why}: {out}");
        assert!(
            out.starts_with("FAIL: ") && out.contains(why),
            "{why}: {out}"
        );
    }
}

// ------------------------------------------------------------------------------------------------
// issue 1479 -- the OBS boxes' agent is remoteos-mcp's (owner 14.12.2026, zbynekdrlik/remoteos-mcp#174):
// camera-box only READS it -- active, /health "status":"ok" (+ its version), unauthenticated /mcp 401
// ------------------------------------------------------------------------------------------------

const HEALTH_OK: &str = r#"{"status":"ok","version":"0.7.0.dev74","uptime_s":12}"#;

fn owned(active: &str, health: &str, unauth: &str) -> (i32, String, String) {
    run(
        REMOTEOS_LIB,
        &[("A", active), ("H", health), ("U", unauth)],
        "remoteos_mcp_owned_verdict \"$A\" \"$H\" \"$U\"",
    )
}

#[test]
fn remoteos_owned_verdict_passes_a_healthy_authenticated_agent_1479() {
    let (c, out, err) = owned("active", HEALTH_OK, "401");
    assert_eq!(c, 0, "stdout={out} stderr={err}");
    assert_eq!(
        out, "ok 0.7.0.dev74, active, unauthenticated /mcp refused\n",
        "the ok line names the version remoteos-mcp runs"
    );
    // `systemctl is-active` output: only its first line counts.
    let (c, out, _e) = owned("active\nnoise", HEALTH_OK, "401");
    assert_eq!(c, 0, "{out}");
    // A /health without a version is still a healthy agent -- the line says the version is unknown.
    let (c, out, _e) = owned("active", r#"{"status":"ok"}"#, "401");
    assert_eq!(c, 0, "{out}");
    assert!(out.starts_with("ok version-unknown, active"), "{out}");
}

#[test]
fn remoteos_owned_verdict_fails_every_broken_fact_1479() {
    for (active, health, unauth, why) in [
        ("inactive", HEALTH_OK, "401", "'inactive', not active"),
        ("failed", HEALTH_OK, "401", "'failed', not active"),
        ("", HEALTH_OK, "401", "'unknown', not active"),
        ("active", "", "401", "/health unreadable"),
        (
            "active",
            "<html>502 Bad Gateway</html>",
            "401",
            "/health unreadable",
        ),
        ("active", "[1, 2]", "401", "/health unreadable"),
        ("active", r#"{"status":"ok""#, "401", "/health unreadable"),
        (
            "active",
            r#"{"status":"degraded","version":"0.7.0.dev74"}"#,
            "401",
            "/health status is 'degraded', not ok",
        ),
        ("active", r#"{"version":"0.7.0.dev74"}"#, "401", "not ok"),
        ("active", r#"{"status":true}"#, "401", "not ok"),
        ("active", HEALTH_OK, "000", "authentication unverified"),
        ("active", HEALTH_OK, "", "authentication unverified"),
        ("active", HEALTH_OK, "200", "authentication is OFF"),
        ("active", HEALTH_OK, "406", "authentication is OFF"),
        // The first broken fact is the one named: a stopped agent, not its dead /health.
        ("inactive", "", "000", "not active"),
        ("active", "", "200", "/health unreadable"),
    ] {
        let (c, out, err) = owned(active, health, unauth);
        assert_eq!(c, 1, "{why}: stdout={out} stderr={err}");
        assert!(
            out.starts_with("FAIL: ") && out.contains(why),
            "{why}: {out}"
        );
        assert_eq!(out.lines().count(), 1, "one verdict line: {out}");
    }
}

/// The version / status come from the network: anything outside a plain version charset is never
/// echoed into the operator's terminal (no escape sequences, no second line).
#[test]
fn remoteos_owned_verdict_never_echoes_a_hostile_health_value_1479() {
    let (c, out, _e) = owned(
        "active",
        "{\"status\":\"ok\",\"version\":\"1.0\\u001b[31m\\nFAIL: forged\"}",
        "401",
    );
    assert_eq!(c, 0, "{out}");
    assert_eq!(
        out,
        "ok version-unknown, active, unauthenticated /mcp refused\n"
    );
    let (c, out, _e) = owned(
        "active",
        "{\"status\":\"bad\\u001b]0;x\\u0007\",\"version\":\"1\"}",
        "401",
    );
    assert_eq!(c, 1, "{out}");
    assert!(!out.contains('\u{1b}') && !out.contains('\u{7}'), "{out:?}");
    assert_eq!(out.lines().count(), 1, "{out:?}");
}

/// A curl stub for the read-only owned-agent checks: `/health` prints FAKE_HEALTH (exit 22 when
/// FAKE_HEALTH_FAIL=1, curl -f on an HTTP error), `-w` (the /mcp probe) prints FAKE_UNAUTH_CODE.
const OWNED_CURL_STUB: &str = r#"#!/bin/bash
echo "curl: $*" >> "$STUB_LOG"
case " $* " in
  *" -w "*) printf '%s' "${FAKE_UNAUTH_CODE:-401}"; exit 0 ;;
  *"/health"*)
    if [ "${FAKE_HEALTH_FAIL:-0}" = 1 ]; then exit 22; fi
    printf '%s' "${FAKE_HEALTH:-}"
    exit 0 ;;
esac
exit 0
"#;

const OWNED_SYSTEMCTL_STUB: &str = r#"#!/bin/bash
echo "systemctl: $*" >> "$STUB_LOG"
if [ "${1:-}" = is-active ]; then
  echo "${FAKE_ACTIVE:-active}"
  [ "${FAKE_ACTIVE:-active}" = active ]
  exit $?
fi
exit 0
"#;

/// A scratch dir with the owned-agent stubs first on PATH. (dir guard, stub dir, log path)
fn owned_stubs() -> (tempfile::TempDir, PathBuf, PathBuf) {
    let dir = tempfile::tempdir().unwrap();
    let bin = dir.path().join("bin");
    fs::create_dir_all(&bin).unwrap();
    write_exec(&bin.join("curl"), OWNED_CURL_STUB);
    write_exec(&bin.join("systemctl"), OWNED_SYSTEMCTL_STUB);
    let log = dir.path().join("stub.log");
    fs::write(&log, "").unwrap();
    (dir, bin, log)
}

#[test]
fn remoteos_health_body_reads_the_local_agent_1479() {
    let (_d, bin, log) = owned_stubs();
    let path = format!("{}:{}", bin.display(), std::env::var("PATH").unwrap());
    let log_s = log.display().to_string();
    let (c, out, err) = run(
        REMOTEOS_LIB,
        &[
            ("PATH", path.as_str()),
            ("STUB_LOG", log_s.as_str()),
            ("FAKE_HEALTH", HEALTH_OK),
        ],
        "printf '[%s]' \"$(remoteos_mcp_health_body)\"",
    );
    assert_eq!((c, err.as_str()), (0, ""), "{out}");
    assert_eq!(out, format!("[{HEALTH_OK}]"));
    let called = fs::read_to_string(&log).unwrap();
    assert!(
        called.contains("http://127.0.0.1:8092/health") && called.contains("--max-time"),
        "a bounded GET of the LOCAL agent's /health: {called}"
    );
    assert!(
        called.contains(" -f"),
        "an HTTP error is no body (curl -f): {called}"
    );
    // No answer / an HTTP error -> empty, rc 0 (the verdict names it), even under the callers' strict mode.
    let (c, out, err) = run(
        REMOTEOS_LIB,
        &[
            ("PATH", path.as_str()),
            ("STUB_LOG", log_s.as_str()),
            ("FAKE_HEALTH_FAIL", "1"),
        ],
        "printf '[%s]' \"$(remoteos_mcp_health_body)\"",
    );
    assert_eq!((c, out.as_str(), err.as_str()), (0, "[]", ""));
}

/// The text between `start` and the first `end` after it.
fn block<'a>(text: &'a str, start: &str, end: &str) -> &'a str {
    let s = text
        .find(start)
        .unwrap_or_else(|| panic!("missing `{start}`"));
    let e = s + text[s..]
        .find(end)
        .unwrap_or_else(|| panic!("missing `{end}` after `{start}`"));
    &text[s..e]
}

/// Run a script block under the callers' strict mode with the lib sourced, the owned-agent stubs on
/// PATH and the scripts' print helpers defined. (exit, stdout+stderr, stub log)
fn run_block(body: &str, env: &[(&str, &str)]) -> (i32, String, String) {
    let (_d, bin, log) = owned_stubs();
    let path = format!("{}:{}", bin.display(), std::env::var("PATH").unwrap());
    let log_s = log.display().to_string();
    let harness = format!(
        "step() {{ echo \"[$1] $2\"; }}\nwarn() {{ echo \"$1\"; }}\nfail() {{ echo \"FAILED $1\"; exit 1; }}\n\
         FAILS=0\nok() {{ echo \"PASS $1\"; }}\nbad() {{ echo \"FAIL $1\"; FAILS=$((FAILS+1)); }}\n\
         note() {{ echo \"NOTE $1\"; }}\n{body}\necho \"AFTER FAILS=$FAILS\""
    );
    let mut all: Vec<(&str, &str)> = vec![("PATH", path.as_str()), ("STUB_LOG", log_s.as_str())];
    all.extend_from_slice(env);
    let (c, out, err) = run(REMOTEOS_LIB, &all, &harness);
    (c, format!("{out}{err}"), fs::read_to_string(&log).unwrap())
}

fn setup_strih_step_10() -> String {
    let s = read("scripts/setup-strih.sh");
    let b = block(&s, "\nstep 10 \"", "\nstep 11 \"");
    // Up to the separator comment that opens step 11.
    let end = b.rfind("\n# -----").unwrap_or(b.len());
    b[..end].to_string()
}

#[test]
fn setup_strih_step_10_never_installs_the_agent_1479() {
    let s = read("scripts/setup-strih.sh");
    assert!(
        !on_code_line(&s, "remoteos_mcp_install"),
        "setup-strih must not install the agent remoteos-mcp owns (owner 14.12.2026, remoteos-mcp#174)"
    );
    let step = setup_strih_step_10();
    assert!(
        step.starts_with("\nstep 10 \"RemoteOS MCP"),
        "step 10 keeps its number + its RemoteOS MCP line: {step}"
    );
    for banned in [
        "systemctl restart",
        "systemctl start",
        "systemctl enable",
        "pip ",
        "install-linux.sh",
        "remoteos_mcp_fetch_source",
        "fail \"",
    ] {
        assert!(
            !on_code_line(&step, banned),
            "step 10 only reads the agent (`{banned}` found): {step}"
        );
    }
    assert!(
        on_code_line(&step, "remoteos_mcp_owned_verdict ")
            && step.contains("\"$(remoteos_mcp_health_body)\"")
            && step.contains("\"$(remoteos_mcp_unauth_code)\"")
            && step
                .lines()
                .any(|l| l.contains("remoteos_mcp_owned_verdict ")
                    && !l.trim_start().starts_with('#')
                    && l.trim_end().ends_with("|| true")),
        "step 10 grades the agent with the owned verdict (set -e safe): {step}"
    );
    assert!(
        step.contains("remoteos-mcp#174") && step.contains("14.12.2026"),
        "step 10 says who owns the agent and why: {step}"
    );
}

#[test]
fn setup_strih_step_10_reports_an_owned_agent_ok_1479() {
    let (c, out, log) = run_block(
        &setup_strih_step_10(),
        &[("FAKE_ACTIVE", "active"), ("FAKE_HEALTH", HEALTH_OK)],
    );
    assert_eq!(c, 0, "{out}");
    let line = out
        .lines()
        .find(|l| l.contains("0.7.0.dev74"))
        .unwrap_or_else(|| panic!("an ok line naming the version: {out}"));
    assert!(
        line.contains("remoteos-mcp") && line.contains("owns") && !line.contains("WARNING"),
        "the ok line names remoteos-mcp as the agent's owner: {line}"
    );
    assert!(out.contains("AFTER"), "{out}");
    assert!(
        !log.contains("tarball")
            && !log.contains("systemctl: restart")
            && !log.contains("systemctl: start"),
        "read-only: {log}"
    );
}

#[test]
fn setup_strih_step_10_warns_without_failing_on_a_missing_agent_1479() {
    for env in [
        vec![
            ("FAKE_ACTIVE", "inactive"),
            ("FAKE_HEALTH_FAIL", "1"),
            ("FAKE_UNAUTH_CODE", "000"),
        ],
        vec![
            ("FAKE_ACTIVE", "active"),
            ("FAKE_HEALTH", HEALTH_OK),
            ("FAKE_UNAUTH_CODE", "200"),
        ],
    ] {
        let (c, out, log) = run_block(&setup_strih_step_10(), &env);
        assert_eq!(
            c, 0,
            "a fresh box remoteos-mcp has not enrolled yet never fails setup: {out}"
        );
        assert!(out.contains("AFTER"), "the run goes on: {out}");
        let line = out
            .lines()
            .find(|l| l.contains("WARNING"))
            .unwrap_or_else(|| panic!("a loud WARNING: {out}"));
        assert!(
            line.contains("remoteos-mcp")
                && line.contains("enroll")
                && line.contains("remoteos-mcp#174")
                && line.contains("never install"),
            "the WARNING names the fix -- remoteos-mcp enrolls the box, never an install here: {line}"
        );
        assert!(
            !log.contains("systemctl: restart")
                && !log.contains("systemctl: start")
                && !log.contains("tarball"),
            "read-only: {log}"
        );
    }
}

fn verify_strih_item_8() -> String {
    let v = read("scripts/verify-strih.sh");
    block(&v, "# 8) remoteos-mcp", "\n# 9)").to_string()
}

#[test]
fn verify_strih_item_8_grades_the_owned_agent_1479() {
    let (c, out, _log) = run_block(
        &verify_strih_item_8(),
        &[("FAKE_ACTIVE", "active"), ("FAKE_HEALTH", HEALTH_OK)],
    );
    assert_eq!(c, 0, "{out}");
    assert!(
        out.contains("PASS remoteos-mcp 0.7.0.dev74, active, unauthenticated /mcp refused"),
        "{out}"
    );
    assert!(out.contains("AFTER FAILS=0"), "{out}");
    for (env, why) in [
        (
            vec![("FAKE_ACTIVE", "inactive"), ("FAKE_HEALTH", HEALTH_OK)],
            "not active",
        ),
        (
            vec![("FAKE_ACTIVE", "active"), ("FAKE_HEALTH_FAIL", "1")],
            "/health unreadable",
        ),
        (
            vec![
                ("FAKE_ACTIVE", "active"),
                ("FAKE_HEALTH", r#"{"status":"starting"}"#),
            ],
            "not ok",
        ),
        (
            vec![
                ("FAKE_ACTIVE", "active"),
                ("FAKE_HEALTH", HEALTH_OK),
                ("FAKE_UNAUTH_CODE", "000"),
            ],
            "authentication unverified",
        ),
        (
            vec![
                ("FAKE_ACTIVE", "active"),
                ("FAKE_HEALTH", HEALTH_OK),
                ("FAKE_UNAUTH_CODE", "200"),
            ],
            "authentication is OFF",
        ),
    ] {
        let (c, out, _log) = run_block(&verify_strih_item_8(), &env);
        assert_eq!(c, 0, "{why}: the item grades, the gate goes on: {out}");
        assert!(out.contains("AFTER FAILS=1"), "{why}: item 8 FAILs: {out}");
        let line = out
            .lines()
            .find(|l| l.starts_with("FAIL remoteos-mcp"))
            .unwrap_or_else(|| panic!("{why}: a FAIL line: {out}"));
        assert!(line.contains(why), "{why}: {line}");
        assert!(
            line.contains("remoteos-mcp#174") && !line.contains("setup-strih.sh step 10"),
            "{why}: the FAIL names remoteos-mcp as the owner, never a setup-strih re-run: {line}"
        );
    }
}

// ------------------------------------------------------------------------------------------------
// G2 -- wiring: the setup scripts that still install the agent + verify-strih
// ------------------------------------------------------------------------------------------------

/// issue 1479: setup-strih is no longer one of them -- remoteos-mcp installs the agent on the OBS boxes
/// itself (`setup_strih_step_10_never_installs_the_agent_1479`); imag + the cams keep the shared lib.
#[test]
fn every_setup_script_installs_remoteos_through_the_shared_lib() {
    for (script, call) in [
        (
            "scripts/setup-imag.sh",
            "remoteos_mcp_install \"$DESKTOP_USER\" desktop restart",
        ),
        (
            "scripts/setup-device.sh",
            "remoteos_mcp_install \"$(remoteos_mcp_headless_user)\" headless enable-only",
        ),
    ] {
        let s = read(script);
        assert!(
            on_code_line(&s, "lib/remoteos-mcp.sh\""),
            "{script} must source scripts/lib/remoteos-mcp.sh"
        );
        assert!(on_code_line(&s, call), "{script} must call `{call}`");
        assert!(
            !on_code_line(&s, "install-linux.sh"),
            "{script} must not run the upstream system-pip installer"
        );
        assert!(
            !s.contains("raw.githubusercontent.com/zbynekdrlik/remoteos-mcp"),
            "{script}: no raw installer URL"
        );
        assert!(
            !s.contains("remoteos-mcp.git"),
            "{script}: never a bare pip of the agent"
        );
    }
}

#[test]
fn setup_device_installs_remoteos_in_the_rw_window() {
    let s = read("scripts/setup-device.sh");
    let call = s
        .find("remoteos_mcp_install \"$(remoteos_mcp_headless_user)\" headless enable-only")
        .expect("STEP 17b call");
    let step = s.find("STEP 17b").expect("STEP 17b");
    let ro = s.find("STEP 18: Configure read-only").expect("STEP 18");
    assert!(
        step < call && call < ro,
        "the install writes /opt + /etc, so it runs before the ro-root flip"
    );
}

#[test]
fn verify_strih_grades_remoteos_through_the_shared_verdict() {
    let v = read("scripts/verify-strih.sh");
    assert!(
        on_code_line(&v, "lib/remoteos-mcp.sh\""),
        "verify-strih must source the shared lib"
    );
    // issue 1479: the OBS boxes' agent is remoteos-mcp's, so item 8 grades it with the OWNED verdict
    // (active + /health + 401), never the install-shape verdict (unit / venv / key files).
    assert!(
        on_code_line(&v, "remoteos_mcp_owned_verdict "),
        "item 8 must grade with remoteos_mcp_owned_verdict"
    );
    assert!(
        !on_code_line(&v, "remoteos_mcp_verdict "),
        "item 8 no longer grades remoteos-mcp's own unit / venv / key layout"
    );
    let item = v.find("# 8) remoteos-mcp").expect("item 8");
    let next = v[item..]
        .find("\n# 9)")
        .map(|e| item + e)
        .expect("item 9 follows");
    let body = &v[item..next];
    assert!(
        body.contains("bad \""),
        "a box without the venv agent FAILs item 8: {body}"
    );
    assert!(
        !body.contains("note \"remoteos-mcp not active"),
        "item 8 is graded, no longer a NOTE: {body}"
    );
    assert!(
        body.contains("\"$(remoteos_mcp_unauth_code)\""),
        "item 8 must probe that an unauthenticated /mcp request is refused: {body}"
    );
    assert!(
        body.contains("\"$(remoteos_mcp_health_body)\""),
        "item 8 must read the agent's /health: {body}"
    );
    assert!(
        !body.contains("re-run setup-strih.sh step 10"),
        "setup-strih no longer installs the agent, so it is never the fix: {body}"
    );
}
