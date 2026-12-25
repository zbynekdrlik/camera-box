//! `verify-device.sh` (ab) proves the live RemoteOS MCP agent on a camera box (#1066). The agent itself is
//! remoteos-mcp's; `setup-device.sh` does not install it (issue 1599).

use std::path::PathBuf;

fn manifest_dir() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR"))
}

const VERIFY: &str = "scripts/verify-device.sh";

fn read(rel: &str) -> String {
    let p = manifest_dir().join(rel);
    std::fs::read_to_string(&p).unwrap_or_else(|e| panic!("read {}: {e}", p.display()))
}

fn verify() -> String {
    read(VERIFY)
}

/// verify-device.sh must gain an (ab) acceptance check (the next free two-char letter after (aa),
/// the #782 interkom precedent) documented in all THREE places and inserted BEFORE the (q) block.
#[test]
fn verify_device_has_remoteos_mcp_check_ab_1066() {
    let body = verify();
    // The check letter appears (header list + usage block + exec block all use "(ab)").
    let count = body.matches("(ab)").count();
    assert!(
        count >= 3,
        "{VERIFY}: the (ab) remoteos-mcp check must be documented in all three places (header Checks \
         list, usage() Checks block, exec block) — found {count} occurrences of `(ab)` (#1066)"
    );
    assert!(
        body.contains("remoteos-mcp"),
        "{VERIFY}: the (ab) check must verify the remoteos-mcp agent (#1066)"
    );
    assert!(
        body.contains("8092"),
        "{VERIFY}: the (ab) check must prove the :8092 MCP surface is listening (#1066)"
    );
    assert!(
        body.contains("is-enabled remoteos-mcp")
            || body.contains("is-enabled --quiet remoteos-mcp"),
        "{VERIFY}: the (ab) check must assert the unit is enabled (reboot-survival) (#1066)"
    );
    assert!(
        body.contains("is-active remoteos-mcp") || body.contains("is-active --quiet remoteos-mcp"),
        "{VERIFY}: the (ab) check must assert the unit is live/active on the running box (#1066)"
    );
}

/// The (ab) exec block must sit BEFORE the intentionally-last (q) `.bak cruft drift` check
/// (`.claude/rules/provisioning-scripts.md` — (q) must remain the true last check, or its
/// `runs-to-end-of-file` test folds the new block in and trips its never-`fail()` assertion).
#[test]
fn verify_device_remoteos_check_sits_before_q_1066() {
    let body = verify();
    // The LAST occurrence of the (q) exec-block comment is the intentionally-last check.
    let q = body
        .rfind("# (q) .bak cruft drift")
        .expect("(q) .bak cruft drift exec block");
    // The (ab) exec block reads the live unit over ssh_box — anchor on that read.
    let ab_exec = body
        .find("is-active remoteos-mcp")
        .or_else(|| body.find("is-active --quiet remoteos-mcp"))
        .expect("(ab) exec block must read the live remoteos-mcp unit");
    assert!(
        ab_exec < q,
        "{VERIFY}: the (ab) exec block (idx {ab_exec}) must be inserted BEFORE the (q) block (idx {q}) (#1066)"
    );
}
