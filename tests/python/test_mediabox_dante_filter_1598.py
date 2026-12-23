"""issue 1598 (dstack issue 609, 15.12.2026): a display media box with a Dante leg runs dstack's generic
Dante-leg filter and keeps avahi off that leg.

mediabox-besiedka-snv got its VLAN 70 leg without either, so its vdisplay heard RESOLUME-SNV at the Dante
address 10.77.7.107, where the sender's own filter drops NDI: no picture. The real CLI runs against a fake ssh
that executes the remote command here, over the stateful nft / systemctl fakes of vban_leg_fakes_1439.py.
"""
import os
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import vban_leg_fakes_1439 as fk  # noqa: E402
from besiedka_leg_1598 import facts_root  # noqa: E402
from test_dante_leg_generic_filter_1519 import AVAHI_CONF, FIX, UNIT, _mirror  # noqa: E402

REPO = HERE.parent.parent
CLI = REPO / "scripts" / "mediabox-dante-filter.sh"
BOX, LEG = "mediabox-besiedka-snv", "eno1.70"


class Besiedka:
    def __init__(self, tmp, avahi_started="1"):
        self.tmp = tmp
        self.bin, self.etc, sysfs, proc = tmp / "bin", tmp / "etc", tmp / "sys", tmp / "proc"
        for d in (self.bin, self.etc / "avahi", self.etc / "systemd" / "system", sysfs, proc):
            d.mkdir(parents=True)
        (sysfs / "eno1" / "device").mkdir(parents=True)
        (sysfs / "eno1" / "address").write_text("88:ae:dd:06:d7:97\n")
        self.state = tmp / "state.json"
        self.unit = self.etc / "systemd" / "system" / UNIT
        self.avahi = self.etc / "avahi" / "avahi-daemon.conf"
        self.avahi.write_text(AVAHI_CONF)
        fk.new_state(
            self.state, sysfs=str(sysfs), unit_runs_nft=str(tmp / "old.nft"), unit_files={UNIT: str(self.unit)},
            nft_fixture=str(FIX / "netns-render-zzleg0.70.txt"),
            nft_fixture_files=[str(FIX / "dante-leg.nft"), str(FIX / "dante-leg-notrack.nft")])
        self.env = fk.install(self.bin, self.state, proc)
        # systemctl: avahi's start time and restart are this test's, everything else the shared fake's
        (self.bin / "systemctl").rename(self.bin / "systemctl.shared")
        self.started, self.calls = tmp / "avahi-started", tmp / "calls"
        self.started.write_text(avahi_started)
        self.calls.write_text("")
        self._tool("systemctl", 'case "$*" in\n'
                   f'  "show "*avahi-daemon*) echo "@$(cat {self.started})" ;;\n'
                   f'  "restart avahi-daemon.service") echo restart-avahi >>{self.calls}; date +%s >{self.started} ;;\n'
                   f'  *) exec {self.bin}/systemctl.shared "$@" ;;\nesac')
        self._tool("id", 'echo 0')
        self._tool("chown", 'exit 0')
        self._tool("stat", 'if [ "$2" = %U:%G ]; then echo root:root; else exec /usr/bin/stat "$@"; fi')
        self._tool("ip", f'[ "$*" = "link show dev {LEG}" ]')
        self._tool("sudo", 'while [ "${1#-}" != "$1" ]; do [ "$1" != -p ] || shift; shift; done; exec "$@"')
        self._tool("sshpass", 'echo "ssh $SSHPASS" >>' + str(self.calls) + '\nshift 2\n'
                   'while [ "$1" = -o ]; do shift 2; done; shift\nexec bash -c "$*"')
        self.env.update({
            "MEDIABOX_SYS_NET": str(sysfs), "STRIH_DANTE_LEG_URL": _mirror(tmp),
            "STRIH_DANTE_LEG_CACHE": str(tmp / "cache"), "STRIH_DANTE_LEG_ETC": str(self.etc / "dstack"),
            "STRIH_DANTE_LEG_UNIT_FILE": str(self.unit), "STRIH_DANTE_AVAHI_CONF": str(self.avahi),
            "STRIH_DANTE_UFW_CONF": str(tmp / "no-ufw"), "STRIH_VBAN_LEG_NFT_FILE": str(tmp / "old.nft"),
            "STRIH_VBAN_LEG_UNIT_FILE": str(tmp / "old.service")})

    def _tool(self, name, body):
        (self.bin / name).write_text("#!/bin/bash\n" + body + "\n")
        (self.bin / name).chmod(0o755)

    def run(self, action, box=BOX):
        env = {**os.environ, **self.env, "MEDIABOX_FACTS_ROOT": facts_root(self.etc.parent), "PATH": f"{self.bin}:{os.environ['PATH']}"}
        return subprocess.run(["bash", str(CLI), action, "--box", box], capture_output=True, text=True, env=env,
                              timeout=60)


