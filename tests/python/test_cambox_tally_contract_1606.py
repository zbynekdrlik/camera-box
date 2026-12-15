"""issue 1606, cambox side: tally v0.1.1's rig-service contract v2 (tally#5) on a camera box.

The release's cambox-tally.service carries `DynamicUser=yes` + `StateDirectory=cambox-tally`. A cambox
runs on a READ-ONLY root where only /tmp /var/log /var/tmp /var/cache /var/spool are tmpfs
(scripts/lib/ro-root.sh), so systemd cannot create /var/lib/private/cambox-tally at start and the unit
would not start at all (.claude/rules/provisioning-scripts.md, the StateDirectory= section). camera-box
installs the release's unit as it is plus ITS drop-in `cambox-tally.service.d/zz-camera-box.conf`:
`StateDirectory=` cleared, the on/off in /run/cambox-tally (RuntimeDirectoryPreserve=yes: an off
survives a restart and a stop/start, a reboot starts it on), and the ExecStart extended with this
camera's machine (its mediabox identity) and `--state-file`. The release's rig_contract.py goes to
/usr/local/lib/camera-box (cambox_tally.py's LIB_DIR). verify-device (be) and the deploy read-back grade
both files by sha256 and the :9247 /api/status answer (contract 2, a state, this camera's machine).
"""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from tally_release_fake_1599 import SERVICE, fake_release_env, sha

REPO = Path(__file__).resolve().parent.parent.parent
LIB = REPO / "scripts/lib/cambox-tally.sh"
RO_ROOT = REPO / "scripts/lib/ro-root.sh"
UNIT = SERVICE["systemd/cambox-tally.service"]
RELEASE_EXEC = "/usr/bin/python3 /usr/local/sbin/cambox-tally --name %l-usb"
DROPIN = "etc/systemd/system/cambox-tally.service.d/zz-camera-box.conf"
CONTRACT = "usr/local/lib/camera-box/rig_contract.py"


def _bash(script, *args, env=None):
    e = dict(os.environ)
    for k in ("CAMBOX_TALLY_WIFI_SSID", "CAMBOX_TALLY_WIFI_PASSWORD", "CAMBOX_TALLY_WIFI_OTA",
              "TALLY_RELEASE_PIN_FILE", "TALLY_RELEASE_URL", "TALLY_RELEASE_CACHE", "TALLY_MACHINE_MANIFEST"):
        e.pop(k, None)
    e.update(env or {})
    return subprocess.run(["bash", "-c", 'set -euo pipefail; . "$1"; shift; ' + script, "h", str(LIB), *args],
                          capture_output=True, text=True, env=e, timeout=60)


def _identity(name):
    out = subprocess.run([sys.executable, "-I", str(REPO / "scripts/mediabox_manifest.py"), "--box", name,
                          "--print", "machine"], capture_output=True, text=True, check=True).stdout
    return json.loads(out)


def _flags(name):
    ident = _identity(name)
    return " ".join(["--machine-name", ident["name"], *(w for a in ident["addresses"]
                                                         for w in ("--machine-address", a))])


def _dropin(tmp_path, unit=UNIT, flags="--machine-name cam3 --machine-address 192.0.2.63"):
    u = tmp_path / "cambox-tally.service"
    u.write_text(unit)
    return _bash('cambox_tally_dropin_text "$1" "$2"', str(u), flags)


# --- the drop-in -----------------------------------------------------------------------------------------------

