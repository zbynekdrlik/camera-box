"""issue 1634: the pinned autofocus release on the cameras the pin names -- scripts/lib/cambox-autofocus.sh and
scripts/cambox-autofocus-deploy.sh on a fake release (file://) and the issue-1407 fake read-only box."""
import hashlib
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest
import ro_window_fakes_1407 as fk

REPO = Path(__file__).resolve().parent.parent.parent
LIB = REPO / "scripts/lib/cambox-autofocus.sh"
CLI = REPO / "scripts/cambox-autofocus-deploy.sh"
BIN, UNIT = b"\x7fELF the fake autofocus\n", b"[Service]\nExecStart=/usr/local/bin/autofocus\n"


def _sha(b):
    return hashlib.sha256(b).hexdigest()


RELAY_CONF = """# camera-box issue 1657: this camera's shading relay runs on another machine
[Service]
ExecStart=
ExecStart=/usr/local/bin/autofocus --relay http://cam3-shading.lan:8771
"""


def _release(tmp_path, served_bin=BIN, cameras="cam5", relays=None, mics=None):
    """A release v9.9.9 served from file://, and the pin that names it (sha256 of BIN / UNIT)."""
    d = tmp_path / "release/v9.9.9"
    d.mkdir(parents=True)
    (d / "autofocus-linux-amd64").write_bytes(served_bin)
    (d / "autofocus.service").write_bytes(UNIT)
    pin = tmp_path / "autofocus-release.pin"
    pin.write_text("AUTOFOCUS_RELEASE_TAG=v9.9.9\nAUTOFOCUS_LINUX_AMD64_SHA256=%s\nAUTOFOCUS_UNIT_SHA256=%s\n"
                   'AUTOFOCUS_CAMERAS="%s"\n' % (_sha(BIN), _sha(UNIT), cameras)
                   + ('AUTOFOCUS_RELAYS="%s"\n' % relays if relays is not None else "")
                   + ('AUTOFOCUS_MICROPHONES="%s"\n' % mics if mics else ""))
    return {"AUTOFOCUS_PIN_FILE": str(pin), "AUTOFOCUS_RELEASE_URL": "file://%s" % (tmp_path / "release")}


def _lib(call, *args, env=None):
    return subprocess.run(["bash", "-c", 'set -uo pipefail; . "$1"; shift; ' + call, "h", str(LIB), *map(str, args)],
                          capture_output=True, text=True, env={**os.environ, **(env or {})}, timeout=60)


def _box(tmp_path):
    box = fk.make_box(tmp_path)
    for t in ("mkdir", "stat", "hostname", "tee", "ln"):
        (box["stub"] / t).symlink_to(shutil.which(t, path="/usr/bin:/bin"))
    return box


def _stage(tmp_path):
    st = tmp_path / "stage"
    st.mkdir()
    (st / "autofocus").write_bytes(BIN)
    (st / "autofocus.service").write_bytes(UNIT)
    return st


def _run(tmp_path, box, stage, **fake):
    r = _lib('autofocus_live_program "$1"', stage)
    assert r.returncode == 0, r.stderr
    return fk.run_text(box, r.stdout, strict="set -euo pipefail", AUTOFOCUS_ROOT=str(tmp_path / "root"), **fake)


# --- the committed pin ---------------------------------------------------------------------------

def test_the_committed_pin_is_whole_and_names_its_cameras():
    assert _lib('autofocus_pin_tag "$1" && autofocus_want_sha "$1"', REPO).returncode == 0
    text = (REPO / "scripts/autofocus-release.pin").read_text()
    assert re.search(r"^AUTOFOCUS_RELEASE_COMMIT=[0-9a-f]{40}$", text, re.M)
    for n in range(1, 8):  # cam2, cam3: issue 1657; Poprad's cam1, cam4, cam6, cam7: issue 1441
        assert _lib('autofocus_wanted "$1" "$2"', REPO, f"cam{n}").returncode == 0, n
    for cam in ("cam8", "cam", ""):
        assert _lib('autofocus_wanted "$1" "$2"', REPO, cam).returncode == 1, cam


