//! The RemoteOS MCP agent is remoteos-mcp's (issue 1479 on the OBS boxes, issue 1599 on the camera and
//! media boxes; zbynekdrlik/remoteos-mcp#174): it installs, keys and upgrades it itself. camera-box
//! only READS it through `scripts/lib/remoteos-mcp.sh` (active, `/health` "status":"ok" + its version,
//! unauthenticated `/mcp` refused).
//!
//! Tier-0: sourced bash + PATH stubs, no root, no network, no rig.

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

/// issue 1599: no setup script installs the agent, and nothing here can: a second installer would put
/// an old agent, its unit and its key over remoteos-mcp's own.
#[test]
fn no_setup_script_installs_the_agent_1599() {
    for script in [
        "scripts/setup-device.sh",
        "scripts/setup-imag.sh",
        "scripts/setup-strih.sh",
        REMOTEOS_LIB,
    ] {
        let s = read(script);
        for needle in [
            "remoteos_mcp_install",
            "remoteos_mcp_pinned_ref",
            "REMOTEOS_MCP_AUTH_KEY",
            "/opt/remoteos-mcp-venv",
            "enable remoteos-mcp",
        ] {
            assert!(!on_code_line(&s, needle), "{script}: `{needle}` is back");
        }
    }
    for script in ["scripts/setup-device.sh", "scripts/setup-imag.sh"] {
        assert!(
            on_code_line(&read(script), "remoteos-mcp#174"),
            "{script} must say who enrolls the box"
        );
    }
    let v = read("scripts/verify-device.sh");
    assert!(
        !v.contains("re-run setup-device.sh STEP 17b"),
        "verify-device (ab) must not send anyone to an install that is gone"
    );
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
