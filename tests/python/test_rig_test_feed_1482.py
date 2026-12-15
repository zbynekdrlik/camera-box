"""issue 1482 -- the SNV rig's test feed (optical | direct) built into rig-mode TEST / EVENT.

Owner 25.10.2026: cam2's HDMI now goes straight into the splitter (no camera filming its monitor), the sound is
taken from cam2's jack, "a nech to mas zabudovane do test/event modu korektne". ROZHODNUTE: in the direct feed cam2
runs no intercom (its USB jack is the intercom headset device and now carries the QPSK marker).
These tests run the lib's emitted remote text against a temp root and pin the rig-mode / recording-e2e wiring.
"""
import os
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ro_window_fakes_1407 import make_box  # noqa: E402

REPO = Path(__file__).resolve().parents[2]
LIB = REPO / "scripts" / "lib" / "rig-test-feed.sh"
CTS = REPO / "scripts" / "lib" / "camera-test-settings.sh"
RIG = REPO / "scripts" / "rig-mode.sh"
E2E = REPO / "scripts" / "recording-e2e.sh"
APLAY = ("card 0: C4K [CAM LINK 4K], device 0: USB Audio [USB Audio]\n"
         "card 1: HID [USB Audio and HID], device 0: USB Audio [USB Audio]\n"
         "card 2: PCH [HDA Intel PCH], device 3: HDMI 0 [GSV2K6 DEMO]\n")


def _lib(body, env=None):
    e = {"PATH": os.environ["PATH"], "HOME": os.environ.get("HOME", "/tmp")}
    e.update(env or {})
    return subprocess.run(["bash", "-c", 'set -euo pipefail\n. "$1"\n' + body, "h", str(LIB)],
                          capture_output=True, text=True, env=e, timeout=30)


def test_direct_is_the_default_and_a_bad_value_is_refused():
    assert _lib("rig_test_feed").stdout == "direct"
    assert _lib("rig_test_feed", {"RIG_TEST_FEED": "optical"}).stdout == "optical"
    r = _lib("rig_test_feed", {"RIG_TEST_FEED": "camera"})
    assert r.returncode == 2 and "neither optical nor direct" in r.stderr


def test_the_marker_device_follows_the_feed():
    assert _lib("rig_test_feed_marker_device").stdout == "hw:CARD=HID,DEV=0"
    assert _lib("rig_test_feed_marker_device", {"RIG_TEST_FEED": "optical"}).stdout == "hw:CARD=PCH,DEV=3"


def test_the_jack_check_reads_aplay():
    ok = _lib('rig_test_feed_jack_present "$X" hw:CARD=HID,DEV=0', {"X": APLAY})
    gone = _lib('rig_test_feed_jack_present "$X" hw:CARD=HID,DEV=0', {"X": APLAY.replace("HID [", "XYZ [")})
    hdmi_only = _lib('rig_test_feed_jack_present "$X" hw:CARD=HID,DEV=1', {"X": APLAY})
    assert ok.returncode == 0 and gone.returncode != 0 and hdmi_only.returncode != 0


def _run_remote(tmp_path, text, aplay=APLAY):
    # the issue-1407 fake read-only-root box: the drop-ins are written through a verified rw window since
    # the reboot-survival fix (test_rig_test_feed_persist_1482.py), so mount/findmnt/sync must be the fakes
    box = tmp_path / "bin"
    if not box.exists():
        make_box(tmp_path, root="ro")
        for tool in ("mkdir", "rmdir"):
            (box / tool).symlink_to(shutil.which(tool, path="/usr/bin:/bin"))
    (box / "aplay").unlink(missing_ok=True)
    (box / "aplay").write_text("#!/bin/sh\ncat <<'X'\n%sX\n" % aplay)
    (box / "aplay").chmod(0o755)
    return subprocess.run(["bash", "-c", "set -e\n" + text], capture_output=True, text=True, timeout=30,
                          env={"PATH": str(box), "FAKE_STATE": str(tmp_path / "state"), "HOME": str(tmp_path)})


