"""issue 1566 -- a camera's declared intercom mode: the facts, the drop-in, who holds the card and
UDP 6980, and the setup-device / verify-device / CLI wiring. The switch program itself is in
test_cambox_intercom_switch_1566.py. Everything runs on the fake camera; nothing touches a real one.
"""
import os
import re
import subprocess
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from cambox_intercom_fakes_1566 import LIB, REPO, Box  # noqa: E402
import vstack_src  # noqa: E402

SETUP = REPO / "scripts" / "setup-device.sh"
VERIFY = REPO / "scripts" / "verify-device.sh"
CAMSET = REPO / "scripts" / "camera-set.sh"
CLI = REPO / "scripts" / "cambox-intercom.sh"
RULE = REPO / ".claude" / "rules" / "cambox-intercom-service.md"
RIG_DROPIN = "/etc/systemd/system/vcapture.service.d/zz-rig-direct-intercom-off.conf"
CAMERAS = [f"cam{n}" for n in range(1, 8)]
NO_PACKAGE = "the pinned intercom-cambox package could not be read, so the service cannot be graded"


def _bash(body, *args, env=None):
    e = {"PATH": "/usr/bin:/bin", "HOME": "/nonexistent"}
    e.update(env or {})
    r = subprocess.run(["/bin/bash", "-c", f'set -euo pipefail\n. "{LIB}"\n{body}', "h", *args],
                       env=e, capture_output=True, text=True, timeout=60)
    assert "unbound variable" not in r.stderr and "command not found" not in r.stderr, r.stderr
    return r


# --- the declared mode ------------------------------------------------------------------------------

# Every camera runs the intercom service (owner 12.12.2026, one software state). cam2 was kept in-program until
# 17.12.2026 because its headset card plays the TEST marker; rig-mode TEST stops the service for that (issue 1482).
DECLARED = {cam: "service" for cam in CAMERAS}


def test_every_camera_declares_its_stage_2_mode():
    known = _bash("_cambox_intercom_known").stdout.split()
    assert known == CAMERAS
    for cam in known:
        r = _bash('cambox_intercom_mode "$1"', cam)
        assert (r.returncode, r.stdout) == (0, DECLARED[cam] + "\n"), (cam, r.stderr)


def test_the_environment_cannot_change_a_declared_mode():
    env = {"CAMERA_INTERCOM_MODES": "cam2 in-program", "CAMERA_ACTIVE_SET": "cam1", "CAMERA_MEASURE_EXCLUDE": "cam2"}
    r = _bash("cambox_intercom_mode cam2", env=env)
    assert (r.returncode, r.stdout, r.stderr) == (0, "service\n", "")


@pytest.mark.parametrize("table, cam, why", [
    ("cam1 off\ncam2 service\n", "cam1", None),
    ("cam1 off\ncam2 service\n", "cam2", None),
    ("cam1 off\n", "cam1", "has no entry for cam2"),
    ("cam1 off\n", "cam2", "has no entry for cam2"),
    ("", "cam1", "has no entry for cam1"),
    ("cam1 off\ncam2 service\n", "cam3", "has no entry for 'cam3'"),
    ("cam1 off\ncam2 service\n", "", "has no entry for ''"),
    ("cam1 off\ncam2 service\ncam3 off\n", "cam1", "names 'cam3', which is no known camera"),
    ("cam1 off\ncam2 service\ncam1 off\n", "cam2", "has a duplicate entry for cam1"),
    ("cam1 off\ncam2 service\ncam1 in-program\n", "cam1", "has a duplicate entry for cam1"),
    ("cam1 on\ncam2 service\n", "cam2", "gives cam1 'on'"),
    ("cam1 OFF\ncam2 service\n", "cam1", "gives cam1 'OFF'"),
    ("cam1\ncam2 service\n", "cam1", "gives cam1 ''"),
    ("cam1 off off\ncam2 service\n", "cam1", "gives cam1 'off off'"),
    ("cam1 *\ncam2 service\n", "cam1", "gives cam1 '*'"),
])
def test_the_table_is_right_as_a_whole_or_refused(table, cam, why):
    r = _bash('cambox_intercom_mode_from "$1" "cam1 cam2" "$2"', table, cam)
    if why is None:
        assert (r.returncode, r.stdout) == (0, {"cam1": "off\n", "cam2": "service\n"}[cam]), r.stderr
    else:
        assert r.returncode == 1 and r.stdout == "" and why in r.stderr and "there is no default" in r.stderr, r.stderr


