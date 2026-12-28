"""issue 1599 / dcontroller#293 -- scripts/lib/rig-lease.sh sources dcontroller's lease client from a pinned
release: only a checked private copy is ever run, and a missing or changed file is a loud refusal."""
import os
import pathlib
import re
import shutil
import subprocess

import pytest

import rig_live_1599

ROOT = pathlib.Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "scripts"
LIB = SCRIPTS / "lib" / "rig-lease.sh"
PIN = SCRIPTS / "rig-live.pin"
TAG = re.search(r"^tag (\S+)$", PIN.read_text(), re.M).group(1)
FILES = re.findall(r"^[0-9a-f]{64}  (\S+)$", PIN.read_text(), re.M)


@pytest.fixture
def root(tmp_path):
    """A writable release root holding the pinned files."""
    rel = rig_live_1599.release()
    for f in FILES:
        dst = tmp_path / "root" / TAG / f
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(rel / f, dst)
    return tmp_path / "root"


def _source(tmp_path, root, script='echo "release=$_RIG_LEASE_RELEASE"'):
    env = dict(os.environ, RIG_LIVE_ROOT=str(root), RIG_LIVE_CACHE=str(tmp_path / "cache"),
               RIG_LEASE_DIR=str(tmp_path / "lease"))
    return subprocess.run(["bash", "-c", 'set -euo pipefail; . "$0"; ' + script, str(LIB)],
                          capture_output=True, text=True, env=env, timeout=60)


def test_the_pin_names_every_module_the_client_loads():
    rel = rig_live_1599.release()
    need = {"lib/rig-lease.sh", "lease/rig-lease-resources.txt", "lease/rig_lease_queue.py"}
    need |= {"lease/" + m for m in re.findall(r"_rig_lease_helper (rig_lease_\w+\.py)", (rel / "lib/rig-lease.sh").read_text())}
    for f in FILES:
        if f.endswith(".py"):
            need |= {f"lease/{m}.py" for m in re.findall(r"^\s*(?:import|from) (rig_\w+)", (rel / f).read_text(), re.M)}
    assert need == set(FILES)


def test_the_copy_is_run_never_the_release_root(tmp_path, root):
    r = _source(tmp_path, root)
    assert r.returncode == 0, r.stderr
    release = pathlib.Path(r.stdout.strip().removeprefix("release="))
    assert release.parent == tmp_path / "cache" and release.name.startswith(TAG + "-")
    assert os.stat(release).st_mode & 0o077 == 0
    shutil.rmtree(root)
    assert _source(tmp_path, root).returncode == 0, "a checked copy needs the root no more"


@pytest.mark.parametrize("name", ["lib/rig-lease.sh", "lease/rig_lease_holders.py"])
def test_a_changed_file_is_refused_by_name_and_never_sourced(tmp_path, root, name):
    with open(root / TAG / name, "a") as f:
        f.write(f"\n# touch {tmp_path}/ran\n")
    r = _source(tmp_path, root)
    assert r.returncode != 0 and "release=" not in r.stdout
    assert name in r.stderr and "differs from scripts/rig-live.pin" in r.stderr
    assert not list((tmp_path / "cache").iterdir()), "nothing is left behind"


def test_a_missing_file_or_release_is_refused_never_current(tmp_path, root):
    (root / TAG / "lease/rig_lease_queue.py").unlink()
    r = _source(tmp_path, root)
    assert r.returncode != 0 and "lease/rig_lease_queue.py" in r.stderr
    (root / TAG).rename(root / "current")
    r = _source(tmp_path, root)
    assert r.returncode != 0 and TAG in r.stderr


def test_a_damaged_copy_in_the_cache_is_replaced(tmp_path, root):
    release = pathlib.Path(_source(tmp_path, root).stdout.strip().removeprefix("release="))
    (release / "lib/rig-lease.sh").write_text("echo planted\n")
    r = _source(tmp_path, root)
    assert r.returncode == 0 and "planted" not in r.stdout, r.stdout + r.stderr


