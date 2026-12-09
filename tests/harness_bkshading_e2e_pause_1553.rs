//! issue 1553 ("E2E relay pause/restore: gaps found in the PR 1562 reviews"): the E2E must never
//! leave a camera's shading relay stopped without saying so, and no cleanup ssh may hang.
//!
//! 1. restore: the old 8 s limit killed the remote 8 x 1 s `is-active` poll before it printed its
//!    WARNING, and `|| true` hid the 124/137, so a relay that did not come back was silent. Now the
//!    budget lets the poll finish, and a relay that is not confirmed back is a local WARNING naming
//!    the box plus a non-zero return the caller records.
//! 2. pause: a timed-out pause read as `was-active=0`, so cleanup left the relay stopped. A pause
//!    whose box gave no state line is now `unknown`, and restore treats `unknown` as "start it".
//! 3. every `timeout ... sshpass` in the E2E cleanup/painter calls and the parallel-restore lib
//!    carries `-k`, so an sshpass that loses the SIGTERM is killed instead of hanging cleanup.
//!
//! The pause tests use cam9: cam1 and the other REST-relay boxes take the issue-1452 always-on
//! branch, which never pauses. cam2 (gphoto2 relay) is the real box on the pause path.
//!
//! The fakes are executables on PATH (`timeout` execs a binary, never a shell function). The
//! evaluating fake `sshpass` runs the generated remote text in a real bash against a fake
//! `systemctl`, so the real poll loop and its real `sleep` run.

use std::fs;
use std::os::unix::fs::PermissionsExt;
use std::path::{Path, PathBuf};
use std::process::Command;
use std::time::Instant;

fn manifest_dir() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR"))
}

fn pause_lib() -> PathBuf {
    manifest_dir().join("scripts/lib/bkshading-e2e-pause.sh")
}

fn parallel_lib() -> PathBuf {
    manifest_dir().join("scripts/lib/cambox-parallel-restore.sh")
}

fn write_exe(path: &Path, body: &str) {
    fs::write(path, body).expect("write fake");
    fs::set_permissions(path, fs::Permissions::from_mode(0o755)).expect("chmod fake");
}

/// A fake bin dir. `sshpass` mode: "eval" runs the remote text (last argument) in bash with this
/// dir first on PATH; "hang" ignores SIGTERM and sleeps; "hang-term" sleeps but dies on SIGTERM.
struct Fakes {
    dir: tempfile::TempDir,
}

impl Fakes {
    fn new(sshpass_mode: &str) -> Self {
        let dir = tempfile::tempdir().expect("tempdir");
        let bin = dir.path();
        let sshpass = match sshpass_mode {
            "eval" => "#!/usr/bin/env bash\n\
                 set -uo pipefail\n\
                 : > \"$0.ran\"\n\
                 cmd=\"${@: -1}\"\n\
                 sleep \"${FAKE_CONNECT_S:-0}\"\n\
                 exec bash -c \"$cmd\"\n"
                .to_string(),
            "hang" => "#!/usr/bin/env bash\n\
                 trap '' TERM\n\
                 : > \"$0.ran\"\n\
                 exec sleep 12\n"
                .to_string(),
            "hang-term" => "#!/usr/bin/env bash\n\
                 : > \"$0.ran\"\n\
                 exec sleep 60\n"
                .to_string(),
            other => panic!("unknown mode {other}"),
        };
        write_exe(&bin.join("sshpass"), &sshpass);
        write_exe(
            &bin.join("systemctl"),
            "#!/usr/bin/env bash\n\
             st=\"$(cat \"$FAKE_STATE\" 2>/dev/null || echo inactive)\"\n\
             case \"$1\" in\n\
               is-active)\n\
                 [ \"${FAKE_NEVER_ACTIVE:-0}\" = 1 ] && st=inactive\n\
                 [ \"$2\" = --quiet ] || echo \"$st\"\n\
                 [ \"$st\" = active ] ;;\n\
               start) echo active > \"$FAKE_STATE\" ;;\n\
               stop) echo inactive > \"$FAKE_STATE\" ;;\n\
               *) exit 0 ;;\n\
             esac\n",
        );
        Fakes { dir }
    }