def test_an_unreadable_pin_is_an_error_never_a_not_wanted(tmp_path):
    r = _lib('autofocus_wanted "$1" cam5', REPO, env={"AUTOFOCUS_PIN_FILE": str(tmp_path / "none")})
    assert r.returncode == 2 and "AUTOFOCUS_CAMERAS" in r.stderr


# --- the fetch -----------------------------------------------------------------------------------

def test_the_fetch_takes_the_pinned_assets(tmp_path):
    r = _lib('autofocus_fetch "$1" "$2"', REPO, tmp_path / "out", env=_release(tmp_path))
    assert r.returncode == 0, r.stderr
    assert (tmp_path / "out/autofocus").read_bytes() == BIN
    assert (tmp_path / "out/autofocus.service").read_bytes() == UNIT


def test_other_bytes_than_the_pins_are_refused_and_removed(tmp_path):
    r = _lib('autofocus_fetch "$1" "$2"', REPO, tmp_path / "out", env=_release(tmp_path, served_bin=b"another"))
    assert r.returncode == 1 and "not the pinned ones" in r.stderr
    assert list((tmp_path / "out").iterdir()) == []


# --- setup-device --------------------------------------------------------------------------------

def _setup(tmp_path, camera, env):
    box = _box(tmp_path)
    for t in ("curl", "sha256sum", "cut", "sed", "head", "tr", "mktemp", "dirname"):
        dst = box["stub"] / t
        if not dst.exists():
            dst.symlink_to(shutil.which(t, path="/usr/bin:/bin"))
    root = tmp_path / "root"
    r = subprocess.run(["/bin/bash", "-c", 'set -uo pipefail; . "$1"; autofocus_setup "$2" "$3"', "h", str(LIB),
                        str(REPO), camera], capture_output=True, text=True, timeout=60,
                       env=fk.box_env(box, AUTOFOCUS_ROOT=str(root), FAKE_ROOT_START="rw", **env))
    return r, box, root


def test_setup_installs_and_enables_on_a_listed_camera_and_starts_nothing(tmp_path):
    r, box, root = _setup(tmp_path, "cam5", _release(tmp_path))
    lines = fk.log(box)
    assert fk.starts(lines) == [] and any("systemctl enable autofocus" in x for x in lines), (r.stderr, lines)
    assert (root / "usr/local/bin/autofocus").read_bytes() == BIN
    assert (root / "etc/systemd/system/autofocus.service").read_bytes() == UNIT
    assert os.readlink(root / "var/lib/autofocus") == "private/autofocus"


def test_setup_gives_an_unlisted_camera_nothing(tmp_path):
    r, box, root = _setup(tmp_path, "cam3", _release(tmp_path))
    assert r.returncode == 0 and "cam3 carries no autofocus" in r.stdout
    assert not root.exists() and fk.log(box) == []


# --- a camera whose relay runs on another machine (issue 1657) ---------------------------------------

DROPIN = "etc/systemd/system/autofocus.service.d/relay.conf"


def test_setup_writes_the_relay_of_a_camera_that_has_it_elsewhere(tmp_path):
    env = _release(tmp_path, cameras="cam3 cam5", relays="cam3=http://cam3-shading.lan:8771")
    r, _box_, root = _setup(tmp_path, "cam3", env)
    assert (root / DROPIN).read_text() == RELAY_CONF, r.stdout + r.stderr


def test_a_camera_with_its_own_relay_loses_an_old_dropin(tmp_path):
    (tmp_path / "root" / DROPIN).parent.mkdir(parents=True)
    (tmp_path / "root" / DROPIN).write_text(RELAY_CONF)
    r, _box_, root = _setup(tmp_path, "cam5", _release(tmp_path, relays="cam3=http://cam3-shading.lan:8771"))
    assert (root / "usr/local/bin/autofocus").exists() and not (root / DROPIN).exists(), r.stdout + r.stderr


@pytest.mark.parametrize("relays", ["cam3", "cam3=cam3-shading.lan:8771", "cam3=http://x.lan:8771/a b", "cam3=http://a;id"])
def test_a_malformed_relay_line_installs_nothing(tmp_path, relays):
    r, _box_, root = _setup(tmp_path, "cam3", _release(tmp_path, cameras="cam3", relays=relays))
    assert not (root / "usr/local/bin/autofocus").exists() and "AUTOFOCUS_RELAYS" in r.stderr, r.stdout + r.stderr


