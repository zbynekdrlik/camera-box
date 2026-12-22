"""issue 1425 (design 7106973291): strih-snv housekeeping off OBS's CPUs.

The box fact STRIH_HOUSEKEEPING_CPUS (strih-snv 0-3 since ROZHODNUTE 7183885100 + the whole-core decision, the complement of the OBS mask 4-15; the other
boxes `none`), the step-11b IRQ oneshot generalised to every IRQ of the rig NIC + the RSS channel
count, the netdev_budget_usecs drop-in, the rustdesk / display-watch drop-ins, the OBS launcher's own
placement (its shutdown watch = the stat / grep / tail loop) and verify item 16's rows.

Every lib runs under the callers' `set -euo pipefail`; host tools (ethtool, systemctl, taskset, renice)
are fakes on PATH, /sys + /proc + /etc are temp trees through the libs' seams. Values reach bash as
ARGUMENTS, never inside the script text.

The mechanics scenarios below model a TWO-CPU housekeeping box (0-1, OBS mask 2-15: strih-snv's set until
ROZHODNUTE 7183885100, stream-pp's today). They run on SCENARIO_BOXES, a copy of the real fact files with
strih-snv's set at 0-1, so they keep testing that shape after strih-snv moved to 0-3; a test that reads the
REAL fact files passes `real_boxes=True`. strih-snv's own 0-3 set is test_obs_mask_from_housekeeping_1425.py.
"""
import os
import pathlib
import subprocess
import tempfile

REPO = pathlib.Path(__file__).resolve().parents[2]
SCRIPTS = REPO / "scripts"
FACTS = SCRIPTS / "lib" / "strih-box-facts.sh"
PROVISION = SCRIPTS / "lib" / "strih-provision.sh"
ROLE = SCRIPTS / "lib" / "obs-box-role.sh"
HK = SCRIPTS / "lib" / "strih-housekeeping.sh"
SETUP = SCRIPTS / "setup-strih.sh"
VERIFY = SCRIPTS / "verify-strih.sh"
LAUNCHER = SCRIPTS / "strih-obs-start.sh"
BOXES = SCRIPTS / "strih-boxes"
LEAKY = ("STRIH_LX_IP", "STRIH_NIC_IFACE", "STRIH_BOXES_DIR", "OBS_FLEET", "STRIH_HOUSEKEEPING_CPUS",
         "STRIH_HOUSEKEEPING_IRQ_CPUS", "STRIH_HOUSEKEEPING_IRQ_ONLY_CPUS", "OBS_BOX_ONLINE_CPUS", "STRIH_PROGRAM_AUDIO_SYSFS",
         "STRIH_PROGRAM_AUDIO_ISOLATED_CONF",
         "STRIH_HOUSEKEEPING_ROOT", "STRIH_HOUSEKEEPING_SYS", "STRIH_HOUSEKEEPING_PROC", "STRIH_HOUSEKEEPING_CGROUP",
         "ETHTOOL", "STRIH_NIC_DANTE_STATE", "STRIH_DANTE_RX_VLAN")
# issue 1569: the system units pinned to the task CPU by affinity alone (strih-cpu-map 1.12.2026)
# issue 1602: the media-box machine service joins the task-CPU pins (a status read every few seconds
# must not land on the OBS CPUs); on a box where it is not installed yet its drop-in is inert.
PIN_UNITS = ("intercom-hub.service", "nvidia-powerd.service", "systemd-logind.service", "dbus.service",
             "mediabox-status.service")
ME = subprocess.run(["id", "-un"], capture_output=True, text=True, check=True).stdout.strip()
MYGRP = subprocess.run(["id", "-gn"], capture_output=True, text=True, check=True).stdout.strip()


_SCENARIO_DIR = tempfile.TemporaryDirectory(prefix="hk-1425-boxes-")
SCENARIO_BOXES = pathlib.Path(_SCENARIO_DIR.name)
for _f in BOXES.glob("*"):
    if _f.is_file():
        (SCENARIO_BOXES / _f.name).write_bytes(_f.read_bytes())
_snv = (SCENARIO_BOXES / "strih-snv.env").read_text()
assert _snv.count("\nSTRIH_HOUSEKEEPING_CPUS=0-3\n") == 1
(SCENARIO_BOXES / "strih-snv.env").write_text(_snv.replace("\nSTRIH_HOUSEKEEPING_CPUS=0-3\n",
                                                           "\nSTRIH_HOUSEKEEPING_CPUS=0-1\n"))


def _run(body, *args, env=None, path_prefix=None, sources=(FACTS, PROVISION), real_boxes=False):
    harness = ("set -euo pipefail\n" + "".join('. "%s"\n' % s for s in sources) +
               'fail() { echo "FAIL: $*" >&2; return 1; }\n'
               'ok() { echo "PASS $1"; }\nbad() { echo "FAIL $1"; }\nnote() { echo "NOTE $1"; }\n' + body)
    full = {k: v for k, v in os.environ.items() if k not in LEAKY}
    if not real_boxes:
        full["STRIH_BOXES_DIR"] = str(SCENARIO_BOXES)
    if path_prefix:
        full["PATH"] = "%s:%s" % (path_prefix, full["PATH"])
    if env:
        full.update(env)
    return subprocess.run(["bash", "-c", harness, "harness", *args], capture_output=True, text=True,
                          env=full, cwd=str(REPO), timeout=60)


def _exe(path, text):
    path.write_text(text)
    path.chmod(0o755)
    return path


# --- the fact ------------------------------------------------------------------------------------------

def test_every_box_declares_its_housekeeping_cpus():
    # issue 1553 (SNV/PP parity): every box measured = online minus its OBS mask (read 25.11.2026)
    want = {"strih-snv": "0-3", "strih-pp": "0-1,8-9", "stream-pp": "0-1", "stream-snv": "0-1,12-19"}
    for box, v in want.items():
        r = _run('strih_box_load "$1"; strih_lx_housekeeping_cpus', box, real_boxes=True)
        assert r.returncode == 0, r.stderr
        assert r.stdout.strip() == v, box


def _box_with(tmp_path, value):
    d = tmp_path / "boxes"
    d.mkdir(exist_ok=True)
    body = (BOXES / "strih-snv.env").read_text()
    assert body.count("STRIH_HOUSEKEEPING_CPUS=0-3\n") == 1
    (d / "strih-snv.env").write_text(body.replace("STRIH_HOUSEKEEPING_CPUS=0-3\n", "STRIH_HOUSEKEEPING_CPUS=%s\n" % value))
    return {"STRIH_BOXES_DIR": str(d)}


def test_the_loader_takes_a_cpulist_and_refuses_anything_else(tmp_path):
    for good in ("0-1", "0,1", "0-1,8", "3", "none"):
        r = _run('strih_box_load strih-snv && strih_lx_housekeeping_cpus', env=_box_with(tmp_path, good))
        assert r.returncode == 0 and r.stdout.strip() == good, (good, r.stderr)
    for badv in ("1-0", "0-", "0,,1", "a", "0-1-2", "٠-١", "0 1", "-1", "00000-1"):
        r = _run('strih_box_load strih-snv', env=_box_with(tmp_path, badv))
        assert r.returncode != 0, badv
        assert "STRIH_HOUSEKEEPING_CPUS" in r.stderr, (badv, r.stderr)


def test_step_11b_runs_on_a_housekeeping_box_and_skips_a_pcie_box_without_one(tmp_path):
    body = 'strih_box_load "$1"; if WHY="$(obs_box_step_applies 11b)"; then echo RUN; else echo "SKIP $WHY"; fi'
    srcs = (FACTS, ROLE)
    assert _run(body, "strih-snv", sources=srcs).stdout.strip() == "RUN"
    assert _run(body, "strih-pp", sources=srcs).stdout.strip() == "RUN"   # PCIe, housekeeping 0-1,8-9
    # a PCIe box without housekeeping CPUs (no deployed box has that since issue 1553: strih-snv set to none)
    out = _run(body, "strih-snv", sources=srcs, env=_box_with(tmp_path, "none")).stdout.strip()
    assert out.startswith("SKIP the rig NIC is not a USB device") and "STRIH_HOUSEKEEPING_CPUS=none" in out
    assert _run(body, "stream-snv", sources=srcs).stdout.strip() == "RUN"   # a USB rig NIC, no housekeeping


# --- the IRQ oneshot in housekeeping mode ------------------------------------------------------------------

FAKE_ETHTOOL = r'''#!/usr/bin/env python3
import os, sys
state = os.environ["FAKE_ETHTOOL_STATE"]
log = os.environ["FAKE_ETHTOOL_LOG"]
with open(log, "a") as f:
    f.write(" ".join(sys.argv[1:]) + "\n")
cur = int(open(state).read().strip())
if sys.argv[1] == "-l":
    print("Channel parameters for %s:\nPre-set maximums:\nRX:\t\tn/a\nTX:\t\tn/a\nOther:\t\t1\nCombined:\t8\n"
          "Current hardware settings:\nRX:\t\tn/a\nTX:\t\tn/a\nOther:\t\t1\nCombined:\t%d" % (sys.argv[2], cur))
elif sys.argv[1] == "-S":
    stats = os.environ.get("FAKE_ETHTOOL_STATS")
    if not stats:
        sys.exit(1)
    print("NIC statistics:")
    print(open(stats).read(), end="")
elif sys.argv[1] == "-L":
    if os.environ.get("FAKE_ETHTOOL_FAIL"):
        sys.exit(1)
    n = int(sys.argv[4])
    open(state, "w").write("%d\n" % n)
    # the driver re-requests its vectors: one per queue + the link vector, renumbered from 150
    msi = os.environ["FAKE_MSI_DIR"]
    for e in os.listdir(msi):
        os.remove(os.path.join(msi, e))
    irq_dir = os.environ["FAKE_IRQ_DIR"]
    for i in range(n + 1):
        open(os.path.join(msi, str(150 + i)), "w").write("msix\n")
        os.makedirs(os.path.join(irq_dir, str(150 + i)), exist_ok=True)
        open(os.path.join(irq_dir, str(150 + i), "smp_affinity_list"), "w").write("0-15\n")
'''


def _pcie_box(tmp_path, combined=8, irqs=range(134, 143)):
    sysr = tmp_path / "sys"
    dev = sysr / "devices" / "pci0000:00" / "0000:07:00.0"
    (dev / "msi_irqs").mkdir(parents=True)
    drv = sysr / "bus" / "pci" / "drivers" / "atlantic"
    drv.mkdir(parents=True)
    (dev / "driver").symlink_to(drv)
    net = sysr / "class" / "net" / "enp7s0"
    net.mkdir(parents=True, exist_ok=True)
    (net / "device").symlink_to(dev)
    irq_dir = tmp_path / "irq"
    for n in irqs:
        (dev / "msi_irqs" / str(n)).write_text("msix\n")
        (irq_dir / str(n)).mkdir(parents=True)
        (irq_dir / str(n) / "smp_affinity_list").write_text("0-15\n")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    _exe(bin_dir / "ethtool", FAKE_ETHTOOL)
    (tmp_path / "state").write_text("%d\n" % combined)
    env = {"FAKE_ETHTOOL_STATE": str(tmp_path / "state"), "FAKE_ETHTOOL_LOG": str(tmp_path / "ethtool.log"),
           "FAKE_MSI_DIR": str(dev / "msi_irqs"), "FAKE_IRQ_DIR": str(irq_dir)}
    (tmp_path / "ethtool.log").write_text("")
    return sysr, irq_dir, bin_dir, env


def _render_and_run(tmp_path, sysr, irq_dir, bin_dir, env, render_env=None, real_boxes=False):
    # The placement mechanics tests (greedy, idle keep, RSS, read-back) run over the WHOLE IRQ set:
    # STRIH_HOUSEKEEPING_IRQ_ONLY_CPUS defaults to `none` here (place over every IRQ CPU, the one-CPU-set
    # rule). Which CPUs the placement uses on a real box (the IRQ-only CPUs, never the task CPU while any
    # exist, finding 26.11.2026) is test_strih_nic_irq_task_cpu_1425.py; an EMPTY value there = the
    # rendered default.
    script = tmp_path / "affinity.sh"
    r = _run('strih_box_load strih-snv; strih_nic_irq_affinity_script_text > "$1"', str(script), env=render_env,
             real_boxes=real_boxes)
    assert r.returncode == 0, r.stderr
    full = {k: v for k, v in os.environ.items() if k not in LEAKY}
    full["STRIH_HOUSEKEEPING_IRQ_ONLY_CPUS"] = "none"
    # issue 1569: the oneshot's Dante-queue outcome file goes to the test dir, never /run
    full["STRIH_NIC_DANTE_STATE"] = str(tmp_path / "dante.state")
    full.update(env)
    full.update({"SYS_ROOT": str(sysr), "IRQ_DIR": str(irq_dir), "PATH": "%s:%s" % (bin_dir, full["PATH"]),
                 "CARRIER_WAIT_S": env.get("CARRIER_WAIT_S", "0"),
                 "IRQ_RATE_SAMPLE_S": env.get("IRQ_RATE_SAMPLE_S", "0"),
                 "PROC_INTERRUPTS": env.get("PROC_INTERRUPTS", str(tmp_path / "no-interrupts"))})
    return subprocess.run(["bash", str(script)], capture_output=True, text=True, env=full, timeout=60)


def _aff(irq_dir, irqs):
    return [(irq_dir / str(n) / "smp_affinity_list").read_text().strip() for n in irqs]


def test_the_oneshot_cuts_rss_to_the_irq_cpu_count_and_spreads_the_rig_nic_irqs_over_both_cpus(tmp_path):
    # design 7119179275: EVERY housekeeping CPU (strih-snv 0-1) carries rig NIC IRQs, one CPU per IRQ; with
    # no measured traffic (no /proc/interrupts here) they go round-robin in IRQ order
    sysr, irq_dir, bin_dir, env = _pcie_box(tmp_path)
    r = _render_and_run(tmp_path, sysr, irq_dir, bin_dir, env)
    assert r.returncode == 0, r.stderr + r.stdout
    calls = (tmp_path / "ethtool.log").read_text().splitlines()
    assert "-L enp7s0 combined 2" in calls
    assert "RSS queues 8 -> 2" in r.stdout
    assert "carrier_changes ? -> ?" in r.stdout   # no carrier_changes file in the fixture: named, never fatal
    # the IRQs are read AFTER the channel change: the re-requested vectors 150-152
    assert _aff(irq_dir, (150, 151, 152)) == ["0", "1", "0"]
    assert "no IRQ traffic measured (rates all 0) -- round-robin in IRQ order over cpus 0 1" in r.stdout
    assert "IRQ 151 (msi enp7s0, iface enp7s0): 0/s -> cpu 1 (was 0-15)" in r.stdout
    assert "done: rig NIC IRQ(s) [150 151 152] placed: 150->0 151->1 152->0" in r.stdout


def test_a_second_run_changes_no_channel_and_still_places(tmp_path):
    sysr, irq_dir, bin_dir, env = _pcie_box(tmp_path, combined=2, irqs=(134, 135, 136))
    r = _render_and_run(tmp_path, sysr, irq_dir, bin_dir, env)
    assert r.returncode == 0, r.stderr
    calls = (tmp_path / "ethtool.log").read_text().splitlines()
    # never a -L (a ring re-init) when the count is right; read-only calls (-l, the -S stats of the
    # per-queue weight, design 7228337095) are fine
    assert calls[0] == "-l enp7s0", calls
    assert not [c for c in calls if c.startswith("-L")], calls
    assert "RSS queues already 2 (combined) -- unchanged" in r.stdout
    assert _aff(irq_dir, (134, 135, 136)) == ["0", "1", "0"]


def test_a_failed_channel_change_fails_the_unit_and_pins_nothing(tmp_path):
    sysr, irq_dir, bin_dir, env = _pcie_box(tmp_path)
    env["FAKE_ETHTOOL_FAIL"] = "1"
    r = _render_and_run(tmp_path, sysr, irq_dir, bin_dir, env)
    assert r.returncode == 1
    assert "FATAL: ethtool -L enp7s0 combined 2 failed (was 8)" in r.stderr
    assert (irq_dir / "134" / "smp_affinity_list").read_text().strip() == "0-15"