    fn bin(&self) -> &Path {
        self.dir.path()
    }

    fn state(&self) -> PathBuf {
        self.dir.path().join("unit-state")
    }

    fn ran(&self) -> bool {
        self.dir.path().join("sshpass.ran").exists()
    }
}

/// Run `body` after sourcing `lib`, with the fakes first on PATH. Returns (rc, stdout, stderr, s).
fn run(lib: &Path, fakes: &Fakes, body: &str, envs: &[(&str, &str)]) -> (i32, String, String, u64) {
    let harness = format!("set -uo pipefail\n. \"$LIB\"\n{body}");
    let path = format!(
        "{}:{}",
        fakes.bin().display(),
        std::env::var("PATH").unwrap_or_default()
    );
    let mut cmd = Command::new("bash");
    cmd.arg("-c")
        .arg(&harness)
        .env("LIB", lib)
        .env("PATH", path)
        .env("FAKE_STATE", fakes.state())
        .env(
            "BKSHADING_E2E_PAUSE_MARKER",
            fakes.dir.path().join("paused-marker"),
        )
        .current_dir(manifest_dir());
    for (k, v) in envs {
        cmd.env(k, v);
    }
    let t0 = Instant::now();
    let out = cmd.output().expect("run bash");
    (
        out.status.code().unwrap_or(-1),
        String::from_utf8_lossy(&out.stdout).into_owned(),
        String::from_utf8_lossy(&out.stderr).into_owned(),
        t0.elapsed().as_secs(),
    )
}

// ---------------------------------------------------------------------------------------------
// gap 1: restore
// ---------------------------------------------------------------------------------------------

/// The relay never comes back. The connect takes 1 s and the remote poll its full 8 x 1 s, so the
/// old 8 s limit killed the poll before its WARNING and returned 0.
#[test]
fn restore_that_never_comes_back_is_loud_and_non_zero_with_the_default_budget() {
    let f = Fakes::new("eval");
    fs::write(f.state(), "inactive\n").unwrap();
    let (_rc, out, err, secs) = run(
        &pause_lib(),
        &f,
        "bkshading_e2e_pause_restore cam1 192.0.2.1 pw 1; echo \"RC=$?\"",
        &[("FAKE_NEVER_ACTIVE", "1"), ("FAKE_CONNECT_S", "1")],
    );
    assert!(f.ran(), "the fake sshpass never ran: {out} {err}");
    assert!(
        err.contains("WARNING issue 808"),
        "the remote poll must get to print its WARNING (budget too short?): stderr={err}"
    );
    assert!(
        err.contains("cam1") && err.contains("issue 1553"),
        "a not-restored relay must get a local WARNING naming the box: stderr={err}"
    );
    assert!(
        out.contains("RC=1"),
        "a not-restored relay must return non-zero to the caller: stdout={out}"
    );
    assert!(secs < 30, "restore took {secs}s");
}

/// A hung ssh (killed by the limit, rc 124/137) must be reported too, never hidden by `|| true`.
#[test]
fn restore_whose_ssh_times_out_is_loud_and_non_zero() {
    let f = Fakes::new("hang-term");
    let (_rc, out, err, secs) = run(
        &pause_lib(),
        &f,
        "bkshading_e2e_pause_restore cam2 192.0.2.1 pw 1 2; echo \"RC=$?\"",
        &[],
    );
    assert!(f.ran(), "the fake sshpass never ran");
    assert!(
        err.contains("WARNING issue 1553") && err.contains("cam2"),
        "a timed-out restore must WARN with the box name: stderr={err}"
    );
    assert!(
        err.contains("124") || err.contains("137"),
        "the WARNING must carry the timeout exit code: stderr={err}"
    );
    assert!(out.contains("RC=1"), "stdout={out}");
    assert!(secs < 10, "restore took {secs}s");
}

