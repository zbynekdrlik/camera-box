"""Issue 1592 (owner 12.12.2026, after the Poprad concert): the EVENT check grades every camera's INPUT.

At 16:02 cam4 opened its capture as `1280x720 YUYV` @ 25 fps from the Teradek receiver (black first) and
ran on it until a rig restart at 16:14; cam1 and cam3 delivered an all-black input (`capture luma: p1=0
p99=0`) near the end of the program. Nothing flagged any of it before the operator saw it: the rig pin
conformance gate (rig-mode EVENT + the E2E [0/8]) graded only app pins and strih scenes.

Now the gate's ONE ssh per box also reads the box's own `127.0.0.1:8896/video.json` (`video=` line) and
every camera of the layout gets an `(input)` row: FAIL unless 1920x1080 at 59.94..60.06 fps, a fresh
5-s capture window and a picture that is not black. A camera outside the layout gets the same row as a
NOTE (the issue-1588 rule), an unreadable input inside the layout FAILs. No box is contacted here.
"""
import json
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from test_rig_pin_conformance_1588 import (  # noqa: E402 -- the issue-1588 fake rig, reused
    ALL_LIVE, CAM_IP, LIB, STREAM_IP, STRIH_IP, all_cam_scenes, box_read, clean_cam, plan, rig_reads, rpc_mod,
    run_gate)


def video(width=1920, height=1080, fps=60.0, p99=180, black=False, window_at="2026-12-12T17:00:00Z",
          read_at="2026-12-12T17:00:03Z", capture_fps=60.0, fmt=True, run_start=None):
    doc = {"schema": 1, "node": "cam4", "read_at": read_at, "capture_fps": capture_fps,
           "luma_p99": p99, "black": black, "capture_window_at": window_at,
           "capture_frames": 1000, "capture_lost": 0, "capture_dropped": 0, "capture_corrupted": 0}
    if run_start:
        doc["run_start"] = run_start
    if fmt:
        doc["capture_format"] = {"width": width, "height": height, "fps": fps}
    return json.dumps(doc)


def grade(raw, layout=1, name="cam4"):
    m = rpc_mod()
    return m.grade_input(plan(name, layout=layout), box_read(video=raw))


# ------------------------------------------------------------------------------------------------
# The pure input grade.

def test_a_healthy_1080p60_input_passes():
    assert grade(video()) == ["PASS (input) cam4 / capture: 1920x1080 @ 60 fps, picture luma p99=180"]
    rows = grade(video(fps=59.94))
    assert rows[0].startswith("PASS (input) cam4 / capture: 1920x1080 @ 59.94 fps"), rows


def test_the_12_12_cam4_teradek_720p25_fails_naming_what_it_reads():
    assert grade(video(width=1280, height=720, fps=25.0)) == [
        "FAIL (input) cam4 / capture: reads 1280x720 @ 25 fps, needs 1920x1080 @ 60"]


def test_a_rate_off_the_band_or_another_size_fails():
    for raw in (video(fps=59.93), video(fps=60.07), video(fps=50.0), video(width=3840, height=2160),
                video(fps=None)):
        rows = grade(raw)
        assert len(rows) == 1 and rows[0].startswith("FAIL (input) cam4 / capture: reads "), (raw, rows)


def test_the_12_12_black_input_fails():
    rows = grade(video(p99=0, black=True))
    assert rows == ["FAIL (input) cam4 / capture: the picture is black (luma p99=0)"]


def test_an_old_camera_box_without_the_format_fails_closed():
    rows = grade(video(fmt=False))
    assert rows == ["FAIL (input) cam4 / capture: camera-box serves no capture format "
                    "(a build before issue 1592) -- the input is unverified"]


def test_an_unreadable_input_fails_closed():
    for raw in ("unreadable", "no-curl", "", "{not json", json.dumps([1, 2])):
        rows = grade(raw)
        assert len(rows) == 1 and rows[0].startswith("FAIL (input) cam4 / capture: the input could not be read"), \
            (raw, rows)
    rows = rpc_mod().grade_input(plan("cam4"), box_read().replace("video=", "videx="))
    assert rows[0].startswith("FAIL (input) cam4 / capture: the input could not be read"), rows


