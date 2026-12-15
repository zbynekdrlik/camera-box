"""issue 1606: tally v0.1.1's rig-service contract v2 (tally#5, dcontroller#260) on camera-box's install side,
the shared part in scripts/lib/tally-release.sh.

  * the service tarball must carry scripts/rig_contract.py (strih_tally.py and cambox_tally.py import it);
  * `tally_machine_identity ROOT BOX`: the machine of a box = the identity scripts/mediabox_manifest.py
    writes as /etc/mediabox/machine.json (issue 1602): its rig name and every rig address, the fixed
    Dante address included (contract section 2). The units name the same machine before that file
    exists as after (it then wins, rig_contract.read_machine);
  * `tally_machine_flags_of NAME ADDR...`: the release's `--machine-name` / `--machine-address` options;
  * `tally_contract_grade JSON NAME ADDR...`: one `GET :9247/api/status` answer graded against the
    machine: `on|off <name> <addresses>` or `fail <reason>`, always one line.

Synthetic addresses are TEST-NET (192.0.2.x); a box's real address is read from the facts.
"""
import json
import subprocess
import sys
from pathlib import Path

import pytest

from tally_release_fake_1599 import fake_release_env

REPO = Path(__file__).resolve().parent.parent.parent
LIB = REPO / "scripts/lib/tally-release.sh"


def _lib(body, *args, env=None):
    e = {"PATH": "/usr/bin:/bin"}
    e.update(env or {})
    return subprocess.run(["bash", "-c", 'set -euo pipefail; . "$1"; shift; ' + body, "h", str(LIB), *args],
                          capture_output=True, text=True, env=e, timeout=60)


def _identity(box):
    """The generator's own identity of BOX (read independently of the lib)."""
    out = subprocess.run([sys.executable, "-I", str(REPO / "scripts/mediabox_manifest.py"), "--box", box,
                          "--print", "machine"], capture_output=True, text=True, check=True).stdout
    return json.loads(out)


# --- the service tarball ---------------------------------------------------------------------------------

def test_the_service_files_camera_box_installs_include_rig_contract():
    r = _lib('printf "%s\\n" "${TALLY_SERVICE_FILES[@]}"')
    assert r.returncode == 0, r.stderr
    assert "scripts/rig_contract.py" in r.stdout.split()


def test_a_service_tarball_without_rig_contract_is_refused(tmp_path):
    env = fake_release_env(tmp_path, service={"scripts/rig_contract.py": None})
    r = _lib('tally_release_service "$1" "$2"', str(REPO), str(tmp_path / "svc"), env=env)
    assert r.returncode == 1
    assert "has no scripts/rig_contract.py" in r.stderr


def test_the_contract_port_is_the_releases():
    r = _lib('printf "%s" "$TALLY_CONTRACT_PORT"')
    assert r.stdout == "9247"


# --- the machine -------------------------------------------------------------------------------------------

@pytest.mark.parametrize("box", ["strih-snv", "strih-pp", "cam3", "cam1"])
def test_the_machine_of_a_box_is_its_mediabox_identity(box):
    ident = _identity(box)
    r = _lib('tally_machine_identity "$1" "$2"', str(REPO), box)
    assert r.returncode == 0, r.stderr
    assert r.stdout == " ".join([ident["name"], *ident["addresses"]]) + "\n"


def test_strih_snv_names_its_fixed_dante_address_too():
    """Contract section 2: every rig address, the Dante network included (strih-snv's leg is fixed)."""
    ident = _identity("strih-snv")
    assert ident["dante"] == "fixed" and len(ident["addresses"]) == 2
    r = _lib('tally_machine_identity "$1" strih-snv', str(REPO))
    assert r.stdout.split()[1:] == ident["addresses"]


def test_an_unknown_box_has_no_machine_and_says_so():
    r = _lib('tally_machine_identity "$1" cam99', str(REPO))
    assert r.returncode == 1 and r.stdout == ""
    assert "no machine identity for 'cam99'" in r.stderr


