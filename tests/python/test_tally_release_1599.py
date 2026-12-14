"""Issue 1599: camera-box installs the pinned tally release (scripts/lib/tally-release.sh).

Every asset is proved against the pin AND the release's SHA256SUMS; the firmware tarball's images must
carry their pinned sha256 and its FIRMWARE_VERSION the pinned one; the service tarball must carry every
file camera-box installs. No fallback to any other build. Served from file://, nothing reaches GitHub.
Also pinned: the tree carries none of the moved tally code, the strih deploy stages the release, and
scripts/tally-set-id.sh runs the release's tool with --host from the fleet table.
"""
import os
import re
import shutil
import subprocess
from pathlib import Path

from tally_release_fake_1599 import IMAGES, SERVICE, fake_release_env, served, sha, want_line

REPO = Path(__file__).resolve().parent.parent.parent
LIB = REPO / "scripts" / "lib" / "tally-release.sh"
FWLIB = REPO / "scripts" / "lib" / "tally-firmware.sh"
SET_ID = REPO / "scripts" / "tally-set-id.sh"


def _lib(body, *args, env=None, lib=LIB):
    e = {"PATH": "/usr/bin:/bin", "HOME": os.environ.get("HOME", "/tmp")}
    e.update(env or {})
    return subprocess.run(["bash", "-c", f"set -euo pipefail\n. '{lib}'\n{body}", "harness", *args],
                          capture_output=True, text=True, timeout=60, env=e)


def test_the_real_pin_names_the_tag_the_commit_every_asset_and_the_firmware_version():
    pin = dict(ln.split("=", 1) for ln in (REPO / "scripts/tally-release.pin").read_text().splitlines() if ln)
    assert re.fullmatch(r"v\d+\.\d+\.\d+", pin["TALLY_RELEASE_TAG"])
    assert re.fullmatch(r"[0-9a-f]{40}", pin["TALLY_RELEASE_COMMIT"])
    assert re.fullmatch(r"\d+", pin["TALLY_FIRMWARE_VERSION"])
    r = _lib('tally_pin_tag "$1"; tally_pin_firmware_version "$1"; for k in firmware service; do '
             'tally_pin_sha256 "$1" "$(tally_asset_name "$1" "$k")"; done; for i in "${TALLY_RELEASE_IMAGES[@]}"; do '
             'tally_pin_sha256 "$1" "$i"; done', str(REPO))
    assert r.returncode == 0, r.stderr
    out = r.stdout.split()
    assert out[0] == pin["TALLY_RELEASE_TAG"] and out[1] == pin["TALLY_FIRMWARE_VERSION"]
    assert len(out) == 7 and all(re.fullmatch(r"[0-9a-f]{64}", x) for x in out[2:]), out


def test_the_asset_names_carry_the_tag():
    r = _lib('tally_asset_name "$1" firmware; tally_asset_name "$1" service', str(REPO))
    tag = _lib('tally_pin_tag "$1"', str(REPO)).stdout.strip()
    assert r.stdout.split() == [f"tally-firmware-{tag}.tar.gz", f"tally-service-{tag}.tar.gz"]
    r = _lib('tally_asset_name "$1" other', str(REPO))
    assert r.returncode == 1 and "firmware | service" in r.stderr


def test_a_sums_entry_is_read_by_its_exact_name():
    sums = "a" * 64 + "  tally-firmware.bin\n" + "b" * 64 + " *tally-firmware-esp32s3.bin\n"
    r = _lib('tally_release_sums_entry "$1" tally-firmware.bin; tally_release_sums_entry "$1" '
             'tally-firmware-esp32s3.bin; tally_release_sums_entry "$1" tally-firmware; echo end', sums)
    assert r.stdout.split() == ["a" * 64, "b" * 64, "end"], r.stdout


