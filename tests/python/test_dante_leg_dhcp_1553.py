"""Issue 1553 (owner HARD rule 30.11.2026, comments 7288560339 / 7288585461): every PC's Dante leg is DHCP.

setup-strih wrote `ipv4.method manual` + the fixed fact address (10.77.7.202 / .204) for the Dante leg and verify
FAILed anything else, so every setup run put the fixed address back over the owner's DHCP leg (reverted 6.12.2026).

What this pins:
  * the four Dante boxes' fact is `dhcp:10.77.7.0/24` (the subnet, never a host), no fixed Dante address in any
    fact file; the loader refuses a static address on a Dante leg and `dhcp:` on a VBAN-only leg; issue 1584
    (owner 9.12.2026): an SNV box's leg is `static:<addr>/24` from its renumber window on (strih-snv since
    14.12.2026; test_dante_leg_static_1584.py), PP stays DHCP. The leg tests below run strih-snv in its DHCP
    shape (vban_leg_fakes_1439.STRIH_SNV_PRE_1584);
  * the Dante profile renders `ipv4.method auto`, no address, MAC client-id, the rule `from <subnet> table 70`,
    and keeps every other property (route-table 70, metric 900, never-default, no routes / DNS, IPv6 off);
  * setup moves a live manual leg to DHCP by modify + reapply (never a link change);
  * verify FAILs a manual leg / a static address and passes a DHCP leg on its lease;
  * the consumers read the lease (gratuitous ARP, wsdd) or the subnet (dsync's VLAN bind), never a fact host.
"""
import re
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import vban_leg_fakes_1439 as fk  # noqa: E402
import test_vban_leg_1439 as t39  # noqa: E402

BOXES = t39.BOXES
DANTE_BOXES = ("strih-snv", "stream-snv", "strih-pp", "stream-pp")
SUBNET = "dhcp:10.77.7.0/24"
LEASE = "10.77.7.115/24"
DHCP_PROPS = dict(t39.VLAN_PROPS, **{"ipv4.method": "auto", "ipv4.addresses": "", "ipv4.dhcp-client-id": "mac",
                                     "ipv4.routing-rules": "priority 100 from 10.77.7.0/24 table 70"})


def _fact(box, key):
    for line in (BOXES / ("%s.env" % box)).read_text().splitlines():
        if line.startswith(key + "="):
            return line.split("=", 1)[1]
    raise KeyError(key)


# --- the facts ---------------------------------------------------------------------------------------------

# issue 1584: an SNV box after its renumber window = one static host of the Dante /24 (the loader's other checks:
# test_dante_leg_static_1584.py)
SNV_STATIC = re.compile(r"^static:10\.77\.7\.[0-9]{1,3}/24$")


@pytest.mark.parametrize("box", DANTE_BOXES)
def test_every_dante_box_takes_its_leg_address_by_dhcp_or_its_snv_static_fact(box):
    assert _fact(box, "STRIH_DANTE_DEVICES") != "none"
    leg = _fact(box, "STRIH_PROGRAM_VBAN_LEG_ADDR")
    if _fact(box, "STRIH_VENUE") == "snv" and leg.startswith("static:"):
        assert SNV_STATIC.match(leg), (box, leg)
    else:
        assert leg == SUBNET, (box, leg)   # PP, and an SNV box before its window


def test_no_fact_file_carries_a_fixed_dante_address():
    for f in sorted(BOXES.glob("*.env")):
        assert not re.search(r"10\.77\.7\.20[24]\b", f.read_text()), f.name


def test_the_loader_refuses_a_fixed_address_on_a_dante_leg(tmp_path):
    d = t39._boxes_with(tmp_path, "strih-snv", [("STRIH_PROGRAM_VBAN_LEG_ADDR=" + SUBNET,
                                                 "STRIH_PROGRAM_VBAN_LEG_ADDR=10.77.7.202")])
    r = t39._bash('strih_box_load strih-snv', env={"STRIH_BOXES_DIR": str(d)})
    assert r.returncode != 0 and "DHCP" in r.stderr and "30.11.2026" in r.stderr, r.stderr


@pytest.mark.parametrize("value", ["dhcp:10.77.7.5/24", "dhcp:10.77.7.0/16", "dhcp:", "dhcp:10.77.300.0/24"])
def test_the_loader_refuses_a_malformed_dhcp_subnet(tmp_path, value):
    d = t39._boxes_with(tmp_path, "strih-snv", [("STRIH_PROGRAM_VBAN_LEG_ADDR=" + SUBNET,
                                                 "STRIH_PROGRAM_VBAN_LEG_ADDR=" + value)])
    r = t39._bash('strih_box_load strih-snv', env={"STRIH_BOXES_DIR": str(d)})
    assert r.returncode != 0 and "dhcp:" in r.stderr, r.stderr