@pytest.mark.parametrize("camera,sha,want", [
    ("cam3", _sha(RELAY_CONF.encode()), "ok 9.9.9 off"),
    ("cam3", "none", "fail /etc/systemd/system/autofocus.service.d/relay.conf"),
    ("cam5", "none", "ok 9.9.9 off"),
    ("cam5", _sha(RELAY_CONF.encode()), "fail /etc/systemd/system/autofocus.service.d/relay.conf"),
])
def test_the_verdict_grades_the_relay_of_the_camera(tmp_path, camera, sha, want):
    env = _release(tmp_path, cameras="cam3 cam5", relays="cam3=http://cam3-shading.lan:8771")
    r = _lib('autofocus_verdict "$1" "$2" "$3"', _block(RELAY=sha), REPO, camera, env=env)
    assert r.returncode == 0 and r.stdout.startswith(want), r.stdout + r.stderr


# --- the open microphones from fohmixer's hub (issue 1725) ---------------------------------------------

MIC_KEY, MIC_CONF = "etc/autofocus/fohmixer-key", "etc/systemd/system/autofocus.service.d/fohmixer.conf"
MIC_ENV = {"AUTOFOCUS_FOHMIXER_KEY": "a-test-word", "AUTOFOCUS_FOHMIXER": "http://hub.example:1234"}


def test_a_camera_that_hears_the_microphones_gets_the_key_and_the_dropin(tmp_path):
    r, _box_, root = _setup(tmp_path, "cam5", {**_release(tmp_path, mics="cam5"), **MIC_ENV})
    assert (root / MIC_KEY).read_text() == "a-test-word" and (root / MIC_KEY).stat().st_mode & 0o777 == 0o600
    conf = (root / MIC_CONF).read_text()
    assert "LoadCredential=fohmixer-key:/etc/autofocus/fohmixer-key\n" in conf
    assert "Environment=AUTOFOCUS_FOHMIXER=http://hub.example:1234\n" in conf and "KEY=%d/fohmixer-key\n" in conf
    assert "a-test-word" not in conf + r.stdout + r.stderr


def test_an_install_without_the_values_keeps_what_the_camera_has(tmp_path):
    box, root = _box(tmp_path), tmp_path / "root"
    for f in (MIC_KEY, MIC_CONF):
        (root / f).parent.mkdir(parents=True, exist_ok=True)
        (root / f).write_text("kept")
    assert _run(tmp_path, box, _stage(tmp_path)).returncode == 0
    assert [(root / f).read_text() for f in (MIC_KEY, MIC_CONF)] == ["kept", "kept"]


def test_the_live_program_writes_the_staged_key(tmp_path):
    st = _stage(tmp_path)
    r = _lib('autofocus_stage_mic "$1" cam5 "$2"', REPO, st, env={**_release(tmp_path, mics="cam5"), **MIC_ENV})
    assert r.returncode == 0, r.stderr
    r = _run(tmp_path, _box(tmp_path), st)
    assert r.returncode == 0, r.stderr
    assert (tmp_path / "root" / MIC_KEY).read_text() == "a-test-word" and (tmp_path / "root" / MIC_CONF).exists()


@pytest.mark.parametrize("env", [{**MIC_ENV, "AUTOFOCUS_FOHMIXER": ""}, {**MIC_ENV, "AUTOFOCUS_FOHMIXER_KEY": ""},
                                 {**MIC_ENV, "AUTOFOCUS_FOHMIXER_KEY": "two words"}])
def test_half_of_the_values_is_refused_and_the_key_is_not_told(tmp_path, env):
    r = _lib('autofocus_stage_mic "$1" cam5 "$2"', REPO, tmp_path, env={**_release(tmp_path, mics="cam5"), **env})
    assert r.returncode == 1 and "issue 1725" in r.stderr and "a-test-word" not in r.stderr and "two words" not in r.stderr
    assert not (tmp_path / "fohmixer-key").exists()