def test_the_firmware_is_fetched_proved_and_needs_no_network_the_second_time(tmp_path):
    env = fake_release_env(tmp_path)
    r = _lib('tally_release_firmware "$1" "$2"', str(REPO), str(tmp_path / "fw"), env=env)
    assert r.returncode == 0, r.stderr
    fw = tmp_path / "fw"
    for img in IMAGES:
        assert (fw / img).read_bytes() == (served(env) / img).read_bytes()
    assert (fw / "FIRMWARE_VERSION").read_text().strip() == "3"
    assert (fw / "flasher" / "esp32s3" / "espota.py").is_file()
    cached = Path(env["TALLY_RELEASE_CACHE"]) / "v9.9.9" / "tally-firmware-v9.9.9.tar.gz"
    assert cached.is_file()
    shutil.rmtree(served(env))                                  # the network is gone: the cache serves
    r = _lib('tally_release_firmware "$1" "$2"', str(REPO), str(tmp_path / "fw2"), env=env)
    assert r.returncode == 0, r.stderr
    assert (tmp_path / "fw2" / "tally-firmware.bin").is_file()


def test_bytes_the_pin_does_not_name_are_refused_and_not_kept(tmp_path):
    env = fake_release_env(tmp_path)
    tb = served(env) / "tally-service-v9.9.9.tar.gz"
    tb.write_bytes(tb.read_bytes() + b"another build")
    r = _lib('tally_release_service "$1" "$2"', str(REPO), str(tmp_path / "svc"), env=env)
    assert r.returncode == 1 and "the pin says" in r.stderr, r.stderr
    assert list((Path(env["TALLY_RELEASE_CACHE"]) / "v9.9.9").iterdir()) == [], "nothing unproved stays"


def test_a_sums_file_that_contradicts_the_pin_is_refused(tmp_path):
    env = fake_release_env(tmp_path)
    (served(env) / "SHA256SUMS").write_text("%s  tally-service-v9.9.9.tar.gz\n" % ("0" * 64))
    r = _lib('tally_release_service "$1" "$2"', str(REPO), str(tmp_path / "svc"), env=env)
    assert r.returncode == 1 and "its SHA256SUMS says " + "0" * 64 in r.stderr, r.stderr


def test_a_sums_file_without_the_asset_is_refused(tmp_path):
    env = fake_release_env(tmp_path)
    (served(env) / "SHA256SUMS").write_text("")
    r = _lib('tally_release_service "$1" "$2"', str(REPO), str(tmp_path / "svc"), env=env)
    assert r.returncode == 1 and "its SHA256SUMS says nothing" in r.stderr, r.stderr


def test_a_cached_asset_with_other_bytes_is_replaced_by_the_proved_one(tmp_path):
    env = fake_release_env(tmp_path)
    c = Path(env["TALLY_RELEASE_CACHE"]) / "v9.9.9"
    c.mkdir(parents=True)
    (c / "tally-service-v9.9.9.tar.gz").write_text("stale\n")
    r = _lib('tally_release_fetch "$1" "$2"', str(REPO), "tally-service-v9.9.9.tar.gz", env=env)
    assert r.returncode == 0, r.stderr
    assert sha(c / "tally-service-v9.9.9.tar.gz") == sha(served(env) / "tally-service-v9.9.9.tar.gz")


def test_no_release_means_nothing_installed_never_another_build(tmp_path):
    env = fake_release_env(tmp_path)
    shutil.rmtree(served(env))
    r = _lib('tally_release_firmware "$1" "$2"', str(REPO), str(tmp_path / "fw"), env=env)
    assert r.returncode == 1 and "never another build" in r.stderr, r.stderr
    assert not (tmp_path / "fw").exists()


def test_an_asset_the_release_does_not_have_is_refused():
    r = _lib('tally_release_fetch "$1" "$2"', str(REPO), "tally-firmware-v0.0.1.tar.gz")
    assert r.returncode == 1 and "no asset of the pinned tally release" in r.stderr


