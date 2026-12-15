"""Issue 1577 round 3: scripts/cambox-nic-standard-apply.sh, the live CLI around the remote program.

A copy of scripts/ committed into a scratch git repo (the CLI stages `git archive HEAD` only), dstack's
pinned files from a file:// mirror, and a fake sshpass that RUNS what the CLI sends on the fake live cambox
of cambox_nic_standard_fakes_1577: `true` (the reachability probe), the remote mktemp, the stage `tar -xz`,
the program over `bash -s` and the final `rm -rf`, with the camera's /tmp mapped into the test dir.
"""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
# issue 1569: these tests fix the `separate` cameras (cam7 = a Poprad camera at 10.76.9.67)
pytestmark = pytest.mark.separate_layout

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import cambox_nic_standard_fakes_1577 as C  # noqa: E402
import nic_standard_fakes_1577 as F  # noqa: E402

STAGE = "/tmp/nic-standard-stage.Ab12Cd"

_SSHPASS = r'''
import json, os, shutil, signal, subprocess, sys
fake = os.environ["FAKE_DIR"]
args = sys.argv[1:]
with open(fake + "/calls", "a") as f:
    f.write(" ".join(args) + "\n")
cmd = args[-1] if args else ""
if os.environ.get("FAKE_UNREACHABLE"):
    sys.stderr.write("ssh: connect to host port 22: No route to host\n")
    sys.exit(255)
camtmp = fake + "/camtmp"
stage = os.environ.get("FAKE_STAGE", "/tmp/nic-standard-stage.Ab12Cd")
mapped = camtmp + "/" + os.path.basename(stage)
if cmd == "true":
    sys.exit(0)
if cmd == "mktemp -d /tmp/nic-standard-stage.XXXXXX":
    os.makedirs(mapped)
    print(stage)
    sys.exit(0)
if cmd.startswith("tar -xz -C "):
    sys.exit(subprocess.run(["tar", "-xz", "-C", mapped], stdin=sys.stdin).returncode)
if cmd.startswith("rm -rf -- "):
    shutil.rmtree(mapped, ignore_errors=True)
    sys.exit(0)
if args[-2:] == ["bash", "-s"]:
    open(fake + "/session", "w").write("leader" if os.getsid(0) == os.getpid() else "inherited")
    prog = sys.stdin.read()
    open(fake + "/program", "w").write(prog)
    env = json.load(open(fake + "/box-env.json"))
    r = subprocess.run(["/bin/bash", "-s"], input=prog.replace(stage, mapped), env=env, text=True)
    sys.exit(int(os.environ.get("FAKE_SESSION_RC") or r.returncode))
sys.stderr.write("fake sshpass: unexpected " + cmd + "\n")
sys.exit(97)
'''


