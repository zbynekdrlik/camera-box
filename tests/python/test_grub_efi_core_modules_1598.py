"""Issue 1598 -- the #344 GRUB EFI core builds with resolute's GRUB 2.14 (no efi_uga module).

The first resolute image build (create-usb-linux.sh --release resolute onto a loop device, 14.12.2026)
died in the chroot at build_grub_efi_core:
    grub-mkimage: error: cannot open `/usr/lib/grub/x86_64-efi/efi_uga.mod': No such file or directory.
GRUB 2.14 (resolute grub-efi-amd64-bin 2.14-2ubuntu1) no longer ships efi_uga (the pre-GOP EFI 1.x
graphics protocol); noble's 2.12 does. The core's module list now carries efi_uga only when the
modules dir has it (grub_efi_core_modules), so the noble core is built from exactly the same list as
before, and a resolute core builds. Every other module stays required: a missing one still fails
grub-mkimage loud.

Tier-0: a fake grub-mkimage on PATH records its argv; no root, no image.
"""
import os
import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
LIB = REPO / "scripts" / "lib" / "install-grub-efi.sh"

# origin/dev 0b0cf3514a build_grub_efi_core module list, verbatim (noble GRUB 2.12 has every one)
PRE_1598_MODULES = ("part_gpt part_msdos fat ext2 normal configfile search search_fs_uuid search_label "
                    "linux echo all_video gzio test true loadenv efi_gop efi_uga gfxterm "
                    "serial terminal boot reboot halt sleep").split()


def _modules_dir(tmp_path, names):
    d = tmp_path / "x86_64-efi"
    d.mkdir()
    for n in names:
        (d / f"{n}.mod").write_text("")
    return d


def _bash(snippet, *args, env=None):
    return subprocess.run(["bash", "-c", f'set -euo pipefail\n. "{LIB}"\n{snippet}', "h", *args],
                          capture_output=True, text=True, timeout=30, env=dict(os.environ, **(env or {})))


def test_a_noble_modules_dir_gives_exactly_the_pre_1598_list(tmp_path):
    d = _modules_dir(tmp_path, PRE_1598_MODULES)
    r = _bash('grub_efi_core_modules "$1"', str(d))
    assert r.returncode == 0, r.stderr
    assert r.stdout.split() == PRE_1598_MODULES, r.stdout


def test_a_grub_214_modules_dir_without_efi_uga_drops_only_efi_uga(tmp_path):
    d = _modules_dir(tmp_path, [m for m in PRE_1598_MODULES if m != "efi_uga"])
    r = _bash('grub_efi_core_modules "$1"', str(d))
    assert r.returncode == 0, r.stderr
    assert r.stdout.split() == [m for m in PRE_1598_MODULES if m != "efi_uga"], r.stdout


def test_a_missing_required_module_stays_in_the_list_so_grub_mkimage_fails_loud(tmp_path):
    d = _modules_dir(tmp_path, [m for m in PRE_1598_MODULES if m not in ("efi_uga", "ext2")])
    r = _bash('grub_efi_core_modules "$1"', str(d))
    assert r.returncode == 0 and "ext2" in r.stdout.split() and "efi_uga" not in r.stdout.split(), r.stdout


def test_build_grub_efi_core_passes_the_list_to_grub_mkimage(tmp_path):
    d = _modules_dir(tmp_path, [m for m in PRE_1598_MODULES if m != "efi_uga"])
    bindir = tmp_path / "bin"
    bindir.mkdir()
    argv_log = tmp_path / "argv"
    fake = bindir / "grub-mkimage"
    # record argv, then write a non-empty -o file like the real tool
    fake.write_text('#!/bin/bash\nprintf "%s\\n" "$@" > "$ARGV_LOG"\n'
                    'while [ $# -gt 0 ]; do if [ "$1" = -o ]; then echo core > "$2"; fi; shift; done\n')
    fake.chmod(0o755)
    efi = tmp_path / "efi"
    r = _bash('build_grub_efi_core "$1" ROOTUUID "$2"', str(efi), str(d),
              env={"PATH": f"{bindir}:{os.environ['PATH']}", "ARGV_LOG": str(argv_log)})
    assert r.returncode == 0, r.stderr
    argv = argv_log.read_text().splitlines()
    tail = argv[argv.index("-c") + 2:]
    assert tail == [m for m in PRE_1598_MODULES if m != "efi_uga"], argv
    assert (efi / "EFI" / "BOOT" / "BOOTX64.EFI").read_text() == "core\n"
