//! systemd through its CLI, read only: `systemctl show` read and parsed, the argv of every systemctl
//! call built in one place (system manager, or a user's manager via `--user -M user@`).

/// The three properties the agent reads per unit.
pub const SHOW_PROPS: &str = "LoadState,ActiveState,UnitFileState";

/// A unit's properties as `systemctl show -p LoadState,ActiveState,UnitFileState` prints them.
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct UnitProps {
    pub load_state: String,
    pub active_state: String,
    pub unit_file_state: String,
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
