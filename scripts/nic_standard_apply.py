#!/usr/bin/env python3
"""Apply dstack's ONE NIC standard to this box's wired NICs (camera-box issue 1577, dstack #465).

The VALUES are dstack's: `docs/nic-standard.json` at the pinned tag (scripts/dstack-nic-standard.pin),
installed next to dstack's own read-only checker. This tool is only camera-box's SETTER for the
standard's two every-wired-NIC Linux rules:

  eee        `ethtool --show-eee` must read a state in `eee.linux.off`; setter `--set-eee IF eee off`
  every_nic  each `ethtool -a` row in `every_nic.linux.keys` (pause:rx, pause:tx) must read a value in
             `every_nic.linux.off`; setter `-A IF rx off tx off` (only the rows that read otherwise)

It walks the wired NICs the way dstack's checker does (a device link, not wireless/phy80211, not PCI
class 0x0280, type 1), up or down, and changes ONLY a NIC that reads outside the standard: a pause or
EEE change on an UP link renegotiates it, so an already-correct NIC is never touched (the old hooks
re-set every NIC on every event). A NIC that cannot be read or set is named and the exit is 1; the
checker grades it. A rule key this setter does not know (a later version of the standard) exits 2
naming it: that is a question for dstack, never a silent pass.

    nic-standard-apply [--standard PATH] [--sysfs DIR] [--dry-run] [IFACE ...]

IFACEs (the udev rule's `$name`, the networkd-dispatcher hook's `$IFACE`) limit the run to those; a
named interface that is not a wired NIC (a VLAN, a bridge, Wi-Fi) is skipped with a note, exit 0.
Exit: 0 every NIC in the standard (or set into it), 1 a NIC unread / not set, 2 the standard unusable.
"""

import argparse
import json
import os
import re
import subprocess
import sys
import syslog

SCHEMA = "dstack-nic-standard/2"
DEFAULT_STANDARD = "/usr/local/lib/camera-box/nic-standard/nic-standard.json"
SYSFS_NET = "/sys/class/net"
PCI_CLASS_WIRELESS = "0x0280"
# The every_nic Linux keys this setter can write: `ethtool -A IF <arg> off`.
PAUSE_ARGS = {"pause:rx": "rx", "pause:tx": "tx"}
# ethtool's answer for a driver without EEE / pause settings: the checker's own patterns (v0.6.253).
EEE_UNSUPPORTED = re.compile(r"^(netlink error|Cannot get EEE settings): Operation not supported", re.MULTILINE)
PAUSE_UNSUPPORTED = re.compile(
    r"^(netlink error|Cannot get device pause settings): Operation not supported", re.MULTILINE
)


class StandardError(Exception):
    """The standard cannot be read, or asks for a value this setter cannot write."""


def log(msg):
    print(msg, flush=True)
    syslog.syslog(syslog.LOG_INFO, msg)


def load_rules(path):
    """The two Linux rules as (eee_off, pause_keys, pause_off), refused when the setter cannot write them."""
    try:
        with open(path, encoding="utf-8") as f:
            std = json.load(f)
    except (OSError, ValueError) as e:
        raise StandardError(f"cannot read the standard {path}: {e}") from e
    if std.get("schema") != SCHEMA:
        raise StandardError(f"{path}: schema {std.get('schema')!r}, this setter knows {SCHEMA}")
    try:
        eee_off = [str(v).casefold() for v in std["eee"]["linux"]["off"]]
        keys = [str(k) for k in std["every_nic"]["linux"]["keys"]]
        pause_off = [str(v).casefold() for v in std["every_nic"]["linux"]["off"]]
    except (KeyError, TypeError) as e:
        raise StandardError(f"{path}: no eee.linux / every_nic.linux rule ({e})") from e
    if "disabled" not in eee_off:
        raise StandardError(f"{path}: eee.linux.off {eee_off} has no 'disabled': no setter for it, ask dstack")
    unknown = [k for k in keys if k not in PAUSE_ARGS]
    if unknown:
        raise StandardError(f"{path}: every_nic.linux.keys {unknown}: no setter for them, ask dstack")
    if "off" not in pause_off:
        raise StandardError(f"{path}: every_nic.linux.off {pause_off} has no 'off': no setter for it, ask dstack")
    return eee_off, keys, pause_off


