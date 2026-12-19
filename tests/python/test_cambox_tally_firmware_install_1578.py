"""issue 1578 v3, cambox side: setup-device [tally-usb] installs cambox-tally, the firmware + the
credential, verify-device (be) grades them. Issue 1599: every installed byte is the pinned tally
release's (tests/python/tally_release_fake_1599.py serves one from file://)."""
import os
import shutil
import stat
import subprocess
from pathlib import Path

from tally_release_fake_1599 import IMAGES, SERVICE, fake_release_env, served, sha, want_line

REPO = Path(__file__).resolve().parent.parent.parent
LIB = REPO / "scripts/lib/cambox-tally.sh"


def _bash(script, *args, env=None):
    e = dict(os.environ)
    for k in ("CAMBOX_TALLY_WIFI_SSID", "CAMBOX_TALLY_WIFI_PASSWORD", "CAMBOX_TALLY_WIFI_OTA",
              "TALLY_RELEASE_PIN_FILE", "TALLY_RELEASE_URL", "TALLY_RELEASE_CACHE"):
        e.pop(k, None)
    e.update(env or {})
    return subprocess.run(["bash", "-c", 'set -euo pipefail; . "$1"; shift; ' + script, "h", str(LIB), *args],
                          capture_output=True, text=True, env=e)


def test_firmware_install_writes_the_conf_then_the_pinned_firmware(tmp_path):
    env = fake_release_env(tmp_path)
    root = tmp_path / "root"
    r = _bash('cambox_tally_firmware_install "$1" "$2"', str(REPO), str(root),
              env={**env, "CAMBOX_TALLY_WIFI_OTA": "o-t-a"})
    assert r.returncode == 0, r.stderr
    conf = root / "etc/camera-box/tally-wifi.conf"
    assert stat.S_IMODE(conf.stat().st_mode) == 0o600
    assert conf.read_text() == "OTA=o-t-a\n"
    assert "o-t-a" not in r.stdout + r.stderr
    fw = root / "usr/local/lib/camera-box/tally"
    assert (fw / "FIRMWARE_VERSION").read_text().strip() == "3"
    for img in IMAGES:
        assert sha(fw / img) == sha(served(env) / img)
    assert "tally firmware v3 (v9.9.9)" in r.stdout


def test_no_release_is_a_warning_and_the_conf_still_exists(tmp_path):
    env = fake_release_env(tmp_path)
    shutil.rmtree(served(env))
    root = tmp_path / "root"
    r = _bash('cambox_tally_firmware_install "$1" "$2" || echo "RC=$?"', str(REPO), str(root), env=env)
    assert "RC=2" in r.stdout and "WARNING" in r.stderr and "never another build" in r.stderr
    conf = root / "etc/camera-box/tally-wifi.conf"
    assert conf.is_file() and conf.read_text() == ""  # LoadCredential= needs the file
    assert not (root / "usr/local/lib/camera-box/tally").exists()


