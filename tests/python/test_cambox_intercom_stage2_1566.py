"""issue 1566 stage 2: the pinned intercom-cambox package staged here, the service graded by verify-device
(bc), the setup-device provision of a `service` camera, the E2E burn unit's intercom value and the narrow
live deploy (scripts/cambox-intercom-deploy.sh). No box, no network: the release is a file:// fake whose
program is a tiny shell script answering --version and --check-config --config like the real one."""
import hashlib
import http.server
import io
import json
import pathlib
import re
import shutil
import subprocess
import sys
import tarfile
import threading

import pytest
# issue 1569: these tests fix the `separate` cameras (cam7 = a Poprad camera at 10.76.9.67)
pytestmark = pytest.mark.separate_layout

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from cambox_intercom_fakes_1566 import Box  # noqa: E402

REPO = pathlib.Path(__file__).resolve().parents[2]
SWITCH = REPO / "scripts" / "lib" / "cambox-intercom-switch.sh"
BURN = REPO / "scripts" / "lib" / "cambox-intercom-burn.sh"
E2E = REPO / "scripts" / "recording-e2e.sh"
ASSET = "intercom-cambox-linux-amd64.tar.gz"
UNIT = ("[Service]\nExecStart=/usr/local/bin/intercom-cambox --config /etc/intercom-cambox/config.toml\n"
        "Nice=10\nLimitRTPRIO=0\nDynamicUser=yes\n")
VERSION = "intercom-cambox 1.2.3 (abc123)"
CONFIG_CAM7 = ("# issue 1566: written by camera-box (scripts/lib/cambox-intercom.sh); intercom-cambox belongs to the intercom project.\n"
               'stream_name = "cam7"\nhub = "strih.lan"\nstatus_bind = "10.77.9.67:8793"\ncard = "HID"\n'
               'state_file = "/var/lib/intercom-cambox/state.json"\nbutton = true\n')


def program(version=VERSION, check_rc=0):
    return (f'#!/bin/sh\ncase "$1" in\n  --version) echo "{version}"; exit 0 ;;\n'
            '  --check-config) [ "$2" = --config ] && [ -f "$3" ] || exit 2\n'
            '    grep -q "^stream_name = " "$3" || { echo "no stream_name"; exit 1; }\n'
            f'    [ {check_rc} = 0 ] || echo "config refused here"\n    exit {check_rc} ;;\nesac\nexit 2\n')


def package(members):
    """A tar.gz of (name, bytes) regular files, (name, ("sym", target)) symlinks, (name, None) dirs."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as t:
        for name, data in members:
            ti = tarfile.TarInfo(name)
            if data is None:
                ti.type, ti.mode = tarfile.DIRTYPE, 0o755
                t.addfile(ti)
            elif isinstance(data, tuple):
                ti.type, ti.linkname = tarfile.SYMTYPE, data[1]
                t.addfile(ti)
            else:
                ti.size, ti.mode = len(data), 0o755
                t.addfile(ti, io.BytesIO(data))
    return buf.getvalue()


def good(version=VERSION, check_rc=0, prefix=""):
    return [(prefix + "intercom-cambox", program(version, check_rc).encode()), (prefix + "intercom-cambox.service", UNIT.encode())]


def sha(data):
    return hashlib.sha256(data).hexdigest()


class Release:
    """A camera-box tree pinned to a fake v1.2.3 served from file://."""

    def __init__(self, tmp, data=None, root=None):
        self.tmp = tmp
        self.root = root or tmp / "tree"
        (self.root / "scripts").mkdir(parents=True, exist_ok=True)
        self.url, self.cache = tmp / "url", tmp / "cache"
        self.put(package(good()) if data is None else data)

    def put(self, data):
        d = self.url / "v1.2.3"
        d.mkdir(parents=True, exist_ok=True)
        (d / ASSET).write_bytes(data)
        (d / f"{ASSET}.sha256").write_text(f"{sha(data)}  {ASSET}\n")
        (self.root / "scripts" / "cambox-intercom-release.pin").write_text(
            f"INTERCOM_CAMBOX_RELEASE_TAG=v1.2.3\nINTERCOM_CAMBOX_RELEASE_SHA256={sha(data)}\n")

    def env(self, **more):
        return {"PATH": "/usr/bin:/bin", "HOME": str(self.tmp), "TMPDIR": str(self.tmp),
                "CAMBOX_INTERCOM_RELEASE_URL": f"file://{self.url}", "CAMBOX_INTERCOM_CACHE": str(self.cache), **more}

    def bash(self, body, *args, env=None):
        r = subprocess.run(["/bin/bash", "-c", f'set -euo pipefail\n. "{SWITCH}"\n{body}', "h", *args],
                           env=env or self.env(), capture_output=True, text=True, timeout=60)
        assert "unbound variable" not in r.stderr and "command not found" not in r.stderr, r.stderr
        return r

    def stage(self, camera="cam7"):
        d = self.tmp / f"stage-{camera}"
        d.mkdir(exist_ok=True)
        return d, self.bash('cambox_intercom_stage "$1" "$2" "$3"', str(self.root), camera, str(d))


