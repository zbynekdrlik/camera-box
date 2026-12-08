"""Issue 1577 (dstack #465): the NIC values AND the setter come from dstack, pinned by tag + sha256.

Round 2 (dstack v0.6.254, standard v11): camera-box ships no setter of its own. These tests pin the
contract camera-box relies on when it runs dstack's pinned setter (tools/linux/nic-standard-apply.py)
and grades with dstack's pinned checker: EEE + pause off on every wired NIC, an autonegotiated pause
kept on a `--no-dante` NIC (the cambox), a forced pause turned off there too, an unknown `--no-dante`
name sets nothing, and the checker given the SAME `--no-dante` list passes the box after the set.

Tier-0, no box: a fake sysfs, a stateful fake ethtool, the fixture bytes of the pinned tag.
"""
import hashlib
import json
import os
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import nic_standard_fakes_1577 as F  # noqa: E402

PIN_KEYS = {
    "DSTACK_NIC_STANDARD_TAG", "DSTACK_NIC_STANDARD_COMMIT", "DSTACK_NIC_STANDARD_VERSION",
    "DSTACK_NIC_STANDARD_JSON_SHA256", "DSTACK_NIC_STANDARD_CHECK_SHA256", "DSTACK_NIC_STANDARD_APPLY_SHA256",
}


def _sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


# ---- the pin -----------------------------------------------------------------------------------

def test_pin_names_a_tag_a_full_commit_and_the_sha256_of_all_three_files():
    keys = dict(line.split("=", 1) for line in F.PIN.read_text().splitlines() if line.strip())
    assert set(keys) == PIN_KEYS
    assert re.fullmatch(r"v\d+\.\d+\.\d+", keys["DSTACK_NIC_STANDARD_TAG"])
    assert re.fullmatch(r"[0-9a-f]{40}", keys["DSTACK_NIC_STANDARD_COMMIT"])
    for k in ("DSTACK_NIC_STANDARD_JSON_SHA256", "DSTACK_NIC_STANDARD_CHECK_SHA256", "DSTACK_NIC_STANDARD_APPLY_SHA256"):
        assert re.fullmatch(r"[0-9a-f]{64}", keys[k]), k


def test_fixtures_are_the_pinned_bytes_and_the_pinned_version():
    assert _sha(F.FIXTURES / "nic-standard.json") == F.pin_value("DSTACK_NIC_STANDARD_JSON_SHA256")
    assert _sha(F.FIXTURES / "nic-standard-check.py") == F.pin_value("DSTACK_NIC_STANDARD_CHECK_SHA256")
    assert _sha(F.FIXTURES / "nic-standard-apply.py") == F.pin_value("DSTACK_NIC_STANDARD_APPLY_SHA256")
    std = json.loads((F.FIXTURES / "nic-standard.json").read_text())
    assert str(std["version"]) == F.pin_value("DSTACK_NIC_STANDARD_VERSION")
    assert std["every_nic"]["linux"]["keys"] == ["pause:rx", "pause:tx"]


def test_camera_box_ships_no_setter_of_its_own():
    assert not (F.REPO / "scripts" / "nic_standard_apply.py").exists()


# ---- dstack's setter, as camera-box runs it -----------------------------------------------------

def _rig(tmp_path, kinds, nics, **kw):
    sysfs = F.make_sysfs(tmp_path / "sys", kinds)
    bindir, state, log = F.make_ethtool(tmp_path, nics, **kw)
    return sysfs, bindir, state, log


def _sets(log):
    return [ln for ln in log.read_text().splitlines() if ln.startswith(("--set-eee", "-A"))]


def test_sets_eee_and_pause_off_on_a_wired_nic_that_reads_on(tmp_path):
    sysfs, bindir, state, log = _rig(
        tmp_path, {"enp7s0": "wired"}, {"enp7s0": {"eee": "enabled - inactive", "pause": ["on", "on"]}})
    r = F.apply([], bindir, sysfs)
    assert r.returncode == 0, r.stdout + r.stderr
    assert F.state_of(state)["enp7s0"] == {"eee": "disabled", "pause": ["off", "off"], "autoneg": "off"}
    assert _sets(log) == ["--set-eee enp7s0 eee off", "-A enp7s0 autoneg off rx off tx off"]


def test_a_nic_already_in_the_standard_is_never_touched(tmp_path):
    sysfs, bindir, state, log = _rig(
        tmp_path, {"eth0": "wired"}, {"eth0": {"eee": "disabled", "pause": ["off", "off"]}})
    r = F.apply([], bindir, sysfs)
    assert r.returncode == 0, r.stdout
    assert _sets(log) == []


def test_wireless_and_virtual_nics_are_never_touched(tmp_path):
    kinds = {"wlan0": "wireless", "wlp1": "wifi-class", "vlan10": "virtual", "eth0": "wired"}
    nics = {k: {"eee": "enabled", "pause": ["on", "on"]} for k in kinds}
    sysfs, bindir, state, log = _rig(tmp_path, kinds, nics)
    assert F.apply([], bindir, sysfs).returncode == 0
    assert {ln.split()[1] for ln in _sets(log)} == {"eth0"}


