"""issue 1566 -- the cambox intercom switch program, RUN on a fake camera (cambox_intercom_fakes_1566.py).

The generated program is piped to `bash -s` as on a real camera. The fake logs CONFLICT when two programs
want the card or UDP 6980 at once, and START of anything on a writable root plants a writer (issue 1407).
"""
import json
import os
import re
import subprocess
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from cambox_intercom_fakes_1566 import SWITCH, Box, UNIT_TEXT  # noqa: E402

CAM, SVC = "camera-box.service", "intercom-cambox.service"
OWNER = {"in-program": ("cam",) * 3, "service": ("svc",) * 3, "off": ("-",) * 3}
DROPIN = "etc/systemd/system/camera-box.service.d/intercom-mode.conf"


def _never_two_owners(box):
    text = "\n".join(box.log())
    assert "CONFLICT" not in text, text
    assert "RELOADED-IN-WINDOW" not in text, text
    assert not [c for c in box.calls() if c.split()[1] in ("start", "restart", "stop", "daemon-reload", "reset-failed")
                and c.endswith("root=rw")], text
    for banned in ("reboot", "usbreset", "unbind", "authorized", "chrt"):
        assert banned not in text


def _at(calls, text):
    hits = [i for i, c in enumerate(calls) if text in c]
    assert hits, f"no {text!r} in:\n" + "\n".join(calls)
    return hits[0]


def _done(box, r, mode):
    out = r.stdout + r.stderr
    assert r.returncode == 0, out
    assert f"OK intercom mode {mode}" in r.stdout
    assert box.owners() == OWNER[mode], out
    assert box.root() == "ro"
    _never_two_owners(box)


def _rolled_back(box, r, before, mode):
    """The run failed, and the saved mode is back: files, enabled state, owners, read-only root."""
    out = r.stdout + r.stderr
    assert r.returncode == 3, out
    assert "ROLLED BACK" in r.stderr and "FAILED" in r.stderr and "READBACK" not in r.stdout, out
    assert "NOW (CAM7): card HID" in r.stderr, out
    assert box.files() == before, out
    assert box.machine()["svc"]["enabled"] is (mode == "service")
    assert box.owners() == OWNER[mode], out
    assert box.root() == "ro"
    _never_two_owners(box)


def _refused(box, r, before, mode, why):
    out = r.stdout + r.stderr
    assert r.returncode == 1, out
    assert "nothing was changed" in r.stderr and why in r.stderr, out
    assert "READBACK" not in r.stdout
    assert box.files() == before and box.owners() == OWNER[mode], out
    assert box.calls() == [] and "mount -o remount,rw /" not in "\n".join(box.log())
    assert box.root() == "ro"


# --- every direction ----------------------------------------------------------------------------------

@pytest.mark.parametrize("start", ["in-program", "off", "service"])
@pytest.mark.parametrize("to", ["in-program", "off", "service"])
def test_every_switch_ends_with_the_declared_owner(tmp_path, start, to):
    box = Box(tmp_path, start)
    pid = box.machine()["cam"]["pid"]
    r = box.switch(to)
    _done(box, r, to)
    m = box.machine()
    assert m["svc"]["enabled"] is (to == "service")
    assert (DROPIN in box.files()) is (to != "in-program")
    assert (m["loaded"].get("CAMERA_BOX_INTERCOM") == "off") is (to != "in-program")
    # camera-box (the picture) restarts only when its own value changes
    assert (m["cam"]["pid"] != pid) is ((start == "in-program") != (to == "in-program"))
    assert sum("remount,rw" in ln for ln in box.calls("mount")) <= 1, "one rw window"


def test_a_camera_already_on_in_program_is_only_read(tmp_path):
    box = Box(tmp_path)
    before = box.files()
    _done(box, box.switch("in-program"), "in-program")
    assert box.calls() == [] and box.calls("mount") == [] and box.files() == before
    assert not (box.fs / "usr/local/lib").exists(), "no saved copy without a change"


