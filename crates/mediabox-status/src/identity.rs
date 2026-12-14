//! The machine identity file, `/etc/mediabox/machine.json` (rig-service contract v2 section 2).
//!
//! Root writes it from the box facts (`scripts/mediabox_manifest.py`, `{name, venue, addresses}`);
//! every service on the box takes `machine.name` / `machine.addresses` from it and never derives the
//! name itself. The machine service reads it on every request. A missing or invalid file is a problem
//! the status names, never a guess (no hostname fallback). A reader ignores fields it does not know.

use serde::{Deserialize, Serialize};
use std::net::Ipv4Addr;
use std::path::Path;

#[derive(Debug, Clone, PartialEq, Eq, Deserialize, Serialize)]
pub struct Identity {
    /// The machine's rig name (`cam2`, `strih-snv`, `mediabox-besiedka-snv`).
    pub name: String,
    pub venue: String,
    /// Every IPv4 address it has on the rig's networks (the control LAN, the Dante network).
    pub addresses: Vec<String>,
    /// The box's Dante leg: `none`, `dhcp` or `fixed` (absent = not said).
    #[serde(default)]
    pub dante: Option<String>,
    /// Its Dante address once known (fixed in the facts, or written by the lease hook); one of
    /// `addresses`.
    #[serde(default)]
    pub dante_address: Option<String>,
}

impl Identity {
    /// The box has a Dante leg whose address the file does not hold yet.
    pub fn dante_address_missing(&self) -> bool {
        matches!(self.dante.as_deref(), Some("dhcp" | "fixed")) && self.dante_address.is_none()
    }
}

fn is_word(s: &str) -> bool {
    let mut chars = s.chars();
    matches!(chars.next(), Some(c) if c.is_ascii_lowercase() || c.is_ascii_digit())
        && chars.all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || c == '-')
}

/// A unicast IPv4 a machine holds on a rig network: never loopback, link-local, unspecified,
/// broadcast or multicast (section 2 leaves loopback and link-local out).
pub fn is_rig_ipv4(s: &str) -> bool {
    s.parse::<Ipv4Addr>().is_ok_and(|a| {
        a.to_string() == s
            && !(a.is_loopback()
                || a.is_link_local()
                || a.is_unspecified()
                || a.is_broadcast()
                || a.is_multicast())
    })
}

/// Parse and validate identity JSON.
pub fn parse(text: &str) -> Result<Identity, String> {
    let id: Identity = serde_json::from_str(text).map_err(|e| e.to_string())?;
    if !is_word(&id.name) {
        return Err(format!("name {:?} is not a rig name", id.name));
    }
    if !is_word(&id.venue) {
        return Err(format!("venue {:?} is not a word", id.venue));
    }
    if id.addresses.is_empty() {
        return Err("it lists no address".to_string());
    }
    if let Some(bad) = id.addresses.iter().find(|a| !is_rig_ipv4(a)) {
        return Err(format!("address {bad:?} is not a unicast IPv4 rig address"));
    }
    match (id.dante.as_deref(), id.dante_address.as_deref()) {
        (None | Some("none"), Some(a)) => {
            return Err(format!("dante_address {a:?} without a Dante leg"))
        }
        (Some("fixed"), None) => return Err("a fixed Dante leg without its dante_address".into()),
        (Some(d), _) if !matches!(d, "none" | "dhcp" | "fixed") => {
            return Err(format!("dante {d:?} is not none, dhcp or fixed"))
        }
        (_, Some(a)) if !id.addresses.iter().any(|x| x == a) => {
            return Err(format!("dante_address {a:?} is not one of the addresses"))
        }
        _ => {}
    }
    Ok(id)
}

