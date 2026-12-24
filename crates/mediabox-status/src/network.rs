//! The machine's wired network cards: link, speed and duplex (issue 1649, for dcontroller's rig check).
//!
//! Reading `speed` or `duplex` asks the card's driver, and on a USB card that is traffic to the card, on a
//! box that may be on air. So they are read once per link: again only when the kernel's own counter
//! `carrier_changes` or the card's index moved. A new speed or duplex always comes with a link change.

use serde::Serialize;
use std::collections::{BTreeMap, HashMap};
use std::path::Path;
use std::sync::Mutex;

/// One wired card. `speed_mbit` / `duplex` are `null` when the link is down or the driver does not say.
#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct Card {
    /// `up` | `down` | `unknown` (unreadable: the card is switched off).
    pub link: &'static str,
    pub speed_mbit: Option<u32>,
    pub duplex: Option<String>,
}

/// The values of one standing link: (card index, link changes) -> what the driver said.
#[derive(Debug, Default)]
pub struct Links(Mutex<HashMap<String, (String, Card)>>);

fn word(path: &Path) -> Option<String> {
    let text = std::fs::read_to_string(path).ok()?;
    let text = text.trim();
    (!text.is_empty()).then(|| text.to_string())
}

impl Links {
    /// Every wired card under `root`, by name. A card has a `device`; a bridge, a VLAN or a tunnel has
    /// none, and a wireless one has no duplex.
    pub fn read(&self, root: &Path) -> BTreeMap<String, Card> {
        let mut out = BTreeMap::new();
        let Ok(dir) = std::fs::read_dir(root.join("sys/class/net")) else {
            tracing::warn!(root = %root.display(), "the network cards cannot be listed");
            return out;
        };
        let mut known = self.0.lock().unwrap_or_else(|e| e.into_inner());
        for entry in dir.flatten() {
            let (path, name) = (
                entry.path(),
                entry.file_name().to_string_lossy().into_owned(),
            );
            if !path.join("device").exists() || path.join("wireless").exists() {
                continue;
            }
            let card = Self::card(&path, &name, &mut known);
            out.insert(name, card);
        }
        known.retain(|name, _| out.contains_key(name));
        out
    }

    fn card(path: &Path, name: &str, known: &mut HashMap<String, (String, Card)>) -> Card {
        let link = match word(&path.join("carrier")).as_deref() {
            Some("1") => "up",
            Some("0") => "down",
            _ => "unknown",
        };
        if link != "up" {
            known.remove(name);
            return Card {
                link,
                speed_mbit: None,
                duplex: None,
            };
        }
        let id = word(&path.join("ifindex"))
            .zip(word(&path.join("carrier_changes")))
            .map(|(index, changes)| format!("{index} {changes}"));
        if let (Some(id), Some((seen, card))) = (&id, known.get(name)) {
            if id == seen {
                return card.clone();
            }
        }
        let card = Card {
            link,
            speed_mbit: word(&path.join("speed"))
                .and_then(|s| s.parse().ok())
                .filter(|s| *s > 0),
            duplex: word(&path.join("duplex")).filter(|d| d == "full" || d == "half"),
        };
        tracing::info!(card = name, speed_mbit = ?card.speed_mbit, duplex = ?card.duplex, "network link read");
        // An incomplete answer is asked for again, never remembered.
        match id {
            Some(id) if card.speed_mbit.is_some() && card.duplex.is_some() => {
                known.insert(name.to_string(), (id, card.clone()));
            }
            _ => {
                known.remove(name);
            }
        }
        card
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::fs;

    fn nic(root: &Path, name: &str, files: &[(&str, &str)]) {
        let d = root.join("sys/class/net").join(name);
        fs::create_dir_all(&d).unwrap();
        for (f, text) in files {
            if text.is_empty() {
                fs::create_dir_all(d.join(f)).unwrap();
            } else {
                fs::write(d.join(f), text).unwrap();
            }
        }
    }

    fn wired(root: &Path, changes: &str, speed: &str, duplex: &str) {
        nic(
            root,
            "rig0",
            &[
                ("device", ""),
                ("ifindex", "3\n"),
                ("carrier", "1\n"),
                ("carrier_changes", changes),
                ("speed", speed),
                ("duplex", duplex),
            ],
        );
    }

    fn up(speed: Option<u32>, duplex: Option<&str>) -> Card {
        Card {
            link: "up",
            speed_mbit: speed,
            duplex: duplex.map(str::to_string),
        }
    }

    #[test]
    fn only_wired_cards_are_named() {
        let t = tempfile::tempdir().unwrap();
        wired(t.path(), "1\n", "100\n", "half\n");
        nic(t.path(), "rig0.70", &[("carrier", "1\n")]);
        nic(t.path(), "wlo1", &[("device", ""), ("wireless", "")]);
        nic(t.path(), "eno1", &[("device", ""), ("carrier", "0\n")]);
        nic(t.path(), "eno2", &[("device", "")]);
        let got = Links::default().read(t.path());
        assert_eq!(got.keys().collect::<Vec<_>>(), ["eno1", "eno2", "rig0"]);
        assert_eq!(got["rig0"], up(Some(100), Some("half")));
        assert_eq!((got["eno1"].link, got["eno1"].speed_mbit), ("down", None));
        assert_eq!(got["eno2"].link, "unknown");
    }

    #[test]
    fn the_driver_is_asked_again_only_after_a_link_change() {
        let (t, links) = (tempfile::tempdir().unwrap(), Links::default());
        wired(t.path(), "1\n", "2500\n", "full\n");
        assert_eq!(links.read(t.path())["rig0"], up(Some(2500), Some("full")));
        // Files that changed without a link change prove that the second read did not open them.
        wired(t.path(), "1\n", "10\n", "half\n");
        assert_eq!(links.read(t.path())["rig0"], up(Some(2500), Some("full")));
        wired(t.path(), "3\n", "10\n", "half\n");
        assert_eq!(links.read(t.path())["rig0"], up(Some(10), Some("half")));
    }

    #[test]
    fn an_unknown_answer_is_null_and_asked_again() {
        let (t, links) = (tempfile::tempdir().unwrap(), Links::default());
        wired(t.path(), "1\n", "-1\n", "unknown\n");
        assert_eq!(links.read(t.path())["rig0"], up(None, None));
        // A driver's 0 is no speed, and one known half of the answer is not remembered.
        wired(t.path(), "1\n", "0\n", "full\n");
        assert_eq!(links.read(t.path())["rig0"], up(None, Some("full")));
        wired(t.path(), "1\n", "100\n", "unknown\n");
        assert_eq!(links.read(t.path())["rig0"], up(Some(100), None));
        wired(t.path(), "1\n", "1000\n", "full\n");
        assert_eq!(links.read(t.path())["rig0"], up(Some(1000), Some("full")));
    }

    #[test]
    fn no_card_list_is_empty() {
        assert!(Links::default().read(Path::new("/nonexistent")).is_empty());
    }
}
