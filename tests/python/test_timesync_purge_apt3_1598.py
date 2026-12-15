"""Issue 1598 -- the #591 timesync purge leaves NO daemon on resolute (apt 3) either.

The first resolute build (create-usb-linux.sh --release resolute, 14.12.2026) ended with chrony
installed: resolute's debootstrap ships chrony (ubuntu-minimal Depends: chrony | time-daemon), and
apt 3's solver keeps ubuntu-minimal satisfied by INSTALLING another time-daemon when one is purged:
    apt-get purge -y chrony  -> "REMOVED: chrony*  NEW: ntpsec python3-ntp"
    apt-get purge -y ntpsec  -> "REMOVED: ntpsec*  NEW: chrony"
The loop's every step "succeeded", so its dpkg --force-depends fallback never ran and the image kept a
second clock daemon (masked), which verify-device (r) hard-fails (#591: dantesync is the SOLE timesync
authority). Noble's ubuntu-minimal (1.539) has NO time-daemon dependency (read in a scratch noble
chroot, 14.12.2026: `apt-get -s purge systemd-timesyncd` purges only timesyncd), so noble never had
the problem -- and must keep its ubuntu-minimal.

Fix, the same in the base image (create-usb chroot) and setup-device STEP 17: purge the metapackage the
release table names (appliance_release_value REL time_daemon_meta: resolute ubuntu-minimal, noble
none) BEFORE the daemon loop (its dependencies stay installed), so purging a daemon never pulls another
in; and the image build CHECKS afterwards that none of the daemons is installed (fail loud, never a
silent second clock).

Tier-0: the scripts' text, stdlib only.
"""
import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
CREATE_USB = REPO / "scripts" / "create-usb-linux.sh"
SETUP = REPO / "scripts" / "setup-device.sh"
LOOP = "for _ts in systemd-timesyncd chrony ntp ntpsec openntpd; do"
META_PURGE = 'apt-get purge -y "$_TD_META"'
BOX_LIB = REPO / "scripts" / "lib" / "dsync-box-install.sh"
RELEASE_LIB = REPO / "scripts" / "lib" / "appliance-release.sh"


def _code(text):
    return "\n".join(ln for ln in text.splitlines() if not ln.lstrip().startswith("#"))


def _setup_device():
    """setup-device.sh with the STEP 17 lib functions spliced in at their call (issue 1598: the purge and
    the pinned install moved into scripts/lib/dsync-box-install.sh, shared with mediabox-dsync.sh)."""
    out = []
    for line in SETUP.read_text().splitlines():
        call = line.split(" ", 1)[0]
        if call.startswith("dsync_box_"):
            lib = BOX_LIB.read_text()
            a = lib.index(f"\n{call}() {{\n")
            out.append(lib[a:lib.index("\n}\n", a)])
        out.append(line)
    return "\n".join(out)


def _setup_sh(text):
    s = text.find("<< 'SETUP_EOF'")
    e = text.find("\nSETUP_EOF\n", s)
    assert 0 <= s < e
    return text[s:e]


def _meta(release):
    r = subprocess.run(["bash", "-c", f'set -euo pipefail; . "{RELEASE_LIB}"; '
                        'appliance_release_value "$1" time_daemon_meta', "h", release],
                       capture_output=True, text=True, timeout=30)
    return r.returncode, r.stdout


def test_the_release_table_names_the_time_daemon_metapackage():
    assert _meta("resolute") == (0, "ubuntu-minimal")
    assert _meta("noble") == (0, ""), "noble's ubuntu-minimal has no time-daemon dependency: kept"
    assert _meta("plucky") == (1, "")


def test_the_image_purges_the_release_metapackage_before_the_daemon_loop():
    setup = _code(_setup_sh(CREATE_USB.read_text()))
    # the purge loop, then the verification loop over the same set (the third test below)
    assert setup.count(LOOP) == 2
    assert '_TD_META="$(appliance_release_value "$APPLIANCE_RELEASE" time_daemon_meta)"' in setup
    assert 0 <= setup.find(META_PURGE) < setup.find(LOOP), "the metapackage goes first"
    assert "purge -y ubuntu-minimal" not in setup, "never a literal: noble keeps its ubuntu-minimal"


def test_setup_device_purges_the_release_metapackage_before_the_daemon_loop():
    code = _code(_setup_device())
    assert code.count(LOOP) == 1
    assert '_TD_META="$(appliance_release_value "$BOX_RELEASE" time_daemon_meta)"' in code
    assert 0 <= code.find(META_PURGE) < code.find(LOOP), "the metapackage goes first"
    assert "purge -y ubuntu-minimal" not in code, "never a literal: noble keeps its ubuntu-minimal"


def test_the_image_build_fails_when_a_timesync_daemon_is_left_installed():
    setup = _code(_setup_sh(CREATE_USB.read_text()))
    tail = setup[setup.find('echo "Verifying installation..."'):]
    assert "for _ts in systemd-timesyncd chrony ntp ntpsec openntpd; do" in tail
    check = tail[tail.find("for _ts in systemd-timesyncd chrony ntp ntpsec openntpd; do"):]
    check = check[:check.find("\ndone")]
    assert "rt_kernel_pkg_installed" in check and "ERRORS=$((ERRORS+1))" in check, check