/// The relay comes back: rc 0, the success line, no local WARNING.
#[test]
fn restore_that_comes_back_returns_0_quietly() {
    let f = Fakes::new("eval");
    fs::write(f.state(), "inactive\n").unwrap();
    let (_rc, out, err, _s) = run(
        &pause_lib(),
        &f,
        "bkshading_e2e_pause_restore cam1 192.0.2.1 pw 1; echo \"RC=$?\"",
        &[],
    );
    assert!(
        out.contains("bkshading-relay restore (cam1): active"),
        "{out}"
    );
    assert!(out.contains("RC=0"), "stdout={out} stderr={err}");
    assert!(!err.contains("WARNING"), "stderr={err}");
    assert_eq!(fs::read_to_string(f.state()).unwrap().trim(), "active");
}

// ---------------------------------------------------------------------------------------------
// gap 2: pause -> unknown
// ---------------------------------------------------------------------------------------------

#[test]
fn pause_that_times_out_reads_unknown_never_0() {
    let f = Fakes::new("hang-term");
    let (_rc, out, err, secs) = run(
        &pause_lib(),
        &f,
        "r=\"$(bkshading_e2e_pause_stop cam9 192.0.2.1 pw 2)\"; echo \"RESULT:$r\"",
        &[],
    );
    assert!(f.ran(), "the fake sshpass never ran");
    assert!(
        out.contains("RESULT:unknown"),
        "a timed-out pause must read unknown, never was-active=0: stdout={out}"
    );
    assert!(
        err.contains("WARNING issue 1553") && err.contains("cam9"),
        "an unknown pause must WARN with the box name: stderr={err}"
    );
    assert!(secs < 10, "pause took {secs}s");
}

#[test]
fn pause_on_a_box_that_answers_still_reads_its_real_state() {
    let f = Fakes::new("eval");
    fs::write(f.state(), "inactive\n").unwrap();
    let (_rc, out, err, _s) = run(
        &pause_lib(),
        &f,
        "r=\"$(bkshading_e2e_pause_stop cam9 192.0.2.1 pw)\"; echo \"RESULT:$r\"",
        &[],
    );
    assert!(out.contains("RESULT:0"), "stdout={out} stderr={err}");
    assert!(!err.contains("WARNING"), "stderr={err}");

    fs::write(f.state(), "active\n").unwrap();
    let (_rc, out, _err, _s) = run(
        &pause_lib(),
        &f,
        "r=\"$(bkshading_e2e_pause_stop cam9 192.0.2.1 pw)\"; echo \"RESULT:$r\"",
        &[],
    );
    assert!(out.contains("RESULT:1"), "stdout={out}");
    assert_eq!(fs::read_to_string(f.state()).unwrap().trim(), "inactive");
}

#[test]
fn restore_cmds_starts_the_relay_when_the_pause_state_is_unknown() {
    let f = Fakes::new("eval");
    let (_rc, out, _err, _s) = run(
        &pause_lib(),
        &f,
        "bkshading_e2e_pause_restore_cmds unknown cam1",
        &[],
    );
    assert!(
        out.contains("systemctl start bkshading-relay.service"),
        "unknown must restore (start) the relay: {out}"
    );
    assert!(
        out.contains("systemctl is-active bkshading-relay.service"),
        "{out}"
    );
}

/// The whole round trip: the pause times out (unknown, the unit may already be stopped), the
/// restore then starts the relay and confirms it.
#[test]
fn unknown_pause_round_trips_into_a_started_relay() {
    let f = Fakes::new("eval");
    fs::write(f.state(), "inactive\n").unwrap();
    let (_rc, out, err, _s) = run(
        &pause_lib(),
        &f,
        "bkshading_e2e_pause_restore cam1 192.0.2.1 pw unknown; echo \"RC=$?\"",
        &[],
    );
    assert!(out.contains("RC=0"), "stdout={out} stderr={err}");
    assert_eq!(fs::read_to_string(f.state()).unwrap().trim(), "active");
}

// ---------------------------------------------------------------------------------------------
// the callers in recording-e2e.sh record a not-restored relay
// ---------------------------------------------------------------------------------------------