def test_a_driver_without_channel_control_keeps_its_queues_and_still_pins(tmp_path):
    # strih-snv 23.11.2026: atlantic answers `ethtool -l` with "netlink error: Operation not supported"
    sysr, irq_dir, bin_dir, env = _pcie_box(tmp_path, irqs=(134, 135, 136))
    _exe(bin_dir / "ethtool", "#!/bin/sh\necho \"$*\" >> \"$FAKE_ETHTOOL_LOG\"\n"
         "echo 'netlink error: Operation not supported' >&2\nexit 1\n")
    r = _render_and_run(tmp_path, sysr, irq_dir, bin_dir, env)
    assert r.returncode == 0, r.stderr + r.stdout
    assert "enp7s0: RSS channel count not readable (the driver offers no channel control) -- left alone" in r.stdout
    assert "-L" not in (tmp_path / "ethtool.log").read_text()
    assert _aff(irq_dir, (134, 135, 136)) == ["0", "1", "0"]


def test_an_msi_vector_with_no_proc_irq_entry_is_skipped(tmp_path):
    # strih-snv 23.11.2026: msi_irqs lists 143, /proc/irq/143 does not exist (a vector the driver never requested)
    sysr, irq_dir, bin_dir, env = _pcie_box(tmp_path, combined=2, irqs=(134, 135))
    (sysr / "devices" / "pci0000:00" / "0000:07:00.0" / "msi_irqs" / "143").write_text("msix\n")
    r = _render_and_run(tmp_path, sysr, irq_dir, bin_dir, env)
    assert r.returncode == 0, r.stderr + r.stdout
    assert "IRQ 143 of enp7s0 has no /proc/irq entry (not requested) -- skipped" in r.stdout
    assert "done: rig NIC IRQ(s) [134 135] placed: 134->0 135->1" in r.stdout


def test_an_irq_the_kernel_refuses_is_named_and_fails_after_trying_every_one(tmp_path):
    sysr, irq_dir, bin_dir, env = _pcie_box(tmp_path, combined=2, irqs=(134, 135, 136))
    (irq_dir / "135" / "smp_affinity_list").chmod(0o444)
    try:
        r = _render_and_run(tmp_path, sysr, irq_dir, bin_dir, env)
    finally:
        (irq_dir / "135" / "smp_affinity_list").chmod(0o644)
    assert r.returncode == 1
    assert "IRQ(s) [135] of enp7s0 could not be placed on the housekeeping CPUs 0-1 (above)" in r.stderr
    assert _aff(irq_dir, (134, 136)) == ["0", "0"]


def test_an_irq_already_on_its_cpu_is_never_written(tmp_path):
    # design 7119179275: every move costs a short loss burst, so an IRQ whose affinity already is its target
    # is left alone (the read-only file would fail a write)
    sysr, irq_dir, bin_dir, env = _pcie_box(tmp_path, combined=2, irqs=(134, 135))
    (irq_dir / "134" / "smp_affinity_list").write_text("0\n")
    (irq_dir / "134" / "smp_affinity_list").chmod(0o444)
    try:
        r = _render_and_run(tmp_path, sysr, irq_dir, bin_dir, env)
    finally:
        (irq_dir / "134" / "smp_affinity_list").chmod(0o644)
    assert r.returncode == 0, r.stderr + r.stdout
    assert "IRQ 134 (msi enp7s0, iface enp7s0): 0/s -> cpu 0 (already there, unchanged)" in r.stdout
    assert _aff(irq_dir, (134, 135)) == ["0", "1"]


# the 24.11.2026 strih-snv read (design 7119179275): per-IRQ rates with all 9 IRQs on CPU 1
LIVE_RATES = {136: 17000, 140: 9500, 137: 7200, 138: 4000, 134: 3900, 135: 300, 139: 200, 141: 100, 142: 50}


def _interrupts(rates, scale):
    lines = ["            CPU0       CPU1"]
    for n in sorted(rates):
        lines.append("%4d:  %10d  %10d  IR-PCI-MSI-0000:07:00.0  %d-edge  enp7s0-pci-%d" %
                     (n, 11, rates[n] * scale, n, n))
    lines.append(" NMI:          0          0   Non-maskable interrupts")
    return "\n".join(lines) + "\n"


SWAP_SLEEP = r'''#!/usr/bin/env python3
import os, shutil, sys
with open(os.environ["FAKE_SLEEP_LOG"], "a") as f:
    f.write(" ".join(sys.argv[1:]) + "\n")
for pair in os.environ.get("FAKE_SLEEP_SWAP", "").split():
    src, dst = pair.split(":")
    shutil.copyfile(src, dst)
'''


def _sampled(tmp_path, rates, sample_s="2", irqs=None):
    irqs = sorted(rates) if irqs is None else irqs
    sysr, irq_dir, bin_dir, env = _pcie_box(tmp_path, combined=2, irqs=irqs)
    (tmp_path / "interrupts").write_text(_interrupts(rates, 1))
    (tmp_path / "interrupts.after").write_text(_interrupts(rates, 1 + int(sample_s)))
    _exe(bin_dir / "sleep", SWAP_SLEEP)
    (tmp_path / "sleep.log").write_text("")
    env.update({"PROC_INTERRUPTS": str(tmp_path / "interrupts"), "IRQ_RATE_SAMPLE_S": sample_s,
                "FAKE_SLEEP_LOG": str(tmp_path / "sleep.log"),
                "FAKE_SLEEP_SWAP": "%s:%s" % (tmp_path / "interrupts.after", tmp_path / "interrupts")})
    r = _render_and_run(tmp_path, sysr, irq_dir, bin_dir, env)
    return r, irq_dir


def test_the_irqs_are_balanced_greedily_by_the_measured_rate(tmp_path):
    # heaviest first to the least-loaded CPU, ties to the lower CPU (142 meets 21100 on both)
    r, irq_dir = _sampled(tmp_path, LIVE_RATES)
    assert r.returncode == 0, r.stderr + r.stdout
    assert (tmp_path / "sleep.log").read_text().splitlines() == ["2"]
    want = {136: "0", 140: "1", 137: "1", 138: "1", 134: "0", 135: "1", 139: "0", 141: "1", 142: "0"}
    assert dict(zip(sorted(want), _aff(irq_dir, sorted(want)))) == want
    assert "IRQ 136 (msi enp7s0, iface enp7s0): 17000/s -> cpu 0 (was 0-15)" in r.stdout
    assert "IRQ 140 (msi enp7s0, iface enp7s0): 9500/s -> cpu 1 (was 0-15)" in r.stdout
    assert "rig NIC IRQ rates measured over 2 s, assigned load: cpu 0 21150/s, cpu 1 21100/s" in r.stdout


def test_equal_rates_go_to_the_lower_cpu_first_in_irq_order(tmp_path):
    r, irq_dir = _sampled(tmp_path, {134: 100, 135: 100, 136: 100, 137: 100})
    assert r.returncode == 0, r.stderr + r.stdout
    assert _aff(irq_dir, (134, 135, 136, 137)) == ["0", "1", "0", "1"]


def test_an_irq_missing_from_proc_interrupts_counts_as_no_traffic(tmp_path):
    r, irq_dir = _sampled(tmp_path, {134: 500}, irqs=(134, 135))
    assert r.returncode == 0, r.stderr + r.stdout
    assert "IRQ 135: no /proc/interrupts row -- rate 0" in r.stdout
    assert _aff(irq_dir, (134, 135)) == ["0", "1"]


# --- the idle sample (finding 26.11.2026) ---------------------------------------------------------------
# A genlock deploy stops OBS; a placement run in that window sampled tiny, wrong-ordered rates and put 7 of
# 9 heavy queues on CPU 0 (time_squeeze ~117/s, InDroppedDma 4501 -> 32451). Under IRQ_LOAD_MIN_PER_S an IRQ
# already on ONE housekeeping CPU keeps it; only an IRQ outside the set is placed.

# the 05:24 loaded placement (60266/s vs 60261/s) and an OBS-down sample whose greedy would undo it
BALANCED = {134: "1", 135: "0", 136: "1", 137: "0", 138: "1", 139: "0", 140: "1", 141: "1", 142: "0"}
IDLE_RATES = {134: 40, 135: 900, 136: 30, 137: 700, 138: 20, 139: 600, 140: 10, 141: 500, 142: 5}


def _sampled_from(tmp_path, rates, start, extra_env=None, lock=True):
    sysr, irq_dir, bin_dir, env = _pcie_box(tmp_path, combined=2, irqs=sorted(start))
    for n, a in start.items():
        (irq_dir / str(n) / "smp_affinity_list").write_text(a + "\n")
    (tmp_path / "interrupts").write_text(_interrupts(rates, 1))
    (tmp_path / "interrupts.after").write_text(_interrupts(rates, 3))
    _exe(bin_dir / "sleep", SWAP_SLEEP)
    (tmp_path / "sleep.log").write_text("")
    env.update({"PROC_INTERRUPTS": str(tmp_path / "interrupts"), "IRQ_RATE_SAMPLE_S": "2",
                "FAKE_SLEEP_LOG": str(tmp_path / "sleep.log"),
                "FAKE_SLEEP_SWAP": "%s:%s" % (tmp_path / "interrupts.after", tmp_path / "interrupts")})
    env.update(extra_env or {})
    # a kept IRQ is never written: its read-only file would fail a write
    kept = [n for n, a in start.items() if lock and a in ("0", "1")]
    for n in kept:
        (irq_dir / str(n) / "smp_affinity_list").chmod(0o444)
    try:
        r = _render_and_run(tmp_path, sysr, irq_dir, bin_dir, env)
    finally:
        for n in kept:
            (irq_dir / str(n) / "smp_affinity_list").chmod(0o644)
    return r, irq_dir


def test_an_idle_sample_keeps_every_irq_already_on_one_housekeeping_cpu(tmp_path):
    r, irq_dir = _sampled_from(tmp_path, IDLE_RATES, BALANCED)
    assert r.returncode == 0, r.stderr + r.stdout
    assert dict(zip(sorted(BALANCED), _aff(irq_dir, sorted(BALANCED)))) == BALANCED
    assert ("rig NIC IRQ traffic 2805/s measured over 2 s is under IRQ_LOAD_MIN_PER_S 20000/s (no real load: "
            "OBS down or boot) -- an IRQ already on one of cpus 0 1 keeps it, the rest round-robin") in r.stdout
    assert "IRQ 135 (msi enp7s0, iface enp7s0): 900/s -> cpu 0 (already there, unchanged)" in r.stdout
    assert "IRQ 135: on housekeeping cpu 0 -- kept (no load to balance by)" in r.stdout
    assert "rig NIC IRQ rates measured over" not in r.stdout


def test_an_idle_sample_places_only_an_irq_outside_the_set_on_the_cpu_with_fewest_irqs(tmp_path):
    start = {134: "1", 135: "1", 136: "0-15", 137: "2"}
    r, irq_dir = _sampled_from(tmp_path, {134: 10, 135: 10, 136: 10, 137: 10}, start)
    assert r.returncode == 0, r.stderr + r.stdout
    # 136: cpu 0 holds 0 IRQs, cpu 1 holds 2 -> 0; 137 (on an OBS CPU): 1 vs 2 -> 0
    assert _aff(irq_dir, (134, 135, 136, 137)) == ["1", "1", "0", "0"]
    assert "IRQ 136 (msi enp7s0, iface enp7s0): 10/s -> cpu 0 (was 0-15)" in r.stdout
    assert "IRQ 137 (msi enp7s0, iface enp7s0): 10/s -> cpu 0 (was 2)" in r.stdout


def test_a_loaded_sample_still_re_places_by_rate_over_the_current_placement(tmp_path):
    start = {n: "1" for n in LIVE_RATES}
    r, irq_dir = _sampled_from(tmp_path, LIVE_RATES, start, lock=False)
    assert r.returncode == 0, r.stderr + r.stdout
    want = {136: "0", 140: "1", 137: "1", 138: "1", 134: "0", 135: "1", 139: "0", 141: "1", 142: "0"}
    assert dict(zip(sorted(want), _aff(irq_dir, sorted(want)))) == want
    assert "rig NIC IRQ rates measured over 2 s, assigned load: cpu 0 21150/s, cpu 1 21100/s" in r.stdout


def test_the_load_floor_is_inclusive_and_env_overridable(tmp_path):
    start = {134: "1", 135: "1"}
    (tmp_path / "at").mkdir()
    (tmp_path / "under").mkdir()
    r, irq_dir = _sampled_from(tmp_path / "at", {134: 60, 135: 40}, start, {"IRQ_LOAD_MIN_PER_S": "100"},
                               lock=False)
    assert r.returncode == 0, r.stderr + r.stdout
    assert _aff(irq_dir, (134, 135)) == ["0", "1"]   # total 100 = the floor: placed by rate
    r, irq_dir = _sampled_from(tmp_path / "under", {134: 60, 135: 39}, start, {"IRQ_LOAD_MIN_PER_S": "100"})
    assert r.returncode == 0, r.stderr + r.stdout
    assert _aff(irq_dir, (134, 135)) == ["1", "1"]   # 99: kept


def test_a_garbage_load_floor_is_refused(tmp_path):
    sysr, irq_dir, bin_dir, env = _pcie_box(tmp_path, combined=2, irqs=(134,))
    env["IRQ_LOAD_MIN_PER_S"] = "20k"
    r = _render_and_run(tmp_path, sysr, irq_dir, bin_dir, env)
    assert r.returncode == 1
    assert "FATAL: IRQ_LOAD_MIN_PER_S '20k' is not a whole number of interrupts per second" in r.stderr


def test_the_rendered_oneshot_carries_the_20000_per_s_load_floor():
    r = _run('strih_box_load strih-snv; strih_nic_irq_affinity_script_text')
    assert r.returncode == 0, r.stderr
    assert 'IRQ_LOAD_MIN_PER_S="${IRQ_LOAD_MIN_PER_S:-20000}"' in r.stdout


def test_a_garbage_sample_time_is_refused(tmp_path):
    sysr, irq_dir, bin_dir, env = _pcie_box(tmp_path, combined=2, irqs=(134,))
    env["IRQ_RATE_SAMPLE_S"] = "2s"
    r = _render_and_run(tmp_path, sysr, irq_dir, bin_dir, env)
    assert r.returncode == 1
    assert "FATAL: IRQ_RATE_SAMPLE_S '2s' is not a whole number of seconds" in r.stderr


# --- setup: the housekeeping install ---------------------------------------------------------------------

