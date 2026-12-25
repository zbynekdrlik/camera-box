//! A USER unit (the operator's `strih-obs.service`) read from files only: never through its user
//! manager. `systemctl --user -M <user>@` is no read: libsystemd turns it into `systemd-run` plus a PAM
//! login session (pam_motd, lastlog / wtmp, a logind session) on every call (independent review of
//! issue 1602). So:
//!
//! - the user's uid and home come from `/etc/passwd`;
//! - `LoadState`: the unit file in the user unit search path (`~/.config/systemd/user`,
//!   `/etc/systemd/user`, `/usr/local/lib/systemd/user`, `/usr/lib/systemd/user`), `masked` when the
//!   first one found is a `/dev/null` link, `not-found` when none is;
//! - `UnitFileState`: `enabled` when a `*.wants/` or `*.requires/` link of the user or of
//!   `/etc/systemd/user` names it, else `disabled`;
//! - `ActiveState`: `active` when its cgroup in `user@<uid>.service` or a slice of it is populated, else `inactive`
//!   (a cgroup does not say `failed`).
//!
//! A home this agent may not read (a 0750 home and the agent's own unprivileged user) makes the home
//! parts `unknown`, never a guess. Every path is read under FS_ROOT (`/`; the tests' fake root).

use crate::systemd::UnitProps;
use std::path::{Path, PathBuf};

/// `root` + an absolute PATH.
fn under(root: &Path, path: &str) -> PathBuf {
    root.join(path.trim_start_matches('/'))
}

/// (uid, home) of USER from `/etc/passwd`.
pub fn passwd_entry(root: &Path, user: &str) -> Result<(u32, String), String> {
    let p = under(root, "/etc/passwd");
    let text =
        std::fs::read_to_string(&p).map_err(|e| format!("cannot read {}: {e}", p.display()))?;
    for line in text.lines() {
        let f: Vec<&str> = line.split(':').collect();
        if f.len() >= 7 && f[0] == user {
            let uid = f[2]
                .parse::<u32>()
                .map_err(|_| format!("/etc/passwd: {user}'s uid {:?} is not a number", f[2]))?;
            return Ok((uid, f[5].to_string()));
        }
    }
    Err(format!("/etc/passwd has no user {user}"))
}

/// Pure: `populated 1` in a `cgroup.events` text.
pub fn populated(events: &str) -> bool {
    events.lines().any(|l| l.trim() == "populated 1")
}

/// What a search over one directory found for UNIT.
#[derive(Debug, PartialEq, Eq)]
enum Found {
    Masked,
    File,
    Absent,
    /// The directory could not be read (permissions): nothing can be said.
    Unreadable,
}

fn look(dir: &Path, unit: &str) -> Found {
    match std::fs::symlink_metadata(dir.join(unit)) {
        Ok(_) => {
            if std::fs::read_link(dir.join(unit)).is_ok_and(|t| t == Path::new("/dev/null")) {
                Found::Masked
            } else {
                Found::File
            }
        }
        // A lookup the directory refused (no search permission): nothing can be said. Any other
        // error (not found, a missing directory) is an answer: the unit is not there. A directory
        // the agent may search but not list still answers a lookup.
        Err(e) if e.kind() == std::io::ErrorKind::PermissionDenied => Found::Unreadable,
        Err(_) => Found::Absent,
    }
}

/// Is UNIT named by a `*.wants/` or `*.requires/` link in DIR? `None` = DIR unreadable.
fn wanted(dir: &Path, unit: &str) -> Option<bool> {
    let entries = match std::fs::read_dir(dir) {
        Ok(e) => e,
        Err(e) if e.kind() == std::io::ErrorKind::PermissionDenied => return None,
        Err(_) => return Some(false),
    };
    let mut unreadable = false;
    for e in entries.flatten() {
        let name = e.file_name().to_string_lossy().to_string();
        if name.ends_with(".wants") || name.ends_with(".requires") {
            match std::fs::symlink_metadata(e.path().join(unit)) {
                Ok(_) => return Some(true),
                Err(err) if err.kind() == std::io::ErrorKind::PermissionDenied => unreadable = true,
                Err(_) => {}
            }
        }
    }
    (!unreadable).then_some(false)
}