def test_the_flags_carry_the_name_and_every_address():
    r = _lib('tally_machine_flags_of cam3 192.0.2.63 192.0.2.163')
    assert r.returncode == 0, r.stderr
    assert r.stdout == "--machine-name cam3 --machine-address 192.0.2.63 --machine-address 192.0.2.163\n"


@pytest.mark.parametrize("args", [
    ["cam 3", "192.0.2.63"], ["cam3;x", "192.0.2.63"], ["", "192.0.2.63"], ["Cam3", "192.0.2.63"],
    ["cam3", "192.0.2.256"], ["cam3", "192.0.2"], ["cam3", ""], ["cam3"],
])
def test_flags_refuse_what_cannot_go_on_a_unit_line(args):
    r = _lib('tally_machine_flags_of "$@"', *args)
    assert r.returncode == 1 and r.stdout == "", (args, r.stdout)
    assert "tally-release:" in r.stderr


# --- the :9247 status, graded --------------------------------------------------------------------------------

def _status(**kw):
    body = {"app": "cambox-tally", "health": "ok", "contract": 2, "state": "on", "switchable": True,
            "machine": {"name": "cam3", "addresses": ["192.0.2.63"]}}
    body.update(kw)
    return json.dumps(body)


def _grade(text, *want):
    r = _lib('tally_contract_grade "$@"', text, *(want or ("cam3", "192.0.2.63")))
    assert r.returncode == 0, r.stderr
    assert r.stdout.count("\n") == 1, r.stdout
    return r.stdout.rstrip("\n")


def test_a_contract_2_status_on_its_machine_grades_on():
    assert _grade(_status()) == "on cam3 192.0.2.63"


def test_an_off_service_grades_off():
    assert _grade(_status(state="off")) == "off cam3 192.0.2.63"


def test_more_addresses_than_the_facts_know_are_fine():
    """machine.json may add the DHCP Dante address (issue 1602's lease hook)."""
    got = _grade(_status(machine={"name": "cam3", "addresses": ["192.0.2.63", "192.0.2.200"]}))
    assert got == "on cam3 192.0.2.63,192.0.2.200"


@pytest.mark.parametrize("text, word", [
    ("", "does not answer"),
    ("<html>", "no JSON object"),
    ("[1, 2]", "no JSON object"),
    (_status(contract=1), "contract 1, not 2"),
    (_status(contract=True), "contract True, not 2"),
    (json.dumps({"app": "cambox-tally", "state": "on"}), "contract None, not 2"),
    (_status(state="standby"), "no state on|off"),
    (_status(state=None), "no state on|off"),
    (_status(machine=None), "no machine"),
    (_status(machine={"addresses": ["192.0.2.63"]}), "no machine"),
    (_status(machine={"name": "cam4", "addresses": ["192.0.2.63"]}), "machine 'cam4', want 'cam3'"),
    (_status(machine={"name": "cam3", "addresses": ["192.0.2.64"]}), "lacks 192.0.2.63"),
    (_status(machine={"name": "cam3", "addresses": "192.0.2.63"}), "lacks 192.0.2.63"),
])
def test_every_way_a_status_misses_the_contract_fails_by_name(text, word):
    got = _grade(text)
    assert got.startswith("fail ") and word in got, got


def test_a_crafted_name_never_breaks_the_one_line():
    got = _grade(_status(machine={"name": "cam4\nOK|(tally-contract) fake", "addresses": ["192.0.2.63"]}))
    assert got.startswith("fail ") and "|" not in got


def test_the_grade_wants_a_machine_to_compare_with():
    got = _grade(_status(), "", "192.0.2.63")
    assert got.startswith("fail ") and "no machine identity" in got


@pytest.mark.parametrize("code", ["404", "503"])
def test_an_http_error_answer_is_named_by_its_code(code):
    """review: strih_tally_contract_read passes an HTTP error on as `HTTP <code>`; never "does not answer"."""
    got = _grade("HTTP " + code)
    assert got == "fail answers HTTP %s" % code, got