FAKE_SYSTEMCTL = r'''#!/usr/bin/env python3
import os, sys
args = [a for a in sys.argv[1:] if a != "--user"]
with open(os.environ["FAKE_SYSTEMCTL_LOG"], "a") as f:
    f.write(" ".join(sys.argv[1:]) + "\n")
if args[:1] and args[0] in os.environ.get("FAKE_SYSTEMCTL_FAIL", "").split():
    sys.exit(1)
# enable / disable / is-enabled keep their state in a file, as systemd keeps its wants symlinks; `--now`
# starts / stops the unit too (a second file)
enabled_file = os.environ.get("FAKE_SYSTEMCTL_ENABLED", "")
enabled = set(open(enabled_file).read().split()) if enabled_file and os.path.exists(enabled_file) else set()
active_file = enabled_file + ".active" if enabled_file else ""
started = set(open(active_file).read().split()) if active_file and os.path.exists(active_file) else set()
if args[:1] == ["is-active"]:
    unit = args[-1]
    sys.exit(0 if unit in os.environ.get("FAKE_ACTIVE", "").split() or unit in started else 3)
if args[:1] in (["enable"], ["disable"]):
    unit = args[-1]
    enabled = enabled | {unit} if args[0] == "enable" else enabled - {unit}
    open(enabled_file, "w").write("\n".join(sorted(enabled)) + "\n")
    if "--now" in args:
        started = started | {unit} if args[0] == "enable" else started - {unit}
        open(active_file, "w").write("\n".join(sorted(started)) + "\n")
    sys.exit(0)
if args[:1] == ["is-enabled"]:
    sys.exit(0 if args[-1] in enabled else 1)
# the re-balance pair answers only for its own unit names (a wrong name reads nothing, like an unknown unit)
if args[:1] == ["show"] and args[-1] == "strih-obs.service" and "ActiveEnterTimestampMonotonic" in args:
    print(os.environ.get("FAKE_OBS_SHOW", "ActiveState=inactive\nActiveEnterTimestampMonotonic=0"))
    sys.exit(0)
if args[:1] == ["show"] and args[-1] == "strih-nic-irq-rebalance-obs.timer":
    print(os.environ.get("FAKE_OBS_TIMER_SHOW", "ActiveState=inactive\nSubState=dead\nActiveEnterTimestampMonotonic=0"))
    sys.exit(0)
if args[:1] == ["show"] and "ExecMainStartTimestampMonotonic" in args:
    if args[-1] == "strih-nic-irq-rebalance.service":
        print(os.environ.get("FAKE_REBALANCE_SHOW", "ExecMainStartTimestampMonotonic=0\nResult=success\nExecMainStatus=0"))
    if args[-1] == "strih-nic-irq-rebalance-check.service":
        print(os.environ.get("FAKE_CHECK_SHOW", "ExecMainStartTimestampMonotonic=0\nResult=success\nExecMainStatus=0"))
    sys.exit(0)
if args[:1] == ["show"] and "SubState" in args:
    if args[-1] == "strih-nic-irq-rebalance.timer":
        print(os.environ.get("FAKE_REBALANCE_TIMER_SHOW", "ActiveState=active\nSubState=waiting"))
    sys.exit(0)
if args[:3] == ["show", "-p", "AllowedCPUs"]:
    print(os.environ.get("FAKE_ALLOWED_CPUS", "0"))
elif args[:3] == ["show", "-p", "ControlGroup"]:
    # issue 1569: a running unit's cgroup (empty = not running, as systemd reads an inactive unit)
    print(os.environ.get("FAKE_CG_" + args[-1].replace("-", "_").replace(".", "_"), ""))
elif args[:1] == ["show"]:
    unit = args[-1]
    print(os.environ.get("FAKE_PID_" + unit.replace("-", "_").replace(".", "_"), "0"))
sys.exit(0)
'''


def _install_env(tmp_path):
    root = tmp_path / "root"
    (root / "proc" / "sys" / "net" / "core").mkdir(parents=True)
    (root / "proc" / "sys" / "net" / "core" / "netdev_budget_usecs").write_text("2000\n")
    home = tmp_path / "home"
    home.mkdir()
    bin_dir = tmp_path / "sbin"
    bin_dir.mkdir()
    _exe(bin_dir / "systemctl", FAKE_SYSTEMCTL)
    _exe(bin_dir / "udevadm", '#!/bin/sh\necho "udevadm $*" >> "$FAKE_SYSTEMCTL_LOG"\n')
    # the OBS-start re-place trigger: visudo checks the sudoers line, sudo -n -l grades it (no log line in
    # the systemctl log, so the existing call lists stay exact)
    _exe(bin_dir / "visudo", '#!/bin/sh\necho "visudo $*" >> "$FAKE_SUDO_LOG"\nexit "${FAKE_VISUDO_RC:-0}"\n')
    _exe(bin_dir / "sudo", '#!/bin/sh\necho "sudo $*" >> "$FAKE_SUDO_LOG"\nexit "${FAKE_SUDO_RC:-0}"\n')
    (tmp_path / "systemctl.log").write_text("")
    (tmp_path / "sudo.log").write_text("")
    env = {"STRIH_HOUSEKEEPING_ROOT": str(root), "STRIH_HOUSEKEEPING_OWNER": "%s:%s" % (ME, MYGRP),
           "STRIH_SESSION_APPS_EUID": "1000", "FAKE_SYSTEMCTL_LOG": str(tmp_path / "systemctl.log"),
           "FAKE_SYSTEMCTL_ENABLED": str(tmp_path / "systemctl.enabled"),
           "FAKE_SUDO_LOG": str(tmp_path / "sudo.log"),
           "FAKE_ACTIVE": "rustdesk.service strih-display-watch.service"}
    return root, home, bin_dir, env


def test_setup_writes_the_sysctl_the_two_dropins_the_launcher_file_and_restarts_the_running_units(tmp_path):
    root, home, bin_dir, env = _install_env(tmp_path)
    r = _run('strih_box_load strih-snv; strih_housekeeping_install "$1" "$2"', ME, str(home), env=env, path_prefix=bin_dir)
    assert r.returncode == 0, r.stderr + r.stdout
    # design 7119179275: the launcher's file + the drop-ins carry the TASK CPU (the first, 0)
    assert (root / "etc" / "strih-housekeeping-cpus.conf").read_text() == "0\n"
    # strih-snv 23.11.2026: kernel 7.0 at HZ 1000 refuses netdev_budget_usecs below 2000 (EINVAL), so the
    # step writes no budget drop-in and never touches the running value
    assert not (root / "etc" / "sysctl.d" / "60-strih-housekeeping.conf").exists()
    assert (root / "proc" / "sys" / "net" / "core" / "netdev_budget_usecs").read_text().strip() == "2000"
    for d in (root / "etc" / "systemd" / "system" / "rustdesk.service.d",
              home / ".config" / "systemd" / "user" / "strih-display-watch.service.d"):
        t = (d / "50-camera-box-housekeeping.conf").read_text()
        assert t.splitlines()[1:] == ["[Service]", "CPUAffinity=0", "Nice=10"]
    # intercom's issue 92 (16.12.2026): the hub takes its own fact, every other pinned unit the task CPU
    for u in PIN_UNITS:
        t = (root / "etc" / "systemd" / "system" / (u + ".d") / "50-camera-box-housekeeping.conf").read_text()
        want = "CPUAffinity=0-1" if u == "intercom-hub.service" else "CPUAffinity=0"
        assert t.splitlines()[1:] == ["[Service]", want], u
    rule = (root / "etc" / "udev" / "rules.d" / "71-strih-housekeeping-rss.rules").read_text().splitlines()
    assert rule[1] == ('ACTION=="add", SUBSYSTEM=="net", DRIVERS=="atlantic", TEST=="device/msi_irqs", '
                       'RUN+="/usr/sbin/ethtool -L $name combined 2"')
    hook = root / "etc" / "NetworkManager" / "dispatcher.d" / "60-strih-housekeeping-irq"
    assert hook.read_text().startswith("#!/bin/sh\n# camera-box issue 1425") and os.access(hook, os.X_OK)
    calls = (tmp_path / "systemctl.log").read_text().splitlines()
    # design 7119686502: the delayed re-balance units, reloaded and the timer enabled, never started
    assert calls == ["udevadm control --reload-rules",
                     "daemon-reload", "is-enabled -q strih-nic-irq-rebalance.timer",
                     "enable strih-nic-irq-rebalance.timer",
                     # design 7235012847: the skew check timer runs from now on (enabled AND started)
                     "is-enabled -q strih-nic-irq-rebalance-check.timer",
                     "enable --now strih-nic-irq-rebalance-check.timer",
                     "daemon-reload", "is-active -q rustdesk.service", "restart rustdesk.service",
                     "--user daemon-reload", "--user is-active -q strih-display-watch.service",
                     "--user restart strih-display-watch.service",
                     # issue 1637: a oneshot between its passes: the drop-in applies at the next one
                     "--user daemon-reload", "--user is-active -q strih-satellite-watch.service",
                     # issue 1425: the two IRQ placement oneshots: the same, never started here
                     "daemon-reload", "is-active -q strih-nic-irq-rebalance-check.service",
                     "daemon-reload", "is-active -q strih-nic-irq-rebalance.service",
                     # issue 1569: the four pin drop-ins, ONE reload, each unit's cgroup read (none runs
                     # here), never a restart
                     "daemon-reload"] + ["show -p ControlGroup --value " + u for u in PIN_UNITS], calls


def test_a_second_setup_run_touches_no_unit(tmp_path):
    root, home, bin_dir, env = _install_env(tmp_path)
    body = 'strih_box_load strih-snv; strih_housekeeping_install "$1" "$2"'
    assert _run(body, ME, str(home), env=env, path_prefix=bin_dir).returncode == 0
    (tmp_path / "systemctl.log").write_text("")
    r = _run(body, ME, str(home), env=env, path_prefix=bin_dir)
    assert r.returncode == 0, r.stderr
    # only the read-only state queries of the two timers (already enabled / running: nothing done)
    assert (tmp_path / "systemctl.log").read_text() == ("is-enabled -q strih-nic-irq-rebalance.timer\n"
                                                        "is-enabled -q strih-nic-irq-rebalance-check.timer\n"
                                                        "is-active -q strih-nic-irq-rebalance-check.timer\n")
    assert "written" not in r.stdout


def test_a_unit_not_running_or_not_installed_yet_is_never_started(tmp_path):
    root, home, bin_dir, env = _install_env(tmp_path)
    env["FAKE_ACTIVE"] = ""
    r = _run('strih_box_load strih-snv; strih_housekeeping_install "$1" "$2"', ME, str(home), env=env, path_prefix=bin_dir)
    assert r.returncode == 0, r.stderr
    calls = (tmp_path / "systemctl.log").read_text().splitlines()
    assert not [c for c in calls if "restart" in c or c.startswith("start")], calls
    assert "rustdesk.service is not running" in r.stdout


def test_a_box_with_none_removes_ours_and_keeps_a_foreign_file(tmp_path):
    root, home, bin_dir, env = _install_env(tmp_path)
    assert _run('strih_box_load strih-snv; strih_housekeeping_install "$1" "$2"', ME, str(home), env=env,
                path_prefix=bin_dir).returncode == 0
    foreign = root / "etc" / "sysctl.d" / "60-strih-housekeeping.conf"
    foreign.parent.mkdir(parents=True, exist_ok=True)   # setup no longer creates sysctl.d (no budget drop-in)
    foreign.write_text("net.core.netdev_budget_usecs = 800\n")
    env.update(_box_with(tmp_path, "none"))
    (tmp_path / "systemctl.log").write_text("")
    r = _run('strih_box_load strih-snv; strih_housekeeping_install "$1" "$2"', ME, str(home), env=env, path_prefix=bin_dir)
    assert r.returncode == 0, r.stderr
    assert not (root / "etc" / "strih-housekeeping-cpus.conf").exists()
    assert not (root / "etc" / "systemd" / "system" / "rustdesk.service.d" / "50-camera-box-housekeeping.conf").exists()
    assert not (home / ".config" / "systemd" / "user" / "strih-display-watch.service.d" / "50-camera-box-housekeeping.conf").exists()
    assert foreign.exists() and "not ours" in r.stderr
    assert not (root / "etc" / "udev" / "rules.d" / "71-strih-housekeeping-rss.rules").exists()
    assert not (root / "etc" / "NetworkManager" / "dispatcher.d" / "60-strih-housekeeping-irq").exists()
    assert not (root / "etc" / "systemd" / "system" / "strih-nic-irq-rebalance.timer").exists()
    assert not (root / "etc" / "systemd" / "system" / "strih-nic-irq-rebalance.service").exists()
    calls = (tmp_path / "systemctl.log").read_text().splitlines()
    assert not (root / "etc" / "systemd" / "system" / "strih-nic-irq-rebalance-obs.timer").exists()
    assert not (root / "etc" / "sudoers.d" / "strih-nic-irq-rebalance-obs").exists()
    assert not (root / "etc" / "systemd" / "system" / "strih-nic-irq-rebalance-check.timer").exists()
    assert not (root / "etc" / "systemd" / "system" / "strih-nic-irq-rebalance-check.service").exists()
    assert calls == ["disable --now strih-nic-irq-rebalance-check.timer",
                     "stop strih-nic-irq-rebalance-obs.timer", "disable --now strih-nic-irq-rebalance.timer", "daemon-reload",
                     "reset-failed strih-nic-irq-rebalance.service",
                     "daemon-reload", "--user daemon-reload", "--user daemon-reload",
                     "daemon-reload", "daemon-reload",   # the two IRQ placement oneshots' drop-ins
                     # issue 1569: the four pin drop-ins go with ONE reload
                     "daemon-reload"], calls
    for u in PIN_UNITS:
        assert not (root / "etc" / "systemd" / "system" / (u + ".d") / "50-camera-box-housekeeping.conf").exists()


def test_a_none_box_with_nothing_of_ours_is_silent(tmp_path):
    root, home, bin_dir, env = _install_env(tmp_path)
    env.update(_box_with(tmp_path, "none"))   # issue 1553: no deployed box is none any more
    r = _run('strih_box_load strih-snv; strih_housekeeping_install "$1" "$2"', ME, str(home), env=env, path_prefix=bin_dir)
    assert r.returncode == 0 and r.stdout == "" and r.stderr == "", (r.stdout, r.stderr)
    assert (tmp_path / "systemctl.log").read_text() == ""


# --- verify: item 16's housekeeping rows -----------------------------------------------------------------

def _grade_env(tmp_path, irq_aff=("1", "1", "1"), combined=2, nice=10, cpus="0", running=True,
               sampler_cpus="2-15", sampler_nice=10, hub_cpus="0-1"):
    tmp_path.mkdir(parents=True, exist_ok=True)
    sysr, irq_dir, bin_dir, eenv = _pcie_box(tmp_path, combined=combined, irqs=(134, 135, 136))
    if isinstance(irq_aff, str):
        irq_aff = (irq_aff,) * 3
    for n, a in zip((134, 135, 136), irq_aff):
        (irq_dir / str(n) / "smp_affinity_list").write_text(a + "\n")
    root, home, sbin, env = _install_env(tmp_path)
    env.update(eenv)
    assert _run('strih_box_load strih-snv; strih_housekeeping_install "$1" "$2"', ME, str(home), env=env,
                path_prefix=sbin).returncode == 0
    (root / "etc" / "strih-isolated-cpus.conf").write_text("2-15\n")
    (sysr / "devices" / "system" / "cpu").mkdir(parents=True)
    (sysr / "devices" / "system" / "cpu" / "online").write_text("0-15\n")
    proc = tmp_path / "proc"
    proc.mkdir()
    (proc / "irq").symlink_to(irq_dir)
    for i, unit in enumerate(("rustdesk.service", "strih-display-watch.service", "strih-obs.service",
                              "program-audio-sampler.service") + PIN_UNITS):
        pid = str(4000 + i)
        sampler = unit.startswith("program-audio")
        pinned = unit in PIN_UNITS   # issue 1569: on the task CPU at their own nice (0 here)
        env["FAKE_PID_" + unit.replace("-", "_").replace(".", "_")] = pid if running else "0"
        (proc / pid).mkdir()
        on = sampler_cpus if sampler else hub_cpus if unit == "intercom-hub.service" else cpus
        (proc / pid / "status").write_text("Name:\tx\nCpus_allowed_list:\t%s\n" % on)
        fields = ["S"] + ["0"] * 15 + [str(sampler_nice if sampler else 0 if pinned else nice)] + ["1"] * 30
        (proc / pid / "stat").write_text("%s (a b) %s\n" % (pid, " ".join(fields)))
    # issue 1569: the (hk-rustdesk-hold) row reads the service's real exe and a process line holding
    # "<exe> --cm" (the hold the rustdesk.service drop-in starts; test_strih_rustdesk_hold_1569.py)
    (proc / "4000" / "exe").symlink_to("/usr/share/rustdesk/rustdesk")   # the real exe; /usr/bin/rustdesk links it
    (proc / "4999").mkdir()
    (proc / "4999" / "cmdline").write_bytes(b"/usr/share/rustdesk/rustdesk --cm-hold\0infinity\0")
    (proc / "net").mkdir()
    (proc / "net" / "softnet_stat").write_text(SOFTNET_BEFORE)
    stats = sysr / "class" / "net" / "enp7s0" / "statistics"
    stats.mkdir()
    (stats / "rx_missed_errors").write_text("7\n")
    (stats / "rx_dropped").write_text("0\n")
    # issue 1569: the placement oneshot's Dante-queue outcome; these fakes list no filter rule, so `none`
    (tmp_path / "dante.state").write_text("none the driver refused the VLAN filter rule\n")
    env.update({"STRIH_NIC_DANTE_STATE": str(tmp_path / "dante.state"), "STRIH_HOUSEKEEPING_SYS": str(sysr), "STRIH_HOUSEKEEPING_PROC": str(proc), "STRIH_NIC_IFACE": "enp7s0",
                "STRIH_HOUSEKEEPING_IPADDR": "", "STRIH_HOUSEKEEPING_SAMPLE_S": "0",
                "FAKE_REBALANCE_SHOW": REBALANCE_RAN_OK, "FAKE_OBS_SHOW": OBS_STARTED,
                "FAKE_CHECK_SHOW": REBALANCE_RAN_OK})
    return home, "%s:%s" % (bin_dir, sbin), env


