"""Issue 1602 step 4 -- installing the machine service `mediabox-status` on every kind of media box.

Every box fact declared the service, no box ran it and nothing noticed. The real programs run here on the
issue-1407 fake read-only box (a stub-only PATH, one root state), the real grader on what the real gather
prints; the box's filesystem is a temp root (MEDIABOX_STATUS_ROOT).
"""
import json
import os
import re
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest
import ro_window_fakes_1407 as fk

REPO = Path(__file__).resolve().parents[2]
SCRIPTS = REPO / "scripts"
sys.path.insert(0, str(SCRIPTS))
import mediabox_manifest as mm  # noqa: E402

LIB = SCRIPTS / "lib" / "mediabox-status.sh"
CLI = SCRIPTS / "mediabox-status-deploy.sh"
GRADE = SCRIPTS / "mediabox_status_grade.py"
HOOK = "etc/NetworkManager/dispatcher.d/62-mediabox-dante-lease"
UNIT = "mediabox-status.service"
TOOLS = ("od", "env", "head", "mkdir", "cp", "chmod", "stat", "cmp", "cut", "hostname", "tar", "ln", "touch", "setsid", "true", "tee")
BESIEDKA = "mediabox-besiedka-snv"
DHCP_BOX = "stream-pp"  # its Dante leg is dhcp:10.77.7.0/24


def _stub(box, name, body):
    p = box["stub"] / name
    p.unlink(missing_ok=True)
    p.write_text(body)
    p.chmod(0o755)


# What the shared fake does not model: LoadState=masked, and a crash-looping (auto-restart) unit.
SYSTEMCTL = r"""#!/bin/bash
u="${!#}"
case " $* " in
  *" LoadState "*) [ ! -f "$FAKE_STATE/masked-$u" ] || { echo masked; exit 0; } ;;
  *" ActiveState "*) [ ! -f "$FAKE_STATE/looping-$u" ] || { echo activating; exit 0; } ;;
  *" is-active "*) [ ! -f "$FAKE_STATE/looping-$u" ] || { echo activating; exit 3; } ;;
  *" stop "* | *" start "*) rm -f "$FAKE_STATE/looping-$u" ;;
esac
exec "$FAKE_STATE/systemctl.real" "$@"
"""


def _box(tmp_path, root="ro"):
    box = fk.make_box(tmp_path, root)
    shutil.move(box["stub"] / "systemctl", box["state"] / "systemctl.real")
    _stub(box, "systemctl", SYSTEMCTL)
    (box["state"] / "active-dsync.service").write_text("active\n")
    for t in TOOLS:
        (box["stub"] / t).unlink(missing_ok=True)
        (box["stub"] / t).symlink_to(shutil.which(t, path="/usr/bin:/bin"))
    (box["stub"] / "python3").symlink_to(sys.executable)
    _stub(box, "id", "#!/bin/bash\necho 0\n")
    _stub(box, "uname", "#!/bin/bash\necho x86_64\n")
    _stub(box, "getent", '#!/bin/bash\n[ "$2" != mediabox-status ] || [ -f "$FAKE_STATE/user-$2" ] || exit 2\n'
                         'echo "$2:x:1000:1000::/home/$2:/bin/bash"\n')
    _stub(box, "systemd-sysusers", '#!/bin/bash\necho "systemd-sysusers $*" >>"$FAKE_STATE/log"\n'
                                   '[ -z "${FAKE_SYSUSERS_FAIL:-}" ] || exit 1\n'
                                   'while read -r t n _; do [ "$t" != u ] || touch "$FAKE_STATE/user-$n"; done <"$1"\n')
    _stub(box, "ip", '#!/bin/bash\ncat "$FAKE_STATE/ip.json" 2>/dev/null || echo "[]"\n')
    # the API answers only while the unit runs
    _stub(box, "curl", '#!/bin/bash\necho "curl $*" >>"$FAKE_STATE/log"\n'
                       '[ -f "$FAKE_STATE/active-mediabox-status.service" ] && exec cat "$FAKE_STATE/api.json"\nexit 7\n')
    box["root"] = tmp_path / "root"
    box["root"].mkdir()
    # issue 1614: the installed rig-awake is the real one; the box's /sys is this fake one
    (box["state"] / "sys").mkdir()
    # issue 1615: the real power-cut runs on this box's own fstab, boot menu and kernel files
    for d in ("etc/default", "boot/grub", "proc/sys/kernel", "dev"):
        (box["root"] / d).mkdir(parents=True)
    (box["root"] / "etc/fstab").write_text("UUID=1 / ext4 ro 0 1\nUUID=A-B /boot/efi vfat umask=0077 0 1\n")
    (box["root"] / "proc/sys/kernel/panic").write_text("10\n")
    _stub(box, "update-grub", '#!/bin/bash\necho update-grub >>"$FAKE_STATE/log"\n[ -z "${FAKE_GRUB_FAIL:-}" ] || exit 1\n'
                              'echo "linux fsck.repair=yes panic=10" >"$POWER_CUT_ROOT/boot/grub/grub.cfg"\n')
    (box["stub"] / "findmnt").rename(box["stub"] / "findmnt-root")
    _stub(box, "findmnt", '#!/bin/bash\ncase "$*" in *boot/efi*) echo ro,relatime ;; *) exec findmnt-root "$@" ;; esac\n')
    return box


def _untouched(box):
    """Only the files every fake box starts with: no install wrote anything."""
    files = {str(p.relative_to(box["root"])) for p in box["root"].rglob("*") if p.is_file()}
    return files == {"etc/fstab", "proc/sys/kernel/panic"} and "ro,nofail" not in (box["root"] / "etc/fstab").read_text()


def _bin(tmp_path, text="one"):
    p = tmp_path / f"bin-{text}"
    p.write_bytes(b"\x7fELF" + text.encode())
    return p


def _sh(script, *args, env=None):
    e = {"PATH": "/usr/bin:/bin", "HOME": "/nonexistent", "LC_ALL": "C.UTF-8", **(env or {})}
    return subprocess.run(["bash", "-c", f'set -euo pipefail; . "{LIB}"\n' + script, "h", *map(str, args)],
                          capture_output=True, text=True, env=e, timeout=60)


def _stage(tmp_path, name, binary=None, source="ci-run 7 main abc"):
    st = tmp_path / f"stage-{len(list(tmp_path.glob('stage-*')))}"
    st.mkdir()
    r = _sh('mediabox_status_stage "$1" "$2" "$3" "$4" "$5"', REPO, name, binary or _bin(tmp_path), source, st)
    assert r.returncode == 0, r.stderr
    return st


def _install(box, stage, **fake):
    r = _sh('mediabox_status_program "$1"', stage)
    assert r.returncode == 0, r.stderr
    return fk.run_text(box, r.stdout, strict="", MEDIABOX_STATUS_ROOT=str(box["root"]),
                       MEDIABOX_LOG_DIR=str(box["state"]), **fake)


def _facts(name):
    services, boxes = mm.load_facts(SCRIPTS)
    return mm.manifest(name, services, boxes), mm.identity(name, boxes)