def test_the_table_is_assigned_once_and_unconditionally():
    s = CAMSET.read_text()
    assert len(re.findall(r"(?m)^\s*(?:export )?CAMERA_INTERCOM_MODES=", s)) == 1
    assert '\nCAMERA_INTERCOM_MODES="\ncam1 service\n' in s


def test_every_camera_runs_the_same_intercom_program():
    # owner 12.12.2026, again 17.12.2026: every camera runs the service, cam2 (the rig's TEST feed box) too.
    table = re.search(r'(?m)^CAMERA_INTERCOM_MODES="\n((?:.*\n)*?)"$', CAMSET.read_text()).group(1)
    modes = dict(line.split() for line in table.splitlines())
    assert set(modes) == set(CAMERAS) and set(modes.values()) == {"service"}, modes


def test_every_declared_mode_is_available_since_stage_2():
    for mode in ("in-program", "off", "service"):
        assert _bash('cambox_intercom_mode_available "$1"', mode).returncode == 0
    for bad in ("", "on"):
        assert _bash('cambox_intercom_mode_available "$1"', bad).returncode == 1


# --- the drop-in ------------------------------------------------------------------------------------

def test_the_drop_in_text_of_every_mode():
    for mode in ("service", "off"):
        r = _bash('cambox_intercom_dropin_content "$1"', mode)
        lines = r.stdout.splitlines()
        assert r.returncode == 0 and lines[0].startswith("# issue 1566")
        assert lines[1:] == ["[Service]", "Environment=CAMERA_BOX_INTERCOM=off"]
    for mode in ("in-program", "", "on"):
        r = _bash('cambox_intercom_dropin_content "$1"', mode)
        assert r.returncode == 1 and r.stdout == ""
    assert _bash("cambox_intercom_dropin_sha in-program").stdout == "__ABSENT__\n"
    assert _bash("cambox_intercom_dropin_sha wrong").returncode == 1


def test_the_drop_in_has_its_own_name_and_the_variable_is_camera_boxs_own():
    name = _bash('printf %s "${CAMBOX_INTERCOM_DROPIN##*/}"').stdout
    others = set()
    for lib in (REPO / "scripts").rglob("*.sh"):
        if not lib.name.startswith("cambox-intercom"):
            others.update(re.findall(r"([\w-]+\.conf)\b", lib.read_text()))
    assert name == "intercom-mode.conf" and name not in others
    # vstack v1.9.7 (issue 1599): vcapture has no in-program intercom any more; the variable stays ours and is unread
    assert not (vstack_src.root() / "vcapture" / "src" / "intercom_target.rs").exists()
    assert "CAMERA_BOX_INTERCOM" not in vstack_src.cambox("src/main.rs")
    assert _bash('printf %s "$CAMBOX_INTERCOM_VAR"').stdout == "CAMERA_BOX_INTERCOM"


def test_the_rig_drop_in_is_the_one_rig_test_feed_writes_and_the_service_waits_for_it():
    feed = REPO / "scripts" / "lib" / "rig-test-feed.sh"
    paths = _bash(f'. "{feed}"\nprintf "%s\\n%s" "$RIG_TEST_FEED_INTERCOM_DROPIN" "$RIG_TEST_FEED_INTERCOM_DROPIN_LEGACY"')
    etc, run = paths.stdout.split("\n")
    assert etc == RIG_DROPIN and run == "/run" + RIG_DROPIN[4:]
    cond = _bash("cambox_intercom_condition_content").stdout.splitlines()
    assert cond[2:] == ["[Unit]", f"ConditionPathExists=!{RIG_DROPIN}", "Wants=cambox-state.service",
                        "After=cambox-state.service", "[Service]", "StateDirectory=intercom-cambox"]  # issue 1602


def test_how_the_drop_ins_combine(tmp_path):
    # the rig's drop-in on top of each mode, and away again: what is left is exactly the declared mode
    for mode, value in (("in-program", "__NONE__"), ("off", "off"), ("service", "off")):
        d = tmp_path / mode
        d.mkdir()
        box = Box(d, mode)
        read = box.lib(f". '{LIB}'\n_cambox_intercom_emit $_CAMBOX_INTERCOM_READERS") + "_cic_loaded\n_cic_setters\n"
        assert box.run(read).stdout.split() == [value], mode
        box.put(RIG_DROPIN[1:], "[Service]\nEnvironment=CAMERA_BOX_INTERCOM=off\n")
        box.sim("m['loaded'] = merged_env()")
        assert box.run(read).stdout.split() == ["off", RIG_DROPIN]
        (box.fs / RIG_DROPIN[1:]).unlink()
        box.sim("m['loaded'] = merged_env()")
        assert box.run(read).stdout.split() == [value], mode


