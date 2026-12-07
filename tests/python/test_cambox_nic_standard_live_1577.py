"""Issue 1577 round 3: dstack's NIC standard onto ONE live cambox, the remote program
(scripts/lib/cambox-nic-standard-live.sh) and the cambox install it shares with setup-device STEP 14.

The program runs on the issue-1407 fake read-only box with dstack's REAL pinned setter and checker over a
fake sysfs and the stateful fake ethtool (cambox_nic_standard_fakes_1577). The invariants:
- every file is written inside ONE rw window, closed by the verified close, and the root reads ro after;
- dstack's setter runs only AFTER that close returned, and never when the close or the install failed;
- --plan writes nothing on the root and changes no NIC;
- the read-back is dstack's own checker with the cambox --no-dante list.
"""
import json
import os
import signal
import subprocess
import sys
from pathlib import Path


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import cambox_nic_standard_fakes_1577 as C  # noqa: E402
import nic_standard_fakes_1577 as F  # noqa: E402
import ro_window_fakes_1407 as R  # noqa: E402

LIB = F.LIB
SETUP = F.REPO / "scripts" / "setup-device.sh"


def _box(tmp_path, **kw):
    box = C.LiveBox(tmp_path / "box", **kw)
    stage = C.make_stage(tmp_path / "stage")
    return box, stage


def _apply(box, stage, **env):
    return box.run(C.program("apply", stage), **env)


def _mount_lines(box):
    return [ln for ln in box.log() if ln.startswith("mount ")]


# ---- apply: one window, then the setter, then dstack's checker ------------------------------------------

def test_apply_installs_inside_one_verified_window_then_sets_and_reads_back(tmp_path):
    box, stage = _box(tmp_path)
    r = _apply(box, stage)
    assert r.returncode == 0, r.stdout + r.stderr
    out = r.stdout
    assert "PLAN (cam7): root ro; onboard ports enp1s0,enp2s0 (passed as --no-dante); to write: dstack-files launcher udev-rule routable-hook" in out
    log = box.log()
    mounts = _mount_lines(box)
    assert len(mounts) == 2 and "remount,rw" in mounts[0] and "remount,ro" in mounts[1], mounts
    rw, ro = log.index(mounts[0]), log.index(mounts[1])
    writes = [i for i, ln in enumerate(log) if ln.startswith(("mv ", "rm "))]
    assert writes and all(rw < i < ro for i in writes), log
    assert box.root() == "ro"
    # dstack's setter ran after the close: EEE off everywhere, the onboard port keeps its negotiated pause,
    # the USB camera link (not --no-dante) gets pause off
    nics = box.nics()
    assert {n: v["eee"] for n, v in nics.items()} == {"enp1s0": "disabled", "enp2s0": "disabled",
                                                       "enx001122": "disabled"}, nics
    assert nics["enp1s0"]["pause"] == nics["enp2s0"]["pause"] == ["on", "on"], nics
    assert nics["enx001122"]["pause"] == ["off", "off"], nics
    assert out.index("OK: [issue 1577] the files are in place on cam7 and its root reads read-only") \
        < out.index("WARNING: [issue 1577] dstack's setter now runs on cam7") \
        < out.index("  nic-standard (plan): ") < out.rindex("  nic-standard: ") < out.index("READBACK enp1s0 (ethtool -a):")
    assert "READBACK enp2s0 (ethtool -a):" in out and "READBACK enx001122" not in out
    assert "OK: [issue 1577] cam7 reads dstack's standard: dstack pinned standard+checker+setter=1 launcher=1 udev-add-rule=1 checker exit=0" in out
    # the installed launcher is the cambox one, the hook is the routable hook, the rule is in place
    assert "--no-dante" in Path(box.env()["NIC_STANDARD_APPLIER"]).read_text()
    assert box.hook().read_text() == "#!/bin/bash\n# dstack's NIC standard (issue 1577) on this cambox, whenever an interface becomes routable.\n" \
        "/usr/local/sbin/nic-standard-apply || true\n"
    assert oct(box.hook().stat().st_mode & 0o777) == "0o755"


