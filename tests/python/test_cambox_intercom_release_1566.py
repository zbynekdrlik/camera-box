"""issue 1566 -- the intercom-cambox pin, its fetch, and the TEST build for one named camera.

scripts/lib/cambox-intercom-release.sh. Downloads come from a file:// directory and a fake `gh`.
"""
import hashlib
import os
import pathlib
import subprocess
import sys

import pytest

REPO = pathlib.Path(__file__).resolve().parents[2]
LIB = REPO / "scripts" / "lib" / "cambox-intercom-release.sh"
ASSET = "intercom-cambox-linux-amd64.tar.gz"
COMMIT, RUN = "c" * 40, "41001425945"
DATA = b"package bytes\n"
SHA = hashlib.sha256(DATA).hexdigest()

_GH = r'''
import os, shutil, sys
with open(os.environ["GH_LOG"], "a") as f:
    f.write(" ".join(sys.argv[1:]) + "\n")
if sys.argv[1:3] == ["run", "view"]:
    print(os.environ["GH_VIEW"])
elif sys.argv[1:3] == ["run", "download"]:
    shutil.copytree(os.environ["GH_FILES"], sys.argv[sys.argv.index("-D") + 1])
else:
    sys.exit(1)
'''


class Tree:
    def __init__(self, tmp):
        self.root = tmp / "tree"
        (self.root / "scripts").mkdir(parents=True)
        self.url, self.files, self.bin, self.gh = tmp / "url", tmp / "files", tmp / "bin", tmp / "gh.log"
        for d in (self.url / "v1.2.3", self.files / "artifact", self.bin):
            d.mkdir(parents=True)
        self.release(DATA)
        (self.files / "artifact" / ASSET).write_bytes(DATA)
        (self.files / "artifact" / "other.txt").write_text("x")
        (self.bin / "gh").write_text(f"#!{sys.executable}\n{_GH}")
        (self.bin / "gh").chmod(0o755)
        self.view = f"{COMMIT} completed success"

    def release(self, data, said=None):
        (self.url / "v1.2.3" / ASSET).write_bytes(data)
        (self.url / "v1.2.3" / f"{ASSET}.sha256").write_text(f"{said or hashlib.sha256(data).hexdigest()}  {ASSET}\n")

    def pin(self, tag="v1.2.3", sha=SHA, extra=""):
        (self.root / "scripts/cambox-intercom-release.pin").write_text(
            f"# a comment\nINTERCOM_CAMBOX_RELEASE_TAG={tag}\nINTERCOM_CAMBOX_RELEASE_SHA256={sha}\n{extra}")

    def test(self, drop="", extra="", **kw):
        v = {"CAMERA": "cam7", "RUN_ID": RUN, "COMMIT": COMMIT, "SHA256": SHA, **kw}
        (self.root / "scripts/cambox-intercom-test-build.pin").write_text(
            "".join(f"INTERCOM_CAMBOX_TEST_{k}={x}\n" for k, x in v.items() if k != drop) + extra)

    def run(self, body):
        env = {"PATH": f"{self.bin}:/usr/bin:/bin", "HOME": str(self.root), "GH_LOG": str(self.gh),
               "GH_VIEW": self.view, "GH_FILES": str(self.files),
               "CAMBOX_INTERCOM_RELEASE_URL": f"file://{self.url}"}
        r = subprocess.run(["/bin/bash", "-c", f'set -euo pipefail\n. "{LIB}"\n{body}', "h", str(self.root)],
                           env=env, capture_output=True, text=True, timeout=60)
        assert "unbound variable" not in r.stderr and "command not found" not in r.stderr, r.stderr
        return r

    def refused(self, body, why):
        r = self.run(body)
        assert r.returncode == 1 and r.stdout == "" and why in r.stderr, (r.stdout, r.stderr)
        assert not list(self.root.rglob(ASSET)) and not list(self.root.rglob(".fetch*")), "nothing unproved is kept"


FETCH = 'cambox_intercom_fetch "$1" {0}'
FOR = 'cambox_intercom_build_for "$1" {0}'


# Stage 2: the ONE pinned release (owner approved the ~13 ms latency, 6.12.2026). No test build is
# declared, so every camera resolves to it, decided from the tree alone (no network).
PINNED_TAG = "v1.9.54"
PINNED_SHA = "580d3e9b80c081f1338a1a62e33d28fffb171e77fbb7b9b15f16a382ddd0d95c"


