//! issue 1317 part 6 — the strih-snv EXECUTE arm of `scripts/deploy-genlock-fleet.sh`.
//!
//! Before it, execute mode dropped strih-snv (the production strih since the M4 cut-over) and the
//! supervisor deployed it with an ad-hoc scratch script that twice failed half-silently: the box's
//! `/tmp` quota was full, rsync died with `Disk quota exceeded` (rc 11), and the old build simply
//! kept running with nothing refusing. The arm (in `scripts/lib/strih-snv-deploy.sh`) now:
//!
//! * resolves AND downloads every requested box's same-SHA artifact before any box is changed, and
//!   refuses a strih artifact whose own `GENLOCK_BUILD_SHA.txt` is another commit;
//! * refuses to start while a previous `setup-strih.sh` is still running on the box;
//! * sweeps the stale `/tmp/genlock-stage-*` dirs FIRST through the existing
//!   `obs-backup-retention.sh --local-sweep` decision (stage dirs only, as the operator, never sudo),
//!   with the stage being deployed touched newest so the sweep can never delete it;
//! * stages the whole tree while the old OBS keeps running — an rsync failure exits 4 naming the
//!   step BEFORE anything is stopped;
//! * stops OBS only through the sanctioned stop code (`strih-obs-stop.sh`); the deploy itself never
//!   sends a kill;
//! * runs `setup-strih.sh` as root with the GH token on STDIN only (never an argv, never a file);
//! * reads back and REFUSES (exit 4) unless the installed marker == the canonical SHA, the installed
//!   libobs bytes match the bundle manifest, `strih-obs.service` is active with the SAME MainPID and
//!   restart count on two consecutive polls, the new OBS log shows `render tick ENABLED`, and `:8899`
//!   reports the canonical SHA.
//!
//! These tests drive the real script with `gh`/`sshpass`/`ssh`/`rsync`/`curl` stubbed on PATH, so
//! no rig and no network is touched.

use std::fs;
use std::path::{Path, PathBuf};
use std::process::Command;
use std::time::{Duration, Instant};
#[path = "support/snv_facts.rs"]
mod snv_facts;
use snv_facts::snv;

const SHA: &str = "abc123def4567890";
const OTHER: &str = "000000000000bad0";
const TOKEN: &str = "tok-SECRET-123";
/// Issue 1487: the strih boxes take the pinned obs release; the fake release's tag.
const OBS_TAG: &str = "v9.9.5";

fn manifest_dir() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR"))
}

fn script() -> PathBuf {
    let s = manifest_dir().join("scripts/deploy-genlock-fleet.sh");
    assert!(s.exists(), "{} not found", s.display());
    s
}

fn lib() -> PathBuf {
    manifest_dir().join("scripts/lib/strih-snv-deploy.sh")
}

fn write_exec(path: &Path, body: &str) {
    fs::write(path, body).unwrap();
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        fs::set_permissions(path, fs::Permissions::from_mode(0o755)).unwrap();
    }
}

/// A stub bin dir: every external command the execute arm uses, configured by STUB_* env vars and
/// logging each call (argv only) to $STUB_DIR/calls.log. stdin handed to the sweep / the setup
/// launch is captured to $STUB_DIR/sweep.stdin / setup.stdin. The ssh stub dispatches on the remote
/// command text, so the step commands keep distinguishing substrings.
fn stub_bin(dir: &Path) -> PathBuf {
    let bin = dir.join("bin");
    fs::create_dir_all(&bin).unwrap();
    write_exec(
        &bin.join("gh"),
        r#"#!/usr/bin/env bash
printf 'gh %s\n' "$*" >> "$STUB_DIR/calls.log"
case "$1 $2" in
  "run view") echo "$STUB_SHA" ;;
  "run list")
    case "$*" in
      *linux-genlock*) [ -n "${STUB_NO_LINUX_RUN:-}" ] && { echo '[]'; exit 0; } ;;
    esac
    printf '[{"databaseId":777,"headSha":"%s","conclusion":"success"}]\n' "$STUB_SHA" ;;
  "run download")
    d=""; while [ "$#" -gt 0 ]; do [ "$1" = "-D" ] && d="$2"; shift; done
    mkdir -p "$d/bin" "$d/lib/x86_64-linux-gnu/obs-plugins"
    : > "$d/bin/obs"
    echo "${STUB_ARTIFACT_SHA:-$STUB_SHA}" > "$d/GENLOCK_BUILD_SHA.txt"
    if [ -n "${STUB_MANIFEST_NO_LIB:-}" ]; then
      printf '{"files":[{"path":"bin/obs","sha256":"x"}]}\n' > "$d/BUNDLE_MANIFEST.json"
    else
      printf '{"files":[{"path":"lib/x86_64-linux-gnu/libobs.so.30","sha256":"%s"}]}\n' "$STUB_LIBSHA" > "$d/BUNDLE_MANIFEST.json"
    fi ;;
  "auth token") echo "$STUB_TOKEN" ;;
  *) echo "gh stub: unhandled $*" >&2; exit 9 ;;
esac
"#,
    );
    write_exec(
        &bin.join("sshpass"),
        r#"#!/usr/bin/env bash
printf 'sshpass %s\n' "$*" >> "$STUB_DIR/calls.log"
[ "$1" = "-p" ] && shift 2
exec "$@"
"#,
    );
    write_exec(
        &bin.join("ssh"),
        r#"#!/usr/bin/env bash
printf 'ssh %s\n' "$*" >> "$STUB_DIR/calls.log"
cmd="${@: -1}"
case "$cmd" in
  hostname) echo "${STUB_HOSTNAME:-strih-snv}"; exit 0 ;;
  *"acceptance gate did not pass"*) echo "${STUB_GATE_ONLY:-0}"; exit 0 ;;
  *"repo/scripts/verify-strih.sh"*) cat > "$STUB_DIR/accept.stdin"; echo "verify-strih output"; [ "${STUB_ACCEPT_RC:-0}" = 0 ] || echo "  FAIL dantesync offset unstable"; exit "${STUB_ACCEPT_RC:-0}" ;;
  *"pgrep -x setup-strih.sh"*)
    if [ -f "$STUB_DIR/setup.stdin" ]; then st="${STUB_INSTALLER_AFTER:-idle}"; else st="${STUB_INSTALLER:-idle}"; fi
    [ "$st" = unreachable ] && exit 255
    echo "$st" ;;
  *--local-sweep*) cat > "$STUB_DIR/sweep.stdin"; echo "SWEEP"; exit "${STUB_SWEEP_RC:-0}" ;;
  *LEFTOVER*) [ -n "${STUB_LEFTOVER:-}" ] && echo "LEFTOVER $STUB_LEFTOVER"; exit "${STUB_STAGECHECK_RC:-0}" ;;
  *setup-strih.rc*) [ -n "${STUB_SETUP_NO_RC:-}" ] || echo "${STUB_SETUP_RC:-0}"; exit 0 ;;
  *run-setup.sh*) cat > "$STUB_DIR/setup.stdin"; exit "${STUB_LAUNCH_RC:-0}" ;;
  *", then run verify-strih"*) [ -n "${STUB_REBOOT_LINE:-}" ] && echo "$STUB_REBOOT_LINE"; exit 0 ;;
  *setup-strih.log*) echo "setup log tail"; exit 0 ;;
  *strih-obs-stop.sh*) exit "${STUB_STOP_RC:-0}" ;;
  *GENLOCK_BUILD_SHA.txt*)
    n=0; [ -f "$STUB_DIR/readback.n" ] && n="$(cat "$STUB_DIR/readback.n")"; n=$((n + 1)); echo "$n" > "$STUB_DIR/readback.n"
    pid=4242; restarts=0
    if [ -n "${STUB_CRASHLOOP:-}" ]; then pid=$((4242 + n)); restarts="$n"; fi
    if [ -n "${STUB_LATE_CRASHLOOP:-}" ] && [ "$n" -ge 3 ]; then pid=$((4242 + n)); restarts="$n"; fi
    printf 'installed=%s obs_tag=%s active=%s pid=%s restarts=%s lib=%s tick=%s hub=%s abuf=%s jxs=%s\n' "${STUB_INSTALLED:-$STUB_SHA}" "${STUB_OBS_TAG:-v9.9.5}" "${STUB_ACTIVE:-active}" "$pid" "$restarts" "${STUB_LIB:-$STUB_LIBSHA}" "${STUB_TICK:-1}" "${STUB_HUB-9.9.3}" "${STUB_ABUF-0}" "${STUB_JXS:-off}"; exit 0 ;;
  *"--user start"*) exit "${STUB_START_RC:-0}" ;;
  *) exit "${STUB_SSH_RC:-0}" ;;
esac
"#,
    );
    write_exec(
        &bin.join("rsync"),
        r#"#!/usr/bin/env bash
printf 'rsync %s\n' "$*" >> "$STUB_DIR/calls.log"
if [ -n "${STUB_RSYNC_FAIL_ON:-}" ]; then
  case "$*" in *"$STUB_RSYNC_FAIL_ON"*) echo "rsync: write failed: Disk quota exceeded (122)" >&2; exit 11 ;; esac