def test_the_dropin_clears_the_state_dir_keeps_the_state_in_run_and_names_the_machine(tmp_path):
    r = _dropin(tmp_path)
    assert r.returncode == 0, r.stderr
    lines = r.stdout.splitlines()
    assert lines.count("[Service]") == 1
    assert [ln for ln in lines if ln.startswith("StateDirectory=")] == ["StateDirectory="]
    # review of issue 1606: `restart`, never `yes` -- a dir kept across a STOP stays owned by a released
    # dynamic uid another unit can get (systemd.exec); an off survives a restart, a stop/start and a reboot
    # start it on (the persistent state is camera-box#1602's work)
    assert "RuntimeDirectory=cambox-tally" in lines and "RuntimeDirectoryPreserve=restart" in lines
    assert not any(ln.startswith("RuntimeDirectoryPreserve=") and ln != "RuntimeDirectoryPreserve=restart"
                   for ln in lines)
    assert [ln for ln in lines if ln.startswith("ExecStart=")] == [
        "ExecStart=",
        "ExecStart=" + RELEASE_EXEC + " --machine-name cam3 --machine-address 192.0.2.63"
        " --state-file /run/cambox-tally/state.json"]
    assert r.stdout.endswith("\n") and not r.stdout.endswith("\n\n")


def test_the_state_lives_where_the_read_only_root_lets_it_be_written():
    """The reason for the drop-in: /var/lib is on the ro root, /run is a tmpfs."""
    paths = subprocess.run(["bash", "-c", '. "$1"; ro_root_tmpfs_paths', "h", str(RO_ROOT)],
                           capture_output=True, text=True, check=True).stdout.split()
    assert "/var/lib" not in paths and not any(p.startswith("/var/lib/") for p in paths), paths
    r = _bash('printf "%s" "$CAMBOX_TALLY_STATE_FILE"')
    assert r.stdout == "/run/cambox-tally/state.json"


@pytest.mark.parametrize("unit, word", [
    (UNIT.replace("ExecStart=", "#ExecStart="), "exactly one ExecStart= line (found 0"),
    (UNIT + "ExecStart=/bin/true\n", "exactly one ExecStart= line (found 2"),
    (UNIT.replace("--name %l-usb", "--name %l-usb --machine-name other"), "sets --machine-name itself"),
    (UNIT.replace("--name %l-usb", "--name %l-usb --machine-address=192.0.2.1"), "sets --machine-address itself"),
    (UNIT.replace("--name %l-usb", "--name %l-usb --state-file /var/lib/x"), "sets --state-file itself"),
    # review: systemd joins an ExecStart= ending in a backslash with the next line
    (UNIT.replace("--name %l-usb\n", "--name %l-usb \\\n    --glob /dev/ttyUSB*\n"),
     "ExecStart= continues on the next line"),
])
def test_a_unit_the_dropin_cannot_extend_is_refused(tmp_path, unit, word):
    r = _dropin(tmp_path, unit=unit)
    assert r.returncode == 1 and r.stdout == ""
    assert word in r.stderr, r.stderr


@pytest.mark.parametrize("flags", ["", "--machine-name cam3", "--machine-name cam3; reboot",
                                   "--machine-name cam3 --machine-address 192.0.2.63 --state-file /x"])
def test_the_dropin_takes_only_machine_options(tmp_path, flags):
    r = _dropin(tmp_path, flags=flags)
    assert r.returncode == 1 and r.stdout == "" and "are not the machine options" in r.stderr


def test_the_dropin_for_a_camera_is_its_mediabox_identity(tmp_path):
    u = tmp_path / "cambox-tally.service"
    u.write_text(UNIT)
    r = _bash('cambox_tally_dropin_for "$1" cam5 "$2"', str(REPO), str(u))
    assert r.returncode == 0, r.stderr
    assert ("ExecStart=%s %s --state-file /run/cambox-tally/state.json" % (RELEASE_EXEC, _flags("cam5"))) \
        in r.stdout.splitlines()
    r = _bash('cambox_tally_dropin_for "$1" cam99 "$2"', str(REPO), str(u))
    assert r.returncode == 1 and "no machine identity for 'cam99'" in r.stderr


# --- install (setup-device [tally-usb]) ------------------------------------------------------------------------

def _fake_systemctl(tmp_path):
    fake = tmp_path / "bin"
    fake.mkdir()
    (fake / "systemctl").write_text('#!/bin/sh\necho "systemctl $*" >> "$CALLS"\n'
                                    'case "$1" in is-enabled) echo enabled ;; is-active) echo active ;; esac\nexit 0\n')
    (fake / "systemctl").chmod(0o755)
    return fake


