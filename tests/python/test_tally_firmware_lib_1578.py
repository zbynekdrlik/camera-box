"""issue 1578 v3: scripts/lib/tally-firmware.sh -- fetch, install, the secrets file, the grade.
Issue 1599: the firmware dir is the pinned tally release's (tests/python/tally_release_fake_1599.py)."""
import os
import stat
import subprocess
from pathlib import Path

from tally_release_fake_1599 import IMAGES, fake_release_env, served, want_line
from tally_release_fake_1599 import firmware_dir as _artifact  # noqa: F401 -- the other tests import it from here

REPO = Path(__file__).resolve().parent.parent.parent
LIB = REPO / "scripts/lib/tally-firmware.sh"


def _bash(script, *args, env=None):
    e = dict(os.environ)
    for k in ("CAMBOX_TALLY_WIFI_SSID", "CAMBOX_TALLY_WIFI_PASSWORD", "CAMBOX_TALLY_WIFI_OTA",
              "TALLY_RELEASE_PIN_FILE", "TALLY_RELEASE_URL", "TALLY_RELEASE_CACHE"):
        e.pop(k, None)
    e.update(env or {})
    return subprocess.run(["bash", "-c", 'set -euo pipefail; . "$1"; shift; ' + script, "h", str(LIB), *args],
                          capture_output=True, text=True, env=e)


def test_src_ok_names_what_is_missing(tmp_path):
    a = _artifact(tmp_path / "a")
    assert _bash('tally_fw_src_ok "$1"', str(a)).returncode == 0
    (a / "flasher/espota.py").unlink()
    r = _bash('tally_fw_src_ok "$1"', str(a))
    assert r.returncode == 1 and "espota.py missing" in r.stdout
    b = _artifact(tmp_path / "b", ver="x3")
    assert "not a number" in _bash('tally_fw_src_ok "$1"', str(b)).stdout


def test_fetch_takes_the_pinned_release_and_refuses_an_incomplete_one(tmp_path):
    env = fake_release_env(tmp_path)
    dest = tmp_path / "dest"
    r = _bash('tally_fw_fetch "$1" "$2"', str(dest), str(REPO), env=env)
    assert r.returncode == 0, r.stderr
    assert (dest / "flasher/esptool.py").is_file()
    assert (dest / "tally-firmware.bin").read_bytes() == (served(env) / "tally-firmware.bin").read_bytes()
    bad = fake_release_env(tmp_path, name="incomplete", fw_edit=lambda fw: (fw / "flasher/espota.py").unlink())
    r = _bash('tally_fw_fetch "$1" "$2"', str(tmp_path / "d2"), str(REPO), env=bad)
    assert r.returncode != 0 and "flasher/espota.py missing" in r.stderr, r.stderr


def test_install_swaps_the_whole_dir_with_readable_modes(tmp_path):
    root = tmp_path / "root"
    old = root / "usr/local/lib/camera-box/tally"
    old.mkdir(parents=True)
    (old / "stale.bin").write_text("old")
    a = _artifact(tmp_path / "a")
    os.chmod(a / "flasher/esptool.py", 0o600)
    r = _bash('tally_fw_install "$1" "$2"', str(a), str(root))
    assert r.returncode == 0, r.stderr
    assert not (old / "stale.bin").exists()
    assert (old / "FIRMWARE_VERSION").read_text().strip() == "3"
    assert stat.S_IMODE((old / "flasher/esptool.py").stat().st_mode) == 0o644
    assert stat.S_IMODE((old / "flasher/serial").stat().st_mode) == 0o755
    assert not list(old.parent.glob("tally.*"))