# --- who holds the card and the port ---------------------------------------------------------------------

def _read(box, what, knobs=()):
    text = box.lib("_cambox_intercom_emit $_CAMBOX_INTERCOM_READERS")
    r = box.run(text + what, knobs)
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


CARD = 'set -e\n_cic_card_read\necho "$_cic_card|$_cic_card_pids|$_cic_card_open|$_cic_card_why"'
PORT = 'set -e\n_cic_port_read\necho "$_cic_port|$_cic_port_pids|$_cic_port_why"'


def test_the_card_owner_is_a_thread_mapped_to_its_process(tmp_path):
    box = Box(tmp_path)
    pid = box.machine()["cam"]["pid"]
    status = (box.fs / "proc/asound/card1/pcm0c/sub0/status").read_text()
    assert f"owner_pid   : {pid + 3}\n" in status, "the case: a thread id, not the main PID"
    assert (box.fs / f"proc/{pid + 3}/comm").read_text() == "audio-thread\n", "and not the program's name"
    assert _read(box, CARD) == f"held|{pid}|c p|"
    assert _read(box, PORT) == f"held|{pid}|"


def test_free_needs_every_substream_closed(tmp_path):
    box = Box(tmp_path, "off")
    assert _read(box, CARD) == "free|||"
    assert _read(box, PORT) == "free||"
    pid = box.machine()["cam"]["pid"]
    # one open substream among closed ones, also the second one of a stream
    box.put("proc/asound/card1/pcm0p/sub1/status", f"state: PREPARED\nowner_pid   : {pid + 3}\n")
    assert _read(box, CARD) == f"held|{pid}|p|"


@pytest.mark.parametrize("knob, why", [
    ("owner-exits", "the process of task"), ("status-gone-c", "is unreadable"), ("status-gone-p", "is unreadable"),
    ("status-odd-p", "unknown format"), ("status-noowner-c", "names no owner_pid"),
])
def test_an_unreadable_card_is_never_free(tmp_path, knob, why):
    box = Box(tmp_path)
    out = _read(box, CARD, [knob])
    assert out.startswith("unread|") and why in out, out


@pytest.mark.parametrize("edit, why", [
    (lambda b: (b.fs / "proc/asound/card1/id").write_text("XYZ\n"), "0 sound cards"),
    (lambda b: (b.fs / "proc/asound/card0/id").write_text("HID\n"), "2 sound cards"),
    (lambda b: (b.fs / "proc/asound/card0/id").unlink(), "id is unreadable"),
    (lambda b: b.put("proc/asound/card1/pcm1x/sub0/status", "closed\n"), "no playback or capture stream"),
    (lambda b: (b.fs / "proc/asound/card1/pcm1p").mkdir(), "has no substream"),
    (lambda b: b.put("proc/asound/card1/pcm0p/sub1/status", ""), "unknown format"),
    (lambda b: b.put("proc/asound/card1/pcm0p/sub1/status", "closed\nstate: RUNNING\n"), "unknown format"),
    (lambda b: b.put("proc/asound/card1/pcm0p/sub1/status", "state: OPEN\nowner_pid   : 0\n"), "names no owner_pid"),
    (lambda b: b.put("proc/asound/card1/pcm0p/sub1/status", "state: OPEN\nowner_pid   : x\n"), "names no owner_pid"),
])
def test_an_odd_card_is_never_free(tmp_path, edit, why):
    box = Box(tmp_path, "off")
    edit(box)
    out = _read(box, CARD)
    assert out.startswith("unread|") and why in out, out


@pytest.mark.parametrize("knob, why", [
    ("ss-fails", "ss failed"), ("ss-noheader", "no header"), ("ss-noproc", "names no process"),
])
def test_an_unreadable_port_is_never_free(tmp_path, knob, why):
    out = _read(Box(tmp_path), PORT, [knob])
    assert out.startswith("unread|") and why in out, out


def test_ss_rows_are_checked():
    head = "State  Recv-Q Send-Q Local Address:Port Peer Address:PortProcess\n"
    row = 'UNCONN 0 0 [::]:6980 [::]:* users:(("a b",pid=12,fd=3),("c",pid=34,fd=5))\n'
    show = '\necho "$_cic_rows|$_cic_rows_pids"'
    assert _bash(f'_cic_port_rows "$1" 6980{show}', head + row).stdout == "1|12 34\n"
    for bad in ("", row, head + row.replace("6980", "16980"), head + "UNCONN 0 0 *:6980 *:*\n"):
        assert _bash('_cic_port_rows "$1" 6980', bad).returncode == 1, bad


