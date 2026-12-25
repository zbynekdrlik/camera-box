//! The system manager through its CLI, read only: `systemctl show` read and parsed. A user unit is
//! read from its files (`crate::userunit`), never through a user manager (that is a PAM login).

/// The properties the agent reads per unit.
pub const SHOW_PROPS: &str =
    "LoadState,ActiveState,UnitFileState,ConditionResult,ConditionTimestamp";

/// A unit's properties as `systemctl show -p` [`SHOW_PROPS`] prints them.
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct UnitProps {
    pub load_state: String,
    pub active_state: String,
    pub unit_file_state: String,
    /// `no` = the unit's own `Condition...=` refused its LAST start; systemd judges it only at a start.
    /// Empty for a user unit (its files do not hold it).
    pub condition_result: String,
    /// When systemd judged it; empty = no start since the boot, and `condition_result` then says `no` too.
    pub condition_timestamp: String,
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
                "ConditionResult" => p.condition_result = v,
                "ConditionTimestamp" => p.condition_timestamp = v,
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
        // A timeout is a stalled manager: one call per unit would only stall N times.
        Err(e) if e.contains("timed out") => units.iter().map(|_| Err(e.clone())).collect(),
        // systemctl fails the WHOLE call for one unit it cannot take: read unit by unit, so only that
        // one stays unreadable.
        Err(e) => {
            tracing::warn!(error = %e, "the batched systemctl show failed; reading unit by unit");
            // Concurrently, so the whole fallback stays within one SHOW_TIMEOUT.
            let mut set = tokio::task::JoinSet::new();
            for (i, u) in units.iter().cloned().enumerate() {
                set.spawn(async move {
                    let one = crate::runner::run_ok(
                        "systemctl",
                        &["show", "-p", SHOW_PROPS, &u],
                        SHOW_TIMEOUT,
                    )
                    .await
                    .and_then(|o| parse_show_many(&o.stdout, 1))
                    .map(|mut v| v.remove(0));
                    (i, one)
                });
            }
            let mut out: Vec<Result<UnitProps, String>> = units
                .iter()
                .map(|_| Err("the unit's read task failed".to_string()))
                .collect();
            while let Some(joined) = set.join_next().await {
                if let Ok((i, one)) = joined {
                    out[i] = one;
                }
            }
            out
        }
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
            ..UnitProps::default()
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
        let p = parse_show("LoadState=loaded\nConditionResult=no\n");
        assert_eq!(p.condition_result, "no");
        for key in ["ConditionResult", "ConditionTimestamp"] {
            assert!(SHOW_PROPS.split(',').any(|k| k == key), "{key}");
        }
    }
}
