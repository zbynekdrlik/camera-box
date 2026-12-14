//! The ONE layer every external command goes through (`systemctl`, `mount`, `findmnt`, `sync`, `ip`,
//! `getent`, a service's `--version`).
//!
//! A program is named bare and found on `PATH`, so the integration tests put stub executables first on
//! the agent's `PATH` and the agent really execs them (no in-process mock). Every call is logged with its
//! arguments, exit code and duration; a timeout kills the child and is an error, never a hang.

use std::process::Stdio;
use std::time::{Duration, Instant};
use tokio::process::Command;

/// Reads (state, addresses, versions): short, the status answer must not hang on a stuck tool.
pub const READ_TIMEOUT: Duration = Duration::from_secs(5);
/// Changes (stop / start / enable / remount): a unit's own stop may legitimately take its
/// `TimeoutStopSec`; this only bounds a wedged tool.
pub const CHANGE_TIMEOUT: Duration = Duration::from_secs(150);

/// What a finished command printed and how it ended.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Output {
    /// The exit code; `None` when a signal ended it.
    pub code: Option<i32>,
    pub stdout: String,
    pub stderr: String,
}

impl Output {
    pub fn success(&self) -> bool {
        self.code == Some(0)
    }

    /// `rc=N <first stderr line>` for an error message.
    pub fn describe(&self) -> String {
        let rc = self
            .code
            .map_or_else(|| "signal".to_string(), |c| c.to_string());
        let err = self
            .stderr
            .lines()
            .find(|l| !l.trim().is_empty())
            .unwrap_or("");
        if err.is_empty() {
            format!("rc={rc}")
        } else {
            format!("rc={rc} {}", err.trim())
        }
    }
}

/// Run PROGRAM with ARGS (stdin closed), bounded by TIMEOUT. `Err` = it could not run or timed out.
pub async fn run(program: &str, args: &[&str], timeout: Duration) -> Result<Output, String> {
    let started = Instant::now();
    let mut cmd = Command::new(program);
    cmd.args(args)
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .kill_on_drop(true);
    let child = cmd.spawn().map_err(|e| {
        tracing::error!(program, ?args, error = %e, "command could not start");
        format!("cannot run {program}: {e}")
    })?;
    match tokio::time::timeout(timeout, child.wait_with_output()).await {
        Err(_) => {
            tracing::error!(
                program,
                ?args,
                timeout_s = timeout.as_secs(),
                "command timed out (killed)"
            );
            Err(format!("{program} timed out after {} s", timeout.as_secs()))
        }
        Ok(Err(e)) => {
            tracing::error!(program, ?args, error = %e, "command failed to finish");
            Err(format!("{program} failed: {e}"))
        }
        Ok(Ok(out)) => {
            let out = Output {
                code: out.status.code(),
                stdout: String::from_utf8_lossy(&out.stdout).into_owned(),
                stderr: String::from_utf8_lossy(&out.stderr).into_owned(),
            };
            tracing::debug!(
                program,
                ?args,
                rc = ?out.code,
                elapsed_ms = started.elapsed().as_millis() as u64,
                stderr = %out.stderr.trim(),
                "command"
            );
            Ok(out)
        }
    }
}

/// Run and require exit 0: `Err("<program> <args>: rc=N <stderr>")` otherwise.
pub async fn run_ok(program: &str, args: &[&str], timeout: Duration) -> Result<Output, String> {
    let out = run(program, args, timeout).await?;
    if out.success() {
        Ok(out)
    } else {
        Err(format!("{program} {}: {}", args.join(" "), out.describe()))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[tokio::test]
    async fn a_command_runs_and_its_output_is_kept() {
        let out = run(
            "sh",
            &["-c", "echo out; echo err >&2; exit 3"],
            READ_TIMEOUT,
        )
        .await
        .unwrap();
        assert_eq!(out.code, Some(3));
        assert_eq!(out.stdout, "out\n");
        assert!(!out.success());
        assert_eq!(out.describe(), "rc=3 err");
        let e = run_ok("sh", &["-c", "exit 3"], READ_TIMEOUT)
            .await
            .unwrap_err();
        assert_eq!(e, "sh -c exit 3: rc=3");
    }

    #[tokio::test]
    async fn a_missing_program_or_a_hang_is_an_error_not_a_panic() {
        let e = run("mediabox-no-such-tool", &[], READ_TIMEOUT)
            .await
            .unwrap_err();
        assert!(e.contains("cannot run mediabox-no-such-tool"), "{e}");
        let started = Instant::now();
        let e = run("sleep", &["30"], Duration::from_millis(200))
            .await
            .unwrap_err();
        assert!(e.contains("timed out"), "{e}");
        assert!(started.elapsed() < Duration::from_secs(5));
    }
}
