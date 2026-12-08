"""8.12.2026 (obs v0.4.81 deploy to strih-snv): the driver step's "is nvidia-driver-595-open
installed?" check matched only `Status: install ok installed`. A HELD package reads
`Status: hold ok installed` (setup holds every NVIDIA package), so the check said "not installed",
setup ran `apt-get install -y nvidia-driver-595-open`, apt tried the newer archive driver against the
held libs and the whole setup-strih run FAILed with the box's OBS stopped. The check must take a
held package as installed, and still refuse a removed-not-purged one."""
import os
import re
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
LIB = REPO / "scripts" / "lib" / "obs-box-baseline.sh"


def _check_cmd():
    m = re.search(r"elif ! (dpkg -s nvidia-driver-595-open[^\n]*?); then", LIB.read_text())
    assert m, "the driver step's installed-check moved"
    return m.group(1)


@pytest.mark.parametrize("status,installed", [
    ("install ok installed", True),
    ("hold ok installed", True),
    ("deinstall ok config-files", False),
])
def test_the_driver_installed_check(tmp_path, status, installed):
    fake = tmp_path / "dpkg"
    fake.write_text("#!/bin/sh\nprintf 'Package: nvidia-driver-595-open\\nStatus: %s\\n'\n" % status)
    fake.chmod(0o755)
    env = dict(os.environ, PATH="%s:%s" % (tmp_path, os.environ["PATH"]))
    r = subprocess.run(["bash", "-c", "set -o pipefail; " + _check_cmd()], env=env)
    assert (r.returncode == 0) == installed, (status, r.returncode)
