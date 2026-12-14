//! `PUT /api/services/<id>` `{"state":"on"|"off"}`: switch one service on or off, persistently.
//!
//! Off = the units stopped, disabled and MASKED (nothing restarts them, they use no CPU and send
//! nothing); on = unmasked, enabled and started. The refusals ([`decide`], [`authorize`]) are pure and
//! map to `4xx {"error"}`; [`apply`] runs the change through the ro window of `crate::rootfs` when the
//! root is read-only.
//!
//! **The mask.** `systemctl mask` refuses a unit whose file sits in the manager's config directory
//! (`Failed to mask unit: File /etc/systemd/system/camera-box.service already exists.`): exactly where
//! setup installs camera-box, intercom-cambox and the OBS user unit (`~/.config/systemd/user`). Its
//! `--force` would REPLACE the unit file with the `/dev/null` link. So the agent writes the same mask one
//! layer higher in the unit search path: a `/dev/null` link in the manager's control directory
//! (`/etc/systemd/system.control/<unit>`, `~<user>/.config/systemd/user.control/<unit>`). systemd reads
//! it as masked (`LoadState=masked`, `UnitFileState=masked`, a start is refused) and the unit file stays
//! untouched. `systemctl unmask` does not remove a control-dir link: switch back on through the agent,
//! or remove the link and `daemon-reload`.

use crate::manifest::{Manifest, ServiceDef};
use crate::rootfs::{self, RootMode};
use crate::runner::{self, CHANGE_TIMEOUT, READ_TIMEOUT};
use crate::systemd::{self, UnitState};
use axum::http::StatusCode;
use serde::Deserialize;
use std::os::unix::fs::MetadataExt;
use std::path::{Path, PathBuf};

/// The asked state.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Want {
    On,
    Off,
}

impl Want {
    pub fn as_str(self) -> &'static str {
        match self {
            Want::On => "on",
            Want::Off => "off",
        }
    }
}

/// A refused request: the HTTP status and the box's own reason (`{"error": "<text>"}`).
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Refusal {
    pub status: StatusCode,
    pub error: String,
}