def test_parallel_first_runs_all_load_one_copy(tmp_path, root):
    env = dict(os.environ, RIG_LIVE_ROOT=str(root), RIG_LIVE_CACHE=str(tmp_path / "cache"))
    ps = [subprocess.Popen(["bash", "-c", '. "$0" && rig_lease_dir >/dev/null', str(LIB)], env=env) for _ in range(12)]
    assert [p.wait(60) for p in ps] == [0] * 12
    assert len(list((tmp_path / "cache").iterdir())) == 1


def test_a_run_reads_as_free_beside_a_holder_of_another_box(tmp_path):
    """rig_held_reason asks about the boxes the caller touches, never the top holder.json."""
    lease = tmp_path / "lease"
    rig_live_1599.hold(lease, "zbynekdrlik/songplayer", "111", "resolume-snv")
    rig_live_1599.hold(lease, "zbynekdrlik/camera-box", "222", "snv-cams")
    env = dict(os.environ, RIG_LEASE_DIR=str(lease), CAMERA_BOX_RIG_HEARTBEAT=str(tmp_path / "hb"))

    def held(own, res):
        return subprocess.run(["bash", "-c", '. "$0"; rig_held_reason 5400 "$1" "$2"',
                               str(SCRIPTS / "lib" / "rig-heartbeat.sh"), own, res],
                              capture_output=True, text=True, env=env, timeout=60)
    assert held("222", "snv-cams").returncode == 1
    assert "camera-box#222" in held("", "snv-cams").stdout
    assert "songplayer#111" in held("222", "").stdout, "no resources = the whole rig"
    r = held("222", "no-such-box")
    assert r.returncode == 0 and "cannot be read" in r.stdout


@pytest.mark.parametrize("res,held", [
    ("pp-cams", False), ("strih-pp,stream-pp", False), ("strih-pp stream-pp", False), ("pp", False),
    ("snv-cams", True), ("all", True), ("", True), ("pp-cams,snv-cams", True), ("resolume-snv", True)])
def test_snvs_test_mode_does_not_hold_the_boxes_of_poprad_1441(tmp_path, res, held):
    """The heartbeat is written by the E2E and rig-mode test, which drive SNV alone."""
    beat = tmp_path / "hb"
    beat.write_text("x\n")
    (tmp_path / "lease").mkdir()
    env = dict(os.environ, RIG_LEASE_DIR=str(tmp_path / "lease"), CAMERA_BOX_RIG_HEARTBEAT=str(beat))
    r = subprocess.run(["bash", "-c", '. "$0"; rig_held_reason 5400 "" "$1"',
                        str(SCRIPTS / "lib" / "rig-heartbeat.sh"), res], capture_output=True, text=True, env=env, timeout=60)
    assert (r.returncode == 0) is held and ("heartbeat" in r.stdout) is held, r.stdout + r.stderr


def test_the_gate_stops_at_47_when_the_holders_cannot_be_written(tmp_path):
    lease = tmp_path / "lease"
    rig_live_1599.hold(lease, "zbynekdrlik/songplayer", "111", "resolume-snv")
    os.chmod(lease / "holders", 0o500)
    env = {k: v for k, v in os.environ.items() if not k.startswith(("RIG_", "GITHUB_"))}
    if "RIG_LIVE_ROOT" in os.environ:
        env["RIG_LIVE_ROOT"] = os.environ["RIG_LIVE_ROOT"]
    env.update(RIG_LEASE_DIR=str(lease), RIG_LEASE_RESOURCES="snv-cams", RIG_LEASE_REPO="r", RIG_LEASE_RUN_ID="222",
               RIG_BUSY_GATE_SLEEP_SECS="0", OBS_PHASE2_PY=str(tmp_path / "never-called.py"),
               YOUTUBE_LEG_MARKER=str(tmp_path / "no-marker.json"))
    try:
        r = subprocess.run(["bash", str(SCRIPTS / "rig-busy-gate.sh")], capture_output=True, text=True, env=env, timeout=60)
    finally:
        os.chmod(lease / "holders", 0o700)
    assert r.returncode == 47 and "OUTCOME=RIG_LEASE_IO_ERROR" in r.stdout, r.stdout + r.stderr
