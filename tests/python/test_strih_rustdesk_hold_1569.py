"""Issue 1569 (E2E 46799934329, 2.12.2026): RustDesk's hourly server restart stalls the strih OBS program.

RustDesk 1.4.9's service kills and restarts its `--server` (and with it the `--tray`) every 3600 s. This is
hard-coded in src/platform/linux.rs `should_start_server` ("a workaround for SpotUdp and x server get displays
failure"), and no option turns it off. Each restart stalls X, and the strih OBS graphics thread waits with it:
at 05:26:53 a loop took 112 ms (88 ms off CPU in the display stage) and the program lagged 2 frames, which is
the CAM4 window's copies=2 gaps=2. The same happened at 01:26:46 and at 06:26:53 (50 ms).

The same function skips the hourly restart while `ps aux` shows a line containing "<its exe> --cm" (an open
connection manager). Setup step 11b's housekeeping keeps such a line: a second rustdesk.service drop-in starts
a `sleep` named "/usr/share/rustdesk/rustdesk --cm-hold" in the unit's own cgroup, so it lives and dies with the unit.
RustDesk kills processes by pattern only for `--cm-no-ui` and `--server`, and finds its own processes by
their real exe, so the hold touches nothing else. Verify grades it as `(hk-rustdesk-hold)`.

The harness is test_strih_housekeeping_1425.py, imported as a module so its tests are not collected twice."""
import os
import pathlib
import re
import shlex
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_strih_housekeeping_1425 as hk  # noqa: E402

HOLD = "/usr/share/rustdesk/rustdesk --cm-hold"
INSTALL = 'strih_box_load strih-snv; strih_housekeeping_install "$1" "$2"'
GRADE = 'strih_box_load strih-snv; strih_housekeeping_grade_report "$1" "$2"'


def _hold_file(root):
    return pathlib.Path(root) / "etc" / "systemd" / "system" / "rustdesk.service.d" / "51-camera-box-rustdesk-hold.conf"


def _exec_start_post(text):
    lines = [ln for ln in text.splitlines() if ln.startswith("ExecStartPost=")]
    assert len(lines) == 1, text
    return lines[0][len("ExecStartPost="):]


def test_setup_writes_the_hold_and_restarts_a_running_rustdesk_once(tmp_path):
    root, home, bin_dir, env = hk._install_env(tmp_path)
    r = hk._run(INSTALL, hk.ME, str(home), env=env, path_prefix=bin_dir)
    assert r.returncode == 0, r.stderr + r.stdout
    text = _hold_file(root).read_text()
    assert text.splitlines()[0].startswith("# camera-box issue 1425"), text   # ours: header-checked on removal
    assert "[Service]" in text.splitlines()
    calls = (tmp_path / "systemctl.log").read_text().splitlines()
    # one reload and one restart for rustdesk.service, shared with its CPU drop-in (the restart starts the hold)
    assert calls.count("restart rustdesk.service") == 1, calls
    assert "issue 1569" in r.stdout and "hourly" in r.stdout, r.stdout


def test_the_hold_line_is_what_rustdesk_matches_and_nothing_it_kills():
    r = hk._run("strih_housekeeping_rustdesk_hold_text")
    assert r.returncode == 0, r.stderr
    cmd = _exec_start_post(r.stdout)
    assert cmd.startswith("-/bin/bash "), cmd   # '-': a failed hold never fails the RustDesk start
    argv = shlex.split(cmd[1:])
    m = re.search(r'exec -a "([^"]+)" ', argv[2])
    assert m, argv
    name = m.group(1)
    # get_cm(): a `ps aux` line containing format!("{} --cm", current_exe). current_exe is /proc/self/exe, the
    # RESOLVED binary: /usr/bin/rustdesk is the .deb's symlink to /usr/share/rustdesk/rustdesk (live strih-snv)
    assert "/usr/share/rustdesk/rustdesk --cm" in name
    # stop_subprocess() / stop_rustdesk_servers() kill `rustdesk +--cm-no-ui` and `rustdesk +--server`
    assert not re.search(r"rustdesk +--cm-no-ui", name) and not re.search(r"rustdesk +--server", name)
    assert "& disown" in argv[2] and "sleep infinity" in argv[2]