def test_the_order_to_service(tmp_path):
    box = Box(tmp_path)
    _done(box, box.switch("service"), "service")
    c = box.log()
    save, drop = _at(c, "previous.new"), _at(c, f"{DROPIN}.new ")
    order = [_at(c, "mount -o remount,rw /"), save, drop, _at(c, "systemctl enable --no-reload"),
             _at(c, "mount -o remount,ro /"), _at(c, "systemctl daemon-reload"), _at(c, f"systemctl restart {CAM}"),
             _at(c, f"systemctl start {SVC}")]
    assert order == sorted(order), "\n".join(c)
    f = box.files()
    assert f["usr/local/bin/intercom-cambox"].startswith("#!/bin/sh")
    assert f["etc/systemd/system/intercom-cambox.service"] == UNIT_TEXT
    assert f["etc/intercom-cambox/config.toml"] == "ok = true\n"


def test_the_order_back_to_in_program(tmp_path):
    box = Box(tmp_path, "service")
    _done(box, box.switch("in-program"), "in-program")
    c = box.log()
    removed = next(i for i, ln in enumerate(c) if ln.startswith("rm -f") and f"{DROPIN} " in ln)
    order = [_at(c, f"systemctl stop {SVC}"), _at(c, "mount -o remount,rw /"), _at(c, "systemctl disable --no-reload"),
             removed, _at(c, "mount -o remount,ro /"), _at(c, "systemctl daemon-reload"), _at(c, f"systemctl restart {CAM}")]
    assert order == sorted(order), "the service is disabled before the drop-in goes:\n" + "\n".join(c)
    assert "usr/local/bin/intercom-cambox" in box.files(), "the release stays on the box, disabled"


def test_the_saved_copy_holds_the_previous_files_mode_and_state(tmp_path):
    box = Box(tmp_path, "service")
    _done(box, box.switch("service"), "service")
    saved = box.fs / "usr/local/lib/intercom-cambox/previous"
    assert (saved / "bin").read_text() == "old program\n"
    assert (saved / "conf").read_text() == "old config\n"
    assert "ExecStart=/usr/local/bin/intercom-cambox old" in (saved / "unit").read_text()
    assert (saved / "state").read_text() == "mode=service\nenabled=1\n"
    assert not (saved.parent / "previous.new").exists() and not (saved.parent / "previous.old").exists()
    (tmp_path / "fresh").mkdir()
    fresh = Box(tmp_path / "fresh")
    _done(fresh, fresh.switch("service"), "service")
    saved = fresh.fs / "usr/local/lib/intercom-cambox/previous"
    assert sorted(p.name for p in saved.iterdir()) == ["bin.absent", "cond.absent", "conf.absent", "drop.absent",
                                                       "state", "unit.absent"]
    assert (saved / "state").read_text() == "mode=in-program\nenabled=0\n"


# --- refused before anything changes -------------------------------------------------------------------

@pytest.mark.parametrize("knobs, why", [
    (["status-gone-p"], "is unreadable"),
    (["status-odd-c"], "unknown format"),
    (["status-noowner-c"], "names no owner_pid"),
    (["owner-exits"], "the process of task"),
    (["ss-fails"], "ss failed"),
    (["ss-noheader"], "ss printed no header"),
    (["ss-noproc"], "names no process"),
    (["svc-unread"], "the state of intercom-cambox.service is unreadable"),
    (["svc-no-mainpid"], "the state of intercom-cambox.service is unreadable"),
    (["cam-unread"], "the state of camera-box is unreadable"),
    (["enabled-unread"], "enabled is unreadable"),
])
@pytest.mark.parametrize("to", ["service", "in-program"])
def test_an_unreadable_fact_is_never_free(tmp_path, knobs, why, to):
    box = Box(tmp_path)
    before = box.files()
    _refused(box, box.switch(to, knobs), before, "in-program", why)


def test_the_wrong_box_is_refused(tmp_path):
    box = Box(tmp_path, name="CAM5")
    before = box.files()
    _refused(box, box.switch("off"), before, "in-program", "calls itself 'CAM5'")


@pytest.mark.parametrize("name", ["intercom-cambox", "intercom-cambox.service", "config.toml"])
def test_a_wrong_or_missing_staged_file_is_refused(tmp_path, name):
    box = Box(tmp_path)
    before = box.files()
    program = box.program("service")
    (box.stage / name).write_text((box.stage / name).read_text() + "# changed\n")
    _refused(box, box.run(program), before, "in-program", "does not have its declared sha256")
    (box.stage / name).unlink()
    _refused(box, box.run(program), before, "in-program", "does not have its declared sha256")


