"""issue 1599 (owner 18.12.2026): a camera box moves from camera-box.service to vcapture.service.

The real snippet of scripts/lib/vcapture-unit-migrate.sh runs against a fake root (VCAPTURE_MIGRATE_ROOT)
with a stub systemctl that logs its calls. It must rename the unit, every drop-in and every reference in
other units, move the old binary, enable the new unit, never start it, and do nothing on a box that is
already moved.
"""
import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
LIB = REPO / "scripts" / "lib" / "vcapture-unit-migrate.sh"

OLD_UNIT = """[Unit]
Description=Camera Box - USB Video Capture to NDI
After=network-online.target avahi-daemon.service

[Service]
ExecStartPre=-/usr/local/bin/camera-box --setup-irq-affinity
ExecStart=/usr/local/bin/camera-box
SyslogIdentifier=camera-box
"""


def _box(tmp_path, old=True, new_binary=False):
    root = tmp_path / "root"
    d = root / "etc/systemd/system"
    (d / "multi-user.target.wants").mkdir(parents=True)
    b = root / "usr/local/bin"
    b.mkdir(parents=True)
    (d / "intercom-cambox.service").write_text("[Unit]\nAfter=vcapture.service\n")
    if old:
        (d / "camera-box.service").write_text(OLD_UNIT)
        (d / "camera-box.service.d").mkdir()
        (d / "camera-box.service.d/genlock.conf").write_text("[Service]\nEnvironment=CAMERA_BOX_GENLOCK_FPS=60\n")
        (d / "camera-box.service.d/zzz-vdisplay-owns-hdmi.conf").write_text(
            "[Service]\nExecStartPre=-/usr/local/bin/camera-box --check\n")
        (d / "multi-user.target.wants/camera-box.service").symlink_to(d / "camera-box.service")
        (d / "intercom-cambox.service").write_text("[Unit]\nAfter=camera-box.service\nWants=camera-box.service\n")
        (d / "intercom-cambox.service.d").mkdir()
        (d / "intercom-cambox.service.d/order.conf").write_text("[Unit]\nConflicts=camera-box.service\n")
        (b / "camera-box").write_text("OLD BUILD")
    if new_binary:
        (b / "vcapture").write_text("NEW BUILD")
    return root


def _run(tmp_path, root):
    stub = tmp_path / "stub"
    stub.mkdir(exist_ok=True)
    log = tmp_path / "systemctl.log"
    (stub / "systemctl").write_text(f'#!/bin/sh\necho "$*" >> "{log}"\n')
    (stub / "systemctl").chmod(0o755)
    (stub / "sync").write_text("#!/bin/sh\nexit 0\n")
    (stub / "sync").chmod(0o755)
    env = {"PATH": f"{stub}:/usr/bin:/bin", "VCAPTURE_MIGRATE_ROOT": str(root)}
    r = subprocess.run(["bash", "-c", f'set -euo pipefail\n. "{LIB}"\nsh -c "$(vcapture_unit_migrate_cmds)"'],
                       capture_output=True, text=True, env=env, timeout=30)
    calls = log.read_text().splitlines() if log.exists() else []
    log.unlink(missing_ok=True)
    return r, calls


def test_an_old_box_moves_to_vcapture_service_and_nothing_old_is_left(tmp_path):
    root = _box(tmp_path)
    r, calls = _run(tmp_path, root)
    assert r.returncode == 0, r.stdout + r.stderr
    d = root / "etc/systemd/system"
    unit = (d / "vcapture.service").read_text()
    assert "ExecStart=/usr/local/bin/vcapture\n" in unit
    assert "ExecStartPre=-/usr/local/bin/vcapture --setup-irq-affinity" in unit
    assert "SyslogIdentifier=vcapture\n" in unit and "Description=vcapture - " in unit
    assert "camera-box" not in unit
    assert (d / "vcapture.service.d/genlock.conf").read_text().endswith("CAMERA_BOX_GENLOCK_FPS=60\n")
    assert "ExecStartPre=-/usr/local/bin/vcapture --check" in (d / "vcapture.service.d/zzz-vdisplay-owns-hdmi.conf").read_text()
    assert (d / "intercom-cambox.service").read_text() == "[Unit]\nAfter=vcapture.service\nWants=vcapture.service\n"
    assert (d / "intercom-cambox.service.d/order.conf").read_text() == "[Unit]\nConflicts=vcapture.service\n"
    left = [p for p in root.rglob("*") if "camera-box" in p.name]
    assert left == [], left
    assert (root / "usr/local/bin/vcapture").read_text() == "OLD BUILD"
    assert calls == ["stop camera-box.service", "disable camera-box.service", "daemon-reload", "enable vcapture.service"]
    assert not any(c.startswith(("start", "restart")) for c in calls)


def test_a_moved_box_is_left_alone(tmp_path):
    root = _box(tmp_path)
    _run(tmp_path, root)
    before = {p: p.read_bytes() for p in root.rglob("*") if p.is_file()}
    r, calls = _run(tmp_path, root)
    assert r.returncode == 0, r.stdout + r.stderr
    assert calls == [] and "vcapture-migrate" not in r.stdout
    assert {p: p.read_bytes() for p in root.rglob("*") if p.is_file()} == before


def test_a_new_build_already_in_place_wins_over_the_old_binary(tmp_path):
    root = _box(tmp_path, new_binary=True)
    r, _ = _run(tmp_path, root)
    assert r.returncode == 0, r.stdout + r.stderr
    assert (root / "usr/local/bin/vcapture").read_text() == "NEW BUILD"
    assert not (root / "usr/local/bin/camera-box").exists()


def test_a_fresh_box_without_the_old_unit_gets_no_systemctl_call(tmp_path):
    root = _box(tmp_path, old=False)
    r, calls = _run(tmp_path, root)
    assert r.returncode == 0 and calls == [], r.stdout + r.stderr


def test_a_failed_write_fails_the_move(tmp_path):
    root = _box(tmp_path)
    d = root / "etc/systemd/system"
    (d / "vcapture.service.d").mkdir()
    (d / "vcapture.service.d").chmod(0o500)
    try:
        r, calls = _run(tmp_path, root)
    finally:
        (d / "vcapture.service.d").chmod(0o755)
    assert r.returncode != 0, r.stdout + r.stderr
    assert "enable vcapture.service" not in calls


def test_setup_device_and_deploy_fleet_both_run_the_one_move():
    setup = (REPO / "scripts/setup-device.sh").read_text()
    deploy = (REPO / "scripts/deploy-fleet.sh").read_text()
    assert '( eval "$(vcapture_unit_migrate_cmds)" ) || fail' in setup
    assert setup.index("vcapture_unit_migrate_cmds)") < setup.index("cat > /etc/systemd/system/vcapture.service")
    assert 'mount -o remount,rw / && { $(vcapture_unit_migrate_cmds)' in deploy