def test_the_hold_is_pinned_together_with_the_rustdesk_release_it_reads():
    # The hold relies on RustDesk 1.4.9's get_cm() + should_start_server (src/platform/linux.rs). A pin bump
    # must re-read both and then move this pin; until then the verify row would still print "held".
    r = hk._run("strih_rustdesk_version")
    assert r.returncode == 0 and r.stdout.strip() == "1.4.9", (
        "RustDesk pin moved: re-read get_cm() and should_start_server at the new tag before keeping the hold")


def test_the_hold_line_carries_no_systemd_specifier_or_variable():
    # systemd expands `$VAR` and `%x` in an ExecStartPost before bash sees it; shlex in these tests does not,
    # so a later `$!` or `%h` would pass here and break live. Keep the rendered line free of both.
    r = hk._run("strih_housekeeping_rustdesk_hold_text")
    cmd = _exec_start_post(r.stdout)
    assert "$" not in cmd and "%" not in cmd, cmd


def test_removing_the_hold_without_its_cpu_dropin_still_reloads(tmp_path):
    root, home, bin_dir, env = hk._install_env(tmp_path)
    assert hk._run(INSTALL, hk.ME, str(home), env=env, path_prefix=bin_dir).returncode == 0
    (_hold_file(root).parent / "50-camera-box-housekeeping.conf").unlink()
    env.update(hk._box_with(tmp_path, "none"))
    (tmp_path / "systemctl.log").write_text("")
    r = hk._run(INSTALL, hk.ME, str(home), env=env, path_prefix=bin_dir)
    assert r.returncode == 0, r.stderr
    assert not _hold_file(root).exists()
    assert "until rustdesk.service next restarts" in r.stdout
    calls = (tmp_path / "systemctl.log").read_text().splitlines()
    # one reload for rustdesk (the hold), one for the display watch, one for the four pins
    assert calls.count("daemon-reload") >= 2 and calls.index("daemon-reload") < calls.index("--user daemon-reload"), calls


def test_the_hold_resets_the_pid_file_rustdesk_never_writes():
    # rustdesk.service (the .deb's unit) sets PIDFile=/run/rustdesk.pid on a Type=simple service and RustDesk
    # never writes it. With an ExecStartPost, systemd then waits in start-post for that file until
    # TimeoutStartSec and kills the unit (live on strih-snv 2.12.2026 06:42:50-06:44:20: rustdesk.service
    # "start-post operation timed out", remote access down). Reproduced on a user unit of the same shape:
    # failed with the ExecStartPost alone, active with `PIDFile=` reset in the same drop-in.
    r = hk._run("strih_housekeeping_rustdesk_hold_text")
    lines = r.stdout.splitlines()
    assert "PIDFile=" in lines, r.stdout
    assert lines.index("[Service]") < lines.index("PIDFile=")


def test_rustdesk_cannot_fill_the_task_cpu():
    # issue 1680, strih-snv 25.12.2026: a RustDesk session filled CPU 0 (0.84 % idle). Two of our watches on
    # the same CPU stood inside the kernel with a lock, and the program made no picture for 185 s. The unit is
    # tied to one CPU, so its ceiling leaves the rest of that CPU to the others.
    r = hk._run("strih_housekeeping_rustdesk_hold_text")
    quota = [ln for ln in r.stdout.splitlines() if ln.startswith("CPUQuota=")]
    assert len(quota) == 1, r.stdout
    percent = int(re.fullmatch(r"CPUQuota=(\d+)%", quota[0]).group(1))
    assert 30 <= percent <= 60, "the other tasks of CPU 0 need about a quarter of it"


