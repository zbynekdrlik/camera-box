//! mediabox-status (issue 1602): one small agent on every media box. It says the box's name, every
//! address it has and every service it can run with its state (running, its own health and version,
//! where its own status is). It switches nothing: each service owns its own on/off.
//!
//! - `GET /api/status`   the machine status (the rig-service contract floor + `machine`)
//! - `GET /api/machines` the venue's boxes (name + status URL), from the manifest
//!
//! Inputs: the manifest (`/etc/mediabox/services.json`, written by setup from the box facts through
//! `scripts/mediabox_manifest.py`), systemd and `ip` through their CLIs, each service's own status.
//! Every external command goes through [`runner`]; the decisions are pure functions with unit tests.

pub mod addresses;
pub mod http;
pub mod manifest;
pub mod probe;
pub mod runner;
pub mod status;
pub mod systemd;
pub mod version;

use std::path::PathBuf;

/// The agent's fixed port on every box (the rig's port map: 8890 lease, 8891 program audio, 8896 video,
/// 8898 dsync, 8899 bundle state).
pub const DEFAULT_LISTEN: &str = "0.0.0.0:8893";
pub const DEFAULT_MANIFEST: &str = "/etc/mediabox/services.json";

/// Where the agent reads and writes; every path is overridable (the tests run a fake box).
#[derive(Debug, Clone)]
pub struct Config {
    pub manifest_path: PathBuf,
}