#[test]
fn every_restore_call_in_recording_e2e_records_a_non_zero_status() {
    let s = fs::read_to_string(manifest_dir().join("scripts/recording-e2e.sh")).unwrap();
    let calls: Vec<&str> = s
        .lines()
        .filter(|l| l.trim_start().starts_with("bkshading_e2e_pause_restore "))
        .collect();
    assert_eq!(
        calls.len(),
        4,
        "temporary trap + cleanup, two boxes each: {calls:#?}"
    );
    for l in calls {
        assert!(
            l.contains("|| bkshading_e2e_pause_record_not_restored "),
            "the caller must record a non-zero restore: {l}"
        );
    }
}

#[test]
fn record_not_restored_emits_a_run_annotation_and_collects_the_boxes() {
    let f = Fakes::new("eval");
    let (rc, out, _err, _s) = run(
        &pause_lib(),
        &f,
        "set -e; bkshading_e2e_pause_record_not_restored cam1; \
         bkshading_e2e_pause_record_not_restored cam2; \
         echo \"LIST=[$BKSHADING_E2E_RELAY_NOT_RESTORED]\"",
        &[],
    );
    assert_eq!(rc, 0, "must never fail the caller: {out}");
    assert!(out.contains("::warning::"), "{out}");
    assert!(out.contains("LIST=[cam1 cam2]"), "{out}");
}

// ---------------------------------------------------------------------------------------------
// gap 3: `timeout -k` on every sshpass wrapper
// ---------------------------------------------------------------------------------------------

/// Each non-comment line that runs `timeout ... sshpass` must pass `-k`.
#[test]
fn every_timeout_sshpass_line_in_the_cleanup_scripts_carries_kill_after() {
    for rel in [
        "scripts/recording-e2e.sh",
        "scripts/lib/cambox-parallel-restore.sh",
        "scripts/lib/bkshading-e2e-pause.sh",
    ] {
        let s = fs::read_to_string(manifest_dir().join(rel)).unwrap();
        for (n, l) in s.lines().enumerate() {
            let t = l.trim_start();
            if t.starts_with('#') {
                continue;
            }
            let Some(tpos) = t.find("timeout ") else {
                continue;
            };
            let Some(spos) = t.find("sshpass") else {
                continue;
            };
            if spos < tpos {
                continue;
            }
            assert!(
                t[tpos..].starts_with("timeout -k "),
                "{rel}:{}: a timeout wrapping sshpass needs -k: {t}",
                n + 1
            );
        }
    }
}

/// The parallel-restore retry, against an sshpass that ignores SIGTERM, must return in bounded
/// time (without -k it waited the fake's full 12 s).
#[test]
fn parallel_restore_retry_returns_when_sshpass_ignores_sigterm() {
    let f = Fakes::new("hang");
    let (rc, out, err, secs) = run(
        &parallel_lib(),
        &f,
        "CAM_PW=fake\n\
         CAMBOX_PARALLEL_RETRY_DELAY=0\n\
         CAMBOX_PARALLEL_RETRY_TIMEOUT=1\n\
         CAMBOX_PARALLEL_FAILED_LABELS=(\"cam1 (source, 192.0.2.1)\")\n\
         CAMBOX_PARALLEL_FAILED_IPS=(192.0.2.1)\n\
         cambox_parallel_retry_failed\n\
         echo DONE",
        &[],
    );
    assert_eq!(rc, 0, "stderr={err}");
    assert!(f.ran(), "the fake sshpass never ran");
    assert!(out.contains("DONE"), "{out}");
    assert!(
        secs < 9,
        "the retry hung for {secs}s on an sshpass that ignores SIGTERM"
    );
}

