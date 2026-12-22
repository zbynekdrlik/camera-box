"""Issue 1569 (dstack#526, 2.12.2026): every Dante flow gets its OWN RX queue and CPU on a strih box.

strih-snv's dsg flows (intercom, strih-obs) went late by 2-4 ms in the kernel receive stamp while a JPEG XS
camera queue shared their CPU: the camera senders use ephemeral source ports, so a restart re-hashes a camera
to any RSS queue. The placement oneshot now, on a box whose VLAN leg is `vlan:N` (STRIH_PROGRAM_VBAN_LEG):
  * a VLAN filter rule sends VLAN N to queue 1 (`ethtool -N <nic> flow-type ether vlan N m 0xf000 action 1
    loc 0`, only when it is not there yet);
  * the RSS table keeps queue 1 out (`ethtool -X <nic> weight 1 0 1 1 ...`, only when queue 1 is in it);
  * queue 1's IRQ (msi order: IRQ k = queue k) goes alone on the FIRST placement CPU, the other IRQs by load
    over the rest; the skew check grades the same reservation.
A driver that refuses the rule or the table keeps the plain placement (logged). The harness is the one of
test_strih_housekeeping_1425.py (imported as a module, so its tests are not collected twice)."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_strih_housekeeping_1425 as hk  # noqa: E402

# an atlantic2 model: no channel control, 8 rings, a VLAN filter list and a 64-entry RSS table in a state dir
FAKE_AQ = r'''#!/usr/bin/env python3
import json, os, sys
st = os.environ["FAKE_AQ_STATE"]
with open(os.environ["FAKE_ETHTOOL_LOG"], "a") as f:
    f.write(" ".join(sys.argv[1:]) + "\n")
s = json.load(open(st))
a = sys.argv[1:]
if a[0] == "-l":
    print("netlink error: Operation not supported", file=sys.stderr); sys.exit(1)
if a[0] == "-S":
    p = os.environ.get("FAKE_ETHTOOL_STATS")
    if not p:
        sys.exit(1)
    print("NIC statistics:"); print(open(p).read(), end=""); sys.exit(0)
if a[0] == "-x":
    print("RX flow hash indirection table for %s with 8 RX ring(s):" % a[1])
    t = s["table"]
    for i in range(0, len(t), 8):
        print("%5d: " % i + " ".join("%5d" % q for q in t[i:i + 8]))
    print("RSS hash key:\nOperation not supported"); sys.exit(0)
if a[0] == "-n":
    print("8 RX rings available\nTotal %d rules\n" % len(s["rules"]))
    for r in s["rules"]:
        print("Filter: %d\n\tFlow Type: Raw Ethernet\n\tVLAN: 0x%x mask: 0xf000\n\tAction: Direct to queue %d\n"
              % (r["loc"], r["vlan"], r["queue"]))
    sys.exit(0)
if a[0] == "-N":
    if os.environ.get("FAKE_AQ_REFUSE_N"):
        print("rmgr: Cannot insert RX class rule: Operation not supported", file=sys.stderr); sys.exit(1)
    kv = dict(zip(a[2::2], a[3::2]))
    assert kv["flow-type"] == "ether" and kv["m"] == "0xf000", a
    s["rules"] = [r for r in s["rules"] if r["loc"] != int(kv["loc"])]
    s["rules"].append({"loc": int(kv["loc"]), "vlan": int(kv["vlan"]), "queue": int(kv["action"])})
elif a[0] == "-X":
    if os.environ.get("FAKE_AQ_REFUSE_X"):
        sys.exit(1)
    assert a[2] == "weight", a
    w = [int(x) for x in a[3:]]
    qs = [q for q, x in enumerate(w) for _ in range(x)]
    s["table"] = [qs[i % len(qs)] for i in range(64)]
json.dump(s, open(st, "w"))
'''

RATES = {134: 300, 135: 18000, 136: 52000, 137: 90, 138: 32000, 139: 26000, 140: 26000, 141: 300, 142: 10}


def _aq_box(tmp_path, rules=(), table=None, start=None, rates=RATES, env=None, render_env=None):
    import json
    sysr, irq_dir, bin_dir, e = hk._pcie_box(tmp_path, irqs=sorted(rates))
    (tmp_path / "online").write_text("0-15\n")
    hk._exe(bin_dir / "ethtool", FAKE_AQ)
    state = {"rules": [dict(r) for r in rules], "table": table or [i % 8 for i in range(64)]}
    (tmp_path / "aq.json").write_text(json.dumps(state))
    for n, a in (start or {n: "0-15" for n in rates}).items():
        (irq_dir / str(n) / "smp_affinity_list").write_text(a + "\n")
    (tmp_path / "interrupts").write_text(hk._interrupts(rates, 1))
    (tmp_path / "interrupts.after").write_text(hk._interrupts(rates, 3))
    hk._exe(bin_dir / "sleep", hk.SWAP_SLEEP)
    (tmp_path / "sleep.log").write_text("")
    e.update({"FAKE_AQ_STATE": str(tmp_path / "aq.json"), "PROC_INTERRUPTS": str(tmp_path / "interrupts"),
              "IRQ_RATE_SAMPLE_S": "2", "CPU_ONLINE_FILE": str(tmp_path / "online"), "FAKE_SLEEP_LOG": str(tmp_path / "sleep.log"),
              "FAKE_SLEEP_SWAP": "%s:%s" % (tmp_path / "interrupts.after", tmp_path / "interrupts"),
              "STRIH_HOUSEKEEPING_IRQ_ONLY_CPUS": ""})
    e.update(env or {})
    r = hk._render_and_run(tmp_path, sysr, irq_dir, bin_dir, e, render_env=render_env, real_boxes=True)
    aff = dict(zip(sorted(rates), hk._aff(irq_dir, sorted(rates))))
    calls = (tmp_path / "ethtool.log").read_text().splitlines()
    return r, aff, calls, json.loads((tmp_path / "aq.json").read_text())


def test_strih_snv_renders_its_dante_vlan_into_the_oneshot():
    r = hk._run('strih_box_load strih-snv; strih_nic_irq_affinity_script_text', real_boxes=True)
    assert r.returncode == 0, r.stderr
    assert 'DANTE_VLAN="${STRIH_DANTE_RX_VLAN:-70}"' in r.stdout


def test_the_leg_fact_maps_to_the_vlan_or_none():
    # every box declares vlan:70 today; a second-NIC (mac:) or no leg renders none, a bad leg fails
    r = hk._run('for l in vlan:70 vlan:4094 none mac:aa:bb:cc:dd:ee:ff; do '
                'printf "%s=%s\\n" "$l" "$(_strih_nic_irq_dante_vlan_of_leg "$l")"; done')
    assert r.returncode == 0, r.stderr
    assert r.stdout.splitlines() == ["vlan:70=70", "vlan:4094=4094", "none=none",
                                     "mac:aa:bb:cc:dd:ee:ff=none"]
    for bad in ("vlan:0", "vlan:070", "vlan:4095", "vlan:", "eth:1"):
        r = hk._run('_strih_nic_irq_dante_vlan_of_leg "$1"', bad)
        assert r.returncode == 1, (bad, r.stdout, r.stderr)


def test_the_dante_vlan_gets_queue_1_alone_on_the_first_irq_only_cpu(tmp_path):
    r, aff, calls, st = _aq_box(tmp_path)
    assert r.returncode == 0, r.stderr + r.stdout
    assert "-N enp7s0 flow-type ether vlan 70 m 0xf000 action 1 loc 0" in calls, calls
    assert "-X enp7s0 weight 1 0 1 1 1 1 1 1" in calls, calls
    assert st["rules"] == [{"loc": 0, "vlan": 70, "queue": 1}]
    assert 1 not in st["table"]
    # IRQ 135 = queue 1: alone on CPU 1 (the first of the IRQ-only CPUs 1-3)
    assert aff[135] == "1"
    assert all(aff[n] in ("2", "3") for n in aff if n != 135), aff
    assert "Dante VLAN 70: queue 1 (IRQ 135) reserved alone on cpu 1" in r.stdout
    # the rest by load over 2-3 (hand-run: 136 52000 -> 2, 138 32000 -> 3, 139 26000 -> 3, 140 26000 -> 2, ...)
    assert "assigned load: cpu 2 " in r.stdout and "cpu 1 " not in r.stdout.split("assigned load:")[1].splitlines()[0]


def test_a_second_run_changes_nothing_on_the_nic(tmp_path):
    rules = [{"loc": 0, "vlan": 70, "queue": 1}]
    table = [q for q in (0, 2, 3, 4, 5, 6, 7) for _ in range(9)][:64] + [0]
    r, aff, calls, st = _aq_box(tmp_path, rules=rules, table=table[:64])
    assert r.returncode == 0, r.stderr + r.stdout
    assert not [c for c in calls if c.startswith(("-N", "-X"))], calls
    assert "Dante VLAN 70: the filter rule to queue 1 is in place -- unchanged" in r.stdout
    assert "RSS table already keeps queue 1 out -- unchanged" in r.stdout
    assert aff[135] == "1"


def test_a_driver_that_refuses_the_rule_keeps_the_plain_placement(tmp_path):
    r, aff, calls, st = _aq_box(tmp_path, env={"FAKE_AQ_REFUSE_N": "1"})
    assert r.returncode == 0, r.stderr + r.stdout
    assert "the driver refused the VLAN filter rule -- no reserved queue" in r.stdout
    assert not [c for c in calls if c.startswith("-X")], calls
    assert st["rules"] == []
    # the plain greedy over 1-3: the heaviest IRQ 136 lands on CPU 1
    assert aff[136] == "1"
    assert "reserved alone" not in r.stdout


def test_a_refused_rss_table_keeps_the_plain_placement(tmp_path):
    r, aff, calls, st = _aq_box(tmp_path, env={"FAKE_AQ_REFUSE_X": "1"})
    assert r.returncode == 0, r.stderr + r.stdout
    assert "the driver refused the RSS table -- no reserved queue" in r.stdout
    assert aff[136] == "1" and "reserved alone" not in r.stdout


def test_the_skew_check_moves_a_camera_queue_off_the_dante_cpu(tmp_path):
    rules = [{"loc": 0, "vlan": 70, "queue": 1}]
    table = [q for q in (0, 2, 3, 4, 5, 6, 7) for _ in range(10)][:64]
    # the 01:55:29 live map: q1 (IRQ 135) on CPU 2 beside camera queue q4 (IRQ 138), q2 (IRQ 136) on CPU 1
    start = {134: "2", 135: "2", 136: "1", 137: "3", 138: "2", 139: "3", 140: "3", 141: "2", 142: "2"}
    r, aff, calls, st = _aq_box(tmp_path, rules=rules, table=table, start=start, env={"IRQ_SKEW_PCT": "25"})
    assert r.returncode == 0, r.stderr + r.stdout
    assert "re-placing" in r.stdout, r.stdout
    assert aff[135] == "1" and all(aff[n] in ("2", "3") for n in aff if n != 135), aff


def test_the_skew_check_keeps_a_map_that_honours_the_reservation(tmp_path):
    rules = [{"loc": 0, "vlan": 70, "queue": 1}]
    table = [q for q in (0, 2, 3, 4, 5, 6, 7) for _ in range(10)][:64]
    start = {134: "3", 135: "1", 136: "2", 137: "3", 138: "3", 139: "3", 140: "2", 141: "2", 142: "3"}
    r, aff, calls, st = _aq_box(tmp_path, rules=rules, table=table, start=start, env={"IRQ_SKEW_PCT": "25"})
    assert r.returncode == 0, r.stderr + r.stdout
    assert "kept, nothing moved" in r.stdout, r.stdout
    assert aff == start


def test_an_idle_sample_still_reserves_the_dante_cpu(tmp_path):
    idle = {n: 5 for n in RATES}
    r, aff, calls, st = _aq_box(tmp_path, rates=idle)
    assert r.returncode == 0, r.stderr + r.stdout
    assert aff[135] == "1" and all(aff[n] in ("2", "3") for n in aff if n != 135), aff


def test_a_bad_vlan_override_is_fatal(tmp_path):
    r, aff, calls, st = _aq_box(tmp_path, env={"STRIH_DANTE_RX_VLAN": "4095"})
    assert r.returncode == 1 and "STRIH_DANTE_RX_VLAN '4095' is not a VLAN id" in r.stderr, r.stderr
    assert not [c for c in calls if c.startswith(("-N", "-X"))], calls


# --- the outcome file + verify item 16 `(hk-dante-queue)` ------------------------------------------------

def test_the_oneshot_records_the_reservation_for_verify(tmp_path):
    r, aff, calls, st = _aq_box(tmp_path)
    assert r.returncode == 0, r.stderr + r.stdout
    assert (tmp_path / "dante.state").read_text() == "reserved vlan=70 queue=1 irq=135 cpu=1\n"


def test_the_oneshot_records_why_there_is_no_reservation(tmp_path):
    r, aff, calls, st = _aq_box(tmp_path, env={"FAKE_AQ_REFUSE_N": "1"})
    assert r.returncode == 0, r.stderr + r.stdout
    assert (tmp_path / "dante.state").read_text() == "none the driver refused the VLAN filter rule\n"


def _row(tmp_path, state, rules=({"loc": 0, "vlan": 70, "queue": 1},), table=None, aff=None):
    import json
    eth = hk._exe(tmp_path / "ethtool", FAKE_AQ)
    (tmp_path / "aq.json").write_text(json.dumps({"rules": list(rules),
                                                  "table": table or [q for q in (0, 2, 3, 4, 5, 6, 7) for _ in range(10)][:64]}))
    (tmp_path / "ethtool.log").write_text("")
    proc = tmp_path / "proc"
    aff = aff or {134: "2", 135: "1", 136: "3", 137: "2", 138: "3", 139: "2", 140: "3", 141: "2", 142: "3"}
    for n, a in aff.items():
        (proc / "irq" / str(n)).mkdir(parents=True)
        (proc / "irq" / str(n) / "smp_affinity_list").write_text(a + "\n")
    sf = tmp_path / "dante.state"
    if state is not None:
        sf.write_text(state + "\n")
    env = {"ETHTOOL": str(eth), "FAKE_AQ_STATE": str(tmp_path / "aq.json"), "FAKE_ETHTOOL_LOG": str(tmp_path / "ethtool.log"),
           "STRIH_HOUSEKEEPING_PROC": str(proc), "STRIH_NIC_DANTE_STATE": str(sf),
           "STRIH_HOUSEKEEPING_SYS": str(tmp_path / "sys")}
    r = hk._run('strih_housekeeping_dante_queue_row enp7s0 "$1"', " ".join(str(n) for n in sorted(aff)), env=env)
    assert r.returncode == 0, r.stderr
    calls = (tmp_path / "ethtool.log").read_text().splitlines()
    assert not [c for c in calls if c.startswith(("-N", "-X"))], "verify writes nothing: %s" % calls
    return r.stdout.strip()


RESERVED = "reserved vlan=70 queue=1 irq=135 cpu=1"


def test_verify_passes_a_reserved_queue_that_holds_live(tmp_path):
    assert _row(tmp_path, RESERVED).startswith("PASS (hk-dante-queue) enp7s0: VLAN 70 on queue 1 (out of RSS), its IRQ 135 alone on cpu 1")


def test_verify_fails_without_an_outcome_file(tmp_path):
    out = _row(tmp_path, None)
    assert out.startswith("FAIL (hk-dante-queue)") and "did not run this boot" in out, out


def test_verify_notes_a_box_without_a_reservation(tmp_path):
    assert _row(tmp_path, "none the driver refused the VLAN filter rule").startswith(
        "NOTE (hk-dante-queue) enp7s0: no reserved Dante queue: the driver refused the VLAN filter rule")


def test_verify_fails_a_lost_filter_rule(tmp_path):
    out = _row(tmp_path, RESERVED, rules=())
    assert out.startswith("FAIL (hk-dante-queue)") and "no filter rule VLAN 70 -> queue 1" in out, out


def test_verify_fails_an_rss_table_that_spreads_onto_the_dante_queue(tmp_path):
    out = _row(tmp_path, RESERVED, table=[i % 8 for i in range(64)])
    assert out.startswith("FAIL (hk-dante-queue)") and "RSS table still spreads" in out, out


def test_verify_fails_the_dante_irq_off_its_cpu(tmp_path):
    aff = {134: "2", 135: "2", 136: "3", 137: "2", 138: "3", 139: "2", 140: "3", 141: "2", 142: "3"}
    out = _row(tmp_path, RESERVED, aff=aff)
    assert out.startswith("FAIL (hk-dante-queue)") and "IRQ 135 is on cpu '2', not 1" in out, out


def test_verify_fails_a_camera_queue_sharing_the_dante_cpu(tmp_path):
    aff = {134: "2", 135: "1", 136: "1", 137: "2", 138: "3", 139: "2", 140: "3", 141: "2", 142: "3"}
    out = _row(tmp_path, RESERVED, aff=aff)
    assert out.startswith("FAIL (hk-dante-queue)") and "IRQ(s) 136 share the Dante cpu 1" in out, out


def test_verify_fails_a_malformed_outcome_file(tmp_path):
    out = _row(tmp_path, "reserved vlan=70")
    assert out.startswith("FAIL (hk-dante-queue)") and "malformed" in out, out


def test_item_16_calls_the_dante_queue_row():
    text = (hk.SCRIPTS / "lib" / "strih-housekeeping.sh").read_text()
    body = text[text.index("strih_housekeeping_grade_report() {"):]
    assert body.count('strih_housekeeping_dante_queue_row "$nic" "$irqs"') == 1


# --- issue 1425 (22.12.2026): the SEND side. With no XPS map the kernel hashes every sender onto any tx queue, so an
# OBS start could put the program picture on queue 1: its completions then ran on the Dante CPU (strih-snv: softirq
# 16.7 % of CPU 1, the intercom hub lost sound dozens of times an hour; 1.3 % with the map).
def _tx(sysr, masks):
    for q, m in enumerate(masks):
        d = sysr / f"class/net/enp7s0/queues/tx-{q}"
        d.mkdir(parents=True, exist_ok=True)
        (d / "xps_cpus").write_text(m + "\n")


def _masks(sysr):
    return [(sysr / f"class/net/enp7s0/queues/tx-{q}/xps_cpus").read_text().strip() for q in range(8)]


def test_no_sender_is_put_on_the_dante_queue(tmp_path):
    _tx(tmp_path / "sys", ["0000"] * 8)
    r, aff, calls, st = _aq_box(tmp_path)
    assert r.returncode == 0, r.stderr + r.stdout
    assert _masks(tmp_path / "sys") == ["ffff", "0", "ffff", "ffff", "ffff", "ffff", "ffff", "ffff"]
    assert "send queues: every CPU sends on the queues other than 1" in r.stdout


def test_without_a_reservation_the_send_queues_stay_as_they_are(tmp_path):
    _tx(tmp_path / "sys", ["0000"] * 8)
    r, aff, calls, st = _aq_box(tmp_path, env={"FAKE_AQ_REFUSE_N": "1"})
    assert r.returncode == 0, r.stderr + r.stdout
    assert _masks(tmp_path / "sys") == ["0000"] * 8


def test_verify_fails_a_sender_that_may_use_the_dante_queue(tmp_path):
    _tx(tmp_path / "sys", ["0000"] * 8)
    out = _row(tmp_path, RESERVED)
    assert out.startswith("FAIL (hk-dante-queue)") and "tx queue" in out, out


def test_verify_passes_send_queues_that_leave_the_dante_queue_out(tmp_path):
    _tx(tmp_path / "sys", ["ffff", "0000"] + ["ffff"] * 6)
    out = _row(tmp_path, RESERVED)
    assert out.startswith("PASS (hk-dante-queue)") and "no sender on it" in out, out