def test_a_process_has_gone_only_when_that_is_proven(tmp_path):
    box = Box(tmp_path)
    pid = box.machine()["cam"]["pid"]
    ask = '_cic_gone {0} {1} && echo gone || echo no'
    assert _read(box, f"_cic_start {pid}") == str(1000 + pid)
    assert _read(box, ask.format(pid, 1000 + pid)) == "no"
    assert _read(box, ask.format(pid, 1)) == "gone", "the PID was reused by another process"
    assert _read(box, ask.format(987654, 5)) == "gone"
    assert _read(box, ask.format(0, 0)) == "gone"
    (box.fs / f"proc/{pid}/stat").write_text("odd")
    r = box.lib(f'_cic_gone {pid} 1 && echo gone || echo no').strip()
    assert r == "no", "there, but it cannot be identified"
    (box.fs / "proc/uptime").unlink()
    assert box.lib("_cic_gone 987654 5 && echo gone || echo no").strip() == "no", "no readable /proc"


# --- verify-device (bc) ------------------------------------------------------------------------------------

def _gather(box, knobs=()):
    r = box.run(box.lib("cambox_intercom_gather_remote_snippet"), knobs)
    assert r.returncode == 0, r.stderr
    return r.stdout


def _verdict(block, mode, cam="cam7"):
    r = _bash('cambox_intercom_verdict "$1" "$2" "$3"', block, mode, cam)
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


def test_verify_passes_an_in_program_box_with_no_service_installed(tmp_path):
    box = Box(tmp_path)
    block = _gather(box)
    assert "IC_SVC=not-found/inactive/none/0" in block
    assert _verdict(block, "in-program") == "ok"
    assert box.calls() == [] and box.calls("mount") == [], "the gather only reads"
    assert "FAIL" in _verdict(block, "off")


def test_verify_passes_an_off_box_and_a_disabled_installed_service(tmp_path):
    box = Box(tmp_path, "service")
    assert box.switch("off").returncode == 0
    block = _gather(box)
    assert "IC_SVC=loaded/inactive/disabled/0" in block
    assert _verdict(block, "off") == "ok"


def test_verify_fails_service_without_its_pinned_package_whatever_the_box_says(tmp_path):
    good = _gather(Box(tmp_path, "service"))
    for block in (good, ""):
        assert _verdict(block, "service") == f"FAIL: {NO_PACKAGE} (bin)"
    out = _verdict(good, "in-program")
    for text in ("does not match the mode", "the loaded camera-box", "the running camera-box",
                 "absent, or disabled and inactive", "only owner of the card", "only owner of UDP 6980"):
        assert text in out, out


@pytest.mark.parametrize("change, why", [
    ("take(m['cam']['pid'], ())\nm['port'] = spawn('other', {'A': '1'})", "only owner of UDP 6980"),
    ("m['c'] = spawn('other', {'A': '1'})", "only owner of the card"),
    ("m['c'] = 0", "only owner of the card"),
    ("m['port'] = 0", "only owner of UDP 6980"),
    ("m['cam'].update(active='activating', sub='auto-restart', pid=0)", "could not be read"),
    ("m['svc'].update(active='activating', sub='auto-restart')", "absent, or disabled and inactive"),
    ("m['svc'].update(loaded=True, enabled=True)", "absent, or disabled and inactive"),
    ("m['loaded']['CAMERA_BOX_INTERCOM'] = 'off'", "the loaded camera-box"),
    ("m['procs'][str(m['cam']['pid'])]['env']['CAMERA_BOX_INTERCOM'] = 'off'", "the running camera-box"),
])
def test_verify_fails_every_drift_of_an_in_program_box(tmp_path, change, why):
    box = Box(tmp_path)
    box.sim(change)
    out = _verdict(_gather(box), "in-program")
    assert "FAIL: " in out and why in out, out


@pytest.mark.parametrize("knob", ["owner-exits", "ss-fails", "svc-unread", "cam-unread", "loaded-unread", "status-odd-c"])
def test_verify_fails_an_unreadable_fact(tmp_path, knob):
    out = _verdict(_gather(Box(tmp_path), [knob]), "in-program")
    assert out.startswith("FAIL: ") and "could not be read" in out, out


