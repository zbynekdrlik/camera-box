"""Issue 1598 -- the network of a display media box: its two netplan files, written, graded and rolled back.

On 15.12.2026 `netplan generate` ran on mediabox-besiedka-snv under umask 077. systemd-networkd could not read
the generated files, let eno1 go, and the box was off the LAN for 90 s until a hand-armed rollback fired.

scripts/mediabox-net.sh runs here for real on a fake box (the on-box paths moved under a temp root, PATH =
stubs + coreutils). Its `netplan` honours the umask like the real one, and its networkd drops every address
of a link whose file the `systemd-network` user cannot read, so the incident can happen here.
"""
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
from besiedka_leg_1598 import facts_root  # noqa: E402

REPO = Path(__file__).resolve().parents[2]
SCRIPTS = REPO / "scripts"
LIB = SCRIPTS / "lib" / "mediabox-net.sh"
CLI = SCRIPTS / "mediabox-net.sh"
BOX = "mediabox-besiedka-snv"
MAC = "88:ae:dd:06:d7:97"
LAN, DANTE, GW = "10.77.9.27/23", "10.77.7.27/24", "10.77.8.1"
RUN = "t1"
LAN_FILE, LEG_FILE = "etc/netplan/01-netcfg.yaml", "etc/netplan/02-dante-leg.yaml"
TIMER = "mediabox-net-rollback"

# the two files as they were typed on the box and proven by its reboot on 15.12.2026
LIVE_LAN = """# mediabox-besiedka-snv: fixed address from mikrotik-nlm#17 (camera-box#1598, 14.12.2026)
network:
  version: 2
  renderer: networkd
  ethernets:
    eno1:
      match:
        macaddress: "88:ae:dd:06:d7:97"
      dhcp4: false
      addresses: [10.77.9.27/23]
      routes:
        - to: default
          via: 10.77.8.1
      nameservers:
        addresses: [10.77.8.1]
"""
LIVE_LEG = """# mediabox-besiedka-snv: the Dante leg, tagged VLAN 70 on eno1
network:
  version: 2
  renderer: networkd
  vlans:
    eno1.70:
      id: 70
      link: eno1
      dhcp4: false
      dhcp6: false
      accept-ra: false
      link-local: []
      addresses: [10.77.7.27/24]
"""
# what create-usb-linux.sh leaves on a fresh box
FRESH = """network:
  version: 2
  renderer: networkd
  ethernets:
    all-ethernet:
      match:
        name: "enp*"
      dhcp4: true
"""

