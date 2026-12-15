"""Issue 1598 -- create-usb-linux.sh installs a noble OR a resolute appliance (--release).

The owner decided (14.12.2026) that mediabox-besiedka-snv goes straight on Ubuntu 26.04 (resolute).
The box boots a noble stick and runs this installer onto its internal disk, so a noble host must build
a resolute target. Pinned here (the script's own functions, through CREATE_USB_SOURCE_ONLY=1):

- --release noble|resolute (default noble) and --mount-base DIR (default /mnt) parse; an unknown
  release fails before root, before any disk;
- noble keeps the pre-1598 debootstrap command and apt sources byte for byte (goldens below, copied
  from origin/dev 0b0cf3514a); resolute debootstraps the resolute suite with the gutsy script a noble
  debootstrap needs, and writes the resolute suites;
- partitions of a loop device (an image FILE, the QEMU proof) are /dev/loopNp<N>, and the cleanup glob
  of /dev/loop1 never reaches /dev/loop10's partitions;
- the chroot setup.sh gets the release as $1 and names every kernel-line package through it, and
  checks the debootstrapped root's own os-release.

Tier-0: stdlib + bash only, no root, no disk.
"""
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
CREATE_USB = REPO / "scripts" / "create-usb-linux.sh"

# origin/dev 0b0cf3514a create-usb-linux.sh install_base + configure_system, verbatim
PRE_1598_DEBOOTSTRAP = ["debootstrap", "--arch=amd64", "noble", "/mnt/usb-root",
                        "http://archive.ubuntu.com/ubuntu/"]
PRE_1598_SOURCES = (
    "deb http://archive.ubuntu.com/ubuntu/ noble main restricted universe multiverse\n"
    "deb http://archive.ubuntu.com/ubuntu/ noble-updates main restricted universe multiverse\n"
    "deb http://archive.ubuntu.com/ubuntu/ noble-security main restricted universe multiverse\n"
)


def _src(snippet, *args, script_args=()):
    """Source create-usb-linux.sh (CREATE_USB_SOURCE_ONLY=1) with SCRIPT_ARGS as its own argv, then
    run SNIPPET with ARGS as $1.. (the script's arg loop shifts its argv, so both are saved first)."""
    body = (f'set -euo pipefail\nn="$1"; shift\n'
            f'sargs=("${{@:1:$n}}"); shift "$n"; targs=("$@")\n'
            f'set -- "${{sargs[@]+"${{sargs[@]}}"}}"\n'
            f'CREATE_USB_SOURCE_ONLY=1 . "{CREATE_USB}"\n'
            f'set -- "${{targs[@]+"${{targs[@]}}"}}"\n{snippet}')
    return subprocess.run(["bash", "-c", body, "h", str(len(script_args)), *script_args, *args],
                          capture_output=True, text=True, timeout=60)


def _code(text):
    return "\n".join(ln for ln in text.splitlines() if not ln.lstrip().startswith("#"))


def _setup_sh(text):
    s = text.find("<< 'SETUP_EOF'")
    e = text.find("\nSETUP_EOF\n", s)
    assert 0 <= s < e
    return text[s:e]


# --- argument parsing ---------------------------------------------------------------------------------

def test_the_defaults_are_noble_and_the_pre_1598_mount_points():
    r = _src('printf "%s|%s|%s" "$APPLIANCE_RELEASE" "$MOUNT_ROOT" "$MOUNT_EFI"')
    assert r.returncode == 0, r.stderr
    assert r.stdout == "noble|/mnt/usb-root|/mnt/usb-efi", r.stdout


def test_release_and_mount_base_parse_next_to_the_existing_options():
    r = _src('printf "%s|%s|%s|%s|%s|%s" "$APPLIANCE_RELEASE" "$MOUNT_ROOT" "$MOUNT_EFI" "$DEVICE" '
             '"$FORCE_TARGET" "$ASSUME_YES"',
             script_args=("--release", "resolute", "--mount-base", "/srv/build/", "--target-disk",
                          "/dev/loop7", "--yes"))
    assert r.returncode == 0, r.stderr
    assert r.stdout == "resolute|/srv/build/usb-root|/srv/build/usb-efi|/dev/loop7|1|1", r.stdout


@pytest.mark.parametrize("release", ["plucky", "", "Resolute", "jammy"])
def test_an_unknown_release_fails_before_root_and_before_any_disk(release, tmp_path):
    marker = tmp_path / "touched"
    # every disk-touching tool on PATH would leave the marker; none may run
    r = _src('wipefs() { touch "$1"; }; parted() { touch "$1"; }; check_requirements',
             str(marker), script_args=("--release", release, "--mount-base", str(tmp_path), "/dev/null"))
    assert r.returncode == 1, r.stdout + r.stderr
    assert "not an appliance release" in r.stdout and "noble resolute" in r.stdout, r.stdout
    assert "Must run as root" not in r.stdout, r.stdout
    assert not marker.exists()


def test_a_missing_mount_base_fails_before_root(tmp_path):
    r = _src("check_requirements", script_args=("--mount-base", str(tmp_path / "nope"), "/dev/null"))
    assert r.returncode == 1 and "--mount-base" in r.stdout, r.stdout


# --- the release-specific commands ------------------------------------------------------------------------

def _lines(snippet, *args):
    r = _src(f'rc=0; {snippet} || rc=$?; printf "|RC=%s" "$rc"', *args)
    assert r.returncode == 0, r.stderr
    out, _, rc = r.stdout.rpartition("|RC=")
    return int(rc), out