def test_verify_fails_a_cut_block_and_a_missing_declaration(tmp_path):
    block = _gather(Box(tmp_path))
    lines = block.splitlines()
    for i in range(len(lines)):
        if not lines[i].endswith("_WHY="):
            assert "could not be read" in _verdict("\n".join(lines[:i] + lines[i + 1:]), "in-program"), lines[i]
    assert "IC_END could not be read" in _verdict("\n".join(lines[:-1]), "in-program")
    assert "no valid intercom mode" in _verdict(block, "")


def test_verify_accepts_the_rigs_stop_on_cam2_only(tmp_path):
    box = Box(tmp_path, rig=True)
    painter = "m['c'] = m['p'] = spawn('frame-probe', {'A': '1'})"
    box.sim(painter)
    block = _gather(box)
    assert _verdict(block, "in-program", "cam2") == "ok-rig"
    assert "another drop-in sets CAMERA_BOX_INTERCOM" in _verdict(block, "in-program", "cam7")
    # the drop-in is there, but camera-box was never restarted onto it
    (tmp_path / "b").mkdir()
    stale = Box(tmp_path / "b")
    stale.put(RIG_DROPIN[1:], "[Service]\nEnvironment=CAMERA_BOX_INTERCOM=off\n")
    out = _verdict(_gather(stale), "in-program", "cam2")
    assert "the running camera-box" in out and "still holds" in out, out


def _bc_block():
    s = VERIFY.read_text()
    start = s.index("\n# (bc) the declared")
    return s[start:s.index("\n# (", start + 10)]


def _run_bc(tmp_path, block, rc=0, pre=""):
    """Run the real (bc) block. BLOCK is one gather output, or a list: read k gets item k (the last
    one repeats), and RC the same. Every `sleep` is logged to tmp_path/sleeps, never slept."""
    blocks = block if isinstance(block, list) else [block]
    rcs = rc if isinstance(rc, list) else [rc]
    for i, b in enumerate(blocks):
        (tmp_path / f"block.{i + 1}").write_text(b)
    (tmp_path / "sleeps").write_text("")
    # HERE/.. must be a tree: verify reads the test-build declaration there
    root = tmp_path / "tree"
    (root / "scripts").mkdir(parents=True, exist_ok=True)
    # the read count lives in a file: the reads run inside command substitutions
    (tmp_path / "reads").write_text("0")
    stub = (f'ssh_box() {{ _bc_n=$(( $(cat "{tmp_path}/reads") + 1 )); echo "$_bc_n" > "{tmp_path}/reads";'
            f' _i=$(( _bc_n < {len(blocks)} ? _bc_n : {len(blocks)} ));'
            f' _r=({" ".join(map(str, rcs))}); cat "{tmp_path}/block.$_i";'
            f' return "${{_r[$(( _bc_n <= {len(rcs)} ? _bc_n - 1 : {len(rcs)} - 1 ))]}}"; }}\n'
            f'sleep() {{ echo "$*" >> "{tmp_path}/sleeps"; }}\n')
    return _bash(f'. "{REPO}/scripts/lib/cambox-intercom-release.sh"\nHERE="{root}/scripts"\nCAMERA_NAME=cam2\n'
                 'ok() { echo "OK $1"; }\nfail() { echo "FAIL $1"; }\n' + stub
                 # the box under grade is an in-program one; PRE may override it (no real camera is, since 17.12.2026)
                 + 'cambox_intercom_mode() { echo in-program; }\n' + f'{pre}\n' + _bc_block())


def _sleeps(tmp_path):
    return (tmp_path / "sleeps").read_text().split()


def _bad_block(tmp_path, name, change):
    d = tmp_path / name
    d.mkdir()
    box = Box(d)
    box.sim(change)
    return _gather(box)


def test_bc_passes_a_box_that_recovers_within_the_retry(tmp_path):
    # Review 1566 (yellow 2): a self-heal re-open, the 2 s restart or a DNS wait is a short gap
    (tmp_path / "good").mkdir()
    good = _gather(Box(tmp_path / "good"))
    waiting = _bad_block(tmp_path, "waiting", "m['c'] = m['p'] = m['port'] = 0")
    r = _run_bc(tmp_path, [waiting, good])
    assert r.returncode == 0 and r.stdout.startswith("OK intercom mode in-program:"), r.stdout
    assert "read 2 of 3" in r.stdout and "FAIL" not in r.stdout
    assert _sleeps(tmp_path) == ["3"]
    r = _run_bc(tmp_path, ["", good], rc=[255, 0])
    assert r.stdout.startswith("OK intercom mode in-program:") and "read 2 of 3" in r.stdout, r.stdout