def _api(name, **over):
    man, ident = _facts(name)
    doc = {"app": "machine", "version": "0.1.0", "run_id": "r", "health": "ok", "problems": [], "contract": 2,
           "machine": {"name": ident["name"], "addresses": ident["addresses"]}, "state": "on", "switchable": False,
           "services": [{"id": s["id"], "app": s["app"]} for s in man["services"]]}
    doc.update(over)
    return doc


def _rows(box, name, want_sha="", **fake):
    """The real gather on the fake box, graded by the real grader."""
    g = _sh('mediabox_status_gather_snippet "$1" "$2" 5', REPO, name)
    assert g.returncode == 0, g.stderr
    b = fk.run_text(box, g.stdout, strict="", MEDIABOX_STATUS_ROOT=str(box["root"]), **fake)
    assert b.returncode == 0, b.stderr
    r = _sh('mediabox_status_rows "$1" "$2" "$3" "$4"', REPO, name, b.stdout, want_sha)
    assert r.returncode == 0, r.stderr
    return [tuple(line.split("|", 1)) for line in r.stdout.splitlines()]


def _fails(rows):
    return [t for s, t in rows if s == "FAIL"]


def _installed(tmp_path, name, root="rw"):
    box = _box(tmp_path, root)
    (box["state"] / "api.json").write_text(json.dumps(_api(name)))
    r = _install(box, _stage(tmp_path, name))
    assert r.returncode == 0, r.stdout + r.stderr
    (box["state"] / "log").write_text("")
    return box


# --- the install ------------------------------------------------------------------------------------

def test_a_camera_box_gets_one_rw_window_and_the_start_after_its_close(tmp_path):
    box = _box(tmp_path)
    r = _install(box, _stage(tmp_path, "cam5"))
    assert r.returncode == 0, r.stdout + r.stderr
    lines = fk.log(box)
    rw, enable = fk.index(lines, "mount -o remount,rw"), fk.index(lines, f"systemctl enable {UNIT}")
    ro, start = fk.index(lines, "mount -o remount,ro"), fk.index(lines, f"systemctl start {UNIT}")
    assert rw < enable < ro < start
    assert sum("remount,rw" in x for x in lines) == 1
    assert fk.root(box) == "ro" and fk.starts_on_rw(lines) == []
    root = box["root"]
    assert (root / "usr/local/bin/mediabox-status").read_bytes() == b"\x7fELFone"
    assert stat.S_IMODE((root / "usr/local/bin/mediabox-status").stat().st_mode) == 0o755
    assert (root / "etc/systemd/system" / UNIT).read_text() == (REPO / "systemd" / UNIT).read_text()
    man, ident = _facts("cam5")
    assert json.loads((root / "etc/mediabox/machine.json").read_text()) == ident
    assert json.loads((root / "etc/mediabox/services.json").read_text()) == man
    assert stat.S_IMODE((root / "etc/mediabox/machine.json").stat().st_mode) == 0o644, "the services read it unprivileged"
    assert "source=ci-run 7 main abc\n" in (root / "etc/mediabox/mediabox-status.release").read_text()
    assert not (root / HOOK).exists(), "no DHCP Dante leg on a camera box"
    assert [p.name for p in root.rglob("*.new")] == []


def test_an_unchanged_box_is_not_opened_written_or_restarted(tmp_path):
    box = _installed(tmp_path, "cam5", root="ro")
    r = _install(box, _stage(tmp_path, "cam5", source="ci-run 8 main def"))
    assert r.returncode == 0 and "RESULT-BOX: changed=none" in r.stdout, r.stdout + r.stderr
    assert not [x for x in fk.log(box) if x.startswith(("mount", "systemctl stop", "systemctl start", "systemctl enable"))]


def test_only_the_changed_file_is_written_and_the_running_binary_is_stopped_first(tmp_path):
    box = _installed(tmp_path, "cam5", root="ro")
    r = _install(box, _stage(tmp_path, "cam5", _bin(tmp_path, "two")))
    assert "RESULT-BOX: changed=mediabox-status mediabox-status.release\n" in r.stdout, r.stdout + r.stderr
    lines = fk.log(box)
    # a replaced running binary would keep the read-only root open
    assert fk.index(lines, f"systemctl stop {UNIT}") < fk.index(lines, "mount -o remount,rw")
    (box["root"] / "etc/mediabox/services.json").write_text("{}")
    r = _install(box, _stage(tmp_path, "cam5", _bin(tmp_path, "two")))
    assert "RESULT-BOX: changed=services.json\n" in r.stdout, r.stdout + r.stderr


def test_the_units_user_is_created_inside_the_window_before_the_start(tmp_path):
    """15.12.2026, every box: dbus-daemon closes the connection of a DynamicUser, so the agent read no unit at all."""
    box = _box(tmp_path)
    r = _install(box, _stage(tmp_path, "cam5"))
    assert r.returncode == 0, r.stdout + r.stderr
    lines = fk.log(box)
    made = fk.index(lines, "systemd-sysusers")
    assert fk.index(lines, "mount -o remount,rw") < made < fk.index(lines, "mount -o remount,ro")
    assert made < fk.index(lines, f"systemctl start {UNIT}")
    (box["state"] / "user-mediabox-status").unlink()   # the file is there, the user is gone
    r = _install(box, _stage(tmp_path, "cam5"))
    assert r.returncode == 0 and "changed=user" in r.stdout, r.stdout + r.stderr


def test_a_user_that_cannot_be_created_fails_by_name_and_closes_the_root(tmp_path):
    box = _box(tmp_path)
    r = _install(box, _stage(tmp_path, "cam5"), FAKE_SYSUSERS_FAIL="1")
    assert r.returncode != 0 and "the user mediabox-status" in r.stderr, r.stdout + r.stderr
    assert fk.root(box) == "ro"


def test_the_unit_runs_as_the_user_the_sysusers_file_names():
    unit = (REPO / "systemd" / "mediabox-status.service").read_text().splitlines()
    users = [ln.split()[1] for ln in (REPO / "systemd" / "mediabox-status.sysusers").read_text().splitlines()
             if ln.startswith("u ")]
    assert users == ["mediabox-status"] and "User=mediabox-status" in unit
    assert not [ln for ln in unit if ln.startswith("DynamicUser=")]


def test_a_writable_root_is_never_remounted(tmp_path):
    box = _box(tmp_path, "rw")
    r = _install(box, _stage(tmp_path, BESIEDKA))
    assert r.returncode == 0, r.stdout + r.stderr
    assert not [x for x in fk.log(box) if x.startswith("mount")]
    assert (box["state"] / f"active-{UNIT}").exists()


def test_a_stopped_but_unchanged_service_is_only_started(tmp_path):
    box = _installed(tmp_path, "cam5", root="ro")
    (box["state"] / f"active-{UNIT}").unlink()
    r = _install(box, _stage(tmp_path, "cam5"))
    assert "changed=started" in r.stdout
    assert not [x for x in fk.log(box) if x.startswith("mount")]


def test_a_busy_root_fails_by_name_and_starts_nothing(tmp_path):
    box = _box(tmp_path)
    r = _install(box, _stage(tmp_path, "cam5"), FAKE_RO_FAIL="1")
    assert r.returncode == 1
    assert "root is NOT read-only" in r.stderr and "mediabox-status was NOT started" in r.stderr
    assert fk.starts(fk.log(box)) == []


