"""Issue 1570: scripts/dante_device_rename.py, the live rename of ONE box's program Dante device, on fake boxes.

A fake box = a root dir (DANTE_RENAME_ROOT) holding the box files at their real paths (the home under the test
user's passwd home), plus stand-ins for `hostname`, `pgrep` and `systemctl` on PATH. The files are the shapes
read on strih-pp / stream-pp at 20:36-20:39 on 30.11.2026. The command lines come from the box facts
(dante_device_rename_cmd). Nothing here reaches a box.
"""
import importlib.util
import json
import os
import pwd
import shlex
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent.parent
PROG = REPO / "scripts" / "dante_device_rename.py"
LIB = REPO / "scripts" / "lib" / "dante-device-rename.sh"
ME = pwd.getpwuid(os.geteuid())
HEADER = ("# ~/.camera-box/dante-input.toml -- written by camera-box setup-strih step 13 (issue 1485); "
          "every run rewrites it")


def _toml(name, margin=True, extra=""):
    # issue 1553 (18.12.2026): stream-pp carries the +10 ms dsg resend reserve, strih-pp does not
    rb = "22.041666" if name.startswith("stream") else "12.041666"
    return (HEADER + "\n\n" + 'name = "%s"\n' % name + 'iface = "enp5s0f1.70"\nnetwork_rate = 96000\n'
            'rx = ["Program L", "Program R"]\narc_port = 4440\ncmc_port = 8800\nflows_port = 4455\n'
            "network_latency_ms = 1.0\nreceive_buffer_ms = %s\n" % rb + ("rx_stamp_margin_ms = 10.0\n" if margin else "")
            + extra + ("" if margin else "rx_work_margin_ms = 40.0\n") +   # issue 1708: the stream boxes
             '\n[[subscribe]]\nrx = 1\ntx_channel = "STREAM master L"\ntx_device = "dsg"\n\n'
            '[[subscribe]]\nrx = 2\ntx_channel = "STREAM master R"\ntx_device = "dsg"\n')


def _seed(name):
    return ('{\n  "mode": "update-only",\n  "camera_latency_ms": 3,\n  "program_audio_input": "ASIO zvuk",\n'
            '  "program_audio_dante": {"device": "%s"}\n}\n' % name)


def _args(box, part, action="plan"):
    r = subprocess.run(["bash", "-c", 'set -euo pipefail\n. "%s"\ndante_device_rename_cmd "$@"' % LIB, "h", box, part,
                        action], capture_output=True, text=True, cwd=str(REPO), timeout=60,
                       env={k: v for k, v in os.environ.items() if not k.startswith(("STRIH_", "DANTE_"))})
    assert r.returncode == 0, r.stderr
    argv = shlex.split(r.stdout)
    i = argv.index("--obs-user")
    argv[i + 1] = ME.pw_name         # the box's OBS user is the user who runs these tests
    j = 2 if argv[0] == "sudo" else 1
    return argv[j + 1:]


class Box:
    def __init__(self, tmp, box="strih-pp", old="strih-obs"):
        self.root, self.box, self.old = tmp / "root", box, old
        self.new = box + "-obs"
        self.home = self.root / ME.pw_dir.lstrip("/")
        self.bin = tmp / "bin"
        self.bin.mkdir()
        self.state = {"hostname": box, "pgrep": "1", "active": "inactive", "env": "STRIH_OBS_PROFILE=strih-pp "
                      "STRIH_OBS_COLLECTION=strih-pp STRIH_RIG_IP=10.0.0.2", "workdir": "!" + ME.pw_dir,
                      "envfiles": "", "user": "", "manager_home": ME.pw_dir, "load": "loaded"}
        cb = self.home / ".camera-box"
        cb.mkdir(parents=True)
        self.toml = cb / "dante-input.toml"
        self.toml.write_text(_toml(old, margin=box.startswith("strih")))
        self.toml.chmod(0o644)
        self.statef = cb / "dante-input.state.toml"
        for p, text in (("opt/obs-genlock/OBS_RELEASE.txt", "tag=v0.4.64\ncommit=0f908d9\nversion=0.4.64\n"),
                        ("usr/local/bin/strih-obs-start.sh", (REPO / "scripts" / "strih-obs-start.sh").read_text()),
                        ("opt/camera-box/strih-seed.json", _seed(old)),
                        ("etc/dstack/devices/%s.device" % old, ""),
                        ("etc/dstack/devices/strih-pp-intercom.device", ""),
                        ("usr/local/share/dtray/devices", "strih-pp-intercom\n%s" % old)):
            f = self.root / p
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(text)
        (self.root / "var" / "lib" / "camera-box").mkdir(parents=True)   # setup-strih makes it on every box
        (self.home / ".config" / "obs-studio" / "basic" / "scenes").mkdir(parents=True)
        (self.home / ".config" / "obs-studio" / "basic" / "scenes" / "strih-pp.json").write_text('{"sources": []}')
        self.log = tmp / "calls.log"
        self._stubs()

    def _stubs(self):
        sf = self.bin / "state.json"
        sf.write_text(json.dumps(self.state))
        py = sys.executable
        stub = ('#!%s\nimport json, sys\ns = json.load(open(%r))\na = sys.argv[1:]\nopen(%r, "a").write("%s " + " ".join(a) + "\\n")\n'
                % (py, str(sf), str(self.log), "%s"))
        (self.bin / "hostname").write_text(stub % "hostname" + 'print(s["hostname"])\n')
        (self.bin / "pgrep").write_text(stub % "pgrep" + 'rc = int(s["pgrep"])\nprint("4242") if rc == 0 else None\nsys.exit(rc)\n')
        (self.bin / "systemctl").write_text(stub % "systemctl" + '''
if "show-environment" in a:
    if s["manager_home"] is None: sys.exit(1)
    print("LANG=C\\nSECRET_TOKEN=hunter2\\nHOME=" + s["manager_home"]); sys.exit(0)
assert "show" in a and "--value" in a, a
p = a[a.index("-p") + 1]
v = {"ActiveState": s["active"], "Environment": s["env"], "EnvironmentFiles": s["envfiles"], "UnsetEnvironment": "",
     "User": s["user"], "Group": "", "RootDirectory": "", "WorkingDirectory": s["workdir"], "LoadState": s["load"],
     "ExecStart": "{ path=/usr/local/bin/strih-obs-start.sh ; argv[]=/usr/local/bin/strih-obs-start.sh ; ignore_errors=no }"}[p]
if v is None: sys.exit(1)
print(v)
''')
        for n in ("hostname", "pgrep", "systemctl"):
            (self.bin / n).chmod(0o755)

    def set(self, **kw):
        self.state.update(kw)
        self._stubs()

    def env(self):
        e = {k: v for k, v in os.environ.items() if not k.startswith(("STRIH_", "DANTE_"))}
        e.update({"DANTE_RENAME_ROOT": str(self.root), "HOME": ME.pw_dir, "PATH": "%s:%s" % (self.bin, os.environ["PATH"])})
        return e

    def run(self, part="home", action="plan"):
        return subprocess.run([sys.executable, str(PROG)] + _args(self.box, part, action), capture_output=True,
                              text=True, env=self.env(), timeout=60)

    def snapshot(self):
        out = {}
        for p in sorted(self.root.rglob("*")):
            if p.is_file() and "dante-device-rename" not in str(p):
                st = p.lstat()
                out[str(p.relative_to(self.root))] = (p.read_bytes(), stat.S_IMODE(st.st_mode), st.st_uid, st.st_gid)
        return out


