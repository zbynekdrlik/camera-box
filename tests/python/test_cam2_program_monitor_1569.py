"""Issue 1569 (owner 2.12.2026): in EVENT the free painter box cam2 is the PROGRAM MONITOR.

strih-pp fed the program to an HDMI output and stays off. cam2 is on no strih camera list, so it sends nothing to
strih-obs; in EVENT its camera-box shows the strih program NDI output (`STRIH-SNV (2ME PGM)`) on its HDMI. EVENT
writes `camera-box.service.d/zz-event-program-display.conf` in the same verified rw window that removes the
direct-feed drop-ins; TEST removes it before its camera-box restart, so the painter owns the HDMI again (the
painter and a camera-box display must never race the framebuffer). The emitted text RUNS on the issue-1407 fake
read-only-root box (the harness of test_rig_test_feed_persist_1482.py, imported as a module).
"""
import os
import shlex
import shutil
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_rig_test_feed_persist_1482 as feed  # noqa: E402

KEY = "RIG_EVENT_PROGRAM_DISPLAY_DROPIN"


def _event_then(tmp_path, fn, fd="direct"):
    box, p = feed._box(tmp_path), feed._paths(tmp_path)
    r = feed._run(box, tmp_path, "rig_test_feed_painter_dropin_clear_cmds", feed=fd)
    assert r.returncode == 0, r.stdout + r.stderr
    assert open(p[KEY]).read() == feed.PROGRAM_WANT
    before = len(feed.log(box))
    r = feed._run(box, tmp_path, fn, feed=fd)
    return box, p, r, before


def test_test_mode_removes_the_program_monitor_before_the_painter_takes_the_hdmi(tmp_path):
    box, p, r, before = _event_then(tmp_path, "rig_test_feed_intercom_dropin_cmds")
    assert r.returncode == 0, r.stdout + r.stderr
    assert not os.path.exists(p[KEY])
    # the removal rides the TEST window that writes the intercom-off drop-in: one rw/ro pair
    assert [m.split(" root=")[0] for m in feed._mounts(feed.log(box)[before:])] == \
        ["mount -o remount,rw /", "mount -o remount,ro /"]
    assert feed.root(box) == "ro"


def test_the_optical_feed_removes_the_program_monitor_too(tmp_path):
    box, p, r, before = _event_then(tmp_path, "rig_test_feed_intercom_dropin_cmds", fd="optical")
    assert r.returncode == 0, r.stdout + r.stderr
    assert not os.path.exists(p[KEY])


def test_the_event_line_runs_camera_box_with_the_program_as_one_argument():
    r = feed._emit("rig_event_program_display_text", {})
    lines = r.splitlines() if isinstance(r, str) else r.stdout.splitlines()
    assert "UnsetEnvironment=CAMERA_BOX_NO_DISPLAY" in lines
    starts = [ln for ln in lines if ln.startswith("ExecStart=")]
    assert starts[0] == "ExecStart=", starts   # the reset, then the one command
    assert shlex.split(starts[1][len("ExecStart="):]) == ["/usr/local/bin/camera-box", "--display", "STRIH-SNV (2ME PGM)"]
    # systemd expands $VAR and %x before the command runs
    assert "$" not in starts[1] and "%" not in starts[1]


def test_a_source_systemd_or_the_quotes_would_mangle_is_refused():
    # (an EMPTY override takes the default name: `${RIG_EVENT_PROGRAM_SOURCE:-...}`)
    for bad in ('STRIH-SNV "PGM"', "STRIH-$HOST (2ME PGM)", "STRIH-SNV (100%)", "STRIH\\SNV"):
        r = subprocess.run(["bash", "-c", '. "$1"; rig_event_program_display_text', "h", str(feed.FEED)],
                           capture_output=True, text=True, timeout=30, env={"PATH": os.environ["PATH"],
                                                                           "RIG_EVENT_PROGRAM_SOURCE": bad})
        assert r.returncode == 2 and "plain NDI name" in r.stderr and r.stdout == "", (bad, r.stdout, r.stderr)


def test_systemd_accepts_the_event_drop_in(tmp_path):
    sa = shutil.which("systemd-analyze")
    assert sa, "systemd-analyze is needed to prove systemd parses the drop-in"
    d = tmp_path / "units"
    (d / "cbx-1569.service.d").mkdir(parents=True)
    (d / "cbx-1569.service").write_text("[Unit]\nDescription=t\n[Service]\nType=simple\nExecStart=/bin/true\n"
                                        "Environment=CAMERA_BOX_NO_DISPLAY=1\n")
    r = subprocess.run(["bash", "-c", '. "$1"; rig_event_program_display_text', "h", str(feed.FEED)],
                       capture_output=True, text=True, timeout=30,
                       env={"PATH": os.environ["PATH"], "RIG_EVENT_CAMERA_BOX_BIN": "/bin/true"})
    assert r.returncode == 0, r.stderr
    (d / "cbx-1569.service.d" / "zz-event-program-display.conf").write_text(r.stdout)
    v = subprocess.run([sa, "verify", "--man=no", "--recursive-errors=no", str(d / "cbx-1569.service")],
                       capture_output=True, text=True, timeout=60, env=dict(os.environ, SYSTEMD_UNIT_PATH=f"{d}:"))
    assert v.returncode == 0, v.stdout + v.stderr
    assert "Unknown" not in v.stderr and "Invalid" not in v.stderr, v.stderr