@pytest.mark.parametrize("name, text, why", [
    ("config.toml", "bad = 1\n", "--check-config refused the config: config says bad"),
    ("intercom-cambox.service", "[Service]\nExecStart=/opt/other\n", "does not run exactly /usr/local/bin/intercom-cambox --config /etc/intercom-cambox/config.toml"),
    ("intercom-cambox.service", UNIT_TEXT + "ExecStart=/opt/other\n", "more than one ExecStart"),
    ("intercom-cambox.service", "[Service]\n", "does not run exactly /usr/local/bin/intercom-cambox --config /etc/intercom-cambox/config.toml"),
    ("intercom-cambox.service", UNIT_TEXT + "CPUSchedulingPolicy=fifo\n", "real-time priority"),
    ("intercom-cambox.service", UNIT_TEXT + "CPUSchedulingPolicy= RR\n", "real-time priority"),
    ("intercom-cambox.service", UNIT_TEXT + "CPUSchedulingPriority=50\n", "real-time priority"),
    ("intercom-cambox.service", UNIT_TEXT + "LimitRTPRIO=99\n", "real-time priority"),
    ("intercom-cambox.service", UNIT_TEXT + "AmbientCapabilities=CAP_NET_RAW CAP_SYS_NICE\n", "real-time priority"),
    ("intercom-cambox.service", UNIT_TEXT + "CapabilityBoundingSet=cap_sys_nice\nAmbientCapabilities=~\n",
     "real-time priority"),
    ("intercom-cambox", "#!/bin/sh\nexit 78\n", "--check-config refused the config"),
])
def test_a_bad_staged_file_is_refused(tmp_path, name, text, why):
    box = Box(tmp_path)
    before = box.files()
    (box.stage / name).write_text(text)
    _refused(box, box.switch("service"), before, "in-program", why)


def test_a_staged_program_that_cannot_run_is_refused(tmp_path):
    box = Box(tmp_path)
    before = box.files()
    (box.stage / "intercom-cambox").chmod(0o644)
    _refused(box, box.switch("service"), before, "in-program", "not executable")


def test_a_taken_status_port_is_refused_but_the_services_own_is_fine(tmp_path):
    box = Box(tmp_path)
    before = box.files()
    box.sim("m['tcp'] = spawn('other', {'A': '1'})")
    _refused(box, box.switch("service"), before, "in-program", "the status port 8793 is taken: other[")
    (tmp_path / "b").mkdir()
    own = Box(tmp_path / "b", "service")
    own.sim("m['tcp'] = m['svc']['pid']")
    _done(own, own.switch("service"), "service")


@pytest.mark.parametrize("what, code", [
    ("card", "m['c'] = spawn('other', {'A': '1'})"),
    ("port", "m['port'] = spawn('other', {'A': '1'})"),
])
@pytest.mark.parametrize("to", ["service", "in-program"])
def test_another_holder_of_the_card_or_the_port_is_refused_by_name(tmp_path, what, code, to):
    box = Box(tmp_path, "off")
    before = box.files()
    box.sim(code)
    r = box.switch(to)
    assert r.returncode == 1 and "something else holds" in r.stderr and "other[" in r.stderr, r.stderr
    assert box.files() == before and box.calls() == [] and box.calls("mount") == []


def test_an_owner_is_matched_by_its_process_never_by_its_name(tmp_path):
    # another process that calls itself camera-box is still another process
    box = Box(tmp_path, "off")
    box.sim("take(spawn('camera-box', {'A': '1'}))")
    r = box.switch("service")
    assert r.returncode == 1 and "something else holds" in r.stderr, r.stderr


def test_a_stopped_camera_box_is_never_touched(tmp_path):
    box = Box(tmp_path, "off")
    box.sim("kill(m['cam']['pid']); m['cam'].update(active='inactive', sub='dead', pid=0)")
    before = box.files()
    r = box.switch("in-program")
    assert r.returncode == 1 and "not running" in r.stderr, r.stderr
    assert box.files() == before and box.calls() == []


def test_a_writable_root_is_refused(tmp_path):
    box = Box(tmp_path)
    (box.state / "root").write_text("rw\n")
    r = box.switch("off")
    assert r.returncode == 1 and "does not read read-only" in r.stderr
    assert box.calls() == [] and DROPIN not in box.files()