_NETPLAN = r'''
import glob, json, os, shutil, sys, yaml
root, st = os.environ["FAKE_ROOT"], os.environ["FAKE_STATE"]
env = json.load(open(st + "/faults.json"))
verb = sys.argv[1]
open(st + "/log", "a").write("netplan " + verb + "\n")
if env.get("umask"): os.umask(int(env["umask"], 8))
if env.get("generate_fails") and os.path.exists(root + "/etc/netplan/02-dante-leg.yaml"): sys.exit("fake netplan: bad yaml")
docs = [yaml.safe_load(open(f))["network"] for f in sorted(glob.glob(root + "/etc/netplan/*.yaml"))]
out = root + "/run/systemd/network"
for f in glob.glob(out + "/*"): os.remove(f)
def put(name, text, mode=0o640):
    with os.fdopen(os.open(out + "/" + name, os.O_CREAT | os.O_WRONLY, mode), "w") as f: f.write(text)
net = {"addrs": {}, "default": [], "dns": {}, "vlans": {}}
for d in docs:
    for kind in ("ethernets", "vlans"):
        for dev, c in (d.get(kind) or {}).items():
            if dev == "all-ethernet": dev, c = "eno1", dict(c, addresses=["10.77.8.118/23"], routes=[{"to": "default", "via": "10.77.8.1"}])
            a, ns = c.get("addresses") or [], (c.get("nameservers") or {}).get("addresses") or []
            gws = [r["via"] for r in c.get("routes") or [] if r["to"] == "default"]
            put("10-netplan-%s.network" % dev, "[Network]\n" + "".join("Address=%s\n" % x for x in a)
                + "".join("DNS=%s\n" % x for x in ns) + "".join("[Route]\nDestination=0.0.0.0/0\nGateway=%s\n" % g for g in gws))
            if kind == "vlans":
                put("10-netplan-%s.netdev" % dev, "[NetDev]\n")
                net["vlans"][dev] = [c["id"], c["link"]]
            net["addrs"][dev] = a; net["dns"][dev] = ns
            net["default"] += [[g, dev] for g in gws]
put("10-netplan-eno1.link", "[Link]\n", 0o600)   # udev's file, root-only on every real box
json.dump(net, open(st + "/generated.json", "w"))
shutil.copytree(root, "%s/disk/%03d" % (st, len(os.listdir(st + "/disk"))), symlinks=True)   # what a power cut may leave
if verb == "apply":
    for f in glob.glob(out + "/*.net*"):
        if not os.stat(f).st_mode & 0o040:       # systemd-networkd: Permission denied -> the link is let go
            dev = os.path.basename(f)[len("10-netplan-"):].rsplit(".", 1)[0]
            net["addrs"][dev] = []; net["default"] = [r for r in net["default"] if r[1] != dev]
    if env.get("link_lost") and "eno1.70" in net["addrs"]: net.update(addrs={}, default=[])
    json.dump(net, open(st + "/net.json", "w"))
    if env.get("apply_kills_job"):   # the job itself, not the `timeout` between
        os.kill(int(open("/proc/%d/stat" % os.getppid()).read().rsplit(")", 1)[1].split()[1]), 9)
'''
_IP = r'''
import json, os, sys
net = json.load(open(os.environ["FAKE_STATE"] + "/net.json")); a = sys.argv[1:]
dev = a[a.index("dev") + 1] if "dev" in a else None
if "addr" in a:
    for i, (d, l) in enumerate(net["addrs"].items()):
        if dev in (None, d):
            for c in l: print("%d: %s    inet %s brd 10.77.9.255 scope global %s\\       valid_lft forever" % (i + 2, d, c, d))
elif "link" in a:
    if dev not in net["vlans"]: sys.exit('Device "%s" does not exist.' % dev)
    n, parent = net["vlans"][dev]
    print("6: %s@%s: <BROADCAST,UP> mtu 1500\\    vlan protocol 802.1Q id %d <REORDER_HDR> numtxqueues 1" % (dev, parent, n))
elif "route" in a and "-4" in a:
    for g, d in net["default"]: print("default via %s dev %s proto static " % (g, d))
elif "route" in a:
    if dev in net.get("v6default", []): print("default via fe80::1 dev %s proto ra" % dev)
else: sys.exit("fake ip: " + " ".join(a))
'''
_PING = r'''
import json, os, sys
net = json.load(open(os.environ["FAKE_STATE"] + "/net.json"))
sys.exit(0 if net["default"] and net["addrs"].get("eno1") and not net.get("gw_dead") else 1)
'''
_RUNUSER = r'''
import os, sys
assert sys.argv[1:6] == ["-u", "systemd-network", "--", "test", "-r"], sys.argv
f = sys.argv[6]
sys.exit(0 if os.stat(f).st_mode & 0o040 and os.stat(os.path.dirname(f)).st_mode & 0o001 else 1)
'''
_RESOLVECTL = r'''
import json, os, sys
net = json.load(open(os.environ["FAKE_STATE"] + "/net.json")); dev = sys.argv[2]
assert sys.argv[1] == "dns"
print("Link 2 (%s): %s" % (dev, " ".join(net["dns"].get(dev, []))))
'''
_SYSTEMD_RUN = r'''
import json, os, subprocess, sys
st = os.environ["FAKE_STATE"]; a = sys.argv[1:]
unit = [x for x in a if x.startswith("--unit=")][0][7:]
timer = [x for x in a if x.startswith("--on-active=")]
cmd = a[next(i for i, x in enumerate(a) if not x.startswith("-")):]
open(st + "/log", "a").write("systemd-run %s %s\n" % (unit, " ".join(x for x in a if x.startswith("--on-active"))))
if timer:
    if json.load(open(st + "/faults.json")).get("no_timer"): sys.exit("Failed to start transient timer unit")
    assert "--timer-property=AccuracySec=1s" in a, "the default accuracy is one minute"
    json.dump(cmd, open(st + "/timer-" + unit, "w"))
else:   # a transient service: pid 1's child, not the ssh session's
    subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=open(st + "/job.err", "w"),
                     start_new_session=True, umask=int(json.load(open(st + "/faults.json")).get("unit_umask", "022"), 8))
'''
_SYSTEMCTL = r'''
import os, sys
st = os.environ["FAKE_STATE"]; a = [x for x in sys.argv[1:] if not x.startswith("-")]
t = st + "/timer-" + a[-1].removesuffix(".timer")
units = os.environ["FAKE_ROOT"] + "/etc/systemd/system/"
if a[0] == "enable":
    open(st + "/log", "a").write("systemctl enable " + a[-1] + "\n")
    if os.path.exists(st + "/no-enable"): sys.exit("Failed to enable unit")
    assert os.path.exists(units + a[-1]), "the unit file is not there"
    os.makedirs(units + "multi-user.target.wants", exist_ok=True)
    os.symlink("/etc/systemd/system/" + a[-1], units + "multi-user.target.wants/" + a[-1])
    sys.exit(0)
if a[0] == "daemon-reload": sys.exit(0)
if a[0] == "is-active":
    up = os.path.exists(t) if a[-1].endswith(".timer") else a[-1].startswith("systemd-networkd") and not os.path.exists(st + "/no-networkd")
    sys.exit(0 if up else 3)
if a[0] == "stop":
    open(st + "/log", "a").write("systemctl stop " + a[-1] + "\n")
    if os.path.exists(t): os.remove(t)
elif a[0] != "reset-failed": sys.exit("fake systemctl: " + " ".join(a))
'''
# nothing is on the disk for sure before a sync: each one is a state a power cut can leave behind
_SYNC = r'''
import os, shutil
st = os.environ["FAKE_STATE"]
open(st + "/log", "a").write("sync\n")
shutil.copytree(os.environ["FAKE_ROOT"], "%s/disk/%03d" % (st, len(os.listdir(st + "/disk"))), symlinks=True)
'''
BOOT_UNIT = "mediabox-net-boot-rollback.service"
TOOLS = "bash mktemp rm cat chmod mkdir mv cp grep sed sleep stat date timeout flock install tr head tail".split()
MOVED = ("/etc/netplan", "/run/systemd/network", "/run/netplan", "/lib/netplan", "/sys/class/net", "/var/lib/mediabox-net",
         "/etc/systemd/system", "/proc/sys/kernel/random/boot_id")
GENERATOR_FAULT = {"umask": "077"}


