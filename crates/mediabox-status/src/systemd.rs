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

/// How long the one `systemctl show` of a status read may take (a stalled PID 1 / dbus).
pub const SHOW_TIMEOUT: std::time::Duration = std::time::Duration::from_millis(1500);

/// Pure: the blocks of a multi-unit `systemctl show -p ...` (one per unit, in argument order,
/// separated by a blank line). `Err` unless there are exactly N blocks, each with a `LoadState`.
pub fn parse_show_many(text: &str, n: usize) -> Result<Vec<UnitProps>, String> {
    let blocks: Vec<UnitProps> = text
        .split("\n\n")
        .map(str::trim)
        .filter(|b| !b.is_empty())
        .map(parse_show)
        .collect();
    if blocks.len() != n || blocks.iter().any(|p| p.load_state.is_empty()) {
        return Err(format!(
            "systemctl show printed {} unit blocks for {n} units: {:?}",
            blocks.len(),
            text.trim()
        ));
    }
    Ok(blocks)
}

/// Read every system unit of UNITS in ONE `systemctl show` (the system manager over the system bus; a
/// property read needs no privilege), bounded by [`SHOW_TIMEOUT`]. One result per unit, same order;
/// a failed or stalled call is the same error for each. A USER unit is never read here: see
/// `crate::userunit`.
pub async fn show_many(units: &[String]) -> Vec<Result<UnitProps, String>> {
    if units.is_empty() {
        return Vec::new();
    }
    let mut args = vec!["show", "-p", SHOW_PROPS];
    args.extend(units.iter().map(String::as_str));
    let read = crate::runner::run_ok("systemctl", &args, SHOW_TIMEOUT)
        .await
        .and_then(|out| parse_show_many(&out.stdout, units.len()));
    match read {
        Ok(props) => props.into_iter().map(Ok).collect(),
        Err(e) => units.iter().map(|_| Err(e.clone())).collect(),
    }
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
    fn a_multi_unit_show_is_split_per_unit() {
        let text = "LoadState=loaded\nActiveState=active\nUnitFileState=enabled\n\n\
                    LoadState=not-found\nActiveState=inactive\nUnitFileState=\n";
        let v = parse_show_many(text, 2).unwrap();
        assert_eq!(v[0], props("loaded", "active", "enabled"));
        assert_eq!(v[1], props("not-found", "inactive", ""));
        let e = parse_show_many(text, 3).unwrap_err();
        assert!(e.contains("2 unit blocks for 3 units"), "{e}");
        assert!(
            parse_show_many("ActiveState=active\n", 1).is_err(),
            "no LoadState"
        );
        assert_eq!(parse_show_many("", 0).unwrap(), Vec::new());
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