def test_a_refused_window_leaves_the_old_service_running(tmp_path):
    box = _installed(tmp_path, "cam5", root="ro")
    r = _install(box, _stage(tmp_path, "cam5", _bin(tmp_path, "two")), FAKE_RW_FAIL="1")
    assert r.returncode == 1 and "nothing was changed" in r.stderr
    assert (box["state"] / f"active-{UNIT}").exists()
    assert (box["root"] / "usr/local/bin/mediabox-status").read_bytes() == b"\x7fELFone"


def test_a_failed_write_closes_the_window_and_fails(tmp_path):
    box = _box(tmp_path)
    (box["root"] / "etc/mediabox").write_text("a file where the directory goes")
    r = _install(box, _stage(tmp_path, "cam5"))
    assert r.returncode == 1 and "the install failed" in r.stderr, r.stdout + r.stderr
    assert fk.root(box) == "ro" and fk.starts(fk.log(box)) == []


def test_a_masked_unit_and_an_unreadable_root_mode_are_refused_before_any_write(tmp_path):
    box = _box(tmp_path)
    st = _stage(tmp_path, "cam5")
    r = _install(box, st, FAKE_FINDMNT_EMPTY="1")
    assert r.returncode == 1 and "nothing was changed" in r.stderr and _untouched(box)
    d = box["root"] / "etc/systemd/system"
    d.mkdir(parents=True)
    (d / UNIT).symlink_to("/dev/null")
    r = _install(box, st)
    assert r.returncode == 1 and "masked" in r.stderr and not (box["root"] / "usr").exists()


def test_a_stage_refuses_what_is_no_linux_binary_and_a_box_without_a_fact(tmp_path):
    txt = tmp_path / "page.html"
    txt.write_text("<html>")
    st = tmp_path / "stage-x"
    st.mkdir()
    r = _sh('mediabox_status_stage "$1" cam5 "$2" s "$3"', REPO, txt, st)
    assert r.returncode == 1 and "no Linux binary" in r.stderr
    r = _sh('mediabox_status_stage "$1" cam99 "$2" s "$3"', REPO, _bin(tmp_path), st)
    assert r.returncode == 1 and "cam99" in r.stderr


# --- the leased Dante address -------------------------------------------------------------------------

def _lease(box, *addrs):
    links = [{"ifname": "eno1.70", "addr_info": [{"family": "inet", "local": a} for a in addrs]}]
    (box["state"] / "ip.json").write_text(json.dumps(links))


def _machine(box):
    return json.loads((box["root"] / "etc/mediabox/machine.json").read_text())


def _hook(box, *args):
    return subprocess.run([sys.executable, str(box["root"] / HOOK), *args], capture_output=True, text=True, timeout=30,
                          env=fk.box_env(box, MEDIABOX_STATUS_ROOT=str(box["root"])))


def test_the_lease_goes_into_the_identity_at_install_and_on_every_new_lease(tmp_path):
    box = _box(tmp_path, "rw")
    _lease(box, "192.0.2.5", "10.77.7.115")
    assert _install(box, _stage(tmp_path, DHCP_BOX)).returncode == 0
    lan = _facts(DHCP_BOX)[1]["addresses"]
    assert _machine(box)["addresses"] == [*lan, "10.77.7.115"] and _machine(box)["dante_address"] == "10.77.7.115"
    _lease(box, "10.77.7.116")
    assert _hook(box, "eno1.70", "down").returncode == 0
    assert _machine(box)["dante_address"] == "10.77.7.115", "only a lease event rewrites it"
    r = _hook(box, "eno1.70", "dhcp4-change")
    assert r.returncode == 0, r.stderr
    assert _machine(box)["addresses"] == [*lan, "10.77.7.116"] and _machine(box)["dante_address"] == "10.77.7.116"
    assert stat.S_IMODE((box["root"] / "etc/mediabox/machine.json").stat().st_mode) == 0o644
    _lease(box)
    assert _hook(box, "eno1.70", "up").returncode == 0 and _machine(box)["dante_address"] == "10.77.7.116"


def test_a_lease_is_no_change_and_survives_a_rewrite(tmp_path):
    box = _box(tmp_path, "rw")
    _lease(box, "10.77.7.115")
    _install(box, _stage(tmp_path, DHCP_BOX))
    r = _install(box, _stage(tmp_path, DHCP_BOX))
    assert "changed=none" in r.stdout, r.stdout + r.stderr
    broken = {**_machine(box), "venue": "elsewhere"}
    (box["root"] / "etc/mediabox/machine.json").write_text(json.dumps(broken))
    r = _install(box, _stage(tmp_path, DHCP_BOX))
    assert "changed=machine.json" in r.stdout and _machine(box)["dante_address"] == "10.77.7.115"


def test_the_hook_is_staged_exactly_where_the_dante_leg_is_dhcp(tmp_path):
    _, boxes = mm.load_facts(SCRIPTS)
    for name, b in sorted(boxes.items()):
        staged = (_stage(tmp_path, name) / "62-mediabox-dante-lease")
        assert staged.exists() == (b["dante_ip"] == "dhcp"), name
        if staged.exists():
            assert "__DANTE_NET__" not in staged.read_text()


# --- the ssh goes away in the middle (release 1.8.35 review) ---------------------------------------------

def test_a_lost_ssh_never_leaves_the_root_writable(tmp_path):
    """Nobody reads the program's output any more: the first line inside the rw window used to kill it there."""
    box = _box(tmp_path)
    real = box["state"] / "systemctl.real2"
    shutil.copy(box["stub"] / "systemctl", real)
    real.chmod(0o755)
    _stub(box, "systemctl", f'#!/bin/bash\ncase "$*" in *enable*) echo "Created symlink" || exit 1; echo again >&2 || exit 1 ;; esac\n'
                            f'exec "{real}" "$@"\n')
    prog = _sh('mediabox_status_program "$1"', _stage(tmp_path, "cam5")).stdout
    r, w = os.pipe()
    os.close(r)
    p = subprocess.run(["/bin/bash", "-c", prog], stdout=w, stderr=w, stdin=subprocess.DEVNULL, timeout=60,
                       env=fk.box_env(box, MEDIABOX_STATUS_ROOT=str(box["root"]), MEDIABOX_LOG_DIR=str(box["state"])))
    os.close(w)
    assert any("remount,rw" in x for x in fk.log(box)), "the window was opened"
    assert fk.root(box) == "ro", fk.log(box)
    assert (box["state"] / f"active-{UNIT}").exists() and p.returncode == 0, (p.returncode, fk.log(box))
    logs = list(box["state"].glob("mediabox-status-install.*.log"))
    assert len(logs) == 1 and "RESULT-BOX: changed=" in logs[0].read_text(), "the outcome is kept on the box"


def test_a_dropped_ssh_keeps_the_stage_the_program_still_reads(tmp_path):
    box = _box(tmp_path)
    r, ssh = _cli(tmp_path, box, "--apply", "--box", "cam5", "--binary", _bin(tmp_path), "--force-live",
                  SSH_DROP_PROGRAM="1")
    assert r.returncode == 1 and "connection was lost" in r.stderr, r.stdout + r.stderr
    stage = re.search(r"bash (/tmp/mediabox-status\.\w+)/program\.sh", ssh).group(1)
    try:
        assert "rm -rf" not in ssh and Path(stage).exists()
    finally:
        shutil.rmtree(stage, ignore_errors=True)