class FakeBox:
    def __init__(self, tmp, lan=None, leg=None, macs=((MAC, "eno1", True), (MAC, "eno1.70", False))):
        self.tmp = Path(tmp)
        self.root, self.stub, self.state = (self.tmp / d for d in ("root", "stub", "state"))
        for d in (self.stub, self.state, *(self.root / p.lstrip("/") for p in MOVED[:4]), self.root / "var/lib",
                  self.root / "etc/systemd/system", self.root / "proc/sys/kernel/random", self.state / "disk"):
            d.mkdir(parents=True)
        for mac, nic, real in macs:
            d = self.root / "sys/class/net" / nic
            d.mkdir(parents=True)
            (d / "address").write_text(mac + "\n")
            if real:
                (d / "device").mkdir()
        (self.state / "log").write_text("")
        self.path("proc/sys/kernel/random/boot_id").write_text("boot-1\n")
        self.faults()
        for name, body in (("netplan", _NETPLAN), ("sync", _SYNC), ("ip", _IP), ("ping", _PING), ("runuser", _RUNUSER),
                           ("resolvectl", _RESOLVECTL), ("systemd-run", _SYSTEMD_RUN), ("systemctl", _SYSTEMCTL)):
            (self.stub / name).write_text(f"#!{sys.executable}\n{body}")
            (self.stub / name).chmod(0o755)
        (self.stub / "id").write_text("#!/bin/bash\necho 0\n")
        (self.stub / "id").chmod(0o755)
        (self.stub / "python3").symlink_to(sys.executable)
        for t in TOOLS:
            (self.stub / t).symlink_to(shutil.which(t, path="/usr/bin:/bin"))
        self.env = {"PATH": str(self.stub), "FAKE_STATE": str(self.state), "FAKE_ROOT": str(self.root),
                    "TMPDIR": str(self.tmp), "HOME": str(self.tmp), "LC_ALL": "C.UTF-8"}
        for rel, text in ((LAN_FILE, lan), (LEG_FILE, leg)):
            if text is not None:
                self.path(rel).write_text(text)
                self.path(rel).chmod(0o600)
        subprocess.run([str(self.stub / "netplan"), "apply"], env=self.env, check=True, umask=0o022)
        (self.state / "log").write_text("")
        shutil.rmtree(self.state / "disk")
        (self.state / "disk").mkdir()

    def path(self, rel):
        return self.root / rel

    def faults(self, **kw):
        (self.state / "faults.json").write_text(json.dumps(kw))

    def net(self, **change):
        d = json.loads((self.state / "net.json").read_text())
        if change:
            d.update(change)
            (self.state / "net.json").write_text(json.dumps(d))
        return d

    def log(self):
        return (self.state / "log").read_text().splitlines()

    def files(self):
        return {f.name: f.read_text() for f in sorted(self.path("etc/netplan").iterdir())}

    def move(self, text):
        for p in MOVED:
            text = text.replace(p, str(self.root) + p)
        return text

    def program(self, mode, vlan="70", dante=DANTE):
        r = subprocess.run(["bash", "-c", '. "$1"; shift; mediabox_net_program "$@"', "h", str(LIB), mode, BOX, RUN, MAC,
                            LAN, GW, GW, vlan, dante, "120", "3", "0"], capture_output=True, text=True, timeout=60)
        assert r.returncode == 0, r.stderr
        return r.stdout

    def run(self, mode, umask=0o022, **kw):
        f = self.tmp / "program.sh"
        f.write_text(self.move(self.program(mode, **kw)))
        return subprocess.run(["/bin/bash", str(f)], capture_output=True, text=True, env=self.env, timeout=60,
                              stdin=subprocess.DEVNULL, umask=umask)

    def result(self, kind="result"):
        """The finished job's (or the rollback's) report; waits for it."""
        p = self.path(f"var/lib/mediabox-net/{kind}.{RUN}")
        for _ in range(300):
            if p.exists():
                return p.read_text()
            time.sleep(0.05)
        raise AssertionError(f"no {kind}: " + (self.state / "job.err").read_text())

    def armed(self):
        return (self.state / f"timer-{TIMER}").exists()

    def fire(self):
        """The rollback timer fires: its command, as pid 1 runs it."""
        t = self.state / f"timer-{TIMER}"
        cmd = json.loads(t.read_text())
        t.unlink()
        subprocess.run(cmd, env=self.env, timeout=60, stdin=subprocess.DEVNULL, umask=0o022, check=False)
        return self.result("rollback")

    def unit(self):
        """The boot rollback's files that are left on the box."""
        return sorted(str(p.relative_to(self.path("etc/systemd/system")))
                      for p in self.path("etc/systemd/system").rglob("*") if not p.is_dir())

    def power_cycle(self, disk=None):
        """The power goes and comes back. /run and every transient unit are gone, /etc and /var are what is on
        the DISK state. Then the boot as systemd does it: netplan's generator reads /etc, the enabled units
        ordered before systemd-networkd run, networkd takes the files under /run, the later units run."""
        if disk is not None:
            for d in ("etc", "var"):
                shutil.rmtree(self.path(d))
                shutil.copytree(disk / d, self.path(d), symlinks=True)
        for t in self.state.glob("timer-*"):
            t.unlink()
        boot_id = self.path("proc/sys/kernel/random/boot_id")
        boot_id.write_text(boot_id.read_text().strip() + "x\n")
        gen = self.env | {"PATH": f"{self.stub}"}
        subprocess.run([str(self.stub / "netplan"), "generate"], env=gen, umask=0o022, check=False)
        (self.state / "no-networkd").write_text("")
        wants = self.path("etc/systemd/system/multi-user.target.wants")
        units = [self.path("etc/systemd/system") / w.name for w in wants.iterdir()] if wants.exists() else []

        def start(when_early):
            for text in [u.read_text() for u in units if u.exists()]:
                early = any(ln.startswith("Before=") and "systemd-networkd.service" in ln for ln in text.splitlines())
                if early == when_early:
                    cmd = re.search(r"^ExecStart=(.+)$", text, re.M).group(1).split()
                    subprocess.run(cmd, env=gen, timeout=60, stdin=subprocess.DEVNULL, umask=0o022, check=False)

        start(True)
        (self.state / "no-networkd").unlink()
        net = json.loads((self.state / "generated.json").read_text())
        if json.loads((self.state / "faults.json").read_text()).get("link_lost") and "eno1.70" in net["addrs"]:
            net.update(addrs={}, default=[])
        (self.state / "net.json").write_text(json.dumps(net))
        start(False)

    def on_lan(self):
        n = self.net()
        return bool(n["addrs"].get("eno1")) and bool(n["default"])


# --- apply -------------------------------------------------------------------------------------------

