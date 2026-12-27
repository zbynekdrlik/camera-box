"""issue 1439, ROZHODNUTÉ 6360417876 (owner 23.10.2026): the VBAN-only leg on a stream box's second NIC.

Owner, verbatim: "na stream-snv je druha sietovka usb-c 2.5gbits a ta je pripojena do vlan 70 audio
siete, vies nastavit aby na stream bola ta sietovka na 10.77.7.204 a islo cez nu iba ten vbani nic ine
aby cez nu ani nic ine neodchadazlo, vsetko ostatne streamy ndi video internet naech ide ce tu sietovku
klasicku". The hand fix of 23.10.2026 10:04 is codified into setup-strih / verify-strih the same day:
  * the facts STRIH_PROGRAM_VBAN_LEG (`mac:<MAC>` a second NIC, `vlan:<id>` a tagged VLAN on the rig NIC,
    or none) / _LEG_ADDR / STRIH_PROGRAM_VBAN_SENDER (none = ping only) in scripts/lib/strih-box-facts.sh:
    stream-snv's NIC, strih-snv's VLAN 70 (owner 23.10.2026 10:31, phase 2: no sender yet), the refusals;
  * scripts/lib/strih-vban-leg.sh: the NM profile (a /32, no gateway, the policy route for ping replies),
    the nft table (only the sender's VBAN + ping in, only echo replies out, plus a counter of VBAN
    arriving OFF the leg), its boot oneshot, the per-interface ARP sysctls;
  * the VLAN kind's HARD trap (supervisor 23.10.2026): the atlantic driver RESETS the rig link (~8 s) the
    first time a VLAN enters its HW filter, so the VLAN connection is created only when absent (a loud
    WARNING first), never deleted or re-created, changed only by `device reapply`, and graded read-only;
  * setup-strih step 13 = strih_vban_leg_install, verify-strih item 9 = strih_vban_leg_grade, every role.

Tier-0: bash + pytest only; nmcli / ip / nft / systemctl / sysctl are the fakes of vban_leg_fakes_1439.py.
issue 1495 moved the real stream-snv to ONE NIC (VLAN 70 on its rig NIC) + Dante; the `mac:` leg tests here
run on a copy of the box facts with stream-snv in its pre-1495 shape (fk.pre_1495_boxes_dir), and the real
facts are pinned by the two tests that say so.
The nft ruleset is pinned to the real nft 1.0.9 render (captured in a throwaway network namespace) and
to the live stream-snv table read on 23.10.2026.
"""
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest
# issue 1584: stream-snv's address is read from its fact (the SNV renumber), never typed here.
from snv_facts_1584 import STREAM_SNV  # noqa: E402

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import vban_leg_fakes_1439 as fk  # noqa: E402

REPO = HERE.parent.parent
SCRIPTS = REPO / "scripts"
PROVISION = SCRIPTS / "lib" / "strih-provision.sh"
LEG_LIB = SCRIPTS / "lib" / "strih-vban-leg.sh"
SETUP = SCRIPTS / "setup-strih.sh"
VERIFY = SCRIPTS / "verify-strih.sh"
BOXES = SCRIPTS / "strih-boxes"
FIX = REPO / "tests" / "fixtures" / "vban_leg_1439"
DSTACK_FIX = REPO / "tests" / "fixtures" / "dstack_leg_1519"

LEG_MAC = "00:e0:4c:68:01:85"
LEG_IF = "enx00e04c680185"
LEG_ADDR = "10.77.7.204"
SENDER = "10.77.7.232"
RIG_IF = "enp56s0"
RIG_UUID = "872cb3ca-c619-31f0-b224-66ef70bbeab0"
STRIH_RIG = "enp7s0"
STRIH_VLAN_IF = "enp7s0.70"
STRIH_LEG_ADDR = "10.77.7.202"          # strih-snv's VBAN rollback /32 (its Dante leg is DHCP, issue 1553)
DANTE_SUBNET = fk.DANTE_SUBNET          # issue 1553: every Dante leg's fact
# issue 1519: no RX range (the fixed slot blocks), and no VBAN on a Dante leg
STRIH_DEVICES = "strih-snv-intercom=4441:8801:4456 strih-snv-obs=4440:8800:4455 strih-snv-vswitcher=4442:8802:4457"
STRIH_SENDER = "none"
# the two-port sender of the VBAN era (owner 23.10.2026: Ableton-FOH feeds the hub 6980 + the OBS 6981)
FOH_SENDER = "10.77.7.30:6980,6981"
LEAKY = ("STRIH_LX_IP", "STRIH_LX_HOST", "STRIH_LX_DANTESYNC_ROLE", "STRIH_LX_NTP_SERVER", "STRIH_NIC_IFACE",
         "STRIH_BOXES_DIR", "OBS_FLEET", "RIG_GRANDMASTER_IP", "GH_TOKEN", "NDI_DISCOVERY_SENDER_HOSTS",
         "STRIH_VBAN_LEG_SYSFS", "STRIH_VBAN_LEG_PROC_SYS", "STRIH_VBAN_LEG_NFT_FILE", "STRIH_VBAN_LEG_UNIT_FILE",
         "STRIH_VBAN_LEG_SYSCTL_FILE", "STRIH_VBAN_LEG_WAIT_S", "STRIH_VBAN_LEG_NM_CONF_FILE", "STRIH_DANTE_LEG_URL",
         "STRIH_DANTE_LEG_CACHE", "STRIH_DANTE_LEG_ETC", "STRIH_DANTE_LEG_UNIT_FILE", "STRIH_DANTE_AVAHI_CONF",
         "STRIH_DANTE_LEG_ROOT", "STRIH_DANTE_LEG_PIN_FILE", "STRIH_DANTE_UFW_CONF")
GRADE_FNS = 'ok() { printf "OK|%s\\n" "$*"; }\nbad() { printf "BAD|%s\\n" "$*"; }\nnote() { printf "NOTE|%s\\n" "$*"; }\n'


def _bash(body, *args, env=None, path_prefix=None):
    """BODY under the callers' strict mode with the provisioning libs sourced; values reach it as $1.. only."""
    e = fk.os_env_without(LEAKY)
    e["STRIH_BOXES_DIR"] = fk.pre_1495_boxes_dir()
    if path_prefix:
        e["PATH"] = "%s:%s" % (path_prefix, e["PATH"])
    e.update(env or {})
    script = 'set -euo pipefail\n. "%s"\n%s' % (PROVISION, body)
    return subprocess.run(["bash", "-c", script, "harness", *[str(a) for a in args]], capture_output=True,
                          text=True, env=e, cwd=str(REPO), timeout=60)


def _boxes_with(tmp_path, box, edits):
    d = tmp_path / "boxes"
    if not d.exists():
        fk.pre_1495_boxes(d)
    f = d / ("%s.env" % box)
    t = f.read_text()
    for old, new in edits:
        assert t.count(old) == 1, (box, old)
        t = t.replace(old, new)
    f.write_text(t)
    return d


def _norm(text):
    """The verify-side normalization: trimmed lines, counters dropped, blank lines gone."""
    out = []
    for line in text.split("\n"):
        line = re.sub(r"counter packets [0123456789]+ bytes [0123456789]+", "counter", line.strip())
        if line:
            out.append(line)
    return out


# --- the facts -----------------------------------------------------------------------------------------

