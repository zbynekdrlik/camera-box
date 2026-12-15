//! Issue 1584 (the SNV renumber): an OBS box's address as a test reads it -- from the committed fact, never a
//! typed literal.
//!
//! The SNV PCs move to new fixed addresses one PC at a time (the renumber table on issue 1584). The address lives
//! on ONE fact line (`STRIH_IP` in `scripts/strih-boxes/<box>.env`, mirrored by its `OBS_FLEET` row; the
//! issue-1361 loader pins both equal, `.claude/rules/obs-fleet-list.md`). A test that means "strih-snv's address"
//! reads it here, so the next flip (stream-snv, resolume-snv) needs no test edit. The python twin is
//! `tests/python/snv_facts_1584.py`.
#![allow(dead_code)]

use std::path::Path;

/// The value of `key` in `box_name`'s committed fact file (`KEY=value`, the value taken literally).
pub fn box_fact(box_name: &str, key: &str) -> String {
    let path = Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("scripts/strih-boxes")
        .join(format!("{box_name}.env"));
    let text =
        std::fs::read_to_string(&path).unwrap_or_else(|e| panic!("read {}: {e}", path.display()));
    let prefix = format!("{key}=");
    text.lines()
        .find_map(|l| l.strip_prefix(prefix.as_str()))
        .unwrap_or_else(|| panic!("{}: no {key} line", path.display()))
        .to_string()
}

/// `box_name`'s rig-LAN address (its `STRIH_IP` fact).
pub fn box_ip(box_name: &str) -> String {
    box_fact(box_name, "STRIH_IP")
}

/// strih-snv's rig-LAN address.
pub fn strih_snv() -> String {
    box_ip("strih-snv")
}

/// stream-snv's rig-LAN address.
pub fn stream_snv() -> String {
    box_ip("stream-snv")
}

/// `text` with every `@STRIH_SNV@` / `@STREAM_SNV@` placeholder replaced by that box's fact address.
pub fn snv(text: &str) -> String {
    text.replace("@STRIH_SNV@", &strih_snv())
        .replace("@STREAM_SNV@", &stream_snv())
}