# `systemctl show -p ExecMainStartTimestampMonotonic -p Result -p ExecMainStatus` of the re-balance service
REBALANCE_RAN_OK = "Result=success\nExecMainStartTimestampMonotonic=301204512\nExecMainStatus=0"
# `systemctl --user show -p ActiveState -p ActiveEnterTimestampMonotonic strih-obs.service`
OBS_STARTED = "ActiveState=active\nActiveEnterTimestampMonotonic=120000000"


def _grade(tmp_path, **kw):
    home, path, env = _grade_env(tmp_path, **kw)
    r = _run('strih_box_load strih-snv; strih_housekeeping_grade_report "$1" "$2"', str(home), ME, env=env, path_prefix=path)
    assert r.returncode == 0, r.stderr
    return r.stdout


# /proc/net/softnet_stat: one row per CPU, the 3rd column time_squeeze (hex), the 13th the CPU id
SOFTNET_BEFORE = ("0000aa00 00000000 00000010 " + "00000000 " * 9 + "00000000\n"
                  "0000bb00 00000000 000003e8 " + "00000000 " * 9 + "00000001\n"
                  "0000cc00 00000000 00000005 " + "00000000 " * 9 + "00000002\n")
SOFTNET_AFTER = ("0000aa10 00000000 00000012 " + "00000000 " * 9 + "00000000\n"
                 "0000bb20 00000000 000004b0 " + "00000000 " * 9 + "00000001\n"
                 "0000cc30 00000000 00000005 " + "00000000 " * 9 + "00000002\n")


def test_a_placed_box_passes_every_row(tmp_path):
    out = _grade(tmp_path)
    rows = out.splitlines()
    # issue 1569: the fixture's NIC lists no filter rule, so its Dante-queue row is the `none` NOTE
    assert all(r.startswith("PASS") or r.startswith("PASS (hk-rx)") or r.startswith("NOTE (hk-softnet)")
               or r.startswith("NOTE (hk-dante-queue)") for r in rows), out
    assert "PASS (hk-rx) enp7s0: rx_missed_errors +0, rx_dropped +0 over 0 s, total missed 7" in out
    assert "PASS (hk-cpus) housekeeping CPUs 0-1 = online 0-15 minus the OBS mask 2-15: rig NIC IRQs on 0-1, tasks on 0" in out
    assert "PASS (hk-irq) enp7s0: every IRQ on one housekeeping CPU of 0-1: 134->1 135->1 136->1" in out
    assert "PASS (hk-slice) rig-background.slice: AllowedCPUs 0, off the IRQ-only CPUs 1" in out
    assert "PASS (hk-unit) sampler: pid 4003 runs on CPUs 2-15 at nice 10" in out
    for tag in ("(hk-cpus)", "(hk-rss)", "(hk-irq)", "(hk-hooks)", "(hk-sysctl)", "(hk-slice)", "(hk-unit) rustdesk.service",
                "(hk-unit) strih-display-watch.service", "(hk-unit) launcher", "(hk-softnet)", "(hk-unit) sampler",
                "(hk-rebalance)", "(hk-obs-rebalance)", "(hk-rebalance-check)", "(hk-dante-queue)"):
        assert any(tag in r for r in rows), (tag, out)


def test_the_softnet_note_reads_the_time_squeeze_and_the_dma_drops_over_the_sample(tmp_path):
    home, path, env = _grade_env(tmp_path)
    proc = pathlib.Path(env["STRIH_HOUSEKEEPING_PROC"])
    (tmp_path / "softnet.after").write_text(SOFTNET_AFTER)
    (tmp_path / "stats").write_text("     InPackets: 9\n     InDroppedDma: 3146\n     Queue[0] InPackets: 1\n")
    (tmp_path / "stats.after").write_text("     InPackets: 9\n     InDroppedDma: 3150\n     Queue[0] InPackets: 1\n")
    sleep_dir = tmp_path / "sleepbin"
    sleep_dir.mkdir()
    _exe(sleep_dir / "sleep", SWAP_SLEEP)
    (tmp_path / "sleep.log").write_text("")
    env.update({"STRIH_HOUSEKEEPING_SAMPLE_S": "2", "FAKE_ETHTOOL_STATS": str(tmp_path / "stats"),
                "FAKE_SLEEP_LOG": str(tmp_path / "sleep.log"),
                "FAKE_SLEEP_SWAP": "%s:%s %s:%s" % (tmp_path / "softnet.after", proc / "net" / "softnet_stat",
                                                    tmp_path / "stats.after", tmp_path / "stats")})
    r = _run('strih_box_load strih-snv; strih_housekeeping_grade_report "$1" "$2"', str(home), ME, env=env,
             path_prefix="%s:%s" % (sleep_dir, path))
    assert r.returncode == 0, r.stderr
    assert (tmp_path / "sleep.log").read_text().splitlines() == ["2"], "one sample serves (hk-rx) and (hk-softnet)"
    assert ("NOTE (hk-softnet) over 2 s: time_squeeze cpu0 +2, cpu1 +200; enp7s0 InDroppedDma +4 (total 3150) "
            "(report-only)") in r.stdout, r.stdout
    assert "FAIL" not in r.stdout, r.stdout


def test_the_missed_packets_come_from_the_drivers_own_counter_when_it_has_one(tmp_path):
    # issue 1553: r8152 counts rx_missed only in `ethtool -S`; sysfs rx_missed_errors stays 0 (stream-pp 29.11.2026:
    # 384 against 0, stream-snv 22.12.2026: 151 against 0), so the row said "0 missed" over real losses.
    home, path, env = _grade_env(tmp_path)
    (tmp_path / "stats").write_text("     rx_errors: 3\n     rx_missed: 151\n     align_errors: 0\n")
    (tmp_path / "stats.after").write_text("     rx_errors: 3\n     rx_missed: 155\n     align_errors: 0\n")
    sleep_dir = tmp_path / "sleepbin"
    sleep_dir.mkdir()
    _exe(sleep_dir / "sleep", SWAP_SLEEP)
    (tmp_path / "sleep.log").write_text("")
    env.update({"STRIH_HOUSEKEEPING_SAMPLE_S": "2", "FAKE_ETHTOOL_STATS": str(tmp_path / "stats"),
                "FAKE_SLEEP_LOG": str(tmp_path / "sleep.log"),
                "FAKE_SLEEP_SWAP": "%s:%s" % (tmp_path / "stats.after", tmp_path / "stats")})
    r = _run('strih_box_load strih-snv; strih_housekeeping_grade_report "$1" "$2"', str(home), ME, env=env,
             path_prefix="%s:%s" % (sleep_dir, path))
    assert r.returncode == 0, r.stderr
    # its growth is a lost packet: a FAIL, never a note (issue 1553)
    assert ("FAIL (hk-rx) enp7s0: rx_missed (ethtool -S) +4, rx_dropped +0 over 2 s, total missed 155"
            ) in r.stdout, r.stdout


def test_a_wrapped_time_squeeze_counter_reads_wrapped_never_a_negative_count(tmp_path):
    home, path, env = _grade_env(tmp_path)
    proc = pathlib.Path(env["STRIH_HOUSEKEEPING_PROC"])
    (proc / "net" / "softnet_stat").write_text(SOFTNET_AFTER)
    (tmp_path / "softnet.after").write_text(SOFTNET_BEFORE)
    sleep_dir = tmp_path / "sleepbin"
    sleep_dir.mkdir()
    _exe(sleep_dir / "sleep", SWAP_SLEEP)
    (tmp_path / "sleep.log").write_text("")
    env.update({"FAKE_SLEEP_LOG": str(tmp_path / "sleep.log"),
                "FAKE_SLEEP_SWAP": "%s:%s" % (tmp_path / "softnet.after", proc / "net" / "softnet_stat")})
    r = _run('strih_box_load strih-snv; strih_housekeeping_grade_report "$1" "$2"', str(home), ME, env=env,
             path_prefix="%s:%s" % (sleep_dir, path))
    assert "NOTE (hk-softnet) over 0 s: time_squeeze cpu0 wrapped, cpu1 wrapped;" in r.stdout, r.stdout


def test_the_softnet_note_names_a_nic_without_indroppeddma_and_an_unreadable_stat(tmp_path):
    home, path, env = _grade_env(tmp_path)
    (pathlib.Path(env["STRIH_HOUSEKEEPING_PROC"]) / "net" / "softnet_stat").unlink()
    r = _run('strih_box_load strih-snv; strih_housekeeping_grade_report "$1" "$2"', str(home), ME, env=env, path_prefix=path)
    assert ("NOTE (hk-softnet) over 0 s: time_squeeze unreadable; enp7s0 InDroppedDma not exposed by ethtool -S "
            "(report-only)") in r.stdout, r.stdout


def test_verify_notes_a_driver_without_channel_control_and_skips_an_unrequested_vector(tmp_path):
    home, path, env = _grade_env(tmp_path)
    eth = pathlib.Path(path.split(":")[0]) / "ethtool"
    _exe(eth, "#!/bin/sh\necho 'netlink error: Operation not supported' >&2\nexit 1\n")
    msi = pathlib.Path(env["STRIH_HOUSEKEEPING_SYS"]) / "devices" / "pci0000:00" / "0000:07:00.0" / "msi_irqs"
    (msi / "143").write_text("msix\n")
    r = _run('strih_box_load strih-snv; strih_housekeeping_grade_report "$1" "$2"', str(home), ME, env=env, path_prefix=path)
    assert "NOTE (hk-rss) enp7s0: RSS channel count not readable (the driver offers no channel control): queues left alone" in r.stdout, r.stdout
    assert "PASS (hk-irq) enp7s0: every IRQ on one housekeeping CPU of 0-1: 134->1 135->1 136->1" in r.stdout, r.stdout
    assert "FAIL" not in r.stdout, r.stdout


def test_an_irq_left_on_obs_cpus_fails(tmp_path):
    out = _grade(tmp_path, irq_aff="0-15")
    assert "FAIL (hk-irq) enp7s0: IRQ(s) not on exactly one housekeeping CPU of 0-1: 134=0-15 135=0-15 136=0-15" in out
    # an IRQ on the whole housekeeping set (two CPUs) fails: the kernel then picks, and drifts
    assert ("FAIL (hk-irq) enp7s0: IRQ(s) not on exactly one housekeeping CPU of 0-1: 135=0-1"
            in _grade(tmp_path / "b", irq_aff=("1", "0-1", "0")))
    assert "FAIL (hk-irq) enp7s0: IRQ(s) not on exactly one housekeeping CPU of 0-1: 136=4" in _grade(
        tmp_path / "c", irq_aff=("1", "0", "4"))


def test_eight_rss_queues_fail(tmp_path):
    assert "FAIL (hk-rss) enp7s0: 8 RSS queues" in _grade(tmp_path, combined=8)


def test_the_sampler_off_the_obs_mask_or_at_nice_0_fails_and_down_is_a_note(tmp_path):
    out = _grade(tmp_path, sampler_cpus="0", sampler_nice=0)
    assert "FAIL (hk-unit) sampler: pid 4003 runs on CPUs 0 at nice 0, want 2-15 at nice 10" in out
    out = _grade(tmp_path / "b", running=False)
    assert "NOTE (hk-unit) sampler: program-audio-sampler.service is not running" in out


def test_a_unit_on_obs_cpus_or_at_nice_0_fails(tmp_path):
    out = _grade(tmp_path, cpus="0-15", nice=0)
    assert "FAIL (hk-unit) rustdesk.service: pid 4000 runs on CPUs 0-15 at nice 0, want 0 at nice 10" in out
    # a unit left on the whole housekeeping set (beside the IRQ CPU) fails
    assert "FAIL (hk-unit) rustdesk.service: pid 4000 runs on CPUs 0-1 at nice 10, want 0" in _grade(tmp_path / "b", cpus="0-1")
    assert "FAIL (hk-unit) launcher:" in out


def test_a_hub_left_on_the_task_cpu_alone_fails(tmp_path):
    assert "PASS (hk-pin) intercom-hub.service: pid 4004 runs on CPUs 0-1" in _grade(tmp_path)
    out = _grade(tmp_path / "b", hub_cpus="0")
    assert "FAIL (hk-pin) intercom-hub.service: pid 4004 runs on CPUs 0, want 0-1" in out


def test_units_not_running_fail_but_obs_down_is_a_note(tmp_path):
    out = _grade(tmp_path, running=False)
    assert "FAIL (hk-unit) rustdesk.service: no running main process" in out
    assert "NOTE (hk-unit) launcher: strih-obs.service is not running" in out


def test_a_fact_that_is_not_the_complement_of_the_obs_mask_fails(tmp_path):
    home, path, env = _grade_env(tmp_path)
    (pathlib.Path(env["STRIH_HOUSEKEEPING_ROOT"]) / "etc" / "strih-isolated-cpus.conf").write_text("4-15\n")
    r = _run('strih_box_load strih-snv; strih_housekeeping_grade_report "$1" "$2"', str(home), ME, env=env, path_prefix=path)
    assert "FAIL (hk-cpus) STRIH_HOUSEKEEPING_CPUS 0-1 is not the complement of the OBS mask 4-15" in r.stdout


def test_the_budget_row_reports_the_running_value_and_fails_our_leftover_drop_in(tmp_path):
    home, path, env = _grade_env(tmp_path)
    r = _run('strih_box_load strih-snv; strih_housekeeping_grade_report "$1" "$2"', str(home), ME, env=env, path_prefix=path)
    assert "PASS (hk-sysctl) net.core.netdev_budget_usecs = 2000 (left as the kernel runs it" in r.stdout, r.stdout
    left = pathlib.Path(env["STRIH_HOUSEKEEPING_ROOT"]) / "etc" / "sysctl.d" / "60-strih-housekeeping.conf"
    left.parent.mkdir(parents=True, exist_ok=True)
    left.write_text("# camera-box issue 1425: housekeeping off the OBS CPUs (scripts/lib/strih-housekeeping.sh) -- do not edit\n"
                    "net.core.netdev_budget_usecs = 500\n")
    r = _run('strih_box_load strih-snv; strih_housekeeping_grade_report "$1" "$2"', str(home), ME, env=env, path_prefix=path)
    assert "FAIL (hk-sysctl) " + str(left) + " is a leftover" in r.stdout, r.stdout


def test_setup_removes_our_leftover_budget_drop_in(tmp_path):
    root, home, bin_dir, env = _install_env(tmp_path)
    left = root / "etc" / "sysctl.d" / "60-strih-housekeeping.conf"
    left.parent.mkdir(parents=True)
    left.write_text("# camera-box issue 1425: housekeeping off the OBS CPUs (scripts/lib/strih-housekeeping.sh) -- do not edit\n"
                    "net.core.netdev_budget_usecs = 500\n")
    r = _run('strih_box_load strih-snv; strih_housekeeping_install "$1" "$2"', ME, str(home), env=env, path_prefix=bin_dir)
    assert r.returncode == 0, r.stderr + r.stdout
    assert not left.exists()


# --- the OBS launcher places its own shutdown watch -----------------------------------------------------

def _place(tmp_path, content, ok=True):
    bin_dir = tmp_path / "b"
    bin_dir.mkdir()
    log = tmp_path / "place.log"
    log.write_text("")
    for tool in ("taskset", "renice"):
        _exe(bin_dir / tool, '#!/bin/sh\necho "%s $*" >> "%s"\nexit %d\n' % (tool, log, 0 if ok else 1))
    f = tmp_path / "hk.conf"
    if content is not None:
        f.write_text(content)
    r = _run('strih_launcher_housekeeping_place "$1" 4242', str(f), sources=(LAUNCHER,), path_prefix=bin_dir)
    assert r.returncode == 0, r.stderr
    return r.stdout, log.read_text().splitlines()