class Cli:
    def __init__(self, tmp, **box):
        self.tmp = Path(tmp)
        self.root = self.tmp / "tree"
        shutil.copytree(F.REPO / "scripts", self.root / "scripts", ignore=shutil.ignore_patterns("__pycache__"))
        genv = {"PATH": "/usr/bin:/bin", "HOME": str(self.tmp), "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
                "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}
        for argv in (["init", "-q"], ["add", "-A"], ["commit", "-q", "-m", "stage"]):
            subprocess.run(["git", "-C", str(self.root), *argv], env=genv, check=True, capture_output=True)
        self.mirror, _ = F.mirror(self.tmp)
        self.box = C.LiveBox(self.tmp / "cam")
        (self.tmp / "box-env.json").write_text(json.dumps(self.box.env()))
        (self.tmp / "camtmp").mkdir()
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        (self.bin / "sshpass").write_text(f"#!{sys.executable}\n{_SSHPASS}")
        (self.bin / "sshpass").chmod(0o755)
        self.lease = self.tmp / "lease"

    def run(self, *args, **env):
        e = {"PATH": f"{self.bin}:/usr/bin:/bin", "HOME": str(self.tmp), "FAKE_DIR": str(self.tmp),
             "NIC_STANDARD_URL": f"file://{self.mirror}", "NIC_STANDARD_CACHE": str(self.tmp / "dev1-cache"),
             "RIG_LEASE_DIR": str(self.lease), "CAMERA_BOX_RIG_HEARTBEAT": str(self.tmp / "heartbeat"),
             "TMPDIR": str(self.tmp), **env}
        return subprocess.run([str(self.root / "scripts" / "cambox-nic-standard-apply.sh"), *args], env=e,
                              capture_output=True, text=True, timeout=180)

    def calls(self):
        p = self.tmp / "calls"
        return p.read_text().splitlines() if p.exists() else []

    def leftovers(self):
        return list(self.tmp.glob("nic-standard-apply.*")) + list((self.tmp / "camtmp").iterdir())


def test_apply_dials_the_venue_address_stages_runs_and_removes_the_stage(tmp_path):
    c = Cli(tmp_path)
    r = c.run("--apply", "--force-live", "--box", "CAM7")
    assert r.returncode == 0, r.stdout + r.stderr
    tag = F.pin_value("DSTACK_NIC_STANDARD_TAG")
    assert f"== cam7 (10.76.9.67): dstack's NIC standard {tag}, camera-box HEAD " in r.stdout
    assert f"RESULT: cam7 reads dstack's NIC standard {tag}, read back. Grade it: scripts/verify-device.sh CAM7 (check (bd))." in r.stdout
    cmds = [ln.rsplit("root@10.76.9.67 ", 1)[1] for ln in c.calls()]
    assert cmds == ["true", "mktemp -d /tmp/nic-standard-stage.XXXXXX", f"tar -xz -C '{STAGE}'", "bash -s",
                    f"rm -rf -- '{STAGE}'"], cmds
    assert (tmp_path / "session").read_text() == "leader", "the program's ssh runs in its own session"
    assert c.box.root() == "ro" and c.box.nics()["enp1s0"]["eee"] == "disabled"
    assert "WARNING: dstack's setter may renegotiate or reset an UP onboard link of cam7" in r.stdout
    assert "WARNING: --force-live" in r.stderr and c.leftovers() == []


def test_plan_runs_the_dry_run_takes_no_lease_and_writes_nothing(tmp_path):
    c = Cli(tmp_path)
    hold = _hold_lease(c)
    r = c.run("--plan", "--box", "cam7")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "  dstack (dry run): " in r.stdout and "RESULT: plan only on cam7, nothing was written on its root" in r.stdout
    assert c.box.installed() == [] and c.box.sets() == [] and c.leftovers() == []
    assert hold.returncode == 0


@pytest.mark.parametrize("rel, tail", [
    ("nic-standard.sh", "\nnic_standard_cambox_install() { echo UNCOMMITTED; return 1; }\n"),
    ("cambox-nic-standard-live.sh", "\ncambox_nic_standard_program() { echo 'echo UNCOMMITTED; exit 1'; }\n"),
    ("ro-window.sh", "\nro_window_close_cmds() { echo 'echo UNCOMMITTED;'; }\n"),
])
def test_the_stage_and_the_program_carry_the_committed_bytes_only(tmp_path, rel, tail):
    c = Cli(tmp_path)
    lib = c.root / "scripts" / "lib" / rel
    lib.write_text(lib.read_text() + tail)
    r = c.run("--apply", "--force-live", "--box", "cam7")
    assert r.returncode == 0 and "UNCOMMITTED" not in r.stdout + r.stderr, r.stdout + r.stderr


def test_an_unreachable_camera_is_refused_and_nothing_is_touched(tmp_path):
    c = Cli(tmp_path)
    r = c.run("--apply", "--force-live", "--box", "cam7", FAKE_UNREACHABLE="1")
    assert r.returncode == 1 and "cam7 (10.76.9.67) is unreachable over ssh -- nothing was touched" in r.stderr
    assert [ln.rsplit(" ", 1)[1] for ln in c.calls()] == ["true"] and c.leftovers() == []


@pytest.mark.parametrize("answer", ["/root/elsewhere", "/tmp/nic-standard-stage.a'b;cd", "/tmp/nic-standard-stage.Ab12C",
                                    "/tmp/nic-standard-stage.Ab12Cd/x", "/tmp/nic-standard-stage.Ab12C\u00e9"])
def test_a_strange_stage_answer_is_refused_before_any_copy(tmp_path, answer):
    c = Cli(tmp_path)
    r = c.run("--apply", "--force-live", "--box", "cam7", FAKE_STAGE=answer, LC_ALL="C.UTF-8")
    assert r.returncode == 1 and "for its stage directory" in r.stderr, r.stderr
    assert not any("tar -xz" in ln or ln.endswith("bash -s") or "rm -rf" in ln for ln in c.calls())


def test_a_failed_program_is_reported_and_the_stage_is_still_removed(tmp_path):
    c = Cli(tmp_path)
    env = json.loads((tmp_path / "box-env.json").read_text())
    env["FAKE_RO_FAIL"] = "1"
    (tmp_path / "box-env.json").write_text(json.dumps(env))
    r = c.run("--apply", "--force-live", "--box", "cam7")
    assert r.returncode == 1, r.stdout + r.stderr
    assert "cam7's root is NOT read-only" in r.stderr and "RESULT: FAILED on cam7" in r.stderr
    assert c.calls()[-1].endswith(f"rm -rf -- '{STAGE}'") and c.leftovers() == []
    assert c.box.sets() == []


def test_a_dropped_session_names_the_run_log_on_the_camera(tmp_path):
    c = Cli(tmp_path)
    r = c.run("--apply", "--force-live", "--box", "cam7", FAKE_SESSION_RC="255", CAMBOX_LIVE_LOST_WAIT_S="0")
    assert r.returncode == 1, r.stdout + r.stderr
    assert "RESULT: the ssh session to cam7 ended (rc 255" in r.stderr
    assert "/run/nic-standard-apply.<pid>.log" in r.stderr and "verify-device.sh CAM7" in r.stderr


def _hold_lease(c):
    return subprocess.run(["/bin/bash", "-c", f'set -euo pipefail\n. "{c.root}/scripts/lib/rig-heartbeat.sh"\n'
                           'rig_lease_acquire restreamer run1 "" job "$(date -u -d "+900 seconds" +%Y-%m-%dT%H:%M:%SZ)" 5400'],
                          env={"PATH": "/usr/bin:/bin", "RIG_LEASE_DIR": str(c.lease), "HOME": str(c.tmp)},
                          capture_output=True, text=True, timeout=60)


def _busy_guard(c):
    fake = c.tmp / "phase2"
    fake.mkdir()
    (fake / "obs_phase2.py").write_text("import json\nprint(json.dumps({'busy': False, 'diagnostics': []}))\n")
    return str(fake)


@pytest.mark.parametrize("ro_fail, rc", [("", 0), ("1", 1)])
def test_apply_takes_the_rig_lease_and_frees_it_on_every_exit(tmp_path, ro_fail, rc):
    c = Cli(tmp_path)
    env = json.loads((tmp_path / "box-env.json").read_text())
    env["FAKE_RO_FAIL"] = ro_fail
    (tmp_path / "box-env.json").write_text(json.dumps(env))
    r = c.run("--apply", "--box", "cam7", CAMBOX_NIC_STANDARD_OBS_PHASE2_DIR=_busy_guard(c))
    assert r.returncode == rc, r.stdout + r.stderr
    assert "[rig-lease] " in r.stdout and "as camera-box-nic-standard-apply#nic-standard-apply-" in r.stdout
    assert not c.lease.exists() or list(c.lease.iterdir()) == [], list(c.lease.iterdir())
    assert c.leftovers() == []


def test_apply_takes_the_rig_lease_and_refuses_a_held_one_before_dialing(tmp_path):
    c = Cli(tmp_path)
    assert _hold_lease(c).returncode == 0
    r = c.run("--apply", "--box", "cam7")
    assert r.returncode == 1 and "the rig lease is held" in r.stderr and "restreamer#run1" in r.stderr, r.stderr
    assert c.calls() == [] and c.leftovers() == []


@pytest.mark.parametrize("bad", [["--plan"], ["--box", "cam7"], ["--plan", "--apply", "--box", "cam7"],
                                 ["--plan", "--box", "cam9"], ["--plan", "--box", "cam7", "--ip", "strih.lan"],
                                 ["--plan", "--box", "cam7", "--box", "cam6"]])
def test_usage_errors_exit_2_before_dialing(tmp_path, bad):
    c = Cli(tmp_path)
    assert c.run(*bad).returncode == 2 and c.calls() == []


def test_ip_overrides_the_venue_address(tmp_path):
    c = Cli(tmp_path)
    r = c.run("--plan", "--box", "cam7", "--ip", "192.0.2.7")
    assert r.returncode == 0 and all("root@192.0.2.7 " in ln for ln in c.calls()), r.stdout + r.stderr


def test_a_tree_that_is_not_a_checkout_is_refused(tmp_path):
    c = Cli(tmp_path)
    shutil.rmtree(c.root / ".git")
    r = c.run("--plan", "--box", "cam7")
    assert r.returncode == 2 and "no git checkout" in r.stderr and c.calls() == []


def test_the_intercom_deploy_and_this_cli_share_one_dial_guard_and_session():
    for name in ("cambox-intercom-deploy.sh", "cambox-nic-standard-apply.sh"):
        s = "\n".join(ln for ln in (F.REPO / "scripts" / name).read_text().splitlines()
                      if not ln.lstrip().startswith("#"))
        for used in ('. "$HERE/lib/cambox-live-target.sh"', "cambox_venue_dial", "cambox_live_guard_take",
                     "cambox_live_session_init", "cambox_live_stage_make ", "cambox_live_run_program "):
            assert used in s, (name, used)
        for copied in ("rig_lease_acquire", "dantesync_fleet_venue_camera_rows", "setsid -w sshpass", "mktemp -d /tmp/",
                       "rig_lease_release", "SSH_OPTS=", "trap cleanup"):
            assert copied not in s, (name, copied)
    assert os.access(F.REPO / "scripts" / "cambox-nic-standard-apply.sh", os.X_OK)
