"""issue 1599 (dcontroller issue 259 point 5): the helper bundle is closed, honest and reproducible.

- the real tree: scripts/mediabox-helpers.txt is exactly what the rig scripts need from the box side,
  closed over what each file sources, imports, runs or reads;
- a small repo with one planted fault each: the check names every kind of fault (so it can fail);
- the builder: the same commit gives the same bytes, from the commit and never from the working tree;
- the bundle of HEAD, unpacked into an empty directory: every helper sources or imports there;
- release.yml builds the three assets with the real step and attaches them, or fails.
"""
import gzip
import hashlib
import io
import json
import os
import re
import site
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest
import yaml

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))
import mediabox_helpers as mh  # noqa: E402

ASSETS = ("mediabox-helpers.tar.gz", "mediabox-helpers.tar.gz.sha256", "mediabox-helpers.manifest.json")


# --- the real tree -----------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def real():
    return mh.Bundle(mh.working_tree())


def test_the_real_list_is_closed_and_complete(real):
    problems = real.problems()
    assert not problems, "\n".join(problems) + (
        "\n\nPaste `python3 scripts/mediabox_helpers.py derive` into scripts/mediabox-helpers.txt; the rows "
        "of scripts/mediabox-helpers-boundary.txt are answered by hand (.claude/rules/mediabox-helpers.md)")


def test_the_agreed_files_are_in_and_the_lease_client_is_out(real):
    listed = set(real.listed)
    assert {"scripts/lib/stray-session-check.sh", "scripts/lib/obs-fleet.sh", "scripts/obs_phase2.py",
            "scripts/strih-boxes/strih-snv.env", "scripts/camera-set.sh"} <= listed
    assert "scripts/lib/rig-lease.sh" not in listed
    assert real.outside["scripts/lib/rig-lease.sh"][0] == "dcontroller"
    assert "scripts/lib/rig-heartbeat.sh" in real.needed_by("scripts/lib/rig-lease.sh")
    moves = {"scripts/rig-busy-gate.sh", "scripts/recording-e2e.sh", "scripts/rig-mode.sh",
             "scripts/deploy-genlock-fleet.sh", "scripts/drift-guard.sh"}
    assert not moves & listed, "a script that moves to dcontroller is no helper"


def test_what_rig_busy_gate_needs_from_the_box_side_is_in(real):
    needs = set(real.refs("scripts/rig-busy-gate.sh"))
    assert {"scripts/lib/obs-fleet.sh", "scripts/obs_phase2.py"} <= needs
    lazy = {"scripts/e2e_measurement_pins.py", "scripts/imag_scenes.py", "scripts/stream_dev_scene.py",
            "scripts/obs_fleet_table.py", "scripts/program_audio_vban.py"}
    assert lazy <= set(real.refs("scripts/obs_phase2.py")), "imports inside functions are references"
    assert lazy <= set(real.listed)


# --- a small repo with planted faults ----------------------------------------------------------------

SMALL = {
    "Cargo.toml": '[workspace.package]\nversion = "1.2.3"\n\n[package]\nname = "x"\n',
    "scripts/setup-box.sh": '#!/usr/bin/env bash\nHERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"\n'
                            '. "$HERE/lib/a.sh"\n. "$HERE/lib/lease.sh"\n',
    "scripts/rig-run.sh": '#!/usr/bin/env bash\nHERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"\n'
                          '. "$HERE/lib/a.sh"\n. "$HERE/lib/rig-only.sh"\n',
    "scripts/lib/rig-only.sh": "rig_only() { :; }\n",
    "scripts/lib/a.sh": 'here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"\n. "$here/b.sh"\n'
                        'a_run() { python3 "$here/../c.py"; . "$here/lease.sh"; }\n',
    "scripts/lib/b.sh": "b() { echo 'read scripts/lib/unrelated.sh for the story'; }\n",
    "scripts/lib/unrelated.sh": "unrelated() { :; }\n",
    "scripts/lib/lease.sh": "lease() { :; }\n",
    "scripts/c.py": '"""Docs name other.py only."""\n\n\ndef late():\n    import d\n    return d\n',
    "scripts/d.py": "D = 1\n",
    "scripts/other.py": "O = 1\n",
    "scripts/facts/one.env": "A=1\n",
    "systemd/one.service": "[Unit]\n",
    mh.LIST: "scripts/c.py\nscripts/d.py\nscripts/lib/a.sh\nscripts/lib/b.sh\n",
    mh.BOUNDARY: "# rows\nbox | scripts/setup-*.sh\noutside | scripts/lib/lease.sh | dcontroller | the lease moved\n",
}


