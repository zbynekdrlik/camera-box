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

/// Open the window: remount the root read-write.
pub async fn open_rw() -> Result<(), String> {
    let out = runner::run("mount", &["-o", "remount,rw", "/"], CHANGE_TIMEOUT).await?;
    if out.success() {
        tracing::info!("ro window: root remounted rw");
        Ok(())
    } else {
        Err(format!(
            "the root refused the rw remount ({}); nothing was changed on disk",
            out.describe()
        ))
    }
}

/// Close the window and VERIFY it: `Err` names the root mode read back, the remount's rc + error and
/// the sync's rc. One attempt, no retry (a writer that keeps `/` busy keeps it busy on every retry).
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
    let msg = format!(
        "the root is NOT read-only after the rw window: findmnt reads {seen}, the ro remount {remount}, \
         sync {sync}; nothing was started -- find the writer (fuser -vm /), stop it, remount / ro"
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
}