def test_a_rerun_on_a_box_already_in_the_standard_opens_no_window(tmp_path):
    box, stage = _box(tmp_path)
    assert _apply(box, stage).returncode == 0
    before = len(box.log())
    r = _apply(box, stage)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "to write: nothing" in r.stdout and "dstack's checker now exit 0" in r.stdout
    assert [ln for ln in box.log()[before:] if ln.startswith(("mount ", "mv ", "rm "))] == []
    assert box.root() == "ro"


def test_a_writable_root_is_forced_back_read_only_even_with_nothing_to_write(tmp_path):
    box, stage = _box(tmp_path)
    assert _apply(box, stage).returncode == 0
    (box.state / "root").write_text("rw\n")
    r = _apply(box, stage)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "root rw;" in r.stdout and box.root() == "ro"


def test_the_retired_eee_rule_is_removed_inside_the_window(tmp_path):
    box, stage = _box(tmp_path)
    assert _apply(box, stage).returncode == 0
    legacy = Path(box.env()["NIC_STANDARD_LEGACY_UDEV_RULE"])
    legacy.write_text("# the issue-1234 rule\n")
    r = _apply(box, stage)
    assert r.returncode == 0 and "to write: retired-eee-rule" in r.stdout, r.stdout + r.stderr
    assert not legacy.exists() and box.root() == "ro"


def test_an_old_routable_hook_is_rewritten(tmp_path):
    """The live boxes still carry the issue-1234 hook (`--set-eee ... eee off`, `-A rx on tx on`)."""
    box, stage = _box(tmp_path)
    box.hook().parent.mkdir(parents=True)
    box.hook().write_text("#!/bin/bash\nethtool --set-eee enp1s0 eee off\nethtool -A enp1s0 rx on tx on\n")
    box.hook().chmod(0o755)
    r = _apply(box, stage)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "ethtool -A" not in box.hook().read_text() and "nic-standard-apply || true" in box.hook().read_text()



# ---- a lost ssh session or a signal never leaves the window open, never runs the setter under it ---------