/// The nohup case from the ticket: sshpass's child ignores HUP and TERM and keeps the `$(...)`
/// stdout open. The capture closes because the pause reads the ssh's stdout from a file
/// (`bkshading_e2e_pause_bounded_ssh`); the host's own `timeout` is used here, the uutils-style
/// one in `pause_capture_closes_when_timeout_kills_only_its_child` below.
#[test]
fn pause_capture_closes_when_a_child_ignores_hup_and_term() {
    let f = Fakes::new("eval");
    write_exe(
        &f.bin().join("sshpass"),
        "#!/usr/bin/env bash\n\
         : > \"$0.ran\"\n\
         ( trap '' HUP TERM; exec sleep 20 ) &\n\
         trap '' TERM\n\
         exec sleep 20\n",
    );
    let (_rc, out, _err, secs) = run(
        &pause_lib(),
        &f,
        "r=\"$(bkshading_e2e_pause_stop cam9 192.0.2.1 pw 1)\"; echo \"RESULT:$r\"",
        &[],
    );
    assert!(f.ran(), "the fake sshpass never ran");
    assert!(out.contains("RESULT:unknown"), "{out}");
    assert!(secs < 9, "the capture stayed open {secs}s");
}

/// A `timeout` that behaves like uutils coreutils 0.10 (Ubuntu 26.04, the GitHub `ubuntu-latest`
/// runner since late 2026): on `-k` it SIGKILLs the monitored child ONLY, never its process group.
/// GNU coreutils (dev1, Ubuntu 24.04) kills the whole group, which is why the HUP/TERM test above
/// passed on dev1 and held its capture 20 s on CI run 48328907350.
fn write_child_only_timeout(f: &Fakes) {
    write_exe(
        &f.bin().join("timeout"),
        "#!/usr/bin/env bash\n\
         k=0\n\
         if [ \"$1\" = -k ]; then k=\"$2\"; shift 2; fi\n\
         d=\"$1\"; shift\n\
         \"$@\" &\n\
         c=$!\n\
         ( sleep \"$d\"; kill -TERM \"$c\" 2>/dev/null; sleep \"$k\"; kill -KILL \"$c\" 2>/dev/null ) >/dev/null 2>&1 &\n\
         w=$!\n\
         wait \"$c\"; rc=$?\n\
         kill \"$w\" 2>/dev/null\n\
         exit \"$rc\"\n",
    );
}

/// The sshpass of the nohup case: a child that ignores HUP and TERM keeps the inherited stdout open
/// 20 s, and the sshpass itself ignores TERM.
fn write_nohup_child_sshpass(f: &Fakes) {
    write_exe(
        &f.bin().join("sshpass"),
        "#!/usr/bin/env bash\n\
         : > \"$0.ran\"\n\
         ( trap '' HUP TERM; exec sleep 20 ) &\n\
         trap '' TERM\n\
         exec sleep 20\n",
    );
}

/// issue 1553: the pause's capture must close when `timeout` returns, whatever `timeout` does with
/// the process group. A `$(...)` capture waits for EOF on its pipe, so a straggler that inherited
/// the pipe held it to the end of its own 20 s.
#[test]
fn pause_capture_closes_when_timeout_kills_only_its_child() {
    let f = Fakes::new("eval");
    write_nohup_child_sshpass(&f);
    write_child_only_timeout(&f);
    let (_rc, out, _err, secs) = run(
        &pause_lib(),
        &f,
        "r=\"$(bkshading_e2e_pause_stop cam9 192.0.2.1 pw 1)\"; echo \"RESULT:$r\"",
        &[],
    );
    assert!(f.ran(), "the fake sshpass never ran");
    assert!(out.contains("RESULT:unknown"), "{out}");
    assert!(secs < 9, "the pause capture stayed open {secs}s");
}

/// The restore captures stdout the same way (to read its success line), so the same straggler held
/// it too; the restore must still return non-zero and loud, in bounded time.
#[test]
fn restore_capture_closes_when_timeout_kills_only_its_child() {
    let f = Fakes::new("eval");
    write_nohup_child_sshpass(&f);
    write_child_only_timeout(&f);
    let (_rc, out, _err, secs) = run(
        &pause_lib(),
        &f,
        "r=\"$(bkshading_e2e_pause_restore cam9 192.0.2.1 pw 1 1 2>/dev/null)\" && echo RC:0 || echo RC:$?",
        &[],
    );
    assert!(f.ran(), "the fake sshpass never ran");
    assert!(out.contains("RC:1"), "{out}");
    assert!(secs < 9, "the restore capture stayed open {secs}s");
}