@pytest.mark.parametrize("mic,camera,want", [("600:0", "cam5", "ok "), ("none", "cam5", "fail /etc/autofocus/fohmixer-key"),
                                             ("644:0", "cam5", "fail /etc/autofocus"), ("none", "cam6", "ok ")])
def test_the_verdict_grades_the_microphones(tmp_path, mic, camera, want):
    env = _release(tmp_path, cameras="cam5 cam6", mics="cam5")
    r = _lib('autofocus_verdict "$1" "$2" "$3"', _block(MIC=mic), REPO, camera, env=env)
    assert r.stdout.startswith(want), r.stdout + r.stderr


# --- the live program ----------------------------------------------------------------------------

def test_the_service_stops_before_the_one_window_and_starts_after_the_close(tmp_path):
    """cam5 20.12.2026: a swap under the running service left / rw for ~2 min."""
    box = _box(tmp_path)
    r = _run(tmp_path, box, _stage(tmp_path))
    assert r.returncode == 0, r.stdout + r.stderr
    lines = fk.log(box)
    order = [fk.index(lines, x) for x in ("systemctl stop autofocus", "mount -o remount,rw", "systemctl enable autofocus",
                                          "mount -o remount,ro", "systemctl start autofocus")]
    assert order == sorted(order) and fk.root(box) == "ro" and fk.starts_on_rw(lines) == []
    root = tmp_path / "root"
    assert (root / "usr/local/bin/autofocus").read_bytes() == BIN
    assert (root / "usr/local/bin/autofocus").stat().st_mode & 0o777 == 0o755
    assert not (root / "usr/local/bin/autofocus.new").exists()
    assert os.readlink(root / "var/lib/autofocus") == "private/autofocus"


def test_a_failed_write_closes_the_root_and_starts_what_is_installed(tmp_path):
    box, st = _box(tmp_path), _stage(tmp_path)
    (st / "autofocus").unlink()
    r = _run(tmp_path, box, st)
    assert r.returncode == 1 and "the install failed" in r.stderr
    assert fk.root(box) == "ro" and len(fk.starts(fk.log(box))) == 1


def test_a_first_install_has_nothing_to_stop(tmp_path):
    box = _box(tmp_path)
    r = _run(tmp_path, box, _stage(tmp_path), FAKE_NOT_LOADED_UNITS="autofocus")
    assert r.returncode == 0, r.stdout + r.stderr
    assert not any("systemctl stop" in x for x in fk.log(box)) and fk.root(box) == "ro"


def test_a_busy_root_starts_nothing(tmp_path):
    box = _box(tmp_path)
    r = _run(tmp_path, box, _stage(tmp_path), FAKE_RO_FAIL="1")
    assert r.returncode == 1 and "root is NOT read-only" in r.stderr and fk.starts(fk.log(box)) == []


def test_a_program_cut_off_in_transfer_changes_nothing(tmp_path):
    box = _box(tmp_path)
    text = _lib('autofocus_live_program "$1"', _stage(tmp_path)).stdout
    cut = text[:text.index("_af_rc=0")]
    assert "remount,rw" in cut
    subprocess.run(["/bin/bash", "-s"], input=cut, text=True, capture_output=True, timeout=60,
                   env=fk.box_env(box, AUTOFOCUS_ROOT=str(tmp_path / "root")))
    assert fk.log(box) == []


# --- the verdict (verify-device (bh) and the deploy's read-back) -----------------------------------

def _block(**kw):
    v = {"SHA": _sha(BIN), "UNITSHA": _sha(UNIT), "ENABLED": "enabled", "ACTIVE": "active",
         "STATUS": json.dumps({"version": "9.9.9", "state": "off"}), "STATE": "ext4 private/autofocus", "RELAY": "none", **kw}
    return "".join("%s %s\n" % i for i in v.items())