@pytest.fixture
def box(tmp_path):
    return Besiedka(tmp_path)


def test_the_box_as_it_was_set_up_fails_the_check(box):
    r = box.run("--verify")
    assert r.returncode == 1, r.stdout + r.stderr
    assert f"deny-interfaces does not list {LEG}" in r.stderr
    assert f"scripts/mediabox-dante-filter.sh --apply --box {BOX}" in r.stderr and "setup-strih.sh" not in r.stderr
    assert box.avahi.read_text() == AVAHI_CONF and not box.unit.exists(), "verify writes nothing"


def test_apply_loads_the_pinned_filter_and_takes_avahi_off_the_leg(box):
    r = box.run("--apply")
    assert r.returncode == 0, r.stdout + r.stderr
    assert (box.etc / "dstack" / "dante-leg.nft").read_bytes() == (FIX / "dante-leg.nft").read_bytes()
    assert f"dante_leg={LEG} " in box.unit.read_text()
    assert f"deny-interfaces={LEG}" in box.avahi.read_text().splitlines()
    assert "restart-avahi" in box.calls.read_text(), "a running avahi reads the file only at its start"
    assert box.run("--verify").returncode == 0


def test_a_second_apply_changes_nothing(box):
    assert box.run("--apply").returncode == 0
    box.calls.write_text("")
    r = box.run("--apply")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "restart-avahi" not in box.calls.read_text()


def test_the_copied_tree_is_removed_from_the_box(box):
    before = set(Path("/tmp").glob("mediabox-dante.*"))
    assert box.run("--apply").returncode == 0
    assert set(Path("/tmp").glob("mediabox-dante.*")) <= before


def test_the_plan_contacts_nothing(box):
    r = box.run("--plan")
    assert r.returncode == 0 and BOX in r.stdout, r.stdout + r.stderr
    assert box.calls.read_text() == ""


@pytest.mark.parametrize("name,why", [("cam5", "is a cambox"), ("strih-snv", "is an OBS box"), ("nobody", "no box fact")])
def test_other_boxes_are_refused_by_name(box, name, why):
    r = box.run("--apply", box=name)
    assert r.returncode == 2 and why in r.stderr, r.stdout + r.stderr
    assert box.calls.read_text() == ""


def test_a_box_that_could_not_be_read_is_not_a_failed_check(box):
    box._tool("sshpass", "exit 255")
    r = box.run("--verify")
    assert r.returncode == 3 and "unreachable" in r.stderr, r.stdout + r.stderr


def test_a_lost_ssh_during_the_check_is_not_a_failed_check(box):
    box._tool("sshpass", 'case "$*" in *run.sh*) exit 255 ;; *rm*) exit 0 ;; esac\ncat >/dev/null; echo /tmp/mediabox-dante.abc123')
    r = box.run("--verify")
    assert r.returncode == 3 and "ssh" in r.stderr, r.stdout + r.stderr


def test_missing_pinned_files_are_not_a_failed_check(box):
    box.env["STRIH_DANTE_LEG_URL"] = "file:///nowhere"
    r = box.run("--verify")
    assert r.returncode == 3 and box.calls.read_text() == "", r.stdout + r.stderr