def problems_of(files):
    return mh.Bundle(mh.Tree(files, files.__getitem__)).problems()


def test_the_small_repo_is_closed():
    assert problems_of(SMALL) == []


def extra(path, text):
    return {path: SMALL[path] + text}


@pytest.mark.parametrize("change, said", [
    (extra("scripts/lib/b.sh", '. "${BASH_SOURCE[0]%/*}/unrelated.sh"\n'),
     "scripts/lib/b.sh:2: needs scripts/lib/unrelated.sh"),
    (extra("scripts/lib/b.sh", "python3 scripts/other.py --now\n"), "scripts/lib/b.sh:2: needs scripts/other.py"),
    (extra("scripts/lib/b.sh", "state=\"$(ssh box 'cd /x && bash scripts/lib/unrelated.sh')\"\n"),
     "needs scripts/lib/unrelated.sh"),
    (extra("scripts/lib/b.sh", "python3 - <<'PY'\nimport other\nPY\n"), "scripts/lib/b.sh:3: needs scripts/other.py"),
    (extra("scripts/lib/b.sh", 'out="${B_PY:-$here/other.py}"\n'), "needs scripts/other.py"),
    (extra("scripts/lib/b.sh", "printf '%s/../other.py' \"$(dirname \"${BASH_SOURCE[0]}\")\"\n"),
     "needs scripts/other.py"),
    (extra("scripts/lib/b.sh", 'cp "$ROOT/systemd/one.service" /etc/systemd/system/\n'), "needs systemd/one.service"),
    (extra("scripts/lib/b.sh", 'B_UNIT=one.service\ncp "$ROOT/systemd/$B_UNIT" /etc/systemd/system/\n'),
     "needs systemd/one.service"),
    (extra("scripts/lib/b.sh", 'for f in "${BASH_SOURCE[0]%/*}"/../facts/*.env; do :; done\n'),
     "needs scripts/facts/one.env"),
    (extra("scripts/d.py", "import other\n"), "scripts/d.py:2: needs scripts/other.py"),
    (extra("scripts/d.py", "from other import O\n"), "scripts/d.py:2: needs scripts/other.py"),
    (extra("scripts/d.py", 'X = HERE / "other.py"\n'), "scripts/d.py:2: needs scripts/other.py"),
    (extra("scripts/d.py", 'X = HERE / "facts"\n'), "scripts/d.py:2: needs scripts/facts/one.env"),
    (extra("scripts/rig-run.sh", 'python3 "$HERE/../scripts/setup-box.sh"\n'), "add scripts/setup-box.sh"),
    ({mh.LIST: SMALL[mh.LIST] + "scripts/lib/zz-gone.sh\n"}, "scripts/lib/zz-gone.sh does not exist"),
    ({mh.LIST: SMALL[mh.LIST] + "scripts/lib/unrelated.sh\n"}, "drop scripts/lib/unrelated.sh"),
    ({mh.LIST: SMALL[mh.LIST] + "scripts/lib/lease.sh\n"}, "scripts/lib/lease.sh is dcontroller's"),
    ({mh.LIST: SMALL[mh.LIST].replace("scripts/d.py\n", "")}, "scripts/c.py:5: needs scripts/d.py"),
    ({mh.LIST: "scripts/d.py\n" + SMALL[mh.LIST]}, "sorted"),
    (extra("scripts/lib/b.sh", '. "$ROOT/scripts/lib/$name.sh"\n'), "scripts/lib/b.sh builds 1 repo file names"),
    (extra("scripts/d.py", 'X = HERE / f"{name}.py"\n'), "scripts/d.py builds 1 repo file names"),
    (extra(mh.BOUNDARY, "built | scripts/lib/b.sh | 1 | none\n"), "scripts/lib/b.sh builds 0 repo file names"),
    (extra(mh.BOUNDARY, "built | scripts/other.py | 1 | none\n"), "scripts/other.py answers for a file"),
    (extra(mh.BOUNDARY, "outside | scripts/lib/no.sh | x | y\n"), "the outside file scripts/lib/no.sh does not exist"),
    (extra("scripts/lib/b.sh", 'git -C "$r" show "$sha:x"\n'), "reads the repo through git"),
    (extra("scripts/lib/b.sh", 'B_PW="${B_PW:-hunter22}"\n'), "writes a login's password"),
    (extra("scripts/d.py", 'import os\npw = os.environ.get("IMAG_PW", "hunter22")\n'), "writes a login's password"),
    (extra("scripts/d.py", 'T = "ghp_' + "a1B2" * 9 + '"\n'), "holds a credential"),
    (extra("scripts/d.py", 'K = """-----BEGIN OPENSSH PRIVATE KEY-----\n' + "b3Bl" * 10 + '\n"""\n'), "holds a credential"),
])
def test_a_planted_fault_is_named(change, said):
    problems = problems_of({**SMALL, **change})
    assert any(said in line for line in problems), problems