@pytest.mark.parametrize("sig", ["HUP", "INT", "TERM"])
def test_no_signal_ends_the_cli_while_the_program_runs(tmp_path, sig):
    text = CLI.read_text()
    held = text.split("bash $REMOTE/program.sh", 1)[0].rsplit("trap '' ", 1)[1].splitlines()[0].split()
    assert sig in held


def test_a_stale_lease_hook_fails_by_name(tmp_path):
    box = _installed(tmp_path, DHCP_BOX)
    assert not [t for t in _fails(_rows(box, DHCP_BOX)) if "lease hook" in t]
    hook = box["root"] / HOOK
    hook.write_text(hook.read_text().replace("10.77.7.0/24", "10.99.0.0/24"))
    assert [t for t in _fails(_rows(box, DHCP_BOX)) if "lease hook" in t]


# --- the read-back --------------------------------------------------------------------------------------

@pytest.mark.parametrize("name", ["cam5", "strih-snv", DHCP_BOX, BESIEDKA])
def test_an_installed_box_of_every_kind_reads_back_without_a_fail(tmp_path, name):
    box = _box(tmp_path, "rw")
    _lease(box, "10.77.7.115")
    (box["state"] / "api.json").write_text(json.dumps(_api(name)))
    assert _install(box, _stage(tmp_path, name)).returncode == 0
    d = box["root"] / "home/newlevel/.config/systemd/user"
    d.mkdir(parents=True)
    for unit in ("strih-obs.service", "vswitcher-server.service", "vswitcher.target",   # issue 1656: strih-snv has both
                 "streamer-engine.service", "streamer-server.service"):   # issue 1759: stream-pp too
        (d / unit).write_text("[Unit]\n")
    rows = _rows(box, name)
    assert _fails(rows) == []
    assert any("every declared service is installed" in t for s, t in rows if s == "OK")
    ip = _facts(name)[1]["addresses"][0]
    assert any(f"http://{ip}:8893/api/status" in x for x in fk.log(box)), "read on the LAN address, never the loopback"


def test_a_declared_service_that_is_not_installed_fails_by_name(tmp_path):
    """The gap of 14.-15.12.2026: mediabox-besiedka-snv declared dsync and had none."""
    box = _installed(tmp_path, BESIEDKA)
    fails = _fails(_rows(box, BESIEDKA, FAKE_NOT_LOADED_UNITS="dsync"))
    assert len(fails) == 1 and "declares dsync" in fails[0] and "dsync.service is not installed" in fails[0]


def test_a_missing_user_unit_fails_by_name(tmp_path):
    box = _installed(tmp_path, "stream-snv")
    fails = _fails(_rows(box, "stream-snv"))
    assert len(fails) == 3 and "declares obs" in fails[0] and "strih-obs.service is not installed" in fails[0]
    assert "streamer-engine.service is not installed" in fails[1] and "streamer-server.service is not installed" in fails[2]


def test_a_box_without_the_agent_fails_by_name(tmp_path):
    box = _box(tmp_path, "rw")
    fails = _fails(_rows(box, "cam5", FAKE_NOT_LOADED_UNITS="mediabox-status"))
    text = "\n".join(fails)
    assert "declares mediabox-status, but /usr/local/bin/mediabox-status is not installed" in text
    assert "its unit mediabox-status.service is not installed" in text and "does not answer" in text


@pytest.mark.parametrize("over,want", [
    ({"contract": 1}, "contract 1"),
    ({"machine": None}, "names machine None"),
    ({"machine": {"name": "cam6", "addresses": ["10.77.9.65"]}}, "names machine cam6, want cam5"),
    ({"machine": {"name": "cam5", "addresses": []}}, "lacks the address 10.77.9.65"),
    ({"machine": {"name": "cam5", "addresses": ["10.77.9.65", "10.77.9.99"]}}, "the facts do not have: 10.77.9.99"),
    ({"services": [{"id": "camera-box"}]}, "does not list the declared service dsync"),
    ({"health": "bad", "problems": ["no manifest"]}, "health bad"),
])
def test_a_wrong_status_fails(tmp_path, over, want):
    box = _installed(tmp_path, "cam5")
    (box["state"] / "api.json").write_text(json.dumps(_api("cam5", **over)))
    assert want in "\n".join(_fails(_rows(box, "cam5")))


def test_an_agent_that_cannot_ask_systemd_fails(tmp_path):
    box = _installed(tmp_path, "cam5")
    said = ("dsync: cannot read dsync.service: systemctl show -p LoadState,ActiveState,UnitFileState dsync.service: "
            "rc=1 Failed to get properties: Transport endpoint is not connected")
    (box["state"] / "api.json").write_text(json.dumps(_api("cam5", health="warn", problems=[said])))
    fails = _fails(_rows(box, "cam5"))
    assert len(fails) == 1 and "cannot read dsync.service" in fails[0], fails


def test_the_boxs_own_warnings_are_notes(tmp_path):
    box = _installed(tmp_path, "cam5")
    (box["state"] / "api.json").write_text(json.dumps(_api("cam5", health="warn", problems=["intercom-cambox: x|y"])))
    rows = _rows(box, "cam5")
    assert _fails(rows) == [] and ("NOTE", "the box says: intercom-cambox: x?y") in rows


def test_drifted_files_and_another_binary_fail(tmp_path):
    box = _installed(tmp_path, "cam5")
    root = box["root"]
    assert "not the deployed" in "\n".join(_fails(_rows(box, "cam5", want_sha="0" * 64)))
    (root / "usr/local/bin/mediabox-status").write_bytes(b"\x7fELFhand")
    (root / "etc/mediabox/machine.json").write_text('{"name": "cam5"}')
    (root / "etc/mediabox/services.json").write_text("{}")
    (root / "etc/systemd/system" / UNIT).write_text("[Service]\n")
    text = "\n".join(_fails(_rows(box, "cam5")))
    for want in ("is not the recorded one", "machine.json is missing or not", "services.json is missing or not",
                 "not this tree's systemd/mediabox-status.service"):
        assert want in text


# --- the binary's source -------------------------------------------------------------------------------

GH = r'''#!/bin/bash
[ -z "${FAKE_STATE:-}" ] || echo "gh $1 $2" >>"$FAKE_STATE/log"
[ "$2" != download ] || [ -z "${FAKE_NO_ARTIFACT:-}" ] || exit 1
case "$1 $2" in
  "run view") echo "$FAKE_BRANCH 0123456789abcdef0123456789abcdef01234567 CI" ;;
  "run download") while [ $# -gt 0 ]; do [ "$1" != --dir ] || printf '\177ELFgh' >"$2/mediabox-status"; shift; done ;;
  *) exit 1 ;;
esac
'''


def _gh(tmp_path, branch):
    d = tmp_path / "ghbin"
    d.mkdir(exist_ok=True)
    (d / "gh").write_text(GH)
    (d / "gh").chmod(0o755)
    return {"PATH": f"{d}:/usr/bin:/bin", "FAKE_BRANCH": branch, "GH_TOKEN": "x"}


