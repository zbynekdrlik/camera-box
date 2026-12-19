"""Issue 1599: a stand-in tally release for the install tests (not a test module).

camera-box installs only the bytes of scripts/tally-release.pin. `fake_release_env` publishes a whole
release with the real layout (tally-firmware-<tag>.tar.gz = tally-firmware/ + the three images on
their own + tally-service-<tag>.tar.gz + SHA256SUMS) from a file:// directory and returns the env
(the lib's TALLY_RELEASE_PIN_FILE / TALLY_RELEASE_URL / TALLY_RELEASE_CACHE seams) that makes
scripts/lib/tally-release.sh take it, so nothing here reaches GitHub.
"""
import hashlib
import shutil
import tarfile
from pathlib import Path

# tally v0.1.3 (tally#2): the ESP32-C3 board of PP's lights adds two images
IMAGES = ("tally-firmware.bin", "tally-firmware-esp32s3.bin", "tally-firmware-esp32s3-ota.bin",
          "tally-firmware-esp32c3.bin", "tally-firmware-esp32c3-ota.bin")
IMAGE_KEYS = {"tally-firmware.bin": "TALLY_FIRMWARE_BIN_SHA256",
              "tally-firmware-esp32s3.bin": "TALLY_FIRMWARE_ESP32S3_BIN_SHA256",
              "tally-firmware-esp32s3-ota.bin": "TALLY_FIRMWARE_ESP32S3_OTA_BIN_SHA256",
              "tally-firmware-esp32c3.bin": "TALLY_FIRMWARE_ESP32C3_BIN_SHA256",
              "tally-firmware-esp32c3-ota.bin": "TALLY_FIRMWARE_ESP32C3_OTA_BIN_SHA256"}

# The service files under their paths; the unit template keeps the one `User=@USER@` line the
# installer fills, and the credential line the units read.
SERVICE = {
    "scripts/strih_tally.py": "# the fake release's strih_tally.py\n",
    "scripts/strih_tally_decision.py": "# the fake release's strih_tally_decision.py\n",
    "scripts/cambox_tally.py": "#!/usr/bin/env python3\n# the fake release's cambox_tally.py\n",
    # issue 1606 (tally v0.1.1): the rig-service contract v2 module both services import
    "scripts/rig_contract.py": "# the fake release's rig_contract.py\n",
    # like the real tool: websocket-client (`websocket`) is imported to send; on dev1 it lives only in
    # the user site, so the tool must run with the user site on (issue 1599 review)
    "scripts/tally-set-id-of.py": ("import sys\n"
                                   "try:\n    import websocket\nexcept ImportError as exc:\n"
                                   "    print('tally-set-id-of: could not send: %s' % exc, file=sys.stderr)\n"
                                   "    sys.exit(1)\n"
                                   "print('TOOL ' + getattr(websocket, 'TALLY_FAKE_SITE', 'another websocket') + ' '\n"
                                   "      + ' '.join(sys.argv[1:]))\n"
                                   "sys.exit(0 if '--host' in sys.argv else 2)\n"),
    "systemd/strih-tally.service.in": ("[Service]\nUser=@USER@\nLoadCredential=tally-wifi:/etc/camera-box/tally-wifi.conf\n"
                                       "ExecStart=/usr/bin/python3 /usr/local/lib/camera-box/strih_tally.py --port 9240\n"),
    "systemd/strih-tally-mdns.service": "[Service]\nEnvironmentFile=/etc/default/strih-tally\n",
    # issue 1606: v0.1.1's unit keeps its on/off in a StateDirectory, which camera-box's drop-in clears on
    # the read-only root
    "systemd/cambox-tally.service": ("[Service]\nExecStart=/usr/bin/python3 /usr/local/sbin/cambox-tally --name %l-usb\n"
                                     "DynamicUser=yes\nLoadCredential=tally-wifi:/etc/camera-box/tally-wifi.conf\n"
                                     "StateDirectory=cambox-tally\n"),
}


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def firmware_dir(d, ver="3"):
    """A complete firmware dir (what tally_fw_src_ok wants): the three images, FIRMWARE_VERSION and
    both boards' flashers."""
    d = Path(d)
    d.mkdir(parents=True)
    (d / "tally-firmware.bin").write_bytes(b"\xe9" + b"x" * 100)
    # issue 1587: the ESP32-S3 images (merged for USB, the app for OTA) and their flasher
    (d / "tally-firmware-esp32s3.bin").write_bytes(b"\xe9" + b"s" * 100)
    (d / "tally-firmware-esp32s3-ota.bin").write_bytes(b"\xe9" + b"o" * 100)
    # tally v0.1.3: the ESP32-C3 images (merged for USB, the app for OTA)
    (d / "tally-firmware-esp32c3.bin").write_bytes(b"\xe9" + b"c" * 100)
    (d / "tally-firmware-esp32c3-ota.bin").write_bytes(b"\xe9" + b"p" * 100)
    (d / "FIRMWARE_VERSION").write_text(ver + "\n")
    fl = d / "flasher"
    for sub in ("serial", "espressif", "flasher_stub", "esp32s3/esptool", "esp32s3/intelhex", "esp32s3/serial"):
        (fl / sub).mkdir(parents=True)
    for f in ("esptool.py", "espota.py", "serial/__init__.py", "esp32s3/esptool.py", "esp32s3/esptool/__init__.py",
              "esp32s3/intelhex/__init__.py", "esp32s3/serial/__init__.py", "esp32s3/espota.py"):
        (fl / f).write_text("# stub\n")
    return d