def test_a_fresh_box_gets_both_legs_and_the_rollback_is_cancelled(tmp_path):
    box = FakeBox(tmp_path, lan=FRESH)
    r = box.run("apply")
    assert r.returncode == 0 and f"STARTED {RUN}" in r.stdout, r.stdout + r.stderr
    out = box.result()
    assert "JOB-STATE confirmed" in out and "RESULT-BOX: changed=01-netcfg.yaml 02-dante-leg.yaml" in out, out
    net = box.net()
    assert net["addrs"] == {"eno1": [LAN], "eno1.70": [DANTE]} and net["default"] == [[GW, "eno1"]]
    assert yaml.safe_load(box.path(LAN_FILE).read_text()) == yaml.safe_load(LIVE_LAN)
    assert yaml.safe_load(box.path(LEG_FILE).read_text()) == yaml.safe_load(LIVE_LEG)
    assert {oct(box.path(f).stat().st_mode & 0o777) for f in (LAN_FILE, LEG_FILE)} == {"0o600"}
    log = box.log()
    armed = log.index(f"systemd-run {TIMER} --on-active=120")
    assert log.index("systemd-run mediabox-net-apply ") < armed < log.index("netplan generate") \
        < log.index("netplan apply") < log.index(f"systemctl stop {TIMER}.timer"), log
    assert not box.armed() and box.unit() == []
    assert sorted(box.files()) == ["01-netcfg.yaml", "02-dante-leg.yaml"], "no temp or backup file among netplan's"


def test_the_box_as_it_was_typed_by_hand_is_left_alone(tmp_path):
    box = FakeBox(tmp_path, lan=LIVE_LAN, leg=LIVE_LEG)
    before = box.files()
    r = box.run("apply")
    assert r.returncode == 0 and "RESULT-BOX: changed=none" in r.stdout, r.stdout + r.stderr
    assert box.log() == [], "no netplan, no unit, no timer"
    assert box.files() == before


def test_a_loose_file_mode_is_tightened_without_an_apply(tmp_path):
    box = FakeBox(tmp_path, lan=LIVE_LAN, leg=LIVE_LEG)
    box.path(LEG_FILE).chmod(0o644)
    r = box.run("apply")
    assert r.returncode == 0 and "RESULT-BOX: changed=mode" in r.stdout, r.stdout + r.stderr
    assert box.log() == [] and oct(box.path(LEG_FILE).stat().st_mode & 0o777) == "0o600"


def test_a_caller_under_umask_077_cannot_cause_the_incident(tmp_path):
    """The hand run of 15.12.2026 (root's shell under umask 077), and a box whose units run under it too."""
    box = FakeBox(tmp_path, lan=LIVE_LAN)
    box.faults(unit_umask="077")
    r = box.run("apply", umask=0o077)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "JOB-STATE confirmed" in box.result() and box.on_lan()
    assert all(f.stat().st_mode & 0o040 for f in box.path("run/systemd/network").glob("*.net*"))


def test_the_fake_reproduces_the_incident(tmp_path):
    """So the test above can fail: netplan under umask 077 takes the box off the LAN."""
    box = FakeBox(tmp_path, lan=LIVE_LAN)
    subprocess.run([str(box.stub / "netplan"), "apply"], env=box.env, check=True, umask=0o077)
    assert not box.on_lan()


def test_unreadable_generated_files_are_never_applied(tmp_path):
    """The generator writes files networkd cannot read, whatever the reason: restore, stop, no apply."""
    box = FakeBox(tmp_path, lan=LIVE_LAN)
    before = box.files()
    box.faults(**GENERATOR_FAULT)
    assert box.run("apply").returncode == 0
    out = box.result()
    assert "JOB-STATE stopped" in out and "systemd-network cannot read" in out and "10-netplan-eno1.70.net" in out, out
    assert "10-netplan-eno1.link" not in out, "udev reads .link files as root: they are root-only by design"
    assert "netplan apply" not in box.log()
    assert box.files() == before and box.on_lan() and not box.armed()


def test_a_read_only_root_is_refused_before_any_write(tmp_path):
    """issue 1615: the change, its rollback and its boot unit all write /etc and /var; a person opens the root first."""
    box = FakeBox(tmp_path)
    (box.stub / "findmnt").write_text("#!/bin/bash\necho ro,relatime\n")
    (box.stub / "findmnt").chmod(0o755)
    before = box.files()
    r = box.run("apply")
    assert r.returncode == 1 and "read-only" in r.stderr and "remount,rw" in r.stderr, r.stdout + r.stderr
    assert box.files() == before and not box.path("var/lib/mediabox-net").exists()


def test_a_failed_generate_restores_and_stops(tmp_path):
    box = FakeBox(tmp_path, lan=LIVE_LAN)
    before = box.files()
    box.faults(generate_fails=True)
    box.run("apply")
    assert "JOB-STATE stopped" in box.result() and "netplan apply" not in box.log()
    assert box.files() == before and not box.armed()


def test_a_lost_link_keeps_the_rollback_armed_and_it_brings_the_box_back(tmp_path):
    box = FakeBox(tmp_path, lan=LIVE_LAN)
    before = box.files()
    box.faults(link_lost=True)
    box.run("apply")
    out = box.result()
    assert "JOB-STATE armed" in out and "confirmed" not in out, out
    assert f"{LAN}" in out and not box.on_lan() and box.armed()
    assert f"systemctl stop {TIMER}.timer" not in box.log()
    back = box.fire()
    assert "ROLLBACK-STATE restored" in back, back
    assert box.files() == before and box.on_lan()


def test_a_fresh_box_rolls_back_to_its_dhcp_file(tmp_path):
    box = FakeBox(tmp_path, lan=FRESH)
    box.faults(link_lost=True)
    box.run("apply")
    assert "JOB-STATE armed" in box.result()
    box.fire()
    assert box.files() == {"01-netcfg.yaml": FRESH} and box.net()["addrs"]["eno1"] == ["10.77.8.118/23"]


@pytest.mark.parametrize("change,why", [
    ({"gw_dead": True}, "gateway"),
    ({"default": [[GW, "eno1"], ["10.77.7.1", "eno1.70"]]}, "default route"),
])
def test_a_network_that_is_not_the_wanted_one_is_never_confirmed(tmp_path, change, why):
    """The addresses are there, but the gateway does not answer / a second default route exists."""
    box = FakeBox(tmp_path, lan=LIVE_LAN)
    fake = box.stub / "netplan"
    fake.write_text(fake.read_text().replace('    json.dump(net, open(st + "/net.json", "w"))',
                                             f'    net.update({change!r}); json.dump(net, open(st + "/net.json", "w"))'))
    box.run("apply")
    out = box.result()
    assert "JOB-STATE armed" in out and why in out and box.armed(), out