def test_the_three_leg_facts_follow_the_program_audio_input():
    r = _bash("strih_box_fact_keys")
    keys = r.stdout.split()
    i = keys.index("STRIH_PROGRAM_AUDIO_INPUT")
    assert keys[i + 1:i + 5] == ["STRIH_PROGRAM_VBAN_LEG", "STRIH_PROGRAM_VBAN_LEG_ADDR",
                                 "STRIH_PROGRAM_VBAN_SENDER", "STRIH_DANTE_DEVICES"]


LEG_BODY = ('strih_box_load "$1" || exit 9\n'
            'printf "%s|%s|%s\\n" "$(strih_lx_program_vban_leg)" "$(strih_lx_program_vban_leg_addr)" '
            '"$(strih_lx_program_vban_sender)"')


def test_stream_snv_and_strih_snv_have_the_vlan_leg_every_other_box_none():
    # the REAL facts: issue 1495 put stream-snv's leg on VLAN 70 of its rig NIC (the USB-C NIC retired)
    real = {"STRIH_BOXES_DIR": str(BOXES)}
    # issue 1584: both SNV boxes' Dante legs are static in the OS since their renumber windows (strih-snv
    # 14.12.2026, stream-snv 15.12.2026; their facts, read here), each its own host of the Dante /24
    legs = {box: next(x.split("=", 1)[1] for x in (BOXES / ("%s.env" % box)).read_text().splitlines()
                      if x.startswith("STRIH_PROGRAM_VBAN_LEG_ADDR="))
            for box in ("stream-snv", "strih-snv")}
    for box, leg in legs.items():
        assert re.fullmatch(r"static:10\.77\.7\.[0-9]{1,3}/24", leg), (box, leg)
    assert legs["stream-snv"] != legs["strih-snv"], legs
    assert _bash(LEG_BODY, "stream-snv", env=real).stdout.strip() == "vlan:70|%s|none" % legs["stream-snv"]   # 1519
    assert _bash(LEG_BODY, "strih-snv", env=real).stdout.strip() == "vlan:70|%s|%s" % (legs["strih-snv"], STRIH_SENDER)
    # the pre-1495 shape the `mac:` tests below run on
    assert _bash(LEG_BODY, "stream-snv").stdout.strip() == "mac:%s|%s|%s" % (LEG_MAC, LEG_ADDR, SENDER)
    # issue 1536 (18.11.2026): the PP boxes on VLAN 70 of their rig NIC too, no VBAN sender (a Dante leg)
    pp = {"strih-pp": "vlan:70|%s|none" % DANTE_SUBNET, "stream-pp": "vlan:70|%s|none" % DANTE_SUBNET}   # issue 1553
    for box in sorted(p.stem for p in BOXES.glob("*.env")):
        if box in ("stream-snv", "strih-snv"):
            continue
        r = _bash(LEG_BODY, box, env=real)
        assert r.returncode == 0, (box, r.stderr)
        assert r.stdout.strip() == pp.get(box, "none|none|none"), box


@pytest.mark.parametrize("box,edits,word", [
    ("stream-snv", [("STRIH_PROGRAM_VBAN_LEG_ADDR=" + LEG_ADDR, "STRIH_PROGRAM_VBAN_LEG_ADDR=none")], "address"),
    ("stream-snv", [("STRIH_PROGRAM_VBAN_LEG=mac:" + LEG_MAC, "STRIH_PROGRAM_VBAN_LEG=none")], "none"),
    ("stream-snv", [("STRIH_PROGRAM_VBAN_LEG=mac:" + LEG_MAC, "STRIH_PROGRAM_VBAN_LEG=mac:00:E0:4C:68:01:85")],
     "MAC"),
    ("stream-snv", [("STRIH_PROGRAM_VBAN_LEG=mac:" + LEG_MAC, "STRIH_PROGRAM_VBAN_LEG=mac:00:e0:4c:68:01")], "MAC"),
    ("stream-snv", [("STRIH_PROGRAM_VBAN_LEG=mac:" + LEG_MAC, "STRIH_PROGRAM_VBAN_LEG=" + LEG_MAC)], "mac:"),
    ("strih-snv", [("STRIH_PROGRAM_VBAN_LEG=vlan:70", "STRIH_PROGRAM_VBAN_LEG=vlan:0")], "VLAN"),
    ("strih-snv", [("STRIH_PROGRAM_VBAN_LEG=vlan:70", "STRIH_PROGRAM_VBAN_LEG=vlan:4095")], "VLAN"),
    ("strih-snv", [("STRIH_PROGRAM_VBAN_LEG=vlan:70", "STRIH_PROGRAM_VBAN_LEG=vlan:070")], "VLAN"),
    # the sender's own port list, on the pre-1495 stream-snv (a VBAN box; issue 1519: a Dante box takes none)
    ("stream-snv", [("STRIH_PROGRAM_VBAN_SENDER=" + SENDER, "STRIH_PROGRAM_VBAN_SENDER=10.77.7.30:80")], "port"),
    ("stream-snv", [("STRIH_PROGRAM_VBAN_SENDER=" + SENDER, "STRIH_PROGRAM_VBAN_SENDER=10.77.7.30:6980,")],
     "ports"),
    ("stream-snv", [("STRIH_PROGRAM_VBAN_SENDER=" + SENDER, "STRIH_PROGRAM_VBAN_SENDER=10.77.8.30:6980")], "/24"),
    ("stream-snv", [("STRIH_PROGRAM_VBAN_LEG_ADDR=" + LEG_ADDR, "STRIH_PROGRAM_VBAN_LEG_ADDR=10.77.7.256")], "IPv4"),
    ("stream-snv", [("STRIH_PROGRAM_VBAN_SENDER=" + SENDER, "STRIH_PROGRAM_VBAN_SENDER=10.77.8.232")], "/24"),
    ("stream-snv", [("STRIH_PROGRAM_VBAN_SENDER=" + SENDER, "STRIH_PROGRAM_VBAN_SENDER=" + LEG_ADDR)], "differ"),
    ("stream-snv", [("STRIH_PROGRAM_VBAN_LEG_ADDR=" + LEG_ADDR, f"STRIH_PROGRAM_VBAN_LEG_ADDR={STREAM_SNV}"),
                    ("STRIH_PROGRAM_VBAN_SENDER=" + SENDER, "STRIH_PROGRAM_VBAN_SENDER=10.77.9.232")], "STRIH_IP"),
])
def test_the_loader_refuses_a_malformed_leg(tmp_path, box, edits, word):
    d = _boxes_with(tmp_path, box, edits)
    r = _bash('strih_box_load "$1"', box, env={"STRIH_BOXES_DIR": str(d)})
    assert r.returncode != 0
    assert "STRIH_PROGRAM_VBAN_" in r.stderr and word in r.stderr, r.stderr


def test_the_strih_role_takes_a_leg_of_either_kind(tmp_path):
    # phase 2 (owner 23.10.2026): the strih role gets its own VBAN leg; a NIC leg loads there too
    d = _boxes_with(tmp_path, "strih-snv", [("STRIH_PROGRAM_VBAN_LEG=vlan:70", "STRIH_PROGRAM_VBAN_LEG=mac:" + LEG_MAC)])
    r = _bash(LEG_BODY, "strih-snv", env={"STRIH_BOXES_DIR": str(d)})
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == "mac:%s|%s|%s" % (LEG_MAC, DANTE_SUBNET, STRIH_SENDER)   # a Dante leg: DHCP