@pytest.mark.parametrize("change,want", [
    ({}, "ok 9.9.9 off"),
    ({"STATUS": '{"version": "9.9.9", "state": "on"}'}, "ok 9.9.9 on"),
    ({"SHA": "none"}, "fail /usr/local/bin/autofocus is not the pinned v9.9.9"),
    ({"UNITSHA": "0" * 64}, "fail /etc/systemd/system/autofocus.service is not the pinned"),
    ({"STATE": "tmpfs private/autofocus"}, "fail /var/lib/private is not on the persistent partition"),
    ({"ENABLED": "disabled"}, "fail autofocus.service is-enabled='disabled'"),
    ({"ACTIVE": "failed"}, "fail autofocus.service is-enabled='enabled' is-active='failed'"),
    ({"STATUS": '{"version": "0.4.1", "state": "off"}'}, "fail :8797/api/status names version '0.4.1'"),
    ({"STATUS": ""}, "fail :8797/api/status names version '<no answer>'"),
])
def test_the_verdict(tmp_path, change, want):
    r = _lib('autofocus_verdict "$1" "$2" cam5', _block(**change), REPO, env=_release(tmp_path))
    assert r.returncode == 0 and r.stdout.startswith(want), r.stdout + r.stderr


# --- the CLI and the call sites --------------------------------------------------------------------

def test_the_plan_touches_nothing_and_an_unlisted_camera_is_refused(tmp_path):
    env = {**os.environ, **_release(tmp_path), "TMPDIR": str(tmp_path), "PATH": os.environ["PATH"]}
    r = subprocess.run(["bash", str(CLI), "--plan", "--box", "cam5", "--ip", "192.0.2.5"], capture_output=True,
                       text=True, env=env, timeout=60)
    assert r.returncode == 0 and "nothing was touched" in r.stdout and "v9.9.9" in r.stdout, r.stdout + r.stderr
    r = subprocess.run(["bash", str(CLI), "--apply", "--box", "cam3", "--ip", "192.0.2.5"], capture_output=True,
                       text=True, env=env, timeout=60)
    assert r.returncode == 2 and "cam3 is not in AUTOFOCUS_CAMERAS" in r.stderr


def test_the_deploy_takes_the_rig_guard_before_it_dials_the_camera():
    text = CLI.read_text()
    assert text.index("cambox_live_guard_take camera-box-autofocus-deploy") < text.index("cambox_live_stage_make ")


@pytest.mark.parametrize("args,answer,rc", [
    ("autofocus", "/tmp/autofocus.aB3dE6", 0),
    ("autofocus /dev/shm", "/dev/shm/autofocus.aB3dE6", 0),
    ("autofocus /dev/shm", "/tmp/autofocus.aB3dE6", 1),     # not the place that was asked for
    ("autofocus /", "/autofocus.aB3dE6", 1),                # no other place is taken
])
def test_the_stage_is_made_where_there_is_room_1717(args, answer, rc):
    # the program is 68 MB, /tmp of a camera 100 MB with other files in it (cam5, 28.12.2026)
    r = subprocess.run(["bash", "-c", 'set -uo pipefail\n. "$1"\nCAMERA=cam5 DIAL=x\n'
                        'cambox_live_ssh() { echo "ASKED $1" >&2; echo "$2_ANSWER"; }\n'.replace("$2_ANSWER", answer)
                        + f'cambox_live_stage_make {args} || exit 1\necho "STAGE $REMOTE_STAGE"', "_",
                        str(REPO / "scripts/lib/cambox-live-target.sh")], capture_output=True, text=True, timeout=30)
    assert r.returncode == rc, r.stdout + r.stderr
    if rc == 0:
        assert f"STAGE {answer}" in r.stdout and answer.rsplit(".", 1)[0] + ".XXXXXX" in r.stderr
    assert "cambox_live_stage_make cambox-autofocus-stage /dev/shm " in CLI.read_text()


def test_setup_and_verify_use_the_one_lib():
    setup, verify = (REPO / "scripts/setup-device.sh").read_text(), (REPO / "scripts/verify-device.sh").read_text()
    assert 'autofocus_setup "$HERE/.." "$CAMERA_NAME" || fail' in setup
    assert setup.index("\nautofocus_setup ") < setup.index("# STEP 18: Configure read-only root")
    assert 'autofocus_verdict "$AF_BLOCK" "$HERE/.."' in verify