def test_a_killed_job_leaves_the_rollback_to_the_timer(tmp_path):
    box = FakeBox(tmp_path, lan=LIVE_LAN)
    before = box.files()
    box.faults(apply_kills_job=True, link_lost=True)
    box.run("apply")
    assert "JOB-STATE armed" in box.result() and box.armed()
    box.faults()
    box.fire()
    assert box.files() == before and box.on_lan()


def test_a_rollback_that_fires_after_the_confirm_changes_nothing(tmp_path):
    box = FakeBox(tmp_path, lan=LIVE_LAN)
    stub = box.stub / "systemctl"
    stub.write_text(stub.read_text().replace("if os.path.exists(t): os.remove(t)", "pass"))   # the stop comes too late
    box.run("apply")
    assert "JOB-STATE confirmed" in box.result()
    n = len(box.log())
    assert "ROLLBACK-STATE not-needed" in box.fire()
    assert box.log()[n:] == [] and box.path(LEG_FILE).exists()


def test_nothing_is_written_when_the_rollback_cannot_be_armed(tmp_path):
    box = FakeBox(tmp_path, lan=LIVE_LAN)
    before = box.files()
    box.faults(no_timer=True)
    box.run("apply")
    assert "JOB-STATE stopped" in box.result()
    assert box.files() == before and not any(ln.startswith("netplan") for ln in box.log())


def test_a_second_apply_waits_for_an_armed_rollback(tmp_path):
    """Else the failing files would become the `previous` ones."""
    box = FakeBox(tmp_path, lan=LIVE_LAN)
    box.faults(link_lost=True)
    box.run("apply")
    box.result()
    n = len(box.log())
    r = box.run("apply")
    assert r.returncode == 1 and "rollback" in r.stderr and box.log()[n:] == [], r.stderr


def test_a_box_without_a_dante_leg_gets_the_lan_file_only(tmp_path):
    box = FakeBox(tmp_path, lan=FRESH)
    r = box.run("apply", vlan="", dante="")
    assert r.returncode == 0, r.stderr
    assert "JOB-STATE confirmed" in box.result() and list(box.files()) == ["01-netcfg.yaml"]


def _foreign(box):
    (box.path("etc/netplan") / "50-cloud-init.yaml").write_text(FRESH)


def _no_networkd(box):
    (box.state / "no-networkd").write_text("")


@pytest.mark.parametrize("kw,break_it,why", [
    ({"macs": (("aa:bb:cc:00:00:01", "eno1", True),)}, None, MAC),
    ({"macs": ((MAC, "eno1", True), (MAC, "eno2", True))}, None, "more than one"),
    ({"macs": ((MAC, "eno1.70", False),)}, None, "no physical"),
    ({}, _foreign, "50-cloud-init.yaml"),
    ({}, _no_networkd, "systemd-networkd"),
    ({}, lambda b: (b.stub / "ping").unlink(), "ping"),
])
def test_apply_refuses_before_it_writes(tmp_path, kw, break_it, why):
    box = FakeBox(tmp_path, lan=LIVE_LAN, **kw)
    if break_it:
        break_it(box)
    before = box.files()
    r = box.run("apply")
    assert r.returncode == 1 and why in r.stderr, r.stdout + r.stderr
    assert box.files() == before and box.log() == [] and not box.path("var/lib/mediabox-net").exists()


# --- the power goes between the apply and the confirm (besiedka stopped hard on 15.12.2026 at 14:24:26) ------

def test_a_power_cycle_before_the_confirm_boots_the_previous_files(tmp_path):
    box = FakeBox(tmp_path, lan=LIVE_LAN)
    before = box.files()
    box.faults(link_lost=True)
    box.run("apply")
    assert "JOB-STATE armed" in box.result() and not box.on_lan()
    box.power_cycle()
    assert box.on_lan() and box.files() == before, "back in the same boot, not only in the next one"
    assert "ROLLBACK-STATE restored" in box.result("rollback")
    assert box.unit() == [], "nothing is left over"
    box.faults()
    assert "STARTED" in box.run("apply").stdout, "the next apply starts over"
    assert "JOB-STATE confirmed" in box.result()


@pytest.mark.parametrize("lost", [True, False])
def test_no_moment_of_an_apply_is_unsafe_for_a_power_cut(tmp_path, lost):
    """Every state the run synced, or had on the disk at a netplan call, boots to a box on the LAN."""
    box = FakeBox(tmp_path, lan=LIVE_LAN)
    before = box.files()
    box.faults(link_lost=lost)
    box.run("apply")
    assert ("armed" if lost else "confirmed") in box.result()
    if lost:
        box.fire()
    after = box.files()
    disks = sorted((box.state / "disk").iterdir())
    assert len(disks) >= 5
    for disk in disks:
        box.power_cycle(disk)
        assert box.on_lan(), disk.name
        # cut between the unit's file and its enable: nothing was written yet, a dormant file is all there is
        assert box.unit() == [] or (box.unit() == [BOOT_UNIT] and box.files() == before), disk.name
        assert box.files() in ((before,) if lost else (before, after)), disk.name
    assert box.files() == after, "the end of the run is on the disk"


def test_the_boot_rollback_is_on_the_disk_before_the_first_write(tmp_path):
    box = FakeBox(tmp_path, lan=LIVE_LAN)
    box.run("apply")
    box.result()
    log = box.log()
    enable = log.index(f"systemctl enable {BOOT_UNIT}")
    assert "sync" in log[:enable], "the backup and the program first"
    assert "sync" in log[enable:log.index("netplan generate")]
    for disk in sorted((box.state / "disk").iterdir()):
        if (disk / LEG_FILE).exists():
            unit = disk / "etc/systemd/system" / BOOT_UNIT
            confirmed = (disk / "var/lib/mediabox-net/confirmed").exists()
            assert unit.exists() or confirmed, disk.name