@pytest.fixture
def box(tmp_path):
    return Box(tmp_path)


def _ok(r):
    assert r.returncode == 0, r.stdout + r.stderr
    return r.stdout


def _refused(r, why):
    assert r.returncode == 2 and "REFUSED: " in r.stdout and why in r.stdout, r.stdout + r.stderr


# --- the plan -------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("name,old", [("strih-pp", "strih-obs"), ("stream-pp", "stream-obs")])
def test_the_plan_changes_nothing_and_names_the_state(tmp_path, name, old):
    b = Box(tmp_path, name, old)
    before = b.snapshot()
    out = _ok(b.run())
    assert b.snapshot() == before
    assert 'name = "%s" -> "%s-obs", no other line changes' % (old, name) in out, out
    assert "dante-input.state.toml: absent (the config decides the name" in out
    assert "PLAN only" in out and "hunter2" not in out and "10.0.0.2" not in out, out


def test_the_generated_command_carries_the_facts_lines():
    a = _args("strih-pp", "home")
    exp = [a[i + 1] for i, x in enumerate(a) if x == "--expect"]
    assert exp == ["arc_port = 4440", "cmc_port = 8800", "flows_port = 4455", "network_rate = 96000",
                   "network_latency_ms = 1.0", "receive_buffer_ms = 12.041666", "rx_stamp_margin_ms = 10.0"]
    assert a[:10] == ["--part", "home", "--host", "strih-pp", "--old", "strih-obs", "--new", "strih-pp-obs",
                      "--obs-user", ME.pw_name]


def test_no_command_for_a_box_whose_name_does_not_change(tmp_path):
    """A box whose program device still has the role name (strih-snv before the SNV line of issue 1570)."""
    d = tmp_path / "boxes"
    shutil.copytree(REPO / "scripts" / "strih-boxes", d)
    snv = d / "strih-snv.env"
    lines = snv.read_text().splitlines()
    assert sum(x.startswith("STRIH_DANTE_DEVICES=") for x in lines) == 1
    snv.write_text("\n".join("STRIH_DANTE_DEVICES=strih-snv-intercom=4441:8801:4456 strih-obs=4440:8800:4455"
                             if x.startswith("STRIH_DANTE_DEVICES=") else x for x in lines) + "\n")
    env = {k: v for k, v in os.environ.items() if not k.startswith(("STRIH_", "DANTE_"))}
    env["STRIH_BOXES_DIR"] = str(d)
    r = subprocess.run(["bash", "-c", '. "%s"\ndante_device_rename_cmd strih-snv home' % LIB], capture_output=True,
                       text=True, cwd=str(REPO), timeout=60, env=env)
    assert r.returncode == 1 and r.stdout == "" and "nothing to rename" in r.stderr, r.stderr


# --- the SNV boxes (issue 1570's SNV line: every Dante device name carries -snv or -pp, dcontroller#169) --------

SNV_ROWS = "Program L\tfake-tx\tMIX L\nProgram R\tfake-tx\tMIX R"


