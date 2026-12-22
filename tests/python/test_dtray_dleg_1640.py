"""issue 1640: verify-strih reads `dtray --print` from inside dleg.slice.

strih-snv, 22.12.2026: dstack's filter lets only dleg.slice send on the Dante leg, so a `dtray --print` of the
verify's own shell asked nobody and both running devices graded "not running"."""
import os
import subprocess
from pathlib import Path

import pytest

_LIB = Path(__file__).resolve().parents[2] / "scripts" / "lib" / "dtray.sh"


@pytest.mark.parametrize("uid,has_slice,want", [
    ("1000", True, ["--user", "--slice=dleg.slice"]),
    ("0", True, ["--slice=dleg.slice"]),
    ("1000", False, None),
])
def test_print_runs_in_the_approved_slice_when_the_box_has_one(tmp_path, uid, has_slice, want):
    log = tmp_path / "run.log"
    fakes = {
        "id": "echo %s\n" % uid,
        "systemctl": "case \"$*\" in *'cat dleg.slice') exit %d ;; esac; exit 9\n" % (0 if has_slice else 1),
        "systemd-run": "echo \"$*\" >> '%s'\nwhile [ \"${1#-}\" != \"$1\" ]; do shift; done\nexec \"$@\"\n" % log,
        "dtray": "[ \"$1\" = --print ] && echo 'dstack: 2 devices, ok'; exit 3\n",
    }
    for name, body in fakes.items():
        (tmp_path / name).write_text("#!/bin/bash\n" + body)
        (tmp_path / name).chmod(0o755)
    env = dict(os.environ, PATH="%s:%s" % (tmp_path, os.environ["PATH"]), DTRAY_BIN=str(tmp_path / "dtray"))
    r = subprocess.run(["bash", "-c", '. "%s"; dtray_print; echo "rc=$?"' % _LIB], env=env, capture_output=True,
                       text=True, timeout=30)
    assert r.stdout == "dstack: 2 devices, ok\nrc=3\n", r.stdout + r.stderr
    if want is None:
        assert not log.exists()
        return
    args = log.read_text().split()
    assert ("--user" in args) == ("--user" in want) and "--slice=dleg.slice" in args
    assert {"--pipe", "--wait", "--collect", "--quiet"} <= set(args)


def test_the_verify_row_uses_it():
    row = _LIB.read_text().split("\ndtray_devices_row() {", 1)[1].split("\n}\n", 1)[0]
    assert 'out="$(dtray_print 2>/dev/null)"' in row and "--print 2>/dev/null)" not in row