def test_the_loader_refuses_dhcp_on_a_vban_only_leg(tmp_path):
    # the pre-1495 stream-snv: a `mac:` VBAN-only leg the console unicasts to
    d = t39._boxes_with(tmp_path, "stream-snv", [("STRIH_PROGRAM_VBAN_LEG_ADDR=" + t39.LEG_ADDR,
                                                  "STRIH_PROGRAM_VBAN_LEG_ADDR=" + SUBNET)])
    r = t39._bash('strih_box_load stream-snv', env={"STRIH_BOXES_DIR": str(d)})
    assert r.returncode != 0 and "VBAN-only" in r.stderr, r.stderr


# --- the profile ---------------------------------------------------------------------------------------------

def test_the_dante_profile_is_dhcp_and_keeps_every_other_property():
    r = t39._bash('strih_box_load strih-snv\nstrih_vban_leg_nm_props enp7s0.70 "$(strih_lx_program_vban_leg_addr)" '
                  'enp7s0 70', env={"STRIH_BOXES_DIR": fk.pre_1495_boxes_dir()})   # strih-snv's DHCP shape
    assert r.returncode == 0, r.stderr
    props = dict(line.split("\t", 1) for line in r.stdout.splitlines())
    assert props["ipv4.method"] == "auto" and props["ipv4.addresses"] == "" and props["ipv4.dhcp-client-id"] == "mac"
    assert props["ipv4.routing-rules"] == "priority 100 from 10.77.7.0/24 table 70"
    want = {"connection.id": "vban-dante70", "connection.interface-name": "enp7s0.70", "vlan.parent": "enp7s0",
            "vlan.id": "70", "connection.autoconnect": "yes", "ipv4.route-table": "70", "ipv4.route-metric": "900",
            "ipv4.gateway": "", "ipv4.never-default": "yes", "ipv4.ignore-auto-routes": "yes",
            "ipv4.ignore-auto-dns": "yes", "ipv4.dns": "", "ipv4.routes": "", "ipv4.dad-timeout": "0",
            "ipv6.method": "disabled"}
    assert {k: props.get(k) for k in want} == want


def test_the_vban_only_leg_keeps_its_fixed_32():
    r = t39._bash('strih_box_load stream-snv\nstrih_vban_leg_nm_props "$@"', t39.LEG_IF, t39.LEG_ADDR)
    assert r.returncode == 0, r.stderr
    props = dict(line.split("\t", 1) for line in r.stdout.splitlines())
    assert props["ipv4.method"] == "manual" and props["ipv4.addresses"] == "10.77.7.204/32"
    assert "ipv4.dhcp-client-id" not in props


# --- setup ---------------------------------------------------------------------------------------------------

def test_setup_moves_the_manual_leg_to_dhcp_by_reapply_never_a_link_change(tmp_path):
    b = t39._strih_box(tmp_path, t39.VLAN_PROPS, dhcp={t39.STRIH_VLAN_IF: LEASE})
    r = b.run("strih_vban_leg_install", box="strih-snv")
    assert r.returncode == 0, r.stdout + r.stderr
    s = b.st()
    assert fk.calls(s, "nmcli", "device", "reapply", t39.STRIH_VLAN_IF)
    for verb in ("up", "down", "add", "delete"):
        assert not fk.calls(s, "nmcli", "connection", verb), verb
    ap = s["applied"][t39.STRIH_VLAN_IF]
    assert ap["ipv4.method"] == "auto" and ap["ipv4.addresses"] == ""
    assert ap["ipv4.routing-rules"] == "priority 100 from 10.77.7.0/24 table 70"
    assert "10.77.7.115" in r.stdout, r.stdout   # the line names the lease it read back


def test_setup_fails_by_name_when_no_lease_comes(tmp_path):
    b = t39._strih_box(tmp_path, t39.VLAN_PROPS, dhcp={t39.STRIH_VLAN_IF: ""})   # no DHCP answer
    b.env["STRIH_VBAN_LEG_LEASE_WAIT_S"] = "1"   # the bounded wait, kept short here
    r = b.run("strih_vban_leg_install", box="strih-snv")
    assert r.returncode != 0
    assert "DHCP" in r.stderr and "10.77.7.0/24" in r.stderr, r.stderr


def test_setup_waits_for_a_lease_that_comes_after_the_reapply(tmp_path):
    """Review round 1: `device reapply` returns before the DHCP answer. The read-back must wait for the lease
    (bounded), never fail a healthy leg on its first run."""
    b = t39._strih_box(tmp_path, t39.VLAN_PROPS, dhcp_after={t39.STRIH_VLAN_IF: 2})
    b.env["STRIH_VBAN_LEG_LEASE_WAIT_S"] = "10"
    r = b.run("strih_vban_leg_install", box="strih-snv")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "the DHCP lease came after" in r.stdout, r.stdout
    assert "10.77.7.115" in r.stdout, r.stdout


