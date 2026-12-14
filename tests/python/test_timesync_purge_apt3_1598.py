"""Issue 1598 -- the #591 timesync purge leaves NO daemon on resolute (apt 3) either.

The first resolute build (create-usb-linux.sh --release resolute, 14.12.2026) ended with chrony
installed: resolute's debootstrap ships chrony (ubuntu-minimal Depends: chrony | time-daemon), and
apt 3's solver keeps ubuntu-minimal satisfied by INSTALLING another time-daemon when one is purged:
    apt-get purge -y chrony  -> "REMOVED: chrony*  NEW: ntpsec python3-ntp"
    apt-get purge -y ntpsec  -> "REMOVED: ntpsec*  NEW: chrony"
The loop's every step "succeeded", so its dpkg --force-depends fallback never ran and the image kept a
second clock daemon (masked), which verify-device (r) hard-fails (#591: dantesync is the SOLE timesync
authority). Noble's apt 2.8 removes ubuntu-minimal instead of installing a provider.

Fix, the same in the base image (create-usb chroot) and setup-device STEP 17: purge the ubuntu-minimal
metapackage BEFORE the daemon loop (its dependencies stay installed), so purging a daemon never pulls
another in; and the image build CHECKS afterwards that none of the daemons is installed (fail loud,
never a silent second clock).

Tier-0: the scripts' text, stdlib only.
"""
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
CREATE_USB = REPO / "scripts" / "create-usb-linux.sh"
SETUP = REPO / "scripts" / "setup-device.sh"
LOOP = "for _ts in systemd-timesyncd chrony ntp ntpsec openntpd; do"
META_PURGE = "apt-get purge -y ubuntu-minimal"


def _code(text):
    return "\n".join(ln for ln in text.splitlines() if not ln.lstrip().startswith("#"))


def _setup_sh(text):
    s = text.find("<< 'SETUP_EOF'")
    e = text.find("\nSETUP_EOF\n", s)
    assert 0 <= s < e
    return text[s:e]


def test_the_image_purges_ubuntu_minimal_before_the_daemon_loop():
    setup = _code(_setup_sh(CREATE_USB.read_text()))
    # the purge loop, then the verification loop over the same set (the third test below)
    assert setup.count(LOOP) == 2
    assert 0 <= setup.find(META_PURGE) < setup.find(LOOP), "ubuntu-minimal goes first"


def test_setup_device_purges_ubuntu_minimal_before_the_daemon_loop():
    code = _code(SETUP.read_text())
    assert code.count(LOOP) == 1
    assert 0 <= code.find(META_PURGE) < code.find(LOOP), "ubuntu-minimal goes first"


def test_the_image_build_fails_when_a_timesync_daemon_is_left_installed():
    setup = _code(_setup_sh(CREATE_USB.read_text()))
    tail = setup[setup.find('echo "Verifying installation..."'):]
    assert "for _ts in systemd-timesyncd chrony ntp ntpsec openntpd; do" in tail
    check = tail[tail.find("for _ts in systemd-timesyncd chrony ntp ntpsec openntpd; do"):]
    check = check[:check.find("\ndone")]
    assert "rt_kernel_pkg_installed" in check and "ERRORS=$((ERRORS+1))" in check, check