def test_a_sender_may_name_its_own_ports_and_the_filter_matches_them_as_a_set(tmp_path):
    # 23.10.2026: strih-snv's setup replaced the live table and dropped the hand rule for the intercom hub's
    # fohabl-strih VBAN on 6980 (the hub lost FOH for ~2 min). One console feeds the hub (6980) AND the strih
    # OBS (6981) on the leg, so the sender carries its own port list and both rules match the set.
    d = _boxes_with(tmp_path, "stream-snv", [("STRIH_PROGRAM_VBAN_SENDER=" + SENDER, "STRIH_PROGRAM_VBAN_SENDER=" + FOH_SENDER)])
    sender = _bash('strih_box_load stream-snv || exit 9\n. "%s"\n_strih_vban_leg_sender' % LEG_LIB,
                   env={"STRIH_BOXES_DIR": str(d)})
    assert sender.returncode == 0, sender.stderr
    assert sender.stdout.strip() == "10.77.7.30 6980,6981"
    text = _render("strih_vban_leg_nft_text", STRIH_VLAN_IF, "10.77.7.30", "6980,6981")
    assert 'iifname "%s" ip saddr 10.77.7.30 udp dport { 6980, 6981 } counter accept' % STRIH_VLAN_IF in text
    assert ('iifname != "%s" iifname != "lo" ip saddr 10.77.7.30 udp dport { 6980, 6981 } counter'
            % STRIH_VLAN_IF) in text
    # a single port keeps the exact pre-change render (stream-snv's live table)
    one = _render("strih_vban_leg_nft_text", LEG_IF, SENDER, "6980")
    assert "udp dport 6980 counter accept" in one and "{ 6980" not in one


# --- the rendered files ----------------------------------------------------------------------------------

def _render(fn, *args):
    r = _bash('. "%s"\n%s "$@"' % (LEG_LIB, fn), *args)
    assert r.returncode == 0, r.stderr
    return r.stdout


def test_the_ruleset_file_is_the_real_nft_render():
    text = _render("strih_vban_leg_nft_text", LEG_IF, SENDER, "6980")
    assert "flush ruleset" not in text
    body = text.split("delete table inet vban_dante70\n", 1)[1]
    assert _norm(re.sub(r"(?m)^\s*#.*$", "", body)) == _norm((FIX / "nft-list-table-netns.txt").read_text())
    assert text.splitlines()[0] == "#!/usr/sbin/nft -f"
    assert "table inet vban_dante70\ndelete table inet vban_dante70\n" in text


def test_the_ruleset_reproduces_the_live_hand_fix_plus_the_off_leg_counter():
    want = _norm((FIX / "nft-list-table-netns.txt").read_text())
    live = _norm((FIX / "nft-list-table-live-23-10.txt").read_text())
    # the off-leg counter counts only the SENDER's packets (a routed packet keeps its source address), so
    # its FAIL never blames the console for another box's VBAN to the same port
    off = 'iifname != "%s" iifname != "lo" ip saddr %s udp dport 6980 counter' % (LEG_IF, SENDER)
    assert [line for line in want if line != off] == live
    assert off in want


def test_a_leg_without_a_sender_passes_only_ping_exactly_like_the_live_strih_snv_table():
    text = _render("strih_vban_leg_nft_text", STRIH_VLAN_IF, "none", "none")
    body = text.split("delete table inet vban_dante70\n", 1)[1]
    live = _norm((FIX / "nft-list-table-strih-snv-live-23-10.txt").read_text())
    assert _norm(re.sub(r"(?m)^\s*#.*$", "", body)) == live
    assert "udp dport" not in body


def test_the_fake_nft_lists_a_loaded_file_exactly_like_the_real_nft():
    # the fakes' `nft -f` + `list table` must be the real nft 1.0.9 render, byte for byte, for both shapes
    for args, fixture in (((LEG_IF, SENDER, "6980"), "nft-list-table-netns.txt"),
                          ((STRIH_VLAN_IF, "none", "none"), "nft-list-table-strih-snv-live-23-10.txt")):
        real = re.sub(r"counter packets \d+ bytes \d+", "counter packets 0 bytes 0", (FIX / fixture).read_text())
        assert fk.nft_render(_render("strih_vban_leg_nft_text", *args)).strip("\n") == real.strip("\n"), fixture


def test_the_expected_listing_is_derived_from_the_ruleset_file():
    got = _render("strih_vban_leg_nft_expected", LEG_IF, SENDER, "6980").strip().split("\n")
    assert got == _norm((FIX / "nft-list-table-netns.txt").read_text())


def test_the_boot_unit_applies_the_file_before_the_network_never_the_distro_service():
    unit = _render("strih_vban_leg_unit_text", "/etc/nftables.d/vban-dante70.nft")
    for want in ("Type=oneshot", "RemainAfterExit=yes", "ExecStart=/usr/sbin/nft -f /etc/nftables.d/vban-dante70.nft",
                 "Before=network-pre.target", "Wants=network-pre.target", "WantedBy=multi-user.target"):
        assert want in unit.splitlines(), want
    assert "nftables.service" not in unit


def test_the_sysctl_dropin_is_keyed_on_the_interface_name():
    text = _render("strih_vban_leg_sysctl_text", LEG_IF)
    lines = [x for x in text.splitlines() if x and not x.startswith("#")]
    assert lines == ["net/ipv4/conf/%s/arp_ignore = 1" % LEG_IF, "net/ipv4/conf/%s/arp_announce = 2" % LEG_IF]


# --- setup: strih_vban_leg_install ----------------------------------------------------------------------------

class Box:
    def __init__(self, tmp_path, **state):
        self.tmp = tmp_path
        self.bin = tmp_path / "bin"
        self.state = tmp_path / "state.json"
        self.proc = tmp_path / "proc-sys"
        self.sysfs = tmp_path / "sys"
        self.etc = tmp_path / "etc"
        self.nft_file = self.etc / "nftables.d" / "vban-dante70.nft"
        self.unit_file = self.etc / "systemd" / "system" / "vban-dante70-filter.service"
        self.sysctl_file = self.etc / "sysctl.d" / "60-vban-dante70.conf"
        state.setdefault("unit_runs_nft", str(self.nft_file))
        state.setdefault("sysfs", str(self.sysfs))
        # issue 1519: a Dante box loads dstack's pinned generic filter -- a file:// mirror of the pinned files,
        # the oneshot that runs its ExecStart lines through the fake nft, the real netns render they list as
        self.dstack_dir = self.etc / "dstack"
        self.dstack_unit = self.etc / "systemd" / "system" / "dstack-dante-leg-filter.service"
        mirror = tmp_path / "dstack-mirror" / "v0.6.299" / "tools" / "linux"
        mirror.mkdir(parents=True, exist_ok=True)
        for f in ("dante-leg.nft", "dante-leg-notrack.nft"):
            (mirror / f).write_bytes((DSTACK_FIX / f).read_bytes())
        state.setdefault("unit_files", {"dstack-dante-leg-filter.service": str(self.dstack_unit)})
        state.setdefault("nft_fixture", str(DSTACK_FIX / "netns-render-zzleg0.70.txt"))
        state.setdefault("nft_fixture_files", [str(DSTACK_FIX / "dante-leg.nft"), str(DSTACK_FIX / "dante-leg-notrack.nft")])
        fk.new_state(self.state, **state)
        self.env = fk.install(self.bin, self.state, self.proc)
        self.env.update({"STRIH_VBAN_LEG_SYSFS": str(self.sysfs), "STRIH_VBAN_LEG_PROC_SYS": str(self.proc),
                         "STRIH_VBAN_LEG_NFT_FILE": str(self.nft_file),
                         "STRIH_VBAN_LEG_UNIT_FILE": str(self.unit_file),
                         "STRIH_VBAN_LEG_SYSCTL_FILE": str(self.sysctl_file), "STRIH_VBAN_LEG_WAIT_S": "0",
                         "STRIH_VBAN_LEG_NM_CONF_FILE": str(self.etc / "NetworkManager" / "conf.d"
                                                            / "90-vban-dante70-retired.conf"),
                         "STRIH_VBAN_LEG_RESET_SEEN_S": "2",
                         "STRIH_DANTE_LEG_URL": "file://%s" % (tmp_path / "dstack-mirror"),
                         "STRIH_DANTE_LEG_CACHE": str(tmp_path / "dstack-cache"),
                         "STRIH_DANTE_LEG_ETC": str(self.dstack_dir), "STRIH_DANTE_LEG_UNIT_FILE": str(self.dstack_unit),
                         "STRIH_DANTE_AVAHI_CONF": str(self.etc / "avahi" / "avahi-daemon.conf"),
                         "STRIH_DANTE_UFW_CONF": str(self.etc / "ufw" / "ufw.conf")})
        self.nic(RIG_IF, "a8:a1:59:00:00:01")

    def nic(self, name, mac, driver=None, physical=True):
        d = self.sysfs / "class" / "net" / name
        d.mkdir(parents=True, exist_ok=True)
        (d / "address").write_text(mac + "\n")
        (d / "carrier").write_text("1\n")
        (d / "carrier_changes").write_text("4\n")
        (d / "flags").write_text("0x1003\n")  # issue 1495: the link admin UP (IFF_UP)
        if physical:
            dev = self.tmp / "devices" / name
            (dev / "driver").parent.mkdir(parents=True, exist_ok=True)
            if driver:
                drv = self.tmp / "drivers" / driver
                drv.mkdir(parents=True, exist_ok=True)
                if not (dev / "driver").exists():
                    (dev / "driver").symlink_to(drv)
            if not (d / "device").exists():
                (d / "device").symlink_to(dev)

    def run(self, fn, box="stream-snv"):
        body = 'strih_box_load "$1" || exit 9\n%s%s' % (GRADE_FNS, fn)
        return _bash(body, box, env=self.env, path_prefix=self.bin)

    def st(self):
        return fk.read_state(self.state)