@pytest.mark.parametrize("branch,ok", [("main", True), ("dev", True), ("lane-1602", False)])
def test_only_a_main_or_dev_build_is_fetched(tmp_path, branch, ok):
    r = _sh('mediabox_status_fetch 42 "" "$1"', tmp_path, env=_gh(tmp_path, branch))
    assert (r.returncode == 0) == ok, r.stderr
    if ok:
        assert (tmp_path / "source").read_text() == f"ci-run 42 {branch} 0123456789ab\n"
    else:
        assert "not main or dev" in r.stderr and not (tmp_path / "mediabox-status").exists()


# --- setup-device / setup-strih -------------------------------------------------------------------------

def _setup(box, name, mode, binary="", **env):
    return _sh('mediabox_status_setup "$1" "$2" "$3" "$4"', REPO, name, mode, binary,
               env={**fk.box_env(box, MEDIABOX_STATUS_ROOT=str(box["root"])), **env})


def test_setup_device_writes_and_enables_and_never_starts(tmp_path):
    box = _box(tmp_path, "rw")
    r = _setup(box, "cam5", "enable", _bin(tmp_path))
    assert r.returncode == 0, r.stdout + r.stderr
    assert fk.starts(fk.log(box)) == [] and (box["state"] / f"enabled-{UNIT}").exists()
    assert _machine(box)["name"] == "cam5"


def test_setup_strih_starts_and_a_second_run_changes_nothing(tmp_path):
    box = _box(tmp_path, "rw")
    r = _setup(box, "strih-snv", "live", _bin(tmp_path))
    assert r.returncode == 0 and (box["state"] / f"active-{UNIT}").exists(), r.stdout + r.stderr
    r = _setup(box, "strih-snv", "live")  # no gh, no token: the installed, recorded binary stays
    assert r.returncode == 0 and "changed=none" in r.stdout, r.stdout + r.stderr


def test_setup_without_any_binary_is_refused_before_a_write(tmp_path):
    box = _box(tmp_path, "rw")
    r = _setup(box, "cam5", "enable")
    assert r.returncode == 1 and "MEDIABOX_STATUS_BINARY" in r.stderr and _untouched(box)
    r = _sh("mediabox_status_setup_precheck", env=fk.box_env(box, MEDIABOX_STATUS_ROOT=str(box["root"])))
    assert r.returncode == 1


def test_setup_takes_the_ci_artifact_when_gh_is_there(tmp_path):
    box = _box(tmp_path, "rw")
    _stub(box, "gh", GH)
    r = _setup(box, "cam5", "enable", FAKE_BRANCH="main", GH_TOKEN="x", MEDIABOX_STATUS_RUN="42")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "source=ci-run 42 main" in (box["root"] / "etc/mediabox/mediabox-status.release").read_text()


def test_the_scripts_call_it_once_in_the_right_place():
    s = (SCRIPTS / "setup-device.sh").read_text()
    call = 'mediabox_status_setup "$HERE/.." "$CAMERA_NAME" enable'
    assert s.count(call) == 1 and s.index(call) < s.index("# STEP 18: Configure read-only root")
    pre = 'mediabox_status_setup_precheck "${MEDIABOX_STATUS_BINARY:-}" "$CI_RUN_ID_ARG"'
    assert s.count(pre) == 1 and s.index(pre) < s.index("\nensure_root_writable\n") < s.index("# STEP 1: Set hostname")
    s = (SCRIPTS / "setup-strih.sh").read_text()
    call = 'mediabox_status_setup "${HERE}/.." "$STRIH_FACT_BOX" live'
    assert s.index("\nmediabox_status_setup_precheck ||") < s.index("\nobs_box_apt_lock_timeout") < s.index("\nstep 1 ")
    assert s.count(call) == 1 and s.index('step "16l"') < s.index(call) < s.index("step 17 ")
    v = (SCRIPTS / "verify-strih.sh").read_text()
    assert v.count('mediabox_status_grade_here "${HERE}/.." "$STRIH_FACT_BOX"') == 1
    v = (SCRIPTS / "verify-device.sh").read_text()
    assert v.count("# (bf) the machine service (issue 1602) -- HARD FAIL") == 1
    assert len(re.findall(r"^(?:#   |  )\(bf\)", v, re.M)) == 2, "the header list and usage() both name it"


def _slice(path, start, end):
    s = path.read_text()
    a = s.index(start)
    return s[a:s.index(end, a)]


def test_verify_device_bf_fails_by_name_and_passes(tmp_path):
    body = _slice(SCRIPTS / "verify-device.sh", "# (bf) the machine service", "# (bd) dstack's NIC standard")
    pre = ('HERE="$1"; CAMERA_NAME=cam5; FAILS=0; ok() { echo "OK $1"; }; warn() { echo "WARN $1"; }\n'
           'fail() { echo "FAIL $1"; FAILS=$((FAILS + 1)); }; ssh_box() { bash -c "$1"; }\n')
    box = _installed(tmp_path, "cam5")
    env = fk.box_env(box, MEDIABOX_STATUS_ROOT=str(box["root"]))
    r = _sh(pre + body + '\necho "fails=$FAILS"', SCRIPTS, env=env)
    assert "fails=0" in r.stdout and "OK machine service:" in r.stdout, r.stdout + r.stderr
    r = _sh(pre + body + '\necho "fails=$FAILS"', SCRIPTS, env={**env, "FAKE_NOT_LOADED_UNITS": "bkshading-relay"})
    assert "fails=1" in r.stdout and "FAIL machine service: cam5 declares bkshading-relay" in r.stdout, r.stdout
    r = _sh(pre + "ssh_box() { return 255; }\n" + body + '\necho "fails=$FAILS"', SCRIPTS, env=env)
    assert "fails=1" in r.stdout and "could not read" in r.stdout, r.stdout + r.stderr


def test_verify_strih_grades_every_row_and_an_ungraded_box_is_bad(tmp_path):
    pre = ('ok() { echo "PASS $1"; }; note() { echo "NOTE $1"; }; bad() { echo "BAD $1"; }\n')
    box = _installed(tmp_path, "strih-snv")
    env = fk.box_env(box, MEDIABOX_STATUS_ROOT=str(box["root"]))
    r = _sh(pre + 'mediabox_status_grade_here "$1" strih-snv', REPO, env=env)
    assert r.returncode == 0 and "BAD (mediabox-status) strih-snv declares obs" in r.stdout, r.stdout + r.stderr
    r = _sh(pre + 'mediabox_status_grade_here "$1" nobox', REPO, env=env)
    assert r.returncode == 0 and "BAD (mediabox-status) could not be graded" in r.stdout


# --- the deploy command -----------------------------------------------------------------------------------