def test_install_takes_the_pinned_release_files_and_enables_the_unit(tmp_path):
    env = fake_release_env(tmp_path)
    fake = tmp_path / "bin"
    fake.mkdir()
    (fake / "systemctl").write_text('#!/bin/sh\necho "systemctl $*" >> "$CALLS"\n'
                                    '[ "$1" = is-enabled ] && echo enabled\nexit 0\n')
    (fake / "systemctl").chmod(0o755)
    root = tmp_path / "root"
    # issue 1606: + the contract module and camera-box's drop-in, for the camera named
    script = ('CAMBOX_TALLY_BIN_PATH="$2/usr/local/sbin/cambox-tally"; '
              'CAMBOX_TALLY_SERVICE_PATH="$2/etc/systemd/system/cambox-tally.service"; '
              'CAMBOX_TALLY_CONTRACT_PATH="$2$CAMBOX_TALLY_CONTRACT_PATH"; '
              'CAMBOX_TALLY_DROPIN_PATH="$2$CAMBOX_TALLY_DROPIN_PATH"; cambox_tally_install "$1" cam3')
    e = {**env, "PATH": f"{fake}:{os.environ['PATH']}", "CALLS": str(tmp_path / "calls")}
    r = _bash(script, str(REPO), str(root), env=e)
    assert r.returncode == 0, r.stderr
    assert (root / "usr/local/sbin/cambox-tally").read_text() == SERVICE["scripts/cambox_tally.py"]
    assert stat.S_IMODE((root / "usr/local/sbin/cambox-tally").stat().st_mode) == 0o755
    assert (root / "etc/systemd/system/cambox-tally.service").read_text() == SERVICE["systemd/cambox-tally.service"]
    assert (root / "usr/local/lib/camera-box/rig_contract.py").read_text() == SERVICE["scripts/rig_contract.py"]
    assert (root / "etc/systemd/system/cambox-tally.service.d/zz-camera-box.conf").is_file()
    assert (tmp_path / "calls").read_text().splitlines() == [
        "systemctl daemon-reload", "systemctl enable cambox-tally", "systemctl is-enabled cambox-tally"]
    # no release: nothing installed, the reason named
    shutil.rmtree(served(env))
    shutil.rmtree(env["TALLY_RELEASE_CACHE"])
    r = _bash(script, str(REPO), str(tmp_path / "root2"), env=e)
    assert r.returncode == 1 and "the pinned tally release could not be read" in r.stderr
    assert not (tmp_path / "root2").exists()


def test_the_wanted_copy_is_the_pinned_release_cambox_tally_and_its_unit(tmp_path):
    env = fake_release_env(tmp_path, service={"scripts/cambox_tally.py": "# another fake cambox_tally\n"})
    r = _bash('cambox_tally_want_sha "$1" cam3', str(REPO), env=env)
    assert r.returncode == 0, r.stderr
    p = tmp_path / "x.py"
    p.write_text("# another fake cambox_tally\n")
    u = tmp_path / "x.service"
    u.write_text(SERVICE["systemd/cambox-tally.service"])
    c = tmp_path / "x-contract.py"
    c.write_text(SERVICE["scripts/rig_contract.py"])
    # issue 1606: + the contract module and THIS camera's drop-in (4 fields)
    assert r.stdout.split()[:3] == [sha(p), sha(u), sha(c)] and len(r.stdout.split()) == 4


# one sha per image (5 since tally v0.1.3), then the manifest
WANT = "3 v9.9.9 " + " ".join(c * 64 for c in "abcdef")
GOOD = ("SHA cafe\nUNITSHA beef\nENABLED enabled\nACTIVE active\nFWVER 3\n"
        + "".join("FWSHA %s %s\n" % (img, c * 64) for img, c in zip(IMAGES, "abcde"))
        + "FWMANIFEST " + "f" * 64 + "\nCONF 600:root\n")


def test_verdict_grades_the_firmware_only_when_asked():
    def v(block, *a):
        return _bash('cambox_tally_verdict "$@"', block, "cafe", *a).stdout.strip()
    assert v(GOOD, WANT) == "ok"
    assert v(GOOD) == "ok"
    assert v(GOOD.replace("FWVER 3", "FWVER 2"), WANT) == "tally firmware v2 installed, the tally pin v9.9.9 carries v3"
    assert "want 600:root" in v(GOOD.replace("CONF 600:root", "CONF 644:root"), WANT)
    assert "is not the pinned release's" in v(GOOD.replace("FWMANIFEST " + "f" * 64, "FWMANIFEST " + "9" * 64), WANT)
    assert "is not the pinned image" in v(GOOD.replace("b" * 64, "f" * 64), WANT)
    assert v(GOOD.replace("FWVER 3", "FWVER none")) == "ok"  # the 2-argument call ignores it
    assert "is-active" in v(GOOD.replace("ACTIVE active", "ACTIVE failed"), WANT)