def _rig_profile():
    return {"uuid": RIG_UUID, "type": "802-3-ethernet",
            "props": {"connection.id": "stream-lan", "connection.interface-name": RIG_IF, "ipv4.method": "manual",
                      "ipv4.addresses": f"{STREAM_SNV}/23", "ipv4.gateway": "10.77.8.1"}}


def _dhcp_profile(uuid="11111111-2222-3333-4444-555555555555", name="Wired connection 1", ifname=""):
    return {"uuid": uuid, "type": "802-3-ethernet",
            "props": {"connection.id": name, "connection.interface-name": ifname, "ipv4.method": "auto",
                      "802-3-ethernet.mac-address": LEG_MAC, "connection.autoconnect": "yes", "ipv6.method": "auto"}}


LIVE_PROPS = {"connection.id": "vban-dante70", "connection.interface-name": LEG_IF, "connection.autoconnect": "yes",
              "ipv4.method": "manual", "ipv4.addresses": "10.77.7.204/32", "ipv4.gateway": "",
              "ipv4.never-default": "yes", "ipv4.ignore-auto-routes": "yes", "ipv4.ignore-auto-dns": "yes",
              "ipv4.dns": "", "ipv4.routes": "10.77.7.0/24 table=70",
              "ipv4.routing-rules": "priority 100 from 10.77.7.204 table 70", "ipv4.dad-timeout": "0",
              "ipv6.method": "disabled",
              "802-3-ethernet.mac-address": ""}


def _fresh_box(tmp_path):
    """A freshly installed stream-snv: the USB-C NIC came up by DHCP on VLAN 70 with a second default route."""
    dhcp = _dhcp_profile()
    b = Box(tmp_path, profiles=[_rig_profile(), dhcp], active={RIG_IF: RIG_UUID, LEG_IF: dhcp["uuid"]},
            applied={RIG_IF: _rig_profile()["props"], LEG_IF: dict(dhcp["props"])},
            dhcp={LEG_IF: "10.77.7.108/24"}, nft_counters=[[100, 0], [350, 0]])
    b.nic(LEG_IF, LEG_MAC)
    return b, dhcp


def _live_box(tmp_path, **over):
    """stream-snv as the hand fix left it at 10:07: profile right + active, the table loaded, nothing on disk."""
    prof = {"uuid": "565ed2bb-cc72-31b4-88bb-d937e55c3c2d", "type": "802-3-ethernet", "props": dict(LIVE_PROPS)}
    kw = dict(profiles=[_rig_profile(), prof], active={RIG_IF: RIG_UUID, LEG_IF: prof["uuid"]},
              applied={RIG_IF: _rig_profile()["props"], LEG_IF: dict(LIVE_PROPS)},
              nft_counters=[[100, 0], [350, 0]])
    kw.update(over)
    b = Box(tmp_path, **kw)
    b.nic(LEG_IF, LEG_MAC)
    return b, prof


def test_install_on_a_fresh_box_adopts_the_dhcp_profile_and_leaves_one_vban_route(tmp_path):
    b, dhcp = _fresh_box(tmp_path)
    r = b.run("strih_vban_leg_install")
    assert r.returncode == 0, r.stdout + r.stderr
    s = b.st()
    leg = [p for p in s["profiles"] if p["uuid"] == dhcp["uuid"]]
    assert leg, "the existing DHCP profile on the leg is adopted, never a second one created"
    props = leg[0]["props"]
    for k, v in LIVE_PROPS.items():
        if k != "802-3-ethernet.mac-address":
            assert props.get(k) == v, (k, props.get(k))
    assert len(s["profiles"]) == 2 and not fk.calls(s, "nmcli", "connection", "add")
    assert s["applied"][LEG_IF]["ipv4.addresses"] == "10.77.7.204/32"
    # the rig NIC's profile is never CHANGED (reading every profile to find the leg's is expected)
    for c in fk.calls(s, "nmcli"):
        if c[:1] != ["-g"]:
            assert RIG_UUID not in c and RIG_IF not in c and "stream-lan" not in c, c
    # the filter: written, enabled, applied before the address moved
    assert b.nft_file.read_text() == _render("strih_vban_leg_nft_text", LEG_IF, SENDER, "6980")
    assert s["units"]["vban-dante70-filter.service"] == {"enabled": True, "active": True}
    log = s["log"]
    restart = next(i for i, c in enumerate(log) if c[:3] == ["systemctl", "restart", "vban-dante70-filter.service"])
    moved = [i for i, c in enumerate(log) if c[0] == "nmcli" and ("reapply" in c or "up" in c)]
    assert moved and restart < moved[0], "the filter is in place before the leg takes its address"
    # the ARP sysctls: the drop-in and the live values
    assert "arp_ignore = 1" in b.sysctl_file.read_text()
    conf = b.proc / "net" / "ipv4" / "conf" / LEG_IF
    assert (conf / "arp_ignore").read_text().strip() == "1" and (conf / "arp_announce").read_text().strip() == "2"


def test_a_refused_reapply_falls_back_to_bringing_the_leg_up(tmp_path):
    b, dhcp = _fresh_box(tmp_path)
    s = fk.read_state(b.state)
    s["reapply_fails"] = True
    b.state.write_text(json.dumps(s))
    r = b.run("strih_vban_leg_install")
    assert r.returncode == 0, r.stdout + r.stderr
    s = b.st()
    assert fk.calls(s, "nmcli", "device", "reapply", LEG_IF)
    assert fk.calls(s, "nmcli", "connection", "up", dhcp["uuid"])
    assert s["applied"][LEG_IF]["ipv4.addresses"] == "10.77.7.204/32"


