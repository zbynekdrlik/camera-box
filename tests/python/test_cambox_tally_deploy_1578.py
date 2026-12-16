"""issue 1578 v3: scripts/cambox-tally-deploy.sh + its remote program on the issue-1407 fake
read-only box -- ONE rw window, the verified close, the service started only after it, the secrets
on stdin only. Issue 1599: the staged bytes are the pinned tally release's (a fake one, file://)."""
import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import ro_window_fakes_1407 as fk
from tally_release_fake_1599 import IMAGES, SERVICE, fake_release_env, firmware_dir, served

REPO = Path(__file__).resolve().parent.parent.parent
LIB = REPO / "scripts/lib/cambox-tally.sh"
CLI = REPO / "scripts/cambox-tally-deploy.sh"
EXTRA_TOOLS = ("find", "mkdir", "python3", "stat", "hostname", "cut", "tar", "tee", "ln")
SECRETS = {"CAMBOX_TALLY_WIFI_SSID": "ven ue'ssid", "CAMBOX_TALLY_WIFI_PASSWORD": "p$w`d\"x",
           "CAMBOX_TALLY_WIFI_OTA": "ota-secret-of-the-test"}


def _box(tmp_path):
    box = fk.make_box(tmp_path)
    for t in EXTRA_TOOLS:
        (box["stub"] / t).symlink_to(shutil.which(t, path="/usr/bin:/bin"))
    # issue 1602: the read-back of the state place, as a camera with the journal partition answers
    for tool, case in (("findmnt", "'-no FSTYPE /var/lib/private') echo ext4"),
                       ("readlink", "/var/lib/cambox-tally) echo private/cambox-tally")):
        real = box["state"] / (tool + ".real")
        shutil.move(box["stub"] / tool, real)
        (box["stub"] / tool).write_text('#!/bin/bash\ncase "$*" in %s; exit 0 ;; esac\nexec %s "$@"\n' % (case, real))
        (box["stub"] / tool).chmod(0o755)
    return box


def _stage(tmp_path):
    st = tmp_path / "stage"
    st.mkdir()
    (st / "cambox_tally.py").write_text(SERVICE["scripts/cambox_tally.py"])
    (st / "cambox-tally.service").write_text(SERVICE["systemd/cambox-tally.service"])
    # issue 1606: the contract module and camera-box's read-only-root drop-in
    (st / "rig_contract.py").write_text(SERVICE["scripts/rig_contract.py"])
    (st / "zz-camera-box.conf").write_text("[Service]\n# the fake drop-in of the stage\n")
    firmware_dir(st / "fw")
    return st


def _program(stage, env=None):
    e = {k: v for k, v in os.environ.items() if not k.startswith("CAMBOX_TALLY_WIFI_")}
    e.update(env or {})
    r = subprocess.run(["bash", "-c", 'set -euo pipefail; . "$1"; cambox_tally_live_program "$2"', "h",
                       str(LIB), str(stage)], capture_output=True, text=True, env=e)
    assert r.returncode == 0, r.stderr
    return r.stdout