def test_bc_fails_a_box_that_stays_wrong_and_reports_every_read(tmp_path):
    waiting = _bad_block(tmp_path, "waiting", "m['c'] = m['p'] = m['port'] = 0")
    other = _bad_block(tmp_path, "other", "m['port'] = spawn('other', {'A': '1'})")
    r = _run_bc(tmp_path, [waiting, other, waiting])
    lines = r.stdout.splitlines()
    assert all(ln.startswith("FAIL ") for ln in lines), r.stdout
    assert _sleeps(tmp_path) == ["3", "3"], "3 reads over about 6 s"
    for k in (1, 2, 3):
        assert sum(f"read {k} of 3:" in ln for ln in lines) == 1, r.stdout
    assert "only owner of UDP 6980; it is held" in next(ln for ln in lines if "read 2 of 3:" in ln)
    assert "not steadily running" in r.stdout
    r = _run_bc(tmp_path, "", rc=255)
    assert r.stdout.startswith("FAIL could not read the intercom state (ssh rc=255") and _sleeps(tmp_path) == ["3", "3"]


def test_bc_never_retries_a_refused_mode(tmp_path):
    (tmp_path / "good").mkdir()
    good = _gather(Box(tmp_path / "good"))
    for pre in ("cambox_intercom_mode() { echo service; }", "cambox_intercom_mode() { return 1; }"):
        r = _run_bc(tmp_path, good, pre=pre)
        assert r.stdout.startswith("FAIL") and _sleeps(tmp_path) == [], (pre, r.stdout)


def test_verify_device_documents_places_and_runs_bc(tmp_path):
    s = VERIFY.read_text()
    assert "#   (bc) " in s[:s.index("set -euo pipefail")]
    usage = s[s.index("usage()"):]
    assert "(bc)" in usage[:usage.index("\nEOF")]
    assert s.index("\n# (ak) ") < s.index("\n# (bc) ") < s.index("\n# (bb) ") < s.rindex("# (q) .bak cruft drift")
    assert 'warn "' not in _bc_block()
    (tmp_path / "box").mkdir()
    good = _gather(Box(tmp_path / "box"))
    r = _run_bc(tmp_path, good)
    assert r.returncode == 0 and r.stdout.startswith("OK intercom mode in-program:") and "TEST BUILD" not in r.stdout
    assert _run_bc(tmp_path, "", rc=255).stdout.startswith("FAIL could not read the intercom state (ssh rc=255")
    assert "could not be read" in _run_bc(tmp_path, "IC_DROPIN=__ABSENT__\n").stdout
    r = _run_bc(tmp_path, good, pre="cambox_intercom_mode() { echo service; }")
    assert r.stdout.startswith("FAIL intercom mode service:") and NO_PACKAGE in r.stdout
    assert (tmp_path / "reads").read_text().strip() == "0", "nothing to grade against: the box is not read"
    r = _run_bc(tmp_path, good, pre="cambox_intercom_mode() { echo refused >&2; return 1; }")
    assert r.returncode == 0 and r.stdout.startswith("FAIL intercom mode <none>: no valid intercom mode")


def test_verify_names_a_declared_test_build_and_fails_a_bad_one(tmp_path):
    (tmp_path / "box").mkdir()
    good = _gather(Box(tmp_path / "box"))
    (tmp_path / "tree" / "scripts").mkdir(parents=True)
    pin = tmp_path / "tree" / "scripts" / "cambox-intercom-test-build.pin"
    text = ("INTERCOM_CAMBOX_TEST_CAMERA=cam2\nINTERCOM_CAMBOX_TEST_RUN_ID=123\n"
            f"INTERCOM_CAMBOX_TEST_COMMIT={'a' * 40}\nINTERCOM_CAMBOX_TEST_SHA256={'b' * 64}\n")
    pin.write_text(text)
    r = _run_bc(tmp_path, good)
    assert r.stdout.startswith("OK") and f"TEST BUILD declared for cam2 only, not a release: intercom run 123, commit {'a' * 40}" in r.stdout
    r = _run_bc(tmp_path, good, pre="cambox_intercom_mode() { echo service; }")
    assert r.stdout.startswith("FAIL") and "TEST BUILD declared for cam2" in r.stdout
    assert "TEST BUILD" not in _run_bc(tmp_path, good, pre="CAMERA_NAME=cam5").stdout
    pin.write_text(text.replace("a" * 40, "a" * 7))
    r = _run_bc(tmp_path, good)
    assert "FAIL the intercom TEST build declaration is not valid" in r.stdout and "no full source commit" in r.stderr


