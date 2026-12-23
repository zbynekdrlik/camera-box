"""Issue 1372 part B -- the version gate and the fleet upgrader derive their nodes from the ONE fleet.

`dantesync-version-gate.sh --fleet` and `dantesync-fleet-upgrade.sh --fleet` add every node of
scripts/lib/dantesync-fleet.sh (every camera, dev1, the OBS boxes, the PP boxes, alex-nb on the audio
VLAN) that the command line did not already name; the explicit --linux/--win/--local arms are
unchanged (byte-compatible). A node whose fleet row names its own ssh credential (a credvar) is
reached with THAT variable's value, never the fleet default -- proven here with a PATH `sshpass`
stub that records the password each target was dialled with. issue 1487: mbc + fohabl (fohabl was
the one credvar row) are dsync's since 15.11.2026, so the credvar tests add a test-only row `credpc`.

Tier-0: fixture seams + PATH stubs, no box, no network.
"""
import os
import pathlib
import stat
import re
import subprocess

import pytest
# issue 1584: the SNV boxes' addresses are read from their facts (the renumber), never typed here.
from snv_facts_1584 import STREAM_SNV as STREAM, STRIH_SNV as STRIH  # noqa: E402

_ROOT = pathlib.Path(__file__).resolve().parents[2]
_GATE = _ROOT / "scripts" / "dantesync-version-gate.sh"
_UPGRADE = _ROOT / "scripts" / "dantesync-fleet-upgrade.sh"
_LIB = _ROOT / "scripts" / "lib" / "dantesync-fleet.sh"
# The ONE pin, read from the gate script itself so a fleet roll (a pin bump) never strands this test.
_PIN = re.search(r'DANTESYNC_VERSION_PIN="\$\{DANTESYNC_VERSION_PIN:-([0-9.]+)\}"', _GATE.read_text()).group(1)
_WIN = ("stream-snv", "resolume-snv", "alex-nb", "credpc")
# The committed table + ONE test-only row that names its own ssh credential (no committed row does).
_TABLE = re.search(r'DANTESYNC_FLEET="\$\{DANTESYNC_FLEET:-(.*?)\}"', _LIB.read_text(), re.S).group(1)
_CRED_TABLE = _TABLE + "\ncredpc|10.77.7.31|windows|audio|always|master|DANTESYNC_CREDPC_SSH_PASS"


def _stub_bin(tmp_path, versions):
    """PATH stubs: `sshpass` records `<target> <password>` and answers `dantesync <v>` per target
    ip (versions: ip -> version); `dantesync` answers the local read; gh is absent (tray/lag UNKNOWN)."""
    b = tmp_path / "bin"
    b.mkdir()
    log = tmp_path / "sshpass.log"
    arms = "".join(f'    *@{ip}) echo "dantesync {v}" ;;\n' for ip, v in versions.items())
    (b / "sshpass").write_text(
        "#!/usr/bin/env bash\n"
        'pw="$2"; shift 2\n'
        'target=""\n'
        'for a in "$@"; do case "$a" in *@*) target="$a"; break ;; esac; done\n'
        f'printf "%s %s\\n" "$target" "$pw" >> "{log}"\n'
        'case "$target" in\n' + arms + "    *) exit 255 ;;\nesac\n")
    (b / "dantesync").write_text(f'#!/usr/bin/env bash\necho "dantesync {versions.get("local", _PIN)}"\n')
    for f in b.iterdir():
        f.chmod(f.stat().st_mode | stat.S_IEXEC)
    return b, log


_IPS = {"cam1": "10.77.9.61", "cam2": "10.77.9.62", "cam3": "10.77.9.63", "cam4": "10.77.9.64",
        "cam5": "10.77.9.65", "cam6": "10.77.9.66", "cam7": "10.77.9.67", "strih-snv": STRIH,
        "stream-snv": STREAM, "resolume-snv": "resolume.lan", "alex-nb": "10.77.7.109"}