def _env(tmp_path, feed="direct"):
    return {"RIG_TEST_FEED": feed,
            "RIG_TEST_FEED_PAINTER_DROPIN": str(tmp_path / "run/cam2-painter.service.d/zz-rig-direct-marker.conf"),
            "RIG_TEST_FEED_INTERCOM_DROPIN": str(tmp_path / "run/camera-box.service.d/zz-rig-direct-intercom-off.conf"),
            # issue 1569: the EVENT program-monitor drop-in (never the real /etc in a test)
            "RIG_EVENT_PROGRAM_DISPLAY_DROPIN": str(tmp_path / "run/camera-box.service.d/zz-event-program-display.conf")}


# issue 1566: these two tests pin the drop-in mechanics of an IN-PROGRAM cam2. cam2 is declared
# `service` since 10.12.2026 (owner), and its service path is covered by test_cambox_intercom_rig_1566.py.
# The switch lib is sourced once, then kept from re-sourcing (which would restore the declared mode).
_IN_PROGRAM = ("_rig_test_feed_switch_lib\n_rig_test_feed_switch_lib() { :; }\n"
               "cambox_intercom_mode() { echo in-program; }\n")


def test_test_mode_writes_both_drop_ins_and_event_removes_them(tmp_path):
    env = _env(tmp_path)
    for fn in ("rig_test_feed_intercom_dropin_cmds", "rig_test_feed_painter_dropin_cmds"):
        r = _run_remote(tmp_path, _lib(_IN_PROGRAM + fn, env).stdout)
        assert r.returncode == 0, r.stderr
    painter = Path(env["RIG_TEST_FEED_PAINTER_DROPIN"]).read_text()
    intercom = Path(env["RIG_TEST_FEED_INTERCOM_DROPIN"]).read_text()
    assert painter == "[Service]\nEnvironment=FRAME_PROBE_AUDIO_MARKER_DEVICE=hw:CARD=HID,DEV=0\n"
    assert intercom == "[Service]\nEnvironment=CAMERA_BOX_INTERCOM=off\n"
    assert "systemctl daemon-reload" in (tmp_path / "state" / "log").read_text()
    r = _run_remote(tmp_path, _lib("rig_test_feed_painter_dropin_clear_cmds", env).stdout)
    assert r.returncode == 0, r.stderr
    assert not Path(env["RIG_TEST_FEED_PAINTER_DROPIN"]).exists()
    assert not Path(env["RIG_TEST_FEED_INTERCOM_DROPIN"]).exists()


def test_a_missing_jack_fails_the_painter_step_and_writes_nothing(tmp_path):
    env = _env(tmp_path)
    r = _run_remote(tmp_path, _lib("rig_test_feed_painter_dropin_cmds", env).stdout, aplay="card 2: PCH [x], device 3: HDMI 0 [y]\n")
    assert r.returncode == 1 and "not in cam2's aplay -l" in r.stderr
    assert not Path(env["RIG_TEST_FEED_PAINTER_DROPIN"]).exists()


def test_the_optical_feed_removes_the_drop_ins(tmp_path):
    direct, optical = _env(tmp_path), _env(tmp_path, "optical")
    for fn in ("rig_test_feed_intercom_dropin_cmds", "rig_test_feed_painter_dropin_cmds"):
        _run_remote(tmp_path, _lib(_IN_PROGRAM + fn, direct).stdout)
    for fn in ("rig_test_feed_intercom_dropin_cmds", "rig_test_feed_painter_dropin_cmds"):
        r = _run_remote(tmp_path, _lib(_IN_PROGRAM + fn, optical).stdout)
        assert r.returncode == 0, r.stderr
    assert not Path(direct["RIG_TEST_FEED_PAINTER_DROPIN"]).exists()
    assert not Path(direct["RIG_TEST_FEED_INTERCOM_DROPIN"]).exists()