fi
exit 0
"#,
    );
    // the rig-busy read (issue 1317, the broadcast guard): a fake obs_phase2.py on the
    // STRIH_LX_OBS_PHASE2_DIR seam, so no test ever opens a WebSocket to the real rig. It answers
    // `rig-busy-check` in the shape scripts/obs_phase2.py prints, per STUB_RIG_BUSY (default idle).
    write_exec(
        &dir.join("lease.sh"),
        r#"rig_lease_atom_holder() {
  [ -n "${STUB_LEASE_HOLDER-test-run}" ] || return 1
  echo "someone/else#${STUB_LEASE_HOLDER-test-run} run_url=x job=y expected_release_at=z"
}
"#,
    );
    let obs = dir.join("obs");
    fs::create_dir_all(&obs).unwrap();
    write_exec(
        &obs.join("obs_phase2.py"),
        r#"#!/usr/bin/env python3
import json, os, sys
with open(os.path.join(os.environ["STUB_DIR"], "calls.log"), "a") as f:
    f.write("obs_phase2 " + " ".join(sys.argv[1:]) + "\n")
mode = os.environ.get("STUB_RIG_BUSY", "idle")
cmd = sys.argv[1] if len(sys.argv) > 1 else ""
if cmd == "rig-busy-check" and mode == "live-after-stage":
    n_file = os.path.join(os.environ["STUB_DIR"], "rigbusy.n")
    n = int(open(n_file).read()) if os.path.exists(n_file) else 0
    open(n_file, "w").write(str(n + 1))
    mode = "idle" if n == 0 else "streaming"
def box(host, streaming=False, recording=False, tc=None):
    return {"host": host, "streaming": streaming, "recording": recording, "recordTimecode": tc}
if cmd == "rig-busy-check":
    if mode == "idle":
        print(json.dumps({"busy": False, "reasons": [], "diagnostics": [box("strih"), box("stream")]}))
    elif mode == "streaming":
        print(json.dumps({"busy": True, "reasons": ["stream is streaming (GetStreamStatus.outputActive=true)"],
                          "diagnostics": [box("strih"), box("stream", streaming=True)], "hint": "a real broadcast"}))
    elif mode == "recording":
        print(json.dumps({"busy": True, "reasons": ["strih is recording (GetRecordStatus.outputActive=true)"],
                          "diagnostics": [box("strih", recording=True, tc="00:04:10.000"), box("stream")]}))
    elif mode == "partial-busy":
        print(json.dumps({"busy": None, "reasons": ["strih (10.77.9.202) unreachable: timed out"],
                          "diagnostics": [box("stream", streaming=True)]}))
        sys.exit(3)
    elif mode == "unreachable":
        print(json.dumps({"busy": None, "reasons": ["strih unreachable", "stream unreachable"], "diagnostics": []}))
        sys.exit(3)
elif cmd == "stream-detail":
    print("server=rtmp://a.rtmp.youtube.com/live2 outputDuration=00:12:34")
"#,
    );
    write_exec(
        &bin.join("curl"),
        r#"#!/usr/bin/env bash
printf 'curl %s\n' "$*" >> "$STUB_DIR/calls.log"
printf '{"genlock_build_sha":"%s"}\n' "${STUB_BS_SHA:-$STUB_SHA}"
"#,
    );
    bin
}

struct Run {
    code: i32,
    out: String,
    err: String,
    calls: String,
    dir: tempfile::TempDir,
}

impl Run {
    fn file(&self, name: &str) -> String {
        fs::read_to_string(self.dir.path().join(name)).unwrap_or_default()
    }
    fn fleet_log(&self) -> String {
        fs::read_to_string(
            self.dir
                .path()
                .join("home/.camera-box/genlock-fleet-deploy.log"),
        )
        .unwrap_or_default()
    }
    /// index of the first calls.log line containing `needle` (panics when absent).
    fn at(&self, needle: &str) -> usize {
        self.calls
            .lines()
            .position(|l| l.contains(needle))
            .unwrap_or_else(|| panic!("no call containing `{needle}`:\n{}", self.calls))
    }
    /// index of the LAST calls.log line containing `needle`, or None.
    fn last(&self, needle: &str) -> Option<usize> {
        self.calls
            .lines()
            .enumerate()
            .filter(|(_, l)| l.contains(needle))
            .map(|(i, _)| i)
            .last()
    }
}

/// Issue 1487: a stand-in intercom release under DIR + the pin that matches it, so the tree step
/// never reaches GitHub (the two seams of strih-intercom-release.sh). Returns (pin, tarball).
fn fake_intercom_release(dir: &Path) -> (PathBuf, PathBuf) {
    let d = dir.join("fake-intercom-release");
    fs::create_dir_all(&d).unwrap();
    let fix = manifest_dir().join("tests/fixtures/intercom_pinned");
    for e in fs::read_dir(&fix).unwrap() {
        let e = e.unwrap();
        fs::copy(e.path(), d.join(e.file_name())).unwrap();
    }
    let hub = d.join("intercom-hub");
    fs::write(&hub, "#!/bin/sh\necho 'intercom-hub 9.9.3'\n").unwrap();
    let mut mode = fs::metadata(&hub).unwrap().permissions();
    std::os::unix::fs::PermissionsExt::set_mode(&mut mode, 0o755);
    fs::set_permissions(&hub, mode).unwrap();
    let tb = dir.join("fake-intercom-release.tar.gz");
    let st = Command::new("tar")
        .arg("czf")
        .arg(&tb)
        .arg("-C")
        .arg(&d)
        .arg(".")
        .status()
        .unwrap();
    assert!(st.success());
    let sum = Command::new("sha256sum").arg(&tb).output().unwrap();
    let text = String::from_utf8(sum.stdout).unwrap();
    let sha = text.split_whitespace().next().unwrap();
    let pin = dir.join("fake-intercom-pin");
    fs::write(
        &pin,
        format!("INTERCOM_RELEASE_TAG=v9.9.3\nINTERCOM_RELEASE_SHA256={sha}\n"),
    )
    .unwrap();
    (pin, tb)
}

/// Issue 1487: a stand-in shading service release, already in its cache dir, + the pin that matches
/// it, so the tree step never reaches GitHub. Returns (pin, cache).
fn fake_shading_release(dir: &Path) -> (PathBuf, PathBuf) {
    let asset = "bkshading-service-linux-amd64.tar.gz";
    let d = dir.join("fake-shading/bkshading-service");
    fs::create_dir_all(d.join("web")).unwrap();
    let bin = d.join("bkshading");
    fs::write(&bin, "#!/bin/sh\necho 'bkshading 9.9.4'\n").unwrap();
    let mut mode = fs::metadata(&bin).unwrap().permissions();
    std::os::unix::fs::PermissionsExt::set_mode(&mut mode, 0o755);
    fs::set_permissions(&bin, mode).unwrap();
    let cache = dir.join("fake-shading-cache");
    fs::create_dir_all(cache.join("v9.9.4")).unwrap();
    let tb = cache.join("v9.9.4").join(asset);
    let st = Command::new("tar")
        .arg("czf")
        .arg(&tb)
        .arg("-C")
        .arg(dir.join("fake-shading"))
        .arg("bkshading-service")
        .status()
        .unwrap();
    assert!(st.success());
    let sum = Command::new("sha256sum").arg(&tb).output().unwrap();
    let text = String::from_utf8(sum.stdout).unwrap();
    let sha = text.split_whitespace().next().unwrap();
    let pin = dir.join("fake-shading-pin");
    fs::write(
        &pin,
        format!("SHADING_RELEASE_TAG=v9.9.4\nSHADING_SERVICE_LINUX_AMD64_SHA256={sha}\n"),
    )
    .unwrap();
    (pin, cache)
}

/// Issue 1599: a stand-in tally release, its two tarballs already in the cache dir, + the pin that
/// matches them, so the tree step (`tally_release_ensure`) never reaches GitHub. Returns (pin, cache).
fn fake_tally_release(dir: &Path) -> (PathBuf, PathBuf) {
    let cache = dir.join("fake-tally-cache");
    let d = cache.join("v9.9.5");
    fs::create_dir_all(&d).unwrap();
    let mut pin = String::from("TALLY_RELEASE_TAG=v9.9.5\n");
    for (key, asset) in [
        (
            "TALLY_FIRMWARE_TARBALL_SHA256",
            "tally-firmware-v9.9.5.tar.gz",
        ),
        (
            "TALLY_SERVICE_TARBALL_SHA256",
            "tally-service-v9.9.5.tar.gz",
        ),
    ] {
        let tb = d.join(asset);
        fs::write(&tb, format!("fake {asset}\n")).unwrap();
        pin.push_str(&format!("{key}={}\n", sha256_of(&tb)));
    }
    let pin_file = dir.join("fake-tally-pin");
    fs::write(&pin_file, pin).unwrap();
    (pin_file, cache)
}

/// Issue 1519: dstack's two pinned leg-filter files under a file:// mirror laid out like the raw tag
/// tree (`<tag>/tools/linux/<file>`), so the staging step never reaches the network.
fn dstack_leg_filter_mirror(dir: &Path) -> PathBuf {
    let base = dir.join("dstack-mirror");
    // The tag comes from the pin itself, so a pin bump never leaves this mirror on an old tag.
    let pin = fs::read_to_string(manifest_dir().join("scripts/dstack-leg-filter.pin")).unwrap();
    let tag = pin
        .lines()
        .find_map(|l| l.strip_prefix("DSTACK_LEG_FILTER_TAG="))
        .expect("DSTACK_LEG_FILTER_TAG in scripts/dstack-leg-filter.pin")
        .trim()
        .to_string();
    let d = base.join(format!("{tag}/tools/linux"));
    fs::create_dir_all(&d).unwrap();
    for f in ["dante-leg.nft", "dante-leg-notrack.nft"] {
        fs::copy(
            manifest_dir()
                .join("tests/fixtures/dstack_leg_1519")
                .join(f),
            d.join(f),
        )
        .unwrap();
    }
    // issue 1577: dstack's pinned NIC standard + checker, staged into the tree by the same deploy step
    let pin = fs::read_to_string(manifest_dir().join("scripts/dstack-nic-standard.pin")).unwrap();
    let tag = pin
        .lines()
        .find_map(|l| l.strip_prefix("DSTACK_NIC_STANDARD_TAG="))
        .expect("DSTACK_NIC_STANDARD_TAG in scripts/dstack-nic-standard.pin")
        .trim()
        .to_string();
    for (rel, f) in [
        ("docs", "nic-standard.json"),
        ("tools/linux", "nic-standard-check.py"),
        ("tools/linux", "nic-standard-apply.py"),
    ] {
        let d = base.join(format!("{tag}/{rel}"));
        fs::create_dir_all(&d).unwrap();
        fs::copy(
            manifest_dir()
                .join("tests/fixtures/nic_standard_1577")
                .join(f),
            d.join(f),
        )
        .unwrap();
    }
    base
}

fn sha256_of(p: &Path) -> String {
    let sum = Command::new("sha256sum").arg(p).output().unwrap();
    String::from_utf8(sum.stdout).unwrap()[..64].to_string()
}