def test_the_lease_wait_is_bounded_and_gives_up_to_the_read_back(tmp_path):
    b = t39._strih_box(tmp_path, t39.VLAN_PROPS, dhcp_after={t39.STRIH_VLAN_IF: 50})
    b.env["STRIH_VBAN_LEG_LEASE_WAIT_S"] = "2"
    r = b.run("strih_vban_leg_install", box="strih-snv")
    assert r.returncode != 0
    assert "DHCP" in r.stderr, r.stderr
    reads = [c for c in b.st()["log"] if c[:5] == ["ip", "-4", "-o", "addr", "show"] and t39.STRIH_VLAN_IF in c]
    assert 2 <= len(reads) <= 8, reads   # the wait's 2 looks + the read-back, never an unbounded poll


# --- verify --------------------------------------------------------------------------------------------------

def _grade(tmp_path, props, lease):
    b = t39._strih_box(tmp_path, props, dhcp={t39.STRIH_VLAN_IF: lease or ""})
    fk.write_proc(b.proc, t39.STRIH_VLAN_IF, 1, 2)
    return t39._rows(b.run("strih_vban_leg_grade", box="strih-snv"))


def test_verify_passes_the_dhcp_leg_on_its_lease(tmp_path):
    rows = _grade(tmp_path, DHCP_PROPS, LEASE)
    prof = [x for x in rows if "(vban-leg) profile" in x]
    assert prof and prof[0].startswith("OK|") and "DHCP" in prof[0], rows
    routes = [x for x in rows if "(vban-leg) routes" in x]
    assert routes and routes[0].startswith("OK|") and "10.77.7.115" in routes[0], rows
    left = [x for x in rows if "(vban-leg) leftover" in x]
    assert left and left[0].startswith("OK|"), rows


def test_verify_fails_the_manual_leg(tmp_path):
    rows = _grade(tmp_path, t39.VLAN_PROPS, None)
    bad = [x for x in rows if x.startswith("BAD|") and "(vban-leg) profile" in x]
    assert bad and "ipv4.method: is 'manual', wants 'auto'" in bad[0], rows
    assert "ipv4.addresses: is '10.77.7.202/24', wants ''" in bad[0], rows


def test_verify_fails_a_static_address_beside_the_dhcp_method(tmp_path):
    rows = _grade(tmp_path, dict(DHCP_PROPS, **{"ipv4.addresses": "10.77.7.202/24"}), LEASE)
    bad = [x for x in rows if x.startswith("BAD|") and "(vban-leg) profile" in x]
    assert bad and "ipv4.addresses" in bad[0], rows


def test_verify_fails_a_dhcp_leg_without_a_lease(tmp_path):
    rows = _grade(tmp_path, DHCP_PROPS, None)
    bad = [x for x in rows if x.startswith("BAD|") and "(vban-leg) routes" in x]
    assert bad and "DHCP" in bad[0], rows


def test_verify_fails_a_lease_outside_the_subnet(tmp_path):
    rows = _grade(tmp_path, DHCP_PROPS, "10.77.6.115/24")
    assert any(x.startswith("BAD|") and "(vban-leg) routes" in x for x in rows), rows


# --- the consumers -------------------------------------------------------------------------------------------

def test_the_announce_sends_the_live_lease(tmp_path):
    b = t39._strih_box(tmp_path, t39.VLAN_PROPS, dhcp={t39.STRIH_VLAN_IF: LEASE})
    r = b.run("strih_vban_leg_install", box="strih-snv")
    assert r.returncode == 0, r.stdout + r.stderr
    arp = fk.calls(b.st(), "arping")
    assert arp and arp[-1][-1] == "10.77.7.115", arp


def test_the_announce_skips_a_leg_without_a_lease(tmp_path):
    b = t39._strih_box(tmp_path, DHCP_PROPS, dhcp={t39.STRIH_VLAN_IF: ""})
    r = b.run('_strih_vban_leg_announce "$(strih_vban_leg_resolve | tail -n1 | cut -d" " -f1)" '
              '"$(strih_lx_program_vban_leg_addr)" enp7s0', box="strih-snv")
    assert r.returncode == 0, r.stderr
    assert "no lease" in r.stdout and not fk.calls(b.st(), "arping"), r.stdout


def test_the_wsdd_row_reads_the_lease(tmp_path):
    rows = _grade(tmp_path, DHCP_PROPS, LEASE)
    w = [x for x in rows if "(vban-leg) wsdd" in x]
    assert w and "10.77.7.115" in w[0], rows


def test_dsync_binds_the_dante_vlan_from_the_dhcp_subnet(tmp_path):
    # stream-pp: the GM 10.77.7.200 sits in the leg's /24, so dsync binds rig0.70 (dstack #487)
    import test_pp_dante_leg_1536 as pp
    sysfs = pp._sysfs(tmp_path, {"rig0": "r8152"})
    r = pp._bash('strih_box_load stream-pp >/dev/null\nstrih_dantesync_rig_nic', env=pp._env(sysfs))
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == "rig0.70", r.stdout