def _env(tmp_path, bindir, **over):
    e = {k: v for k, v in os.environ.items()
         if not k.startswith(("DANTESYNC_", "OBS_FLEET", "CAMBOX_OFFLINE_ACK", "WIN_SSH_USER"))}
    e.update({
        "PATH": f"{bindir}:/usr/bin:/bin",
        "OBS_FLEET_HOME": "strih-snv stream-snv resolume-snv alex-nb",
        "DANTESYNC_FLEET_CRED_FILE": str(tmp_path / "none.env"),
        "DANTESYNC_VERSION_GATE_SSH_PASS": "fleet-default",
        "DANTESYNC_TRAY_EXPECTED_SHA": "a" * 64,
        "DANTESYNC_NEWEST_RELEASE": _PIN,
        "DANTESYNC_FLEET_SCAN_CMD": "/bin/true",  # issue 1372: the outside-fleet scan stays off the network
        "DANTESYNC_CREDPC_SSH_PASS": "cred-secret",
    })
    for n in _WIN:
        e[f"DANTESYNC_TRAY_SHA_{n.upper().replace('-', '_')}"] = "a" * 64
    e.update(over)
    return e


def _gate(tmp_path, versions, *args, **env):
    bindir, log = _stub_bin(tmp_path, versions)
    fleet = tmp_path / "rig-fleet.txt"
    fleet.write_text("")
    r = subprocess.run(["bash", str(_GATE), "--pin", _PIN, "--fleet-file", str(fleet), *args],
                       capture_output=True, text=True, env=_env(tmp_path, bindir, **env))
    return r, (log.read_text() if log.exists() else "")


def _all_on_pin(**over):
    v = {ip: _PIN for ip in _IPS.values()}
    v.update(over)
    return v


# issue 1413: cam1/cam4/cam6/cam7 moved to Poprad -- `reach` rows, away unless OBS_FLEET_HOME names them.
_PP_CAMS = ("cam1", "cam4", "cam6", "cam7")


@pytest.mark.separate_layout
def test_gate_fleet_reads_every_node_including_the_audio_vlan(tmp_path):
    r, _ = _gate(tmp_path, _all_on_pin(), "--fleet")
    assert r.returncode == 0, r.stdout + r.stderr
    for name in _IPS:
        if name in _PP_CAMS:
            assert f"  {name} SKIPPED (unreachable" in r.stdout, (name, r.stdout)
            continue
        assert f"  {name} " in r.stdout, (name, r.stdout)
    assert "  dev1 " in r.stdout
    # issue 1487: iem-snv + companion-snv left the table, and since 15.11.2026 mbc + fohabl too
    assert "GATE PASS — 8 box(es)" in r.stdout
    assert not re.search(r"^\s+(mbc|fohabl)\s", r.stdout, re.M), r.stdout


def test_gate_fleet_a_credvar_row_is_dialled_with_its_own_credential(tmp_path):
    r, log = _gate(tmp_path, _all_on_pin(**{"10.77.7.31": _PIN}), "--fleet", DANTESYNC_FLEET=_CRED_TABLE)
    assert r.returncode == 0, r.stdout + r.stderr
    dials = dict(line.split(" ", 1) for line in log.splitlines())
    assert dials["master@10.77.7.31"] == "cred-secret"
    from rig_layout_tree_1569 import committed_off
    cam = next(c for c in ("cam2", "cam3", "cam5") if c not in committed_off())  # an SNV camera row (issue 1569)
    assert dials[f"root@{_IPS[cam]}"] == "fleet-default"
    assert dials["alexnb@10.77.7.109"] == "fleet-default"
    for off in committed_off():  # on no strih, so no fleet row: never dialled
        assert f"root@{_IPS[off]}" not in dials, off


def test_gate_fleet_missing_credvar_value_is_unknown_never_the_default(tmp_path):
    r, log = _gate(tmp_path, _all_on_pin(**{"10.77.7.31": _PIN}), "--fleet", DANTESYNC_FLEET=_CRED_TABLE,
                   DANTESYNC_CREDPC_SSH_PASS="")
    assert r.returncode == 11, r.stdout + r.stderr
    assert "credpc" in r.stdout and "UNKNOWN" in r.stdout
    assert "master@10.77.7.31 fleet-default" not in log


def test_gate_fleet_a_stale_audio_node_drifts(tmp_path):
    r, _ = _gate(tmp_path, _all_on_pin(**{"10.77.7.109": "1.8.53"}), "--fleet")
    assert r.returncode == 20, r.stdout + r.stderr
    assert "alex-nb" in r.stdout and "1.8.53" in r.stdout and "DRIFT" in r.stdout


