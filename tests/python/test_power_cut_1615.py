"""Issue 1615 (owner, 16.12.2026): a box cut off from power comes back by itself. scripts/power-cut.sh on a fake
box: `install` writes the files, `apply` arms what lives until the next boot, `check` names every gap."""
import json
import pathlib
import subprocess

import pytest

REPO = pathlib.Path(__file__).resolve().parents[2]
SCRIPT = REPO / "scripts" / "power-cut.sh"
FSTAB = """# the box
UUID=1111 / ext4 ro 0 1
UUID=AA-BB  /boot/efi vfat  umask=0077        0 1
tmpfs /tmp tmpfs defaults,size=100M 0 0
"""
FAKES = {
    "update-grub": 'echo update-grub >>"$S/calls"; [ ! -e "$S/grub-fails" ] || exit 1\n'
                   '. "$POWER_CUT_ROOT/etc/default/grub.d/95-power-cut.cfg"\n'
                   'echo "linux /vmlinuz $GRUB_CMDLINE_LINUX" >"$POWER_CUT_ROOT/boot/grub/grub.cfg"\n',
    "findmnt": 'cat "$S/efi-opts"\n',
    "mountpoint": "exit 0\n",
    "mount": 'echo "mount $*" >>"$S/calls"; echo ro,relatime >"$S/efi-opts"\n',
    "udevadm": "exit 0\n",
    "modprobe": 'echo "modprobe $1" >>"$S/calls"; [ "$1" != "$(cat "$S/board")" ] || touch "$POWER_CUT_ROOT/dev/watchdog0"\n',
    "systemctl": 'cat "$S/armed"\n',
    "busctl": 'echo "busctl $*" >>"$S/calls"; echo 1min >"$S/armed"\n',
}


class Box:
    def __init__(self, tmp):
        self.root, self.s, self.bin = tmp / "box", tmp / "s", tmp / "bin"
        for d in ("etc/mediabox", "dev", "proc/sys/kernel", "sys/kernel", "boot/grub"):
            (self.root / d).mkdir(parents=True)
        self.s.mkdir(), self.bin.mkdir()
        (self.root / "etc/fstab").write_text(FSTAB)
        self.services("cambox-capture", "mediabox-status")
        (self.root / "proc/sys/kernel/panic").write_text("0\n")
        (self.root / "proc/cmdline").write_text("root=UUID=1111 ro\n")
        (self.root / "boot/grub/grub.cfg").write_text("set timeout=30\nlinux /vmlinuz\n")
        (self.s / "efi-opts").write_text("rw,relatime\n"), (self.s / "armed").write_text("0\n")
        (self.s / "board").write_text("sp5100_tco\n"), (self.s / "calls").write_text("")
        for n, body in FAKES.items():
            (self.bin / n).write_text("#!/bin/bash\n" + body)
            (self.bin / n).chmod(0o755)

    def services(self, *ids):
        (self.root / "etc/mediabox/services.json").write_text(
            json.dumps({"services": [{"id": i} for i in ids]}, indent=2) + "\n")

    def run(self, verb):
        return subprocess.run(["bash", str(SCRIPT), verb], capture_output=True, text=True, timeout=60,
                              env={"PATH": f"{self.bin}:/usr/bin:/bin", "POWER_CUT_ROOT": str(self.root), "S": str(self.s)})

    def calls(self):
        return (self.s / "calls").read_text()


@pytest.fixture
def box(tmp_path):
    return Box(tmp_path)


def test_the_check_names_every_gap_of_a_fresh_box(box):
    (box.root / "dev/watchdog0").touch()
    r = box.run("check")
    assert r.returncode == 1
    for gap in ("damaged boot partition stops the boot", "boot partition is writable", "apt hook", "boot options",
                "30 s boot menu", "crashed kernel stays down", "watchdog is not armed"):
        assert gap in r.stdout, (gap, r.stdout)


def test_install_and_apply_close_every_gap(box):
    r = box.run("install")
    assert r.returncode == 0, r.stderr
    r = box.run("apply")
    assert r.returncode == 0, r.stdout + r.stderr
    assert r.stdout.startswith("power-cut: OK") and "watchdog armed" in r.stdout and "next boot" in r.stdout
    assert "modprobe iTCO_wdt" in box.calls() and "RuntimeWatchdogUSec t 60000000" in box.calls()
    (box.root / "proc/cmdline").write_text("root=UUID=1111 ro fsck.repair=yes panic=10\n")
    assert "next boot" not in box.run("check").stdout


def test_install_changes_only_the_boot_partition_line_and_only_once(box):
    box.run("install")
    fstab = (box.root / "etc/fstab").read_text()
    assert fstab == FSTAB.replace("UUID=AA-BB  /boot/efi vfat  umask=0077        0 1",
                                  "UUID=AA-BB /boot/efi vfat ro,nofail,umask=0077 0 2")
    before = {p: p.stat().st_mtime_ns for p in box.root.rglob("*") if p.is_file()}
    assert box.run("install").returncode == 0
    assert {p: p.stat().st_mtime_ns for p in box.root.rglob("*") if p.is_file()} == before
    assert box.calls().count("update-grub") == 1


