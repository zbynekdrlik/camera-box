"""issue 1660: shading's picture program is on a strih with vswitcher, of the same release as the service there.

The real library and fact files, a small release made here; user and group tools and systemctl only write down calls.
"""
import hashlib
import os
import subprocess
import tarfile
import tomllib
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
LIB = REPO / "scripts" / "lib"
ASSET = "bkshading-picture-linux-amd64.tar.gz"


class Box:
    def __init__(self, tmp):
        self.tmp, self.root, self.tree = tmp, tmp / "fs", tmp / "tree"
        (self.root / "etc/systemd/system").mkdir(parents=True)
        self.config = self.root / "etc/bkshading/bkshading.toml"
        self.config.parent.mkdir()
        self.config.write_text('bind = "0.0.0.0:8770"\n\n[tally]\nurl = "http://127.0.0.1:9240/state"\n')
        (self.tree / "scripts").mkdir(parents=True)
        self.fake = tmp / "bin"
        self.fake.mkdir()
        for n in ("systemctl", "useradd", "groupadd", "usermod"):
            self.tool(n, 'echo "%s $*" >> "%s"' % (n, tmp / "calls.log"))
        self.member("")
        self.service("0.9.5")
        self.release("0.9.5")

    def tool(self, name, body):
        p = self.fake / name
        p.write_text("#!/bin/sh\n%s\n" % body)
        p.chmod(0o755)

    def member(self, groups):
        self.tool("id", 'case "$*" in "-nG "*) echo "desk video %s" ;; *) exec /usr/bin/id "$@" ;; esac' % groups)
        self.tool("getent", '[ -n "%s" ]' % groups)

    def service(self, ver, check=0):
        self.svc = self.tmp / "bkshading"
        self.svc.write_text("#!/bin/sh\ncase \"$*\" in *--check-config*) exit %d ;; esac\necho 'bkshading %s'\n" % (check, ver))
        self.svc.chmod(0o755)

    def release(self, ver, asset=True):
        d = self.tmp / "www" / ("v" + ver)
        (d / "bkshading-picture").mkdir(parents=True)
        (d / "bkshading-picture/bkshading-picture").write_text("#!/bin/sh\necho 'bkshading-picture %s'\n" % ver)
        (d / "bkshading-picture/bkshading-picture").chmod(0o755)
        (d / "bkshading-picture/bkshading-picture.service").write_text("[Service]\n# %s\n" % ver)
        with tarfile.open(d / ASSET, "w:gz") as t:
            t.add(d / "bkshading-picture", arcname="bkshading-picture")
        sha = hashlib.sha256((d / ASSET).read_bytes()).hexdigest()
        (d / (ASSET + ".sha256")).write_text("%s  %s\n" % (sha, ASSET))
        (self.tmp / "pin").write_text("SHADING_RELEASE_TAG=v%s\n%s" % (
            ver, "SHADING_PICTURE_LINUX_AMD64_SHA256=%s\n" % sha if asset else ""))

    def run(self, script, box="strih-snv"):
        env = {k: v for k, v in os.environ.items() if not k.startswith(("STRIH_", "OBS_", "SHADING_"))}
        env.update(PATH="%s:%s" % (self.fake, env["PATH"]), SHADING_RELEASE_URL="file://%s" % (self.tmp / "www"),
                   SHADING_RELEASE_PIN_FILE=str(self.tmp / "pin"), STRIH_VSWITCHER_ROOT=str(self.root),
                   STRIH_BKSHADING_BIN=str(self.svc), OBS_BOX_ONLINE_CPUS="0-15")
        return subprocess.run(["bash", "-c", 'set -euo pipefail\n. "$1"; . "$2"\nstrih_box_load "$3"\n' + script, "t",
                               str(LIB / "obs-box-baseline.sh"), str(LIB / "strih-provision.sh"), box, str(self.tree)],
                              capture_output=True, text=True, env=env, timeout=60)

    def install(self, **kw):
        r = self.run('strih_bkshading_picture_install "$4" desk', **kw)
        if r.returncode == 0:
            self.member("bkshading-picture")
        return r

    def row(self, **kw):
        r = self.run('strih_bkshading_picture_grade_row "$4" desk', **kw)
        assert r.returncode == 0, r.stderr
        return r.stdout.strip()

    def calls(self):
        log = self.tmp / "calls.log"
        return log.read_text().splitlines() if log.exists() else []