def test_the_e2e_enforce_skips_the_test_camera_in_the_direct_feed_only(tmp_path):
    def run(feed):
        script = ('set -euo pipefail\n. "$1"\n. "$2"\n'
                  'camera_test_settings_enforce "$3" 10.0.0.2 10.0.0.4 pw "cam5=10.0.0.9" "cam2=10.0.0.8" && echo RC0')
        env = {"PATH": "/usr/bin:/bin", "HOME": str(tmp_path), "RIG_TEST_FEED": feed}
        # no ssh / camera here: the optical feed reaches the real enforce, which must not print the skip line
        return subprocess.run(["bash", "-c", script, "h", str(LIB), str(CTS), str(REPO / "scripts")],
                              capture_output=True, text=True, env=env, timeout=60)
    d = run("direct")
    assert d.returncode == 0 and "SKIPPED: RIG_TEST_FEED=direct" in d.stdout and "RC0" in d.stdout
    o = run("optical")
    assert "SKIPPED: RIG_TEST_FEED=direct" not in o.stdout + o.stderr


def test_rig_mode_wiring():
    s = RIG.read_text()
    assert s.count('. "$RIG_MODE_DIR/lib/rig-test-feed.sh"') == 1
    # TEST: the intercom drop-in is written in the camera-box switch, before its restart
    launch = s[s.index("painter_launch_remote() {"):s.index("\n}\n", s.index("painter_launch_remote() {"))]
    assert launch.index("$(rig_test_feed_intercom_dropin_cmds)") < launch.index("systemctl restart camera-box")
    # TEST: the painter drop-in right before the steady-state handoff
    t = s[s.index("do_test() {"):s.index("do_event() {")]
    assert t.index('cam_ssh "$(rig_test_feed_painter_dropin_cmds)"') \
        < t.index('cam_ssh "$(cam2_painter_steady_state_handoff_cmds')
    # EVENT: both drop-ins go BEFORE the cam-side restore restarts camera-box
    e = s[s.index("do_event() {"):]
    assert e.index('cam_ssh "$(rig_test_feed_painter_dropin_clear_cmds)"') < e.index('cam_ssh "$(painter_stop_remote')
    # the marker device resolution and its post-launch check know the direct feed
    res = s[s.index("resolve_marker_device() {"):s.index("verify_marker_device_monitor() {")]
    assert 'if [ "$(rig_test_feed)" = direct ]; then' in res
    ver = s[s.index("verify_marker_device_monitor() {"):s.index("do_test() {")]
    assert "rig_test_feed_jack_present" in ver


def test_recording_e2e_follows_the_feed():
    s = E2E.read_text()
    assert s.count('. "$HERE/lib/rig-test-feed.sh"') == 1
    assert s.index('. "$HERE/lib/rig-test-feed.sh"') < s.index("camera_test_settings_enforce ")
    assert 'AV_SYNC_MARKER_DEVICE="${AV_SYNC_MARKER_DEVICE:-$(rig_test_feed_marker_device)}"' in s
    assert 'AV_RESTART_MARKER_DEVICE="${AV_RESTART_MARKER_DEVICE:-$(rig_test_feed_marker_device)}"' in s


def test_the_burn_unit_gets_the_intercom_off_env_in_the_direct_feed_only():
    # The E2E's cam2 burn camera-box runs as a transient systemd-run unit, which never reads camera-box.service's
    # drop-ins: without this env its intercom opens the jack and the QPSK marker fails "Device or resource busy"
    # (E2E 40222056776 attempt 2, 25.10.2026).
    assert _lib("rig_test_feed_burn_setenv").stdout == "--setenv=CAMERA_BOX_INTERCOM=off "
    assert _lib("rig_test_feed_burn_setenv", {"RIG_TEST_FEED": "optical"}).stdout == ""
    assert _lib("rig_test_feed_burn_setenv", {"RIG_TEST_FEED": "camera"}).returncode == 2


def test_recording_e2e_gives_the_cam2_burn_unit_the_intercom_env():
    s = E2E.read_text()
    line = [ln for ln in s.splitlines() if ln.strip().startswith('if [ "$_cn" = "cam2" ]; then _cnodisplay_setenv=')]
    assert len(line) == 1
    assert "$(rig_test_feed_burn_setenv)" in line[0]
    assert s.index('. "$HERE/lib/rig-test-feed.sh"') < s.index("$(rig_test_feed_burn_setenv)")


