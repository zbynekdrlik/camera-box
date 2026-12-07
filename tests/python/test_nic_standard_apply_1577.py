"""Issue 1577 (dstack #465): the NIC values come from dstack's ONE standard, pinned by tag + sha256.

Tier-0, no box: a fake sysfs, a stateful fake ethtool, a file:// mirror of the pinned dstack tag.
"""
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import nic_standard_fakes_1577 as F  # noqa: E402


def _sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


# ---- the pin -----------------------------------------------------------------------------------

def test_pin_names_a_tag_a_full_commit_and_both_sha256():
    keys = dict(line.split("=", 1) for line in F.PIN.read_text().splitlines() if line.strip())
    assert set(keys) == {
        "DSTACK_NIC_STANDARD_TAG", "DSTACK_NIC_STANDARD_COMMIT", "DSTACK_NIC_STANDARD_VERSION",
        "DSTACK_NIC_STANDARD_JSON_SHA256", "DSTACK_NIC_STANDARD_CHECK_SHA256",
    }
    assert re.fullmatch(r"v\d+\.\d+\.\d+", keys["DSTACK_NIC_STANDARD_TAG"])
    assert re.fullmatch(r"[0-9a-f]{40}", keys["DSTACK_NIC_STANDARD_COMMIT"])
    for k in ("DSTACK_NIC_STANDARD_JSON_SHA256", "DSTACK_NIC_STANDARD_CHECK_SHA256"):
        assert re.fullmatch(r"[0-9a-f]{64}", keys[k]), k


def test_fixtures_are_the_pinned_bytes_and_the_pinned_version():
    assert _sha(F.FIXTURES / "nic-standard.json") == F.pin_value("DSTACK_NIC_STANDARD_JSON_SHA256")
    assert _sha(F.FIXTURES / "nic-standard-check.py") == F.pin_value("DSTACK_NIC_STANDARD_CHECK_SHA256")
    std = json.loads((F.FIXTURES / "nic-standard.json").read_text())
    assert str(std["version"]) == F.pin_value("DSTACK_NIC_STANDARD_VERSION")
    assert std["every_nic"]["linux"]["keys"] == ["pause:rx", "pause:tx"]


# ---- the setter --------------------------------------------------------------------------------

def _rig(tmp_path, kinds, nics, **kw):
    sysfs = F.make_sysfs(tmp_path / "sys", kinds)
    bindir, state, log = F.make_ethtool(tmp_path, nics, **kw)
    return sysfs, bindir, state, log


def test_sets_eee_and_pause_off_on_a_wired_nic_that_reads_on(tmp_path):
    sysfs, bindir, state, log = _rig(
        tmp_path, {"enp7s0": "wired"}, {"enp7s0": {"eee": "enabled - inactive", "pause": ["on", "on"]}})
    r = F.apply([], bindir, sysfs)
    assert r.returncode == 0, r.stdout + r.stderr
    assert F.state_of(state)["enp7s0"] == {"eee": "disabled", "pause": ["off", "off"]}
    sets = [ln for ln in log.read_text().splitlines() if ln.startswith(("--set-eee", "-A"))]
    assert sets == ["--set-eee enp7s0 eee off", "-A enp7s0 rx off tx off"]
    assert "link UP" in r.stdout


def test_a_nic_already_in_the_standard_is_never_touched(tmp_path):
    sysfs, bindir, state, log = _rig(
        tmp_path, {"eth0": "wired"}, {"eth0": {"eee": "disabled", "pause": ["off", "off"]}})
    r = F.apply([], bindir, sysfs)
    assert r.returncode == 0
    assert not [ln for ln in log.read_text().splitlines() if ln.startswith(("--set-eee", "-A"))]
    assert "OK    eth0" in r.stdout


def test_only_the_pause_row_that_reads_on_is_set(tmp_path):
    sysfs, bindir, state, log = _rig(
        tmp_path, {"eth0": "wired"}, {"eth0": {"eee": "disabled", "pause": ["off", "on"]}})
    assert F.apply([], bindir, sysfs).returncode == 0
    assert "-A eth0 tx off" in log.read_text().splitlines()


def test_not_supported_is_in_the_standard_and_never_set(tmp_path):
    sysfs, bindir, state, log = _rig(
        tmp_path, {"eth0": "wired"}, {"eth0": {"eee": "not supported", "pause": "not supported"}})
    r = F.apply([], bindir, sysfs)
    assert r.returncode == 0, r.stdout
    assert not [ln for ln in log.read_text().splitlines() if ln.startswith(("--set-eee", "-A"))]


def test_wireless_virtual_and_non_ethernet_are_not_wired(tmp_path):
    kinds = {"wlan0": "wireless", "wlp1": "wifi-class", "vlan10": "virtual", "can0": "type772", "eth0": "wired"}
    nics = {k: {"eee": "enabled", "pause": ["on", "on"]} for k in kinds}
    sysfs, bindir, state, log = _rig(tmp_path, kinds, nics)
    assert F.apply([], bindir, sysfs).returncode == 0
    touched = {ln.split()[1] for ln in log.read_text().splitlines()}
    assert touched == {"eth0"}


def test_a_named_non_wired_iface_is_skipped_exit_0(tmp_path):
    sysfs, bindir, state, log = _rig(tmp_path, {"vlan10": "virtual"}, {})
    r = F.apply(["vlan10"], bindir, sysfs)
    assert r.returncode == 0 and "SKIP  vlan10" in r.stdout
    assert log.read_text() == ""