BIN = "usr/local/bin/bkshading-picture"


@pytest.fixture
def box(tmp_path):
    return Box(tmp_path)


def test_program_unit_user_and_drop_in_are_there(box):
    assert box.row().startswith("FAIL|")
    r = box.install()
    assert r.returncode == 0, r.stdout + r.stderr
    assert os.access(box.root / BIN, os.X_OK)
    assert (box.root / "etc/systemd/system/bkshading-picture.service").read_text() == "[Service]\n# 0.9.5\n"
    conf = (box.root / "etc/systemd/system/bkshading-picture.service.d/10-camera-box.conf").read_text()
    assert "SupplementaryGroups=video" in conf and "CPUAffinity=4-15" in conf
    calls = box.calls()
    assert any(c.startswith("useradd --system") and "bkshading-picture" in c for c in calls)
    assert "usermod -aG bkshading-picture desk" in calls
    assert "systemctl enable bkshading-picture.service" in calls and "systemctl restart bkshading-picture.service" in calls
    # the service reads its groups when it starts
    assert "systemctl try-restart bkshading-service.service" in calls
    assert box.row().startswith("OK|") and "0.9.5" in box.row()


def test_a_second_run_restarts_nothing(box):
    box.install()
    n = len(box.calls())
    assert box.install().returncode == 0
    assert not [c for c in box.calls()[n:] if "restart" in c or "usermod" in c or "useradd" in c]


def test_a_service_ahead_of_the_pin_keeps_the_program_shading_brought(box):
    box.install()
    box.service("0.9.7")
    (box.root / BIN).write_text("#!/bin/sh\necho 'bkshading-picture 0.9.7'\n")
    box.release("0.9.6")
    r = box.install()
    assert r.returncode == 0 and "0.9.7" in (box.root / BIN).read_text()
    assert box.row().startswith("OK|")


def test_the_service_is_told_once_where_vswitcher_answers(box):
    before = tomllib.loads(box.config.read_text())
    assert box.install().returncode == 0
    cfg = tomllib.loads(box.config.read_text())
    assert cfg.pop("vswitcher") == {"address": "http://127.0.0.1:8780"} and cfg == before
    text = box.config.read_text()
    box.install()
    assert box.config.read_text() == text


def test_a_vswitcher_table_somebody_set_is_left_as_it_is(box):
    box.config.write_text('[vswitcher]\naddress = "http://10.0.0.9:8780"\n')
    assert box.install().returncode == 0
    assert box.config.read_text() == '[vswitcher]\naddress = "http://10.0.0.9:8780"\n'


def test_a_config_the_service_refuses_is_not_kept(box):
    box.service("0.9.5", check=1)
    before = box.config.read_text()
    r = box.install()
    assert r.returncode == 1 and "bkshading.toml" in r.stderr and box.config.read_text() == before


def test_a_service_that_does_not_know_vswitcher_fails_the_check(box):
    box.install()
    box.config.write_text('bind = "0.0.0.0:8770"\n')
    row = box.row()
    assert row.startswith("FAIL|") and "[vswitcher]" in row


def test_two_versions_side_by_side_fail_the_check(box):
    box.install()
    box.service("0.9.7")
    row = box.row()
    assert row.startswith("FAIL|") and "0.9.5" in row and "0.9.7" in row


def test_a_pin_without_the_program_says_so_and_changes_nothing(box):
    box.release("0.9.4", asset=False)
    assert box.install().returncode == 0 and not (box.root / BIN).exists() and box.calls() == []
    assert box.row().startswith("NOTE|")


def test_a_box_without_vswitcher_gets_nothing(box):
    assert box.install(box="stream-pp").returncode == 0
    assert box.calls() == [] and box.row(box="stream-pp").startswith("NOTE|")


def test_setup_installs_it():
    setup = (REPO / "scripts" / "setup-strih.sh").read_text()
    assert setup.index('step "16c"') < setup.index("strih_bkshading_picture_install ")
