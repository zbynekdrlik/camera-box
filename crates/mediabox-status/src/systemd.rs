//! systemd through its CLI: `systemctl show` read and parsed, the on/off state decided, the argv of
//! every systemctl call built in one place (system manager, or a user's manager via `--user -M user@`).

use serde::Serialize;

/// The three properties the agent reads per unit.
pub const SHOW_PROPS: &str = "LoadState,ActiveState,UnitFileState";

/// A unit's properties as `systemctl show -p LoadState,ActiveState,UnitFileState` prints them.
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct UnitProps {
    pub load_state: String,
    pub active_state: String,
    pub unit_file_state: String,
}

/// Whether a unit is switched on, off, or not on the box at all.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
#[serde(rename_all = "lowercase")]
pub enum UnitState {
    On,
    Off,
    /// `LoadState=not-found`: the manifest lists a unit the box does not have.
    Absent,
    /// A state the agent cannot classify (`LoadState=error`, an empty read).
    Unknown,
}

impl UnitState {
    pub fn as_str(self) -> &'static str {
        match self {
            UnitState::On => "on",
            UnitState::Off => "off",
            UnitState::Absent => "absent",
            UnitState::Unknown => "unknown",
        }
    }
}

/// Parse `Key=Value` lines; a missing key stays empty.
pub fn parse_show(text: &str) -> UnitProps {
    let mut p = UnitProps::default();
    for line in text.lines() {
        if let Some((k, v)) = line.split_once('=') {
            let v = v.trim().to_string();
            match k.trim() {
                "LoadState" => p.load_state = v,
                "ActiveState" => p.active_state = v,
                "UnitFileState" => p.unit_file_state = v,
                _ => {}
            }
        }
    }
    p
}

/// The on/off decision. Off = masked (any layer: `LoadState=masked` or a `masked*` unit-file state) or
/// disabled; on = enabled (incl. `-runtime`), or a unit that has no enable state of its own
/// (static / indirect / alias / linked / generated / transient). Absent = not-found.
pub fn unit_state(p: &UnitProps) -> UnitState {
    if p.load_state == "not-found" {
        return UnitState::Absent;
    }
    if p.load_state == "masked" || p.unit_file_state.starts_with("masked") {
        return UnitState::Off;
    }
    match p.unit_file_state.as_str() {
        "disabled" => UnitState::Off,
        "enabled" | "enabled-runtime" | "static" | "indirect" | "alias" | "linked"
        | "linked-runtime" | "generated" | "transient" => UnitState::On,
        _ => UnitState::Unknown,
    }
}

/// The systemctl argv for USER's manager (`None` = the system manager): `--user -M user@ <args>`.
pub fn systemctl_args(user: Option<&str>, args: &[&str]) -> Vec<String> {
    let mut v = Vec::with_capacity(args.len() + 3);
    if let Some(u) = user {
        v.push("--user".to_string());
        v.push("-M".to_string());
        v.push(format!("{u}@"));
    }
    v.extend(args.iter().map(|a| a.to_string()));
    v
}

/// Run `systemctl <args>` against USER's manager.
pub async fn systemctl(
    user: Option<&str>,
    args: &[&str],
    timeout: std::time::Duration,
) -> Result<crate::runner::Output, String> {
    let argv = systemctl_args(user, args);
    let refs: Vec<&str> = argv.iter().map(String::as_str).collect();
    crate::runner::run_ok("systemctl", &refs, timeout).await
}

/// Read one unit's properties.
pub async fn show(user: Option<&str>, unit: &str) -> Result<UnitProps, String> {
    let out = systemctl(
        user,
        &["show", "-p", SHOW_PROPS, unit],
        crate::runner::READ_TIMEOUT,
    )
    .await?;
    let p = parse_show(&out.stdout);
    if p.load_state.is_empty() {
        return Err(format!(
            "systemctl show {unit} printed no LoadState: {:?}",
            out.stdout.trim()
        ));
    }
    Ok(p)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn props(load: &str, active: &str, file: &str) -> UnitProps {
        UnitProps {
            load_state: load.into(),
            active_state: active.into(),
            unit_file_state: file.into(),
        }
    }

    #[test]
    fn show_output_is_parsed_whatever_the_order() {
        let p = parse_show("UnitFileState=enabled\nActiveState=active\nLoadState=loaded\nX=y\n");
        assert_eq!(p, props("loaded", "active", "enabled"));
        let p = parse_show("LoadState=not-found\nActiveState=inactive\nUnitFileState=\n");
        assert_eq!(p, props("not-found", "inactive", ""));
        assert_eq!(parse_show(""), UnitProps::default());
    }

    #[test]
    fn the_on_off_decision() {
        let cases = [
            (props("loaded", "active", "enabled"), UnitState::On),
            (
                props("loaded", "inactive", "enabled-runtime"),
                UnitState::On,
            ),
            (props("loaded", "active", "static"), UnitState::On),
            (props("loaded", "active", "indirect"), UnitState::On),
            (props("loaded", "inactive", "disabled"), UnitState::Off),
            (props("masked", "inactive", "masked"), UnitState::Off),
            (props("loaded", "inactive", "masked"), UnitState::Off),
            (
                props("loaded", "inactive", "masked-runtime"),
                UnitState::Off,
            ),
            (props("masked", "active", "enabled"), UnitState::Off),
            (props("not-found", "inactive", ""), UnitState::Absent),
            (props("error", "inactive", "bad"), UnitState::Unknown),
            (props("loaded", "active", ""), UnitState::Unknown),
        ];
        for (p, want) in cases {
            assert_eq!(unit_state(&p), want, "{p:?}");
        }
        assert_eq!(UnitState::Absent.as_str(), "absent");
        assert_eq!(UnitState::On.as_str(), "on");
        assert_eq!(UnitState::Off.as_str(), "off");
        assert_eq!(UnitState::Unknown.as_str(), "unknown");
    }

    #[test]
    fn a_user_unit_goes_to_that_users_manager() {
        assert_eq!(
            systemctl_args(None, &["stop", "camera-box.service"]),
            ["stop", "camera-box.service"]
        );
        assert_eq!(
            systemctl_args(Some("newlevel"), &["stop", "strih-obs.service"]),
            ["--user", "-M", "newlevel@", "stop", "strih-obs.service"]
        );
    }
}