def _cli(tmp_path, box, *args, **env):
    """The real CLI; `sshpass -e ssh <opts> TARGET CMD` runs CMD on the fake box."""
    d = tmp_path / "dev1"
    d.mkdir(exist_ok=True)
    (d / "sshpass").write_text(
        '#!/bin/bash\nwhile [ "$#" -gt 0 ] && [[ "$1" != *@* ]]; do shift; done; [ "$#" -gt 0 ] || exit 2\necho "$1 :: ${*:2}" >>"$SSH_LOG"\nshift\n'
        '[ -z "${SSH_DOWN:-}" ] || exit 255\n'
        'case "$*" in "bash "*program.sh) [ -z "${SSH_DROP_PROGRAM:-}" ] || exit 255 ;; esac\n'
        'exec env -i PATH="$BOX_PATH" FAKE_STATE="$FAKE_STATE" HOME=/ MEDIABOX_STATUS_ROOT="$BOX_ROOT" MEDIABOX_LOG_DIR="$FAKE_STATE" RIG_AWAKE_SYS="$FAKE_STATE/sys" '
        'FAKE_NOT_LOADED_UNITS="${FAKE_NOT_LOADED_UNITS:-}" bash -c "$*"\n')
    (d / "sshpass").chmod(0o755)
    (d / "gh").write_text("#!/bin/bash\nexit 1\n")  # a lease holder's run state is never asked on GitHub
    (d / "gh").chmod(0o755)
    _stub(box, "sudo", '#!/bin/bash\nIFS= read -r pw; [ "$pw" = boxpw ] || exit 1\nshift 3\nexec "$@" </dev/null\n')
    e = {k: v for k, v in os.environ.items() if not k.startswith(("RIG_LEASE", "STRIH_", "STREAM_", "MEDIABOX_"))}
    e.update(PATH=f"{d}:{e['PATH']}", BOX_PATH=str(box["stub"]), BOX_ROOT=str(box["root"]), BOX_PW="boxpw",
             FAKE_STATE=str(box["state"]), SSH_LOG=str(tmp_path / "ssh.log"), **env)
    r = subprocess.run([str(CLI), *map(str, args)], capture_output=True, text=True, env=e, timeout=90)
    log = tmp_path / "ssh.log"
    return r, (log.read_text() if log.exists() else "")


@pytest.mark.parametrize("name,kind,target", [
    ("cam5", "camera box", "root@10.77.9.65"), ("cam7", "camera box", "root@10.76.9.67"),
    ("stream-pp", "OBS box", "newlevel@stream-pp.remote.lan"), (BESIEDKA, "display media box", "newlevel@10.77.9.27")])
def test_plan_names_the_box_and_contacts_nothing(tmp_path, name, kind, target):
    r, ssh = _cli(tmp_path, _box(tmp_path), "--plan", "--box", name, "--binary", _bin(tmp_path))
    assert r.returncode == 0, r.stdout + r.stderr
    assert f"on {name} ({kind}, {target})" in r.stdout and "was not contacted" in r.stdout and ssh == ""


def test_apply_then_verify_on_a_display_box(tmp_path):
    box = _box(tmp_path, "rw")
    (box["state"] / "api.json").write_text(json.dumps(_api(BESIEDKA)))
    r, ssh = _cli(tmp_path, box, "--apply", "--box", BESIEDKA, "--binary", _bin(tmp_path))
    assert r.returncode == 0, r.stdout + r.stderr
    assert "read back" in r.stdout and "boxpw" not in ssh + r.stdout + r.stderr
    stage = re.search(r"sudo -S -p \"\" bash (/tmp/mediabox-status\.\w+)/program\.sh", ssh).group(1)
    assert not Path(stage).exists(), "the stage is removed"
    r, _ = _cli(tmp_path, box, "--apply", "--box", BESIEDKA, "--binary", _bin(tmp_path))
    assert r.returncode == 0 and "changed=none" in r.stdout, r.stdout + r.stderr
    r, _ = _cli(tmp_path, box, "--verify", "--box", BESIEDKA)
    assert r.returncode == 0 and "FAIL" not in r.stdout + r.stderr, r.stdout + r.stderr
    r, _ = _cli(tmp_path, box, "--verify", "--box", BESIEDKA, FAKE_NOT_LOADED_UNITS="dsync")
    assert r.returncode == 1 and f"FAIL: {BESIEDKA} declares dsync" in r.stdout, r.stdout + r.stderr


def test_apply_on_a_read_only_camera_box(tmp_path):
    box = _box(tmp_path)
    (box["state"] / "api.json").write_text(json.dumps(_api("cam5")))
    r, ssh = _cli(tmp_path, box, "--apply", "--box", "cam5", "--binary", _bin(tmp_path), "--force-live")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "--force-live" in r.stderr and fk.root(box) == "ro" and "sudo" not in ssh


@pytest.mark.parametrize("name", ["cam5", "strih-snv"])
def test_a_held_rig_lease_refuses_before_the_box_is_dialed(tmp_path, name):
    lease = tmp_path / "lease" / "rig.lock"
    lease.mkdir(parents=True)
    (lease / "holder.json").write_text(json.dumps({
        "repo": "camera-box", "run_id": "e2e-1", "run_url": "", "job": "full-path-e2e",
        "acquired_at": "2099-01-01T00:00:00Z", "expected_release_at": "2099-01-01T01:00:00Z"}))
    (lease / "heartbeat").touch()  # a live holder: without it the lease is stale and gets reclaimed
    r, ssh = _cli(tmp_path, _box(tmp_path), "--apply", "--box", name, "--binary", _bin(tmp_path), RIG_LEASE_DIR=str(lease))
    out = r.stdout + r.stderr
    assert r.returncode == 1 and "refused" in r.stderr and ssh == "", out
    # refused by the lease itself, before the guard that reads the venue's live OBS
    assert "RECLAIMED" not in out and "stray-session guard" not in out, out


def test_an_unreachable_box_and_wrong_usage(tmp_path):
    box = _box(tmp_path, "rw")
    r, _ = _cli(tmp_path, box, "--apply", "--box", BESIEDKA, "--binary", _bin(tmp_path), SSH_DOWN="1")
    assert r.returncode == 1 and "nothing was touched" in r.stderr
    for args in (["--apply"], ["--plan", "--box", "cam99"], ["--plan", "--verify", "--box", "cam5"],
                 ["--plan", "--box", "cam5", "--branch", "lane-x"],
                 ["--plan", "--box", "cam5", "--run", "1", "--branch", "dev"]):
        r, ssh = _cli(tmp_path, box, *args)
        assert r.returncode == 2, (args, r.stdout, r.stderr)


def test_ci_still_publishes_the_artifact_the_lib_fetches():
    ci = (REPO / ".github/workflows/ci.yml").read_text()
    art = re.search(r'^MEDIABOX_STATUS_ARTIFACT="(.+)"$', LIB.read_text(), re.M).group(1)
    assert f"name: {art}\n          path: target/release/mediabox-status" in ci


# --- the independent review of 15.12.2026 -----------------------------------------------------------------

@pytest.mark.parametrize("state", ["active", "looping"])
def test_setup_device_stops_the_running_agent_before_it_replaces_its_binary(tmp_path, state):
    """A replaced running binary is a deleted inode on /: the remount ro then fails EBUSY."""
    box = _installed(tmp_path, "cam5")
    if state == "looping":
        (box["state"] / f"active-{UNIT}").unlink()
        (box["state"] / f"looping-{UNIT}").write_text("")
    r = _setup(box, "cam5", "enable", _bin(tmp_path, "two"))
    assert r.returncode == 0, r.stdout + r.stderr
    lines = fk.log(box)
    assert fk.index(lines, f"systemctl stop {UNIT}") < fk.index(lines, f"systemctl enable {UNIT}")
    assert fk.starts(lines) == []
    assert (box["root"] / "usr/local/bin/mediabox-status").read_bytes() == b"\x7fELFtwo"