/// Issue 1487: a stand-in obs release, already in its cache dir, + the pin that matches it (commit =
/// SHA), so the download step never reaches GitHub. `artifact_sha` writes another commit into the
/// bundle's marker, `no_lib` leaves libobs.so.30 out of the manifest, `absent` publishes nothing.
/// Issue 1505: the release also carries its Windows zip (the only source of a Windows box's bytes);
/// `no_win` leaves it, and its two pin fields, out. Returns (pin, cache, the libobs.so.30 sha256).
fn fake_obs_release(
    dir: &Path,
    artifact_sha: Option<&str>,
    no_lib: bool,
    absent: bool,
    no_win: bool,
) -> (PathBuf, PathBuf, String) {
    let stage = dir.join("fake-obs-stage");
    let files = [
        ("bin/obs", "#!/bin/sh\necho obs\n".to_string()),
        (
            "lib/x86_64-linux-gnu/libobs.so.30",
            "fake libobs\n".to_string(),
        ),
        (
            "lib/x86_64-linux-gnu/obs-plugins/dante-input.so",
            "fake dante\n".to_string(),
        ),
        ("RUNTIME_PACKAGES.txt", "libqt6core6t64\n".to_string()),
        (
            "STRIH_BUILD_FLAGS.txt",
            "TARGET-RELEASE: ubuntu-26.04\n".to_string(),
        ),
        (
            "GENLOCK_BUILD_SHA.txt",
            format!("{}\n", artifact_sha.unwrap_or(SHA)),
        ),
        (
            "OBS_RELEASE.txt",
            format!("tag={OBS_TAG}\ncommit={SHA}\nversion=9.9.5\n"),
        ),
    ];
    let mut entries = Vec::new();
    for (rel, text) in &files {
        let f = stage.join(rel);
        fs::create_dir_all(f.parent().unwrap()).unwrap();
        fs::write(&f, text).unwrap();
        if no_lib && rel.ends_with("libobs.so.30") {
            continue;
        }
        entries.push(format!(
            "    {{\"path\": \"{rel}\", \"sha256\": \"{}\"}}",
            sha256_of(&f)
        ));
    }
    let libsha = sha256_of(&stage.join("lib/x86_64-linux-gnu/libobs.so.30"));
    let manifest = format!(
        "{{\n  \"release\": {{\"obs_tag\": \"{OBS_TAG}\", \"obs_commit\": \"{SHA}\", \"genlock_stats_version\": 4, \"genlock_output_stats_version\": 1}},\n  \"files\": [\n{}\n  ]\n}}\n",
        entries.join(",\n")
    );
    fs::write(stage.join("BUNDLE_MANIFEST.json"), &manifest).unwrap();
    let cache = dir.join("fake-obs-cache");
    let rel_dir = cache.join(OBS_TAG);
    fs::create_dir_all(&rel_dir).unwrap();
    let tb = rel_dir.join(format!("obs-strih-linux-x86_64-{OBS_TAG}.tar.zst"));
    let st = Command::new("bash")
        .arg("-c")
        .arg("tar -C \"$1\" -cf - . | zstd -q -o \"$2\"")
        .arg("pack")
        .arg(&stage)
        .arg(&tb)
        .status()
        .unwrap();
    assert!(st.success());
    fs::write(rel_dir.join("BUNDLE_MANIFEST.json"), &manifest).unwrap();
    let win_pin = if no_win {
        String::new()
    } else {
        fake_windows_zip(dir, &rel_dir)
    };
    let pin = dir.join("fake-obs-pin");
    fs::write(
        &pin,
        format!(
            "OBS_RELEASE_TAG={OBS_TAG}\nOBS_RELEASE_COMMIT={SHA}\nOBS_RELEASE_STRIH_SHA256={}\nOBS_RELEASE_MANIFEST_SHA256={}\n{win_pin}",
            sha256_of(&tb),
            sha256_of(&rel_dir.join("BUNDLE_MANIFEST.json"))
        ),
    )
    .unwrap();
    if absent {
        fs::remove_dir_all(&rel_dir).unwrap();
    }
    (pin, cache, libsha)
}

/// Issue 1505: the release's Windows zip (`obs-windows-x64-<tag>.zip`, the windows stage layout with
/// the files `obs_release_windows_bundle` requires) + its `WINDOWS_MANIFEST.json`, put straight into
/// the cache dir REL_DIR so no fetch runs. Returns the two pin lines.
fn fake_windows_zip(dir: &Path, rel_dir: &Path) -> String {
    let stage = dir.join("fake-obs-win-stage");
    let zip = rel_dir.join(format!("obs-windows-x64-{OBS_TAG}.zip"));
    let st = Command::new("python3")
        .arg("-I")
        .arg("-c")
        .arg(
            r#"import hashlib, json, sys, zipfile
from pathlib import Path
stage, zp, man, tag, commit = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3]), sys.argv[4], sys.argv[5]
nl = chr(10)
files = {"bin/64bit/obs64.exe": "obs64", "bin/64bit/obs.dll": "libobs",
         "obs-plugins/64bit/distroav.dll": "distroav", "obs-plugins/64bit/obs-vban.dll": "vban",
         "obs-plugins/64bit/vlc-video.dll": "vlc", "GENLOCK_BUILD_SHA.txt": commit + nl,
         "OBS_RELEASE.txt": nl.join(["tag=" + tag, "commit=" + commit, "version=" + tag[1:]]) + nl}
for rel, text in files.items():
    f = stage / rel
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(text)
m = {"release": {"obs_tag": tag, "obs_commit": commit, "genlock_stats_version": 4,
                 "genlock_output_stats_version": 1},
     "files": [{"path": rel, "sha256": hashlib.sha256((stage / rel).read_bytes()).hexdigest()} for rel in files]}
text = json.dumps(m, indent=2) + nl
(stage / "BUNDLE_MANIFEST.json").write_text(text)
man.write_text(text)
with zipfile.ZipFile(zp, "w") as z:
    for p in sorted(stage.rglob("*")):
        if p.is_file():
            z.write(p, p.relative_to(stage).as_posix())
"#,
        )
        .arg(&stage)
        .arg(&zip)
        .arg(rel_dir.join("WINDOWS_MANIFEST.json"))
        .arg(OBS_TAG)
        .arg(SHA)
        .status()
        .unwrap();
    assert!(st.success(), "the fake Windows zip");
    format!(
        "OBS_RELEASE_WINDOWS_SHA256={}\nOBS_RELEASE_WINDOWS_MANIFEST_SHA256={}\n",
        sha256_of(&zip),
        sha256_of(&rel_dir.join("WINDOWS_MANIFEST.json"))
    )
}

fn run_exec_boxes(boxes: &str, extra_env: &[(&str, &str)]) -> Run {
    let dir = tempfile::tempdir().expect("tempdir");
    let env_of = |k: &str| extra_env.iter().find(|(n, _)| *n == k).map(|(_, v)| *v);
    let (obs_pin, obs_cache, libsha) = fake_obs_release(
        dir.path(),
        env_of("STUB_ARTIFACT_SHA"),
        env_of("STUB_MANIFEST_NO_LIB").is_some(),
        env_of("STUB_NO_OBS_RELEASE").is_some(),
        env_of("STUB_NO_WIN_ZIP").is_some(),
    );
    let (intercom_pin, intercom_tarball) = fake_intercom_release(dir.path());
    let (shading_pin, shading_cache) = fake_shading_release(dir.path());
    let (tally_pin, tally_cache) = fake_tally_release(dir.path());
    let dstack_mirror = dstack_leg_filter_mirror(dir.path());
    let bin = stub_bin(dir.path());
    let home = dir.path().join("home");
    fs::create_dir_all(&home).unwrap();
    let path = format!(
        "{}:{}",
        bin.display(),
        std::env::var("PATH").unwrap_or_default()
    );
    let mut cmd = Command::new(script());
    cmd.args(["--run-id", "R1", "--boxes", boxes])
        .current_dir(manifest_dir())
        .env("PATH", path)
        .env("HOME", &home)
        .env("OBS_FLEET_NO_OBS", "") // issue 1647: a Windows box that has an OBS
        .env("STUB_DIR", dir.path())
        .env("STUB_SHA", SHA)
        .env("STUB_TOKEN", TOKEN)
        .env("STUB_LIBSHA", &libsha)
        .env("OBS_RELEASE_PIN_FILE", &obs_pin)
        .env("OBS_RELEASE_CACHE", &obs_cache)
        .env(
            "OBS_RELEASE_URL",
            format!("file://{}", dir.path().join("no-obs-release").display()),
        )
        .env("STRIH_INTERCOM_PIN_FILE", &intercom_pin)
        .env("STRIH_INTERCOM_TARBALL_SRC", &intercom_tarball)
        .env("SHADING_RELEASE_PIN_FILE", &shading_pin)
        .env("SHADING_RELEASE_CACHE", &shading_cache)
        .env("TALLY_RELEASE_PIN_FILE", &tally_pin)
        .env("TALLY_RELEASE_CACHE", &tally_cache)
        .env(
            "TALLY_RELEASE_URL",
            format!("file://{}", dir.path().join("no-tally-release").display()),
        )
        .env(
            "STRIH_DANTE_LEG_URL",
            format!("file://{}", dstack_mirror.display()),
        )
        .env("STRIH_DANTE_LEG_CACHE", dir.path().join("dstack-cache"))
        .env(
            "NIC_STANDARD_URL",
            format!("file://{}", dstack_mirror.display()),
        )
        .env("NIC_STANDARD_CACHE", dir.path().join("nic-standard-cache"))
        .env_remove("NIC_STANDARD_PIN_FILE")
        .env(
            "STRIH_DANTE_LEG_PIN_FILE",
            manifest_dir().join("scripts/dstack-leg-filter.pin"),
        )
        .env("STRIH_LX_SETUP_POLLS", "3")
        .env("STRIH_LX_SETUP_POLL_SECS", "0")
        .env("STRIH_LX_VERIFY_POLLS", "3")
        .env("STRIH_LX_VERIFY_POLL_SECS", "0")
        .env("STRIH_LX_VERIFY_SETTLE_SECS", "0")
        .env("STRIH_LX_OBS_PHASE2_DIR", dir.path().join("obs"))
        // issue 1754: the lease, held by this run unless a test says otherwise
        .env("STRIH_LX_LEASE_LIB", dir.path().join("lease.sh"))
        .env("RIG_LEASE_RUN_ID", "test-run")
        // the guard passes --password "$OBS_PASSWORD" to obs_phase2.py; the fake logs its argv to
        // calls.log (printed by failing asserts) -- never let a real password reach a test log.
        .env_remove("OBS_PASSWORD")
        .env_remove("STRIH_LX_IP")
        .env_remove("STRIH_LX_USER")
        .env_remove("STRIH_LX_PW")
        .env_remove("STRIH_LX_GH_TOKEN");
    for (k, v) in extra_env {
        cmd.env(k, v);
    }
    let o = cmd.output().expect("run deploy-genlock-fleet.sh");
    let calls = fs::read_to_string(dir.path().join("calls.log")).unwrap_or_default();
    Run {
        code: o.status.code().unwrap_or(-1),
        out: String::from_utf8_lossy(&o.stdout).into_owned(),
        err: String::from_utf8_lossy(&o.stderr).into_owned(),
        calls,
        dir,
    }
}