def test_the_launcher_moves_itself_to_the_housekeeping_cpus_at_nice_10(tmp_path):
    out, calls = _place(tmp_path, "0-1\n")
    assert calls == ["taskset -cp 0-1 4242", "renice --priority 10 -p 4242"]
    assert "runs on the housekeeping CPUs 0-1 at nice 10" in out


def test_the_launcher_does_nothing_without_a_list(tmp_path):
    for content in (None, "none\n", ""):
        sub = tmp_path / ("c%d" % (len(list(tmp_path.iterdir()))))
        sub.mkdir()
        out, calls = _place(sub, content)
        assert calls == [] and out == "", content


def test_a_malformed_list_or_a_failed_taskset_is_one_warn_never_fatal(tmp_path):
    a = tmp_path / "a"
    a.mkdir()
    out, calls = _place(a, "0-1;rm\n")
    assert calls == [] and out.startswith("WARN issue 1425:")
    b = tmp_path / "b2"
    b.mkdir()
    out, calls = _place(b, "0-1\n", ok=False)
    assert out.startswith("WARN issue 1425: could not put the launcher")


def test_the_launcher_places_itself_right_before_the_shutdown_watch():
    s = LAUNCHER.read_text()
    call = s.index('strih_launcher_housekeeping_place "${STRIH_HOUSEKEEPING_CPUS_FILE:-/etc/strih-housekeeping-cpus.conf}" "$$"')
    assert s.index('"$OBS_BIN" "${OBS_ARGS[@]}" &') < call < s.index('strih_obs_shutdown_watch "$OBS_PID"')


# --- wiring ----------------------------------------------------------------------------------------------

def test_setup_and_verify_wire_the_lib_inside_their_budgets():
    s = SETUP.read_text()
    v = VERIFY.read_text()
    assert len(s.splitlines()) <= 1000 and len(v.splitlines()) <= 1000
    inst = s.index('strih_housekeeping_install "$DESKTOP_USER" "$USER_HOME" || fail')
    assert s.index('step "11b"') < inst < s.index('if WHY="$(obs_box_step_applies 11b)"; then')
    gate = v.index('if WHY="$(obs_box_step_applies 11b)"; then')
    grade = v.index('strih_housekeeping_grade_report "$USER_HOME"')
    assert gate < grade < v.index('IRQ_TARGET_IP="${STRIH_LX_TARGET_IP:-$(strih_lx_ip)}"')
    assert '. "$(dirname "${BASH_SOURCE[0]}")/strih-housekeeping.sh"' in PROVISION.read_text()


def test_a_drifted_udev_rule_or_hook_fails(tmp_path):
    home, path, env = _grade_env(tmp_path)
    (pathlib.Path(env["STRIH_HOUSEKEEPING_ROOT"]) / "etc" / "NetworkManager" / "dispatcher.d" /
     "60-strih-housekeeping-irq").chmod(0o644)
    r = _run('strih_box_load strih-snv; strih_housekeeping_grade_report "$1" "$2"', str(home), ME, env=env, path_prefix=path)
    assert "FAIL (hk-hooks) " in r.stdout and "not executable" in r.stdout


def _hook(tmp_path):
    r = _run('strih_box_load strih-snv; strih_housekeeping_hook_text "$(strih_lx_nic_driver)"')
    assert r.returncode == 0, r.stderr
    text = r.stdout
    assert text.count("/sys/class/net/") == 1 and text.count("/usr/local/bin/strih-nic-irq-affinity.sh") == 2
    sysr = tmp_path / "sys"
    for nic, drv in (("enp7s0", "atlantic"), ("enp2s0", "r8169")):
        dev = sysr / "devices" / nic
        dev.mkdir(parents=True)
        d = sysr / "bus" / "pci" / "drivers" / drv
        d.mkdir(parents=True)
        (dev / "driver").symlink_to(d)
        (sysr / "class" / "net" / nic).mkdir(parents=True)
        (sysr / "class" / "net" / nic / "device").symlink_to(dev)
    (sysr / "class" / "net" / "enp7s0.70").mkdir()
    marker = tmp_path / "ran"
    script = _exe(tmp_path / "irq.sh", '#!/bin/sh\necho "ran $*" >> "%s"\n' % marker)
    text = text.replace("/sys/class/net/", "%s/class/net/" % sysr).replace("/usr/local/bin/strih-nic-irq-affinity.sh", str(script))
    return _exe(tmp_path / "hook", text), marker


def test_the_dispatcher_hook_re_places_only_on_up_of_the_rig_nic_driver(tmp_path):
    hook, marker = _hook(tmp_path)
    for iface, action in (("enp7s0", "down"), ("enp2s0", "up"), ("enp7s0.70", "up"), ("lo", "up")):
        assert subprocess.run([str(hook), iface, action], timeout=10).returncode == 0
    assert not marker.exists()
    assert subprocess.run([str(hook), "enp7s0", "up"], timeout=10).returncode == 0
    assert marker.read_text() == "ran \n"


LATE_DROP = """
if sys.argv[1] == "-L":
    import subprocess
    subprocess.Popen(["sh", "-c", "sleep 1.2; echo 6 > '%s'"])
"""


def test_the_carrier_changes_read_waits_for_the_link_drop(tmp_path):
    # the fake -L bumps carrier_changes 1.2 s after it returns, like atlantic's late link drop
    sysr, irq_dir, bin_dir, env = _pcie_box(tmp_path)
    cc = sysr / "class" / "net" / "enp7s0" / "carrier_changes"
    cc.write_text("4\n")
    _exe(bin_dir / "ethtool", (bin_dir / "ethtool").read_text() + LATE_DROP % cc)
    env["CARRIER_WAIT_S"] = "5"
    r = _render_and_run(tmp_path, sysr, irq_dir, bin_dir, env)
    assert r.returncode == 0, r.stderr
    assert "carrier_changes 4 -> 6" in r.stdout


def test_a_file_with_our_header_on_line_2_is_ours_only_after_a_shebang(tmp_path):
    hdr = "# camera-box issue 1425: housekeeping off the OBS CPUs (scripts/lib/strih-housekeeping.sh) -- do not edit"
    cases = {"a": hdr + "\nx\n", "b": "#!/bin/sh\n" + hdr + "\n", "c": "net.x = 1\n" + hdr + "\n", "d": ""}
    want = {"a": "0", "b": "0", "c": "1", "d": "1"}
    for k, text in cases.items():
        f = tmp_path / k
        f.write_text(text)
        r = _run('rc=0; strih_housekeeping_ours "$1" || rc=$?; echo "$rc"', str(f))
        assert r.stdout.strip() == want[k], (k, r.stdout, r.stderr)


# --- the split (design 7116063669): the IRQ CPU and the task CPUs from the one fact ---------------------

def test_the_irqs_get_the_whole_set_and_the_tasks_its_first_cpu(tmp_path):
    # design 7119179275 (supersedes the CPU-1-alone split of 7116063669)
    for hk, irq, task in (("0-1", "0-1", "0"), ("0,1", "0-1", "0"), ("3", "3", "3"), ("0-1,8", "0-1,8", "0"),
                          ("0-3", "0-3", "0"), ("none", "none", "none")):
        r = _run('strih_housekeeping_irq_cpus "$1"; strih_housekeeping_task_cpus "$1"', hk)
        assert r.returncode == 0, (hk, r.stderr)
        assert r.stdout.split() == [irq, task], (hk, r.stdout)
    r = _run('strih_box_load strih-snv; strih_housekeeping_irq_cpus; strih_housekeeping_task_cpus')
    assert r.stdout.split() == ["0-1", "0"], r.stdout
    r = _run('strih_box_load strih-pp; strih_housekeeping_irq_cpus; strih_housekeeping_task_cpus')
    assert r.stdout.split() == ["0-1,8-9", "0"], r.stdout
    r = _run('strih_box_load strih-snv; strih_housekeeping_irq_cpus; strih_housekeeping_task_cpus',
             env=_box_with(tmp_path, "none"))
    assert r.stdout.split() == ["none", "none"], r.stdout
    for badv in ("a", "1-0", ""):
        assert _run('strih_housekeeping_irq_cpus "$1"', badv).returncode != 0, badv


def test_the_rendered_oneshot_carries_every_housekeeping_cpu_and_a_2_s_sample():
    r = _run('strih_box_load strih-snv; strih_nic_irq_affinity_script_text')
    assert r.returncode == 0, r.stderr
    assert 'IRQ_CPUS="${STRIH_HOUSEKEEPING_IRQ_CPUS:-0-1}"' in r.stdout
    assert 'IRQ_RATE_SAMPLE_S="${IRQ_RATE_SAMPLE_S:-2}"' in r.stdout


def test_the_slice_row_fails_an_irq_cpu_in_the_background_slice(tmp_path):
    for allowed, want in (("0", "PASS (hk-slice) rig-background.slice: AllowedCPUs 0, off the IRQ-only CPUs 1"),
                          ("0-1", "FAIL (hk-slice) rig-background.slice: AllowedCPUs 0-1 holds the IRQ-only CPU 1"),
                          ("0 12-13", "PASS (hk-slice) rig-background.slice: AllowedCPUs 0,12-13, off the IRQ-only CPUs 1"),
                          ("", "FAIL (hk-slice) rig-background.slice: AllowedCPUs unread or empty")):
        d = tmp_path / ("c%d" % len(list(tmp_path.iterdir())))
        home, path, env = _grade_env(d)
        env["FAKE_ALLOWED_CPUS"] = allowed
        r = _run('strih_box_load strih-snv; strih_housekeeping_grade_report "$1" "$2"', str(home), ME, env=env, path_prefix=path)
        assert r.returncode == 0, r.stderr
        assert want in r.stdout, (allowed, r.stdout)


def test_the_sampler_runs_on_the_obs_mask_at_nice_10_on_a_housekeeping_box(tmp_path):
    # design 7119179275: the sampler never shares a CPU with the rig NIC's RX softirq again: with housekeeping
    # CPUs it runs on the OBS mask (14 CPUs, ~9 idle) at nice 10; a `none` box keeps the background set
    (tmp_path / "online").write_text("0-15\n")
    (tmp_path / "iso").write_text("2-15\n")
    env = {"OBS_BOX_ONLINE_CPUS": str(tmp_path / "online"), "STRIH_PROGRAM_AUDIO_ISOLATED_CONF": str(tmp_path / "iso"),
           "STRIH_PROGRAM_AUDIO_SYSFS": str(tmp_path / "nosys")}
    r = _run('strih_box_load strih-snv; strih_program_audio_cpus; echo; strih_program_audio_nice', env=env)
    assert r.returncode == 0 and r.stdout.split() == ["2-15", "10"], (r.stdout, r.stderr)
    r = _run('strih_box_load strih-snv; strih_program_audio_cpus; echo; strih_program_audio_nice; echo END',
             env=dict(env, **_box_with(tmp_path, "none")))
    assert r.returncode == 0 and r.stdout.split() == ["0-1", "END"], (r.stdout, r.stderr)
    r = _run('strih_box_load strih-snv; strih_program_audio_unit_text "$1" "$(strih_program_audio_cpus)" '
             '"$(strih_program_audio_nice)"', str(REPO), env=env)
    assert r.returncode == 0, r.stderr
    lines = r.stdout.splitlines()
    i = lines.index("CPUAffinity=2-15")
    assert lines[i + 1] == "Nice=10" and r.stdout.count("\nNice=") == 1
    # no OBS mask yet: refused by name, never an every-CPU unit
    env["STRIH_PROGRAM_AUDIO_ISOLATED_CONF"] = str(tmp_path / "absent")
    r = _run('strih_box_load strih-snv; strih_program_audio_cpus', env=env)
    assert r.returncode == 1 and r.stdout == "" and "OBS mask" in r.stderr, (r.stdout, r.stderr)


def test_setup_and_verify_keep_the_background_slice_off_the_irq_cpu():
    s = SETUP.read_text()
    v = VERIFY.read_text()
    # read ONCE and fail-loud (a substitution inside an argument would turn a failed read into `none`)
    read = s.index('HK_SLICE_EXCL="$(strih_housekeeping_slice_exclude)" || fail "issue 1425:')
    assert read < s.index('obs_box_background_slice strih "$DESKTOP_USER" "$HK_SLICE_EXCL" ;')
    assert s.count('obs_box_background_slice strih "$DESKTOP_USER" "$HK_SLICE_EXCL" ;') == 1
    vread = v.index('HK_SLICE_EXCL="$(strih_housekeeping_slice_exclude)" || { bad "(housekeeping)')
    assert vread < v.index('obs_box_baseline_gather_snippet strih "${STRIH_LX_USER:-newlevel}" strih-obs.service '
                           '"$(strih_box_desktop)" "$HK_SLICE_EXCL")')


def test_the_slice_exclusion_is_the_irq_cpu_unless_it_is_the_only_one():
    for hk, want in (("0-1", "1"), ("0,1", "1"), ("0-3", "1-3"), ("3", "none"), ("none", "none")):
        r = _run('strih_housekeeping_slice_exclude "$1"', hk)
        assert r.returncode == 0 and r.stdout.strip() == want, (hk, r.stdout, r.stderr)
    r = _run('strih_box_load strih-snv; strih_housekeeping_slice_exclude')
    assert r.stdout.strip() == "1", r.stdout


def test_a_one_cpu_set_keeps_the_slice_and_the_sampler_and_passes_the_slice_row(tmp_path):
    # review finding: STRIH_HOUSEKEEPING_CPUS=0 gives IRQs and tasks CPU 0, so nothing may be kept out of the
    # slice (else no CPU is left for it and setup fails); the sampler and the (hk-slice) row follow
    box = _box_with(tmp_path, "0")
    (tmp_path / "online").write_text("0-15\n")
    (tmp_path / "iso").write_text("1-15\n")
    env = dict(box, OBS_BOX_ONLINE_CPUS=str(tmp_path / "online"),
               STRIH_PROGRAM_AUDIO_ISOLATED_CONF=str(tmp_path / "iso"), STRIH_PROGRAM_AUDIO_SYSFS=str(tmp_path / "nosys"))
    r = _run('strih_box_load strih-snv; strih_housekeeping_slice_exclude; strih_program_audio_cpus; echo; '
             'obs_box_background_cpus 0-15 1-15 "$(strih_housekeeping_slice_exclude)"', env=env)
    assert r.returncode == 0, r.stderr
    assert r.stdout.split() == ["none", "1-15", "0"], r.stdout
    home, path, genv = _grade_env(tmp_path / "g")
    genv.update(box)
    genv["FAKE_ALLOWED_CPUS"] = "0"
    r = _run('strih_box_load strih-snv; strih_housekeeping_slice_row "$(strih_housekeeping_slice_exclude)"',
             env=genv, path_prefix=path)
    assert "PASS (hk-slice) rig-background.slice: AllowedCPUs 0 (one housekeeping CPU: the rig NIC IRQs share it)" in r.stdout, r.stdout


# --- the delayed re-balance after boot (design 7119686502) ------------------------------------------------

REBALANCE_SERVICE = REPO / "systemd" / "strih-nic-irq-rebalance.service"
REBALANCE_TIMER = REPO / "systemd" / "strih-nic-irq-rebalance.timer"


def test_the_rebalance_units_are_the_lib_text_byte_for_byte():
    for fn, committed in (("strih_housekeeping_rebalance_service_text", REBALANCE_SERVICE),
                          ("strih_housekeeping_rebalance_timer_text", REBALANCE_TIMER)):
        r = _run(fn)
        assert r.returncode == 0, r.stderr
        assert r.stdout == committed.read_text(), fn