def test_the_rigs_direct_feed_and_a_hand_made_drop_in_are_refused(tmp_path):
    rig = Box(tmp_path, rig=True)
    r = rig.switch("off")
    assert r.returncode == 1 and "run rig-mode.sh event first" in r.stderr and rig.calls() == []
    (tmp_path / "b").mkdir()
    hand = Box(tmp_path / "b")
    hand.put("run/systemd/system/camera-box.service.d/hand.conf", '[Service]\nEnvironment="A=1" "CAMERA_BOX_INTERCOM=on"\n')
    r = hand.switch("off")
    assert r.returncode == 1 and "another drop-in sets CAMERA_BOX_INTERCOM: /run/systemd" in r.stderr and hand.calls() == []


# --- a failure at each step rolls back -------------------------------------------------------------------

FS_FAILS = [
    ("in-program", "service", {"FAKE_TOOL_FAIL": "mkdir previous.new"}, False),
    ("service", "in-program", {"FAKE_TOOL_FAIL": "cp previous.new"}, True),
    ("service", "in-program", {"FAKE_TOOL_FAIL": "rm intercom-mode.conf"}, True),
    ("in-program", "off", {"FAKE_TOOL_FAIL": "mv intercom-mode.conf"}, True),
    ("in-program", "service", {"FAKE_TOOL_FAIL": "mv camera-box-rig-direct.conf"}, True),
    ("in-program", "service", {"FAKE_TOOL_FAIL": "cp stage/intercom-cambox"}, True),
    ("in-program", "service", {"FAKE_TOOL_FAIL": "mv bin/intercom-cambox.new"}, True),
    ("in-program", "service", {"FAKE_TOOL_FAIL": "mv system/intercom-cambox.service.new"}, True),
    ("in-program", "service", {"FAKE_TOOL_FAIL": "mv config.toml.new"}, True),
]


@pytest.mark.parametrize("start, to, fake, changed", FS_FAILS)
def test_a_failed_file_step_goes_back_and_closes_the_root(tmp_path, start, to, fake, changed):
    box = Box(tmp_path, start)
    before = box.files()
    r = box.switch(to, FAKE_TOOL_ONCE="1", **fake)
    if changed:
        _rolled_back(box, r, before, start)
    else:
        assert r.returncode == 1 and "nothing was changed" in r.stderr, r.stderr
        assert box.files() == before and box.owners() == OWNER[start] and box.root() == "ro"
        _never_two_owners(box)


@pytest.mark.parametrize("start, to, knobs, why", [
    ("in-program", "service", ["enable-fails"], "could not enable"),
    ("service", "in-program", ["disable-fails"], "could not disable"),
    ("in-program", "service", ["reload-fails-once"], "daemon-reload failed"),
    ("in-program", "service", ["cam-dies-once"], "camera-box did not restart"),
    ("service", "in-program", ["cam-dies-once"], "camera-box did not restart"),
    ("service", "in-program", ["cam-no-intercom"], "is not the only owner of the card"),
    ("in-program", "service", ["svc-start-fails"], "intercom-cambox.service did not start"),
    ("in-program", "service", ["svc-exits"], "the service is not proven"),
    ("in-program", "service", ["svc-one-way"], "is not the only owner of the card, both ways"),
])
def test_a_failed_systemd_step_goes_back(tmp_path, start, to, knobs, why):
    box = Box(tmp_path, start)
    before = box.files()
    r = box.switch(to, knobs)
    assert why in r.stderr, r.stderr
    _rolled_back(box, r, before, start)


def test_a_failed_save_leaves_no_partial_copy(tmp_path):
    box = Box(tmp_path, "off")  # a file to copy (an in-program camera saves only markers)
    before = box.files()
    r = box.switch("in-program", FAKE_TOOL_FAIL="cp previous.new")
    assert r.returncode == 1 and "nothing was changed" in r.stderr, r.stderr
    assert box.files() == before and box.root() == "ro"
    saved = box.fs / "usr/local/lib/intercom-cambox"
    assert not (saved / "previous.new").exists() and not (saved / "previous").exists(), "no partial copy is left"


def test_a_failed_save_that_cannot_be_cleaned_up_says_so(tmp_path):
    box = Box(tmp_path, "off")
    r = box.switch("in-program", FAKE_TOOL_FAIL="cp previous.new", FAKE_TOOL_FAIL2="rm previous.new")
    assert r.returncode == 1, r.stderr
    assert "nothing was changed" not in r.stderr, "a leftover is a change"
    assert "previous.new is left behind" in r.stderr, r.stderr
    assert (box.fs / "usr/local/lib/intercom-cambox/previous.new").exists()
    assert box.root() == "ro" and box.calls() == []


