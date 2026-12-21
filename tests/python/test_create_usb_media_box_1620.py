"""issue 1620: the install stick on a media box with an eMMC disk and a USB network adapter.

The script's own functions, sourced through CREATE_USB_SOURCE_ONLY=1, and the netplan it writes.
"""
import re
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
CREATE_USB = REPO / "scripts" / "create-usb-linux.sh"
TEXT = CREATE_USB.read_text()


def _bash(snippet):
    return subprocess.run(["bash", "-c", f'CREATE_USB_SOURCE_ONLY=1 . "{CREATE_USB}"\n{snippet}'],
                          capture_output=True, text=True, timeout=60)


@pytest.mark.parametrize("n,want", [("1", "/dev/mmcblk0p1"), ("2", "/dev/mmcblk0p2"), ("", "/dev/mmcblk0p")])
def test_the_partitions_of_an_emmc_disk(n, want):
    assert _bash(f'create_usb_part_path /dev/mmcblk0 "{n}"').stdout == want


@pytest.mark.parametrize("target,host,target_tran,host_tran,here", [
    ("/dev/sda", "/dev/sda", "sata", "sata", True),          # the target is the disk the host booted from
    ("/dev/mmcblk0", "/dev/sda", "mmc", "usb", True),        # our stick on the target box
    ("/dev/mmcblk0", "/dev/sda", "", "usb", True),           # an older lsblk names no transport for eMMC
    ("/dev/nvme0n1", "/dev/sdb", "nvme", "usb", True),
    ("/dev/sdb", "/dev/nvme0n1", "usb", "nvme", False),      # a stick built on dev1
    ("/dev/sdb", "/dev/sda", "usb", "usb", False),           # a second stick built from a stick
    ("/dev/sdb", "/dev/sda", "", "usb", False),              # an unknown target is not guessed
    ("/dev/loop0", "/dev/sda", "", "usb", False),
])
def test_the_firmware_entry_belongs_to_this_host_only_on_the_target_box(target, host, target_tran, host_tran, here):
    out = _bash(f'if efi_entry_belongs_here "{target}" "{host}" "{target_tran}" "{host_tran}"; '
                'then echo yes; else echo no; fi')
    assert out.stdout.strip() == ("yes" if here else "no"), out.stderr


def _netplan():
    m = re.search(r"01-netcfg\.yaml << 'NETEOF'\n(.*?)\nNETEOF\n", TEXT, re.S)
    return m.group(1) + "\n"


def test_the_netplan_takes_usb_adapters_and_never_the_camera_link():
    text = _netplan()
    drivers = re.search(r"driver: \[(.*)\]", text).group(1).replace('"', "").split(", ")
    assert "r8152" in drivers and "ax88179_178a" in drivers
    assert not [d for d in drivers if "*" in d or d.startswith("cdc_")], "issue 1155: the camera is cdc_ncm"
    assert 'name: "enp*"' in text
