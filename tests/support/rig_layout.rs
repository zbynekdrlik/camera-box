//! Issue 1569: the rig layout (scripts/rig_layout.py) as the Rust tests see it, like
//! tests/python/rig_layout_tree_1569.py. Either layout may be the committed one, so a test that fixes the
//! `separate` cameras reads the facts through `separate_boxes()`.

use std::path::PathBuf;
use std::process::Command;
use std::sync::OnceLock;

/// The name of the committed layout (`separate`, `joint` or `None`) and, on `joint`, a `separate` copy of
/// the fact directory at argv[2], both by the real planner.
const PROGRAM: &str = r#"
import pathlib, shutil, sys
root, dest = map(pathlib.Path, sys.argv[1:])
sys.path.insert(0, str(root / "scripts"))
import rig_layout
texts = rig_layout.read_texts(root)
name = rig_layout.layout_of(texts)
if name == "joint":
    shutil.copytree(root / "scripts" / "strih-boxes", dest)
    for box, text in rig_layout.plan(texts, "separate").items():
        (dest / f"{box}.env").write_bytes(text)
print(name)
"#;

/// The layout's name, the fact directory and the temporary directory that holds it on `joint`. A static
/// is never dropped, so that directory stays until the process ends.
type State = (String, PathBuf, Option<tempfile::TempDir>);

fn state() -> &'static State {
    static STATE: OnceLock<State> = OnceLock::new();
    STATE.get_or_init(|| {
        let root = PathBuf::from(env!("CARGO_MANIFEST_DIR"));
        let tmp = tempfile::Builder::new()
            .prefix("separate-layout-")
            .tempdir_in(env!("CARGO_TARGET_TMPDIR"))
            .expect("create temp dir");
        let copy = tmp.path().join("strih-boxes");
        let out = Command::new("python3")
            .args(["-B", "-c", PROGRAM])
            .args([&root, &copy])
            .output()
            .expect("run python3");
        let name = String::from_utf8_lossy(&out.stdout).trim().to_string();
        assert!(
            out.status.success(),
            "rig_layout.py: {}",
            String::from_utf8_lossy(&out.stderr)
        );
        // Neither layout: the committed files, and tests/python/test_rig_layout_1569.py fails on them.
        if name == "joint" {
            (name, copy, Some(tmp))
        } else {
            (name, root.join("scripts/strih-boxes"), None)
        }
    })
}

/// The committed layout's name; `None` (the word) when the fact files are neither.
#[allow(dead_code)] // each test binary that includes this file uses only what it needs
pub fn committed_layout() -> &'static str {
    &state().0
}

/// A fact directory in the `separate` layout, for STRIH_BOXES_DIR: the committed one when it is `separate`.
#[allow(dead_code)]
pub fn separate_boxes() -> &'static str {
    state().1.to_str().expect("a UTF-8 path")
}

/// The cameras (`camN`) the `joint` layout leaves on no strih: `rig_layout.JOINT_OFF`, read by python from
/// scripts/rig_layout.py (issue 1569; cam2 and cam5 since 1.12.2026).
#[allow(dead_code)]
pub fn joint_off() -> Vec<String> {
    let root = PathBuf::from(env!("CARGO_MANIFEST_DIR"));
    const OFF: &str = "import sys\nsys.path.insert(0, sys.argv[1])\nimport rig_layout\n\
                       print(' '.join(rig_layout.JOINT_OFF))";
    let out = Command::new("python3")
        .args(["-B", "-c", OFF])
        .arg(root.join("scripts"))
        .output()
        .expect("run python3");
    assert!(
        out.status.success(),
        "rig_layout.py: {}",
        String::from_utf8_lossy(&out.stderr)
    );
    String::from_utf8_lossy(&out.stdout)
        .split_whitespace()
        .map(|n| format!("cam{n}"))
        .collect()
}
