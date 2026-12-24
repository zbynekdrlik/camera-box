"""issue 1566 -- the rig's TEST direct feed and EVENT on a cam2 whose declared intercom is the service.

For in-program and off the generated commands must not change at all. For `service` TEST must stop the
service (the marker needs the headset card) without touching the declared mode, and EVENT must bring
back exactly that mode. The emitted text runs on the fake camera.
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from cambox_intercom_fakes_1566 import REPO, SWITCH, Box  # noqa: E402
from test_rig_mode_relay_rc_1407 import _run as run_mode  # noqa: E402

FEED = REPO / "scripts" / "lib" / "rig-test-feed.sh"
RIG = REPO / "scripts" / "rig-mode.sh"
RIG_REL = "etc/systemd/system/vcapture.service.d/zz-rig-direct-intercom-off.conf"
SVC = "intercom-cambox.service"


def _emit(box, body, mode=None, feed="direct"):
    """The rig-mode commands for cam2, its declared mode overridden by MODE (None = the repo's)."""
    paths = (f'RIG_TEST_FEED_INTERCOM_DROPIN="{box.fs}/{RIG_REL}"\n'
             f'RIG_TEST_FEED_INTERCOM_DROPIN_LEGACY="{box.fs}/run/{RIG_REL[4:]}"\n')
    declared = {None: "", "bad": "cambox_intercom_mode() { echo 'no entry' >&2; return 1; }\n"}.get(
        mode, f"cambox_intercom_mode() {{ echo {mode}; }}\n")
    return box.lib(f'RIG_TEST_FEED={feed}\n. "{FEED}"\n. "{SWITCH}"\n{paths}{declared}{body}')


TEST, RESUME = "rig_test_feed_intercom_dropin_cmds", "rig_test_feed_service_resume_cmds"


@pytest.mark.parametrize("feed", ["direct", "optical"])
def test_the_commands_of_in_program_and_off_are_unchanged(tmp_path, feed):
    box = Box(tmp_path)
    plain = _emit(box, f"_rig_test_feed_service_cmds() {{ :; }}\n{TEST}", feed=feed)
    for mode in ("in-program", "off"):
        assert _emit(box, TEST, mode, feed) == plain
        assert _emit(box, RESUME, mode, feed) == ""
    # None = what the repo declares for cam2: the service since 17.12.2026, so rig-mode stops and starts it
    assert _emit(box, TEST, None, feed) == _emit(box, TEST, "service", feed)
    assert _emit(box, RESUME, None, feed) == _emit(box, RESUME, "service", feed) != ""
    assert "intercom-cambox" not in plain
    assert _emit(box, TEST, "service", feed) != plain


@pytest.mark.parametrize("mode, why", [
    ("bad", "no valid intercom mode is declared for cam2"),
])
@pytest.mark.parametrize("feed", ["direct", "optical"])
def test_a_refused_mode_stops_test_before_any_write(tmp_path, mode, why, feed):
    # Review 1566 (yellow 1): the drop-in used to be written first, so the next restart turned the
    # intercom off silently. Now the mode is decided before anything is touched.
    box = Box(tmp_path, rig=(feed == "optical"))
    before = box.files()
    text = _emit(box, TEST, mode, feed)
    r = box.run("set -e\n" + text + "echo NEXT-STEP\n", stdin=False)
    assert r.returncode == 1 and why in r.stderr and "NEXT-STEP" not in r.stdout, r.stderr
    assert box.files() == before, "no drop-in written or removed"
    assert box.log() == [], "nothing ran on the box before the refusal"
    assert text.index("exit 1") < text.index("rm -f")


@pytest.mark.parametrize("mode, why", [
    ("bad", "no valid intercom mode is declared for cam2"),
    # stage 2: `service` is a valid mode, but a box never switched to it is not resumed into it
    ("service", "the declared mode is service, but this box was never switched to it"),
])
def test_a_refused_mode_fails_the_event_resume_step(tmp_path, mode, why):
    box = Box(tmp_path)
    r = box.run(_emit(box, RESUME, mode), stdin=False)
    assert r.returncode == 1 and why in r.stderr and box.calls() == [], r.stderr


def test_test_direct_stops_the_service_and_event_brings_it_back(tmp_path):
    box = Box(tmp_path, "service")
    before = box.files()
    r = box.run("set -e\n" + _emit(box, TEST, "service") + "echo NEXT-STEP\n", stdin=False)
    assert r.returncode == 0 and r.stdout.endswith("NEXT-STEP\n"), r.stderr
    assert "stop the intercom service for the marker: done" in r.stdout
    assert box.owners() == ("-", "-", "-") and box.root() == "ro"
    m = box.machine()
    assert m["svc"]["enabled"] is True, "the declared mode is unchanged"
    # issue 1666: one start that its own condition refuses, so systemd says that it stands aside on purpose
    calls = [c for c in box.calls() if "intercom-cambox.service" in c and (" stop " in c or " start " in c)]
    assert ["stop" if " stop " in c else "start" for c in calls] == ["stop", "start"], calls
    assert "condition-failed" in "\n".join(box.log())
    assert {k: v for k, v in box.files().items() if k != RIG_REL} == before
    # a reboot or a Restart= during TEST: the condition keeps it stopped
    box.sim("service_up()")
    assert box.owners() == ("-", "-", "-") and "condition-failed" in "\n".join(box.log())
    # EVENT before the drop-in is gone is refused
    r = box.run(_emit(box, RESUME, "service"), stdin=False)
    assert r.returncode == 1 and "run rig-mode.sh event first" in r.stderr and box.owners() == ("-", "-", "-")
    (box.fs / RIG_REL).unlink()
    r = box.run("set -e\n" + _emit(box, RESUME, "service") + "echo NEXT-STEP\n", stdin=False)
    assert r.returncode == 0 and "bring the declared intercom service back: done" in r.stdout, r.stderr
    assert box.owners() == ("svc", "svc", "svc") and box.files() == before
    assert "CONFLICT" not in "\n".join(box.log())


def test_test_back_on_the_optical_feed_brings_the_service_back(tmp_path):
    box = Box(tmp_path, "service", rig=True)
    r = box.run("set -e\n" + _emit(box, TEST, "service", "optical"), stdin=False)
    assert r.returncode == 0 and box.owners() == ("svc", "svc", "svc"), r.stderr
    assert not (box.fs / RIG_REL).exists() and box.root() == "ro"


def test_event_never_starts_the_service_while_the_marker_holds_the_card(tmp_path):
    box = Box(tmp_path, "service", rig=True)
    (box.fs / RIG_REL).unlink()
    box.sim("m['loaded'] = merged_env(); m['p'] = spawn('frame-probe', {'A': '1'})")
    r = box.run(_emit(box, RESUME, "service"), stdin=False)
    assert r.returncode == 1 and "not both free" in r.stderr and "frame-probe[" in r.stderr, r.stderr
    assert not [c for c in box.calls() if " start " in c]


@pytest.mark.parametrize("start", ["in-program", "off"])
def test_event_never_switches_a_camera_to_a_mode_it_was_not_put_on(tmp_path, start):
    box = Box(tmp_path, start)
    before, owners = box.files(), box.owners()
    r = box.run(_emit(box, RESUME, "service"), stdin=False)
    assert r.returncode == 1 and "this box was never switched to it" in r.stderr, r.stderr
    assert box.calls() == [] and box.files() == before and box.owners() == owners


@pytest.mark.parametrize("knob, why", [
    ("stop-stuck", "has not gone"), ("stop-retries", "proves nothing now"), ("ss-fails", "ss failed"),
    ("svc-unread", "unreadable"),
])
def test_test_fails_when_the_release_is_not_proven(tmp_path, knob, why):
    box = Box(tmp_path, "service")
    r = box.run("set -e\n" + _emit(box, TEST, "service") + "echo NEXT-STEP\n", [knob], stdin=False)
    assert r.returncode == 1 and why in r.stderr and "NEXT-STEP" not in r.stdout, r.stderr


def test_test_refuses_a_service_that_would_start_again(tmp_path):
    box = Box(tmp_path, "service")
    (box.fs / "etc/systemd/system/intercom-cambox.service.d/camera-box-rig-direct.conf").unlink()
    r = box.run("set -e\n" + _emit(box, TEST, "service"), stdin=False)
    assert r.returncode == 1 and "would start again during TEST" in r.stderr
    assert box.owners() == ("svc", "svc", "svc")


def test_without_a_valid_declaration_the_remote_step_fails(tmp_path):
    box = Box(tmp_path)
    for body in (TEST, RESUME):
        r = box.run("set -e\n" + _emit(box, body, "bad") + "echo NEXT-STEP\n", stdin=False)
        assert r.returncode == 1 and "no valid intercom mode is declared for cam2" in r.stderr
        assert "NEXT-STEP" not in r.stdout


def _event(tmp_path, resume, cam_ssh=""):
    extra = f'rig_test_feed_service_resume_cmds() {{ {resume}; }}\npainter_stop_remote() {{ echo STOP; }}\n{cam_ssh}'
    proc, ran, boxes, sent = run_mode(tmp_path, "event", extra=extra)
    return proc, [step.replace(str(tmp_path), "TMP") for step in ran], boxes, sent


def test_event_sends_one_more_step_only_for_the_service(tmp_path):
    dirs = [tmp_path / n for n in "abc"]
    for d in dirs:
        d.mkdir()
    _, plain, _, _ = _event(dirs[0], ":")
    _, service, _, _ = _event(dirs[1], "echo RESUME")
    at = service.index("cam_ssh RESUME")
    assert service[at - 1] == "cam_ssh STOP", "after the painter stop and its camera-box restart"
    assert service[:at] + service[at + 1:] == plain and "cam_ssh RESUME" not in plain
    # a failure is recorded, every later step still runs, and EVENT exits non-zero (the #868 shape)
    proc, ran, _, _ = _event(dirs[2], "echo RESUME",
                             'cam_ssh() { _stub_step cam_ssh "$@"; [ "$1" != RESUME ]; }')
    assert proc.returncode != 0 and "WARNING #868" in proc.stderr
    assert "toggle_burn event" in ran and "cam_ssh RESUME" in ran


def test_the_wiring_in_rig_mode():
    s = RIG.read_text()
    event = s[s.index("\ndo_event() {"):]
    stop = event.index('cam_ssh "$(painter_stop_remote "$PAINTER_PIDFILE")" || _cam_restore_rc=$?')
    assert stop < event.index('if [ -n "$_service_resume" ]; then cam_ssh "$_service_resume" || _cam_restore_rc=$?; fi')
    assert s.count("rig_test_feed_service_resume_cmds") == 1