def test_the_unit_is_graded_against_the_pinned_release():
    def v(block, want):
        return _bash('cambox_tally_verdict "$@"', block, want, WANT).stdout.strip()
    assert v(GOOD, "cafe beef") == "ok"
    assert v(GOOD, "cafe f00d") == ("/etc/systemd/system/cambox-tally.service differs from the pinned tally "
                                    "release's systemd/cambox-tally.service (sha beef != f00d)")
    assert "cambox-tally.service is not installed" in v(GOOD.replace("UNITSHA beef", "UNITSHA none"), "cafe beef")
    assert v(GOOD, "cafe") == "ok"                       # a one-word want grades the helper only


def _verdict(block, want="a" * 64):
    r = _bash('cambox_tally_verdict "$1" "$2"', block, want)
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


def test_verdict_ok_only_for_the_same_copy_enabled_and_running():
    good = "SHA " + "a" * 64 + "\nENABLED enabled\nACTIVE active"
    assert _verdict(good) == "ok"
    assert "not installed" in _verdict("SHA none\nENABLED none\nACTIVE none")
    assert "differs from the pinned tally release's" in _verdict(good, want="b" * 64)
    assert "is-enabled='disabled'" in _verdict(good.replace("ENABLED enabled", "ENABLED disabled"))
    assert "is-active='failed'" in _verdict(good.replace("ACTIVE active", "ACTIVE failed"))
    assert "not installed" in _verdict("")


def test_gather_snippet_keeps_the_service_lines_first_then_the_firmware():
    snip = _bash("cambox_tally_gather_snippet").stdout
    assert snip.index('"SHA ') < snip.index('"UNITSHA ') < snip.index('"ACTIVE ') < snip.index('"FWVER ') \
        < snip.index('"FWSHA ') < snip.index('"FWMANIFEST ') < snip.index('"CONF ')
    assert "FLASHER" not in snip


def test_gather_snippet_reads_the_box_through_its_tools(tmp_path):
    stub = tmp_path / "bin"
    stub.mkdir()
    (stub / "systemctl").write_text('#!/bin/sh\n[ "$1" = is-enabled ] && echo enabled && exit 0\necho active\n')
    (stub / "sha256sum").write_text('#!/bin/sh\necho "cafe  $1"\n')
    for f in stub.iterdir():
        f.chmod(0o755)
    snippet = _bash("cambox_tally_gather_snippet").stdout
    out = subprocess.run(["bash", "-c", snippet], capture_output=True, text=True, check=True,
                         env={"PATH": f"{stub}:/usr/bin:/bin"}).stdout
    assert out.split("\n")[:4] == ["SHA cafe", "UNITSHA cafe", "ENABLED enabled", "ACTIVE active"]
    assert "FWSHA tally-firmware-esp32s3-ota.bin cafe" in out.split("\n")


def test_a_real_install_grades_ok_against_the_fake_pin(tmp_path):
    env = fake_release_env(tmp_path)
    root = tmp_path / "root"
    assert _bash('cambox_tally_firmware_install "$1" "$2"', str(REPO), str(root), env=env).returncode == 0
    script = ('TALLY_FW_DIR="$1$TALLY_FW_DIR"; TALLY_FW_CONF="$1$TALLY_FW_CONF"; '
              'b="$(bash -c "$(tally_fw_gather_snippet)")"; tally_fw_verdict "$b" "$(tally_fw_want "$2")" "$(id -un)"')
    r = _bash(script, str(root), str(REPO), env=env)
    assert r.returncode == 0 and r.stdout.strip() == "ok", r.stdout + r.stderr
    assert want_line(env).startswith("3 v9.9.9 ")


