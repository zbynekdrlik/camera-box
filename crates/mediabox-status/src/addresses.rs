//! Every address the box has (`ip -j addr show`), so dcontroller joins a box's Dante side and its
//! control side as one machine. Loopback (`scope host`) addresses are left out.

use serde::{Deserialize, Serialize};

#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct Address {
    pub ifname: String,
    /// `inet` or `inet6`.
    pub family: String,
    pub address: String,
    pub prefix: u8,
    pub scope: String,
}

#[derive(Deserialize)]
struct Link {
    ifname: String,
    #[serde(default)]
    addr_info: Vec<AddrInfo>,
}

#[derive(Deserialize)]
struct AddrInfo {
    family: Option<String>,
    local: Option<String>,
    prefixlen: Option<u8>,
    scope: Option<String>,
}

/// Parse `ip -j addr show` (a JSON array of links, each with `addr_info`).
pub fn parse_ip_addr_json(text: &str) -> Result<Vec<Address>, String> {
    let links: Vec<Link> = serde_json::from_str(text)
        .map_err(|e| format!("ip -j addr is not the expected JSON: {e}"))?;
    let mut out = Vec::new();
    for link in links {
        for a in link.addr_info {
            let (Some(family), Some(address)) = (a.family, a.local) else {
                continue;
            };
            let scope = a.scope.unwrap_or_default();
            if scope == "host" {
                continue;
            }
            out.push(Address {
                ifname: link.ifname.clone(),
                family,
                address,
                prefix: a.prefixlen.unwrap_or(0),
                scope,
            });
        }
    }
    Ok(out)
}

/// Read the box's addresses now.
pub async fn read() -> Result<Vec<Address>, String> {
    let out =
        crate::runner::run_ok("ip", &["-j", "addr", "show"], crate::runner::READ_TIMEOUT).await?;
    parse_ip_addr_json(&out.stdout)
}

#[cfg(test)]
mod tests {
    use super::*;

    const IP_J: &str = r#"[
      {"ifindex":1,"ifname":"lo","flags":["LOOPBACK","UP"],"addr_info":[
        {"family":"inet","local":"127.0.0.1","prefixlen":8,"scope":"host","label":"lo"},
        {"family":"inet6","local":"::1","prefixlen":128,"scope":"host"}]},
      {"ifindex":2,"ifname":"enp1s0","addr_info":[
        {"family":"inet","local":"10.77.9.62","prefixlen":23,"scope":"global","label":"enp1s0"},
        {"family":"inet6","local":"fe80::1","prefixlen":64,"scope":"link"}]},
      {"ifindex":3,"ifname":"rig0.70","addr_info":[
        {"family":"inet","local":"10.77.7.115","prefixlen":24,"scope":"global","dynamic":true}]},
      {"ifindex":4,"ifname":"wlan0","addr_info":[]},
      {"ifindex":5,"ifname":"eth9"}
    ]"#;

    #[test]
    fn every_address_but_loopback() {
        let a = parse_ip_addr_json(IP_J).unwrap();
        let got: Vec<(&str, &str, u8)> = a
            .iter()
            .map(|x| (x.ifname.as_str(), x.address.as_str(), x.prefix))
            .collect();
        assert_eq!(
            got,
            [
                ("enp1s0", "10.77.9.62", 23),
                ("enp1s0", "fe80::1", 64),
                ("rig0.70", "10.77.7.115", 24)
            ]
        );
        assert_eq!(a[0].family, "inet");
        assert_eq!(a[1].scope, "link");
    }

    #[test]
    fn not_json_is_an_error() {
        assert!(parse_ip_addr_json("garbage").is_err());
        assert!(parse_ip_addr_json("{}").is_err());
        assert_eq!(parse_ip_addr_json("[]").unwrap(), Vec::new());
    }
}