@pytest.mark.parametrize("text", [
    "# . \"$here/unrelated.sh\"\n",                                 # a comment
    'echo "re-run scripts/lib/unrelated.sh by hand"\n',             # a message
    "cat <<'EOF'\nsee unrelated.sh\nEOF\n",                         # a here-document for a person
    'why="the old\n  unrelated.sh did this"\n',                     # a string over two lines
    "install -m 0755 x /usr/local/bin/unrelated.sh\n",              # a file on a box
    "systemctl restart one.service\n",                              # a unit on a box
])
def test_text_for_a_person_and_box_paths_are_no_reference(text):
    assert problems_of({**SMALL, **extra("scripts/lib/b.sh", text)}) == []


def test_a_malformed_boundary_row_is_refused():
    with pytest.raises(mh.BundleError, match="boundary.txt:4"):
        problems_of({**SMALL, **extra(mh.BOUNDARY, "outside | scripts/lib/b.sh | nobody\n")})


# --- the builder -------------------------------------------------------------------------------------

def run_git(repo, *args, when="1700000000 +0000"):
    env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
           "GIT_COMMITTER_EMAIL": "t@t", "GIT_AUTHOR_DATE": when, "GIT_COMMITTER_DATE": when,
           "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
    return subprocess.run(["git", "-C", str(repo), *args], env=env, check=True, capture_output=True, text=True).stdout


@pytest.fixture
def small_repo(tmp_path):
    repo = tmp_path / "repo"
    for path, text in SMALL.items():
        (repo / path).parent.mkdir(parents=True, exist_ok=True)
        (repo / path).write_text(text, encoding="utf-8")
    (repo / "scripts/lib/a.sh").chmod(0o755)
    run_git(repo, "init", "-q")
    run_git(repo, "add", "-A")
    run_git(repo, "commit", "-q", "-m", "one")
    return repo


def assets_of(out):
    return {name: (out / name).read_bytes() for name in ASSETS}


def test_the_same_commit_gives_the_same_bytes(small_repo, tmp_path):
    mh.build("HEAD", tmp_path / "one", "v1.2.3", repo=small_repo)
    (small_repo / "scripts/d.py").write_text("D = 'uncommitted'\n", encoding="utf-8")
    (small_repo / "scripts/lib/b.sh").chmod(0o700)
    os.utime(small_repo / "scripts/c.py", (1, 1))
    mh.build("HEAD", tmp_path / "two", repo=small_repo)
    assert assets_of(tmp_path / "one") == assets_of(tmp_path / "two")


def test_the_bundle_carries_its_manifest_version_and_commit(small_repo, tmp_path):
    mh.build("HEAD", tmp_path, "v1.2.3", repo=small_repo)
    made = assets_of(tmp_path)
    packed = made["mediabox-helpers.tar.gz"]
    assert made["mediabox-helpers.tar.gz.sha256"].decode() == (
        f"{hashlib.sha256(packed).hexdigest()}  mediabox-helpers.tar.gz\n")
    manifest = json.loads(made["mediabox-helpers.manifest.json"])
    assert (manifest["version"], manifest["commit"]) == ("1.2.3", run_git(small_repo, "rev-parse", "HEAD").strip())
    assert manifest["not_in_the_bundle"] == [{"path": "scripts/lib/lease.sh", "owner": "dcontroller",
                                              "why": "the lease moved", "needed_by": ["scripts/lib/a.sh"]}]
    with tarfile.open(fileobj=io.BytesIO(gzip.decompress(packed))) as tar:
        members = {m.name: m for m in tar.getmembers()}
        assert tar.extractfile("MEDIABOX-HELPERS.json").read() == made["mediabox-helpers.manifest.json"]
        assert sorted(members) == sorted(["MEDIABOX-HELPERS.json"] + mh.parse_list(SMALL[mh.LIST]))
        for row in manifest["files"]:
            assert hashlib.sha256(tar.extractfile(row["path"]).read()).hexdigest() == row["sha256"]
            assert members[row["path"]].mode == int(row["mode"], 8)
            assert (members[row["path"]].uid, members[row["path"]].uname) == (0, "")
    assert members["scripts/lib/a.sh"].mode == 0o755 and members["scripts/d.py"].mode == 0o644