def _facts(text):
    return dict(ln.split("=", 1) for ln in text.splitlines())


# --- staging the pinned package ------------------------------------------------------------------------------

@pytest.mark.parametrize("prefix", ["", "./"])
def test_stage_puts_the_three_files_and_prints_their_facts(tmp_path, prefix):
    rel = Release(tmp_path, package(good(prefix=prefix)))
    d, r = rel.stage()
    assert r.returncode == 0, r.stderr
    f = _facts(r.stdout)
    assert list(f) == ["bin", "unit", "conf", "version"] and f["version"] == VERSION
    for key, name in (("bin", "intercom-cambox"), ("unit", "intercom-cambox.service"), ("conf", "config.toml")):
        assert f[key] == sha((d / name).read_bytes()), key
    assert sorted(p.name for p in d.iterdir()) == ["config.toml", "intercom-cambox", "intercom-cambox.service"]
    assert (d / "intercom-cambox").stat().st_mode & 0o777 == 0o755
    assert (d / "intercom-cambox.service").stat().st_mode & 0o777 == 0o644
    assert (d / "config.toml").read_text() == CONFIG_CAM7 and (d / "intercom-cambox.service").read_text() == UNIT


def test_the_root_entry_of_a_dot_package_is_no_member(tmp_path):
    d, r = Release(tmp_path, package([("./", None), *good(prefix="./")])).stage()
    assert r.returncode == 0 and _facts(r.stdout)["version"] == VERSION, r.stderr
    d, r = Release(tmp_path / "x" if (tmp_path / "x").mkdir() is None else None,
                   package([("./", None), ("./sub", None), *good(prefix="./")])).stage()
    assert r.returncode == 1 and "'sub/' is no regular file" in r.stderr, r.stderr


def test_the_config_names_the_camera_the_hub_and_the_lan_status_page(tmp_path):
    rel = Release(tmp_path)
    for n in range(1, 8):
        out = rel.bash('cambox_intercom_config_content "$1"', f"cam{n}").stdout
        assert out == CONFIG_CAM7.replace('"cam7"', f'"cam{n}"').replace("9.67:", f"9.6{n}:").rstrip("\n"), out


def test_a_camera_without_an_address_gets_no_config(tmp_path):
    r = Release(tmp_path).bash('cambox_intercom_config_content "$1"', "cam99")
    assert r.returncode != 0 and "status_bind" not in r.stdout


def test_the_on_box_read_asks_the_address_the_config_names():
    """issue 1566: the page is on the box's LAN address, so a loopback read would see nothing."""
    lib = (REPO / "scripts" / "lib" / "cambox-intercom.sh").read_text()
    read = lib[lib.index('_ic_st="$('):lib.index('echo "IC_STATUS=')]
    assert "127.0.0.1" not in read and "_ic_bind" in read


@pytest.mark.parametrize("members, why", [
    ([*good(), ("sub/x", b"x")], "'sub/x' is not a flat file name"),
    ([("..", None), *good()], "is no regular file"),
    ([*good(), ("link", ("sym", "/etc/shadow"))], "'link' is no regular file"),
    ([good()[0]], "it must hold intercom-cambox and intercom-cambox.service once each (it holds 1 and 0)"),
    ([*good(), good()[0]], "(it holds 2 and 1)"),
    ([("intercom-cambox", ("sym", "/bin/sh")), good()[1]], "'intercom-cambox' is no regular file"),
])
def test_a_package_that_is_not_exactly_the_two_flat_files_is_refused(tmp_path, members, why):
    d, r = Release(tmp_path, package(members)).stage()
    assert r.returncode == 1 and r.stdout == "" and why in r.stderr, r.stderr
    assert list(d.iterdir()) == []


@pytest.mark.parametrize("version, check_rc, why", [
    ("intercom-cambox 1.2.4 (abc123)", 0, "the unpacked program says 'intercom-cambox 1.2.4 (abc123)', the pin is v1.2.3"),
    ("", 0, "the unpacked program says '', the pin is v1.2.3"),
    (VERSION, 1, "the program refuses the config of cam7 (rc 1): config refused here"),
])
def test_a_program_that_is_not_the_pinned_one_or_refuses_its_config_is_refused(tmp_path, version, check_rc, why):
    d, r = Release(tmp_path, package(good(version, check_rc))).stage()
    assert r.returncode == 1 and r.stdout == "" and why in r.stderr, r.stderr
    assert list(d.iterdir()) == [], "the stage directory is emptied again"


def test_stage_needs_an_empty_absolute_directory_and_the_pinned_bytes(tmp_path):
    rel = Release(tmp_path)
    r = rel.bash('cambox_intercom_stage "$1" cam7 relative', str(rel.root))
    assert r.returncode == 1 and "must be absolute" in r.stderr
    full = tmp_path / "full"
    full.mkdir()
    (full / "x").write_text("x")
    r = rel.bash('cambox_intercom_stage "$1" cam7 "$2"', str(rel.root), str(full))
    assert r.returncode == 1 and "is no empty directory" in r.stderr
    (rel.url / "v1.2.3" / ASSET).write_bytes(package(good("intercom-cambox 9.9.9 (x)")))  # swapped after pinning
    d, r = rel.stage()
    assert r.returncode == 1 and "has sha256" in r.stderr and list(d.iterdir()) == []


