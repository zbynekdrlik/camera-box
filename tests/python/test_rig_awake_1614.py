"""Issue 1614 (owner, 16.12.2026): no rig box may sleep or save power. scripts/rig-awake.sh on a fake /sys:
`apply` switches every saving off, `check` names what can still sleep. 16.12.2026 every camera ran the governor
`performance` and still idled its capture core at 700 MHz in C6-C10: the governor alone proves nothing."""
import pathlib
import subprocess

import pytest

REPO = pathlib.Path(__file__).resolve().parents[2]
SCRIPT = REPO / "scripts" / "rig-awake.sh"
CPUFREQ = {"scaling_governor": "performance", "energy_performance_preference": "balance_performance",
           "scaling_min_freq": "700000", "scaling_max_freq": "3400000", "cpuinfo_max_freq": "3600000"}
STATES = [("POLL", 0), ("C1E", 2), ("C6", 220), ("C10", 660)]
CAP = 0x40  # the first capability (power management), the PCIe one follows at 0x80


def _config(aspm, kind=0):
    c = bytearray(256)
    c[0x34], c[CAP], c[CAP + 1] = CAP, 1, 0x80
    c[0x80], c[0x82], c[0x90] = 0x10, kind << 4, 0x40 | aspm  # 0x40 = common clock: it has to survive
    return bytes(c)


