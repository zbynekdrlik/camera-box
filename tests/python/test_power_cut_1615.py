"""Issue 1615 (owner, 16.12.2026): a box cut off from power comes back by itself. scripts/power-cut.sh on a fake
box: `install` writes the files, `apply` arms what lives until the next boot, `check` names every gap."""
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
        for d in ("etc", "dev", "proc/sys/kernel", "sys/kernel", "boot/grub"):
            (self.root / d).mkdir(parents=True)
        self.s.mkdir(), self.bin.mkdir()
        (self.root / "etc/fstab").write_text(FSTAB)
        (self.root / "proc/sys/kernel/panic").write_text("0\n")
        (self.root / "proc/cmdline").write_text("root=UUID=1111 ro\n")
        (self.root / "boot/grub/grub.cfg").write_text("set timeout=30\nlinux /vmlinuz\n")
        (self.s / "efi-opts").write_text("rw,relatime\n"), (self.s / "armed").write_text("0\n")
        (self.s / "board").write_text("sp5100_tco\n"), (self.s / "calls").write_text("")
        for n, body in FAKES.items():
            (self.bin / n).write_text("#!/bin/bash\n" + body)
            (self.bin / n).chmod(0o755)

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


def test_bad_usage(box):
    assert box.run("now").returncode == 2