def test_a_wrong_tag_or_an_open_bundle_is_never_built(small_repo, tmp_path):
    with pytest.raises(mh.BundleError, match="v9.9.9 is not v1.2.3"):
        mh.build("HEAD", tmp_path / "out", "v9.9.9", repo=small_repo)
    (small_repo / "scripts/d.py").write_text("import other\n", encoding="utf-8")
    run_git(small_repo, "commit", "-q", "-am", "two")
    with pytest.raises(mh.BundleError, match="needs scripts/other.py"):
        mh.build("HEAD", tmp_path / "out", repo=small_repo)
    assert not (tmp_path / "out").exists()


# --- the bundle of HEAD in an empty directory, and the release step ----------------------------------

RELEASE = REPO / ".github/workflows/release.yml"


def release_step(job, name):
    steps = yaml.safe_load(RELEASE.read_text(encoding="utf-8"))["jobs"][job]["steps"]
    return next(s for s in steps if s.get("name") == name)


def run_release_step(workdir, tag):
    body = release_step("build-helpers", "Build the helper bundle")["run"]
    return subprocess.run(["bash", "-e", "-c", body], cwd=workdir, env={**os.environ, "TAG": tag},
                          capture_output=True, text=True, timeout=300, check=False)


@pytest.fixture(scope="module")
def unpacked(tmp_path_factory):
    """The bundle of HEAD, made by release.yml's own step in a clone, unpacked into an empty directory."""
    work = tmp_path_factory.mktemp("release") / "checkout"
    subprocess.run(["git", "clone", "-q", "--no-checkout", "--shared", str(REPO), str(work)], check=True)
    head = subprocess.run(["git", "-C", str(REPO), "rev-parse", "HEAD"], check=True, capture_output=True, text=True)
    subprocess.run(["git", "-C", str(work), "checkout", "-q", "--detach", head.stdout.strip(), "--"], check=True)
    version = mh.version_of((work / "Cargo.toml").read_text(encoding="utf-8"))
    wrong = run_release_step(work, "v0.0.1")
    assert wrong.returncode != 0 and "is not v" + version in wrong.stderr, wrong.stderr
    done = run_release_step(work, f"v{version}")
    assert done.returncode == 0, done.stdout + done.stderr
    empty = tmp_path_factory.mktemp("unpacked")
    with tarfile.open(work / "dist-helpers" / ASSETS[0]) as tar:
        tar.extractall(empty, filter="data")
    return empty


def smoke_env(home):
    env = {k: v for k, v in os.environ.items() if k in ("PATH", "LANG", "LC_ALL", "VIRTUAL_ENV", "LD_LIBRARY_PATH")}
    return {**env, "HOME": str(home), "PYTHONUSERBASE": site.getuserbase(), "PYTHONDONTWRITEBYTECODE": "1"}


def bash(root, home, script, *args):
    return subprocess.run(["bash", "--norc", "-euo", "pipefail", "-c", script, "_", *args], cwd=root, timeout=60,
                          env=smoke_env(home), stdin=subprocess.DEVNULL, capture_output=True, text=True, check=False)


LEASE_STUB = "rig_lease_refresh_if_mine() { :; }; "


def test_every_shell_helper_sources_from_the_unpacked_bundle(unpacked, tmp_path):
    scripts = sorted(p.relative_to(unpacked).as_posix() for p in unpacked.rglob("*.sh"))
    assert len(scripts) > 80
    sourced, failed = 0, []
    for path in scripts:
        text = (unpacked / path).read_text(encoding="utf-8")
        guarded = re.search(r'\[\s*"\$\{BASH_SOURCE\[0\]\}" (?:!=|=|==) "\$\{?0\}?"', text)
        if path.startswith("scripts/lib/") or guarded:
            # the lease client is dcontroller's: declared first, as its caller does
            done = bash(unpacked, tmp_path, LEASE_STUB + '. "$1"', path)
            sourced += 1
        else:  # a program: it would act, so only its syntax is read; its references are the closure test's
            done = bash(unpacked, tmp_path, 'bash -n "$1"', path)
        if done.returncode or "No such file" in done.stderr:
            failed.append(f"{path}: rc {done.returncode}: {done.stderr.strip()[-300:]}")
    assert not failed, "\n".join(failed)
    assert sourced > 80