def test_setup_device_writes_nothing_when_the_agent_does_not_stop(tmp_path):
    box = _installed(tmp_path, "cam5")
    r = _setup(box, "cam5", "enable", _bin(tmp_path, "two"), FAKE_STOP_FAIL_UNIT=UNIT)
    assert r.returncode == 1 and "systemctl stop" in r.stderr, r.stdout + r.stderr
    assert (box["root"] / "usr/local/bin/mediabox-status").read_bytes() == b"\x7fELFone"


def test_setup_device_leaves_the_agent_alone_when_the_binary_is_the_same(tmp_path):
    box = _installed(tmp_path, "cam5")
    (box["root"] / "etc/mediabox/services.json").write_text("{}")
    r = _setup(box, "cam5", "enable", _bin(tmp_path))
    assert r.returncode == 0 and "wrote services.json" in r.stdout, r.stdout + r.stderr
    assert not [x for x in fk.log(box) if x.startswith("systemctl stop")]


def test_a_crash_looping_agent_is_stopped_before_the_window(tmp_path):
    box = _installed(tmp_path, "cam5", root="ro")
    (box["state"] / f"active-{UNIT}").unlink()
    (box["state"] / f"looping-{UNIT}").write_text("")
    r = _install(box, _stage(tmp_path, "cam5", _bin(tmp_path, "two")))
    assert r.returncode == 0, r.stdout + r.stderr
    lines = fk.log(box)
    assert fk.index(lines, f"systemctl stop {UNIT}") < fk.index(lines, "mount -o remount,rw")


def test_a_first_install_stops_nothing(tmp_path):
    box = _box(tmp_path)
    r = _install(box, _stage(tmp_path, "cam5"), FAKE_NOT_LOADED_UNITS="mediabox-status")
    assert r.returncode == 0, r.stdout + r.stderr
    assert not [x for x in fk.log(box) if x.startswith("systemctl stop")]


@pytest.mark.parametrize("env,want", [({"FAKE_BRANCH": "lane-x"}, "not main or dev"),
                                      ({"FAKE_BRANCH": "main", "FAKE_NO_ARTIFACT": "1"}, "gave no")])
def test_the_precheck_refuses_a_run_that_gives_no_binary(tmp_path, env, want):
    box = _box(tmp_path, "rw")
    _stub(box, "gh", GH)
    r = _sh('mediabox_status_setup_precheck "" 42', env={**fk.box_env(box), "GH_TOKEN": "x", **env})
    assert r.returncode == 1 and want in r.stderr, r.stdout + r.stderr


def test_the_precheck_refuses_a_file_that_is_no_linux_binary(tmp_path):
    txt = tmp_path / "page.html"
    txt.write_text("<html>")
    r = _sh('mediabox_status_setup_precheck "$1"', txt)
    assert r.returncode == 1 and "no Linux binary" in r.stderr


def test_setup_installs_what_the_precheck_fetched_and_fetches_once(tmp_path):
    box = _box(tmp_path, "rw")
    _stub(box, "gh", GH)
    tmp = tmp_path / "tmp"
    tmp.mkdir()
    r = _sh('mediabox_status_setup_precheck "" 42\nrm -f "$2/gh"\nmediabox_status_setup "$1" cam5 enable "" 42',
            REPO, box["stub"], env={**fk.box_env(box, MEDIABOX_STATUS_ROOT=str(box["root"])),
                                    "FAKE_BRANCH": "main", "GH_TOKEN": "x", "TMPDIR": str(tmp)})
    assert r.returncode == 0, r.stdout + r.stderr
    assert [x for x in fk.log(box) if x.startswith("gh run download")] == ["gh run download"]
    assert "source=ci-run 42 main" in (box["root"] / "etc/mediabox/mediabox-status.release").read_text()
    assert list(tmp.iterdir()) == [], "nothing stays in /tmp"


@pytest.mark.parametrize("unit,fails", [("dsync", True), ("mediabox-status", True), ("vdisplay", False)])
def test_a_masked_unit_is_never_ok_and_fails_for_what_must_always_run(tmp_path, unit, fails):
    box = _installed(tmp_path, BESIEDKA)
    (box["state"] / f"masked-{unit}.service").write_text("")
    rows = _rows(box, BESIEDKA)
    assert [s for s, t in rows if f"its unit {unit}.service is masked" in t] == ["FAIL" if fails else "NOTE"]
    assert not [t for s, t in rows if "every declared service is installed" in t]


def test_an_unreadable_unit_is_never_ok(tmp_path):
    box = _installed(tmp_path, "stream-snv")
    home = box["root"] / "home/newlevel"
    home.mkdir(parents=True)
    home.chmod(0)
    rows = _rows(box, "stream-snv")
    home.chmod(0o755)
    assert any(s == "FAIL" and "cannot be read" in t for s, t in rows), rows
    assert not [t for s, t in rows if "every declared service is installed" in t]


@pytest.mark.parametrize("state", ["inactive", "activating"])
def test_a_declared_dsync_that_does_not_run_fails(tmp_path, state):
    box = _installed(tmp_path, BESIEDKA)
    (box["state"] / "active-dsync.service").unlink()
    if state == "activating":
        (box["state"] / "looping-dsync.service").write_text("")
    fails = _fails(_rows(box, BESIEDKA))
    assert len(fails) == 1 and f"dsync.service is {state}, want active" in fails[0], fails


def test_a_switchable_service_may_be_stopped(tmp_path):
    assert _fails(_rows(_installed(tmp_path, BESIEDKA), BESIEDKA)) == []  # vdisplay is not active here