def test_gate_fleet_never_dials_the_nodes_dsync_owns(tmp_path):
    """issue 1487, 15.11.2026: mbc + fohabl are dsync's completely -- no row, no read, no section."""
    r, log = _gate(tmp_path, _all_on_pin(**{"10.77.7.32": "1.8.53", "10.77.7.30": "1.8.53"}), "--fleet")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "10.77.7.32" not in log and "10.77.7.30" not in log
    assert "nodes dsync upgrades itself" not in r.stdout
    assert "SELF-" not in r.stdout + r.stderr


def test_gate_fleet_skips_an_away_traveling_box(tmp_path):
    r, log = _gate(tmp_path, _all_on_pin(), "--fleet", OBS_FLEET_HOME="strih-snv stream-snv")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "resolume-snv SKIPPED (traveling box away" in r.stdout
    assert "resolume.lan" not in log


def test_gate_fleet_never_duplicates_an_explicitly_named_node(tmp_path):
    r, log = _gate(tmp_path, _all_on_pin(), "--linux", "cam1=root@10.77.9.61", "--fleet")
    assert r.returncode == 0, r.stdout + r.stderr
    assert r.stdout.count("  cam1 ") == 1
    assert log.count("root@10.77.9.61 ") == 1


def test_gate_explicit_arms_are_unchanged_without_fleet(tmp_path):
    r, log = _gate(tmp_path, _all_on_pin(), "--linux", "cam3=root@10.77.9.63")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "GATE PASS — 1 box(es)" in r.stdout
    assert "alex-nb" not in r.stdout
    assert log.strip() == "root@10.77.9.63 fleet-default"


def test_upgrade_fleet_dry_run_covers_the_audio_vlan_with_their_credentials(tmp_path):
    bindir, log = _stub_bin(tmp_path, _all_on_pin(**{"10.77.7.109": "1.8.53", "10.77.7.31": _PIN}))
    env = _env(tmp_path, bindir, SSH_PASS="fleet-default", CAMBOX_OFFLINE_ACK="", DANTESYNC_FLEET=_CRED_TABLE)
    r = subprocess.run(["bash", str(_UPGRADE), "--fleet", "--dry-run", "--target", _PIN],
                       capture_output=True, text=True, env=env)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "alex-nb      win      1.8.53     -> NEWER" in r.stdout, r.stdout
    assert f"credpc       win      {_PIN:<10} -> SAME" in r.stdout, r.stdout
    assert "dev1         local" in r.stdout
    assert "DRY-RUN: would upgrade" in r.stdout
    dials = dict(line.split(" ", 1) for line in log.read_text().splitlines())
    assert dials["master@10.77.7.31"] == "cred-secret"
    assert dials["alexnb@10.77.7.109"] == "fleet-default"


def test_upgrade_fleet_never_lists_or_dials_the_nodes_dsync_owns(tmp_path):
    """issue 1487, 15.11.2026: mbc + fohabl are dsync's completely -- no row, never rolled or dialled."""
    bindir, log = _stub_bin(tmp_path, _all_on_pin(**{"10.77.7.32": "1.8.53", "10.77.7.30": "1.8.53"}))
    env = _env(tmp_path, bindir, SSH_PASS="fleet-default", CAMBOX_OFFLINE_ACK="")
    r = subprocess.run(["bash", str(_UPGRADE), "--fleet", "--dry-run", "--target", _PIN],
                       capture_output=True, text=True, env=env)
    assert r.returncode == 0, r.stdout + r.stderr
    assert not re.search(r"^\s*(mbc|fohabl)\s", r.stdout, re.M), r.stdout
    assert "NOT ROLLED" not in r.stdout
    assert "10.77.7.32" not in log.read_text() and "10.77.7.30" not in log.read_text()


def test_upgrade_skips_a_node_whose_own_credential_is_missing(tmp_path):
    bindir, log = _stub_bin(tmp_path, _all_on_pin(**{"10.77.7.31": _PIN}))
    env = _env(tmp_path, bindir, SSH_PASS="fleet-default", CAMBOX_OFFLINE_ACK="", DANTESYNC_FLEET=_CRED_TABLE,
               DANTESYNC_CREDPC_SSH_PASS="")
    r = subprocess.run(["bash", str(_UPGRADE), "--fleet", "--dry-run", "--target", _PIN],
                       capture_output=True, text=True, env=env)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "credpc SKIPPED (its ssh credential DANTESYNC_CREDPC_SSH_PASS is not set" in r.stdout
    assert "master@10.77.7.31" not in log.read_text()


