"""issue 1670 (dstack issue 612, owner 15.12.2026) -- one Dante mDNS process on each OBS box, dstack's dmdns."""
import hashlib
import json
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SCRIPTS = REPO / "scripts"
UNIT = "[Unit]\nDescription=x\n[Service]\nExecStart=/usr/local/bin/dmdns --api 0.0.0.0:8712\n"


def _sha(b):
    return hashlib.sha256(b).hexdigest()


class Box:
    """A tree with a pin and its release in the cache, a root to install into, a systemctl that records."""

    def __init__(self, tmp, unit=UNIT, binary=b"dmdns-1"):
        self.tree, self.root, self.log = tmp / "tree", tmp / "root", tmp / "systemctl.log"
        (self.tree / "scripts").mkdir(parents=True)
        self.log.write_text("")
        bindir = tmp / "bin"
        bindir.mkdir()
        (bindir / "systemctl").write_text(f'#!/bin/bash\necho "$*" >> "{self.log}"\n')
        (bindir / "curl").write_text("#!/bin/bash\nexit 22\n")
        for f in bindir.iterdir():
            f.chmod(0o755)
        self.path = bindir
        self.release(unit, binary)

    def release(self, unit=UNIT, binary=b"dmdns-1", tag="v1.0.2"):
        d = self.tree / "dmdns-release" / tag
        d.mkdir(parents=True, exist_ok=True)
        (d / f"dmdns-{tag}-linux-x86_64").write_bytes(binary)
        (d / "dmdns.service").write_text(unit)
        self.pin(tag, _sha(binary), _sha(unit.encode()))

    def pin(self, tag, bsha, usha):
        (self.tree / "scripts" / "dmdns-release.pin").write_text(
            f"DMDNS_RELEASE_TAG={tag}\nDMDNS_BINARY_SHA256={bsha}\nDMDNS_UNIT_SHA256={usha}\n")

    def install(self, box="strih-snv"):
        self.log.write_text("")
        return _lib('obs_box_dmdns_install "$1" "$2"', str(self.tree), box, path=self.path, root=self.root)

    def file(self, name):
        return self.root / name.lstrip("/")


def _lib(code, *args, path=None, root="", stdin=None):
    pre = f'PATH="{path}:$PATH"\n' if path else ""
    return subprocess.run(
        ["bash", "-c", f'set -euo pipefail\n{pre}. "{SCRIPTS}/lib/obs-box-dmdns.sh"\nOBS_BOX_DMDNS_ROOT="{root}"\n{code}', "t", *args],
        capture_output=True, text=True, timeout=60, input=stdin)


BIN, SVC, DROPIN = ("/usr/local/bin/dmdns", "/etc/systemd/system/dmdns.service",
                    "/etc/systemd/system/dmdns.service.d/40-camera-box.conf")


def test_the_first_install_writes_the_release_as_it_is_and_our_drop_in(tmp_path):
    b = Box(tmp_path)
    r = b.install()
    assert r.returncode == 0, r.stderr
    assert b.file(BIN).read_bytes() == b"dmdns-1" and b.file(BIN).stat().st_mode & 0o777 == 0o755
    assert b.file(SVC).read_text() == UNIT
    drop = b.file(DROPIN).read_text().splitlines()
    assert "Slice=dleg.slice" in drop, "the Dante leg filter refuses a program outside it (issue 1640)"
    assert "Before=intercom-hub.service display-manager.service" in drop
    i = drop.index("ExecStart=")
    assert drop[i + 1] == "ExecStart=/usr/local/bin/dmdns --api 0.0.0.0:8712 --machine strih-snv"
    assert b.log.read_text().splitlines() == ["daemon-reload", "enable dmdns.service", "restart dmdns.service"]


def test_a_second_run_changes_nothing_and_does_not_restart(tmp_path):
    b = Box(tmp_path)
    b.install()
    r = b.install()
    assert r.returncode == 0 and b.log.read_text().splitlines() == ["enable --now dmdns.service"]