def test_a_failed_save_puts_the_older_copy_back(tmp_path):
    # the older copy was moved aside, and the new one could not take its place
    box = Box(tmp_path, "off")
    _done(box, box.switch("in-program"), "in-program")
    saved = box.fs / "usr/local/lib/intercom-cambox"
    old = (saved / "previous" / "state").read_text()
    r = box.switch("off", FAKE_TOOL_FAIL="mv previous.new")
    assert r.returncode == 1 and "nothing was changed" in r.stderr, r.stderr
    assert (saved / "previous" / "state").read_text() == old
    assert not (saved / "previous.new").exists() and not (saved / "previous.old").exists()


def test_a_refused_rw_window_changes_nothing_and_a_stopped_service_comes_back(tmp_path):
    box = Box(tmp_path)
    before = box.files()
    r = box.switch("service", FAKE_RW_FAIL="1")
    assert r.returncode == 1 and "could not remount / read-write" in r.stderr and "nothing was changed" in r.stderr
    assert box.files() == before and box.calls() == [] and box.root() == "ro"
    (tmp_path / "b").mkdir()
    back = Box(tmp_path / "b", "service")
    before = back.files()
    _rolled_back(back, back.switch("in-program", FAKE_RW_FAIL="1"), before, "service")


def test_a_signal_rolls_back(tmp_path):
    box = Box(tmp_path)
    before = box.files()
    r = box.switch("service", FAKE_HUP_AT="3")
    assert "interrupted by a signal" in r.stderr
    _rolled_back(box, r, before, "in-program")


# --- released means: the process has gone, then both read free ---------------------------------------------

def test_a_free_read_while_the_service_still_retries_proves_nothing(tmp_path):
    # The service holds neither while it waits for its retry, so both read free, but its unit is
    # activating: camera-box must not get its intercom back.
    box = Box(tmp_path, "service")
    r = box.switch("in-program", ["stop-retries"])
    m = box.machine()
    assert (m["c"], m["p"], m["port"]) == (0, 0, 0), "the case: nothing holds them"
    assert r.returncode == 4 and "a free card or port proves nothing now" in r.stderr, r.stderr
    assert "ROLLBACK FAILED" in r.stderr and "READBACK" not in r.stdout and "ROLLED BACK" not in r.stderr
    assert not [c for c in box.calls() if CAM in c], "camera-box was not touched"
    assert DROPIN in box.files() and box.root() == "ro"
    _never_two_owners(box)


def test_a_service_process_that_cannot_exit_is_named_and_nothing_is_started(tmp_path):
    box = Box(tmp_path, "service")
    pid = box.machine()["svc"]["pid"]
    r = box.switch("in-program", ["stop-stuck"])
    assert r.returncode == 4 and f"the process {pid} of {SVC} has not gone" in r.stderr, r.stderr
    assert f"card HID: held intercom-cambox[{pid}]; UDP 6980: held intercom-cambox[{pid}]" in r.stderr, r.stderr
    assert [c for c in box.calls() if "start" in c] == [] and box.root() == "ro" and DROPIN in box.files()
    _never_two_owners(box)


def test_the_switch_waits_for_the_process_not_for_the_unit(tmp_path):
    box = Box(tmp_path, "service")
    r = box.switch("in-program", ["stop-slow"])
    _done(box, r, "in-program")
    assert box.machine()["dying"] is None, "its process had gone before camera-box took the card"


def test_the_old_camera_box_must_be_gone_before_the_service_starts(tmp_path):
    box = Box(tmp_path)
    old = box.machine()["cam"]["pid"]
    r = box.switch("service", ["cam-old-stays"])
    assert r.returncode == 4 and f"the old camera-box process {old} has not gone" in r.stderr, r.stderr
    assert not [c for c in box.calls() if c.startswith(f"systemctl start {SVC}")]
    assert f"held camera-box[{old}]" in r.stderr, "the holder is named"
    assert box.root() == "ro"
    _never_two_owners(box)


