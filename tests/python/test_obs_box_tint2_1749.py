"""issue 1749 -- the pinned panel program of the OBS boxes (scripts/lib/obs-box-tint2.sh)."""
import hashlib
import os
import pathlib
import re
import subprocess

import pytest

REPO = pathlib.Path(__file__).resolve().parents[2]
VERSION = "17.0.1-1.2build1+mediabox1"
TAG = "tint2-17.0.1-mediabox1"
ASSET = TAG + "-linux-amd64.deb"


class Box:
    """A box with the package VERSION_FILE says; apt-get installs what the file it is given holds."""

    def __init__(self, tmp):
        self.tmp, self.calls = tmp, tmp / "calls"
        self.have = tmp / "have"
        self.release = tmp / "release" / TAG
        self.release.mkdir(parents=True)
        (self.release / ASSET).write_bytes(VERSION.encode())
        (tmp / "bin").mkdir()
        self.tool("dpkg-query", '[ -e %s ] || exit 1\nprintf "installed %%s" "$(cat %s)"' % (self.have, self.have))
        self.tool("apt-get", 'echo "apt-get $*" >> %s\ncp "${@: -1}" %s' % (self.calls, self.have))
        self.tool("apt-mark", 'echo "apt-mark $*" >> %s' % self.calls)
        self.pin(hashlib.sha256(VERSION.encode()).hexdigest())

    def tool(self, name, body):
        f = self.tmp / "bin" / name
        f.write_text("#!/bin/bash\n%s\n" % body)
        f.chmod(0o755)

    def pin(self, sha):
        (self.tmp / "pin").write_text("TINT2_RELEASE_TAG=%s\nTINT2_RELEASE_VERSION=%s\nTINT2_RELEASE_SHA256=%s\n" % (TAG, VERSION, sha))

    def run(self, call):
        env = dict(os.environ, PATH="%s/bin:%s" % (self.tmp, os.environ["PATH"]), OBS_BOX_TINT2_PIN_FILE=str(self.tmp / "pin"),
                   OBS_BOX_TINT2_URL="file://%s" % (self.tmp / "release"), OBS_BOX_TINT2_CACHE=str(self.tmp / "cache"))
        return subprocess.run(["bash", "-c", '. "$1"; %s "$2"' % call, "t", str(REPO / "scripts/lib/obs-box-tint2.sh"), str(self.tmp)],
                              env=env, capture_output=True, text=True, timeout=30)


@pytest.fixture
def box(tmp_path):
    return Box(tmp_path)


@pytest.mark.parametrize("before", [None, "17.0.1-1.2build1", "17.0.2-1"])
def test_the_pinned_package_replaces_any_other_and_is_held(box, before):
    if before:
        box.have.write_text(before)
    r = box.run("obs_box_tint2_install")
    assert (r.returncode, r.stdout.strip()) == (0, "written"), r.stderr
    assert box.have.read_text() == VERSION
    calls = box.calls.read_text()
    assert "--allow-change-held-packages" in calls and "--allow-downgrades" in calls and "apt-mark hold tint2" in calls


def test_a_box_that_has_it_is_left_alone(box):
    box.have.write_text(VERSION)
    r = box.run("obs_box_tint2_install")
    assert (r.returncode, r.stdout.strip()) == (0, "kept") and not box.calls.exists()


def test_a_package_that_is_not_the_pinned_one_is_never_installed(box):
    box.pin("0" * 64)
    r = box.run("obs_box_tint2_install")
    assert r.returncode == 1 and "not the pinned one" in r.stderr
    assert not box.calls.exists() and not list((box.tmp / "cache").iterdir())


@pytest.mark.parametrize("have,want", [(None, "FAIL|(panel-pkg)"), ("17.0.1-1.2build1", "FAIL|(panel-pkg)"), (VERSION, "OK|(panel-pkg)")])
def test_verify_grades_the_version(box, have, want):
    if have:
        box.have.write_text(have)
    r = box.run("obs_box_tint2_grade_row")
    assert r.returncode == 0 and r.stdout.startswith(want) and r.stdout.count("\n") == 1


def test_the_pin_the_build_and_the_workflow_name_one_package():
    pin = dict(ln.split("=", 1) for ln in (REPO / "scripts/tint2-release.pin").read_text().splitlines() if not ln.startswith("#"))
    build = (REPO / "packaging/tint2/build.sh").read_text()
    assert "VERSION=%s " % pin["TINT2_RELEASE_VERSION"] in build and "ASSET=%s-linux-amd64.deb" % pin["TINT2_RELEASE_TAG"] in build
    assert "TAG: %s\n" % pin["TINT2_RELEASE_TAG"] in (REPO / ".github/workflows/tint2.yml").read_text()
    assert re.fullmatch("[0-9a-f]{64}", pin["TINT2_RELEASE_SHA256"]) and pin["TINT2_RELEASE_SHA256"] != "0" * 64