def test_no_window_yet_or_a_stale_window_fails():
    rows = grade(video(p99=None, black=None, window_at=None, capture_fps=None))
    assert rows == ["FAIL (input) cam4 / capture: no 5-s capture window yet -- the picture is unverified"]
    rows = grade(video(window_at="2026-12-12T16:58:00Z", read_at="2026-12-12T17:00:03Z"))
    assert rows == ["FAIL (input) cam4 / capture: the newest 5-s capture window is 123 s old (over 30 s) "
                    "-- the capture stopped delivering"]
    # a window a few seconds old is the normal case
    assert grade(video(window_at="2026-12-12T16:59:50Z"))[0].startswith("PASS (input)")


def test_a_camera_outside_the_layout_is_a_note_never_a_fail():
    rows = grade(video(width=1280, height=720, fps=25.0), layout=0)
    assert rows == ["NOTE (input) cam4 / capture: reads 1280x720 @ 25 fps, needs 1920x1080 @ 60 "
                    "-- outside the layout: not graded"]
    assert grade(video(), layout=0)[0].startswith("PASS (input)")


def test_only_an_answering_camera_gets_an_input_row():
    m = rpc_mod()
    assert m.grade_input(plan("cam4"), None) == [], "an unanswering box is the box row's (FAIL in the layout)"
    assert m.grade_input(plan("cam4"), box_read().replace("END\n", "")) == []
    strih = plan("strih-snv", role="strih")
    assert m.grade_input(strih, box_read(video=video(p99=0, black=True))) == [], "only cameras have an input"


def test_the_box_grade_carries_the_input_row(tmp_path):
    m = rpc_mod()
    (tmp_path / "10-cam4.plan").write_text("name\tcam4\nrole\tcambox\ndial\t10.0.0.4\nlayout\t1\n"
                                           "expect\tcamera-box\t1.8.30\n")
    (tmp_path / "10-cam4.read").write_text(box_read(camera_box="1.8.30", video=video(width=1280, height=720,
                                                                                      fps=25.0)))
    (tmp_path / "11-cam5.plan").write_text("name\tcam5\nrole\tcambox\ndial\t10.0.0.5\nlayout\t1\n"
                                           "expect\tcamera-box\t1.8.30\n")
    rows, ok = m.grade_dir(str(tmp_path))
    assert not ok
    assert "PASS (pin) cam4 / camera-box: reads 1.8.30, pin 1.8.30" in rows
    assert "FAIL (input) cam4 / capture: reads 1280x720 @ 25 fps, needs 1920x1080 @ 60" in rows
    assert not [r for r in rows if r.startswith(("PASS (input) cam5", "FAIL (input) cam5", "NOTE (input) cam5"))], \
        "cam5 did not answer: its box row says so, no input row"


def test_the_phone_line_names_an_input_failure_plainly():
    m = rpc_mod()
    rows = ["FAIL (input) cam4 / capture: reads 1280x720 @ 25 fps, needs 1920x1080 @ 60",
            "FAIL (input) cam1 / capture: the picture is black (luma p99=0)",
            "FAIL (input) cam3 / capture: the input could not be read (unreadable)"]
    line = m.phone_line(rows)
    assert line.startswith("⚠️ Vstup kamery NIE JE v poriadku"), line
    for part in ("cam4: vstup 1280x720 @ 25 fps, treba 1920x1080 @ 60", "cam1: čierny obraz na vstupe",
                 "cam3: vstup sa nedá overiť"):
        assert part in line, line
    mixed = m.phone_line(rows[:1] + ["FAIL (pin) cam2 / camera-box: reads 1.8.25, pin 1.8.30"])
    assert mixed.startswith("⚠️ Rig NIE JE pripravený na event"), mixed
    assert "cam2 camera-box má 1.8.25, pin 1.8.30" in mixed and "cam4: vstup 1280x720" in mixed


# ------------------------------------------------------------------------------------------------
# The bash gate end to end on the issue-1588 fake rig.

