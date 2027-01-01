//! mediabox-status (issue 1602): the MACHINE SERVICE of a media box, dcontroller's rig-service contract
//! v2 section 4 (`app: "machine"`). It names the machine (from the identity file) and lists every rig
//! service the box can run, also those that are off or down, with where each one's own status is. It
//! switches nothing: each service owns its own on/off (airuleset#1484). The HTTP surface is in [`http`].
//!
//! Inputs: the manifest (`/etc/mediabox/services.json`) and the identity file
//! (`/etc/mediabox/machine.json`), both written by setup from the box facts through
//! `scripts/mediabox_manifest.py`; the system units through ONE `systemctl show`; a user unit from its
//! files and cgroup ([`userunit`]); each service's own status and version. Every external command goes
//! through [`runner`]; the decisions are pure functions with unit tests.

pub mod changelog;
pub mod http;
pub mod identity;
pub mod manifest;
pub mod network;
pub mod probe;
pub mod runner;
pub mod status;
pub mod systemd;
pub mod userunit;
pub mod version;
pub mod wanted;

use std::path::PathBuf;

/// The agent's fixed port on every box (the rig's port map: 8890 lease, 8891 program audio, 8896 video,
/// 8898 dsync, 8899 bundle state).
pub const DEFAULT_LISTEN: &str = "0.0.0.0:8893";
pub const DEFAULT_MANIFEST: &str = "/etc/mediabox/services.json";
/// The machine identity file of contract v2 section 2.
pub const DEFAULT_IDENTITY: &str = "/etc/mediabox/machine.json";

/// Where the agent reads and writes; every path is overridable (the tests run a fake box).
#[derive(Debug, Clone)]
pub struct Config {
    pub manifest_path: PathBuf,
    pub identity_path: PathBuf,
    /// The filesystem root user units are read under (`/`; a test's fake root).
    pub fs_root: PathBuf,
}
