"""Fakes for issue 1577 (dstack's NIC standard): a fake sysfs, a STATEFUL fake ethtool and a file://
mirror of the pinned dstack tag built from fixture bytes.

The fake ethtool keeps every NIC's EEE status, pause rows and pause autonegotiation in a JSON state
file: `--show-eee` and `-a` print them in ethtool 6.x's shape, `--set-eee IF eee off` /
`-A IF autoneg off rx off tx off` change them and are logged, so a re-read after a set sees the new
value (dstack's setter reads every change back). A NIC listed in `fail_set` refuses its sets (rc 75);
one listed in `unreadable` answers nothing.
"""
import json
import os
import subprocess
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
FIXTURES = REPO / "tests" / "fixtures" / "nic_standard_1577"
# dstack's own setter (issue 1577 round 2, dstack v0.6.254): camera-box ships no setter of its own.
APPLIER = FIXTURES / "nic-standard-apply.py"
LIB = REPO / "scripts" / "lib" / "nic-standard.sh"
PIN = REPO / "scripts" / "dstack-nic-standard.pin"

FAKE_ETHTOOL = r'''#!/usr/bin/env python3
import json, sys
state_path, log_path = sys.argv[1], sys.argv[2]
args = sys.argv[3:]
with open(state_path) as f:
    st = json.load(f)
with open(log_path, "a") as f:
    f.write(" ".join(args) + "\n")
nics = st["nics"]
def nic(name):
    if name not in nics or name in st.get("unreadable", []):
        sys.stderr.write("netlink error: no device matches name (offset 24)\n"); sys.exit(75)
    return nics[name]
if args[0] == "--show-eee":
    n = nic(args[1])
    if n["eee"] == "not supported":
        sys.stderr.write("netlink error: Operation not supported\n"); sys.exit(75)
    print(f"EEE settings for {args[1]}:\n        EEE status: {n['eee']}\n        Tx LPI: disabled")
elif args[0] == "-a":
    n = nic(args[1])
    if n["pause"] == "not supported":
        sys.stderr.write("netlink error: Operation not supported\n"); sys.exit(75)
    rx, tx = n["pause"]
    an = n.get("autoneg", "on")
    print(f"Pause parameters for {args[1]}:\nAutonegotiate:\t{an}\nRX:\t\t{rx}\nTX:\t\t{tx}\nRX negotiated: {rx}\nTX negotiated: {tx}")
elif args[0] == "--set-eee":
    n = nic(args[1])
    if args[1] in st.get("fail_set", []):
        sys.stderr.write("netlink error: Operation not permitted\n"); sys.exit(75)
    n["eee"] = "disabled"
elif args[0] == "-A":
    n = nic(args[1])
    if args[1] in st.get("fail_set", []):
        sys.stderr.write("netlink error: Operation not permitted\n"); sys.exit(75)
    rx, tx = n["pause"]
    pairs = dict(zip(args[2::2], args[3::2]))
    n["pause"] = [pairs.get("rx", rx), pairs.get("tx", tx)]
    n["autoneg"] = pairs.get("autoneg", n.get("autoneg", "on"))
else:
    sys.exit(64)
with open(state_path, "w") as f:
    json.dump(st, f)
'''


def make_sysfs(root, nics):
    """nics: name -> kind ('wired' | 'wired-down' | 'wireless' | 'wifi-class' | 'virtual' | 'type772')."""
    net = Path(root) / "class" / "net"
    net.mkdir(parents=True)
    for name, kind in nics.items():
        d = net / name
        d.mkdir()
        if kind == "virtual":
            continue
        (d / "device").mkdir()
        (d / "type").write_text("772\n" if kind == "type772" else "1\n")
        (d / "operstate").write_text("down\n" if kind == "wired-down" else "up\n")
        if kind == "wireless":
            (d / "wireless").mkdir()
        if kind == "wifi-class":
            (d / "device" / "class").write_text("0x028000\n")
    return net


def make_ethtool(tmp, nics, fail_set=(), unreadable=()):
    """nics: name -> {'eee': 'enabled - inactive'|'disabled'|'not supported', 'pause': ['on','on']|'not supported',
    optional 'autoneg': 'on' (default) | 'off' (a FORCED pause)}."""
    tmp = Path(tmp)
    state = tmp / "ethtool-state.json"
    log = tmp / "ethtool.log"
    state.write_text(json.dumps({"nics": nics, "fail_set": list(fail_set), "unreadable": list(unreadable)}))
    log.write_text("")
    impl = tmp / "fake_ethtool.py"
    impl.write_text(FAKE_ETHTOOL)
    bindir = tmp / "bin"
    bindir.mkdir(exist_ok=True)
    (bindir / "ethtool").write_text(f'#!/bin/bash\nexec python3 "{impl}" "{state}" "{log}" "$@"\n')
    (bindir / "ethtool").chmod(0o755)
    return bindir, state, log


def state_of(state):
    return json.loads(Path(state).read_text())["nics"]


def standard_path():
    return FIXTURES / "nic-standard.json"


# dstack's setter takes its sysfs root and usbcore quirks path as main() arguments (no CLI flag): run
# its pinned file as a module, in a fresh `python3 -I`, with those two pointed into the test dir.
_RUN_SETTER = (
    "import importlib.util, sys\n"
    "spec = importlib.util.spec_from_file_location('nic_standard_apply', sys.argv[1])\n"
    "m = importlib.util.module_from_spec(spec)\n"
    "spec.loader.exec_module(m)\n"
    "sys.exit(m.main(sys.argv[4:], sysfs=sys.argv[2], quirks_path=sys.argv[3]))\n"
)


def apply(args, bindir, sysfs, standard=None):
    env = dict(os.environ)
    env["PATH"] = f"{bindir}:{env['PATH']}"
    quirks = Path(sysfs).parent.parent / "usbcore-quirks"
    cmd = ["python3", "-I", "-c", _RUN_SETTER, str(APPLIER), str(sysfs), str(quirks),
           "--standard", str(standard or standard_path()), *args]
    return subprocess.run(cmd, capture_output=True, text=True, env=env)


def pin_value(key):
    for line in PIN.read_text().splitlines():
        k, _, v = line.partition("=")
        if k == key:
            return v
    raise KeyError(key)


def mirror(tmp):
    """A file:// mirror of the pinned tag: <mirror>/<tag>/docs/nic-standard.json + tools/linux/nic-standard-check.py
    + tools/linux/nic-standard-apply.py."""
    tag = pin_value("DSTACK_NIC_STANDARD_TAG")
    base = Path(tmp) / "mirror"
    (base / tag / "docs").mkdir(parents=True)
    (base / tag / "tools" / "linux").mkdir(parents=True)
    (base / tag / "docs" / "nic-standard.json").write_bytes((FIXTURES / "nic-standard.json").read_bytes())
    (base / tag / "tools" / "linux" / "nic-standard-check.py").write_bytes((FIXTURES / "nic-standard-check.py").read_bytes())
    (base / tag / "tools" / "linux" / "nic-standard-apply.py").write_bytes((FIXTURES / "nic-standard-apply.py").read_bytes())
    return base, tag