def test_a_layout_camera_on_the_12_12_teradek_720p25_fails_the_gate(tmp_path):
    bad = video(width=1280, height=720, fps=25.0)
    reads = rig_reads(**{CAM_IP["cam3"]: clean_cam("cam3", video=bad)})
    r, dialed = run_gate(tmp_path, reads, all_cam_scenes(), ALL_LIVE, layout="separate", measured="cam2 cam3 cam5")
    out = r.stdout
    assert "RC=1" in out, (out, r.stderr)
    assert "FAIL (input) cam3 / capture: reads 1280x720 @ 25 fps, needs 1920x1080 @ 60" in out, out
    assert "PASS (input) cam2 / capture: 1920x1080 @ 60 fps, picture luma p99=180" in out, out
    assert "[pin] FAIL" in out
    # the input rides the ONE read per box: no box is dialed twice
    reads_dialed = [d for d in dialed if not d.endswith("jxs")]
    assert len(reads_dialed) == len(set(reads_dialed)), dialed


def test_a_black_camera_outside_the_layout_is_noted_and_the_rig_passes(tmp_path):
    black = video(p99=0, black=True)
    reads = rig_reads(**{CAM_IP["cam1"]: clean_cam("cam1", video=black)})
    r, _ = run_gate(tmp_path, reads, all_cam_scenes(), ALL_LIVE, layout="separate", measured="cam2 cam3 cam5")
    out = r.stdout
    assert "RC=0" in out, (out, r.stderr)
    assert ("NOTE (input) cam1 / capture: the picture is black (luma p99=0) -- outside the layout: not graded"
            in out), out
    assert "every layout camera's input" in out, out


def test_the_event_check_puts_the_input_failure_on_top_of_the_phone_message(tmp_path):
    msg = tmp_path / "discord.txt"
    msg.write_text("✅ EVENT kontrakt potvrdený\n")
    tail = f""". "{LIB.parent / 'event-mode-discord-confirm.sh'}"
EVENT_ASSERT_PASS=0
EVENT_ASSERT_DISCORD_MSG_PATH="{msg}"
STRIH_IP={STRIH_IP}; STREAM_IP={STREAM_IP}; CAM_PW=pw
rig_pin_conformance_event_check "{LIB.parent.parent}"
echo "EVENT_ASSERT_PASS=$EVENT_ASSERT_PASS"
"""
    reads = rig_reads(**{CAM_IP["cam5"]: clean_cam("cam5", video=video(p99=0, black=True))})
    r, _ = run_gate(tmp_path, reads, all_cam_scenes(), ALL_LIVE, layout="separate", measured="cam2 cam3 cam5",
                    tail=tail)
    assert "EVENT_ASSERT_PASS=1" in r.stdout, (r.stdout, r.stderr)
    first = msg.read_text().splitlines()[0]
    assert first.startswith("⚠️ Vstup kamery NIE JE v poriadku") and "cam5: čierny obraz na vstupe" in first, first


# ------------------------------------------------------------------------------------------------
# The on-box read: the box's own counter page, one compact line, bounded, never a second login.