def test_a_second_run_changes_nothing(tmp_path):
    b, _ = _fresh_box(tmp_path)
    assert b.run("strih_vban_leg_install").returncode == 0
    n = len(b.st()["log"])
    mt = (b.nft_file.stat().st_mtime_ns, b.unit_file.stat().st_mtime_ns, b.sysctl_file.stat().st_mtime_ns)
    r = b.run("strih_vban_leg_install")
    assert r.returncode == 0, r.stderr
    s = b.st()
    new = s["log"][n:]
    for c in new:
        assert c[:3] != ["nmcli", "connection", "modify"] and "up" not in c[1:3] and "reapply" not in c, c
        assert c[:2] not in (["systemctl", "restart"], ["systemctl", "enable"], ["systemctl", "daemon-reload"]), c
    assert mt == (b.nft_file.stat().st_mtime_ns, b.unit_file.stat().st_mtime_ns, b.sysctl_file.stat().st_mtime_ns)


def test_install_on_the_live_box_never_bounces_the_leg(tmp_path):
    b, prof = _live_box(tmp_path, nft_render=(FIX / "nft-list-table-live-23-10.txt").read_text())
    r = b.run("strih_vban_leg_install")
    assert r.returncode == 0, r.stdout + r.stderr
    s = b.st()
    assert not fk.calls(s, "nmcli", "connection", "modify")
    assert not fk.calls(s, "nmcli", "connection", "up") and not fk.calls(s, "nmcli", "device", "reapply")
    assert not fk.calls(s, "nmcli", "connection", "delete")
    assert s["active"][LEG_IF] == prof["uuid"]
    # the hand-applied table lacks the off-leg counter: the file is written and the table replaced
    assert fk.calls(s, "systemctl", "restart", "vban-dante70-filter.service")
    assert b.sysctl_file.exists()


def test_a_second_profile_on_the_leg_is_deleted(tmp_path):
    b, prof = _live_box(tmp_path)
    s = fk.read_state(b.state)
    s["profiles"].append(_dhcp_profile(uuid="99999999-2222-3333-4444-555555555555", ifname=LEG_IF))
    b.state.write_text(json.dumps(s))
    r = b.run("strih_vban_leg_install")
    assert r.returncode == 0, r.stdout + r.stderr
    s = b.st()
    assert fk.calls(s, "nmcli", "connection", "delete", "99999999-2222-3333-4444-555555555555")
    assert [p["uuid"] for p in s["profiles"]] == [RIG_UUID, prof["uuid"]]


def test_an_absent_adapter_warns_by_its_mac_and_changes_nothing(tmp_path):
    # supervisor decision 23.10.2026: an unplugged leg NIC must not fail the whole setup-strih run (it runs
    # inside a genlock deploy after OBS stopped); setup WARNs naming the MAC, verify item 9 FAILs it.
    b = Box(tmp_path, profiles=[_rig_profile()], active={RIG_IF: RIG_UUID}, applied={RIG_IF: _rig_profile()["props"]})
    r = b.run("strih_vban_leg_install")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "WARN" in r.stdout and LEG_MAC in r.stdout
    s = b.st()
    assert not fk.calls(s, "nmcli", "connection", "modify") and not fk.calls(s, "systemctl", "restart")
    assert not b.nft_file.exists() and not b.sysctl_file.exists()


def test_an_uncabled_leg_keeps_the_profile_and_warns(tmp_path):
    b = Box(tmp_path, profiles=[_rig_profile()], active={RIG_IF: RIG_UUID}, applied={RIG_IF: _rig_profile()["props"]},
            carrier={LEG_IF: False})
    b.nic(LEG_IF, LEG_MAC)
    r = b.run("strih_vban_leg_install")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "WARN" in r.stdout and LEG_IF in r.stdout
    s = b.st()
    made = [p for p in s["profiles"] if p["props"].get("connection.id") == "vban-dante70"]
    assert len(made) == 1 and made[0]["props"]["ipv4.addresses"] == "10.77.7.204/32"
    add = fk.calls(s, "nmcli", "connection", "add")
    assert add and "ipv4.method" in add[0] and "manual" in add[0], "created already static: never a DHCP moment"


def test_a_vlan_shaped_twin_of_the_nic_is_never_taken_for_the_leg(tmp_path):
    # a VLAN on the USB NIC shares its MAC; only the physical NIC (a device link) is the leg
    b, prof = _live_box(tmp_path)
    b.nic(LEG_IF + ".9", LEG_MAC, physical=False)
    r = b.run("strih_vban_leg_install")
    assert r.returncode == 0, r.stdout + r.stderr
    assert not fk.calls(b.st(), "nmcli", "connection", "modify")


def test_a_box_without_a_leg_skips(tmp_path):
    b = Box(tmp_path)
    r = b.run("strih_vban_leg_install", box="stream-pp")
    assert r.returncode == 0, r.stderr
    assert "SKIP" in r.stdout
    assert not fk.calls(b.st(), "nmcli") and not fk.calls(b.st(), "nft")


# --- the VLAN kind on the rig NIC (strih-snv) ---------------------------------------------------------------

STRIH_UUID = "43486881-5376-378d-a2b5-2fbc1407fe55"
VLAN_UUID = "3d6275b8-0062-432c-b748-a6744032b4bd"
# issue 1485: the box declares Dante devices, so the converged leg is the real /24 with its connected
# route held in table 70; VLAN_PROPS_1439 is what the box carries live until setup runs.
VLAN_PROPS_1439 = {"connection.id": "vban-dante70", "connection.interface-name": STRIH_VLAN_IF,
                   "connection.autoconnect": "yes", "vlan.parent": STRIH_RIG, "vlan.id": "70",
                   "ipv4.method": "manual", "ipv4.addresses": "10.77.7.202/32", "ipv4.gateway": "",
                   "ipv4.never-default": "yes", "ipv4.ignore-auto-routes": "yes", "ipv4.ignore-auto-dns": "yes",
                   "ipv4.dns": "", "ipv4.routes": "10.77.7.0/24 table=70",
                   "ipv4.routing-rules": "priority 100 from 10.77.7.202 table 70", "ipv4.dad-timeout": "0",
                   "ipv6.method": "disabled"}
VLAN_PROPS = dict(VLAN_PROPS_1439, **{"ipv4.addresses": "10.77.7.202/24", "ipv4.routes": "",
                                      "ipv4.route-table": "70", "ipv4.route-metric": "900"})  # metric: issue 1507


def _strih_rig():
    return {"uuid": STRIH_UUID, "type": "802-3-ethernet",
            "props": {"connection.id": "strih-lan", "connection.interface-name": STRIH_RIG,
                      "ipv4.method": "manual", "ipv4.addresses": "10.77.9.202/23", "ipv4.gateway": "10.77.8.1"}}


