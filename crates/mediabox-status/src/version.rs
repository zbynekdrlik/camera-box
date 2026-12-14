//! A service's version, read the way its manifest entry says (status field, `--version`, a marker file,
//! or the agent's own build). The parsing is pure and unit-tested; the reads go through the runner.

use crate::manifest::VersionSource;
use serde_json::Value;

/// The agent's own version (the workspace version).
pub const SELF_VERSION: &str = env!("CARGO_PKG_VERSION");
/// How long a version command may take (a hanging `--version` never holds the status).
pub const COMMAND_TIMEOUT: std::time::Duration = std::time::Duration::from_millis(1500);

/// The last word of the first non-empty line (`dantesync 1.25.0` -> `1.25.0`, `camera-box 1.8.33` ->
/// `1.8.33`), the same reading as the shell's `${out##* }`.
pub fn from_command_output(stdout: &str) -> Option<String> {
    stdout
        .lines()
        .map(str::trim)
        .find(|l| !l.is_empty())
        .and_then(|l| l.split_whitespace().last())
        .map(str::to_string)
}

/// With KEY: the value of the first `KEY=value` line (`tag=v0.4.82` -> `v0.4.82`); without: the first
/// non-empty line.
pub fn from_file_text(text: &str, key: Option<&str>) -> Option<String> {
    let mut lines = text.lines().map(str::trim).filter(|l| !l.is_empty());
    let found = match key {
        None => lines.next(),
        Some(k) => lines.find_map(|l| l.strip_prefix(k).and_then(|r| r.strip_prefix('='))),
    };
    found
        .map(str::trim)
        .filter(|v| !v.is_empty())
        .map(str::to_string)
}

/// Read the version. STATUS is the service's status document when it was read. `Err` names why the
/// version is unknown.
pub async fn read(source: &VersionSource, status: Option<&Value>) -> Result<String, String> {
    match source {
        VersionSource::SelfBuild => Ok(SELF_VERSION.to_string()),
        VersionSource::Status => match status {
            Some(v) => crate::probe::version_of(v)
                .ok_or_else(|| "its status carries no version".to_string()),
            None => Err("its status was not read".to_string()),
        },
        VersionSource::Command { argv } => {
            let (program, args) = argv
                .split_first()
                .ok_or_else(|| "no version command".to_string())?;
            let args: Vec<&str> = args.iter().map(String::as_str).collect();
            let out = crate::runner::run_ok(program, &args, COMMAND_TIMEOUT).await?;
            from_command_output(&out.stdout).ok_or_else(|| format!("{program} printed no version"))
        }
        VersionSource::File { path, key } => {
            let text = tokio::fs::read_to_string(path)
                .await
                .map_err(|e| format!("cannot read {path}: {e}"))?;
            from_file_text(&text, key.as_deref()).ok_or_else(|| match key {
                Some(k) => format!("{path} has no {k}= line"),
                None => format!("{path} is empty"),
            })
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn command_output_takes_the_last_word_of_the_first_line() {
        assert_eq!(
            from_command_output("dantesync 1.25.0\n").as_deref(),
            Some("1.25.0")
        );
        assert_eq!(
            from_command_output("\n  camera-box 1.8.33  \nmore\n").as_deref(),
            Some("1.8.33")
        );
        assert_eq!(from_command_output("1.2.3").as_deref(), Some("1.2.3"));
        assert_eq!(from_command_output(""), None);
        assert_eq!(from_command_output("\n \n"), None);
    }

    #[test]
    fn a_marker_file_by_key_or_first_line() {
        let obs = "tag=v0.4.82\ncommit=0123abc\n";
        assert_eq!(from_file_text(obs, Some("tag")).as_deref(), Some("v0.4.82"));
        assert_eq!(
            from_file_text(obs, Some("commit")).as_deref(),
            Some("0123abc")
        );
        assert_eq!(from_file_text(obs, Some("ta")), None, "a prefix is no key");
        assert_eq!(from_file_text(obs, Some("missing")), None);
        assert_eq!(from_file_text("tag=\n", Some("tag")), None);
        assert_eq!(
            from_file_text("\n 2.0.1 \n", None).as_deref(),
            Some("2.0.1")
        );
        assert_eq!(from_file_text("", None), None);
    }

    #[tokio::test]
    async fn each_source_is_read() {
        assert_eq!(
            read(&VersionSource::SelfBuild, None).await.unwrap(),
            SELF_VERSION
        );
        let st = json!({"version": "0.1.43"});
        assert_eq!(
            read(&VersionSource::Status, Some(&st)).await.unwrap(),
            "0.1.43"
        );
        assert!(read(&VersionSource::Status, None)
            .await
            .unwrap_err()
            .contains("not read"));
        assert!(read(&VersionSource::Status, Some(&json!({})))
            .await
            .unwrap_err()
            .contains("no version"));
        let dir = tempfile::tempdir().unwrap();
        let f = dir.path().join("OBS_RELEASE.txt");
        std::fs::write(&f, "tag=v0.4.82\ncommit=abc\n").unwrap();
        let file = VersionSource::File {
            path: f.display().to_string(),
            key: Some("tag".into()),
        };
        assert_eq!(read(&file, None).await.unwrap(), "v0.4.82");
        let missing = VersionSource::File {
            path: dir.path().join("nope").display().to_string(),
            key: None,
        };
        assert!(read(&missing, None)
            .await
            .unwrap_err()
            .contains("cannot read"));
        let cmd = VersionSource::Command {
            argv: vec!["/bin/echo".into(), "dantesync".into(), "1.25.0".into()],
        };
        assert_eq!(read(&cmd, None).await.unwrap(), "1.25.0");
        let failing = VersionSource::Command {
            argv: vec!["/bin/false".into()],
        };
        assert!(read(&failing, None).await.unwrap_err().contains("rc=1"));
    }
}