def test_the_boot_rollback_does_nothing_in_the_boot_that_armed_it(tmp_path):
    """Something starts multi-user.target's units again while the change waits: the timer decides, not this."""
    box = FakeBox(tmp_path, lan=LIVE_LAN)
    box.faults(link_lost=True)
    box.run("apply")
    box.result()
    files = box.files()
    cmd = re.search(r"^ExecStart=(.+)$", (box.path("etc/systemd/system") / BOOT_UNIT).read_text(), re.M).group(1)
    subprocess.run(cmd.split(), env=box.env, check=True, timeout=60)
    assert box.files() == files and box.armed() and len(box.unit()) == 2


@pytest.mark.parametrize("fault", [GENERATOR_FAULT, {"generate_fails": True}, {"no_timer": True}])
def test_a_stopped_apply_leaves_no_boot_unit(tmp_path, fault):
    box = FakeBox(tmp_path, lan=LIVE_LAN)
    box.faults(**fault)
    box.run("apply")
    assert "JOB-STATE stopped" in box.result() and box.unit() == []


def test_a_fired_rollback_leaves_no_boot_unit(tmp_path):
    box = FakeBox(tmp_path, lan=LIVE_LAN)
    box.faults(link_lost=True)
    box.run("apply")
    box.result()
    assert len(box.unit()) == 2
    box.fire()
    assert box.unit() == []


def test_nothing_is_written_when_the_boot_rollback_cannot_be_enabled(tmp_path):
    box = FakeBox(tmp_path, lan=LIVE_LAN)
    before = box.files()
    (box.state / "no-enable").write_text("")
    box.run("apply")
    assert "JOB-STATE stopped" in box.result()
    assert box.files() == before and box.unit() == [] and not box.armed()
    assert not any(ln.startswith("netplan") for ln in box.log())


def _unconfirmed(box):
    """The new files are there, unconfirmed, and no rollback is coming: both were lost."""
    box.faults(link_lost=True)
    box.run("apply")
    box.result()
    (box.state / f"timer-{TIMER}").unlink()
    box.faults()


def test_verify_fails_on_an_unconfirmed_change(tmp_path):
    box = FakeBox(tmp_path, lan=LIVE_LAN)
    _unconfirmed(box)
    subprocess.run([str(box.stub / "netplan"), "apply"], env=box.env, check=True, umask=0o022)   # the network is right
    r = box.run("verify")
    assert r.returncode == 1 and BOOT_UNIT in r.stderr, r.stdout + r.stderr


def test_an_apply_finishes_an_unconfirmed_change_and_never_reads_it_as_none(tmp_path):
    box = FakeBox(tmp_path, lan=LIVE_LAN)
    _unconfirmed(box)
    r = box.run("apply")
    assert "changed=none" not in r.stdout and "STARTED" in r.stdout, r.stdout + r.stderr
    assert "JOB-STATE confirmed" in box.result() and box.on_lan() and box.unit() == []


def test_finishing_an_unconfirmed_change_still_rolls_back_to_the_last_good_files(tmp_path):
    """Not to the unconfirmed ones, which are what is in /etc/netplan by then."""
    box = FakeBox(tmp_path, lan=LIVE_LAN)
    before = box.files()
    _unconfirmed(box)
    box.faults(link_lost=True)
    box.run("apply")
    assert "JOB-STATE armed" in box.result()
    box.fire()
    assert box.files() == before and box.on_lan() and box.unit() == []


def test_a_confirmed_change_whose_unit_was_left_behind_is_cleaned_not_redone(tmp_path):
    box = FakeBox(tmp_path, lan=LIVE_LAN)
    _unconfirmed(box)
    subprocess.run([str(box.stub / "netplan"), "apply"], env=box.env, check=True, umask=0o022)
    (box.path("var/lib/mediabox-net") / "confirmed").write_text("")
    n = len(box.log())
    r = box.run("apply")
    assert r.returncode == 0 and "RESULT-BOX: changed=leftover-unit" in r.stdout, r.stdout + r.stderr
    assert box.unit() == [] and not any("netplan" in ln for ln in box.log()[n:])
    assert "changed=none" in box.run("apply").stdout


def test_the_boot_unit_is_one_systemd_accepts(tmp_path):
    """systemd's own check: no unknown key, no ordering cycle of its own making."""
    box = FakeBox(tmp_path, lan=LIVE_LAN)
    box.faults(link_lost=True)
    box.run("apply")
    box.result()
    text = (box.path("etc/systemd/system") / BOOT_UNIT).read_text()
    r = subprocess.run(["systemd-analyze", "verify", "--man=no", str(box.path("etc/systemd/system") / BOOT_UNIT)],
                       capture_output=True, text=True, timeout=60, check=False)
    assert BOOT_UNIT not in r.stderr, r.stderr
    assert "DefaultDependencies=no" in text, "else it waits for sysinit/basic and networkd is already up"


# --- verify ------------------------------------------------------------------------------------------

def test_verify_passes_on_the_live_state_and_writes_nothing(tmp_path):
    box = FakeBox(tmp_path, lan=LIVE_LAN, leg=LIVE_LEG)
    r = box.run("verify")
    assert r.returncode == 0 and "RESULT-BOX: verify ok" in r.stdout, r.stdout + r.stderr
    assert box.log() == [] and not box.path("var/lib/mediabox-net").exists()


GOOD = {"eno1": [LAN], "eno1.70": [DANTE]}


