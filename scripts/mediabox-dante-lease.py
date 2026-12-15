#!/usr/bin/env python3
"""issue 1602: keep a media box's leased Dante address in /etc/mediabox/machine.json.

A NetworkManager dispatcher script (62-mediabox-dante-lease), installed by scripts/lib/mediabox-status.sh
only on a box whose Dante leg takes its address by DHCP (`"dante": "dhcp"` in the identity file). The
install renders the leg's subnet into NET. NetworkManager runs it with `IFACE ACTION`; the installer runs
it without arguments. Both do the same: the one address the box holds in NET becomes `dante_address` and
the last of `addresses` (atomic rename). No address in NET = the file stays: a lease that ended keeps its
last address until the next one, like dsync and OBS do. Exit 1 only when the file cannot be read or written.
"""
import ipaddress
import json
import os
import subprocess
import sys
import tempfile

NET = "__DANTE_NET__"
ACTIONS = ("up", "dhcp4-change", "reapply")


def leased(net):
    """The addresses the box holds in NET, from `ip`."""
    out = subprocess.run(["ip", "-j", "-4", "addr", "show"], capture_output=True, text=True, check=True).stdout
    found = [a["local"] for link in json.loads(out) for a in link.get("addr_info", []) if "local" in a]
    return [a for a in found if ipaddress.IPv4Address(a) in ipaddress.IPv4Network(net)]


def with_lease(ident, addr):
    """IDENT with ADDR as its one Dante address (pure)."""
    old = ident.get("dante_address")
    keep = [a for a in ident["addresses"] if a not in (old, addr)]
    return {**ident, "addresses": [*keep, addr], "dante_address": addr}


def main(argv):
    if len(argv) > 2 and argv[2] not in ACTIONS:
        return 0
    path = os.environ.get("MEDIABOX_STATUS_ROOT", "") + "/etc/mediabox/machine.json"
    try:
        with open(path, encoding="utf-8") as f:
            ident = json.load(f)
        if ident.get("dante") != "dhcp":
            return 0
        addrs = leased(NET)
        if len(addrs) != 1:
            print(f"mediabox-dante-lease: {len(addrs)} addresses in {NET} ({' '.join(addrs) or 'none'}): {path} stays")
            return 0
        new = with_lease(ident, addrs[0])
        if new == ident:
            return 0
        fd, tmp = tempfile.mkstemp(prefix=".machine.json.", dir=os.path.dirname(path))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(json.dumps(new, indent=2) + "\n")
            os.chmod(tmp, 0o644)
            os.replace(tmp, path)
        except BaseException:
            os.unlink(tmp)
            raise
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as e:
        print(f"mediabox-dante-lease: {path} was not updated: {e}", file=sys.stderr)
        return 1
    print(f"mediabox-dante-lease: the Dante address is {addrs[0]} ({path})")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