fn run_exec(extra_env: &[(&str, &str)]) -> Run {
    run_exec_boxes("strih-snv", extra_env)
}

/// The happy path: every step in order, the stage fully staged BEFORE the graceful stop, the token
/// only on the setup launch's stdin, a fail-closed read-back that passes on two stable polls, and
/// the durable fleet log now records strih-snv (it is really deployed).
#[test]
fn strih_lx_execute_stages_first_then_stops_sets_up_starts_and_verifies_1317() {
    let r = run_exec(&[]);
    assert_eq!(
        r.code, 0,
        "a clean strih-snv execute must succeed.\nout={}\nerr={}\ncalls={}",
        r.out, r.err, r.calls
    );
    let stage = format!("/tmp/genlock-stage-{SHA}");
    // issue 1487: the pinned obs release, never a linux-genlock.yml artifact of this repo.
    assert!(!r.calls.contains("linux-genlock"), "{}", r.calls);
    assert!(
        r.out.contains(&format!(
            "the pinned obs release {OBS_TAG} unpacked + verified file by file, GENLOCK_BUILD_SHA={SHA}"
        )),
        "out={}\nerr={}",
        r.out,
        r.err
    );
    // order: installer preflight < prep(touch) < sweep < stage check < rsync bundle/repo < stop
    //        < launch < rc poll < start < read-back < :8899
    let pre = r.at("pgrep -x setup-strih.sh");
    let prep = r.at(&format!("touch '{stage}'"));
    let sweep = r.at("--local-sweep");
    let check = r.at("LEFTOVER");
    let rs_bundle = r.at(&format!("{stage}/bundle/"));
    let rs_repo = r.at(&format!("{stage}/repo/"));
    let stop = r.at("strih-obs-stop.sh");
    let launch = r.at("run-setup.sh");
    let rc = r.at("setup-strih.rc");
    let start = r.at("--user start");
    let readback = r.at("GENLOCK_BUILD_SHA.txt");
    // dev1's own :8899 curl (a calls.log line of the curl stub), never the read-back's remote text,
    // which since issue 1485 also runs curl on the box (the hub's /api/version)
    let bs = r
        .calls
        .lines()
        .position(|l| l.starts_with("curl "))
        .unwrap_or_else(|| panic!("no dev1 curl call:\n{}", r.calls));
    assert!(
        pre < prep
            && prep < sweep
            && sweep < check
            && check < rs_bundle
            && rs_bundle < stop
            && rs_repo < stop,
        "the stage is complete BEFORE the stop:\n{}",
        r.calls
    );
    assert!(
        stop < launch && launch < rc && rc < start && start < readback && readback < bs,
        "stop -> setup -> start -> read-back:\n{}",
        r.calls
    );
    // issue 1553: /tmp is RAM, so the installed build's copy (2.3 GB) goes once the box is read back.
    let drop_bundle = r.at(&format!("rm -rf '{stage}/bundle'"));
    assert!(
        r.last("GENLOCK_BUILD_SHA.txt").unwrap() < drop_bundle,
        "the staged bundle goes only after the last read-back:\n{}",
        r.calls
    );
    // the read-back needs TWO consecutive good polls (MainPID + NRestarts stable).
    assert!(
        r.calls.matches("GENLOCK_BUILD_SHA.txt").count() >= 2,
        "a single momentary `active` is never enough:\n{}",
        r.calls
    );
    // the sweep reuses obs-backup-retention.sh's own --local-sweep decision, stage dirs only, as
    // the operator (no sudo, no password line), from the COMMITTED tree.
    let sweep_line = r.calls.lines().nth(sweep).unwrap();
    assert!(
        sweep_line.contains("--stages-only")
            && sweep_line.contains("--stage-parent /tmp --keep-runs 1 --keep-days 0 --execute")
            && !sweep_line.contains("sudo"),
        "{sweep_line}"
    );
    let sweep_stdin = r.file("sweep.stdin");
    assert!(
        !sweep_stdin.starts_with("newlevel") && sweep_stdin.contains("obs_backup_sweep()"),
        "the sweep program is obs-backup-retention.sh itself, no password line:\n{sweep_stdin}"
    );
    // the GH token travels ONLY on the setup launch's stdin.
    assert!(
        r.file("setup.stdin").contains(&format!("ghtoken:{TOKEN}")),
        "the setup launch receives the token on stdin"
    );
    assert!(
        !r.calls.contains(TOKEN) && !r.out.contains(TOKEN) && !r.err.contains(TOKEN),
        "the GH token never appears in any argv or output:\n{}",
        r.calls
    );
    // the deploy itself sends no kill (the stop is delegated to strih-obs-stop.sh).
    for k in ["kill -9", "-KILL", "SIGKILL", "killall", "kill -s"] {
        assert!(
            !r.calls.contains(k),
            "the deploy never sends `{k}`:\n{}",
            r.calls
        );
    }
    // every remote command is time-bounded.
    for l in r.calls.lines().filter(|l| l.starts_with("sshpass ")) {
        if l.contains(" rsync ") {
            assert!(
                l.contains("--timeout="),
                "rsync without an I/O timeout: {l}"
            );
        } else if l.contains(" ssh ") {
            assert!(l.contains(" timeout "), "unbounded ssh call: {l}");
        }
    }
    assert!(
        r.fleet_log().contains(SHA) && r.fleet_log().contains("strih-snv"),
        "the durable fleet log records the deployed strih-snv:\n{}",
        r.fleet_log()
    );
}

/// The 23.9. incident: rsync dies on the full /tmp quota. The deploy must exit 4 NAMING the step,
/// and must not have stopped OBS (the old build keeps running, on purpose and visibly).
#[test]
fn strih_lx_rsync_failure_is_loud_and_never_stops_obs_1317() {
    let r = run_exec(&[("STUB_RSYNC_FAIL_ON", "/bundle/")]);
    assert_eq!(r.code, 4, "rsync failure = exit 4.\nerr={}", r.err);
    assert!(
        r.err.contains("[strih-snv stage]") && r.err.contains("rc=11"),
        "the error names the step and the rsync rc:\n{}",
        r.err
    );
    assert!(
        !r.calls.contains("strih-obs-stop.sh") && !r.calls.contains("run-setup.sh"),
        "nothing is stopped or installed after a failed stage:\n{}",
        r.calls
    );
    assert!(
        r.fleet_log().is_empty(),
        "no fleet-log line for a failed deploy"
    );
}

/// A failed sweep (the quota cannot be freed), a failed stage prep, or a stage that vanished are
/// loud too, before any byte is staged. A stage dir the sweep could not remove is a loud WARNING.
#[test]
fn strih_lx_sweep_failures_are_loud_before_staging_1317() {
    for env in [
        ("STUB_SWEEP_RC", "1"),
        ("STUB_SSH_RC", "1"),
        ("STUB_STAGECHECK_RC", "3"),
    ] {
        let r = run_exec(&[env]);
        assert_eq!(r.code, 4, "{env:?}: err={}", r.err);
        assert!(r.err.contains("[strih-snv sweep]"), "{env:?}: {}", r.err);
        assert!(
            !r.calls.contains("rsync "),
            "{env:?}: no staging after a failed sweep:\n{}",
            r.calls
        );
    }
    let r = run_exec(&[("STUB_LEFTOVER", "/tmp/genlock-stage-0ld")]);
    assert_eq!(r.code, 0, "a leftover only warns.\nerr={}", r.err);
    assert!(
        r.err.contains("WARNING") && r.err.contains("/tmp/genlock-stage-0ld"),
        "{}",
        r.err
    );
}

/// A previous setup-strih.sh still running on the box: refuse before the sweep could delete the
/// stage it is reading, and never start a second concurrent installer.
#[test]
fn strih_lx_refuses_while_a_previous_installer_runs_1317() {
    let r = run_exec(&[("STUB_INSTALLER", "alive")]);
    assert_eq!(r.code, 4, "err={}", r.err);
    assert!(
        r.err.contains("[strih-snv preflight]") && r.err.contains("setup-strih.sh"),
        "{}",
        r.err
    );
    for c in [
        "--local-sweep",
        "rsync ",
        "strih-obs-stop.sh",
        "run-setup.sh",
    ] {
        assert!(!r.calls.contains(c), "`{c}` must not run:\n{}", r.calls);
    }
}

/// The read-back is a REFUSAL, not a printout: marker, installed libobs bytes, unit state, a stable
/// MainPID/NRestarts across two polls (a crash-looping Type=simple unit reads `active` between
/// restarts), the new log's render tick, and :8899 must all agree.
#[test]
fn strih_lx_readback_refuses_a_wrong_sha_dead_or_crashlooping_obs_1317() {
    for (env, want) in [
        (("STUB_INSTALLED", OTHER), "GENLOCK_BUILD_SHA.txt"),
        (("STUB_ACTIVE", "failed"), "strih-obs.service"),
        (("STUB_BS_SHA", OTHER), ":8899"),
        (("STUB_LIB", "libobs-bytes-stale"), "libobs.so.30"),
        (("STUB_TICK", "0"), "render tick ENABLED"),
        (("STUB_CRASHLOOP", "1"), "MainPID"),
        // issue 1485: the running intercom hub must be the pinned release (a new install left on the
        // old process, 4.11.2026), and an unreadable /api/version is no pass.
        (("STUB_HUB", "9.9.2"), "intercom hub"),
        (("STUB_HUB", ""), "intercom hub"),
        // issue 1425 (28.10.2026 strih-pp): the started OBS must hold the box's FIXED audio
        // buffering (STRIH_AUDIO_BUFFERING_MS of strih-snv.env = 0).
        (("STUB_ABUF", "nd"), "NOT deterministic"),
        (("STUB_ABUF", "none"), "no genlock-audio-buffering line"),
        (("STUB_ABUF", "85"), "FIXED at 85 ms"),
        (("STUB_ABUF", ""), "audio buffering is <unreadable>"),
    ] {
        let r = run_exec(&[env]);
        assert_eq!(r.code, 4, "{env:?} must refuse.\nerr={}", r.err);
        assert!(
            r.err.contains("[strih-snv verify]") && r.err.contains(want),
            "{env:?}: the refusal names `{want}`:\n{}",
            r.err
        );
        assert!(r.fleet_log().is_empty(), "{env:?}: no fleet-log line");
    }
}