def test_the_restarted_camera_box_must_run_with_its_intercom_off(tmp_path):
    # the restarted process holds neither, but its environment cannot be read: that is not `off`
    box = Box(tmp_path)
    r = box.switch("service", ["cam-no-env", "cam-no-intercom"])
    assert r.returncode == 4 and "the environment of camera-box" in r.stderr, r.stderr
    assert not [c for c in box.calls() if c.startswith(f"systemctl start {SVC}")]
    assert "READBACK" not in r.stdout and box.root() == "ro"
    _never_two_owners(box)


# --- a failed rollback, a failed close -------------------------------------------------------------------

@pytest.mark.parametrize("start, to, knobs, fake, why", [
    ("in-program", "service", ["reload-fails"], {}, "daemon-reload failed"),
    ("in-program", "service", ["cam-dies"], {}, "camera-box did not restart"),
    ("in-program", "service", ["svc-start-fails"], {"FAKE_TOOL_FAIL": "rm intercom-mode.conf"}, "could not remove"),
    ("service", "service", ["svc-exits"], {}, "intercom-cambox.service"),
    ("in-program", "service", ["loaded-unread"], {}, "environment is unreadable"),
])
def test_a_failed_rollback_is_reported_as_one(tmp_path, start, to, knobs, fake, why):
    box = Box(tmp_path, start)
    r = box.switch(to, knobs, **fake)
    out = r.stdout + r.stderr
    assert r.returncode == 4, out
    last = r.stderr[r.stderr.index("ROLLBACK FAILED"):]
    assert why in last and "Nothing more is started" in last and "NOW (CAM7): card HID" in last, out
    assert "ROLLED BACK" not in r.stderr and "READBACK" not in r.stdout
    assert box.root() == "ro", out
    _never_two_owners(box)


@pytest.mark.parametrize("fake", [{"FAKE_RO_FAIL": "1"}, {"FAKE_RO_LIES": "1"}])
@pytest.mark.parametrize("start, to", [("in-program", "service"), ("service", "in-program"), ("in-program", "off")])
def test_a_root_that_stays_writable_starts_nothing(tmp_path, start, to, fake):
    box = Box(tmp_path, start)
    r = box.switch(to, **fake)
    assert r.returncode == 4 and "root is NOT read-only" in r.stderr and "ROLLBACK FAILED" in r.stderr, r.stderr
    assert "the root reads rw" in r.stderr
    assert [c for c in box.calls() if re.search(r"systemctl (start|restart|daemon-reload)", c)] == []
    assert "READBACK" not in r.stdout
    assert "CONFLICT" not in "\n".join(box.log())


@pytest.mark.parametrize("files", ["dropin-missing", "service-crashed", "unknown-dropin"])
def test_a_camera_in_no_declared_mode_may_only_go_to_in_program_or_off(tmp_path, files):
    def make(d):
        d.mkdir()
        box = Box(d, "service")
        if files == "dropin-missing":
            (box.fs / DROPIN).unlink()
        elif files == "unknown-dropin":
            box.put(DROPIN, "# by hand\n[Service]\nEnvironment=CAMERA_BOX_INTERCOM=off\n")
        else:
            box.sim("kill(m['svc']['pid']); m['svc'].update(active='failed', sub='failed', pid=0)")
        return box
    box = make(tmp_path / "a")
    r = box.switch("service")
    assert r.returncode == 1 and "in no declared mode" in r.stderr and box.calls() == [], r.stderr
    box = make(tmp_path / "b")
    _done(box, box.switch("in-program"), "in-program")
    assert box.machine()["svc"]["active"] == "inactive", "a failed unit is cleared"
    box = make(tmp_path / "c")
    r = box.switch("in-program", ["cam-no-intercom"])
    assert r.returncode == 4 and "there is no mode to go back to" in r.stderr, r.stderr
    assert box.root() == "ro"


@pytest.mark.parametrize("broken", [
    "_cic_root_mode() { echo unknown; }", "_cic_enabled() { return 1; }", "_cic_fsha() { return 1; }",
    "_cic_loaded() { return 1; }", "_cic_setters() { return 1; }", "_cic_env() { return 1; }",
    "_cic_card_read() { _cic_card=unread; }", "_cic_port_read() { _cic_port=unread; }",
])
def test_no_success_without_the_whole_read_back(tmp_path, broken):
    # every check and step reads the fact; only the final read-back cannot
    box = Box(tmp_path)
    program = box.program("in-program")
    main = "\n_cic_main </dev/null"
    assert program.count(main) == 1
    program = program.replace(main, "\n_cic_camera_to() { _cic_hold 1 _cic_camera_proven \"$1\" 0 0 || return 1; "
                                    + broken + "; }" + main)
    r = box.run(program)
    assert r.returncode == 1 and "READBACK:" in r.stderr, r.stdout + r.stderr
    assert "OK intercom mode" not in r.stdout