PATHS = ('CAMBOX_TALLY_BIN_PATH="$2$CAMBOX_TALLY_BIN_PATH"; CAMBOX_TALLY_SERVICE_PATH="$2$CAMBOX_TALLY_SERVICE_PATH"; '
         'CAMBOX_TALLY_CONTRACT_PATH="$2$CAMBOX_TALLY_CONTRACT_PATH"; CAMBOX_TALLY_DROPIN_PATH="$2$CAMBOX_TALLY_DROPIN_PATH"; ')


def test_install_puts_the_contract_module_and_this_cameras_dropin_then_reloads_and_enables(tmp_path):
    env = fake_release_env(tmp_path)
    fake = _fake_systemctl(tmp_path)
    root = tmp_path / "root"
    e = {**env, "PATH": f"{fake}:{os.environ['PATH']}", "CALLS": str(tmp_path / "calls")}
    r = _bash(PATHS + 'cambox_tally_install "$1" cam3', str(REPO), str(root), env=e)
    assert r.returncode == 0, r.stderr
    contract = root / CONTRACT
    assert contract.read_text() == SERVICE["scripts/rig_contract.py"]
    assert oct(contract.stat().st_mode & 0o777) == "0o644"
    dropin = root / DROPIN
    assert oct(dropin.stat().st_mode & 0o777) == "0o644"
    assert ("ExecStart=%s %s --state-file /run/cambox-tally/state.json" % (RELEASE_EXEC, _flags("cam3"))) \
        in dropin.read_text().splitlines()
    # the release's unit itself stays the release's bytes
    assert (root / "etc/systemd/system/cambox-tally.service").read_text() == UNIT
    assert (tmp_path / "calls").read_text().splitlines() == [
        "systemctl daemon-reload", "systemctl enable cambox-tally", "systemctl is-enabled cambox-tally"]


@pytest.mark.parametrize("name, word", [("", "the camera's name is required"),
                                        ("cam99", "no machine identity for 'cam99'")])
def test_install_without_a_known_camera_writes_nothing(tmp_path, name, word):
    env = fake_release_env(tmp_path)
    fake = _fake_systemctl(tmp_path)
    root = tmp_path / "root"
    e = {**env, "PATH": f"{fake}:{os.environ['PATH']}", "CALLS": str(tmp_path / "calls")}
    r = _bash(PATHS + 'cambox_tally_install "$1" "$3"', str(REPO), str(root), name, env=e)
    assert r.returncode == 1 and word in r.stderr, r.stderr
    assert not root.exists() and not (tmp_path / "calls").exists()


def test_a_release_whose_unit_names_the_machine_installs_nothing(tmp_path):
    env = fake_release_env(tmp_path, service={"systemd/cambox-tally.service": UNIT.replace(
        "--name %l-usb", "--name %l-usb --machine-name x")})
    fake = _fake_systemctl(tmp_path)
    root = tmp_path / "root"
    e = {**env, "PATH": f"{fake}:{os.environ['PATH']}", "CALLS": str(tmp_path / "calls")}
    r = _bash(PATHS + 'cambox_tally_install "$1" cam3', str(REPO), str(root), env=e)
    assert r.returncode == 1 and "sets --machine-name itself" in r.stderr
    assert not root.exists()


# --- the grade: files ------------------------------------------------------------------------------------------

def test_the_want_carries_the_contract_module_and_this_cameras_dropin(tmp_path):
    env = fake_release_env(tmp_path)
    w3 = _bash('cambox_tally_want_sha "$1" cam3', str(REPO), env=env)
    w4 = _bash('cambox_tally_want_sha "$1" cam4', str(REPO), env=env)
    assert w3.returncode == 0 and w4.returncode == 0, w3.stderr + w4.stderr
    f3, f4 = w3.stdout.split(), w4.stdout.split()
    assert len(f3) == 4 and f3[:3] == f4[:3] and f3[3] != f4[3]
    c = tmp_path / "c.py"
    c.write_text(SERVICE["scripts/rig_contract.py"])
    assert f3[2] == sha(c)
    u = tmp_path / "cambox-tally.service"
    u.write_text(UNIT)
    d = _bash('cambox_tally_dropin_for "$1" cam3 "$2"', str(REPO), str(u))
    p = tmp_path / "d.conf"
    p.write_text(d.stdout)
    assert f3[3] == sha(p)
    assert _bash('cambox_tally_want_sha "$1" cam99', str(REPO), env=env).returncode == 1