def _strih_box(tmp_path, vlan_props=None, vlan_active=True, **over):
    """strih-snv: the atlantic rig NIC enp7s0, the VLAN 70 profile as applied by hand at 10:31 (or none)."""
    profiles = [_strih_rig()]
    active = {STRIH_RIG: STRIH_UUID}
    applied = {STRIH_RIG: _strih_rig()["props"]}
    if vlan_props is not None:
        profiles.append({"uuid": VLAN_UUID, "type": "vlan", "props": dict(vlan_props)})
        if vlan_active:
            active[STRIH_VLAN_IF] = VLAN_UUID
            applied[STRIH_VLAN_IF] = dict(vlan_props)
    kw = dict(profiles=profiles, active=active, applied=applied, rig_if=STRIH_RIG,
              nft_render=(FIX / "nft-list-table-strih-snv-live-23-10.txt").read_text(),
              live_render_file=str(FIX / "nft-list-table-strih-snv-live-23-10.txt"),
              units={"vban-dante70-filter.service": {"enabled": True, "active": True}})
    kw.update(over)
    b = Box(tmp_path, **kw)
    b.nic(STRIH_RIG, "00:24:27:15:e4:da", driver="atlantic")
    if vlan_props is not None and vlan_active:
        b.nic(STRIH_VLAN_IF, "00:24:27:15:e4:da", physical=False)
    return b


def _strih_vban_rollback(tmp_path):
    """strih-snv with no Dante device (its VBAN rollback shape, issue 1519): the VBAN program facts back."""
    return _boxes_with(tmp_path, "strih-snv", [
        ("STRIH_DANTE_DEVICES=" + STRIH_DEVICES, "STRIH_DANTE_DEVICES=none"),
        ("STRIH_PROGRAM_VBAN_STREAMS=none", "STRIH_PROGRAM_VBAN_STREAMS=strih-obs"),
        ("STRIH_PROGRAM_VBAN_PORT=none", "STRIH_PROGRAM_VBAN_PORT=6981"),
        ("STRIH_PROGRAM_VBAN_RESERVE_MS=none", "STRIH_PROGRAM_VBAN_RESERVE_MS=30"),
        ("STRIH_DANTE_NETWORK_LATENCY_MS=1", "STRIH_DANTE_NETWORK_LATENCY_MS=none"),
        ("STRIH_DANTE_RECEIVE_BUFFER_MS=12.041666", "STRIH_DANTE_RECEIVE_BUFFER_MS=none"),
        ("STRIH_DANTE_RX_STAMP_MARGIN_MS=10", "STRIH_DANTE_RX_STAMP_MARGIN_MS=none"),   # issue 1425
        # issue 1553: a VBAN-only leg keeps the fixed /32 the console unicasts to (only a Dante leg is DHCP)
        ("STRIH_PROGRAM_VBAN_LEG_ADDR=" + DANTE_SUBNET, "STRIH_PROGRAM_VBAN_LEG_ADDR=" + STRIH_LEG_ADDR)])


def _mutations(s):
    return [c for c in fk.calls(s, "nmcli") if c[:1] != ["-g"]]


# --- issue 1485: the Dante variant of the leg -------------------------------------------------------------


def test_only_the_snv_boxes_declare_dante_devices():
    """Owner 2.11.2026: PP got no Dante then. issue 1495: stream-snv's own device (stream-snv-obs, issue 1570). issue 1536
    (18.11.2026, PP's new switch + dsg): the PP boxes take their program over Dante too (no intercom device)."""
    want = {"strih-snv": STRIH_DEVICES, "stream-snv": "stream-snv-obs=4440:8800:4455",
            "strih-pp": "strih-pp-intercom=4442:8802:4457 strih-pp-obs=4440:8800:4455 strih-pp-vswitcher=4443:8803:4458",
            "stream-pp": "stream-pp-obs=4440:8800:4455"}   # intercom#32; issue 1570: the PP names
    for box in sorted(p.stem for p in BOXES.glob("*.env")):
        r = _bash('strih_box_load "$1" || exit 9\nstrih_lx_dante_devices', box, env={"STRIH_BOXES_DIR": str(BOXES)})
        assert r.returncode == 0, (box, r.stderr)
        assert r.stdout.strip() == want.get(box, "none"), box


TX_KEEPALIVE = 'iifname "enp56s0.70" ip saddr 10.77.7.0/24 udp dport 32768-60999 counter accept'


@pytest.mark.parametrize("value,word", [
    ("strih-obs", "name=arc"),
    ("x=1:2:3", "name=arc"),
    ("strih-obs=4440:8800:4455:47200", "name=arc"),
    ("strih-obs=4440:8800:70000", "1024..65535"),
    ("a=4440:8800:4455 b=4441:8801:4455", "used twice"),
])
def test_the_loader_refuses_malformed_or_overlapping_devices(tmp_path, value, word):
    d = _boxes_with(tmp_path, "strih-snv", [("STRIH_DANTE_DEVICES=" + STRIH_DEVICES, "STRIH_DANTE_DEVICES=" + value)])
    r = _bash('strih_box_load strih-snv', env={"STRIH_BOXES_DIR": str(d)})
    assert r.returncode != 0 and word in r.stderr, r.stderr


def test_the_loader_takes_devices_without_a_leg_but_never_beside_a_vban_program(tmp_path):
    """issue 1536 (dstack 18.11.2026, PP's flat network): a Dante box may run on its rig NIC with no leg
    (tests/python/test_strih_dante_legless_1536.py); strih-pp still declares its VBAN program, so the one
    program source rule refuses it -- never a "needs a leg" refusal any more."""
    # strih-pp's own program device (issue 1570: SNV's devices are another box's names, refused before this rule)
    d = _boxes_with(tmp_path, "strih-pp", [("STRIH_DANTE_DEVICES=none", "STRIH_DANTE_DEVICES=strih-pp-obs=4440:8800:4455")])
    r = _bash('strih_box_load strih-pp', env={"STRIH_BOXES_DIR": str(d)})
    assert r.returncode != 0 and "needs a leg" not in r.stderr, r.stderr
    assert "is the program source" in r.stderr, r.stderr


def test_the_live_32_moves_to_the_24_by_reapply_never_a_link_change(tmp_path):
    """The HARD trap: strih-snv's VLAN exists, so the change must be modify + reapply and nothing else."""
    b = _strih_box(tmp_path, VLAN_PROPS_1439)
    r = b.run("strih_vban_leg_install", box="strih-snv")
    assert r.returncode == 0, r.stdout + r.stderr
    s = b.st()
    assert fk.calls(s, "nmcli", "device", "reapply", STRIH_VLAN_IF)
    for verb in ("up", "down", "add", "delete"):
        assert not fk.calls(s, "nmcli", "connection", verb), verb
    assert "WARNING" not in r.stdout
    ap = s["applied"][STRIH_VLAN_IF]
    # issue 1553: the converged Dante leg is DHCP (no fixed address), its rule covers the subnet
    assert ap["ipv4.method"] == "auto" and ap["ipv4.addresses"] == ""
    assert ap["ipv4.route-table"] == "70" and ap["ipv4.routes"] == ""
    assert ap["ipv4.routing-rules"] == fk.DANTE_RULE and ap["ipv4.never-default"] == "yes"


def test_the_grade_passes_the_converged_dante_leg_and_fails_the_old_32(tmp_path):
    (tmp_path / "a").mkdir(); (tmp_path / "b").mkdir()
    b = _strih_box(tmp_path / "a", VLAN_PROPS)
    assert b.run("strih_vban_leg_install", box="strih-snv").returncode == 0
    rows = _rows(b.run("strih_vban_leg_grade", box="strih-snv"))
    assert any("rp_filter=2" in x for x in rows if x.startswith("OK|")), rows
    assert any("/24 only" in x for x in rows if x.startswith("OK|")), rows
    old = _strih_box(tmp_path / "b", VLAN_PROPS_1439)
    fk.write_proc(old.proc, STRIH_VLAN_IF, 1, 2)
    rows = _rows(old.run("strih_vban_leg_grade", box="strih-snv"))
    assert any("(vban-leg) routes" in x and "10.77.7.0/24" in x for x in rows if x.startswith("BAD|")), rows
    assert any("(vban-leg) dante" in x and "rp_filter" in x for x in rows if x.startswith("BAD|")), rows