def test_program_installs_inside_one_window_and_starts_after_the_close(tmp_path):
    box = _box(tmp_path)
    root = tmp_path / "root"
    text = _program(_stage(tmp_path), SECRETS)
    r = fk.run_text(box, text, strict="set -euo pipefail", CAMBOX_TALLY_ROOT=str(root))
    assert r.returncode == 0, r.stdout + r.stderr
    assert "tally firmware v3 installed" in r.stdout
    lines = fk.log(box)
    stop = fk.index(lines, "systemctl stop cambox-tally")
    rw = fk.index(lines, "mount -o remount,rw")
    enable = fk.index(lines, "systemctl enable cambox-tally")
    ro = fk.index(lines, "mount -o remount,ro")
    start = fk.index(lines, "systemctl start cambox-tally")
    assert stop < rw < enable < ro < start
    assert lines[enable].endswith("root=rw") and fk.root(box) == "ro"
    assert fk.starts_on_rw(lines) == []
    assert (root / "usr/local/sbin/cambox-tally").read_text() == SERVICE["scripts/cambox_tally.py"]
    assert (root / "usr/local/lib/camera-box/tally/flasher/esptool.py").is_file()
    # issue 1606: both written inside the one window, the drop-in before the start reads it
    assert (root / "usr/local/lib/camera-box/rig_contract.py").read_text() == SERVICE["scripts/rig_contract.py"]
    assert (root / "etc/systemd/system/cambox-tally.service.d/zz-camera-box.conf").read_text() == \
        "[Service]\n# the fake drop-in of the stage\n"
    conf = root / "etc/camera-box/tally-wifi.conf"
    assert stat.S_IMODE(conf.stat().st_mode) == 0o600
    assert conf.read_text() == "SSID=ven ue'ssid\nPASSWORD=p$w`d\"x\nOTA=ota-secret-of-the-test\n"
    for v in SECRETS.values():
        assert v not in r.stdout + r.stderr


def test_the_install_makes_the_persistent_place_of_the_on_off(tmp_path):
    """Issue 1602: the unit and the link inside the window; the drop-in's Wants= starts the unit."""
    box = _box(tmp_path)
    root = tmp_path / "root"
    r = fk.run_text(box, _program(_stage(tmp_path)), strict="set -euo pipefail", CAMBOX_TALLY_ROOT=str(root))
    assert r.returncode == 0, r.stdout + r.stderr
    assert "mount --bind" in (root / "etc/systemd/system/cambox-state.service").read_text()
    assert os.readlink(root / "var/lib/cambox-tally") == "private/cambox-tally"


def test_a_first_install_on_a_camera_without_the_unit_installs_and_starts(tmp_path):
    # 11.12.2026 live: `--apply --box cam1` on a cambox that never had cambox-tally failed at once,
    # "Failed to stop cambox-tally.service: Unit cambox-tally.service not loaded." A first install
    # has nothing to stop: it must install inside the window and start after the close.
    box = _box(tmp_path)
    root = tmp_path / "root"
    text = _program(_stage(tmp_path), SECRETS)
    r = fk.run_text(box, text, strict="set -euo pipefail", CAMBOX_TALLY_ROOT=str(root),
                    FAKE_NOT_LOADED_UNITS="cambox-tally")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "tally firmware v3 installed" in r.stdout
    lines = fk.log(box)
    rw = fk.index(lines, "mount -o remount,rw")
    enable = fk.index(lines, "systemctl enable cambox-tally")
    ro = fk.index(lines, "mount -o remount,ro")
    start = fk.index(lines, "systemctl start cambox-tally")
    assert rw < enable < ro < start
    assert fk.root(box) == "ro" and fk.starts_on_rw(lines) == []
    assert (root / "usr/local/sbin/cambox-tally").is_file()


def test_a_first_install_whose_rw_remount_is_refused_starts_no_unit_it_never_had(tmp_path):
    box = _box(tmp_path)
    text = _program(_stage(tmp_path))
    r = fk.run_text(box, text, strict="set -euo pipefail", CAMBOX_TALLY_ROOT=str(tmp_path / "root"),
                    FAKE_NOT_LOADED_UNITS="cambox-tally", FAKE_RW_FAIL="1")
    assert r.returncode == 1
    assert "the rw remount was refused; nothing was changed" in r.stderr
    assert fk.starts(fk.log(box)) == []


def test_a_busy_root_fails_by_name_and_starts_nothing(tmp_path):
    box = _box(tmp_path)
    text = _program(_stage(tmp_path))
    r = fk.run_text(box, text, strict="set -euo pipefail", CAMBOX_TALLY_ROOT=str(tmp_path / "root"),
                    FAKE_RO_FAIL="1")
    assert r.returncode == 1
    assert "root is NOT read-only" in r.stderr and "cambox-tally was NOT started" in r.stderr
    assert fk.starts(fk.log(box)) == []


