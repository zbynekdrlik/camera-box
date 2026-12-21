"""issue 1629 (vstack issue 97): the capture program goes first on the camera's CPU, also after a reboot.

The real snippets of scripts/lib/vcapture-cpu-weight.sh run against a fake root (VCAPTURE_WEIGHT_ROOT) with
a stub systemctl that logs its calls.
"""
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
LIB = REPO / "scripts" / "lib" / "vcapture-cpu-weight.sh"
FILES = {
    "system.slice.d/cpu-weight.conf": "[Slice]\nCPUWeight=1000\n",
    "vcapture.service.d/cpu-weight.conf": "[Service]\nCPUWeight=10000\n",
}


@pytest.fixture
def box(tmp_path):
    units = tmp_path / "root/etc/systemd/system"
    units.mkdir(parents=True)
    (units / "vcapture.service").write_text("[Service]\nExecStart=/usr/local/bin/vcapture\n")
    stub = tmp_path / "bin"
    stub.mkdir()
    (stub / "systemctl").write_text(f'#!/bin/sh\necho "$*" >> "{tmp_path}/systemctl.log"\n')
    (stub / "systemctl").chmod(0o755)
    return tmp_path


def _bash(box, script):
    return subprocess.run(
        ["bash", "-euo", "pipefail", "-c", f'. "{LIB}"; {script}'], capture_output=True, text=True,
        env={"PATH": f"{box}/bin:/usr/bin:/bin", "VCAPTURE_WEIGHT_ROOT": str(box / "root")})


def _write(box):
    log = box / "systemctl.log"
    log.unlink(missing_ok=True)
    out = _bash(box, 'eval "$(vcapture_weight_dropin_cmds)"')
    return out, (log.read_text().splitlines() if log.exists() else [])


def _dropins(box):
    units = box / "root/etc/systemd/system"
    return {str(p.relative_to(units)): p.read_text() for p in units.glob("*.d/*")}


def test_writes_both_dropins_and_reloads_once(box):
    out, calls = _write(box)
    assert out.returncode == 0, out.stderr
    assert _dropins(box) == FILES
    assert calls == ["daemon-reload"]


def test_a_box_that_already_has_them_is_left_alone(box):
    _write(box)
    out, calls = _write(box)
    assert out.returncode == 0 and calls == [] and out.stdout == "", out.stderr


def test_one_drifted_dropin_is_rewritten(box):
    _write(box)
    f = box / "root/etc/systemd/system/system.slice.d/cpu-weight.conf"
    f.write_text("[Slice]\nCPUWeight=100\n")
    out, calls = _write(box)
    assert out.returncode == 0, out.stderr
    assert _dropins(box) == FILES and calls == ["daemon-reload"]
    assert "vcapture.service.d" not in out.stdout


def test_a_failed_write_fails_the_snippet(box):
    (box / "root/etc/systemd/system/vcapture.service.d").write_text("not a directory")
    out, calls = _write(box)
    assert out.returncode != 0 and calls == []


def test_a_root_without_the_vcapture_unit_is_left_alone(box):
    (box / "root/etc/systemd/system/vcapture.service").unlink()
    out, calls = _write(box)
    assert out.returncode == 0 and _dropins(box) == {} and calls == []


def _verdict(box, system="1000", user="100", vcapture="10000"):
    cg = box / "root/sys/fs/cgroup"
    for d, value in (("system.slice", system), ("user.slice", user), ("system.slice/vcapture.service", vcapture)):
        (cg / d).mkdir(parents=True, exist_ok=True)
        if value is not None:
            (cg / d / "cpu.weight").write_text(value + "\n")
    out = _bash(box, 'vcapture_weight_verdict "$(eval "$(vcapture_weight_gather_snippet)")"')
    assert out.returncode == 0, out.stderr
    return out.stdout


def test_the_verdict_reads_the_live_weights_and_the_files(box):
    assert _verdict(box).startswith("fail ") and "on disk: no" in _verdict(box), "runtime-only weights die at reboot"
    _write(box)
    assert _verdict(box).startswith("ok ")


@pytest.mark.parametrize("live", [{"system": "100"}, {"vcapture": "100"}, {"user": "1000"}, {"vcapture": None}])
def test_a_wrong_or_unread_live_weight_fails(box, live):
    _write(box)
    assert _verdict(box, **live).startswith("fail ")


def test_the_installers_write_it_and_verify_reads_it():
    setup, deploy, verify = ((REPO / "scripts" / n).read_text()
                             for n in ("setup-device.sh", "deploy-fleet.sh", "verify-device.sh"))
    for text in (setup, deploy, verify):
        assert '/lib/vcapture-cpu-weight.sh"' in text
    assert 'eval "$(vcapture_weight_dropin_cmds)"' in setup
    # deploy-fleet runs it inside the rw window, before the stop + swap + start
    window = deploy[deploy.index("$(vcapture_unit_migrate_cmds)"):]
    assert "$(vcapture_weight_dropin_cmds)" in window[: window.index("systemctl stop vcapture")]
    assert "vcapture_weight_verdict" in verify and "vcapture_weight_gather_snippet" in verify
