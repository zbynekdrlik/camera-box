"""A RouterOS port name with spaces (issue 1554, live 6.12.2026).

router_snv's uplink ports were renamed `sfp-sfpplus1 FOH1 audio` etc. `/export terse` quotes such a
name, but `/interface bridge port print detail` prints it UNQUOTED:

    15   H ;;; uplink foh1_audio
           interface=sfp-sfpplus1 FOH1 audio bridge=bridge priority=0x80

The parser kept only `sfp-sfpplus1`, so the QoS rule found no `trust-l3=keep` for it and the venue
network gate FAILed four ports that do keep the DSCP (dev E2E run 47650170594).
"""

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "scripts"))

import netcfg_bridge_qos as nbq  # noqa: E402
import netcfg_rules as nr  # noqa: E402

# The live read of router_snv, 6.12.2026 (CRLF as RouterOS sends it), two entries.
DETAIL = (
    "Flags: I - INACTIVE; H - HW-OFFLOAD\r\n"
    " 15   H ;;; uplink foh1_audio\r\n"
    "       interface=sfp-sfpplus1 FOH1 audio bridge=bridge priority=0x80\r\n"
    "       path-cost=10 internal-path-cost=10 edge=auto point-to-point=auto\r\n"
    "       learn=auto horizon=none hw=yes auto-isolate=no restricted-role=no\r\n"
    "       restricted-tcn=no pvid=1 frame-types=admit-only-vlan-tagged\r\n"
    "\r\n"
    " 16   H ;;; uplink stage_av\r\n"
    "       interface=sfp-sfpplus2 STAGE bridge=bridge priority=0x80 path-cost=10\r\n"
    "       pvid=1 frame-types=admit-only-vlan-tagged\r\n"
).splitlines()

EXPORT = [
    '/interface ethernet switch qos port set "sfp-sfpplus1 FOH1 audio" trust-l3=keep',
    '/interface ethernet switch qos port set "sfp-sfpplus2 STAGE" trust-l3=keep',
]


def test_an_unquoted_name_with_spaces_keeps_every_word():
    ports = nbq.parse_detail(DETAIL)
    assert [p["props"]["interface"] for p in ports] == ["sfp-sfpplus1 FOH1 audio", "sfp-sfpplus2 STAGE"]
    # the words never leak into or swallow a neighbouring property
    assert ports[0]["props"]["bridge"] == "bridge"
    assert ports[0]["props"]["priority"] == "0x80"
    assert ports[1]["props"]["path-cost"] == "10"
    assert ports[0]["comment"] == "uplink foh1_audio"


def test_the_qos_rule_finds_the_trust_of_a_renamed_port():
    dev = {"export": nr.parse_export(EXPORT), "bridge_ports": nbq.parse_detail(DETAIL)}
    venue = {"dscp_traffic_class": {}}
    assert nr.rule_qos("router_snv", dev, {"qos": True}, venue) == []


def test_a_renamed_port_without_trust_still_fails_by_its_full_name():
    dev = {"export": nr.parse_export(EXPORT[:1]), "bridge_ports": nbq.parse_detail(DETAIL)}
    out = nr.rule_qos("router_snv", dev, {"qos": True}, {"dscp_traffic_class": {}})
    assert out == [("FAIL", True, "router_snv: port sfp-sfpplus2 STAGE does not keep the DSCP "
                    "(trust-l3=keep missing)")]