def test_expect_prints_the_staged_facts_and_leaves_nothing(tmp_path):
    rel = Release(tmp_path)
    _, staged = rel.stage()
    r = rel.bash('cambox_intercom_expect "$1" cam7', str(rel.root))
    assert r.returncode == 0 and r.stdout == staged.stdout, r.stderr
    assert list(tmp_path.glob("intercom-cambox-expect.*")) == []
    (rel.root / "scripts" / "cambox-intercom-release.pin").unlink()
    r = rel.bash('cambox_intercom_expect "$1" cam7', str(rel.root))
    assert r.returncode == 1 and r.stdout == "" and list(tmp_path.glob("intercom-cambox-expect.*")) == []


# --- verify-device (bc): the service graded against the pinned facts -------------------------------------

EXPECT = {"bin": "a" * 64, "unit": "b" * 64, "conf": "c" * 64, "version": "intercom-cambox 1.9.43 (bd48790)"}
EXPECT_TEXT = "".join(f"{k}={v}\n" for k, v in EXPECT.items())


def _verdict(block, mode="service", cam="cam7", expect=EXPECT_TEXT):
    r = subprocess.run(["/bin/bash", "-c", f'set -euo pipefail\n. "{SWITCH}"\ncambox_intercom_verdict "$@"', "h",
                        block, mode, cam, expect], env={"PATH": "/usr/bin:/bin"}, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0 and "unbound variable" not in r.stderr, r.stderr
    return r.stdout.strip()


def _set(block, **kv):
    for k, v in kv.items():
        block, n = re.subn(rf"(?m)^IC_{k}=.*$", lambda _m: f"IC_{k}={v}", block)
        assert n == 1, k
    return block


@pytest.fixture(scope="module")
def service_block(tmp_path_factory):
    """A real gather of the fake service box, its service facts set to the pinned ones."""
    box = Box(tmp_path_factory.mktemp("svc"), "service")
    r = box.run(box.lib("cambox_intercom_gather_remote_snippet"))
    assert r.returncode == 0, r.stderr
    cond = box.lib('cambox_intercom_text_sha "$(cambox_intercom_condition_content)"').strip()
    assert "\nIC_SVC_SCHED=policy=0 rtprio=0\n" in r.stdout, "the real gather reads the fake's stat fields 40/41"
    return _set(r.stdout, BIN=EXPECT["bin"], UNITF=EXPECT["unit"], CONF=EXPECT["conf"], COND=cond,
                VERSION=EXPECT["version"], CHECK="0",
                PROPS="CPUSchedulingPolicy=0 DynamicUser=yes LimitRTPRIO=0 Nice=10 ",
                SVC_CPUS="0-1", PID1_CPUS="0-1", STATE="ext4 private/intercom-cambox",
                STATUS="schema=1 healthy=true stream=cam7 version=1.9.43 state=on reasons=-")


OFF = "schema=1 healthy=true stream=cam7 version=1.9.43 state=off reasons=-"
NOBODY = {"CARD": "free", "CARD_PIDS": "", "CARD_OPEN": "", "PORT": "free", "PORT_PIDS": ""}


def test_a_service_switched_off_fits_only_when_it_says_so_and_holds_nothing(service_block):
    """issue 1602: dcontroller switched this camera's intercom off; that is no fault."""
    assert _verdict(_set(service_block, STATUS=OFF, **NOBODY)) == "ok-off"
    on = _verdict(_set(service_block, **NOBODY))
    assert "must be the only owner of the card" in on and "must be the only owner of UDP 6980" in on
    assert "healthy=false" in _verdict(_set(service_block, STATUS=OFF.replace("=true", "=false"), **NOBODY))


@pytest.mark.parametrize("state,want", [("off", "ok-off"), ("on", "ok")])
def test_the_verdict_reads_the_state_the_gather_really_prints(tmp_path, service_block, state, want):
    """The gather's own IC_STATUS and IC_STATE lines, unmodified, off a real HTTP answer."""
    page = json.dumps({"schema_version": 1, "healthy": True, "stream_name": "cam7", "version": "1.9.43",
                       "state": state, "reasons": []}).encode()

    class Page(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(page)

        def log_message(self, *a):
            pass

    srv = http.server.HTTPServer(("127.0.0.1", 0), Page)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        box = Box(tmp_path, "service")
        box.put("etc/intercom-cambox/config.toml", 'status_bind = "127.0.0.1:%d"\n' % srv.server_port)
        box.tool("findmnt", "import sys\nprint('ext4' if 'FSTYPE' in sys.argv else 'ro,relatime')\n")
        link = box.fs / "var/lib/intercom-cambox"
        link.parent.mkdir(parents=True, exist_ok=True)
        link.symlink_to("private/intercom-cambox")
        if not (box.stub / "python3").exists():
            (box.stub / "python3").symlink_to(sys.executable)
        r = box.run(box.lib("cambox_intercom_gather_remote_snippet"))
    finally:
        srv.shutdown()
        srv.server_close()
    read = dict(ln.split("=", 1) for ln in r.stdout.splitlines() if ln.startswith(("IC_STATUS=", "IC_STATE=")))
    block = _set(service_block, STATUS=read["IC_STATUS"], STATE=read["IC_STATE"], **(NOBODY if state == "off" else {}))
    assert _verdict(block) == want, (read, r.stderr)


def test_verify_device_names_a_switched_off_intercom():
    text = (REPO / "scripts" / "verify-device.sh").read_text()
    assert '"ok-off "*)' in text and "switched off" in text[text.index('"ok-off "*)'):][:300]


def test_a_service_on_its_pinned_facts_passes(service_block):
    assert _verdict(service_block) == "ok"
    assert _verdict(_set(service_block, STATUS="schema=1 healthy=true stream=cam7 version=v1.9.43 reasons=-")) == "ok"


@pytest.mark.parametrize("change, why", [
    ({"BIN": "d" * 64}, "/usr/local/bin/intercom-cambox is " + "d" * 64),
    ({"UNITF": "__ABSENT__"}, "/etc/systemd/system/intercom-cambox.service is __ABSENT__"),
    ({"CONF": "e" * 64}, "/etc/intercom-cambox/config.toml is " + "e" * 64),
    ({"COND": "f" * 64}, "the service could start during TEST"),
    ({"VERSION": "intercom-cambox 1.9.42 (x)"}, "the installed program says 'intercom-cambox 1.9.42 (x)'"),
    ({"CHECK": "1"}, "refuses the config (rc 1)"),
    ({"PROPS": "CPUSchedulingPolicy=0 DynamicUser=yes LimitRTPRIO=0 Nice=0 "}, "has Nice=0, it must be 10"),
    ({"PROPS": "CPUSchedulingPolicy=0 DynamicUser=yes LimitRTPRIO=99 Nice=10 "}, "has LimitRTPRIO=99, it must be 0"),
    ({"PROPS": "CPUSchedulingPolicy=1 DynamicUser=yes LimitRTPRIO=0 Nice=10 "}, "has CPUSchedulingPolicy=1"),
    ({"PROPS": "CPUSchedulingPolicy=0 DynamicUser=no LimitRTPRIO=0 Nice=10 "}, "has DynamicUser=no"),
    ({"PROPS": "Nice=10 "}, "has LimitRTPRIO=<none>"),
    ({"SVC_CPUS": "0-3"}, "runs on cpus '0-3', the housekeeping cpus (PID 1) are '0-1'"),
    ({"SVC_CPUS": ""}, "runs on cpus ''"),
    ({"SVC_SCHED": "policy=1 rtprio=50"}, "the running intercom-cambox.service reads 'policy=1 rtprio=50'"),
    ({"SVC_SCHED": "policy=0 rtprio=1"}, "it must be policy=0 rtprio=0"),
    ({"SVC_SCHED": ""}, "the running intercom-cambox.service reads ''"),
    ({"STATUS": "schema=1 healthy=false stream=cam7 version=1.9.43 reasons=no_hub"}, "healthy=false"),
    ({"STATUS": "schema=1 healthy=true stream=cam2 version=1.9.43 reasons=-"}, "it must be schema 1, healthy, stream cam7"),
    ({"STATUS": "schema=1 healthy=true stream=cam7 version=1.9.42 reasons=-"}, "version 1.9.43"),
    ({"STATUS": "__NONE__ ConnectionRefusedError"}, "reads __NONE__ ConnectionRefusedError"),
    ({"STATUS": "__UNREAD__"}, "IC_STATUS could not be read"),
    ({"VERSION": "__UNREAD__"}, "IC_VERSION could not be read"),
    ({"STATE": "tmpfs private/intercom-cambox"}, "forgets an off at a reboot"),
    ({"STATE": "ext4 none"}, "cannot set up its StateDirectory"),
    ({"STATUS": OFF}, "switched off, but the card is held"),
])
def test_each_service_facet_fails_on_its_own(service_block, change, why):
    out = _verdict(_set(service_block, **change))
    assert out.startswith("FAIL") and why in out, out
    assert all(ln.startswith("FAIL: ") for ln in out.splitlines()), out


def test_the_gather_reads_a_real_time_service_process(tmp_path):
    box = Box(tmp_path, "service")
    r = box.run(box.lib("cambox_intercom_gather_remote_snippet"), knobs=("svc-rt",))
    assert r.returncode == 0 and "\nIC_SVC_SCHED=policy=1 rtprio=50\n" in r.stdout, r.stdout


def test_the_service_facts_are_never_graded_in_another_mode(tmp_path):
    box = Box(tmp_path)
    r = box.run(box.lib("cambox_intercom_gather_remote_snippet"))
    assert _verdict(r.stdout, "in-program", expect="") == "ok", "an in-program box has no package to grade"


def test_a_service_without_its_pinned_facts_cannot_pass(service_block):
    for drop in EXPECT:
        text = "".join(f"{k}={v}\n" for k, v in EXPECT.items() if k != drop)
        assert _verdict(service_block, expect=text) == (
            f"FAIL: the pinned intercom-cambox package could not be read, so the service cannot be graded ({drop})")


# --- setup-device: the provision of a service camera ------------------------------------------------------

def test_provision_stages_the_pinned_package_and_installs_it_enable_only(tmp_path):
    box = Box(tmp_path)
    (box.state / "root").write_text("rw\n")  # setup's own window
    rel = Release(tmp_path)
    owners = box.owners()
    env = {**box.env(), **rel.env(), "PATH": f"{box.stub}:/usr/bin:/bin", "CAMBOX_INTERCOM_FS": str(box.fs)}
    r = rel.bash('cambox_intercom_mode() { echo service; }\ncambox_intercom_provision cam7 "$1"', str(rel.root), env=env)
    assert r.returncode == 0 and "OK intercom mode service (provision)" in r.stdout, r.stderr
    files = box.files()
    assert files["usr/local/bin/intercom-cambox"] == program()
    assert files["etc/systemd/system/intercom-cambox.service"] == UNIT
    assert files["etc/intercom-cambox/config.toml"] == CONFIG_CAM7
    assert "etc/systemd/system/camera-box.service.d/intercom-mode.conf" in files
    assert [c for c in box.calls() if "enable" not in c] == [] and box.owners() == owners, "nothing started"
    assert list(tmp_path.glob("intercom-cambox-stage.*")) == [], "the stage directory is removed"
    r = rel.bash('cambox_intercom_mode() { echo service; }\ncambox_intercom_provision cam7', env=env)
    assert r.returncode == 1 and "needs the camera-box tree" in r.stderr


def test_provision_refuses_a_package_it_cannot_stage_and_writes_nothing(tmp_path):
    box = Box(tmp_path)
    (box.state / "root").write_text("rw\n")
    rel = Release(tmp_path, package(good(check_rc=1)))
    before = box.files()
    env = {**box.env(), **rel.env(), "PATH": f"{box.stub}:/usr/bin:/bin", "CAMBOX_INTERCOM_FS": str(box.fs)}
    r = rel.bash('cambox_intercom_mode() { echo service; }\ncambox_intercom_provision cam7 "$1"', str(rel.root), env=env)
    assert r.returncode == 1 and "refuses the config" in r.stderr and box.files() == before
    assert box.calls() == [] and list(tmp_path.glob("intercom-cambox-stage.*")) == []


# --- the E2E burn unit takes production's intercom value ---------------------------------------------------

def _burn(environment, rc=0, load="loaded"):
    stub = (f'systemctl() {{ case "$*" in *LoadState*) printf "%s\\n" "$FAKE_LOAD" ;; *) printf "%s\\n" "$FAKE_ENV" ;; esac;'
            f' return {rc}; }}\nhostname() {{ echo cam7; }}\n')
    body = (f'. "{BURN}"\n{stub}CAMBOX_INTERCOM_BURN_SETENV=unset\n'
            # the caller embeds it mid-string through $(...): the next statement must stay its own
            'eval "$(cambox_intercom_burn_setenv_resolve_cmd) echo NEXT"\nprintf "SETENV=[%s]\\n" "$CAMBOX_INTERCOM_BURN_SETENV"\n')
    return subprocess.run(["/bin/bash", "-c", "set -euo pipefail\n" + body], env={"PATH": "/usr/bin:/bin", "FAKE_ENV": environment, "FAKE_LOAD": load},
                          capture_output=True, text=True, timeout=30)


@pytest.mark.parametrize("environment, rc, load, setenv, warn", [
    ("CAMERA_BOX_GENLOCK_FPS=60", 0, "loaded", "", False),
    ("CAMERA_BOX_GENLOCK_FPS=60 CAMERA_BOX_INTERCOM=off", 0, "loaded", "--setenv=CAMERA_BOX_INTERCOM=off", False),
    ('"CAMERA_BOX_INTERCOM=off" CAMERA_BOX_X=1', 0, "loaded", "--setenv=CAMERA_BOX_INTERCOM=off", False),
    ("CAMERA_BOX_INTERCOM=on", 0, "loaded", "--setenv=CAMERA_BOX_INTERCOM=off", True),
    ("CAMERA_BOX_INTERCOM_TARGET=hub.example", 0, "loaded", "", False),
    ("", 0, "loaded", "", False),  # a loaded unit with no Environment: camera-box's default, in-program
    ("", 0, "not-found", "--setenv=CAMERA_BOX_INTERCOM=off", True),
    ("", 0, "", "--setenv=CAMERA_BOX_INTERCOM=off", True),
    ("CAMERA_BOX_INTERCOM=off", 1, "loaded", "--setenv=CAMERA_BOX_INTERCOM=off", True),
])
def test_the_burn_unit_runs_without_the_intercom_whenever_production_does(environment, rc, load, setenv, warn):
    r = _burn(environment, rc, load)
    assert r.returncode == 0, r.stderr
    assert f"SETENV=[{setenv}]" in r.stdout and "NEXT" in r.stdout.splitlines(), r.stdout
    assert ("WARNING: [intercom-burn]" in r.stderr) is warn, r.stderr


LOOPBACK = REPO / "scripts" / "loopback-e2e.sh"


@pytest.mark.parametrize("environment, intercom", [("CAMERA_BOX_INTERCOM=off", "off"), ("CAMERA_BOX_X=1", "")])
def test_the_loopback_manual_camera_box_takes_the_intercom_value_through_its_remote_env(tmp_path, environment, intercom):
    stub = tmp_path / "systemctl"
    stub.write_text('#!/bin/sh\nprintf "%s\\n" "$FAKE_ENV"\n')
    stub.chmod(0o755)
    # the remote side, as loopback-e2e.sh's heredoc runs it: the eval, then the export before the start
    remote = ('CAMBOX_INTERCOM_BURN_SETENV=""; eval "${CAMBOX_INTERCOM_RESOLVE:-}"; '
              'if [ -n "$CAMBOX_INTERCOM_BURN_SETENV" ]; then export CAMERA_BOX_INTERCOM=off; fi; '
              'printf "VALUE=[%s]\\n" "${CAMERA_BOX_INTERCOM-}"')
    harness = ('set -uo pipefail\n. "$1"\nprefix="$(build_remote_env)"\n'
               'eval "$prefix bash -c \\"\\$2\\" remote \\"\\$2\\""\n')
    r = subprocess.run(["/bin/bash", "-c", harness, "h", str(LOOPBACK), remote],
                       env={"PATH": f"{tmp_path}:/usr/bin:/bin", "FAKE_ENV": environment, "HOME": str(tmp_path)},
                       capture_output=True, text=True, timeout=60)
    assert f"VALUE=[{intercom}]" in r.stdout, (r.stdout, r.stderr)
    s = LOOPBACK.read_text()
    for line in ('eval "${CAMBOX_INTERCOM_RESOLVE:-}"', 'then export CAMERA_BOX_INTERCOM=off; fi'):
        assert s.count(line) == 1 and line in s.split("<<'REMOTE'", 1)[1], line
    assert (s.index('eval "${CAMBOX_INTERCOM_RESOLVE:-}"') < s.index('echo ">> stop camera-box (release')
            < s.index("then export CAMERA_BOX_INTERCOM=off; fi") < s.index("nohup /usr/local/bin/camera-box"))


def test_both_burn_launches_carry_the_intercom_value():
    s = E2E.read_text()
    assert s.count('. "$HERE/lib/cambox-intercom-burn.sh"') == 1
    assert s.count("$(cambox_intercom_burn_setenv_resolve_cmd)") == 2
    assert s.count("\\$CAMBOX_INTERCOM_BURN_SETENV") == 2
    for jxs in [m.start() for m in re.finditer(re.escape("\\$CAMBOX_JXS_BURN_SETENV \\"), s)]:
        assert s[jxs:jxs + 120].split("\n")[1].strip() == "\\$CAMBOX_INTERCOM_BURN_SETENV \\"
    for resolve in [m.start() for m in re.finditer(re.escape("$(cambox_jxs_burn_setenv_resolve_cmd) \\"), s)]:
        assert s[resolve:resolve + 140].split("\n")[1].strip() == "$(cambox_intercom_burn_setenv_resolve_cmd) \\"


# --- the narrow live deploy --------------------------------------------------------------------------------

_SSHPASS = r'''
import os, sys
st = os.environ["FAKE_DIR"]
args = sys.argv[1:]
with open(st + "/calls", "a") as f:
    f.write(" ".join(args) + "\n")
last = args[-1] if args else ""
if "scp" in args:
    sys.exit(0)
if last == "mktemp -d /tmp/intercom-cambox-stage.XXXXXX":
    print(os.environ.get("FAKE_STAGE", "/tmp/intercom-cambox-stage.Ab12Cd"))
    sys.exit(0)
if args[-2:] == ["bash", "-s"]:
    open(st + "/session", "w").write("leader" if os.getsid(0) == os.getpid() else "inherited")
    if os.environ.get("FAKE_SIGNAL_DEPLOY"):
        import signal
        pid = os.getppid()
        while pid > 1:  # the deploy script's own bash, found by its command line
            cmd = open(f"/proc/{pid}/cmdline", "rb").read().split(b"\0")
            if any(c.endswith(b"cambox-intercom-deploy.sh") for c in cmd):
                os.kill(pid, getattr(signal, os.environ["FAKE_SIGNAL_DEPLOY"]))
                break
            pid = int(open(f"/proc/{pid}/stat").read().rsplit(") ", 1)[1].split()[1])
        else:
            sys.exit(98)
    open(st + "/program", "w").write(sys.stdin.read())
    sys.exit(int(os.environ.get("FAKE_RC", "0")))
if "pgrep" in last:  # the lost program: unreachable once, still running once, then ended
    n = len([c for c in open(st + "/calls") if "pgrep" in c])
    sys.exit({1: 255, 2: 0}.get(n, 1))
sys.exit(0)
'''


class Deploy:
    """A copy of scripts/ with a fake pin, cam7 declared MODE, and a fake sshpass."""

    def __init__(self, tmp, mode="service", data=None):
        self.tmp, self.root = tmp, tmp / "tree"
        shutil.copytree(REPO / "scripts", self.root / "scripts", ignore=shutil.ignore_patterns("__pycache__"))
        for pin in (self.root / "scripts").glob("cambox-intercom*.pin"):
            pin.unlink()
        self.rel = Release(tmp, data, root=self.root)
        cs = self.root / "scripts" / "camera-set.sh"
        text = cs.read_text()
        text, n = re.subn(r"(?m)^cam7 (in-program|service|off)$", f"cam7 {mode}", text)  # whatever the repo declares
        assert n == 1
        cs.write_text(text)
        self.bin = tmp / "bin"
        self.bin.mkdir()
        (self.bin / "sshpass").write_text(f"#!{sys.executable}\n{_SSHPASS}")
        (self.bin / "sshpass").chmod(0o755)
        self.lease = tmp / "lease"

    def run(self, *args, **env):
        e = {**self.rel.env(), "PATH": f"{self.bin}:/usr/bin:/bin", "FAKE_DIR": str(self.tmp),
             "RIG_LEASE_DIR": str(self.lease), "CAMERA_BOX_RIG_HEARTBEAT": str(self.tmp / "heartbeat"),
             "CAMBOX_LIVE_LOST_POLL_S": "0", **env}
        return subprocess.run([str(self.root / "scripts" / "cambox-intercom-deploy.sh"), *args], env=e,
                              capture_output=True, text=True, timeout=120)

    def calls(self):
        p = self.tmp / "calls"
        return p.read_text().splitlines() if p.exists() else []


def test_deploy_plan_stages_and_shows_everything_but_dials_nothing(tmp_path):
    d = Deploy(tmp_path)
    r = d.run("--plan", "--box", "CAM7")
    assert r.returncode == 0, r.stderr
    assert "the declared intercom mode is service; nothing was touched" in r.stdout
    assert f"version={VERSION}" in r.stdout and '  stream_name = "cam7"' in r.stdout
    assert d.calls() == [] and list(tmp_path.glob("intercom-cambox-deploy.*")) == []


def test_deploy_apply_copies_the_staged_files_and_runs_the_switch_program(tmp_path):
    d = Deploy(tmp_path)
    r = d.run("--apply", "--force-live", "--box", "cam7")
    assert r.returncode == 0 and "RESULT: cam7 runs the intercom mode service, read back" in r.stdout, r.stderr
    calls = d.calls()
    assert calls[0].endswith("root@10.76.9.67 mktemp -d /tmp/intercom-cambox-stage.XXXXXX")
    scp = next(c for c in calls if " scp " in f" {c} ")
    for name in ("intercom-cambox", "intercom-cambox.service", "config.toml"):
        assert f"/files/{name} " in scp + " ", scp
    assert scp.endswith("root@10.76.9.67:/tmp/intercom-cambox-stage.Ab12Cd/")
    assert calls[-1].endswith("root@10.76.9.67 rm -rf -- '/tmp/intercom-cambox-stage.Ab12Cd'"), "the stage is removed"
    prog = (tmp_path / "program").read_text()
    staged = sha(program().encode())
    assert staged in prog and "/tmp/intercom-cambox-stage.Ab12Cd" in prog
    assert subprocess.run(["bash", "-n"], input=prog, text=True).returncode == 0
    assert list(tmp_path.glob("intercom-cambox-deploy.*")) == [] and "WARNING: --force-live" in r.stderr
    assert (tmp_path / "session").read_text() == "leader", "the switch program's ssh runs in its own session"


@pytest.mark.parametrize("sig", ["SIGINT", "SIGTERM"])
def test_a_signal_during_the_switch_program_does_not_end_the_deploy_under_it(tmp_path, sig):
    d = Deploy(tmp_path)
    r = d.run("--apply", "--force-live", "--box", "cam7", FAKE_SIGNAL_DEPLOY=sig)
    assert r.returncode == 0 and "RESULT: cam7 runs the intercom mode service, read back" in r.stdout, (r.stdout, r.stderr)
    assert (tmp_path / "program").exists() and d.calls()[-1].endswith("rm -rf -- '/tmp/intercom-cambox-stage.Ab12Cd'")


@pytest.mark.parametrize("rc, want", [(1, 1), (3, 3), (4, 4), (255, 4)])
def test_deploy_passes_the_programs_outcome_on(tmp_path, rc, want):
    d = Deploy(tmp_path)
    r = d.run("--apply", "--force-live", "--box", "cam7", FAKE_RC=str(rc))
    assert r.returncode == want and "RESULT:" in r.stderr, (r.stdout, r.stderr)
    # 255 = the ssh was lost: the program may still run on the camera and read the stage
    assert d.calls()[-1].endswith("rm -rf -- '/tmp/intercom-cambox-stage.Ab12Cd'") == (rc != 255)


def test_a_lost_connection_keeps_the_rig_until_the_cameras_program_has_ended(tmp_path):
    d = Deploy(tmp_path)
    r = d.run("--apply", "--force-live", "--box", "cam7", FAKE_RC="255", CAMBOX_LIVE_LOST_POLL_S="0")
    assert len([c for c in d.calls() if "pgrep" in c]) == 3, d.calls()
    assert r.returncode == 4 and "its program has ended" in r.stderr, r.stderr
    (tmp_path / "calls").unlink()
    r = d.run("--apply", "--force-live", "--box", "cam7", FAKE_RC="255", CAMBOX_LIVE_LOST_WAIT_S="0")
    assert r.returncode == 4 and "may still run" in r.stderr and "its program has ended" not in r.stderr


def test_deploy_of_an_in_program_camera_sends_no_files(tmp_path):
    d = Deploy(tmp_path, mode="in-program")
    r = d.run("--apply", "--force-live", "--box", "cam7")
    assert r.returncode == 0, r.stderr
    assert [c for c in d.calls() if "mktemp" in c or " scp " in f" {c} "] == []
    assert "_cic_main" in (tmp_path / "program").read_text()


def test_deploy_refuses_before_dialing(tmp_path):
    d = Deploy(tmp_path, data=package(good("intercom-cambox 0.0.1 (x)")))
    r = d.run("--apply", "--force-live", "--box", "cam7")
    assert r.returncode == 2 and "could not be staged" in r.stderr and d.calls() == []
    d = Deploy(tmp_path / "b" if (tmp_path / "b").mkdir() is None else None)
    r = d.run("--apply", "--force-live", "--box", "cam7", FAKE_STAGE="/root/elsewhere")
    assert r.returncode == 1 and "for its stage directory" in r.stderr
    assert not any(" scp " in f" {c} " or "bash -s" in c for c in d.calls())
    for bad in (["--plan"], ["--box", "cam7"], ["--plan", "--apply", "--box", "cam7"], ["--plan", "--box", "cam9"],
                ["--plan", "--box", "cam7", "--ip", "strih.lan"]):
        assert d.run(*bad).returncode == 2, bad


def test_deploy_takes_the_rig_lease_and_refuses_a_held_one(tmp_path):
    d = Deploy(tmp_path)
    hold = subprocess.run(["/bin/bash", "-c", f'set -euo pipefail\n. "{d.root}/scripts/lib/rig-heartbeat.sh"\n'
                           'rig_lease_acquire restreamer run1 "" job "$(date -u -d "+900 seconds" +%Y-%m-%dT%H:%M:%SZ)" 5400'],
                          env={"PATH": "/usr/bin:/bin", "RIG_LEASE_DIR": str(d.lease), "HOME": str(tmp_path)},
                          capture_output=True, text=True, timeout=60)
    assert hold.returncode == 0, hold.stderr
    r = d.run("--apply", "--box", "cam7")
    assert r.returncode == 1 and "the rig lease is held" in r.stderr and "restreamer#run1" in r.stderr, r.stderr
    assert d.calls() == [], "nothing dialed while the rig is held"


def test_the_print_only_cli_sends_a_service_camera_to_the_deploy_path(tmp_path):
    d = Deploy(tmp_path)
    cli = str(d.root / "scripts" / "cambox-intercom.sh")
    env = {**d.rel.env(), "PATH": "/usr/bin:/bin"}
    r = subprocess.run([cli, "--program", "cam7"], env=env, capture_output=True, text=True, timeout=60)
    assert r.returncode == 2 and r.stdout == "" and "cambox-intercom-deploy.sh --plan --box cam7" in r.stderr
    r = subprocess.run([cli, "cam7"], env=env, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0 and "only by scripts/cambox-intercom-deploy.sh" in r.stdout, r.stderr
    # a camera declared in-program still gets the printed program (none is today: the copied tree declares one)
    camset = d.root / "scripts" / "camera-set.sh"
    text = camset.read_text()
    assert text.count("\ncam2 service\n") == 1
    camset.write_text(text.replace("\ncam2 service\n", "\ncam2 in-program\n"))
    r = subprocess.run([cli, "--program", "cam2"], env=env, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0 and "_cic_main" in r.stdout, r.stderr


def test_deploy_guard_resolves_the_venue_strih_and_stream_with_no_host_override(tmp_path):
    """Issue 1566 live 7.12.2026: without STRIH_HOST/STREAM_HOST the deploy refused every camera
    ("the strih/stream of cam7's venue cannot be resolved") because it never sourced obs-fleet.sh,
    which stray_session_hosts_for_camera needs. The rig-busy guard must dial the camera's own venue
    boxes from the declared fleet list."""
    d = Deploy(tmp_path)
    fake = tmp_path / "phase2"
    fake.mkdir()
    (fake / "obs_phase2.py").write_text(
        "import json, os, sys\n"
        "a = sys.argv[1:]\n"
        "open(os.environ['FAKE_DIR'] + '/busy-hosts', 'w').write(a[a.index('--strih-host') + 1] + ' ' + a[a.index('--stream-host') + 1])\n"
        "print(json.dumps({'busy': False, 'diagnostics': []}))\n")
    r = d.run("--apply", "--box", "cam7", CAMBOX_INTERCOM_OBS_PHASE2_DIR=str(fake))
    assert "cannot be resolved for the rig-busy guard" not in r.stderr, r.stderr
    assert r.returncode == 0, r.stderr
    assert (tmp_path / "busy-hosts").read_text() == "strih-pp.remote.lan stream-pp.remote.lan"
