"""issue 1638 (vstack issue 101): an abort of vcapture leaves a core dump on the camera.

The real snippet of scripts/lib/vcapture-core-dump.sh runs against a fake root (VCAPTURE_CORE_ROOT) with a
stub systemctl that logs its calls. It must write vcapture.service.d/core-dump.conf with the four keys,
reload systemd only when the file changed, and both installers (setup-device.sh, deploy-fleet.sh) must
run it.
"""
import re
import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
LIB = REPO / "scripts" / "lib" / "vcapture-core-dump.sh"


def _box(tmp_path):
    root = tmp_path / "root"
    (root / "etc/systemd/system").mkdir(parents=True)
    (root / "etc/systemd/system/vcapture.service").write_text("[Service]\nExecStart=/usr/local/bin/vcapture\n")
    return root


def _run(tmp_path, root):
    stub = tmp_path / "bin"
    stub.mkdir(exist_ok=True)
    log = tmp_path / "systemctl.log"
    (stub / "systemctl").write_text(f'#!/bin/sh\necho "$*" >> "{log}"\n')
    (stub / "systemctl").chmod(0o755)
    script = f'. "{LIB}"; eval "$(vcapture_core_dropin_cmds)"'
    out = subprocess.run(
        ["bash", "-c", script],
        env={"PATH": f"{stub}:/usr/bin:/bin", "VCAPTURE_CORE_ROOT": str(root)},
        capture_output=True, text=True,
    )
    return out, (log.read_text().splitlines() if log.exists() else [])


def _service_keys(text):
    sections = re.findall(r"^\[(\w+)\]$", text, re.M)
    assert sections == ["Service"], sections
    return dict(re.findall(r"^(\w+)=(.*)$", text, re.M))


def test_writes_the_core_dump_dropin_and_reloads(tmp_path):
    root = _box(tmp_path)
    out, calls = _run(tmp_path, root)
    assert out.returncode == 0, out.stderr
    f = root / "etc/systemd/system/vcapture.service.d/core-dump.conf"
    keys = _service_keys(f.read_text())
    assert keys == {
        "LimitCORE": "infinity",
        "RuntimeDirectory": "vcapture",
        "RuntimeDirectoryPreserve": "yes",
        "WorkingDirectory": "/run/vcapture",
    }
    assert calls == ["daemon-reload"]


def test_a_box_that_already_has_it_is_left_alone(tmp_path):
    root = _box(tmp_path)
    _run(tmp_path, root)
    (tmp_path / "systemctl.log").unlink()
    out, calls = _run(tmp_path, root)
    assert out.returncode == 0, out.stderr
    assert calls == []


def test_a_drifted_dropin_is_rewritten(tmp_path):
    root = _box(tmp_path)
    d = root / "etc/systemd/system/vcapture.service.d"
    d.mkdir()
    (d / "core-dump.conf").write_text("[Service]\nLimitCORE=0\n")
    out, calls = _run(tmp_path, root)
    assert out.returncode == 0, out.stderr
    assert _service_keys((d / "core-dump.conf").read_text())["LimitCORE"] == "infinity"
    assert calls == ["daemon-reload"]


def test_a_failed_write_fails_the_snippet(tmp_path):
    root = _box(tmp_path)
    (root / "etc/systemd/system/vcapture.service.d").write_text("not a directory")
    out, calls = _run(tmp_path, root)
    assert out.returncode != 0
    assert calls == []


def test_a_root_without_the_vcapture_unit_is_left_alone(tmp_path):
    root = tmp_path / "root"
    (root / "etc/systemd/system").mkdir(parents=True)
    out, calls = _run(tmp_path, root)
    assert out.returncode == 0, out.stderr
    assert not (root / "etc/systemd/system/vcapture.service.d").exists()
    assert calls == []


def test_both_installers_write_it():
    setup = (REPO / "scripts" / "setup-device.sh").read_text()
    deploy = (REPO / "scripts" / "deploy-fleet.sh").read_text()
    for text in (setup, deploy):
        assert re.search(r'^\s*\.\s+"\$\w+/lib/vcapture-core-dump\.sh"', text, re.M)
        assert "$(vcapture_core_dropin_cmds)" in text
    # deploy-fleet runs it inside the rw window, before the stop + swap + start
    window = deploy[deploy.index("$(vcapture_unit_migrate_cmds)"):]
    window = window[: window.index("systemctl stop vcapture")]
    assert "$(vcapture_core_dropin_cmds)" in window