def test_no_dante_keeps_an_autonegotiated_pause(tmp_path):
    """The cambox case (dstack 7.12.2026, camera-box issue 1234): a negotiated pause stays."""
    sysfs, bindir, state, log = _rig(
        tmp_path, {"enp1s0": "wired"}, {"enp1s0": {"eee": "disabled", "pause": ["on", "on"], "autoneg": "on"}})
    r = F.apply(["--no-dante", "enp1s0"], bindir, sysfs)
    assert r.returncode == 0, r.stdout
    assert _sets(log) == []
    assert "INFO  enp1s0  pause  kept:" in r.stdout


def test_no_dante_still_turns_a_forced_pause_off(tmp_path):
    sysfs, bindir, state, log = _rig(
        tmp_path, {"enp1s0": "wired"}, {"enp1s0": {"eee": "disabled", "pause": ["on", "on"], "autoneg": "off"}})
    r = F.apply(["--no-dante", "enp1s0"], bindir, sysfs)
    assert r.returncode == 0, r.stdout
    assert _sets(log) == ["-A enp1s0 autoneg off rx off tx off"]
    assert F.state_of(state)["enp1s0"]["pause"] == ["off", "off"]


def test_an_unknown_no_dante_name_sets_nothing(tmp_path):
    sysfs, bindir, state, log = _rig(
        tmp_path, {"eth0": "wired"}, {"eth0": {"eee": "enabled", "pause": ["on", "on"]}})
    r = F.apply(["--no-dante", "enp9s9"], bindir, sysfs)
    assert r.returncode == 1
    assert "FAIL  --no-dante enp9s9: no such wired NIC; nothing set" in r.stdout
    assert _sets(log) == []


def test_dry_run_changes_nothing_and_warns_each_link_reset(tmp_path):
    sysfs, bindir, state, log = _rig(
        tmp_path, {"enp7s0": "wired"}, {"enp7s0": {"eee": "disabled", "pause": ["on", "on"]}})
    r = F.apply(["--dry-run"], bindir, sysfs)
    assert r.returncode == 0, r.stdout
    assert "PLAN  enp7s0  pause" in r.stdout
    assert any(ln.startswith("WARN  enp7s0  pause:") for ln in r.stdout.splitlines()), r.stdout
    assert _sets(log) == []


def test_a_refused_set_exits_1_and_names_the_nic(tmp_path):
    sysfs, bindir, state, log = _rig(
        tmp_path, {"eth0": "wired"}, {"eth0": {"eee": "disabled", "pause": ["on", "on"]}}, fail_set=["eth0"])
    r = F.apply([], bindir, sysfs)
    assert r.returncode == 1
    assert "FAIL  eth0  pause:" in r.stdout


def test_a_plain_http_standard_or_an_unreadable_one_exits_2(tmp_path):
    sysfs, bindir, state, log = _rig(tmp_path, {}, {})
    assert F.apply([], bindir, sysfs, standard="http://example.invalid/nic-standard.json").returncode == 2
    assert F.apply([], bindir, sysfs, standard=tmp_path / "absent.json").returncode == 2


def _checker():
    import importlib.util
    spec = importlib.util.spec_from_file_location("nic_standard_check_1577", F.FIXTURES / "nic-standard-check.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_after_the_set_dstacks_checker_with_the_same_no_dante_passes_the_cambox(tmp_path, monkeypatch, capsys):
    """A cambox shape: two onboard ports, the cable in one (negotiated pause on), the other down with a
    forced pause. FAIL before; after the setter with `--no-dante` for both, the checker given the SAME
    list exits 0 (the negotiated pause INFO, never a FAIL)."""
    sysfs, bindir, state, log = _rig(
        tmp_path, {"enp1s0": "wired", "enp2s0": "wired-down"},
        {"enp1s0": {"eee": "enabled - active", "pause": ["on", "on"], "autoneg": "on"},
         "enp2s0": {"eee": "disabled", "pause": ["on", "off"], "autoneg": "off"}})
    monkeypatch.setenv("PATH", f"{bindir}:{os.environ['PATH']}")
    chk = _checker()
    nd = ["--no-dante", "enp1s0", "--no-dante", "enp2s0"]
    argv = ["--standard", str(F.standard_path()), *nd]
    assert chk.main(argv, sysfs=str(sysfs)) == 1
    assert "FAIL" in capsys.readouterr().out
    assert F.apply(nd, bindir, sysfs).returncode == 0
    rc = chk.main(argv, sysfs=str(sysfs))
    out = capsys.readouterr().out
    assert rc == 0, out
    assert not [ln for ln in out.splitlines() if ln.startswith("FAIL")], out
    assert F.state_of(state)["enp1s0"]["pause"] == ["on", "on"]
    assert F.state_of(state)["enp2s0"]["pause"] == ["off", "off"]
    # without the list the same box is red: the negotiated pause is a FAIL for a NIC with a Dante leg
    assert chk.main(["--standard", str(F.standard_path())], sysfs=str(sysfs)) == 1