def test_the_rebalance_service_is_a_plain_oneshot_of_the_irq_script_after_the_boot_oneshot():
    lines = REBALANCE_SERVICE.read_text().splitlines()
    assert lines[0].startswith("# camera-box issue 1425")
    assert "Type=oneshot" in lines
    assert "ExecStart=/usr/local/bin/strih-nic-irq-affinity.sh" in lines
    assert "After=strih-nic-irq-affinity.service" in lines
    # once per boot from the timer: no RemainAfterExit (a later start would be a no-op), no [Install]
    assert not [x for x in lines if x.startswith("RemainAfterExit")]
    assert "[Install]" not in lines
    assert "strih-snv" not in REBALANCE_SERVICE.read_text()


def test_the_rebalance_timer_fires_once_5_min_after_boot():
    text = REBALANCE_TIMER.read_text()
    lines = text.splitlines()
    assert lines[0].startswith("# camera-box issue 1425")
    assert "OnBootSec=5min" in lines and "Unit=strih-nic-irq-rebalance.service" in lines
    assert "WantedBy=timers.target" in lines
    # no catch-up of a missed run and no periodic re-run: each IRQ move costs a loss burst
    assert "Persistent" not in text and "OnUnitActiveSec" not in text and "OnCalendar" not in text
    assert "strih-snv" not in text


def test_setup_writes_the_rebalance_units_and_enables_the_timer_without_starting_it(tmp_path):
    root, home, bin_dir, env = _install_env(tmp_path)
    r = _run('strih_box_load strih-snv; strih_housekeeping_install "$1" "$2"', ME, str(home), env=env, path_prefix=bin_dir)
    assert r.returncode == 0, r.stderr + r.stdout
    unitdir = root / "etc" / "systemd" / "system"
    assert (unitdir / "strih-nic-irq-rebalance.service").read_text() == REBALANCE_SERVICE.read_text()
    assert (unitdir / "strih-nic-irq-rebalance.timer").read_text() == REBALANCE_TIMER.read_text()
    calls = (tmp_path / "systemctl.log").read_text().splitlines()
    assert "enable strih-nic-irq-rebalance.timer" in calls
    # the boot re-balance is never started; only the skew check timer is (design 7235012847)
    assert not [c for c in calls if c.startswith("start") or ("rebalance.service" in c and not c.startswith("is-active"))
                or ("--now" in c and "rebalance-check.timer" not in c)], calls


def test_a_disabled_timer_is_enabled_again_by_the_next_setup_run(tmp_path):
    root, home, bin_dir, env = _install_env(tmp_path)
    body = 'strih_box_load strih-snv; strih_housekeeping_install "$1" "$2"'
    assert _run(body, ME, str(home), env=env, path_prefix=bin_dir).returncode == 0
    (tmp_path / "systemctl.enabled").write_text("")
    (tmp_path / "systemctl.log").write_text("")
    r = _run(body, ME, str(home), env=env, path_prefix=bin_dir)
    assert r.returncode == 0, r.stderr
    assert (tmp_path / "systemctl.log").read_text().splitlines() == [
        "is-enabled -q strih-nic-irq-rebalance.timer", "enable strih-nic-irq-rebalance.timer",
        "is-enabled -q strih-nic-irq-rebalance-check.timer", "enable --now strih-nic-irq-rebalance-check.timer"]


def test_a_foreign_rebalance_unit_is_never_removed_or_disabled(tmp_path):
    root, home, bin_dir, env = _install_env(tmp_path)
    unitdir = root / "etc" / "systemd" / "system"
    unitdir.mkdir(parents=True)
    (unitdir / "strih-nic-irq-rebalance.timer").write_text("[Timer]\nOnBootSec=1min\n")
    env.update(_box_with(tmp_path, "none"))
    r = _run('strih_box_load strih-snv; strih_housekeeping_install "$1" "$2"', ME, str(home), env=env, path_prefix=bin_dir)
    assert r.returncode == 0, r.stderr
    assert (unitdir / "strih-nic-irq-rebalance.timer").exists() and "not ours" in r.stderr
    assert "disable" not in (tmp_path / "systemctl.log").read_text()


def _rebalance_rows(tmp_path, **env_over):
    home, path, env = _grade_env(tmp_path)
    env.update(env_over)
    r = _run('strih_box_load strih-snv; strih_housekeeping_grade_report "$1" "$2"', str(home), ME, env=env, path_prefix=path)
    assert r.returncode == 0, r.stderr
    return [x for x in r.stdout.splitlines() if "(hk-rebalance)" in x], env


def test_verify_passes_an_enabled_timer_whose_run_this_boot_succeeded(tmp_path):
    rows, _ = _rebalance_rows(tmp_path)
    assert rows == ["PASS (hk-rebalance) strih-nic-irq-rebalance.timer enabled; the re-balance ran this boot: "
                    "success (exit 0)"], rows


NOT_RUN = "ExecMainStartTimestampMonotonic=0\nResult=success\nExecMainStatus=0"


def test_verify_notes_a_re_balance_that_has_not_run_yet_this_boot(tmp_path):
    rows, _ = _rebalance_rows(tmp_path, FAKE_REBALANCE_SHOW=NOT_RUN)
    assert rows == ["NOTE (hk-rebalance) strih-nic-irq-rebalance.timer enabled and waiting; the re-balance has "
                    "not run yet this boot (it runs 5 min after boot)"], rows


def test_verify_notes_a_timer_enabled_but_not_started_this_boot(tmp_path):
    # review finding: setup enables the timer without starting it, so the boot it was installed in never runs it
    rows, _ = _rebalance_rows(tmp_path, FAKE_REBALANCE_SHOW=NOT_RUN,
                              FAKE_REBALANCE_TIMER_SHOW="ActiveState=inactive\nSubState=dead")
    assert rows == ["NOTE (hk-rebalance) strih-nic-irq-rebalance.timer enabled but not started this boot "
                    "(installed after boot): the first re-balance runs 5 min after the next boot"], rows


def test_verify_fails_a_timer_that_fired_without_running_the_re_balance(tmp_path):
    # review finding: an elapsed timer with no service run must never read as a NOTE forever
    rows, _ = _rebalance_rows(tmp_path, FAKE_REBALANCE_SHOW=NOT_RUN,
                              FAKE_REBALANCE_TIMER_SHOW="ActiveState=active\nSubState=elapsed")
    assert len(rows) == 1 and rows[0].startswith("FAIL (hk-rebalance) strih-nic-irq-rebalance.timer is active/elapsed "
                                                 "but the re-balance never ran this boot"), rows


def test_a_failed_daemon_reload_warns_and_enables_nothing(tmp_path):
    root, home, bin_dir, env = _install_env(tmp_path)
    env["FAKE_SYSTEMCTL_FAIL"] = "daemon-reload"
    env["FAKE_ACTIVE"] = ""
    r = _run('strih_box_load strih-snv; strih_housekeeping_install "$1" "$2"', ME, str(home), env=env, path_prefix=bin_dir)
    assert r.returncode == 0, r.stderr
    assert "WARN: daemon-reload failed -- run it, then systemctl enable strih-nic-irq-rebalance.timer" in r.stdout
    assert "enable strih-nic-irq-rebalance.timer" not in (tmp_path / "systemctl.log").read_text()


def test_verify_fails_a_failed_re_balance_run(tmp_path):
    rows, _ = _rebalance_rows(tmp_path, FAKE_REBALANCE_SHOW="ExecMainStartTimestampMonotonic=301204512\n"
                                                            "Result=exit-code\nExecMainStatus=1")
    assert len(rows) == 1 and rows[0].startswith("FAIL (hk-rebalance) the re-balance ran this boot and failed: "
                                                 "exit-code (exit 1)"), rows
    assert "journalctl -b -u strih-nic-irq-rebalance.service" in rows[0]


def test_verify_fails_an_unreadable_re_balance_state_empty_or_garbage(tmp_path):
    for i, mono in enumerate(("", "12x4")):
        rows, _ = _rebalance_rows(tmp_path / str(i), FAKE_REBALANCE_SHOW=f"ExecMainStartTimestampMonotonic={mono}\n"
                                                                         "Result=success\nExecMainStatus=0")
        assert rows == ["FAIL (hk-rebalance) strih-nic-irq-rebalance.timer enabled; the service's state is "
                        f"unreadable (ExecMainStartTimestampMonotonic '{mono}')"], rows


def test_verify_fails_a_disabled_timer(tmp_path):
    home, path, env = _grade_env(tmp_path)
    pathlib.Path(env["FAKE_SYSTEMCTL_ENABLED"]).write_text("")
    r = _run('strih_box_load strih-snv; strih_housekeeping_grade_report "$1" "$2"', str(home), ME, env=env, path_prefix=path)
    rows = [x for x in r.stdout.splitlines() if "(hk-rebalance)" in x]
    assert len(rows) == 1 and rows[0].startswith("FAIL (hk-rebalance) strih-nic-irq-rebalance.timer is not enabled"), rows


def test_verify_fails_a_drifted_or_missing_rebalance_unit(tmp_path):
    for name in ("strih-nic-irq-rebalance.service", "strih-nic-irq-rebalance.timer"):
        home, path, env = _grade_env(tmp_path / name)
        f = pathlib.Path(env["STRIH_HOUSEKEEPING_ROOT"]) / "etc" / "systemd" / "system" / name
        f.write_text(f.read_text().replace("5min", "1min").replace("Type=oneshot", "Type=simple"))
        r = _run('strih_box_load strih-snv; strih_housekeeping_grade_report "$1" "$2"', str(home), ME, env=env, path_prefix=path)
        rows = [x for x in r.stdout.splitlines() if "(hk-rebalance)" in x]
        assert len(rows) == 1 and rows[0].startswith("FAIL (hk-rebalance) ") and "drifted" in rows[0], (name, rows)


def test_an_inactive_timer_installed_before_this_boot_fails(tmp_path):
    # review round 2: a timer whose file predates the boot should have started with timers.target
    home, path, env = _grade_env(tmp_path)
    f = pathlib.Path(env["STRIH_HOUSEKEEPING_ROOT"]) / "etc" / "systemd" / "system" / "strih-nic-irq-rebalance.timer"
    os.utime(f, (1_000_000_000, 1_000_000_000))
    (pathlib.Path(env["STRIH_HOUSEKEEPING_PROC"]) / "stat").write_text("cpu  1 2 3\nbtime 1700000000\nprocesses 9\n")
    env.update(FAKE_REBALANCE_SHOW=NOT_RUN, FAKE_REBALANCE_TIMER_SHOW="ActiveState=inactive\nSubState=dead")
    r = _run('strih_box_load strih-snv; strih_housekeeping_grade_report "$1" "$2"', str(home), ME, env=env, path_prefix=path)
    rows = [x for x in r.stdout.splitlines() if "(hk-rebalance)" in x]
    assert len(rows) == 1 and rows[0].startswith("FAIL (hk-rebalance) strih-nic-irq-rebalance.timer is enabled but "
                                                 "inactive, installed before this boot"), rows


def test_none_never_reset_fails_a_foreign_service_beside_our_timer(tmp_path):
    root, home, bin_dir, env = _install_env(tmp_path)
    assert _run('strih_box_load strih-snv; strih_housekeeping_install "$1" "$2"', ME, str(home), env=env,
                path_prefix=bin_dir).returncode == 0
    svc = root / "etc" / "systemd" / "system" / "strih-nic-irq-rebalance.service"
    svc.write_text("[Service]\nExecStart=/bin/true\n")
    env.update(_box_with(tmp_path, "none"))
    (tmp_path / "systemctl.log").write_text("")
    r = _run('strih_box_load strih-snv; strih_housekeeping_install "$1" "$2"', ME, str(home), env=env, path_prefix=bin_dir)
    assert r.returncode == 0, r.stderr
    assert svc.exists() and "not ours" in r.stderr
    log = (tmp_path / "systemctl.log").read_text()
    assert "disable --now strih-nic-irq-rebalance.timer" in log and "reset-failed" not in log


# --- the re-place under load after every OBS start (issuecomment-7182637589, design 7182688018) ----------

OBS_TIMER = REPO / "systemd" / "strih-nic-irq-rebalance-obs.timer"
SUDO_CMD = "/usr/bin/systemctl restart --no-block strih-nic-irq-rebalance-obs.timer"


def test_the_obs_start_timer_is_the_lib_text_byte_for_byte():
    r = _run("strih_housekeeping_rebalance_obs_text")
    assert r.returncode == 0, r.stderr
    assert r.stdout == OBS_TIMER.read_text()


def test_the_obs_start_timer_runs_the_same_service_once_180_s_after_it_is_armed():
    text = OBS_TIMER.read_text()
    lines = text.splitlines()
    assert lines[0].startswith("# camera-box issue 1425")
    assert "OnActiveSec=180s" in lines and "Unit=strih-nic-irq-rebalance.service" in lines
    # armed only by the launcher (restart = re-arm): no [Install], never periodic, no catch-up
    assert "[Install]" not in lines
    for banned in ("OnBootSec", "OnUnitActiveSec", "OnUnitInactiveSec", "OnCalendar", "Persistent"):
        assert banned not in text, banned
    assert "strih-snv" not in text


def test_setup_writes_the_obs_start_timer_and_the_one_sudoers_line(tmp_path):
    root, home, bin_dir, env = _install_env(tmp_path)
    r = _run('strih_box_load strih-snv; strih_housekeeping_install "$1" "$2"', ME, str(home), env=env, path_prefix=bin_dir)
    assert r.returncode == 0, r.stderr + r.stdout
    assert (root / "etc" / "systemd" / "system" / "strih-nic-irq-rebalance-obs.timer").read_text() == OBS_TIMER.read_text()
    sudoers = root / "etc" / "sudoers.d" / "strih-nic-irq-rebalance-obs"
    lines = sudoers.read_text().splitlines()
    assert lines[0].startswith("# camera-box issue 1425")
    assert lines[1:] == ["%s ALL=(root) NOPASSWD: %s" % (ME, SUDO_CMD)]
    assert oct(sudoers.stat().st_mode & 0o777) == "0o440"
    assert [x for x in (tmp_path / "sudo.log").read_text().splitlines() if x.startswith("visudo -cf ")], \
        "the sudoers line is checked by visudo before the write"
    # the timer is never started or enabled by setup: only the launcher arms it
    calls = (tmp_path / "systemctl.log").read_text().splitlines()
    assert not [c for c in calls if "rebalance-obs" in c], calls


def test_a_sudoers_line_visudo_refuses_is_never_written(tmp_path):
    root, home, bin_dir, env = _install_env(tmp_path)
    env["FAKE_VISUDO_RC"] = "1"
    r = _run('strih_box_load strih-snv; strih_housekeeping_install "$1" "$2"', ME, str(home), env=env, path_prefix=bin_dir)
    assert r.returncode == 1
    assert not (root / "etc" / "sudoers.d" / "strih-nic-irq-rebalance-obs").exists()
    assert "does not parse" in r.stderr + r.stdout


def _arm(tmp_path, content, timer=True, rc=0):
    bin_dir = tmp_path / "b"
    bin_dir.mkdir()
    log = tmp_path / "arm.log"
    log.write_text("")
    _exe(bin_dir / "sudo", '#!/bin/sh\necho "sudo $*" >> "%s"\nexit %d\n' % (log, rc))
    f = tmp_path / "hk.conf"
    if content is not None:
        f.write_text(content)
    t = tmp_path / "strih-nic-irq-rebalance-obs.timer"
    if timer:
        t.write_text("[Timer]\n")
    r = _run('strih_launcher_irq_rebalance_arm "$1" "$2"', str(f), str(t), sources=(LAUNCHER,), path_prefix=bin_dir)
    assert r.returncode == 0, r.stderr
    return r.stdout, log.read_text().splitlines()


def test_the_launcher_arms_the_re_place_180_s_after_this_obs_start(tmp_path):
    out, calls = _arm(tmp_path, "0\n")
    assert calls == ["sudo -n " + SUDO_CMD]
    assert "re-placed under load 180 s after this OBS start" in out


def test_the_launcher_arms_nothing_without_housekeeping_cpus_or_the_timer(tmp_path):
    for i, (content, timer) in enumerate(((None, True), ("none\n", True), ("", True), ("0\n", False))):
        sub = tmp_path / ("c%d" % i)
        sub.mkdir()
        out, calls = _arm(sub, content, timer=timer)
        assert calls == [] and out == "", (content, timer)