GOOD = ("SHA cafe\nUNITSHA beef\nENABLED enabled\nACTIVE active\nCONTRACTSHA c0de\nDROPINSHA d00d\n"
        "CONTRACT {}\n")


@pytest.mark.parametrize("block, word", [
    (GOOD.replace("CONTRACTSHA c0de", "CONTRACTSHA none"),
     "/usr/local/lib/camera-box/rig_contract.py is not installed"),
    (GOOD.replace("CONTRACTSHA c0de", "CONTRACTSHA f00d"),
     "/usr/local/lib/camera-box/rig_contract.py differs from the pinned tally release's scripts/rig_contract.py"),
    (GOOD.replace("DROPINSHA d00d", "DROPINSHA none"),
     "/etc/systemd/system/cambox-tally.service.d/zz-camera-box.conf is not installed"),
    (GOOD.replace("DROPINSHA d00d\n", ""),
     "/etc/systemd/system/cambox-tally.service.d/zz-camera-box.conf is not installed"),
    (GOOD.replace("DROPINSHA d00d", "DROPINSHA feed"),
     "/etc/systemd/system/cambox-tally.service.d/zz-camera-box.conf is not camera-box's drop-in for this camera"),
])
def test_the_verdict_grades_the_contract_module_and_the_dropin(block, word):
    r = _bash('cambox_tally_verdict "$1" "$2"', block, "cafe beef c0de d00d")
    assert r.returncode == 0 and word in r.stdout, r.stdout


def test_the_verdict_is_ok_for_all_four_and_grades_only_what_it_is_given():
    assert _bash('cambox_tally_verdict "$1" "$2"', GOOD, "cafe beef c0de d00d").stdout.strip() == "ok"
    no_new = GOOD.replace("CONTRACTSHA c0de", "CONTRACTSHA none").replace("DROPINSHA d00d", "DROPINSHA none")
    assert _bash('cambox_tally_verdict "$1" "$2"', no_new, "cafe beef").stdout.strip() == "ok"


# --- the grade: the :9247 answer --------------------------------------------------------------------------------

def _status(name="cam3", state="on", **kw):
    ident = _identity(name)
    body = {"app": "cambox-tally", "health": "ok", "contract": 2, "state": state, "switchable": True,
            "machine": {"name": ident["name"], "addresses": ident["addresses"]}}
    body.update(kw)
    return json.dumps(body)


def _api(block, name="cam3"):
    r = _bash('cambox_tally_contract_verdict "$1" "$2" "$3"', block, str(REPO), name)
    assert r.returncode == 0, r.stderr
    assert r.stdout.count("\n") == 1, r.stdout
    return r.stdout.strip()


def test_the_contract_answer_of_this_camera_grades_on_or_off():
    addr = ",".join(_identity("cam3")["addresses"])
    assert _api(GOOD.replace("CONTRACT {}", "CONTRACT " + _status())) == "on cam3 " + addr
    assert _api(GOOD.replace("CONTRACT {}", "CONTRACT " + _status(state="off"))) == "off cam3 " + addr


@pytest.mark.parametrize("line, word", [
    ("CONTRACT ", "does not answer"),
    (None, "does not answer"),
    ("CONTRACT " + json.dumps({"app": "cambox-tally", "health": "ok"}), "contract None, not 2"),
    ("CONTRACT " + _status(machine=None), "no machine"),
    ("CONTRACT " + _status(name="cam4"), "names machine 'cam4', want 'cam3'"),
])
def test_a_contract_answer_that_misses_fails_by_name(line, word):
    block = GOOD.replace("CONTRACT {}\n", "" if line is None else line + "\n")
    got = _api(block)
    assert got.startswith("fail ") and word in got, got