/// setup-strih.sh failing (non-zero rc file) is loud, shows the log tail, and still brings OBS back
/// up best-effort so the box is not left dark — but the deploy is FAILED (exit 4, no log line). A
/// setup that is still running (no rc in the budget, or a launch whose ssh dropped after the detach)
/// never gets OBS started over it.
#[test]
fn strih_lx_setup_failure_is_loud_and_never_starts_obs_over_a_running_installer_1317() {
    let r = run_exec(&[("STUB_SETUP_RC", "1")]);
    assert_eq!(r.code, 4, "err={}", r.err);
    assert!(
        r.err.contains("[strih-snv setup]") && r.err.contains("rc=1"),
        "{}",
        r.err
    );
    assert!(
        r.out.contains("setup log tail"),
        "the log tail is shown:\n{}",
        r.out
    );
    assert!(
        r.at("setup-strih.rc") < r.at("--user start"),
        "OBS is restarted best-effort after the failed setup:\n{}",
        r.calls
    );
    assert!(
        r.fleet_log().is_empty(),
        "no fleet-log line for a failed deploy"
    );

    // no rc within the budget, installer still alive -> named timeout, OBS NOT started.
    let r = run_exec(&[("STUB_SETUP_NO_RC", "1"), ("STUB_INSTALLER_AFTER", "alive")]);
    assert_eq!(r.code, 4, "err={}", r.err);
    assert!(
        r.err.contains("[strih-snv setup]") && r.err.contains("no rc"),
        "{}",
        r.err
    );
    assert!(
        !r.calls.contains("--user start"),
        "never start OBS over a running installer:\n{}",
        r.calls
    );

    // review round 2: the launch ssh dropped AFTER the detach while this deploy's own installer
    // runs (the preflight saw none) -> follow it through the rc poll, never leave the strih dark.
    let r = run_exec(&[("STUB_LAUNCH_RC", "255"), ("STUB_INSTALLER_AFTER", "alive")]);
    assert_eq!(r.code, 0, "err={}", r.err);
    assert!(
        r.err.contains("WARNING") && r.err.contains("rc=255"),
        "the dropped launch is reported:\n{}",
        r.err
    );
    assert!(
        r.at("run-setup.sh") < r.at("setup-strih.rc")
            && r.at("setup-strih.rc") < r.at("--user start"),
        "{}",
        r.calls
    );

    // launch failed and no installer is running -> the previous OBS is started best-effort.
    let r = run_exec(&[("STUB_LAUNCH_RC", "1")]);
    assert_eq!(r.code, 4, "err={}", r.err);
    assert!(
        r.at("run-setup.sh") < r.last("--user start").expect("best-effort start"),
        "{}",
        r.calls
    );
}

/// A graceful stop that does not complete is a refusal (nothing installed) followed by a
/// best-effort start; the deploy itself never escalates to a kill. A failed start is loud.
#[test]
fn strih_lx_stop_or_start_failure_is_loud_1317() {
    let r = run_exec(&[("STUB_STOP_RC", "5")]);
    assert_eq!(r.code, 4, "err={}", r.err);
    assert!(r.err.contains("[strih-snv stop]"), "{}", r.err);
    assert!(
        !r.calls.contains("run-setup.sh"),
        "no install over a still-running OBS:\n{}",
        r.calls
    );
    assert!(
        r.at("strih-obs-stop.sh") < r.at("--user start"),
        "best-effort start after a failed stop:\n{}",
        r.calls
    );

    let r = run_exec(&[("STUB_START_RC", "1")]);
    assert_eq!(r.code, 4, "err={}", r.err);
    assert!(r.err.contains("[strih-snv start]"), "{}", r.err);
    assert!(r.fleet_log().is_empty(), "no fleet-log line");
}

/// The same-SHA contract and the local preparation: a foreign artifact, a manifest with no libobs
/// entry, no linux-genlock run, an empty GH token, or a non-IPv4 dial override are all exit 3
/// before the box is touched.
#[test]
fn strih_lx_preparation_failures_never_touch_the_box_1317() {
    for (env, step, want) in [
        (("STUB_ARTIFACT_SHA", OTHER), "[strih-snv download]", OTHER),
        (
            ("STUB_MANIFEST_NO_LIB", "1"),
            "[strih-snv download]",
            "libobs.so.30",
        ),
        (
            ("STUB_NO_OBS_RELEASE", "1"),
            "[strih-snv download]",
            "never another build",
        ),
        (("STUB_TOKEN", ""), "[strih-snv tree]", "GH_TOKEN"),
        (
            ("STRIH_LX_IP", "strih-snv.lan"),
            "[strih-snv resolve]",
            "IPv4",
        ),
        (("STRIH_LX_IP", "999.1.1.1"), "[strih-snv resolve]", "IPv4"),
        (("STRIH_LX_IP", "10.77.9"), "[strih-snv resolve]", "IPv4"),
        (("STRIH_LX_IP", "..."), "[strih-snv resolve]", "IPv4"),
    ] {
        let r = run_exec(&[env]);
        assert_eq!(r.code, 3, "{env:?}: err={}", r.err);
        assert!(
            r.err.contains(step) && r.err.contains(want),
            "{env:?}: `{step}` + `{want}`:\n{}",
            r.err
        );
        assert!(
            !r.calls.contains("ssh ") && !r.calls.contains("rsync "),
            "{env:?}: the box is never touched:\n{}",
            r.calls
        );
    }
}

/// Every requested box's bytes are resolved BEFORE the production strih is changed: a strih-snv +
/// Windows-box run whose pin carries no Windows zip (camera-box's own Windows build is retired,
/// issue 1505) fails without touching strih-snv (the Windows box is
/// resolume-snv: stream-snv runs the Linux stream role since issue 1462).
#[test]
fn strih_lx_is_not_changed_when_another_box_cannot_be_resolved_1317() {
    let r = run_exec_boxes("strih-snv,resolume-snv", &[("STUB_NO_WIN_ZIP", "1")]);
    assert_eq!(r.code, 3, "err={}", r.err);
    assert!(
        r.err.contains("the pin carries no Windows zip"),
        "named refusal:\n{}",
        r.err
    );
    assert!(
        !r.calls.contains("ssh ") && !r.calls.contains("rsync "),
        "strih-snv untouched:\n{}",
        r.calls
    );
}

/// A read-only GH token override replaces the operator's full-scope `gh auth token`, and a
/// reboot-pending note from setup-strih.sh is passed on, not swallowed by `VERIFIED`.
#[test]
fn strih_lx_token_override_and_reboot_note_1317() {
    let r = run_exec(&[
        ("STRIH_LX_GH_TOKEN", "ro-token-xyz"),
        (
            "STUB_REBOOT_LINE",
            "the shared OBS-box baseline takes effect at the NEXT boot -- reboot strih-snv",
        ),
    ]);
    assert_eq!(r.code, 0, "err={}", r.err);
    assert!(r.file("setup.stdin").contains("ghtoken:ro-token-xyz"));
    assert!(
        !r.calls.contains("gh auth token"),
        "the override is used, gh auth token is not called:\n{}",
        r.calls
    );
    assert!(
        r.out.contains("NOTE") && r.out.contains("reboot strih-snv"),
        "{}",
        r.out
    );
}

/// The pure verdicts the read-back uses.
#[test]
fn strih_lx_deploy_verdicts_are_pure_and_fail_closed_1317() {
    let run = |call: &str| {
        let o = Command::new("bash")
            .arg("-c")
            .arg(format!(
                "set -uo pipefail\n. \"$LIB\"\n{call}; echo \"rc=$?\""
            ))
            .env("LIB", lib())
            .output()
            .expect("bash");
        String::from_utf8_lossy(&o.stdout).into_owned()
    };
    let v = |args: &str| run(&format!("strih_lx_deploy_verdict {args}"));
    let ok = v(&format!("{SHA} {SHA} active {SHA} L L 1"));
    assert!(ok.contains("OK") && ok.contains("rc=0"), "{ok}");
    for args in [
        format!("{SHA} {OTHER} active {SHA} L L 1"),
        format!("{SHA} '' active {SHA} L L 1"),
        format!("{SHA} {SHA} activating {SHA} L L 1"),
        format!("{SHA} {SHA} active '' L L 1"),
        format!("{SHA} {SHA} active {OTHER} L L 1"),
        format!("{SHA} {SHA} active {SHA} L M 1"),
        format!("{SHA} {SHA} active {SHA} L '' 1"),
        format!("{SHA} {SHA} active {SHA} '' '' 1"),
        format!("{SHA} {SHA} active {SHA} L L 0"),
        "'' '' active '' L L 1".to_string(),
    ] {
        let o = v(&args);
        assert!(o.contains("FAIL") && o.contains("rc=1"), "{args}: {o}");
    }
    let s = |args: &str| run(&format!("strih_lx_stable_verdict {args}"));
    let ok = s("4242 0 4242 0");
    assert!(ok.contains("OK") && ok.contains("rc=0"), "{ok}");
    for args in ["4242 0 4243 1", "4242 0 4242 1", "0 0 0 0", "'' 0 '' 0"] {
        let o = s(args);
        assert!(o.contains("FAIL") && o.contains("rc=1"), "{args}: {o}");
    }
}

