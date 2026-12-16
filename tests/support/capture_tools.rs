//! Issue 1599: the pinned release's measuring tools, for the tests that run one. The programs are the
//! bytes the E2E runs: `capture_release_fetch` (scripts/lib/capture-release.sh) downloads them once
//! per pin into `target/capture-tools/` and proves their sha256. A failed fetch fails the test.
//! Use with `#[path = "support/capture_tools.rs"] mod capture_tools;`.

use std::path::{Path, PathBuf};
use std::process::Command;

/// The lock makes parallel test processes wait for one download; the directory appears by a rename,
/// so a broken-off download never leaves half a program behind. A directory without every tool is fetched
/// again: CI's cache of `target/` keeps the directory and drops the programs in it.
const FETCH: &str = r#"set -euo pipefail
. scripts/lib/capture-release.sh
sha="$(sed -n 's/^CAPTURE_PROBE_SHA256=//p' "$CAPTURE_RELEASE_PIN")"
dir="target/capture-tools/${sha:0:16}"
mkdir -p target/capture-tools
exec 9>"${dir}.lock"
flock 9
whole=1
for t in $CAPTURE_PROBE_TOOLS; do [ -x "$dir/$t" ] || whole=0; done
if [ "$whole" = 0 ]; then
  rm -rf -- "${dir}.new" "$dir"
  capture_release_fetch . probe "${dir}.new"
  mv -- "${dir}.new" "$dir"
fi
printf '%s\n' "$dir"
"#;

/// The path of the pinned release's program `name`.
pub fn tool(name: &str) -> PathBuf {
    let root = Path::new(env!("CARGO_MANIFEST_DIR"));
    let out = Command::new("bash")
        .args(["-c", FETCH])
        .current_dir(root)
        .env_remove("CAPTURE_RELEASE_PIN_FILE")
        .env_remove("CAPTURE_RELEASE_URL")
        .output()
        .expect("run bash");
    assert!(
        out.status.success(),
        "the pinned capture tools: {}",
        String::from_utf8_lossy(&out.stderr)
    );
    let dir = String::from_utf8(out.stdout).expect("utf-8");
    let bin = root.join(dir.trim()).join(name);
    assert!(
        bin.is_file(),
        "{} is not in the pinned release",
        bin.display()
    );
    bin
}
