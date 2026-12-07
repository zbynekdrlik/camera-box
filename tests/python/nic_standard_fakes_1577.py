"""Fakes for issue 1577 (dstack's NIC standard): a fake sysfs, a STATEFUL fake ethtool and a file://
mirror of the pinned dstack tag built from fixture bytes.

The fake ethtool keeps every NIC's EEE status and pause rows in a JSON state file: `--show-eee` and `-a`
print them in ethtool 6.x's shape, `--set-eee IF eee off` / `-A IF rx off tx off` change them and are
logged, so a re-read after a set sees the new value (the setter's own read-back). A NIC listed in
`fail_set` refuses its sets (rc 75); one listed in `unreadable` answers nothing.
"""
import json
import os
import subprocess
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
FIXTURES = REPO / "tests" / "fixtures" / "nic_standard_1577"
APPLIER = REPO / "scripts" / "nic_standard_apply.py"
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
    print(f"Pause parameters for {args[1]}:\nAutonegotiate:\ton\nRX:\t\t{rx}\nTX:\t\t{tx}\nRX negotiated: {rx}\nTX negotiated: {tx}")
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
    """nics: name -> {'eee': 'enabled - inactive'|'disabled'|'not supported', 'pause': ['on','on']|'not supported'}."""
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


def apply(args, bindir, sysfs, standard=None):
    env = dict(os.environ)
    env["PATH"] = f"{bindir}:{env['PATH']}"
    cmd = ["python3", "-I", str(APPLIER), "--standard", str(standard or standard_path()), "--sysfs", str(sysfs), *args]
    return subprocess.run(cmd, capture_output=True, text=True, env=env)


def pin_value(key):
    for line in PIN.read_text().splitlines():
        k, _, v = line.partition("=")
        if k == key:
            return v
    raise KeyError(key)


def mirror(tmp):
    """A file:// mirror of the pinned tag: <mirror>/<tag>/docs/nic-standard.json + tools/linux/nic-standard-check.py."""
    tag = pin_value("DSTACK_NIC_STANDARD_TAG")
    base = Path(tmp) / "mirror"
    (base / tag / "docs").mkdir(parents=True)
    (base / tag / "tools" / "linux").mkdir(parents=True)
    (base / tag / "docs" / "nic-standard.json").write_bytes((FIXTURES / "nic-standard.json").read_bytes())
    (base / tag / "tools" / "linux" / "nic-standard-check.py").write_bytes((FIXTURES / "nic-standard-check.py").read_bytes())
    return base, tag
