//! The read-only-root rw window (`.claude/rules/ro-window.md`, issue 1407), the agent's own copy of the
//! doctrine the shell sites follow through `scripts/lib/ro-window.sh`:
//!
//! - the root mode is READ (`findmnt -no OPTIONS /`, the first option), never assumed;
//! - inside the window only file writes, `systemctl stop` and `enable` / `disable` / `unmask`;
//! - the close is `sync -f /`, `mount -o remount,ro /`, then the root mode read again: only `ro`
//!   passes (a zero-exit remount can leave the root rw; an unreadable mode is a failure), every rc and
//!   error kept, never swallowed, never retried;
//! - nothing starts before the close returned, and nothing starts after a failed close.

use crate::runner::{self, CHANGE_TIMEOUT, READ_TIMEOUT};

/// The root filesystem's mount mode.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum RootMode {
    Ro,
    Rw,
    /// Unreadable or unrecognised: carries what was read (or the error).
    Unknown(String),
}

/// The first option of `findmnt -no OPTIONS /` (the shell lib's `ro_root_mount_mode`, first token).
pub fn parse_root_mode(findmnt_stdout: &str) -> RootMode {
    let first = findmnt_stdout
        .lines()
        .next()
        .unwrap_or("")
        .trim()
        .split(',')
        .next()
        .unwrap_or("");
    match first {
        "ro" => RootMode::Ro,
        "rw" => RootMode::Rw,
        _ => RootMode::Unknown(format!("findmnt read {:?}", findmnt_stdout.trim())),
    }
}

/// Read the root mode now.
pub async fn read_root_mode() -> RootMode {
    match runner::run("findmnt", &["-no", "OPTIONS", "/"], READ_TIMEOUT).await {
        Ok(out) if out.success() => parse_root_mode(&out.stdout),
        Ok(out) => RootMode::Unknown(format!("findmnt -no OPTIONS /: {}", out.describe())),
        Err(e) => RootMode::Unknown(e),
    }
}

/// Open the window: remount the root read-write. A remount that failed or timed out may still have
/// landed: the mode is then read back, and a root that reads rw is closed again (verified) before the
/// error is returned, so a failed open never leaves the box writable.
pub async fn open_rw() -> Result<(), String> {
    let failed = match runner::run("mount", &["-o", "remount,rw", "/"], CHANGE_TIMEOUT).await {
        Ok(out) if out.success() => {
            tracing::info!("ro window: root remounted rw");
            return Ok(());
        }
        Ok(out) => out.describe(),
        Err(e) => e,
    };
    let msg = match read_root_mode().await {
        RootMode::Ro => format!("the root refused the rw remount ({failed}); nothing was changed on disk"),
        RootMode::Rw => match close_ro().await {
            Ok(()) => format!(
                "the root refused the rw remount ({failed}); the root read rw anyway and was closed \
                 again (verified ro); nothing was changed on disk"
            ),
            Err(e) => format!("the root refused the rw remount ({failed}) yet read rw: {e}"),
        },
        RootMode::Unknown(why) => format!(
            "the root refused the rw remount ({failed}) and its mode is now unreadable ({why}); \
             check it by hand: findmnt -no OPTIONS /"
        ),
    };
    tracing::error!("{msg}");
    Err(msg)
}

/// The processes `fuser -vm /` shows holding a file open for WRITING on `/` (`cmd[pid]`), or `None`
/// when it printed no listing at all. The ACCESS field is found by its own shape (5 characters of
/// `.rcefFm` right after a numeric PID), never as "the field after the first number": fuser prints
/// an unresolvable USER as a number (the shell lib's `ro_window_writers_cmd`, issue 1405).
pub fn writers_from_fuser(text: &str) -> Option<Vec<String>> {
    let mut header = false;
    let mut writers = Vec::new();
    for line in text.lines() {
        if line.contains("USER") && line.contains("PID") && line.contains("ACCESS") {
            header = true;
            continue;
        }
        let t: Vec<&str> = line.split_whitespace().collect();
        for i in 1..t.len() {
            let access = t[i];
            if access.len() == 5
                && access.chars().all(|c| ".rcefFm".contains(c))
                && t[i - 1].chars().all(|c| c.is_ascii_digit())
            {
                if access.contains('F') {
                    writers.push(format!("{}[{}]", t[i + 1..].join(" "), t[i - 1]));
                }
                break;
            }
        }
    }
    (header || !writers.is_empty()).then_some(writers)
}

