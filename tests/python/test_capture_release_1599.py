"""issue 1599: camera-box and its measuring tools are the pinned vstack release (scripts/capture-release.pin).

scripts/lib/capture-release.sh is run for real against a file:// release built here; the version readers
(the gate's main pin, the [0/8] aligns, the rig pin conformance) are run against git trees.
"""
import hashlib
import pathlib
import re
import subprocess
import tarfile

import pytest

REPO = pathlib.Path(__file__).resolve().parents[2]
LIB = REPO / "scripts/lib"
COMMIT = "8af5c43831" + "a" * 30
TOOLS = ["av-restart-sync-gate", "vcapture-probe", "frame-probe", "frozen-camera-gate", "genlock-jitter-report",
         "jxs-recv-probe", "mv-fps-gate", "ndi-recv-probe", "obs-watchdog-gate", "phase-sync-active-floor-gate",
         "phase-sync-gate", "recording-verdict", "render-budget-gate", "zero-loss-restart-gate"]
EXES = {"recording-verdict.exe": "VERDICT", "obs-watchdog-gate.exe": "WATCHDOG", "obs-self-heal-gate.exe": "SELF_HEAL"}


def bash(body, *args, **env):
    return subprocess.run(["bash", "-c", "set -euo pipefail; " + body, "t", *map(str, args)], text=True,
                          capture_output=True, timeout=60, env={"PATH": "/usr/bin:/bin", "HOME": "/nonexistent", **env})


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


@pytest.fixture
def release(tmp_path, request):
    """A release v1.9.0 on disk + the pin that names it."""
    rel = tmp_path / "rel/v1.9.0"
    rel.mkdir(parents=True)
    codec = getattr(request, "param", True)

    def tar(name, members):
        src = tmp_path / ("src-" + name)
        src.mkdir()
        with tarfile.open(rel / name, "w:gz") as t:
            for m in members:
                (src / m).write_text("#!/bin/sh\necho 'vcapture 1.9.0+g%s'\n%s"
                                     % (COMMIT[:10], "# svt_jpeg_xs_encoder\n" if codec else ""))
                (src / m).chmod(0o755)
                t.add(src / m, "./" + m)
        return sha(rel / name)
    lines = ["CAPTURE_RELEASE_TAG=v1.9.0", "CAPTURE_RELEASE_COMMIT=" + COMMIT,
             "CAPTURE_LINUX_SHA256=" + tar("vcapture-linux-amd64.tar.gz", ["vcapture"]),
             "CAPTURE_PROBE_SHA256=" + tar("vcapture-probe-tools-linux-amd64.tar.gz", TOOLS)]
    for name, key in EXES.items():
        (rel / name).write_text(name)
        lines.append(f"CAPTURE_{key}_EXE_SHA256=" + sha(rel / name))
    pin = tmp_path / "pin"
    pin.write_text("\n".join(lines) + "\n")
    return {"CAPTURE_RELEASE_PIN_FILE": str(pin), "CAPTURE_RELEASE_URL": f"file://{tmp_path}/rel"}, rel, pin


FETCH = '. "$1"; capture_release_fetch / "$2" "$3"'


def test_every_set_is_fetched_and_the_programs_are_the_pinned_build(release, tmp_path):
    env, _, _ = release
    out = tmp_path / "out"
    for kind in ("linux", "probe", "windows"):
        r = bash(FETCH, LIB / "capture-release.sh", kind, out, **env)
        assert r.returncode == 0, r.stderr
    assert {p.name for p in out.iterdir()} == {"vcapture", *TOOLS, *EXES}
    r = bash('. "$1"; capture_release_check_binary / "$2"', LIB / "capture-release.sh", out / "vcapture", **env)
    assert (r.returncode, r.stdout) == (0, "1.9.0+g8af5c43831\n")