def test_the_direct_feed_never_holds_the_av_correction():
    # Owner 6.11.2026 ("preco proste nie je 0ms"): the hold kept every downstream A/V change (the JPEG XS switch,
    # the mbc 10 -> 40 ms raise) uncorrected. The correction now runs on the residual against the source constant.
    s = E2E.read_text()
    assert "rig_test_feed_av_apply_hold" not in s
    assert "rig_test_feed_av_apply_hold" not in (REPO / "scripts" / "lib" / "rig-test-feed.sh").read_text()


def test_recording_e2e_combines_the_residual_against_the_expected_offset():
    s = E2E.read_text()
    call = 'av_sync_combine_offsets.py" --verdict-json "$REPORT_JSON" --expected-ms "$AV_EXPECTED_MS"'
    assert s.count(call) == 1
    assert s.index('VERDICT_ARGS+=(--av-expected-ms "$AV_EXPECTED_MS")') < s.index(call)


def test_the_av_gate_expects_the_direct_feeds_own_offset():
    # The direct feed differs from production only at the source (cam2 HDMI, the jack), so the reading that means
    # "production A/V = 0" is a source constant: -46, the 25.-27.10.2026 median at the production pins the
    # camera+monitor feed had tuned to 0. Never a later run's result (ROZHODNUTE 6687710720). The camera+monitor feed keeps 0.
    assert _lib("rig_test_feed_av_expected_ms").stdout == "-46"
    assert _lib("rig_test_feed_av_expected_ms", {"RIG_TEST_FEED": "optical"}).stdout == "0"


def test_the_joint_layout_expects_the_picture_its_pin_delays(tmp_path):
    """issue 1569: in `joint` the stream picture waits 133 ms for the dsg sound. The marker goes by XLR into mbc,
    never through dsg, so the gate must read it 133 ms further (residual = video - audio): -46 + 133."""
    root = tmp_path / "repo"
    shutil.copytree(REPO / "scripts", root / "scripts", ignore=shutil.ignore_patterns("__pycache__"))
    env = {"RIG_LAYOUT_ROOT": str(root)}
    assert _lib("rig_test_feed_av_expected_ms", env).stdout == "-46"
    r = subprocess.run(["bash", str(REPO / "scripts" / "rig-layout.sh"), "--root", str(root), "set", "joint"],
                       capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stdout + r.stderr
    assert _lib("rig_test_feed_av_expected_ms", env).stdout == "87"
    assert _lib("rig_test_feed_av_expected_ms", {**env, "RIG_TEST_FEED": "optical"}).stdout == "133"


def test_an_unknown_layout_gives_no_expected_offset(tmp_path):
    root = tmp_path / "repo"
    shutil.copytree(REPO / "scripts", root / "scripts", ignore=shutil.ignore_patterns("__pycache__"))
    fact = root / "scripts" / "strih-boxes" / "stream-snv.env"
    fact.write_text(fact.read_text().replace("STRIH_JXS_PROGRAM_PIN_MS=893", "STRIH_JXS_PROGRAM_PIN_MS=900"))
    r = _lib("rig_test_feed_av_expected_ms", {"RIG_LAYOUT_ROOT": str(root)})
    assert r.returncode != 0 and r.stdout == "" and "neither layout" in r.stderr


def test_recording_e2e_expects_the_feeds_av_offset_unless_given():
    s = E2E.read_text()
    default = 'AV_EXPECTED_MS="${AV_EXPECTED_MS:-0}"'
    shift = '[ -z "$AV_EXPECTED_MS_FROM_ENV" ] && AV_EXPECTED_MS="$(rig_test_feed_av_expected_ms)"'
    assert s.count(shift) == 1
    assert s.index('AV_EXPECTED_MS_FROM_ENV="${AV_EXPECTED_MS+set}"') < s.index(default) < s.index(shift)
    assert s.index(shift) < s.index('VERDICT_ARGS+=(--av-expected-ms "$AV_EXPECTED_MS")')
