"""Issue 1598 -- setup-device.sh holds the kernel line of the box's OWN Ubuntu release.

setup-device STEP 15 held `rt_kernel_line_held_metas` with no release: the noble metas. On a resolute
media box (mediabox-besiedka-snv, owner 14.12.2026) that holds linux-lowlatency-hwe-24.04 and friends,
which the box does not carry (on resolute they are transitional packages: a held not-installed name
blocks a later install that needs it, #820), and it never re-holds or checks the resolute line
create-usb-linux.sh installed (linux-lowlatency-7.0 / linux-image-generic-7.0 / linux-headers-generic-7.0).

Fix: setup-device reads the box's release from its os-release BEFORE anything is written (next to the
other name resolutions), fails a release the appliance table (scripts/lib/appliance-release.sh) does
not know, and STEP 15 holds + checks the line of that release.

Tier-0: stdlib + bash only.
"""
import os
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SETUP = REPO / "scripts" / "setup-device.sh"
RT_LIB = REPO / "scripts" / "lib" / "rt-kernel-plan.sh"

START = "# issue 1598: the box's Ubuntu release"


def _code(text):
    return "\n".join(ln for ln in text.splitlines() if not ln.lstrip().startswith("#"))


def _release_block():
    text = SETUP.read_text()
    s = text.find(START)
    assert s >= 0, "the issue-1598 release resolution block is present"
    e = text.find("\nTOTAL_STEPS=", s)
    assert e > s
    return text[s:e]


def _run_block(tmp_path, os_release):
    osr = tmp_path / "os-release"
    if os_release is not None:
        osr.write_text(os_release)
    block = _release_block().replace("/etc/os-release", str(osr))
    prelude = (f'. "{RT_LIB}"\nfail() {{ echo "FAIL: $1"; exit 1; }}\n')
    r = subprocess.run(["bash", "-c", "set -euo pipefail\n" + prelude + block + '\necho "BOX_RELEASE=$BOX_RELEASE"'],
                       capture_output=True, text=True, timeout=30, env=dict(os.environ))
    return r


def test_the_release_is_resolved_before_anything_is_written():
    text = SETUP.read_text()
    block_at = text.find(START)
    assert 0 <= block_at < text.find("\nTOTAL_STEPS=") < text.find("\nensure_root_writable\n")
    # next to the other fail-early name resolutions, after the device name is resolved
    assert text.find('resolve_device_name "$DEVICE_NAME_ARG"') < block_at


@pytest.mark.parametrize("osr,want", [
    ('VERSION_ID="26.04"\nVERSION_CODENAME=resolute\nUBUNTU_CODENAME=resolute\n', "resolute"),
    ('VERSION_ID="24.04"\nVERSION_CODENAME=noble\nUBUNTU_CODENAME=noble\n', "noble"),
])
def test_an_appliance_release_resolves(tmp_path, osr, want):
    r = _run_block(tmp_path, osr)
    assert r.returncode == 0, r.stdout + r.stderr
    assert r.stdout.strip().splitlines()[-1] == f"BOX_RELEASE={want}", r.stdout


@pytest.mark.parametrize("osr", ['VERSION_CODENAME=plucky\n', 'NAME="Debian"\n', "", None])
def test_another_release_or_no_os_release_fails_before_any_write(tmp_path, osr):
    r = _run_block(tmp_path, osr)
    assert r.returncode == 1, r.stdout + r.stderr
    assert "FAIL: " in r.stdout and "not an appliance release" in r.stdout, r.stdout
    assert "issue 1598" in r.stdout and "BOX_RELEASE=" not in r.stdout, r.stdout


def test_step_15_holds_and_checks_the_line_of_the_box_release():
    code = _code(SETUP.read_text())
    assert 'apt-mark hold $(rt_kernel_line_held_metas "$BOX_RELEASE")' in code
    assert 'RT_UNHELD="$(rt_kernel_line_unheld_metas "$BOX_RELEASE")"' in code
    # no kernel-line call in setup-device falls back to the noble default
    for fn in ("rt_kernel_line_held_metas", "rt_kernel_line_unheld_metas", "rt_kernel_flavour",
               "rt_kernel_hwe_image_meta"):
        for ln in code.splitlines():
            if f"$({fn}" in ln:
                assert f'$({fn} "$BOX_RELEASE")' in ln, ln