def test_the_lease_coupling_is_loud_without_the_client(unpacked, tmp_path):
    done = bash(unpacked, tmp_path, ". scripts/lib/rig-heartbeat.sh")
    assert done.returncode != 0 and "rig-lease.sh" in done.stderr


def test_every_python_helper_imports_from_the_unpacked_bundle(unpacked, tmp_path):
    code = ("import importlib.util, sys; sys.path.insert(0, sys.argv[1]); "
            "spec = importlib.util.spec_from_file_location('helper_under_test', sys.argv[2]); "
            "mod = importlib.util.module_from_spec(spec); sys.modules['helper_under_test'] = mod; "
            "spec.loader.exec_module(mod)")
    modules = sorted((unpacked / "scripts").glob("*.py"))
    assert len(modules) > 40
    failed = []
    for path in modules:
        done = subprocess.run([sys.executable, "-c", code, str(path.parent), str(path)], cwd=tmp_path, timeout=60,
                              env=smoke_env(tmp_path), capture_output=True, text=True, check=False)
        if done.returncode:
            failed.append(f"{path.name}: {done.stderr.strip()[-300:]}")
    assert not failed, "\n".join(failed)


def test_the_guard_and_the_fleet_list_answer_from_the_unpacked_bundle(unpacked, tmp_path):
    done = bash(unpacked, tmp_path, ". scripts/camera-set.sh; . scripts/lib/obs-fleet.sh; "
                                    ". scripts/lib/remote-logging.sh; . scripts/lib/stray-session-check.sh; "
                                    "stray_session_hosts_for_camera cam1")
    assert done.returncode == 0, done.stderr
    assert re.fullmatch(r"\S+ \S+\n", done.stdout), done.stdout


def test_the_release_attaches_the_three_assets_and_fails_on_a_missing_one():
    jobs = yaml.safe_load(RELEASE.read_text(encoding="utf-8"))["jobs"]
    assert set(jobs["release"]["needs"]) == {"build-binary", "build-helpers"}
    checkout = jobs["build-helpers"]["steps"][0]
    assert checkout["with"]["ref"] == "${{ inputs.tag || github.ref }}"
    upload = release_step("build-helpers", "Upload the helper bundle")["with"]
    assert upload["path"] == "dist-helpers/" and upload["if-no-files-found"] == "error"
    fetched = release_step("release", "Download the helper bundle")["with"]
    assert (fetched["name"], fetched["path"]) == (upload["name"], "./artifacts")
    publish = release_step("release", "Create Release")["with"]
    assert {f"artifacts/{name}" for name in ASSETS} <= set(publish["files"].split())
    assert publish["fail_on_unmatched_files"] is True
    assert "continue-on-error" not in RELEASE.read_text(encoding="utf-8")


def test_a_file_the_consumer_reads_itself_joins_the_bundle():
    # dcontroller issue 259: its version gate reads the camera pin, which no bundled helper names
    row = extra(mh.BOUNDARY, "also | scripts/x-release.pin | dcontroller | its version gate reads it\n")
    files = {**SMALL, **row, "scripts/x-release.pin": "TAG=v1\n"}
    assert any("add scripts/x-release.pin" in p for p in problems_of(files))
    assert any("the also file scripts/x-release.pin does not exist" in p for p in problems_of({**SMALL, **row}))


def test_the_camera_pin_is_in_the_bundle():
    assert "scripts/capture-release.pin" in mh.parse_list((REPO / mh.LIST).read_text())


def test_the_camera_pin_of_a_strih_that_obs_cuts_is_in_the_bundle():
    # dcontroller issue 329 reads exactly this key; the file goes with vswitcher's takeover at Poprad
    assert "scripts/capture-obs-release.pin" in mh.parse_list((REPO / mh.LIST).read_text())
    keys = [ln for ln in (REPO / "scripts/capture-obs-release.pin").read_text().splitlines() if ln and ln[0] != "#"]
    assert len(keys) == 1 and re.fullmatch(r"CAPTURE_RELEASE_TAG=v\d+\.\d+\.\d+", keys[0]), keys