def test_noble_debootstraps_with_exactly_the_pre_1598_command():
    rc, out = _lines('create_usb_debootstrap_cmd noble "$MOUNT_ROOT" "$DEBOOTSTRAP_MIRROR" '
                     '"$DEBOOTSTRAP_SCRIPTS_DIR"')
    assert rc == 0 and out.splitlines() == PRE_1598_DEBOOTSTRAP, out


def test_resolute_debootstraps_the_resolute_suite_with_the_gutsy_script():
    rc, out = _lines('create_usb_debootstrap_cmd resolute /tgt "$DEBOOTSTRAP_MIRROR" "$DEBOOTSTRAP_SCRIPTS_DIR"')
    assert rc == 0 and out.splitlines() == [
        "debootstrap", "--arch=amd64", "resolute", "/tgt", "http://archive.ubuntu.com/ubuntu/",
        "/usr/share/debootstrap/scripts/gutsy"], out


def test_the_noble_host_debootstrap_carries_the_script_resolute_names():
    # dev1 and the noble stick run debootstrap 1.0.134ubuntu2: no resolute script, but gutsy
    # (every Ubuntu suite since gutsy uses it)
    gutsy = Path("/usr/share/debootstrap/scripts/gutsy")
    if not Path("/usr/sbin/debootstrap").exists():
        pytest.fail("debootstrap is not installed on this runner -- the test needs its script dir")
    assert gutsy.is_file()


def test_an_unknown_release_names_no_debootstrap_and_no_sources():
    assert _lines('create_usb_debootstrap_cmd plucky /tgt m s') == (1, "")
    assert _lines("create_usb_apt_sources plucky") == (1, "")


def test_noble_apt_sources_are_the_pre_1598_text_byte_for_byte():
    assert _lines("create_usb_apt_sources noble") == (0, PRE_1598_SOURCES)


def test_resolute_apt_sources_name_the_three_resolute_pockets():
    assert _lines("create_usb_apt_sources resolute") == (0, PRE_1598_SOURCES.replace("noble", "resolute"))


@pytest.mark.parametrize("dev,n,want", [
    ("/dev/sda", "2", "/dev/sda2"), ("/dev/sdb", "1", "/dev/sdb1"),
    ("/dev/nvme0n1", "3", "/dev/nvme0n1p3"), ("/dev/loop0", "1", "/dev/loop0p1"),
    ("/dev/loop12", "2", "/dev/loop12p2"), ("/dev/loop1", "", "/dev/loop1p"), ("/dev/sdb", "", "/dev/sdb"),
])
def test_partition_paths_of_scsi_nvme_and_loop_devices(dev, n, want):
    assert _lines('create_usb_part_path "$1" "$2"', dev, n) == (0, want)


def test_the_partitions_and_the_cleanup_glob_go_through_the_one_path_function():
    code = _code(CREATE_USB.read_text())
    for n, var in (("1", "PART_EFI"), ("2", "PART_ROOT"), ("3", "PART_JOURNAL")):
        assert f'{var}="$(create_usb_part_path "$DEVICE" {n})"' in code, var
    assert 'for part in "$(create_usb_part_path "$DEVICE" "")"*; do' in code
    assert '"${DEVICE}"*' not in code and '"${DEVICE}p1"' not in code


def test_the_sda_guard_is_unchanged():
    code = _code(CREATE_USB.read_text())
    assert 'if [[ "$DEVICE" == "/dev/sda" && "$FORCE_TARGET" -ne 1 ]]; then' in code


# --- the chroot setup.sh is release-threaded ------------------------------------------------------------

def test_the_chroot_gets_the_release_and_names_the_line_through_it():
    text = CREATE_USB.read_text()
    code = _code(text)
    assert 'chroot "$MOUNT_ROOT" /tmp/setup.sh "$APPLIANCE_RELEASE"' in code
    setup = _code(_setup_sh(text))
    assert 'APPLIANCE_RELEASE="${1:-}"' in setup
    # every kernel-line lib call passes the release; none falls back to the noble default
    for fn in ("rt_kernel_flavour", "rt_kernel_line_held_metas"):
        calls = [ln for ln in setup.splitlines() if f"$({fn}" in ln]
        assert calls and all(f'$({fn} "$APPLIANCE_RELEASE"' in ln for ln in calls), calls
    assert setup.find('APPLIANCE_RELEASE="${1:-}"') < setup.find("source /tmp/rt-kernel-plan.sh")


def test_the_chroot_checks_the_root_is_the_release_it_was_built_for():
    setup = _code(_setup_sh(CREATE_USB.read_text()))
    tail = setup[setup.find('echo "Verifying installation..."'):]
    assert 'os_release_codename "$(cat /etc/os-release' in tail
    assert '!= "$APPLIANCE_RELEASE" ]' in tail


def test_the_apt_sources_and_debootstrap_go_through_the_release_functions():
    code = _code(CREATE_USB.read_text())
    assert 'create_usb_apt_sources "$APPLIANCE_RELEASE" > "$MOUNT_ROOT/etc/apt/sources.list"' in code
    assert "create_usb_debootstrap_cmd \"$APPLIANCE_RELEASE\" \"$MOUNT_ROOT\"" in code
    assert "noble main restricted" not in code and "debootstrap --arch=amd64 noble" not in code