def test_an_unknown_camera_cannot_be_graded():
    got = _api(GOOD.replace("CONTRACT {}", "CONTRACT " + _status()), name="cam99")
    assert got.startswith("fail ") and "no machine identity" in got


# --- the gather (the box-side read of (be) and the deploy read-back) ------------------------------------------

def test_the_gather_reads_the_new_lines_after_the_unit_state_before_the_firmware():
    snip = _bash("cambox_tally_gather_snippet").stdout
    assert snip.index('"ACTIVE ') < snip.index('"CONTRACTSHA ') < snip.index('"DROPINSHA ') \
        < snip.index('"CONTRACT ') < snip.index('"FWVER ')
    assert "http://127.0.0.1:9247/api/status" in snip
    assert "--retry" not in snip


def test_the_deploy_gather_waits_for_the_api_to_come_up():
    snip = _bash("cambox_tally_gather_snippet 20").stdout
    assert "--retry-connrefused" in snip and "--retry-max-time 20" in snip


def test_the_gather_reads_the_box_through_curl(tmp_path):
    stub = tmp_path / "bin"
    stub.mkdir()
    (stub / "systemctl").write_text('#!/bin/sh\n[ "$1" = is-enabled ] && echo enabled && exit 0\necho active\n')
    (stub / "sha256sum").write_text('#!/bin/sh\necho "cafe  $1"\n')
    body = _status()
    (stub / "curl").write_text("#!/bin/sh\nprintf '%%s\\n' '%s'\n" % body)
    for f in stub.iterdir():
        f.chmod(0o755)
    snippet = _bash("cambox_tally_gather_snippet").stdout
    out = subprocess.run(["bash", "-c", snippet], capture_output=True, text=True, check=True,
                         env={"PATH": f"{stub}:/usr/bin:/bin"}).stdout.split("\n")
    assert "CONTRACTSHA cafe" in out and "DROPINSHA cafe" in out
    assert "CONTRACT " + body in out
    (stub / "curl").write_text("#!/bin/sh\nexit 7\n")
    out = subprocess.run(["bash", "-c", snippet], capture_output=True, text=True, check=True,
                         env={"PATH": f"{stub}:/usr/bin:/bin"}).stdout.split("\n")
    assert "CONTRACT " in out


# --- the wiring ------------------------------------------------------------------------------------------------

def test_verify_device_grades_the_contract_line_in_be():
    v = (REPO / "scripts/verify-device.sh").read_text()
    be = v.index("\n# (be) tally light over USB")
    bd = v.index("\n# (bd) dstack's NIC standard")
    block = v[be:bd]
    call = 'TALLY_API="$(cambox_tally_contract_verdict "$TALLY_BLOCK" "$HERE/.." "$CAMERA_NAME")"'
    assert block.count(call) == 1
    after = block[block.index(call):]
    assert '  on) ok "tally contract API' in after and '  off) warn "tally contract API' in after \
        and '  *) fail "tally contract API' in after
    # only for a box that answered: an unreachable box is already one FAIL by name
    assert block.index('if [ "$berc" -eq 0 ]; then', block.index("TALLY_VERDICT=\"$(cambox_tally_verdict")) \
        < block.index(call)
    header = v[: v.index("set -euo pipefail")]
    usage = v[v.index("usage()"):]
    assert ":9247" in header[header.index("(be) tally"):] .split("\n#   (", 1)[0]
    assert ":9247" in usage[usage.index("(be) tally"):].split("\n  (", 1)[0]