# --- the provision phase (setup-device) --------------------------------------------------------------------

@pytest.mark.parametrize("to", ["in-program", "off", "service"])
def test_provision_writes_files_only(tmp_path, to):
    box = Box(tmp_path)
    (box.state / "root").write_text("rw\n")  # setup's own window
    before, owners = box.files(), box.owners()
    r = box.run(box.program(to, phase="provision"), stdin=False)
    assert r.returncode == 0 and f"OK intercom mode {to} (provision)" in r.stdout, r.stderr
    assert [c for c in box.calls() if "enable" not in c] == [] and box.calls("mount") == []
    assert box.owners() == owners and box.root() == "rw", "nothing is started, stopped or closed"
    assert (box.files() == before) is (to == "in-program")
    if to == "in-program":
        assert box.calls() == [] and [c for c in box.log() if re.match(r"(cp|mv|rm|mkdir|chmod) ", c)] == []


def test_provision_refuses_a_running_service_and_rolls_its_files_back(tmp_path):
    box = Box(tmp_path, "service")
    (box.state / "root").write_text("rw\n")
    r = box.run(box.program("in-program", phase="provision"), stdin=False)
    assert r.returncode == 1 and "not by setup" in r.stderr and DROPIN in box.files()
    (tmp_path / "b").mkdir()
    fresh = Box(tmp_path / "b")
    (fresh.state / "root").write_text("rw\n")
    before = fresh.files()
    r = fresh.run(fresh.program("service", phase="provision"), ["enable-fails"], stdin=False)
    assert r.returncode == 3 and fresh.files() == before, r.stderr


# --- the generator --------------------------------------------------------------------------------------

def test_the_bounds_outlast_the_services_restart_delay():
    r = subprocess.run(["/bin/bash", "-c", f'. "{SWITCH}"; echo "$_cic_tries $_cic_need"'],
                       env={"PATH": "/usr/bin:/bin"}, capture_output=True, text=True, timeout=30)
    tries, need = (int(x) for x in r.stdout.split())
    assert need >= 5 and need * 2 < tries <= 60


def test_the_program_has_one_close_no_fixed_wait_and_nothing_forbidden(tmp_path):
    text = Box(tmp_path).program("service")
    assert text.count('_row_ro_err="$(mount -o remount,ro / 2>&1)"') == 1
    assert len(re.findall(r"mount -o remount,rw /", text)) == 1
    assert [ln.strip().rstrip(";") for ln in text.splitlines() if re.match(r"\s*sleep\b", ln)] == ["sleep 1"]
    for banned in ("reboot", "usbreset", "unbind", "/sys/bus", "chrt", "SCHED_", "kill -9", "pkill"):
        assert banned not in text.replace("never reboot a cambox remotely", ""), banned
    for ln in text.splitlines():
        if re.search(r"(^|[^$\w-])systemctl (show|is-enabled|start|stop|restart|enable|disable|daemon-reload|reset-failed)", ln) \
                and "_cic_why=" not in ln.split("systemctl")[0] and "_cic_err" not in ln.split("systemctl")[0]:
            assert "timeout " in ln.split("systemctl")[0], ln
    assert text.rstrip().endswith("_cic_main </dev/null")


@pytest.mark.parametrize("args, why", [
    ("live cam7", "bad mode"), ("live cam7 on", "bad mode"), ("boot cam7 off", "unknown phase"),
    ("live strih-snv off", "bad camera"), ("live cam7 off /stage", "takes no service files"),
    ("live cam7 service", "exact sha256"), ("live cam7 service /s A B C 8793", "exact sha256"),
])
def test_the_generator_refuses_bad_arguments(tmp_path, args, why):
    r = Box(tmp_path).lib(f"_cambox_intercom_build {args}", check=False)
    assert r.returncode == 1 and r.stdout == "" and why in r.stderr, r.stderr


@pytest.mark.parametrize("stage, port, why", [("relative", "8793", "an absolute stage directory"),
                                             ("/s", "0", "a status port"), ("/s", "", "a status port"),
                                             ("/s", "70000", "a status port")])