def test_the_fleet_pins_exactly_one_release_and_no_test_build():
    assert [p.name for p in (REPO / "scripts").glob("cambox-intercom*.pin")] == ["cambox-intercom-release.pin"]
    text = (REPO / "scripts" / "cambox-intercom-release.pin").read_text()
    keys = [ln.split("=", 1)[0] for ln in text.splitlines() if ln and not ln.startswith("#")]
    assert keys == ["INTERCOM_CAMBOX_RELEASE_TAG", "INTERCOM_CAMBOX_RELEASE_SHA256"]
    for n in range(1, 8):
        r = subprocess.run(["/bin/bash", "-c", f'. "{LIB}"; cambox_intercom_build_for "{REPO}" cam{n}'],
                           env={"PATH": "/nonexistent:/usr/bin:/bin"}, capture_output=True, text=True, timeout=60)
        assert r.returncode == 0 and r.stdout == f"release {PINNED_TAG} {PINNED_SHA}\n", r.stderr


def test_a_missing_pin_never_reaches_a_download(tmp_path):
    t = Tree(tmp_path)
    t.refused(FETCH.format("cam7"), "Nothing else may be installed")
    assert not t.gh.exists() and not (t.root / "intercom-cambox-release").exists()


@pytest.mark.parametrize("kw, why", [
    ({"tag": "latest"}, "no exact release tag"), ({"tag": "v1.2"}, "no exact release tag"),
    ({"tag": "v1.2.3-rc1"}, "no exact release tag"), ({"tag": ""}, "has no INTERCOM_CAMBOX_RELEASE_TAG"),
    ({"sha": ""}, "has no INTERCOM_CAMBOX_RELEASE_SHA256"), ({"sha": "a" * 63}, "is no sha256"),
    ({"sha": "TBD"}, "is no sha256"), ({"sha": SHA.upper()}, "is no sha256"),
    ({"extra": "INTERCOM_CAMBOX_RELEASE_TAG=v9.9.9\n"}, "INTERCOM_CAMBOX_RELEASE_TAG twice"),
    ({"extra": f"INTERCOM_CAMBOX_TEST_COMMIT={COMMIT}\n"}, "unknown line"), ({"extra": "v1.2.3\n"}, "unknown line"),
])
def test_a_bad_release_pin_is_refused(tmp_path, kw, why):
    t = Tree(tmp_path)
    t.pin(**kw)
    t.refused(FETCH.format("cam3"), why)


def test_a_release_is_proved_by_the_pin_and_by_its_own_sha256(tmp_path):
    t = Tree(tmp_path)
    t.pin()
    r = t.run(FETCH.format("cam3"))
    path = pathlib.Path(r.stdout.strip())
    assert r.returncode == 0 and path.read_bytes() == DATA and path.parent.name == "v1.2.3", r.stderr
    assert path.parent.parent == t.root / "intercom-cambox-release"
    for f in (t.url / "v1.2.3").iterdir():
        f.unlink()
    assert t.run(FETCH.format("cam3")).stdout.strip() == str(path), "a proved package needs no network"
    path.write_bytes(b"changed")
    r = t.run(FETCH.format("cam3"))
    assert r.returncode == 1 and r.stdout == "" and "cannot fetch" in r.stderr, "changed bytes are not used"
    assert "/intercom-cambox-release/" in (REPO / ".gitignore").read_text().splitlines()


def test_wrong_release_bytes_are_refused(tmp_path):
    t = Tree(tmp_path)
    t.pin()
    t.release(b"other bytes")
    t.refused(FETCH.format("cam3"), "the declaration says")
    t.release(DATA, said="0" * 64)
    t.refused(FETCH.format("cam3"), "its own .sha256 says 000")
    (t.url / "v1.2.3" / f"{ASSET}.sha256").unlink()
    t.refused(FETCH.format("cam3"), "never another build")


def test_the_test_build_is_only_for_its_camera(tmp_path):
    t = Tree(tmp_path)
    t.test()
    assert t.run(FOR.format("cam7")).stdout == f"test {RUN} {COMMIT} {SHA}\n"
    for n in range(1, 7):
        t.refused(FOR.format(f"cam{n}"), f"the declared TEST build is only for cam7, never for cam{n}")
        t.refused(FETCH.format(f"cam{n}"), "no intercom-cambox release is pinned")
    assert not t.gh.exists(), "no download was tried for another camera"
    t.refused(FOR.format("cam99"), "no known camera")


