//! The switch's bearer token: a root-only file on the box (one token per rig, installed by setup from
//! dev1's secret store), compared in constant time. The token is never logged.

use std::os::unix::fs::{MetadataExt, PermissionsExt};
use std::path::Path;

/// A shorter token is refused as a setup error (a guessable token is no lock).
pub const MIN_TOKEN_LEN: usize = 16;

/// Compare two byte strings without an early exit on the first difference or on a length mismatch.
pub fn ct_eq(a: &[u8], b: &[u8]) -> bool {
    let n = a.len().max(b.len());
    let mut diff: u64 = (a.len() ^ b.len()) as u64;
    for i in 0..n {
        let x = a.get(i).copied().unwrap_or(0);
        let y = b.get(i).copied().unwrap_or(0);
        diff |= u64::from(x ^ y);
    }
    std::hint::black_box(diff) == 0
}

/// The token of an `Authorization: Bearer <token>` header value (scheme case-insensitive).
pub fn bearer(header: Option<&str>) -> Option<&str> {
    let h = header?.trim();
    let (scheme, rest) = h.split_once(' ')?;
    if !scheme.eq_ignore_ascii_case("bearer") {
        return None;
    }
    let t = rest.trim();
    (!t.is_empty()).then_some(t)
}

/// Read the token file. It must be a regular file owned by the agent's own user and readable by no
/// one else (mode `0600` or tighter), holding at least [`MIN_TOKEN_LEN`] characters (one trailing
/// newline allowed). `Err` says what is wrong, never the token.
pub fn load(path: &Path) -> Result<Vec<u8>, String> {
    let meta = std::fs::symlink_metadata(path)
        .map_err(|e| format!("the token file {} is not readable: {e}", path.display()))?;
    if !meta.file_type().is_file() {
        return Err(format!(
            "the token file {} is not a regular file",
            path.display()
        ));
    }
    // /proc/self belongs to the process's effective user: the agent's own uid without libc.
    let me = std::fs::metadata("/proc/self")
        .map_err(|e| format!("cannot read /proc/self: {e}"))?
        .uid();
    if meta.uid() != me {
        return Err(format!(
            "the token file {} is owned by uid {}, not by the agent (uid {me})",
            path.display(),
            meta.uid()
        ));
    }
    let mode = meta.permissions().mode() & 0o777;
    if mode & 0o077 != 0 {
        return Err(format!(
            "the token file {} is mode {mode:03o}: readable by others (must be 0600)",
            path.display()
        ));
    }
    let raw = std::fs::read(path)
        .map_err(|e| format!("the token file {} is not readable: {e}", path.display()))?;
    let token = raw.strip_suffix(b"\n").unwrap_or(&raw);
    if token.len() < MIN_TOKEN_LEN || token.iter().any(|b| b.is_ascii_whitespace()) {
        return Err(format!(
            "the token file {} does not hold one token of at least {MIN_TOKEN_LEN} characters",
            path.display()
        ));
    }
    Ok(token.to_vec())
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::fs;

    #[test]
    fn constant_time_equality() {
        assert!(ct_eq(b"", b""));
        assert!(ct_eq(b"secret-token-0001", b"secret-token-0001"));
        assert!(!ct_eq(b"secret-token-0001", b"secret-token-0002"));
        assert!(!ct_eq(b"secret-token-0001", b"secret-token-000"));
        assert!(!ct_eq(b"secret-token-000", b"secret-token-0001"));
        assert!(!ct_eq(b"a", b""));
        assert!(!ct_eq(b"\0", b""), "a NUL pad is still a length difference");
    }

    #[test]
    fn the_bearer_header() {
        assert_eq!(bearer(Some("Bearer abc")), Some("abc"));
        assert_eq!(bearer(Some("bearer   abc  ")), Some("abc"));
        assert_eq!(bearer(Some("BEARER abc")), Some("abc"));
        assert_eq!(bearer(Some("Basic abc")), None);
        assert_eq!(bearer(Some("Bearer")), None);
        assert_eq!(bearer(Some("Bearer ")), None);
        assert_eq!(bearer(Some("abc")), None);
        assert_eq!(bearer(None), None);
    }

    fn write(dir: &Path, text: &str, mode: u32) -> std::path::PathBuf {
        let p = dir.join("switch-token");
        fs::write(&p, text).unwrap();
        fs::set_permissions(&p, fs::Permissions::from_mode(mode)).unwrap();
        p
    }

    #[test]
    fn a_root_only_token_file_loads() {
        let d = tempfile::tempdir().unwrap();
        let p = write(d.path(), "0123456789abcdef\n", 0o600);
        assert_eq!(load(&p).unwrap(), b"0123456789abcdef");
        let p = write(d.path(), "0123456789abcdefXYZ", 0o400);
        assert_eq!(load(&p).unwrap(), b"0123456789abcdefXYZ");
    }

    #[test]
    fn a_weak_or_exposed_token_file_is_refused() {
        let d = tempfile::tempdir().unwrap();
        let e = load(&d.path().join("missing")).unwrap_err();
        assert!(e.contains("not readable"), "{e}");
        let p = write(d.path(), "0123456789abcdef\n", 0o644);
        let e = load(&p).unwrap_err();
        assert!(e.contains("mode 644"), "{e}");
        assert!(!e.contains("0123456789abcdef"), "never the token: {e}");
        let p = write(d.path(), "0123456789abcdef\n", 0o640);
        assert!(load(&p).unwrap_err().contains("mode 640"));
        let p = write(d.path(), "short\n", 0o600);
        assert!(load(&p).unwrap_err().contains("at least 16"));
        let p = write(d.path(), "0123456789 abcdef\n", 0o600);
        assert!(load(&p).unwrap_err().contains("at least 16"));
        let p = write(d.path(), "", 0o600);
        assert!(load(&p).unwrap_err().contains("at least 16"));
        let e = load(d.path()).unwrap_err();
        assert!(e.contains("not a regular file"), "{e}");
    }
}