/// Pure: is a `(deleted)` target anonymous memory that never holds `/`?
fn anonymous(target: &str) -> bool {
    ["/memfd:", "/dev/shm/", "/SYSV"]
        .iter()
        .any(|a| target.starts_with(a))
}

/// The processes holding a DELETED file of the root open (`cmd[pid] path`): through their
/// executable, a mapping or an fd (the shell lib's `/proc` fallback of `ro_window_holder_probe_cmd`;
/// a cambox has no lsof). At most 10, anonymous memory left out.
pub fn deleted_holders(proc_root: &std::path::Path) -> Vec<String> {
    let mut out = std::collections::BTreeSet::new();
    let Ok(entries) = std::fs::read_dir(proc_root) else {
        return Vec::new();
    };
    for e in entries.flatten() {
        let pid = e.file_name().to_string_lossy().to_string();
        if !pid.chars().all(|c| c.is_ascii_digit()) {
            continue;
        }
        let d = e.path();
        let comm = std::fs::read_to_string(d.join("comm"))
            .map(|c| c.trim().replace(' ', "_"))
            .unwrap_or_else(|_| "?".into());
        let mut targets = Vec::new();
        if let Ok(t) = std::fs::read_link(d.join("exe")) {
            targets.push(t.to_string_lossy().to_string());
        }
        if let Ok(maps) = std::fs::read_to_string(d.join("maps")) {
            targets.extend(
                maps.lines()
                    .filter_map(|l| l.split_whitespace().nth(5).map(|_| l))
                    .filter_map(|l| l.find('/').map(|i| l[i..].to_string())),
            );
        }
        if let Ok(fds) = std::fs::read_dir(d.join("fd")) {
            targets.extend(
                fds.flatten()
                    .filter_map(|f| std::fs::read_link(f.path()).ok())
                    .map(|t| t.to_string_lossy().to_string()),
            );
        }
        for t in targets {
            if let Some(path) = t.strip_suffix(" (deleted)") {
                if !anonymous(path) {
                    out.insert(format!("{comm}[{pid}] {path}"));
                }
            }
        }
    }
    out.into_iter().take(10).collect()
}

/// What keeps `/` writable, for a failed close's message: the writers and the deleted-but-open holders.
async fn holders_report() -> String {
    let writers = match runner::run("fuser", &["-vm", "/"], READ_TIMEOUT).await {
        Ok(out) => {
            let text = format!("{}{}", out.stdout, out.stderr);
            match writers_from_fuser(&text) {
                Some(w) if w.is_empty() => {
                    "(none: no process holds a file open for writing on /)".to_string()
                }
                Some(w) => w.join(", "),
                None => {
                    "(fuser printed no listing -- is psmisc installed? check by hand: fuser -vm /)"
                        .to_string()
                }
            }
        }
        Err(e) => format!("(fuser printed no listing: {e} -- check by hand: fuser -vm /)"),
    };
    let held = deleted_holders(std::path::Path::new("/proc"));
    let held = if held.is_empty() {
        "(none)".to_string()
    } else {
        held.join(", ")
    };
    format!("writers: {writers}; deleted-but-open: {held}")
}