def test_a_new_release_restarts_it(tmp_path):
    b = Box(tmp_path)
    b.install()
    b.release(binary=b"dmdns-2", tag="v1.0.3")
    assert b.install().returncode == 0
    assert b.file(BIN).read_bytes() == b"dmdns-2" and "restart dmdns.service" in b.log.read_text()


@pytest.mark.parametrize("unit", [
    UNIT.replace("ExecStart=", "ExecStart=/a\nExecStart="),
    UNIT.replace("8712", "8712 \\"),
    UNIT.replace("8712", "8712 --machine other"),
    "[Service]\n",
])
def test_a_unit_the_drop_in_cannot_extend_installs_nothing(tmp_path, unit):
    b = Box(tmp_path, unit=unit)
    r = b.install()
    assert r.returncode == 1 and "ExecStart" in r.stderr
    assert not b.root.exists() and b.log.read_text() == ""


def test_bytes_that_are_not_the_pinned_ones_install_nothing(tmp_path):
    b = Box(tmp_path)
    b.pin("v1.0.2", "0" * 64, _sha(UNIT.encode()))
    r = b.install()
    assert r.returncode == 1 and "could not be downloaded" in r.stderr and not b.root.exists()


def test_a_broken_pin_installs_nothing(tmp_path):
    b = Box(tmp_path)
    b.pin("latest", "0" * 64, "0" * 64)
    r = b.install()
    assert r.returncode == 1 and "DMDNS_RELEASE_TAG" in r.stderr and not b.root.exists()


@pytest.mark.parametrize("status,want", [
    ({"health": "ok", "apps": ["dtray", "intercom-hub", "obs"]}, "OK"),
    ({"health": {"state": "ok"}, "apps": [{"name": "obs"}]}, "OK"),
    ({"health": "ok", "apps": ["dtray"]}, "FAIL"),
    ({"health": "ok", "apps": []}, "FAIL"),
    ({"health": "trouble", "apps": ["obs"]}, "FAIL"),
    ({"apps": ["obs"]}, "FAIL"),
    ("", "FAIL"),
])
def test_the_status_counts_only_with_a_program_linked(status, want):
    r = _lib("obs_box_dmdns_status_verdict", stdin=json.dumps(status) if status else "")
    assert r.returncode == 0 and r.stdout.split("|")[0] == want, r.stdout


def _grade(b, show):
    (b.path / "systemctl").write_text(f"#!/bin/bash\nprintf '{show}'\n")
    (b.path / "curl").write_text('#!/bin/bash\necho \'{"health":"ok","apps":["obs"]}\'\n')
    r = _lib('ok() { echo "PASS $1"; }; bad() { echo "FAIL $1"; }\nobs_box_dmdns_grade_report "$1"', str(b.tree), path=b.path, root=b.root)
    assert r.returncode == 0, r.stderr
    return [ln.split()[0] for ln in r.stdout.splitlines()]


def test_the_grade_needs_the_pinned_binary_running_in_the_slice(tmp_path):
    b = Box(tmp_path)
    b.install()
    run = "LoadState=loaded\\nActiveState=%s\\nSlice=dleg.slice\\nControlGroup=/%s/dmdns.service\\n"
    assert _grade(b, run % ("active", "dleg.slice")) == ["PASS", "PASS", "PASS"]
    assert _grade(b, run % ("inactive", "dleg.slice")) == ["PASS", "FAIL", "PASS"]
    assert _grade(b, run % ("active", "system.slice")) == ["PASS", "FAIL", "PASS"]
    b.file(BIN).write_bytes(b"other")
    assert _grade(b, run % ("active", "dleg.slice")) == ["FAIL", "PASS", "PASS"]


def test_setup_installs_it_before_the_hub_and_verify_grades_it():
    setup = (SCRIPTS / "setup-strih.sh").read_text()
    assert setup.index("obs_box_dmdns_install ") < setup.index("strih_intercom_hub_binary_install ")
    assert "obs_box_dmdns_grade_report" in (SCRIPTS / "verify-strih.sh").read_text()