def _source_upgrade(tmp_path, body, **env):
    script = tmp_path / "src.sh"
    script.write_text(f"set -euo pipefail\n. '{_UPGRADE}'\nset +e\n{body}\n")
    e = {k: v for k, v in os.environ.items() if not k.startswith(("DANTESYNC_", "OBS_FLEET", "RIG_GRANDMASTER"))}
    e.update(env)
    return subprocess.run(["bash", str(script)], capture_output=True, text=True, env=e)


def test_upgrade_verify_grades_an_audio_node_against_the_audio_grandmaster(tmp_path):
    """Review round 1: verify_node ran dantesync-gate.sh against the VIDEO grandmaster for the audio
    nodes too -- harmless only while GM enforcement is off. The gate env now carries the node's ROLE
    grandmaster for an audio node, and nothing for a video node (the gate keeps its own default)."""
    r = _source_upgrade(tmp_path, 'echo "A=[$(dantesync_gate_env_for alex-nb)]"; echo "V=[$(dantesync_gate_env_for cam3)]";'
                                  ' echo "U=[$(dantesync_gate_env_for nosuchbox)]"')
    assert "A=[RIG_GRANDMASTER_IP=10.77.7.16]" in r.stdout, r.stdout + r.stderr
    assert "V=[]" in r.stdout and "U=[]" in r.stdout
    src = _UPGRADE.read_text()
    assert src.count('"${gate_env[@]}" "$HERE/dantesync-gate.sh"') == 2


def test_upgrade_verify_env_fails_loudly_when_the_audio_grandmaster_does_not_resolve(tmp_path):
    """Review round 2: an unresolvable audio grandmaster (only via a hostname override) must fail
    the audio node's verify loudly -- never fall back to the video grandmaster silently."""
    r = _source_upgrade(tmp_path, 'dantesync_gate_env_for alex-nb; echo "rc=$?"',
                        DANTESYNC_AUDIO_GM_HOST="no-such-grandmaster.invalid")
    assert "rc=1" in r.stdout, r.stdout + r.stderr
    assert "cannot resolve the audio grandmaster" in r.stderr
    assert "gate_env_for" in _UPGRADE.read_text() and 'genv="$(dantesync_gate_env_for "$name")" || {' in _UPGRADE.read_text()


def test_upgrade_names_the_fleet_ntp_master_without_the_fleet_flag(tmp_path):
    """29.9.2026: without --fleet the upgrader defaulted NTP_MASTER to the retired Windows strih's
    name 'strih', so an explicit `--linux "strih-snv=..."` roll verified the fleet DATE master as a
    SLAVE (the ~2 ms single-node bound against its by-design daily date error of 30+ ms) and rolled a
    healthy v1.14.0 back twice. The default master is the declared fleet's ntp-master role in every
    mode; an explicit NTP_MASTER / DANTESYNC_NTP_MASTER_NAME still wins."""
    r = _source_upgrade(tmp_path, 'echo "D=[$(dantesync_upgrade_default_master "")]";'
                                  ' echo "G=[$(dantesync_upgrade_default_master other)]"')
    assert "D=[strih-snv strih-pp]" in r.stdout, r.stdout + r.stderr  # issue 1412: every venue master
    assert "G=[other]" in r.stdout, r.stdout + r.stderr
    src = _UPGRADE.read_text()
    assert 'NTP_MASTER="$(dantesync_upgrade_default_master "$_NTP_MASTER_GIVEN")"' in src
    assert 'NTP_MASTER="${NTP_MASTER:-${DANTESYNC_NTP_MASTER_NAME:-strih}}"' not in src


def test_upgrade_without_nodes_names_the_fleet_flag(tmp_path):
    bindir, _ = _stub_bin(tmp_path, {})
    r = subprocess.run(["bash", str(_UPGRADE), "--dry-run"], capture_output=True, text=True,
                       env=_env(tmp_path, bindir, CAMBOX_OFFLINE_ACK=""))
    assert r.returncode == 1
    assert "pass --fleet or --linux/--win/--local" in r.stderr