def test_a_refused_sudo_is_one_warn_never_fatal(tmp_path):
    out, calls = _arm(tmp_path, "0\n", rc=1)
    assert calls == ["sudo -n " + SUDO_CMD]
    assert out.startswith("WARN issue 1425: could not arm")


def test_the_launcher_arms_the_re_place_after_its_own_move_before_the_shutdown_watch():
    s = LAUNCHER.read_text()
    place = s.index('strih_launcher_housekeeping_place "${STRIH_HOUSEKEEPING_CPUS_FILE:-/etc/strih-housekeeping-cpus.conf}" "$$"')
    arm = s.index('strih_launcher_irq_rebalance_arm "${STRIH_HOUSEKEEPING_CPUS_FILE:-/etc/strih-housekeeping-cpus.conf}"')
    assert s.count("strih_launcher_irq_rebalance_arm \"") == 1
    assert place < arm < s.index('strih_obs_shutdown_watch "$OBS_PID"')


def _obs_rows(tmp_path, **env_over):
    home, path, env = _grade_env(tmp_path)
    env.update(env_over)
    r = _run('strih_box_load strih-snv; strih_housekeeping_grade_report "$1" "$2"', str(home), ME, env=env, path_prefix=path)
    assert r.returncode == 0, r.stderr
    return [x for x in r.stdout.splitlines() if "(hk-obs-rebalance)" in x], env


def test_verify_passes_a_re_place_that_ran_after_the_current_obs_start(tmp_path):
    rows, env = _obs_rows(tmp_path)
    assert rows == ["PASS (hk-obs-rebalance) the IRQ placement ran 181 s after the current "
                    "OBS start: success (exit 0)"], rows
    assert "sudo -n -l " + SUDO_CMD in pathlib.Path(env["FAKE_SUDO_LOG"]).read_text()


def test_verify_notes_obs_down(tmp_path):
    rows, _ = _obs_rows(tmp_path, FAKE_OBS_SHOW="ActiveState=inactive\nActiveEnterTimestampMonotonic=0")
    assert len(rows) == 1 and rows[0].startswith("NOTE (hk-obs-rebalance) strih-obs.service is not running"), rows


def test_verify_notes_a_re_place_armed_at_this_obs_start_that_has_not_fired_yet(tmp_path):
    for i, sub in enumerate(("waiting", "running")):
        rows, _ = _obs_rows(tmp_path / str(i), FAKE_OBS_SHOW="ActiveState=active\nActiveEnterTimestampMonotonic=400000000",
                            FAKE_OBS_TIMER_SHOW="ActiveState=active\nSubState=%s\nActiveEnterTimestampMonotonic=401000000" % sub)
        assert len(rows) == 1 and rows[0].startswith("NOTE (hk-obs-rebalance) armed at the current OBS start"), rows


def _old_timer_file(env):
    # the timer file predates the OBS start (btime 1700000000 + 400 s): installed before it
    f = pathlib.Path(env["STRIH_HOUSEKEEPING_ROOT"]) / "etc" / "systemd" / "system" / "strih-nic-irq-rebalance-obs.timer"
    os.utime(f, (1_700_000_100, 1_700_000_100))
    (pathlib.Path(env["STRIH_HOUSEKEEPING_PROC"]) / "stat").write_text("cpu  1 2 3\nbtime 1700000000\nprocesses 9\n")


def test_verify_fails_an_obs_start_whose_re_place_was_never_armed(tmp_path):
    # the run at 301 s predates the OBS start at 400 s, and the timer was armed by an EARLIER start (elapsed)
    home, path, env = _grade_env(tmp_path)
    _old_timer_file(env)
    env.update(FAKE_OBS_SHOW="ActiveState=active\nActiveEnterTimestampMonotonic=400000000",
               FAKE_OBS_TIMER_SHOW="ActiveState=active\nSubState=elapsed\nActiveEnterTimestampMonotonic=100000000")
    r = _run('strih_box_load strih-snv; strih_housekeeping_grade_report "$1" "$2"', str(home), ME, env=env, path_prefix=path)
    rows = [x for x in r.stdout.splitlines() if "(hk-obs-rebalance)" in x]
    assert len(rows) == 1 and rows[0].startswith("FAIL (hk-obs-rebalance) strih-obs.service started at 400 s but the "
                                                 "re-place was never armed"), rows


def test_verify_fails_a_failed_re_place_after_the_obs_start(tmp_path):
    rows, _ = _obs_rows(tmp_path, FAKE_REBALANCE_SHOW="ExecMainStartTimestampMonotonic=301204512\nResult=exit-code\nExecMainStatus=1")
    assert len(rows) == 1 and rows[0].startswith("FAIL (hk-obs-rebalance) the re-place after the current OBS start "
                                                 "failed: exit-code (exit 1)"), rows


def test_verify_fails_a_drifted_timer_or_a_sudo_rule_that_does_not_allow_the_arm(tmp_path):
    home, path, env = _grade_env(tmp_path / "drift")
    f = pathlib.Path(env["STRIH_HOUSEKEEPING_ROOT"]) / "etc" / "systemd" / "system" / "strih-nic-irq-rebalance-obs.timer"
    f.write_text(f.read_text().replace("180s", "30s"))
    r = _run('strih_box_load strih-snv; strih_housekeeping_grade_report "$1" "$2"', str(home), ME, env=env, path_prefix=path)
    rows = [x for x in r.stdout.splitlines() if "(hk-obs-rebalance)" in x]
    assert len(rows) == 1 and rows[0].startswith("FAIL (hk-obs-rebalance) ") and "drifted" in rows[0], rows
    rows, _ = _obs_rows(tmp_path / "sudo", FAKE_SUDO_RC="1")
    assert len(rows) == 1 and rows[0].startswith("FAIL (hk-obs-rebalance) sudo does not allow"), rows


def test_verify_fails_an_unreadable_obs_start(tmp_path):
    rows, _ = _obs_rows(tmp_path, FAKE_OBS_SHOW="ActiveState=active\nActiveEnterTimestampMonotonic=12x")
    assert len(rows) == 1 and rows[0].startswith("FAIL (hk-obs-rebalance) cannot read"), rows


def test_verify_notes_a_timer_installed_after_the_current_obs_start(tmp_path):
    # review round 1: setup on a running OBS armed nothing for that start; the next start is graded
    home, path, env = _grade_env(tmp_path)
    # the OBS start = btime 1700000000 + 400 s; the timer file was written now, long after it
    (pathlib.Path(env["STRIH_HOUSEKEEPING_PROC"]) / "stat").write_text("cpu  1 2 3\nbtime 1700000000\nprocesses 9\n")
    env["FAKE_OBS_SHOW"] = "ActiveState=active\nActiveEnterTimestampMonotonic=400000000"
    r = _run('strih_box_load strih-snv; strih_housekeeping_grade_report "$1" "$2"', str(home), ME, env=env, path_prefix=path)
    rows = [x for x in r.stdout.splitlines() if "(hk-obs-rebalance)" in x]
    assert len(rows) == 1 and rows[0].startswith("NOTE (hk-obs-rebalance) strih-nic-irq-rebalance-obs.timer was "
                                                 "installed after the current OBS start"), rows


def test_verify_notes_a_placement_still_running(tmp_path):
    rows, _ = _obs_rows(tmp_path, FAKE_REBALANCE_SHOW="ExecMainStartTimestampMonotonic=301204512\nResult=exit-code\n"
                                                      "ExecMainStatus=1\nActiveState=activating")
    assert rows == ["NOTE (hk-obs-rebalance) the IRQ placement is running now (181 s after the current OBS start)"], rows


def test_verify_fails_a_timer_that_fired_after_the_obs_start_without_the_service(tmp_path):
    home, path, env = _grade_env(tmp_path)
    _old_timer_file(env)
    env.update(FAKE_OBS_SHOW="ActiveState=active\nActiveEnterTimestampMonotonic=400000000",
               FAKE_OBS_TIMER_SHOW="ActiveState=active\nSubState=elapsed\nActiveEnterTimestampMonotonic=401000000")
    r = _run('strih_box_load strih-snv; strih_housekeeping_grade_report "$1" "$2"', str(home), ME, env=env, path_prefix=path)
    rows = [x for x in r.stdout.splitlines() if "(hk-obs-rebalance)" in x]
    assert len(rows) == 1 and rows[0].startswith("FAIL (hk-obs-rebalance) strih-nic-irq-rebalance-obs.timer fired after "
                                                 "the current OBS start but strih-nic-irq-rebalance.service did not run"), rows


def test_verify_as_root_asks_sudo_for_the_operator(tmp_path):
    rows, env = _obs_rows(tmp_path, STRIH_SESSION_APPS_EUID="0")
    assert "sudo -n -U %s -l %s" % (ME, SUDO_CMD) in pathlib.Path(env["FAKE_SUDO_LOG"]).read_text()


# --- per-queue packet weight (design 7228337095, 27.11.2026) ---------------------------------------------
# strih-snv 22:2x CET: Q0 carried 97.5k pkt/s but raised only 13.4k IRQ/s (NAPI polling under load), so the
# IRQ-rate greedy stacked it with other queues (cpu3 50.8 % softirq). IRQ 134+i = Queue[i], 142 = link.
LIVE_RATES_2711 = {134: 13431, 135: 268, 136: 517, 137: 252, 138: 23626, 139: 11402, 140: 64, 141: 12054, 142: 0}
LIVE_QUEUE_PKTS_2711 = [(97524, 15), (187, 201), (5192, 290), (19, 313), (30711, 302), (12041, 3), (24, 41),
                        (6069, 8221)]


def _queue_stats(pkts, scale):
    return "".join("     Queue[%d] InPackets: %d\n     Queue[%d] OutPackets: %d\n" % (i, a * scale, i, b * scale)
                   for i, (a, b) in enumerate(pkts))


def _sampled_with_queues(tmp_path, rates, pkts, sample_s="2", aff=None, extra_env=None):
    sysr, irq_dir, bin_dir, env = _pcie_box(tmp_path, combined=2, irqs=sorted(rates))
    for n, a in (aff or {}).items():
        (irq_dir / str(n) / "smp_affinity_list").write_text(a + "\n")
    env.update(extra_env or {})
    (tmp_path / "interrupts").write_text(_interrupts(rates, 1))
    (tmp_path / "interrupts.after").write_text(_interrupts(rates, 1 + int(sample_s)))
    (tmp_path / "stats").write_text(_queue_stats(pkts, 1))
    (tmp_path / "stats.after").write_text(_queue_stats(pkts, 1 + int(sample_s)))
    _exe(bin_dir / "sleep", SWAP_SLEEP)
    (tmp_path / "sleep.log").write_text("")
    env.update({"PROC_INTERRUPTS": str(tmp_path / "interrupts"), "IRQ_RATE_SAMPLE_S": sample_s,
                "FAKE_ETHTOOL_STATS": str(tmp_path / "stats"),
                "FAKE_SLEEP_LOG": str(tmp_path / "sleep.log"),
                "FAKE_SLEEP_SWAP": "%s:%s %s:%s" % (tmp_path / "interrupts.after", tmp_path / "interrupts",
                                                    tmp_path / "stats.after", tmp_path / "stats")})
    return _render_and_run(tmp_path, sysr, irq_dir, bin_dir, env), irq_dir


def test_a_queue_busy_in_napi_polling_is_weighed_by_its_packets_and_gets_a_cpu_alone(tmp_path):
    r, irq_dir = _sampled_with_queues(tmp_path, LIVE_RATES_2711, LIVE_QUEUE_PKTS_2711)
    assert r.returncode == 0, r.stderr + r.stdout
    irqs = sorted(LIVE_RATES_2711)
    got = dict(zip(irqs, _aff(irq_dir, irqs)))
    assert got[134] == "0"
    assert [n for n in irqs if got[n] == "0"] == [134]
    assert "weight: per-queue packets (ethtool -S, 8 queues -> IRQs 134-141, the rest by IRQ rate)" in r.stdout
    assert "IRQ 134 (msi enp7s0, iface enp7s0): 97539 pkt/s -> cpu 0 (was 0-15)" in r.stdout


def test_without_per_queue_stats_the_weight_stays_the_irq_rate(tmp_path):
    r, irq_dir = _sampled(tmp_path, LIVE_RATES)
    assert r.returncode == 0, r.stderr + r.stdout
    assert "weight: IRQ rate (no per-queue packet stats from ethtool -S)" in r.stdout


def test_more_queues_than_irqs_keeps_the_irq_rate_weight(tmp_path):
    rates = {134: 30000, 135: 100}
    r, irq_dir = _sampled_with_queues(tmp_path, rates, [(5, 0), (6, 0), (90000, 0)])
    assert r.returncode == 0, r.stderr + r.stdout
    assert "weight: IRQ rate (ethtool -S lists 3 queues for 2 IRQs: the queue<->vector order is unknown)" in r.stdout
    assert _aff(irq_dir, (134, 135)) == ["0", "1"]


# --- the periodic skew check (design 7235012847, 28.11.2026) ---------------------------------------------
# strih-snv: the map placed at 02:49 went stale after the E2E / measurement flow changes (cpu3 60.8 %soft);
# the check moves IRQs only when the current map's busiest CPU is over the target's by more than the %.
BALANCED_2711 = {134: "0", 135: "1", 136: "1", 137: "1", 138: "1", 139: "1", 140: "1", 141: "1", 142: "1"}


def test_the_skew_check_keeps_a_balanced_map_and_moves_nothing(tmp_path):
    r, irq_dir = _sampled_with_queues(tmp_path, LIVE_RATES_2711, LIVE_QUEUE_PKTS_2711, aff=BALANCED_2711,
                                      extra_env={"IRQ_SKEW_PCT": "25"})
    assert r.returncode == 0, r.stderr + r.stdout
    irqs = sorted(LIVE_RATES_2711)
    assert dict(zip(irqs, _aff(irq_dir, irqs))) == BALANCED_2711
    assert "within 25 % -- kept, nothing moved" in r.stdout, r.stdout
    assert "-> cpu" not in r.stdout, r.stdout


def test_the_skew_check_re_places_a_map_whose_busiest_cpu_is_over_the_target(tmp_path):
    stacked = {n: "1" for n in LIVE_RATES_2711}   # Q0 stacked with every other queue on cpu 1
    r, irq_dir = _sampled_with_queues(tmp_path, LIVE_RATES_2711, LIVE_QUEUE_PKTS_2711, aff=stacked,
                                      extra_env={"IRQ_SKEW_PCT": "25"})
    assert r.returncode == 0, r.stderr + r.stdout
    assert "over 25 % -- re-placing" in r.stdout, r.stdout
    irqs = sorted(LIVE_RATES_2711)
    got = dict(zip(irqs, _aff(irq_dir, irqs)))
    assert [n for n in irqs if got[n] == "0"] == [134], got


def test_the_skew_check_always_places_an_irq_off_the_housekeeping_cpus(tmp_path):
    aff = {**BALANCED_2711, 141: "0-15"}
    r, irq_dir = _sampled_with_queues(tmp_path, LIVE_RATES_2711, LIVE_QUEUE_PKTS_2711, aff=aff,
                                      extra_env={"IRQ_SKEW_PCT": "25"})
    assert r.returncode == 0, r.stderr + r.stdout
    assert "skew check: IRQ(s) 141 not on one housekeeping cpu -- re-placing" in r.stdout, r.stdout
    assert _aff(irq_dir, (141,)) != ["0-15"]


def test_the_skew_check_refuses_a_percent_that_is_not_a_whole_number(tmp_path):
    r, _ = _sampled_with_queues(tmp_path, LIVE_RATES_2711, LIVE_QUEUE_PKTS_2711, aff=BALANCED_2711,
                                extra_env={"IRQ_SKEW_PCT": "25%"})
    assert r.returncode == 1
    assert "IRQ_SKEW_PCT '25%' is not a whole percent" in r.stderr, r.stderr


CHECK_SERVICE = REPO / "systemd" / "strih-nic-irq-rebalance-check.service"
CHECK_TIMER = REPO / "systemd" / "strih-nic-irq-rebalance-check.timer"