@pytest.mark.parametrize("cli", [CLI, SCRIPTS / "mediabox-dsync.sh"])
def test_help_ends_with_the_header(cli):
    r = subprocess.run([str(cli), "--help"], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0 and "Exit: 0 ok" in r.stdout.rstrip().splitlines()[-1]
    assert "HERE=" not in r.stdout and "shellcheck" not in r.stdout


# --- issue 1614: no box sleeps or saves power ---------------------------------------------------------

AWAKE = "rig-awake.service"


def test_every_install_carries_the_no_sleep_run_and_starts_it_after_the_close(tmp_path):
    box = _box(tmp_path)
    r = _install(box, _stage(tmp_path, "cam5"))
    assert r.returncode == 0, r.stdout + r.stderr
    root, lines = box["root"], fk.log(box)
    assert (root / "usr/local/sbin/rig-awake").read_bytes() == (SCRIPTS / "rig-awake.sh").read_bytes()
    assert stat.S_IMODE((root / "usr/local/sbin/rig-awake").stat().st_mode) == 0o755
    assert (root / "etc/systemd/system" / AWAKE).read_bytes() == (REPO / "systemd" / AWAKE).read_bytes()
    assert (root / "etc/udev/rules.d/99-rig-awake.rules").exists()
    assert (box["state"] / f"enabled-{AWAKE}").exists(), "it has to run at every boot"
    assert fk.index(lines, "mount -o remount,ro") < fk.index(lines, f"systemctl restart {AWAKE}")


def test_a_box_that_can_still_sleep_fails_the_install(tmp_path):
    box = _box(tmp_path)
    r = _install(box, _stage(tmp_path, "cam5"), FAKE_RESTART_FAIL_UNIT=AWAKE)
    assert r.returncode == 1 and "can still sleep" in r.stderr, r.stdout + r.stderr


def test_a_disabled_no_sleep_run_is_a_change(tmp_path):
    box = _installed(tmp_path, "cam5", root="ro")
    (box["state"] / f"enabled-{AWAKE}").unlink()
    r = _install(box, _stage(tmp_path, "cam5"))
    assert "RESULT-BOX: changed=enabled\n" in r.stdout and (box["state"] / f"enabled-{AWAKE}").exists()


def test_the_read_back_reads_the_live_power_state(tmp_path):
    box = _installed(tmp_path, "cam5")
    gov = box["state"] / "sys/module/usbcore/parameters/autosuspend"
    gov.parent.mkdir(parents=True)
    gov.write_text("-1\n")
    rows = _rows(box, "cam5")
    assert not [t for t in _fails(rows) if "1614" in t], rows
    assert [t for s, t in rows if s == "OK" and "nothing can sleep" in t]
    gov.write_text("2\n")
    assert [t for t in _fails(_rows(box, "cam5")) if "can sleep" in t and "USB autosuspend" in t]
    (box["root"] / "usr/local/sbin/rig-awake").unlink()
    assert len([t for t in _fails(_rows(box, "cam5")) if "1614" in t]) == 2, "a missing check is no pass"


# --- issue 1615: a box cut off from power comes back by itself ------------------------------------------

CUT = "power-cut.service"


def test_every_install_writes_the_power_cut_protection_inside_the_window(tmp_path):
    box = _box(tmp_path, root="ro")
    r = _install(box, _stage(tmp_path, "cam5"))
    assert r.returncode == 0, r.stdout + r.stderr
    root, lines = box["root"], fk.log(box)
    assert (root / "usr/local/sbin/power-cut").read_bytes() == (SCRIPTS / "power-cut.sh").read_bytes()
    assert "/boot/efi vfat ro,nofail" in (root / "etc/fstab").read_text()
    assert fk.index(lines, "mount -o remount,rw") < fk.index(lines, "update-grub") < fk.index(lines, "mount -o remount,ro")
    assert fk.index(lines, "mount -o remount,ro") < fk.index(lines, f"systemctl restart {CUT}")
    assert (box["state"] / f"enabled-{CUT}").exists(), "it has to run at every boot"


def test_a_lost_fstab_protection_is_a_change(tmp_path):
    box = _installed(tmp_path, "cam5", root="ro")
    f = box["root"] / "etc/fstab"
    f.write_text(f.read_text().replace("ro,nofail,", ""))
    r = _install(box, _stage(tmp_path, "cam5"))
    assert "RESULT-BOX: changed=boot\n" in r.stdout and "nofail" in f.read_text()


def test_a_failed_boot_menu_update_fails_the_install_and_closes_the_window(tmp_path):
    box = _box(tmp_path, root="ro")
    r = _install(box, _stage(tmp_path, "cam5"), FAKE_GRUB_FAIL="1")
    assert r.returncode == 1 and "1615" in r.stderr, r.stdout + r.stderr
    assert fk.index(fk.log(box), "update-grub") < fk.index(fk.log(box), "mount -o remount,ro")


def test_the_read_back_names_a_missing_protection(tmp_path):
    box = _installed(tmp_path, "cam5")
    assert not [t for t in _fails(_rows(box, "cam5")) if "1615" in t]
    (box["root"] / "usr/local/sbin/power-cut").unlink()
    assert len([t for t in _fails(_rows(box, "cam5")) if "1615" in t]) == 2


# --- issue 1791: the box fetches the list of the versions it should run -------------------------------

UPDATE = ("usr/local/sbin/mediabox-update", "etc/systemd/system/mediabox-update.service",
          "etc/systemd/system/mediabox-update.timer")


def test_every_install_brings_the_fetcher_and_starts_its_timer(tmp_path):
    box = _box(tmp_path, root="ro")
    r = _install(box, _stage(tmp_path, "cam5"))
    assert r.returncode == 0, r.stdout + r.stderr
    sources = ("scripts/mediabox-update.sh", "systemd/mediabox-update.service", "systemd/mediabox-update.timer")
    for path, source in zip(UPDATE, sources, strict=True):
        assert (box["root"] / path).read_bytes() == (REPO / source).read_bytes()
    lines = fk.log(box)
    assert (box["state"] / "enabled-mediabox-update.timer").exists()
    assert fk.index(lines, "mount -o remount,ro") < fk.index(lines, "systemctl restart mediabox-update.timer")


def test_the_read_back_names_a_fetcher_that_is_not_there(tmp_path):
    box = _installed(tmp_path, "cam5")
    assert not [t for t in _fails(_rows(box, "cam5")) if "1791" in t]
    (box["root"] / UPDATE[0]).unlink()
    assert len([t for t in _fails(_rows(box, "cam5")) if "1791" in t]) == 1


def _fetch(tmp_path, body, rc=0):
    """The real script against a GitHub that answers BODY; the directory it writes to."""
    bin_, out = tmp_path / "bin", tmp_path / "run"
    bin_.mkdir(exist_ok=True)
    out.mkdir(exist_ok=True)
    (tmp_path / "answer").write_text(body)
    curl = bin_ / "curl"
    curl.write_text('#!/bin/bash\n[ "$FAKE_RC" = 0 ] || exit "$FAKE_RC"\n'
                    'while [ "$1" != -o ]; do shift; done; cp "$FAKE_ANSWER" "$2"\n')
    curl.chmod(0o755)
    env = {"PATH": f"{bin_}:/usr/bin:/bin", "MEDIABOX_UPDATE_DIR": str(out), "FAKE_RC": str(rc),
           "FAKE_ANSWER": str(tmp_path / "answer")}
    r = subprocess.run(["bash", str(SCRIPTS / "mediabox-update.sh")], capture_output=True, text=True, env=env, timeout=30)
    return r, out


def test_the_list_is_fetched_and_a_bad_answer_keeps_the_one_before(tmp_path):
    good = subprocess.run([sys.executable, str(SCRIPTS / "mediabox_wanted.py"), "--version", "9.9.9"],
                          capture_output=True, text=True, check=True).stdout
    r, out = _fetch(tmp_path, good)
    assert r.returncode == 0 and "9.9.9" in r.stdout, r.stderr
    assert (out / "wanted.json").read_text() == good
    for body, rc in (("<html>", 0), ('{"schema": 2, "release": "1", "boxes": {"a": 1}}', 0), ("", 0), (good, 22)):
        r, out = _fetch(tmp_path, body, rc)
        assert r.returncode == 1 and r.stderr, body
        assert (out / "wanted.json").read_text() == good
        assert [p.name for p in out.iterdir()] == ["wanted.json"]
