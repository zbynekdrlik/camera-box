"""The RouterOS `print detail` parser of the venue network rules, on real CRS310 output (issue 1439)."""
import pathlib
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import netcfg_bridge_qos as nbq  # noqa: E402

SECTIONS = ("bridge", "bridge-vlan", "bridge-port", "qos-profile", "switch-rule")


def raw(node):
    # bytes -> str keeps the switch's CRLF (read_text() would translate it to LF)
    return (pathlib.Path(__file__).parent / "fixtures" / "netcfg_bridge_qos_1439" / f"{node}.txt").read_bytes().decode("ascii")


def table(text, name):
    return nbq.parse_detail(nbq._split_sections(text, SECTIONS)[name])


def test_a_cut_read_is_none():
    text = raw("foh2_video")
    assert nbq._split_sections(text.replace("=== end", ""), SECTIONS) is None
    assert nbq._split_sections(text.replace("=== bridge-port", ""), SECTIONS) is None


def test_a_wrapped_flags_legend_does_not_drop_entry_zero():
    text = raw("foh2_video")
    legend = "Flags: X - DISABLED, I - INACTIVE; D - DYNAMIC; H - HW-OFFLOAD; Y - MANAGED \r\n"
    assert text.count(legend) == 1
    wrapped = text.replace(legend, legend.replace("MANAGED ", "MANAGED; ") + "Z - SOMETHING-NEW \r\n")
    assert table(wrapped, "bridge-port") == table(text, "bridge-port")


def test_what_the_parser_does_not_know_raises():
    text = raw("foh2_video")
    i = text.index(" 1   H  interface=ether2")
    with pytest.raises(nbq.ParseError):
        table(text[:i] + "something RouterOS printed\r\n\r\n" + text[i:], "bridge-port")
    with pytest.raises(nbq.ParseError):
        table(text.replace('name="dante-low"', 'name="dante-low', 1), "qos-profile")
    with pytest.raises(nbq.ParseError):
        nbq.parse_detail(["no such command prefix", ""])


def test_an_empty_table_is_empty():
    assert nbq.parse_detail(["Flags: X - DISABLED, I - INVALID; D - DYNAMIC ", ""]) == []
    assert nbq.parse_detail([]) == []


def test_a_port_name_wrapped_mid_token_stays_one_port():
    # live 28.11.2026: RouterOS cut `sfp-sfpplus2` at column 80; a cut line does not end with a space
    text = raw("foh2_video")
    flat = ' 1    bridge=bridge vlan-ids=70 tagged=bridge,sfp-sfpplus2 untagged="" \r\n'
    wrapped = ' 1    bridge=bridge vlan-ids=70 \r\n      tagged=bridge,sfp-\r\n       sfpplus2 untagged="" \r\n'
    assert flat in text
    assert table(text.replace(flat, wrapped), "bridge-vlan") == table(text, "bridge-vlan")