/// The stage dir is the retention allowlist shape (so the sweep can prune it later) and a non-hex
/// SHA is refused rather than turned into an unsweepable name.
#[test]
fn strih_lx_stage_dir_matches_the_retention_allowlist_1317() {
    let o = Command::new("bash")
        .arg("-c")
        .arg(format!(
            ". \"$LIB\"; strih_lx_stage_dir {SHA}; echo \"rc=$?\"; strih_lx_stage_dir 'x y'; echo \"rc=$?\""
        ))
        .env("LIB", lib())
        .output()
        .expect("bash");
    let out = String::from_utf8_lossy(&o.stdout);
    assert!(
        out.contains(&format!("/tmp/genlock-stage-{SHA}\nrc=0")),
        "{out}"
    );
    assert!(out.trim_end().ends_with("rc=2"), "{out}");
}

/// `obs-backup-retention.sh --local-sweep --stages-only` prunes the stale stage dirs and NEVER the
/// dated rollback backups (the deploy only needs the /tmp quota back).
#[test]
fn retention_stages_only_never_touches_dated_backups_1317() {
    let t = tempfile::tempdir().unwrap();
    let backups = t.path().join("backup");
    let stages = t.path().join("tmp");
    let dated = backups.join("2026-09-01T10-00-00-789");
    let old_stage = stages.join("genlock-stage-0a0a");
    let new_stage = stages.join("genlock-stage-0b0b");
    for d in [&dated, &old_stage, &new_stage] {
        fs::create_dir_all(d).unwrap();
    }
    // make the new stage strictly newer.
    let o = Command::new("touch")
        .args(["-d", "2020-01-01", old_stage.to_str().unwrap()])
        .output()
        .unwrap();
    assert!(o.status.success());
    let o = Command::new("bash")
        .arg(manifest_dir().join("scripts/obs-backup-retention.sh"))
        .args([
            "--local-sweep",
            "--stages-only",
            "--backup-root",
            backups.to_str().unwrap(),
            "--stage-parent",
            stages.to_str().unwrap(),
            "--keep-runs",
            "1",
            "--keep-days",
            "0",
            "--execute",
        ])
        .output()
        .unwrap();
    let out = String::from_utf8_lossy(&o.stdout);
    assert!(o.status.success(), "{out}");
    assert!(dated.exists(), "dated backups untouched:\n{out}");
    assert!(new_stage.exists(), "newest stage kept:\n{out}");
    assert!(!old_stage.exists(), "stale stage removed:\n{out}");
    assert!(out.contains("--stages-only"), "{out}");
}

/// The generated on-box runner: it takes the token from the `ghtoken:` line (also when a NOPASSWD
/// sudo left the password line unread), exports it with the bundle dir, runs setup-strih.sh
/// DETACHED and writes its rc.
///
/// Issue 1411: the detach is a SYSTEM transient unit (`systemd-run`), never `setsid nohup` -- a
/// setsid child stays in the ssh session scope under user-1000.slice, and the step-11 desktop purge
/// ends the last GUI session, so systemd stopped the whole user slice and killed setup-strih
/// mid-apt (new strih notebook, 11.10.2026). A system unit inherits no environment, so the token
/// and the CAM_PW / STRIH_NDI_PEER pass-through travel in a 0600 env file the child deletes, never
/// in systemd-run's argv. `id` and `systemd-run` are stubbed on PATH (root, run the command).
#[test]
fn strih_lx_setup_runner_reads_the_token_from_stdin_and_writes_the_rc_1317() {
    for stdin in ["pw\nghtoken:tok42\n", "ghtoken:tok42\n"] {
        let t = tempfile::tempdir().unwrap();
        let s = t.path().join("stage");
        let stub = t.path().join("stub");
        fs::create_dir_all(s.join("repo/scripts")).unwrap();
        fs::create_dir_all(s.join("bundle")).unwrap();
        fs::create_dir_all(&stub).unwrap();
        write_exec(&stub.join("id"), "#!/bin/bash\necho 0\n");
        write_exec(
            &stub.join("systemd-run"),
            "#!/bin/bash\nprintf '%s\\n' \"$@\" > \"$STUB_DIR/systemd-run.args\"\nwhile [ \"${1#--}\" != \"$1\" ]; do shift; done\nsetsid nohup env -i PATH=\"$PATH\" \"$@\" </dev/null >/dev/null 2>&1 &\n",
        );
        write_exec(
            &s.join("repo/scripts/setup-strih.sh"),
            "#!/bin/bash\necho \"B=$STRIH_LX_BUNDLE_SRC ARGS=$* IP=${STRIH_LX_IP:-unset} T=$GH_TOKEN PW=${CAM_PW:-unset} PEER=${STRIH_NDI_PEER:-unset}\"\nexit 6\n",
        );
        let gen = Command::new("bash")
            .arg("-c")
            .arg(". \"$LIB\"; strih_lx_setup_runner \"$S\" strih-snv")
            .env("LIB", lib())
            .env("S", &s)
            .output()
            .unwrap();
        assert!(gen.status.success());
        let runner = String::from_utf8_lossy(&gen.stdout).to_string();
        assert!(
            !runner.contains("setsid"),
            "the runner must detach through a system unit, not setsid:\n{runner}"
        );
        write_exec(&s.join("repo/run-setup.sh"), &runner);
        let path = format!("{}:{}", stub.display(), std::env::var("PATH").unwrap());
        let mut child = Command::new("bash")
            .arg(s.join("repo/run-setup.sh"))
            .env("PATH", &path)
            .env("STUB_DIR", &stub)
            .env("CAM_PW", "campw7")
            .env("STRIH_NDI_PEER", "10.77.9.65")
            .stdin(std::process::Stdio::piped())
            .stdout(std::process::Stdio::piped())
            .spawn()
            .unwrap();
        {
            use std::io::Write;
            child
                .stdin
                .take()
                .unwrap()
                .write_all(stdin.as_bytes())
                .unwrap();
        }
        let o = child.wait_with_output().unwrap();
        assert!(o.status.success(), "{stdin:?}");
        let rc = s.join("setup-strih.rc");
        let t0 = Instant::now();
        while !rc.exists() && t0.elapsed() < Duration::from_secs(20) {
            std::thread::sleep(Duration::from_millis(50));
        }
        std::thread::sleep(Duration::from_millis(100));
        assert_eq!(fs::read_to_string(&rc).unwrap().trim(), "6", "{stdin:?}");
        let log = fs::read_to_string(s.join("setup-strih.log")).unwrap();
        assert!(
            log.contains(&format!("B={}/bundle", s.display()))
                && log.contains("ARGS=--box strih-snv ")
                && log.contains("IP=unset")
                && log.contains("T=tok42")
                && log.contains("PW=campw7")
                && log.contains("PEER=10.77.9.65"),
            "{stdin:?}: {log}"
        );
        let args = fs::read_to_string(stub.join("systemd-run.args")).unwrap();
        assert!(
            args.lines().any(|l| l.starts_with("--unit="))
                && args.lines().any(|l| l == "--collect")
                && args.lines().any(|l| l == "--nice=10"),
            "a named, collected, nice transient unit:\n{args}"
        );
        assert!(
            !args.contains("tok42") && !args.contains("campw7"),
            "no secret in systemd-run's argv:\n{args}"
        );
        let leftovers: Vec<_> = fs::read_dir(&s)
            .unwrap()
            .filter_map(|e| e.ok())
            .map(|e| e.file_name().to_string_lossy().to_string())
            .filter(|n| n.starts_with('.'))
            .collect();
        assert!(leftovers.is_empty(), "the env file is gone: {leftovers:?}");
        // no token line at all -> refuse.
        let mut child = Command::new("bash")
            .arg(s.join("repo/run-setup.sh"))
            .env("PATH", &path)
            .env("STUB_DIR", &stub)
            .stdin(std::process::Stdio::piped())
            .stderr(std::process::Stdio::piped())
            .spawn()
            .unwrap();
        {
            use std::io::Write;
            child.stdin.take().unwrap().write_all(b"pw\n").unwrap();
        }
        let o = child.wait_with_output().unwrap();
        assert_eq!(o.status.code(), Some(2), "{stdin:?}");
    }
}

/// review round 2: a crash loop slower than one poll interval (the CEF trap fired every ~60 s) must
/// still be caught -- the MainPID/NRestarts must hold from the first good poll for a settle time,
/// not merely across two adjacent polls.
#[test]
fn strih_lx_readback_holds_stability_for_the_settle_time_1317() {
    let r = run_exec(&[
        ("STUB_LATE_CRASHLOOP", "1"),
        ("STRIH_LX_VERIFY_POLLS", "5"),
        ("STRIH_LX_VERIFY_POLL_SECS", "1"),
        ("STRIH_LX_VERIFY_SETTLE_SECS", "3"),
    ]);
    assert_eq!(
        r.code, 4,
        "two stable polls inside the settle time are not enough.\nerr={}",
        r.err
    );
    assert!(
        r.err.contains("[strih-snv verify]") && r.err.contains("MainPID"),
        "{}",
        r.err
    );
    // a stable OBS still verifies once the settle time has passed.
    let r = run_exec(&[
        ("STRIH_LX_VERIFY_POLLS", "6"),
        ("STRIH_LX_VERIFY_POLL_SECS", "1"),
        ("STRIH_LX_VERIFY_SETTLE_SECS", "2"),
    ]);
    assert_eq!(r.code, 0, "err={}", r.err);
}

/// review round 2: the Windows paste-programs are printed only AFTER strih-snv verified (an operator
/// must not paste stream while the strih apply can still fail), and strih-snv is logged the moment it
/// verified, so a later imag failure never hides the strih deploy that happened.
#[test]
fn windows_programs_follow_the_verified_strih_and_strih_is_logged_at_once_1317() {
    let r = run_exec_boxes("strih-snv,resolume-snv", &[]);
    assert_eq!(r.code, 0, "err={}\nout={}", r.err, r.out);
    let verified = r.out.find("VERIFIED").expect("strih-snv VERIFIED line");
    let program = r
        .out
        .find("$ErrorActionPreference = 'Stop'")
        .expect("the resolume-snv program");
    assert!(verified < program, "{}", r.out);
    let log = r.fleet_log();
    let strih_line = log
        .lines()
        .find(|l| l.contains("\tstrih-snv\t"))
        .unwrap_or_else(|| panic!("a strih-snv fleet-log line:\n{log}"));
    assert!(strih_line.contains(SHA), "{log}");
    assert!(
        log.lines().any(|l| l.contains("\tresolume-snv\t")),
        "the rest of the fleet is logged too:\n{log}"
    );

    // an incomplete imag artifact (the stub ships no distroav.so) fails in imag's PREPARATION, which
    // runs before the strih-snv apply -> the production strih is never touched, nothing is logged.
    let r = run_exec_boxes("strih-snv,imag", &[]);
    assert_eq!(r.code, 3, "err={}", r.err);
    assert!(
        !r.calls.contains("ssh ") && r.fleet_log().is_empty(),
        "imag preparation fails BEFORE strih-snv is applied:\n{}",
        r.calls
    );
}

