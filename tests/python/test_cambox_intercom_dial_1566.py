"""issue 1566, 7.12.2026 05:10: `cambox-intercom-deploy.sh --apply --box cam7` dialed cam7's SNV address
10.77.9.67 ("No route to host"); from dev1 a Poprad camera is 10.76.9.x (companion-pp). The deploy now dials
a camera at its venue address by default, the same lookup `cambox-ro-units-apply.sh --venue` uses: the
camera's venue from the strih fact files (remote_log_camera_venue), its dev1 address from
dantesync_fleet_venue_camera_rows. `--ip` stays the override."""
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_cambox_intercom_stage2_1566 import REPO, Deploy  # noqa: E402


def _resolve_ip(cam):
    r = subprocess.run(["/bin/bash", "-c", f'set -euo pipefail\n. "{REPO}/scripts/camera-set.sh"\ncamera_resolve "$1"\n'
                        'printf "%s\\n" "$CAMERA_IP"', "h", cam], env={"PATH": "/usr/bin:/bin"},
                       capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


def test_a_poprad_camera_is_dialed_at_its_dev1_venue_address(tmp_path):
    d = Deploy(tmp_path)
    r = d.run("--apply", "--force-live", "--box", "cam7")
    assert r.returncode == 0, (r.stdout, r.stderr)
    calls = d.calls()
    assert calls and all("root@10.76.9.67" in c for c in calls), calls
    assert not any("10.77.9.67" in c for c in calls), calls
    assert "== cam7 (10.76.9.67): the intercom mode service" in r.stdout


def test_the_plan_names_the_venue_address(tmp_path):
    d = Deploy(tmp_path)
    r = d.run("--plan", "--box", "cam7")
    assert r.returncode == 0 and "== cam7 (10.76.9.67): the declared intercom mode is service" in r.stdout, r.stderr


def test_a_home_venue_camera_keeps_its_own_address(tmp_path):
    d = Deploy(tmp_path, mode="in-program")
    r = d.run("--plan", "--box", "cam2")
    assert r.returncode == 0, r.stderr
    assert f"== cam2 ({_resolve_ip('cam2')}): " in r.stdout, r.stdout


def test_ip_still_overrides_the_venue_address(tmp_path):
    d = Deploy(tmp_path)
    r = d.run("--apply", "--force-live", "--box", "cam7", "--ip", "192.0.2.7")
    assert r.returncode == 0, r.stderr
    assert d.calls() and all("root@192.0.2.7" in c for c in d.calls()), d.calls()


def test_a_camera_no_venue_lists_is_refused_before_anything_is_dialed(tmp_path):
    """A camera no strih fact file lists has no venue address: the deploy says so and names --ip, never
    falling back to an address that may belong to the other venue."""
    d = Deploy(tmp_path)
    for env in sorted((d.root / "scripts" / "strih-boxes").glob("strih-*.env")):
        text = env.read_text()
        env.write_text(text.replace("STRIH_CAMERAS=1 4 6 7", "STRIH_CAMERAS=1 4 6"))
    r = d.run("--apply", "--force-live", "--box", "cam7")
    assert r.returncode == 2 and "--ip" in r.stderr and "venue" in r.stderr, (r.stdout, r.stderr)
    assert d.calls() == []