def test_a_test_build_and_a_release_pin_together_are_refused_for_every_camera(tmp_path):
    # Review 1566 (blue 5): a TEST build must never silently win over the fleet's release.
    t = Tree(tmp_path)
    t.pin()
    t.test()
    for n in range(1, 8):
        t.refused(FOR.format(f"cam{n}"), "both a release pin and a TEST build declaration exist")
        t.refused(FETCH.format(f"cam{n}"), "both a release pin and a TEST build declaration exist")
    assert not t.gh.exists()


@pytest.mark.parametrize("kw, why", [
    ({"drop": "CAMERA"}, "has no INTERCOM_CAMBOX_TEST_CAMERA"), ({"drop": "RUN_ID"}, "has no INTERCOM_CAMBOX_TEST_RUN_ID"),
    ({"drop": "COMMIT"}, "has no INTERCOM_CAMBOX_TEST_COMMIT"), ({"drop": "SHA256"}, "has no INTERCOM_CAMBOX_TEST_SHA256"),
    ({"CAMERA": "cam6 cam7"}, "exactly one camera"), ({"CAMERA": "all"}, "exactly one camera"),
    ({"CAMERA": "*"}, "exactly one camera"), ({"CAMERA": "cam99"}, "no known camera"),
    ({"extra": "INTERCOM_CAMBOX_TEST_CAMERA=cam6\n"}, "INTERCOM_CAMBOX_TEST_CAMERA twice"),
    ({"RUN_ID": "latest"}, "no GitHub run id"), ({"COMMIT": "dev"}, "no full source commit"),
    ({"COMMIT": COMMIT[:12]}, "no full source commit"), ({"SHA256": "x" * 64}, "is no sha256"),
])
def test_an_incomplete_or_inexact_test_declaration_is_refused_for_every_camera(tmp_path, kw, why):
    t = Tree(tmp_path)
    t.pin()
    t.test(**kw)
    for cam in ("cam7", "cam3"):
        t.refused(FETCH.format(cam), why)
    assert t.run('cambox_intercom_test_note "$1" cam7').returncode == 1


def test_the_test_package_is_proved_by_its_commit_and_its_sha256(tmp_path):
    t = Tree(tmp_path)
    t.test()
    r = t.run(FETCH.format("cam7"))
    path = pathlib.Path(r.stdout.strip())
    assert r.returncode == 0 and path.read_bytes() == DATA, r.stderr
    assert path.parent.name == f"test-{RUN}-{COMMIT}"
    calls = t.gh.read_text().splitlines()
    assert calls[0].startswith(f"run view {RUN} -R zbynekdrlik/intercom ") and calls[1].startswith(f"run download {RUN} ")
    # another declared commit never reuses the package that was proved for this one
    t.test(COMMIT="d" * 40)
    r = t.run(FETCH.format("cam7"))
    assert r.returncode == 1 and "not a successful run of the declared commit" in r.stderr


@pytest.mark.parametrize("view", [f"{'d' * 40} completed success", f"{COMMIT} completed failure",
                                  f"{COMMIT} in_progress ", "", f"{COMMIT[:12]} completed success"])
def test_a_wrong_commit_or_an_unfinished_run_is_refused_before_the_download(tmp_path, view):
    t = Tree(tmp_path)
    t.test()
    t.view = view
    t.refused(FETCH.format("cam7"), "not a successful run of the declared commit")
    assert "run download" not in t.gh.read_text()


def test_wrong_test_bytes_and_an_ambiguous_artifact_are_refused(tmp_path):
    t = Tree(tmp_path)
    t.test()
    (t.files / "artifact" / ASSET).write_bytes(b"other")
    t.refused(FETCH.format("cam7"), "the declaration says")
    (t.files / "artifact" / ASSET).write_bytes(DATA)
    (t.files / "second").mkdir()
    (t.files / "second" / ASSET).write_bytes(DATA)
    t.refused(FETCH.format("cam7"), "holds 2 files named")
    for f in t.files.rglob(ASSET):
        f.unlink()
    t.refused(FETCH.format("cam7"), "holds 0 files named")


def test_the_note_names_the_test_build_for_its_camera_only(tmp_path):
    t = Tree(tmp_path)
    assert t.run('cambox_intercom_test_note "$1" cam7').stdout == ""
    t.test()
    note = t.run('cambox_intercom_test_note "$1" cam7').stdout
    assert "TEST BUILD declared for cam7 only, not a release" in note
    assert RUN in note and COMMIT in note and SHA in note
    r = t.run('cambox_intercom_test_note "$1" cam5')
    assert (r.returncode, r.stdout) == (0, "")
    assert os.path.exists(LIB)