def test_vlan_install_without_a_sender_never_touches_the_link(tmp_path):
    b = _strih_box(tmp_path, VLAN_PROPS_1439)  # the VBAN rollback shape: the /32 leg
    # the ping-only path (a VLAN leg with no sender declared) on strih-snv's VBAN rollback shape (issue 1519)
    b.env["STRIH_BOXES_DIR"] = str(_strih_vban_rollback(tmp_path))
    r = b.run("strih_vban_leg_install", box="strih-snv")
    assert r.returncode == 0, r.stdout + r.stderr
    s = b.st()
    assert _mutations(s) == [], _mutations(s)
    assert "WARNING" not in r.stdout
    r2 = _bash('. "%s"\nstrih_vban_leg_nft_text "$@"' % LEG_LIB, STRIH_VLAN_IF, "none", "none")
    assert b.nft_file.read_text() == r2.stdout
    lines = [x for x in b.sysctl_file.read_text().splitlines() if not x.startswith("#")]
    assert lines == ["net/ipv4/conf/enp7s0.70/arp_ignore = 1", "net/ipv4/conf/enp7s0.70/arp_announce = 2"]


def test_vlan_first_creation_warns_of_the_link_reset_and_activates_once(tmp_path):
    b = _strih_box(tmp_path, None, units={}, reset_plan=["stale", "down", "down", "back"])
    r = b.run("strih_vban_leg_install", box="strih-snv")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "WARNING" in r.stdout and "atlantic" in r.stdout and "8 s" in r.stdout and STRIH_RIG in r.stdout
    s = b.st()
    add = fk.calls(s, "nmcli", "connection", "add")
    assert len(add) == 1
    a = add[0]
    assert a[a.index("type") + 1] == "vlan" and a[a.index("ifname") + 1] == STRIH_VLAN_IF
    assert a[a.index("vlan.parent") + 1] == STRIH_RIG and a[a.index("vlan.id") + 1] == "70"
    assert a[a.index("connection.autoconnect") + 1] == "no", "created down: exactly one activation, ours"
    ups = fk.calls(s, "nmcli", "connection", "up")
    assert len(ups) == 1 and "ifname" not in ups[0], "the VLAN profile names its device; no ifname for a device not yet there"
    assert not [c for c in s["log"] if c[0] == "nm-autoconnect"], "no second activation"
    assert "the rig link %s is up again" % STRIH_RIG in r.stdout, r.stdout
    # the driver reports the carrier drop a poll late: a wait that passed on the stale first read would
    # send step 14 into the ~8 s outage
    assert "after 0 s" not in r.stdout and s["reset_plan"] == [], r.stdout
    cc = (b.sysfs / "class" / "net" / STRIH_RIG / "carrier_changes").read_text().strip()
    assert cc == "6", cc
    made = [p for p in s["profiles"] if p["props"].get("connection.id") == "vban-dante70"][0]
    assert made["props"]["connection.autoconnect"] == "yes"
    assert s["applied"][STRIH_VLAN_IF]["ipv4.method"] == "auto"   # issue 1553: created as the DHCP leg
    assert s["applied"][STRIH_VLAN_IF]["ipv4.addresses"] == ""
    assert not fk.calls(s, "nmcli", "connection", "delete")


def test_vlan_first_creation_waits_for_the_rig_link_and_warns_when_it_stays_down(tmp_path):
    b = _strih_box(tmp_path, None, units={})
    (b.sysfs / "class" / "net" / STRIH_RIG / "carrier").write_text("0\n")
    b.env["STRIH_VBAN_LEG_LINK_WAIT_S"] = "1"
    r = b.run("strih_vban_leg_install", box="strih-snv")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "rig link" in r.stdout and STRIH_RIG in r.stdout and "not back" in r.stdout, r.stdout


def test_vlan_first_creation_on_a_nic_that_never_resets_returns_with_a_note(tmp_path):
    b = _strih_box(tmp_path, None, units={})
    r = b.run("strih_vban_leg_install", box="strih-snv")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "no carrier change" in r.stdout and "WARNING: the rig link" not in r.stdout, r.stdout


def test_vlan_a_failed_first_activation_is_never_armed(tmp_path):
    # NetworkManager would activate an armed profile later, during step 14: the reset with nobody waiting
    b = _strih_box(tmp_path, None, units={}, carrier={STRIH_VLAN_IF: False})
    r = b.run("strih_vban_leg_install", box="strih-snv")
    assert r.returncode != 0
    assert STRIH_VLAN_IF in r.stderr and "maintenance window" in r.stderr, r.stderr
    s = b.st()
    made = [p for p in s["profiles"] if p["props"].get("connection.id") == "vban-dante70"][0]
    assert made["props"]["connection.autoconnect"] == "no"
    assert not [c for c in s["log"] if c[0] == "nm-autoconnect"] and STRIH_VLAN_IF not in s["active"]


def test_an_unreadable_active_list_is_named_never_read_as_inactive(tmp_path):
    b = _strih_box(tmp_path, VLAN_PROPS, active_list_fails=True)
    r = b.run("strih_vban_leg_install", box="strih-snv")
    assert r.returncode != 0
    assert "active connections" in r.stderr and "maintenance window" not in r.stderr, r.stderr
    assert _mutations(b.st()) == []


def test_vlan_an_inactive_profile_is_never_armed(tmp_path):
    # a run killed after `add ... autoconnect no`, or a profile an operator left down: arming autoconnect would
    # make NetworkManager activate it at once -- the unannounced atlantic link reset
    b = _strih_box(tmp_path, dict(VLAN_PROPS, **{"connection.autoconnect": "no", "ipv4.routing-rules": ""}),
                   vlan_active=False)
    r = b.run("strih_vban_leg_install", box="strih-snv")
    assert r.returncode != 0
    assert "maintenance window" in r.stderr, r.stderr
    s = b.st()
    assert _mutations(s) == [] and STRIH_VLAN_IF not in s["active"]


def test_vlan_route_change_is_reapplied_never_recreated(tmp_path):
    old = dict(VLAN_PROPS, **{"ipv4.routing-rules": "", "ipv4.routes": ""})
    b = _strih_box(tmp_path, old)
    r = b.run("strih_vban_leg_install", box="strih-snv")
    assert r.returncode == 0, r.stdout + r.stderr
    s = b.st()
    assert fk.calls(s, "nmcli", "connection", "modify", VLAN_UUID)
    assert fk.calls(s, "nmcli", "device", "reapply", STRIH_VLAN_IF)
    assert not fk.calls(s, "nmcli", "connection", "up") and not fk.calls(s, "nmcli", "connection", "delete")
    assert not fk.calls(s, "nmcli", "connection", "add") and not fk.calls(s, "nmcli", "connection", "down")


def test_vlan_refused_reapply_fails_without_bouncing_the_rig_link(tmp_path):
    old = dict(VLAN_PROPS, **{"ipv4.routing-rules": ""})
    b = _strih_box(tmp_path, old, reapply_fails=True)
    r = b.run("strih_vban_leg_install", box="strih-snv")
    assert r.returncode != 0
    assert "reapply" in r.stderr and "atlantic" in r.stderr
    s = b.st()
    assert not fk.calls(s, "nmcli", "connection", "up") and not fk.calls(s, "nmcli", "connection", "delete")