/// review round 3: the reboot note greps setup-strih.sh's OWN pending-reboot warning, not every
/// "next boot" line the baseline prints earlier in the run (`-m 3` used to cut the real one off).
/// Runs the builder's real grep against a fixture log, and pins the coupling to setup-strih.sh's text.
#[test]
fn strih_lx_reboot_note_selects_only_the_pending_reboot_warning_1317() {
    let t = tempfile::tempdir().unwrap();
    let stage = t.path().join("genlock-stage-abc1");
    fs::create_dir_all(&stage).unwrap();
    let real = "  the shared OBS-box baseline takes effect at the NEXT boot -- reboot strih-pp, then run verify-strih.sh --box strih-pp (the run below only reports what is still pending)";
    let mut log = String::new();
    for i in 0..5 {
        log.push_str(&format!("  routine {i}: applies at next boot\n"));
    }
    log.push_str(real);
    log.push('\n');
    fs::write(stage.join("setup-strih.log"), log).unwrap();
    let o = Command::new("bash")
        .arg("-c")
        .arg(". \"$LIB\"; bash -c \"$(strih_lx_remote_setup_notes_cmd \"$S\")\"")
        .env("LIB", lib())
        .env("S", &stage)
        .output()
        .unwrap();
    let out = String::from_utf8_lossy(&o.stdout);
    assert_eq!(
        out.trim_end(),
        real,
        "only the pending-reboot warning:\n{out}"
    );
    let setup = fs::read_to_string(manifest_dir().join("scripts/setup-strih.sh")).unwrap();
    assert!(
        setup.contains(", then run verify-strih"),
        "the deploy's reboot-note key must stay in setup-strih.sh's warning"
    );
}

/// review round 3: a box that became unreachable after a failed launch fails fast (no 45-min rc
/// poll, no start), and a settle time the poll budget cannot outlast is refused up front.
#[test]
fn strih_lx_unreachable_after_launch_and_settle_budget_1317() {
    let r = run_exec(&[
        ("STUB_LAUNCH_RC", "255"),
        ("STUB_INSTALLER_AFTER", "unreachable"),
    ]);
    assert_eq!(r.code, 4, "err={}", r.err);
    assert!(
        r.err.contains("[strih-snv setup]") && r.err.contains("unreachable"),
        "{}",
        r.err
    );
    assert!(
        !r.calls.contains("setup-strih.rc") && !r.calls.contains("--user start"),
        "{}",
        r.calls
    );

    for (polls, secs, settle) in [("3", "10", "90"), ("10", "10", "95")] {
        let r = run_exec(&[
            ("STRIH_LX_VERIFY_POLLS", polls),
            ("STRIH_LX_VERIFY_POLL_SECS", secs),
            ("STRIH_LX_VERIFY_SETTLE_SECS", settle),
        ]);
        assert_eq!(r.code, 3, "{polls}x{secs} vs {settle}: err={}", r.err);
        assert!(!r.calls.contains("ssh "), "{}", r.calls);
    }
    let r = run_exec(&[
        ("STRIH_LX_VERIFY_POLLS", "3"),
        ("STRIH_LX_VERIFY_POLL_SECS", "10"),
        ("STRIH_LX_VERIFY_SETTLE_SECS", "90"),
    ]);
    assert_eq!(r.code, 3, "err={}", r.err);
    assert!(
        r.err.contains("[strih-snv resolve]") && r.err.contains("SETTLE"),
        "{}",
        r.err
    );
    assert!(!r.calls.contains("ssh "), "{}", r.calls);
}

/// review round 5: setup-strih.sh's own final gate (step 17) runs verify-strih.sh while the deploy
/// has OBS STOPPED, so with no reboot pending it always fails `OBS running` and exits 1 after every
/// install step succeeded. The arm accepts exactly that failure (the gate line is the log's last
/// FAIL), starts OBS, passes the fail-closed read-back, and then runs verify-strih.sh --box strih-snv
/// itself as the real acceptance gate -- a failure there is exit 4.
#[test]
fn strih_lx_runs_the_acceptance_gate_itself_after_obs_is_up_1317() {
    let r = run_exec(&[("STUB_SETUP_RC", "1"), ("STUB_GATE_ONLY", "1")]);
    assert_eq!(r.code, 0, "err={}\nout={}", r.err, r.out);
    let accept = r.at("repo/scripts/verify-strih.sh");
    assert!(
        r.at("--user start") < accept && r.at("GENLOCK_BUILD_SHA.txt") < accept,
        "the gate runs after OBS is up and read back:\n{}",
        r.calls
    );
    assert!(
        r.calls
            .lines()
            .nth(accept)
            .unwrap()
            .contains("--box strih-snv"),
        "{}",
        r.calls
    );
    assert!(
        r.file("accept.stdin").starts_with("newlevel\n"),
        "sudo reads the password from stdin"
    );
    assert!(r.fleet_log().contains("strih-snv"), "{}", r.fleet_log());
    assert!(r.at("rm -rf '/tmp/genlock-stage-") < accept, "{}", r.calls);

    let r = run_exec(&[
        ("STUB_SETUP_RC", "1"),
        ("STUB_GATE_ONLY", "1"),
        ("STUB_ACCEPT_RC", "1"),
    ]);
    // review round 6: an acceptance failure is NOT a failed install -- the new build is installed,
    // running and read back -- so it has its own exit code (5), names the failing items, and the
    // fleet log records strih-snv as installed with acceptance failures (never an empty log that
    // understates what runs).
    assert_eq!(r.code, 5, "err={}", r.err);
    assert!(
        r.err.contains("[strih-snv accept]") && r.err.contains("dantesync offset unstable"),
        "{}",
        r.err
    );
    assert!(r.out.contains("verify-strih output"), "{}", r.out);
    assert!(
        r.fleet_log().contains("strih-snv:accept-failed") && r.fleet_log().contains(SHA),
        "{}",
        r.fleet_log()
    );

    // setup rc 0 = the reboot-pending path (the gate only reported): no in-deploy acceptance run.
    let r = run_exec(&[]);
    assert_eq!(r.code, 0, "err={}", r.err);
    assert!(
        !r.calls.contains("repo/scripts/verify-strih.sh"),
        "{}",
        r.calls
    );

    // the gate text the arm keys on stays in setup-strih.sh.
    let setup = fs::read_to_string(manifest_dir().join("scripts/setup-strih.sh")).unwrap();
    assert!(setup.contains("verify-strih.sh acceptance gate did not pass"));
}

/// review round 5: a STRIH_LX_IP override that reaches ANOTHER box must not provision it as
/// strih-snv -- the preflight reads the box's hostname and refuses unless it is the fact file's.
#[test]
fn strih_lx_refuses_a_box_that_is_not_strih_lx_1317() {
    let r = run_exec(&[("STUB_HOSTNAME", "strih-pp")]);
    assert_eq!(r.code, 4, "err={}", r.err);
    assert!(
        r.err.contains("[strih-snv preflight]") && r.err.contains("strih-pp"),
        "{}",
        r.err
    );
    for c in ["--local-sweep", "rsync ", "strih-obs-stop.sh"] {
        assert!(!r.calls.contains(c), "`{c}` must not run:\n{}", r.calls);
    }
}

/// issue 1414: the box still running its pre-rename hostname IS this box -- the deploy goes on with
/// one warning, and setup-strih step 1 renames it from the fact file. Only a NAME the transition
/// alias maps to the fact hostname is accepted; any other name still refuses (above).
#[test]
fn strih_snv_deploys_a_box_that_still_runs_its_pre_rename_hostname_1414() {
    let r = run_exec(&[("STUB_HOSTNAME", "strih-lx")]); // the issue 1414 pre-rename name
    assert_eq!(r.code, 0, "err={}", r.err);
    assert!(
        r.err.contains("WARNING") && r.err.contains("strih-lx") && r.err.contains("1414"),
        "{}",
        r.err
    );
    for c in ["rsync ", "strih-obs-stop.sh", "run-setup.sh"] {
        assert!(r.calls.contains(c), "`{c}` must run:\n{}", r.calls);
    }
}

/// issue 1414 review round 2: only THIS box's pre-rename name is accepted -- another fleet name and
/// an upper-cased hostname still refuse, nothing changed.
#[test]
fn strih_snv_accepts_only_its_own_pre_rename_hostname_1414() {
    for other in ["stream", "STRIH-SNV", "resolume"] {
        let r = run_exec(&[("STUB_HOSTNAME", other)]);
        assert_eq!(r.code, 4, "{other}: err={}", r.err);
        assert!(
            r.err.contains("refusing to provision"),
            "{other}: {}",
            r.err
        );
        assert!(
            !r.calls.contains("rsync "),
            "{other}: rsync must not run:\n{}",
            r.calls
        );
    }
}