# --- setup-device and the CLI --------------------------------------------------------------------------------

def test_setup_device_decides_before_its_first_write_and_applies_in_step_7():
    s = SETUP.read_text()
    code = "\n".join(ln for ln in s.splitlines() if not ln.lstrip().startswith("#"))
    mode = code.index('CAMBOX_INTERCOM_MODE="$(cambox_intercom_mode "$CAMERA_NAME")"')
    pre = code.index('cambox_intercom_setup_precheck "$CAMBOX_INTERCOM_MODE"')
    assert mode < pre < code.index("\nensure_root_writable\n")
    step7 = s[s.index("# STEP 7: Create systemd service"):s.index("# STEP 8")]
    call = step7.index('cambox_intercom_provision "$CAMERA_NAME"')
    assert call < step7.index("systemctl daemon-reload", call)
    assert "systemctl restart vcapture" not in step7 and "systemctl start" not in step7


def _run_setup_gate(tmp_path, modes, knobs=(), start="in-program", here=REPO / "scripts"):
    s = SETUP.read_text()
    a = s.index('CAMBOX_INTERCOM_MODE="$(')
    block = s[a:s.index("\n\n", a)]
    box = Box(tmp_path, start)
    env = {**box.env(knobs), "CAMBOX_INTERCOM_FS": str(box.fs), "TABLE": modes}
    body = (f'set -euo pipefail\n. "{REPO}/scripts/lib/cambox-intercom-switch.sh"\n'
            '_cambox_intercom_known() { if [ "${1-}" = table ]; then printf "%s\\n" "$TABLE"; else echo "cam1 cam7"; fi; }\n'
            f'fail() {{ echo "FAIL: $1" >&2; exit 1; }}\nCAMERA_NAME=cam7\nHERE="{here}"\n')
    r = subprocess.run(["/bin/bash", "-c", body + block + "\necho GATE-PASSED\n"],
                       env=env, capture_output=True, text=True, timeout=60)
    assert box.calls() == [] and box.calls("mount") == []
    return r


@pytest.mark.parametrize("modes, why", [
    ("cam1 off", "has no entry for cam7"), ("cam1 off\ncam7 yes", "gives cam7 'yes'"),
    ("cam1 off\ncam7 off\ncam7 off", "duplicate entry for cam7"),
])
def test_setup_refuses_a_bad_mode_before_any_write(tmp_path, modes, why):
    r = _run_setup_gate(tmp_path, modes)
    assert r.returncode == 1 and "GATE-PASSED" not in r.stdout and why in r.stderr and "FAIL:" in r.stderr, r.stderr


def test_setup_takes_a_service_camera_only_with_its_pinned_release(tmp_path):
    """Stage 2: the precheck finds the pinned build in the tree (no network), before any write."""
    (tmp_path / "ok").mkdir()
    r = _run_setup_gate(tmp_path / "ok", "cam1 off\ncam7 service")
    assert r.returncode == 0 and r.stdout == "GATE-PASSED\n", r.stderr
    tree = tmp_path / "tree" / "scripts"
    tree.mkdir(parents=True)
    (tmp_path / "bare").mkdir()
    r = _run_setup_gate(tmp_path / "bare", "cam1 off\ncam7 service", here=tree)
    assert r.returncode == 1 and "GATE-PASSED" not in r.stdout and "cambox-intercom-release.pin" in r.stderr, r.stderr
    assert "cannot be applied by setup" in r.stderr


def test_setup_accepts_in_program_and_off_but_never_with_a_running_service(tmp_path):
    for i, (modes, start, knobs, why) in enumerate([
            ("cam1 off\ncam7 in-program", "in-program", (), None), ("cam1 off\ncam7 off", "in-program", (), None),
            ("cam1 off\ncam7 in-program", "service", (), "runs on this box"),
            ("cam1 off\ncam7 in-program", "in-program", ("svc-unread",), "is unreadable")]):
        d = tmp_path / str(i)
        d.mkdir()
        r = _run_setup_gate(d, modes, knobs, start)
        if why is None:
            assert r.returncode == 0 and r.stdout == "GATE-PASSED\n", r.stderr
        else:
            assert r.returncode == 1 and why in r.stderr, r.stderr