def test_vlan_identity_change_is_refused_untouched(tmp_path):
    b = _strih_box(tmp_path, dict(VLAN_PROPS, **{"vlan.id": "71"}))
    r = b.run("strih_vban_leg_install", box="strih-snv")
    assert r.returncode != 0
    assert "vlan.id" in r.stderr
    assert _mutations(b.st()) == []


def test_vlan_needs_the_rig_nic(tmp_path):
    b = Box(tmp_path)
    r = b.run("strih_vban_leg_install", box="strih-snv")
    assert r.returncode != 0
    assert "rig NIC" in r.stderr
    assert _mutations(b.st()) == [] and not b.nft_file.exists()


def test_vlan_grade_passes_a_leg_without_a_sender_with_a_ping_only_note(tmp_path):
    b = _strih_box(tmp_path, VLAN_PROPS_1439)  # the VBAN rollback shape: the /32 leg
    # the ping-only path (a VLAN leg with no sender declared) on strih-snv's VBAN rollback shape (issue 1519)
    b.env["STRIH_BOXES_DIR"] = str(_strih_vban_rollback(tmp_path))
    assert b.run("strih_vban_leg_install", box="strih-snv").returncode == 0
    before = len(fk.calls(b.st(), "systemctl", "restart"))
    rows = _rows(b.run("strih_vban_leg_grade", box="strih-snv"))
    assert not [x for x in rows if x.startswith("BAD|")], rows
    notes = [x for x in rows if x.startswith("NOTE|")]
    assert len(notes) == 1 and "sender" in notes[0], rows
    assert any(STRIH_VLAN_IF in x and "VLAN 70" in x for x in rows if x.startswith("OK|")), rows
    assert _mutations(b.st()) == [] and len(fk.calls(b.st(), "systemctl", "restart")) == before


def test_vlan_grade_fails_a_missing_vlan_interface(tmp_path):
    b = _strih_box(tmp_path, VLAN_PROPS, vlan_active=False)
    fk.write_proc(b.proc, STRIH_VLAN_IF, 1, 2)
    bad = [x for x in _rows(b.run("strih_vban_leg_grade", box="strih-snv")) if x.startswith("BAD|")]
    assert bad and STRIH_VLAN_IF in bad[0] and "8 s" in bad[0], bad


# --- verify: strih_vban_leg_grade --------------------------------------------------------------------------

def _rows(r):
    assert r.returncode == 0, r.stderr
    return [line for line in r.stdout.splitlines() if line[:3] in ("OK|", "BAD", "NOT")]


def _healthy(tmp_path, **over):
    kw = dict(nft_render=(FIX / "nft-list-table-netns.txt").read_text(),
              units={"vban-dante70-filter.service": {"enabled": True, "active": True}})
    kw.update(over)
    b, prof = _live_box(tmp_path, **kw)
    fk.write_proc(b.proc, LEG_IF, 1, 2)
    return b


def test_grade_passes_the_codified_leg(tmp_path):
    rows = _rows(_healthy(tmp_path).run("strih_vban_leg_grade"))
    assert rows and all(x.startswith("OK|(vban-leg)") for x in rows), rows
    assert any("250 packets" in x and SENDER in x for x in rows), rows


def test_grade_fails_when_no_vban_arrives_on_the_leg(tmp_path):
    rows = _rows(_healthy(tmp_path, nft_counters=[[500, 0], [500, 0]]).run("strih_vban_leg_grade"))
    bad = [x for x in rows if x.startswith("BAD|")]
    assert len(bad) == 1 and SENDER in bad[0] and LEG_ADDR in bad[0] and "stream" in bad[0], rows


def test_grade_fails_when_vban_still_arrives_off_the_leg(tmp_path):
    rows = _rows(_healthy(tmp_path, nft_counters=[[500, 10], [700, 60]]).run("strih_vban_leg_grade"))
    bad = [x for x in rows if x.startswith("BAD|")]
    assert len(bad) == 1 and "off the leg" in bad[0] and "50" in bad[0], rows


def test_grade_fails_a_dhcp_leg_with_its_default_route(tmp_path):
    dhcp = _dhcp_profile(ifname=LEG_IF)
    b = _healthy(tmp_path, profiles=[_rig_profile(), dhcp], active={RIG_IF: RIG_UUID, LEG_IF: dhcp["uuid"]},
                 applied={RIG_IF: _rig_profile()["props"], LEG_IF: dict(dhcp["props"])},
                 dhcp={LEG_IF: "10.77.7.108/24"})
    rows = _rows(b.run("strih_vban_leg_grade"))
    text = "\n".join(x for x in rows if x.startswith("BAD|"))
    assert "default route" in text and "10.77.7.108/24" in text and "vban-dante70" in text, rows


def test_grade_fails_the_live_table_until_setup_ran(tmp_path):
    rows = _rows(_healthy(tmp_path, nft_render=(FIX / "nft-list-table-live-23-10.txt").read_text(),
                          units={}).run("strih_vban_leg_grade"))
    bad = [x for x in rows if x.startswith("BAD|")]
    assert any("(vban-leg) filter" in x for x in bad), rows


def test_grade_fails_missing_arp_sysctls(tmp_path):
    b = _healthy(tmp_path)
    fk.write_proc(b.proc, LEG_IF, 0, 0)
    bad = [x for x in _rows(b.run("strih_vban_leg_grade")) if x.startswith("BAD|")]
    assert len(bad) == 1 and "arp_ignore" in bad[0], bad


def test_grade_names_the_mac_of_an_absent_adapter(tmp_path):
    b = Box(tmp_path)
    rows = _rows(b.run("strih_vban_leg_grade"))
    assert len(rows) == 1 and rows[0].startswith("BAD|") and LEG_MAC in rows[0], rows


def test_grade_says_run_as_root_when_the_table_is_unreadable(tmp_path):
    rows = _rows(_healthy(tmp_path, nft_unreadable=True).run("strih_vban_leg_grade"))
    bad = [x for x in rows if x.startswith("BAD|")]
    assert len(bad) == 1 and "root" in bad[0], rows


def test_grade_notes_a_box_without_a_leg(tmp_path):
    rows = _rows(Box(tmp_path).run("strih_vban_leg_grade", box="stream-pp"))
    assert len(rows) == 1 and rows[0].startswith("NOTE|(vban-leg)"), rows


# --- the wiring ---------------------------------------------------------------------------------------------

def test_setup_step_13_installs_the_leg_on_every_role():
    s = SETUP.read_text()
    i = s.index("strih_intercom_hub_remove ||")
    j = s.index("step 14 ")
    # issue 1495: a failed install still runs the after-change restart before it fails (a leg it touched stalls
    # a running hub), so the line is `|| { ...; fail ...; }`; it still sits right after the role branch
    assert "\nfi\nstrih_vban_leg_install || " in s[i:j], "after the role branch: both roles"
    assert 'fail "issue 1439: the VBAN-only leg' in s[i:j]
    assert s.count("strih_vban_leg_install") == 1


def test_verify_item_9_grades_the_leg_on_every_role():
    v = VERIFY.read_text()
    item9 = v[v.index("# 9) program audio"):v.index("# 9b)")]
    assert item9.rstrip("\n").splitlines()[-1].startswith("strih_vban_leg_grade"), "after the role branch"
    assert v.count("strih_vban_leg_grade") == 1


def test_the_provision_lib_sources_the_leg_lib():
    assert "strih-vban-leg.sh" in PROVISION.read_text()


def test_both_orchestrators_stay_within_their_line_budget():
    for f in (SETUP, VERIFY):
        assert len(f.read_text().splitlines()) <= 1000, f
