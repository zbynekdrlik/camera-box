"""Issue 1584 (owner 9.12.2026, comment 7561943431): the SNV PCs take a STATIC address in the OS on the Dante leg.

The owner's answer replaces the 30.11.2026 "every PC's Dante leg is DHCP" rule for SNV only; PP stays DHCP.
camera-box writes and grades the declared address instead of a lease. The fact gains a third form beside
`dhcp:<subnet>`: `static:<A.B.C.D>/24`. An SNV fact file stays on `dhcp:` until its PC's renumber window (strih-snv
moved 14.12.2026). These tests edit strih-snv's DHCP shape (vban_leg_fakes_1439.STRIH_SNV_PRE_1584) to `static:`.

What this pins:
  * the loader takes `static:<addr>/24` on a Dante leg of an `snv` box, refuses it on any other venue, on a
    VBAN-only leg, and in every malformed shape; a bare address stays refused (issue 1553);
  * setup writes the static profile (ipv4.method manual + exactly that /24 address, the rule from it, route-table
    70, metric 900, never-default, no routes / DNS, IPv6 off) by modify + reapply, never a link change;
  * verify passes the static leg on that address and FAILs a DHCP leg or another address;
  * the consumers take the address: the gratuitous ARP announce, dsync's VLAN bind.
"""
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import vban_leg_fakes_1439 as fk  # noqa: E402
import test_vban_leg_1439 as t39  # noqa: E402

SUBNET = "dhcp:10.77.7.0/24"
STATIC = "static:10.77.7.22/24"
ADDR = "10.77.7.22"
LEASE = "10.77.7.115/24"
DHCP_PROPS = dict(t39.VLAN_PROPS, **{"ipv4.method": "auto", "ipv4.addresses": "", "ipv4.dhcp-client-id": "mac",
                                     "ipv4.routing-rules": "priority 100 from 10.77.7.0/24 table 70"})
STATIC_PROPS = dict(t39.VLAN_PROPS, **{"ipv4.addresses": ADDR + "/24",
                                       "ipv4.routing-rules": "priority 100 from %s table 70" % ADDR})


def _static_boxes(tmp_path, box="strih-snv", value=STATIC):
    return t39._boxes_with(tmp_path, box, [("STRIH_PROGRAM_VBAN_LEG_ADDR=" + SUBNET,
                                            "STRIH_PROGRAM_VBAN_LEG_ADDR=" + value)])


def _load(tmp_path, box="strih-snv", value=STATIC):
    d = _static_boxes(tmp_path, box, value)
    return t39._bash('strih_box_load %s' % box, env={"STRIH_BOXES_DIR": str(d)})


# --- the loader ----------------------------------------------------------------------------------------------

def test_the_loader_takes_a_static_address_on_an_snv_dante_leg(tmp_path):
    r = _load(tmp_path)
    assert r.returncode == 0, r.stderr


def test_the_loader_refuses_a_static_address_off_snv(tmp_path):
    # PP stays DHCP: the owner's 9.12.2026 answer covers the SNV PCs only (the committed PP facts: a Dante leg)
    import shutil
    d = tmp_path / "boxes"
    shutil.copytree(HERE.parents[1] / "scripts" / "strih-boxes", d)
    f = d / "strih-pp.env"
    t = f.read_text()
    assert t.count("STRIH_PROGRAM_VBAN_LEG_ADDR=" + SUBNET) == 1
    f.write_text(t.replace("STRIH_PROGRAM_VBAN_LEG_ADDR=" + SUBNET, "STRIH_PROGRAM_VBAN_LEG_ADDR=static:10.77.7.40/24"))
    r = t39._bash('strih_box_load strih-pp', env={"STRIH_BOXES_DIR": str(d)})
    assert r.returncode != 0 and "static:" in r.stderr and "SNV" in r.stderr, r.stderr


@pytest.mark.parametrize("value", ["static:10.77.7.0/24", "static:10.77.7.255/24", "static:10.77.7.22/16",
                                   "static:10.77.7.22", "static:10.77.300.22/24", "static:", "static:/24",
                                   "static:10.77.7.022/24"])
def test_the_loader_refuses_a_malformed_static_address(tmp_path, value):
    r = _load(tmp_path, value=value)
    assert r.returncode != 0 and "static:" in r.stderr, (value, r.stderr)


def test_the_loader_still_refuses_a_bare_address_on_a_dante_leg(tmp_path):
    r = _load(tmp_path, value=ADDR)
    assert r.returncode != 0 and "static:" in r.stderr, r.stderr


def test_the_loader_refuses_static_on_a_vban_only_leg(tmp_path):
    d = t39._boxes_with(tmp_path, "stream-snv", [("STRIH_PROGRAM_VBAN_LEG_ADDR=" + t39.LEG_ADDR,
                                                  "STRIH_PROGRAM_VBAN_LEG_ADDR=static:10.77.7.24/24")])
    r = t39._bash('strih_box_load stream-snv', env={"STRIH_BOXES_DIR": str(d)})
    assert r.returncode != 0 and "VBAN-only" in r.stderr, r.stderr