def test_a_failed_install_still_closes_the_window_and_says_so(tmp_path):
    box = _box(tmp_path)
    st = _stage(tmp_path)
    (st / "fw/flasher/espota.py").unlink()
    r = fk.run_text(box, _program(st), strict="set -euo pipefail", CAMBOX_TALLY_ROOT=str(tmp_path / "root"))
    assert r.returncode == 1 and "the install failed" in r.stderr and "espota.py missing" in r.stderr
    assert fk.root(box) == "ro" and fk.starts_on_rw(fk.log(box)) == []


def test_a_lost_ssh_still_closes_the_window_and_starts_the_service(tmp_path):
    """The first line of `systemctl enable` into a dead ssh used to end the program with the root writable."""
    box = _box(tmp_path)
    real = box["state"] / "systemctl.real"
    shutil.move(box["stub"] / "systemctl", real)
    (box["stub"] / "systemctl").write_text(
        '#!/bin/bash\ncase "$*" in *enable*) echo "Created symlink" || exit 1; echo again >&2 || exit 1 ;; esac\n'
        f'exec "{real}" "$@"\n')
    (box["stub"] / "systemctl").chmod(0o755)
    root = tmp_path / "root"
    r, w = os.pipe()
    os.close(r)
    p = subprocess.run(["/bin/bash", "-s"], input=_program(_stage(tmp_path)).encode(), stdout=w, stderr=w, timeout=60,
                       env=fk.box_env(box, CAMBOX_TALLY_ROOT=str(root)))
    os.close(w)
    lines = fk.log(box)
    assert p.returncode == 0 and fk.root(box) == "ro", (p.returncode, lines)
    assert fk.index(lines, "mount -o remount,ro") < fk.index(lines, "systemctl start cambox-tally")
    assert "installed, the root read-only" in next((root / "run").glob("cambox-tally-deploy.*.log")).read_text()


def test_a_program_cut_off_in_transfer_changes_nothing(tmp_path):
    """bash -s runs what it has read: a program cut inside its window must not run at all."""
    box = _box(tmp_path)
    text = _program(_stage(tmp_path))
    cut = text[:text.index("_ct_work </dev/null")]
    assert "remount,rw" in cut
    subprocess.run(["/bin/bash", "-s"], input=cut, text=True, capture_output=True, timeout=60,
                   env=fk.box_env(box, CAMBOX_TALLY_ROOT=str(tmp_path / "root")))
    assert fk.root(box) == "ro" and fk.log(box) == []


def test_unset_secrets_keep_the_cameras_values(tmp_path):
    text = _program(_stage(tmp_path), {"CAMBOX_TALLY_WIFI_OTA": "new"})
    assert "unset CAMBOX_TALLY_WIFI_SSID" in text and "export CAMBOX_TALLY_WIFI_OTA=new" in text
    box = _box(tmp_path)
    root = tmp_path / "root"
    conf = root / "etc/camera-box/tally-wifi.conf"
    conf.parent.mkdir(parents=True)
    conf.write_text("SSID=keep\nOTA=old\n")
    r = fk.run_text(box, text, strict="set -euo pipefail", CAMBOX_TALLY_ROOT=str(root))
    assert r.returncode == 0, r.stderr
    assert conf.read_text() == "SSID=keep\nOTA=new\n"


