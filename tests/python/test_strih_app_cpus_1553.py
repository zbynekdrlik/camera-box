"""Issue 1553 -- on a stream box no program runs on the core that empties the rig network card.

stream-pp, 17.12.2026, off air, stream + recording, the same load as the 16.12. service (72 % of the PC): with programs
free to run anywhere the USB card dropped 227 packets in 130 s and 8 pictures were damaged; with every program off
CPUs 0-1 (the card's interrupt core, both threads) it dropped none. The same was measured on 29.11.2026 and never
became a setting."""
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent.parent
LIBS = ("strih-box-facts.sh", "strih-provision.sh", "strih-app-cpus.sh")


def _tree(tmp_path, siblings, online, pid1):
    r = tmp_path / "root"
    for cpu, sib in siblings.items():
        d = r / f"sys/devices/system/cpu/cpu{cpu}/topology"
        d.mkdir(parents=True)
        (d / "thread_siblings_list").write_text(sib + "\n")
    (r / "sys/devices/system/cpu/online").write_text(online + "\n")
    (r / "proc/1").mkdir(parents=True)
    (r / "proc/1/status").write_text(f"Name:\tsystemd\nCpus_allowed_list:\t{pid1}\n")
    return r


def _bash(root, body, box):
    src = "".join(f'. "{ROOT}/scripts/lib/{n}"\n' for n in LIBS)
    rows = 'ok() { echo "PASS $1"; }\nbad() { echo "FAIL $1"; }\nnote() { echo "NOTE $1"; }\n'
    return subprocess.run(["bash", "-c", f'set -euo pipefail\n{src}{rows}strih_box_load {box}\n{body}'], capture_output=True, text=True,
                          env={"PATH": "/usr/bin:/bin", "HOME": str(root), "STRIH_APP_CPUS_ROOT": str(root), "STRIH_APP_CPUS_OWNER": ""}, timeout=60)


PP = ({0: "0-1", 1: "0-1"}, "0-11")
# stream-snv (i7-12700H, read live 17.12.2026 10:2x): the card's single xhci IRQ sat on CPU 1, while its housekeeping set is
# 0-1,12-19 and the re-balance may put it on any of them. Programs stay off every CPU that may take it.
SNV = ({0: "0-1", 1: "0-1", **{c: str(c) for c in range(12, 20)}}, "0-19")


@pytest.mark.parametrize("box, tree, want", [("stream-pp", PP, "2-11"), ("stream-snv", SNV, "2-11"), ("strih-pp", PP, "none"), ("strih-snv", PP, "none")])
def test_programs_stay_off_the_network_cards_core(tmp_path, box, tree, want):
    r = _bash(_tree(tmp_path, *tree, "0-11"), "strih_app_cpus_want", box)
    assert r.returncode == 0 and r.stdout.strip() == want, (box, r.stdout, r.stderr)


def test_an_unreadable_core_is_an_error_never_a_guess(tmp_path):
    r = _bash(_tree(tmp_path, {0: "0-1"}, "0-11", "0-11"), "strih_app_cpus_want", "stream-pp")
    assert r.returncode != 0 and r.stdout == "" and "CPU 1" in r.stderr, (r.stdout, r.stderr)


def test_the_setting_is_the_service_managers_default(tmp_path):
    root = _tree(tmp_path, *PP, "0-11")
    r = _bash(root, "strih_app_cpus_install", "stream-pp")
    assert r.returncode == 0, r.stderr
    f = root / "etc/systemd/system.conf.d/55-camera-box-app-cpus.conf"
    assert "[Manager]\nCPUAffinity=2-11\n" in f.read_text()
    assert "next boot" in r.stdout
    again = _bash(root, "strih_app_cpus_install", "stream-pp")
    assert again.returncode == 0 and "next boot" not in again.stdout


def test_a_box_without_the_rule_loses_only_our_file(tmp_path):
    root = _tree(tmp_path, *PP, "0-11")
    _bash(root, "strih_app_cpus_install", "stream-pp")
    f = root / "etc/systemd/system.conf.d/55-camera-box-app-cpus.conf"
    assert _bash(root, "strih_app_cpus_install", "strih-pp").returncode == 0 and not f.exists()
    f.write_text("[Manager]\nCPUAffinity=3\n")
    assert _bash(root, "strih_app_cpus_install", "strih-pp").returncode == 0 and f.exists(), "somebody else's file stays"


@pytest.mark.parametrize("pid1, verdict", [("2-11", "PASS"), ("0-11", "FAIL"), ("0,2-11", "FAIL")])
def test_verify_reads_what_really_runs(tmp_path, pid1, verdict):
    root = _tree(tmp_path, *PP, pid1)
    _bash(root, "strih_app_cpus_install", "stream-pp")
    r = _bash(root, "strih_app_cpus_row", "stream-pp")
    assert r.stdout.startswith(verdict) and "(hk-apps)" in r.stdout, r.stdout + r.stderr
    assert verdict == "PASS" or "reboot" in r.stdout


def test_verify_fails_a_missing_setting_and_is_silent_elsewhere(tmp_path):
    root = _tree(tmp_path, *PP, "2-11")
    assert _bash(root, "strih_app_cpus_row", "stream-pp").stdout.startswith("FAIL")
    assert _bash(root, "strih_app_cpus_row", "strih-pp").stdout == ""


def test_setup_and_verify_call_it():
    lib = (ROOT / "scripts/lib/strih-housekeeping.sh").read_text()
    assert "strih_app_cpus_install" in lib and "strih_app_cpus_row" in lib