def test_a_firmware_image_that_is_not_the_pinned_image_is_refused(tmp_path):
    def edit(fw):
        (fw / "tally-firmware-esp32s3.bin").write_bytes(b"\xe9another")
    env = fake_release_env(tmp_path, fw_edit=edit)
    r = _lib('tally_release_firmware "$1" "$2"', str(REPO), str(tmp_path / "fw"), env=env)
    assert r.returncode == 1 and "tally-firmware-esp32s3.bin sha256" in r.stderr, r.stderr
    assert not (tmp_path / "fw").exists()


def test_a_firmware_version_that_is_not_the_pinned_one_is_refused(tmp_path):
    def edit(fw):
        (fw / "FIRMWARE_VERSION").write_text("2\n")
    env = fake_release_env(tmp_path, fw_edit=edit)
    r = _lib('tally_release_firmware "$1" "$2"', str(REPO), str(tmp_path / "fw"), env=env)
    assert r.returncode == 1 and "FIRMWARE_VERSION '2', the pin says 3" in r.stderr, r.stderr


def test_a_service_tarball_without_a_file_camera_box_installs_is_refused(tmp_path):
    env = fake_release_env(tmp_path, service={"systemd/cambox-tally.service": None})
    r = _lib('tally_release_service "$1" "$2"', str(REPO), str(tmp_path / "svc"), env=env)
    assert r.returncode == 1 and "has no systemd/cambox-tally.service" in r.stderr, r.stderr


def test_a_service_tarball_with_a_symlink_is_refused_before_anything_lands(tmp_path):
    # a crafted (still pinned) release: one installed path is a symlink to a host file
    env = fake_release_env(tmp_path, service={"systemd/cambox-tally.service": None},
                           service_links={"systemd/cambox-tally.service": "/etc/passwd"})
    r = _lib('tally_release_service "$1" "$2"', str(REPO), str(tmp_path / "svc"), env=env)
    assert r.returncode == 1, r.stdout
    assert "systemd/cambox-tally.service is not a plain file or directory" in r.stderr, r.stderr
    assert not any((tmp_path / "svc").rglob("*")), "nothing of a refused tarball is unpacked"


def test_a_firmware_tarball_with_a_symlink_is_refused(tmp_path):
    env = fake_release_env(tmp_path, fw_edit=lambda fw: (fw / "flasher" / "link.py").symlink_to("/etc/passwd"))
    r = _lib('tally_release_firmware "$1" "$2"', str(REPO), str(tmp_path / "fw"), env=env)
    assert r.returncode == 1, r.stdout
    assert "tally-firmware/flasher/link.py is not a plain file or directory" in r.stderr, r.stderr
    assert not (tmp_path / "fw").exists()


def test_a_tarball_tar_cannot_read_names_tars_own_error(tmp_path):
    env = fake_release_env(tmp_path, service_bytes=b"not a gzip stream\n")
    r = _lib('tally_release_service "$1" "$2"', str(REPO), str(tmp_path / "svc"), env=env)
    assert r.returncode == 1, r.stdout
    assert "tally-release: cannot " in r.stderr and "gzip" in r.stderr, r.stderr   # tar's / gzip's own line


def test_the_service_files_land_under_their_paths_and_their_sha_is_readable(tmp_path):
    env = fake_release_env(tmp_path)
    r = _lib('tally_release_service "$1" "$2"', str(REPO), str(tmp_path / "svc"), env=env)
    assert r.returncode == 0, r.stderr
    for rel, text in SERVICE.items():
        assert (tmp_path / "svc" / rel).read_text() == text
    r = _lib('tally_release_file_sha "$1" scripts/cambox_tally.py', str(REPO), env=env)
    assert r.returncode == 0 and r.stdout.strip() == sha(tmp_path / "svc" / "scripts/cambox_tally.py")


def test_ensure_proves_both_tarballs_into_the_cache(tmp_path):
    env = fake_release_env(tmp_path)
    r = _lib('tally_release_ensure "$1"', str(REPO), env=env)
    assert r.returncode == 0, r.stderr
    d = Path(r.stdout.strip())
    assert d == Path(env["TALLY_RELEASE_CACHE"]) / "v9.9.9"
    assert sorted(p.name for p in d.iterdir()) == ["tally-firmware-v9.9.9.tar.gz", "tally-service-v9.9.9.tar.gz"]