def test_verify_counts_only_a_process_whose_argv0_is_the_hold(tmp_path):
    # verify's own reader (a grep of every cmdline for the string) carries that string as an ARGUMENT, so a
    # whole-cmdline match passes on the reader itself with no hold running (the first deploy read its own
    # grep as the hold). Only argv[0] counts, which is what `exec -a` sets and what RustDesk's ps line starts with.
    home, path, env = hk._grade_env(tmp_path)
    proc = pathlib.Path(env["STRIH_HOUSEKEEPING_PROC"])
    (proc / "4999" / "cmdline").write_bytes(b"/bin/sleep\0infinity\0")
    (proc / "4998").mkdir()
    (proc / "4998" / "cmdline").write_bytes(b"grep\0-alF\0--\0/usr/share/rustdesk/rustdesk --cm\0/proc/1/cmdline\0")
    r = hk._run(GRADE, str(home), hk.ME, env=env, path_prefix=path)
    rows = _rows(r.stdout)
    assert len(rows) == 1 and rows[0].startswith("FAIL (hk-rustdesk-hold)"), rows


def test_the_hold_command_really_leaves_that_process_line(tmp_path):
    r = hk._run("strih_housekeeping_rustdesk_hold_text")
    argv = shlex.split(_exec_start_post(r.stdout)[1:])
    argv[2] = argv[2].replace("sleep infinity", "sleep 20")
    subprocess.run(argv, check=True, timeout=10)   # returns at once: the sleep is backgrounded and disowned
    found = []
    for _ in range(20):
        for c in pathlib.Path("/proc").glob("[0-9]*/cmdline"):
            try:
                b = c.read_bytes()
            except OSError:
                continue
            if b.startswith((HOLD + "\0").encode()):
                found.append(c.parent.name)
        if found:
            break
        time.sleep(0.05)
    try:
        assert found, "no process shows " + HOLD
        line = " ".join(pathlib.Path("/proc", found[0], "cmdline").read_bytes().decode().split("\0")).strip()
        assert "/usr/share/rustdesk/rustdesk --cm" in line, line
    finally:
        for pid in found:
            subprocess.run(["kill", pid], check=False)


def test_a_second_setup_run_leaves_the_hold_and_rustdesk_alone(tmp_path):
    root, home, bin_dir, env = hk._install_env(tmp_path)
    assert hk._run(INSTALL, hk.ME, str(home), env=env, path_prefix=bin_dir).returncode == 0
    (tmp_path / "systemctl.log").write_text("")
    r = hk._run(INSTALL, hk.ME, str(home), env=env, path_prefix=bin_dir)
    assert r.returncode == 0, r.stderr
    calls = (tmp_path / "systemctl.log").read_text().splitlines()
    assert not [c for c in calls if "rustdesk" in c], calls
    assert _hold_file(root).exists()


def test_a_drifted_hold_is_rewritten_and_rustdesk_restarted(tmp_path):
    root, home, bin_dir, env = hk._install_env(tmp_path)
    assert hk._run(INSTALL, hk.ME, str(home), env=env, path_prefix=bin_dir).returncode == 0
    f = _hold_file(root)
    f.write_text(f.read_text().replace("--cm-hold", "--cm-held"))
    (tmp_path / "systemctl.log").write_text("")
    r = hk._run(INSTALL, hk.ME, str(home), env=env, path_prefix=bin_dir)
    assert r.returncode == 0, r.stderr
    assert HOLD in f.read_text()
    assert (tmp_path / "systemctl.log").read_text().splitlines().count("restart rustdesk.service") == 1


def test_a_none_box_removes_the_hold_with_the_one_rustdesk_reload(tmp_path):
    root, home, bin_dir, env = hk._install_env(tmp_path)
    assert hk._run(INSTALL, hk.ME, str(home), env=env, path_prefix=bin_dir).returncode == 0
    env.update(hk._box_with(tmp_path, "none"))
    (tmp_path / "systemctl.log").write_text("")
    r = hk._run(INSTALL, hk.ME, str(home), env=env, path_prefix=bin_dir)
    assert r.returncode == 0, r.stderr
    assert not _hold_file(root).exists()
    assert "removed " + str(_hold_file(root)) in r.stdout


def test_a_foreign_file_at_the_hold_path_is_left_alone_on_removal(tmp_path):
    root, home, bin_dir, env = hk._install_env(tmp_path)
    assert hk._run(INSTALL, hk.ME, str(home), env=env, path_prefix=bin_dir).returncode == 0
    _hold_file(root).write_text("[Service]\nExecStartPost=/bin/true\n")
    env.update(hk._box_with(tmp_path, "none"))
    r = hk._run(INSTALL, hk.ME, str(home), env=env, path_prefix=bin_dir)
    assert r.returncode == 0, r.stderr
    assert _hold_file(root).exists() and "not ours" in r.stderr