def test_the_checked_in_check_units_are_what_the_lib_renders():
    assert _run("strih_housekeeping_rebalance_check_text").stdout == CHECK_SERVICE.read_text()
    assert _run("strih_housekeeping_rebalance_checktimer_text").stdout == CHECK_TIMER.read_text()
    assert "Environment=IRQ_SKEW_PCT=25\n" in CHECK_SERVICE.read_text()
    assert "OnUnitActiveSec=5min\n" in CHECK_TIMER.read_text()


def test_setup_installs_the_check_units(tmp_path):
    root, home, bin_dir, env = _install_env(tmp_path)
    r = _run('strih_box_load strih-snv; strih_housekeeping_install "$1" "$2"', ME, str(home), env=env, path_prefix=bin_dir)
    assert r.returncode == 0, r.stderr + r.stdout
    unitdir = root / "etc" / "systemd" / "system"
    assert (unitdir / "strih-nic-irq-rebalance-check.service").read_text() == CHECK_SERVICE.read_text()
    assert (unitdir / "strih-nic-irq-rebalance-check.timer").read_text() == CHECK_TIMER.read_text()
    assert "the IRQ balance is checked every 5 min" in r.stdout


def _check_rows(tmp_path, **env_over):
    home, path, env = _grade_env(tmp_path)
    env.update(env_over)
    r = _run('strih_box_load strih-snv; strih_housekeeping_grade_report "$1" "$2"', str(home), ME, env=env, path_prefix=path)
    return [x for x in r.stdout.splitlines() if "(hk-rebalance-check)" in x], env


def test_verify_passes_a_check_that_ran_successfully(tmp_path):
    rows, _ = _check_rows(tmp_path)
    assert len(rows) == 1 and rows[0].startswith("PASS (hk-rebalance-check) strih-nic-irq-rebalance-check.timer active; "
                                                 "the last balance check: success"), rows


def test_verify_notes_a_check_not_run_yet_and_fails_a_failed_one(tmp_path):
    rows, _ = _check_rows(tmp_path / "a", FAKE_CHECK_SHOW="ExecMainStartTimestampMonotonic=0\nResult=success\nExecMainStatus=0")
    assert rows == ["NOTE (hk-rebalance-check) strih-nic-irq-rebalance-check.timer active; the first check has not run "
                    "yet this boot (10 min after boot, then every 5 min)"], rows
    rows, _ = _check_rows(tmp_path / "b", FAKE_CHECK_SHOW="ExecMainStartTimestampMonotonic=900\nResult=exit-code\nExecMainStatus=1")
    assert rows == ["FAIL (hk-rebalance-check) the last balance check failed: exit-code (exit 1) -- journalctl -b -u "
                    "strih-nic-irq-rebalance-check.service"], rows


def test_verify_fails_a_check_timer_that_is_not_running(tmp_path):
    home, path, env = _grade_env(tmp_path)
    pathlib.Path(env["FAKE_SYSTEMCTL_ENABLED"] + ".active").write_text("")
    r = _run('strih_box_load strih-snv; strih_housekeeping_grade_report "$1" "$2"', str(home), ME, env=env, path_prefix=path)
    rows = [x for x in r.stdout.splitlines() if "(hk-rebalance-check)" in x]
    assert rows == ["FAIL (hk-rebalance-check) strih-nic-irq-rebalance-check.timer is not enabled + active -- systemctl "
                    "enable --now strih-nic-irq-rebalance-check.timer (or re-run setup-strih.sh step 11b)"], rows


def test_verify_fails_a_drifted_check_unit(tmp_path):
    home, path, env = _grade_env(tmp_path)
    f = pathlib.Path(env["STRIH_HOUSEKEEPING_ROOT"]) / "etc" / "systemd" / "system" / "strih-nic-irq-rebalance-check.service"
    f.write_text(f.read_text().replace("IRQ_SKEW_PCT=25", "IRQ_SKEW_PCT=5"))
    r = _run('strih_box_load strih-snv; strih_housekeeping_grade_report "$1" "$2"', str(home), ME, env=env, path_prefix=path)
    assert "FAIL (hk-rebalance-check) " + str(f) + " missing or drifted -- re-run setup-strih.sh step 11b" in r.stdout, r.stdout


def test_the_check_timer_first_runs_relative_to_its_own_start_not_to_boot():
    # strih-snv 28.11.2026 08:55: step 11b starts the check timer BEFORE it installs the new IRQ script; with
    # OnBootSec=10min an already-elapsed boot offset fires at once, so the first check ran the OLD script.
    # OnActiveSec counts from the timer's start: at boot = 10 min after boot, from setup = 10 min after setup.
    t = CHECK_TIMER.read_text()
    assert "OnActiveSec=10min\n" in t, t
    assert "OnBootSec" not in t, t


# --- issue 1569: the task-CPU pins (intercom-hub, nvidia-powerd, logind, dbus; affinity only) --------------

def _pin_dropin(root, unit):
    return root / "etc" / "systemd" / "system" / (unit + ".d") / "50-camera-box-housekeeping.conf"


def _fake_taskset(bin_dir, rc=0):
    _exe(bin_dir / "taskset", '#!/bin/sh\necho "taskset $*" >> "$FAKE_SYSTEMCTL_LOG"\nexit %d\n' % rc)


def test_the_pin_units_get_cpu_affinity_only_no_nice_and_are_never_restarted(tmp_path):
    root, home, bin_dir, env = _install_env(tmp_path)
    env["FAKE_ACTIVE"] += " " + " ".join(PIN_UNITS)
    r = _run('strih_box_load strih-snv; strih_housekeeping_install "$1" "$2"', ME, str(home), env=env, path_prefix=bin_dir)
    assert r.returncode == 0, r.stderr + r.stdout
    for u in PIN_UNITS:
        t = _pin_dropin(root, u).read_text().splitlines()
        # intercom's issue 92: the hub on its own fact (0-1), the others on the task CPU
        want = "CPUAffinity=0-1" if u == "intercom-hub.service" else "CPUAffinity=0"
        assert t[0].startswith("# camera-box issue 1425") and t[1:] == ["[Service]", want], (u, t)
    calls = (tmp_path / "systemctl.log").read_text().splitlines()
    assert not [c for c in calls if any(u in c for u in PIN_UNITS) and ("restart" in c or "start" in c)], calls
    # the four drop-ins share ONE reload after the restart-class system units' own reloads
    assert calls.count("daemon-reload") == 5, calls


def test_a_running_pin_unit_is_moved_in_place_every_pid_of_its_cgroup(tmp_path):
    root, home, bin_dir, env = _install_env(tmp_path)
    _fake_taskset(bin_dir)
    cg = tmp_path / "cgroup"
    (cg / "system.slice" / "dbus.service").mkdir(parents=True)
    (cg / "system.slice" / "dbus.service" / "cgroup.procs").write_text("2134\n2140\n")
    env.update({"STRIH_HOUSEKEEPING_CGROUP": str(cg), "FAKE_CG_dbus_service": "/system.slice/dbus.service"})
    r = _run('strih_box_load strih-snv; strih_housekeeping_install "$1" "$2"', ME, str(home), env=env, path_prefix=bin_dir)
    assert r.returncode == 0, r.stderr + r.stdout
    calls = (tmp_path / "systemctl.log").read_text().splitlines()
    assert "taskset -a -cp 0 2134" in calls and "taskset -a -cp 0 2140" in calls, calls
    assert calls.index("taskset -a -cp 0 2134") > len(calls) - 1 - calls[::-1].index("daemon-reload"), calls
    assert not [c for c in calls if "dbus.service" in c and "restart" in c], calls
    assert "dbus.service drop-in changed -- 2 running process(es) moved onto CPU 0 in place (never restarted)" in r.stdout
    assert "intercom-hub.service is not running -- it starts on CPU 0-1" in r.stdout
    # a second run with the drop-ins in place moves nothing
    (tmp_path / "systemctl.log").write_text("")
    r = _run('strih_box_load strih-snv; strih_housekeeping_install "$1" "$2"', ME, str(home), env=env, path_prefix=bin_dir)
    assert r.returncode == 0 and "taskset" not in (tmp_path / "systemctl.log").read_text()


def test_a_failed_move_is_one_warn_and_a_pid_gone_meanwhile_is_no_failure(tmp_path):
    root, home, bin_dir, env = _install_env(tmp_path)
    _fake_taskset(bin_dir, rc=1)
    cg = tmp_path / "cgroup"
    (cg / "system.slice" / "intercom-hub.service").mkdir(parents=True)
    (cg / "system.slice" / "intercom-hub.service" / "cgroup.procs").write_text("602186\n602190\n")
    proc = tmp_path / "proc"
    (proc / "602186").mkdir(parents=True)   # still alive; 602190 exited between the read and the move
    env.update({"STRIH_HOUSEKEEPING_CGROUP": str(cg), "STRIH_HOUSEKEEPING_PROC": str(proc),
                "FAKE_CG_intercom_hub_service": "/system.slice/intercom-hub.service"})
    r = _run('strih_box_load strih-snv; strih_housekeeping_install "$1" "$2"', ME, str(home), env=env, path_prefix=bin_dir)
    assert r.returncode == 0, r.stderr + r.stdout
    assert ("WARN: intercom-hub.service: taskset -a -cp 0-1 failed for pid(s) 602186 -- they keep their CPUs until "
            "the unit's next start; verify item 16 FAILs it") in r.stdout
    assert "602190" not in r.stdout


def test_the_hand_drop_in_of_1_12_is_removed_and_a_foreign_one_is_kept(tmp_path):
    root, home, bin_dir, env = _install_env(tmp_path)
    d = root / "etc" / "systemd" / "system" / "intercom-hub.service.d"
    d.mkdir(parents=True)
    hand = d / "60-camera-box-cpu.conf"
    hand.write_text("# camera-box issue 1569 (1.12.2026): the hub on the housekeeping task CPU 0, off the OBS "
                    "CPUs 4-15 and the NIC IRQ CPUs 1-3 (dstack#526).\n[Service]\nCPUAffinity=0\n")
    body = 'strih_box_load strih-snv; strih_housekeeping_install "$1" "$2"'
    r = _run(body, ME, str(home), env=env, path_prefix=bin_dir)
    assert r.returncode == 0, r.stderr + r.stdout
    assert not hand.exists() and "removed the 1.12.2026 hand drop-in" in r.stdout
    # a file of that name without the hand header is not ours: left alone, and nothing reloads for it
    hand.write_text("[Service]\nCPUAffinity=0-15\n")
    (tmp_path / "systemctl.log").write_text("")
    r = _run(body, ME, str(home), env=env, path_prefix=bin_dir)
    assert r.returncode == 0 and hand.exists()
    assert "daemon-reload" not in (tmp_path / "systemctl.log").read_text()


def test_a_none_box_removes_our_pin_drop_ins_and_keeps_a_foreign_one(tmp_path):
    root, home, bin_dir, env = _install_env(tmp_path)
    assert _run('strih_box_load strih-snv; strih_housekeeping_install "$1" "$2"', ME, str(home), env=env,
                path_prefix=bin_dir).returncode == 0
    _pin_dropin(root, "dbus.service").write_text("[Service]\nCPUAffinity=0\n")   # someone else's now
    env.update(_box_with(tmp_path, "none"))
    r = _run('strih_box_load strih-snv; strih_housekeeping_install "$1" "$2"', ME, str(home), env=env, path_prefix=bin_dir)
    assert r.returncode == 0, r.stderr
    for u in PIN_UNITS:
        assert _pin_dropin(root, u).exists() == (u == "dbus.service"), u
    assert "not ours" in r.stderr


def test_a_placed_box_passes_every_pin_row(tmp_path):
    out = _grade(tmp_path)
    for i, u in enumerate(PIN_UNITS):
        assert "PASS (hk-pin) %s: pid %d runs on CPUs 0" % (u, 4004 + i) in out, out


def test_a_pin_unit_off_the_task_cpu_or_a_drifted_drop_in_fails(tmp_path):
    home, path, env = _grade_env(tmp_path)
    proc = pathlib.Path(env["STRIH_HOUSEKEEPING_PROC"])
    (proc / "4007" / "status").write_text("Name:\tx\nCpus_allowed_list:\t0-15\n")   # dbus floating again
    root = pathlib.Path(env["STRIH_HOUSEKEEPING_ROOT"])
    _pin_dropin(root, "systemd-logind.service").write_text("[Service]\nCPUAffinity=0\nNice=10\n")
    r = _run('strih_box_load strih-snv; strih_housekeeping_grade_report "$1" "$2"', str(home), ME, env=env, path_prefix=path)
    assert r.returncode == 0, r.stderr
    assert "FAIL (hk-pin) dbus.service: pid 4007 runs on CPUs 0-15, want 0" in r.stdout, r.stdout
    assert "FAIL (hk-pin) systemd-logind.service: " in r.stdout and "missing or drifted" in r.stdout
    assert "PASS (hk-pin) intercom-hub.service: pid 4004 runs on CPUs 0" in r.stdout


def test_a_pin_unit_not_running_is_a_note_and_the_hand_drop_in_fails(tmp_path):
    home, path, env = _grade_env(tmp_path, running=False)
    root = pathlib.Path(env["STRIH_HOUSEKEEPING_ROOT"])
    d = root / "etc" / "systemd" / "system" / "intercom-hub.service.d"
    (d / "60-camera-box-cpu.conf").write_text("# camera-box issue 1569 (1.12.2026): the hub on the housekeeping "
                                              "task CPU 0\n[Service]\nCPUAffinity=0\n")
    r = _run('strih_box_load strih-snv; strih_housekeeping_grade_report "$1" "$2"', str(home), ME, env=env, path_prefix=path)
    assert r.returncode == 0, r.stderr
    assert "NOTE (hk-pin) nvidia-powerd.service: not running (MainPID '0') -- it starts on CPU 0" in r.stdout, r.stdout
    # issue 1602: a box the machine service is not installed on yet: a note, never a FAIL
    assert "NOTE (hk-pin) mediabox-status.service: not running (MainPID '0') -- it starts on CPU 0" in r.stdout, r.stdout
    assert "FAIL (hk-pin) mediabox-status.service" not in r.stdout, r.stdout
    assert "FAIL (hk-pin) " in r.stdout and "the 1.12.2026 hand drop-in is still there" in r.stdout


def test_the_stream_role_pins_no_intercom_hub_1425(tmp_path):
    # issue 1425 / 1439: the stream role runs no intercom hub (setup step 13 moves the whole
    # intercom-hub.service.d aside). Step 11b wrote the hub's pin drop-in on stream-snv anyway, step 13
    # moved it aside again, and verify-strih FAILed `(hk-pin) intercom-hub.service ... missing` after
    # every deploy (8.12.2026, obs v0.4.80 to stream-snv). The hub pin belongs to the strih role only.
    root, home, bin_dir, env = _install_env(tmp_path)
    # issue 1553: the stream role also keeps programs off the network card's core, read from the box's CPU topology
    cpus = root / "sys" / "devices" / "system" / "cpu"
    for c, sib in {0: "0-1", 1: "0-1", **{c: str(c) for c in range(12, 20)}}.items():  # stream-snv's housekeeping CPUs
        (cpus / f"cpu{c}" / "topology").mkdir(parents=True)
        (cpus / f"cpu{c}" / "topology" / "thread_siblings_list").write_text(sib + "\n")
    (cpus / "online").write_text("0-19\n")
    r = _run('strih_box_load stream-snv; strih_housekeeping_install "$1" "$2"', ME, str(home), env=env,
             path_prefix=bin_dir, real_boxes=True)
    assert r.returncode == 0, r.stderr + r.stdout
    assert not _pin_dropin(root, "intercom-hub.service").exists(), r.stdout
    for u in PIN_UNITS[1:]:
        assert _pin_dropin(root, u).exists(), u
    rows = _run('strih_box_load stream-snv; strih_housekeeping_pin_rows 0-1,12-19', env=env, path_prefix=bin_dir,
                real_boxes=True)
    assert "(hk-pin) intercom-hub.service" not in rows.stdout, rows.stdout
    assert "(hk-pin) dbus.service" in rows.stdout, rows.stdout