/// Read and validate the identity file.
pub fn load(path: &Path) -> Result<Identity, String> {
    let text = std::fs::read_to_string(path).map_err(|e| {
        format!(
            "cannot read the machine identity file {}: {e}",
            path.display()
        )
    })?;
    parse(&text).map_err(|e| {
        format!(
            "the machine identity file {} is invalid: {e}",
            path.display()
        )
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_generated_identity_parses() {
        let id = parse(
            r#"{"name":"strih-snv","venue":"snv","addresses":["10.77.9.202","10.77.7.115"]}"#,
        )
        .unwrap();
        assert_eq!(id.name, "strih-snv");
        assert_eq!(id.venue, "snv");
        assert_eq!(id.addresses, ["10.77.9.202", "10.77.7.115"]);
        let id =
            parse(r#"{"name":"cam2","venue":"snv","addresses":["10.77.9.62"],"later":1}"#).unwrap();
        assert_eq!(id.name, "cam2", "an unknown field is ignored");
    }

    #[test]
    fn a_wrong_identity_is_refused_by_name() {
        for (text, needle) in [
            ("{", "EOF"),
            (
                r#"{"venue":"snv","addresses":["10.0.0.5"]}"#,
                "missing field `name`",
            ),
            (
                r#"{"name":"CAM2","venue":"snv","addresses":["10.0.0.5"]}"#,
                "not a rig name",
            ),
            (
                r#"{"name":"cam2","venue":"","addresses":["10.0.0.5"]}"#,
                "venue",
            ),
            (
                r#"{"name":"cam2","venue":"snv","addresses":[]}"#,
                "no address",
            ),
            (
                r#"{"name":"cam2","venue":"snv","addresses":["127.0.0.1"]}"#,
                "\"127.0.0.1\"",
            ),
            (
                r#"{"name":"cam2","venue":"snv","addresses":["169.254.3.4"]}"#,
                "\"169.254.3.4\"",
            ),
            (
                r#"{"name":"cam2","venue":"snv","addresses":["fe80::1"]}"#,
                "\"fe80::1\"",
            ),
            (
                r#"{"name":"cam2","venue":"snv","addresses":["10.0.0"]}"#,
                "\"10.0.0\"",
            ),
            (
                r#"{"name":"cam2","venue":"snv","addresses":["224.0.0.1"]}"#,
                "\"224.0.0.1\"",
            ),
            (
                r#"{"name":"cam2","venue":"snv","addresses":["255.255.255.255"]}"#,
                "255",
            ),
            (
                r#"{"name":"cam2","venue":"snv","addresses":["0.0.0.0"]}"#,
                "\"0.0.0.0\"",
            ),
        ] {
            let e = parse(text).unwrap_err();
            assert!(e.contains(needle), "{text}: {e}");
        }
    }

    #[test]
    fn the_dante_leg() {
        let base = r#""name":"strih-snv","venue":"snv","addresses":["10.77.9.202","10.77.7.115"]"#;
        let ok = |extra: &str| parse(&format!("{{{base}{extra}}}"));
        assert!(ok(r#","dante":"dhcp""#).unwrap().dante_address_missing());
        assert!(!ok(r#","dante":"dhcp","dante_address":"10.77.7.115""#)
            .unwrap()
            .dante_address_missing());
        assert!(!ok(r#","dante":"none""#).unwrap().dante_address_missing());
        assert!(!ok("").unwrap().dante_address_missing(), "not said");
        assert!(!ok(r#","dante":"fixed","dante_address":"10.77.7.115""#)
            .unwrap()
            .dante_address_missing());
        for (extra, needle) in [
            (r#","dante":"fixed""#, "without its dante_address"),
            (r#","dante":"wifi""#, "not none, dhcp or fixed"),
            (
                r#","dante":"none","dante_address":"10.77.7.115""#,
                "without a Dante leg",
            ),
            (r#","dante_address":"10.77.7.115""#, "without a Dante leg"),
            (
                r#","dante":"dhcp","dante_address":"10.77.7.9""#,
                "not one of the addresses",
            ),
        ] {
            let e = ok(extra).unwrap_err();
            assert!(e.contains(needle), "{extra}: {e}");
        }
    }

    #[test]
    fn load_names_the_file() {
        let e = load(Path::new("/nonexistent/machine.json")).unwrap_err();
        assert!(
            e.contains("cannot read the machine identity file /nonexistent/machine.json"),
            "{e}"
        );
        let d = tempfile::tempdir().unwrap();
        let p = d.path().join("machine.json");
        std::fs::write(&p, r#"{"name":"cam2"}"#).unwrap();
        let e = load(&p).unwrap_err();
        assert!(e.contains("is invalid: missing field"), "{e}");
        std::fs::write(
            &p,
            r#"{"name":"cam2","venue":"snv","addresses":["10.77.9.62"]}"#,
        )
        .unwrap();
        assert_eq!(load(&p).unwrap().addresses, ["10.77.9.62"]);
    }
}