# --- setup ---------------------------------------------------------------------------------------------------

def _box(tmp_path, props, lease=LEASE):
    b = t39._strih_box(tmp_path, props, dhcp={t39.STRIH_VLAN_IF: lease})
    b.env["STRIH_BOXES_DIR"] = str(_static_boxes(tmp_path))
    return b


def test_setup_moves_the_dhcp_leg_to_the_static_address_by_reapply(tmp_path):
    b = _box(tmp_path, DHCP_PROPS)
    r = b.run("strih_vban_leg_install", box="strih-snv")
    assert r.returncode == 0, r.stdout + r.stderr
    s = b.st()
    assert fk.calls(s, "nmcli", "device", "reapply", t39.STRIH_VLAN_IF)
    for verb in ("up", "down", "add", "delete"):
        assert not fk.calls(s, "nmcli", "connection", verb), verb
    ap = s["applied"][t39.STRIH_VLAN_IF]
    want = {"ipv4.method": "manual", "ipv4.addresses": ADDR + "/24",
            "ipv4.routing-rules": "priority 100 from %s table 70" % ADDR, "ipv4.route-table": "70",
            "ipv4.route-metric": "900", "ipv4.never-default": "yes", "ipv4.gateway": "", "ipv4.routes": "",
            "ipv4.ignore-auto-routes": "yes", "ipv4.ignore-auto-dns": "yes", "ipv4.dns": "",
            "ipv4.dad-timeout": "0", "ipv6.method": "disabled", "vlan.parent": t39.STRIH_RIG, "vlan.id": "70"}
    assert {k: ap.get(k) for k in want} == want
    assert ADDR + "/24" in r.stdout, r.stdout


def test_setup_leaves_a_matching_static_leg_alone(tmp_path):
    b = _box(tmp_path, STATIC_PROPS)
    r = b.run("strih_vban_leg_install", box="strih-snv")
    assert r.returncode == 0, r.stdout + r.stderr
    s = b.st()
    assert not fk.calls(s, "nmcli", "device", "reapply", t39.STRIH_VLAN_IF)
    assert not fk.calls(s, "nmcli", "connection", "modify")


# --- verify --------------------------------------------------------------------------------------------------

def _grade(tmp_path, props):
    b = _box(tmp_path, props)
    fk.write_proc(b.proc, t39.STRIH_VLAN_IF, 1, 2)
    return t39._rows(b.run("strih_vban_leg_grade", box="strih-snv"))


def test_verify_passes_the_static_leg_on_its_address(tmp_path):
    rows = _grade(tmp_path, STATIC_PROPS)
    prof = [x for x in rows if "(vban-leg) profile" in x]
    assert prof and prof[0].startswith("OK|") and ADDR + "/24" in prof[0], rows
    routes = [x for x in rows if "(vban-leg) routes" in x]
    assert routes and routes[0].startswith("OK|"), rows


def test_verify_fails_a_dhcp_leg_when_the_fact_is_static(tmp_path):
    rows = _grade(tmp_path, DHCP_PROPS)
    bad = [x for x in rows if x.startswith("BAD|") and "(vban-leg) profile" in x]
    assert bad and "ipv4.method: is 'auto', wants 'manual'" in bad[0], rows


def test_verify_fails_a_static_leg_on_another_address(tmp_path):
    other = dict(STATIC_PROPS, **{"ipv4.addresses": "10.77.7.115/24",
                                  "ipv4.routing-rules": "priority 100 from 10.77.7.115 table 70"})
    rows = _grade(tmp_path, other)
    bad = [x for x in rows if x.startswith("BAD|") and "(vban-leg) profile" in x]
    assert bad and "ipv4.addresses" in bad[0], rows


# --- the consumers -------------------------------------------------------------------------------------------

def test_the_announce_sends_the_static_address(tmp_path):
    b = _box(tmp_path, DHCP_PROPS)
    r = b.run("strih_vban_leg_install", box="strih-snv")
    assert r.returncode == 0, r.stdout + r.stderr
    arp = fk.calls(b.st(), "arping")
    assert arp and arp[-1][-1] == ADDR, arp


def test_dsync_binds_the_dante_vlan_from_the_static_address(tmp_path):
    # a venue whose grandmaster sits in the leg's /24 binds the VLAN (dstack #487); the /24 comes from the
    # static address exactly as from the DHCP subnet
    import test_pp_dante_leg_1536 as pp
    d = t39._boxes_with(tmp_path, "strih-snv", [("STRIH_PROGRAM_VBAN_LEG_ADDR=" + SUBNET,
                                                 "STRIH_PROGRAM_VBAN_LEG_ADDR=" + STATIC),
                                                ("STRIH_DANTE_GM_ADDR=none", "STRIH_DANTE_GM_ADDR=10.77.7.200")])
    sysfs = pp._sysfs(tmp_path, {"enp7s0": "atlantic"})
    env = pp._env(sysfs)
    env["STRIH_BOXES_DIR"] = str(d)
    r = pp._bash('strih_box_load strih-snv >/dev/null\nstrih_dantesync_rig_nic', env=env)
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == "enp7s0.70", r.stdout