@pytest.mark.parametrize("net,why", [
    ({"addrs": {"eno1": [LAN], "eno1.70": []}}, DANTE),
    ({"addrs": {"eno1": [LAN, "10.77.8.118/23"], "eno1.70": [DANTE]}}, "10.77.8.118"),
    ({"addrs": {"eno1": ["10.77.9.27/24"], "eno1.70": [DANTE]}}, LAN),
    ({"default": [[GW, "eno1"], ["10.77.7.1", "eno1.70"]]}, "10.77.7.1"),
    ({"default": []}, "no default route"),
    ({"v6default": ["eno1.70"]}, "fe80::1"),
    ({"dns": {"eno1": [GW], "eno1.70": ["10.77.7.1"]}}, "DNS"),
    ({"dns": {"eno1": [], "eno1.70": []}}, "DNS"),
    ({"vlans": {"eno1.70": [71, "eno1"]}}, "VLAN 70"),
    ({"gw_dead": True}, "does not answer"),
])
def test_verify_names_a_wrong_network(tmp_path, net, why):
    box = FakeBox(tmp_path, lan=LIVE_LAN, leg=LIVE_LEG)
    box.net(**net)
    r = box.run("verify")
    assert r.returncode == 1 and why in r.stderr and "FAIL" in r.stderr, r.stdout + r.stderr


def test_verify_names_a_wrong_file(tmp_path):
    def graded(sub, edit):
        box = FakeBox(tmp_path / sub, lan=LIVE_LAN, leg=LIVE_LEG)
        edit(box)
        r = box.run("verify")
        assert r.returncode == 1, (sub, r.stdout)
        return r.stderr

    assert "02-dante-leg.yaml" in graded("missing", lambda b: b.path(LEG_FILE).unlink())
    assert "01-netcfg.yaml" in graded("other", lambda b: b.path(LAN_FILE).write_text(LIVE_LAN.replace("9.27", "9.28")))
    assert "0600" in graded("mode", lambda b: b.path(LEG_FILE).chmod(0o644))
    assert "50-cloud-init.yaml" in graded("foreign", _foreign)
    assert "cannot read" in graded("unreadable", lambda b: [f.chmod(0o600) for f in
                                                              b.path("run/systemd/network").glob("*.network")])
    assert "rollback" in graded("armed", lambda b: (b.state / f"timer-{TIMER}").write_text("[]"))


# --- the CLI, over a fake ssh that runs on the fake box -------------------------------------------------

_SSHPASS = r'''
import json, os, re, subprocess, sys
d = os.environ["FAKE_DIR"]; cmd = sys.argv[-1]; target = sys.argv[-2]
open(d + "/calls", "a").write(target + " " + cmd + "\n")
host = target.split("@")[1]
env = json.load(open(d + "/box-env.json")); root = env["FAKE_ROOT"]
net = json.load(open(env["FAKE_STATE"] + "/net.json"))
if not any(c.split("/")[0] == host for c in net["addrs"].get("eno1", [])): sys.exit(255)
local = d + "/staged"
def run(text, **kw): return subprocess.run(["/bin/bash", "-c", text], env=env, **kw).returncode
if cmd == "true": sys.exit(0)
if "mktemp /tmp/mediabox-net.XXXXXX" in cmd:
    text = sys.stdin.read()
    for p in json.load(open(d + "/moved.json")): text = text.replace(p, root + p)
    open(local, "w").write(text); print("/tmp/mediabox-net.Ab12Cd"); sys.exit(0)
if cmd.endswith("bash /tmp/mediabox-net.Ab12Cd"):
    open(d + "/stdin", "w").write(sys.stdin.read())
    rc = run("bash " + local, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL if os.environ.get("FAKE_SSH_DROPS") else None)
    sys.exit(255 if os.environ.get("FAKE_SSH_DROPS") else rc)
if cmd.startswith("cat /var/lib/mediabox-net/"): sys.exit(run(cmd.replace("/var/lib/", root + "/var/lib/")))
if cmd == "rm -f -- /tmp/mediabox-net.Ab12Cd": sys.exit(0)
sys.exit("fake sshpass: " + cmd)
'''


def _cli(tmp, box, *args, _ssh=None, **env):
    b = tmp / "bin"
    b.mkdir(exist_ok=True)
    (b / "sshpass").write_text(f"#!{sys.executable}\n{_ssh or _SSHPASS}")
    (b / "sshpass").chmod(0o755)
    if box is not None:
        (tmp / "box-env.json").write_text(json.dumps(box.env))
        (tmp / "moved.json").write_text(json.dumps(MOVED))
    e = {"PATH": f"{b}:/usr/bin:/bin", "HOME": str(tmp), "TMPDIR": str(tmp), "FAKE_DIR": str(tmp), "LC_ALL": "C.UTF-8",
         "MEDIABOX_NET_POLL_S": "0", "MEDIABOX_NET_WAIT_S": "20", "MEDIABOX_FACTS_ROOT": facts_root(tmp), **env}
    r = subprocess.run(["bash", str(CLI), *args], capture_output=True, text=True, env=e, timeout=90)
    calls = (tmp / "calls").read_text().splitlines() if (tmp / "calls").exists() else []
    return r, calls


def test_the_plan_contacts_nothing_and_shows_the_program(tmp_path):
    r, calls = _cli(tmp_path, None, "--plan", "--box", BOX)
    assert r.returncode == 0, r.stderr
    assert calls == [] and "newlevel@10.77.9.27" in r.stdout and "was not contacted" in r.stdout
    prog = r.stdout.split("----- program -----\n", 1)[1].split("----- end of program -----", 1)[0]
    assert subprocess.run(["bash", "-n"], input=prog, text=True, capture_output=True).returncode == 0
    for word in (MAC, LAN, DANTE, GW):
        assert word in prog, word


def test_apply_moves_a_fresh_box_from_its_dhcp_address_to_its_own(tmp_path):
    box = FakeBox(tmp_path / "box", lan=FRESH)
    r, calls = _cli(tmp_path, box, "--apply", "--box", BOX, "--at", "10.77.8.118", BOX_PW="boxpw")
    assert r.returncode == 0, r.stdout + r.stderr
    last = r.stdout.rstrip().splitlines()[-1]
    assert last.startswith("RESULT: ") and BOX in last and LAN in last and DANTE in last
    assert calls[0] == "newlevel@10.77.8.118 true" and any(c.startswith("newlevel@10.77.9.27 cat ") for c in calls)
    assert (tmp_path / "stdin").read_text() == "boxpw\n" and not any("boxpw" in c for c in calls)
    assert calls[-1].endswith("rm -f -- /tmp/mediabox-net.Ab12Cd")