def test_an_unreadable_fstab_is_never_replaced(box):
    (box.root / "etc/fstab").write_text("")
    r = box.run("install")
    assert r.returncode == 1 and "nothing was changed" in r.stderr
    assert not (box.root / "etc/default").exists()


def test_a_failed_boot_menu_update_is_named_and_tried_again(box):
    (box.s / "grub-fails").touch()
    r = box.run("install")
    assert r.returncode == 1 and "update-grub failed" in r.stderr
    (box.s / "grub-fails").unlink()
    assert box.run("install").returncode == 0
    assert "boot options" not in box.run("check").stdout


def test_kdump_keeps_its_own_restart(box):
    (box.root / "sys/kernel/kexec_crash_loaded").write_text("1\n")
    box.run("install")
    assert box.run("apply").returncode == 0
    assert (box.root / "proc/sys/kernel/panic").read_text() == "0\n"


def test_a_board_without_a_watchdog_is_named(box):
    (box.s / "board").write_text("none\n")
    box.run("install")
    r = box.run("apply")
    assert r.returncode == 0 and "no hardware watchdog on this board" in r.stdout
    assert "busctl" not in box.calls()


def test_a_reader_without_rights_to_the_boot_menu_says_so_and_passes(box):
    """grub.cfg is root's alone on some boxes; the read-back over ssh is an ordinary user (besiedka, 16.12.2026)."""
    box.run("install"), box.run("apply")
    (box.root / "boot/grub/grub.cfg").chmod(0)
    r = box.run("check")
    assert r.returncode == 0 and "only the boot run reads the boot menu" in r.stdout, r.stdout


def test_a_work_pc_gets_only_what_cannot_hurt_it(box):
    """Owner, 16.12.2026: the strih and stream PCs are shut down normally, nothing may make them worse: no watchdog
    that resets them, no locked boot partition, the boot menu as it was."""
    (box.s / "board").write_text("iTCO_wdt\n")
    box.services("obs", "mediabox-status")
    assert box.run("pending").returncode == 0
    r = box.run("install")
    assert r.returncode == 0, r.stderr
    r = box.run("apply")
    assert r.returncode == 0 and "work PC" in r.stdout, r.stdout + r.stderr
    assert "/boot/efi vfat nofail,umask=0077 0 2" in (box.root / "etc/fstab").read_text()
    grub = (box.root / "etc/default/grub.d/95-power-cut.cfg").read_text()
    assert "fsck.repair=yes" in grub and "panic=" not in grub and "RECORDFAIL" not in grub
    assert not (box.root / "etc/apt/apt.conf.d/95-power-cut").exists()
    assert not [w for w in ("modprobe", "busctl", "mount") if w in box.calls()], box.calls()
    assert (box.root / "proc/sys/kernel/panic").read_text() == "0\n"
    assert box.run("pending").returncode == 1


def test_a_work_pc_that_got_the_full_set_is_put_back(box):
    box.run("install")
    box.services("obs", "mediabox-status")
    assert box.run("pending").returncode == 0 and box.run("install").returncode == 0
    assert "ro,nofail" not in (box.root / "etc/fstab").read_text()
    assert not (box.root / "etc/apt/apt.conf.d/95-power-cut").exists()
    assert "panic=10" not in (box.root / "boot/grub/grub.cfg").read_text()


def test_an_unknown_box_is_treated_as_a_work_pc(box):
    (box.root / "etc/mediabox/services.json").unlink()
    box.run("install")
    assert "ro,nofail" not in (box.root / "etc/fstab").read_text()


def test_bad_usage(box):
    assert box.run("now").returncode == 2


@pytest.mark.parametrize("text", ['{"services":[{"id":"obs"}]}', "{broken", '{"services": []}'])
def test_a_service_list_in_another_layout_or_damaged_never_arms_a_work_pc(box, text):
    (box.root / "etc/mediabox/services.json").write_text(text)
    box.run("install"), box.run("apply")
    assert "ro,nofail" not in (box.root / "etc/fstab").read_text()
    assert "busctl" not in box.calls()


def test_a_second_camera_setup_keeps_the_protected_boot_partition(box):
    """STEP 18 takes the boot partition's line from the backup of the FIRST setup, from before the protection."""
    setup = (SCRIPT.parent / "setup-device.sh").read_text()
    end = setup.index("\nFSTABEOF\n")
    again = setup.index("\n/usr/local/sbin/power-cut install", end)
    assert again < setup.index("\nrestore_root_mode", end)
    box.run("install")
    (box.root / "etc/fstab").write_text(FSTAB)
    box.run("install")
    assert "ro,nofail" in (box.root / "etc/fstab").read_text()