FAKE_SSHPASS = r'''#!__PY__
import os, subprocess, sys
a = sys.argv[1:]
i = a.index("ssh") + 1
while a[i].startswith("-"):
    i += 2 if a[i] == "-o" else 1
host, rest = a[i], a[i + 1:]
open(os.environ["FAKE_SSH_LOG"], "a").write(" ".join(sys.argv[1:]) + "\n")
env = {"PATH": os.environ["BOX_PATH"], "FAKE_STATE": os.environ["FAKE_STATE"], "HOME": os.environ["FAKE_STATE"],
       "CAMBOX_TALLY_ROOT": os.environ["CAMBOX_TALLY_ROOT"]}
if rest == ["bash", "-s"]:
    if os.environ.get("FAKE_SSH_LOST"): sys.exit(255)
    sys.exit(subprocess.run(["/bin/bash", "-s"], env=env).returncode)
cmd = " ".join(rest)
for d in ("/usr/local/", "/etc/camera-box/", "/etc/systemd/system/"):  # the read-back reads the box's own paths
    cmd = cmd.replace(d, os.environ["CAMBOX_TALLY_ROOT"] + d)
sys.exit(subprocess.run(["/bin/bash", "-c", cmd], env=env).returncode)
'''


def _cli(tmp_path, *args, secrets=None, release=None, cli=CLI):
    box = _box(tmp_path)
    fakebin = tmp_path / "fakebin"
    fakebin.mkdir()
    (fakebin / "sshpass").write_text(FAKE_SSHPASS.replace("__PY__", sys.executable))
    (fakebin / "sshpass").chmod(0o755)
    env = {k: v for k, v in os.environ.items() if not k.startswith(("CAMBOX_TALLY_WIFI_", "TALLY_RELEASE_"))}
    env.update(secrets or {})
    env.update(release if release is not None else fake_release_env(tmp_path))
    env.update({"PATH": f"{fakebin}:{os.environ['PATH']}",
                "BOX_PATH": str(box["stub"]), "FAKE_STATE": str(box["state"]),
                "CAMBOX_TALLY_ROOT": str(tmp_path / "root"), "FAKE_SSH_LOG": str(tmp_path / "ssh.log"),
                "TMPDIR": str(tmp_path)})
    r = subprocess.run(["bash", str(cli), *args], capture_output=True, text=True, env=env, timeout=120)
    return r, box


def _checkout(tmp_path, committed_pin, tree_pin):
    """A git checkout of scripts/ whose HEAD holds COMMITTED_PIN (None = no committed pin) while its
    working tree holds TREE_PIN: an uncommitted pin edit by another session in the shared dev1 checkout.
    Every other file of scripts/ is committed as it is (issue 1606 review: the deploy reads the machine
    facts from HEAD too). Returns its cambox-tally-deploy.sh."""
    repo = tmp_path / "checkout"
    shutil.copytree(REPO / "scripts", repo / "scripts", symlinks=True)
    pin = repo / "scripts" / "tally-release.pin"
    pin.unlink()

    def git(*a):
        subprocess.run(["git", "-C", str(repo), "-c", "core.hooksPath=/dev/null", "-c", "user.name=t",
                        "-c", "user.email=t@example.invalid", *a], check=True, capture_output=True)
    git("init", "-q")
    if committed_pin is not None:
        pin.write_text(committed_pin)
    git("add", "scripts")
    git("commit", "-q", "--allow-empty", "-m", "head")
    pin.write_text(tree_pin)
    return repo / "scripts" / "cambox-tally-deploy.sh"


def test_cli_stages_the_committed_pin_never_an_uncommitted_edit(tmp_path):
    rel = fake_release_env(tmp_path)
    committed = Path(rel.pop("TALLY_RELEASE_PIN_FILE")).read_text()
    # another session bumps the pin in the shared checkout and has not committed it (nor is it served)
    cli = _checkout(tmp_path, committed, committed.replace("v9.9.9", "v9.9.10"))
    r, box = _cli(tmp_path, "--plan", "--box", "cam3", "--ip", "192.0.2.5", release=rel, cli=cli)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "the tally release v9.9.9: cambox_tally.py sha" in r.stdout
    assert "v9.9.10" not in r.stdout + r.stderr.replace("scripts/tally-release.pin", "")
    assert "NOTE: the working tree's scripts/tally-release.pin is not the committed one" in r.stdout
    assert fk.log(box) == []