def test_a_dropped_ssh_session_changes_nothing_about_the_outcome(tmp_path):
    box = FakeBox(tmp_path / "box", lan=LIVE_LAN)
    r, _ = _cli(tmp_path, box, "--apply", "--box", BOX, FAKE_SSH_DROPS="1")
    assert r.returncode == 0 and "RESULT: " in r.stdout, r.stdout + r.stderr
    assert box.net()["addrs"] == GOOD and not box.armed()


def test_a_lost_link_is_reported_with_the_rollback_that_ended_it(tmp_path):
    box = FakeBox(tmp_path / "box", lan=LIVE_LAN)
    box.faults(link_lost=True)
    e = {"PATH": "/usr/bin:/bin"}
    waiter = subprocess.Popen(["bash", "-c", 'for i in $(seq 400); do [ -e "$1" ] && break; sleep 0.05; done', "w",
                               str(box.path("var/lib/mediabox-net"))], env=e, preexec_fn=os.setsid)
    cli = subprocess.Popen([sys.executable, "-c",
                            "import sys; sys.path.insert(0, sys.argv[1]); from pathlib import Path\n"
                            "import test_mediabox_net_1598 as T\n"
                            "class B: env = __import__('json').loads(sys.argv[3])\n"
                            "r, _ = T._cli(Path(sys.argv[2]), B, '--apply', '--box', T.BOX)\n"
                            "sys.stdout.write(r.stdout); sys.stderr.write(r.stderr); sys.exit(r.returncode)",
                            str(Path(__file__).parent), str(tmp_path), json.dumps(box.env)],
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        waiter.wait(timeout=30)
        state = box.path("var/lib/mediabox-net")
        for _ in range(300):
            if list(state.glob("result.*")):
                break
            time.sleep(0.05)
        assert box.armed() and cli.poll() is None, "the CLI waits for the rollback"
        t = box.state / f"timer-{TIMER}"
        cmd = json.loads(t.read_text())
        t.unlink()
        subprocess.run(cmd, env=box.env, timeout=60, stdin=subprocess.DEVNULL, check=False)
        out, err = cli.communicate(timeout=60)
    finally:
        if cli.poll() is None:
            cli.send_signal(signal.SIGKILL)
    assert cli.returncode == 1 and "RESULT: FAILED" in err and "previous files are back" in err, out + err
    assert box.on_lan()


def test_a_failed_rollback_is_never_reported_as_one_that_will_still_work(tmp_path):
    box = FakeBox(tmp_path / "box", lan=LIVE_LAN)
    box.faults(link_lost=True)
    ssh = _SSHPASS.replace('if cmd.startswith("cat /var/lib/mediabox-net/"):',
                           'if cmd.startswith("cat /var/lib/mediabox-net/"): print("ROLLBACK-STATE failed"); sys.exit(0)\nif 0:')
    assert ssh != _SSHPASS
    r, _ = _cli(tmp_path, box, "--apply", "--box", BOX, _ssh=ssh)
    assert r.returncode == 1 and "RESULT: FAILED" in r.stderr, r.stdout + r.stderr
    assert "its rollback FAILED" in r.stderr and "no final report" not in r.stderr, r.stderr


def test_verify_over_ssh(tmp_path):
    box = FakeBox(tmp_path / "box", lan=LIVE_LAN, leg=LIVE_LEG)
    r, _ = _cli(tmp_path, box, "--verify", "--box", BOX)
    assert r.returncode == 0 and "verified" in r.stdout.rstrip().splitlines()[-1], r.stdout + r.stderr
    box.net(gw_dead=True)
    r, _ = _cli(tmp_path, box, "--verify", "--box", BOX)
    assert r.returncode == 1 and "RESULT: FAILED" in r.stderr


def test_an_unreachable_box_is_a_failure_and_untouched(tmp_path):
    box = FakeBox(tmp_path / "box", lan=FRESH)
    r, _ = _cli(tmp_path, box, "--apply", "--box", BOX)
    assert r.returncode == 1 and "unreachable" in r.stderr and "--at" in r.stderr and box.log() == []


@pytest.mark.parametrize("args,why", [
    (("--apply", "--box", "cam2"), "setup-device.sh"),
    (("--apply", "--box", "strih-snv"), "setup-strih.sh"),
    (("--verify", "--box", "stream-pp"), "setup-strih.sh"),
    (("--apply", "--box", "nobody"), "no box fact"),
    (("--apply",), "--box"),
    (("--box", BOX), "--plan"),
    (("--apply", "--verify", "--box", BOX), "one of"),
    (("--verify", "--box", BOX, "--at", "10.77.8.118"), "--at"),
    (("--apply", "--box", BOX, "--at", "a b"), "--at"),
])
def test_refused_by_name(tmp_path, args, why):
    r, calls = _cli(tmp_path, None, *args)
    assert r.returncode == 2 and why in r.stderr and calls == [], r.stdout + r.stderr


def test_every_display_box_carries_its_network_facts():
    """A box that is neither a cambox nor an OBS box has no other path to its network."""
    for f in sorted((SCRIPTS / "mediabox-boxes").glob("*.env")):
        text = f.read_text()
        services = re.search(r"^MEDIABOX_SERVICES=(.*)$", text, re.M).group(1).split()
        # issue 1620: a box whose one port sits untagged in the Dante network has no LAN port + tagged leg to write
        one_leg = re.search(r"^MEDIABOX_LAN_IP=10\.77\.7\.", text, re.M) is not None
        r = subprocess.run([sys.executable, str(SCRIPTS / "mediabox_manifest.py"), "--box", f.stem, "--print", "net"],
                           capture_output=True, text=True, check=False)
        assert (r.returncode == 0) == (not {"vcapture", "obs"} & set(services) and not one_leg), (f.stem, r.stderr)
