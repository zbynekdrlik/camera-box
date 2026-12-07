"""Issue 1577: verify-device (bd) -- dstack's NIC standard on a cambox, graded by dstack's own checker.

Runs the REAL (bd) block, sliced from verify-device.sh, under the script's `set -euo pipefail` with only
nic-standard.sh sourced: `ssh_box` runs the gathered text in a local bash (the box), the installed files
live under tmp_path, and a fake `timeout` stands in for the checker run (its output + exit code).
"""
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import nic_standard_fakes_1577 as F  # noqa: E402

VERIFY = F.REPO / "scripts" / "verify-device.sh"


def _block():
    s = VERIFY.read_text()
    a = s.index("\n# (bd) ")
    b = s.index("\n# (", a + 1)
    return s[a:b]


def test_the_bd_block_sits_before_bc_and_is_documented_in_header_and_usage():
    s = VERIFY.read_text()
    assert s.index("\n# (bd) ") < s.index("\n# (bc) the declared intercom mode") < s.rindex("(q) .bak cruft drift")
    assert "#   (bd) dstack's NIC standard (issue 1577)" in s
    assert "  (bd) dstack's NIC standard (issue 1577):" in s
    assert 'warn "' not in _block()


def _env(tmp_path, rc, out):
    owner = subprocess.run(["id", "-un"], capture_output=True, text=True).stdout.strip() + ":" + \
        subprocess.run(["id", "-gn"], capture_output=True, text=True).stdout.strip()
    stub = tmp_path / "stub"
    stub.mkdir()
    (stub / "udevadm").write_text("#!/bin/bash\nexit 0\n")
    (stub / "checker.out").write_text(out + "\n")
    (stub / "timeout").write_text(f'#!/bin/bash\ncat "{stub}/checker.out"\nexit {rc}\n')
    for f in ("udevadm", "timeout"):
        (stub / f).chmod(0o755)
    base, _tag = F.mirror(tmp_path)
    return {
        "NIC_STANDARD_URL": f"file://{base}",
        "NIC_STANDARD_CACHE": str(tmp_path / "cache"),
        "NIC_STANDARD_DIR": str(tmp_path / "inst" / "lib"),
        "NIC_STANDARD_APPLIER": str(tmp_path / "inst" / "sbin" / "nic-standard-apply"),
        "NIC_STANDARD_UDEV_RULE": str(tmp_path / "inst" / "udev" / "70-nic-standard.rules"),
        "NIC_STANDARD_LEGACY_UDEV_RULE": str(tmp_path / "inst" / "udev" / "70-obs-box-eee-off.rules"),
        "NIC_STANDARD_OWNER": owner,
        "PATH": f"{stub}:{os.environ['PATH']}",
    }


def _run(env, install="cambox", ssh_rc=0):
    pre = f'nic_standard_install "$1" {install} >/dev/null\n' if install else ""
    ssh = 'ssh_box() { bash -c "$1"; }' if ssh_rc == 0 else f'ssh_box() {{ return {ssh_rc}; }}'
    script = (
        "set -euo pipefail\n"
        f'. "{F.LIB}"\n'
        'HERE="$1/scripts"\n'
        'ok() { echo "OK: $1"; }\nfail() { echo "FAIL: $1"; }\n'
        f"{ssh}\n{pre}{_block()}\necho END\n"
    )
    return subprocess.run(["bash", "-c", script, "harness", str(F.REPO)], capture_output=True, text=True,
                          env=dict(os.environ, **env))


def test_bd_passes_an_installed_box_whose_checker_exits_0(tmp_path):
    r = _run(_env(tmp_path, 0, "PASS  enp3s0  pause:rx"))
    assert r.returncode == 0, r.stderr
    assert "OK: dstack's NIC standard: dstack pinned standard+checker+setter=1 launcher=1 udev-add-rule=1 " \
        "checker exit=0" in r.stdout, r.stdout
    assert "FAIL" not in r.stdout and r.stdout.rstrip().endswith("END")


def test_bd_fails_naming_the_checkers_fail_line(tmp_path):
    r = _run(_env(tmp_path, 1, "FAIL  enp3s0  pause:tx  expected=off|not supported  actual=on"))
    assert r.returncode == 0, r.stderr
    assert "FAIL: dstack's NIC standard:" in r.stdout and "pause:tx" in r.stdout, r.stdout
    assert "re-run setup-device STEP 14" in r.stdout


def test_bd_fails_a_box_without_the_install(tmp_path):
    r = _run(_env(tmp_path, 2, "FAIL  cannot read the standard"), install="")
    assert r.returncode == 0, r.stderr
    assert "FAIL: dstack's NIC standard: dstack pinned standard+checker+setter=0 launcher=0 udev-add-rule=0" \
        in r.stdout, r.stdout


def test_bd_fails_a_cambox_carrying_the_obs_box_launcher(tmp_path):
    """The OBS-box launcher names no --no-dante: on a cambox it would turn the negotiated pause off."""
    r = _run(_env(tmp_path, 0, ""), install="obs-box")
    assert r.returncode == 0, r.stderr
    assert "FAIL: dstack's NIC standard: dstack pinned standard+checker+setter=1 launcher=0" in r.stdout, r.stdout


def test_bd_grades_the_cambox_role(tmp_path):
    assert 'nic_standard_gather_snippet "$HERE/.." cambox' in _block()


def test_bd_fails_an_unreachable_box_never_passes_it(tmp_path):
    r = _run(_env(tmp_path, 0, ""), ssh_rc=255)
    assert r.returncode == 0, r.stderr
    assert "FAIL: could not read dstack's NIC standard state (ssh rc=255, issue 1577)" in r.stdout
    assert "OK:" not in r.stdout