def test_the_default_cache_is_the_trees_git_ignored_dir(tmp_path):
    env = fake_release_env(tmp_path)
    del env["TALLY_RELEASE_CACHE"]
    tree = tmp_path / "tree"
    (tree / "scripts").mkdir(parents=True)
    r = _lib('tally_release_dir "$1"', str(tree), env=env)
    assert r.stdout.strip() == str(tree / "tally-release" / "v9.9.9")
    assert "tally-release/" in (REPO / ".gitignore").read_text().splitlines()


def test_the_firmware_want_line_carries_the_pinned_dirs_manifest(tmp_path):
    env = fake_release_env(tmp_path, fw_version="7")
    r = _lib('tally_fw_want "$1"', str(REPO), env=env, lib=FWLIB)
    assert r.returncode == 0, r.stderr
    words = r.stdout.split()
    assert words[:2] == ["7", "v9.9.9"] and len(words) == 6
    assert r.stdout.strip() == want_line(env)
    shutil.rmtree(served(env))                                  # once fetched, the cache serves it
    assert _lib('tally_fw_want "$1"', str(REPO), env=env, lib=FWLIB).stdout == r.stdout


# --- scripts/tally-set-id.sh: the release's tool, --host from the fleet table ------------------------

def _fleet_host(box):
    r = subprocess.run(["bash", "-c", '. "$1"; obs_fleet_host "$2"', "h", str(REPO / "scripts/lib/obs-fleet.sh"), box],
                       capture_output=True, text=True)
    assert r.returncode == 0 and r.stdout, r.stderr
    return r.stdout


def _user_site(tmp_path):
    """A user site (PYTHONUSERBASE) holding the only `websocket` the fake tool may import, as on dev1,
    where websocket-client lives only in ~/.local: a tool run with the user site off cannot send."""
    base = tmp_path / "userbase"
    env = dict(os.environ, PYTHONUSERBASE=str(base))
    site_dir = Path(subprocess.run(["python3", "-c", "import site; print(site.getusersitepackages())"],
                                   capture_output=True, text=True, check=True, env=env).stdout.strip())
    (site_dir / "websocket").mkdir(parents=True)
    (site_dir / "websocket" / "__init__.py").write_text('TALLY_FAKE_SITE = "user-site"\n')
    return {"PYTHONUSERBASE": str(base)}


def _set_id(env, *args):
    e = {k: v for k, v in os.environ.items() if k != "OBS_FLEET"}
    e.update(env)
    return subprocess.run(["bash", str(SET_ID), *args], capture_output=True, text=True, env=e, timeout=60)


def test_set_id_runs_the_pinned_tool_with_the_strih_snv_host_by_default(tmp_path):
    env = {**fake_release_env(tmp_path), **_user_site(tmp_path)}
    r = _set_id(env, "A", "3")
    assert r.returncode == 0, r.stderr
    # the tool imported the user site's websocket: `python3 -I` (no user site) cannot send on dev1
    assert r.stdout.strip() == "TOOL user-site --host %s A 3" % _fleet_host("strih-snv")


def test_set_id_takes_another_strih_from_the_fleet_table(tmp_path):
    env = {**fake_release_env(tmp_path), **_user_site(tmp_path)}
    r = _set_id(env, "--strih", "strih-pp", "B", "6")
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == "TOOL user-site --host %s B 6" % _fleet_host("strih-pp")


def test_set_id_refuses_an_unknown_box_or_no_release_and_runs_nothing(tmp_path):
    env = fake_release_env(tmp_path)
    r = _set_id(env, "--strih", "no-such-box", "A", "3")
    assert r.returncode == 2 and "no 'no-such-box' row" in r.stderr and "TOOL" not in r.stdout
    shutil.rmtree(served(env))
    r = _set_id(env, "A", "3")
    assert r.returncode == 2 and "nothing was sent" in r.stderr and "TOOL" not in r.stdout
    assert _set_id(env, "A").returncode == 2