def test_conf_is_created_empty_then_filled_then_kept(tmp_path):
    conf = tmp_path / "etc/camera-box/tally-wifi.conf"
    r = _bash('tally_fw_conf_write "$1"', str(tmp_path))
    assert r.returncode == 0, r.stderr
    assert conf.read_text() == ""
    assert stat.S_IMODE(conf.stat().st_mode) == 0o600
    secret = "pa ss=wörd$`x"
    env = {"CAMBOX_TALLY_WIFI_SSID": "venue", "CAMBOX_TALLY_WIFI_PASSWORD": secret}
    r = _bash('tally_fw_conf_write "$1"', str(tmp_path), env=env)
    assert r.returncode == 0, r.stderr
    assert secret not in r.stdout + r.stderr and "venue" not in r.stdout + r.stderr
    assert conf.read_text() == "SSID=venue\nPASSWORD=%s\n" % secret
    # the strih passes only the OTA password: the WiFi lines stay
    r = _bash('tally_fw_conf_write "$1"', str(tmp_path), env={"CAMBOX_TALLY_WIFI_OTA": "otapw"})
    assert conf.read_text() == "SSID=venue\nPASSWORD=%s\nOTA=otapw\n" % secret
    assert stat.S_IMODE(conf.stat().st_mode) == 0o600
    # nothing in the env: kept as is
    r = _bash('tally_fw_conf_write "$1"', str(tmp_path))
    assert "kept" in r.stdout and conf.read_text().endswith("OTA=otapw\n")


def test_conf_refuses_a_value_with_a_tab_or_line_break(tmp_path):
    for bad in ("a\tb", "a\nOTA=x", "a\rb"):
        r = _bash('tally_fw_conf_write "$1"', str(tmp_path), env={"CAMBOX_TALLY_WIFI_PASSWORD": bad})
        assert r.returncode != 0 and "refused" in r.stderr
    assert not (tmp_path / "etc/camera-box/tally-wifi.conf").exists()


def test_the_grade_reads_a_real_install_through_the_snippet(tmp_path):
    env = fake_release_env(tmp_path)
    root = tmp_path / "r"
    assert _bash('tally_fw_fetch "$1" "$2"', str(tmp_path / "fw"), str(REPO), env=env).returncode == 0
    assert _bash('tally_fw_install "$1" "$2"', str(tmp_path / "fw"), str(root)).returncode == 0
    assert _bash('tally_fw_conf_write "$1"', str(root)).returncode == 0
    want = _bash('tally_fw_want "$1"', str(REPO), env=env).stdout.strip()
    assert want == want_line(env)
    script = ('TALLY_FW_DIR="$1$TALLY_FW_DIR"; TALLY_FW_CONF="$1$TALLY_FW_CONF"; '
              'b="$(bash -c "$(tally_fw_gather_snippet)")"; printf "%s\\n" "$b"; tally_fw_verdict "$b" "$2"')
    r = _bash(script, str(root), want)
    lines = r.stdout.splitlines()
    assert "FWVER 3" in lines and "FWMANIFEST %s" % want.split()[2 + len(IMAGES)] in lines
    for img in IMAGES:
        assert "FWSHA %s %s" % (img, want.split()[2 + IMAGES.index(img)]) in lines
    owner = subprocess.run(["id", "-un"], capture_output=True, text=True).stdout.strip()
    assert "CONF 600:%s" % owner in lines
    # the conf belongs to root on a box; here the test user, so the last row names the owner
    assert lines[-1] == ("ok" if owner == "root" else "%s is '600:%s', want 600:root" % (root / "etc/camera-box/tally-wifi.conf", owner))
    newer = want.replace("3 v9.9.9", "4 v9.9.10", 1)
    assert "tally firmware v3 installed, the tally pin v9.9.10 carries v4" in _bash(script, str(root), newer).stdout.splitlines()[-1]


def _good(want):
    w = want.split()
    return "\n".join(["FWVER %s" % w[0]] + ["FWSHA %s %s" % (img, w[2 + i]) for i, img in enumerate(IMAGES)]
                     + ["FWMANIFEST %s" % w[2 + len(IMAGES)], "CONF 600:root"])


# one sha per image (tally v0.1.3: esp8266, the S3 pair, the C3 pair), then the manifest
WANT = "3 v9.9.9 " + " ".join(c * 64 for c in "abcdef")


def _v(block, want=WANT):
    return _bash('tally_fw_verdict "$1" "$2"', block, want).stdout.strip()