@pytest.mark.parametrize("kind,asset", [("linux", "vcapture-linux-amd64.tar.gz"),
                                        ("probe", "vcapture-probe-tools-linux-amd64.tar.gz"),
                                        ("windows", "obs-self-heal-gate.exe")])
def test_other_bytes_or_no_bytes_are_refused_and_leave_nothing(release, tmp_path, kind, asset):
    env, rel, _ = release
    out = tmp_path / "out"
    (rel / asset).write_bytes(b"another build")
    r = bash(FETCH, LIB / "capture-release.sh", kind, out, **env)
    assert r.returncode != 0 and "the pin says" in r.stderr
    (rel / asset).unlink()
    r = bash(FETCH, LIB / "capture-release.sh", kind, out, **env)
    assert r.returncode != 0 and "never another build" in r.stderr
    assert not (out / asset).exists() and not (out / "vcapture").exists()


@pytest.mark.parametrize("kind,program", [("linux", "vcapture"), ("probe", "vcapture-probe")])
@pytest.mark.parametrize("release", [False], indirect=True)
def test_a_camera_program_without_the_jpeg_xs_encoder_is_refused(release, tmp_path, kind, program):
    env, _, _ = release
    r = bash(FETCH, LIB / "capture-release.sh", kind, tmp_path / "out", **env)
    assert r.returncode != 0 and f"{program} has no JPEG XS encoder" in r.stderr
    assert not list((tmp_path / "out").iterdir())


def test_a_release_without_one_of_the_tools_is_refused(release, tmp_path):
    env, _, _ = release
    r = bash('. "$1"; CAPTURE_PROBE_TOOLS="$CAPTURE_PROBE_TOOLS new-gate"; capture_release_fetch / probe "$2"',
             LIB / "capture-release.sh", tmp_path / "out", **env)
    assert r.returncode != 0 and "has no program new-gate" in r.stderr
    assert not list((tmp_path / "out").iterdir())


def test_a_windows_set_that_fails_at_its_last_program_leaves_none(release, tmp_path):
    env, rel, _ = release
    (rel / "obs-self-heal-gate.exe").unlink()
    r = bash(FETCH, LIB / "capture-release.sh", "windows", tmp_path / "out", **env)
    assert r.returncode != 0 and not list((tmp_path / "out").iterdir())


@pytest.mark.parametrize("version", ["1.9.0+g0123456789", "1.9.1+g8af5c43831", "1.9.0", ""])
def test_a_binary_of_another_build_is_refused(release, tmp_path, version):
    b = tmp_path / "vcapture"
    b.write_text("#!/bin/sh\necho 'vcapture %s'\n" % version)
    b.chmod(0o755)
    r = bash('. "$1"; capture_release_check_binary / "$2"', LIB / "capture-release.sh", b, **release[0])
    assert r.returncode != 0 and "the pin is 1.9.0+g8af5c43831" in r.stderr


@pytest.mark.parametrize("edit", [lambda t: t.replace("v1.9.0", "latest"), lambda t: t + "CAPTURE_RELEASE_TAG=v2.0.0\n",
                                  lambda t: t.replace(COMMIT, COMMIT[:10]), lambda t: ""])
def test_a_malformed_pin_names_no_build(release, edit):
    env, _, pin = release
    pin.write_text(edit(pin.read_text()))
    r = bash('. "$1"; capture_release_expected /', LIB / "capture-release.sh", **env)
    assert r.returncode != 0 and r.stdout == "" and "capture-release:" in r.stderr


def test_the_checked_in_pin_is_complete():
    body = '. "$1"; capture_release_expected "$2"; for k in LINUX PROBE VERDICT_EXE WATCHDOG_EXE SELF_HEAL_EXE; do ' \
           '_capture_field "$2" "CAPTURE_${k}_SHA256" 64; done'
    r = bash(body, LIB / "capture-release.sh", REPO)
    assert r.returncode == 0, r.stderr
    assert len(r.stdout.split()) == len(set(r.stdout.split())) == 6