def test_a_lost_session_ends_nothing_the_program_finishes_into_its_run_log(tmp_path):
    """The setter may reset the very link the ssh session rides: the camera hangs up and the pipe is gone."""
    box, stage = _box(tmp_path)
    p = subprocess.Popen(["/bin/bash", "-s"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                         stderr=subprocess.PIPE, env=box.env(), start_new_session=True)
    p.stdin.write(C.program("apply", stage).encode())
    p.stdin.close()
    first = b""
    while b"this run's output is also in" not in first:
        line = p.stdout.readline()
        assert line, first
        first += line
    p.stdout.close()
    p.stderr.close()
    os.killpg(p.pid, signal.SIGHUP)
    assert p.wait(timeout=120) == 0
    logs = list(box.state.glob("nic-standard-apply.*.log"))
    assert len(logs) == 1, logs
    text = logs[0].read_text()
    assert "OK: [issue 1577] cam7 reads dstack's standard" in text, text
    assert box.root() == "ro" and box.nics()["enp1s0"]["eee"] == "disabled"


def test_a_term_inside_the_window_closes_it_and_never_runs_the_setter(tmp_path):
    box, stage = _box(tmp_path, ethtool=False)
    r = _apply(box, stage, FAKE_APT_SIGNAL="TERM")
    assert r.returncode != 0, r.stdout + r.stderr
    assert box.root() == "ro" and "remount,ro" in _mount_lines(box)[-1], box.log()
    assert box.sets() == [] and "nic-standard (plan)" not in r.stdout


def test_a_hangup_inside_the_window_is_ignored_and_the_apply_completes(tmp_path):
    box, stage = _box(tmp_path, ethtool=False)
    r = _apply(box, stage, FAKE_APT_SIGNAL="HUP")
    assert r.returncode == 0, r.stdout + r.stderr
    assert box.root() == "ro" and "cam7 reads dstack's standard" in r.stdout


def test_the_read_back_waits_for_a_setter_the_routable_hook_fired(tmp_path):
    box, stage = _box(tmp_path)
    r = _apply(box, stage, FAKE_SETTER_BUSY="1")
    assert r.returncode == 0, r.stdout + r.stderr
    log = box.log()
    pg = [i for i, ln in enumerate(log) if ln.startswith("pgrep -f nic-standard-apply[.]py")]
    assert len(pg) == 2, log
    assert "a dstack setter still runs" not in r.stdout
    r = _apply(box, stage, FAKE_SETTER_BUSY="99")
    assert "WARNING: [issue 1577] a dstack setter still runs on cam7 after 2 s" in r.stdout, r.stdout
    assert r.stdout.index("a dstack setter still runs") < r.stdout.index("READBACK enp1s0")

# ---- ethtool: installed inside the window, apt never reads the program --------------------------------

def test_a_box_without_ethtool_gets_it_inside_the_window_and_apt_reads_no_stdin(tmp_path):
    box, stage = _box(tmp_path, ethtool=False)
    r = _apply(box, stage)
    assert r.returncode == 0, r.stdout + r.stderr
    log = box.log()
    apt = [ln for ln in log if ln.startswith("apt-get install")]
    assert apt == ["apt-get install -y -qq ethtool --no-upgrade root=rw stdin=0"], log
    assert "to write: ethtool dstack-files" in r.stdout
    assert box.nics()["enp1s0"]["eee"] == "disabled"


def test_a_failed_ethtool_install_closes_the_window_and_never_runs_the_setter(tmp_path):
    box, stage = _box(tmp_path, ethtool=False)
    r = _apply(box, stage, FAKE_APT_RC="100")
    assert r.returncode == 1, r.stdout + r.stderr
    assert "ethtool could not be installed" in r.stderr
    assert "the cambox NIC-standard install failed on cam7" in r.stderr
    assert box.root() == "ro" and "remount,ro" in _mount_lines(box)[-1]
    assert box.sets() == [] and "nic-standard (plan)" not in r.stdout


def test_a_root_that_stays_writable_fails_by_name_and_never_runs_the_setter(tmp_path):
    box, stage = _box(tmp_path)
    r = _apply(box, stage, FAKE_RO_FAIL="1")
    assert r.returncode == 1, r.stdout + r.stderr
    assert "FAIL: [issue 1577] cam7's root is NOT read-only" in r.stderr
    assert "dstack's setter was NOT run" in r.stderr
    assert "systemd-journal[76355]" in r.stderr or "76355" in r.stderr
    assert box.sets() == [] and "nic-standard (plan)" not in r.stdout


def test_a_refused_rw_remount_writes_nothing(tmp_path):
    box, stage = _box(tmp_path)
    r = _apply(box, stage, FAKE_RW_FAIL="1")
    assert r.returncode == 1 and "could not remount / read-write on cam7 -- nothing was written" in r.stderr
    assert box.installed() == [] and box.sets() == []


def test_staged_bytes_that_are_not_the_pin_are_refused_before_any_mount(tmp_path):
    box, stage = _box(tmp_path)
    tag = F.pin_value("DSTACK_NIC_STANDARD_TAG")
    (stage / "dstack-release" / tag / "nic-standard-apply.py").write_text("print('other setter')\n")
    r = _apply(box, stage)
    assert r.returncode == 1 and "do not carry the pinned sha256" in r.stderr, r.stderr
    assert _mount_lines(box) == [] and box.installed() == [] and box.sets() == []


def test_a_port_that_does_not_come_back_up_fails_by_name(tmp_path):
    box, stage = _box(tmp_path)
    r = _apply(box, stage, FAKE_LINK_DOWN="enp1s0")
    assert r.returncode == 1, r.stdout + r.stderr
    assert "FAIL: [issue 1577] enp1s0 on cam7 was up before dstack's setter and is not up 2 s after it (operstate down)" in r.stderr
    assert box.root() == "ro"


def test_a_nic_the_setter_cannot_set_fails_the_read_back(tmp_path):
    box, stage = _box(tmp_path)
    st = json.loads(box.eth_state.read_text())
    st["fail_set"] = ["enx001122"]  # the USB camera link refuses its sets
    box.eth_state.write_text(json.dumps(st))
    r = _apply(box, stage)
    assert r.returncode == 1, r.stdout + r.stderr
    assert "WARNING: nic-standard: a NIC is still outside dstack's standard" in r.stdout
    assert "FAIL: [issue 1577] cam7 is outside dstack's standard after the apply" in r.stderr and "enx001122" in r.stderr


def test_nothing_is_started_while_the_root_is_writable(tmp_path):
    box, stage = _box(tmp_path, ethtool=False)
    assert _apply(box, stage).returncode == 0
    assert R.starts_on_rw(box.log()) == []


# ---- plan: dstack's dry run from the stage, nothing written --------------------------------------------

def test_plan_prints_dstacks_dry_run_and_writes_nothing(tmp_path):
    box, stage = _box(tmp_path)
    r = box.run(C.program("plan", stage))
    assert r.returncode == 0, r.stdout + r.stderr
    assert "  dstack (dry run): " in r.stdout and "OK: [issue 1577] plan only (dry run rc=0) -- nothing was written on cam7" in r.stdout
    assert "WARNING: [issue 1577] --apply changes an UP link on cam7" in r.stdout
    assert _mount_lines(box) == [] and box.installed() == [] and box.sets() == []
    assert box.nics()["enp1s0"]["eee"] == "enabled - inactive"
    # the dry run passed the cambox --no-dante list: the onboard port's negotiated pause is kept
    assert "enp1s0" in r.stdout


def test_plan_without_ethtool_says_apply_installs_it(tmp_path):
    box, stage = _box(tmp_path, ethtool=False)
    r = box.run(C.program("plan", stage))
    assert r.returncode == 0, r.stdout + r.stderr
    assert "NOTE: ethtool is missing on cam7: --apply installs it first" in r.stdout
    assert "the camera needs its apt sources reachable" in r.stdout
    assert [ln for ln in box.log() if ln.startswith(("mount ", "apt-get"))] == []


def test_program_refuses_a_bad_mode_or_a_relative_stage():
    for args in (("other", "/tmp/x"), ("apply", "tmp/x"), ("plan", "")):
        r = subprocess.run(["/bin/bash", "-c", '. "$1"; cambox_nic_standard_program "$2" "$3"', "h", str(C.LIVE_LIB), *args],
                           capture_output=True, text=True)
        assert r.returncode == 1 and r.stdout == "", args


def test_program_parses_and_runs_in_one_function_with_stdin_closed(tmp_path):
    prog = C.program("apply", "/tmp/nic-standard-stage.Ab12Cd")
    assert subprocess.run(["bash", "-n"], input=prog, text=True).returncode == 0
    assert prog.rstrip().endswith("_cns_main </dev/null")
    assert prog.count("remount,rw /") == 1


# ---- the shared install: setup-device STEP 14 and the live apply call ONE function -----------------------

_OLD_OBS_HEREDOC = r'''
mkdir -p "$(dirname "$out")"
cat > "$out" << NICEOF
#!/bin/bash
# dstack's NIC standard (issue 1577) on ${BOX}, whenever an interface becomes routable.
$(nic_standard_hook_cmd)
NICEOF
'''


def test_the_obs_box_hook_is_the_same_writer_byte_identical_to_its_old_heredoc(tmp_path):
    old = tmp_path / "old"
    r = subprocess.run(["bash", "-c", f'set -euo pipefail\n. "{LIB}"\nout="$1"; BOX="$2"\n{_OLD_OBS_HEREDOC}', "h",
                        str(old), "strih-snv"], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    new = subprocess.run(["bash", "-c", f'set -euo pipefail\n. "{LIB}"\nnic_standard_dispatcher_hook_text "$1"', "h",
                          "strih-snv"], capture_output=True, text=True)
    assert new.returncode == 0 and new.stdout.encode() == old.read_bytes()
    base = (F.REPO / "scripts" / "lib" / "obs-box-baseline.sh").read_text()
    assert 'nic_standard_hook_install "${BOX}" || return 1' in base
    assert "NICEOF" not in base and "routable.d/optimize-nic" not in base


_OLD_HEREDOC = r'''
mkdir -p "$(dirname "$out")"
cat > "$out" << NICEOF
#!/bin/bash
# dstack's NIC standard (issue 1577) on this cambox, whenever an interface becomes routable.
$(nic_standard_hook_cmd)
NICEOF
'''


def test_the_hook_text_is_byte_identical_to_the_heredoc_setup_wrote(tmp_path):
    old = tmp_path / "old"
    r = subprocess.run(["bash", "-c", f'set -euo pipefail\n. "{LIB}"\nout="$1"\n{_OLD_HEREDOC}', "h", str(old)],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    new = subprocess.run(["bash", "-c", f'set -euo pipefail\n. "{LIB}"\nnic_standard_dispatcher_hook_text'],
                         capture_output=True, text=True)
    assert new.returncode == 0 and new.stdout.encode() == old.read_bytes()


def test_setup_device_step_14_calls_the_shared_install_and_holds_no_copy():
    s = SETUP.read_text()
    assert s.count('nic_standard_cambox_install "$(_nic_standard_root)" || fail') == 1
    assert s.index("nic_standard_cambox_install") < s.index("nic_standard_apply_now || fail")
    for gone in ("apt-get install -y -qq ethtool", "routable.d/optimize-nic", "NICEOF"):
        assert gone not in s, gone


def test_ensure_ethtool_runs_apt_with_stdin_closed(tmp_path):
    box = C.LiveBox(tmp_path, root="rw", ethtool=False)
    r = subprocess.run(["/bin/bash", "-c", f'set -euo pipefail\nfail() {{ return 1; }}\n. "{LIB}"\nnic_standard_ensure_ethtool'],
                       input="the rest of the program\n", env=box.env(), capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert [ln for ln in box.log() if ln.startswith("apt-get install")] == \
        ["apt-get install -y -qq ethtool --no-upgrade root=rw stdin=0"]
    r = subprocess.run(["/bin/bash", "-c", f'set -euo pipefail\nfail() {{ return 1; }}\n. "{LIB}"\nrc=0; nic_standard_ensure_ethtool || rc=$?; echo "rc=$rc"'],
                       env=box.env(), capture_output=True, text=True)
    assert r.stdout.strip() == "rc=0" and len([ln for ln in box.log() if ln.startswith("apt-get install")]) == 1


def test_cambox_install_names_a_failed_ethtool_install_and_writes_nothing(tmp_path):
    box = C.LiveBox(tmp_path, root="rw", ethtool=False)
    stage = C.make_stage(tmp_path / "stage")
    r = subprocess.run(["/bin/bash", "-c", f'set -euo pipefail\nfail() {{ echo "FAIL: $*" >&2; return 1; }}\n'
                        f'export NIC_STANDARD_URL=file:///nonexistent NIC_STANDARD_CACHE="$1/dstack-release"\n'
                        f'. "{LIB}"\nrc=0; nic_standard_cambox_install "$1" || rc=$?; echo "rc=$rc"', "h", str(stage)],
                       env=box.env(FAKE_APT_RC="100"), capture_output=True, text=True)
    assert r.stdout.strip().endswith("rc=1"), r.stdout + r.stderr
    assert "ethtool could not be installed" in r.stderr and box.installed() == []
