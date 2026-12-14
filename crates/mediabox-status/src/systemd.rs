//! The system manager through its CLI, read only: `systemctl show` read and parsed. A user unit is
//! read from its files (`crate::userunit`), never through a user manager (that is a PAM login).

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

/// Read one system unit's properties (`systemctl show`, the system manager over the system bus; a
/// property read needs no privilege). A USER unit is never read here: see `crate::userunit`.
pub async fn show(unit: &str) -> Result<UnitProps, String> {
    let out = crate::runner::run_ok(
        "systemctl",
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
}