def _read(path):
    try:
        with open(path, encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return None


def is_wired(iface, sysfs):
    """dstack's checker's wired NIC: a device link, no wireless node, not PCI class 0x0280, type 1."""
    base = os.path.join(sysfs, iface)
    if not os.path.exists(os.path.join(base, "device")):
        return False
    if os.path.exists(os.path.join(base, "wireless")) or os.path.exists(os.path.join(base, "phy80211")):
        return False
    pci_class = _read(os.path.join(base, "device", "class"))
    if pci_class is not None and pci_class.lower().startswith(PCI_CLASS_WIRELESS):
        return False
    kind = _read(os.path.join(base, "type"))
    return kind is None or kind == "1"


def ethtool(args):
    """(rc, stdout + stderr) of one ethtool call; rc 127 when ethtool cannot run."""
    try:
        r = subprocess.run(["ethtool", *args], capture_output=True, text=True, timeout=15, check=False)
    except (OSError, subprocess.TimeoutExpired) as e:
        return 127, str(e)
    return r.returncode, r.stdout + r.stderr


def eee_state(text):
    """`ethtool --show-eee`: enabled / disabled / not supported, or None when unread."""
    m = re.search(r"EEE status:\s*(.+)", text)
    if m:
        status = m.group(1).strip()
        return "enabled" if status.startswith("enabled") else status
    if EEE_UNSUPPORTED.search(text):
        return "not supported"
    return None


def pause_state(text, keys):
    """`ethtool -a` rows for KEYS ({'pause:rx': 'on', ...}); every key 'not supported' for a driver
    without pause settings; an empty dict when unread."""
    rows = {}
    for line in text.splitlines():
        name, sep, value = line.partition(":")
        if sep and name.strip() in ("RX", "TX"):
            rows["pause:" + name.strip().lower()] = value.strip()
    if not any(k in rows for k in keys) and PAUSE_UNSUPPORTED.search(text):
        return {k: "not supported" for k in keys}
    return {k: rows[k] for k in keys if k in rows}


def plan_nic(iface, rules):
    """What IFACE needs: ([ethtool argv ...], [problems ...])."""
    eee_off, keys, pause_off = rules
    todo, problems = [], []
    rc, text = ethtool(["--show-eee", iface])
    state = eee_state(text)
    if state is None:
        problems.append(f"EEE unreadable (ethtool rc {rc})")
    elif state.casefold() not in eee_off:
        todo.append(["--set-eee", iface, "eee", "off"])
    rc, text = ethtool(["-a", iface])
    pause = pause_state(text, keys)
    missing = [k for k in keys if k not in pause]
    if missing:
        problems.append(f"{'/'.join(missing)} unreadable (ethtool rc {rc})")
    on = [k for k in keys if k in pause and pause[k].casefold() not in pause_off]
    if on:
        argv = ["-A", iface]
        for k in on:
            argv += [PAUSE_ARGS[k], "off"]
        todo.append(argv)
    return todo, problems


def link_up(iface, sysfs):
    return _read(os.path.join(sysfs, iface, "operstate")) == "up"


def main(argv=None):
    ap = argparse.ArgumentParser(description="Set this box's wired NICs into dstack's NIC standard.")
    ap.add_argument("--standard", default=DEFAULT_STANDARD)
    ap.add_argument("--sysfs", default=SYSFS_NET)
    ap.add_argument("--dry-run", action="store_true", help="print what would change, change nothing")
    ap.add_argument("ifaces", nargs="*")
    a = ap.parse_args(argv)
    syslog.openlog("nic-standard-apply")
    try:
        rules = load_rules(a.standard)
    except StandardError as e:
        log(f"FAIL  {e}")
        return 2
    if a.ifaces:
        nics = []
        for iface in a.ifaces:
            if is_wired(iface, a.sysfs):
                nics.append(iface)
            else:
                log(f"SKIP  {iface}: not a wired NIC (the standard covers wired NICs only)")
    else:
        try:
            nics = [i for i in sorted(os.listdir(a.sysfs)) if is_wired(i, a.sysfs)]
        except OSError as e:
            log(f"FAIL  cannot list {a.sysfs}: {e}")
            return 1
    bad = 0
    for iface in nics:
        todo, problems = plan_nic(iface, rules)
        for p in problems:
            log(f"FAIL  {iface}: {p}")
            bad += 1
        if not todo:
            if not problems:
                log(f"OK    {iface}: in the standard")
            continue
        up = " (link UP: the change renegotiates it)" if link_up(iface, a.sysfs) else ""
        for cmd in todo:
            line = "ethtool " + " ".join(cmd)
            if a.dry_run:
                log(f"PLAN  {iface}: {line}{up}")
                continue
            rc, text = ethtool(cmd)
            if rc != 0:
                log(f"FAIL  {iface}: {line} exited {rc}: {text.strip()}")
                bad += 1
            else:
                log(f"SET   {iface}: {line}{up}")
        if not a.dry_run:
            left, problems = plan_nic(iface, rules)
            if left:
                log(f"FAIL  {iface}: still outside the standard after the set: "
                    + "; ".join("ethtool " + " ".join(c) for c in left))
                bad += 1
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