def test_a_real_install_of_the_helper_unit_and_firmware_grades_ok_and_a_changed_unit_fails(tmp_path):
    env = fake_release_env(tmp_path)
    fake = tmp_path / "bin"
    fake.mkdir()
    (fake / "systemctl").write_text('#!/bin/sh\ncase "$1" in is-enabled) echo enabled ;; is-active) echo active ;; esac\n'
                                    'exit 0\n')
    (fake / "systemctl").chmod(0o755)
    for tool, out in (("findmnt", "ext4"), ("readlink", "private/cambox-tally")):  # issue 1602: the state place
        (fake / tool).write_text(f"#!/bin/sh\necho {out}\n")
        (fake / tool).chmod(0o755)
    root = tmp_path / "root"
    # the helper + unit install to their constants (prefixed here); the firmware install takes the
    # root as its argument; the box read sees all four under the root
    unit_paths = ('CAMBOX_TALLY_BIN_PATH="$2$CAMBOX_TALLY_BIN_PATH"; '
                  'CAMBOX_TALLY_SERVICE_PATH="$2$CAMBOX_TALLY_SERVICE_PATH"; '
                  'CAMBOX_TALLY_CONTRACT_PATH="$2$CAMBOX_TALLY_CONTRACT_PATH"; '
                  'CAMBOX_TALLY_DROPIN_PATH="$2$CAMBOX_TALLY_DROPIN_PATH"; ')
    e = {**env, "PATH": f"{fake}:{os.environ['PATH']}"}
    r = _bash(unit_paths + 'cambox_tally_install "$1" cam3 && cambox_tally_firmware_install "$1" "$2"', str(REPO), str(root), env=e)
    assert r.returncode == 0, r.stderr
    grade = unit_paths + ('TALLY_FW_DIR="$2$TALLY_FW_DIR"; TALLY_FW_CONF="$2$TALLY_FW_CONF"; '
                          'b="$(bash -c "$(cambox_tally_gather_snippet)")"; '
                          'cambox_tally_verdict "$b" "$(cambox_tally_want_sha "$1" cam3)" "$(tally_fw_want "$1")"')
    out = _bash(grade, str(REPO), str(root), env=e).stdout.strip()
    owner = subprocess.run(["id", "-un"], capture_output=True, text=True).stdout.strip()
    assert out == ("ok" if owner == "root" else "%s is '600:%s', want 600:root" % (root / "etc/camera-box/tally-wifi.conf", owner))
    unit = root / "etc/systemd/system/cambox-tally.service"
    unit.write_text(unit.read_text() + "CPUAffinity=3\n")
    out = _bash(grade, str(REPO), str(root), env=e).stdout.strip()
    assert out.startswith("%s differs from the pinned tally release's systemd/cambox-tally.service" % unit), out


def test_setup_and_verify_wire_it():
    setup = (REPO / "scripts/setup-device.sh").read_text()
    verify = (REPO / "scripts/verify-device.sh").read_text()
    assert setup.count('. "$HERE/lib/cambox-tally.sh"') == 1
    call = setup.index('cambox_tally_firmware_install "$HERE/.." || tfrc=$?')
    # issue 1606: the drop-in names THIS camera's machine
    assert setup.index('cambox_tally_install "$HERE/.." "$CAMERA_NAME" || fail') < call < setup.index("# STEP 18")
    assert '[ "$tfrc" = 0 ] || [ "$tfrc" = 2 ] || fail' in setup
    assert verify.count('. "$HERE/lib/cambox-tally.sh"') == 1
    assert 'TALLY_WANT="$(cambox_tally_want_sha "$HERE/.." "$CAMERA_NAME")" || TALLY_WANT=""' in verify
    assert 'TALLY_FW_WANT="$(tally_fw_want "$HERE/..")" || TALLY_FW_WANT=""' in verify
    be = verify.index('TALLY_VERDICT="$(cambox_tally_verdict "$TALLY_BLOCK" "$TALLY_WANT" "$TALLY_FW_WANT")"')
    assert 0 <= be < verify.index("# (q) .bak cruft drift")
    # an unreadable pin is a FAIL by name, never a verdict against nothing
    assert verify.index('elif [ -z "$TALLY_WANT" ] || [ -z "$TALLY_FW_WANT" ]; then') > be
    # the release is read only for a box that answered: an unreachable box never fetches it
    gate = verify.index('if [ "$berc" -eq 0 ]; then')
    assert verify.index('TALLY_BLOCK="$(ssh_box') < gate < verify.index('cambox_tally_want_sha "$HERE/.."') < be