def test_setups_provision_of_an_in_program_camera_changes_nothing(tmp_path):
    box = Box(tmp_path, name="CAM2")  # a camera declared in-program (none is today, so the mode is given here)
    (box.state / "root").write_text("rw\n")
    before = box.files()
    r = subprocess.run(["/bin/bash", "-c", f'set -euo pipefail\n. "{REPO}/scripts/lib/cambox-intercom-switch.sh"\n'
                        "cambox_intercom_mode() { echo in-program; }\n"
                        "cambox_intercom_provision cam2"], capture_output=True, text=True, timeout=60,
                       env={**box.env(), "PATH": f"{box.stub}:/usr/bin:/bin", "CAMBOX_INTERCOM_FS": str(box.fs)})
    assert r.returncode == 0 and "OK intercom mode in-program (provision)" in r.stdout, r.stderr
    assert box.files() == before and box.calls() == [] and box.calls("mount") == []
    assert [ln for ln in box.log() if re.match(r"(cp|mv|rm|mkdir|chmod) ", ln)] == []


def test_the_cli_only_prints(tmp_path):
    log = tmp_path / "log"
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for tool in ("ssh", "scp", "sshpass", "sftp", "rsync", "curl", "ping", "gh", "nc", "systemctl", "mount"):
        (bin_dir / tool).write_text(f'#!/bin/sh\necho "{tool} $*" >> "{log}"\nexit 1\n')
        (bin_dir / tool).chmod(0o755)

    def cli(*args):
        return subprocess.run([str(CLI), *args], capture_output=True, text=True, timeout=60,
                              env={"PATH": f"{bin_dir}:/usr/bin:/bin", "HOME": str(tmp_path)})
    plan = cli("CAM2")
    assert plan.returncode == 0 and "cam2: the declared intercom mode is service" in plan.stdout
    assert "contacted no camera" in plan.stdout and "_cic_main" not in plan.stdout
    assert cli("--mode", "cam2").stdout == "service\n"
    # a service camera's program goes only through the deploy; an in-program one's printing is in the stage 2 tests
    program = cli("--program", "cam2")
    assert program.returncode == 2 and program.stdout == "" and "cambox-intercom-deploy.sh --plan --box cam2" in program.stderr
    for bad in (["cam9"], ["--program", "cam9"], ["--mode", "strih-snv"]):
        r = cli(*bad)
        assert r.returncode == 1 and r.stdout == "", bad
    assert cli().returncode == 2 and cli("--apply", "cam7").returncode == 2 and cli("--help").returncode == 0
    assert not log.exists(), log.read_text()


def test_no_camera_gets_hubs_addresses_or_priorities_from_here():
    """Stage 2 writes ONE hub name into the service config: the same `strih.lan` camera-box's own
    in-program intercom targets (setup-device's config.toml). No address, no hub list, no priority
    or CPU set is typed here; the status page binds the loopback only."""
    for f in [CLI, *(REPO / "scripts" / "lib").glob("cambox-intercom*.sh")]:
        text = f.read_text()
        addrs = set(re.findall(r"\b\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}\b", text))
        assert addrs <= {"127.0.0.1"}, (f.name, addrs)
        code = [ln for ln in text.splitlines() if not ln.lstrip().startswith("#")]
        strih = [ln for ln in code if "strih" in ln]
        assert strih == (['CAMBOX_INTERCOM_HUB="strih.lan"'] if f == LIB else []), (f.name, strih)
        assert not re.search(r"Nice=\s*-?\d", text), f.name
        for word in ("hubs =", "CPUAffinity", "latency ="):
            assert word not in text, (f.name, word)
    target = re.search(r'(?m)^\[intercom\]\n(?:.*\n)*?target = "([^"]+)"$', SETUP.read_text()).group(1)
    assert target == "strih.lan" and _bash('printf %s "$CAMBOX_INTERCOM_HUB"').stdout == target


def test_the_rule_is_path_scoped_and_has_a_router_entry():
    text = RULE.read_text()
    assert text.startswith("---\npaths:\n") and "## Router entry" in text and "Stage 2" in text
    assert "not steadily running" in text and "unplugged" not in text
    ro = (REPO / ".claude/rules/ro-window.md").read_text().split("---")[1]
    assert "  - scripts/lib/cambox-intercom-switch.sh\n" in ro
    head = VERIFY.read_text()[:VERIFY.read_text().index("set -euo pipefail")]
    assert "not steadily running" in head
    assert not re.search(r"\b\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}\b", text)
    for path in re.findall(r'(?m)^  - "?([^"\n*]+)"?$', text.split("---")[1]):
        assert (REPO / path).exists() or path.endswith(".pin"), path