/// Close the window and VERIFY it: `Err` names the root mode read back, the remount's rc + error, the
/// sync's rc, the writers and the deleted-but-open holders. One attempt, no retry (a writer that keeps
/// `/` busy keeps it busy on every retry).
pub async fn close_ro() -> Result<(), String> {
    let sync = match runner::run("sync", &["-f", "/"], CHANGE_TIMEOUT).await {
        Ok(o) => o.describe(),
        Err(e) => e,
    };
    let remount = match runner::run("mount", &["-o", "remount,ro", "/"], CHANGE_TIMEOUT).await {
        Ok(o) => o.describe(),
        Err(e) => e,
    };
    let seen = match read_root_mode().await {
        RootMode::Ro => {
            tracing::info!(remount = %remount, sync = %sync, "ro window closed: root reads ro");
            return Ok(());
        }
        RootMode::Rw => "rw".to_string(),
        RootMode::Unknown(why) => format!("unreadable ({why})"),
    };
    let holders = holders_report().await;
    let msg = format!(
        "the root is NOT read-only after the rw window: findmnt reads {seen}, the ro remount {remount}, \
         sync {sync}; {holders}; nothing was started -- stop the writer, then mount -o remount,ro /"
    );
    tracing::error!("{msg}");
    Err(msg)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_first_option_decides() {
        assert_eq!(parse_root_mode("ro,relatime\n"), RootMode::Ro);
        assert_eq!(
            parse_root_mode("rw,relatime,errors=remount-ro\n"),
            RootMode::Rw
        );
        assert_eq!(parse_root_mode("ro"), RootMode::Ro);
        for other in ["", "\n", "rox,relatime", "relatime,ro", " "] {
            assert!(
                matches!(parse_root_mode(other), RootMode::Unknown(_)),
                "{other:?}"
            );
        }
    }

    #[test]
    fn the_writers_are_read_by_the_access_shape() {
        let fuser = "                     USER        PID ACCESS COMMAND\n\
            /:                   root     kernel mount /\n\
            \x20                    root          1 .rce. systemd\n\
            \x20                    1000       4242 F.... rogue writer\n\
            \x20                    root        777 Frce. journald\n";
        assert_eq!(
            writers_from_fuser(fuser).unwrap(),
            ["rogue writer[4242]", "journald[777]"]
        );
        let none = "  USER PID ACCESS COMMAND\n  root 1 .rce. systemd\n";
        assert_eq!(writers_from_fuser(none), Some(Vec::new()));
        assert_eq!(
            writers_from_fuser(""),
            None,
            "no listing is no listing, never none"
        );
        assert_eq!(
            writers_from_fuser("  root 9 F.... w\n"),
            Some(vec!["w[9]".to_string()]),
            "a writer line counts whatever the header"
        );
        assert_eq!(writers_from_fuser("  root x F.... w\n"), None, "no PID");
        assert_eq!(
            writers_from_fuser("  root 9 F... w\n"),
            None,
            "4 characters"
        );
    }

    #[test]
    fn deleted_holders_from_a_proc_tree() {
        let d = tempfile::tempdir().unwrap();
        let p = d.path();
        let mk = |pid: &str, comm: &str| {
            std::fs::create_dir_all(p.join(pid).join("fd")).unwrap();
            std::fs::write(p.join(pid).join("comm"), format!("{comm}\n")).unwrap();
            p.join(pid)
        };
        let a = mk("100", "old binary");
        std::os::unix::fs::symlink("/usr/local/bin/camera-box (deleted)", a.join("exe")).unwrap();
        let b = mk("200", "writer");
        std::os::unix::fs::symlink("/var/log/x.log (deleted)", b.join("fd/3")).unwrap();
        std::os::unix::fs::symlink("/memfd:shm (deleted)", b.join("fd/4")).unwrap();
        std::fs::write(
            b.join("maps"),
            "7f00-7f01 r-xp 00000000 08:01 12 /usr/lib/libold.so (deleted)\n\
             7f01-7f02 rw-p 00000000 00:00 0 \n",
        )
        .unwrap();
        mk("300", "clean");
        std::fs::create_dir_all(p.join("self")).unwrap();
        assert_eq!(
            deleted_holders(p),
            [
                "old_binary[100] /usr/local/bin/camera-box",
                "writer[200] /usr/lib/libold.so",
                "writer[200] /var/log/x.log"
            ]
        );
        assert_eq!(deleted_holders(&p.join("missing")), Vec::<String>::new());
    }
}