def test_verdict_rows():
    good = _good(WANT)
    assert _v(good) == "ok"
    assert "no tally firmware" in _v("FWVER none\nFWMANIFEST none\nCONF none")
    assert "v3 installed, the tally pin v9.9.10 carries v4" in _v(good, WANT.replace("3 v9.9.9", "4 v9.9.10"))
    assert "tally-firmware.bin missing" in _v(good.replace("FWSHA tally-firmware.bin " + "a" * 64, "FWSHA tally-firmware.bin none"))
    other = _v(good.replace("a" * 64, "d" * 64))
    assert "tally-firmware.bin is not the pinned image (sha256 dddddddddddd, the tally pin v9.9.9 says aaaaaaaaaaaa)" in other
    # issue 1599 review: the whole dir by bytes (the flashers included), not six files that exist
    other = _v(good.replace("FWMANIFEST " + "f" * 64, "FWMANIFEST " + "9" * 64))
    assert "is not the pinned release's (manifest sha256 999999999999, the tally pin v9.9.9 says ffffffffffff)" in other
    assert "could not be read" in _v(good.replace("FWMANIFEST " + "f" * 64, "FWMANIFEST none"))
    assert "want 600:root" in _v(good.replace("CONF 600:root", "CONF 644:root"))
    assert "want 600:root" in _v(good.replace("CONF 600:root", "CONF none"))
    assert "the tally pin (scripts/tally-release.pin) is unreadable" in _v(good, "")
    assert "unreadable" in _v(good, "3 v9.9.9 " + "a" * 64)      # a short want line grades nothing
    assert "unreadable" in _v(good, WANT.rsplit(" ", 1)[0])     # nor one without the manifest


def test_the_grade_fails_without_the_s3_images():
    good = _good(WANT)
    # issue 1587: the ESP32-S3 images are graded like the ESP8266 one; an old gather without them is not ok
    assert "tally-firmware-esp32s3.bin missing" in _v(good.replace("FWSHA tally-firmware-esp32s3.bin " + "b" * 64 + "\n", ""))
    assert "tally-firmware-esp32s3-ota.bin is not the pinned image" in _v(good.replace("c" * 64, "e" * 64))


def test_the_lib_refuses_a_firmware_dir_without_the_s3_images(tmp_path):
    for missing in ("tally-firmware-esp32s3.bin", "tally-firmware-esp32s3-ota.bin", "flasher/esp32s3/esptool.py",
                    "flasher/esp32s3/espota.py"):
        a = _artifact(tmp_path / missing.replace("/", "_"))
        (a / missing).unlink()
        r = _bash('tally_fw_src_ok "$1"', str(a))
        assert r.returncode == 1 and missing in r.stdout, (missing, r.stdout)


def _installed(tmp_path, env):
    """A real install of the fake release's firmware under a root + the gather + the want line."""
    root = tmp_path / "r"
    assert _bash('tally_fw_fetch "$1" "$2"', str(tmp_path / "fw"), str(REPO), env=env).returncode == 0
    assert _bash('tally_fw_install "$1" "$2"', str(tmp_path / "fw"), str(root)).returncode == 0
    assert _bash('tally_fw_conf_write "$1"', str(root)).returncode == 0
    script = ('TALLY_FW_DIR="$1$TALLY_FW_DIR"; TALLY_FW_CONF="$1$TALLY_FW_CONF"; '
              'tally_fw_verdict "$(bash -c "$(tally_fw_gather_snippet)")" "$(tally_fw_want "$2")" "$(id -un)"')
    return root / "usr/local/lib/camera-box/tally", lambda: _bash(script, str(root), str(REPO), env=env).stdout.strip()


def test_a_changed_flasher_or_an_extra_file_fails_the_grade(tmp_path):
    env = fake_release_env(tmp_path)
    fw, verdict = _installed(tmp_path, env)
    assert verdict() == "ok"
    esptool = fw / "flasher/esp32s3/esptool.py"
    keep = esptool.read_bytes()
    esptool.write_text("# another esptool\n")              # still there, other bytes
    assert "is not the pinned release's" in verdict()
    esptool.write_bytes(keep)
    assert verdict() == "ok"
    (fw / "flasher" / "stray.py").write_text("x\n")
    assert "is not the pinned release's" in verdict()


def test_the_want_manifest_is_the_pinned_dirs(tmp_path):
    env = fake_release_env(tmp_path)
    r = _bash('tally_fw_want "$1"', str(REPO), env=env)
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == want_line(env)