impl Refusal {
    fn new(status: StatusCode, error: impl Into<String>) -> Self {
        Refusal {
            status,
            error: error.into(),
        }
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Body {
    state: String,
}

/// Parse the request body: exactly `{"state":"on"}` or `{"state":"off"}`.
pub fn parse_body(body: &[u8]) -> Result<Want, Refusal> {
    let b: Body = serde_json::from_slice(body).map_err(|e| {
        Refusal::new(
            StatusCode::BAD_REQUEST,
            format!("the body must be {{\"state\":\"on\"|\"off\"}}: {e}"),
        )
    })?;
    match b.state.as_str() {
        "on" => Ok(Want::On),
        "off" => Ok(Want::Off),
        other => Err(Refusal::new(
            StatusCode::BAD_REQUEST,
            format!("state {other:?} is neither \"on\" nor \"off\""),
        )),
    }
}

/// The bearer check: the box's token must be set up (503 when not), the header must carry it (401).
pub fn authorize(header: Option<&str>, token: Result<&[u8], &str>) -> Result<(), Refusal> {
    let token = token.map_err(|e| {
        Refusal::new(
            StatusCode::SERVICE_UNAVAILABLE,
            format!("switching is not set up on this box: {e}"),
        )
    })?;
    match crate::token::bearer(header) {
        None => Err(Refusal::new(
            StatusCode::UNAUTHORIZED,
            "a switch needs the rig's bearer token (Authorization: Bearer <token>)",
        )),
        Some(t) if crate::token::ct_eq(t.as_bytes(), token) => Ok(()),
        Some(_) => Err(Refusal::new(
            StatusCode::UNAUTHORIZED,
            "the bearer token is not this rig's",
        )),
    }
}

/// Which service, and is it one the box lets switch: 404 unknown, 422 not switchable, 400 bad body.
pub fn decide<'m>(
    m: &'m Manifest,
    id: &str,
    body: &[u8],
) -> Result<(&'m ServiceDef, Want), Refusal> {
    let svc = m.service(id).ok_or_else(|| {
        let known: Vec<&str> = m.services.iter().map(|s| s.id.as_str()).collect();
        Refusal::new(
            StatusCode::NOT_FOUND,
            format!(
                "{} has no service {id:?} (it has: {})",
                m.machine,
                known.join(", ")
            ),
        )
    })?;
    if !svc.switchable {
        return Err(Refusal::new(
            StatusCode::UNPROCESSABLE_ENTITY,
            format!(
                "{id} is not switchable on {}: it keeps the box reachable or in time, or it is this agent",
                m.machine
            ),
        ));
    }
    Ok((svc, parse_body(body)?))
}

/// The service's state as the switch sees it: the main unit's on/off, and whether every unit already
/// is where WANT puts it (then nothing is changed and no window is opened).
pub fn settled(units: &[(UnitState, String)], want: Want) -> bool {
    !units.is_empty()
        && units.iter().all(|(state, active)| match want {
            Want::Off => {
                *state == UnitState::Off
                    && !matches!(active.as_str(), "active" | "activating" | "reloading")
            }
            Want::On => *state == UnitState::On && active == "active",
        })
}

/// Where the switch writes its masks.
#[derive(Debug, Clone)]
pub struct MaskDirs {
    /// The system manager's control directory (`/etc/systemd/system.control`).
    pub system: PathBuf,
}

/// The control directory of SVC's manager, and the owner a user-manager mask must carry.
async fn mask_dir(
    dirs: &MaskDirs,
    user: Option<&str>,
) -> Result<(PathBuf, Option<(u32, u32)>), String> {
    let Some(user) = user else {
        return Ok((dirs.system.clone(), None));
    };
    let out = runner::run_ok("getent", &["passwd", user], READ_TIMEOUT).await?;
    let fields: Vec<&str> = out.stdout.trim().split(':').collect();
    let (Some(uid), Some(gid), Some(home)) = (
        fields.get(2).and_then(|v| v.parse::<u32>().ok()),
        fields.get(3).and_then(|v| v.parse::<u32>().ok()),
        fields.get(5).filter(|h| h.starts_with('/')),
    ) else {
        return Err(format!(
            "getent passwd {user} printed no usable entry: {:?}",
            out.stdout.trim()
        ));
    };
    Ok((
        Path::new(home).join(".config/systemd/user.control"),
        Some((uid, gid)),
    ))
}

fn is_our_mask(p: &Path) -> bool {
    std::fs::read_link(p).is_ok_and(|t| t == Path::new("/dev/null"))
}

/// Write the `/dev/null` mask link for UNIT in DIR (creating DIR); an existing foreign file is refused.
fn write_mask(dir: &Path, unit: &str, owner: Option<(u32, u32)>) -> Result<(), String> {
    let link = dir.join(unit);
    if is_our_mask(&link) {
        return Ok(());
    }
    if std::fs::symlink_metadata(&link).is_ok() {
        return Err(format!(
            "{} exists and is not a /dev/null mask: not touched",
            link.display()
        ));
    }
    if !dir.is_dir() {
        std::fs::create_dir_all(dir)
            .map_err(|e| format!("cannot create {}: {e}", dir.display()))?;
        if let Some((uid, gid)) = owner {
            std::os::unix::fs::chown(dir, Some(uid), Some(gid))
                .map_err(|e| format!("cannot chown {}: {e}", dir.display()))?;
        }
    }
    std::os::unix::fs::symlink("/dev/null", &link)
        .map_err(|e| format!("cannot write the mask {}: {e}", link.display()))?;
    if let Some((uid, gid)) = owner {
        std::os::unix::fs::lchown(&link, Some(uid), Some(gid))
            .map_err(|e| format!("cannot chown {}: {e}", link.display()))?;
    }
    tracing::info!(mask = %link.display(), "mask written");
    Ok(())
}

/// Remove UNIT's mask link from DIR; only a `/dev/null` link is ever removed.
fn remove_mask(dir: &Path, unit: &str) -> Result<(), String> {
    let link = dir.join(unit);
    match std::fs::symlink_metadata(&link) {
        Err(_) => Ok(()),
        Ok(_) if is_our_mask(&link) => {
            std::fs::remove_file(&link)
                .map_err(|e| format!("cannot remove the mask {}: {e}", link.display()))?;
            tracing::info!(mask = %link.display(), "mask removed");
            Ok(())
        }
        Ok(m) => Err(format!(
            "{} is not a /dev/null mask (a {} owned by uid {}): not touched",
            link.display(),
            if m.file_type().is_symlink() {
                "symlink"
            } else {
                "file"
            },
            m.uid()
        )),
    }
}

/// What a switch did.
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct Applied {
    /// A read-only root was opened and closed (verified ro) around the change.
    pub window: bool,
    /// The step that failed, if any (the response is then a 500 naming it).
    pub error: Option<String>,
}

async fn sysctl(user: Option<&str>, args: &[&str]) -> Result<(), String> {
    match systemd::systemctl(user, args, CHANGE_TIMEOUT).await {
        Ok(_) => {
            tracing::info!(user = ?user, ?args, "switch step: systemctl ok");
            Ok(())
        }
        Err(e) => {
            tracing::error!(user = ?user, ?args, error = %e, "switch step: systemctl failed");
            Err(e)
        }
    }
}

/// The change itself, by the ro-window doctrine (`.claude/rules/ro-window.md`):
///
/// - off: `systemctl stop` (before the window), then inside it `disable --no-reload` + the mask link,
///   close, `daemon-reload`;
/// - on: inside the window the mask link removed, `unmask --no-reload`, `enable --no-reload`; close;
///   `daemon-reload`; `start` only after a verified close and only when every step before it held.
///
/// A rw root (strih / stream boxes, an SBC before its first ro boot) opens no window. An unreadable root
/// mode refuses the change before anything is touched.
pub async fn apply(svc: &ServiceDef, want: Want, dirs: &MaskDirs) -> Applied {
    let user = svc.user.as_deref();
    let mut applied = Applied::default();
    let mode = rootfs::read_root_mode().await;
    if let RootMode::Unknown(why) = &mode {
        applied.error = Some(format!(
            "the root's mount mode is unreadable ({why}); nothing was changed"
        ));
        return applied;
    }
    let (dir, owner) = match mask_dir(dirs, user).await {
        Ok(d) => d,
        Err(e) => {
            applied.error = Some(format!(
                "cannot find where {}'s mask goes: {e}; nothing was changed",
                svc.id
            ));
            return applied;
        }
    };
    if want == Want::Off {
        for unit in svc.units.iter().rev() {
            if let Err(e) = sysctl(user, &["stop", unit]).await {
                applied.error = Some(format!("{e}; nothing else was changed"));
                return applied;
            }
        }
    }
    if mode == RootMode::Ro {
        if let Err(e) = rootfs::open_rw().await {
            applied.error = Some(match want {
                Want::Off => format!("{e}; the service is STOPPED but still enabled (it starts again at the next boot)"),
                Want::On => e,
            });
            return applied;
        }
        applied.window = true;
    }
    let mut step_error = None;
    for unit in &svc.units {
        let r = match want {
            Want::Off => match sysctl(user, &["disable", "--no-reload", unit]).await {
                Ok(()) => write_mask(&dir, unit, owner),
                Err(e) => Err(e),
            },
            Want::On => match remove_mask(&dir, unit) {
                Ok(()) => match sysctl(user, &["unmask", "--no-reload", unit]).await {
                    Ok(()) => sysctl(user, &["enable", "--no-reload", unit]).await,
                    Err(e) => Err(e),
                },
                Err(e) => Err(e),
            },
        };
        if let Err(e) = r {
            step_error = Some(e);
            break;
        }
    }
    let close_error = if applied.window {
        rootfs::close_ro().await.err()
    } else {
        None
    };
    let reload_error = sysctl(user, &["daemon-reload"]).await.err();
    let mut errors: Vec<String> = [
        step_error.clone(),
        close_error.clone(),
        reload_error.clone(),
    ]
    .into_iter()
    .flatten()
    .collect();
    if want == Want::On {
        if errors.is_empty() {
            for unit in &svc.units {
                if let Err(e) = sysctl(user, &["start", unit]).await {
                    errors.push(e);
                    break;
                }
            }
        } else {
            errors.push("nothing was started".to_string());
        }
    }
    if !errors.is_empty() {
        applied.error = Some(errors.join("; "));
    }
    applied
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::manifest::VersionSource;

    fn manifest() -> Manifest {
        let svc = |id: &str, switchable: bool| ServiceDef {
            id: id.into(),
            app: id.into(),
            units: vec![format!("{id}.service")],
            user: None,
            switchable,
            status_url: None,
            probe_url: None,
            version: VersionSource::SelfBuild,
        };
        Manifest {
            schema: 1,
            generated_by: None,
            machine: "cam5".into(),
            venue: "snv".into(),
            lan_address: "10.77.9.65".into(),
            root: crate::manifest::RootDecl::Ro,
            services: vec![svc("camera-box", true), svc("dsync", false)],
            machines: vec![],
        }
    }

    #[test]
    fn the_body() {
        assert_eq!(parse_body(br#"{"state":"on"}"#), Ok(Want::On));
        assert_eq!(parse_body(br#" {"state": "off"} "#), Ok(Want::Off));
        for bad in [
            &br#"{"state":"ON"}"#[..],
            br#"{"state":"paused"}"#,
            br#"{"state":"on","now":true}"#,
            br#"{"state":1}"#,
            br#"{}"#,
            b"on",
            b"",
        ] {
            let r = parse_body(bad).unwrap_err();
            assert_eq!(r.status, StatusCode::BAD_REQUEST, "{bad:?}");
        }
        assert_eq!(Want::On.as_str(), "on");
        assert_eq!(Want::Off.as_str(), "off");
    }

    #[test]
    fn the_refusals_in_order() {
        let m = manifest();
        let r = decide(&m, "nope", br#"{"state":"off"}"#).unwrap_err();
        assert_eq!(r.status, StatusCode::NOT_FOUND);
        assert!(r.error.contains("camera-box, dsync"), "{}", r.error);
        let r = decide(&m, "dsync", br#"{"state":"off"}"#).unwrap_err();
        assert_eq!(r.status, StatusCode::UNPROCESSABLE_ENTITY);
        assert!(r.error.contains("dsync is not switchable"), "{}", r.error);
        let r = decide(&m, "camera-box", b"{").unwrap_err();
        assert_eq!(r.status, StatusCode::BAD_REQUEST);
        let (svc, want) = decide(&m, "camera-box", br#"{"state":"off"}"#).unwrap();
        assert_eq!((svc.id.as_str(), want), ("camera-box", Want::Off));
    }

    #[test]
    fn the_token_check() {
        let tok: &[u8] = b"0123456789abcdef";
        assert_eq!(authorize(Some("Bearer 0123456789abcdef"), Ok(tok)), Ok(()));
        let r = authorize(None, Ok(tok)).unwrap_err();
        assert_eq!(r.status, StatusCode::UNAUTHORIZED);
        assert!(r.error.contains("needs the rig's bearer token"));
        let r = authorize(Some("Bearer 0123456789abcdeX"), Ok(tok)).unwrap_err();
        assert_eq!(r.status, StatusCode::UNAUTHORIZED);
        assert!(r.error.contains("not this rig's"));
        let r = authorize(Some("Basic 0123456789abcdef"), Ok(tok)).unwrap_err();
        assert_eq!(r.status, StatusCode::UNAUTHORIZED);
        let r = authorize(Some("Bearer 0123456789abcdef"), Err("mode 644")).unwrap_err();
        assert_eq!(r.status, StatusCode::SERVICE_UNAVAILABLE);
        assert!(r.error.contains("not set up on this box: mode 644"));
    }

    #[test]
    fn settled_means_every_unit_already_there() {
        let on = (UnitState::On, "active".to_string());
        let off = (UnitState::Off, "inactive".to_string());
        assert!(settled(std::slice::from_ref(&off), Want::Off));
        assert!(settled(&[on.clone(), on.clone()], Want::On));
        assert!(!settled(std::slice::from_ref(&on), Want::Off));
        assert!(!settled(std::slice::from_ref(&off), Want::On));
        assert!(!settled(&[on.clone(), off.clone()], Want::On));
        assert!(!settled(&[(UnitState::On, "failed".into())], Want::On));
        assert!(!settled(&[(UnitState::Off, "active".into())], Want::Off));
        assert!(!settled(
            &[(UnitState::Absent, "inactive".into())],
            Want::Off
        ));
        assert!(!settled(&[], Want::Off));
    }

    #[test]
    fn a_mask_is_a_dev_null_link_and_nothing_else_is_touched() {
        let d = tempfile::tempdir().unwrap();
        let dir = d.path().join("system.control");
        write_mask(&dir, "camera-box.service", None).unwrap();
        let link = dir.join("camera-box.service");
        assert_eq!(std::fs::read_link(&link).unwrap(), Path::new("/dev/null"));
        write_mask(&dir, "camera-box.service", None).unwrap();
        remove_mask(&dir, "camera-box.service").unwrap();
        assert!(std::fs::symlink_metadata(&link).is_err());
        remove_mask(&dir, "camera-box.service").unwrap();
        std::fs::write(dir.join("x.service"), "[Unit]\n").unwrap();
        let e = write_mask(&dir, "x.service", None).unwrap_err();
        assert!(e.contains("not a /dev/null mask"), "{e}");
        let e = remove_mask(&dir, "x.service").unwrap_err();
        assert!(e.contains("not touched"), "{e}");
        assert_eq!(
            std::fs::read_to_string(dir.join("x.service")).unwrap(),
            "[Unit]\n"
        );
        std::os::unix::fs::symlink("/etc/hostname", dir.join("y.service")).unwrap();
        assert!(remove_mask(&dir, "y.service")
            .unwrap_err()
            .contains("symlink"));
    }
}