def _rows(out):
    return [ln for ln in out.splitlines() if "(hk-rustdesk-hold)" in ln]


def test_verify_passes_the_hold_seen_by_the_rustdesk_exe(tmp_path):
    rows = _rows(hk._grade(tmp_path))
    assert len(rows) == 1 and rows[0].startswith("PASS (hk-rustdesk-hold)"), rows
    assert HOLD in rows[0]


def test_verify_fails_when_no_process_holds_the_restart(tmp_path):
    home, path, env = hk._grade_env(tmp_path)
    (pathlib.Path(env["STRIH_HOUSEKEEPING_PROC"]) / "4999" / "cmdline").write_bytes(b"/bin/sleep\0infinity\0")
    r = hk._run(GRADE, str(home), hk.ME, env=env, path_prefix=path)
    rows = _rows(r.stdout)
    assert len(rows) == 1 and rows[0].startswith("FAIL (hk-rustdesk-hold)"), rows
    assert "/usr/share/rustdesk/rustdesk --cm" in rows[0] and "every hour" in rows[0]


def test_verify_reads_the_exe_of_the_running_service_not_a_constant(tmp_path):
    home, path, env = hk._grade_env(tmp_path)
    exe = pathlib.Path(env["STRIH_HOUSEKEEPING_PROC"]) / "4000" / "exe"
    exe.unlink()
    exe.symlink_to("/opt/rustdesk/rustdesk")   # a different binary: the hold no longer matches get_cm()
    r = hk._run(GRADE, str(home), hk.ME, env=env, path_prefix=path)
    rows = _rows(r.stdout)
    assert len(rows) == 1 and rows[0].startswith("FAIL (hk-rustdesk-hold)"), rows
    assert "/opt/rustdesk/rustdesk --cm" in rows[0]


def test_verify_run_as_the_operator_reads_the_root_service_exe_through_sudo(tmp_path):
    # verify-strih also runs as the operator: /proc/<root pid>/exe is then unreadable (live on strih-snv
    # 06:49, "the exe ... is unreadable" with the hold running). The row falls back to `sudo -n readlink`,
    # the repo's read-else-sudo pattern; the stub stands in for root reading the link.
    home, path, env = hk._grade_env(tmp_path)
    (pathlib.Path(env["STRIH_HOUSEKEEPING_PROC"]) / "4000" / "exe").unlink()
    stub = tmp_path / "rootbin"
    stub.mkdir()
    hk._exe(stub / "sudo", '#!/bin/sh\n[ "$1" = -n ] && [ "$2" = readlink ] && { echo /usr/share/rustdesk/rustdesk; exit 0; }\nexit 1\n')
    r = hk._run(GRADE, str(home), hk.ME, env=env, path_prefix="%s:%s" % (stub, path))
    rows = _rows(r.stdout)
    assert len(rows) == 1 and rows[0].startswith("PASS (hk-rustdesk-hold)"), rows


def test_verify_fails_a_missing_or_drifted_hold_file(tmp_path):
    home, path, env = hk._grade_env(tmp_path)
    f = _hold_file(env["STRIH_HOUSEKEEPING_ROOT"])
    f.write_text(f.read_text() + "# edited\n")
    r = hk._run(GRADE, str(home), hk.ME, env=env, path_prefix=path)
    assert any(x.startswith("FAIL (hk-rustdesk-hold)") and "drifted" in x for x in _rows(r.stdout)), r.stdout
    f.unlink()
    r = hk._run(GRADE, str(home), hk.ME, env=env, path_prefix=path)
    assert any(x.startswith("FAIL (hk-rustdesk-hold)") and "missing" in x for x in _rows(r.stdout)), r.stdout


def test_verify_notes_rustdesk_down(tmp_path):
    rows = _rows(hk._grade(tmp_path, running=False))
    assert len(rows) == 1 and rows[0].startswith("NOTE (hk-rustdesk-hold) rustdesk.service is not running"), rows
