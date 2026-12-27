"""issue 1658: the intercom hub that takes the phones' picture from vswitcher lies ready beside the one of OBS.

The real library with the real fact files and a small release made here; `systemctl` only writes down its calls.
"""
import hashlib
import os
import re
import subprocess
import tarfile
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
LIB = REPO / "scripts" / "lib"
HUB = "#!/bin/sh\n[ \"$1\" = --version ] && echo 'intercom-hub %s' && exit 0\n[ \"$1\" = --check-config ] && ! grep -q ndi_source_name \"$3\"\n"


class Box:
    def __init__(self, tmp):
        self.tmp, self.root, self.tree = tmp, tmp / "fs", tmp / "tree"
        (self.root / "etc/systemd/system/intercom-hub.service.d").mkdir(parents=True)
        (self.tree / "scripts").mkdir(parents=True)
        fake = tmp / "bin"
        fake.mkdir()
        (fake / "systemctl").write_text('#!/bin/sh\necho "$*" >> "%s"\n' % (tmp / "systemctl.log"))
        (fake / "systemctl").chmod(0o755)
        self.release("9.9.4")

    def release(self, ver, picture=True, toml="[video]\nsocket = \"/run/x.sock\"\n"):
        d = self.tmp / ("rel" + ver)
        d.mkdir()
        (d / "intercom-hub").write_text(HUB % ver)
        (d / "intercom-picture").write_text("#!/bin/sh\n# %s\n" % ver)
        (d / "intercom-picture.service").write_text("[Service]\n# %s\n" % ver)
        (d / "intercom-hub.service").write_text("[Service]\n")
        for b in ("strih-snv", "strih-pp", "stream-snv", "stream-pp"):
            (d / ("intercom.%s.toml" % b)).write_text(toml)
        (d / "intercom-hub").chmod(0o755)
        self.tb = d / "b.tar.gz"
        with tarfile.open(self.tb, "w:gz") as t:
            for f in sorted(d.iterdir()):
                if f != self.tb and (picture or "picture" not in f.name):
                    t.add(f, arcname=f.name)
        (self.tree / "scripts" / "intercom-vswitcher-release.pin").write_text(
            "INTERCOM_RELEASE_TAG=v%s\nINTERCOM_RELEASE_SHA256=%s\n" % (ver, hashlib.sha256(self.tb.read_bytes()).hexdigest()))

    def run(self, script, box="strih-snv"):
        env = {k: v for k, v in os.environ.items() if not k.startswith(("STRIH_", "OBS_"))}
        env.update(PATH="%s:%s" % (self.tmp / "bin", env["PATH"]), STRIH_INTERCOM_TARBALL_SRC=str(self.tb),
                   STRIH_VSWITCHER_ROOT=str(self.root), OBS_BOX_ONLINE_CPUS="0-15")
        return subprocess.run(["bash", "-c", 'set -euo pipefail\n. "$1"; . "$2"\nstrih_box_load "$3"\n' + script, "t",
                               str(LIB / "obs-box-baseline.sh"), str(LIB / "strih-provision.sh"), box, str(self.tree)],
                              capture_output=True, text=True, env=env, timeout=60)

    def install(self, **kw):
        return self.run('strih_intercom_vswitcher_install "$4"', **kw)

    def row(self, **kw):
        r = self.run('strih_intercom_vswitcher_grade_row "$4"', **kw)
        assert r.returncode == 0, r.stderr
        return r.stdout.strip()

    def calls(self):
        log = self.tmp / "systemctl.log"
        return log.read_text().splitlines() if log.exists() else []


@pytest.fixture
def box(tmp_path):
    return Box(tmp_path)


LIVE = "etc/systemd/system/intercom-hub.service.d/60-vswitcher.conf"


def test_it_lies_ready_and_the_running_hub_is_not_touched(box):
    assert box.row().startswith("FAIL|")
    r = box.install()
    assert r.returncode == 0, r.stdout + r.stderr
    lib = box.root / "usr/local/lib/intercom-vswitcher"
    conf = (lib / "hub.conf").read_text().splitlines()
    assert conf[-3:] == ["ExecStart=", "ExecStart=/usr/local/lib/intercom-vswitcher/v9.9.4/intercom-hub --config "
                         "/usr/local/lib/intercom-vswitcher/v9.9.4/intercom.toml", "SupplementaryGroups=video"]
    assert os.access(lib / "v9.9.4/intercom-hub", os.X_OK) and os.access(box.root / "usr/local/bin/intercom-picture", os.X_OK)
    assert (box.root / "etc/systemd/system/intercom-picture.service").read_text() == "[Service]\n# 9.9.4\n"
    assert "CPUAffinity=4-15" in (box.root / "etc/systemd/system/intercom-picture.service.d/10-camera-box.conf").read_text()
    assert not (box.root / LIVE).exists() and not [c for c in box.calls() if "restart" in c or "enable" in c or "start" in c]
    assert box.row().startswith("OK|") and "v9.9.4" in box.row()


def test_a_new_pin_reaches_the_hub_that_runs_with_vswitcher(box):
    box.install()
    (box.root / LIVE).write_text((box.root / "usr/local/lib/intercom-vswitcher/hub.conf").read_text())
    box.release("9.9.5")
    assert box.row().startswith("FAIL|")
    r = box.install()
    assert r.returncode == 0, r.stdout + r.stderr
    assert "v9.9.5" in (box.root / LIVE).read_text() and "try-restart intercom-hub.service intercom-picture.service" in box.calls()
    assert not (box.root / "usr/local/lib/intercom-vswitcher/v9.9.4").exists() and box.row().startswith("OK|")
    n = len(box.calls())
    assert box.install().returncode == 0 and "try-restart" not in "".join(box.calls()[n:])


@pytest.mark.parametrize("bad", [{"picture": False}, {"toml": 'ndi_source_name = "x"\n'}])
def test_a_release_that_cannot_do_it_is_refused_and_the_old_one_stays(box, bad):
    box.install()
    box.release("9.9.6", **bad)
    r = box.install()
    assert r.returncode == 1 and "intercom" in r.stderr
    assert "v9.9.4" in (box.root / "usr/local/lib/intercom-vswitcher/hub.conf").read_text()
    assert (box.root / "usr/local/bin/intercom-picture").read_text() == "#!/bin/sh\n# 9.9.4\n"


def test_a_box_without_vswitcher_gets_nothing(box):
    assert box.install(box="stream-pp").returncode == 0
    assert not (box.root / "usr").exists() and box.row(box="stream-pp").startswith("NOTE|")


def test_the_real_pin_setup_and_verify():
    pin = (REPO / "scripts" / "intercom-vswitcher-release.pin").read_text()
    tag = re.search(r"^INTERCOM_RELEASE_TAG=v(\d+)\.(\d+)\.(\d+)$", pin, re.M)
    assert tuple(map(int, tag.groups())) >= (1, 9, 78), "an older hub has no picture from vswitcher"
    setup = (REPO / "scripts" / "setup-strih.sh").read_text()
    assert setup.index("strih_vswitcher_install ") < setup.index("strih_intercom_vswitcher_install ")
    verify = (REPO / "scripts" / "verify-strih.sh").read_text()
    assert 'strih_intercom_vswitcher_pin_env "$CUTTER"' in verify
