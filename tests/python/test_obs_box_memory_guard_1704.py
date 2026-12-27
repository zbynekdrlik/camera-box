"""issues 1704 / 1706: the remoteos agent cannot take the memory of the picture, and vswitcher may lock its own."""
import os
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
BASE = REPO / "scripts" / "lib" / "obs-box-baseline.sh"
VERIFY = REPO / "scripts" / "lib" / "obs-box-baseline-verify.sh"


def test_the_item_writes_both_drop_ins_and_reloads(tmp_path):
    stub = tmp_path / "bin"
    stub.mkdir()
    (stub / "systemctl").write_text('#!/bin/bash\necho "$*" >> "%s"\n' % (tmp_path / "calls"))
    (stub / "systemctl").chmod(0o755)
    me = subprocess.run(["stat", "-c", "%U:%G", str(tmp_path)], capture_output=True, text=True).stdout.strip()
    agent, user = tmp_path / "a.service.d" / "90.conf", tmp_path / "user@.service.d" / "m.conf"
    r = subprocess.run(["bash", "-c", 'set -euo pipefail\n. "$0"\nobs_box_memory_guard "$@"', str(BASE), str(agent), str(user), me],
                       capture_output=True, text=True, timeout=60, env=dict(os.environ, PATH="%s:%s" % (stub, os.environ["PATH"])))
    assert r.returncode == 0, r.stdout + r.stderr
    assert agent.read_text().splitlines()[1:] == ["[Service]", "MemoryMax=2147483648", "MemorySwapMax=0", "OOMPolicy=continue"]
    assert user.read_text().splitlines()[1:] == ["[Service]", "LimitMEMLOCK=infinity"]
    assert (tmp_path / "calls").read_text() == "daemon-reload\n"


@pytest.mark.parametrize("files, live, want", [("1", "2147483648,0", "OK"), ("0", "2147483648,0", "FAIL"),
                                               ("1", "infinity,infinity", "FAIL"), ("1", "2147483648,infinity", "FAIL"), ("", "", "FAIL")])
def test_the_grader_wants_the_files_and_the_bound_in_force(files, live, want):
    r = subprocess.run(["bash", "-c", '. "$0"\nobs_box_baseline_verdict <<<"$1"', str(VERIFY),
                        "gather_done=1\nmemory_guard=%s\nmemory_guard_agent=%s\n" % (files, live)],
                       capture_output=True, text=True, timeout=60)
    rows = [ln.split("|") for ln in r.stdout.splitlines() if ln.startswith("memory-guard|")]
    assert len(rows) == 1 and rows[0][1] == want, r.stdout


def test_both_setups_install_it():
    for name in ("setup-strih.sh", "setup-imag.sh"):
        assert (REPO / "scripts" / name).read_text().count("obs_box_memory_guard || fail") == 1, name