def test_the_deploy_stages_both_new_files_and_reads_the_contract_back():
    d = (REPO / "scripts/cambox-tally-deploy.sh").read_text()
    assert 'cp "$LOCAL_TMP/svc/scripts/rig_contract.py" "$LOCAL_TMP/stage/rig_contract.py"' in d
    # review: the machine identity from the COMMITTED tree (FACTS_ROOT = a `git archive HEAD scripts`)
    assert 'cambox_tally_dropin_for "$FACTS_ROOT" "$CAMERA" "$LOCAL_TMP/svc/systemd/cambox-tally.service" > "$LOCAL_TMP/stage/zz-camera-box.conf"' in d
    assert 'git -C "$ROOT" archive HEAD scripts | tar -x -C "$FACTS_ROOT"' in d
    assert 'cambox_tally_verdict "$BLOCK" "$WANT_SHA $WANT_UNIT $WANT_CONTRACT $WANT_DROPIN" "$FW_WANT"' in d
    assert 'cambox_live_ssh "$(cambox_tally_gather_snippet 20)"' in d
    assert d.index('cambox_tally_verdict "$BLOCK"') < d.index('API="$(cambox_tally_contract_verdict "$BLOCK" "$FACTS_ROOT" "$CAMERA")"')


def test_the_live_program_installs_both_inside_the_window():
    prog = _bash('cambox_tally_live_program /tmp/stage').stdout
    work = prog[prog.index("_ct_work() {"):prog.index("\n}\n", prog.index("_ct_work() {"))]
    assert '"$_ct_stage/rig_contract.py" "$_ct_root/usr/local/lib/camera-box/rig_contract.py"' in work
    dropin = work.index('"$_ct_stage/zz-camera-box.conf" "$_ct_root/etc/systemd/system/cambox-tally.service.d/zz-camera-box.conf"')
    # review: the drop-in lands BEFORE the unit, so a failed drop-in never leaves the bare release unit
    assert dropin < work.index('"$_ct_stage/cambox-tally.service" "$_ct_root/etc/systemd/system/cambox-tally.service"')



def test_a_dropin_that_cannot_be_installed_leaves_no_release_unit_behind(tmp_path):
    """review of issue 1606: the drop-in is written BEFORE the unit -- the release's unit alone (its
    StateDirectory on the read-only root) must never be what the next start reads."""
    env = fake_release_env(tmp_path)
    fake = _fake_systemctl(tmp_path)
    root = tmp_path / "root"
    root.mkdir()
    (root / "blocker").write_text("a file where the drop-in dir would go\n")
    paths = PATHS.replace('CAMBOX_TALLY_DROPIN_PATH="$2$CAMBOX_TALLY_DROPIN_PATH"',
                          'CAMBOX_TALLY_DROPIN_PATH="$2/blocker/zz-camera-box.conf"')
    e = {**env, "PATH": f"{fake}:{os.environ['PATH']}", "CALLS": str(tmp_path / "calls")}
    r = _bash(paths + 'cambox_tally_install "$1" cam3', str(REPO), str(root), env=e)
    assert r.returncode == 1, r.stdout + r.stderr
    assert not (root / "etc/systemd/system/cambox-tally.service").exists()
    assert not (tmp_path / "calls").exists()


def test_rendering_the_dropin_runs_nothing_its_comments_name(tmp_path):
    """issue 1607: the drop-in comes from an UNQUOTED heredoc, so a backticked word in its comment is a
    command substitution. A backticked `yes` there never ended, bash buffered its whole output (3-4 GB a
    process) and dev1 froze three times. Harmless stand-ins record a call; the real ones are never run."""
    fake = tmp_path / "bin"
    fake.mkdir()
    calls = tmp_path / "calls"
    for name in ("yes", "restart"):
        (fake / name).write_text(f'#!/bin/sh\necho {name} >> "{calls}"\n')
        (fake / name).chmod(0o755)
    unit = tmp_path / "cambox-tally.service"
    unit.write_text(UNIT)
    r = _bash('cambox_tally_dropin_text "$1" "--machine-name cam3 --machine-address 192.0.2.63"', str(unit),
              env={**os.environ, "PATH": f"{fake}:{os.environ['PATH']}"})
    assert r.returncode == 0 and r.stderr == "", r.stderr
    assert not calls.exists(), calls.read_text()
    lib = (REPO / "scripts/lib/cambox-tally.sh").read_text()
    body = lib[lib.index("<<DROPIN\n"):lib.index("\nDROPIN\n")]
    assert "`" not in body and "$(" not in body