def test_the_generator_needs_a_stage_and_a_status_port(tmp_path, stage, port, why):
    s = "a" * 64
    r = Box(tmp_path).lib('_cambox_intercom_build live cam7 service "$@"', stage, s, s, s, port, check=False)
    assert r.returncode == 1 and r.stdout == "" and f"cambox-intercom: service needs {why}" in r.stderr, r.stderr


def test_the_public_program_takes_service_facts_only_for_a_service_camera(tmp_path):
    """Stage 2: a `service` camera needs its staged facts; any other mode refuses them."""
    box = Box(tmp_path)
    r = box.lib("cambox_intercom_mode() { echo service; }\ncambox_intercom_program live cam7", check=False)
    assert r.returncode == 1 and r.stdout == "" and "cambox-intercom: service needs" in r.stderr, r.stderr
    facts = "\n".join(f"{k}={box.sha(n)}" for k, n in (("bin", "intercom-cambox"), ("unit", "intercom-cambox.service"),
                                                         ("conf", "config.toml")))
    r = box.lib('cambox_intercom_mode() { echo service; }\ncambox_intercom_program live cam7 "$1" "$2"',
                facts, str(box.stage), check=False)
    assert r.returncode == 0 and box.sha("intercom-cambox") in r.stdout, r.stderr
    r = box.lib('cambox_intercom_mode() { echo off; }\ncambox_intercom_program live cam7 "$1" "$2"',
                facts, str(box.stage), check=False)
    assert r.returncode == 1 and r.stdout == "" and "takes no service files" in r.stderr, r.stderr
    assert box.calls() == [] and box.calls("mount") == []


# --- a service switched off by its own on/off (issue 1602): it runs and holds neither card nor port ----

CONFIG = 'status_bind = "10.77.9.67:8793"\n'


OFF_PAGE = {"health": "ok", "healthy": True, "reasons": [], "state": "off", "stream_name": "cam7"}  # PP cam7, 16.12.2026


def _switched_off(tmp_path, start, page):
    """A camera whose service runs, holds nothing and whose status page is PAGE (None = no answer)."""
    box = Box(tmp_path, start)
    (box.stage / "config.toml").write_text(CONFIG)
    if start == "service":
        box.put("etc/intercom-cambox/config.toml", CONFIG)
        box.sim("kill(m['svc']['pid']); service_up()", knobs=("svc-off",))
    body = "sys.exit(7)" if page is None else (
        "sys.argv[-1] == 'http://10.77.9.67:8793/api/status' or sys.exit(7)\nprint(%r)" % json.dumps(page))
    box.tool("curl", "import sys\n" + body + "\n")
    if not (box.stub / "python3").exists():
        (box.stub / "python3").symlink_to(sys.executable)
    return box


@pytest.mark.parametrize("start", ["in-program", "service"])
def test_a_service_switched_off_is_deployed_and_stays_off(tmp_path, start):
    box = _switched_off(tmp_path, start, OFF_PAGE)
    r = box.switch("service", knobs=("svc-off",))
    assert r.returncode == 0, r.stdout + r.stderr
    assert box.owners() == ("-", "-", "-") and box.machine()["svc"]["sub"] == "running"
    assert box.files()["usr/local/bin/intercom-cambox"].startswith("#!/bin/sh") and box.root() == "ro"


@pytest.mark.parametrize("page", [
    {**OFF_PAGE, "state": "on"}, None, ["off"],
    {**OFF_PAGE, "state": "on", "card": {"state": "off"}},   # only the page's own state counts
    {**OFF_PAGE, "healthy": False},
], ids=["on", "no-answer", "not-an-object", "nested-off", "unhealthy"])
def test_a_service_that_holds_nothing_without_saying_off_is_not_proven(tmp_path, page):
    box = _switched_off(tmp_path, "in-program", page)
    r = box.switch("service", knobs=("svc-off",))
    assert r.returncode == 3 and "is not the only owner of the card" in r.stderr, r.stdout + r.stderr
    assert box.owners() == ("cam", "cam", "cam")


def test_a_service_that_says_off_but_holds_a_part_is_not_proven(tmp_path):
    box = _switched_off(tmp_path, "in-program", OFF_PAGE)
    r = box.switch("service", knobs=("svc-one-way",))
    assert r.returncode == 3, r.stdout + r.stderr