def test_a_named_iface_limits_the_run(tmp_path):
    kinds = {"eth0": "wired", "eth1": "wired"}
    nics = {k: {"eee": "enabled", "pause": ["on", "on"]} for k in kinds}
    sysfs, bindir, state, log = _rig(tmp_path, kinds, nics)
    assert F.apply(["eth1"], bindir, sysfs).returncode == 0
    assert F.state_of(state)["eth0"]["pause"] == ["on", "on"]
    assert F.state_of(state)["eth1"]["pause"] == ["off", "off"]


def test_dry_run_changes_nothing_and_names_the_plan(tmp_path):
    sysfs, bindir, state, log = _rig(
        tmp_path, {"enp7s0": "wired"}, {"enp7s0": {"eee": "disabled", "pause": ["on", "on"]}})
    r = F.apply(["--dry-run"], bindir, sysfs)
    assert r.returncode == 0
    assert "PLAN  enp7s0: ethtool -A enp7s0 rx off tx off (link UP" in r.stdout
    assert F.state_of(state)["enp7s0"]["pause"] == ["on", "on"]


def test_a_down_link_carries_no_renegotiation_warning(tmp_path):
    sysfs, bindir, state, log = _rig(
        tmp_path, {"eth0": "wired-down"}, {"eth0": {"eee": "disabled", "pause": ["on", "on"]}})
    r = F.apply([], bindir, sysfs)
    assert r.returncode == 0 and "link UP" not in r.stdout


def test_a_refused_set_exits_1_and_names_the_nic(tmp_path):
    sysfs, bindir, state, log = _rig(
        tmp_path, {"eth0": "wired"}, {"eth0": {"eee": "disabled", "pause": ["on", "on"]}}, fail_set=["eth0"])
    r = F.apply([], bindir, sysfs)
    assert r.returncode == 1
    assert "FAIL  eth0: ethtool -A eth0 rx off tx off exited 75" in r.stdout
    assert "still outside the standard" in r.stdout


def test_an_unreadable_nic_exits_1(tmp_path):
    sysfs, bindir, state, log = _rig(
        tmp_path, {"eth0": "wired"}, {"eth0": {"eee": "disabled", "pause": ["off", "off"]}}, unreadable=["eth0"])
    r = F.apply([], bindir, sysfs)
    assert r.returncode == 1 and "EEE unreadable" in r.stdout


def _standard_with(tmp_path, mutate):
    std = json.loads(F.standard_path().read_text())
    mutate(std)
    p = tmp_path / "std.json"
    p.write_text(json.dumps(std))
    return p


def test_an_unknown_every_nic_key_exits_2_naming_it(tmp_path):
    p = _standard_with(tmp_path, lambda s: s["every_nic"]["linux"]["keys"].append("ring:rx"))
    sysfs, bindir, state, log = _rig(tmp_path, {"eth0": "wired"}, {"eth0": {"eee": "disabled", "pause": ["off", "off"]}})
    r = F.apply([], bindir, sysfs, standard=p)
    assert r.returncode == 2 and "ring:rx" in r.stdout and "ask dstack" in r.stdout
    assert log.read_text() == ""


def test_an_unknown_schema_or_unreadable_standard_exits_2(tmp_path):
    p = _standard_with(tmp_path, lambda s: s.update(schema="dstack-nic-standard/3"))
    sysfs, bindir, state, log = _rig(tmp_path, {}, {})
    assert F.apply([], bindir, sysfs, standard=p).returncode == 2
    assert F.apply([], bindir, sysfs, standard=tmp_path / "absent.json").returncode == 2


def test_pause_off_values_come_from_the_standard_not_the_setter(tmp_path):
    # a standard that also accepts "on" leaves an on NIC alone: the setter holds no value of its own
    p = _standard_with(tmp_path, lambda s: s["every_nic"]["linux"]["off"].append("on"))
    sysfs, bindir, state, log = _rig(tmp_path, {"eth0": "wired"}, {"eth0": {"eee": "disabled", "pause": ["on", "on"]}})
    assert F.apply([], bindir, sysfs, standard=p).returncode == 0
    assert F.state_of(state)["eth0"]["pause"] == ["on", "on"]


def _checker():
    import importlib.util
    spec = importlib.util.spec_from_file_location("nic_standard_check_1577", F.FIXTURES / "nic-standard-check.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_after_the_set_dstacks_own_checker_passes_the_box(tmp_path, monkeypatch, capsys):
    """The setter's result is graded by dstack's pinned checker on the same fake sysfs + ethtool:
    FAIL (rc 1) before, every row PASS (rc 0) after."""
    sysfs, bindir, state, log = _rig(
        tmp_path, {"enp7s0": "wired", "eno1": "wired-down"},
        {"enp7s0": {"eee": "enabled - active", "pause": ["on", "on"]},
         "eno1": {"eee": "disabled", "pause": ["on", "off"]}})
    monkeypatch.setenv("PATH", f"{bindir}:{os.environ['PATH']}")
    chk = _checker()
    argv = ["--standard", str(F.standard_path())]
    assert chk.main(argv, sysfs=str(sysfs)) == 1
    assert "FAIL" in capsys.readouterr().out
    assert F.apply([], bindir, sysfs).returncode == 0
    rc = chk.main(argv, sysfs=str(sysfs))
    out = capsys.readouterr().out
    assert rc == 0, out
    assert not [ln for ln in out.splitlines() if ln.startswith("FAIL")], out
    assert sum(ln.startswith("PASS") for ln in out.splitlines()) == 6, out