def fake_release_env(tmp_path, version="9.9.9", fw_version="3", service=None, fw_edit=None, name="fake-tally-release",
                     service_links=None, service_bytes=None):
    """Publish a release under TMP_PATH/NAME; returns the env that makes the lib use it. SERVICE
    overrides service file texts ({path: text}, None = drop the file); FW_EDIT(dir) may change the
    firmware dir before it is packed (the pin then holds what the tarball holds, the images' pin
    stays the image built first). SERVICE_LINKS ({path: target}) packs symlink entries into the
    service tarball (a crafted release); SERVICE_BYTES replaces that tarball's bytes outright (both
    pinned like any release's)."""
    base = Path(tmp_path) / name
    tag = "v%s" % version
    d = base / tag
    d.mkdir(parents=True)
    work = base / "work"
    fw = firmware_dir(work / "tally-firmware", fw_version)
    image_shas = {img: sha(fw / img) for img in IMAGES}
    for img in IMAGES:
        (d / img).write_bytes((fw / img).read_bytes())
    if fw_edit is not None:
        fw_edit(fw)
    fw_tb = d / ("tally-firmware-%s.tar.gz" % tag)
    with tarfile.open(fw_tb, "w:gz") as t:
        t.add(fw, arcname="tally-firmware")
    files = dict(SERVICE)
    files.update(service or {})
    svc_dir = work / "service"
    for rel, text in files.items():
        if text is None:
            continue
        p = svc_dir / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
    svc_tb = d / ("tally-service-%s.tar.gz" % tag)
    with tarfile.open(svc_tb, "w:gz") as t:
        for rel in sorted(files):
            if files[rel] is not None:
                t.add(svc_dir / rel, arcname=rel)
        for rel, target in (service_links or {}).items():
            info = tarfile.TarInfo(rel)
            info.type, info.linkname = tarfile.SYMTYPE, target
            t.addfile(info)
    if service_bytes is not None:
        svc_tb.write_bytes(service_bytes)
    assets = [fw_tb.name, svc_tb.name, *IMAGES]
    (d / "SHA256SUMS").write_text("".join("%s  %s\n" % (sha(d / a), a) for a in assets))
    lines = ["TALLY_RELEASE_TAG=%s" % tag, "TALLY_RELEASE_COMMIT=" + "c" * 40,
             "TALLY_FIRMWARE_TARBALL_SHA256=" + sha(fw_tb), "TALLY_SERVICE_TARBALL_SHA256=" + sha(svc_tb)]
    lines += ["%s=%s" % (IMAGE_KEYS[img], image_shas[img]) for img in IMAGES]
    lines.append("TALLY_FIRMWARE_VERSION=%s" % fw_version)
    pin = base / "pin"
    pin.write_text("\n".join(lines) + "\n")
    return {"TALLY_RELEASE_PIN_FILE": str(pin), "TALLY_RELEASE_URL": "file://%s" % base,
            "TALLY_RELEASE_CACHE": str(base / "cache")}


def fake_cached_env(tmp_path, **kw):
    """A release already in its cache and nothing served, for the deploy tests that stub curl: the
    tree step (tally_release_ensure) proves the cached tarballs and never downloads."""
    env = fake_release_env(tmp_path, name="fake-tally-cached", **kw)
    src = served(env)
    cache = Path(env["TALLY_RELEASE_CACHE"]) / src.name
    cache.mkdir(parents=True)
    for tb in src.glob("*.tar.gz"):
        shutil.copy(tb, cache / tb.name)
    shutil.rmtree(src)
    return env


def served(env):
    """The directory the fake release serves its tag's assets from."""
    pin = Path(env["TALLY_RELEASE_PIN_FILE"])
    tag = [ln.split("=", 1)[1] for ln in pin.read_text().splitlines() if ln.startswith("TALLY_RELEASE_TAG=")][0]
    return Path(env["TALLY_RELEASE_URL"][len("file://"):]) / tag


def manifest(d):
    """The firmware dir's manifest digest, computed independently of the lib: sha256 over the
    `sha256sum` lines (`<sha>  ./<path>`) of every regular file under D, sorted by path bytes."""
    d = Path(d)
    rels = sorted("./" + p.relative_to(d).as_posix() for p in d.rglob("*") if p.is_file() and not p.is_symlink())
    return hashlib.sha256("".join("%s  %s\n" % (sha(d / r[2:]), r) for r in rels).encode()).hexdigest()


def fake_firmware_dir(env):
    """The firmware dir the fake release packed (after any fw_edit)."""
    return Path(env["TALLY_RELEASE_URL"][len("file://"):]) / "work" / "tally-firmware"


def want_line(env):
    """The tally_fw_want line of the fake pin: version, tag, the three image sha256, the manifest of
    the pinned firmware dir."""
    kv = dict(ln.split("=", 1) for ln in Path(env["TALLY_RELEASE_PIN_FILE"]).read_text().splitlines() if "=" in ln)
    return " ".join([kv["TALLY_FIRMWARE_VERSION"], kv["TALLY_RELEASE_TAG"], *(kv[IMAGE_KEYS[i]] for i in IMAGES),
                     manifest(fake_firmware_dir(env))])
