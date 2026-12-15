"""Issue 1598 -- the appliance's Ubuntu release choices live in ONE pure lib.

The owner decided (14.12.2026) that mediabox-besiedka-snv is installed straight on Ubuntu 26.04 LTS
(resolute) and the rest of the fleet follows once it proves itself. create-usb-linux.sh was noble-only.
scripts/lib/appliance-release.sh carries every release-specific choice as a row keyed on the release
codename; these tests pin the rows and the parser.

- noble keeps exactly today's values: the noble image, kernel line and debootstrap command must not move.
- resolute names the kernel line read from the real resolute archive (14.12.2026, a scratch resolute
  chroot): linux-lowlatency-7.0 -> linux-image-generic-7.0 + linux-headers-generic-7.0 + lowlatency-kernel.
- an unknown release or key prints nothing and fails, so a caller never guesses a package name.

Tier-0: stdlib + bash only.
"""
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
LIB = REPO / "scripts" / "lib" / "appliance-release.sh"

NOBLE = {
    "version_id": "24.04",
    "debootstrap_script": "",
    "kernel_flavour": "linux-lowlatency-hwe-24.04",
    "kernel_image_meta": "linux-image-generic-hwe-24.04",
    "kernel_headers_meta": "linux-headers-generic-hwe-24.04",
    "time_daemon_meta": "",
}
RESOLUTE = {
    "version_id": "26.04",
    "debootstrap_script": "gutsy",
    "kernel_flavour": "linux-lowlatency-7.0",
    "kernel_image_meta": "linux-image-generic-7.0",
    "kernel_headers_meta": "linux-headers-generic-7.0",
    "time_daemon_meta": "ubuntu-minimal",
}

RESOLUTE_OS_RELEASE = """PRETTY_NAME="Ubuntu 26.04 LTS"
NAME="Ubuntu"
VERSION_ID="26.04"
VERSION="26.04 (Resolute Raccoon)"
VERSION_CODENAME=resolute
ID=ubuntu
ID_LIKE=debian
UBUNTU_CODENAME=resolute
"""
NOBLE_OS_RELEASE = """PRETTY_NAME="Ubuntu 24.04.3 LTS"
NAME="Ubuntu"
VERSION_ID="24.04"
VERSION="24.04.3 LTS (Noble Numbat)"
VERSION_CODENAME=noble
ID=ubuntu
UBUNTU_CODENAME=noble
"""


def _lib(snippet, *args):
    """Source the lib under a caller's strict mode and run SNIPPET ($1.. = ARGS)."""
    return subprocess.run(["bash", "-c", f'set -euo pipefail\n. "{LIB}"\n{snippet}', "h", *args],
                          capture_output=True, text=True, timeout=30)


def _value(release, key):
    r = _lib('rc=0; appliance_release_value "$1" "$2" || rc=$?; printf "|RC=%s" "$rc"', release, key)
    assert r.returncode == 0, r.stderr
    out, _, rc = r.stdout.rpartition("|RC=")
    return int(rc), out


def test_the_releases_list_noble_first_as_the_default():
    r = _lib("appliance_releases")
    assert r.returncode == 0 and r.stdout.split() == ["noble", "resolute"], r


@pytest.mark.parametrize("key,want", sorted(NOBLE.items()))
def test_noble_keeps_exactly_todays_values(key, want):
    assert _value("noble", key) == (0, want)


@pytest.mark.parametrize("key,want", sorted(RESOLUTE.items()))
def test_resolute_names_the_archive_read_values(key, want):
    assert _value("resolute", key) == (0, want)


def test_every_release_answers_every_key():
    r = _lib("appliance_releases")
    for rel in r.stdout.split():
        for key in NOBLE:
            rc, _ = _value(rel, key)
            assert rc == 0, (rel, key)


def test_the_resolute_kernel_line_keeps_the_noble_shape():
    # the lowlatency meta of the line, its image + headers metas, all three distinct per release
    for rel in (NOBLE, RESOLUTE):
        assert rel["kernel_flavour"].startswith("linux-lowlatency-")
        assert rel["kernel_image_meta"].startswith("linux-image-generic-")
        assert rel["kernel_headers_meta"].startswith("linux-headers-generic-")
    # never the GA metas the noble planner reads as stale (rt_kernel_gather_remote_snippet)
    assert RESOLUTE["kernel_image_meta"] != "linux-image-generic"
    assert RESOLUTE["kernel_flavour"] != NOBLE["kernel_flavour"]


@pytest.mark.parametrize("release,key", [
    ("plucky", "kernel_flavour"), ("", "kernel_flavour"), ("Noble", "kernel_flavour"),
    ("noble", "kernel"), ("resolute", ""), ("noble resolute", "version_id"), ("*", "*"),
])
def test_an_unknown_release_or_key_prints_nothing_and_fails(release, key):
    assert _value(release, key) == (1, "")


def test_the_lib_is_source_only_and_strict_mode_safe():
    text = LIB.read_text()
    code = "\n".join(ln for ln in text.splitlines() if not ln.lstrip().startswith("#"))
    assert "set -euo pipefail" not in code
    r = _lib("true")
    assert r.returncode == 0 and r.stdout == "" and r.stderr == "", r


# --- os_release_codename ----------------------------------------------------------------------------

def _codename(text):
    r = _lib('rc=0; os_release_codename "$1" || rc=$?; printf "|RC=%s" "$rc"', text)
    assert r.returncode == 0, r.stderr
    out, _, rc = r.stdout.rpartition("|RC=")
    return int(rc), out


def test_the_codename_of_a_real_resolute_and_noble_os_release():
    assert _codename(RESOLUTE_OS_RELEASE) == (0, "resolute")
    assert _codename(NOBLE_OS_RELEASE) == (0, "noble")


def test_version_codename_wins_over_ubuntu_codename_in_any_order():
    assert _codename("UBUNTU_CODENAME=noble\nVERSION_CODENAME=resolute\n") == (0, "resolute")
    assert _codename("VERSION_CODENAME=resolute\nUBUNTU_CODENAME=noble\n") == (0, "resolute")


def test_ubuntu_codename_is_the_fallback_and_quotes_and_cr_are_stripped():
    assert _codename('UBUNTU_CODENAME="resolute"\n') == (0, "resolute")
    assert _codename("VERSION_CODENAME='noble'\r\n") == (0, "noble")
    assert _codename('VERSION_CODENAME=""\nUBUNTU_CODENAME=noble\n') == (0, "noble")


def test_no_codename_row_fails_and_prints_nothing():
    for text in ("", "\n", 'NAME="Ubuntu"\nVERSION_ID="26.04"\n', "XVERSION_CODENAME=noble\n",
                 " VERSION_CODENAME=noble\n"):
        assert _codename(text) == (1, ""), text


def test_the_text_is_parsed_never_executed(tmp_path):
    marker = tmp_path / "ran"
    text = f'VERSION_CODENAME=$(touch {marker})\nUBUNTU_CODENAME=noble\n'
    rc, out = _codename(text)
    assert not marker.exists()
    assert rc == 0 and out == f"$(touch {marker})", out
    # ... and appliance_release_value refuses that codename
    assert _value(out, "kernel_flavour") == (1, "")


def test_this_runners_os_release_parses():
    with open("/etc/os-release", encoding="utf-8") as f:
        rc, out = _codename(f.read())
    assert rc == 0 and out, out