/// Read USER's UNIT under ROOT.
pub fn read(root: &Path, user: &str, unit: &str) -> Result<UnitProps, String> {
    let (uid, home) = passwd_entry(root, user)?;
    let home_dir = under(root, &format!("{home}/.config/systemd/user"));
    let dirs = [
        home_dir.clone(),
        under(root, "/etc/systemd/user"),
        under(root, "/usr/local/lib/systemd/user"),
        under(root, "/usr/lib/systemd/user"),
    ];
    let mut load = "not-found";
    for d in &dirs {
        match look(d, unit) {
            Found::Masked => {
                load = "masked";
                break;
            }
            Found::File => {
                load = "loaded";
                break;
            }
            Found::Unreadable => {
                load = "unknown";
                break;
            }
            Found::Absent => {}
        }
    }
    let enabled = match load {
        "masked" => "masked",
        "not-found" => "",
        _ => match (wanted(&home_dir, unit), wanted(&dirs[1], unit)) {
            (Some(true), _) | (_, Some(true)) => "enabled",
            (Some(false), Some(false)) => "disabled",
            _ => "unknown",
        },
    };
    let manager = under(
        root,
        &format!("/sys/fs/cgroup/user.slice/user-{uid}.slice/user@{uid}.service"),
    );
    // The manager itself and every slice in it: a drop-in may move a unit out of app.slice.
    let slices = std::fs::read_dir(&manager)
        .into_iter()
        .flatten()
        .flatten()
        .map(|e| e.path())
        .filter(|p| p.extension().is_some_and(|x| x == "slice"));
    let running = std::iter::once(manager.clone()).chain(slices).any(|dir| {
        std::fs::read_to_string(dir.join(unit).join("cgroup.events")).is_ok_and(|t| populated(&t))
    });
    Ok(UnitProps {
        load_state: load.to_string(),
        active_state: if running { "active" } else { "inactive" }.to_string(),
        unit_file_state: enabled.to_string(),
        ..UnitProps::default()
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::fs;

    fn root_with(user_line: &str) -> tempfile::TempDir {
        let d = tempfile::tempdir().unwrap();
        fs::create_dir_all(d.path().join("etc")).unwrap();
        fs::write(
            d.path().join("etc/passwd"),
            format!("root:x:0:0::/root:/bin/sh\n{user_line}\n"),
        )
        .unwrap();
        d
    }

    #[test]
    fn passwd_gives_the_uid_and_home() {
        let d = root_with("op:x:1001:1001:Op:/home/op:/bin/bash");
        assert_eq!(
            passwd_entry(d.path(), "op").unwrap(),
            (1001, "/home/op".to_string())
        );
        assert!(passwd_entry(d.path(), "nobody")
            .unwrap_err()
            .contains("no user nobody"));
        let d = root_with("op:x:abc:1:Op:/home/op:/bin/bash");
        assert!(passwd_entry(d.path(), "op")
            .unwrap_err()
            .contains("not a number"));
        let e = passwd_entry(Path::new("/nonexistent-root"), "op").unwrap_err();
        assert!(e.contains("cannot read"), "{e}");
    }

    #[test]
    fn the_cgroup_says_populated() {
        assert!(populated("populated 1\nfrozen 0\n"));
        assert!(!populated("populated 0\nfrozen 0\n"));
        assert!(!populated(""));
    }

    #[test]
    fn a_unit_from_its_files() {
        let d = root_with("op:x:1000:1000::/home/op:/bin/bash");
        let r = d.path();
        let user = r.join("home/op/.config/systemd/user");
        fs::create_dir_all(user.join("graphical-session.target.wants")).unwrap();
        // not installed
        let p = read(r, "op", "obs.service").unwrap();
        assert_eq!(
            (
                p.load_state.as_str(),
                p.unit_file_state.as_str(),
                p.active_state.as_str()
            ),
            ("not-found", "", "inactive")
        );
        // installed, disabled, not running
        fs::write(user.join("obs.service"), "[Service]\n").unwrap();
        let p = read(r, "op", "obs.service").unwrap();
        assert_eq!(
            (p.load_state.as_str(), p.unit_file_state.as_str()),
            ("loaded", "disabled")
        );
        // enabled + running in app.slice
        std::os::unix::fs::symlink(
            user.join("obs.service"),
            user.join("graphical-session.target.wants/obs.service"),
        )
        .unwrap();
        let cg = r.join(
            "sys/fs/cgroup/user.slice/user-1000.slice/user@1000.service/app.slice/obs.service",
        );
        fs::create_dir_all(&cg).unwrap();
        fs::write(cg.join("cgroup.events"), "populated 1\n").unwrap();
        let p = read(r, "op", "obs.service").unwrap();
        assert_eq!(
            (
                p.load_state.as_str(),
                p.unit_file_state.as_str(),
                p.active_state.as_str()
            ),
            ("loaded", "enabled", "active")
        );
        // stopped: the cgroup empties
        fs::write(cg.join("cgroup.events"), "populated 0\n").unwrap();
        assert_eq!(
            read(r, "op", "obs.service").unwrap().active_state,
            "inactive"
        );
        // masked by the user
        fs::remove_file(user.join("obs.service")).unwrap();
        std::os::unix::fs::symlink("/dev/null", user.join("obs.service")).unwrap();
        let p = read(r, "op", "obs.service").unwrap();
        assert_eq!(
            (p.load_state.as_str(), p.unit_file_state.as_str()),
            ("masked", "masked")
        );
    }

    #[test]
    fn a_system_wide_user_unit_and_a_global_enable() {
        let d = root_with("op:x:1000:1000::/home/op:/bin/bash");
        let r = d.path();
        let etc = r.join("etc/systemd/user");
        fs::create_dir_all(etc.join("default.target.wants")).unwrap();
        fs::create_dir_all(r.join("usr/lib/systemd/user")).unwrap();
        fs::write(r.join("usr/lib/systemd/user/x.service"), "[Service]\n").unwrap();
        std::os::unix::fs::symlink(
            "/usr/lib/systemd/user/x.service",
            etc.join("default.target.wants/x.service"),
        )
        .unwrap();
        let p = read(r, "op", "x.service").unwrap();
        assert_eq!(
            (p.load_state.as_str(), p.unit_file_state.as_str()),
            ("loaded", "enabled")
        );
        let cg = r.join(
            "sys/fs/cgroup/user.slice/user-1000.slice/user@1000.service/session.slice/x.service",
        );
        fs::create_dir_all(&cg).unwrap();
        fs::write(cg.join("cgroup.events"), "populated 1\n").unwrap();
        assert_eq!(read(r, "op", "x.service").unwrap().active_state, "active");
    }

    /// issue 1640: strih-obs.service runs in `dleg.slice` since 22.12.2026, and the box said "inactive" of a live OBS.
    #[test]
    fn a_unit_in_any_slice_of_its_manager_is_active() {
        let d = root_with("op:x:1000:1000:Op:/home/op:/bin/bash");
        let m = d
            .path()
            .join("sys/fs/cgroup/user.slice/user-1000.slice/user@1000.service");
        let cg = m.join("dleg.slice/strih-obs.service");
        fs::create_dir_all(&cg).unwrap();
        fs::write(cg.join("cgroup.events"), "populated 1\nfrozen 0\n").unwrap();
        let state = |u| read(d.path(), "op", u).unwrap().active_state;
        assert_eq!(state("strih-obs.service"), "active");
        // a unit of the same name inside another SERVICE's cgroup is not this unit
        let inner = m.join("box.service/other.service");
        fs::create_dir_all(&inner).unwrap();
        fs::write(inner.join("cgroup.events"), "populated 1\n").unwrap();
        assert_eq!(state("other.service"), "inactive");
    }

    #[test]
    fn a_home_the_agent_may_not_read_is_unknown_never_a_guess() {
        use std::os::unix::fs::PermissionsExt;
        let d = root_with("op:x:1000:1000::/home/op:/bin/bash");
        let r = d.path();
        let user = r.join("home/op/.config/systemd/user");
        fs::create_dir_all(&user).unwrap();
        fs::write(user.join("obs.service"), "[Service]\n").unwrap();
        let home = r.join("home/op");
        fs::set_permissions(&home, fs::Permissions::from_mode(0o700)).unwrap();
        fs::set_permissions(&user, fs::Permissions::from_mode(0o000)).unwrap();
        let p = read(r, "op", "obs.service").unwrap();
        fs::set_permissions(&user, fs::Permissions::from_mode(0o755)).unwrap();
        assert_eq!(
            (p.load_state.as_str(), p.unit_file_state.as_str()),
            ("unknown", "unknown")
        );
    }

    #[test]
    fn what_a_directory_lets_the_agent_see() {
        use std::os::unix::fs::PermissionsExt;
        let d = root_with("op:x:1000:1000::/home/op:/bin/bash");
        let r = d.path();
        let user = r.join("home/op/.config/systemd/user");
        fs::create_dir_all(&user).unwrap();
        fs::create_dir_all(r.join("usr/lib/systemd/user")).unwrap();
        fs::write(r.join("usr/lib/systemd/user/obs.service"), "[Service]\n").unwrap();
        let mode = |m: u32| fs::set_permissions(&user, fs::Permissions::from_mode(m)).unwrap();
        // listable but not searchable: whether the file is there cannot be asked
        mode(0o400);
        let p = read(r, "op", "obs.service").unwrap();
        assert_eq!(p.load_state, "unknown", "r-- hides the entry");
        // searchable but not listable: a missing file is known to be missing
        mode(0o100);
        let p = read(r, "op", "obs.service").unwrap();
        assert_eq!(
            p.load_state, "loaded",
            "--x: absent in the home, found in /usr/lib"
        );
        mode(0o755);
        // a wants directory the agent may not search: enablement unknown, never "disabled"
        fs::write(user.join("obs.service"), "[Service]\n").unwrap();
        let wants = user.join("default.target.wants");
        fs::create_dir_all(&wants).unwrap();
        fs::set_permissions(&wants, fs::Permissions::from_mode(0o000)).unwrap();
        let p = read(r, "op", "obs.service").unwrap();
        fs::set_permissions(&wants, fs::Permissions::from_mode(0o755)).unwrap();
        assert_eq!(
            (p.load_state.as_str(), p.unit_file_state.as_str()),
            ("loaded", "unknown")
        );
    }

    #[test]
    fn an_unknown_user_is_an_error() {
        let d = root_with("op:x:1000:1000::/home/op:/bin/bash");
        assert!(read(d.path(), "ghost", "x.service").is_err());
    }
}