def _w(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(value) if isinstance(value, bytes) else path.write_text(value + "\n")


@pytest.fixture
def sysfs(tmp_path):
    s = tmp_path / "sys"
    for c in range(2):
        for k, v in CPUFREQ.items():
            _w(s / f"devices/system/cpu/cpu{c}/cpufreq/{k}", v)
        for i, (name, lat) in enumerate(STATES):
            d = s / f"devices/system/cpu/cpu{c}/cpuidle/state{i}"
            _w(d / "name", name), _w(d / "latency", str(lat)), _w(d / "disable", "0")
    _w(s / "module/usbcore/parameters/autosuspend", "2")
    _w(s / "module/snd_hda_intel/parameters/power_save", "1")
    _w(s / "module/pcie_aspm/parameters/policy", "[default] performance powersave")
    _w(s / "bus/usb/devices/1-1/power/control", "auto")
    for name, cls, aspm in (("0000:00:1c.0", "0x060400", 3), ("0000:01:00.0", "0x020000", 2)):
        d = s / "bus/pci/devices" / name
        _w(d / "config", _config(aspm, 4 if cls.startswith("0x0604") else 0)), _w(d / "class", cls)
        _w(d / "power/control", "auto")
    for h, supported in ((0, "0"), (1, "1")):
        d = s / f"class/scsi_host/host{h}"
        _w(d / "link_power_management_supported", supported)
        _w(d / "link_power_management_policy", "med_power_with_dipm")
    _w(s / "class/drm/card0/gt/gt0/rps_min_freq_mhz", "200"), _w(s / "class/drm/card0/gt/gt0/rps_max_freq_mhz", "1000")
    _w(s / "class/drm/card1/device/power_dpm_force_performance_level", "auto")
    (s / "class/net/wlan0/phy80211").mkdir(parents=True)
    _w(tmp_path / "bin/iw", '#!/bin/bash\nif [ "$3" = set ]; then echo "$5" >"${0}.state"; '
       'else echo "Power save: $(cat "${0}.state" 2>/dev/null || echo on)"; fi')
    (tmp_path / "bin/iw").chmod(0o755)
    _w(s / "class/nvme/nvme0/power/pm_qos_latency_tolerance_us", "100000")
    return s


def _run(sysfs, verb, conf=None):
    return subprocess.run(["bash", str(SCRIPT), verb], capture_output=True, text=True, timeout=60,
                          env={"PATH": f"{sysfs.parent}/bin:/usr/bin:/bin", "RIG_AWAKE_SYS": str(sysfs),
                               "RIG_AWAKE_CPUINFO": str(sysfs.parent / "cpuinfo"),
                               "RIG_AWAKE_CONF": str(conf or sysfs.parent / "no-rig-awake.conf")})


def test_the_check_names_every_saving_a_box_comes_with(sysfs):
    r = _run(sysfs, "check")
    assert r.returncode == 1
    for what in ("energy preference", "lowest CPU clock is below the maximum on 2 core(s)",
                 "a CPU idle state is allowed in 6 place(s)", "USB autosuspend", "USB power control", "PCI power control",
                 "(ASPM) is on in 2 device(s)", "SATA link power management", "NVMe", "HDA audio", "Intel graphics minimum clock", "AMD graphics",
                 "Wi-Fi power saving of wlan0"):
        assert what in r.stdout, (what, r.stdout)
    assert "the CPU governor" not in r.stdout, "performance was set, and the cores slept all the same"


def test_apply_switches_everything_off(sysfs):
    r = _run(sysfs, "apply")
    assert r.returncode == 0 and "rig-awake: OK nothing can sleep" in r.stdout, r.stdout + r.stderr
    cpu = sysfs / "devices/system/cpu/cpu1"
    assert (cpu / "cpufreq/scaling_min_freq").read_text() == (cpu / "cpufreq/scaling_max_freq").read_text() == "3600000\n"
    off = [(cpu / f"cpuidle/state{i}/disable").read_text().strip() for i in range(4)]
    assert off == ["0", "1", "1", "1"], "C1E and everything deeper is off (owner 16.12.2026)"
    assert _run(sysfs, "check").returncode == 0


def test_apply_clears_only_the_aspm_bits_of_the_link_register(sysfs):
    assert _run(sysfs, "apply").returncode == 0
    for name, kind in (("0000:00:1c.0", 4), ("0000:01:00.0", 0)):
        assert (sysfs / "bus/pci/devices" / name / "config").read_bytes() == _config(0, kind), name


def test_a_port_without_link_power_management_is_not_asked_for_it(sysfs):
    assert _run(sysfs, "apply").returncode == 0
    h = sysfs / "class/scsi_host"
    assert (h / "host0/link_power_management_policy").read_text() == "med_power_with_dipm\n"
    assert (h / "host1/link_power_management_policy").read_text() == "max_performance\n"


@pytest.mark.parametrize("path,value,what", [
    ("devices/system/cpu/cpu1/cpuidle/state3/disable", "0", "C10"),
    ("devices/system/cpu/cpu0/cpufreq/scaling_governor", "schedutil", "governor"),
    ("devices/system/cpu/cpu0/cpufreq/scaling_min_freq", "700000", "700000 of 3600000"),
    ("devices/system/cpu/cpu0/cpuidle/state1/disable", "0", "C1E"),
    ("devices/system/cpu/cpu0/cpuidle/state2/name", "", "cannot be read"),
    ("bus/pci/devices/0000:01:00.0/config", _config(1), "ASPM"),
])
def test_one_saving_that_comes_back_fails_the_check(sysfs, path, value, what):
    assert _run(sysfs, "apply").returncode == 0
    _w(sysfs / path, value)
    r = _run(sysfs, "check")
    assert r.returncode == 1 and what in r.stdout and r.stdout.count("FAIL") == 1, r.stdout


def test_links_a_login_may_not_read_are_said_to_be_unread(sysfs):
    assert _run(sysfs, "apply").returncode == 0
    for d in (sysfs / "bus/pci/devices").iterdir():
        (d / "config").write_bytes((d / "config").read_bytes()[:64])
    r = _run(sysfs, "check")
    assert r.returncode == 0 and "PCIe links only by the boot run" in r.stdout


def test_a_box_whose_firmware_runs_the_clocks_has_nothing_to_check_there(tmp_path):
    (tmp_path / "sys").mkdir()
    r = _run(tmp_path / "sys", "check")
    assert r.returncode == 0 and "0 core clocks" in r.stdout


def test_the_boot_run_is_graded_by_systemd():
    unit = (REPO / "systemd/rig-awake.service").read_text().splitlines()
    assert "ExecStart=/usr/local/sbin/rig-awake apply" in unit and "RemainAfterExit=yes" in unit
    assert "WantedBy=multi-user.target" in unit


def test_the_boot_run_waits_for_nothing_that_starts_after_the_boot_target():
    """stream-pp, 16.12.2026: cpu-performance.service is ordered after multi-user.target, which wants rig-awake:
    systemd broke the ordering cycle by deleting rig-awake's start, and the rebooted box slept again."""
    unit = (REPO / "systemd/rig-awake.service").read_text().splitlines()
    after = " ".join(ln.partition("=")[2] for ln in unit if ln.startswith(("After=", "Wants=", "Requires="))).split()
    assert after, "it waits for the modules and the device scan"
    for name in after:
        assert name.startswith("systemd-"), f"{name}: only an early boot unit cannot close a cycle"


def test_the_plain_halt_stays_like_a_bios_with_c_states_off(sysfs):
    """A BIOS with C-states disabled leaves the plain halt (C1) and nothing else. Measured on strih-snv, 16.12.2026, two
    threads per core: no C-state at all doubled the intercom's bad seconds (7.7 / 6.3 a minute against 4.0 / 3.0), because
    an idle thread then busy-waits and takes part of its core from the other one."""
    s = sysfs
    for c in (0, 1):
        (s / f"devices/system/cpu/cpu{c}/cpuidle/state1/name").write_text("C1\n")
        (s / f"devices/system/cpu/cpu{c}/cpuidle/state1/disable").write_text("1\n")
    r = _run(s, "apply")
    assert r.returncode == 0, r.stdout + r.stderr
    got = [(s / f"devices/system/cpu/cpu0/cpuidle/state{i}/disable").read_text().strip() for i in range(4)]
    assert got == ["0", "0", "1", "1"]
    (s / "devices/system/cpu/cpu0/cpuidle/state1/disable").write_text("1\n")
    r = _run(s, "check")
    assert r.returncode == 1 and "C1" in r.stdout, r.stdout



# --- the owner's exception (issue 1553: stream-pp's AMD graphics on auto, owner 18.12.2026) ----------------

GPU = "class/drm/card1/device/power_dpm_force_performance_level"


def test_without_an_exception_the_amd_graphics_is_forced_high(sysfs):
    r = _run(sysfs, "apply")
    assert r.returncode == 0, r.stdout + r.stderr
    assert (sysfs / GPU).read_text().strip() == "high" and "exception" not in r.stdout


def test_the_owners_exception_leaves_the_amd_graphics_on_auto_and_the_check_says_so(sysfs, tmp_path):
    conf = tmp_path / "rig-awake.conf"
    conf.write_text("# written by camera-box\nAMD_GPU_LEVEL=auto\n")
    _w(sysfs / GPU, "high")
    r = _run(sysfs, "apply", conf)
    assert r.returncode == 0, r.stdout + r.stderr
    assert (sysfs / GPU).read_text().strip() == "auto"
    assert "the owner's exception: AMD graphics on auto" in r.stdout
    _w(sysfs / GPU, "high")
    r = _run(sysfs, "check", conf)
    assert r.returncode == 1 and "the AMD graphics performance level is not 'auto'" in r.stdout, r.stdout


def test_an_unknown_line_is_named_and_never_lets_anything_save_power(sysfs, tmp_path):
    conf = tmp_path / "rig-awake.conf"
    conf.write_text("CPU_CSTATES=on\n")
    r = _run(sysfs, "apply", conf)
    assert r.returncode == 0 and (sysfs / GPU).read_text().strip() == "high", r.stdout + r.stderr
    assert "'CPU_CSTATES=on' is no exception rig-awake knows" in r.stderr


# --- issue 1425: logind re-checks a CLOSED lid after every event (16 % of strih-snv's CPU 0, 22.12.2026) -----
def _lid(sysfs, tags):
    """A lid switch and a power button; the fake udevadm keeps the lid's current tags in a file."""
    _w(sysfs / "class/input/event0/device/name", "Lid Switch")
    _w(sysfs / "class/input/event1/device/name", "Power Button")
    b = sysfs.parent / "bin/udevadm"
    _w(sysfs.parent / "lid.tags", tags)
    _w(b, '#!/bin/bash\necho "$*" >>"${0%/bin/*}/udevadm.log"\n'
       'case "$1" in info) echo "CURRENT_TAGS=$(cat "${0%/bin/*}/lid.tags")" ;; '
       'trigger) echo "" >"${0%/bin/*}/lid.tags" ;; esac')
    b.chmod(0o755)


def test_a_lid_that_logind_watches_is_named(sysfs):
    _run(sysfs, "apply")
    _lid(sysfs, ":power-switch:")
    r = _run(sysfs, "check")
    assert r.returncode == 1 and "FAIL logind watches the lid switch" in r.stdout


def test_apply_takes_the_lid_from_logind_without_a_reboot_and_leaves_the_power_button(sysfs):
    _lid(sysfs, ":power-switch:")
    r = _run(sysfs, "apply")
    assert r.returncode == 0, r.stdout + r.stderr
    log = (sysfs.parent / "udevadm.log").read_text()
    assert "control --reload" in log and f"trigger --action=change --settle {sysfs}/class/input/event0" in log
    assert "event1" not in log


def test_the_udev_rule_takes_only_the_lid_and_after_the_rule_that_tags_it():
    rules = (REPO / "systemd/99-rig-awake.rules").read_text()
    line = [ln for ln in rules.splitlines() if "power-switch" in ln and not ln.startswith("#")]
    assert line == ['ACTION!="remove", SUBSYSTEM=="input", KERNEL=="event*", ATTRS{name}=="Lid Switch", TAG-="power-switch", TAG+="rig-lid"']


# --- the boot race (cam2, boots of 17.12. and 20.12.2026): the sound driver sets its PCI power control back to `auto` at
# the end of its own start, after its bind event and after `apply` wrote `on`; the boot run read it and failed.
def _late_driver(sysfs, times):
    """The driver writes `auto` once more after each of the first TIMES passes of `apply`."""
    f = sysfs / "bus/pci/devices/0000:01:00.0/power/control"
    _w(sysfs.parent / "bin/udevadm", "#!/bin/bash\nexit 0")
    (sysfs.parent / "bin/udevadm").chmod(0o755)
    _w(sysfs.parent / "left", str(times))
    # `iw set` runs after the PCI writes of `apply`: the late driver acts there
    _w(sysfs.parent / "bin/iw", f'''#!/bin/bash
if [ "$3" = set ]; then echo off >"$0.state"; n=$(cat {sysfs.parent}/left)
  if [ "$n" -gt 0 ]; then echo auto >{f}; echo $((n - 1)) >{sysfs.parent}/left; fi
else echo "Power save: $(cat "$0.state" 2>/dev/null || echo on)"; fi''')
    (sysfs.parent / "bin/iw").chmod(0o755)
    _w(sysfs.parent / "bin/sleep", "#!/bin/bash\nexit 0")
    (sysfs.parent / "bin/sleep").chmod(0o755)
    return f


def test_apply_writes_again_what_a_starting_driver_took_back(sysfs):
    f = _late_driver(sysfs, 2)
    r = _run(sysfs, "apply")
    assert r.returncode == 0, r.stdout + r.stderr
    assert f.read_text() == "on\n" and "FAIL" not in r.stdout and "again" in r.stderr


def test_a_saving_that_always_comes_back_still_fails_the_boot_run(sysfs):
    _late_driver(sysfs, 99)
    r = _run(sysfs, "apply")
    assert r.returncode == 1 and "PCI power control" in r.stdout


def test_a_sound_card_that_starts_late_runs_the_unit_again():
    rules = (REPO / "systemd/99-rig-awake.rules").read_text()
    line = [ln for ln in rules.splitlines() if 'SUBSYSTEM=="sound"' in ln]
    assert len(line) == 1 and 'DRIVERS=="snd_hda_intel"' in line[0] and 'ACTION=="add"' in line[0]
    assert 'RUN+="/usr/bin/systemctl --no-block restart rig-awake.service"' in line[0]


# --- the power limit of the small Intel boxes: the N150's firmware allows 10 W for long, a loaded camera then slows down
def _limit(sysfs, model, watts):
    _w(sysfs.parent / "cpuinfo", f"processor\t: 0\nmodel name\t: Intel(R) {model}")
    d = sysfs / "class/powercap/intel-rapl:0"
    for i, (name, w) in enumerate((("long_term", watts), ("short_term", 25), ("peak_power", 78))):
        _w(d / f"constraint_{i}_name", name), _w(d / f"constraint_{i}_power_limit_uw", str(w * 1000000))
    return d / "constraint_0_power_limit_uw"


def test_the_long_power_limit_of_an_n150_is_raised_and_a_lower_one_fails(sysfs):
    f = _limit(sysfs, "N150", 10)
    r = _run(sysfs, "check")
    assert "FAIL the long-term power limit is 10 W, below 15 W" in r.stdout
    assert _run(sysfs, "apply").returncode == 0 and f.read_text() == "15000000\n"
    assert (f.parent / "constraint_1_power_limit_uw").read_text() == "25000000\n"


@pytest.mark.parametrize("model,watts", [("N100", 20), ("N150", 25), ("Core(TM) i5-13450HX", 10)])
def test_a_higher_limit_or_another_cpu_is_left_alone(sysfs, model, watts):
    f = _limit(sysfs, model, watts)
    assert _run(sysfs, "apply").returncode == 0 and f.read_text() == f"{watts}000000\n"