def _git(d, *a):
    subprocess.run(["git", "-C", str(d), "-c", "user.name=t", "-c", "user.email=t@t", *a], check=True,
                   capture_output=True)


@pytest.fixture
def tree(tmp_path):
    """A checkout whose origin/main is a bare repo; commit(files) pushes to it."""
    bare, work = tmp_path / "bare", tmp_path / "work"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(bare)], check=True)
    subprocess.run(["git", "init", "-q", "-b", "main", str(work)], check=True)
    _git(work, "remote", "add", "origin", str(bare))
    for rel in ("scripts/camera-box-version-gate.sh", "scripts/lib"):
        dst = work / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(["cp", "-r", str(REPO / rel), str(dst)], check=True)

    def commit(**files):
        for name, text in files.items():
            p = work / {"cargo": "Cargo.toml", "pin": "scripts/capture-release.pin"}[name]
            p.write_text(text)
        _git(work, "add", "-A")
        _git(work, "commit", "-qm", "x")
        _git(work, "push", "-q", "origin", "main")
        _git(work, "fetch", "-q", "origin")
    return work, commit


CARGO = '[workspace.package]\nversion = "1.8.36"\n'
PIN = "CAPTURE_RELEASE_TAG=v1.9.0\nCAPTURE_RELEASE_COMMIT=%s\n" % COMMIT


def _main_pin(work):
    r = bash('. "$1"; read_main_capture_version', work / "scripts/camera-box-version-gate.sh")
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


def test_the_gate_reads_mains_pin_and_never_its_cargo_toml(tree):
    work, commit = tree
    commit(cargo=CARGO)
    assert _main_pin(work) == "", "a main without the pin file is UNKNOWN"
    commit(pin=PIN)
    assert _main_pin(work) == "1.9.0"
    commit(pin="CAPTURE_RELEASE_TAG=latest\n")
    assert _main_pin(work) == "", "an unreadable pin is UNKNOWN, never this repo's own version"


def test_the_rig_accepts_mains_build_and_the_candidates(tree):
    work, commit = tree
    older = PIN.replace("v1.9.0", "v1.8.9")
    commit(cargo=CARGO, pin=older)
    body = '. "$1"; _rig_pin_camera_box_accept "$2"'
    build = "+g" + re.search(r"^CAPTURE_RELEASE_COMMIT=([0-9a-f]{40})$", PIN, re.M).group(1)[:10]
    lib = LIB / "rig-pin-conformance.sh"
    (work / "scripts/capture-release.pin").write_text(PIN)
    assert bash(body, lib, work).stdout.split() == ["1.8.9" + build, "1.9.0" + build]
    commit(pin=PIN)
    assert bash(body, lib, work).stdout.split() == ["1.9.0" + build]


@pytest.mark.parametrize("lib,fn", [("camera-box-parity-align.sh", "cambox_align_candidate_version"),
                                    ("frame-probe-parity-align.sh", "frame_probe_align_candidate_version")])
def test_the_aligns_candidate_is_the_pin(release, lib, fn):
    r = bash('. "$1"; %s' % fn, LIB / lib, **release[0])
    assert (r.returncode, r.stdout.strip()) == (0, "1.9.0"), r.stderr
    r = bash('. "$1"; %s' % fn, LIB / lib, CAPTURE_RELEASE_PIN_FILE="/nonexistent")
    assert (r.returncode, r.stdout) == (0, "")


def test_ci_publishes_the_pinned_bytes_and_builds_none():
    ci = (REPO / ".github/workflows/ci.yml").read_text()
    build = ci[ci.index("\n  build:\n"):ci.index("\n  security:\n")]
    for kind in ("linux dist", "probe dist-probe", "windows dist-win"):
        assert "capture_release_fetch . " + kind in build
    assert [ln.strip() for ln in build.splitlines() if "cargo build" in ln] == ["run: cargo build --release -p mediabox-status"]