def _snv_box_toml(box, old):
    """The TOML setup-strih step 13 renders from BOX's facts, with the name the live box still holds (OLD)."""
    r = subprocess.run(["bash", "-c", 'set -euo pipefail\n. "%s"\nstrih_box_load "$1"\n'
                        'strih_dante_input_toml fake0.70 "$(strih_dante_input_ports "$(strih_lx_dante_devices)")" "$2"'
                        % (REPO / "scripts" / "lib" / "strih-provision.sh"), "h", box, SNV_ROWS],
                       capture_output=True, text=True, cwd=str(REPO), timeout=60,
                       env={k: v for k, v in os.environ.items() if not k.startswith(("STRIH_", "DANTE_"))})
    assert r.returncode == 0, r.stderr
    new = '\nname = "%s-obs"\n' % box
    assert r.stdout.count(new) == 1, r.stdout
    return r.stdout.replace(new, '\nname = "%s"\n' % old)


def _snv_state(tmp_path, old):
    """stream-snv's dlink state as setup-strih step 13 writes it for resend_from (issue 1553): config_name = OLD."""
    r = subprocess.run([sys.executable, str(REPO / "scripts" / "dante_state_resend.py"), "render",
                        str(tmp_path / "absent.state.toml"), "--name", old, "--rx", "Program L", "--rx", "Program R",
                        "--tx", "OBS program L", "--tx", "OBS program R", "--resend", "mbc-snv"],
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 0 and 'config_name = "%s"' % old in r.stdout, r.stdout + r.stderr
    return r.stdout


@pytest.mark.parametrize("name,old", [("strih-snv", "strih-obs"), ("stream-snv", "stream-obs")])
def test_the_snv_boxes_rename_to_their_venue_names(tmp_path, name, old):
    """The SNV facts name strih-snv-obs / stream-snv-obs; the live boxes still hold the role names. The same
    program renames them: stream-snv's step-13 state file (config_name = the old name) is read, never touched."""
    a = _args(name, "home")
    assert a[:8] == ["--part", "home", "--host", name, "--old", old, "--new", name + "-obs"], a
    b = Box(tmp_path, name, old)
    b.toml.write_text(_snv_box_toml(name, old))
    state = None
    if name == "stream-snv":
        state = _snv_state(tmp_path, old)
        b.statef.write_text(state)
    out = _ok(b.run())
    assert 'name = "%s" -> "%s-obs", no other line changes' % (old, name) in out, out
    if state is not None:
        assert "present, config_name = '%s' (the new config name wins" % old in out, out
    before = b.toml.read_text()
    _ok(b.run(action="apply"))
    assert b.toml.read_text() == before.replace('name = "%s"' % old, 'name = "%s-obs"' % name, 1)
    if state is not None:
        assert b.statef.read_text() == state, "dlink's state file is never edited"
    _ok(b.run("system", "apply"))
    assert json.loads((b.root / "opt/camera-box/strih-seed.json").read_text())["program_audio_dante"] == \
        {"device": name + "-obs"}
    assert (b.root / "etc/dstack/devices" / (name + "-obs.device")).exists()


# --- refusals before any change ---------------------------------------------------------------------------------

@pytest.mark.parametrize("change,why", [
    (dict(hostname="strih-snv"), "this is not strih-pp"),
    (dict(pgrep="0"), "OBS is running"),
    (dict(pgrep="3"), "counted as running"),
    (dict(active="active"), "is 'active'"),
    (dict(active="activating"), "is 'activating'"),
    (dict(active=None), "is 'unreadable'"),
    (dict(env="STRIH_OBS_PROFILE=x HOME=/root"), "sets one of HOME"),
    (dict(envfiles="/etc/obs.env (ignore_errors=no)"), "EnvironmentFiles is set"),
    (dict(user="root"), "User is set"),
    (dict(workdir="/tmp"), "WorkingDirectory is set"),
    (dict(manager_home="/srv/other"), "the user manager's HOME"),
    (dict(manager_home=None), "the user manager's HOME"),
    (dict(load="not-found"), "not loaded"),
])
def test_it_refuses_a_box_it_cannot_prove(box, change, why):
    box.set(**change)
    before = box.snapshot()
    for action in ("plan", "apply"):
        _refused(box.run(action=action), why)
    assert box.snapshot() == before
    assert "hunter2" not in box.run().stdout


@pytest.mark.parametrize("text,why", [
    ("tag=v0.4.65\n", "this rename is checked by dstack for v0.4.64 / v0.4.68 / v0.4.82 only"),
    ("tag=v0.4.81\n", "checked by dstack"),          # the release before the pin: dstack did not read it
    ("tag=v0.4.64\ntag=v0.4.68\n", "checked by dstack"),
    ("version=0.4.64\n", "checked by dstack"),
    (None, "cannot be read"),
])
def test_it_refuses_an_obs_release_dstack_did_not_check(box, text, why):
    f = box.root / "opt/obs-genlock/OBS_RELEASE.txt"
    if text is None:
        f.unlink()
    else:
        f.write_text(text)
    _refused(box.run(action="apply"), why)


def test_v0_4_68_is_allowed(box):
    (box.root / "opt/obs-genlock/OBS_RELEASE.txt").write_text("tag=v0.4.68\nversion=0.4.68\n")
    assert "obs release v0.4.68" in _ok(box.run())


@pytest.mark.parametrize("action", ["plan", "apply"])
def test_v0_4_82_the_pinned_release_is_allowed(box, action):
    """dstack read obs v0.4.82 (commit 91fbaaf, dlink v0.6.264) for this rename (comment 7558904105): the same
    config path, the state file beside it, the config name winning over a state whose config_name is the old one."""
    (box.root / "opt/obs-genlock/OBS_RELEASE.txt").write_text("tag=v0.4.82\ncommit=91fbaaf\nversion=0.4.82\n")
    out = _ok(box.run(action=action))
    assert "obs release v0.4.82" in out, out
    if action == "apply":
        assert 'name = "strih-pp-obs"' in box.toml.read_text()


def test_a_wrapper_that_changes_the_user_is_refused(box):
    w = box.root / "usr/local/bin/strih-obs-start.sh"
    w.write_text(w.read_text() + '\nexec runuser -u other -- "$OBS_BIN"\n')
    _refused(box.run(), "the HOME / user OBS starts with is not shown")


@pytest.mark.parametrize("edit,why", [
    (lambda t: t.replace('name = "strih-obs"', 'name = "strih-other"'), 'exactly one line name = "strih-obs"'),
    (lambda t: t + 'state_file = "/tmp/x.toml"\n', "it sets state_file"),
    (lambda t: t.replace("arc_port = 4440", "arc_port = 4441"), "'arc_port = 4440'"),
    (lambda t: t.replace("rx_stamp_margin_ms = 10.0\n", ""), "'rx_stamp_margin_ms = 10.0'"),
    (lambda t: t.replace(HEADER, "# my own file"), "header"),
    (lambda t: t.replace("iface =", "latency_ms = 5.0\niface ="), "keys this rename does not know"),
    (lambda t: t + "[[subscribe]]\nrx = 3\ntx_channel = \"x\"\ntx_device = \"strih-obs\"\n", "more than once"),
    (lambda t: t + "rx = [", "not TOML"),
])
def test_an_unexpected_toml_is_refused(box, edit, why):
    box.toml.write_text(edit(box.toml.read_text()))
    _refused(box.run(action="apply"), why)


def test_tx_lines_are_kept_and_listed(tmp_path):
    b = Box(tmp_path, "stream-pp", "stream-obs")
    b.toml.write_text(_toml("stream-obs", margin=False, extra='tx = ["L", "R"]\ntx_track = 1\n'))
    out = _ok(b.run())
    assert """tx lines (kept as they are): ['tx = ["L", "R"]', 'tx_track = 1']""" in out, out


def test_a_missing_toml_is_refused(box):
    box.toml.unlink()
    _refused(box.run(action="apply"), "cannot be read")


def test_another_file_with_the_old_name_is_refused(box):
    f = box.home / ".config" / "dlink" / "devices.toml"
    f.parent.mkdir(parents=True)
    f.write_text('device = "strih-obs"\n')
    _refused(box.run(action="apply"), str(f))
    f.write_text('device = "strih-obs-2"\n')   # another name that only starts the same
    _ok(box.run())


@pytest.mark.parametrize("text,why", [
    ('config_name = ""\n', "config_name ''"),
    ("rx = 1\n", "config_name None"),
    ('config_name = "strih-snv-obs"\n', "config_name 'strih-snv-obs'"),
    ('config_name = "strih-obs"\nconfig_name = "strih-obs"\n', "unreadable"),
    (b"\xff\xfe", "unreadable"),
])
def test_dlink_state_that_could_keep_the_old_name_is_refused(box, text, why):
    box.statef.write_bytes(text if isinstance(text, bytes) else text.encode())
    before = box.statef.read_bytes()
    _refused(box.run(action="apply"), why)
    assert box.statef.read_bytes() == before


def test_dlink_state_with_the_old_config_name_is_allowed_and_never_touched(box):
    box.statef.write_text('config_name = "strih-obs"\n[[subscription]]\nrx = 1\n')
    st = box.statef.stat()
    out = _ok(box.run(action="apply"))
    assert "config_name = 'strih-obs' (the new config name wins" in out and "APPLIED" in out, out
    assert box.statef.read_text() == 'config_name = "strih-obs"\n[[subscription]]\nrx = 1\n'
    assert box.statef.stat().st_mtime_ns == st.st_mtime_ns


def test_a_state_file_that_appears_between_the_reads_is_refused(box, monkeypatch):
    mod = _module()
    orig, calls = mod.state_check, []

    def late(path, old):
        calls.append(path)
        if len(calls) == 2:
            Path(path).write_text('config_name = "strih-obs"\n')
        return orig(path, old)
    monkeypatch.setattr(mod, "state_check", late)
    before = box.toml.read_bytes()
    r = _in_process(box, mod, monkeypatch, "apply")
    assert r == 2 and box.toml.read_bytes() == before


# --- apply, read back, restore -----------------------------------------------------------------------------------

def test_apply_changes_only_the_name_and_keeps_owner_and_mode(box):
    box.toml.chmod(0o640)
    before = box.snapshot()
    out = _ok(box.run(action="apply"))
    after = box.snapshot()
    rel = str(box.toml.relative_to(box.root))
    assert after[rel][0] == before[rel][0].replace(b'name = "strih-obs"', b'name = "strih-pp-obs"')
    assert after[rel][1:] == before[rel][1:] == (0o640, ME.pw_uid, ME.pw_gid)
    assert {k: v for k, v in after.items() if k != rel} == {k: v for k, v in before.items() if k != rel}
    assert "DONE" in out and "APPLIED" in out
    _refused(box.run(action="apply"), 'exactly one line name = "strih-obs"')   # never twice


def test_the_system_part_waits_for_the_home_part_and_then_renames_the_rest(box):
    _refused(box.run("system", "apply"), "run the home part first")
    _ok(box.run(action="apply"))
    out = _ok(box.run("system", "apply"))
    assert json.loads((box.root / "opt/camera-box/strih-seed.json").read_text())["program_audio_dante"] == \
        {"device": "strih-pp-obs"}
    assert sorted(p.name for p in (box.root / "etc/dstack/devices").iterdir()) == \
        ["strih-pp-intercom.device", "strih-pp-obs.device"]
    assert (box.root / "usr/local/share/dtray/devices").read_text() == "strih-pp-intercom\nstrih-pp-obs"
    assert "APPLIED" in out


def test_the_system_part_refuses_a_marker_that_is_not_ours(box):
    _ok(box.run(action="apply"))
    (box.root / "usr/local/share/dtray/devices").write_text("strih-pp-intercom\n")
    _refused(box.run("system", "apply"), "does not list strih-obs exactly once")


def _module():
    spec = importlib.util.spec_from_file_location("dante_device_rename_1570", PROG)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def _in_process(box, mod, monkeypatch, action, part="home"):
    for k, v in box.env().items():
        monkeypatch.setenv(k, v)
    return mod.main(_args(box.box, part, action))


def test_a_failed_write_restores_every_file_of_the_run(box, monkeypatch, capsys):
    mod = _module()
    _ok(box.run(action="apply"))
    before = box.snapshot()
    real = mod.write_atomic
    n = []

    def fail_second(path, data, st):
        n.append(path)
        if len(n) == 2:
            raise OSError("disk full (test)")
        return real(path, data, st)
    monkeypatch.setattr(mod, "write_atomic", fail_second)
    rc = _in_process(box, mod, monkeypatch, "apply", "system")
    out = capsys.readouterr().out
    assert rc == 1 and "FAIL disk full (test)" in out and "RESTORED: every file is as it was" in out, out
    assert box.snapshot() == before


def test_a_failed_restore_is_loud_and_keeps_the_backups(box, monkeypatch, capsys):
    mod = _module()
    real = mod.write_atomic
    n = []

    def fail(path, data, st):
        n.append(path)
        if len(n) == 1:
            real(path, data, st)
            raise OSError("read-only file system (test)")
        raise OSError("still read-only (test)")
    monkeypatch.setattr(mod, "write_atomic", fail)
    rc = _in_process(box, mod, monkeypatch, "apply")
    out = capsys.readouterr().out
    assert rc == 3 and "RESTORE FAILED for" in out and "the backups are in" in out, out
    jdir = out.split("the backups are in ")[1].split()[0]
    assert (Path(jdir) / "0.bak").read_text() == _toml("strih-obs")


def test_a_failed_read_back_restores(box, monkeypatch, capsys):
    mod = _module()
    before = box.snapshot()
    real = mod.read_back
    monkeypatch.setattr(mod, "read_back", lambda p, d, s: (_ for _ in ()).throw(OSError("bad read-back (test)"))
                        if b"strih-pp-obs" in d else real(p, d, s))
    assert _in_process(box, mod, monkeypatch, "apply") == 1
    assert box.snapshot() == before and "RESTORED" in capsys.readouterr().out


# --- the way back ---------------------------------------------------------------------------------------------

def test_the_way_back_restores_exactly_and_refuses_while_obs_runs(box):
    before = box.snapshot()
    _ok(box.run(action="apply"))
    _ok(box.run("system", "apply"))
    _refused(box.run(action="back-apply"), "the system part is still applied")
    box.set(pgrep="0")
    _refused(box.run("system", "back-apply"), "OBS is running")
    box.set(pgrep="1")
    assert "PLAN restore" in _ok(box.run("system", "back"))
    _ok(box.run("system", "back-apply"))
    _ok(box.run(action="back-apply"))
    assert box.snapshot() == before


def test_the_way_back_refuses_a_file_changed_since(box):
    _ok(box.run(action="apply"))
    box.toml.write_text(box.toml.read_text() + "\n")
    _refused(box.run(action="back-apply"), "changed since the rename")


def test_the_way_back_refuses_when_dlink_saved_state_since(box):
    _ok(box.run(action="apply"))
    box.statef.write_text('config_name = "strih-pp-obs"\n')
    _refused(box.run(action="back-apply"), "ask dstack before going back")
    assert box.statef.read_text() == 'config_name = "strih-pp-obs"\n'


def test_the_way_back_without_an_apply_is_refused(box):
    _refused(box.run(action="back-apply"), "no journal of an applied rename")


def test_the_program_never_starts_stops_or_writes_through_systemctl(box):
    _ok(box.run(action="apply"))
    _ok(box.run("system", "apply"))
    _ok(box.run("system", "back-apply"))
    _ok(box.run(action="back-apply"))
    for line in box.log.read_text().splitlines():
        cmd, *rest = line.split()
        assert cmd in ("hostname", "pgrep", "systemctl"), line
        if cmd == "systemctl":
            assert ("show" in rest and "--value" in rest) or rest[-1] == "show-environment", line


# --- review round 1 (issue 1570) -------------------------------------------------------------------------------

KILL_WRAPPER = r'''
import os, signal, sys, importlib.util
spec = importlib.util.spec_from_file_location("ddr", sys.argv[1])
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
at, sig, n = int(os.environ["KILL_AT"]), int(os.environ["KILL_SIG"]), [0]
def hooked(real):
    def f(*a, **k):
        n[0] += 1
        if n[0] == at + 1:
            os.kill(os.getpid(), sig)
        return real(*a, **k)
    return f
if os.environ.get("KILL_IN") == "journal":
    real_j, calls = m.write_journal, [0]
    def j(*a, **k):
        calls[0] += 1
        if calls[0] == 2:          # the `applied` mark, after every file
            os.kill(os.getpid(), sig)
        return real_j(*a, **k)
    m.write_journal = j
else:
    m.write_atomic = hooked(m.write_atomic)
    m.os.rename = hooked(m.os.rename)
sys.exit(m.main(sys.argv[2:]))
'''


def _killed(box, part, at, sig, where="files"):
    e = box.env()
    e.update({"KILL_AT": str(at), "KILL_SIG": str(int(sig)), "KILL_IN": where})
    return subprocess.run([sys.executable, "-c", KILL_WRAPPER, str(PROG)] + _args(box.box, part, "apply"),
                          capture_output=True, text=True, env=e, timeout=60)


@pytest.mark.parametrize("at,where", [(0, "files"), (1, "files"), (2, "files"), (0, "journal")])
def test_a_crash_between_files_is_restored_by_the_way_back(box, at, where):
    import signal
    _ok(box.run(action="apply"))
    before = box.snapshot()
    r = _killed(box, "system", at, signal.SIGKILL, where)
    assert r.returncode == -signal.SIGKILL, r.stdout + r.stderr
    half = box.snapshot()
    if at or where == "journal":
        assert half != before
        _refused(box.run("system", "apply"), "")          # never applied on top of a half rename
    out = _ok(box.run("system", "back"))
    assert "did not complete" in out or "PLAN restore" in out, out
    assert box.snapshot() == half                          # the plan changes nothing
    out = _ok(box.run("system", "back-apply"))
    assert "restored itself" not in out
    assert box.snapshot() == before, out
    _ok(box.run("system", "apply"))                        # and the rename can run again


def test_a_half_run_with_a_file_changed_by_someone_else_is_refused(box):
    import signal
    _ok(box.run(action="apply"))
    _killed(box, "system", 1, signal.SIGKILL)
    rec = box.root / "usr/local/share/dtray/devices"
    rec.write_text("someone else\n")
    _refused(box.run("system", "back-apply"), "changed since the rename")


@pytest.mark.parametrize("signame", ["SIGINT", "SIGTERM", "SIGHUP"])
def test_a_signal_during_the_apply_restores_the_run(box, signame):
    import signal
    _ok(box.run(action="apply"))
    before = box.snapshot()
    r = _killed(box, "system", 1, getattr(signal, signame))
    assert r.returncode == 1, r.stdout + r.stderr
    assert "INTERRUPTED" in r.stdout and "RESTORED: every file is as it was" in r.stdout, r.stdout
    assert box.snapshot() == before
    _refused(box.run("system", "back-apply"), "no journal of an applied rename")
    _ok(box.run("system", "apply"))


@pytest.mark.parametrize("change,why", [
    ("release", "checked by dstack"),
    ("manager_home", "the user manager's HOME"),
    ("wrapper", "the HOME / user OBS starts with is not shown"),
])
def test_the_second_read_repeats_the_release_and_home_checks(box, monkeypatch, capsys, change, why):
    mod = _module()
    orig, calls = mod.home_plan, []

    def late(a, home):
        out = orig(a, home)
        calls.append(1)
        if len(calls) == 1:   # between the two blocks: after the first plan, before the second block's checks
            if change == "release":
                (box.root / "opt/obs-genlock/OBS_RELEASE.txt").write_text("tag=v0.4.65\n")
            elif change == "manager_home":
                box.set(manager_home="/srv/other")
            else:
                w = box.root / "usr/local/bin/strih-obs-start.sh"
                w.write_text(w.read_text() + "\nexport HOME=/srv/other\n")
        return out
    monkeypatch.setattr(mod, "home_plan", late)
    before = box.toml.read_bytes()
    assert _in_process(box, mod, monkeypatch, "apply") == 2
    out = capsys.readouterr().out
    assert len(calls) == 1 and why in out, out   # refused before the second plan
    assert box.toml.read_bytes() == before


@pytest.mark.parametrize("part,base", [("home", "home"), ("system", "system"), ("system", "home")])
def test_a_second_run_at_the_same_time_is_refused(box, part, base):
    import fcntl
    if part == "system":
        _ok(box.run(action="apply"))
    d = (box.home / ".camera-box/dante-device-rename") if base == "home" else (box.root / "var/lib/camera-box/dante-device-rename")
    d.mkdir(parents=True, exist_ok=True)
    before = box.snapshot()
    with open(d / ".lock", "a") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        for action in ("plan", "apply"):
            _refused(box.run(part, action), "another rename runs")
    assert box.snapshot() == before
    _ok(box.run(part))


def test_unexpected_errors_and_bad_arguments_have_their_own_code(box, monkeypatch, capsys):
    r = subprocess.run([sys.executable, str(PROG), "--part", "home"], capture_output=True, text=True, env=box.env())
    assert r.returncode == 4, r.stderr
    a = _args(box.box, "home")
    a[a.index("--new") + 1] = "not a name"
    r = subprocess.run([sys.executable, str(PROG)] + a, capture_output=True, text=True, env=box.env())
    assert r.returncode == 4 and "not a program Dante device name" in r.stderr, r.stderr
    mod = _module()
    monkeypatch.setattr(mod, "home_plan", lambda a, h: {}["boom"])
    assert _in_process(box, mod, monkeypatch, "apply") == 4
    assert "ERROR: unexpected" in capsys.readouterr().out


@pytest.mark.parametrize("broken", ["strih_dante_input_terms_toml", "strih_dante_input_ports"])
def test_the_command_is_never_rendered_without_every_facts_line(broken):
    r = subprocess.run(["bash", "-c", 'set -euo pipefail\n. "%s"\n%s() { return 1; }\ndante_device_rename_cmd strih-pp home'
                        % (LIB, broken)], capture_output=True, text=True, cwd=str(REPO), timeout=60,
                       env={k: v for k, v in os.environ.items() if not k.startswith(("STRIH_", "DANTE_"))})
    assert r.returncode != 0 and r.stdout == "", r.stdout


# --- review round 2 (issue 1570) -------------------------------------------------------------------------------

POINT_WRAPPER = r'''
import os, signal, sys, importlib.util, pty
spec = importlib.util.spec_from_file_location("ddr", sys.argv[1])
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
at, when, mode = int(os.environ["AT"]), os.environ["WHEN"], os.environ["MODE"]
sig = getattr(signal, os.environ.get("SIG", "SIGTERM"))
n = [0]
def fire():
    if mode == "eio":                      # the ssh session is gone: every write to stdout is EIO
        master, slave = pty.openpty()
        os.close(master)
        os.dup2(slave, 1)
    os.kill(os.getpid(), sig)
def hooked(real):
    def f(*a, **k):
        n[0] += 1
        hit = n[0] == at or (mode == "storm" and n[0] >= at)
        if hit and when == "before":
            fire()
        r = real(*a, **k)
        if hit and when == "after":
            fire()
        return r
    return f
for name in ("write_atomic", "read_back", "say", "write_journal", "restore"):
    setattr(m, name, hooked(getattr(m, name)))
for name in ("rename", "replace", "fsync", "unlink"):
    setattr(m.os, name, hooked(getattr(m.os, name)))
rc = m.main(sys.argv[2:])
open(os.environ["COUNT_FILE"], "w").write(str(n[0]))
sys.exit(rc)
'''


def _at(box, part, at, when, mode="once", sig="SIGTERM"):
    e = box.env()
    count = box.root.parent / "count"
    e.update({"AT": str(at), "WHEN": when, "MODE": mode, "SIG": sig, "COUNT_FILE": str(count)})
    r = subprocess.run([sys.executable, "-c", POINT_WRAPPER, str(PROG)] + _args(box.box, part, "apply"),
                       capture_output=True, text=True, env=e, timeout=60)
    return r, int(count.read_text()) if count.exists() else None


def _fresh(tmp_path, i, part):
    (tmp_path / str(i)).mkdir()
    b = Box(tmp_path / str(i))
    if part == "system":
        _ok(b.run(action="apply"))
    return b


@pytest.mark.parametrize("part", ["home", "system"])
@pytest.mark.parametrize("when,mode", [("before", "once"), ("after", "once"), ("before", "storm")])
def test_a_signal_at_every_point_never_leaves_the_box_stuck(tmp_path, part, when, mode):
    """At every hooked step of every file (a write, a rename, an fsync, a read-back, a print, the journal, the
    restore itself) a real SIGTERM ends in exactly one of three states: everything applied (rc 0), everything
    restored as before (rc 1), or stopped during the checks before any change (rc 2, nothing was changed).
    In every case the box is not stuck: the way back or a new apply works."""
    first = _fresh(tmp_path, "count", part)
    _, total = _at(first, part, 10 ** 6, when)
    assert total and total > 10, total
    for at in range(1, total + 1):
        b = _fresh(tmp_path, at, part)
        before = b.snapshot()
        r, _ = _at(b, part, at, when, mode)
        where = "%s %s at %d/%d: %s" % (mode, when, at, total, r.stdout + r.stderr)
        assert "Traceback" not in r.stderr, where
        if r.returncode == 0:
            assert "APPLIED" in r.stdout and b.snapshot() != before, where
            _ok(b.run(part, "back-apply"))
        else:
            # 1 = interrupted while files changed, restored; 2 = stopped before any change (refused)
            assert (r.returncode == 1 and "RESTORED" in r.stdout) or \
                (r.returncode == 2 and "nothing was changed" in r.stdout), where
        assert b.snapshot() == before, where
        _ok(b.run(part, "apply"))
        _ok(b.run(part, "back-apply"))
        assert b.snapshot() == before, where


@pytest.mark.parametrize("at", [3, 12, 20])
def test_a_sighup_with_a_dead_terminal_still_restores(box, at):
    _ok(box.run(action="apply"))
    before = box.snapshot()
    r, _ = _at(box, "system", at, "before", "eio", "SIGHUP")
    assert r.returncode in (0, 1, 2) and "Traceback" not in r.stderr, r.stderr   # 2: stopped before any change
    if r.returncode == 0:
        _ok(box.run("system", "back-apply"))
    assert box.snapshot() == before


def test_every_backup_and_the_journal_dirs_are_on_disk_before_the_first_write(box, monkeypatch, capsys):
    """What a power loss would cut cannot be simulated here; the order of the fsync calls can."""
    mod = _module()
    _ok(box.run(action="apply"))
    synced, first = [], []
    real_fsync, real_wa, real_rename = os.fsync, mod.write_atomic, mod.os.rename

    def fsync(fd):
        synced.append(os.path.realpath("/proc/self/fd/%d" % fd))
        return real_fsync(fd)

    def mark(real):
        def f(*a, **k):
            first.append(len(synced)) if not first else None
            return real(*a, **k)
        return f
    monkeypatch.setattr(mod.os, "fsync", fsync)
    monkeypatch.setattr(mod, "write_atomic", mark(real_wa))
    monkeypatch.setattr(mod.os, "rename", mark(real_rename))
    assert _in_process(box, mod, monkeypatch, "apply", "system") == 0, capsys.readouterr().out
    early = synced[:first[0]]
    jbase = str(box.root / "var/lib/camera-box/dante-device-rename")
    jdir = [p for p in early if p.startswith(jbase + "/") and p.count("/") == jbase.count("/") + 1 and "." not in p[len(jbase):]]
    assert len(jdir) == 1, early
    for i in range(3):
        assert "%s/%d.bak" % (jdir[0], i) in early, early
    assert jdir[0] + "/journal.json.new" in early or jdir[0] + "/journal.json" in early, early
    assert jbase in early and str(Path(jbase).parent) in early, early


@pytest.mark.parametrize("part", ["home", "system"])
def test_the_plan_leaves_the_tree_byte_identical(tmp_path, part):
    b = Box(tmp_path)
    if part == "system":
        _ok(b.run(action="apply"))
        for d in (b.home / ".camera-box/dante-device-rename",):
            for p in sorted(d.rglob("*"), reverse=True):
                p.unlink() if p.is_file() else p.rmdir()
            d.rmdir()

    def tree():
        return sorted((str(p.relative_to(tmp_path)), p.is_dir(), p.read_bytes() if p.is_file() else b"")
                      for p in b.root.rglob("*"))
    before = tree()
    _ok(b.run(part))
    _refused(b.run(part, "back"), "no journal of an applied rename")   # no journal yet: refused, nothing made
    b.set(hostname="other")
    _refused(b.run(part), "this is not")
    assert tree() == before


def test_a_killed_runs_temp_file_is_cleaned_at_the_next_apply(box):
    _ok(box.run(action="apply"))
    d = box.root / "opt/camera-box"
    ours, other = d / ".strih-seed.json.rename-99999", d / ".strih-seed.json.rename-99999.keep"
    ours.write_text("half")
    other.write_text("not ours")
    (d / ".strih-seed.json.rename-x1").write_text("not ours either")
    out = _ok(box.run("system", "apply"))
    assert not ours.exists() and other.exists() and (d / ".strih-seed.json.rename-x1").exists(), out
    assert "removed a killed run's temp file %s" % ours in out, out


# --- review round 3 (issue 1570) -------------------------------------------------------------------------------

@pytest.mark.parametrize("sig", ["SIGINT", "SIGTERM"])
def test_a_signal_during_the_checks_refuses_with_rc_2(box, sig):
    before = box.snapshot()
    r, _ = _at(box, "home", 1, "after", "once", sig)
    assert r.returncode == 2 and "STOPPED (%s): nothing was changed" % sig in r.stdout, r.stdout + r.stderr
    assert box.snapshot() == before


def test_the_system_part_creates_its_known_journal_parent_only_to_change(tmp_path):
    b = Box(tmp_path)
    _ok(b.run(action="apply"))
    parent = b.root / "var/lib/camera-box"
    parent.rmdir()                            # stream-pp has no intercom hub: maybe no /var/lib/camera-box
    _ok(b.run("system"))
    assert not parent.exists(), "a plan creates nothing"
    old = os.umask(0o077)
    try:
        _ok(b.run("system", "apply"))
    finally:
        os.umask(old)
    st = parent.stat()
    assert stat.S_IMODE(st.st_mode) == 0o755 and st.st_uid == os.geteuid()   # root's, run as root on the box
    _ok(b.run("system", "back-apply"))


def test_any_other_missing_journal_parent_is_still_refused(tmp_path):
    b = Box(tmp_path)
    for p in sorted((b.home / ".camera-box").rglob("*"), reverse=True):
        p.unlink() if p.is_file() else p.rmdir()
    (b.home / ".camera-box").rmdir()
    _refused(b.run(action="apply"), "does not exist")
    assert not (b.home / ".camera-box").exists()


@pytest.mark.parametrize("held", [False, True])
def test_two_first_ever_applies_racing_for_the_journal_dir(box, monkeypatch, capsys, held):
    import fcntl
    mod = _module()
    real, keep = os.mkdir, []
    jbase = str(box.home / ".camera-box/dante-device-rename")

    def other_run_first(path, *a, **k):
        if str(path) == jbase:
            real(path, *a, **k)                       # the other run made it a moment earlier
            if held:
                f = open(os.path.join(jbase, ".lock"), "a")
                fcntl.flock(f, fcntl.LOCK_EX)
                keep.append(f)
            raise FileExistsError(17, "File exists", path)
        return real(path, *a, **k)
    monkeypatch.setattr(mod.os, "mkdir", other_run_first)
    rc = _in_process(box, mod, monkeypatch, "apply")
    out = capsys.readouterr().out
    if held:
        assert rc == 2 and "another rename runs" in out, out
        assert box.toml.read_text() == _toml("strih-obs")
    else:
        assert rc == 0 and "APPLIED" in out, out