def test_cli_refuses_a_checkout_without_a_committed_pin(tmp_path):
    rel = fake_release_env(tmp_path)
    tree = Path(rel.pop("TALLY_RELEASE_PIN_FILE")).read_text()
    cli = _checkout(tmp_path, None, tree)
    r, box = _cli(tmp_path, "--plan", "--box", "cam3", "--ip", "192.0.2.5", release=rel, cli=cli)
    assert r.returncode == 2, r.stdout + r.stderr
    assert "cannot read the committed scripts/tally-release.pin" in r.stderr and "nothing was touched" in r.stderr
    assert "the tally release" not in r.stdout
    assert fk.log(box) == [] and not (tmp_path / "ssh.log").exists()


def test_cli_plan_touches_nothing_and_names_only_the_keys(tmp_path):
    r, box = _cli(tmp_path, "--plan", "--box", "cam3", "--ip", "192.0.2.5", secrets=SECRETS)
    assert r.returncode == 0, r.stderr
    assert "the tally release v9.9.9: cambox_tally.py sha" in r.stdout and "tally firmware v3" in r.stdout
    assert "credential keys set here: SSID,PASSWORD,OTA" in r.stdout
    # issue 1606: the machine the camera's tally will report
    assert "machine: --machine-name cam3 --machine-address 10.77.9.63" in r.stdout, r.stdout
    assert fk.log(box) == [] and not (tmp_path / "ssh.log").exists()
    for v in SECRETS.values():
        assert v not in r.stdout + r.stderr


def test_cli_apply_installs_reads_back_and_never_puts_a_secret_on_argv(tmp_path):
    r, box = _cli(tmp_path, "--apply", "--box", "cam3", "--ip", "192.0.2.5", secrets=SECRETS)
    # the read-back's CONF row reads the conf's real owner (this test's user, not root)
    assert "read-back FAILS" in r.stderr and "want 600:root" in r.stderr, r.stdout + r.stderr
    assert fk.root(box) == "ro" and fk.starts_on_rw(fk.log(box)) == []
    assert (tmp_path / "root/usr/local/lib/camera-box/tally/FIRMWARE_VERSION").is_file()
    assert (tmp_path / "root/usr/local/sbin/cambox-tally").read_text() == SERVICE["scripts/cambox_tally.py"]
    # issue 1606: the contract module + the drop-in rendered for cam3 (its ExecStart names the machine)
    assert (tmp_path / "root/usr/local/lib/camera-box/rig_contract.py").read_text() == SERVICE["scripts/rig_contract.py"]
    dropin = (tmp_path / "root/etc/systemd/system/cambox-tally.service.d/zz-camera-box.conf").read_text()
    assert "--machine-name cam3 --machine-address 10.77.9.63" in dropin
    argv = (tmp_path / "ssh.log").read_text()
    assert "bash -s" in argv
    for v in SECRETS.values():
        assert v not in argv and v not in r.stdout + r.stderr
    assert "/usr/local/sbin/cambox-tally is not installed" not in r.stderr  # every other row read ok