/// review round 5: the staged-tree check (the box fact file, its intercom routing file) is a pure
/// function with its own failure cases.
#[test]
fn strih_lx_tree_check_needs_the_fact_file_and_its_intercom_file_1317() {
    let check = |dir: &Path| {
        let o = Command::new("bash")
            .arg("-c")
            .arg(". \"$LIB\"; strih_lx_tree_check \"$D\" strih-snv; echo \"rc=$?\"")
            .env("LIB", lib())
            .env("D", dir)
            .output()
            .unwrap();
        (
            String::from_utf8_lossy(&o.stdout).into_owned(),
            String::from_utf8_lossy(&o.stderr).into_owned(),
        )
    };
    let t = tempfile::tempdir().unwrap();
    let d = t.path();
    for f in [
        "scripts/setup-strih.sh",
        "scripts/verify-strih.sh",
        "scripts/verify-strih.sh",
        "scripts/obs-backup-retention.sh",
        "systemd/strih-obs.service",
    ] {
        fs::create_dir_all(d.join(f).parent().unwrap()).unwrap();
        fs::write(d.join(f), "x").unwrap();
    }
    let (out, err) = check(d);
    assert!(
        out.contains("rc=1") && err.contains("strih-snv.env"),
        "{out}{err}"
    );
    fs::create_dir_all(d.join("scripts/strih-boxes")).unwrap();
    fs::write(
        d.join("scripts/strih-boxes/strih-snv.env"),
        "STRIH_HOSTNAME=strih-snv\n",
    )
    .unwrap();
    let (out, err) = check(d);
    assert!(
        out.contains("rc=1") && err.contains("STRIH_INTERCOM_CONFIG"),
        "{out}{err}"
    );
    fs::write(
        d.join("scripts/strih-boxes/strih-snv.env"),
        "STRIH_HOSTNAME=strih-snv\nSTRIH_INTERCOM_CONFIG=intercom.x.toml\n",
    )
    .unwrap();
    // issue 1404: setup-strih step 16e installs the program-audio sampler from these files, two of
    // them vendored headers outside scripts/, so the tree check refuses a tree without them.
    let (out, err) = check(d);
    assert!(
        out.contains("rc=1") && err.contains("issue 1404"),
        "a tree without the sampler files is refused:\n{out}{err}"
    );
    let listed = Command::new("bash")
        .arg("-c")
        .arg(". \"$LIB\"; printf '%s\\n' \"${STRIH_PROGRAM_AUDIO_FILES[@]}\"")
        .env("LIB", lib())
        .output()
        .unwrap();
    let files = String::from_utf8_lossy(&listed.stdout).into_owned();
    assert!(files.contains("vendor/av-sync-dock/src/"), "{files}");
    for f in files.lines() {
        fs::create_dir_all(d.join(f).parent().unwrap()).unwrap();
        fs::write(d.join(f), "x").unwrap();
    }
    // issue 1487: the routing file comes from the pinned release bundle in the tree.
    fs::write(
        d.join("scripts/intercom-release.pin"),
        "INTERCOM_RELEASE_TAG=v9.9.3\n",
    )
    .unwrap();
    let (out, err) = check(d);
    assert!(
        out.contains("rc=1") && err.contains("intercom.x.toml"),
        "{out}{err}"
    );
    fs::create_dir_all(d.join("intercom-release/v9.9.3")).unwrap();
    fs::write(d.join("intercom-release/v9.9.3/intercom.x.toml"), "x").unwrap();
    let (out, err) = check(d);
    assert!(
        out.contains("strih-snv\nrc=0"),
        "prints the fact hostname:\n{out}{err}"
    );
}

/// 30.12.2026: the script was started to see its plan, began the install, and copied files onto strih-snv
/// while another project's release test measured it. Without our own hold of the box nothing is touched.
#[test]
fn strih_lx_touches_no_box_without_our_own_lease_1754() {
    for (env, said) in [
        (("RIG_LEASE_RUN_ID", ""), "RIG_LEASE_RUN_ID"),
        (("STUB_LEASE_HOLDER", ""), "nobody holds it"),
        (
            ("STUB_LEASE_HOLDER", "test-run-2"),
            "someone/else#test-run-2",
        ),
    ] {
        let r = run_exec(&[env]);
        assert_eq!(r.code, 4, "{env:?}\nout={}\nerr={}", r.out, r.err);
        assert!(
            r.err.contains("lease") && r.err.contains(said),
            "{env:?}: the refusal says why:\n{}",
            r.err
        );
        for c in ["ssh ", "rsync "] {
            assert!(
                !r.calls.lines().any(|l| l.starts_with(c)),
                "{env:?}: `{c}` must not run:\n{}",
                r.calls
            );
        }
    }
}

/// The broadcast guard (issue 1317, `.claude/rules/rig-mutation-broadcast-guard.md`): the deploy
/// STOPS the production strih OBS, so while strih or stream is streaming/recording the preflight
/// must refuse with exit 4 -- through the ONE shared `stray_session_check_assert` rig-busy read,
/// dialled at the strih-snv IP + the obs-fleet stream host -- naming the step and WHAT is live,
/// before anything on the box changes.
#[test]
fn strih_lx_refuses_while_a_broadcast_is_live_1317() {
    for (mode, live) in [
        ("streaming", "stream streaming"),
        ("recording", "strih recording"),
        ("partial-busy", "stream streaming"),
    ] {
        let r = run_exec(&[("STUB_RIG_BUSY", mode)]);
        assert_eq!(
            r.code, 4,
            "{mode}: a live broadcast must refuse the deploy.\nout={}\nerr={}\ncalls={}",
            r.out, r.err, r.calls
        );
        assert!(
            r.calls.contains(&snv(
                "obs_phase2 rig-busy-check --strih-host @STRIH_SNV@ --stream-host @STREAM_SNV@"
            )),
            "{mode}: the shared rig-busy read at strih-snv + stream:\n{}",
            r.calls
        );
        let fail = r
            .err
            .lines()
            .find(|l| l.contains("ERROR: [strih-snv preflight]"))
            .unwrap_or_else(|| panic!("{mode}: no named preflight failure:\n{}", r.err));
        assert!(
            fail.contains(live) && fail.contains("nothing changed"),
            "{mode}: the failure names what is live ({live}):\n{fail}"
        );
        for c in [
            "--local-sweep",
            "touch '",
            "rsync ",
            "strih-obs-stop.sh",
            "run-setup.sh",
            "--user start",
        ] {
            assert!(
                !r.calls.contains(c),
                "{mode}: `{c}` must not run while live:\n{}",
                r.calls
            );
        }
        assert!(r.fleet_log().is_empty(), "{mode}: {}", r.fleet_log());
    }
    // a streaming box is named with its key-free ingest detail (the guard's stream-detail read).
    let r = run_exec(&[("STUB_RIG_BUSY", "streaming")]);
    let fail = r
        .err
        .lines()
        .find(|l| l.contains("ERROR: [strih-snv preflight]"))
        .unwrap_or_default();
    assert!(
        fail.contains("rtmp://a.rtmp.youtube.com/live2"),
        "names the live ingest:\n{}",
        r.err
    );
}

/// An idle rig proceeds exactly as before; the guard runs AFTER the identity + installer preflight
/// and immediately BEFORE the first mutation (the stage prep / sweep). An unreadable rig follows the
/// shared guard's fail-OPEN semantics (WARN + proceed) -- never a second, stricter definition here.
#[test]
fn strih_lx_idle_rig_passes_the_broadcast_guard_before_the_first_mutation_1317() {
    let stage = format!("/tmp/genlock-stage-{SHA}");
    for mode in ["idle", "unreachable"] {
        let r = run_exec(&[("STUB_RIG_BUSY", mode)]);
        assert_eq!(
            r.code, 0,
            "{mode}: must proceed.\nout={}\nerr={}\ncalls={}",
            r.out, r.err, r.calls
        );
        let pre = r.at("pgrep -x setup-strih.sh");
        let guard = r.at("obs_phase2 rig-busy-check");
        let prep = r.at(&format!("touch '{stage}'"));
        let rs_repo = r.at(&format!("{stage}/repo/"));
        let reguard = r.last("obs_phase2 rig-busy-check").unwrap();
        let stop = r.at("strih-obs-stop.sh");
        assert!(
            pre < guard && guard < prep && prep < stop,
            "{mode}: installer preflight < rig-busy guard < prep < stop:\n{}",
            r.calls
        );
        assert!(
            rs_repo < reguard && reguard < stop,
            "{mode}: the guard runs AGAIN after the stage, immediately before the stop:\n{}",
            r.calls
        );
        assert!(
            r.fleet_log().contains("strih-snv"),
            "{mode}: {}",
            r.fleet_log()
        );
    }
    let r = run_exec(&[("STUB_RIG_BUSY", "unreachable")]);
    assert!(
        r.err.contains("WARNING: could not read rig-busy state"),
        "the shared guard's fail-open is surfaced:\n{}",
        r.err
    );
}

/// The deploy stages ~2 GB BEFORE it stops OBS, so a broadcast can start AFTER the preflight guard
/// passed (the rig-mutation rule: one early check is not enough -- the same read runs immediately
/// before EACH mutation). The guard re-runs right before the stop: live then = exit 4 in step
/// `stop`, OBS NOT stopped, nothing installed or started.
#[test]
fn strih_lx_refuses_when_a_broadcast_starts_during_staging_1317() {
    let r = run_exec(&[("STUB_RIG_BUSY", "live-after-stage")]);
    assert_eq!(
        r.code, 4,
        "a broadcast that went live during staging must refuse the stop.\nout={}\nerr={}\ncalls={}",
        r.out, r.err, r.calls
    );
    assert_eq!(
        r.calls.matches("obs_phase2 rig-busy-check").count(),
        2,
        "preflight + pre-stop:\n{}",
        r.calls
    );
    let fail = r
        .err
        .lines()
        .find(|l| l.contains("ERROR: [strih-snv stop]"))
        .unwrap_or_else(|| panic!("no named stop-step refusal:\n{}", r.err));
    assert!(
        fail.contains("stream streaming") && fail.contains("OBS NOT stopped"),
        "names what went live and that OBS keeps running:\n{fail}"
    );
    assert!(r.calls.contains("rsync "), "staged first:\n{}", r.calls);
    for c in ["strih-obs-stop.sh", "run-setup.sh", "--user start"] {
        assert!(
            !r.calls.contains(c),
            "`{c}` must not run once live:\n{}",
            r.calls
        );
    }
    assert!(r.fleet_log().is_empty(), "{}", r.fleet_log());
}

/// 21.11.2026: staging the ~2 GB bundle over the venue network at full speed made strih-pp's four
/// JPEG XS camera inputs lose slices for the whole transfer (01:39-01:52, 0 before and after). The
/// stage rsync is bandwidth-capped, so a deploy never costs a live picture its datagrams.
#[test]
fn strih_lx_stage_rsync_is_bandwidth_capped() {
    let r = run_exec(&[]);
    assert_eq!(r.code, 0, "err={}", r.err);
    let rsyncs: Vec<&str> = r
        .calls
        .lines()
        .filter(|l| l.starts_with("sshpass ") && l.contains(" rsync "))
        .collect();
    assert!(!rsyncs.is_empty(), "{}", r.calls);
    for l in rsyncs {
        assert!(
            l.contains("--bwlimit=12500"),
            "an uncapped stage rsync: {l}"
        );
    }
}