def _read_cmd():
    r = subprocess.run(["bash", "-c", '. "$1"; rig_pin_read_cmd', "x", str(LIB)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    return r.stdout


def _run(cmd, fbin):
    return subprocess.run(["bash", "-c", cmd], capture_output=True, text=True, timeout=60,
                          env={"PATH": f"{fbin}:/usr/bin:/bin"})


def test_the_read_carries_the_counter_page_as_one_line(tmp_path):
    cmd = _read_cmd()
    assert "http://127.0.0.1:8896/video.json" in cmd and "--max-time 3" in cmd, cmd
    assert cmd.rstrip().endswith("echo END;"), cmd
    fbin = tmp_path / "bin"
    fbin.mkdir()
    pretty = json.dumps(json.loads(video()), indent=2)
    (tmp_path / "page.json").write_text(pretty + "\r\n")
    (fbin / "curl").write_text("#!/bin/sh\n"
                               f"case \"$*\" in *127.0.0.1:8896/video.json*) cat '{tmp_path / 'page.json'}' ;; "
                               "*) exit 7 ;; esac\n")
    (fbin / "curl").chmod(0o755)
    run = _run(cmd, fbin)
    lines = [ln for ln in run.stdout.splitlines() if ln.startswith("video=")]
    assert len(lines) == 1, run.stdout
    assert json.loads(lines[0][len("video="):]) == json.loads(video()), lines[0]
    assert run.stdout.rstrip().endswith("END"), run.stdout
    assert rpc_mod().parse_read(run.stdout)["video"] == lines[0][len("video="):]


def test_a_dead_page_or_no_curl_reads_as_such_never_empty(tmp_path):
    cmd = _read_cmd()
    fbin = tmp_path / "bin"
    fbin.mkdir()
    (fbin / "curl").write_text("#!/bin/sh\nexit 7\n")
    (fbin / "curl").chmod(0o755)
    assert "video=unreadable" in _run(cmd, fbin).stdout.splitlines()
    tools = tmp_path / "tools"
    tools.mkdir()
    for tool in ("timeout", "tail", "head", "findmnt", "sed", "tr"):
        real = next((Path(d) / tool for d in ("/usr/bin", "/bin") if (Path(d) / tool).exists()), None)
        if real:
            (tools / tool).symlink_to(real)
    bare = subprocess.run(["/bin/bash", "-c", cmd], capture_output=True, text=True, timeout=60,
                          env={"PATH": str(tools)})
    assert "video=no-curl" in bare.stdout.splitlines(), bare.stdout


# ------------------------------------------------------------------------------------------------
# The lane review (issue 1592): the band edges, the measured window rate, a page without a read time,
# a camera taken out of measurement, and a camera-box that is just starting.

def test_the_band_and_age_edges():
    assert grade(video(fps=60.06))[0].startswith("PASS (input)")
    assert grade(video(fps=59.94))[0].startswith("PASS (input)")
    assert grade(video(window_at="2026-12-12T16:59:33Z"))[0].startswith("PASS (input)"), "30 s old is fresh"
    assert grade(video(window_at="2026-12-12T16:59:32Z"))[0].startswith("FAIL (input) cam4 / capture: the newest")


def test_a_capture_far_off_60_in_its_window_fails_on_a_correct_format():
    assert grade(video(capture_fps=30.0)) == [
        "FAIL (input) cam4 / capture: captures 30 fps in its newest window (a working input delivers 55..65)"]
    assert grade(video(capture_fps=61.5))[0].startswith("PASS (input)"), "an over-rate grabber still works"
    assert grade(video(capture_fps=None))[0].startswith("FAIL (input) cam4 / capture: captures ? fps")


def test_a_page_without_a_read_time_fails_closed():
    rows = grade(video(read_at=None))
    assert rows == ["FAIL (input) cam4 / capture: the page carries no readable read_at -- the window's age "
                    "is unverified"]


def test_a_camera_out_of_measurement_is_a_note(tmp_path):
    m = rpc_mod()
    (tmp_path / "10-cam3.plan").write_text("name\tcam3\nrole\tcambox\ndial\t10.0.0.3\nlayout\t1\n"
                                           "excluded\tCAMERA_MEASURE_EXCLUDE\nexpect\tcamera-box\t1.8.30\n")
    (tmp_path / "10-cam3.read").write_text(box_read(camera_box="1.8.30", video=video(p99=0, black=True)))
    rows, ok = m.grade_dir(str(tmp_path))
    assert ok, rows
    assert ("NOTE (input) cam3 / capture: the picture is black (luma p99=0) -- excluded from measurement "
            "(CAMERA_MEASURE_EXCLUDE, issue 1547): not graded") in rows, rows


def test_a_lent_camera_fails_neither_its_pins_nor_its_scene(tmp_path):
    # vstack issue 130 (22.12.2026): cam3 is lent, answers ssh, runs an older program or none, sends no picture.
    m = rpc_mod()
    (tmp_path / "10-cam3.plan").write_text("name\tcam3\nrole\tcambox\ndial\t10.0.0.3\nlayout\t1\n"
                                           "excluded\tCAMERA_MEASURE_EXCLUDE\nexpect\tcamera-box\t1.9.26\n")
    (tmp_path / "10-cam3.read").write_text(box_read(camera_box="1.9.25", video=video(p99=0, black=True)))
    rows, ok = m.grade_dir(str(tmp_path))
    assert ok, rows
    pin = [r for r in rows if "cam3 / camera-box" in r]
    assert len(pin) == 1 and pin[0].startswith("NOTE (pin) ") and "1.9.25" in pin[0], rows
    assert "excluded from measurement" in pin[0], rows
    assert "cam3" in m.away_cameras(str(tmp_path))
    # not excluded: the same read fails, and its scene is graded
    plan = tmp_path / "10-cam3.plan"
    plan.write_text(plan.read_text().replace("excluded\tCAMERA_MEASURE_EXCLUDE\n", ""))
    rows, ok = m.grade_dir(str(tmp_path))
    assert not ok and m.away_cameras(str(tmp_path)) == {}, rows


def test_only_an_input_that_may_be_settling_is_healable(tmp_path):
    # Release E2E 49234799519 (14.12.2026): the painter parity align swapped cam2's painter at 09:18:39, the
    # monitor the cameras film went black for the swap, and the gate read cam2/cam3/cam5 black (p99=19) at
    # 09:18:46; a minute later all three read p99=255. A black picture is re-read like a starting
    # camera-box; one that stays black through every read still FAILs.
    m = rpc_mod()
    starting = ["FAIL (input) cam3 / capture: no 5-s capture window yet -- the picture is unverified",
                "FAIL (input) cam5 / capture: the input could not be read (unreadable: :8896/video.json gave nothing)",
                "PASS (pin) cam3 / camera-box: reads 1.8.30, pin 1.8.30"]
    assert m.boxes_healable(starting)
    assert m.boxes_healable(starting + ["FAIL (input) cam2 / capture: the picture is black (luma p99=19)"])
    assert not m.boxes_healable(starting + ["FAIL (input) cam2 / capture: reads 1280x720 @ 25 fps, needs 1920x1080 @ 60"])
    assert not m.boxes_healable(starting + ["FAIL (pin) cam2 / camera-box: reads 1.8.25, pin 1.8.30"])
    assert not m.boxes_healable(["FAIL (input) cam5 / capture: the input could not be read (no-curl: x)"])
    assert not m.boxes_healable(starting[2:]), "nothing failed: nothing to heal"
    (tmp_path / "10-cam3.plan").write_text("name\tcam3\nrole\tcambox\ndial\t10.0.0.3\nlayout\t1\n"
                                           "expect\tcamera-box\t1.8.30\n")
    (tmp_path / "10-cam3.read").write_text(box_read(camera_box="1.8.30", video=video(p99=None, black=None,
                                                                                      window_at=None)))
    assert m.main(["boxes", "--dir", str(tmp_path)]) == m.EXIT_HEALABLE
    (tmp_path / "10-cam3.read").write_text(box_read(camera_box="1.8.30", video=video(p99=0, black=True)))
    assert m.main(["boxes", "--dir", str(tmp_path)]) == m.EXIT_HEALABLE
    (tmp_path / "10-cam3.read").write_text(box_read(camera_box="1.8.30", video=video(width=1280, height=720,
                                                                                      fps=25.0)))
    assert m.main(["boxes", "--dir", str(tmp_path)]) == 1, "a wrong format never heals"


def test_a_camera_box_that_is_starting_is_re_read_and_passes(tmp_path):
    starting = clean_cam("cam3", video=video(p99=None, black=None, window_at=None))
    reads = rig_reads(**{CAM_IP["cam3"]: [starting, clean_cam("cam3")]})
    r, dialed = run_gate(tmp_path, reads, all_cam_scenes(), ALL_LIVE, layout="separate", measured="cam2 cam3 cam5")
    out = r.stdout
    assert "RC=0" in out, (out, r.stderr)
    assert "[pin] a camera input is not settled yet (read 1 of 3)" in out, out
    assert "PASS (input) cam3 / capture: 1920x1080 @ 60 fps" in out and "FAIL (input)" not in out, out
    assert dialed.count(CAM_IP["cam3"]) == 2, dialed


def test_a_picture_black_during_a_painter_swap_is_re_read_and_passes(tmp_path):
    # the 14.12.2026 release E2E: all three layout cameras black for one read, then the painted monitor
    black = video(p99=19, black=True)
    reads = rig_reads(**{CAM_IP[c]: [clean_cam(c, video=black), clean_cam(c)] for c in ("cam2", "cam3", "cam5")})
    r, dialed = run_gate(tmp_path, reads, all_cam_scenes(), ALL_LIVE, layout="separate", measured="cam2 cam3 cam5")
    out = r.stdout
    assert "RC=0" in out, (out, r.stderr)
    assert "[pin] a camera input is not settled yet (read 1 of 3)" in out, out
    assert "FAIL (input)" not in out and "PASS (input) cam2 / capture: 1920x1080 @ 60 fps" in out, out
    assert dialed.count(CAM_IP["cam2"]) == 2, dialed


def test_a_picture_that_stays_black_fails_after_the_re_reads(tmp_path):
    reads = rig_reads(**{CAM_IP["cam3"]: [clean_cam("cam3", video=video(p99=19, black=True))]})
    r, dialed = run_gate(tmp_path, reads, all_cam_scenes(), ALL_LIVE, layout="separate", measured="cam2 cam3 cam5")
    out = r.stdout
    assert "RC=1" in out, (out, r.stderr)
    assert "FAIL (input) cam3 / capture: the picture is black (luma p99=19)" in out, out
    assert dialed.count(CAM_IP["cam3"]) == 3, dialed


def test_a_camera_box_that_never_folds_a_window_fails_after_the_re_reads(tmp_path):
    starting = clean_cam("cam3", video=video(p99=None, black=None, window_at=None))
    reads = rig_reads(**{CAM_IP["cam3"]: [starting]})
    r, dialed = run_gate(tmp_path, reads, all_cam_scenes(), ALL_LIVE, layout="separate", measured="cam2 cam3 cam5")
    out = r.stdout
    assert "RC=1" in out, (out, r.stderr)
    assert "FAIL (input) cam3 / capture: no 5-s capture window yet -- the picture is unverified" in out, out
    assert dialed.count(CAM_IP["cam3"]) == 3, dialed


def test_the_e2e_measure_exclusion_makes_a_black_camera_a_note(tmp_path):
    reads = rig_reads(**{CAM_IP["cam3"]: clean_cam("cam3", video=video(p99=0, black=True))})
    r, _ = run_gate(tmp_path, reads, all_cam_scenes(), ALL_LIVE, layout="separate", measured="cam2 cam3 cam5",
                    extra_env={"CAMERA_MEASURE_EXCLUDE": "cam3"})
    assert "RC=0" in r.stdout, (r.stdout, r.stderr)
    assert "NOTE (input) cam3 / capture: the picture is black (luma p99=0) -- excluded from measurement" in r.stdout


def test_the_first_window_after_a_start_heals_and_a_settled_one_is_final():
    # the first 5-s window also holds the capture start-up, so it may read under 55 fps on a healthy camera
    m = rpc_mod()
    first = grade(video(capture_fps=54.0, run_start="2026-12-12T16:59:56Z"))  # read 7 s after the start
    assert first[0].startswith("FAIL (input) cam4 / capture: no 5-s capture window yet"), first
    assert m.boxes_healable(first), first
    dark = grade(video(p99=0, black=True, run_start="2026-12-12T16:59:56Z"))
    assert m.boxes_healable(dark), "a black first window (the receiver still syncing) is re-read too"
    settled = grade(video(capture_fps=54.0, run_start="2026-12-12T16:59:40Z"))  # 23 s after the start
    assert settled == ["FAIL (input) cam4 / capture: captures 54 fps in its newest window "
                       "(a working input delivers 55..65)"]
    assert not m.boxes_healable(settled)
    bad_format = grade(video(width=1280, height=720, fps=25.0, run_start="2026-12-12T16:59:56Z"))
    assert not m.boxes_healable(bad_format), "the format is known at the open: never healable"


def test_the_phone_line_names_a_wrong_rate_as_a_rate():
    line = rpc_mod().phone_line(["FAIL (input) cam4 / capture: captures 30 fps in its newest window "
                                 "(a working input delivers 55..65)"])
    assert "cam4: vstup má 30 snímok/s, treba 60" in line, line


def test_the_phone_line_says_a_stalled_input_sends_no_frames():
    line = rpc_mod().phone_line(["FAIL (input) cam4 / capture: the newest 5-s capture window is 123 s old "
                                 "(over 30 s) -- the capture stopped delivering"])
    assert "cam4: vstup neposiela snímky" in line, line