def test_cli_leaves_the_stage_to_a_program_whose_ssh_was_lost(tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_SSH_LOST", "1")
    monkeypatch.setenv("CAMBOX_LIVE_LOST_WAIT_S", "0")
    r, _ = _cli(tmp_path, "--apply", "--box", "cam3", "--ip", "192.0.2.5")
    argv = (tmp_path / "ssh.log").read_text()
    stage = argv.split("tar -C '", 1)[1].split("'", 1)[0]
    try:
        assert r.returncode == 1 and "connection to cam3 was lost" in r.stderr, r.stderr
        assert "rm -rf" not in argv and Path(stage).is_dir()
    finally:
        shutil.rmtree(stage, ignore_errors=True)


def test_the_shared_runner_holds_a_hang_up_too():
    body = (REPO / "scripts/lib/cambox-live-target.sh").read_text().split("cambox_live_run_program() {", 1)[1]
    assert "trap '' HUP INT TERM" in body.split("\n}\n", 1)[0]


def test_cli_refuses_without_the_pinned_release(tmp_path):
    rel = fake_release_env(tmp_path)
    shutil.rmtree(served(rel))
    r, box = _cli(tmp_path, "--plan", "--box", "cam3", "--ip", "192.0.2.5", release=rel)
    assert r.returncode == 2 and "the pinned tally release v9.9.9 could not be staged" in r.stderr, r.stderr
    assert "never another build" in r.stderr
    assert fk.log(box) == [] and not (tmp_path / "ssh.log").exists()


def test_cli_refuses_a_firmware_that_is_not_the_pins(tmp_path):
    rel = fake_release_env(tmp_path, fw_edit=lambda fw: (fw / "tally-firmware.bin").write_bytes(b"\xe9other"))
    r, box = _cli(tmp_path, "--plan", "--box", "cam3", "--ip", "192.0.2.5", release=rel)
    assert r.returncode == 2 and "the pinned tally firmware v9.9.9 could not be staged" in r.stderr, r.stderr
    assert fk.log(box) == []


def test_the_cambox_deploy_installs_the_s3_images_and_flasher(tmp_path):
    """The live program embeds tally_fw_install by `declare -f`: it must carry the image list too."""
    r, _box = _cli(tmp_path, "--apply", "--box", "cam3", "--ip", "192.0.2.5", secrets=SECRETS)
    tally = tmp_path / "root/usr/local/lib/camera-box/tally"
    for f in (*IMAGES, "flasher/esp32s3/esptool.py", "flasher/esp32s3/espota.py"):
        assert (tally / f).is_file(), (f, r.stdout + r.stderr)
    assert "missing" not in r.stderr and "not the pinned image" not in r.stderr



def test_cli_renders_the_machine_from_the_committed_facts_never_an_uncommitted_edit(tmp_path):
    """issue 1606 review: like the pin, the machine identity the drop-in's ExecStart carries (and the
    contract grade) comes from HEAD: another session's uncommitted fact edit in the shared dev1 checkout
    never reaches a live camera's unit."""
    rel = fake_release_env(tmp_path)
    committed = Path(rel.pop("TALLY_RELEASE_PIN_FILE")).read_text()
    cli = _checkout(tmp_path, committed, committed)
    fact = cli.parent / "mediabox-boxes" / "cam3.env"
    text = fact.read_text()
    assert "MEDIABOX_LAN_IP=10.77.9.63\n" in text
    fact.write_text(text.replace("MEDIABOX_LAN_IP=10.77.9.63\n", "MEDIABOX_LAN_IP=192.0.2.99\n"))
    r, box = _cli(tmp_path, "--plan", "--box", "cam3", "--ip", "192.0.2.5", release=rel, cli=cli)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "machine: --machine-name cam3 --machine-address 10.77.9.63 " in r.stdout, r.stdout
    assert "192.0.2.99" not in r.stdout + r.stderr
    assert "NOTE: the working tree's machine facts are not the committed ones" in r.stdout, r.stdout
    assert fk.log(box) == []


def test_a_failed_dropin_install_on_the_box_writes_no_release_unit(tmp_path):
    """issue 1606 review: the live program writes the drop-in BEFORE the unit; a stage without it fails
    inside the window and leaves no bare release unit for the start after the close."""
    box = _box(tmp_path)
    st = _stage(tmp_path)
    (st / "zz-camera-box.conf").unlink()
    root = tmp_path / "root"
    r = fk.run_text(box, _program(st), strict="set -euo pipefail", CAMBOX_TALLY_ROOT=str(root))
    assert r.returncode == 1 and "the install failed" in r.stderr, r.stdout + r.stderr
    assert not (root / "etc/systemd/system/cambox-tally.service").exists()
    assert fk.root(box) == "ro" and fk.starts_on_rw(fk.log(box)) == []
